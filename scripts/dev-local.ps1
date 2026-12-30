<#
.SYNOPSIS
    Starts, checks, and stops the local Frameforge FastAPI backend and Vite frontend.

.DESCRIPTION
    Coordinates local Windows development startup safely:
    - Validates mock-only settings and local PostgreSQL database `frameforge_test`
      (never opens `backend/.env`, never touches development/production databases, never uses Docker).
    - Starts FastAPI on http://127.0.0.1:8000 and waits until GET /healthz returns HTTP 200.
    - Starts Vite on http://127.0.0.1:5173 only after the backend is healthy.
    - Tracks launcher-owned PIDs and start times in %LOCALAPPDATA%\frameforge\dev-local-state.json
      so repeated runs avoid duplicates and `-Action stop` never kills unrelated processes.
    - Detects port conflicts cleanly without killing unrelated processes.
#>
[CmdletBinding()]
param(
    [ValidateSet('start', 'stop', 'status')]
    [string]$Action = 'start',
    [switch]$PromptDatabaseCredential,
    [switch]$Foreground,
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

$BackendHost = '127.0.0.1'
$BackendPort = 8000
$BackendUrl = "http://${BackendHost}:${BackendPort}"
$HealthUrl = "${BackendUrl}/healthz"

$FrontendHost = '127.0.0.1'
$FrontendPort = 5173
$FrontendUrl = "http://${FrontendHost}:${FrontendPort}"
$ProxyConfigUrl = "${FrontendUrl}/api/v1/config"

$AppDataRoot = Join-Path $env:LOCALAPPDATA 'frameforge'
$StateFile = Join-Path $AppDataRoot 'dev-local-state.json'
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
    Write-Output (Protect-SecretText $Message)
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
    if (-not [string]::IsNullOrWhiteSpace($env:DATABASE_URL)) {
        Write-SafeInfo "Ignoring inherited DATABASE_URL; local launcher targets local 'frameforge_test' via DPAPI credential."
    }
    if (-not [string]::IsNullOrWhiteSpace($env:FRAMEFORGE_TEST_DATABASE_URL) -and -not $PromptDatabaseCredential) {
        return (Assert-TestDatabaseUrl $env:FRAMEFORGE_TEST_DATABASE_URL)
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
            throw "PostgreSQL preflight for 'frameforge_test' failed: $(Protect-SecretText $nameRes.Output)"
        }

        $dbCheckScript = "import os; from app.core.database import DatabaseNotReady, check_database, make_engine; e = make_engine(os.environ['DATABASE_URL']); check_database(e); e.dispose(); print('DB_PREFLIGHT_OK=frameforge_test')"
        $checkRes = Invoke-NativeCaptured -Command { & $PythonExe -c $dbCheckScript }
        if ($checkRes.ExitCode -ne 0) {
            $maskedErr = Protect-SecretText $checkRes.Output
            if ($maskedErr -match 'not up to date') {
                Write-SafeInfo "Local 'frameforge_test' schema is behind Alembic head; running 'alembic upgrade head'..."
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
            $parentId = if ($cim -and $null -ne $cim.ParentProcessId) { [int]$cim.ParentProcessId } else { 0 }
            $byPid[$procId] = [PSCustomObject]@{
                ProcessId      = $procId
                ParentProcessId = $parentId
                LocalAddress   = [string]$c.LocalAddress
                LocalPort      = $Port
                ProcessName    = $procName
                CommandLine    = $cmdLine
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

$DetachedLauncherSource = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;

namespace FrameForge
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

if (-not ('FrameForge.DetachedProcessLauncher' -as [type])) {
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
        'RAZORPAY_KEY_ID',
        'RAZORPAY_KEY_SECRET',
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
    $launched = [FrameForge.DetachedProcessLauncher]::StartDetached(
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

function Get-JsonProp {
    param($Obj, [string]$Name)
    if ($null -ne $Obj -and $Obj.PSObject -and $Obj.PSObject.Properties[$Name]) {
        return $Obj.$Name
    }
    return $null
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

function Clear-UnsafeProcessEnvironment {
    foreach ($varName in @(
        'DATABASE_URL',
        'FRAMEFORGE_TEST_DATABASE_URL',
        'AVATAR_DATA_DIR',
        'FAL_KEY',
        'RAZORPAY_KEY_ID',
        'RAZORPAY_KEY_SECRET',
        'AVATAR_S3_BUCKET',
        'USER_EMAIL',
        'USER_EMAIL_PASSWORD'
    )) {
        Remove-Item "Env:$varName" -ErrorAction SilentlyContinue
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

    $health = if ($beListeners.Count -gt 0) {
        Invoke-HttpGetJson -Url $HealthUrl
    } else {
        [PSCustomObject]@{ Ok = $false; StatusCode = 0; Body = $null }
    }
    $feUp = if ($feListeners.Count -gt 0) { Test-FrontendReachable } else { $false }
    $cfg = if ($feUp -and $beListeners.Count -gt 0) {
        Invoke-HttpGetJson -Url $ProxyConfigUrl
    } else {
        [PSCustomObject]@{ Ok = $false; StatusCode = 0; Body = $null }
    }

    $beListening = ($ownedBe.Count -gt 0)
    $feListening = ($ownedFe.Count -gt 0)
    $issues = New-Object System.Collections.Generic.List[string]
    $beFailed = $false
    $feFailed = $false

    if ($State) {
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
        } elseif (-not ($cfg.Ok -and (Get-JsonProp $cfg.Body 'provider') -eq 'mock' -and (Get-JsonProp $cfg.Body 'payments') -eq 'mock')) {
            $issues.Add("Frontend API proxy check failed on $ProxyConfigUrl (HTTP $($cfg.StatusCode)).")
            $feFailed = $true
            $beFailed = $true
        }
    }

    $beErr = if ($State) { Resolve-StateLogPath -State $State -PropName 'backendErrLog' -FileName 'backend.err.log' } else { '' }
    $beOut = if ($State) { Resolve-StateLogPath -State $State -PropName 'backendOutLog' -FileName 'backend.out.log' } else { '' }
    $feErr = if ($State) { Resolve-StateLogPath -State $State -PropName 'frontendErrLog' -FileName 'frontend.err.log' } else { '' }
    $feOut = if ($State) { Resolve-StateLogPath -State $State -PropName 'frontendOutLog' -FileName 'frontend.out.log' } else { '' }

    return [PSCustomObject]@{
        IsHealthy             = ($null -ne $State -and -not $beFailed -and -not $feFailed -and $issues.Count -eq 0)
        BackendRootAlive      = $beRootAlive
        BackendListenerAlive  = $beListenerAlive
        BackendAlive          = ($beRootAlive -and $beListenerAlive)
        BackendListening      = $beListening
        FrontendRootAlive     = $feRootAlive
        FrontendListenerAlive = $feListenerAlive
        FrontendAlive         = ($feRootAlive -and $feListenerAlive)
        FrontendListening     = $feListening
        BackendListeners      = $beListeners
        FrontendListeners     = $feListeners
        OwnedBackend          = $ownedBe
        OwnedFrontend         = $ownedFe
        UnrelatedBackend      = $unrelatedBe
        UnrelatedFrontend     = $unrelatedFe
        Health                = $health
        FrontendReachable     = $feUp
        ProxyConfig           = $cfg
        Issues                = @($issues)
        BackendFailed         = $beFailed
        FrontendFailed        = $feFailed
        BackendErrLog         = $beErr
        BackendOutLog         = $beOut
        FrontendErrLog        = $feErr
        FrontendOutLog        = $feOut
    }
}

function Write-TrackedFailureDetails {
    param($Report, $State)
    foreach ($issue in $Report.Issues) {
        Write-SafeError "  - $issue"
    }
    if ($Report.BackendFailed) {
        if ($Report.BackendErrLog) {
            Write-SafeError "  Backend stderr log : $($Report.BackendErrLog)"
            if ((Test-Path $Report.BackendErrLog) -and ((Get-Item $Report.BackendErrLog).Length -gt 0)) {
                Show-MaskedLogTail -Path $Report.BackendErrLog -Lines 15
            }
        }
        if ($Report.BackendOutLog) {
            Write-SafeError "  Backend stdout log : $($Report.BackendOutLog)"
        }
    }
    if ($Report.FrontendFailed) {
        if ($Report.FrontendErrLog) {
            Write-SafeError "  Frontend stderr log: $($Report.FrontendErrLog)"
            if ((Test-Path $Report.FrontendErrLog) -and ((Get-Item $Report.FrontendErrLog).Length -gt 0)) {
                Show-MaskedLogTail -Path $Report.FrontendErrLog -Lines 15
            }
        }
        if ($Report.FrontendOutLog) {
            Write-SafeError "  Frontend stdout log: $($Report.FrontendOutLog)"
        }
    }
    $logDirPath = Get-JsonProp $State 'logDir'
    if ($logDirPath) {
        Write-SafeError "  Session logs dir   : $logDirPath"
    }
}

function Invoke-StatusAction {
    $state = Read-LauncherState
    $report = Get-TrackedSessionHealth -State $state

    if (-not $state) {
        Write-SafeInfo 'Launcher state: no tracked dev servers.'
    } else {
        Write-SafeInfo "Launcher state: backend PID $($state.backendPid) alive=$($report.BackendAlive) listening=$($report.BackendListening), frontend PID $($state.frontendPid) alive=$($report.FrontendAlive) listening=$($report.FrontendListening)"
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
            Write-SafeInfo "API Proxy ($ProxyConfigUrl): HTTP $($report.ProxyConfig.StatusCode) (provider=mock, payments=mock)"
            return
        }
        Write-SafeError 'Tracked dev session is NOT healthy:'
        Write-TrackedFailureDetails -Report $report -State $state
        exit 1
    }
}

function Invoke-StopAction {
    $state = Read-LauncherState
    if (-not $state) {
        Write-SafeInfo 'No launcher-managed Frameforge dev processes are recorded as running.'
        $beListeners = @(Get-PortListeners -Port $BackendPort)
        $feListeners = @(Get-PortListeners -Port $FrontendPort)
        if ($beListeners.Count -gt 0) {
            Write-SafeInfo (Format-ConflictSummary -Listeners $beListeners -Port $BackendPort)
        }
        if ($feListeners.Count -gt 0) {
            Write-SafeInfo (Format-ConflictSummary -Listeners $feListeners -Port $FrontendPort)
        }
        return
    }

    $stoppedOk = Stop-TrackedStateProcesses -State $state

    if ($stoppedOk) {
        Remove-LauncherState
        Write-SafeInfo 'Stopped launcher-managed Frameforge backend and frontend cleanly.'
    } else {
        Write-SafeError 'One or more launcher-managed processes did not exit cleanly.'
        exit 1
    }
}

function Invoke-StartAction {
    foreach ($req in @(
        @{ Path = $PythonExe; Desc = 'Backend virtualenv Python' },
        @{ Path = $ViteBin; Desc = 'Frontend Vite CLI (run npm install in frontend if missing)' }
    )) {
        if (-not (Test-Path $req.Path)) {
            throw "$($req.Desc) not found at '$($req.Path)'."
        }
    }
    $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
    if (-not $nodeCmd) {
        throw "'node' executable was not found on PATH."
    }
    $nodeExe = $nodeCmd.Source

    if (-not [string]::IsNullOrWhiteSpace($env:API_TARGET) -and $env:API_TARGET.TrimEnd('/') -ne $BackendUrl) {
        throw "Conflicting API_TARGET environment variable is set ('$($env:API_TARGET)'). Expected unset or '$BackendUrl'."
    }
    if (Test-Path (Join-Path $FrontendDir '.env')) {
        Write-SafeInfo 'Note: frontend/.env exists; dev-local leaves proxy configuration untouched (expected /api -> http://127.0.0.1:8000).'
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
        Write-SafeError 'Aborting startup because required local port(s) are occupied by unrelated processes.'
        exit 1
    }

    if ($state) {
        if ($report.IsHealthy) {
            Write-SafeInfo 'Frameforge local servers are already running cleanly (reusing existing launcher session):'
            Write-SafeInfo "  Frontend: $FrontendUrl (PID $($state.frontendPid))"
            Write-SafeInfo "  Backend:  $BackendUrl (PID $($state.backendPid), /healthz -> 200 OK)"
            Write-SafeInfo "  Logs:     $($state.logDir)"
            Write-SafeInfo '  Stop:     .\scripts\dev-local.ps1 -Action stop'
            exit 0
        }

        Write-SafeError 'Previous launcher session is NOT healthy (refusing to reuse stale state):'
        Write-TrackedFailureDetails -Report $report -State $state
        Write-SafeInfo 'Cleaning up stale state and any surviving launcher-owned processes before fresh startup...'
        $cleaned = Stop-TrackedStateProcesses -State $state
        Remove-LauncherState
        if (-not $cleaned) {
            throw 'Failed to stop surviving processes from previous launcher session.'
        }

        Start-Sleep -Milliseconds 300
        $remBe = @(Get-PortListeners -Port $BackendPort)
        $remFe = @(Get-PortListeners -Port $FrontendPort)
        if ($remBe.Count -gt 0 -or $remFe.Count -gt 0) {
            if ($remBe.Count -gt 0) { Write-SafeError (Format-ConflictSummary -Listeners $remBe -Port $BackendPort) }
            if ($remFe.Count -gt 0) { Write-SafeError (Format-ConflictSummary -Listeners $remFe -Port $FrontendPort) }
            exit 1
        }
    }

    $testDbUrl = Resolve-TestDatabaseUrl
    Write-SafeInfo "Running PostgreSQL preflight against local 'frameforge_test'..."
    Invoke-DatabasePreflight -DbUrl $testDbUrl

    $runLogDir = if (-not [string]::IsNullOrWhiteSpace($LogDir)) {
        $LogDir
    } else {
        Join-Path $AppDataRoot ('logs\dev-local-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
    New-Item -ItemType Directory -Force -Path $runLogDir | Out-Null

    $beOutLog = Join-Path $runLogDir 'backend.out.log'
    $beErrLog = Join-Path $runLogDir 'backend.err.log'
    $feOutLog = Join-Path $runLogDir 'frontend.out.log'
    $feErrLog = Join-Path $runLogDir 'frontend.err.log'

    $beProc = $null
    $feProc = $null
    $beListenerPid = 0
    $beListenerTicks = [int64]0
    $feListenerPid = 0
    $feListenerTicks = [int64]0

    try {
        Clear-UnsafeProcessEnvironment
        $backendEnv = @{
            DATABASE_URL           = $testDbUrl
            AVATAR_PROVIDER        = 'mock'
            AVATAR_PAYMENTS        = 'mock'
            AVATAR_ENV             = 'development'
            AVATAR_APP_URL         = $FrontendUrl
            AVATAR_ALLOWED_ORIGINS = "http://localhost:${FrontendPort},${FrontendUrl}"
            YT_LONG_VIDEO_ENABLED  = 'true'
        }

        Write-SafeInfo "Starting FastAPI backend on $BackendUrl..."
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
                Write-SafeError "Backend logs: $beErrLog"
                Show-MaskedLogTail -Path $beErrLog
                Show-MaskedLogTail -Path $beOutLog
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
            Write-SafeError "Backend did not return HTTP 200 on $HealthUrl within ${BackendTimeoutSeconds}s. Frontend was NOT started."
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'unhealthy FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            Write-SafeError "Backend logs: $beErrLog"
            Show-MaskedLogTail -Path $beErrLog
            Show-MaskedLogTail -Path $beOutLog
            exit 1
        }

        $beOwnedListeners = @((Get-PortListeners -Port $BackendPort) | Where-Object {
            Test-PidOwnedByTracked -CandidatePid $_.ProcessId -TrackedPid $beProc.Id -TrackedStartTicks $beProc.StartTicks
        })
        if ($beOwnedListeners.Count -eq 0) {
            Write-SafeError "Backend answered health check, but no launcher-owned listener was found on ${BackendHost}:${BackendPort}."
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            Write-SafeError "Backend logs: $beErrLog"
            exit 1
        }
        $beListenerPid = [int]$beOwnedListeners[0].ProcessId
        $beListenerTicks = Get-ProcessStartTicksById -ProcessId $beListenerPid

        $beCfg = Invoke-HttpGetJson -Url "${BackendUrl}/api/v1/config"
        if (-not $beCfg.Ok -or (Get-JsonProp $beCfg.Body 'provider') -ne 'mock' -or (Get-JsonProp $beCfg.Body 'payments') -ne 'mock') {
            Write-SafeError 'Refusing startup: backend did not confirm mock provider/payments mode.'
            Stop-TrackedProcessTree -ProcessId $beListenerPid -ExpectedStartTicks $beListenerTicks -Label 'FastAPI listener' -ExpectedProcessNames @('python') | Out-Null
            Stop-TrackedProcessTree -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -Label 'FastAPI backend' -ExpectedProcessNames @('python', 'uv') | Out-Null
            exit 1
        }
        Write-SafeInfo "Backend healthy (HTTP 200 on $HealthUrl, provider=mock, payments=mock)."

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
                Write-SafeError "Frontend logs: $feErrLog"
                Show-MaskedLogTail -Path $feErrLog
                Show-MaskedLogTail -Path $feOutLog
                exit 1
            }
            if (-not (Test-TrackedProcessAlive -ProcessId $beProc.Id -ExpectedStartTicks $beProc.StartTicks -ExpectedProcessNames @('python', 'uv'))) {
                Write-SafeError "FastAPI backend (PID $($beProc.Id)) exited unexpectedly while Vite was starting."
                Stop-TrackedProcessTree -ProcessId $feProc.Id -ExpectedStartTicks $feProc.StartTicks -Label 'Vite frontend' -ExpectedProcessNames @('node') | Out-Null
                Write-SafeError "Backend logs: $beErrLog"
                Show-MaskedLogTail -Path $beErrLog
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
            Write-SafeError "Frontend logs: $feErrLog"
            Show-MaskedLogTail -Path $feErrLog
            Show-MaskedLogTail -Path $feOutLog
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
            Write-SafeError "Frontend logs: $feErrLog"
            exit 1
        }
        $feListenerPid = [int]$feOwnedListeners[0].ProcessId
        $feListenerTicks = Get-ProcessStartTicksById -ProcessId $feListenerPid

        # Stability settle verification before declaring startup healthy
        Start-Sleep -Milliseconds 1500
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
            logDir                     = $runLogDir
            startedAt                  = $candidateState.startedAt
        }

        Write-SafeInfo ''
        Write-SafeInfo 'Frameforge local dev stack started successfully:'
        Write-SafeInfo "  Frontend URL : $FrontendUrl  (PID $($feProc.Id), listener PID $feListenerPid)"
        Write-SafeInfo "  Backend URL  : $BackendUrl   (PID $($beProc.Id), listener PID $beListenerPid, /healthz -> 200 OK)"
        Write-SafeInfo "  API Proxy    : $ProxyConfigUrl -> HTTP 200 (provider=mock, payments=mock)"
        Write-SafeInfo "  Database     : local PostgreSQL 'frameforge_test'"
        Write-SafeInfo "  Logs         : $runLogDir"
        Write-SafeInfo '  Check status : .\scripts\dev-local.ps1 -Action status'
        Write-SafeInfo '  Clean stop   : .\scripts\dev-local.ps1 -Action stop'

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
        Clear-UnsafeProcessEnvironment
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
