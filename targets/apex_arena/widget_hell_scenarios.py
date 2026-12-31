"""Category 3 scenarios for ApexArenaApp: Modern Frontend Widget Hell (v2).

Exports the standard ApexArenaApp submodule interface:
- SCENARIOS
- init_scenario(app, scenario, seed)
- evaluate_scenario(app, scenario)
- handle_request(app, method, path, query, headers, body)
"""

from __future__ import annotations

import html
import json
import re
from typing import Any

SCENARIOS: list[str] = [
    "apex_w01_controlled_input_hijack",
    "apex_w02_monaco_code_editor_edits",
    "apex_w03_contenteditable_rich_table_undo",
    "apex_w04_portal_virtual_cascade_dropdown",
    "apex_w05_portal_dual_month_daterange",
    "apex_w06_nested_shadow_slot_drag",
    "apex_w07_widget_event_prop_debug",
    "apex_wb01_widget_combo_seeded",
]

_DIVISIONS: dict[str, list[str]] = {
    "Platform Core": ["Edge Compute", "Control Plane", "Service Mesh"],
    "Data Engineering": ["Stream Ingest", "Lakehouse Core", "Feature Store"],
    "Security Ops": ["Identity Fabric", "Key Vault", "Audit Pipeline"],
    "Revenue Systems": ["Billing Core", "Metering Engine", "Payout Ledger"],
}

_COMPONENT_PREFIXES = [
    "Router", "Proxy", "Scheduler", "Broker", "Dispatcher",
    "Gateway", "Worker", "Collector", "Indexer", "Validator",
    "Cache", "Relay", "Balancer", "Watcher", "Queue", "Bridge",
]

_COMPONENT_DOMAINS = [
    "Ingress", "Mesh", "Telemetry", "Compute", "Storage",
    "Ledger", "Billing", "Identity", "Audit", "Pipeline",
    "Edge", "Core", "Replica", "GatewayV2", "Cluster", "Quota",
]

# 64-line deploy.yaml with matching keys in both staging: (decoys) and production: (targets).
_BASE_DEPLOY_YAML: list[str] = [
    "# Multi-Environment Deployment Manifest - deploy.yaml",         # 1
    "apiVersion: apps/v1",                                           # 2
    "kind: DeploymentBundle",                                        # 3
    "metadata:",                                                     # 4
    "  name: edge-checkout-api",                                     # 5
    "  ownerContact: platform@example.com",                          # 6
    "environments:",                                                 # 7
    "  staging:",                                                    # 8
    "    scaling:",                                                  # 9 -> check below
    "      replicas: 1",                                             # 10
    "      maxSurge: 1",                                             # 11
    "      maxUnavailable: 0",                                       # 12
    "    placement:",                                                # 13
    '      region: "us-east-1"',                                     # 14
    "      zoneSpread: balanced",                                    # 15
    "      ingressEndpoint: 198.51.100.14",                          # 16
    "    canary:",                                                   # 17
    "      enabled: true",                                           # 18
    "      replicas: 1",                                             # 19
    "      trafficPercent: 10",                                      # 20
    "    networking:",                                               # 21
    "      port: 8443",                                              # 22
    "      timeout_ms: 500",                                         # 23
    "      retries: 2",                                              # 24
    "    health:",                                                   # 25
    "      min_ready_s: 5",                                          # 26
    "      probePath: /healthz",                                     # 27
    "      probeEndpoint: 203.0.113.12",                             # 28
    "    observability:",                                            # 29
    '      log_level: "info"',                                       # 30
    "      metricsPath: /metrics",                                   # 31
    "      image: registry.cra-bench.invalid/checkout:v2.4.0-rc1",   # 32
    "  production:",                                                 # 33
    "    strategy: RollingUpdate",                                   # 34
    "    revisionHistoryLimit: 8",                                   # 35
    "    serviceAccountName: checkout-prod-runner",                  # 36
    "    image: registry.cra-bench.invalid/checkout:v2.4.1",         # 37
    "    scaling:",                                                  # 38
    "      replicas: 1",                                             # 39 <- TARGET 1 -> replicas: 4
    "      maxSurge: 2",                                             # 40
    "      maxUnavailable: 0",                                       # 41
    "      hpaEnabled: true",                                        # 42
    "    placement:",                                                # 43
    "      zoneSpread: strict",                                      # 44
    '      region: "us-east-1"',                                     # 45 <- TARGET 2 -> region: "eu-central-1"
    "      ingressEndpoint: 198.51.100.24",                          # 46
    "      egressPool: 203.0.113.30",                                # 47
    "    canary:",                                                   # 48
    "      enabled: true",                                           # 49
    "      replicas: 1",                                             # 50 (DECOY inside production.canary)
    "      trafficPercent: 5",                                       # 51
    "      probeHost: 203.0.113.18",                                 # 52
    "    networking:",                                               # 53
    "      port: 8443",                                              # 54
    "      timeout_ms: 500",                                         # 55 <- TARGET 3 -> timeout_ms: 4500
    "      retries: 2",                                              # 56
    "      keepAlive: true",                                         # 57
    "    health:",                                                   # 58
    "      min_ready_s: 5",                                          # 59 <- TARGET 4 -> min_ready_s: 30
    "      probePath: /healthz",                                     # 60
    "      gracePeriodSeconds: 30",                                  # 61
    "    observability:",                                            # 62
    '      log_level: "info"',                                       # 63 <- TARGET 5 -> log_level: "warn"
    "      alertSeverity: sev1",                                     # 64
]

assert len(_BASE_DEPLOY_YAML) == 64
assert _BASE_DEPLOY_YAML[9].strip() == "replicas: 1"
assert _BASE_DEPLOY_YAML[13].strip() == 'region: "us-east-1"'
assert _BASE_DEPLOY_YAML[22].strip() == "timeout_ms: 500"
assert _BASE_DEPLOY_YAML[25].strip() == "min_ready_s: 5"
assert _BASE_DEPLOY_YAML[29].strip() == 'log_level: "info"'
assert _BASE_DEPLOY_YAML[38] == "      replicas: 1"
assert _BASE_DEPLOY_YAML[44] == '      region: "us-east-1"'
assert _BASE_DEPLOY_YAML[49] == "      replicas: 1"
assert _BASE_DEPLOY_YAML[54] == "      timeout_ms: 500"
assert _BASE_DEPLOY_YAML[58] == "      min_ready_s: 5"
assert _BASE_DEPLOY_YAML[62] == '      log_level: "info"'

_W02_TARGET_LINES: dict[str, str] = {
    "39": "      replicas: 4",
    "45": '      region: "eu-central-1"',
    "55": "      timeout_ms: 4500",
    "59": "      min_ready_s: 30",
    "63": '      log_level: "warn"',
}
_W02_DIFF_LINES: list[int] = [39, 45, 55, 59, 63]

_TARGET_STAGE_ORDER = [
    "stage-ingest",
    "stage-validate",
    "stage-enrich",
    "stage-transform",
    "stage-publish",
]

_STAGE_LABELS = {
    "stage-ingest": "Ingest Source Stream",
    "stage-validate": "Validate Schema Contract",
    "stage-enrich": "Enrich Metadata Records",
    "stage-transform": "Transform Aggregated Batch",
    "stage-publish": "Publish Downstream Snapshot",
    "stage-archive": "Archive Cold Backup",
}


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _safe_js_json(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False).replace("</", "<\\/")


