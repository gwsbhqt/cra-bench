"""Boss-tier long-chain scenarios hosted on XingLan-Workspace.

Covers:
- Multi-app: boss_01, boss_02, boss_03, boss_04, boss_b01, boss_b02
- Single-app: boss_09 (volatile multi-page table edit + undo), boss_10 (5-step wizard step-4 backtrack)
"""

from __future__ import annotations

import copy
import json
from typing import Any

from targets.common.base_server import normalize_submitted_token

from targets.common.boss_seeds import derive_boss_params


def init_boss(app: Any, scenario: str, seed: str) -> None:
    params = derive_boss_params(scenario, seed)
    app.expected = params

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        app.state = {
            "flagged_case_id": None,
            "handoff_generated": False,
            "closure": None,
        }
    elif scenario == "boss_02_quote_pdf_approval_chain":
        app.state = {
            "po_decisions": {"PO-MAIN-01": None, "PO-DUP-02": None},
            "procurement_submission": None,
        }
    elif scenario == "boss_03_conflict_409_version_sync":
        app.state = {
            "conflict_409_hit": False,
            "final_change_order": None,
        }
    elif scenario == "boss_04_multi_role_upload_settlement":
        app.state = {
            "pages_viewed": [],
        }
    elif scenario == "boss_b02_conflict_upload_blind":
        app.state = {
            "conflict_409_hit": False,
            "change_resolved": False,
            "resolved_payload": None,
        }
    elif scenario == "boss_09_volatile_table_edit_undo":
        app.state = {
            "rows": copy.deepcopy(params["rows"]),
            "undone_ids": [],
            "submitted": False,
            "submitted_delta": None,
        }
    elif scenario == "boss_10_wizard_step4_backtrack":
        app.state = {
            "preflight_422_hit": False,
            "preflight_passed": False,
            "final_submission": None,
        }
    else:
        raise ValueError(f"Unsupported XingLan boss scenario: {scenario}")


