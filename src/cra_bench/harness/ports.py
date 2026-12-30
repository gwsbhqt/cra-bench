"""Cross-process file-locked TCP port leasing to eliminate TOCTOU races."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

logger = logging.getLogger(__name__)


def safe_batch_hash(batch_id: str, length: int = 10) -> str:
    """Return a deterministic collision-resistant hex hash suffix for a batch_id."""
    return hashlib.sha256(batch_id.encode("utf-8")).hexdigest()[: max(6, int(length))]


def make_safe_session_name(
    prefix: str,
    batch_id: str,
    run_id: str,
    *,
    max_len: int = 48,
) -> str:
    """Build a collision-free sanitized session/server identifier with a full hash suffix.

    Avoids `batch_id[:6]` prefix collisions (e.g. `release_v1` vs `release_v2`) while
    staying strictly within length limits for CLI session names and Mach service names.
    """
    clean_prefix = "".join(c for c in prefix if c.isalnum() or c in "-_")[:12] or "cb"
    digest = hashlib.sha256(f"{batch_id}\0{run_id}".encode("utf-8")).hexdigest()[:16]
    clean_run = "".join(c for c in run_id if c.isalnum() or c in "-_")
    # Reserve room for prefix + "-" + digest + optional short run hint
    base_len = len(clean_prefix) + 1 + len(digest)
    if base_len >= max_len:
        return f"{clean_prefix}-{digest}"[:max_len]
    avail = max_len - base_len - 1
    if avail >= 4 and clean_run:
        return f"{clean_prefix}-{clean_run[:avail]}-{digest}"[:max_len]
    return f"{clean_prefix}-{digest}"[:max_len]


@dataclass
class PortLease:
    """Represents a leased localhost TCP port."""

    port: int
    pid: int
    batch_id: str
    run_id: str
    purpose: str
    leased_at: float
    manager: "PortLeaseManager"
    _released: bool = False

    def release(self) -> None:
        if not self._released:
            self.manager.release(self.port)
            self._released = True

    def __enter__(self) -> "PortLease":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


def _is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.05)
        if probe.connect_ex((host, port)) == 0:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as binder:
        binder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            binder.bind((host, port))
        except OSError:
            return False
    return True


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


class PortLeaseManager:
    """File-locked port allocator with dead-PID reclamation and TIME_WAIT cooldown."""

    def __init__(
        self,
        sandbox_root: Path | str = "/tmp/cb",
        start_port: int = 42_000,
        end_port: int = 48_999,
        cooldown_s: float = 30.0,
    ) -> None:
        self.sandbox_root = Path(sandbox_root)
        self.sandbox_root.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.sandbox_root / "_ports.lock"
        self.table_path = self.sandbox_root / "_ports.json"
        self.start_port = start_port
        self.end_port = end_port
        self.cooldown_s = cooldown_s

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.table_path.is_file():
            return {"leases": {}, "cooldowns": {}}
        try:
            data = json.loads(self.table_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("leases", {})
                data.setdefault("cooldowns", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"leases": {}, "cooldowns": {}}

    def _save_unlocked(self, data: dict[str, Any]) -> None:
        tmp_path = self.table_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.table_path)

    def _reclaim_unlocked(self, data: dict[str, Any], now: float) -> None:
        leases: dict[str, Any] = data["leases"]
        cooldowns: dict[str, float] = data["cooldowns"]

        dead_ports = [
            port_key
            for port_key, info in leases.items()
            if not _pid_alive(int(info.get("pid", 0)))
        ]
        for port_key in dead_ports:
            leases.pop(port_key, None)
            cooldowns[port_key] = now

        expired_cooldowns = [
            port_key
            for port_key, released_at in cooldowns.items()
            if now - float(released_at) >= self.cooldown_s
        ]
        for port_key in expired_cooldowns:
            cooldowns.pop(port_key, None)

    def acquire(
        self,
        purpose: str,
        batch_id: str,
        run_id: str,
        pid: int | None = None,
    ) -> PortLease:
        owner_pid = os.getpid() if pid is None else pid
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                now = time.time()
                data = self._load_unlocked()
                self._reclaim_unlocked(data, now)
                leases = data["leases"]
                cooldowns = data["cooldowns"]

                for port in range(self.start_port, self.end_port + 1):
                    key = str(port)
                    if key in leases or key in cooldowns:
                        continue
                    if not _is_port_free(port):
                        continue
                    leases[key] = {
                        "port": port,
                        "pid": owner_pid,
                        "batch_id": batch_id,
                        "run_id": run_id,
                        "purpose": purpose,
                        "leased_at": now,
                    }
                    self._save_unlocked(data)
                    return PortLease(
                        port=port,
                        pid=owner_pid,
                        batch_id=batch_id,
                        run_id=run_id,
                        purpose=purpose,
                        leased_at=now,
                        manager=self,
                    )
                raise RuntimeError(
                    f"No free TCP ports available in [{self.start_port}, {self.end_port}]"
                )
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def release(self, port: int) -> None:
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                now = time.time()
                data = self._load_unlocked()
                key = str(port)
                if key in data["leases"]:
                    data["leases"].pop(key, None)
                    data["cooldowns"][key] = now
                    self._save_unlocked(data)
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def active_leases(self) -> list[dict[str, Any]]:
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                now = time.time()
                data = self._load_unlocked()
                self._reclaim_unlocked(data, now)
                self._save_unlocked(data)
                return list(data["leases"].values())
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def verify_port_owner(port: int, expected_pid: int) -> bool:
        """Verify that a listening TCP port belongs to expected_pid (or one of its children).

        Inspects per-process sockets (`proc.net_connections`) rather than global
        `psutil.net_connections()`, avoiding macOS non-root `AccessDenied` false failures
        while still refusing to attribute unrelated host ports.
        """
        if expected_pid <= 0 or port <= 0:
            return False
        try:
            root = psutil.Process(expected_pid)
            if not root.is_running() or root.status() == psutil.STATUS_ZOMBIE:
                return False
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return False
        except psutil.AccessDenied:
            return False

        candidates: list[psutil.Process] = [root]
        try:
            candidates.extend(root.children(recursive=True))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            pass

        access_denied_pids: list[int] = []
        for proc in candidates:
            try:
                conn_fn = getattr(proc, "net_connections", None) or proc.connections
                for conn in conn_fn(kind="tcp"):
                    if (
                        conn.laddr
                        and conn.laddr.port == port
                        and conn.status == psutil.CONN_LISTEN
                    ):
                        return True
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except psutil.AccessDenied:
                access_denied_pids.append(proc.pid)

        # Fallback for macOS processes where psutil raises AccessDenied on socket inspection:
        # query `lsof` strictly scoped to the candidate PIDs (never matching unrelated host procs).
        if access_denied_pids and shutil.which("lsof"):
            pid_csv = ",".join(str(p) for p in sorted(set(access_denied_pids)))
            try:
                res = subprocess.run(
                    [
                        "lsof",
                        "-nP",
                        "-a",
                        "-p",
                        pid_csv,
                        f"-iTCP:{port}",
                        "-sTCP:LISTEN",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                if res.returncode == 0 and f":{port}" in res.stdout:
                    return True
            except Exception as exc:
                logger.debug("lsof fallback failed for port %s pids %s: %s", port, pid_csv, exc)

        return False
