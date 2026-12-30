#!/usr/bin/env bash
# Neutral local environment bootstrap for Cra Browser Bench.
# Usage:
#   ./scripts/setup-local.sh [--check-only] [--skip-install]
#                            [--with-chromium] [--with-browser-use]
#                            [--with-ardia] [--with-egolite] [--with-all-tools]

set -euo pipefail

CHECK_ONLY=0
SKIP_INSTALL=0
WITH_CHROMIUM=0
WITH_BROWSER_USE=0
WITH_ARDIA=0
WITH_EGOLITE=0

BROWSER_USE_VERSION="${BENCH_BROWSER_USE_VERSION:-1.0.12}"
ARDIA_APP_VERSION="${BENCH_ARDIA_APP_VERSION:-0.2.53}"
ARDIA_CLI_VERSION="${BENCH_ARDIA_CLI_VERSION:-0.12.1}"
EGOLITE_ARM64_DMG_URL="${BENCH_EGOLITE_ARM64_DMG_URL:-https://cdn.ego.app/setup/macos/arm64/egolite-Y7MbxKIuhzFB.dmg}"
EGOLITE_X64_DMG_URL="${BENCH_EGOLITE_X64_DMG_URL:-https://cdn.ego.app/setup/macos/x64/egolite-Y7MbxKIuhzFB.dmg}"

for arg in "$@"; do
  case "$arg" in
    --check-only)
      CHECK_ONLY=1
      ;;
    --skip-install)
      SKIP_INSTALL=1
      ;;
    --with-chromium)
      WITH_CHROMIUM=1
      ;;
    --with-browser-use)
      WITH_BROWSER_USE=1
      ;;
    --with-ardia)
      WITH_ARDIA=1
      ;;
    --with-egolite)
      WITH_EGOLITE=1
      ;;
    --with-all-tools)
      WITH_CHROMIUM=1
      WITH_BROWSER_USE=1
      WITH_ARDIA=1
      WITH_EGOLITE=1
      ;;
    -h|--help)
      cat <<'HELP'
Usage: ./scripts/setup-local.sh [options]

Options:
  --check-only         Inspect prerequisites, config templates, and .tools/ without modifying disk
  --skip-install       Skip uv/pnpm dependency install (still checks templates & optional tool flags)
  --with-chromium      Install isolated pinned Chromium into gitignored .tools/chromium via local Playwright
  --with-browser-use   Install pinned upstream browser-use into gitignored .tools/browser-use-venv
  --with-ardia         Install public Ardia.app + ardia CLI (macOS) into gitignored .tools/ardia
  --with-egolite       Install public EgoLite (citrolabs/ego-lite, macOS) into gitignored .tools/egolite
  --with-all-tools     Enable --with-chromium, --with-browser-use, --with-ardia, and --with-egolite
HELP
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "$REPO_ROOT"

OS_NAME="$(uname -s)"
ARCH_NAME="$(uname -m)"
MISSING_REQUIRED=0

check_cmd() {
  local name="$1"
  local required="$2"
  local note="$3"
  if command -v "$name" >/dev/null 2>&1; then
    local version
    version="$("$name" --version 2>/dev/null | head -n 1 || echo "installed")"
    printf "  [OK]   %-14s %s\n" "$name" "$version"
  else
    if [[ "$required" == "required" ]]; then
      printf "  [MISS] %-14s (%s)\n" "$name" "$note"
      MISSING_REQUIRED=1
    else
      printf "  [OPT]  %-14s (%s)\n" "$name" "$note"
    fi
  fi
}

echo "==> Checking prerequisites"
check_cmd "git" "required" "required for repo & cleanroom export"
check_cmd "python3" "required" "Python 3.11+ required"
check_cmd "uv" "required" "install from https://docs.astral.sh/uv/"
check_cmd "node" "required" "Node.js 20+ required for MCP contenders"
check_cmd "pnpm" "required" "install via corepack enable pnpm"
check_cmd "docker" "optional" "required only for Wave B containerized suites"
check_cmd "sandbox-exec" "optional" "macOS Seatbelt isolation runtime"

if [[ "$MISSING_REQUIRED" -ne 0 ]]; then
  echo ""
  echo "ERROR: Missing required prerequisites above. Install them and re-run." >&2
  exit 1
fi

copy_template() {
  local src="$1"
  local dst="$2"
  if [[ ! -f "$src" ]]; then
    printf "  [SKIP] %s not found\n" "$src"
    return 0
  fi
  if [[ -f "$dst" ]]; then
    printf "  [KEEP] %s already exists (not overwritten)\n" "$dst"
    return 0
  fi
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    printf "  [PLAN] would copy %s -> %s (mode 600)\n" "$src" "$dst"
    return 0
  fi
  cp "$src" "$dst"
  chmod 600 "$dst"
  printf "  [INIT] copied %s -> %s (mode 600)\n" "$src" "$dst"
}

