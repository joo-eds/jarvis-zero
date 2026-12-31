"""Executable audio_wake sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np

from workers.audio_wake.audio_io import AudioInputManager
from workers.audio_wake.clap_detector import ClapConfig, ClapDetector, ClapProfile
from workers.audio_wake.dsp import (
    FRAME_SAMPLES,
    SAMPLE_RATE,
    compute_fft_bands,
    make_synthetic_clap,
    make_synthetic_thud,
    rms_energy,
    to_db,
)
from workers.audio_wake.gestures import GestureConfig, GestureDetector, make_synthetic_snap
from workers.audio_wake.speaker_id import SpeakerVerifier
from workers.audio_wake.trainer import ClapTrainingSession
from workers.audio_wake.wakeword import LocalWakeWordDetector
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr


class AudioWakeWorker:
    def __init__(self) -> None:
        self.paths = resolve_paths()
        self.rpc = JsonRpcServer(worker_name="audio_wake")
        self._lock = threading.Lock()
        self.mic_muted = False
        self.fft_streaming = False
        self._last_fft_emit = 0.0
        self._fft_ring = np.zeros(512, dtype=np.float32)
        self._sim_clock_s = time.monotonic()
        self._last_event: dict[str, Any] | None = None

        profile: ClapProfile | None = None
        if self.paths.clap_profile.exists():
            try:
                profile = ClapProfile.load(self.paths.clap_profile)
                log_stderr(f"Loaded clap profile ({profile.samples_trained} samples)")
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Failed to load clap_profile.json: {exc}")

        self.detector = ClapDetector(config=ClapConfig(), profile=profile)
        self.gesture_detector = GestureDetector(config=GestureConfig())
        self.wakeword_detector = LocalWakeWordDetector()
        self.speaker_verifier = SpeakerVerifier(
            profile_path=self.paths.config_dir / "speaker_profile.json",
            db_path=self.paths.jarvis_db,
        )
        self.trainer = ClapTrainingSession(profile_path=self.paths.clap_profile)
        self.audio = AudioInputManager(on_frame=self._on_live_frame)
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("audio.get_status", self._handle_get_status)
        self.rpc.register("audio.update_config", self._handle_update_config)
        self.rpc.register("audio.set_muted", self._handle_set_muted)
        self.rpc.register("audio.set_fft_streaming", self._handle_set_fft_streaming)
        self.rpc.register("audio.inject_test_double_clap", self._handle_inject_double_clap)
        self.rpc.register("audio.inject_test_thud", self._handle_inject_thud)
        self.rpc.register("audio.inject_test_noise", self._handle_inject_noise)
        self.rpc.register("trainer.start", self._handle_trainer_start)
        self.rpc.register("trainer.start_capture", self._handle_trainer_capture)
        self.rpc.register("trainer.finalize", self._handle_trainer_finalize)
        self.rpc.register("trainer.start_live_test", self._handle_trainer_live_test)
        self.rpc.register("trainer.cancel", self._handle_trainer_cancel)
        self.rpc.register("speaker.enroll_sample", self._handle_speaker_enroll_sample)
        self.rpc.register("speaker.finalize", self._handle_speaker_finalize)
        self.rpc.register("speaker.verify", self._handle_speaker_verify)
        self.rpc.register("speaker.get_status", self._handle_speaker_get_status)
        self.rpc.register("gesture.configure", self._handle_gesture_configure)
        self.rpc.register("audio.inject_test_triple_clap", self._handle_inject_triple_clap)
        self.rpc.register("audio.inject_test_snap_pair", self._handle_inject_snap_pair)
        self.rpc.register("audio.mark_false_trigger", self._handle_mark_false_trigger)
        self.rpc.register("audio.list_devices", self._handle_list_devices)
        self.rpc.register("audio.select_device", self._handle_select_device)
        self.rpc.register("trainer.start_negative", self._handle_trainer_negative)
        self.rpc.register("wakeword.configure", self._handle_wakeword_configure)
        self.rpc.register("shutdown", self._handle_shutdown)

    def _next_sim_time(self, advance_s: float = 0.0) -> float:
        now = time.monotonic()
        if now > self._sim_clock_s:
            self._sim_clock_s = now
        self._sim_clock_s += advance_s
        return self._sim_clock_s

    def _on_live_frame(self, frame: np.ndarray, timestamp_s: float, loopback_rms: float) -> None:
        self._process_frame(frame, timestamp_s, loopback_rms, emit_fft_force=False)

    def _process_frame(
        self,
        frame: np.ndarray,
        timestamp_s: float,
        loopback_rms: float = 0.0,
        emit_fft_force: bool = False,
    ) -> dict[str, Any] | None:
        if self.mic_muted:
            return None

        arr = np.asarray(frame, dtype=np.float32).ravel()
        if arr.size == 0:
            return None

        with self._lock:
            n = min(arr.size, self._fft_ring.size)
            self._fft_ring = np.roll(self._fft_ring, -n)
            self._fft_ring[-n:] = arr[-n:]

            if self.trainer.state in ("calibrating_noise", "capturing", "capturing_negative", "live_test"):
                update = self.trainer.process_frame(arr, timestamp_s=timestamp_s)
                if update is not None:
                    self.rpc.notify("trainer.progress", update)
                result_event = update
            else:
                evt = self.detector.process_frame(arr, timestamp_s=timestamp_s, loopback_rms=loopback_rms)
                if evt is not None:
                    payload = evt.to_dict()
                    self._last_event = payload
                    self.rpc.notify("clap.detected", payload)
                    clap1_ts = evt.timestamp_s - (evt.interval_ms / 1000.0)
                    self.gesture_detector.notify_double_clap(clap1_ts, evt.timestamp_s)
                    result_event = payload
                else:
                    result_event = None

                gesture_evt = self.gesture_detector.process_frame(
                    arr,
                    timestamp_s=timestamp_s,
                    ambient_rms=self.detector.noise_floor.ambient_rms,
                    loopback_rms=loopback_rms,
                    loopback_suppression=self.detector.config.loopback_suppression,
                )
                if gesture_evt is not None:
                    g_payload = gesture_evt.to_dict()
                    self.rpc.notify("gesture.detected", g_payload)
                    if result_event is None:
                        result_event = g_payload

            should_emit_fft = self.fft_streaming and (emit_fft_force or (timestamp_s - self._last_fft_emit) >= 0.033)
            if should_emit_fft:
                self._last_fft_emit = timestamp_s
                bands = compute_fft_bands(self._fft_ring, num_bands=32)
                self.rpc.notify(
                    "audio.fft_frame",
                    {
                        "bands": bands,
                        "rms": round(rms_energy(arr), 5),
                        "db": round(to_db(rms_energy(arr)), 1),
                        "noise_floor_db": round(self.detector.noise_floor.noise_floor_db, 1),
                    },
                )
            return result_event

    def _feed_signal(self, signal: np.ndarray, loopback_rms: float = 0.0) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        pos = 0
        step_s = FRAME_SAMPLES / SAMPLE_RATE
        # Respect cooldown cleanly between synthetic calls by jumping virtual clock if idle.
        t = self._next_sim_time(0.0)
        emit_step = 0
        while pos + FRAME_SAMPLES <= len(signal):
            frame = signal[pos : pos + FRAME_SAMPLES]
            out = self._process_frame(frame, t, loopback_rms=loopback_rms, emit_fft_force=(emit_step % 3 == 0))
            if out is not None:
                events.append(out)
            pos += FRAME_SAMPLES
            t = self._next_sim_time(step_s)
            emit_step += 1
        return events

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "audio_wake",
            "trainer_state": self.trainer.state,
            "timestamp": time.time(),
        }

    def _handle_get_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        cfg = self.detector.config
        return {
            "worker": "audio_wake",
            "mic_muted": self.mic_muted,
            "fft_streaming": self.fft_streaming,
            "profile_loaded": self.detector.profile is not None,
            "profile_path": str(self.paths.clap_profile),
            "samples_trained": self.detector.profile.samples_trained if self.detector.profile else 0,
            "similarity_threshold": (
                self.detector.profile.similarity_threshold if self.detector.profile else None
            ),
            "noise_floor_db": round(self.detector.noise_floor.noise_floor_db, 2),
            "trainer": self.trainer.snapshot(),
            "last_event": self._last_event,
            "audio_io": self.audio.status,
            "config": {
                "sensitivity_multiplier": cfg.sensitivity_multiplier,
                "adaptive_noise_floor": cfg.adaptive_noise_floor,
                "min_interval_ms": cfg.min_interval_ms,
                "max_interval_ms": cfg.max_interval_ms,
                "cooldown_ms": cfg.cooldown_ms,
                "loopback_suppression": cfg.loopback_suppression,
            },
        }

    def _handle_update_config(self, params: dict[str, Any]) -> dict[str, Any]:
        cfg = self.detector.config
        if "sensitivity_multiplier" in params:
            cfg.sensitivity_multiplier = float(np.clip(float(params["sensitivity_multiplier"]), 1.8, 12.0))
        if "adaptive_noise_floor" in params:
            cfg.adaptive_noise_floor = bool(params["adaptive_noise_floor"])
        if "min_interval_ms" in params:
            cfg.min_interval_ms = float(np.clip(float(params["min_interval_ms"]), 80.0, 400.0))
        if "max_interval_ms" in params:
            cfg.max_interval_ms = float(np.clip(float(params["max_interval_ms"]), 350.0, 1200.0))
        if "cooldown_ms" in params:
            cfg.cooldown_ms = float(np.clip(float(params["cooldown_ms"]), 300.0, 5000.0))
        if "loopback_suppression" in params:
            cfg.loopback_suppression = bool(params["loopback_suppression"])
        return {"updated": True, "config": self._handle_get_status({})["config"]}

    def _handle_set_muted(self, params: dict[str, Any]) -> dict[str, Any]:
        self.mic_muted = bool(params.get("muted", not self.mic_muted))
        return {"mic_muted": self.mic_muted}

    def _handle_set_fft_streaming(self, params: dict[str, Any]) -> dict[str, Any]:
        self.fft_streaming = bool(params.get("enabled", False))
        return {"fft_streaming": self.fft_streaming}

    def _handle_inject_double_clap(self, params: dict[str, Any]) -> dict[str, Any]:
        interval_ms = float(params.get("interval_ms", 280.0))
        amplitude = float(params.get("amplitude", 0.85))
        loopback_rms = float(params.get("loopback_rms", 0.0))
        seed = int(params.get("seed", int(time.time() * 100) % 10000))

        # Jump virtual clock past cooldown only when explicitly requested by simulation button.
        if params.get("bypass_cooldown", True):
            self._next_sim_time(2.0)

        c1 = make_synthetic_clap(amplitude=amplitude, seed=seed)
        c2 = make_synthetic_clap(amplitude=amplitude * 0.96, seed=seed + 1)
        gap = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - len(c1))
        signal = np.concatenate(
            [
                np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
                c1,
                np.zeros(gap, dtype=np.float32),
                c2,
                np.zeros(int(0.15 * SAMPLE_RATE), dtype=np.float32),
            ]
        )
        events = self._feed_signal(signal, loopback_rms=loopback_rms)
        return {"injected": True, "triggered": len(events) > 0, "events": events}

    def _handle_inject_thud(self, params: dict[str, Any]) -> dict[str, Any]:
        self._next_sim_time(2.0)
        seed = int(params.get("seed", 77))
        t1 = make_synthetic_thud(amplitude=0.88, seed=seed)
        t2 = make_synthetic_thud(amplitude=0.85, seed=seed + 1)
        signal = np.concatenate(
            [
                np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
                t1,
                np.zeros(int(0.22 * SAMPLE_RATE), dtype=np.float32),
                t2,
                np.zeros(int(0.15 * SAMPLE_RATE), dtype=np.float32),
            ]
        )
        events = self._feed_signal(signal)
        return {"injected": True, "triggered": any(e.get("matched", True) for e in events), "events": events}

    def _handle_inject_noise(self, params: dict[str, Any]) -> dict[str, Any]:
        duration_s = float(params.get("duration_s", 0.6))
        level = float(params.get("rms", 0.006))
        rng = np.random.default_rng(int(time.time() * 1000) % 100000)
        signal = (rng.standard_normal(int(duration_s * SAMPLE_RATE)) * level).astype(np.float32)
        events = self._feed_signal(signal)
        return {"injected": True, "events": events, "trainer": self.trainer.snapshot()}

    def _handle_trainer_start(self, params: dict[str, Any]) -> dict[str, Any]:
        noise_duration_s = float(params.get("noise_duration_s", 2.0))
        target_pairs = int(params.get("target_pairs", 6))
        self.trainer = ClapTrainingSession(
            profile_path=self.paths.clap_profile,
            noise_duration_s=max(0.3, min(10.0, noise_duration_s)),
            target_pairs=max(3, min(12, target_pairs)),
        )
        snap = self.trainer.start_noise_calibration()
        self.rpc.notify("trainer.progress", {"phase": "noise_started", **snap})
        return snap

    def _handle_trainer_negative(self, params: dict[str, Any]) -> dict[str, Any]:
        dur = float(params.get("duration_s", 2.0))
        snap = self.trainer.start_negative_capture(duration_s=dur)
        self.rpc.notify("trainer.progress", {"phase": "negative_started", **snap})
        return snap

    def _handle_mark_false_trigger(self, _params: dict[str, Any]) -> dict[str, Any]:
        mfccs = list(self.detector.last_pair_mfccs)
        if not mfccs:
            return {"added": 0, "message": "Belum ada pemicu tepukan terakhir."}
        if self.detector.profile is None:
            if self.paths.clap_profile.exists():
                self.detector.profile = ClapProfile.load(self.paths.clap_profile)
            else:
                self.detector.profile = ClapProfile(
                    mfcc_centroid=[round(float(v), 6) for v in mfccs[0]],
                    mean_band_ratio=0.35,
                    mean_interval_ms=300.0,
                    mean_peak_db=-12.0,
                    ambient_rms=self.detector.noise_floor.ambient_rms,
                    noise_floor_db=self.detector.noise_floor.noise_floor_db,
                    similarity_threshold=0.65,
                    samples_trained=0,
                    version=2,
                )
        for vec in mfccs:
            self.detector.profile.add_negative_sample(vec)
        self.detector.profile.save(self.paths.clap_profile)
        self.detector.last_pair_mfccs = []
        return {
            "added": len(mfccs),
            "negative_count": len(self.detector.profile.negative_templates),
            "message": "Suara tersebut ditandai bukan tepukan dan diblokir.",
        }

    def _handle_list_devices(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"devices": self.audio.list_devices()}

    def _handle_select_device(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = params.get("device_index")
        idx = int(raw) if raw is not None else None
        return self.audio.select_device(idx)

    def _handle_wakeword_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.wakeword_detector.configure(
            enabled=params.get("enabled"),
            phrase=params.get("phrase"),
        )

    def _handle_trainer_capture(self, _params: dict[str, Any]) -> dict[str, Any]:
        snap = self.trainer.start_clap_capture()
        self.rpc.notify("trainer.progress", {"phase": "capture_started", **snap})
        return snap

    def _handle_trainer_finalize(self, _params: dict[str, Any]) -> dict[str, Any]:
        profile = self.trainer.finalize_profile()
        self.detector.set_profile(profile)
        snap = self.trainer.snapshot()
        self.rpc.notify("trainer.progress", {"phase": "profile_saved", "profile": profile.to_dict(), **snap})
        return {"profile": profile.to_dict(), "trainer": snap}

    def _handle_trainer_live_test(self, _params: dict[str, Any]) -> dict[str, Any]:
        snap = self.trainer.start_live_test()
        self.rpc.notify("trainer.progress", {"phase": "live_test_started", **snap})
        return snap

    def _handle_trainer_cancel(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.trainer.cancel()
        snap = self.trainer.snapshot()
        self.rpc.notify("trainer.progress", {"phase": "cancelled", **snap})
        return snap

    def _handle_speaker_enroll_sample(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.speaker_verifier.enroll_sample(
            speaker_id=str(params.get("speaker_id", "primary")),
            samples_b64=params.get("samples_b64"),
            synthetic=bool(params.get("synthetic", False)),
        )

    def _handle_speaker_finalize(self, params: dict[str, Any]) -> dict[str, Any]:
        prof = self.speaker_verifier.finalize(speaker_id=str(params.get("speaker_id", "primary")))
        return {"profile": prof.to_dict(), "status": self.speaker_verifier.get_status(prof.speaker_id)}

    def _handle_speaker_verify(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.speaker_verifier.verify(
            speaker_id=str(params.get("speaker_id", "primary")),
            samples_b64=params.get("samples_b64"),
        )

    def _handle_speaker_get_status(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.speaker_verifier.get_status(speaker_id=params.get("speaker_id"))

    def _handle_gesture_configure(self, params: dict[str, Any]) -> dict[str, Any]:
        cfg = self.gesture_detector.config
        if "triple_clap_enabled" in params:
            cfg.triple_clap_enabled = bool(params["triple_clap_enabled"])
        if "triple_clap_command" in params:
            cfg.triple_clap_command = str(params["triple_clap_command"])
        if "snap_pair_enabled" in params:
            cfg.snap_pair_enabled = bool(params["snap_pair_enabled"])
        if "snap_pair_command" in params:
            cfg.snap_pair_command = str(params["snap_pair_command"])
        return {
            "triple_clap_enabled": cfg.triple_clap_enabled,
            "triple_clap_command": cfg.triple_clap_command,
            "snap_pair_enabled": cfg.snap_pair_enabled,
            "snap_pair_command": cfg.snap_pair_command,
        }

    def _handle_inject_triple_clap(self, params: dict[str, Any]) -> dict[str, Any]:
        interval_ms = float(params.get("interval_ms", 250.0))
        amplitude = float(params.get("amplitude", 0.85))
        seed = int(params.get("seed", 400))
        if params.get("bypass_cooldown", True):
            self._next_sim_time(2.0)

        c1 = make_synthetic_clap(amplitude=amplitude, seed=seed)
        c2 = make_synthetic_clap(amplitude=amplitude * 0.96, seed=seed + 1)
        c3 = make_synthetic_clap(amplitude=amplitude * 0.94, seed=seed + 2)
        gap = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - len(c1))
        signal = np.concatenate(
            [
                np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
                c1,
                np.zeros(gap, dtype=np.float32),
                c2,
                np.zeros(gap, dtype=np.float32),
                c3,
                np.zeros(int(0.16 * SAMPLE_RATE), dtype=np.float32),
            ]
        )
        events = self._feed_signal(signal)
        return {"injected": True, "events": events}

    def _handle_inject_snap_pair(self, params: dict[str, Any]) -> dict[str, Any]:
        interval_ms = float(params.get("interval_ms", 260.0))
        amplitude = float(params.get("amplitude", 0.85))
        seed = int(params.get("seed", 500))
        if params.get("bypass_cooldown", True):
            self._next_sim_time(2.0)

        s1 = make_synthetic_snap(amplitude=amplitude, seed=seed)
        s2 = make_synthetic_snap(amplitude=amplitude * 0.95, seed=seed + 1)
        gap = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - len(s1))
        signal = np.concatenate(
            [
                np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
                s1,
                np.zeros(gap, dtype=np.float32),
                s2,
                np.zeros(int(0.16 * SAMPLE_RATE), dtype=np.float32),
            ]
        )
        events = self._feed_signal(signal)
        return {"injected": True, "events": events}

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.rpc.request_stop()
        return {"bye": True}

    def run(self) -> None:
        self.audio.start()
        try:
            self.rpc.serve_forever()
        finally:
            self.audio.stop()
            log_stderr("Worker shut down cleanly")


def main() -> None:
    worker = AudioWakeWorker()
    worker.run()


if __name__ == "__main__":
    main()
