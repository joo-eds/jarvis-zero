"""Pure-NumPy acoustic speaker voiceprint enrollment and verification (Phase 7)."""

from __future__ import annotations

import base64
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from workers.audio_wake.dsp import SAMPLE_RATE, rms_energy
from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

N_VOICE_MFCC = 13
N_VOICE_MELS = 26
VOICE_FRAME_MS = 25.0
VOICE_HOP_MS = 10.0
VOICE_FFT_SIZE = 512


def _hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_voice_mel_fbank(
    sample_rate: int = SAMPLE_RATE,
    n_fft: int = VOICE_FFT_SIZE,
    n_mels: int = N_VOICE_MELS,
    fmin: float = 80.0,
    fmax: float = 7600.0,
) -> np.ndarray:
    mel_min = float(_hz_to_mel(fmin))
    mel_max = float(_hz_to_mel(min(fmax, sample_rate / 2.0 - 1.0)))
    mel_points = np.linspace(mel_min, mel_max, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    bins = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)

    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for m in range(1, n_mels + 1):
        left, center, right = int(bins[m - 1]), int(bins[m]), int(bins[m + 1])
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(max(0, left), min(center, fbank.shape[1])):
            fbank[m - 1, k] = (k - left) / max(1, center - left)
        for k in range(max(0, center), min(right, fbank.shape[1])):
            fbank[m - 1, k] = (right - k) / max(1, right - center)
    return fbank


def _build_dct_matrix(n_mfcc: int = N_VOICE_MFCC, n_mels: int = N_VOICE_MELS) -> np.ndarray:
    idx = np.arange(1, n_mfcc + 1, dtype=np.float64)[:, None]
    n = np.arange(n_mels, dtype=np.float64)[None, :]
    return math.sqrt(2.0 / n_mels) * np.cos(math.pi * idx * (n + 0.5) / n_mels)


_VOICE_FBANK = _build_voice_mel_fbank()
_VOICE_DCT = _build_dct_matrix()


def _compute_deltas(mfcc_frames: np.ndarray, width: int = 2) -> np.ndarray:
    """Compute delta-MFCC across time frames (T x D)."""
    n_frames = mfcc_frames.shape[0]
    if n_frames <= 1:
        return np.zeros_like(mfcc_frames)
    denom = 2.0 * sum(n * n for n in range(1, width + 1))
    padded = np.pad(mfcc_frames, ((width, width), (0, 0)), mode="edge")
    deltas = np.zeros_like(mfcc_frames)
    for n in range(1, width + 1):
        deltas += n * (padded[width + n : width + n + n_frames] - padded[width - n : width - n + n_frames])
    return deltas / max(denom, 1.0)


