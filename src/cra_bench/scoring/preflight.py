"""Per-task volatility preflight runner with source-hash-invalidated caching.

Static documentation / reference pages default to a 6-hour TTL (`21600` s).
Dynamic live rankings / releases / feeds default to a 20-minute TTL (`1200` s).

The cache header binds:
- `suite_id`
- `source_sha256` (SHA-256 of task definitions + relevant verifier/extractor source files)
- `host_hash` (first 12 hex chars of SHA-256 of hostname; plaintext hostname is NEVER stored)

Any modification to task definitions or verifier/extractor source code automatically
invalidates the cache so stale snapshots cannot silently survive code changes.
"""

from __future__ import annotations

import hashlib
import json
import socket
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from suites.l2_live.gt_snapshot import LiveGroundTruthSnapshotter, TruthExtractionError

STATIC_TTL_S = 21600  # 6 hours
DYNAMIC_TTL_S = 1200  # 20 minutes
PREFLIGHT_CACHE_SCHEMA = "cra-bench-preflight-cache-v1"

_DYNAMIC_EXTRACTORS = frozenset(
    {
        "pypi_json",
        "github_latest_release",
        "arxiv_recent_top",
        "hackernews_top",
        "nodejs_lts",
        "rust_latest_release",
        "python_downloads_latest",
        "go_latest_release",
        "python_docs_version",
    }
)

_DEFAULT_SOURCE_RELPATHS: tuple[str, ...] = (
    "src/cra_bench/scoring/verifier.py",
    "src/cra_bench/scoring/normalize.py",
    "src/cra_bench/scoring/preflight.py",
    "suites/l2_live/gt_snapshot.py",
)


def _task_to_dict(task: Any) -> dict[str, Any]:
    if isinstance(task, dict):
        return task
    if hasattr(task, "model_dump"):
        return task.model_dump(mode="json")
    raise TypeError(f"Unsupported task object: {type(task)!r}")


def compute_host_hash(hostname: str | None = None) -> str:
    """Return the first 12 hex characters of SHA-256(hostname); never store plaintext."""
    raw = (hostname if hostname is not None else socket.gethostname()).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def compute_source_sha256(
    tasks: list[dict[str, Any]],
    *,
    repo_root: Path | None = None,
    source_files: list[Path] | None = None,
) -> str:
    """Compute a combined SHA-256 covering task definitions and verifier/extractor source files."""
    hasher = hashlib.sha256()
    canonical_tasks = json.dumps(tasks, sort_keys=True, ensure_ascii=False, default=str)
    hasher.update(b"tasks:")
    hasher.update(canonical_tasks.encode("utf-8"))
    hasher.update(b"\n")

    root = (repo_root or _default_repo_root()).resolve()
    files: list[Path]
    if source_files is not None:
        files = [Path(p) for p in source_files]
    else:
        files = [root / rel for rel in _DEFAULT_SOURCE_RELPATHS]

    for path in sorted(files, key=lambda p: str(p)):
        try:
            rel_label = str(path.resolve().relative_to(root))
        except ValueError:
            rel_label = path.name
        hasher.update(f"file:{rel_label}:".encode("utf-8"))
        if path.is_file():
            hasher.update(hashlib.sha256(path.read_bytes()).hexdigest().encode("ascii"))
        else:
            hasher.update(b"MISSING")
        hasher.update(b"\n")

    return hasher.hexdigest()


def resolve_volatility(task: dict[str, Any]) -> str:
    """Classify a task as ``'static'`` or ``'dynamic'`` from explicit metadata or extractor."""
    explicit = str(task.get("volatility") or "").strip().lower()
    if explicit in ("static", "dynamic"):
        return explicit
    spec = task.get("check_spec") or {}
    extractor_id = str(spec.get("extractor_id") or "").strip().lower()
    if extractor_id in _DYNAMIC_EXTRACTORS:
        return "dynamic"
    return "static"


@dataclass
class PreflightTaskResult:
    task_id: str
    volatility: str  # "static" | "dynamic"
    checked_at: float
    ttl_s: int
    status: str  # "ok" | "task_broken" | "skipped"
    error: str | None = None
    snapshot: dict[str, Any] | None = None
    cache_hit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PreflightReport:
    suite_id: str
    source_sha256: str
    host_hash: str
    total: int
    ok_count: int
    broken_task_ids: list[str] = field(default_factory=list)
    skipped_task_ids: list[str] = field(default_factory=list)
    cache_hits: int = 0
    results: list[PreflightTaskResult] = field(default_factory=list)
    cache_invalidated: bool = False
    invalidation_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_id": self.suite_id,
            "source_sha256": self.source_sha256,
            "host_hash": self.host_hash,
            "total": self.total,
            "ok_count": self.ok_count,
            "broken_task_ids": list(self.broken_task_ids),
            "skipped_task_ids": list(self.skipped_task_ids),
            "cache_hits": self.cache_hits,
            "cache_invalidated": self.cache_invalidated,
            "invalidation_reason": self.invalidation_reason,
            "results": [r.to_dict() for r in self.results],
        }


