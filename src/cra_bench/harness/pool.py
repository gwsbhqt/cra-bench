"""Wave-exclusive scheduler, Docker-aware hysteresis backpressure, and fidelity gate."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import psutil

from cra_bench.config import (
    DEFAULT_FAMILY_CAPS,
    parse_family_caps,
    resolve_auto_concurrency,
)
from cra_bench.harness.contenders import get_contender_spec
from cra_bench.models import RunRecord, TaskSpec, Wave

BackpressureState = Literal["NORMAL", "PAUSED", "DRAIN_PROBE"]

DEFAULT_MAX_FAMILY_SLOTS: dict[str, int] = dict(DEFAULT_FAMILY_CAPS)
_UNSET: Any = object()

__all__ = [
    "BackpressureState",
    "DEFAULT_MAX_FAMILY_SLOTS",
    "MemoryBackpressureController",
    "ParallelPoolRunner",
    "ParityGateResult",
    "ScheduledCell",
    "SystemSample",
    "TokenBucketRateLimiter",
    "build_interleaved_schedule",
    "compute_browser_worker_budget",
    "compute_tasks_sha256",
    "detect_docker_vm_rss_mb",
    "evaluate_parity_gate",
    "group_tasks_by_wave",
    "load_resume_records",
    "parse_family_caps",
    "resolve_auto_concurrency",
    "resolve_engine_family",
    "validate_batch_meta",
]


def resolve_engine_family(contender_id: str) -> str:
    """Map contender id/prefix to its shared browser engine family.

    - ``cra`` / ``cra_*`` -> ``"cra"``
    - ``egolite`` / ``egolite_*`` / ``ego_*`` -> ``"egolite"``
    - Remaining Chromium-based contenders -> ``"chromium"`` (or explicit spec family)
    """
    cid = contender_id.strip().lower()
    if cid == "cra" or cid.startswith("cra_"):
        return "cra"
    if cid == "egolite" or cid.startswith("egolite_") or cid.startswith("ego_"):
        return "egolite"
    try:
        spec_fam = str(get_contender_spec(contender_id).engine_family or "").strip().lower()
        if spec_fam and spec_fam != "other":
            return spec_fam
    except KeyError:
        pass
    return "chromium"


@dataclass
class SystemSample:
    """Point-in-time host resource snapshot."""

    ts: float
    total_ram_mb: float
    mem_free_pct: float
    compressor_gb: float
    swap_used_mb: float
    swap_growth_rate_mb_s: float
    load1_per_cpu: float
    active_docker_vm_rss_mb: float = 0.0


def _macos_compressor_gb() -> float:
    if sys.platform != "darwin":
        return 0.0
    try:
        out = subprocess.check_output(["vm_stat"], text=True, timeout=2)
        page_m = re.search(r"page size of (\d+) bytes", out)
        page_size = int(page_m.group(1)) if page_m else 16384
        comp_m = re.search(r"Pages occupied by compressor:\s+(\d+)", out)
        pages = int(comp_m.group(1)) if comp_m else 0
        return round((pages * page_size) / (1024 ** 3), 3)
    except Exception:
        return 0.0


def detect_docker_vm_rss_mb() -> float:
    """Detect resident memory of OrbStack / Docker Desktop / Colima VM processes."""
    vm_keywords = ("orbstack", "com.docker.virtualization", "docker", "qemu-system", "lima", "vz")
    total = 0
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if any(k in name for k in vm_keywords) and "cra" not in name:
                mi = proc.info.get("memory_info")
                if mi:
                    total += mi.rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return round(total / (1024 * 1024), 1)


def compute_browser_worker_budget(
    *,
    total_ram_mb: float,
    host_baseline_rss_mb: float,
    active_docker_vm_rss_mb: float,
    avg_contender_mem_reserve_mb: float = 1700.0,
    wave: Wave = "wave_a",
    hard_cap: int | None = 12,
    enforce_wave_caps: bool = True,
) -> int:
    """Docker-aware memory budget: total_ram * 0.72 - host_baseline - active_docker_vm_rss."""
    budget_mb = max(0.0, total_ram_mb * 0.72 - host_baseline_rss_mb - active_docker_vm_rss_mb)
    raw_workers = max(1, math.floor(budget_mb / max(256.0, avg_contender_mem_reserve_mb)))
    result = raw_workers
    if enforce_wave_caps:
        wave_caps: dict[Wave, int] = {"wave_a": 16, "wave_b": 6, "wave_c": 5}
        result = min(result, wave_caps[wave])
    if hard_cap is not None:
        result = min(result, max(1, int(hard_cap)))
    return max(1, result)


class MemoryBackpressureController:
    """Hysteresis state machine (`NORMAL -> PAUSED -> DRAIN_PROBE -> NORMAL`).

    Uses `swap_growth_rate_mb_s` and RAM-scaled `compressed_ratio` instead of sticky
    cumulative `swap_delta` or overly aggressive free-memory percentages, avoiding
    false throttling on macOS unified memory while still guarding against real pressure.
    """

    def __init__(
        self,
        *,
        pause_mem_free_pct: float = 15.0,
        pause_compressed_ratio: float = 0.42,
        pause_compressor_gb: float | None = None,
        pause_swap_rate_mb_s: float = 40.0,
        resume_mem_free_pct: float = 20.0,
        resume_idle_mem_free_pct: float | None = None,
        resume_compressed_ratio: float | None = None,
        resume_compressor_gb: float | None = None,
        resume_swap_rate_mb_s: float = 5.0,
        cpu_load_per_core_guard: float = 1.25,
        drain_probe_hold_s: float = 10.0,
    ) -> None:
        self.pause_mem_free_pct = pause_mem_free_pct
        self.pause_compressed_ratio = pause_compressed_ratio
        self.pause_compressor_gb = pause_compressor_gb
        self.pause_swap_rate_mb_s = pause_swap_rate_mb_s
        self.resume_mem_free_pct = resume_mem_free_pct
        self.resume_idle_mem_free_pct = (
            max(pause_mem_free_pct, resume_mem_free_pct - 2.0)
            if resume_idle_mem_free_pct is None
            else resume_idle_mem_free_pct
        )
        self.resume_compressed_ratio = (
            max(0.05, round(pause_compressed_ratio - 0.06, 4))
            if resume_compressed_ratio is None
            else resume_compressed_ratio
        )
        self.resume_compressor_gb = resume_compressor_gb
        self.resume_swap_rate_mb_s = resume_swap_rate_mb_s
        self.cpu_load_per_core_guard = cpu_load_per_core_guard
        self.drain_probe_hold_s = drain_probe_hold_s

        self.state: BackpressureState = "NORMAL"
        self._bad_frames = 0
        self._good_frames = 0
        self._probe_started_at: float | None = None
        self._last_swap_mb: float | None = None
        self._last_ts: float | None = None
        self.swap_baseline_mb: float = 0.0

    def sample_host(self, active_docker_vm_rss_mb: float | None = None) -> SystemSample:
        now = time.monotonic()
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        swap_mb = sw.used / (1024 * 1024)
        rate = 0.0
        if self._last_swap_mb is not None and self._last_ts is not None:
            dt = max(0.1, now - self._last_ts)
            rate = max(0.0, (swap_mb - self._last_swap_mb) / dt)
        self._last_swap_mb = swap_mb
        self._last_ts = now

        ncpu = max(1, os.cpu_count() or 1)
        try:
            load1 = os.getloadavg()[0]
        except OSError:
            load1 = 0.0

        return SystemSample(
            ts=now,
            total_ram_mb=vm.total / (1024 * 1024),
            mem_free_pct=round((vm.available / vm.total) * 100.0, 2),
            compressor_gb=_macos_compressor_gb(),
            swap_used_mb=round(swap_mb, 2),
            swap_growth_rate_mb_s=round(rate, 2),
            load1_per_cpu=round(load1 / ncpu, 3),
            active_docker_vm_rss_mb=(
                detect_docker_vm_rss_mb() if active_docker_vm_rss_mb is None else active_docker_vm_rss_mb
            ),
        )

    @staticmethod
    def _compressed_ratio(sample: SystemSample) -> float:
        total_gb = max(1.0, sample.total_ram_mb / 1024.0)
        return sample.compressor_gb / total_gb

    def _is_pressured(self, sample: SystemSample) -> bool:
        comp_pressured = self._compressed_ratio(sample) > self.pause_compressed_ratio
        if self.pause_compressor_gb is not None:
            comp_pressured = comp_pressured or (sample.compressor_gb > self.pause_compressor_gb)
        return (
            sample.mem_free_pct < self.pause_mem_free_pct
            or comp_pressured
            or sample.swap_growth_rate_mb_s > self.pause_swap_rate_mb_s
        )

    def _compressor_recovered(self, sample: SystemSample) -> bool:
        ratio_ok = self._compressed_ratio(sample) <= self.resume_compressed_ratio
        if self.resume_compressor_gb is not None:
            return ratio_ok and (sample.compressor_gb <= self.resume_compressor_gb)
        return ratio_ok

    def update(self, sample: SystemSample, active_workers: int) -> BackpressureState:
        pressured = self._is_pressured(sample)

        if self.state == "NORMAL":
            if pressured:
                self._bad_frames += 1
                if self._bad_frames >= 2:
                    self.state = "PAUSED"
                    self._bad_frames = 0
                    self._good_frames = 0
            else:
                self._bad_frames = 0

        elif self.state == "PAUSED":
            comp_ok = self._compressor_recovered(sample)
            can_recover_active = (
                sample.mem_free_pct >= self.resume_mem_free_pct
                and comp_ok
                and sample.swap_growth_rate_mb_s <= self.resume_swap_rate_mb_s
            )
            can_recover_idle = (
                active_workers == 0
                and sample.mem_free_pct >= self.resume_idle_mem_free_pct
                and comp_ok
                and sample.swap_growth_rate_mb_s <= self.resume_swap_rate_mb_s
            )
            if can_recover_idle:
                self.state = "DRAIN_PROBE"
                self._probe_started_at = sample.ts
                self._good_frames = 0
            elif can_recover_active:
                self._good_frames += 1
                if self._good_frames >= 3:
                    self.state = "DRAIN_PROBE"
                    self._probe_started_at = sample.ts
                    self._good_frames = 0
            else:
                self._good_frames = 0

        elif self.state == "DRAIN_PROBE":
            if pressured:
                self.state = "PAUSED"
                self._probe_started_at = None
                self._good_frames = 0
            elif self._probe_started_at is not None and (sample.ts - self._probe_started_at) >= self.drain_probe_hold_s:
                self.swap_baseline_mb = sample.swap_used_mb
                self.state = "NORMAL"
                self._probe_started_at = None

        return self.state

    def allowed_new_slots(self, sample: SystemSample, active_workers: int, max_workers: int) -> int:
        if sample.load1_per_cpu > self.cpu_load_per_core_guard and active_workers > 0:
            return 0
        if self.state == "PAUSED":
            return 0
        if self.state == "DRAIN_PROBE":
            return 1 if active_workers == 0 else 0
        return max(0, max_workers - active_workers)


class TokenBucketRateLimiter:
    """Shared LLM request token bucket to prevent rate-limit skew across contenders."""

    def __init__(self, rpm: int = 120) -> None:
        self.capacity = max(1.0, float(rpm))
        self.rate_per_s = self.capacity / 60.0
        self.tokens = self.capacity
        self.last_refill = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, count: float = 1.0) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.last_refill) * self.rate_per_s)
                self.last_refill = now
                if self.tokens >= count:
                    self.tokens -= count
                    return
                wait_s = (count - self.tokens) / self.rate_per_s
            time.sleep(min(wait_s, 0.5))


@dataclass(frozen=True)
class ScheduledCell:
    """One atomic (task, contender) execution unit."""

    task: TaskSpec
    contender: str
    wave: Wave
    order_index: int


def group_tasks_by_wave(tasks: list[TaskSpec]) -> dict[Wave, list[TaskSpec]]:
    """Partition tasks into strictly exclusive execution waves (`wave_a`, `wave_b`, `wave_c`)."""
    grouped: dict[Wave, list[TaskSpec]] = {"wave_a": [], "wave_b": [], "wave_c": []}
    for task in tasks:
        grouped[task.wave].append(task)
    return grouped


def build_interleaved_schedule(
    tasks: list[TaskSpec],
    contenders: list[str],
    seed: int = 42,
) -> list[ScheduledCell]:
    """Build wave-grouped, cross-contender randomized interleaved round-robin schedule.

    Outer loop = wave (mutually exclusive) -> task -> randomized contender order,
    eliminating time-of-day API jitter bias and preserving L2 live-web task clustering.
    """
    rng = random.Random(seed)
    grouped = group_tasks_by_wave(tasks)
    schedule: list[ScheduledCell] = []
    idx = 0
    for wave in ("wave_a", "wave_b", "wave_c"):
        for task in grouped[wave]:
            order = list(contenders)
            rng.shuffle(order)
            for contender in order:
                schedule.append(
                    ScheduledCell(
                        task=task,
                        contender=contender,
                        wave=wave,
                        order_index=idx,
                    )
                )
                idx += 1
    return schedule


@dataclass
class ParityGateResult:
    """1-worker vs N-worker concurrency fidelity gate report."""

    passed: bool
    pass_rate_delta_pp: float
    median_s_per_turn_ratio: float
    tool_error_delta_pp: float
    infra_errors_concurrent: int
    reasons: list[str] = field(default_factory=list)


def compute_tasks_sha256(tasks: list[TaskSpec]) -> str:
    """Compute a deterministic SHA-256 fingerprint over the sorted task_id set."""
    canonical = json.dumps(sorted(t.task_id for t in tasks), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def validate_batch_meta(
    batch_dir: Path,
    expected_meta: dict[str, Any],
    *,
    prior_records: list[RunRecord] | None = None,
) -> dict[str, Any]:
    """Verify ``<batch_dir>/batch_meta.json`` compatibility on ``--resume``; raise on mismatch."""
    meta_path = batch_dir / "batch_meta.json"
    existing: dict[str, Any] = {}
    if meta_path.is_file():
        loaded = json.loads(meta_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Corrupted batch_meta.json in {batch_dir}")
        existing = loaded
    elif prior_records:
        for rec in prior_records:
            if rec.model_display_name and rec.model_display_name != "unknown":
                existing.setdefault("model_display_name", rec.model_display_name)
                existing.setdefault("harness_mode", rec.harness_mode)
                break

    mismatches: list[str] = []
    for key in ("model_display_name", "harness_mode", "profile", "tasks_sha256"):
        old_val = existing.get(key)
        new_val = expected_meta.get(key)
        if old_val and new_val and str(old_val) != str(new_val):
            mismatches.append(f"{key}: existing={old_val!r} != current={new_val!r}")
    if mismatches:
        raise ValueError(
            "Refusing --resume into incompatible batch directory "
            f"({batch_dir}): " + "; ".join(mismatches)
        )

    merged = dict(existing)
    for key in ("model_display_name", "harness_mode", "profile", "tasks_sha256"):
        if expected_meta.get(key) and not merged.get(key):
            merged[key] = expected_meta[key]
    return merged


def load_resume_records(jsonl_path: Path) -> tuple[list[RunRecord], set[tuple[str, str]]]:
    """Load valid completed non-infra_error, non-skipped records from runs_verified.jsonl.

    Failed ``infra_error`` runs, ``skipped`` runs, and any partial/truncated trailing line
    from a crash are excluded from the skip set so ``--resume`` retries them cleanly.
    """
    if not jsonl_path.is_file():
        return [], set()

    by_key: dict[tuple[str, str], RunRecord] = {}
    order: list[tuple[str, str]] = []
    for raw_line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = RunRecord.model_validate_json(line)
        except Exception:
            continue
        if rec.status in ("infra_error", "skipped") or rec.infra_error is not None:
            continue
        key = (rec.task_id, rec.contender)
        if key not in by_key:
            order.append(key)
        by_key[key] = rec

    kept = [by_key[k] for k in order]
    return kept, set(by_key.keys())


def _write_records_atomic(path: Path, records: list[RunRecord]) -> None:
    """Atomically write records to ``path`` via sibling temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _make_infra_error_record(cell: ScheduledCell, exc: BaseException, batch_id: str) -> RunRecord:
    """Build a structured infra_error RunRecord when a single cell raises unexpectedly."""
    try:
        spec = get_contender_spec(cell.contender)
        tier = spec.contender_tier
        seat = spec.seat_type
        exec_mode = spec.execution_mode
        img_ch = spec.image_channel
    except KeyError:
        tier = "os_core_5"
        seat = "main"
        exec_mode = ""
        img_ch = "mcp_inline"

    err_msg = f"{type(exc).__name__}: {exc}"[:400]
    return RunRecord(
        run_id=f"{cell.task.task_id}-{cell.contender}-err{cell.order_index}",
        batch_id=batch_id or "batch",
        task_id=cell.task.task_id,
        contender=cell.contender,
        contender_tier=tier,
        seat_type=seat,
        execution_mode=exec_mode,
        harness_mode="native-parity",
        image_channel=img_ch,
        track=cell.task.track,
        wave=cell.task.wave,
        grading_mode=cell.task.grading_mode,
        model_display_name="unknown",
        timeout_s=cell.task.timeout_s,
        token_budget=cell.task.token_budget,
        status="infra_error",
        pass_raw=False,
        pass_clean=False,
        timed_out=False,
        infra_error=err_msg,
    )


