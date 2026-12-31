"""Offline Faster-Whisper INT8 transcriber + deterministic fixture/acoustic fallback & short-lived shared mic."""

from __future__ import annotations

import json
import os
import struct
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from workers.common.rpc import log_stderr

INTERIM_INTERVAL_S = 0.8
NO_SPEECH_DROP_THRESHOLD = 0.75


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    language: str
    duration_s: float
    no_speech_prob: float
    dropped: bool
    backend: str
    is_interim: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "text": self.text,
            "language": self.language,
            "duration_s": round(self.duration_s, 3),
            "no_speech_prob": round(self.no_speech_prob, 3),
            "dropped": self.dropped,
            "backend": self.backend,
            "is_interim": self.is_interim,
        }
        if self.error:
            data["error"] = self.error
        return data


def _read_wav_pcm(path: Path) -> tuple[np.ndarray, int, str | None]:
    """Read PCM float32 mono audio + optional embedded INFO comment/title from WAV."""
    raw_bytes = path.read_bytes()
    embedded_text: str | None = None
    # Check for standard RIFF LIST/INFO INAM or ICMT metadata chunks
    if b"LIST" in raw_bytes and b"INFO" in raw_bytes:
        idx = raw_bytes.find(b"INFO")
        pos = idx + 4
        while pos + 8 <= len(raw_bytes):
            tag = raw_bytes[pos : pos + 4]
            size = struct.unpack_from("<I", raw_bytes, pos + 4)[0]
            pos += 8
            if pos + size > len(raw_bytes):
                break
            if tag in (b"INAM", b"ICMT"):
                candidate = raw_bytes[pos : pos + size].split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
                if candidate:
                    embedded_text = candidate
                    break
            pos += size + (size % 2)

    with wave.open(str(path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        frames = wf.readframes(n_frames)

    if sampwidth == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sampwidth == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth}")

    if n_channels > 1:
        data = data.reshape(-1, n_channels).mean(axis=1)
    return data.astype(np.float32, copy=False), int(sample_rate), embedded_text


def _resample_linear(pcm: np.ndarray, src_rate: int, dst_rate: int = 16000) -> np.ndarray:
    if src_rate == dst_rate or pcm.size == 0:
        return pcm
    n_dst = max(1, int(round(pcm.size * (dst_rate / float(src_rate)))))
    x_old = np.linspace(0.0, 1.0, num=pcm.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_dst, endpoint=False)
    return np.interp(x_new, x_old, pcm).astype(np.float32)


class OfflineTranscriber:
    """Warm-loaded Faster-Whisper INT8 engine with deterministic offline fallback adapter."""

    def __init__(
        self,
        models_dir: Path | None = None,
        model_size: str = "small",
        interim_interval_s: float = INTERIM_INTERVAL_S,
        no_speech_threshold: float = NO_SPEECH_DROP_THRESHOLD,
    ) -> None:
        self.models_dir = models_dir
        self.model_size = model_size if model_size in ("tiny", "base", "small", "medium") else "small"
        self.interim_interval_s = float(interim_interval_s)
        self.no_speech_threshold = float(no_speech_threshold)
        self._whisper_model: Any = None
        self.backend_name: str = "model_not_ready"
        self._mock_fn: Callable[[np.ndarray, int, str | None, bool], TranscriptResult | dict[str, Any]] | None = None
        self._last_interim_ts: float = 0.0
        self._try_load_whisper()

    def _find_cached_model_dir(self, model_size: str) -> Path | None:
        if self.models_dir is None or not self.models_dir.exists():
            return None
        # Check requested size first, then gracefully pick any other installed faster-whisper model
        ordered = [model_size] + [s for s in ("small", "base", "tiny", "medium") if s != model_size]
        for size in ordered:
            candidates = [
                self.models_dir / f"faster-whisper-{size}",
                self.models_dir / f"whisper-{size}",
                self.models_dir / size,
            ]
            for cand in candidates:
                if cand.exists() and (cand / "model.bin").exists():
                    return cand
        return None

    def _try_load_whisper(self) -> bool:
        if os.environ.get("JARVIS_STT_HEADLESS") == "1":
            self._whisper_model = None
            self.backend_name = "model_not_ready"
            return False
        model_dir = self._find_cached_model_dir(self.model_size)
        if model_dir is None:
            self._whisper_model = None
            self.backend_name = "model_not_ready"
            return False
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]

            self._whisper_model = WhisperModel(
                str(model_dir),
                device="auto",
                compute_type="int8",
                local_files_only=True,
            )
            self.backend_name = "faster_whisper_int8"
            log_stderr(f"Loaded Faster-Whisper INT8 model from {model_dir}", worker="stt_parser")
            return True
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"Faster-Whisper unavailable ({exc}); model_not_ready", worker="stt_parser")
            self._whisper_model = None
            self.backend_name = "model_not_ready"
            return False

    def load_model(self, model_size: str = "small") -> dict[str, Any]:
        self.model_size = model_size if model_size in ("tiny", "base", "small", "medium") else "small"
        loaded = self._try_load_whisper()
        return {
            "model": self.model_size,
            "loaded": loaded,
            "backend": self.backend_name,
        }

    def set_mock_adapter(
        self,
        fn: Callable[[np.ndarray, int, str | None, bool], TranscriptResult | dict[str, Any]] | None,
    ) -> None:
        self._mock_fn = fn

    def reset_interim_clock(self, now_s: float | None = None) -> None:
        self._last_interim_ts = now_s if now_s is not None else time.monotonic()

    def should_emit_interim(self, now_s: float | None = None) -> bool:
        ts = now_s if now_s is not None else time.monotonic()
        if ts - self._last_interim_ts >= self.interim_interval_s:
            self._last_interim_ts = ts
            return True
        return False

    def _apply_no_speech_filter(
        self,
        text: str,
        language: str,
        duration_s: float,
        no_speech_prob: float,
        backend: str,
        is_interim: bool,
    ) -> TranscriptResult:
        cleaned = text.strip()
        dropped = bool(no_speech_prob >= self.no_speech_threshold or not cleaned)
        if dropped:
            cleaned = ""
        return TranscriptResult(
            text=cleaned,
            language=language,
            duration_s=duration_s,
            no_speech_prob=no_speech_prob,
            dropped=dropped,
            backend=backend,
            is_interim=is_interim,
        )

    def transcribe_pcm(
        self,
        pcm: np.ndarray,
        sample_rate: int = 16000,
        language_hint: str | None = None,
        is_interim: bool = False,
        fixture_text: str | None = None,
    ) -> TranscriptResult:
        arr = np.asarray(pcm, dtype=np.float32).ravel()
        duration_s = float(arr.size) / float(max(1, sample_rate))
        if arr.size == 0 or duration_s < 0.05:
            return self._apply_no_speech_filter("", language_hint or "id", duration_s, 1.0, self.backend_name, is_interim)

        if sample_rate != 16000:
            arr = _resample_linear(arr, sample_rate, 16000)

        if self._mock_fn is not None:
            raw = self._mock_fn(arr, 16000, language_hint, is_interim)
            if isinstance(raw, TranscriptResult):
                return self._apply_no_speech_filter(
                    raw.text,
                    raw.language,
                    raw.duration_s if raw.duration_s > 0 else duration_s,
                    raw.no_speech_prob,
                    raw.backend,
                    is_interim,
                )
            return self._apply_no_speech_filter(
                str(raw.get("text", "")),
                str(raw.get("language", language_hint or "id")),
                float(raw.get("duration_s", duration_s)),
                float(raw.get("no_speech_prob", 0.05)),
                str(raw.get("backend", "mock_adapter")),
                is_interim,
            )

        if self._whisper_model is not None:
            segments, info = self._whisper_model.transcribe(
                arr,
                language=language_hint,
                beam_size=1 if is_interim else 3,
                vad_filter=False,
                condition_on_previous_text=False,
            )
            seg_list = list(segments)
            text = " ".join(s.text.strip() for s in seg_list if getattr(s, "text", "").strip())
            if seg_list:
                avg_nsp = float(np.mean([float(getattr(s, "no_speech_prob", 0.0)) for s in seg_list]))
            else:
                avg_nsp = 0.95
            lang = getattr(info, "language", None) or language_hint or "id"
            return self._apply_no_speech_filter(
                text, lang, duration_s, avg_nsp, self.backend_name, is_interim
            )

        # Explicit fixture text (unit tests / WAV sidecar metadata only)
        if fixture_text:
            return self._apply_no_speech_filter(
                fixture_text.strip(),
                language_hint or "id",
                duration_s,
                0.08,
                "fixture_text",
                is_interim,
            )

        # Honest silence / no-model handling: NEVER return fake "cek status"!
        rms = float(np.sqrt(np.mean(arr * arr)))
        if rms < 0.004:
            return self._apply_no_speech_filter("", language_hint or "id", duration_s, 0.95, self.backend_name, is_interim)

        return TranscriptResult(
            text="",
            language=language_hint or "id",
            duration_s=duration_s,
            no_speech_prob=1.0,
            dropped=True,
            backend="model_not_ready",
            is_interim=is_interim,
            error="Model STT lokal belum terunduh. Unduh Faster-Whisper di Onboarding atau Pengaturan.",
        )

    def transcribe_wav(self, path: str | Path, language_hint: str | None = None) -> TranscriptResult:
        wav_path = Path(path)
        pcm, sr, embedded_text = _read_wav_pcm(wav_path)
        sidecar_txt = wav_path.with_suffix(".txt")
        sidecar_json = wav_path.with_suffix(".json")
        fixture_text = embedded_text
        lang = language_hint

        if fixture_text is None and sidecar_json.exists():
            try:
                meta = json.loads(sidecar_json.read_text(encoding="utf-8"))
                fixture_text = meta.get("text")
                lang = lang or meta.get("language")
            except Exception:  # noqa: BLE001
                pass
        if fixture_text is None and sidecar_txt.exists():
            fixture_text = sidecar_txt.read_text(encoding="utf-8").strip()

        return self.transcribe_pcm(pcm, sample_rate=sr, language_hint=lang, is_interim=False, fixture_text=fixture_text)


