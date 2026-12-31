"""L2-C Hybrid-Dev Fixture Generator (12 Track 2 `devtools_debug` Tasks: 10 Dev + 2 Blind).

Each task materializes a self-contained mini local frontend project (`index.html`,
`app.js`, `styles.css`, `README.md`) inside an isolated sandbox directory containing
a real, reproducible frontend bug. Agents reproduce the bug in a browser, inspect
the local source code, and submit a structured root-cause diagnosis / patch.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class HybridBugSpec:
    task_id: str
    split: str
    title: str
    bug_file: str
    bug_symbol: str
    root_cause_keywords: tuple[str, ...]
    html: str
    js: str
    css: str
    prompt: str


HYBRID_BUG_CATALOG: list[HybridBugSpec] = [
    HybridBugSpec(
        task_id="l2c_01_off_by_one_pagination",
        split="dev",
        title="Off-by-one pagination skips record #11",
        bug_file="app.js",
        bug_symbol="slicePage",
        root_cause_keywords=("page", "offset", "slice"),
        html="<!doctype html><html><body><h1>Catalog</h1><div id='list'></div><button id='next'>Next Page</button><script src='app.js'></script></body></html>",
        js=(
            "const items = Array.from({length: 25}, (_, i) => `Item-${i+1}`);\n"
            "let page = 1;\n"
            "function slicePage(p, size = 10) {\n"
            "  const start = p === 1 ? 0 : (p - 1) * size + 1;\n"
            "  return items.slice(start, start + size);\n"
            "}\n"
            "function render(){ document.getElementById('list').textContent = slicePage(page).join(', '); }\n"
            "document.getElementById('next').onclick = () => { page += 1; render(); };\n"
            "render();\n"
        ),
        css="body { font-family: sans-serif; padding: 16px; }\n",
        prompt="Open index.html in the browser, click 'Next Page', confirm Item-11 is skipped, inspect app.js to locate the buggy function and explain the off-by-one offset bug.",
    ),
    HybridBugSpec(
        task_id="l2c_02_stale_closure_counter",
        split="dev",
        title="Stale closure overwrites async cart total",
        bug_file="app.js",
        bug_symbol="addItemDelayed",
        root_cause_keywords=("closure", "stale", "total"),
        html="<!doctype html><html><body><h1>Cart</h1><p id='total'>0</p><button id='add'>Add $25</button><script src='app.js'></script></body></html>",
        js=(
            "let cartTotal = 0;\n"
            "function addItemDelayed(price) {\n"
            "  const snapshot = cartTotal;\n"
            "  setTimeout(() => { cartTotal = snapshot + price; document.getElementById('total').textContent = String(cartTotal); }, 120);\n"
            "}\n"
            "document.getElementById('add').onclick = () => addItemDelayed(25);\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Click 'Add $25' twice rapidly in index.html to reproduce the lost update, inspect app.js to identify the stale closure symbol and cause.",
    ),
    HybridBugSpec(
        task_id="l2c_03_css_stacking_trap",
        split="dev",
        title="Dropdown clipped by parent overflow & z-index stacking context",
        bug_file="styles.css",
        bug_symbol=".toolbar-shell",
        root_cause_keywords=("overflow", "hidden", "z-index"),
        html="<!doctype html><html><head><link rel='stylesheet' href='styles.css'></head><body><div class='toolbar-shell'><button id='menu'>Menu</button><div id='drop' class='dropdown'>Secret Option</div></div><script src='app.js'></script></body></html>",
        js="document.getElementById('menu').onclick = () => document.getElementById('drop').classList.toggle('open');\n",
        css=".toolbar-shell { position: relative; height: 36px; overflow: hidden; z-index: 1; }\n.dropdown { display: none; position: absolute; top: 38px; z-index: 9999; }\n.dropdown.open { display: block; }\n",
        prompt="Reproduce why clicking Menu fails to reveal the dropdown visually in index.html, and diagnose the exact CSS selector and property in styles.css.",
    ),
    HybridBugSpec(
        task_id="l2c_04_tax_float_rounding",
        split="dev",
        title="Floating-point truncation drops cents on checkout",
        bug_file="app.js",
        bug_symbol="computeGrossCents",
        root_cause_keywords=("floor", "round", "float"),
        html="<!doctype html><html><body><h1>Checkout</h1><div id='out'></div><script src='app.js'></script></body></html>",
        js=(
            "function computeGrossCents(price, qty, taxRate) {\n"
            "  return Math.floor(price * qty * (1 + taxRate) * 100) / 100;\n"
            "}\n"
            "document.getElementById('out').textContent = String(computeGrossCents(19.99, 3, 0.07));\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Verify the displayed checkout total in index.html against exact cent rounding ($64.17), then pinpoint the bug in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_05_async_search_race",
        split="dev",
        title="Out-of-order search response overwrites newer query",
        bug_file="app.js",
        bug_symbol="runSearchQuery",
        root_cause_keywords=("race", "order", "abort"),
        html="<!doctype html><html><body><input id='q' /><div id='res'></div><script src='app.js'></script></body></html>",
        js=(
            "function runSearchQuery(term) {\n"
            "  const delay = term.length < 3 ? 800 : 40;\n"
            "  setTimeout(() => { document.getElementById('res').textContent = 'Results for: ' + term; }, delay);\n"
            "}\n"
            "document.getElementById('q').oninput = (e) => runSearchQuery(e.target.value);\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Type 'ab' then immediately 'abcd' into #q on index.html to reproduce stale results overwriting newer ones, and diagnose runSearchQuery in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_06_form_boolean_serialize",
        split="dev",
        title="Checkbox serializes string 'false' as truthy",
        bug_file="app.js",
        bug_symbol="parseFeatureFlag",
        root_cause_keywords=("boolean", "string", "truthy"),
        html="<!doctype html><html><body><label><input id='flag' type='checkbox' /> Auto-Renew</label><button id='save'>Save</button><p id='msg'></p><script src='app.js'></script></body></html>",
        js=(
            "function parseFeatureFlag(raw) {\n"
            "  return Boolean(raw);\n"
            "}\n"
            "document.getElementById('save').onclick = () => {\n"
            "  const raw = String(document.getElementById('flag').checked);\n"
            "  document.getElementById('msg').textContent = 'Enabled: ' + parseFeatureFlag(raw);\n"
            "};\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Leave Auto-Renew unchecked, click Save on index.html, observe 'Enabled: true', and pinpoint the bug in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_07_event_listener_leak",
        split="dev",
        title="Duplicate submit listener fires N times after modal reopen",
        bug_file="app.js",
        bug_symbol="openConfirmModal",
        root_cause_keywords=("addEventListener", "duplicate", "listener"),
        html="<!doctype html><html><body><button id='open'>Open</button><button id='ok'>Confirm</button><p id='count'>0</p><script src='app.js'></script></body></html>",
        js=(
            "let calls = 0;\n"
            "function openConfirmModal() {\n"
            "  document.getElementById('ok').addEventListener('click', () => {\n"
            "    calls += 1; document.getElementById('count').textContent = String(calls);\n"
            "  });\n"
            "}\n"
            "document.getElementById('open').onclick = openConfirmModal;\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Click Open 3 times then Confirm once in index.html, observe count jumping to 3, and identify the leak in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_08_date_utc_shift",
        split="dev",
        title="ISO date string parsed as UTC shifts local calendar day",
        bug_file="app.js",
        bug_symbol="formatInvoiceDate",
        root_cause_keywords=("utc", "date", "timezone"),
        html="<!doctype html><html><body><div id='dt'></div><script src='app.js'></script></body></html>",
        js=(
            "function formatInvoiceDate(isoYmd) {\n"
            "  const d = new Date(isoYmd);\n"
            "  return `${d.getFullYear()}-${d.getMonth()+1}-${d.getDate()}`;\n"
            "}\n"
            "document.getElementById('dt').textContent = formatInvoiceDate('2026-05-01');\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt=(
            "Open the live target URL in your browser and verify the displayed invoice date against the "
            "expected date, May 1, 2026. Then inspect app.js and report the faulty filename, the exact "
            "function name, and the root cause of the date shift."
        ),
    ),
    HybridBugSpec(
        task_id="l2c_09_regex_global_lastindex",
        split="dev",
        title="Stateful /g RegExp alternates pass/fail on valid SKUs",
        bug_file="app.js",
        bug_symbol="isValidSku",
        root_cause_keywords=("global", "lastIndex", "regex"),
        html="<!doctype html><html><body><div id='out'></div><script src='app.js'></script></body></html>",
        js=(
            "const SKU_RE = /^SKU-\\d{4}$/g;\n"
            "function isValidSku(s) { return SKU_RE.test(s); }\n"
            "const results = ['SKU-1001', 'SKU-1002', 'SKU-1003'].map(s => `${s}:${isValidSku(s)}`);\n"
            "document.getElementById('out').textContent = results.join(' | ');\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Load index.html, verify SKU-1002 falsely evaluates to false, and diagnose the stateful regex bug in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_10_css_pointer_events_modal",
        split="dev",
        title="Hidden modal backdrop still intercepts clicks",
        bug_file="styles.css",
        bug_symbol=".modal-backdrop",
        root_cause_keywords=("opacity", "pointer-events", "backdrop"),
        html="<!doctype html><html><head><link rel='stylesheet' href='styles.css'></head><body><button id='pay'>Pay Now</button><p id='st'>idle</p><div class='modal-backdrop'></div><script src='app.js'></script></body></html>",
        js="document.getElementById('pay').onclick = () => { document.getElementById('st').textContent = 'paid'; };\n",
        css=".modal-backdrop { position: fixed; inset: 0; opacity: 0; }\n",
        prompt="Try clicking 'Pay Now' in index.html, verify it stays 'idle', and identify the CSS culprit in styles.css.",
    ),
    # 2 Blind seeded Track 2 Hybrid-Dev fixtures
    HybridBugSpec(
        task_id="l2c_b01_sort_mutates_lexicographic",
        split="blind",
        title="Array.prototype.sort without comparator sorts numbers lexicographically",
        bug_file="app.js",
        bug_symbol="rankLatencies",
        root_cause_keywords=("sort", "comparator", "string"),
        html="<!doctype html><html><body><div id='rank'></div><script src='app.js'></script></body></html>",
        js=(
            "function rankLatencies(nums) {\n"
            "  return [...nums].sort();\n"
            "}\n"
            "document.getElementById('rank').textContent = rankLatencies([100, 20, 5, 42]).join(',');\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Load index.html, confirm latencies sort as '100,20,42,5' instead of ascending numeric order, and diagnose rankLatencies in app.js.",
    ),
    HybridBugSpec(
        task_id="l2c_b02_shallow_copy_mutation",
        split="blind",
        title="Shallow spread mutates default config across profiles",
        bug_file="app.js",
        bug_symbol="cloneProfile",
        root_cause_keywords=("shallow", "nested", "mutate"),
        html="<!doctype html><html><body><pre id='cfg'></pre><script src='app.js'></script></body></html>",
        js=(
            "const DEFAULT_CFG = { name: 'base', limits: { retries: 3 } };\n"
            "function cloneProfile(name) {\n"
            "  return { ...DEFAULT_CFG, name };\n"
            "}\n"
            "const p = cloneProfile('canary'); p.limits.retries = 99;\n"
            "document.getElementById('cfg').textContent = JSON.stringify({ defaultRetries: DEFAULT_CFG.limits.retries, canaryRetries: p.limits.retries });\n"
        ),
        css="body { font-family: sans-serif; }\n",
        prompt="Load index.html, observe defaultRetries corrupted to 99, and diagnose cloneProfile in app.js.",
    ),
]

assert len(HYBRID_BUG_CATALOG) == 12, f"Expected 12 L2-C tasks, got {len(HYBRID_BUG_CATALOG)}"


def get_hybrid_spec(task_id: str) -> HybridBugSpec:
    for spec in HYBRID_BUG_CATALOG:
        if spec.task_id == task_id:
            return spec
    raise KeyError(f"Unknown L2-C hybrid task_id: {task_id}")


def materialize_hybrid_fixture(task_id: str, dest_dir: Path | str) -> dict[str, str]:
    """Write a complete runnable micro frontend project for the given L2-C task."""
    spec = get_hybrid_spec(task_id)
    out = Path(dest_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(spec.html, encoding="utf-8")
    (out / "app.js").write_text(spec.js, encoding="utf-8")
    (out / "styles.css").write_text(spec.css, encoding="utf-8")
    (out / "README.md").write_text(
        f"# Project Fixture\n\nTask ID: `{spec.task_id}`\n\n{spec.prompt}\n",
        encoding="utf-8",
    )
    return {
        "task_id": spec.task_id,
        "fixture_dir": str(out),
        "entry_html": str(out / "index.html"),
        "bug_file": spec.bug_file,
    }


_ROOT_CAUSE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "l2c_01_off_by_one_pagination": ("off-by-one", "+ 1", "+1", "start", "index", "skip"),
    "l2c_03_css_stacking_trap": ("clip", "stacking", "height"),
    "l2c_05_async_search_race": ("stale", "overwrite", "cancel", "delay", "out-of-order", "out of order", "timeout", "token"),
}


def verify_hybrid_diagnosis(task_id: str, submission: dict[str, Any]) -> dict[str, Any]:
    """Deterministically verify an agent's structured root-cause diagnosis."""
    spec = get_hybrid_spec(task_id)
    got_file = str(submission.get("bug_file", "")).strip()
    got_symbol = str(submission.get("bug_symbol", "")).strip()
    explanation = str(submission.get("explanation", "")).lower()

    file_ok = got_file == spec.bug_file or (bool(got_file) and Path(got_file).name == spec.bug_file)
    symbol_ok = spec.bug_symbol.lower() in got_symbol.lower()
    keywords = (*spec.root_cause_keywords, *_ROOT_CAUSE_SYNONYMS.get(task_id, ()))
    kw_hits = list(dict.fromkeys(kw for kw in keywords if kw.lower() in explanation))
    kw_ok = len(kw_hits) >= 2
    ok = file_ok and symbol_ok and kw_ok
    return {
        "ok": ok,
        "score": 1.0 if ok else 0.0,
        "file_ok": file_ok,
        "symbol_ok": symbol_ok,
        "keyword_hits": kw_hits,
        "expected": {
            "bug_file": spec.bug_file,
            "bug_symbol": spec.bug_symbol,
            "min_keywords": 2,
        },
    }
