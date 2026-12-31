"""Stage, verify and atomically publish a static benchmark results site."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from importlib import resources
from itertools import combinations
from pathlib import Path
from typing import Any

from cra_bench.config import load_bench_config
from cra_bench.models import repo_root_from_file
from cra_bench.scoring.aggregate import sanitize_model_display_name
from cra_bench.scoring.archive import PublishGateError

from .analytics import build_analytics, common_intersection, headlines, number, prepare_records, sequential_deltas, valid
from .catalog import load_task_catalog
from .drilldown import SCHEMA_VERSION, build_task_shards
from .inputs import _PROTECTED, at_or_under, discover_run_inputs, has_protected_part, load_run_input, timestamp_key, utc_timestamp
from .safety import check_stage, make_sanitizer, sanitize_site_obj

ASSET_FILES = (
    "index.html", "base.css", "core/app.js", "core/data.js", "core/ui.js", "core/charts.js", "pages/pages.css",
    "pages/overview.js", "pages/history.js", "pages/compare.js", "pages/efficiency.js", "pages/matrix.js",
    "pages/methodology.js", "pages/drawer.js",
)
ROBOTS_PREVIEW = '<meta name="robots" content="noindex, nofollow">'
_GENERATED_DIR = re.compile(r"data(?:/runs(?:/run-[0-9a-f]{12}(?:/tasks)?)?)?\Z")
_GENERATED_FILE = re.compile(r"data/runs/run-[0-9a-f]{12}/(?:bundle\.json|tasks/[A-Za-z0-9][A-Za-z0-9_.-]*\.json)\Z")
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_BYTES = 2 * 1024 * 1024
MAX_SHARD_BYTES = 512 * 1024
MAX_SITE_BYTES = 64 * 1024 * 1024
FINGERPRINT_FIELDS = ("app_git_sha", "chromium_version", "binary_sha256", "skill_sha256", "mcp_schema_sha256")


def _value(value):
    return value if isinstance(value, str) and value.strip() and value.strip().lower() != "unknown" else None


def _first(records, key):
    return next((v for r in records if (v := _value(r.get(key))) is not None), None)


def _environment(run, records):
    explicit = run.reported("environment") or {}

    def field(name):
        return explicit.get(name, run.reported(name))

    def modes(multiple, single):
        reported = field(multiple)
        candidates = reported if isinstance(reported, list) else []
        return sorted({v for value in [*candidates, field(single), *(r.get(single) for r in records)] if (v := _value(value))})

    historical = (run.summary.get("fingerprints") or {}).get("contenders") or {}
    historical = {**historical, **(field("contender_fingerprints") or {})}
    groups = {}
    for record in records:
        groups.setdefault(record["contender"], []).append(record)
    fingerprints = {}
    for contender, trials in sorted(groups.items()):
        fps = historical.get(contender) or {}
        fields = {}
        for key in FINGERPRINT_FIELDS:
            known = {v for r in trials if (v := _value(r.get(key))) is not None}
            fields[key] = next(iter(known)) if len(known) == 1 else _value(fps.get(key)) if not known else None
        fingerprints[contender] = fields
    judge = field("judge_mode")
    enabled = field("judge_enabled")
    if judge in ("tiered_llm", "standard", "full") or enabled is True or any(
        r.get("judge_tier") not in (None, "", "none") for r in records
    ):
        judge = "tiered_llm"
    elif judge == "disabled" or enabled is False:
        judge = "disabled"
    else:
        judge = "unknown"
    tz = [r["tz_applied"] for r in records if isinstance(r.get("tz_applied"), bool)]
    return {"os": _value(field("os")), "harness_modes": modes("harness_modes", "harness_mode"),
            "sandbox_modes": modes("sandbox_modes", "sandbox_mode"),
            "tz_applied_rate": sum(tz) / len(tz) if tz else number(field("tz_applied_rate")),
            "concurrency": number(field("concurrency")), "judge_mode": judge, "contender_fingerprints": fingerprints}


def _timing(run):
    published_at = utc_timestamp(run.manifest.get("published_at") or run.manifest.get("created_at"))
    if run.spec.timestamp is not None:
        return utc_timestamp(run.spec.timestamp), "override", published_at
    value = utc_timestamp(run.manifest.get("timestamp") or run.manifest.get("created_at"))
    if value is not None:
        return value, "manifest", published_at
    trials = [stamp for r in run.records if valid(r) and (stamp := utc_timestamp(r.get("created_at"))) is not None]
    return min(trials, key=timestamp_key, default=None), "trial_created_at", published_at


def _blocking_judge(record):
    verdict = record.get("judge_verdict")
    if isinstance(verdict, dict):
        verdict = verdict.get("verdict")
    normalized = str(verdict or "").upper().strip()
    return normalized in {"DISPUTED", "BAD_TASK"} or normalized.startswith("JUDGE_ERROR")


def _p0(run, computed):
    candidates = [computed, run.summary.get("p0_circuit_breaker") or {}, run.manifest.get("p0_circuit_breaker") or {}]
    open_circuit = any(c.get("circuit_open") for c in candidates) or any(
        source.get("p0_circuit_open") for source in (run.manifest, run.batch_meta, run.summary, run.manifest.get("headline_metrics") or {})
    )
    ids = {tid for candidate in candidates for tid in candidate.get("bad_task_ids", []) if isinstance(tid, str)}
    alerts = []
    for candidate in candidates:
        for raw in candidate.get("alerts", []):
            if isinstance(raw, dict):
                alert = {key: raw.get(key) if isinstance(raw.get(key), str) else None for key in ("task_id", "contender", "code", "reason")}
                alert["affected_runs"] = [rid for rid in (raw.get("affected_runs") or []) if isinstance(rid, str)]
                if alert not in alerts:
                    alerts.append(alert)
    return {"circuit_open": bool(open_circuit), "bad_task_ids": sorted(ids), "alerts": alerts}


def _entry(run, records, bundle, pricing, catalog, *, preview):
    boards = bundle["leaderboards"]
    timestamp, timestamp_source, published_at = _timing(run)
    fingerprint_git_sha = _value((run.summary.get("fingerprints") or {}).get("aggregate_git_sha"))
    git_sha = run.spec.git_sha or fingerprint_git_sha
    batch_id = _value(run.manifest.get("run_id")) or _first(run.records, "batch_id") or run.path.name
    model = _value(run.reported("model_display_name")) or _value(run.summary.get("model_display_name")) or _first(run.records, "model_display_name")
    model = (sanitize_model_display_name(model, fallback="") or None) if model and model != "configured-model" else None
    tasks = bundle["tasks"]
    core_ids = {task["task_id"] for task in tasks}
    detected = catalog.detect_suite(core_ids)
    contenders = bundle["matrix"]["contenders"]
    cells = [cell for row in bundle["matrix"]["cells"] for cell in row]
    blocking_count = sum(map(_blocking_judge, run.records))
    p0 = bundle["p0_circuit_breaker"] = _p0(run, bundle["p0_circuit_breaker"])
    if not preview and (p0["circuit_open"] or blocking_count):
        raise PublishGateError(f"Site publication blocked (p0_circuit_open={p0['circuit_open']}, blocking_judge_count={blocking_count})")
    return {
        "slug": run.slug, "bundle_path": f"data/runs/{run.slug}/bundle.json", "tasks_dir": f"data/runs/{run.slug}/tasks",
        "batch_id": batch_id, "label": run.spec.label or _value(run.reported("label")) or batch_id,
        "version": run.spec.version or _value(run.reported("version")) or detected, "detected_suite": detected,
        "timestamp": timestamp, "published_at": published_at, "git_sha": git_sha,
        "metadata_sources": {"source_kind": run.source_kind, "timestamp": timestamp_source,
                             "git_sha": "override" if run.spec.git_sha else "report_fingerprint" if fingerprint_git_sha else "unknown",
                             "pricing": {"record_cost": "record_cost", "pricing_table": "report_pricing", "unavailable": "unavailable"}[pricing["source"]]},
        "ssot_input_sha256": run.sha256,
        "profile": _value(run.reported("profile")) or _value(run.summary.get("profile")) or _first(run.records, "profile"),
        "model_display_name": model,
        "flags": {"preview": preview, "official_release": bool(run.reported("official_release") or run.manifest.get("release_gate_passed")),
                  "judge_calibrated": bool(run.reported("judge_calibrated") if run.reported("judge_calibrated") is not None else run.summary.get("judge_calibrated")),
                  "p0_circuit_open": p0["circuit_open"], "p0_alerts_count": len(p0["alerts"]), "blocking_judge_count": blocking_count,
                  "experimental_excluded": True, "experimental_filtered_count": sum(catalog.is_experimental(r) for r in run.records),
                  "release_blocked_by_infra_t1": boards["track1_general_web"]["release_blocked_by_infra"],
                  "release_blocked_by_infra_t2": boards["track2_devtools_debug"]["release_blocked_by_infra"]},
        "counts": {"tasks": len(tasks), "track1_tasks": sum(t["track"] == "general_web" for t in tasks),
                   "track2_tasks": sum(t["track"] == "devtools_debug" for t in tasks), "contenders": len(contenders),
                   "main_contenders": sum(c["seat_type"] == "main" for c in contenders),
                   "ablation_contenders": sum(c["seat_type"] == "ablation" for c in contenders), "trials": len(records),
                   "valid_trials": sum(cell[1] for cell in cells if cell is not None),
                   "clean_passes": sum(cell[2] for cell in cells if cell is not None), "missing_cells": cells.count(None)},
        "environment": _environment(run, records), "pricing": pricing, "headline": headlines(boards),
    }


def _sanitize(value, sanitizer):
    clean = sanitize_site_obj(value, sanitizer)
    def verify(raw, projected):
        if isinstance(raw, dict):
            if not isinstance(projected, dict) or len(raw) != len(projected):
                raise ValueError("Sanitization changed the structure of site data")
            for key, sanitized_key in zip(raw, projected):
                if key != sanitized_key:
                    raise ValueError("Sanitization changed a site data key")
                if key in ("task_id", "slug", "run_slug", "bundle_path", "tasks_dir") and raw[key] != projected[key]:
                    raise ValueError("Sanitization changed a site data reference")
                verify(raw[key], projected[key])
        elif isinstance(raw, list):
            if not isinstance(projected, list) or len(raw) != len(projected):
                raise ValueError("Sanitization changed the structure of site data")
            for item, entry in zip(raw, projected):
                verify(item, entry)
    verify(value, clean)
    return clean


def _write_json(stage, filename, payload, sanitizer, limit, expected):
    data = json.dumps(_sanitize(payload, sanitizer), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > limit:
        raise ValueError(f"Site data exceeds its {limit}-byte file budget")
    path = stage / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    expected.add(filename)


def _copy_assets(stage, repo_root, preview):
    source = resources.files("cra_bench.site").joinpath("assets")
    if not source.is_dir():
        source = repo_root / "src/cra_bench/site/assets"
    if isinstance(source, Path) and source.is_symlink():
        raise ValueError("Symlinks are not allowed in site assets")
    for filename in ASSET_FILES:
        asset = source
        for part in filename.split("/"):
            asset = asset.joinpath(part)
            if isinstance(asset, Path) and asset.is_symlink():
                raise ValueError("Symlinks are not allowed in site assets")
        if not asset.is_file():
            raise FileNotFoundError(f"Missing required site asset: {filename}")
        data = asset.read_bytes()
        if filename == "index.html" and preview:
            text, inserted = re.subn(r"</head\s*>", f"  {ROBOTS_PREVIEW}\n</head>", data.decode("utf-8"), count=1, flags=re.IGNORECASE)
            if not inserted:
                raise ValueError("Preview site index has no closing head tag")
            data = text.encode("utf-8")
        target = stage / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (stage / ".nojekyll").touch()
    return {".nojekyll", *ASSET_FILES}


def _managed_json(path, max_bytes):
    with path.open("rb") as stream:
        payload = stream.read(max_bytes + 1)
    return json.loads(payload) if len(payload) <= max_bytes else None


def _check_managed_site(dest):
    message = "Site output is not a managed Cra-Bench site directory"
    try:
        if dest.is_symlink() or not dest.is_dir():
            raise ValueError(message)
        assets = {".nojekyll", "data/manifest.json", *ASSET_FILES}
        required = {"index.html", ".nojekyll", "data/manifest.json"}
        dirs = set()
        found = set()
        pending = [dest]
        while pending:
            for path in pending.pop().iterdir():
                relative = path.relative_to(dest).as_posix()
                if path.is_symlink():
                    raise ValueError(message)
                if path.is_dir() and (relative in {"core", "pages"} or _GENERATED_DIR.fullmatch(relative)):
                    dirs.add(relative)
                    pending.append(path)
                elif path.is_file() and (relative in assets or _GENERATED_FILE.fullmatch(relative)):
                    found.add(relative)
                else:
                    raise ValueError(message)
        if not required <= found:
            raise ValueError(message)
        manifest = _managed_json(dest / "data/manifest.json", MAX_MANIFEST_BYTES)
        if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(message)
        run_entries = manifest.get("runs", [])
        if not isinstance(run_entries, list):
            raise ValueError(message)
        managed_dirs = {"core", "pages", "data", "data/runs"}
        for entry in run_entries:
            slug = entry.get("slug") if isinstance(entry, dict) else None
            if not isinstance(slug, str) or not re.fullmatch(r"run-[0-9a-f]{12}", slug):
                raise ValueError(message)
            run_dir = f"data/runs/{slug}"
            bundle_file = f"{run_dir}/bundle.json"
            if bundle_file not in found:
                raise ValueError(message)
            bundle = _managed_json(dest / bundle_file, MAX_BUNDLE_BYTES)
            if not isinstance(bundle, dict) or bundle.get("schema_version") != SCHEMA_VERSION or bundle.get("run_slug") != slug:
                raise ValueError(message)
            tasks = bundle.get("tasks")
            if not isinstance(tasks, list):
                raise ValueError(message)
            managed_dirs.update((run_dir, f"{run_dir}/tasks"))
            assets.add(bundle_file)
            for task in tasks:
                task_id = task.get("task_id") if isinstance(task, dict) else None
                if not isinstance(task_id, str):
                    raise ValueError(message)
                assets.add(f"{run_dir}/tasks/{task_id}.json")
        if not (found <= assets and dirs <= managed_dirs):
            raise ValueError(message)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(message) from exc


def _rename_atomic(stage, dest, overwrite):
    replacing = overwrite and os.path.lexists(dest)
    if replacing:
        _check_managed_site(dest)
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename = libc.renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        args = (os.fsencode(stage), os.fsencode(dest), 0x00000002 if replacing else 0x00000004)
    elif sys.platform.startswith("linux"):
        rename = libc.renameat2
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        args = (-100, os.fsencode(stage), -100, os.fsencode(dest), 2 if replacing else 1)
    else:
        raise OSError("Atomic site promotion is supported on macOS and Linux")
    rename.restype = ctypes.c_int
    if rename(*args) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(dest))


def _destination(path, repo_root, run_paths, overwrite):
    path = Path(path)
    if has_protected_part(path) or ".." in path.parts:
        raise ValueError("Invalid or protected site output directory")
    dest = path.parent.resolve() / path.name
    if dest.is_symlink() or has_protected_part(dest):
        raise ValueError("Site destination cannot be a symlink or protected directory")
    protected = [repo_root / "runs" / _PROTECTED, repo_root / "results", repo_root / "src", *run_paths]
    if any(at_or_under(dest, p) or at_or_under(p, dest) for p in protected):
        raise ValueError("Site output cannot overlap benchmark inputs or source files")
    if dest.exists():
        if not overwrite:
            raise FileExistsError(f"Site output already exists: {dest}")
        _check_managed_site(dest)
    return dest


def build_site(
    out_dir: str | Path,
    *,
    repo_root: str | Path | None = None,
    runs=None,
    explicit_runs=None,
    overrides=None,
    preview: bool = False,
    overwrite: bool = False,
    config: Any = None,
    extra_deny_file: str | Path | None = None,
) -> dict[str, Any]:
    """Build an integrity-checked site and report the published inventory."""
    if runs is not None and explicit_runs is not None:
        raise ValueError("Use only one of runs or explicit_runs")
    root = Path(repo_root or repo_root_from_file())
    if has_protected_part(root):
        raise ValueError("Invalid or protected benchmark repository root")
    root = root.resolve()
    if has_protected_part(root):
        raise ValueError("Invalid or protected benchmark repository root")
    inputs = discover_run_inputs(root, runs if explicit_runs is None else explicit_runs, overrides)
    run_paths = [Path(spec.source_path_or_id) for spec in inputs]
    dest = _destination(out_dir, root, run_paths, overwrite)
    loaded = [load_run_input(spec) for spec in inputs]
    if len({run.sha256 for run in loaded}) != len(loaded):
        raise ValueError("Duplicate SSOT input SHA-256 across benchmark inputs")
    if len({run.slug for run in loaded}) != len(loaded):
        raise ValueError("Run slug collision across benchmark inputs")
    catalog = load_task_catalog(root) if loaded else None
    deny = Path(extra_deny_file).resolve() if extra_deny_file is not None else None
    sanitizer = make_sanitizer(config if config is not None else load_bench_config(root), root, run_paths, deny)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".cra-bench-site-", dir=dest.parent))
    mode = "preview" if preview else "public"
    try:
        expected = _copy_assets(stage, root, preview)
        entries = []
        history = []
        for run in loaded:
            records, engine, pricing = prepare_records(run, catalog)
            bundle = build_analytics(run, records, catalog, engine)
            entry = _entry(run, records, bundle, pricing, catalog, preview=preview)
            entries.append(entry)
            history.append((run.slug, records, engine))
            _write_json(stage, entry["bundle_path"], {"schema_version": SCHEMA_VERSION, "run_slug": run.slug, **bundle},
                        sanitizer, MAX_BUNDLE_BYTES, expected)
            for task_id, shard in build_task_shards(run, records, bundle["tasks"], sanitizer):
                _write_json(stage, f"{entry['tasks_dir']}/{task_id}.json", shard, sanitizer, MAX_SHARD_BYTES, expected)
        known = sorted((e for e in entries if e["timestamp"] is not None), key=lambda e: (timestamp_key(e["timestamp"]), e["slug"]))
        unknown = sorted((e for e in entries if e["timestamp"] is None), key=lambda e: e["slug"])
        ordered = [*known, *unknown]
        by_slug = {item[0]: item for item in history}
        intersection = common_intersection(history)
        pairwise = {
            f"{a}__{b}": common_intersection((by_slug[a], by_slug[b]))
            for a, b in combinations((entry["slug"] for entry in ordered), 2)
        }
        manifest = {
            "schema_version": SCHEMA_VERSION, "site_title": "Cra-Bench",
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "mode": mode, "default_run": (known or unknown)[-1]["slug"] if entries else None,
            "runs": ordered, "common_intersection": intersection, "pairwise_intersections": pairwise,
            "sequential_deltas": sequential_deltas(known, intersection),
        }
        manifest_file = "data/manifest.json"
        _write_json(stage, manifest_file, manifest, sanitizer, MAX_MANIFEST_BYTES, expected)
        total_bytes = sum((stage / filename).stat().st_size for filename in expected)
        if total_bytes > MAX_SITE_BYTES:
            raise ValueError(f"Site exceeds its {MAX_SITE_BYTES}-byte total size budget")
        report = check_stage(stage, expected, root, deny)
        _rename_atomic(stage, dest, overwrite)
        return {"out_dir": str(dest), "mode": mode, "runs_count": len(loaded), "files_written": len(expected),
                "total_bytes": total_bytes, "sanitize_report": report, "manifest_path": str(dest / manifest_file)}
    finally:
        if stage.exists():
            shutil.rmtree(stage)
