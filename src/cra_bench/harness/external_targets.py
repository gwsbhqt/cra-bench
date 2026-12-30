"""Unified External Target Lifecycle Managers for Cra Browser Bench.

Provides clean, decoupled lifecycle orchestration for all 4 external public suites
so `cli.py` and `pi_driver.py` can wire them with minimal host-side glue:

1. `RealV2Session` (`l1c_real_v2`, 28 tasks, Wave A):
   - Initializes `/config?run_id=...&task_id=...&latency=0` inside the active browser
     context (Cra MCP socket or Chrome/Playwright CDP WebSocket) before `pi` starts.
   - Independently reads `/finish` `<pre>` JSON after `pi` exits or times out, completely
     decoupled from `pi` termination, and runs deterministic audited evaluation.
2. `WebArenaWaveManager` (`l1b_webarena`, 32 tasks, Wave B Docker):
   - Probes 3-site Docker container health (frontend HTTP + `env-ctrl` `:8877/is_ready`).
   - Clamps Wave B concurrency to 4-6 workers (`clamp_wave_b_workers`).
   - Enforces per-site exclusive write locks + automatic `POST /init` resets for
     state-mutating tasks while allowing concurrent read-only tasks.
   - Returns transparent `SKIPPED (webarena docker not running; run docker compose -f docker/docker-compose.webarena.yml up -d)` when stopped.
3. `LiveClusterManager` (`l2a_live_web` 18 + `l2b_live_cn` 14, Wave A):
   - Schedules outer-loop-by-task live clusters (6h static / 20m dynamic TTL).
   - Runs pre-flight liveness probing with `QUARANTINED` / `TASK_BROKEN` circuit breaker.
   - Dynamically fetches live ground truth and freezes `<task_id>.ground_truth_snapshot.json`
     for deterministic offline re-grading + hybrid LLM Judge scoring.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from suites.l1b_webarena.adapter import WEBARENA_SKIP_MESSAGE, WaveBStatus, WebArenaWaveBAdapter
from suites.l1c_real_v2.adapter import REALV2Adapter
from suites.l2_live.gt_snapshot import (
    CLUSTER_WINDOW_S,
    LiveGroundTruthSnapshotter,
    TruthExtractionError,
)


def _task_to_dict(task: Any) -> dict[str, Any]:
    if isinstance(task, dict):
        return task
    if hasattr(task, "model_dump"):
        return task.model_dump(mode="json")
    raise TypeError(f"Unsupported task object: {type(task)!r}")


# ======================================================================
# Zero-Dependency Pure-Stdlib Minimal RFC 6455 CDP WebSocket Client
# ======================================================================


class MinimalCdpClient:
    """Pure-stdlib loopback Chrome DevTools Protocol client for host-side /config & /finish."""

    def __init__(self, ws_url: str, timeout_s: float = 20.0) -> None:
        self.ws_url = ws_url
        self.timeout_s = timeout_s
        parsed = urllib.parse.urlparse(ws_url)
        self.host = parsed.hostname or "127.0.0.1"
        self.port = int(parsed.port or 9222)

    @property
    def http_base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _http_json(self, path: str, method: str = "GET") -> Any:
        req = urllib.request.Request(f"{self.http_base}{path}", method=method)
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def create_page_target(self, url: str = "about:blank") -> dict[str, Any]:
        encoded = urllib.parse.quote(url, safe=":/?&=%-_.")
        try:
            return self._http_json(f"/json/new?{encoded}", method="PUT")
        except Exception:
            return self._http_json(f"/json/new?{encoded}", method="GET")

    def close_page_target(self, target_id: str) -> None:
        try:
            req = urllib.request.Request(f"{self.http_base}/json/close/{target_id}", method="GET")
            with urllib.request.urlopen(req, timeout=5.0):
                pass
        except Exception:
            pass

    @staticmethod
    def _ws_connect(ws_url: str, timeout_s: float) -> socket.socket:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = int(parsed.port or 80)
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"

        sock = socket.create_connection((host, port), timeout=timeout_s)
        sock.settimeout(timeout_s)
        sec_key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(handshake.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("CDP WebSocket handshake closed prematurely")
            buf += chunk
        header_line = buf.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
        if "101" not in header_line:
            sock.close()
            raise ConnectionError(f"CDP WebSocket upgrade failed: {header_line}")
        return sock

    @staticmethod
    def _ws_send_text(sock: socket.socket, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x81])  # FIN + text frame
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < n:
            part = sock.recv(n - len(chunks))
            if not part:
                raise EOFError("CDP WebSocket closed")
            chunks.extend(part)
        return bytes(chunks)

    @classmethod
    def _ws_recv_text(cls, sock: socket.socket) -> str:
        fragments = bytearray()
        while True:
            b1, b2 = cls._recv_exact(sock, 2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", cls._recv_exact(sock, 2))[0]
            elif length == 127:
                length = struct.unpack("!Q", cls._recv_exact(sock, 8))[0]
            mask = cls._recv_exact(sock, 4) if masked else b""
            data = cls._recv_exact(sock, length)
            if masked:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise EOFError("CDP WebSocket received close frame")
            if opcode == 0x9:  # ping -> pong
                continue
            if opcode == 0xA:  # pong
                continue
            fragments.extend(data)
            if fin:
                return fragments.decode("utf-8", errors="replace")

    def open_and_eval(
        self,
        url: str,
        expression: str,
        *,
        wait_s: float = 2.5,
        close_after: bool = True,
    ) -> Any:
        """Open a fresh page tab via CDP, wait for load/hydration, evaluate JS, and optionally close."""
        target = self.create_page_target("about:blank")
        target_id = str(target.get("id") or "")
        page_ws = str(target.get("webSocketDebuggerUrl") or "")
        if not page_ws:
            raise RuntimeError(f"CDP target missing webSocketDebuggerUrl: {target}")

        sock = self._ws_connect(page_ws, self.timeout_s)
        req_id = 0

        def _cdp_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            nonlocal req_id
            req_id += 1
            rid = req_id
            self._ws_send_text(sock, json.dumps({"id": rid, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(self._ws_recv_text(sock))
                if msg.get("id") == rid:
                    return msg

        try:
            _cdp_call("Page.enable")
            _cdp_call("Runtime.enable")
            _cdp_call("Page.navigate", {"url": url})
            time.sleep(max(0.5, wait_s))
            res = _cdp_call(
                "Runtime.evaluate",
                {
                    "expression": expression,
                    "returnByValue": True,
                    "awaitPromise": True,
                },
            )
            return res.get("result", {}).get("result", {}).get("value")
        finally:
            try:
                sock.close()
            except OSError:
                pass
            if close_after and target_id:
                self.close_page_target(target_id)


# ======================================================================
# 1. REAL Bench v2 Session Lifecycle (Wave A)
# ======================================================================


@dataclass
class RealV2FinishRead:
    ok: bool
    channel: str  # "cra_mcp" | "cdp" | "http_direct" | "none"
    finish_url: str
    payload: dict[str, Any] | None = None
    error: str | None = None
    elapsed_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "channel": self.channel,
            "finish_url": self.finish_url,
            "has_payload": isinstance(self.payload, dict),
            "error": self.error,
            "elapsed_s": self.elapsed_s,
        }


_WAIT_PRE_JS = """(async () => {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    const pre = document.querySelector('pre');
    if (pre && pre.innerText && pre.innerText.trim().startsWith('{')) {
      return pre.innerText;
    }
    await new Promise(r => setTimeout(r, 250));
  }
  const pre = document.querySelector('pre');
  return pre ? pre.innerText : '';
})()"""

_SYNC_PRE_PREP_JS = """(() => {
  const pre = document.querySelector('pre');
  const raw = pre ? (pre.textContent || pre.innerText || '') : '';
  const trimmed = raw.trim();
  if (!trimmed.startsWith('{')) {
    return JSON.stringify({ ready: false, length: 0 });
  }
  let compact = trimmed;
  try {
    const parsed = JSON.parse(trimmed);
    const slim = {
      initialfinaldiff: parsed.initialfinaldiff || {},
      differences: parsed.differences || {},
      action_count: Array.isArray(parsed.actionhistory) ? parsed.actionhistory.length : 0,
    };
    compact = JSON.stringify(slim);
  } catch (_e) {
    return JSON.stringify({ ready: false, length: 0 });
  }
  const bytes = new TextEncoder().encode(compact);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  const b64 = btoa(bin);
  window.__cbFinishB64 = b64;
  return JSON.stringify({ ready: true, length: b64.length });
})()"""


def _extract_cra_text(resp: dict[str, Any]) -> str:
    content = resp.get("result", {}).get("content", [])
    if not content:
        return ""
    return str(content[0].get("text") or "")


def _unwrap_cra_eval_value(raw_txt: str) -> Any:
    """Unwrap Cra MCP `page_evaluate` return envelope `{\"result\": {\"type\": \"string\", \"value\": ...}}`."""
    try:
        outer = json.loads(raw_txt)
    except Exception:
        return raw_txt
    if isinstance(outer, dict):
        inner = outer.get("result")
        if isinstance(inner, dict) and "value" in inner:
            return inner["value"]
        if inner is not None:
            return inner
        if "value" in outer:
            return outer["value"]
    return outer


class RealV2Session:
    """Host-managed REAL Bench v2 session: /config init + decoupled /finish read + eval."""

    def __init__(
        self,
        task: Any,
        *,
        run_id: str = "0",
        adapter: REALV2Adapter | None = None,
        latency_ms: int = 0,
    ) -> None:
        self.task = _task_to_dict(task)
        self.run_id = str(run_id)
        self.adapter = adapter or REALV2Adapter()
        self.latency_ms = latency_ms

        spec = self.task.get("check_spec") or {}
        raw_slug = str(spec.get("app_slug") or self.task.get("target_app") or "")
        self.app_slug = raw_slug.removeprefix("real_v2_")
        self.upstream_task_id = str(spec.get("upstream_task_id") or self.task.get("task_id") or "")
        self.base_url = self.adapter.get_app_base_url(self.app_slug, task=self.task)
        self.config_url = self.adapter.build_config_url(
            self.app_slug,
            self.run_id,
            self.upstream_task_id,
            latency_ms=self.latency_ms,
            task=self.task,
        )
        self.start_url = self.base_url + "/"
        self.finish_url = self.adapter.build_finish_url(self.app_slug, task=self.task)

    def prepare_browser(
        self,
        *,
        cra_instance: Any | None = None,
        cdp_ws_url: str | None = None,
        wait_s: float = 2.5,
    ) -> dict[str, Any]:
        """Initialize REAL v2 `/config` state inside the browser BEFORE `pi` launches."""
        t0 = time.monotonic()
        if cra_instance is not None and cra_instance.is_alive():
            client = cra_instance.connect_client(client_name="cra-bench-realv2-config")
            try:
                open_resp = client.call_tool(
                    "tab_open",
                    {"url": self.config_url, "windowless": True},
                )
                meta = json.loads(_extract_cra_text(open_resp) or "{}")
                tab_id = meta.get("tabId")
                time.sleep(max(0.5, wait_s))
                # Trigger baseline snapshot once (matching agisdk AbstractWebCloneTask.setup)
                fin_open = client.call_tool(
                    "tab_open",
                    {"url": self.finish_url, "windowless": True},
                )
                fin_meta = json.loads(_extract_cra_text(fin_open) or "{}")
                fin_tab = fin_meta.get("tabId")
                time.sleep(1.5)
                if tab_id:
                    client.call_tool("tab_close", {"tabId": tab_id})
                if fin_tab:
                    client.call_tool("tab_close", {"tabId": fin_tab})
                return {
                    "ok": True,
                    "channel": "cra_mcp",
                    "config_url": self.config_url,
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "channel": "cra_mcp",
                    "config_url": self.config_url,
                    "error": str(exc),
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            finally:
                client.close()

        if cdp_ws_url:
            cdp = MinimalCdpClient(cdp_ws_url, timeout_s=20.0)
            try:
                cdp.open_and_eval(self.config_url, "document.readyState", wait_s=wait_s, close_after=True)
                cdp.open_and_eval(self.finish_url, "document.readyState", wait_s=1.5, close_after=True)
                return {
                    "ok": True,
                    "channel": "cdp",
                    "config_url": self.config_url,
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "channel": "cdp",
                    "config_url": self.config_url,
                    "error": str(exc),
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }

        return {
            "ok": False,
            "channel": "none",
            "config_url": self.config_url,
            "error": "No browser handle (cra_instance or cdp_ws_url) provided for /config init",
            "elapsed_s": round(time.monotonic() - t0, 4),
        }

    def _read_finish_via_cra(self, cra_instance: Any, *, timeout_s: float = 20.0) -> RealV2FinishRead:
        t0 = time.monotonic()
        client = cra_instance.connect_client(client_name="cra-bench-realv2-finish")
        tab_id: str | None = None
        try:
            open_resp = client.call_tool("tab_open", {"url": self.finish_url, "windowless": True})
            meta = json.loads(_extract_cra_text(open_resp) or "{}")
            tab_id = meta.get("tabId")
            if not tab_id:
                return RealV2FinishRead(
                    ok=False,
                    channel="cra_mcp",
                    finish_url=self.finish_url,
                    error=f"tab_open returned no tabId: {meta}",
                    elapsed_s=round(time.monotonic() - t0, 4),
                )

            deadline = time.monotonic() + max(3.0, timeout_s)
            total_len = 0
            while time.monotonic() < deadline:
                ev = client.call_tool("page_evaluate", {"tabId": tab_id, "expression": _SYNC_PRE_PREP_JS})
                raw_txt = _extract_cra_text(ev)
                try:
                    val = _unwrap_cra_eval_value(raw_txt)
                    info = json.loads(val) if isinstance(val, str) else val
                    if isinstance(info, dict) and info.get("ready") and int(info.get("length", 0)) > 2:
                        total_len = int(info["length"])
                        break
                except Exception:
                    pass
                time.sleep(0.5)

            if total_len <= 0:
                return RealV2FinishRead(
                    ok=False,
                    channel="cra_mcp",
                    finish_url=self.finish_url,
                    error="Timed out waiting for /finish <pre> JSON element",
                    elapsed_s=round(time.monotonic() - t0, 4),
                )

            # Bit-for-bit lossless chunked pure-ASCII base64 extraction
            chunk_size = 8000
            parts: list[str] = []
            for offset in range(0, total_len, chunk_size):
                end = min(total_len, offset + chunk_size)
                expr = f"window.__cbFinishB64.slice({offset}, {end})"
                ev = client.call_tool("page_evaluate", {"tabId": tab_id, "expression": expr})
                raw_txt = _extract_cra_text(ev)
                val = _unwrap_cra_eval_value(raw_txt)
                parts.append(str(val) if val is not None else "")

            b64_text = "".join(parts)
            full_json_text = base64.b64decode(b64_text).decode("utf-8")
            payload = json.loads(full_json_text)
            return RealV2FinishRead(
                ok=True,
                channel="cra_mcp",
                finish_url=self.finish_url,
                payload=payload,
                elapsed_s=round(time.monotonic() - t0, 4),
            )
        except Exception as exc:
            return RealV2FinishRead(
                ok=False,
                channel="cra_mcp",
                finish_url=self.finish_url,
                error=str(exc),
                elapsed_s=round(time.monotonic() - t0, 4),
            )
        finally:
            if tab_id:
                try:
                    client.call_tool("tab_close", {"tabId": tab_id})
                except Exception:
                    pass
            client.close()

    def _read_finish_via_cdp(self, cdp_ws_url: str, *, timeout_s: float = 20.0) -> RealV2FinishRead:
        t0 = time.monotonic()
        cdp = MinimalCdpClient(cdp_ws_url, timeout_s=timeout_s)
        try:
            raw_pre = cdp.open_and_eval(self.finish_url, _WAIT_PRE_JS, wait_s=2.5, close_after=True)
            if not isinstance(raw_pre, str) or not raw_pre.strip():
                return RealV2FinishRead(
                    ok=False,
                    channel="cdp",
                    finish_url=self.finish_url,
                    error="Empty <pre> JSON from /finish over CDP",
                    elapsed_s=round(time.monotonic() - t0, 4),
                )
            payload = json.loads(raw_pre)
            return RealV2FinishRead(
                ok=True,
                channel="cdp",
                finish_url=self.finish_url,
                payload=payload,
                elapsed_s=round(time.monotonic() - t0, 4),
            )
        except Exception as exc:
            return RealV2FinishRead(
                ok=False,
                channel="cdp",
                finish_url=self.finish_url,
                error=str(exc),
                elapsed_s=round(time.monotonic() - t0, 4),
            )

    def read_finish(
        self,
        *,
        cra_instance: Any | None = None,
        cdp_ws_url: str | None = None,
        allow_http_fallback: bool = True,
        timeout_s: float = 20.0,
    ) -> RealV2FinishRead:
        """Independently read `/finish` state JSON after `pi` finishes or times out."""
        if cra_instance is not None and cra_instance.is_alive():
            return self._read_finish_via_cra(cra_instance, timeout_s=timeout_s)
        if cdp_ws_url:
            return self._read_finish_via_cdp(cdp_ws_url, timeout_s=timeout_s)
        if allow_http_fallback:
            t0 = time.monotonic()
            res = self.adapter.read_finish_direct(self.finish_url)
            return RealV2FinishRead(
                ok=bool(res.get("ok")),
                channel="http_direct",
                finish_url=self.finish_url,
                payload=res.get("payload") if isinstance(res.get("payload"), dict) else None,
                error=res.get("error"),
                elapsed_s=round(time.monotonic() - t0, 4),
            )
        return RealV2FinishRead(
            ok=False,
            channel="none",
            finish_url=self.finish_url,
            error="No live browser handle available for decoupled /finish read",
        )

    def evaluate(self, finish_payload: dict[str, Any] | None) -> dict[str, Any]:
        """Run deterministic REAL v2 evaluator with zero-action guard."""
        if not isinstance(finish_payload, dict) or not finish_payload:
            raise TruthExtractionError("REAL v2 /finish payload is missing or empty")
        return self.adapter.evaluate_finish_payload(self.task, finish_payload)

    def read_and_evaluate(
        self,
        *,
        cra_instance: Any | None = None,
        cdp_ws_url: str | None = None,
        allow_http_fallback: bool = True,
        timeout_s: float = 20.0,
    ) -> dict[str, Any]:
        """Convenience post-run hook for `pi_driver.py`: read `/finish` and grade deterministically."""
        read_res = self.read_finish(
            cra_instance=cra_instance,
            cdp_ws_url=cdp_ws_url,
            allow_http_fallback=allow_http_fallback,
            timeout_s=timeout_s,
        )
        if not read_res.ok or read_res.payload is None:
            return {
                "ok": False,
                "pass_raw": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "channel": read_res.channel,
                "finish_url": read_res.finish_url,
                "post_read_s": read_res.elapsed_s,
                "error": read_res.error or "Failed to read /finish JSON",
            }
        try:
            eval_res = self.evaluate(read_res.payload)
        except Exception as exc:
            return {
                "ok": False,
                "pass_raw": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "channel": read_res.channel,
                "finish_url": read_res.finish_url,
                "post_read_s": read_res.elapsed_s,
                "error": f"TruthExtractionError: {exc}",
            }
        raw_hist = read_res.payload.get("actionhistory")
        action_count = (
            len(raw_hist)
            if isinstance(raw_hist, list)
            else int(read_res.payload.get("action_count") or 0)
        )
        return {
            **eval_res,
            "pass_raw": bool(eval_res.get("ok", False)),
            "channel": read_res.channel,
            "finish_url": read_res.finish_url,
            "post_read_s": read_res.elapsed_s,
            "action_count": action_count,
        }


# ======================================================================
# 2. WebArena Wave B Manager (32 tasks, 3-site Docker)
# ======================================================================


class WebArenaWaveManager:
    """Manages Wave B Docker readiness, 4-6 concurrency clamping, per-site write locks & resets."""

    WAVE_B_MIN_WORKERS = 4
    WAVE_B_MAX_WORKERS = 6

    def __init__(self, adapter: WebArenaWaveBAdapter | None = None) -> None:
        self.adapter = adapter or WebArenaWaveBAdapter()
        self._site_locks: dict[str, threading.RLock] = {
            "webarena_shopping": threading.RLock(),
            "webarena_admin": threading.RLock(),
            "webarena_reddit": threading.RLock(),
        }

    @classmethod
    def clamp_wave_b_workers(cls, requested: int | None) -> int:
        """Auto-downshift Wave B concurrency into the safe 4-6 worker band."""
        if requested is None or requested <= 0:
            return cls.WAVE_B_MIN_WORKERS
        return max(1, min(requested, cls.WAVE_B_MAX_WORKERS))

    def check_readiness(self, required_sites: list[str] | None = None) -> WaveBStatus:
        return self.adapter.probe_readiness(required_sites=required_sites)

    def skip_reason_if_not_ready(self, site: str | None = None) -> str | None:
        sites = [site] if site else None
        status = self.check_readiness(required_sites=sites)
        if status.ready:
            return None
        return WEBARENA_SKIP_MESSAGE

    def is_mutating_task(self, task: Any) -> bool:
        t = _task_to_dict(task)
        spec = t.get("check_spec") or {}
        return bool(spec.get("mutates_state", False))

    def resolve_start_url(self, task: Any) -> str:
        return self.adapter.resolve_start_url(_task_to_dict(task))

    def reset_site(self, site: str, *, wait_ready_s: float = 60.0) -> dict[str, Any]:
        return self.adapter.reset_site(site, wait_ready_s=wait_ready_s)

    @contextlib.contextmanager
    def site_lease(
        self,
        task: Any,
        *,
        reset_before_write: bool = True,
        reset_after_write: bool = True,
        wait_ready_s: float = 60.0,
    ) -> Iterator[dict[str, Any]]:
        """Acquire per-site serialization lock for mutating tasks and reset cleanly."""
        t = _task_to_dict(task)
        site = str(t.get("target_app") or "webarena_shopping")
        mutates = self.is_mutating_task(t)
        lock = self._site_locks.setdefault(site, threading.RLock())

        if not mutates:
            yield {"site": site, "mutates_state": False, "start_url": self.resolve_start_url(t)}
            return

        with lock:
            reset_pre = None
            if reset_before_write:
                reset_pre = self.reset_site(site, wait_ready_s=wait_ready_s)
            try:
                yield {
                    "site": site,
                    "mutates_state": True,
                    "start_url": self.resolve_start_url(t),
                    "reset_before": reset_pre,
                }
            finally:
                if reset_after_write:
                    self.reset_site(site, wait_ready_s=wait_ready_s)

    def evaluate_task(
        self,
        task: Any,
        *,
        answer_text: str | None = None,
        state_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            return self.adapter.evaluate_submission(
                _task_to_dict(task),
                answer_text=answer_text,
                state_snapshot=state_snapshot,
            )
        except Exception as exc:
            return {
                "ok": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "error": f"TruthExtractionError: {exc}",
            }


# ======================================================================
# 3. Live-Web (18) + Live-CN (14) Cluster Manager (Wave A)
# ======================================================================


@dataclass
class LiveClusterPlan:
    task_id: str
    url: str
    cluster_window_s: int
    contender_order: list[str]
    snapshot_path: str | None = None
    status: str = "PENDING"  # "PENDING" | "OK" | "QUARANTINED" | "TASK_BROKEN"


class LiveClusterManager:
    """Manages per-task live web clusters, pre-flight quarantine/TASK_BROKEN breaker, and GT snapshots."""

    def __init__(
        self,
        snapshot_dir: Path | str,
        *,
        cluster_window_s: int = CLUSTER_WINDOW_S,
        http_fetcher: Callable[[str], tuple[int, str]] | None = None,
    ) -> None:
        self.snapshot_dir = Path(snapshot_dir)
        self.snapshotter = LiveGroundTruthSnapshotter(
            self.snapshot_dir,
            cluster_window_s=cluster_window_s,
            http_fetcher=http_fetcher,
        )
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}

    def plan_clusters(self, tasks: list[Any], contenders: list[str]) -> list[LiveClusterPlan]:
        task_dicts = [_task_to_dict(t) for t in tasks]
        raw_sched = self.snapshotter.build_per_task_schedule(task_dicts, contenders)
        by_id = {t["task_id"]: t for t in task_dicts}
        plans: list[LiveClusterPlan] = []
        for entry in raw_sched:
            tid = entry["task_id"]
            t = by_id[tid]
            url = str((t.get("check_spec") or {}).get("url") or t.get("start_path") or "")
            plans.append(
                LiveClusterPlan(
                    task_id=tid,
                    url=url,
                    cluster_window_s=int(entry["cluster_window_s"]),
                    contender_order=list(entry["contender_order"]),
                )
            )
        return plans

    def prepare_task_snapshot(
        self,
        task: Any,
        *,
        force_refresh: bool = False,
        now_epoch: int | None = None,
    ) -> dict[str, Any]:
        """Return a fresh frozen snapshot within the 15-min cluster window, or capture a new one."""
        t = _task_to_dict(task)
        tid = str(t["task_id"])
        with self._lock:
            if not force_refresh:
                cached = self._cache.get(tid) or self.snapshotter.load_snapshot(tid)
                if cached is not None and self.snapshotter.is_within_cluster_window(cached, now_epoch=now_epoch):
                    self._cache[tid] = cached
                    return cached
            try:
                snap = self.snapshotter.capture_task_snapshot(t)
            except TruthExtractionError as exc:
                snap = {
                    "schema_version": "l2-gt-snapshot-v2",
                    "task_id": tid,
                    "url": str((t.get("check_spec") or {}).get("url") or t.get("start_path") or ""),
                    "status": "TASK_BROKEN",
                    "error": str(exc),
                    "liveness": {
                        "task_id": tid,
                        "url": str((t.get("check_spec") or {}).get("url") or t.get("start_path") or ""),
                        "alive": False,
                        "status": "TASK_BROKEN",
                        "http_status": 0,
                        "reason": f"TruthExtractionError: {exc}",
                        "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "content_sha256": "",
                    },
                    "ground_truth": None,
                }
            self._cache[tid] = snap
            return snap

    def is_quarantined(self, snapshot: dict[str, Any] | None) -> bool:
        return not snapshot or snapshot.get("status") in ("QUARANTINED", "TASK_BROKEN")

    def is_task_broken(self, snapshot: dict[str, Any] | None) -> bool:
        return bool(snapshot) and snapshot.get("status") == "TASK_BROKEN"

    def evaluate_live_answer(
        self,
        task: Any,
        answer_text: str | None,
        *,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        t = _task_to_dict(task)
        tid = str(t["task_id"])
        snap = snapshot or self._cache.get(tid) or self.snapshotter.load_snapshot(tid)
        try:
            return self.snapshotter.evaluate_answer_against_snapshot(t, answer_text, snap)
        except TruthExtractionError as exc:
            return {
                "ok": False,
                "score": 0.0,
                "status": "TASK_BROKEN",
                "excluded_from_denominator": True,
                "reason": f"TruthExtractionError: {exc}",
                "check_details": [],
            }


# ======================================================================
# Unified Facade for `cli.py` / `pi_driver.py` Wiring
# ======================================================================


class ExternalTargetCoordinator:
    """Single entry point for `wire-and-sanitize` to plug all 4 external suites into `cli.py`."""

    EXTERNAL_SUITES = frozenset({"l1c_real_v2", "l1b_webarena", "l2a_live_web", "l2b_live_cn"})

    def __init__(
        self,
        snapshot_dir: Path | str,
        *,
        real_adapter: REALV2Adapter | None = None,
        webarena_manager: WebArenaWaveManager | None = None,
        live_manager: LiveClusterManager | None = None,
    ) -> None:
        self.real_adapter = real_adapter or REALV2Adapter()
        self.webarena = webarena_manager or WebArenaWaveManager()
        self.live = live_manager or LiveClusterManager(snapshot_dir)

    @classmethod
    def is_external_task(cls, task: Any) -> bool:
        t = _task_to_dict(task)
        return str(t.get("suite") or "") in cls.EXTERNAL_SUITES

    def create_real_v2_session(self, task: Any, *, run_id: str = "0") -> RealV2Session:
        return RealV2Session(task, run_id=run_id, adapter=self.real_adapter)
