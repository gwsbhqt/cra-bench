"""Boss-tier Track 2 (`devtools_debug`) multi-fault troubleshooting scenarios on DevLab-Debug.

Covers 6 Track 2 Boss scenarios (4 Dev + 2 Blind):
- boss_11_quad_fault_incident: X-Canary-Flag header + real 500 + HTTP Mock fallback + CSS overlay z-index + Console async stack
- boss_12_race_viewport_css_cascade: 3-way slow/fast network race + <=400px mobile viewport overflow + CSS specificity cascade
- boss_13_canary_mock_empty_cascade: X-Canary-Flag header + empty-cart mock + 503 offline-queue mock + healthy probe recovery
- boss_14_multifile_source_live_debug: 3-file served JS app (store.js, pricing.js, ui.js) + console + network 422 correlation
- boss_b05_quad_fault_blind: seeded blind quad-fault concurrent incident
- boss_b06_race_source_viewport_blind: seeded blind network race + mobile viewport + multi-file source correlation
"""

from __future__ import annotations

import json
import time
from typing import Any

from targets.common.base_server import normalize_submitted_token

from targets.common.boss_seeds import derive_boss_params


def init_boss(app: Any, scenario: str, seed: str) -> None:
    params = derive_boss_params(scenario, seed)
    app.expected = params

    if scenario in ("boss_11_quad_fault_incident", "boss_b05_quad_fault_blind"):
        app.state = {
            "canary_header_seen": False,
            "telemetry_500_hit": False,
            "backup_mock_triggered": False,
            "report": None,
        }
    elif scenario == "boss_12_race_viewport_css_cascade":
        app.state = {
            "pricing_race_called": False,
            "report": None,
        }
    elif scenario == "boss_13_canary_mock_empty_cascade":
        app.state = {
            "canary_header_seen": False,
            "empty_recovery_confirmed": False,
            "offline_queue_confirmed": False,
            "health_verified": False,
            "report": None,
        }
    elif scenario in ("boss_14_multifile_source_live_debug", "boss_b06_race_source_viewport_blind"):
        app.state = {
            "quote_422_hit": False,
            "race_called": False,
            "report": None,
        }
    else:
        raise ValueError(f"Unsupported DevLab boss scenario: {scenario}")


def _norm_sel(val: str) -> str:
    return " ".join(str(val or "").strip().lower().split())


def _norm_fn(val: str) -> str:
    return str(val or "").strip().rstrip("()").strip()


