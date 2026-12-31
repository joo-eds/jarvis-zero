"""TDD & integration tests for Phase 3 productivity modules & worker (T13-T16)."""

from __future__ import annotations

import ast
import base64
import io
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from workers.common.paths import resolve_paths
from workers.productivity.ask_file import AskFileAnalyzer
from workers.productivity.autotype import AutoTyper
from workers.productivity.clipboard import ClipboardManager, detect_sensitive_clipboard
from workers.productivity.docx_gen import DocxGenerator
from workers.productivity.notes import NotesManager
from workers.productivity.reminders import ReminderManager, compute_next_recurrence, format_iso_utc
from workers.productivity.screenshot import ScreenshotManager
from workers.productivity.vault import VaultManager
from workers.productivity.worker import ProductivityWorker


def test_reminders_recurrence_catchup_snooze_complete_delete_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    rm = ReminderManager(db_path)

    base = datetime(2026, 6, 1, 8, 0, 0, tzinfo=timezone.utc)
    # 2026-06-01 is a Monday
    assert compute_next_recurrence(base, "DAILY") == "2026-06-02T08:00:00Z"
    assert compute_next_recurrence(base, "WEEKLY:MON") == "2026-06-08T08:00:00Z"
    assert compute_next_recurrence(base, "INTERVAL:15m") == "2026-06-01T08:15:00Z"

    # Reboot/sleep catch-up: create an overdue recurring reminder + an already-due one-shot
    overdue_time = format_iso_utc(base - timedelta(hours=3))
    r1 = rm.create("Standup meeting", overdue_time, recurrence_rule="DAILY")
    r2 = rm.create("Minum air", format_iso_utc(base))

    due = rm.check_due(now=base, overdue_grace_s=5.0)
    assert len(due) == 2

    by_id = {d["id"]: d for d in due}
    assert by_id[r1["id"]]["status"] == "missed"
    assert by_id[r1["id"]]["missed"] is True
    assert by_id[r1["id"]]["next_occurrence"]["due_at"] == "2026-06-02T05:00:00Z"
    assert by_id[r2["id"]]["status"] == "fired"
    assert by_id[r2["id"]]["missed"] is False

    # Snooze 15m -> pending again
    snoozed = rm.snooze(r1["id"], minutes=15, now=base)
    assert snoozed["status"] == "pending"
    assert snoozed["due_at"] == "2026-06-01T08:15:00Z"

    # Complete & restore status (Undo)
    completed = rm.complete(r2["id"])
    assert completed["status"] == "completed"
    restored_status = rm.restore_status(r2["id"], completed["undo_state"]["params"]["status"])
    assert restored_status["status"] == "fired"

    # Delete & Undo restore
    deleted = rm.delete(r2["id"])
    assert deleted["deleted"] is True
    assert rm.get(r2["id"]) is None
    restored = rm.restore(deleted["undo_state"]["params"]["snapshot"])
    assert restored["id"] == r2["id"]
    assert restored["message"] == "Minum air"


