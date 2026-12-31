"""Derive site analytics from verified trial records."""

from __future__ import annotations

from collections import Counter, defaultdict
from math import isfinite
from statistics import mean, median
from typing import Any

from cra_bench.scoring.aggregate import TRACK2_NATIVE_DEBUG_CONTENDERS, aggregate_runs
from cra_bench.scoring.metrics import (
    ModelPricing,
    PricingTable,
    classify_error_bucket,
    compute_diagnostics_panels,
    compute_effective_tokens,
    compute_leaderboard_metrics,
    deduplicate_records,
    is_clean_pass,
    is_infra_error,
    is_skipped,
    is_task_broken,
    is_usage_missing,
    is_violation,
    percentile,
    resolve_cold_e2e_wall_s,
    resolve_execution_mode,
)

from .catalog import APEX_CATEGORIES, TASK_FIELDS, TaskCatalog
from .inputs import LoadedRun

HISTORY_BOARDS = ("track1_general_web", "track2_devtools_debug", "ablation")
BASELINE = "cra_mcp_std"
SEAT_FIELDS = ("contender", "execution_mode", "contender_tier", "seat_type")
AXES = {
    "time": ("capped_time_per_pass_s", "Capped Time / Pass (s)"),
    "cost": ("actual_cost_usd_per_pass", "Actual Cost / Pass (USD)"),
    "tokens": ("capped_tokens_per_pass", "Capped Tokens / Pass"),
}
HEADLINE_FIELDS = (*SEAT_FIELDS, "rank", "valid_total", "pass_clean_count", "pass_rate",
                   *(key for key, _ in AXES.values()), "timeouts", "violations", "efficiency_eligible")
BREAKDOWN_FIELDS = tuple(k for k in HEADLINE_FIELDS if k not in {"rank", "contender_tier", "efficiency_eligible"})
BOARD_FIELDS = ("baseline_contender", "baseline_available", "max_pass_rate", "dynamic_grayout_threshold",
                "min_pass_count_gate", "infra_error_rate", "release_blocked_by_infra", "denominator_summary")
ROW_FIELDS = (*HEADLINE_FIELDS, "protocol_mode", "protocol_badge", "raw_valid_total", "grayout_reason",
              "raw_time_per_pass_s", "raw_tokens_per_pass", "infra_errors", "task_broken_count", "usage_missing",
              "usage_missing_count", "pairwise_efficiency")
TOKEN_FIELDS = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")


def project(row, keys):
    return {key: row.get(key) for key in keys}


def numbers(rows, key):
    return [n for row in rows if (n := number(row.get(key))) is not None]


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) else None


def avg(values):
    return mean(values) if values else None


def total(values):
    return sum(values) if values else None


def pct(values, p):
    return percentile(values, p) if values else None


def valid(rec):
    return not (is_skipped(rec) or is_infra_error(rec) or is_task_broken(rec))


def yellow(rec):
    return str(rec.get("anti_cheat_tier") or "").lower() == "yellow" or bool(rec.get("yellow_codes") or rec.get("yellow_signals"))


def wall(rec):
    if any(number(rec.get(key)) is not None for key in ("agent_wall_s", "wall_s", "total_s")):
        return resolve_cold_e2e_wall_s(rec)
    return None


def _by_contender(records):
    groups = defaultdict(list)
    for rec in records:
        groups[rec["contender"]].append(rec)
    return groups


def seat(rec):
    return {
        "contender": rec["contender"],
        "execution_mode": resolve_execution_mode(rec["contender"], rec.get("execution_mode")),
        "contender_tier": rec["contender_tier"] if isinstance(rec.get("contender_tier"), str) else None,
        "seat_type": rec.get("seat_type", "main"),
    }


def _cost_sum(records, *, complete=False):
    billable = [r for r in records if not is_skipped(r)]
    costs = numbers((r for r in billable if not is_usage_missing(r)), "effective_cost_usd")
    if complete and len(costs) != len(billable):
        return None
    return total(costs)


