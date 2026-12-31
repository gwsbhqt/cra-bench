# Cra Browser Bench Architecture

Cra Browser Bench (`cra-bench`) is an independent, MIT-licensed, open-source benchmark harness built to evaluate browser automation tools, MCP servers, and CLI-driven browser agents under realistic, isolated workflows.

Keeping the benchmark in a standalone repository decouples heavy browser and target assets from browser application source repositories and prevents code-editing agents from peeking at task definitions or grading logic.

## System Overview

```mermaid
flowchart LR
    U["Single-Source Specs<br/>TaskSpec / ContenderSpec"] --> S["Interleaved Scheduler & Waves<br/>wave_a (Phase 1 core) / wave_b (experimental Docker)"]
    S --> I["Key-Isolation Proxy + Sandbox<br/>LocalLLMProxy + Seatbelt + Pinned Chromium"]
    I --> T["7 Main Contender Seats (4 std / 3 repl)<br/>+ 3 Cra Ablation Seats"]
    T --> R["Track A: Unified grade_task()<br/>& Fail-Closed Three-Color Audit"]
    R --> J["Track B: Blinded Heterogeneous<br/>LLM-as-a-Judge (Tier 1 -> Tier 2)"]
    J --> A["runs_verified.jsonl (atomic flush)<br/>aggregate.py -> Dual-Track Reports"]
```

## Core Design Principles

1. **Neutrality, Pure-Local Portability & Open Reproducibility**: The Phase 1 Core Benchmark (118 deterministic local tasks), all 6 local MIT target apps, and scoring logic are 100% pure-local, cross-platform (macOS / Linux / Windows), zero-container, zero-VM, and zero-external-network (no Docker or WebArena required). Model endpoints, keys, and display names are injected externally via gitignored local configs (`bench.local.yaml`, `.env.local`) or environment variables.
2. **Dual-Track Separation**: General web automation (`general_web`) is strictly separated from developer debugging (`devtools_debug`). Both primary leaderboards filter strictly by `seat_type == "main"`; ablation variants appear only in the separate ablation table.
3. **Zero-Interference Isolation**: Every worker runs in its own Seatbelt-confined workdir, isolated browser profile/instance, clean `TZ=UTC` environment, file-locked dynamic port lease, and loopback `LocalLLMProxy` so real API keys never enter the sandbox.
4. **Anti-Gaming Metrics & Fail-Closed Grading**: Headline metrics bill cold end-to-end wall time (`browser_boot_s + agent_wall_s`) and cap failed tasks at their frozen per-task `token_budget` (no peer-dependent `P90`). Grading combines the unified pure grader (`grade_task()`), fail-closed three-color anti-cheat auditing, and blinded heterogeneous LLM judging (`combine_verdict()`).
5. **Single Source of Truth (SSOT)**: Every Markdown, HTML, and JSON report is deterministically derived from a single `runs_verified.jsonl` file with its `ssot_input_sha256`, `judge_calibrated`, and `experimental_excluded` flags recorded.

## Repository Layout

