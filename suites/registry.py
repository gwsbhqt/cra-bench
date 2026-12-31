"""Canonical Harbor Task Catalog, Validator, and Profile Manager for Cra Browser Bench.

Single Source of Truth: standard open-source Harbor task directories under
`suites/<suite>/<task_id>/{task.toml, instruction.md}` (plus optional task-level
`environment/` and `tests/` overrides). Three representative tasks are committed as
full expanded golden snapshots to guard shared templates against drift.

Phase 1 Core Benchmark (`experimental=False`, 118 deterministic pure-local tasks):
- Track 1 (`general_web`, 82 local tasks):
  - l1a_ardia_anchor      :  8 ( 8 dev, 0 public_seeded) [wave_a, deterministic]
  - l1a_cra_ui_hell       : 13 (10 dev, 3 public_seeded) [wave_a, deterministic]
  - l1a_xinglan_workspace : 13 (10 dev, 3 public_seeded) [wave_a, deterministic]
  - l1a_vault_flow        : 10 ( 8 dev, 2 public_seeded) [wave_a, deterministic]
  - l1a_boss (Track 1)    : 14 (10 dev, 4 public_seeded) [wave_a, deterministic]
  - l1a_apex (Track 1)    : 24 (18 dev, 6 public_seeded) [wave_a, deterministic]
- Track 2 (`devtools_debug`, 36 local tasks):
  - l1a_devlab_debug      : 12 (10 dev, 2 public_seeded) [wave_a, deterministic]
  - l1a_boss (Track 2)    :  6 ( 4 dev, 2 public_seeded) [wave_a, deterministic]
  - l1a_apex (Track 2)    :  6 ( 5 dev, 1 public_seeded) [wave_a, deterministic]
  - l2c_hybrid_dev        : 12 (10 dev, 2 public_seeded) [wave_a, hybrid]

Phase 2 Experimental External Suites (`experimental=True`, 92 tasks, opt-in only):
- l1b_webarena            : 32 (24 dev, 8 public_seeded) [wave_b, deterministic, Docker 3-site]
- l1c_real_v2             : 28 (20 dev, 8 public_seeded) [wave_a, deterministic, hosted SPA set]
- l2a_live_web            : 18 (14 dev, 4 public_seeded) [wave_a, hybrid, TTL snapshot]
- l2b_live_cn             : 14 (10 dev, 4 public_seeded) [wave_a, hybrid, TTL snapshot]

Totals: 210 tasks = 118 Phase 1 core + 92 Phase 2 experimental.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from cra_bench.harbor import load_all_harbor_tasks, validate_harbor_path

SUITES_DIR = Path(__file__).resolve().parent
PROFILES_DIR = SUITES_DIR / "profiles"

CORE_LOCAL_SUITES = frozenset(
    {
        "l1a_ardia_anchor",
        "l1a_cra_ui_hell",
        "l1a_xinglan_workspace",
        "l1a_vault_flow",
        "l1a_devlab_debug",
        "l1a_boss",
        "l1a_apex",
        "l2c_hybrid_dev",
    }
)
EXPERIMENTAL_EXTERNAL_SUITES = frozenset(
    {
        "l1b_webarena",
        "l1c_real_v2",
        "l2a_live_web",
        "l2b_live_cn",
    }
)

VALID_WAVES = {"wave_a", "wave_b", "wave_c"}
VALID_TRACKS = {"general_web", "devtools_debug"}
VALID_SPLITS = {"dev", "public_seeded", "blind"}
VALID_GRADING_MODES = {"deterministic", "hybrid", "judge_primary"}
VALID_SEED_POLICIES = {"fixed", "commit_hash", "per_run_random"}
REQUIRED_CAP_KEYS = {
    "allow_network_mock",
    "allow_header_override",
    "allow_source_inspect",
    "allow_local_fs_write",
}
REQUIRED_TASK_FIELDS = {
    "task_id",
    "suite",
    "wave",
    "track",
    "split",
    "grading_mode",
    "allowed_capabilities",
    "timeout_s",
    "token_budget",
    "seed_policy",
    "target_app",
    "start_path",
    "prompt",
    "check_spec",
}
TASK_ID_RE = re.compile(r"^[a-zA-Z0-9._-]+$")


def build_all_tasks() -> list[dict[str, Any]]:
    """Load the complete 12-suite 210-task catalog from Harbor task directories."""
    return load_all_harbor_tasks(SUITES_DIR.parent)


def validate_task_spec(task: dict[str, Any]) -> list[str]:
    """Validate a single TaskSpec dict against the unified SSOT contract."""
    errors: list[str] = []
    missing = REQUIRED_TASK_FIELDS - set(task.keys())
    if missing:
        errors.append(f"Missing required fields: {sorted(missing)}")
        return errors

    if not isinstance(task["task_id"], str) or not TASK_ID_RE.match(task["task_id"]):
        errors.append(f"Invalid task_id: {task['task_id']!r}")
    if task["wave"] not in VALID_WAVES:
        errors.append(f"Invalid wave: {task['wave']!r}")
    if task["track"] not in VALID_TRACKS:
        errors.append(f"Invalid track: {task['track']!r}")
    if task["split"] not in VALID_SPLITS:
        errors.append(f"Invalid split: {task['split']!r}")
    if task["grading_mode"] not in VALID_GRADING_MODES:
        errors.append(f"Invalid grading_mode: {task['grading_mode']!r}")
    if task["seed_policy"] not in VALID_SEED_POLICIES:
        errors.append(f"Invalid seed_policy: {task['seed_policy']!r}")

    caps = task["allowed_capabilities"]
    if not isinstance(caps, dict) or set(caps.keys()) != REQUIRED_CAP_KEYS or not all(isinstance(v, bool) for v in caps.values()):
        errors.append(f"Invalid allowed_capabilities: {caps!r}")
    elif task["track"] == "general_web":
        forbidden_t1 = ("allow_network_mock", "allow_header_override", "allow_source_inspect")
        if any(caps.get(k) for k in forbidden_t1):
            errors.append("Track 1 (general_web) tasks must keep mock/header/source capabilities False")
        if caps.get("allow_local_fs_write") and not (
            set(task.get("tags") or []) & {"D6_file_upload", "D6_hidden_upload"}
        ):
            errors.append("Track 1 (general_web) allow_local_fs_write is only permitted on file-upload tasks")

    if not isinstance(task["timeout_s"], int) or not (10 <= task["timeout_s"] <= 3600):
        errors.append(f"Invalid timeout_s: {task['timeout_s']!r}")
    if not isinstance(task["token_budget"], int) or task["token_budget"] < 1000:
        errors.append(f"Invalid token_budget: {task['token_budget']!r}")
    if not isinstance(task["prompt"], str) or not task["prompt"].strip():
        errors.append("Prompt must be a non-empty string")
    if not isinstance(task["check_spec"], dict):
        errors.append("check_spec must be an object")
    if "experimental" in task and not isinstance(task["experimental"], bool):
        errors.append(f"Invalid experimental flag: {task['experimental']!r}")

    return errors


def build_profiles(tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build standard execution profiles referencing canonical Harbor task_ids."""
    by_id = {t["task_id"]: t for t in tasks}

    smoke_ids = [
        "ardia_01_booking_wizard",
        "ardia_02_shadow_vault",
        "ardia_03_multitab_compare",
        "ardia_05_stale_table",
        "uihell_01_virtual_grid",
        "uihell_03_shadow_3layer",
        "uihell_04_cross_origin_iframe",
        "uihell_05_kanban_dnd",
        "uihell_08_503_sse_race",
        "uihell_10_cmdk_clipboard_pdf",
        "xinglan_01_approval_chain",
        "xinglan_03_multifilter_table",
        "xinglan_05_cascade_form",
        "xinglan_06_crosstab_quote",
        "xinglan_07_long_rollback",
        "vault_01_login_mfa",
        "vault_02_session_expiry_relogin",
        "vault_05_upload_csv",
        "vault_07_download_csv_hash",
        "devlab_01_console_stack",
        "devlab_03_network_500",
        "devlab_05_css_zindex_cover",
        "devlab_09_header_canary",
        "l2c_01_off_by_one_pagination",
        "l2c_03_css_stacking_trap",
        "l2c_05_async_search_race",
    ]
    assert len(smoke_ids) == 26
    for tid in smoke_ids:
        assert tid in by_id, f"Smoke task missing: {tid}"

    boss_ids = sorted(t["task_id"] for t in tasks if t["suite"] == "l1a_boss")
    apex_ids = sorted(t["task_id"] for t in tasks if t["suite"] == "l1a_apex")
    core_ids = [t["task_id"] for t in tasks if not t.get("experimental")]
    dev_ids = [t["task_id"] for t in tasks if not t.get("experimental") and t["split"] == "dev"]
    experimental_ids = [t["task_id"] for t in tasks if t.get("experimental")]
    all_ids = [t["task_id"] for t in tasks]

    def _track_counts(ids: list[str]) -> dict[str, int]:
        return {
            "general_web": sum(1 for tid in ids if by_id[tid]["track"] == "general_web"),
            "devtools_debug": sum(1 for tid in ids if by_id[tid]["track"] == "devtools_debug"),
        }

    def _split_counts(ids: list[str]) -> dict[str, int]:
        return {
            "dev": sum(1 for tid in ids if by_id[tid]["split"] == "dev"),
            "public_seeded": sum(1 for tid in ids if by_id[tid]["split"] == "public_seeded"),
        }

    def _core_profile(name: str, desc: str) -> dict[str, Any]:
        return {
            "profile": name,
            "description": desc,
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(core_ids),
            "track_counts": _track_counts(core_ids),
            "split_counts": _split_counts(core_ids),
            "task_ids": list(core_ids),
        }

    return {
        "micro": {
            "profile": "micro",
            "description": "L0 no-LLM protocol and primitive micro-benchmarks only (40 items, <= 45s).",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": 0,
            "task_ids": [],
        },
        "smoke": {
            "profile": "smoke",
            "description": "26 curated zero-external-dep local tasks covering both Track 1 (19) and Track 2 (7) plus high-frequency UI/debug pain points.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(smoke_ids),
            "track_counts": _track_counts(smoke_ids),
            "task_ids": smoke_ids,
        },
        "boss": {
            "profile": "boss",
            "description": "20 zero-external-dep Boss-tier long-chain compound tasks (14 Track 1 general_web + 6 Track 2 devtools_debug; 14 dev + 6 public_seeded held-out).",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(boss_ids),
            "track_counts": _track_counts(boss_ids),
            "split_counts": _split_counts(boss_ids),
            "task_ids": boss_ids,
        },
        "apex30": {
            "profile": "apex30",
            "description": "30 pure-local Apex-30 high-discrimination tasks (24 Track 1 general_web + 6 Track 2 devtools_debug; 23 dev + 7 public_seeded held-out).",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(apex_ids),
            "track_counts": _track_counts(apex_ids),
            "split_counts": _split_counts(apex_ids),
            "task_ids": apex_ids,
        },
        "dev": {
            "profile": "dev",
            "description": "93 Phase 1 core pure-local dev tasks (Track 1: 64, Track 2: 29) + L0.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": True,
            "experimental": False,
            "task_count": len(dev_ids),
            "track_counts": _track_counts(dev_ids),
            "task_ids": dev_ids,
        },
        "local": _core_profile(
            "local",
            "118 Phase 1 core deterministic pure-local tasks (93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36) + L0.",
        ),
        "core": _core_profile(
            "core",
            "118 Phase 1 core deterministic pure-local tasks (93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36) + L0.",
        ),
        "release": _core_profile(
            "release",
            "Phase 1 Core Benchmark release profile: 118 deterministic pure-local tasks (`experimental=False`; 93 dev + 25 public_seeded held-out; Track 1: 82, Track 2: 36) + L0.",
        ),
        "experimental": {
            "profile": "experimental",
            "description": "Phase 2 Experimental external suites (92 tasks: WebArena 32, REAL v2 28, Live-Web 18, Live-CN 14). Opt-in only; excluded from main leaderboard.",
            "l0_enabled": False,
            "l0_item_count": 0,
            "zero_external_deps": False,
            "experimental": True,
            "task_count": len(experimental_ids),
            "track_counts": _track_counts(experimental_ids),
            "split_counts": _split_counts(experimental_ids),
            "task_ids": experimental_ids,
        },
        "all_with_experimental": {
            "profile": "all_with_experimental",
            "description": "All 210 tasks (118 Phase 1 core + 92 Phase 2 experimental external suites; explicit opt-in only) + L0.",
            "l0_enabled": True,
            "l0_item_count": 40,
            "zero_external_deps": False,
            "experimental": True,
            "task_count": len(all_ids),
            "track_counts": _track_counts(all_ids),
            "split_counts": _split_counts(all_ids),
            "task_ids": all_ids,
        },
    }


def load_all_tasks() -> list[dict[str, Any]]:
    """Load all TaskSpec dicts from canonical Harbor task directories."""
    return load_all_harbor_tasks(SUITES_DIR.parent)


def load_profile(name: str) -> dict[str, Any]:
    path = PROFILES_DIR / f"{name}.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    profiles = build_profiles(load_all_tasks())
    if name not in profiles:
        raise ValueError(f"Unknown profile '{name}'. Available: {sorted(profiles)}")
    return profiles[name]


def load_profile_tasks(name: str) -> list[dict[str, Any]]:
    profile = load_profile(name)
    by_id = {t["task_id"]: t for t in load_all_tasks()}
    return [by_id[tid] for tid in profile["task_ids"]]


if __name__ == "__main__":
    result = validate_harbor_path(SUITES_DIR)
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    raise SystemExit(0 if result.ok else 1)
