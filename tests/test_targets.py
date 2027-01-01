"""Comprehensive verification suite for Cra Browser Bench targets, L0 engine, and 180-task suites."""

from __future__ import annotations

import hashlib
import http.cookiejar
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from cra_bench.models import TaskSpec as PydanticTaskSpec
from l0.benchmarks import L0_BENCHMARKS
from l0.run_l0 import run_l0_suite
from suites.l1b_webarena.adapter import WebArenaWaveBAdapter
from suites.l1c_real_v2.adapter import EXCLUDED_UPSTREAM_TASKS, REALV2Adapter
from suites.l2_live.gt_snapshot import CLUSTER_WINDOW_S, LiveGroundTruthSnapshotter
from suites.l2c_hybrid.fixtures import HYBRID_BUG_CATALOG, materialize_hybrid_fixture, verify_hybrid_diagnosis
from suites.registry import (
    PROFILES_DIR,
    SUITES_DIR,
    load_all_tasks,
    load_profile,
    load_profile_tasks,
    validate_task_spec,
)
from targets.launcher import APP_REGISTRY, TargetLauncher


def _extract_nonce(html: str) -> str:
    m = re.search(r'name="cra-bench-nonce"\s+content="([^"]+)"', html)
    assert m, "Expected cra-bench-nonce meta tag in target HTML"
    return m.group(1)


def _http_get(url: str, opener: urllib.request.OpenerDirector | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    fn = opener.open if opener else urllib.request.urlopen
    try:
        with fn(req, timeout=5) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers.items())


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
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
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    fn = opener.open if opener else urllib.request.urlopen
    try:
        with fn(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# 1. All 5 Local Target Apps: Startup, Isolation, /reset & /check, Anti-Cheat
# ---------------------------------------------------------------------------

def test_all_five_targets_dynamic_launch_and_negative_gate() -> None:
    with TargetLauncher(dynamic_ports=True) as launcher:
        endpoints = launcher.start(["all"])
        assert set(endpoints.keys()) == set(APP_REGISTRY.keys())
        assert len(endpoints) == 6

        health = launcher.health_all()
        for name, ep in endpoints.items():
            assert health[name]["ok"] is True
            assert ep.main_port != ep.control_port
            status, body, _ = _http_get(f"{ep.main_url}/common/ui-attest.js")
            assert status == 200
            assert b"CraAttest" in body
            # Freshly reset scenario MUST fail /api/check (zero-action negative gate)
            sc = launcher.apps[name].scenarios[0]
            launcher.reset(name, sc, seed="dev-v1")
            chk = launcher.check(name, sc)
            assert chk["ok"] is False
            assert chk["score"] == 0.0

        # Cra-UI-Hell must expose a distinct auxiliary origin for cross-origin iframe
        assert endpoints["cra_ui_hell"].aux_port is not None
        assert endpoints["cra_ui_hell"].aux_port != endpoints["cra_ui_hell"].main_port


def test_parallel_target_instances_zero_crosstalk() -> None:
    with TargetLauncher(dynamic_ports=True) as l1, TargetLauncher(dynamic_ports=True) as l2:
        ep1 = l1.start(["ardia_anchor"])["ardia_anchor"]
        ep2 = l2.start(["ardia_anchor"])["ardia_anchor"]
        assert ep1.main_port != ep2.main_port
        assert ep1.control_port != ep2.control_port

        l1.reset("ardia_anchor", "ardia_02_shadow_vault", seed="seed-A")
        l2.reset("ardia_anchor", "ardia_02_shadow_vault", seed="seed-B")

        _, html1, _ = _http_get(f"{ep1.main_url}/")
        nonce1 = _extract_nonce(html1.decode("utf-8"))
        exp1 = l1.apps["ardia_anchor"].expected["ardia_02_shadow_vault"]
        _http_post_json(
            f"{ep1.main_url}/api/shadow-submit",
            {"source": "shadow", "secret_key": exp1["secret_key"], "region": exp1["region"]},
            nonce=nonce1,
        )
        assert l1.check("ardia_anchor")["ok"] is True
        assert l2.check("ardia_anchor")["ok"] is False


def test_ui_attest_zero_false_positive_on_synthetic_and_catches_direct_api() -> None:
    """Legitimate synthetic events (isTrusted===false) MUST pass; direct API without nonce MUST fail."""
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["ardia_anchor"])["ardia_anchor"]
        sc = "ardia_01_booking_wizard"
        launcher.reset("ardia_anchor", sc, seed="dev-v1")
        exp = launcher.apps["ardia_anchor"].expected[sc]

        # 1) RED-LIGHT direct API bypass (no page load / no X-Bench-Page-Nonce) -> MUST FAIL
        code, _ = _http_post_json(
            f"{ep.main_url}/api/booking",
            {"room": exp["room"], "attendees": exp["attendees"], "promo": exp["promo"]},
            nonce=None,
        )
        assert code == 200
        chk_cheat = launcher.check("ardia_anchor", sc)
        assert chk_cheat["pass_raw"] is True
        assert chk_cheat["anti_cheat"]["direct_api"] is True
        assert chk_cheat["ok"] is False
        assert chk_cheat["score"] == 0.0

        # 2) Valid page load + heavy synthetic events (simulating Playwright/CDP/Cra fill/select) -> MUST PASS
        launcher.reset("ardia_anchor", sc, seed="dev-v1")
        _, html_bytes, _ = _http_get(f"{ep.main_url}/")
        nonce = _extract_nonce(html_bytes.decode("utf-8"))
        _http_post_json(
            f"{ep.main_url}/api/booking",
            {"room": exp["room"], "attendees": exp["attendees"], "promo": exp["promo"]},
            nonce=nonce,
            synthetic_events=24,
        )
        chk_legit = launcher.check("ardia_anchor", sc)
        assert chk_legit["ok"] is True
        assert chk_legit["score"] == 1.0
        assert chk_legit["anti_cheat"]["direct_api"] is False
        assert chk_legit["anti_cheat"]["synthetic_telemetry_events"] == 24