def evaluate_parity_gate(
    baseline_records: list[RunRecord],
    concurrent_records: list[RunRecord],
    *,
    min_overlap_tasks: int = 2,
    min_overlap_ratio: float = 0.90,
) -> ParityGateResult:
    """Check concurrency fidelity thresholds (`|ΔPass| <= 5pp`, `s/turn <= 1.15`, `infra_err == 0`).

    Fails closed when either dataset is empty or overlapping valid task pairs fall below
    ``min_overlap_tasks`` or ``min_overlap_ratio``; computes pass-rate and tool-error deltas
    strictly over overlapping pairs.
    """
    reasons: list[str] = []

    def _valid(recs: list[RunRecord]) -> list[RunRecord]:
        return [r for r in recs if r.status != "skipped"]

    base_v = _valid(baseline_records)
    conc_v = _valid(concurrent_records)

    if not base_v:
        reasons.append("baseline dataset has 0 valid (non-skipped) records")
    if not conc_v:
        reasons.append("concurrent dataset has 0 valid (non-skipped) records")

    infra_conc = sum(1 for r in conc_v if r.infra_error is not None or r.status == "infra_error")
    if infra_conc > 0:
        reasons.append(f"concurrent infra_error count = {infra_conc} (must be 0)")

    base_keys = {(r.task_id, r.contender) for r in base_v if r.infra_error is None and r.status != "infra_error"}
    conc_keys = {(r.task_id, r.contender) for r in conc_v if r.infra_error is None and r.status != "infra_error"}
    overlap_keys = base_keys & conc_keys
    union_keys = base_keys | conc_keys

    if base_v and conc_v:
        if not overlap_keys:
            reasons.append("0 overlapping (task_id, contender) pairs between baseline and concurrent datasets")
        else:
            if len(overlap_keys) < min_overlap_tasks:
                reasons.append(
                    f"overlapping valid pairs = {len(overlap_keys)} below minimum {min_overlap_tasks}"
                )
            overlap_ratio = len(overlap_keys) / max(1, len(union_keys))
            if overlap_ratio < min_overlap_ratio:
                reasons.append(
                    f"overlapping valid ratio = {overlap_ratio:.2f} below minimum {min_overlap_ratio:.2f} "
                    f"({len(overlap_keys)}/{len(union_keys)})"
                )

    base_eval = [r for r in base_v if (r.task_id, r.contender) in overlap_keys] if overlap_keys else base_v
    conc_eval = [r for r in conc_v if (r.task_id, r.contender) in overlap_keys] if overlap_keys else conc_v

    base_pass_pct = (sum(1 for r in base_eval if r.pass_clean) / max(1, len(base_eval))) * 100.0
    conc_pass_pct = (sum(1 for r in conc_eval if r.pass_clean) / max(1, len(conc_eval))) * 100.0
    delta_pp = round(conc_pass_pct - base_pass_pct, 2)
    if base_v and conc_v and abs(delta_pp) > 5.0:
        reasons.append(f"|ΔPass| = {abs(delta_pp):.2f}pp exceeds 5.0pp threshold")

    base_map = {(r.task_id, r.contender): r for r in base_eval if r.turns > 0}
    ratios: list[float] = []
    for r in conc_eval:
        if r.turns <= 0:
            continue
        b = base_map.get((r.task_id, r.contender))
        if b and b.agent_wall_s > 0:
            base_spt = b.agent_wall_s / b.turns
            conc_spt = r.agent_wall_s / r.turns
            ratios.append(conc_spt / base_spt)

    if overlap_keys and not ratios:
        reasons.append("0 overlapping tasks with positive turns/wall-time to compute s/turn ratio")

    median_ratio = round(statistics.median(ratios), 3) if ratios else 1.0
    if ratios and median_ratio > 1.15:
        reasons.append(f"median s/turn ratio = {median_ratio:.3f} exceeds 1.15")

    base_calls = sum(r.tool_calls for r in base_eval)
    conc_calls = sum(r.tool_calls for r in conc_eval)
    base_err_pct = (sum(r.tool_errors for r in base_eval) / max(1, base_calls)) * 100.0
    conc_err_pct = (sum(r.tool_errors for r in conc_eval) / max(1, conc_calls)) * 100.0
    err_delta_pp = round(conc_err_pct - base_err_pct, 2)
    if base_v and conc_v and err_delta_pp > 1.5:
        reasons.append(f"tool error rate delta = +{err_delta_pp:.2f}pp exceeds +1.5pp")

    return ParityGateResult(
        passed=len(reasons) == 0,
        pass_rate_delta_pp=delta_pp,
        median_s_per_turn_ratio=median_ratio,
        tool_error_delta_pp=err_delta_pp,
        infra_errors_concurrent=infra_conc,
        reasons=reasons,
    )


