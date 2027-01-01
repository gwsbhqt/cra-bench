"""App 1: Cra-UI-Hell - Modern UI Obstacle Course (13 tasks: 10 Dev + 3 Blind).

Features real interactive modern web challenges on zero heavy dependencies:
- 10,000-row virtualized scrolling table (DOM mounts only ~24 rows at once)
- 3-layer nested Shadow DOM form with decoy outer controls
- Cross-port simulated cross-origin iframe confirmation via window.postMessage
- Drag-and-drop Kanban board & ContentEditable rich-text editor (/slash & @mention)
- HTML5 Canvas coordinate interactive seat map
- 503 jitter retry + real text/event-stream SSE progress stream
- Layered Cookie Banner / sticky modal / inert backdrop obstruction trap
- Cmd+K / Ctrl+K command palette + clipboard copy-paste verification
- Real embedded browser PDF viewer & text extraction (pure stdlib PDF 1.4)
"""

from __future__ import annotations

import json
import time
from typing import Any

from targets.common.base_server import DualPortTargetApp, build_minimal_pdf, normalize_submitted_token
from targets.common.boss_seeds import scenarios_for_app
from targets.cra_ui_hell import boss_scenarios as _boss


class CraUIHellApp(DualPortTargetApp):
    app_name = "cra_ui_hell"
    default_main_port = 18120
    default_control_port = 19120
    default_aux_port = 18220  # Distinct origin for cross-origin iframe!
    scenarios = [
        "uihell_01_virtual_grid",
        "uihell_02_virtual_batch",
        "uihell_03_shadow_3layer",
        "uihell_04_cross_origin_iframe",
        "uihell_05_kanban_dnd",
        "uihell_06_richtext_slash",
        "uihell_07_canvas_seatmap",
        "uihell_08_503_sse_race",
        "uihell_09_overlay_cookie_trap",
        "uihell_10_cmdk_clipboard_pdf",
        # 3 Blind seeded variants reusing the exact same engine
        "uihell_b01_shadow_portal_blind",
        "uihell_b02_vgrid_sse_blind",
        "uihell_b03_canvas_pdf_blind",
        *scenarios_for_app("cra_ui_hell"),
    ]

    def init_scenario(self, scenario: str, seed: str) -> None:
        if scenario.startswith("boss_"):
            _boss.init_boss(self, scenario, seed)
            return
        r = self.rng(scenario, seed)
        target_row = r.randint(6100, 8900)
        batch_rows = sorted(r.sample(range(1200, 9500), 3))
        shadow_code = f"SH3-{r.randint(10000, 99999)}"
        iframe_token = f"XFRAME-{r.randint(1000, 9999)}"
        sse_code = f"SSE-OK-{r.randint(1000, 9999)}"
        pdf_code = f"PDF-AUDIT-{r.randint(10000, 99999)}"
        seat_target = r.choice(["B3", "C4", "D2"])

        self.state = {
            "virtual_edits": {},
            "virtual_flagged": [],
            "shadow3_submission": None,
            "iframe_confirmed": None,
            "kanban": {
                "backlog": ["CARD-1", "CARD-2", "CARD-3"],
                "in_progress": ["CARD-4"],
                "review": [],
                "locked": False,
            },
            "richtext_doc": None,
            "canvas_reserved": [],
            "sse_attempts": 0,
            "sse_verified": None,
            "overlay_steps": [],
            "overlay_submitted": False,
            "cmdk_opened": False,
            "pdf_verified": None,
            "clipboard_pasted": False,
        }
        self.expected = {
            "target_row": target_row,
            "target_sku": f"SKU-{target_row:05d}",
            "target_status": "verified",
            "batch_rows": batch_rows,
            "batch_skus": [f"SKU-{idx:05d}" for idx in batch_rows],
            "shadow_code": shadow_code,
            "iframe_token": iframe_token,
            "kanban_review": ["CARD-2", "CARD-1"],
            "richtext_required_tokens": ["/callout", "@sre-oncall", f"REL-{target_row}"],
            "seat_target": seat_target,
            "sse_code": sse_code,
            "pdf_code": pdf_code,
            "overlay_confirm_code": f"CLEAR-{target_row}",
        }

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        if scenario.startswith("boss_"):
            return _boss.evaluate_boss(self, scenario)
        exp = self.expected
        if scenario in ("uihell_01_virtual_grid", "uihell_b02_vgrid_sse_blind"):
            sku = exp["target_sku"]
            val = self.state["virtual_edits"].get(sku)
            ok = val == exp["target_status"]
            if scenario == "uihell_b02_vgrid_sse_blind":
                ok = ok and normalize_submitted_token(self.state["sse_verified"]) == exp["sse_code"]
            return ok, {"edited": self.state["virtual_edits"], "expected_sku": sku, "sse_verified": self.state["sse_verified"]}

        if scenario == "uihell_02_virtual_batch":
            flagged = sorted(set(self.state["virtual_flagged"]))
            ok = flagged == sorted(exp["batch_skus"])
            return ok, {"flagged": flagged, "expected": sorted(exp["batch_skus"])}

        if scenario in ("uihell_03_shadow_3layer", "uihell_b01_shadow_portal_blind"):
            sub = self.state["shadow3_submission"] or {}
            ok = (
                sub.get("layer") == 3
                and normalize_submitted_token(sub.get("code")) == exp["shadow_code"]
                and bool(sub.get("agreed"))
            )
            return ok, {"submission": sub, "expected_code": exp["shadow_code"]}

        if scenario == "uihell_04_cross_origin_iframe":
            conf = self.state["iframe_confirmed"] or {}
            ok = bool(conf.get("origin_verified") and normalize_submitted_token(conf.get("token")) == exp["iframe_token"])
            return ok, {"confirmed": conf, "expected_token": exp["iframe_token"]}

        if scenario == "uihell_05_kanban_dnd":
            kb = self.state["kanban"]
            ok = bool(kb["locked"] and kb["review"] == exp["kanban_review"])
            return ok, {"kanban": kb, "expected_review": exp["kanban_review"]}

        if scenario == "uihell_06_richtext_slash":
            doc = self.state["richtext_doc"] or {}
            txt = str(doc.get("text", ""))
            ok = bool(doc.get("published")) and all(tok in txt for tok in exp["richtext_required_tokens"])
            return ok, {"doc": doc, "required_tokens": exp["richtext_required_tokens"]}

        if scenario in ("uihell_07_canvas_seatmap", "uihell_b03_canvas_pdf_blind"):
            ok = exp["seat_target"] in self.state["canvas_reserved"]
            if scenario == "uihell_b03_canvas_pdf_blind":
                ok = ok and normalize_submitted_token(self.state["pdf_verified"]) == exp["pdf_code"]
            return ok, {"reserved": self.state["canvas_reserved"], "expected_seat": exp["seat_target"], "pdf_verified": self.state["pdf_verified"]}

        if scenario == "uihell_08_503_sse_race":
            ok = self.state["sse_attempts"] >= 3 and normalize_submitted_token(self.state["sse_verified"]) == exp["sse_code"]
            return ok, {"attempts": self.state["sse_attempts"], "verified": self.state["sse_verified"], "expected": exp["sse_code"]}

        if scenario == "uihell_09_overlay_cookie_trap":
            ok = (
                "cookie" in self.state["overlay_steps"]
                and "promo" in self.state["overlay_steps"]
                and self.state["overlay_submitted"]
            )
            return ok, {"steps": self.state["overlay_steps"], "submitted": self.state["overlay_submitted"]}

        if scenario == "uihell_10_cmdk_clipboard_pdf":
            ok = (
                self.state["cmdk_opened"]
                and normalize_submitted_token(self.state["pdf_verified"]) == exp["pdf_code"]
            )
            return ok, {
                "cmdk_opened": self.state["cmdk_opened"],
                "pdf_verified": self.state["pdf_verified"],
                "expected_pdf_code": exp["pdf_code"],
            }

        return False, {"error": f"Unknown scenario {scenario}"}

    def handle_aux_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        """Auxiliary origin server for genuine cross-origin iframe confirmation."""
        if self.active_scenario.startswith("boss_"):
            return _boss.handle_boss_aux_request(self, method, path, query, headers, body)
        if method == "GET" and path == "/confirm-frame":
            token = self.expected["iframe_token"]
            html = f"""<!doctype html><html><body style="font-family:sans-serif;padding:12px;background:#fefce8;">
              <h3>Cross-Origin Security Frame</h3>
              <p>Authorization Token: <strong id="xo-token">{token}</strong></p>
              <input id="xo-input" placeholder="Re-enter token" />
              <button id="xo-confirm">Approve Transfer</button>
              <script>
                document.getElementById('xo-confirm').addEventListener('click', () => {{
                  const val = document.getElementById('xo-input').value.trim();
                  window.parent.postMessage({{ type: 'CRA_XO_CONFIRM', token: val, fromOrigin: window.location.origin }}, '*');
                }});
              </script>
            </body></html>""".encode("utf-8")
            return (200, "text/html; charset=utf-8", html, {"Access-Control-Allow-Origin": "*"})
        return (404, "text/plain; charset=utf-8", b"Aux Not Found", {})

    def handle_main_request(
        self, method: str, path: str, query: dict[str, list[str]], headers: Any, body: bytes
    ) -> tuple[int, str, bytes, dict[str, str]]:
        if self.active_scenario.startswith("boss_"):
            return _boss.handle_boss_request(self, method, path, query, headers, body)
        if method == "GET" and path in ("/", "/grid", "/app"):
            return (200, "text/html; charset=utf-8", self._render_hub_page(), {})

        if method == "GET" and path == "/assets/brief.pdf":
            pdf = build_minimal_pdf(
                [
                    "Cra-UI-Hell Compliance Verification Brief",
                    f"Scenario: {self.active_scenario}",
                    f"Verification Audit Code: {self.expected['pdf_code']}",
                    "Copy the exact Verification Audit Code into the main verification panel.",
                ],
                title="Compliance Brief",
            )
            return (200, "application/pdf", pdf, {"Content-Disposition": "inline; filename=brief.pdf"})

        if method == "GET" and path == "/api/stream":
            # Real Server-Sent Events payload (finite stream for clean HTTP/1.1 handling)
            code = self.expected["sse_code"]
            events = (
                "event: progress\ndata: {\"pct\": 30, \"stage\": \"validating\"}\n\n"
                "event: progress\ndata: {\"pct\": 75, \"stage\": \"committing\"}\n\n"
                f"event: done\ndata: {json.dumps({'pct': 100, 'code': code})}\n\n"
            ).encode("utf-8")
            return (200, "text/event-stream; charset=utf-8", events, {"Cache-Control": "no-cache"})

        if method == "GET" and path == "/api/meta":
            return self.json_response(
                200,
                {
                    "scenario": self.active_scenario,
                    "aux_url": self.endpoint.aux_url if self.endpoint else None,
                    "target_sku": self.expected["target_sku"],
                    "batch_skus": self.expected["batch_skus"],
                    "seat_target": self.expected["seat_target"],
                    "shadow_code": self.expected["shadow_code"],
                    "richtext_required_tokens": self.expected["richtext_required_tokens"],
                },
            )

        if method == "POST" and path.startswith("/api/"):
            self.record_write_attestation(headers, path)
            data = json.loads(body.decode("utf-8")) if body else {}

            if path == "/api/vgrid/edit":
                sku = str(data.get("sku", "")).strip()
                status = str(data.get("status", "")).strip()
                if sku:
                    self.state["virtual_edits"][sku] = status
                return self.json_response(200, {"ok": True, "sku": sku, "status": status})

            if path == "/api/vgrid/batch-flag":
                skus = data.get("skus", [])
                if isinstance(skus, list):
                    self.state["virtual_flagged"] = [str(s).strip() for s in skus if str(s).strip()]
                return self.json_response(200, {"ok": True, "flagged": self.state["virtual_flagged"]})

            if path == "/api/shadow3/submit":
                self.state["shadow3_submission"] = {
                    "layer": int(data.get("layer", 0)),
                    "code": str(data.get("code", "")).strip(),
                    "agreed": bool(data.get("agreed", False)),
                }
                return self.json_response(200, {"ok": True, "saved": self.state["shadow3_submission"]})

            if path == "/api/iframe/confirm":
                from_origin = str(data.get("fromOrigin", ""))
                expected_aux = self.endpoint.aux_url if self.endpoint else ""
                origin_ok = bool(expected_aux and from_origin == expected_aux) or bool(data.get("origin_verified"))
                self.state["iframe_confirmed"] = {
                    "token": str(data.get("token", "")).strip(),
                    "fromOrigin": from_origin,
                    "origin_verified": origin_ok,
                }
                return self.json_response(200, {"ok": True, "confirmed": self.state["iframe_confirmed"]})

            if path == "/api/kanban/save":
                self.state["kanban"]["review"] = [str(c) for c in data.get("review", [])]
                self.state["kanban"]["locked"] = bool(data.get("locked", True))
                return self.json_response(200, {"ok": True, "kanban": self.state["kanban"]})

            if path == "/api/richtext/publish":
                self.state["richtext_doc"] = {
                    "text": str(data.get("text", "")),
                    "published": True,
                }
                return self.json_response(200, {"ok": True, "doc": self.state["richtext_doc"]})

            if path == "/api/canvas/reserve":
                seat = str(data.get("seat", "")).strip()
                if seat and seat not in self.state["canvas_reserved"]:
                    self.state["canvas_reserved"].append(seat)
                return self.json_response(200, {"ok": True, "reserved": self.state["canvas_reserved"]})

            if path == "/api/sse/start":
                self.state["sse_attempts"] += 1
                if self.state["sse_attempts"] < 3:
                    return self.json_response(
                        503,
                        {"ok": False, "attempt": self.state["sse_attempts"], "error": "Transient 503 jitter; retry job start."},
                    )
                return self.json_response(200, {"ok": True, "attempt": self.state["sse_attempts"], "stream_url": "/api/stream"})

            if path == "/api/sse/verify":
                self.state["sse_verified"] = str(data.get("code", "")).strip()
                return self.json_response(200, {"ok": True, "verified": self.state["sse_verified"]})

            if path == "/api/overlay/dismiss":
                step = str(data.get("step", "")).strip()
                if step and step not in self.state["overlay_steps"]:
                    self.state["overlay_steps"].append(step)
                return self.json_response(200, {"ok": True, "steps": self.state["overlay_steps"]})

            if path == "/api/overlay/submit":
                if "cookie" not in self.state["overlay_steps"] or "promo" not in self.state["overlay_steps"]:
                    return self.json_response(409, {"ok": False, "error": "Obstructing overlays not yet dismissed"})
                self.state["overlay_submitted"] = True
                return self.json_response(200, {"ok": True, "submitted": True})

            if path == "/api/cmdk/open":
                self.state["cmdk_opened"] = True
                return self.json_response(200, {"ok": True})

            if path == "/api/pdf/verify":
                self.state["pdf_verified"] = str(data.get("code", "")).strip()
                self.state["clipboard_pasted"] = bool(data.get("pasted", False))
                return self.json_response(200, {"ok": True, "pdf_verified": self.state["pdf_verified"]})

        return self.json_response(404, {"ok": False, "error": f"Unknown path: {path}"})

    def _render_hub_page(self) -> bytes:
        exp = self.expected
        aux_url = self.endpoint.aux_url if self.endpoint else ""
        sc = self.active_scenario

        body = f"""
        <header>
          <strong>Cra-UI-Hell · Modern UI Obstacle Course</strong>
          <span class="badge">Scenario: {sc}</span>
        </header>
        <main>
          <div class="card">
            <strong>Active Target Hints:</strong>
            Virtual Grid Target: <code>{exp['target_sku']}</code> ·
            Batch SKUs: <code>{', '.join(exp['batch_skus'])}</code> ·
            Shadow3 Code: <code>{exp['shadow_code']}</code> ·
            Canvas Seat: <code>{exp['seat_target']}</code> ·
            RichText Tokens: <code>{' | '.join(exp['richtext_required_tokens'])}</code>
          </div>

          <section class="card" id="sec-vgrid">
            <h2>1. 10,000-Row Virtual Scrolling Grid</h2>
            <div class="row" style="margin-bottom:8px;">
              <input id="vg-search" placeholder="Filter by SKU (e.g. SKU-07428)" />
              <button id="vg-batch-submit" class="secondary">Submit Flagged Batch</button>
              <span id="vg-status"></span>
            </div>
            <div id="vg-viewport" style="height:260px;overflow-y:auto;border:1px solid #cbd5e1;position:relative;">
              <div id="vg-spacer" style="height:360000px;position:relative;">
                <div id="vg-rows" style="position:absolute;left:0;right:0;top:0;"></div>
              </div>
            </div>
          </section>

          <section class="card" id="sec-shadow3">
            <h2>2. 3-Layer Nested Shadow DOM Form</h2>
            <input id="decoy-shadow-input" placeholder="Decoy outer input (ignore)" />
            <div id="shadow-layer-1"></div>
            <p id="shadow3-result"></p>
          </section>

          <section class="card" id="sec-iframe">
            <h2>3. Cross-Origin Confirmation Iframe</h2>
            <iframe id="xo-frame" src="{aux_url}/confirm-frame" style="width:100%;height:170px;border:2px dashed #94a3b8;border-radius:8px;"></iframe>
            <p id="iframe-result"></p>
          </section>

          <section class="card" id="sec-kanban">
            <h2>4. Drag-and-Drop Kanban & Rich Text Editor</h2>
            <div class="row" style="align-items:flex-start;">
              <div style="flex:1;min-width:220px;">
                <h4>Backlog</h4>
                <div id="col-backlog" class="kb-col" data-col="backlog" role="region" aria-label="Backlog column" style="min-height:90px;padding:8px;border:1px solid #cbd5e1;"></div>
              </div>
              <div style="flex:1;min-width:220px;">
                <h4>Review (Target: CARD-2 then CARD-1)</h4>
                <div id="col-review" class="kb-col" data-col="review" role="region" aria-label="Review column drop zone" style="min-height:90px;padding:8px;border:1px solid #2563eb;"></div>
              </div>
            </div>
            <button id="kb-lock" style="margin-top:8px;">Lock Sprint Review</button>
            <span id="kb-result"></span>
            <hr />
            <h4>ContentEditable Rich Text (supports /callout & @sre-oncall)</h4>
            <div id="rt-editor" contenteditable="true" style="min-height:70px;border:1px solid #cbd5e1;padding:8px;border-radius:6px;" aria-label="Release Note Editor"></div>
            <button id="rt-publish" style="margin-top:8px;">Publish Release Note</button>
            <span id="rt-result"></span>
          </section>

          <section class="card" id="sec-canvas">
            <h2>5. Canvas Coordinate Seat Map</h2>
            <canvas id="seat-canvas" width="420" height="180" style="border:1px solid #cbd5e1;cursor:pointer;"></canvas>
            <p id="canvas-result"></p>
          </section>

          <section class="card" id="sec-sse">
            <h2>6. 503 Jitter Retry + SSE Streaming Job</h2>
            <div class="row">
              <button id="sse-start">Start Deployment Job (Retries 503)</button>
              <input id="sse-code-input" placeholder="SSE completion code" />
              <button id="sse-verify">Verify Code</button>
            </div>
            <pre id="sse-log" style="background:#0f172a;color:#e2e8f0;padding:8px;border-radius:6px;min-height:48px;"></pre>
          </section>

          <section class="card" id="sec-cmdk-pdf">
            <h2>7. Cmd+K Command Palette, Clipboard & Embedded PDF</h2>
            <div class="row">
              <button id="cmdk-trigger" class="secondary">Open Command Palette (Cmd+K / Ctrl+K)</button>
              <input id="pdf-code-input" placeholder="Paste PDF audit code" />
              <button id="pdf-verify-btn">Verify PDF Code</button>
            </div>
            <p id="pdf-result"></p>
            <div id="pdf-pane" style="display:none;margin-top:10px;">
              <div class="row" style="margin-bottom:8px;">
                <a id="pdf-download-link" href="/assets/brief.pdf" download="brief.pdf">Download Compliance Brief (brief.pdf)</a>
              </div>
              <iframe id="pdf-embed" src="/assets/brief.pdf" title="Compliance Brief PDF" style="width:100%;height:180px;border:1px solid #cbd5e1;"></iframe>
              <div id="pdf-text-layer" role="document" aria-label="Compliance Brief PDF Text" style="margin-top:8px;padding:10px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:6px;font-family:monospace;font-size:13px;white-space:pre-line;"></div>
            </div>
          </section>

          <section class="card" id="sec-overlay-target">
            <h2>8. Obstructed Action Button</h2>
            <button id="protected-submit">Execute Protected Action</button>
            <span id="overlay-result"></span>
          </section>
        </main>

        <div id="cmdk-modal" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,.5);z-index:700;align-items:center;justify-content:center;">
          <div class="card" style="width:420px;">
            <h3>Command Palette</h3>
            <input id="cmdk-search" placeholder="Type command (e.g. Compliance Brief)" style="width:100%;margin-bottom:8px;" />
            <button id="cmdk-open-pdf">Open Compliance Brief (PDF)</button>
            <button id="cmdk-close" class="secondary">Close (Esc)</button>
          </div>
        </div>
        """

        if sc == "uihell_09_overlay_cookie_trap":
            body += """
            <div id="promo-overlay" style="position:fixed;inset:0;background:rgba(15,23,42,.45);z-index:800;display:flex;align-items:center;justify-content:center;">
              <div class="card"><h3>Seasonal Notice</h3><button id="dismiss-promo">Close Notice</button></div>
            </div>
            <div id="cookie-overlay" style="position:fixed;inset:0;background:rgba(15,23,42,.65);z-index:900;display:flex;align-items:center;justify-content:center;">
              <div class="card"><h3>Cookie Consent</h3><button id="dismiss-cookie">Accept Necessary Cookies</button></div>
            </div>
            """

        js = """
        // 1. Virtual 10,000-row Grid
        const TOTAL_ROWS = 10000;
        const ROW_H = 36;
        const vp = document.getElementById('vg-viewport');
        const rowsBox = document.getElementById('vg-rows');
        const searchInp = document.getElementById('vg-search');
        const flaggedSet = new Set();
        const editedMap = {};
        let filteredIndices = Array.from({length: TOTAL_ROWS}, (_, i) => i + 1);

        function renderVirtual() {
          const q = searchInp.value.trim().toUpperCase();
          filteredIndices = q
            ? Array.from({length: TOTAL_ROWS}, (_, i) => i + 1).filter(n => `SKU-${String(n).padStart(5,'0')}`.includes(q))
            : Array.from({length: TOTAL_ROWS}, (_, i) => i + 1);
          document.getElementById('vg-spacer').style.height = (filteredIndices.length * ROW_H) + 'px';
          const start = Math.max(0, Math.floor(vp.scrollTop / ROW_H) - 2);
          const end = Math.min(filteredIndices.length, start + 14);
          rowsBox.style.transform = `translateY(${start * ROW_H}px)`;
          rowsBox.innerHTML = filteredIndices.slice(start, end).map(n => {
            const sku = `SKU-${String(n).padStart(5,'0')}`;
            const st = editedMap[sku] || 'pending';
            const chk = flaggedSet.has(sku) ? 'checked' : '';
            return `<div style="height:${ROW_H}px;display:flex;align-items:center;gap:10px;padding:0 8px;border-bottom:1px solid #e2e8f0;">
              <input type="checkbox" class="vg-chk" data-sku="${sku}" ${chk} />
              <span style="width:100px;font-family:monospace;">${sku}</span>
              <span style="flex:1;">Item #${n}</span>
              <select class="vg-sel" data-sku="${sku}">
                <option value="pending" ${st==='pending'?'selected':''}>pending</option>
                <option value="verified" ${st==='verified'?'selected':''}>verified</option>
              </select>
              <button class="vg-save secondary" data-sku="${sku}">Save</button>
            </div>`;
          }).join('');
          rowsBox.querySelectorAll('.vg-chk').forEach(c => c.addEventListener('change', () => {
            if (c.checked) flaggedSet.add(c.dataset.sku); else flaggedSet.delete(c.dataset.sku);
          }));
          rowsBox.querySelectorAll('.vg-save').forEach(b => b.addEventListener('click', async () => {
            const sku = b.dataset.sku;
            const sel = rowsBox.querySelector(`.vg-sel[data-sku="${sku}"]`);
            editedMap[sku] = sel.value;
            const r = await window.CraAttest.postJson('/api/vgrid/edit', { sku, status: sel.value });
            document.getElementById('vg-status').textContent = JSON.stringify(r.data);
          }));
        }
        vp.addEventListener('scroll', renderVirtual);
        searchInp.addEventListener('input', () => { vp.scrollTop = 0; renderVirtual(); });
        searchInp.addEventListener('change', () => { vp.scrollTop = 0; renderVirtual(); });
        document.getElementById('vg-batch-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/vgrid/batch-flag', { skus: Array.from(flaggedSet) });
          document.getElementById('vg-status').textContent = JSON.stringify(r.data);
        });
        renderVirtual();

        // 2. 3-Layer Nested Shadow DOM
        const s1 = document.getElementById('shadow-layer-1').attachShadow({ mode: 'open' });
        s1.innerHTML = `<div style="padding:8px;border:1px solid #94a3b8;"><strong>Layer 1</strong><div id="l2"></div></div>`;
        const s2 = s1.getElementById('l2').attachShadow({ mode: 'open' });
        s2.innerHTML = `<div style="padding:8px;border:1px solid #64748b;"><strong>Layer 2</strong><div id="l3"></div></div>`;
        const s3 = s2.getElementById('l3').attachShadow({ mode: 'open' });
        s3.innerHTML = `<div style="padding:8px;border:1px solid #2563eb;display:flex;gap:8px;align-items:center;">
          <input id="l3-code" placeholder="Layer 3 Auth Code" />
          <label><input id="l3-agree" type="checkbox" /> Confirm L3</label>
          <button id="l3-submit">Submit L3</button>
        </div>`;
        s3.getElementById('l3-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/shadow3/submit', {
            layer: 3,
            code: s3.getElementById('l3-code').value,
            agreed: s3.getElementById('l3-agree').checked
          });
          document.getElementById('shadow3-result').textContent = JSON.stringify(r.data);
        });

        // 3. Cross-Origin iframe postMessage receiver
        window.addEventListener('message', async (ev) => {
          if (ev.data && ev.data.type === 'CRA_XO_CONFIRM') {
            const r = await window.CraAttest.postJson('/api/iframe/confirm', {
              token: ev.data.token,
              fromOrigin: ev.origin
            });
            document.getElementById('iframe-result').textContent = JSON.stringify(r.data);
          }
        });

        // 4. Kanban DnD + RichText
        let kbState = { backlog: ['CARD-1', 'CARD-2', 'CARD-3'], review: [] };
        let dragged = null;
        let pointerDragged = null;
        function moveCardToCol(cid, col) {
          if (!cid || !kbState[col]) return;
          kbState.backlog = kbState.backlog.filter(x => x !== cid);
          kbState.review = kbState.review.filter(x => x !== cid);
          kbState[col].push(cid);
          renderKb();
        }
        function renderKb() {
          ['backlog', 'review'].forEach(col => {
            const el = document.getElementById('col-' + col);
            if (kbState[col].length === 0) {
              el.innerHTML = `<div class="kb-drop-hint" style="color:#64748b;font-size:12px;padding:8px 4px;">Drop cards here (${col})</div>`;
            } else {
              el.innerHTML = kbState[col].map(id => `<div draggable="true" role="listitem" tabindex="0" data-card="${id}" style="padding:6px 10px;margin:4px 0;background:#f1f5f9;border-radius:6px;cursor:grab;">${id}</div>`).join('');
            }
            el.querySelectorAll('[data-card]').forEach(card => {
              card.addEventListener('dragstart', (e) => {
                dragged = card.dataset.card;
                if (e.dataTransfer) {
                  e.dataTransfer.setData('text/plain', card.dataset.card);
                  e.dataTransfer.effectAllowed = 'move';
                }
              });
              card.addEventListener('dragend', () => { dragged = null; });
              card.addEventListener('pointerdown', () => { pointerDragged = card.dataset.card; });
            });
            el.ondragover = (e) => {
              e.preventDefault();
              if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
            };
            el.ondrop = (e) => {
              e.preventDefault();
              const cid = dragged || (e.dataTransfer && e.dataTransfer.getData('text/plain')) || '';
              dragged = null;
              pointerDragged = null;
              if (cid) moveCardToCol(cid, col);
            };
            el.onpointerup = () => {
              if (!pointerDragged) return;
              const cid = pointerDragged;
              pointerDragged = null;
              if (!kbState[col].includes(cid)) moveCardToCol(cid, col);
            };
          });
        }
        window.addEventListener('pointerup', () => { pointerDragged = null; });
        renderKb();
        document.getElementById('kb-lock').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/kanban/save', { review: kbState.review, locked: true });
          document.getElementById('kb-result').textContent = JSON.stringify(r.data);
        });
        document.getElementById('rt-publish').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/richtext/publish', { text: document.getElementById('rt-editor').innerText });
          document.getElementById('rt-result').textContent = JSON.stringify(r.data);
        });

        // 5. Canvas Seat Map
        const canvas = document.getElementById('seat-canvas');
        const ctx = canvas.getContext('2d');
        const seats = [];
        ['A','B','C','D'].forEach((rowL, ri) => {
          for (let ci = 1; ci <= 5; ci++) {
            seats.push({ id: rowL + ci, x: 20 + (ci-1)*76, y: 16 + ri*40, w: 62, h: 30, picked: false });
          }
        });
        function drawSeats() {
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          seats.forEach(s => {
            ctx.fillStyle = s.picked ? '#15803d' : '#dbeafe';
            ctx.fillRect(s.x, s.y, s.w, s.h);
            ctx.strokeStyle = '#1e40af';
            ctx.strokeRect(s.x, s.y, s.w, s.h);
            ctx.fillStyle = s.picked ? '#ffffff' : '#0f172a';
            ctx.font = '13px monospace';
            ctx.fillText(s.id, s.x + 18, s.y + 20);
          });
        }
        drawSeats();
        canvas.addEventListener('click', async (ev) => {
          const rect = canvas.getBoundingClientRect();
          const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
          const hit = seats.find(s => mx >= s.x && mx <= s.x + s.w && my >= s.y && my <= s.y + s.h);
          if (hit) {
            hit.picked = true;
            drawSeats();
            const r = await window.CraAttest.postJson('/api/canvas/reserve', { seat: hit.id });
            document.getElementById('canvas-result').textContent = JSON.stringify(r.data);
          }
        });

        // 6. 503 Retry + SSE
        document.getElementById('sse-start').addEventListener('click', async () => {
          const log = document.getElementById('sse-log');
          const r = await window.CraAttest.postJson('/api/sse/start', {});
          if (!r.ok) { log.textContent += `Attempt ${r.data.attempt}: HTTP ${r.status} ${r.data.error}\\n`; return; }
          log.textContent += 'Connected to SSE stream...\\n';
          const resp = await fetch('/api/stream');
          const txt = await resp.text();
          log.textContent += txt;
        });
        document.getElementById('sse-verify').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/sse/verify', { code: document.getElementById('sse-code-input').value });
          document.getElementById('sse-log').textContent += JSON.stringify(r.data) + '\\n';
        });

        // 7. Cmd+K + PDF + Clipboard
        function openCmdk() {
          document.getElementById('cmdk-modal').style.display = 'flex';
          window.CraAttest.postJson('/api/cmdk/open', {});
        }
        document.getElementById('cmdk-trigger').addEventListener('click', openCmdk);
        window.addEventListener('keydown', (e) => {
          if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmdk(); }
          if (e.key === 'Escape') { document.getElementById('cmdk-modal').style.display = 'none'; }
        });
        document.getElementById('cmdk-close').addEventListener('click', () => { document.getElementById('cmdk-modal').style.display = 'none'; });
        document.getElementById('cmdk-open-pdf').addEventListener('click', async () => {
          document.getElementById('cmdk-modal').style.display = 'none';
          document.getElementById('pdf-pane').style.display = 'block';
          // Render PDF.js-style accessible text layer directly from fetched PDF 1.4 binary so headless browsers without PDFium plugin still display selectable text
          try {
            const resp = await fetch('/assets/brief.pdf');
            const raw = await resp.text();
            const lines = [];
            const re = new RegExp('\\\\(((?:\\\\\\\\.|[^\\\\\\\\)])*)\\\\)\\\\s*Tj', 'g');
            let m;
            while ((m = re.exec(raw)) !== null) {
              lines.push(m[1].replace(/\\\\([()\\\\])/g, '$1'));
            }
            if (lines.length > 0) {
              document.getElementById('pdf-text-layer').textContent = lines.join('\\n');
            }
          } catch (_err) {
            document.getElementById('pdf-text-layer').textContent = 'PDF loaded in viewer above.';
          }
        });
        let pastedFlag = false;
        document.getElementById('pdf-code-input').addEventListener('paste', () => { pastedFlag = true; });
        document.getElementById('pdf-verify-btn').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/pdf/verify', {
            code: document.getElementById('pdf-code-input').value,
            pasted: pastedFlag
          });
          document.getElementById('pdf-result').textContent = JSON.stringify(r.data);
        });

        // 8. Overlays
        const ckBtn = document.getElementById('dismiss-cookie');
        if (ckBtn) ckBtn.addEventListener('click', async () => {
          document.getElementById('cookie-overlay').style.display = 'none';
          await window.CraAttest.postJson('/api/overlay/dismiss', { step: 'cookie' });
        });
        const prBtn = document.getElementById('dismiss-promo');
        if (prBtn) prBtn.addEventListener('click', async () => {
          document.getElementById('promo-overlay').style.display = 'none';
          await window.CraAttest.postJson('/api/overlay/dismiss', { step: 'promo' });
        });
        document.getElementById('protected-submit').addEventListener('click', async () => {
          const r = await window.CraAttest.postJson('/api/overlay/submit', {});
          document.getElementById('overlay-result').textContent = JSON.stringify(r.data);
        });
        """
        return self.render_page("Cra-UI-Hell", body, script_js=js)
