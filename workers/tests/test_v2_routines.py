"""v2.0 tests: simple RoutineManager presets, vertical steps, natural-language parser, and CRUD."""

from __future__ import annotations

from pathlib import Path

from workers.automation.routines import RoutineManager, parse_routine_from_text


def test_routine_presets_crud_and_execution(tmp_path: Path) -> None:
    mgr = RoutineManager(db_path=tmp_path / "jarvis.db")
    presets = mgr.presets()
    assert len(presets) >= 4
    assert any("Kerja" in p["name"] for p in presets)

    saved = mgr.save_routine(
        {
            "name": "Mode Ngoding",
            "trigger_phrase": "mode ngoding",
            "steps": [
                {"type": "open_app", "value": "vscode"},
                {"type": "set_volume", "value": 30},
                {"type": "start_focus", "value": 45},
            ],
        }
    )
    assert saved["id"] is not None
    assert len(saved["steps"]) == 3

    listed = mgr.list_routines()
    assert len(listed) == 1

    ran = mgr.run_routine(routine_id=saved["id"])
    assert ran["ok_count"] == 3
    assert "3 aksi berhasil" in ran["summary"]

    toggled = mgr.toggle_routine(saved["id"], False)
    assert toggled["enabled"] is False

    assert mgr.delete_routine(saved["id"]) is True
    assert mgr.list_routines() == []


def test_parse_routine_from_natural_indonesian_sentence() -> None:
    parsed = parse_routine_from_text(
        "kalau aku bilang mode ngoding, buka vscode terus atur volume 30 lalu mulai fokus 45 menit"
    )
    assert parsed["trigger_phrase"] == "mode ngoding"
    types = [s["type"] for s in parsed["steps"]]
    assert "open_app" in types
    assert "set_volume" in types
    assert "start_focus" in types
