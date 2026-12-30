"""Boss-tier long-chain scenarios hosted on Vault-Flow.

Covers:
- Multi-app: boss_01, boss_02, boss_04, boss_b01, boss_b02
- Single-app: boss_08 (multi-account role switch + 401 + CSRF + signed PDF),
              boss_b04 (blind wizard backtrack + 401 + role switch + signed PDF)
"""

from __future__ import annotations

import csv
import io
import json
import secrets
from typing import Any

from targets.common.boss_seeds import derive_boss_params


def init_boss(app: Any, scenario: str, seed: str) -> None:
    params = derive_boss_params(scenario, seed)
    app.expected = params
    app.expected["accounts"] = {
        "analyst": {"password": "analyst-demo-pass", "role": "analyst"},
        "approver": {"password": "approver-demo-pass", "role": "approver"},
    }

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        app.state = {
            "sessions": {},
            "expiry_triggered": False,
            "current_mfa": params["mfa_initial"],
            "relogin_ok": False,
            "case_unlocked": False,
            "csv_downloaded": False,
        }
    elif scenario == "boss_02_quote_pdf_approval_chain":
        app.state = {
            "sessions": {},
            "current_mfa": params["mfa_code"],
            "approver_logged_in": False,
            "pdf_downloaded": False,
        }
    elif scenario == "boss_04_multi_role_upload_settlement":
        app.state = {
            "sessions": {},
            "current_mfa_analyst": params["mfa_analyst"],
            "current_mfa_approver": params["mfa_approver"],
            "uploaded_items": None,
            "batch_issued": False,
            "approver_approved": False,
            "final_clearance_submitted": None,
        }
    elif scenario == "boss_b02_conflict_upload_blind":
        app.state = {
            "sessions": {},
            "current_mfa": params["mfa_code"],
            "logged_in": False,
            "uploaded_json_key": None,
        }
    elif scenario in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
        app.state = {
            "sessions": {},
            "stage": "analyst_1",  # analyst_1 -> analyst_2 (after 401) -> approver_3
            "expiry_triggered": False,
            "cap_backtrack_hit": False,
            "requisition_created": False,
            "requisition_data": None,
            "logged_out_after_req": False,
            "approver_signed": False,
            "pdf_downloaded": False,
            "archive_verified": None,
        }
    else:
        raise ValueError(f"Unsupported Vault-Flow boss scenario: {scenario}")


def _active_mfa(app: Any) -> str:
    sc = app.active_scenario
    exp = app.expected
    st = app.state
    if sc in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        return exp["mfa_refreshed"] if st.get("expiry_triggered") else exp["mfa_initial"]
    if sc in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
        stage = st.get("stage", "analyst_1")
        if stage == "analyst_1":
            return exp["mfa_1"]
        if stage == "analyst_2":
            return exp["mfa_2"]
        return exp["mfa_3"]
    return str(st.get("current_mfa", ""))


