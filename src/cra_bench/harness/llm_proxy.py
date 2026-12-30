"""Minimal local HTTP key-isolation proxy for sandboxed LLM execution.

Runs on the host side (127.0.0.1:0) and issues a per-run ephemeral bearer token.
Sandboxed agents only receive the loopback URL and ephemeral token in their
isolated `models.json` / `auth.json`. The real upstream URL and API key never
enter the sandbox filesystem or child process environment.
"""

from __future__ import annotations

import hmac
import http.client
import http.server
import json
import posixpath
import secrets
import socket
import ssl
import threading
from typing import Any
from urllib.parse import unquote, urlsplit

_ALLOWED_INFERENCE_PATHS: frozenset[str] = frozenset(
    {
        "/v1/chat/completions",
        "/chat/completions",
        "/v1/responses",
        "/responses",
    }
)

_PLACEHOLDER_KEY_MARKERS: tuple[str, ...] = (
    "replace-with-",
    "your-",
    "your_",
    "dummy",
    "placeholder",
    "example",
    "test-key",
    "fake-key",
)


def _is_placeholder_host(host: str | None) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    return (
        h in ("example.com", "example.org", "example.net")
        or h.endswith((".example.com", ".example.org", ".example.net", ".example", ".invalid"))
    )


def _is_real_api_key(api_key: str) -> bool:
    k = (api_key or "").strip()
    if not k:
        return False
    low = k.lower()
    if low in ("none", "null", "empty", "unset", "changeme", "xxx"):
        return False
    return not any(marker in low for marker in _PLACEHOLDER_KEY_MARKERS)


def _is_allowed_inference_path(incoming_path: str) -> bool:
    split_in = urlsplit(incoming_path)
    raw_path = split_in.path or ""
    decoded = unquote(raw_path)
    if (
        not raw_path.startswith("/")
        or ".." in raw_path
        or ".." in decoded
        or "\\" in raw_path
        or "\\" in decoded
        or "//" in raw_path
        or "//" in decoded
    ):
        return False
    normalized = posixpath.normpath(decoded)
    return normalized in _ALLOWED_INFERENCE_PATHS

_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)


def _join_upstream_path(base_path: str, incoming_path: str) -> str:
    """Join an incoming proxy path (e.g. `/v1/chat/completions`) onto the upstream base path."""
    split_in = urlsplit(incoming_path)
    rel_path = split_in.path or "/"
    if rel_path == "/v1":
        rel_path = ""
    elif rel_path.startswith("/v1/"):
        rel_path = rel_path[3:]

    clean_base = base_path.rstrip("/")
    if not rel_path:
        joined = clean_base or "/"
    elif rel_path.startswith("/"):
        joined = f"{clean_base}{rel_path}"
    else:
        joined = f"{clean_base}/{rel_path}"

    if split_in.query:
        return f"{joined}?{split_in.query}"
    return joined


def _read_request_body(handler: http.server.BaseHTTPRequestHandler) -> bytes:
    """Read HTTP request body supporting both Content-Length and Transfer-Encoding: chunked."""
    te = (handler.headers.get("Transfer-Encoding") or "").lower()
    if "chunked" in te:
        chunks: list[bytes] = []
        while True:
            size_line = handler.rfile.readline()
            if not size_line:
                break
            size_str = size_line.split(b";", 1)[0].strip()
            if not size_str:
                continue
            chunk_len = int(size_str, 16)
            if chunk_len == 0:
                while True:
                    trailer = handler.rfile.readline()
                    if not trailer or trailer in (b"\r\n", b"\n"):
                        break
                break
            data = handler.rfile.read(chunk_len)
            chunks.append(data)
            handler.rfile.read(2)  # trailing CRLF
        return b"".join(chunks)

    raw_len = handler.headers.get("Content-Length")
    if not raw_len:
        return b""
    try:
        length = int(raw_len)
    except ValueError:
        return b""
    return handler.rfile.read(max(0, length)) if length > 0 else b""


