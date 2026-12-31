"""L1-C Adapter: REAL Bench v2 Audited Clean 28-Task Set + Coordinator Direct /finish Reader.

Key engineering guarantees:
1. Uses verified HTTP-200 REAL Bench v2 hosted deployments (`*-real-sites.vercel.app`)
   and explicitly excludes broken upstream tasks (404 sites like zilloft, empty 0-byte
   eval scripts like gocalendar-11, zero-action false passes like gomail-21).
2. Coordinator initializes `/config` before/within the browser session and reads `/finish`
   directly after `pi` finishes or times out, completely decoupled from agent termination.
3. Deterministic evaluation runs audited Apache-2.0 REAL v2 Python eval scripts against
   the captured `/finish` state diff, guarded by a strict zero-action empty-state check.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SUITE_DIR = Path(__file__).resolve().parent
EVAL_SCRIPTS_DIR = SUITE_DIR

# Upstream tasks audited out under the 5-Gate Task Audit Policy
EXCLUDED_UPSTREAM_TASKS: dict[str, str] = {
    "v2.zilloft-15": "Upstream v2 zilloft deployment returns HTTP 404",
    "v2.zilloft-2": "Upstream v2 zilloft deployment returns HTTP 404",
    "v2.marrisuite-8": "Excluded single-task hotel outlier / legacy eval variance",
    "v2.gomail-21": "Empty state {} passes zero-action negative gate",
    "v2.gocalendar-8": "Hardcoded UTC hour / year window fails timezone invariance",
    "v2.gocalendar-11": "Upstream eval_gocalendar_11.py is empty (0 bytes)",
    "v2.staynb-14": "Frontend listing schema diverges from upstream eval assertion",
    "v2.omnizon-29": "Unreachable SKU / Safe Browsing alias mismatch",
}

# Verified live HTTP-200 REAL Bench v2 hosted app base URLs (audited from agi-inc/agisdk v2)
REAL_V2_APP_URLS: dict[str, str] = {
    "omnizon": "https://amazon-omnizon-z1-rea-lr9f-agi7-xw2-pq6s-git-b7a192-real-sites.vercel.app",
    "dashdish": "https://real-dashdish-1rmq4pjxg-real-sites.vercel.app",
    "staynb": "https://real-staynb-jbf17z6s2-real-sites.vercel.app",
    "gomail": "https://real-gomail-1glk4rtaf-real-sites.vercel.app",
    "gocalendar": "https://real-gocalendar-n1nw9ran1-real-sites.vercel.app",
    "marrisuite": "https://real-marrisuite-jwg9pwssr-real-sites.vercel.app",
    "udriver": "https://real-udriver-3ufk0q1v4-real-sites.vercel.app",
    "networkin": "https://real-networkin-mtmzp58l6-real-sites.vercel.app",
    "opendining": "https://real-opendining-fdcw98zrb-real-sites.vercel.app",
    "topwork": "https://real-topwork-git-v2-all-real-sites.vercel.app",
}


def load_real_v2_tasks(tasks_path: Path | None = None) -> list[dict[str, Any]]:
    """Load the 28 audited REAL Bench v2 TaskSpec dicts from Harbor directories."""
    if tasks_path is not None and tasks_path.is_file():
        data = json.loads(tasks_path.read_text(encoding="utf-8"))
        return list(data["tasks"] if isinstance(data, dict) else data)
    from cra_bench.harbor import discover_harbor_tasks

    target = tasks_path if tasks_path is not None else SUITE_DIR
    return [pkg.to_task_spec() for pkg in discover_harbor_tasks(target)]


def _is_zero_action_empty_state(finish_payload: dict[str, Any]) -> bool:
    """Reject empty or unmutated /finish payloads so zero-action runs can never false-pass."""
    if not finish_payload:
        return True
    diff_val = finish_payload.get("differences")
    init_final = finish_payload.get("initialfinaldiff")
    action_history = finish_payload.get("actionhistory")
    action_count = finish_payload.get("action_count")

    # Explicit empty differences dict with no recorded actions
    if diff_val == {} and not action_count and not init_final:
        return True

    # Both diff containers empty and action history only contains config initialization (<= 1)
    def _empty_diff_tree(obj: Any) -> bool:
        if not obj:
            return True
        if isinstance(obj, dict):
            return all(_empty_diff_tree(v) for v in obj.values())
        if isinstance(obj, list):
            return len(obj) == 0
        return False

    has_diff_keys = ("differences" in finish_payload) or ("initialfinaldiff" in finish_payload)
    if has_diff_keys and _empty_diff_tree(diff_val) and _empty_diff_tree(init_final):
        hist_len = len(action_history) if isinstance(action_history, list) else int(action_count or 0)
        if hist_len <= 1:
            return True
    return False


class REALV2Adapter:
    """Coordinator-side config URL builder, direct `/finish` reader, and deterministic evaluator."""

    def __init__(
        self,
        base_override: str | None = None,
        timeout_s: float = 15.0,
        eval_scripts_dir: Path | None = None,
    ) -> None:
        self.base_override = base_override or os.environ.get("REAL_V2_BASE_URL")
        self.timeout_s = timeout_s
        self.eval_scripts_dir = Path(eval_scripts_dir) if eval_scripts_dir else EVAL_SCRIPTS_DIR

    @staticmethod
    def load_tasks() -> list[dict[str, Any]]:
        return load_real_v2_tasks()

    def get_app_base_url(self, app_slug: str, task: dict[str, Any] | None = None) -> str:
        if self.base_override:
            return self.base_override.rstrip("/")
        if task:
            spec_url = (task.get("check_spec") or {}).get("base_url")
            if isinstance(spec_url, str) and spec_url.strip():
                return spec_url.rstrip("/")
        clean_slug = app_slug.removeprefix("real_v2_")
        return REAL_V2_APP_URLS.get(clean_slug, f"https://real-{clean_slug}.vercel.app")

    def build_config_url(
        self,
        app_slug: str,
        run_id: str,
        task_id: str,
        *,
        latency_ms: int = 0,
        task: dict[str, Any] | None = None,
    ) -> str:
        base = self.get_app_base_url(app_slug, task=task)
        return f"{base}/config?run_id={run_id}&task_id={task_id}&latency={latency_ms}"

    def build_finish_url(
        self,
        app_slug: str,
        run_id: str | None = None,
        *,
        task: dict[str, Any] | None = None,
    ) -> str:
        base = self.get_app_base_url(app_slug, task=task)
        if run_id:
            return f"{base}/finish?run_id={run_id}"
        return f"{base}/finish"

    def probe_url(self, url: str) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "CraBench-REALv2Probe/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return {"ok": 200 <= resp.status < 400, "http_status": resp.status, "url": url}
        except urllib.error.HTTPError as err:
            return {"ok": False, "http_status": err.code, "url": url, "error": f"HTTP {err.code}"}
        except Exception as exc:
            return {"ok": False, "http_status": 0, "url": url, "error": str(exc)}

    def probe_task_endpoints(self, task: dict[str, Any]) -> dict[str, Any]:
        """Verify `/`, `/config`, and `/finish` all respond HTTP 200 for a REAL v2 task."""
        spec = task.get("check_spec") or {}
        slug = str(spec.get("app_slug") or task.get("target_app", "")).removeprefix("real_v2_")
        upstream_id = str(spec.get("upstream_task_id") or task.get("task_id", ""))
        base = self.get_app_base_url(slug, task=task)
        r_root = self.probe_url(base)
        r_cfg = self.probe_url(self.build_config_url(slug, "0", upstream_id, task=task))
        r_fin = self.probe_url(self.build_finish_url(slug, task=task))
        return {
            "task_id": task.get("task_id"),
            "upstream_task_id": upstream_id,
            "app_slug": slug,
            "base_url": base,
            "ok": bool(r_root["ok"] and r_cfg["ok"] and r_fin["ok"]),
            "root_status": r_root["http_status"],
            "config_status": r_cfg["http_status"],
            "finish_status": r_fin["http_status"],
        }

    def read_finish_direct(self, finish_url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        """Coordinator-level direct HTTP read of `/finish` (for API or test servers returning JSON)."""
        req = urllib.request.Request(
            finish_url,
            headers=headers or {"Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    payload = {"raw_html": raw[:2000]}
                return {"ok": True, "http_status": resp.status, "payload": payload}
        except urllib.error.HTTPError as err:
            return {"ok": False, "http_status": err.code, "error": f"HTTP {err.code}", "payload": None}
        except Exception as exc:
            return {"ok": False, "http_status": 0, "error": str(exc), "payload": None}

    def resolve_eval_script_path(self, script_name: str, task_id: str | None = None) -> Path | None:
        """Resolve a REAL v2 eval script inside its Harbor task `tests/` dir (or custom dir)."""
        direct = self.eval_scripts_dir / script_name
        if direct.is_file():
            return direct
        if task_id:
            cand = SUITE_DIR / task_id / "tests" / script_name
            if cand.is_file():
                return cand
        for match in sorted(SUITE_DIR.glob(f"*/tests/{script_name}")):
            if match.is_file():
                return match
        return None

    def run_eval_script(
        self,
        script_name: str,
        finish_payload: dict[str, Any],
        *,
        task_id: str | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        """Execute a vendored deterministic REAL v2 Python evaluator script against finish JSON."""
        script_path = self.resolve_eval_script_path(script_name, task_id=task_id)
        if script_path is None:
            return {
                "ok": False,
                "score": 0.0,
                "error": f"Eval script not found: {script_name}",
                "script": script_name,
            }

        temp_path: str | None = None
        try:
            fd, temp_path = tempfile.mkstemp(prefix="realv2_eval_", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(finish_payload, fh, ensure_ascii=False)
            proc = subprocess.run(
                [sys.executable, str(script_path), temp_path],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            stdout = (proc.stdout or "").strip()
            stderr = (proc.stderr or "").strip()
            ok = proc.returncode == 0 and "SUCCESS" in stdout.upper()
            return {
                "ok": ok,
                "score": 1.0 if ok else 0.0,
                "script": script_name,
                "stdout": stdout[:500],
                "stderr": stderr[:500] if stderr else None,
                "return_code": proc.returncode,
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "score": 0.0,
                "script": script_name,
                "error": f"Eval script timed out after {timeout_s}s",
            }
        except Exception as exc:
            return {
                "ok": False,
                "score": 0.0,
                "script": script_name,
                "error": str(exc),
            }
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    def evaluate_finish_payload(
        self,
        task: dict[str, Any],
        finish_payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Deterministic state check with zero-action empty-state guard and script evaluation."""
        if not finish_payload or not isinstance(finish_payload, dict):
            return {"ok": False, "score": 0.0, "reason": "Empty or missing /finish payload"}
        if "raw_html" in finish_payload and "differences" not in finish_payload and "initialfinaldiff" not in finish_payload:
            return {
                "ok": False,
                "score": 0.0,
                "reason": "Received unrendered HTML shell from /finish; browser-side <pre> read required",
            }
        if _is_zero_action_empty_state(finish_payload):
            return {"ok": False, "score": 0.0, "reason": "Zero-action empty state rejected"}

        spec = task.get("check_spec", {}) or {}
        script_name = spec.get("eval_script")
        if isinstance(script_name, str) and script_name.strip():
            script_res = self.run_eval_script(
                script_name.strip(),
                finish_payload,
                task_id=str(task.get("task_id") or "") or None,
            )
            return script_res

        required_keys = spec.get("required_finish_keys", [])
        expected_values = spec.get("expected_finish_values", {})

        missing = [k for k in required_keys if k not in finish_payload]
        mismatched = {
            k: {"expected": v, "got": finish_payload.get(k)}
            for k, v in expected_values.items()
            if finish_payload.get(k) != v
        }
        ok = (not missing) and (not mismatched)
        return {
            "ok": ok,
            "score": 1.0 if ok else 0.0,
            "missing_keys": missing,
            "mismatched": mismatched,
        }
