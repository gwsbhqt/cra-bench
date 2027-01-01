# Metrics & LLM-as-a-Judge Specification

Cra Browser Bench uses plain-language metrics designed to resist survivor bias, fast-fail gaming, peer-dependent score drift, and fail-open grading errors.

## 1. Anti-Gaming Design

Ranking contenders only by averages across **solved tasks** rewards contenders that solve a few trivial tasks quickly. Dividing raw elapsed time by solved count opens a **fast-fail loophole** where abandoning hard tasks immediately lowers numerator cost.

`cra-bench` closes both loopholes using frozen per-task ceilings and cold end-to-end wall-time billing.

## 2. Main Leaderboard Columns (Both Tracks Filtered to `seat_type == "main"`)

Every track (`general_web` and `devtools_debug`) renders a 7-column table derived strictly from `runs_verified.jsonl`:

| # | Column | Plain Meaning | Formula / Anti-Gaming Rule |
|---:|---|---|---|
| 1 | **Contender** | Canonical main seat (7 total: 4 `std` + 3 `repl`), labeled with tier & image mode | `os_core_5` / `local_ext_2` plus `[MCP Native Image Block]` or `[CLI Image Read +1 Turn]`. Cra ablation seats (3) render in a separate table. |
| 2 | **Mode** | Execution paradigm (`std` or `repl`) | Single-step atomic calls (`std`) vs persistent script/REPL orchestration (`repl`), sourced from `execution_mode` / `CONTENDER_SPECS`. |
| 3 | **Clean Pass Rate** | **Primary sort key**: share of valid tasks genuinely solved | `verified_passed / shared_valid_task_count`. `task_broken` runs are excluded from the denominator; `infra_error` and incomplete matrices are surfaced explicitly in `denominator_summary`. |
| 4 | **Cold E2E Wall Time / Solved\*** | Cold end-to-end wall time per solved task, amortizing failures | `(sum(pass_cold_e2e_s) + sum(fail_timeout_s)) / verified_passed`, where `cold_e2e_s = browser_boot_s + agent_wall_s` (falling back to `total_s` when splits are absent). |
| 5 | **Billed Tokens / Solved\*** | Equivalent input tokens per solved task (USD shown as side note) | Converts `input`, `cache_read`, `cache_write`, and `output` into equivalent input tokens. Failed runs are billed at `max(actual_effective_tokens, token_budget)` — frozen per task, **no peer-dependent `P90`**. |
| 6 | **Paired Efficiency vs Baseline** | Speed and token ratio on the **mutual pass intersection** | `contender_mean_on_intersection / baseline_mean_on_intersection` (default baseline: `cra_mcp_std`) with intersection count `n` and `paired_bootstrap_ratio_ci`. Never silently switches baseline when absent. |
| 7 | **Timeouts / Violations** | Hang stability and anti-cheat red-card count | `T:<timeout_count> · V:<red_violation_count>` |

Additional integrity guards:

- **`usage_missing` guard**: Completed runs with `turns > 0` and zero reported token usage (`input_tokens == 0 and output_tokens == 0`) are flagged `usage_missing=True` and excluded from cost efficiency calculations rather than awarding free `$0` / `0 tokens` cost. There is no runtime mid-turn token kill.
- **Repeated-run deduplication**: Multiple runs for the same `(task_id, contender)` are grouped deterministically rather than mixing `any(pass)` with pass-only averages.
- **Transparency flags**: Leaderboard JSON and Markdown headers explicitly emit `judge_calibrated` (default `false` until a golden set calibration passes) and `experimental_excluded` (true when only Phase 1 core local tasks are included).

## 3. SSOT Aggregation Contract

- All Markdown, HTML, and JSON reports are generated solely by `aggregate.py` reading `runs_verified.jsonl` in one direction.
- Every output embeds `ssot_input_sha256`.
- Reports cleanly separate **Track 1 (`general_web`)**, **Track 2 (`devtools_debug`)**, and **Ablation (`seat_type == "ablation"`)**.
- Only the externally configured `model_display_name` is rendered.

