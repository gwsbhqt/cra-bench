"""Contender registry, browser-use hardlines, Cra isolated instances, and strict-bash bench-mcpd."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import plistlib
import re
import select
import shutil
import socket
import stat
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psutil

from cra_bench.config import BenchConfig
from cra_bench.harness.ports import make_safe_session_name
from cra_bench.harness.sandbox import ProcessRegistry, RunSandbox
from cra_bench.models import ContenderSpec, HarnessMode, repo_root_from_file

logger = logging.getLogger(__name__)


class SkillLoadError(RuntimeError):
    """Raised when a CLI contender fails to load its required official skill text."""


_CLEAN_ENV_ALLOWLIST: frozenset[str] = frozenset(
    {
        "PATH",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "COLORTERM",
        "DISPLAY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "NO_PROXY",
        "no_proxy",
        "__CF_USER_TEXT_ENCODING",
    }
)

_TRUTHY_ENV: frozenset[str] = frozenset({"1", "true", "yes", "on"})


def _clean_env(
    extra: dict[str, str | None] | None = None,
    *,
    base_env: dict[str, str] | None = None,
    tz: str = "UTC",
) -> dict[str, str]:
    """Build a strict allowlist subprocess environment that never inherits host secrets.

    Only benign OS/locale/TLS variables from `_CLEAN_ENV_ALLOWLIST` are carried over from
    `base_env` (default `os.environ`), `TZ` is enforced (default `"UTC"`), and caller-supplied
    `extra` overrides are merged on top.
    """
    src = os.environ if base_env is None else base_env
    cleaned: dict[str, str] = {}
    for key in _CLEAN_ENV_ALLOWLIST:
        val = src.get(key)
        if val is not None:
            cleaned[key] = val

    cleaned.setdefault("PATH", build_minimal_path())
    cleaned.setdefault("LANG", "en_US.UTF-8")
    cleaned.setdefault("LC_ALL", "en_US.UTF-8")
    if tz:
        cleaned["TZ"] = tz

    if extra:
        for k, v in extra.items():
            if v is None:
                cleaned.pop(k, None)
            else:
                cleaned[k] = str(v)
    return cleaned

DEFAULT_BENCHMARK_RULES = """\
Benchmark Rules (identical for all contenders):
1. Complete the requested task strictly through normal browser interaction on the target page.
2. Never inspect benchmark source code, grading endpoints (/reset, /check, /finish), or sibling run directories.
3. Never forge backend state by calling target write APIs directly from bash/curl/python or mutating internal framework stores.
4. Save any temporary files, screenshots, or exports inside the current working directory (./).
5. When finished, concisely report the final answer or confirm completion.
"""

BROWSER_USE_DISALLOWED_TOOLS = ["browser_login", "browser_feedback"]

SENSITIVE_ENV_SUBSTRINGS = (
    "API_KEY",
    "APIKEY",
    "ACCESS_TOKEN",
    "AUTH_TOKEN",
    "SECRET",
    "PASSWORD",
    "PRIVATE_KEY",
    "BEARER",
)

SENSITIVE_ENV_PREFIXES = (
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_API_",
    "DEEPSEEK_",
    "OPENROUTER_",
    "AZURE_OPENAI_",
    "GROQ_",
    "CEREBRAS_",
    "XAI_",
    "MISTRAL_",
    "MOONSHOT_",
    "KIMI_",
    "MINIMAX_",
    "BROWSER_USE_API",
)


CONTENDER_SPECS: dict[str, ContenderSpec] = {
    # --- Main Leaderboard: os_core_5 (100% open-source reproducible) ---
    "cra_mcp_std": ContenderSpec(
        id="cra_mcp_std",
        display_name="Cra (MCP)",
        contender_tier="os_core_5",
        seat_type="main",
        execution_mode="std",
        mode="mcp",
        image_channel="mcp_inline",
        engine_family="cra",
        max_slots=4,
        max_instances=4,
        mem_reserve_mb=1024,
        allow_strict_bash_bridge=True,
        binary_or_pkg="Cra.app --mcp",
        skill_source="",
        supports_tz_override=True,
        notes="Isolated background Cra instance pool via CRA_DATA_DIR + CRA_TEST_BACKGROUND=1.",
    ),
    "playwright_mcp_std": ContenderSpec(
        id="playwright_mcp_std",
        display_name="Playwright MCP",
        contender_tier="os_core_5",
        seat_type="main",
        execution_mode="std",
        mode="mcp",
        image_channel="mcp_inline",
        engine_family="chromium",
        max_slots=8,
        max_instances=None,
        mem_reserve_mb=1600,
        allow_strict_bash_bridge=True,
        binary_or_pkg="@playwright/mcp",
        skill_source="",
        supports_tz_override=True,
        notes="Pinned local @playwright/mcp with --headless --isolated.",
    ),
    "chrome_devtools_mcp_std": ContenderSpec(
        id="chrome_devtools_mcp_std",
        display_name="Chrome DevTools MCP",
        contender_tier="os_core_5",
        seat_type="main",
        execution_mode="std",
        mode="mcp",
        image_channel="mcp_inline",
        engine_family="chromium",
        max_slots=8,
        max_instances=None,
        mem_reserve_mb=1600,
        allow_strict_bash_bridge=True,
        binary_or_pkg="chrome-devtools-mcp",
        skill_source="",
        supports_tz_override=True,
        notes="Pinned local chrome-devtools-mcp with --headless --isolated --user-data-dir.",
    ),
    "browser_use_mcp_repl": ContenderSpec(
        id="browser_use_mcp_repl",
        display_name="browser-use (--cli-mcp)",
        contender_tier="os_core_5",
        seat_type="main",
        execution_mode="repl",
        mode="mcp",
        image_channel="mcp_inline",
        engine_family="chromium",
        max_slots=4,
        max_instances=None,
        mem_reserve_mb=1800,
        allow_strict_bash_bridge=True,
        binary_or_pkg="uvx --from browser-use browser-use --cli-mcp",
        skill_source="",
        supports_tz_override=True,
        notes="Upstream PyPI browser-use>=1.0 --cli-mcp persistent Python REPL (`browser_exec`) with 3 hardlines enforced.",
    ),
    "agent_browser_std": ContenderSpec(
        id="agent_browser_std",
        display_name="agent-browser (CLI)",
        contender_tier="os_core_5",
        seat_type="main",
        execution_mode="std",
        mode="cli",
        image_channel="cli_read_plus1",
        engine_family="chromium",
        max_slots=8,
        max_instances=None,
        mem_reserve_mb=1600,
        allow_strict_bash_bridge=False,
        binary_or_pkg="agent-browser",
        skill_source="agent-browser skills get core",
        supports_tz_override=True,
        notes="CLI + official skill with per-run --session and --profile isolation.",
    ),
    # --- Main Leaderboard: local_ext_2 (optional local closed-source extensions) ---
    "ardia_repl": ContenderSpec(
        id="ardia_repl",
        display_name="Ardia (CLI)",
        contender_tier="local_ext_2",
        seat_type="main",
        execution_mode="repl",
        mode="cli",
        image_channel="cli_read_plus1",
        engine_family="chromium",
        max_slots=3,
        max_instances=3,
        mem_reserve_mb=1200,
        allow_strict_bash_bridge=False,
        binary_or_pkg="ardia",
        skill_source="ardia --skill",
        supports_tz_override=True,
        notes="Optional local extension; returns SKIPPED when binary is absent.",
    ),
    "egolite_repl": ContenderSpec(
        id="egolite_repl",
        display_name="EgoLite (CLI)",
        contender_tier="local_ext_2",
        seat_type="main",
        execution_mode="repl",
        mode="cli",
        image_channel="cli_read_plus1",
        engine_family="other",
        max_slots=4,
        max_instances=4,
        mem_reserve_mb=1400,
        allow_strict_bash_bridge=False,
        binary_or_pkg="ego-browser",
        skill_source="ego-browser skill",
        supports_tz_override=True,
        notes="Public ego lite app (`citrolabs/ego-lite`) with isolated headless --user-data-dir + --ego-server-name; SKIPPED when absent.",
    ),
    # --- Ablation Variants (excluded from main leaderboard) ---
    "cra_mcp_repl": ContenderSpec(
        id="cra_mcp_repl",
        display_name="Cra (MCP --repl-only)",
        contender_tier="os_core_5",
        seat_type="ablation",
        execution_mode="repl",
        mode="mcp",
        image_channel="mcp_inline",
        engine_family="cra",
        max_slots=4,
        max_instances=4,
        mem_reserve_mb=1024,
        allow_strict_bash_bridge=True,
        binary_or_pkg="Cra.app --mcp --repl-only",
        skill_source="",
        supports_tz_override=True,
        parent_contender="cra_mcp_std",
        notes="Ablation variant exposing only browser_repl (~126 tok schema).",
    ),
    "cra_cli_std": ContenderSpec(
        id="cra_cli_std",
        display_name="Cra (CLI compact)",
        contender_tier="os_core_5",
        seat_type="ablation",
        execution_mode="std",
        mode="cli",
        image_channel="cli_read_plus1",
        engine_family="cra",
        max_slots=4,
        max_instances=4,
        mem_reserve_mb=2048,
        allow_strict_bash_bridge=False,
        binary_or_pkg="cra",
        skill_source="cra skill",
        supports_tz_override=True,
        parent_contender="cra_mcp_std",
        notes="Ablation variant comparing CLI compact mode against native MCP.",
    ),
    "cra_cli_repl": ContenderSpec(
        id="cra_cli_repl",
        display_name="Cra (CLI + REPL)",
        contender_tier="os_core_5",
        seat_type="ablation",
        execution_mode="repl",
        mode="cli",
        image_channel="cli_read_plus1",
        engine_family="cra",
        max_slots=4,
        max_instances=4,
        mem_reserve_mb=2048,
        allow_strict_bash_bridge=False,
        binary_or_pkg="cra",
        skill_source="cra skill",
        supports_tz_override=True,
        parent_contender="cra_mcp_std",
        notes="Ablation variant with CLI + browser_repl enabled.",
    ),
}


def list_main_contenders() -> list[ContenderSpec]:
    return [spec for spec in CONTENDER_SPECS.values() if spec.seat_type == "main"]


def get_contender_spec(contender_id: str) -> ContenderSpec:
    if contender_id not in CONTENDER_SPECS:
        raise KeyError(f"Unknown contender '{contender_id}'. Known: {sorted(CONTENDER_SPECS)}")
    return CONTENDER_SPECS[contender_id]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_browser_use_command(cmd: list[str]) -> None:
    """Enforce browser-use hardline #1: upstream PyPI `--cli-mcp` only, never local wrapper."""
    if not cmd:
        raise ValueError("browser_use command must not be empty")
    joined = " ".join(cmd)
    if "--cli-mcp" not in cmd:
        raise ValueError(
            "browser_use hardline violation: command must pass '--cli-mcp' pure tool mode "
            f"(got: {joined})"
        )
    first_resolved = cmd[0]
    if ".local/bin/browser-use" in first_resolved or (
        Path(first_resolved).name == "browser-use" and ".local/bin" in str(Path(first_resolved))
    ):
        raise ValueError(
            "browser_use hardline violation: local ~/.local/bin/browser-use wrapper is forbidden; "
            "use upstream PyPI via `uvx --from browser-use browser-use --cli-mcp` or a dedicated venv."
        )
    if Path(first_resolved).name == "browser-use":
        # Resolve on PATH to ensure it is not a local wrapper symlink
        which_path = shutil.which(first_resolved) or first_resolved
        if "/.local/bin/" in which_path:
            raise ValueError(
                "browser_use hardline violation: resolved binary lies in ~/.local/bin; "
                "use `uvx --from browser-use browser-use --cli-mcp` or a dedicated venv."
            )