def test_notes_markdown_tags_fts5_append_and_trash_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    nm = NotesManager(db_path, vault_dir)

    created = nm.create(
        content="Sprint planning untuk modul telemetry #jarvis #sprint-3\nEvaluasi performa parser.",
    )
    note_path = Path(created["file_path"])
    assert note_path.exists()
    assert note_path.parent == vault_dir / "notes"
    assert note_path.suffix == ".md"
    assert "jarvis" in created["tags"]
    assert "sprint-3" in created["tags"]

    # Append text + verify FTS5 search + Undo append
    appended = nm.append_note(created["id"], "Tambahan catatan #urgent deploy besok")
    assert "urgent" in appended["tags"]
    assert "deploy besok" in note_path.read_text(encoding="utf-8")

    hits = nm.search_notes("telemetry")
    assert len(hits) == 1
    assert hits[0]["id"] == created["id"]

    reverted = nm.restore_content(
        note_id=appended["undo_state"]["params"]["id"],
        previous_raw=appended["undo_state"]["params"]["previous_raw"],
        previous_tags=appended["undo_state"]["params"]["previous_tags"],
        previous_preview=appended["undo_state"]["params"]["previous_preview"],
        previous_updated_at=appended["undo_state"]["params"]["previous_updated_at"],
    )
    assert "urgent" not in reverted["tags"]
    assert "deploy besok" not in note_path.read_text(encoding="utf-8")

    # Soft delete -> moves to Vault/trash/ + Undo restore moves back
    deleted = nm.delete_note(created["id"])
    trash_path = Path(deleted["trash_path"])
    assert not note_path.exists()
    assert trash_path.exists()
    assert trash_path.parent == vault_dir / "trash"
    assert nm.get(created["id"]) is None

    restored = nm.restore_note(
        deleted["undo_state"]["params"]["snapshot"],
        trash_path=deleted["undo_state"]["params"]["trash_path"],
    )
    assert restored["id"] == created["id"]
    assert note_path.exists()
    assert not trash_path.exists()

    # Path containment: note.restore rejects outside Vault/notes or outside Vault/trash
    outside_note = tmp_path / "evil.md"
    outside_trash = tmp_path / "evil_trash.md"
    outside_trash.write_text("evil", encoding="utf-8")
    with pytest.raises(ValueError):
        nm.restore_note({**deleted["undo_state"]["params"]["snapshot"], "file_path": str(outside_note)})
    with pytest.raises(ValueError):
        nm.restore_note(deleted["undo_state"]["params"]["snapshot"], trash_path=str(outside_trash))
    with pytest.raises(ValueError):
        nm.restore_note(
            {**deleted["undo_state"]["params"]["snapshot"], "file_path": str(vault_dir / "notes" / ".." / "escape.md")}
        )


def test_clipboard_500_cap_pinned_retention_dedupe_and_secret_filter(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"

    # Secret detection tests
    secrets = [
        ("AKIAIOSFODNN7EXAMPLE", ""),
        ("ghp_1234567890abcdefghij1234567890", ""),
        ("sk-proj-abcdefghijklmnopqrstuvwxyz12345", ""),
        ("sk_live_51H7xABCDEF1234567890", ""),
        ("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.aaa.bbb", ""),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", ""),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow...", ""),
        ("password=SuperSecretValue123", ""),
        ('password="SuperSecretPassword123"', ""),
        ('{"access_token": "tok_abcdef123456"}', ""),
        ("client_secret: 'csec_xyz987654'", ""),
        ("refresh_token=rtok_1234567890", ""),
        ("api_key: my_secret_token_999", ""),
        ("regular copied text", "Bitwarden - Vault"),
        ("regular copied text", "1Password"),
        ("regular copied text", "KeePassXC"),
    ]
    for text, win in secrets:
        flagged, reason = detect_sensitive_clipboard(text, source_window=win)
        assert flagged is True, f"Expected secret skip for {text!r} / {win!r}"
        assert reason is not None

    cm = ClipboardManager(db_path, max_items=500)
    for text, win in secrets:
        res = cm.inject(text, source_window=win)
        assert res["stored"] is False
        assert res["skipped"] is True

    # Insert 1 pinned item first, then 505 unpinned items -> total must stay 500 and pinned item MUST survive!
    pinned_item = cm.inject("CRITICAL_PINNED_SNIPPET")
    assert pinned_item["stored"] is True
    cm.pin(pinned_item["id"], pinned=True)

    # Deduplication check
    dup = cm.inject("CRITICAL_PINNED_SNIPPET")
    assert dup["deduplicated"] is True
    assert dup["id"] == pinned_item["id"]

    for i in range(505):
        res = cm.inject(f"clip entry #{i} payload")
        assert res["stored"] is True

    all_items = cm.list_items(limit=600)
    assert len(all_items) == 500
    assert any(it["id"] == pinned_item["id"] and it["pinned"] is True for it in all_items)
    # Oldest unpinned items (#0..#5) were evicted
    texts = {it["content_text"] for it in all_items}
    assert "clip entry #0 payload" not in texts
    assert "clip entry #504 payload" in texts

    # FTS5 search
    found = cm.search("504")
    assert len(found) == 1
    assert found[0]["content_text"] == "clip entry #504 payload"


