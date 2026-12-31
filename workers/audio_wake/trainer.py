"""Guided 3-step visual clap training wizard state machine (Q12)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from workers.audio_wake.clap_detector import ClapConfig, ClapDetector, ClapProfile
from workers.audio_wake.dsp import FRAME_SAMPLES, SAMPLE_RATE, rms_energy, to_db


class ClapTrainingSession:
    """3-step calibration: (1) 3s room noise -> (2) 8x double-clap -> (3) live test bench."""

    def __init__(
        self,
        profile_path: Path,
        noise_duration_s: float = 3.0,
        target_pairs: int = 8,
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = FRAME_SAMPLES,
    ) -> None:
        self.profile_path = profile_path
        self.noise_duration_s = noise_duration_s
        self.target_pairs = target_pairs
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples

        self.state: str = "idle"
        self.ambient_rms: float = 0.005
        self.noise_floor_db: float = to_db(self.ambient_rms)
        self.captured_pairs: int = 0
        self.profile: ClapProfile | None = None

        self._noise_rms_samples: list[float] = []
        self._noise_start_s: float | None = None
        self._pair_mfccs: list[np.ndarray] = []
        self._pair_intervals_ms: list[float] = []
        self._pair_band_ratios: list[float] = []
        self._pair_peak_dbs: list[float] = []

        self._capture_detector = ClapDetector(
            config=ClapConfig(cooldown_ms=450.0, loopback_suppression=False),
            sample_rate=sample_rate,
            frame_samples=frame_samples,
        )
        self._test_detector: ClapDetector | None = None

    def cancel(self) -> None:
        self.state = "idle"
        self._noise_rms_samples.clear()
        self._noise_start_s = None
        self._capture_detector.reset_state()

    def start_noise_calibration(self) -> dict[str, Any]:
        self.state = "calibrating_noise"
        self._noise_rms_samples = []
        self._noise_start_s = None
        self.captured_pairs = 0
        self._pair_mfccs = []
        self._pair_intervals_ms = []
        self._pair_band_ratios = []
        self._pair_peak_dbs = []
        self.profile = None
        return self.snapshot()

    def start_clap_capture(self) -> dict[str, Any]:
        self.state = "capturing"
        self._capture_detector = ClapDetector(
            config=ClapConfig(
                adaptive_noise_floor=False,
                cooldown_ms=450.0,
                loopback_suppression=False,
            ),
            sample_rate=self.sample_rate,
            frame_samples=self.frame_samples,
        )
        self._capture_detector.noise_floor.ambient_rms = max(0.001, self.ambient_rms)
        return self.snapshot()

    def finalize_profile(self) -> ClapProfile:
        if not self._pair_mfccs:
            raise ValueError("Cannot finalize clap profile without captured samples")

        mat = np.vstack(self._pair_mfccs).astype(np.float64)
        centroid = np.mean(mat, axis=0)
        norm = float(np.linalg.norm(centroid))
        if norm > 1e-9:
            centroid = centroid / norm

        sims = [float(np.dot(centroid, vec)) for vec in mat]
        mean_sim = float(np.mean(sims))
        std_sim = float(np.std(sims))
        # Calibrate threshold strictly within [0.65, 0.88] so natural clap variation still matches.
        threshold = float(np.clip(mean_sim - max(0.12, 1.8 * std_sim), 0.65, 0.88))

        self.profile = ClapProfile(
            mfcc_centroid=[round(float(v), 6) for v in centroid],
            mean_band_ratio=round(float(np.mean(self._pair_band_ratios)), 4),
            mean_interval_ms=round(float(np.mean(self._pair_intervals_ms)), 1),
            mean_peak_db=round(float(np.mean(self._pair_peak_dbs)), 2),
            ambient_rms=round(float(self.ambient_rms), 6),
            noise_floor_db=round(float(self.noise_floor_db), 2),
            similarity_threshold=round(threshold, 4),
            samples_trained=len(self._pair_mfccs) // 2 or self.captured_pairs,
        )
        self.profile.save(self.profile_path)
        self.state = "saved"
        return self.profile

    def start_live_test(self) -> dict[str, Any]:
        if self.profile is None:
            if self.profile_path.exists():
                self.profile = ClapProfile.load(self.profile_path)
            else:
                raise ValueError("No trained profile available for live test")
        self._test_detector = ClapDetector(
            config=ClapConfig(adaptive_noise_floor=False, cooldown_ms=900.0, loopback_suppression=False),
            profile=self.profile,
            sample_rate=self.sample_rate,
            frame_samples=self.frame_samples,
        )
        self.state = "live_test"
        return self.snapshot()

    def process_frame(self, frame: np.ndarray, timestamp_s: float) -> dict[str, Any] | None:
        if self.state == "calibrating_noise":
            if self._noise_start_s is None:
                self._noise_start_s = timestamp_s
            self._noise_rms_samples.append(rms_energy(frame))
            elapsed = timestamp_s - self._noise_start_s
            progress = min(1.0, elapsed / max(0.1, self.noise_duration_s))
            if elapsed >= self.noise_duration_s:
                arr = np.asarray(self._noise_rms_samples, dtype=np.float64)
                # Use 75th percentile to resist single accidental clicks during calibration.
                self.ambient_rms = float(np.clip(np.percentile(arr, 75), 0.001, 0.10))
                self.noise_floor_db = to_db(self.ambient_rms)
                self.state = "noise_done"
                return {
                    "phase": "noise_complete",
                    "state": self.state,
                    "progress": 1.0,
                    "ambient_rms": round(self.ambient_rms, 6),
                    "noise_floor_db": round(self.noise_floor_db, 2),
                }
            return {
                "phase": "noise_progress",
                "state": self.state,
                "progress": round(progress, 3),
                "current_db": round(to_db(self._noise_rms_samples[-1]), 2),
            }

        if self.state == "capturing":
            # Track first clap candidate temporarily so both claps contribute to centroid.
            prev_first = self._capture_detector._first_clap
            evt = self._capture_detector.process_frame(frame, timestamp_s=timestamp_s)
            cand = self._capture_detector.last_candidate

            if evt is not None:
                self._capture_detector.last_candidate = None
                second_mfcc = cand.features.mfcc if cand is not None else None
                if prev_first is not None:
                    self._pair_mfccs.append(prev_first.features.mfcc)
                if second_mfcc is not None:
                    self._pair_mfccs.append(second_mfcc)
                self._pair_intervals_ms.append(evt.interval_ms)
                self._pair_band_ratios.append(evt.band_ratio_1k_4k)
                self._pair_peak_dbs.append(evt.peak_db)
                self.captured_pairs += 1
                if self.captured_pairs >= self.target_pairs:
                    self.state = "ready_to_test"
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": True,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "interval_ms": round(evt.interval_ms, 1),
                    "band_ratio_1k_4k": round(evt.band_ratio_1k_4k, 3),
                    "peak_db": round(evt.peak_db, 2),
                    "message": f"Sampel {self.captured_pairs}/{self.target_pairs} diterima",
                }

            if cand is not None and not cand.accepted:
                self._capture_detector.last_candidate = None
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": False,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "band_ratio_1k_4k": round(cand.features.band_ratio_1k_4k, 3),
                    "peak_db": round(cand.features.peak_db, 2),
                    "reason": cand.reason,
                    "message": f"Ditolak ({cand.reason}) — ulangi tepuk 2x yang jelas",
                }
            pair_rej = self._capture_detector.last_pair_rejection
            if pair_rej is not None:
                self._capture_detector.last_pair_rejection = None
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": False,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "interval_ms": pair_rej.get("interval_ms"),
                    "reason": pair_rej.get("reason"),
                    "message": (
                        f"Ditolak ({pair_rej.get('reason')}, {pair_rej.get('interval_ms')} ms) "
                        "— jaga jeda 150–650 ms"
                    ),
                }
            return None

        if self.state == "live_test" and self._test_detector is not None:
            evt = self._test_detector.process_frame(frame, timestamp_s=timestamp_s)
            cand = self._test_detector.last_candidate
            if evt is not None:
                self._test_detector.last_candidate = None
                sim = evt.similarity if evt.similarity is not None else evt.confidence
                return {
                    "phase": "live_test",
                    "state": self.state,
                    "matched": True,
                    "score_percent": int(round(max(0.0, min(1.0, sim)) * 100)),
                    "threshold_percent": int(round((self.profile.similarity_threshold if self.profile else 0.78) * 100)),
                    "interval_ms": round(evt.interval_ms, 1),
                    "band_ratio_1k_4k": round(evt.band_ratio_1k_4k, 3),
                    "reason": "matched",
                }
            if cand is not None and not cand.accepted:
                self._test_detector.last_candidate = None
                raw_sim = cand.similarity if cand.similarity is not None else 0.0
                return {
                    "phase": "live_test",
                    "state": self.state,
                    "matched": False,
                    "score_percent": int(round(max(0.0, min(1.0, raw_sim)) * 100)),
                    "threshold_percent": int(round((self.profile.similarity_threshold if self.profile else 0.78) * 100)),
                    "band_ratio_1k_4k": round(cand.features.band_ratio_1k_4k, 3),
                    "reason": cand.reason,
                }
        return None

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "captured_pairs": self.captured_pairs,
            "target_pairs": self.target_pairs,
            "ambient_rms": round(self.ambient_rms, 6),
            "noise_floor_db": round(self.noise_floor_db, 2),
            "profile_saved": self.profile is not None,
            "similarity_threshold": self.profile.similarity_threshold if self.profile else None,
        }