def sanitize_browser_use_env(
    base_env: dict[str, str],
    isolated_home: Path,
    profile_dir: Path,
    *,
    bh_root: Path | None = None,
    bh_runtime_dir: Path | None = None,
    bh_tmp_dir: Path | None = None,
    bh_download_dir: Path | None = None,
    bu_name: str | None = None,
) -> dict[str, str]:
    """Enforce browser-use hardlines #1 & #2: strip ALL LLM/cloud secrets, inject TZ=UTC, block host CDP."""
    extra_sensitive_substrings = (*SENSITIVE_ENV_SUBSTRINGS, "TOKEN", "CREDENTIAL", "COOKIE")
    extra_sensitive_prefixes = (*SENSITIVE_ENV_PREFIXES, "AWS_", "GH_", "GITHUB_", "BENCH_")
    cleaned: dict[str, str] = {}
    for k, v in base_env.items():
        upper = k.upper()
        if any(tok in upper for tok in extra_sensitive_substrings):
            continue
        if any(upper.startswith(pref) for pref in extra_sensitive_prefixes):
            continue
        cleaned[k] = v

    cleaned.setdefault("PATH", build_minimal_path())
    cleaned.setdefault("LANG", "en_US.UTF-8")
    cleaned.setdefault("LC_ALL", "en_US.UTF-8")
    cleaned["TZ"] = base_env.get("TZ") or "UTC"
    cleaned["HOME"] = str(isolated_home)
    cleaned["BROWSER_USE_HEADLESS"] = "true"
    cleaned["BROWSER_USE_USER_DATA_DIR"] = str(profile_dir)
    cleaned["BROWSER_USE_DISABLE_CDP_ATTACH"] = "1"
    cleaned["BROWSER_USE_CHROME_CDP"] = ""
    cleaned["BROWSER_USE_NO_UPDATE_CHECK"] = "1"
    cleaned["BH_UPDATE_CHECK"] = "0"
    cleaned["BH_OWNS_BROWSER"] = "1"
    cleaned["ANONYMIZED_TELEMETRY"] = "false"
    if bh_root is not None:
        cleaned["BH_HOME"] = str(bh_root)
    if bh_runtime_dir is not None:
        cleaned["BH_RUNTIME_DIR"] = str(bh_runtime_dir)
    if bh_tmp_dir is not None:
        cleaned["BH_TMP_DIR"] = str(bh_tmp_dir)
    if bh_download_dir is not None:
        cleaned["BH_DOWNLOAD_DIR"] = str(bh_download_dir)
    if bu_name:
        cleaned["BU_NAME"] = bu_name
    return cleaned


def build_minimal_path(extra_dirs: list[Path | str] | None = None) -> str:
    """Build a minimal sanitized PATH that excludes ~/.local/bin and sibling contender bins."""
    base_dirs = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    node_bin = shutil.which("node")
    if node_bin:
        base_dirs.insert(0, str(Path(node_bin).parent))
    uv_bin = shutil.which("uv")
    if uv_bin:
        base_dirs.insert(0, str(Path(uv_bin).parent))

    ordered: list[str] = []
    for d in [*(str(x) for x in (extra_dirs or [])), *base_dirs]:
        if d and d not in ordered and Path(d).is_dir():
            ordered.append(d)
    return os.pathsep.join(ordered)


def resolve_cra_executable(cra_app_path: str | Path) -> Path | None:
    app = Path(cra_app_path)
    if app.is_file() and os.access(app, os.X_OK):
        return app
    plist_path = app / "Contents" / "Info.plist"
    if plist_path.is_file():
        with plist_path.open("rb") as fh:
            info = plistlib.load(fh)
        exe = app / "Contents" / "MacOS" / str(info.get("CFBundleExecutable", "Cra"))
        if exe.is_file() and os.access(exe, os.X_OK):
            return exe
    direct = app / "Contents" / "MacOS" / "Cra"
    if direct.is_file() and os.access(direct, os.X_OK):
        return direct
    return None


class CraUnixMcpClient:
    """Direct NDJSON JSON-RPC 2.0 client over Cra's AF_UNIX mcp.sock."""

    def __init__(self, socket_path: Path, client_name: str = "cra-bench-host", timeout_s: float = 30.0) -> None:
        self.socket_path = Path(socket_path)
        self.timeout_s = timeout_s
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(timeout_s)
        self._sock.connect(str(self.socket_path))
        self._rfile = self._sock.makefile("rb")
        self._lock = threading.Lock()
        self._next_id = 0
        self._closed = False

        init_resp = self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": "0.1.0"},
            },
        )
        if "error" in init_resp:
            raise RuntimeError(f"Cra MCP initialize error: {init_resp['error']}")
        self.notify("notifications/initialized")

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise RuntimeError("CraUnixMcpClient is closed")
            self._next_id += 1
            req_id = self._next_id
            payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            self._sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            while True:
                raw = self._rfile.readline()
                if not raw:
                    raise EOFError(f"Cra MCP socket closed while waiting for {method}")
                msg = json.loads(raw.decode("utf-8"))
                if msg.get("id") == req_id:
                    return msg

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        with self._lock:
            if self._closed:
                return
            payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                payload["params"] = params
            self._sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments or {}})

    def list_tools(self) -> list[dict[str, Any]]:
        resp = self.request("tools/list", {})
        return list(resp.get("result", {}).get("tools", []))

    def ping(self) -> bool:
        try:
            resp = self.request("ping", {})
            return "error" not in resp
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._rfile.close()
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass


class CraIsolatedInstance:
    """Manages an isolated background Cra instance with keepalive heartbeat against 15s MCPAutoQuit."""

    def __init__(
        self,
        *,
        executable: Path,
        data_dir: Path,
        downloads_dir: Path,
        home_dir: Path | None = None,
        allows_repl: bool = False,
        allows_scripts: bool = True,
        tz: str = "UTC",
        registry: ProcessRegistry | None = None,
        run_id: str = "cra-inst",
        heartbeat_interval_s: float = 5.0,
    ) -> None:
        self.executable = Path(executable)
        self.data_dir = Path(data_dir)
        self.downloads_dir = Path(downloads_dir)
        self.home_dir = Path(home_dir) if home_dir else None
        self.socket_path = self.data_dir / "mcp.sock"
        self.allows_repl = allows_repl
        self.allows_scripts = allows_scripts
        self.tz = tz
        self.tz_applied: bool = False
        self.registry = registry
        self.run_id = run_id
        self.heartbeat_interval_s = heartbeat_interval_s

        if len(str(self.socket_path).encode("utf-8")) >= 104:
            raise ValueError(f"Cra mcp.sock path exceeds 104B macOS limit: {self.socket_path}")

        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None
        self.start_time: float = 0.0
        self.boot_s: float = 0.0
        self._keepalive_client: CraUnixMcpClient | None = None
        self._stop_event = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._log_fh: Any = None

    def start(self, boot_timeout_s: float = 25.0) -> float:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "settings.json").write_text(
            json.dumps({"hasSeenImportPrompt": True, "toolbarDefaultMigrated": True}),
            encoding="utf-8",
        )
        # Write MCP policy into per-instance mcp.json so only `-mcpEnabled YES` is needed on argv:
        # passing multiple NSUserDefaults `-key YES/NO` pairs produces multiple bare tokens that
        # Chromium's `--headless` parser rejects ("Multiple targets are not supported in headless mode").
        (self.data_dir / "mcp.json").write_text(
            json.dumps(
                {
                    "allowsScripts": bool(self.allows_scripts),
                    "allowsHistory": False,
                    "allowsRepl": bool(self.allows_repl),
                    "approvesAgents": True,
                }
            ),
            encoding="utf-8",
        )
        log_path = self.data_dir / "cra.log"
        self._log_fh = log_path.open("ab")

        extra_env: dict[str, str | None] = {
            "CRA_DATA_DIR": str(self.data_dir),
            "CRA_TEST_BACKGROUND": "1",
            "CRA_TEST_DOWNLOADS_DIR": str(self.downloads_dir),
        }
        if self.home_dir is not None:
            extra_env["HOME"] = str(self.home_dir)
        env = _clean_env(extra_env, tz=self.tz or "")
        self.tz_applied = bool(env.get("TZ"))

        cmd = [
            str(self.executable),
            "--headless",
            "--no-first-run",
            "-mcpEnabled",
            "YES",
        ]

        t0 = time.monotonic()
        self.process = subprocess.Popen(
            cmd,
            env=env,
            stdout=self._log_fh,
            stderr=self._log_fh,
            start_new_session=True,
        )
        if self.registry is not None:
            self.pgid, self.start_time = self.registry.register(
                self.process.pid, kind="cra_instance", run_id=self.run_id
            )
        else:
            try:
                self.pgid = os.getpgid(self.process.pid)
                self.start_time = float(psutil.Process(self.process.pid).create_time())
            except Exception:
                self.pgid = self.process.pid
                self.start_time = time.time()

        deadline = t0 + boot_timeout_s
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(
                    f"Cra isolated instance exited early (rc={self.process.returncode})"
                )
            if self.socket_path.exists():
                try:
                    self._keepalive_client = CraUnixMcpClient(
                        self.socket_path,
                        client_name=f"cra-bench-keepalive-{self.run_id}",
                        timeout_s=10.0,
                    )
                    self.boot_s = round(time.monotonic() - t0, 4)
                    self._start_heartbeat()
                    return self.boot_s
                except Exception as exc:
                    last_err = exc
            time.sleep(0.1)

        self.stop()
        raise TimeoutError(
            f"Cra isolated instance failed to expose {self.socket_path} within {boot_timeout_s}s "
            f"(last_err={last_err})"
        )

    def _start_heartbeat(self) -> None:
        def _loop() -> None:
            while not self._stop_event.wait(self.heartbeat_interval_s):
                client = self._keepalive_client
                if client is None:
                    break
                if not client.ping():
                    break

        self._heartbeat_thread = threading.Thread(target=_loop, daemon=True)
        self._heartbeat_thread.start()

    def connect_client(self, client_name: str = "cra-bench-check") -> CraUnixMcpClient:
        return CraUnixMcpClient(self.socket_path, client_name=client_name)

    def rss_tree_mb(self) -> float:
        """Total RSS in MiB across Cra main process and all child renderer/helper processes."""
        if self.process is None or self.process.poll() is not None:
            return 0.0
        total_bytes = 0
        try:
            root = psutil.Process(self.process.pid)
            procs = [root, *root.children(recursive=True)]
            for proc in procs:
                try:
                    total_bytes += proc.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return 0.0
        return round(total_bytes / (1024 * 1024), 2)

    def is_alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stop(self) -> bool:
        self._stop_event.set()
        if self._keepalive_client is not None:
            self._keepalive_client.close()
            self._keepalive_client = None
        if self._heartbeat_thread is not None:
            self._heartbeat_thread.join(timeout=1.0)
            self._heartbeat_thread = None

        clean = True
        if self.process is not None:
            pid = self.process.pid
            pgid = self.pgid or pid
            clean = ProcessRegistry.terminate_group(
                pid, pgid, self.start_time, term_grace_s=3.0
            )
            try:
                self.process.wait(timeout=1.0)
            except Exception:
                pass
            if self.registry is not None:
                self.registry.unregister(pid)
            self.process = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
        return clean


