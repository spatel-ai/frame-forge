<#
.SYNOPSIS
    Starts the local FrameForge OpenMontage YouTube generation stack with optional Fal.ai voice features.

.DESCRIPTION
    Dedicated real-generation launcher (leaves scripts/dev-local.ps1 MockProvider workflow untouched):
    - Always starts YouTube jobs in openmontage mode using Claude Code CLI and HyperFrames.
    - Silent YouTube generation is the default and does not require FAL_KEY.
    - Fal voice/avatar features are enabled only with the explicit -EnableFalVoice switch and a valid FAL_KEY.
    - Strictly refuses production environment, Razorpay payments/keys, or non-frameforge_test databases.
    - Never prints or logs FAL_KEY or other secrets; never invokes Docker or Razorpay.
    - Puts the verified FFmpeg directory (-FfmpegDir, FRAMEFORGE_FFMPEG_DIR, PATH, or D:\Tools\ffmpeg\bin)
      first on the backend's PATH, and runs npx offline so HyperFrames is taken from the local npm cache.
    - Starts one long-video worker (D-111): the backend makes short videos itself, but the parts of
      a long video are made only by openmontage_worker. Silent without -EnableFalVoice.
    - Tracks launcher-owned PIDs in %LOCALAPPDATA%\frameforge\dev-local-fal-state.json.
#>
[CmdletBinding()]
param(
    [ValidateSet('start', 'stop', 'status')]
    [string]$Action = 'start',
    [switch]$PromptDatabaseCredential,
    [switch]$Foreground,
    [switch]$ValidateOnly,
    [switch]$EnableFalVoice,
    [string]$FfmpegDir = '',
    [string]$EnvFile = '',
    [string]$LogDir,
    [int]$BackendTimeoutSeconds = 30,
    [int]$FrontendTimeoutSeconds = 30
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ScriptRoot
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'
$PythonExe = Join-Path $BackendDir '.venv\Scripts\python.exe'
$ViteBin = Join-Path $FrontendDir 'node_modules\vite\bin\vite.js'
$OpenMontageRepoDir = [System.IO.Path]::GetFullPath((Join-Path $RepoRoot '..\OpenMontage'))

$BackendHost = '127.0.0.1'
$BackendPort = 8000
$BackendUrl = "http://${BackendHost}:${BackendPort}"
$HealthUrl = "${BackendUrl}/healthz"

$FrontendHost = '127.0.0.1'
$FrontendPort = 5173
$FrontendUrl = "http://${FrontendHost}:${FrontendPort}"
$ProxyConfigUrl = "${FrontendUrl}/api/v1/config"
$ProxyAuthProbeUrl = "${FrontendUrl}/api/v1/auth/me"

$AppDataRoot = Join-Path $env:LOCALAPPDATA 'frameforge'
$StateFile = Join-Path $AppDataRoot 'dev-local-fal-state.json'
$CredFile = Join-Path $AppDataRoot 'test-db-credential.xml'

$script:SensitiveValues = New-Object System.Collections.Generic.List[string]

function Add-SensitiveLiteral {
    param([string]$Value)
    if (-not [string]::IsNullOrEmpty($Value)) {
        if (-not $script:SensitiveValues.Contains($Value)) {
            $script:SensitiveValues.Add($Value)
        }
    }
}

function Protect-SecretText {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) {
        return $Text
    }
    $masked = $Text
    foreach ($secret in $script:SensitiveValues) {
        if ($secret.Length -ge 3) {
            $masked = $masked.Replace($secret, '***')
        }
    }
    $masked = [regex]::Replace($masked, '(?i)(postgres(?:ql)?(?:\+\w+)?://)([^\s:@/]+):([^\s@/]+)@', '$1***:***@')
    $masked = [regex]::Replace($masked, '(?i)(token=)([A-Za-z0-9._\-]+)', '$1***')
    $masked = [regex]::Replace($masked, '(?i)("?(?:password|secret|token|fal_key|razorpay_key_secret)"?\s*[:=]\s*"?)([^\s",}]+)', '$1***')
    return $masked
}

function Write-SafeInfo {
    param([string]$Message)
    # Logging must not enter the function success-output stream: callers capture
    # Assert-FalLaunchConfiguration into $falConfig and expect its hashtable only.
    Write-Host (Protect-SecretText $Message)
}

function Write-SafeError {
    param([string]$Message)
    [Console]::Error.WriteLine((Protect-SecretText $Message))
}

function Show-MaskedLogTail {
    param(
        [string]$Path,
        [int]$Lines = 25
    )
    if (-not (Test-Path $Path)) {
        return
    }
    Write-SafeInfo "--- Last $Lines lines of $Path (secrets masked) ---"
    $tail = Get-Content -Path $Path -Tail $Lines -ErrorAction SilentlyContinue
    foreach ($line in $tail) {
        Write-SafeInfo "  $line"
    }
}

function Read-DotEnvConfig {
    param(
        [string]$Path,
        [string[]]$Keys
    )
    $result = @{}
    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return $result
    }
    $wanted = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
    foreach ($k in $Keys) {
        [void]$wanted.Add($k)
    }
    $lines = [System.IO.File]::ReadAllLines($Path, [System.Text.Encoding]::UTF8)
    foreach ($rawLine in $lines) {
        if ([string]::IsNullOrWhiteSpace($rawLine)) {
            continue
        }
        $line = $rawLine.Trim()
        if ($line.StartsWith('#')) {
            continue
        }
        if ($line -match '^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $name = $Matches[1]
            if (-not $wanted.Contains($name)) {
                continue
            }
            $val = $Matches[2].Trim()
            if ($val.StartsWith('"')) {
                if ($val -match '^"([^"]*)"(?:\s+#.*)?$') {
                    $val = $Matches[1]
                }
            } elseif ($val.StartsWith("'")) {
                if ($val -match "^'([^']*)'(?:\s+#.*)?$") {
                    $val = $Matches[1]
                }
            } else {
                $val = ($val -replace '\s+#.*$', '').Trim()
            }
            if ($name -eq 'FAL_KEY' -and -not [string]::IsNullOrWhiteSpace($val)) {
                Add-SensitiveLiteral $val.Trim()
            }
            $result[$name] = $val
        }
    }
    return $result
}

function Resolve-ConfigValue {
    param(
        [string]$Name,
        [hashtable]$DotEnvValues
    )
    $procVal = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if (-not [string]::IsNullOrWhiteSpace($procVal)) {
        $trimmed = $procVal.Trim()
        if ($Name -eq 'FAL_KEY') {
            Add-SensitiveLiteral $trimmed
        }
        return $trimmed
    }
    if ($DotEnvValues.ContainsKey($Name) -and -not [string]::IsNullOrWhiteSpace($DotEnvValues[$Name])) {
        return $DotEnvValues[$Name].Trim()
    }
    return ''
}

function Assert-FalLaunchConfiguration {
    param([switch]$EnableFalVoice)

    $resolvedEnvFile = if (-not [string]::IsNullOrWhiteSpace($EnvFile)) {
        $EnvFile
    } else {
        Join-Path $BackendDir '.env'
    }
    $envExists = Test-Path -LiteralPath $resolvedEnvFile -PathType Leaf
    $requiredKeys = @('FAL_KEY', 'AVATAR_PROVIDER', 'AVATAR_CLONING_ENABLED', 'AVATAR_ENV', 'AVATAR_PAYMENTS')
    $dotEnv = Read-DotEnvConfig -Path $resolvedEnvFile -Keys $requiredKeys

    $missingHint = if (-not $envExists) {
        " Env file '$resolvedEnvFile' was not found."
    } else {
        " Check '$resolvedEnvFile'."
    }

    foreach ($rzpVar in @('RAZORPAY_KEY_ID', 'RAZORPAY_KEY_SECRET', 'RAZORPAY_WEBHOOK_SECRET')) {
        $val = [Environment]::GetEnvironmentVariable($rzpVar, 'Process')
        if (-not [string]::IsNullOrWhiteSpace($val)) {
            throw "Refusing startup: $rzpVar must not be set in local Fal.ai testing (payments must stay mock)."
        }
    }

    $prov = Resolve-ConfigValue -Name 'AVATAR_PROVIDER' -DotEnvValues $dotEnv
    if ($prov.ToLowerInvariant() -cne 'fal') {
        $shown = if ([string]::IsNullOrEmpty($prov)) { 'unset' } else { "'$prov'" }
        throw "Refusing startup: AVATAR_PROVIDER must be 'fal' (currently $shown). Set AVATAR_PROVIDER=fal.${missingHint}"
    }

    $envName = Resolve-ConfigValue -Name 'AVATAR_ENV' -DotEnvValues $dotEnv
    if ($envName.ToLowerInvariant() -cne 'development') {
        $shown = if ([string]::IsNullOrEmpty($envName)) { 'unset' } else { "'$envName'" }
        throw "Refusing startup: AVATAR_ENV must be 'development' (currently $shown). Production or non-development environments are forbidden by the local Fal.ai launcher.${missingHint}"
    }

    $pay = Resolve-ConfigValue -Name 'AVATAR_PAYMENTS' -DotEnvValues $dotEnv
    if ($pay.ToLowerInvariant() -cne 'mock') {
        $shown = if ([string]::IsNullOrEmpty($pay)) { 'unset' } else { "'$pay'" }
        throw "Refusing startup: AVATAR_PAYMENTS must be 'mock' (currently $shown). Live Razorpay or non-mock payments are forbidden in local Fal.ai testing.${missingHint}"
    }

    $falKey = ''
    $falEnabled = [bool]$EnableFalVoice

    if ($falEnabled) {
        $falKey = Resolve-ConfigValue -Name 'FAL_KEY' -DotEnvValues $dotEnv
        if ([string]::IsNullOrWhiteSpace($falKey)) {
            throw "Fal voice was explicitly enabled, but FAL_KEY is missing or empty.${missingHint} Remove -EnableFalVoice for silent YouTube generation."
        }
        $cloning = Resolve-ConfigValue -Name 'AVATAR_CLONING_ENABLED' -DotEnvValues $dotEnv
        if ($cloning.ToLowerInvariant() -cne 'true') {
            $shown = if ([string]::IsNullOrEmpty($cloning)) { 'unset' } else { "'$cloning'" }
            throw "Refusing startup: AVATAR_CLONING_ENABLED must be 'true' when -EnableFalVoice is supplied (currently $shown).${missingHint}"
        }
        Write-SafeInfo 'Fal voice/avatar features explicitly enabled; FAL_KEY will be passed to the backend.'
        $cloningEnabled = 'true'
    } else {
        Write-SafeInfo 'Silent YouTube mode selected: FAL_KEY is explicitly blanked, Fal voice/avatar features are disabled, and no TTS call will be made.'
        $cloningEnabled = 'false'
    }

    return @{
        FAL_KEY                = $falKey
        FalEnabled             = $falEnabled
        AVATAR_PROVIDER        = 'fal'
        AVATAR_CLONING_ENABLED = $cloningEnabled
        AVATAR_ENV             = 'development'
        AVATAR_PAYMENTS        = 'mock'
    }
}

