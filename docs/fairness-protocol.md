# Fairness & Parallel Isolation Protocol

Benchmark results are only actionable when every contender operates under identical prompt budgets, clean runtime isolation, and interference-free concurrency. This document specifies the fairness protocol and isolation boundaries implemented by `cra-bench`.

## 1. Canonical 10-Contender Roster (`_std` vs `_repl`)

`cra-bench` uses a clean-cut 10-contender roster distinguishing single-step (`std`) and persistent script/REPL (`repl`) execution modes. Both Track 1 (`general_web`) and Track 2 (`devtools_debug`) primary leaderboards filter strictly by `seat_type == "main"` (7 main seats: 4 `std` + 3 `repl`) and surface an explicit `Mode (std / repl)` column:

| Tier (`contender_tier`) | Contender ID | Mode | Integration | Key Isolation Requirements |
|---|---|---|---|---|
| `os_core_5` | `cra_mcp_std` | `std` | Native MCP | Default baseline; dedicated background instance pool (no focus stealing); never touches desktop user profile |
| `os_core_5` | `playwright_mcp_std` | `std` | Native MCP | Version-pinned `@playwright/mcp` with `--headless --isolated`; 1 run = 1 process |
| `os_core_5` | `chrome_devtools_mcp_std` | `std` | Native MCP | Version-pinned `chrome-devtools-mcp` with dedicated `--user-data-dir`; 1 run = 1 process |
| `os_core_5` | `browser_use_mcp_repl` | `repl` | Native MCP | Upstream `browser-use 1.0.12` `--cli-mcp` persistent Python REPL (`browser_exec`); enforces the three hard safety lines below |
| `os_core_5` | `agent_browser_std` | `std` | CLI + Skill | Version-pinned CLI with isolated `--session` and `--profile` |
| `local_ext_2` | `ardia_repl` | `repl` | CLI + Skill | Dedicated port and data directory; cleanly marked `SKIPPED` when binary is absent |
| `local_ext_2` | `egolite_repl` | `repl` | CLI + Skill | Dedicated isolated profile; cleanly marked `SKIPPED` when binary is absent |

> **Why there is no `browser_use_std` seat**: Upstream `browser-use 1.0.12` removed all 0.x single-step CLI subcommands (`open`, `state`, `click`, `input`, `type`, `eval`, `python`, `close`). Both of its remaining interfaces (`--cli-mcp` `browser_exec` and stdin-Python CLI) are natively persistent Python REPLs, so `cra-bench` faithfully benchmarks the single verified `browser_use_mcp_repl` seat without fabricating a synthetic single-step shim.

Cra ablation variants (**3 seats**, `contender_tier: "os_core_5"`, `seat_type: "ablation"`) — `cra_mcp_repl` (`repl`), `cra_cli_std` (`std`), and `cra_cli_repl` (`repl`) — render strictly in the **Ablation Comparison Table**, never mixed into either Track 1 or Track 2 primary rankings.

## 2. Isolated `pi` Driver Runtime

Every contender is driven by a minimal, clean `pi` agent process to prevent ambient instructions, user skills, or cached sessions from leaking across runs:

- **Per-run `PI_CODING_AGENT_DIR` & Key Isolation**: Every run creates a fresh temporary config directory pointing to the host-side `LocalLLMProxy` (`http://127.0.0.1:<port>/v1`) with an ephemeral per-run `session_token`. Real API keys and real upstream URLs never enter the sandbox or `auth.json`. The temp directory is removed when the run finishes.
- **Disabled Ambient Context**: Every invocation passes `--no-skills --no-extensions --no-prompt-templates --no-themes --no-context-files --no-session`.
- **Two Transparent Tracks**:
  - **`native-parity` (main leaderboard default)**:
    - MCP contenders attach **exactly one** MCP server via `extensions/pi-mcp-single.ts` using `--tools bash,read,<this_mcp>`.
    - CLI/Skill contenders use `--tools bash,read` and load only their single official `SKILL.md` (missing/empty skill files raise an explicit error rather than silently degrading).
    - Reports label `[MCP Native Image Block]` vs `[CLI Image Read +1 Turn]` so readers can account for multimodal payload differences.
  - **`strict-bash` (optional ablation track)**: Wraps MCP servers behind a persistent per-run Unix socket daemon (`bench-mcpd`) so contenders expose identical `bash,read` tool surfaces.

## 3. Three Hard Safety Lines for `browser_use_mcp_repl`

`browser_use_mcp_repl` runs upstream `browser-use 1.0.12` in tool-only `--cli-mcp` mode (`browser_exec` persistent Python REPL + `browser_screenshot`) backed by pinned `.tools/chromium/`. Three non-negotiable guardrails prevent hidden compute or security escapes:

1. **No Internal LLM Loop**: Strip all LLM provider API keys from the contender subprocess environment via `sanitize_browser_use_env()`, disable anonymized telemetry (`ANONYMIZED_TELEMETRY=false`), and reject `~/.local/bin/browser-use` or commands missing `--cli-mcp`.
2. **No Personal Browser Attachment**: Disable attaching to existing local Chrome debugging ports or user profiles; isolate runtime paths via `BH_HOME`, `BH_RUNTIME_DIR`, `BH_TMP_DIR`, `BH_DOWNLOAD_DIR`, and `BU_NAME`, and connect via `BU_CDP_WS` to a dedicated per-run headless Chromium instance.
3. **Sandboxed `browser_exec` & Full Code Audit**: `browser_exec` executes inside the OS sandbox and every invocation is logged for Track A static auditing and Track B Judge inspection.

