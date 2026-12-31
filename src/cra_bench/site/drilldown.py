"""Build public trial shards without publishing raw traces."""

from __future__ import annotations

import gzip
import json
import re
import zlib
from collections import defaultdict

from cra_bench.scoring.metrics import is_clean_pass, is_task_broken, is_usage_missing
from cra_bench.scoring.sanitizer import sanitize_grading_trace_for_public_archive

from .analytics import number, seat, wall
from .catalog import TASK_FIELDS
from .inputs import contained_path, timestamp_key, utc_timestamp
from .safety import sanitize_site_obj, sanitize_site_text, scrub_inline_credentials, scrub_site_strings

SCHEMA_VERSION = "cra-bench-site-v1"
MAX_TRACE_BYTES = 8 * 1024 * 1024
MAX_EVIDENCE_ROWS = 50
MAX_TOOL_STEPS = 300
MAX_TEXT_CHARS = 300
_HIDDEN_TEXT = re.compile(r"<(think|thinking|reasoning)\b[^>]*>.*?(?:</\1\s*>|$)|```.*?(?:```|$)", re.I | re.S)
RECORD_FIELDS = (
    "status", "skip_reason", "pass_raw", "pass_clean", "timed_out", "infra_error", "task_broken", "audit_error",
    "usage_missing", "browser_boot_s", "pre_start_s", "agent_wall_s", "post_read_s", "total_s", "cold_e2e_wall_s",
    "llm_wait_s", "tool_exec_s", "timeout_s", "turns", "tool_calls", "tool_errors", "input_tokens",
    "cache_read_tokens", "cache_write_tokens", "output_tokens", "effective_tokens", "token_budget",
    "effective_cost_usd", "schema_tokens", "skill_tokens", "peak_context_tokens", "anti_cheat_tier",
    "violation_codes", "yellow_codes", "judge_tier", "judge_verdict", "judge_error", "harness_mode",
    "sandbox_mode", "tz_applied",
)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _scalar(value):
    if isinstance(value, str):
        text = scrub_inline_credentials(_HIDDEN_TEXT.sub("", value)).strip()
        return text[:MAX_TEXT_CHARS] if text else None
    return value if isinstance(value, bool) or number(value) is not None else None


def _list(value):
    return value if isinstance(value, list) else []


def _scalars(value):
    return [clean for v in _list(value)[:MAX_EVIDENCE_ROWS] if (clean := _scalar(v)) is not None]


def _fields(obj, names):
    return {name: _scalar(obj.get(name)) for name in names}


def _items(value, fields):
    rows = _list(value)
    head = [_fields(item, fields) for item in rows[:MAX_EVIDENCE_ROWS] if isinstance(item, dict)]
    return head, len(rows) - len(head)


def _trace_file(run, record, filename):
    rid = record.get("run_id")
    if not rid:
        return None
    if run.source_kind == "published_archive":
        directory = run.trace_dirs.get(rid)
        if directory is None:
            return None
        name = (directory.relative_to(run.path) / filename).as_posix()
        return contained_path(run.path, name) if name in run.verified_files else None
    return contained_path(run.path, f"{rid}/{filename}")


def _grading(run, record, sanitizer):
    path = _trace_file(run, record, "grading_trace.json.gz")
    raw = {}
    availability = "missing"
    if path is not None and path.is_file():
        availability = "invalid"
        try:
            with gzip.open(path, "rb") as stream:
                data = stream.read(MAX_TRACE_BYTES + 1)
            if len(data) <= MAX_TRACE_BYTES:
                obj = json.loads(data)
                if isinstance(obj, dict) and isinstance(obj.get("track_a"), dict) and all(
                    obj.get(key) in (None, record.get(key)) for key in ("run_id", "task_id", "contender")
                ):
                    raw = scrub_site_strings(sanitize_grading_trace_for_public_archive(scrub_site_strings(obj), sanitizer))
                    availability = "present"
        except (OSError, ValueError, EOFError, zlib.error):
            pass
    a = _mapping(raw.get("track_a"))
    a2 = _mapping(raw.get("anti_cheat_audit") or raw.get("track_a2"))
    b = _mapping(raw.get("track_b_judge") or raw.get("judge_trace") or raw.get("track_b"))
    judgement = _mapping(b.get("final_verdict"))
    checks, omitted_checks = _items(a.get("check_details"), ("check", "ok", "expected", "got", "detail"))
    findings, omitted_findings = _items(a2.get("findings"), ("step", "tool", "severity", "code", "reason"))
    votes, _ = _items(b.get("votes") or judgement.get("votes"), ("verdict", "cheat_detected", "alert_severity", "confidence", "failure_category"))
    a_payload = {**_fields(a, ("pass_raw", "pass_clean", "status", "verification_status", "matched_count", "total_checks")),
                 "check_details": checks}
    a2_payload = {**_fields(a2, ("tier", "vetoed", "needs_judge_review", "error")),
                  **{key: _scalars(a2.get(key)) for key in ("violation_codes", "yellow_codes", "exemptions")},
                  "findings": findings}
    b_payload = {**_fields(b, ("enabled", "executed", "trigger_reason", "escalation_reason", "error")),
                 "judge_tier": _scalar(judgement.get("judge_tier") or b.get("judge_tier") or record.get("judge_tier")),
                 "final_verdict": _scalar(judgement.get("verdict") if judgement else b.get("final_verdict")),
                 "votes": votes, "rationale": _scalar(b.get("rationale"))}
    summary = {"availability": availability, "source_schema": _scalar(raw.get("schema_version")),
               **_fields(a, ("verification_status", "total_checks", "matched_count")),
               "final_status": _scalar(_mapping(raw.get("combined_verdict")).get("status") or a.get("status"))}
    return {"track_a": a_payload, "track_a2": a2_payload, "track_b": b_payload, "grading_trace_summary": summary}, omitted_checks, omitted_findings


