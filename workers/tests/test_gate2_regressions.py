"""Gate 2 adversarial regression tests for confirmed backend, security, and edge-case defects."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from workers.automation.triggers import TriggerEngine
from workers.common.db_schema import connect_jarvis_db
from workers.common.dispatcher import CommandDispatcher
from workers.common.paths import resolve_paths
from workers.devtools.worker import DevToolsWorker
from workers.knowledge.graph import KnowledgeGraph
from workers.knowledge.retriever import HybridRetriever
from workers.knowledge.watcher import SmartVaultWatcher
from workers.productivity.clipboard import ClipboardManager
from workers.productivity.notes import NotesManager
from workers.productivity.vault import VaultManager
from workers.productivity.worker import ProductivityWorker
from workers.stt_parser.worker import SttParserWorker
from skills.quick_calc.skill import convert_units, safe_calculate

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_dev_run_script_cannot_override_allowed_roots_via_rpc_params(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SPEC 2.8: Caller-supplied params['allowed_roots'] must NOT bypass server-enforced script allowlist."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(parents=True)
    outside_script = outside_dir / "arbitrary.py"
    outside_script.write_text("print('BYPASSED')\n", encoding="utf-8")

    dw = DevToolsWorker()
    with pytest.raises(PermissionError):
        dw._handle_run_script(
            {
                "script_path": str(outside_script),
                "allowed_roots": [str(outside_dir)],
                "confirmed": True,
            }
        )


def test_dev_tail_log_blocks_arbitrary_files_outside_allowed_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """dev.tail_log must restrict readable files to repo/vault/data logs rather than arbitrary filesystem paths."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_text("SENSITIVE_SECRET", encoding="utf-8")

    dw = DevToolsWorker()
    with pytest.raises(PermissionError):
        dw._handle_tail_log({"path": str(outside_secret), "lines": 10})


def test_vault_restore_rejects_paths_outside_vault_and_trash(tmp_path: Path) -> None:
    """vault.restore must validate that trash_path is inside Vault/trash and destination is inside Vault."""
    db = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)

    victim = outside / "victim.txt"
    victim.write_text("DO_NOT_MOVE", encoding="utf-8")
    evil_dest = outside / "moved.txt"

    vm = VaultManager(db, vault_dir)
    with pytest.raises((PermissionError, ValueError)):
        vm.restore_file(
            {"title": "evil", "file_path": str(evil_dest), "category": "doc", "size_bytes": 11},
            trash_path=str(victim),
        )
    assert victim.exists()
    assert not evil_dest.exists()


def test_note_restore_rejects_paths_outside_notes_and_trash(tmp_path: Path) -> None:
    """note.restore must validate that trash_path is inside Vault/trash and destination is inside Vault/notes."""
    db = tmp_path / "jarvis.db"
    vault_dir = tmp_path / "Vault"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)

    victim = outside / "victim.txt"
    victim.write_text("DO_NOT_MOVE", encoding="utf-8")
    evil_dest = outside / "evil_note.md"

    nm = NotesManager(db, vault_dir)
    with pytest.raises((PermissionError, ValueError)):
        nm.restore_note(
            {"id": 999, "title": "evil", "file_path": str(evil_dest)},
            trash_path=str(victim),
        )
    assert victim.exists()
    assert not evil_dest.exists()


def test_clipboard_blocks_quoted_and_json_credentials(tmp_path: Path) -> None:
    """SPEC 2.3: Secret filter must reject quoted assignments and JSON credential tokens."""
    cm = ClipboardManager(tmp_path / "clip.db")

    res_quoted = cm.inject('password="SuperSecretPassword123"')
    assert res_quoted.get("skipped") is True

    res_json = cm.inject('{"access_token": "tok_abcdef123456"}')
    assert res_json.get("skipped") is True


def test_quick_calc_round_and_domain_error_normalization() -> None:
    """quick_calc must support 2-arg round() and raise ValueError (not OverflowError/ZeroDivisionError/TypeError)."""
    assert safe_calculate("round(3.14159, 2)") == 3.14

    for bad_expr in ("10**1000", "1 / 0", "1 // 0", "1 % 0", "0 ** -1", "(-1) ** 0.5"):
        with pytest.raises(ValueError):
            safe_calculate(bad_expr)

    with pytest.raises(ValueError):
        convert_units(float("nan"), "m", "km")


def test_dispatcher_does_not_hijack_non_skill_or_chained_commands_containing_skill_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Substring skill phrase matching must not hijack note creation or chained commands."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_AUDIO_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_STT_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_PRODUCTIVITY_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_CLIPBOARD_DISABLED", "1")

    paths = resolve_paths()
    stt = SttParserWorker()
    prod = ProductivityWorker()
    workers = {"stt_parser": stt.rpc._handlers, "productivity": prod.rpc._handlers}
    disp = CommandDispatcher(
        db_path=paths.jarvis_db,
        settings_db_path=paths.settings_db,
        skills_dir=REPO_ROOT / "skills",
        vault_dir=paths.vault_dir,
        call_worker=lambda w, m, p: workers[w][m](p),
        skip_screenshot_delay=True,
    )

    res_note = disp.execute("buat catatan berapa biaya server", skip_tts=True)
    assert res_note["status"] == "ok"
    assert res_note["action"] == "note_create"

    res_chain = disp.execute("buat catatan rapat terus hitung 2 + 2", skip_tts=True)
    assert res_chain["status"] == "ok"
    assert res_chain["chained"] is True


