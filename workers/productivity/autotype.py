"""Safe Win32 SendInput Auto-Type with prev_hwnd guard, >100 char confirm gate, and Esc kill-switch."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from typing import Any, Callable

MAX_UNCONFIRMED_CHARS = 100
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004


def _build_win32_sendinput():
    """Construct 64-bit safe ctypes structures and prototypes for Win32 SendInput."""
    ULONG_PTR = ctypes.POINTER(ctypes.c_ulong) if ctypes.sizeof(ctypes.c_void_p) == 4 else ctypes.c_uint64

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", ctypes.c_ulong),
            ("wParamL", ctypes.c_ushort),
            ("wParamH", ctypes.c_ushort),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("_u",)
        _fields_ = [
            ("type", ctypes.c_ulong),
            ("_u", _INPUT_UNION),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindow.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = ctypes.c_int
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = ctypes.c_uint

    return user32, INPUT, KEYBDINPUT


class AutoTyper:
    def __init__(
        self,
        headless: bool | None = None,
        settle_ms: float = 80.0,
    ) -> None:
        if headless is None:
            self.headless = os.environ.get("JARVIS_PRODUCTIVITY_HEADLESS", "") == "1" or sys.platform != "win32"
        else:
            self.headless = headless
        self.settle_ms = float(settle_ms)

    def type_text(
        self,
        text: str,
        prev_hwnd: int,
        self_hwnd: int = 0,
        confirmed: bool = False,
        chars_per_sec: float = 45.0,
        headless: bool | None = None,
        abort_flag: threading.Event | Callable[[], bool] | None = None,
        on_char: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        payload = str(text or "")
        if not payload:
            return {"typed": False, "chars_typed": 0, "reason": "Empty text"}

        hwnd = int(prev_hwnd or 0)
        own = int(self_hwnd or 0)
        if hwnd == 0:
            return {
                "typed": False,
                "chars_typed": 0,
                "error": "Invalid prev_hwnd (0): cannot determine target window",
            }
        if own != 0 and hwnd == own:
            return {
                "typed": False,
                "chars_typed": 0,
                "error": "Refusing to auto-type into JARVIS self_hwnd",
            }

        # Server-side mandatory confirmation guard when len(text) > 100
        if len(payload) > MAX_UNCONFIRMED_CHARS and not bool(confirmed):
            return {
                "typed": False,
                "needs_confirm": True,
                "char_count": len(payload),
                "chars_typed": 0,
                "reason": f"Auto-type over {MAX_UNCONFIRMED_CHARS} chars requires confirmation",
            }

        use_headless = self.headless if headless is None else headless
        cps = max(10.0, min(120.0, float(chars_per_sec)))
        delay_s = 1.0 / cps
        normalized = payload.replace("\r\n", "\n").replace("\r", "\n")

        def _is_aborted(win32_user32: Any = None) -> bool:
            if abort_flag is not None:
                if isinstance(abort_flag, threading.Event):
                    if abort_flag.is_set():
                        return True
                elif callable(abort_flag) and abort_flag():
                    return True
            if win32_user32 is not None:
                # 0x8000 = currently down, 0x0001 = pressed since last poll
                state = win32_user32.GetAsyncKeyState(VK_ESCAPE)
                if state & 0x8001:
                    return True
            return False

        if use_headless:
            typed_events: list[str] = []
            chars_typed = 0
            for ch in normalized:
                if _is_aborted(None):
                    return {
                        "typed": False,
                        "aborted": True,
                        "chars_typed": chars_typed,
                        "typed_preview": "".join(typed_events),
                        "events": typed_events,
                        "prev_hwnd": hwnd,
                    }
                if ch == "\n":
                    typed_events.append("<RETURN>")
                    if on_char:
                        on_char("\n")
                else:
                    typed_events.append(ch)
                    if on_char:
                        on_char(ch)
                chars_typed += 1
            return {
                "typed": True,
                "aborted": False,
                "headless": True,
                "chars_typed": chars_typed,
                "typed_preview": "".join(typed_events),
                "events": typed_events,
                "prev_hwnd": hwnd,
            }

        # Live Win32 SendInput path
        user32, INPUT, KEYBDINPUT = _build_win32_sendinput()
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return {
                "typed": False,
                "chars_typed": 0,
                "error": f"Target window handle {hwnd} is no longer valid",
            }

        user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        if self.settle_ms > 0:
            time.sleep(self.settle_ms / 1000.0)

        # Clear any stale Esc transition bit before starting
        user32.GetAsyncKeyState(VK_ESCAPE)

        chars_typed = 0
        for ch in normalized:
            if _is_aborted(user32):
                return {
                    "typed": False,
                    "aborted": True,
                    "chars_typed": chars_typed,
                    "prev_hwnd": hwnd,
                }

            if ch == "\n":
                inp_down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=0, time=0, dwExtraInfo=0))
                inp_up = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0))
                arr = (INPUT * 2)(inp_down, inp_up)
                user32.SendInput(2, arr, ctypes.sizeof(INPUT))
            else:
                utf16_bytes = ch.encode("utf-16-le")
                inputs: list[Any] = []
                for idx in range(0, len(utf16_bytes), 2):
                    code_unit = int.from_bytes(utf16_bytes[idx : idx + 2], "little")
                    inputs.append(
                        INPUT(
                            type=INPUT_KEYBOARD,
                            ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0),
                        )
                    )
                    inputs.append(
                        INPUT(
                            type=INPUT_KEYBOARD,
                            ki=KEYBDINPUT(
                                wVk=0,
                                wScan=code_unit,
                                dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                                time=0,
                                dwExtraInfo=0,
                            ),
                        )
                    )
                arr = (INPUT * len(inputs))(*inputs)
                user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

            if on_char:
                on_char(ch)
            chars_typed += 1
            time.sleep(delay_s)

        return {
            "typed": True,
            "aborted": False,
            "headless": False,
            "chars_typed": chars_typed,
            "prev_hwnd": hwnd,
        }
