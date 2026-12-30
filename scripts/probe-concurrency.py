#!/usr/bin/env python3
"""Concurrency ceiling ladder probe for Cra Browser Bench.

Supports two curves on macOS/Linux hosts (e.g. 32 GB+ workstation):
  - Curve A (--mode engine): No-LLM pure browser engine concurrency ladder.
    Launches isolated target endpoints + N concurrent browser instances per level
    (`cra_mcp_std`, `playwright_mcp_std`, `chrome_devtools_mcp_std`), executing real multi-step
    load -> snapshot -> cross-talk check -> DOM interact -> teardown while sampling
    RSS, available RAM, macOS compressor, Swap growth rate, CPU, latency degradation,
    failures/crashes, and orphan PIDs. Trips a safety circuit breaker immediately on
    swap surges, low memory, crashes, or failures and reaps all spawned process groups.
  - Curve B (--mode e2e): Real `pi` + LLM end-to-end concurrency fidelity ladder.
    Invokes the real `cra_bench` runner (`TargetLauncher`, `PortLeaseManager`,
    `ProcessRegistry`, `MemoryBackpressureController`, `run_contender_task`) on a
    fixed lightweight local task set across concurrency levels and compares |delta Pass|,
    normalized s/turn ratio, timeout rate, infra errors, memory/swap, and backpressure
    triggers against baseline to determine:
      * Fair Max Concurrency: infra_errors=0, orphan=0, |delta Pass|<=5pp,
        s/turn ratio<=1.15, swap_delta_mb<=256
      * Hard Ceiling: highest level before timeout spike, backpressure throttling,
        severe slowdown, crash, or circuit breaker trip.

All generated JSON and Markdown reports are automatically sanitized (no OS usernames,
absolute user paths, hostnames, API keys, or internal gateway names).
"""

from __future__ import annotations

import argparse
import getpass
import http.server
import json
import math
import os
import queue
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import psutil

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cra_bench.config import BenchConfig, load_bench_config
from cra_bench.harness.contenders import (
    CraIsolatedInstance,
    build_contender_launch_plan,
    get_contender_spec,
    resolve_cra_executable,
)
from cra_bench.harness.pi_driver import run_contender_task
from cra_bench.harness.pool import (
    DEFAULT_MAX_FAMILY_SLOTS,
    MemoryBackpressureController,
    SystemSample,
    TokenBucketRateLimiter,
    build_interleaved_schedule,
    evaluate_parity_gate,
    resolve_engine_family,
)
from cra_bench.harness.ports import PortLeaseManager
from cra_bench.harness.sandbox import ProcessRegistry, RunSandbox
from cra_bench.models import RunRecord, TaskSpec, Wave

try:
    from cra_bench.harness.pool import _macos_compressor_gb
except Exception:  # pragma: no cover

    def _macos_compressor_gb() -> float:
        return 0.0


try:
    from targets.launcher import APP_REGISTRY as LOCAL_TARGET_APPS
    from targets.launcher import TargetLauncher
except Exception:  # pragma: no cover
    LOCAL_TARGET_APPS = {}
    TargetLauncher = None  # type: ignore[assignment]


GENERIC_TOKENS: frozenset[str] = frozenset(
    {
        "root",
        "admin",
        "user",
        "users",
        "runner",
        "ubuntu",
        "debian",
        "alpine",
        "nobody",
        "localhost",
        "home",
        "mac",
        "host",
        "dev",
        "test",
        "builder",
        "docker",
    }
)

DEFAULT_ENGINE_CONTENDERS = ("cra_mcp_std", "playwright_mcp_std", "chrome_devtools_mcp_std")
DEFAULT_E2E_MIXED_CONTENDERS = (
    "cra_mcp_std",
    "cra_mcp_repl",
    "cra_cli_std",
    "cra_cli_repl",
    "playwright_mcp_std",
    "chrome_devtools_mcp_std",
    "browser_use_mcp_repl",
    "agent_browser_std",
    "ardia_repl",
    "egolite_repl",
)
DEFAULT_E2E_TASKS = ("ardia_01_booking_wizard", "xinglan_01_approval_chain")
DEFAULT_ENGINE_LEVELS = (4, 8, 12, 16, 20, 24)
DEFAULT_E2E_LEVELS = (2, 4, 6, 8, 10, 12)


def resolve_contenders_arg(raw: str, *, mode: str = "e2e") -> list[str]:
    """Resolve `--contenders` tokens, expanding `all`/`mixed` to the full multi-family lineup."""
    tokens = [c.strip() for c in raw.split(",") if c.strip()]
    if len(tokens) == 1 and tokens[0].lower() in {"all", "mixed"}:
        if mode == "engine":
            return list(DEFAULT_ENGINE_CONTENDERS)
        return list(DEFAULT_E2E_MIXED_CONTENDERS)
    return tokens


# ---------------------------------------------------------------------------
# Sanitization helpers
# ---------------------------------------------------------------------------


def _collect_runtime_sensitive_terms() -> list[str]:
    candidates: list[str] = []
    try:
        candidates.append(getpass.getuser())
    except Exception:
        pass
    for key in ("USER", "LOGNAME"):
        val = os.environ.get(key, "")
        if val:
            candidates.append(val)
    try:
        home_name = Path.home().name
        if home_name:
            candidates.append(home_name)
    except Exception:
        pass
    try:
        hn = socket.gethostname()
        if hn:
            candidates.append(hn)
            short = hn.split(".")[0]
            if short and short != hn:
                candidates.append(short)
    except Exception:
        pass

    seen: set[str] = set()
    out: list[str] = []
    for raw in candidates:
        term = raw.strip()
        low = term.lower()
        if len(term) < 3 or low in GENERIC_TOKENS or low in seen:
            continue
        seen.add(low)
        out.append(term)
    return out


def sanitize_text(
    text: str,
    *,
    extra_secrets: list[str] | None = None,
    repo_root: Path | None = None,
    sandbox_root: Path | str | None = None,
) -> str:
    """Scrub usernames, absolute home/repo paths, hostnames, and API secrets."""
    out = text
    for secret in extra_secrets or []:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "[REDACTED]")

    # Replace explicit roots before generic path regexes.
    if repo_root is not None:
        for variant in (str(repo_root), os.path.realpath(str(repo_root))):
            if variant:
                out = out.replace(variant, "<repo>")
    if sandbox_root is not None:
        sr = str(sandbox_root)
        for variant in (sr, os.path.realpath(sr)):
            if variant:
                out = out.replace(variant, "<sandbox>")
    try:
        home_str = str(Path.home())
        if home_str:
            out = out.replace(home_str, "<home>")
    except Exception:
        pass

    # Structural path & token scrubbing.
    out = re.sub(r"/(?:Users|home)/[A-Za-z0-9._-]+", "<home>", out)
    out = re.sub(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+", "<home>", out)
    out = re.sub(r"[A-Za-z]:/Users/[A-Za-z0-9._-]+", "<home>", out)
    out = re.sub(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{12,}", "[REDACTED_KEY]", out)
    out = re.sub(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1[REDACTED]", out)
    out = re.sub(
        r"https?://[A-Za-z0-9.-]+\.(?:local|internal|corp|intra|lan|home\.arpa)(?::\d+)?",
        "https://[REDACTED_HOST]",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        "[REDACTED_EMAIL]",
        out,
    )

    for term in _collect_runtime_sensitive_terms():
        out = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])",
            "[REDACTED]",
            out,
            flags=re.IGNORECASE,
        )
    return out


