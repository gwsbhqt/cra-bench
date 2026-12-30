#!/usr/bin/env bash
set -euo pipefail

# Probe all 3 Wave B WebArena-Verified sites (frontend HTTP + env-ctrl /is_ready).
# Exits 0 only when all 3 sites are reachable and healthy.

HOST="${WA_BIND_HOST:-127.0.0.1}"
SHOPPING_PORT="${WA_SHOPPING_PORT:-7770}"
SHOPPING_CTRL="${WA_SHOPPING_ENV_CTRL_PORT:-7771}"
ADMIN_PORT="${WA_SHOPPING_ADMIN_PORT:-7780}"
ADMIN_CTRL="${WA_SHOPPING_ADMIN_ENV_CTRL_PORT:-7781}"
REDDIT_PORT="${WA_REDDIT_PORT:-9999}"
REDDIT_CTRL="${WA_REDDIT_ENV_CTRL_PORT:-9998}"

ALL_OK=1

check_site() {
  local name="$1"
  local site_url="$2"
  local ctrl_url="$3"

  local site_code ctrl_body ctrl_ok
  site_code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 4 "${site_url}" || echo "000")"
  ctrl_body="$(curl -sS --max-time 4 "${ctrl_url}/status" 2>/dev/null || true)"
  if echo "${ctrl_body}" | grep -q '"success"[[:space:]]*:[[:space:]]*true'; then
    ctrl_ok="true"
  else
    ctrl_ok="false"
  fi

  if [[ "${site_code}" =~ ^[23][0-9][0-9]$ ]] && [[ "${ctrl_ok}" == "true" ]]; then
    printf "[OK]   %-15s site=%s (HTTP %s)  env-ctrl=%s/status (success=true)\n" \
      "${name}" "${site_url}" "${site_code}" "${ctrl_url}"
  else
    printf "[FAIL] %-15s site=%s (HTTP %s)  env-ctrl=%s/status (success=%s)\n" \
      "${name}" "${site_url}" "${site_code}" "${ctrl_url}" "${ctrl_ok}"
    ALL_OK=0
  fi
}

check_site "shopping"       "http://${HOST}:${SHOPPING_PORT}/"      "http://${HOST}:${SHOPPING_CTRL}"
check_site "shopping_admin" "http://${HOST}:${ADMIN_PORT}/admin"    "http://${HOST}:${ADMIN_CTRL}"
check_site "reddit"         "http://${HOST}:${REDDIT_PORT}/"        "http://${HOST}:${REDDIT_CTRL}"

if [[ "${ALL_OK}" -ne 1 ]]; then
  echo ""
  echo "WebArena Wave B containers are not all ready."
  echo "Start them with:"
  echo "  docker compose -f docker/docker-compose.webarena.yml up -d"
  exit 1
fi

echo ""
echo "All 3 WebArena Wave B sites are healthy and ready."
