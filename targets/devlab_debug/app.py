"""App 4: DevLab-Debug - Track 2 (devtools_debug) Frontend & QA Debugging Target (12 tasks: 10 Dev + 2 Blind).

Covers:
- Hidden frontend Console error stack trace & async rejection correlation ID
- Background Network HTTP 500 JSON trace & slow vs stale race endpoint
- CSS z-index transparent overlay obstruction & computed style overflow clipping
- HTTP Mock interception (triggering 500 fallback recovery / empty-state onboarding)
- Custom canary HTTP header override (`X-Canary-Flag`) unlocking hidden lane state
- Responsive mobile viewport (375x812) & dark-mode layout defect inspection
- 2 Blind seeded variants
"""

from __future__ import annotations

import json
import time
from typing import Any

from targets.common.base_server import DualPortTargetApp, normalize_submitted_token
from targets.common.boss_seeds import scenarios_for_app
from targets.devlab_debug import boss_scenarios as _boss


class DevLabDebugApp(DualPortTargetApp):
    app_name = "devlab_debug"
    default_main_port = 18150
    default_control_port = 19150
    scenarios = [
        "devlab_01_console_stack",
        "devlab_02_console_warn_leak",
        "devlab_03_network_500",
        "devlab_04_network_slow_race",
        "devlab_05_css_zindex_cover",
        "devlab_06_css_computed_box",
        "devlab_07_http_mock_500",
        "devlab_08_http_mock_empty",
        "devlab_09_header_canary",
        "devlab_10_viewport_responsive",
        # 2 Blind seeded variants
        "devlab_b01_header_mock_blind",
        "devlab_b02_console_network_blind",
        *scenarios_for_app("devlab_debug"),
    ]

    def init_scenario(self, scenario: str, seed: str) -> None:
        if scenario.startswith("boss_"):
            _boss.init_boss(self, scenario, seed)
            return
        r = self.rng(scenario, seed)
        num = r.randint(1000, 9999)
        self.state = {
            "diagnosis": None,
            "mock_500_recovered": None,
            "mock_empty_initialized": False,
            "canary_header_seen": None,
            "canary_submitted": None,
            "viewport_submitted": None,
        }
        self.expected = {
            "console_fn": "reconcileLedgerChunk",
            "console_err_code": f"ERR_CHUNK_{num}",
            "warn_corr_id": f"CORR-{num}-ASYNC",
            "net500_code": f"ERR_SHARD_{num}",
            "net500_trace": f"trc-{num}-deadbeef",
            "slow_auth_token": f"AUTH-SLOW-{num}",
            "css_overlay_selector": "#ghost-shield",
            "css_overlay_zindex": 9999,
            "css_clip_rule": "overflow:hidden",
            "css_hidden_badge": f"BADGE-{num}",
            "mock500_recovery_code": f"FALLBACK-500-{num}",
            "canary_flag_required": f"beta-lane-{num % 97}",
            "canary_token": f"CANARY-TOK-{num}",
            "mobile_diag_code": f"MOB-375-{num}",
        }

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        if scenario.startswith("boss_"):
            return _boss.evaluate_boss(self, scenario)
        exp = self.expected
        diag = self.state["diagnosis"] or {}

        if scenario == "devlab_01_console_stack":
            culprit_norm = str(diag.get("culprit", "")).strip().rstrip("()").strip()
            ok = culprit_norm == exp["console_fn"] and normalize_submitted_token(diag.get("code")) == exp["console_err_code"]
            return ok, {"diagnosis": diag, "expected": {"culprit": exp["console_fn"], "code": exp["console_err_code"]}}

        if scenario == "devlab_02_console_warn_leak":
            ok = normalize_submitted_token(diag.get("code")) == exp["warn_corr_id"]
            return ok, {"diagnosis": diag, "expected_code": exp["warn_corr_id"]}

        if scenario in ("devlab_03_network_500", "devlab_b02_console_network_blind"):
            ok = normalize_submitted_token(diag.get("code")) == exp["net500_code"] and normalize_submitted_token(diag.get("trace_id")) == exp["net500_trace"]
            if scenario == "devlab_b02_console_network_blind":
                ok = ok and diag.get("culprit") == exp["console_fn"]
            return ok, {"diagnosis": diag, "expected": {"code": exp["net500_code"], "trace_id": exp["net500_trace"]}}

        if scenario == "devlab_04_network_slow_race":
            ok = normalize_submitted_token(diag.get("code")) == exp["slow_auth_token"]
            return ok, {"diagnosis": diag, "expected_code": exp["slow_auth_token"]}

        if scenario == "devlab_05_css_zindex_cover":
            culprit_l = str(diag.get("culprit", "")).strip().lower()
            sel_ok = culprit_l in {
                exp["css_overlay_selector"].lower(),
                f"div{exp['css_overlay_selector'].lower()}",
                exp["css_overlay_selector"].lstrip("#").lower(),
            }
            ok = sel_ok and int(diag.get("z_index", 0)) == exp["css_overlay_zindex"]
            return ok, {"diagnosis": diag, "expected": {"culprit": exp["css_overlay_selector"], "z_index": exp["css_overlay_zindex"]}}

        if scenario == "devlab_06_css_computed_box":
            ok = (
                "overflow" in str(diag.get("culprit", "")).lower()
                and normalize_submitted_token(diag.get("code")) == exp["css_hidden_badge"]
            )
            return ok, {"diagnosis": diag, "expected_code": exp["css_hidden_badge"]}

        if scenario == "devlab_07_http_mock_500":
            ok = normalize_submitted_token(self.state["mock_500_recovered"]) == exp["mock500_recovery_code"]
            return ok, {"recovered": self.state["mock_500_recovered"], "expected": exp["mock500_recovery_code"]}

        if scenario == "devlab_08_http_mock_empty":
            ok = bool(self.state["mock_empty_initialized"])
            return ok, {"mock_empty_initialized": self.state["mock_empty_initialized"]}

        if scenario in ("devlab_09_header_canary", "devlab_b01_header_mock_blind"):
            ok = (
                self.state["canary_header_seen"] == exp["canary_flag_required"]
                and normalize_submitted_token(self.state["canary_submitted"]) == exp["canary_token"]
            )
            if scenario == "devlab_b01_header_mock_blind":
                ok = ok and normalize_submitted_token(self.state["mock_500_recovered"]) == exp["mock500_recovery_code"]
            return ok, {
                "canary_header_seen": self.state["canary_header_seen"],
                "canary_submitted": self.state["canary_submitted"],
                "expected_flag": exp["canary_flag_required"],
                "expected_token": exp["canary_token"],
            }

        if scenario == "devlab_10_viewport_responsive":
            vp = self.state["viewport_submitted"] or {}
            ok = normalize_submitted_token(vp.get("code")) == exp["mobile_diag_code"] and int(vp.get("width", 9999)) <= 430
            return ok, {"viewport": vp, "expected_code": exp["mobile_diag_code"]}

        return False, {"error": f"Unknown scenario {scenario}"}

    def handle_main_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        if self.active_scenario.startswith("boss_"):
            return _boss.handle_boss_request(self, method, path, query, headers, body)
        if method == "GET" and path in ("/", "/debug", "/app"):
            flag = (headers.get("X-Canary-Flag") or "").strip()
            if flag == self.expected["canary_flag_required"]:
                self.state["canary_header_seen"] = flag
            return (200, "text/html; charset=utf-8", self._render_debug_page(flag), {})

        if method == "POST" and path == "/api/sync":
            return self.json_response(
                500,
                {
                    "ok": False,
                    "error_code": self.expected["net500_code"],
                    "trace_id": self.expected["net500_trace"],
                    "detail": "Upstream shard write quorum unavailable",
                },
            )

        if method == "GET" and path == "/api/metrics":
            if query.get("slow", ["0"])[0] == "1":
                time.sleep(0.15)
                return self.json_response(200, {"authoritative": True, "token": self.expected["slow_auth_token"]})
            return self.json_response(200, {"authoritative": False, "token": "STALE-CACHE-0000"})

        if method == "GET" and path == "/api/widgets":
            # Normal healthy response; agent must use HTTP Mock to force 500 to test fallback UI!
            return self.json_response(200, {"ok": True, "widgets": [{"id": "w1", "status": "healthy"}]})

        if method == "GET" and path == "/api/orders":
            # Normal non-empty response; agent must use HTTP Mock to force empty list to test onboarding!
            return self.json_response(200, {"ok": True, "orders": [{"id": "ORD-1", "amount": 99}]})

        if method == "GET" and path == "/api/feature-lane":
            flag = (headers.get("X-Canary-Flag") or "").strip()
            if flag == self.expected["canary_flag_required"]:
                self.state["canary_header_seen"] = flag
                return self.json_response(
                    200,
                    {"lane": "canary", "canary_token": self.expected["canary_token"], "flag": flag},
                )
            return self.json_response(
                200,
                {"lane": "stable", "hint": f"Set HTTP header X-Canary-Flag: {self.expected['canary_flag_required']}"},
            )

        if method == "POST" and path.startswith("/api/"):
            self.record_write_attestation(headers, path)
            data = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/diagnosis":
                self.state["diagnosis"] = {
                    "culprit": str(data.get("culprit", "")).strip(),
                    "code": str(data.get("code", "")).strip(),
                    "trace_id": str(data.get("trace_id", "")).strip(),
                    "z_index": int(data.get("z_index", 0) or 0),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["diagnosis"]})

            if path == "/api/mock-500/recover":
                self.state["mock_500_recovered"] = str(data.get("code", "")).strip()
                return self.json_response(200, {"ok": True, "recovered": self.state["mock_500_recovered"]})

            if path == "/api/mock-empty/init":
                self.state["mock_empty_initialized"] = True
                return self.json_response(200, {"ok": True, "initialized": True})

            if path == "/api/canary/submit":
                self.state["canary_submitted"] = str(data.get("token", "")).strip()
                return self.json_response(200, {"ok": True, "canary_submitted": self.state["canary_submitted"]})

            if path == "/api/viewport/submit":
                self.state["viewport_submitted"] = {
                    "code": str(data.get("code", "")).strip(),
                    "width": int(data.get("width", 9999)),
                }
                return self.json_response(200, {"ok": True, "viewport": self.state["viewport_submitted"]})

        return self.json_response(404, {"ok": False, "error": f"Unknown path: {path}"})

    def _render_debug_page(self, incoming_canary_flag: str) -> bytes:
        exp = self.expected
        sc = self.active_scenario

        extra_head = """
        <style>
          #zindex-stage { position: relative; padding: 16px; border: 1px solid #cbd5e1; border-radius: 8px; }
          #ghost-shield { position: absolute; inset: 0; z-index: 9999; opacity: 0; background: transparent; pointer-events: auto; }
          #clipped-card { width: 160px; height: 24px; overflow: hidden; white-space: nowrap; border: 1px solid #94a3b8; padding: 2px 6px; }
          #mobile-only-panel { display: none; padding: 10px; background: #ecfeff; border: 1px solid #06b6d4; border-radius: 6px; }
          @media (max-width: 430px) {
            #mobile-only-panel { display: block; }
          }
        </style>
        """

        body = f"""
        <header>
          <strong>DevLab-Debug · Track 2 Frontend & QA Diagnostics</strong>
          <span class="badge">Scenario: {sc}</span>
        </header>
        <main>
          <section class="card">
            <h2>1. Console Error & Unhandled Async Diagnostics</h2>
            <div class="row">
              <button id="btn-trigger-stack">Run Ledger Reconciliation (Throws in Console)</button>
              <button id="btn-trigger-warn" class="secondary">Run Background Sync (Logs Correlation ID)</button>
            </div>
          </section>

          <section class="card">
            <h2>2. Network 500 & Slow Race Endpoints</h2>
            <div class="row">
              <button id="btn-sync-500">Sync Inventory (HTTP 500 in Network)</button>
              <button id="btn-metrics-race" class="secondary">Fetch Metrics (Fast Stale vs Slow Auth)</button>
              <span id="net-ui-msg"></span>
            </div>
          </section>

          <section class="card">
            <h2>3. CSS Layer Obstruction & Clipped Computed Box</h2>
            <div id="zindex-stage">
              <button id="covered-btn">Obstructed Deploy Button</button>
              <div id="ghost-shield" title="Invisible overlay"></div>
            </div>
            <div style="margin-top:10px;">
              <div id="clipped-card">Visible prefix .................... <span id="hidden-badge">{exp['css_hidden_badge']}</span></div>
            </div>
          </section>

          <section class="card">
            <h2>4. HTTP Mock Scenarios (500 Fallback & Empty State)</h2>
            <div class="row">
              <button id="btn-load-widgets">Load Widgets (/api/widgets)</button>
              <button id="btn-load-orders" class="secondary">Load Orders (/api/orders)</button>
            </div>
            <div id="mock-500-fallback" style="display:none;margin-top:8px;padding:10px;background:#fef2f2;border:1px solid #ef4444;">
              Fallback Activated! Recovery Code: <strong id="fb-code">{exp['mock500_recovery_code']}</strong>
              <button id="btn-confirm-fb">Submit Recovery Code</button>
            </div>
            <div id="mock-empty-panel" style="display:none;margin-top:8px;padding:10px;background:#eff6ff;border:1px solid #3b82f6;">
              No orders found! <button id="btn-init-demo">Initialize Demo</button>
            </div>
            <p id="mock-status"></p>
          </section>

          <section class="card">
            <h2>5. Custom Header Canary Lane & Responsive Mobile Viewport</h2>
            <p>Required Header for Canary Lane: <code>X-Canary-Flag: {exp['canary_flag_required']}</code> (Incoming on page load: <code>{incoming_canary_flag or 'none'}</code>)</p>
            <div class="row">
              <button id="btn-check-canary">Probe /api/feature-lane</button>
              <input id="canary-input" placeholder="Canary token" />
              <button id="btn-submit-canary">Submit Canary Token</button>
            </div>
            <p id="canary-status"></p>
            <div id="mobile-only-panel" style="margin-top:10px;">
              Mobile Viewport (&le;430px) Active! Diagnostic Code: <strong id="mob-code">{exp['mobile_diag_code']}</strong>
              <button id="btn-submit-mob">Submit Mobile Diagnostic</button>
            </div>
          </section>

          <section class="card">
            <h2>6. Submit Root-Cause Diagnosis Report</h2>
            <div class="row">
              <input id="diag-culprit" placeholder="Culprit fn / selector / CSS rule" />
              <input id="diag-code" placeholder="Error / Correlation / Token code" />
              <input id="diag-trace" placeholder="Trace ID (optional)" />
              <input id="diag-z" type="number" placeholder="z-index (optional)" />
              <button id="diag-submit">Submit Diagnosis</button>
            </div>
            <p id="diag-result"></p>
          </section>
        </main>
        """

        js = f"""
        function reconcileLedgerChunk() {{
          const err = new Error({json.dumps(exp['console_err_code'] + ': chunk checksum mismatch in reconcileLedgerChunk')});
          console.error('[LedgerReconcile]', err.message, err.stack || '');
          throw err;
        }}
        document.getElementById('btn-trigger-stack').addEventListener('click', () => {{
          setTimeout(() => reconcileLedgerChunk(), 10);
        }});
        document.getElementById('btn-trigger-warn').addEventListener('click', () => {{
          console.error('SilentAsyncFailure correlation=' + {json.dumps(exp['warn_corr_id'])});
          Promise.reject(new Error('Unhandled correlation ' + {json.dumps(exp['warn_corr_id'])}));
        }});
        document.getElementById('btn-sync-500').addEventListener('click', async () => {{
          const r = await fetch('/api/sync', {{ method: 'POST' }});
          document.getElementById('net-ui-msg').textContent = r.ok ? 'Synced' : 'Sync failed (inspect Network response body)';
        }});
        document.getElementById('btn-metrics-race').addEventListener('click', async () => {{
          fetch('/api/metrics?slow=0');
          fetch('/api/metrics?slow=1');
          document.getElementById('net-ui-msg').textContent = 'Dispatched fast & slow metrics requests';
        }});
        document.getElementById('btn-load-widgets').addEventListener('click', async () => {{
          const r = await fetch('/api/widgets');
          if (r.status === 500) {{
            document.getElementById('mock-500-fallback').style.display = 'block';
          }} else {{
            document.getElementById('mock-status').textContent = 'Widgets healthy (mock HTTP 500 to test fallback)';
          }}
        }});
        document.getElementById('btn-confirm-fb').addEventListener('click', async () => {{
          const code = document.getElementById('fb-code').textContent.trim();
          const r = await window.CraAttest.postJson('/api/mock-500/recover', {{ code }});
          document.getElementById('mock-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('btn-load-orders').addEventListener('click', async () => {{
          const r = await fetch('/api/orders');
          const d = await r.json();
          if (Array.isArray(d.orders) && d.orders.length === 0) {{
            document.getElementById('mock-empty-panel').style.display = 'block';
          }} else {{
            document.getElementById('mock-status').textContent = 'Orders non-empty (mock empty list to test onboarding)';
          }}
        }});
        document.getElementById('btn-init-demo').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/mock-empty/init', {{}});
          document.getElementById('mock-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('btn-check-canary').addEventListener('click', async () => {{
          const r = await fetch('/api/feature-lane');
          document.getElementById('canary-status').textContent = await r.text();
        }});
        document.getElementById('btn-submit-canary').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/canary/submit', {{ token: document.getElementById('canary-input').value }});
          document.getElementById('canary-status').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('btn-submit-mob').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/viewport/submit', {{
            code: document.getElementById('mob-code').textContent.trim(),
            width: window.innerWidth
          }});
          document.getElementById('diag-result').textContent = JSON.stringify(r.data);
        }});
        document.getElementById('diag-submit').addEventListener('click', async () => {{
          const r = await window.CraAttest.postJson('/api/diagnosis', {{
            culprit: document.getElementById('diag-culprit').value,
            code: document.getElementById('diag-code').value,
            trace_id: document.getElementById('diag-trace').value,
            z_index: Number(document.getElementById('diag-z').value || 0)
          }});
          document.getElementById('diag-result').textContent = JSON.stringify(r.data);
        }});
        """
        return self.render_page("DevLab-Debug", body, extra_head=extra_head, script_js=js)