class _ThreadingLoopbackServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class LocalLLMProxy:
    """Host-side loopback reverse proxy that isolates real LLM API credentials from sandboxes."""

    def __init__(
        self,
        upstream_base_url: str,
        upstream_api_key: str,
        *,
        extra_headers: dict[str, str] | None = None,
        timeout_s: float = 120.0,
    ) -> None:
        parsed = urlsplit(upstream_base_url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(
                f"upstream_base_url must be a valid http(s) URL (got scheme={parsed.scheme!r})"
            )
        if _is_placeholder_host(parsed.hostname) and _is_real_api_key(upstream_api_key):
            raise ValueError(
                f"Refusing to send a real API key to placeholder LLM host {parsed.hostname!r}"
            )
        self._upstream_scheme = parsed.scheme
        self._upstream_host = parsed.hostname
        self._upstream_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._upstream_base_path = parsed.path or ""
        self._upstream_api_key = upstream_api_key
        self._extra_headers = dict(extra_headers or {})
        self._timeout_s = float(timeout_s)

        self.session_token: str = secrets.token_urlsafe(24)
        self.port: int = 0
        self.request_count: int = 0

        self._lock = threading.Lock()
        self._server: _ThreadingLoopbackServer | None = None
        self._thread: threading.Thread | None = None
        self._ssl_ctx = ssl.create_default_context() if self._upstream_scheme == "https" else None

    @property
    def local_base_url(self) -> str:
        if self.port <= 0:
            raise RuntimeError("LocalLLMProxy is not started; call start() first.")
        return f"http://127.0.0.1:{self.port}/v1"

    def _validate_bearer(self, auth_header: str | None) -> bool:
        if not auth_header:
            return False
        parts = auth_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return hmac.compare_digest(parts[1].strip(), self.session_token)

    def _open_upstream_connection(self) -> http.client.HTTPConnection:
        if self._upstream_scheme == "https":
            return http.client.HTTPSConnection(
                self._upstream_host,
                self._upstream_port,
                timeout=self._timeout_s,
                context=self._ssl_ctx,
            )
        return http.client.HTTPConnection(
            self._upstream_host,
            self._upstream_port,
            timeout=self._timeout_s,
        )

    def _make_handler_class(self) -> type[http.server.BaseHTTPRequestHandler]:
        proxy = self

        class _ProxyHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _format: str, *_args: Any) -> None:
                # Suppress default stderr logs so tokens/paths are never printed.
                return

            def _send_json_error(self, status: int, message: str, err_type: str) -> None:
                body = json.dumps({"error": {"message": message, "type": err_type}}).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def _reject_method(self) -> None:
                self._send_json_error(
                    405,
                    "Only POST inference requests are permitted by LocalLLMProxy.",
                    "method_not_allowed",
                )

            def _forward(self) -> None:
                if not proxy._validate_bearer(self.headers.get("Authorization")):
                    self._send_json_error(
                        401, "Invalid or missing proxy session token.", "authentication_error"
                    )
                    return

                if not _is_allowed_inference_path(self.path):
                    self._send_json_error(
                        403,
                        "Requested path is not permitted by LocalLLMProxy.",
                        "forbidden_path",
                    )
                    return

                body = _read_request_body(self)
                upstream_path = _join_upstream_path(proxy._upstream_base_path, self.path)

                fwd_headers: dict[str, str] = {}
                for k, v in self.headers.items():
                    kl = k.lower()
                    if kl in _HOP_BY_HOP_HEADERS or kl in {"host", "authorization", "content-length"}:
                        continue
                    fwd_headers[k] = v
                if body:
                    fwd_headers["Content-Length"] = str(len(body))
                if proxy._upstream_api_key:
                    fwd_headers["Authorization"] = f"Bearer {proxy._upstream_api_key}"
                for ek, ev in proxy._extra_headers.items():
                    fwd_headers[ek] = ev

                with proxy._lock:
                    proxy.request_count += 1

                conn = proxy._open_upstream_connection()
                try:
                    conn.request(self.command, upstream_path, body=body or None, headers=fwd_headers)
                    resp = conn.getresponse()

                    content_type = (resp.getheader("Content-Type") or "").lower()
                    raw_cl = resp.getheader("Content-Length")
                    is_sse = "text/event-stream" in content_type
                    use_chunked = is_sse or raw_cl is None

                    self.send_response(resp.status, resp.reason)
                    for hk, hv in resp.getheaders():
                        hkl = hk.lower()
                        if hkl in _HOP_BY_HOP_HEADERS:
                            continue
                        if use_chunked and hkl == "content-length":
                            continue
                        self.send_header(hk, hv)

                    if use_chunked:
                        self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Connection", "close")
                    self.end_headers()

                    if use_chunked:
                        while True:
                            chunk = resp.readline() if is_sse else resp.read1(8192)
                            if not chunk:
                                break
                            self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii"))
                            self.wfile.write(chunk)
                            self.wfile.write(b"\r\n")
                            self.wfile.flush()
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    else:
                        while True:
                            chunk = resp.read(16384)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                        self.wfile.flush()
                except (TimeoutError, socket.timeout):
                    self._send_json_error(504, "Upstream LLM request timed out.", "proxy_timeout")
                except (OSError, http.client.HTTPException):
                    self._send_json_error(502, "Upstream LLM request failed.", "proxy_error")
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

            do_POST = _forward
            do_GET = _reject_method
            do_PUT = _reject_method
            do_DELETE = _reject_method
            do_PATCH = _reject_method
            do_HEAD = _reject_method
            do_OPTIONS = _reject_method

        return _ProxyHandler

    def start(self) -> "LocalLLMProxy":
        with self._lock:
            if self._server is not None:
                return self
            self._server = _ThreadingLoopbackServer(("127.0.0.1", 0), self._make_handler_class())
            self.port = int(self._server.server_address[1])
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                kwargs={"poll_interval": 0.1},
                name=f"llm-proxy-{self.port}",
                daemon=True,
            )
            self._thread.start()
        return self

    def stop(self) -> None:
        with self._lock:
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=2.0)

    def __enter__(self) -> "LocalLLMProxy":
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()
