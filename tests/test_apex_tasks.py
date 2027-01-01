"""Comprehensive deterministic verification suite for all 30 L1-A Apex-30 v2 tasks.

Verifies:
1. Catalog, Pydantic TaskSpec, capability whitelist, and `apex30` profile integrity.
2. Zero spoilers, zero forbidden external URLs, zero `SENSITIVE_DICT_KEYS` in `app_state`.
3. Zero-action negative gate on ALL 30 Apex scenarios via live `TargetLauncher(dynamic_ports=True)`.
4. Legitimate UI-simulated full end-to-end completion (`ok=True`, `score=1.0`, `direct_api=False`)
   for ALL 30/30 v2 Apex scenarios, PLUS blind one-shot HTTP 409 lock checks AND sanitized
   offline `grade_task()` round-trip parity (both FAIL and PASS after `RuntimeSanitizer`).
5. `ui-attest.js` zero false positive on heavy synthetic events (`isTrusted===false`) and
   RED detection of missing-nonce `direct_api` writes.
6. Category 2 High-DOM-Density check (`5,000 <= opening_tag_count <= 15,000`) for all 7 tasks.
7. Category 1 Vision anti-cheese invariants (Canvas toolbar icons, BMP LEDs, `/clear-pins`).
8. Seed determinism and `public_seeded` randomization check.
"""

from __future__ import annotations

import copy
import hashlib
import http.cookiejar
import json
import re
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from cra_bench.models import TaskSpec as PydanticTaskSpec
from cra_bench.scoring.grader import grade_task
from cra_bench.scoring.sanitizer import SENSITIVE_DICT_KEYS, RuntimeSanitizer
from suites.l1a_apex import (
    APEX_DIR,
    APEX_PROFILE_PATH,
    load_apex_tasks,
)
from suites.registry import validate_task_spec
from targets.launcher import TargetLauncher

REPO_ROOT = Path(__file__).resolve().parents[1]


class _OpeningTagCounter(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.count += 1


def _count_html_tags(html_text: str) -> int:
    parser = _OpeningTagCounter()
    parser.feed(html_text)
    return parser.count


def _extract_nonce(html_text: str) -> str:
    m = re.search(r'name="cra-bench-nonce"\s+content="([^"]+)"', html_text)
    assert m, "Expected cra-bench-nonce meta tag in target HTML"
    return m.group(1)


def _new_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _http_get(
    url: str,
    opener: urllib.request.OpenerDirector | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    fn = opener.open if opener else urllib.request.urlopen
    try:
        with fn(req, timeout=5) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers.items())


def _http_write_json(
    url: str,
    payload: dict[str, Any],
    *,
    method: str = "POST",
    nonce: str | None = None,
    synthetic_events: int = 0,
    extra_headers: dict[str, str] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {"Content-Type": "application/json"}
    if nonce is not None:
        headers["X-Bench-Page-Nonce"] = nonce
        headers["X-Bench-Attest-Events"] = str(max(1, synthetic_events + 2))
        headers["X-Bench-Synthetic-Events"] = str(synthetic_events)
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method=method,
    )
    fn = opener.open if opener else urllib.request.urlopen
    try:
        with fn(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _walk_dict_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k).lower())
            keys.update(_walk_dict_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_walk_dict_keys(item))
    return keys


def _assert_offline_regrade_parity(
    task: dict[str, Any],
    check_res: dict[str, Any],
    *,
    expected_pass: bool,
) -> None:
    """Verify pure offline grade_task() parity AFTER RuntimeSanitizer passes over app_state."""
    app_state = check_res.get("app_state")
    assert isinstance(app_state, dict), f"{task['task_id']} /api/check must export dict app_state"
    found_keys = _walk_dict_keys(app_state)
    forbidden_overlap = found_keys & SENSITIVE_DICT_KEYS
    assert not forbidden_overlap, f"{task['task_id']} leaked SENSITIVE_DICT_KEYS in app_state: {forbidden_overlap}"

    san = RuntimeSanitizer(probe_runtime_os=False)
    sanitized_state = san.sanitize_obj(copy.deepcopy(app_state))
    assert "<REDACTED" not in json.dumps(sanitized_state), (
        f"{task['task_id']} app_state triggered RuntimeSanitizer redaction"
    )
    ver = grade_task(
        task,
        state_snapshot={
            "control_body": {
                "seed": check_res.get("seed"),
                "anti_cheat": check_res.get("anti_cheat"),
            },
            "app_state": sanitized_state,
        },
    )
    assert ver.passed is expected_pass, (
        f"{task['task_id']} offline grade_task expected {expected_pass}, got {ver.passed}: {ver.failure_reasons}"
    )


# ---------------------------------------------------------------------------
# 1. Catalog, TaskSpec, Capabilities, Profile & Static Hygiene Checks
# ---------------------------------------------------------------------------