def sanitize_payload(
    obj: Any,
    *,
    extra_secrets: list[str] | None = None,
    repo_root: Path | None = None,
    sandbox_root: Path | str | None = None,
) -> Any:
    """Recursively sanitize JSON-serializable payloads."""
    if isinstance(obj, str):
        return sanitize_text(
            obj,
            extra_secrets=extra_secrets,
            repo_root=repo_root,
            sandbox_root=sandbox_root,
        )
    if isinstance(obj, dict):
        return {
            str(k): sanitize_payload(
                v,
                extra_secrets=extra_secrets,
                repo_root=repo_root,
                sandbox_root=sandbox_root,
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [
            sanitize_payload(
                v,
                extra_secrets=extra_secrets,
                repo_root=repo_root,
                sandbox_root=sandbox_root,
            )
            for v in obj
        ]
    if isinstance(obj, tuple):
        return [
            sanitize_payload(
                v,
                extra_secrets=extra_secrets,
                repo_root=repo_root,
                sandbox_root=sandbox_root,
            )
            for v in obj
        ]
    if isinstance(obj, Path):
        return sanitize_text(
            str(obj),
            extra_secrets=extra_secrets,
            repo_root=repo_root,
            sandbox_root=sandbox_root,
        )
    return obj


# ---------------------------------------------------------------------------
# Numeric & parsing helpers
# ---------------------------------------------------------------------------


def parse_levels(raw: str) -> list[int]:
    levels: list[int] = []
    for part in raw.split(","):
        s = part.strip()
        if not s:
            continue
        val = int(s)
        if val <= 0:
            raise ValueError(f"Concurrency level must be >= 1, got {val}")
        if val not in levels:
            levels.append(val)
    if not levels:
        raise ValueError("At least one concurrency level is required")
    return sorted(levels)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(float(ordered[idx]), 3)


def collect_host_info() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    return {
        "platform": sys.platform,
        "cpu_count": int(os.cpu_count() or 1),
        "total_ram_gb": round(vm.total / (1024 ** 3), 1),
    }


def _rss_tree_mb_for_pids(root_pids: list[int]) -> float:
    seen: set[int] = set()
    total = 0
    for pid in root_pids:
        if pid <= 0:
            continue
        try:
            root = psutil.Process(pid)
            procs = [root, *root.children(recursive=True)]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        for p in procs:
            if p.pid in seen:
                continue
            seen.add(p.pid)
            try:
                total += p.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    return round(total / (1024 * 1024), 2)


# ---------------------------------------------------------------------------
# Telemetry sampler & safety circuit breaker
# ---------------------------------------------------------------------------


@dataclass
class HostTelemetrySample:
    ts_s: float
    mem_total_mb: float
    mem_available_mb: float
    mem_free_pct: float
    compressor_gb: float
    swap_used_mb: float
    swap_delta_mb: float
    swap_growth_rate_mb_s: float
    cpu_pct: float
    load1_per_cpu: float
    tracked_rss_mb: float


@dataclass
class CircuitBreakerConfig:
    min_mem_free_pct: float = 12.0
    max_compressor_gb: float = 24.0
    max_swap_rate_mb_s: float = 40.0
    max_swap_delta_mb: float = 4096.0
    max_fail_rate: float = 0.0
    abort_on_crash: bool = True
    consecutive_bad_frames: int = 2


@dataclass
class TelemetrySummary:
    sample_count: int = 0
    baseline_swap_mb: float = 0.0
    peak_swap_mb: float = 0.0
    swap_delta_mb: float = 0.0
    max_swap_rate_mb_s: float = 0.0
    peak_tracked_rss_mb: float = 0.0
    min_mem_available_mb: float = 0.0
    min_mem_free_pct: float = 100.0
    max_compressor_gb: float = 0.0
    peak_cpu_pct: float = 0.0
    avg_cpu_pct: float = 0.0
    peak_load1_per_cpu: float = 0.0


def evaluate_breaker_sample(
    sample: HostTelemetrySample,
    cfg: CircuitBreakerConfig,
) -> tuple[str | None, bool]:
    """Return `(reason, severe_immediate)` if a sample violates safety thresholds."""
    if sample.mem_free_pct < min(8.0, cfg.min_mem_free_pct):
        return (
            f"critical_low_memory(free={sample.mem_free_pct:.1f}%<{min(8.0, cfg.min_mem_free_pct):.1f}%)",
            True,
        )
    if sample.swap_growth_rate_mb_s > cfg.max_swap_rate_mb_s * 2.0:
        return (
            f"swap_surge(rate={sample.swap_growth_rate_mb_s:.1f}MB/s>{cfg.max_swap_rate_mb_s * 2.0:.1f}MB/s)",
            True,
        )
    if sample.mem_free_pct < cfg.min_mem_free_pct:
        return (
            f"low_memory(free={sample.mem_free_pct:.1f}%<{cfg.min_mem_free_pct:.1f}%)",
            False,
        )
    if sample.compressor_gb > cfg.max_compressor_gb:
        return (
            f"high_compressor({sample.compressor_gb:.2f}GB>{cfg.max_compressor_gb:.2f}GB)",
            False,
        )
    if sample.swap_growth_rate_mb_s > cfg.max_swap_rate_mb_s:
        return (
            f"swap_rate_exceeded({sample.swap_growth_rate_mb_s:.1f}MB/s>{cfg.max_swap_rate_mb_s:.1f}MB/s)",
            False,
        )
    if sample.swap_delta_mb > cfg.max_swap_delta_mb:
        return (
            f"swap_delta_exceeded({sample.swap_delta_mb:.1f}MB>{cfg.max_swap_delta_mb:.1f}MB)",
            False,
        )
    return None, False


class HostSampler:
    """Background host telemetry sampler with optional live circuit breaker."""

    def __init__(
        self,
        *,
        interval_s: float = 0.5,
        breaker: CircuitBreakerConfig | None = None,
        on_trip: Callable[[str], None] | None = None,
        pid_provider: Callable[[], list[int]] | None = None,
    ) -> None:
        self.interval_s = max(0.1, interval_s)
        self.breaker = breaker
        self.on_trip = on_trip
        self.pid_provider = pid_provider
        self._lock = threading.Lock()
        self._tracked_pids: set[int] = set()
        self._samples: list[HostTelemetrySample] = []
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._baseline_swap_mb: float = 0.0
        self._last_swap_mb: float | None = None
        self._last_ts: float | None = None
        self._bad_frames = 0
        self.tripped_reason: str | None = None

    def register_pid(self, pid: int) -> None:
        if pid > 0:
            with self._lock:
                self._tracked_pids.add(pid)

    def unregister_pid(self, pid: int) -> None:
        with self._lock:
            self._tracked_pids.discard(pid)

    def _take_sample(self) -> HostTelemetrySample:
        now = time.monotonic()
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        swap_mb = sw.used / (1024 * 1024)
        swap_rate = 0.0
        if self._last_swap_mb is not None and self._last_ts is not None:
            dt = max(0.1, now - self._last_ts)
            swap_rate = max(0.0, (swap_mb - self._last_swap_mb) / dt)
        self._last_swap_mb = swap_mb
        self._last_ts = now

        ncpu = max(1, os.cpu_count() or 1)
        try:
            load1 = os.getloadavg()[0]
        except OSError:
            load1 = 0.0

        with self._lock:
            pids = list(self._tracked_pids)
        if self.pid_provider is not None:
            try:
                for p in self.pid_provider():
                    if p > 0 and p not in pids:
                        pids.append(p)
            except Exception:
                pass
        tracked_rss = _rss_tree_mb_for_pids(pids)
        cpu_pct = float(psutil.cpu_percent(interval=None))

        return HostTelemetrySample(
            ts_s=round(now, 3),
            mem_total_mb=round(vm.total / (1024 * 1024), 1),
            mem_available_mb=round(vm.available / (1024 * 1024), 1),
            mem_free_pct=round((vm.available / max(1, vm.total)) * 100.0, 2),
            compressor_gb=_macos_compressor_gb(),
            swap_used_mb=round(swap_mb, 2),
            swap_delta_mb=round(max(0.0, swap_mb - self._baseline_swap_mb), 2),
            swap_growth_rate_mb_s=round(swap_rate, 2),
            cpu_pct=round(cpu_pct, 1),
            load1_per_cpu=round(load1 / ncpu, 3),
            tracked_rss_mb=tracked_rss,
        )

    def start(self) -> None:
        psutil.cpu_percent(interval=None)
        sw = psutil.swap_memory()
        self._baseline_swap_mb = sw.used / (1024 * 1024)
        self._last_swap_mb = self._baseline_swap_mb
        self._last_ts = time.monotonic()
        self._samples.append(self._take_sample())
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(self.interval_s):
                sample = self._take_sample()
                trip_now: str | None = None
                with self._lock:
                    self._samples.append(sample)
                    if self.breaker is not None and self.tripped_reason is None:
                        reason, severe = evaluate_breaker_sample(sample, self.breaker)
                        if reason is not None:
                            self._bad_frames += 1
                            if severe or self._bad_frames >= self.breaker.consecutive_bad_frames:
                                self.tripped_reason = reason
                                trip_now = reason
                        else:
                            self._bad_frames = 0
                if trip_now and self.on_trip is not None:
                    self.on_trip(trip_now)

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self) -> TelemetrySummary:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        final_sample = self._take_sample()
        with self._lock:
            self._samples.append(final_sample)
            samples = list(self._samples)
        return summarize_samples(samples, self._baseline_swap_mb)


def summarize_samples(samples: list[HostTelemetrySample], baseline_swap_mb: float) -> TelemetrySummary:
    if not samples:
        return TelemetrySummary(baseline_swap_mb=round(baseline_swap_mb, 2))
    peak_swap = max(s.swap_used_mb for s in samples)
    return TelemetrySummary(
        sample_count=len(samples),
        baseline_swap_mb=round(baseline_swap_mb, 2),
        peak_swap_mb=round(peak_swap, 2),
        swap_delta_mb=round(max(0.0, peak_swap - baseline_swap_mb), 2),
        max_swap_rate_mb_s=round(max(s.swap_growth_rate_mb_s for s in samples), 2),
        peak_tracked_rss_mb=round(max(s.tracked_rss_mb for s in samples), 2),
        min_mem_available_mb=round(min(s.mem_available_mb for s in samples), 1),
        min_mem_free_pct=round(min(s.mem_free_pct for s in samples), 2),
        max_compressor_gb=round(max(s.compressor_gb for s in samples), 3),
        peak_cpu_pct=round(max(s.cpu_pct for s in samples), 1),
        avg_cpu_pct=round(sum(s.cpu_pct for s in samples) / len(samples), 1),
        peak_load1_per_cpu=round(max(s.load1_per_cpu for s in samples), 3),
    )


# ---------------------------------------------------------------------------
# Curve A isolated multi-step target server
# ---------------------------------------------------------------------------


def _build_probe_html(inst_idx: int, marker: str, rows: int = 80) -> bytes:
    row_html = "".join(
        f"<li data-row='{i}'>Row {i} — payload {marker[:8]}-{i:03d}</li>" for i in range(rows)
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Probe-{inst_idx}-{marker}</title>
</head>
<body>
  <h1 id="probe-marker">{marker}</h1>
  <p id="probe-status">READY:{marker}</p>
  <label for="probe-input">Token</label>
  <input id="probe-input" type="text" aria-label="Probe input" placeholder="Enter token" />
  <button id="probe-inc" type="button" aria-label="Increment counter">Increment</button>
  <button id="probe-submit" type="button" aria-label="Submit probe">Submit</button>
  <span id="probe-count">0</span>
  <ul id="probe-rows">{row_html}</ul>
  <script>
    localStorage.setItem('probe_marker', {json.dumps(marker)});
    let count = 0;
    const countEl = document.getElementById('probe-count');
    const statusEl = document.getElementById('probe-status');
    const inputEl = document.getElementById('probe-input');
    document.getElementById('probe-inc').addEventListener('click', () => {{
      count += 1;
      countEl.textContent = String(count);
      statusEl.textContent = 'COUNT:' + count + ':' + {json.dumps(marker)};
    }});
    document.getElementById('probe-submit').addEventListener('click', async () => {{
      const val = inputEl.value || '';
      const payload = {{ idx: {inst_idx}, count, value: val, marker: {json.dumps(marker)} }};
      try {{
        const res = await fetch('/api/submit', {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify(payload),
        }});
        if (res.ok) {{
          statusEl.textContent = 'SUBMITTED:' + count + ':' + val + ':' + {json.dumps(marker)};
        }} else {{
          statusEl.textContent = 'ERROR:' + res.status;
        }}
      }} catch (err) {{
        statusEl.textContent = 'FETCH_ERR';
      }}
    }});
  </script>
</body>
</html>"""
    return html.encode("utf-8")


class ProbeTargetServer:
    """Ephemeral isolated multi-step HTTP target for Curve A engine probing."""

    def __init__(self, instances: int, rows_per_page: int = 80) -> None:
        self.instances = instances
        self.rows_per_page = rows_per_page
        self.markers: dict[int, str] = {
            i: f"CB_ISO_{i}_{secrets.token_hex(4)}" for i in range(instances)
        }
        self._lock = threading.Lock()
        self.submissions: dict[int, dict[str, Any]] = {}
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def start(self) -> int:
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.startswith("/inst/"):
                    raw_idx = self.path.split("/inst/", 1)[1].split("?", 1)[0].split("/", 1)[0]
                    try:
                        idx = int(raw_idx)
                    except ValueError:
                        self.send_response(400)
                        self.end_headers()
                        return
                    marker = parent.markers.get(idx)
                    if not marker:
                        self.send_response(404)
                        self.end_headers()
                        return
                    body = _build_probe_html(idx, marker, rows=parent.rows_per_page)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/health":
                    body = b'{"ok":true}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                if self.path == "/api/submit":
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    try:
                        payload = json.loads(raw.decode("utf-8"))
                        idx = int(payload.get("idx", -1))
                        with parent._lock:
                            parent.submissions[idx] = payload
                        body = json.dumps({"ok": True}).encode("utf-8")
                        self.send_response(200)
                    except Exception:
                        body = json.dumps({"ok": False}).encode("utf-8")
                        self.send_response(400)
                    try:
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    return
                try:
                    self.send_response(404)
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError):
                    return

            def log_message(self, *_args: Any) -> None:
                pass

        class _ProbeHTTPServer(http.server.ThreadingHTTPServer):
            request_queue_size = 64

        self._httpd = _ProbeHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def url_for(self, idx: int) -> str:
        return f"http://127.0.0.1:{self.port}/inst/{idx}"

    def submission_for(self, idx: int) -> dict[str, Any] | None:
        with self._lock:
            return self.submissions.get(idx)

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


# ---------------------------------------------------------------------------
# Stdio JSON-RPC MCP client (for Playwright MCP & Chrome DevTools MCP)
# ---------------------------------------------------------------------------


class StdioMcpClient:
    """Timeout-safe NDJSON stdio JSON-RPC 2.0 client for MCP browser servers."""

    def __init__(
        self,
        cmd: list[str],
        *,
        env: dict[str, str],
        cwd: Path,
        registry: ProcessRegistry | None = None,
        run_id: str = "probe",
        client_name: str = "cra-bench-concurrency-probe",
        timeout_s: float = 30.0,
    ) -> None:
        self.cmd = list(cmd)
        self.timeout_s = timeout_s
        self.registry = registry
        self.run_id = run_id
        self._lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._msg_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int = 0
        self.start_time: float = 0.0
        self.boot_s: float = 0.0

        t0 = time.monotonic()
        self.process = subprocess.Popen(
            self.cmd,
            env=env,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        if self.registry is not None:
            self.pgid, self.start_time = self.registry.register(
                self.process.pid, kind="stdio_mcp", run_id=self.run_id
            )
        else:
            try:
                self.pgid = os.getpgid(self.process.pid)
                self.start_time = float(psutil.Process(self.process.pid).create_time())
            except Exception:
                self.pgid = self.process.pid
                self.start_time = time.time()

        self._reader_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_thread.start()

        init_resp = self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": "0.1.0"},
            },
            timeout_s=timeout_s,
        )
        if "error" in init_resp:
            raise RuntimeError(f"MCP initialize error: {init_resp['error']}")
        self.notify("notifications/initialized")
        self.boot_s = round(time.monotonic() - t0, 4)

    def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        try:
            for raw in self.process.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    if isinstance(msg, dict):
                        self._msg_queue.put(msg)
                except json.JSONDecodeError:
                    continue
        finally:
            self._msg_queue.put(None)

    def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        for raw in self.process.stderr:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self._stderr_tail.append(line[:200])
                if len(self._stderr_tail) > 10:
                    self._stderr_tail.pop(0)

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        eff_timeout = timeout_s if timeout_s is not None else self.timeout_s
        with self._lock:
            if self._closed or self.process is None or self.process.stdin is None:
                raise RuntimeError("StdioMcpClient is closed")
            self._next_id += 1
            req_id = self._next_id
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            try:
                self.process.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                self.process.stdin.flush()
            except BrokenPipeError as exc:
                tail = " | ".join(self._stderr_tail[-3:])
                raise RuntimeError(f"MCP broken pipe on {method} ({tail})") from exc

            deadline = time.monotonic() + eff_timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"MCP timeout ({eff_timeout:.1f}s) waiting for {method}")
                try:
                    msg = self._msg_queue.get(timeout=remaining)
                except queue.Empty as exc:
                    raise TimeoutError(f"MCP timeout ({eff_timeout:.1f}s) waiting for {method}") from exc
                if msg is None:
                    tail = " | ".join(self._stderr_tail[-3:])
                    raise EOFError(f"MCP stdout closed while waiting for {method} ({tail})")
                if msg.get("id") == req_id:
                    return msg

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            if self._closed or self.process is None or self.process.stdin is None:
                return
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            try:
                self.process.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                self.process.stdin.flush()
            except OSError:
                pass

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout_s=timeout_s)
        if "error" in resp:
            raise RuntimeError(f"MCP tool {name} error: {resp['error']}")
        result = resp.get("result") or {}
        if result.get("isError"):
            txt = _extract_mcp_text(resp)
            raise RuntimeError(f"MCP tool {name} returned isError: {txt[:180]}")
        return resp

    def list_tools(self) -> list[dict[str, Any]]:
        resp = self.request("tools/list", {})
        return list((resp.get("result") or {}).get("tools", []))

    def rss_tree_mb(self) -> float:
        if self.process is None or self.process.poll() is not None:
            return 0.0
        return _rss_tree_mb_for_pids([self.process.pid])

    def close(self) -> bool:
        with self._lock:
            if self._closed:
                return True
            self._closed = True
        clean = True
        if self.process is not None:
            pid = self.process.pid
            pgid = self.pgid or pid
            try:
                if self.process.stdin:
                    self.process.stdin.close()
            except OSError:
                pass
            clean = ProcessRegistry.terminate_group(pid, pgid, self.start_time, term_grace_s=3.0)
            try:
                self.process.wait(timeout=1.0)
            except Exception:
                pass
            if self.registry is not None:
                self.registry.unregister(pid)
            self.process = None
        return clean


def _extract_mcp_text(resp: dict[str, Any]) -> str:
    result = resp.get("result") or {}
    parts = [
        str(item.get("text", ""))
        for item in result.get("content", [])
        if isinstance(item, dict) and item.get("type") == "text"
    ]
    return "\n".join(parts)


def _extract_tab_id(resp: dict[str, Any]) -> str | None:
    sc = (resp.get("result") or {}).get("structuredContent") or {}
    if isinstance(sc, dict):
        tid = sc.get("tabId") or sc.get("id")
        if tid:
            return str(tid)
    txt = _extract_mcp_text(resp).strip()
    if txt:
        try:
            parsed = json.loads(txt)
            if isinstance(parsed, dict):
                tid = parsed.get("tabId") or parsed.get("id")
                if tid:
                    return str(tid)
        except Exception:
            pass
    return None


def _extract_snapshot_ref(snapshot_text: str, label: str, style: str = "playwright") -> str | None:
    """Extract an element ref/uid matching an accessible label from a snapshot."""
    escaped = re.escape(label)
    if style == "playwright":
        # e.g. - textbox "Probe input" [ref=e12]
        m = re.search(rf"{escaped}[^\n]*\[ref=([^\]]+)\]", snapshot_text, re.IGNORECASE)
        return m.group(1).strip() if m else None
    if style == "chrome_devtools":
        # e.g. uid=1_5 textbox "Probe input"
        m = re.search(rf"uid=([^\s]+)[^\n]*{escaped}", snapshot_text, re.IGNORECASE)
        return m.group(1).strip() if m else None
    return None


def _is_crash_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "broken pipe",
            "stdout closed",
            "eof",
            "exited early",
            "segfault",
            "sigkill",
            "oom",
            "crashed",
            "target closed",
        )
    )


# ---------------------------------------------------------------------------
# Curve A execution (No-LLM pure engine ceiling)
# ---------------------------------------------------------------------------


@dataclass
class EngineInstanceResult:
    instance_index: int
    ok: bool = False
    crashed: bool = False
    crosstalk_detected: bool = False
    server_verified: bool = False
    clean_exit: bool = True
    boot_s: float = 0.0
    step_latencies_ms: dict[str, float] = field(default_factory=dict)
    total_s: float = 0.0
    peak_rss_mb: float = 0.0
    interact_mode: str = "js_fallback"
    error: str | None = None


@dataclass
class EngineLevelReport:
    contender: str
    level: int
    status: str  # "OK" | "TRIPPED" | "FAILED" | "SKIPPED"
    requested: int
    started: int
    succeeded: int
    failed: int
    crashed: int
    crosstalk_failures: int
    server_verified_count: int
    fail_rate: float
    boot_avg_s: float
    boot_p95_s: float
    boot_max_s: float
    step_avg_ms: float
    step_p95_ms: float
    step_degradation_ratio: float
    level_wall_s: float
    orphan_count: int
    telemetry: TelemetrySummary
    circuit_breaker_tripped: bool = False
    tripped_reason: str | None = None
    sample_errors: list[str] = field(default_factory=list)


def _run_cra_engine_instance(
    idx: int,
    *,
    exe: Path,
    url: str,
    expected_marker: str,
    other_markers: list[str],
    sandbox: RunSandbox,
    registry: ProcessRegistry,
    barrier: threading.Barrier | None,
    abort_event: threading.Event,
    sampler: HostSampler,
    step_timeout_s: float,
) -> EngineInstanceResult:
    res = EngineInstanceResult(instance_index=idx)
    t_total = time.monotonic()
    inst = CraIsolatedInstance(
        executable=exe,
        data_dir=sandbox.root_dir / "cra",
        downloads_dir=sandbox.download_dir,
        allows_repl=False,
        allows_scripts=True,
        registry=registry,
        run_id=sandbox.run_id,
        heartbeat_interval_s=5.0,
    )
    client = None
    pid = 0
    try:
        if abort_event.is_set():
            res.error = "aborted_by_circuit_breaker"
            return res

        inst.start(boot_timeout_s=step_timeout_s)
        res.boot_s = inst.boot_s
        if inst.process is not None:
            pid = inst.process.pid
            sampler.register_pid(pid)

        client = inst.connect_client(client_name=f"probe-eng-{idx}")

        if barrier is not None and not abort_event.is_set():
            try:
                barrier.wait(timeout=min(45.0, step_timeout_s + 15.0))
            except threading.BrokenBarrierError:
                pass
        if abort_event.is_set():
            res.error = "aborted_by_circuit_breaker"
            return res

        # Step 1: open page windowless
        t0 = time.perf_counter()
        open_resp = client.call_tool("tab_open", {"url": url, "windowless": True})
        res.step_latencies_ms["navigate"] = round((time.perf_counter() - t0) * 1000.0, 2)
        tab_id = _extract_tab_id(open_resp)
        if not tab_id:
            tabs_resp = client.call_tool("tabs_list", {})
            tabs_txt = _extract_mcp_text(tabs_resp)
            m = re.search(r'"(?:tabId|id)"\s*:\s*"([^"]+)"', tabs_txt)
            if m:
                tab_id = m.group(1)
        if not tab_id:
            raise RuntimeError("Cra tab_open did not return tabId")

        # Brief settle so localStorage script executes.
        time.sleep(0.25)

        # Step 2: snapshot + isolation check
        t1 = time.perf_counter()
        snap_resp = client.call_tool("page_snapshot", {"tabId": tab_id})
        snap_txt = _extract_mcp_text(snap_resp)
        res.step_latencies_ms["snapshot"] = round((time.perf_counter() - t1) * 1000.0, 2)
        if expected_marker not in snap_txt:
            # One short retry for async load
            time.sleep(0.35)
            snap_resp = client.call_tool("page_snapshot", {"tabId": tab_id})
            snap_txt = _extract_mcp_text(snap_resp)
        if any(om in snap_txt for om in other_markers):
            res.crosstalk_detected = True
            raise RuntimeError("cross-talk detected in Cra snapshot")
        if expected_marker not in snap_txt:
            raise RuntimeError("expected marker missing from Cra snapshot")

        # Step 3: multi-step DOM interaction
        token = f"tok_{idx}_{secrets.token_hex(2)}"
        t2 = time.perf_counter()
        client.call_tool(
            "page_evaluate",
            {
                "tabId": tab_id,
                "expression": (
                    "(() => {"
                    " const inp = document.getElementById('probe-input');"
                    f" inp.value = {json.dumps(token)};"
                    " inp.dispatchEvent(new Event('input', {bubbles:true}));"
                    " document.getElementById('probe-inc').click();"
                    " document.getElementById('probe-inc').click();"
                    " document.getElementById('probe-submit').click();"
                    " return document.getElementById('probe-count').textContent;"
                    "})()"
                ),
            },
        )
        res.interact_mode = "page_evaluate"
        res.step_latencies_ms["interact"] = round((time.perf_counter() - t2) * 1000.0, 2)

        # Step 4: verify updated DOM
        time.sleep(0.2)
        t3 = time.perf_counter()
        verify_resp = client.call_tool("page_read", {"tabId": tab_id})
        verify_txt = _extract_mcp_text(verify_resp)
        res.step_latencies_ms["verify"] = round((time.perf_counter() - t3) * 1000.0, 2)
        if f"SUBMITTED:2:{token}:{expected_marker}" not in verify_txt:
            raise RuntimeError("post-interact submitted marker missing in Cra page_read")

        res.peak_rss_mb = inst.rss_tree_mb()
        res.ok = True
    except Exception as exc:
        res.error = str(exc)[:220]
        res.crashed = _is_crash_error(exc)
    finally:
        t_td = time.perf_counter()
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        res.clean_exit = inst.stop()
        res.step_latencies_ms["teardown"] = round((time.perf_counter() - t_td) * 1000.0, 2)
        if pid > 0:
            sampler.unregister_pid(pid)
        sandbox.cleanup()
        res.total_s = round(time.monotonic() - t_total, 3)
    return res


def _run_chromium_mcp_engine_instance(
    idx: int,
    *,
    contender_id: str,
    config: BenchConfig,
    repo_root: Path,
    url: str,
    expected_marker: str,
    other_markers: list[str],
    sandbox: RunSandbox,
    registry: ProcessRegistry,
    barrier: threading.Barrier | None,
    abort_event: threading.Event,
    sampler: HostSampler,
    step_timeout_s: float,
) -> EngineInstanceResult:
    res = EngineInstanceResult(instance_index=idx)
    t_total = time.monotonic()
    plan = build_contender_launch_plan(
        contender_id,
        config=config,
        sandbox=sandbox,
        harness_mode="native-parity",
        repo_root=repo_root,
    )
    if not plan.available or not plan.mcp_config:
        res.error = plan.skip_reason or f"{contender_id} unavailable"
        return res

    client: StdioMcpClient | None = None
    pid = 0
    is_pw = contender_id == "playwright_mcp_std"

    try:
        if abort_event.is_set():
            res.error = "aborted_by_circuit_breaker"
            return res

        client = StdioMcpClient(
            cmd=list(plan.mcp_config["command"]),
            env=dict(plan.mcp_config["env"]),
            cwd=Path(plan.mcp_config["cwd"]),
            registry=registry,
            run_id=sandbox.run_id,
            timeout_s=step_timeout_s,
        )
        res.boot_s = client.boot_s
        if client.process is not None:
            pid = client.process.pid
            sampler.register_pid(pid)

        if barrier is not None and not abort_event.is_set():
            try:
                barrier.wait(timeout=min(45.0, step_timeout_s + 15.0))
            except threading.BrokenBarrierError:
                pass
        if abort_event.is_set():
            res.error = "aborted_by_circuit_breaker"
            return res

        # Inspect live tool schema once so both old and upgraded MCP versions work identically.
        tool_schemas: dict[str, dict[str, Any]] = {}
        try:
            for t in client.list_tools():
                if isinstance(t, dict) and t.get("name"):
                    tool_schemas[str(t["name"])] = dict(t.get("inputSchema") or {})
        except Exception:
            pass

        def _pw_target_key(tool_name: str) -> str:
            props = (tool_schemas.get(tool_name) or {}).get("properties") or {}
            return "target" if "target" in props else "ref"

        cdt_needs_page_id = "pageId" in ((tool_schemas.get("navigate_page") or {}).get("properties") or {})
        cdt_page_id: int | None = None

        # Step 1: navigate
        t0 = time.perf_counter()
        if is_pw:
            client.call_tool("browser_navigate", {"url": url})
        elif cdt_needs_page_id:
            def _pick_page_id(text: str, target_url: str) -> int | None:
                # Prefer the line containing the navigated URL.
                for line in text.splitlines():
                    if target_url in line:
                        m = re.search(r'"pageId"\s*:\s*(\d+)', line) or re.match(r"\s*(\d+)\s*:", line)
                        if m:
                            return int(m.group(1))
                # Otherwise take the last numeric page id (newly created tab).
                matches = re.findall(r'"pageId"\s*:\s*(\d+)', text)
                if matches:
                    return int(matches[-1])
                line_matches = re.findall(r"(?:^|\n)\s*(\d+)\s*:", text)
                if line_matches:
                    return int(line_matches[-1])
                return None

            lp_resp = client.call_tool("new_page", {"url": url})
            lp_txt = _extract_mcp_text(lp_resp)
            cdt_page_id = _pick_page_id(lp_txt, url)
            if cdt_page_id is None:
                lp2 = client.call_tool("list_pages", {})
                lp2_txt = _extract_mcp_text(lp2)
                cdt_page_id = _pick_page_id(lp2_txt, url)
            if cdt_page_id is None:
                raise RuntimeError(f"chrome_devtools_mcp_std did not return numeric pageId: {lp_txt[:120]}")
        else:
            client.call_tool("navigate_page", {"url": url})
        res.step_latencies_ms["navigate"] = round((time.perf_counter() - t0) * 1000.0, 2)

        # Step 2: snapshot + isolation check
        t1 = time.perf_counter()
        snap_tool = "browser_snapshot" if is_pw else "take_snapshot"
        snap_args = {} if (is_pw or cdt_page_id is None) else {"pageId": cdt_page_id}
        snap_resp = client.call_tool(snap_tool, snap_args)
        snap_txt = _extract_mcp_text(snap_resp)
        res.step_latencies_ms["snapshot"] = round((time.perf_counter() - t1) * 1000.0, 2)
        if any(om in snap_txt for om in other_markers):
            res.crosstalk_detected = True
            raise RuntimeError(f"cross-talk detected in {contender_id} snapshot")
        if expected_marker not in snap_txt:
            raise RuntimeError(f"expected marker missing from {contender_id} snapshot")

        # Step 3: multi-step DOM interaction
        token = f"tok_{idx}_{secrets.token_hex(2)}"
        t2 = time.perf_counter()
        if is_pw:
            inp_ref = _extract_snapshot_ref(snap_txt, "Probe input", style="playwright")
            inc_ref = _extract_snapshot_ref(snap_txt, "Increment counter", style="playwright")
            sub_ref = _extract_snapshot_ref(snap_txt, "Submit probe", style="playwright")
            if not (inp_ref and inc_ref and sub_ref):
                raise RuntimeError(
                    f"playwright_mcp_std snapshot missing refs (inp={inp_ref}, inc={inc_ref}, sub={sub_ref})"
                )
            tk_type = _pw_target_key("browser_type")
            tk_click = _pw_target_key("browser_click")
            client.call_tool("browser_type", {"element": "Probe input", tk_type: inp_ref, "text": token})
            client.call_tool("browser_click", {"element": "Increment counter", tk_click: inc_ref})
            client.call_tool("browser_click", {"element": "Increment counter", tk_click: inc_ref})
            client.call_tool("browser_click", {"element": "Submit probe", tk_click: sub_ref})
            res.interact_mode = "ref_tools"
        else:
            js_fn = (
                "() => {"
                " const inp = document.getElementById('probe-input');"
                f" inp.value = {json.dumps(token)};"
                " inp.dispatchEvent(new Event('input', {bubbles:true}));"
                " document.getElementById('probe-inc').click();"
                " document.getElementById('probe-inc').click();"
                " document.getElementById('probe-submit').click();"
                " return document.getElementById('probe-count').textContent;"
                "}"
            )
            eval_args: dict[str, Any] = {"function": js_fn}
            if cdt_page_id is not None:
                eval_args["pageId"] = cdt_page_id
            client.call_tool("evaluate_script", eval_args)
            res.interact_mode = "evaluate_script"
        res.step_latencies_ms["interact"] = round((time.perf_counter() - t2) * 1000.0, 2)

        # Step 4: verify via second snapshot
        time.sleep(0.2)
        t3 = time.perf_counter()
        verify_resp = client.call_tool(snap_tool, snap_args)
        verify_txt = _extract_mcp_text(verify_resp)
        res.step_latencies_ms["verify"] = round((time.perf_counter() - t3) * 1000.0, 2)
        if f"SUBMITTED:2:{token}:{expected_marker}" not in verify_txt:
            raise RuntimeError(f"post-interact submitted marker missing in {contender_id}")

        res.peak_rss_mb = client.rss_tree_mb()
        res.ok = True
    except Exception as exc:
        res.error = str(exc)[:220]
        res.crashed = _is_crash_error(exc)
    finally:
        t_td = time.perf_counter()
        if client is not None:
            res.clean_exit = client.close()
        res.step_latencies_ms["teardown"] = round((time.perf_counter() - t_td) * 1000.0, 2)
        if pid > 0:
            sampler.unregister_pid(pid)
        sandbox.cleanup()
        res.total_s = round(time.monotonic() - t_total, 3)
    return res


def resolve_playwright_mcp_binary(repo_root: Path) -> Path | None:
    """Resolve `@playwright/mcp` binary, preferring `playwright-mcp` (>=0.0.88) over legacy `mcp-server-playwright`."""
    node_bin = repo_root / "node_modules" / ".bin"
    for name in ("playwright-mcp", "mcp-server-playwright"):
        candidate = node_bin / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def check_engine_contender_available(
    contender_id: str,
    config: BenchConfig,
    repo_root: Path,
    sandbox_root: Path,
) -> tuple[bool, str | None]:
    if contender_id == "cra_mcp_std":
        exe = resolve_cra_executable(config.contenders.cra_app_path)
        if exe is None:
            return False, f"missing Cra executable at {config.contenders.cra_app_path}"
        return True, None
    if contender_id in {"playwright_mcp_std", "chrome_devtools_mcp_std"}:
        tmp_sb = RunSandbox.create(
            batch_id="chk000",
            run_id=f"chk-{contender_id}",
            sandbox_root=sandbox_root,
            repo_root=repo_root,
            results_dir=repo_root / "runs",
        )
        try:
            plan = build_contender_launch_plan(
                contender_id,
                config=config,
                sandbox=tmp_sb,
                harness_mode="native-parity",
                repo_root=repo_root,
            )
            return plan.available, plan.skip_reason
        finally:
            tmp_sb.cleanup()
    return False, f"unsupported Curve A engine contender: {contender_id}"


def run_engine_level(
    *,
    contender_id: str,
    level: int,
    config: BenchConfig,
    repo_root: Path,
    sandbox_root: Path,
    breaker: CircuitBreakerConfig,
    step_timeout_s: float = 35.0,
    baseline_step_avg_ms: float | None = None,
    use_barrier: bool = True,
) -> EngineLevelReport:
    batch_id = f"ce{secrets.token_hex(2)}"
    registry = ProcessRegistry(sandbox_root, batch_id)
    target = ProbeTargetServer(instances=level)
    target.start()

    abort_event = threading.Event()
    tripped_holder: dict[str, str | None] = {"reason": None}

    def _on_trip(reason: str) -> None:
        if tripped_holder["reason"] is None:
            tripped_holder["reason"] = reason
            abort_event.set()

    sampler = HostSampler(interval_s=0.4, breaker=breaker, on_trip=_on_trip)
    sampler.start()
    barrier = threading.Barrier(level) if (use_barrier and level > 1) else None

    sandboxes: list[RunSandbox] = []
    results: list[EngineInstanceResult] = []
    t_wall0 = time.monotonic()
    cra_exe = resolve_cra_executable(config.contenders.cra_app_path) if contender_id == "cra_mcp_std" else None

    try:
        for i in range(level):
            sandboxes.append(
                RunSandbox.create(
                    batch_id=batch_id,
                    run_id=f"{batch_id}-i{i}",
                    wave="wave_a",
                    sandbox_root=sandbox_root,
                    repo_root=repo_root,
                    results_dir=repo_root / "runs",
                )
            )

        def _worker(i: int) -> EngineInstanceResult:
            marker = target.markers[i]
            others = [m for k, m in target.markers.items() if k != i]
            url = target.url_for(i)
            if contender_id == "cra_mcp_std":
                assert cra_exe is not None
                inst_res = _run_cra_engine_instance(
                    i,
                    exe=cra_exe,
                    url=url,
                    expected_marker=marker,
                    other_markers=others,
                    sandbox=sandboxes[i],
                    registry=registry,
                    barrier=barrier,
                    abort_event=abort_event,
                    sampler=sampler,
                    step_timeout_s=step_timeout_s,
                )
            else:
                inst_res = _run_chromium_mcp_engine_instance(
                    i,
                    contender_id=contender_id,
                    config=config,
                    repo_root=repo_root,
                    url=url,
                    expected_marker=marker,
                    other_markers=others,
                    sandbox=sandboxes[i],
                    registry=registry,
                    barrier=barrier,
                    abort_event=abort_event,
                    sampler=sampler,
                    step_timeout_s=step_timeout_s,
                )
            sub = target.submission_for(i)
            inst_res.server_verified = bool(sub and sub.get("marker") == marker and sub.get("count") == 2)
            if inst_res.ok and not inst_res.server_verified:
                inst_res.ok = False
                inst_res.error = "server submission missing or mismatched"
            if (inst_res.crashed and breaker.abort_on_crash) and tripped_holder["reason"] is None:
                _on_trip(f"instance_crash(i={i})")
            return inst_res

        with ThreadPoolExecutor(max_workers=level) as pool:
            futs = [pool.submit(_worker, i) for i in range(level)]
            for fut in futs:
                results.append(fut.result())
    finally:
        registry.terminate_all(term_grace_s=2.0)
        telemetry = sampler.stop()
        target.stop()
        for sb in sandboxes:
            sb.cleanup()
        # Clean up batch directory under sandbox_root
        shutil.rmtree(registry.batch_dir, ignore_errors=True)

    gc_report = ProcessRegistry.gc_orphans(sandbox_root)
    orphan_count = int(gc_report.get("remaining_orphans", 0))
    level_wall_s = round(time.monotonic() - t_wall0, 3)

    succeeded = sum(1 for r in results if r.ok)
    failed = sum(1 for r in results if not r.ok)
    crashed = sum(1 for r in results if r.crashed)
    crosstalk = sum(1 for r in results if r.crosstalk_detected)
    srv_verified = sum(1 for r in results if r.server_verified)
    fail_rate = round(failed / max(1, len(results)), 4)

    boot_times = [r.boot_s for r in results if r.boot_s > 0]
    step_samples = [
        v
        for r in results
        if r.ok
        for k, v in r.step_latencies_ms.items()
        if k in ("navigate", "snapshot", "interact", "verify")
    ]
    step_avg_ms = round(statistics.mean(step_samples), 2) if step_samples else 0.0
    step_p95_ms = percentile(step_samples, 95)
    base_ms = baseline_step_avg_ms if (baseline_step_avg_ms and baseline_step_avg_ms > 0) else step_avg_ms
    degradation = round(step_avg_ms / max(0.1, base_ms), 3) if step_avg_ms > 0 else 0.0

    # Post-level breaker checks for failure rate / orphans.
    tripped_reason = tripped_holder["reason"]
    if tripped_reason is None and fail_rate > breaker.max_fail_rate:
        tripped_reason = f"fail_rate({fail_rate:.2%}>{breaker.max_fail_rate:.2%})"
    if tripped_reason is None and orphan_count > 0:
        tripped_reason = f"orphans_remaining({orphan_count})"
    if tripped_reason is None and crosstalk > 0:
        tripped_reason = f"crosstalk_detected({crosstalk})"

    status = "TRIPPED" if tripped_reason else ("OK" if failed == 0 else "FAILED")
    errors = [r.error for r in results if r.error][:5]

    return EngineLevelReport(
        contender=contender_id,
        level=level,
        status=status,
        requested=level,
        started=len(results),
        succeeded=succeeded,
        failed=failed,
        crashed=crashed,
        crosstalk_failures=crosstalk,
        server_verified_count=srv_verified,
        fail_rate=fail_rate,
        boot_avg_s=round(statistics.mean(boot_times), 3) if boot_times else 0.0,
        boot_p95_s=percentile(boot_times, 95),
        boot_max_s=round(max(boot_times), 3) if boot_times else 0.0,
        step_avg_ms=step_avg_ms,
        step_p95_ms=step_p95_ms,
        step_degradation_ratio=degradation,
        level_wall_s=level_wall_s,
        orphan_count=orphan_count,
        telemetry=telemetry,
        circuit_breaker_tripped=bool(tripped_reason),
        tripped_reason=tripped_reason,
        sample_errors=errors,
    )


def summarize_engine_verdict(levels: list[EngineLevelReport]) -> dict[str, Any]:
    fair_max: int | None = None
    hard_ceiling: int | None = None
    for row in sorted(levels, key=lambda r: r.level):
        if row.status == "SKIPPED":
            continue
        clean = (
            row.failed == 0
            and row.crashed == 0
            and row.crosstalk_failures == 0
            and row.orphan_count == 0
            and not row.circuit_breaker_tripped
        )
        if clean:
            hard_ceiling = row.level
            if (
                row.step_degradation_ratio <= 1.5
                and row.telemetry.swap_delta_mb <= 256.0
            ):
                fair_max = row.level
    return {
        "engine_fair_max": fair_max,
        "engine_hard_ceiling": hard_ceiling,
        "first_tripped_level": next((r.level for r in levels if r.circuit_breaker_tripped), None),
        "first_tripped_reason": next((r.tripped_reason for r in levels if r.circuit_breaker_tripped), None),
    }


def run_engine_curve(
    *,
    contenders: list[str],
    levels: list[int],
    config: BenchConfig,
    repo_root: Path,
    breaker: CircuitBreakerConfig,
    step_timeout_s: float = 35.0,
    use_barrier: bool = True,
) -> dict[str, Any]:
    sandbox_root = Path(config.runtime.sandbox_root)
    per_contender: dict[str, Any] = {}

    for cid in contenders:
        available, reason = check_engine_contender_available(cid, config, repo_root, sandbox_root)
        if not available:
            per_contender[cid] = {
                "status": "SKIPPED",
                "reason": reason or "unavailable",
                "levels": [],
                "verdict": {
                    "engine_fair_max": None,
                    "engine_hard_ceiling": None,
                    "first_tripped_level": None,
                    "first_tripped_reason": None,
                },
            }
            continue

        rows: list[EngineLevelReport] = []
        base_step_ms: float | None = None
        for lvl in levels:
            rep = run_engine_level(
                contender_id=cid,
                level=lvl,
                config=config,
                repo_root=repo_root,
                sandbox_root=sandbox_root,
                breaker=breaker,
                step_timeout_s=step_timeout_s,
                baseline_step_avg_ms=base_step_ms,
                use_barrier=use_barrier,
            )
            if base_step_ms is None and rep.step_avg_ms > 0:
                base_step_ms = rep.step_avg_ms
                rep.step_degradation_ratio = 1.0
            rows.append(rep)
            if rep.circuit_breaker_tripped:
                break

        per_contender[cid] = {
            "status": "OK" if rows and not rows[-1].circuit_breaker_tripped else "TRIPPED",
            "reason": rows[-1].tripped_reason if rows else None,
            "levels": [asdict(r) for r in rows],
            "verdict": summarize_engine_verdict(rows),
        }

    return {
        "mode": "engine",
        "levels_requested": levels,
        "contenders": contenders,
        "circuit_breaker": asdict(breaker),
        "results": per_contender,
    }


# ---------------------------------------------------------------------------
# Curve B execution (Real pi + LLM end-to-end fidelity ladder)
# ---------------------------------------------------------------------------


class ObservedBackpressureController(MemoryBackpressureController):
    """Wraps MemoryBackpressureController to count PAUSED transitions and paused frames."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.pause_transitions = 0
        self.paused_frames = 0
        self.drain_probe_frames = 0

    def update(self, sample: SystemSample, active_workers: int):  # type: ignore[override]
        prev = self.state
        nxt = super().update(sample, active_workers)
        if prev != "PAUSED" and nxt == "PAUSED":
            self.pause_transitions += 1
        if nxt == "PAUSED":
            self.paused_frames += 1
        elif nxt == "DRAIN_PROBE":
            self.drain_probe_frames += 1
        return nxt


@dataclass
class E2ELevelReport:
    level: int
    is_baseline: bool
    peak_in_flight: int
    total_runs: int
    completed: int
    passed_clean: int
    pass_clean_rate_pct: float
    pass_delta_pp: float
    s_per_turn_median: float
    s_per_turn_ratio: float
    timeouts: int
    timeout_rate_pct: float
    infra_errors: int
    skipped: int
    orphan_count: int
    backpressure_triggers: int
    backpressure_paused_frames: int
    level_wall_s: float
    telemetry: TelemetrySummary
    parity_gate_passed: bool
    parity_reasons: list[str]
    circuit_breaker_tripped: bool = False
    tripped_reason: str | None = None
    records_path: str = ""
    peak_cra_in_flight: int = 0
    peak_ego_in_flight: int = 0
    peak_chromium_in_flight: int = 0
    peak_by_family: dict[str, int] = field(default_factory=dict)
    speedup: float = 1.0


def load_tasks_by_ids_or_profile(
    repo_root: Path,
    *,
    profile: str = "smoke",
    task_ids: list[str] | None = None,
    max_tasks: int | None = None,
) -> list[TaskSpec]:
    all_tasks: dict[str, TaskSpec] = {}
    for manifest in sorted((repo_root / "suites").rglob("*.json")):
        if "profiles" in manifest.parts:
            continue
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = raw if isinstance(raw, list) else (raw.get("tasks") if isinstance(raw, dict) else None)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and "task_id" in item and "prompt" in item:
                spec = TaskSpec.model_validate(item)
                all_tasks[spec.task_id] = spec

    if task_ids:
        selected = [all_tasks[tid] for tid in task_ids if tid in all_tasks]
        missing = [tid for tid in task_ids if tid not in all_tasks]
        if missing:
            raise ValueError(f"Unknown task_id(s): {missing}")
    else:
        profile_path = repo_root / "suites" / "profiles" / f"{profile}.json"
        if not profile_path.is_file():
            raise FileNotFoundError(f"Profile not found: {profile_path}")
        pdata = json.loads(profile_path.read_text(encoding="utf-8"))
        p_ids = [str(x) for x in (pdata.get("task_ids") or [])] if isinstance(pdata, dict) else []
        selected = [all_tasks[tid] for tid in p_ids if tid in all_tasks]

    if max_tasks is not None and max_tasks > 0:
        selected = selected[:max_tasks]
    if not selected:
        raise ValueError("No tasks resolved for Curve B")
    return selected


def _compute_median_s_per_turn(records: list[RunRecord]) -> float:
    vals = [r.agent_wall_s / r.turns for r in records if r.status != "skipped" and r.turns > 0 and r.agent_wall_s > 0]
    return round(statistics.median(vals), 3) if vals else 0.0


def classify_e2e_verdict(
    rows: list[E2ELevelReport],
    *,
    max_delta_pass_pp: float = 5.0,
    max_s_per_turn_ratio: float = 1.15,
    max_swap_delta_mb: float = 256.0,
    hard_timeout_rate_pct: float = 10.0,
    hard_slowdown_ratio: float = 1.75,
) -> dict[str, Any]:
    """Compute Fair Max Concurrency and Hard Ceiling from Curve B ladder rows."""
    fair_max: int | None = None
    hard_ceiling: int | None = None
    first_degraded_level: int | None = None
    first_degraded_reason: str | None = None

    for row in sorted(rows, key=lambda r: r.level):
        if row.is_baseline:
            continue
        is_hard_ok = (
            not row.circuit_breaker_tripped
            and row.infra_errors == 0
            and row.orphan_count == 0
            and row.timeout_rate_pct <= hard_timeout_rate_pct
            and row.s_per_turn_ratio <= hard_slowdown_ratio
            and row.backpressure_triggers == 0
        )
        if is_hard_ok:
            hard_ceiling = row.level
        elif first_degraded_level is None:
            first_degraded_level = row.level
            reasons: list[str] = []
            if row.circuit_breaker_tripped and row.tripped_reason:
                reasons.append(row.tripped_reason)
            if row.infra_errors > 0:
                reasons.append(f"infra_errors={row.infra_errors}")
            if row.orphan_count > 0:
                reasons.append(f"orphans={row.orphan_count}")
            if row.timeout_rate_pct > hard_timeout_rate_pct:
                reasons.append(f"timeout_rate={row.timeout_rate_pct:.1f}%>{hard_timeout_rate_pct:.1f}%")
            if row.s_per_turn_ratio > hard_slowdown_ratio:
                reasons.append(f"s/turn_ratio={row.s_per_turn_ratio:.2f}>{hard_slowdown_ratio:.2f}")
            if row.backpressure_triggers > 0:
                reasons.append(f"backpressure_triggers={row.backpressure_triggers}")
            first_degraded_reason = ", ".join(reasons) or "threshold_exceeded"

        is_fair_ok = (
            not row.circuit_breaker_tripped
            and row.infra_errors == 0
            and row.orphan_count == 0
            and abs(row.pass_delta_pp) <= max_delta_pass_pp
            and row.s_per_turn_ratio <= max_s_per_turn_ratio
            and row.telemetry.swap_delta_mb <= max_swap_delta_mb
        )
        if is_fair_ok:
            fair_max = row.level

    return {
        "fair_max_concurrency": fair_max,
        "hard_ceiling": hard_ceiling,
        "first_degraded_level": first_degraded_level,
        "first_degraded_reason": first_degraded_reason,
        "criteria": {
            "fair_max": {
                "infra_errors": 0,
                "orphans": 0,
                "abs_delta_pass_pp_max": max_delta_pass_pp,
                "s_per_turn_ratio_max": max_s_per_turn_ratio,
                "swap_delta_mb_max": max_swap_delta_mb,
            },
            "hard_ceiling": {
                "infra_errors": 0,
                "orphans": 0,
                "timeout_rate_pct_max": hard_timeout_rate_pct,
                "s_per_turn_ratio_max": hard_slowdown_ratio,
                "backpressure_triggers_max": 0,
            },
        },
    }


def _execute_e2e_level(
    *,
    level: int,
    is_baseline: bool,
    tasks: list[TaskSpec],
    contenders: list[str],
    config: BenchConfig,
    repo_root: Path,
    out_dir: Path,
    baseline_records: list[RunRecord] | None,
    baseline_wall_s: float | None = None,
    breaker: CircuitBreakerConfig,
    enable_backpressure: bool,
    respect_pool_caps: bool,
    cra_family_cap: int | None = None,
    ego_family_cap: int | None = None,
    chromium_family_cap: int | None = None,
    enable_judge: bool,
    seed: int,
) -> tuple[E2ELevelReport, list[RunRecord]]:
    batch_id = f"cp{level}w{secrets.token_hex(2)}"
    results_dir = (repo_root / config.runtime.results_dir).resolve()
    batch_out = out_dir / f"level_{level}"
    batch_out.mkdir(parents=True, exist_ok=True)
    records_path = batch_out / "runs_verified.jsonl"

    port_mgr = PortLeaseManager(
        sandbox_root=config.runtime.sandbox_root,
        start_port=config.runtime.port_range_start,
        end_port=config.runtime.port_range_end,
    )
    registry = ProcessRegistry(config.runtime.sandbox_root, batch_id)
    bp = ObservedBackpressureController(**config.runtime.backpressure_kwargs())
    limiter = TokenBucketRateLimiter(rpm=max(config.runtime.llm_rpm_limit, level * 60))

    tripped_holder: dict[str, str | None] = {"reason": None}
    abort_event = threading.Event()

    def _on_trip(reason: str) -> None:
        if tripped_holder["reason"] is None:
            tripped_holder["reason"] = reason
            abort_event.set()

    def _registry_pids() -> list[int]:
        try:
            data = json.loads(registry.registry_path.read_text(encoding="utf-8"))
            return [int(e["pid"]) for e in data.get("entries", []) if e.get("pid")]
        except Exception:
            return []

    sampler = HostSampler(interval_s=0.5, breaker=breaker, on_trip=_on_trip, pid_provider=_registry_pids)
    sampler.start()

    schedule = build_interleaved_schedule(tasks, contenders, seed=seed)
    records: list[RunRecord] = []
    peak_in_flight = 0
    peak_by_family: dict[str, int] = {}
    active_lock = threading.Lock()
    active_count = 0
    active_by_family: dict[str, int] = {}

    contender_caps = {
        c: (max(1, get_contender_spec(c).max_slots) if respect_pool_caps else level)
        for c in contenders
    }
    if ego_family_cap is not None and "egolite_repl" in contender_caps:
        contender_caps["egolite_repl"] = min(level, max(contender_caps["egolite_repl"], max(1, int(ego_family_cap))))

    contender_family = {c: resolve_engine_family(c) for c in contenders}
    family_caps: dict[str, int] = {}
    if respect_pool_caps:
        merged_cfg_caps = dict(DEFAULT_MAX_FAMILY_SLOTS)
        merged_cfg_caps.update(config.runtime.max_family_slots)
        for fam, cap in merged_cfg_caps.items():
            family_caps[fam] = min(max(1, int(cap)), level)
    if cra_family_cap is not None:
        family_caps["cra"] = min(max(1, int(cra_family_cap)), level)
    if ego_family_cap is not None:
        family_caps["egolite"] = min(max(1, int(ego_family_cap)), level)
    if chromium_family_cap is not None:
        family_caps["chromium"] = min(max(1, int(chromium_family_cap)), level)

    def _exec_cell(cell: Any) -> RunRecord:
        nonlocal active_count, peak_in_flight
        if abort_event.is_set():
            spec = get_contender_spec(cell.contender)
            return RunRecord(
                run_id=f"{cell.task.task_id}-{cell.contender}-abrt",
                batch_id=batch_id,
                task_id=cell.task.task_id,
                contender=cell.contender,
                contender_tier=spec.contender_tier,
                seat_type=spec.seat_type,
                execution_mode=spec.execution_mode,
                harness_mode=config.runtime.harness_mode,
                image_channel=spec.image_channel,
                track=cell.task.track,
                wave=cell.task.wave,
                grading_mode=cell.task.grading_mode,
                model_display_name=config.llm.model_display_name,
                status="skipped",
                skip_reason=f"aborted_by_circuit_breaker: {tripped_holder['reason']}",
            )
        fam = contender_family[cell.contender]
        launcher = None
        entered = False
        try:
            limiter.acquire(1.0)
            with active_lock:
                active_count += 1
                active_by_family[fam] = active_by_family.get(fam, 0) + 1
                entered = True
                if active_count > peak_in_flight:
                    peak_in_flight = active_count
                if active_by_family[fam] > peak_by_family.get(fam, 0):
                    peak_by_family[fam] = active_by_family[fam]

            run_id = f"{cell.task.task_id}-{cell.contender}-{secrets.token_hex(2)}"
            target_base_url: str | None = None
            control_check_url: str | None = None
            blocked_ports: list[int] = []
            hybrid_fixture_id: str | None = None
            t_pre0 = time.monotonic()

            app_name = cell.task.target_app
            check_spec = cell.task.check_spec or {}
            if TargetLauncher is not None and app_name in LOCAL_TARGET_APPS:
                launcher = TargetLauncher(dynamic_ports=True)
                endpoints = launcher.start([app_name])
                ep = endpoints[app_name]
                scenario = str(check_spec.get("scenario") or cell.task.task_id)
                seed_val = str(check_spec.get("seed") or "dev-v1")
                launcher.reset(app_name, scenario=scenario, seed=seed_val)
                target_base_url = ep.main_url
                control_check_url = f"{ep.control_url}/api/check?scenario={scenario}"
                blocked_ports.append(ep.control_port)
            elif app_name == "hybrid_dev" or check_spec.get("type") == "hybrid_bug_diagnosis":
                hybrid_fixture_id = str(check_spec.get("fixture_id") or cell.task.task_id)

            pre_start_s = round(time.monotonic() - t_pre0, 4)
            return run_contender_task(
                task=cell.task,
                contender_id=cell.contender,
                batch_id=batch_id,
                run_id=run_id,
                config=config,
                harness_mode=config.runtime.harness_mode,
                target_base_url=target_base_url,
                control_check_url=control_check_url,
                blocked_tcp_ports=blocked_ports,
                hybrid_fixture_id=hybrid_fixture_id,
                pre_start_s=pre_start_s,
                enable_judge=enable_judge,
                port_manager=port_mgr,
                registry=registry,
                repo_root=repo_root,
                results_dir=results_dir,
            )
        finally:
            if launcher is not None:
                launcher.stop_all()
            if entered:
                with active_lock:
                    active_count -= 1
                    active_by_family[fam] = max(0, active_by_family.get(fam, 0) - 1)

    t_wall0 = time.monotonic()
    try:
        for wave in ("wave_a", "wave_b", "wave_c"):
            pending = [c for c in schedule if c.wave == wave]
            if not pending:
                continue
            sched_contender_in_flight: dict[str, int] = {c: 0 for c in contenders}
            sched_family_in_flight: dict[str, int] = {}
            in_flight_map: dict[Future[RunRecord], Any] = {}

            def _can_admit(cell: Any) -> bool:
                c = cell.contender
                if sched_contender_in_flight.get(c, 0) >= contender_caps[c]:
                    return False
                fam = contender_family[c]
                fcap = family_caps.get(fam)
                if fcap is not None and sched_family_in_flight.get(fam, 0) >= fcap:
                    return False
                return True

            def _pop_admissible() -> Any | None:
                for idx, cell in enumerate(pending):
                    if _can_admit(cell):
                        return pending.pop(idx)
                return None

            def _harvest(done_futs: list[Future[RunRecord]]) -> None:
                for fut in done_futs:
                    cell = in_flight_map.pop(fut)
                    c = cell.contender
                    fam = contender_family[c]
                    sched_contender_in_flight[c] = max(0, sched_contender_in_flight.get(c, 0) - 1)
                    sched_family_in_flight[fam] = max(0, sched_family_in_flight.get(fam, 0) - 1)
                    records.append(fut.result())

            with ThreadPoolExecutor(max_workers=level) as pool:
                while pending or in_flight_map:
                    done_now = [f for f in in_flight_map if f.done()]
                    if done_now:
                        _harvest(done_now)
                    if abort_event.is_set():
                        pending.clear()
                    if pending:
                        s = bp.sample_host(active_docker_vm_rss_mb=0.0 if wave == "wave_a" else None)
                        if enable_backpressure:
                            bp.update(s, len(in_flight_map))
                            can_launch = bp.allowed_new_slots(s, len(in_flight_map), level)
                        else:
                            # Still record passive backpressure observation without throttling launches
                            bp.update(s, len(in_flight_map))
                            can_launch = max(0, level - len(in_flight_map))
                        while pending and can_launch > 0 and not abort_event.is_set():
                            cell = _pop_admissible()
                            if cell is None:
                                break
                            c = cell.contender
                            fam = contender_family[c]
                            sched_contender_in_flight[c] = sched_contender_in_flight.get(c, 0) + 1
                            sched_family_in_flight[fam] = sched_family_in_flight.get(fam, 0) + 1
                            in_flight_map[pool.submit(_exec_cell, cell)] = cell
                            can_launch -= 1

                    if in_flight_map:
                        done_set, _ = wait(
                            list(in_flight_map.keys()), timeout=0.5, return_when=FIRST_COMPLETED
                        )
                        if done_set:
                            _harvest(list(done_set))
                    elif pending:
                        time.sleep(0.2)
    finally:
        registry.terminate_all(term_grace_s=2.0)
        telemetry = sampler.stop()
        shutil.rmtree(registry.batch_dir, ignore_errors=True)

    level_wall_s = round(time.monotonic() - t_wall0, 3)
    gc_report = ProcessRegistry.gc_orphans(config.runtime.sandbox_root)
    orphan_count = int(gc_report.get("remaining_orphans", 0))

    with records_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) + "\n")

    valid = [r for r in records if r.status != "skipped"]
    completed = sum(1 for r in records if r.status == "completed")
    skipped = sum(1 for r in records if r.status == "skipped")
    passed_clean = sum(1 for r in valid if r.pass_clean)
    pass_rate = round((passed_clean / max(1, len(valid))) * 100.0, 2) if valid else 0.0
    timeouts = sum(1 for r in valid if r.timed_out or r.status == "timeout")
    timeout_rate = round((timeouts / max(1, len(valid))) * 100.0, 2) if valid else 0.0
    infra_errors = sum(1 for r in valid if r.infra_error is not None or r.status == "infra_error")
    s_per_turn_med = _compute_median_s_per_turn(valid)

    if baseline_records:
        gate = evaluate_parity_gate(baseline_records, records)
        pass_delta_pp = gate.pass_rate_delta_pp
        s_turn_ratio = gate.median_s_per_turn_ratio
        parity_passed = gate.passed
        parity_reasons = list(gate.reasons)
    else:
        pass_delta_pp = 0.0
        s_turn_ratio = 1.0
        parity_passed = infra_errors == 0 and orphan_count == 0
        parity_reasons = []

    speedup = round(baseline_wall_s / max(0.001, level_wall_s), 2) if (baseline_wall_s and baseline_wall_s > 0) else 1.0
    rel_records_path = (
        records_path.relative_to(repo_root).as_posix()
        if records_path.is_relative_to(repo_root)
        else records_path.name
    )

    rep = E2ELevelReport(
        level=level,
        is_baseline=is_baseline,
        peak_in_flight=peak_in_flight,
        peak_cra_in_flight=int(peak_by_family.get("cra", 0)),
        peak_ego_in_flight=int(peak_by_family.get("egolite", 0)),
        peak_chromium_in_flight=int(peak_by_family.get("chromium", 0)),
        peak_by_family=dict(peak_by_family),
        speedup=speedup,
        total_runs=len(records),
        completed=completed,
        passed_clean=passed_clean,
        pass_clean_rate_pct=pass_rate,
        pass_delta_pp=pass_delta_pp,
        s_per_turn_median=s_per_turn_med,
        s_per_turn_ratio=s_turn_ratio,
        timeouts=timeouts,
        timeout_rate_pct=timeout_rate,
        infra_errors=infra_errors,
        skipped=skipped,
        orphan_count=orphan_count,
        backpressure_triggers=bp.pause_transitions,
        backpressure_paused_frames=bp.paused_frames,
        level_wall_s=level_wall_s,
        telemetry=telemetry,
        parity_gate_passed=parity_passed,
        parity_reasons=parity_reasons,
        circuit_breaker_tripped=bool(tripped_holder["reason"]),
        tripped_reason=tripped_holder["reason"],
        records_path=rel_records_path,
    )
    return rep, records


