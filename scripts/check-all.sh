#!/usr/bin/env bash
# Unified frontend + backend test automation script for Frameforge.
#
# Defaults (free, mock mode only — never calls fal.ai, Razorpay, S3, or real SMTP):
#   1. Starts PostgreSQL via `docker compose up -d --wait db` (unless --no-docker / --frontend-only)
#   2. Runs backend checks via `backend/check.sh` (`ruff check`, `ruff format --check`, `mypy`, `pytest`)
#   3. Runs frontend checks (`oxlint`, `tsc -b`, `vitest run`) and production build (`npm run build`)
#
# Optional: pass `--e2e` to also run Playwright browser checks against the isolated e2e mock backend.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"

RUN_BACKEND=1
RUN_FRONTEND=1
RUN_E2E=0
USE_DOCKER=1
FORCE_INSTALL=0

usage() {
  cat <<'EOF'
Usage: ./scripts/check-all.sh [options]

Options:
  --backend-only    Run database startup and backend checks only
  --frontend-only   Run frontend lint, typecheck, unit tests, and build only
  --e2e             Also run Playwright browser layout + voice E2E checks (mock backend on :8010)
  --no-docker       Skip `docker compose up -d --wait db` (use an already-running PostgreSQL)
  --install         Run `uv sync` and `npm ci` before executing checks
  -h, --help        Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --backend-only) RUN_FRONTEND=0; shift ;;
    --frontend-only) RUN_BACKEND=0; shift ;;
    --e2e) RUN_E2E=1; shift ;;
    --no-docker) USE_DOCKER=0; shift ;;
    --install) FORCE_INSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ "$RUN_E2E" -eq 1 && "$RUN_BACKEND" -eq 0 ]]; then
  echo "Error: --e2e requires the database/backend; do not combine with --frontend-only." >&2
  exit 1
fi

# Enforce mock mode and strip any paid/live credentials from the calling shell.
export AVATAR_PROVIDER="mock"
export AVATAR_PAYMENTS="mock"
export AVATAR_ENV="development"
unset FAL_KEY RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET \
      AVATAR_S3_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
      USER_EMAIL USER_EMAIL_PASSWORD || true

RESULTS=()
E2E_VITE_PID=""
E2E_STARTED=0
START_TS="$(date +%s)"

