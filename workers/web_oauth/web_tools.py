"""Web status checker, periodic monitor, bounded HTML/table extractor, and zero-AI web search."""

from __future__ import annotations

import csv
import datetime as dt
import ipaddress
import json
import os
import re
import socket
import ssl
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import httpx

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

MAX_BODY_BYTES = 5 * 1024 * 1024  # 5 MB hard cap
DEFAULT_TIMEOUT_S = 10.0
MAX_REDIRECTS = 5
SSL_ALERT_THRESHOLD_DAYS = 14


class InvalidUrlError(ValueError):
    """Raised when a URL fails http/https validation."""


class ResponseTooLargeError(ValueError):
    """Raised when an HTTP response body exceeds MAX_BODY_BYTES."""


def validate_http_url(url: str) -> str:
    """Validate that `url` uses http:// or https:// and has a valid host."""
    if not isinstance(url, str):
        raise InvalidUrlError("URL must be a string")
    cleaned = url.strip()
    if not cleaned:
        raise InvalidUrlError("URL must not be empty")
    parsed = urllib.parse.urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidUrlError(f"Unsupported URL scheme '{parsed.scheme}': only http/https allowed")
    if not parsed.netloc or not parsed.hostname:
        raise InvalidUrlError(f"URL missing hostname: {cleaned}")
    return cleaned


def _make_client(client: httpx.Client | None) -> tuple[httpx.Client, bool]:
    if client is not None:
        return client, False
    return (
        httpx.Client(
            timeout=DEFAULT_TIMEOUT_S,
            follow_redirects=True,
            max_redirects=MAX_REDIRECTS,
            headers={"User-Agent": "JARVIS-Zero/1.0 (+https://localhost)"},
        ),
        True,
    )


def _read_bounded_response(
    client: httpx.Client,
    url: str,
    *,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = MAX_BODY_BYTES,
) -> tuple[httpx.Response, bytes]:
    """Fetch URL with redirect bound and strict streaming body size cap."""
    with client.stream(
        method,
        url,
        params=params,
        headers=headers,
        follow_redirects=True,
    ) as resp:
        if len(resp.history) > MAX_REDIRECTS:
            raise httpx.TooManyRedirects(f"Exceeded max redirects ({MAX_REDIRECTS})", request=resp.request)
        content_len = resp.headers.get("content-length")
        if content_len and content_len.isdigit() and int(content_len) > max_bytes:
            raise ResponseTooLargeError(f"Response Content-Length {content_len} exceeds {max_bytes} bytes")

        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise ResponseTooLargeError(f"Response body exceeded {max_bytes} bytes limit")
            chunks.append(chunk)
        body = b"".join(chunks)
        return resp, body


def _default_dns_resolve(hostname: str, port: int) -> str | None:
    try:
        ipaddress.ip_address(hostname)
        return hostname
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        if infos:
            return str(infos[0][4][0])
    except OSError:
        return None
    return None


def _default_ssl_probe(hostname: str, port: int) -> tuple[str | None, int | None]:
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((hostname, port), timeout=5.0) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
    except OSError:
        return None, None
    except ssl.SSLError:
        return None, None

    if not cert or "notAfter" not in cert:
        return None, None
    expiry_ts = ssl.cert_time_to_seconds(str(cert["notAfter"]))
    expiry_dt = dt.datetime.fromtimestamp(expiry_ts, tz=dt.timezone.utc)
    now_dt = dt.datetime.now(dt.timezone.utc)
    days_remaining = int((expiry_dt - now_dt).total_seconds() // 86400)
    return expiry_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), days_remaining