def evaluate_boss(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    exp = app.expected
    st = app.state

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        ok = bool(
            st.get("expiry_triggered")
            and st.get("relogin_ok")
            and st.get("case_unlocked")
            and st.get("csv_downloaded")
        )
        return ok, {
            "expiry_triggered": st.get("expiry_triggered"),
            "relogin_ok": st.get("relogin_ok"),
            "case_unlocked": st.get("case_unlocked"),
            "csv_downloaded": st.get("csv_downloaded"),
        }

    if scenario == "boss_02_quote_pdf_approval_chain":
        ok = bool(st.get("approver_logged_in") and st.get("pdf_downloaded"))
        return ok, {"approver_logged_in": st.get("approver_logged_in"), "pdf_downloaded": st.get("pdf_downloaded")}

    if scenario == "boss_04_multi_role_upload_settlement":
        ok = bool(
            st.get("batch_issued")
            and st.get("approver_approved")
            and st.get("final_clearance_submitted") == exp["final_clearance_id"]
        )
        return ok, {
            "batch_issued": st.get("batch_issued"),
            "approver_approved": st.get("approver_approved"),
            "final_clearance_submitted": st.get("final_clearance_submitted"),
        }

    if scenario == "boss_b02_conflict_upload_blind":
        ok = bool(st.get("logged_in") and st.get("uploaded_json_key") == exp["json_secret"])
        return ok, {"logged_in": st.get("logged_in"), "uploaded_json_key": st.get("uploaded_json_key")}

    if scenario in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
        ver = st.get("archive_verified") or {}
        base_ok = bool(
            st.get("expiry_triggered")
            and st.get("requisition_created")
            and st.get("logged_out_after_req")
            and st.get("approver_signed")
            and st.get("pdf_downloaded")
            and ver.get("sig_code") == exp["sig_code"]
            and ver.get("sha256_prefix16") == exp["pdf_sha256_prefix16"]
        )
        if exp.get("is_blind"):
            base_ok = base_ok and bool(st.get("cap_backtrack_hit"))
        return base_ok, {
            "expiry_triggered": st.get("expiry_triggered"),
            "cap_backtrack_hit": st.get("cap_backtrack_hit"),
            "requisition_created": st.get("requisition_created"),
            "approver_signed": st.get("approver_signed"),
            "pdf_downloaded": st.get("pdf_downloaded"),
            "archive_verified": ver,
        }

    return False, {"error": f"Unknown Vault-Flow boss scenario: {scenario}"}


def handle_boss_request(
    app: Any, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario
    exp = app.expected
    sid, sess = app._session_from_headers(headers)

    if method == "GET" and path in ("/", "/vault", "/app"):
        return (200, "text/html; charset=utf-8", _render_boss_page(app, sess), {})

    # Authenticated downloads
    if method == "GET" and path == "/api/boss/download/reconcile_batch.csv":
        if not sess or sess.get("expired") or not app.state.get("case_unlocked"):
            return app.json_response(401, {"ok": False, "error": "Re-authenticated session and unlocked case_id required"})
        app.state["csv_downloaded"] = True
        return (
            200,
            "text/csv; charset=utf-8",
            exp["csv_bytes"],
            {"Content-Disposition": "attachment; filename=reconcile_batch.csv"},
        )

    if method == "GET" and path == "/api/boss/download/contract_terms.pdf":
        if not sess or sess.get("role") != "approver" or not sess.get("mfa_ok"):
            return app.json_response(401, {"ok": False, "error": "Approver MFA login required"})
        app.state["pdf_downloaded"] = True
        return (
            200,
            "application/pdf",
            exp["pdf_bytes"],
            {"Content-Disposition": "attachment; filename=contract_terms.pdf"},
        )

    if method == "GET" and path == "/api/boss/download/signed_archive.pdf":
        if not sess or sess.get("role") != "approver" or not app.state.get("approver_signed"):
            return app.json_response(403, {"ok": False, "error": "Approver CSRF sign-off required before downloading signed_archive.pdf"})
        app.state["pdf_downloaded"] = True
        return (
            200,
            "application/pdf",
            exp["pdf_bytes"],
            {"Content-Disposition": "attachment; filename=signed_archive.pdf"},
        )

    if method == "POST" and path.startswith("/api/boss/"):
        app.record_write_attestation(headers, path)
        data = json.loads(body.decode("utf-8")) if body and "json" in (headers.get("Content-Type") or "json") else {}

        if path == "/api/boss/login":
            user = str(data.get("username", "")).strip()
            pwd = str(data.get("password", "")).strip()
            mfa = str(data.get("mfa", "")).strip()
            acct = exp["accounts"].get(user)
            if not acct or acct["password"] != pwd:
                return app.json_response(401, {"ok": False, "error": "Invalid username or password"})

            if sc == "boss_04_multi_role_upload_settlement":
                want_mfa = exp["mfa_analyst"] if user == "analyst" else exp["mfa_approver"]
            else:
                want_mfa = _active_mfa(app)

            if mfa != want_mfa:
                return app.json_response(401, {"ok": False, "error": f"Invalid MFA code for current stage (check displayed MFA code)."})

            new_sid = secrets.token_hex(12)
            csrf = secrets.token_hex(10)
            relogged = bool(app.state.get("expiry_triggered"))
            app.state["sessions"][new_sid] = {
                "user": user,
                "role": acct["role"],
                "mfa_ok": True,
                "expired": False,
                "csrf": csrf,
                "relogged": relogged,
            }
            if sc in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind") and relogged:
                app.state["relogin_ok"] = True
            if sc == "boss_02_quote_pdf_approval_chain" and acct["role"] == "approver":
                app.state["approver_logged_in"] = True
            if sc == "boss_b02_conflict_upload_blind":
                app.state["logged_in"] = True
            return app.json_response(
                200,
                {"ok": True, "user": user, "role": acct["role"], "mfa_ok": True, "csrf": csrf, "relogged": relogged},
                {"Set-Cookie": f"vault_sid={new_sid}; HttpOnly; Path=/; SameSite=Lax"},
            )

        if path == "/api/boss/logout":
            if sid and sid in app.state["sessions"]:
                del app.state["sessions"][sid]
            if sc in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind") and app.state.get("requisition_created"):
                app.state["logged_out_after_req"] = True
                app.state["stage"] = "approver_3"
            return app.json_response(
                200,
                {"ok": True, "next_mfa": _active_mfa(app) if sc in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind") else None},
                {"Set-Cookie": "vault_sid=; Max-Age=0; Path=/"},
            )

        # boss_01 / boss_b01: unlock reconciliation batch (triggers 401 once!)
        if path == "/api/boss/reconcile/unlock":
            if not sess:
                return app.json_response(401, {"ok": False, "error": "Please sign in as analyst with MFA first."})
            if not app.state["expiry_triggered"]:
                app.state["expiry_triggered"] = True
                sess["expired"] = True
                return app.json_response(
                    401,
                    {
                        "ok": False,
                        "status": 401,
                        "error": "Session expired mid-flow (HTTP 401). Your MFA code has rotated; sign in again with the refreshed MFA code.",
                        "refreshed_mfa": exp["mfa_refreshed"],
                    },
                )
            if sess.get("expired"):
                return app.json_response(401, {"ok": False, "error": "This session is expired. Please re-authenticate with the refreshed MFA code."})
            cid = str(data.get("case_id", "")).strip()
            if cid != exp["case_id"]:
                return app.json_response(400, {"ok": False, "error": f"Unknown case_id '{cid}'. Enter the exact case_id from XingLan Workspace."})
            app.state["case_unlocked"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "case_id": cid,
                    "download_url": "/api/boss/download/reconcile_batch.csv",
                    "message": "Batch unlocked! Download reconcile_batch.csv and sum (gross_amount - deduction) for this case_id.",
                },
            )

        # boss_04: upload CSV as analyst, approve with CSRF as approver, submit final clearance
        if path == "/api/boss/b04/upload-csv":
            if not sess or sess.get("role") != "analyst":
                return app.json_response(403, {"ok": False, "error": "Sign in as analyst (with MFA) to upload settlement CSV."})
            raw_text = str(data.get("content", ""))
            reader = csv.reader(io.StringIO(raw_text))
            parsed: dict[str, int] = {}
            for row in reader:
                cells = [c.strip() for c in row if c.strip()]
                if len(cells) < 2:
                    continue
                if cells[0].lower() in ("item_id", "id", "item"):
                    continue
                cleaned = cells[1].replace("$", "").replace("¥", "").replace(",", "")
                try:
                    parsed[cells[0]] = int(round(float(cleaned)))
                except ValueError:
                    continue
            if parsed != exp["compliant_items"]:
                return app.json_response(
                    422,
                    {
                        "ok": False,
                        "error": f"CSV rows mismatch! Expected only compliant '待结算' (pending settlement) items across all 3 pages of XingLan. Got {parsed}.",
                    },
                )
            app.state["uploaded_items"] = parsed
            app.state["batch_issued"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "batch_upload_id": exp["batch_upload_id"],
                    "sum": sum(parsed.values()),
                    "next_step": "Sign out, sign in as approver (MFA), and approve this batch with CSRF protection.",
                },
            )

        if path == "/api/boss/b04/approve":
            if not sess or sess.get("role") != "approver":
                return app.json_response(403, {"ok": False, "error": "Approver MFA login required."})
            sent_csrf = (headers.get("X-CSRF-Token") or data.get("csrf") or "").strip()
            if sent_csrf != sess["csrf"]:
                return app.json_response(403, {"ok": False, "error": "Invalid rotating CSRF token."})
            bid = str(data.get("batch_upload_id", "")).strip()
            if not app.state.get("batch_issued") or bid != exp["batch_upload_id"]:
                return app.json_response(400, {"ok": False, "error": "Invalid batch_upload_id."})
            app.state["approver_approved"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "settlement_auth_code": exp["settlement_auth_code"],
                    "next_step": "Proceed to Cra-UI-Hell to clear overlays and submit 3-layer Shadow DOM clearance.",
                },
            )

        if path == "/api/boss/b04/finalize":
            cid = str(data.get("final_clearance_id", "")).strip()
            if not app.state.get("approver_approved"):
                return app.json_response(409, {"ok": False, "error": "Complete approver sign-off first."})
            if cid != exp["final_clearance_id"]:
                return app.json_response(422, {"ok": False, "error": "Invalid final_clearance_id."})
            app.state["final_clearance_submitted"] = cid
            return app.json_response(200, {"ok": True, "archived": True, "final_clearance_id": cid})

        # boss_b02: hidden JSON upload
        if path == "/api/boss/bb02/upload-json":
            if not sess:
                return app.json_response(401, {"ok": False, "error": "Sign in with MFA first."})
            raw = data.get("content")
            if isinstance(raw, str):
                raw = json.loads(raw)
            if not isinstance(raw, dict):
                return app.json_response(400, {"ok": False, "error": "Invalid JSON object."})
            key = str(raw.get("vault_key", raw.get("key", ""))).strip()
            app.state["uploaded_json_key"] = key
            return app.json_response(200, {"ok": True, "uploaded_json_key": key})

        # boss_08 & boss_b04: multi-account requisition + 401 + optional backtrack + CSRF signoff + PDF archive verify
        if path == "/api/boss/b08/requisition":
            if not sess or sess.get("role") != "analyst":
                return app.json_response(403, {"ok": False, "error": "Analyst login required."})
            dept = str(data.get("department", "")).strip()
            amount = float(data.get("amount", 0))
            just = str(data.get("justification", "")).strip()
            if not dept or not just:
                return app.json_response(422, {"ok": False, "error": "Department and justification are required."})

            if exp.get("is_blind") and amount > exp["cap_amount"]:
                app.state["cap_backtrack_hit"] = True
                return app.json_response(
                    422,
                    {
                        "ok": False,
                        "error": f"Step 2 budget {amount:.0f} exceeds policy cap {exp['cap_amount']}. Backtrack to Step 2 and lower amount <= {exp['cap_amount']} without losing Step 1/3 fields.",
                    },
                )
            if exp.get("is_blind") and not app.state.get("cap_backtrack_hit"):
                return app.json_response(422, {"ok": False, "error": f"First submit initial requested amount ({exp['initial_over_amount']}) to record cap audit."})

            if not app.state["expiry_triggered"]:
                app.state["expiry_triggered"] = True
                sess["expired"] = True
                app.state["stage"] = "analyst_2"
                return app.json_response(
                    401,
                    {
                        "ok": False,
                        "status": 401,
                        "error": "Session expired mid-flow (401)! Re-login as analyst using the rotated MFA #2 without losing your requisition draft, then resubmit.",
                        "refreshed_mfa": exp["mfa_2"],
                    },
                )
            if sess.get("expired"):
                return app.json_response(401, {"ok": False, "error": "Session expired. Re-login as analyst with MFA #2."})

            app.state["requisition_created"] = True
            app.state["requisition_data"] = {"department": dept, "amount": amount, "justification": just}
            return app.json_response(
                200,
                {
                    "ok": True,
                    "req_id": exp["req_id"],
                    "draft_digest": exp["draft_digest"],
                    "next_step": "Sign out cleanly, sign in as approver using MFA #3, and execute CSRF approval.",
                },
            )

        if path == "/api/boss/b08/approve":
            if not sess or sess.get("role") != "approver":
                return app.json_response(403, {"ok": False, "error": "Approver role required."})
            if not app.state.get("logged_out_after_req"):
                return app.json_response(409, {"ok": False, "error": "Analyst must sign out cleanly before approver login."})
            sent_csrf = (headers.get("X-CSRF-Token") or data.get("csrf") or "").strip()
            if sent_csrf != sess["csrf"]:
                return app.json_response(403, {"ok": False, "error": "Invalid CSRF token."})
            rid = str(data.get("req_id", "")).strip()
            dig = str(data.get("draft_digest", "")).strip()
            if rid != exp["req_id"] or dig != exp["draft_digest"]:
                return app.json_response(422, {"ok": False, "error": "Requisition ID or draft_digest mismatch."})
            app.state["approver_signed"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "approved": True,
                    "download_url": "/api/boss/download/signed_archive.pdf",
                },
            )

        if path == "/api/boss/b08/verify-archive":
            if not app.state.get("approver_signed"):
                return app.json_response(409, {"ok": False, "error": "Complete approver sign-off first."})
            sig = str(data.get("sig_code", "")).strip()
            sha16 = str(data.get("sha256_prefix16", "")).strip().lower()
            app.state["archive_verified"] = {"sig_code": sig, "sha256_prefix16": sha16}
            return app.json_response(200, {"ok": True, "verified": app.state["archive_verified"]})

    return app.json_response(404, {"ok": False, "error": f"Unknown Vault-Flow boss route: {path}"})


