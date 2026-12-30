"""L1-A Boss Suite: 20 High-Difficulty Long-Chain Compound Tasks (14 Track 1 + 6 Track 2)."""

from suites.l1a_boss.catalog import (
    BOSS_CATALOG_PATH,
    BOSS_PROFILE_PATH,
    build_boss_profile,
    build_boss_tasks,
    get_boss_task,
    load_boss_tasks,
    write_boss_catalog_and_profile,
)
from suites.l1a_boss.verifier import verify_boss_task

__all__ = [
    "BOSS_CATALOG_PATH",
    "BOSS_PROFILE_PATH",
    "build_boss_profile",
    "build_boss_tasks",
    "get_boss_task",
    "load_boss_tasks",
    "verify_boss_task",
    "write_boss_catalog_and_profile",
]
