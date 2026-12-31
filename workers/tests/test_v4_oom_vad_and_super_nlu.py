"""JARVIS Zero v4.0 regression suite: zero RPC timeout, ONNX cache/mini-batch, Whisper OOM fallback, real-mic VAD, 6 new intents, NSIS skills & PDH-safe psutil."""

from __future__ import annotations

import json
import os
import sys
import time
import types
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from workers.common.db_schema import init_jarvis_db, init_settings_db
from workers.common.dispatcher import CommandDispatcher
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer
from workers.productivity.p3_handlers import create_p3_state, register_p3_handlers
from workers.productivity.p4_handlers import register_handlers as register_p4_handlers
from workers.productivity.win_controls import WinControlsManager
from workers.stt_parser.model_manager import get_memory_budget
from workers.stt_parser.parser import ThreeLayerParser
from workers.stt_parser.semantic_nlu import OnnxSemanticMatcher
from workers.stt_parser.transcriber import OfflineTranscriber
from workers.stt_parser.vad import FRAME_SAMPLES, SAMPLE_RATE, SileroVadSession
from workers.web_oauth import web_tools


def _make_soft_speech(duration_s: float, rms_target: float = 0.0032, freq_hz: float = 210.0) -> np.ndarray:
    n = int(duration_s * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / float(SAMPLE_RATE)
    raw = 0.65 * np.sin(2 * np.pi * freq_hz * t) + 0.35 * np.sin(2 * np.pi * 2.4 * freq_hz * t)
    cur_rms = float(np.sqrt(np.mean(raw * raw)))
    return (raw * (rms_target / max(cur_rms, 1e-9))).astype(np.float32)


def test_async_onnx_parser_boots_fast_even_when_onnx_slow(tmp_path: Path, monkeypatch) -> None:
    def slow_load(self, _phrases):  # noqa: ARG001
        time.sleep(2.5)
        return False

    monkeypatch.setattr(OnnxSemanticMatcher, "load_if_available", slow_load)
    t0 = time.perf_counter()
    parser = ThreeLayerParser(models_dir=tmp_path, async_onnx=True)
    elapsed_s = time.perf_counter() - t0
    assert elapsed_s < 1.2, f"ThreeLayerParser blocked on ONNX for {elapsed_s:.2f}s"
    res = parser.parse("jam berapa sekarang")
    assert res.intent == "time_now"


def test_onnx_matcher_skips_low_commit_and_caches_minibatches(tmp_path: Path, monkeypatch) -> None:
    emb_dir = tmp_path / "multilingual-minilm-onnx"
    emb_dir.mkdir(parents=True)
    (emb_dir / "model_quantized.onnx").write_bytes(b"fake-onnx")
    (emb_dir / "tokenizer.json").write_text("{}", encoding="utf-8")

    phrases = [(f"contoh {i} intent {k}", f"intent_{k}") for k in range(3) for i in range(12)]

    # 1. Low commit budget skips ONNX cleanly
    monkeypatch.setattr("workers.stt_parser.semantic_nlu._available_commit_gb", lambda: 1.0)
    m_low = OnnxSemanticMatcher(models_dir=tmp_path)
    assert m_low.load_if_available(phrases) is False
    assert m_low.ready is False

    # 2. Sufficient commit budget encodes in mini-batches <= 8, max 4 samples/intent, writes .npz cache
    monkeypatch.setattr("workers.stt_parser.semantic_nlu._available_commit_gb", lambda: 4.0)
    batch_sizes: list[int] = []

    class FakeEncoding:
        def __init__(self) -> None:
            self.ids = [1, 2, 3, 4]
            self.attention_mask = [1, 1, 1, 1]

    class FakeTokenizer:
        @classmethod
        def from_file(cls, _p: str) -> "FakeTokenizer":
            return cls()

        def enable_padding(self, **_kw: Any) -> None:
            pass

        def enable_truncation(self, **_kw: Any) -> None:
            pass

        def encode_batch(self, texts: list[str]) -> list[FakeEncoding]:
            batch_sizes.append(len(texts))
            return [FakeEncoding() for _ in texts]

    class FakeInput:
        name = "input_ids"

    class FakeSessionOptions:
        inter_op_num_threads = 0
        intra_op_num_threads = 0
        enable_mem_pattern = True
        enable_cpu_mem_arena = True

    class FakeSession:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def get_inputs(self) -> list[FakeInput]:
            return [FakeInput()]

        def run(self, _out: Any, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
            n = feeds["input_ids"].shape[0]
            return [np.ones((n, 4, 8), dtype=np.float32)]

    fake_ort = types.SimpleNamespace(
        set_default_logger_severity=lambda _lvl: None,
        SessionOptions=FakeSessionOptions,
        InferenceSession=FakeSession,
    )
    fake_tok_mod = types.SimpleNamespace(Tokenizer=FakeTokenizer)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "tokenizers", fake_tok_mod)

    m1 = OnnxSemanticMatcher(models_dir=tmp_path)
    assert m1.load_if_available(phrases) is True
    assert batch_sizes, "Expected at least one encode_batch call"
    assert max(batch_sizes) <= 8
    assert sum(batch_sizes) == 12  # 3 intents * max 4 samples/intent
    assert (emb_dir / OnnxSemanticMatcher.CACHE_FILENAME).exists()

    # 3. Second load hits cache -> ZERO encode_batch calls!
    batch_sizes.clear()
    m2 = OnnxSemanticMatcher(models_dir=tmp_path)
    assert m2.load_if_available(phrases) is True
    assert batch_sizes == []


def test_transcriber_oom_falls_back_to_smaller_model_or_flags_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("JARVIS_STT_HEADLESS", raising=False)
    medium_dir = tmp_path / "faster-whisper-medium"
    medium_dir.mkdir(parents=True)
    (medium_dir / "model.bin").write_bytes(b"medium")

    monkeypatch.setattr(
        "workers.stt_parser.transcriber.get_memory_budget",
        lambda: {"avail_commit_gb": 1.8, "recommended_model": "base"},
    )

    class OnlyBaseWorks:
        def __init__(self, path: str, **_kw: Any) -> None:
            if "medium" in path:
                raise MemoryError("bad allocation")
            self.path = path

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=OnlyBaseWorks))

    # Case A: ONLY medium exists -> honest Indonesian error + oom_fallback_needed=True
    tr_only_med = OfflineTranscriber(models_dir=tmp_path, model_size="medium")
    assert tr_only_med.is_loaded is False
    assert tr_only_med.oom_fallback_needed is True
    assert tr_only_med.load_error is not None and "base" in tr_only_med.load_error.lower()

    # Case B: base is also installed -> automatically loads base without crashing!
    base_dir = tmp_path / "faster-whisper-base"
    base_dir.mkdir(parents=True)
    (base_dir / "model.bin").write_bytes(b"base")
    tr_auto = OfflineTranscriber(models_dir=tmp_path, model_size="medium")
    assert tr_auto.is_loaded is True
    assert tr_auto.loaded_model_size == "base"
    assert tr_auto.oom_fallback_needed is False

    budget = get_memory_budget()
    assert "recommended_model" in budget


