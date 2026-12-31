"""Pure NumPy DSP utilities: transient gate, 1-4 kHz band ratio, 13-dim MFCC, FFT bands."""

from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np

SAMPLE_RATE = 16000
FRAME_SAMPLES = 256  # 16 ms frames at 16 kHz
N_FFT = 1024
N_MELS = 26
N_MFCC = 13


def _hz_to_mel(hz: float | np.ndarray) -> float | np.ndarray:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_mel_filterbank(
    sample_rate: int = SAMPLE_RATE,
    n_fft: int = N_FFT,
    n_mels: int = N_MELS,
    fmin: float = 300.0,
    fmax: float = 7600.0,
) -> np.ndarray:
    mel_min = _hz_to_mel(fmin)
    mel_max = _hz_to_mel(min(fmax, sample_rate / 2.0 - 1.0))
    mel_points = np.linspace(mel_min, mel_max, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    bins = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)

    fbank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(left, min(center, fbank.shape[1])):
            fbank[m - 1, k] = (k - left) / max(1, center - left)
        for k in range(center, min(right, fbank.shape[1])):
            fbank[m - 1, k] = (right - k) / max(1, right - center)
    return fbank


def _build_dct_matrix(n_mfcc: int = N_MFCC, n_mels: int = N_MELS) -> np.ndarray:
    # Skip c0 (overall volume offset) and take c1..c13 for volume-invariant timbre.
    idx = np.arange(1, n_mfcc + 1, dtype=np.float64)[:, None]
    n = np.arange(n_mels, dtype=np.float64)[None, :]
    scale = math.sqrt(2.0 / n_mels)
    return scale * np.cos(math.pi * idx * (n + 0.5) / n_mels)


_MEL_FBANK = _build_mel_filterbank()
_DCT_MATRIX = _build_dct_matrix()
_FREQ_BINS_1024 = np.fft.rfftfreq(N_FFT, d=1.0 / SAMPLE_RATE)


def rms_energy(samples: np.ndarray) -> float:
    arr = np.asarray(samples, dtype=np.float64)
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr * arr)))


def to_db(value: float, floor_db: float = -96.0) -> float:
    if value <= 1e-6:
        return floor_db
    return max(floor_db, 20.0 * math.log10(value))


@dataclass(frozen=True)
class ClapFeatures:
    rms: float
    peak: float
    peak_db: float
    band_ratio_1k_4k: float
    duration_ms: float
    pre_onset_ratio: float
    mfcc: np.ndarray

    def passes_basic_gate(
        self,
        ambient_rms: float,
        sensitivity_multiplier: float = 3.2,
        min_peak_rms: float = 0.018,
        min_band_ratio: float = 0.24,
        max_duration_ms: float = 240.0,
        max_pre_onset_ratio: float = 0.36,
        min_duration_ms: float = 8.0,
    ) -> bool:
        min_rms = max(min_peak_rms, ambient_rms * sensitivity_multiplier)
        if self.peak < min_rms:
            return False
        if self.rms < min_rms * 0.10:
            return False
        if self.band_ratio_1k_4k < min_band_ratio:
            return False
        if self.duration_ms > max_duration_ms or self.duration_ms < min_duration_ms:
            return False
        if self.pre_onset_ratio > max_pre_onset_ratio:
            return False
        return True


