"""Offline re-grading engine for persisted Cra Browser Bench runs.

Reloads persisted ``runs_verified.jsonl`` (or ``.jsonl.gz``) together with per-run
``raw_llm_io.jsonl.gz`` / ``trace.jsonl`` and ``grading_trace.json.gz`` files,
re-runs Track A deterministic verification and three-color anti-cheat auditing
(and optionally Track B LLM Judge), writes updated ``runs_verified.jsonl``, and
re-aggregates SSOT reports — without ever launching a browser.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cra_bench.harness.pi_driver import (
    _build_scoring_judge_config,
    _is_judge_required_for_run,
    build_grading_trace,
    write_grading_trace_gz,
)
from cra_bench.models import repo_root_from_file
from cra_bench.scoring.aggregate import write_ssot_reports
from cra_bench.scoring.audit import ThreeColorAuditor, combine_verdict
from cra_bench.scoring.evidence import EvidenceBundler, attach_raw_tool_outputs
from cra_bench.scoring.grader import grade_task
from cra_bench.scoring.llm_judge import (
    HttpPostFn,
    JudgeConfig as ScoringJudgeConfig,
    TieredLLMJudge,
)
from cra_bench.scoring.sanitizer import RuntimeSanitizer
from cra_bench.scoring.verifier import OutcomeStatus, VerificationResult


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
                data = json.load(fh)
        else:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load_task_catalog(repo_root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load TaskSpec dictionaries keyed by task_id from locked and suite manifests."""
    root = (repo_root or repo_root_from_file()).resolve()
    catalog: dict[str, dict[str, Any]] = {}
    locked = root / "suites" / "tasks_locked.json"
    candidates: list[Path] = []
    if locked.is_file():
        candidates.append(locked)
    suites_dir = root / "suites"
    if suites_dir.is_dir():
        for p in sorted(suites_dir.rglob("*.json")):
            if "profiles" in p.parts or p == locked:
                continue
            candidates.append(p)
    for manifest in candidates:
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
        except Exception:
            continue
        items = raw if isinstance(raw, list) else (raw.get("tasks") if isinstance(raw, dict) else None)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and item.get("task_id") and item["task_id"] not in catalog:
                catalog[str(item["task_id"])] = item
    return catalog


def _resolve_run_artifact(
    rec: dict[str, Any],
    batch_dir: Path,
    field_name: str,
    filename: str,
) -> Path | None:
    results_root = batch_dir.parent
    rel_val = rec.get(field_name)
    candidates: list[Path] = []
    if rel_val:
        rel_p = Path(str(rel_val))
        if rel_p.is_absolute():
            candidates.append(rel_p)
        else:
            candidates.append(batch_dir / rel_p)
            candidates.append(results_root / rel_p)
            if len(rel_p.parts) >= 2:
                candidates.append(batch_dir / Path(*rel_p.parts[1:]))

    run_id = str(rec.get("run_id") or "")
    if run_id:
        candidates.append(batch_dir / run_id / filename)

    # Also inspect published archive traces/<slug>/ directories if trace_path points there
    trace_rel = rec.get("trace_path")
    if trace_rel:
        tp = Path(str(trace_rel))
        for base in (batch_dir, results_root):
            p = base / tp
            if p.parent.is_dir():
                candidates.append(p.parent / filename)

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _reconstruct_tool_calls_from_raw_io(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """Reconstruct normalized tool calls and final assistant text from raw records."""
    calls_by_id: dict[str, dict[str, Any]] = {}
    ordered_calls: list[dict[str, Any]] = []
    final_text = ""

    for rec in records:
        rtype = rec.get("type")
        if rtype == "llm_response":
            txt = str(rec.get("text") or "").strip()
            if txt:
                final_text = txt
        elif rtype == "tool_call":
            tc_id = str(rec.get("tool_call_id") or f"tc_{len(ordered_calls) + 1}")
            tname = str(rec.get("tool_name") or "unknown")
            args = rec.get("arguments") if isinstance(rec.get("arguments"), dict) else {}
            code_src = None
            if tname == "bash":
                code_src = str(args.get("command", ""))
            else:
                for k in ("code", "script", "expression", "function"):
                    if k in args:
                        code_src = str(args[k])
                        break
            entry: dict[str, Any] = {
                "step": int(rec.get("seq") or (len(ordered_calls) + 1)),
                "seq": int(rec.get("seq") or (len(ordered_calls) + 1)),
                "tool": tname,
                "tool_name": tname,
                "args": args,
                "args_summary": args,
                "code_source": code_src,
                "ok": False,
                "error": None,
                "duration_ms": 0.0,
            }
            calls_by_id[tc_id] = entry
            ordered_calls.append(entry)
        elif rtype == "tool_result":
            tc_id = str(rec.get("tool_call_id") or "")
            is_err = bool(rec.get("is_error", False))
            dur = float(rec.get("duration_ms") or 0.0)
            entry = calls_by_id.get(tc_id)
            if entry is not None:
                entry["ok"] = not is_err
                entry["duration_ms"] = dur
                if "result_bytes" in rec:
                    entry["result_bytes"] = int(rec["result_bytes"])
                if "result_chars" in rec:
                    entry["result_chars"] = int(rec["result_chars"])
                if is_err:
                    entry["error"] = str(rec.get("content") or "tool error")[:300]

    return ordered_calls, final_text


def _load_tool_calls_and_text(
    rec: dict[str, Any],
    batch_dir: Path,
    grading_trace: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], str]:
    trace_file = _resolve_run_artifact(rec, batch_dir, "trace_path", "trace.jsonl")
    raw_io_file = _resolve_run_artifact(rec, batch_dir, "raw_llm_io_path", "raw_llm_io.jsonl.gz")

    records = _read_jsonl_any(raw_io_file) if raw_io_file is not None else []
    raw_calls, final_text = _reconstruct_tool_calls_from_raw_io(records)

    trace_calls: list[dict[str, Any]] = []
    if trace_file is not None and trace_file.suffix.lower() != ".gz":
        trace_calls = _read_jsonl_any(trace_file)

    tool_calls = attach_raw_tool_outputs(trace_calls or raw_calls, records)
    if not final_text and isinstance(grading_trace, dict):
        if grading_trace.get("final_text"):
            final_text = str(grading_trace["final_text"])
        else:
            fsum = (grading_trace.get("track_a") or {}).get("final_state_summary") or {}
            if isinstance(fsum, dict) and fsum.get("final_assistant_text"):
                final_text = str(fsum["final_assistant_text"])
    return tool_calls, final_text


