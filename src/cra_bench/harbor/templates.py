"""Shared deterministic base templates for real-time Harbor task assembly.

Produces portable, open-source Harbor files with zero container lock-in:
- `environment/setup.sh`: prepares workspace and logs dirs; runs optional task setup hook.
- `tests/test.sh`: dispatches to `python3 -m cra_bench.harbor.verifier` inside the
  cra-bench runtime or falls back to self-contained `tests/verify.py`, emitting both
  standard Harbor `/logs/verifier/reward.txt` and extended `/logs/verifier/reward.json`.
- `tests/verify.py`: pure-stdlib verifier fallback that validates the verifier input JSON
  and writes standard Harbor reward files.
"""

from __future__ import annotations

from cra_bench.harbor.parser import HarborTaskPackage


def render_setup_sh(pkg: HarborTaskPackage) -> str:
    """Render shared Harbor `environment/setup.sh` template."""
    return f"""#!/usr/bin/env bash
set -euo pipefail

export HARBOR_TASK_ID="{pkg.task_id}"
export HARBOR_SUITE_ID="{pkg.suite}"
export HARBOR_WORKSPACE="${{HARBOR_WORKSPACE:-/workspace}}"
export HARBOR_LOGS_DIR="${{HARBOR_LOGS_DIR:-/logs/verifier}}"

mkdir -p "$HARBOR_WORKSPACE" "$HARBOR_LOGS_DIR"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SCRIPT_DIR/setup_local.sh" ]; then
  bash "$SCRIPT_DIR/setup_local.sh"
fi
"""


def render_test_sh(pkg: HarborTaskPackage) -> str:
    """Render shared Harbor `tests/test.sh` template."""
    return f"""#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export HARBOR_TASK_ID="{pkg.task_id}"
export HARBOR_SUITE_ID="{pkg.suite}"
export HARBOR_LOGS_DIR="${{HARBOR_LOGS_DIR:-/logs/verifier}}"
export HARBOR_REWARD_TXT="${{HARBOR_REWARD_TXT:-${{HARBOR_LOGS_DIR}}/reward.txt}}"
export HARBOR_REWARD_JSON="${{HARBOR_REWARD_JSON:-${{HARBOR_LOGS_DIR}}/reward.json}}"

mkdir -p "$HARBOR_LOGS_DIR"

if [ -n "${{HARBOR_INPUT_JSON:-}}" ] && [ -f "${{HARBOR_INPUT_JSON}}" ]; then
  if [ -n "${{HARBOR_VERIFIER_MODULE:-}}" ]; then
    exec "${{HARBOR_PYTHON_BIN:-python3}}" -m "${{HARBOR_VERIFIER_MODULE}}" "${{HARBOR_INPUT_JSON}}"
  fi
  if "${{HARBOR_PYTHON_BIN:-python3}}" -c "import cra_bench.harbor.verifier" >/dev/null 2>&1; then
    exec "${{HARBOR_PYTHON_BIN:-python3}}" -m cra_bench.harbor.verifier "${{HARBOR_INPUT_JSON}}"
  fi
fi

exec "${{HARBOR_PYTHON_BIN:-python3}}" "$SCRIPT_DIR/verify.py" "${{HARBOR_INPUT_JSON:-}}"
"""


def render_verify_py(pkg: HarborTaskPackage) -> str:
    """Render shared pure-stdlib Harbor `tests/verify.py` fallback template."""
    return f'''#!/usr/bin/env python3
"""Standalone pure-stdlib Harbor verifier fallback for {pkg.suite}/{pkg.task_id}."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _write_rewards(logs_dir: Path, score: float, passed: bool, payload: dict) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    reward_txt = Path(os.environ.get("HARBOR_REWARD_TXT", logs_dir / "reward.txt"))
    reward_json = Path(os.environ.get("HARBOR_REWARD_JSON", logs_dir / "reward.json"))
    reward_txt.write_text(("1" if passed else "0") + "\\n", encoding="utf-8")
    reward_json.write_text(
        json.dumps(
            {{
                "task_id": "{pkg.task_id}",
                "suite": "{pkg.suite}",
                "passed": bool(passed),
                "score": float(score),
                **payload,
            }},
            indent=2,
            ensure_ascii=False,
        )
        + "\\n",
        encoding="utf-8",
    )


def main() -> int:
    logs_dir = Path(os.environ.get("HARBOR_LOGS_DIR", "/logs/verifier"))
    input_arg = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else os.environ.get("HARBOR_INPUT_JSON", "")
    if not input_arg or not Path(input_arg).is_file():
        _write_rewards(logs_dir, 0.0, False, {{"status": "missing_input", "reason": "No HARBOR_INPUT_JSON supplied"}})
        return 1

    data = json.loads(Path(input_arg).read_text(encoding="utf-8"))
    ver = data.get("verification") if isinstance(data, dict) else None
    if isinstance(ver, dict) and "passed" in ver:
        passed = bool(ver.get("passed"))
        score = float(ver.get("score", 1.0 if passed else 0.0))
        _write_rewards(logs_dir, score, passed, {{"status": str(ver.get("status", "ok")), "details": ver}})
        return 0 if passed else 1

    _write_rewards(
        logs_dir,
        0.0,
        False,
        {{"status": "runtime_required", "reason": "Run via cra-bench harness or pass pre-evaluated verification payload"}},
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
'''