echo ""
echo "==> Bootstrapping local config templates (gitignored)"
if [[ -f "bench.local.yaml" && ! -f ".env.local" ]]; then
  printf "  [SKIP] .env.local not initialized because bench.local.yaml already exists\n"
else
  copy_template ".env.example" ".env.local"
fi
copy_template "bench.local.yaml.example" "bench.local.yaml"

if [[ "$CHECK_ONLY" -eq 1 || "$SKIP_INSTALL" -eq 1 ]]; then
  echo ""
  echo "==> Skipping core Python/Node dependency installation"
else
  echo ""
  echo "==> Installing Python & Node dependencies locally"
  if [[ -f "pyproject.toml" ]]; then
    uv sync
  else
    echo "  [SKIP] pyproject.toml not present yet"
  fi
  if [[ -f "package.json" ]]; then
    pnpm install
  else
    echo "  [SKIP] package.json not present yet"
  fi
fi

find_pinned_chromium() {
  local chromium_dir="${REPO_ROOT}/.tools/chromium"
  if [[ ! -d "$chromium_dir" ]]; then
    return 1
  fi
  local found=""
  # Prefer full browser bundles over headless shell to match resolve_pinned_chromium()
  found="$(find "$chromium_dir" -maxdepth 7 -type f -perm -u+x \( \
    -path '*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing' -o \
    -path '*/Chromium.app/Contents/MacOS/Chromium' -o \
    -path '*/chrome-linux*/chrome' \
  \) 2>/dev/null | sort -r | head -n 1 || true)"
  if [[ -z "$found" ]]; then
    found="$(find "$chromium_dir" -maxdepth 7 -type f -perm -u+x \( \
      -name 'chrome-headless-shell' -o \
      -name 'headless_shell' \
    \) 2>/dev/null | sort -r | head -n 1 || true)"
  fi
  if [[ -n "$found" && -x "$found" ]]; then
    printf "%s" "$found"
    return 0
  fi
  return 1
}

resolve_local_playwright_cli() {
  local resolved=""
  if command -v node >/dev/null 2>&1; then
    resolved="$(node -e '
      const fs = require("fs");
      const path = require("path");
      const candidates = [];
      try {
        const mcpReal = fs.realpathSync(path.join(process.cwd(), "node_modules/@playwright/mcp"));
        candidates.push(path.resolve(mcpReal, "..", "..", "playwright-core", "cli.js"));
        candidates.push(path.resolve(mcpReal, "..", "..", "playwright", "cli.js"));
      } catch {}
      for (const pkg of ["playwright-core/cli.js", "playwright/cli.js"]) {
        try { candidates.push(require.resolve(pkg, { paths: [process.cwd()] })); } catch {}
      }
      for (const cand of candidates) {
        if (fs.existsSync(cand)) {
          process.stdout.write(cand);
          process.exit(0);
        }
      }
      process.exit(1);
    ' 2>/dev/null || true)"
  fi
  if [[ -n "$resolved" && -f "$resolved" ]]; then
    printf "%s" "$resolved"
    return 0
  fi
  local pnpm_cli=""
  pnpm_cli="$(find "${REPO_ROOT}/node_modules/.pnpm" -maxdepth 4 -path '*/playwright-core/cli.js' -type f 2>/dev/null | sort -r | head -n 1 || true)"
  if [[ -n "$pnpm_cli" && -f "$pnpm_cli" ]]; then
    printf "%s" "$pnpm_cli"
    return 0
  fi
  if [[ -x "${REPO_ROOT}/node_modules/.bin/playwright" ]]; then
    printf "%s" "${REPO_ROOT}/node_modules/.bin/playwright"
    return 0
  fi
  return 1
}

