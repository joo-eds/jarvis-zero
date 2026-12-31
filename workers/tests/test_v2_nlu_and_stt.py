"""Comprehensive v2.0 tests: honest Faster-Whisper STT (no fake 'cek status'), 35+ natural ID/EN commands, self-learning memory."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from workers.common.db_schema import init_jarvis_db, init_settings_db
from workers.common.dispatcher import CommandDispatcher
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer
from workers.productivity.p3_handlers import create_p3_state, register_p3_handlers
from workers.productivity.p4_handlers import register_handlers as register_p4_handlers
from workers.stt_parser.model_manager import ModelManager
from workers.stt_parser.normalizer import normalize_colloquial, phonetic_fold, repair_whisper_text
from workers.stt_parser.parser import ThreeLayerParser
from workers.stt_parser.transcriber import OfflineTranscriber
from workers.stt_parser.worker import SttParserWorker


def test_faster_whisper_installed_and_no_fake_cek_status(tmp_path: Path) -> None:
    import faster_whisper  # noqa: F401

    tr = OfflineTranscriber(models_dir=tmp_path, model_size="small")
    assert tr.backend_name == "model_not_ready"

    # Synthetic voiced audio without any cached model MUST return dropped=True, backend="model_not_ready", NEVER "cek status"!
    sr = 16000
    t = np.arange(sr, dtype=np.float32) / float(sr)
    voiced = 0.25 * np.sin(2 * np.pi * 240.0 * t).astype(np.float32)
    res = tr.transcribe_pcm(voiced, sample_rate=sr)
    assert res.dropped is True
    assert res.text == ""
    assert res.backend == "model_not_ready"
    assert res.error is not None and "belum terunduh" in res.error.lower()

    mm = ModelManager(models_dir=tmp_path)
    st = mm.status("small")
    assert st["stt_ready"] is False
    assert st["installed_whisper"] == []
    assert "small" in st["catalog"]["whisper"]


def test_colloquial_normalizer_and_whisper_repair() -> None:
    assert "chrome" in repair_whisper_text("eh buka krom dong")
    assert "vscode" in repair_whisper_text("jalanin vsc")
    assert "turunkan" in normalize_colloquial("kecilin dikit suaranya")
    assert "naikkan kecerahan" in normalize_colloquial("terangin layar dong")
    assert phonetic_fold("bukaa krome") == phonetic_fold("buka chrome")


def test_35_plus_natural_indonesian_and_mixed_commands(tmp_path: Path) -> None:
    os.environ["JARVIS_DATA_DIR"] = str(tmp_path)
    os.environ["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
    os.environ["JARVIS_VISION_HEADLESS"] = "1"
    os.environ["JARVIS_AUDIO_HEADLESS"] = "1"
    os.environ["JARVIS_CLIPBOARD_DISABLED"] = "1"
    paths = resolve_paths()
    init_jarvis_db(paths.jarvis_db)
    init_settings_db(paths.settings_db)

    stt = SttParserWorker()
    prod_server = JsonRpcServer(worker_name="productivity")
    prod_state = create_p3_state(paths, headless=True)
    register_p3_handlers(prod_server, prod_state)
    register_p4_handlers(prod_server, prod_state, headless=True)

    from workers.automation.worker import AutomationWorker
    auto = AutomationWorker()

    def call_worker(worker: str, method: str, params: dict[str, Any]) -> Any:
        if worker == "stt_parser":
            return stt.rpc._handlers[method](params)
        if worker == "productivity":
            return prod_server._handlers[method](params)
        if worker == "automation":
            return auto.rpc._handlers[method](params)
        raise RuntimeError(f"Unexpected worker {worker}.{method}")

    dispatcher = CommandDispatcher(
        db_path=paths.jarvis_db,
        settings_db_path=paths.settings_db,
        skills_dir=Path(__file__).resolve().parents[2] / "skills",
        vault_dir=paths.vault_dir,
        call_worker=call_worker,
        skip_screenshot_delay=True,
    )

    natural_cases = [
        ("eh buka chrome dong", "app_open"),
        ("buka gugel krom", "app_open"),
        ("jalanin vsc", "app_open"),
        ("buka notepad", "app_open"),
        ("open explorer", "app_open"),
        ("buka kalkulator", "app_open"),
        ("tutup notepad", "app_close"),
        ("close chrome", "app_close"),
        ("kecilin dikit suaranya", "win_volume"),
        ("naikkan volume", "win_volume"),
        ("atur volume 40 persen", "win_volume"),
        ("bisuin suara", "win_volume"),
        ("unmute volume", "win_volume"),
        ("redupin layar", "win_brightness"),
        ("terangin layar dong", "win_brightness"),
        ("atur brightness 65 persen", "win_brightness"),
        ("pause musik", "win_media"),
        ("lagu selanjutnya", "win_media"),
        ("lagu sebelumnya", "win_media"),
        ("snap jendela ke kiri", "win_window"),
        ("geser jendela ke kanan", "win_window"),
        ("minimize semua jendela", "win_window"),
        ("maximize jendela", "win_window"),
        ("jam berapa sekarang", "time_now"),
        ("tanggal berapa sekarang", "time_now"),
        ("what time is it", "time_now"),
        ("cek baterai laptop", "sys_info"),
        ("status sistem", "sys_info"),
        ("cek cpu dan ram", "sys_info"),
        ("hitung 25 kali 48", "calc_eval"),
        ("berapa 120 + 80", "calc_eval"),
        ("set timer 5 menit", "timer_set"),
        ("pasang timer 30 detik", "timer_set"),
        ("aktifkan mode kerja", "routine_run"),
        ("kalau aku bilang mode ngoding, buka vscode terus atur volume 30 lalu mulai fokus 45 menit", "routine_create"),
        ("buat catatan belanja susu roti", "note_create"),
        ("ingatkan minum air 20 menit lagi", "reminder_create"),
    ]

    passed = 0
    failures: list[str] = []
    for phrase, expected_intent in natural_cases:
        parsed = stt.parser.parse(phrase)
        if parsed.intent != expected_intent or parsed.disambiguate:
            failures.append(f"PARSE {phrase!r}: got {parsed.intent} (disambig={parsed.disambiguate}, conf={parsed.confidence:.2f}), expected {expected_intent}")
            continue
        res = dispatcher.execute(phrase, confirmed=True, skip_tts=True)
        if res["status"] not in ("ok", "info"):
            failures.append(f"EXEC {phrase!r}: status={res['status']} msg={res['message']!r}")
            continue
        passed += 1

    assert not failures, f"Natural command failures ({passed}/{len(natural_cases)}):\n" + "\n".join(failures)
    assert passed == len(natural_cases)

    # Self-learning memory: teach a custom slang phrase and verify instant Layer 0 recall
    stt.parser.corrections.learn("gas kerja dong", "routine_run", {"routine_name": "mode kerja"})
    recalled = stt.parser.parse("gas kerja dong")
    assert recalled.intent == "routine_run"
    assert recalled.layer == "learned_memory"
    assert recalled.confidence >= 0.95

    # Smart fallback cards returned when command is completely unrecognized
    fb = dispatcher.execute("blorpy zingwobble flarn", skip_tts=True)
    assert fb["status"] == "disambiguate"
    assert any("web" in str(c.get("title", "")).lower() for c in fb.get("cards", []))
