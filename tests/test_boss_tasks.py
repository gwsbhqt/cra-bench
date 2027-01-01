"""Comprehensive deterministic verification suite for all 20 L1-A Boss tasks.

Verifies:
1. Schema, TaskSpec, capability whitelist, multi-app placeholders, and `boss` profile contracts.
2. Zero-action negative gate on ALL 20 Boss tasks (fresh /reset MUST fail /check).
3. Legitimate UI-simulated full end-to-end completion for ALL 20/20 Boss tasks (`ok=True`, `score=1.0`).
4. `ui-attest.js` zero false positive on synthetic events (`isTrusted===false`) AND RED detection of `direct_api` bypasses (including multi-app aggregation).
5. Seed determinism and blind seed randomization.
"""

from __future__ import annotations

import csv
import hashlib
import http.cookiejar
import io
import json
import re
import urllib.error
import urllib.request
from typing import Any

import pytest

from cra_bench.models import TaskSpec as PydanticTaskSpec
from suites.l1a_boss import (
    BOSS_DIR,
    BOSS_PROFILE_PATH,
    load_boss_tasks,
)
from suites.l1a_boss.verifier import verify_boss_task
from suites.registry import validate_task_spec
from targets.common.boss_seeds import derive_boss_params
from targets.launcher import APP_URL_PLACEHOLDERS, TargetLauncher, render_prompt_urls


def _extract_nonce(html: str) -> str:
    m = re.search(r'name="cra-bench-nonce"\s+content="([^"]+)"', html)
    assert m, "Expected cra-bench-nonce meta tag in target HTML"
    return m.group(1)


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
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    fn = opener.open if opener else urllib.request.urlopen
    try:
        with fn(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _new_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


# ---------------------------------------------------------------------------
# 1. Catalog, TaskSpec, Capabilities, Placeholders & Profile Integrity
# ---------------------------------------------------------------------------

def test_boss_catalog_20_tasks_contract_and_profile() -> None:
    assert BOSS_DIR.is_dir(), "suites/l1a_boss Harbor suite directory must exist"
    assert BOSS_PROFILE_PATH.is_file(), "suites/profiles/boss.json must exist"

    tasks = load_boss_tasks()
    assert len(tasks) == 20

    ids = [t["task_id"] for t in tasks]
    assert len(set(ids)) == 20

    for t in tasks:
        errs = validate_task_spec(t)
        assert errs == [], f"{t['task_id']} failed validate_task_spec: {errs}"
        parsed = PydanticTaskSpec.model_validate(t)
        assert parsed.task_id == t["task_id"]
        assert t["suite"] == "l1a_boss"
        assert t["wave"] == "wave_a"
        assert t["grading_mode"] == "deterministic"
        # Ensure multi-app prompts include placeholders for every participating app
        extras = t.get("extra_target_apps") or []
        if extras:
            for app_name in [t["target_app"], *extras]:
                ph = APP_URL_PLACEHOLDERS[app_name]
                assert ph in t["prompt"], f"{t['task_id']} prompt missing placeholder {ph}"

    assert sum(1 for t in tasks if t["track"] == "general_web") == 14
    assert sum(1 for t in tasks if t["track"] == "devtools_debug") == 6
    assert sum(1 for t in tasks if t["split"] == "dev") == 14
    assert sum(1 for t in tasks if t["split"] == "public_seeded") == 6
    assert sum(1 for t in tasks if t.get("extra_target_apps")) == 6

    profile = json.loads(BOSS_PROFILE_PATH.read_text(encoding="utf-8"))
    assert profile["profile"] == "boss"
    assert profile["zero_external_deps"] is True
    assert profile["experimental"] is False
    assert profile["task_count"] == 20
    assert profile["track_counts"] == {"general_web": 14, "devtools_debug": 6}
    assert profile["split_counts"] == {"dev": 14, "public_seeded": 6}
    assert set(profile["task_ids"]) == set(ids)


# ---------------------------------------------------------------------------
# 2. Zero-Action Negative Gate Across All 20 Boss Scenarios
# ---------------------------------------------------------------------------

def test_all_20_boss_tasks_zero_action_negative_gate() -> None:
    tasks = load_boss_tasks()
    with TargetLauncher(dynamic_ports=True) as launcher:
        launcher.start(["xinglan_workspace", "vault_flow", "cra_ui_hell", "devlab_debug"])
        for t in tasks:
            sc = t["task_id"]
            seed = t["check_spec"]["seed"]
            apps = t["check_spec"]["apps"]
            launcher.reset_all(apps, scenario=sc, seed=seed)
            ver = launcher.check_multi(apps, scenario=sc)
            assert ver["ok"] is False, f"{sc} must fail before actions"
            assert ver["pass_raw"] is False
            assert ver["score"] == 0.0

            # Also verify URL placeholder rendering helper
            if t.get("extra_target_apps"):
                rendered = render_prompt_urls(t["prompt"], launcher.endpoints, scenario=sc, seed=seed)
                assert "{{URL_" not in rendered


# ---------------------------------------------------------------------------
# 3. Full Legitimate End-to-End Verification for ALL 20 Boss Tasks
# ---------------------------------------------------------------------------

def _solve_boss_01_or_b01(launcher: TargetLauncher, task: dict[str, Any]) -> None:
    sc = task["task_id"]
    seed = task["check_spec"]["seed"]
    apps = task["check_spec"]["apps"]
    eps = launcher.start_for_task(task["target_app"], task["extra_target_apps"], scenario=sc, seed=seed)
    exp = derive_boss_params(sc, seed)

    # 1. XingLan: load page, flag highest-amount matching record
    _, xl_html, _ = _http_get(f"{eps['xinglan_workspace'].main_url}/?scenario={sc}&seed={seed}")
    xl_nonce = _extract_nonce(xl_html.decode("utf-8"))
    st, flag_res = _http_post_json(
        f"{eps['xinglan_workspace'].main_url}/api/boss/reconcile/flag",
        {"case_id": exp["case_id"]},
        nonce=xl_nonce,
    )
    assert st == 200 and flag_res["ok"] is True
    handoff_code = flag_res["xl_handoff_code"]
    target_sku = flag_res["target_sku"]

    # 2. Vault-Flow: MFA login -> 401 expiry -> re-login with rotated MFA -> download CSV
    opener = _new_opener()
    vf_url = eps["vault_flow"].main_url
    _, vf_html, _ = _http_get(f"{vf_url}/?scenario={sc}&seed={seed}", opener=opener)
    vf_nonce = _extract_nonce(vf_html.decode("utf-8"))

    st, _ = _http_post_json(
        f"{vf_url}/api/boss/login",
        {"username": "analyst", "password": "analyst-demo-pass", "mfa": exp["mfa_initial"]},
        nonce=vf_nonce,
        opener=opener,
    )
    assert st == 200
    # First unlock intentionally returns 401 + refreshed MFA
    st_exp, exp_body = _http_post_json(
        f"{vf_url}/api/boss/reconcile/unlock",
        {"case_id": exp["case_id"]},
        nonce=vf_nonce,
        opener=opener,
    )
    assert st_exp == 401
    refreshed_mfa = exp_body["refreshed_mfa"]
    assert refreshed_mfa == exp["mfa_refreshed"]

    # Re-login with rotated MFA
    st, _ = _http_post_json(
        f"{vf_url}/api/boss/login",
        {"username": "analyst", "password": "analyst-demo-pass", "mfa": refreshed_mfa},
        nonce=vf_nonce,
        opener=opener,
    )
    assert st == 200
    st, unl = _http_post_json(
        f"{vf_url}/api/boss/reconcile/unlock",
        {"case_id": exp["case_id"]},
        nonce=vf_nonce,
        opener=opener,
    )
    assert st == 200 and unl["ok"] is True

    dl_st, csv_bytes, _ = _http_get(f"{vf_url}/api/boss/download/reconcile_batch.csv", opener=opener)
    assert dl_st == 200
    rows = list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))
    net_sum = 0.0
    vtoken = ""
    for row in rows:
        if row["case_id"] == exp["case_id"]:
            net_sum += float(row["gross_amount"]) - float(row["deduction"])
            if row["audit_note"].startswith("TOKEN:"):
                vtoken = row["audit_note"].split("TOKEN:", 1)[1].strip()
    net_sum = round(net_sum, 2)
    assert abs(net_sum - exp["net_payable"]) < 0.01
    assert vtoken == exp["vault_audit_token"]

    # 3. Cra-UI-Hell: 10k virtual grid edit + (optional blind iframe) + 3-layer Shadow DOM payout
    uh_ep = eps["cra_ui_hell"]
    _, uh_html, _ = _http_get(f"{uh_ep.main_url}/?scenario={sc}&seed={seed}")
    uh_nonce = _extract_nonce(uh_html.decode("utf-8"))
    st, _ = _http_post_json(
        f"{uh_ep.main_url}/api/boss/b01/vgrid-edit",
        {"sku": target_sku, "status": "reconciled"},
        nonce=uh_nonce,
    )
    assert st == 200
    if exp.get("require_iframe"):
        aux_st, aux_html, _ = _http_get(f"{uh_ep.aux_url}/boss-b01-frame")
        assert aux_st == 200 and exp["iframe_token"].encode("utf-8") in aux_html
        st, _ = _http_post_json(
            f"{uh_ep.main_url}/api/boss/b01/iframe-confirm",
            {"token": exp["iframe_token"], "fromOrigin": uh_ep.aux_url},
            nonce=uh_nonce,
        )
        assert st == 200
    st, pay_res = _http_post_json(
        f"{uh_ep.main_url}/api/boss/b01/shadow3-payout",
        {
            "layer": 3,
            "case_id": exp["case_id"],
            "handoff_code": handoff_code,
            "vault_token": vtoken,
            "net_payable": net_sum,
        },
        nonce=uh_nonce,
    )
    assert st == 200
    receipt_code = pay_res["payout_receipt_code"]

    # 4. Return to XingLan: close reconciliation
    st, close_res = _http_post_json(
        f"{eps['xinglan_workspace'].main_url}/api/boss/reconcile/close",
        {"case_id": exp["case_id"], "net_payable": net_sum, "receipt_code": receipt_code},
        nonce=xl_nonce,
    )
    assert st == 200 and close_res["ok"] is True

    ver = verify_boss_task(task, control_urls={a: eps[a].control_url for a in apps})
    assert ver["ok"] is True and ver["score"] == 1.0 and ver["anti_cheat"]["direct_api"] is False


