<#
.SYNOPSIS
  Windows launcher for scripts/test-all.sh using Git Bash.

.DESCRIPTION
  Runs scripts/test-all.sh with strict mock-mode isolation (never reads backend/.env,
  never prints secrets/passwords/DB URLs, never uses Docker, only permits local
  database 'frameforge_test', and never grants wallet credits without approval).

.PARAMETER SetupDatabaseCredential
  Prompt once for the local 'frameforge_test' role and password, verify connectivity
  and CREATE privilege, and save encrypted via DPAPI for this Windows user only.

.PARAMETER PromptDatabaseCredential
  Prompt once (masked, in-memory only) for local 'frameforge_test' role and password
  for this run without saving to disk.

.PARAMETER SkipFullDbSuite
  Passed through as --skip-full-db-suite.

.PARAMETER WithCreditGrant
  Explicitly authorizes credit-granting runtime checks on frameforge_test (--with-credit-grant).

.PARAMETER LogDir
  Optional custom directory for masked logs (outside repo recommended).
#>
[CmdletBinding()]
param(
    [switch]$SetupDatabaseCredential,
    [switch]$PromptDatabaseCredential,
    [switch]$SkipFullDbSuite,
    [switch]$WithCreditGrant,
    [string]$LogDir
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$TestDbName = 'frameforge_test'
$CredFile = Join-Path $env:LOCALAPPDATA 'frameforge\test-db-credential.xml'

function Find-GitBash {
    $candidates = @(
        "$env:ProgramFiles\Git\bin\bash.exe",
        "${env:ProgramFiles(x86)}\Git\bin\bash.exe",
        (Join-Path $env:LOCALAPPDATA 'Programs\Git\bin\bash.exe')
    )
    foreach ($p in $candidates) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    $onPath = Get-Command bash.exe -All -ErrorAction SilentlyContinue | Where-Object {
        $_.Source -notmatch '\\System32\\bash\.exe$'
    } | Select-Object -First 1
    if ($onPath) { return $onPath.Source }
    return $null
}

function Find-Psql {
    $cmd = Get-Command psql -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $hit = Get-ChildItem 'C:\Program Files\PostgreSQL\*\bin\psql.exe' -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($hit) { return $hit.FullName }
    return $null
}

function Test-LocalTestDb([pscredential]$Cred) {
    $psql = Find-Psql
    if (-not $psql) { return 'no-psql' }
    $env:PGPASSWORD = $Cred.GetNetworkCredential().Password
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $sql = "select current_database(), has_database_privilege(current_user, current_database(), 'CREATE')"
        $out = & $psql -h 127.0.0.1 -p 5432 -U $Cred.UserName -d $TestDbName -w -tAc $sql 2>&1 | Out-String
    } finally {
        $ErrorActionPreference = $old
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
    if ($out -match 'does not exist' -and $out -match 'database') { return 'database-missing' }
    if ($out -match 'password authentication failed|no password supplied') { return 'login-refused' }
    $parts = $out.Trim().Split('|')
    if ($parts.Count -eq 2 -and $parts[0] -eq $TestDbName -and $parts[1] -eq 't') { return 'ok' }
    if ($parts.Count -eq 2 -and $parts[0] -eq $TestDbName -and $parts[1] -ne 't') { return 'no-create-privilege' }
    return 'other-error'
}

function Build-TestDbUrl([pscredential]$Cred) {
    $u = [uri]::EscapeDataString($Cred.UserName)
    $p = [uri]::EscapeDataString($Cred.GetNetworkCredential().Password)
    return "postgresql+psycopg://${u}:${p}@127.0.0.1:5432/$TestDbName"
}

if ($SetupDatabaseCredential) {
    $role = Read-Host "PostgreSQL role for '$TestDbName' [frameforge_test]"
    if (-not $role) { $role = 'frameforge_test' }
    $secret = Read-Host "Password for '$role' (hidden)" -AsSecureString
    $cred = New-Object pscredential ($role, $secret)
    $state = Test-LocalTestDb $cred
    switch ($state) {
        'ok' {
            New-Item -ItemType Directory -Force -Path (Split-Path $CredFile) | Out-Null
            $cred | Export-Clixml -Path $CredFile
            Write-Host "Verified '$TestDbName'. Encrypted credential saved to user DPAPI store."
            exit 0
        }
        default {
            Write-Host "Setup failed ($state). Ensure local PostgreSQL database '$TestDbName' exists and role '$role' has CREATE privilege."
            exit 1
        }
    }
}

$GitBash = Find-GitBash
if (-not $GitBash) {
    Write-Error "Git Bash (bash.exe) not found. Install Git for Windows or run scripts/test-all.sh in bash."
    exit 1
}

$injectedUrl = $false
if (-not $env:FRAMEFORGE_TEST_DATABASE_URL -and -not $env:DATABASE_URL) {
    $cred = $null
    if ($PromptDatabaseCredential) {
        $cred = $Host.UI.PromptForCredential(
            'Frameforge test database',
            "Enter role and password for local '$TestDbName' (held in memory only).",
            'frameforge_test',
            ''
        )
    } elseif (Test-Path $CredFile) {
        try { $cred = Import-Clixml -Path $CredFile } catch { $cred = $null }
    }
    if ($cred) {
        $env:FRAMEFORGE_TEST_DATABASE_URL = Build-TestDbUrl $cred
        $injectedUrl = $true
    }
}

$bashArgs = @('scripts/test-all.sh')
if ($SkipFullDbSuite) { $bashArgs += '--skip-full-db-suite' }
if ($WithCreditGrant) { $bashArgs += '--with-credit-grant' }
if ($LogDir) {
    $unixLog = & $GitBash -c 'cygpath -u "$1"' _ $LogDir
    $bashArgs += @('--log-dir', $unixLog)
}

Push-Location $Root
try {
    & $GitBash @bashArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
    if ($injectedUrl) {
        Remove-Item Env:FRAMEFORGE_TEST_DATABASE_URL -ErrorAction SilentlyContinue
    }
}
exit $exitCode
