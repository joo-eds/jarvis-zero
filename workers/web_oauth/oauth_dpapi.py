"""Local DPAPI-encrypted OAuth2 token vault and PKCE loopback flow helper."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import getpass
import hashlib
import http.server
import json
import os
import secrets
import socket
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import httpx

_HEADER_DPAPI = b"JVLT_DPAPI1\n"
_HEADER_FERNET = b"JVLT_FERN1\n"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class OAuthReconnectRequired(Exception):
    """Raised when OAuth2 credentials are missing, expired, or revoked."""

    def __init__(self, provider: str, reason: str = "Reconnect required") -> None:
        self.provider = provider
        self.reason = reason
        super().__init__(f"OAuth2 reconnect required for '{provider}': {reason}")


if sys.platform == "win32":

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_wchar_p,
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = ctypes.wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.POINTER(DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = ctypes.wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _bytes_to_blob(data: bytes) -> tuple[DATA_BLOB, Any]:
        if not data:
            buf = ctypes.create_string_buffer(1)
            return DATA_BLOB(0, ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
        buf = ctypes.create_string_buffer(data, len(data))
        return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def dpapi_encrypt(plaintext: bytes, entropy: bytes | None = None) -> bytes:
        in_blob, _in_buf = _bytes_to_blob(plaintext)
        out_blob = DATA_BLOB()
        entropy_ptr = None
        _ent_buf = None
        if entropy is not None:
            ent_blob, _ent_buf = _bytes_to_blob(entropy)
            entropy_ptr = ctypes.byref(ent_blob)

        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "JarvisZeroOAuthVault",
            entropy_ptr,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

    def dpapi_decrypt(ciphertext: bytes, entropy: bytes | None = None) -> bytes:
        in_blob, _in_buf = _bytes_to_blob(ciphertext)
        out_blob = DATA_BLOB()
        entropy_ptr = None
        _ent_buf = None
        if entropy is not None:
            ent_blob, _ent_buf = _bytes_to_blob(entropy)
            entropy_ptr = ctypes.byref(ent_blob)

        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            entropy_ptr,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))

else:

    def dpapi_encrypt(plaintext: bytes, entropy: bytes | None = None) -> bytes:
        raise RuntimeError("Windows DPAPI is only available on win32")

    def dpapi_decrypt(ciphertext: bytes, entropy: bytes | None = None) -> bytes:
        raise RuntimeError("Windows DPAPI is only available on win32")


def _default_machine_secret() -> bytes:
    override = os.environ.get("JARVIS_VAULT_SECRET")
    if override:
        return override.encode("utf-8")
    user = getpass.getuser()
    host = socket.gethostname()
    return f"jarvis-zero::{user}@{host}".encode("utf-8")


def _derive_fernet_key(secret: bytes, salt: bytes) -> bytes:
    derived = hashlib.pbkdf2_hmac("sha256", secret, salt, 200_000, dklen=32)
    return base64.urlsafe_b64encode(derived)


def fernet_encrypt(plaintext: bytes, secret: bytes | None = None) -> bytes:
    from cryptography.fernet import Fernet

    salt = secrets.token_bytes(16)
    key = _derive_fernet_key(secret or _default_machine_secret(), salt)
    token = Fernet(key).encrypt(plaintext)
    return salt + token


def fernet_decrypt(ciphertext: bytes, secret: bytes | None = None) -> bytes:
    from cryptography.fernet import Fernet

    if len(ciphertext) < 17:
        raise ValueError("Corrupted Fernet vault payload")
    salt = ciphertext[:16]
    token = ciphertext[16:]
    key = _derive_fernet_key(secret or _default_machine_secret(), salt)
    return Fernet(key).decrypt(token)


def protect_bytes(plaintext: bytes, *, force_fallback: bool = False) -> bytes:
    if sys.platform == "win32" and not force_fallback:
        return _HEADER_DPAPI + dpapi_encrypt(plaintext)
    return _HEADER_FERNET + fernet_encrypt(plaintext)


def unprotect_bytes(blob: bytes) -> bytes:
    if blob.startswith(_HEADER_DPAPI):
        return dpapi_decrypt(blob[len(_HEADER_DPAPI) :])
    if blob.startswith(_HEADER_FERNET):
        return fernet_decrypt(blob[len(_HEADER_FERNET) :])
    if sys.platform == "win32":
        return dpapi_decrypt(blob)
    raise ValueError("Unsupported vault header format")


class OAuthVault:
    """Thread-safe encrypted OAuth2 token bundle persisted at data/oauth.vault."""

    def __init__(self, vault_path: Path, *, force_fallback: bool = False) -> None:
        self.vault_path = Path(vault_path)
        self.force_fallback = force_fallback
        self._lock = threading.RLock()

    def load_bundle(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if not self.vault_path.exists():
                return {}
            raw = self.vault_path.read_bytes()
            if not raw:
                return {}
            try:
                decrypted = unprotect_bytes(raw)
                data = json.loads(decrypted.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise OAuthReconnectRequired("vault", f"Failed to decrypt oauth.vault: {exc}") from exc
            if not isinstance(data, dict):
                return {}
            return data

    def save_bundle(self, bundle: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            self.vault_path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(bundle, separators=(",", ":"), sort_keys=True).encode("utf-8")
            encrypted = protect_bytes(payload, force_fallback=self.force_fallback)
            tmp_path = self.vault_path.with_suffix(".vault.tmp")
            tmp_path.write_bytes(encrypted)
            tmp_path.replace(self.vault_path)

    def set_token(self, provider: str, token_data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            bundle = self.load_bundle()
            entry = dict(token_data)
            if "expires_in" in entry and "expires_at" not in entry:
                entry["expires_at"] = time.time() + float(entry["expires_in"])
            entry["updated_at"] = time.time()
            bundle[provider] = entry
            self.save_bundle(bundle)
            return entry

    def get_token(self, provider: str) -> dict[str, Any] | None:
        bundle = self.load_bundle()
        entry = bundle.get(provider)
        return dict(entry) if isinstance(entry, dict) else None

    def delete_token(self, provider: str) -> bool:
        with self._lock:
            bundle = self.load_bundle()
            if provider not in bundle:
                return False
            del bundle[provider]
            self.save_bundle(bundle)
            return True

    def list_providers(self) -> list[dict[str, Any]]:
        bundle = self.load_bundle()
        now = time.time()
        out: list[dict[str, Any]] = []
        for provider, data in sorted(bundle.items()):
            expires_at = float(data.get("expires_at", 0) or 0)
            out.append(
                {
                    "provider": provider,
                    "has_refresh_token": bool(data.get("refresh_token")),
                    "expires_at": expires_at if expires_at > 0 else None,
                    "expired": bool(expires_at and now >= expires_at),
                    "scope": data.get("scope", ""),
                }
            )
        return out

    def get_valid_access_token(
        self,
        provider: str,
        *,
        token_url: str | None = None,
        client_id: str | None = None,
        client_secret: str | None = None,
        http_client: httpx.Client | None = None,
        force_refresh: bool = False,
        skew_s: float = 60.0,
    ) -> str:
        entry = self.get_token(provider)
        if not entry or not entry.get("access_token"):
            raise OAuthReconnectRequired(provider, "No stored credentials")

        expires_at = entry.get("expires_at")
        is_expired = expires_at is not None and (time.time() + skew_s) >= float(expires_at)
        if not force_refresh and not is_expired:
            return str(entry["access_token"])

        refresh_token = entry.get("refresh_token")
        effective_token_url = token_url or entry.get("token_url")
        effective_client_id = client_id or entry.get("client_id")
        effective_client_secret = client_secret or entry.get("client_secret")

        if not refresh_token:
            raise OAuthReconnectRequired(provider, "Access token expired and no refresh_token is present")
        if not effective_token_url:
            raise OAuthReconnectRequired(provider, "Missing token_url for token refresh")

        form_data: dict[str, str] = {
            "grant_type": "refresh_token",
            "refresh_token": str(refresh_token),
        }
        if effective_client_id:
            form_data["client_id"] = str(effective_client_id)
        if effective_client_secret:
            form_data["client_secret"] = str(effective_client_secret)

        own_client = http_client is None
        client = http_client or httpx.Client(timeout=10.0)
        try:
            resp = client.post(effective_token_url, data=form_data)
        except httpx.HTTPError as exc:
            raise OAuthReconnectRequired(provider, f"Network error during token refresh: {exc}") from exc
        finally:
            if own_client:
                client.close()

        if resp.status_code >= 400:
            raise OAuthReconnectRequired(provider, f"Refresh failed with HTTP {resp.status_code}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise OAuthReconnectRequired(provider, "Invalid JSON in refresh response") from exc

        new_access = payload.get("access_token")
        if not new_access:
            raise OAuthReconnectRequired(provider, "Refresh response missing access_token")

        merged = dict(entry)
        merged["access_token"] = new_access
        if payload.get("refresh_token"):
            merged["refresh_token"] = payload["refresh_token"]
        if payload.get("expires_in") is not None:
            merged["expires_at"] = time.time() + float(payload["expires_in"])
        elif "expires_at" in merged:
            merged["expires_at"] = time.time() + 3600.0
        if payload.get("scope"):
            merged["scope"] = payload["scope"]
        if effective_token_url:
            merged["token_url"] = effective_token_url
        if effective_client_id:
            merged["client_id"] = effective_client_id
        self.set_token(provider, merged)
        return str(new_access)


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorize_url(
    auth_url: str,
    client_id: str,
    redirect_uri: str,
    scopes: list[str] | str,
    state: str,
    code_challenge: str,
    extra_params: dict[str, str] | None = None,
) -> str:
    scope_str = " ".join(scopes) if isinstance(scopes, (list, tuple)) else str(scopes)
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope_str,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if extra_params:
        params.update(extra_params)
    sep = "&" if "?" in auth_url else "?"
    return f"{auth_url}{sep}{urllib.parse.urlencode(params)}"


class LoopbackOAuthServer:
    """Ephemeral 127.0.0.1 HTTP server capturing OAuth2 authorization code callbacks."""

    def __init__(self, expected_state: str, callback_path: str = "/callback") -> None:
        self.expected_state = expected_state
        self.callback_path = callback_path
        self._event = threading.Event()
        self._result: dict[str, str] = {}
        self._error: str | None = None
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != parent.callback_path:
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                if "error" in qs:
                    parent._error = qs["error"][0]
                    body = b"<html><body><h3>OAuth2 authorization cancelled or failed.</h3></body></html>"
                    self.send_response(400)
                else:
                    code = qs.get("code", [""])[0]
                    state = qs.get("state", [""])[0]
                    if state != parent.expected_state:
                        parent._error = "state_mismatch"
                        body = b"<html><body><h3>Invalid OAuth2 state.</h3></body></html>"
                        self.send_response(400)
                    elif not code:
                        parent._error = "missing_code"
                        body = b"<html><body><h3>Missing authorization code.</h3></body></html>"
                        self.send_response(400)
                    else:
                        parent._result = {"code": code, "state": state}
                        body = b"<html><body><h3>JARVIS Zero OAuth2 connected. You may close this tab.</h3></body></html>"
                        self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                parent._event.set()

            def log_message(self, _format: str, *_args: Any) -> None:
                return

        self._server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}{self.callback_path}"

    def wait_for_callback(self, timeout_s: float = 120.0) -> dict[str, str]:
        if not self._event.wait(timeout=timeout_s):
            raise TimeoutError("Timed out waiting for OAuth2 loopback callback")
        if self._error:
            raise OAuthReconnectRequired("oauth", f"Authorization failed: {self._error}")
        return dict(self._result)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=1.0)


def exchange_auth_code(
    *,
    token_url: str,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    client_secret: str | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    data: dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    if client_secret:
        data["client_secret"] = client_secret

    own_client = http_client is None
    client = http_client or httpx.Client(timeout=10.0)
    try:
        resp = client.post(token_url, data=data)
    finally:
        if own_client:
            client.close()

    if resp.status_code >= 400:
        raise OAuthReconnectRequired("oauth", f"Token exchange failed with HTTP {resp.status_code}")
    payload = resp.json()
    if "access_token" not in payload:
        raise OAuthReconnectRequired("oauth", "Token exchange response missing access_token")
    payload["token_url"] = token_url
    payload["client_id"] = client_id
    if client_secret:
        payload["client_secret"] = client_secret
    return payload


def run_pkce_loopback_flow(
    *,
    vault: OAuthVault,
    provider: str,
    auth_url: str,
    token_url: str,
    client_id: str,
    scopes: list[str] | str,
    client_secret: str | None = None,
    open_browser_fn: Callable[[str], None] | None = None,
    http_client: httpx.Client | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    state = secrets.token_urlsafe(24)
    verifier, challenge = generate_pkce_pair()
    server = LoopbackOAuthServer(expected_state=state)
    try:
        url = build_authorize_url(
            auth_url=auth_url,
            client_id=client_id,
            redirect_uri=server.redirect_uri,
            scopes=scopes,
            state=state,
            code_challenge=challenge,
        )
        if open_browser_fn is not None:
            open_browser_fn(url)
        cb = server.wait_for_callback(timeout_s=timeout_s)
        token_data = exchange_auth_code(
            token_url=token_url,
            client_id=client_id,
            code=cb["code"],
            redirect_uri=server.redirect_uri,
            code_verifier=verifier,
            client_secret=client_secret,
            http_client=http_client,
        )
        return vault.set_token(provider, token_data)
    finally:
        server.close()