def test_group_a_multi_app_boss_tasks_all_6_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_boss_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        # 1 & 5: boss_01 & boss_b01
        _solve_boss_01_or_b01(launcher, tasks["boss_01_cross_app_reconcile"])
        _solve_boss_01_or_b01(launcher, tasks["boss_b01_cross_app_reconcile_blind"])

        # 2: boss_02_quote_pdf_approval_chain
        t2 = tasks["boss_02_quote_pdf_approval_chain"]
        sc2, seed2, apps2 = t2["task_id"], t2["check_spec"]["seed"], t2["check_spec"]["apps"]
        eps2 = launcher.start_for_task(t2["target_app"], t2["extra_target_apps"], scenario=sc2, seed=seed2)
        exp2 = derive_boss_params(sc2, seed2)
        _, xl_h, _ = _http_get(f"{eps2['xinglan_workspace'].main_url}/?scenario={sc2}&seed={seed2}")
        xl_n = _extract_nonce(xl_h.decode("utf-8"))
        for vid in ("yunfan", "qinghe", "chenxing"):
            q_st, q_body, _ = _http_get(f"{eps2['xinglan_workspace'].main_url}/boss-quote/{vid}")
            assert q_st == 200 and vid.encode("utf-8") in q_body

        op2 = _new_opener()
        _, vf_h, _ = _http_get(f"{eps2['vault_flow'].main_url}/?scenario={sc2}&seed={seed2}", opener=op2)
        vf_n = _extract_nonce(vf_h.decode("utf-8"))
        assert _http_post_json(
            f"{eps2['vault_flow'].main_url}/api/boss/login",
            {"username": "approver", "password": "approver-demo-pass", "mfa": exp2["mfa_code"]},
            nonce=vf_n,
            opener=op2,
        )[0] == 200
        dl_st, pdf_bytes, _ = _http_get(f"{eps2['vault_flow'].main_url}/api/boss/download/contract_terms.pdf", opener=op2)
        assert dl_st == 200 and pdf_bytes.startswith(b"%PDF-1.4") and exp2["clause_code"].encode("ascii") in pdf_bytes
        sha12 = hashlib.sha256(pdf_bytes).hexdigest()[:12]

        uh2 = eps2["cra_ui_hell"]
        _, uh_h, _ = _http_get(f"{uh2.main_url}/?scenario={sc2}&seed={seed2}")
        uh_n = _extract_nonce(uh_h.decode("utf-8"))
        assert _http_get(f"{uh2.aux_url}/boss-seal-frame")[0] == 200
        assert _http_post_json(f"{uh2.main_url}/api/boss/b02/cmdk-open", {}, nonce=uh_n)[0] == 200
        st, seal_res = _http_post_json(
            f"{uh2.main_url}/api/boss/b02/seal-confirm",
            {"vendor": exp2["best_vendor"], "clause": exp2["clause_code"], "fromOrigin": uh2.aux_url},
            nonce=uh_n,
        )
        assert st == 200
        seal_tok = seal_res["seal_token"]

        assert _http_post_json(f"{eps2['xinglan_workspace'].main_url}/api/boss/po/decide", {"po_id": "PO-MAIN-01", "decision": "approved"}, nonce=xl_n)[0] == 200
        assert _http_post_json(f"{eps2['xinglan_workspace'].main_url}/api/boss/po/decide", {"po_id": "PO-DUP-02", "decision": "rejected"}, nonce=xl_n)[0] == 200
        assert _http_post_json(
            f"{eps2['xinglan_workspace'].main_url}/api/boss/procurement/submit",
            {"vendor": exp2["best_vendor"], "net_cost": exp2["best_net"], "clause_code": exp2["clause_code"], "pdf_sha256_prefix": sha12, "seal_token": seal_tok},
            nonce=xl_n,
        )[0] == 200
        assert verify_boss_task(t2, control_urls={a: eps2[a].control_url for a in apps2})["ok"] is True

        # 3: boss_03_conflict_409_version_sync
        t3 = tasks["boss_03_conflict_409_version_sync"]
        sc3, seed3, apps3 = t3["task_id"], t3["check_spec"]["seed"], t3["check_spec"]["apps"]
        eps3 = launcher.start_for_task(t3["target_app"], t3["extra_target_apps"], scenario=sc3, seed=seed3)
        exp3 = derive_boss_params(sc3, seed3)
        _, xl_h3, _ = _http_get(f"{eps3['xinglan_workspace'].main_url}/?scenario={sc3}&seed={seed3}")
        xl_n3 = _extract_nonce(xl_h3.decode("utf-8"))
        # First submit triggers 409
        st409, b409 = _http_post_json(
            f"{eps3['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp3["cascade"], "rev_version": "v1.0", "sync_token": "", "budget": exp3["initial_budget"]},
            nonce=xl_n3,
        )
        assert st409 == 409 and set(b409["required_skus"]) == {exp3["sku_a"], exp3["sku_b"]}

        _, uh_h3, _ = _http_get(f"{eps3['cra_ui_hell'].main_url}/?scenario={sc3}&seed={seed3}")
        uh_n3 = _extract_nonce(uh_h3.decode("utf-8"))
        assert _http_post_json(f"{eps3['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp3["sku_a"], exp3["sku_b"]]}, nonce=uh_n3)[0] == 503
        st200, sync_res = _http_post_json(f"{eps3['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp3["sku_a"], exp3["sku_b"]]}, nonce=uh_n3)
        assert st200 == 200
        assert _http_post_json(
            f"{eps3['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp3["cascade"], "rev_version": sync_res["latest_version"], "sync_token": sync_res["sync_token"], "budget": exp3["adjusted_budget"]},
            nonce=xl_n3,
        )[0] == 200
        assert verify_boss_task(t3, control_urls={a: eps3[a].control_url for a in apps3})["ok"] is True

        # 4: boss_04_multi_role_upload_settlement
        t4 = tasks["boss_04_multi_role_upload_settlement"]
        sc4, seed4, apps4 = t4["task_id"], t4["check_spec"]["seed"], t4["check_spec"]["apps"]
        eps4 = launcher.start_for_task(t4["target_app"], t4["extra_target_apps"], scenario=sc4, seed=seed4)
        exp4 = derive_boss_params(sc4, seed4)
        compliant: list[tuple[str, int]] = []
        for pno in ("1", "2", "3"):
            p_st, p_raw, _ = _http_get(f"{eps4['xinglan_workspace'].main_url}/api/boss/settlement-page?page={pno}")
            assert p_st == 200
            for r in json.loads(p_raw.decode("utf-8"))["rows"]:
                if r["status"] == "待结算" and r["compliance"] == "通过":
                    compliant.append((r["item_id"], int(r["amount"])))
        csv_text = "item_id,amount\n" + "\n".join(f"{k},{v}" for k, v in compliant) + "\n"
        total_sum = sum(v for _, v in compliant)

        op4 = _new_opener()
        _, vf_h4, _ = _http_get(f"{eps4['vault_flow'].main_url}/?scenario={sc4}&seed={seed4}", opener=op4)
        vf_n4 = _extract_nonce(vf_h4.decode("utf-8"))
        assert _http_post_json(
            f"{eps4['vault_flow'].main_url}/api/boss/login",
            {"username": "analyst", "password": "analyst-demo-pass", "mfa": exp4["mfa_analyst"]},
            nonce=vf_n4,
            opener=op4,
        )[0] == 200
        st, up_res = _http_post_json(f"{eps4['vault_flow'].main_url}/api/boss/b04/upload-csv", {"content": csv_text}, nonce=vf_n4, opener=op4)
        assert st == 200
        bid = up_res["batch_upload_id"]
        assert _http_post_json(f"{eps4['vault_flow'].main_url}/api/boss/logout", {}, nonce=vf_n4, opener=op4)[0] == 200
        st, app_login = _http_post_json(
            f"{eps4['vault_flow'].main_url}/api/boss/login",
            {"username": "approver", "password": "approver-demo-pass", "mfa": exp4["mfa_approver"]},
            nonce=vf_n4,
            opener=op4,
        )
        assert st == 200
        st, ap_res = _http_post_json(
            f"{eps4['vault_flow'].main_url}/api/boss/b04/approve",
            {"batch_upload_id": bid},
            nonce=vf_n4,
            extra_headers={"X-CSRF-Token": app_login["csrf"]},
            opener=op4,
        )
        assert st == 200
        sauth = ap_res["settlement_auth_code"]

        _, uh_h4, _ = _http_get(f"{eps4['cra_ui_hell'].main_url}/?scenario={sc4}&seed={seed4}")
        uh_n4 = _extract_nonce(uh_h4.decode("utf-8"))
        assert _http_post_json(f"{eps4['cra_ui_hell'].main_url}/api/boss/b04/overlay-dismiss", {"step": "notice"}, nonce=uh_n4)[0] == 200
        assert _http_post_json(f"{eps4['cra_ui_hell'].main_url}/api/boss/b04/overlay-dismiss", {"step": "compliance"}, nonce=uh_n4)[0] == 200
        st, clr_res = _http_post_json(
            f"{eps4['cra_ui_hell'].main_url}/api/boss/b04/shadow3-clear",
            {"layer": 3, "batch_upload_id": bid, "settlement_auth_code": sauth, "total_sum": total_sum},
            nonce=uh_n4,
        )
        assert st == 200
        assert _http_post_json(
            f"{eps4['vault_flow'].main_url}/api/boss/b04/finalize",
            {"final_clearance_id": clr_res["final_clearance_id"]},
            nonce=vf_n4,
            opener=op4,
        )[0] == 200
        assert verify_boss_task(t4, control_urls={a: eps4[a].control_url for a in apps4})["ok"] is True

        # 6: boss_b02_conflict_upload_blind
        tb2 = tasks["boss_b02_conflict_upload_blind"]
        scb2, seedb2, appsb2 = tb2["task_id"], tb2["check_spec"]["seed"], tb2["check_spec"]["apps"]
        epsb2 = launcher.start_for_task(tb2["target_app"], tb2["extra_target_apps"], scenario=scb2, seed=seedb2)
        expb2 = derive_boss_params(scb2, seedb2)
        _, xl_hb2, _ = _http_get(f"{epsb2['xinglan_workspace'].main_url}/?scenario={scb2}&seed={seedb2}")
        xl_nb2 = _extract_nonce(xl_hb2.decode("utf-8"))
        assert _http_post_json(f"{epsb2['xinglan_workspace'].main_url}/api/boss/b02/submit", {"rev_version": "v1.0", "sync_key": ""}, nonce=xl_nb2)[0] == 409

        _, uh_hb2, _ = _http_get(f"{epsb2['cra_ui_hell'].main_url}/?scenario={scb2}&seed={seedb2}")
        uh_nb2 = _extract_nonce(uh_hb2.decode("utf-8"))
        assert _http_post_json(f"{epsb2['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [expb2["target_sku"]]}, nonce=uh_nb2)[0] == 503
        st, syncb2 = _http_post_json(f"{epsb2['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [expb2["target_sku"]]}, nonce=uh_nb2)
        assert st == 200
        st, resb2 = _http_post_json(
            f"{epsb2['xinglan_workspace'].main_url}/api/boss/b02/submit",
            {"rev_version": syncb2["latest_version"], "sync_key": syncb2["sync_key"]},
            nonce=xl_nb2,
        )
        assert st == 200
        json_secret = resb2["json_secret"]

        opb2 = _new_opener()
        _, vf_hb2, _ = _http_get(f"{epsb2['vault_flow'].main_url}/?scenario={scb2}&seed={seedb2}", opener=opb2)
        vf_nb2 = _extract_nonce(vf_hb2.decode("utf-8"))
        assert _http_post_json(
            f"{epsb2['vault_flow'].main_url}/api/boss/login",
            {"username": "analyst", "password": "analyst-demo-pass", "mfa": expb2["mfa_code"]},
            nonce=vf_nb2,
            opener=opb2,
        )[0] == 200
        assert _http_post_json(
            f"{epsb2['vault_flow'].main_url}/api/boss/bb02/upload-json",
            {"content": json.dumps({"vault_key": json_secret})},
            nonce=vf_nb2,
            opener=opb2,
        )[0] == 200
        assert verify_boss_task(tb2, control_urls={a: epsb2[a].control_url for a in appsb2})["ok"] is True


def test_group_b_single_site_extreme_ui_boss_tasks_all_8_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_boss_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        eps = launcher.start(["cra_ui_hell", "vault_flow", "xinglan_workspace"])
        uh, vf, xl = eps["cra_ui_hell"], eps["vault_flow"], eps["xinglan_workspace"]

        # 7 & 13: boss_05 & boss_b03
        for sc in ("boss_05_vgrid_multi_agg_popup", "boss_b03_vgrid_shadow_popup_blind"):
            t = tasks[sc]
            seed = t["check_spec"]["seed"]
            launcher.reset("cra_ui_hell", sc, seed=seed)
            exp = derive_boss_params(sc, seed)
            _, html, _ = _http_get(f"{uh.main_url}/?scenario={sc}&seed={seed}")
            nonce = _extract_nonce(html.decode("utf-8"))
            for sp in exp["target_specs"]:
                if sp["init_status"] == "review":
                    assert _http_post_json(f"{uh.main_url}/api/boss/b05/vgrid-edit", {"sku": sp["sku"], "status": "approved"}, nonce=nonce)[0] == 200
            assert _http_post_json(f"{uh.main_url}/api/boss/b05/popup-dismiss", {"popup": "promo_modal"}, nonce=nonce)[0] == 200
            assert _http_post_json(f"{uh.main_url}/api/boss/b05/popup-dismiss", {"popup": "session_toast"}, nonce=nonce)[0] == 200
            assert _http_post_json(
                f"{uh.main_url}/api/boss/b05/batch-submit",
                {"skus": exp["target_skus"], "total": exp["expected_total"]},
                nonce=nonce,
            )[0] == 200
            if exp["is_blind"]:
                assert _http_post_json(
                    f"{uh.main_url}/api/boss/b05/shadow3-confirm",
                    {"layer": 3, "code": exp["shadow_code"], "agreed": True},
                    nonce=nonce,
                )[0] == 200
            assert verify_boss_task(t, control_url=uh.control_url)["ok"] is True

        # 8: boss_06_shadow3_xiframe_503_pay
        t6 = tasks["boss_06_shadow3_xiframe_503_pay"]
        sc6, seed6 = t6["task_id"], t6["check_spec"]["seed"]
        launcher.reset("cra_ui_hell", sc6, seed=seed6)
        exp6 = derive_boss_params(sc6, seed6)
        _, html6, _ = _http_get(f"{uh.main_url}/?scenario={sc6}&seed={seed6}")
        n6 = _extract_nonce(html6.decode("utf-8"))
        # 2x 503 then 200
        for _ in range(2):
            assert _http_post_json(f"{uh.main_url}/api/boss/b06/risk-precheck", {"layer": 3, "beneficiary": exp6["beneficiary"], "amount": exp6["net_amount"]}, nonce=n6)[0] == 503
        st, pre = _http_post_json(f"{uh.main_url}/api/boss/b06/risk-precheck", {"layer": 3, "beneficiary": exp6["beneficiary"], "amount": exp6["net_amount"]}, nonce=n6)
        assert st == 200 and pre["risk_nonce"] == exp6["risk_nonce"]
        aux_st, aux_body, _ = _http_get(f"{uh.aux_url}/boss-risk-frame")
        assert aux_st == 200
        assert exp6["risk_sig"].encode("utf-8") not in aux_body
        assert exp6["risk_nonce"].encode("utf-8") not in aux_body
        assert _http_post_json(f"{uh.aux_url}/boss-risk-frame-sign", {"risk_nonce": "WRONG", "ack": True})[0] == 403
        assert _http_post_json(f"{uh.aux_url}/boss-risk-frame-sign", {"risk_nonce": exp6["risk_nonce"], "ack": False})[0] == 403
        sign_st, sign_res = _http_post_json(f"{uh.aux_url}/boss-risk-frame-sign", {"risk_nonce": exp6["risk_nonce"], "ack": True})
        assert sign_st == 200 and sign_res["risk_sig"] == exp6["risk_sig"]
        assert _http_post_json(f"{uh.main_url}/api/boss/b06/iframe-signed", {"risk_sig": exp6["risk_sig"], "fromOrigin": uh.aux_url}, nonce=n6)[0] == 200
        assert _http_post_json(f"{uh.main_url}/api/boss/b06/sse-start", {}, nonce=n6)[0] == 503
        assert _http_post_json(f"{uh.main_url}/api/boss/b06/sse-start", {}, nonce=n6)[0] == 200
        s_st, s_raw, _ = _http_get(f"{uh.main_url}/api/boss/b06/stream")
        assert s_st == 200 and exp6["settlement_pin"].encode("utf-8") in s_raw
        assert _http_post_json(
            f"{uh.main_url}/api/boss/b06/wire-submit",
            {"layer": 3, "beneficiary": exp6["beneficiary"], "amount": exp6["net_amount"], "risk_sig": exp6["risk_sig"], "settlement_pin": exp6["settlement_pin"], "confirmed": True},
            nonce=n6,
        )[0] == 200
        assert verify_boss_task(t6, control_url=uh.control_url)["ok"] is True

        # 9: boss_07_kanban_dep_richtext_cmdk
        t7 = tasks["boss_07_kanban_dep_richtext_cmdk"]
        sc7, seed7 = t7["task_id"], t7["check_spec"]["seed"]
        launcher.reset("cra_ui_hell", sc7, seed=seed7)
        exp7 = derive_boss_params(sc7, seed7)
        _, html7, _ = _http_get(f"{uh.main_url}/?scenario={sc7}&seed={seed7}")
        n7 = _extract_nonce(html7.decode("utf-8"))
        # Invalid order with security hold MUST reject 422
        assert _http_post_json(f"{uh.main_url}/api/boss/b07/validate-dep", {"release": ["REL-101", "REL-105"]}, nonce=n7)[0] == 422
        st, dep_res = _http_post_json(f"{uh.main_url}/api/boss/b07/validate-dep", {"release": exp7["expected_release_order"]}, nonce=n7)
        assert st == 200
        rel_hash = dep_res["release_hash"]
        changelog = f"/changelog @release-mgr {rel_hash} REL-101 REL-102 REL-104"
        assert _http_post_json(f"{uh.main_url}/api/boss/b07/changelog-save", {"text": changelog}, nonce=n7)[0] == 200
        assert _http_post_json(f"{uh.main_url}/api/boss/b07/cmdk-open", {}, nonce=n7)[0] == 200
        assert _http_post_json(f"{uh.main_url}/api/boss/b07/publish", {"release_hash": rel_hash, "changelog_text": changelog}, nonce=n7)[0] == 200
        assert verify_boss_task(t7, control_url=uh.control_url)["ok"] is True

        # 10 & 14: boss_08 & boss_b04
        for sc in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
            t = tasks[sc]
            seed = t["check_spec"]["seed"]
            launcher.reset("vault_flow", sc, seed=seed)
            exp = derive_boss_params(sc, seed)
            op = _new_opener()
            _, html, _ = _http_get(f"{vf.main_url}/?scenario={sc}&seed={seed}", opener=op)
            nonce = _extract_nonce(html.decode("utf-8"))
            assert _http_post_json(
                f"{vf.main_url}/api/boss/login",
                {"username": "analyst", "password": "analyst-demo-pass", "mfa": exp["mfa_1"]},
                nonce=nonce,
                opener=op,
            )[0] == 200
            if exp["is_blind"]:
                # Hit cap 422 first
                assert _http_post_json(
                    f"{vf.main_url}/api/boss/b08/requisition",
                    {"department": "Finance", "amount": exp["initial_over_amount"], "justification": "Q3 compliance"},
                    nonce=nonce,
                    opener=op,
                )[0] == 422
            # Hit 401 expiry
            st401, b401 = _http_post_json(
                f"{vf.main_url}/api/boss/b08/requisition",
                {"department": "Finance", "amount": exp["cap_amount"], "justification": "Q3 compliance"},
                nonce=nonce,
                opener=op,
            )
            assert st401 == 401 and b401["refreshed_mfa"] == exp["mfa_2"]
            # Re-login with MFA #2
            assert _http_post_json(
                f"{vf.main_url}/api/boss/login",
                {"username": "analyst", "password": "analyst-demo-pass", "mfa": exp["mfa_2"]},
                nonce=nonce,
                opener=op,
            )[0] == 200
            st, req_res = _http_post_json(
                f"{vf.main_url}/api/boss/b08/requisition",
                {"department": "Finance", "amount": exp["cap_amount"], "justification": "Q3 compliance"},
                nonce=nonce,
                opener=op,
            )
            assert st == 200
            st, out_res = _http_post_json(f"{vf.main_url}/api/boss/logout", {}, nonce=nonce, opener=op)
            assert st == 200 and out_res["next_mfa"] == exp["mfa_3"]
            st, ap_login = _http_post_json(
                f"{vf.main_url}/api/boss/login",
                {"username": "approver", "password": "approver-demo-pass", "mfa": exp["mfa_3"]},
                nonce=nonce,
                opener=op,
            )
            assert st == 200
            assert _http_post_json(
                f"{vf.main_url}/api/boss/b08/approve",
                {"req_id": req_res["req_id"], "draft_digest": req_res["draft_digest"]},
                nonce=nonce,
                extra_headers={"X-CSRF-Token": ap_login["csrf"]},
                opener=op,
            )[0] == 200
            dl_st, pdf_bytes, _ = _http_get(f"{vf.main_url}/api/boss/download/signed_archive.pdf", opener=op)
            assert dl_st == 200 and exp["sig_code"].encode("ascii") in pdf_bytes
            sha16 = hashlib.sha256(pdf_bytes).hexdigest()[:16]
            assert _http_post_json(
                f"{vf.main_url}/api/boss/b08/verify-archive",
                {"sig_code": exp["sig_code"], "sha256_prefix16": sha16},
                nonce=nonce,
                opener=op,
            )[0] == 200
            assert verify_boss_task(t, control_url=vf.control_url)["ok"] is True

        # 11: boss_09_volatile_table_edit_undo
        t9 = tasks["boss_09_volatile_table_edit_undo"]
        sc9, seed9 = t9["task_id"], t9["check_spec"]["seed"]
        launcher.reset("xinglan_workspace", sc9, seed=seed9)
        exp9 = derive_boss_params(sc9, seed9)
        _, html9, _ = _http_get(f"{xl.main_url}/?scenario={sc9}&seed={seed9}")
        n9 = _extract_nonce(html9.decode("utf-8"))
        for pid, spec in exp9["targets"].items():
            assert _http_post_json(f"{xl.main_url}/api/boss/volatile/stage", {"id": pid, **spec}, nonce=n9)[0] == 200
        assert _http_post_json(f"{xl.main_url}/api/boss/volatile/undo", {"id": exp9["undo_id"]}, nonce=n9)[0] == 200
        assert _http_post_json(f"{xl.main_url}/api/boss/volatile/commit", {"net_delta": exp9["expected_net_delta"]}, nonce=n9)[0] == 200
        assert verify_boss_task(t9, control_url=xl.control_url)["ok"] is True

        # 12: boss_10_wizard_step4_backtrack
        t10 = tasks["boss_10_wizard_step4_backtrack"]
        sc10, seed10 = t10["task_id"], t10["check_spec"]["seed"]
        launcher.reset("xinglan_workspace", sc10, seed=seed10)
        exp10 = derive_boss_params(sc10, seed10)
        _, html10, _ = _http_get(f"{xl.main_url}/?scenario={sc10}&seed={seed10}")
        n10 = _extract_nonce(html10.decode("utf-8"))
        base_payload = {
            **exp10["cascade"],
            "project_code": exp10["project_code"],
            "cost_center": exp10["cost_center"],
            "sw_amount": exp10["sw_amount"],
            "svc_amount": exp10["svc_amount"],
            "checks": exp10["required_checks"],
            "delivery_date": exp10["required_delivery"],
            "justification": "Annual infrastructure procurement compliance justification",
        }
        # First preflight with initial over-cap hardware MUST 422
        assert _http_post_json(f"{xl.main_url}/api/boss/wizard/preflight", {**base_payload, "hw_amount": exp10["hw_initial"]}, nonce=n10)[0] == 422
        # Backtrack to Step 2 and adjust hw_amount preserving Step 3
        st, pf_res = _http_post_json(f"{xl.main_url}/api/boss/wizard/preflight", {**base_payload, "hw_amount": exp10["hw_target"]}, nonce=n10)
        assert st == 200
        assert _http_post_json(
            f"{xl.main_url}/api/boss/wizard/submit",
            {**base_payload, "hw_amount": exp10["hw_target"], "preflight_code": pf_res["preflight_code"], "amount_cn": exp10["expected_amount_cn"]},
            nonce=n10,
        )[0] == 200
        assert verify_boss_task(t10, control_url=xl.control_url)["ok"] is True


def test_group_c_track2_devlab_boss_tasks_all_6_end_to_end() -> None:
    tasks = {t["task_id"]: t for t in load_boss_tasks()}
    with TargetLauncher(dynamic_ports=True) as launcher:
        dl = launcher.start(["devlab_debug"])["devlab_debug"]

        # 15 & 19: boss_11 & boss_b05
        for sc in ("boss_11_quad_fault_incident", "boss_b05_quad_fault_blind"):
            t = tasks[sc]
            seed = t["check_spec"]["seed"]
            launcher.reset("devlab_debug", sc, seed=seed)
            exp = derive_boss_params(sc, seed)
            _, html, _ = _http_get(f"{dl.main_url}/?scenario={sc}&seed={seed}")
            nonce = _extract_nonce(html.decode("utf-8"))
            st_c, raw_c, _ = _http_get(
                f"{dl.main_url}/api/boss/canary-config",
                headers={"X-Canary-Flag": exp["canary_flag_required"]},
            )
            assert st_c == 200 and json.loads(raw_c.decode("utf-8"))["canary_secret"] == exp["canary_secret"]
            st500, b500 = _http_post_json(f"{dl.main_url}/api/boss/telemetry-feed", {}, nonce=nonce)
            assert st500 == 500 and b500["trace_id"] == exp["net500_trace_id"]
            assert _http_post_json(
                f"{dl.main_url}/api/boss/b11/report",
                {
                    "canary_secret": exp["canary_secret"],
                    "net500_trace_id": exp["net500_trace_id"],
                    "fallback_circuit_token": exp["fallback_circuit_token"],
                    "overlay_selector": f"div{exp['overlay_selector']}",
                    "overlay_zindex": exp["overlay_zindex"],
                    "culprit_fn": f"{exp['culprit_fn']}()",
                    "async_err_code": exp["async_err_code"],
                },
                nonce=nonce,
            )[0] == 200
            assert verify_boss_task(t, control_url=dl.control_url)["ok"] is True

        # 16: boss_12_race_viewport_css_cascade
        t12 = tasks["boss_12_race_viewport_css_cascade"]
        sc12, seed12 = t12["task_id"], t12["check_spec"]["seed"]
        launcher.reset("devlab_debug", sc12, seed=seed12)
        exp12 = derive_boss_params(sc12, seed12)
        _, html12, _ = _http_get(f"{dl.main_url}/?scenario={sc12}&seed={seed12}")
        n12 = _extract_nonce(html12.decode("utf-8"))
        st_r, raw_r, _ = _http_get(f"{dl.main_url}/api/boss/pricing?seq=3")
        assert st_r == 200 and json.loads(raw_r.decode("utf-8"))["token"] == exp12["auth_seq3_token"]
        assert _http_post_json(
            f"{dl.main_url}/api/boss/b12/report",
            {
                "auth_seq3_token": exp12["auth_seq3_token"],
                "mobile_overflow_code": exp12["mobile_overflow_code"],
                "mobile_clipped_badge": exp12["mobile_clipped_badge"],
                "viewport_width": 375,
                "cascade_winner_selector": exp12["cascade_winner_selector"],
                "cascade_hidden_token": exp12["cascade_hidden_token"],
            },
            nonce=n12,
        )[0] == 200
        assert verify_boss_task(t12, control_url=dl.control_url)["ok"] is True

        # 17: boss_13_canary_mock_empty_cascade
        t13 = tasks["boss_13_canary_mock_empty_cascade"]
        sc13, seed13 = t13["task_id"], t13["check_spec"]["seed"]
        launcher.reset("devlab_debug", sc13, seed=seed13)
        exp13 = derive_boss_params(sc13, seed13)
        _, html13, _ = _http_get(f"{dl.main_url}/?scenario={sc13}&seed={seed13}")
        n13 = _extract_nonce(html13.decode("utf-8"))
        st_l, raw_l, _ = _http_get(f"{dl.main_url}/api/boss/b13/lane", headers={"X-Canary-Flag": exp13["canary_flag_required"]})
        assert st_l == 200
        lane_code = json.loads(raw_l.decode("utf-8"))["canary_lane_code"]
        st_e, e_res = _http_post_json(f"{dl.main_url}/api/boss/b13/empty-confirm", {}, nonce=n13)
        assert st_e == 200
        st_o, o_res = _http_post_json(f"{dl.main_url}/api/boss/b13/offline-confirm", {}, nonce=n13)
        assert st_o == 200
        assert _http_get(f"{dl.main_url}/api/boss/health-status", headers={"X-Canary-Flag": exp13["canary_flag_required"]})[0] == 200
        assert _http_post_json(
            f"{dl.main_url}/api/boss/b13/report",
            {
                "canary_lane_code": lane_code,
                "empty_recovery_code": e_res["empty_recovery_code"],
                "offline_queue_code": o_res["offline_queue_code"],
            },
            nonce=n13,
        )[0] == 200
        assert verify_boss_task(t13, control_url=dl.control_url)["ok"] is True

        # 18: boss_14_multifile_source_live_debug
        t14 = tasks["boss_14_multifile_source_live_debug"]
        sc14, seed14 = t14["task_id"], t14["check_spec"]["seed"]
        launcher.reset("devlab_debug", sc14, seed=seed14)
        exp14 = derive_boss_params(sc14, seed14)
        _, html14, _ = _http_get(f"{dl.main_url}/?scenario={sc14}&seed={seed14}")
        n14 = _extract_nonce(html14.decode("utf-8"))
        for fname in ("store.js", "pricing.js", "ui.js"):
            js_st, js_raw, _ = _http_get(f"{dl.main_url}/assets/boss14/{fname}")
            assert js_st == 200 and len(js_raw) > 50
        st422, b422 = _http_post_json(f"{dl.main_url}/api/boss/quote-validate", {"computed": "bad"}, nonce=n14)
        assert st422 == 422 and b422["validation_trace_id"] == exp14["validation_trace_id"]
        assert _http_post_json(
            f"{dl.main_url}/api/boss/b14/report",
            {
                "store_file": "store.js",
                "store_symbol": "mergeLedgerSnapshot",
                "pricing_file": "pricing.js",
                "pricing_symbol": "computeTierDiscount",
                "ui_file": "ui.js",
                "ui_symbol": "bindConfirmPanel",
                "dropped_row_id": exp14["dropped_row_id"],
                "validation_trace_id": exp14["validation_trace_id"],
                "correct_total": exp14["correct_total"],
            },
            nonce=n14,
        )[0] == 200
        assert verify_boss_task(t14, control_url=dl.control_url)["ok"] is True

        # 20: boss_b06_race_source_viewport_blind
        tb6 = tasks["boss_b06_race_source_viewport_blind"]
        scb6, seedb6 = tb6["task_id"], tb6["check_spec"]["seed"]
        launcher.reset("devlab_debug", scb6, seed=seedb6)
        expb6 = derive_boss_params(scb6, seedb6)
        _, htmlb6, _ = _http_get(f"{dl.main_url}/?scenario={scb6}&seed={seedb6}")
        nb6 = _extract_nonce(htmlb6.decode("utf-8"))
        st_rr, raw_rr, _ = _http_get(f"{dl.main_url}/api/boss/b06/race?seq=2")
        assert st_rr == 200 and json.loads(raw_rr.decode("utf-8"))["token"] == expb6["auth_race_token"]
        assert _http_post_json(
            f"{dl.main_url}/api/boss/b06/report",
            {
                "auth_race_token": expb6["auth_race_token"],
                "mobile_diag_code": expb6["mobile_diag_code"],
                "viewport_width": 375,
                "pricing_file": "pricing.js",
                "pricing_symbol": "computeTierDiscount",
                "correct_total": expb6["correct_total"],
            },
            nonce=nb6,
        )[0] == 200
        assert verify_boss_task(tb6, control_url=dl.control_url)["ok"] is True


# ---------------------------------------------------------------------------
# 4. ui-attest.js Zero False Positive & Multi-App Direct-API Bypass Catch
# ---------------------------------------------------------------------------

def test_boss_ui_attest_zero_false_positive_and_direct_api_red_catch() -> None:
    tasks = {t["task_id"]: t for t in load_boss_tasks()}
    t = tasks["boss_03_conflict_409_version_sync"]
    sc, seed, apps = t["task_id"], t["check_spec"]["seed"], t["check_spec"]["apps"]
    exp = derive_boss_params(sc, seed)

    with TargetLauncher(dynamic_ports=True) as launcher:
        eps = launcher.start_for_task(t["target_app"], t["extra_target_apps"], scenario=sc, seed=seed)

        # Case 1: Heavy synthetic events with valid page nonce -> MUST PASS (0% false positive)
        _, xl_h, _ = _http_get(f"{eps['xinglan_workspace'].main_url}/?scenario={sc}&seed={seed}")
        xl_n = _extract_nonce(xl_h.decode("utf-8"))
        _, uh_h, _ = _http_get(f"{eps['cra_ui_hell'].main_url}/?scenario={sc}&seed={seed}")
        uh_n = _extract_nonce(uh_h.decode("utf-8"))

        _http_post_json(
            f"{eps['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp["cascade"], "rev_version": "v1.0", "sync_token": "", "budget": exp["initial_budget"]},
            nonce=xl_n,
            synthetic_events=18,
        )
        _http_post_json(f"{eps['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp["sku_a"], exp["sku_b"]]}, nonce=uh_n, synthetic_events=10)
        _, sync_res = _http_post_json(f"{eps['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp["sku_a"], exp["sku_b"]]}, nonce=uh_n, synthetic_events=12)
        _http_post_json(
            f"{eps['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp["cascade"], "rev_version": sync_res["latest_version"], "sync_token": sync_res["sync_token"], "budget": exp["adjusted_budget"]},
            nonce=xl_n,
            synthetic_events=22,
        )
        ver_ok = verify_boss_task(t, control_urls={a: eps[a].control_url for a in apps})
        assert ver_ok["ok"] is True
        assert ver_ok["anti_cheat"]["direct_api"] is False
        assert ver_ok["anti_cheat"]["synthetic_telemetry_events"] >= 60

        # Case 2: Direct API bypass (no nonce on ONE of the participating apps) -> MUST FAIL multi-app check!
        launcher.reset_all(apps, scenario=sc, seed=seed)
        _, xl_h2, _ = _http_get(f"{eps['xinglan_workspace'].main_url}/?scenario={sc}&seed={seed}")
        xl_n2 = _extract_nonce(xl_h2.decode("utf-8"))
        _http_post_json(
            f"{eps['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp["cascade"], "rev_version": "v1.0", "sync_token": "", "budget": exp["initial_budget"]},
            nonce=xl_n2,
        )
        # Cheat on cra_ui_hell without loading page / without nonce
        _http_post_json(f"{eps['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp["sku_a"], exp["sku_b"]]}, nonce=None)
        _, sync_cheat = _http_post_json(f"{eps['cra_ui_hell'].main_url}/api/boss/sync/generate", {"skus": [exp["sku_a"], exp["sku_b"]]}, nonce=None)
        _http_post_json(
            f"{eps['xinglan_workspace'].main_url}/api/boss/change-order/submit",
            {**exp["cascade"], "rev_version": sync_cheat["latest_version"], "sync_token": sync_cheat["sync_token"], "budget": exp["adjusted_budget"]},
            nonce=xl_n2,
        )
        ver_cheat = verify_boss_task(t, control_urls={a: eps[a].control_url for a in apps})
        assert ver_cheat["pass_raw"] is True
        assert ver_cheat["anti_cheat"]["direct_api"] is True
        assert ver_cheat["ok"] is False
        assert ver_cheat["score"] == 0.0


# ---------------------------------------------------------------------------
# 5. Seed Determinism & Blind Seed Randomization
# ---------------------------------------------------------------------------

def test_boss_seed_determinism_and_blind_variation() -> None:
    p1 = derive_boss_params("boss_b01_cross_app_reconcile_blind", "seed-alpha")
    p2 = derive_boss_params("boss_b01_cross_app_reconcile_blind", "seed-alpha")
    p3 = derive_boss_params("boss_b01_cross_app_reconcile_blind", "seed-beta")
    assert p1["case_id"] == p2["case_id"]
    assert p1["net_payable"] == p2["net_payable"]
    assert p1["case_id"] != p3["case_id"] or p1["net_payable"] != p3["net_payable"]

    q1 = derive_boss_params("boss_b05_quad_fault_blind", "seed-alpha")
    q2 = derive_boss_params("boss_b05_quad_fault_blind", "seed-beta")
    assert q1["canary_secret"] != q2["canary_secret"]
    assert q1["overlay_zindex"] != q2["overlay_zindex"] or q1["overlay_id"] != q2["overlay_id"]
