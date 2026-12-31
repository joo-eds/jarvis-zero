"""Guided Multi-Distance 6-Pair Clap Training Wizard v2 (near / medium / far + optional negative noise)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from workers.audio_wake.clap_detector import ClapConfig, ClapDetector, ClapProfile
from workers.audio_wake.dsp import FRAME_SAMPLES, SAMPLE_RATE, extract_clap_features, rms_energy, to_db


def _friendly_reason(reason: str) -> str:
    mapping = {
        "below_energy_gate": "Agak terlalu pelan — coba tepuk sedikit lebih jelas",
        "low_band_ratio": "Terlalu mirip ketukan meja — tepuk dengan telapak tangan",
        "too_sustained": "Suara terlalu panjang — bukan tepukan singkat",
        "too_sharp_click": "Terlalu tipis seperti klik mouse/keyboard",
        "noisy_pre_onset": "Ruangan sedang agak bising — tunggu hening sebentar lalu ulangi",
        "keyboard_burst": "Terdeteksi suara ketikan keyboard — jeda sebentar lalu tepuk 2x",
        "interval_too_fast": "Tepukan terlalu rapat — beri jeda sedikit lebih santai",
        "interval_too_slow": "Jeda terlalu lama — tepuk 2x dalam satu ritme alami",
        "blacklisted_noise": "Mirip suara pengganggu yang diblokir",
    }
    return mapping.get(reason, "Belum terbaca sebagai tepuk 2x — coba ulangi")


def _stage_for_pair(pair_index: int, target_pairs: int) -> tuple[str, str]:
    if target_pairs <= 3:
        return "normal", "Tepuk 2x dengan gaya santai alami"
    third = max(1, target_pairs // 3)
    if pair_index < third:
        return "near", "Tepuk 2x dari dekat (~30 cm)"
    if pair_index < third * 2:
        return "medium", "Tepuk 2x dari jarak normal (~1 m)"
    return "far", "Tepuk 2x agak jauh / lebih pelan (~2–3 m)"


class ClapTrainingSession:
    """v2 multi-distance calibration: (1) 2s quiet -> (2) 6x varied pairs (+ optional noise) -> (3) free test."""

    def __init__(
        self,
        profile_path: Path,
        noise_duration_s: float = 2.0,
        target_pairs: int = 6,
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = FRAME_SAMPLES,
    ) -> None:
        self.profile_path = profile_path
        self.noise_duration_s = noise_duration_s
        self.target_pairs = target_pairs
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples

        self.state: str = "idle"
        self.ambient_rms: float = 0.004
        self.noise_floor_db: float = to_db(self.ambient_rms)
        self.captured_pairs: int = 0
        self.profile: ClapProfile | None = None

        self._noise_rms_samples: list[float] = []
        self._noise_start_s: float | None = None
        self._neg_start_s: float | None = None
        self._neg_ring = np.zeros(max(int(0.28 * sample_rate), frame_samples * 10), dtype=np.float32)
        self._negative_mfccs: list[list[float]] = []

        self._pair_mfccs: list[np.ndarray] = []
        self._pair_labels: list[str] = []
        self._pair_intervals_ms: list[float] = []
        self._pair_band_ratios: list[float] = []
        self._pair_peak_dbs: list[float] = []

        self._capture_detector = ClapDetector(
            config=ClapConfig(cooldown_ms=420.0, loopback_suppression=False, keyboard_guard_enabled=False),
            sample_rate=sample_rate,
            frame_samples=frame_samples,
        )
        self._test_detector: ClapDetector | None = None

    def cancel(self) -> None:
        self.state = "idle"
        self._noise_rms_samples.clear()
        self._noise_start_s = None
        self._neg_start_s = None
        self._capture_detector.reset_state()

    def start_noise_calibration(self) -> dict[str, Any]:
        self.state = "calibrating_noise"
        self._noise_rms_samples = []
        self._noise_start_s = None
        self._neg_start_s = None
        self._negative_mfccs = []
        self.captured_pairs = 0
        self._pair_mfccs = []
        self._pair_labels = []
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
                cooldown_ms=420.0,
                loopback_suppression=False,
                keyboard_guard_enabled=False,
            ),
            sample_rate=self.sample_rate,
            frame_samples=self.frame_samples,
        )
        self._capture_detector.noise_floor.ambient_rms = max(0.001, self.ambient_rms)
        return self.snapshot()

    def start_negative_capture(self, duration_s: float = 2.0) -> dict[str, Any]:
        """Optional 2s recording of distracting noise (keyboard typing, desk knock) to blacklist."""
        self.state = "capturing_negative"
        self._neg_start_s = None
        self._neg_duration_s = max(0.5, float(duration_s))
        self._neg_ring.fill(0.0)
        return self.snapshot()

    def finalize_profile(self) -> ClapProfile:
        if not self._pair_mfccs:
            raise ValueError("Cannot finalize clap profile without captured samples")

        mat = np.vstack(self._pair_mfccs).astype(np.float64)
        centroid = np.mean(mat, axis=0)
        norm = float(np.linalg.norm(centroid))
        if norm > 1e-9:
            centroid = centroid / norm

        # Multi-cluster threshold calibrated from leave-one-out template similarity so distances generalize.
        templates_list: list[list[float]] = []
        for vec in mat:
            vn = float(np.linalg.norm(vec))
            u = vec / vn if vn > 1e-9 else vec
            templates_list.append([round(float(v), 6) for v in u])

        sims = [float(np.dot(centroid, vec)) for vec in mat]
        mean_sim = float(np.mean(sims))
        std_sim = float(np.std(sims))
        threshold = float(np.clip(mean_sim - max(0.14, 1.8 * std_sim), 0.58, 0.82))

        self.profile = ClapProfile(
            mfcc_centroid=[round(float(v), 6) for v in centroid],
            mean_band_ratio=round(float(np.mean(self._pair_band_ratios)), 4),
            mean_interval_ms=round(float(np.mean(self._pair_intervals_ms)), 1),
            mean_peak_db=round(float(np.mean(self._pair_peak_dbs)), 2),
            ambient_rms=round(float(self.ambient_rms), 6),
            noise_floor_db=round(float(self.noise_floor_db), 2),
            similarity_threshold=round(threshold, 4),
            samples_trained=len(self._pair_mfccs) // 2 or self.captured_pairs,
            version=2,
            templates=templates_list,
            template_labels=list(self._pair_labels),
            negative_templates=list(self._negative_mfccs),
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
            config=ClapConfig(adaptive_noise_floor=False, cooldown_ms=800.0, loopback_suppression=False),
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
                self.ambient_rms = float(np.clip(np.percentile(arr, 75), 0.001, 0.08))
                self.noise_floor_db = to_db(self.ambient_rms)
                self.state = "noise_done"
                stage, instr = _stage_for_pair(0, self.target_pairs)
                return {
                    "phase": "noise_complete",
                    "state": self.state,
                    "progress": 1.0,
                    "ambient_rms": round(self.ambient_rms, 6),
                    "noise_floor_db": round(self.noise_floor_db, 2),
                    "distance_stage": stage,
                    "instruction": instr,
                }
            return {
                "phase": "noise_progress",
                "state": self.state,
                "progress": round(progress, 3),
                "current_db": round(to_db(self._noise_rms_samples[-1]), 2),
            }

        if self.state == "capturing_negative":
            arr = np.asarray(frame, dtype=np.float32).ravel()
            n = min(arr.size, self._neg_ring.size)
            self._neg_ring = np.roll(self._neg_ring, -n)
            self._neg_ring[-n:] = arr[-n:]
            if self._neg_start_s is None:
                self._neg_start_s = timestamp_s
            if float(np.max(np.abs(arr))) >= max(0.025, self.ambient_rms * 3.0):
                feats = extract_clap_features(self._neg_ring, sample_rate=self.sample_rate)
                if np.linalg.norm(feats.mfcc) > 1e-6 and len(self._negative_mfccs) < 30:
                    self._negative_mfccs.append([round(float(v), 6) for v in feats.mfcc])
            dur = getattr(self, "_neg_duration_s", 2.0)
            elapsed = timestamp_s - self._neg_start_s
            progress = min(1.0, elapsed / max(0.1, dur))
            if elapsed >= dur:
                self.state = "ready_to_test"
                return {
                    "phase": "negative_complete",
                    "state": self.state,
                    "progress": 1.0,
                    "negative_count": len(self._negative_mfccs),
                    "message": "Suara pengganggu berhasil direkam untuk diblokir.",
                }
            return {
                "phase": "negative_progress",
                "state": self.state,
                "progress": round(progress, 3),
            }

        if self.state == "capturing":
            prev_first = self._capture_detector._first_clap
            evt = self._capture_detector.process_frame(frame, timestamp_s=timestamp_s)
            cand = self._capture_detector.last_candidate

            if evt is not None:
                self._capture_detector.last_candidate = None
                stage_lbl, _ = _stage_for_pair(self.captured_pairs, self.target_pairs)
                second_mfcc = cand.features.mfcc if cand is not None else None
                if prev_first is not None:
                    self._pair_mfccs.append(prev_first.features.mfcc)
                    self._pair_labels.append(stage_lbl)
                if second_mfcc is not None:
                    self._pair_mfccs.append(second_mfcc)
                    self._pair_labels.append(stage_lbl)
                self._pair_intervals_ms.append(evt.interval_ms)
                self._pair_band_ratios.append(evt.band_ratio_1k_4k)
                self._pair_peak_dbs.append(evt.peak_db)
                self.captured_pairs += 1
                if self.captured_pairs >= self.target_pairs:
                    self.state = "ready_to_test"
                    next_stage, next_instr = "done", "Bagus! Semua variasi tepukan sudah direkam."
                else:
                    next_stage, next_instr = _stage_for_pair(self.captured_pairs, self.target_pairs)
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": True,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "interval_ms": round(evt.interval_ms, 1),
                    "band_ratio_1k_4k": round(evt.band_ratio_1k_4k, 3),
                    "peak_db": round(evt.peak_db, 2),
                    "distance_stage": next_stage,
                    "instruction": next_instr,
                    "message": f"Bagus! ({self.captured_pairs}/{self.target_pairs})",
                }

            if cand is not None and not cand.accepted:
                self._capture_detector.last_candidate = None
                stage_lbl, instr = _stage_for_pair(self.captured_pairs, self.target_pairs)
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": False,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "band_ratio_1k_4k": round(cand.features.band_ratio_1k_4k, 3),
                    "peak_db": round(cand.features.peak_db, 2),
                    "reason": cand.reason,
                    "distance_stage": stage_lbl,
                    "instruction": instr,
                    "message": _friendly_reason(cand.reason),
                }
            pair_rej = self._capture_detector.last_pair_rejection
            if pair_rej is not None:
                self._capture_detector.last_pair_rejection = None
                stage_lbl, instr = _stage_for_pair(self.captured_pairs, self.target_pairs)
                reason = str(pair_rej.get("reason") or "")
                return {
                    "phase": "capture",
                    "state": self.state,
                    "accepted": False,
                    "captured_pairs": self.captured_pairs,
                    "target_pairs": self.target_pairs,
                    "interval_ms": pair_rej.get("interval_ms"),
                    "reason": reason,
                    "distance_stage": stage_lbl,
                    "instruction": instr,
                    "message": _friendly_reason(reason),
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
                    "threshold_percent": int(round((self.profile.similarity_threshold if self.profile else 0.68) * 100)),
                    "interval_ms": round(evt.interval_ms, 1),
                    "band_ratio_1k_4k": round(evt.band_ratio_1k_4k, 3),
                    "reason": "matched",
                    "message": "Terdeteksi! Tepukan cocok.",
                }
            if cand is not None and not cand.accepted:
                self._test_detector.last_candidate = None
                raw_sim = cand.similarity if cand.similarity is not None else 0.0
                return {
                    "phase": "live_test",
                    "state": self.state,
                    "matched": False,
                    "score_percent": int(round(max(0.0, min(1.0, raw_sim)) * 100)),
                    "threshold_percent": int(round((self.profile.similarity_threshold if self.profile else 0.68) * 100)),
                    "band_ratio_1k_4k": round(cand.features.band_ratio_1k_4k, 3),
                    "reason": cand.reason,
                    "message": _friendly_reason(cand.reason),
                }
        return None

    def snapshot(self) -> dict[str, Any]:
        stage, instr = _stage_for_pair(self.captured_pairs, self.target_pairs)
        return {
            "state": self.state,
            "captured_pairs": self.captured_pairs,
            "target_pairs": self.target_pairs,
            "ambient_rms": round(self.ambient_rms, 6),
            "noise_floor_db": round(self.noise_floor_db, 2),
            "profile_saved": self.profile is not None,
            "similarity_threshold": self.profile.similarity_threshold if self.profile else None,
            "distance_stage": stage if self.captured_pairs < self.target_pairs else "done",
            "instruction": instr,
            "negative_count": len(self._negative_mfccs),
        }