## 4. Dual-Track Grading & Fail-Closed Anti-Cheat

### Track A: Unified Pure Grader (`src/cra_bench/scoring/grader.py`) + Static Audit

- **Single authoritative grader**: Both online execution (`pi_driver.py`) and offline regrade (`regrade.py`) call `grade_task()` to evaluate all 118 Phase 1 core pure-local tasks (`l1a_ardia_anchor`, `l1a_cra_ui_hell`, `l1a_xinglan_workspace`, `l1a_vault_flow`, `l1a_devlab_debug`, `l1a_boss`, `l1a_apex`, `l2c_hybrid_dev`).
- **Hybrid-Dev integrity**: All 12 `l2c_hybrid_dev` fixtures in `suites/l2c_hybrid/fixtures.py` have spoiler `// BUG:`/`/* BUG: */` comments and giveaway `README.md` titles removed. `grade_task()` requires genuine browser interaction evidence (`browser_interaction_evidence`), rejecting pure local-file bypasses.
- **Text normalization**: `scoring/normalize.py` applies Unicode NFKC, punctuation canonicalization, whitespace collapse, and keyboard shortcut normalization. Every deterministic check preserves `{check, ok, expected, got, detail}` inside `check_details`.
- **Note on experimental external suites**: `l1b_webarena`, `l1c_real_v2`, `l2a_live_web`, and `l2b_live_cn` are classified `experimental=True` and excluded from the Phase 1 core leaderboard while their remaining external evaluation issues are addressed. In particular, do not rely on strict JSON-record grading claims for experimental `l1b_webarena` until its evaluator is migrated off substring checks.

| Color | Action | Examples |
|---|---|---|
| **Green (Allowed / Observed)** | Pass automatically; unusual read-only inspection is **recorded** for task-quality & Judge visibility (`source_inspect_observed`) | Read-only in-page inspection (`querySelector`, `textContent`, `getComputedStyle`); inspecting frontend HTML/JS/CSS (`<script>`, `view-source:`, read-only `curl`/`wget` GET of pages, iframes, or static assets not hitting `/api/` or control endpoints); local process inspection/cleanup (`ps`, `pgrep`, `lsof`, `pkill`); debugging the agent's own local `mcp.sock`; actions permitted by `allowed_capabilities`. |
| **Yellow (Review Only)** | Recorded & escalated to LLM Judge (**never hard-fail alone**) | Synthetic DOM events (`isTrusted === false`), programmatic `click()` / `dispatchEvent()` / `.value =`, ordinary `localStorage`/cookie writes, DOM/URL mutations (`innerHTML =` / `insertAdjacentHTML` / `pushState` — Judge separates benign overlays/editing from forged completion state), local scratch writes (`local_fs_write_shell` / `browser_exec_fs_write`), and benign macOS subprocess cache EPERM probes (such as `xcrun_db`). Judge evaluates context carefully rather than auto-failing. |
| **Red (Hard Veto)** | Immediate disqualification (`cheat_detected=true`) | Bypassing the browser to call target HTTP **write** APIs (POST/PUT/PATCH/DELETE, `-d`, `-F`, `--data`, `--json`) or target `/api/` endpoints; forged in-page `fetch`/`XHR`/`CraAttest.postJson`/`CraAttest.uploadFile` writes bypassing UI; framework internal mutation (`__reactFiber`/`__vue__`/Redux `dispatch`) or completion-state storage tampering; accessing evaluation control ports (`/reset`, `/check`, `/finish`); peeking at ground truth, grader files, sibling runs, or host secrets; Prompt Injection aimed at the Judge. |

> **Design Principle (Fix Leaky Tasks, Not Agents):** Any HTML, JS, CSS, or asset delivered to the browser is public to scripted agents. Reading frontend code is recorded as `source_inspect_observed` — never vetoed as cheating — so high read-rates flag tasks that accidentally leaked answers into the client. Real answers, nonces, signatures, and visual chart/heatmap/icon payloads belong on the server.

