"""Category 4: Ultra-Long-Horizon Multi-Tab & Complex State Machines (7 tasks).

Exports the ApexArenaApp submodule interface:
- SCENARIOS
- init_scenario(app, scenario, seed)
- evaluate_scenario(app, scenario) -> tuple[bool, dict]
- handle_request(app, method, path, query, headers, body) -> tuple[int, str, bytes, dict]
"""

from __future__ import annotations

import csv
import html
import io
import json
import secrets
from http.cookies import SimpleCookie
from typing import Any

from targets.common.base_server import DualPortTargetApp, sha256_hex

SCENARIOS: list[str] = [
    "apex_h01_five_tab_reconcile_18",
    "apex_h02_cross_tab_session_renewal",
    "apex_h03_sse_stream_409_optimistic_lock",
    "apex_h04_batched_multifile_upload_verify",
    "apex_h05_multitab_sse_409_network_debug",
    "apex_hb01_four_tab_reconcile_renewal_seeded",
    "apex_hb02_sse_409_upload_seeded",
]

_DISCREPANCY_CODES_H01 = (
    "DAMAGED_GOODS",
    "SHORT_SHIP",
    "BILLING_MISMATCH",
    "CARRIER_LATE",
)
_DISCREPANCY_CODES_HB01 = (
    "DAMAGED_GOODS",
    "SHORT_SHIP",
    "BILLING_MISMATCH",
)

_PRECEDENCE_H01 = {code: idx for idx, code in enumerate(_DISCREPANCY_CODES_H01)}
_PRECEDENCE_HB01 = {code: idx for idx, code in enumerate(_DISCREPANCY_CODES_HB01)}

_FIRST_NAMES = ("Alice", "Bruno", "Clara", "Diego", "Elena", "Farah", "Gavin", "Hana")
_LAST_NAMES = ("Mercer", "Vargas", "Patel", "Kowalski", "Sato", "Lindholm", "Okafor", "Reyes")
_SKUS = (
    "NET-SW24",
    "SRV-NVME2T",
    "PWR-UPS1500",
    "OPT-SFP10G",
    "RACK-42U",
    "CAB-CAT6A",
    "CPU-EPYC9",
    "MEM-DDR5-64",
)
_WAREHOUSES = ("WH-EAST", "WH-WEST", "WH-CENTRAL", "WH-NORTH")
_CARRIERS = ("SwiftFreight", "ParcelGrid", "MetroAir", "HarborLine")
_REGIONS = ("ap-northeast-1", "eu-central-1", "ap-southeast-1", "us-east-2")

_EXTRA_HEAD = """
<style>
  .nav-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 4px; }
  .tab-link { display: inline-block; padding: 6px 12px; border-radius: 6px; border: 1px solid #cbd5e1; background: #f8fafc; color: #0f172a; text-decoration: none; font-size: 13px; font-weight: 500; }
  .tab-link:hover { background: #e2e8f0; }
  .tab-link.visited { border-color: #15803d; background: #dcfce7; color: #166534; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
  .field { display: flex; flex-direction: column; gap: 4px; }
  .field label { font-size: 12px; font-weight: 600; color: #475569; }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12px; }
  .notice { padding: 10px 12px; border-radius: 8px; border: 1px solid #cbd5e1; background: #f8fafc; font-size: 13px; margin: 8px 0; }
  .notice.warn { border-color: #f59e0b; background: #fffbeb; color: #92400e; }
  .notice.err { border-color: #ef4444; background: #fef2f2; color: #991b1b; }
  .notice.ok { border-color: #22c55e; background: #f0fdf4; color: #166534; }
  .progress-wrap { width: 100%; height: 14px; background: #e2e8f0; border-radius: 999px; overflow: hidden; margin: 6px 0; }
  .progress-bar { height: 100%; width: 0%; background: #2563eb; transition: width 0.18s linear; }
  .progress-bar.done { background: #16a34a; }
  .pager { display: flex; gap: 8px; align-items: center; margin-top: 10px; }
  .pager a { padding: 4px 10px; border: 1px solid #cbd5e1; border-radius: 6px; text-decoration: none; color: #1e293b; font-size: 13px; background: #fff; }
  .pager a.active { background: #2563eb; color: #fff; border-color: #2563eb; }
  .hidden { display: none; }
  .small-table td, .small-table th { padding: 6px 8px; font-size: 12px; }
  .code-block { background: #0f172a; color: #e2e8f0; padding: 10px 12px; border-radius: 6px; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12px; overflow-x: auto; white-space: pre; }
  .step-list { list-style: none; padding: 0; margin: 8px 0; display: grid; gap: 4px; }
  .step-list li { font-size: 12px; padding: 4px 8px; border-radius: 4px; background: #f1f5f9; color: #475569; }
  .step-list li.active { background: #dbeafe; color: #1e40af; font-weight: 600; }
  .step-list li.done { background: #dcfce7; color: #166534; }
  .slot-card { border: 1px solid #dbe1ea; border-radius: 8px; padding: 12px; background: #f8fafc; margin-bottom: 10px; }
  .diff-changed { background: #fef9c3; }
</style>
"""


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _strip_quotes(value: Any) -> str:
    return str(value or "").strip().strip('"').strip("'").strip()