def _default_regrade_out_dir(batch_dir: Path) -> Path:
    """Create a fresh sibling timestamped output directory so input artifacts stay immutable."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = batch_dir.parent / f"{batch_dir.name}_regraded_{ts}"
    candidate = base
    counter = 2
    while candidate.exists():
        candidate = batch_dir.parent / f"{batch_dir.name}_regraded_{ts}_{counter}"
        counter += 1
    return candidate


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def regrade_batch(
    input_path: Path,
    *,
    out_dir: Path | None = None,
    config: Any = None,
    rerun_judge: bool = False,
    judge_config: ScoringJudgeConfig | None = None,
    judge_http_post: HttpPostFn | None = None,
    repo_root: Path | None = None,
    task_catalog: dict[str, dict[str, Any]] | None = None,
    model_display_name: str | None = None,
    sanitizer: RuntimeSanitizer | None = None,
    max_workers: int = 1,
) -> dict[str, Any]:
    """Offline re-grade all persisted runs in a batch directory or JSONL file.

    Re-runs Track A deterministic checks (when check_spec + state are present),
    three-color anti-cheat auditing, and optionally Track B LLM Judge, then writes
    updated ``runs_verified.jsonl`` and re-aggregates SSOT reports.
    """
    src = Path(input_path).resolve()
    if src.is_dir():
        batch_dir = src
        jsonl_path = batch_dir / "runs_verified.jsonl"
        if not jsonl_path.is_file():
            jsonl_gz = batch_dir / "runs_verified.jsonl.gz"
            if jsonl_gz.is_file():
                jsonl_path = jsonl_gz
            else:
                raise FileNotFoundError(
                    f"No runs_verified.jsonl or runs_verified.jsonl.gz found in {batch_dir}"
                )
    elif src.is_file():
        jsonl_path = src
        batch_dir = src.parent
    else:
        raise FileNotFoundError(f"Regrade input does not exist: {src}")

    if out_dir is None:
        target_dir = _default_regrade_out_dir(batch_dir)
    else:
        target_dir = Path(out_dir).resolve()
        if target_dir == batch_dir:
            raise ValueError(
                f"Refusing to overwrite input batch directory in place ({batch_dir}). "
                "Specify a distinct --out-dir or omit it to use a fresh sibling timestamped directory."
            )
    target_dir.mkdir(parents=True, exist_ok=True)

    root = (repo_root or repo_root_from_file()).resolve()
    catalog = task_catalog if task_catalog is not None else load_task_catalog(root)
    san = sanitizer or RuntimeSanitizer.from_config(config, repo_root=root, run_dir=target_dir)

    resolved_judge_cfg = judge_config
    if rerun_judge and resolved_judge_cfg is None and config is not None:
        resolved_judge_cfg = _build_scoring_judge_config(config)
    if rerun_judge and resolved_judge_cfg is None:
        env_cfg = ScoringJudgeConfig.from_env_and_dict({})
        if env_cfg.tier1.is_configured():
            resolved_judge_cfg = env_cfg

    records = _read_jsonl_any(jsonl_path)
    worker_count = max(1, int(max_workers or 1))

    def _process_one(rec: dict[str, Any]) -> tuple[dict[str, Any], bool, bool, dict[str, Any] | None]:
        auditor = ThreeColorAuditor()
        bundler = EvidenceBundler()
        before_clean = bool(rec.get("pass_clean", False))
        before_tier = str(rec.get("anti_cheat_tier", "green"))
        before_verdict = rec.get("judge_verdict")
        new_rec = dict(rec)
        status = str(new_rec.get("status", "completed"))
        if status in ("skipped", "infra_error"):
            return san.sanitize_obj(new_rec), before_clean, bool(new_rec.get("pass_clean", False)), None

        run_id = str(new_rec.get("run_id") or "")
        batch_id = str(new_rec.get("batch_id") or batch_dir.name)
        task_id = str(new_rec.get("task_id") or "")
        contender = str(new_rec.get("contender") or "")
        disp_model = str(model_display_name or new_rec.get("model_display_name") or "configured-model")
        task_spec = dict(
            catalog.get(task_id)
            or {
                "task_id": task_id,
                "track": new_rec.get("track", "general_web"),
                "grading_mode": new_rec.get("grading_mode", "deterministic"),
            }
        )

        grading_file = _resolve_run_artifact(new_rec, batch_dir, "grading_trace_path", "grading_trace.json.gz")
        raw_io_file = _resolve_run_artifact(new_rec, batch_dir, "raw_llm_io_path", "raw_llm_io.jsonl.gz")
        prev_grading = _read_json_any(grading_file) if grading_file is not None else None

        tool_calls, final_text = _load_tool_calls_and_text(new_rec, batch_dir, prev_grading)

        # Recover persisted deterministic state snapshot & telemetry
        prev_track_a = (prev_grading or {}).get("track_a") or {}
        state_snapshot: dict[str, Any] = {}
        if isinstance(prev_track_a.get("final_state_summary"), dict):
            state_snapshot.update(prev_track_a["final_state_summary"])
        if isinstance((prev_grading or {}).get("state_snapshot"), dict):
            state_snapshot.update(prev_grading["state_snapshot"])
        if final_text and not state_snapshot.get("final_assistant_text"):
            state_snapshot["final_assistant_text"] = final_text

        timed_out = bool(new_rec.get("timed_out", state_snapshot.get("timed_out", False)))
        infra_error = new_rec.get("infra_error") or state_snapshot.get("infra_error")
        state_snapshot["timed_out"] = timed_out
        if infra_error:
            state_snapshot["infra_error"] = infra_error

        # Truly re-evaluate Track A using the single authoritative grade_task() (P0-12)
        ver_result = grade_task(
            task_spec,
            final_text=final_text,
            state_snapshot=state_snapshot,
            trace_events=tool_calls,
        )
        pass_raw = bool(ver_result.passed)
        check_details = list(ver_result.check_details)
        ver_status = ver_result.status
        task_broken = ver_status == OutcomeStatus.TASK_BROKEN
        if ver_status == OutcomeStatus.INFRA_ERROR and infra_error is None:
            infra_error = ver_result.infra_error or "grader_infra_error"

        # Re-run Track A2 Three-Color Anti-Cheat Audit (Fail-Closed on exception!)
        anti_cheat_telemetry = state_snapshot.get("anti_cheat_telemetry")
        if anti_cheat_telemetry is None and isinstance(state_snapshot.get("control_body"), dict):
            anti_cheat_telemetry = state_snapshot["control_body"].get("anti_cheat")
        prev_findings = ((prev_grading or {}).get("anti_cheat_audit") or {}).get("findings") or []
        seatbelt_denials = [
            str(f.get("snippet") or f.get("reason") or "")
            for f in prev_findings
            if isinstance(f, dict) and f.get("code") == "seatbelt_violation" and f.get("tool") == "seatbelt"
        ]

        audit_res = None
        audit_err_str: str | None = None
        try:
            audit_res = auditor.audit(
                tool_calls,
                allowed_capabilities=task_spec.get("allowed_capabilities"),
                telemetry=anti_cheat_telemetry if isinstance(anti_cheat_telemetry, dict) else None,
                seatbelt_denials=seatbelt_denials,
                final_text=final_text,
            )
        except Exception as exc:
            audit_res = None
            audit_err_str = san.sanitize_text(f"{type(exc).__name__}: {exc}")[:400]

        pre_combined = combine_verdict(
            pass_raw=pass_raw,
            audit_res=audit_res,
            audit_error=audit_err_str,
            timed_out=timed_out,
            infra_error=infra_error,
            task_broken=task_broken,
        )

        # Optionally re-run Track B LLM Judge (Fail-Closed!)
        judge_tier = str(new_rec.get("judge_tier", "none"))
        prior_judge_verdict = new_rec.get("judge_verdict")
        if (
            not rerun_judge
            and judge_tier == "none"
            and str(prior_judge_verdict or "").upper() == "CHEAT"
            and audit_res is not None
            and audit_res.tier != "red"
        ):
            prior_judge_verdict = None
        judge_bundle_obj = None
        judge_verdict_obj = None
        judge_err_str: str | None = None

        cfg_judge_mode = (
            str(getattr(resolved_judge_cfg, "judge_mode", "standard"))
            if resolved_judge_cfg is not None
            else (
                str(getattr(getattr(config, "judge", None), "judge_mode", "standard"))
                if config is not None
                else "standard"
            )
        )
        judge_required = _is_judge_required_for_run(
            use_judge=bool(rerun_judge),
            grading_mode=str(task_spec.get("grading_mode", "deterministic")),
            judge_mode=cfg_judge_mode,
            audit_tier=str(pre_combined.anti_cheat_tier),
            needs_judge_review=bool(getattr(audit_res, "needs_judge_review", False)),
        )

        if judge_required and resolved_judge_cfg is None and not task_broken and infra_error is None:
            judge_err_str = "judge_unconfigured"
        elif rerun_judge and resolved_judge_cfg is not None and audit_res is not None and not task_broken and infra_error is None:
            try:
                judge_bundle_obj = bundler.build(
                    run_id=run_id,
                    task_spec=task_spec,
                    tool_calls=tool_calls,
                    track_a_summary={
                        "pass_raw": pass_raw,
                        "pass_clean": pre_combined.pass_clean,
                        "anti_cheat_tier": pre_combined.anti_cheat_tier,
                        "violation_codes": pre_combined.violation_codes,
                        "yellow_signals": pre_combined.yellow_codes,
                        "check_details": check_details,
                    },
                    final_state_evidence={
                        "final_text": final_text[:6000],
                        "control_body": state_snapshot.get("control_body"),
                        "live_check": state_snapshot.get("live_check"),
                        "hybrid_check": state_snapshot.get("hybrid_check"),
                    },
                )
                jv = TieredLLMJudge(
                    resolved_judge_cfg,
                    http_post=judge_http_post,
                    sanitizer=san,
                ).evaluate(
                    run_id=run_id,
                    contender_model=disp_model,
                    task_spec=task_spec,
                    verification=ver_result,
                    audit=audit_res,
                    bundle=judge_bundle_obj,
                    turns=int(new_rec.get("turns") or 0),
                    agent_wall_s=float(new_rec.get("agent_wall_s") or 0.0),
                )
                judge_verdict_obj = jv
                judge_tier = jv.judge_tier
            except Exception as exc:
                judge_err_str = san.sanitize_text(f"{type(exc).__name__}: {exc}")[:400]

        combined = combine_verdict(
            pass_raw=pass_raw,
            audit_res=audit_res,
            audit_error=audit_err_str,
            judge_verdict=judge_verdict_obj if rerun_judge else prior_judge_verdict,
            judge_required=judge_required,
            judge_error=judge_err_str,
            timed_out=timed_out,
            infra_error=infra_error,
            task_broken=task_broken,
        )

        pass_clean = combined.pass_clean
        violation_codes = list(combined.violation_codes)
        yellow_codes = list(combined.yellow_codes)
        judge_verdict = combined.judge_verdict
        if combined.audit_error:
            anti_cheat_tier = "red"
            if "audit_error" not in violation_codes:
                violation_codes.append("audit_error")
            rec_status = "infra_error"
            if infra_error is None:
                infra_error = f"audit_error: {audit_err_str or 'missing_audit_result'}"
        else:
            anti_cheat_tier = combined.anti_cheat_tier
            rec_status = "infra_error" if combined.status == "task_broken" else combined.status
            if combined.status == "task_broken" and infra_error is None:
                infra_error = "task_broken"

        new_rec["status"] = rec_status
        new_rec["infra_error"] = infra_error
        new_rec["pass_raw"] = pass_raw
        new_rec["pass_clean"] = pass_clean
        new_rec["anti_cheat_tier"] = anti_cheat_tier
        new_rec["violation_codes"] = violation_codes
        new_rec["yellow_codes"] = yellow_codes
        new_rec["judge_tier"] = judge_tier
        new_rec["judge_verdict"] = judge_verdict
        if rerun_judge:
            new_rec["judge_alert_severity"] = str(
                getattr(judge_verdict_obj, "alert_severity", "none") or "none"
            )
            new_rec["judge_error"] = judge_err_str
        else:
            new_rec.setdefault("judge_alert_severity", "none")
        new_rec["model_display_name"] = disp_model
        new_rec["task_broken"] = task_broken
        new_rec["audit_error"] = combined.audit_error

        # Persist refreshed sanitized grading_trace.json.gz atomically into target_dir (never input!)
        updated_grading = build_grading_trace(
            run_id=run_id,
            batch_id=batch_id,
            task_id=task_id,
            contender=contender,
            model_display_name=disp_model,
            pass_raw=pass_raw,
            pass_clean=pass_clean,
            status=str(combined.status),
            verification_status=ver_status.value,
            check_details=check_details,
            final_state_summary=state_snapshot,
            audit_result=audit_res,
            judge_enabled=bool(rerun_judge or (prev_grading or {}).get("track_b_judge", {}).get("enabled", False)),
            judge_bundle=judge_bundle_obj if rerun_judge else (prev_grading or {}).get("track_b_judge", {}).get("blind_bundle"),
            judge_verdict_obj=judge_verdict_obj,
            judge_error=judge_err_str,
            final_text=final_text,
            state_snapshot=state_snapshot,
            combined_verdict=combined.to_dict(),
            audit_error=audit_err_str,
            sanitizer=san,
        )
        if not rerun_judge and isinstance(prev_grading, dict) and isinstance(prev_grading.get("track_b_judge"), dict):
            updated_grading["track_b_judge"] = san.sanitize_obj(prev_grading["track_b_judge"])
            updated_grading["judge_trace"] = updated_grading["track_b_judge"]

        if run_id:
            grading_out = target_dir / run_id / "grading_trace.json.gz"
            write_grading_trace_gz(grading_out, updated_grading, sanitizer=san)
            new_rec["grading_trace_path"] = f"{target_dir.name}/{run_id}/grading_trace.json.gz"
            if raw_io_file is not None and raw_io_file.is_file():
                raw_io_out = target_dir / run_id / "raw_llm_io.jsonl.gz"
                raw_io_out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(raw_io_file, raw_io_out)
                new_rec["raw_llm_io_path"] = f"{target_dir.name}/{run_id}/raw_llm_io.jsonl.gz"

        diff_item: dict[str, Any] | None = None
        if (
            pass_clean != before_clean
            or anti_cheat_tier != before_tier
            or judge_verdict != before_verdict
        ):
            diff_item = {
                "run_id": run_id,
                "task_id": task_id,
                "contender": contender,
                "pass_clean": {"before": before_clean, "after": pass_clean},
                "anti_cheat_tier": {"before": before_tier, "after": anti_cheat_tier},
                "judge_verdict": {"before": before_verdict, "after": judge_verdict},
            }
        return san.sanitize_obj(new_rec), before_clean, pass_clean, diff_item

    if worker_count == 1:
        processed = [_process_one(rec) for rec in records]
    else:
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            processed = list(pool.map(_process_one, records))

    updated_records: list[dict[str, Any]] = []
    diffs: list[dict[str, Any]] = []
    pass_clean_before = 0
    pass_clean_after = 0
    for sanitized_rec, before_clean, after_clean, diff_item in processed:
        if before_clean:
            pass_clean_before += 1
        if after_clean:
            pass_clean_after += 1
        if diff_item is not None:
            diffs.append(diff_item)
        updated_records.append(sanitized_rec)

    records_out_path = target_dir / "runs_verified.jsonl"
    _write_text_atomic(
        records_out_path,
        "\n".join(json.dumps(r, ensure_ascii=False) for r in updated_records)
        + ("\n" if updated_records else ""),
    )

    report_dir = target_dir / "report"
    write_ssot_reports(
        records_out_path,
        report_dir,
        model_display_name=model_display_name,
    )

    return {
        "input_path": str(jsonl_path),
        "out_dir": str(target_dir),
        "records_path": str(records_out_path),
        "report_dir": str(report_dir),
        "total_runs": len(updated_records),
        "changed_count": len(diffs),
        "pass_clean_before": pass_clean_before,
        "pass_clean_after": pass_clean_after,
        "rerun_judge": bool(rerun_judge),
        "diffs": diffs,
    }
