"""Zero-API-key YouTube search and stream descriptor (yt_dlp with httpx initialData fallback)."""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

import httpx

from workers.web_oauth.web_tools import (
    DEFAULT_TIMEOUT_S,
    MAX_BODY_BYTES,
    MAX_REDIRECTS,
    _read_bounded_response,
)

_YT_INITIAL_DATA_RE = re.compile(
    r"(?:var\s+ytInitialData|window\[\"ytInitialData\"\])\s*=\s*(\{.*?\});\s*</script>",
    re.DOTALL,
)


def parse_duration_seconds(text: str) -> int:
    raw = (text or "").strip()
    if not raw:
        return 0
    parts = [p for p in raw.split(":") if p.isdigit()]
    if not parts:
        return 0
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def format_duration_text(seconds: int | float | None) -> str:
    if seconds is None:
        return "0:00"
    secs = max(0, int(round(float(seconds))))
    hours, rem = divmod(secs, 3600)
    mins, sec = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{sec:02d}"
    return f"{mins}:{sec:02d}"


def _iter_video_renderers(node: Any):
    if isinstance(node, dict):
        if "videoRenderer" in node and isinstance(node["videoRenderer"], dict):
            yield node["videoRenderer"]
        for val in node.values():
            yield from _iter_video_renderers(val)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_video_renderers(item)


def _extract_text_obj(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    if "simpleText" in obj:
        return str(obj["simpleText"])
    runs = obj.get("runs")
    if isinstance(runs, list):
        return "".join(str(r.get("text", "")) for r in runs if isinstance(r, dict))
    return ""


def parse_yt_initial_data(html: str, limit: int = 3) -> list[dict[str, Any]]:
    """Parse YouTube search HTML containing ytInitialData into Holo card dicts."""
    match = _YT_INITIAL_DATA_RE.search(html)
    if not match:
        # Fallback: scan balanced JSON object after ytInitialData =
        marker = "ytInitialData"
        idx = html.find(marker)
        if idx == -1:
            return []
        eq_idx = html.find("{", idx)
        if eq_idx == -1:
            return []
        depth = 0
        end_idx = -1
        in_str = False
        escape = False
        for pos in range(eq_idx, len(html)):
            ch = html[pos]
            if escape:
                escape = False
                continue
            if ch == "\\" and in_str:
                escape = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end_idx = pos + 1
                    break
        if end_idx == -1:
            return []
        raw_json = html[eq_idx:end_idx]
    else:
        raw_json = match.group(1)

    data = json.loads(raw_json)
    cards: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for vr in _iter_video_renderers(data):
        vid = str(vr.get("videoId", "")).strip()
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)
        title = _extract_text_obj(vr.get("title"))
        channel = _extract_text_obj(vr.get("ownerText")) or _extract_text_obj(vr.get("longBylineText"))
        dur_text = _extract_text_obj(vr.get("lengthText")) or "0:00"
        dur_s = parse_duration_seconds(dur_text)
        thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or []
        thumb_url = str(thumbs[-1].get("url", "")) if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        cards.append(
            {
                "index": len(cards) + 1,
                "id": vid,
                "title": title,
                "channel": channel,
                "duration_s": dur_s,
                "duration_text": dur_text,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "thumbnail_url": thumb_url,
            }
        )
        if len(cards) >= limit:
            break
    return cards


def search(
    query: str,
    *,
    limit: int = 3,
    http_client: httpx.Client | None = None,
    base_url: str = "https://www.youtube.com",
) -> list[dict[str, Any]]:
    """Search YouTube via yt_dlp (if installed and no mock client) or httpx initialData scraper."""
    clean = (query or "").strip()
    if not clean:
        raise ValueError("YouTube search query must not be empty")
    cap = max(1, min(10, int(limit)))

    if http_client is None:
        try:
            import yt_dlp  # type: ignore[import-not-found]

            opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": True,
                "skip_download": True,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearch{cap}:{clean}", download=False) or {}
            cards: list[dict[str, Any]] = []
            for entry in (info.get("entries") or [])[:cap]:
                vid = str(entry.get("id", "")).strip()
                dur_s = int(entry.get("duration") or 0)
                thumbs = entry.get("thumbnails") or []
                thumb_url = (
                    entry.get("thumbnail")
                    or (thumbs[-1].get("url") if thumbs else "")
                    or (f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else "")
                )
                cards.append(
                    {
                        "index": len(cards) + 1,
                        "id": vid,
                        "title": str(entry.get("title", "")),
                        "channel": str(entry.get("uploader") or entry.get("channel") or ""),
                        "duration_s": dur_s,
                        "duration_text": format_duration_text(dur_s),
                        "url": f"https://www.youtube.com/watch?v={vid}" if vid else str(entry.get("url", "")),
                        "thumbnail_url": thumb_url,
                    }
                )
            if cards:
                return cards
        except ImportError:
            pass

    own_client = http_client is None
    client = http_client or httpx.Client(
        timeout=DEFAULT_TIMEOUT_S,
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS-Zero/1.0"},
    )
    try:
        resp, body = _read_bounded_response(
            client,
            f"{base_url.rstrip('/')}/results",
            params={"search_query": clean},
            max_bytes=MAX_BODY_BYTES,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"YouTube search HTTP {resp.status_code}")
        encoding = resp.encoding or "utf-8"
        return parse_yt_initial_data(body.decode(encoding, errors="replace"), limit=cap)
    finally:
        if own_client:
            client.close()


def extract_video_id(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host not in ("www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"):
        raise ValueError(f"Unsupported YouTube URL host: {host}")
    if host == "youtu.be":
        vid = parsed.path.lstrip("/").split("/")[0]
        if not vid:
            raise ValueError("Missing video ID in youtu.be URL")
        return vid
    qs = urllib.parse.parse_qs(parsed.query)
    if "v" in qs and qs["v"]:
        return qs["v"][0]
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live"):
        return parts[1]
    raise ValueError(f"Could not extract video ID from URL: {url}")


def get_stream(url: str, *, audio_only: bool = True) -> dict[str, Any]:
    """Return stream URL via yt_dlp if available, else clean browser playback descriptor."""
    vid = extract_video_id(url)
    canonical_url = f"https://www.youtube.com/watch?v={vid}"
    try:
        import yt_dlp  # type: ignore[import-not-found]

        fmt = "bestaudio/best" if audio_only else "best"
        opts = {"quiet": True, "no_warnings": True, "format": fmt, "skip_download": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(canonical_url, download=False) or {}
        return {
            "id": vid,
            "url": canonical_url,
            "title": info.get("title", ""),
            "audio_only": audio_only,
            "stream_url": info.get("url"),
            "ext": info.get("ext"),
            "playback_mode": "stream" if info.get("url") else "browser",
        }
    except ImportError:
        return {
            "id": vid,
            "url": canonical_url,
            "title": "",
            "audio_only": audio_only,
            "stream_url": None,
            "ext": None,
            "playback_mode": "browser",
        }