def prepare_records(run: LoadedRun, catalog: TaskCatalog):
    """Prepare canonical task metadata and use only observed or recorded historical pricing."""
    fingerprints = run.summary.get("fingerprints") or {}
    reported = run.summary.get("pricing") or run.reported("pricing") or {}
    rates = reported.get("rates_per_1m_usd") or run.reported("rates_per_1m_usd")
    recorded_models = reported.get("models") or run.reported("pricing_table") or {}
    if isinstance(recorded_models.get("models"), dict):
        recorded_models = recorded_models["models"]
    if isinstance(rates, dict):
        if number(rates.get("input")) is not None:
            recorded_models = {"default": rates}
        elif not recorded_models:
            recorded_models = rates
    pricing_version = (reported.get("version") or fingerprints.get("pricing_version")
                       or (run.manifest.get("versions") or {}).get("pricing_version"))
    entries = {}
    for model, spec in recorded_models.items():
        if not isinstance(spec, dict):
            continue
        price = number(spec.get("price_in_per_million_usd", spec.get("input")))
        if price is None or price <= 0:
            continue
        weights = {}
        for meter, key in (("cache_read", "w_cr"), ("cache_write", "w_cw"), ("output", "w_out")):
            value = number(spec.get(key))
            if value is None and (meter_rate := number(spec.get(meter))) is not None:
                value = meter_rate / price
            if value is not None:
                weights[key] = value
        entries[model.lower()] = (ModelPricing(model.lower(), price, number(spec.get("w_in")) or 1.0, **weights), weights)
    engine_pricing = PricingTable(version=pricing_version or "unavailable")
    # Upstream metrics have price fallbacks; turn those off after resolving historical USD here.
    engine_pricing.entries = {
        model: ModelPricing(model, 0.0, p.w_in, p.w_cr, p.w_cw, p.w_out)
        for model, p in engine_pricing.entries.items()
    }
    records = []
    for source in run.records:
        if catalog.is_experimental(source):
            continue
        meta = catalog.public_meta(source)
        rec = dict(source)
        rec.pop("_site_cost_from_table", None)
        rec.update({k: meta[k] for k in TASK_FIELDS if meta[k] is not None
                    and (k not in {"timeout_s", "token_budget"} or rec.get(k) is None)})
        rec.setdefault("track", "general_web")
        rec.setdefault("seat_type", "main")
        cost = number(rec.get("effective_cost_usd"))
        if is_usage_missing(rec):
            cost = None
        elif cost is None or cost < 0:
            cost = None
            model = str(rec.get("model_display_name") or rec.get("model") or run.reported("model_display_name") or "").lower()
            historical = entries.get(model) or next((v for k, v in entries.items() if k != "default" and k in model), None) or entries.get("default")
            if historical:
                p, weights = historical
                effective = number(rec.get("effective_tokens"))
                usage = {k: number(rec.get(k)) for k in TOKEN_FIELDS}
                if effective is not None and (effective > 0 or not any(usage.values())):
                    cost = effective * p.price_in_per_million_usd / 1_000_000
                elif all(v is not None for v in usage.values()) and all(k in weights for k in ("w_cr", "w_cw", "w_out")):
                    effective, cost = compute_effective_tokens(**usage, pricing=p)
                    rec["effective_tokens"] = effective
                if cost is not None:
                    rec["_site_cost_from_table"] = True
        rec["effective_cost_usd"] = cost
        # The upstream aggregators assume all present stage timing and usage values are numeric.
        records.append({key: value for key, value in rec.items() if value is not None or key not in _ENGINE_NUMERICS})
    deduped, _ = deduplicate_records(records)
    billable = [r for r in deduped if not is_skipped(r)]
    observed_cost = any(number(r.get("effective_cost_usd")) is not None for r in billable)
    table_cost = any(r.get("_site_cost_from_table") for r in billable)
    total_cost = _cost_sum(deduped, complete=True)
    if total_cost is None and observed_cost and not any(catalog.is_experimental(r) for r in run.records):
        reported_total = number(reported.get("total_cost_usd"))
        if reported_total is not None and reported_total >= 0:
            total_cost = reported_total
            table_cost = True
    pricing = {
        "version": pricing_version,
        "source": "pricing_table" if table_cost else "record_cost" if observed_cost else "unavailable",
        "rates_per_1m_usd": rates if isinstance(rates, dict) else None,
        "total_cost_usd": total_cost,
    }
    return deduped, engine_pricing, pricing


_ENGINE_NUMERICS = {
    *TOKEN_FIELDS, "schema_tokens", "skill_tokens", "tool_calls", "tool_errors", "turns", "browser_ops_est",
    "since_used_count", "snapshot_count", "browser_boot_s", "pre_start_s", "post_read_s", "agent_wall_s",
    "wall_s", "llm_wait_s", "timeout_s", "token_budget",
}