```text
cra-bench/
├── schema/                 # SSOT JSON Schemas (task_spec.json, run_record.json)
├── src/cra_bench/
│   ├── models.py           # Unified Pydantic data models (incl. TaskSpec.experimental)
│   ├── config.py           # External config, unified JudgeConfig, concurrency caps
│   ├── cli.py              # CLI (probe-cra, probe-pi, l0, preflight, run, regrade, aggregate, publish-run, calibrate-judge, check-parity, gc)
│   ├── harness/            # LocalLLMProxy, Seatbelt sandbox, PortLease, pinned Chromium, pi driver, contenders, atomic pool + resume
│   └── scoring/            # grader.py, verifier.py, normalize.py, preflight.py, audit.py, evidence.py, llm_judge.py, sanitizer.py, regrade.py, archive.py, metrics.py, aggregate.py
├── extensions/             # Minimal single-MCP bridge extension for isolated pi runtime
├── l0/                     # LLM-free protocol & DOM primitive micro-benchmark (40 checks)
├── targets/                # 6 reusable MIT local target apps + launcher + ui-attest.js
│   ├── ardia_anchor/       # Standalone anchor frontend tasks
│   ├── cra_ui_hell/        # Virtual table, nested Shadow DOM, iframe, DnD, Canvas, SSE, Cmd+K, PDF
│   ├── xinglan_workspace/  # High-density synthetic Chinese enterprise workspace
│   ├── vault_flow/         # Auth/session expiry, multi-account isolation, upload/download hashing
│   ├── devlab_debug/       # Track 2 Console/Network/CSS/Mock/Header debugging target
│   └── apex_arena/         # 30-task modular Apex Arena (Vision/Spatial, High-DOM-Density, Widget Hell, Multi-Tab Horizon)
├── docker/                 # Experimental WebArena 3-site Compose, healthcheck & reset scripts
├── suites/                 # Task catalog (tasks_locked.json), adapters, hybrid fixtures, and profiles
│   ├── l1a_boss/           # 20 multi-app & multi-fault compound tasks
│   ├── l1a_apex/           # 30 pure-local high-discrimination Apex-30 tasks
│   ├── l2c_hybrid/         # 12 sanitized browser + local code debugging fixtures
│   ├── l1b_webarena/       # Phase 2 experimental Docker suite (32 tasks)
│   ├── l1c_real_v2/        # Phase 2 experimental hosted SPA suite (28 tasks)
│   ├── l2_live/            # Phase 2 experimental live snapshot suites (32 tasks)
│   └── profiles/           # micro, smoke, boss, apex30, dev, local, core, release, experimental, all_with_experimental
├── calibration/            # Golden calibration schema & Kappa evaluation utilities
├── results/                # Committable sanitized archives (manifest, leaderboard, compressed traces)
├── scripts/                # Streaming .gz sanitize scanner, cleanroom exporter, local setup bootstrap
├── docs/                   # Architecture, fairness, metrics/judge, and contributor guides
└── tests/                  # Unit, integration, security, and contract tests
```

## Dual-Track Task Hierarchy (118 Phase 1 Core + 92 Phase 2 Experimental)

### Phase 1 Core Benchmark (`experimental=False`, default `release` / `core` / `local` profile — 100% pure-local, cross-platform macOS/Linux/Windows, zero-container/VM/external-network)

| Track | Layer | Suite | Wave | `dev` | `public_seeded` | Total | Primary Focus |
|---|---|---|---|---:|---:|---:|---|
| `general_web` | L1-A | `l1a_ardia_anchor` (MIT) | `wave_a` | 8 | 0 | **8** | Hard frontend interaction anchor baseline |
| `general_web` | L1-A | `l1a_cra_ui_hell` (MIT) | `wave_a` | 10 | 3 | **13** | 10k-row virtual table, nested Shadow DOM, cross-origin iframe, DnD/rich text/Canvas, 503/SSE, `Cmd+K`, PDF |
| `general_web` | L1-A | `l1a_xinglan_workspace` (MIT) | `wave_a` | 10 | 3 | **13** | Synthetic Chinese enterprise approvals, multi-filter tables, bulk edits, cascading forms, cross-tab workflows |
| `general_web` | L1-A | `l1a_vault_flow` (MIT) | `wave_a` | 8 | 2 | **10** | Auth/session expiry re-login, multi-account isolation, upload parsing & download hash checks |
| `general_web` | L1-A | `l1a_boss` Track 1 (MIT) | `wave_a` | 10 | 4 | **14** | Multi-app cross-site workflows (2–3 local apps), 401/409/503 recovery, compound UI obstacles |
| `general_web` | L1-A | `l1a_apex` Track 1 (MIT) | `wave_a` | 18 | 6 | **24** | Vision/Canvas/SVG spatial ops, 5k–15k dense DOM enterprise UIs, controlled/editor/portal/shadow widgets, 4–5 tab state machines |
| `devtools_debug` | L1-A | `l1a_devlab_debug` (MIT) | `wave_a` | 10 | 2 | **12** | Network 500/latency, Console stack traces, CSS stacking, HTTP mocks, canary headers |
| `devtools_debug` | L1-A | `l1a_boss` Track 2 (MIT) | `wave_a` | 4 | 2 | **6** | Concurrent multi-fault DevTools triage |
| `devtools_debug` | L1-A | `l1a_apex` Track 2 (MIT) | `wave_a` | 5 | 1 | **6** | CSS layout/contrast visual bug-hunting, 11k-node PR diff review, Shadow/Portal event propagation, multi-tab SSE/409/header telemetry debug |
| `devtools_debug` | L2-C | `l2c_hybrid_dev` (MIT) | `wave_a` | 10 | 2 | **12** | Browser reproduction + local fixture debugging (zero spoiler comments, browser-evidence check) |
| **Core Total** | — | **8 local suites** | `wave_a` | **93** | **25** | **118** | 82 `general_web` + 36 `devtools_debug` |