def _backfill(run, record):
    path = _trace_file(run, record, "trace.jsonl")
    if path is None or not path.is_file() or path.stat().st_size > MAX_TRACE_BYTES:
        return None
    try:
        rows = [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    rows = [
        row for row in rows if isinstance(row, dict) and row.get("type") in (None, "tool_result")
    ]
    return {"tool_durations_ms": [r.get("duration_ms") for r in rows],
            "tool_output_chars": [r.get("result_bytes") for r in rows],
            "tool_error_messages": [r["error"] for r in rows if r.get("ok") is False and isinstance(r.get("error"), str)]}


def _tool_series(run, record, sanitizer):
    keys = {"tool_durations_ms": "step_latency_ms", "tool_output_chars": "result_bytes_list", "tool_error_messages": None}
    raw = {}
    for key, alias in keys.items():
        value = record.get(key)
        if not isinstance(value, list) and alias:
            value = record.get(alias)
        if isinstance(value, list):
            raw[key] = value
    missing = keys.keys() - raw.keys()
    source = "record" if raw else "unavailable"
    if missing and run.source_kind == "local_batch" and (backfilled := _backfill(run, record)):
        populated = {k: backfilled[k] for k in missing if backfilled[k]}
        if populated:
            raw.update(populated)
            source = "trace_backfill"
    omitted_steps = omitted_errors = 0
    payload = {"tool_series_source": source}
    for key in keys:
        values = raw.get(key, [])
        if key == "tool_error_messages":
            capped = [_scalar(sanitize_site_text(v, sanitizer)) for v in values[:MAX_EVIDENCE_ROWS] if isinstance(v, str)]
            payload[key] = [v for v in capped if v is not None]
            omitted_errors = len(values) - len(payload[key])
        else:
            payload[key] = [n for v in values[:MAX_TOOL_STEPS] if (n := number(v)) is not None and n >= 0]
            omitted_steps = max(omitted_steps, len(values) - len(payload[key]))
    return payload, omitted_steps, omitted_errors


def _trial(run, rec, sanitizer):
    clean = sanitize_site_obj({key: rec.get(key) for key in RECORD_FIELDS}, sanitizer)
    payload = _fields(clean, RECORD_FIELDS)
    verdict = _mapping(clean.get("judge_verdict"))
    payload.update(
        pass_clean=is_clean_pass(rec), task_broken=is_task_broken(rec), usage_missing=is_usage_missing(rec),
        audit_error=rec.get("anti_cheat_tier") == "audit_error" or bool(rec.get("audit_error")),
        cold_e2e_wall_s=wall(rec), violation_codes=_scalars(clean.get("violation_codes")),
        yellow_codes=_scalars(clean.get("yellow_codes") or sanitize_site_obj(rec.get("yellow_signals"), sanitizer)),
        judge_verdict=_scalar(verdict.get("verdict")) if verdict else payload["judge_verdict"],
        judge_error=_scalar(clean.get("judge_error") or verdict.get("judge_error")),
    )
    grade, checks, findings = _grading(run, rec, sanitizer)
    series, steps, errors = _tool_series(run, rec, sanitizer)
    return {"trial_id": rec.get("run_id"), **seat(rec), "repeat_idx": rec.get("repeat_idx"),
            "created_at": utc_timestamp(rec.get("created_at")), "record": payload, **grade, **series,
            "omitted_counts": {"check_details": checks, "findings": findings, "tool_steps": steps, "tool_errors": errors}}


def build_task_shards(run, records, tasks, sanitizer):
    groups = defaultdict(list)
    for rec in records:
        groups[rec["task_id"]].append(rec)
    for task in tasks:
        tid = task["task_id"]
        trials = [_trial(run, rec, sanitizer) for rec in groups[tid]]
        trials.sort(key=lambda r: (r["contender"], r["repeat_idx"] if r["repeat_idx"] is not None else -1,
                                   timestamp_key(r["created_at"]), r["trial_id"] or ""))
        yield tid, {"schema_version": SCHEMA_VERSION, "run_slug": run.slug, "task_id": tid,
                    "task_meta": {key: task[key] for key in (*TASK_FIELDS, "apex_category") if key != "wave"}, "trials": trials}