install_chromium() {
  local chromium_dir="${REPO_ROOT}/.tools/chromium"
  local existing=""
  existing="$(find_pinned_chromium || true)"
  if [[ -n "$existing" ]]; then
    printf "  [OK]   chromium        %s\n" "${existing#${REPO_ROOT}/}"
    return 0
  fi
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    printf "  [PLAN] chromium        would install isolated Chromium into .tools/chromium via local Playwright\n"
    return 0
  fi
  local pw_cli=""
  pw_cli="$(resolve_local_playwright_cli || true)"
  if [[ -z "$pw_cli" ]]; then
    echo "ERROR: Local Playwright CLI not found. Run 'pnpm install' first." >&2
    return 1
  fi
  mkdir -p "$chromium_dir"
  if [[ "$pw_cli" == *.js ]]; then
    PLAYWRIGHT_BROWSERS_PATH="$chromium_dir" node "$pw_cli" install chromium
  else
    PLAYWRIGHT_BROWSERS_PATH="$chromium_dir" "$pw_cli" install chromium
  fi
  if [[ "$OS_NAME" == "Darwin" ]]; then
    xattr -dr com.apple.quarantine "$chromium_dir" 2>/dev/null || true
  fi
  existing="$(find_pinned_chromium || true)"
  if [[ -z "$existing" ]]; then
    echo "ERROR: Chromium install finished but no executable was found under .tools/chromium" >&2
    return 1
  fi
  printf "  [INIT] chromium        installed into %s\n" "${existing#${REPO_ROOT}/}"
}

install_browser_use() {
  local venv_dir="${REPO_ROOT}/.tools/browser-use-venv"
  local bin_path="${venv_dir}/bin/browser-use"
  if [[ -x "$bin_path" ]]; then
    printf "  [OK]   browser-use     %s\n" ".tools/browser-use-venv/bin/browser-use"
    return 0
  fi
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    printf "  [PLAN] browser-use     would install browser-use==%s into .tools/browser-use-venv\n" "$BROWSER_USE_VERSION"
    return 0
  fi
  mkdir -p "${REPO_ROOT}/.tools"
  uv venv "$venv_dir"
  uv pip install --python "${venv_dir}/bin/python" "browser-use==${BROWSER_USE_VERSION}"
  printf "  [INIT] browser-use     installed browser-use==%s into .tools/browser-use-venv\n" "$BROWSER_USE_VERSION"
}

install_ardia() {
  local ardia_dir="${REPO_ROOT}/.tools/ardia"
  local app_exe="${ardia_dir}/Ardia.app/Contents/MacOS/Ardia"
  local cli_found=""
  cli_found="$(find "${ardia_dir}/cli" -maxdepth 3 -path '*/bin/ardia' -type f 2>/dev/null | head -n 1 || true)"
  if [[ -x "$app_exe" && -n "$cli_found" && -x "$cli_found" ]]; then
    printf "  [OK]   ardia           .tools/ardia (app + cli)\n"
    return 0
  fi
  if [[ "$OS_NAME" != "Darwin" ]]; then
    printf "  [SKIP] ardia           macOS only (detected %s)\n" "$OS_NAME"
    return 0
  fi
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    printf "  [PLAN] ardia           would download Ardia %s + ardia-cli %s into .tools/ardia\n" "$ARDIA_APP_VERSION" "$ARDIA_CLI_VERSION"
    return 0
  fi
  local tmp_dir
  tmp_dir="$(mktemp -d)"
  trap 'rm -rf "$tmp_dir"' RETURN
  mkdir -p "${ardia_dir}/cli"

  if [[ ! -x "$app_exe" ]]; then
    local app_url="https://github.com/ardia-browser/ardia/releases/download/v${ARDIA_APP_VERSION}/Ardia-${ARDIA_APP_VERSION}.zip"
    curl -fsSL -o "${tmp_dir}/Ardia.zip" "$app_url"
    ditto -xk "${tmp_dir}/Ardia.zip" "${tmp_dir}/app_extract"
    local extracted_app
    extracted_app="$(find "${tmp_dir}/app_extract" -maxdepth 2 -name 'Ardia.app' -type d | head -n 1)"
    if [[ -z "$extracted_app" ]]; then
      echo "ERROR: Ardia.app not found in downloaded archive" >&2
      return 1
    fi
    rm -rf "${ardia_dir}/Ardia.app"
    cp -R "$extracted_app" "${ardia_dir}/Ardia.app"
    xattr -dr com.apple.quarantine "${ardia_dir}/Ardia.app" 2>/dev/null || true
  fi

  if [[ -z "$cli_found" ]]; then
    local cli_arch="arm64"
    if [[ "$ARCH_NAME" == "x86_64" ]]; then
      cli_arch="x64"
    fi
    local cli_url="https://github.com/ardia-browser/plugins/releases/download/cli-v${ARDIA_CLI_VERSION}/ardia-cli-${ARDIA_CLI_VERSION}-macos-${cli_arch}.tar.gz"
    curl -fsSL -o "${tmp_dir}/ardia-cli.tar.gz" "$cli_url"
    tar -xzf "${tmp_dir}/ardia-cli.tar.gz" -C "${ardia_dir}/cli"
    xattr -dr com.apple.quarantine "${ardia_dir}/cli" 2>/dev/null || true
  fi
  printf "  [INIT] ardia           installed into .tools/ardia\n"
}

