"""DAG workflow engine with topological cycle validation, variable interpolation, and bounded run logs."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, prune_workflow_runs, utc_now_iso

VALID_NODE_TYPES = {"command", "condition", "delay", "notify", "set_var"}
VALID_CONDITION_OPS = {"==", "!=", "contains", ">", "<"}
TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _resolve_token(token: str, prev: dict[str, Any], variables: dict[str, Any]) -> Any:
    if token == "prev.result":
        return prev.get("result", "")
    if token.startswith("prev."):
        key = token[5:]
        return prev.get(key, "")
    if token.startswith("vars."):
        key = token[5:]
        return variables.get(key, "")
    if token in variables:
        return variables[token]
    return ""


def interpolate_value(val: Any, prev: dict[str, Any], variables: dict[str, Any]) -> Any:
    if isinstance(val, str):
        full = TEMPLATE_RE.fullmatch(val.strip())
        if full:
            resolved = _resolve_token(full.group(1), prev, variables)
            return resolved
        return TEMPLATE_RE.sub(lambda m: str(_resolve_token(m.group(1), prev, variables)), val)
    if isinstance(val, dict):
        return {k: interpolate_value(v, prev, variables) for k, v in val.items()}
    if isinstance(val, list):
        return [interpolate_value(x, prev, variables) for x in val]
    return val


def validate_dag(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[str]:
    """Validate DAG node types, edge endpoints, and absence of cycles. Returns topological order."""
    if not nodes:
        raise ValueError("Workflow must contain at least one node")

    node_ids: set[str] = set()
    for n in nodes:
        nid = str(n.get("id", "")).strip()
        if not nid:
            raise ValueError("Workflow node missing 'id'")
        if nid in node_ids:
            raise ValueError(f"Duplicate node id '{nid}'")
        ntype = str(n.get("type", "")).strip()
        if ntype not in VALID_NODE_TYPES:
            raise ValueError(f"Invalid node type '{ntype}' on node '{nid}'")
        node_ids.add(nid)

    adj: dict[str, list[str]] = {nid: [] for nid in node_ids}
    indegree: dict[str, int] = {nid: 0 for nid in node_ids}

    for e in edges:
        src = str(e.get("source") or e.get("from") or "").strip()
        tgt = str(e.get("target") or e.get("to") or "").strip()
        if src not in node_ids or tgt not in node_ids:
            raise ValueError(f"Edge references unknown node: {src!r} -> {tgt!r}")
        if src == tgt:
            raise ValueError(f"Self-loop detected on node '{src}'")
        adj[src].append(tgt)
        indegree[tgt] += 1

    q = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
    topo: list[str] = []
    while q:
        cur = q.popleft()
        topo.append(cur)
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)

    if len(topo) != len(node_ids):
        raise ValueError("Workflow contains a cycle; DAG must be acyclic")
    return topo


def _eval_condition(left: Any, op: str, right: Any) -> bool:
    if op not in VALID_CONDITION_OPS:
        raise ValueError(f"Unsupported condition operator '{op}'")
    if op == "==":
        return str(left) == str(right) if not isinstance(left, (int, float)) or not isinstance(right, (int, float)) else float(left) == float(right)
    if op == "!=":
        return str(left) != str(right) if not isinstance(left, (int, float)) or not isinstance(right, (int, float)) else float(left) != float(right)
    if op == "contains":
        return str(right).lower() in str(left).lower()
    if op == ">":
        return float(left) > float(right)
    if op == "<":
        return float(left) < float(right)
    return False


class WorkflowEngine:
    """Persists, validates, and executes multi-node DAG workflows."""

    def __init__(
        self,
        db_path: Path,
        command_executor: Callable[[str, dict[str, Any]], Any] | None = None,
        on_notify: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.command_executor = command_executor
        self.on_notify = on_notify
        init_jarvis_db(self.db_path)

    def save(
        self,
        name: str,
        nodes: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        trigger_phrase: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Workflow name cannot be empty")
        topo = validate_dag(nodes, edges)

        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO workflows (name, trigger_phrase, nodes_json, edges_json, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    trigger_phrase = excluded.trigger_phrase,
                    nodes_json = excluded.nodes_json,
                    edges_json = excluded.edges_json,
                    enabled = excluded.enabled
                """,
                (
                    clean_name,
                    trigger_phrase.strip(),
                    json.dumps(nodes),
                    json.dumps(edges),
                    1 if enabled else 0,
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM workflows WHERE name = ?", (clean_name,)).fetchone()
            out = self._wf_to_dict(row)
            out["topo_order"] = topo
            return out
        finally:
            conn.close()

    def list_workflows(self) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM workflows ORDER BY id ASC").fetchall()
            return [self._wf_to_dict(r) for r in rows]
        finally:
            conn.close()

    def run(
        self,
        workflow_id: int | None = None,
        name: str | None = None,
        initial_vars: dict[str, Any] | None = None,
        command_executor: Callable[[str, dict[str, Any]], Any] | None = None,
        on_notify: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            if workflow_id is not None:
                row = conn.execute("SELECT * FROM workflows WHERE id = ?", (int(workflow_id),)).fetchone()
            elif name is not None:
                row = conn.execute("SELECT * FROM workflows WHERE name = ?", (name.strip(),)).fetchone()
            else:
                raise ValueError("Provide workflow_id or name")
        finally:
            conn.close()

        if row is None:
            raise ValueError("Workflow not found")

        wf = self._wf_to_dict(row)
        nodes: list[dict[str, Any]] = wf["nodes"]
        edges: list[dict[str, Any]] = wf["edges"]
        topo = validate_dag(nodes, edges)

        node_map = {str(n["id"]): n for n in nodes}
        incoming: dict[str, list[dict[str, Any]]] = {nid: [] for nid in node_map}
        for e in edges:
            src = str(e.get("source") or e.get("from"))
            tgt = str(e.get("target") or e.get("to"))
            incoming[tgt].append({"source": src, "branch": e.get("branch")})

        executor = command_executor or self.command_executor
        notifier = on_notify or self.on_notify
        variables: dict[str, Any] = dict(initial_vars or {})
        prev: dict[str, Any] = {"result": ""}
        node_outputs: dict[str, Any] = {}
        active_nodes: set[str] = {nid for nid in topo if not incoming[nid]}
        branch_decisions: dict[str, str] = {}

        started_at = utc_now_iso()
        trace: list[dict[str, Any]] = []
        run_status = "ok"

        for nid in topo:
            # Determine reachability from executed upstream edges
            inc = incoming[nid]
            if inc:
                reachable = False
                for edge_info in inc:
                    src = edge_info["source"]
                    if src not in active_nodes:
                        continue
                    branch = edge_info.get("branch")
                    if branch is None or str(branch).lower() == branch_decisions.get(src, "always"):
                        reachable = True
                        break
                if not reachable:
                    trace.append({"node_id": nid, "type": node_map[nid]["type"], "status": "skipped", "output": None})
                    continue
                active_nodes.add(nid)

            node = node_map[nid]
            ntype = str(node["type"])
            cfg = interpolate_value(node.get("config", node), prev, variables)
            t0 = time.monotonic()
            try:
                if ntype == "set_var":
                    k = str(cfg.get("key") or cfg.get("name") or "").strip()
                    v = cfg.get("value", "")
                    if not k:
                        raise ValueError(f"set_var node '{nid}' missing variable key")
                    variables[k] = v
                    out: Any = {"key": k, "value": v, "result": v}
                    prev = {"result": v, **out}

                elif ntype == "delay":
                    secs = float(cfg.get("seconds", cfg.get("delay_s", 0.0)))
                    if secs > 0:
                        time.sleep(min(secs, 5.0))
                    out = {"slept_s": secs, "result": prev.get("result", "")}

                elif ntype == "notify":
                    msg = str(cfg.get("message", ""))
                    title = str(cfg.get("title", wf["name"]))
                    payload = {"workflow": wf["name"], "node_id": nid, "title": title, "message": msg}
                    if notifier is not None:
                        notifier(payload)
                    out = {"notified": True, "message": msg, "result": msg}
                    prev = {"result": msg, **out}

                elif ntype == "command":
                    cmd = str(cfg.get("command") or cfg.get("method") or "").strip()
                    params = cfg.get("params", {})
                    if not isinstance(params, dict):
                        params = {"value": params}
                    if executor is not None:
                        res = executor(cmd, params)
                    else:
                        res = {"executed": cmd, "params": params, "simulated": True}
                    if isinstance(res, dict):
                        res_val = res.get("result", res)
                        prev = {"result": res_val, **res}
                    else:
                        prev = {"result": res}
                    out = res

                elif ntype == "condition":
                    left = cfg.get("left", "")
                    op = str(cfg.get("op", "=="))
                    right = cfg.get("right", "")
                    passed = _eval_condition(left, op, right)
                    branch_decisions[nid] = "true" if passed else "false"
                    out = {"passed": passed, "left": left, "op": op, "right": right, "result": passed}
                    prev = {"result": passed, **out}

                else:
                    raise ValueError(f"Unsupported node type '{ntype}'")

                node_outputs[nid] = out
                trace.append(
                    {
                        "node_id": nid,
                        "type": ntype,
                        "status": "ok",
                        "output": out,
                        "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                run_status = "error"
                trace.append(
                    {
                        "node_id": nid,
                        "type": ntype,
                        "status": "error",
                        "error": str(exc),
                        "duration_ms": round((time.monotonic() - t0) * 1000.0, 2),
                    }
                )
                break

        finished_at = utc_now_iso()
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT INTO workflow_runs (workflow_id, status, trace_json, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (wf["id"], run_status, json.dumps(trace), started_at, finished_at),
            )
            run_id = int(cur.lastrowid)
            conn.commit()
            prune_workflow_runs(conn, max_rows=200)
        finally:
            conn.close()

        return {
            "run_id": run_id,
            "workflow_id": wf["id"],
            "workflow_name": wf["name"],
            "status": run_status,
            "variables": variables,
            "trace": trace,
            "started_at": started_at,
            "finished_at": finished_at,
        }

    def list_runs(self, workflow_id: int | None = None, limit: int = 50) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            if workflow_id is not None:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs WHERE workflow_id = ? ORDER BY id DESC LIMIT ?",
                    (int(workflow_id), max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs ORDER BY id DESC LIMIT ?",
                    (max(1, int(limit)),),
                ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "workflow_id": int(r["workflow_id"]),
                    "status": str(r["status"]),
                    "trace": json.loads(r["trace_json"]),
                    "started_at": str(r["started_at"]),
                    "finished_at": r["finished_at"],
                }
                for r in rows
            ]
        finally:
            conn.close()

    @staticmethod
    def _wf_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "trigger_phrase": str(row["trigger_phrase"]),
            "nodes": json.loads(row["nodes_json"]),
            "edges": json.loads(row["edges_json"]),
            "enabled": bool(row["enabled"]),
            "created_at": str(row["created_at"]),
        }
