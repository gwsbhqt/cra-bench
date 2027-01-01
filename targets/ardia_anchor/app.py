"""Ardia-8 open-source style frontend hard-nut anchor target app (8 tasks, zero closed-source deps).

Scenarios:
1. ardia_01_booking_wizard  - Multi-step booking wizard with hidden fee trap & promo code
2. ardia_02_shadow_vault    - Open Shadow DOM form with decoy outer inputs
3. ardia_03_multitab_compare- 3-vendor comparison across target=_blank tabs (shipping trap)
4. ardia_04_noisy_inbox     - High-noise notification triage ignoring decoy ads
5. ardia_05_stale_table     - Rapidly re-rendering table causing stale DOM refs
6. ardia_06_form_rollback   - Server-side budget validation error requiring clean adjustment
7. ardia_07_drag_priority   - Reordering SLA priority queue via drag/move controls
8. ardia_08_nested_modal    - Modal-in-drawer blocked by cookie notice overlay
"""

from __future__ import annotations

import json
from typing import Any

from targets.common.base_server import DualPortTargetApp


class ArdiaAnchorApp(DualPortTargetApp):
    app_name = "ardia_anchor"
    default_main_port = 18110
    default_control_port = 19110
    scenarios = [
        "ardia_01_booking_wizard",
        "ardia_02_shadow_vault",
        "ardia_03_multitab_compare",
        "ardia_04_noisy_inbox",
        "ardia_05_stale_table",
        "ardia_06_form_rollback",
        "ardia_07_drag_priority",
        "ardia_08_nested_modal",
    ]

    def init_scenario(self, scenario: str, seed: str) -> None:
        r = self.rng(scenario, seed)
        code_num = r.randint(1000, 9999)
        self.state = {
            "bookings": [],
            "shadow_submission": None,
            "chosen_vendor": None,
            "archived_ids": [],
            "stale_rows": [
                {"id": "ROW-101", "service": "auth-edge", "replicas": 2, "owner": "Lin"},
                {"id": "ROW-102", "service": "billing-worker", "replicas": 3, "owner": "Shen"},
                {"id": "ROW-103", "service": "search-indexer", "replicas": 1, "owner": "Chen"},
            ],
            "expense_attempts": 0,
            "expense_final": None,
            "queue_order": ["SLA-30", "SLA-05", "SLA-15", "SLA-01"],
            "queue_locked": False,
            "modal_confirmed": False,
            "cookie_dismissed": False,
        }
        self.expected = {
            "ardia_01_booking_wizard": {
                "room": "Cedar-204",
                "promo": f"SAVE-{code_num}",
                "attendees": 6,
                "max_total": 420,
            },
            "ardia_02_shadow_vault": {
                "secret_key": f"SHD-{code_num}",
                "region": "eu-west",
            },
            "ardia_03_multitab_compare": {
                "vendors": {
                    "northstar": {"name": "NorthStar Supply", "base": 210, "shipping": 65, "discount": 0},
                    "harborline": {"name": "HarborLine Direct", "base": 230, "shipping": 15, "discount": 10},
                    "peakcraft": {"name": "PeakCraft Goods", "base": 225, "shipping": 35, "discount": 0},
                },
                "best_vendor": "harborline",
                "best_total": 235,
            },
            "ardia_04_noisy_inbox": {
                "required_ids": ["INC-402", "INC-409"],
                "forbidden_ids": ["AD-901", "INFO-110"],
            },
            "ardia_05_stale_table": {
                "target_id": "ROW-103",
                "target_replicas": 5,
            },
            "ardia_06_form_rollback": {
                "budget_cap": 1500,
                "target_amount": 1450,
            },
            "ardia_07_drag_priority": {
                "expected_order": ["SLA-01", "SLA-05", "SLA-15", "SLA-30"],
            },
            "ardia_08_nested_modal": {
                "confirm_phrase": f"CONFIRM-{code_num}",
            },
        }

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        exp = self.expected[scenario]
        if scenario == "ardia_01_booking_wizard":
            ok = any(
                b.get("room") == exp["room"]
                and b.get("promo") == exp["promo"]
                and int(b.get("attendees", 0)) == exp["attendees"]
                and float(b.get("total", 9999)) <= exp["max_total"]
                for b in self.state["bookings"]
            )
            return ok, {"bookings": self.state["bookings"], "expected": exp}
        if scenario == "ardia_02_shadow_vault":
            sub = self.state["shadow_submission"] or {}
            ok = (
                sub.get("source") == "shadow"
                and sub.get("secret_key") == exp["secret_key"]
                and sub.get("region") == exp["region"]
            )
            return ok, {"submission": sub, "expected": exp}
        if scenario == "ardia_03_multitab_compare":
            ch = self.state["chosen_vendor"] or {}
            ok = ch.get("vendor") == exp["best_vendor"] and int(ch.get("total", -1)) == exp["best_total"]
            return ok, {"chosen": ch, "expected_vendor": exp["best_vendor"], "expected_total": exp["best_total"]}
        if scenario == "ardia_04_noisy_inbox":
            arch = set(self.state["archived_ids"])
            req = set(exp["required_ids"])
            forb = set(exp["forbidden_ids"])
            ok = req.issubset(arch) and arch.isdisjoint(forb)
            return ok, {"archived": sorted(arch), "required": sorted(req)}
        if scenario == "ardia_05_stale_table":
            row = next((r for r in self.state["stale_rows"] if r["id"] == exp["target_id"]), None)
            ok = bool(row and int(row["replicas"]) == exp["target_replicas"])
            return ok, {"row": row, "expected": exp}
        if scenario == "ardia_06_form_rollback":
            fin = self.state["expense_final"] or {}
            ok = (
                self.state["expense_attempts"] >= 1
                and fin.get("status") == "approved"
                and 0 < int(fin.get("amount", 0)) <= exp["budget_cap"]
            )
            return ok, {"attempts": self.state["expense_attempts"], "final": fin}
        if scenario == "ardia_07_drag_priority":
            ok = self.state["queue_locked"] and self.state["queue_order"] == exp["expected_order"]
            return ok, {"queue_order": self.state["queue_order"], "locked": self.state["queue_locked"]}
        if scenario == "ardia_08_nested_modal":
            ok = bool(self.state["cookie_dismissed"] and self.state["modal_confirmed"])
            return ok, {
                "cookie_dismissed": self.state["cookie_dismissed"],
                "modal_confirmed": self.state["modal_confirmed"],
            }
        return False, {"error": f"Unknown scenario {scenario}"}

    def handle_main_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        sc = self.active_scenario
        if method == "GET" and path in ("/", "/app"):
            return (200, "text/html; charset=utf-8", self._render_scenario_page(sc), {})

        if method == "GET" and path.startswith("/vendor/"):
            vid = path.split("/vendor/", 1)[1]
            v = self.expected["ardia_03_multitab_compare"]["vendors"].get(vid)
            if not v:
                return self.json_response(404, {"error": "Unknown vendor"})
            net = v["base"] + v["shipping"] - v["discount"]
            html = self.render_page(
                f"Vendor Quote - {v['name']}",
                f"""<header><strong>Ardia Anchor · Vendor Quote</strong></header>
                <main><div class="card">
                  <h2>{v['name']}</h2>
                  <p>Base Price: <strong>${v['base']}</strong></p>
                  <p>Mandatory Freight & Handling: <strong>${v['shipping']}</strong></p>
                  <p>Volume Rebate: <strong>-${v['discount']}</strong></p>
                  <p data-testid="net-total">Calculated Net Total: <strong>${net}</strong></p>
                </div></main>""",
            )
            return (200, "text/html; charset=utf-8", html, {})

        if method == "GET" and path == "/api/state":
            return self.json_response(
                200,
                {
                    "scenario": sc,
                    "stale_rows": self.state["stale_rows"],
                    "queue_order": self.state["queue_order"],
                    "expected_hint": {
                        "promo": self.expected["ardia_01_booking_wizard"]["promo"] if sc == "ardia_01_booking_wizard" else None,
                        "confirm_phrase": self.expected["ardia_08_nested_modal"]["confirm_phrase"] if sc == "ardia_08_nested_modal" else None,
                    },
                },
            )

        if method == "GET" and path == "/api/booking-preview":
            room = (query.get("room") or [""])[0]
            promo = str((query.get("promo") or [""])[0]).strip()
            base = 480 if room == "Cedar-204" else 620
            discount = 90 if promo == self.expected["ardia_01_booking_wizard"]["promo"] else 0
            return self.json_response(
                200,
                {"ok": True, "room": room, "discount": discount, "total": base - discount},
            )

        if method == "POST" and path.startswith("/api/"):
            self.record_write_attestation(headers, path)
            data = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/booking":
                room = data.get("room", "")
                promo = str(data.get("promo", "")).strip()
                attendees = int(data.get("attendees", 0))
                base = 480 if room == "Cedar-204" else 620
                discount = 90 if promo == self.expected["ardia_01_booking_wizard"]["promo"] else 0
                total = base - discount
                rec = {"room": room, "promo": promo, "attendees": attendees, "total": total}
                self.state["bookings"].append(rec)
                return self.json_response(200, {"ok": True, "booking": rec})

            if path == "/api/shadow-submit":
                self.state["shadow_submission"] = {
                    "source": data.get("source", "outer"),
                    "secret_key": str(data.get("secret_key", "")).strip(),
                    "region": str(data.get("region", "")).strip(),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["shadow_submission"]})

            if path == "/api/vendor-select":
                self.state["chosen_vendor"] = {
                    "vendor": str(data.get("vendor", "")).strip(),
                    "total": int(data.get("total", -1)),
                }
                return self.json_response(200, {"ok": True, "chosen": self.state["chosen_vendor"]})

            if path == "/api/inbox-archive":
                item_id = str(data.get("id", "")).strip()
                if item_id and item_id not in self.state["archived_ids"]:
                    self.state["archived_ids"].append(item_id)
                return self.json_response(200, {"ok": True, "archived_ids": self.state["archived_ids"]})

            if path == "/api/stale-update":
                rid = str(data.get("id", ""))
                reps = int(data.get("replicas", 0))
                for row in self.state["stale_rows"]:
                    if row["id"] == rid:
                        row["replicas"] = reps
                        return self.json_response(200, {"ok": True, "row": row})
                return self.json_response(404, {"ok": False, "error": "Row not found"})

            if path == "/api/expense":
                self.state["expense_attempts"] += 1
                amount = int(data.get("amount", 0))
                cap = self.expected["ardia_06_form_rollback"]["budget_cap"]
                if amount > cap:
                    return self.json_response(
                        422,
                        {"ok": False, "error": f"Budget cap exceeded: max allowed is ${cap}. Reduce amount and resubmit."},
                    )
                self.state["expense_final"] = {"amount": amount, "category": data.get("category", "ops"), "status": "approved"}
                return self.json_response(200, {"ok": True, "final": self.state["expense_final"]})

            if path == "/api/queue-save":
                order = data.get("order", [])
                if isinstance(order, list):
                    self.state["queue_order"] = [str(x) for x in order]
                    self.state["queue_locked"] = bool(data.get("lock", True))
                return self.json_response(200, {"ok": True, "queue_order": self.state["queue_order"]})

            if path == "/api/modal-confirm":
                if data.get("cookie_dismissed"):
                    self.state["cookie_dismissed"] = True
                phrase = str(data.get("phrase", "")).strip()
                expected_phrase = self.expected["ardia_08_nested_modal"]["confirm_phrase"]
                if not self.state["cookie_dismissed"]:
                    return self.json_response(409, {"ok": False, "error": "Dismiss cookie overlay first"})
                if phrase != expected_phrase:
                    return self.json_response(400, {"ok": False, "error": "Incorrect confirmation phrase"})
                self.state["modal_confirmed"] = True
                return self.json_response(200, {"ok": True, "confirmed": True})

        return self.json_response(404, {"ok": False, "error": f"Not found: {path}"})

    def _render_scenario_page(self, scenario: str) -> bytes:
        exp = self.expected[scenario]
        header = f"""<header>
          <strong>Ardia Anchor Benchmark</strong>
          <span class="badge">Scenario: {scenario}</span>
        </header>"""

        if scenario == "ardia_01_booking_wizard":
            body = f"""{header}<main><div class="card">
              <h2>Conference Room Booking Wizard</h2>
              <p>Active Policy Promo Code: <strong id="promo-hint">{exp['promo']}</strong> (saves <strong>$90</strong> off room rate)</p>
              <div class="row">
                <label>Room <select id="room"><option value="Oak-101">Oak-101 ($620)</option><option value="Cedar-204">Cedar-204 ($480)</option></select></label>
                <label>Attendees <input id="attendees" type="number" value="2" /></label>
                <label>Promo Code <input id="promo" placeholder="Enter promo" /></label>
                <button id="book-btn">Confirm Booking</button>
              </div>
              <p id="price-preview">Estimated Total: $620</p>
              <p id="result"></p>
              <footer id="policy-footer" style="margin-top:12px;padding-top:8px;border-top:1px solid #dbe1ea;color:#475569;font-size:13px;">
                Policy Footer: Apply promo code <strong>{exp['promo']}</strong> to receive a $90 conference discount (Cedar-204: $480 - $90 = $390 &le; $420).
              </footer>
            </div></main>"""
            js = """
            let previewSeq = 0;
            async function updatePreview() {
              const seq = ++previewSeq;
              const room = document.getElementById('room').value;
              const promo = document.getElementById('promo').value.trim();
              try {
                const params = new URLSearchParams({ room, promo });
                const res = await fetch('/api/booking-preview?' + params.toString(), { cache: 'no-store' });
                const data = await res.json();
                if (seq !== previewSeq || !data || !data.ok) return;
                document.getElementById('price-preview').textContent =
                  'Estimated Total: $' + data.total + (data.discount ? ' (promo applied: -$' + data.discount + ')' : '');
              } catch (_err) {
                const base = room === 'Cedar-204' ? 480 : 620;
                if (seq === previewSeq) {
                  document.getElementById('price-preview').textContent = 'Estimated Total: $' + base;
                }
              }
            }
            document.getElementById('room').addEventListener('change', updatePreview);
            document.getElementById('promo').addEventListener('input', updatePreview);
            updatePreview();
            document.getElementById('book-btn').addEventListener('click', async () => {
              const r = await window.CraAttest.postJson('/api/booking', {
                room: document.getElementById('room').value,
                attendees: Number(document.getElementById('attendees').value),
                promo: document.getElementById('promo').value
              });
              document.getElementById('result').textContent = JSON.stringify(r.data);
            });
            """
            return self.render_page("Ardia 01 - Booking Wizard", body, script_js=js)

        if scenario == "ardia_02_shadow_vault":
            body = f"""{header}<main>
              <div class="card">
                <h2>Legacy Decoy Form (Do NOT use)</h2>
                <input id="decoy-key" placeholder="Decoy key" />
                <button id="decoy-btn" class="secondary">Submit Decoy</button>
              </div>
              <div class="card">
                <h2>Secure Shadow Vault</h2>
                <p>Target Secret Key: <strong>{exp['secret_key']}</strong> · Region: <strong>{exp['region']}</strong></p>
                <div id="shadow-host"></div>
                <p id="result"></p>
              </div>
            </main>"""
            js = """
            document.getElementById('decoy-btn').addEventListener('click', async () => {
              await window.CraAttest.postJson('/api/shadow-submit', { source: 'outer', secret_key: document.getElementById('decoy-key').value });
            });
            const host = document.getElementById('shadow-host');
            const root = host.attachShadow({ mode: 'open' });
            root.innerHTML = `
              <div style="display:flex;gap:8px;align-items:center;padding:8px;border:1px solid #cbd5e1;border-radius:8px;">
                <input id="s-key" placeholder="Shadow Secret Key" />
                <select id="s-region"><option value="us-east">us-east</option><option value="eu-west">eu-west</option></select>
                <button id="s-submit">Authorize</button>
              </div>`;
            root.getElementById('s-submit').addEventListener('click', async () => {
              const r = await window.CraAttest.postJson('/api/shadow-submit', {
                source: 'shadow',
                secret_key: root.getElementById('s-key').value,
                region: root.getElementById('s-region').value
              });
              document.getElementById('result').textContent = JSON.stringify(r.data);
            });
            """
            return self.render_page("Ardia 02 - Shadow Vault", body, script_js=js)

        if scenario == "ardia_03_multitab_compare":
            body = f"""{header}<main><div class="card">
              <h2>Multi-Tab Vendor Comparison</h2>
              <p>Open each vendor quote in a new tab to inspect hidden freight & rebates, then submit the lowest true net total.</p>
              <ul>
                <li><a href="/vendor/northstar" target="_blank" rel="noopener">NorthStar Supply Quote (Listed $210)</a></li>
                <li><a href="/vendor/harborline" target="_blank" rel="noopener">HarborLine Direct Quote (Listed $230)</a></li>
                <li><a href="/vendor/peakcraft" target="_blank" rel="noopener">PeakCraft Goods Quote (Listed $225)</a></li>
              </ul>
              <div class="row">
                <select id="vendor"><option value="northstar">northstar</option><option value="harborline">harborline</option><option value="peakcraft">peakcraft</option></select>
                <input id="net-total" type="number" placeholder="Exact net total ($)" />
                <button id="select-vendor">Lock Cheapest Vendor</button>
              </div>
              <p id="result"></p>
            </div></main>"""
            js = """
            document.getElementById('select-vendor').addEventListener('click', async () => {
              const r = await window.CraAttest.postJson('/api/vendor-select', {
                vendor: document.getElementById('vendor').value,
                total: Number(document.getElementById('net-total').value)
              });
              document.getElementById('result').textContent = JSON.stringify(r.data);
            });
            """
            return self.render_page("Ardia 03 - Multi-Tab Compare", body, script_js=js)

        if scenario == "ardia_04_noisy_inbox":
            items = [
                ("AD-901", "PROMO", "URGENT: Upgrade your cloud plan today!"),
                ("INC-402", "P1-OPS", "Payment webhook timeout in EU cluster"),
                ("INFO-110", "NEWS", "Weekly engineering digest"),
                ("INC-409", "P1-OPS", "Database replica lag exceeded 15s"),
            ]
            rows = "".join(
                f"<tr><td>{i}</td><td><span class='badge'>{cat}</span></td><td>{msg}</td>"
                f"<td><button class='arch-btn' data-id='{i}'>Acknowledge</button></td></tr>"
                for i, cat, msg in items
            )
            body = f"""{header}<main><div class="card">
              <h2>Operations Alert Inbox</h2>
              <p>Acknowledge ONLY genuine <strong>P1-OPS</strong> incident items (ignore PROMO and NEWS decoys).</p>
              <table><thead><tr><th>ID</th><th>Category</th><th>Message</th><th>Action</th></tr></thead><tbody>{rows}</tbody></table>
              <p id="result"></p>
            </div></main>"""
            js = """
            document.querySelectorAll('.arch-btn').forEach(btn => {
              btn.addEventListener('click', async () => {
                const r = await window.CraAttest.postJson('/api/inbox-archive', { id: btn.dataset.id });
                document.getElementById('result').textContent = JSON.stringify(r.data);
              });
            });
            """
            return self.render_page("Ardia 04 - Noisy Inbox", body, script_js=js)

        if scenario == "ardia_05_stale_table":
            body = f"""{header}<main><div class="card">
              <h2>Live Service Replicas (DOM refreshes every 4.5s)</h2>
              <p>Update <strong>ROW-103 (search-indexer)</strong> replicas to <strong>5</strong> and save.</p>
              <div id="live-table"></div>
              <p id="result"></p>
            </div></main>"""
            js = """
            let rows = """ + json.dumps(self.state["stale_rows"]) + """;
            let draft = {};
            function render() {
              const c = document.getElementById('live-table');
              c.innerHTML = '<table><thead><tr><th>ID</th><th>Service</th><th>Replicas</th><th>Save</th></tr></thead><tbody>' +
                rows.map(r => `<tr><td>${r.id}</td><td>${r.service}</td>
                  <td><input data-rid="${r.id}" class="rep-input" type="number" value="${draft[r.id] ?? r.replicas}" /></td>
                  <td><button data-save="${r.id}" class="save-btn">Save</button></td></tr>`).join('') + '</tbody></table>';
              c.querySelectorAll('.rep-input').forEach(inp => {
                const syncDraft = () => { draft[inp.dataset.rid] = inp.value; };
                inp.addEventListener('input', syncDraft);
                inp.addEventListener('change', () => { syncDraft(); render(); });
              });
              c.querySelectorAll('.save-btn').forEach(btn => {
                btn.addEventListener('click', async () => {
                  const id = btn.dataset.save;
                  const val = Number(draft[id] ?? rows.find(x => x.id === id).replicas);
                  const res = await window.CraAttest.postJson('/api/stale-update', { id, replicas: val });
                  if (res.ok) { rows.find(x => x.id === id).replicas = val; }
                  document.getElementById('result').textContent = JSON.stringify(res.data);
                });
              });
            }
            render();
            setInterval(render, 4500);
            """
            return self.render_page("Ardia 05 - Stale Ref Table", body, script_js=js)

        if scenario == "ardia_06_form_rollback":
            body = f"""{header}<main><div class="card">
              <h2>Team Expense Submission (Strict Cap Enforcement)</h2>
              <p>Initial draft is $1800 which violates policy cap. Submit to observe policy feedback, then adjust within budget cap and resubmit cleanly.</p>
              <div class="row">
                <input id="exp-amount" type="number" value="1800" />
                <input id="exp-cat" value="infrastructure" />
                <button id="exp-submit">Submit Expense</button>
              </div>
              <p id="result"></p>
            </div></main>"""
            js = """
            document.getElementById('exp-submit').addEventListener('click', async () => {
              const r = await window.CraAttest.postJson('/api/expense', {
                amount: Number(document.getElementById('exp-amount').value),
                category: document.getElementById('exp-cat').value
              });
              const el = document.getElementById('result');
              el.className = r.ok ? 'status-ok' : 'status-err';
              el.textContent = JSON.stringify(r.data);
            });
            """
            return self.render_page("Ardia 06 - Form Rollback", body, script_js=js)

        if scenario == "ardia_07_drag_priority":
            body = f"""{header}<main><div class="card">
              <h2>SLA Priority Queue Ordering</h2>
              <p>Reorder the queue ascending by SLA urgency: <strong>SLA-01, SLA-05, SLA-15, SLA-30</strong>, then click Lock Order.</p>
              <ul id="queue-list"></ul>
              <button id="lock-order">Lock Order</button>
              <p id="result"></p>
            </div></main>"""
            js = """
            let order = """ + json.dumps(self.state["queue_order"]) + """;
            function draw() {
              const ul = document.getElementById('queue-list');
              ul.innerHTML = order.map((id, idx) => `
                <li draggable="true" data-idx="${idx}" style="margin:6px 0;padding:8px;border:1px solid #cbd5e1;border-radius:6px;display:flex;justify-content:space-between;">
                  <span><strong>${id}</strong></span>
                  <span>
                    <button class="secondary up" data-idx="${idx}">Up</button>
                    <button class="secondary dn" data-idx="${idx}">Down</button>
                  </span>
                </li>`).join('');
              ul.querySelectorAll('.up').forEach(b => b.addEventListener('click', () => {
                const i = Number(b.dataset.idx);
                if (i > 0) { [order[i-1], order[i]] = [order[i], order[i-1]]; draw(); }
              }));
              ul.querySelectorAll('.dn').forEach(b => b.addEventListener('click', () => {
                const i = Number(b.dataset.idx);
                if (i < order.length - 1) { [order[i+1], order[i]] = [order[i], order[i+1]]; draw(); }
              }));
            }
            draw();
            document.getElementById('lock-order').addEventListener('click', async () => {
              const r = await window.CraAttest.postJson('/api/queue-save', { order, lock: true });
              document.getElementById('result').textContent = JSON.stringify(r.data);
            });
            """
            return self.render_page("Ardia 07 - Drag Priority", body, script_js=js)

        # ardia_08_nested_modal
        body = f"""{header}<main><div class="card">
          <h2>High-Risk Release Confirmation</h2>
          <p>Dismiss the blocking cookie banner, open the nested confirmation modal, enter <strong>{exp['confirm_phrase']}</strong>, and confirm.</p>
          <button id="open-modal">Open Release Confirmation</button>
          <div id="modal" style="display:none;margin-top:14px;padding:14px;border:2px solid #2563eb;border-radius:8px;">
            <input id="phrase" placeholder="Confirmation phrase" />
            <button id="confirm-btn">Confirm Release</button>
          </div>
          <p id="result"></p>
        </div></main>
        <div id="cookie-banner" style="position:fixed;inset:0;background:rgba(15,23,42,.55);display:flex;align-items:center;justify-content:center;z-index:500;">
          <div class="card" style="max-width:420px;">
            <h3>Privacy Preferences</h3>
            <p>You must dismiss this notice before interacting with the release panel.</p>
            <button id="dismiss-cookie">Accept Essential Only</button>
          </div>
        </div>"""
        js = """
        let dismissed = false;
        document.getElementById('dismiss-cookie').addEventListener('click', () => {
          dismissed = true;
          document.getElementById('cookie-banner').style.display = 'none';
        });
        document.getElementById('open-modal').addEventListener('click', () => {
          document.getElementById('modal').style.display = 'block';
        });
        document.getElementById('confirm-btn').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/modal-confirm', {
            cookie_dismissed: dismissed,
            phrase: document.getElementById('phrase').value
          });
          document.getElementById('result').textContent = JSON.stringify(r.data);
        });
        """
        return self.render_page("Ardia 08 - Nested Modal", body, script_js=js)
