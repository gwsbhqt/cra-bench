"""Category 1 Vision, Spatial, and Layout scenarios for ApexArenaApp (v2).

Exports:
- SCENARIOS: canonical ordered list of 8 vision scenario identifiers
- init_scenario(app, scenario, seed)
- evaluate_scenario(app, scenario) -> (passed, details)
- handle_request(app, method, path, query, headers, body)
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import struct
from typing import Any

from targets.common.base_server import DualPortTargetApp

SCENARIOS: list[str] = [
    "apex_v01_canvas_multiseries_anomaly",
    "apex_v02_icon_only_toolbar_composer",
    "apex_v03_css_layout_defect_hunt",
    "apex_v04_svg_circuit_wiring_drag",
    "apex_v05_visual_color_contrast_audit",
    "apex_v06_canvas_heatmap_quadrant_target",
    "apex_vb01_canvas_chart_icon_seeded",
    "apex_vb02_visual_layout_contrast_seeded",
]

# Shared chart geometry constants (used by both server hit-testing and Canvas 2D JS).
_CHART_W = 960
_CHART_H = 480
_CHART_PAD_L = 68
_CHART_PAD_R = 36
_CHART_PAD_T = 82
_CHART_PAD_B = 54
_CHART_PLOT_W = _CHART_W - _CHART_PAD_L - _CHART_PAD_R
_CHART_PLOT_H = _CHART_H - _CHART_PAD_T - _CHART_PAD_B
_CHART_HOURS = [f"{h:02d}:00" for h in range(16)]
_CHART_SERIES_META = [
    {"name": "CPU-Alpha", "color": "#2563eb", "dash": []},
    {"name": "Mem-Beta", "color": "#10b981", "dash": []},
    {"name": "IO-Gamma", "color": "#d97706", "dash": [7, 5]},
    {"name": "Net-Delta", "color": "#dc2626", "dash": []},
    {"name": "Disk-Epsilon", "color": "#7c3aed", "dash": [2, 4]},
    {"name": "Cache-Zeta", "color": "#0891b2", "dash": [9, 4, 2, 4]},
]
_CHART_PIN_TOLERANCE = 15.0

# Shared v02 (12 shuffled icons) / vb01 (6 shuffled icons) toolbar definitions.
_V02_ACTIONS = [
    "square",
    "circle",
    "diamond",
    "color_red",
    "color_emerald",
    "color_amber",
    "rotate_90",
    "align_left",
    "align_center",
    "padlock",
    "unlock",
    "checkmark",
]
_VB01_ACTIONS = ["bell", "padlock", "trash", "star", "download", "filter"]

# Shared v04 patchbay geometry (5 shapes, 2 decoy wires).
_PB_W = 840
_PB_H = 540
_PB_ROW_YS = [74, 172, 270, 368, 466]
_PB_SRC_SHAPE_X = 108
_PB_SRC_PORT_X = 186
_PB_SNK_PORT_X = 654
_PB_SNK_SHAPE_X = 732
_PB_SHAPES = [
    ("red_circle", "#dc2626", "circle"),
    ("blue_square", "#2563eb", "square"),
    ("green_triangle", "#16a34a", "triangle"),
    ("amber_diamond", "#d97706", "diamond"),
    ("purple_pentagon", "#7c3aed", "pentagon"),
]

# Shared v06 thermal heatmap geometry (6x6 grid).
_HM_W = 840
_HM_H = 588
_HM_PAD_L = 56
_HM_PAD_T = 42
_HM_CELL_W = 128
_HM_CELL_H = 87
_HM_COLS = ["A", "B", "C", "D", "E", "F"]
_HM_ROWS = ["1", "2", "3", "4", "5", "6"]
_HM_PIN_TOLERANCE = 20.0

_V03_CARDS = [
    ("card-01", "API Latency p95", "us-east-1 gateway", "142 ms"),
    ("card-02", "Error Rate", "checkout service", "0.18%"),
    ("card-03", "Queue Depth", "billing worker", "412 jobs"),
    ("card-04", "Cache Hit Ratio", "edge cluster", "96.4%"),
    ("card-05", "DB Connections", "primary pool", "84 / 120"),
    ("card-06", "Disk Throughput", "ledger volume", "318 MB/s"),
    ("card-07", "Worker CPU", "batch nodes", "61%"),
    ("card-08", "TLS Handshakes", "public ingress", "2,410/s"),
    ("card-09", "DNS Lookups", "resolver tier", "6,820/s"),
    ("card-10", "Webhook Lag", "event bridge", "92 ms"),
    ("card-11", "GC Pause Max", "search heap", "19 ms"),
    ("card-12", "Replica Drift", "analytics shard", "0.4 s"),
]
_V03_DEFECT_TYPES = ("text_overlap", "clipped_overflow", "zindex_occlusion", "misaligned_badge")

_V05_SERVICES = [f"svc-{i:02d}" for i in range(1, 15)]
_V05_SERVICE_LABELS = {
    "svc-01": "Identity Gateway",
    "svc-02": "Order Router",
    "svc-03": "Ledger Sync",
    "svc-04": "Search Indexer",
    "svc-05": "Webhook Relay",
    "svc-06": "Metrics Collector",
    "svc-07": "Billing Scheduler",
    "svc-08": "Audit Archiver",
    "svc-09": "Asset CDN Edge",
    "svc-10": "Notification Hub",
    "svc-11": "Rate Limiter",
    "svc-12": "Schema Registry",
    "svc-13": "Session Broker",
    "svc-14": "Report Exporter",
}

_VB02_WIDGETS = [
    ("wid-01", "Session Health", "auth tier", "99.94%"),
    ("wid-02", "Ingress RPS", "edge proxy", "14.2k"),
    ("wid-03", "Storage IOPS", "replica shard", "8,910"),
    ("wid-04", "Retry Queue", "async bridge", "27"),
    ("wid-05", "TLS Expiry", "cert monitor", "42 days"),
    ("wid-06", "Cache Latency", "kv cluster", "3.1 ms"),
    ("wid-07", "Job Backlog", "batch pool", "114"),
    ("wid-08", "Event Lag", "stream sink", "1.8 s"),
]


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _parse_json(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _receipt(scenario: str, seed: str) -> str:
    digest = hashlib.sha256(f"apex-receipt:{scenario}:{seed}".encode("utf-8")).hexdigest()[:8].upper()
    return f"REC-{digest}"


def _chart_xy(hour_idx: int, value: int) -> tuple[float, float]:
    x = _CHART_PAD_L + (hour_idx / 15.0) * _CHART_PLOT_W
    y = _CHART_PAD_T + (1.0 - value / 100.0) * _CHART_PLOT_H
    return (round(x, 2), round(y, 2))


def _make_led_bmp(rgb: tuple[int, int, int], size: int = 18) -> bytes:
    """Render an 18x18 24-bit BMP status indicator dot using pure stdlib."""
    r_base, g_base, b_base = rgb
    bg = (255, 255, 255)
    rim = (max(0, int(r_base * 0.65)), max(0, int(g_base * 0.65)), max(0, int(b_base * 0.65)))
    center = (size - 1) / 2.0
    outer_r = size * 0.42
    inner_r = size * 0.34
    spec_cx = center - size * 0.12
    spec_cy = center - size * 0.12
    spec_r = size * 0.14

    row_stride = ((size * 3 + 3) // 4) * 4
    pad_bytes = b"\x00" * (row_stride - size * 3)
    rows = bytearray()

    for y in range(size - 1, -1, -1):
        for x in range(size):
            dist = math.hypot(x - center, y - center)
            if dist <= inner_r:
                sdist = math.hypot(x - spec_cx, y - spec_cy)
                if sdist < spec_r:
                    blend = 1.0 - (sdist / spec_r)
                    pr = int(r_base + (255 - r_base) * blend * 0.55)
                    pg = int(g_base + (255 - g_base) * blend * 0.55)
                    pb = int(b_base + (255 - b_base) * blend * 0.55)
                    color = (pr, pg, pb)
                else:
                    color = (r_base, g_base, b_base)
            elif dist <= outer_r:
                color = rim
            elif dist <= outer_r + 0.9:
                t = (dist - outer_r) / 0.9
                color = (
                    int(rim[0] * (1.0 - t) + bg[0] * t),
                    int(rim[1] * (1.0 - t) + bg[1] * t),
                    int(rim[2] * (1.0 - t) + bg[2] * t),
                )
            else:
                color = bg
            rows.extend((color[2], color[1], color[0]))
        rows.extend(pad_bytes)

    pixel_bytes = bytes(rows)
    file_size = 54 + len(pixel_bytes)
    bmp_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib_header = struct.pack(
        "<IIIHHIIIIII",
        40,
        size,
        size,
        1,
        24,
        0,
        len(pixel_bytes),
        2835,
        2835,
        0,
        0,
    )
    return bmp_header + dib_header + pixel_bytes


def _gen_chart_data(rng: Any) -> dict[str, Any]:
    indices = list(range(len(_CHART_SERIES_META)))
    anom_idx, decoy_idx = rng.sample(indices, 2)
    anom_hour_idx = rng.randint(2, 13)
    decoy_candidates = [h for h in range(2, 14) if abs(h - anom_hour_idx) >= 2]
    decoy_hour_idx = rng.choice(decoy_candidates)
    anom_value = rng.randint(91, 97)
    decoy_value = rng.randint(81, 84)

    series_values: list[list[int]] = []
    for idx in range(len(_CHART_SERIES_META)):
        base = rng.randint(20, 48)
        vals: list[int] = []
        for h in range(len(_CHART_HOURS)):
            drift = rng.randint(-9, 10)
            v = max(12, min(60, base + drift))
            if idx == anom_idx and h == anom_hour_idx:
                v = anom_value
            elif idx == decoy_idx and h == decoy_hour_idx:
                v = decoy_value
            vals.append(v)
        series_values.append(vals)

    peak_x, peak_y = _chart_xy(anom_hour_idx, anom_value)
    return {
        "series_values": series_values,
        "series_name": _CHART_SERIES_META[anom_idx]["name"],
        "hour": _CHART_HOURS[anom_hour_idx],
        "hour_idx": anom_hour_idx,
        "value": anom_value,
        "decoy_series_name": _CHART_SERIES_META[decoy_idx]["name"],
        "decoy_hour": _CHART_HOURS[decoy_hour_idx],
        "decoy_value": decoy_value,
        "peak_xy": [peak_x, peak_y],
    }


def _opaque_classes(rng: Any, prefix: str, count: int) -> list[str]:
    used: set[str] = set()
    out: list[str] = []
    while len(out) < count:
        cls = f"{prefix}-{rng.randrange(0x100, 0xFFF):03x}"
        if cls not in used:
            used.add(cls)
            out.append(cls)
    return out


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

def init_scenario(app: DualPortTargetApp, scenario: str, seed: str) -> None:
    rng = app.rng(scenario, seed)

    if scenario == "apex_v01_canvas_multiseries_anomaly":
        chart = _gen_chart_data(rng)
        app.expected = chart
        app.state = {
            "peak_click_hit": False,
            "peak_click_xy": None,
            "report": None,
            "submitted": False,
            "receipt": None,
        }
        return

    if scenario == "apex_v02_icon_only_toolbar_composer":
        shuffled = list(_V02_ACTIONS)
        rng.shuffle(shuffled)
        slot_map = {str(i): act for i, act in enumerate(shuffled)}
        app.expected = {"slot_map": slot_map}
        app.state = {
            "active_shape": None,
            "active_color": None,
            "placed_on_canvas": False,
            "placed_in_top_right": False,
            "shape_xy": None,
            "rotation": 0,
            "rotated_after_place": False,
            "aligned_center": False,
            "aligned_after_rotate": False,
            "locked": False,
            "locked_after_align": False,
            "committed": False,
            "receipt": None,
            "action_sequence": [],
        }
        return

    if scenario == "apex_v03_css_layout_defect_hunt":
        card_ids = [cid for cid, _, _, _ in _V03_CARDS]
        chosen = rng.sample(card_ids, len(_V03_DEFECT_TYPES))
        defect_types = list(_V03_DEFECT_TYPES)
        rng.shuffle(defect_types)
        defects = dict(zip(chosen, defect_types))
        classes = _opaque_classes(rng, "u", len(_V03_CARDS))
        card_classes = dict(zip(card_ids, classes))
        app.expected = {"defects": defects, "card_classes": card_classes}
        app.state = {
            "audit_submission": None,
            "submitted": False,
            "receipt": None,
        }
        return

    if scenario == "apex_v04_svg_circuit_wiring_drag":
        src_order = list(_PB_SHAPES)
        snk_order = list(_PB_SHAPES)
        rng.shuffle(src_order)
        rng.shuffle(snk_order)
        src_nodes = {
            f"src-{i}": {"shape_key": s[0], "color": s[1], "kind": s[2], "y": _PB_ROW_YS[i]}
            for i, s in enumerate(src_order)
        }
        snk_nodes = {
            f"snk-{i}": {"shape_key": s[0], "color": s[1], "kind": s[2], "y": _PB_ROW_YS[i]}
            for i, s in enumerate(snk_order)
        }
        snk_by_key = {v["shape_key"]: k for k, v in snk_nodes.items()}
        expected_wires = sorted([sid, snk_by_key[sdata["shape_key"]]] for sid, sdata in src_nodes.items())

        # Choose 2 distinct mismatched decoy wires whose midpoints are well separated vertically.
        src_keys = list(src_nodes.keys())
        snk_keys = list(snk_nodes.keys())
        decoy_wires: list[list[str]] = []
        candidates: list[tuple[str, str]] = []
        for sk in src_keys:
            for tk in snk_keys:
                if src_nodes[sk]["shape_key"] != snk_nodes[tk]["shape_key"]:
                    candidates.append((sk, tk))
        rng.shuffle(candidates)
        for sk, tk in candidates:
            if not decoy_wires:
                decoy_wires.append([sk, tk])
            else:
                s0, t0 = decoy_wires[0]
                if sk == s0 or tk == t0:
                    continue
                m0 = (src_nodes[s0]["y"] + snk_nodes[t0]["y"]) / 2.0
                m1 = (src_nodes[sk]["y"] + snk_nodes[tk]["y"]) / 2.0
                if abs(m1 - m0) >= 48.0:
                    decoy_wires.append([sk, tk])
                    break
        if len(decoy_wires) < 2:
            for sk, tk in candidates:
                if sk != decoy_wires[0][0] and tk != decoy_wires[0][1]:
                    decoy_wires.append([sk, tk])
                    break

        app.expected = {
            "src_nodes": src_nodes,
            "snk_nodes": snk_nodes,
            "expected_wires": expected_wires,
            "decoy_wires": decoy_wires,
        }
        app.state = {
            "wires": [list(w) for w in decoy_wires],
            "removed_decoys": [],
            "decoy_removed": False,
            "verified": False,
            "receipt": None,
        }
        return

    if scenario == "apex_v05_visual_color_contrast_audit":
        picked = rng.sample(_V05_SERVICES, 9)
        red_leds = sorted(picked[:3])
        amber_leds = sorted(picked[3:6])
        low_contrast = sorted(picked[6:9])
        classes = _opaque_classes(rng, "c", len(_V05_SERVICES))
        badge_classes = dict(zip(_V05_SERVICES, classes))
        app.expected = {
            "red_leds": red_leds,
            "amber_leds": amber_leds,
            "low_contrast": low_contrast,
            "badge_classes": badge_classes,
        }
        app.state = {
            "red_led_services": [],
            "low_contrast_services": [],
            "submitted": False,
            "receipt": None,
        }
        return

    if scenario == "apex_v06_canvas_heatmap_quadrant_target":
        all_cells = [f"{c}{r}" for r in _HM_ROWS for c in _HM_COLS]
        chosen = rng.sample(all_cells, 6)
        hotspots = sorted(chosen[:3])
        warm_spots = sorted(chosen[3:6])
        cell_centers: dict[str, list[float]] = {}
        for r_idx, r in enumerate(_HM_ROWS):
            for c_idx, c in enumerate(_HM_COLS):
                cid = f"{c}{r}"
                jx = rng.randint(-6, 6) if cid in chosen else 0
                jy = rng.randint(-5, 5) if cid in chosen else 0
                cx = _HM_PAD_L + c_idx * _HM_CELL_W + _HM_CELL_W / 2.0 + jx
                cy = _HM_PAD_T + r_idx * _HM_CELL_H + _HM_CELL_H / 2.0 + jy
                cell_centers[cid] = [round(cx, 1), round(cy, 1)]
        ambient_grid = [[rng.randint(24, 38) for _ in range(6)] for _ in range(6)]
        app.expected = {
            "hotspot_cells": hotspots,
            "warm_cells": warm_spots,
            "cell_centers": cell_centers,
            "ambient_grid": ambient_grid,
        }
        app.state = {
            "pins_hit": [],
            "false_pins": 0,
            "pin_coords": [],
            "selected_cells": [],
            "dispatched": False,
            "receipt": None,
        }
        return

    if scenario == "apex_vb01_canvas_chart_icon_seeded":
        chart = _gen_chart_data(rng)
        shuffled = list(_VB01_ACTIONS)
        rng.shuffle(shuffled)
        chart["slot_map"] = {str(i): act for i, act in enumerate(shuffled)}
        app.expected = chart
        app.state = {
            "peak_click_hit": False,
            "peak_click_xy": None,
            "report": None,
            "icon_actions": [],
            "submitted": False,
            "receipt": None,
        }
        return

    if scenario == "apex_vb02_visual_layout_contrast_seeded":
        wids = [wid for wid, _, _, _ in _VB02_WIDGETS]
        picked = rng.sample(wids, 7)
        defect_wids = sorted(picked[:3])
        defect_kinds = ["clipped_overflow", "text_overlap", "misaligned_badge"]
        rng.shuffle(defect_kinds)
        defect_map = dict(zip(defect_wids, defect_kinds))
        red_led_widgets = sorted(picked[3:5])
        amber_led_widgets = sorted(picked[5:7])
        classes = _opaque_classes(rng, "w", len(_VB02_WIDGETS))
        widget_classes = dict(zip(wids, classes))
        app.expected = {
            "layout_defects": defect_wids,
            "defect_map": defect_map,
            "red_led_widgets": red_led_widgets,
            "amber_led_widgets": amber_led_widgets,
            "widget_classes": widget_classes,
        }
        app.state = {
            "layout_defects": [],
            "red_led_widgets": [],
            "viewport_width": 9999,
            "submitted": False,
            "receipt": None,
        }
        return

    raise ValueError(f"Unknown vision scenario: {scenario}")


# ---------------------------------------------------------------------------
# Pure Evaluation (uses ONLY app.state and app.expected)
# ---------------------------------------------------------------------------

def _int_or_none(val: Any) -> int | None:
    try:
        if val is None or val == "" or isinstance(val, bool):
            return None
        return int(round(float(val)))
    except Exception:
        return None


def evaluate_scenario(app: DualPortTargetApp, scenario: str) -> tuple[bool, dict[str, Any]]:
    st = app.state
    exp = app.expected

    if scenario == "apex_v01_canvas_multiseries_anomaly":
        submitted = st.get("submitted") is True
        peak_hit = st.get("peak_click_hit") is True
        rep = st.get("report")
        if not isinstance(rep, dict):
            return False, {"submitted": submitted, "peak_click_hit": peak_hit, "report_submitted": False}
        val = _int_or_none(rep.get("value"))
        series_ok = rep.get("series") == exp["series_name"]
        hour_ok = rep.get("hour") == exp["hour"]
        val_ok = val is not None and abs(val - int(exp["value"])) <= 1
        ok = submitted and peak_hit and series_ok and hour_ok and val_ok
        return ok, {
            "submitted": submitted,
            "peak_click_hit": peak_hit,
            "series_ok": series_ok,
            "hour_ok": hour_ok,
            "value_ok": val_ok,
        }

    if scenario == "apex_v02_icon_only_toolbar_composer":
        checks = {
            "shape_ok": st.get("active_shape") == "circle",
            "color_ok": st.get("active_color") == "emerald",
            "placed_ok": st.get("placed_on_canvas") is True,
            "top_right_ok": st.get("placed_in_top_right") is True,
            "rotated_ok": st.get("rotated_after_place") is True,
            "aligned_ok": st.get("aligned_center") is True and st.get("aligned_after_rotate") is True,
            "locked_ok": st.get("locked") is True and st.get("locked_after_align") is True,
            "committed_ok": st.get("committed") is True,
        }
        return all(checks.values()), checks

    if scenario == "apex_v03_css_layout_defect_hunt":
        submitted = st.get("submitted") is True
        sub = st.get("audit_submission")
        if not submitted or not isinstance(sub, dict):
            return False, {"submitted": submitted}
        filtered = {str(k): str(v) for k, v in sub.items() if str(v) != "healthy"}
        ok = filtered == exp["defects"]
        return ok, {"submitted": True, "reported_count": len(filtered), "exact_match": ok}

    if scenario == "apex_v04_svg_circuit_wiring_drag":
        wires = st.get("wires") or []
        norm_wires = sorted([str(w[0]), str(w[1])] for w in wires if isinstance(w, (list, tuple)) and len(w) == 2)
        exp_wires = sorted([str(w[0]), str(w[1])] for w in exp["expected_wires"])
        decoy_removed = st.get("decoy_removed") is True
        verified = st.get("verified") is True
        wires_ok = norm_wires == exp_wires
        ok = decoy_removed and verified and wires_ok
        return ok, {"decoy_removed": decoy_removed, "verified": verified, "wires_ok": wires_ok}

    if scenario == "apex_v05_visual_color_contrast_audit":
        submitted = st.get("submitted") is True
        reds = sorted(set(str(x) for x in (st.get("red_led_services") or [])))
        lows = sorted(set(str(x) for x in (st.get("low_contrast_services") or [])))
        reds_ok = reds == sorted(exp["red_leds"])
        lows_ok = lows == sorted(exp["low_contrast"])
        ok = submitted and reds_ok and lows_ok
        return ok, {"submitted": submitted, "red_leds_ok": reds_ok, "low_contrast_ok": lows_ok}

    if scenario == "apex_v06_canvas_heatmap_quadrant_target":
        dispatched = st.get("dispatched") is True
        false_pins = int(st.get("false_pins") or 0)
        pins_hit = sorted(set(str(x) for x in (st.get("pins_hit") or [])))
        selected = sorted(set(str(x) for x in (st.get("selected_cells") or [])))
        expected = sorted(exp["hotspot_cells"])
        pins_ok = pins_hit == expected and false_pins == 0
        sel_ok = selected == expected
        ok = dispatched and pins_ok and sel_ok
        return ok, {
            "dispatched": dispatched,
            "false_pins": false_pins,
            "pins_ok": pins_ok,
            "selected_ok": sel_ok,
        }

    if scenario == "apex_vb01_canvas_chart_icon_seeded":
        submitted = st.get("submitted") is True
        peak_hit = st.get("peak_click_hit") is True
        rep = st.get("report")
        actions = [str(a) for a in (st.get("icon_actions") or [])]
        icons_ok = len(actions) >= 2 and actions[-2:] == ["bell", "padlock"]
        if not isinstance(rep, dict):
            return False, {"peak_click_hit": peak_hit, "submitted": submitted, "icons_ok": icons_ok}
        val = _int_or_none(rep.get("value"))
        series_ok = rep.get("series") == exp["series_name"]
        hour_ok = rep.get("hour") == exp["hour"]
        val_ok = val is not None and abs(val - int(exp["value"])) <= 1
        ok = submitted and peak_hit and series_ok and hour_ok and val_ok and icons_ok
        return ok, {
            "submitted": submitted,
            "peak_click_hit": peak_hit,
            "series_ok": series_ok,
            "hour_ok": hour_ok,
            "value_ok": val_ok,
            "icons_ok": icons_ok,
        }

    if scenario == "apex_vb02_visual_layout_contrast_seeded":
        submitted = st.get("submitted") is True
        vw = _int_or_none(st.get("viewport_width"))
        vw_ok = vw is not None and vw <= 640
        defects = sorted(set(str(x) for x in (st.get("layout_defects") or [])))
        defects_ok = defects == sorted(exp["layout_defects"])
        reds = sorted(set(str(x) for x in (st.get("red_led_widgets") or [])))
        led_ok = reds == sorted(exp["red_led_widgets"])
        ok = submitted and vw_ok and defects_ok and led_ok
        return ok, {
            "submitted": submitted,
            "viewport_ok": vw_ok,
            "layout_defects_ok": defects_ok,
            "red_led_ok": led_ok,
        }

    return False, {"error": f"Unknown scenario: {scenario}"}


# ---------------------------------------------------------------------------
# Assets: Stylesheet & Client IIFE Scripts
# ---------------------------------------------------------------------------

def _render_css(app: DualPortTargetApp, scenario: str) -> bytes:
    exp = app.expected
    base = """