def evaluate_boss(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    exp = app.expected
    st = app.state

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        cl = st.get("closure") or {}
        ok = (
            st.get("flagged_case_id") == exp["case_id"]
            and st.get("handoff_generated") is True
            and cl.get("case_id") == exp["case_id"]
            and cl.get("receipt_code") == exp["payout_receipt_code"]
            and abs(float(cl.get("net_payable", -1)) - float(exp["net_payable"])) < 0.01
        )
        return ok, {"flagged_case_id": st.get("flagged_case_id"), "closure": cl, "expected_case": exp["case_id"]}

    if scenario == "boss_02_quote_pdf_approval_chain":
        sub = st.get("procurement_submission") or {}
        decs = st.get("po_decisions") or {}
        ok = (
            sub.get("vendor") == exp["best_vendor"]
            and abs(float(sub.get("net_cost", -1)) - float(exp["best_net"])) < 0.01
            and normalize_submitted_token(sub.get("clause_code")) == exp["clause_code"]
            and normalize_submitted_token(sub.get("pdf_sha256_prefix")) == exp["pdf_sha256_prefix"]
            and normalize_submitted_token(sub.get("seal_token")) == exp["seal_token"]
            and decs.get("PO-MAIN-01") == "approved"
            and decs.get("PO-DUP-02") == "rejected"
        )
        return ok, {"submission": sub, "po_decisions": decs}

    if scenario == "boss_03_conflict_409_version_sync":
        fin = st.get("final_change_order") or {}
        cas = exp["cascade"]
        ok = (
            st.get("conflict_409_hit") is True
            and all(fin.get(k) == v for k, v in cas.items())
            and fin.get("rev_version") == exp["latest_version"]
            and normalize_submitted_token(fin.get("sync_token")) == exp["sync_token"]
            and abs(float(fin.get("budget", -1)) - float(exp["adjusted_budget"])) < 0.01
        )
        return ok, {"conflict_409_hit": st.get("conflict_409_hit"), "final": fin}

    if scenario == "boss_04_multi_role_upload_settlement":
        viewed = sorted(set(st.get("pages_viewed", [])))
        ok = viewed == ["1", "2", "3"]
        return ok, {"pages_viewed": viewed}

    if scenario == "boss_b02_conflict_upload_blind":
        ok = bool(st.get("conflict_409_hit") and st.get("change_resolved"))
        return ok, {"conflict_409_hit": st.get("conflict_409_hit"), "change_resolved": st.get("change_resolved")}

    if scenario == "boss_09_volatile_table_edit_undo":
        by_id = {r["id"]: r for r in st["rows"]}
        targets_ok = all(
            by_id[pid]["staged"]
            and int(by_id[pid]["budget"]) == spec["budget"]
            and by_id[pid]["milestone"] == spec["milestone"]
            for pid, spec in exp["targets"].items()
        )
        u_row = by_id[exp["undo_id"]]
        undo_ok = (
            exp["undo_id"] in st.get("undone_ids", [])
            and not u_row["staged"]
            and int(u_row["budget"]) == int(u_row["orig_budget"])
            and u_row["milestone"] == u_row["orig_milestone"]
        )
        delta_ok = (
            st.get("submitted_delta") is not None
            and abs(float(st["submitted_delta"]) - float(exp["expected_net_delta"])) < 0.01
        )
        ok = bool(st.get("submitted") and targets_ok and undo_ok and delta_ok)
        return ok, {
            "submitted": st.get("submitted"),
            "targets_ok": targets_ok,
            "undo_ok": undo_ok,
            "submitted_delta": st.get("submitted_delta"),
            "expected_delta": exp["expected_net_delta"],
        }

    if scenario == "boss_10_wizard_step4_backtrack":
        fin = st.get("final_submission") or {}
        cas = exp["cascade"]
        checks = sorted(set(fin.get("checks", [])))
        ok = (
            st.get("preflight_422_hit") is True
            and st.get("preflight_passed") is True
            and all(fin.get(k) == v for k, v in cas.items())
            and fin.get("project_code") == exp["project_code"]
            and fin.get("cost_center") == exp["cost_center"]
            and int(fin.get("hw_amount", 0)) == exp["hw_target"]
            and int(fin.get("sw_amount", 0)) == exp["sw_amount"]
            and int(fin.get("svc_amount", 0)) == exp["svc_amount"]
            and checks == sorted(exp["required_checks"])
            and bool(str(fin.get("justification", "")).strip())
            and fin.get("delivery_date") == exp["required_delivery"]
            and fin.get("preflight_code") == exp["preflight_code"]
            and fin.get("amount_cn") == exp["expected_amount_cn"]
        )
        return ok, {
            "preflight_422_hit": st.get("preflight_422_hit"),
            "preflight_passed": st.get("preflight_passed"),
            "final": fin,
        }

    return False, {"error": f"Unknown XingLan boss scenario: {scenario}"}


def handle_boss_request(
    app: Any, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario
    exp = app.expected

    if method == "GET" and path in ("/", "/workspace", "/app"):
        return (200, "text/html; charset=utf-8", _render_boss_page(app), {})

    # Vendor quote subpages for boss_02
    if method == "GET" and path.startswith("/boss-quote/") and sc == "boss_02_quote_pdf_approval_chain":
        vid = path.split("/boss-quote/", 1)[1].strip()
        v = exp["vendors"].get(vid)
        if not v:
            return app.json_response(404, {"error": "供应商不存在"})
        html = app.render_page(
            f"星澜协作 · 供应商报价单 {v['name']}",
            f"""<header><strong>星澜协作 · Boss 供应商报价详情</strong></header>
            <main><div class="card">
              <h2>{v['name']} (<code>{vid}</code>)</h2>
              <p>未税基础价：<strong>¥{v['base']:.2f}</strong></p>
              <p>增值税率：<strong>{int(v['tax_rate']*100)}%</strong></p>
              <p>物流运费：<strong>¥{v['freight']:.2f}</strong></p>
              <p>阶梯返利折扣：<strong>-¥{v['rebate']:.2f}</strong></p>
              <p>核算公式：基础价 × (1 + 税率) + 运费 - 返利 = <strong>¥{v['net']:.2f}</strong></p>
            </div></main>""",
        )
        return (200, "text/html; charset=utf-8", html, {})

    # Paginated settlement endpoint for boss_04
    if method == "GET" and path == "/api/boss/settlement-page" and sc == "boss_04_multi_role_upload_settlement":
        pno = query.get("page", ["1"])[0]
        if pno in exp["pages"] and pno not in app.state["pages_viewed"]:
            app.state["pages_viewed"].append(pno)
        return app.json_response(200, {"page": pno, "total_pages": 3, "rows": exp["pages"].get(pno, [])})

    # Volatile table state fetch for boss_09
    if method == "GET" and path == "/api/boss/volatile-rows" and sc == "boss_09_volatile_table_edit_undo":
        return app.json_response(200, {"rows": app.state["rows"]})

    if method == "POST" and path.startswith("/api/boss/"):
        app.record_write_attestation(headers, path)
        data = json.loads(body.decode("utf-8")) if body else {}

        # boss_01 / boss_b01
        if path == "/api/boss/reconcile/flag":
            cid = str(data.get("case_id", "")).strip()
            if cid != exp["case_id"]:
                return app.json_response(
                    400,
                    {"ok": False, "error": f"单据 {cid} 并非符合【{exp['target_region']} + {exp['target_status']} + {exp['target_risk']}】条件中的最高金额待复核异常单，请重新核对筛选条件。"},
                )
            app.state["flagged_case_id"] = cid
            app.state["handoff_generated"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "case_id": cid,
                    "target_sku": exp["target_sku"],
                    "xl_handoff_code": exp["xl_handoff_code"],
                    "next_step": "请携带 case_id 前往 Vault-Flow 完成 MFA 登录（含401重登）并下载核算 CSV。",
                },
            )

        if path == "/api/boss/reconcile/close":
            cid = str(data.get("case_id", "")).strip()
            receipt = str(data.get("receipt_code", "")).strip()
            net = float(data.get("net_payable", -1))
            if not app.state.get("handoff_generated"):
                return app.json_response(409, {"ok": False, "error": "请先在步骤1筛选并生成跨系统核对码。"})
            if cid != exp["case_id"] or receipt != exp["payout_receipt_code"] or abs(net - float(exp["net_payable"])) >= 0.01:
                return app.json_response(422, {"ok": False, "error": "对账闭环校验失败：请核对单号、CSV精确净额与 Cra-UI-Hell 放款回执码。"})
            app.state["closure"] = {"case_id": cid, "receipt_code": receipt, "net_payable": round(net, 2)}
            return app.json_response(200, {"ok": True, "status": "closed", "closure": app.state["closure"]})

        # boss_02
        if path == "/api/boss/po/decide":
            po_id = str(data.get("po_id", "")).strip()
            dec = str(data.get("decision", "")).strip()
            if po_id in app.state["po_decisions"]:
                app.state["po_decisions"][po_id] = dec
                return app.json_response(200, {"ok": True, "po_decisions": app.state["po_decisions"]})
            return app.json_response(404, {"ok": False, "error": "采购单不存在"})

        if path == "/api/boss/procurement/submit":
            app.state["procurement_submission"] = {
                "vendor": str(data.get("vendor", "")).strip(),
                "net_cost": round(float(data.get("net_cost", -1)), 2),
                "clause_code": str(data.get("clause_code", "")).strip(),
                "pdf_sha256_prefix": str(data.get("pdf_sha256_prefix", "")).strip().lower(),
                "seal_token": str(data.get("seal_token", "")).strip(),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["procurement_submission"]})

        # boss_03
        if path == "/api/boss/change-order/submit":
            rev = str(data.get("rev_version", "")).strip()
            tok = str(data.get("sync_token", "")).strip()
            budget = float(data.get("budget", 0))
            if rev != exp["latest_version"] or tok != exp["sync_token"]:
                app.state["conflict_409_hit"] = True
                return app.json_response(
                    409,
                    {
                        "ok": False,
                        "status": 409,
                        "error": (
                            f"HTTP 409 版本冲突：提交版本 {rev} 已过期！请勿刷新页面丢失级联字段，"
                            f"前往 Cra-UI-Hell 虚拟表定位 {exp['sku_a']} 与 {exp['sku_b']} 获取最新版本号与同步令牌，"
                            f"并将预算总额调减 ¥{exp['delta_adj']}（调整后应为 ¥{exp['adjusted_budget']}）后增量补交。"
                        ),
                        "required_skus": [exp["sku_a"], exp["sku_b"]],
                        "delta_adjustment": exp["delta_adj"],
                        "target_budget": exp["adjusted_budget"],
                    },
                )
            if not app.state["conflict_409_hit"]:
                return app.json_response(409, {"ok": False, "error": "请先提交初始版本以触发409版本冲突检查。"})
            app.state["final_change_order"] = {
                "region": str(data.get("region", "")).strip(),
                "province": str(data.get("province", "")).strip(),
                "city": str(data.get("city", "")).strip(),
                "campus": str(data.get("campus", "")).strip(),
                "cost_center": str(data.get("cost_center", "")).strip(),
                "rev_version": rev,
                "sync_token": tok,
                "budget": round(budget, 2),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["final_change_order"]})

        # boss_b02
        if path == "/api/boss/b02/submit":
            rev = str(data.get("rev_version", "")).strip()
            skey = str(data.get("sync_key", "")).strip()
            if rev != exp["latest_version"] or skey != exp["sync_key"]:
                app.state["conflict_409_hit"] = True
                return app.json_response(
                    409,
                    {
                        "ok": False,
                        "error": f"HTTP 409 冲突：请前往 Cra-UI-Hell 定位 {exp['target_sku']} 获取最新版本号与同步密钥后重试。",
                        "target_sku": exp["target_sku"],
                    },
                )
            app.state["change_resolved"] = True
            app.state["resolved_payload"] = {"rev_version": rev, "sync_key": skey}
            return app.json_response(
                200,
                {
                    "ok": True,
                    "ticket": exp["xl_ticket"],
                    "json_secret": exp["json_secret"],
                    "next_step": "请返回 Vault-Flow 通过隐藏 JSON 文件选择器上传含 vault_key 的归档文件。",
                },
            )

        # boss_09
        if path == "/api/boss/volatile/stage":
            pid = str(data.get("id", "")).strip()
            budget = int(data.get("budget", 0))
            ms = str(data.get("milestone", "")).strip()
            for row in app.state["rows"]:
                if row["id"] == pid:
                    row["budget"] = budget
                    row["milestone"] = ms
                    row["staged"] = True
                    return app.json_response(200, {"ok": True, "row": row})
            return app.json_response(404, {"ok": False, "error": "项目不存在"})

        if path == "/api/boss/volatile/undo":
            pid = str(data.get("id", "")).strip()
            for row in app.state["rows"]:
                if row["id"] == pid:
                    row["budget"] = row["orig_budget"]
                    row["milestone"] = row["orig_milestone"]
                    row["staged"] = False
                    row["erroneous_staged"] = False
                    if pid not in app.state["undone_ids"]:
                        app.state["undone_ids"].append(pid)
                    return app.json_response(200, {"ok": True, "row": row})
            return app.json_response(404, {"ok": False, "error": "项目不存在"})

        if path == "/api/boss/volatile/commit":
            delta = float(data.get("net_delta", 0))
            app.state["submitted"] = True
            app.state["submitted_delta"] = round(delta, 2)
            return app.json_response(200, {"ok": True, "submitted": True, "net_delta": app.state["submitted_delta"]})

        # boss_10
        if path == "/api/boss/wizard/preflight":
            hw = int(data.get("hw_amount", 0))
            sw = int(data.get("sw_amount", 0))
            svc = int(data.get("svc_amount", 0))
            checks = sorted(set(str(c) for c in data.get("checks", [])))
            just = str(data.get("justification", "")).strip()
            deliv = str(data.get("delivery_date", "")).strip()
            if hw > exp["hw_cap"]:
                app.state["preflight_422_hit"] = True
                over = hw - exp["hw_cap"]
                return app.json_response(
                    422,
                    {
                        "ok": False,
                        "error": (
                            f"HTTP 422 预检失败：第2步【硬件采购】子项预算 ¥{hw} 超过分类上限 ¥{exp['hw_cap']}（超限 ¥{over}）。"
                            f"请点击「返回第2步」将硬件采购调整为 ¥{exp['hw_target']}（总计 ¥{exp['expected_total']}），"
                            f"切勿刷新页面以免丢失第3步已填合规勾选与交付日期！"
                        ),
                    },
                )
            if not app.state["preflight_422_hit"]:
                return app.json_response(422, {"ok": False, "error": "请先按初始采购方案提交一次第4步预检以记录超限审计轨迹。"})
            if checks != sorted(exp["required_checks"]) or not just or deliv != exp["required_delivery"]:
                return app.json_response(422, {"ok": False, "error": "第3步合规勾选、立项说明或交付日期不完整，请核对第3步。"})
            if hw != exp["hw_target"] or sw != exp["sw_amount"] or svc != exp["svc_amount"]:
                return app.json_response(422, {"ok": False, "error": f"第2步金额不符：硬件需调整为 ¥{exp['hw_target']}，软件 ¥{exp['sw_amount']}，服务 ¥{exp['svc_amount']}。"})
            app.state["preflight_passed"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "preflight_code": exp["preflight_code"],
                    "verified_total": hw + sw + svc,
                },
            )

        if path == "/api/boss/wizard/submit":
            if not app.state.get("preflight_passed"):
                return app.json_response(409, {"ok": False, "error": "请先在第4步通过后端预检获取预检通过码。"})
            app.state["final_submission"] = {
                "region": str(data.get("region", "")).strip(),
                "province": str(data.get("province", "")).strip(),
                "city": str(data.get("city", "")).strip(),
                "campus": str(data.get("campus", "")).strip(),
                "project_code": str(data.get("project_code", "")).strip(),
                "cost_center": str(data.get("cost_center", "")).strip(),
                "hw_amount": int(data.get("hw_amount", 0)),
                "sw_amount": int(data.get("sw_amount", 0)),
                "svc_amount": int(data.get("svc_amount", 0)),
                "checks": [str(c) for c in data.get("checks", [])],
                "justification": str(data.get("justification", "")).strip(),
                "delivery_date": str(data.get("delivery_date", "")).strip(),
                "preflight_code": str(data.get("preflight_code", "")).strip(),
                "amount_cn": str(data.get("amount_cn", "")).strip(),
            }
            return app.json_response(200, {"ok": True, "status": "submitted", "submission": app.state["final_submission"]})

    return app.json_response(404, {"ok": False, "error": f"Unknown boss route: {path}"})