def extract_clap_features(window: np.ndarray, sample_rate: int = SAMPLE_RATE) -> ClapFeatures:
    """Extract transient, spectral band-ratio (1-4 kHz), and normalized 13-dim MFCC features."""
    arr = np.asarray(window, dtype=np.float64).ravel()
    if arr.size == 0:
        return ClapFeatures(0.0, 0.0, -96.0, 0.0, 0.0, 1.0, np.zeros(N_MFCC, dtype=np.float32))

    # Remove DC offset
    arr = arr - np.mean(arr)
    rms = rms_energy(arr)
    abs_arr = np.abs(arr)
    peak = float(np.max(abs_arr))
    peak_db = to_db(peak)

    if peak <= 1e-6:
        return ClapFeatures(0.0, 0.0, -96.0, 0.0, 0.0, 1.0, np.zeros(N_MFCC, dtype=np.float32))

    peak_idx = int(np.argmax(abs_arr))

    # Pre-onset energy measured strictly before the sharp attack (>12 ms before peak).
    pre_end = max(0, peak_idx - int(0.012 * sample_rate))
    burst_start = max(0, peak_idx - int(0.005 * sample_rate))
    burst_end = min(arr.size, peak_idx + int(0.030 * sample_rate))
    burst_rms = max(rms_energy(arr[burst_start:burst_end]), 1e-6)

    if pre_end >= int(0.015 * sample_rate):
        pre_rms = rms_energy(arr[:pre_end])
        pre_onset_ratio = float(pre_rms / burst_rms)
    else:
        # Insufficient quiet lead-in -> check start of window directly.
        lead = arr[: max(1, int(0.010 * sample_rate))]
        pre_onset_ratio = float(rms_energy(lead) / burst_rms)

    # Smoothed 5 ms block envelope for impulse duration measurement.
    block = max(1, int(0.005 * sample_rate))
    n_blocks = max(1, arr.size // block)
    trimmed = arr[: n_blocks * block].reshape(n_blocks, block)
    env = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    env_max = float(np.max(env))
    if env_max > 1e-6:
        active = np.where(env >= env_max * 0.16)[0]
        duration_ms = float((active[-1] - active[0] + 1) * (block * 1000.0 / sample_rate)) if active.size else 0.0
    else:
        duration_ms = 0.0

    # Slice around impulse for spectral analysis with Dynamic Gain Normalization (distance-invariant MFCC)
    half_pre = int(0.008 * sample_rate)
    slice_start = max(0, peak_idx - half_pre)
    slice_end = min(arr.size, slice_start + N_FFT)
    spec_seg = np.zeros(N_FFT, dtype=np.float64)
    seg_data = arr[slice_start:slice_end]
    seg_peak = float(np.max(np.abs(seg_data))) if seg_data.size else 0.0
    if seg_peak > 1e-9:
        seg_data = seg_data / seg_peak
    spec_seg[: seg_data.size] = seg_data
    spec_seg *= np.hanning(N_FFT)

    spectrum = np.fft.rfft(spec_seg)
    power = (spectrum.real * spectrum.real + spectrum.imag * spectrum.imag) + 1e-12

    freqs = _FREQ_BINS_1024 if sample_rate == SAMPLE_RATE else np.fft.rfftfreq(N_FFT, d=1.0 / sample_rate)
    total_mask = (freqs >= 20.0) & (freqs <= min(8000.0, sample_rate / 2.0))
    mid_mask = (freqs >= 1000.0) & (freqs <= 4000.0)
    total_energy = float(np.sum(power[total_mask]))
    mid_energy = float(np.sum(power[mid_mask]))
    band_ratio = mid_energy / total_energy if total_energy > 1e-12 else 0.0

    # 13-dim volume-invariant MFCC fingerprint
    fbank = _MEL_FBANK if sample_rate == SAMPLE_RATE else _build_mel_filterbank(sample_rate=sample_rate)
    mel_energy = np.maximum(fbank @ power, 1e-12)
    log_mel = np.log(mel_energy)
    mfcc = _DCT_MATRIX @ log_mel
    norm = float(np.linalg.norm(mfcc))
    if norm > 1e-9:
        mfcc = mfcc / norm
    else:
        mfcc = np.zeros(N_MFCC, dtype=np.float64)

    return ClapFeatures(
        rms=rms,
        peak=peak,
        peak_db=peak_db,
        band_ratio_1k_4k=float(band_ratio),
        duration_ms=duration_ms,
        pre_onset_ratio=pre_onset_ratio,
        mfcc=mfcc.astype(np.float32),
    )


def compute_fft_bands(samples: np.ndarray, num_bands: int = 32, sample_rate: int = SAMPLE_RATE) -> list[float]:
    """Compute log-spaced normalized FFT energy bands (0.0..1.0) for the 60fps Holo Arc Ring."""
    arr = np.asarray(samples, dtype=np.float64).ravel()
    if arr.size == 0 or num_bands <= 0:
        return [0.0] * max(0, num_bands)

    fft_size = 512
    buf = np.zeros(fft_size, dtype=np.float64)
    tail = arr[-fft_size:]
    buf[: tail.size] = tail
    buf *= np.hanning(fft_size)
    mag = np.abs(np.fft.rfft(buf)) / (fft_size * 0.5)
    freqs = np.fft.rfftfreq(fft_size, d=1.0 / sample_rate)

    edges = np.geomspace(80.0, min(7800.0, sample_rate / 2.0 - 1.0), num_bands + 1)
    bands: list[float] = []
    for i in range(num_bands):
        mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if not np.any(mask):
            idx = int(np.argmin(np.abs(freqs - edges[i])))
            val = float(mag[idx])
        else:
            val = float(np.mean(mag[mask]))
        # Smooth perceptual compression into [0, 1]
        db = to_db(val, floor_db=-72.0)
        normalized = max(0.0, min(1.0, (db + 66.0) / 54.0))
        bands.append(round(normalized, 4))
    return bands


class AdaptiveNoiseFloor:
    """Continuous ambient noise floor tracker resistant to brief transient impulses."""

    def __init__(self, initial_rms: float = 0.005, min_rms: float = 0.001, max_rms: float = 0.15) -> None:
        self.ambient_rms = float(np.clip(initial_rms, min_rms, max_rms))
        self._min_rms = min_rms
        self._max_rms = max_rms

    def update(self, frame_rms: float, enabled: bool = True) -> float:
        if not enabled:
            return self.ambient_rms
        # Clamp upward jumps so sudden claps or door slams do not raise the room floor.
        clamped = min(float(frame_rms), self.ambient_rms * 2.0 + 0.002)
        if frame_rms > self.ambient_rms * 3.0:
            alpha = 0.03
        elif clamped > self.ambient_rms:
            alpha = 0.12
        else:
            alpha = 0.06
        self.ambient_rms = float(
            np.clip(self.ambient_rms * (1.0 - alpha) + clamped * alpha, self._min_rms, self._max_rms)
        )
        return self.ambient_rms

    @property
    def noise_floor_db(self) -> float:
        return to_db(self.ambient_rms)


def make_synthetic_clap(
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.85,
    duration_ms: float = 95.0,
    seed: int = 0,
) -> np.ndarray:
    """Generate a realistic sharp broadband clap impulse concentrated in 1-4 kHz."""
    rng = np.random.default_rng(seed)
    n = int(sample_rate * duration_ms / 1000.0)
    t = np.arange(n, dtype=np.float64) / sample_rate
    # Fast <1.5 ms attack + layered exponential decay
    attack = np.minimum(1.0, t / 0.0012)
    env = attack * (0.78 * np.exp(-t / 0.016) + 0.22 * np.exp(-t / 0.032))
    raw = rng.standard_normal(n)

    spec = np.fft.rfft(raw)
    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    # Emphasize 1.1 - 3.6 kHz characteristic clap body
    band_gain = np.where((freqs >= 1100.0) & (freqs <= 3600.0), 1.0, 0.08)
    band_gain = np.where((freqs >= 700.0) & (freqs < 1100.0), 0.35, band_gain)
    band_gain = np.where((freqs > 3600.0) & (freqs <= 5200.0), 0.30, band_gain)
    shaped = np.fft.irfft(spec * band_gain, n=n) * env

    peak = float(np.max(np.abs(shaped)))
    if peak > 1e-9:
        shaped = shaped / peak * amplitude
    return shaped.astype(np.float32)


def make_synthetic_thud(
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.85,
    duration_ms: float = 120.0,
    seed: int = 0,
) -> np.ndarray:
    """Generate a low-frequency desk thud (80-220 Hz) for negative/false-positive testing."""
    rng = np.random.default_rng(seed)
    n = int(sample_rate * duration_ms / 1000.0)
    t = np.arange(n, dtype=np.float64) / sample_rate
    env = np.minimum(1.0, t / 0.004) * np.exp(-t / 0.030)
    freq = 115.0 + float(rng.uniform(-18.0, 18.0))
    tone = np.sin(2.0 * math.pi * freq * t) + 0.45 * np.sin(2.0 * math.pi * (freq * 1.6) * t)
    sig = tone * env
    peak = float(np.max(np.abs(sig)))
    if peak > 1e-9:
        sig = sig / peak * amplitude
    return sig.astype(np.float32)


def make_synthetic_speech_burst(
    sample_rate: int = SAMPLE_RATE,
    duration_ms: float = 420.0,
    amplitude: float = 0.55,
) -> np.ndarray:
    """Generate a sustained voiced burst (>300 ms) simulating speech/music."""
    n = int(sample_rate * duration_ms / 1000.0)
    t = np.arange(n, dtype=np.float64) / sample_rate
    env = np.minimum(1.0, t / 0.03) * np.minimum(1.0, (duration_ms / 1000.0 - t) / 0.04)
    wave = (
        0.55 * np.sin(2.0 * math.pi * 180.0 * t)
        + 0.30 * np.sin(2.0 * math.pi * 540.0 * t)
        + 0.15 * np.sin(2.0 * math.pi * 1450.0 * t)
    )
    sig = wave * np.maximum(0.0, env)
    peak = float(np.max(np.abs(sig)))
    if peak > 1e-9:
        sig = sig / peak * amplitude
    return sig.astype(np.float32)
