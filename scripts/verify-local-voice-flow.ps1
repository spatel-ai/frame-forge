<#
.SYNOPSIS
  Local verification of the merged voice-selection flow. Mock services only.

.DESCRIPTION
  Runs static checks, tests and a build, and checks the voice catalogue and the mapping from a
  chosen voice to the provider call with a fake client. It never reads backend/.env, never sets
  AVATAR_PROVIDER=fal, never calls fal.ai or Razorpay, and makes no audio samples.

  Database steps run ONLY when FRAMEFORGE_TEST_DATABASE_URL (or DATABASE_URL) is set in the
  calling shell and names a local database called exactly "frameforge_test". Otherwise they are
  reported BLOCKED. The address is never printed.

  Statuses: PASS, FAIL, BLOCKED, NOT RUN.
  Exit code: 0 = no FAIL and no BLOCKED; 1 = any FAIL; 2 = no FAIL but something BLOCKED.

.PARAMETER LogDir
  Folder for logs. Default: a new folder under the user's temp folder, outside the repository.
#>
[CmdletBinding()]
param(
    [string]$LogDir,
    # Run once, by a person, in a normal terminal: asks for the frameforge_test role and its
    # password with a masked prompt, checks the connection, and saves the password encrypted for
    # this Windows user only (DPAPI), outside the repository. Nothing is printed or logged.
    [switch]$SetupDatabaseCredential,
    # Opens one Windows credential dialog (masked) for the frameforge_test role. The credential is
    # held in memory for this run only: nothing is saved, printed or logged.
    [switch]$PromptDatabaseCredential,
    # With -PromptDatabaseCredential: run only these backend pytest runs against frameforge_test
    # and stop. Each entry is "label|pytest arguments separated by spaces".
    [string[]]$BackendTestRuns,
    # Skip the 17-minute full backend suite (for a smoke run after it has already passed).
    [switch]$SkipBackendSuite,
    # With -PromptDatabaseCredential: start the backend (mock mode, frameforge_test, port 8000)
    # and, if it is not already up, the frontend (port 5173), then LEAVE THEM RUNNING and exit.
    [switch]$StartServers,
    # With -PromptDatabaseCredential: grant test credits to one account in frameforge_test with
    # the application's own development-only command (app.wallet.cli grant), then stop.
    [string]$GrantEmail,
    [int]$GrantCredits
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
if (-not $LogDir) { $LogDir = Join-Path $env:TEMP ("frameforge-verify-" + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Results = New-Object System.Collections.Generic.List[object]
$Started = New-Object System.Collections.Generic.List[System.Diagnostics.Process]

function Add-Result([string]$Step, [string]$Status, [string]$Detail) {
    $Results.Add([pscustomobject]@{ Step = $Step; Status = $Status; Detail = $Detail })
    Write-Host ("[{0,-7}] {1} - {2}" -f $Status, $Step, $Detail)
}

# Anything that looks like user:password@ in a connection address is masked before it is logged.
function Protect-Text([string]$Text) {
    if ($null -eq $Text) { return '' }
    return ($Text -replace '://[^:/\s]+:[^@\s]+@', '://***:***@')
}

# Run one command, write its masked output to a log file, return exit code and last lines.
function Invoke-Logged([string]$Name, [string]$WorkDir, [string]$Exe, [string[]]$Arguments) {
    $log = Join-Path $LogDir ($Name + '.log')
    $out = @(); $code = 1
    Push-Location $WorkDir
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Arguments 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } catch { $out = @("$_"); $code = 1 } finally { $ErrorActionPreference = $old; Pop-Location }
    Protect-Text (($out | Out-String)) | Set-Content -Path $log -Encoding utf8
    $tail = Protect-Text ((@($out) | Where-Object { $_.Trim() } | Select-Object -Last 3) -join ' | ')
    return [pscustomobject]@{ Code = $code; Log = $log; Tail = $tail }
}

function Step-Command([string]$Step, [string]$Name, [string]$WorkDir, [string]$Exe, [string[]]$Arguments) {
    $r = Invoke-Logged $Name $WorkDir $Exe $Arguments
    if ($r.Code -eq 0) { Add-Result $Step 'PASS' $r.Tail } else { Add-Result $Step 'FAIL' ("exit {0}: {1}" -f $r.Code, $r.Tail) }
}

# --- Dedicated test database credential (never printed, never written in plain text) ----------
$TestDbName = 'frameforge_test'
$CredFile = Join-Path $env:LOCALAPPDATA 'frameforge\test-db-credential.xml'

function Find-Psql {
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $hit = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
    if ($hit) { return $hit.FullName }
    return $null
}

# Connects to frameforge_test on this machine and reports a category, never the address.
function Test-TestDatabase([pscredential]$Cred) {
    $psql = Find-Psql
    if (-not $psql) { return 'no-psql' }
    $env:PGPASSWORD = $Cred.GetNetworkCredential().Password
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $sql = "select current_database(), current_user, current_setting('server_version'), " +
            "has_database_privilege(current_user, current_database(), 'CONNECT'), " +
            "has_database_privilege(current_user, current_database(), 'CREATE')"
        $out = & $psql -h 127.0.0.1 -p 5432 -U $Cred.UserName -d $TestDbName -w -tAc $sql 2>&1 | Out-String
    } finally { $ErrorActionPreference = $old; Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }
    $script:DbFacts = ''
    if ($out -match 'does not exist' -and $out -match 'database') { return 'database-missing' }
    if ($out -match 'password authentication failed|no password supplied') { return 'login-refused' }
    $f = $out.Trim().Split('|')
    if ($f.Count -eq 5) {
        # Names, version and privileges only: nothing here is secret.
        $script:DbFacts = "current_database=$($f[0]); current_user=$($f[1]); server_version=$($f[2]); CONNECT=$($f[3]); CREATE=$($f[4])"
        if ($f[0] -ne $TestDbName) { return 'wrong-database' }
        if ($f[3] -ne 't') { return 'no-connect-privilege' }
        if ($f[4] -ne 't') { return 'no-create-privilege' }
        return 'ok'
    }
    return 'other-error'
}

function Get-TestDatabaseUrl([pscredential]$Cred) {
    $user = [uri]::EscapeDataString($Cred.UserName)
    $pass = [uri]::EscapeDataString($Cred.GetNetworkCredential().Password)
    return "postgresql+psycopg://${user}:${pass}@127.0.0.1:5432/$TestDbName"
}

if ($SetupDatabaseCredential) {
    $role = Read-Host "Role for the '$TestDbName' database [frameforge_test]"
    if (-not $role) { $role = 'frameforge_test' }
    $secret = Read-Host "Password for role '$role' (hidden)" -AsSecureString
    $cred = New-Object pscredential ($role, $secret)
    $state = Test-TestDatabase $cred
    switch ($state) {
        'ok' {
            New-Item -ItemType Directory -Force -Path (Split-Path $CredFile) | Out-Null
            $cred | Export-Clixml -Path $CredFile
            Write-Host "Connected to '$TestDbName' as '$role'. Credential saved, encrypted for this Windows user."
            exit 0
        }
        'database-missing' { Write-Host "Login worked, but no database named '$TestDbName' exists. Nothing was saved or changed."; exit 3 }
        'login-refused' { Write-Host "PostgreSQL refused the login: the role '$role' does not exist or the password is wrong. Nothing was saved."; exit 4 }
        'no-create-privilege' { Write-Host "Connected, but role '$role' may not create schemas in '$TestDbName' (the tests need that). Nothing was saved."; exit 5 }
        'no-psql' { Write-Host 'psql.exe was not found, so the connection could not be checked.'; exit 6 }
        default { Write-Host 'The connection failed for another reason. Nothing was saved.'; exit 7 }
    }
}

# Ask first, so the person is not kept waiting until the database step is reached.
$EnteredCred = $null
if ($PromptDatabaseCredential) {
    $EnteredCred = $Host.UI.PromptForCredential('Frameforge test database', "Role and password for the local '$TestDbName' database. Used for this run only; not saved.", 'frameforge_test', '')
}

# --- Safety: this process and its children are mock only -------------------------------------
$env:AVATAR_PROVIDER = 'mock'
$env:AVATAR_PAYMENTS = 'mock'
$env:AVATAR_ENV = 'development'
foreach ($n in 'FAL_KEY', 'RAZORPAY_KEY_ID', 'RAZORPAY_KEY_SECRET', 'RAZORPAY_WEBHOOK_SECRET', 'AVATAR_S3_BUCKET', 'USER_EMAIL', 'USER_EMAIL_PASSWORD') {
    if (Test-Path ("Env:" + $n)) { Set-Item -Path ("Env:" + $n) -Value '' }
}

# --- Optional: backend test runs only, against the dedicated test database --------------------
if ($BackendTestRuns) {
    $state = if ($EnteredCred) { Test-TestDatabase $EnteredCred } else { 'no-credential' }
    if ($state -ne 'ok') {
        Add-Result 'database:dedicated-test-db' 'BLOCKED' "credential not usable ($state)"
        exit 2
    }
    Add-Result 'database:dedicated-test-db' 'PASS' $script:DbFacts
    $env:DATABASE_URL = Get-TestDatabaseUrl $EnteredCred
    # Several runs may also arrive as one argument separated by ';' (how -File passes them).
    foreach ($run in @($BackendTestRuns | ForEach-Object { $_ -split ';' } | Where-Object { $_.Trim() })) {
        $label, $argText = $run.Trim().Split('|', 2)
        if ($null -eq $argText) { $argText = '' }
        $pytestArgs = @('run', 'pytest') + ($argText.Split(' ', [StringSplitOptions]::RemoveEmptyEntries)) + @('-q', '-p', 'no:cacheprovider')
        Step-Command "backend:$label" "backend-pytest-$label" $Backend 'uv' $pytestArgs
    }
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    $Results | ConvertTo-Json | Set-Content -Path (Join-Path $LogDir 'summary.json') -Encoding utf8
    if (@($Results | Where-Object Status -eq 'FAIL').Count -gt 0) { exit 1 } else { exit 0 }
}

# --- Optional: grant test credits through the application's development-only command ----------
if ($GrantEmail -and $GrantCredits -gt 0) {
    $state = if ($EnteredCred) { Test-TestDatabase $EnteredCred } else { 'no-credential' }
    if ($state -ne 'ok') { Add-Result 'database:dedicated-test-db' 'BLOCKED' "credential not usable ($state)"; exit 2 }
    Add-Result 'database:dedicated-test-db' 'PASS' $script:DbFacts
    $env:DATABASE_URL = Get-TestDatabaseUrl $EnteredCred
    Step-Command 'wallet:grant' 'wallet-grant' $Backend 'uv' @('run', 'python', '-m', 'app.wallet.cli', 'grant', $GrantEmail, "$GrantCredits")
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    exit $(if (@($Results | Where-Object Status -eq 'FAIL').Count) { 1 } else { 0 })
}

# --- Optional: start the local servers in mock mode and leave them running ---------------------
if ($StartServers) {
    $state = if ($EnteredCred) { Test-TestDatabase $EnteredCred } else { 'no-credential' }
    if ($state -ne 'ok') { Add-Result 'database:dedicated-test-db' 'BLOCKED' "credential not usable ($state)"; exit 2 }
    Add-Result 'database:dedicated-test-db' 'PASS' $script:DbFacts
    $env:DATABASE_URL = Get-TestDatabaseUrl $EnteredCred
    $listening = { param($port) [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) }
    if (& $listening 8000) { Add-Result 'backend:start' 'FAIL' 'port 8000 is already in use'; exit 1 }
    $mig = Invoke-Logged 'backend-migrate-testdb' $Backend 'uv' @('run', 'alembic', 'upgrade', 'head')
    if ($mig.Code -ne 0) { Add-Result 'backend:start' 'FAIL' ('migration failed: ' + $mig.Tail); exit 1 }
    Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', 'uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000' `
        -WorkingDirectory $Backend -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir 'backend.out.log') -RedirectStandardError (Join-Path $LogDir 'backend.err.log') | Out-Null
    if (-not (& $listening 5173)) {
        Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', 'npm run dev' -WorkingDirectory $Frontend -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $LogDir 'frontend.out.log') -RedirectStandardError (Join-Path $LogDir 'frontend.err.log') | Out-Null
    }
    $ok = $false
    foreach ($i in 1..60) {
        try { if ((Invoke-WebRequest -Uri 'http://127.0.0.1:8000/healthz' -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { $ok = $true; break } } catch { Start-Sleep -Seconds 1 }
    }
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    if ($ok) { Add-Result 'backend:start' 'PASS' 'healthz 200 on http://127.0.0.1:8000; left running' } else { Add-Result 'backend:start' 'FAIL' 'no answer from /healthz within 60 s' }
    exit $(if ($ok) { 0 } else { 1 })
}

# --- 1. Tools --------------------------------------------------------------------------------
foreach ($tool in 'git', 'node', 'npm', 'uv', 'ffmpeg', 'ffprobe') {
    $cmd = Get-Command $tool -ErrorAction SilentlyContinue
    if ($cmd) { Add-Result "tool:$tool" 'PASS' 'found on PATH' } else { Add-Result "tool:$tool" 'FAIL' 'not found on PATH' }
}

# --- 2. Git state ----------------------------------------------------------------------------
$branch = (& git -C $Root branch --show-current).Trim()
Add-Result 'git:branch' ($(if ($branch -eq 'development') { 'PASS' } else { 'FAIL' })) "on '$branch'"
$merges = & git -C $Root log --merges --oneline -20
foreach ($pr in 'voice-catalogue-30', 'voice-selection-ui') {
    $hit = $merges | Where-Object { $_ -match [regex]::Escape($pr) } | Select-Object -First 1
    if ($hit) { Add-Result "git:merged:$pr" 'PASS' $hit } else { Add-Result "git:merged:$pr" 'FAIL' 'no merge commit found in the last 20 merges' }
}
$tracked = & git -C $Root status --porcelain --untracked-files=no
Add-Result 'git:tracked-files-clean' ($(if (-not $tracked) { 'PASS' } else { 'FAIL' })) ($(if ($tracked) { "$(@($tracked).Count) tracked file(s) modified" } else { 'no tracked file modified' }))

# --- 3. Frontend: lint, types, unit tests, build ----------------------------------------------
if (-not (Test-Path (Join-Path $Frontend 'node_modules'))) {
    foreach ($s in 'frontend:lint', 'frontend:typecheck', 'frontend:unit-tests', 'frontend:build') {
        Add-Result $s 'BLOCKED' 'frontend/node_modules is missing; run "npm ci" in frontend first (not installed automatically)'
    }
} else {
    Step-Command 'frontend:lint' 'frontend-lint' $Frontend 'npm' @('run', 'lint')
    Step-Command 'frontend:typecheck' 'frontend-tsc' $Frontend 'npx' @('tsc', '-b')
    Step-Command 'frontend:unit-tests' 'frontend-vitest' $Frontend 'npx' @('vitest', 'run')
    Step-Command 'frontend:voice-tests' 'frontend-vitest-voice' $Frontend 'npx' @('vitest', 'run', 'src/features/create/voice', 'src/features/create/JobForm.test.tsx')
    Step-Command 'frontend:build' 'frontend-build' $Frontend 'npm' @('run', 'build')
}

# --- 4. Backend: lint, format, types, database-free tests ------------------------------------
Step-Command 'backend:ruff-check' 'backend-ruff-check' $Backend 'uv' @('run', 'ruff', 'check', '.')
Step-Command 'backend:ruff-format' 'backend-ruff-format' $Backend 'uv' @('run', 'ruff', 'format', '--check', '.')
Step-Command 'backend:mypy' 'backend-mypy' $Backend 'uv' @('run', 'mypy')
Step-Command 'backend:voice-tests-no-db' 'backend-pytest-nodb' $Backend 'uv' @(
    'run', 'pytest', 'tests/test_m56_settings.py', 'tests/test_m56_provider.py',
    'tests/test_m56_preset_jobs.py::test_the_job_pairs_cover_every_catalogue_preset',
    '--deselect', 'tests/test_m56_settings.py::test_migration_adds_and_removes_the_voice_columns',
    '-q', '-p', 'no:cacheprovider')

# --- 5. Voice catalogue, samples and selected-voice mapping (no database, fake provider client) ---
$voiceCheck = Join-Path $PSScriptRoot 'verify_voice_catalogue.py'
if (Test-Path $voiceCheck) {
    $env:PYTHONPATH = $Backend
    $r = Invoke-Logged 'voice-check' $Backend 'uv' @('run', 'python', $voiceCheck, (Join-Path $LogDir 'voice-check.json'))
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    if ($r.Code -eq 0) { Add-Result 'voice:catalogue-and-mapping' 'PASS' $r.Tail } else { Add-Result 'voice:catalogue-and-mapping' 'FAIL' ("exit {0}: {1}" -f $r.Code, $r.Tail) }
} else {
    Add-Result 'voice:catalogue-and-mapping' 'NOT RUN' 'scripts/verify_voice_catalogue.py is missing'
}

# --- 5b. API contract: the voice fields the backend sends against what the frontend knows -----
try {
    Push-Location $Backend
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $beJson = (& uv run python -m app.export_openapi 2>$null | Out-String)
    $ErrorActionPreference = $old
    Pop-Location
    $beFields = @(($beJson | ConvertFrom-Json).components.schemas.VoicePresetOut.properties.PSObject.Properties.Name | Sort-Object)
    $feSpec = Get-Content -Raw (Join-Path $Frontend 'src\api\openapi.json') | ConvertFrom-Json
    $feFields = @($feSpec.components.schemas.VoicePresetOut.properties.PSObject.Properties.Name | Sort-Object)
    $missing = @($beFields | Where-Object { $_ -notin $feFields })
    $catalogCode = Get-Content -Raw (Join-Path $Frontend 'src\features\create\voice\voiceCatalog.ts')
    $unread = @($missing | Where-Object { $catalogCode -notmatch ("raw\." + $_ + "\b|preset\." + $_ + "\b") })
    if ($missing.Count -eq 0) { Add-Result 'contract:voice-preset-fields' 'PASS' ("both sides list: " + ($beFields -join ', ')) }
    else { Add-Result 'contract:voice-preset-fields' 'FAIL' ("backend sends [" + ($missing -join ', ') + "] which the frontend's stored contract lacks; not read by voiceCatalog.ts: [" + ($unread -join ', ') + "]") }
} catch { Add-Result 'contract:voice-preset-fields' 'FAIL' ("comparison could not run: " + $_.Exception.Message) }

# --- 6. Dedicated test database gate ----------------------------------------------------------
# Accepts only a local database named exactly "frameforge_test". The address is never printed.
$dbUrl = $env:FRAMEFORGE_TEST_DATABASE_URL
if (-not $dbUrl) { $dbUrl = $env:DATABASE_URL }
$dbOk = $false; $dbWhy = 'no saved credential and no FRAMEFORGE_TEST_DATABASE_URL or DATABASE_URL in this shell; run this script once with -SetupDatabaseCredential (backend/.env is never read)'
if (-not $dbUrl -and (Test-Path $CredFile)) {
    try {
        $saved = Import-Clixml -Path $CredFile
        $state = Test-TestDatabase $saved
        if ($state -eq 'ok') { $dbUrl = Get-TestDatabaseUrl $saved } else { $dbWhy = "the saved credential no longer works ($state)" }
    } catch { $dbWhy = 'the saved credential could not be read by this Windows user' }
}
if (-not $dbUrl -and $PromptDatabaseCredential) {
    if ($EnteredCred) {
        $state = Test-TestDatabase $EnteredCred
        if ($state -eq 'ok') { $dbUrl = Get-TestDatabaseUrl $EnteredCred } else { $dbWhy = "the entered credential did not work ($state). $($script:DbFacts)" }
    } else { $dbWhy = 'the credential dialog was cancelled or could not be shown' }
}
if ($dbUrl) {
    try {
        $u = [uri]($dbUrl -replace '^[a-z0-9+]+://', 'postgresql://')
        $name = $u.AbsolutePath.TrimStart('/')
        if ($name -ne 'frameforge_test') { $dbWhy = "the configured database is named '$name', not 'frameforge_test'" }
        elseif ($u.Host -notin @('127.0.0.1', 'localhost', '::1')) { $dbWhy = 'the configured database is not on this machine' }
        else { $dbOk = $true; $dbWhy = ("local database 'frameforge_test'. " + $script:DbFacts).Trim() }
    } catch { $dbWhy = 'the configured database address could not be parsed' }
}
Add-Result 'database:dedicated-test-db' ($(if ($dbOk) { 'PASS' } else { 'BLOCKED' })) $dbWhy

# --- 7. Backend tests that need PostgreSQL ---------------------------------------------------
if ($dbOk -and $SkipBackendSuite) {
    $env:DATABASE_URL = $dbUrl
    Add-Result 'backend:all-tests' 'NOT RUN' 'skipped by -SkipBackendSuite'
} elseif ($dbOk) {
    $env:DATABASE_URL = $dbUrl
    Step-Command 'backend:all-tests' 'backend-pytest-all' $Backend 'uv' @('run', 'pytest', '-q', '-p', 'no:cacheprovider')
} else {
    Add-Result 'backend:all-tests' 'BLOCKED' "needs the dedicated test database: $dbWhy"
}

# --- 8. Local start-up: frontend always; backend only with the dedicated test database --------
function Start-Service-Process([string]$Name, [string]$WorkDir, [string]$CommandLine) {
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $CommandLine -WorkingDirectory $WorkDir -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir "$Name.out.log") -RedirectStandardError (Join-Path $LogDir "$Name.err.log")
    $Started.Add($p); return $p
}
function Wait-Http([string]$Url, [int]$Seconds) {
    $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) {
        try { return (Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5) } catch { Start-Sleep -Milliseconds 800 }
    }
    return $null
}
$FePort = 5181; $BePort = 8011
try {
    if ($dbOk) {
        $mig = Invoke-Logged 'backend-migrate-testdb' $Backend 'uv' @('run', 'alembic', 'upgrade', 'head')
        if ($mig.Code -ne 0) { Add-Result 'backend:start' 'FAIL' ("migration of frameforge_test failed: " + $mig.Tail) }
        else {
            $env:AVATAR_DATA_DIR = Join-Path $LogDir 'backend-data'
            $env:AVATAR_ALLOWED_ORIGINS = "http://127.0.0.1:$FePort"
            Start-Service-Process 'backend' $Backend "uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port $BePort" | Out-Null
            $h = Wait-Http "http://127.0.0.1:$BePort/healthz" 60
            if ($h -and $h.StatusCode -eq 200) {
                $cfg = (Invoke-WebRequest -Uri "http://127.0.0.1:$BePort/api/v1/config" -UseBasicParsing).Content | ConvertFrom-Json
                $n = @($cfg.voice_options.presets).Count
                $ok = ($cfg.provider -eq 'mock') -and ($cfg.payments -eq 'mock')
                Add-Result 'backend:start' ($(if ($ok) { 'PASS' } else { 'FAIL' })) "healthz 200; provider=$($cfg.provider); payments=$($cfg.payments); presets over HTTP=$n"
            } else { Add-Result 'backend:start' 'FAIL' 'no answer from /healthz within 60 s' }
        }
    } else {
        Add-Result 'backend:start' 'BLOCKED' "the backend refuses to start without a migrated database: $dbWhy"
    }
    if (Test-Path (Join-Path $Frontend 'node_modules')) {
        $env:API_TARGET = "http://127.0.0.1:$BePort"
        Start-Service-Process 'frontend' $Frontend "npx vite --host 127.0.0.1 --port $FePort --strictPort" | Out-Null
        $f = Wait-Http "http://127.0.0.1:$FePort/" 60
        if ($f -and $f.StatusCode -eq 200) { Add-Result 'frontend:start' 'PASS' "dev server answered 200 on port $FePort" }
        else { Add-Result 'frontend:start' 'FAIL' 'no answer from the dev server within 60 s' }
    } else { Add-Result 'frontend:start' 'BLOCKED' 'frontend/node_modules is missing' }
    # Browser check of the voice picker with a mocked API: needs no backend, database or Docker.
    $feUp = @($Results | Where-Object { $_.Step -eq 'frontend:start' -and $_.Status -eq 'PASS' }).Count -eq 1
    $browser = Join-Path $PSScriptRoot 'verify-voice-browser.mjs'
    $configJson = Join-Path $LogDir 'config.json'
    if ($feUp -and (Test-Path $browser) -and (Test-Path $configJson)) {
        $r = Invoke-Logged 'voice-browser' $Root 'node' @($browser, "http://127.0.0.1:$FePort", $configJson, (Join-Path $LogDir 'voice-browser.json'))
        if ($r.Code -eq 0) { Add-Result 'voice:browser-mocked-api' 'PASS' $r.Tail } else { Add-Result 'voice:browser-mocked-api' 'FAIL' ("exit {0}: {1}" -f $r.Code, $r.Tail) }
    } else {
        Add-Result 'voice:browser-mocked-api' 'BLOCKED' 'needs the frontend dev server and config.json from the catalogue check'
    }

    # Real jobs through the running stack: selected voice -> job -> mock provider -> audio back.
    $up = @($Results | Where-Object { $_.Step -in @('backend:start', 'frontend:start') -and $_.Status -eq 'PASS' }).Count -eq 2
    $runtime = Join-Path $PSScriptRoot 'verify_voice_runtime.py'
    if ($up -and (Test-Path $runtime)) {
        $env:PYTHONPATH = $Backend
        $r = Invoke-Logged 'voice-runtime' $Backend 'uv' @('run', 'python', $runtime, "http://127.0.0.1:$FePort", (Join-Path $LogDir 'voice-runtime.json'))
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
        if ($r.Code -eq 0) { Add-Result 'voice:running-system-flow' 'PASS' $r.Tail } else { Add-Result 'voice:running-system-flow' 'FAIL' ("exit {0}: {1}" -f $r.Code, $r.Tail) }
    } else {
        Add-Result 'voice:running-system-flow' 'BLOCKED' 'needs the backend and the frontend both running'
    }
    Add-Result 'e2e:playwright' 'BLOCKED' 'the existing suite needs its seeded backend (frontend/e2e/scripts/e2e-backend.sh), which uses the Docker database'
} finally {
    # Stop only what this script started, including child processes.
    foreach ($p in $Started) {
        if (-not $p.HasExited) { & taskkill /T /F /PID $p.Id 2>&1 | Out-Null }
    }
}

# --- 9. Summary ------------------------------------------------------------------------------
$Results | Format-Table -AutoSize -Wrap | Out-String -Width 200 | Write-Host
$Results | ConvertTo-Json | Set-Content -Path (Join-Path $LogDir 'summary.json') -Encoding utf8
$fail = @($Results | Where-Object Status -eq 'FAIL').Count
$blocked = @($Results | Where-Object Status -eq 'BLOCKED').Count
Write-Host ("PASS={0} FAIL={1} BLOCKED={2} NOT RUN={3}; logs: {4}" -f @($Results | Where-Object Status -eq 'PASS').Count, $fail, $blocked, @($Results | Where-Object Status -eq 'NOT RUN').Count, $LogDir)
if ($fail -gt 0) { exit 1 } elseif ($blocked -gt 0) { exit 2 } else { exit 0 }