## 4. Parallel Isolation Boundaries

1. **Local HTTP Key-Isolation Proxy (`src/cra_bench/harness/llm_proxy.py`)**:
   A loopback-only proxy injects real `Authorization` headers on the host side while the sandboxed agent holds only a random ephemeral session token that is rejected (`401`) if mismatched.
2. **Tightened macOS Seatbelt & Clean Process Env (`TZ=UTC`)**:
   - On macOS, `sandbox-exec` denies reading and writing outside the run's scratch directory across host private paths (`Documents`, `Desktop`, `Downloads`, `.ssh`, `.aws`, `.gnupg`, `.kube`, `.config`, `.gemini`, `.prime`, `.netrc`, `.npmrc`, `.pypirc`, `.git-credentials`, `Library/Keychains`, `Library/Application Support`, `Library/Cookies`, `Library/Safari`, `Library/Mail`, `Library/Messages`, `Library/Calendars`, `Library/Contacts`), sibling run directories, repository source, and evaluation control ports.
   - On non-macOS hosts lacking `sandbox-exec`, runs explicitly set `sandbox_mode="unsandboxed"` and refuse to proceed unless opted in via `allow_unsandboxed=True` or `CRA_BENCH_ALLOW_UNSANDBOXED=1`.
   - Child browser and MCP processes receive a strict allowlist environment (`_clean_env()`) with `TZ=UTC` (never inheriting full host `os.environ`). `tz_applied` is reported `True` only when `TZ` was actually applied.
3. **Strict Pinned Static Chromium**:
   Chromium-based contenders (`playwright_mcp_std`, `chrome_devtools_mcp_std`, `browser_use_mcp_repl`, `agent_browser_std`) resolve the pinned binary from `.tools/chromium/` (installed via `./scripts/setup-local.sh --with-chromium` or `--with-all-tools`, or overridden via `CRA_BENCH_CHROMIUM_BIN`). When strict pinning is active, silent fallback to host system Chrome is refused unless explicitly opted in via `CRA_BENCH_ALLOW_SYSTEM_CHROME=1`.
4. **Short Scratch Paths & File-Locked Port Leases**:
   Each run uses a compact scratch layout under `/tmp/cb/...` for Unix socket path limits, and all listening/debugging ports are reserved via cross-process file-locked `PortLease`.
5. **Configurable Concurrency, Backpressure & Atomic Resume**:
   Concurrency adapts via `--max-workers N|auto` (`CRA_BENCH_MAX_WORKERS`), repeatable `--family-cap` or `--no-family-cap` (`CRA_BENCH_FAMILY_CAPS`), and toggleable memory backpressure (`--no-backpressure` / `CRA_BENCH_BACKPRESSURE=0`). Every completed run is immediately flushed and `fsync`ed to `runs_verified.jsonl`; `--resume` skips completed non-`infra_error` cells and retries failed `infra_error` cells.
6. **Cross-Contender Interleaved Scheduling & Decoupled Post-Read**:
   The scheduler interleaves contenders task-by-task to avoid temporal API bias, and evaluation endpoints (`/api/check`) are queried directly by the host controller over an isolated control port after the agent exits.
7. **Verified Process-Group Cleanup & Non-Empty Parity Gate**:
   Subprocesses are tracked by `(pid, start_time)` in a PGID registry and reaped safely without risking raw PID-reuse kills. `evaluate_parity_gate()` fails closed if either baseline or concurrent dataset is empty or has zero overlapping tasks.

## 5. Phase Separation, Held-Out Splits & External Experimental Suites

- **Phase 1 Core (118 pure-local tasks, `experimental=False`)**: Default `release`, `core`, and `local` profiles execute only 100% pure-local, cross-platform (macOS / Linux / Windows), zero-container, zero-VM, zero-external-network local suites (93 `dev` + 25 `public_seeded`, including `l1a_apex` 30; no Docker or WebArena required).
- **Held-Out Split Honesty**: The `public_seeded` split (25 core + 24 experimental = 49 total) lives in plaintext inside this repository with `seed_policy: "fixed"`. It is a **local held-out split**, not a cryptographic commit-reveal blind set. Unread `commit_hash` metadata has been removed.
- **Phase 2 Experimental Suites (92 tasks, `experimental=True`)**: `l1b_webarena` (32), `l1c_real_v2` (28), `l2a_live_web` (18), and `l2b_live_cn` (14) are opt-in only and excluded from default main leaderboards (`experimental_excluded: true`). Experimental live suites use volatility TTL preflight snapshots (static 6h / dynamic 20m) and `TruthExtractionError` quarantine (`TASK_BROKEN`).

## 6. Model & Endpoint Externalization

No API keys, internal gateway hostnames, or provider credentials live in source code. Local runs configure OpenAI-compatible endpoints exclusively through gitignored `bench.local.yaml` / `.env.local` or environment variables. Rendered leaderboards print only the configured `model_display_name`.