def test_screenshot_fullscreen_and_region_headless(tmp_path: Path) -> None:
    from PIL import Image

    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    sm = ScreenshotManager(db_path, vault_dir, headless=True)

    full = sm.capture(mode="fullscreen")
    assert full["mode"] == "fullscreen"
    assert Path(full["file_path"]).exists()
    assert full["category"] == "screenshot"
    raw_thumb = base64.b64decode(full["thumbnail_b64"])
    with Image.open(io.BytesIO(raw_thumb)) as thumb_img:
        assert thumb_img.width <= 320

    reg = sm.capture(mode="region", region={"x": 10, "y": 20, "w": 200, "h": 120})
    assert reg["mode"] == "region"
    assert reg["width"] == 200
    assert reg["height"] == 120
    with Image.open(reg["file_path"]) as reg_img:
        assert reg_img.size == (200, 120)

    with pytest.raises(ValueError):
        sm.capture(mode="region", region={"x": 0, "y": 0, "w": 0, "h": 100})


def test_vault_dual_index_trash_undo_and_ask_file_all_formats(tmp_path: Path) -> None:
    import docx
    import fitz
    from PIL import Image

    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    user_docs = tmp_path / "UserDocs"
    user_docs.mkdir()
    (vault_dir / "docs").mkdir(parents=True, exist_ok=True)
    (vault_dir / "notes").mkdir(parents=True, exist_ok=True)

    # Vault file
    txt_file = vault_dir / "notes" / "architecture_notes.txt"
    txt_file.write_text(
        "Arc reactor telemetry module tracks thermal limits.\n"
        "Telemetry pipeline logs latency metrics every second.\n"
        "ERROR: thermal spike detected in coolant loop.\n",
        encoding="utf-8",
    )

    # External read-only user file
    ext_file = user_docs / "external_budget.csv"
    ext_file.write_text("item,cost\nReactor,5000\nSensor,300\n", encoding="utf-8")

    # PDF file
    pdf_file = vault_dir / "docs" / "manual.pdf"
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text((72, 72), "JARVIS Zero Diagnostic Manual\nCalibrate double clap threshold.")
    pdf_doc.save(str(pdf_file))
    pdf_doc.close()

    # DOCX file
    docx_file = vault_dir / "docs" / "spec.docx"
    wdoc = docx.Document()
    wdoc.add_heading("Phase 3 Spec", level=1)
    wdoc.add_paragraph("Offline productivity suite without LLM.")
    wdoc.save(str(docx_file))

    # Image file
    img_file = vault_dir / "screenshots" / "sample.png"
    img_file.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (320, 180), color=(0, 229, 255)).save(img_file)

    vm = VaultManager(db_path, vault_dir, user_dirs=[user_docs])
    idx_res = vm.index_vault(include_user_dirs=True)
    assert idx_res["indexed"] >= 5

    vault_hits = vm.search("architecture_notes")
    assert any(h["file_path"] == str(txt_file) and h["read_only"] is False for h in vault_hits)

    ext_hits = vm.search("external_budget")
    assert any(h["file_path"] == str(ext_file) and h["read_only"] is True for h in ext_hits)

    # Refuses deleting read-only external file
    with pytest.raises(PermissionError):
        vm.soft_delete(str(ext_file))
    assert ext_file.exists()

    # Soft delete Vault file + restore via Undo
    del_res = vm.soft_delete(str(txt_file))
    assert not txt_file.exists()
    assert Path(del_res["trash_path"]).exists()

    vm.restore_file(
        del_res["undo_state"]["params"]["snapshot"],
        trash_path=del_res["undo_state"]["params"]["trash_path"],
    )
    assert txt_file.exists()

    # Path containment: vault.restore rejects destinations outside Vault or trash sources outside Vault/trash
    with pytest.raises(ValueError):
        vm.restore_file({**del_res["undo_state"]["params"]["snapshot"], "file_path": str(tmp_path / "outside.txt")})
    with pytest.raises(ValueError):
        vm.restore_file(del_res["undo_state"]["params"]["snapshot"], trash_path=str(ext_file))
    with pytest.raises(ValueError):
        vm.restore_file(
            {**del_res["undo_state"]["params"]["snapshot"], "file_path": str(vault_dir / ".." / "escape.txt")}
        )

    # vault.toggle_pin toggles pinned state and raises ValueError if missing
    pinned_hit = vm.search("architecture_notes")[0]
    toggled_on = vm.toggle_pin(pinned_hit["id"])
    assert toggled_on == {"id": pinned_hit["id"], "pinned": True}
    toggled_off = vm.toggle_pin(pinned_hit["id"])
    assert toggled_off == {"id": pinned_hit["id"], "pinned": False}
    with pytest.raises(ValueError):
        vm.toggle_pin(999999)

    # Ask File tests across TXT, PDF, DOCX, CSV, Image
    af = AskFileAnalyzer()
    txt_res = af.analyze(txt_file, search_pattern=r"thermal\s+\w+", top_k_keywords=5)
    assert txt_res["file_type"] == "text"
    assert txt_res["match_count"] == 2
    assert txt_res["matches"][0]["line"] == 1
    assert any(kw["term"] in ("telemetry", "thermal") for kw in txt_res["keywords"])

    pdf_res = af.analyze(pdf_file, search_pattern="double clap")
    assert pdf_res["file_type"] == "pdf"
    assert pdf_res["pages"] == 1
    assert pdf_res["match_count"] == 1

    docx_res = af.analyze(docx_file, search_pattern="Offline")
    assert docx_res["file_type"] == "docx"
    assert docx_res["match_count"] == 1

    csv_res = af.analyze(ext_file)
    assert csv_res["file_type"] == "csv"
    assert "Reactor" in csv_res["preview"]

    img_res = af.analyze(img_file)
    assert img_res["file_type"] == "image"
    assert img_res["dimensions"] == {"width": 320, "height": 180}


