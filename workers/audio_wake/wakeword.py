"""Optional lightweight offline wake word detector ('hey jarvis' / 'halo jarvis')."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from workers.audio_wake.dsp import SAMPLE_RATE, rms_energy


@dataclass
class WakeWordConfig:
    enabled: bool = False
    phrase: str = "hey jarvis"
    cooldown_s: float = 2.0
    min_utterance_s: float = 0.45
    max_utterance_s: float = 1.6


class LocalWakeWordDetector:
    """Energy-gated offline phrase trigger (disabled by default; delegates matching to local Whisper)."""

    def __init__(self, config: WakeWordConfig | None = None) -> None:
        self.config = config or WakeWordConfig()
        self._active = False
        self._chunks: list[np.ndarray] = []
        self._silence_s = 0.0
        self._cooldown_until_s = -10.0

    def configure(self, *, enabled: bool | None = None, phrase: str | None = None) -> dict[str, object]:
        if enabled is not None:
            self.config.enabled = bool(enabled)
        if phrase is not None and phrase.strip():
            self.config.phrase = phrase.strip().lower()
        return {
            "enabled": self.config.enabled,
            "phrase": self.config.phrase,
        }

    def match_transcript(self, text: str) -> bool:
        """Return True if a short offline transcript matches the configured wake phrase."""
        if not text:
            return False
        norm = re.sub(r"[^\w\s]", "", text.lower()).strip()
        target = re.sub(r"[^\w\s]", "", self.config.phrase.lower()).strip()
        variants = {target, "hey jarvis", "hei jarvis", "halo jarvis", "hi jarvis", "ok jarvis"}
        return any(v in norm for v in variants if v)

    def feed_frame(
        self,
        frame: np.ndarray,
        timestamp_s: float,
        ambient_rms: float,
    ) -> np.ndarray | None:
        """Accumulate a short voiced candidate clip for optional offline verification."""
        if not self.config.enabled or timestamp_s < self._cooldown_until_s:
            return None
        arr = np.asarray(frame, dtype=np.float32).ravel()
        if arr.size == 0:
            return None
        dur_s = arr.size / float(SAMPLE_RATE)
        energy = rms_energy(arr)
        voiced = energy >= max(0.015, ambient_rms * 2.8)

        if not self._active:
            if voiced:
                self._active = True
                self._chunks = [arr]
                self._silence_s = 0.0
            return None

        self._chunks.append(arr)
        total_s = sum(c.size for c in self._chunks) / float(SAMPLE_RATE)
        if voiced:
            self._silence_s = 0.0
        else:
            self._silence_s += dur_s

        if self._silence_s >= 0.35 or total_s >= self.config.max_utterance_s:
            clip = np.concatenate(self._chunks)
            self._chunks = []
            self._active = False
            self._silence_s = 0.0
            if total_s >= self.config.min_utterance_s:
                self._cooldown_until_s = timestamp_s + self.config.cooldown_s
                return clip
        return None
