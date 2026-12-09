#!/usr/bin/env bash
# Unified local automated test runner for Frameforge (Linux, macOS, and Windows Git Bash).
#
# Safety guarantees:
# - Never reads, prints, or exposes backend/.env, passwords, API keys, database URLs, or tokens.
# - Forces AVATAR_PROVIDER=mock and AVATAR_PAYMENTS=mock (no fal.ai or Razorpay calls).
# - Never uses Docker, never touches development/production databases, never drops/recreates DBs.
# - Database steps accept ONLY a local PostgreSQL database named exactly "frameforge_test".
# - Never grants extra wallet credits unless explicitly authorized via --with-credit-grant.
#
# Exit codes:
#   0 = all executable checks passed with zero skipped/blocked checks
#   1 = one or more checks FAILED (or wrong non-test DB configured)
#   2 = zero checks FAILED, but one or more prerequisite-gated checks were SKIPPED
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
IS_WINDOWS=0
case "$(uname -s 2>/dev/null || echo unknown)" in
  MINGW*|MSYS*|CYGWIN*) IS_WINDOWS=1 ;;
esac

SKIP_FULL_DB_SUITE=0
WITH_CREDIT_GRANT=0
CUSTOM_LOG_DIR=""

usage() {
  cat <<'EOF'
Usage: scripts/test-all.sh [options]

Options:
  --skip-full-db-suite   Skip full DB pytest run after voice DB tests (when frameforge_test is set)
  --with-credit-grant    Allow credit-granting runtime job test (verify_voice_runtime.py) on frameforge_test
  --log-dir <dir>        Write logs and temporary run files under <dir> (outside repo recommended)
  -h, --help             Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-full-db-suite) SKIP_FULL_DB_SUITE=1; shift ;;
    --with-credit-grant) WITH_CREDIT_GRANT=1; shift ;;
    --log-dir)
      [[ $# -ge 2 ]] || { echo "Missing value for --log-dir" >&2; exit 1; }
      CUSTOM_LOG_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

TMP_BASE="${TMPDIR:-${TEMP:-/tmp}}"
if [[ -n "$CUSTOM_LOG_DIR" ]]; then
  LOG_DIR="$CUSTOM_LOG_DIR"
else
  LOG_DIR="$TMP_BASE/frameforge-test-all-$(date +%Y%m%d-%H%M%S)-$$"
fi
mkdir -p "$LOG_DIR"

host_path() {
  local p="$1"
  if [[ "$IS_WINDOWS" -eq 1 ]] && command -v cygpath >/dev/null 2>&1; then
    cygpath -m "$p"
  else
    printf '%s' "$p"
  fi
}

# Never touch backend/.env or expose real credentials to child processes.
ORIG_DB_URL="${FRAMEFORGE_TEST_DATABASE_URL:-${DATABASE_URL:-}}"
export AVATAR_PROVIDER="mock"
export AVATAR_PAYMENTS="mock"
export AVATAR_ENV="development"
unset FAL_KEY RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET \
      AVATAR_S3_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
      USER_EMAIL USER_EMAIL_PASSWORD FRAMEFORGE_TEST_DATABASE_URL || true
# Block default Settings().database_url (development 'avatar') during all DB-free steps.
export DATABASE_URL="postgresql+psycopg://blocked:blocked@127.0.0.1:0/no_db_configured"

BE_PID=""
FE_PID=""
FE_WIN_PID=""
BE_WIN_PID=""
CLEANED_UP=0

mask_stream() {
  sed -E 's#://[^:/[:space:]]+:[^@[:space:]]+@#://***:***@#g'
}

kill_pid_tree() {
  local pid="$1"
  local winpid="$2"
  if [[ "$IS_WINDOWS" -eq 1 ]] && command -v taskkill.exe >/dev/null 2>&1; then
    if [[ -n "$winpid" ]]; then
      taskkill.exe //T //F //PID "$winpid" >/dev/null 2>&1 || true
    fi
    if [[ -n "$pid" ]]; then
      local p_win=""
      p_win="$(cat "/proc/$pid/winpid" 2>/dev/null || true)"
      if [[ -n "$p_win" ]]; then
        taskkill.exe //T //F //PID "$p_win" >/dev/null 2>&1 || true
      fi
    fi
  fi
  if [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1; then
    kill -TERM "$pid" >/dev/null 2>&1 || true
    sleep 0.5
    kill -KILL "$pid" >/dev/null 2>&1 || true
  fi
}

cleanup() {
  if [[ "$CLEANED_UP" -eq 1 ]]; then
    return 0
  fi
  CLEANED_UP=1
  kill_pid_tree "$FE_PID" "$FE_WIN_PID"
  kill_pid_tree "$BE_PID" "$BE_WIN_PID"
  wait "$FE_PID" >/dev/null 2>&1 || true
  wait "$BE_PID" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

STEP_NAMES=()
STEP_STATUSES=()
STEP_DETAILS=()

record_step() {
  local step="$1" status="$2" detail="$3"
  local clean_detail
  clean_detail="$(printf '%s' "$detail" | mask_stream | tr '\r\n' ' ' | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//')"
  STEP_NAMES+=("$step")
  STEP_STATUSES+=("$status")
  STEP_DETAILS+=("$clean_detail")
  printf '[%-7s] %-34s %s\n' "$status" "$step" "$clean_detail"
}

run_logged() {
  local log_name="$1" workdir="$2"
  shift 2
  local logfile="$LOG_DIR/${log_name}.log"
  local rc=0
  set +e
  (
    cd "$workdir"
    "$@"
  ) >"$logfile.raw" 2>&1
  rc=$?
  set -e
  mask_stream <"$logfile.raw" >"$logfile"
  rm -f "$logfile.raw"
  LAST_RC="$rc"
  LAST_LOG="$logfile"
  LAST_SUMMARY="$(grep -E '(Test Files|Tests[[:space:]]+[0-9]|passed|All checks passed|Success:|files already formatted)' "$logfile" | tail -n 2 | tr '\r\n' ' ' | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//' || true)"
  if [[ "$rc" -eq 0 && -n "$LAST_SUMMARY" ]]; then
    LAST_TAIL="$LAST_SUMMARY"
  else
    LAST_TAIL="$(grep -v '^[[:space:]]*$' "$logfile" | tail -n 3 | tr '\r\n' ' ' | sed -E 's/[[:space:]]+/ /g; s/^ //; s/ $//' || true)"
  fi
  return "$rc"
}

run_step() {
  local step="$1" log_name="$2" workdir="$3"
  shift 3
  if run_logged "$log_name" "$workdir" "$@"; then
    record_step "$step" "PASS" "${LAST_TAIL:-ok}"
  else
    record_step "$step" "FAIL" "exit $LAST_RC: ${LAST_TAIL:-see $(host_path "$LAST_LOG")}"
  fi
}

find_free_port() {
  local preferred="$1"
  (
    cd "$BACKEND_DIR"
    uv run --no-sync python - "$preferred" <<'PY'
import socket, sys
pref = int(sys.argv[1])
for port in (pref, 0):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            print(s.getsockname()[1])
            sys.exit(0)
        except OSError:
            if port == 0:
                raise
PY
  )
}

wait_http_200() {
  local url="$1" timeout_s="$2"
  (
    cd "$BACKEND_DIR"
    uv run --no-sync python - "$url" "$timeout_s" <<'PY'
import sys, time, urllib.request, urllib.error
url, timeout_s = sys.argv[1], int(sys.argv[2])
deadline = time.monotonic() + timeout_s
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            if 200 <= resp.status < 300:
                print(resp.read().decode("utf-8", "replace")[:200])
                sys.exit(0)
    except Exception:
        time.sleep(0.5)
sys.exit(1)
PY
  )
}

echo "=== Frameforge Unified Test Runner ==="
echo "Repo: $ROOT_DIR"
echo "Logs: $LOG_DIR"
echo "Mode: AVATAR_PROVIDER=$AVATAR_PROVIDER AVATAR_PAYMENTS=$AVATAR_PAYMENTS (Docker disabled)"
echo ""

# -----------------------------------------------------------------------------
# 1. Environment & Dependency Validation
# -----------------------------------------------------------------------------
MISSING_TOOLS=0
for tool in git node npm npx uv ffmpeg ffprobe; do
  if command -v "$tool" >/dev/null 2>&1; then
    record_step "env:tool:$tool" "PASS" "available on PATH"
  else
    record_step "env:tool:$tool" "FAIL" "not found on PATH"
    MISSING_TOOLS=1
  fi
done

if [[ -d "$BACKEND_DIR/.venv" ]] && run_logged "env-backend-deps" "$BACKEND_DIR" uv run --no-sync python -c "import fastapi, pytest, alembic, psycopg; print('backend deps ok')"; then
  record_step "env:backend-venv" "PASS" "$LAST_TAIL"
else
  record_step "env:backend-venv" "FAIL" "backend dependencies unavailable (${LAST_TAIL:-missing .venv})"
fi

if [[ -d "$FRONTEND_DIR/node_modules" ]]; then
  record_step "env:frontend-node_modules" "PASS" "present"
else
  record_step "env:frontend-node_modules" "FAIL" "frontend/node_modules is missing"
fi

if [[ -d "$FRONTEND_DIR/node_modules" ]] && run_logged "env-playwright-browser" "$FRONTEND_DIR" node -e "import('@playwright/test').then(async ({chromium}) => { const fs = await import('node:fs'); const p = chromium.executablePath(); if (!fs.existsSync(p)) { console.error('Chromium binary missing at', p); process.exit(1); } console.log('chromium binary present'); })"; then
  record_step "env:playwright-chromium" "PASS" "$LAST_TAIL"
else
  record_step "env:playwright-chromium" "FAIL" "${LAST_TAIL:-Playwright Chromium missing}"
fi

# -----------------------------------------------------------------------------
# 2. Database Safety Gate (strictly local 'frameforge_test' only)
# -----------------------------------------------------------------------------
DB_READY=0
DB_REASON="no test DB URL provided (FRAMEFORGE_TEST_DATABASE_URL / DATABASE_URL unset)"
DB_FATAL=0

if [[ -n "$ORIG_DB_URL" ]]; then
  set +e
  CHECK_OUT="$(
    cd "$BACKEND_DIR"
    TARGET_DB_URL="$ORIG_DB_URL" uv run --no-sync python - <<'PY' 2>&1
import os
from urllib.parse import urlsplit
import psycopg

raw = os.environ["TARGET_DB_URL"].strip()
norm = raw.split("://", 1)
if len(norm) != 2 or not norm[0].lower().startswith("postgres"):
    print("INVALID:scheme is not postgres/postgresql")
    raise SystemExit(10)

parsed = urlsplit("postgresql://" + norm[1])
host = (parsed.hostname or "").lower()
db_name = parsed.path.lstrip("/").split("/")[0]

if host not in {"127.0.0.1", "localhost", "::1"}:
    print(f"INVALID:database host '{host or '<empty>'}' is not localhost/127.0.0.1")
    raise SystemExit(10)
if db_name != "frameforge_test":
    print(f"INVALID:configured database '{db_name or '<empty>'}' is NOT 'frameforge_test'")
    raise SystemExit(10)

pg_url = "postgresql://" + norm[1]
try:
    with psycopg.connect(pg_url, connect_timeout=5) as conn:
        row = conn.execute(
            "select current_database(), current_user, current_setting('server_version'), "
            "has_database_privilege(current_user, current_database(), 'CREATE')"
        ).fetchone()
except Exception as exc:
    msg = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    print(f"CONN_FAIL:{type(exc).__name__}: {msg}")
    raise SystemExit(11)

if not row or row[0] != "frameforge_test":
    print(f"INVALID:connected database is not 'frameforge_test'")
    raise SystemExit(10)
if not row[3]:
    print("CONN_FAIL:role lacks CREATE privilege needed for pytest schema fixtures")
    raise SystemExit(11)

print(f"OK:connected local '{row[0]}' PostgreSQL {row[2]} (CREATE=true)")
PY
  )"
  CHECK_RC=$?
  set -e
  CHECK_OUT="$(printf '%s' "$CHECK_OUT" | mask_stream)"
  if [[ "$CHECK_RC" -eq 0 ]]; then
    DB_READY=1
    DB_REASON="${CHECK_OUT#OK:}"
    record_step "db:frameforge_test" "PASS" "$DB_REASON"
  elif [[ "$CHECK_RC" -eq 10 ]]; then
    DB_FATAL=1
    DB_REASON="${CHECK_OUT#INVALID:}"
    record_step "db:frameforge_test" "FAIL" "SAFETY ABORT: $DB_REASON"
  else
    DB_READY=0
    DB_REASON="${CHECK_OUT#CONN_FAIL:}"
    record_step "db:frameforge_test" "FAIL" "connection failed: $DB_REASON"
  fi
else
  record_step "db:frameforge_test" "SKIPPED" "$DB_REASON (backend/.env never read; dev 'avatar' DB forbidden)"
fi

if [[ "$DB_FATAL" -eq 1 ]]; then
  echo ""
  echo "SAFETY ABORT: Refusing to proceed while a non-'frameforge_test' database is configured."
  exit 1
fi

# -----------------------------------------------------------------------------
# 3. Backend Lint, Format & Type Checking
# -----------------------------------------------------------------------------
run_step "backend:ruff-check"   "backend-ruff-check"  "$BACKEND_DIR" uv run --no-sync ruff check .
run_step "backend:ruff-format"  "backend-ruff-format" "$BACKEND_DIR" uv run --no-sync ruff format --check .
run_step "backend:mypy"         "backend-mypy"        "$BACKEND_DIR" uv run --no-sync mypy

# -----------------------------------------------------------------------------
# 4. Backend Test Suite (No-DB always + Full DB on frameforge_test when configured)
# -----------------------------------------------------------------------------
run_step "backend:pytest-no-db" "backend-pytest-no-db" "$BACKEND_DIR" \
  uv run --no-sync pytest \
    tests/test_auth_contract.py \
    tests/test_branding.py \
    tests/test_email_templates.py \
    tests/test_m56_provider.py \
    tests/test_m57_provider.py \
    tests/test_media.py \
    tests/test_recording.py \
    tests/test_wallet_contract.py \
    tests/test_m56_settings.py \
    tests/test_m56_preset_jobs.py::test_the_job_pairs_cover_every_catalogue_preset \
    tests/test_m56_contract.py::test_sample_route_is_in_the_contract \
    tests/test_m56_contract.py::test_create_job_takes_the_voice_fields \
    tests/test_m56_contract.py::test_shapes \
    tests/test_api.py::test_core_does_not_import_from_feature_packages \
    --deselect tests/test_m56_settings.py::test_migration_adds_and_removes_the_voice_columns \
    -q -p no:cacheprovider

if [[ "$DB_READY" -eq 1 ]]; then
  run_step "backend:pytest-voice-db" "backend-pytest-voice-db" "$BACKEND_DIR" \
    env DATABASE_URL="$ORIG_DB_URL" uv run --no-sync pytest \
      tests/test_m56_settings.py \
      tests/test_m56_preset_jobs.py \
      tests/test_m56_contract.py \
      tests/test_m56_samples.py \
      tests/test_m56_jobs.py \
      -q -p no:cacheprovider
  if [[ "$SKIP_FULL_DB_SUITE" -eq 1 ]]; then
    record_step "backend:pytest-full-db" "SKIPPED" "skipped by --skip-full-db-suite"
  else
    run_step "backend:pytest-full-db" "backend-pytest-full-db" "$BACKEND_DIR" \
      env DATABASE_URL="$ORIG_DB_URL" uv run --no-sync pytest -q -p no:cacheprovider
  fi
else
  record_step "backend:pytest-db-suite" "SKIPPED" "requires local 'frameforge_test' connection ($DB_REASON)"
fi

# -----------------------------------------------------------------------------
# 5. Voice Catalogue, Mapping & Mock Service Audio Generation Verification
# -----------------------------------------------------------------------------
CATALOGUE_OUT_HOST="$(host_path "$LOG_DIR/voice-catalogue.json")"
CONFIG_JSON_HOST="$(host_path "$LOG_DIR/config.json")"
FE_OPENAPI_HOST="$(host_path "$FRONTEND_DIR/src/api/openapi.json")"
BACKEND_DIR_HOST="$(host_path "$BACKEND_DIR")"

if [[ -f "$ROOT_DIR/scripts/verify_voice_catalogue.py" ]]; then
  run_step "voice:catalogue-mapping-mock" "voice-catalogue" "$BACKEND_DIR" \
    env PYTHONPATH="$BACKEND_DIR_HOST" uv run --no-sync python "$(host_path "$ROOT_DIR/scripts/verify_voice_catalogue.py")" "$CATALOGUE_OUT_HOST"
else
  record_step "voice:catalogue-mapping-mock" "FAIL" "scripts/verify_voice_catalogue.py not found"
fi

if run_logged "contract-voice-fields" "$BACKEND_DIR" uv run --no-sync python - "$FE_OPENAPI_HOST" <<'PY'
import json, sys
from pathlib import Path
from app.main import create_app

be_schema = create_app().openapi()["components"]["schemas"]["VoicePresetOut"]["properties"]
fe_schema = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["components"]["schemas"]["VoicePresetOut"]["properties"]
be_fields, fe_fields = sorted(be_schema), sorted(fe_schema)
if be_fields != fe_fields:
    print(f"Mismatch BE={be_fields} FE={fe_fields}")
    sys.exit(1)
print("VoicePresetOut contract fields match:", ", ".join(be_fields))
PY
then
  record_step "contract:voice-preset-fields" "PASS" "$LAST_TAIL"
else
  record_step "contract:voice-preset-fields" "FAIL" "$LAST_TAIL"
fi

# -----------------------------------------------------------------------------
# 6. Frontend Lint, Typecheck, Unit Tests & Production Build
# -----------------------------------------------------------------------------
if [[ -d "$FRONTEND_DIR/node_modules" ]]; then
  run_step "frontend:lint"       "frontend-lint"      "$FRONTEND_DIR" npm run lint
  run_step "frontend:typecheck"  "frontend-typecheck" "$FRONTEND_DIR" npx tsc -b
  run_step "frontend:unit-tests" "frontend-vitest"    "$FRONTEND_DIR" npx vitest run --maxWorkers=2
  run_step "frontend:build"      "frontend-build"     "$FRONTEND_DIR" npm run build
else
  record_step "frontend:lint"       "SKIPPED" "frontend/node_modules missing"
  record_step "frontend:typecheck"  "SKIPPED" "frontend/node_modules missing"
  record_step "frontend:unit-tests" "SKIPPED" "frontend/node_modules missing"
  record_step "frontend:build"      "SKIPPED" "frontend/node_modules missing"
fi

# -----------------------------------------------------------------------------
# 7. Isolated Server Startup, Health Check, Connectivity & Playwright E2E
# -----------------------------------------------------------------------------
BE_PORT="$(find_free_port 8011)"
FE_PORT="$(find_free_port 5181)"
FE_URL="http://127.0.0.1:$FE_PORT"
BE_URL="http://127.0.0.1:$BE_PORT"
BE_UP=0
FE_UP=0

if [[ "$DB_READY" -eq 1 ]]; then
  if run_logged "backend-migrate-testdb" "$BACKEND_DIR" env DATABASE_URL="$ORIG_DB_URL" uv run --no-sync alembic upgrade head; then
    record_step "backend:migrate-test-db" "PASS" "$LAST_TAIL"
    mkdir -p "$LOG_DIR/backend-data"
    (
      cd "$BACKEND_DIR"
      DATABASE_URL="$ORIG_DB_URL" \
      AVATAR_DATA_DIR="$(host_path "$LOG_DIR/backend-data")" \
      AVATAR_APP_URL="$FE_URL" \
      AVATAR_ALLOWED_ORIGINS="$FE_URL,http://localhost:$FE_PORT" \
      exec uv run --no-sync uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$BE_PORT"
    ) >"$LOG_DIR/backend-server.log" 2>&1 </dev/null &
    BE_PID="$!"
    BE_WIN_PID="$(cat "/proc/$BE_PID/winpid" 2>/dev/null || true)"
    if HEALTH_BODY="$(wait_http_200 "$BE_URL/healthz" 45)"; then
      BE_UP=1
      record_step "backend:start-and-healthz" "PASS" "HTTP 200 on :$BE_PORT/healthz ($HEALTH_BODY)"
    else
      record_step "backend:start-and-healthz" "FAIL" "backend failed /healthz within 45s (see $LOG_DIR/backend-server.log)"
    fi
  else
    record_step "backend:migrate-test-db" "FAIL" "$LAST_TAIL"
    record_step "backend:start-and-healthz" "SKIPPED" "migration failed"
  fi
else
  record_step "backend:start-and-healthz" "SKIPPED" "requires local 'frameforge_test' DB ($DB_REASON)"
fi

if [[ -d "$FRONTEND_DIR/node_modules" ]]; then
  (
    cd "$FRONTEND_DIR"
    API_TARGET="$BE_URL" exec npx vite --host 127.0.0.1 --port "$FE_PORT" --strictPort
  ) >"$LOG_DIR/frontend-server.log" 2>&1 </dev/null &
  FE_PID="$!"
  FE_WIN_PID="$(cat "/proc/$FE_PID/winpid" 2>/dev/null || true)"
  if wait_http_200 "$FE_URL/" 45 >/dev/null; then
    FE_UP=1
    record_step "frontend:start" "PASS" "Vite dev server answered HTTP 200 on $FE_URL"
  else
    record_step "frontend:start" "FAIL" "Vite dev server did not answer on $FE_URL within 45s"
  fi
else
  record_step "frontend:start" "SKIPPED" "frontend/node_modules missing"
fi

if [[ "$BE_UP" -eq 1 && "$FE_UP" -eq 1 ]]; then
  if run_logged "fe-be-connectivity" "$BACKEND_DIR" uv run --no-sync python - "$FE_URL/api/v1/config" <<'PY'
import json, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=10) as resp:
    if resp.status != 200:
        sys.exit(1)
    data = json.loads(resp.read().decode("utf-8"))
presets = data.get("voice_options", {}).get("presets", [])
if data.get("provider") != "mock" or data.get("payments") != "mock" or len(presets) != 30:
    print(f"Unexpected config: provider={data.get('provider')} payments={data.get('payments')} presets={len(presets)}")
    sys.exit(1)
print(f"HTTP 200 via Vite proxy; provider={data['provider']} payments={data['payments']} presets={len(presets)}")
PY
  then
    record_step "integration:fe-to-be-api" "PASS" "$LAST_TAIL"
  else
    record_step "integration:fe-to-be-api" "FAIL" "$LAST_TAIL"
  fi
else
  record_step "integration:fe-to-be-api" "SKIPPED" "requires both running backend (:8011) and frontend (:$FE_PORT)"
fi

# -----------------------------------------------------------------------------
# 8. Browser End-to-End Journeys via Playwright Chromium
# -----------------------------------------------------------------------------
if [[ "$FE_UP" -eq 1 && -f "$LOG_DIR/config.json" ]]; then
  run_step "e2e:browser-voice-and-review" "e2e-verify-voice-browser" "$ROOT_DIR" \
    node "$(host_path "$ROOT_DIR/scripts/verify-voice-browser.mjs")" "$FE_URL" "$CONFIG_JSON_HOST" "$(host_path "$LOG_DIR/voice-browser.json")"
else
  record_step "e2e:browser-voice-and-review" "SKIPPED" "requires running frontend and voice config JSON"
fi

if [[ "$FE_UP" -eq 1 && -f "$LOG_DIR/config.json" ]]; then
  cat >"$LOG_DIR/e2e-ui-journey.mjs" <<'EOF'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const require = createRequire(process.env.FRONTEND_PKG)
const { chromium } = require('@playwright/test')

const baseUrl = process.env.E2E_BASE_URL
const liveDb = process.env.E2E_LIVE_DB === '1'
const cfg = JSON.parse(readFileSync(process.env.CONFIG_JSON, 'utf8'))

const consoleErrors = []
const pageErrors = []
const badApi = []

const browser = await chromium.launch()
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const page = await ctx.newPage()
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()) })
  page.on('pageerror', (e) => pageErrors.push(String(e)))

  if (liveDb) {
    page.on('response', (res) => {
      const u = res.url()
      if (u.includes('/api/v1/') && !u.endsWith('/auth/me') && res.status() >= 400) {
        badApi.push(`${res.status()} ${u}`)
      }
    })
    const email = `test-all-${Date.now()}@example.com`
    await page.goto(`${baseUrl}/signup`)
    await page.getByLabel('Name').fill('Test Runner')
    await page.getByLabel('Email').fill(email)
    await page.getByLabel('Password').fill('correct horse battery')
    await page.getByRole('button', { name: 'Create account' }).click()
    await page.waitForURL(/\/create/, { timeout: 20000 })
  } else {
    await page.route('**/api/v1/**', (route) => {
      const req = route.request()
      const path = new URL(req.url()).pathname.replace('/api/v1', '')
      const json = (s, b) => route.fulfill({ status: s, contentType: 'application/json', body: JSON.stringify(b) })
      if (path === '/config') return json(200, cfg)
      if (path === '/auth/me') return json(200, { id: 'u1', name: 'E2E', email: 'e2e@example.com', email_verified: true, role: 'user', active_sessions: 1 })
      if (path === '/wallet') return json(200, { balance_credits: 0, reserved_credits: 0, available_credits: 0 })
      if (path === '/scripts' || path === '/jobs' || path === '/wallet/transactions') return json(200, { items: [], total: 0, page: 1, page_size: 20 })
      if (path === '/my-voices') return json(200, { voices: [], max_voices: 5, used: 0 })
      if (path === '/banners') return json(200, { items: [] })
      if (path === '/account/credit') return json(200, { name: null, phone: null, tagline: null })
      return json(404, { detail: 'not mocked', code: 'not_found' })
    })
    await page.goto(`${baseUrl}/create`)
  }

  await page.getByText(/Mock mode/).first().waitFor({ timeout: 20000 })
  await page.locator('label').filter({ has: page.getByRole('radio', { name: /Choose a ready-made voice/ }) }).first().click()

  const voiceGroup = page.getByRole('radiogroup', { name: 'Ready-made voices' })
  await voiceGroup.locator('label').first().waitFor({ timeout: 10000 })
  const femaleCount = await voiceGroup.locator('label').count()
  if (femaleCount !== 14) throw new Error(`Expected 14 female rows, saw ${femaleCount}`)

  const scrollMetrics = await page.evaluate(() => {
    const g = document.querySelector('[role="radiogroup"][aria-label="Ready-made voices"]')
    const box = g?.parentElement
    if (!box) return null
    const cs = getComputedStyle(box)
    return { clientHeight: box.clientHeight, scrollHeight: box.scrollHeight, maxHeight: cs.maxHeight }
  })
  if (!scrollMetrics || scrollMetrics.scrollHeight <= scrollMetrics.clientHeight) {
    throw new Error(`Expected scrollable list container: ${JSON.stringify(scrollMetrics)}`)
  }

  await voiceGroup.locator('label').filter({ hasText: 'Kore' }).first().click()
  const search = page.getByRole('searchbox', { name: 'Search voices' })
  await search.fill('Warm')
  const warmCount = await voiceGroup.locator('label').count()
  if (warmCount !== 1) throw new Error(`Expected 1 match for 'Warm', saw ${warmCount}`)

  await search.fill('no-such-voice-xyz')
  await page.getByRole('heading', { name: 'No matching voices' }).waitFor({ timeout: 5000 })
  await page.getByRole('button', { name: 'Clear search' }).click()
  if ((await voiceGroup.locator('label').count()) !== 14) throw new Error('Clear search did not restore 14 female rows')

  await page.getByRole('button', { name: /Voice gender/i }).click()
  await page.getByRole('option', { name: /^Male/ }).click()
  const maleCount = await voiceGroup.locator('label').count()
  if (maleCount !== 16) throw new Error(`Expected 16 male rows, saw ${maleCount}`)
  const summaryText = await page.getByTestId('selected-voice-summary').innerText()
  if (!summaryText.includes('Kore') || !summaryText.includes('Firm') || !summaryText.includes('Female')) {
    throw new Error(`Selected voice did not persist across gender filter: ${summaryText}`)
  }

  for (const vp of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(vp)
    const overflow = await page.evaluate(() => ({
      sw: document.documentElement.scrollWidth,
      cw: document.documentElement.clientWidth,
    }))
    if (overflow.sw > overflow.cw) throw new Error(`Horizontal overflow at ${vp.width}px: ${JSON.stringify(overflow)}`)
  }

  if (consoleErrors.length || pageErrors.length || badApi.length) {
    throw new Error(`errors console=${JSON.stringify(consoleErrors)} page=${JSON.stringify(pageErrors)} api=${JSON.stringify(badApi)}`)
  }
  console.log(`mode=${liveDb ? 'live-frameforge_test' : 'mocked-api'} female=${femaleCount} male=${maleCount} scroll=${scrollMetrics.clientHeight}/${scrollMetrics.scrollHeight} summary="${summaryText.replace(/\s+/g, ' ')}"`)
} finally {
  await browser.close()
}
EOF
  run_step "e2e:browser-voice-ui-journey" "e2e-ui-journey" "$ROOT_DIR" \
    env FRONTEND_PKG="$(host_path "$FRONTEND_DIR/package.json")" E2E_BASE_URL="$FE_URL" E2E_LIVE_DB="$DB_READY" CONFIG_JSON="$CONFIG_JSON_HOST" \
    node "$(host_path "$LOG_DIR/e2e-ui-journey.mjs")"

  # Real @playwright/test spec that requires no Docker or credit grants: voice-mic.spec.ts
  TESTS_FORWARD="$(host_path "$FRONTEND_DIR/e2e/tests")"
  PW_RESULTS_FORWARD="$(host_path "$LOG_DIR/pw-mic-results")"
  cat >"$LOG_DIR/pw-nodb.config.mjs" <<EOF
