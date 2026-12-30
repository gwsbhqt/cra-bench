# WebArena-Verified Wave B Docker Setup (3 Sites)

Cra Browser Bench runs **Wave B (`l1b_webarena`, 32 tasks)** against the three lightest, highest-signal **WebArena-Verified** sites:

| Service | Image (`linux/amd64`) | Approximate Image Size | Site Port Env (Default) | `env-ctrl` Port Env (Default) |
| :--- | :--- | :---: | :--- | :--- |
| `shopping` (OneStopShop / Magento) | `am1n3e/webarena-verified-shopping:latest` | ~19.4 GB | `WA_SHOPPING_PORT` (`7770`) | `WA_SHOPPING_ENV_CTRL_PORT` (`7771`) |
| `shopping_admin` (Magento Admin) | `am1n3e/webarena-verified-shopping_admin:latest` | ~4.4 GB | `WA_SHOPPING_ADMIN_PORT` (`7780`) | `WA_SHOPPING_ADMIN_ENV_CTRL_PORT` (`7781`) |
| `reddit` (Postmill Forum) | `am1n3e/webarena-verified-reddit:latest` | ~13.1 GB | `WA_REDDIT_PORT` (`9999`) | `WA_REDDIT_ENV_CTRL_PORT` (`9998`) |

> **Disk & RAM Budget**: All three images require ~37 GB disk space and ~6–8 GB combined runtime RAM (tuned via `NGINX_WORKER_PROCESSES=2`, `ES_JAVA_OPTS=-Xms512m -Xmx512m`, `MYSQL_INNODB_BUFFER_POOL_SIZE=256M`). Because the images are `linux/amd64`, Apple Silicon hosts should enable Rosetta for x86_64/amd64 emulation in Docker Desktop or OrbStack.

## Quick Start

```bash
# 1. Start the 3 Wave B containers
docker compose -f docker/docker-compose.webarena.yml up -d

# 2. Wait for all 3 sites + env-ctrl /is_ready to report healthy (first boot takes ~45-90s)
./docker/healthcheck-webarena.sh

# 3. Reset a single site (or all sites) cleanly between mutating runs
./docker/reset-webarena-site.sh shopping
./docker/reset-webarena-site.sh shopping_admin
./docker/reset-webarena-site.sh reddit
./docker/reset-webarena-site.sh all

# 4. Stop Wave B containers before resuming high-concurrency Wave A batches
docker compose -f docker/docker-compose.webarena.yml down
```

## Environment Variables

- `WA_BIND_HOST` (default `127.0.0.1`): Host interface to bind ports to.
- `WA_SHOPPING_PORT` / `WA_SHOPPING_ENV_CTRL_PORT` (defaults `7770` / `7771`)
- `WA_SHOPPING_ADMIN_PORT` / `WA_SHOPPING_ADMIN_ENV_CTRL_PORT` (defaults `7780` / `7781`)
- `WA_REDDIT_PORT` / `WA_REDDIT_ENV_CTRL_PORT` (defaults `9999` / `9998`)
- `WEBARENA_SHOPPING_URL`, `WEBARENA_ADMIN_URL`, `WEBARENA_REDDIT_URL`: Override URLs read by `WebArenaWaveBAdapter` / `WebArenaWaveManager`.
- `WEBARENA_SHOPPING_CTRL_URL`, `WEBARENA_ADMIN_CTRL_URL`, `WEBARENA_REDDIT_CTRL_URL`: Override `env-ctrl` base URLs.

## Wave B Scheduling Guarantees

1. **Mutually exclusive with Wave A**: Do not mix high-concurrency Wave A browser pools with Wave B Docker containers on 32 GB machines.
2. **Automatic concurrency clamp**: `WebArenaWaveManager` automatically clamps Wave B concurrency to **4–6 workers** (default `4`).
3. **Per-site write lock + reset**: Read-only tasks can run concurrently, while `mutates_state=true` tasks acquire an exclusive per-site lock and trigger `POST /init` on that site's `env-ctrl` port to keep state clean across contenders.
4. **Transparent skip when stopped**: If Docker or any required site is not running, the harness cleanly marks Wave B runs as:
   `SKIPPED (webarena docker not running; run docker compose -f docker/docker-compose.webarena.yml up -d)`
