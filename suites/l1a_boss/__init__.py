"""L1-A Boss Suite: 20 High-Difficulty Long-Chain Compound Tasks (Harbor SSOT)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cra_bench.harbor import load_suite_harbor_tasks
from suites.l1a_boss.verifier import verify_boss_task

BOSS_DIR = Path(__file__).resolve().parent
BOSS_PROFILE_PATH = BOSS_DIR.parent / "profiles" / "boss.json"


def load_boss_tasks(suite_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load the 20 canonical Boss tasks from Harbor directories."""
    if suite_dir is not None:
        from cra_bench.harbor import discover_harbor_tasks

        return [p.to_task_spec() for p in discover_harbor_tasks(suite_dir)]
    return load_suite_harbor_tasks("l1a_boss")


def get_boss_task(task_id: str) -> dict[str, Any]:
    """Return a single Boss TaskSpec dict by task_id."""
    for task in load_boss_tasks():
        if task["task_id"] == task_id:
            return task
    raise KeyError(f"Unknown Boss task_id: {task_id}")


__all__ = [
    "BOSS_DIR",
    "BOSS_PROFILE_PATH",
    "get_boss_task",
    "load_boss_tasks",
    "verify_boss_task",
]