export default {
  testDir: '${TESTS_FORWARD}',
  testMatch: '**/voice-mic.spec.ts',
  outputDir: '${PW_RESULTS_FORWARD}',
  reporter: 'list',
  timeout: 30000,
  use: {
    baseURL: '${FE_URL}',
    headless: true,
    launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] },
    permissions: ['microphone'],
  },
  projects: [
    {
      name: 'chromium-390',
      metadata: { engine: 'chromium', device: { id: '390', width: 390, height: 844 } },
      use: { browserName: 'chromium', viewport: { width: 390, height: 844 } },
    },
  ],
}
EOF
  run_step "e2e:playwright-voice-mic" "e2e-playwright-mic" "$FRONTEND_DIR" \
    env E2E_BASE_URL="$FE_URL" npx playwright test -c "$(host_path "$LOG_DIR/pw-nodb.config.mjs")"
else
  record_step "e2e:browser-voice-ui-journey" "SKIPPED" "requires running frontend and config JSON"
  record_step "e2e:playwright-voice-mic"    "SKIPPED" "requires running frontend dev server"
fi

# Credit-granting runtime job script and Docker-seeded Playwright suites stay explicitly guarded.
if [[ "$DB_READY" -eq 1 && "$BE_UP" -eq 1 && "$FE_UP" -eq 1 && "$WITH_CREDIT_GRANT" -eq 1 ]]; then
  run_step "voice:runtime-db-with-credits" "voice-runtime" "$BACKEND_DIR" \
    env PYTHONPATH="$BACKEND_DIR_HOST" DATABASE_URL="$ORIG_DB_URL" \
    uv run --no-sync python "$(host_path "$ROOT_DIR/scripts/verify_voice_runtime.py")" "$FE_URL" "$(host_path "$LOG_DIR/voice-runtime.json")"