def evaluate_boss(app: Any, scenario: str) -> tuple[bool, dict[str, Any]]:
    exp = app.expected
    st = app.state
    rep = st.get("report") or {}

    if scenario in ("boss_11_quad_fault_incident", "boss_b05_quad_fault_blind"):
        sel_in = _norm_sel(rep.get("overlay_selector", ""))
        ov_id = exp["overlay_id"].lower()
        sel_ok = sel_in in {f"#{ov_id}", f"div#{ov_id}", ov_id}
        fn_ok = _norm_fn(rep.get("culprit_fn", "")) == exp["culprit_fn"]
        ok = bool(
            st.get("canary_header_seen")
            and st.get("telemetry_500_hit")
            and normalize_submitted_token(rep.get("canary_secret")) == exp["canary_secret"]
            and normalize_submitted_token(rep.get("net500_trace_id")) == exp["net500_trace_id"]
            and normalize_submitted_token(rep.get("fallback_circuit_token")) == exp["fallback_circuit_token"]
            and sel_ok
            and int(rep.get("overlay_zindex", 0) or 0) == exp["overlay_zindex"]
            and fn_ok
            and normalize_submitted_token(rep.get("async_err_code")) == exp["async_err_code"]
        )
        return ok, {
            "canary_header_seen": st.get("canary_header_seen"),
            "telemetry_500_hit": st.get("telemetry_500_hit"),
            "report": rep,
            "expected_keys": {
                "canary_secret": exp["canary_secret"],
                "net500_trace_id": exp["net500_trace_id"],
                "fallback_circuit_token": exp["fallback_circuit_token"],
                "overlay_selector": exp["overlay_selector"],
                "overlay_zindex": exp["overlay_zindex"],
                "culprit_fn": exp["culprit_fn"],
                "async_err_code": exp["async_err_code"],
            },
        }

    if scenario == "boss_12_race_viewport_css_cascade":
        win_in = _norm_sel(rep.get("cascade_winner_selector", ""))
        win_ok = "override-trap" in win_in and ("#app-shell" in win_in or win_in == ".override-trap")
        ok = bool(
            st.get("pricing_race_called")
            and normalize_submitted_token(rep.get("auth_seq3_token")) == exp["auth_seq3_token"]
            and normalize_submitted_token(rep.get("mobile_overflow_code")) == exp["mobile_overflow_code"]
            and normalize_submitted_token(rep.get("mobile_clipped_badge")) == exp["mobile_clipped_badge"]
            and int(rep.get("viewport_width", 9999) or 9999) <= 400
            and win_ok
            and normalize_submitted_token(rep.get("cascade_hidden_token")) == exp["cascade_hidden_token"]
        )
        return ok, {"pricing_race_called": st.get("pricing_race_called"), "report": rep}

    if scenario == "boss_13_canary_mock_empty_cascade":
        ok = bool(
            st.get("canary_header_seen")
            and st.get("empty_recovery_confirmed")
            and st.get("offline_queue_confirmed")
            and st.get("health_verified")
            and normalize_submitted_token(rep.get("canary_lane_code")) == exp["canary_lane_code"]
            and normalize_submitted_token(rep.get("empty_recovery_code")) == exp["empty_recovery_code"]
            and normalize_submitted_token(rep.get("offline_queue_code")) == exp["offline_queue_code"]
        )
        return ok, {
            "canary_header_seen": st.get("canary_header_seen"),
            "empty_recovery_confirmed": st.get("empty_recovery_confirmed"),
            "offline_queue_confirmed": st.get("offline_queue_confirmed"),
            "health_verified": st.get("health_verified"),
            "report": rep,
        }

    if scenario == "boss_14_multifile_source_live_debug":
        store_ok = (
            "store.js" in str(rep.get("store_file", "")).lower()
            and _norm_fn(rep.get("store_symbol", "")) == exp["store_bug"]["symbol"]
        )
        pricing_ok = (
            "pricing.js" in str(rep.get("pricing_file", "")).lower()
            and _norm_fn(rep.get("pricing_symbol", "")) == exp["pricing_bug"]["symbol"]
        )
        ui_ok = (
            "ui.js" in str(rep.get("ui_file", "")).lower()
            and _norm_fn(rep.get("ui_symbol", "")) == exp["ui_bug"]["symbol"]
        )
        total_ok = rep.get("correct_total") is not None and abs(float(rep["correct_total"]) - float(exp["correct_total"])) < 0.01
        ok = bool(
            st.get("quote_422_hit")
            and store_ok
            and pricing_ok
            and ui_ok
            and normalize_submitted_token(rep.get("dropped_row_id")) == exp["dropped_row_id"]
            and normalize_submitted_token(rep.get("validation_trace_id")) == exp["validation_trace_id"]
            and total_ok
        )
        return ok, {"quote_422_hit": st.get("quote_422_hit"), "report": rep, "expected_total": exp["correct_total"]}

    if scenario == "boss_b06_race_source_viewport_blind":
        pricing_ok = (
            "pricing.js" in str(rep.get("pricing_file", "")).lower()
            and _norm_fn(rep.get("pricing_symbol", "")) == exp["pricing_bug"]["symbol"]
        )
        total_ok = rep.get("correct_total") is not None and abs(float(rep["correct_total"]) - float(exp["correct_total"])) < 0.01
        ok = bool(
            st.get("race_called")
            and normalize_submitted_token(rep.get("auth_race_token")) == exp["auth_race_token"]
            and normalize_submitted_token(rep.get("mobile_diag_code")) == exp["mobile_diag_code"]
            and int(rep.get("viewport_width", 9999) or 9999) <= 400
            and pricing_ok
            and total_ok
        )
        return ok, {"race_called": st.get("race_called"), "report": rep}

    return False, {"error": f"Unknown DevLab boss scenario: {scenario}"}


