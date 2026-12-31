#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export HARBOR_TASK_ID="apex_v01_canvas_multiseries_anomaly"
export HARBOR_SUITE_ID="l1a_apex"
export HARBOR_LOGS_DIR="${HARBOR_LOGS_DIR:-/logs/verifier}"
export HARBOR_REWARD_TXT="${HARBOR_REWARD_TXT:-${HARBOR_LOGS_DIR}/reward.txt}"
export HARBOR_REWARD_JSON="${HARBOR_REWARD_JSON:-${HARBOR_LOGS_DIR}/reward.json}"

mkdir -p "$HARBOR_LOGS_DIR"

if [ -n "${HARBOR_INPUT_JSON:-}" ] && [ -f "${HARBOR_INPUT_JSON}" ]; then
  if [ -n "${HARBOR_VERIFIER_MODULE:-}" ]; then
    exec "${HARBOR_PYTHON_BIN:-python3}" -m "${HARBOR_VERIFIER_MODULE}" "${HARBOR_INPUT_JSON}"
  fi
  if "${HARBOR_PYTHON_BIN:-python3}" -c "import cra_bench.harbor.verifier" >/dev/null 2>&1; then
    exec "${HARBOR_PYTHON_BIN:-python3}" -m cra_bench.harbor.verifier "${HARBOR_INPUT_JSON}"
  fi
fi

exec "${HARBOR_PYTHON_BIN:-python3}" "$SCRIPT_DIR/verify.py" "${HARBOR_INPUT_JSON:-}"