### Phase 2 Experimental External Suites (`experimental=True`, opt-in only)

| Track | Layer | Suite | Wave | `dev` | `public_seeded` | Total | Status |
|---|---|---|---|---:|---:|---:|---|
| `general_web` | L1-B | `l1b_webarena` | `wave_b` | 24 | 8 | **32** | Experimental Docker 3-site suite |
| `general_web` | L1-C | `l1c_real_v2` | `wave_a` | 20 | 8 | **28** | Experimental hosted SPA suite |
| `general_web` | L2-A | `l2a_live_web` | `wave_a` | 14 | 4 | **18** | Experimental live English sites (TTL snapshots) |
| `general_web` | L2-B | `l2b_live_cn` | `wave_a` | 10 | 4 | **14** | Experimental live Chinese sites (TTL snapshots) |
| **Experimental Total** | — | **4 external suites** | — | **68** | **24** | **92** | Excluded from default main leaderboard |

> **Split honesty note**: All 49 `public_seeded` tasks (25 core + 24 experimental) are stored inside this public repository as local held-out splits with fixed seeds (`seed_policy: "fixed"`). They are **not** cryptographic commit-reveal blind sets.

In addition, **L0 (40 LLM-free micro-benchmarks)** measures tool schema token cost, cold start latency, snapshot payload size, edge DOM primitives, and concurrency degradation.

## Profiles

- `micro`: L0 only (40 checks, 0 LLM tasks).
- `smoke`: 26 curated local `dev` tasks (19 `general_web` + 7 `devtools_debug`) + L0.
- `boss`: 20 local Boss compound tasks (14 `general_web` + 6 `devtools_debug`).
- `apex30`: 30 pure-local Apex-30 high-discrimination tasks (24 `general_web` + 6 `devtools_debug`; 23 `dev` + 7 `public_seeded`).
- `dev`: 93 Phase 1 core `dev` tasks + L0.
- `local` / `core` / `release`: 118 Phase 1 core pure-local tasks (`experimental=False`) + L0.
- `experimental`: 92 Phase 2 experimental external tasks (`experimental=True`).
- `all_with_experimental`: all 210 tasks (explicit opt-in only) + L0.

## Execution Model, Atomic Persistence & Offline Regrade

- **Wave scheduling & concurrency**: `wave_a` runs zero-Docker workloads with configurable `--max-workers N|auto`, repeatable `--family-cap`, `--no-family-cap`, and toggleable memory backpressure (`--no-backpressure`). `wave_b` runs optional experimental WebArena Docker containers.
- **Atomic per-run flush & `--resume`**: `ParallelPoolRunner` appends and `fsync`s every completed `RunRecord` to `runs_verified.jsonl` immediately. Passing `--resume` skips already-completed non-`infra_error` `(task_id, contender)` pairs and retries failed `infra_error` runs.
- **Unified online/offline grading**: Both `pi_driver.py` and `regrade.py` invoke `grade_task()` (`src/cra_bench/scoring/grader.py`) and `combine_verdict()` (`src/cra_bench/scoring/audit.py`). `cra-bench regrade` always writes to a fresh `--out-dir` so original raw artifacts stay immutable.
- **Committable archives (`cra-bench publish-run`)**: Validates archive completeness (no fabricated/reconstructed logs), blocks `p0_circuit_open` and unresolved `DISPUTED`/`BAD_TASK`/`JUDGE_ERROR` runs, strips raw `thinking` and image data URIs, deduplicates repeated `llm_request` history, records `judge_calibrated`, and gates output through streaming `scripts/check-sanitize.py`.

## Sanitization & Cleanroom Export

- Run `python3 scripts/check-sanitize.py --root . --check-git-history` before committing or publishing reports. The scanner streams both plain files and `.gz` archives without size-skip ceilings; unreadable, corrupt, or NUL-tainted archive/text files fail closed (`skipped_files == 0` required).
- Use `python3 scripts/export-cleanroom.py` to build a cleanroom copy strictly from tracked files, excluding `.git/`, `.tools/`, `.venv/`, `node_modules/`, `.env.local`, `bench.local.yaml`, `*.local.*`, and `runs/`.

## Related Documentation

- [Fairness & Isolation Protocol](fairness-protocol.md)
- [Metrics & LLM-as-a-Judge Specification](metrics-and-judge.md)
- [Adding Contenders & Target Tasks](adding-contenders.md)
