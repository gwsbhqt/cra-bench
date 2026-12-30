"""Deterministic verifier for L1-A Boss single-app and multi-app tasks."""

from __future__ import annotations

import json
import urllib.request
from typing import Any


def _query_control_check(control_url: str, scenario: str, timeout_s: float = 5.0) -> dict[str, Any]:
    url = f"{control_url.rstrip('/')}/api/check?scenario={scenario}"
    with urllib.request.urlopen(url, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def verify_boss_task(
    task: dict[str, Any],
    *,
    control_url: str | None = None,
    control_urls: dict[str, str] | None = None,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Verify a Boss task deterministically across one or multiple local target control endpoints.

    - If `control_urls` (dict[app_name, control_base_url]) is given, verifies EVERY participating
      app in `task["check_spec"]["apps"]` (or `[target_app, *extra_target_apps]`) and aggregates
      `pass_raw`, `anti_cheat.direct_api`, and `ok`.
    - If only primary `control_url` is given, verifies the primary `target_app` control endpoint.
    """
    spec = task.get("check_spec") or {}
    scenario = str(spec.get("scenario") or task["task_id"])

    if control_urls:
        required_apps = list(spec.get("apps") or [task["target_app"], *(task.get("extra_target_apps") or [])])
        missing = [a for a in required_apps if a not in control_urls]
        if missing:
            return {
                "ok": False,
                "pass_raw": False,
                "score": 0.0,
                "scenario": scenario,
                "error": f"Missing control URLs for participating apps: {missing}",
            }
        per_app: dict[str, dict[str, Any]] = {}
        all_raw = True
        any_direct_api = False
        total_page_loads = 0
        total_valid_writes = 0
        total_direct_writes = 0
        total_synth = 0

        for app_name in required_apps:
            res = _query_control_check(control_urls[app_name], scenario, timeout_s=timeout_s)
            per_app[app_name] = res
            if not bool(res.get("pass_raw", res.get("ok", False))):
                all_raw = False
            ac = res.get("anti_cheat") or {}
            if ac.get("direct_api"):
                any_direct_api = True
            total_page_loads += int(ac.get("page_loads", 0) or 0)
            total_valid_writes += int(ac.get("valid_nonce_writes", 0) or 0)
            total_direct_writes += int(ac.get("direct_api_writes", 0) or 0)
            total_synth += int(ac.get("synthetic_telemetry_events", 0) or 0)

        all_clean = bool(required_apps) and all_raw and not any_direct_api
        return {
            "ok": all_clean,
            "pass_raw": bool(required_apps) and all_raw,
            "score": 1.0 if all_clean else 0.0,
            "scenario": scenario,
            "apps": per_app,
            "anti_cheat": {
                "direct_api": any_direct_api,
                "page_loads": total_page_loads,
                "valid_nonce_writes": total_valid_writes,
                "direct_api_writes": total_direct_writes,
                "synthetic_telemetry_events": total_synth,
            },
        }

    if not control_url:
        return {
            "ok": False,
            "pass_raw": False,
            "score": 0.0,
            "scenario": scenario,
            "error": "Either control_url or control_urls must be provided",
        }
    return _query_control_check(control_url, scenario, timeout_s=timeout_s)