def test_docx_generator_all_4_templates(tmp_path: Path) -> None:
    import docx

    db_path = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    gen = DocxGenerator(db_path, vault_dir)

    r1 = gen.generate(
        "rapat",
        title="Rapat Mingguan Phase 3",
        data={
            "attendees": ["Tony", "Pepper"],
            "agenda": ["Review M2", "Deploy HUD"],
            "decisions": ["Zero LLM verified"],
            "action_items": [{"task": "Run pytest", "owner": "Tony", "due": "2026-06-05"}],
        },
    )
    r2 = gen.generate(
        "laporan",
        title="Laporan Performa",
        data={
            "author": "JARVIS",
            "summary": "Semua metrik normal.",
            "sections": [{"heading": "Latency", "body": "Parser < 5ms."}],
            "metrics": [{"Metric": "RAM", "Value": "240 MB"}],
        },
    )
    r3 = gen.generate(
        "surat",
        title="Undangan Demo",
        data={
            "sender": "Tim JARVIS",
            "recipient": "Engineering Lead",
            "body": "Mohon hadir pada demo Phase 3.",
        },
    )
    r4 = gen.generate(
        "tabel",
        title="Ekspor Tabel",
        data={"csv_text": "Nama,Skor\nAlpha,98\nBeta,95\n"},
    )

    for res in (r1, r2, r3, r4):
        p = Path(res["file_path"])
        assert p.exists()
        assert p.parent == vault_dir / "docs"
        opened = docx.Document(str(p))
        assert len(opened.paragraphs) > 0

    opened_t = docx.Document(r4["file_path"])
    assert len(opened_t.tables) == 1
    assert opened_t.tables[0].cell(1, 0).text == "Alpha"


