"""App 6: Apex Arena - High-Discrimination 30-Task Local Target Application (MIT).

Modular dual-port (+ optional auxiliary origin) pure-local HTTP server hosting all 30
`l1a_apex` scenarios across four cleanly separated category submodules:
- Category 1 (`vision_scenarios.py`): 8 Pure Vision / Spatial / Layout Bug-Hunting tasks
- Category 2 (`dense_dom_scenarios.py`): 7 High-DOM-Density Enterprise App tasks (5k-15k nodes)
- Category 3 (`widget_hell_scenarios.py`): 8 Modern Frontend Widget Hell tasks
- Category 4 (`horizon_scenarios.py`): 7 Ultra-Long-Horizon Multi-Tab & State Machine tasks
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

from targets.apex_arena import (
    dense_dom_scenarios,
    horizon_scenarios,
    vision_scenarios,
    widget_hell_scenarios,
)
from targets.common.base_server import DualPortTargetApp

_CATEGORY_MODULES: tuple[ModuleType, ...] = (
    vision_scenarios,
    dense_dom_scenarios,
    widget_hell_scenarios,
    horizon_scenarios,
)

_SCENARIO_TO_MODULE: dict[str, ModuleType] = {}
for _mod in _CATEGORY_MODULES:
    for _sc in _mod.SCENARIOS:
        if _sc in _SCENARIO_TO_MODULE:
            raise ValueError(f"Duplicate Apex scenario '{_sc}' across category modules")
        _SCENARIO_TO_MODULE[_sc] = _mod


class ApexArenaApp(DualPortTargetApp):
    """Modular local target application serving all 30 L1-A Apex-30 scenarios."""

    app_name = "apex_arena"
    default_main_port = 18160
    default_control_port = 19160
    default_aux_port = 18260
    scenarios = [sc for mod in _CATEGORY_MODULES for sc in mod.SCENARIOS]

    def _module_for(self, scenario: str | None = None) -> ModuleType:
        sc = scenario or self.active_scenario
        mod = _SCENARIO_TO_MODULE.get(sc)
        if mod is None:
            raise ValueError(f"Unknown Apex Arena scenario: {sc!r}")
        return mod

    def init_scenario(self, scenario: str, seed: str) -> None:
        with self._lock:
            self._module_for(scenario).init_scenario(self, scenario, seed)

    def evaluate_scenario(self, scenario: str) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            return self._module_for(scenario).evaluate_scenario(self, scenario)

    def handle_main_request(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Any,
        body: bytes,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        with self._lock:
            req_sc: str | None = None
            if path.startswith("/assets/apex/"):
                cand = (query.get("s") or [None])[0]
                if cand and cand in _SCENARIO_TO_MODULE:
                    req_sc = cand
            mod = self._module_for(req_sc or self.active_scenario)
            return mod.handle_request(self, method, path, query, headers, body)

    def handle_aux_request(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Any,
        body: bytes,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        with self._lock:
            mod = self._module_for(self.active_scenario)
            aux_fn = getattr(mod, "handle_aux_request", None)
            if callable(aux_fn):
                return aux_fn(self, method, path, query, headers, body)
            return (404, "text/plain; charset=utf-8", b"Aux Not Found", {})