def check_status(
    url: str,
    *,
    client: httpx.Client | None = None,
    dns_resolver: Callable[[str, int], str | None] | None = None,
    ssl_probe: Callable[[str, int], tuple[str | None, int | None]] | None = None,
) -> dict[str, Any]:
    """Check HTTP status, latency, redirect chain, DNS IP, and SSL certificate expiry."""
    valid_url = validate_http_url(url)
    parsed = urllib.parse.urlparse(valid_url)
    hostname = parsed.hostname or ""
    is_https = parsed.scheme.lower() == "https"
    port = parsed.port or (443 if is_https else 80)

    resolver = dns_resolver or _default_dns_resolve
    ip = resolver(hostname, port)
    dns_ok = ip is not None

    ssl_expiry: str | None = None
    ssl_days_remaining: int | None = None
    if is_https:
        probe = ssl_probe or _default_ssl_probe
        ssl_expiry, ssl_days_remaining = probe(hostname, port)

    http_client, own_client = _make_client(client)
    t0 = time.perf_counter()
    try:
        resp, _body = _read_bounded_response(http_client, valid_url)
        latency_ms = int(round((time.perf_counter() - t0) * 1000.0))
        redirects = [
            {"url": str(r.url), "status_code": r.status_code}
            for r in resp.history
        ]
        ok = 200 <= resp.status_code < 400
        return {
            "url": valid_url,
            "final_url": str(resp.url),
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "redirects": redirects,
            "ip": ip,
            "dns_ok": dns_ok,
            "ssl_expiry": ssl_expiry,
            "ssl_days_remaining": ssl_days_remaining,
            "ok": ok,
            "error": None if ok else f"HTTP {resp.status_code}",
        }
    except (httpx.TimeoutException, httpx.TooManyRedirects, httpx.HTTPError, ResponseTooLargeError) as exc:
        latency_ms = int(round((time.perf_counter() - t0) * 1000.0))
        return {
            "url": valid_url,
            "final_url": valid_url,
            "status_code": None,
            "latency_ms": latency_ms,
            "redirects": [],
            "ip": ip,
            "dns_ok": dns_ok,
            "ssl_expiry": ssl_expiry,
            "ssl_days_remaining": ssl_days_remaining,
            "ok": False,
            "error": str(exc),
        }
    finally:
        if own_client:
            http_client.close()


