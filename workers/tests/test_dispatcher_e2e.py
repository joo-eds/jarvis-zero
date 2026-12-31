"""End-to-end tests for CommandDispatcher, dispatcher_worker NDJSON RPC, and unified dev_bridge.py."""

from __future__ import annotations

import ast
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, init_settings_db
from workers.common.dispatcher import CommandDispatcher
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer
from workers.productivity.p3_handlers import create_p3_state, register_p3_handlers
from workers.productivity.p4_handlers import register_handlers as register_p4_handlers
from workers.stt_parser.worker import SttParserWorker

REPO_ROOT = Path(__file__).resolve().parents[2]


class InProcessWorkerRouter:
    """Routes dispatcher worker RPC calls directly to real in-process worker handlers."""

    def __init__(self, tmp_root: Path) -> None:
        self.tmp_root = tmp_root
        os.environ["JARVIS_DATA_DIR"] = str(tmp_root)
        os.environ["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
        os.environ["JARVIS_VISION_HEADLESS"] = "1"
        os.environ["JARVIS_AUDIO_HEADLESS"] = "1"
        os.environ["JARVIS_CLIPBOARD_DISABLED"] = "1"
        self.paths = resolve_paths()
        init_jarvis_db(self.paths.jarvis_db)
        init_settings_db(self.paths.settings_db)

        self.stt = SttParserWorker()
        self.prod_server = JsonRpcServer(worker_name="productivity")
        self.prod_state = create_p3_state(self.paths, headless=True)
        register_p3_handlers(self.prod_server, self.prod_state)
        register_p4_handlers(self.prod_server, self.prod_state, headless=True)

        from workers.vision.worker import VisionWorker
        from workers.knowledge.worker import KnowledgeWorker
        from workers.automation.worker import AutomationWorker
        from workers.devtools.worker import DevToolsWorker

        self.vision = VisionWorker(headless=True)
        self.knowledge = KnowledgeWorker()
        self.automation = AutomationWorker()
        self.devtools = DevToolsWorker()

        self.web_calls: list[tuple[str, dict[str, Any]]] = []
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def call(self, worker: str, method: str, params: dict[str, Any]) -> Any:
        self.calls.append((worker, method, dict(params)))
        if worker == "stt_parser":
            handler = self.stt.rpc._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing stt_parser method: {method}")
            return handler(params)
        if worker == "productivity":
            handler = self.prod_server._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing productivity method: {method}")
            return handler(params)
        if worker == "vision":
            handler = self.vision.rpc._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing vision method: {method}")
            return handler(params)
        if worker == "knowledge":
            handler = self.knowledge.rpc._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing knowledge method: {method}")
            return handler(params)
        if worker == "automation":
            handler = self.automation.rpc._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing automation method: {method}")
            return handler(params)
        if worker == "devtools":
            handler = self.devtools.rpc._handlers.get(method)
            if handler is None:
                raise RuntimeError(f"Missing devtools method: {method}")
            return handler(params)
        if worker == "web_oauth":
            self.web_calls.append((method, dict(params)))
            if method == "web.search":
                return {
                    "query": params.get("query", ""),
                    "count": 2,
                    "cards": [
                        {"index": 1, "title": "Result 1", "url": "https://example.com/1", "snippet": "A", "domain": "example.com"},
                        {"index": 2, "title": "Result 2", "url": "https://example.com/2", "snippet": "B", "domain": "example.com"},
                    ],
                }
            if method == "gcal.create_event":
                return {"id": "evt-1", "summary": params.get("summary"), "status": "confirmed"}
            if method == "gcal.delete_event":
                return {"deleted": True, "event_id": params.get("event_id")}
            return {"ok": True, "method": method}
        raise RuntimeError(f"Unhandled worker in router: {worker}")


def test_zero_print_in_dispatcher_modules() -> None:
    for rel in ("workers/common/dispatcher.py", "workers/common/dispatcher_worker.py"):
        path = REPO_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        prints = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
        ]
        assert not prints, f"Found print() in {rel}: {prints}"