function Assert-TestDatabaseUrl {
    param([string]$RawUrl)
    if ([string]::IsNullOrWhiteSpace($RawUrl)) {
        throw 'Database URL is empty.'
    }
    Add-SensitiveLiteral $RawUrl
    $normalized = $RawUrl.Trim()
    if ($normalized.StartsWith('postgresql://')) {
        $normalized = 'postgresql+psycopg://' + $normalized.Substring('postgresql://'.Length)
    } elseif ($normalized.StartsWith('postgres://')) {
        $normalized = 'postgresql+psycopg://' + $normalized.Substring('postgres://'.Length)
    }

    $parseTarget = $normalized -replace '^postgresql\+psycopg://', 'postgresql://'
    [Uri]$uri = $null
    if (-not [Uri]::TryCreate($parseTarget, [UriKind]::Absolute, [ref]$uri)) {
        throw 'Configured test database URL could not be parsed cleanly.'
    }
    if ($uri.Scheme -ne 'postgresql') {
        throw "Unsupported database scheme. Expected PostgreSQL for local 'frameforge_test'."
    }
    $dbHost = $uri.Host.ToLowerInvariant()
    if ($dbHost -notin @('127.0.0.1', 'localhost')) {
        throw "Refusing database host '$dbHost'. Local launcher allows only 127.0.0.1 or localhost."
    }
    $dbName = $uri.AbsolutePath.Trim('/')
    if ($dbName -cne 'frameforge_test') {
        throw "Refusing database '$dbName'. Local launcher is strictly restricted to 'frameforge_test'."
    }
    if (-not [string]::IsNullOrEmpty($uri.UserInfo)) {
        $parts = $uri.UserInfo.Split(':', 2)
        if ($parts.Length -eq 2) {
            Add-SensitiveLiteral ([Uri]::UnescapeDataString($parts[1]))
            Add-SensitiveLiteral $parts[1]
        }
    }
    return $normalized
}

function Resolve-TestDatabaseUrl {
    if (-not [string]::IsNullOrWhiteSpace($env:FRAMEFORGE_TEST_DATABASE_URL) -and -not $PromptDatabaseCredential) {
        return (Assert-TestDatabaseUrl $env:FRAMEFORGE_TEST_DATABASE_URL)
    }
    if (-not [string]::IsNullOrWhiteSpace($env:DATABASE_URL)) {
        [void](Assert-TestDatabaseUrl $env:DATABASE_URL)
        Write-SafeInfo "Ignoring inherited DATABASE_URL; local launcher targets local 'frameforge_test' via DPAPI credential."
    }

    if ($PromptDatabaseCredential -or (-not (Test-Path $CredFile))) {
        if (-not $PromptDatabaseCredential) {
            throw "No saved DPAPI credential found at '$CredFile'. Run '.\scripts\test-all.ps1 -SetupDatabaseCredential' once (or pass -PromptDatabaseCredential) to store encrypted credentials for local 'frameforge_test'."
        }
        New-Item -ItemType Directory -Force -Path $AppDataRoot | Out-Null
        $cred = Get-Credential -Message "Enter local PostgreSQL credentials for database 'frameforge_test' (DPAPI-encrypted on this Windows account)."
        if (-not $cred) {
            throw 'Database credential prompt was cancelled.'
        }
        $cred | Export-Clixml -Path $CredFile
        Write-SafeInfo "Saved encrypted DPAPI credential to $CredFile."
    }

    $saved = Import-Clixml -Path $CredFile
    $plainPassword = $saved.GetNetworkCredential().Password
    Add-SensitiveLiteral $plainPassword
    $escUser = [Uri]::EscapeDataString($saved.UserName)
    $escPass = [Uri]::EscapeDataString($plainPassword)
    Add-SensitiveLiteral $escPass
    return (Assert-TestDatabaseUrl "postgresql+psycopg://${escUser}:${escPass}@127.0.0.1:5432/frameforge_test")
}

function Resolve-FfmpegDir {
    <# The first candidate folder holding both ffmpeg.exe and ffprobe.exe (HyperFrames and the final
       video check need both). Order: -FfmpegDir, FRAMEFORGE_FFMPEG_DIR, ffmpeg on PATH, the known
       local install. Throws when none is found, instead of failing later inside the render. #>
    param([string]$Preferred = '')
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($c in @($Preferred, $env:FRAMEFORGE_FFMPEG_DIR)) {
        if (-not [string]::IsNullOrWhiteSpace($c)) { $candidates.Add($c) }
    }
    $onPath = Get-Command ffmpeg -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($onPath) { $candidates.Add((Split-Path -Parent $onPath.Source)) }
    $candidates.Add('D:\Tools\ffmpeg\bin')
    foreach ($dir in $candidates) {
        if ((Test-Path -LiteralPath (Join-Path $dir 'ffmpeg.exe') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $dir 'ffprobe.exe') -PathType Leaf)) {
            return [System.IO.Path]::GetFullPath($dir)
        }
    }
    throw "FFmpeg was not found (need ffmpeg.exe and ffprobe.exe). Pass -FfmpegDir <folder> or set FRAMEFORGE_FFMPEG_DIR."
}

function Get-YoutubeRenderEnvironment {
    <# Backend settings for real (OpenMontage + HyperFrames) YouTube generation. The FFmpeg folder
       goes first on PATH; npm runs offline so every `npx --yes hyperframes` (doctor, check, render)
       uses the cached CLI instead of asking the npm registry first (job 1037f50a, 2026-12-22). #>
    param(
        [Parameter(Mandatory)][string]$FfmpegDir,
        [Parameter(Mandatory)][string]$OpenMontageDir,
        [string]$BasePath = $env:PATH
    )
    $rest = @(($BasePath -split ';') | Where-Object {
        -not [string]::IsNullOrWhiteSpace($_) -and $_.TrimEnd('\') -ine $FfmpegDir.TrimEnd('\')
    })
    $renderEnv = @{
        YT_WORKER_MODE             = 'openmontage'
        AVATAR_CLAUDE_MODE         = 'cli'
        YT_RENDER_RUNTIME          = 'hyperframes'
        CLAUDE_CLI_TIMEOUT_SECONDS = '2400'
        OPENMONTAGE_REPO_DIR       = $OpenMontageDir
        npm_config_offline         = 'true'
        PATH                       = (@($FfmpegDir) + $rest) -join ';'
    }
    # Local 3D animation (D-108) builds its character with Blender (D-106). Offered in the UI only
    # when Blender is found: FRAMEFORGE_BLENDER_EXE, else the portable install used for P-C1.
    $blender = $env:FRAMEFORGE_BLENDER_EXE
    if ([string]::IsNullOrWhiteSpace($blender)) {
        $blender = 'F:\tools\blender\blender-4.5.18-windows-x64\blender.exe'
    }
    if (Test-Path -LiteralPath $blender -PathType Leaf) {
        $renderEnv['FRAMEFORGE_BLENDER_EXE'] = $blender
    }
    return $renderEnv
}

function Invoke-NativeCaptured {
    param([scriptblock]$Command)
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $Command 2>&1
        return [PSCustomObject]@{
            ExitCode = $LASTEXITCODE
            Output   = (($output | ForEach-Object { "$_" }) -join [Environment]::NewLine).Trim()
            Lines    = @($output | ForEach-Object { "$_" })
        }
    } finally {
        $ErrorActionPreference = $prevPref
    }
}