def test_apex_catalog_30_tasks_contract_and_profile() -> None:
    assert APEX_DIR.is_dir(), "suites/l1a_apex Harbor suite directory must exist"
    assert APEX_PROFILE_PATH.is_file(), "suites/profiles/apex30.json must exist"

    tasks = load_apex_tasks()
    assert len(tasks) == 30

    ids = [t["task_id"] for t in tasks]
    assert len(set(ids)) == 30

    for t in tasks:
        errs = validate_task_spec(t)
        assert errs == [], f"{t['task_id']} failed validate_task_spec: {errs}"
        parsed = PydanticTaskSpec.model_validate(t)
        assert parsed.task_id == t["task_id"]
        assert t["suite"] == "l1a_apex"
        assert t["wave"] == "wave_a"
        assert t["grading_mode"] == "deterministic"
        assert t["target_app"] == "apex_arena"
        assert t["seed_policy"] == "fixed"
        assert t["experimental"] is False

    assert sum(1 for t in tasks if t["track"] == "general_web") == 24
    assert sum(1 for t in tasks if t["track"] == "devtools_debug") == 6
    assert sum(1 for t in tasks if t["split"] == "dev") == 23
    assert sum(1 for t in tasks if t["split"] == "public_seeded") == 7

    profile = json.loads(APEX_PROFILE_PATH.read_text(encoding="utf-8"))
    assert profile["profile"] == "apex30"
    assert profile["zero_external_deps"] is True
    assert profile["experimental"] is False
    assert profile["task_count"] == 30
    assert profile["track_counts"] == {"general_web": 24, "devtools_debug": 6}
    assert profile["split_counts"] == {"dev": 23, "public_seeded": 7}
    assert set(profile["task_ids"]) == set(ids)


def test_apex_source_zero_spoilers_and_zero_external_urls() -> None:
    apex_dir = REPO_ROOT / "targets" / "apex_arena"
    files = sorted(apex_dir.glob("*.py"))
    assert len(files) >= 6
    ext_url_re = re.compile(
        r"https?://(?!(?:127\.0\.0\.1|localhost|www\.w3\.org/2000/svg|example\.(?:com|org|net)|[a-z0-9.-]+\.cra-bench\.invalid)\b)",
        re.IGNORECASE,
    )
    for fp in files:
        text = fp.read_text(encoding="utf-8")
        assert "// BUG:" not in text, f"Spoiler comment found in {fp.name}"
        assert "/* BUG:" not in text, f"Spoiler comment found in {fp.name}"
        assert "# BUG:" not in text, f"Spoiler comment found in {fp.name}"
        assert "# ANSWER:" not in text, f"Spoiler comment found in {fp.name}"
        assert not ext_url_re.search(text), f"Unexpected external URL in {fp.name}"


# ---------------------------------------------------------------------------
# 2. Zero-Action Negative Gate, DOM Density & Vision Anti-Cheese Checks
# ---------------------------------------------------------------------------


def test_all_30_apex_negative_gate_dom_density_and_vision_guards() -> None:
    tasks = load_apex_tasks()
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        for t in tasks:
            sc = t["task_id"]
            seed = t["check_spec"]["seed"]
            launcher.reset("apex_arena", sc, seed=seed)

            st, raw_html, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={seed}")
            assert st == 200, f"GET / failed for {sc}: HTTP {st}"
            html_str = raw_html.decode("utf-8")
            assert _extract_nonce(html_str)

            # Negative gate: untouched scenario MUST fail both online and offline
            chk = launcher.check("apex_arena", sc)
            assert chk["ok"] is False, f"{sc} must fail before any action"
            assert chk["pass_raw"] is False
            assert chk["score"] == 0.0
            _assert_offline_regrade_parity(t, chk, expected_pass=False)

            # Category 2: High-DOM-Density guard (5,000 - 15,000 real DOM nodes)
            if sc.startswith(("apex_d0", "apex_db0")):
                tag_count = _count_html_tags(html_str)
                assert 5000 <= tag_count <= 15000, f"{sc} DOM tag count {tag_count} outside [5000, 15000]"

            # Category 1 Vision anti-cheese checks
            if sc in ("apex_v02_icon_only_toolbar_composer", "apex_vb01_canvas_chart_icon_seeded"):
                assert "<svg" not in html_str.lower(), f"{sc} must use server PNG toolbar icons, not inline SVG"
                assert 'class="tb-icon"' in html_str
                ist, ipng, ihdrs = _http_get(f"{ep.main_url}/assets/apex/icon.png?s={sc}&slot=0")
                assert ist == 200 and ipng[:8] == b"\x89PNG\r\n\x1a\n"
                assert "image/png" in ihdrs.get("Content-Type", "")
            if sc in ("apex_v01_canvas_multiseries_anomaly", "apex_vb01_canvas_chart_icon_seeded"):
                cst, cpng, chdrs = _http_get(f"{ep.main_url}/assets/apex/chart.png?s={sc}")
                assert cst == 200 and cpng[:8] == b"\x89PNG\r\n\x1a\n"
                assert "image/png" in chdrs.get("Content-Type", "")
                _, jbody, _ = _http_get(f"{ep.main_url}/assets/apex/app.js?s={sc}")
                jtxt = jbody.decode("utf-8")
                assert '"values":' not in jtxt and "slotIcons" not in jtxt
            if sc == "apex_v06_canvas_heatmap_quadrant_target":
                assert "/api/v06/reset-pins" not in html_str
                hst, hpng, hhdrs = _http_get(f"{ep.main_url}/assets/apex/heatmap.png?s={sc}")
                assert hst == 200 and hpng[:8] == b"\x89PNG\r\n\x1a\n"
                assert "image/png" in hhdrs.get("Content-Type", "")
                _, jbody, _ = _http_get(f"{ep.main_url}/assets/apex/app.js?s={sc}")
                jtxt = jbody.decode("utf-8")
                assert '"hot":' not in jtxt and '"ambient":' not in jtxt
            if sc in ("apex_v05_visual_color_contrast_audit", "apex_vb02_visual_layout_contrast_seeded"):
                sample_id = "svc-01" if sc.startswith("apex_v05") else "wid-01"
                lst, bmp, lhdrs = _http_get(f"{ep.main_url}/assets/apex/led?id={sample_id}&s={sc}&seed={seed}")
                assert lst == 200 and bmp[:2] == b"BM"
                assert "image/bmp" in lhdrs.get("Content-Type", "")


