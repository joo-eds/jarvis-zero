"""Executable web_oauth sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

import httpx

from workers.common.db_schema import init_jarvis_db
from workers.common.paths import JarvisPaths, resolve_paths
from workers.common.rpc import JsonRpcServer, RpcError, log_stderr
from workers.web_oauth import web_tools, youtube
from workers.web_oauth.google_calendar import DEFAULT_GCAL_BASE_URL, DEFAULT_GOOGLE_TOKEN_URL, GoogleCalendarClient
from workers.web_oauth.google_docs import DEFAULT_GDOCS_BASE_URL, DEFAULT_GDRIVE_BASE_URL, GoogleDocsClient
from workers.web_oauth.oauth_dpapi import OAuthReconnectRequired, OAuthVault
from workers.web_oauth.spotify import DEFAULT_SPOTIFY_BASE_URL, DEFAULT_SPOTIFY_TOKEN_URL, SpotifyClient


class WebOAuthWorker:
    """Isolated web tools, OAuth2 DPAPI vault, GCal, GDocs, Spotify, and YouTube worker."""

    def __init__(
        self,
        *,
        paths: JarvisPaths | None = None,
        http_client: httpx.Client | None = None,
        gcal_base_url: str = DEFAULT_GCAL_BASE_URL,
        gdocs_base_url: str = DEFAULT_GDOCS_BASE_URL,
        gdrive_base_url: str = DEFAULT_GDRIVE_BASE_URL,
        spotify_base_url: str = DEFAULT_SPOTIFY_BASE_URL,
        youtube_base_url: str = "https://www.youtube.com",
        google_token_url: str = DEFAULT_GOOGLE_TOKEN_URL,
        spotify_token_url: str = DEFAULT_SPOTIFY_TOKEN_URL,
        dns_resolver: Callable[[str, int], str | None] | None = None,
        ssl_probe: Callable[[str, int], tuple[str | None, int | None]] | None = None,
        monitor_poll_s: float = 60.0,
    ) -> None:
        self.paths = paths or resolve_paths()
        init_jarvis_db(self.paths.jarvis_db)
        self.rpc = JsonRpcServer(worker_name="web_oauth")
        self.http_client = http_client
        self.youtube_base_url = youtube_base_url
        self.dns_resolver = dns_resolver
        self.ssl_probe = ssl_probe
        self.monitor_poll_s = max(1.0, float(monitor_poll_s))

        self.vault = OAuthVault(self.paths.oauth_vault)
        self.gcal = GoogleCalendarClient(
            self.vault,
            base_url=gcal_base_url,
            token_url=google_token_url,
            http_client=http_client,
        )
        self.gdocs = GoogleDocsClient(
            self.vault,
            docs_base_url=gdocs_base_url,
            drive_base_url=gdrive_base_url,
            token_url=google_token_url,
            http_client=http_client,
        )
        self.spotify = SpotifyClient(
            self.vault,
            base_url=spotify_base_url,
            token_url=spotify_token_url,
            http_client=http_client,
        )
        self._monitor_thread: threading.Thread | None = None
        self._register_handlers()

    def _wrap_oauth(self, fn: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
        def _wrapped(params: dict[str, Any]) -> Any:
            try:
                return fn(params)
            except OAuthReconnectRequired as exc:
                raise RpcError(
                    -32010,
                    str(exc),
                    data={"reconnect_required": True, "provider": exc.provider, "reason": exc.reason},
                ) from exc

        return _wrapped

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("shutdown", self._handle_shutdown)

        self.rpc.register("oauth.status", self._handle_oauth_status)
        self.rpc.register("oauth.list", self._handle_oauth_status)
        self.rpc.register("oauth.set_token", self._handle_oauth_set_token)
        self.rpc.register("oauth.delete_token", self._handle_oauth_delete_token)

        self.rpc.register("web.check_status", self._handle_web_check_status)
        self.rpc.register("web.monitor_add", self._handle_web_monitor_add)
        self.rpc.register("web.monitor_list", self._handle_web_monitor_list)
        self.rpc.register("web.monitor_remove", self._handle_web_monitor_remove)
        self.rpc.register("web.monitor_check_all", self._handle_web_monitor_check_all)
        self.rpc.register("web.fetch_extract", self._handle_web_fetch_extract)
        self.rpc.register("web.search", self._handle_web_search)
        self.rpc.register("web.weather", self._handle_web_weather)

        self.rpc.register("gcal.list_events", self._wrap_oauth(self._handle_gcal_list))
        self.rpc.register("gcal.create_event", self._wrap_oauth(self._handle_gcal_create))
        self.rpc.register("gcal.update_event", self._wrap_oauth(self._handle_gcal_update))
        self.rpc.register("gcal.delete_event", self._wrap_oauth(self._handle_gcal_delete))

        self.rpc.register("gdocs.search", self._wrap_oauth(self._handle_gdocs_search))
        self.rpc.register("gdocs.read", self._wrap_oauth(self._handle_gdocs_read))
        self.rpc.register("gdocs.append", self._wrap_oauth(self._handle_gdocs_append))
        self.rpc.register("gdocs.create", self._wrap_oauth(self._handle_gdocs_create))

        self.rpc.register("spotify.search", self._wrap_oauth(self._handle_spotify_search))
        self.rpc.register("spotify.play", self._wrap_oauth(self._handle_spotify_play))
        self.rpc.register("spotify.pause", self._wrap_oauth(self._handle_spotify_pause))
        self.rpc.register("spotify.next", self._wrap_oauth(self._handle_spotify_next))
        self.rpc.register("spotify.previous", self._wrap_oauth(self._handle_spotify_previous))
        self.rpc.register("spotify.volume", self._wrap_oauth(self._handle_spotify_volume))
        self.rpc.register("spotify.now_playing", self._wrap_oauth(self._handle_spotify_now_playing))

        self.rpc.register("youtube.search", self._handle_youtube_search)
        self.rpc.register("youtube.get_stream", self._handle_youtube_get_stream)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "web_oauth",
            "vault_exists": self.paths.oauth_vault.exists(),
            "timestamp": time.time(),
        }

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.rpc.request_stop()
        return {"bye": True}

    def _handle_oauth_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "vault_path": str(self.paths.oauth_vault),
            "providers": self.vault.list_providers(),
        }

    def _handle_oauth_set_token(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider", "")).strip()
        token_data = params.get("token_data")
        if not provider or not isinstance(token_data, dict):
            raise RpcError(-32602, "provider and token_data object are required")
        entry = self.vault.set_token(provider, token_data)
        return {"saved": True, "provider": provider, "expires_at": entry.get("expires_at")}

    def _handle_oauth_delete_token(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider", "")).strip()
        if not provider:
            raise RpcError(-32602, "provider is required")
        return {"deleted": self.vault.delete_token(provider), "provider": provider}

    def _handle_web_check_status(self, params: dict[str, Any]) -> dict[str, Any]:
        url = str(params.get("url", ""))
        return web_tools.check_status(
            url,
            client=self.http_client,
            dns_resolver=self.dns_resolver,
            ssl_probe=self.ssl_probe,
        )

    def _handle_web_monitor_add(self, params: dict[str, Any]) -> dict[str, Any]:
        return web_tools.monitor_add(
            self.paths.jarvis_db,
            str(params.get("url", "")),
            label=str(params.get("label", "")),
            interval_s=int(params.get("interval_s", 300)),
        )

    def _handle_web_monitor_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        monitors = web_tools.monitor_list(self.paths.jarvis_db)
        return {"monitors": monitors, "count": len(monitors)}

    def _handle_web_monitor_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        mid = params.get("monitor_id")
        url = params.get("url")
        return web_tools.monitor_remove(
            self.paths.jarvis_db,
            monitor_id=int(mid) if mid is not None else None,
            url=str(url) if url is not None else None,
        )

    def _handle_web_monitor_check_all(self, _params: dict[str, Any]) -> dict[str, Any]:
        return web_tools.monitor_check_all(
            self.paths.jarvis_db,
            client=self.http_client,
            notify_fn=self.rpc.notify,
            dns_resolver=self.dns_resolver,
            ssl_probe=self.ssl_probe,
        )

    def _handle_web_fetch_extract(self, params: dict[str, Any]) -> dict[str, Any]:
        return web_tools.fetch_extract(
            str(params.get("url", "")),
            export_format=params.get("export_format"),
            save_to_vault=bool(params.get("save_to_vault", False)),
            vault_exports_dir=self.paths.vault_dir / "exports",
            client=self.http_client,
        )

    def _handle_web_search(self, params: dict[str, Any]) -> dict[str, Any]:
        cards = web_tools.search(
            str(params.get("query", "")),
            limit=int(params.get("limit", 5)),
            provider=str(params.get("provider", "ddg")),
            searxng_url=params.get("searxng_url"),
            gcse_key=params.get("gcse_key"),
            gcse_cx=params.get("gcse_cx"),
            client=self.http_client,
        )
        return {"query": params.get("query", ""), "count": len(cards), "cards": cards}

    def _handle_web_weather(self, params: dict[str, Any]) -> dict[str, Any]:
        return web_tools.get_weather(str(params.get("city", "")), client=self.http_client)

    def _handle_gcal_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gcal.list_events(
            calendar_id=str(params.get("calendar_id", "primary")),
            time_min=params.get("time_min"),
            time_max=params.get("time_max"),
            max_results=int(params.get("max_results", 10)),
        )

    def _handle_gcal_create(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gcal.create_event(
            summary=str(params.get("summary", "")),
            start=params["start"],
            end=params["end"],
            description=str(params.get("description", "")),
            location=str(params.get("location", "")),
            calendar_id=str(params.get("calendar_id", "primary")),
        )

    def _handle_gcal_update(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gcal.update_event(
            event_id=str(params.get("event_id", "")),
            summary=params.get("summary"),
            start=params.get("start"),
            end=params.get("end"),
            description=params.get("description"),
            location=params.get("location"),
            calendar_id=str(params.get("calendar_id", "primary")),
        )

    def _handle_gcal_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        if not bool(params.get("confirmed", False)):
            return {
                "deleted": False,
                "needs_confirm": True,
                "event_id": params.get("event_id"),
                "message": "Confirmation required to delete Google Calendar event",
            }
        return self.gcal.delete_event(
            event_id=str(params.get("event_id", "")),
            calendar_id=str(params.get("calendar_id", "primary")),
        )

    def _handle_gdocs_search(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gdocs.search(
            str(params.get("query", "")),
            max_results=int(params.get("max_results", 10)),
        )

    def _handle_gdocs_read(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gdocs.read(str(params.get("doc_id", "")))

    def _handle_gdocs_append(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gdocs.append(str(params.get("doc_id", "")), str(params.get("text", "")))

    def _handle_gdocs_create(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.gdocs.create(
            str(params.get("title", "")),
            content=str(params.get("content", "")),
        )

    def _handle_spotify_search(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.search(
            str(params.get("query", "")),
            limit=int(params.get("limit", 5)),
            item_type=str(params.get("type", "track")),
        )

    def _handle_spotify_play(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.play(
            uri=params.get("uri"),
            query=params.get("query"),
            device_id=params.get("device_id"),
        )

    def _handle_spotify_pause(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.pause(device_id=params.get("device_id"))

    def _handle_spotify_next(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.next(device_id=params.get("device_id"))

    def _handle_spotify_previous(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.previous(device_id=params.get("device_id"))

    def _handle_spotify_volume(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.volume(
            int(params.get("percent", 50)),
            device_id=params.get("device_id"),
        )

    def _handle_spotify_now_playing(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.now_playing()

    def _handle_youtube_search(self, params: dict[str, Any]) -> dict[str, Any]:
        cards = youtube.search(
            str(params.get("query", "")),
            limit=int(params.get("limit", 3)),
            http_client=self.http_client,
            base_url=self.youtube_base_url,
        )
        return {"query": params.get("query", ""), "count": len(cards), "cards": cards}

    def _handle_web_weather(self, params: dict[str, Any]) -> dict[str, Any]:
        return web_tools.get_weather(str(params.get("city", "")), client=self.http_client)

    def _handle_youtube_get_stream(self, params: dict[str, Any]) -> dict[str, Any]:
        return youtube.get_stream(
            str(params.get("url", "")),
            audio_only=bool(params.get("audio_only", True)),
        )

    def _monitor_loop(self) -> None:
        while not self.rpc.stop_event.wait(timeout=self.monitor_poll_s):
            try:
                monitors = web_tools.monitor_list(self.paths.jarvis_db)
                if monitors:
                    web_tools.monitor_check_all(
                        self.paths.jarvis_db,
                        client=self.http_client,
                        notify_fn=self.rpc.notify,
                        dns_resolver=self.dns_resolver,
                        ssl_probe=self.ssl_probe,
                    )
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Monitor poll error: {exc}", worker="web_oauth")

    def run(self) -> None:
        if os.environ.get("JARVIS_WEB_MONITOR_POLL", "1") != "0":
            self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
            self._monitor_thread.start()
        try:
            self.rpc.serve_forever()
        finally:
            self.rpc.request_stop()
            if self._monitor_thread is not None:
                self._monitor_thread.join(timeout=0.08)
            log_stderr("Worker shut down cleanly", worker="web_oauth")


def main() -> None:
    worker = WebOAuthWorker()
    worker.run()


if __name__ == "__main__":
    main()