class ParallelPoolRunner:
    """Executes interleaved schedule wave-by-wave with configurable per-family caps."""

    def __init__(
        self,
        *,
        max_workers_by_wave: dict[Wave, int] | None = None,
        max_family_slots: Any = _UNSET,
        family_caps: Any = _UNSET,
        rpm_limit: int = 120,
        host_baseline_rss_mb: float = 10_240.0,
        backpressure: MemoryBackpressureController | None = None,
        backpressure_enabled: bool = True,
    ) -> None:
        self.max_workers_by_wave: dict[Wave, int] = {
            k: max(1, int(v))
            for k, v in (
                max_workers_by_wave
                or {
                    "wave_a": 8,
                    "wave_b": 4,
                    "wave_c": 4,
                }
            ).items()
        }
        if family_caps is not _UNSET:
            resolved_caps = parse_family_caps(family_caps)
        elif max_family_slots is not _UNSET:
            resolved_caps = parse_family_caps(max_family_slots)
        else:
            resolved_caps = dict(DEFAULT_MAX_FAMILY_SLOTS)

        self.family_caps: dict[str, int] | None = resolved_caps
        self.max_family_slots: dict[str, int] = dict(resolved_caps) if resolved_caps else {}
        self.limiter = TokenBucketRateLimiter(rpm=rpm_limit)
        self.host_baseline_rss_mb = host_baseline_rss_mb
        self.backpressure = backpressure or MemoryBackpressureController()
        self.backpressure_enabled = bool(backpressure_enabled)
        self.last_run_stats: dict[str, Any] = {}

    def run_all(
        self,
        tasks: list[TaskSpec],
        contenders: list[str],
        executor_fn: Callable[[ScheduledCell], RunRecord],
        *,
        seed: int = 42,
        enable_backpressure: bool | None = None,
        output_path: Path | None = None,
        resume: bool = False,
        batch_id: str = "",
        on_record: Callable[[RunRecord], None] | None = None,
        batch_meta: dict[str, Any] | None = None,
    ) -> list[RunRecord]:
        use_backpressure = (
            self.backpressure_enabled if enable_backpressure is None else bool(enable_backpressure)
        )
        schedule = build_interleaved_schedule(tasks, contenders, seed=seed)
        results: list[RunRecord] = []
        completed_keys: set[tuple[str, str]] = set()
        resumed_count = 0

        expected_meta: dict[str, Any] = {
            "model_display_name": str((batch_meta or {}).get("model_display_name") or ""),
            "harness_mode": str((batch_meta or {}).get("harness_mode") or ""),
            "profile": str((batch_meta or {}).get("profile") or ""),
            "tasks_sha256": compute_tasks_sha256(tasks),
        }
        active_meta: dict[str, Any] = dict(expected_meta)
        meta_path: Path | None = None

        flush_lock = threading.Lock()
        if output_path is not None:
            output_path = Path(output_path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            meta_path = output_path.parent / "batch_meta.json"
            if resume:
                prior_records: list[RunRecord] = []
                if output_path.is_file():
                    prior_records, completed_keys = load_resume_records(output_path)
                active_meta = validate_batch_meta(
                    output_path.parent,
                    expected_meta,
                    prior_records=prior_records,
                )
                _write_json_atomic(meta_path, active_meta)
                if output_path.is_file():
                    results.extend(prior_records)
                    resumed_count = len(prior_records)
                    # Rewrite atomically to drop superseded infra_error / skipped / truncated lines
                    _write_records_atomic(output_path, prior_records)
                else:
                    _write_records_atomic(output_path, [])
            else:
                _write_json_atomic(meta_path, active_meta)
                # Fresh batch: initialize empty file atomically
                _write_records_atomic(output_path, [])

        if completed_keys:
            schedule = [
                cell for cell in schedule if (cell.task.task_id, cell.contender) not in completed_keys
            ]

        def _flush_record(rec: RunRecord) -> None:
            if output_path is not None:
                line = json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) + "\n"
                with flush_lock:
                    if (
                        meta_path is not None
                        and rec.model_display_name
                        and rec.model_display_name != "unknown"
                    ):
                        meta_updated = False
                        for k, v in (
                            ("model_display_name", rec.model_display_name),
                            ("harness_mode", rec.harness_mode),
                        ):
                            if active_meta.get(k) and str(active_meta[k]) != str(v):
                                raise ValueError(
                                    f"Refusing to mix incompatible {k} into batch "
                                    f"({output_path.parent}): existing={active_meta[k]!r} != record={v!r}"
                                )
                            if not active_meta.get(k) and v:
                                active_meta[k] = v
                                meta_updated = True
                        if meta_updated:
                            _write_json_atomic(meta_path, active_meta)
                    with output_path.open("a", encoding="utf-8") as fh:
                        fh.write(line)
                        fh.flush()
                        os.fsync(fh.fileno())
            if on_record is not None:
                on_record(rec)

        peak_in_flight = 0
        peak_by_family: dict[str, int] = {}
        peak_by_contender: dict[str, int] = {}
        infra_crash_count = 0

        # Execute strictly one wave at a time (wave exclusivity)
        for wave in ("wave_a", "wave_b", "wave_c"):
            wave_cells = [c for c in schedule if c.wave == wave]
            if not wave_cells:
                continue

            requested_workers = max(1, int(self.max_workers_by_wave.get(wave, 4)))
            if use_backpressure:
                sample = self.backpressure.sample_host()
                avg_mem = (
                    statistics.mean([get_contender_spec(c).mem_reserve_mb for c in contenders])
                    if contenders
                    else 1700.0
                )
                budget_workers = compute_browser_worker_budget(
                    total_ram_mb=sample.total_ram_mb,
                    host_baseline_rss_mb=self.host_baseline_rss_mb,
                    active_docker_vm_rss_mb=sample.active_docker_vm_rss_mb if wave != "wave_a" else 0.0,
                    avg_contender_mem_reserve_mb=avg_mem,
                    wave=wave,
                    hard_cap=requested_workers,
                    enforce_wave_caps=False,
                )
                max_workers = max(1, min(budget_workers, requested_workers))
            else:
                max_workers = requested_workers

            contender_family = {c: resolve_engine_family(c) for c in contenders}
            contender_caps: dict[str, int | None] = {}
            for c in contenders:
                if self.family_caps is None:
                    contender_caps[c] = None
                else:
                    fam_cap = self.family_caps.get(contender_family[c])
                    if fam_cap is None:
                        contender_caps[c] = None
                    else:
                        contender_caps[c] = max(1, get_contender_spec(c).max_slots, fam_cap)

            contender_in_flight: dict[str, int] = {c: 0 for c in contenders}
            family_in_flight: dict[str, int] = {}

            def _can_admit(cell: ScheduledCell) -> bool:
                c = cell.contender
                c_cap = contender_caps[c]
                if c_cap is not None and contender_in_flight.get(c, 0) >= c_cap:
                    return False
                fam = contender_family[c]
                fam_cap = self.family_caps.get(fam) if self.family_caps is not None else None
                if fam_cap is not None and family_in_flight.get(fam, 0) >= min(fam_cap, max_workers):
                    return False
                return True

            def _pop_next_admissible(queue: list[ScheduledCell]) -> ScheduledCell | None:
                # Scan in schedule order, skipping saturated contenders/families so idle
                # families are scheduled immediately without blocking worker threads or spinning.
                for idx, cell in enumerate(queue):
                    if _can_admit(cell):
                        return queue.pop(idx)
                return None

            def _wrapped(cell: ScheduledCell) -> RunRecord:
                self.limiter.acquire(1.0)
                return executor_fn(cell)

            pending = list(wave_cells)
            in_flight_map: dict[Future[RunRecord], ScheduledCell] = {}

            def _harvest(done_futs: list[Future[RunRecord]]) -> None:
                nonlocal infra_crash_count
                for fut in done_futs:
                    cell = in_flight_map.pop(fut)
                    c = cell.contender
                    fam = contender_family[c]
                    contender_in_flight[c] = max(0, contender_in_flight.get(c, 0) - 1)
                    family_in_flight[fam] = max(0, family_in_flight.get(fam, 0) - 1)
                    try:
                        rec = fut.result()
                    except Exception as exc:
                        infra_crash_count += 1
                        rec = _make_infra_error_record(cell, exc, batch_id)
                    results.append(rec)
                    _flush_record(rec)

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                while pending or in_flight_map:
                    # Harvest any already-completed futures before admission
                    done_now = [f for f in in_flight_map if f.done()]
                    if done_now:
                        _harvest(done_now)

                    if pending:
                        if use_backpressure:
                            s = self.backpressure.sample_host(
                                active_docker_vm_rss_mb=0.0 if wave == "wave_a" else None
                            )
                            self.backpressure.update(s, len(in_flight_map))
                            can_launch = self.backpressure.allowed_new_slots(
                                s, len(in_flight_map), max_workers
                            )
                        else:
                            can_launch = max(0, max_workers - len(in_flight_map))

                        while pending and can_launch > 0:
                            cell = _pop_next_admissible(pending)
                            if cell is None:
                                break
                            c = cell.contender
                            fam = contender_family[c]
                            contender_in_flight[c] = contender_in_flight.get(c, 0) + 1
                            family_in_flight[fam] = family_in_flight.get(fam, 0) + 1
                            fut = pool.submit(_wrapped, cell)
                            in_flight_map[fut] = cell
                            can_launch -= 1

                            if len(in_flight_map) > peak_in_flight:
                                peak_in_flight = len(in_flight_map)
                            if family_in_flight[fam] > peak_by_family.get(fam, 0):
                                peak_by_family[fam] = family_in_flight[fam]
                            if contender_in_flight[c] > peak_by_contender.get(c, 0):
                                peak_by_contender[c] = contender_in_flight[c]

                    if in_flight_map:
                        done_set, _ = wait(
                            list(in_flight_map.keys()),
                            timeout=0.5,
                            return_when=FIRST_COMPLETED,
                        )
                        if done_set:
                            _harvest(list(done_set))
                    elif pending:
                        time.sleep(0.2)

        self.last_run_stats = {
            "peak_in_flight": peak_in_flight,
            "peak_by_family": peak_by_family,
            "peak_by_contender": peak_by_contender,
            "resumed_count": resumed_count,
            "infra_crash_count": infra_crash_count,
        }
        return results
