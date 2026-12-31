"""Silero VAD ONNX session + deterministic energy/ZCR fallback & 2.0s silence countdown."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.rpc import log_stderr

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # 32 ms at 16 kHz (matches Silero VAD 512-sample window)
DEFAULT_SILENCE_TIMEOUT_S = 2.0
MIN_SILENCE_TIMEOUT_S = 1.0
MAX_SILENCE_TIMEOUT_S = 4.0
DEFAULT_MIN_SPEECH_S = 0.4


@dataclass(frozen=True)
class VadEvent:
    event: str
    params: dict[str, Any] = field(default_factory=dict)


class _SileroOnnxBackend:
    """Thin onnxruntime wrapper for Silero VAD v4/v5 ONNX models."""

    def __init__(self, model_path: Path) -> None:
        import onnxruntime as ort  # type: ignore[import-not-found]

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(model_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = [inp.name for inp in self._session.get_inputs()]
        self._output_names = [out.name for out in self._session.get_outputs()]
        self.reset_states()

    def reset_states(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)

    def prob(self, frame: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
        wav = np.asarray(frame, dtype=np.float32).ravel()
        if wav.size < FRAME_SAMPLES:
            wav = np.pad(wav, (0, FRAME_SAMPLES - wav.size))
        elif wav.size > FRAME_SAMPLES:
            wav = wav[:FRAME_SAMPLES]
        x = wav.reshape(1, -1)

        if "state" in self._input_names:
            # Silero VAD v5 expects 64-sample context prepended for 16 kHz.
            x_ctx = np.concatenate([self._context, x], axis=1)
            self._context = x[:, -64:].copy()
            feeds = {
                "input": x_ctx,
                "state": self._state,
                "sr": np.array(sample_rate, dtype=np.int64),
            }
            out = self._session.run(None, feeds)
            prob = float(np.asarray(out[0]).ravel()[0])
            if len(out) > 1:
                self._state = np.asarray(out[1], dtype=np.float32)
            return prob

        # Silero VAD v4 signature: input, h, c, sr
        feeds = {
            "input": x,
            "sr": np.array([sample_rate], dtype=np.int64),
            "h": self._h,
            "c": self._c,
        }
        out = self._session.run(None, feeds)
        prob = float(np.asarray(out[0]).ravel()[0])
        if len(out) >= 3:
            self._h = np.asarray(out[1], dtype=np.float32)
            self._c = np.asarray(out[2], dtype=np.float32)
        return prob


def _energy_zcr_speech_prob(frame: np.ndarray, noise_rms: float) -> float:
    """Deterministic speech probability estimator using RMS + ZCR + band ratio."""
    wav = np.asarray(frame, dtype=np.float32).ravel()
    if wav.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(wav * wav)))
    if rms < max(0.008, noise_rms * 2.2):
        return 0.05

    # Zero-crossing rate (speech typically 0.02..0.28; broadband hiss/clicks often higher)
    signs = np.signbit(wav)
    zcr = float(np.mean(signs[1:] != signs[:-1])) if wav.size > 1 else 0.0
    if zcr > 0.45:
        return 0.25

    # Simple spectral concentration in 150-3500 Hz speech band
    if wav.size >= 64:
        spec = np.abs(np.fft.rfft(wav * np.hanning(wav.size)))
        freqs = np.fft.rfft(wav).size
        low_idx = max(1, int(0.02 * freqs))
        high_idx = max(low_idx + 1, int(0.45 * freqs))
        total_e = float(np.sum(spec) + 1e-9)
        speech_e = float(np.sum(spec[low_idx:high_idx]))
        band_ratio = speech_e / total_e
    else:
        band_ratio = 0.6

    snr = rms / max(noise_rms, 0.003)
    score = min(1.0, 0.35 * min(snr / 4.0, 1.5) + 0.45 * band_ratio + (0.2 if 0.01 <= zcr <= 0.32 else 0.0))
    return float(max(0.0, min(1.0, score)))


class SileroVadSession:
    """Voice activity detector with exact 2.0s (1.0-4.0s) silence countdown state machine."""

    def __init__(
        self,
        model_path: Path | None = None,
        silence_timeout_s: float = DEFAULT_SILENCE_TIMEOUT_S,
        min_speech_s: float = DEFAULT_MIN_SPEECH_S,
        speech_threshold: float = 0.5,
        sample_rate: int = SAMPLE_RATE,
    ) -> None:
        self.sample_rate = sample_rate
        self.silence_timeout_s = self._clamp_timeout(silence_timeout_s)
        self.min_speech_s = max(0.1, float(min_speech_s))
        self.speech_threshold = float(speech_threshold)
        self._onnx: _SileroOnnxBackend | None = None
        self.backend_name = "energy_zcr_fallback"

        if model_path is not None and model_path.exists():
            try:
                self._onnx = _SileroOnnxBackend(model_path)
                self.backend_name = "silero_onnx"
                log_stderr(f"Loaded Silero VAD ONNX from {model_path}", worker="stt_parser")
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Silero VAD ONNX load failed, using energy fallback: {exc}", worker="stt_parser")

        self.state: str = "idle"
        self.remaining_s: float = self.silence_timeout_s
        self.speech_duration_s: float = 0.0
        self.total_duration_s: float = 0.0
        self._noise_rms: float = 0.005
        self._last_countdown_emit_s: float = -1.0
        self._pcm_chunks: list[np.ndarray] = []

    @staticmethod
    def _clamp_timeout(value: float) -> float:
        return max(MIN_SILENCE_TIMEOUT_S, min(MAX_SILENCE_TIMEOUT_S, float(value)))

    def start_listening(self, silence_timeout_s: float | None = None) -> None:
        if silence_timeout_s is not None:
            self.silence_timeout_s = self._clamp_timeout(silence_timeout_s)
        self.reset()

    def reset(self) -> None:
        self.state = "idle"
        self.remaining_s = self.silence_timeout_s
        self.speech_duration_s = 0.0
        self.total_duration_s = 0.0
        self._last_countdown_emit_s = -1.0
        self._pcm_chunks.clear()
        if self._onnx is not None:
            self._onnx.reset_states()

    def get_audio_buffer(self) -> np.ndarray:
        if not self._pcm_chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._pcm_chunks).astype(np.float32, copy=False)

    def _classify_speech(
        self,
        pcm: np.ndarray | None,
        rms: float | None,
        is_speech: bool | None,
    ) -> tuple[bool, float]:
        if is_speech is not None:
            return bool(is_speech), 0.92 if is_speech else 0.05

        if pcm is not None and pcm.size > 0:
            if self._onnx is not None:
                prob = self._onnx.prob(pcm, self.sample_rate)
            else:
                prob = _energy_zcr_speech_prob(pcm, self._noise_rms)
            speech = prob >= self.speech_threshold
            if not speech:
                frame_rms = float(np.sqrt(np.mean(pcm * pcm)))
                self._noise_rms = 0.95 * self._noise_rms + 0.05 * min(frame_rms, 0.03)
            return speech, prob

        if rms is not None:
            prob = 0.85 if float(rms) >= max(0.015, self._noise_rms * 2.5) else 0.08
            speech = prob >= self.speech_threshold
            if not speech:
                self._noise_rms = 0.95 * self._noise_rms + 0.05 * min(float(rms), 0.03)
            return speech, prob

        return False, 0.0

    def process_frame(
        self,
        pcm: np.ndarray | None = None,
        rms: float | None = None,
        duration_s: float | None = None,
        is_speech: bool | None = None,
    ) -> list[VadEvent]:
        """Advance VAD state machine by one frame or explicit duration chunk."""
        events: list[VadEvent] = []
        if self.state in ("finalized", "aborted", "no_speech"):
            return events

        arr: np.ndarray | None = None
        if pcm is not None:
            arr = np.asarray(pcm, dtype=np.float32).ravel()
            if duration_s is None:
                duration_s = float(arr.size) / float(self.sample_rate)
        step_s = float(duration_s) if duration_s is not None else float(FRAME_SAMPLES) / float(self.sample_rate)
        if step_s <= 0.0:
            return events

        speech, prob = self._classify_speech(arr, rms, is_speech)
        self.total_duration_s += step_s

        if arr is not None and arr.size > 0 and (speech or self.state in ("speech_active", "silence_countdown")):
            self._pcm_chunks.append(arr)

        if self.state == "idle":
            if speech:
                self.state = "speech_active"
                self.speech_duration_s += step_s
                self.remaining_s = self.silence_timeout_s
                events.append(VadEvent("vad.speech_start", {"prob": round(prob, 3), "backend": self.backend_name}))
            return events

        if self.state == "speech_active":
            if speech:
                self.speech_duration_s += step_s
                self.remaining_s = self.silence_timeout_s
            else:
                self.state = "silence_countdown"
                self.remaining_s = max(0.0, self.silence_timeout_s - step_s)
                self._last_countdown_emit_s = self.remaining_s
                events.append(
                    VadEvent(
                        "vad.countdown",
                        {
                            "remaining_s": round(self.remaining_s, 3),
                            "total_s": round(self.silence_timeout_s, 3),
                        },
                    )
                )
                self._check_countdown_done(events)
            return events

        if self.state == "silence_countdown":
            if speech:
                # Speech resumed during countdown -> reset timer immediately
                self.state = "speech_active"
                self.speech_duration_s += step_s
                self.remaining_s = self.silence_timeout_s
                self._last_countdown_emit_s = -1.0
                events.append(
                    VadEvent(
                        "vad.countdown",
                        {
                            "remaining_s": round(self.remaining_s, 3),
                            "total_s": round(self.silence_timeout_s, 3),
                            "reset": True,
                        },
                    )
                )
                return events

            self.remaining_s = max(0.0, self.remaining_s - step_s)
            # Emit countdown updates smoothly (~every 0.1s or on completion)
            if (
                self._last_countdown_emit_s < 0.0
                or abs(self._last_countdown_emit_s - self.remaining_s) >= 0.09
                or self.remaining_s <= 0.0
            ):
                self._last_countdown_emit_s = self.remaining_s
                events.append(
                    VadEvent(
                        "vad.countdown",
                        {
                            "remaining_s": round(self.remaining_s, 3),
                            "total_s": round(self.silence_timeout_s, 3),
                        },
                    )
                )
            self._check_countdown_done(events)
            return events

        return events

    def _check_countdown_done(self, events: list[VadEvent]) -> None:
        if self.remaining_s > 1e-6:
            return
        if self.speech_duration_s + 1e-6 < self.min_speech_s:
            self.state = "no_speech"
            self._pcm_chunks.clear()
            events.append(
                VadEvent(
                    "vad.no_speech",
                    {
                        "reason": "below_min_speech",
                        "speech_duration_s": round(self.speech_duration_s, 3),
                        "min_speech_s": self.min_speech_s,
                    },
                )
            )
        else:
            self.state = "finalized"

    def force_flush(self) -> list[VadEvent]:
        """Instant flush (Enter key)."""
        if self.state in ("finalized", "aborted", "no_speech"):
            return []
        if self.speech_duration_s <= 0.0 and not self._pcm_chunks:
            self.state = "no_speech"
            return [VadEvent("vad.no_speech", {"reason": "empty_flush", "speech_duration_s": 0.0})]
        self.remaining_s = 0.0
        self.state = "finalized"
        return []

    def abort(self) -> list[VadEvent]:
        """Immediate abort (Esc key)."""
        self.state = "aborted"
        self.remaining_s = 0.0
        self._pcm_chunks.clear()
        return []

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "backend": self.backend_name,
            "silence_timeout_s": self.silence_timeout_s,
            "remaining_s": round(self.remaining_s, 3),
            "speech_duration_s": round(self.speech_duration_s, 3),
            "total_duration_s": round(self.total_duration_s, 3),
            "min_speech_s": self.min_speech_s,
            "buffered_samples": int(sum(c.size for c in self._pcm_chunks)),
        }
