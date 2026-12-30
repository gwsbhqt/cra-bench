# Adding Contenders & Target Tasks

This guide explains how to integrate a new browser automation contender or contribute a new local target app and task manifest while preserving benchmark neutrality, isolation, and sanitization guarantees.

## Part 1: Adding a New Contender

### 1. Define Contender Metadata

Register the contender in `src/cra_bench/harness/contenders.py` using the standard contract:

- `contender_id`: concise lowercase identifier suffixed with `_std` or `_repl` (e.g., `example_mcp_std`).
- `execution_mode`: `"std"` for single-step atomic tool calls or `"repl"` for persistent script/REPL orchestration (surfaced in the leaderboard `Mode` column).
- `contender_tier`: `"os_core_5"` for broadly available open-source contenders, or `"local_ext_2"` for optional/local extensions.
- `seat_type`: `"main"` for primary leaderboard seats (currently 7 main seats: 4 `std` + 3 `repl`), or `"ablation"` for alternative Cra variants (currently 3 seats: `cra_mcp_repl`, `cra_cli_std`, `cra_cli_repl`). Both Track 1 and Track 2 primary leaderboards include only `seat_type == "main"`.
- `mode`: `"mcp"` (attached via `extensions/pi-mcp-single.ts`) or `"cli"` (isolated `bash,read` + official `SKILL.md`).
- `image_channel`: explicitly declare `"mcp_inline"` vs `"cli_read_plus1"`.
- `engine_family`: `"cra"`, `"chromium"`, or `"other"` (used for configurable `--family-cap` scheduling).

### 2. Enforce Isolation Requirements

Every new contender adapter must guarantee:

1. **Fresh Profile & Strict Pinned Chromium**: Never attach to a user's running desktop browser or shared persistent profile. Use a dedicated temporary directory under the run scratch root and resolve Chromium via `resolve_pinned_chromium()` (`.tools/chromium/` or `CRA_BENCH_CHROMIUM_BIN`; silent system Chrome fallback is disabled unless `CRA_BENCH_ALLOW_SYSTEM_CHROME=1`).
2. **Dynamic Port Allocation**: Request all listening/debugging ports through `PortLease`.
3. **Clean Process Env (`TZ=UTC`)**: Spawn browser and MCP subprocesses using the allowlist helper `_clean_env()` with `TZ=UTC`; never pass raw `os.environ`. Do not silently swallow missing CLI skill files.
4. **Verified Process Cleanup**: Track subprocesses via `ProcessRegistry` `(pid, start_time)` PGID records rather than raw `os.kill()`.
5. **Graceful Optional Fallback**: When an optional local binary is absent, return status `SKIPPED` cleanly rather than crashing the batch.
6. **No Internal LLM Loops**: Contenders must expose atomic browser control to the shared `pi` harness; built-in autonomous sub-agents are disallowed on main leaderboards.

### 3. Verify Before Submitting

```bash
# Unit & adapter checks
.venv/bin/pytest -q tests/test_harness.py tests/test_security_sandbox.py tests/test_concurrency_config.py

# Protocol micro-benchmark (no LLM cost)
.venv/bin/cra-bench l0 --contenders <your_contender_id>

# Zero-dependency smoke profile
.venv/bin/cra-bench run --profile smoke --contenders <your_contender_id> --max-workers auto

# Concurrency fidelity gate (1w baseline vs Nw concurrent)
.venv/bin/cra-bench check-parity --baseline runs/b1w/runs_verified.jsonl --concurrent runs/bNw/runs_verified.jsonl
```

## Part 2: Adding a New Target App or Task

### 1. Unified `TaskSpec` Contract

All tasks must validate against `schema/task_spec.json` and `src/cra_bench/models.py`:

```json
{
  "task_id": "example_001",
  "suite": "l1a_cra_ui_hell",
  "wave": "wave_a",
  "track": "general_web",
  "split": "dev",
  "grading_mode": "deterministic",
  "experimental": false,
  "allowed_capabilities": {
    "allow_network_mock": false,
    "allow_header_override": false,
    "allow_source_inspect": false,
    "allow_local_fs_write": false
  },
  "timeout_s": 180,
  "token_budget": 120000,
  "seed_policy": "fixed",
  "target_app": "cra_ui_hell",
  "start_path": "/?scenario=example_001&seed=dev-v1",
  "prompt": "Complete the specified workflow using the browser UI.",
  "check_spec": {
    "type": "control_api",
    "app": "cra_ui_hell",
    "scenario": "example_001",
    "seed": "dev-v1"
  }
}
```

Field notes:

- `experimental`: set `false` only for deterministic, zero-external-dependency local Phase 1 core tasks; external/Docker/live suites must set `true`.
- `wave`: `"wave_a"` (zero Docker), `"wave_b"` (experimental Docker), or `"wave_c"` (remote target host).
- `track`: `"general_web"` for universal tasks, or `"devtools_debug"` when the task requires network/console/CSS/mock/header debugging primitives.
- `split`: `"dev"` for public development tasks, or `"public_seeded"` for in-repo held-out seeded variants (do not claim in-repo tasks are cryptographic blind sets).
- `allowed_capabilities`: **4-key boolean object** granting Track A green-light exemptions when a task legitimately requires mocking, custom headers, source inspection, or local workspace writes.

### 2. Local Target App & Fixture Requirements

Reusable local targets under `targets/<app_name>/` must:

- Prefer lightweight runtimes (Python stdlib HTTP) with zero heavy external dependencies.
- Support dynamic ports so multiple instances coexist without crosstalk.
- Expose an isolated control port supporting `/api/reset` and `/api/check`. Control ports must be distinct from the UI port and blocked in the Seatbelt profile.
- Load `targets/common/ui-attest.js` to catch direct out-of-UI API writes **without** treating `isTrusted === false` as a cheat violation.
- Never place spoiler `// BUG:`/`/* BUG: */` comments or root-cause-revealing `README.md` titles inside debugging fixtures (enforced for `suites/l2c_hybrid/fixtures.py` by `tests/test_targets.py`).
- Use 100% synthetic, neutral test data (no real user names, corporate systems, or proprietary content).

### 3. Unified Grader Parity

Any new local task or check type must be supported by the single pure grader `grade_task()` in `src/cra_bench/scoring/grader.py` so online runs and offline `cra-bench regrade` produce identical results.

### 4. Pre-PR Security & Quality Checklist

- [ ] `.venv/bin/pytest -q` passes across targets, boss tasks, harness, security, metrics/judge, and archive contract tests.
- [ ] New tasks validate cleanly against `schema/task_spec.json` and `suites/registry.py`.
- [ ] Synthetic fixtures contain zero spoiler comments, real names, emails, private IPs, or personal paths.
- [ ] `python3 scripts/check-sanitize.py --root . --check-git-history` exits `0` with `skipped_files == 0`.
- [ ] Commits use a neutral noreply email (`@users.noreply.github.com` or `@example.com`).
