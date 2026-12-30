"""SSOT single-source-of-truth aggregator & dual-track Markdown / HTML / JSON renderer.

SSOT Iron Law:
- Every Markdown, HTML, and JSON leaderboard artifact is derived deterministically in one
  direction from a single ``runs_verified.jsonl`` file, stamped with ``ssot_input_sha256``.
- Automatically splits:
  1. Track 1 (``general_web``): Main seats only, partitioned into ``os_core_5`` and
     ``local_ext_2``, with explicit ``[MCP Native Image Block]`` / ``[CLI Image Read +1 Turn]`` protocol badges.
  2. Track 2 (``devtools_debug``): Dedicated debugging track; contenders without native debug
     primitives are clearly marked ``N/A (no native debugging primitives)``.
  3. Ablation table (``ablation``): Compares ``seat_type == "ablation"`` variants alongside
     baseline.
  4. Secondary 4-group diagnostic panels + P0 Circuit Breaker banner.
- Display-name sanitization: renders ONLY configured ``model_display_name`` (e.g.
  ``deepseek-v3-example``), stripping any URLs, gateways, paths, or private strings.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any

from cra_bench.scoring.llm_judge import JUDGE_PROMPT_SHA256, P0CircuitBreaker
from cra_bench.scoring.metrics import (
    PricingTable,
    compute_diagnostics_panels,
    compute_leaderboard_metrics,
    resolve_execution_mode,
)


OS_CORE_5_ORDER: tuple[str, ...] = (
    "cra_mcp_std",
    "playwright_mcp_std",
    "chrome_devtools_mcp_std",
    "browser_use_mcp_repl",
    "agent_browser_std",
)
LOCAL_EXT_2_ORDER: tuple[str, ...] = ("ardia_repl", "egolite_repl")
TRACK2_NATIVE_DEBUG_CONTENDERS: frozenset[str] = frozenset(
    {
        "cra_mcp_std",
        "cra_mcp_repl",
        "cra_cli_std",
        "cra_cli_repl",
        "playwright_mcp_std",
        "chrome_devtools_mcp_std",
    }
)

_URL_ORIGIN_PREFIX_RE = re.compile(r"https?://[^/\s]+(?:/v\d+)?/", re.IGNORECASE)
_UNSAFE_DISPLAY_RE = re.compile(
    r"(?:"
    r"https?://\S+"
    r"|/Users/[A-Za-z0-9._-]+"
    r"|/home/[A-Za-z0-9._-]+"
    r"|sk-[A-Za-z0-9_-]{12,}"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"
    r"|\blocalhost:\d+\b"
    r")",
    re.IGNORECASE,
)


def sanitize_model_display_name(raw_name: str | None, fallback: str = "configured-model") -> str:
    """Guarantee reports display only clean configured model names, never URLs or routes."""
    if not raw_name:
        return fallback
    cleaned = _URL_ORIGIN_PREFIX_RE.sub("", str(raw_name))
    cleaned = _UNSAFE_DISPLAY_RE.sub("", cleaned).strip()
    # Strip internal routing prefixes like "provider/route/" if accidentally passed
    if "/" in cleaned and not cleaned.startswith("["):
        cleaned = cleaned.split("/")[-1].strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or fallback


def _hydrate_records_from_traces(
    records: list[dict[str, Any]],
    runs_verified_jsonl: Path,
) -> list[dict[str, Any]]:
    """Backfill missing per-step durations/result_bytes/errors from sibling trace.jsonl files.

    Preserves full backwards compatibility with legacy ``runs_verified.jsonl`` files while
    preferring native ``RunRecord`` fields whenever already populated.
    """
    batch_dir = runs_verified_jsonl.resolve().parent
    results_root = batch_dir.parent
    hydrated: list[dict[str, Any]] = []

    for rec in records:
        has_out = bool(
            rec.get("tool_output_chars")
            or rec.get("result_bytes_list")
            or rec.get("result_bytes_p50")
            or rec.get("tool_output_chars_p50")
        )
        has_dur = bool(
            rec.get("tool_durations_ms")
            or rec.get("step_latency_ms")
            or rec.get("step_latency_p50_ms")
            or rec.get("tool_duration_ms_p50")
        )
        has_errs = bool(rec.get("tool_error_messages") or (rec.get("cra_diagnostics") or {}).get("error_reason_buckets"))
        trace_rel = rec.get("trace_path")

        if (has_out and has_dur and has_errs) or not trace_rel:
            hydrated.append(rec)
            continue

        rel_p = Path(str(trace_rel))
        candidates = [results_root / rel_p, batch_dir / rel_p]
        if len(rel_p.parts) >= 2:
            candidates.append(batch_dir / Path(*rel_p.parts[1:]))
        trace_file = next((p for p in candidates if p.is_file()), None)
        if trace_file is None:
            hydrated.append(rec)
            continue

        durs: list[float] = []
        rbytes: list[int] = []
        err_msgs: list[str] = []
        try:
            for line in trace_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                if isinstance(ev.get("duration_ms"), (int, float)) and float(ev["duration_ms"]) >= 0:
                    durs.append(float(ev["duration_ms"]))
                if isinstance(ev.get("result_bytes"), (int, float)) and int(ev["result_bytes"]) >= 0:
                    rbytes.append(int(ev["result_bytes"]))
                if ev.get("ok") is False and ev.get("error"):
                    err_msgs.append(str(ev["error"])[:200])
        except Exception:
            hydrated.append(rec)
            continue

        enriched = dict(rec)
        if not has_out and rbytes:
            enriched["tool_output_chars"] = rbytes
        if not has_dur and durs:
            enriched["tool_durations_ms"] = durs
        if not has_errs and err_msgs:
            enriched["tool_error_messages"] = err_msgs
        hydrated.append(enriched)

    return hydrated


def load_verified_runs(jsonl_path: Path) -> tuple[list[dict[str, Any]], str]:
    """Load ``runs_verified.jsonl`` and return ``(records, ssot_input_sha256)``."""
    raw_bytes = jsonl_path.read_bytes()
    ssot_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    records: list[dict[str, Any]] = []
    for line_no, line in enumerate(raw_bytes.decode("utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError(f"Line {line_no} of {jsonl_path.name} is not a JSON object")
        records.append(obj)
    return (records, ssot_sha256)


def _format_tokens_k(val: float | None) -> str:
    if val is None:
        return "—"
    if val >= 1000.0:
        return f"{val / 1000.0:.1f}k"
    return f"{int(round(val))}"


def _format_duration_s(val: float | None) -> str:
    if val is None:
        return "—"
    return f"{val:.1f}s"


_EXPERIMENTAL_SUITES: frozenset[str] = frozenset(
    {
        "l1b_webarena",
        "l1c_real_v2",
        "l2a_live_web",
        "l2b_live_cn",
    }
)


def _is_experimental_record(r: dict[str, Any]) -> bool:
    return (
        bool(r.get("experimental", False))
        or str(r.get("suite", "")).lower() in _EXPERIMENTAL_SUITES
        or str(r.get("wave", "")).lower() in ("wave_b", "wave_c")
    )


def _format_pairwise(
    row: dict[str, Any],
    baseline: str,
    *,
    baseline_available: bool = True,
) -> str:
    if not baseline_available:
        return "N/A"
    pw = row.get("pairwise_efficiency") or {}
    inter = int(pw.get("intersection_count", 0))
    if row["contender"] == baseline:
        return f"1.00× · 1.00× *(n={inter})*"
    tr = pw.get("time_ratio")
    kr = pw.get("token_ratio")
    if tr is None or inter == 0:
        return "—"
    tr_ci = pw.get("time_ratio_ci")
    kr_ci = pw.get("token_ratio_ci")
    t_part = f"Time {tr:.2f}×"
    if isinstance(tr_ci, list) and len(tr_ci) == 2:
        t_part += f" [{tr_ci[0]:.2f}–{tr_ci[1]:.2f}]"
    if kr is not None:
        k_part = f"Tokens {kr:.2f}×"
        if isinstance(kr_ci, list) and len(kr_ci) == 2:
            k_part += f" [{kr_ci[0]:.2f}–{kr_ci[1]:.2f}]"
    else:
        k_part = "Tokens —"
    warn = " *(small intersection)*" if pw.get("small_intersection_warning") else ""
    return f"{t_part} · {k_part} *(n={inter})*{warn}"


def aggregate_runs(
    records: list[dict[str, Any]],
    *,
    ssot_input_sha256: str,
    model_display_name: str | None = None,
    pricing_table: PricingTable | None = None,
    baseline_contender: str = "cra_mcp_std",
    aggregate_git_sha: str = "unknown",
    judge_prompt_sha256: str = JUDGE_PROMPT_SHA256,
    judge_calibrated: bool = False,
    experimental_excluded: bool | None = None,
    include_experimental: bool = False,
) -> dict[str, Any]:
    """Deterministically compute complete SSOT summary from verified RunRecords."""
    pt = pricing_table or PricingTable()

    # Resolve sanitized model display name solely from explicit config or record field
    inferred_display = model_display_name
    if not inferred_display:
        for r in records:
            if r.get("model_display_name"):
                inferred_display = str(r["model_display_name"])
                break
    safe_model_name = sanitize_model_display_name(inferred_display)

    # P0-A: Filter out experimental tasks from main leaderboard unless explicitly requested
    allow_experimental = bool(include_experimental) or (experimental_excluded is False)
    if allow_experimental:
        scored_records = list(records)
        experimental_filtered_count = 0
        has_experimental = any(_is_experimental_record(r) for r in scored_records)
        resolved_experimental_excluded = (
            bool(experimental_excluded) if experimental_excluded is not None else (not has_experimental)
        )
    else:
        scored_records = [r for r in records if not _is_experimental_record(r)]
        experimental_filtered_count = len(records) - len(scored_records)
        resolved_experimental_excluded = True

    # Split records by track and seat_type (P1-01: Track 2 strictly filters seat_type == "main"!)
    track1_main = [
        r for r in scored_records
        if str(r.get("track", "general_web")) == "general_web"
        and str(r.get("seat_type", "main")) == "main"
    ]
    track2_main = [
        r for r in scored_records
        if str(r.get("track", "general_web")) == "devtools_debug"
        and str(r.get("seat_type", "main")) == "main"
    ]
    ablation_variants = [
        r for r in scored_records
        if str(r.get("seat_type", "main")) == "ablation"
    ]
    # Include baseline main runs in ablation comparison table for direct A/B reference
    ablation_with_base = list(ablation_variants)
    if ablation_variants:
        ablation_tracks = {str(r.get("track", "general_web")) for r in ablation_variants}
        for r in scored_records:
            if (
                str(r.get("contender", "")) == baseline_contender
                and str(r.get("seat_type", "main")) == "main"
                and str(r.get("track", "general_web")) in ablation_tracks
            ):
                ablation_with_base.append(r)

    track1_board = compute_leaderboard_metrics(
        track1_main,
        pricing_table=pt,
        baseline_contender=baseline_contender,
    )
    track2_board = compute_leaderboard_metrics(
        track2_main,
        pricing_table=pt,
        baseline_contender=baseline_contender,
    )
    ablation_board = compute_leaderboard_metrics(
        ablation_with_base,
        pricing_table=pt,
        baseline_contender=baseline_contender,
    )

    # Identify Track 1 contenders missing native debug primitives for Track 2 N/A listing
    track1_contenders = {row["contender"] for row in track1_board["rows"]}
    track2_present = {row["contender"] for row in track2_board["rows"]}
    track2_na_contenders = sorted(
        c for c in track1_contenders
        if c not in track2_present and c not in TRACK2_NATIVE_DEBUG_CONTENDERS
    )
    track2_board["na_contenders"] = [
        {
            "contender": c,
            "execution_mode": resolve_execution_mode(c),
            "reason": "N/A (no native debugging primitives)",
        }
        for c in track2_na_contenders
    ]

    # Partition Track 1 into os_core_5 and local_ext_2
    track1_board["partitions"] = {
        "os_core_5": [r for r in track1_board["rows"] if r.get("contender_tier") == "os_core_5"],
        "local_ext_2": [r for r in track1_board["rows"] if r.get("contender_tier") == "local_ext_2"],
    }

    diagnostics = compute_diagnostics_panels(scored_records, pricing_table=pt)
    # P1-A: Hydrate persisted judge_alert_severity so P0CircuitBreaker detects Tier 2 P0 alerts
    p0_records = [
        (
            {
                **r,
                "judge_verdict": {
                    "verdict": str(r.get("judge_verdict") or ""),
                    "alert_severity": str(r.get("judge_alert_severity")),
                    "judge_tier": str(r.get("judge_tier") or "none"),
                },
            }
            if r.get("judge_alert_severity")
            and str(r.get("judge_alert_severity")) != "none"
            and not isinstance(r.get("judge_verdict"), dict)
            else r
        )
        for r in scored_records
    ]
    p0_status = P0CircuitBreaker().inspect(p0_records)

    # Provenance fingerprints
    contender_fingerprints: dict[str, dict[str, str]] = {}
    for r in records:
        c = str(r.get("contender", "unknown"))
        if c not in contender_fingerprints:
            contender_fingerprints[c] = {
                "app_git_sha": str(r.get("app_git_sha", "")),
                "skill_sha256": str(r.get("skill_sha256", "")),
                "mcp_schema_sha256": str(r.get("mcp_schema_sha256", "")),
            }

    return {
        "schema_version": "ssot-v1.1",
        "ssot_input_sha256": ssot_input_sha256,
        "model_display_name": safe_model_name,
        "total_records": len(records),
        "judge_calibrated": bool(judge_calibrated),
        "experimental_excluded": bool(resolved_experimental_excluded),
        "experimental_filtered_count": experimental_filtered_count,
        "fingerprints": {
            "ssot_input_sha256": ssot_input_sha256,
            "aggregate_git_sha": aggregate_git_sha,
            "pricing_version": pt.version,
            "judge_prompt_sha256": judge_prompt_sha256,
            "contenders": contender_fingerprints,
        },
        "p0_circuit_breaker": p0_status,
        "track1_general_web": track1_board,
        "track2_devtools_debug": track2_board,
        "ablation": ablation_board,
        "diagnostics": diagnostics,
    }


def _render_md_table_rows(
    rows: list[dict[str, Any]],
    baseline: str,
    *,
    baseline_available: bool = True,
) -> list[str]:
    lines: list[str] = []
    for row in rows:
        name = row["contender"]
        mode = str(row.get("execution_mode") or resolve_execution_mode(name))
        mode_cell = f"`{mode}`"
        badge = row["protocol_badge"]
        base_tag = " *(baseline)*" if name == baseline else ""
        label = f"`{name}`{base_tag} `{badge}`"

        if row.get("skipped"):
            lines.append(f"| {label} | {mode_cell} | `SKIPPED (missing binary)` | — | — | — | — |")
            continue

        rate_pct = f"{row['pass_rate'] * 100:.1f}%"
        rate_str = f"**{rate_pct}** ({row['pass_clean_count']}/{row['valid_total']})"
        t_str = _format_duration_s(row.get("capped_time_per_pass_s"))
        if row.get("usage_missing") and row.get("capped_tokens_per_pass") is None:
            tok_str = "N/A"
        else:
            tok_str = _format_tokens_k(row.get("capped_tokens_per_pass"))
        cost_usd = row.get("actual_cost_usd_per_pass")
        cost_note = f" *(actual ${cost_usd:.4f})*" if cost_usd is not None else ""
        tok_cell = f"{tok_str}{cost_note}"

        if not row.get("efficiency_eligible"):
            reason = row.get("grayout_reason") or "Below eligibility gate"
            t_str = f"~~{t_str}~~ *({reason})*"
            tok_cell = f"~~{tok_str}~~ *({reason})*"

        pw_cell = _format_pairwise(row, baseline, baseline_available=baseline_available)
        tv_cell = f"T:{row['timeouts']} · V:{row['violations']}"
        lines.append(f"| {label} | {mode_cell} | {rate_str} | {t_str} | {tok_cell} | {pw_cell} | {tv_cell} |")
    return lines


def render_markdown_report(summary: dict[str, Any]) -> str:
    """Render dual-track Markdown report strictly from SSOT summary."""
    lines: list[str] = []
    model_name = sanitize_model_display_name(summary.get("model_display_name"))
    ssot_sha = summary["ssot_input_sha256"]
    fp = summary["fingerprints"]

    lines.append("# Cra Browser Bench Leaderboard (SSOT)")
    lines.append("")
    lines.append(f"- **Evaluated Model**: `{model_name}`")
    lines.append(f"- **SSOT Input SHA-256 (`ssot_input_sha256`)**: `{ssot_sha}`")
    lines.append(f"- **Pricing Version**: `{fp['pricing_version']}` · **Judge Prompt SHA-256**: `{fp['judge_prompt_sha256'][:16]}`")
    lines.append(f"- **Total Verified Records**: `{summary['total_records']}`")
    judge_cal = bool(summary.get("judge_calibrated", False))
    exp_excl = bool(summary.get("experimental_excluded", True))
    lines.append(
        f"- **Judge Calibrated (`judge_calibrated`)**: `{str(judge_cal).lower()}`"
        + (" *(golden calibration passed)*" if judge_cal else " *(pending 50-run golden calibration)*")
    )
    lines.append(
        f"- **Experimental Suites Excluded (`experimental_excluded`)**: `{str(exp_excl).lower()}`"
        + (" *(Phase 1 core local tasks only)*" if exp_excl else " *(includes opt-in experimental external suites)*")
    )
    lines.append("")

    # P0 Circuit Breaker Banner
    p0 = summary.get("p0_circuit_breaker") or {}
    if p0.get("circuit_open"):
        lines.append("> [!CAUTION]")
        lines.append("> **P0 Circuit Breaker (BAD_TASK_ALERT)**: Broken task or high-disagreement arbitration detected. Automatic publishing blocked; inspect the entries below and regrade offline:")
        for alert in p0.get("alerts") or []:
            lines.append(f"> - `{alert['code']}`: {alert['reason']}")
        lines.append("")

    # Track 1: general_web
    t1 = summary["track1_general_web"]
    t1_base = t1["baseline_contender"]
    t1_denom = t1.get("denominator_summary") or {}
    lines.append("## Track 1: General Web Leaderboard (`general_web`)")
    lines.append(
        f"> Dynamic efficiency eligibility gate: Clean Pass Rate >= `{t1['dynamic_grayout_threshold'] * 100:.1f}%` "
        f"and solved count >= `{t1['min_pass_count_gate']}`. Wall time bills **Cold E2E** (`browser_boot_s + agent_wall_s`), "
        "with failed tasks capped at `max(cold_wall_s, timeout_s)` and frozen per-task `max(actual_tokens, token_budget)` (IIA-preserving)."
    )
    if t1_denom and (not t1_denom.get("matrix_complete", True) or t1_denom.get("task_broken_ids")):
        err_note = f", matrix_error=`{t1_denom['matrix_error']}`" if t1_denom.get("matrix_error") else ""
        lines.append(
            f"> **Denominator Notice**: shared_valid_tasks=`{t1_denom.get('shared_valid_task_count', 0)}` / "
            f"`{t1_denom.get('valid_task_set_size', 0)}`, "
            f"matrix_complete=`{str(bool(t1_denom.get('matrix_complete', False))).lower()}`"
            f"{err_note}, "
            f"task_broken=`{len(t1_denom.get('task_broken_ids') or [])}`."
        )
    lines.append("")
    lines.append(
        f"| Contender (Tier · Protocol) | Mode | Clean Pass Rate | Wall Time / Solved\\* *(failed capped at timeout)* | "
        f"Billed Tokens / Solved\\* *(actual USD note)* | Paired Efficiency vs Baseline *(vs `{t1_base}`)* | Timeouts / Violations |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|")

    parts = t1.get("partitions") or {}
    os_core = parts.get("os_core_5") or []
    local_ext = parts.get("local_ext_2") or []
    t1_base_avail = bool(t1.get("baseline_available", True))
    if os_core:
        lines.append("| **── Open-Source Core 5 (`os_core_5`) ──** | | | | | | |")
        lines.extend(_render_md_table_rows(os_core, t1_base, baseline_available=t1_base_avail))
    if local_ext:
        lines.append("| **── Local Extensions 2 (`local_ext_2`) ──** | | | | | | |")
        lines.extend(_render_md_table_rows(local_ext, t1_base, baseline_available=t1_base_avail))
    if not os_core and not local_ext:
        lines.extend(_render_md_table_rows(t1.get("rows") or [], t1_base, baseline_available=t1_base_avail))
    lines.append("")

    # Track 2: devtools_debug
    t2 = summary["track2_devtools_debug"]
    t2_base = t2["baseline_contender"]
    t2_base_avail = bool(t2.get("baseline_available", True))
    lines.append("## Track 2: DevTools Debugging Track (`devtools_debug`)")
    lines.append("")
    lines.append(
        f"| Contender (Protocol) | Mode | Clean Pass Rate | Wall Time / Solved\\* | Billed Tokens / Solved\\* | "
        f"Paired Efficiency vs Baseline *(vs `{t2_base}`)* | Timeouts / Violations |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|")
    lines.extend(_render_md_table_rows(t2.get("rows") or [], t2_base, baseline_available=t2_base_avail))
    for na in t2.get("na_contenders") or []:
        na_mode = str(na.get("execution_mode") or resolve_execution_mode(str(na["contender"])))
        lines.append(f"| `{na['contender']}` | `{na_mode}` | {na['reason']} | — | — | — | — |")
    lines.append("")

    # Ablation Table
    ab = summary["ablation"]
    if ab.get("rows"):
        ab_base = ab["baseline_contender"]
        ab_base_avail = bool(ab.get("baseline_available", True))
        lines.append("## Protocol & Mode Ablation Table (`ablation`)")
        lines.append("")
        lines.append(
            f"| Contender Variant (Protocol) | Mode | Clean Pass Rate | Wall Time / Solved\\* | Billed Tokens / Solved\\* | "
            f"Paired Efficiency vs Baseline *(vs `{ab_base}`)* | Timeouts / Violations |"
        )
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        lines.extend(_render_md_table_rows(ab["rows"], ab_base, baseline_available=ab_base_avail))
        lines.append("")

    # Secondary 4-Group Diagnostics
    diag = summary["diagnostics"]
    lines.append("## Secondary Diagnostics (4 Attribution Panels)")
    lines.append("")

    lines.append("### 1. Token Attribution")
    lines.append("| Contender | Opening Overhead (Schema+Skill) | Tool Output P50/P90 (chars) | Avg Turns on Pass | `since=` Hit Rate | Cache Hit Rate | Peak Context P95 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for cont, d in sorted((diag.get("token_attribution") or {}).items()):
        lines.append(
            f"| `{cont}` | {d['opening_overhead_median']:.0f} | "
            f"{d['tool_output_chars_p50']:.0f} / {d['tool_output_chars_p90']:.0f} | "
            f"{d['avg_turns_on_pass']:.1f} | {d['since_hit_rate'] * 100:.1f}% | "
            f"{d['cache_hit_rate'] * 100:.1f}% | {d['peak_context_p95']:.0f} |"
        )
    lines.append("")

    lines.append("### 2. Time Breakdown")
    lines.append("| Contender | Boot Time (s) | LLM Wait Share | Tool Exec Share | Step Latency P50/P95 (ms) | Ops Actual Wall/Solved | Ops Actual USD/Solved |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for cont, d in sorted((diag.get("time_breakdown") or {}).items()):
        ops_t = "—" if d["ops_actual_wall_s_per_pass"] is None else f"{d['ops_actual_wall_s_per_pass']:.1f}s"
        ops_c = "—" if d["ops_actual_cost_usd_per_pass"] is None else f"${d['ops_actual_cost_usd_per_pass']:.4f}"
        lines.append(
            f"| `{cont}` | {d['browser_boot_s_avg']:.2f} | {d['llm_wait_ratio'] * 100:.1f}% | "
            f"{d['tool_exec_ratio'] * 100:.1f}% | {d['tool_duration_ms_p50']:.0f} / {d['tool_duration_ms_p95']:.0f} | "
            f"{ops_t} | {ops_c} |"
        )
    lines.append("")

    lines.append("### 3. Stability & Error Clustering")
    lines.append("| Contender | Tool Error Rate | Multi-Rep Reliability (`pass^k`) | Concurrency Slowdown | Top Error Clusters | Yellow Flags |")
    lines.append("|---|---:|---:|---:|---|---|")
    for cont, d in sorted((diag.get("stability_and_errors") or {}).items()):
        pk = "—" if d["pass_all_k_rate"] is None else f"{d['pass_all_k_rate'] * 100:.1f}%"
        cs = "—" if d["concurrency_slowdown_ratio"] is None else f"{d['concurrency_slowdown_ratio']:.2f}×"
        top_err = ", ".join(f"{k}:{v}" for k, v in list((d.get("error_clusters") or {}).items())[:4]) or "none"
        y_dist = ", ".join(f"{k}:{v}" for k, v in list((d.get("yellow_code_distribution") or {}).items())[:3])
        y_cell = y_dist or (f"yellow_runs:{d['yellow_runs']}" if d.get("yellow_runs") else "none")
        lines.append(f"| `{cont}` | {d['tool_error_rate'] * 100:.2f}% | {pk} | {cs} | {top_err} | {y_cell} |")
    lines.append("")

    lines.append("### 4. 2×2 Change Attribution (by `app_git_sha` / `skill_sha256` / `mcp_schema_sha256`)")
    decomp = (diag.get("code_change_attribution") or {}).get("ab_2x2_decompositions") or []
    if decomp:
        lines.append("| Contender | Pure Tool Gain | Skill Guidance Gain | Combined Synergy Gain | Interaction Effect |")
        lines.append("|---|---:|---:|---:|---:|")
        for item in decomp:
            lines.append(
                f"| `{item['contender']}` | {item['pure_tool_gain_pp']:+.2f}pp | "
                f"{item['skill_guidance_gain_pp']:+.2f}pp | {item['combined_synergy_gain_pp']:+.2f}pp | "
                f"{item['interaction_effect_pp']:+.2f}pp |"
            )
    else:
        lines.append("_No complete 2×2 version matrix in this batch; per-combination fingerprint cells are preserved in `summary.json`._")
    lines.append("")

    return "\n".join(lines)


def _render_html_rows(
    rows: list[dict[str, Any]],
    baseline: str,
    *,
    baseline_available: bool = True,
) -> str:
    out: list[str] = []
    for row in rows:
        name = html.escape(str(row["contender"]))
        raw_mode = str(row.get("execution_mode") or resolve_execution_mode(str(row["contender"])))
        mode = html.escape(raw_mode)
        mode_cls = "mode-repl" if raw_mode == "repl" else "mode-std"
        mode_cell = f"<td><span class='mode {mode_cls}'>{mode}</span></td>"
        badge = html.escape(str(row["protocol_badge"]))
        base_tag = " <span class='tag'>baseline</span>" if row["contender"] == baseline else ""
        if row.get("skipped"):
            out.append(
                f"<tr class='grayed'><td><code>{name}</code> <span class='badge'>{badge}</span></td>"
                f"{mode_cell}<td colspan='5'>SKIPPED (missing binary)</td></tr>"
            )
            continue

        tr_cls = "" if row.get("efficiency_eligible") else " class='grayed'"
        rate_cell = f"<strong>{row['pass_rate'] * 100:.1f}%</strong> ({row['pass_clean_count']}/{row['valid_total']})"
        t_cell = html.escape(_format_duration_s(row.get("capped_time_per_pass_s")))
        if row.get("usage_missing") and row.get("capped_tokens_per_pass") is None:
            tok_str = "N/A"
        else:
            tok_str = _format_tokens_k(row.get("capped_tokens_per_pass"))
        cost_usd = row.get("actual_cost_usd_per_pass")
        cost_note = f" <small>(actual ${cost_usd:.4f})</small>" if cost_usd is not None else ""
        tok_cell = f"{html.escape(tok_str)}{cost_note}"
        if not row.get("efficiency_eligible"):
            reason = html.escape(str(row.get("grayout_reason") or "Below eligibility gate"))
            t_cell = f"<del>{t_cell}</del> <small>({reason})</small>"
            tok_cell = f"<del>{html.escape(tok_str)}</del> <small>({reason})</small>"

        pw_cell = html.escape(_format_pairwise(row, baseline, baseline_available=baseline_available).replace("*", ""))
        tv_cell = f"T:{row['timeouts']} · V:{row['violations']}"
        out.append(
            f"<tr{tr_cls}><td><code>{name}</code>{base_tag} <span class='badge'>{badge}</span></td>"
            f"{mode_cell}<td class='num'>{rate_cell}</td><td class='num'>{t_cell}</td>"
            f"<td class='num'>{tok_cell}</td><td class='num'>{pw_cell}</td><td class='num'>{tv_cell}</td></tr>"
        )
    return "\n".join(out)


def render_html_report(summary: dict[str, Any]) -> str:
    """Render standalone zero-dependency HTML dashboard strictly from SSOT summary."""
    model_name = html.escape(sanitize_model_display_name(summary.get("model_display_name")))
    ssot_sha = html.escape(str(summary["ssot_input_sha256"]))
    p0 = summary.get("p0_circuit_breaker") or {}
    t1 = summary["track1_general_web"]
    t2 = summary["track2_devtools_debug"]
    ab = summary["ablation"]

    p0_html = ""
    if p0.get("circuit_open"):
        items = "".join(
            f"<li><code>{html.escape(a['code'])}</code>: {html.escape(a['reason'])}</li>"
            for a in (p0.get("alerts") or [])
        )
        p0_html = f"<div class='alert-p0'><strong>P0 Circuit Breaker (BAD_TASK_ALERT)</strong><ul>{items}</ul></div>"

    t1_parts = t1.get("partitions") or {}
    t1_base_avail = bool(t1.get("baseline_available", True))
    t1_body = ""
    if t1_parts.get("os_core_5"):
        t1_body += "<tr class='section-row'><td colspan='7'>Open-Source Core 5 (os_core_5)</td></tr>"
        t1_body += _render_html_rows(t1_parts["os_core_5"], t1["baseline_contender"], baseline_available=t1_base_avail)
    if t1_parts.get("local_ext_2"):
        t1_body += "<tr class='section-row'><td colspan='7'>Local Extensions 2 (local_ext_2)</td></tr>"
        t1_body += _render_html_rows(t1_parts["local_ext_2"], t1["baseline_contender"], baseline_available=t1_base_avail)
    if not t1_body:
        t1_body = _render_html_rows(t1.get("rows") or [], t1["baseline_contender"], baseline_available=t1_base_avail)

    t2_body = _render_html_rows(
        t2.get("rows") or [],
        t2["baseline_contender"],
        baseline_available=bool(t2.get("baseline_available", True)),
    )
    for na in t2.get("na_contenders") or []:
        raw_na_mode = str(na.get("execution_mode") or resolve_execution_mode(str(na["contender"])))
        na_mode = html.escape(raw_na_mode)
        na_mode_cls = "mode-repl" if raw_na_mode == "repl" else "mode-std"
        t2_body += (
            f"<tr class='grayed'><td><code>{html.escape(na['contender'])}</code></td>"
            f"<td><span class='mode {na_mode_cls}'>{na_mode}</span></td>"
            f"<td colspan='5'>{html.escape(na['reason'])}</td></tr>"
        )

    ab_section = ""
    if ab.get("rows"):
        ab_body = _render_html_rows(
            ab["rows"],
            ab["baseline_contender"],
            baseline_available=bool(ab.get("baseline_available", True)),
        )
        ab_section = f"""
        <h2>Protocol & Mode Ablation Table (ablation)</h2>
        <table>
          <thead><tr><th>Contender Variant</th><th>Mode</th><th class='num'>Clean Pass Rate</th><th class='num'>Wall Time / Solved*</th><th class='num'>Billed Tokens / Solved*</th><th class='num'>Paired Efficiency vs Baseline</th><th class='num'>Timeouts / Violations</th></tr></thead>
          <tbody>{ab_body}</tbody>
        </table>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Cra Browser Bench — {model_name}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 24px auto; max-width: 1120px; color: #1f2328; background: #ffffff; line-height: 1.5; }}
    h1 {{ font-size: 24px; margin-bottom: 8px; }}
    h2 {{ font-size: 18px; margin-top: 28px; border-bottom: 1px solid #d0d7de; padding-bottom: 6px; }}
    .meta {{ color: #57606a; font-size: 13px; margin-bottom: 16px; }}
    .alert-p0 {{ background: #ffebe9; border: 1px solid #ff8182; border-radius: 6px; padding: 12px 16px; margin: 16px 0; color: #a40e26; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 14px; }}
    th, td {{ border: 1px solid #d0d7de; padding: 8px 10px; text-align: left; }}
    th {{ background: #f6f8fa; font-weight: 600; }}
    td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    tr.section-row td {{ background: #eef2f6; font-weight: 600; color: #24292f; }}
    tr.grayed {{ color: #8c959f; background: #fafbfc; }}
    .badge {{ display: inline-block; font-size: 11px; padding: 1px 6px; border-radius: 10px; background: #ddf4ff; color: #0969da; }}
    .mode {{ display: inline-block; font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 4px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
    .mode-std {{ background: #eaeef2; color: #24292f; }}
    .mode-repl {{ background: #fbefff; color: #8250df; }}
    .tag {{ display: inline-block; font-size: 11px; padding: 1px 5px; border-radius: 4px; background: #dafbe1; color: #116329; }}
    footer {{ margin-top: 32px; font-size: 12px; color: #57606a; border-top: 1px solid #d0d7de; padding-top: 10px; }}
  </style>
</head>
<body>
  <h1>Cra Browser Bench Leaderboard</h1>
  <div class="meta">
    Evaluated Model: <code>{model_name}</code> ·
    SSOT SHA-256: <code>{ssot_sha[:16]}</code> ·
    Total Records: <code>{summary['total_records']}</code> ·
    Judge Calibrated: <code>{str(bool(summary.get('judge_calibrated', False))).lower()}</code> ·
    Experimental Excluded: <code>{str(bool(summary.get('experimental_excluded', True))).lower()}</code>
  </div>
  {p0_html}
  <h2>Track 1: General Web Leaderboard (general_web)</h2>
  <table>
    <thead>
      <tr>
        <th>Contender (Tier · Protocol)</th>
        <th>Mode</th>
        <th class="num">Clean Pass Rate</th>
        <th class="num">Wall Time / Solved*</th>
        <th class="num">Billed Tokens / Solved*</th>
        <th class="num">Paired Efficiency vs Baseline</th>
        <th class="num">Timeouts / Violations</th>
      </tr>
    </thead>
    <tbody>{t1_body}</tbody>
  </table>
  <h2>Track 2: DevTools Debugging Track (devtools_debug)</h2>
  <table>
    <thead>
      <tr>
        <th>Contender (Protocol)</th>
        <th>Mode</th>
        <th class="num">Clean Pass Rate</th>
        <th class="num">Wall Time / Solved*</th>
        <th class="num">Billed Tokens / Solved*</th>
        <th class="num">Paired Efficiency vs Baseline</th>
        <th class="num">Timeouts / Violations</th>
      </tr>
    </thead>
    <tbody>{t2_body}</tbody>
  </table>
  {ab_section}
  <footer>
    SSOT Input SHA-256: <code>{ssot_sha}</code> · Generated deterministically by <code>cra_bench.scoring.aggregate</code>.
  </footer>
</body>
</html>
"""


def write_ssot_reports(
    runs_verified_jsonl: Path,
    out_dir: Path,
    *,
    model_display_name: str | None = None,
    pricing_path: Path | None = None,
    baseline_contender: str = "cra_mcp_std",
    aggregate_git_sha: str = "unknown",
    judge_calibrated: bool = False,
    experimental_excluded: bool | None = None,
    include_experimental: bool = False,
) -> dict[str, Any]:
    """Single SSOT entry point: read ``runs_verified.jsonl`` and emit JSON + Markdown + HTML."""
    records, ssot_sha = load_verified_runs(runs_verified_jsonl)
    records = _hydrate_records_from_traces(records, runs_verified_jsonl)
    pt = PricingTable.from_yaml_file(pricing_path) if pricing_path and pricing_path.is_file() else PricingTable()

    summary = aggregate_runs(
        records,
        ssot_input_sha256=ssot_sha,
        model_display_name=model_display_name,
        pricing_table=pt,
        baseline_contender=baseline_contender,
        aggregate_git_sha=aggregate_git_sha,
        judge_calibrated=judge_calibrated,
        experimental_excluded=experimental_excluded,
        include_experimental=include_experimental,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    md_text = render_markdown_report(summary)
    html_text = render_html_report(summary)

    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "leaderboard.md").write_text(md_text, encoding="utf-8")
    (out_dir / "dashboard.html").write_text(html_text, encoding="utf-8")
    return summary


# Alias expected by cra_bench.cli._cmd_aggregate
aggregate_file = write_ssot_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SSOT deterministic leaderboard aggregator")
    parser.add_argument("--input", required=True, type=Path, help="Path to runs_verified.jsonl")
    parser.add_argument("--out-dir", required=True, type=Path, help="Output directory for JSON/MD/HTML")
    parser.add_argument("--model-display-name", default=None, help="Configured display name for evaluated model")
    parser.add_argument("--pricing", type=Path, default=None, help="Optional pricing.yaml path")
    parser.add_argument("--baseline", default="cra_mcp_std", help="Baseline contender for pairwise ratio")
    parser.add_argument("--include-experimental", action="store_true", help="Include experimental tasks in main tables")
    args = parser.parse_args(argv)

    write_ssot_reports(
        args.input,
        args.out_dir,
        model_display_name=args.model_display_name,
        pricing_path=args.pricing,
        baseline_contender=args.baseline,
        include_experimental=bool(args.include_experimental),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
