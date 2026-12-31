"""Cross-platform microphone capture with Windows hot-plug safety & WASAPI loopback monitor."""

from __future__ import annotations

import os
import threading
import time
from typing import Callable

import numpy as np

from workers.audio_wake.dsp import FRAME_SAMPLES, SAMPLE_RATE, rms_energy
from workers.common.rpc import log_stderr


class AudioInputManager:
    """Manages default microphone input with hot-plug recovery and optional WASAPI loopback."""

    def __init__(
        self,
        on_frame: Callable[[np.ndarray, float, float], None],
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = FRAME_SAMPLES,
    ) -> None:
        self._on_frame = on_frame
        self._sample_rate = sample_rate
        self._frame_samples = frame_samples
        self._stop_event = threading.Event()
        self._loopback_rms = 0.0
        self._device_name = "headless-virtual"
        self._device_index: int | None = None
        self._switch_requested = False
        self._mic_available = False
        self._loopback_available = False
        self._thread: threading.Thread | None = None
        self._loopback_thread: threading.Thread | None = None

    @staticmethod
    def list_devices() -> list[dict[str, object]]:
        try:
            import sounddevice as sd  # type: ignore[import-not-found]

            default_idx = sd.default.device[0]
            out: list[dict[str, object]] = []
            for idx, info in enumerate(sd.query_devices()):
                if int(info.get("max_input_channels", 0)) > 0:
                    out.append(
                        {
                            "index": int(idx),
                            "name": str(info.get("name", f"Microphone {idx}")),
                            "channels": int(info.get("max_input_channels", 1)),
                            "is_default": idx == default_idx,
                        }
                    )
            return out
        except Exception:  # noqa: BLE001
            return []

    def select_device(self, device_index: int | None) -> dict[str, object]:
        self._device_index = device_index
        self._switch_requested = True
        return {"device_index": self._device_index, "device_name": self._device_name}

    @property
    def status(self) -> dict[str, object]:
        return {
            "mic_available": self._mic_available,
            "device_name": self._device_name,
            "loopback_available": self._loopback_available,
            "loopback_rms": round(self._loopback_rms, 5),
        }

    def start(self) -> None:
        if os.environ.get("JARVIS_AUDIO_HEADLESS") == "1":
            log_stderr("Running in headless audio mode (JARVIS_AUDIO_HEADLESS=1)")
            return

        self._thread = threading.Thread(target=self._run_mic_loop, name="jarvis-mic", daemon=True)
        self._thread.start()
        self._loopback_thread = threading.Thread(
            target=self._run_loopback_loop, name="jarvis-loopback", daemon=True
        )
        self._loopback_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        deadline = time.monotonic() + 0.09
        for th in (self._thread, self._loopback_thread):
            if th and th.is_alive():
                rem = max(0.01, deadline - time.monotonic())
                th.join(timeout=rem)

    def _run_mic_loop(self) -> None:
        try:
            import sounddevice as sd  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            log_stderr("sounddevice not installed; running without live mic capture")
            return

        while not self._stop_event.is_set():
            try:
                target_idx = self._device_index if self._device_index is not None else sd.default.device[0]
                if target_idx is None or target_idx < 0:
                    raise RuntimeError("No default input microphone found")
                self._switch_requested = False
                dev_info = sd.query_devices(target_idx)
                self._device_name = str(dev_info.get("name", f"Device {target_idx}"))
                self._mic_available = True
                log_stderr(f"Opened microphone: {self._device_name}")

                def callback(indata, frames, time_info, status):  # noqa: ARG001
                    if status:
                        log_stderr(f"Audio status: {status}")
                    mono = np.asarray(indata[:, 0], dtype=np.float32)
                    self._on_frame(mono, time.monotonic(), self._loopback_rms)

                with sd.InputStream(
                    device=target_idx,
                    samplerate=self._sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self._frame_samples,
                    callback=callback,
                ):
                    last_check = time.monotonic()
                    while not self._stop_event.wait(0.25):
                        if self._switch_requested:
                            log_stderr("Switching microphone device")
                            break
                        # Periodic hot-plug check: re-open stream if Windows default mic changes.
                        if self._device_index is None and time.monotonic() - last_check >= 2.0:
                            last_check = time.monotonic()
                            current_idx = sd.default.device[0]
                            if current_idx != target_idx:
                                log_stderr("Default microphone changed; rebinding stream")
                                break
            except Exception as exc:  # noqa: BLE001
                self._mic_available = False
                log_stderr(f"Microphone stream error (retrying in 2s): {exc}")
                self._stop_event.wait(2.0)

    def _run_loopback_loop(self) -> None:
        # Optional Windows WASAPI loopback speaker monitor for Q13 false-trigger suppression.
        try:
            import pyaudiowpatch as pyaudio  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001
            self._loopback_available = False
            return

        p = pyaudio.PyAudio()
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_speakers = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
            loopback = None
            for dev in p.get_loopback_device_info_generator():
                if default_speakers["name"] in dev["name"]:
                    loopback = dev
                    break
            if loopback is None:
                return

            self._loopback_available = True
            stream = p.open(
                format=pyaudio.paFloat32,
                channels=int(loopback["maxInputChannels"]),
                rate=int(loopback["defaultSampleRate"]),
                frames_per_buffer=512,
                input=True,
                input_device_index=int(loopback["index"]),
            )
            try:
                while not self._stop_event.is_set():
                    data = stream.read(512, exception_on_overflow=False)
                    samples = np.frombuffer(data, dtype=np.float32)
                    self._loopback_rms = rms_energy(samples)
            finally:
                stream.stop_stream()
                stream.close()
        except Exception as exc:  # noqa: BLE001
            self._loopback_available = False
            log_stderr(f"WASAPI loopback unavailable: {exc}")
        finally:
            p.terminate()