def select_boards(records):
    main = [r for r in records if r["seat_type"] == "main"]
    ablation = [r for r in records if r["seat_type"] == "ablation"]
    tracks = {r["track"] for r in ablation}
    return {
        "track1_general_web": [r for r in main if r["track"] == "general_web"],
        "track2_devtools_debug": [r for r in main if r["track"] == "devtools_debug"],
        "combined_core": main,
        "ablation": ablation + [r for r in main if r["contender"] == BASELINE and r["track"] in tracks],
    }


def _board(raw, records):
    groups = _by_contender(records)
    denominator = raw["denominator_summary"]
    evaluated_ids = set(denominator["shared_valid_task_ids"])
    rows = []
    rank = 0
    for raw_row in raw["rows"]:
        trials = groups[raw_row["contender"]]
        scored = [r for r in trials if valid(r) and r["task_id"] in evaluated_ids]
        row = project(raw_row, ROW_FIELDS)
        row.update(seat(trials[0]))
        if not scored or _cost_sum(scored, complete=True) is None:
            row["actual_cost_usd_per_pass"] = None
        if any(all(number(r.get(key)) is None for key in (*TOKEN_FIELDS, "effective_tokens")) for r in scored):
            row["raw_tokens_per_pass"] = row["capped_tokens_per_pass"] = None
        if not scored or any(wall(r) is None for r in scored):
            row["raw_time_per_pass_s"] = row["capped_time_per_pass_s"] = None
        if not row["valid_total"]:
            row["pass_rate"] = None
        else:
            rank += 1
        pairwise = row["pairwise_efficiency"]
        row["pairwise_efficiency"] = project(pairwise, (
            "intersection_count", "time_ratio", "time_ratio_ci", "token_ratio", "token_ratio_ci", "small_intersection_warning",
        ))
        rows.append({**row, "rank": rank if row["valid_total"] else None, "total_cost_usd": _cost_sum(trials, complete=True),
                     "yellow_flags": sum(map(yellow, trials)), "skipped": sum(map(is_skipped, trials)),
                     "native_debug_supported": row["contender"] in TRACK2_NATIVE_DEBUG_CONTENDERS})
    result = {**project(raw, BOARD_FIELDS), "rows": rows}
    if not any(r["valid_total"] for r in rows):
        result["max_pass_rate"] = None
    if not records:
        result["infra_error_rate"] = None
    return _partition_rows(result)


def _partition_rows(board):
    board["partitions"] = {tier: [r for r in board["rows"] if r["contender_tier"] == tier]
                           for tier in ("os_core_5", "local_ext_2")}
    return board


def _na_row(record, reason):
    return {**dict.fromkeys(ROW_FIELDS), **seat(record), "valid_total": 0, "raw_valid_total": 0,
            "pass_clean_count": 0, "efficiency_eligible": False, "grayout_reason": reason,
            "timeouts": 0, "violations": 0, "infra_errors": 0, "task_broken_count": 0,
            "usage_missing": False, "usage_missing_count": 0, "total_cost_usd": None, "yellow_flags": 0,
            "skipped": 0, "native_debug_supported": record["contender"] in TRACK2_NATIVE_DEBUG_CONTENDERS,
            "pairwise_efficiency": {"intersection_count": 0, "time_ratio": None, "time_ratio_ci": None,
                                    "token_ratio": None, "token_ratio_ci": None, "small_intersection_warning": False}}


def _combined_core(main, tracks, pricing):
    groups = _by_contender(main)
    counts = [{r["contender"]: r["valid_total"] for r in board["rows"]} for board in tracks]
    present = {r["track"] for r in main}
    required = [i for i, track in enumerate(("general_web", "devtools_debug")) if track in present]
    eligible = {c for c in groups if required and all(counts[i].get(c, 0) for i in required)}
    scored = [r for r in main if r["contender"] in eligible]
    board = _board(compute_leaderboard_metrics(scored, pricing_table=pricing), scored)
    for contender in sorted(groups.keys() - eligible):
        trials = groups[contender]
        row = _na_row(trials[0], "N/A (no valid runs on every present track)")
        row["total_cost_usd"] = _cost_sum(trials, complete=True)
        board["rows"].append(row)
    for row in board["rows"]:
        contender = row["contender"]
        row.update(track1_valid=counts[0].get(contender, 0), track2_valid=counts[1].get(contender, 0))
    return _partition_rows(board)


