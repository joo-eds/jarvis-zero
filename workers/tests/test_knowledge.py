"""TDD tests for Phase 5 Zero-LLM Knowledge Engine (chunker, hybrid BM25+SVD, QA, graph, watcher)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

from workers.common.db_schema import connect_jarvis_db
from workers.knowledge.chunker import chunk_file
from workers.knowledge.extractive_qa import ExtractiveQA
from workers.knowledge.graph import KnowledgeGraph
from workers.knowledge.retriever import HybridRetriever
from workers.knowledge.watcher import SmartVaultWatcher


def test_chunker_supports_md_csv_json_docx_pdf_and_overlaps(tmp_path: Path) -> None:
    # 760-word markdown file -> >= 3 overlapping chunks
    words = [f"telemetry{i}" if i % 17 == 0 else f"token{i}" for i in range(760)]
    md_path = tmp_path / "reactor.md"
    md_path.write_text(
        "# Arc Reactor Spec\n#energy #jarvis\n\n" + " ".join(words) + "\n",
        encoding="utf-8",
    )
    chunks = chunk_file(md_path, target_words=350, overlap_words=60)
    assert len(chunks) >= 3
    assert chunks[0].heading == "Arc Reactor Spec"
    assert "energy" in chunks[0].tags
    assert "jarvis" in chunks[0].tags
    # Check 60-word overlap between chunk 0 tail and chunk 1 head
    tail0 = chunks[0].content.split()[-60:]
    head1 = chunks[1].content.split()[:60]
    assert tail0 == head1

    # CSV + JSON
    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text("service,latency_ms\nauth,12\nsearch,45\n", encoding="utf-8")
    assert len(chunk_file(csv_path)) == 1

    json_path = tmp_path / "config.json"
    json_path.write_text(json.dumps({"project": "JarvisZero", "mode": "offline"}), encoding="utf-8")
    assert len(chunk_file(json_path)) == 1

    # DOCX via python-docx
    import docx

    docx_path = tmp_path / "report.docx"
    d = docx.Document()
    d.add_heading("Executive Summary", level=1)
    d.add_paragraph("Offline voice pipelines execute deterministically without external LLM keys.")
    d.save(str(docx_path))
    d_chunks = chunk_file(docx_path)
    assert len(d_chunks) == 1
    assert "deterministically" in d_chunks[0].content

    # PDF via PyMuPDF (fitz)
    import fitz

    pdf_path = tmp_path / "manual.pdf"
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text((72, 72), "Chapter 1: Palladium core cooling loop calibration guide.")
    pdf_doc.save(str(pdf_path))
    pdf_doc.close()
    p_chunks = chunk_file(pdf_path)
    assert len(p_chunks) == 1
    assert p_chunks[0].page_start == 1
    assert "Palladium" in p_chunks[0].content


def test_hybrid_retriever_rrf_cascade_delete_and_extractive_qa(tmp_path: Path) -> None:
    vault = tmp_path / "Vault"
    notes = vault / "notes"
    notes.mkdir(parents=True)
    db_path = tmp_path / "data" / "jarvis.db"

    f1 = notes / "arc_reactor.md"
    f1.write_text(
        "# Arc Reactor Cooling\n#physics #reactor\n\n"
        "The palladium core uses a closed-loop helium coolant circuit to stabilize plasma output. "
        "Normal operating temperature stays below 420 Kelvin under standby load.\n",
        encoding="utf-8",
    )
    f2 = notes / "grocery_list.md"
    f2.write_text(
        "# Groceries\n#home\n\nBuy coffee beans, oat milk, and sourdough bread for breakfast.\n",
        encoding="utf-8",
    )
    f3 = notes / "deployment_notes.md"
    f3.write_text(
        "# Deployment Checklist\n#ops\n\nRun pytest before packaging the Windows installer.\n",
        encoding="utf-8",
    )

    retriever = HybridRetriever(db_path=db_path)
    graph = KnowledgeGraph(db_path=db_path)
    watcher = SmartVaultWatcher(vault_dir=vault, retriever=retriever, graph=graph)
    scan = watcher.scan_once()
    assert len(scan["indexed_files"]) == 3

    # Verify knowledge_vectors populated
    stats = retriever.get_stats()
    assert stats["files_count"] == 3
    assert stats["chunks_count"] == 3
    assert stats["vectors_count"] == 3

    # Hybrid search finds arc_reactor first
    hits = retriever.search("helium coolant plasma temperature", top_k=3)
    assert len(hits) >= 1
    assert hits[0]["file_path"] == str(f1.resolve())
    assert hits[0]["score"] > 0

    # Extractive QA answers with [1] citation and exact file_path
    qa = ExtractiveQA(retriever)
    ans = qa.answer("What coolant stabilizes the palladium core plasma output?")
    assert ans["found"] is True
    assert "[1]" in ans["answer"]
    assert len(ans["citations"]) >= 1
    assert ans["citations"][0]["file_path"] == str(f1.resolve())

    # Unrelated question returns honest not-found
    miss = qa.answer("quantum photosynthesis banana unicorn")
    assert miss["found"] is False
    assert miss["citations"] == []

    # Deleting chunks cascades to knowledge_vectors
    retriever.remove_file(str(f2.resolve()))
    conn = connect_jarvis_db(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_vectors").fetchone()[0] == 2
    finally:
        conn.close()


def test_knowledge_graph_backlinks_and_duplicate_detection(tmp_path: Path) -> None:
    vault = tmp_path / "Vault"
    notes = vault / "notes"
    notes.mkdir(parents=True)
    db_path = tmp_path / "data" / "jarvis.db"

    base_text = (
        "# Alpha Architecture\n#architecture #core\n\n"
        "See [[BetaProtocol]] for network framing details. "
        "Project Phoenix coordinates deterministic pipelines across local workers. "
        "Every message uses JSON-RPC framing over standard input and output streams."
    )
    a = notes / "alpha.md"
    a.write_text(base_text, encoding="utf-8")

    b = notes / "BetaProtocol.md"
    b.write_text(
        "# Beta Protocol\n#architecture\n\n"
        "Project Phoenix defines strict NDJSON framing without stdout print statements.\n",
        encoding="utf-8",
    )

    # Exact duplicate of alpha.md
    a_copy = notes / "alpha_copy.md"
    a_copy.write_text(base_text, encoding="utf-8")

    # Near duplicate of alpha.md (small edit, trigram Jaccard >= 0.85)
    a_near = notes / "alpha_near.md"
    a_near.write_text(base_text + "\nMinor addendum.", encoding="utf-8")

    retriever = HybridRetriever(db_path=db_path)
    graph = KnowledgeGraph(db_path=db_path)
    watcher = SmartVaultWatcher(vault_dir=vault, retriever=retriever, graph=graph)
    watcher.scan_once()

    g = graph.get_graph()
    assert len(g["nodes"]) >= 4
    assert any(e["type"] == "wiki_link" for e in g["edges"])
    assert any(e["type"] == "tag" for e in g["edges"])

    backs = graph.backlinks("BetaProtocol")
    assert any(Path(bl["source_path"]).name == "alpha.md" for bl in backs)

    dups = watcher.find_duplicates(similarity_threshold=0.85)
    assert len(dups["exact_duplicates"]) == 1
    assert len(dups["exact_duplicates"][0]["files"]) == 2
    assert len(dups["near_duplicates"]) >= 1
    assert all(nd["similarity"] >= 0.85 for nd in dups["near_duplicates"])


def test_corrupt_file_in_vault_does_not_abort_scan_and_no_runtime_warnings(tmp_path: Path) -> None:
    vault = tmp_path / "Vault" / "notes"
    vault.mkdir(parents=True)
    db_path = tmp_path / "data" / "jarvis.db"

    (vault / "corrupt.pdf").write_bytes(b"not-a-valid-pdf-header-at-all")
    (vault / "healthy1.md").write_text("# Healthy\nIdentical content for singular check.", encoding="utf-8")
    (vault / "healthy2.md").write_text("# Healthy\nIdentical content for singular check.", encoding="utf-8")

    retriever = HybridRetriever(db_path=db_path)
    graph = KnowledgeGraph(db_path=db_path)
    watcher = SmartVaultWatcher(vault_dir=tmp_path / "Vault", retriever=retriever, graph=graph)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        res = watcher.scan_once()

    assert len(res["errors"]) == 1
    assert "corrupt.pdf" in res["errors"][0]["path"]
    assert len(res["indexed_files"]) == 2


def test_knowledge_worker_subprocess_rpc(tmp_path: Path) -> None:
    vault = tmp_path / "Vault" / "notes"
    vault.mkdir(parents=True)
    (vault / "note1.md").write_text(
        "# Offline Search\n#rag\n\nReciprocal Rank Fusion combines BM25 lexical ranks with SVD vector similarity.\n",
        encoding="utf-8",
    )

    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.knowledge.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()

    def recv_until_id(target_id: int) -> tuple[dict, list[dict]]:
        notifs: list[dict] = []
        while True:
            raw = proc.stdout.readline()
            assert raw
            data = json.loads(raw)
            if data.get("id") == target_id:
                return data, notifs
            notifs.append(data)

    try:
        send(1, "ping")
        assert recv_until_id(1)[0]["result"]["worker"] == "knowledge"

        send(2, "knowledge.index_vault")
        r2, n2 = recv_until_id(2)
        assert r2["result"]["stats"]["files_count"] == 1
        assert any(n.get("method") == "knowledge.indexed" for n in n2)

        send(3, "knowledge.ask", {"question": "What does Reciprocal Rank Fusion combine?"})
        r3, _ = recv_until_id(3)
        assert r3["result"]["found"] is True
        assert "[1]" in r3["result"]["answer"]

        send(4, "knowledge.graph")
        r4, _ = recv_until_id(4)
        assert len(r4["result"]["nodes"]) >= 1

        send(5, "shutdown")
        assert recv_until_id(5)[0]["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
