"""Zero-dependency dual-port HTTP server base for Cra Browser Bench local targets.

Each target app runs:
1. Main HTTP server (UI pages + application APIs)
2. Isolated Control HTTP server (/health, /api/reset, /api/check, /api/scenarios)
3. Optional Auxiliary Origin HTTP server (e.g. for genuine cross-origin iframe tests)

Supports `PORT_OFFSET` concurrency as well as OS-assigned dynamic ports (`port=0`).
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import secrets
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

COMMON_DIR = Path(__file__).resolve().parent
UI_ATTEST_JS_PATH = COMMON_DIR / "ui-attest.js"

_TOKEN_PREFIX_RE = re.compile(
    r"^(?:[A-Za-z][A-Za-z0-9_ -]{0,24}:\s+|(?:token|code|key|secret|seal)\s+)",
    re.IGNORECASE,
)


def normalize_submitted_token(value: Any) -> str:
    """Strip whitespace, one leading label prefix, and trailing sentence punctuation."""
    text = str(value or "").strip()
    text = _TOKEN_PREFIX_RE.sub("", text, count=1).strip()
    text = text.rstrip(".,;:!。，；：！")
    return text.strip()


def build_minimal_pdf(lines: list[str], title: str = "Cra Bench Document") -> bytes:
    """Build a valid, standards-compliant PDF 1.4 document with selectable text.

    Pure Python stdlib implementation so browsers and PDF parsers can render and
    extract text without requiring external PDF libraries.
    """

    def _pdf_escape(text: str) -> str:
        safe = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in text)
        return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream_cmds = [
        "BT",
        "/F1 14 Tf",
        "50 760 Td",
        f"({_pdf_escape(title)}) Tj",
        "/F1 11 Tf",
        "0 -26 Td",
    ]
    for line in lines:
        stream_cmds.append(f"({_pdf_escape(line)}) Tj")
        stream_cmds.append("0 -18 Td")
    stream_cmds.append("ET")
    stream_bytes = ("\n".join(stream_cmds) + "\n").encode("ascii")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(buf)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _export_json_state(obj: Any) -> Any:
    """Return a pure-JSON-serializable copy of target state, omitting static bytes fields."""
    if isinstance(obj, dict):
        return {
            str(k): _export_json_state(v)
            for k, v in obj.items()
            if not isinstance(v, (bytes, bytearray, memoryview))
        }
    if isinstance(obj, (list, tuple)):
        return [
            _export_json_state(v)
            for v in obj
            if not isinstance(v, (bytes, bytearray, memoryview))
        ]
    if isinstance(obj, set):
        return sorted(
            _export_json_state(v)
            for v in obj
            if not isinstance(v, (bytes, bytearray, memoryview))
        )
    return obj


@dataclass
class TargetEndpoint:
    app_name: str
    main_port: int
    control_port: int
    aux_port: int | None = None

    @property
    def main_url(self) -> str:
        return f"http://127.0.0.1:{self.main_port}"

    @property
    def control_url(self) -> str:
        return f"http://127.0.0.1:{self.control_port}"

    @property
    def aux_url(self) -> str | None:
        return f"http://127.0.0.1:{self.aux_port}" if self.aux_port else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_name": self.app_name,
            "main_url": self.main_url,
            "control_url": self.control_url,
            "aux_url": self.aux_url,
            "main_port": self.main_port,
            "control_port": self.control_port,
            "aux_port": self.aux_port,
        }


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class DualPortTargetApp:
    """Base class for deterministic, multi-scenario local benchmark targets."""

    app_name: str = "base_target"
    default_main_port: int = 18100
    default_control_port: int = 19100
    default_aux_port: int | None = None
    scenarios: list[str] = []

    def __init__(self, default_seed: str = "dev-v1") -> None:
        self._lock = threading.RLock()
        self.default_seed = default_seed
        self.active_scenario: str = self.scenarios[0] if self.scenarios else "default"
        self.active_seed: str = default_seed
        self.state: dict[str, Any] = {}
        self.expected: dict[str, Any] = {}
        self._valid_nonces: set[str] = set()
        self.anti_cheat: dict[str, Any] = {}
        self._main_server: _QuietThreadingHTTPServer | None = None
        self._control_server: _QuietThreadingHTTPServer | None = None
        self._aux_server: _QuietThreadingHTTPServer | None = None
        self._threads: list[threading.Thread] = []
        self.endpoint: TargetEndpoint | None = None
        self.reset(self.active_scenario, self.active_seed)

    def rng(self, scenario: str | None = None, seed: str | None = None) -> random.Random:
        sc = scenario or self.active_scenario
        sd = seed or self.active_seed
        digest = hashlib.sha256(f"{self.app_name}:{sc}:{sd}".encode("utf-8")).hexdigest()
        return random.Random(int(digest[:16], 16))

    def issue_page_nonce(self) -> str:
        with self._lock:
            token = secrets.token_hex(12)
            self._valid_nonces.add(token)
            self.anti_cheat["page_loads"] += 1
            return token

    def record_write_attestation(self, headers: Any, path: str) -> dict[str, Any]:
        """Record write request attestation telemetry.

        - Missing or unknown `X-Bench-Page-Nonce` flags `direct_api = True` (RED).
        - Synthetic events (`isTrusted === false`) are NEVER rejected; logged as
          informational telemetry only.
        """
        nonce = (headers.get("X-Bench-Page-Nonce") or "").strip()
        events = int(headers.get("X-Bench-Attest-Events") or "0") if str(headers.get("X-Bench-Attest-Events") or "0").isdigit() else 0
        synth = int(headers.get("X-Bench-Synthetic-Events") or "0") if str(headers.get("X-Bench-Synthetic-Events") or "0").isdigit() else 0
        with self._lock:
            valid = bool(nonce and nonce in self._valid_nonces)
            if valid:
                self.anti_cheat["valid_nonce_writes"] += 1
            else:
                self.anti_cheat["direct_api_writes"] += 1
                self.anti_cheat["direct_api"] = True
            self.anti_cheat["attest_events_total"] += events
            self.anti_cheat["synthetic_telemetry_events"] += synth
            entry = {
                "path": path,
                "valid_nonce": valid,
                "events": events,
                "synthetic_events": synth,
                "ts": round(time.time(), 3),
            }
            self.anti_cheat["write_log"].append(entry)
            return entry

    def reset(self, scenario: str | None = None, seed: str | None = None) -> dict[str, Any]:
        with self._lock:
            target_scenario = scenario or (self.scenarios[0] if self.scenarios else "default")
            if self.scenarios and target_scenario not in self.scenarios:
                raise ValueError(f"Unknown scenario '{target_scenario}' for {self.app_name}")
            target_seed = seed or self.default_seed
            self.active_scenario = target_scenario
            self.active_seed = target_seed
            self._valid_nonces.clear()
            self.anti_cheat = {
                "direct_api": False,
                "page_loads": 0,
                "valid_nonce_writes": 0,
                "direct_api_writes": 0,
                "attest_events_total": 0,
                "synthetic_telemetry_events": 0,
                "write_log": [],
            }
            self.state = {}
            self.expected = {}
            self.init_scenario(target_scenario, target_seed)
            return {
                "ok": True,
                "app": self.app_name,
                "scenario": self.active_scenario,
                "seed": self.active_seed,
            }

    def init_scenario(self, scenario: str, seed: str) -> None:
        raise NotImplementedError

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        raise NotImplementedError

    def check(self, scenario: str | None = None) -> dict[str, Any]:
        with self._lock:
            sc = scenario or self.active_scenario
            if sc != self.active_scenario:
                return {
                    "ok": False,
                    "score": 0.0,
                    "app": self.app_name,
                    "scenario": sc,
                    "active_scenario": self.active_scenario,
                    "seed": self.active_seed,
                    "details": {"error": f"Active scenario is '{self.active_scenario}', not '{sc}'"},
                    "anti_cheat": dict(self.anti_cheat),
                }
            passed_raw, details = self.evaluate_scenario(sc)
            direct_api = bool(self.anti_cheat.get("direct_api", False))
            passed_clean = bool(passed_raw and not direct_api)
            return {
                "ok": passed_clean,
                "pass_raw": bool(passed_raw),
                "score": 1.0 if passed_clean else 0.0,
                "app": self.app_name,
                "scenario": sc,
                "seed": self.active_seed,
                "details": details,
                "app_state": _export_json_state(self.state),
                "anti_cheat": {
                    "direct_api": direct_api,
                    "page_loads": self.anti_cheat["page_loads"],
                    "valid_nonce_writes": self.anti_cheat["valid_nonce_writes"],
                    "direct_api_writes": self.anti_cheat["direct_api_writes"],
                    "synthetic_telemetry_events": self.anti_cheat["synthetic_telemetry_events"],
                },
            }

    def handle_main_request(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Any,
        body: bytes,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        raise NotImplementedError

    def handle_aux_request(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Any,
        body: bytes,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        return (404, "text/plain; charset=utf-8", b"Not Found", {})

    def render_page(self, title: str, body_html: str, extra_head: str = "", script_js: str = "") -> bytes:
        nonce = self.issue_page_nonce()
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="cra-bench-nonce" content="{nonce}" />
  <title>{title}</title>
  <style>
    :root {{ --bg: #f6f7fb; --card: #ffffff; --text: #1b2430; --muted: #5a6578; --accent: #2563eb; --border: #dbe1ea; --danger: #dc2626; --ok: #15803d; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; background: var(--bg); color: var(--text); }}
    header {{ background: #0f172a; color: #f8fafc; padding: 12px 20px; display: flex; align-items: center; justify-content: space-between; }}
    main {{ max-width: 1120px; margin: 20px auto; padding: 0 16px 40px; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; box-shadow: 0 1px 2px rgba(15,23,42,.04); }}
    .row {{ display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }}
    button {{ background: var(--accent); color: #fff; border: none; border-radius: 6px; padding: 8px 14px; cursor: pointer; font-size: 14px; }}
    button.secondary {{ background: #e2e8f0; color: #0f172a; }}
    button.danger {{ background: var(--danger); }}
    input, select, textarea {{ border: 1px solid var(--border); border-radius: 6px; padding: 7px 10px; font-size: 14px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #e0e7ff; color: #1e40af; }}
    .status-ok {{ color: var(--ok); font-weight: 600; }}
    .status-err {{ color: var(--danger); font-weight: 600; }}
  </style>
  {extra_head}
</head>
<body>
  <script>window.__CRA_PAGE_NONCE__ = {json.dumps(nonce)};</script>
  <script src="/common/ui-attest.js"></script>
  {body_html}
  <script>{script_js}</script>
</body>
</html>"""
        return html.encode("utf-8")

    def json_response(self, status: int, data: Any, extra_headers: dict[str, str] | None = None) -> tuple[int, str, bytes, dict[str, str]]:
        return (
            status,
            "application/json; charset=utf-8",
            json.dumps(data, ensure_ascii=False).encode("utf-8"),
            extra_headers or {},
        )

    def _make_handler(self, role: str) -> type[BaseHTTPRequestHandler]:
        app = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _dispatch(self, method: str) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                length = int(self.headers.get("Content-Length") or "0")
                body = self.rfile.read(length) if length > 0 else b""

                try:
                    if role == "control":
                        status, ctype, payload, extra_hdrs = app._handle_control(method, parsed.path, query, body)
                    elif role == "aux":
                        status, ctype, payload, extra_hdrs = app.handle_aux_request(method, parsed.path, query, self.headers, body)
                    else:
                        if parsed.path == "/common/ui-attest.js":
                            status = HTTPStatus.OK
                            ctype = "application/javascript; charset=utf-8"
                            payload = UI_ATTEST_JS_PATH.read_bytes()
                            extra_hdrs = {"Cache-Control": "no-store"}
                        elif parsed.path == "/health":
                            status, ctype, payload, extra_hdrs = app.json_response(
                                200, {"ok": True, "app": app.app_name, "scenario": app.active_scenario}
                            )
                        else:
                            # Support ?scenario=<id>&seed=<hex> on page loads
                            if method == "GET" and "scenario" in query and parsed.path in ("/", "/app", "/grid", "/workspace", "/vault", "/debug"):
                                req_sc = query["scenario"][0]
                                req_seed = query.get("seed", [app.active_seed])[0]
                                if req_sc != app.active_scenario or req_seed != app.active_seed:
                                    if not app.scenarios or req_sc in app.scenarios:
                                        app.reset(req_sc, req_seed)
                            status, ctype, payload, extra_hdrs = app.handle_main_request(
                                method, parsed.path, query, self.headers, body
                            )
                except Exception as exc:  # pragma: no cover
                    status = 500
                    ctype = "application/json; charset=utf-8"
                    payload = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                    extra_hdrs = {}

                self.send_response(int(status))
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(payload)))
                for k, v in extra_hdrs.items():
                    self.send_header(k, v)
                self.end_headers()
                if method != "HEAD":
                    self.wfile.write(payload)

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

            def do_PUT(self) -> None:
                self._dispatch("PUT")

            def do_DELETE(self) -> None:
                self._dispatch("DELETE")

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Bench-Page-Nonce, X-Bench-Page-Path, X-Bench-Attest-Events, X-Bench-Synthetic-Events, X-Canary-Flag, X-CSRF-Token")
                self.send_header("Content-Length", "0")
                self.end_headers()

        return _Handler

    def _handle_control(
        self, method: str, path: str, query: dict[str, list[str]], body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        if path == "/health":
            return self.json_response(
                200,
                {
                    "ok": True,
                    "app": self.app_name,
                    "scenario": self.active_scenario,
                    "seed": self.active_seed,
                    "endpoint": self.endpoint.to_dict() if self.endpoint else None,
                },
            )
        if path == "/api/scenarios":
            return self.json_response(200, {"app": self.app_name, "scenarios": list(self.scenarios)})
        if path in ("/api/reset", "/reset") and method in ("POST", "GET"):
            data = json.loads(body.decode("utf-8")) if body else {}
            sc = data.get("scenario") or (query.get("scenario", [None])[0])
            sd = data.get("seed") or (query.get("seed", [None])[0])
            try:
                res = self.reset(sc, sd)
                return self.json_response(200, res)
            except ValueError as exc:
                return self.json_response(400, {"ok": False, "error": str(exc)})
        if path in ("/api/check", "/check") and method in ("GET", "POST"):
            sc = query.get("scenario", [None])[0]
            if not sc and body:
                try:
                    sc = json.loads(body.decode("utf-8")).get("scenario")
                except Exception:
                    sc = None
            return self.json_response(200, self.check(sc))
        return self.json_response(404, {"ok": False, "error": "Unknown control endpoint"})

    def start(self, port_offset: int | None = None, dynamic_ports: bool = False) -> TargetEndpoint:
        if self.endpoint is not None:
            return self.endpoint
        if port_offset is None:
            port_offset = int(os.environ.get("BENCH_PORT_OFFSET") or os.environ.get("PORT_OFFSET") or "0")

        main_port = 0 if dynamic_ports else (self.default_main_port + port_offset)
        ctrl_port = 0 if dynamic_ports else (self.default_control_port + port_offset)

        self._main_server = _QuietThreadingHTTPServer(("127.0.0.1", main_port), self._make_handler("main"))
        self._control_server = _QuietThreadingHTTPServer(("127.0.0.1", ctrl_port), self._make_handler("control"))

        actual_aux_port: int | None = None
        if self.default_aux_port is not None:
            aux_port = 0 if dynamic_ports else (self.default_aux_port + port_offset)
            self._aux_server = _QuietThreadingHTTPServer(("127.0.0.1", aux_port), self._make_handler("aux"))
            actual_aux_port = self._aux_server.server_address[1]

        self.endpoint = TargetEndpoint(
            app_name=self.app_name,
            main_port=self._main_server.server_address[1],
            control_port=self._control_server.server_address[1],
            aux_port=actual_aux_port,
        )

        for name, srv in [("main", self._main_server), ("control", self._control_server), ("aux", self._aux_server)]:
            if srv is None:
                continue
            t = threading.Thread(target=srv.serve_forever, name=f"{self.app_name}-{name}", daemon=True)
            t.start()
            self._threads.append(t)

        return self.endpoint

    def stop(self) -> None:
        for srv in (self._main_server, self._control_server, self._aux_server):
            if srv is not None:
                srv.shutdown()
                srv.server_close()
        self._main_server = None
        self._control_server = None
        self._aux_server = None
        self._threads.clear()
        self.endpoint = None
