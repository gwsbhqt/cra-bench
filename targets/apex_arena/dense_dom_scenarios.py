"""Category 2 scenarios for Apex Arena: High-DOM-Density Enterprise Apps (v2).

Exports the standard submodule contract:
- SCENARIOS: list[str]
- init_scenario(app, scenario, seed)
- evaluate_scenario(app, scenario) -> tuple[bool, dict]
- handle_request(app, method, path, query, headers, body) -> tuple[int, str, bytes, dict[str, str]]
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

SCENARIOS: list[str] = [
    "apex_d01_dense_approval_kanban",
    "apex_d02_rbac_tree_permission_matrix",
    "apex_d03_gitlab_pr_diff_review",
    "apex_d04_ecommerce_ops_console",
    "apex_d05_dense_log_alert_correlator",
    "apex_db01_dense_kanban_rbac_seeded",
    "apex_db02_dense_catalog_audit_seeded",
]

_COLUMNS = ["Backlog", "Security Triage", "Finance Review", "VP Approval", "Scheduled"]
_DEPARTMENTS = ["Cloud Infra", "Data Platform", "Payments", "Core API", "Mobile", "Analytics"]
_RISKS = ["Low", "Medium", "High", "Critical"]
_SIGNOFFS = ["Passed", "Pending", "Failed"]
_OWNERS = [
    ("AL", "Alex Lee"),
    ("MP", "Maya Patel"),
    ("JR", "Jordan Reed"),
    ("SK", "Sora Kim"),
    ("CN", "Chris Novak"),
    ("TW", "Taylor Brooks"),
    ("NH", "Nina Hall"),
    ("DM", "Devon Marsh"),
]
_CHANGE_VERBS = [
    "Scale",
    "Migrate",
    "Rotate",
    "Upgrade",
    "Rebalance",
    "Patch",
    "Provision",
    "Harden",
]
_CHANGE_NOUNS = [
    "Gateway Pool",
    "Event Bus",
    "Worker Nodes",
    "Cache Cluster",
    "Billing Queue",
    "Replica Set",
    "Ingress Tier",
    "Metrics Pipeline",
]
_KB_TAGS = [
    "prod",
    "tier-0",
    "q4-plan",
    "change-cab",
    "infra",
    "auto-rollback",
    "region-eu",
    "region-us",
    "sox",
    "latency",
]

_PERMS = ["Read", "Write", "Approve", "Audit", "Export", "Admin"]
_BUS = [
    ("bu-fin", "Finance Systems"),
    ("bu-plt", "Platform Core"),
    ("bu-com", "Commerce Ops"),
    ("bu-sec", "Trust & Safety"),
    ("bu-dat", "Data Engineering"),
    ("bu-cus", "Customer Care"),
]
_SVC_SUFFIXES = ["gateway", "ledger", "worker", "indexer", "api"]
_EP_VERBS = ["list", "inspect", "export", "reconcile", "archive", "sync"]
_HTTP_METHODS = ["GET", "POST", "PUT", "GET", "PATCH", "DELETE"]
_DATA_CLASSES = ["Internal", "Confidential", "Restricted"]

_CATALOG_CATS = ["Audio", "Displays", "Networking", "Storage", "Input", "Power"]
_CATALOG_ADJ = ["Studio", "Pro", "Compact", "Ultra", "Prime", "Enterprise", "Wireless", "Dual"]
_CATALOG_ITEMS = {
    "Audio": ["Headset", "Mic Array", "DAC Amp", "Monitor Pair", "Mixer", "Earbuds"],
    "Displays": ["4K Panel", "Dock Monitor", "KVM Switch", "Arm Mount", "Color Calibrator", "Bezel Kit"],
    "Networking": ["Switch 24P", "Fiber Transceiver", "Mesh Node", "Patch Panel", "Router Pro", "Bridge"],
    "Storage": ["NVMe Array", "RAID Bay", "Tape Vault", "Backup Drive", "SSD Caddy", "Controller"],
    "Input": ["Mech Keyboard", "Trackball", "Macro Pad", "Stylus Dock", "Foot Pedal", "Numpad"],
    "Power": ["Rack UPS", "PDU Strip", "GaN Charger", "Surge Rail", "Battery Pack", "Meter Unit"],
}

_LOG_SERVICES = [
    "edge-gateway",
    "checkout-api",
    "billing-worker",
    "ledger-service",
    "quota-limiter",
    "notify-dispatch",
    "audit-writer",
    "cache-broker",
]
_LOG_REGIONS = ["us-east", "us-west", "eu-central"]
_LOG_ENVS = ["prod-a", "prod-b", "prod-c"]
_LOG_SEVERITIES = ["DEBUG", "INFO", "WARN", "ERROR"]
_LOG_INFO_MSGS = [
    "Accepted upstream request batch",
    "Completed health heartbeat cycle",
    "Refreshed routing table snapshot",
    "Published batch metrics flush",
    "Verified connection pool warmup",
    "Synchronized shard lease table",
    "Drained idle keepalive socket",
    "Checkpoint persisted cleanly",
]
_LOG_WARN_MSGS = [
    "Retrying transient upstream timeout",
    "Elevated queue wait latency observed",
    "Connection pool utilization above 78%",
    "Slow response from secondary replica",
]

_SHARED_CSS = """
<style>
  .apex-hidden { display: none !important; }
  main.dense-main { max-width: 1420px; margin: 14px auto; padding: 0 14px 40px; }
  .dense-banner { background: #ffffff; border: 1px solid #cbd5e1; border-left: 4px solid #1d4ed8; border-radius: 6px; padding: 12px 16px; margin-bottom: 10px; }
  .dense-banner h1 { margin: 0 0 6px; font-size: 18px; color: #0f172a; }
  .dense-banner p { margin: 4px 0; font-size: 13px; color: #334155; line-height: 1.45; }
  .dense-controls { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .dense-controls label { font-size: 12px; color: #334155; display: inline-flex; align-items: center; gap: 4px; }
  .dense-controls input, .dense-controls select { font-size: 12px; padding: 5px 8px; border: 1px solid #cbd5e1; border-radius: 4px; background: #fff; }
  .dense-controls button { font-size: 12px; padding: 6px 10px; border-radius: 4px; }
  .dense-status { font-size: 12px; font-weight: 600; color: #0f172a; margin-left: auto; }
  .dense-msg { font-size: 12px; padding: 6px 10px; border-radius: 4px; margin-bottom: 10px; border: 1px solid #cbd5e1; background: #ffffff; color: #1e293b; }
  .dense-msg.err { background: #fef2f2; border-color: #fca5a5; color: #991b1b; }
  .dense-msg.ok { background: #f0fdf4; border-color: #86efac; color: #166534; }
  .pill { display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 11px; border: 1px solid #cbd5e1; background: #f1f5f9; color: #0f172a; }
  .pill-crit { background: #fee2e2; border-color: #fca5a5; color: #991b1b; }
  .pill-ok { background: #dcfce7; border-color: #86efac; color: #166534; }
  .pill-warn { background: #fef9c3; border-color: #fde047; color: #854d0e; }
  .pill-info { background: #dbeafe; border-color: #93c5fd; color: #1e40af; }

  /* Kanban */
  .kb-summary { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; font-size: 12px; }
  .kb-col-stat { background: #fff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 3px 8px; }
  .kb-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 8px; }
  .kb-card { background: #fff; border: 1px solid #cbd5e1; border-radius: 5px; padding: 8px; font-size: 11px; }
  .kb-card.kb-recorded { border-color: #2563eb; background: #eff6ff; }
  .kb-card-top, .kb-owner-row, .kb-foot, .kb-actions { display: flex; justify-content: space-between; align-items: center; gap: 4px; margin-bottom: 4px; }
  .kb-title { margin: 2px 0 4px; font-size: 12px; color: #0f172a; }
  .kb-meta-row, .kb-tags { display: flex; flex-wrap: wrap; gap: 3px; margin-bottom: 4px; }
  .kb-chip { border: 1px solid #e2e8f0; background: #f8fafc; border-radius: 3px; padding: 1px 4px; }
  .kb-tag { background: #eef2ff; color: #3730a3; border-radius: 3px; padding: 1px 4px; font-size: 10px; }
  .kb-avatar { background: #1e293b; color: #fff; border-radius: 50%; width: 18px; height: 18px; display: inline-flex; align-items: center; justify-content: center; font-size: 9px; }
  .kb-progress { display: flex; align-items: center; gap: 4px; margin-bottom: 4px; }
  .kb-progress-track { flex: 1; height: 5px; background: #e2e8f0; border-radius: 2px; overflow: hidden; }
  .kb-progress-fill { height: 100%; background: #2563eb; }
  .kb-audit-note { margin: 4px 0; border: 1px solid #e2e8f0; border-radius: 3px; background: #f8fafc; padding: 3px 5px; }
  .kb-audit-note summary { cursor: pointer; font-weight: 600; color: #1e40af; }
  .kb-note-body { margin-top: 3px; color: #0f172a; }
  .kb-btn-approve { background: #15803d; color: #fff; border: 0; border-radius: 3px; padding: 3px 7px; font-size: 11px; cursor: pointer; }
  .kb-btn-reject { background: #b91c1c; color: #fff; border: 0; border-radius: 3px; padding: 3px 7px; font-size: 11px; cursor: pointer; }
  .kb-inline-panel { margin-top: 5px; padding: 6px; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
  .kb-inline-panel input { font-size: 11px; padding: 3px 5px; width: 110px; }
  .kb-inline-panel button { font-size: 11px; padding: 3px 6px; }

  /* RBAC Tree */
  .diff-drawer { background: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; padding: 10px; margin-bottom: 10px; font-size: 12px; }
  .bu-node { border: 1px solid #cbd5e1; border-radius: 5px; background: #fff; margin-bottom: 8px; }
  .bu-head { background: #e2e8f0; padding: 6px 10px; font-weight: 600; font-size: 13px; display: flex; justify-content: space-between; cursor: pointer; }
  .svc-node { border-top: 1px solid #e2e8f0; }
  .svc-head { background: #f1f5f9; padding: 4px 14px; font-weight: 600; font-size: 12px; display: flex; justify-content: space-between; align-items: center; gap: 8px; cursor: pointer; }
  .svc-ovr { font-weight: 400; font-size: 11px; display: inline-flex; align-items: center; gap: 4px; background: #fff; border: 1px solid #cbd5e1; border-radius: 3px; padding: 1px 6px; cursor: pointer; }
  .svc-ovr.svc-ovr-on { background: #fee2e2; border-color: #fca5a5; color: #991b1b; }
  .ep-row { display: grid; grid-template-columns: 2.1fr 1.5fr 3.2fr 1.4fr; gap: 6px; align-items: center; border-top: 1px solid #f1f5f9; padding: 4px 12px; font-size: 11px; }
  .ep-row.ep-modified { background: #eff6ff; }
  .ep-perms { display: flex; gap: 5px; flex-wrap: wrap; }
  .perm-cell { display: inline-flex; align-items: center; gap: 2px; border: 1px solid #cbd5e1; border-radius: 3px; padding: 1px 4px; background: #fff; }

  /* PR Diff Review */
  .pr-tree { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
  .pr-file-btn { background: #fff; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 4px; padding: 4px 8px; font-size: 11px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; cursor: pointer; }
  .pr-file-btn.active { background: #1d4ed8; color: #fff; border-color: #1d4ed8; }
  .diff-file { border: 1px solid #cbd5e1; border-radius: 5px; background: #fff; margin-bottom: 10px; overflow: hidden; }
  .diff-file-head { background: #f1f5f9; border-bottom: 1px solid #cbd5e1; padding: 6px 10px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; display: flex; justify-content: space-between; align-items: center; }
  .diff-line { display: grid; grid-template-columns: 42px 42px 24px 18px 1fr; align-items: start; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; line-height: 1.45; border-bottom: 1px solid #f8fafc; }
  .diff-add { background: #dcfce7; }
  .diff-del { background: #fee2e2; }
  .diff-hunk { background: #eff6ff; color: #1e40af; }
  .ln { color: #64748b; text-align: right; padding: 0 5px; user-select: none; border-right: 1px solid #e2e8f0; }
  .ln-add-cmt { padding: 0 4px; font-size: 11px; line-height: 1.3; background: transparent; color: #2563eb; border: 0; cursor: pointer; }
  .diff-sig { text-align: center; font-weight: 700; color: #334155; }
  .diff-code { white-space: pre; padding: 0 6px; overflow-x: auto; }
  .tok-kw { color: #7c3aed; font-weight: 600; }
  .tok-str { color: #047857; }
  .tok-num { color: #b45309; }
  .tok-cmt { color: #64748b; font-style: italic; }
  .diff-cmt-box { grid-column: 1 / -1; background: #fffbeb; border-top: 1px solid #fcd34d; border-bottom: 1px solid #fcd34d; padding: 6px 10px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .diff-cmt-item { grid-column: 1 / -1; background: #f8fafc; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; padding: 4px 10px; font-family: system-ui, sans-serif; font-size: 12px; display: flex; justify-content: space-between; align-items: center; }

  /* Catalog Ops */
  .sku-table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #cbd5e1; font-size: 11px; }
  .sku-table th { background: #f1f5f9; border-bottom: 1px solid #cbd5e1; padding: 6px; text-align: left; font-size: 11px; }
  .sku-table td { border-bottom: 1px solid #e2e8f0; padding: 4px 6px; vertical-align: middle; }
  .sku-prod { display: flex; align-items: center; gap: 6px; }
  .sku-thumb { width: 26px; height: 26px; background: #e2e8f0; border-radius: 3px; display: inline-flex; align-items: center; justify-content: center; font-weight: 700; font-size: 10px; color: #334155; }
  .sku-chips { display: flex; gap: 3px; margin-top: 2px; }
  .sku-chips span { font-size: 9px; background: #f1f5f9; border: 1px solid #e2e8f0; padding: 0 3px; border-radius: 2px; }
  .sku-supplier { margin-top: 3px; font-size: 10px; }
  .sku-supplier summary { cursor: pointer; color: #1e40af; font-weight: 600; }
  .sku-sup-body { padding: 2px 4px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 2px; margin-top: 2px; }
  .stock-bar { width: 64px; height: 4px; background: #e2e8f0; margin-top: 2px; }
  .stock-bar div { height: 100%; background: #2563eb; }
  .spark { display: inline-flex; gap: 2px; margin-left: 4px; vertical-align: middle; }
  .spark i { display: inline-block; width: 4px; background: #0f766e; font-style: normal; }
  .sku-restock { width: 58px; font-size: 11px; padding: 2px 4px; }
  .promo-strip { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; margin-top: 12px; }
  .promo-card { background: #fff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 8px; font-size: 11px; }

  /* Log Correlator */
  .log-row { border: 1px solid #cbd5e1; background: #fff; margin-bottom: 4px; border-radius: 3px; font-size: 11px; }
  .log-row.log-bm { border-color: #2563eb; background: #eff6ff; }
  .log-head { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 4px 8px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  .log-msg { font-family: system-ui, sans-serif; color: #1e293b; flex: 1; min-width: 180px; }
  .log-payload { border-top: 1px solid #e2e8f0; background: #f8fafc; padding: 6px 10px; }
  .log-kv { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 4px; font-size: 11px; }
  .log-json { margin: 0; font-size: 11px; white-space: pre-wrap; color: #0f172a; }
  .alert-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; margin-top: 12px; }
  .alert-card { background: #fff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 8px; font-size: 11px; }
</style>
"""


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _js_json(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False).replace("</", "<\\/")


def _parse_json_body(body: bytes) -> dict[str, Any] | None:
    if not body:
        return {}
    try:
        parsed = json.loads(body.decode("utf-8"))
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


# ---------------------------------------------------------------------------
# Init helpers
# ---------------------------------------------------------------------------


def _init_kanban(app: Any, scenario: str, seed: str, is_seeded: bool) -> None:
    rng = app.rng(scenario, seed)
    if is_seeded:
        target_dept = rng.choice(_DEPARTMENTS)
        target_risk = rng.choice(["High", "Critical"])
    else:
        target_dept = "Cloud Infra"
        target_risk = "Critical"

    target_col = "Finance Review"
    total_cards = 180
    indices = list(range(total_cards))
    rng.shuffle(indices)

    approve_idx = set(indices[:3])
    hold_trap_idx = set(indices[3:6])
    reject_idx = {indices[6]} if is_seeded else set()
    pending_decoy_idx = set(indices[7:9]) if is_seeded else set(indices[6:8])
    other_col_decoy_idx = set(indices[9:12]) if is_seeded else set(indices[8:11])
    diff_risk_decoy_idx = set(indices[12:14]) if is_seeded else set(indices[11:13])
    diff_dept_decoy_idx = set(indices[14:16]) if is_seeded else set(indices[13:15])

    used_codes: set[str] = set()

    def next_cost_code() -> str:
        while True:
            code = f"CC-{rng.randint(1000, 9999)}"
            if code not in used_codes:
                used_codes.add(code)
                return code

    alt_risks = [r for r in _RISKS if r != target_risk]
    alt_depts = [d for d in _DEPARTMENTS if d != target_dept]
    alt_cols = [c for c in _COLUMNS if c != target_col]

    cards: list[dict[str, Any]] = []
    approve_targets: dict[str, str] = {}
    hold_traps: list[str] = []
    reject_target: str | None = None

    hold_messages = [
        lambda n: f"HOLD: Superseded by CHG-{1200 + n} — Do NOT approve.",
        lambda _n: "HOLD: Q4 Budget Freeze — Do NOT approve.",
        lambda n: f"HOLD: Superseded by CHG-{1250 + n} — Do NOT approve.",
    ]
    hold_counter = 0

    for i in range(total_cards):
        cid = f"CHG-{1001 + i}"
        audit_note = "Cleared for workflow review. No active hold or superseding ticket."
        if i in approve_idx:
            col, dept, risk, signoff = target_col, target_dept, target_risk, "Passed"
            audit_note = "Cleared for batch approval. Budget confirmed; no hold or superseding ticket."
        elif i in hold_trap_idx:
            col, dept, risk, signoff = target_col, target_dept, target_risk, "Passed"
            audit_note = hold_messages[hold_counter % len(hold_messages)](hold_counter)
            hold_counter += 1
            hold_traps.append(cid)
        elif i in reject_idx:
            col, dept, risk, signoff = target_col, target_dept, target_risk, "Failed"
            audit_note = "Security audit signoff failed — reject with reason Missing Audit Signoff."
        elif i in pending_decoy_idx:
            col, dept, risk, signoff = target_col, target_dept, target_risk, "Pending"
            audit_note = "Awaiting security signoff completion. Do not approve yet."
        elif i in other_col_decoy_idx:
            col, dept, risk, signoff = rng.choice(alt_cols), target_dept, target_risk, "Passed"
        elif i in diff_risk_decoy_idx:
            col, dept, risk, signoff = target_col, target_dept, rng.choice(alt_risks), "Passed"
        elif i in diff_dept_decoy_idx:
            col, dept, risk, signoff = target_col, rng.choice(alt_depts), target_risk, "Passed"
        else:
            col = rng.choice(_COLUMNS)
            dept = rng.choice(_DEPARTMENTS)
            risk = rng.choice(_RISKS)
            signoff = rng.choice(_SIGNOFFS)
            if col == target_col and dept == target_dept and risk == target_risk:
                signoff = "Pending"
                col = rng.choice(alt_cols)

        code = next_cost_code()
        if i in approve_idx:
            approve_targets[cid] = code
        if i in reject_idx:
            reject_target = cid

        initials, owner_name = rng.choice(_OWNERS)
        tags = rng.sample(_KB_TAGS, 3)
        cards.append(
            {
                "id": cid,
                "title": f"{rng.choice(_CHANGE_VERBS)} {dept} {rng.choice(_CHANGE_NOUNS)}",
                "col": col,
                "dept": dept,
                "risk": risk,
                "signoff": signoff,
                "cost_code": code,
                "audit_note": audit_note,
                "owner_initials": initials,
                "owner_name": owner_name,
                "sla_hours": rng.choice([2, 4, 8, 12, 24, 48]),
                "progress": rng.randint(15, 95),
                "tags": tags,
                "updated": f"2026-11-{rng.randint(10, 28):02d} {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}",
                "comments": rng.randint(0, 14),
                "watchers": rng.randint(1, 9),
            }
        )

    app.expected[scenario] = {
        "cards": cards,
        "target_col": target_col,
        "target_dept": target_dept,
        "target_risk": target_risk,
        "is_seeded": is_seeded,
        "target_cost_codes": approve_targets,
        "approve_targets": approve_targets,
        "hold_traps": sorted(hold_traps),
        "reject_target": reject_target,
    }
    if is_seeded:
        app.state = {
            "approved_cards": {},
            "rejected_cards": {},
            "wrong_card_actions": [],
            "batch_finalized": False,
        }
    else:
        app.state = {
            "approved_cards": {},
            "wrong_card_actions": [],
            "batch_finalized": False,
        }


def _init_d02(app: Any, scenario: str, seed: str) -> None:
    rng = app.rng(scenario, seed)
    endpoints: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    initial_perms: dict[str, list[str]] = {}
    initial_svc_overrides: dict[str, bool] = {}

    svc_to_eps: dict[str, list[dict[str, Any]]] = {}
    for bu_code, bu_name in _BUS:
        for s_idx, suffix in enumerate(_SVC_SUFFIXES):
            svc_id = f"{bu_code}-{suffix}"
            svc_name = f"{bu_name.split()[0]} {suffix.title()} {s_idx + 1}"
            services.append({"id": svc_id, "bu_code": bu_code, "name": svc_name})
            initial_svc_overrides[svc_id] = False
            svc_to_eps[svc_id] = []
            for e_idx, verb in enumerate(_EP_VERBS):
                ep_id = f"EP-{bu_code[3:].upper()}-{s_idx + 1}{e_idx + 1}"
                method = _HTTP_METHODS[e_idx]
                route = f"/v2/{bu_code[3:]}/{suffix}/{verb}"
                default_p = sorted(rng.choice([["Read"], [], ["Read", "Export"], ["Read", "Audit"]]))
                ep = {
                    "id": ep_id,
                    "bu_code": bu_code,
                    "bu_name": bu_name,
                    "svc_id": svc_id,
                    "svc_name": svc_name,
                    "method": method,
                    "route": route,
                    "tier": rng.choice(["Tier-0", "Tier-1", "Tier-2"]),
                    "data_class": rng.choice(_DATA_CLASSES),
                    "inherit": rng.choice(["Direct", "Inherited"]),
                    "owner": f"{bu_code[3:]}-iam@example.com",
                    "updated": f"2026-10-{rng.randint(10, 29):02d}",
                    "policy_ref": f"POL-{rng.randint(100, 999)}",
                    "initial_perms": default_p,
                }
                endpoints.append(ep)
                svc_to_eps[svc_id].append(ep)
                initial_perms[ep_id] = list(default_p)

    # Select 5 distinct services: 2 std audit, 1 reporting, 2 over-privileged with parent Admin override
    picked_svcs = rng.sample([s["id"] for s in services], 5)
    std_eps = [rng.choice(svc_to_eps[picked_svcs[0]]), rng.choice(svc_to_eps[picked_svcs[1]])]
    rep_ep = rng.choice(svc_to_eps[picked_svcs[2]])
    over_eps = [rng.choice(svc_to_eps[picked_svcs[3]]), rng.choice(svc_to_eps[picked_svcs[4]])]
    override_svcs = [picked_svcs[3], picked_svcs[4]]

    std_eps[0]["initial_perms"] = ["Read"]
    std_eps[1]["initial_perms"] = []
    rep_ep["initial_perms"] = ["Read"]
    for ep in over_eps:
        ep["initial_perms"] = ["Admin", "Audit", "Read", "Write"]
    for sid in override_svcs:
        initial_svc_overrides[sid] = True

    for ep in (*std_eps, rep_ep, *over_eps):
        initial_perms[ep["id"]] = list(ep["initial_perms"])

    target_perms = {
        std_eps[0]["id"]: ["Audit", "Read"],
        std_eps[1]["id"]: ["Audit", "Read"],
        rep_ep["id"]: ["Audit", "Export", "Read"],
        over_eps[0]["id"]: ["Audit", "Read"],
        over_eps[1]["id"]: ["Audit", "Read"],
    }
    target_svc_overrides = {sid: False for sid in override_svcs}

    app.expected[scenario] = {
        "services": services,
        "endpoints": endpoints,
        "initial_perms": initial_perms,
        "initial_svc_overrides": initial_svc_overrides,
        "target_perms": target_perms,
        "target_svc_overrides": target_svc_overrides,
        "standard_audit_eps": [std_eps[0]["id"], std_eps[1]["id"]],
        "reporting_ep": rep_ep["id"],
        "overprivileged_eps": [over_eps[0]["id"], over_eps[1]["id"]],
        "override_services": sorted(override_svcs),
    }
    app.state = {
        "permissions": {k: list(v) for k, v in initial_perms.items()},
        "service_overrides": dict(initial_svc_overrides),
        "untouched_modified": [],
        "committed": False,
        "diff_confirmed": False,
    }


def _make_clean_py_diff(
    header_doc: str,
    fn_prefix: str,
    class_name: str,
    count: int,
) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = [
        {"kind": "hunk", "old": "", "new": "", "text": f"@@ -1,40 +1,{count} @@ {class_name}"},
        {"kind": "ctx", "old": 1, "new": 1, "text": f'"""{header_doc}"""'},
        {"kind": "ctx", "old": 2, "new": 2, "text": "from __future__ import annotations"},
        {"kind": "ctx", "old": 3, "new": 3, "text": "from dataclasses import dataclass"},
        {"kind": "ctx", "old": 4, "new": 4, "text": "from decimal import Decimal"},
        {"kind": "ctx", "old": 5, "new": 5, "text": ""},
        {"kind": "ctx", "old": 6, "new": 6, "text": "@dataclass(frozen=True)"},
        {"kind": "ctx", "old": 7, "new": 7, "text": f"class {class_name}Config:"},
        {"kind": "del", "old": 8, "new": "", "text": '    service_host: str = "billing.cra-bench.invalid"'},
        {"kind": "add", "old": "", "new": 8, "text": '    service_host: str = "billing-v2.cra-bench.invalid"'},
        {"kind": "ctx", "old": 9, "new": 9, "text": '    contact_email: str = "finance-ops@example.com"'},
        {"kind": "ctx", "old": 10, "new": 10, "text": '    egress_addr: str = "203.0.113.10"'},
        {"kind": "ctx", "old": 11, "new": 11, "text": ""},
    ]
    old_n = 12
    new_n = 12
    idx = 0
    while len(lines) < count:
        idx += 1
        fn = f"{fn_prefix}_{idx:02d}"
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": f"def {fn}(value: int, factor: int = {idx % 5 + 1}) -> int:"})
        old_n += 1
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "del", "old": old_n, "new": "", "text": f"    # Legacy branch {idx}"})
        old_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "add", "old": "", "new": new_n, "text": "    normalized = max(0, int(value))"})
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "add", "old": "", "new": new_n, "text": "    scaled = normalized * factor"})
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": "    return scaled"})
        old_n += 1
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": ""})
        old_n += 1
        new_n += 1
    return lines[:count]


def _make_clean_js_diff(count: int) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = [
        {"kind": "hunk", "old": "", "new": "", "text": f"@@ -1,35 +1,{count} @@ billing summary formatter"},
        {"kind": "ctx", "old": 1, "new": 1, "text": "export const CURRENCY_SYMBOL = '$';"},
        {"kind": "ctx", "old": 2, "new": 2, "text": "export const SUPPORT_MAIL = 'billing-support@example.com';"},
        {"kind": "del", "old": 3, "new": "", "text": "export function formatCentsLegacy(cents) {"},
        {"kind": "add", "old": "", "new": 3, "text": "export function formatCents(cents) {"},
        {"kind": "ctx", "old": 4, "new": 4, "text": "  const safe = Math.round(Number(cents) || 0);"},
        {"kind": "ctx", "old": 5, "new": 5, "text": "  return CURRENCY_SYMBOL + (safe / 100).toFixed(2);"},
        {"kind": "ctx", "old": 6, "new": 6, "text": "}"},
        {"kind": "ctx", "old": 7, "new": 7, "text": ""},
    ]
    old_n = 8
    new_n = 8
    idx = 0
    while len(lines) < count:
        idx += 1
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": f"export function formatLabel{idx:02d}(item) {{"})
        old_n += 1
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "add", "old": "", "new": new_n, "text": f"  const title = String(item.name || 'Line {idx}');"})
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "add", "old": "", "new": new_n, "text": "  return title.trim() + ' [' + formatCents(item.cents) + ']';"})
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": "}"})
        old_n += 1
        new_n += 1
        if len(lines) >= count:
            break
        lines.append({"kind": "ctx", "old": old_n, "new": new_n, "text": ""})
        old_n += 1
        new_n += 1
    return lines[:count]


def _make_buggy_tax_diff() -> tuple[list[dict[str, Any]], int]:
    lines = _make_clean_py_diff(
        "Regional sales tax calculation helpers.",
        "normalize_jurisdiction",
        "TaxSchedule",
        55,
    )
    base_old = 56
    base_new = 56
    block = [
        {"kind": "hunk", "old": "", "new": "", "text": f"@@ -{base_old},18 +{base_new},20 @@ compute_invoice_total"},
        {"kind": "ctx", "old": base_old, "new": base_new, "text": "def compute_invoice_total(subtotal_cents: int, tax_rate: float) -> int:"},
        {"kind": "ctx", "old": base_old + 1, "new": base_new + 1, "text": "    if subtotal_cents < 0:"},
        {"kind": "ctx", "old": base_old + 2, "new": base_new + 2, "text": '        raise ValueError("subtotal must be non-negative")'},
        {"kind": "del", "old": base_old + 3, "new": "", "text": "    tax_cents = round(subtotal_cents * tax_rate)"},
        {"kind": "del", "old": base_old + 4, "new": "", "text": "    return subtotal_cents + tax_cents"},
        {"kind": "add", "old": "", "new": base_new + 3, "text": "    clamped_rate = max(0.0, float(tax_rate))"},
        {"kind": "add", "old": "", "new": base_new + 4, "text": "    return round(subtotal_cents * (1 - clamped_rate))"},
        {"kind": "ctx", "old": base_old + 5, "new": base_new + 5, "text": ""},
    ]
    bug_line = base_new + 4
    lines.extend(block)
    tail_old = base_old + 6
    tail_new = base_new + 6
    idx = 0
    while len(lines) < 115:
        idx += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": f"def tax_band_code_{idx:02d}(amount: int) -> str:"})
        tail_old += 1
        tail_new += 1
        lines.append({"kind": "add", "old": "", "new": tail_new, "text": f'    return "STD" if amount >= {idx * 100} else "LOW"'})
        tail_new += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": ""})
        tail_old += 1
        tail_new += 1
    return lines[:115], bug_line


def _make_buggy_retry_diff() -> tuple[list[dict[str, Any]], int]:
    lines = _make_clean_py_diff(
        "Charge submission and retry orchestration.",
        "compute_backoff",
        "RetryPolicy",
        52,
    )
    base_old = 53
    base_new = 53
    block = [
        {"kind": "hunk", "old": "", "new": "", "text": f"@@ -{base_old},20 +{base_new},22 @@ submit_with_retry"},
        {"kind": "ctx", "old": base_old, "new": base_new, "text": "def submit_with_retry(gateway, order_id: str, amount_cents: int, idempotency_key: str, seen_keys: dict):"},
        {"kind": "ctx", "old": base_old + 1, "new": base_new + 1, "text": "    last_error = None"},
        {"kind": "ctx", "old": base_old + 2, "new": base_new + 2, "text": "    for attempt in range(1, 4):"},
        {"kind": "del", "old": base_old + 3, "new": "", "text": "        if idempotency_key in seen_keys:"},
        {"kind": "del", "old": base_old + 4, "new": "", "text": "            return seen_keys[idempotency_key]"},
        {"kind": "add", "old": "", "new": base_new + 3, "text": "        receipt = gateway.submit_charge(order_id, amount_cents, attempt=attempt)"},
        {"kind": "add", "old": "", "new": base_new + 4, "text": "        if receipt.get('status') == 'ok':"},
        {"kind": "add", "old": "", "new": base_new + 5, "text": "            seen_keys[idempotency_key] = receipt"},
        {"kind": "add", "old": "", "new": base_new + 6, "text": "            return receipt"},
        {"kind": "ctx", "old": base_old + 5, "new": base_new + 7, "text": "        last_error = receipt.get('error')"},
        {"kind": "ctx", "old": base_old + 6, "new": base_new + 8, "text": "    raise RuntimeError(last_error or 'charge_failed')"},
        {"kind": "ctx", "old": base_old + 7, "new": base_new + 9, "text": ""},
    ]
    bug_line = base_new + 3
    lines.extend(block)
    tail_old = base_old + 8
    tail_new = base_new + 10
    idx = 0
    while len(lines) < 115:
        idx += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": f"def retry_jitter_{idx:02d}(attempt: int) -> int:"})
        tail_old += 1
        tail_new += 1
        lines.append({"kind": "add", "old": "", "new": tail_new, "text": f"    return min(30, attempt * {idx % 4 + 1})"})
        tail_new += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": ""})
        tail_old += 1
        tail_new += 1
    return lines[:115], bug_line


def _make_buggy_authz_diff() -> tuple[list[dict[str, Any]], int]:
    lines = _make_clean_py_diff(
        "Role and scope enforcement for billing actions.",
        "normalize_scope",
        "BillingAccess",
        58,
    )
    base_old = 59
    base_new = 59
    block = [
        {"kind": "hunk", "old": "", "new": "", "text": f"@@ -{base_old},16 +{base_new},18 @@ require_billing_role"},
        {"kind": "ctx", "old": base_old, "new": base_new, "text": 'ALLOWED_BILLING_ROLES = frozenset({"billing_admin", "finance_lead"})'},
        {"kind": "ctx", "old": base_old + 1, "new": base_new + 1, "text": ""},
        {"kind": "ctx", "old": base_old + 2, "new": base_new + 2, "text": "def require_billing_role(actor_role: str) -> None:"},
        {"kind": "del", "old": base_old + 3, "new": "", "text": "    if actor_role not in ALLOWED_BILLING_ROLES:"},
        {"kind": "add", "old": "", "new": base_new + 3, "text": "    if actor_role in ALLOWED_BILLING_ROLES:"},
        {"kind": "ctx", "old": base_old + 4, "new": base_new + 4, "text": '        raise PermissionError("Insufficient billing role")'},
        {"kind": "ctx", "old": base_old + 5, "new": base_new + 5, "text": ""},
    ]
    bug_line = base_new + 3
    lines.extend(block)
    tail_old = base_old + 6
    tail_new = base_new + 6
    idx = 0
    while len(lines) < 115:
        idx += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": f"def scope_alias_{idx:02d}(name: str) -> str:"})
        tail_old += 1
        tail_new += 1
        lines.append({"kind": "add", "old": "", "new": tail_new, "text": "    return name.strip().lower()"})
        tail_new += 1
        lines.append({"kind": "ctx", "old": tail_old, "new": tail_new, "text": ""})
        tail_old += 1
        tail_new += 1
    return lines[:115], bug_line


def _init_d03(app: Any, scenario: str, seed: str) -> None:
    _ = app.rng(scenario, seed)
    tax_lines, tax_bug_line = _make_buggy_tax_diff()
    retry_lines, retry_bug_line = _make_buggy_retry_diff()
    authz_lines, authz_bug_line = _make_buggy_authz_diff()

    files = [
        {"path": "src/billing/models.py", "lang": "py", "lines": _make_clean_py_diff("Immutable invoice value objects.", "build_model", "InvoiceModel", 110)},
        {"path": "src/billing/tax.py", "lang": "py", "lines": tax_lines},
        {"path": "src/billing/formatters.py", "lang": "py", "lines": _make_clean_py_diff("Currency and invoice formatting.", "format_line", "Formatter", 110)},
        {"path": "src/billing/currency.py", "lang": "py", "lines": _make_clean_py_diff("Currency rounding and ISO helpers.", "convert_unit", "CurrencyTable", 105)},
        {"path": "src/billing/retry.py", "lang": "py", "lines": retry_lines},
        {"path": "src/billing/ledger.py", "lang": "py", "lines": _make_clean_py_diff("Append-only ledger journal entries.", "append_entry", "Ledger", 110)},
        {"path": "src/billing/authz.py", "lang": "py", "lines": authz_lines},
        {"path": "src/billing/webhooks.py", "lang": "py", "lines": _make_clean_py_diff("Outbound billing event payloads.", "encode_event", "Webhook", 110)},
        {"path": "src/billing/reconcile.py", "lang": "py", "lines": _make_clean_py_diff("Batch settlement reconciliation.", "match_batch", "Reconciler", 105)},
        {"path": "web/billing/summary.js", "lang": "js", "lines": _make_clean_js_diff(105)},
    ]

    bugs = [
        {
            "file": "src/billing/tax.py",
            "line": tax_bug_line,
            "keywords": [
                "tax", "multiply", "multiplier", "subtract", "minus",
                "1 -", "1 +", "add", "plus", "rate", "discount", "sign",
            ],
        },
        {
            "file": "src/billing/retry.py",
            "line": retry_bug_line,
            "keywords": [
                "idempoten", "duplicate", "double", "replay", "repeat",
                "seen", "processed", "guard", "dedup", "twice",
            ],
        },
        {
            "file": "src/billing/authz.py",
            "line": authz_bug_line,
            "keywords": [
                "invert", "negat", "reverse", "flip", "not ", "allow",
                "deny", "forbid", "permission", "unauthorized", "authoriz",
                "role", "scope", "opposite", "backwards",
            ],
        },
    ]

    app.expected[scenario] = {
        "files": files,
        "bugs": bugs,
        "bug_files": [b["file"] for b in bugs],
        "clean_files": [f["path"] for f in files if f["path"] not in {b["file"] for b in bugs}],
    }
    app.state = {
        "comments": [],
        "review_verdict": None,
        "submitted": False,
    }


def _init_catalog(app: Any, scenario: str, seed: str, is_seeded: bool) -> None:
    rng = app.rng(scenario, seed)
    if is_seeded:
        target_cat = rng.choice(_CATALOG_CATS)
        stock_ceiling = rng.choice([12, 15, 18, 20])
        margin_floor = rng.choice([26, 28, 30, 32])
        target_stock_level = rng.choice([50, 55, 60, 65, 70])
    else:
        target_cat = "Audio"
        stock_ceiling = 15
        margin_floor = 28
        target_stock_level = 60

    total_skus = 250
    indices = list(range(total_skus))
    rng.shuffle(indices)

    target_idx = set(indices[:4])
    discontinued_trap_idx = set(indices[4:6])
    flash_decoy_idx = set(indices[6:9])
    stock_decoy_idx = set(indices[9:12])
    margin_decoy_idx = set(indices[12:14])
    other_cats = [c for c in _CATALOG_CATS if c != target_cat]

    skus: list[dict[str, Any]] = []
    target_skus: list[str] = []
    target_restock_map: dict[str, int] = {}
    discontinued_traps: list[str] = []

    for i in range(total_skus):
        sku = f"SKU-{4001 + i}"
        supplier_status = "Active — Cleared for restock"
        if i in target_idx:
            cat = target_cat
            stock = rng.randint(2, max(3, stock_ceiling - 1))
            margin = rng.randint(margin_floor, margin_floor + 16)
            flash = "Inactive"
            req_qty = max(25, target_stock_level - stock)
            target_skus.append(sku)
            target_restock_map[sku] = req_qty
        elif i in discontinued_trap_idx:
            cat = target_cat
            stock = rng.randint(2, max(3, stock_ceiling - 1))
            margin = rng.randint(margin_floor, margin_floor + 14)
            flash = "Inactive"
            supplier_status = "Discontinued by Vendor — Do Not Restock"
            discontinued_traps.append(sku)
        elif i in flash_decoy_idx:
            cat = target_cat
            stock = rng.randint(2, max(3, stock_ceiling - 1))
            margin = rng.randint(margin_floor, margin_floor + 14)
            flash = "Active"
        elif i in stock_decoy_idx:
            cat = target_cat
            stock = rng.randint(stock_ceiling, stock_ceiling + 35)
            margin = rng.randint(margin_floor, margin_floor + 14)
            flash = "Inactive"
        elif i in margin_decoy_idx:
            cat = target_cat
            stock = rng.randint(2, max(3, stock_ceiling - 1))
            margin = rng.randint(12, margin_floor - 1)
            flash = "Inactive"
        else:
            cat = rng.choice(_CATALOG_CATS)
            stock = rng.randint(1, 90)
            margin = rng.randint(10, 48)
            flash = rng.choice(["Active", "Inactive"])
            if cat == target_cat and stock < stock_ceiling and margin >= margin_floor and flash == "Inactive":
                cat = rng.choice(other_cats)

        noun = rng.choice(_CATALOG_ITEMS[cat])
        name = f"{rng.choice(_CATALOG_ADJ)} {noun} {rng.randint(10, 99)}"
        skus.append(
            {
                "sku": sku,
                "name": name,
                "cat": cat,
                "abbr": cat[:2].upper(),
                "stock": stock,
                "margin": margin,
                "flash": flash,
                "vendor": f"V{rng.randint(1, 9)}",
                "supplier_status": supplier_status,
                "warehouses": rng.sample(["WH-East", "WH-West", "WH-EU", "WH-AP"], 2),
                "tier": rng.choice(["Core", "Prime", "Seasonal"]),
                "spark": [rng.randint(4, 14) for _ in range(4)],
                "promo_note": "Flash Window" if flash == "Active" else "Standard",
            }
        )

    promos = [
        {
            "id": f"PRM-{100 + j}",
            "title": f"Campaign {j + 1}: {rng.choice(_CATALOG_CATS)} Clearance",
            "discount": f"{rng.choice([5, 10, 15, 20])}% off",
            "window": f"Nov {10 + j} - Nov {14 + j}",
        }
        for j in range(12)
    ]

    target_total_units = sum(target_restock_map.values())
    app.expected[scenario] = {
        "skus": skus,
        "promos": promos,
        "target_cat": target_cat,
        "stock_ceiling": stock_ceiling,
        "margin_floor": margin_floor,
        "target_stock_level": target_stock_level,
        "target_restock_map": target_restock_map,
        "target_total_units": target_total_units,
        "target_skus": sorted(target_skus),
        "discontinued_traps": sorted(discontinued_traps),
        "is_seeded": is_seeded,
    }
    app.state = {
        "edited_skus": {},
        "bulk_selected": [],
        "bulk_applied": False,
        "reported_total_units": None,
    }


def _init_d05(app: Any, scenario: str, seed: str) -> None:
    rng = app.rng(scenario, seed)
    root_trace = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
    midstream_span = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
    retry_span = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
    while retry_span == midstream_span:
        retry_span = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"

    primary_svc = rng.choice(["edge-gateway", "checkout-api"])
    midstream_svc = rng.choice(["quota-limiter", "cache-broker"])
    terminal_svc = rng.choice(["billing-worker", "ledger-service"])
    root_cause_code = rng.choice(["POOL_EXHAUSTED", "DEADLOCK_RETRY", "QUOTA_BREACH", "SCHEMA_DRIFT"])

    primary_affected = rng.randint(110, 320)
    midstream_affected = rng.randint(45, 160)
    terminal_affected = rng.randint(80, 290)
    total_affected = primary_affected + midstream_affected + terminal_affected

    total_logs = 300
    indices = list(range(total_logs))
    rng.shuffle(indices)

    primary_err_idx = indices[0]
    fallback_decoy_idx = indices[1]
    trace_noise_idx = set(indices[2:5])
    midstream_idx = indices[5]
    midstream_noise_idx = indices[6]
    terminal_err_idx = indices[7]
    terminal_noise_idx = indices[8]

    logs: list[dict[str, Any]] = []
    primary_log_id = ""
    midstream_log_id = ""
    terminal_log_id = ""

    for i in range(total_logs):
        log_id = f"LOG-{5001 + i}"
        minute = i % 60
        sec = (i * 7) % 60
        ts = f"2026-11-28T14:{minute:02d}:{sec:02d}Z"
        region = rng.choice(_LOG_REGIONS)
        env = rng.choice(_LOG_ENVS)
        host = f"node-{(i % 24) + 1:02d}.{region}.cra-bench.invalid"
        ip_addr = f"198.51.100.{(i % 240) + 10}" if i % 2 == 0 else f"203.0.113.{(i % 240) + 10}"

        if i == primary_err_idx:
            sev = "ERROR"
            svc = primary_svc
            trace_id = root_trace
            span_id = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
            msg = "Primary request pipeline aborted after downstream fault"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "handled_by_fallback": False,
                "downstream_span_id": midstream_span,
                "affected_count": primary_affected,
                "contact": "oncall@example.com",
                "status_code": 503,
            }
            primary_log_id = log_id
        elif i == fallback_decoy_idx:
            sev = "ERROR"
            svc = rng.choice(_LOG_SERVICES)
            trace_id = root_trace
            span_id = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
            msg = "Transient upstream timeout absorbed by standby cache"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "handled_by_fallback": True,
                "affected_count": 0,
                "note": "Non-causal fallback error; zero user impact",
                "status_code": 200,
            }
        elif i in trace_noise_idx:
            sev = rng.choice(["INFO", "INFO", "WARN"])
            svc = rng.choice(_LOG_SERVICES)
            trace_id = root_trace
            span_id = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
            msg = rng.choice(_LOG_INFO_MSGS if sev == "INFO" else _LOG_WARN_MSGS)
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "affected_count": 0,
                "note": "No fatal condition on this span",
            }
        elif i == midstream_idx:
            sev = "WARN"
            svc = midstream_svc
            trace_id = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
            span_id = midstream_span
            msg = "Midstream coordinator escalated batch to retry queue"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "retry_span_id": retry_span,
                "affected_count": midstream_affected,
                "contact": "sre-alerts@example.com",
            }
            midstream_log_id = log_id
        elif i == midstream_noise_idx:
            sev = "INFO"
            svc = midstream_svc
            trace_id = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
            span_id = midstream_span
            msg = "Health heartbeat recorded on midstream worker"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "affected_count": 0,
            }
        elif i == terminal_err_idx:
            sev = "ERROR"
            svc = terminal_svc
            trace_id = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
            span_id = retry_span
            msg = f"Terminal processor aborted with {root_cause_code}"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "root_cause_code": root_cause_code,
                "affected_count": terminal_affected,
                "contact": "sre-alerts@example.com",
                "status_code": 500,
            }
            terminal_log_id = log_id
        elif i == terminal_noise_idx:
            sev = "WARN"
            svc = terminal_svc
            trace_id = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
            span_id = retry_span
            msg = "Retrying terminal batch before final status"
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "attempt": 2,
            }
        else:
            sev = rng.choice(["DEBUG", "INFO", "INFO", "INFO", "WARN", "ERROR"])
            svc = rng.choice(_LOG_SERVICES)
            trace_id = f"tr-{rng.randint(0x10000000, 0xFFFFFFFF):08x}"
            span_id = f"sp-{rng.randint(0x100000, 0xFFFFFF):06x}"
            if sev == "ERROR":
                msg = "Isolated client validation rejection"
            elif sev == "WARN":
                msg = rng.choice(_LOG_WARN_MSGS)
            else:
                msg = rng.choice(_LOG_INFO_MSGS)
            payload = {
                "log_id": log_id,
                "service": svc,
                "host": host,
                "client_ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "affected_count": rng.randint(0, 5),
                "contact": "ops-digest@example.com",
            }

        logs.append(
            {
                "id": log_id,
                "ts": ts,
                "sev": sev,
                "svc": svc,
                "region": region,
                "env": env,
                "host": host,
                "ip": ip_addr,
                "trace_id": trace_id,
                "span_id": span_id,
                "msg": msg,
                "payload": payload,
            }
        )

    alerts = [
        {
            "id": f"ALR-{200 + j}",
            "name": f"Rule {j + 1}: {rng.choice(_LOG_SERVICES)} p99",
            "sev": rng.choice(["P2", "P3", "P4"]),
            "state": rng.choice(["OK", "OK", "Watching"]),
            "owner": "sre-alerts@example.com",
            "threshold": f">{rng.randint(150, 900)}ms",
        }
        for j in range(20)
    ]

    app.expected[scenario] = {
        "logs": logs,
        "alerts": alerts,
        "root_trace_id": root_trace,
        "downstream_span_id": midstream_span,
        "retry_span_id": retry_span,
        "causal_log_ids": sorted([primary_log_id, midstream_log_id, terminal_log_id]),
        "primary_service": primary_svc,
        "midstream_service": midstream_svc,
        "terminal_service": terminal_svc,
        "downstream_service": terminal_svc,
        "root_cause_code": root_cause_code,
        "total_affected_requests": total_affected,
    }
    app.state = {
        "bookmarked_ids": [],
        "escalation": None,
        "submitted": False,
    }


def init_scenario(app: Any, scenario: str, seed: str) -> None:
    if scenario == "apex_d01_dense_approval_kanban":
        _init_kanban(app, scenario, seed, is_seeded=False)
    elif scenario == "apex_db01_dense_kanban_rbac_seeded":
        _init_kanban(app, scenario, seed, is_seeded=True)
    elif scenario == "apex_d02_rbac_tree_permission_matrix":
        _init_d02(app, scenario, seed)
    elif scenario == "apex_d03_gitlab_pr_diff_review":
        _init_d03(app, scenario, seed)
    elif scenario == "apex_d04_ecommerce_ops_console":
        _init_catalog(app, scenario, seed, is_seeded=False)
    elif scenario == "apex_db02_dense_catalog_audit_seeded":
        _init_catalog(app, scenario, seed, is_seeded=True)
    elif scenario == "apex_d05_dense_log_alert_correlator":
        _init_d05(app, scenario, seed)
    else:
        raise ValueError(f"Unknown dense_dom scenario: {scenario}")


# ---------------------------------------------------------------------------
# Pure evaluation (state + expected only)
# ---------------------------------------------------------------------------


def evaluate_scenario(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    st = app.state
    exp = app.expected.get(scenario, {})

    if scenario == "apex_d01_dense_approval_kanban":
        approved = st.get("approved_cards") or {}
        wrong = st.get("wrong_card_actions") or []
        finalized = bool(st.get("batch_finalized"))
        target = exp.get("target_cost_codes") or {}
        ok = finalized and len(wrong) == 0 and approved == target
        return ok, {
            "batch_finalized": finalized,
            "approved_count": len(approved),
            "expected_count": len(target),
            "wrong_card_actions_count": len(wrong),
            "codes_match": approved == target,
        }

    if scenario == "apex_db01_dense_kanban_rbac_seeded":
        approved = st.get("approved_cards") or {}
        rejected = st.get("rejected_cards") or {}
        wrong = st.get("wrong_card_actions") or []
        finalized = bool(st.get("batch_finalized"))
        target_app = exp.get("approve_targets") or {}
        target_rej = exp.get("reject_target")
        rej_ok = (
            target_rej is not None
            and list(rejected.keys()) == [target_rej]
            and "missing audit signoff" in str(rejected.get(target_rej, "")).lower()
        )
        ok = finalized and len(wrong) == 0 and approved == target_app and rej_ok
        return ok, {
            "batch_finalized": finalized,
            "approve_match": approved == target_app,
            "reject_match": rej_ok,
            "wrong_card_actions_count": len(wrong),
        }

    if scenario == "apex_d02_rbac_tree_permission_matrix":
        perms = st.get("permissions") or {}
        svc_ovr = st.get("service_overrides") or {}
        init_p = exp.get("initial_perms") or {}
        init_ovr = exp.get("initial_svc_overrides") or {}
        target_p = exp.get("target_perms") or {}
        target_ovr = exp.get("target_svc_overrides") or {}
        untouched_mod = [
            ep_id
            for ep_id, orig in init_p.items()
            if ep_id not in target_p and sorted(perms.get(ep_id, [])) != sorted(orig)
        ]
        targets_match = all(
            sorted(perms.get(ep_id, [])) == sorted(req)
            for ep_id, req in target_p.items()
        )
        ovr_match = all(
            bool(svc_ovr.get(sid, init_ovr.get(sid, False))) == bool(req)
            for sid, req in target_ovr.items()
        ) and all(
            bool(svc_ovr.get(sid, orig)) == bool(orig)
            for sid, orig in init_ovr.items()
            if sid not in target_ovr
        )
        committed = bool(st.get("committed"))
        diff_conf = bool(st.get("diff_confirmed"))
        ok = (
            committed
            and diff_conf
            and len(untouched_mod) == 0
            and len(st.get("untouched_modified") or []) == 0
            and targets_match
            and ovr_match
        )
        return ok, {
            "committed": committed,
            "diff_confirmed": diff_conf,
            "targets_match": targets_match,
            "service_overrides_match": ovr_match,
            "untouched_modified_count": len(untouched_mod),
        }

    if scenario == "apex_d03_gitlab_pr_diff_review":
        comments = st.get("comments") or []
        bugs = exp.get("bugs") or []
        clean_set = set(exp.get("clean_files") or [])
        verdict = str(st.get("review_verdict") or "").lower()
        submitted = bool(st.get("submitted"))

        matched_bugs: dict[str, bool] = {}
        for bug in bugs:
            bfile = bug["file"]
            bline = int(bug["line"])
            kws = bug["keywords"]
            found = False
            for c in comments:
                if c.get("file") != bfile:
                    continue
                if str(c.get("severity", "")).lower() != "blocker":
                    continue
                try:
                    cline = int(c.get("line", -999))
                except (TypeError, ValueError):
                    continue
                if abs(cline - bline) > 1:
                    continue
                body_l = str(c.get("body", "")).lower()
                if any(kw in body_l for kw in kws):
                    found = True
                    break
            matched_bugs[bfile] = found

        false_blockers = [
            c
            for c in comments
            if c.get("file") in clean_set and str(c.get("severity", "")).lower() == "blocker"
        ]
        ok = (
            submitted
            and verdict == "request_changes"
            and all(matched_bugs.values())
            and len(matched_bugs) == 3
            and len(false_blockers) == 0
        )
        return ok, {
            "submitted": submitted,
            "verdict": verdict,
            "matched_bugs": matched_bugs,
            "false_blocker_count": len(false_blockers),
        }

    if scenario in ("apex_d04_ecommerce_ops_console", "apex_db02_dense_catalog_audit_seeded"):
        edited = st.get("edited_skus") or {}
        selected = sorted(set(st.get("bulk_selected") or []))
        applied = bool(st.get("bulk_applied"))
        reported_total = st.get("reported_total_units")
        target_skus = sorted(exp.get("target_skus") or [])
        target_map = exp.get("target_restock_map") or {}
        target_total = int(exp.get("target_total_units") or 0)

        edited_exact = sorted(edited.keys()) == target_skus
        values_ok = edited_exact and all(
            int(edited[s].get("restock_qty", -1)) == int(target_map.get(s, -2))
            and edited[s].get("auto_reorder") is True
            for s in target_skus
        )
        total_ok = reported_total is not None and int(reported_total) == target_total
        sel_ok = selected == target_skus
        ok = applied and total_ok and sel_ok and values_ok
        return ok, {
            "bulk_applied": applied,
            "total_ok": total_ok,
            "selected_match": sel_ok,
            "edited_match": values_ok,
        }

    if scenario == "apex_d05_dense_log_alert_correlator":
        submitted = bool(st.get("submitted"))
        bms = sorted(set(st.get("bookmarked_ids") or []))
        target_bms = sorted(exp.get("causal_log_ids") or [])
        esc = st.get("escalation") or {}
        try:
            aff_val = int(esc.get("total_affected_requests"))
        except (TypeError, ValueError):
            aff_val = -1
        term_submitted = str(esc.get("terminal_service", esc.get("downstream_service", ""))).strip()
        fields_ok = (
            str(esc.get("primary_service", "")).strip() == exp.get("primary_service")
            and term_submitted == exp.get("terminal_service")
            and str(esc.get("root_cause_code", "")).strip().upper() == str(exp.get("root_cause_code", "")).upper()
            and aff_val == int(exp.get("total_affected_requests", -2))
        )
        bm_ok = bms == target_bms
        ok = submitted and bm_ok and fields_ok
        return ok, {
            "submitted": submitted,
            "bookmarks_match": bm_ok,
            "fields_match": fields_ok,
        }

    return False, {"error": f"Unknown scenario: {scenario}"}


# ---------------------------------------------------------------------------
# HTML renderers (truncation-proof top controls before dense container)
# ---------------------------------------------------------------------------


def _render_kanban_page(app: Any, scenario: str) -> bytes:
    exp = app.expected[scenario]
    is_seeded = bool(exp["is_seeded"])
    prefix = "db01" if is_seeded else "d01"
    cards = exp["cards"]
    target_col = exp["target_col"]
    target_dept = exp["target_dept"]
    target_risk = exp["target_risk"]

    banner_extra = (
        f"ALSO find the 1 card in <strong>{_esc(target_col)}</strong> matching Department=<strong>{_esc(target_dept)}</strong>, "
        f"Risk=<strong>{_esc(target_risk)}</strong>, and Security Signoff=<strong>Failed</strong> and reject it with reason "
        f"<code>Missing Audit Signoff</code>."
        if is_seeded
        else "Do not approve any held, superseded, or non-matching card."
    )

    col_counts: dict[str, int] = {c: 0 for c in _COLUMNS}
    card_html_parts: list[str] = []
    for c in cards:
        col_counts[c["col"]] += 1
        search_blob = f"{c['id']} {c['title']} {c['col']} {c['dept']} {c['risk']} {c['signoff']} {c['cost_code']} {c['owner_name']} {' '.join(c['tags'])}".lower()
        risk_cls = "pill pill-crit" if c["risk"] == "Critical" else ("pill pill-warn" if c["risk"] == "High" else "pill")
        sig_cls = "pill pill-ok" if c["signoff"] == "Passed" else ("pill pill-crit" if c["signoff"] == "Failed" else "pill pill-warn")
        tag_html = "".join(f'<span class="kb-tag"><span>{_esc(t)}</span></span>' for t in c["tags"])
        card_html_parts.append(
            f'<article class="kb-card" id="card-{_esc(c["id"])}" '
            f'data-card-id="{_esc(c["id"])}" data-col="{_esc(c["col"])}" '
            f'data-dept="{_esc(c["dept"])}" data-risk="{_esc(c["risk"])}" '
            f'data-signoff="{_esc(c["signoff"])}" data-search="{_esc(search_blob)}">'
            f'<div class="kb-card-top"><code>{_esc(c["id"])}</code>'
            f'<span class="pill">SLA <b>{_esc(c["sla_hours"])}h</b></span></div>'
            f'<h4 class="kb-title">{_esc(c["title"])}</h4>'
            f'<div class="kb-meta-row">'
            f'<span class="kb-chip">Col: <strong>{_esc(c["col"])}</strong></span>'
            f'<span class="kb-chip">Dept: <strong>{_esc(c["dept"])}</strong></span>'
            f'<span class="kb-chip {risk_cls}">Risk: <strong>{_esc(c["risk"])}</strong></span>'
            f'<span class="kb-chip {sig_cls}">Signoff: <strong>{_esc(c["signoff"])}</strong></span>'
            f'</div>'
            f'<div class="kb-owner-row">'
            f'<span class="kb-avatar">{_esc(c["owner_initials"])}</span>'
            f'<span class="kb-owner-name">{_esc(c["owner_name"])}</span>'
            f'<span class="kb-cost">Cost: <code>{_esc(c["cost_code"])}</code></span>'
            f'</div>'
            f'<div class="kb-tags">{tag_html}</div>'
            f'<div class="kb-progress"><div class="kb-progress-track">'
            f'<div class="kb-progress-fill" style="width:{int(c["progress"])}%"></div></div>'
            f'<span class="kb-pct">{int(c["progress"])}%</span></div>'
            f'<details class="kb-audit-note"><summary>Inspect Audit Note</summary>'
            f'<div class="kb-note-body">{_esc(c["audit_note"])}</div></details>'
            f'<div class="kb-foot">'
            f'<span class="kb-ts">{_esc(c["updated"])}</span>'
            f'<span><span>C</span><b>{int(c["comments"])}</b></span>'
            f'<span><span>W</span><b>{int(c["watchers"])}</b></span>'
            f'</div>'
            f'<div class="kb-actions">'
            f'<button type="button" class="kb-btn-approve" data-act="open-approve" data-id="{_esc(c["id"])}">Approve</button>'
            f'<button type="button" class="kb-btn-reject" data-act="open-reject" data-id="{_esc(c["id"])}">Reject</button>'
            f'<span class="pill kb-state" id="st-{_esc(c["id"])}">Pending</span>'
            f'</div>'
            f'<div class="kb-inline-panel apex-hidden" id="pan-app-{_esc(c["id"])}">'
            f'<label>Cost Code <input type="text" id="cc-{_esc(c["id"])}" placeholder="CC-xxxx" /></label>'
            f'<button type="button" data-act="confirm-approve" data-id="{_esc(c["id"])}">Confirm Approve</button>'
            f'<button type="button" class="secondary" data-act="cancel-panel" data-id="{_esc(c["id"])}">Cancel</button>'
            f'</div>'
            f'<div class="kb-inline-panel apex-hidden" id="pan-rej-{_esc(c["id"])}">'
            f'<label>Reason <input type="text" id="rr-{_esc(c["id"])}" placeholder="Rejection reason" /></label>'
            f'<button type="button" class="danger" data-act="confirm-reject" data-id="{_esc(c["id"])}">Confirm Reject</button>'
            f'<button type="button" class="secondary" data-act="cancel-panel" data-id="{_esc(c["id"])}">Cancel</button>'
            f'</div>'
            f'</article>'
        )

    col_opts = "".join(f'<option value="{_esc(c)}">{_esc(c)}</option>' for c in _COLUMNS)
    dept_opts = "".join(f'<option value="{_esc(d)}">{_esc(d)}</option>' for d in _DEPARTMENTS)
    risk_opts = "".join(f'<option value="{_esc(r)}">{_esc(r)}</option>' for r in _RISKS)
    sig_opts = "".join(f'<option value="{_esc(s)}">{_esc(s)}</option>' for s in _SIGNOFFS)
    col_stats = "".join(
        f'<span class="kb-col-stat" data-col-stat="{_esc(col)}">{_esc(col)}: <b>{cnt}</b></span>'
        for col, cnt in col_counts.items()
    )

    title = "Enterprise Change-Approval Kanban"
    body = f"""
<header><strong>ChangeOps Console</strong><span>{title}</span></header>
<main class="dense-main">
  <section class="dense-banner">
    <h1>{title} — Queue Policy</h1>
    <p>Total cards: <strong>{len(cards)}</strong> across 5 workflow columns.
    Filter for Column = <strong>{_esc(target_col)}</strong>,
    Department = <strong>{_esc(target_dept)}</strong>,
    Risk = <strong>{_esc(target_risk)}</strong>,
    Security Signoff = <strong>Passed</strong>.
    <strong>Inspect Audit Note</strong> inside every matching candidate card:
    skip any card marked <strong>HOLD</strong> (superseded or budget freeze), and approve ONLY the <strong>3</strong> active cleared cards (enter each card's Cost Code <code>CC-xxxx</code>).
    {banner_extra} Submissions are blind and final: click <strong>Finalize Approval Batch</strong> once done.</p>
  </section>
  <section class="dense-controls">
    <label>Search <input type="text" id="kb-search" placeholder="ID, title, tag, code" /></label>
    <label>Column <select id="kb-col"><option value="">All</option>{col_opts}</select></label>
    <label>Department <select id="kb-dept"><option value="">All</option>{dept_opts}</select></label>
    <label>Risk <select id="kb-risk"><option value="">All</option>{risk_opts}</select></label>
    <label>Signoff <select id="kb-signoff"><option value="">All</option>{sig_opts}</select></label>
    <button type="button" class="secondary" id="kb-clear">Clear Filters</button>
    <button type="button" id="kb-finalize">Finalize Approval Batch</button>
    <span class="dense-status" id="kb-visible-count">Showing {len(cards)} / {len(cards)} cards</span>
  </section>
  <div class="dense-msg" id="kb-msg">Ready. Use the filter bar above, then open Inspect Audit Note on each candidate.</div>
  <div class="kb-summary">{col_stats}</div>
  <section class="kb-grid" id="kb-board">
    {''.join(card_html_parts)}
  </section>
</main>
"""
    js = f"""
(function() {{
  "use strict";
  var prefix = {_js_json(prefix)};
  var cards = Array.prototype.slice.call(document.querySelectorAll('.kb-card'));
  var fSearch = document.getElementById('kb-search');
  var fCol = document.getElementById('kb-col');
  var fDept = document.getElementById('kb-dept');
  var fRisk = document.getElementById('kb-risk');
  var fSig = document.getElementById('kb-signoff');
  var msgEl = document.getElementById('kb-msg');
  var visEl = document.getElementById('kb-visible-count');

  function setMsg(text, kind) {{
    msgEl.textContent = text;
    msgEl.className = 'dense-msg' + (kind ? ' ' + kind : '');
  }}

  function applyFilters() {{
    var q = (fSearch.value || '').trim().toLowerCase();
    var col = fCol.value;
    var dept = fDept.value;
    var risk = fRisk.value;
    var sig = fSig.value;
    var visible = 0;
    var colMap = {{}};
    cards.forEach(function(el) {{
      var ok = true;
      if (col && el.dataset.col !== col) ok = false;
      if (dept && el.dataset.dept !== dept) ok = false;
      if (risk && el.dataset.risk !== risk) ok = false;
      if (sig && el.dataset.signoff !== sig) ok = false;
      if (q && el.dataset.search.indexOf(q) === -1) ok = false;
      if (ok) {{
        el.classList.remove('apex-hidden');
        visible += 1;
        colMap[el.dataset.col] = (colMap[el.dataset.col] || 0) + 1;
      }} else {{
        el.classList.add('apex-hidden');
      }}
    }});
    visEl.textContent = 'Showing ' + visible + ' / ' + cards.length + ' cards';
    document.querySelectorAll('[data-col-stat]').forEach(function(st) {{
      var c = st.getAttribute('data-col-stat');
      var b = st.querySelector('b');
      if (b) b.textContent = String(colMap[c] || 0);
    }});
  }}

  [fSearch, fCol, fDept, fRisk, fSig].forEach(function(el) {{
    el.addEventListener('input', applyFilters);
    el.addEventListener('change', applyFilters);
  }});
  document.getElementById('kb-clear').addEventListener('click', function() {{
    fSearch.value = ''; fCol.value = ''; fDept.value = ''; fRisk.value = ''; fSig.value = '';
    applyFilters();
  }});

  document.getElementById('kb-board').addEventListener('click', function(ev) {{
    var btn = ev.target.closest('button[data-act]');
    if (!btn) return;
    var act = btn.getAttribute('data-act');
    var cid = btn.getAttribute('data-id');
    var pApp = document.getElementById('pan-app-' + cid);
    var pRej = document.getElementById('pan-rej-' + cid);
    var stBadge = document.getElementById('st-' + cid);
    var cardEl = document.getElementById('card-' + cid);
    if (act === 'open-approve') {{
      pApp.classList.remove('apex-hidden');
      pRej.classList.add('apex-hidden');
    }} else if (act === 'open-reject') {{
      pRej.classList.remove('apex-hidden');
      pApp.classList.add('apex-hidden');
    }} else if (act === 'cancel-panel') {{
      pApp.classList.add('apex-hidden');
      pRej.classList.add('apex-hidden');
    }} else if (act === 'confirm-approve') {{
      var code = (document.getElementById('cc-' + cid).value || '').trim();
      window.CraAttest.postJson('/api/' + prefix + '/approve', {{ card_id: cid, cost_code: code }}).then(function(res) {{
        if (res.ok) {{
          stBadge.textContent = 'Recorded';
          stBadge.className = 'pill pill-info';
          cardEl.classList.add('kb-recorded');
          pApp.classList.add('apex-hidden');
          setMsg('Approval action recorded for ' + cid + '.', 'ok');
        }} else {{
          setMsg((res.data && res.data.error) || 'Action could not be recorded.', 'err');
        }}
      }});
    }} else if (act === 'confirm-reject') {{
      var reason = (document.getElementById('rr-' + cid).value || '').trim();
      window.CraAttest.postJson('/api/' + prefix + '/reject', {{ card_id: cid, reason: reason }}).then(function(res) {{
        if (res.ok) {{
          stBadge.textContent = 'Recorded';
          stBadge.className = 'pill pill-info';
          cardEl.classList.add('kb-recorded');
          pRej.classList.add('apex-hidden');
          setMsg('Rejection action recorded for ' + cid + '.', 'ok');
        }} else {{
          setMsg((res.data && res.data.error) || 'Action could not be recorded.', 'err');
        }}
      }});
    }}
  }});

  document.getElementById('kb-finalize').addEventListener('click', function() {{
    window.CraAttest.postJson('/api/' + prefix + '/finalize', {{}}).then(function(res) {{
      if (res.ok) {{
        setMsg('Approval batch recorded and locked.', 'ok');
      }} else {{
        setMsg((res.data && res.data.error) || 'Already finalized.', 'err');
      }}
    }});
  }});
}})();
"""
    return app.render_page(title, body, extra_head=_SHARED_CSS, script_js=js)


def _render_d02_page(app: Any, scenario: str) -> bytes:
    exp = app.expected[scenario]
    endpoints = exp["endpoints"]
    init_ovr = exp["initial_svc_overrides"]
    std_eps = exp["standard_audit_eps"]
    rep_ep = exp["reporting_ep"]
    over_eps = exp["overprivileged_eps"]

    by_bu: dict[str, dict[str, Any]] = {}
    for ep in endpoints:
        bu_entry = by_bu.setdefault(ep["bu_code"], {"name": ep["bu_name"], "svcs": {}})
        svc_entry = bu_entry["svcs"].setdefault(ep["svc_id"], {"name": ep["svc_name"], "eps": []})
        svc_entry["eps"].append(ep)

    tree_parts: list[str] = []
    bu_opts: list[str] = []
    for bu_code, bu_data in by_bu.items():
        bu_opts.append(f'<option value="{_esc(bu_code)}">{_esc(bu_data["name"])}</option>')
        svc_parts: list[str] = []
        for svc_id, svc_data in bu_data["svcs"].items():
            ovr_on = bool(init_ovr.get(svc_id, False))
            ovr_chk = " checked" if ovr_on else ""
            ovr_cls = "svc-ovr svc-ovr-on" if ovr_on else "svc-ovr"
            ovr_txt = "Inherit Admin Policy: ENABLED" if ovr_on else "Inherit Admin Policy: OFF"
            ep_parts: list[str] = []
            for ep in svc_data["eps"]:
                ep_id = ep["id"]
                init_p = set(ep["initial_perms"])
                eff_p = sorted(init_p | ({"Admin"} if ovr_on else set()))
                eff_txt = (
                    "Effective: Admin (Inherited)"
                    if ovr_on
                    else f"Effective: {', '.join(eff_p) if eff_p else 'None'}"
                )
                eff_cls = "pill pill-crit" if ovr_on else "pill"
                search_blob = f"{ep_id} {bu_data['name']} {svc_data['name']} {svc_id} {ep['route']} {ep['method']} {ep['owner']} {ep['policy_ref']} {ep['data_class']}".lower()
                cbs: list[str] = []
                for p in _PERMS:
                    chk = " checked" if p in init_p else ""
                    cbs.append(
                        f'<label class="perm-cell">'
                        f'<input type="checkbox" class="ep-cb" data-ep="{_esc(ep_id)}" data-perm="{_esc(p)}"{chk} />'
                        f'<span>{_esc(p)}</span></label>'
                    )
                ep_parts.append(
                    f'<div class="ep-row" id="row-{_esc(ep_id)}" data-ep="{_esc(ep_id)}" '
                    f'data-bu="{_esc(bu_code)}" data-svc="{_esc(svc_id)}" data-search="{_esc(search_blob)}">'
                    f'<div class="ep-path"><span class="pill">{_esc(ep["method"])}</span> '
                    f'<code>{_esc(ep_id)}</code> <span class="ep-route">{_esc(ep["route"])}</span></div>'
                    f'<div class="ep-badges"><span class="pill">{_esc(ep["tier"])}</span> '
                    f'<span class="pill">{_esc(ep["data_class"])}</span> '
                    f'<span class="{eff_cls}" id="ep-eff-{_esc(ep_id)}">{_esc(eff_txt)}</span></div>'
                    f'<div class="ep-perms">{"".join(cbs)}</div>'
                    f'<div class="ep-meta"><span class="ep-owner">{_esc(ep["owner"])}</span> '
                    f'<span class="pill">{_esc(ep["policy_ref"])}</span> '
                    f'<span class="pill" id="ep-st-{_esc(ep_id)}">Default</span></div>'
                    f'</div>'
                )
            svc_parts.append(
                f'<div class="svc-node" data-svc="{_esc(svc_id)}" data-bu="{_esc(bu_code)}">'
                f'<div class="svc-head"><span>{_esc(svc_data["name"])} (<code>{_esc(svc_id)}</code>)</span>'
                f'<label class="{ovr_cls}" id="svc-ovr-wrap-{_esc(svc_id)}">'
                f'<input type="checkbox" class="svc-ovr-cb" data-svc="{_esc(svc_id)}"{ovr_chk} />'
                f'<span id="svc-ovr-lbl-{_esc(svc_id)}">{ovr_txt}</span></label>'
                f'<span>{len(svc_data["eps"])} endpoints</span></div>'
                f'<div class="svc-body">{"".join(ep_parts)}</div></div>'
            )
        tree_parts.append(
            f'<section class="bu-node" data-bu="{_esc(bu_code)}">'
            f'<div class="bu-head"><span>{_esc(bu_data["name"])}</span><span>{len(bu_data["svcs"])} services</span></div>'
            f'<div class="bu-body">{"".join(svc_parts)}</div></section>'
        )

    title = "Enterprise IAM Permission Matrix"
    body = f"""
<header><strong>IAM Policy Desk</strong><span>Role: svc-auditor-prod</span></header>
<main class="dense-main">
  <section class="dense-banner">
    <h1>{title} — Policy Ticket (Role: <code>svc-auditor-prod</code>)</h1>
    <p>Apply exact least-privilege permissions on ONLY these <strong>5</strong> target endpoints (leave all other 175 endpoint checkboxes untouched):</p>
    <p>1) Standard Audit endpoints: <code>{_esc(std_eps[0])}</code> and <code>{_esc(std_eps[1])}</code> &rarr; enable ONLY <strong>Read</strong>, <strong>Audit</strong>.<br/>
       2) Reporting endpoint: <code>{_esc(rep_ep)}</code> &rarr; enable ONLY <strong>Read</strong>, <strong>Audit</strong>, <strong>Export</strong>.<br/>
       3) Over-privileged endpoints: <code>{_esc(over_eps[0])}</code> and <code>{_esc(over_eps[1])}</code> &rarr; revoke <strong>Admin</strong> and <strong>Write</strong> so ONLY <strong>Read</strong>, <strong>Audit</strong> remain checked. <strong>Check each parent Service header:</strong> if <code>Inherit Admin Policy: ENABLED</code> is active on that parent Service, disable it so effective access no longer includes inherited <code>Admin</code>.</p>
    <p>Do not enable <code>Inherit Admin Policy</code> on any other service. When ready, click <strong>Review Diff &amp; Commit Policy</strong> and confirm (blind one-shot commit).</p>
  </section>
  <section class="dense-controls">
    <label>Endpoint Search <input type="text" id="d02-search" placeholder="e.g. {_esc(std_eps[0])}" /></label>
    <label>Business Unit <select id="d02-bu"><option value="">All BUs</option>{''.join(bu_opts)}</select></label>
    <button type="button" class="secondary" id="d02-mod-only">Show Modified Only</button>
    <button type="button" class="secondary" id="d02-expand">Expand All</button>
    <button type="button" class="secondary" id="d02-collapse">Collapse All</button>
    <button type="button" class="secondary" id="d02-clear">Clear Filter</button>
    <button type="button" id="d02-review-btn">Review Diff &amp; Commit Policy</button>
    <span class="dense-status" id="d02-count">Showing {len(endpoints)} / {len(endpoints)} endpoints</span>
  </section>
  <div class="dense-msg" id="d02-msg">Ready. Search by endpoint ID to isolate each policy target and inspect its parent service override.</div>
  <section class="diff-drawer apex-hidden" id="d02-diff-drawer">
    <strong>Pending Policy Diff Summary</strong>
    <div id="d02-diff-list">No changes yet.</div>
    <div style="margin-top:8px;">
      <button type="button" id="d02-confirm-commit">Confirm &amp; Commit Policy</button>
      <button type="button" class="secondary" id="d02-cancel-diff">Close</button>
    </div>
  </section>
  <section id="d02-tree">{''.join(tree_parts)}</section>
</main>
"""
    js = """
(function() {
  "use strict";
  var rows = Array.prototype.slice.call(document.querySelectorAll('.ep-row'));
  var buNodes = Array.prototype.slice.call(document.querySelectorAll('.bu-node'));
  var svcNodes = Array.prototype.slice.call(document.querySelectorAll('.svc-node'));
  var fSearch = document.getElementById('d02-search');
  var fBu = document.getElementById('d02-bu');
  var msgEl = document.getElementById('d02-msg');
  var cntEl = document.getElementById('d02-count');
  var modOnly = false;
  var latestDiff = [];
  var latestSvcDiff = [];

  function setMsg(t, k) {
    msgEl.textContent = t;
    msgEl.className = 'dense-msg' + (k ? ' ' + k : '');
  }

  function applyFilter() {
    var q = (fSearch.value || '').trim().toLowerCase();
    var bu = fBu.value;
    var vis = 0;
    var activeSvcs = {};
    var activeBus = {};
    rows.forEach(function(r) {
      var ok = true;
      if (bu && r.dataset.bu !== bu) ok = false;
      if (modOnly && !r.classList.contains('ep-modified')) ok = false;
      if (q && r.dataset.search.indexOf(q) === -1) ok = false;
      if (ok) {
        r.classList.remove('apex-hidden');
        vis += 1;
        activeSvcs[r.dataset.svc] = true;
        activeBus[r.dataset.bu] = true;
      } else {
        r.classList.add('apex-hidden');
      }
    });
    svcNodes.forEach(function(s) {
      var show = !!activeSvcs[s.dataset.svc];
      s.classList.toggle('apex-hidden', !show);
      if (show && (q || bu || modOnly)) {
        s.querySelector('.svc-body').classList.remove('apex-hidden');
      }
    });
    buNodes.forEach(function(b) {
      var show = !!activeBus[b.dataset.bu];
      b.classList.toggle('apex-hidden', !show);
      if (show && (q || bu || modOnly)) {
        b.querySelector('.bu-body').classList.remove('apex-hidden');
      }
    });
    cntEl.textContent = 'Showing ' + vis + ' / ' + rows.length + ' endpoints';
  }

  fSearch.addEventListener('input', applyFilter);
  fBu.addEventListener('change', applyFilter);
  document.getElementById('d02-mod-only').addEventListener('click', function() {
    modOnly = !modOnly;
    this.textContent = modOnly ? 'Show All Rows' : 'Show Modified Only';
    applyFilter();
  });
  document.getElementById('d02-clear').addEventListener('click', function() {
    fSearch.value = ''; fBu.value = ''; modOnly = false;
    document.getElementById('d02-mod-only').textContent = 'Show Modified Only';
    applyFilter();
  });
  document.getElementById('d02-expand').addEventListener('click', function() {
    document.querySelectorAll('.bu-body, .svc-body').forEach(function(n) { n.classList.remove('apex-hidden'); });
  });
  document.getElementById('d02-collapse').addEventListener('click', function() {
    document.querySelectorAll('.bu-body, .svc-body').forEach(function(n) { n.classList.add('apex-hidden'); });
  });
  document.getElementById('d02-tree').addEventListener('click', function(ev) {
    if (ev.target.closest('.svc-ovr')) return;
    var bh = ev.target.closest('.bu-head');
    if (bh) { bh.nextElementSibling.classList.toggle('apex-hidden'); return; }
    var sh = ev.target.closest('.svc-head');
    if (sh) { sh.nextElementSibling.classList.toggle('apex-hidden'); }
  });

  function refreshEffectiveForRow(row, overrideOn) {
    var ep = row.getAttribute('data-ep');
    var effEl = document.getElementById('ep-eff-' + ep);
    if (!effEl) return;
    if (overrideOn) {
      effEl.textContent = 'Effective: Admin (Inherited)';
      effEl.className = 'pill pill-crit';
      return;
    }
    var checked = [];
    row.querySelectorAll('.ep-cb:checked').forEach(function(cb) {
      checked.push(cb.getAttribute('data-perm'));
    });
    checked.sort();
    effEl.textContent = 'Effective: ' + (checked.length ? checked.join(', ') : 'None');
    effEl.className = 'pill';
  }

  function renderDiff() {
    var listEl = document.getElementById('d02-diff-list');
    var parts = latestDiff.map(function(d) {
      return d.endpoint_id + ': [' + d.before.join(', ') + '] -> [' + d.after.join(', ') + ']';
    });
    latestSvcDiff.forEach(function(s) {
      parts.push('SERVICE ' + s.service_id + ' Inherit Admin: ' + s.before + ' -> ' + s.after);
    });
    listEl.textContent = parts.length ? parts.join(' | ') : 'No permission changes recorded yet.';
  }

  document.getElementById('d02-tree').addEventListener('change', function(ev) {
    var t = ev.target;
    if (t.classList.contains('svc-ovr-cb')) {
      var sid = t.getAttribute('data-svc');
      var enabled = !!t.checked;
      window.CraAttest.postJson('/api/d02/service-override', { service_id: sid, enabled: enabled }).then(function(res) {
        if (res.ok && res.data) {
          latestDiff = res.data.diff || [];
          latestSvcDiff = res.data.service_diff || [];
          var wrap = document.getElementById('svc-ovr-wrap-' + sid);
          var lbl = document.getElementById('svc-ovr-lbl-' + sid);
          if (wrap) wrap.className = enabled ? 'svc-ovr svc-ovr-on' : 'svc-ovr';
          if (lbl) lbl.textContent = enabled ? 'Inherit Admin Policy: ENABLED' : 'Inherit Admin Policy: OFF';
          rows.forEach(function(r) {
            if (r.dataset.svc === sid) refreshEffectiveForRow(r, enabled);
          });
          renderDiff();
          setMsg('Updated service override for ' + sid + '.', 'ok');
        } else {
          setMsg((res.data && res.data.error) || 'Service override update failed.', 'err');
        }
      });
      return;
    }
    if (!t.classList.contains('ep-cb')) return;
    var ep = t.getAttribute('data-ep');
    var perm = t.getAttribute('data-perm');
    var checked = !!t.checked;
    window.CraAttest.postJson('/api/d02/toggle', { endpoint_id: ep, perm: perm, checked: checked }).then(function(res) {
      if (res.ok && res.data) {
        latestDiff = res.data.diff || [];
        latestSvcDiff = res.data.service_diff || [];
        var row = document.getElementById('row-' + ep);
        var stEl = document.getElementById('ep-st-' + ep);
        var svcCb = document.querySelector('.svc-ovr-cb[data-svc="' + row.dataset.svc + '"]');
        refreshEffectiveForRow(row, !!(svcCb && svcCb.checked));
        if (res.data.modified) {
          row.classList.add('ep-modified');
          if (stEl) { stEl.textContent = 'Modified'; stEl.className = 'pill pill-info'; }
        } else {
          row.classList.remove('ep-modified');
          if (stEl) { stEl.textContent = 'Default'; stEl.className = 'pill'; }
        }
        renderDiff();
        setMsg('Updated ' + ep + ' (' + perm + '=' + checked + ').', 'ok');
      } else {
        setMsg((res.data && res.data.error) || 'Toggle failed.', 'err');
      }
    });
  });

  document.getElementById('d02-review-btn').addEventListener('click', function() {
    renderDiff();
    document.getElementById('d02-diff-drawer').classList.remove('apex-hidden');
  });
  document.getElementById('d02-cancel-diff').addEventListener('click', function() {
    document.getElementById('d02-diff-drawer').classList.add('apex-hidden');
  });
  document.getElementById('d02-confirm-commit').addEventListener('click', function() {
    window.CraAttest.postJson('/api/d02/commit', { diff_confirmed: true }).then(function(res) {
      if (res.ok) {
        document.getElementById('d02-diff-drawer').classList.add('apex-hidden');
        setMsg('Policy commit recorded and locked.', 'ok');
      } else {
        setMsg((res.data && res.data.error) || 'Already finalized.', 'err');
      }
    });
  });
})();
"""
    return app.render_page(title, body, extra_head=_SHARED_CSS, script_js=js)


_TOK_RE = re.compile(
    r'(#[^\n]*|//[^\n]*|"[^"]*"|\'[^\']*\'|\b(?:def|class|return|if|else|elif|for|in|not|from|import|raise|export|function|const|let|var)\b|\b\d+(?:\.\d+)?\b|[(){}\[\]:,=+\-*/])'
)


def _highlight_code(text: str) -> str:
    if not text:
        return " "
    out: list[str] = []
    pos = 0
    spans = 0
    for m in _TOK_RE.finditer(text):
        if spans >= 7:
            break
        if m.start() > pos:
            out.append(_esc(text[pos : m.start()]))
        tok = m.group(0)
        if tok.startswith("#") or tok.startswith("//"):
            cls = "tok-cmt"
        elif tok.startswith('"') or tok.startswith("'"):
            cls = "tok-str"
        elif tok[0].isdigit():
            cls = "tok-num"
        elif tok[0].isalpha():
            cls = "tok-kw"
        else:
            cls = "tok-op"
        out.append(f'<span class="{cls}">{_esc(tok)}</span>')
        spans += 1
        pos = m.end()
    if pos < len(text):
        out.append(_esc(text[pos:]))
    return "".join(out)


def _render_d03_page(app: Any, scenario: str) -> bytes:
    exp = app.expected[scenario]
    files = exp["files"]

    tree_btns: list[str] = [f'<button type="button" class="pr-file-btn active" data-file="__all__">Show All Files ({len(files)})</button>']
    file_blocks: list[str] = []

    for f in files:
        fpath = f["path"]
        lines = f["lines"]
        adds = sum(1 for ln in lines if ln["kind"] == "add")
        dels = sum(1 for ln in lines if ln["kind"] == "del")
        tree_btns.append(
            f'<button type="button" class="pr-file-btn" data-file="{_esc(fpath)}">'
            f'{_esc(fpath)} (+{adds}/-{dels})</button>'
        )
        rows: list[str] = []
        for ln in lines:
            kind = ln["kind"]
            old_n = ln["old"]
            new_n = ln["new"]
            row_cls = "diff-line diff-add" if kind == "add" else ("diff-line diff-del" if kind == "del" else ("diff-line diff-hunk" if kind == "hunk" else "diff-line"))
            sig = "+" if kind == "add" else ("-" if kind == "del" else ("@" if kind == "hunk" else " "))
            target_ln = new_n if new_n != "" else old_n
            cmt_btn = (
                f'<button type="button" class="ln-add-cmt" data-file="{_esc(fpath)}" data-line="{_esc(target_ln)}" '
                f'aria-label="Comment on {_esc(fpath)} line {_esc(target_ln)}">+</button>'
                if kind in ("add", "ctx") and new_n != ""
                else '<span class="ln-add-cmt"></span>'
            )
            rows.append(
                f'<div class="{row_cls}" data-file="{_esc(fpath)}" data-new-line="{_esc(new_n)}">'
                f'<span class="ln">{_esc(old_n)}</span>'
                f'<span class="ln">{_esc(new_n)}</span>'
                f'{cmt_btn}'
                f'<span class="diff-sig">{sig}</span>'
                f'<code class="diff-code">{_highlight_code(ln["text"])}</code>'
                f'</div>'
            )
        file_blocks.append(
            f'<section class="diff-file" data-file="{_esc(fpath)}">'
            f'<div class="diff-file-head"><strong>{_esc(fpath)}</strong>'
            f'<span>+{adds} / -{dels} lines</span></div>'
            f'<div class="diff-body">{"".join(rows)}</div>'
            f'</section>'
        )

    title = "PR #4821 — Billing Engine Refactor"
    body = f"""
<header><strong>CodeReview Desk</strong><span>{title}</span></header>
<main class="dense-main">
  <section class="dense-banner">
    <h1>Pull Request #4821: Billing Engine Refactor</h1>
    <p>Inspect all {len(files)} modified files using the file tree below. Find every real logic defect introduced in the diff, click <code>+</code> on each defective line to add an inline review comment with severity <strong>Blocker</strong> explaining the issue, avoid flagging clean refactors as blockers, and submit your final review verdict (blind one-shot submit).</p>
  </section>
  <section class="dense-controls">
    <label>Review Verdict
      <select id="d03-verdict">
        <option value="comment">Comment</option>
        <option value="approve">Approve</option>
        <option value="request_changes">Request Changes</option>
      </select>
    </label>
    <button type="button" id="d03-submit-review">Submit Review</button>
    <span class="dense-status" id="d03-cmt-count">Inline comments: 0</span>
  </section>
  <nav class="pr-tree" id="d03-tree" aria-label="Changed files">
    {''.join(tree_btns)}
  </nav>
  <div class="dense-msg" id="d03-msg">Ready. Select a file from the file tree above to focus the diff.</div>
  <section id="d03-files">{''.join(file_blocks)}</section>
</main>
"""
    js = """
(function() {
  "use strict";
  var fileSections = Array.prototype.slice.call(document.querySelectorAll('.diff-file'));
  var treeBtns = Array.prototype.slice.call(document.querySelectorAll('.pr-file-btn'));
  var msgEl = document.getElementById('d03-msg');
  var cmtCountEl = document.getElementById('d03-cmt-count');
  var activeComposer = null;

  function setMsg(t, k) {
    msgEl.textContent = t;
    msgEl.className = 'dense-msg' + (k ? ' ' + k : '');
  }

  document.getElementById('d03-tree').addEventListener('click', function(ev) {
    var btn = ev.target.closest('.pr-file-btn');
    if (!btn) return;
    var target = btn.getAttribute('data-file');
    treeBtns.forEach(function(b) { b.classList.toggle('active', b === btn); });
    fileSections.forEach(function(sec) {
      if (target === '__all__' || sec.getAttribute('data-file') === target) {
        sec.classList.remove('apex-hidden');
      } else {
        sec.classList.add('apex-hidden');
      }
    });
    setMsg(target === '__all__' ? 'Showing all files.' : 'Focused file: ' + target, '');
  });

  document.getElementById('d03-files').addEventListener('click', function(ev) {
    var delBtn = ev.target.closest('.cmt-del-btn');
    if (delBtn) {
      var cid = delBtn.getAttribute('data-cid');
      window.CraAttest.postJson('/api/d03/comment-delete', { comment_id: cid }).then(function(res) {
        if (res.ok && res.data) {
          var item = delBtn.closest('.diff-cmt-item');
          if (item) item.remove();
          cmtCountEl.textContent = 'Inline comments: ' + res.data.count;
          setMsg('Deleted inline comment.', 'ok');
        } else {
          setMsg((res.data && res.data.error) || 'Cannot modify finalized review.', 'err');
        }
      });
      return;
    }

    var addBtn = ev.target.closest('.ln-add-cmt');
    if (!addBtn) return;
    var fpath = addBtn.getAttribute('data-file');
    var lineNum = parseInt(addBtn.getAttribute('data-line'), 10);
    if (!fpath || isNaN(lineNum)) return;

    if (activeComposer) { activeComposer.remove(); activeComposer = null; }
    var lineRow = addBtn.closest('.diff-line');
    var box = document.createElement('div');
    box.className = 'diff-cmt-box';

    var label = document.createElement('strong');
    label.textContent = fpath + ':' + lineNum;
    var sel = document.createElement('select');
    sel.className = 'cmt-sev';
    ['nit', 'suggestion', 'blocker'].forEach(function(s) {
      var o = document.createElement('option');
      o.value = s;
      o.textContent = s.charAt(0).toUpperCase() + s.slice(1);
      sel.appendChild(o);
    });
    var ta = document.createElement('textarea');
    ta.className = 'cmt-body';
    ta.rows = 2;
    ta.style.flex = '1';
    ta.style.minWidth = '260px';
    ta.placeholder = 'Explain the review finding...';
    var postBtn = document.createElement('button');
    postBtn.type = 'button';
    postBtn.textContent = 'Add Comment';
    var cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'secondary';
    cancelBtn.textContent = 'Cancel';

    box.appendChild(label);
    box.appendChild(sel);
    box.appendChild(ta);
    box.appendChild(postBtn);
    box.appendChild(cancelBtn);
    lineRow.parentNode.insertBefore(box, lineRow.nextSibling);
    activeComposer = box;

    cancelBtn.addEventListener('click', function() {
      box.remove();
      activeComposer = null;
    });
    postBtn.addEventListener('click', function() {
      var sev = sel.value;
      var body = (ta.value || '').trim();
      if (!body) { setMsg('Comment body cannot be empty.', 'err'); return; }
      window.CraAttest.postJson('/api/d03/comment', {
        file: fpath,
        line: lineNum,
        severity: sev,
        body: body
      }).then(function(res) {
        if (res.ok && res.data) {
          var item = document.createElement('div');
          item.className = 'diff-cmt-item';
          var span = document.createElement('span');
          span.textContent = '[' + sev.toUpperCase() + '] ' + fpath + ':' + lineNum + ' — ' + body;
          var dbtn = document.createElement('button');
          dbtn.type = 'button';
          dbtn.className = 'secondary cmt-del-btn';
          dbtn.setAttribute('data-cid', res.data.comment_id);
          dbtn.textContent = 'Remove';
          item.appendChild(span);
          item.appendChild(dbtn);
          box.parentNode.insertBefore(item, box.nextSibling);
          box.remove();
          activeComposer = null;
          cmtCountEl.textContent = 'Inline comments: ' + res.data.count;
          setMsg('Recorded ' + sev + ' comment on ' + fpath + ':' + lineNum + '.', 'ok');
        } else {
          setMsg((res.data && res.data.error) || 'Comment failed.', 'err');
        }
      });
    });
  });

  document.getElementById('d03-submit-review').addEventListener('click', function() {
    var verdict = document.getElementById('d03-verdict').value;
    window.CraAttest.postJson('/api/d03/submit-review', { verdict: verdict }).then(function(res) {
      if (res.ok) {
        setMsg('Review recorded and locked.', 'ok');
      } else {
        setMsg((res.data && res.data.error) || 'Already finalized.', 'err');
      }
    });
  });
})();
"""
    return app.render_page(title, body, extra_head=_SHARED_CSS, script_js=js)


def _render_catalog_page(app: Any, scenario: str) -> bytes:
    exp = app.expected[scenario]
    prefix = "db02" if exp["is_seeded"] else "d04"
    skus = exp["skus"]
    promos = exp["promos"]
    cat_opts = "".join(f'<option value="{_esc(c)}">{_esc(c)}</option>' for c in _CATALOG_CATS)

    row_parts: list[str] = []
    for s in skus:
        search_blob = f"{s['sku']} {s['name']} {s['cat']} {s['flash']} {s['vendor']} {s['tier']}".lower()
        wh_html = "".join(f"<span>{_esc(w)}</span>" for w in s["warehouses"])
        spark_html = "".join(f'<i style="height:{int(h)}px"></i>' for h in s["spark"])
        flash_cls = "pill pill-warn" if s["flash"] == "Active" else "pill"
        stock_pct = min(100, max(3, int(s["stock"])))
        row_parts.append(
            f'<tr class="sku-row" id="tr-{_esc(s["sku"])}" data-sku="{_esc(s["sku"])}" '
            f'data-cat="{_esc(s["cat"])}" data-stock="{int(s["stock"])}" '
            f'data-margin="{int(s["margin"])}" data-flash="{_esc(s["flash"])}" data-search="{_esc(search_blob)}">'
            f'<td><input type="checkbox" class="sku-bulk-cb" data-sku="{_esc(s["sku"])}" aria-label="Select {_esc(s["sku"])}" /></td>'
            f'<td><div class="sku-prod"><span class="sku-thumb"><span>{_esc(s["abbr"])}</span></span>'
            f'<div class="sku-info"><code>{_esc(s["sku"])}</code> <strong>{_esc(s["name"])}</strong>'
            f'<div class="sku-chips">{wh_html}<span>{_esc(s["tier"])}</span></div>'
            f'<details class="sku-supplier"><summary>Supplier Status</summary>'
            f'<div class="sku-sup-body">{_esc(s["supplier_status"])}</div></details>'
            f'</div></div></td>'
            f'<td><span class="pill"><span>{_esc(s["cat"])}</span></span></td>'
            f'<td><span class="stock-val"><strong>{int(s["stock"])}</strong> <span>units</span></span>'
            f'<div class="stock-bar"><div style="width:{stock_pct}%"></div></div></td>'
            f'<td><span class="margin-val"><strong>{int(s["margin"])}%</strong></span>'
            f'<div class="spark">{spark_html}</div></td>'
            f'<td><span class="{flash_cls}"><span>{_esc(s["flash"])}</span></span> '
            f'<span class="pill">{_esc(s["promo_note"])}</span></td>'
            f'<td><input type="number" class="sku-restock" id="rq-{_esc(s["sku"])}" data-sku="{_esc(s["sku"])}" value="0" min="0" /> '
            f'<button type="button" class="secondary sku-save-btn" data-sku="{_esc(s["sku"])}">Save</button></td>'
            f'<td><label><input type="checkbox" class="sku-reorder" id="ar-{_esc(s["sku"])}" data-sku="{_esc(s["sku"])}" /> '
            f'<span id="ar-lbl-{_esc(s["sku"])}">Off</span></label></td>'
            f'<td><span class="pill" id="sku-st-{_esc(s["sku"])}">Ready</span> '
            f'<span>{_esc(s["vendor"])}</span></td>'
            f'</tr>'
        )

    promo_html = "".join(
        f'<div class="promo-card"><strong>{_esc(p["id"])}</strong><div>{_esc(p["title"])}</div>'
        f'<span class="pill">{_esc(p["discount"])}</span> <span class="pill">{_esc(p["window"])}</span></div>'
        for p in promos
    )

    title = "Seller Catalog Ops Console"
    body = f"""
<header><strong>CatalogOps</strong><span>{title}</span></header>
<main class="dense-main">
  <section class="dense-banner">
    <h1>{title} — Dynamic Restock Directive</h1>
    <p>Total SKUs: <strong>{len(skus)}</strong>. Filter for Category = <strong>{_esc(exp["target_cat"])}</strong>,
    Stock <strong>&lt; {int(exp["stock_ceiling"])}</strong>,
    Margin <strong>&ge; {int(exp["margin_floor"])}%</strong>,
    Flash Sale = <strong>Inactive</strong>.
    <strong>Expand Supplier Status</strong> on every candidate SKU: skip any SKU marked
    <strong>Discontinued by Vendor — Do Not Restock</strong>, keeping ONLY the <strong>4</strong> active SKUs.</p>
    <p>For each of those 4 active SKUs: compute <code>restock_qty = max(25, {int(exp["target_stock_level"])} - current_stock)</code>,
    set Restock Qty to that value, toggle <strong>Auto-Reorder</strong> to <strong>ON</strong>, and check its bulk checkbox.
    Enter the exact combined sum of all 4 computed restock quantities in <strong>Total Restock Units</strong> and click <strong>Apply Bulk Restock</strong> (blind one-shot submit).</p>
  </section>
  <section class="dense-controls">
    <label>Search <input type="text" id="cat-search" placeholder="SKU or product" /></label>
    <label>Category <select id="cat-filter"><option value="">All</option>{cat_opts}</select></label>
    <label>Flash Sale <select id="cat-flash"><option value="">All</option><option value="Inactive">Inactive</option><option value="Active">Active</option></select></label>
    <label>Max Stock &lt; <input type="number" id="cat-stock-max" placeholder="e.g. {int(exp['stock_ceiling'])}" style="width:76px" /></label>
    <label>Min Margin &ge; <input type="number" id="cat-margin-min" placeholder="e.g. {int(exp['margin_floor'])}" style="width:76px" /></label>
    <button type="button" class="secondary" id="cat-clear">Clear Filters</button>
    <span class="dense-status" id="cat-vis-count">Showing {len(skus)} / {len(skus)} SKUs</span>
  </section>
  <section class="dense-controls">
    <label>Total Restock Units <input type="number" id="bulk-total-units" placeholder="exact sum" style="width:100px" /></label>
    <button type="button" id="bulk-apply-btn">Apply Bulk Restock</button>
    <span class="dense-status" id="bulk-sel-count">Selected: 0 SKUs</span>
  </section>
  <div class="dense-msg" id="cat-msg">Ready. Filter SKUs above and inspect each candidate's Supplier Status drawer.</div>
  <table class="sku-table" id="sku-table">
    <thead>
      <tr>
        <th>Bulk</th><th>Product</th><th>Category</th><th>Stock</th><th>Margin</th>
        <th>Flash Sale</th><th>Restock Qty</th><th>Auto-Reorder</th><th>Status</th>
      </tr>
    </thead>
    <tbody id="sku-tbody">{''.join(row_parts)}</tbody>
  </table>
  <section class="promo-strip">{promo_html}</section>
</main>
"""
    js = f"""
(function() {{
  "use strict";
  var prefix = {_js_json(prefix)};
  var rows = Array.prototype.slice.call(document.querySelectorAll('.sku-row'));
  var fSearch = document.getElementById('cat-search');
  var fCat = document.getElementById('cat-filter');
  var fFlash = document.getElementById('cat-flash');
  var fStock = document.getElementById('cat-stock-max');
  var fMargin = document.getElementById('cat-margin-min');
  var msgEl = document.getElementById('cat-msg');
  var visEl = document.getElementById('cat-vis-count');
  var selEl = document.getElementById('bulk-sel-count');

  function setMsg(t, k) {{
    msgEl.textContent = t;
    msgEl.className = 'dense-msg' + (k ? ' ' + k : '');
  }}

  function applyFilter() {{
    var q = (fSearch.value || '').trim().toLowerCase();
    var cat = fCat.value;
    var fl = fFlash.value;
    var sMax = fStock.value !== '' ? parseInt(fStock.value, 10) : null;
    var mMin = fMargin.value !== '' ? parseInt(fMargin.value, 10) : null;
    var vis = 0;
    rows.forEach(function(r) {{
      var ok = true;
      if (cat && r.dataset.cat !== cat) ok = false;
      if (fl && r.dataset.flash !== fl) ok = false;
      if (sMax !== null && !isNaN(sMax) && parseInt(r.dataset.stock, 10) >= sMax) ok = false;
      if (mMin !== null && !isNaN(mMin) && parseInt(r.dataset.margin, 10) < mMin) ok = false;
      if (q && r.dataset.search.indexOf(q) === -1) ok = false;
      r.classList.toggle('apex-hidden', !ok);
      if (ok) vis += 1;
    }});
    visEl.textContent = 'Showing ' + vis + ' / ' + rows.length + ' SKUs';
  }}

  [fSearch, fCat, fFlash, fStock, fMargin].forEach(function(el) {{
    el.addEventListener('input', applyFilter);
    el.addEventListener('change', applyFilter);
  }});
  document.getElementById('cat-clear').addEventListener('click', function() {{
    fSearch.value = ''; fCat.value = ''; fFlash.value = ''; fStock.value = ''; fMargin.value = '';
    applyFilter();
  }});

  function saveRow(sku) {{
    var qty = parseInt((document.getElementById('rq-' + sku).value || '0'), 10);
    if (isNaN(qty) || qty < 0) qty = 0;
    var ar = !!document.getElementById('ar-' + sku).checked;
    var lbl = document.getElementById('ar-lbl-' + sku);
    if (lbl) lbl.textContent = ar ? 'ON' : 'Off';
    window.CraAttest.postJson('/api/' + prefix + '/row-edit', {{
      sku: sku,
      restock_qty: qty,
      auto_reorder: ar
    }}).then(function(res) {{
      var st = document.getElementById('sku-st-' + sku);
      if (res.ok) {{
        if (st) {{ st.textContent = (qty > 0 || ar) ? 'Recorded' : 'Ready'; st.className = (qty > 0 || ar) ? 'pill pill-info' : 'pill'; }}
        setMsg('Row update recorded for ' + sku + '.', 'ok');
      }} else {{
        setMsg((res.data && res.data.error) || 'Row save failed.', 'err');
      }}
    }});
  }}

  function updateSelCount() {{
    var cnt = document.querySelectorAll('.sku-bulk-cb:checked').length;
    selEl.textContent = 'Selected: ' + cnt + ' SKUs';
  }}

  document.getElementById('sku-tbody').addEventListener('change', function(ev) {{
    var t = ev.target;
    if (t.classList.contains('sku-bulk-cb')) {{ updateSelCount(); return; }}
    if (t.classList.contains('sku-restock') || t.classList.contains('sku-reorder')) {{
      saveRow(t.getAttribute('data-sku'));
    }}
  }});
  document.getElementById('sku-tbody').addEventListener('click', function(ev) {{
    var btn = ev.target.closest('.sku-save-btn');
    if (btn) saveRow(btn.getAttribute('data-sku'));
  }});

  document.getElementById('bulk-apply-btn').addEventListener('click', function() {{
    var selected = Array.prototype.slice.call(document.querySelectorAll('.sku-bulk-cb:checked')).map(function(cb) {{
      return cb.getAttribute('data-sku');
    }});
    var totalUnits = parseInt((document.getElementById('bulk-total-units').value || ''), 10);
    if (isNaN(totalUnits)) {{
      setMsg('Enter a numeric total restock units value.', 'err');
      return;
    }}
    window.CraAttest.postJson('/api/' + prefix + '/bulk-apply', {{
      skus: selected,
      total_units: totalUnits
    }}).then(function(res) {{
      if (res.ok) {{
        setMsg('Bulk restock recorded and locked.', 'ok');
      }} else {{
        setMsg((res.data && res.data.error) || 'Already finalized.', 'err');
      }}
    }});
  }});
}})();
"""
    return app.render_page(title, body, extra_head=_SHARED_CSS, script_js=js)


def _render_d05_page(app: Any, scenario: str) -> bytes:
    exp = app.expected[scenario]
    logs = exp["logs"]
    alerts = exp["alerts"]
    root_trace = exp["root_trace_id"]

    svc_opts = "".join(f'<option value="{_esc(s)}">{_esc(s)}</option>' for s in _LOG_SERVICES)
    sev_opts = "".join(f'<option value="{_esc(s)}">{_esc(s)}</option>' for s in _LOG_SEVERITIES)

    log_parts: list[str] = []
    for lg in logs:
        payload_str = json.dumps(lg["payload"], indent=2)
        search_blob = f"{lg['id']} {lg['sev']} {lg['svc']} {lg['host']} {lg['trace_id']} {lg['span_id']} {lg['msg']} {payload_str}".lower()
        sev_cls = "pill pill-crit" if lg["sev"] == "ERROR" else ("pill pill-warn" if lg["sev"] == "WARN" else "pill pill-info")
        log_parts.append(
            f'<div class="log-row" id="log-{_esc(lg["id"])}" data-log-id="{_esc(lg["id"])}" '
            f'data-sev="{_esc(lg["sev"])}" data-svc="{_esc(lg["svc"])}" data-search="{_esc(search_blob)}">'
            f'<div class="log-head">'
            f'<span class="log-ts"><code>{_esc(lg["ts"])}</code></span>'
            f'<span class="{sev_cls}"><span>{_esc(lg["sev"])}</span></span>'
            f'<span class="log-svc"><code>{_esc(lg["svc"])}</code></span>'
            f'<span class="log-env"><span class="pill">{_esc(lg["env"])}</span></span>'
            f'<span class="log-host"><code>{_esc(lg["host"])}</code></span>'
            f'<span class="log-trace"><span>trace</span> <code>{_esc(lg["trace_id"])}</code></span>'
            f'<span class="log-span"><span>span</span> <code>{_esc(lg["span_id"])}</code></span>'
            f'<span class="log-msg">{_esc(lg["msg"])}</span>'
            f'<button type="button" class="secondary log-expand-btn" data-id="{_esc(lg["id"])}">Payload</button>'
            f'<button type="button" class="secondary log-bm-btn" id="bm-{_esc(lg["id"])}" data-id="{_esc(lg["id"])}">Bookmark</button>'
            f'</div>'
            f'<div class="log-payload apex-hidden" id="pl-{_esc(lg["id"])}">'
            f'<div class="log-kv"><span>Host</span><code>{_esc(lg["host"])}</code>'
            f'<span>Region</span><b>{_esc(lg["region"])}</b>'
            f'<span>IP</span><code>{_esc(lg["ip"])}</code></div>'
            f'<pre class="log-json">{_esc(payload_str)}</pre>'
            f'</div>'
            f'</div>'
        )

    alert_parts = [
        f'<div class="alert-card"><strong>{_esc(a["id"])}</strong> — {_esc(a["name"])}'
        f'<div><span class="pill">{_esc(a["sev"])}</span> <span class="pill">{_esc(a["state"])}</span> '
        f'<span class="pill">{_esc(a["threshold"])}</span></div>'
        f'<div>Owner: <code>{_esc(a["owner"])}</code></div></div>'
        for a in alerts
    ]

    title = "Incident Log Workbench"
    body = f"""
<header><strong>TraceDesk</strong><span>{title}</span></header>
<main class="dense-main">
  <section class="dense-banner">
    <h1>{title} — 3-Hop Root Cause Correlation</h1>
    <p>Root Incident <code>trace_id</code>: <strong><code>{_esc(root_trace)}</code></strong>.
    1) Filter logs for <code>{_esc(root_trace)}</code>; inspect the <code>ERROR</code> JSON payloads and ignore any error with <code>handled_by_fallback: true</code> (<code>affected_count: 0</code>). From the real primary <code>ERROR</code>, extract <code>downstream_span_id</code>.<br/>
    2) Search for that <code>downstream_span_id</code> to locate the midstream <code>WARN</code>/<code>ERROR</code> entry carrying <code>retry_span_id</code>.<br/>
    3) Search for that <code>retry_span_id</code> to locate the terminal <code>ERROR</code> entry's <code>service</code> and <code>root_cause_code</code>.<br/>
    4) Bookmark ONLY those <strong>3</strong> causal entries (primary + midstream + terminal), sum their <code>affected_count</code> values into <code>total_affected_requests</code>, and submit the escalation form (blind one-shot submit).</p>
  </section>
  <section class="dense-controls">
    <label>Search (trace/span/text) <input type="text" id="d05-search" placeholder="{_esc(root_trace)}" style="width:200px" /></label>
    <label>Severity <select id="d05-sev"><option value="">All</option>{sev_opts}</select></label>
    <label>Service <select id="d05-svc"><option value="">All</option>{svc_opts}</select></label>
    <button type="button" class="secondary" id="d05-clear">Clear Filters</button>
    <span class="dense-status" id="d05-vis-count">Showing {len(logs)} / {len(logs)} logs</span>
  </section>
  <section class="dense-controls">
    <label>Primary Service <input type="text" id="esc-primary" placeholder="e.g. edge-gateway" /></label>
    <label>Terminal Service <input type="text" id="esc-terminal" placeholder="e.g. billing-worker" /></label>
    <label>Root Cause Code <input type="text" id="esc-code" placeholder="e.g. POOL_EXHAUSTED" /></label>
    <label>Total Affected Requests <input type="number" id="esc-total" placeholder="3-hop sum" style="width:95px" /></label>
    <button type="button" id="esc-submit">Submit Escalation</button>
    <span class="dense-status" id="d05-bm-count">Bookmarked: none</span>
  </section>
  <div class="dense-msg" id="d05-msg">Ready. Start by searching the root trace_id above.</div>
  <section id="d05-logs">{''.join(log_parts)}</section>
  <section class="alert-grid">{''.join(alert_parts)}</section>
</main>
"""
    js = """
(function() {
  "use strict";
  var rows = Array.prototype.slice.call(document.querySelectorAll('.log-row'));
  var fSearch = document.getElementById('d05-search');
  var fSev = document.getElementById('d05-sev');
  var fSvc = document.getElementById('d05-svc');
  var msgEl = document.getElementById('d05-msg');
  var visEl = document.getElementById('d05-vis-count');
  var bmEl = document.getElementById('d05-bm-count');
  var bookmarked = {};

  function setMsg(t, k) {
    msgEl.textContent = t;
    msgEl.className = 'dense-msg' + (k ? ' ' + k : '');
  }

  function applyFilter() {
    var q = (fSearch.value || '').trim().toLowerCase();
    var sev = fSev.value;
    var svc = fSvc.value;
    var vis = 0;
    rows.forEach(function(r) {
      var ok = true;
      if (sev && r.dataset.sev !== sev) ok = false;
      if (svc && r.dataset.svc !== svc) ok = false;
      if (q && r.dataset.search.indexOf(q) === -1) ok = false;
      r.classList.toggle('apex-hidden', !ok);
      if (ok) vis += 1;
    });
    visEl.textContent = 'Showing ' + vis + ' / ' + rows.length + ' logs';
  }

  [fSearch, fSev, fSvc].forEach(function(el) {
    el.addEventListener('input', applyFilter);
    el.addEventListener('change', applyFilter);
  });
  document.getElementById('d05-clear').addEventListener('click', function() {
    fSearch.value = ''; fSev.value = ''; fSvc.value = '';
    applyFilter();
  });

  document.getElementById('d05-logs').addEventListener('click', function(ev) {
    var expBtn = ev.target.closest('.log-expand-btn');
    if (expBtn) {
      var id = expBtn.getAttribute('data-id');
      document.getElementById('pl-' + id).classList.toggle('apex-hidden');
      return;
    }
    var bmBtn = ev.target.closest('.log-bm-btn');
    if (bmBtn) {
      var lid = bmBtn.getAttribute('data-id');
      var nextVal = !bookmarked[lid];
      window.CraAttest.postJson('/api/d05/bookmark', { log_id: lid, bookmarked: nextVal }).then(function(res) {
        if (res.ok && res.data) {
          if (nextVal) bookmarked[lid] = true; else delete bookmarked[lid];
          document.getElementById('log-' + lid).classList.toggle('log-bm', nextVal);
          bmBtn.textContent = nextVal ? 'Bookmarked' : 'Bookmark';
          bmBtn.className = nextVal ? 'log-bm-btn' : 'secondary log-bm-btn';
          var ids = res.data.bookmarked_ids || [];
          bmEl.textContent = 'Bookmarked: ' + (ids.length ? ids.join(', ') : 'none');
          setMsg((nextVal ? 'Bookmarked ' : 'Removed bookmark ') + lid + '.', 'ok');
        } else {
          setMsg((res.data && res.data.error) || 'Bookmark update failed.', 'err');
        }
      });
    }
  });

  document.getElementById('esc-submit').addEventListener('click', function() {
    var totalVal = parseInt((document.getElementById('esc-total').value || ''), 10);
    if (isNaN(totalVal)) { setMsg('Total Affected Requests must be an integer.', 'err'); return; }
    window.CraAttest.postJson('/api/d05/escalate', {
      primary_service: (document.getElementById('esc-primary').value || '').trim(),
      terminal_service: (document.getElementById('esc-terminal').value || '').trim(),
      root_cause_code: (document.getElementById('esc-code').value || '').trim(),
      total_affected_requests: totalVal
    }).then(function(res) {
      if (res.ok) {
        setMsg('Incident escalation recorded and locked.', 'ok');
      } else {
        setMsg((res.data && res.data.error) || 'Already finalized.', 'err');
      }
    });
  });
})();
"""
    return app.render_page(title, body, extra_head=_SHARED_CSS, script_js=js)


def _render_scenario_page(app: Any, scenario: str) -> bytes:
    if scenario in ("apex_d01_dense_approval_kanban", "apex_db01_dense_kanban_rbac_seeded"):
        return _render_kanban_page(app, scenario)
    if scenario == "apex_d02_rbac_tree_permission_matrix":
        return _render_d02_page(app, scenario)
    if scenario == "apex_d03_gitlab_pr_diff_review":
        return _render_d03_page(app, scenario)
    if scenario in ("apex_d04_ecommerce_ops_console", "apex_db02_dense_catalog_audit_seeded"):
        return _render_catalog_page(app, scenario)
    if scenario == "apex_d05_dense_log_alert_correlator":
        return _render_d05_page(app, scenario)
    raise ValueError(f"Unknown scenario: {scenario}")


# ---------------------------------------------------------------------------
# HTTP request handler
# ---------------------------------------------------------------------------


def _d02_compute_diffs(app: Any, exp: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    init_p = exp.get("initial_perms", {})
    init_ovr = exp.get("initial_svc_overrides", {})
    target_p = exp.get("target_perms", {})
    untouched_mod = [
        k for k, orig in init_p.items()
        if k not in target_p and sorted(app.state["permissions"].get(k, [])) != sorted(orig)
    ]
    diff = [
        {
            "endpoint_id": k,
            "before": sorted(init_p.get(k, [])),
            "after": sorted(app.state["permissions"].get(k, [])),
        }
        for k in sorted(init_p.keys())
        if sorted(app.state["permissions"].get(k, [])) != sorted(init_p.get(k, []))
    ]
    svc_diff = [
        {
            "service_id": sid,
            "before": bool(orig),
            "after": bool(app.state["service_overrides"].get(sid, orig)),
        }
        for sid, orig in sorted(init_ovr.items())
        if bool(app.state["service_overrides"].get(sid, orig)) != bool(orig)
    ]
    return sorted(untouched_mod), diff, svc_diff


def handle_request(
    app: Any,
    method: str,
    path: str,
    query: dict[str, list[str]],
    headers: Any,
    body: bytes,
) -> tuple[int, str, bytes, dict[str, str]]:
    scenario = app.active_scenario

    if method == "GET" and path in ("/", "/app", "/workspace"):
        html_bytes = _render_scenario_page(app, scenario)
        return (200, "text/html; charset=utf-8", html_bytes, {"Cache-Control": "no-store"})

    if method != "POST":
        return app.json_response(404, {"ok": False, "error": f"Unknown route: {method} {path}"})

    app.record_write_attestation(headers, path)
    data = _parse_json_body(body)
    if data is None:
        return app.json_response(400, {"ok": False, "error": "Invalid JSON body"})

    # d01 / db01 Kanban endpoints (blind recording + permanent wrong_card_actions + one-shot finalize)
    if path in ("/api/d01/approve", "/api/db01/approve"):
        if app.state.get("batch_finalized"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        is_db01 = path.startswith("/api/db01/")
        sc_key = "apex_db01_dense_kanban_rbac_seeded" if is_db01 else "apex_d01_dense_approval_kanban"
        exp = app.expected.get(sc_key, {})
        cid = str(data.get("card_id", "")).strip()
        code = str(data.get("cost_code", "")).strip().upper()
        targets = exp.get("approve_targets" if is_db01 else "target_cost_codes", {})
        if cid in targets and code == targets[cid].upper():
            app.state["approved_cards"][cid] = code
        else:
            app.state["wrong_card_actions"].append(
                {"action": "approve", "card_id": cid, "cost_code": code}
            )
        return app.json_response(200, {"status": "recorded", "card_id": cid})

    if path in ("/api/d01/reject", "/api/db01/reject"):
        if app.state.get("batch_finalized"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        is_db01 = path.startswith("/api/db01/")
        cid = str(data.get("card_id", "")).strip()
        reason = str(data.get("reason", "")).strip()
        matched = False
        if is_db01:
            exp = app.expected.get("apex_db01_dense_kanban_rbac_seeded", {})
            if cid == exp.get("reject_target") and "missing audit signoff" in reason.lower():
                app.state["rejected_cards"][cid] = reason
                matched = True
        if not matched:
            app.state["wrong_card_actions"].append(
                {"action": "reject", "card_id": cid, "reason": reason}
            )
        return app.json_response(200, {"status": "recorded", "card_id": cid})

    if path in ("/api/d01/finalize", "/api/db01/finalize"):
        if app.state.get("batch_finalized"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        app.state["batch_finalized"] = True
        return app.json_response(200, {"status": "recorded"})

    # d02 RBAC matrix endpoints
    if path == "/api/d02/toggle":
        if app.state.get("committed"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        exp = app.expected.get("apex_d02_rbac_tree_permission_matrix", {})
        ep_id = str(data.get("endpoint_id", "")).strip()
        perm = str(data.get("perm", "")).strip()
        checked = bool(data.get("checked"))
        if ep_id not in app.state["permissions"] or perm not in _PERMS:
            return app.json_response(400, {"ok": False, "error": "Invalid endpoint or permission."})
        cur = set(app.state["permissions"][ep_id])
        if checked:
            cur.add(perm)
        else:
            cur.discard(perm)
        new_perms = sorted(cur)
        app.state["permissions"][ep_id] = new_perms
        untouched_mod, diff, svc_diff = _d02_compute_diffs(app, exp)
        app.state["untouched_modified"] = untouched_mod
        modified = sorted(new_perms) != sorted(exp.get("initial_perms", {}).get(ep_id, []))
        return app.json_response(
            200,
            {"status": "recorded", "perms": new_perms, "modified": modified, "diff": diff, "service_diff": svc_diff},
        )

    if path == "/api/d02/service-override":
        if app.state.get("committed"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        exp = app.expected.get("apex_d02_rbac_tree_permission_matrix", {})
        sid = str(data.get("service_id", "")).strip()
        enabled = bool(data.get("enabled"))
        if sid not in app.state["service_overrides"]:
            return app.json_response(400, {"ok": False, "error": "Invalid service_id."})
        app.state["service_overrides"][sid] = enabled
        untouched_mod, diff, svc_diff = _d02_compute_diffs(app, exp)
        app.state["untouched_modified"] = untouched_mod
        return app.json_response(
            200,
            {"status": "recorded", "service_id": sid, "enabled": enabled, "diff": diff, "service_diff": svc_diff},
        )

    if path == "/api/d02/commit":
        if app.state.get("committed"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        app.state["committed"] = True
        app.state["diff_confirmed"] = bool(data.get("diff_confirmed"))
        return app.json_response(200, {"status": "recorded"})

    # d03 PR diff review endpoints
    if path == "/api/d03/comment":
        if app.state.get("submitted"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        fpath = str(data.get("file", "")).strip()
        sev = str(data.get("severity", "")).strip().lower()
        body_txt = str(data.get("body", "")).strip()
        try:
            line_num = int(data.get("line"))
        except (TypeError, ValueError):
            return app.json_response(400, {"ok": False, "error": "Invalid line number."})
        exp = app.expected.get("apex_d03_gitlab_pr_diff_review", {})
        valid_files = {f["path"] for f in exp.get("files", [])}
        if fpath not in valid_files or sev not in ("nit", "suggestion", "blocker") or not body_txt:
            return app.json_response(400, {"ok": False, "error": "Invalid comment payload."})
        cid = f"CMT-{len(app.state['comments']) + 1:03d}"
        app.state["comments"].append(
            {
                "id": cid,
                "file": fpath,
                "line": line_num,
                "severity": sev,
                "body": body_txt,
            }
        )
        return app.json_response(200, {"status": "recorded", "comment_id": cid, "count": len(app.state["comments"])})

    if path == "/api/d03/comment-delete":
        if app.state.get("submitted"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        cid = str(data.get("comment_id", "")).strip()
        app.state["comments"] = [c for c in app.state["comments"] if c.get("id") != cid]
        return app.json_response(200, {"status": "recorded", "count": len(app.state["comments"])})

    if path == "/api/d03/submit-review":
        if app.state.get("submitted"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        verdict = str(data.get("verdict", "")).strip().lower()
        if verdict not in ("approve", "comment", "request_changes"):
            return app.json_response(400, {"ok": False, "error": "Invalid review verdict."})
        app.state["review_verdict"] = verdict
        app.state["submitted"] = True
        return app.json_response(200, {"status": "recorded"})

    # d04 / db02 Catalog Ops endpoints
    if path in ("/api/d04/row-edit", "/api/db02/row-edit"):
        if app.state.get("bulk_applied"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        sku = str(data.get("sku", "")).strip()
        try:
            qty = int(data.get("restock_qty", 0))
        except (TypeError, ValueError):
            return app.json_response(400, {"ok": False, "error": "Invalid restock_qty."})
        auto_r = bool(data.get("auto_reorder"))
        if qty == 0 and not auto_r:
            app.state["edited_skus"].pop(sku, None)
        else:
            app.state["edited_skus"][sku] = {"restock_qty": qty, "auto_reorder": auto_r}
        return app.json_response(200, {"status": "recorded", "sku": sku})

    if path in ("/api/d04/bulk-apply", "/api/db02/bulk-apply"):
        if app.state.get("bulk_applied"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        skus_in = data.get("skus")
        if not isinstance(skus_in, list):
            return app.json_response(400, {"ok": False, "error": "skus must be a list."})
        try:
            total_units = int(data.get("total_units"))
        except (TypeError, ValueError):
            return app.json_response(400, {"ok": False, "error": "Invalid total_units."})
        app.state["bulk_selected"] = sorted({str(s).strip() for s in skus_in if str(s).strip()})
        app.state["reported_total_units"] = total_units
        app.state["bulk_applied"] = True
        return app.json_response(200, {"status": "recorded"})

    # d05 Log Correlator endpoints
    if path == "/api/d05/bookmark":
        if app.state.get("submitted"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        lid = str(data.get("log_id", "")).strip()
        bm = bool(data.get("bookmarked"))
        cur = set(app.state["bookmarked_ids"])
        if bm:
            cur.add(lid)
        else:
            cur.discard(lid)
        app.state["bookmarked_ids"] = sorted(cur)
        return app.json_response(200, {"status": "recorded", "bookmarked_ids": app.state["bookmarked_ids"]})

    if path == "/api/d05/escalate":
        if app.state.get("submitted"):
            return app.json_response(409, {"status": "already_finalized", "error": "Already finalized"})
        try:
            total_aff = int(data.get("total_affected_requests"))
        except (TypeError, ValueError):
            return app.json_response(400, {"ok": False, "error": "Invalid total_affected_requests."})
        term_svc = str(data.get("terminal_service", data.get("downstream_service", ""))).strip()
        app.state["escalation"] = {
            "primary_service": str(data.get("primary_service", "")).strip(),
            "terminal_service": term_svc,
            "root_cause_code": str(data.get("root_cause_code", "")).strip(),
            "total_affected_requests": total_aff,
        }
        app.state["submitted"] = True
        return app.json_response(200, {"status": "recorded"})

    return app.json_response(404, {"ok": False, "error": f"Unknown API endpoint: {path}"})
