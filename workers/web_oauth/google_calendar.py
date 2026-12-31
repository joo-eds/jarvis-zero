"""Google Calendar REST API v3 client using DPAPI OAuth2 vault and httpx."""

from __future__ import annotations

from typing import Any

import httpx

from workers.web_oauth.oauth_dpapi import OAuthReconnectRequired, OAuthVault

DEFAULT_GCAL_BASE_URL = "https://www.googleapis.com/calendar/v3"
DEFAULT_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def _format_event_time(value: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    raw = str(value).strip()
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        return {"date": raw}
    return {"dateTime": raw}


class GoogleCalendarClient:
    """Zero-LLM Google Calendar API v3 CRUD client."""

    def __init__(
        self,
        vault: OAuthVault,
        *,
        provider: str = "google",
        base_url: str = DEFAULT_GCAL_BASE_URL,
        token_url: str = DEFAULT_GOOGLE_TOKEN_URL,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.vault = vault
        self.provider = provider
        self.base_url = base_url.rstrip("/")
        self.token_url = token_url
        self._http_client = http_client

    def _resolve_provider(self) -> str:
        if self.vault.get_token(self.provider) is not None:
            return self.provider
        if self.provider == "google" and self.vault.get_token("google_calendar") is not None:
            return "google_calendar"
        return self.provider

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        prov = self._resolve_provider()
        token = self.vault.get_valid_access_token(
            prov,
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
                    prov,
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
                raise OAuthReconnectRequired(prov, "Google Calendar returned HTTP 401 after refresh")
            if resp.status_code >= 400:
                raise RuntimeError(f"Google Calendar HTTP {resp.status_code}: {resp.text[:300]}")
            if resp.status_code == 204 or not resp.content:
                return {}
            return dict(resp.json())
        finally:
            if own_client:
                client.close()

    def list_events(
        self,
        *,
        calendar_id: str = "primary",
        time_min: str | None = None,
        time_max: str | None = None,
        max_results: int = 10,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": max(1, min(100, int(max_results))),
        }
        if time_min:
            params["timeMin"] = time_min
        if time_max:
            params["timeMax"] = time_max
        data = self._request("GET", f"/calendars/{calendar_id}/events", params=params)
        items = data.get("items", [])
        events = [
            {
                "id": ev.get("id", ""),
                "summary": ev.get("summary", "(No title)"),
                "start": ev.get("start", {}),
                "end": ev.get("end", {}),
                "description": ev.get("description", ""),
                "location": ev.get("location", ""),
                "html_link": ev.get("htmlLink", ""),
                "status": ev.get("status", "confirmed"),
            }
            for ev in items
        ]
        return {"calendar_id": calendar_id, "count": len(events), "events": events}

    def create_event(
        self,
        *,
        summary: str,
        start: str | dict[str, Any],
        end: str | dict[str, Any],
        description: str = "",
        location: str = "",
        calendar_id: str = "primary",
    ) -> dict[str, Any]:
        if not summary or not summary.strip():
            raise ValueError("Event summary must not be empty")
        body: dict[str, Any] = {
            "summary": summary.strip(),
            "start": _format_event_time(start),
            "end": _format_event_time(end),
        }
        if description:
            body["description"] = description
        if location:
            body["location"] = location
        ev = self._request("POST", f"/calendars/{calendar_id}/events", json_body=body)
        return {
            "created": True,
            "id": ev.get("id", ""),
            "summary": ev.get("summary", body["summary"]),
            "start": ev.get("start", body["start"]),
            "end": ev.get("end", body["end"]),
            "html_link": ev.get("htmlLink", ""),
        }

    def update_event(
        self,
        *,
        event_id: str,
        summary: str | None = None,
        start: str | dict[str, Any] | None = None,
        end: str | dict[str, Any] | None = None,
        description: str | None = None,
        location: str | None = None,
        calendar_id: str = "primary",
    ) -> dict[str, Any]:
        if not event_id:
            raise ValueError("event_id is required")
        body: dict[str, Any] = {}
        if summary is not None:
            body["summary"] = summary
        if start is not None:
            body["start"] = _format_event_time(start)
        if end is not None:
            body["end"] = _format_event_time(end)
        if description is not None:
            body["description"] = description
        if location is not None:
            body["location"] = location
        ev = self._request("PATCH", f"/calendars/{calendar_id}/events/{event_id}", json_body=body)
        return {
            "updated": True,
            "id": ev.get("id", event_id),
            "summary": ev.get("summary", summary or ""),
            "start": ev.get("start", {}),
            "end": ev.get("end", {}),
            "html_link": ev.get("htmlLink", ""),
        }

    def delete_event(
        self,
        *,
        event_id: str,
        calendar_id: str = "primary",
    ) -> dict[str, Any]:
        if not event_id:
            raise ValueError("event_id is required")
        self._request("DELETE", f"/calendars/{calendar_id}/events/{event_id}")
        return {"deleted": True, "id": event_id, "calendar_id": calendar_id}
