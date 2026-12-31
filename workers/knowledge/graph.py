"""Knowledge graph builder: parses [[wiki-links]], #tags, and shared entities into knowledge_links."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso
from workers.knowledge.chunker import extract_tags

WIKI_LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
ENTITY_RE = re.compile(r"\b([A-Z][a-zA-Z0-9_-]{2,}(?:\s+[A-Z][a-zA-Z0-9_-]{2,}){0,2})\b")
STOP_ENTITIES = {
    "The", "This", "That", "These", "Those", "When", "Where", "What", "Which",
    "With", "From", "Into", "About", "After", "Before", "Under", "Note", "Notes",
    "Todo", "Done", "Page", "Section", "Summary", "January", "February", "March",
    "April", "May", "June", "July", "August", "September", "October", "November", "December",
}


def extract_wiki_links(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for m in WIKI_LINK_RE.finditer(text):
        target = m.group(1).strip()
        if target and target.lower() not in seen:
            seen.add(target.lower())
            out.append(target)
    return out


def extract_entities(text: str, max_entities: int = 12) -> list[str]:
    counts: dict[str, int] = {}
    for m in ENTITY_RE.finditer(text):
        ent = m.group(1).strip()
        if ent in STOP_ENTITIES or len(ent) < 3:
            continue
        counts[ent] = counts.get(ent, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [k for k, _ in ranked[:max_entities]]


class KnowledgeGraph:
    """Manages knowledge_links table and computes graph {nodes, edges} & backlinks."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        init_jarvis_db(self.db_path)

    def update_file_links(self, file_path: str, text: str) -> int:
        wiki_links = extract_wiki_links(text)
        tags = extract_tags(text)
        entities = extract_entities(text)

        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute("DELETE FROM knowledge_links WHERE source_path = ?", (file_path,))
            now = utc_now_iso()
            inserted = 0
            for target in wiki_links:
                conn.execute(
                    "INSERT INTO knowledge_links (source_path, target_ref, link_type, created_at) VALUES (?, ?, ?, ?)",
                    (file_path, target, "wiki_link", now),
                )
                inserted += 1
            for tag in tags:
                conn.execute(
                    "INSERT INTO knowledge_links (source_path, target_ref, link_type, created_at) VALUES (?, ?, ?, ?)",
                    (file_path, f"#{tag}", "tag", now),
                )
                inserted += 1
            for ent in entities:
                conn.execute(
                    "INSERT INTO knowledge_links (source_path, target_ref, link_type, created_at) VALUES (?, ?, ?, ?)",
                    (file_path, ent, "entity", now),
                )
                inserted += 1
            conn.commit()
            return inserted
        finally:
            conn.close()

    def remove_file_links(self, file_path: str) -> int:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM knowledge_links WHERE source_path = ?", (file_path,))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def get_graph(self, include_entities: bool = True) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            chunk_files = [
                str(r["file_path"])
                for r in conn.execute("SELECT DISTINCT file_path FROM knowledge_chunks").fetchall()
            ]
            rows = conn.execute(
                "SELECT source_path, target_ref, link_type FROM knowledge_links"
            ).fetchall()

            nodes_map: dict[str, dict[str, Any]] = {}
            edges: list[dict[str, Any]] = []
            degree: dict[str, int] = {}

            # Map stems & filenames of known documents so [[wiki-link]] resolves to document nodes when present.
            stem_to_path: dict[str, str] = {}
            for fp in chunk_files:
                p = Path(fp)
                stem_to_path[p.stem.lower()] = fp
                stem_to_path[p.name.lower()] = fp
                nodes_map[fp] = {"id": fp, "label": p.name, "type": "document", "degree": 0}

            # Track shared tags/entities across documents to add shared-concept edges cleanly.
            tag_docs: dict[str, list[str]] = {}
            entity_docs: dict[str, list[str]] = {}

            for r in rows:
                src = str(r["source_path"])
                tgt = str(r["target_ref"])
                ltype = str(r["link_type"])
                if src not in nodes_map:
                    nodes_map[src] = {"id": src, "label": Path(src).name, "type": "document", "degree": 0}

                if ltype == "wiki_link":
                    resolved_tgt = stem_to_path.get(tgt.lower(), f"note:{tgt}")
                    if resolved_tgt not in nodes_map:
                        nodes_map[resolved_tgt] = {
                            "id": resolved_tgt,
                            "label": tgt,
                            "type": "unresolved_note",
                            "degree": 0,
                        }
                    edges.append({"source": src, "target": resolved_tgt, "type": "wiki_link"})
                    degree[src] = degree.get(src, 0) + 1
                    degree[resolved_tgt] = degree.get(resolved_tgt, 0) + 1
                elif ltype == "tag":
                    tag_id = f"tag:{tgt.lstrip('#')}"
                    if tag_id not in nodes_map:
                        nodes_map[tag_id] = {"id": tag_id, "label": tgt, "type": "tag", "degree": 0}
                    edges.append({"source": src, "target": tag_id, "type": "tag"})
                    degree[src] = degree.get(src, 0) + 1
                    degree[tag_id] = degree.get(tag_id, 0) + 1
                    tag_docs.setdefault(tgt, []).append(src)
                elif ltype == "entity" and include_entities:
                    entity_docs.setdefault(tgt, []).append(src)

            # Only include entity nodes/edges when shared across >= 2 documents to keep graph signal high.
            if include_entities:
                for ent, docs in entity_docs.items():
                    unique_docs = sorted(set(docs))
                    if len(unique_docs) >= 2:
                        ent_id = f"entity:{ent}"
                        nodes_map[ent_id] = {"id": ent_id, "label": ent, "type": "entity", "degree": 0}
                        for doc in unique_docs:
                            edges.append({"source": doc, "target": ent_id, "type": "shared_entity"})
                            degree[doc] = degree.get(doc, 0) + 1
                            degree[ent_id] = degree.get(ent_id, 0) + 1

            for nid, deg in degree.items():
                if nid in nodes_map:
                    nodes_map[nid]["degree"] = deg

            return {
                "nodes": list(nodes_map.values()),
                "edges": edges,
            }
        finally:
            conn.close()

    def backlinks(self, target: str) -> list[dict[str, Any]]:
        """Return all documents referencing `target` via [[wiki-link]], #tag, or shared entity."""
        probe = target.strip()
        if not probe:
            return []
        p = Path(probe)
        candidates = {
            probe.lower(),
            p.name.lower(),
            p.stem.lower(),
        }
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute(
                "SELECT source_path, target_ref, link_type, created_at FROM knowledge_links"
            ).fetchall()
            matches: list[dict[str, Any]] = []
            seen: set[tuple[str, str, str]] = set()
            for r in rows:
                src = str(r["source_path"])
                ref = str(r["target_ref"])
                ltype = str(r["link_type"])
                ref_low = ref.lower()
                if ref_low in candidates or ref_low.lstrip("#") in candidates:
                    if Path(src).stem.lower() == p.stem.lower() and Path(src).name.lower() == p.name.lower() and ltype != "wiki_link":
                        continue
                    key = (src, ref, ltype)
                    if key not in seen:
                        seen.add(key)
                        matches.append(
                            {
                                "source_path": src,
                                "source_name": Path(src).name,
                                "target_ref": ref,
                                "link_type": ltype,
                                "created_at": str(r["created_at"]),
                            }
                        )
            return matches
        finally:
            conn.close()