def test_autotype_safety_gates_newlines_and_esc_abort() -> None:
    typer = AutoTyper(headless=True)

    # Rejects prev_hwnd=0 and self_hwnd
    bad_zero = typer.type_text("hello", prev_hwnd=0)
    assert bad_zero["typed"] is False
    assert "error" in bad_zero

    bad_self = typer.type_text("hello", prev_hwnd=12345, self_hwnd=12345)
    assert bad_self["typed"] is False
    assert "error" in bad_self

    # Mandatory confirmation guard when len(text) > 100
    long_text = "A" * 101
    blocked = typer.type_text(long_text, prev_hwnd=999, confirmed=False)
    assert blocked["typed"] is False
    assert blocked["needs_confirm"] is True
    assert blocked["chars_typed"] == 0

    allowed = typer.type_text(long_text, prev_hwnd=999, confirmed=True)
    assert allowed["typed"] is True
    assert allowed["chars_typed"] == 101

    # Newlines map to <RETURN>
    multiline = typer.type_text("baris 1\r\nbaris 2", prev_hwnd=999)
    assert multiline["typed"] is True
    assert "<RETURN>" in multiline["events"]

    # Esc / abort_flag stops mid-stream immediately
    abort_evt = threading.Event()
    count_seen = 0

    def _on_char(_ch: str) -> None:
        nonlocal count_seen
        count_seen += 1
        if count_seen >= 3:
            abort_evt.set()

    aborted = typer.type_text("1234567890", prev_hwnd=999, abort_flag=abort_evt, on_char=_on_char)
    assert aborted["typed"] is False
    assert aborted["aborted"] is True
    assert aborted["chars_typed"] == 3


def test_productivity_worker_subprocess_ndjson_and_clean_thread_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_PRODUCTIVITY_HEADLESS", "1")

    # Direct thread shutdown < 100ms check + WinControlsManager timer cleanup check
    worker = ProductivityWorker(headless=True)
    worker.start_background_threads()
    win_controls = worker._p4_handles.get("win_controls")
    if win_controls is not None:
        win_controls.timer_start(label="ShutdownTest", seconds=30.0)
        assert len(win_controls._timer_handles) == 1
    t0 = time.monotonic()
    worker.stop_background_threads(timeout_s=0.09)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 100.0
    assert worker.rpc.stop_event.is_set()
    if win_controls is not None:
        assert len(win_controls._timer_handles) == 0

    # Live subprocess JSON-RPC 2.0 roundtrip
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path / "subproc")
    env["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
    repo_root = Path(__file__).resolve().parents[2]
    env["PYTHONPATH"] = str(repo_root)

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "note.create", "params": {"content": "Subprocess test #ndjson"}},
        {"jsonrpc": "2.0", "id": 3, "method": "note.search", "params": {"query": "ndjson"}},
        {"jsonrpc": "2.0", "id": 4, "method": "screenshot.capture", "params": {"mode": "fullscreen"}},
        {"jsonrpc": "2.0", "id": 5, "method": "docx.generate", "params": {"template": "rapat", "title": "RPC Rapat"}},
        {"jsonrpc": "2.0", "id": 6, "method": "vault.search", "params": {"query": "RPC Rapat"}},
        {"jsonrpc": "2.0", "id": 7, "method": "vault.toggle_pin", "params": {"id": 1}},
        {"jsonrpc": "2.0", "id": 8, "method": "autotype.type_text", "params": {"text": "X" * 105, "prev_hwnd": 42}},
        {"jsonrpc": "2.0", "id": 9, "method": "shutdown", "params": {}},
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"

    proc = subprocess.run(
        [sys.executable, "-u", "-m", "workers.productivity.worker"],
        input=stdin_payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(repo_root),
        timeout=10.0,
    )
    assert proc.returncode == 0
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {msg["id"]: msg for msg in lines if "id" in msg}
    assert by_id[1]["result"]["status"] == "ok"
    assert by_id[1]["result"]["worker"] == "productivity"
    assert "ndjson" in by_id[2]["result"]["tags"]
    assert by_id[3]["result"]["count"] == 1
    assert Path(by_id[4]["result"]["file_path"]).exists()
    assert Path(by_id[5]["result"]["file_path"]).exists()
    assert by_id[6]["result"]["count"] >= 1
    assert by_id[7]["result"] == {"id": 1, "pinned": True}
    assert by_id[8]["result"]["needs_confirm"] is True
    assert by_id[9]["result"] == {"bye": True}


def test_no_print_statements_in_productivity_package() -> None:
    prod_dir = Path(__file__).resolve().parents[1] / "productivity"
    for py_file in prod_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                pytest.fail(f"Forbidden print() call in {py_file}:{node.lineno}")
