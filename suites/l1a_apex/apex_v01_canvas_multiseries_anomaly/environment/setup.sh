#!/usr/bin/env bash
set -euo pipefail

export HARBOR_TASK_ID="apex_v01_canvas_multiseries_anomaly"
export HARBOR_SUITE_ID="l1a_apex"
export HARBOR_WORKSPACE="${HARBOR_WORKSPACE:-/workspace}"
export HARBOR_LOGS_DIR="${HARBOR_LOGS_DIR:-/logs/verifier}"

mkdir -p "$HARBOR_WORKSPACE" "$HARBOR_LOGS_DIR"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$SCRIPT_DIR/setup_local.sh" ]; then
  bash "$SCRIPT_DIR/setup_local.sh"
fi