def run_e2e_curve(
    *,
    contenders: list[str],
    levels: list[int],
    profile: str,
    task_ids: list[str] | None,
    max_tasks: int | None,
    config: BenchConfig,
    repo_root: Path,
    out_dir: Path,
    breaker: CircuitBreakerConfig,
    baseline_level: int = 1,
    baseline_file: Path | None = None,
    skip_baseline: bool = False,
    enable_backpressure: bool = True,
    respect_pool_caps: bool = False,
    cra_family_cap: int | None = None,
    ego_family_cap: int | None = None,
    chromium_family_cap: int | None = None,
    enable_judge: bool = False,
    seed: int = 42,
    dry_check: bool = False,
) -> dict[str, Any]:
    tasks = load_tasks_by_ids_or_profile(
        repo_root,
        profile=profile,
        task_ids=task_ids,
        max_tasks=max_tasks,
    )

    if dry_check:
        # Verify TargetLauncher reset/check + contender plan wiring without LLM calls
        checks: dict[str, Any] = {"tasks_resolved": [t.task_id for t in tasks], "targets": {}, "contenders": {}}
        seen_apps: set[str] = set()
        for t in tasks:
            if t.target_app in LOCAL_TARGET_APPS and t.target_app not in seen_apps and TargetLauncher is not None:
                seen_apps.add(t.target_app)
                with TargetLauncher(dynamic_ports=True) as launcher:
                    launcher.start([t.target_app])
                    scenario = str((t.check_spec or {}).get("scenario") or t.task_id)
                    launcher.reset(t.target_app, scenario=scenario, seed="dev-v1")
                    chk = launcher.check(t.target_app, scenario=scenario)
                    checks["targets"][t.target_app] = {"ok": True, "has_check_keys": sorted(chk.keys())}
        sandbox_root = Path(config.runtime.sandbox_root)
        for cid in contenders:
            tmp_sb = RunSandbox.create(
                batch_id="dr0000",
                run_id=f"dr-{cid}",
                sandbox_root=sandbox_root,
                repo_root=repo_root,
                results_dir=repo_root / "runs",
            )
            try:
                plan = build_contender_launch_plan(cid, config=config, sandbox=tmp_sb, repo_root=repo_root)
                checks["contenders"][cid] = {"available": plan.available, "skip_reason": plan.skip_reason}
            finally:
                tmp_sb.cleanup()
        gc_rep = ProcessRegistry.gc_orphans(sandbox_root)
        checks["gc"] = gc_rep
        return {
            "mode": "e2e",
            "dry_check": True,
            "levels_requested": levels,
            "contenders": contenders,
            "checks": checks,
            "levels": [],
            "verdict": classify_e2e_verdict([]),
        }

    baseline_records: list[RunRecord] | None = None
    baseline_wall_s: float | None = None
    rows: list[E2ELevelReport] = []

    if baseline_file is not None and baseline_file.is_file():
        baseline_records = [
            RunRecord.model_validate_json(line)
            for line in baseline_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    elif not skip_baseline:
        base_rep, base_recs = _execute_e2e_level(
            level=baseline_level,
            is_baseline=True,
            tasks=tasks,
            contenders=contenders,
            config=config,
            repo_root=repo_root,
            out_dir=out_dir,
            baseline_records=None,
            baseline_wall_s=None,
            breaker=breaker,
            enable_backpressure=enable_backpressure,
            respect_pool_caps=respect_pool_caps,
            cra_family_cap=cra_family_cap,
            ego_family_cap=ego_family_cap,
            chromium_family_cap=chromium_family_cap,
            enable_judge=enable_judge,
            seed=seed,
        )
        baseline_records = base_recs
        baseline_wall_s = base_rep.level_wall_s
        rows.append(base_rep)

    for lvl in levels:
        if baseline_records is not None and lvl == baseline_level and not skip_baseline and baseline_file is None:
            continue
        rep, recs = _execute_e2e_level(
            level=lvl,
            is_baseline=(baseline_records is None),
            tasks=tasks,
            contenders=contenders,
            config=config,
            repo_root=repo_root,
            out_dir=out_dir,
            baseline_records=baseline_records,
            baseline_wall_s=baseline_wall_s,
            breaker=breaker,
            enable_backpressure=enable_backpressure,
            respect_pool_caps=respect_pool_caps,
            cra_family_cap=cra_family_cap,
            ego_family_cap=ego_family_cap,
            chromium_family_cap=chromium_family_cap,
            enable_judge=enable_judge,
            seed=seed,
        )
        if baseline_records is None:
            baseline_records = recs
            baseline_wall_s = rep.level_wall_s
        rows.append(rep)
        if rep.circuit_breaker_tripped or rep.infra_errors > 0 or rep.orphan_count > 0:
            break

    return {
        "mode": "e2e",
        "dry_check": False,
        "model_display_name": config.llm.model_display_name,
        "levels_requested": levels,
        "baseline_level": baseline_level,
        "tasks": [t.task_id for t in tasks],
        "contenders": contenders,
        "respect_pool_caps": respect_pool_caps,
        "backpressure_enabled": enable_backpressure,
        "judge_enabled": enable_judge,
        "circuit_breaker": asdict(breaker),
        "levels": [asdict(r) for r in rows],
        "verdict": classify_e2e_verdict(rows),
    }


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------


def render_markdown_report(report: dict[str, Any]) -> str:
    host = report.get("host", {})
    lines = [
        "# Cra Browser Bench — Concurrency Ceiling Probe Report",
        "",
        f"- **Generated (UTC)**: `{report.get('generated_at_utc', '')}`",
        f"- **Host**: `{host.get('platform', 'unknown')}` / `{host.get('cpu_count', '?')} CPUs` / `{host.get('total_ram_gb', '?')} GB RAM`",
        f"- **Dry Check**: `{report.get('dry_check', False)}`",
        "",
    ]

    if "engine" in report:
        eng = report["engine"]
        lines.extend(
            [
                "## Curve A — Pure Engine Concurrency Ceiling (No LLM)",
                "",
                f"- **Levels**: `{eng.get('levels_requested', [])}`",
                f"- **Contenders**: `{eng.get('contenders', [])}`",
                "",
                "| Contender | Level | Status | OK/Req | Crash | Cross-Talk | Boot Avg/P95 (s) | Step Avg/P95 (ms) | Step Ratio | Peak RSS (MB) | Min Free (%) | Swap Delta (MB) | Max Swap Rate (MB/s) | Peak CPU (%) | Orphans | Note |",
                "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
            ]
        )
        for cid, entry in eng.get("results", {}).items():
            if entry.get("status") == "SKIPPED":
                lines.append(f"| `{cid}` | — | `SKIPPED` | — | — | — | — | — | — | — | — | — | — | — | — | {entry.get('reason', '')} |")
                continue
            for r in entry.get("levels", []):
                tel = r.get("telemetry", {})
                note = r.get("tripped_reason") or ""
                lines.append(
                    f"| `{cid}` | {r['level']} | `{r['status']}` | {r['succeeded']}/{r['requested']} | "
                    f"{r['crashed']} | {r['crosstalk_failures']} | "
                    f"{r['boot_avg_s']:.2f}/{r['boot_p95_s']:.2f} | "
                    f"{r['step_avg_ms']:.1f}/{r['step_p95_ms']:.1f} | "
                    f"{r['step_degradation_ratio']:.2f}x | "
                    f"{tel.get('peak_tracked_rss_mb', 0):.0f} | "
                    f"{tel.get('min_mem_free_pct', 0):.1f} | "
                    f"{tel.get('swap_delta_mb', 0):.1f} | "
                    f"{tel.get('max_swap_rate_mb_s', 0):.1f} | "
                    f"{tel.get('peak_cpu_pct', 0):.1f} | "
                    f"{r['orphan_count']} | {note} |"
                )
        lines.extend(["", "### Curve A Verdicts", ""])
        for cid, entry in eng.get("results", {}).items():
            v = entry.get("verdict", {})
            lines.append(
                f"- `{cid}`: Fair Max = `{v.get('engine_fair_max')}`, "
                f"Hard Ceiling = `{v.get('engine_hard_ceiling')}`, "
                f"First Tripped = `{v.get('first_tripped_level')}` ({v.get('first_tripped_reason') or 'none'})"
            )
        lines.append("")

    if "e2e" in report:
        e2e = report["e2e"]
        lines.extend(
            [
                "## Curve B — End-to-End (`pi` + LLM) Concurrency Fidelity Ladder",
                "",
                f"- **Model**: `{e2e.get('model_display_name', 'n/a')}`",
                f"- **Levels**: `{e2e.get('levels_requested', [])}`",
                f"- **Contenders**: `{e2e.get('contenders', [])}`",
                "",
            ]
        )
        if e2e.get("dry_check"):
            lines.append(f"- Dry-check verified tasks: `{e2e.get('checks', {}).get('tasks_resolved', [])}`")
            lines.append(f"- Dry-check GC remaining orphans: `{e2e.get('checks', {}).get('gc', {}).get('remaining_orphans', '?')}`")
            lines.append("")
        else:
            lines.extend(
                [
                    "| Level | Base? | Peak In-Flight | Peak Cra | Peak Ego | Peak Chromium | Wall (s) | Speedup | Pass Clean (%) | ΔPass (pp) | s/turn Ratio | Timeout (%) | Infra Err | Orphans | BP Triggers | Peak RSS (MB) | Min Free (%) | Swap Delta (MB) | Peak CPU (%) | Parity | Note |",
                    "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
                ]
            )
            for r in e2e.get("levels", []):
                tel = r.get("telemetry", {})
                note = r.get("tripped_reason") or ("; ".join(r.get("parity_reasons", [])) if not r.get("parity_gate_passed") else "")
                lines.append(
                    f"| {r['level']} | {'yes' if r['is_baseline'] else 'no'} | {r['peak_in_flight']} | "
                    f"{r.get('peak_cra_in_flight', 0)} | {r.get('peak_ego_in_flight', 0)} | "
                    f"{r.get('peak_chromium_in_flight', 0)} | {r['level_wall_s']:.1f} | {r.get('speedup', 1.0):.2f}x | "
                    f"{r['pass_clean_rate_pct']:.1f} | {r['pass_delta_pp']:+.1f} | {r['s_per_turn_ratio']:.2f}x | "
                    f"{r['timeout_rate_pct']:.1f} | {r['infra_errors']} | {r['orphan_count']} | "
                    f"{r['backpressure_triggers']} | {tel.get('peak_tracked_rss_mb', 0):.0f} | "
                    f"{tel.get('min_mem_free_pct', 0):.1f} | {tel.get('swap_delta_mb', 0):.1f} | "
                    f"{tel.get('peak_cpu_pct', 0):.1f} | {'PASS' if r['parity_gate_passed'] else 'FAIL'} | {note} |"
                )
            v = e2e.get("verdict", {})
            lines.extend(
                [
                    "",
                    "### Curve B Verdict",
                    "",
                    f"- **Fair Max Concurrency** (`infra=0`, `orphan=0`, `|ΔPass|<=5pp`, `s/turn<=1.15x`, `swap_delta<=256MB`): `{v.get('fair_max_concurrency')}`",
                    f"- **Hard Ceiling** (highest before timeout/backpressure/slowdown/error): `{v.get('hard_ceiling')}`",
                    f"- **First Degraded Level**: `{v.get('first_degraded_level')}` ({v.get('first_degraded_reason') or 'none'})",
                    "",
                ]
            )

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cra Browser Bench concurrency ceiling ladder probe (Curve A engine + Curve B e2e)."
    )
    parser.add_argument(
        "--mode",
        choices=["engine", "e2e", "both"],
        default="engine",
        help="Probe curve to run: engine (no LLM), e2e (real pi+LLM), or both.",
    )
    parser.add_argument(
        "--levels",
        type=str,
        default=None,
        help="Comma-separated concurrency levels (default: 4,8,12,16,20,24 for engine; 2,4,6,8,10,12 for e2e).",
    )
    parser.add_argument(
        "--contenders",
        type=str,
        default=",".join(DEFAULT_ENGINE_CONTENDERS),
        help="Comma-separated contenders to probe, or 'mixed'/'all' for full multi-family lineup.",
    )
    parser.add_argument("--profile", type=str, default="smoke", help="Task profile for Curve B.")
    parser.add_argument(
        "--task-ids",
        type=str,
        default=",".join(DEFAULT_E2E_TASKS),
        help="Comma-separated task_ids for Curve B.",
    )
    parser.add_argument("--max-tasks", type=int, default=None, help="Limit number of Curve B tasks.")
    parser.add_argument("--baseline-level", type=int, default=1, help="Baseline concurrency level for Curve B.")
    parser.add_argument("--baseline-file", type=Path, default=None, help="Optional existing 1w runs_verified.jsonl.")
    parser.add_argument("--skip-baseline", action="store_true", help="Use lowest tested level as baseline.")
    parser.add_argument("--no-backpressure", action="store_true", help="Observe backpressure without pausing launches.")
    parser.add_argument("--respect-pool-caps", action="store_true", help="Enforce contender max_slots and engine_family caps.")
    parser.add_argument("--cra-family-cap", type=int, default=None, help="Shared max concurrent slots for the cra engine family.")
    parser.add_argument("--ego-family-cap", type=int, default=None, help="Shared max concurrent slots for the egolite engine family.")
    parser.add_argument("--chromium-family-cap", type=int, default=None, help="Optional shared max concurrent slots for the chromium engine family.")
    parser.add_argument("--enable-judge", action="store_true", help="Enable Track B LLM judge during Curve B.")
    parser.add_argument("--step-timeout-s", type=float, default=35.0, help="Per-instance MCP timeout (Curve A).")
    parser.add_argument("--no-barrier", action="store_true", help="Disable simultaneous start barrier (Curve A).")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for Curve B schedule interleaving.")
    parser.add_argument("--config", type=Path, default=None, help="Optional bench.local.yaml override.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory for JSON/MD reports.")
    parser.add_argument("--min-mem-free-pct", type=float, default=12.0, help="Circuit breaker min free memory %%.")
    parser.add_argument("--max-compressor-gb", type=float, default=24.0, help="Circuit breaker max macOS compressor GB.")
    parser.add_argument("--max-swap-rate-mb-s", type=float, default=40.0, help="Circuit breaker max swap growth MB/s.")
    parser.add_argument("--max-swap-delta-mb", type=float, default=4096.0, help="Circuit breaker max swap delta MB.")
    parser.add_argument("--max-fail-rate", type=float, default=0.0, help="Circuit breaker max fail rate (0.0-1.0).")
    parser.add_argument(
        "--dry-check",
        action="store_true",
        help="Lightweight smoke check: runs requested small Curve A level end-to-end and dry-checks Curve B wiring without LLM calls.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    config = load_bench_config(repo_root=REPO_ROOT, config_path=args.config)
    contenders = resolve_contenders_arg(args.contenders, mode=args.mode)
    task_ids = [t.strip() for t in args.task_ids.split(",") if t.strip()] if args.task_ids else None

    engine_levels = parse_levels(args.levels) if args.levels else list(DEFAULT_ENGINE_LEVELS)
    e2e_levels = parse_levels(args.levels) if args.levels else list(DEFAULT_E2E_LEVELS)

    breaker = CircuitBreakerConfig(
        min_mem_free_pct=args.min_mem_free_pct,
        max_compressor_gb=args.max_compressor_gb,
        max_swap_rate_mb_s=args.max_swap_rate_mb_s,
        max_swap_delta_mb=args.max_swap_delta_mb,
        max_fail_rate=args.max_fail_rate,
    )

    run_tag = time.strftime("%Y%m%d_%H%M%S", time.gmtime()) + "_" + secrets.token_hex(2)
    out_dir = (args.out_dir or (REPO_ROOT / config.runtime.results_dir / "concurrency_probe" / run_tag)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "schema_version": "concurrency-probe-v1.0",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": collect_host_info(),
        "dry_check": bool(args.dry_check),
    }

    if args.mode in ("engine", "both"):
        report["engine"] = run_engine_curve(
            contenders=contenders,
            levels=engine_levels,
            config=config,
            repo_root=REPO_ROOT,
            breaker=breaker,
            step_timeout_s=args.step_timeout_s,
            use_barrier=not args.no_barrier,
        )

    if args.mode in ("e2e", "both"):
        report["e2e"] = run_e2e_curve(
            contenders=contenders,
            levels=e2e_levels,
            profile=args.profile,
            task_ids=task_ids,
            max_tasks=args.max_tasks,
            config=config,
            repo_root=REPO_ROOT,
            out_dir=out_dir,
            breaker=breaker,
            baseline_level=args.baseline_level,
            baseline_file=args.baseline_file,
            skip_baseline=args.skip_baseline,
            enable_backpressure=not args.no_backpressure,
            respect_pool_caps=args.respect_pool_caps,
            cra_family_cap=args.cra_family_cap,
            ego_family_cap=args.ego_family_cap,
            chromium_family_cap=args.chromium_family_cap,
            enable_judge=args.enable_judge,
            seed=args.seed,
            dry_check=bool(args.dry_check),
        )

    gc_final = ProcessRegistry.gc_orphans(config.runtime.sandbox_root)
    report["gc_final"] = gc_final

    extra_secrets = config.secret_values()
    for url in (config.llm.base_url, config.judge.tier1_base_url, config.judge.tier2_base_url):
        if url and "example.com" not in url:
            extra_secrets.append(url)
            host = urllib.parse.urlparse(url).hostname
            if host and host not in ("localhost", "127.0.0.1"):
                extra_secrets.append(host)

    sanitized_report = sanitize_payload(
        report,
        extra_secrets=extra_secrets,
        repo_root=REPO_ROOT,
        sandbox_root=config.runtime.sandbox_root,
    )
    md = sanitize_text(
        render_markdown_report(sanitized_report),
        extra_secrets=extra_secrets,
        repo_root=REPO_ROOT,
        sandbox_root=config.runtime.sandbox_root,
    )

    json_path = out_dir / "concurrency_probe_report.json"
    md_path = out_dir / "concurrency_probe_report.md"
    json_path.write_text(json.dumps(sanitized_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(md + "\n", encoding="utf-8")

    print(md)
    rel_json = json_path.relative_to(REPO_ROOT).as_posix() if json_path.is_relative_to(REPO_ROOT) else json_path.name
    rel_md = md_path.relative_to(REPO_ROOT).as_posix() if md_path.is_relative_to(REPO_ROOT) else md_path.name
    print(f"Reports written: {rel_json}, {rel_md} | remaining_orphans={gc_final.get('remaining_orphans', 0)}")
    return 0 if int(gc_final.get("remaining_orphans", 0)) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
