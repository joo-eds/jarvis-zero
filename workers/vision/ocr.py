"""Windows.Media.Ocr WinRT bridge (0 MB extra, ID/EN) with injectable test backend."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

OcrBackendFn = Callable[[Path, str], dict[str, Any]]

_WINRT_OCR_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$imgPath = $env:JARVIS_OCR_IMAGE_PATH
$langTag = $env:JARVIS_OCR_LANG

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
} finally {
    $stream.Dispose()
}

$engine = $null
if ($langTag -and $langTag -ne 'auto') {
    try {
        $lang = [Windows.Globalization.Language]::new($langTag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        }
    } catch {
        $engine = $null
    }
}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) {
    throw "No Windows.Media.Ocr language pack available"
}

$ocrResult = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($ln in $ocrResult.Lines) {
    $lines += $ln.Text
}
$out = [ordered]@{
    text = [string]$ocrResult.Text
    lines = $lines
    language = [string]$engine.RecognizerLanguage.LanguageTag
}
$out | ConvertTo-Json -Compress -Depth 4
"""


def _normalize_lang_tag(language: str | None) -> str:
    raw = (language or "auto").strip()
    low = raw.lower()
    if low in ("", "auto"):
        return "auto"
    if low in ("id", "ind", "indonesian"):
        return "id-ID"
    if low in ("en", "eng", "english"):
        return "en-US"
    return raw


def _run_windows_media_ocr(image_path: Path, language: str = "auto") -> dict[str, Any]:
    if sys.platform != "win32":
        raise RuntimeError("Windows.Media.Ocr is only available on Windows")

    env = os.environ.copy()
    env["JARVIS_OCR_IMAGE_PATH"] = str(image_path.resolve())
    env["JARVIS_OCR_LANG"] = _normalize_lang_tag(language)

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _WINRT_OCR_PS],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=12.0,
        shell=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Windows.Media.Ocr failed: {err}")

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        return {"text": "", "lines": [], "language": env["JARVIS_OCR_LANG"], "confidence": None}
    parsed = json.loads(raw_out.splitlines()[-1])
    lines = [str(x) for x in (parsed.get("lines") or [])]
    text = str(parsed.get("text") or "\n".join(lines))
    return {
        "text": text,
        "lines": lines,
        "language": str(parsed.get("language") or env["JARVIS_OCR_LANG"]),
        "confidence": None,
    }


def _capture_screen_to_temp(mode: str, region: dict[str, int] | None, headless: bool) -> Path:
    from PIL import Image, ImageDraw

    img: Any = None
    if not headless:
        try:
            import mss

            with mss.mss() as sct:
                if mode == "region":
                    if not isinstance(region, dict):
                        raise ValueError("region {x,y,w,h} is required for region OCR")
                    mon = {
                        "left": int(region.get("x", 0)),
                        "top": int(region.get("y", 0)),
                        "width": int(region.get("w", 0)),
                        "height": int(region.get("h", 0)),
                    }
                    if mon["width"] <= 0 or mon["height"] <= 0:
                        raise ValueError("region w and h must be > 0")
                else:
                    mon = sct.monitors[0]
                raw = sct.grab(mon)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except ValueError:
            raise
        except Exception:
            img = None

    if img is None:
        w = int(region.get("w", 640)) if (mode == "region" and isinstance(region, dict)) else 640
        h = int(region.get("h", 200)) if (mode == "region" and isinstance(region, dict)) else 200
        img = Image.new("RGB", (max(64, w), max(64, h)), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((20, 20), "JARVIS ZERO OCR HEADLESS SAMPLE", fill=(0, 0, 0))

    fd, tmp_name = tempfile.mkstemp(prefix="jarvis_ocr_", suffix=".png")
    os.close(fd)
    tmp_path = Path(tmp_name)
    img.save(tmp_path, format="PNG")
    return tmp_path


class OcrEngine:
    def __init__(
        self,
        backend_fn: OcrBackendFn | None = None,
        headless: bool | None = None,
    ) -> None:
        self._backend_fn = backend_fn
        if headless is None:
            self.headless = os.environ.get("JARVIS_VISION_HEADLESS", "") == "1"
        else:
            self.headless = headless

    def read_screen(
        self,
        mode: str = "full",
        region: dict[str, int] | None = None,
        path: str | Path | None = None,
        language: str = "auto",
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        norm_mode = (mode or "full").strip().lower()
        if norm_mode == "fullscreen":
            norm_mode = "full"
        if norm_mode not in ("full", "region", "file"):
            raise ValueError(f"Unsupported OCR mode: {mode}")

        cleanup_path: Path | None = None
        try:
            if norm_mode == "file":
                if not path:
                    raise ValueError("path is required when mode='file'")
                target_path = Path(path).expanduser()
                if not target_path.exists() or not target_path.is_file():
                    raise FileNotFoundError(f"OCR image not found: {target_path}")
            else:
                cleanup_path = _capture_screen_to_temp(norm_mode, region, headless=self.headless)
                target_path = cleanup_path

            backend = self._backend_fn or _run_windows_media_ocr
            raw_res = backend(target_path, language)

            lines = [str(ln) for ln in (raw_res.get("lines") or [])]
            text = str(raw_res.get("text") if raw_res.get("text") is not None else "\n".join(lines))
            if not lines and text:
                lines = [ln for ln in text.splitlines() if ln.strip()]

            duration_ms = max(0, int((time.monotonic() - t0) * 1000.0))
            return {
                "mode": norm_mode,
                "text": text,
                "lines": lines,
                "language": str(raw_res.get("language") or _normalize_lang_tag(language)),
                "confidence": raw_res.get("confidence"),
                "duration_ms": duration_ms,
            }
        finally:
            if cleanup_path is not None and cleanup_path.exists():
                try:
                    cleanup_path.unlink()
                except OSError:
                    pass
