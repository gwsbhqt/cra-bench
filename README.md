# Cra Browser Bench

Neutral, reproducible, isolated multi-browser agent benchmark and evaluation harness (MIT).

## Highlights

- **Phase 1 Core Benchmark (118 deterministic pure-local tasks + 40 L0 micro-checks)**:
  - **100% pure-local & cross-platform (macOS / Linux / Windows)**: zero-container, zero-VM, zero-external-network — no Docker or WebArena required.
  - Default `release` / `core` / `local` profiles run strictly `experimental=False` zero-external-dependency local suites (93 `dev` + 25 `public_seeded` held-out; note: `public_seeded` is an in-repo held-out split, not a cryptographic commit-reveal blind set):
    - `general_web` (82 tasks): `l1a_ardia_anchor` (8), `l1a_cra_ui_hell` (13), `l1a_xinglan_workspace` (13), `l1a_vault_flow` (10), `l1a_boss` Track 1 (14), and `l1a_apex` Track 1 (24).
    - `devtools_debug` (36 tasks): `l1a_devlab_debug` (12), `l1a_boss` Track 2 (6), `l1a_apex` Track 2 (6), and `l2c_hybrid_dev` (12).
  - **Phase 2 Experimental External Suites (92 tasks, opt-in only)**: `l1b_webarena` (32), `l1c_real_v2` (28), `l2a_live_web` (18), and `l2b_live_cn` (14) are marked `experimental=True` and excluded from the default main leaderboard. Opt in explicitly with `--profile experimental`, `--profile all_with_experimental`, or `--include-experimental`.
  - Other profiles: `micro` (L0 40 checks), `smoke` (26 local), `boss` (20 local Boss tasks), `apex30` (30 local Apex-30 high-discrimination tasks), `dev` (93 core `dev` tasks).
- **Hardened runtime isolation & strict pinned Chromium**:
  - Local loopback HTTP key-isolation proxy (`src/cra_bench/harness/llm_proxy.py`): the sandboxed `pi` runtime receives only a loopback URL and an ephemeral per-run `session_token`; real API keys and upstream endpoints never enter the sandbox or `auth.json`.
  - Tightened macOS Seatbelt (`sandbox-exec`) filesystem and local control-port isolation denying host private directories; non-macOS execution is explicitly labeled `unsandboxed` and requires opt-in (`CRA_BENCH_ALLOW_UNSANDBOXED=1`).
  - Clean allowlisted child process environments with `TZ=UTC` (reported truthfully via `tz_applied`).
  - Strict pinned static Chromium in `.tools/chromium/` (installed via `--with-chromium` / `--with-all-tools` or overridden via `CRA_BENCH_CHROMIUM_BIN`); refuses silent fallback to system Chrome unless `CRA_BENCH_ALLOW_SYSTEM_CHROME=1`.
  - Cross-process `PortLease` locking, short `/tmp/cb/...` Unix socket paths, and verified process-group cleanup.
  - Configurable concurrency (`--max-workers N|auto`, repeatable `--family-cap`, `--no-family-cap`, `--no-backpressure`) with atomic per-run flush to `runs_verified.jsonl` and `--resume` recovery.
- **Canonical 10-contender `_std` vs `_repl` roster (7 main + 3 Cra ablation)**:
  - **Main seats (7)**: `cra_mcp_std` (`std`, default baseline), `playwright_mcp_std` (`std`), `chrome_devtools_mcp_std` (`std`), `browser_use_mcp_repl` (`repl`), `agent_browser_std` (`std`), `ardia_repl` (`repl`), and `egolite_repl` (`repl`).
  - **Ablation seats (3)**: `cra_mcp_repl` (`repl`), `cra_cli_std` (`std`), and `cra_cli_repl` (`repl`).
  - Upstream `browser-use 1.0.12` removed all 0.x single-step subcommands (`open`, `state`, `click`, `input`, etc.) and is natively a persistent Python REPL; accordingly, `browser-use` occupies a single `browser_use_mcp_repl` seat using verified `--cli-mcp` (`browser_exec` + `BH_*` / `BU_CDP_WS` / stripped LLM keys) with no fabricated `browser_use_std` shim.
- **Fair anti-gaming metrics & dual-track filtering**:
  - Cold end-to-end wall-time billing (`browser_boot_s + agent_wall_s`).
  - Frozen per-task `token_budget` failure cap (no peer-dependent `P90`), preserving independence across contenders.
  - `usage_missing` guard flags/excludes completed runs with missing zero token usage instead of crediting free cost.
  - Track 1 (`general_web`) and Track 2 (`devtools_debug`) primary leaderboards display an explicit `Mode (std / repl)` column and filter strictly by `seat_type == "main"`; ablation variants stay in a separate table.
