"""Public task metadata and release suite detection."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from cra_bench.scoring.aggregate import _is_experimental_record

APEX_CATEGORIES = {
    "v": ("vision_spatial", "Apex-30 · Vision / Spatial / Layout", r"V[1-6]_"),
    "d": ("high_dom_density", "Apex-30 · High DOM Density", r"D12_high_dom_density$"),
    "w": ("widget_hell", "Apex-30 · Widget Hell", r"W[1-7]_"),
    "h": ("multitab_long_horizon", "Apex-30 · Multi-Tab / Long Horizon", r"H[1-5]_"),
}
TASK_FIELDS = ("suite", "track", "wave", "split", "grading_mode", "tags", "timeout_s", "token_budget")


def resource_file(name: str, fallback: Path):
    try:
        bundled = resources.files("cra_bench.site._resources").joinpath(name)
        if bundled.is_file():
            return bundled
    except ModuleNotFoundError:
        pass
    return fallback


def apex_category(task: dict[str, Any]) -> str | None:
    if task.get("suite") != "l1a_apex":
        return None
    tid = task["task_id"]
    match = re.match(r"apex_([vdwh])b?\d+_", tid)
    tags = task.get("tags") or []
    matches = [key for key, (_, _, pattern) in APEX_CATEGORIES.items() if any(re.match(pattern, t) for t in tags)]
    if match is None or "apex" not in tags or matches != [match[1]]:
        raise ValueError(f"Inconsistent Apex task category: {tid}")
    return APEX_CATEGORIES[match[1]][0]


@dataclass(frozen=True)
class TaskCatalog:
    tasks: dict[str, dict[str, Any]]
    release_ids: frozenset[str]
    baseline_ids: frozenset[str]
    experimental_ids: frozenset[str]

    def detect_suite(self, task_ids: set[str]) -> str:
        core = task_ids - self.experimental_ids
        if len(core) == 118 and core == self.release_ids:
            return "v2"
        if len(core) == 88 and core == self.baseline_ids:
            return "v1"
        return "custom"

    def is_experimental(self, rec: dict[str, Any]) -> bool:
        return rec["task_id"] in self.experimental_ids or _is_experimental_record(rec)

    def public_meta(self, rec: dict[str, Any]) -> dict[str, Any]:
        tid = rec["task_id"]
        task = self.tasks.get(tid, rec)
        fields = {}
        for key in TASK_FIELDS:
            value = task.get(key)
            if key == "tags":
                fields[key] = [tag for tag in value if isinstance(tag, str)] if isinstance(value, list) else []
            elif key in {"timeout_s", "token_budget"}:
                fields[key] = value if type(value) is int and value >= 0 else None
            else:
                fields[key] = value if isinstance(value, str) and value else None
        return {"task_id": tid, **fields, "apex_category": apex_category({"task_id": tid, **fields})}


def load_task_catalog(repo_root: Path) -> TaskCatalog:
    locked = resource_file("tasks_locked.json", repo_root / "suites/tasks_locked.json")
    release = resource_file("release.json", repo_root / "suites/profiles/release.json")
    rows = json.loads(locked.read_text(encoding="utf-8"))["tasks"]
    tasks = {row["task_id"]: row for row in rows}
    experimental = frozenset(tid for tid, row in tasks.items() if _is_experimental_record(row))
    release_ids = frozenset(json.loads(release.read_text(encoding="utf-8"))["task_ids"]) - experimental
    if not release_ids <= tasks.keys() or len(tasks) != len(rows):
        raise ValueError("Inconsistent locked task catalog and release profile")
    baseline = frozenset(tid for tid in release_ids if tasks[tid]["suite"] != "l1a_apex")
    catalog = TaskCatalog({}, release_ids, baseline, experimental)
    return TaskCatalog({tid: catalog.public_meta(row) for tid, row in tasks.items()}, release_ids, baseline, experimental)