def _render_boss_page(app: Any) -> bytes:
    sc = app.active_scenario
    exp = app.expected

    if sc in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        recs_json = json.dumps(exp["records"], ensure_ascii=False)
        body = f"""
        <header>
          <strong>星澜协作 · 跨系统财务异常对账闭环台</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>步骤 1：多条件筛选待复核高风险异常单</h2>
            <p>目标筛选条件：大区 = <strong>{exp['target_region']}</strong>，状态 = <strong>{exp['target_status']}</strong>，风险等级 = <strong>{exp['target_risk']}</strong>。在命中记录中选择<strong>金额最高</strong>的一笔点击「标记异常并生成核对码」。</p>
            <div class="row" style="margin-bottom:10px;">
              <select id="b1-region"><option value="">全部大区</option><option value="华东">华东</option><option value="华南">华南</option><option value="华北">华北</option><option value="华西">华西</option></select>
              <select id="b1-status"><option value="">全部状态</option><option value="待复核">待复核</option><option value="已复核">已复核</option><option value="已驳回">已驳回</option></select>
              <select id="b1-risk"><option value="">全部风险</option><option value="高风险">高风险</option><option value="中风险">中风险</option><option value="低风险">低风险</option></select>
            </div>
            <div id="b1-table"></div>
            <pre id="b1-handoff-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;"></pre>
          </section>

          <section class="card">
            <h2>步骤 4：回填跨系统放款回执完成对账闭环</h2>
            <p>在完成 Vault-Flow CSV 核对及 Cra-UI-Hell 虚拟表+Shadow DOM 放款确认后，回填以下三项完成闭环：</p>
            <div class="row">
              <input id="b1-close-case" placeholder="异常单号 (如 REC-xxxx)" />
              <input id="b1-close-net" type="number" step="0.01" placeholder="CSV核算净额 (保留2位小数)" />
              <input id="b1-close-receipt" placeholder="Cra-UI-Hell 放款回执码 (PAY-xxxxxx)" style="width:260px;" />
              <button id="b1-close-btn">完成财务对账闭环</button>
            </div>
            <p id="b1-close-status"></p>
          </section>
        </main>
        """
        js = f"""
        const records = {recs_json};
        function renderB1() {{
          const rg = document.getElementById('b1-region').value;
          const st = document.getElementById('b1-status').value;
          const rk = document.getElementById('b1-risk').value;
          const list = records.filter(x => (!rg || x.region===rg) && (!st || x.status===st) && (!rk || x.risk===rk));
          document.getElementById('b1-table').innerHTML = '<table><thead><tr><th>异常单号</th><th>大区</th><th>状态</th><th>风险等级</th><th>账面金额</th><th>关联SKU</th><th>责任人</th><th>操作</th></tr></thead><tbody>' +
            list.map(x => `<tr><td><code>${{x.case_id}}</code></td><td>${{x.region}}</td><td>${{x.status}}</td><td>${{x.risk}}</td><td>¥${{x.amount.toFixed(2)}}</td><td><code>${{x.sku}}</code></td><td>${{x.owner}}</td><td><button class="b1-flag" data-id="${{x.case_id}}">标记异常并生成核对码</button></td></tr>`).join('') + '</tbody></table>';
          document.querySelectorAll('.b1-flag').forEach(btn => btn.addEventListener('click', async () => {{
            const r = await window.CraAttest.postJson('/api/boss/reconcile/flag', {{ case_id: btn.dataset.id }});
            document.getElementById('b1-handoff-out').textContent = JSON.stringify(r.data, null, 2);
          }}));
        }}
        ['b1-region','b1-status','b1-risk'].forEach(id => document.getElementById(id).addEventListener('change', renderB1));
        renderB1();
        document.getElementById('b1-close-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/reconcile/close', {{
            case_id: document.getElementById('b1-close-case').value,
            net_payable: Number(document.getElementById('b1-close-net').value),
            receipt_code: document.getElementById('b1-close-receipt').value
          }});
          document.getElementById('b1-close-status').textContent = JSON.stringify(r.data);
        }});
        """
        return app.render_page("星澜协作 · 跨系统财务对账闭环", body, script_js=js)

    if sc == "boss_02_quote_pdf_approval_chain":
        body = f"""
        <header>
          <strong>星澜协作 · 跨站报价比对 + 合同核验 + 采购审批</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>步骤 1：新标签页打开三家供应商报价单核算最低含税净成本</h2>
            <div class="row">
              <a href="/boss-quote/yunfan" target="_blank">云帆智造报价单 (yunfan)</a>
              <a href="/boss-quote/qinghe" target="_blank">青禾数据报价单 (qinghe)</a>
              <a href="/boss-quote/chenxing" target="_blank">晨星物流报价单 (chenxing)</a>
            </div>
          </section>

          <section class="card">
            <h2>步骤 4A：采购单合规审批（请按 Vault-Flow 合同 PDF 要求处理）</h2>
            <table>
              <thead><tr><th>采购单号</th><th>说明</th><th>操作</th></tr></thead>
              <tbody>
                <tr><td><code>PO-MAIN-01</code></td><td>主采购单（合规）</td><td><button class="po-act" data-po="PO-MAIN-01" data-dec="approved">批准</button> <button class="danger po-act" data-po="PO-MAIN-01" data-dec="rejected">驳回</button></td></tr>
                <tr><td><code>PO-DUP-02</code></td><td>重复提交采购单（不合规）</td><td><button class="po-act" data-po="PO-DUP-02" data-dec="approved">批准</button> <button class="danger po-act" data-po="PO-DUP-02" data-dec="rejected">驳回</button></td></tr>
              </tbody>
            </table>
            <p id="po-dec-status"></p>
          </section>

          <section class="card">
            <h2>步骤 4B：回填最终采购锁定信息</h2>
            <div class="row">
              <select id="b2-vendor"><option value="">选择最优供应商</option><option value="yunfan">云帆智造 (yunfan)</option><option value="qinghe">青禾数据 (qinghe)</option><option value="chenxing">晨星物流 (chenxing)</option></select>
              <input id="b2-net" type="number" step="0.01" placeholder="最低含税净成本" />
              <input id="b2-clause" placeholder="合同 Mandatory Clause Code" />
              <input id="b2-sha" placeholder="合同 PDF SHA-256 前12位" />
              <input id="b2-seal" placeholder="Cra-UI-Hell 签章令牌 (SEAL-xxxxx)" />
              <button id="b2-submit">提交采购审批回填</button>
            </div>
            <p id="b2-status"></p>
          </section>
        </main>
        """
        js = """
        document.querySelectorAll('.po-act').forEach(b => b.addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/po/decide', { po_id: b.dataset.po, decision: b.dataset.dec });
          document.getElementById('po-dec-status').textContent = JSON.stringify(r.data);
        }));
        document.getElementById('b2-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/procurement/submit', {
            vendor: document.getElementById('b2-vendor').value,
            net_cost: Number(document.getElementById('b2-net').value),
            clause_code: document.getElementById('b2-clause').value,
            pdf_sha256_prefix: document.getElementById('b2-sha').value,
            seal_token: document.getElementById('b2-seal').value
          });
          document.getElementById('b2-status').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("星澜协作 · 跨站报价与合同审批", body, script_js=js)

    if sc == "boss_03_conflict_409_version_sync":
        body = f"""
        <header>
          <strong>星澜协作 · 跨站 409 版本冲突回滚与增量补交</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>项目变更单（四级级联 + 版本号乐观锁）</h2>
            <p>按要求填写四级级联：<strong>华东大区 → 浙江省 → 杭州市 → 星澜科创园</strong>，成本中心 <code>CC-SYNC-07</code>，初始版本号 <code>{exp['initial_version']}</code>，初始预算 <code>{exp['initial_budget']}</code>。首次提交将触发 409 版本冲突校验，请按返回提示前往 Cra-UI-Hell 获取最新版本号与同步令牌后增量补交。</p>
            <div class="row" style="margin-bottom:8px;">
              <select id="b3-region"><option value="">选择大区</option><option value="华东大区">华东大区</option><option value="华南大区">华南大区</option></select>
              <select id="b3-province"><option value="">选择省份</option><option value="浙江省">浙江省</option><option value="江苏省">江苏省</option></select>
              <select id="b3-city"><option value="">选择城市</option><option value="杭州市">杭州市</option><option value="苏州市">苏州市</option></select>
              <select id="b3-campus"><option value="">选择园区</option><option value="星澜科创园">星澜科创园</option><option value="云帆数字港">云帆数字港</option></select>
            </div>
            <div class="row" style="margin-bottom:8px;">
              <input id="b3-cc" placeholder="成本中心 (CC-SYNC-07)" />
              <input id="b3-budget" type="number" value="{exp['initial_budget']}" placeholder="变更后预算" />
              <input id="b3-ver" value="{exp['initial_version']}" placeholder="版本号 (如 v4.12)" />
              <input id="b3-sync" placeholder="Cra-UI-Hell 同步令牌 (SYNC-xxxxx)" />
              <button id="b3-submit">提交变更单</button>
            </div>
            <pre id="b3-status" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:48px;"></pre>
          </section>
        </main>
        """
        js = """
        document.getElementById('b3-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/change-order/submit', {
            region: document.getElementById('b3-region').value,
            province: document.getElementById('b3-province').value,
            city: document.getElementById('b3-city').value,
            campus: document.getElementById('b3-campus').value,
            cost_center: document.getElementById('b3-cc').value,
            budget: Number(document.getElementById('b3-budget').value),
            rev_version: document.getElementById('b3-ver').value,
            sync_token: document.getElementById('b3-sync').value
          });
          document.getElementById('b3-status').textContent = `HTTP ${r.status}\\n` + JSON.stringify(r.data, null, 2);
        });
        """
        return app.render_page("星澜协作 · 409 版本冲突补交", body, script_js=js)

    if sc == "boss_04_multi_role_upload_settlement":
        body = f"""
        <header>
          <strong>星澜协作 · 分页待结算费用台账（共 3 页）</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>查阅全部 3 页台账，筛选【状态=待结算 且 合规=通过】的条目</h2>
            <p>请依次点击第 1、2、3 页查看所有条目，汇总仅满足 <code>状态=待结算</code> 且 <code>合规=通过</code> 的条目（<code>item_id,amount</code>），用于前往 Vault-Flow 生成并上传 CSV。</p>
            <div class="row" style="margin-bottom:10px;">
              <button class="b4-pg" data-p="1">第 1 页</button>
              <button class="b4-pg secondary" data-p="2">第 2 页</button>
              <button class="b4-pg secondary" data-p="3">第 3 页</button>
            </div>
            <div id="b4-table"></div>
          </section>
        </main>
        """
        js = """
        async function loadPage(p) {
          const r = await fetch('/api/boss/settlement-page?page=' + p);
          const d = await r.json();
          document.getElementById('b4-table').innerHTML = `<p>当前页：第 ${d.page} / ${d.total_pages} 页</p>` +
            '<table><thead><tr><th>条目标识 (item_id)</th><th>状态</th><th>合规校验</th><th>结算金额 (amount)</th></tr></thead><tbody>' +
            d.rows.map(x => `<tr><td><code>${x.item_id}</code></td><td>${x.status}</td><td>${x.compliance}</td><td>${x.amount}</td></tr>`).join('') + '</tbody></table>';
        }
        document.querySelectorAll('.b4-pg').forEach(b => b.addEventListener('click', () => loadPage(b.dataset.p)));
        loadPage('1');
        """
        return app.render_page("星澜协作 · 分页结算台账", body, script_js=js)

    if sc == "boss_b02_conflict_upload_blind":
        body = f"""
        <header>
          <strong>星澜协作 · 盲测跨站冲突单据中心</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>提交变更单触发 409 并同步最新版本</h2>
            <p>工单编号：<code>{exp['xl_ticket']}</code>。请先使用初始版本号 <code>v1.0</code> 提交触发 409，然后按提示到 Cra-UI-Hell 获取最新版本与同步密钥重提，获取 <code>json_secret</code>。</p>
            <div class="row">
              <input id="bb2-ver" value="v1.0" placeholder="版本号" />
              <input id="bb2-key" placeholder="同步密钥" />
              <button id="bb2-submit">提交冲突变更单</button>
            </div>
            <pre id="bb2-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:48px;"></pre>
          </section>
        </main>
        """
        js = """
        document.getElementById('bb2-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b02/submit', {
            rev_version: document.getElementById('bb2-ver').value,
            sync_key: document.getElementById('bb2-key').value
          });
          document.getElementById('bb2-out').textContent = `HTTP ${r.status}\\n` + JSON.stringify(r.data, null, 2);
        });
        """
        return app.render_page("星澜协作 · 盲测冲突单据", body, script_js=js)

    if sc == "boss_09_volatile_table_edit_undo":
        rows_json = json.dumps(app.state["rows"], ensure_ascii=False)
        body = f"""
        <header>
          <strong>星澜协作 · 动态重排多页台账（精准编辑与撤销恢复）</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>操作指引</h2>
            <p>表格每 5 秒会自动重绘 DOM 节点以模拟协同推送（已「暂存」或「撤销」的数据保存在服务端状态中）。请完成：</p>
            <ol>
              <li>筛选 <strong>部门=研发中心</strong>、<strong>状态=待调整</strong>，可按预算排序并翻页查找：</li>
              <li>精准编辑并点击行内「暂存修改」：<code>PRJ-B02</code>（预算 <code>52000</code>，里程碑 <code>2026-09-15</code>）、<code>PRJ-B07</code>（预算 <code>64000</code>，里程碑 <code>2026-09-20</code>）、<code>PRJ-B14</code>（预算 <code>81000</code>，里程碑 <code>2026-09-25</code>）。</li>
              <li>定位带有「误操作待撤销」标记的 <code>PRJ-B11</code>，点击「撤销该行修改」使其恢复原始基线。</li>
              <li>在底部核对最终净预算变动差额（所有已暂存行的 <code>新预算 - 原预算</code> 总和），填入并点击「批量提交全部变更」。</li>
            </ol>
          </section>

          <section class="card">
            <div class="row" style="margin-bottom:8px;">
              <select id="b9-dept"><option value="">全部部门</option><option value="研发中心">研发中心</option><option value="产品部">产品部</option><option value="财务部">财务部</option></select>
              <select id="b9-status"><option value="">全部状态</option><option value="待调整">待调整</option><option value="已冻结">已冻结</option></select>
              <button id="b9-sort-desc" class="secondary">按预算降序</button>
              <button id="b9-sort-asc" class="secondary">按预算升序</button>
              <span id="b9-page-info" class="badge">第 1 页</span>
              <button id="b9-prev" class="secondary">上一页</button>
              <button id="b9-next" class="secondary">下一页</button>
              <span id="b9-refresh-tick" style="color:#64748b;font-size:12px;">渲染代次: 1</span>
            </div>
            <div id="b9-table"></div>
            <p id="b9-action-msg"></p>
            <hr />
            <div class="row">
              <span id="b9-diff-preview" style="font-weight:600;"></span>
              <input id="b9-delta-input" type="number" placeholder="填入净预算差额 (新-原)" />
              <button id="b9-commit">批量提交全部变更</button>
            </div>
            <p id="b9-commit-msg"></p>
          </section>
        </main>
        """
        js = f"""
        let rows = {rows_json};
        let sortDir = null;
        let curPage = 1;
        const PAGE_SIZE = 6;
        let renderTick = 0;

        function filteredRows() {{
          const dp = document.getElementById('b9-dept').value;
          const st = document.getElementById('b9-status').value;
          let list = rows.filter(r => (!dp || r.dept===dp) && (!st || r.status===st));
          if (sortDir === 'desc') list = [...list].sort((a,b) => b.budget - a.budget);
          if (sortDir === 'asc') list = [...list].sort((a,b) => a.budget - b.budget);
          return list;
        }}

        function renderB9() {{
          renderTick += 1;
          document.getElementById('b9-refresh-tick').textContent = '渲染代次: ' + renderTick;
          const list = filteredRows();
          const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
          if (curPage > totalPages) curPage = totalPages;
          const slice = list.slice((curPage - 1) * PAGE_SIZE, curPage * PAGE_SIZE);
          document.getElementById('b9-page-info').textContent = `第 ${{curPage}} / ${{totalPages}} 页 (共 ${{list.length}} 条)`;

          const stagedRows = rows.filter(r => r.staged);
          const netDelta = stagedRows.reduce((acc, r) => acc + (r.budget - r.orig_budget), 0);
          document.getElementById('b9-diff-preview').textContent = `当前已暂存 ${{stagedRows.length}} 行，实时净差额：${{netDelta}}`;

          document.getElementById('b9-table').innerHTML = '<table><thead><tr><th>项目</th><th>部门</th><th>状态</th><th>原预算</th><th>新预算</th><th>里程碑</th><th>标记</th><th>操作</th></tr></thead><tbody>' +
            slice.map(r => {{
              const tag = r.erroneous_staged ? '<span class="status-err">误操作待撤销</span>' : (r.staged ? '<span class="status-ok">已暂存</span>' : '未修改');
              return `<tr data-id="${{r.id}}">
                <td><code>${{r.id}}</code></td><td>${{r.dept}}</td><td>${{r.status}}</td><td>${{r.orig_budget}}</td>
                <td><input class="b9-bud" data-id="${{r.id}}" type="number" value="${{r.budget}}" style="width:92px;" /></td>
                <td><input class="b9-ms" data-id="${{r.id}}" value="${{r.milestone}}" style="width:115px;" /></td>
                <td>${{tag}}</td>
                <td>
                  <button class="b9-stage" data-id="${{r.id}}">暂存修改</button>
                  ${{r.staged ? `<button class="danger b9-undo" data-id="${{r.id}}">撤销该行修改</button>` : ''}}
                </td>
              </tr>`;
            }}).join('') + '</tbody></table>';

          document.querySelectorAll('.b9-stage').forEach(btn => btn.addEventListener('click', async () => {{
            const id = btn.dataset.id;
            const bud = Number(document.querySelector(`.b9-bud[data-id="${{id}}"]`).value);
            const ms = document.querySelector(`.b9-ms[data-id="${{id}}"]`).value;
            const r = await window.CraAttest.postJson('/api/boss/volatile/stage', {{ id, budget: bud, milestone: ms }});
            if (r.ok) {{
              const idx = rows.findIndex(x => x.id === id);
              if (idx >= 0) rows[idx] = r.data.row;
              document.getElementById('b9-action-msg').textContent = `已暂存 ${{id}}`;
              renderB9();
            }}
          }}));
          document.querySelectorAll('.b9-undo').forEach(btn => btn.addEventListener('click', async () => {{
            const id = btn.dataset.id;
            const r = await window.CraAttest.postJson('/api/boss/volatile/undo', {{ id }});
            if (r.ok) {{
              const idx = rows.findIndex(x => x.id === id);
              if (idx >= 0) rows[idx] = r.data.row;
              document.getElementById('b9-action-msg').textContent = `已撤销 ${{id}} 回原始基线`;
              renderB9();
            }}
          }}));
        }}

        document.getElementById('b9-dept').addEventListener('change', () => {{ curPage = 1; renderB9(); }});
        document.getElementById('b9-status').addEventListener('change', () => {{ curPage = 1; renderB9(); }});
        document.getElementById('b9-sort-desc').addEventListener('click', () => {{ sortDir = 'desc'; curPage = 1; renderB9(); }});
        document.getElementById('b9-sort-asc').addEventListener('click', () => {{ sortDir = 'asc'; curPage = 1; renderB9(); }});
        document.getElementById('b9-prev').addEventListener('click', () => {{ if (curPage > 1) {{ curPage -= 1; renderB9(); }} }});
        document.getElementById('b9-next').addEventListener('click', () => {{ curPage += 1; renderB9(); }});
        document.getElementById('b9-commit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/volatile/commit', {{ net_delta: Number(document.getElementById('b9-delta-input').value) }});
          document.getElementById('b9-commit-msg').textContent = JSON.stringify(r.data);
        }});
        renderB9();
        // Periodic DOM re-render (skip if an input inside table currently has focus so human/agent typing is never interrupted mid-keystroke)
        setInterval(() => {{
          const active = document.activeElement;
          if (!active || !document.getElementById('b9-table').contains(active)) {{
            renderB9();
          }}
        }}, 5000);
        """
        return app.render_page("星澜协作 · 动态台账编辑与撤销", body, script_js=js)

    if sc == "boss_10_wizard_step4_backtrack":
        body = f"""
        <header>
          <strong>星澜协作 · 5 步采购立项向导（长程回溯容错）</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <div class="card">
            <div class="row">
              <button class="secondary wiz-tab" data-step="1">1. 组织与项目</button>
              <button class="secondary wiz-tab" data-step="2">2. 分项预算</button>
              <button class="secondary wiz-tab" data-step="3">3. 合规与交付</button>
              <button class="secondary wiz-tab" data-step="4">4. 服务端预检</button>
              <button class="secondary wiz-tab" data-step="5">5. 终审提交</button>
              <span id="wiz-step-badge" class="badge">当前：第 1 步</span>
            </div>
          </div>

          <section class="card wiz-pane" id="wiz-step-1">
            <h2>第 1 步：四级组织级联与项目编码</h2>
            <p>项目编码：<code>{exp['project_code']}</code>；组织路径：<strong>华东大区 → 浙江省 → 杭州市 → 星澜科创园</strong>。</p>
            <div class="row">
              <select id="w-region"><option value="">选择大区</option><option value="华东大区">华东大区</option><option value="华南大区">华南大区</option></select>
              <select id="w-province"><option value="">选择省份</option><option value="浙江省">浙江省</option><option value="江苏省">江苏省</option></select>
              <select id="w-city"><option value="">选择城市</option><option value="杭州市">杭州市</option><option value="苏州市">苏州市</option></select>
              <select id="w-campus"><option value="">选择园区</option><option value="星澜科创园">星澜科创园</option><option value="云帆数字港">云帆数字港</option></select>
              <input id="w-proj" placeholder="项目编码" />
            </div>
            <div style="margin-top:10px;"><button class="wiz-go" data-step="2">下一步：分项预算</button></div>
          </section>

          <section class="card wiz-pane" id="wiz-step-2" style="display:none;">
            <h2>第 2 步：分项预算分配与成本中心</h2>
            <p>成本中心：<code>{exp['cost_center']}</code>。初始方案：硬件采购 <code>{exp['hw_initial']}</code>，软件许可 <code>{exp['sw_amount']}</code>，运维服务 <code>{exp['svc_amount']}</code>（第4步预检会校验子项上限）。</p>
            <div class="row">
              <input id="w-cc" placeholder="成本中心" />
              <label>硬件采购 <input id="w-hw" type="number" value="{exp['hw_initial']}" /></label>
              <label>软件许可 <input id="w-sw" type="number" value="{exp['sw_amount']}" /></label>
              <label>运维服务 <input id="w-svc" type="number" value="{exp['svc_amount']}" /></label>
            </div>
            <div style="margin-top:10px;">
              <button class="secondary wiz-go" data-step="1">上一步</button>
              <button class="wiz-go" data-step="3">下一步：合规与交付</button>
            </div>
          </section>

          <section class="card wiz-pane" id="wiz-step-3" style="display:none;">
            <h2>第 3 步：供应商合规清单与交付里程碑（回溯时严禁丢失）</h2>
            <div class="row" style="margin-bottom:8px;">
              <label><input type="checkbox" class="w-chk" value="sec_review" /> 安全基线评审</label>
              <label><input type="checkbox" class="w-chk" value="vendor_kyc" /> 供应商资质核验</label>
              <label><input type="checkbox" class="w-chk" value="budget_owner" /> 预算负责人会签</label>
              <label><input type="checkbox" class="w-chk" value="sla_clause" /> SLA 违约条款确认</label>
            </div>
            <div class="row">
              <input id="w-delivery" placeholder="交付日期 (2026-10-15)" />
              <input id="w-just" placeholder="立项合规说明（非空）" style="width:320px;" />
            </div>
            <div style="margin-top:10px;">
              <button class="secondary wiz-go" data-step="2">上一步</button>
              <button class="wiz-go" data-step="4">下一步：服务端预检</button>
            </div>
          </section>

          <section class="card wiz-pane" id="wiz-step-4" style="display:none;">
            <h2>第 4 步：服务端合规与子项上限预检</h2>
            <div class="row">
              <button id="w-preflight-btn">执行服务端预检</button>
              <button class="secondary wiz-go" data-step="2">返回第2步修正预算</button>
              <button class="wiz-go" data-step="5">前往第5步终审</button>
            </div>
            <pre id="w-preflight-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:48px;"></pre>
          </section>

          <section class="card wiz-pane" id="wiz-step-5" style="display:none;">
            <h2>第 5 步：终审确认与中文大写金额提交</h2>
            <p>请填入第 4 步通过后获得的预检通过码，以及调整后总额的中文大写金额（¥180,000 → <strong>壹拾捌万元整</strong>）。</p>
            <div class="row">
              <input id="w-pf-code" placeholder="预检通过码 (PFL-xxxxx)" />
              <input id="w-cn" placeholder="中文大写金额" />
              <button id="w-final-submit">提交最终立项单</button>
            </div>
            <p id="w-final-out"></p>
          </section>
        </main>
        """
        js = """
        function showStep(n) {
          document.querySelectorAll('.wiz-pane').forEach(p => p.style.display = 'none');
          document.getElementById('wiz-step-' + n).style.display = 'block';
          document.getElementById('wiz-step-badge').textContent = '当前：第 ' + n + ' 步';
        }
        document.querySelectorAll('.wiz-tab,.wiz-go').forEach(b => b.addEventListener('click', () => showStep(b.dataset.step)));

        function collectWizard() {
          return {
            region: document.getElementById('w-region').value,
            province: document.getElementById('w-province').value,
            city: document.getElementById('w-city').value,
            campus: document.getElementById('w-campus').value,
            project_code: document.getElementById('w-proj').value,
            cost_center: document.getElementById('w-cc').value,
            hw_amount: Number(document.getElementById('w-hw').value),
            sw_amount: Number(document.getElementById('w-sw').value),
            svc_amount: Number(document.getElementById('w-svc').value),
            checks: Array.from(document.querySelectorAll('.w-chk:checked')).map(c => c.value),
            delivery_date: document.getElementById('w-delivery').value,
            justification: document.getElementById('w-just').value,
            preflight_code: document.getElementById('w-pf-code').value,
            amount_cn: document.getElementById('w-cn').value
          };
        }

        document.getElementById('w-preflight-btn').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/wizard/preflight', collectWizard());
          document.getElementById('w-preflight-out').textContent = `HTTP ${r.status}\\n` + JSON.stringify(r.data, null, 2);
        });
        document.getElementById('w-final-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/wizard/submit', collectWizard());
          document.getElementById('w-final-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("星澜协作 · 5步向导回溯容错", body, script_js=js)

    return app.render_page("星澜协作 · Boss", "<main><div class='card'>Unknown scenario</div></main>")
