"""Cra Browser Bench suites, profiles, and adapters (88 Phase 1 core local + 92 Phase 2 experimental)."""
from .registry import (
    load_all_tasks,
    load_profile,
    load_profile_tasks,
    validate_task_spec,
    write_catalog_and_profiles,
)

__all__ = [
    "load_all_tasks",
    "load_profile",
    "load_profile_tasks",
    "validate_task_spec",
    "write_catalog_and_profiles",
]
