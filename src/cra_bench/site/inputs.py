"""Locate and verify immutable benchmark inputs."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_PROTECTED = "full_v2_118x10"


@dataclass(frozen=True)
class RunInputSpec:
    source_path_or_id: str | Path
    label: str | None = None
    version: str | None = None
    timestamp: str | None = None
    git_sha: str | None = None


@dataclass
class LoadedRun:
    spec: RunInputSpec
    path: Path
    records: list[dict[str, Any]]
    sha256: str
    manifest: dict[str, Any]
    summary: dict[str, Any]
    batch_meta: dict[str, Any]
    trace_dirs: dict[str, Path]
    verified_files: dict[str, Path] = field(default_factory=dict)

    @property
    def slug(self) -> str:
        return f"run-{self.sha256[:12]}"

    @property
    def source_kind(self) -> str:
        return "published_archive" if self.manifest else "local_batch"

    def reported(self, key: str) -> Any:
        for source in (self.manifest, self.batch_meta):
            value = source.get(key)
            if value is not None:
                return value
        return None


def safe_id(value: Any) -> str:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value) or value.casefold() == _PROTECTED:
        raise ValueError("Invalid or protected benchmark identifier")
    return value


def has_protected_part(path: Path) -> bool:
    return any(part.casefold() == _PROTECTED for part in path.parts)


def _identity(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino


def at_or_under(path: Path, ancestor: Path) -> bool:
    # normcase leaves macOS paths untouched, including on case-insensitive APFS.
    def normalized(p):
        return Path(os.path.normcase(os.path.normpath(p)).casefold())

    if normalized(path).is_relative_to(normalized(ancestor)):
        return True
    try:
        identity = _identity(ancestor)
    except (FileNotFoundError, NotADirectoryError):
        return False
    for candidate in (path, *path.parents):
        try:
            if _identity(candidate) == identity:
                return True
        except (FileNotFoundError, NotADirectoryError):
            continue
    return False


def contained_path(base: Path, relative: str | Path) -> Path:
    rel = Path(relative)
    if rel.is_absolute() or not rel.parts or ".." in rel.parts or has_protected_part(base / rel):
        raise ValueError("Invalid or protected path within a benchmark input")
    path = base
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Symlinks are not allowed within benchmark inputs")
    return path


def _input_path(root: Path, value: str | Path) -> Path:
    raw = str(value)
    p = Path(value)
    if isinstance(value, str) and raw == p.name:
        run_id = safe_id(raw)
        matches = [contained_path(root, Path(folder) / run_id) for folder in ("runs", "results")]
        matches = [path for path in matches if path.is_dir()]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one directory for run ID {run_id!r}; found {len(matches)}")
        return matches[0]
    if p.is_absolute():
        # macOS uses fixed aliases for its temp roots; choose their physical spelling.
        if sys.platform == "darwin" and len(p.parts) > 1 and p.parts[1].casefold() in {"var", "tmp"}:
            p = Path("/private") / p.relative_to("/")
        p = contained_path(Path(p.anchor), Path(*p.parts[1:]))
    else:
        p = contained_path(root, p)
    if not p.is_dir():
        raise ValueError("Explicit benchmark input directory does not exist")
    return p


def _object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return value


def discover_run_inputs(
    repo_root: Path,
    explicit_runs: Iterable[str | Path | RunInputSpec] | None = None,
    overrides: Mapping[str, Mapping[str, str | None] | RunInputSpec] | None = None,
) -> list[RunInputSpec]:
    """Resolve explicit directories/IDs or the published index, applying per-input overrides."""
    root = Path(repo_root).resolve()
    entries = list(explicit_runs or ())
    if not entries:
        index_path = contained_path(root, "results/index.json")
        if not index_path.exists():
            return []
        index = json.loads(index_path.read_bytes())
        if not isinstance(index, list):
            raise ValueError("Published archive index must be a JSON array")
        for entry in index:
            run_id = safe_id(entry["run_id"])
            if entry.get("manifest_path", f"{run_id}/manifest.json") != f"{run_id}/manifest.json":
                raise ValueError("Published archive index has an invalid manifest path")
            source = contained_path(root, f"results/{run_id}/manifest.json")
            if not source.is_file():
                raise ValueError(f"Published archive {run_id!r} is missing its manifest")
            entries.append(source.parent)
    resolved = []
    seen = set()
    for entry in entries:
        spec = entry if isinstance(entry, RunInputSpec) else RunInputSpec(entry)
        path = _input_path(root, spec.source_path_or_id)
        identity = _identity(path)
        if identity in seen:
            raise ValueError("Duplicate benchmark input directory")
        seen.add(identity)
        overrides_by_id = overrides or {}
        keys = (str(spec.source_path_or_id), str(path), path.name)
        override = next((overrides_by_id[k] for k in keys if k in overrides_by_id), {})
        fields = {}
        for field in ("label", "version", "timestamp", "git_sha"):
            value = getattr(override, field) if isinstance(override, RunInputSpec) else override.get(field)
            fields[field] = value if value is not None else getattr(spec, field)
        if fields["timestamp"] is not None and utc_timestamp(fields["timestamp"]) is None:
            raise ValueError("Invalid timestamp override; expected an ISO 8601 date and time")
        resolved.append(RunInputSpec(path, **fields))
    return resolved


def _check_file(base: Path, name: str, sha: str, size: int | None = None) -> Path:
    path = contained_path(base, name)
    if not path.is_file() or (size is not None and path.stat().st_size != size):
        raise ValueError("Published archive artifact is missing or has the wrong size")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if sha != actual:
        raise ValueError("Published archive artifact checksum mismatch")
    return path


def _verify_archive(path: Path, manifest: dict[str, Any]) -> tuple[dict[str, Path], dict[str, Path]]:
    if manifest.get("schema_version") != "cra-bench-archive-v1":
        raise ValueError("Unsupported published archive schema")
    files = manifest.get("files") or {}
    for key, filename in (("leaderboard_json", "leaderboard.json"), ("runs_verified_jsonl_gz", "runs_verified.jsonl.gz")):
        if (files.get(key) or {}).get("path") != filename:
            raise ValueError("Published archive manifest is missing required checksums")
    verified_files = {}
    for file in files.values():
        name = file["path"]
        verified_files[name] = _check_file(path, name, file["sha256"], file.get("size_bytes"))
    if not contained_path(path, "traces").is_dir():
        raise ValueError("Published archive is missing the traces directory")
    trace_dirs = {}
    seen_dirs = set()
    for row in manifest.get("traces", []):
        run_id = safe_id(row["run_id"])
        parts = Path(row["dir"]).parts
        if len(parts) != 2 or parts[0] != "traces" or run_id in trace_dirs:
            raise ValueError("Invalid or duplicate published trace directory")
        safe_id(parts[1])
        directory = contained_path(path, row["dir"])
        identity = _identity(directory)
        if identity in seen_dirs:
            raise ValueError("Duplicate published trace directory")
        seen_dirs.add(identity)
        for key, filename in (("grading_trace", "grading_trace.json.gz"), ("raw_llm_io", "raw_llm_io.jsonl.gz")):
            if row.get(key) != f"traces/{parts[1]}/{filename}":
                raise ValueError("Published trace path does not match its archive directory")
            verified_files[row[key]] = _check_file(path, row[key], row[f"{key}_sha256"])
        trace_dirs[run_id] = directory
    return trace_dirs, verified_files


def load_run_input(spec: RunInputSpec) -> LoadedRun:
    path = Path(spec.source_path_or_id)
    if not path.is_absolute() or has_protected_part(path):
        raise ValueError("Run input must be resolved before loading")
    path = contained_path(Path(path.anchor), Path(*path.parts[1:]))
    manifest_path = contained_path(path, "manifest.json")
    published = manifest_path.exists()
    manifest = _object(manifest_path) if published else {}
    trace_dirs, verified_files = _verify_archive(path, manifest) if published else ({}, {})
    raw_path = verified_files["runs_verified.jsonl.gz"] if published else contained_path(path, "runs_verified.jsonl")
    if not published and not raw_path.is_file():
        raw_path = contained_path(path, "runs_verified.jsonl.gz")
    if not raw_path.is_file():
        raise ValueError("Benchmark input is missing a verified runs file")
    raw = raw_path.read_bytes()
    if raw_path.suffix == ".gz":
        raw = gzip.decompress(raw)
    digest = hashlib.sha256(raw).hexdigest()
    summary_path = verified_files["leaderboard.json"] if published else contained_path(path, "report/summary.json")
    summary = _object(summary_path) if summary_path.is_file() else {}
    if published and (manifest.get("ssot_input_sha256") != digest or summary.get("ssot_input_sha256") != digest):
        raise ValueError("Published archive SSOT checksum mismatch")
    if summary.get("ssot_input_sha256") != digest:
        summary = {}
    batch_meta_path = contained_path(path, "batch_meta.json") if not published else None
    batch_meta = _object(batch_meta_path) if batch_meta_path and batch_meta_path.is_file() else {}
    records = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError("Verified run record must be a JSON object")
        safe_id(record.get("task_id"))
        safe_id(record.get("contender"))
        if record.get("run_id") is not None:
            safe_id(record["run_id"])
        records.append(record)
    if not records:
        raise ValueError("Benchmark input contains no verified run records")
    return LoadedRun(spec, path, records, digest, manifest, summary, batch_meta, trace_dirs, verified_files)


def utc_timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) < 19:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def timestamp_key(value: str | None) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else datetime.max.replace(tzinfo=timezone.utc)