else
  record_step "voice:runtime-db-with-credits" "SKIPPED" "requires frameforge_test DB + explicit --with-credit-grant (grants 1,000 test credits via ledger.grant)"
fi

record_step "e2e:playwright-layout-seeded" "SKIPPED" "frontend/e2e/tests/layout.spec.ts depends on e2e-backend.sh + seed.ts (Docker avatar-db-1 + 4,000 granted credits)"
record_step "e2e:playwright-voice-flows"  "SKIPPED" "frontend/e2e/tests/voice-flows.spec.ts calls 'docker exec' on avatar-db-1 and 'app.wallet.cli grant' (3,000 credits)"

# Explicit cleanup before reporting
cleanup

# -----------------------------------------------------------------------------
# 9. Final PASS / FAIL / SKIPPED Report
# -----------------------------------------------------------------------------
echo ""
echo "================================================================================"
echo "FRAMEFORGE TEST-ALL SUMMARY REPORT"
echo "================================================================================"
PASS_N=0 FAIL_N=0 SKIP_N=0
for i in "${!STEP_NAMES[@]}"; do
  st="${STEP_STATUSES[$i]}"
  printf '%-7s | %-34s | %s\n' "$st" "${STEP_NAMES[$i]}" "${STEP_DETAILS[$i]}"
  case "$st" in
    PASS) PASS_N=$((PASS_N + 1)) ;;
    FAIL) FAIL_N=$((FAIL_N + 1)) ;;
    SKIPPED) SKIP_N=$((SKIP_N + 1)) ;;
  esac
done
echo "--------------------------------------------------------------------------------"
echo "Totals: PASS=$PASS_N FAIL=$FAIL_N SKIPPED=$SKIP_N"
echo "Logs:   $LOG_DIR"
echo "================================================================================"

if [[ "$FAIL_N" -gt 0 ]]; then
  exit 1
elif [[ "$SKIP_N" -gt 0 ]]; then
  exit 2
fi
exit 0
