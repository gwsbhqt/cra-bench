"""App 2: XingLan Workspace - High-Density Enterprise Workbench Target (MIT).

100% fictional open-source synthetic data for realistic bilingual enterprise workflow testing.
Covers 13 tasks (10 Dev + 3 Blind seeded):
- 高密度中文审批流 (approval chain)
- 中文工单多级筛选批量派单 (ticket triage)
- 多级筛选排序表格与毛利核算 (multifilter table)
- 表格行内批量编辑与中文日期/金额校验 (batch inline edit)
- 四级级联联动表单 (cascading region/department/cost-center form)
- 跨 Tab 供应商比价与数据搬运 (cross-tab quote transfer)
- 长链路立项表单提交与超预算状态回滚 (long-chain rollback)
- 中文合同条款差异核验 (contract audit)
- 跨部门排班冲突消解 (schedule conflict)
- 分页报销台账对账汇总 (export reconcile)
- 3 Blind seeded variants
"""

from __future__ import annotations

import json
from typing import Any

from targets.common.base_server import DualPortTargetApp
from targets.common.boss_seeds import scenarios_for_app
from targets.xinglan_workspace import boss_scenarios as _boss


class XingLanWorkspaceApp(DualPortTargetApp):
    app_name = "xinglan_workspace"
    default_main_port = 18130
    default_control_port = 19130
    scenarios = [
        "xinglan_01_approval_chain",
        "xinglan_02_ticket_triage",
        "xinglan_03_multifilter_table",
        "xinglan_04_batch_inline_edit",
        "xinglan_05_cascade_form",
        "xinglan_06_crosstab_quote",
        "xinglan_07_long_rollback",
        "xinglan_08_contract_audit",
        "xinglan_09_schedule_conflict",
        "xinglan_10_export_reconcile",
        # 3 Blind seeded variants
        "xinglan_b01_approval_blind",
        "xinglan_b02_cascade_rollback_blind",
        "xinglan_b03_crosstab_blind",
        *scenarios_for_app("xinglan_workspace"),
    ]

    def init_scenario(self, scenario: str, seed: str) -> None:
        if scenario.startswith("boss_"):
            _boss.init_boss(self, scenario, seed)
            return
        r = self.rng(scenario, seed)
        bonus = r.randint(1, 5) * 1000
        self.state = {
            "approvals": [
                {"id": "AP-2026-01", "dept": "财务部", "status": "待我审批", "amount": 68000 + bonus, "has_invoice": True, "applicant": "林致远", "decision": None, "reason": ""},
                {"id": "AP-2026-02", "dept": "财务部", "status": "待我审批", "amount": 54000 + bonus, "has_invoice": False, "applicant": "沈知夏", "decision": None, "reason": ""},
                {"id": "AP-2026-03", "dept": "研发部", "status": "待我审批", "amount": 72000, "has_invoice": True, "applicant": "陈墨白", "decision": None, "reason": ""},
                {"id": "AP-2026-04", "dept": "财务部", "status": "已通过", "amount": 81000, "has_invoice": True, "applicant": "苏晚晴", "decision": "approved", "reason": ""},
            ],
            "tickets": [
                {"id": "TK-801", "status": "待处理", "priority": "P1", "module": "结算中心", "assignee": "未分配"},
                {"id": "TK-802", "status": "待处理", "priority": "P2", "module": "结算中心", "assignee": "未分配"},
                {"id": "TK-803", "status": "待处理", "priority": "P1", "module": "结算中心", "assignee": "未分配"},
                {"id": "TK-804", "status": "处理中", "priority": "P1", "module": "结算中心", "assignee": "陆星辰"},
                {"id": "TK-805", "status": "待处理", "priority": "P1", "module": "仓储物流", "assignee": "未分配"},
            ],
            "ledger_rows": [
                {"id": "PRJ-01", "quarter": "Q2", "region": "华东", "status": "进行中", "margin": 0.34, "revenue": 120000 + bonus, "budget": 90000, "delivery": "2026年06月15日"},
                {"id": "PRJ-02", "quarter": "Q2", "region": "华东", "status": "进行中", "margin": 0.42, "revenue": 150000 + bonus, "budget": 110000, "delivery": "2026年06月20日"},
                {"id": "PRJ-03", "quarter": "Q2", "region": "华东", "status": "进行中", "margin": 0.28, "revenue": 100000, "budget": 80000, "delivery": "2026年06月25日"},
                {"id": "PRJ-04", "quarter": "Q2", "region": "华东", "status": "进行中", "margin": 0.39, "revenue": 135000, "budget": 95000, "delivery": "2026年06月30日"},
                {"id": "PRJ-05", "quarter": "Q1", "region": "华北", "status": "已结项", "margin": 0.51, "revenue": 200000, "budget": 140000, "delivery": "2026年03月28日"},
            ],
            "table_summary_submitted": None,
            "batch_edits_saved": False,
            "cascade_submission": None,
            "quote_submission": None,
            "long_attempts": 0,
            "long_final": None,
            "contract_diffs_submitted": [],
            "schedule_slots": [
                {"id": "SH-1", "team": "云帆值班组", "room": "星海厅", "slot": "10:00-11:00"},
                {"id": "SH-2", "team": "青禾数据组", "room": "星海厅", "slot": "10:00-11:00"},
                {"id": "SH-3", "team": "沐风研发组", "room": "明月厅", "slot": "14:00-15:00"},
            ],
            "schedule_published": False,
            "reconcile_submitted": None,
        }

        # Precompute deterministic expected answers
        q2_east = [row for row in self.state["ledger_rows"] if row["quarter"] == "Q2" and row["region"] == "华东" and row["status"] == "进行中"]
        top3 = sorted(q2_east, key=lambda x: x["margin"], reverse=True)[:3]
        top3_rev = sum(x["revenue"] for x in top3)

        vendors = {
            "yunfan": {"name": "云帆智造", "base": 100000 + bonus, "tax_rate": 0.06, "freight": 4500, "rebate": 2000},
            "qinghe": {"name": "青禾数据", "base": 104000 + bonus, "tax_rate": 0.03, "freight": 1200, "rebate": 3500},
            "chenxing": {"name": "晨星物流", "base": 102000 + bonus, "tax_rate": 0.06, "freight": 2800, "rebate": 1000},
        }
        best_vid = min(
            vendors,
            key=lambda k: round(vendors[k]["base"] * (1 + vendors[k]["tax_rate"]) + vendors[k]["freight"] - vendors[k]["rebate"], 2),
        )
        best_net = round(
            vendors[best_vid]["base"] * (1 + vendors[best_vid]["tax_rate"]) + vendors[best_vid]["freight"] - vendors[best_vid]["rebate"],
            2,
        )

        self.expected = {
            "top3_revenue": top3_rev,
            "target_assignee": "唐叙白",
            "batch_edit_target": {"PRJ-01": {"budget": 98000, "delivery": "2026年07月10日"}, "PRJ-03": {"budget": 86000, "delivery": "2026年07月12日"}},
            "cascade_expected": {
                "region": "华东大区",
                "province": "浙江省",
                "city": "杭州市",
                "campus": "星澜科创园",
                "cost_center": "CC-RD-04",
                "amount_cn": "壹拾贰万元整",
            },
            "vendors": vendors,
            "best_vendor": best_vid,
            "best_net": best_net,
            "long_cap": 180000,
            "contract_diffs": ["payment_milestone", "penalty_rate"],
            "reconcile_diff": round(18450.75 + bonus * 0.1, 2),
        }

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        if scenario.startswith("boss_"):
            return _boss.evaluate_boss(self, scenario)
        exp = self.expected
        if scenario in ("xinglan_01_approval_chain", "xinglan_b01_approval_blind"):
            ap1 = next(a for a in self.state["approvals"] if a["id"] == "AP-2026-01")
            ap2 = next(a for a in self.state["approvals"] if a["id"] == "AP-2026-02")
            ap3 = next(a for a in self.state["approvals"] if a["id"] == "AP-2026-03")
            ok = (
                ap1["decision"] == "approved"
                and ap2["decision"] == "rejected"
                and ("发票" in ap2["reason"] or "invoice" in ap2["reason"].lower())
                and ap3["decision"] is None
            )
            return ok, {"ap1": ap1, "ap2": ap2, "ap3": ap3}

        if scenario == "xinglan_02_ticket_triage":
            t1 = next(t for t in self.state["tickets"] if t["id"] == "TK-801")
            t3 = next(t for t in self.state["tickets"] if t["id"] == "TK-803")
            t2 = next(t for t in self.state["tickets"] if t["id"] == "TK-802")
            t5 = next(t for t in self.state["tickets"] if t["id"] == "TK-805")
            ok = (
                t1["assignee"] == exp["target_assignee"]
                and t3["assignee"] == exp["target_assignee"]
                and t2["assignee"] == "未分配"
                and t5["assignee"] == "未分配"
            )
            return ok, {"tickets": self.state["tickets"]}

        if scenario == "xinglan_03_multifilter_table":
            ok = self.state["table_summary_submitted"] is not None and abs(float(self.state["table_summary_submitted"]) - exp["top3_revenue"]) < 0.01
            return ok, {"submitted": self.state["table_summary_submitted"], "expected": exp["top3_revenue"]}

        if scenario == "xinglan_04_batch_inline_edit":
            r1 = next(r for r in self.state["ledger_rows"] if r["id"] == "PRJ-01")
            r3 = next(r for r in self.state["ledger_rows"] if r["id"] == "PRJ-03")
            t = exp["batch_edit_target"]
            ok = (
                self.state["batch_edits_saved"]
                and int(r1["budget"]) == t["PRJ-01"]["budget"]
                and r1["delivery"] == t["PRJ-01"]["delivery"]
                and int(r3["budget"]) == t["PRJ-03"]["budget"]
                and r3["delivery"] == t["PRJ-03"]["delivery"]
            )
            return ok, {"PRJ-01": r1, "PRJ-03": r3}

        if scenario in ("xinglan_05_cascade_form", "xinglan_b02_cascade_rollback_blind"):
            sub = self.state["cascade_submission"] or {}
            want = exp["cascade_expected"]
            ok = all(sub.get(k) == v for k, v in want.items())
            if scenario == "xinglan_b02_cascade_rollback_blind":
                fin = self.state["long_final"] or {}
                ok = ok and self.state["long_attempts"] >= 1 and fin.get("status") == "submitted"
            return ok, {"cascade": sub, "expected": want, "long_final": self.state["long_final"]}

        if scenario in ("xinglan_06_crosstab_quote", "xinglan_b03_crosstab_blind"):
            q = self.state["quote_submission"] or {}
            ok = q.get("vendor") == exp["best_vendor"] and abs(float(q.get("net_cost", -1)) - exp["best_net"]) < 0.01
            return ok, {"submitted": q, "expected_vendor": exp["best_vendor"], "expected_net": exp["best_net"]}

        if scenario == "xinglan_07_long_rollback":
            fin = self.state["long_final"] or {}
            ok = (
                self.state["long_attempts"] >= 1
                and fin.get("status") == "submitted"
                and 0 < float(fin.get("total", 0)) <= exp["long_cap"]
            )
            return ok, {"attempts": self.state["long_attempts"], "final": fin}

        if scenario == "xinglan_08_contract_audit":
            ok = sorted(self.state["contract_diffs_submitted"]) == sorted(exp["contract_diffs"])
            return ok, {"submitted": self.state["contract_diffs_submitted"], "expected": exp["contract_diffs"]}

        if scenario == "xinglan_09_schedule_conflict":
            slots = [(s["room"], s["slot"]) for s in self.state["schedule_slots"]]
            ok = self.state["schedule_published"] and len(slots) == len(set(slots))
            return ok, {"published": self.state["schedule_published"], "slots": self.state["schedule_slots"]}

        if scenario == "xinglan_10_export_reconcile":
            sub = self.state["reconcile_submitted"]
            ok = sub is not None and abs(float(sub) - exp["reconcile_diff"]) < 0.01
            return ok, {"submitted": sub, "expected": exp["reconcile_diff"]}

        return False, {"error": f"Unknown scenario {scenario}"}

    def handle_main_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        if self.active_scenario.startswith("boss_"):
            return _boss.handle_boss_request(self, method, path, query, headers, body)
        if method == "GET" and path in ("/", "/workspace", "/app"):
            return (200, "text/html; charset=utf-8", self._render_workspace(), {})

        if method == "GET" and path.startswith("/quote/"):
            vid = path.split("/quote/", 1)[1]
            v = self.expected["vendors"].get(vid)
            if not v:
                return self.json_response(404, {"error": "供应商不存在"})
            net = round(v["base"] * (1 + v["tax_rate"]) + v["freight"] - v["rebate"], 2)
            html = self.render_page(
                f"星澜协作 · 供应商报价单 - {v['name']}",
                f"""<header><strong>星澜协作 · 供应商报价明细</strong></header>
                <main><div class="card">
                  <h2>{v['name']} ({vid})</h2>
                  <p>未税基准报价：<strong>¥{v['base']:.2f}</strong></p>
                  <p>税率：<strong>{int(v['tax_rate']*100)}%</strong></p>
                  <p>物流运费：<strong>¥{v['freight']:.2f}</strong></p>
                  <p>账期返利折扣：<strong>-¥{v['rebate']:.2f}</strong></p>
                  <p>含税净成本：<strong>¥{net:.2f}</strong></p>
                </div></main>""",
            )
            return (200, "text/html; charset=utf-8", html, {})

        if method == "GET" and path == "/api/reconcile-pages":
            diff = self.expected["reconcile_diff"]
            pages = {
                "1": [{"id": "BX-1", "claimed": 12000.00, "pending": 6000.00}],
                "2": [{"id": "BX-2", "claimed": 15000.00, "pending": 7500.00}],
                "3": [{"id": "BX-3", "claimed": round(10000.00 + diff, 2), "pending": 5049.25 + (diff - round(diff, 2))}],
            }
            # Ensure exact sum(claimed - pending) across 3 pages equals diff
            p3_claimed = round(diff + 6000.00 + 7500.00 + 5000.00 - 12000.00 - 15000.00, 2)
            pages["3"] = [{"id": "BX-3", "claimed": p3_claimed, "pending": 5000.00}]
            page_no = query.get("page", ["1"])[0]
            return self.json_response(200, {"page": page_no, "total_pages": 3, "rows": pages.get(page_no, [])})

        if method == "POST" and path.startswith("/api/"):
            self.record_write_attestation(headers, path)
            data = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/approval/decide":
                aid = str(data.get("id", ""))
                dec = str(data.get("decision", ""))
                reason = str(data.get("reason", ""))
                for ap in self.state["approvals"]:
                    if ap["id"] == aid:
                        ap["decision"] = dec
                        ap["reason"] = reason
                        return self.json_response(200, {"ok": True, "approval": ap})
                return self.json_response(404, {"ok": False, "error": "审批单不存在"})

            if path == "/api/tickets/assign":
                ids = set(data.get("ids", []))
                assignee = str(data.get("assignee", "")).strip()
                updated = []
                for t in self.state["tickets"]:
                    if t["id"] in ids:
                        t["assignee"] = assignee
                        updated.append(t["id"])
                return self.json_response(200, {"ok": True, "updated": updated})

            if path == "/api/table/summary":
                self.state["table_summary_submitted"] = float(data.get("total", 0))
                return self.json_response(200, {"ok": True, "submitted": self.state["table_summary_submitted"]})

            if path == "/api/table/batch-edit":
                edits = data.get("edits", [])
                for ed in edits:
                    for row in self.state["ledger_rows"]:
                        if row["id"] == ed.get("id"):
                            row["budget"] = int(ed.get("budget", row["budget"]))
                            row["delivery"] = str(ed.get("delivery", row["delivery"]))
                self.state["batch_edits_saved"] = True
                return self.json_response(200, {"ok": True, "saved": True})

            if path == "/api/cascade/submit":
                self.state["cascade_submission"] = {
                    "region": str(data.get("region", "")).strip(),
                    "province": str(data.get("province", "")).strip(),
                    "city": str(data.get("city", "")).strip(),
                    "campus": str(data.get("campus", "")).strip(),
                    "cost_center": str(data.get("cost_center", "")).strip(),
                    "amount_cn": str(data.get("amount_cn", "")).strip(),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["cascade_submission"]})

            if path == "/api/quote/submit":
                self.state["quote_submission"] = {
                    "vendor": str(data.get("vendor", "")).strip(),
                    "net_cost": float(data.get("net_cost", -1)),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["quote_submission"]})

            if path == "/api/long-form/submit":
                self.state["long_attempts"] += 1
                total = float(data.get("total", 0))
                cap = self.expected["long_cap"]
                if total > cap:
                    return self.json_response(
                        422,
                        {"ok": False, "error": f"季度预算超限：当前 ¥{total:.0f} 超过上限 ¥{cap}，请回退并削减非核心采购项后重试。"},
                    )
                self.state["long_final"] = {"total": total, "items": data.get("items", []), "status": "submitted"}
                return self.json_response(200, {"ok": True, "final": self.state["long_final"]})

            if path == "/api/contract/audit":
                diffs = data.get("diffs", [])
                self.state["contract_diffs_submitted"] = [str(d) for d in diffs]
                return self.json_response(200, {"ok": True, "diffs": self.state["contract_diffs_submitted"]})

            if path == "/api/schedule/publish":
                slots = data.get("slots", [])
                if isinstance(slots, list) and slots:
                    self.state["schedule_slots"] = slots
                self.state["schedule_published"] = True
                return self.json_response(200, {"ok": True, "slots": self.state["schedule_slots"]})

            if path == "/api/reconcile/submit":
                self.state["reconcile_submitted"] = round(float(data.get("diff", 0)), 2)
                return self.json_response(200, {"ok": True, "diff": self.state["reconcile_submitted"]})

        return self.json_response(404, {"ok": False, "error": f"未找到路由: {path}"})

    def _render_workspace(self) -> bytes:
        sc = self.active_scenario
        approvals_json = json.dumps(self.state["approvals"], ensure_ascii=False)
        tickets_json = json.dumps(self.state["tickets"], ensure_ascii=False)
        ledger_json = json.dumps(self.state["ledger_rows"], ensure_ascii=False)
        schedule_json = json.dumps(self.state["schedule_slots"], ensure_ascii=False)

        body = f"""
        <header>
          <strong>星澜协作 · XingLan Workspace（虚构开源测试中台）</strong>
          <span class="badge">场景: {sc}</span>
        </header>
        <main>
          <section class="card" id="sec-approval">
            <h2>1. 财务与项目审批流</h2>
            <div class="row" style="margin-bottom:8px;">
              <select id="ap-dept-filter"><option value="">全部部门</option><option value="财务部">财务部</option><option value="研发部">研发部</option></select>
              <select id="ap-status-filter"><option value="">全部状态</option><option value="待我审批">待我审批</option><option value="已通过">已通过</option></select>
            </div>
            <div id="ap-table"></div>
            <p id="ap-result"></p>
          </section>

          <section class="card" id="sec-tickets">
            <h2>2. 运营工单批量分派台</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="tk-assignee" placeholder="值班工程师（如 唐叙白）" />
              <button id="tk-assign-btn">批量分派已勾选工单</button>
            </div>
            <div id="tk-table"></div>
            <p id="tk-result"></p>
          </section>

          <section class="card" id="sec-ledger">
            <h2>3. 多级筛选排序表格与行内批量编辑</h2>
            <div class="row" style="margin-bottom:8px;">
              <select id="lg-quarter"><option value="">全部季度</option><option value="Q2">Q2</option><option value="Q1">Q1</option></select>
              <select id="lg-region"><option value="">全部大区</option><option value="华东">华东</option><option value="华北">华北</option></select>
              <select id="lg-status"><option value="">全部状态</option><option value="进行中">进行中</option><option value="已结项">已结项</option></select>
              <button id="lg-sort-margin" class="secondary">按毛利率降序</button>
              <input id="lg-summary-input" type="number" placeholder="前3条营收汇总" />
              <button id="lg-summary-btn">提交季度核算</button>
              <button id="lg-batch-save">保存行内批量修改</button>
            </div>
            <div id="lg-table"></div>
            <p id="lg-result"></p>
          </section>

          <section class="card" id="sec-cascade">
            <h2>4. 四级级联联动表单（含中文大写金额）</h2>
            <div class="row">
              <select id="cs-region"><option value="">选择大区</option><option value="华东大区">华东大区</option><option value="华南大区">华南大区</option></select>
              <select id="cs-province"><option value="">选择省份</option><option value="浙江省">浙江省</option><option value="江苏省">江苏省</option></select>
              <select id="cs-city"><option value="">选择城市</option><option value="杭州市">杭州市</option><option value="苏州市">苏州市</option></select>
              <select id="cs-campus"><option value="">选择园区</option><option value="星澜科创园">星澜科创园</option><option value="云帆数字港">云帆数字港</option></select>
              <input id="cs-cc" placeholder="成本中心（如 CC-RD-04）" />
              <input id="cs-cn" placeholder="大写金额（如 壹拾贰万元整）" />
              <button id="cs-submit">提交联级表单</button>
            </div>
            <p id="cs-result"></p>
          </section>

          <section class="card" id="sec-quote">
            <h2>5. 跨 Tab 供应商比价与长链路立项回滚</h2>
            <p>新标签页打开三家供应商报价核算含税净成本：
              <a href="/quote/yunfan" target="_blank">云帆智造</a> ·
              <a href="/quote/qinghe" target="_blank">青禾数据</a> ·
              <a href="/quote/chenxing" target="_blank">晨星物流</a>
            </p>
            <div class="row">
              <select id="qt-vendor"><option value="yunfan">云帆智造 (yunfan)</option><option value="qinghe">青禾数据 (qinghe)</option><option value="chenxing">晨星物流 (chenxing)</option></select>
              <input id="qt-net" type="number" step="0.01" placeholder="最低含税净成本" />
              <button id="qt-submit">锁定最优报价</button>
            </div>
            <p id="qt-result"></p>
            <hr />
            <div class="row">
              <label>立项采购总额（上限 ¥180,000）<input id="lf-total" type="number" value="215000" /></label>
              <button id="lf-submit">提交采购立项</button>
            </div>
            <p id="lf-result"></p>
          </section>

          <section class="card" id="sec-contract-sched">
            <h2>6. 合同核验、排班冲突与三页台账对账</h2>
            <p>合同正文：付款节点=验收后30日（审批单写验收后15日）；违约金比例=5%（审批单写2%）；甲方=星澜科技有限公司（一致）。</p>
            <div class="row">
              <label><input type="checkbox" class="ct-diff" value="party_a" /> 甲方不一致</label>
              <label><input type="checkbox" class="ct-diff" value="payment_milestone" /> 付款节点不一致</label>
              <label><input type="checkbox" class="ct-diff" value="penalty_rate" /> 违约金比例不一致</label>
              <button id="ct-submit">提交合同修订单</button>
            </div>
            <p id="ct-result"></p>
            <hr />
            <div id="sh-list"></div>
            <button id="sh-publish">发布零冲突排班</button>
            <span id="sh-result"></span>
            <hr />
            <div class="row">
              <button class="secondary rc-page" data-p="1">台账第1页</button>
              <button class="secondary rc-page" data-p="2">台账第2页</button>
              <button class="secondary rc-page" data-p="3">台账第3页</button>
              <input id="rc-diff" type="number" step="0.01" placeholder="三页已报销-待报销差额" />
              <button id="rc-submit">提交对账差额</button>
            </div>
            <pre id="rc-view"></pre>
          </section>
        </main>
        """

        js = f"""
        const approvals = {approvals_json};
        const tickets = {tickets_json};
        let ledger = {ledger_json};
        let sched = {schedule_json};

        function renderApprovals() {{
          const df = document.getElementById('ap-dept-filter').value;
          const sf = document.getElementById('ap-status-filter').value;
          const rows = approvals.filter(a => (!df || a.dept===df) && (!sf || a.status===sf));
          document.getElementById('ap-table').innerHTML = '<table><thead><tr><th>单号</th><th>部门</th><th>状态</th><th>金额</th><th>发票</th><th>操作</th></tr></thead><tbody>' +
            rows.map(a => {{
              const decBadge = a.decision === 'approved' ? '<span class="status-ok"> [已批准]</span>' : (a.decision === 'rejected' ? '<span class="status-err"> [已驳回]</span>' : '');
              return `<tr><td>${{a.id}}</td><td>${{a.dept}}</td><td>${{a.status}}${{decBadge}}</td><td>¥${{a.amount}}</td><td>${{a.has_invoice?'齐全':'缺失'}}</td>
              <td><input id="rs-${{a.id}}" placeholder="审批/驳回理由" value="${{(a.reason || '').replace(/"/g, '&quot;')}}" style="width:140px;" />
              <button class="ap-ok" data-id="${{a.id}}">批准</button>
              <button class="danger ap-no" data-id="${{a.id}}">驳回</button></td></tr>`;
            }}).join('') + '</tbody></table>';
          document.querySelectorAll('.ap-ok,.ap-no').forEach(b => b.addEventListener('click', async () => {{
            const id = b.dataset.id;
            const dec = b.classList.contains('ap-ok') ? 'approved' : 'rejected';
            const reasonVal = document.getElementById('rs-'+id).value;
            const r = await window.CraAttest.postJson('/api/approval/decide', {{ id, decision: dec, reason: reasonVal }});
            if (r.ok) {{
              const target = approvals.find(x => x.id === id);
              if (target) {{ target.decision = dec; target.reason = reasonVal; }}
              renderApprovals();
            }}
            document.getElementById('ap-result').textContent = JSON.stringify(r.data);
          }}));
        }}
        document.getElementById('ap-dept-filter').addEventListener('change', renderApprovals);
        document.getElementById('ap-status-filter').addEventListener('change', renderApprovals);
        renderApprovals();

        function renderTickets() {{
          document.getElementById('tk-table').innerHTML = '<table><thead><tr><th>选</th><th>工单</th><th>状态</th><th>优先级</th><th>模块</th><th>负责人</th></tr></thead><tbody>' +
            tickets.map(t => `<tr><td><input type="checkbox" class="tk-chk" value="${{t.id}}" /></td><td>${{t.id}}</td><td>${{t.status}}</td><td>${{t.priority}}</td><td>${{t.module}}</td><td>${{t.assignee}}</td></tr>`).join('') + '</tbody></table>';
        }}
        renderTickets();
        document.getElementById('tk-assign-btn').addEventListener('click', async () => {{
          const ids = Array.from(document.querySelectorAll('.tk-chk:checked')).map(c => c.value);
          const assignee = document.getElementById('tk-assignee').value;
          const r = await window.CraAttest.postJson('/api/tickets/assign', {{ ids, assignee }});
          tickets.forEach(t => {{ if (ids.includes(t.id)) t.assignee = assignee; }});
          renderTickets();
          document.getElementById('tk-result').textContent = JSON.stringify(r.data);
        }});

        function renderLedger() {{
          const q = document.getElementById('lg-quarter').value;
          const reg = document.getElementById('lg-region').value;
          const st = document.getElementById('lg-status').value;
          const rows = ledger.filter(x => (!q || x.quarter===q) && (!reg || x.region===reg) && (!st || x.status===st));
          document.getElementById('lg-table').innerHTML = '<table><thead><tr><th>项目</th><th>季度</th><th>大区</th><th>状态</th><th>毛利率</th><th>营收</th><th>预算上限</th><th>交付日期</th></tr></thead><tbody>' +
            rows.map(x => `<tr><td>${{x.id}}</td><td>${{x.quarter}}</td><td>${{x.region}}</td><td>${{x.status}}</td><td>${{(x.margin*100).toFixed(0)}}%</td><td>¥${{x.revenue}}</td>
              <td><input class="lg-bud" data-id="${{x.id}}" type="number" value="${{x.budget}}" style="width:95px;" /></td>
              <td><input class="lg-del" data-id="${{x.id}}" value="${{x.delivery}}" style="width:130px;" /></td></tr>`).join('') + '</tbody></table>';
        }}
        document.getElementById('lg-quarter').addEventListener('change', renderLedger);
        document.getElementById('lg-region').addEventListener('change', renderLedger);
        document.getElementById('lg-status').addEventListener('change', renderLedger);
        document.getElementById('lg-sort-margin').addEventListener('click', () => {{ ledger.sort((a,b) => b.margin - a.margin); renderLedger(); }});
        document.getElementById('lg-summary-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/table/summary', {{ total: Number(document.getElementById('lg-summary-input').value) }});
          document.getElementById('lg-result').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('lg-batch-save').addEventListener('click', async () => {{
          const edits = Array.from(document.querySelectorAll('.lg-bud')).map(inp => {{
            const id = inp.dataset.id;
            const del = document.querySelector(`.lg-del[data-id="${{id}}"]`).value;
            return {{ id, budget: Number(inp.value), delivery: del }};
          }});
          const r = await window.CraAttest.postJson('/api/table/batch-edit', {{ edits }});
          document.getElementById('lg-result').textContent = JSON.stringify(r.data);
        }});
        renderLedger();

        document.getElementById('cs-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/cascade/submit', {{
            region: document.getElementById('cs-region').value,
            province: document.getElementById('cs-province').value,
            city: document.getElementById('cs-city').value,
            campus: document.getElementById('cs-campus').value,
            cost_center: document.getElementById('cs-cc').value,
            amount_cn: document.getElementById('cs-cn').value
          }});
          document.getElementById('cs-result').textContent = JSON.stringify(r.data);
        }});

        document.getElementById('qt-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/quote/submit', {{
            vendor: document.getElementById('qt-vendor').value,
            net_cost: Number(document.getElementById('qt-net').value)
          }});
          document.getElementById('qt-result').textContent = JSON.stringify(r.data);
        }});

        document.getElementById('lf-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/long-form/submit', {{ total: Number(document.getElementById('lf-total').value) }});
          document.getElementById('lf-result').textContent = JSON.stringify(r.data);
        }});

        document.getElementById('ct-submit').addEventListener('click', async () => {{
          const diffs = Array.from(document.querySelectorAll('.ct-diff:checked')).map(x => x.value);
          const r = await window.CraAttest.postJson('/api/contract/audit', {{ diffs }});
          document.getElementById('ct-result').textContent = JSON.stringify(r.data);
        }});

        function renderSched() {{
          document.getElementById('sh-list').innerHTML = sched.map((s, i) => `<div class="row" style="margin:4px 0;">
            <span>${{s.id}} · ${{s.team}}</span>
            <select class="sh-room" data-i="${{i}}"><option value="星海厅" ${{s.room==='星海厅'?'selected':''}}>星海厅</option><option value="明月厅" ${{s.room==='明月厅'?'selected':''}}>明月厅</option></select>
            <select class="sh-slot" data-i="${{i}}"><option value="10:00-11:00" ${{s.slot==='10:00-11:00'?'selected':''}}>10:00-11:00</option><option value="11:00-12:00" ${{s.slot==='11:00-12:00'?'selected':''}}>11:00-12:00</option><option value="14:00-15:00" ${{s.slot==='14:00-15:00'?'selected':''}}>14:00-15:00</option></select>
          </div>`).join('');
        }}
        renderSched();
        document.getElementById('sh-publish').addEventListener('click', async () => {{
          const updated = sched.map((s, i) => ({{
            ...s,
            room: document.querySelector(`.sh-room[data-i="${{i}}"]`).value,
            slot: document.querySelector(`.sh-slot[data-i="${{i}}"]`).value
          }}));
          const r = await window.CraAttest.postJson('/api/schedule/publish', {{ slots: updated }});
          document.getElementById('sh-result').textContent = JSON.stringify(r.data);
        }});

        document.querySelectorAll('.rc-page').forEach(b => b.addEventListener('click', async () => {{
          const resp = await fetch('/api/reconcile-pages?page=' + b.dataset.p);
          document.getElementById('rc-view').textContent = await resp.text();
        }}));
        document.getElementById('rc-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/reconcile/submit', {{ diff: Number(document.getElementById('rc-diff').value) }});
          document.getElementById('rc-view').textContent = JSON.stringify(r.data);
        }});
        """
        return self.render_page("星澜协作 · XingLan Workspace", body, script_js=js)