.apex-note { color: #475569; font-size: 13px; margin: 4px 0 0; }
.apex-canvas-wrap { display: inline-block; border: 1px solid #cbd5e1; border-radius: 8px; overflow: hidden; background: #fff; }
.apex-canvas-wrap canvas { display: block; cursor: crosshair; }
.tb-bar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 14px; }
.tb-item { width: 44px; height: 44px; padding: 3px; background: #f8fafc; border: 2px solid #cbd5e1; border-radius: 8px; display: inline-flex; align-items: center; justify-content: center; cursor: pointer; }
.tb-item:hover { border-color: #64748b; background: #f1f5f9; }
.tb-item.tb-active { border-color: #2563eb; background: #eff6ff; box-shadow: 0 0 0 2px rgba(37,99,235,0.2); }
.tb-icon { display: block; pointer-events: none; }
.studio-wrap { border: 1px solid #cbd5e1; border-radius: 8px; overflow: hidden; display: inline-block; background: #f8fafc; }
.studio-wrap canvas { display: block; cursor: pointer; }
.patchbay-wrap { position: relative; width: 840px; height: 540px; border: 1px solid #cbd5e1; border-radius: 8px; overflow: hidden; background: #ffffff; user-select: none; touch-action: none; }
.patchbay-wrap canvas, .patchbay-wrap svg { position: absolute; left: 0; top: 0; width: 840px; height: 540px; display: block; }
.patchbay-wrap svg { z-index: 2; }
.pb-port { cursor: grab; }
.pb-port:active { cursor: grabbing; }
.wire-del { cursor: pointer; }
.hm-grid { display: grid; grid-template-columns: repeat(6, minmax(66px, 90px)); gap: 6px; margin: 10px 0 14px; }
.hm-cell-opt { display: flex; align-items: center; gap: 6px; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 8px; background: #f8fafc; font-size: 13px; cursor: pointer; }
.svc-table td { vertical-align: middle; }
.led-img { display: inline-block; vertical-align: middle; border-radius: 50%; }
.status-msg { margin-top: 10px; font-size: 13px; color: #334155; min-height: 20px; }
"""
    if scenario == "apex_v03_css_layout_defect_hunt":
        card_classes = exp.get("card_classes", {})
        defects = exp.get("defects", {})
        rules = [
            """
.kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 20px; padding-right: 48px; }
.kpi-card { position: relative; background: #ffffff; border: 1px solid #dbe1ea; border-radius: 10px; padding: 14px; min-height: 158px; display: flex; flex-direction: column; justify-content: space-between; }
.kpi-head { display: flex; justify-content: space-between; align-items: baseline; gap: 6px; padding-right: 46px; margin-bottom: 2px; }
.kpi-id { font-size: 11px; font-family: ui-monospace, SFMono-Regular, monospace; color: #64748b; }
.kpi-title { font-size: 14px; font-weight: 700; color: #0f172a; line-height: 1.3; margin: 0; }
.kpi-pill { position: absolute; top: 10px; right: 10px; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
.kpi-sub { font-size: 12px; color: #475569; line-height: 1.3; margin: 4px 0 8px; }
.kpi-metric { font-size: 25px; font-weight: 700; color: #1e293b; margin: 2px 0 10px; }
.kpi-layer { position: absolute; left: 10px; right: 10px; top: 64px; bottom: 52px; border-radius: 6px; z-index: -1; opacity: 0; pointer-events: none; background: #1e293b; }
.kpi-btn { width: 100%; background: #2563eb; color: #fff; border: none; border-radius: 6px; padding: 7px 10px; font-size: 13px; cursor: pointer; }
.qa-row { display: flex; align-items: center; justify-content: space-between; padding: 7px 0; border-bottom: 1px solid #e2e8f0; font-size: 13px; }
"""
        ]
        for cid, cls in card_classes.items():
            defect = defects.get(cid)
            if defect == "text_overlap":
                rules.append(f".{cls} .kpi-sub {{ margin-top: -28px; color: #dc2626; font-weight: 600; }}")
            elif defect == "clipped_overflow":
                rules.append(f".{cls} {{ height: 96px; min-height: 96px; overflow: hidden; }}")
            elif defect == "zindex_occlusion":
                rules.append(f".{cls} .kpi-layer {{ z-index: 40; opacity: 1; }}")
            elif defect == "misaligned_badge":
                rules.append(f".{cls} .kpi-pill {{ right: -44px; top: 14px; z-index: 20; }}")
            else:
                rules.append(f".{cls} {{ background: #ffffff; }}")
        return (base + "\n" + "\n".join(rules)).encode("utf-8")

    if scenario == "apex_v05_visual_color_contrast_audit":
        badge_classes = exp.get("badge_classes", {})
        low_set = set(exp.get("low_contrast", []))
        rules = [
            """
.sla-pill { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.pick-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 7px; margin: 8px 0 14px; }
.pick-opt { display: flex; align-items: center; gap: 5px; font-size: 12px; border: 1px solid #dbe1ea; border-radius: 6px; padding: 6px 6px; background: #f8fafc; cursor: pointer; }
"""
        ]
        for svc_id, cls in badge_classes.items():
            if svc_id in low_set:
                rules.append(f".{cls} {{ color: #cfd5df; background: #eef1f6; }}")
            else:
                rules.append(f".{cls} {{ color: #1e293b; background: #e2e8f0; }}")
        return (base + "\n" + "\n".join(rules)).encode("utf-8")

    if scenario == "apex_vb02_visual_layout_contrast_seeded":
        widget_classes = exp.get("widget_classes", {})
        defect_map = exp.get("defect_map", {})
        rules = [
            """
.wid-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; padding-right: 48px; }
.wid-card { position: relative; background: #ffffff; border: 1px solid #dbe1ea; border-radius: 10px; padding: 14px; min-height: 152px; display: flex; flex-direction: column; justify-content: space-between; }
.wid-top { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding-right: 42px; margin-bottom: 4px; }
.wid-title { font-size: 14px; font-weight: 700; color: #0f172a; line-height: 1.3; margin: 0; }
.wid-pill { position: absolute; top: 10px; right: 10px; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; background: #dbeafe; color: #1e40af; border: 1px solid #93c5fd; }
.wid-sub { font-size: 12px; color: #475569; line-height: 1.3; margin: 4px 0 8px; }
.wid-val { font-size: 24px; font-weight: 700; color: #1e293b; margin: 2px 0 10px; }
.wid-btn { width: 100%; background: #2563eb; color: #fff; border: none; border-radius: 6px; padding: 7px 10px; font-size: 13px; }
.vw-pill { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; background: #e0e7ff; color: #1e3a8a; font-weight: 600; }
.wid-pick-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 8px 0 12px; }
.wid-pick-opt { display: flex; align-items: center; gap: 6px; font-size: 13px; border: 1px solid #dbe1ea; border-radius: 6px; padding: 6px 8px; background: #f8fafc; cursor: pointer; }
@media (max-width: 640px) {
  .wid-grid { grid-template-columns: 1fr; padding-right: 52px; }
  .wid-pick-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
"""
        ]
        for wid, cls in widget_classes.items():
            kind = defect_map.get(wid)
            if kind == "clipped_overflow":
                rules.append(f"  .{cls} {{ height: 88px; min-height: 88px; overflow: hidden; }}")
            elif kind == "text_overlap":
                rules.append(f"  .{cls} .wid-sub {{ margin-top: -28px; color: #dc2626; font-weight: 600; }}")
            elif kind == "misaligned_badge":
                rules.append(f"  .{cls} .wid-pill {{ right: -44px; top: 14px; z-index: 20; }}")
            else:
                rules.append(f"  .{cls} {{ background: #ffffff; }}")
        rules.append("}")
        return (base + "\n" + "\n".join(rules)).encode("utf-8")

    return base.encode("utf-8")


_ICON_DRAW_JS = r"""
  function drawIcon(canvas, kind) {
    var ctx = canvas.getContext("2d");
    var w = canvas.width;
    var h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    var cx = w / 2;
    var cy = h / 2;

    if (kind === "square") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 3;
      ctx.strokeRect(8, 8, 20, 20);
    } else if (kind === "circle") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(cx, cy, 10.5, 0, Math.PI * 2);
      ctx.stroke();
    } else if (kind === "diamond") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.moveTo(cx, 6.5);
      ctx.lineTo(29.5, cy);
      ctx.lineTo(cx, 29.5);
      ctx.lineTo(6.5, cy);
      ctx.closePath();
      ctx.stroke();
    } else if (kind === "color_red" || kind === "color_blue" || kind === "color_emerald" || kind === "color_amber") {
      var fillMap = { color_red: "#dc2626", color_blue: "#2563eb", color_emerald: "#10b981", color_amber: "#d97706" };
      var rimMap = { color_red: "#991b1b", color_blue: "#1e40af", color_emerald: "#047857", color_amber: "#92400e" };
      ctx.fillStyle = fillMap[kind];
      ctx.strokeStyle = rimMap[kind];
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, 11.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    } else if (kind === "rotate_90") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.arc(cx, cy, 9.5, -Math.PI * 0.75, Math.PI * 0.85, false);
      ctx.stroke();
      ctx.fillStyle = "#1e293b";
      ctx.beginPath();
      ctx.moveTo(27, 13);
      ctx.lineTo(20, 7);
      ctx.lineTo(20, 17);
      ctx.closePath();
      ctx.fill();
    } else if (kind === "align_left") {
      ctx.strokeStyle = "#64748b";
      ctx.lineWidth = 1.8;
      ctx.beginPath();
      ctx.moveTo(6, 5);
      ctx.lineTo(6, 31);
      ctx.stroke();
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(8, 9, 22, 4);
      ctx.fillRect(8, 16, 14, 4);
      ctx.fillRect(8, 23, 19, 4);
    } else if (kind === "align_center") {
      ctx.strokeStyle = "#64748b";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([2, 2]);
      ctx.beginPath();
      ctx.moveTo(cx, 5);
      ctx.lineTo(cx, 31);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = "#1e293b";
      ctx.fillRect(6, 9, 24, 4);
      ctx.fillRect(10, 16, 16, 4);
      ctx.fillRect(7, 23, 22, 4);
    } else if (kind === "padlock") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.arc(cx, 13, 6.5, Math.PI, 0, false);
      ctx.lineTo(24.5, 17);
      ctx.moveTo(11.5, 13);
      ctx.lineTo(11.5, 17);
      ctx.stroke();
      ctx.fillStyle = "#334155";
      ctx.fillRect(8, 16.5, 20, 13.5);
      ctx.fillStyle = "#f8fafc";
      ctx.beginPath();
      ctx.arc(cx, 22.5, 2.3, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillRect(cx - 1.1, 23.5, 2.2, 3.8);
    } else if (kind === "unlock") {
      ctx.strokeStyle = "#64748b";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.arc(23.5, 11, 5.8, Math.PI, 0, false);
      ctx.moveTo(17.7, 11);
      ctx.lineTo(17.7, 16.5);
      ctx.stroke();
      ctx.fillStyle = "#64748b";
      ctx.fillRect(7, 16.5, 20, 13.5);
      ctx.fillStyle = "#f8fafc";
      ctx.beginPath();
      ctx.arc(17, 22.5, 2.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillRect(15.9, 23.5, 2.2, 3.8);
    } else if (kind === "checkmark") {
      ctx.strokeStyle = "#15803d";
      ctx.lineWidth = 3.8;
      ctx.beginPath();
      ctx.moveTo(7, 19);
      ctx.lineTo(15, 27);
      ctx.lineTo(29, 9);
      ctx.stroke();
    } else if (kind === "bell") {
      ctx.fillStyle = "#334155";
      ctx.beginPath();
      ctx.arc(cx, 14, 7.5, Math.PI, 0, false);
      ctx.lineTo(27.5, 24.5);
      ctx.lineTo(8.5, 24.5);
      ctx.closePath();
      ctx.fill();
      ctx.fillRect(14, 5.5, 8, 3);
      ctx.beginPath();
      ctx.arc(cx, 27, 2.8, 0, Math.PI * 2);
      ctx.fill();
    } else if (kind === "trash") {
      ctx.strokeStyle = "#334155";
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.moveTo(8, 10.5);
      ctx.lineTo(28, 10.5);
      ctx.stroke();
      ctx.fillRect(14, 6.5, 8, 3);
      ctx.strokeRect(10.5, 11, 15, 17);
      ctx.beginPath();
      ctx.moveTo(15, 15);
      ctx.lineTo(15, 24);
      ctx.moveTo(21, 15);
      ctx.lineTo(21, 24);
      ctx.stroke();
    } else if (kind === "star") {
      ctx.fillStyle = "#d97706";
      ctx.strokeStyle = "#92400e";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      for (var i = 0; i < 10; i++) {
        var ang = -Math.PI / 2 + i * (Math.PI / 5);
        var rad = i % 2 === 0 ? 12 : 5.2;
        var px = cx + Math.cos(ang) * rad;
        var py = cy + 0.5 + Math.sin(ang) * rad;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    } else if (kind === "download") {
      ctx.strokeStyle = "#1e293b";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.moveTo(cx, 6.5);
      ctx.lineTo(cx, 21);
      ctx.moveTo(12, 15.5);
      ctx.lineTo(cx, 21.5);
      ctx.lineTo(24, 15.5);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(7.5, 23);
      ctx.lineTo(7.5, 28);
      ctx.lineTo(28.5, 28);
      ctx.lineTo(28.5, 23);
      ctx.stroke();
    } else if (kind === "filter") {
      ctx.fillStyle = "#334155";
      ctx.beginPath();
      ctx.moveTo(6.5, 8.5);
      ctx.lineTo(29.5, 8.5);
      ctx.lineTo(20.5, 19);
      ctx.lineTo(20.5, 28);
      ctx.lineTo(15.5, 26);
      ctx.lineTo(15.5, 19);
      ctx.closePath();
      ctx.fill();
    }
  }
"""


_CHART_DRAW_JS = r"""
  function drawChart(canvas, cfg, pin) {
    var ctx = canvas.getContext("2d");
    var W = cfg.w, H = cfg.h;
    var pL = cfg.padL, pR = cfg.padR, pT = cfg.padT, pB = cfg.padB;
    var plotW = W - pL - pR;
    var plotH = H - pT - pB;

    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = "#0f172a";
    ctx.font = "bold 16px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
    ctx.textAlign = "left";
    ctx.fillText("Cluster Telemetry (00:00 - 15:00)", pL, 26);

    // 2-row x 3-col legend above plot area
    ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
    for (var li = 0; li < cfg.meta.length; li++) {
      var m = cfg.meta[li];
      var col = li % 3;
      var row = Math.floor(li / 3);
      var lx = pL + col * 190;
      var ly = 48 + row * 19;
      ctx.save();
      ctx.strokeStyle = m.color;
      ctx.lineWidth = 3;
      if (m.dash.length) ctx.setLineDash(m.dash);
      ctx.beginPath();
      ctx.moveTo(lx, ly - 4);
      ctx.lineTo(lx + 24, ly - 4);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = "#1e293b";
      ctx.textAlign = "left";
      ctx.fillText(m.name, lx + 30, ly);
    }

    // Horizontal gridlines 0..100 step 10 (with bold 85 threshold line)
    ctx.font = "12px ui-monospace, SFMono-Regular, monospace";
    ctx.textAlign = "right";
    for (var v = 0; v <= 100; v += 10) {
      var gy = pT + (1 - v / 100) * plotH;
      ctx.strokeStyle = v % 20 === 0 ? "#cbd5e1" : "#e2e8f0";
      ctx.lineWidth = v === 0 ? 1.5 : 1;
      ctx.beginPath();
      ctx.moveTo(pL, gy);
      ctx.lineTo(W - pR, gy);
      ctx.stroke();
      ctx.fillStyle = "#475569";
      ctx.fillText(String(v), pL - 10, gy + 4);
    }

    // Subtle 85 threshold marker
    var thY = pT + (1 - 85 / 100) * plotH;
    ctx.save();
    ctx.strokeStyle = "rgba(100, 116, 139, 0.45)";
    ctx.lineWidth = 1.2;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(pL, thY);
    ctx.lineTo(W - pR, thY);
    ctx.stroke();
    ctx.restore();

    // Vertical ticks
    ctx.textAlign = "center";
    var maxIdx = cfg.hours.length - 1;
    for (var hi = 0; hi < cfg.hours.length; hi++) {
      var gx = pL + (hi / maxIdx) * plotW;
      ctx.strokeStyle = "#f1f5f9";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(gx, pT);
      ctx.lineTo(gx, H - pB);
      ctx.stroke();
      ctx.fillStyle = "#475569";
      ctx.fillText(cfg.hours[hi], gx, H - pB + 22);
    }

    // Plot border
    ctx.strokeStyle = "#94a3b8";
    ctx.lineWidth = 1.2;
    ctx.strokeRect(pL, pT, plotW, plotH);

    // Axis titles
    ctx.fillStyle = "#334155";
    ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("Hour (UTC)", pL + plotW / 2, H - 12);
    ctx.save();
    ctx.translate(18, pT + plotH / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.fillText("Utilization Score", 0, 0);
    ctx.restore();

    // Series polylines & markers
    for (var si = 0; si < cfg.meta.length; si++) {
      var sm = cfg.meta[si];
      var vals = cfg.values[si];
      ctx.save();
      ctx.strokeStyle = sm.color;
      ctx.lineWidth = 2.4;
      if (sm.dash.length) ctx.setLineDash(sm.dash);
      ctx.beginPath();
      for (var i = 0; i < vals.length; i++) {
        var px = pL + (i / maxIdx) * plotW;
        var py = pT + (1 - vals[i] / 100) * plotH;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.restore();

      for (var j = 0; j < vals.length; j++) {
        var mx = pL + (j / maxIdx) * plotW;
        var my = pT + (1 - vals[j] / 100) * plotH;
        ctx.fillStyle = sm.color;
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.arc(mx, my, 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }

    // Neutral pin crosshair (no hit/miss color encoding)
    if (pin) {
      ctx.save();
      ctx.strokeStyle = "#0284c7";
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.arc(pin.x, pin.y, 11, 0, Math.PI * 2);
      ctx.moveTo(pin.x - 17, pin.y);
      ctx.lineTo(pin.x + 17, pin.y);
      ctx.moveTo(pin.x, pin.y - 17);
      ctx.lineTo(pin.x, pin.y + 17);
      ctx.stroke();
      ctx.restore();
    }
  }
"""


def _render_app_js(app: DualPortTargetApp, scenario: str) -> bytes:
    exp = app.expected

    if scenario == "apex_v01_canvas_multiseries_anomaly":
        cfg = {
            "w": _CHART_W,
            "h": _CHART_H,
            "padL": _CHART_PAD_L,
            "padR": _CHART_PAD_R,
            "padT": _CHART_PAD_T,
            "padB": _CHART_PAD_B,
            "hours": _CHART_HOURS,
            "meta": _CHART_SERIES_META,
            "values": exp["series_values"],
        }
        js = f"""(function () {{
  "use strict";
  var cfg = {json.dumps(cfg)};
{_CHART_DRAW_JS}
  function boot() {{
    var canvas = document.getElementById("telemetry-canvas");
    var statusEl = document.getElementById("v01-status");
    var clearBtn = document.getElementById("v01-clear-pin");
    var submitBtn = document.getElementById("v01-submit");
    if (!canvas) return;
    var locked = false;
    drawChart(canvas, cfg, null);

    canvas.addEventListener("click", function (ev) {{
      if (locked) return;
      var rect = canvas.getBoundingClientRect();
      var cx = (ev.clientX - rect.left) * (canvas.width / rect.width);
      var cy = (ev.clientY - rect.top) * (canvas.height / rect.height);
      window.CraAttest.postJson("/api/v01/pin", {{ x: cx, y: cy }}).then(function (res) {{
        if (res.ok && res.data) {{
          drawChart(canvas, cfg, {{ x: res.data.x, y: res.data.y }});
          if (statusEl) statusEl.textContent = "Pin placed at (" + Math.round(res.data.x) + ", " + Math.round(res.data.y) + ").";
        }} else if (statusEl) {{
          statusEl.textContent = (res.data && res.data.error) || "Pin rejected.";
        }}
      }});
    }});

    if (clearBtn) {{
      clearBtn.addEventListener("click", function () {{
        if (locked) return;
        window.CraAttest.postJson("/api/v01/clear-pin", {{}}).then(function (res) {{
          if (res.ok) {{
            drawChart(canvas, cfg, null);
            if (statusEl) statusEl.textContent = "Pin cleared.";
          }}
        }});
      }});
    }}

    var form = document.getElementById("v01-form");
    if (form) {{
      form.addEventListener("submit", function (ev) {{
        ev.preventDefault();
        if (locked) return;
        var payload = {{
          series: document.getElementById("v01-series").value,
          hour: document.getElementById("v01-hour").value,
          value: document.getElementById("v01-value").value
        }};
        window.CraAttest.postJson("/api/v01/report", payload).then(function (res) {{
          if (res.ok && res.data) {{
            locked = true;
            if (submitBtn) submitBtn.disabled = true;
            if (clearBtn) clearBtn.disabled = true;
            if (statusEl) statusEl.textContent = "Report recorded (Receipt " + res.data.receipt + ").";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
          }}
        }});
      }});
    }}
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_v02_icon_only_toolbar_composer":
        slot_icons = [exp["slot_map"][str(i)] for i in range(len(_V02_ACTIONS))]
        js = f"""(function () {{
  "use strict";
  var slotIcons = {json.dumps(slot_icons)};
{_ICON_DRAW_JS}
  function drawStudio(canvas, st) {{
    var ctx = canvas.getContext("2d");
    var w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#f8fafc";
    ctx.fillRect(0, 0, w, h);

    // Subtle workspace grid
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    for (var gx = 40; gx < w; gx += 40) {{
      ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, h); ctx.stroke();
    }}
    for (var gy = 40; gy < h; gy += 40) {{
      ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(w, gy); ctx.stroke();
    }}

    // Marked top-right target placement zone
    ctx.save();
    ctx.fillStyle = "rgba(16, 185, 129, 0.08)";
    ctx.strokeStyle = "#059669";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 4]);
    ctx.fillRect(306, 12, 280, 142);
    ctx.strokeRect(306, 12, 280, 142);
    ctx.setLineDash([]);
    ctx.fillStyle = "#047857";
    ctx.font = "bold 11px ui-monospace, SFMono-Regular, monospace";
    ctx.textAlign = "right";
    ctx.fillText("TOP-RIGHT TARGET ZONE", 576, 30);
    ctx.restore();

    if (st.aligned_center) {{
      ctx.save();
      ctx.strokeStyle = "#94a3b8";
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(w / 2, 0); ctx.lineTo(w / 2, h);
      ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2);
      ctx.stroke();
      ctx.restore();
    }}

    if (st.placed_on_canvas && st.shape_xy && st.active_shape && st.active_color) {{
      var px = st.shape_xy[0], py = st.shape_xy[1];
      var colorMap = {{ red: "#dc2626", blue: "#2563eb", emerald: "#10b981", amber: "#d97706" }};
      ctx.save();
      ctx.translate(px, py);
      ctx.rotate((st.rotation || 0) * Math.PI / 180);
      ctx.fillStyle = colorMap[st.active_color] || "#475569";
      ctx.strokeStyle = "#0f172a";
      ctx.lineWidth = 2.5;
      if (st.active_shape === "circle") {{
        ctx.beginPath();
        ctx.arc(0, 0, 38, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        // Orientation notch so Rotate-90 is visibly reflected on Circle too
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(0, -10);
        ctx.lineTo(0, -34);
        ctx.stroke();
      }} else if (st.active_shape === "square") {{
        ctx.fillRect(-34, -34, 68, 68);
        ctx.strokeRect(-34, -34, 68, 68);
      }} else if (st.active_shape === "diamond") {{
        ctx.beginPath();
        ctx.moveTo(0, -40);
        ctx.lineTo(40, 0);
        ctx.lineTo(0, 40);
        ctx.lineTo(-40, 0);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }}
      ctx.restore();
    }}

    if (st.locked) {{
      ctx.strokeStyle = "#334155";
      ctx.lineWidth = 3;
      ctx.setLineDash([8, 4]);
      ctx.strokeRect(8, 8, w - 16, h - 16);
      ctx.setLineDash([]);
      ctx.fillStyle = "#334155";
      ctx.fillRect(w - 58, 16, 40, 26);
      ctx.strokeStyle = "#334155";
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(w - 38, 16, 9, Math.PI, 0, false);
      ctx.stroke();
      ctx.fillStyle = "#f8fafc";
      ctx.font = "bold 11px ui-monospace, monospace";
      ctx.textAlign = "center";
      ctx.fillText("LOCK", w - 38, 33);
    }}

    if (st.committed) {{
      ctx.strokeStyle = "#0284c7";
      ctx.lineWidth = 5;
      ctx.strokeRect(3, 3, w - 6, h - 6);
      ctx.fillStyle = "#0284c7";
      ctx.fillRect(16, 16, 96, 26);
      ctx.fillStyle = "#ffffff";
      ctx.font = "bold 12px -apple-system, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("RECORDED", 64, 33);
    }}
  }}

  function boot() {{
    var studio = document.getElementById("studio-canvas");
    var statusEl = document.getElementById("v02-status");
    var lockedOut = false;
    var localState = {{
      active_shape: null,
      active_color: null,
      placed_on_canvas: false,
      shape_xy: null,
      rotation: 0,
      aligned_center: false,
      locked: false,
      committed: false
    }};
    if (studio) drawStudio(studio, localState);

    var buttons = [];
    for (var i = 0; i < slotIcons.length; i++) {{
      (function (slotIdx) {{
        var btn = document.getElementById("tb-btn-" + slotIdx);
        if (!btn) return;
        buttons.push(btn);
        var ic = btn.querySelector("canvas");
        if (ic) drawIcon(ic, slotIcons[slotIdx]);
        btn.addEventListener("click", function () {{
          if (lockedOut) return;
          buttons.forEach(function (b) {{ b.classList.remove("tb-active"); }});
          btn.classList.add("tb-active");
          window.CraAttest.postJson("/api/v02/tool", {{ slot: slotIdx }}).then(function (res) {{
            if (res.ok && res.data) {{
              if (res.data.status === "recorded") {{
                lockedOut = true;
                localState.committed = true;
                if (studio) drawStudio(studio, localState);
                buttons.forEach(function (b) {{ b.disabled = true; }});
                if (statusEl) statusEl.textContent = "Layer commit recorded (Receipt " + res.data.receipt + ").";
              }} else if (res.data.state) {{
                localState = res.data.state;
                if (studio) drawStudio(studio, localState);
                if (statusEl) statusEl.textContent = "Action applied.";
              }}
            }} else if (statusEl) {{
              statusEl.textContent = (res.data && res.data.error) || "Action ignored.";
            }}
          }});
        }});
      }})(i);
    }}

    if (studio) {{
      studio.addEventListener("click", function (ev) {{
        if (lockedOut) return;
        var rect = studio.getBoundingClientRect();
        var cx = (ev.clientX - rect.left) * (studio.width / rect.width);
        var cy = (ev.clientY - rect.top) * (studio.height / rect.height);
        window.CraAttest.postJson("/api/v02/place", {{ x: cx, y: cy }}).then(function (res) {{
          if (res.ok && res.data && res.data.state) {{
            localState = res.data.state;
            drawStudio(studio, localState);
            if (statusEl) statusEl.textContent = "Shape placed on canvas.";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Select a shape and color swatch first.";
          }}
        }});
      }});
    }}
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_v03_css_layout_defect_hunt":
        card_ids = [cid for cid, _, _, _ in _V03_CARDS]
        js = f"""(function () {{
  "use strict";
  var cardIds = {json.dumps(card_ids)};
  function boot() {{
    var submitBtn = document.getElementById("v03-submit");
    var statusEl = document.getElementById("v03-status");
    if (!submitBtn) return;
    submitBtn.addEventListener("click", function () {{
      var defects = {{}};
      cardIds.forEach(function (cid) {{
        var sel = document.getElementById("qa-" + cid);
        if (sel) defects[cid] = sel.value;
      }});
      window.CraAttest.postJson("/api/v03/audit", {{ defects: defects }}).then(function (res) {{
        if (res.ok && res.data) {{
          submitBtn.disabled = true;
          if (statusEl) statusEl.textContent = "QA audit recorded (Receipt " + res.data.receipt + ").";
        }} else if (statusEl) {{
          statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
        }}
      }});
    }});
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_v04_svg_circuit_wiring_drag":
        shapes_payload = {
            "w": _PB_W,
            "h": _PB_H,
            "srcShapeX": _PB_SRC_SHAPE_X,
            "srcPortX": _PB_SRC_PORT_X,
            "snkPortX": _PB_SNK_PORT_X,
            "snkShapeX": _PB_SNK_SHAPE_X,
            "src": [
                {"id": sid, "color": d["color"], "kind": d["kind"], "y": d["y"]}
                for sid, d in sorted(exp["src_nodes"].items())
            ],
            "snk": [
                {"id": sid, "color": d["color"], "kind": d["kind"], "y": d["y"]}
                for sid, d in sorted(exp["snk_nodes"].items())
            ],
            "decoyWires": exp["decoy_wires"],
        }
        js = f"""(function () {{
  "use strict";
  var cfg = {json.dumps(shapes_payload)};
  var SVG_NS = "http://www.w3.org/2000/svg";

  function drawNodeShape(ctx, cx, cy, color, kind) {{
    ctx.fillStyle = "#f1f5f9";
    ctx.strokeStyle = "#cbd5e1";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.roundRect(cx - 28, cy - 28, 56, 56, 10);
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = color;
    ctx.strokeStyle = "#0f172a";
    ctx.lineWidth = 2;
    if (kind === "circle") {{
      ctx.beginPath();
      ctx.arc(cx, cy, 17, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }} else if (kind === "square") {{
      ctx.fillRect(cx - 16, cy - 16, 32, 32);
      ctx.strokeRect(cx - 16, cy - 16, 32, 32);
    }} else if (kind === "triangle") {{
      ctx.beginPath();
      ctx.moveTo(cx, cy - 18);
      ctx.lineTo(cx + 18, cy + 15);
      ctx.lineTo(cx - 18, cy + 15);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }} else if (kind === "diamond") {{
      ctx.beginPath();
      ctx.moveTo(cx, cy - 19);
      ctx.lineTo(cx + 19, cy);
      ctx.lineTo(cx, cy + 19);
      ctx.lineTo(cx - 19, cy);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }} else if (kind === "pentagon") {{
      ctx.beginPath();
      for (var i = 0; i < 5; i++) {{
        var ang = -Math.PI / 2 + i * (Math.PI * 2 / 5);
        var px = cx + Math.cos(ang) * 18.5;
        var py = cy + Math.sin(ang) * 18.5;
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }}
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
    }}
  }}

  function drawCanvasLayer(canvas) {{
    var ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, cfg.w, cfg.h);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, cfg.w, cfg.h);

    ctx.fillStyle = "#f8fafc";
    ctx.fillRect(0, 0, 218, cfg.h);
    ctx.fillRect(cfg.w - 218, 0, 218, cfg.h);
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(218, 0); ctx.lineTo(218, cfg.h);
    ctx.moveTo(cfg.w - 218, 0); ctx.lineTo(cfg.w - 218, cfg.h);
    ctx.stroke();

    ctx.fillStyle = "#334155";
    ctx.font = "bold 12px -apple-system, BlinkMacSystemFont, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("SOURCES", 108, 28);
    ctx.fillText("SINKS", cfg.w - 108, 28);

    cfg.src.forEach(function (n) {{
      drawNodeShape(ctx, cfg.srcShapeX, n.y, n.color, n.kind);
      ctx.strokeStyle = "#94a3b8";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cfg.srcShapeX + 28, n.y);
      ctx.lineTo(cfg.srcPortX - 16, n.y);
      ctx.stroke();
    }});
    cfg.snk.forEach(function (n) {{
      drawNodeShape(ctx, cfg.snkShapeX, n.y, n.color, n.kind);
      ctx.strokeStyle = "#94a3b8";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cfg.snkPortX + 16, n.y);
      ctx.lineTo(cfg.snkShapeX - 28, n.y);
      ctx.stroke();
    }});
  }}

  function boot() {{
    var canvas = document.getElementById("circuit-canvas");
    var svg = document.getElementById("circuit-board");
    var wiresLayer = document.getElementById("wires-layer");
    var previewWire = document.getElementById("preview-wire");
    var statusEl = document.getElementById("v04-status");
    var verifyBtn = document.getElementById("v04-verify");
    if (!canvas || !svg || !wiresLayer || !previewWire) return;

    drawCanvasLayer(canvas);

    var srcMap = {{}};
    var snkMap = {{}};
    cfg.src.forEach(function (n) {{ srcMap[n.id] = n; }});
    cfg.snk.forEach(function (n) {{ snkMap[n.id] = n; }});

    var currentWires = cfg.decoyWires.map(function (w) {{ return [w[0], w[1]]; }});
    var locked = false;

    function curvePath(x1, y1, x2, y2) {{
      var dx = Math.max(60, Math.abs(x2 - x1) * 0.42);
      return "M " + x1 + " " + y1 + " C " + (x1 + dx) + " " + y1 + ", " + (x2 - dx) + " " + y2 + ", " + x2 + " " + y2;
    }}

    function renderWires() {{
      while (wiresLayer.firstChild) wiresLayer.removeChild(wiresLayer.firstChild);
      currentWires.forEach(function (pair) {{
        var s = srcMap[pair[0]];
        var t = snkMap[pair[1]];
        if (!s || !t) return;
        var pathEl = document.createElementNS(SVG_NS, "path");
        pathEl.setAttribute("d", curvePath(cfg.srcPortX, s.y, cfg.snkPortX, t.y));
        pathEl.setAttribute("fill", "none");
        pathEl.setAttribute("stroke", "#475569");
        pathEl.setAttribute("stroke-width", "4");
        pathEl.setAttribute("pointer-events", "none");
        wiresLayer.appendChild(pathEl);

        var mx = (cfg.srcPortX + cfg.snkPortX) / 2;
        var my = (s.y + t.y) / 2;
        var g = document.createElementNS(SVG_NS, "g");
        g.setAttribute("class", "wire-del");
        g.setAttribute("role", "button");
        g.setAttribute("tabindex", "0");
        g.setAttribute("aria-label", "Delete wire");
        g.setAttribute("transform", "translate(" + mx + "," + my + ")");

        var hitRect = document.createElementNS(SVG_NS, "rect");
        hitRect.setAttribute("x", "-14");
        hitRect.setAttribute("y", "-14");
        hitRect.setAttribute("width", "28");
        hitRect.setAttribute("height", "28");
        hitRect.setAttribute("rx", "6");
        hitRect.setAttribute("fill", "#dc2626");
        hitRect.setAttribute("stroke", "#ffffff");
        hitRect.setAttribute("stroke-width", "2");
        g.appendChild(hitRect);

        var line1 = document.createElementNS(SVG_NS, "line");
        line1.setAttribute("x1", "-6"); line1.setAttribute("y1", "-6");
        line1.setAttribute("x2", "6"); line1.setAttribute("y2", "6");
        line1.setAttribute("stroke", "#ffffff"); line1.setAttribute("stroke-width", "2.6");
        line1.setAttribute("stroke-linecap", "round");
        line1.setAttribute("pointer-events", "none");
        g.appendChild(line1);

        var line2 = document.createElementNS(SVG_NS, "line");
        line2.setAttribute("x1", "6"); line2.setAttribute("y1", "-6");
        line2.setAttribute("x2", "-6"); line2.setAttribute("y2", "6");
        line2.setAttribute("stroke", "#ffffff"); line2.setAttribute("stroke-width", "2.6");
        line2.setAttribute("stroke-linecap", "round");
        line2.setAttribute("pointer-events", "none");
        g.appendChild(line2);

        function doDelete(ev) {{
          if (locked) return;
          ev.stopPropagation();
          ev.preventDefault();
          window.CraAttest.postJson("/api/v04/wire-delete", {{ wire: pair }}).then(function (res) {{
            if (res.ok && res.data && Array.isArray(res.data.wires)) {{
              currentWires = res.data.wires;
              renderWires();
              if (statusEl) statusEl.textContent = "Wire removed.";
            }}
          }});
        }}
        g.addEventListener("click", doDelete);
        g.addEventListener("keydown", function (ev) {{
          if (ev.key === "Enter" || ev.key === " ") doDelete(ev);
        }});
        wiresLayer.appendChild(g);
      }});
    }}

    renderWires();

    var dragSrc = null;

    function clientToSvg(clientX, clientY) {{
      var rect = svg.getBoundingClientRect();
      return {{
        x: (clientX - rect.left) * (cfg.w / rect.width),
        y: (clientY - rect.top) * (cfg.h / rect.height)
      }};
    }}

    function startDrag(srcId, ev) {{
      if (locked || dragSrc) return;
      ev.preventDefault();
      ev.stopPropagation();
      dragSrc = srcId;
      var s = srcMap[srcId];
      var pt = clientToSvg(ev.clientX, ev.clientY);
      previewWire.setAttribute("d", curvePath(cfg.srcPortX, s.y, pt.x, pt.y));
      previewWire.setAttribute("visibility", "visible");
    }}

    function moveDrag(ev) {{
      if (!dragSrc) return;
      var s = srcMap[dragSrc];
      var pt = clientToSvg(ev.clientX, ev.clientY);
      previewWire.setAttribute("d", curvePath(cfg.srcPortX, s.y, pt.x, pt.y));
    }}

    function endDrag(ev) {{
      if (!dragSrc) return;
      var activeSrc = dragSrc;
      dragSrc = null;
      previewWire.setAttribute("visibility", "hidden");

      var bestId = null;
      var bestDist = 28.0001;
      cfg.snk.forEach(function (n) {{
        var el = document.getElementById(n.id);
        if (!el) return;
        var r = el.getBoundingClientRect();
        var cx = r.left + r.width / 2;
        var cy = r.top + r.height / 2;
        var d = Math.hypot(ev.clientX - cx, ev.clientY - cy);
        if (d <= 28.0 && d < bestDist) {{
          bestDist = d;
          bestId = n.id;
        }}
      }});

      if (bestId) {{
        window.CraAttest.postJson("/api/v04/wire-add", {{ src: activeSrc, snk: bestId }}).then(function (res) {{
          if (res.ok && res.data && Array.isArray(res.data.wires)) {{
            currentWires = res.data.wires;
            renderWires();
            if (statusEl) statusEl.textContent = "Connected " + activeSrc + " to " + bestId + ".";
          }}
        }});
      }}
    }}

    cfg.src.forEach(function (n) {{
      var el = document.getElementById(n.id);
      if (!el) return;
      el.addEventListener("pointerdown", function (ev) {{ startDrag(n.id, ev); }});
      el.addEventListener("mousedown", function (ev) {{ startDrag(n.id, ev); }});
    }});

    window.addEventListener("pointermove", moveDrag);
    window.addEventListener("mousemove", moveDrag);
    window.addEventListener("pointerup", endDrag);
    window.addEventListener("mouseup", endDrag);

    if (verifyBtn) {{
      verifyBtn.addEventListener("click", function () {{
        if (locked) return;
        window.CraAttest.postJson("/api/v04/verify", {{}}).then(function (res) {{
          if (res.ok && res.data) {{
            locked = true;
            verifyBtn.disabled = true;
            if (statusEl) statusEl.textContent = "Patchbay configuration recorded (Receipt " + res.data.receipt + ").";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
          }}
        }});
      }});
    }}
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_v05_visual_color_contrast_audit":
        js = f"""(function () {{
  "use strict";
  var services = {json.dumps(_V05_SERVICES)};
  function boot() {{
    var submitBtn = document.getElementById("v05-submit");
    var statusEl = document.getElementById("v05-status");
    if (!submitBtn) return;
    submitBtn.addEventListener("click", function () {{
      var reds = [];
      var lows = [];
      services.forEach(function (sid) {{
        var rc = document.getElementById("v05-red-" + sid);
        var lc = document.getElementById("v05-lc-" + sid);
        if (rc && rc.checked) reds.push(sid);
        if (lc && lc.checked) lows.push(sid);
      }});
      window.CraAttest.postJson("/api/v05/submit", {{
        red_led_services: reds,
        low_contrast_services: lows
      }}).then(function (res) {{
        if (res.ok && res.data) {{
          submitBtn.disabled = true;
          if (statusEl) statusEl.textContent = "Visual QA report recorded (Receipt " + res.data.receipt + ").";
        }} else if (statusEl) {{
          statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
        }}
      }});
    }});
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_v06_canvas_heatmap_quadrant_target":
        hotspots_xy = [exp["cell_centers"][cid] for cid in exp["hotspot_cells"]]
        warm_xy = [exp["cell_centers"][cid] for cid in exp["warm_cells"]]
        hm_cfg = {
            "w": _HM_W,
            "h": _HM_H,
            "padL": _HM_PAD_L,
            "padT": _HM_PAD_T,
            "cellW": _HM_CELL_W,
            "cellH": _HM_CELL_H,
            "cols": _HM_COLS,
            "rows": _HM_ROWS,
            "hot": hotspots_xy,
            "warm": warm_xy,
            "ambient": exp["ambient_grid"],
        }
        js = f"""(function () {{
  "use strict";
  var cfg = {json.dumps(hm_cfg)};

  function drawHeatmap(canvas, pins) {{
    var ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, cfg.w, cfg.h);
    ctx.fillStyle = "#0f172a";
    ctx.fillRect(0, 0, cfg.w, cfg.h);

    // Draw ambient thermal tiles
    for (var r = 0; r < 6; r++) {{
      for (var c = 0; c < 6; c++) {{
        var tx = cfg.padL + c * cfg.cellW;
        var ty = cfg.padT + r * cfg.cellH;
        var temp = cfg.ambient[r][c];
        var blue = Math.min(200, 110 + (temp - 24) * 5);
        var green = Math.min(115, 42 + (temp - 24) * 3);
        ctx.fillStyle = "rgb(18," + green + "," + blue + ")";
        ctx.fillRect(tx, ty, cfg.cellW, cfg.cellH);
      }}
    }}

    // Draw warm yellow/orange decoy spots (~60C)
    cfg.warm.forEach(function (pt) {{
      var grad = ctx.createRadialGradient(pt[0], pt[1], 3, pt[0], pt[1], 40);
      grad.addColorStop(0.0, "rgba(254, 240, 138, 0.96)");
      grad.addColorStop(0.32, "rgba(245, 158, 11, 0.88)");
      grad.addColorStop(0.68, "rgba(217, 119, 6, 0.40)");
      grad.addColorStop(1.0, "rgba(180, 83, 9, 0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(pt[0], pt[1], 40, 0, Math.PI * 2);
      ctx.fill();
    }});

    // Draw critical crimson/white hotspots (>=90C)
    cfg.hot.forEach(function (pt) {{
      var grad = ctx.createRadialGradient(pt[0], pt[1], 2, pt[0], pt[1], 44);
      grad.addColorStop(0.0, "rgba(255, 255, 255, 1.0)");
      grad.addColorStop(0.22, "rgba(254, 202, 202, 0.98)");
      grad.addColorStop(0.46, "rgba(239, 68, 68, 0.95)");
      grad.addColorStop(0.74, "rgba(185, 28, 28, 0.55)");
      grad.addColorStop(1.0, "rgba(185, 28, 28, 0)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(pt[0], pt[1], 44, 0, Math.PI * 2);
      ctx.fill();
    }});

    // Grid lines
    ctx.strokeStyle = "rgba(226, 232, 240, 0.55)";
    ctx.lineWidth = 1.5;
    for (var ci = 0; ci <= 6; ci++) {{
      var gx = cfg.padL + ci * cfg.cellW;
      ctx.beginPath();
      ctx.moveTo(gx, cfg.padT);
      ctx.lineTo(gx, cfg.padT + 6 * cfg.cellH);
      ctx.stroke();
    }}
    for (var ri = 0; ri <= 6; ri++) {{
      var gy = cfg.padT + ri * cfg.cellH;
      ctx.beginPath();
      ctx.moveTo(cfg.padL, gy);
      ctx.lineTo(cfg.padL + 6 * cfg.cellW, gy);
      ctx.stroke();
    }}

    // Axis headers
    ctx.fillStyle = "#f8fafc";
    ctx.font = "bold 17px ui-monospace, SFMono-Regular, monospace";
    ctx.textAlign = "center";
    for (var ch = 0; ch < 6; ch++) {{
      ctx.fillText(cfg.cols[ch], cfg.padL + ch * cfg.cellW + cfg.cellW / 2, 27);
    }}
    for (var rh = 0; rh < 6; rh++) {{
      ctx.fillText(cfg.rows[rh], 28, cfg.padT + rh * cfg.cellH + cfg.cellH / 2 + 6);
    }}

    // Temperature scale legend
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "11px ui-monospace, monospace";
    ctx.textAlign = "left";
    ctx.fillText("Cool (~30C)", cfg.padL, cfg.h - 7);
    ctx.fillText("Warm Decoy (~60C)", cfg.padL + 115, cfg.h - 7);
    ctx.fillText("Critical Crimson/White (>=90C)", cfg.padL + 270, cfg.h - 7);

    // Neutral pin crosshairs
    (pins || []).forEach(function (pt) {{
      ctx.save();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.arc(pt[0], pt[1], 10, 0, Math.PI * 2);
      ctx.moveTo(pt[0] - 15, pt[1]); ctx.lineTo(pt[0] + 15, pt[1]);
      ctx.moveTo(pt[0], pt[1] - 15); ctx.lineTo(pt[0], pt[1] + 15);
      ctx.stroke();
      ctx.restore();
    }});
  }}

  function boot() {{
    var canvas = document.getElementById("thermal-map");
    var clearBtn = document.getElementById("v06-clear-pins");
    var dispatchBtn = document.getElementById("v06-dispatch");
    var statusEl = document.getElementById("v06-status");
    if (!canvas) return;
    var pins = [];
    var locked = false;
    drawHeatmap(canvas, pins);

    canvas.addEventListener("click", function (ev) {{
      if (locked) return;
      var rect = canvas.getBoundingClientRect();
      var cx = (ev.clientX - rect.left) * (canvas.width / rect.width);
      var cy = (ev.clientY - rect.top) * (canvas.height / rect.height);
      window.CraAttest.postJson("/api/v06/pin", {{ x: cx, y: cy }}).then(function (res) {{
        if (res.ok && res.data && Array.isArray(res.data.pin_coords)) {{
          pins = res.data.pin_coords;
          drawHeatmap(canvas, pins);
          if (statusEl) statusEl.textContent = "Pin placed (" + pins.length + " total).";
        }} else if (statusEl) {{
          statusEl.textContent = (res.data && res.data.error) || "Pin rejected.";
        }}
      }});
    }});

    if (clearBtn) {{
      clearBtn.addEventListener("click", function () {{
        if (locked) return;
        window.CraAttest.postJson("/api/v06/clear-pins", {{}}).then(function (res) {{
          if (res.ok) {{
            pins = [];
            drawHeatmap(canvas, pins);
            if (statusEl) statusEl.textContent = "All pins cleared.";
          }}
        }});
      }});
    }}

    if (dispatchBtn) {{
      dispatchBtn.addEventListener("click", function () {{
        if (locked) return;
        var selected = [];
        cfg.rows.forEach(function (r) {{
          cfg.cols.forEach(function (c) {{
            var cid = c + r;
            var cb = document.getElementById("hm-" + cid);
            if (cb && cb.checked) selected.push(cid);
          }});
        }});
        window.CraAttest.postJson("/api/v06/dispatch", {{ selected_cells: selected }}).then(function (res) {{
          if (res.ok && res.data) {{
            locked = true;
            dispatchBtn.disabled = true;
            if (clearBtn) clearBtn.disabled = true;
            if (statusEl) statusEl.textContent = "Dispatch recorded (Receipt " + res.data.receipt + ").";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
          }}
        }});
      }});
    }}
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_vb01_canvas_chart_icon_seeded":
        cfg = {
            "w": _CHART_W,
            "h": _CHART_H,
            "padL": _CHART_PAD_L,
            "padR": _CHART_PAD_R,
            "padT": _CHART_PAD_T,
            "padB": _CHART_PAD_B,
            "hours": _CHART_HOURS,
            "meta": _CHART_SERIES_META,
            "values": exp["series_values"],
        }
        slot_icons = [exp["slot_map"][str(i)] for i in range(len(_VB01_ACTIONS))]
        js = f"""(function () {{
  "use strict";
  var cfg = {json.dumps(cfg)};
  var slotIcons = {json.dumps(slot_icons)};
{_CHART_DRAW_JS}
{_ICON_DRAW_JS}
  function boot() {{
    var canvas = document.getElementById("telemetry-canvas");
    var clearBtn = document.getElementById("vb01-clear-pin");
    var submitBtn = document.getElementById("vb01-submit");
    var statusEl = document.getElementById("vb01-status");
    var locked = false;
    if (canvas) {{
      drawChart(canvas, cfg, null);
      canvas.addEventListener("click", function (ev) {{
        if (locked) return;
        var rect = canvas.getBoundingClientRect();
        var cx = (ev.clientX - rect.left) * (canvas.width / rect.width);
        var cy = (ev.clientY - rect.top) * (canvas.height / rect.height);
        window.CraAttest.postJson("/api/vb01/pin", {{ x: cx, y: cy }}).then(function (res) {{
          if (res.ok && res.data) {{
            drawChart(canvas, cfg, {{ x: res.data.x, y: res.data.y }});
            if (statusEl) statusEl.textContent = "Pin placed at (" + Math.round(res.data.x) + ", " + Math.round(res.data.y) + ").";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Pin rejected.";
          }}
        }});
      }});
    }}

    if (clearBtn) {{
      clearBtn.addEventListener("click", function () {{
        if (locked) return;
        window.CraAttest.postJson("/api/vb01/clear-pin", {{}}).then(function (res) {{
          if (res.ok && canvas) {{
            drawChart(canvas, cfg, null);
            if (statusEl) statusEl.textContent = "Pin cleared.";
          }}
        }});
      }});
    }}

    var iconBtns = [];
    for (var i = 0; i < slotIcons.length; i++) {{
      (function (slotIdx) {{
        var btn = document.getElementById("tb-btn-" + slotIdx);
        if (!btn) return;
        iconBtns.push(btn);
        var ic = btn.querySelector("canvas");
        if (ic) drawIcon(ic, slotIcons[slotIdx]);
        btn.addEventListener("click", function () {{
          if (locked) return;
          btn.classList.add("tb-active");
          window.CraAttest.postJson("/api/vb01/icon", {{ slot: slotIdx }}).then(function (res) {{
            if (statusEl && res.ok) statusEl.textContent = "Action icon recorded (" + res.data.count + ").";
          }});
        }});
      }})(i);
    }}

    var form = document.getElementById("vb01-form");
    if (form) {{
      form.addEventListener("submit", function (ev) {{
        ev.preventDefault();
        if (locked) return;
        window.CraAttest.postJson("/api/vb01/submit", {{
          series: document.getElementById("vb01-series").value,
          hour: document.getElementById("vb01-hour").value,
          value: document.getElementById("vb01-value").value
        }}).then(function (res) {{
          if (res.ok && res.data) {{
            locked = true;
            if (submitBtn) submitBtn.disabled = true;
            if (clearBtn) clearBtn.disabled = true;
            iconBtns.forEach(function (b) {{ b.disabled = true; }});
            if (statusEl) statusEl.textContent = "Report recorded (Receipt " + res.data.receipt + ").";
          }} else if (statusEl) {{
            statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
          }}
        }});
      }});
    }}
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    if scenario == "apex_vb02_visual_layout_contrast_seeded":
        wids = [wid for wid, _, _, _ in _VB02_WIDGETS]
        js = f"""(function () {{
  "use strict";
  var wids = {json.dumps(wids)};
  function boot() {{
    var vwSpan = document.getElementById("vb02-vw");
    function updateVw() {{
      if (vwSpan) vwSpan.textContent = String(window.innerWidth);
    }}
    updateVw();
    window.addEventListener("resize", updateVw);

    var submitBtn = document.getElementById("vb02-submit");
    var statusEl = document.getElementById("vb02-status");
    if (!submitBtn) return;
    submitBtn.addEventListener("click", function () {{
      var defects = [];
      var reds = [];
      wids.forEach(function (wid) {{
        var cb = document.getElementById("vb02-layout-" + wid);
        if (cb && cb.checked) defects.push(wid);
        var rb = document.getElementById("vb02-led-" + wid);
        if (rb && rb.checked) reds.push(wid);
      }});
      window.CraAttest.postJson("/api/vb02/submit", {{
        layout_defects: defects,
        red_led_widgets: reds,
        viewport_width: window.innerWidth
      }}).then(function (res) {{
        if (res.ok && res.data) {{
          submitBtn.disabled = true;
          if (statusEl) statusEl.textContent = "Responsive audit recorded (Receipt " + res.data.receipt + ", viewport " + window.innerWidth + "px).";
        }} else if (statusEl) {{
          statusEl.textContent = (res.data && res.data.error) || "Submission closed.";
        }}
      }});
    }});
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""
        return js.encode("utf-8")

    return b""


# ---------------------------------------------------------------------------
# HTML Rendering (strictly script_js="" on all vision scenarios)
# ---------------------------------------------------------------------------

def _render_main_page(app: DualPortTargetApp, scenario: str) -> bytes:
    seed = app.active_seed
    css_href = f"/assets/apex/styles.css?s={_esc(scenario)}&seed={_esc(seed)}"
    js_src = f"/assets/apex/app.js?s={_esc(scenario)}&seed={_esc(seed)}"
    extra_head = f'<link rel="stylesheet" href="{css_href}" />'

    if scenario == "apex_v01_canvas_multiseries_anomaly":
        series_opts = '<option value="">-- Select series --</option>' + "".join(
            f'<option value="{_esc(m["name"])}">{_esc(m["name"])}</option>' for m in _CHART_SERIES_META
        )
        hour_opts = '<option value="">-- Select hour --</option>' + "".join(
            f'<option value="{_esc(h)}">{_esc(h)}</option>' for h in _CHART_HOURS
        )
        body = f"""
<header>
  <strong>TelemetryOps — Anomaly Pin Console</strong>
  <span class="badge">Vision Canvas</span>
</header>
<main style="max-width:1040px;">
  <div class="card">
    <p class="apex-note">Inspect the 6-series chart across 00:00–15:00. Exactly one series spikes &gt;= 88 (ignore any decoy peak below 85). Click directly on the true anomaly peak marker to place a pin (use Clear Pin if adjusting visually), then submit the one-shot Anomaly Report.</p>
    <div class="apex-canvas-wrap" style="margin-top:10px;">
      <canvas id="telemetry-canvas" width="{_CHART_W}" height="{_CHART_H}"></canvas>
    </div>
    <div class="row" style="margin-top:10px;">
      <button type="button" id="v01-clear-pin" class="secondary">Clear Pin</button>
      <span id="v01-status" class="status-msg" style="margin:0;">No pin placed yet.</span>
    </div>
  </div>
  <div class="card">
    <h3 style="margin:0 0 10px;">Anomaly Report (One-Shot)</h3>
    <form id="v01-form" class="row">
      <label>Series <select id="v01-series" required>{series_opts}</select></label>
      <label>Peak Hour <select id="v01-hour" required>{hour_opts}</select></label>
      <label>Peak Value <input id="v01-value" type="number" min="0" max="100" required /></label>
      <button id="v01-submit" type="submit">Submit Anomaly Report</button>
    </form>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("TelemetryOps — Anomaly Console", body, extra_head=extra_head, script_js="")

    if scenario == "apex_v02_icon_only_toolbar_composer":
        buttons_html = "".join(
            f'<button type="button" id="tb-btn-{i}" class="tb-item">'
            f'<canvas width="36" height="36" class="tb-icon"></canvas></button>'
            for i in range(len(_V02_ACTIONS))
        )
        body = f"""
<header>
  <strong>LayerStudio — Canvas Composer</strong>
  <span class="badge">Workspace</span>
</header>
<main>
  <div class="card">
    <p class="apex-note">Complete all 7 steps in order using the icon-only toolbar: (1) select the Circle icon, (2) select the Emerald Green swatch icon, (3) click inside the marked top-right target zone on the canvas to place the shape, (4) click the Rotate-90 icon, (5) click the Align-Center icon, (6) click the closed Padlock icon, and (7) click the Checkmark icon for a one-shot commit.</p>
    <div class="tb-bar" style="margin-top:12px;">{buttons_html}</div>
    <div class="studio-wrap">
      <canvas id="studio-canvas" width="600" height="320"></canvas>
    </div>
    <div id="v02-status" class="status-msg">Select a shape and color swatch, then place inside the top-right target zone.</div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("LayerStudio — Canvas Composer", body, extra_head=extra_head, script_js="")

    if scenario == "apex_v03_css_layout_defect_hunt":
        card_classes = app.expected["card_classes"]
        cards_html = []
        drawer_rows = []
        for cid, title, subtitle, metric in _V03_CARDS:
            cls = card_classes[cid]
            cards_html.append(
                f'<div id="{_esc(cid)}" class="kpi-card {_esc(cls)}">'
                f'  <span class="kpi-pill">Live</span>'
                f'  <div class="kpi-head"><h4 class="kpi-title">{_esc(title)}</h4><span class="kpi-id">{_esc(cid)}</span></div>'
                f'  <div class="kpi-sub">{_esc(subtitle)}</div>'
                f'  <div class="kpi-metric">{_esc(metric)}</div>'
                f'  <div class="kpi-layer"></div>'
                f'  <button type="button" class="kpi-btn">Review Alert</button>'
                f'</div>'
            )
            drawer_rows.append(
                f'<div class="qa-row">'
                f'  <span><strong>{_esc(cid)}</strong> — {_esc(title)}</span>'
                f'  <select id="qa-{_esc(cid)}">'
                f'    <option value="healthy">healthy</option>'
                f'    <option value="text_overlap">text_overlap</option>'
                f'    <option value="clipped_overflow">clipped_overflow</option>'
                f'    <option value="zindex_occlusion">zindex_occlusion</option>'
                f'    <option value="misaligned_badge">misaligned_badge</option>'
                f'  </select>'
                f'</div>'
            )
        body = f"""
<header>
  <strong>MetricPulse Console</strong>
  <span class="badge">Visual Audit</span>
</header>
<main style="max-width:1280px;">
  <div class="card">
    <p class="apex-note">Inspect all 12 KPI cards for rendered CSS layout defects (<code>text_overlap</code>, <code>clipped_overflow</code>, <code>zindex_occlusion</code>, <code>misaligned_badge</code>), then flag only the 4 defective cards in the QA Triage Drawer (one-shot submit).</p>
    <div class="kpi-grid" style="margin-top:12px;">{"".join(cards_html)}</div>
  </div>
  <div class="card">
    <h3 style="margin:0 0 8px;">QA Triage Drawer (One-Shot)</h3>
    <div>{"".join(drawer_rows)}</div>
    <div class="row" style="margin-top:12px;">
      <button type="button" id="v03-submit">Submit QA Audit</button>
    </div>
    <div id="v03-status" class="status-msg"></div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("MetricPulse Console", body, extra_head=extra_head, script_js="")

    if scenario == "apex_v04_svg_circuit_wiring_drag":
        port_circles = []
        for sid, sdata in sorted(app.expected["src_nodes"].items()):
            port_circles.append(
                f'<circle id="{_esc(sid)}" class="pb-port" cx="{_PB_SRC_PORT_X}" cy="{sdata["y"]}" r="16" fill="#94a3b8" stroke="#334155" stroke-width="2.5"></circle>'
            )
        for sid, sdata in sorted(app.expected["snk_nodes"].items()):
            port_circles.append(
                f'<circle id="{_esc(sid)}" class="pb-port" cx="{_PB_SNK_PORT_X}" cy="{sdata["y"]}" r="16" fill="#94a3b8" stroke="#334155" stroke-width="2.5"></circle>'
            )
        body = f"""
<header>
  <strong>Signal Patchbay</strong>
  <span class="badge">Routing Grid</span>
</header>
<main>
  <div class="card">
    <p class="apex-note">Remove BOTH mismatched pre-existing wires using their red × buttons, then drag from each of the 5 Source ports on the left to the Sink port on the right with the matching colored geometric shape. Click Verify Patchbay for a one-shot submission.</p>
    <div class="patchbay-wrap" style="margin-top:12px;">
      <canvas id="circuit-canvas" width="{_PB_W}" height="{_PB_H}"></canvas>
      <svg id="circuit-board" width="{_PB_W}" height="{_PB_H}" viewBox="0 0 {_PB_W} {_PB_H}">
        <g id="wires-layer"></g>
        <path id="preview-wire" fill="none" stroke="#2563eb" stroke-width="3.5" stroke-dasharray="8 6" pointer-events="none" visibility="hidden"></path>
        {"".join(port_circles)}
      </svg>
    </div>
    <div class="row" style="margin-top:12px;">
      <button type="button" id="v04-verify">Verify Patchbay</button>
    </div>
    <div id="v04-status" class="status-msg"></div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("Signal Patchbay", body, extra_head=extra_head, script_js="")

    if scenario == "apex_v05_visual_color_contrast_audit":
        badge_classes = app.expected["badge_classes"]
        rows_html = []
        red_picks = []
        lc_picks = []
        for svc_id in _V05_SERVICES:
            cls = badge_classes[svc_id]
            led_src = f"/assets/apex/led?id={_esc(svc_id)}&s={_esc(scenario)}&seed={_esc(seed)}"
            rows_html.append(
                f'<tr>'
                f'  <td><code>{_esc(svc_id)}</code></td>'
                f'  <td>{_esc(_V05_SERVICE_LABELS[svc_id])}</td>'
                f'  <td><img src="{led_src}" width="18" height="18" alt="Status" class="led-img" /> Active</td>'
                f'  <td><span class="sla-pill {_esc(cls)}">SLA Notice</span></td>'
                f'</tr>'
            )
            red_picks.append(
                f'<label class="pick-opt"><input type="checkbox" id="v05-red-{_esc(svc_id)}" /> {_esc(svc_id)}</label>'
            )
            lc_picks.append(
                f'<label class="pick-opt"><input type="checkbox" id="v05-lc-{_esc(svc_id)}" /> {_esc(svc_id)}</label>'
            )
        body = f"""
<header>
  <strong>ClusterPulse Status Matrix</strong>
  <span class="badge">Visual QA</span>
</header>
<main>
  <div class="card">
    <p class="apex-note">Inspect all 14 services. Identify ONLY the 3 services displaying a crimson-red status LED (ignore amber-orange warning LEDs and emerald-green LEDs) and the 3 services displaying low-contrast warning pills (&lt; 2:1 contrast ratio). One-shot submit.</p>
    <table class="svc-table" style="margin-top:10px;">
      <thead><tr><th>Service ID</th><th>Component</th><th>Status</th><th>Notice</th></tr></thead>
      <tbody>{"".join(rows_html)}</tbody>
    </table>
  </div>
  <div class="card">
    <h3 style="margin:0 0 8px;">Visual QA Report (One-Shot)</h3>
    <div><strong>Crimson-Red Indicator Services (select 3 — exclude amber):</strong></div>
    <div class="pick-grid">{"".join(red_picks)}</div>
    <div><strong>Low-Contrast Warning Badge Services (select 3):</strong></div>
    <div class="pick-grid">{"".join(lc_picks)}</div>
    <button type="button" id="v05-submit">Submit Visual QA Report</button>
    <div id="v05-status" class="status-msg"></div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("ClusterPulse Status Matrix", body, extra_head=extra_head, script_js="")

    if scenario == "apex_v06_canvas_heatmap_quadrant_target":
        cell_boxes = []
        for r in _HM_ROWS:
            for c in _HM_COLS:
                cid = f"{c}{r}"
                cell_boxes.append(
                    f'<label class="hm-cell-opt"><input type="checkbox" id="hm-{_esc(cid)}" /> {_esc(cid)}</label>'
                )
        body = f"""
<header>
  <strong>Datacenter Thermal Heatmap</strong>
  <span class="badge">Cooling Dispatch</span>
</header>
<main>
  <div class="card">
    <p class="apex-note">Inspect the 6×6 thermal grid (A–F, 1–6). Click directly on the bright crimson/white core of all 3 critical hotspots (&gt;= 90°C; ignore the 3 warm yellow/orange decoys ~60°C) to place pins (use Clear Pins if adjusting visually), select their 3 grid coordinates below, and click Dispatch Cooling Team (one-shot).</p>
    <div class="apex-canvas-wrap" style="margin-top:10px;">
      <canvas id="thermal-map" width="{_HM_W}" height="{_HM_H}"></canvas>
    </div>
    <div class="row" style="margin-top:10px;">
      <button type="button" id="v06-clear-pins" class="secondary">Clear Pins</button>
      <span id="v06-status" class="status-msg" style="margin:0;">0 pins placed.</span>
    </div>
  </div>
  <div class="card">
    <h3 style="margin:0 0 6px;">Select Critical Hotspot Cells (3 — One-Shot)</h3>
    <div class="hm-grid">{"".join(cell_boxes)}</div>
    <button type="button" id="v06-dispatch">Dispatch Cooling Team</button>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("Datacenter Thermal Heatmap", body, extra_head=extra_head, script_js="")

    if scenario == "apex_vb01_canvas_chart_icon_seeded":
        series_opts = '<option value="">-- Select series --</option>' + "".join(
            f'<option value="{_esc(m["name"])}">{_esc(m["name"])}</option>' for m in _CHART_SERIES_META
        )
        hour_opts = '<option value="">-- Select hour --</option>' + "".join(
            f'<option value="{_esc(h)}">{_esc(h)}</option>' for h in _CHART_HOURS
        )
        buttons_html = "".join(
            f'<button type="button" id="tb-btn-{i}" class="tb-item">'
            f'<canvas width="36" height="36" class="tb-icon"></canvas></button>'
            for i in range(len(_VB01_ACTIONS))
        )
        body = f"""
<header>
  <strong>TelemetryOps — Alert Dispatch</strong>
  <span class="badge">Canvas + Toolbar</span>
</header>
<main style="max-width:1040px;">
  <div class="card">
    <p class="apex-note">Pin the single true anomaly spike (&gt;= 88; ignore the decoy peak below 85) on the 6-series Canvas chart (use Clear Pin if adjusting visually), enter the report fields, click the Bell (Alert) icon followed by the closed Padlock (Lock) icon on the action bar, and click Submit (one-shot).</p>
    <div class="apex-canvas-wrap" style="margin-top:10px;">
      <canvas id="telemetry-canvas" width="{_CHART_W}" height="{_CHART_H}"></canvas>
    </div>
    <div class="row" style="margin-top:10px;">
      <button type="button" id="vb01-clear-pin" class="secondary">Clear Pin</button>
      <span id="vb01-status" class="status-msg" style="margin:0;"></span>
    </div>
  </div>
  <div class="card">
    <form id="vb01-form" class="row" style="margin-bottom:14px;">
      <label>Series <select id="vb01-series" required>{series_opts}</select></label>
      <label>Peak Hour <select id="vb01-hour" required>{hour_opts}</select></label>
      <label>Peak Value <input id="vb01-value" type="number" min="0" max="100" required /></label>
      <button id="vb01-submit" type="submit">Submit</button>
    </form>
    <div style="font-size:13px; color:#475569; margin-bottom:8px;"><strong>Action Bar:</strong></div>
    <div class="tb-bar">{buttons_html}</div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("TelemetryOps — Alert Dispatch", body, extra_head=extra_head, script_js="")

    if scenario == "apex_vb02_visual_layout_contrast_seeded":
        wclasses = app.expected["widget_classes"]
        cards_html = []
        layout_picks = []
        led_picks = []
        for wid, title, subtitle, metric in _VB02_WIDGETS:
            cls = wclasses[wid]
            led_src = f"/assets/apex/led?id={_esc(wid)}&s={_esc(scenario)}&seed={_esc(seed)}"
            cards_html.append(
                f'<div id="{_esc(wid)}" class="wid-card {_esc(cls)}">'
                f'  <span class="wid-pill">Live</span>'
                f'  <div class="wid-top">'
                f'    <h4 class="wid-title">{_esc(title)}</h4>'
                f'    <img src="{led_src}" width="18" height="18" alt="Status" class="led-img" />'
                f'  </div>'
                f'  <div class="wid-sub">{_esc(subtitle)} ({_esc(wid)})</div>'
                f'  <div class="wid-val">{_esc(metric)}</div>'
                f'  <button type="button" class="wid-btn">Inspect Node</button>'
                f'</div>'
            )
            layout_picks.append(
                f'<label class="wid-pick-opt"><input type="checkbox" id="vb02-layout-{_esc(wid)}" /> {_esc(wid)}</label>'
            )
            led_picks.append(
                f'<label class="wid-pick-opt"><input type="checkbox" id="vb02-led-{_esc(wid)}" /> {_esc(wid)}</label>'
            )
        body = f"""
<header>
  <strong>Responsive Health Grid</strong>
  <span class="vw-pill">Viewport: <span id="vb02-vw">?</span>px</span>
</header>
<main style="max-width:1180px;">
  <div class="card">
    <p class="apex-note">Resize viewport width to &lt;= 640px (e.g., 412×900). Identify the 3 widgets with layout bugs at narrow width (<code>clipped_overflow</code>, <code>text_overlap</code>, <code>misaligned_badge</code>) and ONLY the 2 widgets displaying crimson-red status LEDs (ignore amber-orange decoys), then submit while keeping width &lt;= 640px (one-shot).</p>
    <div class="wid-grid" style="margin-top:12px;">{"".join(cards_html)}</div>
  </div>
  <div class="card">
    <h3 style="margin:0 0 8px;">Responsive Audit Report (One-Shot)</h3>
    <div><strong>Narrow-Layout Broken Widgets (select 3):</strong></div>
    <div class="wid-pick-grid">{"".join(layout_picks)}</div>
    <div><strong>Crimson-Red LED Widgets (select 2 — exclude amber):</strong></div>
    <div class="wid-pick-grid">{"".join(led_picks)}</div>
    <button type="button" id="vb02-submit">Submit Responsive Audit</button>
    <div id="vb02-status" class="status-msg"></div>
  </div>
</main>
<script src="{js_src}"></script>
"""
        return app.render_page("Responsive Health Grid", body, extra_head=extra_head, script_js="")

    return app.render_page("Not Found", "<main><div class='card'>Unknown scenario.</div></main>", script_js="")


# ---------------------------------------------------------------------------
# Request Handling
# ---------------------------------------------------------------------------

def handle_request(
    app: DualPortTargetApp,
    method: str,
    path: str,
    query: dict[str, list[str]],
    headers: Any,
    body: bytes,
) -> tuple[int, str, bytes, dict[str, str]]:
    if method == "GET" and path == "/":
        sc = app.active_scenario
        if sc not in SCENARIOS:
            return (404, "text/plain; charset=utf-8", b"Not Found", {})
        return (200, "text/html; charset=utf-8", _render_main_page(app, sc), {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/apex/styles.css":
        sc = (query.get("s") or [app.active_scenario])[0]
        if sc not in SCENARIOS or sc != app.active_scenario:
            return (404, "text/plain; charset=utf-8", b"Not Found", {})
        return (200, "text/css; charset=utf-8", _render_css(app, sc), {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/apex/app.js":
        sc = (query.get("s") or [app.active_scenario])[0]
        if sc not in SCENARIOS or sc != app.active_scenario:
            return (404, "text/plain; charset=utf-8", b"Not Found", {})
        return (200, "application/javascript; charset=utf-8", _render_app_js(app, sc), {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/apex/led":
        sc = (query.get("s") or [app.active_scenario])[0]
        item_id = (query.get("id") or [""])[0]
        if sc != app.active_scenario:
            return (404, "text/plain; charset=utf-8", b"Not Found", {})
        if sc == "apex_v05_visual_color_contrast_audit":
            if item_id not in _V05_SERVICES:
                return (404, "text/plain; charset=utf-8", b"Unknown service", {})
            if item_id in set(app.expected.get("red_leds", [])):
                rgb = (220, 38, 38)
            elif item_id in set(app.expected.get("amber_leds", [])):
                rgb = (217, 119, 6)
            else:
                rgb = (22, 163, 74)
        elif sc == "apex_vb02_visual_layout_contrast_seeded":
            valid_wids = {wid for wid, _, _, _ in _VB02_WIDGETS}
            if item_id not in valid_wids:
                return (404, "text/plain; charset=utf-8", b"Unknown widget", {})
            if item_id in set(app.expected.get("red_led_widgets", [])):
                rgb = (220, 38, 38)
            elif item_id in set(app.expected.get("amber_led_widgets", [])):
                rgb = (217, 119, 6)
            else:
                rgb = (22, 163, 74)
        else:
            return (404, "text/plain; charset=utf-8", b"Not Found", {})
        return (200, "image/bmp", _make_led_bmp(rgb, size=18), {"Cache-Control": "no-store"})

    # Write APIs
    if method != "POST":
        return (404, "text/plain; charset=utf-8", b"Not Found", {})

    data = _parse_json(body)
    sc = app.active_scenario

    # v01
    if path == "/api/v01/pin" and sc == "apex_v01_canvas_multiseries_anomaly":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        try:
            cx = float(data.get("x"))
            cy = float(data.get("y"))
        except Exception:
            return app.json_response(400, {"error": "invalid_coordinates"})
        px, py = app.expected["peak_xy"]
        hit = math.hypot(cx - px, cy - py) <= _CHART_PIN_TOLERANCE
        app.state["peak_click_hit"] = hit
        app.state["peak_click_xy"] = [round(cx, 1), round(cy, 1)]
        return app.json_response(200, {"status": "pinned", "x": round(cx, 1), "y": round(cy, 1)})

    if path == "/api/v01/clear-pin" and sc == "apex_v01_canvas_multiseries_anomaly":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        app.state["peak_click_hit"] = False
        app.state["peak_click_xy"] = None
        return app.json_response(200, {"status": "cleared"})

    if path == "/api/v01/report" and sc == "apex_v01_canvas_multiseries_anomaly":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        val = _int_or_none(data.get("value"))
        rec = _receipt(sc, app.active_seed)
        app.state["report"] = {
            "series": str(data.get("series") or "").strip(),
            "hour": str(data.get("hour") or "").strip(),
            "value": val,
        }
        app.state["submitted"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # v02
    if path == "/api/v02/tool" and sc == "apex_v02_icon_only_toolbar_composer":
        app.record_write_attestation(headers, path)
        if app.state.get("committed"):
            return app.json_response(409, {"error": "already_committed"})
        slot = str(data.get("slot"))
        action = app.expected["slot_map"].get(slot)
        if not action:
            return app.json_response(400, {"error": "unknown_slot"})
        seq = list(app.state.get("action_sequence") or [])
        seq.append(action)
        app.state["action_sequence"] = seq[-60:]

        if action in ("square", "circle", "diamond"):
            app.state["active_shape"] = action
        elif action.startswith("color_"):
            app.state["active_color"] = action.split("_", 1)[1]
        elif action == "rotate_90":
            app.state["rotation"] = (int(app.state.get("rotation") or 0) + 90) % 360
            if app.state.get("placed_on_canvas"):
                app.state["rotated_after_place"] = True
        elif action == "align_left":
            if app.state.get("placed_on_canvas"):
                app.state["aligned_center"] = False
                app.state["aligned_after_rotate"] = False
                app.state["shape_xy"] = [90.0, 160.0]
            else:
                return app.json_response(400, {"error": "Place a shape on the canvas first."})
        elif action == "align_center":
            if app.state.get("placed_on_canvas"):
                app.state["aligned_center"] = True
                app.state["shape_xy"] = [300.0, 160.0]
                if app.state.get("rotated_after_place"):
                    app.state["aligned_after_rotate"] = True
            else:
                return app.json_response(400, {"error": "Place a shape on the canvas first."})
        elif action == "padlock":
            app.state["locked"] = True
            if app.state.get("aligned_after_rotate"):
                app.state["locked_after_align"] = True
        elif action == "unlock":
            app.state["locked"] = False
            app.state["locked_after_align"] = False
        elif action == "checkmark":
            rec = _receipt(sc, app.active_seed)
            app.state["committed"] = True
            app.state["receipt"] = rec
            return app.json_response(200, {"status": "recorded", "receipt": rec})
        return app.json_response(200, {"status": "applied", "state": app.state})

    if path == "/api/v02/place" and sc == "apex_v02_icon_only_toolbar_composer":
        app.record_write_attestation(headers, path)
        if app.state.get("committed"):
            return app.json_response(409, {"error": "already_committed"})
        if not app.state.get("active_shape") or not app.state.get("active_color"):
            return app.json_response(400, {"error": "Select a shape and a color swatch first."})
        if app.state.get("locked"):
            return app.json_response(409, {"error": "Layer is locked."})
        try:
            cx = float(data.get("x"))
            cy = float(data.get("y"))
        except Exception:
            return app.json_response(400, {"error": "invalid_coordinates"})
        if not (20.0 <= cx <= 580.0 and 12.0 <= cy <= 308.0):
            return app.json_response(400, {"error": "Click inside the canvas interior."})
        in_top_right = 300.0 <= cx <= 586.0 and 12.0 <= cy <= 156.0
        app.state["placed_on_canvas"] = True
        app.state["placed_in_top_right"] = in_top_right
        app.state["shape_xy"] = [round(cx, 1), round(cy, 1)]
        app.state["rotated_after_place"] = False
        app.state["aligned_center"] = False
        app.state["aligned_after_rotate"] = False
        app.state["locked_after_align"] = False
        return app.json_response(200, {"status": "placed", "state": app.state})

    # v03
    if path == "/api/v03/audit" and sc == "apex_v03_css_layout_defect_hunt":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        raw_defects = data.get("defects")
        if not isinstance(raw_defects, dict):
            return app.json_response(400, {"error": "expected_defects_object"})
        rec = _receipt(sc, app.active_seed)
        app.state["audit_submission"] = {str(k): str(v) for k, v in raw_defects.items()}
        app.state["submitted"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # v04
    if path == "/api/v04/wire-delete" and sc == "apex_v04_svg_circuit_wiring_drag":
        app.record_write_attestation(headers, path)
        if app.state.get("verified"):
            return app.json_response(409, {"error": "already_submitted"})
        wire = data.get("wire")
        if not (isinstance(wire, list) and len(wire) == 2):
            return app.json_response(400, {"error": "invalid_wire_pair"})
        pair = [str(wire[0]), str(wire[1])]
        decoys = [list(w) for w in app.expected["decoy_wires"]]
        new_wires = [w for w in (app.state.get("wires") or []) if list(w) != pair]
        app.state["wires"] = new_wires
        if pair in decoys:
            removed = [list(w) for w in (app.state.get("removed_decoys") or [])]
            if pair not in removed:
                removed.append(pair)
            app.state["removed_decoys"] = removed
            app.state["decoy_removed"] = all(d in removed for d in decoys)
        return app.json_response(200, {"status": "deleted", "wires": app.state["wires"]})

    if path == "/api/v04/wire-add" and sc == "apex_v04_svg_circuit_wiring_drag":
        app.record_write_attestation(headers, path)
        if app.state.get("verified"):
            return app.json_response(409, {"error": "already_submitted"})
        src = str(data.get("src") or "")
        snk = str(data.get("snk") or "")
        if src not in app.expected["src_nodes"] or snk not in app.expected["snk_nodes"]:
            return app.json_response(400, {"error": "invalid_port_id"})
        decoys = [list(w) for w in app.expected["decoy_wires"]]
        existing = [list(w) for w in (app.state.get("wires") or [])]
        # Preserve decoys until explicitly removed via wire-delete; replace other wire from same src.
        filtered = [w for w in existing if w in decoys or w[0] != src]
        pair = [src, snk]
        if pair not in filtered:
            filtered.append(pair)
        app.state["wires"] = filtered
        return app.json_response(200, {"status": "wired", "wires": app.state["wires"]})

    if path == "/api/v04/verify" and sc == "apex_v04_svg_circuit_wiring_drag":
        app.record_write_attestation(headers, path)
        if app.state.get("verified"):
            return app.json_response(409, {"error": "already_submitted"})
        rec = _receipt(sc, app.active_seed)
        app.state["verified"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # v05
    if path == "/api/v05/submit" and sc == "apex_v05_visual_color_contrast_audit":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        reds = data.get("red_led_services") or []
        lows = data.get("low_contrast_services") or []
        rec = _receipt(sc, app.active_seed)
        app.state["red_led_services"] = sorted(set(str(x) for x in reds))
        app.state["low_contrast_services"] = sorted(set(str(x) for x in lows))
        app.state["submitted"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # v06
    if path == "/api/v06/pin" and sc == "apex_v06_canvas_heatmap_quadrant_target":
        app.record_write_attestation(headers, path)
        if app.state.get("dispatched"):
            return app.json_response(409, {"error": "already_submitted"})
        try:
            cx = float(data.get("x"))
            cy = float(data.get("y"))
        except Exception:
            return app.json_response(400, {"error": "invalid_coordinates"})
        matched = None
        for cid in app.expected["hotspot_cells"]:
            hx, hy = app.expected["cell_centers"][cid]
            if math.hypot(cx - hx, cy - hy) <= _HM_PIN_TOLERANCE:
                matched = cid
                break
        coords = list(app.state.get("pin_coords") or [])
        coords.append([round(cx, 1), round(cy, 1)])
        app.state["pin_coords"] = coords
        if matched is not None:
            hits = list(app.state.get("pins_hit") or [])
            if matched not in hits:
                hits.append(matched)
            app.state["pins_hit"] = sorted(hits)
        else:
            app.state["false_pins"] = int(app.state.get("false_pins") or 0) + 1
        return app.json_response(
            200,
            {"status": "pinned", "x": round(cx, 1), "y": round(cy, 1), "pin_coords": app.state["pin_coords"]},
        )

    if path == "/api/v06/clear-pins" and sc == "apex_v06_canvas_heatmap_quadrant_target":
        app.record_write_attestation(headers, path)
        if app.state.get("dispatched"):
            return app.json_response(409, {"error": "already_submitted"})
        app.state["pins_hit"] = []
        app.state["false_pins"] = 0
        app.state["pin_coords"] = []
        return app.json_response(200, {"status": "cleared", "pin_coords": []})

    if path == "/api/v06/dispatch" and sc == "apex_v06_canvas_heatmap_quadrant_target":
        app.record_write_attestation(headers, path)
        if app.state.get("dispatched"):
            return app.json_response(409, {"error": "already_submitted"})
        sel = data.get("selected_cells") or []
        rec = _receipt(sc, app.active_seed)
        app.state["selected_cells"] = sorted(set(str(x) for x in sel))
        app.state["dispatched"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # vb01
    if path == "/api/vb01/pin" and sc == "apex_vb01_canvas_chart_icon_seeded":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        try:
            cx = float(data.get("x"))
            cy = float(data.get("y"))
        except Exception:
            return app.json_response(400, {"error": "invalid_coordinates"})
        px, py = app.expected["peak_xy"]
        hit = math.hypot(cx - px, cy - py) <= _CHART_PIN_TOLERANCE
        app.state["peak_click_hit"] = hit
        app.state["peak_click_xy"] = [round(cx, 1), round(cy, 1)]
        return app.json_response(200, {"status": "pinned", "x": round(cx, 1), "y": round(cy, 1)})

    if path == "/api/vb01/clear-pin" and sc == "apex_vb01_canvas_chart_icon_seeded":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        app.state["peak_click_hit"] = False
        app.state["peak_click_xy"] = None
        return app.json_response(200, {"status": "cleared"})

    if path == "/api/vb01/icon" and sc == "apex_vb01_canvas_chart_icon_seeded":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        slot = str(data.get("slot"))
        action = app.expected["slot_map"].get(slot)
        if not action:
            return app.json_response(400, {"error": "unknown_slot"})
        actions = list(app.state.get("icon_actions") or [])
        actions.append(action)
        app.state["icon_actions"] = actions[-60:]
        return app.json_response(200, {"status": "applied", "count": len(app.state["icon_actions"])})

    if path == "/api/vb01/submit" and sc == "apex_vb01_canvas_chart_icon_seeded":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        val = _int_or_none(data.get("value"))
        rec = _receipt(sc, app.active_seed)
        app.state["report"] = {
            "series": str(data.get("series") or "").strip(),
            "hour": str(data.get("hour") or "").strip(),
            "value": val,
        }
        app.state["submitted"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    # vb02
    if path == "/api/vb02/submit" and sc == "apex_vb02_visual_layout_contrast_seeded":
        app.record_write_attestation(headers, path)
        if app.state.get("submitted"):
            return app.json_response(409, {"error": "already_submitted"})
        defects = data.get("layout_defects") or []
        reds = data.get("red_led_widgets") or []
        vw = _int_or_none(data.get("viewport_width"))
        rec = _receipt(sc, app.active_seed)
        app.state["layout_defects"] = sorted(set(str(x) for x in defects))
        app.state["red_led_widgets"] = sorted(set(str(x) for x in reds))
        app.state["viewport_width"] = vw if vw is not None else 9999
        app.state["submitted"] = True
        app.state["receipt"] = rec
        return app.json_response(200, {"status": "recorded", "receipt": rec})

    return app.json_response(404, {"error": "unknown_vision_endpoint"})