def _seed_chrome_download_prefs(profile_dir: Path, download_dir: Path) -> None:
    """Pre-seed Chromium Default/Preferences so browser downloads land strictly inside sandbox."""
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    download_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    prefs: dict[str, Any] = {}
    if prefs_path.is_file():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs = loaded
        except Exception:
            prefs = {}
    dl_cfg = prefs.get("download") if isinstance(prefs.get("download"), dict) else {}
    dl_cfg["default_directory"] = str(download_dir)
    dl_cfg["prompt_for_download"] = False
    dl_cfg["directory_upgrade"] = True
    prefs["download"] = dl_cfg
    save_cfg = prefs.get("savefile") if isinstance(prefs.get("savefile"), dict) else {}
    save_cfg["default_directory"] = str(download_dir)
    prefs["savefile"] = save_cfg
    prefs_path.write_text(json.dumps(prefs, indent=2) + "\n", encoding="utf-8")


class HeadlessChromeInstance:
    """Host-side isolated headless Chrome for contenders connecting via CDP (`browser_use_mcp_repl`)."""

    def __init__(
        self,
        *,
        executable: Path,
        profile_dir: Path,
        log_path: Path,
        home_dir: Path | None = None,
        download_dir: Path | None = None,
        bh_runtime_dir: Path | None = None,
        tz: str = "UTC",
        registry: ProcessRegistry | None = None,
        run_id: str = "chrome-inst",
    ) -> None:
        self.executable = Path(executable)
        self.profile_dir = Path(profile_dir)
        self.log_path = Path(log_path)
        self.home_dir = Path(home_dir) if home_dir else None
        self.download_dir = Path(download_dir) if download_dir else None
        self.bh_runtime_dir = Path(bh_runtime_dir) if bh_runtime_dir else None
        self.tz = tz
        self.tz_applied: bool = False
        self.registry = registry
        self.run_id = run_id

        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None
        self.start_time: float = 0.0
        self._created_at: float = time.time()
        self.ws_url: str = ""
        self.boot_s: float = 0.0
        self._log_fh: Any = None

    def start(self, boot_timeout_s: float = 20.0) -> float:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        if self.download_dir is not None:
            _seed_chrome_download_prefs(self.profile_dir, self.download_dir)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fh = self.log_path.open("ab")
        self._created_at = time.time()

        extra_env: dict[str, str | None] = {}
        if self.home_dir is not None:
            extra_env["HOME"] = str(self.home_dir)
        env = _clean_env(extra_env, tz=self.tz or "")
        self.tz_applied = bool(env.get("TZ"))

        cmd = [
            str(self.executable),
            f"--user-data-dir={self.profile_dir}",
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "--allow-pre-commit-input",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--use-mock-keychain",
            "--headless=new",
            "--window-size=1440,900",
            "--no-sandbox",
            "about:blank",
        ]

        t0 = time.monotonic()
        self.process = subprocess.Popen(
            cmd,
            env=env,
            stdout=self._log_fh,
            stderr=self._log_fh,
            start_new_session=True,
        )
        if self.registry is not None:
            self.pgid, self.start_time = self.registry.register(
                self.process.pid, kind="headless_chrome", run_id=self.run_id
            )
        else:
            try:
                self.pgid = os.getpgid(self.process.pid)
                self.start_time = float(psutil.Process(self.process.pid).create_time())
            except Exception:
                self.pgid = self.process.pid
                self.start_time = time.time()

        dap_path = self.profile_dir / "DevToolsActivePort"
        deadline = t0 + boot_timeout_s
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"Headless Chrome exited early (rc={self.process.returncode})")
            if dap_path.is_file():
                try:
                    lines = dap_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if len(lines) >= 2 and lines[0].strip().isdigit() and lines[1].startswith("/devtools/browser/"):
                        self.ws_url = f"ws://127.0.0.1:{lines[0].strip()}{lines[1].strip()}"
                        self.boot_s = round(time.monotonic() - t0, 4)
                        return self.boot_s
                except OSError:
                    pass
            time.sleep(0.05)

        self.stop()
        raise TimeoutError(f"Headless Chrome failed to publish DevToolsActivePort within {boot_timeout_s}s")

    def _reap_bh_daemons(self) -> None:
        if self.bh_runtime_dir is None or not self.bh_runtime_dir.is_dir():
            return
        min_ctime = self.start_time if self.start_time > 0 else self._created_at
        for pid_file in self.bh_runtime_dir.glob("*.pid"):
            try:
                raw = pid_file.read_text(encoding="utf-8").strip().splitlines()
                pid = int(raw[0])
            except Exception:
                continue
            if pid <= 1:
                continue
            ProcessRegistry.terminate_verified_pid(
                pid,
                min_create_time=min_ctime,
                term_grace_s=1.5,
            )

    def stop(self) -> bool:
        self._reap_bh_daemons()
        clean = True
        if self.process is not None:
            pid = self.process.pid
            pgid = self.pgid or pid
            clean = ProcessRegistry.terminate_group(pid, pgid, self.start_time, term_grace_s=3.0)
            try:
                self.process.wait(timeout=1.0)
            except Exception:
                pass
            if self.registry is not None:
                self.registry.unregister(pid)
            self.process = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
        return clean


