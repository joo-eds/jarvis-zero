"""Spotify Web API OAuth2 client using DPAPI OAuth2 vault and httpx."""

from __future__ import annotations

from typing import Any

import httpx

from workers.web_oauth.oauth_dpapi import OAuthReconnectRequired, OAuthVault

DEFAULT_SPOTIFY_BASE_URL = "https://api.spotify.com/v1"
DEFAULT_SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"


class SpotifyClient:
    """Zero-LLM Spotify Web API playback & search client."""

    def __init__(
        self,
        vault: OAuthVault,
        *,
        provider: str = "spotify",
        base_url: str = DEFAULT_SPOTIFY_BASE_URL,
        token_url: str = DEFAULT_SPOTIFY_TOKEN_URL,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.vault = vault
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.token_url = token_url
        self._http_client = http_client

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        token = self.vault.get_valid_access_token(
            self.provider,
            token_url=self.token_url,
            http_client=self._http_client,
        )

        own_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=10.0)
        url = f"{self.base_url}{path}"
        try:
            resp = client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 401:
                token = self.vault.get_valid_access_token(
                    self.provider,
                    token_url=self.token_url,
                    http_client=client,
                    force_refresh=True,
                )
                resp = client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {token}"},
                )
            if resp.status_code == 401:
                raise OAuthReconnectRequired(self.provider, "Spotify returned HTTP 401 after refresh")
            if resp.status_code >= 400:
                raise RuntimeError(f"Spotify HTTP {resp.status_code}: {resp.text[:300]}")
            if resp.status_code == 204 or not resp.content:
                return resp.status_code, {}
            return resp.status_code, dict(resp.json())
        finally:
            if own_client:
                client.close()

    def search(self, query: str, *, limit: int = 5, item_type: str = "track") -> dict[str, Any]:
        clean = (query or "").strip()
        if not clean:
            raise ValueError("Spotify search query must not be empty")
        cap = max(1, min(20, int(limit)))
        _status, data = self._request(
            "GET",
            "/search",
            params={"q": clean, "type": item_type, "limit": cap},
        )
        tracks_raw = (data.get("tracks") or {}).get("items", [])
        results: list[dict[str, Any]] = []
        for idx, tr in enumerate(tracks_raw, start=1):
            artists = ", ".join(a.get("name", "") for a in tr.get("artists", []) if a.get("name"))
            album = tr.get("album") or {}
            images = album.get("images") or []
            art = images[0].get("url", "") if images else ""
            results.append(
                {
                    "index": idx,
                    "id": tr.get("id", ""),
                    "name": tr.get("name", ""),
                    "artists": artists,
                    "album": album.get("name", ""),
                    "uri": tr.get("uri", ""),
                    "duration_ms": int(tr.get("duration_ms", 0) or 0),
                    "album_art_url": art,
                    "external_url": (tr.get("external_urls") or {}).get("spotify", ""),
                }
            )
        return {"query": clean, "count": len(results), "tracks": results}

    def play(
        self,
        *,
        uri: str | None = None,
        query: str | None = None,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        target_uri = uri
        selected_track: dict[str, Any] | None = None
        if not target_uri and query:
            found = self.search(query, limit=1)
            if not found["tracks"]:
                return {"playing": False, "error": f"No Spotify tracks found for '{query}'"}
            selected_track = found["tracks"][0]
            target_uri = selected_track["uri"]

        params = {"device_id": device_id} if device_id else None
        body: dict[str, Any] | None = None
        if target_uri:
            if any(k in target_uri for k in (":album:", ":playlist:", ":artist:")):
                body = {"context_uri": target_uri}
            else:
                body = {"uris": [target_uri]}
        self._request("PUT", "/me/player/play", params=params, json_body=body)
        return {"playing": True, "uri": target_uri, "track": selected_track}

    def pause(self, *, device_id: str | None = None) -> dict[str, Any]:
        params = {"device_id": device_id} if device_id else None
        self._request("PUT", "/me/player/pause", params=params)
        return {"paused": True}

    def next(self, *, device_id: str | None = None) -> dict[str, Any]:
        params = {"device_id": device_id} if device_id else None
        self._request("POST", "/me/player/next", params=params)
        return {"skipped": "next"}

    def previous(self, *, device_id: str | None = None) -> dict[str, Any]:
        params = {"device_id": device_id} if device_id else None
        self._request("POST", "/me/player/previous", params=params)
        return {"skipped": "previous"}

    def volume(self, percent: int, *, device_id: str | None = None) -> dict[str, Any]:
        clamped = max(0, min(100, int(percent)))
        params: dict[str, Any] = {"volume_percent": clamped}
        if device_id:
            params["device_id"] = device_id
        self._request("PUT", "/me/player/volume", params=params)
        return {"volume_percent": clamped}

    def now_playing(self) -> dict[str, Any]:
        status, data = self._request("GET", "/me/player/currently-playing")
        if status == 204 or not data or not data.get("item"):
            return {
                "playing": False,
                "is_playing": False,
                "track": None,
                "artist": None,
                "album": None,
                "uri": None,
                "progress_ms": 0,
                "duration_ms": 0,
                "album_art_url": "",
                "external_url": "",
            }
        item = data["item"]
        artists = ", ".join(a.get("name", "") for a in item.get("artists", []) if a.get("name"))
        album = item.get("album") or {}
        images = album.get("images") or []
        return {
            "playing": True,
            "is_playing": bool(data.get("is_playing", False)),
            "track": item.get("name", ""),
            "artist": artists,
            "album": album.get("name", ""),
            "uri": item.get("uri", ""),
            "progress_ms": int(data.get("progress_ms", 0) or 0),
            "duration_ms": int(item.get("duration_ms", 0) or 0),
            "album_art_url": images[0].get("url", "") if images else "",
            "external_url": (item.get("external_urls") or {}).get("spotify", ""),
        }