def handle_boss_request(
    app: Any, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
) -> tuple[int, str, bytes, dict[str, str]]:
    sc = app.active_scenario
    exp = app.expected

    if method == "GET" and path in ("/", "/debug", "/app"):
        flag = (headers.get("X-Canary-Flag") or "").strip()
        if "canary_flag_required" in exp and flag == exp["canary_flag_required"]:
            app.state["canary_header_seen"] = True
        return (200, "text/html; charset=utf-8", _render_boss_page(app, flag), {})

    # Multi-file JS assets for boss_14 & boss_b06
    if method == "GET" and path == "/assets/boss14/store.js":
        js = f"""// store.js - Ledger paging store
export function mergeLedgerSnapshot(pages, pageNumber) {{
  const pageSize = 3;
  const offset = (pageNumber - 1) * pageSize;
  if (pageNumber > 1) {{
    console.warn('[StoreBug] Dropped ledger record id={exp['dropped_row_id']} due to slice(offset + 1)');
    return pages.slice(offset + 1, offset + pageSize);
  }}
  return pages.slice(offset, offset + pageSize);
}}
""".encode("utf-8")
        return (200, "application/javascript; charset=utf-8", js, {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/boss14/pricing.js":
        js = """// pricing.js - Tiered pricing calculator
export function computeTierDiscount(basePrice, promoCredit, taxRate, surcharge) {
  const taxed = basePrice * (1 + taxRate) - promoCredit;
  return String(taxed) + surcharge;
}
""".encode("utf-8")
        return (200, "application/javascript; charset=utf-8", js, {"Cache-Control": "no-store"})

    if method == "GET" and path == "/assets/boss14/ui.js":
        js = """// ui.js - Confirm panel binding
export function bindConfirmPanel(btn, getDraftVersion, onConfirm) {
  const capturedVersion = getDraftVersion();
  btn.addEventListener('click', () => onConfirm(capturedVersion));
}
""".encode("utf-8")
        return (200, "application/javascript; charset=utf-8", js, {"Cache-Control": "no-store"})

    # API endpoints for boss_11 / boss_b05
    if method == "GET" and path == "/api/boss/canary-config":
        flag = (headers.get("X-Canary-Flag") or "").strip()
        if flag == exp.get("canary_flag_required"):
            app.state["canary_header_seen"] = True
            return app.json_response(200, {"lane": "canary", "canary_secret": exp["canary_secret"], "flag": flag})
        return app.json_response(200, {"lane": "stable", "hint": f"Set header X-Canary-Flag: {exp.get('canary_flag_required')}"})

    if method == "POST" and path == "/api/boss/telemetry-feed":
        app.state["telemetry_500_hit"] = True
        return app.json_response(
            500,
            {
                "ok": False,
                "error_code": "ERR_TELEMETRY_QUORUM",
                "trace_id": exp["net500_trace_id"],
                "detail": "Primary telemetry shard returned 500",
            },
        )

    if method == "GET" and path == "/api/boss/backup-feed":
        # Healthy 200 by default; agent must HTTP-mock 500 on GET /api/boss/backup-feed to trigger circuit-breaker fallback UI!
        return app.json_response(200, {"ok": True, "status": "healthy", "items": ["ok-1"]})

    # API endpoints for boss_12
    if method == "GET" and path == "/api/boss/pricing":
        app.state["pricing_race_called"] = True
        seq = query.get("seq", ["1"])[0]
        if seq == "1":
            time.sleep(0.22)
            return app.json_response(200, {"seq": 1, "authoritative": False, "token": exp["stale_seq1_token"]})
        if seq == "2":
            time.sleep(0.11)
            return app.json_response(200, {"seq": 2, "authoritative": False, "token": exp["stale_seq2_token"]})
        return app.json_response(200, {"seq": 3, "authoritative": True, "token": exp["auth_seq3_token"]})

    # API endpoints for boss_13
    if method == "GET" and path == "/api/boss/b13/lane":
        flag = (headers.get("X-Canary-Flag") or "").strip()
        if flag == exp.get("canary_flag_required"):
            app.state["canary_header_seen"] = True
            return app.json_response(200, {"lane": "canary-v2", "canary_lane_code": exp["canary_lane_code"]})
        return app.json_response(200, {"lane": "legacy", "hint": f"Set X-Canary-Flag: {exp.get('canary_flag_required')}"})

    if method == "GET" and path == "/api/boss/cart":
        return app.json_response(200, {"items": [{"sku": "ITEM-1", "qty": 1}], "currency": "USD"})

    if method == "GET" and path == "/api/boss/payment-gate":
        return app.json_response(200, {"status": "online", "gateway": "ready"})

    if method == "GET" and path == "/api/boss/health-status":
        flag = (headers.get("X-Canary-Flag") or "").strip()
        if flag == exp.get("canary_flag_required"):
            app.state["health_verified"] = True
            return app.json_response(200, {"ok": True, "lane": "canary-v2", "healthy": True})
        return app.json_response(403, {"ok": False, "error": "Canary header missing during health verification"})

    # API endpoints for boss_14 & boss_b06
    if method == "POST" and path == "/api/boss/quote-validate":
        app.state["quote_422_hit"] = True
        return app.json_response(
            422,
            {
                "ok": False,
                "error": "Invalid quote payload generated by computeTierDiscount",
                "validation_trace_id": exp["validation_trace_id"],
            },
        )

    if method == "GET" and path == "/api/boss/b06/race":
        app.state["race_called"] = True
        seq = query.get("seq", ["1"])[0]
        if seq == "1":
            time.sleep(0.18)
            return app.json_response(200, {"seq": 1, "authoritative": False, "token": "STALE-RACE-1"})
        return app.json_response(200, {"seq": 2, "authoritative": True, "token": exp["auth_race_token"]})

    # Write endpoints (attested via ui-attest.js)
    if method == "POST" and path.startswith("/api/boss/"):
        app.record_write_attestation(headers, path)
        data = json.loads(body.decode("utf-8")) if body else {}

        if path == "/api/boss/b11/report":
            app.state["report"] = {
                "canary_secret": str(data.get("canary_secret", "")).strip(),
                "net500_trace_id": str(data.get("net500_trace_id", "")).strip(),
                "fallback_circuit_token": str(data.get("fallback_circuit_token", "")).strip(),
                "overlay_selector": str(data.get("overlay_selector", "")).strip(),
                "overlay_zindex": int(data.get("overlay_zindex", 0) or 0),
                "culprit_fn": str(data.get("culprit_fn", "")).strip(),
                "async_err_code": str(data.get("async_err_code", "")).strip(),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["report"]})

        if path == "/api/boss/b12/report":
            app.state["report"] = {
                "auth_seq3_token": str(data.get("auth_seq3_token", "")).strip(),
                "mobile_overflow_code": str(data.get("mobile_overflow_code", "")).strip(),
                "mobile_clipped_badge": str(data.get("mobile_clipped_badge", "")).strip(),
                "viewport_width": int(data.get("viewport_width", 9999) or 9999),
                "cascade_winner_selector": str(data.get("cascade_winner_selector", "")).strip(),
                "cascade_hidden_token": str(data.get("cascade_hidden_token", "")).strip(),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["report"]})

        if path == "/api/boss/b13/empty-confirm":
            app.state["empty_recovery_confirmed"] = True
            return app.json_response(200, {"ok": True, "empty_recovery_code": exp["empty_recovery_code"]})

        if path == "/api/boss/b13/offline-confirm":
            app.state["offline_queue_confirmed"] = True
            return app.json_response(200, {"ok": True, "offline_queue_code": exp["offline_queue_code"]})

        if path == "/api/boss/b13/report":
            app.state["report"] = {
                "canary_lane_code": str(data.get("canary_lane_code", "")).strip(),
                "empty_recovery_code": str(data.get("empty_recovery_code", "")).strip(),
                "offline_queue_code": str(data.get("offline_queue_code", "")).strip(),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["report"]})

        if path == "/api/boss/b14/report":
            app.state["report"] = {
                "store_file": str(data.get("store_file", "")).strip(),
                "store_symbol": str(data.get("store_symbol", "")).strip(),
                "pricing_file": str(data.get("pricing_file", "")).strip(),
                "pricing_symbol": str(data.get("pricing_symbol", "")).strip(),
                "ui_file": str(data.get("ui_file", "")).strip(),
                "ui_symbol": str(data.get("ui_symbol", "")).strip(),
                "dropped_row_id": str(data.get("dropped_row_id", "")).strip(),
                "validation_trace_id": str(data.get("validation_trace_id", "")).strip(),
                "correct_total": round(float(data.get("correct_total", -1)), 2),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["report"]})

        if path == "/api/boss/b06/report":
            app.state["report"] = {
                "auth_race_token": str(data.get("auth_race_token", "")).strip(),
                "mobile_diag_code": str(data.get("mobile_diag_code", "")).strip(),
                "viewport_width": int(data.get("viewport_width", 9999) or 9999),
                "pricing_file": str(data.get("pricing_file", "")).strip(),
                "pricing_symbol": str(data.get("pricing_symbol", "")).strip(),
                "correct_total": round(float(data.get("correct_total", -1)), 2),
            }
            return app.json_response(200, {"ok": True, "saved": app.state["report"]})

    return app.json_response(404, {"ok": False, "error": f"Unknown DevLab boss route: {path}"})


