"""Wave B Adapter: WebArena-Verified Hard 3-Site Suite (Shopping / Shopping Admin / Reddit).

Designed for memory hygiene on 32 GB+ workstations (including Apple Silicon):
- Only 3 light & stable sites (Shopping, Shopping Admin, Reddit) totaling ~6-8 GB RAM.
- Runs exclusively in `wave_b` (mutually exclusive with Wave A high-concurrency pool) at
  4-6 workers with per-site write mutex + `env-ctrl` (`:8877`) `/init` resets.
- Gracefully reports transparent `SKIPPED` when Docker or target containers are not running.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUITE_DIR = Path(__file__).resolve().parent
TASKS_PATH = SUITE_DIR / "tasks.json"

WEBARENA_SKIP_MESSAGE = (
    "SKIPPED (webarena docker not running; run docker compose -f docker/docker-compose.webarena.yml up -d)"
)

WEBARENA_SITES: dict[str, dict[str, Any]] = {
    "webarena_shopping": {
        "env_var": "WEBARENA_SHOPPING_URL",
        "port_env_var": "WA_SHOPPING_PORT",
        "default_port": 7770,
        "default_url": "http://127.0.0.1:7770",
        "ctrl_env_var": "WEBARENA_SHOPPING_CTRL_URL",
        "ctrl_port_env_var": "WA_SHOPPING_ENV_CTRL_PORT",
        "default_ctrl_port": 7771,
        "default_ctrl_url": "http://127.0.0.1:7771",
        "service": "shopping",
        "container_name": "cra-bench-webarena-shopping",
        "health_path": "/",
        "ctrl_ready_path": "/status",
        "ctrl_init_path": "/init",
    },
    "webarena_admin": {
        "env_var": "WEBARENA_ADMIN_URL",
        "port_env_var": "WA_SHOPPING_ADMIN_PORT",
        "default_port": 7780,
        "default_url": "http://127.0.0.1:7780",
        "ctrl_env_var": "WEBARENA_ADMIN_CTRL_URL",
        "ctrl_port_env_var": "WA_SHOPPING_ADMIN_ENV_CTRL_PORT",
        "default_ctrl_port": 7781,
        "default_ctrl_url": "http://127.0.0.1:7781",
        "service": "shopping_admin",
        "container_name": "cra-bench-webarena-shopping_admin",
        "health_path": "/admin",
        "ctrl_ready_path": "/status",
        "ctrl_init_path": "/init",
    },
    "webarena_reddit": {
        "env_var": "WEBARENA_REDDIT_URL",
        "port_env_var": "WA_REDDIT_PORT",
        "default_port": 9999,
        "default_url": "http://127.0.0.1:9999",
        "ctrl_env_var": "WEBARENA_REDDIT_CTRL_URL",
        "ctrl_port_env_var": "WA_REDDIT_ENV_CTRL_PORT",
        "default_ctrl_port": 9998,
        "default_ctrl_url": "http://127.0.0.1:9998",
        "service": "reddit",
        "container_name": "cra-bench-webarena-reddit",
        "health_path": "/",
        "ctrl_ready_path": "/status",
        "ctrl_init_path": "/init",
    },
}


def load_webarena_tasks(tasks_path: Path | None = None) -> list[dict[str, Any]]:
    """Load the 32 curated WebArena-Verified 3-site TaskSpec dicts from Harbor directories."""
    if tasks_path is not None and tasks_path.is_file():
        data = json.loads(tasks_path.read_text(encoding="utf-8"))
        return list(data["tasks"] if isinstance(data, dict) else data)
    from cra_bench.harbor import discover_harbor_tasks

    target = tasks_path if tasks_path is not None else SUITE_DIR
    return [pkg.to_task_spec() for pkg in discover_harbor_tasks(target)]


@dataclass
class WaveBStatus:
    docker_available: bool
    sites_ready: dict[str, bool]
    urls: dict[str, str]
    env_ctrl_ready: dict[str, bool] = field(default_factory=dict)
    env_ctrl_urls: dict[str, str] = field(default_factory=dict)
    skip_reason: str | None = None
    launch_hint: str = (
        "docker compose -f docker/docker-compose.webarena.yml up -d "
        "(or export WEBARENA_SHOPPING_URL / WEBARENA_ADMIN_URL / WEBARENA_REDDIT_URL)"
    )

    @property
    def ready(self) -> bool:
        return bool(self.sites_ready and all(self.sites_ready.values()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "docker_available": self.docker_available,
            "sites_ready": self.sites_ready,
            "env_ctrl_ready": self.env_ctrl_ready,
            "urls": self.urls,
            "env_ctrl_urls": self.env_ctrl_urls,
            "skip_reason": self.skip_reason,
            "launch_hint": self.launch_hint,
        }


def _extract_first_number(text: str) -> float | None:
    cleaned = text.replace(",", "")
    matches = re.findall(r"-?\d+(?:\.\d+)?", cleaned)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


class WebArenaWaveBAdapter:
    """Adapter for checking Wave B readiness, resetting sites, resolving URLs, and grading."""

    def __init__(self, timeout_s: float = 2.5) -> None:
        self.timeout_s = timeout_s

    @staticmethod
    def load_tasks() -> list[dict[str, Any]]:
        return load_webarena_tasks()

    def get_site_urls(self) -> dict[str, str]:
        bind_host = os.environ.get("WA_BIND_HOST", "127.0.0.1")
        urls: dict[str, str] = {}
        for name, cfg in WEBARENA_SITES.items():
            explicit = os.environ.get(cfg["env_var"])
            if explicit:
                urls[name] = explicit.rstrip("/")
            else:
                port = os.environ.get(cfg["port_env_var"], str(cfg["default_port"]))
                urls[name] = f"http://{bind_host}:{port}"
        return urls

    def get_env_ctrl_urls(self) -> dict[str, str]:
        bind_host = os.environ.get("WA_BIND_HOST", "127.0.0.1")
        urls: dict[str, str] = {}
        for name, cfg in WEBARENA_SITES.items():
            explicit = os.environ.get(cfg["ctrl_env_var"])
            if explicit:
                urls[name] = explicit.rstrip("/")
            else:
                port = os.environ.get(cfg["ctrl_port_env_var"], str(cfg["default_ctrl_port"]))
                urls[name] = f"http://{bind_host}:{port}"
        return urls

    def check_docker(self) -> bool:
        if not shutil.which("docker"):
            return False
        try:
            proc = subprocess.run(
                ["docker", "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def _probe_http(self, url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=self.timeout_s) as resp:
                return 200 <= resp.status < 400
        except Exception:
            return False

    def _probe_env_ctrl(self, url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=self.timeout_s) as resp:
                if not (200 <= resp.status < 400):
                    return False
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict) and "success" in data:
                        return bool(data["success"])
                except json.JSONDecodeError:
                    pass
                return True
        except Exception:
            return False

    def probe_readiness(self, required_sites: list[str] | None = None) -> WaveBStatus:
        docker_ok = self.check_docker()
        urls = self.get_site_urls()
        ctrl_urls = self.get_env_ctrl_urls()
        target_sites = required_sites or list(WEBARENA_SITES.keys())
        sites_ready: dict[str, bool] = {}
        env_ctrl_ready: dict[str, bool] = {}

        for name in target_sites:
            cfg = WEBARENA_SITES[name]
            site_ok = self._probe_http(urls[name] + cfg["health_path"])
            ctrl_ok = self._probe_env_ctrl(ctrl_urls[name] + cfg["ctrl_ready_path"])
            sites_ready[name] = site_ok
            env_ctrl_ready[name] = ctrl_ok

        skip_reason = None
        if not all(sites_ready.values()):
            skip_reason = WEBARENA_SKIP_MESSAGE

        return WaveBStatus(
            docker_available=docker_ok,
            sites_ready=sites_ready,
            env_ctrl_ready=env_ctrl_ready,
            urls=urls,
            env_ctrl_urls=ctrl_urls,
            skip_reason=skip_reason,
        )

    def reset_site(self, site: str, *, wait_ready_s: float = 60.0) -> dict[str, Any]:
        """Reset a WebArena site via its `env-ctrl` POST /init endpoint and wait for /is_ready."""
        if site not in WEBARENA_SITES:
            return {"ok": False, "site": site, "error": f"Unknown WebArena site: {site}"}
        cfg = WEBARENA_SITES[site]
        ctrl_base = self.get_env_ctrl_urls()[site]
        init_url = ctrl_base + cfg["ctrl_init_path"]
        ready_url = ctrl_base + cfg["ctrl_ready_path"]

        req = urllib.request.Request(init_url, data=b"", method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                init_status = resp.status
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return {"ok": False, "site": site, "http_status": err.code, "error": f"POST /init HTTP {err.code}"}
        except Exception as exc:
            return {"ok": False, "site": site, "http_status": 0, "error": str(exc)}

        deadline = time.monotonic() + max(0.0, wait_ready_s)
        ready = False
        while time.monotonic() <= deadline:
            if self._probe_env_ctrl(ready_url):
                ready = True
                break
            time.sleep(1.0)

        return {
            "ok": (200 <= init_status < 300) and ready,
            "site": site,
            "init_status": init_status,
            "ready": ready,
            "response_snippet": body[:300],
        }

    def resolve_start_url(self, task: dict[str, Any]) -> str:
        urls = self.get_site_urls()
        base = urls.get(task["target_app"], urls["webarena_shopping"])
        path = task.get("start_path", "/")
        if not path.startswith("/"):
            path = "/" + path
        return f"{base}{path}"

    def evaluate_submission(
        self,
        task: dict[str, Any],
        answer_text: str | None = None,
        state_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Deterministic evaluation for WebArena-Verified 3-site tasks."""
        spec = task.get("check_spec", {}) or {}
        eval_type = spec.get("eval_type", "string_match")
        ans = (answer_text or "").strip()
        ans_low = ans.lower()

        if eval_type == "string_match":
            must_include = [str(x).lower() for x in spec.get("must_include", [])]
            ok = bool(ans) and all(tok in ans_low for tok in must_include)
            return {"ok": ok, "score": 1.0 if ok else 0.0, "eval_type": eval_type, "must_include": must_include}

        if eval_type == "token_groups":
            groups = spec.get("required_groups", [])
            missing_groups: list[list[str]] = []
            for grp in groups:
                aliases = [str(a).lower() for a in (grp if isinstance(grp, list) else [grp])]
                if not any(alias in ans_low for alias in aliases):
                    missing_groups.append(aliases)
            ok = bool(ans) and bool(groups) and not missing_groups
            return {
                "ok": ok,
                "score": 1.0 if ok else 0.0,
                "eval_type": eval_type,
                "missing_groups": missing_groups,
            }

        if eval_type == "numeric_tolerance":
            expected = float(spec.get("expected_value", 0.0))
            tol = float(spec.get("tolerance", 0.01))
            got: float | None = None
            try:
                got = float(ans.replace("$", "").replace(",", ""))
            except Exception:
                got = _extract_first_number(ans)
            ok = got is not None and abs(got - expected) <= tol
            return {"ok": ok, "score": 1.0 if ok else 0.0, "expected": expected, "got": got, "tolerance": tol}

        if eval_type == "json_records":
            expected_records = spec.get("expected_records", [])
            if not expected_records or not ans:
                return {"ok": False, "score": 0.0, "eval_type": eval_type, "reason": "Empty answer or spec"}
            # Check that every non-null leaf value across expected records appears in the structured answer
            missing_values: list[str] = []
            for rec in expected_records:
                if isinstance(rec, dict):
                    for val in rec.values():
                        if val is None:
                            continue
                        sval = str(val).lower()
                        if sval not in ans_low:
                            missing_values.append(str(val))
                else:
                    sval = str(rec).lower()
                    if sval not in ans_low:
                        missing_values.append(str(rec))
            ok = not missing_values
            return {
                "ok": ok,
                "score": 1.0 if ok else 0.0,
                "eval_type": eval_type,
                "missing_values": missing_values,
            }

        if eval_type == "state_predicate":
            snap = state_snapshot or {}
            predicates = spec.get("expected_fields", {})
            ok = bool(predicates) and all(snap.get(k) == v for k, v in predicates.items())
            return {"ok": ok, "score": 1.0 if ok else 0.0, "expected_fields": predicates}

        return {"ok": False, "score": 0.0, "error": f"Unsupported eval_type: {eval_type}"}