function Invoke-DatabasePreflight {
    param([string]$DbUrl)

    $parseTarget = $DbUrl -replace '^postgresql\+psycopg://', 'postgresql://'
    [Uri]$uri = [Uri]$parseTarget
    $pgHost = if ($uri.Host) { $uri.Host } else { '127.0.0.1' }
    $pgPort = if ($uri.Port -gt 0) { $uri.Port } else { 5432 }

    $tcpClient = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $tcpClient.BeginConnect($pgHost, $pgPort, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(3000, $false)) {
            throw "PostgreSQL is not reachable on ${pgHost}:${pgPort} (connection timed out). Start your local PostgreSQL instance first."
        }
        $tcpClient.EndConnect($async)
    } catch {
        throw "PostgreSQL preflight failed on ${pgHost}:${pgPort}: $($_.Exception.Message)"
    } finally {
        $tcpClient.Close()
    }

    $prevDbUrl = $env:DATABASE_URL
    Push-Location $BackendDir
    try {
        $env:DATABASE_URL = $DbUrl
        $dbNameScript = "import os, sqlalchemy as sa; from app.core.database import make_engine; e = make_engine(os.environ['DATABASE_URL']); c = e.connect(); db = c.execute(sa.text('SELECT current_database()')).scalar(); c.close(); e.dispose(); assert db == 'frameforge_test', f'unexpected db {db!r}'; print('DB_TARGET_OK=' + db)"
        $nameRes = Invoke-NativeCaptured -Command { & $PythonExe -c $dbNameScript }
        if ($nameRes.ExitCode -ne 0) {
            throw "PostgreSQL target check for 'frameforge_test' failed: $(Protect-SecretText $nameRes.Output)"
        }

        $dbCheckScript = "import os; from app.core.database import check_database, make_engine; e = make_engine(os.environ['DATABASE_URL']); check_database(e); e.dispose(); print('DB_PREFLIGHT_OK=frameforge_test')"
        $checkRes = Invoke-NativeCaptured -Command { & $PythonExe -c $dbCheckScript }
        if ($checkRes.ExitCode -ne 0) {
            if ($checkRes.Output -match 'not up to date') {
                Write-SafeInfo "Local 'frameforge_test' schema is behind Alembic head; running upgrade..."
                $migRes = Invoke-NativeCaptured -Command { & $PythonExe -m alembic upgrade head }
                if ($migRes.ExitCode -ne 0) {
                    throw "Automatic Alembic upgrade of 'frameforge_test' failed: $(Protect-SecretText $migRes.Output)"
                }
                Write-SafeInfo "Upgraded local 'frameforge_test' schema to Alembic head."
                $checkRes = Invoke-NativeCaptured -Command { & $PythonExe -c $dbCheckScript }
            }
            if ($checkRes.ExitCode -ne 0) {
                throw "PostgreSQL preflight for 'frameforge_test' failed: $(Protect-SecretText $checkRes.Output)"
            }
        }
        Write-SafeInfo ($checkRes.Lines | Select-Object -Last 1)
    } finally {
        Pop-Location
        if ($null -eq $prevDbUrl) {
            Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
        } else {
            $env:DATABASE_URL = $prevDbUrl
        }
    }
}

function Get-PortListeners {
    param([int]$Port)
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if (-not $conns) {
        return @()
    }
    $byPid = @{}
    foreach ($c in $conns) {
        $procId = [int]$c.OwningProcess
        if (-not $byPid.ContainsKey($procId)) {
            $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
            $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
            $cmdLine = if ($cim -and $cim.CommandLine) { Protect-SecretText ([string]$cim.CommandLine) } else { '<unavailable>' }
            $procName = if ($proc) { $proc.ProcessName } elseif ($cim) { $cim.Name } else { '<unknown>' }
            $byPid[$procId] = [PSCustomObject]@{
                ProcessId    = $procId
                LocalAddress = [string]$c.LocalAddress
                LocalPort    = $Port
                ProcessName  = $procName
                CommandLine  = $cmdLine
            }
        }
    }
    return @($byPid.Values)
}

function Get-ProcessStartTicks {
    param([System.Diagnostics.Process]$Process)
    try {
        return [int64]$Process.StartTime.ToUniversalTime().Ticks
    } catch {
        return [int64]0
    }
}

function Get-ProcessStartTicksById {
    param([int]$ProcessId)
    if ($ProcessId -le 0) {
        return [int64]0
    }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $proc) {
        return [int64]0
    }
    return (Get-ProcessStartTicks -Process $proc)
}

$DetachedLauncherSource = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace FrameForgeFal
{
    public sealed class LaunchResult
    {
        public int ProcessId { get; set; }
        public long StartTimeUtcTicks { get; set; }
    }

    public static class DetachedProcessLauncher
    {
        private const uint GENERIC_READ = 0x80000000;
        private const uint GENERIC_WRITE = 0x40000000;
        private const uint FILE_SHARE_READ = 0x00000001;
        private const uint FILE_SHARE_WRITE = 0x00000002;
        private const uint FILE_SHARE_DELETE = 0x00000004;
        private const uint CREATE_ALWAYS = 2;
        private const uint OPEN_EXISTING = 3;
        private const uint FILE_ATTRIBUTE_NORMAL = 0x00000080;

        private const int STARTF_USESHOWWINDOW = 0x00000001;
        private const int STARTF_USESTDHANDLES = 0x00000100;
        private const short SW_HIDE = 0;

        private const uint DETACHED_PROCESS = 0x00000008;
        private const uint CREATE_NEW_PROCESS_GROUP = 0x00000200;
        private const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;
        private const uint EXTENDED_STARTUPINFO_PRESENT = 0x00080000;
        private static readonly IntPtr PROC_THREAD_ATTRIBUTE_HANDLE_LIST = new IntPtr(0x00020002);
        private static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

        [StructLayout(LayoutKind.Sequential)]
        private struct SECURITY_ATTRIBUTES
        {
            public int nLength;
            public IntPtr lpSecurityDescriptor;
            [MarshalAs(UnmanagedType.Bool)]
            public bool bInheritHandle;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct STARTUPINFOEX
        {
            public STARTUPINFO StartupInfo;
            public IntPtr lpAttributeList;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public int dwProcessId;
            public int dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct FILETIME
        {
            public uint dwLowDateTime;
            public uint dwHighDateTime;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateFileW(
            string lpFileName,
            uint dwDesiredAccess,
            uint dwShareMode,
            ref SECURITY_ATTRIBUTES lpSecurityAttributes,
            uint dwCreationDisposition,
            uint dwFlagsAndAttributes,
            IntPtr hTemplateFile);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool InitializeProcThreadAttributeList(
            IntPtr lpAttributeList,
            int dwAttributeCount,
            int dwFlags,
            ref IntPtr lpSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool UpdateProcThreadAttribute(
            IntPtr lpAttributeList,
            uint dwFlags,
            IntPtr Attribute,
            IntPtr lpValue,
            IntPtr cbSize,
            IntPtr lpPreviousValue,
            IntPtr lpReturnSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern void DeleteProcThreadAttributeList(IntPtr lpAttributeList);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateProcessW(
            string lpApplicationName,
            StringBuilder lpCommandLine,
            IntPtr lpProcessAttributes,
            IntPtr lpThreadAttributes,
            [MarshalAs(UnmanagedType.Bool)] bool bInheritHandles,
            uint dwCreationFlags,
            IntPtr lpEnvironment,
            string lpCurrentDirectory,
            ref STARTUPINFOEX lpStartupInfo,
            out PROCESS_INFORMATION lpProcessInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetProcessTimes(
            IntPtr hProcess,
            out FILETIME lpCreationTime,
            out FILETIME lpExitTime,
            out FILETIME lpKernelTime,
            out FILETIME lpUserTime);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CloseHandle(IntPtr hObject);

        private static bool IsValidHandle(IntPtr handle)
        {
            return handle != IntPtr.Zero && handle != INVALID_HANDLE_VALUE;
        }

        private static void SafeCloseHandle(IntPtr handle)
        {
            if (IsValidHandle(handle))
            {
                CloseHandle(handle);
            }
        }

        public static LaunchResult StartDetached(
            string applicationPath,
            string commandLine,
            string workingDirectory,
            string environmentBlock,
            string stdoutPath,
            string stderrPath)
        {
            SECURITY_ATTRIBUTES sa = new SECURITY_ATTRIBUTES();
            sa.nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES));
            sa.lpSecurityDescriptor = IntPtr.Zero;
            sa.bInheritHandle = true;

            IntPtr hIn = INVALID_HANDLE_VALUE;
            IntPtr hOut = INVALID_HANDLE_VALUE;
            IntPtr hErr = INVALID_HANDLE_VALUE;
            IntPtr attrList = IntPtr.Zero;
            bool attrListInitialized = false;
            IntPtr envPtr = IntPtr.Zero;
            GCHandle handlesPin = new GCHandle();
            PROCESS_INFORMATION pi = new PROCESS_INFORMATION();

            try
            {
                hIn = CreateFileW("NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, ref sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
                if (!IsValidHandle(hIn))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "Failed to open NUL stdin handle.");
                }

                uint share = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
                hOut = CreateFileW(stdoutPath, GENERIC_WRITE, share, ref sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
                if (!IsValidHandle(hOut))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), string.Format("Failed to open stdout log '{0}'.", stdoutPath));
                }

                hErr = CreateFileW(stderrPath, GENERIC_WRITE, share, ref sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
                if (!IsValidHandle(hErr))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), string.Format("Failed to open stderr log '{0}'.", stderrPath));
                }

                IntPtr attrSize = IntPtr.Zero;
                InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref attrSize);
                attrList = Marshal.AllocHGlobal(attrSize);
                if (!InitializeProcThreadAttributeList(attrList, 1, 0, ref attrSize))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "InitializeProcThreadAttributeList failed.");
                }
                attrListInitialized = true;

                IntPtr[] inheritableHandles = new IntPtr[] { hIn, hOut, hErr };
                handlesPin = GCHandle.Alloc(inheritableHandles, GCHandleType.Pinned);
                if (!UpdateProcThreadAttribute(
                    attrList,
                    0,
                    PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                    handlesPin.AddrOfPinnedObject(),
                    new IntPtr(inheritableHandles.Length * IntPtr.Size),
                    IntPtr.Zero,
                    IntPtr.Zero))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), "UpdateProcThreadAttribute failed.");
                }

                STARTUPINFOEX siEx = new STARTUPINFOEX();
                siEx.StartupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFOEX));
                siEx.StartupInfo.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
                siEx.StartupInfo.wShowWindow = SW_HIDE;
                siEx.StartupInfo.hStdInput = hIn;
                siEx.StartupInfo.hStdOutput = hOut;
                siEx.StartupInfo.hStdError = hErr;
                siEx.lpAttributeList = attrList;

                char[] envChars = environmentBlock.ToCharArray();
                envPtr = Marshal.AllocHGlobal(envChars.Length * 2);
                Marshal.Copy(envChars, 0, envPtr, envChars.Length);

                StringBuilder cmdBuilder = new StringBuilder(commandLine);
                uint flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT;

                if (!CreateProcessW(
                    applicationPath,
                    cmdBuilder,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    true,
                    flags,
                    envPtr,
                    workingDirectory,
                    ref siEx,
                    out pi))
                {
                    throw new Win32Exception(Marshal.GetLastWin32Error(), string.Format("CreateProcessW failed for '{0}'.", applicationPath));
                }

                long startTicks = 0;
                FILETIME creationTime;
                FILETIME exitTime;
                FILETIME kernelTime;
                FILETIME userTime;
                if (GetProcessTimes(pi.hProcess, out creationTime, out exitTime, out kernelTime, out userTime))
                {
                    long ft = (((long)creationTime.dwHighDateTime) << 32) | creationTime.dwLowDateTime;
                    startTicks = DateTime.FromFileTimeUtc(ft).Ticks;
                }

                LaunchResult result = new LaunchResult();
                result.ProcessId = pi.dwProcessId;
                result.StartTimeUtcTicks = startTicks;
                return result;
            }
            finally
            {
                SafeCloseHandle(pi.hThread);
                SafeCloseHandle(pi.hProcess);
                if (handlesPin.IsAllocated)
                {
                    handlesPin.Free();
                }
                if (attrListInitialized)
                {
                    DeleteProcThreadAttributeList(attrList);
                }
                if (attrList != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(attrList);
                }
                if (envPtr != IntPtr.Zero)
                {
                    Marshal.FreeHGlobal(envPtr);
                }
                SafeCloseHandle(hIn);
                SafeCloseHandle(hOut);
                SafeCloseHandle(hErr);
            }
        }
    }
}
'@

