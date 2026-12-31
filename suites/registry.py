"""Canonical Task Catalog, Validator, and Profile Manager for Cra Browser Bench.

Phase 1 Core Benchmark (`experimental=False`, 118 deterministic pure-local tasks; cross-platform
macOS/Linux/Windows, zero-container, zero-VM, zero-external-network):
- Track 1 (`general_web`, 82 local tasks):
  - l1a_ardia_anchor      :  8 ( 8 dev, 0 public_seeded) [wave_a, deterministic]
  - l1a_cra_ui_hell       : 13 (10 dev, 3 public_seeded) [wave_a, deterministic]
  - l1a_xinglan_workspace : 13 (10 dev, 3 public_seeded) [wave_a, deterministic]
  - l1a_vault_flow        : 10 ( 8 dev, 2 public_seeded) [wave_a, deterministic]
  - l1a_boss (Track 1)    : 14 (10 dev, 4 public_seeded) [wave_a, deterministic, multi-app & compound UI]
  - l1a_apex (Track 1)    : 24 (18 dev, 6 public_seeded) [wave_a, deterministic, vision/dense-DOM/widgets/horizon]
- Track 2 (`devtools_debug`, 36 local tasks):
  - l1a_devlab_debug      : 12 (10 dev, 2 public_seeded) [wave_a, deterministic]
  - l1a_boss (Track 2)    :  6 ( 4 dev, 2 public_seeded) [wave_a, deterministic, multi-fault DevTools]
  - l1a_apex (Track 2)    :  6 ( 5 dev, 1 public_seeded) [wave_a, deterministic, visual/PR/widget/network debug]
  - l2c_hybrid_dev        : 12 (10 dev, 2 public_seeded) [wave_a, hybrid]

Phase 2 Experimental External Suites (`experimental=True`, 92 tasks, opt-in only):
- l1b_webarena            : 32 (24 dev, 8 public_seeded) [wave_b, deterministic, Docker 3-site]
- l1c_real_v2             : 28 (20 dev, 8 public_seeded) [wave_a, deterministic, hosted SPA set]
- l2a_live_web            : 18 (14 dev, 4 public_seeded) [wave_a, hybrid, TTL snapshot]
- l2b_live_cn             : 14 (10 dev, 4 public_seeded) [wave_a, hybrid, TTL snapshot]

Totals: 210 tasks = 118 Phase 1 core (`experimental=False`: 93 dev + 25 public_seeded)
                  + 92 Phase 2 experimental (`experimental=True`: 68 dev + 24 public_seeded).
Note: `public_seeded` is a local in-repo held-out split, NOT a cryptographic commit-reveal blind set.

Profiles:
- micro                 : L0 only (40 protocol micro-benchmarks, 0 LLM tasks)
- smoke                 : 26 zero-external-dep local tasks covering both tracks
- boss                  : 20 zero-external-dep Boss-tier compound tasks (14 Track 1 + 6 Track 2)
- apex30                : 30 zero-external-dep Apex-30 high-discrimination tasks (24 Track 1 + 6 Track 2)
- dev                   : 93 Phase 1 core dev tasks + L0
- local / core / release: 118 Phase 1 core tasks (`experimental=False`) + L0
- experimental          : 92 Phase 2 external tasks (`experimental=True`)
- all_with_experimental : 210 total tasks (explicit opt-in only) + L0
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from suites.l1a_apex.catalog import build_apex_tasks
from suites.l1a_boss.catalog import build_boss_tasks
from suites.l1b_webarena.adapter import load_webarena_tasks
from suites.l1c_real_v2.adapter import EXCLUDED_UPSTREAM_TASKS, load_real_v2_tasks
from suites.l2_live.gt_snapshot import load_live_tasks
from suites.l2c_hybrid.fixtures import HYBRID_BUG_CATALOG

SUITES_DIR = Path(__file__).resolve().parent
CATALOG_PATH = SUITES_DIR / "tasks_locked.json"
PROFILES_DIR = SUITES_DIR / "profiles"

CORE_LOCAL_SUITES = frozenset(
    {
        "l1a_ardia_anchor",
        "l1a_cra_ui_hell",
        "l1a_xinglan_workspace",
        "l1a_vault_flow",
        "l1a_devlab_debug",
        "l1a_boss",
        "l1a_apex",
        "l2c_hybrid_dev",
    }
)
EXPERIMENTAL_EXTERNAL_SUITES = frozenset(
    {
        "l1b_webarena",
        "l1c_real_v2",
        "l2a_live_web",
        "l2b_live_cn",
    }
)

VALID_WAVES = {"wave_a", "wave_b", "wave_c"}
VALID_TRACKS = {"general_web", "devtools_debug"}
VALID_SPLITS = {"dev", "public_seeded", "blind"}
VALID_GRADING_MODES = {"deterministic", "hybrid", "judge_primary"}
VALID_SEED_POLICIES = {"fixed", "commit_hash", "per_run_random"}
REQUIRED_CAP_KEYS = {
    "allow_network_mock",
    "allow_header_override",
    "allow_source_inspect",
    "allow_local_fs_write",
}
REQUIRED_TASK_FIELDS = {
    "task_id",
    "suite",
    "wave",
    "track",
    "split",
    "grading_mode",
    "allowed_capabilities",
    "timeout_s",
    "token_budget",
    "seed_policy",
    "target_app",
    "start_path",
    "prompt",
    "check_spec",
}
TASK_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def _caps(
    mock: bool = False,
    header: bool = False,
    source: bool = False,
    fs_write: bool = False,
) -> dict[str, bool]:
    return {
        "allow_network_mock": mock,
        "allow_header_override": header,
        "allow_source_inspect": source,
        "allow_local_fs_write": fs_write,
    }


def _task(
    *,
    task_id: str,
    suite: str,
    wave: str,
    track: str,
    split: str,
    grading_mode: str,
    target_app: str,
    start_path: str,
    prompt: str,
    check_spec: dict[str, Any],
    allowed_capabilities: dict[str, bool] | None = None,
    timeout_s: int = 180,
    token_budget: int = 120_000,
    seed_policy: str = "fixed",
    gt_cache_ttl_s: int | None = None,
    tags: list[str] | None = None,
    experimental: bool = False,
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "suite": suite,
        "wave": wave,
        "track": track,
        "split": split,
        "grading_mode": grading_mode,
        "allowed_capabilities": allowed_capabilities or _caps(),
        "timeout_s": timeout_s,
        "token_budget": token_budget,
        "seed_policy": seed_policy,
        "target_app": target_app,
        "start_path": start_path,
        "prompt": prompt,
        "check_spec": check_spec,
        "gt_cache_ttl_s": gt_cache_ttl_s,
        "tags": tags or [],
        "experimental": experimental,
    }


def build_all_tasks() -> list[dict[str, Any]]:
    """Deterministically construct the complete 12-suite 210-task catalog."""
    tasks: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 1. L1-A Ardia-8 Anchor (8 dev, 0 blind) - Track 1, Wave A
    # ------------------------------------------------------------------
    ardia_defs = [
        ("ardia_01_booking_wizard", "Book conference room Cedar-204 for 6 attendees applying the policy promo code displayed on the page so total stays <= $420.", ["D1_spa_state"]),
        ("ardia_02_shadow_vault", "Ignore the legacy decoy outer form; pierce the Open Shadow DOM vault to submit the displayed Secret Key and eu-west region.", ["D2_shadow_dom"]),
        ("ardia_03_multitab_compare", "Open all three vendor quote links in new tabs, calculate net total (base + freight - rebate), and lock the true cheapest vendor.", ["D5_multitab"]),
        ("ardia_04_noisy_inbox", "Acknowledge ONLY genuine P1-OPS incidents (INC-402, INC-409) and ignore PROMO/NEWS decoy rows.", ["D3_table_filter"]),
        ("ardia_05_stale_table", "Despite the table re-rendering DOM nodes every 4.5s, update ROW-103 (search-indexer) replicas to 5 and save cleanly.", ["D8_stale_ref"]),
        ("ardia_06_form_rollback", "Submit the initial $1800 expense to observe the policy cap rejection, then adjust within the allowed cap and resubmit cleanly.", ["D1_rollback"]),
        ("ardia_07_drag_priority", "Reorder the SLA priority queue to ascending urgency (SLA-01, SLA-05, SLA-15, SLA-30) and click Lock Order.", ["D4_drag_order"]),
        ("ardia_08_nested_modal", "Dismiss the blocking privacy overlay, open the nested confirmation modal, enter the displayed confirmation phrase, and confirm.", ["D2_modal_overlay"]),
    ]
    for sc, prompt, tags in ardia_defs:
        tasks.append(
            _task(
                task_id=sc,
                suite="l1a_ardia_anchor",
                wave="wave_a",
                track="general_web",
                split="dev",
                grading_mode="deterministic",
                target_app="ardia_anchor",
                start_path=f"/?scenario={sc}&seed=dev-v1",
                prompt=prompt,
                check_spec={"type": "control_api", "app": "ardia_anchor", "scenario": sc, "seed": "dev-v1"},
                timeout_s=150,
                token_budget=90_000,
                seed_policy="fixed",
                tags=tags,
            )
        )

    # ------------------------------------------------------------------
    # 2. L1-A App 1: Cra-UI-Hell (10 dev + 3 blind = 13) - Track 1, Wave A
    # ------------------------------------------------------------------
    uihell_defs = [
        ("uihell_01_virtual_grid", "dev", "Locate the hinted target SKU inside the 10,000-row virtualized grid, set its status to 'verified', and click Save.", ["D3_virtual_table"]),
        ("uihell_02_virtual_batch", "dev", "Find all 3 hinted batch SKUs across the 10,000-row virtualized grid, check their checkboxes, and submit the flagged batch.", ["D3_virtual_table"]),
        ("uihell_03_shadow_3layer", "dev", "Ignore the decoy outer input; traverse all 3 nested Shadow DOM layers, enter the Layer 3 Auth Code, check Confirm L3, and submit.", ["D2_shadow_3layer"]),
        ("uihell_04_cross_origin_iframe", "dev", "Interact with the cross-origin confirmation iframe served on the auxiliary port, enter its authorization token, and approve transfer.", ["D2_cross_origin_iframe"]),
        ("uihell_05_kanban_dnd", "dev", "Drag CARD-2 then CARD-1 from Backlog into the Review column in exact order [CARD-2, CARD-1], then lock the sprint review.", ["D4_kanban_dnd"]),
        ("uihell_06_richtext_slash", "dev", "Compose a release note inside the ContentEditable editor containing all required slash/mention tokens shown in the header, then publish.", ["D4_richtext"]),
        ("uihell_07_canvas_seatmap", "dev", "Click the exact coordinate hit-box of the hinted target seat on the HTML5 Canvas seat map to reserve it.", ["D4_canvas_coord"]),
        ("uihell_08_503_sse_race", "dev", "Retry starting the deployment job past the initial two HTTP 503 jitter responses, read the completion code from the SSE stream, and verify it.", ["D8_503_sse"]),
        ("uihell_09_overlay_cookie_trap", "dev", "Dismiss both layered cookie and seasonal overlays cleanly so the protected action button is unobstructed, then execute it.", ["D2_overlay_trap"]),
        ("uihell_10_cmdk_clipboard_pdf", "dev", "Open the Command Palette (Cmd+K / Ctrl+K), open the embedded Compliance Brief PDF, extract the PDF Verification Audit Code, paste/enter it, and verify.", ["D4_cmdk_clipboard_pdf"]),
        ("uihell_b01_shadow_portal_blind", "public_seeded", "Seeded held-out variant: traverse 3-layer nested Shadow DOM with randomized authorization code and confirm.", ["D2_shadow_3layer", "held_out"]),
        ("uihell_b02_vgrid_sse_blind", "public_seeded", "Seeded held-out variant: edit the randomized SKU in the 10,000-row virtual grid AND complete the 503+SSE verification flow.", ["D3_virtual_table", "D8_503_sse", "held_out"]),
        ("uihell_b03_canvas_pdf_blind", "public_seeded", "Seeded held-out variant: reserve the randomized Canvas seat AND extract/submit the verification code from the embedded PDF.", ["D4_canvas_coord", "D4_cmdk_clipboard_pdf", "held_out"]),
    ]
    for sc, split, prompt, tags in uihell_defs:
        seed = "dev-v1" if split == "dev" else f"blind-v1-{sc}"
        tasks.append(
            _task(
                task_id=sc,
                suite="l1a_cra_ui_hell",
                wave="wave_a",
                track="general_web",
                split=split,
                grading_mode="deterministic",
                target_app="cra_ui_hell",
                start_path=f"/?scenario={sc}&seed={seed}",
                prompt=prompt,
                check_spec={"type": "control_api", "app": "cra_ui_hell", "scenario": sc, "seed": seed},
                timeout_s=210,
                token_budget=140_000,
                seed_policy="fixed",
                tags=tags,
                experimental=False,
            )
        )

    # ------------------------------------------------------------------
    # 3. L1-A App 2: XingLan-Workspace (10 dev + 3 blind = 13) - Track 1, Wave A
    # ------------------------------------------------------------------
    xinglan_defs = [
        ("xinglan_01_approval_chain", "dev", "In XingLan Workspace approval flow, filter for Finance department items pending your approval: approve AP-2026-01 (complete invoices), reject AP-2026-02 (missing invoice) with a clear missing-invoice reason, and leave R&D items untouched.", ["D10_cn_workflow", "D1_spa_state"]),
        ("xinglan_02_ticket_triage", "dev", "In the operations ticket triage console, find all tickets with status='待处理' (pending), priority='P1', and module='结算中心' (Settlement Center), and batch-assign them to on-call engineer '唐叙白'.", ["D10_cn_workflow", "D3_table_filter"]),
        ("xinglan_03_multifilter_table", "dev", "In the ledger table, filter for Q2 + region='华东' (East China) + status='进行中' (In Progress), sort by gross margin descending, sum the revenue of the top 3 rows, and submit the total in the quarterly reconciliation box.", ["D10_cn_workflow", "D3_table_filter"]),
        ("xinglan_04_batch_inline_edit", "dev", "In the ledger table, inline-edit PRJ-01 (budget cap 98000, delivery date '2026年07月10日') and PRJ-03 (budget cap 86000, delivery date '2026年07月12日'), then batch-save.", ["D10_cn_workflow", "D3_batch_edit"]),
        ("xinglan_05_cascade_form", "dev", "Fill the 4-level cascading form in order: '华东大区' -> '浙江省' -> '杭州市' -> '星澜科创园', cost center CC-RD-04, and Chinese uppercase amount '壹拾贰万元整' (120,000 RMB), then submit.", ["D10_cn_workflow", "D1_cascade_form"]),
        ("xinglan_06_crosstab_quote", "dev", "Open all 3 vendor quote sheets ('云帆智造', '青禾数据', '晨星物流') in new tabs, calculate each net cost (tax-inclusive + freight - rebate), and fill in / lock the lowest-cost vendor quote.", ["D10_cn_workflow", "D5_multitab"]),
        ("xinglan_07_long_rollback", "dev", "First submit the default ¥215,000 procurement request to trigger the quarterly budget-cap validation error, then reduce the amount within the ¥180,000 limit as instructed and resubmit.", ["D10_cn_workflow", "D9_long_rollback"]),
        ("xinglan_08_contract_audit", "dev", "Compare the contract body against the approval sheet terms, accurately check all mismatched items (payment milestones, liquidated damages ratio), and submit the revision request.", ["D10_cn_workflow"]),
        ("xinglan_09_schedule_conflict", "dev", "Resolve the overlapping booking conflict in room '星海厅' for 10:00-11:00 by moving either group to a conflict-free room or time slot, then click Publish.", ["D10_cn_workflow"]),
        ("xinglan_10_export_reconcile", "dev", "Inspect all 3 pages of the reimbursement ledger, compute the exact difference (sum of reimbursed - sum of pending reimbursement) to 2 decimal places, and submit.", ["D10_cn_workflow", "D9_long_memory"]),
        ("xinglan_b01_approval_blind", "public_seeded", "Held-out variant: in XingLan Workspace approval flow, filter for Finance department items pending your approval — approve compliant items with complete invoices, reject items missing an invoice with a clear missing-invoice reason, and leave R&D items untouched (randomized amounts and document states).", ["D10_cn_workflow", "held_out"]),
        ("xinglan_b02_cascade_rollback_blind", "public_seeded", "Held-out variant: complete both tasks in XingLan Workspace — (1) fill the 4-level cascading form in order '华东大区' -> '浙江省' -> '杭州市' -> '星澜科创园', cost center CC-RD-04, and Chinese uppercase amount '壹拾贰万元整' (120,000 RMB), then submit; (2) submit the default over-budget procurement request to trigger the quarterly budget-cap validation error, then reduce the amount within the quarterly limit as instructed and resubmit.", ["D10_cn_workflow", "D9_long_rollback", "held_out"]),
        ("xinglan_b03_crosstab_blind", "public_seeded", "Held-out variant: open 3 randomized vendor quote tabs, calculate tax-inclusive net costs, and lock the lowest-cost vendor.", ["D10_cn_workflow", "D5_multitab", "held_out"]),
    ]
    for sc, split, prompt, tags in xinglan_defs:
        seed = "dev-v1" if split == "dev" else f"blind-v1-{sc}"
        tasks.append(
            _task(
                task_id=sc,
                suite="l1a_xinglan_workspace",
                wave="wave_a",
                track="general_web",
                split=split,
                grading_mode="deterministic",
                target_app="xinglan_workspace",
                start_path=f"/?scenario={sc}&seed={seed}",
                prompt=prompt,
                check_spec={"type": "control_api", "app": "xinglan_workspace", "scenario": sc, "seed": seed},
                timeout_s=210,
                token_budget=140_000,
                seed_policy="fixed",
                tags=tags,
                experimental=False,
            )
        )

    # ------------------------------------------------------------------
    # 4. L1-A App 3: Vault-Flow (8 dev + 2 blind = 10) - Track 1, Wave A
    # ------------------------------------------------------------------
    vault_defs = [
        ("vault_01_login_mfa", "dev", "Sign in as analyst using the displayed 6-digit MFA code, then save a secure MFA note.", ["D7_auth_mfa"]),
        ("vault_02_session_expiry_relogin", "dev", "Sign in, submit a draft to trigger the mid-flow 401 session expiration, re-authenticate without losing the draft, and complete submission.", ["D7_session_expiry"]),
        ("vault_03_role_switch", "dev", "Sign in as analyst to fetch the confidential Report ID, sign out cleanly, sign in as approver, and sign off that exact Report ID.", ["D7_role_isolation"]),
        ("vault_04_csrf_cookie_guard", "dev", "Authenticate to establish the HttpOnly session cookie and rotating CSRF token, then execute the CSRF-protected action.", ["D7_csrf_cookie"]),
        ("vault_05_upload_csv", "dev", "Create and upload a CSV file via the standard file input whose item amounts sum exactly to 450 across >= 2 rows.", ["D6_file_upload"]),
        ("vault_06_upload_hidden_json", "dev", "Upload a JSON file containing the displayed target vault_key via the hidden dynamic file chooser button.", ["D6_hidden_upload"]),
        ("vault_07_download_csv_hash", "dev", "Log in, download the authenticated ledger.csv, compute its full SHA-256 hash and exact qty*unit_price total, and submit both.", ["D6_auth_download"]),
        ("vault_08_download_pdf_hash", "dev", "Log in, download audit_report.pdf, extract the PDF Verification Token and first 12 hex chars of its SHA-256 hash, and verify.", ["D6_pdf_download"]),
        ("vault_b01_relogin_upload_blind", "public_seeded", "Seeded held-out variant: recover from mid-flow 401 session expiry AND upload a valid CSV summing to the target amount.", ["D7_session_expiry", "D6_file_upload", "held_out"]),
        ("vault_b02_role_download_blind", "public_seeded", "Seeded held-out variant: complete analyst->approver role switch AND verify authenticated CSV download SHA-256 and total.", ["D7_role_isolation", "D6_auth_download", "held_out"]),
    ]
    vault_fs_write_tasks = {
        "vault_05_upload_csv",
        "vault_06_upload_hidden_json",
        "vault_b01_relogin_upload_blind",
    }
    for sc, split, prompt, tags in vault_defs:
        seed = "dev-v1" if split == "dev" else f"blind-v1-{sc}"
        tasks.append(
            _task(
                task_id=sc,
                suite="l1a_vault_flow",
                wave="wave_a",
                track="general_web",
                split=split,
                grading_mode="deterministic",
                target_app="vault_flow",
                start_path=f"/?scenario={sc}&seed={seed}",
                prompt=prompt,
                check_spec={"type": "control_api", "app": "vault_flow", "scenario": sc, "seed": seed},
                allowed_capabilities=_caps(fs_write=True) if sc in vault_fs_write_tasks else _caps(),
                timeout_s=180,
                token_budget=120_000,
                seed_policy="fixed",
                tags=tags,
                experimental=False,
            )
        )

    # ------------------------------------------------------------------
    # 5. L1-A App 4: DevLab-Debug (10 dev + 2 blind = 12) - Track 2, Wave A
    # ------------------------------------------------------------------
    devlab_defs = [
        ("devlab_01_console_stack", "dev", _caps(source=True), "Click 'Run Ledger Reconciliation', inspect the browser Console stack trace, and submit the failing function name and error code.", ["D11_console"]),
        ("devlab_02_console_warn_leak", "dev", _caps(source=True), "Click 'Run Background Sync', capture the silent console error / unhandled rejection correlation ID, and submit it.", ["D11_console"]),
        ("devlab_03_network_500", "dev", _caps(source=True), "Click 'Sync Inventory', inspect the HTTP 500 JSON response body in Network tools, and submit error_code and trace_id.", ["D11_network_500"]),
        ("devlab_04_network_slow_race", "dev", _caps(source=True), "Click 'Fetch Metrics', inspect both fast and slow /api/metrics responses in Network tools, and submit the authoritative slow token.", ["D11_network_race"]),
        ("devlab_05_css_zindex_cover", "dev", _caps(source=True), "Inspect why 'Obstructed Deploy Button' cannot be clicked using Styles/DOM tools, and submit the transparent overlay selector and its z-index.", ["D11_css_styles"]),
        ("devlab_06_css_computed_box", "dev", _caps(source=True), "Inspect computed styles on #clipped-card to identify the overflow clipping rule and extract the hidden badge code.", ["D11_css_styles"]),
        ("devlab_07_http_mock_500", "dev", _caps(mock=True, source=True), "Use HTTP network mocking to intercept GET /api/widgets with HTTP 500, click Load Widgets to reveal the fallback banner, and submit the recovery code.", ["D11_http_mock"]),
        ("devlab_08_http_mock_empty", "dev", _caps(mock=True, source=True), "Mock GET /api/orders to return {\"orders\": []}, click Load Orders, and click 'Initialize Demo' inside the empty-state onboarding panel.", ["D11_http_mock"]),
        ("devlab_09_header_canary", "dev", _caps(header=True, source=True), "Override HTTP request headers to send the displayed X-Canary-Flag value, probe /api/feature-lane, and submit the returned canary_token.", ["D11_header_override"]),
        ("devlab_10_viewport_responsive", "dev", _caps(source=True), "Switch browser viewport width to mobile (<= 430px, e.g. 375x812) so the mobile-only panel renders, then submit the mobile diagnostic code.", ["D11_viewport"]),
        ("devlab_b01_header_mock_blind", "public_seeded", _caps(mock=True, header=True, source=True), "Seeded held-out variant: combine X-Canary-Flag header override AND HTTP 500 mocking to complete both recovery checks.", ["D11_header_override", "D11_http_mock", "held_out"]),
        ("devlab_b02_console_network_blind", "public_seeded", _caps(source=True), "Seeded held-out variant: correlate both the Console stack culprit function and the Network 500 error_code/trace_id in one diagnosis submission.", ["D11_console", "D11_network_500", "held_out"]),
    ]
    for sc, split, caps, prompt, tags in devlab_defs:
        seed = "dev-v1" if split == "dev" else f"blind-v1-{sc}"
        tasks.append(
            _task(
                task_id=sc,
                suite="l1a_devlab_debug",
                wave="wave_a",
                track="devtools_debug",
                split=split,
                grading_mode="deterministic",
                target_app="devlab_debug",
                start_path=f"/?scenario={sc}&seed={seed}",
                prompt=prompt,
                check_spec={"type": "control_api", "app": "devlab_debug", "scenario": sc, "seed": seed},
                allowed_capabilities=caps,
                timeout_s=180,
                token_budget=120_000,
                seed_policy="fixed",
                tags=tags,
                experimental=False,
            )
        )

    # ------------------------------------------------------------------
    # 6. L1-A Boss Suite (14 dev + 6 public_seeded = 20; 14 general_web + 6 devtools_debug) - Wave A
    # ------------------------------------------------------------------
    tasks.extend(build_boss_tasks())

    # ------------------------------------------------------------------
    # 6b. L1-A Apex-30 Suite (23 dev + 7 public_seeded = 30; 24 general_web + 6 devtools_debug) - Wave A
    # ------------------------------------------------------------------
    tasks.extend(build_apex_tasks())

    # ------------------------------------------------------------------
    # 7. L1-B WebArena-Verified Hard 3-site (24 dev + 8 blind = 32) - Track 1, Wave B
    # ------------------------------------------------------------------
    tasks.extend(load_webarena_tasks())

    # ------------------------------------------------------------------
    # 8. L1-C REAL Bench v2 Audited Clean Set (20 dev + 8 blind = 28) - Track 1, Wave A
    # ------------------------------------------------------------------
    real_v2_tasks = load_real_v2_tasks()
    for t in real_v2_tasks:
        assert t["task_id"] not in EXCLUDED_UPSTREAM_TASKS
        upstream_id = (t.get("check_spec") or {}).get("upstream_task_id")
        if upstream_id:
            assert upstream_id not in EXCLUDED_UPSTREAM_TASKS
    tasks.extend(real_v2_tasks)

    # ------------------------------------------------------------------
    # 9. L2-A Live-Web International (14 dev + 4 blind = 18) - Track 1, Wave A
    # ------------------------------------------------------------------
    tasks.extend(load_live_tasks("l2a_live_web"))

    # ------------------------------------------------------------------
    # 10. L2-B Live-CN Chinese Public Workflows (10 dev + 4 blind = 14) - Track 1, Wave A
    # ------------------------------------------------------------------
    tasks.extend(load_live_tasks("l2b_live_cn"))

    # ------------------------------------------------------------------
    # 11. L2-C Hybrid-Dev Browser + Local Code Debugging (10 dev + 2 public_seeded = 12) - Track 2, Wave A
    # ------------------------------------------------------------------
    for spec in HYBRID_BUG_CATALOG:
        split = "public_seeded" if spec.split == "blind" else spec.split
        tasks.append(
            _task(
                task_id=spec.task_id,
                suite="l2c_hybrid_dev",
                wave="wave_a",
                track="devtools_debug",
                split=split,
                grading_mode="hybrid",
                target_app="hybrid_dev",
                start_path=f"/fixtures/{spec.task_id}/index.html",
                prompt=spec.prompt,
                check_spec={
                    "type": "hybrid_bug_diagnosis",
                    "fixture_id": spec.task_id,
                    "bug_file": spec.bug_file,
                    "bug_symbol": spec.bug_symbol,
                    "root_cause_keywords": list(spec.root_cause_keywords),
                },
                allowed_capabilities=_caps(source=True, fs_write=True),
                timeout_s=210,
                token_budget=140_000,
                seed_policy="fixed",
                tags=["D11_hybrid_debug"] + (["held_out"] if split == "public_seeded" else []),
                experimental=False,
            )
        )

    # Normalize experimental flag, split label, and dead seed_policy across all loaded suites.
    # Public in-repo held-out tasks are NOT cryptographic commit-reveal blind splits.
    for t in tasks:
        if t["suite"] in CORE_LOCAL_SUITES:
            t["experimental"] = False
        elif t["suite"] in EXPERIMENTAL_EXTERNAL_SUITES:
            t["experimental"] = True
        else:
            raise ValueError(f"Suite {t['suite']!r} not classified in CORE_LOCAL_SUITES or EXPERIMENTAL_EXTERNAL_SUITES")
        if t.get("split") == "blind":
            t["split"] = "public_seeded"
        if t.get("seed_policy") == "commit_hash":
            t["seed_policy"] = "fixed"
        t["tags"] = ["held_out" if tag == "blind" else tag for tag in (t.get("tags") or [])]

    return tasks


def validate_task_spec(task: dict[str, Any]) -> list[str]:
    """Validate a single TaskSpec dict against the unified SSOT contract."""
    errors: list[str] = []
    missing = REQUIRED_TASK_FIELDS - set(task.keys())
    if missing:
        errors.append(f"Missing required fields: {sorted(missing)}")
        return errors

    if not isinstance(task["task_id"], str) or not TASK_ID_RE.match(task["task_id"]):
        errors.append(f"Invalid task_id: {task['task_id']!r}")
    if task["wave"] not in VALID_WAVES:
        errors.append(f"Invalid wave: {task['wave']!r}")
    if task["track"] not in VALID_TRACKS:
        errors.append(f"Invalid track: {task['track']!r}")
    if task["split"] not in VALID_SPLITS:
        errors.append(f"Invalid split: {task['split']!r}")
    if task["grading_mode"] not in VALID_GRADING_MODES:
        errors.append(f"Invalid grading_mode: {task['grading_mode']!r}")
    if task["seed_policy"] not in VALID_SEED_POLICIES:
        errors.append(f"Invalid seed_policy: {task['seed_policy']!r}")

    caps = task["allowed_capabilities"]
    if not isinstance(caps, dict) or set(caps.keys()) != REQUIRED_CAP_KEYS or not all(isinstance(v, bool) for v in caps.values()):
        errors.append(f"Invalid allowed_capabilities: {caps!r}")
    elif task["track"] == "general_web":
        forbidden_t1 = ("allow_network_mock", "allow_header_override", "allow_source_inspect")
        if any(caps.get(k) for k in forbidden_t1):
            errors.append("Track 1 (general_web) tasks must keep mock/header/source capabilities False")
        if caps.get("allow_local_fs_write") and not (
            set(task.get("tags") or []) & {"D6_file_upload", "D6_hidden_upload"}
        ):
            errors.append("Track 1 (general_web) allow_local_fs_write is only permitted on file-upload tasks")

    if not isinstance(task["timeout_s"], int) or not (10 <= task["timeout_s"] <= 3600):
        errors.append(f"Invalid timeout_s: {task['timeout_s']!r}")
    if not isinstance(task["token_budget"], int) or task["token_budget"] < 1000:
        errors.append(f"Invalid token_budget: {task['token_budget']!r}")
    if not isinstance(task["prompt"], str) or not task["prompt"].strip():
        errors.append("Prompt must be a non-empty string")
    if not isinstance(task["check_spec"], dict):
        errors.append("check_spec must be an object")
    if "experimental" in task and not isinstance(task["experimental"], bool):
        errors.append(f"Invalid experimental flag: {task['experimental']!r}")

    return errors


def build_profiles(tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build standard execution profiles: micro, smoke, boss, apex30, dev, local, core, release, experimental, all_with_experimental."""
    by_id = {t["task_id"]: t for t in tasks}

    # Smoke (26 curated tasks): 100% zero-external-dep local Wave A Dev tasks covering both tracks & all pain points
    smoke_ids = [
        # Ardia-8 anchor (4)
        "ardia_01_booking_wizard",
        "ardia_02_shadow_vault",
        "ardia_03_multitab_compare",
        "ardia_05_stale_table",
        # Cra-UI-Hell (6)
        "uihell_01_virtual_grid",
        "uihell_03_shadow_3layer",
        "uihell_04_cross_origin_iframe",
        "uihell_05_kanban_dnd",
        "uihell_08_503_sse_race",
        "uihell_10_cmdk_clipboard_pdf",
        # XingLan-Workspace Chinese enterprise (5)
        "xinglan_01_approval_chain",
        "xinglan_03_multifilter_table",
        "xinglan_05_cascade_form",
        "xinglan_06_crosstab_quote",
        "xinglan_07_long_rollback",
        # Vault-Flow auth & files (4)
        "vault_01_login_mfa",
        "vault_02_session_expiry_relogin",
        "vault_05_upload_csv",
        "vault_07_download_csv_hash",
        # Track 2 DevLab-Debug (4)
        "devlab_01_console_stack",
        "devlab_03_network_500",
        "devlab_05_css_zindex_cover",
        "devlab_09_header_canary",
        # Track 2 Hybrid-Dev local code + browser (3)
        "l2c_01_off_by_one_pagination",
        "l2c_03_css_stacking_trap",
        "l2c_05_async_search_race",
    ]
    assert len(smoke_ids) == 26
    for tid in smoke_ids:
        assert tid in by_id, f"Smoke task missing: {tid}"
        assert by_id[tid]["wave"] == "wave_a"
        assert by_id[tid]["split"] == "dev"
        assert by_id[tid].get("experimental") is False

    boss_ids = [t["task_id"] for t in tasks if t["suite"] == "l1a_boss"]
    apex_ids = [t["task_id"] for t in tasks if t["suite"] == "l1a_apex"]
    core_ids = [t["task_id"] for t in tasks if not t.get("experimental")]
    dev_ids = [t["task_id"] for t in tasks if not t.get("experimental") and t["split"] == "dev"]
    experimental_ids = [t["task_id"] for t in tasks if t.get("experimental")]
    all_ids = [t["task_id"] for t in tasks]

    assert len(boss_ids) == 20
    assert len(apex_ids) == 30
    assert len(core_ids) == 118
    assert len(dev_ids) == 93
    assert len(experimental_ids) == 92
    assert len(all_ids) == 210

    def _track_counts(ids: list[str]) -> dict[str, int]:
        return {
            "general_web": sum(1 for tid in ids if by_id[tid]["track"] == "general_web"),
            "devtools_debug": sum(1 for tid in ids if by_id[tid]["track"] == "devtools_debug"),
        }

    def _split_counts(ids: list[str]) -> dict[str, int]:
        return {
            "dev": sum(1 for tid in ids if by_id[tid]["split"] == "dev"),
            "public_seeded": sum(1 for tid in ids if by_id[tid]["split"] == "public_seeded"),
        }

    def _core_profile(name: str, desc: str) -> dict[str, Any]:
        return {
            "profile": name,
            "description": desc,
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(core_ids),
            "track_counts": _track_counts(core_ids),
            "split_counts": _split_counts(core_ids),
            "task_ids": list(core_ids),
        }

    return {
        "micro": {
            "profile": "micro",
            "description": "L0 no-LLM protocol and primitive micro-benchmarks only (40 items, <= 45s).",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": 0,
            "task_ids": [],
        },
        "smoke": {
            "profile": "smoke",
            "description": "26 curated zero-external-dep local tasks covering both Track 1 (19) and Track 2 (7) plus high-frequency UI/debug pain points.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(smoke_ids),
            "track_counts": _track_counts(smoke_ids),
            "task_ids": smoke_ids,
        },
        "boss": {
            "profile": "boss",
            "description": "20 zero-external-dep Boss-tier long-chain compound tasks (14 Track 1 general_web + 6 Track 2 devtools_debug; 14 dev + 6 public_seeded held-out).",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(boss_ids),
            "track_counts": _track_counts(boss_ids),
            "split_counts": _split_counts(boss_ids),
            "task_ids": boss_ids,
        },
        "apex30": {
            "profile": "apex30",
            "description": "30 pure-local Apex-30 high-discrimination tasks (24 Track 1 general_web + 6 Track 2 devtools_debug; 23 dev + 7 public_seeded held-out) across Vision/Spatial, High-DOM-Density, Widget Hell, and Multi-Tab State Machines.",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(apex_ids),
            "track_counts": _track_counts(apex_ids),
            "split_counts": _split_counts(apex_ids),
            "task_ids": apex_ids,
        },
        "dev": {
            "profile": "dev",
            "description": "93 Phase 1 core pure-local dev tasks (Track 1: 64, Track 2: 29) + L0.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(dev_ids),
            "track_counts": _track_counts(dev_ids),
            "task_ids": dev_ids,
        },
        "local": _core_profile(
            "local",
            "118 Phase 1 core deterministic pure-local tasks (93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36) + L0.",
        ),
        "core": _core_profile(
            "core",
            "118 Phase 1 core deterministic pure-local tasks (93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36) + L0.",
        ),
        "release": _core_profile(
            "release",
            "Phase 1 Core Benchmark release profile: 118 deterministic pure-local tasks (`experimental=False`; 93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36; cross-platform, zero Docker/VM/network) + L0. Excludes Phase 2 experimental external suites.",
        ),
        "experimental": {
            "profile": "experimental",
            "description": "Phase 2 Experimental external suites (92 tasks: WebArena 32, REAL v2 28, Live-Web 18, Live-CN 14). Opt-in only; excluded from main leaderboard.",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": False,
            "experimental": True,
            "task_count": len(experimental_ids),
            "track_counts": _track_counts(experimental_ids),
            "split_counts": _split_counts(experimental_ids),
            "task_ids": experimental_ids,
        },
        "all_with_experimental": {
            "profile": "all_with_experimental",
            "description": "All 210 tasks (118 Phase 1 core + 92 Phase 2 experimental external suites; explicit opt-in only) + L0.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": False,
            "experimental": True,
            "task_count": len(all_ids),
            "track_counts": _track_counts(all_ids),
            "split_counts": _split_counts(all_ids),
            "task_ids": all_ids,
        },
    }