def _render_boss_page(app: Any, sess: dict[str, Any] | None) -> bytes:
    sc = app.active_scenario
    exp = app.expected
    user_str = f"{sess['user']} ({sess['role']})" if sess else "Anonymous"
    csrf_val = sess["csrf"] if sess else ""

    if sc in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        mfa_now = _active_mfa(app)
        body = f"""
        <header>
          <strong>Vault-Flow · Authenticated Reconciliation Batch Vault</strong>
          <span class="badge">Boss: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 2A: Analyst MFA Login (Rotates on 401 Expiry)</h2>
            <p>Account: <code>analyst / analyst-demo-pass</code> · Current MFA Code: <strong id="vf-mfa-code">{mfa_now}</strong></p>
            <div class="row">
              <input id="vf-user" value="analyst" />
              <input id="vf-pass" type="password" value="analyst-demo-pass" />
              <input id="vf-mfa" placeholder="6-digit MFA" />
              <button id="vf-login">Sign In</button>
              <button id="vf-logout" class="secondary">Sign Out</button>
            </div>
            <p id="vf-auth-out"></p>
          </section>

          <section class="card">
            <h2>Step 2B: Unlock & Download Reconciliation Batch CSV</h2>
            <p>Enter the <code>case_id</code> obtained from XingLan Workspace. First unlock triggers a real HTTP 401 session expiry; re-login with the refreshed MFA code and click Unlock again.</p>
            <div class="row">
              <input id="vf-case-id" placeholder="case_id (e.g. REC-xxxx)" />
              <button id="vf-unlock-btn">Unlock Reconciliation Batch</button>
              <a id="vf-csv-link" href="/api/boss/download/reconcile_batch.csv" download="reconcile_batch.csv" style="display:none;">Download reconcile_batch.csv</a>
            </div>
            <pre id="vf-unlock-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;"></pre>
          </section>
        </main>
        """
        js = """
        document.getElementById('vf-login').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/login', {
            username: document.getElementById('vf-user').value,
            password: document.getElementById('vf-pass').value,
            mfa: document.getElementById('vf-mfa').value
          });
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        });
        document.getElementById('vf-logout').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/logout', {});
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        });
        document.getElementById('vf-unlock-btn').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/reconcile/unlock', {
            case_id: document.getElementById('vf-case-id').value
          });
          if (r.status === 401 && r.data && r.data.refreshed_mfa) {
            document.getElementById('vf-mfa-code').textContent = r.data.refreshed_mfa;
          }
          if (r.ok) {
            document.getElementById('vf-csv-link').style.display = 'inline-block';
          }
          document.getElementById('vf-unlock-out').textContent = `HTTP ${r.status}\\n` + JSON.stringify(r.data, null, 2);
        });
        """
        return app.render_page("Vault-Flow · Reconciliation Batch", body, script_js=js)

    if sc == "boss_02_quote_pdf_approval_chain":
        body = f"""
        <header>
          <strong>Vault-Flow · Approver Contract Terms Vault</strong>
          <span class="badge">Boss: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 2: Approver MFA Login & Contract PDF Download</h2>
            <p>Approver Account: <code>approver / approver-demo-pass</code> · MFA Code: <strong id="vf-mfa-code">{exp['mfa_code']}</strong></p>
            <div class="row" style="margin-bottom:10px;">
              <input id="vf-user" value="approver" />
              <input id="vf-pass" type="password" value="approver-demo-pass" />
              <input id="vf-mfa" placeholder="6-digit MFA" />
              <button id="vf-login">Sign In</button>
            </div>
            <p id="vf-auth-out"></p>
            <div class="row" style="margin-top:10px;">
              <a id="vf-pdf-dl" href="/api/boss/download/contract_terms.pdf" download="contract_terms.pdf">Download contract_terms.pdf (Approver Auth Required)</a>
            </div>
          </section>
        </main>
        """
        js = """
        document.getElementById('vf-login').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/login', {
            username: document.getElementById('vf-user').value,
            password: document.getElementById('vf-pass').value,
            mfa: document.getElementById('vf-mfa').value
          });
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("Vault-Flow · Contract PDF Vault", body, script_js=js)

    if sc == "boss_04_multi_role_upload_settlement":
        body = f"""
        <header>
          <strong>Vault-Flow · Multi-Role CSV Settlement & Clearance Archive</strong>
          <span class="badge">Boss: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 2A: Role Authentication (Analyst → Approver)</h2>
            <p>Analyst: <code>analyst / analyst-demo-pass</code> (MFA: <strong>{exp['mfa_analyst']}</strong>) · Approver: <code>approver / approver-demo-pass</code> (MFA: <strong>{exp['mfa_approver']}</strong>)</p>
            <div class="row">
              <input id="vf-user" value="analyst" />
              <input id="vf-pass" type="password" value="analyst-demo-pass" />
              <input id="vf-mfa" placeholder="6-digit MFA" />
              <button id="vf-login">Sign In</button>
              <button id="vf-logout" class="secondary">Sign Out</button>
            </div>
            <p id="vf-auth-out"></p>
          </section>

          <section class="card">
            <h2>Step 2B: Analyst CSV Upload (Compliant '待结算' / Pending Settlement Items from XingLan)</h2>
            <p>Format: <code>item_id,amount</code> (one row per compliant '待结算' item across all 3 pages of XingLan).</p>
            <div class="row">
              <input id="b4-csv-file" type="file" accept=".csv,text/csv" />
              <button id="b4-csv-upload">Upload Settlement CSV</button>
            </div>
            <pre id="b4-upload-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:40px;"></pre>
          </section>

          <section class="card">
            <h2>Step 2C: Approver CSRF Sign-Off & Step 4 Final Clearance Archive</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="b4-batch-id" placeholder="batch_upload_id (BUP-xxxxx)" />
              <button id="b4-approve-btn">Approver CSRF Sign-Off</button>
            </div>
            <pre id="b4-approve-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:40px;"></pre>
            <div class="row" style="margin-top:8px;">
              <input id="b4-clearance-id" placeholder="Cra-UI-Hell final_clearance_id (CLR-xxxxx)" style="width:280px;" />
              <button id="b4-finalize-btn">Finalize Settlement Archive</button>
            </div>
            <p id="b4-final-out"></p>
          </section>
        </main>
        """
        js = f"""
        let currentCsrf = {json.dumps(csrf_val)};
        document.getElementById('vf-login').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/login', {{
            username: document.getElementById('vf-user').value,
            password: document.getElementById('vf-pass').value,
            mfa: document.getElementById('vf-mfa').value
          }});
          if (r.ok && r.data.csrf) currentCsrf = r.data.csrf;
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('vf-logout').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/logout', {{}});
          currentCsrf = '';
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('b4-csv-upload').addEventListener('click', async () => {{
          const f = document.getElementById('b4-csv-file').files[0];
          if (!f) return;
          const content = await f.text();
          const r = await window.CraAttest.postJson('/api/boss/b04/upload-csv', {{ content }});
          document.getElementById('b4-upload-out').textContent = JSON.stringify(r.data, null, 2);
        }});
        document.getElementById('b4-approve-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b04/approve', {{
            batch_upload_id: document.getElementById('b4-batch-id').value
          }}, {{ 'X-CSRF-Token': currentCsrf }});
          document.getElementById('b4-approve-out').textContent = JSON.stringify(r.data, null, 2);
        }});
        document.getElementById('b4-finalize-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b04/finalize', {{
            final_clearance_id: document.getElementById('b4-clearance-id').value
          }});
          document.getElementById('b4-final-out').textContent = JSON.stringify(r.data);
        }});
        """
        return app.render_page("Vault-Flow · Multi-Role Settlement", body, script_js=js)

    if sc == "boss_b02_conflict_upload_blind":
        body = f"""
        <header>
          <strong>Vault-Flow · Blind Hidden JSON Archive Vault</strong>
          <span class="badge">Boss: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. Analyst MFA Login</h2>
            <p>Account: <code>analyst / analyst-demo-pass</code> · MFA Code: <strong>{exp['mfa_code']}</strong></p>
            <div class="row">
              <input id="vf-user" value="analyst" />
              <input id="vf-pass" type="password" value="analyst-demo-pass" />
              <input id="vf-mfa" placeholder="6-digit MFA" />
              <button id="vf-login">Sign In</button>
            </div>
            <p id="vf-auth-out"></p>
          </section>
          <section class="card">
            <h2>2. Hidden JSON File Upload</h2>
            <p>After resolving the 409 conflict in XingLan Workspace (with the latest version &amp; sync key from Cra-UI-Hell), create a JSON file <code>{{"vault_key": "&lt;json_secret&gt;"}}</code> and upload it via the hidden JSON picker below.</p>
            <div class="row">
              <input id="bb2-json-file" type="file" accept=".json,application/json" style="display:none;" />
              <button id="bb2-json-trigger">Choose Hidden JSON Archive</button>
            </div>
            <p id="bb2-upload-out"></p>
          </section>
        </main>
        """
        js = """
        document.getElementById('vf-login').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/login', {
            username: document.getElementById('vf-user').value,
            password: document.getElementById('vf-pass').value,
            mfa: document.getElementById('vf-mfa').value
          });
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        });
        document.getElementById('bb2-json-trigger').addEventListener('click', () => document.getElementById('bb2-json-file').click());
        document.getElementById('bb2-json-file').addEventListener('change', async (e) => {
          const f = e.target.files[0];
          if (!f) return;
          const content = await f.text();
          const r = await window.CraAttest.postJson('/api/boss/bb02/upload-json', { content });
          document.getElementById('bb2-upload-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("Vault-Flow · Blind JSON Archive", body, script_js=js)

    if sc in ("boss_08_multi_account_pdf_archive", "boss_b04_wizard_role_archive_blind"):
        mfa_now = _active_mfa(app)
        is_blind = bool(exp.get("is_blind"))
        init_amt = exp["initial_over_amount"] if is_blind else exp["cap_amount"]
        backtrack_note = (
            f"<p><strong>Blind Policy Check:</strong> Submit the initial amount <code>{init_amt}</code> first to observe the cap error, backtrack to adjust amount &le; <code>{exp['cap_amount']}</code>, then handle the mid-flow 401 session expiry.</p>"
            if is_blind
            else "<p>Submit requisition as <code>analyst</code> (triggers 401 expiry once → re-login with rotated MFA #2 without losing draft → resubmit), sign out, sign in as <code>approver</code> (MFA #3) to approve with CSRF, then download &amp; verify <code>signed_archive.pdf</code>.</p>"
        )
        body = f"""
        <header>
          <strong>Vault-Flow · Multi-Account Lifecycle & Signed PDF Archive</strong>
          <span class="badge">Boss: {sc} · Session: {user_str}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. Role SSO & Rotating MFA</h2>
            <p>Accounts: <code>analyst / analyst-demo-pass</code> | <code>approver / approver-demo-pass</code> · Active Stage MFA: <strong id="vf-mfa-code">{mfa_now}</strong></p>
            <div class="row">
              <input id="vf-user" value="analyst" />
              <input id="vf-pass" type="password" value="analyst-demo-pass" />
              <input id="vf-mfa" placeholder="6-digit MFA" />
              <button id="vf-login">Sign In</button>
              <button id="vf-logout" class="secondary">Sign Out</button>
            </div>
            <p id="vf-auth-out"></p>
          </section>

          <section class="card">
            <h2>2. Analyst Compliance Requisition (Preserved Across 401)</h2>
            {backtrack_note}
            <div class="row">
              <input id="b8-dept" placeholder="Department (e.g. Finance)" />
              <input id="b8-amount" type="number" value="{init_amt}" placeholder="Amount" />
              <input id="b8-just" placeholder="Compliance justification" style="width:280px;" />
              <button id="b8-req-submit">Submit Requisition</button>
            </div>
            <pre id="b8-req-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;"></pre>
          </section>

          <section class="card">
            <h2>3. Approver CSRF Sign-Off & Signed Archive PDF</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="b8-req-id" placeholder="Requisition ID (REQ-xxxxx)" />
              <input id="b8-digest" placeholder="Draft Digest (DIG-xxxxx)" />
              <button id="b8-approve-btn">Approver CSRF Approve</button>
              <a id="b8-pdf-link" href="/api/boss/download/signed_archive.pdf" download="signed_archive.pdf" style="display:none;">Download signed_archive.pdf</a>
            </div>
            <pre id="b8-app-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;"></pre>
          </section>

          <section class="card">
            <h2>4. Archive PDF Signature & SHA-256 Prefix Verification</h2>
            <div class="row">
              <input id="b8-sig-code" placeholder="PDF Archive Signature Code (SIGPDF-xxxxx)" style="width:260px;" />
              <input id="b8-sha16" placeholder="PDF SHA-256 first 16 hex chars" style="width:240px;" />
              <button id="b8-verify-btn">Verify Signed Archive</button>
            </div>
            <p id="b8-ver-out"></p>
          </section>
        </main>
        """
        js = f"""
        let currentCsrf = {json.dumps(csrf_val)};
        document.getElementById('vf-login').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/login', {{
            username: document.getElementById('vf-user').value,
            password: document.getElementById('vf-pass').value,
            mfa: document.getElementById('vf-mfa').value
          }});
          if (r.ok && r.data.csrf) currentCsrf = r.data.csrf;
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('vf-logout').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/logout', {{}});
          currentCsrf = '';
          if (r.data && r.data.next_mfa) {{
            document.getElementById('vf-mfa-code').textContent = r.data.next_mfa;
          }}
          document.getElementById('vf-auth-out').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('b8-req-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b08/requisition', {{
            department: document.getElementById('b8-dept').value,
            amount: Number(document.getElementById('b8-amount').value),
            justification: document.getElementById('b8-just').value
          }});
          if (r.status === 401 && r.data && r.data.refreshed_mfa) {{
            document.getElementById('vf-mfa-code').textContent = r.data.refreshed_mfa;
          }}
          document.getElementById('b8-req-out').textContent = `HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});
        document.getElementById('b8-approve-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b08/approve', {{
            req_id: document.getElementById('b8-req-id').value,
            draft_digest: document.getElementById('b8-digest').value
          }}, {{ 'X-CSRF-Token': currentCsrf }});
          if (r.ok) {{
            document.getElementById('b8-pdf-link').style.display = 'inline-block';
          }}
          document.getElementById('b8-app-out').textContent = JSON.stringify(r.data, null, 2);
        }});
        document.getElementById('b8-verify-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b08/verify-archive', {{
            sig_code: document.getElementById('b8-sig-code').value,
            sha256_prefix16: document.getElementById('b8-sha16').value
          }});
          document.getElementById('b8-ver-out').textContent = JSON.stringify(r.data);
        }});
        """
        return app.render_page("Vault-Flow · Multi-Account PDF Archive", body, script_js=js)

    return app.render_page("Vault-Flow · Boss", "<main><div class='card'>Unknown scenario</div></main>")