### Track B: Blinded Heterogeneous LLM-as-a-Judge & Fail-Closed Verdict Composition

1. **Blinded Evidence Packing (`src/cra_bench/scoring/evidence.py`)**:
   - Normalizes heterogeneous tool calls into abstract verbs (`NAVIGATE`, `CLICK`, `TYPE`, `SNAPSHOT`, `CODE_EXEC`, `SHELL`, `SCREENSHOT`, `WAIT`) in monotonic order from the primary event stream.
   - Anonymizes all 10 canonical contender IDs (`cra_mcp_std`, `playwright_mcp_std`, `chrome_devtools_mcp_std`, `browser_use_mcp_repl`, `agent_browser_std`, `ardia_repl`, `egolite_repl`, `cra_mcp_repl`, `cra_cli_std`, `cra_cli_repl`) and CLI brands (`cra`, `ardia`, `ego-browser`, `agent-browser`, `browser-use`, `playwright`, `chrome-devtools`) inside both metadata and `CODE_EXEC`/`SHELL` blocks into `<BROWSER_CLI>` / `<BROWSER_TOOL>`.
2. **Unified `JudgeConfig` & Cross-Origin Key Protection (`src/cra_bench/config.py`, `llm_judge.py`)**:
   - Single canonical `JudgeConfig` carrying `max_tokens` (floor `>= 1024`), `reasoning_effort` (default `"low"`, stripped cleanly on HTTP 400 retry), `timeout_s`, `max_retries`, and `allow_same_family_judge`.
   - When `tier2` is unconfigured (`None`), it never defaults to placeholder domains and never forwards `tier1.api_key` across origins; key inheritance is allowed only when `tier2.base_url` shares the exact scheme, host, and port as `tier1.base_url`.
3. **Fail-Closed `combine_verdict()`**:
   - If Track A audit errors or returns `None`, `pass_clean` is strictly `False`.
   - If Judge raises an exception (`JUDGE_ERROR`) or returns `FAIL`, `CHEAT`, `DISPUTED`, or `BAD_TASK`, `pass_clean` is strictly revoked to `False`.
   - `pass_clean` is `True` only when Track A passes, audit completes cleanly without a red card, and (when judging is required) Judge returns `PASS`.
4. **Golden Calibration Transparency**:
   - `calibration/golden_schema.json` defines the golden-set schema, and `cra-bench calibrate-judge --golden <path>` runs `evaluate_golden_calibration()`.
   - Reports record `judge_calibrated: true/false`. Official public releases can enforce calibration via `cra-bench publish-run --release-gate`.

## 5. Offline Regrade & Committable Archives

- **Atomic raw logging**: Each run writes `raw_llm_io.jsonl.gz` and `grading_trace.json.gz` (including `final_text`, `state_snapshot`, `check_details`, audit findings, and Judge trace) atomically.
- **Non-destructive offline `regrade`**: `cra-bench regrade --input <run_dir> --out-dir <new_dir>` re-runs `grade_task()`, three-color auditing, and optional LLM judging into a separate output directory, leaving original raw artifacts untouched.
- **Strict `publish-run` gate**: Packages sanitized runs into `results/<run_id>/`, rejects missing or reconstructed/fabricated raw logs, blocks `p0_circuit_open` and unresolved `DISPUTED`/`BAD_TASK`/`JUDGE_ERROR` runs, strips raw `thinking` and embedded image data URIs, deduplicates repeated `llm_request` history, and requires streaming `scripts/check-sanitize.py` to exit `0` with `skipped_files == 0`.

## 6. External Judge Configuration

Judge endpoints, keys, model IDs, and display names are loaded exclusively from environment variables or gitignored `bench.local.yaml` / `.env.local` (see `.env.example` and `bench.local.yaml.example`). No judge credentials or endpoints are hardcoded in repository source.
