"""Comprehensive tests for Milestone M3 — web_oauth worker & modules."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from workers.common.paths import resolve_paths
from workers.common.rpc import RpcError
from workers.web_oauth import web_tools, youtube
from workers.web_oauth.google_calendar import GoogleCalendarClient
from workers.web_oauth.google_docs import GoogleDocsClient
from workers.web_oauth.oauth_dpapi import (
    LoopbackOAuthServer,
    OAuthReconnectRequired,
    OAuthVault,
    build_authorize_url,
    dpapi_decrypt,
    dpapi_encrypt,
    fernet_decrypt,
    fernet_encrypt,
    generate_pkce_pair,
    run_pkce_loopback_flow,
)
from workers.web_oauth.spotify import SpotifyClient
from workers.web_oauth.worker import WebOAuthWorker


def test_no_print_statements_in_web_oauth() -> None:
    pkg_dir = Path(__file__).resolve().parents[1] / "web_oauth"
    for py_file in pkg_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "print(" not in text, f"Found forbidden print() in {py_file}"


def test_dpapi_and_fernet_vault_roundtrip_and_refresh(tmp_path: Path) -> None:
    secret_bytes = b'{"google":{"access_token":"tok_123","refresh_token":"ref_abc"}}'

    if sys.platform == "win32":
        enc = dpapi_encrypt(secret_bytes)
        assert enc != secret_bytes
        assert dpapi_decrypt(enc) == secret_bytes

    f_enc = fernet_encrypt(secret_bytes, secret=b"unit-test-secret")
    assert f_enc != secret_bytes
    assert fernet_decrypt(f_enc, secret=b"unit-test-secret") == secret_bytes

    vault_path = tmp_path / "data" / "oauth.vault"
    vault = OAuthVault(vault_path)
    vault.set_token(
        "google",
        {
            "access_token": "expired_tok",
            "refresh_token": "ref_1",
            "expires_at": time.time() - 10.0,
            "token_url": "https://oauth2.test/token",
            "client_id": "cid-1",
        },
    )
    raw_disk = vault_path.read_bytes()
    assert b"expired_tok" not in raw_disk
    assert b"ref_1" not in raw_disk

    def _refresh_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://oauth2.test/token"
        body = request.content.decode("utf-8")
        assert "grant_type=refresh_token" in body
        assert "refresh_token=ref_1" in body
        return httpx.Response(
            200,
            json={"access_token": "fresh_tok_999", "expires_in": 3600},
        )

    client = httpx.Client(transport=httpx.MockTransport(_refresh_handler))
    token = vault.get_valid_access_token("google", http_client=client)
    assert token == "fresh_tok_999"
    assert vault.get_token("google")["access_token"] == "fresh_tok_999"

    # Revoked refresh token must raise OAuthReconnectRequired
    vault.set_token(
        "spotify",
        {
            "access_token": "bad_tok",
            "refresh_token": "revoked_ref",
            "expires_at": time.time() - 10.0,
            "token_url": "https://accounts.spotify.test/token",
        },
    )

    def _fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    fail_client = httpx.Client(transport=httpx.MockTransport(_fail_handler))
    with pytest.raises(OAuthReconnectRequired):
        vault.get_valid_access_token("spotify", http_client=fail_client)

    with pytest.raises(OAuthReconnectRequired):
        vault.get_valid_access_token("missing_provider")

    assert vault.delete_token("spotify") is True
    assert vault.delete_token("spotify") is False


def test_pkce_loopback_flow_end_to_end(tmp_path: Path) -> None:
    verifier, challenge = generate_pkce_pair()
    assert len(verifier) >= 43
    assert "=" not in challenge
    auth_url = build_authorize_url(
        "https://auth.example.com/authorize",
        "client-abc",
        "http://127.0.0.1:9999/callback",
        ["scope.a", "scope.b"],
        "state-xyz",
        challenge,
    )
    assert "code_challenge_method=S256" in auth_url
    assert "scope=scope.a+scope.b" in auth_url

    vault = OAuthVault(tmp_path / "oauth.vault", force_fallback=True)

    def _token_handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8")
        assert "grant_type=authorization_code" in body
        assert "code=auth_code_777" in body
        assert "code_verifier=" in body
        return httpx.Response(
            200,
            json={"access_token": "pkce_access", "refresh_token": "pkce_refresh", "expires_in": 3600},
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(_token_handler))

    def _simulate_browser(url: str) -> None:
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        redirect_uri = qs["redirect_uri"][0]
        state = qs["state"][0]
        threading.Thread(
            target=lambda: httpx.get(f"{redirect_uri}?code=auth_code_777&state={state}", timeout=5.0),
            daemon=True,
        ).start()

    stored = run_pkce_loopback_flow(
        vault=vault,
        provider="google",
        auth_url="https://accounts.example.com/o/oauth2/v2/auth",
        token_url="https://oauth2.example.com/token",
        client_id="cid-pkce",
        scopes=["https://www.googleapis.com/auth/calendar"],
        open_browser_fn=_simulate_browser,
        http_client=mock_client,
        timeout_s=5.0,
    )
    assert stored["access_token"] == "pkce_access"
    assert vault.get_token("google")["refresh_token"] == "pkce_refresh"

    # State mismatch check
    srv = LoopbackOAuthServer(expected_state="expected-1")
    try:
        r = httpx.get(f"{srv.redirect_uri}?code=abc&state=wrong-state", timeout=5.0)
        assert r.status_code == 400
        with pytest.raises(OAuthReconnectRequired):
            srv.wait_for_callback(timeout_s=2.0)
    finally:
        srv.close()


def test_web_tools_security_status_monitors_fetch_and_search(tmp_path: Path) -> None:
    for bad in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", ""):
        with pytest.raises(web_tools.InvalidUrlError):
            web_tools.validate_http_url(bad)

    # Redirects + OK status + SSL expiry
    def _status_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://site.test/old":
            return httpx.Response(301, headers={"Location": "https://site.test/new"})
        if str(request.url) == "https://site.test/new":
            return httpx.Response(200, text="ok")
        if str(request.url) == "https://timeout.test/":
            raise httpx.ReadTimeout("timed out", request=request)
        if str(request.url) == "https://down.test/":
            return httpx.Response(503, text="service unavailable")
        if str(request.url).startswith("https://loop.test/"):
            hop = int(request.url.path.strip("/") or "0")
            return httpx.Response(302, headers={"Location": f"https://loop.test/{hop + 1}"})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(_status_handler), max_redirects=5, follow_redirects=True)
    res = web_tools.check_status(
        "https://site.test/old",
        client=client,
        dns_resolver=lambda _h, _p: "93.184.216.34",
        ssl_probe=lambda _h, _p: ("2027-01-01T00:00:00Z", 365),
    )
    assert res["ok"] is True
    assert res["status_code"] == 200
    assert res["final_url"] == "https://site.test/new"
    assert len(res["redirects"]) == 1
    assert res["ip"] == "93.184.216.34"
    assert res["ssl_days_remaining"] == 365

    timeout_res = web_tools.check_status(
        "https://timeout.test/",
        client=client,
        dns_resolver=lambda _h, _p: "1.2.3.4",
        ssl_probe=lambda _h, _p: (None, None),
    )
    assert timeout_res["ok"] is False
    assert "timed out" in (timeout_res["error"] or "")

    loop_res = web_tools.check_status(
        "https://loop.test/0",
        client=client,
        dns_resolver=lambda _h, _p: "1.2.3.4",
        ssl_probe=lambda _h, _p: (None, None),
    )
    assert loop_res["ok"] is False
    assert loop_res["error"]

    # Monitor CRUD + alerts (HTTP 503 + SSL < 14 days)
    db_path = tmp_path / "jarvis.db"
    m1 = web_tools.monitor_add(db_path, "https://site.test/new", label="Main Site", interval_s=60)
    m2 = web_tools.monitor_add(db_path, "https://down.test/", label="Down Site", interval_s=60)
    assert len(web_tools.monitor_list(db_path)) == 2

    emitted_alerts: list[tuple[str, dict[str, Any]]] = []
    check_summary = web_tools.monitor_check_all(
        db_path,
        client=client,
        notify_fn=lambda method, payload: emitted_alerts.append((method, payload)),
        dns_resolver=lambda _h, _p: "93.184.216.34",
        ssl_probe=lambda h, _p: ("2026-01-05T00:00:00Z", 5) if "site.test" in h else ("2027-01-01T00:00:00Z", 200),
    )
    assert check_summary["checked"] == 2
    assert len(check_summary["alerts"]) == 2
    assert len(emitted_alerts) == 2
    assert emitted_alerts[0][0] == "web.monitor_alert"

    rm = web_tools.monitor_remove(db_path, monitor_id=m1["id"])
    assert rm["removed"] is True
    assert len(web_tools.monitor_list(db_path)) == 1
    assert web_tools.monitor_remove(db_path, monitor_id=m2["id"])["removed"] is True

    # fetch_extract HTML + table + exports (md/csv/json/docx) + 5 MB cap
    sample_html = """
    <html>
      <head><title>Jarvis Telemetry Page</title><script>var x=1;</script></head>
      <body>
        <main>
          <h1>Telemetry Overview</h1>
          <p>Deterministic web extraction without LLM.</p>
          <a href="/docs">Docs</a>
          <table>
            <tr><th>Metric</th><th>Value</th></tr>
            <tr><td>Latency</td><td>12ms</td></tr>
          </table>
        </main>
      </body>
    </html>
    """
    big_payload = b"x" * (web_tools.MAX_BODY_BYTES + 1024)

    def _extract_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://extract.test/page":
            return httpx.Response(200, text=sample_html, headers={"content-type": "text/html"})
        if str(request.url) == "https://extract.test/huge":
            return httpx.Response(200, content=big_payload)
        return httpx.Response(404)

    ext_client = httpx.Client(transport=httpx.MockTransport(_extract_handler))
    exports_dir = tmp_path / "Vault" / "exports"

    for fmt in ("md", "csv", "json", "docx"):
        out = web_tools.fetch_extract(
            "https://extract.test/page",
            export_format=fmt,
            vault_exports_dir=exports_dir,
            client=ext_client,
        )
        assert out["title"] == "Jarvis Telemetry Page"
        assert "Deterministic web extraction" in out["text"]
        assert out["links"][0]["href"] == "https://extract.test/docs"
        assert out["tables"][0] == [["Metric", "Value"], ["Latency", "12ms"]]
        assert Path(out["export_path"]).is_file()

    with pytest.raises(web_tools.ResponseTooLargeError):
        web_tools.fetch_extract("https://extract.test/huge", client=ext_client)

    # Search providers (DDG + SearXNG + GCSE)
    ddg_html = "".join(
        f"""
        <div class="result">
          <a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample{i}.com%2Farticle">Result {i}</a>
          <a class="result__snippet">Snippet number {i}</a>
        </div>
        """
        for i in range(1, 8)
    )

    def _search_handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "html.duckduckgo.com":
            return httpx.Response(200, text=ddg_html)
        if host == "searx.local":
            return httpx.Response(
                200,
                json={"results": [{"title": "SX1", "url": "https://sx.org/1", "content": "SearX"}]},
            )
        if host == "www.googleapis.com":
            return httpx.Response(
                200,
                json={"items": [{"title": "G1", "link": "https://g.org/1", "snippet": "GCSE"}]},
            )
        return httpx.Response(404)

    s_client = httpx.Client(transport=httpx.MockTransport(_search_handler))
    cards = web_tools.search("jarvis zero", limit=5, provider="ddg", client=s_client)
    assert len(cards) == 5
    assert cards[0] == {
        "index": 1,
        "title": "Result 1",
        "url": "https://example1.com/article",
        "snippet": "Snippet number 1",
        "domain": "example1.com",
    }

    sx_cards = web_tools.search("jarvis", provider="searxng", searxng_url="http://searx.local", client=s_client)
    assert sx_cards[0]["domain"] == "sx.org"

    gcse_cards = web_tools.search("jarvis", provider="gcse", gcse_key="k", gcse_cx="cx", client=s_client)
    assert gcse_cards[0]["domain"] == "g.org"


def test_gcal_gdocs_spotify_and_youtube_clients(tmp_path: Path) -> None:
    vault = OAuthVault(tmp_path / "oauth.vault", force_fallback=True)
    vault.set_token(
        "google",
        {
            "access_token": "old_g_tok",
            "refresh_token": "g_ref",
            "expires_at": time.time() + 3600,
            "token_url": "https://oauth2.googleapis.com/token",
        },
    )
    vault.set_token(
        "spotify",
        {
            "access_token": "sp_tok",
            "refresh_token": "sp_ref",
            "expires_at": time.time() + 3600,
            "token_url": "https://accounts.spotify.com/api/token",
        },
    )

    calls: list[tuple[str, str]] = []
    gcal_auth_attempts = 0

    def _api_handler(request: httpx.Request) -> httpx.Response:
        nonlocal gcal_auth_attempts
        url = str(request.url)
        calls.append((request.method, url))

        if url == "https://oauth2.googleapis.com/token":
            return httpx.Response(200, json={"access_token": "new_g_tok", "expires_in": 3600})

        # Google Calendar endpoints
        if "googleapis.com/calendar/v3" in url:
            auth = request.headers.get("Authorization", "")
            if request.method == "GET" and auth == "Bearer old_g_tok" and gcal_auth_attempts == 0:
                gcal_auth_attempts += 1
                return httpx.Response(401, json={"error": "unauthorized"})
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "ev1",
                                "summary": "Standup",
                                "start": {"dateTime": "2026-12-31T09:00:00Z"},
                                "end": {"dateTime": "2026-12-31T09:30:00Z"},
                            }
                        ]
                    },
                )
            if request.method == "POST":
                body = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"id": "ev2", **body})
            if request.method == "PATCH":
                body = json.loads(request.content.decode("utf-8"))
                return httpx.Response(200, json={"id": "ev2", **body})
            if request.method == "DELETE":
                return httpx.Response(204)

        # Google Docs & Drive endpoints
        if "googleapis.com/drive/v3/files" in url:
            return httpx.Response(
                200,
                json={"files": [{"id": "doc1", "name": "Project Spec", "modifiedTime": "2026-12-31T00:00:00Z"}]},
            )
        if url == "https://docs.googleapis.com/v1/documents" and request.method == "POST":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"documentId": "doc_new", "title": body["title"]})
        if url == "https://docs.googleapis.com/v1/documents/doc1" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "documentId": "doc1",
                    "title": "Project Spec",
                    "body": {
                        "content": [
                            {"paragraph": {"elements": [{"textRun": {"content": "Hello Docs\n"}}]}}
                        ]
                    },
                },
            )
        if ":batchUpdate" in url and request.method == "POST":
            return httpx.Response(200, json={"documentId": "doc_new", "replies": [{}]})

        # Spotify endpoints
        if "api.spotify.com/v1/search" in url:
            return httpx.Response(
                200,
                json={
                    "tracks": {
                        "items": [
                            {
                                "id": "tr1",
                                "name": "Iron Theme",
                                "uri": "spotify:track:tr1",
                                "duration_ms": 210000,
                                "artists": [{"name": "Ramin"}],
                                "album": {"name": "OST", "images": [{"url": "https://img/art.jpg"}]},
                                "external_urls": {"spotify": "https://open.spotify.com/track/tr1"},
                            }
                        ]
                    }
                },
            )
        if "api.spotify.com/v1/me/player/currently-playing" in url:
            return httpx.Response(
                200,
                json={
                    "is_playing": True,
                    "progress_ms": 5000,
                    "item": {
                        "name": "Iron Theme",
                        "uri": "spotify:track:tr1",
                        "duration_ms": 210000,
                        "artists": [{"name": "Ramin"}],
                        "album": {"name": "OST", "images": [{"url": "https://img/art.jpg"}]},
                        "external_urls": {"spotify": "https://open.spotify.com/track/tr1"},
                    },
                },
            )
        if "api.spotify.com/v1/me/player/" in url:
            return httpx.Response(204)

        # YouTube search HTML
        if "youtube.com/results" in url:
            yt_data = {
                "contents": {
                    "twoColumnSearchResultsRenderer": {
                        "primaryContents": {
                            "sectionListRenderer": {
                                "contents": [
                                    {
                                        "itemSectionRenderer": {
                                            "contents": [
                                                {
                                                    "videoRenderer": {
                                                        "videoId": "vid123",
                                                        "title": {"runs": [{"text": "Lo-Fi Focus Mix"}]},
                                                        "ownerText": {"runs": [{"text": "Focus Channel"}]},
                                                        "lengthText": {"simpleText": "12:34"},
                                                        "thumbnail": {
                                                            "thumbnails": [{"url": "https://i.ytimg.com/vi/vid123/hqdefault.jpg"}]
                                                        },
                                                    }
                                                }
                                            ]
                                        }
                                    }
                                ]
                            }
                        }
                    }
                }
            }
            html = f"<html><script>var ytInitialData = {json.dumps(yt_data)};</script></html>"
            return httpx.Response(200, text=html)

        return httpx.Response(404)

    http_client = httpx.Client(transport=httpx.MockTransport(_api_handler))

    gcal = GoogleCalendarClient(vault, http_client=http_client)
    listed = gcal.list_events()
    assert listed["count"] == 1
    assert listed["events"][0]["summary"] == "Standup"
    assert vault.get_token("google")["access_token"] == "new_g_tok"
    created_ev = gcal.create_event(summary="Sync", start="2026-12-31T10:00:00Z", end="2026-12-31T11:00:00Z")
    assert created_ev["id"] == "ev2"
    updated_ev = gcal.update_event(event_id="ev2", summary="Sync Updated")
    assert updated_ev["summary"] == "Sync Updated"
    deleted_ev = gcal.delete_event(event_id="ev2")
    assert deleted_ev["deleted"] is True

    gdocs = GoogleDocsClient(vault, http_client=http_client)
    found_docs = gdocs.search("Project")
    assert found_docs["docs"][0]["id"] == "doc1"
    read_doc = gdocs.read("doc1")
    assert read_doc["text"] == "Hello Docs"
    created_doc = gdocs.create("New Note", content="Initial line")
    assert created_doc["doc_id"] == "doc_new"

    sp = SpotifyClient(vault, http_client=http_client)
    sp_res = sp.search("Iron")
    assert sp_res["tracks"][0]["uri"] == "spotify:track:tr1"
    assert sp.play(query="Iron")["playing"] is True
    assert sp.pause()["paused"] is True
    assert sp.next()["skipped"] == "next"
    assert sp.previous()["skipped"] == "previous"
    assert sp.volume(150)["volume_percent"] == 100
    np_card = sp.now_playing()
    assert np_card["track"] == "Iron Theme"
    assert np_card["is_playing"] is True

    yt_cards = youtube.search("lofi focus", limit=3, http_client=http_client)
    assert len(yt_cards) == 1
    assert yt_cards[0]["id"] == "vid123"
    assert yt_cards[0]["duration_s"] == 754
    assert yt_cards[0]["duration_text"] == "12:34"
    stream_info = youtube.get_stream(yt_cards[0]["url"])
    assert stream_info["id"] == "vid123"


def test_web_oauth_worker_subprocess_ndjson_and_clean_shutdown(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)
    env["JARVIS_WEB_MONITOR_POLL"] = "0"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.web_oauth.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}) + "\n"
        )
        proc.stdin.flush()

    def recv(msg_id: int) -> dict:
        while True:
            raw = proc.stdout.readline()
            assert raw, f"Worker exited prematurely; stderr={proc.stderr.read() if proc.stderr else ''}"
            data = json.loads(raw)
            if data.get("id") == msg_id:
                return data

    try:
        send(1, "ping")
        r1 = recv(1)
        assert r1["result"]["status"] == "ok"
        assert r1["result"]["worker"] == "web_oauth"

        send(2, "web.monitor_add", {"url": "https://example.org", "label": "Example"})
        r2 = recv(2)
        assert r2["result"]["url"] == "https://example.org"

        send(3, "web.monitor_list")
        r3 = recv(3)
        assert r3["result"]["count"] == 1

        # Missing OAuth credentials must return clean JSON-RPC error without crashing worker
        send(4, "gcal.list_events")
        r4 = recv(4)
        assert r4["error"]["code"] == -32010
        assert r4["error"]["data"]["reconnect_required"] is True

        send(5, "shutdown")
        r5 = recv(5)
        assert r5["result"]["bye"] is True
        proc.wait(timeout=3)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


def test_gcal_delete_requires_confirmation_and_youtube_enforces_5mb_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    paths = resolve_paths()

    delete_calls = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal delete_calls
        if request.method == "DELETE" and "calendar/v3" in str(request.url):
            delete_calls += 1
            return httpx.Response(204)
        if "youtube.com/results" in str(request.url):
            return httpx.Response(200, content=b"y" * (web_tools.MAX_BODY_BYTES + 1024))
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler))
    worker = WebOAuthWorker(paths=paths, http_client=mock_client)
    worker.vault.set_token(
        "google",
        {"access_token": "tok", "refresh_token": "ref", "expires_at": time.time() + 3600},
    )

    # Omitting confirmed or passing confirmed=False must refuse without calling DELETE
    r_omit = worker._handle_gcal_delete({"event_id": "ev99"})
    assert r_omit["deleted"] is False
    assert r_omit["needs_confirm"] is True
    assert delete_calls == 0

    r_false = worker._handle_gcal_delete({"event_id": "ev99", "confirmed": False})
    assert r_false["deleted"] is False
    assert r_false["needs_confirm"] is True
    assert delete_calls == 0

    r_true = worker._handle_gcal_delete({"event_id": "ev99", "confirmed": True})
    assert r_true["deleted"] is True
    assert delete_calls == 1

    # YouTube search must enforce 5 MB streaming body cap
    with pytest.raises(web_tools.ResponseTooLargeError):
        youtube.search("huge payload", limit=3, http_client=mock_client)