def _breakdowns(records, metadata, pricing):
    labels = {category: label for category, label, _ in APEX_CATEGORIES.values()}
    labels.update({"dev": "Dev", "public_seeded": "Public Seeded", "l1a_apex": "Apex-30"})
    output = []
    for key in ("suite", "apex_category", "split"):
        groups = defaultdict(list)
        for rec in records:
            group = metadata[rec["task_id"]].get(key)
            if group is not None and (key != "split" or group in {"dev", "public_seeded"}):
                groups[group].append(rec)
        for group, rows in sorted(groups.items()):
            tracks = {r["track"] for r in rows}
            output.append({"kind": key, "id": group, "label": labels.get(group, group),
                           "track": next(iter(tracks)) if len(tracks) == 1 else "mixed",
                           "task_count": len({r["task_id"] for r in rows}),
                           "rows": [project(row, BREAKDOWN_FIELDS) for row in _board(compute_leaderboard_metrics(rows, pricing_table=pricing), rows)["rows"]]})
    return output


def _errors(records):
    counts = Counter()
    for rec in records:
        messages = rec.get("tool_error_messages") or []
        by_reason = (rec.get("cra_diagnostics") or {}).get("error_reason_buckets") or rec.get("error_reason_buckets") or {}
        if messages:
            counts.update(classify_error_bucket(str(msg)) for msg in messages)
        elif isinstance(by_reason, dict):
            for reason, count in by_reason.items():
                if isinstance(count, int) and count > 0:
                    counts[classify_error_bucket(reason)] += count
    return dict(sorted(counts.items()))


def _diagnostics(records, pricing):
    raw = compute_diagnostics_panels(records, pricing_table=pricing)
    panels = {k: {} for k in ("token_attribution", "time_breakdown", "stability_and_errors")}
    for contender, trials in sorted(_by_contender(records).items()):
        good = [r for r in trials if valid(r)]
        usage = [r for r in good if not is_usage_missing(r)]
        tokens = {f"{key}_total": total(numbers(usage, key)) for key in TOKEN_FIELDS}
        cache_parts = [tokens[f"{key}_total"] for key in TOKEN_FIELDS[:3]]
        cache_denom = sum(n or 0 for n in cache_parts)
        peak = numbers(usage, "peak_context_tokens")
        panels["token_attribution"][contender] = {
            "runs": len(good), **tokens,
            "effective_tokens_total": total(numbers(usage, "effective_tokens")),
            "effective_cost_usd_total": _cost_sum(usage, complete=True),
            "schema_tokens_p50": pct(numbers(good, "schema_tokens"), 50),
            "skill_tokens_p50": pct(numbers(good, "skill_tokens"), 50),
            "peak_context_tokens_p50": pct(peak, 50), "peak_context_tokens_p90": pct(peak, 90),
            "cache_hit_ratio": cache_parts[1] / cache_denom if cache_parts[1] is not None and cache_denom else None,
        }
        walls = [n for r in good if (n := wall(r)) is not None]
        tool_execs = []
        for rec in good:
            duration = number(rec.get("tool_exec_s"))
            steps = rec.get("tool_durations_ms") or rec.get("step_latency_ms")
            if (duration is None or duration == 0) and isinstance(steps, list) and steps:
                duration = sum(steps) / 1000
            if duration is not None:
                tool_execs.append(duration)
        panels["time_breakdown"][contender] = {
            "wall_p50_s": pct(walls, 50), "wall_p90_s": pct(walls, 90), "tool_exec_mean_s": avg(tool_execs),
            **{f"{prefix}_mean_s": avg(numbers(good, f"{prefix}_s")) for prefix in ("browser_boot", "llm_wait", "post_read")},
            **{f"{key}_mean": avg(numbers(good, key)) for key in ("turns", "tool_calls")},
        }
        tool_errors = total(numbers(trials, "tool_errors"))
        calls = total(numbers(trials, "tool_calls"))
        panels["stability_and_errors"][contender] = {
            "runs": len(trials), "clean_pass_rate": sum(map(is_clean_pass, good)) / len(good) if good else None,
            "timeouts": sum(bool(r.get("timed_out")) for r in trials), "violations": sum(map(is_violation, trials)),
            "yellow_flags": sum(map(yellow, trials)), "infra_errors": sum(map(is_infra_error, trials)),
            "tool_errors_total": tool_errors, "tool_error_rate": tool_errors / calls if tool_errors is not None and calls else None,
            "error_buckets": _errors(trials),
        }
        for panel, by_contender in panels.items():
            value = raw[panel].get(contender, {})
            if panel == "time_breakdown" and _cost_sum(good, complete=True) is None and value:
                value["ops_actual_cost_usd_per_pass"] = None
            by_contender[contender]["raw_panel"] = value
    return {**panels, "code_change_attribution": raw["code_change_attribution"]}