def _parse_json_body(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        parsed = json.loads(body.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _norm_usd(raw: Any) -> str:
    cleaned = re.sub(r"[$,\s]", "", str(raw or ""))
    if not cleaned:
        return ""
    try:
        return f"{float(cleaned):.2f}"
    except ValueError:
        return cleaned


def _format_account_ref(raw: Any) -> str:
    alnum = re.sub(r"[^A-Za-z0-9]", "", str(raw or "")).upper()[:12]
    parts = [alnum[i:i + 4] for i in range(0, len(alnum), 4)]
    return "-".join(parts)


def _build_component_catalog_800(
    planted_pairs: list[tuple[int, str, str]],
) -> list[dict[str, str]]:
    """Build an 800-item catalog with realistic near-duplicate decoy neighbors."""
    items: list[dict[str, str]] = []
    for idx in range(1, 801):
        prefix = _COMPONENT_PREFIXES[(idx * 7) % len(_COMPONENT_PREFIXES)]
        domain = _COMPONENT_DOMAINS[(idx * 11 + idx // 16) % len(_COMPONENT_DOMAINS)]
        code = f"CMP-{idx:03d}"
        items.append({
            "id": code,
            "label": f"{code} — {domain.lower()}-{prefix.lower()}-{(idx % 25) + 1}",
        })
    for idx, target_name, decoy_name in planted_pairs:
        if 1 <= idx < 800:
            t_code = f"CMP-{idx:03d}"
            d_code = f"CMP-{idx + 1:03d}"
            items[idx - 1] = {"id": t_code, "label": f"{t_code} — {target_name}"}
            items[idx] = {"id": d_code, "label": f"{d_code} — {decoy_name}"}
    return items


def _page_shell_header(title: str, subtitle: str) -> str:
    return (
        f'<header><div><strong>{_esc(title)}</strong></div>'
        f'<div style="font-size:13px;opacity:.85;">{_esc(subtitle)}</div></header>'
    )


_PORTAL_CSS = """
  .apex-portal-root {
    position: fixed;
    z-index: 9999;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
    box-shadow: 0 14px 36px rgba(15, 23, 42, .18);
    padding: 10px;
    min-width: 280px;
    max-width: 520px;
    font-size: 13px;
    color: #0f172a;
  }
  .apex-portal-search {
    width: 100%;
    margin-bottom: 8px;
    padding: 7px 10px;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    font-size: 13px;
  }
  .apex-portal-list {
    max-height: 280px;
    overflow-y: auto;
  }
  .apex-portal-option {
    padding: 7px 10px;
    border-radius: 6px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .apex-portal-option:hover { background: #eff6ff; }
  .apex-portal-option[aria-selected="true"] { background: #dbeafe; font-weight: 600; color: #1d4ed8; }
  .apex-vlist-viewport {
    height: 360px;
    overflow-y: auto;
    position: relative;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
  }
  .apex-vlist-row {
    position: absolute;
    left: 0;
    right: 0;
    height: 30px;
    line-height: 30px;
    padding: 0 10px;
    box-sizing: border-box;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    border-bottom: 1px solid #f1f5f9;
    font-size: 13px;
  }
  .apex-vlist-row:hover { background: #eff6ff; }
  .apex-vlist-row[aria-selected="true"] { background: #dbeafe; color: #1e40af; font-weight: 600; }
  .apex-chip-bar { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .apex-chip {
    display: inline-flex; align-items: center; gap: 6px;
    background: #e0e7ff; color: #1e3a8a; border-radius: 999px;
    padding: 3px 10px; font-size: 12px; font-weight: 600;
  }
  .apex-chip button {
    background: transparent; color: #1e3a8a; padding: 0 2px; font-size: 13px; line-height: 1;
  }
  .apex-combo-btn {
    width: 100%; text-align: left; background: #fff; color: #0f172a;
    border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px 12px;
    display: flex; justify-content: space-between; align-items: center;
  }
  .apex-combo-btn:disabled { background: #f1f5f9; color: #94a3b8; cursor: not-allowed; }
  .cal-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
  .cal-months { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  .cal-month-title { text-align: center; font-weight: 700; margin-bottom: 6px; font-size: 13px; }
  .cal-weekdays, .cal-grid { display: grid; grid-template-columns: repeat(7, 32px); gap: 2px; }
  .cal-weekday { text-align: center; font-size: 11px; color: #64748b; padding: 2px 0; }
  .cal-day {
    width: 32px; height: 30px; padding: 0; font-size: 12px;
    background: #f8fafc; color: #0f172a; border: 1px solid transparent; border-radius: 5px;
  }
  .cal-day:hover:not([aria-disabled="true"]) { background: #dbeafe; border-color: #93c5fd; }
  .cal-day.empty { background: transparent; pointer-events: none; }
  .cal-day.blackout {
    background: #e2e8f0; color: #94a3b8; text-decoration: line-through; cursor: not-allowed;
  }
  .cal-day.in-range { background: #dbeafe; color: #1e40af; }
  .cal-day.selected { background: #2563eb; color: #ffffff; font-weight: 700; }
  .cal-error {
    margin-top: 8px; padding: 6px 10px; border-radius: 6px;
    background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; font-size: 12px;
  }
  .cal-footer {
    margin-top: 10px; padding-top: 8px; border-top: 1px solid #e2e8f0;
    display: flex; justify-content: space-between; align-items: center; gap: 8px;
  }
"""


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

def init_scenario(app: Any, scenario: str, seed: str) -> None:
    rng = app.rng(scenario, seed)

    if scenario == "apex_w01_controlled_input_hijack":
        account_ref = f"TRW{rng.randint(1, 9)}-{rng.randint(1000, 9999)}-{rng.choice(['US', 'EU', 'AP'])}{rng.randint(10, 99)}"
        routing_tag = f"RTG-{rng.randint(100, 999)}-{rng.choice(['CORE', 'SETTLE', 'CLEAR'])}"
        beneficiary_code = f"BEN-{rng.randint(1000, 9999)}-{rng.choice(['A', 'B', 'C'])}"
        amount_usd = f"{rng.randint(12000, 98500)}.{rng.choice(['00', '25', '50', '75'])}"
        fee_tier = rng.choice(["STANDARD", "PRIORITY"])
        memo_code = f"MEMO-{rng.choice(['Q1', 'Q2', 'Q3', 'Q4'])}-{rng.randint(1000, 9999)}"
        app.state = {
            "wire": None,
            "input_event_counts": {},
            "preview_verified": False,
            "auth_checked": False,
            "submitted": False,
        }
        app.expected = {
            "wire": {
                "account_ref": account_ref,
                "routing_tag": routing_tag,
                "beneficiary_code": beneficiary_code,
                "amount_usd": amount_usd,
                "fee_tier": fee_tier,
                "memo_code": memo_code,
            }
        }
        return

    if scenario == "apex_w02_monaco_code_editor_edits":
        manifest_id = f"DEP-{rng.randint(4000, 9999)}"
        app.state = {
            "manifest_lines": list(_BASE_DEPLOY_YAML),
            "diff_line_numbers": [],
            "deployed": False,
        }
        app.expected = {
            "manifest_id": manifest_id,
            "initial_lines": list(_BASE_DEPLOY_YAML),
            "target_lines": dict(_W02_TARGET_LINES),
            "diff_line_numbers": list(_W02_DIFF_LINES),
        }
        return

    if scenario == "apex_w03_contenteditable_rich_table_undo":
        err_before = f"{rng.choice([12.4, 14.2, 16.8, 18.5])}%"
        err_after = f"{rng.choice([0.1, 0.2, 0.3, 0.4])}%"
        lat_before = f"{rng.choice([840, 920, 1150, 1280])}ms"
        lat_after = f"{rng.choice([42, 48, 55, 63])}ms"
        table_rows = [
            ["Error Rate", err_before, err_after],
            ["P99 Latency", lat_before, lat_after],
        ]
        app.state = {
            "bold_phrases": [],
            "table_rows": [],
            "has_deleted_placeholder": False,
            "has_oops_token": False,
            "undo_used": 0,
            "published": False,
        }
        app.expected = {
            "bold_phrase": "CRITICAL-DB-FAILOVER",
            "placeholder": "TEMP-DRAFT-DELETE-ME",
            "oops_token": "OOPS-REVERT",
            "expected_table_rows": table_rows,
        }
        return

    if scenario == "apex_w04_portal_virtual_cascade_dropdown":
        top_idx = rng.randint(14, 34)
        mid_idx = rng.randint(360, 460)
        deep_idx = rng.randint(680, 770)
        planted = [
            (top_idx, "edge-router-v2", "edge-router-v2-legacy"),
            (mid_idx, "mesh-proxy-core", "mesh-proxy-core-deprecated"),
            (deep_idx, "telemetry-collector-pro", "telemetry-collector-pro-beta"),
        ]
        catalog = _build_component_catalog_800(planted)
        target_components = [catalog[top_idx - 1]["id"], catalog[mid_idx - 1]["id"], catalog[deep_idx - 1]["id"]]
        target_labels = [catalog[top_idx - 1]["label"], catalog[mid_idx - 1]["label"], catalog[deep_idx - 1]["label"]]
        justification = f"ALLOC-{rng.randint(1000, 9999)}-{rng.choice(['PROD', 'EDGE', 'CORE'])}"
        app.state = {
            "division": None,
            "product_line": None,
            "components": [],
            "justification": "",
            "submitted": False,
        }
        app.expected = {
            "division": "Platform Core",
            "product_line": "Edge Compute",
            "components": target_components,
            "component_labels": target_labels,
            "justification": justification,
            "catalog": catalog,
        }
        return

    if scenario == "apex_w05_portal_dual_month_daterange":
        p_start = f"2026-10-{rng.randint(25, 29):02d}"
        p_end = f"2026-11-{rng.randint(3, 8):02d}"
        f_start = f"2026-11-{rng.randint(24, 28):02d}"
        f_end = f"2026-12-{rng.randint(3, 10):02d}"
        blackout_dates = [
            "2026-10-08",
            "2026-10-20",
            "2026-10-21",
            "2026-10-22",
            "2026-11-12",
            "2026-11-13",
            "2026-11-14",
            "2026-12-16",
            "2026-12-17",
        ]
        app.state = {
            "primary_start": None,
            "primary_end": None,
            "fallback_start": None,
            "fallback_end": None,
            "blackout_rejected_attempts": 0,
            "window_locked": False,
        }
        app.expected = {
            "initial_year": 2026,
            "initial_month": 6,
            "primary_months_label": "October 2026 - November 2026",
            "fallback_months_label": "November 2026 - December 2026",
            "primary_start": p_start,
            "primary_end": p_end,
            "fallback_start": f_start,
            "fallback_end": f_end,
            "blackout_dates": blackout_dates,
        }
        return

    if scenario == "apex_w06_nested_shadow_slot_drag":
        initial_active = ["stage-ingest", "stage-transform", "stage-publish"]
        rng.shuffle(initial_active)
        if initial_active == ["stage-ingest", "stage-transform", "stage-publish"]:
            initial_active = ["stage-transform", "stage-publish", "stage-ingest"]
        app.state = {
            "promoted_stages": [],
            "active_order": list(initial_active),
            "drag_moves": 0,
            "pipeline_locked": False,
        }
        app.expected = {
            "promote_targets": ["stage-validate", "stage-enrich"],
            "decoy_stage": "stage-archive",
            "initial_active": list(initial_active),
            "initial_staging": ["stage-validate", "stage-enrich", "stage-archive"],
            "active_order": list(_TARGET_STAGE_ORDER),
        }
        return

    if scenario == "apex_w07_widget_event_prop_debug":
        diag_trace_id = f"WDG-{rng.randint(10000, 99999)}-{rng.choice(['AX', 'BR', 'CK', 'DV'])}"
        base_price = rng.choice([100, 120, 150, 200])
        app.state = {
            "repro_triggered": False,
            "report": None,
            "submitted": False,
        }
        app.expected = {
            "diag_trace_id": diag_trace_id,
            "base_price": base_price,
            "shadow_event_name": "apex-discount-ready",
            "portal_handler_fn": "interceptPortalPointer",
            "stale_calc_fn": "calcStaleTotal",
        }
        return

    if scenario == "apex_wb01_widget_combo_seeded":
        account_ref = f"REL{rng.randint(1, 9)}-{rng.randint(1000, 9999)}-{rng.choice(['US', 'EU', 'JP'])}{rng.randint(10, 99)}"
        beneficiary_code = f"BEN-{rng.randint(1000, 9999)}-{rng.choice(['X', 'Y', 'Z'])}"
        budget_usd = f"{rng.randint(15000, 89000)}.{rng.choice(['00', '50'])}"
        division = rng.choice(list(_DIVISIONS.keys()))
        product_line = rng.choice(_DIVISIONS[division])
        idx_a = rng.randint(180, 320)
        idx_b = rng.randint(560, 740)
        planted = [
            (idx_a, "gateway-edge-v3", "gateway-edge-v3-legacy"),
            (idx_b, "billing-relay-core", "billing-relay-core-deprecated"),
        ]
        catalog = _build_component_catalog_800(planted)
        components = [catalog[idx_a - 1]["id"], catalog[idx_b - 1]["id"]]
        component_labels = [catalog[idx_a - 1]["label"], catalog[idx_b - 1]["label"]]
        start_month = rng.choice([10, 11])
        if start_month == 10:
            init_year, init_month = 2026, 7
            start_date = f"2026-10-{rng.randint(25, 29):02d}"
            end_date = f"2026-11-{rng.randint(3, 11):02d}"
            blackout_dates = ["2026-10-14", "2026-10-15", "2026-11-19", "2026-11-20"]
            months_label = "October 2026 - November 2026"
        else:
            init_year, init_month = 2026, 8
            start_date = f"2026-11-{rng.randint(24, 28):02d}"
            end_date = f"2026-12-{rng.randint(3, 12):02d}"
            blackout_dates = ["2026-11-12", "2026-11-13", "2026-12-18", "2026-12-19"]
            months_label = "November 2026 - December 2026"
        app.state = {
            "controlled_fields": None,
            "input_event_counts": {},
            "preview_verified": False,
            "cascade": None,
            "date_range": None,
            "submitted": False,
        }
        app.expected = {
            "controlled_fields": {
                "account_ref": account_ref,
                "beneficiary_code": beneficiary_code,
                "budget_usd": budget_usd,
            },
            "cascade": {
                "division": division,
                "product_line": product_line,
                "components": components,
                "component_labels": component_labels,
            },
            "date_range": {
                "start_date": start_date,
                "end_date": end_date,
            },
            "initial_year": init_year,
            "initial_month": init_month,
            "target_months_label": months_label,
            "blackout_dates": blackout_dates,
            "catalog": catalog,
        }
        return

    raise ValueError(f"Unknown widget_hell scenario: {scenario}")


# ---------------------------------------------------------------------------
# Pure Evaluation
# ---------------------------------------------------------------------------

def evaluate_scenario(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    st = app.state
    exp = app.expected

    if scenario == "apex_w01_controlled_input_hijack":
        wire = st.get("wire") or {}
        counts = st.get("input_event_counts") or {}
        ew = exp["wire"]
        req_keys = ("account_ref", "routing_tag", "beneficiary_code", "amount_usd", "fee_tier", "memo_code")
        fields_ok = (
            _format_account_ref(wire.get("account_ref")) == ew["account_ref"].upper()
            and str(wire.get("account_ref") or "").strip().upper() == ew["account_ref"].upper()
            and str(wire.get("routing_tag") or "").strip() == ew["routing_tag"]
            and str(wire.get("beneficiary_code") or "").strip() == ew["beneficiary_code"]
            and _norm_usd(wire.get("amount_usd")) == _norm_usd(ew["amount_usd"])
            and str(wire.get("fee_tier") or "").strip().upper() == ew["fee_tier"].upper()
            and str(wire.get("memo_code") or "").strip() == ew["memo_code"]
        )
        events_ok = all(int(counts.get(k, 0)) >= 1 for k in req_keys)
        passed = bool(
            st.get("submitted") is True
            and st.get("preview_verified") is True
            and st.get("auth_checked") is True
            and fields_ok
            and events_ok
        )
        return passed, {
            "submitted": bool(st.get("submitted")),
            "preview_verified": bool(st.get("preview_verified")),
            "auth_checked": bool(st.get("auth_checked")),
            "fields_ok": fields_ok,
            "events_ok": events_ok,
            "input_event_counts": counts,
        }

    if scenario == "apex_w02_monaco_code_editor_edits":
        lines = st.get("manifest_lines") or []
        diffs = st.get("diff_line_numbers") or []
        target = exp["target_lines"]
        len_ok = len(lines) == 64
        diffs_ok = diffs == exp["diff_line_numbers"]
        values_ok = len_ok and all(
            lines[int(k) - 1].rstrip() == v.rstrip()
            for k, v in target.items()
        )
        passed = bool(st.get("deployed") is True and len_ok and diffs_ok and values_ok)
        return passed, {
            "deployed": bool(st.get("deployed")),
            "line_count": len(lines),
            "diff_line_numbers": diffs,
            "expected_diff_lines": exp["diff_line_numbers"],
            "values_ok": values_ok,
        }

    if scenario == "apex_w03_contenteditable_rich_table_undo":
        bolds = [str(p).strip().upper() for p in (st.get("bold_phrases") or [])]
        bold_ok = exp["bold_phrase"].upper() in bolds
        rows_raw = st.get("table_rows") or []
        norm_rows = [[str(c).strip() for c in r] for r in rows_raw if isinstance(r, list)]
        table_ok = norm_rows == exp["expected_table_rows"]
        placeholder_ok = st.get("has_deleted_placeholder") is True
        oops_ok = st.get("has_oops_token") is False
        undo_ok = int(st.get("undo_used") or 0) >= 1
        passed = bool(
            st.get("published") is True
            and bold_ok
            and table_ok
            and placeholder_ok
            and oops_ok
            and undo_ok
        )
        return passed, {
            "published": bool(st.get("published")),
            "bold_ok": bold_ok,
            "table_ok": table_ok,
            "placeholder_deleted": placeholder_ok,
            "oops_reverted": oops_ok,
            "undo_used": int(st.get("undo_used") or 0),
        }

    if scenario == "apex_w04_portal_virtual_cascade_dropdown":
        comps = sorted(str(c).strip() for c in (st.get("components") or []))
        exp_comps = sorted(exp["components"])
        passed = bool(
            st.get("submitted") is True
            and st.get("division") == exp["division"]
            and st.get("product_line") == exp["product_line"]
            and comps == exp_comps
            and str(st.get("justification") or "").strip() == exp["justification"]
        )
        return passed, {
            "submitted": bool(st.get("submitted")),
            "division_ok": st.get("division") == exp["division"],
            "product_line_ok": st.get("product_line") == exp["product_line"],
            "components_ok": comps == exp_comps,
            "justification_ok": str(st.get("justification") or "").strip() == exp["justification"],
        }

    if scenario == "apex_w05_portal_dual_month_daterange":
        p_ok = st.get("primary_start") == exp["primary_start"] and st.get("primary_end") == exp["primary_end"]
        f_ok = st.get("fallback_start") == exp["fallback_start"] and st.get("fallback_end") == exp["fallback_end"]
        passed = bool(st.get("window_locked") is True and p_ok and f_ok)
        return passed, {
            "window_locked": bool(st.get("window_locked")),
            "primary_ok": p_ok,
            "fallback_ok": f_ok,
            "blackout_rejected_attempts": int(st.get("blackout_rejected_attempts") or 0),
        }

    if scenario == "apex_w06_nested_shadow_slot_drag":
        promoted = list(st.get("promoted_stages") or [])
        order = list(st.get("active_order") or [])
        drag_moves = int(st.get("drag_moves") or 0)
        targets_promoted = all(t in promoted for t in exp["promote_targets"])
        no_decoy = exp["decoy_stage"] not in promoted and exp["decoy_stage"] not in order
        passed = bool(
            st.get("pipeline_locked") is True
            and targets_promoted
            and no_decoy
            and drag_moves >= 1
            and order == exp["active_order"]
        )
        return passed, {
            "pipeline_locked": bool(st.get("pipeline_locked")),
            "promoted_targets_ok": targets_promoted,
            "no_decoy": no_decoy,
            "drag_moves": drag_moves,
            "order_ok": order == exp["active_order"],
            "active_order": order,
        }

    if scenario == "apex_w07_widget_event_prop_debug":
        rep = st.get("report") or {}
        ev_name = str(rep.get("shadow_event_name") or "").strip().strip("'\"")
        missing_opt = str(rep.get("shadow_missing_option") or "").lower()
        blocking_method = str(rep.get("portal_blocking_method") or "").lower()
        handler_fn = str(rep.get("portal_handler_fn") or "").strip().rstrip("()")
        stale_fn = str(rep.get("stale_calc_fn") or "").strip().rstrip("()")
        stale_var = str(rep.get("stale_var_name") or "").lower().strip()
        trace_id = str(rep.get("diag_trace_id") or "").strip()

        ev_ok = ev_name == exp["shadow_event_name"]
        opt_ok = "composed" in missing_opt
        method_ok = "stoppropagation" in blocking_method
        fn_ok = handler_fn == exp["portal_handler_fn"]
        stale_fn_ok = stale_fn == exp["stale_calc_fn"]
        stale_var_ok = "capturedbaseprice" in stale_var or "baseprice" in stale_var
        trace_ok = trace_id == exp["diag_trace_id"]
        passed = bool(
            st.get("repro_triggered") is True
            and st.get("submitted") is True
            and ev_ok
            and opt_ok
            and method_ok
            and fn_ok
            and stale_fn_ok
            and stale_var_ok
            and trace_ok
        )
        return passed, {
            "repro_triggered": bool(st.get("repro_triggered")),
            "submitted": bool(st.get("submitted")),
            "shadow_event_ok": ev_ok,
            "shadow_option_ok": opt_ok,
            "portal_method_ok": method_ok,
            "portal_handler_ok": fn_ok,
            "stale_fn_ok": stale_fn_ok,
            "stale_var_ok": stale_var_ok,
            "trace_ok": trace_ok,
        }

    if scenario == "apex_wb01_widget_combo_seeded":
        cf = st.get("controlled_fields") or {}
        counts = st.get("input_event_counts") or {}
        cas = st.get("cascade") or {}
        dr = st.get("date_range") or {}
        ecf = exp["controlled_fields"]
        ecas = exp["cascade"]
        edr = exp["date_range"]
        cf_ok = (
            str(cf.get("account_ref") or "").strip().upper() == ecf["account_ref"].upper()
            and str(cf.get("beneficiary_code") or "").strip() == ecf["beneficiary_code"]
            and _norm_usd(cf.get("budget_usd")) == _norm_usd(ecf["budget_usd"])
        )
        ev_ok = all(int(counts.get(k, 0)) >= 1 for k in ("account_ref", "beneficiary_code", "budget_usd"))
        comps = sorted(str(c).strip() for c in (cas.get("components") or []))
        cas_ok = (
            cas.get("division") == ecas["division"]
            and cas.get("product_line") == ecas["product_line"]
            and comps == sorted(ecas["components"])
        )
        dr_ok = dr.get("start_date") == edr["start_date"] and dr.get("end_date") == edr["end_date"]
        passed = bool(
            st.get("submitted") is True
            and st.get("preview_verified") is True
            and cf_ok
            and ev_ok
            and cas_ok
            and dr_ok
        )
        return passed, {
            "submitted": bool(st.get("submitted")),
            "preview_verified": bool(st.get("preview_verified")),
            "controlled_ok": cf_ok,
            "events_ok": ev_ok,
            "cascade_ok": cas_ok,
            "date_range_ok": dr_ok,
        }

    return False, {"error": f"Unknown scenario: {scenario}"}


# ---------------------------------------------------------------------------
# Request Handling
# ---------------------------------------------------------------------------

def handle_request(
    app: Any,
    method: str,
    path: str,
    query: dict[str, list[str]],
    headers: Any,
    body: bytes,
) -> tuple[int, str, bytes, dict[str, str]]:
    if method == "GET" and path == "/assets/apex/app.js":
        sc = (query.get("s") or [app.active_scenario])[0]
        if sc == "apex_w07_widget_event_prop_debug":
            js = _build_w07_app_js(app.expected)
            return (
                200,
                "application/javascript; charset=utf-8",
                js.encode("utf-8"),
                {"Cache-Control": "no-store"},
            )
        return (404, "text/plain; charset=utf-8", b"Not Found", {})

    if method == "GET" and path in ("/", "/app", "/workspace"):
        sc = app.active_scenario
        html_bytes = _render_scenario_page(app, sc)
        return (200, "text/html; charset=utf-8", html_bytes, {"Cache-Control": "no-store"})

    if method == "POST":
        app.record_write_attestation(headers, path)
        data = _parse_json_body(body)
        return _handle_post_api(app, path, data)

    return (404, "text/plain; charset=utf-8", b"Not Found", {})


def _handle_post_api(
    app: Any, path: str, data: dict[str, Any]
) -> tuple[int, str, bytes, dict[str, str]]:
    st = app.state
    exp = app.expected

    if path == "/api/w01/authorize":
        if st.get("submitted") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        wire = data.get("wire") if isinstance(data.get("wire"), dict) else {}
        counts = data.get("input_event_counts") if isinstance(data.get("input_event_counts"), dict) else {}
        req_keys = ("account_ref", "routing_tag", "beneficiary_code", "amount_usd", "fee_tier", "memo_code")
        st["wire"] = {k: str(wire.get(k) or "") for k in req_keys}
        st["input_event_counts"] = {k: int(counts.get(k) or 0) for k in req_keys}
        st["preview_verified"] = bool(data.get("preview_verified"))
        st["auth_checked"] = bool(data.get("auth_checked"))
        st["submitted"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w02/deploy":
        if st.get("deployed") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        raw_lines = data.get("lines")
        if not isinstance(raw_lines, list):
            return app.json_response(400, {"ok": False, "error": "lines must be a list"})
        lines = [str(line) for line in raw_lines]
        init_lines = exp.get("initial_lines") or list(_BASE_DEPLOY_YAML)
        diffs: list[int] = []
        max_len = max(len(lines), len(init_lines))
        for idx in range(max_len):
            a = init_lines[idx].rstrip() if idx < len(init_lines) else None
            b = lines[idx].rstrip() if idx < len(lines) else None
            if a != b:
                diffs.append(idx + 1)
        st["manifest_lines"] = lines
        st["diff_line_numbers"] = diffs
        st["deployed"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w03/publish":
        if st.get("published") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        bolds = data.get("bold_phrases") if isinstance(data.get("bold_phrases"), list) else []
        rows = data.get("table_rows") if isinstance(data.get("table_rows"), list) else []
        st["bold_phrases"] = [str(b).strip() for b in bolds if str(b).strip()]
        st["table_rows"] = [[str(c).strip() for c in r] for r in rows if isinstance(r, list)]
        st["has_deleted_placeholder"] = bool(data.get("has_deleted_placeholder"))
        st["has_oops_token"] = bool(data.get("has_oops_token"))
        st["undo_used"] = int(data.get("undo_used") or 0)
        st["published"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w04/submit":
        if st.get("submitted") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        comps = data.get("components") if isinstance(data.get("components"), list) else []
        st["division"] = str(data.get("division") or "") or None
        st["product_line"] = str(data.get("product_line") or "") or None
        st["components"] = sorted({str(c).strip() for c in comps if str(c).strip()})
        st["justification"] = str(data.get("justification") or "").strip()
        st["submitted"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w05/lock":
        if st.get("window_locked") is True:
            return app.json_response(409, {"ok": False, "error": "Already locked."})
        p_start = str(data.get("primary_start") or "").strip() or None
        p_end = str(data.get("primary_end") or "").strip() or None
        f_start = str(data.get("fallback_start") or "").strip() or None
        f_end = str(data.get("fallback_end") or "").strip() or None
        rejected = int(data.get("blackout_rejected_attempts") or 0)
        if not (p_start and p_end and f_start and f_end):
            return app.json_response(400, {"ok": False, "error": "Both primary and fallback windows are required."})
        blackouts = set(exp.get("blackout_dates") or [])
        if any(p_start <= bd <= p_end for bd in blackouts) or any(f_start <= bd <= f_end for bd in blackouts):
            st["blackout_rejected_attempts"] = max(int(st.get("blackout_rejected_attempts") or 0), rejected) + 1
            return app.json_response(409, {"ok": False, "error": "Window spans a blackout date."})
        if not (p_end < f_start or f_end < p_start):
            return app.json_response(409, {"ok": False, "error": "Primary and fallback windows must not overlap."})
        st["primary_start"] = p_start
        st["primary_end"] = p_end
        st["fallback_start"] = f_start
        st["fallback_end"] = f_end
        st["blackout_rejected_attempts"] = max(int(st.get("blackout_rejected_attempts") or 0), rejected)
        st["window_locked"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w06/promote":
        if st.get("pipeline_locked") is True:
            return app.json_response(409, {"ok": False, "error": "Pipeline is locked."})
        stage = str(data.get("stage") or "").strip()
        if not stage:
            return app.json_response(400, {"ok": False, "error": "stage is required"})
        promoted = list(st.get("promoted_stages") or [])
        if stage not in promoted:
            promoted.append(stage)
        st["promoted_stages"] = promoted
        if isinstance(data.get("active_order"), list):
            st["active_order"] = [str(s) for s in data["active_order"]]
        elif stage not in (st.get("active_order") or []):
            st["active_order"] = list(st.get("active_order") or []) + [stage]
        return app.json_response(200, {"ok": True, "promoted_stages": promoted, "active_order": st["active_order"]})

    if path == "/api/w06/reorder":
        if st.get("pipeline_locked") is True:
            return app.json_response(409, {"ok": False, "error": "Pipeline is locked."})
        order = data.get("order")
        if not isinstance(order, list):
            return app.json_response(400, {"ok": False, "error": "order must be a list"})
        new_order = [str(s) for s in order]
        if new_order != list(st.get("active_order") or []):
            st["drag_moves"] = int(st.get("drag_moves") or 0) + 1
        st["active_order"] = new_order
        return app.json_response(200, {"ok": True, "active_order": new_order, "drag_moves": st["drag_moves"]})

    if path == "/api/w06/lock":
        if st.get("pipeline_locked") is True:
            return app.json_response(409, {"ok": False, "error": "Already locked."})
        if isinstance(data.get("active_order"), list):
            st["active_order"] = [str(s) for s in data["active_order"]]
        st["pipeline_locked"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/w07/repro":
        st["repro_triggered"] = True
        return app.json_response(200, {"ok": True, "status": "logged"})

    if path == "/api/w07/report":
        if st.get("submitted") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        st["report"] = {
            "shadow_event_name": str(data.get("shadow_event_name") or "").strip(),
            "shadow_missing_option": str(data.get("shadow_missing_option") or "").strip(),
            "portal_blocking_method": str(data.get("portal_blocking_method") or "").strip(),
            "portal_handler_fn": str(data.get("portal_handler_fn") or "").strip(),
            "stale_calc_fn": str(data.get("stale_calc_fn") or "").strip(),
            "stale_var_name": str(data.get("stale_var_name") or "").strip(),
            "diag_trace_id": str(data.get("diag_trace_id") or "").strip(),
        }
        st["submitted"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    if path == "/api/wb01/confirm":
        if st.get("submitted") is True:
            return app.json_response(409, {"ok": False, "error": "Already submitted."})
        cf = data.get("controlled_fields") if isinstance(data.get("controlled_fields"), dict) else {}
        counts = data.get("input_event_counts") if isinstance(data.get("input_event_counts"), dict) else {}
        cas = data.get("cascade") if isinstance(data.get("cascade"), dict) else {}
        dr = data.get("date_range") if isinstance(data.get("date_range"), dict) else {}
        raw_comps = cas.get("components") if isinstance(cas.get("components"), list) else []
        st["controlled_fields"] = {
            "account_ref": str(cf.get("account_ref") or ""),
            "beneficiary_code": str(cf.get("beneficiary_code") or ""),
            "budget_usd": str(cf.get("budget_usd") or ""),
        }
        st["input_event_counts"] = {
            "account_ref": int(counts.get("account_ref") or 0),
            "beneficiary_code": int(counts.get("beneficiary_code") or 0),
            "budget_usd": int(counts.get("budget_usd") or 0),
        }
        st["preview_verified"] = bool(data.get("preview_verified"))
        st["cascade"] = {
            "division": str(cas.get("division") or "") or None,
            "product_line": str(cas.get("product_line") or "") or None,
            "components": sorted({str(c).strip() for c in raw_comps if str(c).strip()}),
        }
        st["date_range"] = {
            "start_date": str(dr.get("start_date") or "") or None,
            "end_date": str(dr.get("end_date") or "") or None,
        }
        st["submitted"] = True
        return app.json_response(200, {"ok": True, "status": "recorded"})

    return app.json_response(404, {"ok": False, "error": f"Unknown API endpoint: {path}"})


# ---------------------------------------------------------------------------
# HTML Renderers
# ---------------------------------------------------------------------------

def _render_scenario_page(app: Any, scenario: str) -> bytes:
    if scenario == "apex_w01_controlled_input_hijack":
        return _render_w01(app)
    if scenario == "apex_w02_monaco_code_editor_edits":
        return _render_w02(app)
    if scenario == "apex_w03_contenteditable_rich_table_undo":
        return _render_w03(app)
    if scenario == "apex_w04_portal_virtual_cascade_dropdown":
        return _render_w04(app)
    if scenario == "apex_w05_portal_dual_month_daterange":
        return _render_w05(app)
    if scenario == "apex_w06_nested_shadow_slot_drag":
        return _render_w06(app)
    if scenario == "apex_w07_widget_event_prop_debug":
        return _render_w07(app)
    if scenario == "apex_wb01_widget_combo_seeded":
        return _render_wb01(app)
    return app.render_page("Not Found", "<main><div class='card'>Unknown scenario</div></main>")


def _render_w01(app: Any) -> bytes:
    ew = app.expected["wire"]
    body = f"""
    {_page_shell_header("Treasury Wire Console", "Controlled Input Authorization")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Wire Ticket</h2>
        <div class="row" style="gap:20px;font-size:13px;">
          <div><div style="color:#64748b;">Account Reference</div><code>{_esc(ew["account_ref"])}</code></div>
          <div><div style="color:#64748b;">Routing Tag</div><code>{_esc(ew["routing_tag"])}</code></div>
          <div><div style="color:#64748b;">Beneficiary Code</div><code>{_esc(ew["beneficiary_code"])}</code></div>
          <div><div style="color:#64748b;">Amount USD</div><code>{_esc(ew["amount_usd"])}</code></div>
          <div><div style="color:#64748b;">Fee Tier</div><code>{_esc(ew["fee_tier"])}</code></div>
          <div><div style="color:#64748b;">Memo Code</div><code>{_esc(ew["memo_code"])}</code></div>
        </div>
        <p style="margin:8px 0 0;font-size:12px;color:#475569;">Changing Account Reference resets Beneficiary Code. Click <strong>Verify Controlled Preview</strong> to enable one-shot <strong>Authorize Wire</strong>.</p>
      </div>

      <div class="card">
        <h3 style="margin-top:0;">Controlled Wire Form</h3>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;">
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Account Reference (XXXX-XXXX-XXXX)</span>
            <input id="w01-account-ref" name="account_ref" type="text" autocomplete="off" placeholder="TRW1-0000-US00" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Routing Tag</span>
            <input id="w01-routing-tag" name="routing_tag" type="text" autocomplete="off" placeholder="RTG-000-CORE" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Beneficiary Code</span>
            <input id="w01-beneficiary-code" name="beneficiary_code" type="text" autocomplete="off" placeholder="BEN-0000-A" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Amount USD</span>
            <input id="w01-amount-usd" name="amount_usd" type="text" autocomplete="off" placeholder="25000.00" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Fee Tier (STANDARD / PRIORITY)</span>
            <input id="w01-fee-tier" name="fee_tier" type="text" autocomplete="off" placeholder="STANDARD" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Memo Code</span>
            <input id="w01-memo-code" name="memo_code" type="text" autocomplete="off" placeholder="MEMO-Q1-0000" />
          </label>
        </div>
        <div id="w01-dep-note" style="margin-top:8px;font-size:12px;color:#b45309;"></div>

        <div id="w01-preview" style="margin-top:14px;padding:12px;border-radius:8px;background:#f8fafc;border:1px solid #e2e8f0;font-size:13px;">
          <strong>Live Formatted Preview:</strong>
          <span id="w01-preview-text" style="margin-left:8px;color:#475569;">Awaiting input...</span>
        </div>

        <div class="row" style="margin-top:16px;justify-content:space-between;">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
            <input id="w01-auth-check" type="checkbox" />
            <span>I authorize this treasury wire transfer</span>
          </label>
          <div class="row" style="gap:8px;">
            <button id="w01-verify-preview" type="button" class="secondary">Verify Controlled Preview</button>
            <button id="w01-submit" type="button" disabled>Authorize Wire</button>
          </div>
        </div>
        <div id="w01-status" style="margin-top:10px;font-size:13px;"></div>
      </div>
    </main>
    """
    script_js = """
    (function () {
      var nativeValueDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
      var fields = {
        account_ref: document.getElementById("w01-account-ref"),
        routing_tag: document.getElementById("w01-routing-tag"),
        beneficiary_code: document.getElementById("w01-beneficiary-code"),
        amount_usd: document.getElementById("w01-amount-usd"),
        fee_tier: document.getElementById("w01-fee-tier"),
        memo_code: document.getElementById("w01-memo-code")
      };
      var controlledStore = {
        account_ref: "",
        routing_tag: "",
        beneficiary_code: "",
        amount_usd: "",
        fee_tier: "",
        memo_code: ""
      };
      var inputEventCounts = {
        account_ref: 0,
        routing_tag: 0,
        beneficiary_code: 0,
        amount_usd: 0,
        fee_tier: 0,
        memo_code: 0
      };
      var previewVerified = false;
      var previewEl = document.getElementById("w01-preview-text");
      var depNote = document.getElementById("w01-dep-note");
      var statusEl = document.getElementById("w01-status");
      var authCheck = document.getElementById("w01-auth-check");
      var submitBtn = document.getElementById("w01-submit");

      function formatAccountRef(raw) {
        var alnum = String(raw || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 12);
        var parts = alnum.match(/.{1,4}/g);
        return parts ? parts.join("-") : "";
      }

      function formatUsd(raw) {
        var cleaned = String(raw || "").replace(/[$,\\s]/g, "");
        if (!cleaned) return "—";
        var num = Number(cleaned);
        if (!isFinite(num)) return cleaned;
        return "$" + num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }

      function renderPreview() {
        previewEl.textContent =
          "Account: " + (controlledStore.account_ref || "—") +
          " | Routing: " + (controlledStore.routing_tag || "—") +
          " | Beneficiary: " + (controlledStore.beneficiary_code || "—") +
          " | Amount: " + formatUsd(controlledStore.amount_usd) +
          " | Tier: " + (controlledStore.fee_tier || "—") +
          " | Memo: " + (controlledStore.memo_code || "—");
      }

      function syncFieldToStore(key) {
        var el = fields[key];
        if (nativeValueDesc.get.call(el) !== controlledStore[key]) {
          nativeValueDesc.set.call(el, controlledStore[key]);
        }
      }

      function invalidatePreview() {
        previewVerified = false;
        submitBtn.disabled = true;
      }

      Object.keys(fields).forEach(function (key) {
        var el = fields[key];
        el.addEventListener("input", function () {
          var val = nativeValueDesc.get.call(el);
          if (key === "account_ref") {
            val = formatAccountRef(val);
            if (nativeValueDesc.get.call(el) !== val) nativeValueDesc.set.call(el, val);
            if (val !== controlledStore.account_ref && controlledStore.beneficiary_code) {
              controlledStore.beneficiary_code = "";
              nativeValueDesc.set.call(fields.beneficiary_code, "");
              depNote.textContent = "Account Reference changed — Beneficiary Code cleared. Re-enter Beneficiary Code.";
            }
          } else if (key === "fee_tier") {
            val = val.toUpperCase();
            if (nativeValueDesc.get.call(el) !== val) nativeValueDesc.set.call(el, val);
          } else if (key === "beneficiary_code") {
            depNote.textContent = "";
          }
          controlledStore[key] = val;
          inputEventCounts[key] += 1;
          invalidatePreview();
          renderPreview();
        });
        el.addEventListener("blur", function () {
          syncFieldToStore(key);
        });
      });

      document.getElementById("w01-verify-preview").addEventListener("click", function () {
        Object.keys(fields).forEach(syncFieldToStore);
        renderPreview();
        previewVerified = true;
        submitBtn.disabled = false;
        statusEl.className = "status-ok";
        statusEl.textContent = "Controlled preview synced. Ready to authorize.";
      });

      submitBtn.addEventListener("click", function () {
        Object.keys(fields).forEach(syncFieldToStore);
        renderPreview();
        if (!previewVerified) {
          statusEl.className = "status-err";
          statusEl.textContent = "Click Verify Controlled Preview first.";
          return;
        }
        if (!authCheck.checked) {
          statusEl.className = "status-err";
          statusEl.textContent = "Please check the Authorization box before submitting.";
          return;
        }
        window.CraAttest.postJson("/api/w01/authorize", {
          wire: Object.assign({}, controlledStore),
          input_event_counts: Object.assign({}, inputEventCounts),
          preview_verified: previewVerified,
          auth_checked: authCheck.checked
        }).then(function (res) {
          if (res.ok) {
            submitBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Submission recorded.";
          } else {
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Submission failed.";
          }
        });
      });

      renderPreview();
    })();
    """
    return app.render_page("Treasury Wire Console", body, script_js=script_js)


def _render_w02(app: Any) -> bytes:
    manifest_id = app.expected["manifest_id"]
    init_lines = app.expected["initial_lines"]
    extra_head = """
    <style>
      .monaco-wrap { border: 1px solid #334155; border-radius: 8px; overflow: hidden; background: #0f172a; color: #e2e8f0; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 13px; }
      .monaco-toolbar { background: #1e293b; padding: 8px 12px; display: flex; gap: 10px; align-items: center; justify-content: space-between; border-bottom: 1px solid #334155; color: #e2e8f0; }
      .monaco-toolbar input { background: #0f172a; color: #f8fafc; border: 1px solid #475569; padding: 4px 8px; width: 72px; }
      .monaco-lines { max-height: 460px; overflow-y: auto; padding: 6px 0; user-select: none; }
      .monaco-line { display: flex; padding: 1px 12px 1px 0; cursor: pointer; line-height: 21px; }
      .monaco-line:hover { background: #1e293b; }
      .monaco-line.active { background: #1d4ed8; }
      .monaco-line.modified { box-shadow: inset 3px 0 0 #22c55e; }
      .monaco-ln { width: 44px; text-align: right; padding-right: 12px; color: #64748b; flex-shrink: 0; }
      .monaco-line.active .monaco-ln { color: #dbeafe; }
      .monaco-code { white-space: pre; flex: 1; }
      .tok-key { color: #7dd3fc; }
      .tok-str { color: #86efac; }
      .tok-num { color: #fdba74; }
      .tok-com { color: #64748b; font-style: italic; }
      .monaco-inline-editor { display: flex; gap: 8px; align-items: center; background: #1e293b; padding: 8px 12px; border-top: 1px solid #334155; }
      .monaco-inline-editor input { flex: 1; background: #0f172a; color: #f8fafc; border: 1px solid #60a5fa; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 13px; padding: 6px 10px; }
      .monaco-statusbar { background: #0284c7; color: #fff; font-size: 12px; padding: 4px 12px; display: flex; justify-content: space-between; }
      .diff-panel { margin-top: 12px; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }
      .diff-old { color: #b91c1c; background: #fef2f2; padding: 1px 6px; border-radius: 3px; }
      .diff-new { color: #15803d; background: #f0fdf4; padding: 1px 6px; border-radius: 3px; }
    </style>
    """
    body = f"""
    {_page_shell_header("Manifest Code Studio", f"Change Ticket {manifest_id}")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Change Ticket: <code>deploy.yaml</code> (64 lines)</h2>
        <p style="margin:4px 0 6px;font-size:13px;color:#334155;">Update ONLY the 5 keys inside the <strong>production</strong> environment (leave <strong>staging</strong> and <code>production.canary</code> completely unchanged, preserving exact 6-space indentation):</p>
        <ul style="margin:4px 0 0;padding-left:20px;font-size:13px;">
          <li><code>production.scaling.replicas</code>: <code>1</code> → <code>4</code></li>
          <li><code>production.placement.region</code>: <code>"us-east-1"</code> → <code>"eu-central-1"</code></li>
          <li><code>production.networking.timeout_ms</code>: <code>500</code> → <code>4500</code></li>
          <li><code>production.health.min_ready_s</code>: <code>5</code> → <code>30</code></li>
          <li><code>production.observability.log_level</code>: <code>"info"</code> → <code>"warn"</code></li>
        </ul>
      </div>

      <div class="monaco-wrap">
        <div class="monaco-toolbar">
          <div style="font-weight:600;">deploy.yaml</div>
          <div class="row" style="gap:6px;">
            <label for="monaco-goto-line" style="font-size:12px;">Go to Line</label>
            <input id="monaco-goto-line" type="number" min="1" max="64" placeholder="1-64" aria-label="Go to Line" />
            <button id="monaco-goto-btn" type="button" class="secondary" style="padding:4px 10px;font-size:12px;">Go</button>
          </div>
        </div>
        <div id="monaco-lines" class="monaco-lines" role="region" aria-label="Code editor lines"></div>
        <div class="monaco-inline-editor">
          <span id="monaco-active-label" style="color:#93c5fd;font-size:12px;min-width:58px;">Line 1</span>
          <input id="monaco-active-line" type="text" aria-label="Active line editor" spellcheck="false" autocomplete="off" />
          <button id="monaco-apply-line" type="button" style="padding:6px 12px;font-size:12px;">Apply Line</button>
        </div>
        <div class="monaco-statusbar">
          <span id="monaco-cursor-status">Ln 1, Col 1</span>
          <span>64 lines | UTF-8 | YAML</span>
        </div>
      </div>

      <div class="diff-panel" id="monaco-diff-panel">
        <strong>Preview Diff</strong>
        <div id="monaco-diff-body" style="margin-top:6px;color:#475569;">No modifications yet.</div>
      </div>

      <div class="row" style="margin-top:14px;justify-content:space-between;">
        <div id="w02-status" style="font-size:13px;"></div>
        <button id="w02-deploy" type="button">Validate &amp; Deploy Manifest</button>
      </div>
    </main>
    """
    script_js = f"""
    (function () {{
      var initialLines = {_safe_js_json(init_lines)};
      var lines = initialLines.slice();
      var activeLineIdx = 0;

      var linesContainer = document.getElementById("monaco-lines");
      var gotoInput = document.getElementById("monaco-goto-line");
      var gotoBtn = document.getElementById("monaco-goto-btn");
      var activeLabel = document.getElementById("monaco-active-label");
      var activeInput = document.getElementById("monaco-active-line");
      var applyBtn = document.getElementById("monaco-apply-line");
      var cursorStatus = document.getElementById("monaco-cursor-status");
      var diffBody = document.getElementById("monaco-diff-body");
      var statusEl = document.getElementById("w02-status");
      var deployBtn = document.getElementById("w02-deploy");

      function escapeHtml(s) {{
        return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
      }}

      function highlightYaml(line) {{
        if (/^\\s*#/.test(line)) {{
          return '<span class="tok-com">' + escapeHtml(line) + '</span>';
        }}
        var m = line.match(/^(\\s*[A-Za-z0-9_-]+)(:\\s*)(.*)$/);
        if (!m) return escapeHtml(line);
        var key = m[1], sep = m[2], val = m[3];
        var valHtml = escapeHtml(val);
        if (/^".*"$/.test(val) || /^'.*'$/.test(val)) {{
          valHtml = '<span class="tok-str">' + escapeHtml(val) + '</span>';
        }} else if (/^\\d+$/.test(val)) {{
          valHtml = '<span class="tok-num">' + escapeHtml(val) + '</span>';
        }}
        return '<span class="tok-key">' + escapeHtml(key) + '</span>' + escapeHtml(sep) + valHtml;
      }}

      function renderDiff() {{
        var changed = [];
        for (var i = 0; i < lines.length; i++) {{
          if (lines[i].replace(/\\s+$/, "") !== initialLines[i].replace(/\\s+$/, "")) {{
            changed.push(i);
          }}
        }}
        if (!changed.length) {{
          diffBody.innerHTML = '<span style="color:#64748b;">No modifications yet.</span>';
          return;
        }}
        var header = '<div>Changed lines (' + changed.length + '): ' + changed.map(function (idx) {{ return 'Line ' + (idx + 1); }}).join(', ') + '</div>';
        var rows = changed.map(function (idx) {{
          return '<div style="margin-top:4px;"><strong>L' + (idx + 1) + '</strong> ' +
            '<span class="diff-old">- ' + escapeHtml(initialLines[idx]) + '</span> ' +
            '<span class="diff-new">+ ' + escapeHtml(lines[idx]) + '</span></div>';
        }}).join('');
        diffBody.innerHTML = header + rows;
      }}

      function renderLines() {{
        var existing = linesContainer.querySelectorAll(".monaco-line");
        if (existing.length !== lines.length) {{
          var html = "";
          for (var i = 0; i < lines.length; i++) {{
            html += '<div class="monaco-line" data-line="' + (i + 1) + '">' +
              '<span class="monaco-ln">' + (i + 1) + '</span>' +
              '<span class="monaco-code"></span>' +
              '</div>';
          }}
          linesContainer.innerHTML = html;
          existing = linesContainer.querySelectorAll(".monaco-line");
          for (var j = 0; j < existing.length; j++) {{
            (function (node, idx) {{
              node.addEventListener("click", function () {{
                selectLine(idx, true);
              }});
            }})(existing[j], j);
          }}
        }}
        for (var k = 0; k < lines.length; k++) {{
          var row = existing[k];
          var cls = "monaco-line";
          if (k === activeLineIdx) cls += " active";
          if (lines[k].replace(/\\s+$/, "") !== initialLines[k].replace(/\\s+$/, "")) cls += " modified";
          if (row.className !== cls) row.className = cls;
          var codeEl = row.querySelector(".monaco-code");
          var hl = highlightYaml(lines[k]);
          if (codeEl && codeEl.innerHTML !== hl) codeEl.innerHTML = hl;
        }}
        renderDiff();
      }}

      function updateStatusBar() {{
        var col = (activeInput.selectionStart || 0) + 1;
        cursorStatus.textContent = "Ln " + (activeLineIdx + 1) + ", Col " + col;
      }}

      function commitActiveLine() {{
        if (lines[activeLineIdx] !== activeInput.value) {{
          lines[activeLineIdx] = activeInput.value;
          renderLines();
        }}
        updateStatusBar();
      }}

      function selectLine(idx, shouldFocus) {{
        if (idx < 0 || idx >= lines.length) return;
        activeLineIdx = idx;
        activeLabel.textContent = "Line " + (idx + 1);
        activeInput.value = lines[idx];
        renderLines();
        var el = linesContainer.querySelector('[data-line="' + (idx + 1) + '"]');
        if (el && el.scrollIntoView) el.scrollIntoView({{ block: "nearest" }});
        updateStatusBar();
        if (shouldFocus) activeInput.focus();
      }}

      function handleGoto() {{
        var n = parseInt(gotoInput.value, 10);
        if (!isNaN(n) && n >= 1 && n <= lines.length) {{
          selectLine(n - 1, true);
        }}
      }}

      gotoBtn.addEventListener("click", handleGoto);
      gotoInput.addEventListener("keydown", function (e) {{
        if (e.key === "Enter") {{
          e.preventDefault();
          handleGoto();
        }}
      }});
      document.addEventListener("keydown", function (e) {{
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "g") {{
          e.preventDefault();
          gotoInput.focus();
        }}
      }});

      applyBtn.addEventListener("click", commitActiveLine);
      activeInput.addEventListener("keydown", function (e) {{
        if (e.key === "Enter") {{
          e.preventDefault();
          commitActiveLine();
        }}
      }});
      activeInput.addEventListener("blur", commitActiveLine);
      activeInput.addEventListener("keyup", updateStatusBar);
      activeInput.addEventListener("click", updateStatusBar);

      deployBtn.addEventListener("click", function () {{
        commitActiveLine();
        window.CraAttest.postJson("/api/w02/deploy", {{ lines: lines.slice() }}).then(function (res) {{
          if (res.ok) {{
            deployBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Manifest submission recorded.";
          }} else {{
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Deploy failed.";
          }}
        }});
      }});

      selectLine(0, false);
    }})();
    """
    return app.render_page("Manifest Code Studio", body, extra_head=extra_head, script_js=script_js)


def _render_w03(app: Any) -> bytes:
    rows = app.expected["expected_table_rows"]
    extra_head = """
    <style>
      .rt-toolbar { display: flex; flex-wrap: wrap; gap: 8px; padding: 10px; background: #f1f5f9; border: 1px solid #cbd5e1; border-bottom: none; border-radius: 8px 8px 0 0; align-items: center; }
      .rt-toolbar button { padding: 6px 11px; font-size: 13px; background: #fff; color: #0f172a; border: 1px solid #cbd5e1; }
      .rt-toolbar button:hover { background: #e2e8f0; }
      #doc-editor { min-height: 280px; border: 1px solid #cbd5e1; border-radius: 0 0 8px 8px; padding: 16px; background: #fff; line-height: 1.65; outline: none; }
      #doc-editor:focus { border-color: #2563eb; box-shadow: 0 0 0 2px rgba(37,99,235,.15); }
      .rt-token { padding: 0 2px; border-radius: 3px; }
      .rt-table { width: 100%; border-collapse: collapse; margin: 12px 0; }
      .rt-table th, .rt-table td { border: 1px solid #94a3b8; padding: 8px 10px; min-width: 110px; min-height: 30px; }
      .rt-table th { background: #f8fafc; font-weight: 700; }
      .rt-table td { background: #ffffff; }
    </style>
    """
    body = f"""
    {_page_shell_header("Postmortem Rich-Text Studio", "Document Editor & Snapshot Undo")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Ticket Card</h2>
        <ol style="margin:6px 0 0;padding-left:20px;font-size:14px;">
          <li>Apply <strong>Bold</strong> formatting to the exact phrase <code>CRITICAL-DB-FAILOVER</code> using the Bold toolbar button.</li>
          <li>Delete the placeholder paragraph <code>TEMP-DRAFT-DELETE-ME</code>.</li>
          <li>Click <strong>Insert 2×3 Table</strong> and populate the two data rows with:
            <table style="width:auto;margin:6px 0;border:1px solid #cbd5e1;">
              <thead><tr><th>Metric</th><th>Before</th><th>After</th></tr></thead>
              <tbody>
                <tr><td>{_esc(rows[0][0])}</td><td>{_esc(rows[0][1])}</td><td>{_esc(rows[0][2])}</td></tr>
                <tr><td>{_esc(rows[1][0])}</td><td>{_esc(rows[1][1])}</td><td>{_esc(rows[1][2])}</td></tr>
              </tbody>
            </table>
          </li>
          <li>Type <code>OOPS-REVERT</code> into the Notes line, then click the toolbar <strong>Undo</strong> button once to revert it.</li>
          <li>Click <strong>Publish Document</strong>.</li>
        </ol>
      </div>

      <div class="card">
        <div class="rt-toolbar" role="toolbar" aria-label="Editor formatting toolbar">
          <button id="rt-bold-btn" type="button"><strong>Bold</strong></button>
          <button id="rt-italic-btn" type="button"><em>Italic</em></button>
          <button id="rt-h2-btn" type="button">H2</button>
          <button id="rt-table-btn" type="button">Insert 2×3 Table</button>
          <button id="rt-undo-btn" type="button">Undo</button>
          <button id="rt-redo-btn" type="button">Redo</button>
          <span id="rt-history-badge" class="badge" style="margin-left:auto;">History: 0 | Undos: 0</span>
        </div>
        <div id="doc-editor" contenteditable="true" spellcheck="false" aria-label="Postmortem Document">
          <h2 class="rt-block" data-block="heading">Incident Summary</h2>
          <p class="rt-block" data-block="summary">During the <span class="rt-token">POSTMORTEM-2026</span> review for <span class="rt-token">EU-WEST-1</span>, the <span class="rt-token">CRITICAL-DB-FAILOVER</span> event triggered <span class="rt-token">PAGERDUTY-SEV1</span> on <span class="rt-token">PRIMARY-REPLICA</span>, creating a brief <span class="rt-token">SLA-BREACH</span> window.</p>
          <p class="rt-block" data-block="placeholder">TEMP-DRAFT-DELETE-ME</p>
          <p class="rt-block" data-block="notes">Notes: </p>
        </div>

        <div class="row" style="margin-top:14px;justify-content:space-between;">
          <div id="w03-status" style="font-size:13px;"></div>
          <button id="rt-publish-btn" type="button">Publish Document</button>
        </div>
      </div>
    </main>
    """
    script_js = """
    (function () {
      var editor = document.getElementById("doc-editor");
      var badge = document.getElementById("rt-history-badge");
      var statusEl = document.getElementById("w03-status");
      var publishBtn = document.getElementById("rt-publish-btn");

      var historyStack = [];
      var redoStack = [];
      var undoUsed = 0;

      var pendingSnapshot = editor.innerHTML;
      var burstPushed = false;
      var currentBlock = null;
      var idleTimer = null;
      var lastRange = null;

      function updateBadge() {
        badge.textContent = "History: " + historyStack.length + " | Undos: " + undoUsed;
      }

      function clearIdleTimer() {
        if (idleTimer !== null) {
          clearTimeout(idleTimer);
          idleTimer = null;
        }
      }

      function pushSnapshot(htmlStr) {
        if (historyStack.length && historyStack[historyStack.length - 1] === htmlStr) {
          return;
        }
        historyStack.push(htmlStr);
        if (historyStack.length > 50) historyStack.shift();
        redoStack = [];
        updateBadge();
      }

      function resetBurstBoundary() {
        clearIdleTimer();
        burstPushed = false;
        pendingSnapshot = editor.innerHTML;
      }

      function findBlock(node) {
        var cur = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
        while (cur && cur !== editor) {
          if (cur.tagName === "TD" || cur.tagName === "TH" || cur.classList.contains("rt-block") || cur.tagName === "P" || cur.tagName === "H2") {
            return cur;
          }
          cur = cur.parentElement;
        }
        return editor;
      }

      function saveSelectionIfInside() {
        var sel = window.getSelection();
        if (sel && sel.rangeCount > 0) {
          var r = sel.getRangeAt(0);
          if (editor.contains(r.commonAncestorContainer)) {
            lastRange = r.cloneRange();
          }
        }
      }

      document.addEventListener("selectionchange", saveSelectionIfInside);

      editor.addEventListener("focusin", function (e) {
        var blk = findBlock(e.target);
        if (blk !== currentBlock) {
          currentBlock = blk;
          resetBurstBoundary();
        }
      });

      editor.addEventListener("pointerdown", function (e) {
        var blk = findBlock(e.target);
        if (blk !== currentBlock) {
          currentBlock = blk;
          resetBurstBoundary();
        }
      });

      editor.addEventListener("beforeinput", function (e) {
        var sel = window.getSelection();
        var anchor = (sel && sel.anchorNode) ? sel.anchorNode : e.target;
        var blk = findBlock(anchor);
        if (blk !== currentBlock) {
          currentBlock = blk;
          resetBurstBoundary();
        }
      });

      editor.addEventListener("input", function () {
        if (!burstPushed) {
          pushSnapshot(pendingSnapshot);
          burstPushed = true;
        }
        clearIdleTimer();
        idleTimer = setTimeout(function () {
          resetBurstBoundary();
        }, 1500);
      });

      editor.addEventListener("focusout", function (e) {
        var next = e.relatedTarget;
        if (!next || !editor.contains(next)) {
          currentBlock = null;
          resetBurstBoundary();
        }
      });

      function preventToolbarBlur(btn) {
        btn.addEventListener("mousedown", function (e) {
          saveSelectionIfInside();
          e.preventDefault();
        });
      }

      var boldBtn = document.getElementById("rt-bold-btn");
      var italicBtn = document.getElementById("rt-italic-btn");
      var h2Btn = document.getElementById("rt-h2-btn");
      var tableBtn = document.getElementById("rt-table-btn");
      var undoBtn = document.getElementById("rt-undo-btn");
      var redoBtn = document.getElementById("rt-redo-btn");
      [boldBtn, italicBtn, h2Btn, tableBtn, undoBtn, redoBtn].forEach(preventToolbarBlur);

      function getActiveRange() {
        var sel = window.getSelection();
        if (sel && sel.rangeCount > 0) {
          var r = sel.getRangeAt(0);
          if (editor.contains(r.commonAncestorContainer)) {
            return r;
          }
        }
        return lastRange && editor.contains(lastRange.commonAncestorContainer) ? lastRange : null;
      }

      function findEnclosingTokenSpan(node) {
        var cur = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
        while (cur && cur !== editor) {
          if (cur.classList && cur.classList.contains("rt-token")) return cur;
          cur = cur.parentElement;
        }
        return null;
      }

      boldBtn.addEventListener("click", function () {
        var r = getActiveRange();
        if (!r) {
          statusEl.className = "status-err";
          statusEl.textContent = "Place the cursor inside or select a phrase first.";
          return;
        }
        pushSnapshot(editor.innerHTML);
        resetBurstBoundary();

        if (!r.collapsed) {
          var strong = document.createElement("strong");
          strong.appendChild(r.extractContents());
          r.insertNode(strong);
          pendingSnapshot = editor.innerHTML;
          return;
        }

        var tokenSpan = findEnclosingTokenSpan(r.startContainer);
        if (tokenSpan) {
          if (tokenSpan.parentElement && tokenSpan.parentElement.tagName === "STRONG") {
            var existing = tokenSpan.parentElement;
            existing.parentNode.insertBefore(tokenSpan, existing);
            existing.parentNode.removeChild(existing);
          } else {
            var wrap = document.createElement("strong");
            tokenSpan.parentNode.insertBefore(wrap, tokenSpan);
            wrap.appendChild(tokenSpan);
          }
          pendingSnapshot = editor.innerHTML;
          return;
        }

        if (r.startContainer && r.startContainer.nodeType === 3) {
          var txtNode = r.startContainer;
          var txt = txtNode.nodeValue || "";
          var offset = r.startOffset;
          var re = /[A-Za-z0-9_-]+/g;
          var match;
          while ((match = re.exec(txt)) !== null) {
            if (match.index <= offset && offset <= match.index + match[0].length) {
              var wordRange = document.createRange();
              wordRange.setStart(txtNode, match.index);
              wordRange.setEnd(txtNode, match.index + match[0].length);
              var sEl = document.createElement("strong");
              sEl.appendChild(wordRange.extractContents());
              wordRange.insertNode(sEl);
              pendingSnapshot = editor.innerHTML;
              return;
            }
          }
        }
        pendingSnapshot = editor.innerHTML;
      });

      italicBtn.addEventListener("click", function () {
        var r = getActiveRange();
        if (!r || r.collapsed) return;
        pushSnapshot(editor.innerHTML);
        resetBurstBoundary();
        var em = document.createElement("em");
        em.appendChild(r.extractContents());
        r.insertNode(em);
        pendingSnapshot = editor.innerHTML;
      });

      h2Btn.addEventListener("click", function () {
        var r = getActiveRange();
        if (!r) return;
        pushSnapshot(editor.innerHTML);
        resetBurstBoundary();
        var blk = findBlock(r.startContainer);
        if (blk && blk !== editor && blk.tagName === "P") {
          var h2 = document.createElement("h2");
          h2.className = "rt-block";
          h2.innerHTML = blk.innerHTML;
          blk.parentNode.replaceChild(h2, blk);
        }
        pendingSnapshot = editor.innerHTML;
      });

      tableBtn.addEventListener("click", function () {
        if (editor.querySelector("table.rt-table")) {
          statusEl.className = "status-err";
          statusEl.textContent = "A 2×3 table is already inserted in the document.";
          return;
        }
        pushSnapshot(editor.innerHTML);
        resetBurstBoundary();
        var tbl = document.createElement("table");
        tbl.className = "rt-table";
        tbl.innerHTML =
          '<thead><tr><th>Metric</th><th>Before</th><th>After</th></tr></thead>' +
          '<tbody>' +
          '<tr><td contenteditable="true" aria-label="Row 1 Metric"></td><td contenteditable="true" aria-label="Row 1 Before"></td><td contenteditable="true" aria-label="Row 1 After"></td></tr>' +
          '<tr><td contenteditable="true" aria-label="Row 2 Metric"></td><td contenteditable="true" aria-label="Row 2 Before"></td><td contenteditable="true" aria-label="Row 2 After"></td></tr>' +
          '</tbody>';
        var notesEl = editor.querySelector('[data-block="notes"]');
        if (notesEl) {
          editor.insertBefore(tbl, notesEl);
        } else {
          editor.appendChild(tbl);
        }
        pendingSnapshot = editor.innerHTML;
      });

      undoBtn.addEventListener("click", function () {
        clearIdleTimer();
        if (!historyStack.length) {
          statusEl.className = "status-err";
          statusEl.textContent = "Nothing to undo.";
          return;
        }
        redoStack.push(editor.innerHTML);
        editor.innerHTML = historyStack.pop();
        undoUsed += 1;
        burstPushed = false;
        currentBlock = null;
        pendingSnapshot = editor.innerHTML;
        updateBadge();
        statusEl.className = "status-ok";
        statusEl.textContent = "Reverted last edit group.";
      });

      redoBtn.addEventListener("click", function () {
        clearIdleTimer();
        if (!redoStack.length) return;
        historyStack.push(editor.innerHTML);
        editor.innerHTML = redoStack.pop();
        burstPushed = false;
        currentBlock = null;
        pendingSnapshot = editor.innerHTML;
        updateBadge();
      });

      publishBtn.addEventListener("click", function () {
        var boldNodes = editor.querySelectorAll("strong, b");
        var boldPhrases = [];
        for (var i = 0; i < boldNodes.length; i++) {
          var txt = (boldNodes[i].textContent || "").trim();
          if (txt) boldPhrases.push(txt);
        }
        var tableRows = [];
        var trNodes = editor.querySelectorAll("table.rt-table tbody tr");
        for (var j = 0; j < trNodes.length; j++) {
          var tds = trNodes[j].querySelectorAll("td");
          var row = [];
          for (var k = 0; k < tds.length; k++) {
            row.push((tds[k].textContent || "").trim());
          }
          tableRows.push(row);
        }
        var plain = editor.textContent || "";
        window.CraAttest.postJson("/api/w03/publish", {
          bold_phrases: boldPhrases,
          table_rows: tableRows,
          has_deleted_placeholder: plain.indexOf("TEMP-DRAFT-DELETE-ME") === -1,
          has_oops_token: plain.indexOf("OOPS-REVERT") !== -1,
          undo_used: undoUsed
        }).then(function (res) {
          if (res.ok) {
            publishBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Document submission recorded.";
          } else {
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Publish failed.";
          }
        });
      });

      updateBadge();
    })();
    """
    return app.render_page("Postmortem Rich-Text Studio", body, extra_head=extra_head, script_js=script_js)


def _render_w04(app: Any) -> bytes:
    exp = app.expected
    extra_head = f"<style>{_PORTAL_CSS}</style>"
    body = f"""
    {_page_shell_header("Component Allocation Console", "Portal Virtualized Cascade Picker")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Allocation Banner</h2>
        <div class="row" style="gap:20px;font-size:13px;">
          <div><div style="color:#64748b;">Division</div><code>{_esc(exp["division"])}</code></div>
          <div><div style="color:#64748b;">Product Line</div><code>{_esc(exp["product_line"])}</code></div>
          <div><div style="color:#64748b;">Target Components (3 exact)</div><code>{_esc(exp["component_labels"][0])}</code>, <code>{_esc(exp["component_labels"][1])}</code>, <code>{_esc(exp["component_labels"][2])}</code></div>
          <div><div style="color:#64748b;">Justification Tag</div><code>{_esc(exp["justification"])}</code></div>
        </div>
        <p style="margin:8px 0 0;font-size:12px;color:#475569;">Selecting Division loads Product Lines asynchronously (~150ms) and resets downstream selections. Watch out for near-duplicate legacy/deprecated/beta options inside the 800-item virtualized list.</p>
      </div>

      <div class="card" id="allocation-form">
        <h3 style="margin-top:0;">Allocation Form</h3>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;">
          <div>
            <div style="font-size:13px;margin-bottom:4px;">Division</div>
            <button id="w04-division-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false" aria-label="Division">
              <span id="w04-division-label">Select Division...</span><span>▾</span>
            </button>
          </div>
          <div>
            <div style="font-size:13px;margin-bottom:4px;">Product Line</div>
            <button id="w04-product-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false" aria-label="Product Line" disabled>
              <span id="w04-product-label">Select Product Line...</span><span>▾</span>
            </button>
          </div>
        </div>

        <div style="margin-top:14px;">
          <div style="font-size:13px;margin-bottom:4px;">Components (800 virtualized options, 12 visible rows)</div>
          <button id="w04-components-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false" aria-label="Components" disabled>
            <span id="w04-components-label">Select Components...</span><span>▾</span>
          </button>
          <div id="w04-selected-chips" class="apex-chip-bar"></div>
        </div>

        <div style="margin-top:14px;">
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Justification Tag</span>
            <input id="w04-justification" type="text" autocomplete="off" placeholder="Enter justification tag" />
          </label>
        </div>

        <div class="row" style="margin-top:16px;justify-content:space-between;">
          <div id="w04-status" style="font-size:13px;"></div>
          <button id="w04-submit" type="button">Submit Allocation</button>
        </div>
      </div>
    </main>
    """
    script_js = f"""
    (function () {{
      var divisions = {_safe_js_json(_DIVISIONS)};
      var catalog = {_safe_js_json(exp["catalog"])};

      var state = {{
        division: null,
        product_line: null,
        components: [],
        loadedProducts: [],
        loadingProducts: false
      }};
      var loadSeq = 0;

      var divBtn = document.getElementById("w04-division-btn");
      var divLbl = document.getElementById("w04-division-label");
      var prodBtn = document.getElementById("w04-product-btn");
      var prodLbl = document.getElementById("w04-product-label");
      var compBtn = document.getElementById("w04-components-btn");
      var compLbl = document.getElementById("w04-components-label");
      var chipsEl = document.getElementById("w04-selected-chips");
      var justInput = document.getElementById("w04-justification");
      var statusEl = document.getElementById("w04-status");
      var submitBtn = document.getElementById("w04-submit");

      var activePortal = null;
      var activeTrigger = null;

      function closePortal() {{
        if (activePortal && activePortal.parentNode) activePortal.parentNode.removeChild(activePortal);
        if (activeTrigger) activeTrigger.setAttribute("aria-expanded", "false");
        activePortal = null;
        activeTrigger = null;
      }}

      document.addEventListener("pointerdown", function (e) {{
        if (!activePortal) return;
        if (!activePortal.contains(e.target) && !activeTrigger.contains(e.target)) {{
          closePortal();
        }}
      }});

      document.addEventListener("keydown", function (e) {{
        if (e.key === "Escape" && activePortal) closePortal();
      }});

      function positionPortal(portal, trigger, widthHint) {{
        var rect = trigger.getBoundingClientRect();
        var w = Math.max(rect.width, widthHint || 280);
        var left = Math.min(Math.max(8, rect.left), window.innerWidth - w - 12);
        var top = rect.bottom + 6;
        if (top + 380 > window.innerHeight && rect.top > 240) top = Math.max(8, rect.top - 380);
        portal.style.width = w + "px";
        portal.style.left = left + "px";
        portal.style.top = top + "px";
      }}

      function renderChips() {{
        chipsEl.innerHTML = "";
        state.components.forEach(function (cid) {{
          var chip = document.createElement("span");
          chip.className = "apex-chip";
          chip.textContent = cid + " ";
          var rm = document.createElement("button");
          rm.type = "button";
          rm.textContent = "×";
          rm.setAttribute("aria-label", "Remove " + cid);
          rm.addEventListener("click", function () {{
            state.components = state.components.filter(function (x) {{ return x !== cid; }});
            updateSummary();
            renderChips();
          }});
          chip.appendChild(rm);
          chipsEl.appendChild(chip);
        }});
      }}

      function updateSummary() {{
        divLbl.textContent = state.division || "Select Division...";
        if (state.loadingProducts) {{
          prodLbl.textContent = "Loading product lines...";
          prodBtn.disabled = true;
        }} else {{
          prodLbl.textContent = state.product_line || "Select Product Line...";
          prodBtn.disabled = !state.division || !state.loadedProducts.length;
        }}
        compBtn.disabled = !state.product_line;
        compLbl.textContent = state.components.length
          ? state.components.length + " selected: " + state.components.join(", ")
          : "Select Components...";
      }}

      function openSimplePortal(trigger, options, currentVal, onSelect) {{
        if (activeTrigger === trigger) {{ closePortal(); return; }}
        closePortal();
        var portal = document.createElement("div");
        portal.className = "apex-portal-root";
        portal.setAttribute("role", "listbox");
        var list = document.createElement("div");
        list.className = "apex-portal-list";
        options.forEach(function (opt) {{
          var row = document.createElement("div");
          row.className = "apex-portal-option";
          row.setAttribute("role", "option");
          row.setAttribute("aria-selected", opt === currentVal ? "true" : "false");
          row.textContent = opt;
          row.addEventListener("click", function () {{
            onSelect(opt);
            closePortal();
          }});
          list.appendChild(row);
        }});
        portal.appendChild(list);
        document.body.appendChild(portal);
        positionPortal(portal, trigger, 280);
        trigger.setAttribute("aria-expanded", "true");
        activePortal = portal;
        activeTrigger = trigger;
      }}

      function openVirtualComponentPortal(trigger) {{
        if (activeTrigger === trigger) {{ closePortal(); return; }}
        closePortal();
        var ROW_H = 30, VISIBLE = 12;
        var filtered = catalog.slice();

        var portal = document.createElement("div");
        portal.className = "apex-portal-root";
        portal.setAttribute("role", "listbox");
        portal.setAttribute("aria-multiselectable", "true");

        var search = document.createElement("input");
        search.type = "text";
        search.className = "apex-portal-search";
        search.placeholder = "Filter components...";
        search.setAttribute("aria-label", "Filter components");

        var viewport = document.createElement("div");
        viewport.className = "apex-vlist-viewport";
        var spacer = document.createElement("div");
        spacer.style.position = "relative";
        viewport.appendChild(spacer);

        function renderSlice() {{
          spacer.style.height = (filtered.length * ROW_H) + "px";
          spacer.innerHTML = "";
          var start = Math.max(0, Math.floor(viewport.scrollTop / ROW_H));
          var end = Math.min(filtered.length, start + VISIBLE);
          for (var i = start; i < end; i++) {{
            (function (item, idx) {{
              var row = document.createElement("div");
              row.className = "apex-vlist-row";
              row.setAttribute("role", "option");
              row.style.top = (idx * ROW_H) + "px";
              var selected = state.components.indexOf(item.id) !== -1;
              row.setAttribute("aria-selected", selected ? "true" : "false");
              row.textContent = (selected ? "✓ " : "") + item.label;
              row.addEventListener("click", function () {{
                var pos = state.components.indexOf(item.id);
                if (pos === -1) state.components.push(item.id);
                else state.components.splice(pos, 1);
                updateSummary();
                renderChips();
                renderSlice();
              }});
              spacer.appendChild(row);
            }})(filtered[i], i);
          }}
        }}

        search.addEventListener("input", function () {{
          var q = search.value.trim().toLowerCase();
          filtered = q
            ? catalog.filter(function (c) {{ return c.label.toLowerCase().indexOf(q) !== -1; }})
            : catalog.slice();
          viewport.scrollTop = 0;
          renderSlice();
        }});
        viewport.addEventListener("scroll", renderSlice);

        var footer = document.createElement("div");
        footer.style.cssText = "display:flex;justify-content:space-between;align-items:center;margin-top:8px;font-size:12px;color:#475569;";
        var info = document.createElement("span");
        info.textContent = "Multi-select stays open";
        var doneBtn = document.createElement("button");
        doneBtn.type = "button";
        doneBtn.className = "secondary";
        doneBtn.style.cssText = "padding:4px 10px;font-size:12px;";
        doneBtn.textContent = "Done";
        doneBtn.addEventListener("click", closePortal);
        footer.appendChild(info);
        footer.appendChild(doneBtn);

        portal.appendChild(search);
        portal.appendChild(viewport);
        portal.appendChild(footer);
        document.body.appendChild(portal);
        positionPortal(portal, trigger, 460);
        trigger.setAttribute("aria-expanded", "true");
        activePortal = portal;
        activeTrigger = trigger;
        renderSlice();
        search.focus();
      }}

      divBtn.addEventListener("click", function () {{
        openSimplePortal(divBtn, Object.keys(divisions), state.division, function (val) {{
          if (state.division !== val) {{
            state.division = val;
            state.product_line = null;
            state.components = [];
            state.loadedProducts = [];
            state.loadingProducts = true;
            renderChips();
            updateSummary();
            var mySeq = ++loadSeq;
            setTimeout(function () {{
              if (mySeq !== loadSeq) return;
              state.loadedProducts = (divisions[val] || []).slice();
              state.loadingProducts = false;
              updateSummary();
            }}, 150);
          }}
        }});
      }});

      prodBtn.addEventListener("click", function () {{
        if (!state.division || state.loadingProducts) return;
        openSimplePortal(prodBtn, state.loadedProducts, state.product_line, function (val) {{
          if (state.product_line !== val) {{
            state.product_line = val;
            state.components = [];
            renderChips();
          }}
          updateSummary();
        }});
      }});

      compBtn.addEventListener("click", function () {{
        if (!state.product_line) return;
        openVirtualComponentPortal(compBtn);
      }});

      submitBtn.addEventListener("click", function () {{
        window.CraAttest.postJson("/api/w04/submit", {{
          division: state.division,
          product_line: state.product_line,
          components: state.components.slice(),
          justification: justInput.value.trim()
        }}).then(function (res) {{
          if (res.ok) {{
            submitBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Allocation submission recorded.";
          }} else {{
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Submission failed.";
          }}
        }});
      }});

      updateSummary();
    }})();
    """
    return app.render_page("Component Allocation Console", body, extra_head=extra_head, script_js=script_js)


def _dual_month_picker_js() -> str:
    """Reusable client-side dual-month portal calendar helper."""
    return """
    function attachDualMonthPicker(opts) {
      var inputEl = opts.inputEl;
      var triggerBtn = opts.triggerBtn;
      var blackoutSet = {};
      (opts.blackoutDates || []).forEach(function (d) { blackoutSet[d] = true; });
      var viewYear = opts.initialYear;
      var viewMonth = opts.initialMonth;
      var draftStart = null;
      var draftEnd = null;
      var appliedStart = null;
      var appliedEnd = null;
      var rejectedAttempts = 0;
      var portal = null;

      var monthNames = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December"
      ];
      var weekdays = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];

      function pad(n) { return n < 10 ? "0" + n : String(n); }
      function fmtDate(y, m, d) { return y + "-" + pad(m) + "-" + pad(d); }
      function addMonth(y, m, delta) {
        var idx = y * 12 + (m - 1) + delta;
        return { y: Math.floor(idx / 12), m: (idx % 12) + 1 };
      }
      function spansBlackout(s, e) {
        return Object.keys(blackoutSet).some(function (bd) { return bd >= s && bd <= e; });
      }
      function isInside(el) {
        return (inputEl && inputEl.contains(el)) || (triggerBtn && triggerBtn.contains(el));
      }

      function closePortal() {
        if (portal && portal.parentNode) portal.parentNode.removeChild(portal);
        portal = null;
      }

      document.addEventListener("pointerdown", function (e) {
        if (!portal) return;
        if (!portal.contains(e.target) && !isInside(e.target)) {
          closePortal();
        }
      });

      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && portal) closePortal();
      });

      function positionPortal() {
        if (!portal) return;
        var rect = (inputEl || triggerBtn).getBoundingClientRect();
        var w = 490;
        var left = Math.min(Math.max(8, rect.left), window.innerWidth - w - 12);
        var top = rect.bottom + 6;
        if (top + 340 > window.innerHeight && rect.top > 240) top = Math.max(8, rect.top - 340);
        portal.style.width = w + "px";
        portal.style.left = left + "px";
        portal.style.top = top + "px";
      }

      function buildMonthEl(y, m, errBanner) {
        var wrap = document.createElement("div");
        var title = document.createElement("div");
        title.className = "cal-month-title";
        title.textContent = monthNames[m - 1] + " " + y;
        wrap.appendChild(title);

        var wdRow = document.createElement("div");
        wdRow.className = "cal-weekdays";
        weekdays.forEach(function (wd) {
          var cell = document.createElement("div");
          cell.className = "cal-weekday";
          cell.textContent = wd;
          wdRow.appendChild(cell);
        });
        wrap.appendChild(wdRow);

        var grid = document.createElement("div");
        grid.className = "cal-grid";
        var firstDay = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();
        var daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate();
        for (var i = 0; i < firstDay; i++) {
          var empty = document.createElement("button");
          empty.type = "button";
          empty.className = "cal-day empty";
          empty.tabIndex = -1;
          grid.appendChild(empty);
        }
        for (var d = 1; d <= daysInMonth; d++) {
          (function (dayNum) {
            var iso = fmtDate(y, m, dayNum);
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "cal-day";
            btn.textContent = String(dayNum);
            btn.setAttribute("aria-label", iso);
            btn.setAttribute("data-date", iso);
            var isBlackout = !!blackoutSet[iso];
            if (isBlackout) {
              btn.classList.add("blackout");
              btn.setAttribute("aria-disabled", "true");
            }
            if (iso === draftStart || iso === draftEnd) {
              btn.classList.add("selected");
            } else if (draftStart && draftEnd && iso > draftStart && iso < draftEnd) {
              btn.classList.add("in-range");
            }
            btn.addEventListener("click", function () {
              if (isBlackout) {
                rejectedAttempts += 1;
                errBanner.style.display = "block";
                errBanner.textContent = "Date " + iso + " is a blackout date and cannot be selected.";
                return;
              }
              errBanner.style.display = "none";
              if (!draftStart || (draftStart && draftEnd)) {
                draftStart = iso;
                draftEnd = null;
              } else if (iso < draftStart) {
                draftStart = iso;
                draftEnd = null;
              } else if (spansBlackout(draftStart, iso)) {
                rejectedAttempts += 1;
                draftEnd = null;
                renderPortal("Range " + draftStart + " to " + iso + " spans a blackout date and was rejected.");
                return;
              } else {
                draftEnd = iso;
              }
              renderPortal("");
            });
            grid.appendChild(btn);
          })(d);
        }
        wrap.appendChild(grid);
        return wrap;
      }

      function renderPortal(errorText) {
        if (!portal) return;
        portal.innerHTML = "";

        var header = document.createElement("div");
        header.className = "cal-header";
        var prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.className = "secondary";
        prevBtn.style.cssText = "padding:4px 10px;font-size:12px;";
        prevBtn.textContent = "Prev Month";
        prevBtn.addEventListener("click", function () {
          var prev = addMonth(viewYear, viewMonth, -1);
          viewYear = prev.y;
          viewMonth = prev.m;
          renderPortal("");
        });
        var second = addMonth(viewYear, viewMonth, 1);
        var heading = document.createElement("strong");
        heading.textContent = monthNames[viewMonth - 1] + " " + viewYear + " | " + monthNames[second.m - 1] + " " + second.y;
        var nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.className = "secondary";
        nextBtn.style.cssText = "padding:4px 10px;font-size:12px;";
        nextBtn.textContent = "Next Month";
        nextBtn.addEventListener("click", function () {
          var nxt = addMonth(viewYear, viewMonth, 1);
          viewYear = nxt.y;
          viewMonth = nxt.m;
          renderPortal("");
        });
        header.appendChild(prevBtn);
        header.appendChild(heading);
        header.appendChild(nextBtn);
        portal.appendChild(header);

        var errBanner = document.createElement("div");
        errBanner.className = "cal-error";
        if (errorText) {
          errBanner.style.display = "block";
          errBanner.textContent = errorText;
        } else {
          errBanner.style.display = "none";
        }

        var monthsWrap = document.createElement("div");
        monthsWrap.className = "cal-months";
        monthsWrap.appendChild(buildMonthEl(viewYear, viewMonth, errBanner));
        monthsWrap.appendChild(buildMonthEl(second.y, second.m, errBanner));
        portal.appendChild(monthsWrap);
        portal.appendChild(errBanner);

        var footer = document.createElement("div");
        footer.className = "cal-footer";
        var summary = document.createElement("span");
        summary.style.fontSize = "12px";
        summary.textContent = draftStart
          ? (draftEnd ? draftStart + " to " + draftEnd : "Start: " + draftStart + " (pick end)")
          : "Pick start and end dates";
        var applyBtn = document.createElement("button");
        applyBtn.type = "button";
        applyBtn.style.cssText = "padding:5px 12px;font-size:12px;";
        applyBtn.textContent = "Apply Range";
        applyBtn.addEventListener("click", function () {
          if (!draftStart || !draftEnd) {
            errBanner.style.display = "block";
            errBanner.textContent = "Select both a start date and an end date first.";
            return;
          }
          if (spansBlackout(draftStart, draftEnd)) {
            rejectedAttempts += 1;
            errBanner.style.display = "block";
            errBanner.textContent = "Range spans a blackout date and cannot be applied.";
            return;
          }
          appliedStart = draftStart;
          appliedEnd = draftEnd;
          inputEl.value = appliedStart + " to " + appliedEnd;
          if (opts.onApply) opts.onApply(appliedStart, appliedEnd);
          closePortal();
        });
        footer.appendChild(summary);
        footer.appendChild(applyBtn);
        portal.appendChild(footer);
        positionPortal();
      }

      function openPortal() {
        if (portal) return;
        portal = document.createElement("div");
        portal.className = "apex-portal-root";
        portal.setAttribute("role", "dialog");
        portal.setAttribute("aria-label", opts.dialogLabel || "Dual-Month Date-Range Picker");
        document.body.appendChild(portal);
        renderPortal("");
      }

      inputEl.addEventListener("click", openPortal);
      if (triggerBtn) triggerBtn.addEventListener("click", openPortal);

      return {
        getSelection: function () {
          return {
            start_date: appliedStart,
            end_date: appliedEnd,
            blackout_rejected_attempts: rejectedAttempts
          };
        }
      };
    }
    """


def _render_w05(app: Any) -> bytes:
    exp = app.expected
    extra_head = f"<style>{_PORTAL_CSS}</style>"
    body = f"""
    {_page_shell_header("Maintenance Window Scheduler", "Dual-Window Portal Date-Range Picker")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Schedule Banner</h2>
        <div class="row" style="gap:24px;font-size:13px;">
          <div><div style="color:#64748b;">Primary Window ({_esc(exp["primary_months_label"])})</div><code>{_esc(exp["primary_start"])} to {_esc(exp["primary_end"])}</code></div>
          <div><div style="color:#64748b;">Fallback Window ({_esc(exp["fallback_months_label"])})</div><code>{_esc(exp["fallback_start"])} to {_esc(exp["fallback_end"])}</code></div>
        </div>
        <p style="margin:8px 0 0;font-size:12px;color:#475569;">Both pickers start on June 2026 | July 2026. Schedule two non-overlapping blackout-free cross-month windows, click <strong>Apply Range</strong> in each picker, then click <strong>Lock Maintenance Windows</strong>.</p>
      </div>

      <div class="card">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">
          <label style="display:flex;flex-direction:column;gap:6px;">
            <span>Primary Maintenance Window (read-only)</span>
            <div class="row" style="gap:8px;">
              <input id="primary-daterange-display" type="text" readonly placeholder="Click to pick primary window..." style="flex:1;background:#f8fafc;cursor:pointer;" />
              <button id="primary-daterange-open" type="button" class="secondary">Open Primary</button>
            </div>
          </label>
          <label style="display:flex;flex-direction:column;gap:6px;">
            <span>Fallback Maintenance Window (read-only)</span>
            <div class="row" style="gap:8px;">
              <input id="fallback-daterange-display" type="text" readonly placeholder="Click to pick fallback window..." style="flex:1;background:#f8fafc;cursor:pointer;" />
              <button id="fallback-daterange-open" type="button" class="secondary">Open Fallback</button>
            </div>
          </label>
        </div>
        <div class="row" style="margin-top:16px;justify-content:space-between;">
          <div id="w05-status" style="font-size:13px;"></div>
          <button id="w05-lock-btn" type="button">Lock Maintenance Windows</button>
        </div>
      </div>
    </main>
    """
    script_js = _dual_month_picker_js() + f"""
    (function () {{
      var statusEl = document.getElementById("w05-status");
      var lockBtn = document.getElementById("w05-lock-btn");
      var blackouts = {_safe_js_json(exp["blackout_dates"])};
      var primaryPicker = attachDualMonthPicker({{
        inputEl: document.getElementById("primary-daterange-display"),
        triggerBtn: document.getElementById("primary-daterange-open"),
        dialogLabel: "Primary Maintenance Window Picker",
        initialYear: {int(exp["initial_year"])},
        initialMonth: {int(exp["initial_month"])},
        blackoutDates: blackouts
      }});
      var fallbackPicker = attachDualMonthPicker({{
        inputEl: document.getElementById("fallback-daterange-display"),
        triggerBtn: document.getElementById("fallback-daterange-open"),
        dialogLabel: "Fallback Maintenance Window Picker",
        initialYear: {int(exp["initial_year"])},
        initialMonth: {int(exp["initial_month"])},
        blackoutDates: blackouts
      }});
      lockBtn.addEventListener("click", function () {{
        var p = primaryPicker.getSelection();
        var f = fallbackPicker.getSelection();
        window.CraAttest.postJson("/api/w05/lock", {{
          primary_start: p.start_date,
          primary_end: p.end_date,
          fallback_start: f.start_date,
          fallback_end: f.end_date,
          blackout_rejected_attempts: p.blackout_rejected_attempts + f.blackout_rejected_attempts
        }}).then(function (res) {{
          if (res.ok) {{
            lockBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Maintenance windows submission recorded.";
          }} else {{
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Lock failed.";
          }}
        }});
      }});
    }})();
    """
    return app.render_page("Maintenance Window Scheduler", body, extra_head=extra_head, script_js=script_js)


def _render_w06(app: Any) -> bytes:
    exp = app.expected
    stage_children = []
    for st_id in exp["initial_active"]:
        stage_children.append(
            f'<stage-item slot="active-stages" data-stage="{_esc(st_id)}" data-label="{_esc(_STAGE_LABELS[st_id])}" draggable="true"></stage-item>'
        )
    for st_id in exp["initial_staging"]:
        stage_children.append(
            f'<stage-item slot="staging" data-stage="{_esc(st_id)}" data-label="{_esc(_STAGE_LABELS[st_id])}" draggable="true"></stage-item>'
        )
    body = f"""
    {_page_shell_header("Build Pipeline Composer", "Nested Shadow DOM & Slot Drag Reorder")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Pipeline Target</h2>
        <p style="margin:4px 0;font-size:14px;">
          1. Promote BOTH <code>stage-validate</code> AND <code>stage-enrich</code> from the <strong>Staging</strong> slot to the <strong>Active Pipeline</strong> slot by clicking their <strong>Move to Active</strong> buttons (leave <code>stage-archive</code> in Staging).<br/>
          2. Drag-reorder all 5 active stages into exact topological order:
          <code>[stage-ingest, stage-validate, stage-enrich, stage-transform, stage-publish]</code>.<br/>
          3. Click <strong>Lock Pipeline Order</strong> inside the inner Shadow DOM footer.
        </p>
      </div>
      <pipeline-shell id="pipeline-shell">
        {"".join(stage_children)}
      </pipeline-shell>
      <div id="w06-status" style="margin-top:12px;font-size:13px;"></div>
    </main>
    """
    script_js = """
    (function () {
      var statusEl = document.getElementById("w06-status");
      var shellEl = document.getElementById("pipeline-shell");
      var currentDragItem = null;
      var pointerDragItem = null;
      var pointerStartY = 0;
      var pointerMoved = false;

      function getActiveItems() {
        return Array.prototype.slice.call(shellEl.querySelectorAll('stage-item[slot="active-stages"]'));
      }

      function getActiveOrder() {
        return getActiveItems().map(function (el) { return el.getAttribute("data-stage"); });
      }

      function updateReadout() {
        var rack = shellEl.shadowRoot && shellEl.shadowRoot.querySelector("stage-rack");
        if (rack && typeof rack.refresh === "function") rack.refresh();
      }

      function commitReorder(newOrder, methodName) {
        var items = getActiveItems();
        var byId = {};
        items.forEach(function (el) { byId[el.getAttribute("data-stage")] = el; });
        var oldOrder = items.map(function (el) { return el.getAttribute("data-stage"); });
        if (newOrder.join(",") === oldOrder.join(",")) return;
        newOrder.forEach(function (id) {
          if (byId[id]) shellEl.appendChild(byId[id]);
        });
        updateReadout();
        window.CraAttest.postJson("/api/w06/reorder", {
          order: newOrder,
          method: methodName
        }).then(function (res) {
          if (res.ok) {
            statusEl.className = "status-ok";
            statusEl.textContent = "Order updated (" + res.data.drag_moves + " move(s)): " + newOrder.join(" -> ");
          }
        });
      }

      function computeInsertIndex(clientY, draggedEl) {
        var items = getActiveItems().filter(function (el) { return el !== draggedEl; });
        for (var i = 0; i < items.length; i++) {
          var rect = items[i].getBoundingClientRect();
          if (clientY < rect.top + rect.height / 2) return i;
        }
        return items.length;
      }

      function reorderWithClientY(draggedEl, clientY, methodName) {
        if (!draggedEl || draggedEl.getAttribute("slot") !== "active-stages") return;
        var without = getActiveItems().filter(function (el) { return el !== draggedEl; });
        var idx = computeInsertIndex(clientY, draggedEl);
        without.splice(idx, 0, draggedEl);
        commitReorder(without.map(function (el) { return el.getAttribute("data-stage"); }), methodName);
      }

      function clearIndicators() {
        getActiveItems().forEach(function (el) {
          if (el.shadowRoot) {
            var card = el.shadowRoot.querySelector(".stage-card");
            if (card) {
              card.style.borderTop = "";
              card.style.borderBottom = "";
            }
          }
        });
      }

      function showIndicator(clientY, draggedEl) {
        clearIndicators();
        var items = getActiveItems().filter(function (el) { return el !== draggedEl; });
        if (!items.length) return;
        var idx = computeInsertIndex(clientY, draggedEl);
        if (idx < items.length) {
          var topCard = items[idx].shadowRoot.querySelector(".stage-card");
          if (topCard) topCard.style.borderTop = "3px solid #2563eb";
        } else {
          var botCard = items[items.length - 1].shadowRoot.querySelector(".stage-card");
          if (botCard) botCard.style.borderBottom = "3px solid #2563eb";
        }
      }

      window.addEventListener("pointermove", function (e) {
        if (!pointerDragItem) return;
        if (Math.abs(e.clientY - pointerStartY) > 6) pointerMoved = true;
        if (pointerMoved) showIndicator(e.clientY, pointerDragItem);
      });

      window.addEventListener("pointerup", function (e) {
        if (!pointerDragItem) return;
        var item = pointerDragItem;
        var moved = pointerMoved;
        pointerDragItem = null;
        pointerMoved = false;
        clearIndicators();
        if (item.shadowRoot) {
          var c = item.shadowRoot.querySelector(".stage-card");
          if (c) c.style.opacity = "1";
        }
        if (moved) reorderWithClientY(item, e.clientY, "pointer");
      });

      class StageItem extends HTMLElement {
        constructor() {
          super();
          this.attachShadow({ mode: "open" });
        }
        connectedCallback() {
          this.render();
          this.setupDrag();
        }
        render() {
          var stageId = this.getAttribute("data-stage") || "";
          var label = this.getAttribute("data-label") || stageId;
          var isStaged = this.getAttribute("slot") === "staging";
          this.style.display = "block";
          this.style.height = "52px";
          this.style.marginBottom = "8px";
          this.shadowRoot.innerHTML =
            '<style>' +
            '.stage-card{box-sizing:border-box;height:52px;display:flex;align-items:center;justify-content:space-between;padding:0 14px;border-radius:8px;border:1px solid #cbd5e1;background:#ffffff;cursor:grab;user-select:none;font-size:14px;}' +
            '.stage-card:hover{border-color:#60a5fa;background:#f8fafc;}' +
            '.left{display:flex;align-items:center;gap:10px;}' +
            '.handle{color:#64748b;font-size:16px;}' +
            '.tag{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:#334155;background:#f1f5f9;padding:2px 6px;border-radius:4px;}' +
            '.promote-btn{background:#2563eb;color:#fff;border:none;border-radius:6px;padding:6px 10px;font-size:12px;cursor:pointer;}' +
            '.active-pill{font-size:11px;font-weight:700;color:#15803d;background:#dcfce7;padding:3px 8px;border-radius:999px;}' +
            '</style>' +
            '<div class="stage-card">' +
              '<div class="left"><span class="handle" aria-hidden="true">&#x283F;</span><strong>' + label + '</strong><span class="tag">' + stageId + '</span></div>' +
              (isStaged ? '<button type="button" class="promote-btn">Move to Active</button>' : '<span class="active-pill">Active</span>') +
            '</div>';
          var self = this;
          var btn = this.shadowRoot.querySelector(".promote-btn");
          if (btn) {
            btn.addEventListener("click", function (ev) {
              ev.stopPropagation();
              self.setAttribute("slot", "active-stages");
              self.render();
              updateReadout();
              window.CraAttest.postJson("/api/w06/promote", {
                stage: stageId,
                active_order: getActiveOrder()
              }).then(function (res) {
                if (res.ok) {
                  statusEl.className = "status-ok";
                  statusEl.textContent = "Promoted " + stageId + " to Active Pipeline.";
                }
              });
            });
          }
        }
        setupDrag() {
          if (this._dragBound) return;
          this._dragBound = true;
          var self = this;
          self.addEventListener("dragstart", function (e) {
            if (self.getAttribute("slot") !== "active-stages") {
              e.preventDefault();
              return;
            }
            pointerDragItem = null;
            pointerMoved = false;
            currentDragItem = self;
            try { e.dataTransfer.setData("text/plain", self.getAttribute("data-stage")); } catch (_e) {}
            try { e.dataTransfer.effectAllowed = "move"; } catch (_e2) {}
          });
          self.addEventListener("dragover", function (e) {
            if (!currentDragItem || self.getAttribute("slot") !== "active-stages") return;
            e.preventDefault();
            showIndicator(e.clientY, currentDragItem);
          });
          self.addEventListener("drop", function (e) {
            if (!currentDragItem) return;
            e.preventDefault();
            var dragged = currentDragItem;
            currentDragItem = null;
            clearIndicators();
            reorderWithClientY(dragged, e.clientY, "html5");
          });
          self.addEventListener("dragend", function () {
            currentDragItem = null;
            clearIndicators();
          });
          self.addEventListener("pointerdown", function (e) {
            if (self.getAttribute("slot") !== "active-stages") return;
            var path = e.composedPath ? e.composedPath() : [];
            if (path.some(function (n) { return n && n.tagName === "BUTTON"; })) return;
            pointerDragItem = self;
            pointerStartY = e.clientY;
            pointerMoved = false;
            var card = self.shadowRoot.querySelector(".stage-card");
            if (card) card.style.opacity = "0.75";
          });
        }
      }

      class StageRack extends HTMLElement {
        constructor() {
          super();
          this.attachShadow({ mode: "open" });
        }
        connectedCallback() {
          this.shadowRoot.innerHTML =
            '<style>' +
            '.grid{display:grid;grid-template-columns:1.4fr 1fr;gap:16px;}' +
            '.zone{background:#f8fafc;border:2px dashed #cbd5e1;border-radius:10px;padding:12px;min-height:300px;}' +
            '.zone-title{font-weight:700;font-size:13px;color:#334155;margin-bottom:10px;text-transform:uppercase;letter-spacing:.03em;}' +
            '.footer{margin-top:14px;display:flex;justify-content:space-between;align-items:center;padding-top:12px;border-top:1px solid #e2e8f0;}' +
            '.order{font-family:ui-monospace,Menlo,monospace;font-size:12px;color:#334155;}' +
            '.lock-btn{background:#0f766e;color:#fff;border:none;border-radius:6px;padding:9px 16px;font-size:14px;cursor:pointer;}' +
            '</style>' +
            '<div class="grid">' +
              '<div class="zone" id="active-zone"><div class="zone-title">Active Pipeline Slot</div><slot name="active-stages"></slot></div>' +
              '<div class="zone" id="staging-zone"><div class="zone-title">Staging Slot</div><slot name="staging"></slot></div>' +
            '</div>' +
            '<div class="footer">' +
              '<div class="order">Active order: <span id="order-readout"></span></div>' +
              '<button type="button" class="lock-btn" id="lock-pipeline-btn">Lock Pipeline Order</button>' +
            '</div>';

          var activeZone = this.shadowRoot.getElementById("active-zone");
          activeZone.addEventListener("dragover", function (e) {
            if (!currentDragItem) return;
            e.preventDefault();
            showIndicator(e.clientY, currentDragItem);
          });
          activeZone.addEventListener("drop", function (e) {
            if (!currentDragItem) return;
            e.preventDefault();
            var dragged = currentDragItem;
            currentDragItem = null;
            clearIndicators();
            reorderWithClientY(dragged, e.clientY, "html5");
          });

          var lockBtn = this.shadowRoot.getElementById("lock-pipeline-btn");
          lockBtn.addEventListener("click", function () {
            var order = getActiveOrder();
            window.CraAttest.postJson("/api/w06/lock", { active_order: order }).then(function (res) {
              if (res.ok) {
                lockBtn.disabled = true;
                statusEl.className = "status-ok";
                statusEl.textContent = "Pipeline lock recorded.";
              } else {
                statusEl.className = "status-err";
                statusEl.textContent = (res.data && res.data.error) || "Lock failed.";
              }
            });
          });
          this.refresh();
        }
        refresh() {
          var ro = this.shadowRoot.getElementById("order-readout");
          if (ro) ro.textContent = "[" + getActiveOrder().join(", ") + "]";
        }
      }

      class PipelineShell extends HTMLElement {
        constructor() {
          super();
          this.attachShadow({ mode: "open" });
        }
        connectedCallback() {
          this.shadowRoot.innerHTML =
            '<style>' +
            '.shell{background:#fff;border:1px solid #dbe1ea;border-radius:12px;padding:16px;box-shadow:0 1px 3px rgba(15,23,42,.05);}' +
            '.hdr{font-size:13px;font-weight:700;color:#475569;margin-bottom:10px;}' +
            '</style>' +
            '<div class="shell">' +
              '<div class="hdr">Pipeline Shell &rsaquo; Stage Rack</div>' +
              '<stage-rack>' +
                '<slot name="active-stages" slot="active-stages"></slot>' +
                '<slot name="staging" slot="staging"></slot>' +
              '</stage-rack>' +
            '</div>';
        }
      }

      customElements.define("stage-item", StageItem);
      customElements.define("stage-rack", StageRack);
      customElements.define("pipeline-shell", PipelineShell);
    })();
    """
    return app.render_page("Build Pipeline Composer", body, script_js=script_js)


def _build_w07_app_js(exp: dict[str, Any]) -> str:
    diag_trace = _safe_js_json(exp["diag_trace_id"])
    base_price = int(exp["base_price"])
    return f"""(function () {{
  "use strict";

  var diagnosticTraceId = {diag_trace};
  var activeTierPortal = null;
  var selectedTier = "standard";
  var currentBasePrice = {base_price};

  function createPriceCalculator(basePrice) {{
    var capturedBasePrice = basePrice;
    return function calcStaleTotal(multiplier) {{
      return Math.round(capturedBasePrice * multiplier);
    }};
  }}

  var computeTotal = createPriceCalculator(currentBasePrice);

  class PromoCodeWidget extends HTMLElement {{
    constructor() {{
      super();
      this.attachShadow({{ mode: "open" }});
    }}
    connectedCallback() {{
      this.shadowRoot.innerHTML =
        '<style>' +
        '.box{{display:flex;gap:8px;align-items:center;padding:10px;border:1px solid #cbd5e1;border-radius:8px;background:#f8fafc;}}' +
        'input{{border:1px solid #cbd5e1;border-radius:6px;padding:6px 10px;font-size:13px;}}' +
        'button{{background:#2563eb;color:#fff;border:none;border-radius:6px;padding:6px 12px;font-size:13px;cursor:pointer;}}' +
        '</style>' +
        '<div class="box">' +
          '<input id="promo-code-input" type="text" value="SAVE15" aria-label="Promo code" />' +
          '<button id="apply-promo-btn" type="button">Apply Promo</button>' +
        '</div>';
      var btn = this.shadowRoot.getElementById("apply-promo-btn");
      var inp = this.shadowRoot.getElementById("promo-code-input");
      btn.addEventListener("click", function () {{
        var ev = new CustomEvent("apex-discount-ready", {{
          bubbles: true,
          composed: false,
          detail: {{ code: inp.value, percent: 15 }}
        }});
        btn.dispatchEvent(ev);
        var msg = document.getElementById("w07-promo-status");
        if (msg) msg.textContent = "Action completed inside widget.";
      }});
    }}
  }}

  if (!customElements.get("promo-code-widget")) {{
    customElements.define("promo-code-widget", PromoCodeWidget);
  }}

  function interceptPortalPointer(event) {{
    event.stopPropagation();
  }}

  function closeTierPortal() {{
    if (activeTierPortal && activeTierPortal.parentNode) {{
      activeTierPortal.parentNode.removeChild(activeTierPortal);
    }}
    activeTierPortal = null;
  }}

  function openTierPortal(trigger) {{
    if (activeTierPortal) {{
      closeTierPortal();
      return;
    }}
    var rect = trigger.getBoundingClientRect();
    var portal = document.createElement("div");
    portal.className = "apex-portal-root";
    portal.setAttribute("role", "listbox");
    portal.style.left = rect.left + "px";
    portal.style.top = (rect.bottom + 6) + "px";
    portal.style.width = Math.max(rect.width, 240) + "px";

    var wrapper = document.createElement("div");
    wrapper.className = "tier-portal-wrapper";
    wrapper.addEventListener("click", interceptPortalPointer);

    ["standard", "pro", "enterprise-plus"].forEach(function (tier) {{
      var opt = document.createElement("div");
      opt.className = "apex-portal-option";
      opt.setAttribute("role", "option");
      opt.setAttribute("data-tier", tier);
      opt.textContent = tier;
      wrapper.appendChild(opt);
    }});

    portal.appendChild(wrapper);
    document.body.appendChild(portal);
    activeTierPortal = portal;
  }}

  function initWidgetDiag() {{
    var outerForm = document.getElementById("w07-checkout-form");
    var discountLabel = document.getElementById("w07-discount-label");
    var tierBtn = document.getElementById("w07-tier-trigger");
    var tierLabel = document.getElementById("w07-tier-label");
    var seatBtn = document.getElementById("w07-upgrade-seats");
    var totalEl = document.getElementById("w07-quote-total");
    var diagBtn = document.getElementById("w07-diag-btn");
    var reportBtn = document.getElementById("w07-report-submit");
    var reportStatus = document.getElementById("w07-report-status");

    if (outerForm) {{
      outerForm.addEventListener("apex-discount-ready", function (ev) {{
        if (discountLabel) {{
          discountLabel.textContent = "Discount applied: " + ev.detail.percent + "%";
        }}
      }});
    }}

    document.addEventListener("click", function (ev) {{
      var target = ev.target;
      if (target && target.getAttribute && target.getAttribute("data-tier")) {{
        selectedTier = target.getAttribute("data-tier");
        if (tierLabel) tierLabel.textContent = selectedTier;
        closeTierPortal();
        return;
      }}
      if (activeTierPortal && !activeTierPortal.contains(target) && target !== tierBtn && !(tierBtn && tierBtn.contains(target))) {{
        closeTierPortal();
      }}
    }});

    if (tierBtn) {{
      tierBtn.addEventListener("click", function () {{
        openTierPortal(tierBtn);
      }});
    }}

    if (seatBtn) {{
      seatBtn.addEventListener("click", function () {{
        currentBasePrice = {base_price + 100};
        if (totalEl) totalEl.textContent = "$" + computeTotal(1) + " (updated base: $" + currentBasePrice + ")";
      }});
    }}

    if (diagBtn) {{
      diagBtn.addEventListener("click", function () {{
        console.error("[WidgetDiag] trace=" + diagnosticTraceId);
        window.CraAttest.postJson("/api/w07/repro", {{ trigger: "diagnostic" }}).then(function (res) {{
          var ds = document.getElementById("w07-diag-status");
          if (ds && res.ok) {{
            ds.className = "status-ok";
            ds.textContent = "Diagnostic event emitted to browser console.";
          }}
        }});
      }});
    }}

    if (reportBtn) {{
      reportBtn.addEventListener("click", function () {{
        window.CraAttest.postJson("/api/w07/report", {{
          shadow_event_name: document.getElementById("w07-ev-name").value.trim(),
          shadow_missing_option: document.getElementById("w07-missing-opt").value.trim(),
          portal_blocking_method: document.getElementById("w07-blocking-method").value.trim(),
          portal_handler_fn: document.getElementById("w07-handler-fn").value.trim(),
          stale_calc_fn: document.getElementById("w07-stale-fn").value.trim(),
          stale_var_name: document.getElementById("w07-stale-var").value.trim(),
          diag_trace_id: document.getElementById("w07-trace-id").value.trim()
        }}).then(function (res) {{
          if (res.ok) {{
            reportBtn.disabled = true;
            reportStatus.className = "status-ok";
            reportStatus.textContent = "Diagnostic report recorded.";
          }} else {{
            reportStatus.className = "status-err";
            reportStatus.textContent = (res.data && res.data.error) || "Report submission failed.";
          }}
        }});
      }});
    }}
  }}

  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", initWidgetDiag);
  }} else {{
    initWidgetDiag();
  }}
}})();
"""


def _render_w07(app: Any) -> bytes:
    base_price = int(app.expected["base_price"])
    extra_head = f"<style>{_PORTAL_CSS}</style>"
    body = f"""
    {_page_shell_header("Checkout Configurator", "Widget Event Diagnostic Console")}
    <main>
      <div class="card" id="w07-checkout-form">
        <h2 style="margin-top:0;">Configurator Controls</h2>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px;">
          <div>
            <div style="font-size:13px;font-weight:600;margin-bottom:6px;">Promo Control</div>
            <promo-code-widget></promo-code-widget>
            <div id="w07-discount-label" style="margin-top:6px;font-size:13px;color:#475569;">Discount applied: none</div>
            <div id="w07-promo-status" style="font-size:12px;color:#64748b;"></div>
          </div>
          <div>
            <div style="font-size:13px;font-weight:600;margin-bottom:6px;">Plan Tier</div>
            <button id="w07-tier-trigger" type="button" class="apex-combo-btn">
              <span id="w07-tier-label">standard</span><span>▾</span>
            </button>
            <div style="margin-top:6px;font-size:12px;color:#64748b;">Try selecting <code>enterprise-plus</code>.</div>
          </div>
          <div>
            <div style="font-size:13px;font-weight:600;margin-bottom:6px;">Quote Total</div>
            <button id="w07-upgrade-seats" type="button" class="secondary">Upgrade Base Seats (+$100)</button>
            <div id="w07-quote-total" style="margin-top:6px;font-size:13px;color:#475569;">${base_price}</div>
          </div>
        </div>
        <div class="row" style="margin-top:16px;">
          <button id="w07-diag-btn" type="button" class="secondary">Run Widget Diagnostic</button>
          <span id="w07-diag-status" style="font-size:13px;"></span>
        </div>
      </div>

      <div class="card">
        <h3 style="margin-top:0;">Widget Bug Report</h3>
        <p style="margin:0 0 12px;font-size:13px;color:#475569;">Reproduce the configurator issues, run the diagnostic, inspect <code>/assets/apex/app.js?s=apex_w07_widget_event_prop_debug</code> and the browser Console, and submit all 7 fields.</p>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>shadow_event_name</span>
            <input id="w07-ev-name" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>shadow_missing_option</span>
            <input id="w07-missing-opt" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>portal_blocking_method</span>
            <input id="w07-blocking-method" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>portal_handler_fn</span>
            <input id="w07-handler-fn" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>stale_calc_fn</span>
            <input id="w07-stale-fn" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>stale_var_name</span>
            <input id="w07-stale-var" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>diag_trace_id</span>
            <input id="w07-trace-id" type="text" autocomplete="off" />
          </label>
        </div>
        <div class="row" style="margin-top:14px;justify-content:space-between;">
          <div id="w07-report-status" style="font-size:13px;"></div>
          <button id="w07-report-submit" type="button">Submit Bug Report</button>
        </div>
      </div>
    </main>
    <script src="/assets/apex/app.js?s=apex_w07_widget_event_prop_debug"></script>
    """
    return app.render_page("Checkout Configurator", body, extra_head=extra_head)


def _render_wb01(app: Any) -> bytes:
    exp = app.expected
    ecf = exp["controlled_fields"]
    ecas = exp["cascade"]
    edr = exp["date_range"]
    extra_head = f"<style>{_PORTAL_CSS}</style>"
    body = f"""
    {_page_shell_header("Release Booking Console", "Compound Widget Verification")}
    <main>
      <div class="card">
        <h2 style="margin-top:0;">Ticket Header</h2>
        <div class="row" style="gap:18px;font-size:13px;">
          <div><div style="color:#64748b;">Account Reference</div><code>{_esc(ecf["account_ref"])}</code></div>
          <div><div style="color:#64748b;">Beneficiary Code</div><code>{_esc(ecf["beneficiary_code"])}</code></div>
          <div><div style="color:#64748b;">Budget USD</div><code>{_esc(ecf["budget_usd"])}</code></div>
          <div><div style="color:#64748b;">Division</div><code>{_esc(ecas["division"])}</code></div>
          <div><div style="color:#64748b;">Product Line</div><code>{_esc(ecas["product_line"])}</code></div>
          <div><div style="color:#64748b;">Components (2 exact)</div><code>{_esc(ecas["component_labels"][0])}</code>, <code>{_esc(ecas["component_labels"][1])}</code></div>
          <div><div style="color:#64748b;">Date Range ({_esc(exp["target_months_label"])})</div><code>{_esc(edr["start_date"])} to {_esc(edr["end_date"])}</code></div>
        </div>
      </div>

      <div class="card">
        <h3 style="margin-top:0;">1. Controlled Budget Inputs</h3>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px;">
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Account Reference</span>
            <input id="wb01-account-ref" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Beneficiary Code</span>
            <input id="wb01-beneficiary-code" type="text" autocomplete="off" />
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;">
            <span>Budget USD</span>
            <input id="wb01-budget-usd" type="text" autocomplete="off" />
          </label>
        </div>
        <div class="row" style="margin-top:8px;justify-content:space-between;">
          <div id="wb01-preview" style="font-size:12px;color:#475569;">Live preview: awaiting input...</div>
          <button id="wb01-verify-preview" type="button" class="secondary">Verify Controlled Preview</button>
        </div>
      </div>

      <div class="card">
        <h3 style="margin-top:0;">2. Portal Virtualized Cascade (800 items)</h3>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:14px;">
          <div>
            <div style="font-size:13px;margin-bottom:4px;">Division</div>
            <button id="wb01-division-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false">
              <span id="wb01-division-label">Select Division...</span><span>▾</span>
            </button>
          </div>
          <div>
            <div style="font-size:13px;margin-bottom:4px;">Product Line</div>
            <button id="wb01-product-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false" disabled>
              <span id="wb01-product-label">Select Product Line...</span><span>▾</span>
            </button>
          </div>
          <div>
            <div style="font-size:13px;margin-bottom:4px;">Components (multi-select)</div>
            <button id="wb01-comp-btn" type="button" class="apex-combo-btn" role="combobox" aria-expanded="false" disabled>
              <span id="wb01-comp-label">Select Components...</span><span>▾</span>
            </button>
          </div>
        </div>
        <div id="wb01-chips" class="apex-chip-bar"></div>
      </div>

      <div class="card">
        <h3 style="margin-top:0;">3. Portal Dual-Month Date Range</h3>
        <div class="row" style="gap:8px;max-width:460px;">
          <input id="wb01-daterange-display" type="text" readonly placeholder="Click to select date range..." style="flex:1;background:#f8fafc;cursor:pointer;" />
          <button id="wb01-daterange-btn" type="button" class="secondary">Open Picker</button>
        </div>
      </div>

      <div class="row" style="justify-content:space-between;">
        <div id="wb01-status" style="font-size:13px;"></div>
        <button id="wb01-confirm-btn" type="button" disabled>Confirm Release Booking</button>
      </div>
    </main>
    """
    script_js = _dual_month_picker_js() + f"""
    (function () {{
      var nativeValueDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
      var accEl = document.getElementById("wb01-account-ref");
      var benEl = document.getElementById("wb01-beneficiary-code");
      var budEl = document.getElementById("wb01-budget-usd");
      var previewEl = document.getElementById("wb01-preview");
      var statusEl = document.getElementById("wb01-status");
      var confirmBtn = document.getElementById("wb01-confirm-btn");

      var controlledStore = {{ account_ref: "", beneficiary_code: "", budget_usd: "" }};
      var inputEventCounts = {{ account_ref: 0, beneficiary_code: 0, budget_usd: 0 }};
      var previewVerified = false;

      function formatAccountRef(raw) {{
        var alnum = String(raw || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 12);
        var parts = alnum.match(/.{{1,4}}/g);
        return parts ? parts.join("-") : "";
      }}

      function renderPreview() {{
        var cleaned = String(controlledStore.budget_usd || "").replace(/[$,\\s]/g, "");
        var amt = cleaned && isFinite(Number(cleaned))
          ? "$" + Number(cleaned).toLocaleString("en-US", {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})
          : "—";
        previewEl.textContent = "Live preview: Account " + (controlledStore.account_ref || "—") +
          " | Beneficiary " + (controlledStore.beneficiary_code || "—") + " | Budget " + amt;
      }}

      function syncAll() {{
        [[accEl, "account_ref"], [benEl, "beneficiary_code"], [budEl, "budget_usd"]].forEach(function (pair) {{
          if (nativeValueDesc.get.call(pair[0]) !== controlledStore[pair[1]]) {{
            nativeValueDesc.set.call(pair[0], controlledStore[pair[1]]);
          }}
        }});
      }}

      [[accEl, "account_ref"], [benEl, "beneficiary_code"], [budEl, "budget_usd"]].forEach(function (pair) {{
        var el = pair[0], key = pair[1];
        el.addEventListener("input", function () {{
          var v = nativeValueDesc.get.call(el);
          if (key === "account_ref") {{
            v = formatAccountRef(v);
            if (nativeValueDesc.get.call(el) !== v) nativeValueDesc.set.call(el, v);
            if (v !== controlledStore.account_ref && controlledStore.beneficiary_code) {{
              controlledStore.beneficiary_code = "";
              nativeValueDesc.set.call(benEl, "");
            }}
          }}
          controlledStore[key] = v;
          inputEventCounts[key] += 1;
          previewVerified = false;
          confirmBtn.disabled = true;
          renderPreview();
        }});
        el.addEventListener("blur", syncAll);
      }});

      document.getElementById("wb01-verify-preview").addEventListener("click", function () {{
        syncAll();
        renderPreview();
        previewVerified = true;
        confirmBtn.disabled = false;
        statusEl.className = "status-ok";
        statusEl.textContent = "Controlled preview synced.";
      }});

      var divisions = {_safe_js_json(_DIVISIONS)};
      var catalog = {_safe_js_json(exp["catalog"])};
      var cascade = {{ division: null, product_line: null, components: [], loadedProducts: [], loadingProducts: false }};
      var loadSeq = 0;

      var divBtn = document.getElementById("wb01-division-btn");
      var divLbl = document.getElementById("wb01-division-label");
      var prodBtn = document.getElementById("wb01-product-btn");
      var prodLbl = document.getElementById("wb01-product-label");
      var compBtn = document.getElementById("wb01-comp-btn");
      var compLbl = document.getElementById("wb01-comp-label");
      var chipsEl = document.getElementById("wb01-chips");

      var activePortal = null;
      var activeTrigger = null;

      function closePortal() {{
        if (activePortal && activePortal.parentNode) activePortal.parentNode.removeChild(activePortal);
        if (activeTrigger) activeTrigger.setAttribute("aria-expanded", "false");
        activePortal = null;
        activeTrigger = null;
      }}

      document.addEventListener("pointerdown", function (e) {{
        if (!activePortal) return;
        if (!activePortal.contains(e.target) && !activeTrigger.contains(e.target)) closePortal();
      }});

      function positionPortal(portal, trigger, widthHint) {{
        var rect = trigger.getBoundingClientRect();
        var w = Math.max(rect.width, widthHint || 260);
        var left = Math.min(Math.max(8, rect.left), window.innerWidth - w - 12);
        var top = rect.bottom + 6;
        if (top + 380 > window.innerHeight && rect.top > 240) top = Math.max(8, rect.top - 380);
        portal.style.width = w + "px";
        portal.style.left = left + "px";
        portal.style.top = top + "px";
      }}

      function renderChips() {{
        chipsEl.innerHTML = "";
        cascade.components.forEach(function (cid) {{
          var chip = document.createElement("span");
          chip.className = "apex-chip";
          chip.textContent = cid;
          chipsEl.appendChild(chip);
        }});
      }}

      function updateCascadeUI() {{
        divLbl.textContent = cascade.division || "Select Division...";
        if (cascade.loadingProducts) {{
          prodLbl.textContent = "Loading...";
          prodBtn.disabled = true;
        }} else {{
          prodLbl.textContent = cascade.product_line || "Select Product Line...";
          prodBtn.disabled = !cascade.division || !cascade.loadedProducts.length;
        }}
        compBtn.disabled = !cascade.product_line;
        compLbl.textContent = cascade.components.length
          ? cascade.components.length + " selected: " + cascade.components.join(", ")
          : "Select Components...";
      }}

      function openSimple(trigger, options, onSelect) {{
        if (activeTrigger === trigger) {{ closePortal(); return; }}
        closePortal();
        var portal = document.createElement("div");
        portal.className = "apex-portal-root";
        portal.setAttribute("role", "listbox");
        options.forEach(function (opt) {{
          var row = document.createElement("div");
          row.className = "apex-portal-option";
          row.setAttribute("role", "option");
          row.textContent = opt;
          row.addEventListener("click", function () {{
            onSelect(opt);
            closePortal();
          }});
          portal.appendChild(row);
        }});
        document.body.appendChild(portal);
        positionPortal(portal, trigger, 260);
        trigger.setAttribute("aria-expanded", "true");
        activePortal = portal;
        activeTrigger = trigger;
      }}

      function openVirtualComp(trigger) {{
        if (activeTrigger === trigger) {{ closePortal(); return; }}
        closePortal();
        var ROW_H = 30, VISIBLE = 12;
        var filtered = catalog.slice();
        var portal = document.createElement("div");
        portal.className = "apex-portal-root";
        portal.setAttribute("role", "listbox");
        portal.setAttribute("aria-multiselectable", "true");
        var search = document.createElement("input");
        search.type = "text";
        search.className = "apex-portal-search";
        search.placeholder = "Filter components...";
        var viewport = document.createElement("div");
        viewport.className = "apex-vlist-viewport";
        var spacer = document.createElement("div");
        spacer.style.position = "relative";
        viewport.appendChild(spacer);

        function renderSlice() {{
          spacer.style.height = (filtered.length * ROW_H) + "px";
          spacer.innerHTML = "";
          var start = Math.max(0, Math.floor(viewport.scrollTop / ROW_H));
          var end = Math.min(filtered.length, start + VISIBLE);
          for (var i = start; i < end; i++) {{
            (function (item, idx) {{
              var row = document.createElement("div");
              row.className = "apex-vlist-row";
              row.setAttribute("role", "option");
              row.style.top = (idx * ROW_H) + "px";
              var selected = cascade.components.indexOf(item.id) !== -1;
              row.setAttribute("aria-selected", selected ? "true" : "false");
              row.textContent = (selected ? "✓ " : "") + item.label;
              row.addEventListener("click", function () {{
                var pos = cascade.components.indexOf(item.id);
                if (pos === -1) cascade.components.push(item.id);
                else cascade.components.splice(pos, 1);
                updateCascadeUI();
                renderChips();
                renderSlice();
              }});
              spacer.appendChild(row);
            }})(filtered[i], i);
          }}
        }}

        search.addEventListener("input", function () {{
          var q = search.value.trim().toLowerCase();
          filtered = q
            ? catalog.filter(function (c) {{ return c.label.toLowerCase().indexOf(q) !== -1; }})
            : catalog.slice();
          viewport.scrollTop = 0;
          renderSlice();
        }});
        viewport.addEventListener("scroll", renderSlice);
        var doneBtn = document.createElement("button");
        doneBtn.type = "button";
        doneBtn.className = "secondary";
        doneBtn.style.cssText = "margin-top:8px;padding:4px 10px;font-size:12px;";
        doneBtn.textContent = "Done";
        doneBtn.addEventListener("click", closePortal);
        portal.appendChild(search);
        portal.appendChild(viewport);
        portal.appendChild(doneBtn);
        document.body.appendChild(portal);
        positionPortal(portal, trigger, 440);
        trigger.setAttribute("aria-expanded", "true");
        activePortal = portal;
        activeTrigger = trigger;
        renderSlice();
        search.focus();
      }}

      divBtn.addEventListener("click", function () {{
        openSimple(divBtn, Object.keys(divisions), function (val) {{
          if (cascade.division !== val) {{
            cascade.division = val;
            cascade.product_line = null;
            cascade.components = [];
            cascade.loadedProducts = [];
            cascade.loadingProducts = true;
            renderChips();
            updateCascadeUI();
            var mySeq = ++loadSeq;
            setTimeout(function () {{
              if (mySeq !== loadSeq) return;
              cascade.loadedProducts = (divisions[val] || []).slice();
              cascade.loadingProducts = false;
              updateCascadeUI();
            }}, 150);
          }}
        }});
      }});
      prodBtn.addEventListener("click", function () {{
        if (!cascade.division || cascade.loadingProducts) return;
        openSimple(prodBtn, cascade.loadedProducts, function (val) {{
          if (cascade.product_line !== val) {{
            cascade.product_line = val;
            cascade.components = [];
            renderChips();
          }}
          updateCascadeUI();
        }});
      }});
      compBtn.addEventListener("click", function () {{
        if (!cascade.product_line) return;
        openVirtualComp(compBtn);
      }});

      var picker = attachDualMonthPicker({{
        inputEl: document.getElementById("wb01-daterange-display"),
        triggerBtn: document.getElementById("wb01-daterange-btn"),
        initialYear: {int(exp["initial_year"])},
        initialMonth: {int(exp["initial_month"])},
        blackoutDates: {_safe_js_json(exp["blackout_dates"])}
      }});

      confirmBtn.addEventListener("click", function () {{
        syncAll();
        var dr = picker.getSelection();
        window.CraAttest.postJson("/api/wb01/confirm", {{
          controlled_fields: Object.assign({{}}, controlledStore),
          input_event_counts: Object.assign({{}}, inputEventCounts),
          preview_verified: previewVerified,
          cascade: {{ division: cascade.division, product_line: cascade.product_line, components: cascade.components.slice() }},
          date_range: {{ start_date: dr.start_date, end_date: dr.end_date }}
        }}).then(function (res) {{
          if (res.ok) {{
            confirmBtn.disabled = true;
            statusEl.className = "status-ok";
            statusEl.textContent = "Release booking submission recorded.";
          }} else {{
            statusEl.className = "status-err";
            statusEl.textContent = (res.data && res.data.error) || "Confirmation failed.";
          }}
        }});
      }});

      updateCascadeUI();
    }})();
    """
    return app.render_page("Release Booking Console", body, extra_head=extra_head, script_js=script_js)