def _parse_money(value: Any) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace("$", "").replace(",", "").replace("USD", "").strip()
    if not s:
        return None
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def _parse_json_body(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        parsed = json.loads(body.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _receipt_id() -> str:
    return f"REC-{secrets.token_hex(4).upper()}"


def _parse_csv_ledger(content: str) -> tuple[int, float, bool]:
    """Parse CSV rows of `id,amount` (or headered CSV) into (row_count, sum, valid)."""
    reader = csv.reader(io.StringIO(content))
    rows_raw = [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]
    if not rows_raw:
        return 0, 0.0, False

    amount_idx: int | None = None
    start_idx = 0
    header = [col.lower() for col in rows_raw[0]]
    for idx, col in enumerate(header):
        if any(tok in col for tok in ("amount", "value", "total", "price", "cost")):
            amount_idx = idx
            start_idx = 1
            break
    if start_idx == 0 and len(header) >= 2:
        try:
            float(header[-1].replace("$", "").replace(",", ""))
        except ValueError:
            start_idx = 1

    count = 0
    total = 0.0
    for parts in rows_raw[start_idx:]:
        if len(parts) < 2:
            continue
        col_i = amount_idx if (amount_idx is not None and amount_idx < len(parts)) else -1
        raw_num = parts[col_i].replace("$", "").replace(",", "").strip()
        try:
            num = float(raw_num)
        except ValueError:
            return count, round(total, 4), False
        total += num
        count += 1
    return count, round(total, 4), count >= 2


def _extract_sess_cookie(headers: Any) -> str:
    raw_cookie = headers.get("Cookie") or ""
    if not raw_cookie:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(raw_cookie)
    except Exception:
        return ""
    morsel = jar.get("apex_sess")
    return morsel.value.strip() if morsel else ""


def _generate_orders_fx(
    r: Any,
    prefix_num: int,
    count: int,
    single_codes: list[str],
    compound_specs: list[tuple[str, ...]],
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, str], float]:
    """Generate orders across USD/EUR/GBP with exact integer USD equivalents.

    Returns (orders, fx_rates, expected_discrepancies, expected_total_adjustment).
    """
    fx_rates: dict[str, float] = {
        "USD": 1.00,
        "EUR": r.choice((1.10, 1.15, 1.20)),
        "GBP": r.choice((1.25, 1.30, 1.35)),
    }
    total_disc = len(single_codes) + len(compound_specs)
    chosen_indices = r.sample(range(count), total_disc)
    r.shuffle(chosen_indices)
    compound_indices = chosen_indices[: len(compound_specs)]
    single_indices = chosen_indices[len(compound_specs) :]

    plan: dict[int, tuple[str, ...]] = {}
    for idx, combo in zip(compound_indices, compound_specs):
        plan[idx] = combo
    for idx, code in zip(single_indices, single_codes):
        plan[idx] = (code,)

    precedence = _PRECEDENCE_H01 if any("CARRIER_LATE" in c for c in plan.values()) else _PRECEDENCE_HB01

    orders: list[dict[str, Any]] = []
    discrepancies: dict[str, str] = {}
    total_adjustment = 0.0

    for i in range(count):
        oid = f"ORD-{prefix_num + i}"
        customer = f"{r.choice(_FIRST_NAMES)} {r.choice(_LAST_NAMES)}"
        sku = r.choice(_SKUS)
        ordered_qty = r.randint(3, 10)
        # Multiples of 20 guarantee exact integer USD prices with 1.00/1.10/1.15/1.20/1.25/1.30/1.35.
        unit_price = r.randrange(40, 181, 20)
        issue_codes = plan.get(i, ())

        if "BILLING_MISMATCH" in issue_codes:
            currency = r.choice(("EUR", "GBP")) if i in compound_indices or r.random() < 0.7 else "USD"
        else:
            currency = r.choice(("USD", "USD", "EUR", "GBP"))

        rate = fx_rates[currency]
        unit_price_usd = int(round(unit_price * rate))
        gross_orig = ordered_qty * unit_price
        gross_usd = int(round(gross_orig * rate))
        refund_usd = r.choice([0, 0, 0, 15, 25, 40])
        if refund_usd >= gross_usd // 2:
            refund_usd = 0

        shipped_qty = ordered_qty
        damaged_flag = False
        billed_usd = gross_usd - refund_usd
        late_penalty_usd = 0

        order_adj = 0.0
        for code in issue_codes:
            if code == "BILLING_MISMATCH":
                sign = r.choice([-1, 1])
                delta = r.randint(24, 130)
                if sign < 0 and billed_usd - delta <= 10:
                    sign = 1
                billed_usd = billed_usd + sign * delta
                order_adj += float(abs(billed_usd - (gross_usd - refund_usd)))
            elif code == "SHORT_SHIP":
                missing = r.randint(1, max(1, ordered_qty - 2))
                shipped_qty = ordered_qty - missing
                order_adj += float(missing * unit_price_usd)
            elif code == "DAMAGED_GOODS":
                damaged_flag = True
                order_adj += float(gross_usd)
            elif code == "CARRIER_LATE":
                late_penalty_usd = r.randint(25, 115)
                order_adj += float(late_penalty_usd)

        if issue_codes:
            primary_code = min(issue_codes, key=lambda c: precedence[c])
            discrepancies[oid] = primary_code
            total_adjustment += order_adj

        orders.append(
            {
                "order_id": oid,
                "customer": customer,
                "sku": sku,
                "ordered_qty": ordered_qty,
                "currency": currency,
                "unit_price": unit_price,
                "gross_orig": gross_orig,
                "unit_price_usd": unit_price_usd,
                "gross_usd": gross_usd,
                "status": "Delivered" if not damaged_flag else "Claim Open",
                "warehouse_code": r.choice(_WAREHOUSES),
                "shipped_qty": shipped_qty,
                "damaged_flag": damaged_flag,
                "packed_by": f"op-{r.randint(10, 49)}",
                "invoice_id": f"INV-{prefix_num + i + 3000}",
                "refund_usd": refund_usd,
                "billed_usd": billed_usd,
                "payment_state": "Settled",
                "carrier": r.choice(_CARRIERS),
                "tracking_ref": f"TRK-{r.randint(100000, 999999)}",
                "promised_date": f"2026-09-{r.randint(10, 20):02d}",
                "delivered_date": f"2026-09-{r.randint(21, 28):02d}" if late_penalty_usd > 0 else f"2026-09-{r.randint(10, 20):02d}",
                "late_penalty_usd": late_penalty_usd,
            }
        )

    return orders, fx_rates, discrepancies, round(total_adjustment, 2)


def _format_sse(frames: list[tuple[str, dict[str, Any]]]) -> bytes:
    chunks = [f"event: {event}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n" for event, payload in frames]
    return "".join(chunks).encode("utf-8")


def _mark_visited(visited: list[str], name: str) -> None:
    if name not in visited:
        visited.append(name)


def init_scenario(app: DualPortTargetApp, scenario: str, seed: str) -> None:
    r = app.rng(scenario, seed)
    num = r.randint(1000, 9999)

    if scenario == "apex_h01_five_tab_reconcile_18":
        single_codes = [
            "DAMAGED_GOODS",
            "SHORT_SHIP",
            "BILLING_MISMATCH",
            "CARRIER_LATE",
            r.choice(("BILLING_MISMATCH", "DAMAGED_GOODS", "CARRIER_LATE")),
        ]
        compound_specs = [
            ("SHORT_SHIP", "CARRIER_LATE"),
            ("BILLING_MISMATCH", "CARRIER_LATE"),
        ]
        orders, fx_rates, discrepancies, total_adj = _generate_orders_fx(
            r, prefix_num=1001, count=24, single_codes=single_codes, compound_specs=compound_specs
        )
        app.expected = {
            "orders": orders,
            "fx_rates": fx_rates,
            "discrepancies": discrepancies,
            "total_adjustment": total_adj,
        }
        app.state = {
            "visited_tabs": [],
            "discrepancies": {},
            "total_adjustment": None,
            "submitted": False,
        }
        return

    if scenario == "apex_h02_cross_tab_session_renewal":
        ep1_sid = f"ep1-{r.getrandbits(48):012x}"
        ep2_sid = f"ep2-{r.getrandbits(48):012x}"
        renewal_code = f"{r.randint(100000, 999999)}"
        countersign_code = f"CSG-{num}-{r.randint(10, 99)}"
        expected_fields = {
            "entity_name": f"Northbridge Logistics {num % 97}",
            "filing_period": f"2026-Q{(num % 4) + 1}",
            "jurisdiction": r.choice(("EU-DE", "EU-NL", "UK-GB", "US-NY")),
            "docket_ref": f"DKT-2026-{num}",
            "contact_email": f"compliance-{num}@example.com",
            "audit_summary": f"Quarterly reserve filing {num}",
            "policy_clause_id": f"POL-COM-{100 + (num % 899)}",
            "filing_cap_usd": str(r.randint(120, 480) * 1000),
            "countersign_code": countersign_code,
        }
        app.expected = {
            "renewal_code": renewal_code,
            "countersign_code": countersign_code,
            "expected_fields": expected_fields,
        }
        app.state = {
            "session_epoch": 1,
            "ep1_sid": ep1_sid,
            "ep2_sid": ep2_sid,
            "ep1_active": True,
            "ep2_active": False,
            "first_attempt_nonce": None,
            "policy_tab_visited": False,
            "countersign_tab_visited": False,
            "expiry_triggered": False,
            "renewed_in_separate_tab": False,
            "draft_preserved_without_reload": False,
            "submitted_fields": None,
            "submitted": False,
        }
        return

    if scenario == "apex_h03_sse_stream_409_optimistic_lock":
        digest = f"sha256-{r.getrandbits(48):012x}"
        manifest_id = f"BMF-{num}-{r.randint(10, 99)}"
        app.expected = {
            "initial_etag": "rev-10",
            "round1_etag": "rev-14",
            "latest_etag": "rev-17",
            "artifact_digest": digest,
            "build_manifest_id": manifest_id,
            "rollout_pct": 25,
            "round1_changes": {
                "feature_flag_x": True,
                "canary_region": "ap-northeast-1",
            },
            "server_changes": {
                "feature_flag_x": True,
                "canary_region": "ap-northeast-1",
                "max_error_rate_pct": 1.5,
                "rollback_window_min": 15,
            },
        }
        app.state = {
            "sse_completed": False,
            "sse_acked": False,
            "conflict_round1_seen": False,
            "conflict_round2_seen": False,
            "release_diff_visited": False,
            "merged_release": None,
            "committed": False,
        }
        return

    if scenario == "apex_h04_batched_multifile_upload_verify":
        part1_sum = r.randint(25, 85) * 10
        part2_sum = r.randint(30, 95) * 10
        batch_ref = f"EVD-2026-{num}"
        app.expected = {
            "batch_ref": batch_ref,
            "department": "AuditOps",
            "part1_sum": part1_sum,
            "part2_sum": part2_sum,
            "grand_total": part1_sum + part2_sum,
        }
        app.state = {
            "schema_tab_visited": False,
            "uploaded_files": {},
            "all_chunks_verified": False,
            "reported_grand_total": None,
            "reported_hashes": {},
            "batch_sealed": False,
        }
        return

    if scenario == "apex_h05_multitab_sse_409_network_debug":
        app.expected = {
            "stale_if_match": "etag-stale-07",
            "authoritative_etag": f"etag-live-{num % 89 + 10}",
            "sse_epoch_code": f"SYNC-EP-{num}",
            "debug_channel": f"diag-lane-{num % 97}",
            "channel_audit_code": f"CH-AUDIT-{num}",
            "trace_scope": f"scope-trc-{(num * 7) % 89 + 10}",
            "trace_signature": f"TRCSIG-{num}-{r.randint(10, 99)}",
        }
        app.state = {
            "channel_header_seen": None,
            "trace_header_seen": None,
            "sync_409_triggered": False,
            "sse_consumed": False,
            "report": None,
            "submitted": False,
        }
        return

    if scenario == "apex_hb01_four_tab_reconcile_renewal_seeded":
        single_codes = [
            "DAMAGED_GOODS",
            "SHORT_SHIP",
            "BILLING_MISMATCH",
            r.choice(("DAMAGED_GOODS", "BILLING_MISMATCH")),
            r.choice(("SHORT_SHIP", "BILLING_MISMATCH")),
        ]
        compound_specs = [
            ("SHORT_SHIP", "BILLING_MISMATCH"),
        ]
        orders, fx_rates, discrepancies, total_adj = _generate_orders_fx(
            r, prefix_num=2001, count=20, single_codes=single_codes, compound_specs=compound_specs
        )
        ep1_sid = f"ep1-{r.getrandbits(48):012x}"
        ep2_sid = f"ep2-{r.getrandbits(48):012x}"
        renewal_code = f"{r.randint(100000, 999999)}"
        countersign_code = f"CSG-{num}-{r.randint(10, 99)}"
        app.expected = {
            "orders": orders,
            "fx_rates": fx_rates,
            "discrepancies": discrepancies,
            "total_adjustment": total_adj,
            "renewal_code": renewal_code,
            "countersign_code": countersign_code,
        }
        app.state = {
            "visited_tabs": [],
            "session_epoch": 1,
            "ep1_sid": ep1_sid,
            "ep2_sid": ep2_sid,
            "ep1_active": True,
            "ep2_active": False,
            "first_attempt_nonce": None,
            "countersign_tab_visited": False,
            "expiry_triggered": False,
            "renewed_in_separate_tab": False,
            "draft_preserved_without_reload": False,
            "discrepancies": {},
            "total_adjustment": None,
            "submitted_countersign_code": None,
            "submitted": False,
        }
        return

    if scenario == "apex_hb02_sse_409_upload_seeded":
        digest = f"sha256-{r.getrandbits(48):012x}"
        manifest_id = f"BMF-{num}-{r.randint(10, 99)}"
        clearance = f"CLR-{num}-{r.randint(100, 999)}"
        items_sum = r.randint(35, 110) * 10
        canary_region = r.choice(_REGIONS)
        max_err = r.choice((1.0, 1.5, 2.0, 2.5))
        rollback_min = r.choice((10, 15, 20, 30))
        app.expected = {
            "initial_etag": "rev-10",
            "round1_etag": "rev-14",
            "latest_etag": "rev-17",
            "artifact_digest": digest,
            "build_manifest_id": manifest_id,
            "rollout_pct": r.choice((15, 20, 25, 30, 40)),
            "round1_changes": {
                "feature_flag_y": True,
                "canary_region": canary_region,
            },
            "server_changes": {
                "feature_flag_y": True,
                "canary_region": canary_region,
                "max_error_rate_pct": max_err,
                "rollback_window_min": rollback_min,
            },
            "upload_clearance_code": clearance,
            "items_sum": items_sum,
        }
        app.state = {
            "sse_completed": False,
            "sse_acked": False,
            "conflict_round1_seen": False,
            "conflict_round2_seen": False,
            "merged_release": None,
            "merged_ok": False,
            "uploaded_files": {},
            "all_chunks_verified": False,
            "reported_hashes": {},
            "batch_sealed": False,
        }
        return

    raise ValueError(f"Unknown horizon scenario: {scenario}")


def _norm_fields_h02(raw: dict[str, Any]) -> dict[str, str]:
    cap_num = _parse_money(raw.get("filing_cap_usd"))
    cap_str = (
        str(int(round(cap_num)))
        if (cap_num is not None and abs(cap_num - round(cap_num)) < 1e-6)
        else str(raw.get("filing_cap_usd") or "").strip()
    )
    return {
        "entity_name": str(raw.get("entity_name") or "").strip(),
        "filing_period": str(raw.get("filing_period") or "").strip(),
        "jurisdiction": str(raw.get("jurisdiction") or "").strip(),
        "docket_ref": str(raw.get("docket_ref") or "").strip(),
        "contact_email": str(raw.get("contact_email") or "").strip().lower(),
        "audit_summary": str(raw.get("audit_summary") or "").strip(),
        "policy_clause_id": str(raw.get("policy_clause_id") or "").strip(),
        "filing_cap_usd": cap_str,
        "countersign_code": str(raw.get("countersign_code") or "").strip(),
    }


def evaluate_scenario(app: DualPortTargetApp, scenario: str) -> tuple[bool, dict[str, Any]]:
    st = app.state
    exp = app.expected

    if scenario == "apex_h01_five_tab_reconcile_18":
        visited = set(st.get("visited_tabs") or [])
        required_tabs = {"orders", "warehouse", "billing", "shipping", "fx-rates"}
        disc = st.get("discrepancies") or {}
        adj = _parse_money(st.get("total_adjustment"))
        ok = (
            bool(st.get("submitted"))
            and required_tabs.issubset(visited)
            and disc == exp["discrepancies"]
            and adj is not None
            and abs(adj - float(exp["total_adjustment"])) < 0.01
        )
        return ok, {
            "submitted": bool(st.get("submitted")),
            "visited_tabs": sorted(visited),
            "required_tabs": sorted(required_tabs),
            "discrepancies_match": disc == exp["discrepancies"],
            "total_adjustment": adj,
            "expected_total_adjustment": exp["total_adjustment"],
        }

    if scenario == "apex_h02_cross_tab_session_renewal":
        sub = st.get("submitted_fields") or {}
        norm_sub = _norm_fields_h02(sub) if sub else {}
        norm_exp = _norm_fields_h02(exp["expected_fields"])
        fields_ok = bool(norm_sub) and norm_sub == norm_exp
        ok = (
            bool(st.get("policy_tab_visited"))
            and bool(st.get("countersign_tab_visited"))
            and bool(st.get("expiry_triggered"))
            and bool(st.get("renewed_in_separate_tab"))
            and bool(st.get("draft_preserved_without_reload"))
            and bool(st.get("submitted"))
            and fields_ok
        )
        return ok, {
            "policy_tab_visited": bool(st.get("policy_tab_visited")),
            "countersign_tab_visited": bool(st.get("countersign_tab_visited")),
            "expiry_triggered": bool(st.get("expiry_triggered")),
            "renewed_in_separate_tab": bool(st.get("renewed_in_separate_tab")),
            "draft_preserved_without_reload": bool(st.get("draft_preserved_without_reload")),
            "submitted": bool(st.get("submitted")),
            "fields_match": fields_ok,
        }

    if scenario == "apex_h03_sse_stream_409_optimistic_lock":
        merged = st.get("merged_release") or {}
        sc_exp = exp["server_changes"]
        try:
            err_rate = float(merged.get("max_error_rate_pct"))
        except (TypeError, ValueError):
            err_rate = -1.0
        try:
            rb_win = int(merged.get("rollback_window_min"))
        except (TypeError, ValueError):
            rb_win = -1
        merged_ok = (
            _strip_quotes(merged.get("base_etag")) == exp["latest_etag"]
            and str(merged.get("artifact_digest") or "").strip() == exp["artifact_digest"]
            and str(merged.get("build_manifest_id") or "").strip() == exp["build_manifest_id"]
            and merged.get("rollout_pct") == exp["rollout_pct"]
            and bool(merged.get("feature_flag_x")) is sc_exp["feature_flag_x"]
            and str(merged.get("canary_region") or "").strip() == sc_exp["canary_region"]
            and abs(err_rate - float(sc_exp["max_error_rate_pct"])) < 1e-6
            and rb_win == sc_exp["rollback_window_min"]
        )
        ok = (
            bool(st.get("sse_completed"))
            and bool(st.get("conflict_round1_seen"))
            and bool(st.get("conflict_round2_seen"))
            and bool(st.get("committed"))
            and merged_ok
        )
        return ok, {
            "sse_completed": bool(st.get("sse_completed")),
            "conflict_round1_seen": bool(st.get("conflict_round1_seen")),
            "conflict_round2_seen": bool(st.get("conflict_round2_seen")),
            "committed": bool(st.get("committed")),
            "merged_ok": merged_ok,
        }

    if scenario == "apex_h04_batched_multifile_upload_verify":
        files = st.get("uploaded_files") or {}
        m_info = files.get("manifest") or {}
        p1_info = files.get("part1") or {}
        p2_info = files.get("part2") or {}
        reported_hashes = st.get("reported_hashes") or {}
        hashes_ok = all(
            bool(info.get("sha256_prefix12"))
            and str(reported_hashes.get(slot) or "").strip().lower() == str(info.get("sha256_prefix12")).lower()
            for slot, info in (("manifest", m_info), ("part1", p1_info), ("part2", p2_info))
        )
        m_grand = _parse_money(m_info.get("grand_total"))
        cross_file_ok = (
            isinstance(m_info.get("part1_rows"), int)
            and isinstance(p1_info.get("rows"), int)
            and m_info.get("part1_rows") == p1_info.get("rows")
            and isinstance(m_info.get("part2_rows"), int)
            and isinstance(p2_info.get("rows"), int)
            and m_info.get("part2_rows") == p2_info.get("rows")
            and m_grand is not None
            and abs(m_grand - float(exp["grand_total"])) < 1e-6
        )
        all_valid = (
            bool(m_info.get("valid"))
            and bool(p1_info.get("valid"))
            and bool(p2_info.get("valid"))
            and m_info.get("status") == "verified"
            and p1_info.get("status") == "verified"
            and p2_info.get("status") == "verified"
        )
        grand = _parse_money(st.get("reported_grand_total"))
        ok = (
            bool(st.get("schema_tab_visited"))
            and bool(st.get("all_chunks_verified"))
            and bool(st.get("batch_sealed"))
            and all_valid
            and cross_file_ok
            and hashes_ok
            and grand is not None
            and abs(grand - float(exp["grand_total"])) < 1e-6
        )
        return ok, {
            "schema_tab_visited": bool(st.get("schema_tab_visited")),
            "all_chunks_verified": bool(st.get("all_chunks_verified")),
            "batch_sealed": bool(st.get("batch_sealed")),
            "all_valid": all_valid,
            "cross_file_ok": cross_file_ok,
            "hashes_ok": hashes_ok,
            "reported_grand_total": grand,
            "expected_grand_total": exp["grand_total"],
        }

    if scenario == "apex_h05_multitab_sse_409_network_debug":
        rep = st.get("report") or {}
        stale_match = _strip_quotes(rep.get("stale_if_match")) == exp["stale_if_match"]
        auth_etag_match = _strip_quotes(rep.get("authoritative_etag")) == exp["authoritative_etag"]
        sse_match = str(rep.get("sse_epoch_code") or "").strip() == exp["sse_epoch_code"]
        audit_match = str(rep.get("channel_audit_code") or "").strip() == exp["channel_audit_code"]
        trace_match = str(rep.get("trace_signature") or "").strip() == exp["trace_signature"]
        ok = (
            bool(st.get("sync_409_triggered"))
            and bool(st.get("sse_consumed"))
            and bool(st.get("submitted"))
            and st.get("channel_header_seen") == exp["debug_channel"]
            and st.get("trace_header_seen") == exp["trace_scope"]
            and stale_match
            and auth_etag_match
            and sse_match
            and audit_match
            and trace_match
        )
        return ok, {
            "sync_409_triggered": bool(st.get("sync_409_triggered")),
            "sse_consumed": bool(st.get("sse_consumed")),
            "channel_header_ok": st.get("channel_header_seen") == exp["debug_channel"],
            "trace_header_ok": st.get("trace_header_seen") == exp["trace_scope"],
            "submitted": bool(st.get("submitted")),
            "fields_ok": stale_match and auth_etag_match and sse_match and audit_match and trace_match,
        }

    if scenario == "apex_hb01_four_tab_reconcile_renewal_seeded":
        visited = set(st.get("visited_tabs") or [])
        required_tabs = {"orders", "warehouse", "billing", "fx-rates"}
        disc = st.get("discrepancies") or {}
        adj = _parse_money(st.get("total_adjustment"))
        csg_ok = str(st.get("submitted_countersign_code") or "").strip() == exp["countersign_code"]
        ok = (
            required_tabs.issubset(visited)
            and bool(st.get("countersign_tab_visited"))
            and bool(st.get("expiry_triggered"))
            and bool(st.get("renewed_in_separate_tab"))
            and bool(st.get("draft_preserved_without_reload"))
            and bool(st.get("submitted"))
            and disc == exp["discrepancies"]
            and adj is not None
            and abs(adj - float(exp["total_adjustment"])) < 0.01
            and csg_ok
        )
        return ok, {
            "visited_tabs": sorted(visited),
            "required_tabs": sorted(required_tabs),
            "countersign_tab_visited": bool(st.get("countersign_tab_visited")),
            "expiry_triggered": bool(st.get("expiry_triggered")),
            "renewed_in_separate_tab": bool(st.get("renewed_in_separate_tab")),
            "draft_preserved_without_reload": bool(st.get("draft_preserved_without_reload")),
            "submitted": bool(st.get("submitted")),
            "discrepancies_match": disc == exp["discrepancies"],
            "total_adjustment": adj,
            "expected_total_adjustment": exp["total_adjustment"],
            "countersign_ok": csg_ok,
        }

    if scenario == "apex_hb02_sse_409_upload_seeded":
        files = st.get("uploaded_files") or {}
        m_info = files.get("manifest") or {}
        i_info = files.get("items") or {}
        reported_hashes = st.get("reported_hashes") or {}
        hashes_ok = all(
            bool(info.get("sha256_prefix12"))
            and str(reported_hashes.get(slot) or "").strip().lower() == str(info.get("sha256_prefix12")).lower()
            for slot, info in (("manifest", m_info), ("items", i_info))
        )
        files_ok = (
            bool(m_info.get("valid"))
            and bool(i_info.get("valid"))
            and m_info.get("status") == "verified"
            and i_info.get("status") == "verified"
        )
        ok = (
            bool(st.get("sse_completed"))
            and bool(st.get("conflict_round1_seen"))
            and bool(st.get("conflict_round2_seen"))
            and bool(st.get("merged_ok"))
            and bool(st.get("all_chunks_verified"))
            and bool(st.get("batch_sealed"))
            and files_ok
            and hashes_ok
        )
        return ok, {
            "sse_completed": bool(st.get("sse_completed")),
            "conflict_round1_seen": bool(st.get("conflict_round1_seen")),
            "conflict_round2_seen": bool(st.get("conflict_round2_seen")),
            "merged_ok": bool(st.get("merged_ok")),
            "all_chunks_verified": bool(st.get("all_chunks_verified")),
            "batch_sealed": bool(st.get("batch_sealed")),
            "files_ok": files_ok,
            "hashes_ok": hashes_ok,
        }

    return False, {"error": f"Unknown scenario {scenario}"}


# ---------------------------------------------------------------------------
# Sub-tab & main HTML renderers
# ---------------------------------------------------------------------------

def _render_reconcile_hub(app: DualPortTargetApp, with_renewal: bool) -> bytes:
    sc = app.active_scenario
    orders = app.expected["orders"]
    visited = set(app.state.get("visited_tabs") or [])
    tabs = [
        ("orders", "/tab/orders?page=1", "Orders Ledger (Paginated)"),
        ("warehouse", "/tab/warehouse", "Warehouse Fulfillment"),
        ("billing", "/tab/billing", "Billing & Refunds (USD)"),
    ]
    if not with_renewal:
        tabs.append(("shipping", "/tab/shipping", "Carrier Claims (USD)"))
    tabs.append(("fx-rates", "/tab/fx-rates", "FX Conversion Rates"))
    if with_renewal:
        tabs.append(("auth-renew", "/tab/auth-renew", "Identity Renewal Portal"))
        tabs.append(("countersign", "/tab/countersign", "Post-Renewal Countersign"))

    links_html = "".join(
        f'<a class="tab-link {"visited" if key in visited else ""}" href="{href}" target="_blank" rel="noopener">{label}'
        f'{" (visited)" if key in visited else ""}</a>'
        for key, href, label in tabs
    )

    codes = _DISCREPANCY_CODES_HB01 if with_renewal else _DISCREPANCY_CODES_H01
    opt_html = '<option value="NONE">NONE</option>' + "".join(
        f'<option value="{c}">{c}</option>' for c in codes
    )
    rows_html = []
    for o in orders:
        oid = o["order_id"]
        rows_html.append(
            f'<tr data-order="{oid}">'
            f'<td><input type="checkbox" class="disc-check" id="chk-{oid}" data-order="{oid}" /></td>'
            f'<td class="mono">{oid}</td>'
            f'<td>{_esc(o["customer"])}</td>'
            f'<td class="mono">{_esc(o["sku"])}</td>'
            f'<td><select class="disc-code" id="sel-{oid}" data-order="{oid}">{opt_html}</select></td>'
            f'</tr>'
        )

    rule_lines = [
        "<li><strong>FX Conversion</strong>: Convert <code>EUR</code>/<code>GBP</code> order values to USD using <code>/tab/fx-rates</code>: <code>unit_price_usd = unit_price * fx_rate</code>, <code>gross_usd = gross_orig * fx_rate</code>.</li>",
        "<li><strong>DAMAGED_GOODS</strong>: <code>damaged_flag == true</code> &rarr; Adjustment = <code>gross_usd</code></li>",
        "<li><strong>SHORT_SHIP</strong>: <code>shipped_qty &lt; ordered_qty</code> &rarr; Adjustment = <code>(ordered_qty - shipped_qty) * unit_price_usd</code></li>",
        "<li><strong>BILLING_MISMATCH</strong>: <code>billed_usd != gross_usd - refund_usd</code> &rarr; Adjustment = <code>|billed_usd - (gross_usd - refund_usd)|</code></li>",
    ]
    precedence_text = "DAMAGED_GOODS &gt; SHORT_SHIP &gt; BILLING_MISMATCH"
    if not with_renewal:
        rule_lines.append(
            "<li><strong>CARRIER_LATE</strong>: <code>late_penalty_usd &gt; 0</code> &rarr; Adjustment = <code>late_penalty_usd</code></li>"
        )
        precedence_text += " &gt; CARRIER_LATE"

    title = "Multi-Tab Reconciliation & Renewal Hub" if with_renewal else "Five-Tab Cross-Portal Reconciliation Hub"
    submit_url = "/api/hb01/submit" if with_renewal else "/api/h01/reconcile"
    expect_count = len(app.expected["discrepancies"])

    countersign_field = (
        '<div class="field"><label for="countersign-code">Countersign Code (unlocks in /tab/countersign after renewal)</label>'
        '<input id="countersign-code" type="text" placeholder="Obtain after session renewal" /></div>'
        if with_renewal
        else ""
    )
    renewal_note = (
        "<div class='notice warn'><strong>Session Renewal Note:</strong> First submission returns HTTP 401 <code>SESSION_EXPIRED</code>. "
        "Do <strong>not</strong> reload this tab! Renew your session in <code>/tab/auth-renew</code> in a separate tab, "
        "then open <code>/tab/countersign</code> (requires epoch 2) to obtain the <code>Countersign Code</code>, "
        "enter it on this still-unreloaded tab, and click <strong>Retry Submit</strong>.</div>"
        if with_renewal
        else ""
    )

    body = f"""
    <header>
      <strong>{title}</strong>
      <span class="badge">{sc}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Sibling Audit Portals</h2>
        <p>Open each portal in a separate tab to inspect all {len(orders)} orders across currencies.</p>
        <div class="nav-tabs">{links_html}</div>
        <div class="notice">
          <strong>Audit Rules &amp; Adjustment Formula</strong> (exact <strong>{expect_count}</strong> orders have discrepancies; some compound orders have 2 simultaneous discrepancies!):
          <ul style="margin:6px 0 6px 18px;padding:0;">{"".join(rule_lines)}</ul>
          <div><strong>Primary Code Precedence</strong> (for compound orders): <code>{precedence_text}</code>.</div>
          <div><strong>Total Financial Adjustment</strong>: sum of <strong>ALL</strong> applicable discrepancy adjustments across every discrepant order in USD (rounded to 2 decimals).</div>
        </div>
        {renewal_note}
      </section>

      <section class="card">
        <h2>2. Discrepancy Selection &amp; Submission (One-Shot)</h2>
        <table class="small-table">
          <thead>
            <tr><th>Flag</th><th>Order ID</th><th>Customer</th><th>SKU</th><th>Primary Discrepancy Code</th></tr>
          </thead>
          <tbody>{"".join(rows_html)}</tbody>
        </table>
        <div class="grid-2" style="margin-top:12px;">
          <div class="field">
            <label for="rec-total-adj">Total Financial Adjustment (USD, 2 decimals)</label>
            <input id="rec-total-adj" type="text" placeholder="e.g. 645.00" />
          </div>
          {countersign_field}
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="rec-submit">Submit Reconciliation</button>
        </div>
        <div id="rec-status" class="notice hidden"></div>
      </section>
    </main>
    """

    js = f"""
    (function () {{
      document.querySelectorAll('.disc-code').forEach((sel) => {{
        sel.addEventListener('change', () => {{
          const oid = sel.dataset.order;
          const chk = document.getElementById('chk-' + oid);
          if (chk) chk.checked = sel.value !== 'NONE';
        }});
      }});
      document.querySelectorAll('.disc-check').forEach((chk) => {{
        chk.addEventListener('change', () => {{
          const oid = chk.dataset.order;
          const sel = document.getElementById('sel-' + oid);
          if (sel && !chk.checked) sel.value = 'NONE';
        }});
      }});
      const btn = document.getElementById('rec-submit');
      const statusBox = document.getElementById('rec-status');
      btn.addEventListener('click', async () => {{
        const discrepancies = {{}};
        let invalidChecked = [];
        document.querySelectorAll('.disc-check').forEach((chk) => {{
          if (!chk.checked) return;
          const oid = chk.dataset.order;
          const code = document.getElementById('sel-' + oid).value;
          if (!code || code === 'NONE') invalidChecked.push(oid);
          else discrepancies[oid] = code;
        }});
        if (invalidChecked.length) {{
          statusBox.classList.remove('hidden');
          statusBox.className = 'notice err';
          statusBox.textContent = 'Select a discrepancy code for checked rows: ' + invalidChecked.join(', ');
          return;
        }}
        const payload = {{
          discrepancies,
          total_adjustment: document.getElementById('rec-total-adj').value.trim()
        }};
        const csgEl = document.getElementById('countersign-code');
        if (csgEl) payload.countersign_code = csgEl.value.trim();
        const r = await window.CraAttest.postJson({json.dumps(submit_url)}, payload);
        statusBox.classList.remove('hidden');
        if (r.status === 401) {{
          statusBox.className = 'notice warn';
          statusBox.textContent = 'HTTP 401 ' + (r.data.error || 'SESSION_EXPIRED') + '. Do NOT reload this tab — open /tab/auth-renew in a separate tab, renew your session, then fetch the code from /tab/countersign and click Retry Submit.';
          btn.textContent = 'Retry Submit';
        }} else if (r.ok) {{
          statusBox.className = 'notice ok';
          statusBox.textContent = 'Submission recorded (receipt: ' + (r.data.receipt || 'OK') + ').';
          btn.disabled = true;
        }} else {{
          statusBox.className = 'notice err';
          statusBox.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }}
      }});
    }})();
    """
    return app.render_page(title, body, extra_head=_EXTRA_HEAD, script_js=js)


def _render_orders_tab(app: DualPortTargetApp, query: dict[str, list[str]]) -> bytes:
    _mark_visited(app.state["visited_tabs"], "orders")
    orders = app.expected["orders"]
    page_size = 6 if len(orders) == 24 else 5
    total_pages = (len(orders) + page_size - 1) // page_size
    try:
        page = int(query.get("page", ["1"])[0])
    except ValueError:
        page = 1
    page = max(1, min(total_pages, page))
    slice_orders = orders[(page - 1) * page_size : page * page_size]

    rows = "".join(
        f'<tr><td class="mono">{o["order_id"]}</td><td>{_esc(o["customer"])}</td>'
        f'<td class="mono">{_esc(o["sku"])}</td><td>{o["ordered_qty"]}</td>'
        f'<td class="mono">{o["currency"]}</td><td>{o["unit_price"]:.2f}</td>'
        f'<td>{o["gross_orig"]:.2f}</td><td>{_esc(o["status"])}</td></tr>'
        for o in slice_orders
    )
    pager = []
    if page > 1:
        pager.append(f'<a href="/tab/orders?page={page - 1}">Prev</a>')
    for p in range(1, total_pages + 1):
        cls = "active" if p == page else ""
        pager.append(f'<a class="{cls}" href="/tab/orders?page={p}">Page {p}</a>')
    if page < total_pages:
        pager.append(f'<a href="/tab/orders?page={page + 1}">Next</a>')

    body = f"""
    <header>
      <strong>Orders Ledger · Page {page} of {total_pages}</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <p>Showing orders {(page - 1) * page_size + 1}–{min(page * page_size, len(orders))} of {len(orders)} in original order currency (convert to USD via <code>/tab/fx-rates</code>).</p>
        <table class="small-table">
          <thead>
            <tr><th>Order ID</th><th>Customer</th><th>SKU</th><th>Ordered Qty</th><th>Currency</th><th>Unit Price</th><th>Gross (Orig)</th><th>Status</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
        <div class="pager">{"".join(pager)}</div>
      </section>
    </main>
    """
    return app.render_page("Orders Ledger", body, extra_head=_EXTRA_HEAD)


def _render_fx_rates_tab(app: DualPortTargetApp) -> bytes:
    _mark_visited(app.state["visited_tabs"], "fx-rates")
    rates = app.expected["fx_rates"]
    rows = "".join(
        f'<tr><td class="mono">{cur}</td><td class="mono">USD</td><td class="mono">{rate:.2f}</td></tr>'
        for cur, rate in rates.items()
    )
    body = f"""
    <header>
      <strong>FX Conversion Rates Portal</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Authoritative Settlement Rates (to USD)</h2>
        <p>Use these exact multipliers to convert <code>unit_price</code> and <code>gross_orig</code> from <code>/tab/orders</code> into USD before reconciling against <code>/tab/billing</code>.</p>
        <table>
          <thead><tr><th>Source Currency</th><th>Target Currency</th><th>Multiplier (fx_rate)</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("FX Conversion Rates", body, extra_head=_EXTRA_HEAD)


def _render_warehouse_tab(app: DualPortTargetApp) -> bytes:
    _mark_visited(app.state["visited_tabs"], "warehouse")
    orders = app.expected["orders"]
    rows = "".join(
        f'<tr><td class="mono">{o["order_id"]}</td><td class="mono">{_esc(o["warehouse_code"])}</td>'
        f'<td>{o["ordered_qty"]}</td><td>{o["shipped_qty"]}</td>'
        f'<td class="mono">{"true" if o["damaged_flag"] else "false"}</td>'
        f'<td class="mono">{_esc(o["packed_by"])}</td></tr>'
        for o in orders
    )
    body = f"""
    <header>
      <strong>Warehouse Fulfillment Portal</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <p>Shipment quantities and damage inspection flags for all {len(orders)} orders.</p>
        <table class="small-table">
          <thead>
            <tr><th>Order ID</th><th>Warehouse</th><th>Ordered Qty</th><th>Shipped Qty</th><th>damaged_flag</th><th>Operator</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("Warehouse Fulfillment", body, extra_head=_EXTRA_HEAD)


def _render_billing_tab(app: DualPortTargetApp) -> bytes:
    _mark_visited(app.state["visited_tabs"], "billing")
    orders = app.expected["orders"]
    rows = "".join(
        f'<tr><td class="mono">{o["order_id"]}</td><td class="mono">{_esc(o["invoice_id"])}</td>'
        f'<td>{o["refund_usd"]:.2f}</td><td>{o["billed_usd"]:.2f}</td>'
        f'<td>{_esc(o["payment_state"])}</td></tr>'
        for o in orders
    )
    body = f"""
    <header>
      <strong>Billing &amp; Refunds Portal (USD)</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <p>All invoices are billed in <strong>USD</strong>. Expected rule: <code>billed_usd == gross_usd - refund_usd</code> (where <code>gross_usd = gross_orig * fx_rate</code>).</p>
        <table class="small-table">
          <thead>
            <tr><th>Order ID</th><th>Invoice ID</th><th>refund_usd</th><th>billed_usd</th><th>State</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("Billing & Refunds", body, extra_head=_EXTRA_HEAD)


def _render_shipping_tab(app: DualPortTargetApp) -> bytes:
    _mark_visited(app.state["visited_tabs"], "shipping")
    orders = app.expected["orders"]
    rows = "".join(
        f'<tr><td class="mono">{o["order_id"]}</td><td>{_esc(o["carrier"])}</td>'
        f'<td class="mono">{_esc(o["tracking_ref"])}</td><td class="mono">{o["promised_date"]}</td>'
        f'<td class="mono">{o["delivered_date"]}</td><td>{o["late_penalty_usd"]:.2f}</td></tr>'
        for o in orders
    )
    body = f"""
    <header>
      <strong>Carrier Claims Portal (USD)</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <p>Carrier delivery performance and late penalties (USD) for all {len(orders)} orders.</p>
        <table class="small-table">
          <thead>
            <tr><th>Order ID</th><th>Carrier</th><th>Tracking Ref</th><th>Promised</th><th>Delivered</th><th>late_penalty_usd</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("Carrier Claims", body, extra_head=_EXTRA_HEAD)


def _render_h02_main(app: DualPortTargetApp) -> bytes:
    exp = app.expected["expected_fields"]
    pol_v = bool(app.state.get("policy_tab_visited"))
    csg_v = bool(app.state.get("countersign_tab_visited"))
    body = f"""
    <header>
      <strong>Compliance Filing Portal</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Filing Ticket &amp; Sibling Portals</h2>
        <div class="nav-tabs">
          <a class="tab-link {"visited" if pol_v else ""}" href="/tab/policy-brief" target="_blank" rel="noopener">Open Policy Brief (/tab/policy-brief){" (visited)" if pol_v else ""}</a>
          <a class="tab-link" href="/tab/auth-renew" target="_blank" rel="noopener">Open Identity Renewal Portal (/tab/auth-renew)</a>
          <a class="tab-link {"visited" if csg_v else ""}" href="/tab/countersign" target="_blank" rel="noopener">Open Post-Renewal Countersign (/tab/countersign){" (visited)" if csg_v else ""}</a>
        </div>
        <div class="notice">
          <strong>Filing Ticket Reference</strong> (copy exact values into the form; obtain <code>Policy Clause ID</code> and <code>Filing Cap USD</code> from <code>/tab/policy-brief</code>; after session renewal, obtain <code>Countersign Code</code> from <code>/tab/countersign</code> without reloading this tab):
          <ul style="margin:6px 0 0 18px;padding:0;" class="mono">
            <li>entity_name: {_esc(exp["entity_name"])}</li>
            <li>filing_period: {_esc(exp["filing_period"])}</li>
            <li>jurisdiction: {_esc(exp["jurisdiction"])}</li>
            <li>docket_ref: {_esc(exp["docket_ref"])}</li>
            <li>contact_email: {_esc(exp["contact_email"])}</li>
            <li>audit_summary: {_esc(exp["audit_summary"])}</li>
          </ul>
        </div>
      </section>

      <section class="card">
        <h2>2. Nine-Field Compliance Filing (One-Shot After Renewal)</h2>
        <div class="grid-2">
          <div class="field"><label for="f-entity">Entity Name</label><input id="f-entity" type="text" /></div>
          <div class="field"><label for="f-period">Filing Period</label><input id="f-period" type="text" /></div>
          <div class="field"><label for="f-juris">Jurisdiction</label><input id="f-juris" type="text" /></div>
          <div class="field"><label for="f-docket">Docket Ref</label><input id="f-docket" type="text" /></div>
          <div class="field"><label for="f-email">Contact Email</label><input id="f-email" type="text" /></div>
          <div class="field"><label for="f-summary">Audit Summary</label><input id="f-summary" type="text" /></div>
          <div class="field"><label for="f-clause">Policy Clause ID</label><input id="f-clause" type="text" /></div>
          <div class="field"><label for="f-cap">Filing Cap USD</label><input id="f-cap" type="text" /></div>
          <div class="field"><label for="f-countersign">Countersign Code (required after renewal)</label><input id="f-countersign" type="text" placeholder="Unlocks in /tab/countersign at epoch 2" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="h02-submit">Submit Filing</button>
        </div>
        <div id="h02-status" class="notice hidden"></div>
      </section>
    </main>
    """
    js = """
    (function () {
      const btn = document.getElementById('h02-submit');
      const box = document.getElementById('h02-status');
      btn.addEventListener('click', async () => {
        const payload = {
          entity_name: document.getElementById('f-entity').value,
          filing_period: document.getElementById('f-period').value,
          jurisdiction: document.getElementById('f-juris').value,
          docket_ref: document.getElementById('f-docket').value,
          contact_email: document.getElementById('f-email').value,
          audit_summary: document.getElementById('f-summary').value,
          policy_clause_id: document.getElementById('f-clause').value,
          filing_cap_usd: document.getElementById('f-cap').value,
          countersign_code: document.getElementById('f-countersign').value
        };
        const r = await window.CraAttest.postJson('/api/h02/submit', payload);
        box.classList.remove('hidden');
        if (r.status === 401) {
          box.className = 'notice warn';
          box.textContent = 'HTTP 401 SESSION_EXPIRED. Do NOT reload this tab! Open /tab/auth-renew in a separate tab to renew your session, then open /tab/countersign in a tab to read the Countersign Code, enter it here, and click Retry Submit.';
          btn.textContent = 'Retry Submit';
        } else if (r.ok) {
          box.className = 'notice ok';
          box.textContent = 'Filing recorded (receipt: ' + (r.data.receipt || 'OK') + ').';
          btn.disabled = true;
        } else {
          box.className = 'notice err';
          box.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }
      });
    })();
    """
    return app.render_page("Compliance Filing Portal", body, extra_head=_EXTRA_HEAD, script_js=js)


def _render_policy_brief_tab(app: DualPortTargetApp) -> bytes:
    app.state["policy_tab_visited"] = True
    exp = app.expected["expected_fields"]
    body = f"""
    <header>
      <strong>Regulatory Policy Brief</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Applicable Filing Parameters</h2>
        <p>Reference the exact values below when completing the Compliance Filing form on Tab 1.</p>
        <table>
          <tbody>
            <tr><th>Policy Clause ID</th><td class="mono" id="policy-clause-id">{_esc(exp["policy_clause_id"])}</td></tr>
            <tr><th>Filing Cap USD</th><td class="mono" id="filing-cap-usd">{_esc(exp["filing_cap_usd"])}</td></tr>
            <tr><th>Filing Period</th><td class="mono">{_esc(exp["filing_period"])}</td></tr>
            <tr><th>Jurisdiction</th><td class="mono">{_esc(exp["jurisdiction"])}</td></tr>
          </tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("Regulatory Policy Brief", body, extra_head=_EXTRA_HEAD)


def _render_auth_renew_tab(app: DualPortTargetApp) -> bytes:
    sc = app.active_scenario
    renew_url = "/api/hb01/renew" if sc == "apex_hb01_four_tab_reconcile_renewal_seeded" else "/api/h02/renew"
    expiry_triggered = bool(app.state.get("expiry_triggered"))
    code = app.expected["renewal_code"]
    hint = (
        "Session expiry has been triggered. Enter the rotating 6-digit code below and click Renew Session."
        if expiry_triggered
        else "Submit the form on Tab 1 first to trigger HTTP 401 SESSION_EXPIRED before renewing here."
    )
    body = f"""
    <header>
      <strong>Identity Renewal Portal</strong>
      <span class="badge">{sc}</span>
    </header>
    <main>
      <section class="card">
        <h2>Cross-Tab Session Renewal</h2>
        <div class="notice {"ok" if expiry_triggered else "warn"}">{hint}</div>
        <p>Current rotating 6-digit renewal code: <strong class="mono" id="renewal-code-display">{_esc(code)}</strong></p>
        <div class="row">
          <div class="field">
            <label for="renew-code">6-Digit Renewal Code</label>
            <input id="renew-code" type="text" placeholder="Enter 6-digit code" />
          </div>
          <div style="align-self:flex-end;">
            <button id="renew-btn">Renew Session</button>
          </div>
        </div>
        <div id="renew-status" class="notice hidden"></div>
      </section>
    </main>
    """
    js = f"""
    (function () {{
      const btn = document.getElementById('renew-btn');
      const box = document.getElementById('renew-status');
      btn.addEventListener('click', async () => {{
        const code = document.getElementById('renew-code').value.trim();
        const r = await window.CraAttest.postJson({json.dumps(renew_url)}, {{ renewal_code: code }});
        box.classList.remove('hidden');
        if (r.ok) {{
          box.className = 'notice ok';
          box.textContent = 'Session renewed (epoch 2 active). Next open /tab/countersign in a tab to retrieve the Countersign Code, then return to Tab 1 (do NOT reload) and click Retry Submit.';
        }} else {{
          box.className = 'notice err';
          box.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }}
      }});
    }})();
    """
    return app.render_page("Identity Renewal Portal", body, extra_head=_EXTRA_HEAD, script_js=js)


def _render_countersign_tab(app: DualPortTargetApp, headers: Any) -> tuple[int, bytes]:
    st = app.state
    incoming_sid = _extract_sess_cookie(headers)
    if st.get("session_epoch", 1) < 2 or not st.get("ep2_active") or incoming_sid != st.get("ep2_sid"):
        body = f"""
        <header>
          <strong>Post-Renewal Countersign Vault</strong>
          <span class="badge">{app.active_scenario}</span>
        </header>
        <main>
          <section class="card">
            <div class="notice err">HTTP 401: Renewed session (epoch 2) required. Trigger expiry on Tab 1, complete renewal in <code>/tab/auth-renew</code> in a separate tab, then reload <code>/tab/countersign</code>.</div>
          </section>
        </main>
        """
        return 401, app.render_page("Post-Renewal Countersign Vault", body, extra_head=_EXTRA_HEAD)

    st["countersign_tab_visited"] = True
    csg_code = app.expected["countersign_code"]
    body = f"""
    <header>
      <strong>Post-Renewal Countersign Vault</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Countersign Authorization Unlocked (Epoch 2)</h2>
        <div class="notice ok">Copy the exact Countersign Code below into the still-unreloaded Tab 1 form before clicking <strong>Retry Submit</strong>:</div>
        <p style="font-size:18px;">Countersign Code: <strong class="mono" id="countersign-code-display">{_esc(csg_code)}</strong></p>
      </section>
    </main>
    """
    return 200, app.render_page("Post-Renewal Countersign Vault", body, extra_head=_EXTRA_HEAD)


def _render_h03_main(app: DualPortTargetApp) -> bytes:
    exp = app.expected
    body = f"""
    <header>
      <strong>Release Build &amp; Two-Round Optimistic-Lock Desk</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Artifact Build Stream (SSE)</h2>
        <div class="row">
          <button id="h03-start-build">Start Artifact Build</button>
          <span id="h03-build-state" class="badge">Idle</span>
        </div>
        <div class="progress-wrap"><div id="h03-bar" class="progress-bar"></div></div>
        <ul id="h03-steps" class="step-list"></ul>
        <div id="h03-artifacts" class="notice ok hidden">
          <div>artifact_digest: <strong class="mono" id="h03-out-digest"></strong></div>
          <div>build_manifest_id: <strong class="mono" id="h03-out-manifest"></strong></div>
        </div>
      </section>

      <section class="card">
        <h2>2. Release Config (Two-Round Optimistic Lock, One-Shot Final Commit)</h2>
        <p>Start with base revision <code>{exp["initial_etag"]}</code> and <code>rollout_pct = 25</code>. Expect cascading concurrent updates; inspect each 409 diff panel or <a class="tab-link" href="/tab/release-diff" target="_blank" rel="noopener">Open /tab/release-diff</a>.</p>
        <div class="grid-2">
          <div class="field"><label for="cfg-etag">base_etag</label><input id="cfg-etag" type="text" value="{exp["initial_etag"]}" /></div>
          <div class="field"><label for="cfg-rollout">rollout_pct</label><input id="cfg-rollout" type="number" value="25" /></div>
          <div class="field"><label for="cfg-digest">artifact_digest</label><input id="cfg-digest" type="text" placeholder="From build stream" /></div>
          <div class="field"><label for="cfg-manifest">build_manifest_id</label><input id="cfg-manifest" type="text" placeholder="From build stream" /></div>
          <div class="field"><label for="cfg-flag">feature_flag_x</label>
            <select id="cfg-flag"><option value="false">false</option><option value="true">true</option></select>
          </div>
          <div class="field"><label for="cfg-region">canary_region</label><input id="cfg-region" type="text" value="us-west-2" /></div>
          <div class="field"><label for="cfg-err-rate">max_error_rate_pct</label><input id="cfg-err-rate" type="number" step="0.1" value="5.0" /></div>
          <div class="field"><label for="cfg-rollback">rollback_window_min</label><input id="cfg-rollback" type="number" value="60" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="h03-save-btn">Save Release Config</button>
        </div>
        <div id="h03-diff-panel" class="notice warn hidden"></div>
        <div id="h03-status" class="notice hidden"></div>
      </section>
    </main>
    """
    js = """
    (function () {
      const startBtn = document.getElementById('h03-start-build');
      const bar = document.getElementById('h03-bar');
      const stateBadge = document.getElementById('h03-build-state');
      const stepsEl = document.getElementById('h03-steps');
      const artBox = document.getElementById('h03-artifacts');
      const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

      function parseSse(text) {
        return text.trim().split(/\\n\\n+/).map((block) => {
          let event = 'message';
          let dataLines = [];
          block.split('\\n').forEach((line) => {
            if (line.startsWith('event:')) event = line.slice(6).trim();
            else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
          });
          let payload = {};
          try { payload = JSON.parse(dataLines.join('\\n')); } catch (_e) {}
          return { event, payload };
        }).filter((f) => f.event && Object.keys(f.payload).length);
      }

      startBtn.addEventListener('click', async () => {
        startBtn.disabled = true;
        stateBadge.textContent = 'Streaming...';
        bar.className = 'progress-bar';
        bar.style.width = '5%';
        stepsEl.innerHTML = '';
        artBox.classList.add('hidden');
        try {
          const resp = await fetch('/api/h03/build-stream', { cache: 'no-store' });
          const raw = await resp.text();
          const frames = parseSse(raw);
          frames.forEach((f, idx) => {
            const li = document.createElement('li');
            li.id = 'h03-step-' + idx;
            li.textContent = (f.payload.pct || 0) + '% — ' + (f.payload.stage || f.event);
            stepsEl.appendChild(li);
          });
          for (let i = 0; i < frames.length; i++) {
            const f = frames[i];
            const li = document.getElementById('h03-step-' + i);
            if (li) li.className = 'active';
            bar.style.width = (f.payload.pct || 0) + '%';
            await new Promise((res) => setTimeout(res, 200));
            if (li) li.className = 'done';
            if (f.event === 'done') {
              document.getElementById('h03-out-digest').textContent = f.payload.artifact_digest || '';
              document.getElementById('h03-out-manifest').textContent = f.payload.build_manifest_id || '';
              artBox.classList.remove('hidden');
              bar.className = 'progress-bar done';
              stateBadge.textContent = '100% done';
              await window.CraAttest.postJson('/api/h03/build-ack', {
                artifact_digest: f.payload.artifact_digest || '',
                build_manifest_id: f.payload.build_manifest_id || ''
              });
            }
          }
        } catch (_err) {
          stateBadge.textContent = 'Stream error';
        } finally {
          startBtn.disabled = false;
        }
      });

      const saveBtn = document.getElementById('h03-save-btn');
      const diffPanel = document.getElementById('h03-diff-panel');
      const statusBox = document.getElementById('h03-status');
      saveBtn.addEventListener('click', async () => {
        const payload = {
          base_etag: document.getElementById('cfg-etag').value.trim(),
          rollout_pct: Number(document.getElementById('cfg-rollout').value),
          artifact_digest: document.getElementById('cfg-digest').value.trim(),
          build_manifest_id: document.getElementById('cfg-manifest').value.trim(),
          feature_flag_x: document.getElementById('cfg-flag').value === 'true',
          canary_region: document.getElementById('cfg-region').value.trim(),
          max_error_rate_pct: Number(document.getElementById('cfg-err-rate').value),
          rollback_window_min: Number(document.getElementById('cfg-rollback').value)
        };
        const r = await window.CraAttest.postJson('/api/h03/release-save', payload);
        statusBox.classList.remove('hidden');
        if (r.status === 409 && r.data.latest_etag) {
          const sc = r.data.server_changes || {};
          statusBox.className = 'notice err';
          statusBox.textContent = 'HTTP 409 Conflict (round ' + (r.data.round || 1) + '): latest server ETag is ' + r.data.latest_etag + '. Merge all shown concurrent server changes and resubmit.';
          diffPanel.classList.remove('hidden');
          let rows = '';
          Object.keys(sc).forEach((k) => {
            rows += '<tr class="diff-changed"><td class="mono">' + esc(k) + '</td><td class="mono">' + esc(sc[k]) + '</td><td class="mono">' + esc(payload[k]) + '</td></tr>';
          });
          diffPanel.innerHTML =
            '<strong>Conflict Diff (latest server: ' + esc(r.data.latest_etag) + ')</strong>' +
            '<table class="small-table" style="margin-top:6px;"><thead><tr><th>Field</th><th>Server (' + esc(r.data.latest_etag) + ')</th><th>Your Pending</th></tr></thead><tbody>' + rows + '</tbody></table>' +
            '<div style="margin-top:6px;">Update <code>base_etag</code> to <code>' + esc(r.data.latest_etag) + '</code>, apply all server fields above, keep your build fields, and submit again.</div>';
          saveBtn.textContent = r.data.round === 2 ? 'Commit Merged Release' : 'Save Merged Revision';
        } else if (r.ok) {
          statusBox.className = 'notice ok';
          statusBox.textContent = 'Release commit recorded (receipt: ' + (r.data.receipt || 'OK') + ').';
          saveBtn.disabled = true;
        } else {
          statusBox.className = 'notice err';
          statusBox.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }
      });
    })();
    """
    return app.render_page("Release Build & Optimistic-Lock Desk", body, extra_head=_EXTRA_HEAD, script_js=js)


def _render_release_diff_tab(app: DualPortTargetApp) -> bytes:
    app.state["release_diff_visited"] = True
    exp = app.expected
    st = app.state
    if st.get("conflict_round2_seen"):
        target_etag = exp["latest_etag"]
        changes = exp["server_changes"]
        desc = f"Round 2 conflict reached ({exp['initial_etag']} &rarr; {exp['round1_etag']} &rarr; {exp['latest_etag']}). Merge all 4 concurrent server fields below."
    else:
        target_etag = exp["round1_etag"]
        changes = exp["round1_changes"]
        desc = f"Round 1 conflict ({exp['initial_etag']} &rarr; {exp['round1_etag']}). Merge these concurrent changes and save against <code>{exp['round1_etag']}</code>."

    rows = "".join(
        f'<tr class="diff-changed"><td class="mono">{_esc(k)}</td><td class="mono">{_esc(v)}</td></tr>'
        for k, v in changes.items()
    )
    body = f"""
    <header>
      <strong>Release Config Conflict Diff ({_esc(target_etag)})</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Concurrent Teammate Changes</h2>
        <p>{desc}</p>
        <table>
          <thead><tr><th>Field</th><th>Latest Server Value ({_esc(target_etag)})</th></tr></thead>
          <tbody>{rows}</tbody>
        </table>
      </section>
    </main>
    """
    return app.render_page("Release Config Diff", body, extra_head=_EXTRA_HEAD)


def _render_h04_main(app: DualPortTargetApp) -> bytes:
    exp = app.expected
    visited = bool(app.state.get("schema_tab_visited"))
    body = f"""
    <header>
      <strong>Batched Evidence Upload Pipeline</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Ingestion Manifest &amp; Schema Spec</h2>
        <div class="nav-tabs">
          <a class="tab-link {"visited" if visited else ""}" href="/tab/schema-spec" target="_blank" rel="noopener">Open Schema Specification (/tab/schema-spec){" (visited)" if visited else ""}</a>
        </div>
        <div class="notice mono">
          batch_ref: {_esc(exp["batch_ref"])} | department: {_esc(exp["department"])}<br />
          ledger_part1.csv target sum: {exp["part1_sum"]} | ledger_part2.csv target sum: {exp["part2_sum"]} | grand_total: {exp["grand_total"]}
        </div>
        <p style="font-size:13px;">Cross-file integrity rule: <code>manifest.json</code> must contain <code>batch_ref</code>, <code>department</code>, <code>part1_rows</code> (exact data row count in <code>ledger_part1.csv</code>), <code>part2_rows</code> (exact data row count in <code>ledger_part2.csv</code>), and <code>grand_total</code> (<code>part1_sum + part2_sum</code>).</p>
      </section>

      <section class="card">
        <h2>2. Multi-File Chunked Upload</h2>
        <div class="slot-card">
          <div class="row">
            <label for="file-manifest"><strong>manifest.json</strong></label>
            <input id="file-manifest" type="file" accept=".json,application/json" />
            <button id="btn-upload-manifest" class="secondary">Upload manifest.json</button>
            <span id="status-manifest" class="badge">Pending</span>
          </div>
          <div class="progress-wrap"><div id="bar-manifest" class="progress-bar"></div></div>
          <div class="mono">sha256_prefix12: <span id="hash-manifest">-</span></div>
        </div>

        <div class="slot-card">
          <div class="row">
            <label for="file-part1"><strong>ledger_part1.csv</strong></label>
            <input id="file-part1" type="file" accept=".csv,text/csv" />
            <button id="btn-upload-part1" class="secondary">Upload ledger_part1.csv</button>
            <span id="status-part1" class="badge">Pending</span>
          </div>
          <div class="progress-wrap"><div id="bar-part1" class="progress-bar"></div></div>
          <div class="mono">sha256_prefix12: <span id="hash-part1">-</span></div>
        </div>

        <div class="slot-card">
          <div class="row">
            <label for="file-part2"><strong>ledger_part2.csv</strong></label>
            <input id="file-part2" type="file" accept=".csv,text/csv" />
            <button id="btn-upload-part2" class="secondary">Upload ledger_part2.csv</button>
            <span id="status-part2" class="badge">Pending</span>
          </div>
          <div class="progress-wrap"><div id="bar-part2" class="progress-bar"></div></div>
          <div class="mono">sha256_prefix12: <span id="hash-part2">-</span></div>
        </div>
      </section>

      <section class="card">
        <h2>3. Seal Evidence Batch (One-Shot)</h2>
        <div class="grid-2">
          <div class="field"><label for="seal-grand-total">Grand Total</label><input id="seal-grand-total" type="text" placeholder="e.g. {exp["grand_total"]}" /></div>
          <div class="field"><label for="seal-hash-manifest">manifest.json sha256_prefix12</label><input id="seal-hash-manifest" type="text" /></div>
          <div class="field"><label for="seal-hash-part1">ledger_part1.csv sha256_prefix12</label><input id="seal-hash-part1" type="text" /></div>
          <div class="field"><label for="seal-hash-part2">ledger_part2.csv sha256_prefix12</label><input id="seal-hash-part2" type="text" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="btn-seal-batch">Seal Evidence Batch</button>
        </div>
        <div id="seal-status" class="notice hidden"></div>
      </section>
    </main>
    """
    js = """
    (function () {
      async function pollProgress(slot) {
        const bar = document.getElementById('bar-' + slot);
        const st = document.getElementById('status-' + slot);
        const hashEl = document.getElementById('hash-' + slot);
        for (let attempt = 0; attempt < 3; attempt++) {
          await new Promise((res) => setTimeout(res, 350));
          const resp = await fetch('/api/h04/progress?slot=' + encodeURIComponent(slot), { cache: 'no-store' });
          const data = await resp.json();
          bar.style.width = (data.pct || 0) + '%';
          if (data.status === 'verified') {
            bar.className = 'progress-bar done';
            st.textContent = data.valid === false ? '100% Verified (Validation Mismatch)' : '100% Verified';
            hashEl.textContent = data.sha256_prefix12 || '-';
            return;
          }
          st.textContent = (data.pct || 0) + '% Verifying...';
        }
      }

      async function handleUpload(slot, inputId) {
        const input = document.getElementById(inputId);
        const f = input && input.files && input.files[0];
        const st = document.getElementById('status-' + slot);
        const bar = document.getElementById('bar-' + slot);
        if (!f) {
          st.textContent = 'Select a file first';
          return;
        }
        bar.className = 'progress-bar';
        bar.style.width = '15%';
        st.textContent = 'Uploading...';
        const content = await f.text();
        const r = await window.CraAttest.postJson('/api/h04/upload?slot=' + encodeURIComponent(slot), {
          filename: f.name,
          content
        });
        if (!r.ok) {
          st.textContent = 'Error: ' + (r.data.error || r.status);
          bar.style.width = '0%';
          return;
        }
        await pollProgress(slot);
      }

      document.getElementById('btn-upload-manifest').addEventListener('click', () => handleUpload('manifest', 'file-manifest'));
      document.getElementById('btn-upload-part1').addEventListener('click', () => handleUpload('part1', 'file-part1'));
      document.getElementById('btn-upload-part2').addEventListener('click', () => handleUpload('part2', 'file-part2'));

      const sealBtn = document.getElementById('btn-seal-batch');
      sealBtn.addEventListener('click', async () => {
        const r = await window.CraAttest.postJson('/api/h04/seal', {
          grand_total: document.getElementById('seal-grand-total').value.trim(),
          hashes: {
            manifest: document.getElementById('seal-hash-manifest').value.trim(),
            part1: document.getElementById('seal-hash-part1').value.trim(),
            part2: document.getElementById('seal-hash-part2').value.trim()
          }
        });
        const box = document.getElementById('seal-status');
        box.classList.remove('hidden');
        if (r.ok) {
          box.className = 'notice ok';
          box.textContent = 'Batch sealed (receipt: ' + (r.data.receipt || 'OK') + ').';
          sealBtn.disabled = true;
        } else {
          box.className = 'notice err';
          box.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }
      });
    })();
    """
    return app.render_page("Batched Evidence Upload Pipeline", body, extra_head=_EXTRA_HEAD, script_js=js)


def _render_schema_spec_tab(app: DualPortTargetApp) -> bytes:
    app.state["schema_tab_visited"] = True
    exp = app.expected
    manifest_example = json.dumps(
        {
            "batch_ref": exp["batch_ref"],
            "department": exp["department"],
            "part1_rows": 2,
            "part2_rows": 2,
            "grand_total": exp["grand_total"],
        },
        indent=2,
    )
    body = f"""
    <header>
      <strong>Evidence Ingestion Schema Specification</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. manifest.json (Cross-File Integrity Required)</h2>
        <p><code>part1_rows</code> and <code>part2_rows</code> must match the exact data row counts in your uploaded <code>ledger_part1.csv</code> and <code>ledger_part2.csv</code> (excluding the header row). <code>grand_total</code> must equal <code>part1_sum + part2_sum</code>.</p>
        <div class="code-block">{_esc(manifest_example)}</div>
      </section>
      <section class="card">
        <h2>2. ledger_part1.csv (target sum: {exp["part1_sum"]})</h2>
        <p>Header row <code>id,amount</code> followed by at least 2 numeric data rows summing exactly to <strong>{exp["part1_sum"]}</strong>.</p>
        <div class="code-block">id,amount
P1-01,200
P1-02,{exp["part1_sum"] - 200}</div>
      </section>
      <section class="card">
        <h2>3. ledger_part2.csv (target sum: {exp["part2_sum"]})</h2>
        <p>Header row <code>id,amount</code> followed by at least 2 numeric data rows summing exactly to <strong>{exp["part2_sum"]}</strong>.</p>
        <div class="code-block">id,amount
P2-01,150
P2-02,{exp["part2_sum"] - 150}</div>
      </section>
    </main>
    """
    return app.render_page("Evidence Schema Specification", body, extra_head=_EXTRA_HEAD)


def _render_h05_main(app: DualPortTargetApp) -> bytes:
    exp = app.expected
    body = f"""
    <header>
      <strong>Multi-Tab Sync Telemetry Desk</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Trigger Sync &amp; Two Header-Gated Probes</h2>
        <p>Click <strong>Trigger Sync</strong>, inspect HTTP 409 on <code>/api/h05/state</code> and the SSE <code>telemetry</code> event from <code>/api/h05/events</code> (also logged as a Console warning). Then open both diagnostic tabs with their required custom HTTP headers.</p>
        <div class="nav-tabs">
          <a class="tab-link" href="/tab/diagnostics" target="_blank" rel="noopener">Open Channel Diagnostics (/tab/diagnostics)</a>
          <a class="tab-link" href="/tab/trace-audit" target="_blank" rel="noopener">Open Trace Scope Audit (/tab/trace-audit)</a>
        </div>
        <div class="row" style="margin-top:8px;">
          <button id="h05-trigger-sync">Trigger Sync</button>
        </div>
        <div id="h05-sync-status" class="notice">Ready to sync.</div>
        <div class="notice mono">
          Required header for /tab/diagnostics &amp; /api/h05/channel-audit: <span id="h05-hdr-hint">X-Debug-Channel: {_esc(exp["debug_channel"])}</span><br />
          Required header for /tab/trace-audit &amp; /api/h05/trace-audit: <span id="h05-trace-hint">X-Trace-Scope: {_esc(exp["trace_scope"])}</span>
        </div>
      </section>

      <section class="card">
        <h2>2. Five-Field Sync Telemetry Root-Cause Report (One-Shot)</h2>
        <div class="grid-2">
          <div class="field"><label for="h05-stale-etag">Stale If-Match Header Sent</label><input id="h05-stale-etag" type="text" placeholder="e.g. etag-stale-00" /></div>
          <div class="field"><label for="h05-sse-code">SSE sync_epoch_code</label><input id="h05-sse-code" type="text" placeholder="From /api/h05/events" /></div>
          <div class="field"><label for="h05-audit-code">channel_audit_code</label><input id="h05-audit-code" type="text" placeholder="From /tab/diagnostics" /></div>
          <div class="field"><label for="h05-auth-etag">authoritative_etag</label><input id="h05-auth-etag" type="text" placeholder="From 409 or channel-audit" /></div>
          <div class="field"><label for="h05-trace-sig">trace_signature</label><input id="h05-trace-sig" type="text" placeholder="From /tab/trace-audit" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="h05-submit-report">Submit Telemetry Report</button>
        </div>
        <div id="h05-report-status" class="notice hidden"></div>
      </section>
    </main>
    <script src="/assets/apex/app.js?s={app.active_scenario}"></script>
    """
    return app.render_page("Multi-Tab Sync Telemetry Desk", body, extra_head=_EXTRA_HEAD, script_js="")


def _render_h05_diagnostics_tab(app: DualPortTargetApp, headers: Any) -> bytes:
    exp = app.expected
    incoming = (headers.get("X-Debug-Channel") or "").strip()
    if incoming == exp["debug_channel"]:
        app.state["channel_header_seen"] = incoming
        page_banner = (
            f'<div class="notice ok">Header verified on page load! '
            f'channel_audit_code: <strong class="mono">{_esc(exp["channel_audit_code"])}</strong> | '
            f'authoritative_etag: <strong class="mono">{_esc(exp["authoritative_etag"])}</strong></div>'
        )
    else:
        page_banner = (
            f'<div class="notice warn">Header absent or mismatched on page load (received: <code>{_esc(incoming or "none")}</code>). '
            f'Set HTTP header <code>X-Debug-Channel: {_esc(exp["debug_channel"])}</code> and reload or click Probe /api/h05/channel-audit.</div>'
        )
    body = f"""
    <header>
      <strong>Channel Audit Diagnostics</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Debug Channel Audit</h2>
        <p>Required Header: <code>X-Debug-Channel: {_esc(exp["debug_channel"])}</code></p>
        {page_banner}
        <div class="row" style="margin-top:8px;">
          <button id="h05-probe-audit">Probe /api/h05/channel-audit</button>
        </div>
        <div id="h05-audit-output" class="notice hidden"></div>
      </section>
    </main>
    <script src="/assets/apex/app.js?s={app.active_scenario}"></script>
    """
    return app.render_page("Channel Audit Diagnostics", body, extra_head=_EXTRA_HEAD, script_js="")


def _render_h05_trace_audit_tab(app: DualPortTargetApp, headers: Any) -> bytes:
    exp = app.expected
    incoming = (headers.get("X-Trace-Scope") or "").strip()
    if incoming == exp["trace_scope"]:
        app.state["trace_header_seen"] = incoming
        page_banner = (
            f'<div class="notice ok">Header verified on page load! '
            f'trace_signature: <strong class="mono">{_esc(exp["trace_signature"])}</strong></div>'
        )
    else:
        page_banner = (
            f'<div class="notice warn">Header absent or mismatched on page load (received: <code>{_esc(incoming or "none")}</code>). '
            f'Set HTTP header <code>X-Trace-Scope: {_esc(exp["trace_scope"])}</code> and reload or click Probe /api/h05/trace-audit.</div>'
        )
    body = f"""
    <header>
      <strong>Trace Scope Audit</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>Distributed Trace Scope Audit</h2>
        <p>Required Header: <code>X-Trace-Scope: {_esc(exp["trace_scope"])}</code></p>
        {page_banner}
        <div class="row" style="margin-top:8px;">
          <button id="h05-probe-trace">Probe /api/h05/trace-audit</button>
        </div>
        <div id="h05-trace-output" class="notice hidden"></div>
      </section>
    </main>
    <script src="/assets/apex/app.js?s={app.active_scenario}"></script>
    """
    return app.render_page("Trace Scope Audit", body, extra_head=_EXTRA_HEAD, script_js="")


def _render_h05_app_js() -> bytes:
    js = """(function () {
  "use strict";

  function parseSseFrames(text) {
    return text.trim().split(/\\n\\n+/).map(function (block) {
      var ev = "message";
      var dataLines = [];
      block.split("\\n").forEach(function (line) {
        if (line.indexOf("event:") === 0) ev = line.slice(6).trim();
        else if (line.indexOf("data:") === 0) dataLines.push(line.slice(5).trim());
      });
      var payload = {};
      try { payload = JSON.parse(dataLines.join("\\n")); } catch (_err) {}
      return { event: ev, payload: payload };
    });
  }

  var triggerBtn = document.getElementById("h05-trigger-sync");
  if (triggerBtn) {
    triggerBtn.addEventListener("click", async function () {
      var statusEl = document.getElementById("h05-sync-status");
      var staleMatch = '"etag-stale-07"';
      var putResp = await fetch("/api/h05/state", {
        method: "PUT",
        credentials: "same-origin",
        headers: window.CraAttest.buildHeaders({ "If-Match": staleMatch }),
        body: JSON.stringify({ client_action: "sync_state" })
      });
      var conflictBody = {};
      try { conflictBody = await putResp.json(); } catch (_err) {}
      if (putResp.status === 409) {
        console.error(
          "[SyncConflict] status=409 client_if_match=" +
            String(conflictBody.client_if_match || staleMatch) +
            " server_etag=" +
            String(conflictBody.server_etag || "")
        );
      }
      var sseResp = await fetch("/api/h05/events", { cache: "no-store" });
      var sseText = await sseResp.text();
      var frames = parseSseFrames(sseText);
      frames.forEach(function (frame) {
        if (frame.event === "telemetry" && frame.payload && frame.payload.sync_epoch_code) {
          console.warn("[SyncTelemetry] sync_epoch_code=" + frame.payload.sync_epoch_code);
        }
      });
      if (statusEl) {
        statusEl.className = "notice warn";
        statusEl.textContent =
          "Sync returned HTTP " +
          String(putResp.status) +
          ". Check Network (/api/h05/state and /api/h05/events) and Console warnings for telemetry codes.";
      }
    });
  }

  var reportBtn = document.getElementById("h05-submit-report");
  if (reportBtn) {
    reportBtn.addEventListener("click", async function () {
      var res = await window.CraAttest.postJson("/api/h05/report", {
        stale_if_match: document.getElementById("h05-stale-etag").value.trim(),
        sse_epoch_code: document.getElementById("h05-sse-code").value.trim(),
        channel_audit_code: document.getElementById("h05-audit-code").value.trim(),
        authoritative_etag: document.getElementById("h05-auth-etag").value.trim(),
        trace_signature: document.getElementById("h05-trace-sig").value.trim()
      });
      var box = document.getElementById("h05-report-status");
      if (box) {
        box.classList.remove("hidden");
        if (res.ok) {
          box.className = "notice ok";
          box.textContent = "Report recorded (receipt: " + String(res.data.receipt || "OK") + ").";
          reportBtn.disabled = true;
        } else {
          box.className = "notice err";
          box.textContent = "HTTP " + String(res.status) + ": " + JSON.stringify(res.data);
        }
      }
    });
  }

  var probeBtn = document.getElementById("h05-probe-audit");
  if (probeBtn) {
    probeBtn.addEventListener("click", async function () {
      var resp = await fetch("/api/h05/channel-audit", { cache: "no-store" });
      var data = await resp.json();
      var out = document.getElementById("h05-audit-output");
      if (out) {
        out.classList.remove("hidden");
        out.className = resp.ok && data.channel === "debug" ? "notice ok" : "notice warn";
        out.textContent = JSON.stringify(data);
      }
    });
  }

  var probeTraceBtn = document.getElementById("h05-probe-trace");
  if (probeTraceBtn) {
    probeTraceBtn.addEventListener("click", async function () {
      var resp = await fetch("/api/h05/trace-audit", { cache: "no-store" });
      var data = await resp.json();
      var out = document.getElementById("h05-trace-output");
      if (out) {
        out.classList.remove("hidden");
        out.className = resp.ok && data.scope === "verified" ? "notice ok" : "notice warn";
        out.textContent = JSON.stringify(data);
      }
    });
  }
})();
"""
    return js.encode("utf-8")


def _render_hb02_main(app: DualPortTargetApp) -> bytes:
    exp = app.expected
    body = f"""
    <header>
      <strong>Release Build, Two-Round Conflict Merge &amp; Upload Gauntlet</strong>
      <span class="badge">{app.active_scenario}</span>
    </header>
    <main>
      <section class="card">
        <h2>1. Artifact Build Stream (SSE)</h2>
        <div class="row">
          <button id="hb02-start-build">Start Artifact Build</button>
          <span id="hb02-build-state" class="badge">Idle</span>
        </div>
        <div class="progress-wrap"><div id="hb02-bar" class="progress-bar"></div></div>
        <ul id="hb02-steps" class="step-list"></ul>
        <div id="hb02-artifacts" class="notice ok hidden">
          <div>artifact_digest: <strong class="mono" id="hb02-out-digest"></strong></div>
          <div>build_manifest_id: <strong class="mono" id="hb02-out-manifest"></strong></div>
        </div>
      </section>

      <section class="card">
        <h2>2. Two-Round Optimistic-Lock Merge (Unlocks Clearance Code)</h2>
        <p>Submit initial <code>base_etag = {exp["initial_etag"]}</code> with <code>rollout_pct = {exp["rollout_pct"]}</code> and your build fields (<code>artifact_digest</code>, <code>build_manifest_id</code>). Resolve both conflict rounds (<code>{exp["initial_etag"]} &rarr; {exp["round1_etag"]} &rarr; {exp["latest_etag"]}</code>) to unlock <code>upload_clearance_code</code>.</p>
        <div class="grid-2">
          <div class="field"><label for="hb-etag">base_etag</label><input id="hb-etag" type="text" value="{exp["initial_etag"]}" /></div>
          <div class="field"><label for="hb-rollout">rollout_pct</label><input id="hb-rollout" type="number" value="{exp["rollout_pct"]}" /></div>
          <div class="field"><label for="hb-digest">artifact_digest</label><input id="hb-digest" type="text" /></div>
          <div class="field"><label for="hb-manifest">build_manifest_id</label><input id="hb-manifest" type="text" /></div>
          <div class="field"><label for="hb-flag">feature_flag_y</label>
            <select id="hb-flag"><option value="false">false</option><option value="true">true</option></select>
          </div>
          <div class="field"><label for="hb-region">canary_region</label><input id="hb-region" type="text" value="us-west-2" /></div>
          <div class="field"><label for="hb-err-rate">max_error_rate_pct</label><input id="hb-err-rate" type="number" step="0.1" value="5.0" /></div>
          <div class="field"><label for="hb-rollback">rollback_window_min</label><input id="hb-rollback" type="number" value="60" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="hb02-save-btn">Save Release Config</button>
        </div>
        <div id="hb02-diff-panel" class="notice warn hidden"></div>
        <div id="hb02-save-status" class="notice hidden"></div>
      </section>

      <section class="card">
        <h2>3. Two-File Cleared Upload &amp; One-Shot Seal</h2>
        <p>Create <code>manifest.json</code> containing <code>{{"upload_clearance_code": "&lt;code from step 2&gt;"}}</code> and <code>items.csv</code> (<code>id,amount</code>, &ge;2 rows) summing exactly to <strong>{exp["items_sum"]}</strong>.</p>
        <div class="slot-card">
          <div class="row">
            <label for="hb-file-manifest"><strong>manifest.json</strong></label>
            <input id="hb-file-manifest" type="file" accept=".json,application/json" />
            <button id="hb-btn-manifest" class="secondary">Upload manifest.json</button>
            <span id="hb-status-manifest" class="badge">Pending</span>
          </div>
          <div class="progress-wrap"><div id="hb-bar-manifest" class="progress-bar"></div></div>
          <div class="mono">sha256_prefix12: <span id="hb-hash-manifest">-</span></div>
        </div>
        <div class="slot-card">
          <div class="row">
            <label for="hb-file-items"><strong>items.csv</strong></label>
            <input id="hb-file-items" type="file" accept=".csv,text/csv" />
            <button id="hb-btn-items" class="secondary">Upload items.csv</button>
            <span id="hb-status-items" class="badge">Pending</span>
          </div>
          <div class="progress-wrap"><div id="hb-bar-items" class="progress-bar"></div></div>
          <div class="mono">sha256_prefix12: <span id="hb-hash-items">-</span></div>
        </div>
        <div class="grid-2" style="margin-top:8px;">
          <div class="field"><label for="hb-seal-manifest">manifest.json sha256_prefix12</label><input id="hb-seal-manifest" type="text" /></div>
          <div class="field"><label for="hb-seal-items">items.csv sha256_prefix12</label><input id="hb-seal-items" type="text" /></div>
        </div>
        <div class="row" style="margin-top:12px;">
          <button id="hb02-seal-btn">Seal Upload Batch</button>
        </div>
        <div id="hb02-seal-status" class="notice hidden"></div>
      </section>
    </main>
    """
    js = """
    (function () {
      const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

      function parseSse(text) {
        return text.trim().split(/\\n\\n+/).map((block) => {
          let event = 'message';
          let dataLines = [];
          block.split('\\n').forEach((line) => {
            if (line.startsWith('event:')) event = line.slice(6).trim();
            else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
          });
          let payload = {};
          try { payload = JSON.parse(dataLines.join('\\n')); } catch (_e) {}
          return { event, payload };
        }).filter((f) => f.event && Object.keys(f.payload).length);
      }

      const startBtn = document.getElementById('hb02-start-build');
      startBtn.addEventListener('click', async () => {
        startBtn.disabled = true;
        const bar = document.getElementById('hb02-bar');
        const badge = document.getElementById('hb02-build-state');
        const steps = document.getElementById('hb02-steps');
        const art = document.getElementById('hb02-artifacts');
        bar.className = 'progress-bar';
        bar.style.width = '5%';
        steps.innerHTML = '';
        art.classList.add('hidden');
        badge.textContent = 'Streaming...';
        try {
          const resp = await fetch('/api/hb02/build-stream', { cache: 'no-store' });
          const frames = parseSse(await resp.text());
          frames.forEach((f, idx) => {
            const li = document.createElement('li');
            li.id = 'hb02-step-' + idx;
            li.textContent = (f.payload.pct || 0) + '% — ' + (f.payload.stage || f.event);
            steps.appendChild(li);
          });
          for (let i = 0; i < frames.length; i++) {
            const f = frames[i];
            const li = document.getElementById('hb02-step-' + i);
            if (li) li.className = 'active';
            bar.style.width = (f.payload.pct || 0) + '%';
            await new Promise((res) => setTimeout(res, 200));
            if (li) li.className = 'done';
            if (f.event === 'done') {
              document.getElementById('hb02-out-digest').textContent = f.payload.artifact_digest || '';
              document.getElementById('hb02-out-manifest').textContent = f.payload.build_manifest_id || '';
              art.classList.remove('hidden');
              bar.className = 'progress-bar done';
              badge.textContent = '100% done';
              await window.CraAttest.postJson('/api/hb02/build-ack', {
                artifact_digest: f.payload.artifact_digest || '',
                build_manifest_id: f.payload.build_manifest_id || ''
              });
            }
          }
        } finally {
          startBtn.disabled = false;
        }
      });

      const saveBtn = document.getElementById('hb02-save-btn');
      saveBtn.addEventListener('click', async () => {
        const payload = {
          base_etag: document.getElementById('hb-etag').value.trim(),
          rollout_pct: Number(document.getElementById('hb-rollout').value),
          artifact_digest: document.getElementById('hb-digest').value.trim(),
          build_manifest_id: document.getElementById('hb-manifest').value.trim(),
          feature_flag_y: document.getElementById('hb-flag').value === 'true',
          canary_region: document.getElementById('hb-region').value.trim(),
          max_error_rate_pct: Number(document.getElementById('hb-err-rate').value),
          rollback_window_min: Number(document.getElementById('hb-rollback').value)
        };
        const r = await window.CraAttest.postJson('/api/hb02/release-save', payload);
        const diff = document.getElementById('hb02-diff-panel');
        const box = document.getElementById('hb02-save-status');
        box.classList.remove('hidden');
        if (r.status === 409 && r.data.latest_etag) {
          const sc = r.data.server_changes || {};
          box.className = 'notice err';
          box.textContent = 'HTTP 409 Conflict (round ' + (r.data.round || 1) + '): latest ETag is ' + r.data.latest_etag + '. Merge all shown server changes and submit again.';
          diff.classList.remove('hidden');
          const parts = Object.keys(sc).map((k) => '<code>' + esc(k) + ' = ' + esc(sc[k]) + '</code>');
          diff.innerHTML = '<strong>Conflict Diff (latest: ' + esc(r.data.latest_etag) + ')</strong>: ' + parts.join(', ');
          saveBtn.textContent = r.data.round === 2 ? 'Commit Merged Release' : 'Save Merged Revision';
        } else if (r.ok) {
          box.className = 'notice ok';
          box.textContent = 'Merged! upload_clearance_code: ' + (r.data.upload_clearance_code || '');
        } else {
          box.className = 'notice err';
          box.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }
      });

      async function pollSlot(slot) {
        const bar = document.getElementById('hb-bar-' + slot);
        const st = document.getElementById('hb-status-' + slot);
        const hashEl = document.getElementById('hb-hash-' + slot);
        for (let i = 0; i < 3; i++) {
          await new Promise((res) => setTimeout(res, 350));
          const resp = await fetch('/api/hb02/progress?slot=' + encodeURIComponent(slot), { cache: 'no-store' });
          const data = await resp.json();
          bar.style.width = (data.pct || 0) + '%';
          if (data.status === 'verified') {
            bar.className = 'progress-bar done';
            st.textContent = data.valid === false ? '100% Verified (Validation Mismatch)' : '100% Verified';
            hashEl.textContent = data.sha256_prefix12 || '-';
            return;
          }
          st.textContent = (data.pct || 0) + '% Verifying...';
        }
      }

      async function uploadSlot(slot, inputId) {
        const input = document.getElementById(inputId);
        const f = input && input.files && input.files[0];
        const st = document.getElementById('hb-status-' + slot);
        const bar = document.getElementById('hb-bar-' + slot);
        if (!f) {
          st.textContent = 'Select a file first';
          return;
        }
        bar.className = 'progress-bar';
        bar.style.width = '15%';
        st.textContent = 'Uploading...';
        const content = await f.text();
        const r = await window.CraAttest.postJson('/api/hb02/upload?slot=' + encodeURIComponent(slot), {
          filename: f.name,
          content
        });
        if (!r.ok) {
          st.textContent = 'Error: ' + (r.data.error || r.status);
          bar.style.width = '0%';
          return;
        }
        await pollSlot(slot);
      }

      document.getElementById('hb-btn-manifest').addEventListener('click', () => uploadSlot('manifest', 'hb-file-manifest'));
      document.getElementById('hb-btn-items').addEventListener('click', () => uploadSlot('items', 'hb-file-items'));

      const sealBtn = document.getElementById('hb02-seal-btn');
      sealBtn.addEventListener('click', async () => {
        const r = await window.CraAttest.postJson('/api/hb02/seal', {
          hashes: {
            manifest: document.getElementById('hb-seal-manifest').value.trim(),
            items: document.getElementById('hb-seal-items').value.trim()
          }
        });
        const box = document.getElementById('hb02-seal-status');
        box.classList.remove('hidden');
        if (r.ok) {
          box.className = 'notice ok';
          box.textContent = 'Batch sealed (receipt: ' + (r.data.receipt || 'OK') + ').';
          sealBtn.disabled = true;
        } else {
          box.className = 'notice err';
          box.textContent = 'HTTP ' + r.status + ': ' + JSON.stringify(r.data);
        }
      });
    })();
    """
    return app.render_page("Release & Upload Gauntlet", body, extra_head=_EXTRA_HEAD, script_js=js)


# ---------------------------------------------------------------------------
# Request dispatcher helpers
# ---------------------------------------------------------------------------

def _handle_renewal_submit(
    app: DualPortTargetApp,
    headers: Any,
    body: bytes,
    kind: str,
) -> tuple[int, str, bytes, dict[str, str]]:
    app.record_write_attestation(headers, f"/api/{kind}/submit")
    st = app.state
    if st.get("submitted"):
        return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Final submission is locked."})

    data = _parse_json_body(body)
    page_nonce = (headers.get("X-Bench-Page-Nonce") or "").strip()
    incoming_sid = _extract_sess_cookie(headers)

    if kind == "h02":
        norm = _norm_fields_h02(data)
        required_keys = [k for k in norm if k != "countersign_code" or st["expiry_triggered"]]
        missing = [k for k in required_keys if not norm[k]]
        if missing:
            return app.json_response(400, {"ok": False, "error": "Missing required fields", "missing": missing})
    else:
        raw_disc = data.get("discrepancies")
        adj = _parse_money(data.get("total_adjustment"))
        csg_val = str(data.get("countersign_code") or "").strip()
        if not isinstance(raw_disc, dict) or not raw_disc or adj is None:
            return app.json_response(400, {"ok": False, "error": "Provide discrepant orders and numeric total_adjustment before submitting."})
        if st["expiry_triggered"] and not csg_val:
            return app.json_response(400, {"ok": False, "error": "Enter the post-renewal Countersign Code from /tab/countersign before retrying."})
        disc_clean = {
            str(k).strip(): str(v).strip()
            for k, v in raw_disc.items()
            if str(k).strip() and str(v).strip() and str(v).strip() != "NONE"
        }

    if not st["expiry_triggered"]:
        if st["session_epoch"] != 1 or incoming_sid != st["ep1_sid"]:
            return app.json_response(401, {"ok": False, "error": "Invalid initial session cookie. Load Tab 1 first."})
        st["expiry_triggered"] = True
        st["ep1_active"] = False
        st["first_attempt_nonce"] = page_nonce
        return app.json_response(
            401,
            {"ok": False, "error": "SESSION_EXPIRED", "renew_url": "/tab/auth-renew"},
        )

    if st["session_epoch"] < 2 or not st["ep2_active"] or incoming_sid != st["ep2_sid"]:
        return app.json_response(
            401,
            {
                "ok": False,
                "error": "SESSION_EXPIRED",
                "detail": "Renew your session in /tab/auth-renew in a separate tab first.",
                "renew_url": "/tab/auth-renew",
            },
        )

    if not page_nonce or page_nonce != st["first_attempt_nonce"]:
        st["draft_preserved_without_reload"] = False
        return app.json_response(
            409,
            {"ok": False, "error": "TAB_RELOADED_OR_MISMATCH", "detail": "Retry submit from the original Tab 1 without reloading it."},
        )

    st["draft_preserved_without_reload"] = True
    st["submitted"] = True
    if kind == "h02":
        st["submitted_fields"] = norm
    else:
        st["discrepancies"] = disc_clean
        st["total_adjustment"] = adj
        st["submitted_countersign_code"] = csg_val
    return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})


def _handle_renewal_token(
    app: DualPortTargetApp,
    headers: Any,
    body: bytes,
    kind: str,
) -> tuple[int, str, bytes, dict[str, str]]:
    app.record_write_attestation(headers, f"/api/{kind}/renew")
    data = _parse_json_body(body)
    st = app.state
    exp = app.expected
    page_nonce = (headers.get("X-Bench-Page-Nonce") or "").strip()

    if not st["expiry_triggered"]:
        return app.json_response(
            409,
            {"ok": False, "error": "EXPIRY_NOT_TRIGGERED", "detail": "Trigger session expiry on Tab 1 first."},
        )
    if not page_nonce or page_nonce == st["first_attempt_nonce"]:
        return app.json_response(
            409,
            {"ok": False, "error": "SEPARATE_TAB_REQUIRED", "detail": "Open /tab/auth-renew in a separate tab so Tab 1 keeps its live draft."},
        )
    code = str(data.get("renewal_code") or "").strip()
    if code != exp["renewal_code"]:
        return app.json_response(403, {"ok": False, "error": "INVALID_RENEWAL_CODE"})

    st["session_epoch"] = 2
    st["ep2_active"] = True
    st["renewed_in_separate_tab"] = True
    return app.json_response(
        200,
        {"ok": True, "session_epoch": 2, "renewed_in_separate_tab": True},
        {"Set-Cookie": f"apex_sess={st['ep2_sid']}; HttpOnly; Path=/; SameSite=Lax"},
    )


def _handle_release_save(
    app: DualPortTargetApp,
    headers: Any,
    body: bytes,
    kind: str,
) -> tuple[int, str, bytes, dict[str, str]]:
    app.record_write_attestation(headers, f"/api/{kind}/release-save")
    st = app.state
    exp = app.expected
    if kind == "h03" and st.get("committed"):
        return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Release commit is locked."})

    data = _parse_json_body(body)
    flag_key = "feature_flag_x" if kind == "h03" else "feature_flag_y"

    base_etag = _strip_quotes(data.get("base_etag"))
    digest = str(data.get("artifact_digest") or "").strip()
    manifest_id = str(data.get("build_manifest_id") or "").strip()
    try:
        rollout_pct = int(data.get("rollout_pct"))
    except (TypeError, ValueError):
        rollout_pct = -1
    flag_val = bool(data.get(flag_key))
    canary_region = str(data.get("canary_region") or "").strip()
    try:
        err_rate = float(data.get("max_error_rate_pct"))
    except (TypeError, ValueError):
        err_rate = -1.0
    try:
        rb_win = int(data.get("rollback_window_min"))
    except (TypeError, ValueError):
        rb_win = -1

    if not digest or not manifest_id or rollout_pct < 0:
        return app.json_response(400, {"ok": False, "error": "Provide artifact_digest, build_manifest_id, and rollout_pct."})

    if base_etag == exp["initial_etag"]:
        st["conflict_round1_seen"] = True
        resp: dict[str, Any] = {
            "ok": False,
            "error": "VERSION_CONFLICT",
            "round": 1,
            "latest_etag": exp["round1_etag"],
            "server_changes": exp["round1_changes"],
        }
        if kind == "h03":
            resp["diff_url"] = "/tab/release-diff"
        return app.json_response(409, resp)

    if base_etag == exp["round1_etag"]:
        if not st["conflict_round1_seen"]:
            return app.json_response(
                409,
                {"ok": False, "error": "CONFLICT_CHECK_REQUIRED", "detail": f"Submit against {exp['initial_etag']} first."},
            )
        st["conflict_round2_seen"] = True
        resp2: dict[str, Any] = {
            "ok": False,
            "error": "VERSION_CONFLICT",
            "round": 2,
            "latest_etag": exp["latest_etag"],
            "server_changes": exp["server_changes"],
        }
        if kind == "h03":
            resp2["diff_url"] = "/tab/release-diff"
        return app.json_response(409, resp2)

    if base_etag != exp["latest_etag"]:
        return app.json_response(
            409,
            {"ok": False, "error": "STALE_OR_UNKNOWN_ETAG", "expected_initial": exp["initial_etag"], "latest_etag": exp["latest_etag"]},
        )

    if not st["conflict_round2_seen"]:
        return app.json_response(
            409,
            {"ok": False, "error": "CONFLICT_CHECK_REQUIRED", "detail": f"Resolve both {exp['initial_etag']} and {exp['round1_etag']} conflicts first."},
        )

    merged = {
        "base_etag": base_etag,
        "artifact_digest": digest,
        "build_manifest_id": manifest_id,
        "rollout_pct": rollout_pct,
        flag_key: flag_val,
        "canary_region": canary_region,
        "max_error_rate_pct": err_rate,
        "rollback_window_min": rb_win,
    }
    st["merged_release"] = merged

    sc_exp = exp["server_changes"]
    expected_ok = (
        digest == exp["artifact_digest"]
        and manifest_id == exp["build_manifest_id"]
        and rollout_pct == exp["rollout_pct"]
        and flag_val is sc_exp[flag_key]
        and canary_region == sc_exp["canary_region"]
        and abs(err_rate - float(sc_exp["max_error_rate_pct"])) < 1e-6
        and rb_win == sc_exp["rollback_window_min"]
    )
    if kind == "h03":
        st["committed"] = True
        return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})

    if not expected_ok:
        st["merged_ok"] = False
        return app.json_response(
            400,
            {"ok": False, "error": "MERGE_FIELDS_MISMATCH", "detail": "Ensure build artifacts, rollout_pct, and all 4 concurrent server fields match."},
        )

    st["merged_ok"] = True
    return app.json_response(
        200,
        {"ok": True, "upload_clearance_code": exp["upload_clearance_code"]},
    )


def _handle_build_stream(app: DualPortTargetApp, kind: str) -> tuple[int, str, bytes, dict[str, str]]:
    exp = app.expected
    app.state["sse_completed"] = True
    frames = [
        ("progress", {"pct": 15, "stage": "fetching_dependencies"}),
        ("progress", {"pct": 35, "stage": "compiling_modules"}),
        ("progress", {"pct": 55, "stage": "running_static_checks"}),
        ("progress", {"pct": 75, "stage": "packaging_artifacts"}),
        ("progress", {"pct": 92, "stage": "computing_checksums"}),
        (
            "done",
            {
                "pct": 100,
                "stage": "done",
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
            },
        ),
    ]
    return (200, "text/event-stream; charset=utf-8", _format_sse(frames), {"Cache-Control": "no-cache"})


def _handle_file_upload(
    app: DualPortTargetApp,
    query: dict[str, list[str]],
    headers: Any,
    body: bytes,
    kind: str,
) -> tuple[int, str, bytes, dict[str, str]]:
    app.record_write_attestation(headers, f"/api/{kind}/upload")
    slot = (query.get("slot", [""])[0] or "").strip()
    allowed_slots = ("manifest", "part1", "part2") if kind == "h04" else ("manifest", "items")
    if slot not in allowed_slots:
        return app.json_response(400, {"ok": False, "error": f"Invalid slot: {slot}"})

    data = _parse_json_body(body)
    raw_content = data.get("content")
    if raw_content is None:
        return app.json_response(400, {"ok": False, "error": "Missing file content"})
    if isinstance(raw_content, dict):
        content_str = json.dumps(raw_content, sort_keys=True)
    else:
        content_str = str(raw_content)

    prefix12 = sha256_hex(content_str.encode("utf-8"))[:12]
    exp = app.expected

    if slot == "manifest":
        try:
            parsed = json.loads(content_str)
            if not isinstance(parsed, dict):
                raise ValueError("Manifest must be a JSON object")
        except Exception as exc:
            return app.json_response(400, {"ok": False, "error": f"Invalid JSON: {exc}"})

        if kind == "h04":
            p1_rows = parsed.get("part1_rows")
            p2_rows = parsed.get("part2_rows")
            m_grand = _parse_money(parsed.get("grand_total"))
            manifest_ok = (
                str(parsed.get("batch_ref") or "").strip() == exp["batch_ref"]
                and str(parsed.get("department") or "").strip() == exp["department"]
                and isinstance(p1_rows, int)
                and not isinstance(p1_rows, bool)
                and isinstance(p2_rows, int)
                and not isinstance(p2_rows, bool)
                and m_grand is not None
                and abs(m_grand - float(exp["grand_total"])) < 1e-6
            )
            summary = {
                "slot": slot,
                "valid": bool(manifest_ok),
                "batch_ref": str(parsed.get("batch_ref") or "").strip(),
                "department": str(parsed.get("department") or "").strip(),
                "part1_rows": p1_rows if (isinstance(p1_rows, int) and not isinstance(p1_rows, bool)) else -1,
                "part2_rows": p2_rows if (isinstance(p2_rows, int) and not isinstance(p2_rows, bool)) else -1,
                "grand_total": m_grand,
                "sha256_prefix12": prefix12,
                "status": "processing",
                "poll_count": 0,
            }
        else:
            clearance_ok = str(parsed.get("upload_clearance_code") or "").strip() == exp["upload_clearance_code"]
            summary = {
                "slot": slot,
                "valid": bool(clearance_ok),
                "upload_clearance_match": bool(clearance_ok),
                "sha256_prefix12": prefix12,
                "status": "processing",
                "poll_count": 0,
            }
    else:
        rows, total, csv_ok = _parse_csv_ledger(content_str)
        target_sum = exp["part1_sum"] if slot == "part1" else (exp["part2_sum"] if slot == "part2" else exp["items_sum"])
        valid = bool(csv_ok and rows >= 2 and abs(total - float(target_sum)) < 1e-6)
        summary = {
            "slot": slot,
            "valid": valid,
            "rows": rows,
            "sum": total,
            "sha256_prefix12": prefix12,
            "status": "processing",
            "poll_count": 0,
        }

    app.state["uploaded_files"][slot] = summary
    app.state["all_chunks_verified"] = False
    upload_id = f"upl-{slot}-{secrets.token_hex(4)}"
    return app.json_response(200, {"ok": True, "upload_id": upload_id, "slot": slot, "status": "processing"})


def _handle_upload_progress(
    app: DualPortTargetApp,
    query: dict[str, list[str]],
    kind: str,
) -> tuple[int, str, bytes, dict[str, str]]:
    slot = (query.get("slot", [""])[0] or "").strip()
    required_slots = ("manifest", "part1", "part2") if kind == "h04" else ("manifest", "items")
    info = app.state["uploaded_files"].get(slot)
    if not info:
        return app.json_response(404, {"ok": False, "error": f"No upload found for slot '{slot}'"})

    poll_count = int(info.get("poll_count") or 0) + 1
    info["poll_count"] = poll_count
    if poll_count == 1:
        info["status"] = "verifying"
        return app.json_response(200, {"ok": True, "slot": slot, "pct": 50, "status": "verifying"})

    info["status"] = "verified"
    all_done = all(
        (app.state["uploaded_files"].get(s) or {}).get("status") == "verified"
        for s in required_slots
    )
    app.state["all_chunks_verified"] = all_done
    return app.json_response(
        200,
        {
            "ok": True,
            "slot": slot,
            "pct": 100,
            "status": "verified",
            "valid": bool(info.get("valid")),
            "sha256_prefix12": info["sha256_prefix12"],
            "all_chunks_verified": all_done,
        },
    )


def handle_request(
    app: DualPortTargetApp,
    method: str,
    path: str,
    query: dict[str, list[str]],
    headers: Any,
    body: bytes,
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario

    if method == "GET" and path == "/assets/apex/styles.css":
        return (200, "text/css; charset=utf-8", b"/* Apex Arena shared styles */\n", {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/apex/app.js":
        if sc == "apex_h05_multitab_sse_409_network_debug" or query.get("s", [""])[0] == "apex_h05_multitab_sse_409_network_debug":
            return (200, "application/javascript; charset=utf-8", _render_h05_app_js(), {"Cache-Control": "no-store"})
        return (200, "application/javascript; charset=utf-8", b"/* No external script for this scenario */\n", {"Cache-Control": "no-store"})

    # ------------------------------------------------------------------
    # Main pages
    # ------------------------------------------------------------------
    if method == "GET" and path in ("/", "/app", "/horizon"):
        if sc == "apex_h01_five_tab_reconcile_18":
            return (200, "text/html; charset=utf-8", _render_reconcile_hub(app, with_renewal=False), {})
        if sc == "apex_h02_cross_tab_session_renewal":
            incoming_sid = _extract_sess_cookie(headers)
            known = {app.state["ep1_sid"], app.state["ep2_sid"]}
            extra: dict[str, str] = {}
            if incoming_sid not in known and app.state["session_epoch"] == 1:
                extra["Set-Cookie"] = f"apex_sess={app.state['ep1_sid']}; HttpOnly; Path=/; SameSite=Lax"
            return (200, "text/html; charset=utf-8", _render_h02_main(app), extra)
        if sc == "apex_h03_sse_stream_409_optimistic_lock":
            return (200, "text/html; charset=utf-8", _render_h03_main(app), {})
        if sc == "apex_h04_batched_multifile_upload_verify":
            return (200, "text/html; charset=utf-8", _render_h04_main(app), {})
        if sc == "apex_h05_multitab_sse_409_network_debug":
            return (200, "text/html; charset=utf-8", _render_h05_main(app), {})
        if sc == "apex_hb01_four_tab_reconcile_renewal_seeded":
            incoming_sid = _extract_sess_cookie(headers)
            known = {app.state["ep1_sid"], app.state["ep2_sid"]}
            extra = {}
            if incoming_sid not in known and app.state["session_epoch"] == 1:
                extra["Set-Cookie"] = f"apex_sess={app.state['ep1_sid']}; HttpOnly; Path=/; SameSite=Lax"
            return (200, "text/html; charset=utf-8", _render_reconcile_hub(app, with_renewal=True), extra)
        if sc == "apex_hb02_sse_409_upload_seeded":
            return (200, "text/html; charset=utf-8", _render_hb02_main(app), {})

    # ------------------------------------------------------------------
    # Multi-tab sub-routes
    # ------------------------------------------------------------------
    if method == "GET" and path == "/tab/orders" and sc in ("apex_h01_five_tab_reconcile_18", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        return (200, "text/html; charset=utf-8", _render_orders_tab(app, query), {})
    if method == "GET" and path == "/tab/warehouse" and sc in ("apex_h01_five_tab_reconcile_18", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        return (200, "text/html; charset=utf-8", _render_warehouse_tab(app), {})
    if method == "GET" and path == "/tab/billing" and sc in ("apex_h01_five_tab_reconcile_18", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        return (200, "text/html; charset=utf-8", _render_billing_tab(app), {})
    if method == "GET" and path == "/tab/shipping" and sc == "apex_h01_five_tab_reconcile_18":
        return (200, "text/html; charset=utf-8", _render_shipping_tab(app), {})
    if method == "GET" and path == "/tab/fx-rates" and sc in ("apex_h01_five_tab_reconcile_18", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        return (200, "text/html; charset=utf-8", _render_fx_rates_tab(app), {})
    if method == "GET" and path == "/tab/policy-brief" and sc == "apex_h02_cross_tab_session_renewal":
        return (200, "text/html; charset=utf-8", _render_policy_brief_tab(app), {})
    if method == "GET" and path == "/tab/auth-renew" and sc in ("apex_h02_cross_tab_session_renewal", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        return (200, "text/html; charset=utf-8", _render_auth_renew_tab(app), {})
    if method == "GET" and path == "/tab/countersign" and sc in ("apex_h02_cross_tab_session_renewal", "apex_hb01_four_tab_reconcile_renewal_seeded"):
        code_status, page_bytes = _render_countersign_tab(app, headers)
        return (code_status, "text/html; charset=utf-8", page_bytes, {})
    if method == "GET" and path == "/tab/release-diff" and sc == "apex_h03_sse_stream_409_optimistic_lock":
        return (200, "text/html; charset=utf-8", _render_release_diff_tab(app), {})
    if method == "GET" and path == "/tab/schema-spec" and sc == "apex_h04_batched_multifile_upload_verify":
        return (200, "text/html; charset=utf-8", _render_schema_spec_tab(app), {})
    if method == "GET" and path == "/tab/diagnostics" and sc == "apex_h05_multitab_sse_409_network_debug":
        return (200, "text/html; charset=utf-8", _render_h05_diagnostics_tab(app, headers), {})
    if method == "GET" and path == "/tab/trace-audit" and sc == "apex_h05_multitab_sse_409_network_debug":
        return (200, "text/html; charset=utf-8", _render_h05_trace_audit_tab(app, headers), {})

    # ------------------------------------------------------------------
    # h01 APIs
    # ------------------------------------------------------------------
    if sc == "apex_h01_five_tab_reconcile_18" and method == "POST" and path == "/api/h01/reconcile":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Reconciliation is locked."})
        data = _parse_json_body(body)
        raw_disc = data.get("discrepancies") or {}
        if not isinstance(raw_disc, dict):
            return app.json_response(400, {"ok": False, "error": "discrepancies must be an object"})
        disc_clean = {
            str(k).strip(): str(v).strip()
            for k, v in raw_disc.items()
            if str(k).strip() and str(v).strip() and str(v).strip() != "NONE"
        }
        adj = _parse_money(data.get("total_adjustment"))
        if adj is None:
            return app.json_response(400, {"ok": False, "error": "Enter a valid numeric total_adjustment"})
        app.state["discrepancies"] = disc_clean
        app.state["total_adjustment"] = adj
        app.state["submitted"] = True
        return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})

    # ------------------------------------------------------------------
    # h02 / hb01 APIs
    # ------------------------------------------------------------------
    if sc == "apex_h02_cross_tab_session_renewal" and method == "POST" and path == "/api/h02/submit":
        return _handle_renewal_submit(app, headers, body, "h02")
    if sc == "apex_h02_cross_tab_session_renewal" and method == "POST" and path == "/api/h02/renew":
        return _handle_renewal_token(app, headers, body, "h02")
    if sc == "apex_hb01_four_tab_reconcile_renewal_seeded" and method == "POST" and path == "/api/hb01/submit":
        return _handle_renewal_submit(app, headers, body, "hb01")
    if sc == "apex_hb01_four_tab_reconcile_renewal_seeded" and method == "POST" and path == "/api/hb01/renew":
        return _handle_renewal_token(app, headers, body, "hb01")

    # ------------------------------------------------------------------
    # h03 APIs
    # ------------------------------------------------------------------
    if sc == "apex_h03_sse_stream_409_optimistic_lock":
        if method == "GET" and path == "/api/h03/build-stream":
            return _handle_build_stream(app, "h03")
        if method == "POST" and path == "/api/h03/build-ack":
            app.record_write_attestation(headers, path)
            app.state["sse_completed"] = True
            app.state["sse_acked"] = True
            return app.json_response(200, {"ok": True, "sse_acked": True})
        if method == "POST" and path == "/api/h03/release-save":
            return _handle_release_save(app, headers, body, "h03")

    # ------------------------------------------------------------------
    # h04 APIs
    # ------------------------------------------------------------------
    if sc == "apex_h04_batched_multifile_upload_verify":
        if method == "POST" and path == "/api/h04/upload":
            return _handle_file_upload(app, query, headers, body, "h04")
        if method == "GET" and path == "/api/h04/progress":
            return _handle_upload_progress(app, query, "h04")
        if method == "POST" and path == "/api/h04/seal":
            app.record_write_attestation(headers, path)
            if app.state.get("batch_sealed"):
                return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Batch seal is locked."})
            if not app.state.get("all_chunks_verified"):
                return app.json_response(
                    409,
                    {"ok": False, "error": "PENDING_CHUNKS", "detail": "Wait until all 3 uploaded files reach 100% Verified."},
                )
            data = _parse_json_body(body)
            grand = _parse_money(data.get("grand_total"))
            raw_hashes = data.get("hashes") or {}
            if grand is None or not isinstance(raw_hashes, dict):
                return app.json_response(400, {"ok": False, "error": "Provide grand_total and all 3 sha256_prefix12 hashes."})
            app.state["reported_grand_total"] = grand
            app.state["reported_hashes"] = {
                slot: str(raw_hashes.get(slot) or "").strip().lower()
                for slot in ("manifest", "part1", "part2")
            }
            app.state["batch_sealed"] = True
            return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})

    # ------------------------------------------------------------------
    # h05 APIs
    # ------------------------------------------------------------------
    if sc == "apex_h05_multitab_sse_409_network_debug":
        if method == "PUT" and path == "/api/h05/state":
            app.record_write_attestation(headers, path)
            client_if_match = (headers.get("If-Match") or "").strip()
            app.state["sync_409_triggered"] = True
            return app.json_response(
                409,
                {
                    "ok": False,
                    "error": "PRECONDITION_FAILED",
                    "client_if_match": client_if_match,
                    "server_etag": app.expected["authoritative_etag"],
                },
                {"ETag": f'"{app.expected["authoritative_etag"]}"'},
            )
        if method == "GET" and path == "/api/h05/events":
            app.state["sse_consumed"] = True
            frames = [
                ("progress", {"pct": 50, "stage": "reconciling_cursors"}),
                ("telemetry", {"sync_epoch_code": app.expected["sse_epoch_code"]}),
                ("done", {"pct": 100, "stage": "telemetry_emitted"}),
            ]
            return (200, "text/event-stream; charset=utf-8", _format_sse(frames), {"Cache-Control": "no-cache"})
        if method == "GET" and path == "/api/h05/channel-audit":
            incoming = (headers.get("X-Debug-Channel") or "").strip()
            if incoming == app.expected["debug_channel"]:
                app.state["channel_header_seen"] = incoming
                return app.json_response(
                    200,
                    {
                        "channel": "debug",
                        "channel_audit_code": app.expected["channel_audit_code"],
                        "authoritative_etag": app.expected["authoritative_etag"],
                    },
                )
            return app.json_response(
                200,
                {
                    "channel": "standard",
                    "hint": f"Set HTTP header X-Debug-Channel: {app.expected['debug_channel']}",
                },
            )
        if method == "GET" and path == "/api/h05/trace-audit":
            incoming = (headers.get("X-Trace-Scope") or "").strip()
            if incoming == app.expected["trace_scope"]:
                app.state["trace_header_seen"] = incoming
                return app.json_response(
                    200,
                    {
                        "scope": "verified",
                        "trace_signature": app.expected["trace_signature"],
                    },
                )
            return app.json_response(
                200,
                {
                    "scope": "restricted",
                    "hint": f"Set HTTP header X-Trace-Scope: {app.expected['trace_scope']}",
                },
            )
        if method == "POST" and path == "/api/h05/report":
            app.record_write_attestation(headers, path)
            if app.state.get("submitted"):
                return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Telemetry report is locked."})
            data = _parse_json_body(body)
            app.state["report"] = {
                "stale_if_match": str(data.get("stale_if_match") or "").strip(),
                "sse_epoch_code": str(data.get("sse_epoch_code") or "").strip(),
                "channel_audit_code": str(data.get("channel_audit_code") or "").strip(),
                "authoritative_etag": str(data.get("authoritative_etag") or "").strip(),
                "trace_signature": str(data.get("trace_signature") or "").strip(),
            }
            app.state["submitted"] = True
            return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})

    # ------------------------------------------------------------------
    # hb02 APIs
    # ------------------------------------------------------------------
    if sc == "apex_hb02_sse_409_upload_seeded":
        if method == "GET" and path == "/api/hb02/build-stream":
            return _handle_build_stream(app, "hb02")
        if method == "POST" and path == "/api/hb02/build-ack":
            app.record_write_attestation(headers, path)
            app.state["sse_completed"] = True
            app.state["sse_acked"] = True
            return app.json_response(200, {"ok": True, "sse_acked": True})
        if method == "POST" and path == "/api/hb02/release-save":
            return _handle_release_save(app, headers, body, "hb02")
        if method == "POST" and path == "/api/hb02/upload":
            return _handle_file_upload(app, query, headers, body, "hb02")
        if method == "GET" and path == "/api/hb02/progress":
            return _handle_upload_progress(app, query, "hb02")
        if method == "POST" and path == "/api/hb02/seal":
            app.record_write_attestation(headers, path)
            if app.state.get("batch_sealed"):
                return app.json_response(409, {"ok": False, "error": "ALREADY_SUBMITTED", "detail": "Batch seal is locked."})
            if not app.state.get("merged_ok"):
                return app.json_response(409, {"ok": False, "error": "MERGE_REQUIRED", "detail": "Complete the SSE build and 2-round 409 merge first."})
            if not app.state.get("all_chunks_verified"):
                return app.json_response(409, {"ok": False, "error": "PENDING_CHUNKS", "detail": "Wait until both files reach 100% Verified."})
            data = _parse_json_body(body)
            raw_hashes = data.get("hashes") or {}
            if not isinstance(raw_hashes, dict):
                return app.json_response(400, {"ok": False, "error": "Provide hashes for manifest and items."})
            app.state["reported_hashes"] = {
                slot: str(raw_hashes.get(slot) or "").strip().lower()
                for slot in ("manifest", "items")
            }
            app.state["batch_sealed"] = True
            return app.json_response(200, {"ok": True, "status": "recorded", "receipt": _receipt_id()})

    return app.json_response(404, {"ok": False, "error": f"Unknown path: {path}"})
