"""TDD tests for SileroVadSession, OfflineTranscriber, SharedMicCapture, and OfflineTtsEngine."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np

from workers.stt_parser.transcriber import OfflineTranscriber, SharedMicCapture
from workers.stt_parser.tts import OfflineTtsEngine
from workers.stt_parser.vad import FRAME_SAMPLES, SAMPLE_RATE, SileroVadSession


def _make_voiced_pcm(duration_s: float, freq_hz: float = 220.0, amp: float = 0.25) -> np.ndarray:
    n = int(duration_s * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / float(SAMPLE_RATE)
    # Rich harmonic signal resembling voiced speech formants
    sig = amp * (0.6 * np.sin(2 * np.pi * freq_hz * t) + 0.3 * np.sin(2 * np.pi * 2.5 * freq_hz * t))
    return sig.astype(np.float32)


def _write_wav(path: Path, pcm: np.ndarray, sample_rate: int = SAMPLE_RATE, info_text: str | None = None) -> None:
    int16 = np.clip(pcm * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(int16.tobytes())

    if info_text:
        # Append valid RIFF LIST/INFO/INAM chunk and update RIFF size
        raw = bytearray(path.read_bytes())
        txt_bytes = info_text.encode("utf-8") + b"\x00"
        if len(txt_bytes) % 2 == 1:
            txt_bytes += b"\x00"
        inam = b"INAM" + struct.pack("<I", len(txt_bytes)) + txt_bytes
        list_payload = b"INFO" + inam
        list_chunk = b"LIST" + struct.pack("<I", len(list_payload)) + list_payload
        raw.extend(list_chunk)
        struct.pack_into("<I", raw, 4, len(raw) - 8)
        path.write_bytes(bytes(raw))


def test_vad_speech_countdown_reset_and_finalize() -> None:
    vad = SileroVadSession(silence_timeout_s=2.0, min_speech_s=0.4)
    vad.start_listening()
    assert vad.state == "idle"

    # Feed 0.6s of voiced speech
    voiced = _make_voiced_pcm(0.6)
    events = []
    for i in range(0, len(voiced), FRAME_SAMPLES):
        events.extend(vad.process_frame(pcm=voiced[i : i + FRAME_SAMPLES]))

    assert vad.state == "speech_active"
    assert any(e.event == "vad.speech_start" for e in events)
    assert vad.speech_duration_s >= 0.55

    # Feed 1.0s silence -> enters silence_countdown, remaining ~ 1.0s
    silence_chunk = np.zeros(int(1.0 * SAMPLE_RATE), dtype=np.float32)
    cd_events = vad.process_frame(pcm=silence_chunk)
    assert vad.state == "silence_countdown"
    assert any(e.event == "vad.countdown" for e in cd_events)
    assert 0.9 <= vad.remaining_s <= 1.1

    # Resume speech -> resets remaining_s back to 2.0s!
    resume_events = vad.process_frame(pcm=_make_voiced_pcm(0.25))
    assert vad.state == "speech_active"
    assert vad.remaining_s == 2.0
    assert any(e.event == "vad.countdown" and e.params.get("reset") is True for e in resume_events)

    # Now feed full 2.0s silence in 0.2s chunks -> finalized
    for _ in range(10):
        vad.process_frame(pcm=np.zeros(int(0.2 * SAMPLE_RATE), dtype=np.float32))
    assert vad.state == "finalized"
    assert vad.get_audio_buffer().size > 0


def test_vad_no_speech_guard_rejects_short_cough() -> None:
    vad = SileroVadSession(silence_timeout_s=2.0, min_speech_s=0.4)
    vad.start_listening()

    # Short 0.16s transient click/cough (< 0.4s)
    vad.process_frame(pcm=_make_voiced_pcm(0.16))
    assert vad.state == "speech_active"

    # Wait out 2.0s silence
    all_events = []
    for _ in range(10):
        all_events.extend(vad.process_frame(pcm=np.zeros(int(0.2 * SAMPLE_RATE), dtype=np.float32)))

    assert vad.state == "no_speech"
    assert any(e.event == "vad.no_speech" for e in all_events)
    assert vad.get_audio_buffer().size == 0


def test_vad_force_flush_and_abort_and_timeout_clamping() -> None:
    vad = SileroVadSession(silence_timeout_s=9.5)  # clamped to 4.0
    assert vad.silence_timeout_s == 4.0
    vad.start_listening(silence_timeout_s=0.2)  # clamped to 1.0
    assert vad.silence_timeout_s == 1.0

    # Empty flush -> no_speech
    ev_empty = vad.force_flush()
    assert vad.state == "no_speech"
    assert any(e.event == "vad.no_speech" for e in ev_empty)

    # Flush with speech -> finalized immediately
    vad.start_listening()
    vad.process_frame(pcm=_make_voiced_pcm(0.5))
    vad.force_flush()
    assert vad.state == "finalized"

    # Abort clears buffer
    vad.start_listening()
    vad.process_frame(pcm=_make_voiced_pcm(0.5))
    vad.abort()
    assert vad.state == "aborted"
    assert vad.get_audio_buffer().size == 0


def test_transcriber_wav_fixtures_interim_and_no_speech_filter(tmp_path: Path) -> None:
    tr = OfflineTranscriber(models_dir=tmp_path)

    # 1. Embedded RIFF INFO WAV fixture
    wav1 = tmp_path / "bilingual.wav"
    _write_wav(wav1, _make_voiced_pcm(0.8), info_text="catat beli kopi besok jam 8")
    res1 = tr.transcribe_wav(wav1)
    assert not res1.dropped
    assert res1.text == "catat beli kopi besok jam 8"

    # 2. Sidecar JSON WAV fixture
    wav2 = tmp_path / "english.wav"
    _write_wav(wav2, _make_voiced_pcm(0.7))
    (tmp_path / "english.json").write_text('{"text": "open settings", "language": "en"}', encoding="utf-8")
    res2 = tr.transcribe_wav(wav2)
    assert res2.text == "open settings"
    assert res2.language == "en"

    # 3. Silent PCM dropped via no_speech_prob >= 0.75
    res_silent = tr.transcribe_pcm(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert res_silent.dropped is True
    assert res_silent.no_speech_prob >= 0.75
    assert res_silent.text == ""

    # 4. Rolling 0.8s interim clock
    tr.reset_interim_clock(0.0)
    assert tr.should_emit_interim(0.5) is False
    assert tr.should_emit_interim(0.8) is True
    assert tr.should_emit_interim(1.2) is False
    assert tr.should_emit_interim(1.6) is True

    # 5. Mock adapter no_speech_prob boundary (0.75 dropped, 0.74 kept)
    tr.set_mock_adapter(lambda _pcm, _sr, _lang, _int: {"text": "phantom", "no_speech_prob": 0.75})
    assert tr.transcribe_pcm(_make_voiced_pcm(0.5)).dropped is True
    tr.set_mock_adapter(lambda _pcm, _sr, _lang, _int: {"text": "valid", "no_speech_prob": 0.74})
    kept = tr.transcribe_pcm(_make_voiced_pcm(0.5))
    assert kept.dropped is False
    assert kept.text == "valid"


def test_shared_mic_fallback_and_tts_engine(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JARVIS_AUDIO_HEADLESS", "1")
    mic = SharedMicCapture(on_frame=lambda _f: None)
    assert mic.start() is False
    assert mic.fallback_mode is True
    mic.stop()

    tts = OfflineTtsEngine(models_dir=tmp_path)
    assert tts.backend_name == "headless_buffer"
    out = tts.speak("Siap, catatan disimpan.", sfx="done")
    assert out["spoken"] is True
    assert out["sfx"] == "done"

    tts.set_muted(True)
    muted_out = tts.speak("Ini tidak boleh terdengar.", sfx="wake")
    assert muted_out["spoken"] is False
    assert muted_out["muted"] is True

    tts.set_muted(False)
    intr = tts.interrupt()
    assert intr["interrupted"] is True


def test_piper_tts_does_not_deadlock_on_large_stdout(monkeypatch, tmp_path: Path) -> None:
    import sys

    monkeypatch.delenv("JARVIS_TTS_HEADLESS", raising=False)
    monkeypatch.delenv("JARVIS_AUDIO_HEADLESS", raising=False)
    piper_dir = tmp_path / "piper"
    piper_dir.mkdir(parents=True, exist_ok=True)
    # Create dummy piper files so _discover_piper picks them up, then intercept Popen with a python script outputting 200KB
    (piper_dir / "piper.exe").write_bytes(b"")
    (piper_dir / "id_ID-voice.onnx").write_bytes(b"")

    import subprocess as sp
    real_popen = sp.Popen

    def fake_popen(cmd, **kwargs):  # noqa: ARG001
        return real_popen(
            [sys.executable, "-c", "import sys; sys.stdin.read(); sys.stdout.buffer.write(b'A' * 200000); sys.stdout.buffer.flush()"],
            stdin=kwargs.get("stdin"),
            stdout=kwargs.get("stdout"),
            stderr=kwargs.get("stderr"),
        )

    monkeypatch.setattr(sp, "Popen", fake_popen)
    tts = OfflineTtsEngine(models_dir=tmp_path)
    assert tts.backend_name == "piper"
    res = tts.speak("Tes audio panjang tanpa deadlock.", blocking=True)
    assert res["spoken"] is True
    assert res["interrupted"] is False