def test_dispatcher_chained_reversible_steps_undo_and_partial_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Undo after a multi-step reversible chain (or partial failure) should not orphan committed step 1."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_AUDIO_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_STT_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_PRODUCTIVITY_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_CLIPBOARD_DISABLED", "1")

    paths = resolve_paths()
    stt = SttParserWorker()
    prod = ProductivityWorker()
    workers = {"stt_parser": stt.rpc._handlers, "productivity": prod.rpc._handlers}
    disp = CommandDispatcher(
        db_path=paths.jarvis_db,
        settings_db_path=paths.settings_db,
        skills_dir=REPO_ROOT / "skills",
        vault_dir=paths.vault_dir,
        call_worker=lambda w, m, p: workers[w][m](p),
        skip_screenshot_delay=True,
    )

    disp.execute("buat catatan satu terus buat catatan dua", skip_tts=True)
    assert workers["productivity"]["note.list"]({})["count"] == 2
    disp.undo()
    assert workers["productivity"]["note.list"]({})["count"] == 0


def test_dispatcher_macro_propagates_confirm_required_and_sleep_risk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Macro steps must propagate confirm_required, and 'tidurkan laptop' must not misroute to undo."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_AUDIO_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_STT_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_PRODUCTIVITY_HEADLESS", "1")
    monkeypatch.setenv("JARVIS_CLIPBOARD_DISABLED", "1")

    paths = resolve_paths()
    stt = SttParserWorker()
    prod = ProductivityWorker()
    workers = {"stt_parser": stt.rpc._handlers, "productivity": prod.rpc._handlers}
    disp = CommandDispatcher(
        db_path=paths.jarvis_db,
        settings_db_path=paths.settings_db,
        skills_dir=REPO_ROOT / "skills",
        vault_dir=paths.vault_dir,
        call_worker=lambda w, m, p: workers[w][m](p),
        skip_screenshot_delay=True,
    )

    workers["productivity"]["note.create"]({"content": "penting"})
    workers["productivity"]["macro.create"]({"trigger_phrase": "clean", "steps": ["hapus catatan penting"]})
    m_res = disp.execute("clean", confirmed=False, skip_tts=True)
    assert m_res["status"] == "confirm_required"

    sleep_res = disp.execute("tidurkan laptop", confirmed=False, skip_tts=True)
    assert sleep_res["status"] == "confirm_required"


def test_knowledge_scan_once_survives_corrupt_pdf(tmp_path: Path) -> None:
    """A single corrupt PDF in Vault must not crash knowledge.index_vault (scan_once)."""
    vault = tmp_path / "Vault"
    notes = vault / "notes"
    notes.mkdir(parents=True)
    (notes / "good.md").write_text("# Valid Note\nJarvis knowledge engine works offline.", encoding="utf-8")
    (notes / "corrupt.pdf").write_bytes(b"%PDF-1.4\ncorrupted garbage")

    db = tmp_path / "jarvis.db"
    ret = HybridRetriever(db)
    kg = KnowledgeGraph(db)
    watcher = SmartVaultWatcher(vault, ret, kg)

    res = watcher.scan_once()
    assert any(p.endswith("good.md") for p in res["indexed_files"])


def test_automation_trigger_engine_survives_invalid_regex_rule(tmp_path: Path) -> None:
    """create_rule rejects malformed regex upfront, and evaluate_tick survives legacy/corrupt DB regex rows."""
    db = tmp_path / "jarvis.db"
    te = TriggerEngine(db)

    with pytest.raises(ValueError):
        te.create_rule("bad_rx", "clipboard_regex", {"pattern": "[unclosed"}, {"notify": "bad"})

    # Simulate a legacy/corrupt DB row with an invalid regex bypassing create_rule validation
    conn = connect_jarvis_db(db)
    try:
        conn.execute(
            """
            INSERT INTO automation_rules (name, trigger_type, trigger_config_json, action_json, cooldown_s, enabled, last_fired_at)
            VALUES (?, ?, ?, ?, ?, ?, NULL)
            """,
            ("legacy_bad_rx", "clipboard_regex", json.dumps({"pattern": "[unclosed"}), json.dumps({"notify": "bad"}), 60, 1),
        )
        conn.commit()
    finally:
        conn.close()

    te.create_rule("good_cpu", "cpu_gt", {"threshold": 50}, {"notify": "high cpu"})

    events = te.evaluate_tick({"cpu_percent": 90.0, "clipboard_text": "hello"})
    assert len(events) == 1
    assert events[0]["name"] == "good_cpu"
