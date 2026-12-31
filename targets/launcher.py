"""Unified target launcher for all 6 Cra Browser Bench local target applications.

Supports:
- Starting a subset or all 6 local target apps (`ardia_anchor`, `cra_ui_hell`,
  `xinglan_workspace`, `vault_flow`, `devlab_debug`, `apex_arena`)
- Concurrent instances via `PORT_OFFSET` / `BENCH_PORT_OFFSET` or OS dynamic ports (`dynamic_ports=True`)
- Direct Control Port `/api/reset` and `/api/check` client methods
- CLI invocation: `python -m targets.launcher --apps all --dynamic-ports`
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from targets.apex_arena.app import ApexArenaApp
from targets.ardia_anchor.app import ArdiaAnchorApp
from targets.common.base_server import DualPortTargetApp, TargetEndpoint
from targets.cra_ui_hell.app import CraUIHellApp
from targets.devlab_debug.app import DevLabDebugApp
from targets.vault_flow.app import VaultFlowApp
from targets.xinglan_workspace.app import XingLanWorkspaceApp

APP_REGISTRY: dict[str, type[DualPortTargetApp]] = {
    "ardia_anchor": ArdiaAnchorApp,
    "cra_ui_hell": CraUIHellApp,
    "xinglan_workspace": XingLanWorkspaceApp,
    "vault_flow": VaultFlowApp,
    "devlab_debug": DevLabDebugApp,
    "apex_arena": ApexArenaApp,
}

# Canonical prompt URL placeholders injected for multi-app Boss tasks
APP_URL_PLACEHOLDERS: dict[str, str] = {
    "ardia_anchor": "{{URL_ARDIA}}",
    "cra_ui_hell": "{{URL_UIHELL}}",
    "xinglan_workspace": "{{URL_XINGLAN}}",
    "vault_flow": "{{URL_VAULT}}",
    "devlab_debug": "{{URL_DEVLAB}}",
    "apex_arena": "{{URL_APEX}}",
}


def render_prompt_urls(
    prompt: str,
    endpoints: dict[str, TargetEndpoint],
    *,
    scenario: str | None = None,
    seed: str | None = None,
) -> str:
    """Replace `{{URL_<APP>}}` placeholders in a task prompt with live target main URLs."""
    rendered = prompt
    for app_name, placeholder in APP_URL_PLACEHOLDERS.items():
        if placeholder in rendered and app_name in endpoints:
            base = endpoints[app_name].main_url.rstrip("/")
            if scenario:
                url_val = f"{base}/?scenario={scenario}&seed={seed or 'dev-v1'}"
            else:
                url_val = base
            rendered = rendered.replace(placeholder, url_val)
    return rendered


class TargetLauncher:
    """Context manager & lifecycle controller for local benchmark target apps."""

    def __init__(self, port_offset: int | None = None, dynamic_ports: bool = True) -> None:
        self.port_offset = port_offset
        self.dynamic_ports = dynamic_ports
        self.apps: dict[str, DualPortTargetApp] = {}
        self.endpoints: dict[str, TargetEndpoint] = {}

    def start(self, app_names: list[str] | None = None) -> dict[str, TargetEndpoint]:
        names = list(APP_REGISTRY.keys()) if not app_names or "all" in app_names else list(app_names)
        for name in names:
            if name not in APP_REGISTRY:
                raise ValueError(f"Unknown target app: {name}. Available: {sorted(APP_REGISTRY)}")
            if name in self.apps:
                continue
            app = APP_REGISTRY[name]()
            ep = app.start(port_offset=self.port_offset, dynamic_ports=self.dynamic_ports)
            self.apps[name] = app
            self.endpoints[name] = ep
        return dict(self.endpoints)

    def start_for_task(
        self,
        target_app: str,
        extra_target_apps: list[str] | None = None,
        *,
        scenario: str | None = None,
        seed: str = "dev-v1",
    ) -> dict[str, TargetEndpoint]:
        """Start primary + extra target apps for a single-app or multi-app task and reset them."""
        ordered: list[str] = []
        for name in [target_app, *(extra_target_apps or [])]:
            if name and name not in ordered:
                ordered.append(name)
        eps = self.start(ordered)
        if scenario:
            self.reset_all(ordered, scenario=scenario, seed=seed)
        return {name: eps[name] for name in ordered}

    def stop_all(self) -> None:
        for app in list(self.apps.values()):
            app.stop()
        self.apps.clear()
        self.endpoints.clear()

    def reset(self, app_name: str, scenario: str, seed: str = "dev-v1") -> dict[str, Any]:
        ep = self.endpoints[app_name]
        req = urllib.request.Request(
            f"{ep.control_url}/api/reset",
            data=json.dumps({"scenario": scenario, "seed": seed}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def reset_all(
        self, app_names: list[str], scenario: str, seed: str = "dev-v1"
    ) -> dict[str, dict[str, Any]]:
        """Reset every participating app in a multi-app task to the exact same (scenario, seed)."""
        return {name: self.reset(name, scenario=scenario, seed=seed) for name in app_names}

    def check(self, app_name: str, scenario: str | None = None) -> dict[str, Any]:
        ep = self.endpoints[app_name]
        url = f"{ep.control_url}/api/check"
        if scenario:
            url += f"?scenario={scenario}"
        with urllib.request.urlopen(url, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def check_multi(
        self, app_names: list[str], scenario: str | None = None
    ) -> dict[str, Any]:
        """Deterministically evaluate and aggregate `/api/check` across multiple participating apps."""
        per_app: dict[str, dict[str, Any]] = {}
        all_raw = True
        any_direct_api = False
        total_page_loads = 0
        total_valid_writes = 0
        total_direct_writes = 0
        total_synth = 0

        for name in app_names:
            res = self.check(name, scenario=scenario)
            per_app[name] = res
            app_raw = bool(res.get("pass_raw", res.get("ok", False)))
            if not app_raw:
                all_raw = False
            ac = res.get("anti_cheat") or {}
            if ac.get("direct_api"):
                any_direct_api = True
            total_page_loads += int(ac.get("page_loads", 0) or 0)
            total_valid_writes += int(ac.get("valid_nonce_writes", 0) or 0)
            total_direct_writes += int(ac.get("direct_api_writes", 0) or 0)
            total_synth += int(ac.get("synthetic_telemetry_events", 0) or 0)

        all_clean = bool(app_names) and all_raw and not any_direct_api
        return {
            "ok": all_clean,
            "pass_raw": bool(app_names) and all_raw,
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

    def health_all(self) -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for name, ep in self.endpoints.items():
            with urllib.request.urlopen(f"{ep.control_url}/health", timeout=5) as resp:
                results[name] = json.loads(resp.read().decode("utf-8"))
        return results

    def __enter__(self) -> "TargetLauncher":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop_all()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch Cra Browser Bench local target servers")
    parser.add_argument("--apps", default="all", help="Comma-separated app names or 'all'")
    parser.add_argument("--port-offset", type=int, default=0, help="Port offset for multi-instance runs")
    parser.add_argument("--dynamic-ports", action="store_true", help="Bind OS-assigned ephemeral ports")
    parser.add_argument("--once-json", action="store_true", help="Print endpoints JSON, healthcheck, and exit")
    args = parser.parse_args(argv)

    app_list = [a.strip() for a in args.apps.split(",") if a.strip()]
    launcher = TargetLauncher(port_offset=args.port_offset, dynamic_ports=args.dynamic_ports)
    endpoints = launcher.start(app_list)
    summary = {name: ep.to_dict() for name, ep in endpoints.items()}
    print(json.dumps({"ok": True, "endpoints": summary}, indent=2, ensure_ascii=False), flush=True)

    if args.once_json:
        launcher.health_all()
        launcher.stop_all()
        return 0

    stop_flag = False

    def _handle_sig(_sig: int, _frame: Any) -> None:
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)
    while not stop_flag:
        time.sleep(0.25)
    launcher.stop_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