def test_dispatcher_chained_context_disambiguation_slots_safety_undo_and_skills(tmp_path: Path) -> None:
    router = InProcessWorkerRouter(tmp_path)
    screenshot_hooks: list[str] = []
    dispatcher = CommandDispatcher(
        db_path=router.paths.jarvis_db,
        settings_db_path=router.paths.settings_db,
        skills_dir=REPO_ROOT / "skills",
        vault_dir=router.paths.vault_dir,
        call_worker=router.call,
        pre_screenshot_cb=lambda: screenshot_hooks.append("pre"),
        post_screenshot_cb=lambda: screenshot_hooks.append("post"),
        skip_screenshot_delay=True,
    )

    # 1. Chained command: create note + reminder
    res_chain = dispatcher.execute("buat catatan rapat arsitektur terus ingatkan saya 20 menit lagi", skip_tts=True)
    assert res_chain["status"] == "ok"
    assert res_chain["chained"] is True
    assert len(res_chain["steps"]) == 2
    assert res_chain["steps"][0]["intent"] == "note_create"
    assert res_chain["steps"][1]["intent"] == "reminder_create"
    assert res_chain["undo_available"] is True

    notes = router.prod_state.notes.list_notes()
    reminders = router.prod_state.reminders.list_reminders()
    assert len(notes) == 1
    assert len(reminders) == 1

    # 2. Context stack ("yang tadi") & screenshot pre/post hooks
    res_shot = dispatcher.execute("screenshot layar penuh", skip_tts=True)
    assert res_shot["status"] == "ok"
    assert screenshot_hooks == ["pre", "post"]

    ctx = router.call("stt_parser", "context.list", {})
    assert ctx["count"] >= 2
    assert ctx["items"][0]["item_type"] == "screenshot"

    res_ask = dispatcher.execute("analisis file yang tadi", skip_tts=True)
    assert res_ask["status"] == "ok"
    assert res_ask["data"]["extension"] == ".png"

    # 3. Missing slot prompt -> fill_slot completion
    res_slot = dispatcher.execute("buat catatan", skip_tts=True)
    assert res_slot["status"] == "slot_filling"
    assert res_slot["pending_intent"] == "note_create"
    assert "text" in res_slot["missing_slots"]
    assert res_slot["slot_prompt"]

    res_filled = dispatcher.fill_slot("note_create", "text", "Catatan hasil slot filling", skip_tts=True)
    assert res_filled["status"] == "ok"
    assert len(router.prod_state.notes.list_notes()) == 2

    # 4. Undo once + prevent double-undo
    res_undo1 = dispatcher.execute("batalin tadi", skip_tts=True)
    assert res_undo1["status"] == "ok"
    assert len(router.prod_state.notes.list_notes()) == 1

    res_undo2 = dispatcher.execute("undo", skip_tts=True)
    assert res_undo2["status"] == "info"
    assert "sudah di-undo" in res_undo2["message"].lower()

    # 5. Disambiguation + resolution
    res_ambig = dispatcher.execute("xyzzy blorp quux", skip_tts=True)
    assert res_ambig["status"] == "disambiguate"
    assert len(res_ambig["top_3"]) == 3
    res_resolved = dispatcher.resolve_disambiguation(1, skip_tts=True)
    assert res_resolved["status"] in ("ok", "info", "confirm_required")

    # 6. Tiered safety gates (medium + high) & prev_hwnd passthrough to autotype
    long_text = "x" * 120
    res_high = dispatcher.execute(f'ketikkan "{long_text}"', prev_hwnd=77711, confirmed=False, skip_tts=True)
    assert res_high["status"] == "confirm_required"
    assert res_high["confirm"]["risk"] == "high"

    res_high_ok = dispatcher.execute(f'ketikkan "{long_text}"', prev_hwnd=77711, confirmed=True, skip_tts=True)
    assert res_high_ok["status"] == "ok"
    assert res_high_ok["prev_hwnd"] == 77711
    assert res_high_ok["data"]["prev_hwnd"] == 77711
    assert res_high_ok["data"]["chars_typed"] == 120

    # Undo after irreversible action returns explicit Indonesian message
    res_undo_irrev = dispatcher.undo()
    assert res_undo_irrev["status"] == "info"
    assert "tidak dapat di-undo" in res_undo_irrev["message"].lower()

    # Medium risk gate (e.g. gcal_create)
    res_med = dispatcher.execute("jadwalkan meeting besok jam 2 siang", confirmed=False, skip_tts=True)
    assert res_med["status"] == "confirm_required"
    assert res_med["confirm"]["risk"] == "medium"
    assert res_med["confirm"]["countdown_s"] == 3

    res_med_ok = dispatcher.execute("jadwalkan meeting besok jam 2 siang", confirmed=True, skip_tts=True)
    assert res_med_ok["status"] == "ok"

    # 7. Macro expansion
    router.call(
        "productivity",
        "macro.create",
        {"trigger_phrase": "mode pagi", "steps": ["buat catatan Briefing pagi", "cek status website https://example.com"]},
    )
    res_macro = dispatcher.execute("mode pagi", skip_tts=True)
    assert res_macro["status"] == "ok"
    assert res_macro["action"] == "macro"
    assert len(res_macro["steps"]) == 2

    # 8. Bundled skills execution (quick_calc + password_gen)
    res_calc = dispatcher.execute("hitung 12 * 8", skip_tts=True)
    assert res_calc["status"] == "ok"
    assert res_calc["data"]["result"]["value"] == 96.0

    res_pwd = dispatcher.execute("buat password", skip_tts=True)
    assert res_pwd["status"] == "ok"
    assert len(res_pwd["data"]["result"]["password"]) >= 8

    # 9. Phase 5-7 worker routing via dispatcher
    note_file = router.paths.vault_dir / "notes" / "rag_seed.md"
    note_file.write_text("# JARVIS Architecture\nJARVIS Zero uses deterministic BM25 and SVD without LLMs.\n", encoding="utf-8")
    res_idx = dispatcher.execute("indeks ulang knowledge", skip_tts=True)
    assert res_idx["status"] == "ok"

    res_qa = dispatcher.execute("tanya knowledge base tentang BM25", skip_tts=True)
    assert res_qa["status"] == "ok"
    assert "BM25" in res_qa["message"]

    res_focus = dispatcher.execute("mulai mode fokus 15 menit", skip_tts=True)
    assert res_focus["status"] == "ok"
    assert res_focus["data"]["state"] == "focus"

    res_git = dispatcher.execute("cek git status", skip_tts=True)
    assert res_git["status"] == "ok"

    # 10. Skill phrase MUST NOT hijack note commands containing "berapa" or chained commands
    res_no_hijack = dispatcher.execute("buat catatan berapa biaya server", skip_tts=True)
    assert res_no_hijack["status"] == "ok"
    assert res_no_hijack["action"] == "note_create"

    notes_before = len(router.prod_state.notes.list_notes())
    res_chain_skill = dispatcher.execute("buat catatan rapat terus hitung 2 + 2", skip_tts=True)
    assert res_chain_skill["status"] == "ok"
    assert res_chain_skill["chained"] is True
    assert len(res_chain_skill["steps"]) == 2
    assert res_chain_skill["steps"][0]["intent"] == "note_create"
    assert res_chain_skill["steps"][1]["data"]["result"]["value"] == 4.0
    assert len(router.prod_state.notes.list_notes()) == notes_before + 1

    # 11. Composite chained-command Undo reverses ALL reversible steps
    notes_pre_cu = len(router.prod_state.notes.list_notes())
    rem_pre_cu = len(router.prod_state.reminders.list_reminders())
    res_cu = dispatcher.execute("buat catatan sprint planning terus ingatkan saya 15 menit lagi", skip_tts=True)
    assert res_cu["status"] == "ok"
    assert len(router.prod_state.notes.list_notes()) == notes_pre_cu + 1
    assert len(router.prod_state.reminders.list_reminders()) == rem_pre_cu + 1

    res_cu_undo = dispatcher.execute("batalin tadi", skip_tts=True)
    assert res_cu_undo["status"] == "ok"
    assert res_cu_undo["data"]["result"]["composite"] is True
    assert len(router.prod_state.notes.list_notes()) == notes_pre_cu
    assert len(router.prod_state.reminders.list_reminders()) == rem_pre_cu

    # 12. Partial chained failure STILL preserves undo_state for completed steps
    notes_pre_pf = len(router.prod_state.notes.list_notes())
    res_pf = dispatcher.execute("buat catatan sebelum error terus analisis file /nonexistent/missing.pdf", skip_tts=True)
    assert res_pf["status"] == "error"
    assert len(router.prod_state.notes.list_notes()) == notes_pre_pf + 1
    res_pf_undo = dispatcher.undo()
    assert res_pf_undo["status"] == "ok"
    assert len(router.prod_state.notes.list_notes()) == notes_pre_pf

    # 13. Macro confirm propagation (dict high-risk step & string confirm step)
    router.call(
        "productivity",
        "macro.create",
        {
            "trigger_phrase": "mode kunci",
            "steps": [
                {"worker": "productivity", "method": "win.lock", "params": {}},
            ],
        },
    )
    res_macro_cfm = dispatcher.execute("mode kunci", confirmed=False, skip_tts=True)
    assert res_macro_cfm["status"] == "confirm_required"
    assert res_macro_cfm["confirm"]["risk"] == "high"
    res_macro_ok = dispatcher.execute("mode kunci", confirmed=True, skip_tts=True)
    assert res_macro_ok["status"] == "ok"

    # 14. Card normalization for Vault vs Web search cards
    res_web = dispatcher.execute("cari di web tentang tauri v2", skip_tts=True)
    assert res_web["status"] == "ok"
    assert len(res_web["result_cards"]) == 2
    assert res_web["cards"][0]["card_type"] == "web"
    assert res_web["cards"][0]["id"] == 1
    assert res_web["cards"][0]["path"] == "https://example.com/1"
    for shot_card in res_shot["cards"]:
        assert {"id", "title", "path", "category", "size_bytes", "updated_at", "pinned"} <= set(shot_card.keys())