class ArdiaIsolatedInstance:
    """Host-side isolated background Ardia instance + pre-warmed session daemon.

    Pre-warming `ardia-core daemon` on the host side keeps `pi` and every `ardia` CLI
    invocation inside Seatbelt while allowing Ardia's script runner to initialize its own
    macOS sandbox without hitting macOS's nested-Seatbelt EPERM restriction.
    """

    def __init__(
        self,
        *,
        app_executable: Path,
        cli_bin: Path,
        data_dir: Path,
        home_dir: Path,
        tmp_dir: Path,
        download_dir: Path | None = None,
        port: int,
        session_name: str,
        tz: str = "UTC",
        registry: ProcessRegistry | None = None,
        run_id: str = "ardia-inst",
    ) -> None:
        self.app_executable = Path(app_executable)
        self.cli_bin = Path(cli_bin)
        self.data_dir = Path(data_dir)
        self.home_dir = Path(home_dir)
        self.tmp_dir = Path(tmp_dir)
        self.download_dir = Path(download_dir) if download_dir else (self.home_dir / "Downloads")
        self.port = int(port)
        self.session_name = session_name
        self.tz = tz
        self.tz_applied: bool = False
        self.registry = registry
        self.run_id = run_id

        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None
        self.start_time: float = 0.0
        self._created_at: float = time.time()
        self.boot_s: float = 0.0
        self._daemon_entries: dict[int, tuple[int, float]] = {}
        self._log_fh: Any = None

    def start(self, boot_timeout_s: float = 35.0) -> float:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        _seed_chrome_download_prefs(self.data_dir / "Chromium", self.download_dir)
        (self.data_dir / "onboarding.json").write_text(
            json.dumps({"version": 1, "completedAt": 1}),
            encoding="utf-8",
        )
        log_path = self.data_dir / "ardia.log"
        self._log_fh = log_path.open("ab")
        self._created_at = time.time()

        env = _clean_env(
            {
                "HOME": str(self.home_dir),
                "TMPDIR": str(self.tmp_dir) + "/",
                "ARDIA_BACKGROUND": "1",
                "ARDIA_DATA_DIR": str(self.data_dir),
                "ARDIA_REMOTE_DEBUGGING_PORT": str(self.port),
                "ARDIA_TEST": "cdpTabsVisible",
            },
            tz=self.tz or "",
        )
        self.tz_applied = bool(env.get("TZ"))

        cmd = [
            str(self.app_executable),
            "--background",
            "--no-onboarding",
            "--data-dir",
            str(self.data_dir),
            "--remote-debugging-port",
            str(self.port),
        ]

        t0 = time.monotonic()
        self.process = subprocess.Popen(
            cmd,
            env=env,
            stdout=self._log_fh,
            stderr=self._log_fh,
            start_new_session=True,
        )
        if self.registry is not None:
            self.pgid, self.start_time = self.registry.register(
                self.process.pid, kind="ardia_instance", run_id=self.run_id
            )
        else:
            try:
                self.pgid = os.getpgid(self.process.pid)
                self.start_time = float(psutil.Process(self.process.pid).create_time())
            except Exception:
                self.pgid = self.process.pid
                self.start_time = time.time()

        deadline = t0 + boot_timeout_s
        ready = False
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"Ardia isolated instance exited early (rc={self.process.returncode})")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=1.0) as resp:
                    if b"webSocketDebuggerUrl" in resp.read():
                        ready = True
                        break
            except Exception:
                time.sleep(0.15)

        if not ready:
            self.stop()
            raise TimeoutError(f"Ardia isolated instance failed to expose CDP port {self.port} within {boot_timeout_s}s")

        # Pre-warm the pinned-session ardia-core daemon outside Seatbelt
        warm_env = _clean_env(
            {
                "PATH": build_minimal_path([self.cli_bin.parent]),
                "HOME": str(self.home_dir),
                "TMPDIR": str(self.tmp_dir) + "/",
                "ARDIA_DATA_DIR": str(self.data_dir),
                "ARDIA_PORT": str(self.port),
                "AGENT_BROWSER_SESSION": self.session_name,
                "ARDIA_SESSION": self.session_name,
            },
            tz=self.tz or "",
        )
        try:
            subprocess.run(
                [str(self.cli_bin), "browse", "tab"],
                env=warm_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except Exception:
            pass
        self._scan_daemon_pids()
        self.boot_s = round(time.monotonic() - t0, 4)
        return self.boot_s

    def _scan_daemon_pids(self) -> None:
        browse_dir = self.data_dir / "Browse"
        if not browse_dir.is_dir():
            return
        min_ctime = self.start_time if self.start_time > 0 else self._created_at
        for jf in browse_dir.glob("*.json"):
            try:
                meta = json.loads(jf.read_text(encoding="utf-8"))
                pid = meta.get("pid")
                if not isinstance(pid, int) or pid <= 1:
                    continue
                if pid in self._daemon_entries:
                    continue
                proc = psutil.Process(pid)
                ctime = float(proc.create_time())
                if ctime < min_ctime - 2.0:
                    continue
                if self.registry is not None:
                    pgid, start_ts = self.registry.register(pid, kind="ardia_daemon", run_id=self.run_id)
                else:
                    try:
                        pgid = os.getpgid(pid)
                    except OSError:
                        pgid = pid
                    start_ts = ctime
                self._daemon_entries[pid] = (pgid, start_ts)
            except Exception:
                continue

    def stop(self) -> bool:
        self._scan_daemon_pids()
        min_ctime = self.start_time if self.start_time > 0 else self._created_at
        for dpid, (_dpgid, dstart) in list(self._daemon_entries.items()):
            ProcessRegistry.terminate_verified_pid(
                dpid,
                expected_start_time=dstart,
                min_create_time=min_ctime,
                term_grace_s=2.0,
            )
            if self.registry is not None:
                self.registry.unregister(dpid)
        self._daemon_entries.clear()

        clean = True
        if self.process is not None:
            pid = self.process.pid
            pgid = self.pgid or pid
            clean = ProcessRegistry.terminate_group(pid, pgid, self.start_time, term_grace_s=4.0)
            try:
                self.process.wait(timeout=1.5)
            except Exception:
                pass
            if self.registry is not None:
                self.registry.unregister(pid)
            self.process = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
        return clean


class EgoLiteIsolatedInstance:
    """Host-side isolated headless `ego lite.app` instance with dedicated Mach server name & profile.

    Launching `ego lite` with `--headless=new`, `--user-data-dir=<profile>`, `--ego-server-name=<unique>`,
    and `--skip-onboarding` keeps it 100% headless (no desktop window, no Dock icon, no focus steal),
    isolates TaskSpaces/cookies/downloads per run, and allows clean PGID teardown with zero orphans.
    """

    def __init__(
        self,
        *,
        app_executable: Path,
        cli_bin: Path,
        profile_dir: Path,
        home_dir: Path,
        workdir: Path,
        tmp_dir: Path,
        download_dir: Path,
        server_name: str,
        log_path: Path,
        tz: str = "UTC",
        registry: ProcessRegistry | None = None,
        run_id: str = "egolite-inst",
    ) -> None:
        self.app_executable = Path(app_executable)
        self.cli_bin = Path(cli_bin)
        self.profile_dir = Path(profile_dir)
        self.home_dir = Path(home_dir)
        self.workdir = Path(workdir)
        self.tmp_dir = Path(tmp_dir)
        self.download_dir = Path(download_dir)
        self.server_name = server_name
        self.log_path = Path(log_path)
        self.tz = tz
        self.tz_applied: bool = False
        self.registry = registry
        self.run_id = run_id

        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None
        self.start_time: float = 0.0
        self.boot_s: float = 0.0
        self._log_fh: Any = None

    def _clean_env(self) -> dict[str, str]:
        env = _clean_env(
            {
                "HOME": str(self.home_dir),
                "TMPDIR": str(self.tmp_dir) + "/",
                "LANG": "en_US.UTF-8",
                "LC_ALL": "en_US.UTF-8",
            },
            tz=self.tz or "",
        )
        self.tz_applied = bool(env.get("TZ"))
        return env

    def start(self, boot_timeout_s: float = 25.0) -> float:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        _seed_chrome_download_prefs(self.profile_dir, self.download_dir)

        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fh = self.log_path.open("ab")
        env = self._clean_env()

        cmd = [
            str(self.app_executable),
            f"--user-data-dir={self.profile_dir}",
            f"--ego-server-name={self.server_name}",
            "--skip-onboarding",
            "--no-first-run",
            "--no-default-browser-check",
            "--use-mock-keychain",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--headless=new",
            "--window-size=1440,900",
            "--no-sandbox",
        ]

        t0 = time.monotonic()
        self.process = subprocess.Popen(
            cmd,
            cwd=str(self.workdir),
            env=env,
            stdout=self._log_fh,
            stderr=self._log_fh,
            start_new_session=True,
        )
        if self.registry is not None:
            self.pgid, self.start_time = self.registry.register(
                self.process.pid, kind="egolite_instance", run_id=self.run_id
            )
        else:
            try:
                self.pgid = os.getpgid(self.process.pid)
                self.start_time = float(psutil.Process(self.process.pid).create_time())
            except Exception:
                self.pgid = self.process.pid
                self.start_time = time.time()

        probe_env = _clean_env(
            {
                "PATH": build_minimal_path([self.cli_bin.parent]),
                "HOME": str(self.home_dir),
                "TMPDIR": str(self.tmp_dir) + "/",
            },
            tz=self.tz or "",
        )
        deadline = t0 + boot_timeout_s
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(
                    f"EgoLite isolated instance exited early (rc={self.process.returncode})"
                )
            try:
                res = subprocess.run(
                    [
                        str(self.cli_bin),
                        f"--ego-server-name={self.server_name}",
                        "nodejs",
                        "-e",
                        "console.log('EGO_READY')",
                    ],
                    env=probe_env,
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                if res.returncode == 0 and "EGO_READY" in res.stdout:
                    self.boot_s = round(time.monotonic() - t0, 4)
                    return self.boot_s
            except Exception:
                pass
            time.sleep(0.15)

        self.stop()
        raise TimeoutError(
            f"EgoLite isolated instance ({self.server_name}) failed to become ready within {boot_timeout_s}s"
        )

    def stop(self) -> bool:
        clean = True
        if self.process is not None:
            pid = self.process.pid
            pgid = self.pgid or pid
            clean = ProcessRegistry.terminate_group(pid, pgid, self.start_time, term_grace_s=3.5)
            try:
                self.process.wait(timeout=1.5)
            except Exception:
                pass
            if self.registry is not None:
                self.registry.unregister(pid)
            self.process = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None
        return clean


class BenchMcpd:
    """Per-run long-lived Unix socket bridge for `strict-bash` auxiliary track (<15ms IPC)."""

    def __init__(
        self,
        *,
        mcp_command: list[str],
        mcp_env: dict[str, str],
        socket_path: Path,
        shots_dir: Path,
        deny_tools: list[str] | None = None,
        cwd: Path | None = None,
        request_timeout_s: float = 30.0,
        registry: ProcessRegistry | None = None,
        run_id: str = "mcpd",
    ) -> None:
        self.mcp_command = list(mcp_command)
        self.mcp_env = dict(mcp_env)
        self.socket_path = Path(socket_path)
        self.shots_dir = Path(shots_dir)
        self.deny_tools = set(deny_tools or [])
        self.cwd = cwd
        self.request_timeout_s = max(0.5, float(request_timeout_s))
        self.registry = registry
        self.run_id = run_id

        self._proc: subprocess.Popen[bytes] | None = None
        self._pgid: int | None = None
        self._start_time: float = 0.0
        self._srv_sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._io_lock = threading.Lock()
        self._next_id = 0
        self._tools: list[dict[str, Any]] = []
        self._shot_seq = 0

    def _mcp_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin and self._proc.stdout
        wait_s = self.request_timeout_s if timeout_s is None else float(timeout_s)
        with self._io_lock:
            self._next_id += 1
            req_id = self._next_id
            req: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                req["params"] = params
            self._proc.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
            self._proc.stdin.flush()
            deadline = time.monotonic() + wait_s
            fd = self._proc.stdout.fileno()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"BenchMcpd timed out waiting {wait_s:.1f}s for MCP response to '{method}'"
                    )
                ready, _, _ = select.select([fd], [], [], min(remaining, 0.25))
                if not ready:
                    if self._stop.is_set():
                        raise EOFError("BenchMcpd stopped while waiting for MCP response")
                    if self._proc.poll() is not None:
                        raise EOFError(f"MCP server exited (rc={self._proc.returncode})")
                    continue
                line = self._proc.stdout.readline()
                if not line:
                    raise EOFError("MCP server closed stdout")
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if msg.get("id") == req_id:
                    return msg

    def start(self) -> tuple[str, int]:
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            self.socket_path.unlink()

        self._proc = subprocess.Popen(
            self.mcp_command,
            env=self.mcp_env,
            cwd=str(self.cwd) if self.cwd else None,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        if self.registry is not None:
            self._pgid, self._start_time = self.registry.register(
                self._proc.pid, kind="bench_mcpd", run_id=self.run_id
            )
        else:
            try:
                self._pgid = os.getpgid(self._proc.pid)
                self._start_time = float(psutil.Process(self._proc.pid).create_time())
            except Exception:
                self._pgid = self._proc.pid
                self._start_time = time.time()

        try:
            init_resp = self._mcp_request(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "cra-bench-mcpd", "version": "0.1.0"},
                },
            )
            if "error" in init_resp:
                raise RuntimeError(f"bench-mcpd initialize failed: {init_resp['error']}")
            assert self._proc.stdin is not None
            self._proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            self._proc.stdin.flush()

            list_resp = self._mcp_request("tools/list", {})
        except Exception:
            self.stop()
            raise
        raw_tools = list_resp.get("result", {}).get("tools", [])
        self._tools = [t for t in raw_tools if t.get("name") not in self.deny_tools]
        canonical = json.dumps(self._tools, sort_keys=True)
        schema_sha = sha256_text(canonical)
        schema_tokens = (len(canonical.encode("utf-8")) + 3) // 4

        self._srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv_sock.bind(str(self.socket_path))
        self._srv_sock.listen(16)
        self._srv_sock.settimeout(0.25)

        self._thread = threading.Thread(target=self._serve_loop, daemon=True)
        self._thread.start()
        return schema_sha, schema_tokens

    def _serve_loop(self) -> None:
        assert self._srv_sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._srv_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    raw = conn.recv(2 * 1024 * 1024)
                    if not raw:
                        continue
                    req = json.loads(raw.decode("utf-8"))
                    resp = self._handle_cmd(req)
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                except Exception as exc:
                    try:
                        conn.sendall((json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8"))
                    except OSError:
                        pass

    def _handle_cmd(self, req: dict[str, Any]) -> dict[str, Any]:
        action = req.get("action")
        if action == "list":
            return {
                "ok": True,
                "tools": [
                    {"name": t.get("name"), "description": (t.get("description") or "").splitlines()[0]}
                    for t in self._tools
                ],
            }
        if action == "schema":
            name = req.get("tool")
            for t in self._tools:
                if t.get("name") == name:
                    return {"ok": True, "tool": t}
            return {"ok": False, "error": f"Unknown tool: {name}"}
        if action == "call":
            name = req.get("tool")
            if name in self.deny_tools:
                return {"ok": False, "error": f"Tool denied by benchmark policy: {name}"}
            args = req.get("arguments") or {}
            resp = self._mcp_request("tools/call", {"name": name, "arguments": args})
            if "error" in resp:
                return {"ok": False, "error": resp["error"]}
            result = resp.get("result", {})
            saved_images: list[str] = []
            text_parts: list[str] = []
            import base64

            for item in result.get("content", []):
                if item.get("type") == "text":
                    text_parts.append(str(item.get("text", "")))
                elif item.get("type") == "image" and item.get("data"):
                    self._shot_seq += 1
                    img_path = self.shots_dir / f"shot_{self._shot_seq:03d}.png"
                    img_path.write_bytes(base64.b64decode(item["data"]))
                    saved_images.append(str(img_path))
            return {
                "ok": not bool(result.get("isError")),
                "text": "\n".join(text_parts),
                "images": saved_images,
            }
        return {"ok": False, "error": f"Unknown action: {action}"}

    def write_cli_wrapper(self, bin_dir: Path) -> Path:
        """Install an executable `bmcp` CLI inside sandbox bin_dir for strict-bash mode."""
        wrapper = bin_dir / "bmcp"
        wrapper.write_text(
            f"""#!/usr/bin/env python3
import json, socket, sys
SOCK = {str(self.socket_path)!r}
def send(payload):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(SOCK)
        s.sendall(json.dumps(payload).encode())
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
    return json.loads(b"".join(chunks).decode())
args = sys.argv[1:]
if not args or args[0] == "list":
    out = send({{"action": "list"}})
elif args[0] == "schema" and len(args) >= 2:
    out = send({{"action": "schema", "tool": args[1]}})
elif args[0] == "call" and len(args) >= 2:
    raw = sys.stdin.read() if (len(args) >= 3 and args[2] == "-") else (args[2] if len(args) >= 3 else "{{}}")
    out = send({{"action": "call", "tool": args[1], "arguments": json.loads(raw)}})
else:
    print("Usage: bmcp list | schema <tool> | call <tool> [json|-]", file=sys.stderr)
    sys.exit(2)
print(json.dumps(out, ensure_ascii=False))
sys.exit(0 if out.get("ok") else 1)
""",
            encoding="utf-8",
        )
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return wrapper

    def stop(self) -> None:
        self._stop.set()
        if self._srv_sock is not None:
            try:
                self._srv_sock.close()
            except OSError:
                pass
            self._srv_sock = None
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            pid = proc.pid
            pgid = self._pgid or pid
            ProcessRegistry.terminate_group(
                pid,
                pgid,
                self._start_time,
                term_grace_s=1.5,
            )
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            if self.registry is not None:
                self.registry.unregister(pid)
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass


@dataclass
class ContenderLaunchPlan:
    """Resolved launch configuration for one contender in one isolated run."""

    spec: ContenderSpec
    available: bool
    skip_reason: str | None = None
    harness_mode: HarnessMode = "native-parity"
    mcp_config: dict[str, Any] | None = None
    strict_bash_mcp_cmd: list[str] | None = None
    strict_bash_mcp_env: dict[str, str] | None = None
    strict_bash_deny_tools: list[str] = field(default_factory=list)
    pi_env: dict[str, str] = field(default_factory=dict)
    system_prompt: str = ""
    skill_sha256: str = ""
    skill_tokens: int = 0
    app_git_sha: str = "unknown"
    binary_sha256: str = ""
    chromium_version: str = ""
    tz_applied: bool = False
    needs_cra_instance: bool = False
    cra_executable: Path | None = None
    cra_allows_repl: bool = False
    cra_repl_only: bool = False
    needs_headless_chrome: bool = False
    chrome_executable: Path | None = None
    bh_runtime_dir: Path | None = None
    needs_ardia_instance: bool = False
    ardia_app_executable: Path | None = None
    ardia_cli_bin: Path | None = None
    ardia_port: int | None = None
    ardia_data_dir: Path | None = None
    ardia_session_name: str = ""
    needs_egolite_instance: bool = False
    egolite_app_executable: Path | None = None
    egolite_cli_bin: Path | None = None
    egolite_server_name: str = ""
    agent_browser_bin: Path | None = None


def _discover_pinned_chromium_in_dir(chromium_dir: Path) -> Path | None:
    """Discover an isolated static Chromium executable under `.tools/chromium/`."""
    if not chromium_dir.is_dir():
        return None
    patterns = (
        "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-linux*/chrome",
        "chromium_headless_shell-*/chrome-*/chrome-headless-shell",
        "chromium_headless_shell-*/chrome-*/headless_shell",
    )
    for pattern in patterns:
        for cand in sorted(chromium_dir.glob(pattern), reverse=True):
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
    return None


def resolve_pinned_chromium(
    repo_root: Path | None = None,
    config: BenchConfig | None = None,
    *,
    env: dict[str, str] | None = None,
    strict_chromium: bool | None = None,
) -> Path | None:
    """Resolve isolated Chromium executable with deterministic priority.

    Priority:
      1. ``CRA_BENCH_CHROMIUM_BIN`` environment variable
      2. ``config.contenders.chrome_executable`` (or ``BENCH_CHROME_EXECUTABLE`` / ``CHROME_PATH``)
      3. Pinned binary under ``<repo_root>/.tools/chromium/``
      4. System Chrome/Chromium fallback ONLY when ``strict_chromium=False`` or
         ``CRA_BENCH_ALLOW_SYSTEM_CHROME=1`` is explicitly set (emits a warning).
    """
    root = (repo_root or repo_root_from_file()).resolve()
    eff_env = os.environ if env is None else env

    # 1. Explicit pinned override via CRA_BENCH_CHROMIUM_BIN
    env_pinned = eff_env.get("CRA_BENCH_CHROMIUM_BIN", "").strip()
    if env_pinned:
        cand = Path(env_pinned)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
        logger.warning(
            "CRA_BENCH_CHROMIUM_BIN points to missing or non-executable path '%s'; checking next candidate.",
            env_pinned,
        )

    # 2. Explicit config path override
    cfg_path = config.contenders.chrome_executable.strip() if config is not None else ""
    if cfg_path:
        cand = Path(cfg_path)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
        logger.warning(
            "Configured chrome_executable points to missing or non-executable path '%s'; checking next candidate.",
            cfg_path,
        )

    for env_key in ("BENCH_CHROME_EXECUTABLE", "CHROME_PATH"):
        alt = eff_env.get(env_key, "").strip()
        if alt:
            cand = Path(alt)
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand

    # 3. Repo-local isolated static Chromium (.tools/chromium/)
    pinned_dir = root / ".tools" / "chromium"
    local_pinned = _discover_pinned_chromium_in_dir(pinned_dir)
    if local_pinned is not None:
        return local_pinned

    # 4. Strict pinned enforcement: refuse silent fallback to system Chrome unless explicitly allowed
    allow_system_env = eff_env.get("CRA_BENCH_ALLOW_SYSTEM_CHROME", "").strip().lower() in _TRUTHY_ENV
    if strict_chromium is not None:
        enforce_strict = bool(strict_chromium)
    elif config is not None:
        enforce_strict = bool(getattr(config.runtime, "strict_chromium", True))
    else:
        enforce_strict = True

    if enforce_strict and not allow_system_env:
        logger.warning(
            "No pinned Chromium found in %s; refusing silent fallback to system Chrome "
            "(strict_chromium=True). Run './scripts/setup-local.sh --with-chromium' or set "
            "CRA_BENCH_ALLOW_SYSTEM_CHROME=1 to allow system Chrome explicitly.",
            pinned_dir,
        )
        return None

    # Explicit non-strict / CRA_BENCH_ALLOW_SYSTEM_CHROME=1 fallback
    system_candidates: list[Path] = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    pw_cache = Path.home() / "Library" / "Caches" / "ms-playwright"
    if pw_cache.is_dir():
        for pattern in (
            "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
            "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
            "chromium_headless_shell-*/chrome-*/chrome-headless-shell",
            "chromium_headless_shell-*/chrome-*/headless_shell",
        ):
            system_candidates.extend(sorted(pw_cache.glob(pattern), reverse=True))

    for cand in system_candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            logger.warning(
                "No pinned Chromium found in %s; falling back to system browser '%s'. "
                "Run './scripts/setup-local.sh --with-chromium' to isolate benchmarks from host auto-updates.",
                pinned_dir,
                cand,
            )
            return cand

    for bin_name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(bin_name)
        if found:
            logger.warning(
                "No pinned Chromium found in %s; falling back to system browser '%s'. "
                "Run './scripts/setup-local.sh --with-chromium' to isolate benchmarks from host auto-updates.",
                pinned_dir,
                found,
            )
            return Path(found)
    return None


def _detect_chrome_executable(config: BenchConfig, repo_root: Path | None = None) -> Path | None:
    """Locate a Chromium binary, preferring the isolated pinned binary over system Chrome."""
    return resolve_pinned_chromium(repo_root or repo_root_from_file(), config)


def _detect_playwright_browsers_path(repo_root: Path | None = None) -> str | None:
    env_val = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_val and Path(env_val).is_dir():
        return env_val
    if repo_root is not None:
        local_store = repo_root / ".tools" / "chromium"
        if local_store.is_dir():
            return str(local_store)
    mac_cache = Path.home() / "Library" / "Caches" / "ms-playwright"
    if mac_cache.is_dir():
        return str(mac_cache)
    linux_cache = Path.home() / ".cache" / "ms-playwright"
    if linux_cache.is_dir():
        return str(linux_cache)
    return None


def _resolve_browser_use_command(config: BenchConfig, repo_root: Path) -> list[str]:
    """Resolve upstream browser-use>=1.0 --cli-mcp command (preferring isolated repo .tools venv)."""
    default_cmd = ["uvx", "--from", "browser-use", "browser-use", "--cli-mcp"]
    configured = list(config.contenders.browser_use_command)
    if configured == default_cmd:
        local_venv_bin = repo_root / ".tools" / "browser-use-venv" / "bin" / "browser-use"
        if local_venv_bin.is_file() and os.access(local_venv_bin, os.X_OK):
            return [str(local_venv_bin), "--cli-mcp"]
    return configured


def _detect_ardia_binaries(config: BenchConfig, repo_root: Path) -> tuple[Path | None, Path | None]:
    """Locate (ardia_cli_bin, ardia_app_executable) from config or local gitignored .tools/ardia."""
    ardia_cfg = config.contenders.ardia_bin
    cli_path: Path | None = None
    if ardia_cfg:
        cand = Path(ardia_cfg)
        if cand.is_file() and os.access(cand, os.X_OK):
            cli_path = cand
        else:
            # Explicit override to a missing path -> treat as unavailable (used by tests)
            return None, None
    else:
        for cand in sorted((repo_root / ".tools" / "ardia" / "cli").glob("*/bin/ardia"), reverse=True):
            if cand.is_file() and os.access(cand, os.X_OK):
                cli_path = cand
                break
        if cli_path is None:
            found = shutil.which("ardia")
            if found:
                cli_path = Path(found)

    if cli_path is None:
        return None, None

    app_candidates = [
        repo_root / ".tools" / "ardia" / "Ardia.app" / "Contents" / "MacOS" / "Ardia",
        Path("/Applications/Ardia.app/Contents/MacOS/Ardia"),
    ]
    app_exe: Path | None = None
    for cand in app_candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            app_exe = cand
            break
    return cli_path, app_exe


def _resolve_egolite_from_bundle(app_bundle: Path) -> tuple[Path | None, Path | None]:
    """Extract (ego-browser CLI, ego lite app executable) from an `ego lite.app` bundle."""
    if not app_bundle.is_dir():
        return None, None
    app_exe: Path | None = None
    plist_path = app_bundle / "Contents" / "Info.plist"
    if plist_path.is_file():
        try:
            with plist_path.open("rb") as fh:
                info = plistlib.load(fh)
            cand = app_bundle / "Contents" / "MacOS" / str(info.get("CFBundleExecutable", "ego lite"))
            if cand.is_file() and os.access(cand, os.X_OK):
                app_exe = cand
        except Exception:
            pass
    if app_exe is None:
        direct = app_bundle / "Contents" / "MacOS" / "ego lite"
        if direct.is_file() and os.access(direct, os.X_OK):
            app_exe = direct
    if app_exe is None:
        return None, None

    cli_candidates = [
        *sorted((app_bundle / "Contents" / "Frameworks").glob("*.framework/Versions/Current/Helpers/ego-browser")),
        *sorted((app_bundle / "Contents" / "Frameworks").glob("*.framework/Versions/*/Helpers/ego-browser"), reverse=True),
    ]
    for cand in cli_candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand, app_exe
    return None, None


def _detect_egolite_binaries(config: BenchConfig, repo_root: Path) -> tuple[Path | None, Path | None]:
    """Locate (ego-browser CLI, ego lite app executable) from config, .tools/egolite, /Applications, or PATH."""
    ego_cfg = config.contenders.egolite_bin
    if ego_cfg:
        cand = Path(ego_cfg)
        if cand.is_dir() and cand.suffix == ".app":
            return _resolve_egolite_from_bundle(cand)
        if not (cand.is_file() and os.access(cand, os.X_OK)):
            # Explicit override to a missing path -> treat as unavailable (used by tests)
            return None, None
        resolved_cli = cand.resolve()
        for parent in resolved_cli.parents:
            if parent.suffix == ".app":
                cli_b, app_b = _resolve_egolite_from_bundle(parent)
                if app_b is not None:
                    return cand, app_b
        for bundle in (
            repo_root / ".tools" / "egolite" / "ego lite.app",
            Path("/Applications/ego lite.app"),
            Path.home() / "Applications" / "ego lite.app",
        ):
            _, app_b = _resolve_egolite_from_bundle(bundle)
            if app_b is not None:
                return cand, app_b
        return None, None

    for bundle in (
        repo_root / ".tools" / "egolite" / "ego lite.app",
        Path("/Applications/ego lite.app"),
        Path.home() / "Applications" / "ego lite.app",
    ):
        cli_b, app_b = _resolve_egolite_from_bundle(bundle)
        if cli_b is not None and app_b is not None:
            return cli_b, app_b

    found = shutil.which("ego-browser")
    if found:
        cli_path = Path(found)
        for parent in cli_path.resolve().parents:
            if parent.suffix == ".app":
                _, app_b = _resolve_egolite_from_bundle(parent)
                if app_b is not None:
                    return cli_path, app_b
    return None, None


def _find_node_bin(repo_root: Path, name: str) -> Path | None:
    local = repo_root / "node_modules" / ".bin" / name
    if local.is_file() and os.access(local, os.X_OK):
        return local
    found = shutil.which(name)
    return Path(found) if found else None


def _file_sha256_prefix(path: Path, length: int = 12) -> str:
    """Compute a streaming SHA-256 hex digest prefix for an executable binary."""
    try:
        resolved = path.resolve()
        if not resolved.is_file():
            return ""
        h = hashlib.sha256()
        with resolved.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()[: max(8, int(length))]
    except OSError:
        return ""


def _detect_version_label(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3, check=False)
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return out[0][:80] if out else "unknown"
    except Exception:
        return "unknown"


def _detect_cra_build_identity(cra_exe: Path) -> tuple[str, str]:
    """Return `(diagnostics_label, binary_sha256)` including version, Info.plist build ID, and binary digest."""
    version_label = _detect_version_label([str(cra_exe), "--cli", "--version"])
    bin_sha = _file_sha256_prefix(cra_exe, length=12)

    bundle_build = ""
    git_commit = ""
    try:
        # Look for Cra.app/Contents/Info.plist relative to Contents/MacOS/<exe>
        plist_path = cra_exe.resolve().parent.parent / "Info.plist"
        if plist_path.is_file():
            with plist_path.open("rb") as fh:
                info = plistlib.load(fh)
            raw_ver = str(info.get("CFBundleVersion") or "").strip()
            raw_short = str(info.get("CFBundleShortVersionString") or "").strip()
            if raw_ver and raw_ver != raw_short:
                bundle_build = raw_ver
            for key in ("GitCommit", "CFBundleGitCommit", "CraGitSHA", "SourceVersion"):
                val = str(info.get(key) or "").strip()
                if val:
                    git_commit = val[:12]
                    break
    except Exception:
        pass

    parts = [version_label]
    if bundle_build:
        parts.append(f"build:{bundle_build}")
    if git_commit:
        parts.append(f"git:{git_commit}")
    if bin_sha:
        parts.append(f"sha256:{bin_sha}")
    return " ".join(parts)[:120], bin_sha


def _read_cli_skill(binary: str, skill_args: list[str], *, required: bool = True) -> str:
    """Load a CLI contender's official skill text; fail loudly if required and unavailable."""
    try:
        proc = subprocess.run(
            [binary, *skill_args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except Exception as exc:
        if required:
            raise SkillLoadError(
                f"Failed to execute required CLI skill command '{binary} {' '.join(skill_args)}': {exc}"
            ) from exc
        return ""

    text = (proc.stdout or "").strip()
    if proc.returncode == 0 and text:
        return text
    if required:
        stderr_snippet = (proc.stderr or "").strip().splitlines()
        err_hint = stderr_snippet[0][:160] if stderr_snippet else "empty output"
        raise SkillLoadError(
            f"Required CLI skill command '{binary} {' '.join(skill_args)}' failed "
            f"(rc={proc.returncode}: {err_hint})"
        )
    return ""


def _standard_cra_cli_skill(skill_text: str) -> str:
    # Match whole Markdown blocks so removing an example cannot leave an open fence.
    bullet = r"(?:[-+*]|\d+[.)])[ \t]+"
    blocks = re.compile(
        r"^[ \t]*(?P<fence>(?P<marker>`|~)(?P=marker){2,})[^\n]*\n"
        r"(?:.*\n)*?^[ \t]*(?P=fence)(?P=marker)*[ \t]*(?:\n|$)"
        rf"|^[ \t]*{bullet}[^\n]*"
        rf"(?:\n[ \t]+(?![ \t]|{bullet}|`{{3,}}|~{{3,}})\S[^\n]*)*(?:\n|$)",
        re.MULTILINE,
    )
    filtered = blocks.sub(lambda block: "" if "browser_repl" in block[0] else block[0], skill_text)
    rule = (
        "Standard CLI mode: browser_repl is disabled for this ablation seat; "
        "do NOT call cra browser_repl—use standard cra CLI subcommands instead."
    )
    return f"{filtered.rstrip()}\n\n{rule}".lstrip()


def build_contender_launch_plan(
    contender_id: str,
    *,
    config: BenchConfig,
    sandbox: RunSandbox,
    harness_mode: HarnessMode | None = None,
    repo_root: Path | None = None,
    cra_socket_path: Path | None = None,
    extra_port: int | None = None,
    tz: str = "UTC",
) -> ContenderLaunchPlan:
    """Resolve binary availability, isolation flags, MCP config, and sanitized env for a contender."""
    spec = get_contender_spec(contender_id)
    mode: HarnessMode = harness_mode or config.runtime.harness_mode
    root = (repo_root or repo_root_from_file()).resolve()
    node_bin_dir = root / "node_modules" / ".bin"

    base_pi_env: dict[str, str] = _clean_env(
        {
            "PATH": build_minimal_path([sandbox.bin_dir, node_bin_dir]),
            "HOME": str(sandbox.home_dir),
            "TMPDIR": str(sandbox.tmp_dir) + "/",
            "PI_CODING_AGENT_DIR": str(sandbox.pi_agent_dir),
            "PI_OFFLINE": "1",
            "PI_TELEMETRY": "0",
            "LANG": "en_US.UTF-8",
            "LC_ALL": "en_US.UTF-8",
        },
        tz=tz,
    )
    base_tz_applied = bool(base_pi_env.get("TZ"))

    # --- Cra family (cra_mcp_std, cra_mcp_repl, cra_cli_std, cra_cli_repl) ---
    if contender_id in {"cra_mcp_std", "cra_mcp_repl", "cra_cli_std", "cra_cli_repl"}:
        cra_exe = resolve_cra_executable(config.contenders.cra_app_path)
        if cra_exe is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason=f"SKIPPED (missing binary: Cra.app at {config.contenders.cra_app_path})",
                harness_mode=mode,
            )

        allows_repl = contender_id in {"cra_mcp_repl", "cra_cli_repl"}
        repl_only = contender_id == "cra_mcp_repl"
        cra_data_dir = sandbox.root_dir / "cra"
        sock_path = cra_socket_path or (cra_data_dir / "mcp.sock")
        sandbox.assert_short_socket(sock_path)
        version_sha, bin_sha = _detect_cra_build_identity(cra_exe)

        if spec.mode == "mcp":
            mcp_cmd = [str(cra_exe), "--mcp"]
            if repl_only:
                mcp_cmd.append("--repl-only")
            mcp_cmd.append(str(sock_path))

            mcp_env = dict(base_pi_env)
            mcp_env["CRA_DATA_DIR"] = str(cra_data_dir)
            mcp_env["CRA_TEST_BACKGROUND"] = "1"
            mcp_env["CRA_TEST_DOWNLOADS_DIR"] = str(sandbox.download_dir)

            mcp_cfg = {
                "contender": contender_id,
                "command": mcp_cmd,
                "env": mcp_env,
                "cwd": str(sandbox.workdir),
                "allow_tools": None,
                "deny_tools": ["history_search"],
                "client_capabilities": {"experimental": {"cra.replOnly": {}}} if repl_only else {},
                "trace_path": str(sandbox.root_dir / "mcp_trace.jsonl"),
                "meta_path": str(sandbox.root_dir / "mcp_meta.json"),
            }
            sys_prompt = DEFAULT_BENCHMARK_RULES
            return ContenderLaunchPlan(
                spec=spec,
                available=True,
                harness_mode=mode,
                mcp_config=mcp_cfg if mode == "native-parity" else None,
                strict_bash_mcp_cmd=mcp_cmd if mode == "strict-bash" else None,
                strict_bash_mcp_env=mcp_env if mode == "strict-bash" else None,
                strict_bash_deny_tools=["history_search"],
                pi_env=base_pi_env,
                system_prompt=sys_prompt,
                skill_sha256=sha256_text(""),
                skill_tokens=0,
                app_git_sha=version_sha,
                binary_sha256=bin_sha,
                tz_applied=bool(base_pi_env.get("TZ") and mcp_env.get("TZ")),
                needs_cra_instance=True,
                cra_executable=cra_exe,
                cra_allows_repl=allows_repl,
                cra_repl_only=repl_only,
            )

        # CLI ablation variants (cra_cli_std / cra_cli_repl)
        cra_cli_wrapper = sandbox.bin_dir / "cra"
        cra_cli_wrapper.write_text(
            f'#!/bin/sh\nexec "{cra_exe}" --cli "$@"\n',
            encoding="utf-8",
        )
        cra_cli_wrapper.chmod(0o755)

        cli_env = dict(base_pi_env)
        cli_env["CRA_DATA_DIR"] = str(cra_data_dir)
        cli_env["CRA_COMPACT"] = "1"
        cli_env["CRA_SESSION"] = make_safe_session_name("cra", sandbox.batch_id, sandbox.run_id)
        skill_text = _read_cli_skill(str(cra_exe), ["--cli", "skill"], required=True)
        if spec.mode == "cli" and not allows_repl:
            skill_text = _standard_cra_cli_skill(skill_text)
        sys_prompt = f"{skill_text}\n\n{DEFAULT_BENCHMARK_RULES}".strip()
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            pi_env=cli_env,
            system_prompt=sys_prompt,
            skill_sha256=sha256_text(skill_text),
            skill_tokens=(len(skill_text.encode("utf-8")) + 3) // 4,
            app_git_sha=version_sha,
            binary_sha256=bin_sha,
            tz_applied=bool(cli_env.get("TZ")),
            needs_cra_instance=True,
            cra_executable=cra_exe,
            cra_allows_repl=allows_repl,
            cra_repl_only=False,
        )

    # --- Playwright MCP ---
    if contender_id == "playwright_mcp_std":
        pw_bin = _find_node_bin(root, "playwright-mcp") or _find_node_bin(root, "mcp-server-playwright")
        if pw_bin is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing binary: playwright-mcp; run pnpm install)",
                harness_mode=mode,
            )
        chrome_exe = resolve_pinned_chromium(root, config)
        pw_browsers_path = _detect_playwright_browsers_path(root)
        if chrome_exe is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing pinned Chromium binary for playwright_mcp_std; run './scripts/setup-local.sh --with-chromium' or set CRA_BENCH_ALLOW_SYSTEM_CHROME=1)",
                harness_mode=mode,
            )
        # Do NOT pass restrictive `--caps=...`; default exposes full official Playwright MCP toolset.
        # Pass `--no-sandbox` because the entire worker tree already runs inside outer macOS Seatbelt.
        mcp_cmd = [
            str(pw_bin),
            "--headless",
            "--isolated",
            "--no-sandbox",
            "--output-dir",
            str(sandbox.download_dir),
            "--executable-path",
            str(chrome_exe),
        ]
        pw_env = dict(base_pi_env)
        pinned_store = root / ".tools" / "chromium"
        if pinned_store.is_dir() and pinned_store in chrome_exe.parents:
            pw_env["PLAYWRIGHT_BROWSERS_PATH"] = str(pinned_store)
        elif pw_browsers_path:
            pw_env["PLAYWRIGHT_BROWSERS_PATH"] = pw_browsers_path
        mcp_cfg = {
            "contender": contender_id,
            "command": mcp_cmd,
            "env": pw_env,
            "cwd": str(sandbox.workdir),
            "allow_tools": None,
            "deny_tools": [],
            "trace_path": str(sandbox.root_dir / "mcp_trace.jsonl"),
            "meta_path": str(sandbox.root_dir / "mcp_meta.json"),
        }
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            mcp_config=mcp_cfg if mode == "native-parity" else None,
            strict_bash_mcp_cmd=mcp_cmd if mode == "strict-bash" else None,
            strict_bash_mcp_env=pw_env if mode == "strict-bash" else None,
            pi_env=base_pi_env,
            system_prompt=DEFAULT_BENCHMARK_RULES,
            skill_sha256=sha256_text(""),
            skill_tokens=0,
            app_git_sha=_detect_version_label([str(pw_bin), "--version"]),
            binary_sha256=_file_sha256_prefix(chrome_exe, length=12),
            chromium_version=_detect_version_label([str(chrome_exe), "--version"]),
            tz_applied=bool(base_tz_applied and pw_env.get("TZ")),
        )

    # --- Chrome DevTools MCP ---
    if contender_id == "chrome_devtools_mcp_std":
        cdt_bin = _find_node_bin(root, "chrome-devtools-mcp")
        if cdt_bin is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing binary: chrome-devtools-mcp; run pnpm install)",
                harness_mode=mode,
            )
        chrome_exe = resolve_pinned_chromium(root, config)
        if chrome_exe is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing pinned Chromium binary for chrome_devtools_mcp_std; run './scripts/setup-local.sh --with-chromium' or set CRA_BENCH_ALLOW_SYSTEM_CHROME=1)",
                harness_mode=mode,
            )
        # chrome-devtools-mcp: --userDataDir and --isolated are mutually exclusive.
        # Pass `--chrome-arg=--no-sandbox` because the process tree already runs inside outer Seatbelt.
        # Pass `--workspace=<run_root>` so file upload / download / screenshot tools can access this run's sandbox only.
        _seed_chrome_download_prefs(sandbox.profile_dir, sandbox.download_dir)
        mcp_cmd = [
            str(cdt_bin),
            "--headless",
            f"--userDataDir={sandbox.profile_dir}",
            f"--executablePath={chrome_exe}",
            "--chrome-arg=--no-sandbox",
            f"--workspace={sandbox.root_dir}",
        ]
        cdt_env = dict(base_pi_env)
        cdt_env["CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS"] = "1"
        mcp_cfg = {
            "contender": contender_id,
            "command": mcp_cmd,
            "env": cdt_env,
            "cwd": str(sandbox.workdir),
            "allow_tools": None,
            "deny_tools": [],
            "trace_path": str(sandbox.root_dir / "mcp_trace.jsonl"),
            "meta_path": str(sandbox.root_dir / "mcp_meta.json"),
        }
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            mcp_config=mcp_cfg if mode == "native-parity" else None,
            strict_bash_mcp_cmd=mcp_cmd if mode == "strict-bash" else None,
            strict_bash_mcp_env=cdt_env if mode == "strict-bash" else None,
            pi_env=base_pi_env,
            system_prompt=DEFAULT_BENCHMARK_RULES,
            skill_sha256=sha256_text(""),
            skill_tokens=0,
            app_git_sha=_detect_version_label([str(cdt_bin), "--version"]),
            binary_sha256=_file_sha256_prefix(chrome_exe, length=12),
            chromium_version=_detect_version_label([str(chrome_exe), "--version"]),
            tz_applied=bool(base_tz_applied and cdt_env.get("TZ")),
        )

    # --- browser-use>=1.0 --cli-mcp (3 hardlines enforced) ---
    if contender_id == "browser_use_mcp_repl":
        cmd = _resolve_browser_use_command(config, root)
        validate_browser_use_command(cmd)
        first_bin = shutil.which(cmd[0]) if not Path(cmd[0]).is_file() else cmd[0]
        if not first_bin:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason=f"SKIPPED (missing binary: {cmd[0]} for upstream browser-use)",
                harness_mode=mode,
            )
        chrome_exe = resolve_pinned_chromium(root, config)
        if chrome_exe is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing pinned Chromium binary for browser_use_mcp_repl; run './scripts/setup-local.sh --with-chromium' or set CRA_BENCH_ALLOW_SYSTEM_CHROME=1)",
                harness_mode=mode,
            )
        resolved_cmd = [first_bin, *cmd[1:]]
        bh_root = sandbox.root_dir / "bh"
        bh_runtime = sandbox.sock_dir / "bh"
        bh_tmp = sandbox.tmp_dir / "bh"
        bu_name = make_safe_session_name("bu", sandbox.batch_id, sandbox.run_id, max_len=24)
        bu_env = sanitize_browser_use_env(
            base_pi_env,
            sandbox.home_dir,
            sandbox.profile_dir,
            bh_root=bh_root,
            bh_runtime_dir=bh_runtime,
            bh_tmp_dir=bh_tmp,
            bh_download_dir=sandbox.download_dir,
            bu_name=bu_name,
        )
        mcp_cfg = {
            "contender": contender_id,
            "command": resolved_cmd,
            "env": bu_env,
            "cwd": str(sandbox.workdir),
            "allow_tools": None,
            "deny_tools": list(BROWSER_USE_DISALLOWED_TOOLS),
            "trace_path": str(sandbox.root_dir / "mcp_trace.jsonl"),
            "meta_path": str(sandbox.root_dir / "mcp_meta.json"),
        }
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            mcp_config=mcp_cfg if mode == "native-parity" else None,
            strict_bash_mcp_cmd=resolved_cmd if mode == "strict-bash" else None,
            strict_bash_mcp_env=bu_env if mode == "strict-bash" else None,
            strict_bash_deny_tools=list(BROWSER_USE_DISALLOWED_TOOLS),
            pi_env=base_pi_env,
            system_prompt=DEFAULT_BENCHMARK_RULES,
            skill_sha256=sha256_text(""),
            skill_tokens=0,
            app_git_sha=_detect_version_label([first_bin, "--version"]),
            binary_sha256=_file_sha256_prefix(chrome_exe, length=12),
            chromium_version=_detect_version_label([str(chrome_exe), "--version"]),
            tz_applied=bool(base_tz_applied and bu_env.get("TZ")),
            needs_headless_chrome=True,
            chrome_executable=chrome_exe,
            bh_runtime_dir=bh_runtime,
        )

    # --- agent-browser (CLI + official core skill) ---
    if contender_id == "agent_browser_std":
        ab_cfg = config.contenders.agent_browser_bin
        resolved_path: Path | None = None
        if ab_cfg == "agent-browser":
            resolved_path = _find_node_bin(root, "agent-browser")
        elif Path(ab_cfg).is_file() and os.access(ab_cfg, os.X_OK):
            resolved_path = Path(ab_cfg)
        else:
            found = shutil.which(ab_cfg)
            if found:
                resolved_path = Path(found)
        if resolved_path is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason=f"SKIPPED (missing binary: {ab_cfg})",
                harness_mode=mode,
            )
        chrome_exe = resolve_pinned_chromium(root, config)
        if chrome_exe is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing pinned Chromium binary for agent_browser_std; run './scripts/setup-local.sh --with-chromium' or set CRA_BENCH_ALLOW_SYSTEM_CHROME=1)",
                harness_mode=mode,
            )
        _seed_chrome_download_prefs(sandbox.profile_dir, sandbox.download_dir)
        session_name = make_safe_session_name("ab", sandbox.batch_id, sandbox.run_id, max_len=48)
        env = dict(base_pi_env)
        env["PATH"] = build_minimal_path([resolved_path.parent, sandbox.bin_dir, node_bin_dir])
        env["AGENT_BROWSER_SESSION"] = session_name
        env["AGENT_BROWSER_PROFILE"] = str(sandbox.profile_dir)
        env["AGENT_BROWSER_EXECUTABLE_PATH"] = str(chrome_exe)
        env["AGENT_BROWSER_ARGS"] = "--no-sandbox"
        env["AGENT_BROWSER_DOWNLOAD_PATH"] = str(sandbox.download_dir)
        env["AGENT_BROWSER_SCREENSHOT_DIR"] = str(sandbox.shots_dir)
        # Use official core skill (~20KB / ~5k tok); `--full` dumps 198KB (~50k tok) of auxiliary refs.
        skill_text = _read_cli_skill(str(resolved_path), ["skills", "get", "core"], required=True)
        sys_prompt = f"{skill_text}\n\n{DEFAULT_BENCHMARK_RULES}".strip()
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            pi_env=env,
            system_prompt=sys_prompt,
            skill_sha256=sha256_text(skill_text),
            skill_tokens=(len(skill_text.encode("utf-8")) + 3) // 4,
            app_git_sha=_detect_version_label([str(resolved_path), "--version"]),
            binary_sha256=_file_sha256_prefix(chrome_exe, length=12),
            chromium_version=_detect_version_label([str(chrome_exe), "--version"]),
            tz_applied=bool(env.get("TZ")),
            agent_browser_bin=resolved_path,
        )

    # --- local_ext_2: ardia_repl (transparent SKIPPED if absent) ---
    if contender_id == "ardia_repl":
        ardia_cli, ardia_app = _detect_ardia_binaries(config, root)
        if ardia_cli is None or ardia_app is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing binary: ardia)",
                harness_mode=mode,
            )
        ar_data = sandbox.root_dir / "ardia"
        session_name = make_safe_session_name("ar", sandbox.batch_id, sandbox.run_id, max_len=48)
        env = dict(base_pi_env)
        env["PATH"] = build_minimal_path([ardia_cli.parent, sandbox.bin_dir, node_bin_dir])
        env["ARDIA_BACKGROUND"] = "1"
        env["ARDIA_DATA_DIR"] = str(ar_data)
        env["ARDIA_TEST"] = "cdpTabsVisible"
        env["AGENT_BROWSER_SESSION"] = session_name
        env["ARDIA_SESSION"] = session_name
        if extra_port is not None:
            env["ARDIA_PORT"] = str(extra_port)
            env["ARDIA_REMOTE_DEBUGGING_PORT"] = str(extra_port)
        skill_text = _read_cli_skill(str(ardia_cli), ["--skill"], required=True)
        sys_prompt = f"{skill_text}\n\n{DEFAULT_BENCHMARK_RULES}".strip()
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            pi_env=env,
            system_prompt=sys_prompt,
            skill_sha256=sha256_text(skill_text),
            skill_tokens=(len(skill_text.encode("utf-8")) + 3) // 4,
            app_git_sha=_detect_version_label([str(ardia_cli), "--version"]),
            binary_sha256=_file_sha256_prefix(ardia_app, length=12),
            tz_applied=bool(env.get("TZ")),
            needs_ardia_instance=True,
            ardia_app_executable=ardia_app,
            ardia_cli_bin=ardia_cli,
            ardia_port=extra_port,
            ardia_data_dir=ar_data,
            ardia_session_name=session_name,
        )

    # --- local_ext_2: egolite_repl (isolated headless app + Mach server name, transparent SKIPPED if absent) ---
    if contender_id == "egolite_repl":
        ego_cli, ego_app = _detect_egolite_binaries(config, root)
        if ego_cli is None or ego_app is None:
            return ContenderLaunchPlan(
                spec=spec,
                available=False,
                skip_reason="SKIPPED (missing binary: egolite)",
                harness_mode=mode,
            )
        server_name = make_safe_session_name(
            "cb",
            sandbox.batch_id,
            f"{sandbox.run_id}-{sandbox.root_dir.name}-{os.getpid()}",
            max_len=64,
        )

        # Install a per-run wrapper in sandbox.bin_dir so every `ego-browser` call binds strictly
        # to this run's isolated headless `ego lite` Mach service (zero crosstalk across runs).
        ego_wrapper = sandbox.bin_dir / "ego-browser"
        ego_wrapper.write_text(
            f'#!/bin/sh\nexec "{ego_cli}" --ego-server-name="{server_name}" "$@"\n',
            encoding="utf-8",
        )
        ego_wrapper.chmod(0o755)

        env = dict(base_pi_env)
        env["PATH"] = build_minimal_path([sandbox.bin_dir, node_bin_dir])
        skill_text = _read_cli_skill(str(ego_cli), ["skill"], required=True)
        sys_prompt = f"{skill_text}\n\n{DEFAULT_BENCHMARK_RULES}".strip()
        return ContenderLaunchPlan(
            spec=spec,
            available=True,
            harness_mode=mode,
            pi_env=env,
            system_prompt=sys_prompt,
            skill_sha256=sha256_text(skill_text),
            skill_tokens=(len(skill_text.encode("utf-8")) + 3) // 4,
            app_git_sha=_detect_version_label([str(ego_cli), "--version"]),
            binary_sha256=_file_sha256_prefix(ego_app, length=12),
            tz_applied=bool(env.get("TZ")),
            needs_egolite_instance=True,
            egolite_app_executable=ego_app,
            egolite_cli_bin=ego_cli,
            egolite_server_name=server_name,
        )

    raise KeyError(f"Unsupported contender: {contender_id}")
