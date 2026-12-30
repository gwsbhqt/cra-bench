#!/usr/bin/env bash
set -euo pipefail

# Deterministic per-site reset for WebArena-Verified Wave B containers.
# Usage:
#   ./docker/reset-webarena-site.sh shopping
#   ./docker/reset-webarena-site.sh shopping_admin
#   ./docker/reset-webarena-site.sh reddit
#   ./docker/reset-webarena-site.sh all

TARGET="${1:-}"
if [[ -z "${TARGET}" ]]; then
  echo "Usage: $0 <shopping|shopping_admin|reddit|all>" >&2
  exit 2
fi

HOST="${WA_BIND_HOST:-127.0.0.1}"
WAIT_S="${WA_RESET_WAIT_S:-90}"

ctrl_port_for() {
  case "$1" in
    shopping)       echo "${WA_SHOPPING_ENV_CTRL_PORT:-7771}" ;;
    shopping_admin) echo "${WA_SHOPPING_ADMIN_ENV_CTRL_PORT:-7781}" ;;
    reddit)         echo "${WA_REDDIT_ENV_CTRL_PORT:-9998}" ;;
    *)              echo "Unknown site: $1" >&2; exit 2 ;;
  esac
}

container_for() {
  case "$1" in
    shopping)       echo "cra-bench-webarena-shopping" ;;
    shopping_admin) echo "cra-bench-webarena-shopping_admin" ;;
    reddit)         echo "cra-bench-webarena-reddit" ;;
    *)              echo "Unknown site: $1" >&2; exit 2 ;;
  esac
}

reset_one() {
  local site="$1"
  local port container
  port="$(ctrl_port_for "${site}")"
  container="$(container_for "${site}")"

  echo "[reset] Triggering POST http://${HOST}:${port}/init for ${site}..."
  if ! curl -fsS -X POST --max-time 60 "http://${HOST}:${port}/init" >/dev/null; then
    echo "[reset] HTTP /init failed; falling back to docker exec ${container} env-ctrl init..."
    docker exec "${container}" env-ctrl init
  fi

  local deadline=$(( $(date +%s) + WAIT_S ))
  while (( $(date +%s) < deadline )); do
    local body
    body="$(curl -sS --max-time 3 "http://${HOST}:${port}/status" 2>/dev/null || true)"
    if echo "${body}" | grep -q '"success"[[:space:]]*:[[:space:]]*true'; then
      echo "[reset] ${site} is ready (env-ctrl /status success=true)."
      return 0
    fi
    sleep 2
  done

  echo "[reset] ERROR: ${site} did not become ready within ${WAIT_S}s." >&2
  return 1
}

if [[ "${TARGET}" == "all" ]]; then
  reset_one shopping
  reset_one shopping_admin
  reset_one reddit
else
  reset_one "${TARGET}"
fi
