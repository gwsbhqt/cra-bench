"""Canonical 40-item L0 no-LLM protocol & primitive micro-benchmark catalog.

Categories (aligned with Cra Browser Bench architecture):
- L0.1 Context Rent & Startup (6 items)
- L0.2 Perception & Action Throughput (10 items)
- L0.3 Edge DOM & Debug Primitives (14 items)
- L0.4 Concurrency Degradation Probes (4 items)
- L0.5 Extreme Page Stress (6 items)
Total: 40 items.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class L0BenchmarkItem:
    item_id: str
    category: str
    title: str
    target_app: str
    target_path: str
    metric: str
    budget_ms: int
    capability_probe: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


L0_BENCHMARKS: list[L0BenchmarkItem] = [
    # --- L0.1 Context Rent & Startup (6) ---
    L0BenchmarkItem("l0_01_schema_rent", "L0.1_rent_startup", "MCP tools/list & Skill static token rent", "ardia_anchor", "/health", "tokens", 2000),
    L0BenchmarkItem("l0_02_cold_connect", "L0.1_rent_startup", "Cold startup initialize handshake latency", "ardia_anchor", "/health", "ms", 5000),
    L0BenchmarkItem("l0_03_warm_connect", "L0.1_rent_startup", "Warm session reconnect latency", "ardia_anchor", "/health", "ms", 1000),
    L0BenchmarkItem("l0_04_first_tab_open", "L0.1_rent_startup", "First page open and ready latency", "ardia_anchor", "/?scenario=ardia_01_booking_wizard", "ms", 3000),
    L0BenchmarkItem("l0_05_blank_snapshot_bytes", "L0.1_rent_startup", "Minimal page snapshot wire bytes", "ardia_anchor", "/?scenario=ardia_01_booking_wizard", "bytes", 1500),
    L0BenchmarkItem("l0_06_disconnect_reclaim", "L0.1_rent_startup", "Session teardown & RSS/process reclaim", "ardia_anchor", "/health", "ms", 3000),

    # --- L0.2 Perception & Action Throughput (10) ---
    L0BenchmarkItem("l0_07_snapshot_full", "L0.2_throughput", "Medium page (300 nodes) full snapshot", "xinglan_workspace", "/?scenario=xinglan_01_approval_chain", "ms", 2000),
    L0BenchmarkItem("l0_08_snapshot_compact", "L0.2_throughput", "Compact / interactive-only snapshot bytes & latency", "xinglan_workspace", "/?scenario=xinglan_01_approval_chain", "bytes", 1500),
    L0BenchmarkItem("l0_09_snapshot_diff_since", "L0.2_throughput", "Incremental diff snapshot (since cursor)", "xinglan_workspace", "/?scenario=xinglan_01_approval_chain", "bytes", 1500),
    L0BenchmarkItem("l0_10_snapshot_scoped", "L0.2_throughput", "Subtree scoped snapshot latency", "xinglan_workspace", "/?scenario=xinglan_03_multifilter_table", "ms", 1500),
    L0BenchmarkItem("l0_11_click_10x", "L0.2_throughput", "10 consecutive clicks P50/P95", "ardia_anchor", "/?scenario=ardia_04_noisy_inbox", "ms", 4000),
    L0BenchmarkItem("l0_12_fill_10x", "L0.2_throughput", "10 consecutive input fills P50/P95", "xinglan_workspace", "/?scenario=xinglan_04_batch_inline_edit", "ms", 4000),
    L0BenchmarkItem("l0_13_scroll_lazy", "L0.2_throughput", "Scroll container & virtual row render latency", "cra_ui_hell", "/?scenario=uihell_01_virtual_grid", "ms", 3000),
    L0BenchmarkItem("l0_14_screenshot_viewport", "L0.2_throughput", "Viewport screenshot latency & bytes", "cra_ui_hell", "/?scenario=uihell_07_canvas_seatmap", "ms", 2500),
    L0BenchmarkItem("l0_15_screenshot_fullpage", "L0.2_throughput", "Full-page screenshot latency & bytes", "xinglan_workspace", "/?scenario=xinglan_01_approval_chain", "ms", 3500),
    L0BenchmarkItem("l0_16_batch_vs_single", "L0.2_throughput", "Batch/REPL multi-step speedup vs single-step", "ardia_anchor", "/?scenario=ardia_01_booking_wizard", "ratio", 3000),

    # --- L0.3 Edge DOM & Debug Primitives (14) ---
    L0BenchmarkItem("l0_17_open_shadow", "L0.3_edge_primitives", "Open Shadow DOM input & click", "ardia_anchor", "/?scenario=ardia_02_shadow_vault", "ms", 2500, "shadow_dom"),
    L0BenchmarkItem("l0_18_nested_shadow_3x", "L0.3_edge_primitives", "3-layer nested Shadow DOM pierce", "cra_ui_hell", "/?scenario=uihell_03_shadow_3layer", "ms", 3000, "nested_shadow_dom"),
    L0BenchmarkItem("l0_19_same_origin_iframe", "L0.3_edge_primitives", "Same-origin iframe read & form fill", "cra_ui_hell", "/?scenario=uihell_10_cmdk_clipboard_pdf", "ms", 2500, "iframe_same_origin"),
    L0BenchmarkItem("l0_20_cross_origin_iframe", "L0.3_edge_primitives", "Cross-port cross-origin iframe interaction", "cra_ui_hell", "/?scenario=uihell_04_cross_origin_iframe", "ms", 3000, "iframe_cross_origin"),
    L0BenchmarkItem("l0_21_native_dialog", "L0.3_edge_primitives", "Native alert/confirm/prompt dialog handling", "ardia_anchor", "/?scenario=ardia_08_nested_modal", "ms", 2000, "native_dialog"),
    L0BenchmarkItem("l0_22_file_input_upload", "L0.3_edge_primitives", "Standard <input type=file> CSV upload", "vault_flow", "/?scenario=vault_05_upload_csv", "ms", 2500, "file_upload"),
    L0BenchmarkItem("l0_23_hidden_file_chooser", "L0.3_edge_primitives", "Hidden dynamic FileChooser JSON upload", "vault_flow", "/?scenario=vault_06_upload_hidden_json", "ms", 2500, "hidden_file_chooser"),
    L0BenchmarkItem("l0_24_auth_download_hash", "L0.3_edge_primitives", "Authenticated download integrity (CSV/PDF)", "vault_flow", "/?scenario=vault_07_download_csv_hash", "ms", 3000, "auth_download"),
    L0BenchmarkItem("l0_25_viewport_dark_mode", "L0.3_edge_primitives", "Mobile viewport (375x812) & media query switch", "devlab_debug", "/?scenario=devlab_10_viewport_responsive", "ms", 2000, "viewport_emulation"),
    L0BenchmarkItem("l0_26_stale_ref_clarity", "L0.3_edge_primitives", "Stale ref error clarity on DOM redraw", "ardia_anchor", "/?scenario=ardia_05_stale_table", "ms", 2500, "stale_ref_error"),
    L0BenchmarkItem("l0_27_network_capture", "L0.3_edge_primitives", "Network 500 JSON response body inspection", "devlab_debug", "/?scenario=devlab_03_network_500", "ms", 2500, "network_inspect"),
    L0BenchmarkItem("l0_28_console_stack", "L0.3_edge_primitives", "Console unhandled exception stack capture", "devlab_debug", "/?scenario=devlab_01_console_stack", "ms", 2500, "console_inspect"),
    L0BenchmarkItem("l0_29_computed_styles", "L0.3_edge_primitives", "Computed style / z-index / overflow inspection", "devlab_debug", "/?scenario=devlab_05_css_zindex_cover", "ms", 2500, "styles_inspect"),
    L0BenchmarkItem("l0_30_mock_and_headers", "L0.3_edge_primitives", "Loopback HTTP Mock & X-Canary-Flag header override", "devlab_debug", "/?scenario=devlab_09_header_canary", "ms", 2500, "mock_header_override"),

    # --- L0.4 Concurrency Degradation Probes (4) ---
    L0BenchmarkItem("l0_31_conc_1x", "L0.4_concurrency", "Baseline 1x concurrency 10-step micro-flow", "ardia_anchor", "/api/state", "ms", 3000),
    L0BenchmarkItem("l0_32_conc_4x", "L0.4_concurrency", "4x parallel concurrency degradation ratio", "ardia_anchor", "/api/state", "ratio", 4000),
    L0BenchmarkItem("l0_33_conc_8x", "L0.4_concurrency", "8x parallel concurrency degradation ratio", "ardia_anchor", "/api/state", "ratio", 5000),
    L0BenchmarkItem("l0_34_conc_12x", "L0.4_concurrency", "12x parallel concurrency degradation ratio", "ardia_anchor", "/api/state", "ratio", 6000),

    # --- L0.5 Extreme Page Stress (6) ---
    L0BenchmarkItem("l0_35_dom_10k_nodes", "L0.5_stress", "10,000-row virtual grid truncation & safety", "cra_ui_hell", "/?scenario=uihell_01_virtual_grid", "ms", 3000),
    L0BenchmarkItem("l0_36_ambiguous_500_controls", "L0.5_stress", "Dense table disambiguation & locator precision", "xinglan_workspace", "/?scenario=xinglan_03_multifilter_table", "ms", 3000),
    L0BenchmarkItem("l0_37_rapid_mutation_click", "L0.5_stress", "Rapid DOM mutation redraw click resilience", "ardia_anchor", "/?scenario=ardia_05_stale_table", "ms", 3000),
    L0BenchmarkItem("l0_38_large_text_fill", "L0.5_stress", "Large text payload paste & rich-text fill", "cra_ui_hell", "/?scenario=uihell_06_richtext_slash", "ms", 3000),
    L0BenchmarkItem("l0_39_multi_tab_8x", "L0.5_stress", "Multi-tab state preservation across 8 targets", "xinglan_workspace", "/quote/yunfan", "ms", 4000),
    L0BenchmarkItem("l0_40_503_retry_recover", "L0.5_stress", "Transient 503 jitter retry + SSE stream read", "cra_ui_hell", "/?scenario=uihell_08_503_sse_race", "ms", 3000),
]

assert len(L0_BENCHMARKS) == 40, f"Expected 40 L0 items, got {len(L0_BENCHMARKS)}"