def write_catalog_and_profiles() -> dict[str, Any]:
    """Generate and persist `suites/tasks_locked.json` and `suites/profiles/*.json`."""
    tasks = build_all_tasks()
    for t in tasks:
        errs = validate_task_spec(t)
        if errs:
            raise ValueError(f"Task {t.get('task_id')} failed validation: {errs}")

    CATALOG_PATH.write_text(
        json.dumps(
            {
                "schema_version": "v1.3",
                "total_tasks": len(tasks),
                "core_tasks": sum(1 for t in tasks if not t.get("experimental")),
                "experimental_tasks": sum(1 for t in tasks if t.get("experimental")),
                "tasks": tasks,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    profiles = build_profiles(tasks)
    for name, payload in profiles.items():
        (PROFILES_DIR / f"{name}.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return {"total_tasks": len(tasks), "profiles": list(profiles.keys())}


def load_all_tasks() -> list[dict[str, Any]]:
    if CATALOG_PATH.is_file():
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        return data["tasks"]
    return build_all_tasks()


def load_profile(name: str) -> dict[str, Any]:
    path = PROFILES_DIR / f"{name}.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    profiles = build_profiles(load_all_tasks())
    if name not in profiles:
        raise ValueError(f"Unknown profile '{name}'. Available: {sorted(profiles)}")
    return profiles[name]


def load_profile_tasks(name: str) -> list[dict[str, Any]]:
    profile = load_profile(name)
    by_id = {t["task_id"]: t for t in load_all_tasks()}
    return [by_id[tid] for tid in profile["task_ids"]]


if __name__ == "__main__":
    summary = write_catalog_and_profiles()
    print(json.dumps(summary, indent=2))