def extract_voiceprint(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Extract L2-normalized 52-dim (13 MFCC + 13 delta-MFCC mean/std) voiceprint."""
    arr = np.asarray(samples, dtype=np.float64).ravel()
    if arr.size < int(0.05 * sample_rate):
        raise ValueError("Audio sample too short for voiceprint extraction")

    arr = arr - np.mean(arr)
    peak = float(np.max(np.abs(arr)))
    if peak <= 1e-6:
        raise ValueError("Audio sample is silent")
    arr = arr / peak

    # Pre-emphasis filter highlights vocal formants.
    emphasized = np.empty_like(arr)
    emphasized[0] = arr[0]
    emphasized[1:] = arr[1:] - 0.97 * arr[:-1]

    frame_len = max(64, int(round(VOICE_FRAME_MS * sample_rate / 1000.0)))
    hop_len = max(32, int(round(VOICE_HOP_MS * sample_rate / 1000.0)))
    n_fft = VOICE_FFT_SIZE if frame_len <= VOICE_FFT_SIZE else 1024
    hamming = np.hamming(frame_len)
    fbank = (
        _VOICE_FBANK
        if (sample_rate == SAMPLE_RATE and n_fft == VOICE_FFT_SIZE)
        else _build_voice_mel_fbank(sample_rate=sample_rate, n_fft=n_fft)
    )

    frames: list[np.ndarray] = []
    energies: list[float] = []
    for start in range(0, max(1, emphasized.size - frame_len + 1), hop_len):
        seg = emphasized[start : start + frame_len]
        if seg.size < frame_len:
            seg = np.pad(seg, (0, frame_len - seg.size))
        e = rms_energy(seg)
        energies.append(e)
        frames.append(seg * hamming)

    if not frames:
        raise ValueError("No frames extracted from audio sample")

    # Voice activity selection: keep frames above 15% of median active energy.
    energy_arr = np.asarray(energies, dtype=np.float64)
    thresh = max(1e-5, float(np.percentile(energy_arr, 65)) * 0.25)
    active_indices = np.where(energy_arr >= thresh)[0]
    if active_indices.size < 3:
        active_indices = np.arange(len(frames))

    mfcc_list: list[np.ndarray] = []
    for idx in active_indices:
        spec = np.fft.rfft(frames[int(idx)], n=n_fft)
        power = (spec.real * spec.real + spec.imag * spec.imag) + 1e-12
        mel_e = np.maximum(fbank @ power, 1e-12)
        mfcc_vec = _VOICE_DCT @ np.log(mel_e)
        mfcc_list.append(mfcc_vec)

    mfcc_mat = np.vstack(mfcc_list)
    # Cepstral mean subtraction per utterance reduces channel bias while preserving speaker shape?
    # Keep raw spectral shape across mel bands (c1..c13 already skips c0) so speaker formants remain distinct.
    delta_mat = _compute_deltas(mfcc_mat)

    mfcc_mean = np.mean(mfcc_mat, axis=0)
    mfcc_std = np.std(mfcc_mat, axis=0)
    delta_mean = np.mean(delta_mat, axis=0)
    delta_std = np.std(delta_mat, axis=0)

    embedding = np.concatenate([mfcc_mean, mfcc_std, delta_mean, delta_std]).astype(np.float64)
    norm = float(np.linalg.norm(embedding))
    if norm <= 1e-9:
        raise ValueError("Degenerate zero-norm voiceprint")
    return (embedding / norm).astype(np.float32)


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    va = np.asarray(a, dtype=np.float64).ravel()
    vb = np.asarray(b, dtype=np.float64).ravel()
    if va.shape != vb.shape or va.size == 0:
        return 0.0
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 1e-9:
        return 0.0
    return float(np.clip(np.dot(va, vb) / denom, -1.0, 1.0))


def decode_pcm_b64(samples_b64: str) -> np.ndarray:
    """Decode base64-encoded float32 (or int16 if length not multiple of 4) PCM audio."""
    raw = base64.b64decode(samples_b64.encode("ascii"))
    if len(raw) == 0:
        return np.zeros(0, dtype=np.float32)
    if len(raw) % 4 == 0:
        arr = np.frombuffer(raw, dtype=np.float32)
        if np.all(np.isfinite(arr)) and np.max(np.abs(arr)) <= 10.0:
            return arr.copy()
    arr16 = np.frombuffer(raw[: (len(raw) // 2) * 2], dtype=np.int16)
    return (arr16.astype(np.float32) / 32768.0).copy()


def make_synthetic_voice(
    speaker_seed: int = 1,
    duration_s: float = 1.2,
    sample_rate: int = SAMPLE_RATE,
    pitch_hz: float | None = None,
    formant_shift: float = 1.0,
) -> np.ndarray:
    """Generate a deterministic harmonic + formant vocal waveform for speaker tests."""
    rng = np.random.default_rng(speaker_seed)
    n = int(duration_s * sample_rate)
    t = np.arange(n, dtype=np.float64) / sample_rate
    f0 = pitch_hz if pitch_hz is not None else (110.0 + (speaker_seed % 7) * 25.0)

    # Pitch contour with subtle natural vibrato
    f0_t = f0 * (1.0 + 0.025 * np.sin(2.0 * math.pi * 4.5 * t))
    phase = np.cumsum(2.0 * math.pi * f0_t / sample_rate)

    # Harmonic glottal source + formant emphasis
    sig = np.zeros(n, dtype=np.float64)
    formants = [
        (520.0 * formant_shift, 140.0, 1.0),
        (1450.0 * formant_shift, 220.0, 0.7),
        (2650.0 * formant_shift, 320.0, 0.45),
    ]
    for h in range(1, 28):
        fh = f0 * h
        if fh >= sample_rate * 0.45:
            break
        gain = 0.15 / h
        for fc, bw, fg in formants:
            gain += fg * math.exp(-0.5 * ((fh - fc) / bw) ** 2)
        sig += gain * np.sin(h * phase + float(rng.uniform(0, 0.3)))

    # Syllable-like amplitude modulation
    env = 0.55 + 0.45 * np.maximum(0.0, np.sin(2.0 * math.pi * 3.2 * t + float(rng.uniform(0, 1.5))))
    fade = np.minimum(1.0, t / 0.03) * np.minimum(1.0, (duration_s - t) / 0.03)
    out = sig * env * np.maximum(0.0, fade) + rng.normal(0.0, 0.005, size=n)
    peak = float(np.max(np.abs(out)))
    if peak > 1e-9:
        out = out / peak * 0.65
    return out.astype(np.float32)


@dataclass
class SpeakerProfile:
    speaker_id: str
    centroid: list[float]
    threshold: float
    samples_count: int
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "SpeakerProfile":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            speaker_id=str(data["speaker_id"]),
            centroid=[float(x) for x in data["centroid"]],
            threshold=float(data["threshold"]),
            samples_count=int(data.get("samples_count", 0)),
            updated_at=str(data.get("updated_at", utc_now_iso())),
        )


class SpeakerVerifier:
    """Manages voiceprint enrollment buffers, JSON + SQLite persistence, and verification."""

    def __init__(self, profile_path: Path, db_path: Path | None = None) -> None:
        self.profile_path = profile_path
        self.db_path = db_path
        self._buffers: dict[str, list[np.ndarray]] = {}
        self.profiles: dict[str, SpeakerProfile] = {}

        if self.db_path is not None:
            init_jarvis_db(self.db_path)
            self._load_from_db()

        if self.profile_path.exists():
            try:
                prof = SpeakerProfile.load(self.profile_path)
                self.profiles[prof.speaker_id] = prof
            except Exception:
                pass

    def _load_from_db(self) -> None:
        if self.db_path is None:
            return
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute(
                "SELECT speaker_id, centroid_json, threshold, samples_count, updated_at FROM speaker_profiles"
            ).fetchall()
            for r in rows:
                self.profiles[str(r["speaker_id"])] = SpeakerProfile(
                    speaker_id=str(r["speaker_id"]),
                    centroid=[float(x) for x in json.loads(r["centroid_json"])],
                    threshold=float(r["threshold"]),
                    samples_count=int(r["samples_count"]),
                    updated_at=str(r["updated_at"]),
                )
        finally:
            conn.close()

    def _save_to_db(self, profile: SpeakerProfile) -> None:
        if self.db_path is None:
            return
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO speaker_profiles (speaker_id, centroid_json, threshold, samples_count, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(speaker_id) DO UPDATE SET
                    centroid_json = excluded.centroid_json,
                    threshold = excluded.threshold,
                    samples_count = excluded.samples_count,
                    updated_at = excluded.updated_at
                """,
                (
                    profile.speaker_id,
                    json.dumps(profile.centroid),
                    profile.threshold,
                    profile.samples_count,
                    profile.updated_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def enroll_sample(
        self,
        speaker_id: str = "primary",
        samples: np.ndarray | None = None,
        samples_b64: str | None = None,
        synthetic: bool = False,
        sample_rate: int = SAMPLE_RATE,
    ) -> dict[str, Any]:
        sid = (speaker_id or "primary").strip() or "primary"
        if samples is None:
            if samples_b64:
                samples = decode_pcm_b64(samples_b64)
            elif synthetic:
                idx = len(self._buffers.get(sid, []))
                base_seed = abs(hash(sid)) % 1000 + 1
                samples = make_synthetic_voice(
                    speaker_seed=base_seed + idx,
                    pitch_hz=125.0 + (base_seed % 5) * 20.0,
                    formant_shift=1.0,
                )
            else:
                raise ValueError("Provide samples, samples_b64, or synthetic=True")

        emb = extract_voiceprint(samples, sample_rate=sample_rate)
        buf = self._buffers.setdefault(sid, [])
        buf.append(emb)
        return {
            "enrolled_sample": True,
            "speaker_id": sid,
            "samples_count": len(buf),
            "embedding_dim": int(emb.size),
        }

    def finalize(self, speaker_id: str = "primary") -> SpeakerProfile:
        sid = (speaker_id or "primary").strip() or "primary"
        buf = self._buffers.get(sid, [])
        if not buf:
            raise ValueError(f"No enrollment samples captured for speaker '{sid}'")

        mat = np.vstack(buf).astype(np.float64)
        centroid = np.mean(mat, axis=0)
        norm = float(np.linalg.norm(centroid))
        if norm > 1e-9:
            centroid = centroid / norm

        sims = [cosine_similarity(centroid, row) for row in mat]
        mean_sim = float(np.mean(sims))
        std_sim = float(np.std(sims)) if len(sims) > 1 else 0.02
        threshold = float(np.clip(mean_sim - max(0.08, 2.2 * std_sim), 0.72, 0.93))

        prof = SpeakerProfile(
            speaker_id=sid,
            centroid=[round(float(v), 6) for v in centroid],
            threshold=round(threshold, 4),
            samples_count=len(buf),
            updated_at=utc_now_iso(),
        )
        self.profiles[sid] = prof
        prof.save(self.profile_path)
        self._save_to_db(prof)
        return prof

    def verify(
        self,
        speaker_id: str = "primary",
        samples: np.ndarray | None = None,
        samples_b64: str | None = None,
        sample_rate: int = SAMPLE_RATE,
    ) -> dict[str, Any]:
        sid = (speaker_id or "primary").strip() or "primary"
        prof = self.profiles.get(sid)
        if prof is None and self.profiles:
            # Fallback to first available profile if default requested
            if sid == "primary":
                prof = next(iter(self.profiles.values()))
                sid = prof.speaker_id
        if prof is None:
            return {
                "verified": False,
                "score": 0.0,
                "threshold": 0.85,
                "speaker_id": sid,
                "error": "No speaker profile enrolled",
            }

        if samples is None:
            if samples_b64:
                samples = decode_pcm_b64(samples_b64)
            else:
                raise ValueError("Provide samples or samples_b64 for speaker verification")

        emb = extract_voiceprint(samples, sample_rate=sample_rate)
        score = cosine_similarity(np.asarray(prof.centroid, dtype=np.float32), emb)
        verified = score >= prof.threshold
        return {
            "verified": bool(verified),
            "score": round(score, 4),
            "threshold": round(prof.threshold, 4),
            "speaker_id": prof.speaker_id,
        }

    def get_status(self, speaker_id: str | None = None) -> dict[str, Any]:
        if speaker_id and speaker_id in self.profiles:
            p = self.profiles[speaker_id]
            return {
                "enrolled": True,
                "speaker_id": p.speaker_id,
                "samples_count": p.samples_count,
                "threshold": p.threshold,
                "updated_at": p.updated_at,
                "profile_path": str(self.profile_path),
            }
        if self.profiles:
            p = self.profiles.get("primary") or next(iter(self.profiles.values()))
            return {
                "enrolled": True,
                "speaker_id": p.speaker_id,
                "samples_count": p.samples_count,
                "threshold": p.threshold,
                "updated_at": p.updated_at,
                "profile_path": str(self.profile_path),
            }
        buffered = sum(len(v) for v in self._buffers.values())
        return {
            "enrolled": False,
            "speaker_id": None,
            "samples_count": buffered,
            "threshold": None,
            "updated_at": None,
            "profile_path": str(self.profile_path),
        }
