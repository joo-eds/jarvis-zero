"""Offline Piper TTS + Windows SAPI5 fallback + sci-fi SFX cues & clap-interrupt support."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from workers.common.rpc import log_stderr

VALID_SFX_CUES = ("wake", "lock", "done", "error")


class OfflineTtsEngine:
    """Offline TTS engine: Piper -> Windows SAPI5 -> headless silent buffer."""

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = models_dir
        self.muted = False
        self.speaking = False
        self._lock = threading.Lock()
        self._stop_flag = threading.Event()
        self._active_proc: subprocess.Popen[bytes] | None = None
        self._sapi_voice: Any = None
        self._speak_thread: threading.Thread | None = None
        self._piper_bin, self._piper_model = self._discover_piper()
        self.backend_name = self._select_backend()
        self.history: list[dict[str, Any]] = []

    def _is_headless(self) -> bool:
        return (
            os.environ.get("JARVIS_TTS_HEADLESS") == "1"
            or os.environ.get("JARVIS_AUDIO_HEADLESS") == "1"
        )

    def _discover_piper(self) -> tuple[Path | None, Path | None]:
        if self.models_dir is None:
            return None, None
        piper_dir = self.models_dir / "piper"
        if not piper_dir.exists():
            return None, None
        onnx_files = sorted(piper_dir.glob("*.onnx"))
        if not onnx_files:
            return None, None
        bin_candidates = [piper_dir / "piper.exe", piper_dir / "piper"]
        found_bin: Path | None = next((p for p in bin_candidates if p.exists()), None)
        if found_bin is None:
            which_bin = shutil.which("piper")
            if which_bin:
                found_bin = Path(which_bin)
        if found_bin is None:
            return None, None
        return found_bin, onnx_files[0]

    def _select_backend(self) -> str:
        if self._is_headless():
            return "headless_buffer"
        if self._piper_bin is not None and self._piper_model is not None:
            return "piper"
        if sys.platform == "win32":
            return "sapi5"
        return "headless_buffer"

    def _get_sapi_voice(self) -> Any:
        if self._sapi_voice is not None:
            return self._sapi_voice
        try:
            import comtypes.client  # type: ignore[import-not-found]

            self._sapi_voice = comtypes.client.CreateObject("SAPI.SpVoice")
            return self._sapi_voice
        except Exception:  # noqa: BLE001
            try:
                import win32com.client  # type: ignore[import-not-found]

                self._sapi_voice = win32com.client.Dispatch("SAPI.SpVoice")
                return self._sapi_voice
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"SAPI5 unavailable ({exc}); switching to headless TTS buffer", worker="stt_parser")
                self.backend_name = "headless_buffer"
                return None

    def set_muted(self, muted: bool) -> bool:
        self.muted = bool(muted)
        if self.muted:
            self.interrupt()
        return self.muted

    def play_sfx(self, cue_id: str | None) -> str | None:
        if not cue_id or self.muted:
            return None
        cue = cue_id.strip().lower()
        if cue not in VALID_SFX_CUES:
            cue = "done"
        if self.backend_name != "headless_buffer" and sys.platform == "win32":
            try:
                import winsound

                freq_map = {"wake": (880, 65), "lock": (1046, 55), "done": (784, 70), "error": (330, 120)}
                freq, dur = freq_map[cue]
                winsound.Beep(freq, dur)
            except Exception:  # noqa: BLE001
                pass
        return cue

    def speak(
        self,
        text: str,
        sfx: str | None = None,
        on_started: Callable[[dict[str, Any]], None] | None = None,
        on_stopped: Callable[[dict[str, Any]], None] | None = None,
        blocking: bool = False,
    ) -> dict[str, Any]:
        cleaned = text.strip()
        cue_played = self.play_sfx(sfx)

        if self.muted or not cleaned:
            entry = {
                "spoken": False,
                "muted": self.muted,
                "text": cleaned,
                "sfx": cue_played,
                "backend": self.backend_name,
                "interrupted": False,
                "timestamp": time.time(),
            }
            self.history.append(entry)
            if len(self.history) > 100:
                self.history = self.history[-100:]
            return entry

        self.interrupt()
        self._stop_flag.clear()
        self.speaking = True
        if on_started is not None:
            on_started({"text": cleaned, "sfx": cue_played, "backend": self.backend_name})

        def _worker() -> None:
            interrupted = False
            try:
                if self.backend_name == "piper" and self._piper_bin and self._piper_model:
                    proc = subprocess.Popen(
                        [str(self._piper_bin), "--model", str(self._piper_model), "--output-raw"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    with self._lock:
                        self._active_proc = proc
                    try:
                        proc.communicate(input=(cleaned + "\n").encode("utf-8"), timeout=15)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.communicate()
                elif self.backend_name == "sapi5":
                    voice = self._get_sapi_voice()
                    if voice is not None:
                        # 1 = SVSFlagsAsync, 2 = SVSFPurgeBeforeSpeak
                        voice.Speak(cleaned, 1)
                        # Wait briefly or until interrupted
                        while not self._stop_flag.is_set():
                            status = getattr(voice, "Status", None)
                            running_state = getattr(status, "RunningState", 1) if status is not None else 1
                            if running_state == 1:  # SRSEDone
                                break
                            time.sleep(0.03)
                else:
                    # Headless silent buffer: yield momentarily only if not already complete
                    pass
                interrupted = self._stop_flag.is_set()
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"TTS playback error: {exc}", worker="stt_parser")
                interrupted = self._stop_flag.is_set()
            finally:
                with self._lock:
                    self._active_proc = None
                    self.speaking = False
                entry = {
                    "spoken": not interrupted,
                    "muted": self.muted,
                    "text": cleaned,
                    "sfx": cue_played,
                    "backend": self.backend_name,
                    "interrupted": interrupted,
                    "timestamp": time.time(),
                }
                self.history.append(entry)
                if len(self.history) > 100:
                    self.history = self.history[-100:]
                if on_stopped is not None:
                    on_stopped({"text": cleaned, "interrupted": interrupted, "backend": self.backend_name})

        if blocking or self.backend_name == "headless_buffer":
            _worker()
            return self.history[-1]

        t = threading.Thread(target=_worker, name="jarvis-tts", daemon=True)
        self._speak_thread = t
        t.start()
        return {
            "spoken": True,
            "muted": self.muted,
            "text": cleaned,
            "sfx": cue_played,
            "backend": self.backend_name,
            "async": True,
        }

    def interrupt(self) -> dict[str, Any]:
        """Immediately stop any active TTS speech (e.g., on double-clap re-trigger)."""
        was_speaking = self.speaking
        self._stop_flag.set()
        with self._lock:
            proc = self._active_proc
            self._active_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        if self._sapi_voice is not None:
            try:
                # SVSFlagsAsync (1) | SVSFPurgeBeforeSpeak (2) = 3
                self._sapi_voice.Speak("", 3)
            except Exception:  # noqa: BLE001
                pass
        self.speaking = False
        return {"interrupted": True, "was_speaking": was_speaking}