def _pareto(boards):
    output = []
    for board, values in boards.items():
        for axis, (key, label) in AXES.items():
            points = [{**project(r, SEAT_FIELDS), "x": r[key], "pass_rate": r["pass_rate"],
                       "efficiency_eligible": r["efficiency_eligible"], "on_frontier": False} for r in values["rows"]]
            eligible = [p for p in points if p["efficiency_eligible"] and p["x"] is not None and p["pass_rate"] is not None]
            for point in eligible:
                x, y = point["x"], point["pass_rate"]
                point["on_frontier"] = not any(p["x"] <= x and p["pass_rate"] >= y and (p["x"] < x or p["pass_rate"] > y) for p in eligible)
            output.append({"board": board, "axis": axis, "x_label": label, "points": points})
    return output


def _matrix(records, metadata):
    contenders = {}
    groups = defaultdict(list)
    for rec in records:
        cont = rec["contender"]
        contenders.setdefault(cont, seat(rec))
        groups[rec["task_id"], cont].append(rec)
    columns = sorted(contenders, key=lambda c: (contenders[c]["seat_type"] != "main", c))
    matrix_contenders = [{"id": c, **project(contenders[c], SEAT_FIELDS[1:])} for c in columns]
    tasks, cells = [], []
    for tid, meta in sorted(metadata.items()):
        row = []
        main_valid = main_passed = 0
        for cont in columns:
            trials = groups.get((tid, cont))
            if not trials:
                row.append(None)
                continue
            n = sum(map(valid, trials))
            passed = sum(map(is_clean_pass, trials))
            if contenders[cont]["seat_type"] == "main":
                main_valid += n
                main_passed += passed
            row.append([len(trials), n, passed, sum(bool(r.get("timed_out")) for r in trials),
                        sum(map(is_violation, trials)), sum(map(yellow, trials)), sum(map(is_infra_error, trials)),
                        sum(map(is_task_broken, trials)), sum(map(is_skipped, trials)),
                        avg([v for r in trials if valid(r) and (v := wall(r)) is not None]),
                        avg(numbers((r for r in trials if valid(r) and not is_usage_missing(r)), "effective_cost_usd"))])
        rate = main_passed / main_valid if main_valid else None
        tasks.append({**meta, "main_solve_rate": rate, "main_passed": main_passed, "main_valid": main_valid,
                      "discrimination": 4 * rate * (1 - rate) if rate is not None else None})
        cells.append(row)
    return tasks, {"contenders": matrix_contenders, "cells": cells}


def build_analytics(run, records, catalog, pricing):
    subsets = select_boards(records)
    summary = aggregate_runs(records, ssot_input_sha256=run.sha256, pricing_table=pricing)
    boards = {key: _board(summary[key], subsets[key]) for key in HISTORY_BOARDS}
    track2 = boards["track2_devtools_debug"]
    track2["na_contenders"] = summary["track2_devtools_debug"]["na_contenders"]
    samples = _by_contender(subsets["track1_general_web"])
    for row in track2["na_contenders"]:
        track2["rows"].append(_na_row(samples[row["contender"]][0], row["reason"]))
    _partition_rows(track2)
    boards["combined_core"] = _combined_core(subsets["combined_core"], (boards["track1_general_web"], track2), pricing)
    boards = {key: boards[key] for key in subsets}
    metadata = {
        r["task_id"]: {
            **catalog.public_meta(r),
            **{k: r[k] for k in ("timeout_s", "token_budget") if r.get(k) is not None},
        }
        for r in records
    }
    tasks, matrix = _matrix(records, metadata)
    return {
        "p0_circuit_breaker": summary["p0_circuit_breaker"], "leaderboards": boards,
        "breakdowns": _breakdowns(subsets["combined_core"], metadata, pricing),
        "diagnostics": _diagnostics(records, pricing), "pareto": _pareto(boards), "tasks": tasks, "matrix": matrix,
    }


def headlines(boards):
    results = {}
    for name in HISTORY_BOARDS:
        rows = boards[name]["rows"]
        active = [r for r in rows if r["valid_total"]]
        costs, times = numbers(active, "actual_cost_usd_per_pass"), numbers(active, "capped_time_per_pass_s")
        results[name] = {
            "top_contender": active[0]["contender"] if active else None,
            "top_pass_rate": active[0]["pass_rate"] if active else None,
            "median_cost_usd_per_pass": median(costs) if costs else None,
            "median_capped_time_s": median(times) if times else None,
            "rows": [project(row, HEADLINE_FIELDS) for row in rows],
        }
    return results


