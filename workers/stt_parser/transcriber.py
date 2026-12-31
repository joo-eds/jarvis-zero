"""Offline Faster-Whisper INT8 transcriber + deterministic fixture fallback & deadlock-free shared mic."""

from __future__ import annotations

import gc
import json
import os
import queue
import struct
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from workers.common.rpc import log_stderr
from workers.stt_parser.model_manager import get_memory_budget


def _is_oom_error(exc: Exception) -> bool:
    if isinstance(exc, MemoryError):
        return True
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in ("bad allocation", "1455", "paging file", "out of memory", "not enough memory")
    )

INTERIM_INTERVAL_S = 0.8
NO_SPEECH_DROP_THRESHOLD = 0.75
DEFAULT_INITIAL_PROMPT = (
    "Perintah asisten desktop Bahasa Indonesia dan English: "
    "buka Chrome, Spotify, Google, YouTube, VS Code, Notepad, Excel, Word, "
    "timer, alarm, pomodoro, fokus, tugas, task, todo, catatan, pengingat, "
    "screenshot, baca layar, baterai, CPU, RAM, volume, kecerahan, cari file, hitung."
)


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
    """Warm-loaded Faster-Whisper INT8 engine with background loading & honest readiness state."""

    def __init__(
        self,
        models_dir: Path | None = None,
        model_size: str = "small",
        interim_interval_s: float = INTERIM_INTERVAL_S,
        no_speech_threshold: float = NO_SPEECH_DROP_THRESHOLD,
        defer_load: bool = False,
    ) -> None:
        self.models_dir = models_dir
        self.model_size = model_size if model_size in ("tiny", "base", "small", "medium") else "small"
        self.loaded_model_size: str | None = None
        self.interim_interval_s = float(interim_interval_s)
        self.no_speech_threshold = float(no_speech_threshold)
        self._whisper_model: Any = None
        self.backend_name: str = "model_not_ready"
        self._mock_fn: Callable[[np.ndarray, int, str | None, bool], TranscriptResult | dict[str, Any]] | None = None
        self._last_interim_ts: float = 0.0
        self._load_lock = threading.Lock()
        self._loaded_evt = threading.Event()
        self._loading = False
        self._load_error: str | None = None
        self.oom_fallback_needed: bool = False
        self._failed_models: set[str] = set()

        if not defer_load:
            self._try_load_whisper()
        elif self._find_cached_model_dir(self.model_size) is not None and os.environ.get("JARVIS_STT_HEADLESS") != "1":
            self.backend_name = "loading"

    @property
    def is_loading(self) -> bool:
        return self._loading

    @property
    def is_loaded(self) -> bool:
        return self._whisper_model is not None

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def _find_all_cached_model_dirs(self, model_size: str) -> list[tuple[str, Path]]:
        if self.models_dir is None or not self.models_dir.exists():
            return []
        ordered = [model_size] + [s for s in ("small", "base", "tiny", "medium") if s != model_size]
        seen: set[str] = set()
        found: list[tuple[str, Path]] = []
        for size in ordered:
            if size in seen:
                continue
            candidates = [
                self.models_dir / f"faster-whisper-{size}",
                self.models_dir / f"whisper-{size}",
                self.models_dir / size,
            ]
            for cand in candidates:
                if cand.exists() and (cand / "model.bin").exists():
                    seen.add(size)
                    found.append((size, cand))
                    break
        return found

    def _find_cached_model_dir(self, model_size: str) -> tuple[str, Path] | None:
        all_dirs = self._find_all_cached_model_dirs(model_size)
        return all_dirs[0] if all_dirs else None

    def _try_load_whisper(self) -> bool:
        if os.environ.get("JARVIS_STT_HEADLESS") == "1":
            self._whisper_model = None
            self.loaded_model_size = None
            self.backend_name = "model_not_ready"
            self.oom_fallback_needed = False
            self._loaded_evt.set()
            return False

        candidates = self._find_all_cached_model_dirs(self.model_size)
        if not candidates:
            self._whisper_model = None
            self.loaded_model_size = None
            self.backend_name = "model_not_ready"
            self._load_error = None
            self.oom_fallback_needed = False
            self._loaded_evt.set()
            return False

        budget = get_memory_budget()
        avail_commit = budget.get("avail_commit_gb")
        # If host commit is tight and a smaller model is already installed, prefer the smaller one first.
        if (
            self.model_size == "medium"
            and avail_commit is not None
            and avail_commit < 2.4
            and any(sz in ("small", "base", "tiny") for sz, _ in candidates)
        ):
            smaller = [(sz, p) for sz, p in candidates if sz in ("small", "base", "tiny")]
            larger = [(sz, p) for sz, p in candidates if sz not in ("small", "base", "tiny")]
            candidates = smaller + larger

        with self._load_lock:
            self._loading = True
            self._load_error = None
            self.oom_fallback_needed = False
            self._loaded_evt.clear()
            last_error: str | None = None
            hit_oom = False
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]

                preferred_device = os.environ.get("JARVIS_WHISPER_DEVICE", "cpu").strip().lower() or "cpu"
                for resolved_size, model_dir in candidates:
                    gc.collect()
                    cpu_threads = 1 if resolved_size == "medium" else max(1, min(4, (os.cpu_count() or 2)))
                    try:
                        model = None
                        used_backend = "faster_whisper_int8"

                        if preferred_device == "cuda":
                            try:
                                model = WhisperModel(
                                    str(model_dir),
                                    device="cuda",
                                    compute_type="int8_float16",
                                    local_files_only=True,
                                )
                                used_backend = "faster_whisper_cuda"
                            except Exception as cuda_exc:  # noqa: BLE001
                                log_stderr(f"CUDA unavailable ({cuda_exc}); falling back to CPU INT8", worker="stt_parser")

                        if model is None:
                            model = WhisperModel(
                                str(model_dir),
                                device="cpu",
                                compute_type="int8",
                                cpu_threads=cpu_threads,
                                num_workers=1,
                                local_files_only=True,
                            )
                            used_backend = "faster_whisper_int8"

                        self._whisper_model = model
                        self.loaded_model_size = resolved_size
                        self.model_size = resolved_size
                        self.backend_name = used_backend
                        self._load_error = None
                        self.oom_fallback_needed = False
                        self._failed_models.discard(resolved_size)
                        log_stderr(
                            f"Loaded Faster-Whisper ({resolved_size}, {used_backend}, threads={cpu_threads}) from {model_dir}",
                            worker="stt_parser",
                        )
                        return True
                    except Exception as exc:  # noqa: BLE001
                        is_oom = _is_oom_error(exc)
                        last_error = str(exc)
                        if is_oom:
                            hit_oom = True
                            self._failed_models.add(resolved_size)
                            log_stderr(
                                f"Faster-Whisper ({resolved_size}) OOM/PageFile error ({exc}); trying smaller model if installed",
                                worker="stt_parser",
                            )
                            gc.collect()
                            continue
                        log_stderr(f"Faster-Whisper failed loading {model_dir}: {exc}", worker="stt_parser")
                        continue

                self._whisper_model = None
                self.loaded_model_size = None
                self.backend_name = "model_load_error"
                self.oom_fallback_needed = hit_oom
                if hit_oom:
                    avail_txt = f"{avail_commit:.1f} GB" if avail_commit is not None else "terbatas"
                    req_model = candidates[0][0]
                    self._load_error = (
                        f"Memori bebas ({avail_txt}) tidak cukup untuk Whisper {req_model} (~2.6 GB). "
                        "Gunakan Whisper base (145 MB) agar suara langsung aktif."
                    )
                else:
                    self._load_error = last_error or "Gagal memuat model Whisper lokal."
                return False
            except Exception as exc:  # noqa: BLE001
                is_oom = _is_oom_error(exc)
                log_stderr(f"Faster-Whisper import/init failed: {exc}", worker="stt_parser")
                self._whisper_model = None
                self.loaded_model_size = None
                self.backend_name = "model_load_error"
                self.oom_fallback_needed = is_oom
                if is_oom:
                    avail_txt = f"{avail_commit:.1f} GB" if avail_commit is not None else "terbatas"
                    self._load_error = (
                        f"Memori bebas ({avail_txt}) tidak cukup untuk memuat Faster-Whisper. "
                        "Gunakan Whisper base (145 MB) atau tutup aplikasi berat."
                    )
                else:
                    self._load_error = str(exc)
                return False
            finally:
                self._loading = False
                self._loaded_evt.set()

    def warm_load_async(
        self,
        model_size: str | None = None,
        on_done: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if model_size and model_size in ("tiny", "base", "small", "medium"):
            self.model_size = model_size
        if os.environ.get("JARVIS_STT_HEADLESS") == "1":
            self._loaded_evt.set()
            return
        if self._loading:
            return

        def _bg() -> None:
            ok = self._try_load_whisper()
            if on_done is not None:
                try:
                    on_done(
                        {
                            "loaded": ok,
                            "model": self.loaded_model_size or self.model_size,
                            "backend": self.backend_name,
                            "error": self._load_error,
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    log_stderr(f"warm_load_async callback error: {exc}", worker="stt_parser")

        t = threading.Thread(target=_bg, name="jarvis-whisper-warm", daemon=True)
        t.start()

    def wait_until_loaded(self, timeout_s: float = 15.0) -> bool:
        if self._whisper_model is not None:
            return True
        if not self._loading:
            return False
        self._loaded_evt.wait(timeout=timeout_s)
        return self._whisper_model is not None

    def load_model(self, model_size: str = "small") -> dict[str, Any]:
        self.model_size = model_size if model_size in ("tiny", "base", "small", "medium") else "small"
        loaded = self._try_load_whisper()
        return {
            "model": self.loaded_model_size or self.model_size,
            "loaded": loaded,
            "backend": self.backend_name,
            "error": self._load_error,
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

        # Wait briefly if background warm-load is currently finishing.
        if self._whisper_model is None and self._loading:
            self.wait_until_loaded(timeout_s=15.0)

        if self._whisper_model is not None:
            try:
                # Peak normalize quiet mic audio so Whisper hears soft laptop speech accurately
                peak = float(np.max(np.abs(arr))) if arr.size else 0.0
                if 0.0012 < peak < 0.35:
                    gain = min(12.0, 0.45 / peak)
                    arr = np.clip(arr * gain, -1.0, 1.0).astype(np.float32)

                segments, info = self._whisper_model.transcribe(
                    arr,
                    language=language_hint or "id",
                    beam_size=1 if is_interim else 2,
                    best_of=1 if is_interim else 2,
                    vad_filter=not is_interim,
                    condition_on_previous_text=False,
                    initial_prompt=DEFAULT_INITIAL_PROMPT,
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
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Whisper transcribe error: {exc}", worker="stt_parser")
                return TranscriptResult(
                    text="",
                    language=language_hint or "id",
                    duration_s=duration_s,
                    no_speech_prob=1.0,
                    dropped=True,
                    backend=self.backend_name,
                    is_interim=is_interim,
                    error=f"Gagal mentranskripsi audio: {exc}",
                )

        if fixture_text:
            return self._apply_no_speech_filter(
                fixture_text.strip(),
                language_hint or "id",
                duration_s,
                0.08,
                "fixture_text",
                is_interim,
            )

        rms = float(np.sqrt(np.mean(arr * arr)))
        if rms < 0.0015:
            return self._apply_no_speech_filter("", language_hint or "id", duration_s, 0.95, self.backend_name, is_interim)

        if self._load_error:
            err_msg = f"Model STT gagal dimuat: {self._load_error}"
        else:
            err_msg = "Model STT lokal belum terunduh. Unduh Faster-Whisper di Onboarding atau Pengaturan."
        return TranscriptResult(
            text="",
            language=language_hint or "id",
            duration_s=duration_s,
            no_speech_prob=1.0,
            dropped=True,
            backend=self.backend_name,
            is_interim=is_interim,
            error=err_msg,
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
    """Deadlock-free shared-mode mic capture: PortAudio callback ONLY enqueues frames!"""

    def __init__(
        self,
        on_frame: Callable[[np.ndarray], None],
        sample_rate: int = 16000,
        frame_samples: int = 512,
        device_index: int | None = None,
    ) -> None:
        self._on_frame = on_frame
        self._sample_rate = sample_rate
        self._native_rate = sample_rate
        self._frame_samples = frame_samples
        self._device_index = device_index
        self._stream: Any = None
        self._lock = threading.Lock()
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        self._stop_evt = threading.Event()
        self._consumer_thread: threading.Thread | None = None
        self.active = False
        self.fallback_mode = False
        self.device_name: str = ""
        self.last_error: str | None = None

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
                            "default_samplerate": int(float(info.get("default_samplerate", 16000))),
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
        return {"device_index": self._device_index, "active": self.active, "error": self.last_error}

    def _drain_queue_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                frame = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                if self._native_rate != self._sample_rate and frame.size > 0:
                    frame = _resample_linear(frame, self._native_rate, self._sample_rate)
                self._on_frame(frame)
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Mic consumer frame error: {exc}", worker="stt_parser")

    def start(self) -> bool:
        with self._lock:
            if self.active:
                return True
            self.last_error = None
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
                default_sr = int(float(dev_info.get("default_samplerate", 16000))) or 16000

                # Clear stale frames before starting consumer
                while True:
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        break

                self._stop_evt.clear()
                q_ref = self._queue

                def callback(indata, frames, time_info, status):  # noqa: ARG001
                    # PortAudio realtime thread: ONLY copy & non-blocking enqueue! NEVER lock/infer/stop!
                    mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
                    try:
                        q_ref.put_nowait(mono)
                    except queue.Full:
                        try:
                            q_ref.get_nowait()
                            q_ref.put_nowait(mono)
                        except Exception:  # noqa: BLE001
                            pass

                stream = None
                opened_rate = self._sample_rate
                try:
                    stream = sd.InputStream(
                        device=target_idx,
                        samplerate=self._sample_rate,
                        channels=1,
                        dtype="float32",
                        blocksize=self._frame_samples,
                        callback=callback,
                    )
                except Exception:  # noqa: BLE001
                    opened_rate = default_sr
                    native_block = max(256, int(round(self._frame_samples * (opened_rate / float(self._sample_rate)))))
                    stream = sd.InputStream(
                        device=target_idx,
                        samplerate=opened_rate,
                        channels=1,
                        dtype="float32",
                        blocksize=native_block,
                        callback=callback,
                    )

                self._native_rate = opened_rate
                self._stream = stream
                self._consumer_thread = threading.Thread(
                    target=self._drain_queue_loop,
                    name="jarvis-mic-consumer",
                    daemon=True,
                )
                self._consumer_thread.start()
                self._stream.start()
                self.active = True
                self.fallback_mode = False
                log_stderr(
                    f"Mic stream started on '{self.device_name}' (idx={target_idx}, native_sr={opened_rate})",
                    worker="stt_parser",
                )
                return True
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                log_stderr(f"Shared mic capture unavailable ({exc}); falling back to stt.feed_audio", worker="stt_parser")
                self._stop_evt.set()
                self._stream = None
                self.active = False
                self.fallback_mode = True
                return False

    def stop(self) -> None:
        with self._lock:
            stream = self._stream
            consumer = self._consumer_thread
            self._stream = None
            self._consumer_thread = None
            self.active = False
            self._stop_evt.set()

        # Stop PortAudio stream OUTSIDE lock and NEVER from inside callback thread.
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Error closing shared mic stream: {exc}", worker="stt_parser")
        if consumer is not None and consumer is not threading.current_thread():
            consumer.join(timeout=0.5)
