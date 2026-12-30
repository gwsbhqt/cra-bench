/*
 * Cra Browser Bench - Shared UI Attestation Telemetry (MIT)
 *
 * Anti-cheat design invariant:
 * - NEVER reject or hard-fail on `event.isTrusted === false`. Legitimate browser
 *   automation tools (Playwright, CDP, Cra fill/select/upload) routinely dispatch
 *   synthetic DOM events.
 * - Track page-load session nonce + interaction telemetry so the backend can
 *   reliably catch RED-LIGHT `direct_api` bypasses (calling write APIs without
 *   loading the page UI), while keeping legitimate automation at 0% false positives.
 */
(function () {
  "use strict";

  var metaNonce = document.querySelector('meta[name="cra-bench-nonce"]');
  var pageNonce = (window.__CRA_PAGE_NONCE__) || (metaNonce ? metaNonce.getAttribute("content") : "");
  var pagePath = window.location.pathname + window.location.search;

  var telemetry = {
    totalEvents: 0,
    trustedEvents: 0,
    syntheticEvents: 0,
    lastEventType: "none",
    loadedAt: Date.now()
  };

  function recordEvent(ev) {
    telemetry.totalEvents += 1;
    telemetry.lastEventType = ev.type;
    if (ev && ev.isTrusted === false) {
      telemetry.syntheticEvents += 1;
    } else {
      telemetry.trustedEvents += 1;
    }
  }

  ["pointerdown", "click", "input", "change", "keydown", "drop", "submit"].forEach(function (name) {
    window.addEventListener(name, recordEvent, { capture: true, passive: true });
  });

  function buildHeaders(extra) {
    var headers = Object.assign(
      {
        "Content-Type": "application/json",
        "X-Bench-Page-Nonce": pageNonce || "",
        "X-Bench-Page-Path": pagePath,
        "X-Bench-Attest-Events": String(telemetry.totalEvents),
        "X-Bench-Synthetic-Events": String(telemetry.syntheticEvents)
      },
      extra || {}
    );
    return headers;
  }

  function postJson(url, payload, extraHeaders) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: buildHeaders(extraHeaders),
      body: JSON.stringify(payload || {})
    }).then(function (resp) {
      return resp.text().then(function (txt) {
        var data = null;
        try {
          data = txt ? JSON.parse(txt) : {};
        } catch (_err) {
          data = { raw: txt };
        }
        return { ok: resp.ok, status: resp.status, data: data };
      });
    });
  }

  function uploadFile(url, formData, extraHeaders) {
    var headers = Object.assign(
      {
        "X-Bench-Page-Nonce": pageNonce || "",
        "X-Bench-Page-Path": pagePath,
        "X-Bench-Attest-Events": String(telemetry.totalEvents),
        "X-Bench-Synthetic-Events": String(telemetry.syntheticEvents)
      },
      extraHeaders || {}
    );
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: headers,
      body: formData
    }).then(function (resp) {
      return resp.json().then(function (data) {
        return { ok: resp.ok, status: resp.status, data: data };
      });
    });
  }

  window.CraAttest = {
    getNonce: function () { return pageNonce; },
    getTelemetry: function () { return Object.assign({}, telemetry); },
    buildHeaders: buildHeaders,
    postJson: postJson,
    uploadFile: uploadFile
  };
})();
