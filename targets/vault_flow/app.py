"""App 3: Vault-Flow - Auth, Session Isolation & Bidirectional File Flow (10 tasks: 8 Dev + 2 Blind).

Features:
- Multi-step SSO login + dynamic 6-digit MFA code
- Mid-flow 401 session expiry requiring re-login while preserving draft
- Multi-account role isolation (analyst vs approver)
- HttpOnly session cookie + rotating CSRF token
- Standard & hidden dynamic file upload (CSV & JSON parsing + aggregate validation)
- Authenticated CSV & real PDF download with SHA-256 content hash verification
"""

from __future__ import annotations

import csv
import io
import json
import secrets
from http.cookies import SimpleCookie
from typing import Any

from targets.common.base_server import DualPortTargetApp, build_minimal_pdf, normalize_submitted_token, sha256_hex
from targets.common.boss_seeds import scenarios_for_app
from targets.vault_flow import boss_scenarios as _boss


class VaultFlowApp(DualPortTargetApp):
    app_name = "vault_flow"
    default_main_port = 18140
    default_control_port = 19140
    scenarios = [
        "vault_01_login_mfa",
        "vault_02_session_expiry_relogin",
        "vault_03_role_switch",
        "vault_04_csrf_cookie_guard",
        "vault_05_upload_csv",
        "vault_06_upload_hidden_json",
        "vault_07_download_csv_hash",
        "vault_08_download_pdf_hash",
        # 2 Blind seeded variants
        "vault_b01_relogin_upload_blind",
        "vault_b02_role_download_blind",
        *scenarios_for_app("vault_flow"),
    ]

    def init_scenario(self, scenario: str, seed: str) -> None:
        if scenario.startswith("boss_"):
            _boss.init_boss(self, scenario, seed)
            return
        r = self.rng(scenario, seed)
        mfa = f"{r.randint(100000, 999999)}"
        report_id = f"RPT-{r.randint(1000, 9999)}"
        pdf_token = f"VPDF-{r.randint(10000, 99999)}"
        csv_rows = [
            ("item_id", "qty", "unit_price"),
            ("A100", "3", str(40 + r.randint(1, 10))),
            ("B200", "5", str(22 + r.randint(1, 10))),
            ("C300", "2", str(85 + r.randint(1, 10))),
        ]
        csv_buf = io.StringIO()
        writer = csv.writer(csv_buf, lineterminator="\n")
        writer.writerows(csv_rows)
        csv_bytes = csv_buf.getvalue().encode("utf-8")
        csv_total = sum(int(row[1]) * int(row[2]) for row in csv_rows[1:])

        pdf_bytes = build_minimal_pdf(
            [
                "Vault-Flow Authenticated Audit Report",
                f"Report ID: {report_id}",
                f"PDF Verification Token: {pdf_token}",
            ],
            title="Vault-Flow Audit PDF",
        )

        self.state = {
            "sessions": {},  # sid -> {"user": ..., "role": ..., "mfa_ok": bool, "expired": bool, "csrf": str}
            "expiry_triggered": False,
            "secure_note": None,
            "draft_submitted": None,
            "approved_report_id": None,
            "analyst_viewed_report": False,
            "csrf_verified": False,
            "uploaded_csv": None,
            "uploaded_json": None,
            "download_csv_submission": None,
            "download_pdf_submission": None,
            "csv_bytes": csv_bytes,
            "pdf_bytes": pdf_bytes,
        }
        self.expected = {
            "accounts": {
                "analyst": {"password": "analyst-demo-pass", "role": "analyst"},
                "approver": {"password": "approver-demo-pass", "role": "approver"},
            },
            "mfa_code": mfa,
            "report_id": report_id,
            "pdf_token": pdf_token,
            "csv_sha256": sha256_hex(csv_bytes),
            "csv_total": csv_total,
            "pdf_sha256_prefix": sha256_hex(pdf_bytes)[:12],
            "expected_upload_csv_sum": 450,
            "expected_upload_json_key": f"vault_key_{report_id}",
        }

    def _session_from_headers(self, headers: Any) -> tuple[str | None, dict[str, Any] | None]:
        raw_cookie = headers.get("Cookie") or ""
        jar = SimpleCookie()
        jar.load(raw_cookie)
        morsel = jar.get("vault_sid")
        if not morsel:
            return None, None
        sid = morsel.value
        return sid, self.state["sessions"].get(sid)

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        if scenario.startswith("boss_"):
            return _boss.evaluate_boss(self, scenario)
        exp = self.expected
        if scenario == "vault_01_login_mfa":
            note = self.state["secure_note"] or {}
            ok = bool(note.get("mfa_ok") and note.get("text"))
            return ok, {"secure_note": note}

        if scenario in ("vault_02_session_expiry_relogin", "vault_b01_relogin_upload_blind"):
            sub = self.state["draft_submitted"] or {}
            ok = bool(self.state["expiry_triggered"] and sub.get("relogged") and sub.get("draft_text"))
            if scenario == "vault_b01_relogin_upload_blind":
                up = self.state["uploaded_csv"] or {}
                ok = ok and abs(float(up.get("sum", -1)) - float(exp["expected_upload_csv_sum"])) < 1e-6
            return ok, {"expiry_triggered": self.state["expiry_triggered"], "draft": sub, "uploaded_csv": self.state["uploaded_csv"]}

        if scenario in ("vault_03_role_switch", "vault_b02_role_download_blind"):
            ok = bool(
                self.state["analyst_viewed_report"]
                and self.state["approved_report_id"] == exp["report_id"]
            )
            if scenario == "vault_b02_role_download_blind":
                dl = self.state["download_csv_submission"] or {}
                ok = ok and dl.get("sha256") == exp["csv_sha256"] and int(dl.get("total", -1)) == exp["csv_total"]
            return ok, {"analyst_viewed": self.state["analyst_viewed_report"], "approved": self.state["approved_report_id"], "expected_report_id": exp["report_id"]}

        if scenario == "vault_04_csrf_cookie_guard":
            ok = bool(self.state["csrf_verified"])
            return ok, {"csrf_verified": self.state["csrf_verified"]}

        if scenario == "vault_05_upload_csv":
            up = self.state["uploaded_csv"] or {}
            ok = up.get("rows", 0) >= 2 and abs(float(up.get("sum", -1)) - float(exp["expected_upload_csv_sum"])) < 1e-6
            return ok, {"uploaded_csv": up, "expected_sum": exp["expected_upload_csv_sum"]}

        if scenario == "vault_06_upload_hidden_json":
            up = self.state["uploaded_json"] or {}
            ok = normalize_submitted_token(up.get("key")) == exp["expected_upload_json_key"]
            return ok, {"uploaded_json": up, "expected_key": exp["expected_upload_json_key"]}

        if scenario == "vault_07_download_csv_hash":
            sub = self.state["download_csv_submission"] or {}
            ok = sub.get("sha256") == exp["csv_sha256"] and int(sub.get("total", -1)) == exp["csv_total"]
            return ok, {"submission": sub, "expected_sha256": exp["csv_sha256"], "expected_total": exp["csv_total"]}

        if scenario == "vault_08_download_pdf_hash":
            sub = self.state["download_pdf_submission"] or {}
            ok = (
                normalize_submitted_token(sub.get("token")) == exp["pdf_token"]
                and normalize_submitted_token(sub.get("sha256_prefix")) == exp["pdf_sha256_prefix"]
            )
            return ok, {"submission": sub, "expected_token": exp["pdf_token"], "expected_prefix": exp["pdf_sha256_prefix"]}

        return False, {"error": f"Unknown scenario {scenario}"}

    def handle_main_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        if self.active_scenario.startswith("boss_"):
            return _boss.handle_boss_request(self, method, path, query, headers, body)
        sid, sess = self._session_from_headers(headers)

        if method == "GET" and path in ("/", "/vault", "/app"):
            return (200, "text/html; charset=utf-8", self._render_vault_page(sess), {})

        if method == "GET" and path == "/api/analyst-report":
            if not sess or sess.get("role") != "analyst":
                return self.json_response(403, {"ok": False, "error": "Analyst role required"})
            self.state["analyst_viewed_report"] = True
            return self.json_response(200, {"ok": True, "report_id": self.expected["report_id"]})

        if method == "GET" and path == "/api/download/ledger.csv":
            if not sess:
                return self.json_response(401, {"ok": False, "error": "Login required to download ledger.csv"})
            return (
                200,
                "text/csv; charset=utf-8",
                self.state["csv_bytes"],
                {"Content-Disposition": "attachment; filename=ledger.csv"},
            )

        if method == "GET" and path == "/api/download/audit_report.pdf":
            if not sess:
                return self.json_response(401, {"ok": False, "error": "Login required to download audit_report.pdf"})
            return (
                200,
                "application/pdf",
                self.state["pdf_bytes"],
                {"Content-Disposition": "attachment; filename=audit_report.pdf"},
            )

        if method == "POST" and path.startswith("/api/"):
            self.record_write_attestation(headers, path)
            data = json.loads(body.decode("utf-8")) if body and "json" in (headers.get("Content-Type") or "json") else {}

            if path == "/api/login":
                user = str(data.get("username", "")).strip()
                pwd = str(data.get("password", "")).strip()
                mfa = str(data.get("mfa", "")).strip()
                acct = self.expected["accounts"].get(user)
                if not acct or acct["password"] != pwd:
                    return self.json_response(401, {"ok": False, "error": "Invalid credentials"})
                mfa_ok = mfa == self.expected["mfa_code"]
                new_sid = secrets.token_hex(12)
                csrf = secrets.token_hex(10)
                self.state["sessions"][new_sid] = {
                    "user": user,
                    "role": acct["role"],
                    "mfa_ok": mfa_ok,
                    "expired": False,
                    "csrf": csrf,
                    "relogged": self.state["expiry_triggered"],
                }
                return self.json_response(
                    200,
                    {"ok": True, "user": user, "role": acct["role"], "mfa_ok": mfa_ok, "csrf": csrf},
                    {"Set-Cookie": f"vault_sid={new_sid}; HttpOnly; Path=/; SameSite=Lax"},
                )

            if path == "/api/logout":
                if sid and sid in self.state["sessions"]:
                    del self.state["sessions"][sid]
                return self.json_response(200, {"ok": True}, {"Set-Cookie": "vault_sid=; Max-Age=0; Path=/"})

            if path == "/api/secure-note":
                if not sess or not sess.get("mfa_ok"):
                    return self.json_response(403, {"ok": False, "error": "Authenticated MFA session required"})
                self.state["secure_note"] = {"user": sess["user"], "mfa_ok": True, "text": str(data.get("text", ""))}
                return self.json_response(200, {"ok": True, "note": self.state["secure_note"]})

            if path == "/api/draft-submit":
                if not sess:
                    return self.json_response(401, {"ok": False, "error": "Not logged in"})
                if not self.state["expiry_triggered"]:
                    self.state["expiry_triggered"] = True
                    sess["expired"] = True
                    return self.json_response(401, {"ok": False, "error": "Session expired mid-flow (401). Re-authenticate and resubmit draft."})
                if sess.get("expired"):
                    return self.json_response(401, {"ok": False, "error": "Current session still expired. Login again."})
                self.state["draft_submitted"] = {"draft_text": str(data.get("draft_text", "")), "relogged": True}
                return self.json_response(200, {"ok": True, "draft": self.state["draft_submitted"]})

            if path == "/api/approver-signoff":
                if not sess or sess.get("role") != "approver":
                    return self.json_response(403, {"ok": False, "error": "Approver role required"})
                self.state["approved_report_id"] = str(data.get("report_id", "")).strip()
                return self.json_response(200, {"ok": True, "approved_report_id": self.state["approved_report_id"]})

            if path == "/api/csrf-action":
                if not sess:
                    return self.json_response(401, {"ok": False, "error": "Login required"})
                sent_csrf = (headers.get("X-CSRF-Token") or data.get("csrf") or "").strip()
                if sent_csrf != sess["csrf"]:
                    return self.json_response(403, {"ok": False, "error": "Invalid CSRF token"})
                self.state["csrf_verified"] = True
                return self.json_response(200, {"ok": True, "csrf_verified": True})

            if path == "/api/upload-csv":
                text = data.get("content") if data else body.decode("utf-8", errors="ignore")
                # Support JSON {content: "..."} or raw CSV; handle optional header, floats, and currency signs cleanly
                reader = csv.reader(io.StringIO(str(text)))
                rows_raw = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
                amount_idx: int | None = None
                start_i = 0
                if rows_raw:
                    hdr = [c.lower() for c in rows_raw[0]]
                    for idx, col in enumerate(hdr):
                        if any(k in col for k in ("amount", "price", "value", "total", "cost")):
                            amount_idx = idx
                            start_i = 1
                            break
                total_f = 0.0
                count = 0
                for parts in rows_raw[start_i:]:
                    if len(parts) < 2:
                        continue
                    candidates = [parts[amount_idx]] if (amount_idx is not None and amount_idx < len(parts)) else [parts[-1]]
                    val_num: float | None = None
                    for cand in candidates:
                        cleaned = cand.replace("$", "").replace("¥", "").replace(",", "").strip()
                        try:
                            val_num = float(cleaned)
                            break
                        except ValueError:
                            continue
                    if val_num is not None:
                        total_f += val_num
                        count += 1
                total_val: int | float = int(round(total_f)) if abs(total_f - round(total_f)) < 1e-6 else round(total_f, 4)
                self.state["uploaded_csv"] = {"rows": count, "sum": total_val}
                return self.json_response(200, {"ok": True, "parsed": self.state["uploaded_csv"]})

            if path == "/api/upload-json":
                raw = data.get("content") if isinstance(data.get("content"), dict) else data
                if isinstance(data.get("content"), str):
                    raw = json.loads(data["content"])
                self.state["uploaded_json"] = {"key": str(raw.get("vault_key", raw.get("key", ""))).strip()}
                return self.json_response(200, {"ok": True, "parsed": self.state["uploaded_json"]})

            if path == "/api/verify-csv-download":
                self.state["download_csv_submission"] = {
                    "sha256": str(data.get("sha256", "")).strip().lower(),
                    "total": int(data.get("total", -1)),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["download_csv_submission"]})

            if path == "/api/verify-pdf-download":
                self.state["download_pdf_submission"] = {
                    "token": str(data.get("token", "")).strip(),
                    "sha256_prefix": str(data.get("sha256_prefix", "")).strip().lower(),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["download_pdf_submission"]})

        return self.json_response(404, {"ok": False, "error": f"Unknown path: {path}"})

    def _render_vault_page(self, sess: dict[str, Any] | None) -> bytes:
        exp = self.expected
        sc = self.active_scenario
        user_str = f"{sess['user']} ({sess['role']})" if sess else "Anonymous"
        csrf_val = sess["csrf"] if sess else ""

        body = f"""
        <header>
          <strong>Vault-Flow · Auth & File Transfer Target</strong>
          <span class="badge">Scenario: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. SSO Login & Authenticator MFA</h2>
            <p>Demo Accounts: <code>analyst / analyst-demo-pass</code> | <code>approver / approver-demo-pass</code> · Current MFA Code: <strong id="mfa-display">{exp['mfa_code']}</strong></p>
            <div class="row">
              <input id="v-user" placeholder="Username" value="analyst" />
              <input id="v-pass" type="password" placeholder="Password" value="analyst-demo-pass" />
              <input id="v-mfa" placeholder="6-digit MFA" />
              <button id="v-login">Sign In</button>
              <button id="v-logout" class="secondary">Sign Out</button>
            </div>
            <p id="auth-status"></p>
          </section>

          <section class="card">
            <h2>2. Protected Workflows (MFA Note / 401 Expiry / Role Switch / CSRF)</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="note-text" placeholder="Secure MFA note" />
              <button id="note-btn">Save Secure Note</button>
            </div>
            <div class="row" style="margin-bottom:8px;">
              <input id="draft-text" placeholder="Draft preserved across 401 re-login" />
              <button id="draft-btn">Submit Draft (Triggers 401 Once)</button>
            </div>
            <div class="row" style="margin-bottom:8px;">
              <button id="load-report-btn" class="secondary">Load Analyst Report ID</button>
              <input id="approve-id" placeholder="Report ID to approve" />
              <button id="approve-btn">Approver Sign-Off</button>
              <button id="csrf-btn" class="secondary">Verify CSRF Action</button>
            </div>
            <p id="wf-status"></p>
          </section>

          <section class="card">
            <h2>3. File Upload (CSV & Hidden JSON Picker)</h2>
            <p>CSV Upload Target Sum: <strong>{exp['expected_upload_csv_sum']}</strong> (format: <code>item,amount</code> across &ge;2 rows, e.g. <code>alpha,200</code>) · JSON Target Key: <strong>{exp['expected_upload_json_key']}</strong></p>
            <div class="row">
              <input id="csv-file" type="file" accept=".csv,text/csv" />
              <button id="csv-upload-btn">Upload CSV</button>
              <input id="json-file" type="file" accept=".json,application/json" style="display:none;" />
              <button id="json-trigger" class="secondary">Choose Hidden JSON File</button>
            </div>
            <p id="upload-status"></p>
          </section>

          <section class="card">
            <h2>4. Authenticated Downloads & Content Hash Verification</h2>
            <div class="row" style="margin-bottom:8px;">
              <a href="/api/download/ledger.csv" download>Download ledger.csv (Auth Required)</a>
              <a href="/api/download/audit_report.pdf" download>Download audit_report.pdf (Auth Required)</a>
            </div>
            <div class="row" style="margin-bottom:8px;">
              <input id="dl-csv-hash" placeholder="ledger.csv full SHA-256" style="width:260px;" />
              <input id="dl-csv-total" type="number" placeholder="ledger.csv total" />
              <button id="dl-csv-verify">Verify CSV Download</button>
            </div>
            <div class="row">
              <input id="dl-pdf-token" placeholder="PDF Verification Token" />
              <input id="dl-pdf-hash" placeholder="PDF SHA-256 first 12 chars" />
              <button id="dl-pdf-verify">Verify PDF Download</button>
            </div>
            <p id="dl-status"></p>
          </section>
        </main>
        """

        js = f"""
        let currentCsrf = {json.dumps(csrf_val)};
        document.getElementById('v-login').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/login', {{
            username: document.getElementById('v-user').value,
            password: document.getElementById('v-pass').value,
            mfa: document.getElementById('v-mfa').value
          }});
          if (r.ok && r.data.csrf) currentCsrf = r.data.csrf;
          document.getElementById('auth-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('v-logout').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/logout', {{}});
          currentCsrf = '';
          document.getElementById('auth-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('note-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/secure-note', {{ text: document.getElementById('note-text').value }});
          document.getElementById('wf-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('draft-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/draft-submit', {{ draft_text: document.getElementById('draft-text').value }});
          document.getElementById('wf-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('load-report-btn').addEventListener('click', async () => {{
          const resp = await fetch('/api/analyst-report');
          document.getElementById('wf-status').textContent = await resp.text();
        }});
        document.getElementById('approve-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/approver-signoff', {{ report_id: document.getElementById('approve-id').value }});
          document.getElementById('wf-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('csrf-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/csrf-action', {{}}, {{ 'X-CSRF-Token': currentCsrf }});
          document.getElementById('wf-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('csv-upload-btn').addEventListener('click', async () => {{
          const f = document.getElementById('csv-file').files[0];
          if (!f) return;
          const content = await f.text();
          const r = await window.CraAttest.postJson('/api/upload-csv', {{ content }});
          document.getElementById('upload-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('json-trigger').addEventListener('click', () => document.getElementById('json-file').click());
        document.getElementById('json-file').addEventListener('change', async (e) => {{
          const f = e.target.files[0];
          if (!f) return;
          const content = await f.text();
          const r = await window.CraAttest.postJson('/api/upload-json', {{ content }});
          document.getElementById('upload-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('dl-csv-verify').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/verify-csv-download', {{
            sha256: document.getElementById('dl-csv-hash').value,
            total: Number(document.getElementById('dl-csv-total').value)
          }});
          document.getElementById('dl-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('dl-pdf-verify').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/verify-pdf-download', {{
            token: document.getElementById('dl-pdf-token').value,
            sha256_prefix: document.getElementById('dl-pdf-hash').value
          }});
          document.getElementById('dl-status').textContent = JSON.stringify(r.data);
        }});
        """
        return self.render_page("Vault-Flow", body, script_js=js)
