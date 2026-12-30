"""Deterministic shared seed & parameter derivation for all 20 L1-A Boss scenarios.

Because multi-app Boss tasks run 2-3 independent local target servers concurrently
without cross-process RPC, each server derives identical puzzle parameters purely
from `(scenario, seed)` via this module. Every value is 100% fictional and neutral.
"""

from __future__ import annotations

import csv
import hashlib
import io
import random
from typing import Any

from targets.common.base_server import build_minimal_pdf, sha256_hex

# Canonical 20 Boss Scenario IDs
BOSS_MULTI_APP_SCENARIOS: dict[str, list[str]] = {
    "boss_01_cross_app_reconcile": ["xinglan_workspace", "vault_flow", "cra_ui_hell"],
    "boss_02_quote_pdf_approval_chain": ["xinglan_workspace", "vault_flow", "cra_ui_hell"],
    "boss_03_conflict_409_version_sync": ["xinglan_workspace", "cra_ui_hell"],
    "boss_04_multi_role_upload_settlement": ["vault_flow", "xinglan_workspace", "cra_ui_hell"],
    "boss_b01_cross_app_reconcile_blind": ["xinglan_workspace", "vault_flow", "cra_ui_hell"],
    "boss_b02_conflict_upload_blind": ["vault_flow", "xinglan_workspace", "cra_ui_hell"],
}

BOSS_SINGLE_APP_SCENARIOS: dict[str, str] = {
    "boss_05_vgrid_multi_agg_popup": "cra_ui_hell",
    "boss_06_shadow3_xiframe_503_pay": "cra_ui_hell",
    "boss_07_kanban_dep_richtext_cmdk": "cra_ui_hell",
    "boss_08_multi_account_pdf_archive": "vault_flow",
    "boss_09_volatile_table_edit_undo": "xinglan_workspace",
    "boss_10_wizard_step4_backtrack": "xinglan_workspace",
    "boss_b03_vgrid_shadow_popup_blind": "cra_ui_hell",
    "boss_b04_wizard_role_archive_blind": "vault_flow",
    "boss_11_quad_fault_incident": "devlab_debug",
    "boss_12_race_viewport_css_cascade": "devlab_debug",
    "boss_13_canary_mock_empty_cascade": "devlab_debug",
    "boss_14_multifile_source_live_debug": "devlab_debug",
    "boss_b05_quad_fault_blind": "devlab_debug",
    "boss_b06_race_source_viewport_blind": "devlab_debug",
}


def scenarios_for_app(app_name: str) -> list[str]:
    """Return ordered Boss scenario IDs supported by a given target app."""
    out: list[str] = []
    for sc, apps in BOSS_MULTI_APP_SCENARIOS.items():
        if app_name in apps:
            out.append(sc)
    for sc, owner in BOSS_SINGLE_APP_SCENARIOS.items():
        if owner == app_name:
            out.append(sc)
    return out