install_egolite() {
  local ego_dir="${REPO_ROOT}/.tools/egolite"
  local app_bundle="${ego_dir}/ego lite.app"
  if [[ -d "$app_bundle" ]]; then
    printf "  [OK]   egolite         .tools/egolite/ego lite.app\n"
    return 0
  fi
  if [[ "$OS_NAME" != "Darwin" ]]; then
    printf "  [SKIP] egolite         macOS DMG bootstrap only (detected %s)\n" "$OS_NAME"
    return 0
  fi
  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    printf "  [PLAN] egolite         would download public EgoLite DMG (%s) into .tools/egolite\n" "$ARCH_NAME"
    return 0
  fi
  local dmg_url="$EGOLITE_ARM64_DMG_URL"
  if [[ "$ARCH_NAME" == "x86_64" ]]; then
    dmg_url="$EGOLITE_X64_DMG_URL"
  fi
  local tmp_dir mount_dir
  tmp_dir="$(mktemp -d)"
  mount_dir="${tmp_dir}/mnt"
  mkdir -p "$mount_dir" "$ego_dir"
  trap 'hdiutil detach "$mount_dir" -quiet 2>/dev/null || true; rm -rf "$tmp_dir"' RETURN

  curl -fsSL -o "${tmp_dir}/egolite.dmg" "$dmg_url"
  hdiutil attach "${tmp_dir}/egolite.dmg" -mountpoint "$mount_dir" -nobrowse -readonly -quiet
  local src_app
  src_app="$(find "$mount_dir" -maxdepth 2 -name '*.app' -type d | head -n 1)"
  if [[ -z "$src_app" ]]; then
    echo "ERROR: EgoLite .app bundle not found in mounted DMG" >&2
    return 1
  fi
  rm -rf "$app_bundle"
  cp -R "$src_app" "$app_bundle"
  hdiutil detach "$mount_dir" -quiet 2>/dev/null || true
  xattr -dr com.apple.quarantine "$app_bundle" 2>/dev/null || true
  printf "  [INIT] egolite         installed into .tools/egolite/ego lite.app\n"
}

echo ""
echo "==> Optional contender binaries (.tools/, gitignored)"
if [[ "$WITH_CHROMIUM" -eq 1 ]]; then
  install_chromium
else
  existing_chromium="$(find_pinned_chromium || true)"
  if [[ -n "$existing_chromium" ]]; then
    printf "  [OK]   chromium        %s\n" "${existing_chromium#${REPO_ROOT}/}"
  else
    printf "  [OPT]  chromium        pass --with-chromium to install isolated Chromium\n"
  fi
fi

if [[ "$WITH_BROWSER_USE" -eq 1 ]]; then
  install_browser_use
else
  if [[ -x "${REPO_ROOT}/.tools/browser-use-venv/bin/browser-use" ]]; then
    printf "  [OK]   browser-use     .tools/browser-use-venv/bin/browser-use\n"
  else
    printf "  [OPT]  browser-use     pass --with-browser-use to install\n"
  fi
fi

if [[ "$WITH_ARDIA" -eq 1 ]]; then
  install_ardia
else
  if [[ -x "${REPO_ROOT}/.tools/ardia/Ardia.app/Contents/MacOS/Ardia" ]]; then
    printf "  [OK]   ardia           .tools/ardia (app + cli)\n"
  else
    printf "  [OPT]  ardia           pass --with-ardia to install (macOS)\n"
  fi
fi

if [[ "$WITH_EGOLITE" -eq 1 ]]; then
  install_egolite
else
  if [[ -d "${REPO_ROOT}/.tools/egolite/ego lite.app" ]]; then
    printf "  [OK]   egolite         .tools/egolite/ego lite.app\n"
  else
    printf "  [OPT]  egolite         pass --with-egolite to install (macOS)\n"
  fi
fi

cat <<'EOF'

==> Next steps
  1. Edit .env.local and bench.local.yaml with your OpenAI-compatible model endpoint,
     judge endpoint, API keys, and display names (both files are gitignored).
  2. Install optional isolated contender binaries if desired:
       ./scripts/setup-local.sh --with-all-tools
  3. Verify zero leaks before committing:
       python3 scripts/check-sanitize.py --root . --check-git-history
  4. Run the local sanity checks:
       uv run pytest
       uv run cra-bench probe-cra
       uv run cra-bench l0
EOF