if (-not ('FrameForgeFal.DetachedProcessLauncher' -as [type])) {
    Add-Type -TypeDefinition $DetachedLauncherSource -Language CSharp
}

function Quote-Win32Arg {
    param([string]$Arg)
    if ($null -eq $Arg -or $Arg.Length -eq 0) {
        return '""'
    }
    if ($Arg -notmatch '[\s"]') {
        return $Arg
    }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    for ($i = 0; $i -lt $Arg.Length; $i++) {
        $ch = $Arg[$i]
        if ($ch -eq '\') {
            $backslashes++
        } elseif ($ch -eq '"') {
            [void]$sb.Append('\', ($backslashes * 2) + 1)
            [void]$sb.Append('"')
            $backslashes = 0
        } else {
            if ($backslashes -gt 0) {
                [void]$sb.Append('\', $backslashes)
                $backslashes = 0
            }
            [void]$sb.Append($ch)
        }
    }
    if ($backslashes -gt 0) {
        [void]$sb.Append('\', ($backslashes * 2))
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function New-ChildEnvironmentBlock {
    param([hashtable]$Overrides = @{})
    $merged = New-Object 'System.Collections.Generic.SortedDictionary[string,string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $current = [System.Environment]::GetEnvironmentVariables('Process')
    foreach ($key in $current.Keys) {
        $name = [string]$key
        $merged[$name] = [string]$current[$key]
    }
    foreach ($blocked in @(
        'DATABASE_URL',
        'FRAMEFORGE_TEST_DATABASE_URL',
        'AVATAR_DATA_DIR',
        'FAL_KEY',
        'FAL_KEY_ID',
        'FAL_KEY_SECRET',
        'FAL_FORCE_AUTH_BY_USER',
        'RAZORPAY_KEY_ID',
        'RAZORPAY_KEY_SECRET',
        'RAZORPAY_WEBHOOK_SECRET',
        'AVATAR_S3_BUCKET',
        'USER_EMAIL',
        'USER_EMAIL_PASSWORD'
    )) {
        [void]$merged.Remove($blocked)
    }
    foreach ($key in $Overrides.Keys) {
        $val = $Overrides[$key]
        if ($null -eq $val) {
            [void]$merged.Remove([string]$key)
        } else {
            $merged[[string]$key] = [string]$val
        }
    }
    $sb = New-Object System.Text.StringBuilder
    foreach ($entry in $merged.GetEnumerator()) {
        [void]$sb.Append($entry.Key)
        [void]$sb.Append('=')
        [void]$sb.Append($entry.Value)
        [void]$sb.Append([char]0)
    }
    [void]$sb.Append([char]0)
    return $sb.ToString()
}

function Start-DetachedServerProcess {
    param(
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory,
        [hashtable]$EnvironmentOverrides,
        [string]$StdoutLog,
        [string]$StderrLog
    )
    $quotedArgs = @($FilePath) + $ArgumentList | ForEach-Object { Quote-Win32Arg $_ }
    $cmdLine = $quotedArgs -join ' '
    $envBlock = New-ChildEnvironmentBlock -Overrides $EnvironmentOverrides
    $launched = [FrameForgeFal.DetachedProcessLauncher]::StartDetached(
        $FilePath,
        $cmdLine,
        $WorkingDirectory,
        $envBlock,
        $StdoutLog,
        $StderrLog
    )
    return [PSCustomObject]@{
        Id         = [int]$launched.ProcessId
        StartTicks = [int64]$launched.StartTimeUtcTicks
    }
}

function Test-TrackedProcessAlive {
    param(
        [int]$ProcessId,
        [int64]$ExpectedStartTicks,
        [string[]]$ExpectedProcessNames = @()
    )
    if ($ProcessId -le 0 -or $ExpectedStartTicks -le 0) {
        return $false
    }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if (-not $proc) {
        return $false
    }
    try {
        if ($proc.HasExited) {
            return $false
        }
        $actualTicks = [int64]$proc.StartTime.ToUniversalTime().Ticks
        if ([Math]::Abs($actualTicks - $ExpectedStartTicks) -gt 20000000) {
            return $false
        }
        if ($ExpectedProcessNames.Count -gt 0) {
            $nameMatch = $false
            foreach ($expected in $ExpectedProcessNames) {
                if ($proc.ProcessName -like "$expected*") {
                    $nameMatch = $true
                    break
                }
            }
            if (-not $nameMatch) {
                return $false
            }
        }
    } catch {
        return $false
    }
    return $true
}

function Test-PidOwnedByTracked {
    param(
        [int]$CandidatePid,
        [int]$TrackedPid,
        [int64]$TrackedStartTicks,
        [int]$ListenerPid = 0,
        [int64]$ListenerStartTicks = 0
    )
    if ($ListenerPid -gt 0 -and $CandidatePid -eq $ListenerPid -and (Test-TrackedProcessAlive -ProcessId $ListenerPid -ExpectedStartTicks $ListenerStartTicks)) {
        return $true
    }
    if (-not (Test-TrackedProcessAlive -ProcessId $TrackedPid -ExpectedStartTicks $TrackedStartTicks)) {
        return $false
    }
    if ($CandidatePid -eq $TrackedPid) {
        return $true
    }
    $cursor = $CandidatePid
    for ($depth = 0; $depth -lt 5 -and $cursor -gt 0; $depth++) {
        $cim = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $cursor" -ErrorAction SilentlyContinue
        if (-not $cim -or $null -eq $cim.ParentProcessId) {
            break
        }
        $parent = [int]$cim.ParentProcessId
        if ($parent -eq $TrackedPid) {
            return $true
        }
        if ($parent -eq $cursor) {
            break
        }
        $cursor = $parent
    }
    return $false
}

function Get-JsonProp {
    param($Obj, [string]$Name)
    if ($null -ne $Obj -and $Obj.PSObject -and $Obj.PSObject.Properties[$Name]) {
        return $Obj.$Name
    }
    return $null
}

function Read-LauncherState {
    if (-not (Test-Path $StateFile)) {
        return $null
    }
    try {
        return (Get-Content -Path $StateFile -Raw | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Save-LauncherState {
    param([hashtable]$State)
    New-Item -ItemType Directory -Force -Path $AppDataRoot | Out-Null
    $State | ConvertTo-Json -Depth 4 | Set-Content -Path $StateFile -Encoding UTF8
}

function Remove-LauncherState {
    if (Test-Path $StateFile) {
        Remove-Item -Path $StateFile -Force -ErrorAction SilentlyContinue
    }
}

function Stop-TrackedProcessTree {
    param(
        [int]$ProcessId,
        [int64]$ExpectedStartTicks,
        [string]$Label,
        [string[]]$ExpectedProcessNames = @()
    )
    if (-not (Test-TrackedProcessAlive -ProcessId $ProcessId -ExpectedStartTicks $ExpectedStartTicks -ExpectedProcessNames $ExpectedProcessNames)) {
        return $true
    }
    Write-SafeInfo "Stopping launcher-managed $Label (PID $ProcessId)..."
    Invoke-NativeCaptured -Command { & taskkill.exe /PID $ProcessId /T /F } | Out-Null
    for ($i = 0; $i -lt 20; $i++) {
        if (-not (Test-TrackedProcessAlive -ProcessId $ProcessId -ExpectedStartTicks $ExpectedStartTicks -ExpectedProcessNames $ExpectedProcessNames)) {
            return $true
        }
        Start-Sleep -Milliseconds 250
    }
    Write-SafeError "Timed out waiting for $Label (PID $ProcessId) to exit."
    return $false
}

function Stop-TrackedStateProcesses {
    param($State)
    if (-not $State) {
        return $true
    }
    $ok = $true
    foreach ($entry in @(
        @{ Pid = (Get-JsonProp $State 'longWorkerPid');       Ticks = (Get-JsonProp $State 'longWorkerStartTicks');       Label = 'long-video worker';      Names = @('python') },
        @{ Pid = (Get-JsonProp $State 'frontendListenerPid'); Ticks = (Get-JsonProp $State 'frontendListenerStartTicks'); Label = 'Vite frontend listener'; Names = @('node') },
        @{ Pid = (Get-JsonProp $State 'frontendPid');         Ticks = (Get-JsonProp $State 'frontendStartTicks');         Label = 'Vite frontend';          Names = @('node') },
        @{ Pid = (Get-JsonProp $State 'backendListenerPid');  Ticks = (Get-JsonProp $State 'backendListenerStartTicks');  Label = 'FastAPI listener';       Names = @('python') },
        @{ Pid = (Get-JsonProp $State 'backendPid');          Ticks = (Get-JsonProp $State 'backendStartTicks');          Label = 'FastAPI backend';        Names = @('python', 'uv') }
    )) {
        if ($entry.Pid) {
            $stopped = Stop-TrackedProcessTree -ProcessId ([int]$entry.Pid) -ExpectedStartTicks ([int64]$entry.Ticks) -Label $entry.Label -ExpectedProcessNames $entry.Names
            if (-not $stopped) {
                $ok = $false
            }
        }
    }
    return $ok
}

function Invoke-HttpGetJson {
    param([string]$Url)
    try {
        $res = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        $parsed = $null
        if ($res.Content) {
            try { $parsed = $res.Content | ConvertFrom-Json } catch {}
        }
        return [PSCustomObject]@{ Ok = ($res.StatusCode -eq 200); StatusCode = [int]$res.StatusCode; Body = $parsed }
    } catch {
        $code = 0
        if ($_.Exception.Response) {
            $code = [int]$_.Exception.Response.StatusCode
        }
        return [PSCustomObject]@{ Ok = $false; StatusCode = $code; Body = $null }
    }
}

function Test-FrontendReachable {
    try {
        $res = Invoke-WebRequest -Uri "${FrontendUrl}/" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        return ($res.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Format-ConflictSummary {
    param([array]$Listeners, [int]$Port)
    $lines = @("Port $Port is already occupied by an unrelated process (will NOT be terminated):")
    foreach ($l in $Listeners) {
        $lines += "  - PID $($l.ProcessId) ($($l.ProcessName)) on $($l.LocalAddress):$($l.LocalPort) | Cmd: $($l.CommandLine)"
    }
    return ($lines -join [Environment]::NewLine)
}

function Resolve-StateLogPath {
    param($State, [string]$PropName, [string]$FileName)
    $explicit = Get-JsonProp $State $PropName
    if (-not [string]::IsNullOrWhiteSpace($explicit)) {
        return [string]$explicit
    }
    $dir = [string](Get-JsonProp $State 'logDir')
    if (-not [string]::IsNullOrWhiteSpace($dir)) {
        return (Join-Path $dir $FileName)
    }
    return ''
}

function Test-FalConfigBody {
    param(
        $Body,
        [bool]$RequireCloneOptions = $false
    )
    if ($null -eq $Body) {
        return $false
    }
    if ((Get-JsonProp $Body 'provider') -ne 'fal') {
        return $false
    }
    if ((Get-JsonProp $Body 'payments') -ne 'mock') {
        return $false
    }
    if (-not $RequireCloneOptions) {
        return $true
    }
    $voiceOpts = Get-JsonProp $Body 'voice_options'
    $cloneOpts = Get-JsonProp $voiceOpts 'clone'
    return ($null -ne $cloneOpts)
}

function Get-TrackedSessionHealth {
    param($State)

    $beListeners = @(Get-PortListeners -Port $BackendPort)
    $feListeners = @(Get-PortListeners -Port $FrontendPort)

    $bePid = if ($State) { [int](Get-JsonProp $State 'backendPid') } else { 0 }
    $beTicks = if ($State) { [int64](Get-JsonProp $State 'backendStartTicks') } else { [int64]0 }
    $beLPid = if ($State) { [int](Get-JsonProp $State 'backendListenerPid') } else { 0 }
    $beLTicks = if ($State) { [int64](Get-JsonProp $State 'backendListenerStartTicks') } else { [int64]0 }

    $fePid = if ($State) { [int](Get-JsonProp $State 'frontendPid') } else { 0 }
    $feTicks = if ($State) { [int64](Get-JsonProp $State 'frontendStartTicks') } else { [int64]0 }
    $feLPid = if ($State) { [int](Get-JsonProp $State 'frontendListenerPid') } else { 0 }
    $feLTicks = if ($State) { [int64](Get-JsonProp $State 'frontendListenerStartTicks') } else { [int64]0 }

    $beRootAlive = ($null -ne $State) -and (Test-TrackedProcessAlive -ProcessId $bePid -ExpectedStartTicks $beTicks -ExpectedProcessNames @('python', 'uv'))
    $beListenerAlive = if ($beLPid -gt 0) {
        Test-TrackedProcessAlive -ProcessId $beLPid -ExpectedStartTicks $beLTicks -ExpectedProcessNames @('python')
    } else {
        $beRootAlive
    }
    $ownedBe = @()
    $unrelatedBe = @()
    foreach ($l in $beListeners) {
        if ($State -and (Test-PidOwnedByTracked -CandidatePid $l.ProcessId -TrackedPid $bePid -TrackedStartTicks $beTicks -ListenerPid $beLPid -ListenerStartTicks $beLTicks)) {
            $ownedBe += $l
        } else {
            $unrelatedBe += $l
        }
    }

    $feRootAlive = ($null -ne $State) -and (Test-TrackedProcessAlive -ProcessId $fePid -ExpectedStartTicks $feTicks -ExpectedProcessNames @('node'))
    $feListenerAlive = if ($feLPid -gt 0) {
        Test-TrackedProcessAlive -ProcessId $feLPid -ExpectedStartTicks $feLTicks -ExpectedProcessNames @('node')
    } else {
        $feRootAlive
    }
    $ownedFe = @()
    $unrelatedFe = @()
    foreach ($l in $feListeners) {
        if ($State -and (Test-PidOwnedByTracked -CandidatePid $l.ProcessId -TrackedPid $fePid -TrackedStartTicks $feTicks -ListenerPid $feLPid -ListenerStartTicks $feLTicks)) {
            $ownedFe += $l
        } else {
            $unrelatedFe += $l
        }
    }

    $health = if ($beListeners.Count -gt 0) { Invoke-HttpGetJson -Url $HealthUrl } else { [PSCustomObject]@{ Ok = $false; StatusCode = 0; Body = $null } }
    $feUp = if ($feListeners.Count -gt 0) { Test-FrontendReachable } else { $false }
    $cfg = if ($feUp -and $beListeners.Count -gt 0) { Invoke-HttpGetJson -Url $ProxyConfigUrl } else { [PSCustomObject]@{ Ok = $false; StatusCode = 0; Body = $null } }
    $authProbe = if ($feUp -and $beListeners.Count -gt 0) { Invoke-HttpGetJson -Url $ProxyAuthProbeUrl } else { [PSCustomObject]@{ Ok = $false; StatusCode = 0; Body = $null } }

    $beListening = ($ownedBe.Count -gt 0)
    $feListening = ($ownedFe.Count -gt 0)
    $issues = New-Object System.Collections.Generic.List[string]
    $beFailed = $false
    $feFailed = $false

    $lwPid = if ($State) { [int](Get-JsonProp $State 'longWorkerPid') } else { 0 }
    $lwTicks = if ($State) { [int64](Get-JsonProp $State 'longWorkerStartTicks') } else { [int64]0 }
    $lwAlive = ($lwPid -gt 0) -and (Test-TrackedProcessAlive -ProcessId $lwPid -ExpectedStartTicks $lwTicks -ExpectedProcessNames @('python'))
    $lwFailed = ($null -ne $State) -and -not $lwAlive

    if ($State) {
        if ($lwFailed) {
            $issues.Add("Long-video worker (PID $lwPid) is not running; long videos would wait forever.")
        }
        if (-not $beRootAlive) {
            $issues.Add("Backend process (PID $bePid) has exited.")
            $beFailed = $true
        } elseif ($beLPid -gt 0 -and -not $beListenerAlive) {
            $issues.Add("Backend listener process (PID $beLPid) has exited.")
            $beFailed = $true
        } elseif (-not $beListening) {
            $issues.Add("Backend process (PID $bePid) has no active launcher-owned listener on ${BackendHost}:${BackendPort}.")
            $beFailed = $true
        } elseif (-not ($health.Ok -and (Get-JsonProp $health.Body 'status') -eq 'ok')) {
            $issues.Add("Backend health check failed on $HealthUrl (HTTP $($health.StatusCode)).")
            $beFailed = $true
        }

        if (-not $feRootAlive) {
            $issues.Add("Frontend process (PID $fePid) has exited.")
            $feFailed = $true
        } elseif ($feLPid -gt 0 -and -not $feListenerAlive) {
            $issues.Add("Frontend listener process (PID $feLPid) has exited.")
            $feFailed = $true
        } elseif (-not $feListening) {
            $issues.Add("Frontend process (PID $fePid) has no active launcher-owned listener on ${FrontendHost}:${FrontendPort}.")
            $feFailed = $true
        } elseif (-not $feUp) {
            $issues.Add("Frontend root URL $FrontendUrl is unreachable.")
            $feFailed = $true
        } elseif (-not ($cfg.Ok -and (Test-FalConfigBody $cfg.Body))) {
            $issues.Add("Frontend API proxy check failed on $ProxyConfigUrl (HTTP $($cfg.StatusCode); expected provider=fal, payments=mock, cloning enabled).")
            $feFailed = $true
            $beFailed = $true
        } elseif ($authProbe.StatusCode -ne 401) {
            $issues.Add("Frontend auth proxy probe on $ProxyAuthProbeUrl returned HTTP $($authProbe.StatusCode); expected 401.")
            $feFailed = $true
            $beFailed = $true
        }
    }

    return [PSCustomObject]@{
        IsHealthy             = ($null -ne $State -and -not $beFailed -and -not $feFailed -and $issues.Count -eq 0)
        BackendAlive          = ($beRootAlive -and $beListenerAlive)
        BackendListening      = $beListening
        FrontendAlive         = ($feRootAlive -and $feListenerAlive)
        FrontendListening     = $feListening
        BackendListeners      = $beListeners
        FrontendListeners     = $feListeners
        UnrelatedBackend      = $unrelatedBe
        UnrelatedFrontend     = $unrelatedFe
        Health                = $health
        FrontendReachable     = $feUp
        ProxyConfig           = $cfg
        Issues                = @($issues)
        BackendFailed         = $beFailed
        FrontendFailed        = $feFailed
        LongWorkerPid         = $lwPid
        LongWorkerAlive       = $lwAlive
        LongWorkerFailed      = $lwFailed
        LongWorkerErrLog      = if ($State) { Resolve-StateLogPath -State $State -PropName 'longWorkerErrLog' -FileName 'long-worker.err.log' } else { '' }
        BackendErrLog         = if ($State) { Resolve-StateLogPath -State $State -PropName 'backendErrLog' -FileName 'backend.err.log' } else { '' }
        BackendOutLog         = if ($State) { Resolve-StateLogPath -State $State -PropName 'backendOutLog' -FileName 'backend.out.log' } else { '' }
        FrontendErrLog        = if ($State) { Resolve-StateLogPath -State $State -PropName 'frontendErrLog' -FileName 'frontend.err.log' } else { '' }
        FrontendOutLog        = if ($State) { Resolve-StateLogPath -State $State -PropName 'frontendOutLog' -FileName 'frontend.out.log' } else { '' }
    }
}

function Write-TrackedFailureDetails {
    param($Report, $State)
    foreach ($issue in $Report.Issues) {
        Write-SafeError "  - $issue"
    }
    if ($Report.BackendFailed -and $Report.BackendErrLog) {
        Write-SafeError "  Backend stderr log : $($Report.BackendErrLog)"
        if ((Test-Path $Report.BackendErrLog) -and ((Get-Item $Report.BackendErrLog).Length -gt 0)) {
            Show-MaskedLogTail -Path $Report.BackendErrLog -Lines 15
        }
    }
    if ($Report.LongWorkerFailed -and $Report.LongWorkerErrLog) {
        Write-SafeError "  Long-video worker log: $($Report.LongWorkerErrLog)"
        if ((Test-Path $Report.LongWorkerErrLog) -and ((Get-Item $Report.LongWorkerErrLog).Length -gt 0)) {
            Show-MaskedLogTail -Path $Report.LongWorkerErrLog -Lines 15
        }
    }
    if ($Report.FrontendFailed -and $Report.FrontendErrLog) {
        Write-SafeError "  Frontend stderr log: $($Report.FrontendErrLog)"
        if ((Test-Path $Report.FrontendErrLog) -and ((Get-Item $Report.FrontendErrLog).Length -gt 0)) {
            Show-MaskedLogTail -Path $Report.FrontendErrLog -Lines 15
        }
    }
}

function Invoke-StatusAction {
    $state = Read-LauncherState
    $report = Get-TrackedSessionHealth -State $state
    if (-not $state) {
        Write-SafeInfo 'OpenMontage YouTube launcher state: no tracked dev-local-fal servers.'
    } else {
        Write-SafeInfo "OpenMontage YouTube launcher state: backend PID $($state.backendPid) alive=$($report.BackendAlive) listening=$($report.BackendListening), frontend PID $($state.frontendPid) alive=$($report.FrontendAlive) listening=$($report.FrontendListening)"
        Write-SafeInfo "Long-video worker: PID $($report.LongWorkerPid) alive=$($report.LongWorkerAlive)"
        Write-SafeInfo "Logs directory: $($state.logDir)"
    }
    Write-SafeInfo "Backend  ($BackendUrl): healthz_http=$($report.Health.StatusCode), listeners=$($report.BackendListeners.Count)"
    Write-SafeInfo "Frontend ($FrontendUrl): reachable=$($report.FrontendReachable), listeners=$($report.FrontendListeners.Count)"

    if ($report.UnrelatedBackend.Count -gt 0) {
        Write-SafeError (Format-ConflictSummary -Listeners $report.UnrelatedBackend -Port $BackendPort)
    }
    if ($report.UnrelatedFrontend.Count -gt 0) {
        Write-SafeError (Format-ConflictSummary -Listeners $report.UnrelatedFrontend -Port $FrontendPort)
    }
    if ($state) {
        if ($report.IsHealthy) {
            Write-SafeInfo "API Proxy ($ProxyConfigUrl): HTTP 200 (provider=fal, payments=mock)"
            return
        }
        Write-SafeError 'Tracked OpenMontage YouTube dev session is NOT healthy:'
        Write-TrackedFailureDetails -Report $report -State $state
        exit 1
    }
}

function Invoke-StopAction {
    $state = Read-LauncherState
    if (-not $state) {
        Write-SafeInfo 'No launcher-managed FrameForge YouTube dev processes are recorded as running.'
        return
    }
    $stoppedOk = Stop-TrackedStateProcesses -State $state
    if ($stoppedOk) {
        Remove-LauncherState
        Write-SafeInfo 'Stopped launcher-managed FrameForge YouTube backend, frontend and long-video worker cleanly.'
    } else {
        Write-SafeError 'One or more launcher-managed Fal.ai processes did not exit cleanly.'
        exit 1
    }
}

function Invoke-StartAction {
    $falConfig = Assert-FalLaunchConfiguration -EnableFalVoice:$EnableFalVoice
    $testDbUrl = Resolve-TestDatabaseUrl

    foreach ($req in @(
        @{ Path = $PythonExe; Desc = 'Backend virtualenv Python' },
        @{ Path = $ViteBin; Desc = 'Frontend Vite CLI (run npm install in frontend if missing)' }
    )) {
        if (-not (Test-Path $req.Path)) {
            throw "$($req.Desc) not found at '$($req.Path)'."
        }
    }
    if (-not (Test-Path -LiteralPath $OpenMontageRepoDir -PathType Container)) {
        throw "OpenMontage repository not found at '$OpenMontageRepoDir'. The YouTube real-generation launcher requires the local OpenMontage checkout."
    }
    $claudeCmd = Get-Command claude -ErrorAction SilentlyContinue
    if (-not $claudeCmd) {
        throw "Claude Code CLI was not found on PATH. Sign in and ensure 'claude' is available before starting real YouTube generation."
    }

    $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
    if (-not $nodeCmd) {
        throw "'node' executable was not found on PATH."
    }
    $nodeExe = $nodeCmd.Source

    $ffmpegDir = Resolve-FfmpegDir -Preferred $FfmpegDir
    $renderEnv = Get-YoutubeRenderEnvironment -FfmpegDir $ffmpegDir -OpenMontageDir $OpenMontageRepoDir
    # HyperFrames must already be in the npx cache, because the backend runs npm offline.
    $prevOffline = $env:npm_config_offline
    $env:npm_config_offline = 'true'
    try {
        $hf = Invoke-NativeCaptured { npx --offline hyperframes --version }
    } finally {
        $env:npm_config_offline = $prevOffline
    }
    if ($hf.ExitCode -ne 0) {
        throw "HyperFrames is not in the local npx cache. Run 'npx --yes hyperframes --version' once while online, then start again."
    }
    $hyperframesVersion = @($hf.Lines | Where-Object { $_ -match '^\d+\.\d+' } | Select-Object -Last 1)
    Write-SafeInfo "  FFmpeg: $ffmpegDir | HyperFrames: $($hyperframesVersion -join '') (offline npx cache)"

    if (-not [string]::IsNullOrWhiteSpace($env:API_TARGET) -and $env:API_TARGET.TrimEnd('/') -ne $BackendUrl) {
        throw "Conflicting API_TARGET environment variable is set ('$($env:API_TARGET)'). Expected unset or '$BackendUrl'."
    }

    Write-SafeInfo "Running PostgreSQL preflight against local 'frameforge_test'..."
    Invoke-DatabasePreflight -DbUrl $testDbUrl

    if ($ValidateOnly) {
        $falStatus = if ($falConfig.FalEnabled) { 'fal_voice=enabled' } else { 'fal_voice=disabled' }
        Write-SafeInfo "YOUTUBE_LAUNCHER_PREFLIGHT_OK: yt_worker_mode=openmontage, claude=cli, renderer=hyperframes, $falStatus, payments=mock, db=frameforge_test, ffmpeg=$ffmpegDir, npm=offline"
        return
    }

    $state = Read-LauncherState
    $report = Get-TrackedSessionHealth -State $state
    if ($report.UnrelatedBackend.Count -gt 0 -or $report.UnrelatedFrontend.Count -gt 0) {
        if ($report.UnrelatedBackend.Count -gt 0) {
            Write-SafeError (Format-ConflictSummary -Listeners $report.UnrelatedBackend -Port $BackendPort)
        }
        if ($report.UnrelatedFrontend.Count -gt 0) {
            Write-SafeError (Format-ConflictSummary -Listeners $report.UnrelatedFrontend -Port $FrontendPort)
        }
        Write-SafeError 'Aborting startup because required local port(s) are occupied (stop dev-local.ps1 first if running mock mode).'
        exit 1
    }

    if ($state) {
        $stateHasRealYoutubeConfig = (
            (Get-JsonProp $state 'youtubeWorkerMode') -eq 'openmontage' -and
            (Get-JsonProp $state 'claudeMode') -eq 'cli' -and
            (Get-JsonProp $state 'renderRuntime') -eq 'hyperframes' -and
            [bool](Get-JsonProp $state 'falVoiceEnabled') -eq [bool]$EnableFalVoice
        )
        if ($report.IsHealthy -and $stateHasRealYoutubeConfig) {
            Write-SafeInfo 'FrameForge OpenMontage YouTube servers are already running with the required real-generation configuration:'
            Write-SafeInfo "  Frontend: $FrontendUrl (PID $($state.frontendPid))"
            Write-SafeInfo "  Backend:  $BackendUrl (PID $($state.backendPid), /healthz -> 200 OK)"
            Write-SafeInfo "  Logs:     $($state.logDir)"
            exit 0
        }
        if ($report.IsHealthy -and -not $stateHasRealYoutubeConfig) {
            Write-SafeInfo 'Tracked Fal launcher instance predates OpenMontage YouTube mode; restarting only this launcher-owned instance.'
        } else {
            Write-SafeInfo 'Cleaning up stale launcher state before fresh startup...'
        }
        if (-not (Stop-TrackedStateProcesses -State $state)) {
            throw 'Failed to stop surviving processes from previous Fal launcher session.'
        }
        Remove-LauncherState
        Start-Sleep -Milliseconds 300
    }

    $runLogDir = if (-not [string]::IsNullOrWhiteSpace($LogDir)) {
        $LogDir
    } else {
        Join-Path $AppDataRoot ('logs\dev-local-fal-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
    New-Item -ItemType Directory -Force -Path $runLogDir | Out-Null

    $beOutLog = Join-Path $runLogDir 'backend.out.log'
    $beErrLog = Join-Path $runLogDir 'backend.err.log'
    $feOutLog = Join-Path $runLogDir 'frontend.out.log'
    $feErrLog = Join-Path $runLogDir 'frontend.err.log'
    $lwOutLog = Join-Path $runLogDir 'long-worker.out.log'
    $lwErrLog = Join-Path $runLogDir 'long-worker.err.log'

    $beProc = $null
    $feProc = $null
    $lwProc = $null
    $beListenerPid = 0
    $beListenerTicks = [int64]0
    $feListenerPid = 0
    $feListenerTicks = [int64]0

    try {
        $backendEnv = $renderEnv.Clone()
        $backendEnv += @{
            DATABASE_URL              = $testDbUrl
            AVATAR_PROVIDER           = $falConfig.AVATAR_PROVIDER
            AVATAR_CLONING_ENABLED    = $falConfig.AVATAR_CLONING_ENABLED
            AVATAR_PAYMENTS           = $falConfig.AVATAR_PAYMENTS
            AVATAR_ENV                = $falConfig.AVATAR_ENV
            AVATAR_APP_URL            = $FrontendUrl
            AVATAR_ALLOWED_ORIGINS    = "http://localhost:${FrontendPort},${FrontendUrl}"
            FAL_KEY                   = $falConfig.FAL_KEY
            YT_LONG_VIDEO_ENABLED     = 'true'
        }

        $falStatus = if ($falConfig.FalEnabled) { 'Fal voice/avatar features enabled' } else { 'Fal voice/avatar features disabled (no FAL_KEY); YouTube output will be silent' }
        Write-SafeInfo "Starting FastAPI backend in OpenMontage YouTube mode on $BackendUrl..."
        Write-SafeInfo "  YouTube worker: openmontage | Claude: CLI | Renderer: HyperFrames"
        Write-SafeInfo "  $falStatus"
        $beProc = Start-DetachedServerProcess `
            -FilePath $PythonExe `
            -ArgumentList @('-m', 'uvicorn', 'app.main:create_app', '--factory', '--host', $BackendHost, '--port', "$BackendPort") `
            -WorkingDirectory $BackendDir `
            -EnvironmentOverrides $backendEnv `
            -StdoutLog $beOutLog `
            -StderrLog $beErrLog

        $beHealthy = $false
        $beDeadline = (Get-Date).AddSeconds($BackendTimeoutSeconds)
        while ((Get-Date) -lt $beDeadline) {
            if (-not (Test-TrackedProcessAlive -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -ExpectedProcessNames @('python', 'uv'))) {
                Start-Sleep -Milliseconds 150
                Write-SafeError "FastAPI backend (PID $($beProc.Id)) exited prematurely. Frontend was NOT started."
                Show-MaskedLogTail -Path $beErrLog
                exit 1
            }
            $h = Invoke-HttpGetJson -Url $HealthUrl
            if ($h.Ok -and (Get-JsonProp $h.Body 'status') -eq 'ok') {
                $beHealthy = $true
                break
            }
            Start-Sleep -Milliseconds 500
        }
        if (-not $beHealthy) {
            Write-SafeError "Backend did not return HTTP 200 on $HealthUrl within ${BackendTimeoutSeconds}s."
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'unhealthy FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            Show-MaskedLogTail -Path $beErrLog
            exit 1
        }

        $beOwnedListeners = @((Get-PortListeners -Port $BackendPort) | Where-Object {
            Test-PidOwnedByTracked -CandidatePid $_.ProcessId -TrackedPid $beProc.Id -TrackedStartTicks $beProc.StartTicks
        })
        if ($beOwnedListeners.Count -eq 0) {
            Write-SafeError "Backend answered health check, but no launcher-owned listener was found on ${BackendHost}:${BackendPort}."
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            exit 1
        }
        $beListenerPid = [int]$beOwnedListeners[0].ProcessId
        $beListenerTicks = Get-ProcessStartTicksById -ProcessId $beListenerPid

        $beCfg = Invoke-HttpGetJson -Url "${BackendUrl}/api/v1/config"
        if (-not $beCfg.Ok -or -not (Test-FalConfigBody $beCfg.Body -RequireCloneOptions:$falConfig.FalEnabled)) {
            Write-SafeError 'Refusing startup: backend did not confirm provider=fal and payments=mock (plus clone options when FAL_KEY is configured).'
            Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            exit 1
        }
        Write-SafeInfo "Backend healthy (HTTP 200 on $HealthUrl, yt_worker_mode=openmontage, renderer=hyperframes, payments=mock)."

        Write-SafeInfo "Starting Vite frontend on $FrontendUrl..."
        $feProc = Start-DetachedServerProcess `
            -FilePath $nodeExe `
            -ArgumentList @($ViteBin, '--host', $FrontendHost, '--port', "$FrontendPort", '--strictPort') `
            -WorkingDirectory $FrontendDir `
            -EnvironmentOverrides @{ AVATAR_ENV = 'development' } `
            -StdoutLog $feOutLog `
            -StderrLog $feErrLog

        $feHealthy = $false
        $feDeadline = (Get-Date).AddSeconds($FrontendTimeoutSeconds)
        while ((Get-Date) -lt $feDeadline) {
            if (-not (Test-TrackedProcessAlive -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -ExpectedProcessNames @('node'))) {
                Start-Sleep -Milliseconds 150
                Write-SafeError "Vite frontend (PID $($feProc.Id)) exited prematurely."
                Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
                Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
                Show-MaskedLogTail -Path $feErrLog
                exit 1
            }
            if (Test-FrontendReachable) {
                $feHealthy = $true
                break
            }
            Start-Sleep -Milliseconds 500
        }
        if (-not $feHealthy) {
            Write-SafeError "Frontend did not become reachable at $FrontendUrl within ${FrontendTimeoutSeconds}s."
            Stop-TrackedProcessTree -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -Label 'Vite frontend' -ExpectedProcessNames @('node') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            exit 1
        }

        $feOwnedListeners = @((Get-PortListeners -Port $FrontendPort) | Where-Object {
            Test-PidOwnedByTracked -CandidatePid $_.ProcessId -TrackedPid $feProc.Id -TrackedStartTicks $feProc.StartTicks
        })
        if ($feOwnedListeners.Count -eq 0) {
            Write-SafeError "Frontend answered HTTP check, but no launcher-owned listener was found on ${FrontendHost}:${FrontendPort}."
            Stop-TrackedProcessTree -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -Label 'Vite frontend' -ExpectedProcessNames @('node') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            exit 1
        }
        $feListenerPid = [int]$feOwnedListeners[0].ProcessId
        $feListenerTicks = Get-ProcessStartTicksById -ProcessId $feListenerPid

        # Same settings as the backend, plus the backend's data folder (where it serves videos
        # from). Voice engine 'fal' is silent when FAL_KEY is blank; the default, Mithi, exists only
        # in the worker's Docker image.
        $workerEnv = $backendEnv.Clone()
        $workerEnv['AVATAR_DATA_DIR'] = Join-Path $BackendDir 'data'
        $workerEnv['YT_VOICE_ENGINE'] = 'fal'
        Write-SafeInfo 'Starting the long-video worker (writes 2 parts at once, renders one at a time)...'
        $lwProc = Start-DetachedServerProcess `
            -FilePath $PythonExe `
            -ArgumentList @('-m', 'openmontage_worker.worker', '--long-only', '--parallel', '2') `
            -WorkingDirectory $RepoRoot `
            -EnvironmentOverrides $workerEnv `
            -StdoutLog $lwOutLog `
            -StderrLog $lwErrLog

        Start-Sleep -Milliseconds 4000
        $candidateState = [PSCustomObject]@{
            backendPid                 = $beProc.Id
            backendStartTicks          = $beProc.StartTicks
            backendListenerPid         = $beListenerPid
            backendListenerStartTicks  = $beListenerTicks
            backendPort                = $BackendPort
            backendUrl                 = $BackendUrl
            backendErrLog              = $beErrLog
            backendOutLog              = $beOutLog
            frontendPid                = $feProc.Id
            frontendStartTicks         = $feProc.StartTicks
            frontendListenerPid        = $feListenerPid
            frontendListenerStartTicks = $feListenerTicks
            frontendPort               = $FrontendPort
            frontendUrl                = $FrontendUrl
            frontendErrLog             = $feErrLog
            frontendOutLog             = $feOutLog
            longWorkerPid              = $lwProc.Id
            longWorkerStartTicks       = $lwProc.StartTicks
            longWorkerErrLog           = $lwErrLog
            logDir                     = $runLogDir
            startedAt                  = (Get-Date).ToString('o')
        }
        $verifyReport = Get-TrackedSessionHealth -State $candidateState
        if (-not $verifyReport.IsHealthy) {
            Write-SafeError 'Post-start stability verification failed:'
            Write-TrackedFailureDetails -Report $verifyReport -State $candidateState
            Stop-TrackedStateProcesses -State $candidateState | Out-Null
            Remove-LauncherState
            exit 1
        }

        Save-LauncherState @{
            youtubeWorkerMode          = 'openmontage'
            claudeMode                 = 'cli'
            renderRuntime              = 'hyperframes'
            falVoiceEnabled            = [bool]$falConfig.FalEnabled
            backendPid                 = $beProc.Id
            backendStartTicks          = $beProc.StartTicks
            backendListenerPid         = $beListenerPid
            backendListenerStartTicks  = $beListenerTicks
            backendPort                = $BackendPort
            backendUrl                 = $BackendUrl
            backendErrLog              = $beErrLog
            backendOutLog              = $beOutLog
            frontendPid                = $feProc.Id
            frontendStartTicks         = $feProc.StartTicks
            frontendListenerPid        = $feListenerPid
            frontendListenerStartTicks = $feListenerTicks
            frontendPort               = $FrontendPort
            frontendUrl                = $FrontendUrl
            frontendErrLog             = $feErrLog
            frontendOutLog             = $feOutLog
            longWorkerPid              = $lwProc.Id
            longWorkerStartTicks       = $lwProc.StartTicks
            longWorkerErrLog           = $lwErrLog
            logDir                     = $runLogDir
            startedAt                  = $candidateState.startedAt
        }

        Write-SafeInfo ''
        Write-SafeInfo 'FrameForge local OpenMontage YouTube generation stack started successfully:'
        Write-SafeInfo "  Frontend URL : $FrontendUrl  (PID $($feProc.Id), listener PID $feListenerPid)"
        Write-SafeInfo "  Backend URL  : $BackendUrl   (PID $($beProc.Id), listener PID $beListenerPid, /healthz -> 200 OK)"
        Write-SafeInfo "  Long videos  : on, worker PID $($lwProc.Id)"
        Write-SafeInfo "  API Proxy    : $ProxyConfigUrl -> HTTP 200 (provider=fal, payments=mock)"
        Write-SafeInfo "  Database     : local PostgreSQL 'frameforge_test'"
        Write-SafeInfo "  Logs         : $runLogDir"
        Write-SafeInfo '  Check status : .\scripts\dev-local-fal.ps1 -Action status'
        Write-SafeInfo '  Clean stop   : .\scripts\dev-local-fal.ps1 -Action stop'

        if ($Foreground) {
            Write-SafeInfo 'Running in foreground mode (press Ctrl+C to stop both servers)...'
            try {
                while (
                    (Test-TrackedProcessAlive -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -ExpectedProcessNames @('python', 'uv')) -and
                    (Test-TrackedProcessAlive -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -ExpectedProcessNames @('node'))
                ) {
                    Start-Sleep -Seconds 1
                }
            } finally {
                Stop-TrackedStateProcesses -State $candidateState | Out-Null
                Remove-LauncherState
            }
        }
    } catch {
        if ($lwProc) {
            Stop-TrackedProcessTree -ProcessId $lwProc.Id -ExpectedStartTicks $lwProc.StartTicks -Label 'long-video worker' -ExpectedProcessNames @('python') | Out-Null
        }
        if ($feProc) {
            Stop-TrackedProcessTree -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -Label 'Vite frontend' -ExpectedProcessNames @('node') | Out-Null
        }
        if ($beListenerPid -gt 0) {
            Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
        }
        if ($beProc) {
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
        }
        throw
    }
}

try {
    switch ($Action) {
        'start'  { Invoke-StartAction }
        'stop'   { Invoke-StopAction }
        'status' { Invoke-StatusAction }
    }
} catch {
    Write-SafeError "ERROR: $($_.Exception.Message)"
    exit 1
}
