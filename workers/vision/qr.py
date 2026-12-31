"""QR/Barcode scanner (zxingcpp or cv2 multi-QR) + generator with suspicious URL detector."""

from __future__ import annotations

import ipaddress
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

SHORTENER_DOMAINS = frozenset(
    {
        "bit.ly",
        "tinyurl.com",
        "t.co",
        "is.gd",
        "goo.gl",
        "rb.gy",
        "ow.ly",
        "cutt.ly",
        "s.id",
        "tiny.cc",
        "shorturl.at",
    }
)

_URL_SCHEME_RE = re.compile(r"^https?://", re.IGNORECASE)


def analyze_qr_payload(text: str) -> dict[str, Any]:
    """Inspect decoded QR text for URLs, shorteners, IP-literals, punycode, and non-TLS."""
    raw = (text or "").strip()
    is_url = bool(_URL_SCHEME_RE.match(raw))
    reasons: list[str] = []

    if is_url:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if parsed.scheme.lower() == "http":
            reasons.append("Non-TLS http:// link")
        if host in SHORTENER_DOMAINS or any(host.endswith("." + d) for d in SHORTENER_DOMAINS):
            reasons.append(f"URL shortener ({host})")
        if "xn--" in host:
            reasons.append(f"Punycode/IDN domain ({host})")
        if host:
            try:
                ipaddress.ip_address(host)
                reasons.append(f"IP-literal host ({host})")
            except ValueError:
                pass
    else:
        # Also detect bare shortener links without scheme e.g. bit.ly/abc
        first_tok = raw.split()[0].lower() if raw else ""
        bare_host = first_tok.split("/")[0]
        if bare_host in SHORTENER_DOMAINS:
            is_url = True
            reasons.append(f"URL shortener ({bare_host})")

    suspicious = len(reasons) > 0
    warning = "; ".join(reasons) if suspicious else None
    return {
        "is_url": is_url,
        "suspicious": suspicious,
        "warning": warning,
        "security_warning": warning,
        "reasons": reasons,
    }


def _decode_with_zxingcpp(image_path_or_rgb: Any) -> list[tuple[str, str]] | None:
    try:
        import zxingcpp  # type: ignore[import-not-found]
    except ImportError:
        return None
    results = zxingcpp.read_barcodes(image_path_or_rgb)
    out: list[tuple[str, str]] = []
    for r in results:
        if r.text:
            out.append((str(r.text), str(getattr(r, "format", "QR_CODE"))))
    return out


def _decode_with_cv2(img_bgr: Any) -> list[tuple[str, str]]:
    import cv2

    detector = cv2.QRCodeDetector()
    found: list[tuple[str, str]] = []

    def _try_image(mat: Any) -> list[tuple[str, str]]:
        items: list[tuple[str, str]] = []
        try:
            ok, decoded_info, _points, _ = detector.detectAndDecodeMulti(mat)
            if ok and decoded_info:
                for val in decoded_info:
                    if val:
                        items.append((str(val), "QR_CODE"))
        except Exception:
            pass
        if not items:
            try:
                val, _pts, _ = detector.detectAndDecode(mat)
                if val:
                    items.append((str(val), "QR_CODE"))
            except Exception:
                pass
        return items

    found = _try_image(img_bgr)
    if not found:
        # Retry with generous white quiet-zone padding in case QR touches image edges
        padded = cv2.copyMakeBorder(img_bgr, 32, 32, 32, 32, cv2.BORDER_CONSTANT, value=[255, 255, 255])
        found = _try_image(padded)
    return found


def _load_bgr_for_scan(
    mode: str,
    path: str | Path | None,
    region: dict[str, int] | None,
    headless: bool,
) -> Any:
    import cv2
    import numpy as np
    from PIL import Image

    norm_mode = (mode or "file").strip().lower()
    if norm_mode == "fullscreen":
        norm_mode = "screen"

    if norm_mode == "file":
        if not path:
            raise ValueError("path is required when mode='file'")
        target = Path(path).expanduser()
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"QR image not found: {target}")
        with Image.open(target) as pil_img:
            rgb = np.array(pil_img.convert("RGB"))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    if norm_mode == "clipboard":
        if path:
            target = Path(path).expanduser()
            with Image.open(target) as pil_img:
                rgb = np.array(pil_img.convert("RGB"))
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        from PIL import ImageGrab

        grabbed = ImageGrab.grabclipboard()
        if isinstance(grabbed, Image.Image):
            rgb = np.array(grabbed.convert("RGB"))
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        if isinstance(grabbed, list) and grabbed:
            with Image.open(grabbed[0]) as pil_img:
                rgb = np.array(pil_img.convert("RGB"))
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        raise RuntimeError("No image found in clipboard")

    if norm_mode in ("screen", "region"):
        if not headless:
            try:
                import mss

                with mss.mss() as sct:
                    if norm_mode == "region":
                        if not isinstance(region, dict):
                            raise ValueError("region {x,y,w,h} is required for region QR scan")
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
                    pil_img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                    rgb = np.array(pil_img)
                    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            except ValueError:
                raise
            except Exception:
                pass
        # Deterministic blank fallback image when headless screen capture has no display
        return np.full((256, 256, 3), 255, dtype=np.uint8)

    raise ValueError(f"Unsupported QR scan mode: {mode}")


class QrEngine:
    def __init__(
        self,
        db_path: Path,
        vault_dir: Path,
        headless: bool | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.exports_dir = self.vault_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        if headless is None:
            self.headless = os.environ.get("JARVIS_VISION_HEADLESS", "") == "1"
        else:
            self.headless = headless
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def scan(
        self,
        mode: str = "file",
        path: str | Path | None = None,
        region: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        import cv2

        img_bgr = _load_bgr_for_scan(mode, path=path, region=region, headless=self.headless)
        img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)

        decoded = _decode_with_zxingcpp(img_rgb)
        if decoded is None:
            decoded = _decode_with_cv2(img_bgr)

        codes: list[dict[str, Any]] = []
        for idx, (text, fmt) in enumerate(decoded, start=1):
            sec = analyze_qr_payload(text)
            codes.append(
                {
                    "index": idx,
                    "text": text,
                    "format": fmt,
                    **sec,
                }
            )
        return {"codes": codes, "count": len(codes)}

    def generate(self, text: str, filename: str | None = None) -> dict[str, Any]:
        import qrcode

        payload = str(text or "")
        if not payload:
            raise ValueError("QR text cannot be empty")

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=4,
        )
        qr.add_data(payload)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white").convert("RGB")

        if filename:
            clean_name = Path(filename).name
            if not clean_name.lower().endswith(".png"):
                clean_name += ".png"
            out_path = self.exports_dir / clean_name
        else:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            out_path = self.exports_dir / f"qr_{stamp}.png"

        counter = 2
        stem = out_path.stem
        while out_path.exists():
            out_path = self.exports_dir / f"{stem}_{counter}.png"
            counter += 1

        img.save(out_path, format="PNG")
        size_bytes = out_path.stat().st_size
        now_iso = utc_now_iso()
        title = out_path.stem

        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                VALUES (?, ?, 'export', ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (title, str(out_path), size_bytes, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT id FROM file_index WHERE file_path = ?", (str(out_path),)).fetchone()
            file_id = int(row["id"]) if row is not None else int(cur.lastrowid or 0)
        finally:
            conn.close()

        return {
            "id": file_id,
            "title": title,
            "file_path": str(out_path),
            "category": "export",
            "text": payload,
            "size_bytes": int(size_bytes),
            "created_at": now_iso,
        }