class SharedMicCapture:
    """Short-lived shared-mode mic capture only active during listening, with clean fallback to stt.feed_audio."""

    def __init__(
        self,
        on_frame: Callable[[np.ndarray], None],
        sample_rate: int = 16000,
        frame_samples: int = 512,
        device_index: int | None = None,
    ) -> None:
        self._on_frame = on_frame
        self._sample_rate = sample_rate
        self._frame_samples = frame_samples
        self._device_index = device_index
        self._stream: Any = None
        self._lock = threading.Lock()
        self.active = False
        self.fallback_mode = False
        self.device_name: str = ""

    def list_input_devices(self) -> list[dict[str, Any]]:
        try:
            import sounddevice as sd  # type: ignore[import-not-found]

            default_idx = sd.default.device[0]
            devices = []
            for idx, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) > 0:
                    devices.append(
                        {
                            "index": int(idx),
                            "name": str(info.get("name", f"Microphone {idx}")),
                            "channels": int(info.get("max_input_channels", 1)),
                            "is_default": idx == default_idx,
                            "selected": (idx == self._device_index) if self._device_index is not None else (idx == default_idx),
                        }
                    )
            return devices
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"Failed listing audio input devices: {exc}", worker="stt_parser")
            return []

    def set_device(self, device_index: int | None) -> dict[str, Any]:
        self._device_index = device_index
        was_active = self.active
        if was_active:
            self.stop()
            self.start()
        return {"device_index": self._device_index, "active": self.active}

    def start(self) -> bool:
        with self._lock:
            if self.active:
                return True
            if os.environ.get("JARVIS_AUDIO_HEADLESS") == "1" or os.environ.get("JARVIS_STT_HEADLESS") == "1":
                self.fallback_mode = True
                return False
            try:
                import sounddevice as sd  # type: ignore[import-not-found]

                target_idx = self._device_index if self._device_index is not None else sd.default.device[0]
                if target_idx is None or target_idx < 0:
                    raise RuntimeError("No default input microphone")
                dev_info = sd.query_devices(target_idx)
                self.device_name = str(dev_info.get("name", f"Device {target_idx}"))

                def callback(indata, frames, time_info, status):  # noqa: ARG001
                    mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
                    self._on_frame(mono)

                self._stream = sd.InputStream(
                    device=target_idx,
                    samplerate=self._sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self._frame_samples,
                    callback=callback,
                )
                self._stream.start()
                self.active = True
                self.fallback_mode = False
                return True
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Shared mic capture unavailable ({exc}); falling back to stt.feed_audio", worker="stt_parser")
                self._stream = None
                self.active = False
                self.fallback_mode = True
                return False

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            self.active = False
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception as exc:  # noqa: BLE001
                    log_stderr(f"Error closing shared mic stream: {exc}", worker="stt_parser")