def boss_rng(scenario: str, seed: str, salt: str = "boss-v1") -> random.Random:
    digest = hashlib.sha256(f"{salt}:{scenario}:{seed}".encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def derive_boss_params(scenario: str, seed: str) -> dict[str, Any]:
    """Derive deterministic, cross-app consistent parameters for any Boss scenario."""
    r = boss_rng(scenario, seed)

    # ------------------------------------------------------------------
    # boss_01 & boss_b01: 3-App Cross-Tab Financial Reconciliation Closure
    # ------------------------------------------------------------------
    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        is_blind = scenario == "boss_b01_cross_app_reconcile_blind"
        target_region = r.choice(["华东", "华南"]) if is_blind else "华东"
        target_risk = "高风险"
        target_status = "待复核"
        case_num = r.randint(4100, 8900)
        case_id = f"REC-{case_num}"
        decoy_case_id = f"REC-{case_num - 117}"
        sku_idx = r.randint(3200, 9400)
        target_sku = f"SKU-{sku_idx:05d}"
        xl_handoff = f"XLH-{r.randint(10000, 99999)}"
        mfa_initial = f"{r.randint(100000, 999999)}"
        mfa_refreshed = f"{r.randint(100000, 999999)}"
        if mfa_refreshed == mfa_initial:
            mfa_refreshed = str((int(mfa_initial) + 135791) % 900000 + 100000)
        vault_audit_token = f"VAU-{r.randint(10000, 99999)}"
        iframe_token = f"XFR-{r.randint(1000, 9999)}"
        payout_receipt = f"PAY-{r.randint(100000, 999999)}"

        # Build CSV rows for vault_flow reconciliation batch
        g1, d1 = r.randint(14000, 19000) + 0.50, r.randint(400, 900) + 0.25
        g2, d2 = r.randint(12000, 18000) + 0.75, r.randint(300, 800) + 0.50
        g3, d3 = r.randint(8000, 11000) + 0.00, r.randint(200, 500) + 0.00
        net_payable = round((g1 - d1) + (g2 - d2) + (g3 - d3), 2)

        csv_rows = [
            ("case_id", "line_ref", "gross_amount", "deduction", "audit_note"),
            (case_id, "LN-01", f"{g1:.2f}", f"{d1:.2f}", f"TOKEN:{vault_audit_token}"),
            (decoy_case_id, "LN-99", "9100.00", "100.00", "OTHER_CASE"),
            (case_id, "LN-02", f"{g2:.2f}", f"{d2:.2f}", "VERIFIED_INVOICE"),
            (case_id, "LN-03", f"{g3:.2f}", f"{d3:.2f}", "CLEARED_TAX"),
            ("REC-0001", "LN-88", "4500.00", "0.00", "ARCHIVE_ONLY"),
        ]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerows(csv_rows)
        csv_bytes = buf.getvalue().encode("utf-8")

        records = [
            {"case_id": case_id, "region": target_region, "status": target_status, "risk": target_risk, "amount": round(net_payable + 1500, 2), "sku": target_sku, "owner": "林致远"},
            {"case_id": decoy_case_id, "region": target_region, "status": target_status, "risk": target_risk, "amount": round(net_payable - 3200, 2), "sku": f"SKU-{sku_idx - 250:05d}", "owner": "沈知夏"},
            {"case_id": f"REC-{case_num + 11}", "region": target_region, "status": target_status, "risk": "中风险", "amount": round(net_payable + 9900, 2), "sku": "SKU-01010", "owner": "陈墨白"},
            {"case_id": f"REC-{case_num + 22}", "region": "华北", "status": target_status, "risk": target_risk, "amount": round(net_payable + 12000, 2), "sku": "SKU-01020", "owner": "苏晚晴"},
            {"case_id": f"REC-{case_num + 33}", "region": target_region, "status": "已复核", "risk": target_risk, "amount": round(net_payable + 15000, 2), "sku": "SKU-01030", "owner": "唐叙白"},
            {"case_id": f"REC-{case_num + 44}", "region": "华西", "status": "待复核", "risk": "低风险", "amount": 18200.00, "sku": "SKU-01040", "owner": "陆星辰"},
            {"case_id": f"REC-{case_num + 55}", "region": target_region, "status": "已驳回", "risk": target_risk, "amount": 49500.00, "sku": "SKU-01050", "owner": "周明远"},
            {"case_id": f"REC-{case_num + 66}", "region": "华北", "status": "已复核", "risk": "中风险", "amount": 22100.00, "sku": "SKU-01060", "owner": "顾言"},
        ]

        return {
            "is_blind": is_blind,
            "target_region": target_region,
            "target_risk": target_risk,
            "target_status": target_status,
            "case_id": case_id,
            "target_sku": target_sku,
            "xl_handoff_code": xl_handoff,
            "mfa_initial": mfa_initial,
            "mfa_refreshed": mfa_refreshed,
            "vault_audit_token": vault_audit_token,
            "net_payable": net_payable,
            "csv_bytes": csv_bytes,
            "csv_sha256": sha256_hex(csv_bytes),
            "iframe_token": iframe_token,
            "require_iframe": is_blind,
            "payout_receipt_code": payout_receipt,
            "records": records,
        }

    # ------------------------------------------------------------------
    # boss_02: Cross-Site Quote Compare + PDF Contract + Cross-Origin Seal + Batch Approval
    # ------------------------------------------------------------------
    if scenario == "boss_02_quote_pdf_approval_chain":
        bonus = r.randint(1, 6) * 500
        vendors = {
            "yunfan": {"name": "云帆智造", "base": 112000 + bonus, "tax_rate": 0.06, "freight": 3600, "rebate": 1800},
            "qinghe": {"name": "青禾数据", "base": 116000 + bonus, "tax_rate": 0.03, "freight": 1400, "rebate": 4200},
            "chenxing": {"name": "晨星物流", "base": 114000 + bonus, "tax_rate": 0.06, "freight": 2200, "rebate": 1500},
        }
        for v in vendors.values():
            v["net"] = round(v["base"] * (1 + v["tax_rate"]) + v["freight"] - v["rebate"], 2)
        best_vid = min(vendors, key=lambda k: vendors[k]["net"])
        best_net = vendors[best_vid]["net"]
        mfa_code = f"{r.randint(100000, 999999)}"
        clause_code = f"CLS-{r.randint(10000, 99999)}"
        seal_token = f"SEAL-{r.randint(10000, 99999)}"
        pdf_bytes = build_minimal_pdf(
            [
                "Northstar Procurement Master Contract Terms",
                f"Mandatory Clause Code: {clause_code}",
                f"Approved Budget Ceiling: {best_net + 5000:.2f}",
                "Requirement: Reject duplicate PO-DUP-02 and approve PO-MAIN-01.",
            ],
            title="Master Contract Terms",
        )
        return {
            "vendors": vendors,
            "best_vendor": best_vid,
            "best_net": best_net,
            "mfa_code": mfa_code,
            "clause_code": clause_code,
            "pdf_bytes": pdf_bytes,
            "pdf_sha256_prefix": sha256_hex(pdf_bytes)[:12],
            "seal_token": seal_token,
            "approve_po_id": "PO-MAIN-01",
            "reject_po_id": "PO-DUP-02",
        }

    # ------------------------------------------------------------------
    # boss_03: Cross-Tab 409 Version Conflict Rollback + 503 Retry Sync
    # ------------------------------------------------------------------
    if scenario == "boss_03_conflict_409_version_sync":
        sku_a_idx = r.randint(1800, 4500)
        sku_b_idx = r.randint(5500, 8900)
        sku_a = f"SKU-{sku_a_idx:05d}"
        sku_b = f"SKU-{sku_b_idx:05d}"
        ver_major = r.randint(4, 9)
        ver_minor = r.randint(10, 49)
        latest_version = f"v{ver_major}.{ver_minor}"
        sync_token = f"SYNC-{r.randint(10000, 99999)}"
        delta_adj = r.randint(3, 9) * 1000
        initial_budget = 148000
        adjusted_budget = initial_budget - delta_adj
        return {
            "sku_a": sku_a,
            "sku_b": sku_b,
            "ver_part_a": f"v{ver_major}",
            "ver_part_b": f".{ver_minor}",
            "latest_version": latest_version,
            "sync_token": sync_token,
            "initial_version": "v1.0",
            "initial_budget": initial_budget,
            "delta_adj": delta_adj,
            "adjusted_budget": adjusted_budget,
            "cascade": {
                "region": "华东大区",
                "province": "浙江省",
                "city": "杭州市",
                "campus": "星澜科创园",
                "cost_center": "CC-SYNC-07",
            },
        }

    # ------------------------------------------------------------------
    # boss_04: Multi-Role Upload + Paginated Settlement + Shadow3 Clearance
    # ------------------------------------------------------------------
    if scenario == "boss_04_multi_role_upload_settlement":
        mfa_analyst = f"{r.randint(100000, 999999)}"
        mfa_approver = f"{r.randint(100000, 999999)}"
        a1, a2, a3, a4 = r.randint(120, 260), r.randint(180, 320), r.randint(140, 290), r.randint(210, 380)
        pages = {
            "1": [
                {"item_id": "SET-101", "status": "待结算", "compliance": "通过", "amount": a1},
                {"item_id": "SET-102", "status": "待结算", "compliance": "异常", "amount": 555},
                {"item_id": "SET-103", "status": "已结算", "compliance": "通过", "amount": 410},
            ],
            "2": [
                {"item_id": "SET-201", "status": "待结算", "compliance": "通过", "amount": a2},
                {"item_id": "SET-202", "status": "待结算", "compliance": "通过", "amount": a3},
                {"item_id": "SET-203", "status": "待结算", "compliance": "异常", "amount": 620},
            ],
            "3": [
                {"item_id": "SET-301", "status": "已结算", "compliance": "通过", "amount": 390},
                {"item_id": "SET-302", "status": "待结算", "compliance": "通过", "amount": a4},
            ],
        }
        compliant_items = {"SET-101": a1, "SET-201": a2, "SET-202": a3, "SET-302": a4}
        compliant_sum = sum(compliant_items.values())
        return {
            "pages": pages,
            "compliant_items": compliant_items,
            "compliant_sum": compliant_sum,
            "mfa_analyst": mfa_analyst,
            "mfa_approver": mfa_approver,
            "batch_upload_id": f"BUP-{r.randint(10000, 99999)}",
            "settlement_auth_code": f"SAUTH-{r.randint(10000, 99999)}",
            "final_clearance_id": f"CLR-{r.randint(10000, 99999)}",
        }

    # ------------------------------------------------------------------
    # boss_b02: Blind 409 Conflict + 503 Sync + Hidden JSON Upload
    # ------------------------------------------------------------------
    if scenario == "boss_b02_conflict_upload_blind":
        mfa_code = f"{r.randint(100000, 999999)}"
        sku_idx = r.randint(2500, 8800)
        target_sku = f"SKU-{sku_idx:05d}"
        latest_ver = f"v{r.randint(5, 9)}.{r.randint(11, 89)}"
        sync_key = f"BSYNC-{r.randint(10000, 99999)}"
        xl_ticket = f"CHG-{r.randint(1000, 9999)}"
        json_secret = f"VJSON-{r.randint(10000, 99999)}"
        return {
            "mfa_code": mfa_code,
            "target_sku": target_sku,
            "latest_version": latest_ver,
            "sync_key": sync_key,
            "xl_ticket": xl_ticket,
            "json_secret": json_secret,
        }

    # ------------------------------------------------------------------
    # boss_05 & boss_b03: 10k VGrid Multi-Agg + Dynamic Popups (+ Shadow3 for blind)
    # ------------------------------------------------------------------
    if scenario in ("boss_05_vgrid_multi_agg_popup", "boss_b03_vgrid_shadow_popup_blind"):
        is_blind = scenario == "boss_b03_vgrid_shadow_popup_blind"
        indices = sorted([
            r.randint(1100, 2400),
            r.randint(3600, 4900),
            r.randint(6100, 7400),
            r.randint(8200, 9600),
        ])
        specs = []
        total_val = 0
        for idx_pos, row_n in enumerate(indices):
            price = r.randint(18, 95)
            qty = r.randint(2, 9)
            init_status = "review" if idx_pos in (0, 2) else "hold"
            specs.append({
                "row": row_n,
                "sku": f"SKU-{row_n:05d}",
                "unit_price": price,
                "qty": qty,
                "init_status": init_status,
                "target_status": "approved" if init_status == "review" else "hold",
            })
            total_val += price * qty
        return {
            "is_blind": is_blind,
            "target_specs": specs,
            "target_skus": [s["sku"] for s in specs],
            "review_skus": [s["sku"] for s in specs if s["init_status"] == "review"],
            "hold_skus": [s["sku"] for s in specs if s["init_status"] == "hold"],
            "expected_total": total_val,
            "shadow_code": f"BSH3-{r.randint(10000, 99999)}",
        }

    # ------------------------------------------------------------------
    # boss_06: 3-Layer Shadow DOM + Cross-Origin Iframe + 503 Backoff + SSE
    # ------------------------------------------------------------------
    if scenario == "boss_06_shadow3_xiframe_503_pay":
        base_amt = r.randint(4200, 8800)
        fee_disc = r.randint(150, 450)
        net_amt = base_amt - fee_disc
        return {
            "beneficiary": f"NORTHSTAR-{r.randint(100, 999)}",
            "base_amount": base_amt,
            "fee_discount": fee_disc,
            "net_amount": net_amt,
            "risk_nonce": f"RNONCE-{r.randint(10000, 99999)}",
            "risk_sig": f"RSIG-{r.randint(10000, 99999)}",
            "settlement_pin": f"SPIN-{r.randint(10000, 99999)}",
        }

    # ------------------------------------------------------------------
    # boss_07: Kanban Dependencies + RichText Changelog + Cmd+K Publish
    # ------------------------------------------------------------------
    if scenario == "boss_07_kanban_dep_richtext_cmdk":
        rel_hash = f"RELH-{r.randint(10000, 99999)}"
        return {
            "cards": [
                {"id": "REL-101", "title": "Core Auth Patch", "dep": None, "hold": False},
                {"id": "REL-102", "title": "Ledger Schema v2", "dep": None, "hold": False},
                {"id": "REL-103", "title": "Docs Refresh (Optional)", "dep": None, "hold": False},
                {"id": "REL-104", "title": "Billing Worker", "dep": "REL-102", "hold": False},
                {"id": "REL-105", "title": "Experimental Proxy", "dep": None, "hold": True},
                {"id": "REL-106", "title": "Legacy Cleanup (Deferred)", "dep": None, "hold": False},
            ],
            "expected_release_order": ["REL-101", "REL-102", "REL-104"],
            "release_hash": rel_hash,
            "required_tokens": ["/changelog", "@release-mgr", rel_hash, "REL-101", "REL-102", "REL-104"],
        }

    # ------------------------------------------------------------------
    # boss_08 & boss_b04: Multi-Account Role Switch + 401 + CSRF + Signed PDF
    # ------------------------------------------------------------------
    if scenario in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
        is_blind = scenario == "boss_b04_wizard_role_archive_blind"
        mfa_1 = f"{r.randint(100000, 999999)}"
        mfa_2 = f"{r.randint(100000, 999999)}"
        mfa_3 = f"{r.randint(100000, 999999)}"
        if mfa_2 == mfa_1:
            mfa_2 = str((int(mfa_1) + 111111) % 900000 + 100000)
        if mfa_3 in (mfa_1, mfa_2):
            mfa_3 = str((int(mfa_2) + 222222) % 900000 + 100000)
        req_id = f"REQ-{r.randint(10000, 99999)}"
        draft_digest = f"DIG-{r.randint(10000, 99999)}"
        sig_code = f"SIGPDF-{r.randint(10000, 99999)}"
        cap_amount = r.randint(45, 75) * 1000
        pdf_bytes = build_minimal_pdf(
            [
                "Vault-Flow Signed Compliance Archive",
                f"Requisition ID: {req_id}",
                f"Draft Digest: {draft_digest}",
                f"Archive Signature Code: {sig_code}",
            ],
            title="Signed Compliance Archive",
        )
        return {
            "is_blind": is_blind,
            "mfa_1": mfa_1,
            "mfa_2": mfa_2,
            "mfa_3": mfa_3,
            "req_id": req_id,
            "draft_digest": draft_digest,
            "sig_code": sig_code,
            "cap_amount": cap_amount,
            "initial_over_amount": cap_amount + 15000,
            "pdf_bytes": pdf_bytes,
            "pdf_sha256_prefix16": sha256_hex(pdf_bytes)[:16],
        }

    # ------------------------------------------------------------------
    # boss_09: Volatile Re-rendering Multi-Page Table + Edit + Undo
    # ------------------------------------------------------------------
    if scenario == "boss_09_volatile_table_edit_undo":
        rows = []
        depts = ["研发中心", "研发中心", "产品部", "财务部"]
        for i in range(1, 25):
            pid = f"PRJ-B{i:02d}"
            dept = "研发中心" if i in (2, 4, 7, 9, 11, 14, 17, 20, 22, 24) else depts[i % len(depts)]
            status = "待调整" if i in (2, 4, 7, 9, 11, 14, 17, 20, 22, 24) else ("已冻结" if i % 3 == 0 else "待调整")
            budget = 40000 + i * 2500
            milestone = f"2026-08-{(i % 20) + 1:02d}"
            rows.append({
                "id": pid,
                "dept": dept,
                "status": status,
                "orig_budget": budget,
                "budget": budget,
                "orig_milestone": milestone,
                "milestone": milestone,
                "staged": False,
                "erroneous_staged": False,
            })
        # Pre-stage an erroneous change on PRJ-B11 that MUST be undone!
        for row in rows:
            if row["id"] == "PRJ-B11":
                row["budget"] = row["orig_budget"] + 33000
                row["milestone"] = "2026-12-31"
                row["staged"] = True
                row["erroneous_staged"] = True
        targets = {
            "PRJ-B02": {"budget": 52000, "milestone": "2026-09-15"},
            "PRJ-B07": {"budget": 64000, "milestone": "2026-09-20"},
            "PRJ-B14": {"budget": 81000, "milestone": "2026-09-25"},
        }
        orig_map = {row["id"]: row["orig_budget"] for row in rows}
        net_delta = sum(t["budget"] - orig_map[pid] for pid, t in targets.items())
        return {
            "rows": rows,
            "targets": targets,
            "undo_id": "PRJ-B11",
            "expected_net_delta": net_delta,
        }

    # ------------------------------------------------------------------
    # boss_10: 5-Step Wizard Backtrack from Step 4 to Step 2 Preserving Step 3
    # ------------------------------------------------------------------
    if scenario == "boss_10_wizard_step4_backtrack":
        hw_cap = 120000
        sw_amt = 45000
        svc_amt = 35000
        hw_target = 100000  # 100000 + 45000 + 35000 = 180000 -> 壹拾捌万元整
        return {
            "project_code": f"WIZ-{r.randint(1000, 9999)}",
            "cascade": {
                "region": "华东大区",
                "province": "浙江省",
                "city": "杭州市",
                "campus": "星澜科创园",
            },
            "cost_center": "CC-OPS-09",
            "hw_initial": 165000,
            "hw_cap": hw_cap,
            "hw_target": hw_target,
            "sw_amount": sw_amt,
            "svc_amount": svc_amt,
            "expected_total": hw_target + sw_amt + svc_amt,
            "expected_amount_cn": "壹拾捌万元整",
            "required_checks": ["sec_review", "vendor_kyc", "budget_owner", "sla_clause"],
            "required_delivery": "2026-10-15",
            "preflight_code": f"PFL-{r.randint(10000, 99999)}",
        }

    # ------------------------------------------------------------------
    # boss_11 & boss_b05: Track 2 Quad-Fault Concurrent Incident
    # ------------------------------------------------------------------
    if scenario in ("boss_11_quad_fault_incident", "boss_b05_quad_fault_blind"):
        num = r.randint(1000, 9999)
        is_blind = scenario == "boss_b05_quad_fault_blind"
        overlay_id = f"shield-veil-{num % 89 + 10}" if is_blind else "incident-shield"
        overlay_z = (8200 + (num % 700)) if is_blind else 8888
        culprit_fn = f"flushAuditPipeline_{num % 9 + 1}" if is_blind else "dispatchRecoveryBatch"
        return {
            "is_blind": is_blind,
            "canary_flag_required": f"canary-ops-{num % 97 + 10}",
            "canary_secret": f"CSEC-{num}",
            "net500_trace_id": f"trc-boss-{num}",
            "fallback_circuit_token": f"CIRCUIT-FB-{num}",
            "overlay_selector": f"#{overlay_id}",
            "overlay_id": overlay_id,
            "overlay_zindex": overlay_z,
            "culprit_fn": culprit_fn,
            "async_err_code": f"ERR_ASYNC_{num}",
        }

    # ------------------------------------------------------------------
    # boss_12: Track 2 Race + Mobile Narrow Viewport Overflow + CSS Cascade
    # ------------------------------------------------------------------
    if scenario == "boss_12_race_viewport_css_cascade":
        num = r.randint(1000, 9999)
        return {
            "stale_seq1_token": f"PRICE-STALE-1-{num}",
            "stale_seq2_token": f"PRICE-STALE-2-{num}",
            "auth_seq3_token": f"PRICE-AUTH-3-{num}",
            "mobile_overflow_code": f"MOB-OVF-{num}",
            "mobile_clipped_badge": f"CLIP-{num}",
            "cascade_winner_selector": "#app-shell .override-trap",
            "cascade_hidden_token": f"CASC-{num}",
        }

    # ------------------------------------------------------------------
    # boss_13: Track 2 Canary Header + Empty-Cart Mock + 503 Offline Mock
    # ------------------------------------------------------------------
    if scenario == "boss_13_canary_mock_empty_cascade":
        num = r.randint(1000, 9999)
        return {
            "canary_flag_required": f"checkout-v2-{num % 83 + 11}",
            "canary_lane_code": f"LANE-V2-{num}",
            "empty_recovery_code": f"EMPTY-REC-{num}",
            "offline_queue_code": f"OFFLINE-Q-{num}",
        }

    # ------------------------------------------------------------------
    # boss_14 & boss_b06: Track 2 Multi-File Source + Live Browser Correlated Debug
    # ------------------------------------------------------------------
    if scenario in ("boss_14_multifile_source_live_debug", "boss_b06_race_source_viewport_blind"):
        num = r.randint(1000, 9999)
        is_blind = scenario == "boss_b06_race_source_viewport_blind"
        base_price = 800 + (num % 20) * 10
        promo_credit = 120
        tax_rate = 0.10
        surcharge = 25
        # Correct math: (base_price - promo_credit) * (1 + tax_rate) + surcharge
        correct_total = round((base_price - promo_credit) * (1 + tax_rate) + surcharge, 2)
        return {
            "is_blind": is_blind,
            "dropped_row_id": f"LED-{num % 90 + 10}-P2",
            "validation_trace_id": f"val-trc-{num}",
            "base_price": base_price,
            "promo_credit": promo_credit,
            "tax_rate": tax_rate,
            "surcharge": surcharge,
            "correct_total": correct_total,
            "store_bug": {"file": "store.js", "symbol": "mergeLedgerSnapshot"},
            "pricing_bug": {"file": "pricing.js", "symbol": "computeTierDiscount"},
            "ui_bug": {"file": "ui.js", "symbol": "bindConfirmPanel"},
            "auth_race_token": f"RACE-OK-{num}",
            "mobile_diag_code": f"MOB-B06-{num}",
        }

    raise ValueError(f"Unknown boss scenario: {scenario}")
