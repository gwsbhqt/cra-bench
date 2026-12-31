#!/usr/bin/env python3
"""Standalone pure-stdlib Harbor verifier fallback for l1a_apex/apex_v01_canvas_multiseries_anomaly."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _write_rewards(logs_dir: Path, score: float, passed: bool, payload: dict) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    reward_txt = Path(os.environ.get("HARBOR_REWARD_TXT", logs_dir / "reward.txt"))
    reward_json = Path(os.environ.get("HARBOR_REWARD_JSON", logs_dir / "reward.json"))
    reward_txt.write_text(("1" if passed else "0") + "\n", encoding="utf-8")
    reward_json.write_text(
        json.dumps(
            {
                "task_id": "apex_v01_canvas_multiseries_anomaly",
                "suite": "l1a_apex",
                "passed": bool(passed),
                "score": float(score),
                **payload,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    logs_dir = Path(os.environ.get("HARBOR_LOGS_DIR", "/logs/verifier"))
    input_arg = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else os.environ.get("HARBOR_INPUT_JSON", "")
    if not input_arg or not Path(input_arg).is_file():
        _write_rewards(logs_dir, 0.0, False, {"status": "missing_input", "reason": "No HARBOR_INPUT_JSON supplied"})
        return 1

    data = json.loads(Path(input_arg).read_text(encoding="utf-8"))
    ver = data.get("verification") if isinstance(data, dict) else None
    if isinstance(ver, dict) and "passed" in ver:
        passed = bool(ver.get("passed"))
        score = float(ver.get("score", 1.0 if passed else 0.0))
        _write_rewards(logs_dir, score, passed, {"status": str(ver.get("status", "ok")), "details": ver})
        return 0 if passed else 1

    _write_rewards(
        logs_dir,
        0.0,
        False,
        {"status": "runtime_required", "reason": "Run via cra-bench harness or pass pre-evaluated verification payload"},
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
