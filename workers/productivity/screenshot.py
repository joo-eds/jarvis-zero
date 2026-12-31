"""Two-mode screenshot capture (fullscreen / region) with Vault indexing and headless fallback."""

from __future__ import annotations

import base64
import io
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso


def _copy_image_to_win32_clipboard(pil_image: Any) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import win32clipboard  # type: ignore[import-untyped]
        import win32con  # type: ignore[import-untyped]

        buf = io.BytesIO()
        pil_image.convert("RGB").save(buf, format="BMP")
        bmp_data = buf.getvalue()[14:]  # Strip 14-byte BMP file header for CF_DIB
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32con.CF_DIB, bmp_data)
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        return False


def _make_headless_image(width: int, height: int, label: str) -> Any:
    from PIL import Image, ImageDraw

    w = max(64, int(width))
    h = max(64, int(height))
    img = Image.new("RGB", (w, h), color=(7, 13, 24))
    draw = ImageDraw.Draw(img)
    draw.rectangle([2, 2, w - 3, h - 3], outline=(0, 229, 255), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(18, 48, 72), width=1)
    draw.line([(w // 2, 0), (w // 2, h)], fill=(18, 48, 72), width=1)
    draw.text((16, 16), f"JARVIS SHOT // {label}", fill=(0, 229, 255))
    return img


def _make_thumbnail_b64(pil_image: Any, max_width: int = 320) -> str:
    thumb = pil_image.copy()
    thumb.thumbnail((max_width, max_width))
    buf = io.BytesIO()
    thumb.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class ScreenshotManager:
    def __init__(self, db_path: Path, vault_dir: Path, headless: bool | None = None) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.shots_dir = self.vault_dir / "screenshots"
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        if headless is None:
            self.headless = os.environ.get("JARVIS_PRODUCTIVITY_HEADLESS", "") == "1"
        else:
            self.headless = headless
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def _unique_shot_path(self) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        candidate = self.shots_dir / f"shot_{stamp}.png"
        counter = 2
        while candidate.exists():
            candidate = self.shots_dir / f"shot_{stamp}_{counter}.png"
            counter += 1
        return candidate

    def capture(
        self,
        mode: str = "fullscreen",
        region: dict[str, int] | None = None,
        copy_clipboard: bool = True,
        headless: bool | None = None,
    ) -> dict[str, Any]:
        """Capture fullscreen or region screenshot, save PNG to Vault/screenshots, and index."""
        from PIL import Image

        norm_mode = (mode or "fullscreen").strip().lower()
        if norm_mode == "full":
            norm_mode = "fullscreen"
        if norm_mode not in ("fullscreen", "region"):
            raise ValueError(f"Unsupported screenshot mode: {mode}")

        if norm_mode == "region":
            if not isinstance(region, dict):
                raise ValueError("region dict {x, y, w, h} is required for region mode")
            rx = int(region.get("x", 0))
            ry = int(region.get("y", 0))
            rw = int(region.get("w", 0))
            rh = int(region.get("h", 0))
            if rw <= 0 or rh <= 0:
                raise ValueError("region w and h must be > 0")
        else:
            rx = ry = rw = rh = 0

        use_headless = self.headless if headless is None else headless
        headless_fallback = False
        img: Any = None

        if not use_headless:
            try:
                import mss

                with mss.mss() as sct:
                    if norm_mode == "region":
                        monitor = {"left": rx, "top": ry, "width": rw, "height": rh}
                    else:
                        monitor = sct.monitors[0]
                    raw = sct.grab(monitor)
                    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            except Exception:
                img = None

        if img is None:
            headless_fallback = True
            if norm_mode == "region":
                img = _make_headless_image(rw, rh, f"region {rw}x{rh}")
            else:
                img = _make_headless_image(1280, 720, "fullscreen 1280x720")

        shot_path = self._unique_shot_path()
        img.save(shot_path, format="PNG")
        size_bytes = shot_path.stat().st_size
        width, height = img.size
        thumb_b64 = _make_thumbnail_b64(img)

        copied = False
        if copy_clipboard and not headless_fallback:
            copied = _copy_image_to_win32_clipboard(img)

        now_iso = utc_now_iso()
        title = shot_path.stem
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                VALUES (?, ?, 'screenshot', ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (title, str(shot_path), size_bytes, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT id FROM file_index WHERE file_path = ?", (str(shot_path),)).fetchone()
            file_id = int(row["id"]) if row is not None else int(cur.lastrowid or 0)
        finally:
            conn.close()

        return {
            "id": file_id,
            "title": title,
            "file_path": str(shot_path),
            "category": "screenshot",
            "mode": norm_mode,
            "width": int(width),
            "height": int(height),
            "size_bytes": int(size_bytes),
            "thumbnail_b64": thumb_b64,
            "copied_to_clipboard": copied,
            "headless_fallback": headless_fallback,
            "created_at": now_iso,
            "undo_state": {
                "worker": "productivity",
                "method": "vault.delete",
                "params": {"identifier": str(shot_path)},
            },
        }
