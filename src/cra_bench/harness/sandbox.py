"""macOS Seatbelt isolation, short-path run sandboxes, and dual-factor PGID cleanup."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import secrets
import shutil
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import psutil

from cra_bench.models import Wave, repo_root_from_file

logger = logging.getLogger(__name__)

MAX_UNIX_SOCKET_BYTES = 104
SAFE_UNIX_SOCKET_BYTES = 90

_TRUTHY_ENV = frozenset({"1", "true", "yes", "on"})


class UnsandboxedExecutionError(RuntimeError):
    """Raised when Seatbelt sandboxing is unavailable and unsandboxed mode was not opted into."""


def batch_dir_slug(batch_id: str) -> str:
    """Return a deterministic collision-resistant 10-char hex directory slug for a batch_id.

    Replaces prefix truncation (`batch_id[:6]`) so sibling batches with shared prefixes
    (e.g. `release_v1` vs `release_v2`) never collide under `/tmp/cb/<slug>/` while staying
    well within macOS's 104-byte AF_UNIX socket path limit.
    """
    return hashlib.sha256(batch_id.encode("utf-8")).hexdigest()[:10]


def _sbpl_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _unique_paths(paths: list[Path]) -> list[str]:
    """Include both logical and realpath variants (critical for macOS /tmp -> /private/tmp)."""
    seen: list[str] = []
    for p in paths:
        for candidate in (str(p), os.path.realpath(str(p))):
            if candidate and candidate not in seen:
                seen.append(candidate)
    return seen


def build_seatbelt_profile(
    *,
    sandbox_root: Path,
    run_root: Path,
    repo_root: Path,
    results_dir: Path,
    user_home: Path | None = None,
    blocked_tcp_ports: list[int] | None = None,
    allow_repo_runtime_read: bool = True,
) -> str:
    """Generate macOS Seatbelt (SBPL) policy WITHOUT POSIX-ERE-unsupported `(?!...)`.

    Uses Seatbelt's last-matching-rule-wins semantics:
    1. `(allow default)`
    2. `(deny file-read* file-write* (subpath "/tmp/cb"))` (+ `/private/tmp/cb`)
    3. `(allow file-read* file-write* (subpath "<run_root>"))`
    4. Explicitly deny repository source/suites/targets, results dir, and sensitive user dirs.
    5. Optionally allow read-only access ONLY to `<repo_root>/node_modules` and
       `<repo_root>/extensions/pi-mcp-single.ts` so local `pi` can run cleanly.
    """
    home = (user_home or Path.home()).resolve()
    lines: list[str] = [
        "(version 1)",
        "(allow default)",
        "",
        "; Global write deny (whitelist ONLY this run's workspace and minimal /dev nodes)",
        "(deny file-write*)",
        '(allow file-write* (literal "/dev/null"))',
        '(allow file-write* (literal "/dev/zero"))',
        '(allow file-write* (literal "/dev/tty"))',
        '(allow file-write* (literal "/dev/ptmx"))',
        '(allow file-write* (literal "/dev/dtracehelper"))',
        '(allow file-write* (regex #"^/dev/ttys[0-9]+$"))',
        '(allow file-write* (regex #"^/dev/fd/[0-9]+$"))',
        "; Allow Chromium/Playwright ephemeral singleton sockets under Darwin temp dir only",
        '(allow file-write* (regex #"^/(private/)?var/folders/.*/T/(\\.?org\\.chromium\\.|com\\.google\\.Chrome|playwright-)"))',
        "",
        "; Isolate sibling worker directories under sandbox_root (no PCRE lookahead)",
    ]

    for sp in _unique_paths([sandbox_root]):
        lines.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(sp)}))")

    lines.append("")
    lines.append("; Allow stat/lstat metadata traversal on sandbox_root and batch dir (required by realpath/Node/Chromium)")
    for sp in _unique_paths([sandbox_root, run_root.parent]):
        lines.append(f"(allow file-read-metadata (literal {_sbpl_quote(sp)}))")

    lines.append("")
    lines.append("; Allow only this run's isolated workspace for reads and writes")
    for sp in _unique_paths([run_root]):
        lines.append(f"(allow file-read* file-write* (subpath {_sbpl_quote(sp)}))")

    lines.append("")
    lines.append("; Deny sibling repositories, benchmark repository, results, and sensitive host directories/files")
    repo_resolved = repo_root.resolve()
    repo_parent = repo_resolved.parent
    unsafe_parents = {
        Path("/"),
        Path("/tmp"),
        Path("/private/tmp"),
        Path("/var"),
        Path("/private/var"),
        Path("/Users"),
        Path("/home"),
        home,
    }
    deny_repo_parent = (
        repo_parent != repo_resolved
        and repo_parent not in unsafe_parents
        and not home.is_relative_to(repo_parent)
    )
    deny_targets: list[Path] = []
    if deny_repo_parent:
        deny_targets.append(repo_parent)
    deny_targets.extend(
        [
            repo_root,
            results_dir,
            home / "Documents",
            home / "Desktop",
            home / "Downloads",
            home / ".ssh",
            home / ".aws",
            home / ".gnupg",
            home / ".kube",
            home / ".config",
            home / ".docker",
            home / ".env",
            home / ".env.local",
            home / ".zsh_history",
            home / ".bash_history",
            home / ".sh_history",
            home / ".local" / "share" / "fish" / "fish_history",
            home / ".gemini",
            home / ".prime",
            home / ".agents",
            home / ".pi",
            home / ".claude",
            home / ".cursor",
            home / ".netrc",
            home / ".npmrc",
            home / ".pypirc",
            home / ".git-credentials",
            home / "Library" / "Keychains",
            home / "Library" / "Application Support",
            home / "Library" / "Cookies",
            home / "Library" / "Safari",
            home / "Library" / "Mail",
            home / "Library" / "Messages",
            home / "Library" / "Calendars",
            home / "Library" / "Contacts",
            home / "Library" / "Mobile Documents",
            home / "Library" / "Group Containers",
        ]
    )
    for sp in _unique_paths(deny_targets):
        lines.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(sp)}))")

    # Re-affirm run_root after host denies so isolated sandboxes stay usable even under custom roots
    lines.append("")
    lines.append("; Re-affirm read/write access strictly for this run's isolated workspace")
    for sp in _unique_paths([run_root]):
        lines.append(f"(allow file-read* file-write* (subpath {_sbpl_quote(sp)}))")

    if allow_repo_runtime_read:
        lines.append("")
        lines.append("; Permit read-only loading of pinned local runtimes and single-MCP extension")
        meta_paths = [repo_root]
        if deny_repo_parent:
            meta_paths.insert(0, repo_parent)
        for sp in _unique_paths(meta_paths):
            lines.append(f"(allow file-read-metadata (literal {_sbpl_quote(sp)}))")
        runtime_read_paths = [
            repo_root / "node_modules",
            repo_root / ".tools",
            repo_root / ".venv",
            repo_root / "extensions" / "pi-mcp-single.ts",
            repo_root / "package.json",
        ]
        for sp in _unique_paths(runtime_read_paths):
            lines.append(f"(allow file-read* (subpath {_sbpl_quote(sp)}))")

    lines.append("")
    lines.append("; Block local personal Chrome DevTools (9222) and target control ports")
    ports = sorted({9222, *(blocked_tcp_ports or [])})
    for port in ports:
        # macOS SBPL matches IPv4/IPv6 loopback via "localhost:<port>" (numeric IP literals are rejected)
        lines.append(f'(deny network-outbound (remote tcp "localhost:{port}"))')

    return "\n".join(lines) + "\n"


def resolve_sandbox_mode(
    *,
    enabled: bool = True,
    allow_unsandboxed: bool = False,
    platform: str | None = None,
    sandbox_exec_path: str | None = None,
    env: dict[str, str] | None = None,
) -> Literal["seatbelt", "unsandboxed"]:
    """Determine effective sandbox mode and enforce explicit opt-in when Seatbelt is unavailable."""
    if not enabled:
        return "unsandboxed"

    plat = platform if platform is not None else sys.platform
    eff_env = os.environ if env is None else env
    env_opt_in = eff_env.get("CRA_BENCH_ALLOW_UNSANDBOXED", "").strip().lower() in _TRUTHY_ENV
    opt_in = bool(allow_unsandboxed or env_opt_in)

    if plat == "darwin":
        sb_bin = sandbox_exec_path if sandbox_exec_path is not None else (
            shutil.which("sandbox-exec") or "/usr/bin/sandbox-exec"
        )
        if sb_bin and Path(sb_bin).is_file():
            return "seatbelt"
        if opt_in:
            logger.warning(
                "macOS sandbox-exec binary not found; running in unsandboxed mode due to explicit opt-in."
            )
            return "unsandboxed"
        raise UnsandboxedExecutionError(
            "macOS Seatbelt `sandbox-exec` was not found. Pass allow_unsandboxed=True or set "
            "CRA_BENCH_ALLOW_UNSANDBOXED=1 to opt in explicitly to unsandboxed execution."
        )

    if opt_in:
        logger.warning(
            "Seatbelt sandboxing is unavailable on platform '%s'; running with sandbox_mode='unsandboxed' "
            "due to explicit opt-in.",
            plat,
        )
        return "unsandboxed"
    raise UnsandboxedExecutionError(
        f"macOS Seatbelt sandboxing is unavailable on platform '{plat}'. "
        "Pass allow_unsandboxed=True or set CRA_BENCH_ALLOW_UNSANDBOXED=1 to opt in explicitly "
        "to unsandboxed execution."
    )


def wrap_with_seatbelt(
    cmd: list[str],
    profile_path: Path,
    enabled: bool = True,
    *,
    allow_unsandboxed: bool = False,
    platform: str | None = None,
    env: dict[str, str] | None = None,
) -> list[str]:
    """Wrap command in macOS `sandbox-exec -f <profile>` or require explicit unsandboxed opt-in."""
    mode = resolve_sandbox_mode(
        enabled=enabled,
        allow_unsandboxed=allow_unsandboxed,
        platform=platform,
        env=env,
    )
    if mode != "seatbelt":
        return list(cmd)
    sandbox_exec = shutil.which("sandbox-exec") or "/usr/bin/sandbox-exec"
    return [sandbox_exec, "-f", str(profile_path), *cmd]


@dataclass
class RunSandbox:
    """Per-run isolated filesystem layout under short prefix `/tmp/cb/<b6>/<r8>`."""

    batch_id: str
    run_id: str
    wave: Wave
    sandbox_root: Path
    root_dir: Path
    workdir: Path
    download_dir: Path
    shots_dir: Path
    tmp_dir: Path
    pi_agent_dir: Path
    home_dir: Path
    sock_dir: Path
    profile_dir: Path
    bin_dir: Path
    seatbelt_profile: Path
    sandbox_mode: Literal["seatbelt", "unsandboxed"] = "seatbelt"
    created_at: float = field(default_factory=time.time)
    leased_ports: list[int] = field(default_factory=list)
    proc_entries: list[tuple[int, int, float]] = field(default_factory=list)
    mcp_sock: Path | None = None

    @classmethod
    def create(
        cls,
        *,
        batch_id: str,
        run_id: str,
        wave: Wave = "wave_a",
        sandbox_root: Path | str = "/tmp/cb",
        repo_root: Path | None = None,
        results_dir: Path | None = None,
        blocked_tcp_ports: list[int] | None = None,
        user_home: Path | None = None,
        use_seatbelt: bool = True,
        allow_unsandboxed: bool = False,
        platform: str | None = None,
        env: dict[str, str] | None = None,
    ) -> "RunSandbox":
        effective_mode = resolve_sandbox_mode(
            enabled=use_seatbelt,
            allow_unsandboxed=allow_unsandboxed,
            platform=platform,
            env=env,
        )
        s_root = Path(sandbox_root)
        b_slug = batch_dir_slug(batch_id)
        r8 = secrets.token_hex(4)
        root_dir = s_root / b_slug / r8
        while root_dir.exists():
            r8 = secrets.token_hex(4)
            root_dir = s_root / b_slug / r8

        workdir = root_dir / "work"
        home_dir = root_dir / "home"
        download_dir = home_dir / "Downloads"
        shots_dir = root_dir / "shots"
        tmp_dir = root_dir / "tmp"
        pi_agent_dir = root_dir / "pi_cfg"
        sock_dir = root_dir / "sock"
        profile_dir = root_dir / "profile"
        bin_dir = root_dir / "bin"

        for d in (
            root_dir,
            workdir,
            home_dir,
            download_dir,
            shots_dir,
            tmp_dir,
            pi_agent_dir,
            sock_dir,
            profile_dir,
            bin_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        dl_alias = root_dir / "dl"
        if not dl_alias.exists():
            try:
                dl_alias.symlink_to(download_dir)
            except OSError:
                pass

        resolved_repo = (repo_root or repo_root_from_file()).resolve()
        resolved_results = (results_dir or (resolved_repo / "runs")).resolve()
        seatbelt_path = root_dir / "seatbelt.sb"
        seatbelt_text = build_seatbelt_profile(
            sandbox_root=s_root,
            run_root=root_dir,
            repo_root=resolved_repo,
            results_dir=resolved_results,
            user_home=user_home,
            blocked_tcp_ports=blocked_tcp_ports,
        )
        seatbelt_path.write_text(seatbelt_text, encoding="utf-8")

        sock_candidate = sock_dir / "mcp.sock"
        sock_bytes = len(str(sock_candidate).encode("utf-8"))
        if sock_bytes > SAFE_UNIX_SOCKET_BYTES:
            raise ValueError(
                f"Unix socket path too long ({sock_bytes}B > {SAFE_UNIX_SOCKET_BYTES}B): {sock_candidate}"
            )

        return cls(
            batch_id=batch_id,
            run_id=run_id,
            wave=wave,
            sandbox_root=s_root,
            root_dir=root_dir,
            workdir=workdir,
            download_dir=download_dir,
            shots_dir=shots_dir,
            tmp_dir=tmp_dir,
            pi_agent_dir=pi_agent_dir,
            home_dir=home_dir,
            sock_dir=sock_dir,
            profile_dir=profile_dir,
            bin_dir=bin_dir,
            seatbelt_profile=seatbelt_path,
            sandbox_mode=effective_mode,
        )

    def assert_short_socket(self, sock_path: Path) -> None:
        nbytes = len(str(sock_path).encode("utf-8"))
        if nbytes >= MAX_UNIX_SOCKET_BYTES:
            raise ValueError(f"AF_UNIX path exceeds macOS 104B limit ({nbytes}B): {sock_path}")

    def cleanup(self) -> None:
        shutil.rmtree(self.root_dir, ignore_errors=True)


class ProcessRegistry:
    """Persisted dual-factor `(pid, start_time)` PGID registry for safe orphan reaping."""

    def __init__(self, sandbox_root: Path | str, batch_id: str) -> None:
        self.sandbox_root = Path(sandbox_root)
        b_slug = batch_dir_slug(batch_id)
        self.batch_dir = self.sandbox_root / b_slug
        self.batch_dir.mkdir(parents=True, exist_ok=True)
        self.batch_id = batch_id
        self.registry_path = self.batch_dir / "active_procs.json"
        self.lock_path = self.batch_dir / "active_procs.lock"

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.registry_path.is_file():
            return {"coordinator_pid": os.getpid(), "batch_id": self.batch_id, "entries": []}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("entries", [])
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"coordinator_pid": os.getpid(), "batch_id": self.batch_id, "entries": []}

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        tmp = self.registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.registry_path)

    def register(self, pid: int, kind: str, run_id: str) -> tuple[int, float]:
        """Record a spawned child process group with its verified start_time."""
        try:
            proc = psutil.Process(pid)
            start_time = float(proc.create_time())
            pgid = os.getpgid(pid)
        except (psutil.NoSuchProcess, ProcessLookupError, PermissionError):
            start_time = time.time()
            pgid = pid

        with self.lock_path.open("a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                data = self._load_unlocked()
                data["coordinator_pid"] = os.getpid()
                data["entries"] = [e for e in data["entries"] if e.get("pid") != pid]
                data["entries"].append(
                    {
                        "pid": pid,
                        "pgid": pgid,
                        "start_time": start_time,
                        "kind": kind,
                        "run_id": run_id,
                    }
                )
                self._save_unlocked(data)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        return pgid, start_time

    def unregister(self, pid: int) -> None:
        with self.lock_path.open("a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                data = self._load_unlocked()
                data["entries"] = [e for e in data["entries"] if e.get("pid") != pid]
                self._save_unlocked(data)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _matches_identity(pid: int, expected_start_time: float, tolerance_s: float = 2.0) -> bool:
        if pid <= 1 or pid == os.getpid():
            return False
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return False
            if hasattr(proc, "uids") and hasattr(os, "getuid"):
                try:
                    if proc.uids().real != os.getuid():
                        return False
                except (psutil.AccessDenied, psutil.NoSuchProcess):
                    return False
            return abs(float(proc.create_time()) - expected_start_time) <= tolerance_s
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return False

    @classmethod
    def terminate_verified_pid(
        cls,
        pid: int,
        *,
        expected_start_time: float | None = None,
        min_create_time: float | None = None,
        term_grace_s: float = 2.0,
    ) -> bool:
        """Safely terminate a PID discovered from a PID/state file only after owner & start-time checks.

        Prevents killing unrelated host processes if the OS reused a PID after a child exited.
        """
        if pid <= 1 or pid == os.getpid():
            return False
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                return True
            if hasattr(proc, "uids") and hasattr(os, "getuid"):
                if proc.uids().real != os.getuid():
                    return False
            ctime = float(proc.create_time())
            if expected_start_time is not None and abs(ctime - expected_start_time) > 2.0:
                return False
            if min_create_time is not None and ctime < (min_create_time - 2.0):
                return False
            try:
                pgid = os.getpgid(pid)
            except OSError:
                pgid = pid
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return True
        except psutil.AccessDenied:
            return False

        # Use PGID termination only when the target is in its own process group (not ours)
        if pgid > 1 and pgid != os.getpgrp():
            return cls.terminate_group(pid, pgid, ctime, term_grace_s=term_grace_s)

        if not cls._matches_identity(pid, ctime):
            return True
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return True
        deadline = time.monotonic() + term_grace_s
        while time.monotonic() < deadline:
            if not cls._matches_identity(pid, ctime):
                return True
            time.sleep(0.05)
        if cls._matches_identity(pid, ctime):
            try:
                proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            time.sleep(0.05)
        return not cls._matches_identity(pid, ctime)

    @classmethod
    def terminate_group(
        cls,
        pid: int,
        pgid: int,
        expected_start_time: float,
        *,
        send_sigusr2: bool = False,
        sigusr2_grace_s: float = 0.0,
        term_grace_s: float = 5.0,
    ) -> bool:
        """Dual-factor verified 3-stage process-group termination."""
        if not cls._matches_identity(pid, expected_start_time):
            return True

        own_pgid = os.getpgrp()

        def _signal_pg(sig: int) -> None:
            if not cls._matches_identity(pid, expected_start_time):
                return
            if pgid > 1 and pgid != own_pgid:
                try:
                    os.killpg(pgid, sig)
                    return
                except ProcessLookupError:
                    return
                except PermissionError:
                    pass
            try:
                proc = psutil.Process(pid)
                if sig == signal.SIGKILL:
                    proc.kill()
                elif sig == signal.SIGTERM:
                    proc.terminate()
                else:
                    proc.send_signal(sig)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass

        if send_sigusr2 and sigusr2_grace_s > 0:
            _signal_pg(signal.SIGUSR2)
            deadline = time.monotonic() + sigusr2_grace_s
            while time.monotonic() < deadline:
                if not cls._matches_identity(pid, expected_start_time):
                    return True
                time.sleep(0.1)

        _signal_pg(signal.SIGTERM)
        deadline = time.monotonic() + term_grace_s
        while time.monotonic() < deadline:
            if not cls._matches_identity(pid, expected_start_time):
                return True
            time.sleep(0.1)

        if cls._matches_identity(pid, expected_start_time):
            _signal_pg(signal.SIGKILL)
            time.sleep(0.1)

        return not cls._matches_identity(pid, expected_start_time)

    def terminate_all(self, term_grace_s: float = 3.0) -> int:
        reaped = 0
        with self.lock_path.open("a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                data = self._load_unlocked()
                entries = list(data.get("entries", []))
                remaining: list[dict[str, Any]] = []
                for entry in entries:
                    ok = self.terminate_group(
                        int(entry["pid"]),
                        int(entry["pgid"]),
                        float(entry["start_time"]),
                        term_grace_s=term_grace_s,
                    )
                    if ok:
                        reaped += 1
                    else:
                        remaining.append(entry)
                data["entries"] = remaining
                self._save_unlocked(data)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
        return reaped

    @classmethod
    def gc_orphans(cls, sandbox_root: Path | str = "/tmp/cb") -> dict[str, int]:
        """Sweep stale active_procs.json files from dead coordinator batches."""
        root = Path(sandbox_root)
        if not root.is_dir():
            return {"batches_scanned": 0, "reaped": 0, "remaining_orphans": 0}

        batches_scanned = 0
        reaped = 0
        remaining_orphans = 0

        for reg_path in root.glob("*/active_procs.json"):
            batches_scanned += 1
            try:
                data = json.loads(reg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue

            coord_pid = int(data.get("coordinator_pid", 0))
            if coord_pid > 0 and coord_pid != os.getpid() and psutil.pid_exists(coord_pid):
                continue

            still_alive: list[dict[str, Any]] = []
            for entry in data.get("entries", []):
                pid = int(entry.get("pid", 0))
                pgid = int(entry.get("pgid", pid))
                start_time = float(entry.get("start_time", 0.0))
                if cls._matches_identity(pid, start_time):
                    ok = cls.terminate_group(pid, pgid, start_time, term_grace_s=2.0)
                    if ok:
                        reaped += 1
                    else:
                        remaining_orphans += 1
                        still_alive.append(entry)

            data["entries"] = still_alive
            try:
                reg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            except OSError:
                pass

        return {
            "batches_scanned": batches_scanned,
            "reaped": reaped,
            "remaining_orphans": remaining_orphans,
        }
