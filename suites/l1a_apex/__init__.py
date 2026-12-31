"""L1-A Apex-30 high-discrimination local deterministic task suite (Harbor SSOT)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cra_bench.harbor import load_suite_harbor_tasks

APEX_DIR = Path(__file__).resolve().parent
APEX_PROFILE_PATH = APEX_DIR.parent / "profiles" / "apex30.json"


def load_apex_tasks(suite_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load the 30 canonical Apex-30 tasks from Harbor directories."""
    if suite_dir is not None:
        from cra_bench.harbor import discover_harbor_tasks

        return [p.to_task_spec() for p in discover_harbor_tasks(suite_dir)]
    return load_suite_harbor_tasks("l1a_apex")


def get_apex_task(task_id: str) -> dict[str, Any]:
    """Return a single Apex-30 TaskSpec dict by task_id."""
    for task in load_apex_tasks():
        if task["task_id"] == task_id:
            return task
    raise KeyError(f"Unknown Apex-30 task_id: {task_id}")


__all__ = [
    "APEX_DIR",
    "APEX_PROFILE_PATH",
    "get_apex_task",
    "load_apex_tasks",
]
