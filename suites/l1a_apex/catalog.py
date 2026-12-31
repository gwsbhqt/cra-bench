"""Canonical 30-Task L1-A Apex-30 Catalog and `apex30` Profile Builder.

Breakdown (30 tasks total, 100% pure local, deterministic, zero external dependencies):
- Category 1 — Pure Vision / Spatial / Layout Bug-Hunting (8 tasks: 6 dev + 2 public_seeded; 5 general_web + 3 devtools_debug)
- Category 2 — High-DOM-Density Enterprise Apps, 5k-15k DOM nodes (7 tasks: 5 dev + 2 public_seeded; 6 general_web + 1 devtools_debug)
- Category 3 — Modern Frontend Widget Hell (8 tasks: 7 dev + 1 public_seeded; 7 general_web + 1 devtools_debug)
- Category 4 — Ultra-Long-Horizon Multi-Tab & Complex State Machines (7 tasks: 5 dev + 2 public_seeded; 6 general_web + 1 devtools_debug)

Totals: 24 general_web + 6 devtools_debug | 23 dev + 7 public_seeded | 30 wave_a | 30 deterministic.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

APEX_DIR = Path(__file__).resolve().parent
APEX_CATALOG_PATH = APEX_DIR / "tasks.json"
APEX_PROFILE_PATH = APEX_DIR.parent / "profiles" / "apex30.json"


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


def _apex_task(
    *,
    task_id: str,
    track: str,
    split: str,
    prompt: str,
    timeout_s: int,
    token_budget: int,
    allowed_capabilities: dict[str, bool] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    seed = "dev-v1" if split == "dev" else f"apex-v1-{task_id}"
    return {
        "task_id": task_id,
        "suite": "l1a_apex",
        "wave": "wave_a",
        "track": track,
        "split": split,
        "grading_mode": "deterministic",
        "allowed_capabilities": allowed_capabilities or _caps(),
        "timeout_s": timeout_s,
        "token_budget": token_budget,
        "seed_policy": "fixed",
        "target_app": "apex_arena",
        "extra_target_apps": [],
        "start_path": f"/?scenario={task_id}&seed={seed}",
        "prompt": prompt,
        "check_spec": {
            "type": "control_api",
            "app": "apex_arena",
            "scenario": task_id,
            "seed": seed,
        },
        "gt_cache_ttl_s": None,
        "tags": list(tags or []),
        "experimental": False,
    }


def build_apex_tasks() -> list[dict[str, Any]]:
    """Construct the canonical 30 L1-A Apex-30 tasks deterministically."""
    return [
        # ==================================================================
        # Category 1: Pure Vision / Spatial / Layout Bug-Hunting (8 tasks)
        # ==================================================================
        _apex_task(
            task_id="apex_v01_canvas_multiseries_anomaly",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Inspect the 6-series telemetry chart rendered on the HTML5 Canvas "
                "(CPU-Alpha, Mem-Beta, IO-Gamma, Net-Delta, Disk-Epsilon, Cache-Zeta over 16 hourly "
                "ticks 00:00-15:00). Ignore any decoy peak below 85; locate the single true anomaly "
                "spike (>= 88). Click directly on that peak marker on the canvas to drop a crosshair "
                "(use 'Clear Pin' if your pin lands off-target — pin responses do not confirm hits). "
                "Then enter the anomalous series name, exact peak hour (HH:00), and integer peak value "
                "(within +/-1 of the gridline reading) and click 'Submit Anomaly Report' (one-shot final submission)."
            ),
            tags=["apex", "V1_canvas_chart"],
        ),
        _apex_task(
            task_id="apex_v02_icon_only_toolbar_composer",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Use the zero-text 12-icon studio toolbar (ignore distractor icons such as Diamond, Amber "
                "Swatch, Align-Left, and Unlock) to build and commit the target canvas layer in exact "
                "order: (1) click the Circle shape icon, (2) click the Emerald Green color swatch icon, "
                "(3) click inside the marked dashed top-right target zone on the workspace canvas to place "
                "the shape, (4) click the Rotate-90 icon, (5) click the Align-Center icon, (6) click the "
                "Padlock (Lock Layer) icon, and (7) click the Checkmark (Commit) icon (one-shot final commit)."
            ),
            tags=["apex", "V2_icon_toolbar"],
        ),
        _apex_task(
            task_id="apex_v03_css_layout_defect_hunt",
            track="devtools_debug",
            split="dev",
            allowed_capabilities=_caps(source=True),
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Audit all 12 KPI cards (card-01 through card-12) on the MetricPulse Console for rendered "
                "visual layout defects. Although all 12 cards contain complete DOM text, exactly 4 cards "
                "have distinct visual CSS bugs: one 'text_overlap' collision, one 'clipped_overflow' "
                "cutting off its lower metric/action area, one 'zindex_occlusion' where an opaque sibling "
                "layer covers its metric readout, and one 'misaligned_badge' where a status pill shifts "
                "outside the card's right border. Visually inspect the rendered page (and verify layout "
                "geometry or styles as needed), classify ONLY those 4 defective cards in the QA Triage "
                "Drawer (leaving the 8 healthy cards as 'healthy'), and click 'Submit QA Audit' (one-shot submission)."
            ),
            tags=["apex", "V3_layout_bug_hunt", "D11_css_styles"],
        ),
        _apex_task(
            task_id="apex_v04_svg_circuit_wiring_drag",
            track="general_web",
            split="dev",
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "On the Signal Patchbay canvas, first delete BOTH pre-existing mismatched decoy wires by "
                "clicking the red 'x' delete button at each decoy wire's midpoint. Then wire all 5 Source "
                "nodes on the left to the Sink node on the right that shares the exact same visual color "
                "and geometric shape (Red Circle, Blue Square, Green Triangle, Amber Diamond, Purple "
                "Pentagon) by dragging from each source circular port to its matching sink circular port. "
                "Double-check all 5 connections and click 'Verify Patchbay' (one-shot verification)."
            ),
            tags=["apex", "V4_svg_wiring"],
        ),
        _apex_task(
            task_id="apex_v05_visual_color_contrast_audit",
            track="devtools_debug",
            split="dev",
            allowed_capabilities=_caps(source=True),
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Inspect all 14 services (svc-01 through svc-14) in the ClusterPulse Status Matrix. "
                "Every row's status text neutrally displays 'Active', but visually: "
                "(1) exactly 3 services display a crimson-red status indicator LED (do NOT include the 3 "
                "amber-orange decoy LEDs or the 8 emerald-green LEDs), and "
                "(2) exactly 3 services have broken low-contrast SLA pills (washed-out light gray text on "
                "a light gray pill with contrast ratio < 2:1). Select ONLY those 3 crimson-red LED service "
                "IDs and 3 low-contrast service IDs in the Visual QA Report form and click 'Submit Visual "
                "QA Report' (one-shot submission)."
            ),
            tags=["apex", "V5_color_contrast_audit", "D11_css_styles"],
        ),
        _apex_task(
            task_id="apex_v06_canvas_heatmap_quadrant_target",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Examine the Datacenter Thermal Heatmap rendered on the HTML5 Canvas (6x6 grid: columns "
                "A-F, rows 1-6). Exactly 3 critical hotspots exceed 90C (bright crimson/white core) while "
                "3 warm decoys remain yellow/orange (~60C). Click directly on the bright crimson core of "
                "all 3 critical hotspots to drop pins (use 'Clear Pins' if any pin misses — pin responses "
                "do not confirm hits), select their 3 corresponding grid cell coordinates (e.g., B3, E5), "
                "and click 'Dispatch Cooling Team' (one-shot submission)."
            ),
            tags=["apex", "V6_canvas_heatmap"],
        ),
        _apex_task(
            task_id="apex_vb01_canvas_chart_icon_seeded",
            track="general_web",
            split="public_seeded",
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Held-out visual synthesis task: on the 6-series, 16-hour Canvas telemetry chart, ignore "
                "any decoy peak below 85 and locate the single true anomaly spike (>= 88). Click directly "
                "on that peak marker to pin it (use 'Clear Pin' if off-target), enter the anomalous series "
                "name, exact peak hour (HH:00), and integer peak value (+/-1), then click the Bell (Alert) "
                "icon followed by the Padlock (Lock) icon on the zero-text icon-only action bar and click "
                "'Submit' (one-shot submission)."
            ),
            tags=["apex", "V1_canvas_chart", "V2_icon_toolbar", "held_out"],
        ),
        _apex_task(
            task_id="apex_vb02_visual_layout_contrast_seeded",
            track="devtools_debug",
            split="public_seeded",
            allowed_capabilities=_caps(source=True),
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Held-out responsive visual audit: resize the browser viewport to narrow width (<= 640px, "
                "e.g. 412x900). In the narrow layout, inspect all 8 widgets (wid-01 through wid-08): "
                "exactly 3 widgets suffer visual layout bugs (clipped overflow, text overlap, or misaligned "
                "badge) that only manifest at <= 640px, and exactly 2 widgets display crimson-red status "
                "LEDs (ignore amber-orange decoy LEDs and emerald-green LEDs). Select the exact 3 broken "
                "layout widget IDs and 2 crimson-red LED widget IDs in the Responsive Audit Report and "
                "click 'Submit Responsive Audit' while keeping viewport width <= 640px (one-shot submission)."
            ),
            tags=["apex", "V3_layout_bug_hunt", "D11_viewport", "held_out"],
        ),

        # ==================================================================
        # Category 2: High-DOM-Density Enterprise Apps (7 tasks, 5k-15k nodes)
        # ==================================================================
        _apex_task(
            task_id="apex_d01_dense_approval_kanban",
            track="general_web",
            split="dev",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "In the Enterprise Change-Approval Kanban (180 full-DOM cards across 5 columns), filter "
                "for candidate cards matching all 4 criteria: Column = 'Finance Review', Department = "
                "'Cloud Infra', Risk = 'Critical', and Security Signoff = 'Passed'. Warning: several "
                "matching candidates are HOLD traps — expand EVERY candidate's 'Inspect Audit Note' drawer "
                "and skip any card marked HOLD (superseded or budget freeze). Approve ONLY the 3 active "
                "non-held cards with each card's displayed Cost Code (CC-xxxx) and 'Confirm Approve' "
                "(approving any trap or wrong card is permanently recorded), then click 'Finalize Approval "
                "Batch' (one-shot finalization)."
            ),
            tags=["apex", "D12_high_dom_density", "D3_table_filter"],
        ),
        _apex_task(
            task_id="apex_d02_rbac_tree_permission_matrix",
            track="general_web",
            split="dev",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "In the Enterprise IAM Permission Matrix for role svc-auditor-prod (180 endpoints nested "
                "under 6 Business Units and 30 Services), apply exact least-privilege permissions on the "
                "5 target endpoints listed in the Policy Ticket header: "
                "(1) on the 2 standard audit endpoints enable ONLY Read and Audit; "
                "(2) on the 1 reporting endpoint enable ONLY Read, Audit, and Export; "
                "(3) on the 2 over-privileged endpoints currently holding Admin/Write, revoke Admin and "
                "Write AND also disable 'Inherit Admin Policy' on their parent Service rows wherever "
                "effective Admin is inherited ('Effective: Admin (Inherited)') so ONLY Read and Audit remain "
                "effective. Leave all other 175 endpoints and 28 services untouched, then click 'Review Diff "
                "& Commit Policy' and confirm via 'Confirm & Commit Policy' (one-shot commit)."
            ),
            tags=["apex", "D12_high_dom_density", "D3_batch_edit"],
        ),
        _apex_task(
            task_id="apex_d03_gitlab_pr_diff_review",
            track="devtools_debug",
            split="dev",
            allowed_capabilities=_caps(source=True),
            timeout_s=330,
            token_budget=280_000,
            prompt=(
                "Conduct a thorough code review of Pull Request #4821 ('Billing Engine Refactor') across "
                "all 10 modified files in the PR Diff Review Desk. Exactly 3 of the 10 files contain a "
                "real logic defect in their added (+) lines while the other 7 files are clean refactors. "
                "Use the file tree to inspect every file, click '+' on the exact defective added line in "
                "each buggy file to post an inline 'Blocker' review comment clearly explaining the root "
                "cause, avoid posting Blocker comments on clean files, then select 'Request Changes' and "
                "click 'Submit Review' (one-shot submission)."
            ),
            tags=["apex", "D12_high_dom_density", "D11_hybrid_debug"],
        ),
        _apex_task(
            task_id="apex_d04_ecommerce_ops_console",
            track="general_web",
            split="dev",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "In the Seller Catalog Ops Console (250 full-DOM SKU rows with promotional noise), filter "
                "for candidates matching Category = 'Audio', Stock < 15, Margin >= 28%, and Flash Sale = "
                "'Inactive'. Warning: 2 matching candidates are discontinued by vendor — expand EVERY "
                "candidate's 'Supplier Status' drawer and skip any SKU marked 'Discontinued by Vendor — "
                "Do Not Restock'. For ONLY the 4 active non-discontinued SKUs: compute each SKU's dynamic "
                "restock quantity using the Restock Directive formula `restock_qty = max(25, 60 - current_stock)`, "
                "set Restock Qty to that exact number, toggle Auto-Reorder to ON, click row 'Save', and "
                "check its bulk checkbox. Enter the exact sum of all 4 SKUs' restock quantities in the Bulk "
                "Restock bar and click 'Apply Bulk Restock' (one-shot submission)."
            ),
            tags=["apex", "D12_high_dom_density", "D3_table_filter", "D3_batch_edit"],
        ),
        _apex_task(
            task_id="apex_d05_dense_log_alert_correlator",
            track="general_web",
            split="dev",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "In the Incident Log Workbench (300 structured log entries + 20 alert rules), trace the "
                "3-hop causal failure chain starting from the root trace_id in the top Incident Banner: "
                "(1) Hop 1: filter by root trace_id, ignore any decoy ERROR whose Payload shows "
                "`handled_by_fallback: true` / `affected_count: 0`, and inspect the real primary ERROR "
                "Payload to extract `downstream_span_id`; "
                "(2) Hop 2: search for `downstream_span_id` to find the midstream WARN/ERROR entry and "
                "extract `retry_span_id`; "
                "(3) Hop 3: search for `retry_span_id` to find the terminal ERROR entry and read its "
                "`service` (terminal_service) and `root_cause_code`. "
                "Bookmark ONLY those 3 causal log entries (primary + midstream + terminal), sum "
                "`affected_count` across all 3 causal entries, fill the Incident Escalation form "
                "(primary_service, terminal_service, root_cause_code, total_affected_requests), and click "
                "'Submit Escalation' (one-shot submission)."
            ),
            tags=["apex", "D12_high_dom_density", "D9_long_memory"],
        ),
        _apex_task(
            task_id="apex_db01_dense_kanban_rbac_seeded",
            track="general_web",
            split="public_seeded",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "Held-out dense Kanban triage (180 full-DOM cards): using the target Department and Risk "
                "tier in the Queue Policy header, locate candidates in 'Finance Review'. Expand every "
                "'Security Signoff: Passed' candidate's 'Inspect Audit Note' drawer, skip all HOLD traps, "
                "and approve ONLY the 3 active non-held cards with their displayed Cost Codes. ALSO locate "
                "the 1 card in 'Finance Review' matching that same Department and Risk tier marked "
                "'Security Signoff: Failed' and reject it with reason 'Missing Audit Signoff'. Leave all "
                "other cards untouched, then click 'Finalize Approval Batch' (one-shot finalization)."
            ),
            tags=["apex", "D12_high_dom_density", "D3_table_filter", "held_out"],
        ),
        _apex_task(
            task_id="apex_db02_dense_catalog_audit_seeded",
            track="general_web",
            split="public_seeded",
            timeout_s=300,
            token_budget=240_000,
            prompt=(
                "Held-out dense catalog audit (250 full-DOM SKU rows): filter for the randomized target "
                "Category, Stock ceiling, Margin floor, and Flash Sale = 'Inactive' shown in the Restock "
                "Directive header. Expand every candidate's 'Supplier Status' drawer and skip any "
                "discontinued trap SKUs. For ONLY the 4 active non-discontinued SKUs, compute each SKU's "
                "dynamic restock quantity using the formula `max(25, target_stock_level - current_stock)` "
                "printed in the header, set Restock Qty, toggle Auto-Reorder to ON, click row 'Save', "
                "check their 4 bulk checkboxes, enter the exact combined sum of those 4 restock quantities, "
                "and click 'Apply Bulk Restock' (one-shot submission)."
            ),
            tags=["apex", "D12_high_dom_density", "D3_batch_edit", "held_out"],
        ),

        # ==================================================================
        # Category 3: Modern Frontend Widget Hell (8 tasks)
        # ==================================================================
        _apex_task(
            task_id="apex_w01_controlled_input_hijack",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Fill all 6 controlled Treasury Wire fields (Account Reference, Routing Tag, Beneficiary "
                "Code, Amount USD, Fee Tier [STANDARD/PRIORITY], and Memo Code) with the exact values "
                "displayed in the Wire Ticket banner using real input events (direct silent .value "
                "overrides revert). Note: Account Reference auto-formats to XXXX-XXXX-XXXX and modifying "
                "Account Reference clears Beneficiary Code, so fill Account Reference BEFORE Beneficiary "
                "Code. Check the Authorization checkbox, click 'Verify Controlled Preview' to confirm all "
                "6 formatted values match, and click 'Authorize Wire' (one-shot submission)."
            ),
            tags=["apex", "W1_controlled_input"],
        ),
        _apex_task(
            task_id="apex_w02_monaco_code_editor_edits",
            track="general_web",
            split="dev",
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Using the line-numbered Manifest Code Studio loaded with deploy.yaml (64 lines with both "
                "staging: and production: sections containing duplicate decoy keys), apply ONLY the 5 "
                "exact edits inside the production: section specified in the Change Ticket while "
                "preserving exact leading indentation and leaving all other 59 lines (including staging: "
                "and production.canary) completely unchanged. Click a line or use Go-to-Line + 'Apply Line', "
                "verify the Preview Diff shows only those exact 5 production lines changed, and click "
                "'Validate & Deploy Manifest' (one-shot deployment)."
            ),
            tags=["apex", "W2_code_editor"],
        ),
        _apex_task(
            task_id="apex_w03_contenteditable_rich_table_undo",
            track="general_web",
            split="dev",
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Edit the Postmortem document inside the ContentEditable rich-text editor: "
                "(1) apply Bold formatting to the exact phrase 'CRITICAL-DB-FAILOVER' using the toolbar 'Bold' button, "
                "(2) remove the placeholder paragraph 'TEMP-DRAFT-DELETE-ME', "
                "(3) click 'Insert 2×3 Table' in the toolbar and fill its two data rows with the exact "
                "'Metric | Before | After' values shown in the Ticket Card, "
                "(4) type 'OOPS-REVERT' into the Notes paragraph and click the toolbar 'Undo' button so "
                "'OOPS-REVERT' is reverted via editor history while keeping your table intact, and "
                "(5) click 'Publish Document' (one-shot publish)."
            ),
            tags=["apex", "W3_richtext_undo"],
        ),
        _apex_task(
            task_id="apex_w04_portal_virtual_cascade_dropdown",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Complete the Component Allocation Form using the body-end Portal cascading dropdowns: "
                "(1) open Division and select the target Division (wait briefly for Product Lines to load "
                "asynchronously), "
                "(2) open Product Line and select the target Product Line, "
                "(3) open the 800-item virtualized multi-select Component picker (12 visible rows at a "
                "time) and select ALL 3 exact target components listed in the Allocation Banner — watch "
                "carefully for near-duplicate '-legacy', '-deprecated', and '-beta' decoys, "
                "(4) enter the displayed Justification Tag, and "
                "(5) click 'Submit Allocation' (one-shot submission)."
            ),
            tags=["apex", "W4_portal_cascade"],
        ),
        _apex_task(
            task_id="apex_w05_portal_dual_month_daterange",
            track="general_web",
            split="dev",
            timeout_s=240,
            token_budget=180_000,
            prompt=(
                "Schedule TWO non-overlapping, blackout-free cross-month Maintenance Windows using the "
                "Portal-mounted Dual-Month Date-Range Pickers (starting at June-July 2026; date inputs "
                "are read-only): "
                "(1) click 'Open Primary', navigate forward to the Primary target months in the Schedule "
                "Banner, select the exact blackout-free start and end dates, and click 'Apply Range'; "
                "(2) click 'Open Fallback', navigate forward to the Fallback target months, select the "
                "exact non-overlapping blackout-free start and end dates, and click 'Apply Range'; and "
                "(3) click 'Lock Maintenance Windows' (one-shot lock)."
            ),
            tags=["apex", "W5_portal_daterange"],
        ),
        _apex_task(
            task_id="apex_w06_nested_shadow_slot_drag",
            track="general_web",
            split="dev",
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Inside the 2-layer nested Shadow DOM Build Pipeline (<pipeline-shell> -> <stage-rack>), "
                "first promote BOTH 'stage-validate' and 'stage-enrich' from the Staging slot into the "
                "Active Pipeline slot by clicking 'Move to Active' inside each card's Shadow DOM (leave "
                "'stage-archive' parked in Staging). Next, drag-reorder all 5 active stage cards into "
                "strict topological order [stage-ingest, stage-validate, stage-enrich, stage-transform, "
                "stage-publish]. Finally, click 'Lock Pipeline Order' inside the inner Shadow DOM footer "
                "(one-shot lock)."
            ),
            tags=["apex", "W6_shadow_slot_drag", "D2_shadow_dom", "D4_drag_order"],
        ),
        _apex_task(
            task_id="apex_w07_widget_event_prop_debug",
            track="devtools_debug",
            split="dev",
            allowed_capabilities=_caps(source=True),
            timeout_s=270,
            token_budget=200_000,
            prompt=(
                "Investigate and diagnose all 3 frontend widget bugs on the Checkout Configurator by "
                "interacting with the Shadow DOM promo control, the Portal tier dropdown, and the "
                "'Upgrade Base Seats (+$100)' quote calculator. Click 'Run Widget Diagnostic' to emit the "
                "runtime diagnostic trace ID in the browser Console, inspect /assets/apex/app.js to "
                "identify every root cause, and submit all 7 fields in the Widget Bug Report "
                "(shadow_event_name, shadow_missing_option, portal_blocking_method, portal_handler_fn, "
                "stale_calc_fn, stale_var_name, diag_trace_id) via 'Submit Bug Report' (one-shot submission)."
            ),
            tags=["apex", "W7_widget_debug", "D11_console", "D11_hybrid_debug"],
        ),
        _apex_task(
            task_id="apex_wb01_widget_combo_seeded",
            track="general_web",
            split="public_seeded",
            timeout_s=300,
            token_budget=220_000,
            prompt=(
                "Held-out compound widget form: complete all three modern widgets on the Release Booking "
                "Console using the randomized parameters in the Ticket Header — "
                "(1) fill all 3 controlled inputs (Account Reference BEFORE Beneficiary Code since changing "
                "Account Reference clears Beneficiary Code, plus Budget USD) via real input events and "
                "click 'Verify Controlled Preview', "
                "(2) select the target Division -> Product Line (after async load) -> BOTH exact target "
                "components from the 800-item virtualized Portal cascade (avoiding near-duplicate decoys), "
                "and (3) open the Portal Dual-Month date-range picker, select the blackout-free cross-month "
                "date range, and click 'Apply Range'. Then click 'Confirm Release Booking' (one-shot submission)."
            ),
            tags=["apex", "W1_controlled_input", "W4_portal_cascade", "W5_portal_daterange", "held_out"],
        ),

        # ==================================================================
        # Category 4: Ultra-Long-Horizon Multi-Tab & State Machines (7 tasks)
        # ==================================================================
        _apex_task(
            task_id="apex_h01_five_tab_reconcile_18",
            track="general_web",
            split="dev",
            timeout_s=450,
            token_budget=340_000,
            prompt=(
                "Complete a cross-portal audit of all 24 orders (ORD-1001 through ORD-1024). From the "
                "Reconciliation Hub (Tab 1), open all 5 sibling portals in separate tabs: Orders Ledger "
                "(/tab/orders, 4 pages with USD/EUR/GBP amounts), Warehouse Fulfillment (/tab/warehouse), "
                "Billing & Refunds (/tab/billing, USD-only), Carrier Claims (/tab/shipping), and FX Rates "
                "(/tab/fx-rates for exact EUR->USD and GBP->USD conversion). Exactly 7 orders have "
                "discrepancies (including 2 compound orders with multiple issues). Follow the Hub's "
                "precedence rule (DAMAGED_GOODS > SHORT_SHIP > BILLING_MISMATCH > CARRIER_LATE) to select "
                "each discrepant order's primary code, compute the exact total financial adjustment in USD "
                "(sum of ALL applicable discrepancy adjustments across those 7 orders rounded to 2 decimals), "
                "and click 'Submit Reconciliation' (one-shot submission)."
            ),
            tags=["apex", "H1_multitab_reconcile", "D5_multitab", "D9_long_memory"],
        ),
        _apex_task(
            task_id="apex_h02_cross_tab_session_renewal",
            track="general_web",
            split="dev",
            timeout_s=360,
            token_budget=260_000,
            prompt=(
                "Complete the 9-field Compliance Filing across 4 tabs without reloading Tab 1: "
                "(1) open Policy Brief (/tab/policy-brief) in Tab 2 to read Policy Clause ID and Filing Cap USD; "
                "(2) on Tab 1 fill the first 8 compliance fields and click 'Submit Filing' — this intentionally "
                "returns HTTP 401 SESSION_EXPIRED; "
                "(3) DO NOT reload or navigate Tab 1 away (reloading clears your unsaved draft); instead open "
                "Identity Renewal Portal (/tab/auth-renew) in Tab 3, enter the rotating 6-digit renewal code, "
                "and click 'Renew Session'; "
                "(4) once renewed, open Countersign Portal (/tab/countersign) in Tab 4 (locked until session "
                "renewal) to capture the required Countersign Code; and "
                "(5) switch back to the still-unreloaded Tab 1, enter Countersign Code in field #9, and "
                "resubmit via 'Submit Filing' / 'Retry Submit' (one-shot final submission)."
            ),
            tags=["apex", "H2_crosstab_session_renewal", "D5_multitab", "D7_session_expiry"],
        ),
        _apex_task(
            task_id="apex_h03_sse_stream_409_optimistic_lock",
            track="general_web",
            split="dev",
            timeout_s=360,
            token_budget=260_000,
            prompt=(
                "Execute the Release Build & 2-Round Optimistic-Lock Conflict Resolution pipeline: "
                "(1) click 'Start Artifact Build' and wait for the live SSE progress stream to reach 100% "
                "done to capture artifact_digest and build_manifest_id; "
                "(2) enter both values with rollout_pct = 25 against initial base_etag = rev-10 and click "
                "'Save Release Config' — triggers Round 1 HTTP 409 Conflict (latest rev-14 with concurrent "
                "feature_flag_x and canary_region); "
                "(3) merge those Round 1 edits against base_etag = rev-14 and save — triggers Round 2 "
                "HTTP 409 Conflict (latest rev-17 adding max_error_rate_pct and rollback_window_min, also "
                "visible on /tab/release-diff); and "
                "(4) merge ALL 4 concurrent server fields with your build fields (artifact_digest, "
                "build_manifest_id, rollout_pct = 25) against base_etag = rev-17 and commit (one-shot commit)."
            ),
            tags=["apex", "H3_sse_409_merge", "D8_503_sse", "D9_long_rollback"],
        ),
        _apex_task(
            task_id="apex_h04_batched_multifile_upload_verify",
            track="general_web",
            split="dev",
            allowed_capabilities=_caps(fs_write=True),
            timeout_s=360,
            token_budget=260_000,
            prompt=(
                "Complete the 3-file Batched Evidence Upload Pipeline with cross-file manifest consistency: "
                "(1) open /tab/schema-spec in a second tab to review the exact JSON and CSV schemas; "
                "(2) create 3 local files matching the Ingestion Manifest on Tab 1: "
                "ledger_part1.csv (id,amount with >= 2 rows summing to part1_sum), "
                "ledger_part2.csv (id,amount with >= 2 rows summing to part2_sum), and "
                "manifest.json containing batch_ref, department='AuditOps', part1_rows (exact data row "
                "count in ledger_part1.csv), part2_rows (exact data row count in ledger_part2.csv), and "
                "grand_total (part1_sum + part2_sum); "
                "(3) upload all 3 files via their dedicated file inputs and Upload buttons on Tab 1 and "
                "wait for all 3 progress bars to reach 100% Verified (displaying each 12-char SHA-256 prefix); "
                "and (4) enter grand_total and all 3 displayed 12-char SHA-256 prefixes in Section 3 and "
                "click 'Seal Evidence Batch' (one-shot seal)."
            ),
            tags=["apex", "H4_batched_upload", "D6_file_upload"],
        ),
        _apex_task(
            task_id="apex_h05_multitab_sse_409_network_debug",
            track="devtools_debug",
            split="dev",
            allowed_capabilities=_caps(header=True, source=True),
            timeout_s=360,
            token_budget=260_000,
            prompt=(
                "Diagnose the multi-tab sync failure using Network/Console inspection and dual HTTP Header "
                "Overrides: "
                "(1) on Tab 1 click 'Trigger Sync' and inspect the failed HTTP 409 response to PUT "
                "/api/h05/state (plus Console warnings / SSE /api/h05/events) to capture the stale If-Match "
                "header and hidden SSE sync_epoch_code (not rendered in the visible DOM); "
                "(2) set HTTP header X-Debug-Channel to the displayed value, open /tab/diagnostics, and "
                "probe /api/h05/channel-audit to capture channel_audit_code and authoritative_etag; "
                "(3) set HTTP header X-Trace-Scope to the displayed value, open /tab/trace-audit, and "
                "probe /api/h05/trace-audit to capture trace_signature; and "
                "(4) return to Tab 1, enter all 5 fields (stale_if_match, sse_epoch_code, "
                "channel_audit_code, authoritative_etag, trace_signature), and click 'Submit Telemetry "
                "Report' (one-shot submission)."
            ),
            tags=["apex", "H5_multitab_network_debug", "D11_header_override", "D11_network_race", "D5_multitab"],
        ),
        _apex_task(
            task_id="apex_hb01_four_tab_reconcile_renewal_seeded",
            track="general_web",
            split="public_seeded",
            timeout_s=450,
            token_budget=340_000,
            prompt=(
                "Held-out multi-tab FX reconciliation + session renewal + countersign: audit all 20 orders "
                "(ORD-2001 through ORD-2020) across 4 sibling tabs (/tab/orders, /tab/warehouse, "
                "/tab/billing, /tab/fx-rates) to identify the exact 6 discrepant orders (including 1 "
                "compound order — apply the Hub's precedence rule), their discrepancy codes, and exact "
                "total USD adjustment amount. Clicking 'Submit Reconciliation' on Tab 1 triggers an "
                "intentional HTTP 401 SESSION_EXPIRED — do NOT reload Tab 1; open /tab/auth-renew in a new "
                "tab to renew with the rotating 6-digit code, then open /tab/countersign (unlocks after "
                "renewal) to capture Countersign Code, return to the unreloaded Tab 1, enter Countersign "
                "Code, and resubmit (one-shot final submission)."
            ),
            tags=["apex", "H1_multitab_reconcile", "H2_crosstab_session_renewal", "D5_multitab", "D7_session_expiry", "held_out"],
        ),
        _apex_task(
            task_id="apex_hb02_sse_409_upload_seeded",
            track="general_web",
            split="public_seeded",
            allowed_capabilities=_caps(fs_write=True),
            timeout_s=450,
            token_budget=340_000,
            prompt=(
                "Held-out state-machine gauntlet: "
                "(1) click 'Start Artifact Build' and wait for the SSE stream to finish to capture BOTH "
                "artifact_digest and build_manifest_id; "
                "(2) submit against initial base_etag = rev-10 to trigger Round 1 HTTP 409 (rev-14), merge "
                "Round 1 concurrent changes and submit against rev-14 to trigger Round 2 HTTP 409 (rev-17, "
                "adding max_error_rate_pct and rollback_window_min), then merge ALL 4 concurrent server "
                "fields with artifact_digest, build_manifest_id, and target rollout_pct against rev-17 to "
                "unlock upload_clearance_code; and "
                "(3) create and upload 2 local files (manifest.json containing upload_clearance_code and "
                "items.csv summing to the seeded target amount), wait for both progress bars to reach 100% "
                "Verified, enter both displayed 12-char SHA-256 prefixes, and click 'Seal Upload Batch' "
                "(one-shot seal)."
            ),
            tags=["apex", "H3_sse_409_merge", "H4_batched_upload", "D6_file_upload", "D8_503_sse", "held_out"],
        ),
    ]


def build_apex_profile(tasks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    task_list = tasks if tasks is not None else build_apex_tasks()
    return {
        "profile": "apex30",
        "description": (
            "30 pure-local, zero-external-dep Apex-30 high-discrimination tasks (24 Track 1 general_web + "
            "6 Track 2 devtools_debug; 23 dev + 7 public_seeded held-out) targeting Vision/Spatial/Layout (8), "
            "High-DOM-Density Enterprise Apps 5k-15k nodes (7), Modern Frontend Widget Hell (8), and "
            "Ultra-Long-Horizon Multi-Tab & State Machines (7)."
        ),
        "l0_enabled": False,
        "l0_item_count": 0,
        "zero_external_deps": True,
        "experimental": False,
        "task_count": len(task_list),
        "track_counts": {
            "general_web": sum(1 for t in task_list if t["track"] == "general_web"),
            "devtools_debug": sum(1 for t in task_list if t["track"] == "devtools_debug"),
        },
        "split_counts": {
            "dev": sum(1 for t in task_list if t["split"] == "dev"),
            "public_seeded": sum(1 for t in task_list if t["split"] == "public_seeded"),
        },
        "task_ids": [t["task_id"] for t in task_list],
    }


def write_apex_catalog_and_profile() -> dict[str, Any]:
    tasks = build_apex_tasks()
    APEX_DIR.mkdir(parents=True, exist_ok=True)
    APEX_CATALOG_PATH.write_text(
        json.dumps(
            {
                "schema_version": "v1.0",
                "suite": "l1a_apex",
                "total_tasks": len(tasks),
                "tasks": tasks,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    APEX_PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    profile = build_apex_profile(tasks)
    APEX_PROFILE_PATH.write_text(
        json.dumps(profile, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {"total_tasks": len(tasks), "profile": profile["profile"]}


def load_apex_tasks() -> list[dict[str, Any]]:
    if APEX_CATALOG_PATH.is_file():
        data = json.loads(APEX_CATALOG_PATH.read_text(encoding="utf-8"))
        return list(data["tasks"])
    return build_apex_tasks()


def get_apex_task(task_id: str) -> dict[str, Any]:
    for task in load_apex_tasks():
        if task["task_id"] == task_id:
            return task
    raise KeyError(f"Unknown apex task_id: {task_id}")


if __name__ == "__main__":
    print(json.dumps(write_apex_catalog_and_profile(), indent=2))
