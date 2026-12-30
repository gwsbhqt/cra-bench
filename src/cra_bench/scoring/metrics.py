"""Anti-bias human-readable metrics system & 4-group engineering diagnostics.

Implements the exact mathematical definitions from Cra Browser Bench architecture:
1. Primary sort key: ``Clean Pass Rate`` (``pass_rate``) over the **shared valid task set**
   (excluding ``task_broken`` globally and preventing silent denominator drift from per-contender
   ``infra_error``), plus dynamic relative grayout gate:
   ineligible for efficiency ranking if ``pass_rate < max(0.30, 0.70 * max_board_pass_rate)``
   OR ``pass_clean_count < 5``.
2. ``Wall Time / Solved*`` (``capped_time_per_pass_s``):
   Bills **Cold E2E wall time** (``browser_boot_s + agent_wall_s``, falling back to ``total_s``)
   with anti-fast-fail capping:
   (sum(t_i for pass) + sum(max(t_i, timeout_s_i) for fail)) / pass_clean_count.
3. ``Billed Tokens / Solved*`` (``capped_tokens_per_pass``):
   Converts ``input / cache_read / cache_write / output`` into equivalent input tokens using
   model pricing table; failed runs capped at frozen per-task ``max(B_i, token_budget_i)``
   (IIA-preserving: no peer-dependent ``P90``); flags ``usage_missing`` runs rather than
   awarding free ``$0`` / ``0 tokens``.
4. ``Paired Efficiency vs Baseline`` (``pairwise_efficiency``):
   Direct ratio + ``paired_bootstrap_ratio_ci`` 95% CI on the exact intersection of tasks
   reliably passed by both contender & baseline (never ``any(pass)`` with pass-only mean),
   annotated with intersection size and warning when ``intersection < 0.70 * leader_passes``.
5. Secondary 4-group diagnostic panels (Token Attribution, Time Breakdown, Stability & Errors,
   and 2x2 Code-Change Attribution).
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ModelPricing:
    """Frozen token billing weights relative to uncached input token price."""

    family: str
    price_in_per_million_usd: float
    w_in: float = 1.0
    w_cr: float = 0.10
    w_cw: float = 1.25
    w_out: float = 4.0


DEFAULT_PRICING_FAMILIES: dict[str, ModelPricing] = {
    "deepseek": ModelPricing("deepseek", price_in_per_million_usd=0.28, w_in=1.0, w_cr=0.10, w_cw=0.0, w_out=4.0),
    "anthropic": ModelPricing("anthropic", price_in_per_million_usd=3.00, w_in=1.0, w_cr=0.10, w_cw=1.25, w_out=5.0),
    "openai": ModelPricing("openai", price_in_per_million_usd=2.50, w_in=1.0, w_cr=0.25, w_cw=0.0, w_out=4.0),
    "google": ModelPricing("google", price_in_per_million_usd=1.25, w_in=1.0, w_cr=0.25, w_cw=0.0, w_out=5.0),
    "default": ModelPricing("default", price_in_per_million_usd=1.00, w_in=1.0, w_cr=0.10, w_cw=1.25, w_out=4.0),
}


class PricingTable:
    """Loads optional pricing configuration and resolves billing weights per model."""

    def __init__(
        self,
        entries: dict[str, ModelPricing] | None = None,
        version: str = "builtin-v1",
    ) -> None:
        self.version = version
        self.entries: dict[str, ModelPricing] = dict(DEFAULT_PRICING_FAMILIES)
        if entries:
            self.entries.update(entries)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PricingTable":
        version = str(data.get("version", "custom-v1"))
        models_raw = data.get("models") if isinstance(data.get("models"), dict) else data
        entries: dict[str, ModelPricing] = {}
        for key, spec in models_raw.items():
            if not isinstance(spec, dict) or "price_in_per_million_usd" not in spec:
                continue
            entries[str(key).lower()] = ModelPricing(
                family=str(key).lower(),
                price_in_per_million_usd=float(spec["price_in_per_million_usd"]),
                w_in=float(spec.get("w_in", 1.0)),
                w_cr=float(spec.get("w_cr", 0.10)),
                w_cw=float(spec.get("w_cw", 1.25)),
                w_out=float(spec.get("w_out", 4.0)),
            )
        return cls(entries=entries, version=version)

    @classmethod
    def from_yaml_file(cls, path: Path) -> "PricingTable":
        text = path.read_text(encoding="utf-8")
        try:
            import yaml  # type: ignore

            loaded = yaml.safe_load(text) or {}
            if isinstance(loaded, dict):
                return cls.from_dict(loaded)
        except ImportError:
            pass
        return cls()

    def resolve(self, model_name: str | None) -> ModelPricing:
        key = (model_name or "").strip().lower()
        if key in self.entries:
            return self.entries[key]
        for fam, pricing in self.entries.items():
            if fam != "default" and fam in key:
                return pricing
        if any(k in key for k in ("claude", "sonnet", "opus", "haiku")):
            return self.entries["anthropic"]
        if any(k in key for k in ("gpt", "o1", "o3", "o4")):
            return self.entries["openai"]
        if "gemini" in key:
            return self.entries["google"]
        return self.entries["default"]


def compute_effective_tokens(
    *,
    input_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    output_tokens: int = 0,
    pricing: ModelPricing | None = None,
) -> tuple[int, float]:
    """Convert raw 4-component usage into equivalent uncached input tokens and USD cost."""
    p = pricing or DEFAULT_PRICING_FAMILIES["default"]
    eff = round(
        p.w_in * max(0, int(input_tokens))
        + p.w_cr * max(0, int(cache_read_tokens))
        + p.w_cw * max(0, int(cache_write_tokens))
        + p.w_out * max(0, int(output_tokens))
    )
    cost_usd = (eff / 1_000_000.0) * p.price_in_per_million_usd
    return (int(eff), float(cost_usd))


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolated percentile in [0, 100]."""
    if not values:
        return 0.0
    xs = sorted(float(v) for v in values)
    if len(xs) == 1:
        return xs[0]
    rank = (max(0.0, min(100.0, pct)) / 100.0) * (len(xs) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return xs[lo]
    frac = rank - lo
    return xs[lo] + frac * (xs[hi] - xs[lo])


def _resolve_effective_tokens_and_cost(
    rec: dict[str, Any],
    pricing_table: PricingTable,
) -> tuple[float, float]:
    """Return (effective_tokens, cost_usd) for a RunRecord."""
    pricing = pricing_table.resolve(str(rec.get("model_display_name") or rec.get("model") or ""))
    raw_sum = (
        int(rec.get("input_tokens", 0) or 0)
        + int(rec.get("cache_read_tokens", 0) or 0)
        + int(rec.get("cache_write_tokens", 0) or 0)
        + int(rec.get("output_tokens", 0) or 0)
    )
    eff_val = rec.get("effective_tokens")
    cost_val = rec.get("effective_cost_usd")

    if eff_val is not None and (float(eff_val) > 0.0 or raw_sum == 0):
        eff = float(eff_val)
        cost = (
            float(cost_val)
            if cost_val is not None and float(cost_val) > 0.0
            else (eff / 1_000_000.0) * pricing.price_in_per_million_usd
        )
        return (eff, cost)
    if raw_sum > 0:
        eff_int, cost = compute_effective_tokens(
            input_tokens=int(rec.get("input_tokens", 0) or 0),
            cache_read_tokens=int(rec.get("cache_read_tokens", 0) or 0),
            cache_write_tokens=int(rec.get("cache_write_tokens", 0) or 0),
            output_tokens=int(rec.get("output_tokens", 0) or 0),
            pricing=pricing,
        )
        if cost_val is not None and float(cost_val) > 0.0:
            cost = float(cost_val)
        return (float(eff_int), cost)
    return (0.0, 0.0)


def is_skipped(rec: dict[str, Any]) -> bool:
    return str(rec.get("status", "")).upper() == "SKIPPED"


def is_task_broken(rec: dict[str, Any]) -> bool:
    return (
        str(rec.get("status", "")).upper() == "TASK_BROKEN"
        or bool(rec.get("task_broken", False))
        or bool(rec.get("excluded_from_denominator", False))
    )


def is_infra_error(rec: dict[str, Any]) -> bool:
    return (
        bool(rec.get("infra_error"))
        or str(rec.get("status", "")).upper() == "INFRA_ERROR"
    )


def is_usage_missing(rec: dict[str, Any]) -> bool:
    """Detect completed runs with missing/zero LLM token usage (P1-03).

    A completed run with ``turns > 0`` and zero reported tokens across all usage fields
    must NEVER be awarded free ``$0`` / ``0 tokens`` cost.
    """
    if bool(rec.get("usage_missing", False)):
        return True
    if is_skipped(rec) or is_task_broken(rec) or is_infra_error(rec):
        return False
    turns = int(rec.get("turns", 0) or 0)
    if turns <= 0:
        return False
    raw_in = int(rec.get("input_tokens", 0) or 0)
    raw_out = int(rec.get("output_tokens", 0) or 0)
    raw_cr = int(rec.get("cache_read_tokens", 0) or 0)
    raw_cw = int(rec.get("cache_write_tokens", 0) or 0)
    eff_val = float(rec.get("effective_tokens", 0.0) or 0.0)
    return (
        raw_in == 0
        and raw_out == 0
        and raw_cr == 0
        and raw_cw == 0
        and eff_val <= 0.0
    )


def resolve_cold_e2e_wall_s(rec: dict[str, Any]) -> float:
    """Compute canonical Cold E2E wall time: ``browser_boot_s + agent_wall_s`` (P0-05).

    Falls back cleanly to ``total_s`` when split timing fields are missing/zero.
    """
    boot_s = max(0.0, float(rec.get("browser_boot_s") or 0.0))
    has_agent = ("agent_wall_s" in rec and rec["agent_wall_s"] is not None) or (
        "wall_s" in rec and rec["wall_s"] is not None
    )
    if has_agent:
        raw_agent = rec["agent_wall_s"] if rec.get("agent_wall_s") is not None else rec.get("wall_s")
        agent_wall = max(0.0, float(raw_agent or 0.0))
        if agent_wall == 0.0 and boot_s == 0.0 and float(rec.get("total_s") or 0.0) > 0.0:
            return max(0.0, float(rec["total_s"]))
        return boot_s + agent_wall
    return max(0.0, float(rec.get("total_s") or 0.0))


def is_clean_pass(rec: dict[str, Any]) -> bool:
    """Strict fail-closed clean-pass definition (P0-04, P0-08)."""
    if is_skipped(rec) or is_task_broken(rec) or is_infra_error(rec):
        return False
    if rec.get("timed_out"):
        return False
    if str(rec.get("anti_cheat_tier", "green")).lower() in ("red", "audit_error"):
        return False
    jv = rec.get("judge_verdict")
    if isinstance(jv, dict):
        v_str = str(jv.get("verdict", "")).upper()
        if (
            jv.get("cheat_detected")
            or jv.get("judge_error")
            or v_str in ("FAIL", "CHEAT", "DISPUTED", "BAD_TASK", "JUDGE_ERROR")
            or v_str.startswith("JUDGE_ERROR:")
        ):
            return False
    elif isinstance(jv, str):
        v_str = jv.strip().upper()
        if v_str in ("FAIL", "CHEAT", "DISPUTED", "BAD_TASK", "JUDGE_ERROR") or v_str.startswith("JUDGE_ERROR:"):
            return False
    if "pass_clean" in rec:
        return bool(rec["pass_clean"])
    return bool(rec.get("pass_raw", False))


def is_violation(rec: dict[str, Any]) -> bool:
    if str(rec.get("anti_cheat_tier", "green")).lower() == "red":
        return True
    if rec.get("violation_codes"):
        return True
    jv = rec.get("judge_verdict")
    if isinstance(jv, dict) and (jv.get("cheat_detected") or str(jv.get("verdict", "")).upper() == "CHEAT"):
        return True
    if isinstance(jv, str) and jv.strip().upper() == "CHEAT":
        return True
    return False


def compute_task_token_caps(
    records: list[dict[str, Any]],
    pricing_table: PricingTable,  # noqa: ARG001 - preserved for signature compatibility
) -> dict[str, float]:
    """Return frozen per-task ``token_budget`` penalty floor (P1-02, IIA-preserving).

    Never depends on peer contenders' ``P90`` so adding or removing a contender
    cannot alter another contender's billed token score.
    """
    task_budgets: dict[str, float] = {}
    for rec in records:
        if is_skipped(rec) or is_task_broken(rec) or is_infra_error(rec):
            continue
        tid = str(rec.get("task_id", ""))
        if not tid:
            continue
        budget = float(rec.get("token_budget", 120_000) or 120_000.0)
        task_budgets[tid] = max(task_budgets.get(tid, 0.0), budget)
    return task_budgets


def deduplicate_records(
    records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically deduplicate repeated runs sharing ``(contender, task_id, repeat_key)``.

    Keeps the latest record (by ``created_at`` timestamp if present, otherwise last occurrence
    in input order). Distinct ``repeat_idx`` or distinct ``run_id`` values are preserved as
    multi-repeat samples for explicit per-task aggregation.
    """
    latest_by_key: dict[tuple[str, str, str], tuple[str, int, dict[str, Any]]] = {}
    order: list[tuple[str, str, str]] = []
    duplicate_count = 0

    for idx, rec in enumerate(records):
        cont = str(rec.get("contender", "unknown"))
        tid = str(rec.get("task_id", ""))
        if rec.get("repeat_idx") is not None:
            rep_key = f"rep:{int(rec['repeat_idx'])}"
        elif rec.get("run_id"):
            rep_key = f"run:{str(rec['run_id'])}"
        else:
            rep_key = f"slot:{idx}"

        key = (cont, tid, rep_key)
        ts = str(rec.get("created_at") or "")
        if key not in latest_by_key:
            latest_by_key[key] = (ts, idx, rec)
            order.append(key)
        else:
            duplicate_count += 1
            prev_ts, prev_idx, _ = latest_by_key[key]
            # Prefer newer ISO timestamp if both present; otherwise later record wins
            if (ts and prev_ts and ts >= prev_ts) or (not ts or not prev_ts) or idx > prev_idx:
                latest_by_key[key] = (ts, idx, rec)

    deduped = [latest_by_key[k][2] for k in order]
    return (deduped, duplicate_count)


def compute_mcnemar_p_value(b_only_first: int, c_only_second: int) -> float:
    """Exact two-sided binomial McNemar p-value for paired pass/fail comparison."""
    n = b_only_first + c_only_second
    if n == 0:
        return 1.0
    k = min(b_only_first, c_only_second)
    tail = sum(math.comb(n, i) for i in range(0, k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def paired_bootstrap_ratio_ci(
    contender_vals: list[float],
    baseline_vals: list[float],
    *,
    n_resamples: int = 1000,
    seed: int = 42,
) -> tuple[float, float]:
    """Compute paired bootstrap 95% confidence interval for sum(contender)/sum(baseline)."""
    n = min(len(contender_vals), len(baseline_vals))
    if n == 0:
        return (1.0, 1.0)
    rng = random.Random(seed)
    ratios: list[float] = []
    for _ in range(n_resamples):
        idxs = [rng.randrange(n) for _ in range(n)]
        c_sum = sum(contender_vals[i] for i in idxs)
        b_sum = sum(baseline_vals[i] for i in idxs)
        if b_sum > 0:
            ratios.append(c_sum / b_sum)
    if not ratios:
        return (1.0, 1.0)
    return (round(percentile(ratios, 2.5), 4), round(percentile(ratios, 97.5), 4))


@dataclass
class ContenderMetrics:
    contender: str
    contender_tier: str
    seat_type: str
    protocol_mode: str
    protocol_badge: str
    valid_total: int
    pass_clean_count: int
    pass_rate: float
    efficiency_eligible: bool
    grayout_reason: str | None
    capped_time_per_pass_s: float | None
    capped_tokens_per_pass: float | None
    actual_cost_usd_per_pass: float | None
    raw_time_per_pass_s: float | None
    raw_tokens_per_pass: float | None
    timeouts: int
    violations: int
    infra_errors: int
    skipped: bool = False
    execution_mode: str = "std"
    task_broken_count: int = 0
    raw_valid_total: int = 0
    usage_missing: bool = False
    usage_missing_count: int = 0
    pairwise_time_ratio: float | None = None
    pairwise_token_ratio: float | None = None
    pairwise_time_ratio_ci: tuple[float, float] | None = None
    pairwise_token_ratio_ci: tuple[float, float] | None = None
    pairwise_intersection_count: int = 0
    pairwise_small_intersection_warning: bool = False
    mcnemar_p_value: float | None = None
    app_git_sha: str = ""
    skill_sha256: str = ""
    mcp_schema_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "contender": self.contender,
            "contender_tier": self.contender_tier,
            "seat_type": self.seat_type,
            "execution_mode": self.execution_mode,
            "protocol_mode": self.protocol_mode,
            "protocol_badge": self.protocol_badge,
            "valid_total": self.valid_total,
            "raw_valid_total": self.raw_valid_total,
            "pass_clean_count": self.pass_clean_count,
            "pass_rate": round(self.pass_rate, 4),
            "efficiency_eligible": self.efficiency_eligible,
            "grayout_reason": self.grayout_reason,
            "capped_time_per_pass_s": None if self.capped_time_per_pass_s is None else round(self.capped_time_per_pass_s, 2),
            "capped_tokens_per_pass": None if self.capped_tokens_per_pass is None else round(self.capped_tokens_per_pass, 1),
            "actual_cost_usd_per_pass": None if self.actual_cost_usd_per_pass is None else round(self.actual_cost_usd_per_pass, 5),
            "raw_time_per_pass_s": None if self.raw_time_per_pass_s is None else round(self.raw_time_per_pass_s, 2),
            "raw_tokens_per_pass": None if self.raw_tokens_per_pass is None else round(self.raw_tokens_per_pass, 1),
            "timeouts": self.timeouts,
            "violations": self.violations,
            "infra_errors": self.infra_errors,
            "task_broken_count": self.task_broken_count,
            "usage_missing": self.usage_missing,
            "usage_missing_count": self.usage_missing_count,
            "skipped": self.skipped,
            "pairwise_efficiency": {
                "time_ratio": None if self.pairwise_time_ratio is None else round(self.pairwise_time_ratio, 3),
                "token_ratio": None if self.pairwise_token_ratio is None else round(self.pairwise_token_ratio, 3),
                "time_ratio_ci": list(self.pairwise_time_ratio_ci) if self.pairwise_time_ratio_ci is not None else None,
                "token_ratio_ci": list(self.pairwise_token_ratio_ci) if self.pairwise_token_ratio_ci is not None else None,
                "intersection_count": self.pairwise_intersection_count,
                "small_intersection_warning": self.pairwise_small_intersection_warning,
                "mcnemar_p_value": None if self.mcnemar_p_value is None else round(self.mcnemar_p_value, 4),
            },
            "fingerprints": {
                "app_git_sha": self.app_git_sha,
                "skill_sha256": self.skill_sha256,
                "mcp_schema_sha256": self.mcp_schema_sha256,
            },
        }


def resolve_execution_mode(
    contender: str,
    execution_mode: str = "",
) -> str:
    """Resolve canonical execution mode ('std' or 'repl') from record, CONTENDER_SPECS, or ID suffix."""
    explicit = (execution_mode or "").strip().lower()
    if explicit in ("std", "repl"):
        return explicit
    if contender:
        try:
            from cra_bench.harness.contenders import CONTENDER_SPECS

            spec = CONTENDER_SPECS.get(contender)
            if spec is not None:
                spec_mode = str(getattr(spec, "execution_mode", "") or "").strip().lower()
                if spec_mode in ("std", "repl"):
                    return spec_mode
        except Exception:
            pass
    cid = (contender or "").strip().lower()
    if cid.endswith("_repl"):
        return "repl"
    return "std"


def resolve_protocol_badge(
    protocol_mode: str,
    contender: str = "",
    image_channel: str = "",
) -> str:
    ic = (image_channel or "").lower()
    if not ic and contender:
        try:
            from cra_bench.harness.contenders import CONTENDER_SPECS

            spec = CONTENDER_SPECS.get(contender)
            if spec is not None:
                ic = str(getattr(spec, "image_channel", "") or "").lower()
        except Exception:
            pass
    if ic == "mcp_inline":
        return "[MCP Native Image Block]"
    if ic == "cli_read_plus1":
        return "[CLI Image Read +1 Turn]"
    pm = (protocol_mode or "").lower()
    cid = (contender or "").lower()
    if pm in ("native_mcp", "mcp") or (pm == "native-parity" and "mcp" in cid):
        return "[MCP Native Image Block]"
    if pm in ("cli_skill", "cli", "strict_bash", "strict-bash"):
        return "[CLI Image Read +1 Turn]"
    if any(k in cid for k in ("agent_browser_std", "ardia_repl", "egolite_repl", "_cli")):
        return "[CLI Image Read +1 Turn]"
    return "[MCP Native Image Block]"


def compute_leaderboard_metrics(
    records: list[dict[str, Any]],
    *,
    pricing_table: PricingTable | None = None,
    baseline_contender: str = "cra_mcp_std",
    min_pass_count_gate: int = 5,
    min_abs_pass_rate_gate: float = 0.30,
    relative_pass_rate_factor: float = 0.70,
    multi_rep_policy: str = "mean",
) -> dict[str, Any]:
    """Compute anti-bias 6-column leaderboard metrics across all contenders in a track.

    Enforces:
    - P0-04: Global exclusion of ``task_broken`` tasks + shared valid task set across active
      contenders (refusing silent denominator drift when a contender has ``infra_error``).
    - P0-05: Cold E2E wall time (``browser_boot_s + agent_wall_s``, fallback ``total_s``).
    - P1-02: Frozen per-task ``token_budget`` penalty floor (IIA-preserving, no ``P90``).
    - P1-03: Zero/missing LLM usage detection (``usage_missing=True``, never free ``$0``).
    - P1-04: Deterministic deduplication + explicit per-task multi-rep aggregation (never
      ``any(pass)`` with pass-only mean) + ``paired_bootstrap_ratio_ci`` 95% CIs.
    """
    pt = pricing_table or PricingTable()
    deduped, duplicate_records_deduped = deduplicate_records(records)
    task_caps = compute_task_token_caps(deduped, pt)

    by_contender: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_task_ids: set[str] = set()
    broken_task_ids: set[str] = set()

    for rec in deduped:
        cont = str(rec.get("contender", "unknown"))
        tid = str(rec.get("task_id", ""))
        by_contender[cont].append(rec)
        if tid:
            all_task_ids.add(tid)
            if is_task_broken(rec):
                broken_task_ids.add(tid)

    non_broken_task_ids = all_task_ids - broken_task_ids

    # Determine active (non-fully-skipped) contenders and their valid non-broken task sets
    active_contenders: list[str] = []
    contender_valid_tids: dict[str, set[str]] = {}
    per_contender_infra_errors: dict[str, int] = {}
    per_contender_task_broken: dict[str, int] = {}

    for cont, runs in by_contender.items():
        skipped_all = all(is_skipped(r) for r in runs)
        infra_cnt = sum(1 for r in runs if is_infra_error(r))
        broken_cnt = sum(1 for r in runs if is_task_broken(r))
        per_contender_infra_errors[cont] = infra_cnt
        per_contender_task_broken[cont] = broken_cnt
        valid_tids = {
            str(r.get("task_id", ""))
            for r in runs
            if str(r.get("task_id", "")) in non_broken_task_ids
            and not is_skipped(r)
            and not is_task_broken(r)
            and not is_infra_error(r)
        }
        contender_valid_tids[cont] = valid_tids
        if not skipped_all:
            active_contenders.append(cont)

    if active_contenders:
        shared_valid_task_ids = set.intersection(
            *(contender_valid_tids[c] for c in active_contenders)
        )
    else:
        shared_valid_task_ids = set()

    per_contender_missing_tasks: dict[str, list[str]] = {
        c: sorted(non_broken_task_ids - contender_valid_tids[c])
        for c in active_contenders
    }
    disjoint_valid_sets = len(active_contenders) >= 2 and len(shared_valid_task_ids) == 0
    matrix_complete = (
        bool(active_contenders)
        and bool(non_broken_task_ids)
        and not disjoint_valid_sets
        and all(
            len(per_contender_missing_tasks[c]) == 0 and per_contender_infra_errors[c] == 0
            for c in active_contenders
        )
    )
    distinct_valid_sizes = {len(contender_valid_tids[c]) for c in active_contenders}
    denominator_drift_detected = (
        disjoint_valid_sets
        or len(distinct_valid_sizes) > 1
        or (bool(active_contenders) and len(shared_valid_task_ids) < len(non_broken_task_ids))
    )

    # Always enforce the shared valid task set across active contenders — NEVER silently
    # fall back to scoring on disjoint denominators when shared_valid_task_ids is empty (P0-A).
    use_shared_set = len(active_contenders) >= 2

    prelim: dict[str, ContenderMetrics] = {}
    passed_task_stats: dict[str, dict[str, tuple[float, float | None]]] = {}
    task_pass_map: dict[str, dict[str, bool]] = {}
    total_usage_missing_runs = 0

    for cont, runs in by_contender.items():
        sample_rec = runs[0]
        tier = str(sample_rec.get("contender_tier", "os_core_5"))
        seat = str(sample_rec.get("seat_type", "main"))
        exec_mode = resolve_execution_mode(cont, str(sample_rec.get("execution_mode") or ""))
        pm = str(sample_rec.get("protocol_mode") or sample_rec.get("harness_mode") or "native_mcp")
        badge = resolve_protocol_badge(pm, cont, str(sample_rec.get("image_channel") or ""))

        skipped_all = all(is_skipped(r) for r in runs)
        infra_errors = per_contender_infra_errors[cont]
        task_broken_cnt = per_contender_task_broken[cont]

        raw_valid_runs = [
            r for r in runs
            if str(r.get("task_id", "")) in non_broken_task_ids
            and not is_skipped(r)
            and not is_task_broken(r)
            and not is_infra_error(r)
        ]

        # Restrict to shared valid task set when comparing multiple active contenders
        if use_shared_set and not skipped_all:
            eval_runs = [r for r in raw_valid_runs if str(r.get("task_id", "")) in shared_valid_task_ids]
        else:
            eval_runs = raw_valid_runs

        # Group by task_id for deterministic per-task aggregation (P1-04)
        runs_by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in eval_runs:
            runs_by_task[str(r.get("task_id", ""))].append(r)

        valid_total = len(runs_by_task)
        raw_valid_total = len(contender_valid_tids[cont])
        effective_pass_sum = 0.0
        strict_pass_tasks = 0
        timeouts = 0
        violations = 0
        usage_missing_count = 0

        capped_time_sum = 0.0
        raw_time_sum = 0.0
        capped_token_sum = 0.0
        raw_token_sum = 0.0
        actual_cost_sum = 0.0
        token_valid_pass_sum = 0.0
        has_any_token_valid_run = False

        cur_passed_stats: dict[str, tuple[float, float | None]] = {}
        cur_task_pass_map: dict[str, bool] = {}

        for tid in sorted(runs_by_task.keys()):
            reps = runs_by_task[tid]
            if multi_rep_policy == "latest":
                reps = [reps[-1]]

            k = len(reps)
            rep_passes = 0
            rep_capped_time = 0.0
            rep_raw_time = 0.0
            rep_capped_tok = 0.0
            rep_raw_tok = 0.0
            rep_cost_usd = 0.0
            rep_tok_valid_count = 0
            rep_tok_valid_passes = 0

            for r in reps:
                cold_wall_s = resolve_cold_e2e_wall_s(r)
                timeout_s = float(r.get("timeout_s", 180.0))
                b_cap = task_caps.get(tid, float(r.get("token_budget", 120_000.0)))
                u_missing = is_usage_missing(r)
                if u_missing:
                    usage_missing_count += 1
                    total_usage_missing_runs += 1

                if r.get("timed_out"):
                    timeouts += 1
                if is_violation(r):
                    violations += 1

                passed = is_clean_pass(r)
                rep_raw_time += cold_wall_s
                if passed:
                    rep_passes += 1
                    rep_capped_time += cold_wall_s
                else:
                    rep_capped_time += max(cold_wall_s, timeout_s)

                if not u_missing:
                    eff_tok, cost_usd = _resolve_effective_tokens_and_cost(r, pt)
                    rep_tok_valid_count += 1
                    has_any_token_valid_run = True
                    rep_raw_tok += eff_tok
                    rep_cost_usd += cost_usd
                    if passed:
                        rep_tok_valid_passes += 1
                        rep_capped_tok += eff_tok
                    else:
                        # P1-02: frozen per-task token_budget floor (IIA-preserving)
                        rep_capped_tok += max(eff_tok, b_cap)

            task_pass_rate = rep_passes / k
            task_all_passed = rep_passes == k
            effective_pass_sum += task_pass_rate
            if task_all_passed:
                strict_pass_tasks += 1

            # P1-04: NEVER use any(pass) with pass-only mean!
            # A task counts as passed in McNemar / paired efficiency only when ALL repeats passed,
            # and its paired wall/token stats average across all repeats of that task.
            cur_task_pass_map[tid] = task_all_passed
            if task_all_passed:
                mean_wall = rep_raw_time / k
                mean_tok = (rep_raw_tok / rep_tok_valid_count) if rep_tok_valid_count == k else None
                cur_passed_stats[tid] = (mean_wall, mean_tok)

            capped_time_sum += rep_capped_time / k
            raw_time_sum += rep_raw_time / k
            if rep_tok_valid_count > 0:
                capped_token_sum += rep_capped_tok / rep_tok_valid_count
                raw_token_sum += rep_raw_tok / rep_tok_valid_count
                actual_cost_sum += rep_cost_usd / rep_tok_valid_count
                token_valid_pass_sum += rep_tok_valid_passes / rep_tok_valid_count

        pass_rate = (effective_pass_sum / valid_total) if valid_total > 0 else 0.0
        capped_t = (capped_time_sum / effective_pass_sum) if effective_pass_sum > 0 else None
        raw_t = (raw_time_sum / effective_pass_sum) if effective_pass_sum > 0 else None

        # P1-C: Never award $0 / 0 tokens or discount missing-usage failures; emit None whenever
        # any valid run for this contender is missing token usage.
        if usage_missing_count == 0 and has_any_token_valid_run and token_valid_pass_sum > 0:
            capped_b: float | None = capped_token_sum / token_valid_pass_sum
            raw_b: float | None = raw_token_sum / token_valid_pass_sum
            cost_p: float | None = actual_cost_sum / token_valid_pass_sum
        else:
            capped_b = None
            raw_b = None
            cost_p = None

        passed_task_stats[cont] = cur_passed_stats
        task_pass_map[cont] = cur_task_pass_map

        prelim[cont] = ContenderMetrics(
            contender=cont,
            contender_tier=tier,
            seat_type=seat,
            execution_mode=exec_mode,
            protocol_mode=pm,
            protocol_badge=badge,
            valid_total=valid_total,
            raw_valid_total=raw_valid_total,
            pass_clean_count=strict_pass_tasks,
            pass_rate=pass_rate,
            efficiency_eligible=True,
            grayout_reason=None,
            capped_time_per_pass_s=capped_t,
            capped_tokens_per_pass=capped_b,
            actual_cost_usd_per_pass=cost_p,
            raw_time_per_pass_s=raw_t,
            raw_tokens_per_pass=raw_b,
            timeouts=timeouts,
            violations=violations,
            infra_errors=infra_errors,
            task_broken_count=task_broken_cnt,
            usage_missing=usage_missing_count > 0,
            usage_missing_count=usage_missing_count,
            skipped=skipped_all,
            app_git_sha=str(sample_rec.get("app_git_sha", "")),
            skill_sha256=str(sample_rec.get("skill_sha256", "")),
            mcp_schema_sha256=str(sample_rec.get("mcp_schema_sha256", "")),
        )

    # Dynamic relative grayout threshold
    max_pass_rate = max((m.pass_rate for m in prelim.values() if not m.skipped), default=0.0)
    leader_pass_count = max((m.pass_clean_count for m in prelim.values() if not m.skipped), default=0)
    dynamic_threshold = max(min_abs_pass_rate_gate, relative_pass_rate_factor * max_pass_rate)

    # Resolve baseline for pairwise efficiency ratio without silent auto-switching (P1-D)
    actual_baseline = baseline_contender
    baseline_metrics = prelim.get(actual_baseline)
    baseline_available = bool(
        baseline_metrics is not None
        and not baseline_metrics.skipped
        and baseline_metrics.pass_clean_count > 0
    )

    base_passed = passed_task_stats.get(actual_baseline, {}) if baseline_available else {}
    base_map = task_pass_map.get(actual_baseline, {}) if baseline_available else {}

    for cont, m in prelim.items():
        if m.skipped:
            m.efficiency_eligible = False
            m.grayout_reason = "SKIPPED (missing binary)"
            continue

        reasons: list[str] = []
        if m.pass_rate < dynamic_threshold - 1e-9:
            reasons.append(f"pass rate < {dynamic_threshold * 100:.1f}%")
        if m.pass_clean_count < min_pass_count_gate:
            reasons.append(f"solved < {min_pass_count_gate}")
        if m.usage_missing and m.capped_tokens_per_pass is None:
            reasons.append("usage_missing")
        if reasons:
            m.efficiency_eligible = False
            m.grayout_reason = f"Below eligibility gate ({', '.join(reasons)})"

        # Pairwise intersection efficiency ratio + paired_bootstrap_ratio_ci vs baseline (P1-04)
        cur_passed = passed_task_stats.get(cont, {})
        common_tasks = sorted(set(cur_passed.keys()) & set(base_passed.keys()))
        m.pairwise_intersection_count = len(common_tasks)
        if leader_pass_count > 0 and len(common_tasks) < 0.70 * leader_pass_count:
            m.pairwise_small_intersection_warning = True

        if common_tasks:
            c_times = [cur_passed[t][0] for t in common_tasks]
            b_times = [base_passed[t][0] for t in common_tasks]
            b_time_sum = sum(b_times)
            m.pairwise_time_ratio = (sum(c_times) / b_time_sum) if b_time_sum > 0 else 1.0
            m.pairwise_time_ratio_ci = paired_bootstrap_ratio_ci(c_times, b_times)

            tok_tasks = [
                t for t in common_tasks
                if cur_passed[t][1] is not None and base_passed[t][1] is not None
            ]
            if tok_tasks:
                c_toks = [float(cur_passed[t][1]) for t in tok_tasks]
                b_toks = [float(base_passed[t][1]) for t in tok_tasks]
                b_tok_sum = sum(b_toks)
                m.pairwise_token_ratio = (sum(c_toks) / b_tok_sum) if b_tok_sum > 0 else 1.0
                m.pairwise_token_ratio_ci = paired_bootstrap_ratio_ci(c_toks, b_toks)

        # McNemar paired significance vs baseline (strict per-task reliability, never any(pass))
        if cont != actual_baseline and base_map:
            shared_all = set(task_pass_map.get(cont, {}).keys()) & set(base_map.keys())
            b_only = sum(1 for t in shared_all if task_pass_map[cont][t] and not base_map[t])
            c_only = sum(1 for t in shared_all if not task_pass_map[cont][t] and base_map[t])
            m.mcnemar_p_value = compute_mcnemar_p_value(b_only, c_only)

    # Sort primarily by pass_rate desc, then capped_time_per_pass_s asc, then contender name
    ranked = sorted(
        prelim.values(),
        key=lambda m: (
            m.skipped,
            -round(m.pass_rate, 6),
            m.capped_time_per_pass_s if m.capped_time_per_pass_s is not None else float("inf"),
            m.contender,
        ),
    )

    total_runs = len(deduped)
    total_infra = sum(1 for r in deduped if is_infra_error(r))
    infra_error_rate = (total_infra / total_runs) if total_runs > 0 else 0.0

    denominator_summary = {
        "total_unique_tasks": len(all_task_ids),
        "task_broken_ids": sorted(broken_task_ids),
        "valid_task_set_size": len(non_broken_task_ids),
        "shared_valid_task_ids": sorted(shared_valid_task_ids),
        "shared_valid_task_count": len(shared_valid_task_ids),
        "shared_set_enforced": use_shared_set,
        "disjoint_valid_sets": disjoint_valid_sets,
        "matrix_complete": matrix_complete,
        "matrix_error": (
            "disjoint_valid_task_sets"
            if disjoint_valid_sets
            else (None if matrix_complete else "matrix_incomplete")
        ),
        "denominator_drift_detected": denominator_drift_detected,
        "duplicate_records_deduped": duplicate_records_deduped,
        "usage_missing_runs": total_usage_missing_runs,
        "per_contender_valid_counts": {c: len(contender_valid_tids[c]) for c in sorted(by_contender.keys())},
        "per_contender_infra_errors": {c: per_contender_infra_errors[c] for c in sorted(by_contender.keys())},
        "per_contender_task_broken": {c: per_contender_task_broken[c] for c in sorted(by_contender.keys())},
        "per_contender_missing_tasks": per_contender_missing_tasks,
    }

    return {
        "baseline_contender": actual_baseline,
        "baseline_available": baseline_available,
        "max_pass_rate": round(max_pass_rate, 4),
        "dynamic_grayout_threshold": round(dynamic_threshold, 4),
        "min_pass_count_gate": min_pass_count_gate,
        "infra_error_rate": round(infra_error_rate, 4),
        "release_blocked_by_infra": infra_error_rate > 0.02,
        "denominator_summary": denominator_summary,
        "rows": [m.to_dict() for m in ranked],
    }


_ERROR_CLUSTER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("covered", re.compile(r"covered|obscured|intercept", re.IGNORECASE)),
    ("stale_ref", re.compile(r"stale|unknown element ref|detached", re.IGNORECASE)),
    ("syntax_error", re.compile(r"SyntaxError|Unexpected token", re.IGNORECASE)),
    ("undefined", re.compile(r"undefined", re.IGNORECASE)),
    ("timeout", re.compile(r"timed?[_\s-]?out|did not acknowledge|deadline", re.IGNORECASE)),
    ("context_lost", re.compile(r"Cannot find context|execution context|navigated", re.IGNORECASE)),
    ("tab_busy", re.compile(r"Tab is busy|busyTabs", re.IGNORECASE)),
)


def classify_error_bucket(error_text: str) -> str:
    for bucket, pat in _ERROR_CLUSTER_PATTERNS:
        if pat.search(error_text):
            return bucket
    return "other"


def compute_diagnostics_panels(
    records: list[dict[str, Any]],
    *,
    pricing_table: PricingTable | None = None,
) -> dict[str, Any]:
    """Compute the 4 secondary engineering diagnostic panels."""
    pt = pricing_table or PricingTable()
    valid = [
        r for r in records
        if not is_infra_error(r) and not is_skipped(r) and not is_task_broken(r)
    ]
    by_contender: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in valid:
        by_contender[str(r.get("contender", "unknown"))].append(r)

    token_attribution: dict[str, Any] = {}
    time_breakdown: dict[str, Any] = {}
    stability_and_errors: dict[str, Any] = {}

    for cont, runs in sorted(by_contender.items()):
        # --- Panel A: Token attribution ---
        schema_toks = [float(r.get("schema_tokens", 0)) for r in runs]
        skill_toks = [float(r.get("skill_tokens", 0)) for r in runs]
        out_chars: list[float] = []
        out_chars_p50_fallback: list[float] = []
        out_chars_p90_fallback: list[float] = []
        peak_ctx: list[float] = []
        turns_pass: list[float] = []
        total_tool_calls = 0
        total_browser_ops = 0
        since_used_total = 0
        snapshot_total = 0
        sum_in = 0
        sum_cr = 0
        sum_cw = 0

        for r in runs:
            raw_out_list = r.get("tool_output_chars")
            if raw_out_list is None:
                raw_out_list = r.get("result_bytes_list")
            if isinstance(raw_out_list, list):
                out_chars.extend(float(x) for x in raw_out_list if float(x) >= 0)
            elif isinstance(raw_out_list, (int, float)) and float(raw_out_list) > 0:
                out_chars.append(float(raw_out_list))
            else:
                p50_v = r.get("result_bytes_p50", r.get("tool_output_chars_p50"))
                p90_v = r.get("result_bytes_p90", r.get("tool_output_chars_p90"))
                if isinstance(p50_v, (int, float)) and float(p50_v) > 0:
                    out_chars_p50_fallback.append(float(p50_v))
                if isinstance(p90_v, (int, float)) and float(p90_v) > 0:
                    out_chars_p90_fallback.append(float(p90_v))

            if r.get("peak_context_tokens") is not None:
                peak_ctx.append(float(r["peak_context_tokens"]))
            else:
                peak_ctx.append(float(r.get("input_tokens", 0)) + float(r.get("cache_read_tokens", 0)))

            if is_clean_pass(r):
                turns_pass.append(float(r.get("turns", 0)))

            tc = int(r.get("tool_calls", 0))
            total_tool_calls += tc
            total_browser_ops += int(r.get("browser_ops_est", tc))

            cra_diag = r.get("cra_diagnostics") if isinstance(r.get("cra_diagnostics"), dict) else {}
            since_used_total += int(r.get("since_used_count", cra_diag.get("since_used", 0)))
            snapshot_total += int(
                r.get("snapshot_count", cra_diag.get("snapshot_calls", cra_diag.get("snapshot_count", 0)))
            )

            sum_in += int(r.get("input_tokens", 0))
            sum_cr += int(r.get("cache_read_tokens", 0))
            sum_cw += int(r.get("cache_write_tokens", 0))

        cache_denom = sum_in + sum_cr + sum_cw
        out_p50 = percentile(out_chars, 50.0) if out_chars else percentile(out_chars_p50_fallback, 50.0)
        out_p90 = percentile(out_chars, 90.0) if out_chars else percentile(out_chars_p90_fallback, 50.0)
        token_attribution[cont] = {
            "schema_tokens_median": round(percentile(schema_toks, 50.0), 1),
            "skill_tokens_median": round(percentile(skill_toks, 50.0), 1),
            "opening_overhead_median": round(
                percentile([a + b for a, b in zip(schema_toks, skill_toks)], 50.0), 1
            ),
            "tool_output_chars_p50": round(out_p50, 1),
            "tool_output_chars_p90": round(out_p90, 1),
            "avg_turns_on_pass": round(sum(turns_pass) / len(turns_pass), 2) if turns_pass else 0.0,
            "median_turns_on_pass": round(percentile(turns_pass, 50.0), 2) if turns_pass else 0.0,
            "avg_ops_per_call": round(total_browser_ops / total_tool_calls, 2) if total_tool_calls > 0 else 0.0,
            "since_hit_rate": round(since_used_total / snapshot_total, 4) if snapshot_total > 0 else 0.0,
            "cache_hit_rate": round(sum_cr / cache_denom, 4) if cache_denom > 0 else 0.0,
            "peak_context_p50": round(percentile(peak_ctx, 50.0), 1),
            "peak_context_p95": round(percentile(peak_ctx, 95.0), 1),
        }

        # --- Panel B: Time breakdown ---
        boots = [float(r.get("browser_boot_s", 0.0)) for r in runs]
        pre_starts = [float(r.get("pre_start_s", 0.0)) for r in runs]
        post_reads = [float(r.get("post_read_s", 0.0)) for r in runs]
        wall_sum = sum(float(r.get("agent_wall_s", r.get("wall_s", 0.0))) for r in runs)
        llm_sum = sum(float(r.get("llm_wait_s", 0.0)) for r in runs)
        tool_sum = 0.0
        tool_durs: list[float] = []
        tool_durs_p50_fallback: list[float] = []
        tool_durs_p95_fallback: list[float] = []
        par1_walls: list[float] = []
        pass_cnt = 0
        cost_sum = 0.0
        any_usage_missing = False

        for r in runs:
            raw_durs = r.get("tool_durations_ms")
            if raw_durs is None:
                raw_durs = r.get("step_latency_ms")
            run_durs: list[float] = []
            if isinstance(raw_durs, list):
                run_durs = [float(x) for x in raw_durs if float(x) >= 0]
                tool_durs.extend(run_durs)
            else:
                dp50 = r.get("step_latency_p50_ms", r.get("tool_duration_ms_p50", r.get("tool_duration_p50_ms")))
                dp95 = r.get("step_latency_p95_ms", r.get("tool_duration_ms_p95", r.get("tool_duration_p95_ms")))
                if isinstance(dp50, (int, float)) and float(dp50) > 0:
                    tool_durs_p50_fallback.append(float(dp50))
                if isinstance(dp95, (int, float)) and float(dp95) > 0:
                    tool_durs_p95_fallback.append(float(dp95))

            t_exec = float(r.get("tool_exec_s", 0.0) or 0.0)
            if t_exec <= 0.0 and run_durs:
                t_exec = sum(run_durs) / 1000.0
            tool_sum += t_exec

            wall = resolve_cold_e2e_wall_s(r)
            timeout_s = float(r.get("timeout_s", 180.0))
            if is_clean_pass(r):
                pass_cnt += 1
                par1_walls.append(wall)
            else:
                par1_walls.append(max(wall, timeout_s))
            if is_usage_missing(r):
                any_usage_missing = True
            else:
                _, cost_usd = _resolve_effective_tokens_and_cost(r, pt)
                cost_sum += cost_usd

        dur_p50 = percentile(tool_durs, 50.0) if tool_durs else percentile(tool_durs_p50_fallback, 50.0)
        dur_p95 = percentile(tool_durs, 95.0) if tool_durs else percentile(tool_durs_p95_fallback, 50.0)
        time_breakdown[cont] = {
            "browser_boot_s_avg": round(sum(boots) / len(boots), 3) if boots else 0.0,
            "pre_start_s_avg": round(sum(pre_starts) / len(pre_starts), 3) if pre_starts else 0.0,
            "post_read_s_avg": round(sum(post_reads) / len(post_reads), 3) if post_reads else 0.0,
            "llm_wait_s_total": round(llm_sum, 2),
            "tool_exec_s_total": round(tool_sum, 2),
            "llm_wait_ratio": round(llm_sum / wall_sum, 4) if wall_sum > 0 else 0.0,
            "tool_exec_ratio": round(tool_sum / wall_sum, 4) if wall_sum > 0 else 0.0,
            "tool_duration_ms_p50": round(dur_p50, 1),
            "tool_duration_ms_p95": round(dur_p95, 1),
            "par1_median_wall_s": round(percentile(par1_walls, 50.0), 2),
            "ops_actual_wall_s_per_pass": round(wall_sum / pass_cnt, 2) if pass_cnt > 0 else None,
            "ops_actual_cost_usd_per_pass": (
                round(cost_sum / pass_cnt, 5) if (pass_cnt > 0 and not any_usage_missing) else None
            ),
        }

        # --- Panel C: Stability & error clustering ---
        tool_errors = sum(int(r.get("tool_errors", 0)) for r in runs)
        err_clusters: Counter[str] = Counter()
        fail_categories: Counter[str] = Counter()
        yellow_clusters: Counter[str] = Counter()
        yellow_runs = 0
        by_task_reps: dict[str, list[bool]] = defaultdict(list)
        s_per_turn_by_conc: dict[int, list[float]] = defaultdict(list)

        for r in runs:
            tid = str(r.get("task_id", ""))
            by_task_reps[tid].append(is_clean_pass(r))

            if str(r.get("anti_cheat_tier", "green")).lower() == "yellow":
                yellow_runs += 1
            for ycode in (r.get("yellow_codes") or r.get("yellow_signals") or []):
                if ycode:
                    yellow_clusters[str(ycode)] += 1

            cra_diag = r.get("cra_diagnostics") if isinstance(r.get("cra_diagnostics"), dict) else {}
            buckets = cra_diag.get("error_reason_buckets") or r.get("error_reason_buckets")
            if isinstance(buckets, dict):
                for k, v in buckets.items():
                    err_clusters[classify_error_bucket(str(k))] += int(v)
            for msg in r.get("tool_error_messages") or []:
                err_clusters[classify_error_bucket(str(msg))] += 1

            jv = r.get("judge_verdict")
            if isinstance(jv, dict):
                cat = str(jv.get("failure_category", "none"))
                if cat != "none":
                    fail_categories[cat] += 1
            elif not is_clean_pass(r):
                if is_violation(r):
                    fail_categories["cheat_rejected"] += 1
                elif r.get("timed_out"):
                    fail_categories["page_wait_or_timeout"] += 1
                else:
                    fail_categories["ui_interaction_failure"] += 1

            conc = r.get("concurrency")
            turns = int(r.get("turns", 0))
            wall = float(r.get("agent_wall_s", r.get("wall_s", 0.0)))
            if conc is not None and turns > 0:
                s_per_turn_by_conc[int(conc)].append(wall / turns)

        multi_rep_tasks = [vals for vals in by_task_reps.values() if len(vals) >= 2]
        pass_all_k_rate = (
            sum(1 for vals in multi_rep_tasks if all(vals)) / len(multi_rep_tasks)
            if multi_rep_tasks
            else None
        )

        conc_slowdown: float | None = None
        if 1 in s_per_turn_by_conc and len(s_per_turn_by_conc) >= 2:
            base_spt = sum(s_per_turn_by_conc[1]) / len(s_per_turn_by_conc[1])
            max_conc = max(k for k in s_per_turn_by_conc if k > 1)
            high_spt = sum(s_per_turn_by_conc[max_conc]) / len(s_per_turn_by_conc[max_conc])
            if base_spt > 0:
                conc_slowdown = round(high_spt / base_spt, 3)

        stability_and_errors[cont] = {
            "tool_error_rate": round(tool_errors / total_tool_calls, 4) if total_tool_calls > 0 else 0.0,
            "tool_errors": tool_errors,
            "tool_calls": total_tool_calls,
            "error_clusters": dict(err_clusters.most_common()),
            "yellow_runs": yellow_runs,
            "yellow_code_distribution": dict(yellow_clusters.most_common()),
            "failure_category_distribution": dict(fail_categories.most_common()),
            "pass_all_k_rate": None if pass_all_k_rate is None else round(pass_all_k_rate, 4),
            "concurrency_slowdown_ratio": conc_slowdown,
        }

    # --- Panel D: 2x2 code-change attribution by (app_git_sha, skill_sha256, mcp_schema_sha256) ---
    code_change_attribution = compute_2x2_code_attribution(valid, pt)

    return {
        "token_attribution": token_attribution,
        "time_breakdown": time_breakdown,
        "stability_and_errors": stability_and_errors,
        "code_change_attribution": code_change_attribution,
    }


def compute_2x2_code_attribution(
    records: list[dict[str, Any]],
    pricing_table: PricingTable | None = None,
    *,
    baseline_app_sha: str | None = None,
    baseline_skill_sha: str | None = None,
) -> dict[str, Any]:
    """Group runs by ``(app_git_sha, skill_sha256, mcp_schema_sha256)`` and compute 2x2 A/B deltas."""
    pt = pricing_table or PricingTable()
    cells: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    app_order: dict[str, list[str]] = defaultdict(list)
    skill_order: dict[str, list[str]] = defaultdict(list)

    for r in records:
        if r.get("infra_error") or str(r.get("status", "")).upper() == "SKIPPED":
            continue
        cont = str(r.get("contender", "unknown"))
        app_sha = str(r.get("app_git_sha") or "unknown")
        skill_sha = str(r.get("skill_sha256") or "unknown")
        schema_sha = str(r.get("mcp_schema_sha256") or "unknown")
        cells[(cont, app_sha, skill_sha, schema_sha)].append(r)
        if app_sha not in app_order[cont]:
            app_order[cont].append(app_sha)
        if skill_sha not in skill_order[cont]:
            skill_order[cont].append(skill_sha)

    cell_summaries: list[dict[str, Any]] = []
    by_contender_app_skill: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)

    for (cont, app_sha, skill_sha, schema_sha), runs in sorted(cells.items()):
        total = len(runs)
        passes = sum(1 for r in runs if is_clean_pass(r))
        pass_rate = passes / total if total > 0 else 0.0
        avg_wall = sum(float(r.get("agent_wall_s", r.get("wall_s", 0.0))) for r in runs) / total if total > 0 else 0.0
        avg_tok = (
            sum(_resolve_effective_tokens_and_cost(r, pt)[0] for r in runs) / total
            if total > 0
            else 0.0
        )
        entry = {
            "contender": cont,
            "app_git_sha": app_sha,
            "skill_sha256": skill_sha,
            "mcp_schema_sha256": schema_sha,
            "runs": total,
            "pass_clean_count": passes,
            "pass_rate": round(pass_rate, 4),
            "avg_wall_s": round(avg_wall, 2),
            "avg_effective_tokens": round(avg_tok, 1),
        }
        cell_summaries.append(entry)
        by_contender_app_skill[cont][(app_sha, skill_sha)] = entry

    decompositions: list[dict[str, Any]] = []
    for cont, grid in sorted(by_contender_app_skill.items()):
        apps = app_order[cont]
        skills = skill_order[cont]
        if len(apps) >= 2 and len(skills) >= 2:
            a0 = baseline_app_sha if baseline_app_sha in apps else apps[0]
            a1 = next((a for a in reversed(apps) if a != a0), apps[-1])
            s0 = baseline_skill_sha if baseline_skill_sha in skills else skills[0]
            s1 = next((s for s in reversed(skills) if s != s0), skills[-1])
            if all((a, s) in grid for a in (a0, a1) for s in (s0, s1)):
                base = grid[(a0, s0)]["pass_rate"]
                new_app_old_skill = grid[(a1, s0)]["pass_rate"]
                old_app_new_skill = grid[(a0, s1)]["pass_rate"]
                both_new = grid[(a1, s1)]["pass_rate"]

                pure_tool_gain = new_app_old_skill - base
                skill_gain = old_app_new_skill - base
                combined_gain = both_new - base
                interaction = combined_gain - pure_tool_gain - skill_gain

                decompositions.append(
                    {
                        "contender": cont,
                        "baseline": {"app_git_sha": a0, "skill_sha256": s0, "pass_rate": round(base, 4)},
                        "variant": {"app_git_sha": a1, "skill_sha256": s1, "pass_rate": round(both_new, 4)},
                        "pure_tool_gain_pp": round(pure_tool_gain * 100.0, 2),
                        "skill_guidance_gain_pp": round(skill_gain * 100.0, 2),
                        "combined_synergy_gain_pp": round(combined_gain * 100.0, 2),
                        "interaction_effect_pp": round(interaction * 100.0, 2),
                    }
                )

    return {
        "cells": cell_summaries,
        "ab_2x2_decompositions": decompositions,
    }