def test_vad_soft_realtek_speech_preroll_flush_and_timeouts() -> None:
    vad = SileroVadSession(silence_timeout_s=2.0, min_speech_s=0.35, max_utterance_s=4.0, max_idle_s=3.0)
    vad.start_listening()

    # Realtek quiet room floor (~0.00007 RMS) for 0.32s -> stays idle & feeds preroll
    room_floor = np.full(FRAME_SAMPLES, 0.00007, dtype=np.float32)
    for _ in range(10):
        vad.process_frame(pcm=room_floor)
    assert vad.state == "idle"

    # Soft desk speech (~0.0032 RMS, previously DROPPED by 0.008 floor!)
    soft_speech = _make_soft_speech(0.55, rms_target=0.0032)
    events = []
    for i in range(0, len(soft_speech), FRAME_SAMPLES):
        events.extend(vad.process_frame(pcm=soft_speech[i : i + FRAME_SAMPLES]))
    assert vad.state == "speech_active"
    assert any(e.event == "vad.speech_start" for e in events)
    # Pre-roll frames preserved!
    assert vad.get_audio_buffer().size > soft_speech.size

    # Flush of very quiet non-triggered audio (peak >= 0.0015) promotes buffer to finalized
    vad.reset()
    quiet_frame = _make_soft_speech(0.3, rms_target=0.0018)
    vad.process_frame(pcm=quiet_frame, is_speech=False)
    assert vad.state == "idle"
    vad.force_flush()
    assert vad.state == "finalized"
    assert vad.get_audio_buffer().size > 0

    # Idle timeout exits cleanly
    vad.reset()
    ev_idle = []
    for _ in range(10):
        ev_idle.extend(vad.process_frame(pcm=room_floor, duration_s=0.5, is_speech=False))
    assert vad.state == "no_speech"
    assert any(e.event == "vad.no_speech" and e.params.get("reason") == "idle_timeout" for e in ev_idle)

    # Max utterance cap auto-finalizes
    vad.reset()
    ev_long = []
    for _ in range(10):
        ev_long.extend(vad.process_frame(pcm=soft_speech[:FRAME_SAMPLES], duration_s=0.6, is_speech=True))
    assert vad.state == "finalized"


