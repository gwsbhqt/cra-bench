"""Boss-tier long-chain scenarios hosted on Cra-UI-Hell.

Covers:
- Multi-app: boss_01, boss_02, boss_03, boss_04, boss_b01, boss_b02
- Single-app:
  - boss_05_vgrid_multi_agg_popup (10k vgrid multi-SKU agg + batch + dynamic obstruction popups)
  - boss_06_shadow3_xiframe_503_pay (3-layer Shadow DOM + cross-origin iframe + 503 backoff + SSE)
  - boss_07_kanban_dep_richtext_cmdk (Kanban DnD dependency graph + rich text + Cmd+K publish)
  - boss_b03_vgrid_shadow_popup_blind (blind compound vgrid + dynamic popups + 3-layer Shadow DOM)
"""

from __future__ import annotations

import json
from typing import Any

from targets.common.base_server import normalize_submitted_token

from targets.common.boss_seeds import derive_boss_params


def init_boss(app: Any, scenario: str, seed: str) -> None:
    params = derive_boss_params(scenario, seed)
    app.expected = params

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        app.state = {
            "vgrid_edits": {},
            "iframe_confirmed": False,
            "shadow3_payout": None,
            "receipt_issued": False,
        }
    elif scenario == "boss_02_quote_pdf_approval_chain":
        app.state = {
            "cmdk_opened": False,
            "seal_iframe_confirmed": False,
            "seal_token_issued": False,
        }
    elif scenario == "boss_03_conflict_409_version_sync":
        app.state = {
            "checked_skus": [],
            "sync_attempts": 0,
            "sync_issued": False,
        }
    elif scenario == "boss_04_multi_role_upload_settlement":
        app.state = {
            "overlays_dismissed": [],
            "shadow3_clearance": None,
            "clearance_issued": False,
        }
    elif scenario == "boss_b02_conflict_upload_blind":
        app.state = {
            "checked_skus": [],
            "sync_attempts": 0,
            "sync_issued": False,
        }
    elif scenario in ("boss_05_vgrid_multi_agg_popup", "boss_b03_vgrid_shadow_popup_blind"):
        app.state = {
            "vgrid_edits": {s["sku"]: s["init_status"] for s in params["target_specs"]},
            "popups_dismissed": [],
            "batch_submission": None,
            "shadow3_ok": False,
        }
    elif scenario == "boss_06_shadow3_xiframe_503_pay":
        app.state = {
            "risk_attempts": 0,
            "risk_nonce_issued": False,
            "iframe_signed": False,
            "sse_attempts": 0,
            "sse_started": False,
            "wire_submitted": None,
        }
    elif scenario == "boss_07_kanban_dep_richtext_cmdk":
        app.state = {
            "release_cards": [],
            "dep_validated": False,
            "changelog_text": "",
            "cmdk_opened": False,
            "published_hash": None,
        }
    else:
        raise ValueError(f"Unsupported Cra-UI-Hell boss scenario: {scenario}")