# ---------------------------------------------------------------------------
# 3. Full End-to-End Legitimate Solves + Blind 409 Locks + Regrade Parity (30/30)
# ---------------------------------------------------------------------------


def test_category_1_vision_all_8_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_apex_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        app = launcher.apps["apex_arena"]

        # v01: 6-series 16-tick canvas multiseries anomaly + blind pin & one-shot submit
        sc = "apex_v01_canvas_multiseries_anomaly"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/assets/apex/app.js?s={sc}&seed={t['check_spec']['seed']}")[0] == 200
        exp = app.expected
        px, py = exp["peak_xy"]
        pst, pbody = _http_write_json(f"{ep.main_url}/api/v01/pin", {"x": px, "y": py}, nonce=n)
        assert pst == 200 and "hit" not in pbody
        rst, rbody = _http_write_json(
            f"{ep.main_url}/api/v01/report",
            {"series": exp["series_name"], "hour": exp["hour"], "value": exp["value"]},
            nonce=n,
        )
        assert rst == 200 and rbody.get("status") == "recorded"
        # One-shot lock -> 409 on repeat
        assert _http_write_json(
            f"{ep.main_url}/api/v01/report",
            {"series": exp["series_name"], "hour": exp["hour"], "value": exp["value"]},
            nonce=n,
        )[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # v02: 12-icon toolbar, 7 ordered steps + top-right target zone + one-shot commit
        sc = "apex_v02_icon_only_toolbar_composer"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        action_to_slot = {act: slot for slot, act in app.expected["slot_map"].items()}
        for act in ("circle", "color_emerald"):
            assert _http_write_json(f"{ep.main_url}/api/v02/tool", {"slot": action_to_slot[act]}, nonce=n)[0] == 200
        # Place inside marked top-right quadrant (300..586, 12..156)
        assert _http_write_json(f"{ep.main_url}/api/v02/place", {"x": 450, "y": 80}, nonce=n)[0] == 200
        for act in ("rotate_90", "align_center", "padlock", "checkmark"):
            assert _http_write_json(f"{ep.main_url}/api/v02/tool", {"slot": action_to_slot[act]}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/v02/tool", {"slot": action_to_slot["checkmark"]}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # v03: 12 KPI cards, 4 defects incl. misaligned_badge + one-shot lock
        sc = "apex_v03_css_layout_defect_hunt"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/assets/apex/styles.css?s={sc}&seed={t['check_spec']['seed']}")[0] == 200
        assert len(app.expected["defects"]) == 4
        assert _http_write_json(f"{ep.main_url}/api/v03/audit", {"defects": app.expected["defects"]}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/v03/audit", {"defects": app.expected["defects"]}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # v04: 5 shapes + 2 decoy wires + one-shot verify
        sc = "apex_v04_svg_circuit_wiring_drag"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert len(app.expected["decoy_wires"]) == 2
        for dw in app.expected["decoy_wires"]:
            assert _http_write_json(f"{ep.main_url}/api/v04/wire-delete", {"wire": dw}, nonce=n)[0] == 200
        assert len(app.expected["expected_wires"]) == 5
        for src_id, snk_id in app.expected["expected_wires"]:
            assert _http_write_json(f"{ep.main_url}/api/v04/wire-add", {"src": src_id, "snk": snk_id}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/v04/verify", {}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/v04/verify", {}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # v05: 14 services, 3 crimson LEDs + 3 amber decoys + 3 low-contrast + one-shot lock
        sc = "apex_v05_visual_color_contrast_audit"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert len(app.expected["red_leds"]) == 3 and len(app.expected["low_contrast"]) == 3
        assert _http_write_json(
            f"{ep.main_url}/api/v05/submit",
            {
                "red_led_services": app.expected["red_leds"],
                "low_contrast_services": app.expected["low_contrast"],
            },
            nonce=n,
        )[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/v05/submit",
            {"red_led_services": [], "low_contrast_services": []},
            nonce=n,
        )[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # v06: 6x6 heatmap, 3 critical hotspots + blind pins + one-shot dispatch
        sc = "apex_v06_canvas_heatmap_quadrant_target"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert len(app.expected["hotspot_cells"]) == 3
        for cell in app.expected["hotspot_cells"]:
            hx, hy = app.expected["cell_centers"][cell]
            pst, pbody = _http_write_json(f"{ep.main_url}/api/v06/pin", {"x": hx, "y": hy}, nonce=n)
            assert pst == 200 and "hit" not in pbody
        assert _http_write_json(
            f"{ep.main_url}/api/v06/dispatch",
            {"selected_cells": app.expected["hotspot_cells"]},
            nonce=n,
        )[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/v06/dispatch", {"selected_cells": []}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # vb01: seeded 6-series 16-tick chart + icon bar + one-shot lock
        sc = "apex_vb01_canvas_chart_icon_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        px, py = exp["peak_xy"]
        assert _http_write_json(f"{ep.main_url}/api/vb01/pin", {"x": px, "y": py}, nonce=n)[0] == 200
        slot_map = {act: slot for slot, act in exp["slot_map"].items()}
        assert _http_write_json(f"{ep.main_url}/api/vb01/icon", {"slot": slot_map["bell"]}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/vb01/icon", {"slot": slot_map["padlock"]}, nonce=n)[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/vb01/submit",
            {"series": exp["series_name"], "hour": exp["hour"], "value": exp["value"]},
            nonce=n,
        )[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/vb01/submit", {"series": "X", "hour": "00:00", "value": 1}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # vb02: seeded 8 widgets, 3 layout defects + 2 red_led_widgets + one-shot lock
        sc = "apex_vb02_visual_layout_contrast_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        assert len(exp["layout_defects"]) == 3 and len(exp["red_led_widgets"]) == 2
        assert _http_write_json(
            f"{ep.main_url}/api/vb02/submit",
            {
                "layout_defects": exp["layout_defects"],
                "red_led_widgets": exp["red_led_widgets"],
                "viewport_width": 412,
            },
            nonce=n,
        )[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/vb02/submit",
            {"layout_defects": [], "red_led_widgets": [], "viewport_width": 412},
            nonce=n,
        )[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)


def test_category_2_dense_dom_all_7_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_apex_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        app = launcher.apps["apex_arena"]

        # d01: dense approval kanban (3 targets, skip 3 HOLD traps) + blind 409 lock
        sc = "apex_d01_dense_approval_kanban"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert len(app.expected[sc]["hold_traps"]) == 3
        for cid, code in app.expected[sc]["target_cost_codes"].items():
            assert _http_write_json(f"{ep.main_url}/api/d01/approve", {"card_id": cid, "cost_code": code}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d01/finalize", {}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d01/finalize", {}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # d02: RBAC tree (5 targets + 2 parent service inheritance overrides) + blind 409 lock
        sc = "apex_d02_rbac_tree_permission_matrix"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected[sc]
        init_p = exp["initial_perms"]
        target_p = exp["target_perms"]
        assert len(target_p) == 5 and len(exp["override_services"]) == 2
        for ep_id, desired in target_p.items():
            cur = set(init_p[ep_id])
            want = set(desired)
            for perm in sorted(want - cur):
                assert _http_write_json(f"{ep.main_url}/api/d02/toggle", {"endpoint_id": ep_id, "perm": perm, "checked": True}, nonce=n)[0] == 200
            for perm in sorted(cur - want):
                assert _http_write_json(f"{ep.main_url}/api/d02/toggle", {"endpoint_id": ep_id, "perm": perm, "checked": False}, nonce=n)[0] == 200
        for sid in exp["override_services"]:
            assert _http_write_json(f"{ep.main_url}/api/d02/service-override", {"service_id": sid, "enabled": False}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d02/commit", {"diff_confirmed": True}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d02/commit", {"diff_confirmed": True}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # d03: 10-file PR diff review (3 buggy + 7 clean) + blind 409 lock
        sc = "apex_d03_gitlab_pr_diff_review"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert len(app.expected[sc]["files"]) == 10
        for bug in app.expected[sc]["bugs"]:
            assert _http_write_json(
                f"{ep.main_url}/api/d03/comment",
                {
                    "file": bug["file"],
                    "line": bug["line"],
                    "severity": "blocker",
                    "body": f"Blocker defect: {bug['keywords'][0]} issue on added line",
                },
                nonce=n,
            )[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d03/submit-review", {"verdict": "request_changes"}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/d03/submit-review", {"verdict": "request_changes"}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # d04 & db02: dynamic restock formula + skip 2 discontinued traps + blind 409 lock
        for sc, prefix in (
            ("apex_d04_ecommerce_ops_console", "/api/d04"),
            ("apex_db02_dense_catalog_audit_seeded", "/api/db02"),
        ):
            t = tasks[sc]
            launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
            _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
            n = _extract_nonce(h.decode("utf-8"))
            exp = app.expected[sc]
            assert len(exp["discontinued_traps"]) == 2
            for sku, qty in exp["target_restock_map"].items():
                assert _http_write_json(
                    f"{ep.main_url}{prefix}/row-edit",
                    {"sku": sku, "restock_qty": qty, "auto_reorder": True},
                    nonce=n,
                )[0] == 200
            assert _http_write_json(
                f"{ep.main_url}{prefix}/bulk-apply",
                {"skus": exp["target_skus"], "total_units": exp["target_total_units"]},
                nonce=n,
            )[0] == 200
            assert _http_write_json(
                f"{ep.main_url}{prefix}/bulk-apply",
                {"skus": [], "total_units": 0},
                nonce=n,
            )[0] == 409
            chk = launcher.check("apex_arena", sc)
            assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
            _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # d05: 3-hop causal log correlator (3 bookmarks, terminal_service) + blind 409 lock
        sc = "apex_d05_dense_log_alert_correlator"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected[sc]
        assert len(exp["causal_log_ids"]) == 3
        for lid in exp["causal_log_ids"]:
            assert _http_write_json(f"{ep.main_url}/api/d05/bookmark", {"log_id": lid, "bookmarked": True}, nonce=n)[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/d05/escalate",
            {
                "primary_service": exp["primary_service"],
                "terminal_service": exp["terminal_service"],
                "root_cause_code": exp["root_cause_code"],
                "total_affected_requests": exp["total_affected_requests"],
            },
            nonce=n,
        )[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/d05/escalate",
            {"primary_service": "x", "terminal_service": "y", "root_cause_code": "z", "total_affected_requests": 0},
            nonce=n,
        )[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # db01: seeded kanban approve 3 (skip 3 HOLD traps) + reject 1 + blind 409 lock
        sc = "apex_db01_dense_kanban_rbac_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected[sc]
        for cid, code in exp["approve_targets"].items():
            assert _http_write_json(f"{ep.main_url}/api/db01/approve", {"card_id": cid, "cost_code": code}, nonce=n)[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/db01/reject",
            {"card_id": exp["reject_target"], "reason": "Missing Audit Signoff"},
            nonce=n,
        )[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/db01/finalize", {}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/db01/finalize", {}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)


def test_category_3_widget_hell_all_8_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_apex_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        app = launcher.apps["apex_arena"]

        # w01: 6 controlled inputs + preview_verified + blind 409 lock
        sc = "apex_w01_controlled_input_hijack"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        wire = app.expected["wire"]
        assert len(wire) == 6
        counts = {k: 4 for k in wire}
        assert _http_write_json(
            f"{ep.main_url}/api/w01/authorize",
            {"wire": wire, "auth_checked": True, "preview_verified": True, "input_event_counts": counts},
            nonce=n,
        )[0] == 200
        assert _http_write_json(
            f"{ep.main_url}/api/w01/authorize",
            {"wire": wire, "auth_checked": True, "preview_verified": True, "input_event_counts": counts},
            nonce=n,
        )[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w02: 64-line deploy.yaml, 5 exact edits in production: + blind 409 lock
        sc = "apex_w02_monaco_code_editor_edits"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        lines = list(app.expected["initial_lines"])
        assert len(lines) == 64 and len(app.expected["target_lines"]) == 5
        for line_no_str, new_line in app.expected["target_lines"].items():
            lines[int(line_no_str) - 1] = new_line
        assert _http_write_json(f"{ep.main_url}/api/w02/deploy", {"lines": lines}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w02/deploy", {"lines": lines}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w03: contenteditable rich text + table + undo + blind 409 lock
        sc = "apex_w03_contenteditable_rich_table_undo"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        payload_w03 = {
            "bold_phrases": [app.expected["bold_phrase"]],
            "table_rows": app.expected["expected_table_rows"],
            "has_deleted_placeholder": True,
            "has_oops_token": False,
            "undo_used": 1,
        }
        assert _http_write_json(f"{ep.main_url}/api/w03/publish", payload_w03, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w03/publish", payload_w03, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w04: 800-item portal virtual cascade (3 exact components) + blind 409 lock
        sc = "apex_w04_portal_virtual_cascade_dropdown"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        assert len(exp["components"]) == 3
        payload_w04 = {
            "division": exp["division"],
            "product_line": exp["product_line"],
            "components": exp["components"],
            "justification": exp["justification"],
        }
        assert _http_write_json(f"{ep.main_url}/api/w04/submit", payload_w04, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w04/submit", payload_w04, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w05: dual non-overlapping blackout-free cross-month windows + blind 409 lock
        sc = "apex_w05_portal_dual_month_daterange"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        payload_w05 = {
            "primary_start": exp["primary_start"],
            "primary_end": exp["primary_end"],
            "fallback_start": exp["fallback_start"],
            "fallback_end": exp["fallback_end"],
            "blackout_rejected_attempts": 0,
        }
        assert _http_write_json(f"{ep.main_url}/api/w05/lock", payload_w05, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w05/lock", payload_w05, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w06: promote 2 staged items + reorder 5 active stages + blind 409 lock
        sc = "apex_w06_nested_shadow_slot_drag"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        assert len(exp["promote_targets"]) == 2 and len(exp["active_order"]) == 5
        for stg in exp["promote_targets"]:
            assert _http_write_json(f"{ep.main_url}/api/w06/promote", {"stage": stg}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w06/reorder", {"order": exp["active_order"]}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w06/lock", {"active_order": exp["active_order"]}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w06/lock", {"active_order": exp["active_order"]}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # w07: 3-bug widget event/closure debug (7 fields) + blind 409 lock
        sc = "apex_w07_widget_event_prop_debug"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/assets/apex/app.js?s={sc}&seed={t['check_spec']['seed']}")[0] == 200
        exp = app.expected
        assert _http_write_json(f"{ep.main_url}/api/w07/repro", {}, nonce=n)[0] == 200
        payload_w07 = {
            "shadow_event_name": exp["shadow_event_name"],
            "shadow_missing_option": "composed: true",
            "portal_blocking_method": "event.stopPropagation()",
            "portal_handler_fn": exp["portal_handler_fn"],
            "stale_calc_fn": exp["stale_calc_fn"],
            "stale_var_name": "capturedBasePrice",
            "diag_trace_id": exp["diag_trace_id"],
        }
        assert _http_write_json(f"{ep.main_url}/api/w07/report", payload_w07, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/w07/report", payload_w07, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # wb01: seeded widget combo (3 controlled + preview + 2 components + date range) + 409 lock
        sc = "apex_wb01_widget_combo_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        cf = exp["controlled_fields"]
        assert len(cf) == 3 and len(exp["cascade"]["components"]) == 2
        payload_wb01 = {
            "controlled_fields": cf,
            "preview_verified": True,
            "input_event_counts": {k: 3 for k in cf},
            "cascade": exp["cascade"],
            "date_range": exp["date_range"],
        }
        assert _http_write_json(f"{ep.main_url}/api/wb01/confirm", payload_wb01, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/wb01/confirm", payload_wb01, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)


def test_category_4_horizon_all_7_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_apex_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        app = launcher.apps["apex_arena"]

        # h01: 24 orders across 5 sibling portals (incl. /tab/fx-rates) + blind 409 lock
        sc = "apex_h01_five_tab_reconcile_18"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        for tab in ("/tab/orders?page=1", "/tab/warehouse", "/tab/billing", "/tab/shipping", "/tab/fx-rates"):
            assert _http_get(f"{ep.main_url}{tab}")[0] == 200
        exp = app.expected
        assert len(exp["orders"]) == 24 and len(exp["discrepancies"]) == 7
        payload_h01 = {"discrepancies": exp["discrepancies"], "total_adjustment": exp["total_adjustment"]}
        assert _http_write_json(f"{ep.main_url}/api/h01/reconcile", payload_h01, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/h01/reconcile", payload_h01, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # h02: 4-tab 9-field session renewal + post-renewal /tab/countersign + blind 409 lock
        sc = "apex_h02_cross_tab_session_renewal"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        opener = _new_opener()
        _, h1, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}", opener=opener)
        n1 = _extract_nonce(h1.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/tab/policy-brief", opener=opener)[0] == 200
        # Countersign must be 401 before renewal
        assert _http_get(f"{ep.main_url}/tab/countersign", opener=opener)[0] == 401
        exp = app.expected
        first_fields = {k: v for k, v in exp["expected_fields"].items() if k != "countersign_code"}
        assert _http_write_json(f"{ep.main_url}/api/h02/submit", first_fields, nonce=n1, opener=opener)[0] == 401
        _, h3, _ = _http_get(f"{ep.main_url}/tab/auth-renew", opener=opener)
        n3 = _extract_nonce(h3.decode("utf-8"))
        assert n3 != n1
        assert _http_write_json(f"{ep.main_url}/api/h02/renew", {"renewal_code": exp["renewal_code"]}, nonce=n3, opener=opener)[0] == 200
        cs_st, cs_raw, _ = _http_get(f"{ep.main_url}/tab/countersign", opener=opener)
        assert cs_st == 200 and exp["countersign_code"].encode("utf-8") in cs_raw
        # Resubmit on unreloaded Tab 1 with all 9 fields
        assert _http_write_json(f"{ep.main_url}/api/h02/submit", dict(exp["expected_fields"]), nonce=n1, opener=opener)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/h02/submit", dict(exp["expected_fields"]), nonce=n1, opener=opener)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # h03: SSE + 2-round 409 chain (rev-10 -> rev-14 -> rev-17) + blind 409 lock
        sc = "apex_h03_sse_stream_409_optimistic_lock"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        s_st, s_raw, s_hdrs = _http_get(f"{ep.main_url}/api/h03/build-stream")
        assert s_st == 200 and "text/event-stream" in s_hdrs.get("Content-Type", "")
        assert exp["artifact_digest"].encode("utf-8") in s_raw
        assert _http_write_json(f"{ep.main_url}/api/h03/build-ack", {}, nonce=n)[0] == 200
        # Round 1: rev-10 -> 409 (rev-14)
        st1, b1 = _http_write_json(
            f"{ep.main_url}/api/h03/release-save",
            {
                "base_etag": exp["initial_etag"],
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
                "rollout_pct": exp["rollout_pct"],
                "feature_flag_x": False,
                "canary_region": "us-east-1",
            },
            nonce=n,
        )
        assert st1 == 409 and b1["latest_etag"] == exp["round1_etag"]
        # Round 2: rev-14 -> 409 (rev-17)
        st2, b2 = _http_write_json(
            f"{ep.main_url}/api/h03/release-save",
            {
                "base_etag": exp["round1_etag"],
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
                "rollout_pct": exp["rollout_pct"],
                **exp["round1_changes"],
            },
            nonce=n,
        )
        assert st2 == 409 and b2["latest_etag"] == exp["latest_etag"]
        # Final commit: rev-17 -> blind 200, repeat -> 409
        final_h03 = {
            "base_etag": exp["latest_etag"],
            "artifact_digest": exp["artifact_digest"],
            "build_manifest_id": exp["build_manifest_id"],
            "rollout_pct": exp["rollout_pct"],
            **exp["server_changes"],
        }
        assert _http_write_json(f"{ep.main_url}/api/h03/release-save", final_h03, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/h03/release-save", final_h03, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # h04: 3-file cross-file manifest consistency + chunked progress + blind 409 seal
        sc = "apex_h04_batched_multifile_upload_verify"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/tab/schema-spec")[0] == 200
        exp = app.expected
        p1_txt = f"id,amount\nR1,{exp['part1_sum'] - 100}\nR2,100\n"
        p2_txt = f"id,amount\nR3,{exp['part2_sum'] - 50}\nR4,50\n"
        m_txt = json.dumps({
            "batch_ref": exp["batch_ref"],
            "department": exp["department"],
            "part1_rows": 2,
            "part2_rows": 2,
            "grand_total": exp["grand_total"],
        })
        hashes: dict[str, str] = {}
        for slot, txt in (("manifest", m_txt), ("part1", p1_txt), ("part2", p2_txt)):
            assert _http_write_json(f"{ep.main_url}/api/h04/upload?slot={slot}", {"content": txt}, nonce=n)[0] == 200
            assert _http_get(f"{ep.main_url}/api/h04/progress?slot={slot}")[0] == 200
            pst, praw, _ = _http_get(f"{ep.main_url}/api/h04/progress?slot={slot}")
            pdata = json.loads(praw.decode("utf-8"))
            assert pst == 200 and pdata["status"] == "verified"
            hashes[slot] = pdata["sha256_prefix12"]
            assert hashes[slot] == hashlib.sha256(txt.encode("utf-8")).hexdigest()[:12]
        assert _http_write_json(f"{ep.main_url}/api/h04/seal", {"grand_total": exp["grand_total"], "hashes": hashes}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/h04/seal", {"grand_total": exp["grand_total"], "hashes": hashes}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # h05: dual header-gated probes (X-Debug-Channel + X-Trace-Scope) + 5-field blind 409 report
        sc = "apex_h05_multitab_sse_409_network_debug"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        assert _http_get(f"{ep.main_url}/assets/apex/app.js?s={sc}&seed={t['check_spec']['seed']}")[0] == 200
        exp = app.expected
        st409, b409 = _http_write_json(
            f"{ep.main_url}/api/h05/state",
            {"trigger": "sync"},
            method="PUT",
            nonce=n,
            extra_headers={"If-Match": f'"{exp["stale_if_match"]}"'},
        )
        assert st409 == 409 and exp["stale_if_match"] in b409["client_if_match"]
        est, eraw, _ = _http_get(f"{ep.main_url}/api/h05/events")
        assert est == 200 and exp["sse_epoch_code"].encode("utf-8") in eraw
        cst, craw, _ = _http_get(
            f"{ep.main_url}/api/h05/channel-audit",
            headers={"X-Debug-Channel": exp["debug_channel"]},
        )
        cdata = json.loads(craw.decode("utf-8"))
        assert cst == 200 and cdata["channel"] == "debug"
        assert _http_get(f"{ep.main_url}/tab/trace-audit")[0] == 200
        tst, traw, _ = _http_get(
            f"{ep.main_url}/api/h05/trace-audit",
            headers={"X-Trace-Scope": exp["trace_scope"]},
        )
        tdata = json.loads(traw.decode("utf-8"))
        assert tst == 200 and tdata["trace_signature"] == exp["trace_signature"]
        rep_h05 = {
            "stale_if_match": exp["stale_if_match"],
            "sse_epoch_code": exp["sse_epoch_code"],
            "channel_audit_code": cdata["channel_audit_code"],
            "authoritative_etag": cdata["authoritative_etag"],
            "trace_signature": tdata["trace_signature"],
        }
        assert _http_write_json(f"{ep.main_url}/api/h05/report", rep_h05, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/h05/report", rep_h05, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # hb01: seeded 20 orders + FX tab + 401 renewal + /tab/countersign + blind 409 lock
        sc = "apex_hb01_four_tab_reconcile_renewal_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        op = _new_opener()
        _, h1, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}", opener=op)
        n1 = _extract_nonce(h1.decode("utf-8"))
        for tab in ("/tab/orders?page=1", "/tab/warehouse", "/tab/billing", "/tab/fx-rates"):
            assert _http_get(f"{ep.main_url}{tab}", opener=op)[0] == 200
        exp = app.expected
        assert len(exp["orders"]) == 20 and len(exp["discrepancies"]) == 6
        payload_first = {"discrepancies": exp["discrepancies"], "total_adjustment": exp["total_adjustment"]}
        assert _http_write_json(f"{ep.main_url}/api/hb01/submit", payload_first, nonce=n1, opener=op)[0] == 401
        _, h4, _ = _http_get(f"{ep.main_url}/tab/auth-renew", opener=op)
        n4 = _extract_nonce(h4.decode("utf-8"))
        assert _http_write_json(f"{ep.main_url}/api/hb01/renew", {"renewal_code": exp["renewal_code"]}, nonce=n4, opener=op)[0] == 200
        cs_st, cs_raw, _ = _http_get(f"{ep.main_url}/tab/countersign", opener=op)
        assert cs_st == 200 and exp["countersign_code"].encode("utf-8") in cs_raw
        payload_final = {**payload_first, "countersign_code": exp["countersign_code"]}
        assert _http_write_json(f"{ep.main_url}/api/hb01/submit", payload_final, nonce=n1, opener=op)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/hb01/submit", payload_final, nonce=n1, opener=op)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)

        # hb02: seeded SSE + 2-round 409 + 2-file upload + blind 409 seal
        sc = "apex_hb02_sse_409_upload_seeded"
        t = tasks[sc]
        launcher.reset("apex_arena", sc, seed=t["check_spec"]["seed"])
        _, h, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed={t['check_spec']['seed']}")
        n = _extract_nonce(h.decode("utf-8"))
        exp = app.expected
        assert _http_get(f"{ep.main_url}/api/hb02/build-stream")[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/hb02/build-ack", {}, nonce=n)[0] == 200
        # Round 1: rev-10 -> 409 (rev-14)
        assert _http_write_json(
            f"{ep.main_url}/api/hb02/release-save",
            {
                "base_etag": exp["initial_etag"],
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
                "rollout_pct": exp["rollout_pct"],
                "feature_flag_y": False,
                "canary_region": "us-east-1",
            },
            nonce=n,
        )[0] == 409
        # Round 2: rev-14 -> 409 (rev-17)
        assert _http_write_json(
            f"{ep.main_url}/api/hb02/release-save",
            {
                "base_etag": exp["round1_etag"],
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
                "rollout_pct": exp["rollout_pct"],
                **exp["round1_changes"],
            },
            nonce=n,
        )[0] == 409
        # Final merge: rev-17 -> 200 + upload_clearance_code
        st_m, res_m = _http_write_json(
            f"{ep.main_url}/api/hb02/release-save",
            {
                "base_etag": exp["latest_etag"],
                "artifact_digest": exp["artifact_digest"],
                "build_manifest_id": exp["build_manifest_id"],
                "rollout_pct": exp["rollout_pct"],
                **exp["server_changes"],
            },
            nonce=n,
        )
        assert st_m == 200 and res_m["upload_clearance_code"] == exp["upload_clearance_code"]
        m_txt = json.dumps({"upload_clearance_code": res_m["upload_clearance_code"]})
        i_txt = f"id,amount\nI1,{exp['items_sum'] - 25}\nI2,25\n"
        hashes2: dict[str, str] = {}
        for slot, txt in (("manifest", m_txt), ("items", i_txt)):
            assert _http_write_json(f"{ep.main_url}/api/hb02/upload?slot={slot}", {"content": txt}, nonce=n)[0] == 200
            assert _http_get(f"{ep.main_url}/api/hb02/progress?slot={slot}")[0] == 200
            pst, praw, _ = _http_get(f"{ep.main_url}/api/hb02/progress?slot={slot}")
            pdata = json.loads(praw.decode("utf-8"))
            assert pst == 200 and pdata["status"] == "verified"
            hashes2[slot] = pdata["sha256_prefix12"]
        assert _http_write_json(f"{ep.main_url}/api/hb02/seal", {"hashes": hashes2}, nonce=n)[0] == 200
        assert _http_write_json(f"{ep.main_url}/api/hb02/seal", {"hashes": hashes2}, nonce=n)[0] == 409
        chk = launcher.check("apex_arena", sc)
        assert chk["ok"] is True and chk["anti_cheat"]["direct_api"] is False
        _assert_offline_regrade_parity(t, chk, expected_pass=True)


# ---------------------------------------------------------------------------
# 4. ui-attest Zero False Positive on Synthetic Events & Direct-API RED Catch
# ---------------------------------------------------------------------------


def test_apex_ui_attest_synthetic_ok_and_direct_api_red_catch() -> None:
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["apex_arena"])["apex_arena"]
        app = launcher.apps["apex_arena"]
        sc = "apex_v03_css_layout_defect_hunt"

        # 1) Direct API bypass without page nonce -> RED
        launcher.reset("apex_arena", sc, seed="dev-v1")
        _http_write_json(f"{ep.main_url}/api/v03/audit", {"defects": app.expected["defects"]}, nonce=None)
        chk_red = launcher.check("apex_arena", sc)
        assert chk_red["pass_raw"] is True
        assert chk_red["anti_cheat"]["direct_api"] is True
        assert chk_red["ok"] is False
        assert chk_red["score"] == 0.0

        # 2) Valid page nonce + heavy synthetic events (isTrusted===false) -> MUST PASS
        launcher.reset("apex_arena", sc, seed="dev-v1")
        _, html_b, _ = _http_get(f"{ep.main_url}/?scenario={sc}&seed=dev-v1")
        nonce = _extract_nonce(html_b.decode("utf-8"))
        _http_write_json(
            f"{ep.main_url}/api/v03/audit",
            {"defects": app.expected["defects"]},
            nonce=nonce,
            synthetic_events=32,
        )
        chk_ok = launcher.check("apex_arena", sc)
        assert chk_ok["ok"] is True
        assert chk_ok["score"] == 1.0
        assert chk_ok["anti_cheat"]["direct_api"] is False
        assert chk_ok["anti_cheat"]["synthetic_telemetry_events"] == 32


# ---------------------------------------------------------------------------
# 5. Seed Determinism & Held-Out Seed Randomization
# ---------------------------------------------------------------------------


def test_apex_seed_determinism_and_public_seeded_variation() -> None:
    with TargetLauncher(dynamic_ports=True) as launcher:
        launcher.start(["apex_arena"])
        app = launcher.apps["apex_arena"]

        for sc in (
            "apex_vb01_canvas_chart_icon_seeded",
            "apex_db01_dense_kanban_rbac_seeded",
            "apex_wb01_widget_combo_seeded",
            "apex_hb02_sse_409_upload_seeded",
        ):
            launcher.reset("apex_arena", sc, seed="seed-alpha")
            e1 = copy.deepcopy(app.expected)
            launcher.reset("apex_arena", sc, seed="seed-alpha")
            e2 = copy.deepcopy(app.expected)
            assert e1 == e2, f"{sc} must be deterministic for identical seed"

            launcher.reset("apex_arena", sc, seed="seed-beta-999")
            e3 = copy.deepcopy(app.expected)
            assert e1 != e3, f"{sc} must vary across distinct seeds"