class PreflightRunner:
    """Runs per-task preflight probes with volatility-tiered TTL caching."""

    def __init__(
        self,
        *,
        cache_path: Path | str,
        static_ttl_s: int = STATIC_TTL_S,
        dynamic_ttl_s: int = DYNAMIC_TTL_S,
        repo_root: Path | None = None,
        source_files: list[Path] | None = None,
        http_fetcher: Callable[[str], tuple[int, str]] | None = None,
        snapshot_dir: Path | str | None = None,
        probe_fn: Callable[[dict[str, Any]], PreflightTaskResult] | None = None,
        time_fn: Callable[[], float] | None = None,
        hostname: str | None = None,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.static_ttl_s = int(static_ttl_s)
        self.dynamic_ttl_s = int(dynamic_ttl_s)
        self.repo_root = repo_root
        self.source_files = source_files
        self.http_fetcher = http_fetcher
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir is not None else self.cache_path.parent / "snapshots"
        self.probe_fn = probe_fn
        self._time_fn = time_fn or time.time
        self._hostname = hostname

    def _ttl_for(self, volatility: str) -> int:
        return self.dynamic_ttl_s if volatility == "dynamic" else self.static_ttl_s

    def _load_cache(self) -> dict[str, Any] | None:
        if not self.cache_path.is_file():
            return None
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("schema_version") != PREFLIGHT_CACHE_SCHEMA:
            return None
        return data

    def _save_cache(self, payload: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.cache_path)

    def _default_probe(
        self,
        task: dict[str, Any],
        volatility: str,
        ttl_s: int,
        now: float,
    ) -> PreflightTaskResult:
        task_id = str(task.get("task_id") or "")
        if not task_id:
            return PreflightTaskResult(
                task_id="",
                volatility=volatility,
                checked_at=now,
                ttl_s=ttl_s,
                status="task_broken",
                error="Missing required field 'task_id'",
            )

        spec = task.get("check_spec") or {}
        suite = str(task.get("suite") or "")
        is_live = spec.get("type") == "l2_gt_snapshot" or suite in ("l2a_live_web", "l2b_live_cn")
        if is_live:
            snapshotter = LiveGroundTruthSnapshotter(
                self.snapshot_dir,
                cluster_window_s=ttl_s,
                http_fetcher=self.http_fetcher,
            )
            try:
                snap = snapshotter.capture_task_snapshot(
                    {**task, "gt_cache_ttl_s": ttl_s}
                )
            except TruthExtractionError as exc:
                return PreflightTaskResult(
                    task_id=task_id,
                    volatility=volatility,
                    checked_at=now,
                    ttl_s=ttl_s,
                    status="task_broken",
                    error=f"TruthExtractionError: {exc}",
                    snapshot=None,
                )
            except Exception as exc:
                return PreflightTaskResult(
                    task_id=task_id,
                    volatility=volatility,
                    checked_at=now,
                    ttl_s=ttl_s,
                    status="task_broken",
                    error=f"Preflight probe error: {exc}",
                    snapshot=None,
                )

            if snap.get("status") == "OK":
                return PreflightTaskResult(
                    task_id=task_id,
                    volatility=volatility,
                    checked_at=now,
                    ttl_s=ttl_s,
                    status="ok",
                    error=None,
                    snapshot=snap,
                )
            err = (
                snap.get("error")
                or (snap.get("liveness") or {}).get("reason")
                or f"Live preflight failed ({snap.get('status')})"
            )
            return PreflightTaskResult(
                task_id=task_id,
                volatility=volatility,
                checked_at=now,
                ttl_s=ttl_s,
                status="task_broken",
                error=str(err),
                snapshot=snap,
            )

        if not spec:
            return PreflightTaskResult(
                task_id=task_id,
                volatility=volatility,
                checked_at=now,
                ttl_s=ttl_s,
                status="task_broken",
                error="Missing required 'check_spec'",
            )

        return PreflightTaskResult(
            task_id=task_id,
            volatility=volatility,
            checked_at=now,
            ttl_s=ttl_s,
            status="ok",
            error=None,
            snapshot=None,
        )

    def run(
        self,
        tasks: list[Any],
        *,
        force: bool = False,
        suite_id: str | None = None,
    ) -> PreflightReport:
        task_dicts = [_task_to_dict(t) for t in tasks]
        if suite_id is None:
            suites = sorted({str(t.get("suite") or "default") for t in task_dicts})
            resolved_suite = suites[0] if len(suites) == 1 else "mixed:" + ",".join(suites)
        else:
            resolved_suite = suite_id

        source_sha256 = compute_source_sha256(
            task_dicts,
            repo_root=self.repo_root,
            source_files=self.source_files,
        )
        host_hash = compute_host_hash(self._hostname)
        now = float(self._time_fn())

        cached_data = None if force else self._load_cache()
        cache_invalidated = False
        invalidation_reason: str | None = None
        cached_entries: dict[str, dict[str, Any]] = {}

        if force:
            cache_invalidated = True
            invalidation_reason = "forced"
        elif cached_data is not None:
            if cached_data.get("suite_id") != resolved_suite:
                cache_invalidated = True
                invalidation_reason = "suite_id_changed"
            elif cached_data.get("source_sha256") != source_sha256:
                cache_invalidated = True
                invalidation_reason = "source_sha256_changed"
            elif cached_data.get("host_hash") != host_hash:
                cache_invalidated = True
                invalidation_reason = "host_hash_changed"
            else:
                raw_entries = cached_data.get("entries")
                if isinstance(raw_entries, dict):
                    cached_entries = raw_entries

        results: list[PreflightTaskResult] = []
        new_entries: dict[str, dict[str, Any]] = {}
        ok_count = 0
        broken_ids: list[str] = []
        skipped_ids: list[str] = []
        cache_hits = 0

        for task in task_dicts:
            task_id = str(task.get("task_id") or "")
            volatility = resolve_volatility(task)
            ttl_s = self._ttl_for(volatility)

            entry = cached_entries.get(task_id) if not cache_invalidated else None
            entry_status = str((entry or {}).get("status") or "")
            is_fresh = (
                isinstance(entry, dict)
                and entry_status in ("ok", "task_broken")
                and entry.get("volatility") == volatility
                and int(entry.get("ttl_s", -1)) == ttl_s
                and 0.0 <= (now - float(entry.get("checked_at", -1.0))) < float(ttl_s)
            )
            if is_fresh and entry is not None:
                res = PreflightTaskResult(
                    task_id=task_id,
                    volatility=volatility,
                    checked_at=float(entry["checked_at"]),
                    ttl_s=ttl_s,
                    status=entry_status,
                    error=entry.get("error"),
                    snapshot=entry.get("snapshot"),
                    cache_hit=True,
                )
                cache_hits += 1
            else:
                if self.probe_fn is not None:
                    try:
                        res = self.probe_fn(task)
                    except TruthExtractionError as exc:
                        res = PreflightTaskResult(
                            task_id=task_id,
                            volatility=volatility,
                            checked_at=now,
                            ttl_s=ttl_s,
                            status="task_broken",
                            error=f"TruthExtractionError: {exc}",
                            snapshot=None,
                        )
                    except Exception as exc:
                        res = PreflightTaskResult(
                            task_id=task_id,
                            volatility=volatility,
                            checked_at=now,
                            ttl_s=ttl_s,
                            status="task_broken",
                            error=f"Preflight probe error: {exc}",
                            snapshot=None,
                        )
                else:
                    res = self._default_probe(task, volatility, ttl_s, now)
                res.cache_hit = False

            results.append(res)
            if res.status == "ok":
                ok_count += 1
            elif res.status == "task_broken":
                broken_ids.append(task_id)
            else:
                skipped_ids.append(task_id)

            new_entries[task_id] = {
                "task_id": res.task_id,
                "volatility": res.volatility,
                "checked_at": res.checked_at,
                "ttl_s": res.ttl_s,
                "status": res.status,
                "error": res.error,
                "snapshot": res.snapshot,
            }

        self._save_cache(
            {
                "schema_version": PREFLIGHT_CACHE_SCHEMA,
                "suite_id": resolved_suite,
                "source_sha256": source_sha256,
                "host_hash": host_hash,
                "updated_at": now,
                "entries": new_entries,
            }
        )

        return PreflightReport(
            suite_id=resolved_suite,
            source_sha256=source_sha256,
            host_hash=host_hash,
            total=len(task_dicts),
            ok_count=ok_count,
            broken_task_ids=broken_ids,
            skipped_task_ids=skipped_ids,
            cache_hits=cache_hits,
            results=results,
            cache_invalidated=cache_invalidated,
            invalidation_reason=invalidation_reason,
        )


def run_preflight(
    tasks: list[Any],
    *,
    cache_path: Path | str,
    force: bool = False,
    static_ttl_s: int = STATIC_TTL_S,
    dynamic_ttl_s: int = DYNAMIC_TTL_S,
    repo_root: Path | None = None,
    source_files: list[Path] | None = None,
    http_fetcher: Callable[[str], tuple[int, str]] | None = None,
    snapshot_dir: Path | str | None = None,
    probe_fn: Callable[[dict[str, Any]], PreflightTaskResult] | None = None,
    time_fn: Callable[[], float] | None = None,
    hostname: str | None = None,
    suite_id: str | None = None,
) -> PreflightReport:
    """Convenience entry point to execute volatility-tiered preflight checks with caching."""
    runner = PreflightRunner(
        cache_path=cache_path,
        static_ttl_s=static_ttl_s,
        dynamic_ttl_s=dynamic_ttl_s,
        repo_root=repo_root,
        source_files=source_files,
        http_fetcher=http_fetcher,
        snapshot_dir=snapshot_dir,
        probe_fn=probe_fn,
        time_fn=time_fn,
        hostname=hostname,
    )
    return runner.run(tasks, force=force, suite_id=suite_id)