def test_dispatcher_worker_subprocess_ndjson(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["JARVIS_DISPATCHER_HEADLESS"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.common.dispatcher_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None

        def rpc(req_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                assert line, "dispatcher_worker closed stdout unexpectedly"
                msg = json.loads(line)
                if msg.get("id") == req_id:
                    return msg

        ping = rpc(1, "ping", {})
        assert ping["result"]["status"] == "ok"
        assert ping["result"]["worker"] == "dispatcher"

        exec_res = rpc(2, "dispatcher.execute", {"command": "hitung 7 * 6", "skip_tts": True})
        assert exec_res["result"]["status"] == "ok"
        assert exec_res["result"]["data"]["result"]["value"] == 42.0

        note_res = rpc(3, "dispatcher.execute", {"command": "buat catatan Test subprocess dispatcher", "skip_tts": True})
        assert note_res["result"]["status"] == "ok"
        assert note_res["result"]["undo_available"] is True

        undo_res = rpc(4, "dispatcher.undo", {})
        assert undo_res["result"]["status"] == "ok"

        skills_res = rpc(5, "skills.list", {})
        assert len(skills_res["result"]["skills"]) >= 2

        skill_run_res = rpc(6, "skills.run", {"skill_id": "quick_calc", "intent": "calc.eval", "params": {"expression": "3 + 4"}})
        assert skill_run_res["result"]["result"]["value"] == 7.0

        skill_tog_off = rpc(7, "skills.toggle", {"skill_id": "password_gen", "enabled": False})
        assert skill_tog_off["result"]["enabled"] is False
        skill_tog_on = rpc(8, "skills.toggle", {"skill_id": "password_gen", "enabled": True})
        assert skill_tog_on["result"]["enabled"] is True

        bye = rpc(9, "shutdown", {})
        assert bye["result"]["bye"] is True
    finally:
        proc.wait(timeout=5)
        assert proc.returncode == 0


def test_dev_bridge_fastapi_endpoints_smoke(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_BRIDGE_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_AUDIO_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_BRIDGE_LAZY_WORKERS", "1")

    if str(REPO_ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))

    import scripts.dev_bridge as dev_bridge

    dev_bridge = importlib.reload(dev_bridge)

    with TestClient(dev_bridge.app) as client:
        # 1. All 8 workers registered
        workers_resp = client.get("/api/workers")
        assert workers_resp.status_code == 200
        workers = workers_resp.json()
        names = {w["name"] for w in workers}
        assert names == {
            "audio_wake",
            "stt_parser",
            "productivity",
            "vision",
            "web_oauth",
            "knowledge",
            "automation",
            "devtools",
        }

        # 2. Settings GET & PUT with Phase 5-7 fields + invalid payload -> 400
        cfg = client.get("/api/settings").json()
        assert cfg["focus_pomodoro_min"] == 25
        cfg["focus_pomodoro_min"] = 30
        updated = client.put("/api/settings", json=cfg).json()
        assert updated["focus_pomodoro_min"] == 30

        bad_cfg = client.put("/api/settings", json={"sensitivity_multiplier": "not-a-number"})
        assert bad_cfg.status_code == 400

        # 3. Telemetry honest fields
        tel = client.get("/api/telemetry").json()
        assert tel["ram_total_mb"] > 0
        assert tel["gpu_percent"] is None
        assert len(tel["workers"]) == 8

        # 4. Direct worker RPC across workers (including lazy devtools startup)
        ping_dev = client.post("/api/worker/devtools/rpc", json={"method": "ping", "params": {}}).json()
        assert ping_dev["status"] == "ok"
        assert ping_dev["worker"] == "devtools"

        # 5. Full command -> confirm -> undo flow
        cmd_note = client.post("/api/command", json={"command": "buat catatan smoke bridge"}).json()
        assert cmd_note["status"] == "ok"
        assert cmd_note["undo_available"] is True

        cmd_undo = client.post("/api/undo", json={}).json()
        assert cmd_undo["status"] == "ok"

        cmd_confirm = client.post(
            "/api/command",
            json={"command": f'ketikkan "{"a" * 110}"', "prev_hwnd": 55555, "confirmed": False},
        ).json()
        assert cmd_confirm["status"] == "confirm_required"

        # Cancellation (approved=False) MUST NOT execute the command
        cmd_cancelled = client.post(
            "/api/confirm",
            json={"command": f'ketikkan "{"a" * 110}"', "approved": False, "prev_hwnd": 55555},
        ).json()
        assert cmd_cancelled["status"] == "info"
        assert cmd_cancelled["action"] == "cancelled"
        assert "dibatalkan" in cmd_cancelled["message"].lower()

        # Approval (approved=True) executes the command
        cmd_confirmed = client.post(
            "/api/confirm",
            json={"command": f'ketikkan "{"a" * 110}"', "approved": True, "prev_hwnd": 55555},
        ).json()
        assert cmd_confirmed["status"] == "ok"
        assert cmd_confirmed["data"]["chars_typed"] == 110

        # 6. Skills endpoints
        skills = client.get("/api/skills").json()["skills"]
        assert len(skills) >= 2
        calc_run = client.post(
            "/api/skills/quick_calc/run",
            json={"intent": "calc.eval", "params": {"expression": "10 + 5"}},
        ).json()
        assert calc_run["result"]["value"] == 15.0

        # 7. Vault, pin, sticky, context, actions, STT inject
        vault_items = client.get("/api/vault").json()
        assert len(vault_items) >= 1
        pin_res = client.post("/api/vault/pin", json={"id": vault_items[0]["id"], "pinned": True}).json()
        assert pin_res["pinned"] is True
        sticky_res = client.post("/api/vault/sticky", json={"id": "card-str-1", "title": "Holo", "content": "Test"}).json()
        assert sticky_res["title"] == "Holo"
        assert sticky_res["id"] == "card-str-1"

        ctx_res = client.get("/api/context").json()
        assert "items" in ctx_res
        actions = client.get("/api/actions").json()
        assert len(actions) >= 1

        stt_inj = client.post("/api/stt/inject", json={"text": "cek port aktif"}).json()
        assert stt_inj["text"] == "cek port aktif"
