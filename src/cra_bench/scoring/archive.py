"""Committable public archive publisher (`cra-bench publish-run`).

Copies and deeply re-sanitizes run outputs into a deterministic, committable
``results/<run_id>/`` layout suitable for downstream analytics and static
showcase rendering:

  results/
    index.json
    <run_id>/
      manifest.json
      leaderboard.json
      leaderboard.md
      runs_verified.jsonl.gz
      traces/
        <task_id>__<contender>__<short_id>/
          raw_llm_io.jsonl.gz
          grading_trace.json.gz

Before finalizing, automatically runs ``scripts/check-sanitize.py`` (including
transparent ``.gz`` inspection) against ``results/<run_id>/``. Any finding
aborts publication and cleans up the staged output directory.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from cra_bench.harness.contenders import list_main_contenders
from cra_bench.models import repo_root_from_file, utc_now_iso
from cra_bench.scoring.aggregate import (
    aggregate_runs,
    render_markdown_report,
    sanitize_model_display_name,
)
from cra_bench.scoring.sanitizer import (
    RuntimeSanitizer,
    sanitize_for_public_archive,
    sanitize_grading_trace_for_public_archive,
)


class ArchiveIntegrityError(RuntimeError):
    """Raised when required raw run artifacts are missing, corrupt, or fabricated."""


class PublishGateError(RuntimeError):
    """Raised when a mandatory publish gate blocks archive publication."""


class SanitizeGateError(PublishGateError):
    """Raised when check-sanitize.py detects any leak, skip, or error in a staged archive."""


_BLOCKING_JUDGE_VERDICTS: frozenset[str] = frozenset({"DISPUTED", "BAD_TASK", "JUDGE_ERROR"})
_STRICT_MATRIX_PROFILES: frozenset[str] = frozenset({"release", "core", "local"})


def _validate_profile_matrix_completeness(
    records: list[dict[str, Any]],
    *,
    profile: str,
    repo_root: Path,
    release_gate: bool,
    allow_partial: bool,
) -> None:
    """Validate task/contender matrix completeness against suites/profiles/<profile>.json."""
    profile_norm = (profile or "").strip().lower()
    if allow_partial or not profile_norm:
        return
    if profile_norm not in _STRICT_MATRIX_PROFILES and not release_gate:
        return

    profile_path = repo_root / "suites" / "profiles" / f"{profile_norm}.json"
    if not profile_path.is_file():
        return
    profile_doc = json.loads(profile_path.read_text(encoding="utf-8"))
    expected_tasks = {str(t) for t in (profile_doc.get("task_ids") or []) if str(t).strip()}
    expected_contenders = {c.id for c in list_main_contenders()}
    if not expected_tasks or not expected_contenders:
        return

    non_skipped = [r for r in records if str(r.get("status") or "").strip().lower() != "skipped"]
    observed_tasks = {str(r.get("task_id") or "") for r in non_skipped if r.get("task_id")}
    observed_contenders = {str(r.get("contender") or "") for r in non_skipped if r.get("contender")}
    observed_pairs = {
        (str(r.get("task_id") or ""), str(r.get("contender") or ""))
        for r in non_skipped
        if r.get("task_id") and r.get("contender")
    }

    missing_tasks = sorted(expected_tasks - observed_tasks)
    missing_contenders = sorted(expected_contenders - observed_contenders)
    missing_cells = [
        (t, c)
        for t in sorted(expected_tasks)
        for c in sorted(expected_contenders)
        if (t, c) not in observed_pairs
    ]
    if missing_tasks or missing_contenders or missing_cells:
        raise PublishGateError(
            f"Publish blocked: incomplete matrix for profile '{profile_norm}' "
            f"(missing_tasks={len(missing_tasks)}, missing_contenders={len(missing_contenders)}, "
            f"missing_cells={len(missing_cells)}). Pass allow_partial=True (--allow-partial) to override."
        )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug_token(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    return cleaned.strip("._-") or "unknown"


def _make_trace_slug(rec: dict[str, Any], used: set[str]) -> str:
    task_tok = _slug_token(str(rec.get("task_id") or "task"))
    cont_tok = _slug_token(str(rec.get("contender") or "contender"))
    run_id = str(rec.get("run_id") or f"{task_tok}-{cont_tok}")
    # Extract concise unique short_id (suffix of run_id or sha256 prefix)
    tail = run_id.rsplit("-", 1)[-1] if "-" in run_id else run_id
    if 4 <= len(tail) <= 10 and re.fullmatch(r"[A-Za-z0-9]+", tail):
        short_id = tail
    else:
        short_id = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:8]

    base = f"{task_tok}__{cont_tok}__{short_id}"
    candidate = base
    counter = 2
    while candidate in used:
        candidate = f"{base}_{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def _read_jsonl_any(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".gz":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        obj = json.loads(s)
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _read_json_any(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        if path.suffix.lower() == ".gz":
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                obj = json.load(fh)
        else:
            obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _write_jsonl_gz(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else "")
    with gzip.open(path, "wb", compresslevel=6) as gz:
        gz.write(text.encode("utf-8"))


def _write_json_gz(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    with gzip.open(path, "wb", compresslevel=6) as gz:
        gz.write(text.encode("utf-8"))


def _resolve_source_file(rec: dict[str, Any], src_batch: Path, field_name: str, filename: str) -> Path | None:
    runs_parent = src_batch.parent
    cands: list[Path] = []
    rel_val = rec.get(field_name)
    if rel_val:
        rp = Path(str(rel_val))
        if rp.is_absolute():
            cands.append(rp)
        else:
            cands.append(src_batch / rp)
            cands.append(runs_parent / rp)
            if len(rp.parts) >= 2:
                cands.append(src_batch / Path(*rp.parts[1:]))
    run_id = str(rec.get("run_id") or "")
    if run_id:
        cands.append(src_batch / run_id / filename)
    for c in cands:
        if c.is_file():
            return c
    return None


def _validate_raw_io_integrity(run_id: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ArchiveIntegrityError(f"Run '{run_id}' has empty raw_llm_io.jsonl.gz; refusing to publish.")
    for row in rows:
        if row.get("synthesized_from_trace") is True:
            raise ArchiveIntegrityError(
                f"Run '{run_id}' raw_llm_io.jsonl.gz contains synthesized_from_trace marker; refusing to publish."
            )
        params = row.get("params")
        if isinstance(params, dict) and params.get("reconstructed") is True:
            raise ArchiveIntegrityError(
                f"Run '{run_id}' raw_llm_io.jsonl.gz contains reconstructed llm_request; refusing to publish."
            )


def _validate_grading_trace_integrity(run_id: str, obj: dict[str, Any] | None) -> dict[str, Any]:
    if obj is None or not isinstance(obj, dict):
        raise ArchiveIntegrityError(
            f"Run '{run_id}' has missing or unreadable grading_trace.json.gz; refusing to publish."
        )
    if obj.get("synthesized_from_record") is True:
        raise ArchiveIntegrityError(
            f"Run '{run_id}' grading_trace.json.gz contains synthesized_from_record marker; refusing to publish."
        )
    return obj


def _find_blocking_judge_runs(records: list[dict[str, Any]]) -> list[str]:
    blocked: list[str] = []
    for rec in records:
        verdict = str(rec.get("judge_verdict") or "").strip().upper()
        if verdict in _BLOCKING_JUDGE_VERDICTS or verdict.startswith("JUDGE_ERROR"):
            rid = str(rec.get("run_id") or rec.get("task_id") or "unknown")
            blocked.append(f"{rid} ({verdict})")
    return blocked


def _resolve_judge_calibrated(
    *,
    explicit: bool | None,
    calibration_report_path: Path | None,
    summary: dict[str, Any],
) -> bool:
    if explicit is not None:
        return bool(explicit)
    if calibration_report_path is not None and calibration_report_path.is_file():
        try:
            cal = json.loads(calibration_report_path.read_text(encoding="utf-8"))
            gates = cal.get("gates") if isinstance(cal, dict) else None
            if isinstance(gates, dict) and gates.get("passed") is True:
                return True
        except Exception:
            return False
    if "judge_calibrated" in summary:
        return bool(summary["judge_calibrated"])
    return False


def _extract_headline_metrics(summary: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [r for r in records if str(r.get("status", "")) not in ("skipped", "infra_error")]
    passed = sum(1 for r in valid if bool(r.get("pass_clean", False)))
    t1_rows = (summary.get("track1_general_web") or {}).get("rows") or []
    t2_rows = (summary.get("track2_devtools_debug") or {}).get("rows") or []

    def _compact_row(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "contender": row.get("contender"),
            "execution_mode": row.get("execution_mode"),
            "pass_rate": row.get("pass_rate"),
            "pass_clean_count": row.get("pass_clean_count"),
            "valid_total": row.get("valid_total"),
            "capped_time_per_pass_s": row.get("capped_time_per_pass_s"),
            "capped_tokens_per_pass": row.get("capped_tokens_per_pass"),
            "timeouts": row.get("timeouts", 0),
            "violations": row.get("violations", 0),
        }

    return {
        "overall_clean_pass_rate": round(passed / len(valid), 4) if valid else 0.0,
        "overall_passed_clean": passed,
        "overall_valid_runs": len(valid),
        "p0_circuit_open": bool((summary.get("p0_circuit_breaker") or {}).get("circuit_open", False)),
        "track1_top": [_compact_row(r) for r in t1_rows[:10]],
        "track2_top": [_compact_row(r) for r in t2_rows[:10]],
    }


def run_sanitize_check(
    target_path: Path,
    *,
    repo_root: Path | None = None,
    extra_deny_file: Path | None = None,
    no_runtime_probe: bool = False,
    checker_path: Path | None = None,
) -> tuple[int, dict[str, Any], str]:
    """Execute scripts/check-sanitize.py (including .gz scanning) on target_path."""
    root = (repo_root or repo_root_from_file()).resolve()
    checker = checker_path.resolve() if checker_path is not None else root / "scripts" / "check-sanitize.py"
    if not checker.is_file():
        raise FileNotFoundError(f"Sanitize checker script not found at {checker}")

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        report_path = Path(tmp.name)
    try:
        cmd = [
            sys.executable,
            str(checker),
            "--root",
            str(target_path),
            "--json-report",
            str(report_path),
        ]
        if extra_deny_file is not None:
            cmd.extend(["--extra-deny-file", str(extra_deny_file)])
        if no_runtime_probe:
            cmd.append("--no-runtime-probe")
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        data: dict[str, Any] = {}
        if report_path.is_file() and report_path.stat().st_size > 0:
            data = json.loads(report_path.read_text(encoding="utf-8"))
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode, data, out
    finally:
        if report_path.exists():
            report_path.unlink()


def publish_run(
    runs_dir: Path,
    results_root: Path,
    run_id: str,
    *,
    config: Any = None,
    profile: str = "",
    extra_deny_file: Path | None = None,
    repo_root: Path | None = None,
    sanitizer: RuntimeSanitizer | None = None,
    no_runtime_probe: bool = False,
    release_gate: bool = False,
    allow_partial: bool = False,
    judge_calibrated: bool | None = None,
    calibration_report_path: Path | None = None,
) -> dict[str, Any]:
    """Publish a deeply sanitized, committable benchmark archive under results/<run_id>/.

    Enforces strict integrity and publish gates:
    - Never fabricates or reconstructs missing raw_llm_io.jsonl.gz / grading_trace.json.gz.
    - Blocks on open P0 circuit breaker or unresolved DISPUTED / BAD_TASK / JUDGE_ERROR runs.
    - Blocks on any sanitize gate finding, skipped file, or file error.
    - With ``release_gate=True``, additionally requires ``judge_calibrated == True``.
    """
    safe_run_id = _slug_token(run_id)
    src_base = Path(runs_dir).resolve()
    if (src_base / "runs_verified.jsonl").is_file() or (src_base / "runs_verified.jsonl.gz").is_file():
        src_batch = src_base
    elif (src_base / run_id / "runs_verified.jsonl").is_file() or (src_base / run_id / "runs_verified.jsonl.gz").is_file():
        src_batch = src_base / run_id
    else:
        raise FileNotFoundError(
            f"Could not locate runs_verified.jsonl under {src_base} or {src_base / run_id}"
        )

    src_jsonl = src_batch / "runs_verified.jsonl"
    if not src_jsonl.is_file():
        src_jsonl = src_batch / "runs_verified.jsonl.gz"

    root = (repo_root or repo_root_from_file()).resolve()
    res_root = Path(results_root).resolve()
    res_root.mkdir(parents=True, exist_ok=True)
    dest_dir = res_root / safe_run_id

    san = sanitizer or RuntimeSanitizer.from_config(
        config,
        repo_root=root,
        run_dir=src_batch,
    )

    raw_records = _read_jsonl_any(src_jsonl)
    if not raw_records:
        raise ValueError(f"No run records found in {src_jsonl}")

    # Hard publish gate: matrix completeness against profile JSON (unless --allow-partial)
    _validate_profile_matrix_completeness(
        raw_records,
        profile=profile,
        repo_root=root,
        release_gate=release_gate,
        allow_partial=allow_partial,
    )

    # Hard publish gate: unresolved Judge errors / disputes / bad tasks
    blocking_judge = _find_blocking_judge_runs(raw_records)
    if blocking_judge:
        raise PublishGateError(
            "Publish blocked: unresolved Judge verdict(s) found: "
            + ", ".join(blocking_judge[:10])
        )

    # Stage inside a temporary sibling directory so dest_dir is atomic & clean on error
    stage_dir = Path(tempfile.mkdtemp(prefix=f".stage_{safe_run_id}_", dir=str(res_root)))
    index_path = res_root / "index.json"
    prior_index_bytes = index_path.read_bytes() if index_path.is_file() else None
    tmp_index_path = res_root / f".index_{safe_run_id}_{os.getpid()}.json"
    backup_dir: Path | None = None

    try:
        traces_root = stage_dir / "traces"
        traces_root.mkdir(parents=True, exist_ok=True)

        sanitized_records: list[dict[str, Any]] = []
        trace_entries: list[dict[str, Any]] = []
        used_slugs: set[str] = set()

        for rec in raw_records:
            clean_rec = san.sanitize_obj(dict(rec))
            rec_status = str(clean_rec.get("status") or "completed").strip().lower()
            rec_run_id = str(clean_rec.get("run_id") or "")

            if rec_status == "skipped":
                sanitized_records.append(clean_rec)
                continue

            slug = _make_trace_slug(clean_rec, used_slugs)
            t_dir = traces_root / slug
            t_dir.mkdir(parents=True, exist_ok=True)

            # 1. Require genuine raw_llm_io.jsonl.gz (NEVER fabricate or synthesize!)
            src_raw_io = _resolve_source_file(rec, src_batch, "raw_llm_io_path", "raw_llm_io.jsonl.gz")
            if src_raw_io is None:
                raise ArchiveIntegrityError(
                    f"Missing required raw_llm_io.jsonl.gz for run '{rec_run_id}'; "
                    "publish-run refuses to fabricate missing raw logs."
                )
            try:
                raw_io_source_rows = _read_jsonl_any(src_raw_io)
            except Exception as exc:
                raise ArchiveIntegrityError(
                    f"Failed to read raw_llm_io.jsonl.gz for run '{rec_run_id}': {exc}"
                ) from exc
            _validate_raw_io_integrity(rec_run_id, raw_io_source_rows)
            raw_io_rows = sanitize_for_public_archive(raw_io_source_rows, san)
            dst_raw_io = t_dir / "raw_llm_io.jsonl.gz"
            _write_jsonl_gz(dst_raw_io, raw_io_rows)

            # 2. Require genuine grading_trace.json.gz (NEVER fabricate or synthesize!)
            src_grading = _resolve_source_file(rec, src_batch, "grading_trace_path", "grading_trace.json.gz")
            if src_grading is None:
                raise ArchiveIntegrityError(
                    f"Missing required grading_trace.json.gz for run '{rec_run_id}'; "
                    "publish-run refuses to fabricate missing grading traces."
                )
            grading_obj = _validate_grading_trace_integrity(rec_run_id, _read_json_any(src_grading))
            clean_grading = sanitize_grading_trace_for_public_archive(grading_obj, san)
            dst_grading = t_dir / "grading_trace.json.gz"
            _write_json_gz(dst_grading, clean_grading)

            rel_raw_io = f"traces/{slug}/raw_llm_io.jsonl.gz"
            rel_grading = f"traces/{slug}/grading_trace.json.gz"
            clean_rec["trace_path"] = rel_raw_io
            clean_rec["raw_llm_io_path"] = rel_raw_io
            clean_rec["grading_trace_path"] = rel_grading
            sanitized_records.append(clean_rec)

            trace_entries.append(
                {
                    "run_id": rec_run_id,
                    "task_id": str(clean_rec.get("task_id") or ""),
                    "contender": str(clean_rec.get("contender") or ""),
                    "dir": f"traces/{slug}",
                    "raw_llm_io": rel_raw_io,
                    "grading_trace": rel_grading,
                    "raw_llm_io_sha256": _sha256_file(dst_raw_io),
                    "grading_trace_sha256": _sha256_file(dst_grading),
                }
            )

        # Write runs_verified.jsonl.gz and compute SSOT sha256 on canonical uncompressed JSONL bytes
        canonical_jsonl_bytes = (
            "\n".join(json.dumps(r, ensure_ascii=False) for r in sanitized_records) + "\n"
        ).encode("utf-8")
        ssot_sha256 = hashlib.sha256(canonical_jsonl_bytes).hexdigest()
        runs_gz_path = stage_dir / "runs_verified.jsonl.gz"
        with gzip.open(runs_gz_path, "wb", compresslevel=6) as gz:
            gz.write(canonical_jsonl_bytes)

        # Aggregate SSOT leaderboard.json & leaderboard.md strictly from sanitized records
        cfg_model_name = None
        if config is not None:
            llm_obj = getattr(config, "llm", None)
            if llm_obj is not None:
                cfg_model_name = getattr(llm_obj, "model_display_name", None)
        summary = aggregate_runs(
            sanitized_records,
            ssot_input_sha256=ssot_sha256,
            model_display_name=cfg_model_name,
        )
        summary = san.sanitize_obj(summary)

        # Hard publish gate: P0 circuit breaker
        p0_info = summary.get("p0_circuit_breaker") or {}
        if bool(p0_info.get("circuit_open", False)):
            alerts = p0_info.get("alerts") or []
            reasons = "; ".join(str(a.get("reason") or a.get("code") or "P0 alert") for a in alerts[:5])
            raise PublishGateError(
                f"Publish blocked: P0 circuit breaker is open ({reasons or 'BAD_TASK_ALERT'})."
            )

        # Hard release gate: require judge_calibrated == True when --release-gate is set
        resolved_judge_calibrated = _resolve_judge_calibrated(
            explicit=judge_calibrated,
            calibration_report_path=calibration_report_path,
            summary=summary,
        )
        if release_gate and not resolved_judge_calibrated:
            raise PublishGateError(
                "Publish blocked by --release-gate: judge_calibrated is False. "
                "Run `cra-bench calibrate-judge` and pass a passing calibration report."
            )

        md_report = san.sanitize_text(render_markdown_report(summary))

        lb_json_path = stage_dir / "leaderboard.json"
        lb_md_path = stage_dir / "leaderboard.md"
        lb_json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lb_md_path.write_text(md_report, encoding="utf-8")

        created_at = utc_now_iso()
        model_display = sanitize_model_display_name(summary.get("model_display_name"))
        contenders = sorted({str(r.get("contender") or "") for r in sanitized_records if r.get("contender")})
        tasks = sorted({str(r.get("task_id") or "") for r in sanitized_records if r.get("task_id")})
        tracks = sorted({str(r.get("track") or "") for r in sanitized_records if r.get("track")})
        harness_modes = sorted({str(r.get("harness_mode") or "") for r in sanitized_records if r.get("harness_mode")})
        headline_metrics = _extract_headline_metrics(summary, sanitized_records)

        manifest: dict[str, Any] = san.sanitize_obj(
            {
                "schema_version": "cra-bench-archive-v1",
                "run_id": safe_run_id,
                "created_at": created_at,
                "profile": profile or "custom",
                "model_display_name": model_display,
                "harness_modes": harness_modes,
                "tracks": tracks,
                "judge_calibrated": resolved_judge_calibrated,
                "release_gate_passed": bool(release_gate and resolved_judge_calibrated),
                "versions": {
                    "archive_schema": "cra-bench-archive-v1",
                    "ssot_schema": summary.get("schema_version", "ssot-v1.0"),
                    "pricing_version": (summary.get("fingerprints") or {}).get("pricing_version", ""),
                    "judge_prompt_sha256": (summary.get("fingerprints") or {}).get("judge_prompt_sha256", ""),
                },
                "ssot_input_sha256": ssot_sha256,
                "counts": {
                    "total_runs": len(sanitized_records),
                    "contender_count": len(contenders),
                    "task_count": len(tasks),
                    "trace_count": len(trace_entries),
                },
                "contenders": contenders,
                "tasks": tasks,
                "headline_metrics": headline_metrics,
                "files": {
                    "leaderboard_json": {
                        "path": "leaderboard.json",
                        "sha256": _sha256_file(lb_json_path),
                        "size_bytes": lb_json_path.stat().st_size,
                    },
                    "leaderboard_md": {
                        "path": "leaderboard.md",
                        "sha256": _sha256_file(lb_md_path),
                        "size_bytes": lb_md_path.stat().st_size,
                    },
                    "runs_verified_jsonl_gz": {
                        "path": "runs_verified.jsonl.gz",
                        "sha256": _sha256_file(runs_gz_path),
                        "size_bytes": runs_gz_path.stat().st_size,
                    },
                },
                "traces": trace_entries,
            }
        )
        manifest_path = stage_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # Mandatory pre-publish sanitize gate (streaming .gz inspection; 0 skips/errors/findings required!)
        rc, report_data, output = run_sanitize_check(
            stage_dir,
            repo_root=root,
            extra_deny_file=extra_deny_file,
            no_runtime_probe=no_runtime_probe,
        )
        finding_cnt = int(report_data.get("finding_count", 0) or 0)
        skipped_cnt = int(report_data.get("skipped_files", 0) or 0)
        error_cnt = int(report_data.get("error_files", 0) or 0)
        if rc != 0 or finding_cnt > 0 or skipped_cnt > 0 or error_cnt > 0:
            raise SanitizeGateError(
                f"Sanitize gate failed for staged archive '{safe_run_id}' "
                f"(rc={rc}, findings={finding_cnt}, skipped={skipped_cnt}, errors={error_cnt}): {output}"
            )

        # Prepare & sanitize-validate updated results/index.json BEFORE touching dest_dir (P1-L)
        existing_index: list[dict[str, Any]] = []
        if prior_index_bytes is not None:
            try:
                loaded = json.loads(prior_index_bytes.decode("utf-8"))
                if isinstance(loaded, list):
                    existing_index = [item for item in loaded if isinstance(item, dict)]
            except Exception:
                existing_index = []

        index_entry = san.sanitize_obj(
            {
                "run_id": safe_run_id,
                "created_at": created_at,
                "profile": profile or "custom",
                "model_display_name": model_display,
                "judge_calibrated": resolved_judge_calibrated,
                "contender_count": len(contenders),
                "task_count": len(tasks),
                "headline_metrics": headline_metrics,
                "manifest_path": f"{safe_run_id}/manifest.json",
            }
        )
        filtered = [item for item in existing_index if item.get("run_id") != safe_run_id]
        filtered.append(index_entry)
        filtered.sort(key=lambda item: (str(item.get("created_at") or ""), str(item.get("run_id") or "")), reverse=True)
        tmp_index_path.write_text(json.dumps(filtered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        idx_rc, idx_report, idx_out = run_sanitize_check(
            tmp_index_path,
            repo_root=root,
            extra_deny_file=extra_deny_file,
            no_runtime_probe=no_runtime_probe,
        )
        if (
            idx_rc != 0
            or int(idx_report.get("finding_count", 0) or 0) > 0
            or int(idx_report.get("skipped_files", 0) or 0) > 0
            or int(idx_report.get("error_files", 0) or 0) > 0
        ):
            raise SanitizeGateError(
                f"Sanitize gate failed for results/index.json "
                f"(findings={idx_report.get('finding_count', 'unknown')}): {idx_out}"
            )

        # Promote staged archive & atomically replace index.json; only drop backup afterwards
        if dest_dir.exists():
            backup_dir = res_root / f".backup_{safe_run_id}_{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            dest_dir.rename(backup_dir)
        stage_dir.rename(dest_dir)
        os.replace(tmp_index_path, index_path)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
            backup_dir = None

        return {
            "published": True,
            "run_id": safe_run_id,
            "archive_dir": str(dest_dir),
            "index_path": str(index_path),
            "manifest_path": str(dest_dir / "manifest.json"),
            "judge_calibrated": resolved_judge_calibrated,
            "release_gate": bool(release_gate),
            "total_runs": len(sanitized_records),
            "trace_count": len(trace_entries),
            "sanitize_scanned_files": report_data.get("scanned_files", 0),
            "sanitize_skipped_files": skipped_cnt,
            "sanitize_error_files": error_cnt,
            "sanitize_finding_count": finding_cnt,
        }
    except Exception:
        tmp_index_path.unlink(missing_ok=True)
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        if backup_dir is not None and backup_dir.exists():
            if dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            backup_dir.rename(dest_dir)
        if prior_index_bytes is not None:
            index_path.write_bytes(prior_index_bytes)
        elif index_path.exists() and not any(res_root.glob("*/manifest.json")):
            index_path.unlink(missing_ok=True)
        raise