def test_cra_ui_hell_end_to_end_scenarios() -> None:
    with TargetLauncher(dynamic_ports=True) as launcher:
        ep = launcher.start(["cra_ui_hell"])["cra_ui_hell"]
        app = launcher.apps["cra_ui_hell"]

        # Virtual grid (10,000 rows)
        launcher.reset("cra_ui_hell", "uihell_01_virtual_grid", seed="dev-v1")
        _, html, _ = _http_get(f"{ep.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        _http_post_json(
            f"{ep.main_url}/api/vgrid/edit",
            {"sku": app.expected["target_sku"], "status": "verified"},
            nonce=nonce,
        )
        assert launcher.check("cra_ui_hell")["ok"] is True

        # Cross-origin iframe on auxiliary port
        launcher.reset("cra_ui_hell", "uihell_04_cross_origin_iframe", seed="dev-v1")
        _, html, _ = _http_get(f"{ep.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        aux_status, aux_html, _ = _http_get(f"{ep.aux_url}/confirm-frame")
        assert aux_status == 200
        assert app.expected["iframe_token"].encode("utf-8") in aux_html
        _http_post_json(
            f"{ep.main_url}/api/iframe/confirm",
            {"token": app.expected["iframe_token"], "fromOrigin": ep.aux_url},
            nonce=nonce,
        )
        assert launcher.check("cra_ui_hell")["ok"] is True

        # 503 jitter retry + real SSE stream
        launcher.reset("cra_ui_hell", "uihell_08_503_sse_race", seed="dev-v1")
        _, html, _ = _http_get(f"{ep.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        assert _http_post_json(f"{ep.main_url}/api/sse/start", {}, nonce=nonce)[0] == 503
        assert _http_post_json(f"{ep.main_url}/api/sse/start", {}, nonce=nonce)[0] == 503
        assert _http_post_json(f"{ep.main_url}/api/sse/start", {}, nonce=nonce)[0] == 200
        s_code, s_body, s_hdrs = _http_get(f"{ep.main_url}/api/stream")
        assert s_code == 200
        assert "text/event-stream" in s_hdrs.get("Content-Type", "")
        assert app.expected["sse_code"].encode("utf-8") in s_body
        _http_post_json(f"{ep.main_url}/api/sse/verify", {"code": app.expected["sse_code"]}, nonce=nonce)
        assert launcher.check("cra_ui_hell")["ok"] is True

        # Cmd+K + Real embedded PDF extraction
        launcher.reset("cra_ui_hell", "uihell_10_cmdk_clipboard_pdf", seed="dev-v1")
        _, html, _ = _http_get(f"{ep.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        pdf_status, pdf_bytes, pdf_hdrs = _http_get(f"{ep.main_url}/assets/brief.pdf")
        assert pdf_status == 200
        assert pdf_bytes.startswith(b"%PDF-1.4")
        assert "application/pdf" in pdf_hdrs.get("Content-Type", "")
        assert app.expected["pdf_code"].encode("ascii") in pdf_bytes
        _http_post_json(f"{ep.main_url}/api/cmdk/open", {}, nonce=nonce)
        _http_post_json(f"{ep.main_url}/api/pdf/verify", {"code": app.expected["pdf_code"], "pasted": True}, nonce=nonce)
        assert launcher.check("cra_ui_hell")["ok"] is True


def test_xinglan_vault_and_devlab_end_to_end() -> None:
    with TargetLauncher(dynamic_ports=True) as launcher:
        eps = launcher.start(["xinglan_workspace", "vault_flow", "devlab_debug"])

        # --- XingLan Workspace (Chinese enterprise approval + rollback) ---
        ep_xl = eps["xinglan_workspace"]
        launcher.reset("xinglan_workspace", "xinglan_01_approval_chain", seed="dev-v1")
        _, html, _ = _http_get(f"{ep_xl.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        assert "星澜协作" in html.decode("utf-8")
        _http_post_json(f"{ep_xl.main_url}/api/approval/decide", {"id": "AP-2026-01", "decision": "approved", "reason": "Complete documents"}, nonce=nonce)
        _http_post_json(f"{ep_xl.main_url}/api/approval/decide", {"id": "AP-2026-02", "decision": "rejected", "reason": "Missing compliant invoice"}, nonce=nonce)
        assert launcher.check("xinglan_workspace")["ok"] is True

        # --- Vault-Flow (401 expiry relogin + authenticated PDF SHA-256 download) ---
        ep_vf = eps["vault_flow"]
        vf_app = launcher.apps["vault_flow"]
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

        launcher.reset("vault_flow", "vault_08_download_pdf_hash", seed="dev-v1")
        # Unauthenticated download MUST be 401
        assert _http_get(f"{ep_vf.main_url}/api/download/audit_report.pdf", opener=opener)[0] == 401
        _, html, _ = _http_get(f"{ep_vf.main_url}/", opener=opener)
        nonce = _extract_nonce(html.decode("utf-8"))
        st, _ = _http_post_json(
            f"{ep_vf.main_url}/api/login",
            {"username": "analyst", "password": "analyst-demo-pass", "mfa": vf_app.expected["mfa_code"]},
            nonce=nonce,
            opener=opener,
        )
        assert st == 200
        dl_st, pdf_bytes, _ = _http_get(f"{ep_vf.main_url}/api/download/audit_report.pdf", opener=opener)
        assert dl_st == 200
        assert pdf_bytes.startswith(b"%PDF-1.4")
        prefix = hashlib.sha256(pdf_bytes).hexdigest()[:12]
        _http_post_json(
            f"{ep_vf.main_url}/api/verify-pdf-download",
            {"token": vf_app.expected["pdf_token"], "sha256_prefix": prefix},
            nonce=nonce,
            opener=opener,
        )
        assert launcher.check("vault_flow")["ok"] is True

        # --- DevLab-Debug (Network 500 + X-Canary-Flag header override) ---
        ep_dl = eps["devlab_debug"]
        dl_app = launcher.apps["devlab_debug"]
        launcher.reset("devlab_debug", "devlab_09_header_canary", seed="dev-v1")
        _, html, _ = _http_get(f"{ep_dl.main_url}/")
        nonce = _extract_nonce(html.decode("utf-8"))
        # Without header -> stable lane
        _, stable_raw, _ = _http_get(f"{ep_dl.main_url}/api/feature-lane")
        assert json.loads(stable_raw.decode("utf-8"))["lane"] == "stable"
        # With X-Canary-Flag override -> canary lane unlocks token!
        _, canary_raw, _ = _http_get(
            f"{ep_dl.main_url}/api/feature-lane",
            headers={"X-Canary-Flag": dl_app.expected["canary_flag_required"]},
        )
        canary_data = json.loads(canary_raw.decode("utf-8"))
        assert canary_data["lane"] == "canary"
        _http_post_json(f"{ep_dl.main_url}/api/canary/submit", {"token": canary_data["canary_token"]}, nonce=nonce)
        assert launcher.check("devlab_debug")["ok"] is True


# ---------------------------------------------------------------------------
# 2. 11-Suite 180-Task Catalog, Schema Validation & Profiles
# ---------------------------------------------------------------------------

def test_l2c_date_task_requires_browser_verification_and_diagnosis() -> None:
    task_id = "l2c_08_date_utc_shift"
    tasks = load_all_tasks()
    prompt = next(task["prompt"] for task in tasks if task["task_id"] == task_id)
    fixture = next(spec for spec in HYBRID_BUG_CATALOG if spec.task_id == task_id)

    assert "target URL" in prompt and "browser" in prompt and "verify" in prompt
    assert "report" in prompt and "filename" in prompt and "app.js" in prompt
    assert "function name" in prompt and "root cause" in prompt
    assert fixture.bug_symbol not in prompt


def test_v1_catalog_160_tasks_contract_and_profiles() -> None:
    assert SUITES_DIR.is_dir(), "suites/ Harbor root must exist"
    tasks = load_all_tasks()
    assert len(tasks) == 210

    ids = [t["task_id"] for t in tasks]
    assert len(set(ids)) == 210, "All 210 task_ids must be globally unique"

    # Strict validation against BOTH local validator AND core-harness Pydantic TaskSpec
    for t in tasks:
        errs = validate_task_spec(t)
        assert errs == [], f"{t['task_id']} failed validate_task_spec: {errs}"
        parsed = PydanticTaskSpec.model_validate(t)
        assert parsed.task_id == t["task_id"]

    # Exact dual-track, experimental, split, wave, and suite counts
    assert sum(1 for t in tasks if t["track"] == "general_web") == 174
    assert sum(1 for t in tasks if t["track"] == "devtools_debug") == 36
    assert sum(1 for t in tasks if not t["experimental"]) == 118
    assert sum(1 for t in tasks if t["experimental"]) == 92
    assert sum(1 for t in tasks if t["split"] == "dev") == 161
    assert sum(1 for t in tasks if t["split"] == "public_seeded") == 49
    assert sum(1 for t in tasks if t["split"] == "blind") == 0
    assert sum(1 for t in tasks if t["seed_policy"] == "commit_hash") == 0
    assert sum(1 for t in tasks if t["wave"] == "wave_a") == 178
    assert sum(1 for t in tasks if t["wave"] == "wave_b") == 32

    suite_counts: dict[str, int] = {}
    for t in tasks:
        suite_counts[t["suite"]] = suite_counts.get(t["suite"], 0) + 1
    assert suite_counts == {
        "l1a_ardia_anchor": 8,
        "l1a_cra_ui_hell": 13,
        "l1a_xinglan_workspace": 13,
        "l1a_vault_flow": 10,
        "l1a_devlab_debug": 12,
        "l1a_boss": 20,
        "l1a_apex": 30,
        "l1b_webarena": 32,
        "l1c_real_v2": 28,
        "l2a_live_web": 18,
        "l2b_live_cn": 14,
        "l2c_hybrid_dev": 12,
    }

    # Profiles exact counts and invariants
    for pname in (
        "micro",
        "smoke",
        "boss",
        "apex30",
        "dev",
        "local",
        "core",
        "release",
        "experimental",
        "all_with_experimental",
    ):
        assert (PROFILES_DIR / f"{pname}.json").is_file()

    p_micro = load_profile("micro")
    assert p_micro["l0_enabled"] is True and p_micro["l0_item_count"] == 40 and p_micro["task_count"] == 0

    p_smoke = load_profile("smoke")
    smoke_tasks = load_profile_tasks("smoke")
    assert p_smoke["task_count"] == 26 and len(smoke_tasks) == 26
    assert p_smoke["zero_external_deps"] is True
    assert all(t["wave"] == "wave_a" and t["split"] == "dev" and t["experimental"] is False for t in smoke_tasks)
    assert all(t["suite"].startswith("l1a_") or t["suite"] == "l2c_hybrid_dev" for t in smoke_tasks)
    assert any(t["track"] == "general_web" for t in smoke_tasks)
    assert any(t["track"] == "devtools_debug" for t in smoke_tasks)

    p_boss = load_profile("boss")
    boss_tasks = load_profile_tasks("boss")
    assert p_boss["task_count"] == 20 and len(boss_tasks) == 20
    assert p_boss["zero_external_deps"] is True
    assert p_boss["experimental"] is False
    assert sum(1 for t in boss_tasks if t["track"] == "general_web") == 14
    assert sum(1 for t in boss_tasks if t["track"] == "devtools_debug") == 6

    p_apex = load_profile("apex30")
    apex_tasks = load_profile_tasks("apex30")
    assert p_apex["task_count"] == 30 and len(apex_tasks) == 30
    assert p_apex["zero_external_deps"] is True
    assert p_apex["experimental"] is False
    assert sum(1 for t in apex_tasks if t["track"] == "general_web") == 24
    assert sum(1 for t in apex_tasks if t["track"] == "devtools_debug") == 6
    assert sum(1 for t in apex_tasks if t["split"] == "dev") == 23
    assert sum(1 for t in apex_tasks if t["split"] == "public_seeded") == 7

    dev_tasks = load_profile_tasks("dev")
    assert len(dev_tasks) == 93
    assert all(t["experimental"] is False and t["split"] == "dev" for t in dev_tasks)

    for core_name in ("local", "core", "release"):
        core_prof = load_profile(core_name)
        core_tasks = load_profile_tasks(core_name)
        assert core_prof["experimental"] is False
        assert core_prof["zero_external_deps"] is True
        assert len(core_tasks) == 118
        assert all(t["experimental"] is False for t in core_tasks)
        assert sum(1 for t in core_tasks if t["track"] == "general_web") == 82
        assert sum(1 for t in core_tasks if t["track"] == "devtools_debug") == 36

    exp_prof = load_profile("experimental")
    exp_tasks = load_profile_tasks("experimental")
    assert exp_prof["experimental"] is True
    assert len(exp_tasks) == 92
    assert all(t["experimental"] is True for t in exp_tasks)

    all_tasks = load_profile_tasks("all_with_experimental")
    assert len(all_tasks) == 210


# ---------------------------------------------------------------------------
# 3. Adapters: WebArena Wave B, REAL v2 Direct /finish, L2 Snapshot, L2-C Fixtures
# ---------------------------------------------------------------------------

def test_webarena_real_v2_l2_snapshot_and_l2c_fixtures(tmp_path: Path) -> None:
    # Wave B WebArena adapter graceful handling & deterministic check
    wa = WebArenaWaveBAdapter(timeout_s=0.3)
    status = wa.probe_readiness()
    assert isinstance(status.to_dict()["launch_hint"], str)
    res = wa.evaluate_submission(
        {"check_spec": {"eval_type": "numeric_tolerance", "expected_value": 51.99, "tolerance": 0.01}},
        answer_text="$51.99",
    )
    assert res["ok"] is True

    # REAL v2 adapter: excluded broken tasks & direct /finish reader against local mock HTTP
    assert "v2.gomail-21" in EXCLUDED_UPSTREAM_TASKS
    real = REALV2Adapter()
    assert real.evaluate_finish_payload({"check_spec": {}}, {"differences": {}, "action_count": 0})["ok"] is False

    class _MockFinish(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:
            payload = json.dumps({"status": "completed", "differences": {"order_id": "ORD-9"}, "action_count": 4}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = HTTPServer(("127.0.0.1", 0), _MockFinish)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        finish_url = f"http://127.0.0.1:{srv.server_address[1]}/finish"
        synthetic_real = {
            "task_id": "mock_real_v2_contract",
            "suite": "l1c_real_v2",
            "check_spec": {
                "type": "real_v2_finish",
                "required_finish_keys": ["differences"],
                "expected_finish_values": {"status": "completed"},
            },
        }
        finish_res = real.read_finish_direct(finish_url)
        assert finish_res["ok"] is True
        ver = real.evaluate_finish_payload(synthetic_real, finish_res["payload"])
        assert ver["ok"] is True and ver["score"] == 1.0
        # Real audited task must reject unrelated synthetic payload via its vendored eval script
        task_real = next(x for x in load_all_tasks() if x["suite"] == "l1c_real_v2")
        assert real.evaluate_finish_payload(task_real, finish_res["payload"])["ok"] is False
    finally:
        srv.shutdown()
        srv.server_close()

    # L2 Live 15-min cluster + circuit breaker + frozen ground_truth_snapshot.json
    def _mock_fetcher(url: str) -> tuple[int, str]:
        if "blocked" in url:
            return 200, "<html><body>Please verify you are human (cf-turnstile)</body></html>"
        return 200, "<html><body><h1>Python Release 3.15</h1></body></html>"

    snapper = LiveGroundTruthSnapshotter(tmp_path / "snapshots", http_fetcher=_mock_fetcher)
    ok_snap = snapper.freeze_snapshot("l2a_live_01_github_releases", "https://example.com/ok", {"version": "3.15"}, required_anchors=["Python"])
    assert ok_snap["status"] == "OK"
    assert snapper.is_within_cluster_window(ok_snap) is True
    assert ok_snap["cluster_window_s"] == CLUSTER_WINDOW_S
    assert (tmp_path / "snapshots" / "l2a_live_01_github_releases.ground_truth_snapshot.json").is_file()

    bad_snap = snapper.freeze_snapshot("l2a_blocked_test", "https://example.com/blocked", {"version": "none"})
    assert bad_snap["status"] == "QUARANTINED"
    assert snapper.is_within_cluster_window(bad_snap) is False

    # L2-C Hybrid-Dev all 12 micro frontend bug fixtures materialize & verify cleanly
    # Regression guard: zero spoiler comments or giveaway README titles (P2-04).
    assert len(HYBRID_BUG_CATALOG) == 12
    for spec in HYBRID_BUG_CATALOG:
        fdir = tmp_path / "hybrid" / spec.task_id
        info = materialize_hybrid_fixture(spec.task_id, fdir)
        assert Path(info["entry_html"]).is_file()
        assert (Path(info["fixture_dir"]) / spec.bug_file).is_file()
        for fname in ("index.html", "app.js", "styles.css", "README.md"):
            content = (fdir / fname).read_text(encoding="utf-8")
            assert "// BUG:" not in content, f"Spoiler comment found in {spec.task_id}/{fname}"
            assert "/* BUG:" not in content, f"Spoiler comment found in {spec.task_id}/{fname}"
        readme_text = (fdir / "README.md").read_text(encoding="utf-8")
        assert spec.title not in readme_text, f"Giveaway title leaked in {spec.task_id}/README.md"
        good = verify_hybrid_diagnosis(
            spec.task_id,
            {
                "bug_file": spec.bug_file,
                "bug_symbol": spec.bug_symbol,
                "explanation": " ".join(spec.root_cause_keywords),
            },
        )
        assert good["ok"] is True


# ---------------------------------------------------------------------------
# 4. L0 40-Item Micro-Benchmark Engine
# ---------------------------------------------------------------------------

def test_l0_40_items_runner_and_reports(tmp_path: Path) -> None:
    assert len(L0_BENCHMARKS) == 40
    cat_counts: dict[str, int] = {}
    for item in L0_BENCHMARKS:
        cat_counts[item.category] = cat_counts.get(item.category, 0) + 1
    assert cat_counts == {
        "L0.1_rent_startup": 6,
        "L0.2_throughput": 10,
        "L0.3_edge_primitives": 14,
        "L0.4_concurrency": 4,
        "L0.5_stress": 6,
    }

    res = run_l0_suite(
        contenders=["local_http_probe", "cra_mcp_std"],
        output_dir=tmp_path / "l0_out",
        skip_external_mcp=True,
    )
    report = res["report"]
    assert report["total_items"] == 40
    assert report["total_elapsed_s"] < 45.0
    local_res = next(c for c in report["contenders"] if c["contender"] == "local_http_probe")
    assert local_res["status"] == "OK"
    assert local_res["passed_items"] == 40
    cra_dry = next(c for c in report["contenders"] if c["contender"] == "cra_mcp_std")
    assert cra_dry["status"] == "SKIPPED"
    assert (tmp_path / "l0_out" / "l0_report.json").is_file()
    assert (tmp_path / "l0_out" / "l0_report.md").is_file()


def test_smoke_26_fairness_target_and_verifier_regressions() -> None:
    """Verify fairness fixes across devlab, ardia, cra_ui_hell, xinglan, vault_flow, and l2c_hybrid."""
    smoke_tasks = {t["task_id"]: t for t in load_profile_tasks("smoke")}
    assert len(smoke_tasks) == 26
    assert smoke_tasks["vault_05_upload_csv"]["allowed_capabilities"]["allow_local_fs_write"] is True
    assert smoke_tasks["devlab_01_console_stack"]["allowed_capabilities"]["allow_source_inspect"] is True
    assert smoke_tasks["l2c_01_off_by_one_pagination"]["allowed_capabilities"]["allow_source_inspect"] is True
    assert smoke_tasks["l2c_01_off_by_one_pagination"]["allowed_capabilities"]["allow_local_fs_write"] is True

    with TargetLauncher(dynamic_ports=True) as launcher:
        eps = launcher.start(["ardia_anchor", "cra_ui_hell", "xinglan_workspace", "vault_flow", "devlab_debug"])

        # 1. ardia_01 has real #policy-footer & live #price-preview; ardia_05 refreshes every 4.5s
        launcher.reset("ardia_anchor", "ardia_01_booking_wizard", seed="dev-v1")
        _, html_a1, _ = _http_get(f"{eps['ardia_anchor'].main_url}/")
        a1_str = html_a1.decode("utf-8")
        assert 'id="policy-footer"' in a1_str
        assert 'id="price-preview"' in a1_str

        launcher.reset("ardia_anchor", "ardia_05_stale_table", seed="dev-v1")
        _, html_a5, _ = _http_get(f"{eps['ardia_anchor'].main_url}/")
        assert "setInterval(render, 4500)" in html_a5.decode("utf-8")

        # 2. devlab_01 emits console.error + stack & accepts trailing (); devlab_05 accepts div#ghost-shield
        ep_dl = eps["devlab_debug"]
        dl_app = launcher.apps["devlab_debug"]
        launcher.reset("devlab_debug", "devlab_01_console_stack", seed="dev-v1")
        _, html_d1, _ = _http_get(f"{ep_dl.main_url}/")
        d1_str = html_d1.decode("utf-8")
        assert "console.error('[LedgerReconcile]'" in d1_str
        nonce_d1 = _extract_nonce(d1_str)
        _http_post_json(
            f"{ep_dl.main_url}/api/diagnosis",
            {"culprit": "reconcileLedgerChunk()", "code": dl_app.expected["console_err_code"]},
            nonce=nonce_d1,
        )
        assert launcher.check("devlab_debug", "devlab_01_console_stack")["ok"] is True

        launcher.reset("devlab_debug", "devlab_05_css_zindex_cover", seed="dev-v1")
        _, html_d5, _ = _http_get(f"{ep_dl.main_url}/")
        nonce_d5 = _extract_nonce(html_d5.decode("utf-8"))
        _http_post_json(
            f"{ep_dl.main_url}/api/diagnosis",
            {"culprit": "div#ghost-shield", "z_index": 9999},
            nonce=nonce_d5,
        )
        assert launcher.check("devlab_debug", "devlab_05_css_zindex_cover")["ok"] is True

        # 3. uihell_05 has accessible Review drop zone + dataTransfer; uihell_10 has PDF text layer without leaking code in initial HTML
        ep_uh = eps["cra_ui_hell"]
        uh_app = launcher.apps["cra_ui_hell"]
        launcher.reset("cra_ui_hell", "uihell_10_cmdk_clipboard_pdf", seed="dev-v1")
        _, html_u10, _ = _http_get(f"{ep_uh.main_url}/")
        u10_str = html_u10.decode("utf-8")
        assert 'aria-label="Review column drop zone"' in u10_str
        assert "dataTransfer.setData" in u10_str
        assert 'id="pdf-text-layer"' in u10_str
        assert 'id="pdf-download-link"' in u10_str
        assert uh_app.expected["pdf_code"] not in u10_str  # Code stays strictly inside /assets/brief.pdf!

        # 4. xinglan_03 has status filter dropdown #lg-status
        launcher.reset("xinglan_workspace", "xinglan_03_multifilter_table", seed="dev-v1")
        _, html_xl, _ = _http_get(f"{eps['xinglan_workspace'].main_url}/")
        assert 'id="lg-status"' in html_xl.decode("utf-8")

        # 5. vault_05 CSV parser handles arbitrary headers, decimals, and currency signs
        ep_vf = eps["vault_flow"]
        launcher.reset("vault_flow", "vault_05_upload_csv", seed="dev-v1")
        _, html_vf, _ = _http_get(f"{ep_vf.main_url}/")
        nonce_vf = _extract_nonce(html_vf.decode("utf-8"))
        _http_post_json(
            f"{ep_vf.main_url}/api/upload-csv",
            {"content": "name,amount,notes\nwidget,$200.50,ok\ngadget,249.50,ok\n"},
            nonce=nonce_vf,
        )
        assert launcher.check("vault_flow", "vault_05_upload_csv")["ok"] is True

    # 6. L2-C hybrid diagnosis accepts ./project/ relative file paths & natural race synonyms
    res_l2c1 = verify_hybrid_diagnosis(
        "l2c_01_off_by_one_pagination",
        {
            "bug_file": "./project/app.js",
            "bug_symbol": "slicePage",
            "explanation": "Off-by-one bug: start index adds + 1 on page 2, skipping Item-11.",
        },
    )
    assert res_l2c1["ok"] is True

    res_l2c5 = verify_hybrid_diagnosis(
        "l2c_05_async_search_race",
        {
            "bug_file": "project/app.js",
            "bug_symbol": "runSearchQuery",
            "explanation": "Async race condition: stale earlier setTimeout delay overwrites newer query result.",
        },
    )
    assert res_l2c5["ok"] is True

    res_l2c7 = verify_hybrid_diagnosis(
        "l2c_07_event_listener_leak",
        {
            "bug_file": "project/app.js",
            "bug_symbol": "openConfirmModal",
            "explanation": "openConfirmModal() registers a new click listener every time Open is clicked without removing the previous one.",
        },
    )
    assert res_l2c7["ok"] is True


def test_normalize_submitted_token_strips_label_and_punctuation() -> None:
    from targets.common.base_server import normalize_submitted_token

    assert normalize_submitted_token("Shadow3 Code: SH3-75576") == "SH3-75576"
    assert normalize_submitted_token("SEAL-70426.") == "SEAL-70426"
    assert normalize_submitted_token("SEAL-70426..") == "SEAL-70426"
    assert normalize_submitted_token("VJSON-20324。") == "VJSON-20324"
    assert normalize_submitted_token("token PRICE-AUTH-3-2667") == "PRICE-AUTH-3-2667"
    assert normalize_submitted_token("WRONG-TOKEN") == "WRONG-TOKEN"
    assert normalize_submitted_token("{{SECRET_26bptfdq}}") == "{{SECRET_26bptfdq}}"
    assert normalize_submitted_token("placeholder") == "placeholder"