def _task_hashes(records):
    hashes = defaultdict(set)
    for r in records:
        digest = r.get("task_sha256") or r.get("task_spec_sha256")
        if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdefABCDEF" for c in digest):
            hashes[r["task_id"]].add(digest.lower())
    return hashes


def common_intersection(runs):
    """Re-score identical viable task and contender sets for each history board."""
    output = {}
    for name in HISTORY_BOARDS:
        inputs = [(slug, select_boards(records)[name], pricing) for slug, records, pricing in runs]
        active = [{r["contender"] for r in records if not is_skipped(r)} for _, records, _ in inputs]
        contenders = set.intersection(*active) if active else set()
        valid_sets = []
        for _, records, _ in inputs:
            broken = {r["task_id"] for r in records if is_task_broken(r)}
            by_seat = defaultdict(set)
            for r in records:
                if valid(r) and r["task_id"] not in broken:
                    by_seat[r["contender"]].add(r["task_id"])
            valid_sets.extend(by_seat[c] for c in contenders)
        common = set.intersection(*valid_sets) if valid_sets else set()
        hashes = [_task_hashes(records) for _, records, _ in inputs]
        common = {tid for tid in common if len(set.union(*(h[tid] for h in hashes))) <= 1}
        verified = bool(common) and all(h[tid] for h in hashes for tid in common)
        rows = {}
        for slug, records, pricing in inputs:
            filtered = [r for r in records if r["task_id"] in common and r["contender"] in contenders]
            board = _board(compute_leaderboard_metrics(filtered, pricing_table=pricing), filtered)
            rows[slug] = [project(row, HEADLINE_FIELDS) for row in board["rows"]]
        output[name] = {"task_ids": sorted(common), "task_count": len(common), "contenders": sorted(contenders),
                        "task_match_basis": "sha256_verified" if verified else "task_id_only", "by_run": rows}
    return output


def _deltas(old, new):
    old_rows = {r["contender"]: r for r in old if r["valid_total"]}
    new_rows = {r["contender"]: r for r in new if r["valid_total"]}
    result = []
    for c in sorted(old_rows.keys() & new_rows.keys()):
        row = {"contender": c}
        for key, field, delta, scale in (
            ("rank", "rank", "rank_delta", -1), ("pass_rate", "pass_rate", "pass_rate_delta_pp", 100),
            ("time", AXES["time"][0], "time_delta_s", 1), ("cost", AXES["cost"][0], "cost_delta_usd", 1),
            ("tokens", AXES["tokens"][0], "tokens_delta", 1),
        ):
            lo, hi = old_rows[c][field], new_rows[c][field]
            row.update({f"{key}_from": lo, f"{key}_to": hi, delta: round((hi - lo) * scale, 10) if None not in (lo, hi) else None})
        result.append(row)
    return result


def sequential_deltas(entries, intersection):
    result = []
    for old, new in zip(entries, entries[1:]):
        a, b = old["slug"], new["slug"]
        changes = []
        for name, lo, hi in (
            ("suite", old["detected_suite"], new["detected_suite"]),
            ("model", old["model_display_name"], new["model_display_name"]),
            ("profile", old["profile"], new["profile"]), ("git SHA", old["git_sha"], new["git_sha"]),
            *((key, old["environment"][key], new["environment"][key]) for key in old["environment"] if key != "contender_fingerprints"),
            ("pricing version", old["pricing"]["version"], new["pricing"]["version"]),
        ):
            if lo != hi:
                changes.append(f"{name}: {lo if lo is not None else 'unavailable'} -> {hi if hi is not None else 'unavailable'}")
        if old["environment"]["contender_fingerprints"] != new["environment"]["contender_fingerprints"]:
            changes.append("Contender fingerprints changed")
        result.append({"from_slug": a, "to_slug": b, "from_label": old["label"], "to_label": new["label"],
                       "context_changes": changes,
                       "full_suite": {name: _deltas(old["headline"][name]["rows"], new["headline"][name]["rows"]) for name in HISTORY_BOARDS},
                       "common_intersection": {name: _deltas(intersection[name]["by_run"][a], intersection[name]["by_run"][b]) for name in HISTORY_BOARDS}})
    return result