cleanup() {
  if [[ -n "$E2E_VITE_PID" ]] && kill -0 "$E2E_VITE_PID" 2>/dev/null; then
    kill "$E2E_VITE_PID" 2>/dev/null || true
    wait "$E2E_VITE_PID" 2>/dev/null || true
  fi
  if [[ "$E2E_STARTED" -eq 1 ]]; then
    (cd "$FRONTEND_DIR" && bash e2e/scripts/e2e-backend.sh down) >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

step_header() {
  printf '\n==> %s\n' "$1"
}

record_result() {
  RESULTS+=("$1: $2")
}

ensure_node_20_plus() {
  local major=0
  if command -v node >/dev/null 2>&1; then
    major="$(node -p "process.versions.node.split('.')[0]" 2>/dev/null || echo 0)"
  fi
  if [[ "$major" -ge 20 ]]; then
    return 0
  fi

  export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
  if [[ -s "$NVM_DIR/nvm.sh" ]]; then
    # nvm.sh is not safe under `set -eu`; temporarily relax flags while loading it.
    set +eu
    # shellcheck disable=SC1091
    . "$NVM_DIR/nvm.sh" >/dev/null 2>&1 || true
    local candidate
    for candidate in 22 20; do
      if nvm use "$candidate" >/dev/null 2>&1; then
        set -eu
        return 0
      fi
    done
    set -eu
  fi

  echo "Error: Node.js >= 20 is required for Vite/Vitest (found v${major}). Install Node 20/22 or switch via nvm." >&2
  return 1
}

ensure_database() {
  if [[ "$USE_DOCKER" -eq 0 ]]; then
    step_header "Skipping Docker DB startup (--no-docker)"
    return 0
  fi
  if ! command -v docker >/dev/null 2>&1; then
    echo "Error: docker is not installed. Install Docker or re-run with --no-docker if PostgreSQL is already running." >&2
    return 1
  fi
  step_header "Starting PostgreSQL (docker compose up -d --wait db)"
  if ! (cd "$ROOT_DIR" && docker compose up -d --wait db); then
    echo "" >&2
    echo "Failed to start Docker PostgreSQL." >&2
    echo "Hint: if port 5432 is already in use by a local postgresql service, run: sudo systemctl stop postgresql" >&2
    return 1
  fi
  record_result "Database (Docker)" "PASS"
}

run_backend_checks() {
  if ! command -v uv >/dev/null 2>&1; then
    echo "Error: uv is not installed. Install it with: pipx install uv (or curl -LsSf https://astral.sh/uv/install.sh | sh)" >&2
    return 1
  fi

  if [[ "$FORCE_INSTALL" -eq 1 || ! -d "$BACKEND_DIR/.venv" ]]; then
    step_header "Installing backend dependencies (uv sync)"
    (cd "$BACKEND_DIR" && uv sync)
  fi

  step_header "Running backend checks (ruff check, ruff format, mypy, pytest)"
  (cd "$BACKEND_DIR" && bash ./check.sh)
  record_result "Backend (ruff, mypy, pytest)" "PASS"
}

run_frontend_checks() {
  ensure_node_20_plus
  if ! command -v npm >/dev/null 2>&1; then
    echo "Error: npm is not installed." >&2
    return 1
  fi

  if [[ "$FORCE_INSTALL" -eq 1 || ! -d "$FRONTEND_DIR/node_modules" ]]; then
    step_header "Installing frontend dependencies (npm ci)"
    (cd "$FRONTEND_DIR" && npm ci)
  fi

  step_header "Running frontend checks (oxlint, tsc, vitest)"
  (cd "$FRONTEND_DIR" && npm run check)
  record_result "Frontend (lint, tsc, vitest)" "PASS"

  step_header "Running frontend production build (npm run build)"
  (cd "$FRONTEND_DIR" && npm run build)
  record_result "Frontend (vite build)" "PASS"
}

run_e2e_checks() {
  ensure_node_20_plus
  local e2e_port="${E2E_VITE_PORT:-5171}"
  local e2e_url="http://127.0.0.1:${e2e_port}"
  local vite_log
  vite_log="$(mktemp)"

  step_header "Starting E2E Vite server on ${e2e_url}"
  (
    cd "$FRONTEND_DIR" && \
    API_TARGET="http://127.0.0.1:${E2E_BACKEND_PORT:-8010}" \
    npx vite --host 127.0.0.1 --port "$e2e_port" --strictPort
  ) >"$vite_log" 2>&1 &
  E2E_VITE_PID="$!"

  local ready=0
  for _ in $(seq 1 30); do
    if curl -fs -o /dev/null "$e2e_url/" 2>/dev/null; then
      ready=1
      break
    fi
    sleep 1
  done
  if [[ "$ready" -ne 1 ]]; then
    cat "$vite_log" >&2 || true
    rm -f "$vite_log"
    echo "Error: E2E Vite server failed to start on $e2e_url" >&2
    return 1
  fi
  rm -f "$vite_log"

  step_header "Starting & seeding E2E mock backend"
  E2E_STARTED=1
  (cd "$FRONTEND_DIR" && E2E_BASE_URL="$e2e_url" npm run e2e:backend -- up)

  step_header "Running Playwright layout E2E suite"
  (cd "$FRONTEND_DIR" && E2E_BASE_URL="$e2e_url" npm run e2e)
  record_result "Playwright E2E (layout)" "PASS"

  step_header "Running Playwright voice flows E2E (@g-voice)"
  (cd "$FRONTEND_DIR" && E2E_BASE_URL="$e2e_url" npm run e2e:backend -- voice)
  (cd "$FRONTEND_DIR" && E2E_BASE_URL="$e2e_url" E2E_VOICE=1 npm run e2e -- --grep @g-voice --project=chromium-390)
  record_result "Playwright E2E (@g-voice)" "PASS"
}

if [[ "$RUN_BACKEND" -eq 1 ]]; then
  ensure_database
  run_backend_checks
fi

if [[ "$RUN_FRONTEND" -eq 1 ]]; then
  run_frontend_checks
fi

if [[ "$RUN_E2E" -eq 1 ]]; then
  run_e2e_checks
fi

ELAPSED="$(( $(date +%s) - START_TS ))"
printf '\n========================================\n'
printf 'Frameforge Test Summary (%ss)\n' "$ELAPSED"
printf '========================================\n'
for line in "${RESULTS[@]}"; do
  printf '  [PASS] %s\n' "$line"
done
printf '========================================\n'
