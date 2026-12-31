"""Google Docs and Drive REST API client using DPAPI OAuth2 vault and httpx."""

from __future__ import annotations

from typing import Any

import httpx

from workers.web_oauth.oauth_dpapi import OAuthReconnectRequired, OAuthVault

DEFAULT_GDOCS_BASE_URL = "https://docs.googleapis.com/v1"
DEFAULT_GDRIVE_BASE_URL = "https://www.googleapis.com/drive/v3"
DEFAULT_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def _extract_doc_text(doc_json: dict[str, Any]) -> str:
    chunks: list[str] = []
    body = doc_json.get("body") or {}
    for elem in body.get("content", []):
        para = elem.get("paragraph")
        if para:
            line_parts: list[str] = []
            for p_elem in para.get("elements", []):
                tr = p_elem.get("textRun")
                if tr and "content" in tr:
                    line_parts.append(str(tr["content"]))
            if line_parts:
                chunks.append("".join(line_parts))
        table = elem.get("table")
        if table:
            for row in table.get("tableRows", []):
                cells_txt: list[str] = []
                for cell in row.get("tableCells", []):
                    cell_parts: list[str] = []
                    for c_elem in cell.get("content", []):
                        c_para = c_elem.get("paragraph")
                        if c_para:
                            for p_elem in c_para.get("elements", []):
                                tr = p_elem.get("textRun")
                                if tr and "content" in tr:
                                    cell_parts.append(str(tr["content"]).strip())
                    cells_txt.append(" ".join(p for p in cell_parts if p))
                if any(cells_txt):
                    chunks.append(" | ".join(cells_txt) + "\n")
    return "".join(chunks).strip()


class GoogleDocsClient:
    """Zero-LLM Google Docs & Drive CRUD client."""

    def __init__(
        self,
        vault: OAuthVault,
        *,
        provider: str = "google",
        docs_base_url: str = DEFAULT_GDOCS_BASE_URL,
        drive_base_url: str = DEFAULT_GDRIVE_BASE_URL,
        token_url: str = DEFAULT_GOOGLE_TOKEN_URL,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.vault = vault
        self.provider = provider
        self.docs_base_url = docs_base_url.rstrip("/")
        self.drive_base_url = drive_base_url.rstrip("/")
        self.token_url = token_url
        self._http_client = http_client

    def _resolve_provider(self) -> str:
        if self.vault.get_token(self.provider) is not None:
            return self.provider
        if self.provider == "google" and self.vault.get_token("google_docs") is not None:
            return "google_docs"
        return self.provider

    def _request(
        self,
        method: str,
        url: str,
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
                raise OAuthReconnectRequired(prov, "Google Docs returned HTTP 401 after refresh")
            if resp.status_code >= 400:
                raise RuntimeError(f"Google Docs HTTP {resp.status_code}: {resp.text[:300]}")
            return dict(resp.json()) if resp.content else {}
        finally:
            if own_client:
                client.close()

    def search(self, query: str, *, max_results: int = 10) -> dict[str, Any]:
        clean = (query or "").strip().replace("'", "\\'")
        q_filter = "mimeType='application/vnd.google-apps.document' and trashed=false"
        if clean:
            q_filter = f"{q_filter} and name contains '{clean}'"
        data = self._request(
            "GET",
            f"{self.drive_base_url}/files",
            params={
                "q": q_filter,
                "pageSize": max(1, min(50, int(max_results))),
                "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
            },
        )
        files = data.get("files", [])
        docs = [
            {
                "id": f.get("id", ""),
                "title": f.get("name", ""),
                "modified_time": f.get("modifiedTime", ""),
                "url": f.get("webViewLink", f"https://docs.google.com/document/d/{f.get('id', '')}/edit"),
            }
            for f in files
        ]
        return {"query": query, "count": len(docs), "docs": docs}

    def read(self, doc_id: str) -> dict[str, Any]:
        if not doc_id:
            raise ValueError("doc_id is required")
        data = self._request("GET", f"{self.docs_base_url}/documents/{doc_id}")
        text = _extract_doc_text(data)
        return {
            "doc_id": data.get("documentId", doc_id),
            "title": data.get("title", ""),
            "revision_id": data.get("revisionId", ""),
            "text": text,
            "url": f"https://docs.google.com/document/d/{data.get('documentId', doc_id)}/edit",
        }

    def append(self, doc_id: str, text: str) -> dict[str, Any]:
        if not doc_id:
            raise ValueError("doc_id is required")
        if text is None or text == "":
            raise ValueError("text must not be empty")
        payload = {
            "requests": [
                {
                    "insertText": {
                        "endOfSegmentLocation": {"segmentId": ""},
                        "text": text,
                    }
                }
            ]
        }
        resp = self._request(
            "POST",
            f"{self.docs_base_url}/documents/{doc_id}:batchUpdate",
            json_body=payload,
        )
        return {
            "appended": True,
            "doc_id": resp.get("documentId", doc_id),
            "replies": resp.get("replies", []),
        }

    def create(self, title: str, content: str = "") -> dict[str, Any]:
        if not title or not title.strip():
            raise ValueError("title must not be empty")
        created = self._request(
            "POST",
            f"{self.docs_base_url}/documents",
            json_body={"title": title.strip()},
        )
        doc_id = created.get("documentId", "")
        if content:
            self.append(doc_id, content)
        return {
            "created": True,
            "doc_id": doc_id,
            "title": created.get("title", title.strip()),
            "url": f"https://docs.google.com/document/d/{doc_id}/edit",
        }