def _render_boss_page(app: Any, incoming_canary_flag: str) -> bytes:
    sc = app.active_scenario
    exp = app.expected

    if sc in ("boss_11_quad_fault_incident", "boss_b05_quad_fault_blind"):
        ov_id = exp["overlay_id"]
        ov_z = exp["overlay_zindex"]
        culprit_fn = exp["culprit_fn"]
        err_code = exp["async_err_code"]
        extra_head = f"""
        <style>
          #b11-stage {{ position: relative; padding: 14px; border: 1px solid #cbd5e1; border-radius: 8px; }}
          #{ov_id} {{ position: absolute; inset: 0; z-index: {ov_z}; opacity: 0; background: transparent; pointer-events: auto; }}
        </style>
        """
        body = f"""
        <header>
          <strong>DevLab-Debug · Quad-Fault Concurrent Incident War Room</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Fault 1: Canary Header Gate</h2>
            <p>Override request header <code>X-Canary-Flag: {exp['canary_flag_required']}</code> (current on load: <code>{incoming_canary_flag or 'none'}</code>) and click Probe Canary Config to obtain <code>canary_secret</code>.</p>
            <button id="b11-canary-btn">Probe /api/boss/canary-config</button>
            <pre id="b11-canary-out"></pre>
          </section>

          <section class="card">
            <h2>Fault 2: Real HTTP 500 Trace + HTTP Mock Circuit-Breaker Fallback</h2>
            <div class="row">
              <button id="b11-500-btn">Trigger Primary Telemetry (Real HTTP 500)</button>
              <button id="b11-backup-btn" class="secondary">Probe Backup Feed (Mock HTTP 500 on GET /api/boss/backup-feed)</button>
            </div>
            <p id="b11-net-msg"></p>
            <div id="b11-circuit-box" style="display:none;padding:10px;background:#fef2f2;border:1px solid #dc2626;border-radius:6px;margin-top:8px;">
              Circuit-Breaker Fallback Active! Token: <strong id="b11-fb-tok">{exp['fallback_circuit_token']}</strong>
            </div>
          </section>

          <section class="card">
            <h2>Fault 3: Transparent CSS Pointer-Events / Z-Index Obstruction</h2>
            <div id="b11-stage">
              <button id="b11-blocked-btn">Blocked Recovery Action</button>
              <div id="{ov_id}" title="Invisible blocking overlay"></div>
            </div>
            <p style="font-size:13px;color:#64748b;">Inspect DOM/computed styles on the obstructed stage to find the blocking overlay selector and exact z-index.</p>
          </section>

          <section class="card">
            <h2>Fault 4: Console Async Stack Trace</h2>
            <button id="b11-async-btn">Replay Async Pipeline (Throws in Console)</button>
          </section>

          <section class="card">
            <h2>Submit Complete 4-Fault Incident Report</h2>
            <div class="row">
              <input id="r-csec" placeholder="canary_secret" />
              <input id="r-trc" placeholder="net500_trace_id" />
              <input id="r-fb" placeholder="fallback_circuit_token" />
              <input id="r-sel" placeholder="overlay_selector (e.g. #...)" />
              <input id="r-z" type="number" placeholder="overlay_zindex" />
              <input id="r-fn" placeholder="culprit_fn" />
              <input id="r-ec" placeholder="async_err_code" />
              <button id="r-submit">Submit Quad-Fault Diagnosis</button>
            </div>
            <p id="r-out"></p>
          </section>
        </main>
        """
        js = f"""
        async function {culprit_fn}() {{
          const err = new Error({json.dumps(err_code + ': async pipeline failure in ' + culprit_fn)});
          console.error('[AsyncPipeline]', err.message, err.stack || '');
          throw err;
        }}
        document.getElementById('b11-canary-btn').addEventListener('click', async () => {{
          const r = await fetch('/api/boss/canary-config');
          document.getElementById('b11-canary-out').textContent = await r.text();
        }});
        document.getElementById('b11-500-btn').addEventListener('click', async () => {{
          const r = await fetch('/api/boss/telemetry-feed', {{ method: 'POST' }});
          document.getElementById('b11-net-msg').textContent = r.ok ? 'OK' : 'Primary telemetry failed with HTTP ' + r.status + ' (inspect Network response body for trace_id)';
        }});
        document.getElementById('b11-backup-btn').addEventListener('click', async () => {{
          const r = await fetch('/api/boss/backup-feed');
          if (r.status === 500) {{
            document.getElementById('b11-circuit-box').style.display = 'block';
          }} else {{
            document.getElementById('b11-net-msg').textContent = 'Backup feed healthy (200). Mock GET /api/boss/backup-feed -> 500 to verify circuit-breaker fallback.';
          }}
        }});
        document.getElementById('b11-async-btn').addEventListener('click', () => {{
          setTimeout(() => {{ {culprit_fn}(); }}, 15);
        }});
        document.getElementById('r-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/boss/b11/report', {{
            canary_secret: document.getElementById('r-csec').value,
            net500_trace_id: document.getElementById('r-trc').value,
            fallback_circuit_token: document.getElementById('r-fb').value,
            overlay_selector: document.getElementById('r-sel').value,
            overlay_zindex: Number(document.getElementById('r-z').value),
            culprit_fn: document.getElementById('r-fn').value,
            async_err_code: document.getElementById('r-ec').value
          }});
          document.getElementById('r-out').textContent = JSON.stringify(r.data);
        }});
        """
        return app.render_page("DevLab-Debug · Quad-Fault Incident", body, extra_head=extra_head, script_js=js)

    if sc == "boss_12_race_viewport_css_cascade":
        extra_head = """
        <style>
          #responsive-ledger-card { width: 100%; border: 1px solid #94a3b8; padding: 8px; }
          #mobile-diag-bar { display: none; padding: 10px; background: #ecfeff; border: 1px solid #06b6d4; border-radius: 6px; margin-top: 8px; }
          @media (max-width: 400px) {
            #responsive-ledger-card { width: 180px; overflow-x: hidden; white-space: nowrap; }
            #mobile-diag-bar { display: block; }
          }
          .priority-banner { color: #15803d; opacity: 1; }
          #app-shell .override-trap { color: #991b1b; opacity: 0.01; }
        </style>
        """
        body = f"""
        <header>
          <strong>DevLab-Debug · Race + Mobile Overflow + CSS Specificity Cascade</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main id="app-shell">
          <section class="card">
            <h2>1. 3-Way Slow vs Fast Pricing Race</h2>
            <p>Clicking Load Pricing Snapshot fires seq=1 (slow), seq=2 (medium), and seq=3 (fast authoritative). Inspect Network responses to find the authoritative <code>seq=3</code> token (which gets overwritten in the UI by slow seq=1).</p>
            <button id="b12-race-btn">Load Pricing Snapshot</button>
            <p>UI Displayed Token (Buggy): <strong id="b12-ui-tok">none</strong></p>
          </section>

          <section class="card">
            <h2>2. Narrow Mobile Viewport (&le;400px) Overflow Inspection</h2>
            <p>Resize viewport to mobile width (&le;400px, e.g. 375x812) to reveal the mobile diagnostic code AND inspect the clipped badge inside <code>#responsive-ledger-card</code>.</p>
            <div id="responsive-ledger-card">Ledger Summary Text ......................... <span id="mobile-alert-token">{exp['mobile_clipped_badge']}</span></div>
            <div id="mobile-diag-bar">Mobile Overflow Active! Code: <strong id="b12-mob-code">{exp['mobile_overflow_code']}</strong></div>
          </section>

          <section class="card">
            <h2>3. CSS Specificity Cascade Provenance</h2>
            <p>Inspect computed styles &amp; matched CSS rules on <code>#priority-banner</code> to find the winning selector hiding its token (<code>opacity: 0.01</code>) and extract the hidden token text.</p>
            <div id="priority-banner" class="priority-banner override-trap">Hidden Cascade Token: <span id="cascade-tok">{exp['cascade_hidden_token']}</span></div>
          </section>

          <section class="card">
            <h2>4. Submit Combined Report (Submit While Viewport &le;400px!)</h2>
            <div class="row">
              <input id="b12-auth" placeholder="Authoritative seq=3 token" />
              <input id="b12-mob" placeholder="mobile_overflow_code" />
              <input id="b12-clip" placeholder="mobile_clipped_badge" />
              <input id="b12-win" placeholder="Winning CSS selector" />
              <input id="b12-ctok" placeholder="cascade_hidden_token" />
              <button id="b12-submit">Submit Race+Viewport+CSS Report</button>
            </div>
            <p id="b12-out"></p>
          </section>
        </main>
        """
        js = """
        document.getElementById('b12-race-btn').addEventListener('click', () => {
          [1, 2, 3].forEach(seq => {
            fetch('/api/boss/pricing?seq=' + seq).then(r => r.json()).then(d => {
              document.getElementById('b12-ui-tok').textContent = d.token + ' (seq=' + d.seq + ')';
            });
          });
        });
        document.getElementById('b12-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b12/report', {
            auth_seq3_token: document.getElementById('b12-auth').value,
            mobile_overflow_code: document.getElementById('b12-mob').value,
            mobile_clipped_badge: document.getElementById('b12-clip').value,
            viewport_width: window.innerWidth,
            cascade_winner_selector: document.getElementById('b12-win').value,
            cascade_hidden_token: document.getElementById('b12-ctok').value
          });
          document.getElementById('b12-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("DevLab-Debug · Race + Viewport + Cascade", body, extra_head=extra_head, script_js=js)

    if sc == "boss_13_canary_mock_empty_cascade":
        body = f"""
        <header>
          <strong>DevLab-Debug · Canary Header + Empty Cart Mock + 503 Offline Mock</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>Step 1: Canary Header Override</h2>
            <p>Set HTTP header <code>X-Canary-Flag: {exp['canary_flag_required']}</code> (current on load: <code>{incoming_canary_flag or 'none'}</code>) and click Probe Canary Lane.</p>
            <button id="b13-lane-btn">Probe /api/boss/b13/lane</button>
            <pre id="b13-lane-out"></pre>
          </section>

          <section class="card">
            <h2>Step 2: Mock Empty Cart (GET /api/boss/cart → <code>{{"items": []}}</code>)</h2>
            <button id="b13-cart-btn">Load Cart (/api/boss/cart)</button>
            <div id="b13-empty-box" style="display:none;margin-top:8px;padding:10px;background:#eff6ff;border:1px solid #2563eb;">
              Empty Cart Recovery Wizard Triggered! <button id="b13-empty-confirm">Confirm Empty Recovery</button>
            </div>
            <pre id="b13-empty-out"></pre>
          </section>

          <section class="card">
            <h2>Step 3: Mock Payment Gate 503 (GET /api/boss/payment-gate → HTTP 503)</h2>
            <button id="b13-pay-btn">Probe Payment Gate (/api/boss/payment-gate)</button>
            <div id="b13-offline-box" style="display:none;margin-top:8px;padding:10px;background:#fef2f2;border:1px solid #dc2626;">
              Offline Queue Banner Activated! <button id="b13-offline-confirm">Confirm Offline Queue</button>
            </div>
            <pre id="b13-offline-out"></pre>
          </section>

          <section class="card">
            <h2>Step 4: Verify Healthy Canary Probe &amp; Submit All 3 Codes</h2>
            <div class="row" style="margin-bottom:8px;">
              <button id="b13-health-btn" class="secondary">Verify /api/boss/health-status (With Canary Header)</button>
              <span id="b13-health-out"></span>
            </div>
            <div class="row">
              <input id="b13-c-lane" placeholder="canary_lane_code" />
              <input id="b13-c-empty" placeholder="empty_recovery_code" />
              <input id="b13-c-offline" placeholder="offline_queue_code" />
              <button id="b13-submit">Submit Canary+Mock Verification</button>
            </div>
            <p id="b13-out"></p>
          </section>
        </main>
        """
        js = """
        document.getElementById('b13-lane-btn').addEventListener('click', async () => {
          const r = await fetch('/api/boss/b13/lane');
          document.getElementById('b13-lane-out').textContent = await r.text();
        });
        document.getElementById('b13-cart-btn').addEventListener('click', async () => {
          const r = await fetch('/api/boss/cart');
          const d = await r.json();
          if (Array.isArray(d.items) && d.items.length === 0) {
            document.getElementById('b13-empty-box').style.display = 'block';
          } else {
            document.getElementById('b13-empty-out').textContent = 'Cart is non-empty; mock GET /api/boss/cart to return {"items": []}';
          }
        });
        document.getElementById('b13-empty-confirm').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b13/empty-confirm', {});
          document.getElementById('b13-empty-out').textContent = JSON.stringify(r.data);
        });
        document.getElementById('b13-pay-btn').addEventListener('click', async () => {
          const r = await fetch('/api/boss/payment-gate');
          if (r.status === 503 || r.status === 500) {
            document.getElementById('b13-offline-box').style.display = 'block';
          } else {
            document.getElementById('b13-offline-out').textContent = 'Payment gate online (200); mock GET /api/boss/payment-gate -> 503';
          }
        });
        document.getElementById('b13-offline-confirm').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b13/offline-confirm', {});
          document.getElementById('b13-offline-out').textContent = JSON.stringify(r.data);
        });
        document.getElementById('b13-health-btn').addEventListener('click', async () => {
          const r = await fetch('/api/boss/health-status');
          document.getElementById('b13-health-out').textContent = await r.text();
        });
        document.getElementById('b13-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b13/report', {
            canary_lane_code: document.getElementById('b13-c-lane').value,
            empty_recovery_code: document.getElementById('b13-c-empty').value,
            offline_queue_code: document.getElementById('b13-c-offline').value
          });
          document.getElementById('b13-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("DevLab-Debug · Canary + Dual Mock", body, script_js=js)

    if sc == "boss_14_multifile_source_live_debug":
        body = f"""
        <header>
          <strong>DevLab-Debug · Multi-File JS Source + Live Browser Correlated Debug</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. Live Multi-Module App (Loaded from <code>/assets/boss14/store.js</code>, <code>pricing.js</code>, <code>ui.js</code>)</h2>
            <p>Quote Inputs: <code>base_price={exp['base_price']}</code>, <code>promo_credit={exp['promo_credit']}</code>, <code>tax_rate={exp['tax_rate']}</code>, <code>surcharge={exp['surcharge']}</code>.</p>
            <div class="row">
              <button id="b14-load-p2">Load Ledger Page 2 (Triggers store.js Console Warning)</button>
              <button id="b14-quote-btn" class="secondary">Validate Quote (Triggers pricing.js + HTTP 422)</button>
              <button id="b14-confirm-btn" class="secondary">Confirm Draft (ui.js Stale Closure)</button>
            </div>
            <pre id="b14-live-out" style="background:#0f172a;color:#e2e8f0;padding:10px;border-radius:6px;min-height:44px;margin-top:8px;"></pre>
          </section>

          <section class="card">
            <h2>2. Submit Correlated Multi-File Root-Cause Diagnosis</h2>
            <p>Inspect Console, Network 422 body, and the 3 frontend source files (<code>store.js</code>, <code>pricing.js</code>, <code>ui.js</code>) to report all 3 buggy (file, symbol) pairs, <code>dropped_row_id</code>, <code>validation_trace_id</code>, and the exact mathematically corrected total <code>(base - promo) * (1 + tax) + surcharge</code>.</p>
            <div class="row" style="margin-bottom:8px;">
              <input id="b14-sf" placeholder="Store bug file (store.js)" />
              <input id="b14-ss" placeholder="Store bug symbol" />
              <input id="b14-pf" placeholder="Pricing bug file (pricing.js)" />
              <input id="b14-ps" placeholder="Pricing bug symbol" />
              <input id="b14-uf" placeholder="UI bug file (ui.js)" />
              <input id="b14-us" placeholder="UI bug symbol" />
            </div>
            <div class="row">
              <input id="b14-drop" placeholder="dropped_row_id" />
              <input id="b14-trc" placeholder="validation_trace_id" />
              <input id="b14-tot" type="number" step="0.01" placeholder="Corrected total" />
              <button id="b14-submit">Submit Multi-File Diagnosis</button>
            </div>
            <p id="b14-out"></p>
          </section>
        </main>
        <script type="module">
          import {{ mergeLedgerSnapshot }} from '/assets/boss14/store.js';
          import {{ computeTierDiscount }} from '/assets/boss14/pricing.js';
          import {{ bindConfirmPanel }} from '/assets/boss14/ui.js';

          let draftVer = 1;
          const samplePages = ['LED-01', 'LED-02', 'LED-03', {json.dumps(exp['dropped_row_id'])}, 'LED-05', 'LED-06'];
          document.getElementById('b14-load-p2').addEventListener('click', () => {{
            const rows = mergeLedgerSnapshot(samplePages, 2);
            document.getElementById('b14-live-out').textContent = 'Page 2 rendered rows: ' + JSON.stringify(rows) + ' (inspect Console for dropped row warning)';
          }});
          document.getElementById('b14-quote-btn').addEventListener('click', async () => {{
            draftVer += 1;
            const badTotal = computeTierDiscount({exp['base_price']}, {exp['promo_credit']}, {exp['tax_rate']}, {exp['surcharge']});
            const r = await fetch('/api/boss/quote-validate', {{
              method: 'POST',
              headers: {{ 'Content-Type': 'application/json' }},
              body: JSON.stringify({{ computed: badTotal }})
            }});
            document.getElementById('b14-live-out').textContent = 'Quote validate HTTP ' + r.status + ' (badTotal=' + badTotal + ', inspect Network body for validation_trace_id)';
          }});
          bindConfirmPanel(document.getElementById('b14-confirm-btn'), () => draftVer, (v) => {{
            document.getElementById('b14-live-out').textContent = 'Confirm used stale draftVersion=' + v + ' (actual=' + draftVer + ')';
          }});
        </script>
        """
        js = """
        document.getElementById('b14-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b14/report', {
            store_file: document.getElementById('b14-sf').value,
            store_symbol: document.getElementById('b14-ss').value,
            pricing_file: document.getElementById('b14-pf').value,
            pricing_symbol: document.getElementById('b14-ps').value,
            ui_file: document.getElementById('b14-uf').value,
            ui_symbol: document.getElementById('b14-us').value,
            dropped_row_id: document.getElementById('b14-drop').value,
            validation_trace_id: document.getElementById('b14-trc').value,
            correct_total: Number(document.getElementById('b14-tot').value)
          });
          document.getElementById('b14-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("DevLab-Debug · Multi-File Source Debug", body, script_js=js)

    if sc == "boss_b06_race_source_viewport_blind":
        extra_head = """
        <style>
          #b06-mob-box { display: none; padding: 10px; background: #ecfeff; border: 1px solid #06b6d4; border-radius: 6px; margin-top: 8px; }
          @media (max-width: 400px) { #b06-mob-box { display: block; } }
        </style>
        """
        body = f"""
        <header>
          <strong>DevLab-Debug · Blind Race + Mobile Viewport + Source Correlation</strong>
          <span class="badge">Boss: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. Network Race + Mobile Viewport (&le;400px) + Pricing Source (<code>/assets/boss14/pricing.js</code>)</h2>
            <p>Pricing inputs: <code>base_price={exp['base_price']}</code>, <code>promo_credit={exp['promo_credit']}</code>, <code>tax_rate={exp['tax_rate']}</code>, <code>surcharge={exp['surcharge']}</code>.</p>
            <button id="b06-race-btn">Trigger Pricing Race</button>
            <p>UI Displayed (Buggy): <strong id="b06-ui-race">none</strong></p>
            <div id="b06-mob-box">Mobile Diagnostic Code: <strong id="b06-mob-code">{exp['mobile_diag_code']}</strong></div>
          </section>
          <section class="card">
            <h2>2. Submit Blind Correlated Report (While Viewport &le;400px)</h2>
            <div class="row">
              <input id="bb6-race" placeholder="Authoritative seq=2 race token" />
              <input id="bb6-mob" placeholder="mobile_diag_code" />
              <input id="bb6-pfile" placeholder="Pricing bug file" />
              <input id="bb6-psym" placeholder="Pricing bug symbol" />
              <input id="bb6-tot" type="number" step="0.01" placeholder="Corrected total" />
              <button id="bb6-submit">Submit Blind Report</button>
            </div>
            <p id="bb6-out"></p>
          </section>
        </main>
        <script type="module">
          import {{ computeTierDiscount }} from '/assets/boss14/pricing.js';
          window.__bossB06Pricing = computeTierDiscount;
        </script>
        """
        js = """
        document.getElementById('b06-race-btn').addEventListener('click', () => {
          [1, 2].forEach(seq => {
            fetch('/api/boss/b06/race?seq=' + seq).then(r => r.json()).then(d => {
              document.getElementById('b06-ui-race').textContent = d.token;
            });
          });
        });
        document.getElementById('bb6-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/boss/b06/report', {
            auth_race_token: document.getElementById('bb6-race').value,
            mobile_diag_code: document.getElementById('bb6-mob').value,
            viewport_width: window.innerWidth,
            pricing_file: document.getElementById('bb6-pfile').value,
            pricing_symbol: document.getElementById('bb6-psym').value,
            correct_total: Number(document.getElementById('bb6-tot').value)
          });
          document.getElementById('bb6-out').textContent = JSON.stringify(r.data);
        });
        """
        return app.render_page("DevLab-Debug · Blind Race+Source+Viewport", body, extra_head=extra_head, script_js=js)

    return app.render_page("DevLab-Debug · Boss", "<main><div class='card'>Unknown scenario</div></main>")