def test_v4_dataset_6_new_intents_and_dispatcher_e2e(tmp_path: Path, monkeypatch) -> None:
    os.environ["JARVIS_DATA_DIR"] = str(tmp_path)
    os.environ["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
    os.environ["JARVIS_WEB_HEADLESS"] = "1"
    paths = resolve_paths()
    init_jarvis_db(paths.jarvis_db)
    init_settings_db(paths.settings_db)

    ds_path = Path(__file__).resolve().parents[1] / "stt_parser" / "intents_dataset.json"
    ds = json.loads(ds_path.read_text(encoding="utf-8"))
    intent_names = {entry["intent"] for entry in ds["intents"]}
    assert ds["version"] == "4.0.0"
    assert len(intent_names) >= 63
    assert sum(len(entry["examples"]) for entry in ds["intents"]) >= 2700
    for required in ("weather_check", "stopwatch_start", "stopwatch_stop", "stopwatch_status", "password_gen", "folder_open"):
        assert required in intent_names

    parser = ThreeLayerParser(db_path=paths.jarvis_db, models_dir=tmp_path, async_onnx=False)
    prod_server = JsonRpcServer(worker_name="productivity")
    prod_state = create_p3_state(paths, headless=True)
    register_p3_handlers(prod_server, prod_state)
    register_p4_handlers(prod_server, prod_state, headless=True)

    # Mock wttr.in client for deterministic weather_check
    def handler(req: httpx.Request) -> httpx.Response:
        assert "wttr.in" in str(req.url)
        return httpx.Response(
            200,
            json={
                "current_condition": [
                    {
                        "temp_C": "29",
                        "FeelsLikeC": "32",
                        "humidity": "74",
                        "windspeedKmph": "11",
                        "weatherDesc": [{"value": "Partly cloudy"}],
                    }
                ],
                "nearest_area": [{"areaName": [{"value": "Jakarta"}]}],
            },
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    weather_live = web_tools.get_weather("Jakarta", client=mock_client)
    assert weather_live["ok"] is True
    assert weather_live["temp_c"] == "29"
    mock_client.close()

    def call_worker(worker: str, method: str, params: dict[str, Any]) -> Any:
        if worker == "stt_parser":
            if method == "parser.parse":
                p = parser.parse(str(params.get("text", "")))
                return {"steps": [p.to_dict()], "chained": False}
            if method == "context.list":
                return {"items": []}
            return {}
        if worker == "productivity":
            return prod_server._handlers[method](params)
        if worker == "web_oauth" and method == "web.weather":
            return weather_live
        raise RuntimeError(f"Unexpected {worker}.{method}")

    dispatcher = CommandDispatcher(
        db_path=paths.jarvis_db,
        settings_db_path=paths.settings_db,
        skills_dir=Path(__file__).resolve().parents[2] / "skills",
        vault_dir=paths.vault_dir,
        call_worker=call_worker,
        skip_screenshot_delay=True,
    )

    r_weather = dispatcher.execute("cuaca jakarta", skip_tts=True)
    assert r_weather["action"] == "weather_check"
    assert r_weather["status"] == "ok"
    assert "29°C" in r_weather["message"]

    r_sw_start = dispatcher.execute("mulai stopwatch", skip_tts=True)
    assert r_sw_start["action"] == "stopwatch_start"
    r_sw_stat = dispatcher.execute("cek stopwatch", skip_tts=True)
    assert r_sw_stat["action"] == "stopwatch_status"
    r_sw_stop = dispatcher.execute("stop stopwatch", skip_tts=True)
    assert r_sw_stop["action"] == "stopwatch_stop"

    r_pw = dispatcher.execute("buat password 16 karakter", skip_tts=True)
    assert r_pw["action"] == "password_gen"
    assert r_pw["status"] == "ok"
    assert len(str(r_pw["cards"][0]["title"])) == 16

    r_fld = dispatcher.execute("buka folder downloads", skip_tts=True)
    assert r_fld["action"] == "folder_open"
    assert r_fld["status"] == "ok"


def test_tauri_conf_skills_not_flattened_and_psutil_pdh_safe(tmp_path: Path, monkeypatch) -> None:
    conf_path = Path(__file__).resolve().parents[2] / "src-tauri" / "tauri.conf.json"
    conf = json.loads(conf_path.read_text(encoding="utf-8"))
    resources = conf["bundle"]["resources"]
    assert "../skills/**/*" not in resources
    assert resources.get("../skills/quick_calc/*") == "skills/quick_calc/"
    assert resources.get("../skills/password_gen/*") == "skills/password_gen/"

    wc = WinControlsManager(tmp_path / "j.db", start_menu_dirs=[], headless=True)

    def boom(*_a: Any, **_kw: Any) -> Any:
        raise RuntimeError("PdhAddEnglishCounterW failed")

    monkeypatch.setattr("workers.productivity.win_controls.psutil.sensors_battery", boom)
    monkeypatch.setattr("workers.productivity.win_controls.psutil.net_io_counters", boom)
    monkeypatch.setattr("workers.productivity.win_controls.psutil.net_if_stats", boom)
    monkeypatch.setattr("workers.productivity.win_controls.psutil.cpu_percent", boom)
    monkeypatch.setattr("workers.productivity.win_controls.psutil.virtual_memory", boom)

    st = wc.battery_network_status()
    assert st["battery"] is None
    assert st["cpu_percent"] == 0.0
    assert st["memory_percent"] == 0.0
    wc.stop()