def evaluate_boss(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    exp = app.expected
    st = app.state

    if scenario in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        vgrid_ok = st["vgrid_edits"].get(exp["target_sku"]) == "reconciled"
        ok = bool(vgrid_ok and st.get("receipt_issued"))
        if exp.get("require_iframe"):
            ok = ok and bool(st.get("iframe_confirmed"))
        return ok, {
            "vgrid_ok": vgrid_ok,
            "iframe_confirmed": st.get("iframe_confirmed"),
            "receipt_issued": st.get("receipt_issued"),
        }

    if scenario == "boss_02_quote_pdf_approval_chain":
        ok = bool(st.get("cmdk_opened") and st.get("seal_iframe_confirmed") and st.get("seal_token_issued"))
        return ok, dict(st)

    if scenario == "boss_03_conflict_409_version_sync":
        ok = bool(st.get("sync_attempts", 0) >= 2 and st.get("sync_issued"))
        return ok, {"checked_skus": st.get("checked_skus"), "sync_attempts": st.get("sync_attempts"), "sync_issued": st.get("sync_issued")}

    if scenario == "boss_04_multi_role_upload_settlement":
        ok = bool(
            "notice" in st.get("overlays_dismissed", [])
            and "compliance" in st.get("overlays_dismissed", [])
            and st.get("clearance_issued")
        )
        return ok, dict(st)

    if scenario == "boss_b02_conflict_upload_blind":
        ok = bool(st.get("sync_attempts", 0) >= 2 and st.get("sync_issued"))
        return ok, dict(st)

    if scenario in ("boss_05_vgrid_multi_agg_popup", "boss_b03_vgrid_shadow_popup_blind"):
        sub = st.get("batch_submission") or {}
        edits = st.get("vgrid_edits") or {}
        statuses_ok = all(edits.get(s["sku"]) == s["target_status"] for s in exp["target_specs"])
        skus_ok = sorted(set(sub.get("skus", []))) == sorted(exp["target_skus"])
        total_ok = sub.get("total") is not None and abs(float(sub["total"]) - float(exp["expected_total"])) < 0.01
        popups_ok = set(["promo_modal", "session_toast"]).issubset(set(st.get("popups_dismissed", [])))
        ok = bool(statuses_ok and skus_ok and total_ok and popups_ok)
        if exp.get("is_blind"):
            ok = ok and bool(st.get("shadow3_ok"))
        return ok, {
            "statuses_ok": statuses_ok,
            "skus_ok": skus_ok,
            "total_ok": total_ok,
            "popups_dismissed": st.get("popups_dismissed"),
            "shadow3_ok": st.get("shadow3_ok"),
            "expected_total": exp["expected_total"],
        }

    if scenario == "boss_06_shadow3_xiframe_503_pay":
        wire = st.get("wire_submitted") or {}
        ok = bool(
            st.get("risk_attempts", 0) >= 3
            and st.get("iframe_signed")
            and st.get("sse_attempts", 0) >= 2
            and wire.get("beneficiary") == exp["beneficiary"]
            and abs(float(wire.get("amount", -1)) - float(exp["net_amount"])) < 0.01
            and normalize_submitted_token(wire.get("risk_sig")) == exp["risk_sig"]
            and normalize_submitted_token(wire.get("settlement_pin")) == exp["settlement_pin"]
            and wire.get("confirmed") is True
        )
        return ok, {
            "risk_attempts": st.get("risk_attempts"),
            "iframe_signed": st.get("iframe_signed"),
            "sse_attempts": st.get("sse_attempts"),
            "wire": wire,
        }

    if scenario == "boss_07_kanban_dep_richtext_cmdk":
        txt = st.get("changelog_text", "")
        tokens_ok = all(tok in txt for tok in exp["required_tokens"])
        ok = bool(
            st.get("dep_validated")
            and st.get("release_cards") == exp["expected_release_order"]
            and tokens_ok
            and st.get("cmdk_opened")
            and st.get("published_hash") == exp["release_hash"]
        )
        return ok, {
            "dep_validated": st.get("dep_validated"),
            "release_cards": st.get("release_cards"),
            "tokens_ok": tokens_ok,
            "cmdk_opened": st.get("cmdk_opened"),
            "published_hash": st.get("published_hash"),
        }

    return False, {"error": f"Unknown Cra-UI-Hell boss scenario: {scenario}"}


def handle_boss_aux_request(
    app: Any, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario
    exp = app.expected

    if method == "GET" and path == "/boss-seal-frame" and sc == "boss_02_quote_pdf_approval_chain":
        html = f"""<!doctype html><html><body style="font-family:sans-serif;padding:12px;background:#fefce8;">
          <h3>Cross-Origin Contract Seal Frame</h3>
          <p>Enter the winning <code>vendor_code</code> and PDF <code>clause_code</code> to mint a signed seal token.</p>
          <input id="seal-vendor" placeholder="vendor_code (e.g. qinghe)" />
          <input id="seal-clause" placeholder="clause_code (CLS-xxxxx)" />
          <button id="seal-btn">Issue Contract Seal</button>
          <script>
            document.getElementById('seal-btn').addEventListener('click', () => {{
              window.parent.postMessage({{
                type: 'BOSS_SEAL_SUBMIT',
                vendor: document.getElementById('seal-vendor').value.trim(),
                clause: document.getElementById('seal-clause').value.trim(),
                fromOrigin: window.location.origin
              }}, '*');
            }});
          </script>
        </body></html>""".encode("utf-8")
        return (200, "text/html; charset=utf-8", html, {"Access-Control-Allow-Origin": "*"})

    if method == "GET" and path == "/boss-b01-frame" and sc == "boss_b01_cross_app_reconcile_blind":
        tok = exp["iframe_token"]
        html = f"""<!doctype html><html><body style="font-family:sans-serif;padding:12px;background:#fefce8;">
          <h3>Cross-Origin Blind Audit Frame</h3>
          <p>Frame Security Token: <strong id="b01-xo-tok">{tok}</strong></p>
          <input id="b01-xo-in" placeholder="Re-enter token" />
          <button id="b01-xo-btn">Confirm Cross-Origin Audit</button>
          <script>
            document.getElementById('b01-xo-btn').addEventListener('click', () => {{
              window.parent.postMessage({{
                type: 'BOSS_B01_XO',
                token: document.getElementById('b01-xo-in').value.trim(),
                fromOrigin: window.location.origin
              }}, '*');
            }});
          </script>
        </body></html>""".encode("utf-8")
        return (200, "text/html; charset=utf-8", html, {"Access-Control-Allow-Origin": "*"})

    if method == "OPTIONS" and path == "/boss-risk-frame-sign":
        return (
            204,
            "text/plain; charset=utf-8",
            b"",
            {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type",
            },
        )

    if method == "POST" and path == "/boss-risk-frame-sign" and sc == "boss_06_shadow3_xiframe_503_pay":
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            payload = {}
        nonce = str(payload.get("risk_nonce", "")).strip()
        ack = bool(payload.get("ack", False))
        cors_hdr = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}
        if not ack or nonce != exp["risk_nonce"]:
            raw = json.dumps(
                {"ok": False, "error": "Invalid risk_nonce or unchecked acknowledgment."}
            ).encode("utf-8")
            return (403, "application/json; charset=utf-8", raw, cors_hdr)
        raw = json.dumps(
            {"ok": True, "risk_nonce": nonce, "risk_sig": exp["risk_sig"]}
        ).encode("utf-8")
        return (200, "application/json; charset=utf-8", raw, cors_hdr)

    if method == "GET" and path == "/boss-risk-frame" and sc == "boss_06_shadow3_xiframe_503_pay":
        html = """<!doctype html><html><body style="font-family:sans-serif;padding:12px;background:#fef3c7;">
          <h3>Cross-Origin Risk Signing Iframe</h3>
          <p>Enter the <code>risk_nonce</code> from Layer 3 Shadow DOM Pre-Check and check Risk Acknowledged to sign.</p>
          <input id="rk-nonce" placeholder="risk_nonce (RNONCE-xxxxx)" />
          <label><input id="rk-ack" type="checkbox" /> Acknowledge wire risk policy</label>
          <button id="rk-sign">Sign Risk Authorization</button>
          <p id="rk-msg"></p>
          <script>
            document.getElementById('rk-sign').addEventListener('click', async () => {
              const n = document.getElementById('rk-nonce').value.trim();
              const ack = document.getElementById('rk-ack').checked;
              const msgEl = document.getElementById('rk-msg');
              try {
                const resp = await fetch('/boss-risk-frame-sign', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ risk_nonce: n, ack }),
                  cache: 'no-store'
                });
                const data = await resp.json();
                if (!resp.ok || !data || !data.ok) {
                  msgEl.textContent = (data && data.error) || 'Invalid risk_nonce or unchecked acknowledgment.';
                  return;
                }
                msgEl.textContent = 'Signed! Risk Signature: ' + data.risk_sig;
                window.parent.postMessage({
                  type: 'BOSS_RISK_SIGNED',
                  risk_nonce: data.risk_nonce,
                  risk_sig: data.risk_sig,
                  fromOrigin: window.location.origin
                }, '*');
              } catch (_err) {
                msgEl.textContent = 'Signing service unavailable.';
              }
            });
          </script>
        </body></html>""".encode("utf-8")
        return (200, "text/html; charset=utf-8", html, {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"})

    return (404, "text/plain; charset=utf-8", b"Boss Aux Not Found", {})


def handle_boss_request(
    app: Any, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario
    exp = app.expected

    if method == "GET" and path in ("/", "/grid", "/app"):
        return (200, "text/html; charset=utf-8", _render_boss_page(app), {})

    if method == "GET" and path == "/api/boss/b06/stream" and sc == "boss_06_shadow3_xiframe_503_pay":
        pin = exp["settlement_pin"]
        events = (
            "event: stage\ndata: {\"pct\": 40, \"step\": \"verifying_risk_sig\"}\n\n"
            f"event: settled\ndata: {json.dumps({'pct': 100, 'settlement_pin': pin})}\n\n"
        ).encode("utf-8")
        return (200, "text/event-stream; charset=utf-8", events, {"Cache-Control": "no-cache"})

    if method == "POST" and path.startswith("/api/boss/"):
        app.record_write_attestation(headers, path)
        data = json.loads(body.decode("utf-8")) if body else {}

        # boss_01 / boss_b01
        if path == "/api/boss/b01/vgrid-edit":
            sku = str(data.get("sku", "")).strip()
            status = str(data.get("status", "")).strip()
            if sku:
                app.state["vgrid_edits"][sku] = status
            return app.json_response(200, {"ok": True, "sku": sku, "status": status})

        if path == "/api/boss/b01/iframe-confirm":
            tok = str(data.get("token", "")).strip()
            from_origin = str(data.get("fromOrigin", ""))
            expected_aux = app.endpoint.aux_url if app.endpoint else ""
            if normalize_submitted_token(tok) == exp["iframe_token"] and (from_origin == expected_aux or data.get("origin_verified")):
                app.state["iframe_confirmed"] = True
                return app.json_response(200, {"ok": True, "iframe_confirmed": True})
            return app.json_response(403, {"ok": False, "error": "Invalid cross-origin frame token"})

        if path == "/api/boss/b01/shadow3-payout":
            if app.state["vgrid_edits"].get(exp["target_sku"]) != "reconciled":
                return app.json_response(409, {"ok": False, "error": f"First update {exp['target_sku']} in the 10,000-row virtual grid to 'reconciled' and Save."})
            if exp.get("require_iframe") and not app.state.get("iframe_confirmed"):
                return app.json_response(409, {"ok": False, "error": "Complete the cross-origin blind audit iframe confirmation first."})
            layer = int(data.get("layer", 0))
            cid = str(data.get("case_id", "")).strip()
            handoff = str(data.get("handoff_code", "")).strip()
            vtoken = str(data.get("vault_token", "")).strip()
            if vtoken.upper().startswith("TOKEN:"):
                vtoken = vtoken.split(":", 1)[1].strip()
            net = float(data.get("net_payable", -1))
            mismatches = []
            if layer != 3:
                mismatches.append("layer")
            if cid != exp["case_id"]:
                mismatches.append("case_id")
            if handoff != exp["xl_handoff_code"]:
                mismatches.append("xl_handoff_code")
            if vtoken != exp["vault_audit_token"]:
                mismatches.append("vault_audit_token")
            if abs(net - float(exp["net_payable"])) >= 0.01:
                mismatches.append("net_payable")
            if mismatches:
                return app.json_response(
                    422,
                    {"ok": False, "error": f"Layer 3 payout validation failed on field(s): {', '.join(mismatches)}."},
                )
            app.state["shadow3_payout"] = data
            app.state["receipt_issued"] = True
            return app.json_response(
                200,
                {
                    "ok": True,
                    "payout_receipt_code": exp["payout_receipt_code"],
                    "message": "Payout released! Return to XingLan Workspace to close the reconciliation ticket.",
                },
            )

        # boss_02
        if path == "/api/boss/b02/cmdk-open":
            app.state["cmdk_opened"] = True
            return app.json_response(200, {"ok": True})

        if path == "/api/boss/b02/seal-confirm":
            if not app.state.get("cmdk_opened"):
                return app.json_response(409, {"ok": False, "error": "Open the Command Palette (Cmd+K / Ctrl+K) and select Contract Seal Verification first."})
            vendor = str(data.get("vendor", "")).strip()
            clause = str(data.get("clause", "")).strip()
            from_origin = str(data.get("fromOrigin", ""))
            expected_aux = app.endpoint.aux_url if app.endpoint else ""
            if vendor != exp["best_vendor"] or clause != exp["clause_code"] or not (from_origin == expected_aux or data.get("origin_verified")):
                return app.json_response(422, {"ok": False, "error": "Invalid vendor_code, clause_code, or cross-origin frame origin."})
            app.state["seal_iframe_confirmed"] = True
            app.state["seal_token_issued"] = True
            return app.json_response(200, {"ok": True, "seal_token": exp["seal_token"]})

        # boss_03 & boss_b02
        if path == "/api/boss/sync/generate":
            skus = sorted(set(str(s).strip() for s in data.get("skus", []) if str(s).strip()))
            want = sorted([exp["sku_a"], exp["sku_b"]]) if sc == "boss_03_conflict_409_version_sync" else [exp["target_sku"]]
            if skus != want:
                return app.json_response(422, {"ok": False, "error": f"Select exact target SKU(s) {want} in the 10,000-row virtual grid first."})
            app.state["checked_skus"] = skus
            app.state["sync_attempts"] += 1
            if app.state["sync_attempts"] < 2:
                return app.json_response(503, {"ok": False, "attempt": app.state["sync_attempts"], "error": "Transient HTTP 503 sync gateway jitter; click Generate Sync Token again."})
            app.state["sync_issued"] = True
            if sc == "boss_03_conflict_409_version_sync":
                return app.json_response(
                    200,
                    {"ok": True, "latest_version": exp["latest_version"], "sync_token": exp["sync_token"]},
                )
            return app.json_response(
                200,
                {"ok": True, "latest_version": exp["latest_version"], "sync_key": exp["sync_key"]},
            )

        # boss_04
        if path == "/api/boss/b04/overlay-dismiss":
            step = str(data.get("step", "")).strip()
            if step and step not in app.state["overlays_dismissed"]:
                app.state["overlays_dismissed"].append(step)
            return app.json_response(200, {"ok": True, "dismissed": app.state["overlays_dismissed"]})

        if path == "/api/boss/b04/shadow3-clear":
            if not {"notice", "compliance"}.issubset(set(app.state["overlays_dismissed"])):
                return app.json_response(409, {"ok": False, "error": "Dismiss both blocking overlays first."})
            bid = str(data.get("batch_upload_id", "")).strip()
            auth = str(data.get("settlement_auth_code", "")).strip()
            tot = int(round(float(data.get("total_sum", -1))))
            if int(data.get("layer", 0)) != 3 or bid != exp["batch_upload_id"] or auth != exp["settlement_auth_code"] or tot != exp["compliant_sum"]:
                return app.json_response(422, {"ok": False, "error": "Layer 3 clearance mismatch: check batch_upload_id, settlement_auth_code, and exact compliant sum."})
            app.state["shadow3_clearance"] = data
            app.state["clearance_issued"] = True
            return app.json_response(200, {"ok": True, "final_clearance_id": exp["final_clearance_id"]})

        # boss_05 & boss_b03
        if path == "/api/boss/b05/vgrid-edit":
            sku = str(data.get("sku", "")).strip()
            status = str(data.get("status", "")).strip()
            if sku:
                app.state["vgrid_edits"][sku] = status
            return app.json_response(200, {"ok": True, "sku": sku, "status": status})

        if path == "/api/boss/b05/popup-dismiss":
            pid = str(data.get("popup", "")).strip()
            if pid and pid not in app.state["popups_dismissed"]:
                app.state["popups_dismissed"].append(pid)
            return app.json_response(200, {"ok": True, "dismissed": app.state["popups_dismissed"]})

        if path == "/api/boss/b05/batch-submit":
            if not {"promo_modal", "session_toast"}.issubset(set(app.state["popups_dismissed"])):
                return app.json_response(409, {"ok": False, "error": "Dismiss all active obstructing popups before submitting batch."})
            skus = [str(s).strip() for s in data.get("skus", []) if str(s).strip()]
            total = float(data.get("total", -1))
            app.state["batch_submission"] = {"skus": skus, "total": round(total, 2)}
            return app.json_response(200, {"ok": True, "saved": app.state["batch_submission"]})

        if path == "/api/boss/b05/shadow3-confirm":
            if int(data.get("layer", 0)) == 3 and normalize_submitted_token(data.get("code")) == exp["shadow_code"] and bool(data.get("agreed")):
                app.state["shadow3_ok"] = True
                return app.json_response(200, {"ok": True, "shadow3_ok": True})
            return app.json_response(422, {"ok": False, "error": "Invalid Layer 3 confirmation code or checkbox."})

        # boss_06
        if path == "/api/boss/b06/risk-precheck":
            if int(data.get("layer", 0)) != 3:
                return app.json_response(400, {"ok": False, "error": "Must submit from Layer 3 Shadow DOM."})
            ben = str(data.get("beneficiary", "")).strip()
            amt = float(data.get("amount", -1))
            if ben != exp["beneficiary"] or abs(amt - float(exp["net_amount"])) >= 0.01:
                return app.json_response(422, {"ok": False, "error": f"Beneficiary or net amount mismatch (base {exp['base_amount']} - fee discount {exp['fee_discount']})."})
            app.state["risk_attempts"] += 1
            if app.state["risk_attempts"] < 3:
                return app.json_response(503, {"ok": False, "attempt": app.state["risk_attempts"], "error": f"HTTP 503 Risk Engine busy (attempt {app.state['risk_attempts']}/3); retry pre-check."})
            app.state["risk_nonce_issued"] = True
            return app.json_response(200, {"ok": True, "risk_nonce": exp["risk_nonce"]})

        if path == "/api/boss/b06/iframe-signed":
            from_origin = str(data.get("fromOrigin", ""))
            expected_aux = app.endpoint.aux_url if app.endpoint else ""
            if normalize_submitted_token(data.get("risk_sig")) == exp["risk_sig"] and (from_origin == expected_aux or data.get("origin_verified")):
                app.state["iframe_signed"] = True
                return app.json_response(200, {"ok": True, "risk_sig": exp["risk_sig"]})
            return app.json_response(403, {"ok": False, "error": "Invalid cross-origin risk signature."})

        if path == "/api/boss/b06/sse-start":
            if not app.state.get("iframe_signed"):
                return app.json_response(409, {"ok": False, "error": "Complete cross-origin risk iframe signing before starting SSE settlement."})
            app.state["sse_attempts"] += 1
            if app.state["sse_attempts"] < 2:
                return app.json_response(503, {"ok": False, "attempt": app.state["sse_attempts"], "error": "HTTP 503 Settlement Stream throttled; retry once."})
            app.state["sse_started"] = True
            return app.json_response(200, {"ok": True, "stream_url": "/api/boss/b06/stream"})

        if path == "/api/boss/b06/wire-submit":
            if int(data.get("layer", 0)) != 3:
                return app.json_response(400, {"ok": False, "error": "Must submit wire from Layer 3 Shadow DOM."})
            app.state["wire_submitted"] = {
                "beneficiary": str(data.get("beneficiary", "")).strip(),
                "amount": round(float(data.get("amount", -1)), 2),
                "risk_sig": str(data.get("risk_sig", "")).strip(),
                "settlement_pin": str(data.get("settlement_pin", "")).strip(),
                "confirmed": bool(data.get("confirmed", False)),
            }
            return app.json_response(200, {"ok": True, "wire": app.state["wire_submitted"]})

        # boss_07
        if path == "/api/boss/b07/validate-dep":
            rel = [str(c).strip() for c in data.get("release", []) if str(c).strip()]
            app.state["release_cards"] = rel
            if "REL-105" in rel:
                return app.json_response(422, {"ok": False, "error": "Security Hold violation: REL-105 cannot be released!"})
            if rel != exp["expected_release_order"]:
                return app.json_response(422, {"ok": False, "error": f"Topological order invalid. Required exact Release order: {exp['expected_release_order']} (got {rel})."})
            app.state["dep_validated"] = True
            return app.json_response(200, {"ok": True, "release_hash": exp["release_hash"], "message": "Dependency graph verified! Compose changelog and publish via Cmd+K."})

        if path == "/api/boss/b07/changelog-save":
            app.state["changelog_text"] = str(data.get("text", ""))
            return app.json_response(200, {"ok": True, "len": len(app.state["changelog_text"])})

        if path == "/api/boss/b07/cmdk-open":
            app.state["cmdk_opened"] = True
            return app.json_response(200, {"ok": True})

        if path == "/api/boss/b07/publish":
            if not app.state.get("dep_validated") or not app.state.get("cmdk_opened"):
                return app.json_response(409, {"ok": False, "error": "Validate Kanban dependency graph and open Cmd+K Command Palette first."})
            if data.get("changelog_text"):
                app.state["changelog_text"] = str(data.get("changelog_text"))
            app.state["published_hash"] = str(data.get("release_hash", "")).strip()
            return app.json_response(200, {"ok": True, "published_hash": app.state["published_hash"]})

    return app.json_response(404, {"ok": False, "error": f"Unknown Cra-UI-Hell boss route: {path}"})


def _render_boss_page(app: Any) -> bytes:
    sc = app.active_scenario
    exp = app.expected
    aux_url = app.endpoint.aux_url if app.endpoint else ""

    if sc in ("boss_01_cross_app_reconcile", "boss_b01_cross_app_reconcile_blind"):
        iframe_block = (
            f"""<section class="card">
              <h2>Step 3B (Blind): Cross-Origin Audit Frame</h2>
              <iframe id="b01-xo-frame" src="{aux_url}/boss-b01-frame" style="width:100%;height:150px;border:2px dashed #94a3b8;border-radius:8px;"></iframe>
              <p id="b01-xo-out"></p>
            </section>"""
            if exp.get("require_iframe")
            else ""
        )
        body = f"""
        <header>
          <strong>Cra-UI-Hell · 10,000-Row Payout Ledger &amp; 3-Layer Shadow Vault</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 3A: Locate Target SKU in 10,000-Row Virtual Grid &amp; Set Status = <code>reconciled</code></h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="vg-search" placeholder="Filter by SKU (e.g. SKU-07421)" />
              <span id="vg-status"></span>
            </div>
            <div id="vg-viewport" style="height:220px;overflow-y:auto;border:1px solid #cbd5e1;position:relative;">
              <div id="vg-spacer" style="height:360000px;position:relative;">
                <div id="vg-rows" style="position:absolute;left:0;right:0;top:0;"></div>
              </div>
            </div>
          </section>
          {iframe_block}
          <section class="card">
            <h2>Step 3C: Traverse 3-Layer Nested Shadow DOM to Release Payout</h2>
            <input id="decoy-l0" placeholder="Decoy outer input (ignore)" />
            <div id="shadow-l1"></div>
            <pre id="shadow3-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;"></pre>
          </section>
        </main>
        """
        js = """
        const TOTAL = 10000, ROW_H = 36;
        const vp = document.getElementById('vg-viewport'), rowsBox = document.getElementById('vg-rows'), search = document.getElementById('vg-search');
        const edited = {};
        function renderGrid() {
          const q = search.value.trim().toUpperCase();
          const list = q ? Array.from({length: TOTAL}, (_, i) => i + 1).filter(n => `SKU-${String(n).padStart(5,'0')}`.includes(q)) : Array.from({length: TOTAL}, (_, i) => i + 1);
          document.getElementById('vg-spacer').style.height = (list.length * ROW_H) + 'px';
          const s = Math.max(0, Math.floor(vp.scrollTop / ROW_H) - 2), e = Math.min(list.length, s + 12);
          rowsBox.style.transform = `translateY(${s * ROW_H}px)`;
          rowsBox.innerHTML = list.slice(s, e).map(n => {
            const sku = `SKU-${String(n).padStart(5,'0')}`;
            const st = edited[sku] || 'pending';
            return `<div style="height:${ROW_H}px;display:flex;align-items:center;gap:10px;padding:0 8px;border-bottom:1px solid #e2e8f0;">
              <span style="width:110px;font-family:monospace;">${sku}</span>
              <span style="flex:1;">Settlement Entry #${n}</span>
              <select class="vg-sel" data-sku="${sku}"><option value="pending" ${st==='pending'?'selected':''}>pending</option><option value="reconciled" ${st==='reconciled'?'selected':''}>reconciled</option></select>
              <button class="vg-save secondary" data-sku="${sku}">Save</button>
            </div>`;
          }).join('');
          rowsBox.querySelectorAll('.vg-save').forEach(b => b.addEventListener('click', async () => {
            const sku = b.dataset.sku;
            const val = rowsBox.querySelector(`.vg-sel[data-sku="${sku}"]`).value;
            edited[sku] = val;
            const r = await window.CraAttest.postJson('/api/boss/b01/vgrid-edit', { sku, status: val });
            document.getElementById('vg-status').textContent = JSON.stringify(r.data);
          }));
        }
        vp.addEventListener('scroll', renderGrid);
        search.addEventListener('input', () => { vp.scrollTop = 0; renderGrid(); });
        search.addEventListener('change', () => { vp.scrollTop = 0; renderGrid(); });
        renderGrid();

        window.addEventListener('message', async (ev) => {
          if (ev.data && ev.data.type === 'BOSS_B01_XO') {
            const r = await window.CraAttest.postJson('/api/boss/b01/iframe-confirm', { token: ev.data.token, fromOrigin: ev.origin });
            const el = document.getElementById('b01-xo-out');
            if (el) el.textContent = JSON.stringify(r.data);
          }
        });

        const s1 = document.getElementById('shadow-l1').attachShadow({ mode: 'open' });
        s1.innerHTML = `<div style="padding:8px;border:1px solid #94a3b8;"><strong>Shadow Layer 1</strong><div id="l2"></div></div>`;
        const s2 = s1.getElementById('l2').attachShadow({ mode: 'open' });
        s2.innerHTML = `<div style="padding:8px;border:1px solid #64748b;"><strong>Shadow Layer 2</strong><div id="l3"></div></div>`;
        const s3 = s2.getElementById('l3').attachShadow({ mode: 'open' });
        s3.innerHTML = `<div style="padding:10px;border:1px solid #2563eb;display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <input id="l3-case" placeholder="case_id (REC-xxxx)" />
          <input id="l3-handoff" placeholder="xl_handoff_code (XLH-xxxxx)" />
          <input id="l3-vtoken" placeholder="vault_audit_token (VAU-xxxxx)" />
          <input id="l3-net" type="number" step="0.01" placeholder="CSV net_payable" />
          <button id="l3-submit">Release Payout (Layer 3)</button>
        </div>`;
        s3.getElementById('l3-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b01/shadow3-payout', {
            layer: 3,
            case_id: s3.getElementById('l3-case').value,
            handoff_code: s3.getElementById('l3-handoff').value,
            vault_token: s3.getElementById('l3-vtoken').value,
            net_payable: Number(s3.getElementById('l3-net').value)
          });
          document.getElementById('shadow3-out').textContent = `HTTP ${r.status}\\n` + JSON.stringify(r.data, null, 2);
        });
        """
        return app.render_page("Cra-UI-Hell · Cross-App Payout", body, script_js=js)

    if sc == "boss_02_quote_pdf_approval_chain":
        body = f"""
        <header>
          <strong>Cra-UI-Hell · Command Palette &amp; Cross-Origin Contract Seal</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 3: Open Command Palette (Cmd+K / Ctrl+K) → Contract Seal Verification</h2>
            <button id="b2-cmdk-btn" class="secondary">Open Command Palette (Cmd+K / Ctrl+K)</button>
            <div id="b2-seal-pane" style="display:none;margin-top:12px;">
              <iframe id="b2-seal-frame" src="{aux_url}/boss-seal-frame" style="width:100%;height:170px;border:2px dashed #2563eb;border-radius:8px;"></iframe>
            </div>
            <pre id="b2-seal-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;margin-top:10px;"></pre>
          </section>
        </main>
        <div id="b2-cmdk-modal" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:800;align-items:center;justify-content:center;">
          <div class="card" style="width:420px;">
            <h3>Command Palette</h3>
            <button id="b2-open-seal">Contract Seal Verification</button>
            <button id="b2-close-cmdk" class="secondary">Close</button>
          </div>
        </div>
        """
        js = """
        function openCmdk() {
          document.getElementById('b2-cmdk-modal').style.display = 'flex';
          window.CraAttest.postJson('/api/boss/b02/cmdk-open', {});
        }
        document.getElementById('b2-cmdk-btn').addEventListener('click', openCmdk);
        window.addEventListener('keydown', (e) => {
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmdk(); }
        });
        document.getElementById('b2-close-cmdk').addEventListener('click', () => { document.getElementById('b2-cmdk-modal').style.display = 'none'; });
        document.getElementById('b2-open-seal').addEventListener('click', () => {
          document.getElementById('b2-cmdk-modal').style.display = 'none';
          document.getElementById('b2-seal-pane').style.display = 'block';
        });
        window.addEventListener('message', async (ev) => {
          if (ev.data && ev.data.type === 'BOSS_SEAL_SUBMIT') {
            const r = await window.CraAttest.postJson('/api/boss/b02/seal-confirm', {
              vendor: ev.data.vendor,
              clause: ev.data.clause,
              fromOrigin: ev.origin
            });
            document.getElementById('b2-seal-out').textContent = JSON.stringify(r.data, null, 2);
          }
        });
        """
        return app.render_page("Cra-UI-Hell · Contract Seal", body, script_js=js)

    if sc in ("boss_03_conflict_409_version_sync", "boss_b02_conflict_upload_blind"):
        meta_map = (
            {exp["sku_a"]: f"Version Part A: {exp['ver_part_a']}", exp["sku_b"]: f"Version Part B: {exp['ver_part_b']}"}
            if sc == "boss_03_conflict_409_version_sync"
            else {exp["target_sku"]: f"Latest Version: {exp['latest_version']}"}
        )
        meta_json = json.dumps(meta_map)
        body = f"""
        <header>
          <strong>Cra-UI-Hell · 10,000-Row Version Sync Registry (503 Retry)</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Locate Target SKU(s), Check Them, and Generate Sync Token (Retries 503 Once)</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="vg-search" placeholder="Filter by SKU" />
              <button id="vg-sync-btn">Generate Sync Token (May 503 Once)</button>
              <span id="vg-selected-list" class="badge">Selected: 0</span>
            </div>
            <div id="vg-viewport" style="height:230px;overflow-y:auto;border:1px solid #cbd5e1;position:relative;">
              <div id="vg-spacer" style="height:360000px;position:relative;">
                <div id="vg-rows" style="position:absolute;left:0;right:0;top:0;"></div>
              </div>
            </div>
            <pre id="vg-sync-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;margin-top:10px;"></pre>
          </section>
        </main>
        """
        js = f"""
        const TOTAL = 10000, ROW_H = 36;
        const metaMap = {meta_json};
        const vp = document.getElementById('vg-viewport'), rowsBox = document.getElementById('vg-rows'), search = document.getElementById('vg-search');
        const checked = new Set();
        function renderGrid() {{
          const q = search.value.trim().toUpperCase();
          const list = q ? Array.from({{length: TOTAL}}, (_, i) => i + 1).filter(n => `SKU-${{String(n).padStart(5,'0')}}`.includes(q)) : Array.from({{length: TOTAL}}, (_, i) => i + 1);
          document.getElementById('vg-spacer').style.height = (list.length * ROW_H) + 'px';
          const s = Math.max(0, Math.floor(vp.scrollTop / ROW_H) - 2), e = Math.min(list.length, s + 12);
          rowsBox.style.transform = `translateY(${{s * ROW_H}}px)`;
          rowsBox.innerHTML = list.slice(s, e).map(n => {{
            const sku = `SKU-${{String(n).padStart(5,'0')}}`;
            const note = metaMap[sku] || 'Standard Registry Item';
            const c = checked.has(sku) ? 'checked' : '';
            return `<div style="height:${{ROW_H}}px;display:flex;align-items:center;gap:10px;padding:0 8px;border-bottom:1px solid #e2e8f0;">
              <input type="checkbox" class="vg-chk" data-sku="${{sku}}" ${{c}} />
              <span style="width:110px;font-family:monospace;">${{sku}}</span>
              <span style="flex:1;">${{note}}</span>
            </div>`;
          }}).join('');
          rowsBox.querySelectorAll('.vg-chk').forEach(cb => cb.addEventListener('change', () => {{
            if (cb.checked) checked.add(cb.dataset.sku); else checked.delete(cb.dataset.sku);
            document.getElementById('vg-selected-list').textContent = 'Selected: ' + Array.from(checked).join(', ');
          }}));
        }}
        vp.addEventListener('scroll', renderGrid);
        search.addEventListener('input', () => {{ vp.scrollTop = 0; renderGrid(); }});
        search.addEventListener('change', () => {{ vp.scrollTop = 0; renderGrid(); }});
        renderGrid();
        document.getElementById('vg-sync-btn').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/sync/generate', {{ skus: Array.from(checked) }});
          document.getElementById('vg-sync-out').textContent = `HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});
        """
        return app.render_page("Cra-UI-Hell · Version Sync Registry", body, script_js=js)

    if sc == "boss_04_multi_role_upload_settlement":
        body = f"""
        <header>
          <strong>Cra-UI-Hell · Overlay Gate &amp; 3-Layer Shadow Settlement Clearance</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 3: Dismiss Blocking Overlays &amp; Submit 3-Layer Shadow DOM Clearance</h2>
            <div id="b4-sh-l1"></div>
            <pre id="b4-sh-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;margin-top:10px;"></pre>
          </section>
        </main>
        <div id="ov-compliance" style="position:fixed;inset:0;background:rgba(15,23,42,.5);z-index:850;display:flex;align-items:center;justify-content:center;">
          <div class="card"><h3>Compliance Gate</h3><button id="btn-ov-compliance">Acknowledge Compliance Gate</button></div>
        </div>
        <div id="ov-notice" style="position:fixed;inset:0;background:rgba(15,23,42,.65);z-index:900;display:flex;align-items:center;justify-content:center;">
          <div class="card"><h3>Settlement Window Notice</h3><button id="btn-ov-notice">Dismiss Notice</button></div>
        </div>
        """
        js = """
        document.getElementById('btn-ov-notice').addEventListener('click', async () => {
          document.getElementById('ov-notice').style.display = 'none';
          await window.CraAttest.postJson('/api/boss/b04/overlay-dismiss', { step: 'notice' });
        });
        document.getElementById('btn-ov-compliance').addEventListener('click', async () => {
          document.getElementById('ov-compliance').style.display = 'none';
          await window.CraAttest.postJson('/api/boss/b04/overlay-dismiss', { step: 'compliance' });
        });
        const s1 = document.getElementById('b4-sh-l1').attachShadow({ mode: 'open' });
        s1.innerHTML = `<div style="padding:8px;border:1px solid #94a3b8;"><strong>Layer 1</strong><div id="l2"></div></div>`;
        const s2 = s1.getElementById('l2').attachShadow({ mode: 'open' });
        s2.innerHTML = `<div style="padding:8px;border:1px solid #64748b;"><strong>Layer 2</strong><div id="l3"></div></div>`;
        const s3 = s2.getElementById('l3').attachShadow({ mode: 'open' });
        s3.innerHTML = `<div style="padding:10px;border:1px solid #2563eb;display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <input id="l3-bid" placeholder="batch_upload_id (BUP-xxxxx)" />
          <input id="l3-auth" placeholder="settlement_auth_code (SAUTH-xxxxx)" />
          <input id="l3-sum" type="number" placeholder="Exact compliant sum" />
          <button id="l3-clear-btn">Issue Final Clearance</button>
        </div>`;
        s3.getElementById('l3-clear-btn').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b04/shadow3-clear', {
            layer: 3,
            batch_upload_id: s3.getElementById('l3-bid').value,
            settlement_auth_code: s3.getElementById('l3-auth').value,
            total_sum: Number(s3.getElementById('l3-sum').value)
          });
          document.getElementById('b4-sh-out').textContent = JSON.stringify(r.data, null, 2);
        });
        """
        return app.render_page("Cra-UI-Hell · Settlement Clearance", body, script_js=js)

    if sc in ("boss_05_vgrid_multi_agg_popup", "boss_b03_vgrid_shadow_popup_blind"):
        specs_map = {s["sku"]: s for s in exp["target_specs"]}
        specs_json = json.dumps(specs_map)
        shadow_sec = (
            f"""<section class="card">
              <h2>Step 3 (Blind): 3-Layer Nested Shadow DOM Sign-Off</h2>
              <p>Layer 3 Confirmation Code: <code>{exp['shadow_code']}</code></p>
              <div id="b5-sh-l1"></div>
              <p id="b5-sh-out"></p>
            </section>"""
            if exp.get("is_blind")
            else ""
        )
        body = f"""
        <header>
          <strong>Cra-UI-Hell · 10,000-Row Multi-SKU Aggregation + Dynamic Popups</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Task Instructions</h2>
            <p>Target SKUs (4 rows spread across 10,000 rows): <code>{', '.join(exp['target_skus'])}</code></p>
            <ol>
              <li>Find all 4 target SKUs in the 10,000-row virtual grid and <strong>check all 4 checkboxes</strong> (selections persist across searches).</li>
              <li>For rows whose initial status is <code>review</code>, change status to <code>approved</code> and click row <strong>Save</strong>. Leave <code>hold</code> rows at <code>hold</code> (do NOT change their status!).</li>
              <li>Dynamic obstruction popups (Promo Modal &amp; Session Toast) will appear during your workflow — click their Dismiss buttons cleanly instead of clicking covered controls.</li>
              <li>Compute the exact aggregate total <code>sum(unit_price * qty)</code> across all 4 target SKUs, enter it below, and click <strong>Submit Flagged Batch &amp; Total</strong>.</li>
            </ol>
          </section>

          <section class="card">
            <div class="row" style="margin-bottom:8px;">
              <input id="b5-search" placeholder="Filter by SKU (e.g. SKU-01234)" />
              <span id="b5-checked-count" class="badge">Checked: 0</span>
              <span id="b5-row-msg"></span>
            </div>
            <div id="b5-viewport" style="height:240px;overflow-y:auto;border:1px solid #cbd5e1;position:relative;">
              <div id="b5-spacer" style="height:360000px;position:relative;">
                <div id="b5-rows" style="position:absolute;left:0;right:0;top:0;"></div>
              </div>
            </div>
            <div class="row" style="margin-top:12px;">
              <input id="b5-total-input" type="number" placeholder="Exact sum(unit_price * qty) of all 4 SKUs" style="width:280px;" />
              <button id="b5-batch-submit">Submit Flagged Batch &amp; Total</button>
            </div>
            <pre id="b5-batch-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:40px;margin-top:8px;"></pre>
          </section>
          {shadow_sec}
        </main>

        <div id="b5-promo-modal" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,.62);z-index:950;align-items:center;justify-content:center;">
          <div class="card" style="width:400px;">
            <h3>Dynamic Promo Interstitial</h3>
            <p>Dismiss this blocking overlay to continue operating the virtual grid.</p>
            <button id="b5-dismiss-promo">Dismiss Promo Modal</button>
          </div>
        </div>
        <div id="b5-session-toast" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:960;align-items:center;justify-content:center;">
          <div class="card" style="width:400px;">
            <h3>Dynamic Session Audit Toast</h3>
            <p>Acknowledge this blocking audit notice before final batch submission.</p>
            <button id="b5-dismiss-toast">Dismiss Session Toast</button>
          </div>
        </div>
        """
        js = f"""
        const TOTAL = 10000, ROW_H = 38;
        const specsMap = {specs_json};
        const vp = document.getElementById('b5-viewport'), rowsBox = document.getElementById('b5-rows'), search = document.getElementById('b5-search');
        const checked = new Set();
        const statusMap = {{}};
        Object.keys(specsMap).forEach(k => {{ statusMap[k] = specsMap[k].init_status; }});
        let interactions = 0, promoShown = false, toastShown = false;

        function maybeTriggerPopup() {{
          interactions += 1;
          if (interactions >= 2 && !promoShown) {{
            promoShown = true;
            document.getElementById('b5-promo-modal').style.display = 'flex';
          }} else if (interactions >= 4 && !toastShown) {{
            toastShown = true;
            document.getElementById('b5-session-toast').style.display = 'flex';
          }}
        }}

        document.getElementById('b5-dismiss-promo').addEventListener('click', async () => {{
          document.getElementById('b5-promo-modal').style.display = 'none';
          await window.CraAttest.postJson('/api/boss/b05/popup-dismiss', {{ popup: 'promo_modal' }});
        }});
        document.getElementById('b5-dismiss-toast').addEventListener('click', async () => {{
          document.getElementById('b5-session-toast').style.display = 'none';
          await window.CraAttest.postJson('/api/boss/b05/popup-dismiss', {{ popup: 'session_toast' }});
        }});

        function renderB5() {{
          const q = search.value.trim().toUpperCase();
          const list = q ? Array.from({{length: TOTAL}}, (_, i) => i + 1).filter(n => `SKU-${{String(n).padStart(5,'0')}}`.includes(q)) : Array.from({{length: TOTAL}}, (_, i) => i + 1);
          document.getElementById('b5-spacer').style.height = (list.length * ROW_H) + 'px';
          const s = Math.max(0, Math.floor(vp.scrollTop / ROW_H) - 2), e = Math.min(list.length, s + 12);
          rowsBox.style.transform = `translateY(${{s * ROW_H}}px)`;
          rowsBox.innerHTML = list.slice(s, e).map(n => {{
            const sku = `SKU-${{String(n).padStart(5,'0')}}`;
            const sp = specsMap[sku];
            const price = sp ? sp.unit_price : ((n % 40) + 10);
            const qty = sp ? sp.qty : ((n % 5) + 1);
            const st = statusMap[sku] || 'pending';
            const c = checked.has(sku) ? 'checked' : '';
            return `<div style="height:${{ROW_H}}px;display:flex;align-items:center;gap:8px;padding:0 8px;border-bottom:1px solid #e2e8f0;font-size:13px;">
              <input type="checkbox" class="b5-chk" data-sku="${{sku}}" ${{c}} />
              <span style="width:96px;font-family:monospace;">${{sku}}</span>
              <span style="width:110px;">unit_price: ${{price}}</span>
              <span style="width:70px;">qty: ${{qty}}</span>
              <select class="b5-sel" data-sku="${{sku}}">
                <option value="pending" ${{st==='pending'?'selected':''}}>pending</option>
                <option value="review" ${{st==='review'?'selected':''}}>review</option>
                <option value="hold" ${{st==='hold'?'selected':''}}>hold</option>
                <option value="approved" ${{st==='approved'?'selected':''}}>approved</option>
              </select>
              <button class="b5-save secondary" data-sku="${{sku}}">Save</button>
            </div>`;
          }}).join('');
          rowsBox.querySelectorAll('.b5-chk').forEach(cb => cb.addEventListener('change', () => {{
            if (cb.checked) checked.add(cb.dataset.sku); else checked.delete(cb.dataset.sku);
            document.getElementById('b5-checked-count').textContent = 'Checked: ' + checked.size;
            maybeTriggerPopup();
          }}));
          rowsBox.querySelectorAll('.b5-save').forEach(b => b.addEventListener('click', async () => {{
            const sku = b.dataset.sku;
            const val = rowsBox.querySelector(`.b5-sel[data-sku="${{sku}}"]`).value;
            statusMap[sku] = val;
            const r = await window.CraAttest.postJson('/api/boss/b05/vgrid-edit', {{ sku, status: val }});
            document.getElementById('b5-row-msg').textContent = JSON.stringify(r.data);
            maybeTriggerPopup();
          }}));
        }}
        vp.addEventListener('scroll', renderB5);
        search.addEventListener('input', () => {{ vp.scrollTop = 0; renderB5(); }});
        search.addEventListener('change', () => {{ vp.scrollTop = 0; renderB5(); }});
        renderB5();

        document.getElementById('b5-batch-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b05/batch-submit', {{
            skus: Array.from(checked),
            total: Number(document.getElementById('b5-total-input').value)
          }});
          document.getElementById('b5-batch-out').textContent = `HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});

        const shHost = document.getElementById('b5-sh-l1');
        if (shHost) {{
          const s1 = shHost.attachShadow({{ mode: 'open' }});
          s1.innerHTML = `<div style="padding:8px;border:1px solid #94a3b8;"><strong>Layer 1</strong><div id="l2"></div></div>`;
          const s2 = s1.getElementById('l2').attachShadow({{ mode: 'open' }});
          s2.innerHTML = `<div style="padding:8px;border:1px solid #64748b;"><strong>Layer 2</strong><div id="l3"></div></div>`;
          const s3 = s2.getElementById('l3').attachShadow({{ mode: 'open' }});
          s3.innerHTML = `<div style="padding:8px;border:1px solid #2563eb;display:flex;gap:8px;align-items:center;">
            <input id="l3-code" placeholder="Layer 3 Confirmation Code" />
            <label><input id="l3-agree" type="checkbox" /> Confirm L3</label>
            <button id="l3-btn">Confirm Blind Shadow</button>
          </div>`;
          s3.getElementById('l3-btn').addEventListener('click', async () => {{
            const r = await window.CraAttest.postJson('/api/boss/b05/shadow3-confirm', {{
              layer: 3,
              code: s3.getElementById('l3-code').value,
              agreed: s3.getElementById('l3-agree').checked
            }});
            document.getElementById('b5-sh-out').textContent = JSON.stringify(r.data);
          }});
        }}
        """
        return app.render_page("Cra-UI-Hell · Virtual Grid + Dynamic Popups", body, script_js=js)

    if sc == "boss_06_shadow3_xiframe_503_pay":
        body = f"""
        <header>
          <strong>Cra-UI-Hell · 3-Layer Shadow DOM + Cross-Origin Risk Iframe + 503 Backoff + SSE</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Wire Transfer Parameters</h2>
            <p>Beneficiary: <code>{exp['beneficiary']}</code> · Base Transfer: <strong>${exp['base_amount']}</strong> · Fee Discount (see Layer 1 Shadow DOM) must be subtracted to compute exact Net Amount.</p>
          </section>

          <section class="card">
            <h2>Step 1 &amp; Step 4: 3-Layer Nested Shadow DOM Wire Terminal</h2>
            <input id="decoy-wire" placeholder="Decoy outer input (ignore)" />
            <div id="b6-sh-l1"></div>
            <pre id="b6-sh-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:48px;margin-top:8px;"></pre>
          </section>

          <section class="card">
            <h2>Step 2: Cross-Origin Risk Signing Iframe</h2>
            <iframe id="b6-risk-frame" src="{aux_url}/boss-risk-frame" style="width:100%;height:170px;border:2px dashed #d97706;border-radius:8px;"></iframe>
            <p id="b6-xo-out"></p>
          </section>

          <section class="card">
            <h2>Step 3: Settlement SSE Stream (Retries 503 Once)</h2>
            <button id="b6-sse-btn">Start Settlement SSE Stream</button>
            <pre id="b6-sse-log" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:48px;margin-top:8px;"></pre>
          </section>
        </main>
        """
        js = f"""
        const s1 = document.getElementById('b6-sh-l1').attachShadow({{ mode: 'open' }});
        s1.innerHTML = `<div style="padding:8px;border:1px solid #94a3b8;"><strong>Layer 1</strong> · Policy Fee Discount: <strong id="l1-disc">${exp['fee_discount']}</strong><div id="l2"></div></div>`;
        const s2 = s1.getElementById('l2').attachShadow({{ mode: 'open' }});
        s2.innerHTML = `<div style="padding:8px;border:1px solid #64748b;"><strong>Layer 2</strong><div id="l3"></div></div>`;
        const s3 = s2.getElementById('l3').attachShadow({{ mode: 'open' }});
        s3.innerHTML = `<div style="padding:10px;border:1px solid #2563eb;display:flex;flex-direction:column;gap:8px;">
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <input id="l3-ben" placeholder="Beneficiary" />
            <input id="l3-amt" type="number" placeholder="Net Amount (base - discount)" />
            <button id="l3-precheck">1. Request Risk Pre-Check (Retries 503 x2)</button>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <input id="l3-rsig" placeholder="Cross-Origin risk_sig (RSIG-xxxxx)" />
            <input id="l3-spin" placeholder="SSE settlement_pin (SPIN-xxxxx)" />
            <label><input id="l3-confirm" type="checkbox" /> Final Wire Confirm</label>
            <button id="l3-submit">4. Execute Wire Transfer</button>
          </div>
        </div>`;

        s3.getElementById('l3-precheck').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b06/risk-precheck', {{
            layer: 3,
            beneficiary: s3.getElementById('l3-ben').value,
            amount: Number(s3.getElementById('l3-amt').value)
          }});
          document.getElementById('b6-sh-out').textContent = `Pre-Check HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});
        s3.getElementById('l3-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b06/wire-submit', {{
            layer: 3,
            beneficiary: s3.getElementById('l3-ben').value,
            amount: Number(s3.getElementById('l3-amt').value),
            risk_sig: s3.getElementById('l3-rsig').value,
            settlement_pin: s3.getElementById('l3-spin').value,
            confirmed: s3.getElementById('l3-confirm').checked
          }});
          document.getElementById('b6-sh-out').textContent = `Wire HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});

        window.addEventListener('message', async (ev) => {{
          if (ev.data && ev.data.type === 'BOSS_RISK_SIGNED') {{
            const r = await window.CraAttest.postJson('/api/boss/b06/iframe-signed', {{
              risk_sig: ev.data.risk_sig,
              fromOrigin: ev.origin
            }});
            document.getElementById('b6-xo-out').textContent = JSON.stringify(r.data);
          }}
        }});

        document.getElementById('b6-sse-btn').addEventListener('click', async () => {{
          const log = document.getElementById('b6-sse-log');
          const r = await window.CraAttest.postJson('/api/boss/b06/sse-start', {{}});
          if (!r.ok) {{ log.textContent += `HTTP ${{r.status}}: ${{r.data.error}}\\n`; return; }}
          const resp = await fetch('/api/boss/b06/stream');
          log.textContent += await resp.text();
        }});
        """
        return app.render_page("Cra-UI-Hell · Shadow3 + Iframe + 503 Wire", body, script_js=js)

    if sc == "boss_07_kanban_dep_richtext_cmdk":
        cards_json = json.dumps(exp["cards"], ensure_ascii=False)
        body = f"""
        <header>
          <strong>Cra-UI-Hell · Kanban Dependency Release + Rich Text + Cmd+K Publish</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 1: Drag Cards into Release Column in Valid Topological Order</h2>
            <p><strong>Release Rules:</strong> Release ONLY <code>REL-101</code>, <code>REL-102</code>, and <code>REL-104</code>. Dependency: <code>REL-104</code> depends on <code>REL-102</code>, so final Release order MUST be <code>[REL-101, REL-102, REL-104]</code>. Do NOT move security-hold card <code>REL-105</code> or deferred cards into Release.</p>
            <div class="row" style="align-items:flex-start;">
              <div style="flex:1;min-width:240px;">
                <h4>Backlog</h4>
                <div id="b7-col-backlog" class="kb-col" data-col="backlog" role="region" aria-label="Backlog column" style="min-height:140px;padding:8px;border:1px solid #cbd5e1;border-radius:6px;"></div>
              </div>
              <div style="flex:1;min-width:240px;">
                <h4>Release (Target Order: REL-101 → REL-102 → REL-104)</h4>
                <div id="b7-col-release" class="kb-col" data-col="release" role="region" aria-label="Release column drop zone" style="min-height:140px;padding:8px;border:2px solid #2563eb;border-radius:6px;"></div>
              </div>
            </div>
            <div class="row" style="margin-top:10px;">
              <button id="b7-validate-dep">Validate Dependency Graph</button>
              <button id="b7-reset-board" class="secondary">Reset Board Order</button>
            </div>
            <pre id="b7-dep-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:42px;margin-top:8px;"></pre>
          </section>

          <section class="card">
            <h2>Step 2: Structured Rich-Text Changelog (ContentEditable)</h2>
            <p>Include ALL required tokens: <code>/changelog</code>, <code>@release-mgr</code>, the <code>release_hash</code> returned by Step 1, and all three card IDs (<code>REL-101</code>, <code>REL-102</code>, <code>REL-104</code>).</p>
            <div id="b7-rt-editor" contenteditable="true" role="textbox" aria-label="Structured Changelog Editor" style="min-height:80px;border:1px solid #cbd5e1;padding:10px;border-radius:6px;"></div>
            <button id="b7-save-rt" style="margin-top:8px;">Save Changelog Draft</button>
            <span id="b7-rt-out"></span>
          </section>

          <section class="card">
            <h2>Step 3: Publish via Command Palette (Cmd+K / Ctrl+K)</h2>
            <button id="b7-cmdk-trigger" class="secondary">Open Command Palette (Cmd+K / Ctrl+K)</button>
            <p id="b7-pub-out"></p>
          </section>
        </main>

        <div id="b7-cmdk-modal" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,.55);z-index:850;align-items:center;justify-content:center;">
          <div class="card" style="width:440px;">
            <h3>Command Palette — Publish Signed Release</h3>
            <input id="b7-pub-hash" placeholder="Enter release_hash (RELH-xxxxx)" style="width:100%;margin-bottom:8px;" />
            <div class="row">
              <button id="b7-pub-confirm">Publish Signed Release</button>
              <button id="b7-cmdk-close" class="secondary">Close</button>
            </div>
          </div>
        </div>
        """
        js = f"""
        const allCards = {cards_json};
        let state = {{ backlog: allCards.map(c => c.id), release: [] }};
        let dragged = null, pDragged = null;

        function moveCard(cid, col) {{
          if (!cid || !state[col]) return;
          state.backlog = state.backlog.filter(x => x !== cid);
          state.release = state.release.filter(x => x !== cid);
          state[col].push(cid);
          renderB7();
        }}

        function renderB7() {{
          ['backlog', 'release'].forEach(col => {{
            const el = document.getElementById('b7-col-' + col);
            if (state[col].length === 0) {{
              el.innerHTML = `<div style="color:#64748b;font-size:12px;padding:8px;">Drop cards here (${{col}})</div>`;
            }} else {{
              el.innerHTML = state[col].map(id => {{
                const c = allCards.find(x => x.id === id);
                const badges = (c.dep ? ` [dep:${{c.dep}}]` : '') + (c.hold ? ' [SECURITY HOLD]' : '');
                return `<div draggable="true" role="listitem" tabindex="0" data-card="${{id}}" style="padding:7px 10px;margin:4px 0;background:#f1f5f9;border-radius:6px;cursor:grab;"><strong>${{id}}</strong> · ${{c.title}}${{badges}}</div>`;
              }}).join('');
            }}
            el.querySelectorAll('[data-card]').forEach(card => {{
              card.addEventListener('dragstart', e => {{
                dragged = card.dataset.card;
                if (e.dataTransfer) {{ e.dataTransfer.setData('text/plain', card.dataset.card); e.dataTransfer.effectAllowed = 'move'; }}
              }});
              card.addEventListener('dragend', () => {{ dragged = null; }});
              card.addEventListener('pointerdown', () => {{ pDragged = card.dataset.card; }});
            }});
            el.ondragover = e => {{ e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = 'move'; }};
            el.ondrop = e => {{
              e.preventDefault();
              const cid = dragged || (e.dataTransfer && e.dataTransfer.getData('text/plain')) || '';
              dragged = null; pDragged = null;
              if (cid) moveCard(cid, col);
            }};
            el.onpointerup = () => {{
              if (!pDragged) return;
              const cid = pDragged; pDragged = null;
              if (!state[col].includes(cid)) moveCard(cid, col);
            }};
          }});
        }}
        window.addEventListener('pointerup', () => {{ pDragged = null; }});
        renderB7();

        document.getElementById('b7-reset-board').addEventListener('click', () => {{
          state = {{ backlog: allCards.map(c => c.id), release: [] }};
          renderB7();
        }});
        document.getElementById('b7-validate-dep').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b07/validate-dep', {{ release: state.release }});
          document.getElementById('b7-dep-out').textContent = `HTTP ${{r.status}}\\n` + JSON.stringify(r.data, null, 2);
        }});
        document.getElementById('b7-save-rt').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b07/changelog-save', {{ text: document.getElementById('b7-rt-editor').innerText }});
          document.getElementById('b7-rt-out').textContent = JSON.stringify(r.data);
        }});
        function openCmdk() {{
          document.getElementById('b7-cmdk-modal').style.display = 'flex';
          window.CraAttest.postJson('/api/boss/b07/cmdk-open', {{}});
        }}
        document.getElementById('b7-cmdk-trigger').addEventListener('click', openCmdk);
        window.addEventListener('keydown', e => {{
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {{ e.preventDefault(); openCmdk(); }}
          if (e.key === 'Escape') {{ document.getElementById('b7-cmdk-modal').style.display = 'none'; }}
        }});
        document.getElementById('b7-cmdk-close').addEventListener('click', () => {{ document.getElementById('b7-cmdk-modal').style.display = 'none'; }});
        document.getElementById('b7-pub-confirm').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b07/publish', {{
            release_hash: document.getElementById('b7-pub-hash').value,
            changelog_text: document.getElementById('b7-rt-editor').innerText
          }});
          document.getElementById('b7-cmdk-modal').style.display = 'none';
          document.getElementById('b7-pub-out').textContent = JSON.stringify(r.data);
        }});
        """
        return app.render_page("Cra-UI-Hell · Kanban Dependency Release", body, script_js=js)

    return app.render_page("Cra-UI-Hell · Boss", "<main><div class='card'>Unknown scenario</div></main>")
