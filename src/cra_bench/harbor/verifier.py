"""Unified Harbor verifier entrypoint (`python3 -m cra_bench.harbor.verifier <input.json>`).

Invokes `cra_bench.scoring.grader.grade_task` and emits standard Harbor rewards:
- `<logs_dir>/reward.txt` (`1` or `0`)
- `<logs_dir>/reward.json` (structured verdict, score, check details, metadata)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from cra_bench.scoring.grader import grade_task


def _write_rewards(logs_dir: Path, payload: dict[str, Any], passed: bool) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    reward_txt = Path(os.environ.get("HARBOR_REWARD_TXT", logs_dir / "reward.txt"))
    reward_json = Path(os.environ.get("HARBOR_REWARD_JSON", logs_dir / "reward.json"))
    reward_txt.write_text(("1" if passed else "0") + "\n", encoding="utf-8")
    reward_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_verifier(input_path: Path, logs_dir: Path | None = None) -> tuple[bool, dict[str, Any]]:
    """Run the unified Cra Browser Bench grader for a Harbor verifier input file."""
    target_logs = logs_dir or Path(os.environ.get("HARBOR_LOGS_DIR", "/logs/verifier"))
    data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    task_spec = data["task_spec"]
    workdir = Path(data["workdir"]) if data.get("workdir") else None
    download_dir = Path(data["download_dir"]) if data.get("download_dir") else None
    ver = grade_task(
        task_spec,
        final_text=str(data.get("final_text") or ""),
        state_snapshot=data.get("state_snapshot"),
        trace_events=data.get("trace_events"),
        workdir=workdir,
        download_dir=download_dir,
        extra_artifacts=data.get("extra_artifacts"),
    )
    payload: dict[str, Any] = {
        "verifier_protocol": "cra_bench_harbor_v1",
        "task_id": str(task_spec.get("task_id") or ""),
        "suite": str(task_spec.get("suite") or ""),
        "passed": bool(ver.passed),
        "score": 1.0 if ver.passed else 0.0,
        "status": str(ver.status.value if hasattr(ver.status, "value") else ver.status),
        "matched_count": int(ver.matched_count),
        "total_checks": int(ver.total_checks),
        "check_details": list(ver.check_details or []),
        "failure_reasons": list(ver.failure_reasons or []),
    }
    _write_rewards(target_logs, payload, bool(ver.passed))
    return bool(ver.passed), payload


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("Usage: python3 -m cra_bench.harbor.verifier <input.json>", file=sys.stderr)
        return 2
    passed, _ = run_verifier(Path(args[0]))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