- **Fail-closed dual-track grading & unified offline regrade**:
  - Single pure grader (`grade_task()` in `src/cra_bench/scoring/grader.py`) shared identically by online execution and offline `regrade` across all 118 Phase 1 core local tasks.
  - Hybrid-Dev fixtures (`suites/l2c_hybrid/fixtures.py`) contain zero spoiler comments or giveaway `README.md` titles and require genuine browser interaction evidence.
  - Fail-closed `combine_verdict()`: audit failures, `JUDGE_ERROR`, `FAIL`, `DISPUTED`, `BAD_TASK`, or `CHEAT` revoke `pass_clean=False`.
  - Non-destructive `cra-bench regrade` writes recomputed results to a new `--out-dir` without modifying raw input artifacts.
- **Streaming `.gz` sanitize gate & strict committable archives**:
  - `scripts/check-sanitize.py` streams plain files and `.gz` archives with no 8 MiB / 64 MiB skip ceiling; corrupt `.gz` files or NUL-byte tainted files fail closed (`skipped_files == 0` required).
  - `cra-bench publish-run` refuses missing or fabricated raw logs, blocks `p0_circuit_open` and unresolved `DISPUTED`/`BAD_TASK`/`JUDGE_ERROR` runs, strips raw `thinking` and embedded image data URIs, deduplicates repeated request history, and records `judge_calibrated` transparently (`--release-gate` enforces calibration for official public releases).

## Quick Start

```bash
# 1. Bootstrap local Python/Node deps, gitignored config templates, pinned Chromium (.tools/chromium/),
#    and optional .tools/ contenders (all installed into gitignored .tools/)
./scripts/setup-local.sh --with-all-tools
# Or install only the pinned isolated Chromium binary:
./scripts/setup-local.sh --with-chromium

# 2. Edit gitignored bench.local.yaml / .env.local with your OpenAI-compatible endpoint and display name
#    (Optional: set CRA_BENCH_CHROMIUM_BIN=/path/to/chrome to override .tools/chromium/)

# 3. Run headless Cra multi-instance isolation probe
.venv/bin/cra-bench probe-cra --instances 4

# 4. Run L0 no-LLM protocol micro-benchmark
.venv/bin/cra-bench l0

# 5. Optional preflight health check (6h static / 20m dynamic TTL cache, source-hash invalidated)
.venv/bin/cra-bench preflight --profile smoke

# 6. Run smoke, boss, apex30, or Phase 1 core release profile (118 pure-local tasks)
#    (--max-workers N|auto, repeatable --family-cap, --no-family-cap, --no-backpressure, --resume)
.venv/bin/cra-bench run --profile smoke --contenders cra_mcp_std,playwright_mcp_std,chrome_devtools_mcp_std,browser_use_mcp_repl,agent_browser_std,ardia_repl,egolite_repl --max-workers auto
.venv/bin/cra-bench run --profile apex30 --batch-id apex30_v1 --max-workers auto
.venv/bin/cra-bench run --profile release --batch-id core_v1 --max-workers auto
.venv/bin/cra-bench run --profile release --batch-id core_v1 --resume
# Opt in to Phase 2 experimental external suites (92 tasks) explicitly:
.venv/bin/cra-bench run --profile experimental --max-workers auto

# 6b. Optional Wave B Docker stack (experimental WebArena 3 sites)
docker compose -f docker/docker-compose.webarena.yml up -d
./docker/healthcheck-webarena.sh

# 7. Aggregate SSOT leaderboard, regrade offline into a fresh directory, or publish a sanitized archive
.venv/bin/cra-bench aggregate --input runs/core_v1/runs_verified.jsonl --out-dir runs/core_v1/report
.venv/bin/cra-bench regrade --input runs/core_v1 --out-dir runs/core_v1_regraded
.venv/bin/cra-bench publish-run --runs-dir runs/core_v1 --results-root results --run-id core_v1 --profile release
# Optional golden-set calibration check (required only under --release-gate):
.venv/bin/cra-bench calibrate-judge --golden path/to/private_golden.json
```

- Build a static benchmark results site from a local batch or published archive. See the [site build and deployment guide](docs/build-site.md).

  ```bash
  cra-bench build-site --run results/core_v1 --out-dir site --overwrite
  ```

## Configuration & Privacy

All model endpoints, credentials, and machine-specific binary overrides live exclusively in gitignored local files (`bench.local.yaml`, `.env.local`) or `BENCH_*` environment variables. Public reports render only the configured `model_display_name`.

## License

MIT