def monitor_add(db_path: Path, url: str, label: str = "", interval_s: int = 300) -> dict[str, Any]:
    """Add or update a monitored URL in web_monitors."""
    valid_url = validate_http_url(url)
    clean_label = (label or urllib.parse.urlparse(valid_url).hostname or valid_url).strip()
    bounded_interval = max(15, min(86400, int(interval_s)))
    now = utc_now_iso()

    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        conn.execute(
            """
            INSERT INTO web_monitors (url, label, interval_s, enabled, updated_at)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(url) DO UPDATE SET
                label = excluded.label,
                interval_s = excluded.interval_s,
                enabled = 1,
                updated_at = excluded.updated_at
            """,
            (valid_url, clean_label, bounded_interval, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id, url, label, interval_s, last_status, last_latency_ms, ssl_expiry, enabled, updated_at "
            "FROM web_monitors WHERE url = ?",
            (valid_url,),
        ).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def monitor_list(db_path: Path) -> list[dict[str, Any]]:
    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        rows = conn.execute(
            "SELECT id, url, label, interval_s, last_status, last_latency_ms, ssl_expiry, enabled, updated_at "
            "FROM web_monitors ORDER BY id ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def monitor_remove(db_path: Path, *, monitor_id: int | None = None, url: str | None = None) -> dict[str, Any]:
    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        if monitor_id is not None:
            cur = conn.execute("DELETE FROM web_monitors WHERE id = ?", (int(monitor_id),))
        elif url is not None:
            cur = conn.execute("DELETE FROM web_monitors WHERE url = ?", (url.strip(),))
        else:
            raise ValueError("Specify monitor_id or url")
        conn.commit()
        return {"removed": cur.rowcount > 0, "deleted_count": cur.rowcount}
    finally:
        conn.close()


def monitor_check_all(
    db_path: Path,
    *,
    client: httpx.Client | None = None,
    notify_fn: Callable[[str, dict[str, Any]], None] | None = None,
    dns_resolver: Callable[[str, int], str | None] | None = None,
    ssl_probe: Callable[[str, int], tuple[str | None, int | None]] | None = None,
) -> dict[str, Any]:
    """Check all enabled web monitors, persist status, and emit alerts on failures or SSL < 14 days."""
    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        rows = conn.execute(
            "SELECT id, url, label, interval_s FROM web_monitors WHERE enabled = 1 ORDER BY id ASC"
        ).fetchall()
        monitors = [dict(r) for r in rows]
    finally:
        conn.close()

    results: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []

    http_client, own_client = _make_client(client)
    try:
        for mon in monitors:
            status = check_status(
                mon["url"],
                client=http_client,
                dns_resolver=dns_resolver,
                ssl_probe=ssl_probe,
            )
            now = utc_now_iso()
            conn = connect_jarvis_db(db_path)
            try:
                conn.execute(
                    """
                    UPDATE web_monitors
                    SET last_status = ?, last_latency_ms = ?, ssl_expiry = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status["status_code"],
                        status["latency_ms"],
                        status["ssl_expiry"],
                        now,
                        mon["id"],
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            reasons: list[str] = []
            if not status["ok"]:
                reasons.append(status["error"] or f"HTTP {status['status_code']}")
            ssl_days = status.get("ssl_days_remaining")
            if ssl_days is not None and ssl_days < SSL_ALERT_THRESHOLD_DAYS:
                reasons.append(f"SSL expires in {ssl_days} days")

            entry = {"monitor_id": mon["id"], "label": mon["label"], **status, "alerts": reasons}
            results.append(entry)

            if reasons:
                alert_payload = {
                    "monitor_id": mon["id"],
                    "label": mon["label"],
                    "url": mon["url"],
                    "status_code": status["status_code"],
                    "ssl_days_remaining": ssl_days,
                    "reasons": reasons,
                    "checked_at": now,
                }
                alerts.append(alert_payload)
                if notify_fn is not None:
                    notify_fn("web.monitor_alert", alert_payload)
    finally:
        if own_client:
            http_client.close()

    return {"checked": len(results), "results": results, "alerts": alerts}


def _extract_html_bs4(html: str, base_url: str) -> dict[str, Any]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)

    links: list[dict[str, str]] = []
    seen_links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = urllib.parse.urljoin(base_url, str(a["href"]).strip())
        if href.startswith(("http://", "https://")) and href not in seen_links:
            seen_links.add(href)
            links.append({"text": a.get_text(" ", strip=True), "href": href})
            if len(links) >= 100:
                break

    tables: list[list[list[str]]] = []
    for tbl in soup.find_all("table"):
        parsed_rows: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in tr.find_all(["th", "td"])]
            if cells:
                parsed_rows.append(cells)
        if parsed_rows:
            tables.append(parsed_rows)

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    main_node = soup.find("article") or soup.find("main") or soup.body or soup
    raw_text = main_node.get_text("\n", strip=True)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in raw_text.splitlines()]
    clean_text = "\n".join(ln for ln in lines if ln)

    return {
        "title": title,
        "text": clean_text,
        "links": links,
        "tables": tables,
    }


def _extract_html_with_optional_libs(html: str, base_url: str) -> dict[str, Any]:
    parsed = _extract_html_bs4(html, base_url)
    # Optional trafilatura fast-path for richer main-article text when installed
    try:
        import trafilatura  # type: ignore[import-not-found]

        extracted = trafilatura.extract(html, include_links=False, include_tables=False)
        if extracted and len(extracted.strip()) > len(parsed["text"]) * 0.4:
            parsed["text"] = extracted.strip()
    except ImportError:
        pass
    return parsed


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return slug[:48] or "web_extract"


def _write_export(
    data: dict[str, Any],
    export_format: str,
    vault_exports_dir: Path,
) -> Path:
    fmt = export_format.lower().strip()
    if fmt not in ("md", "csv", "json", "docx"):
        raise ValueError(f"Unsupported export_format '{export_format}'")

    vault_exports_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S")
    slug = _slugify(data.get("title") or urllib.parse.urlparse(data["url"]).hostname or "page")
    out_path = vault_exports_dir / f"web_{slug}_{stamp}.{fmt}"

    if fmt == "json":
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    elif fmt == "md":
        lines = [
            f"# {data.get('title') or data['url']}",
            "",
            f"- Source: {data['url']}",
            f"- Fetched: {utc_now_iso()}",
            "",
            data.get("text", ""),
        ]
        if data.get("tables"):
            lines.append("")
            lines.append("## Tables")
            for idx, tbl in enumerate(data["tables"], start=1):
                lines.append(f"\n### Table {idx}")
                for r_idx, row in enumerate(tbl):
                    lines.append("| " + " | ".join(row) + " |")
                    if r_idx == 0:
                        lines.append("| " + " | ".join(["---"] * len(row)) + " |")
        out_path.write_text("\n".join(lines), encoding="utf-8")
    elif fmt == "csv":
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            if data.get("tables"):
                for tbl in data["tables"]:
                    for row in tbl:
                        writer.writerow(row)
            else:
                writer.writerow(["title", "url", "text"])
                writer.writerow([data.get("title", ""), data["url"], data.get("text", "")])
    elif fmt == "docx":
        import docx  # Lazy import per hot-standby RAM budget

        doc = docx.Document()
        doc.add_heading(data.get("title") or data["url"], level=1)
        doc.add_paragraph(f"Source: {data['url']}")
        for para in (data.get("text") or "").splitlines():
            if para.strip():
                doc.add_paragraph(para.strip())
        for tbl in data.get("tables") or []:
            if not tbl:
                continue
            cols = max(len(r) for r in tbl)
            if cols == 0:
                continue
            word_tbl = doc.add_table(rows=len(tbl), cols=cols)
            for r_i, row in enumerate(tbl):
                for c_i, val in enumerate(row):
                    word_tbl.cell(r_i, c_i).text = val
        doc.save(str(out_path))

    return out_path


def fetch_extract(
    url: str,
    *,
    export_format: str | None = None,
    save_to_vault: bool = False,
    vault_exports_dir: Path | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch a web page (max 5 MB, 5 redirects, 10s timeout) and extract clean text, links, and tables."""
    valid_url = validate_http_url(url)
    http_client, own_client = _make_client(client)
    try:
        resp, body = _read_bounded_response(http_client, valid_url)
        if resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {resp.status_code} fetching {valid_url}",
                request=resp.request,
                response=resp,
            )
        encoding = resp.encoding or "utf-8"
        text_raw = body.decode(encoding, errors="replace")
        content_type = (resp.headers.get("content-type") or "").lower()
        final_url = str(resp.url)

        if "json" in content_type:
            extracted = {
                "title": final_url,
                "text": text_raw,
                "links": [],
                "tables": [],
            }
        else:
            extracted = _extract_html_with_optional_libs(text_raw, final_url)

        result: dict[str, Any] = {
            "url": valid_url,
            "final_url": final_url,
            "status_code": resp.status_code,
            "bytes_read": len(body),
            **extracted,
            "export_path": None,
        }

        if export_format or save_to_vault:
            if vault_exports_dir is None:
                raise ValueError("vault_exports_dir is required when exporting")
            fmt = export_format or "md"
            exported = _write_export(result, fmt, vault_exports_dir)
            result["export_path"] = str(exported)

        return result
    finally:
        if own_client:
            http_client.close()


def _unwrap_ddg_href(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    is_ddg_redirect = (not parsed.netloc or "duckduckgo.com" in parsed.netloc) and parsed.path.startswith("/l/")
    if is_ddg_redirect:
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return urllib.parse.unquote(qs["uddg"][0])
    return href


def search(
    query: str,
    *,
    limit: int = 5,
    provider: str = "ddg",
    searxng_url: str | None = None,
    gcse_key: str | None = None,
    gcse_cx: str | None = None,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    """Zero-AI web search returning up to 5 clean cards (DuckDuckGo HTML / SearXNG / GCSE)."""
    clean_query = (query or "").strip()
    if not clean_query:
        raise ValueError("Search query must not be empty")

    cap = max(1, min(5, int(limit)))
    prov = (provider or "ddg").lower().strip()
    http_client, own_client = _make_client(client)

    try:
        cards: list[dict[str, Any]] = []
        if prov == "ddg":
            resp, body = _read_bounded_response(
                http_client,
                "https://html.duckduckgo.com/html/",
                params={"q": clean_query},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"DuckDuckGo search HTTP {resp.status_code}")
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(body.decode("utf-8", errors="replace"), "lxml")
            for node in soup.select(".result"):
                a = node.select_one(".result__a") or node.find("a", href=True)
                if not a:
                    continue
                raw_href = str(a.get("href", "")).strip()
                resolved = _unwrap_ddg_href(raw_href)
                if not resolved.startswith(("http://", "https://")):
                    continue
                snip_node = node.select_one(".result__snippet")
                snippet = snip_node.get_text(" ", strip=True) if snip_node else ""
                domain = urllib.parse.urlparse(resolved).hostname or ""
                cards.append(
                    {
                        "index": len(cards) + 1,
                        "title": a.get_text(" ", strip=True),
                        "url": resolved,
                        "snippet": snippet,
                        "domain": domain,
                    }
                )
                if len(cards) >= cap:
                    break
        elif prov == "searxng":
            base = validate_http_url(searxng_url or "http://127.0.0.1:8888")
            endpoint = base.rstrip("/") + "/search"
            resp, body = _read_bounded_response(
                http_client,
                endpoint,
                params={"q": clean_query, "format": "json"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"SearXNG search HTTP {resp.status_code}")
            payload = json.loads(body.decode("utf-8"))
            for item in payload.get("results", []):
                url = str(item.get("url", "")).strip()
                if not url.startswith(("http://", "https://")):
                    continue
                cards.append(
                    {
                        "index": len(cards) + 1,
                        "title": str(item.get("title", url)).strip(),
                        "url": url,
                        "snippet": str(item.get("content", "")).strip(),
                        "domain": urllib.parse.urlparse(url).hostname or "",
                    }
                )
                if len(cards) >= cap:
                    break
        elif prov == "gcse":
            if not gcse_key or not gcse_cx:
                raise ValueError("gcse_key and gcse_cx are required for provider='gcse'")
            resp, body = _read_bounded_response(
                http_client,
                "https://www.googleapis.com/customsearch/v1",
                params={"key": gcse_key, "cx": gcse_cx, "q": clean_query, "num": cap},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"GCSE search HTTP {resp.status_code}")
            payload = json.loads(body.decode("utf-8"))
            for item in payload.get("items", []):
                url = str(item.get("link", "")).strip()
                if not url.startswith(("http://", "https://")):
                    continue
                cards.append(
                    {
                        "index": len(cards) + 1,
                        "title": str(item.get("title", url)).strip(),
                        "url": url,
                        "snippet": str(item.get("snippet", "")).strip(),
                        "domain": urllib.parse.urlparse(url).hostname or "",
                    }
                )
                if len(cards) >= cap:
                    break
        else:
            raise ValueError(f"Unsupported search provider '{provider}'")
        return cards
    finally:
        if own_client:
            http_client.close()


def get_weather(
    city: str = "",
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch current weather from zero-key wttr.in JSON API with graceful offline fallback."""
    clean_city = (city or "").strip()
    if os.environ.get("JARVIS_WEB_HEADLESS") == "1" and client is None:
        return {
            "ok": False,
            "offline": True,
            "city": clean_city or "Lokasi Anda",
            "message": "Cek cuaca memerlukan koneksi internet aktif.",
        }

    encoded = urllib.parse.quote(clean_city) if clean_city else ""
    url = f"https://wttr.in/{encoded}?format=j1" if encoded else "https://wttr.in/?format=j1"
    own_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=4.0, follow_redirects=True)
    try:
        resp = http_client.get(url, headers={"User-Agent": "JARVIS-Zero/4.0"})
        if resp.status_code >= 400:
            return {
                "ok": False,
                "offline": True,
                "city": clean_city or "Lokasi Anda",
                "message": f"Layanan cuaca sementara tidak tersedia (HTTP {resp.status_code}).",
            }
        data = resp.json()
        cur = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        area_name = ""
        if isinstance(area.get("areaName"), list) and area["areaName"]:
            area_name = str(area["areaName"][0].get("value") or "")
        desc = ""
        if isinstance(cur.get("weatherDesc"), list) and cur["weatherDesc"]:
            desc = str(cur["weatherDesc"][0].get("value") or "")
        resolved_city = clean_city or area_name or "Lokasi Anda"
        temp_c = cur.get("temp_C")
        feels_c = cur.get("FeelsLikeC")
        humidity = cur.get("humidity")
        wind_kmph = cur.get("windspeedKmph")
        return {
            "ok": True,
            "offline": False,
            "city": resolved_city,
            "temp_c": str(temp_c) if temp_c is not None else None,
            "feels_like_c": str(feels_c) if feels_c is not None else None,
            "humidity": str(humidity) if humidity is not None else None,
            "wind_kmph": str(wind_kmph) if wind_kmph is not None else None,
            "condition": desc,
            "message": f"Cuaca di {resolved_city}: {temp_c}°C ({desc}), kelembapan {humidity}%, angin {wind_kmph} km/jam.",
        }
    except Exception:  # noqa: BLE001
        return {
            "ok": False,
            "offline": True,
            "city": clean_city or "Lokasi Anda",
            "message": "Tidak dapat terhubung ke layanan cuaca (mode offline). Coba lagi saat online.",
        }
    finally:
        if own_client:
            http_client.close()
