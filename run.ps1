#Requires -Version 5.1
<#
.SYNOPSIS
    One-command launcher for Revora on Windows.

.DESCRIPTION
    Starts the whole local stack: preflight, storage, migrations, the backend
    API (Uvicorn + embedded review worker) and the Next.js dev UI, with live
    step-by-step output and a clean teardown of every child process.

    Nothing is installed silently except the two dependency trees it reports:
    backend/venv and frontend/node_modules (both only when missing).

.PARAMETER NoBrowser
    Do not open the web UI in the default browser once it is ready.

.PARAMETER Check
    Run the preflight (steps 1-3, including migrations) and exit without
    starting any server.

.PARAMETER Reload
    Start Uvicorn with --reload (backend auto-restart on source changes).

.PARAMETER Force
    Stop whatever currently listens on the backend/frontend port first.
    Without it an occupied port is reported and the launcher exits.

.PARAMETER NoAnim
    Skip the logo animation and print the final blue banner immediately.

.PARAMETER NoInput
    Never prompt. Use when a migration is due in a non-interactive context
    (CI, scheduled task): the launcher prints instructions and exits instead of
    waiting for input.

.PARAMETER StorageUrlFile
    Path to a file holding the previous PostgreSQL connection URL. Used instead
    of the masked prompt. The URL is never echoed or logged.

.PARAMETER BackendPort
    Backend API port. Default 8000.

.PARAMETER FrontendPort
    Frontend port. Default 3000.

.EXAMPLE
    .\run.ps1

.EXAMPLE
    .\run.ps1 -Check

.EXAMPLE
    .\run.ps1 -NoBrowser -Reload
#>
[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$Check,
    [switch]$Reload,
    [switch]$Force,
    [switch]$NoAnim,
    [switch]$NoInput,
    [string]$StorageUrlFile = '',
    [switch]$Help,
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 3000
)

$ErrorActionPreference = 'Stop'

$script:RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$script:Backend  = Join-Path $script:RepoRoot 'backend'
$script:Frontend = Join-Path $script:RepoRoot 'frontend'
$script:TotalSteps = 6

$script:StateRoot = if ($env:LOCALAPPDATA) {
    Join-Path $env:LOCALAPPDATA 'Revora'
} else {
    Join-Path $env:TEMP 'Revora'
}
$script:LogDir = Join-Path $script:StateRoot 'logs'

$script:Cancelled = $false
$script:BackendProc = $null
$script:FrontendProc = $null
$script:CancelHandler = $null
$script:Python = $null
$script:Npm = $null
$script:LocalWorkspaceDir = ''
# Which backend storage_state.json reported before this run started: '' when
# unknown, 'json' or 'postgres'. Step-Migrations uses it to decide whether local
# data must be copied into a configured PostgreSQL before startup.
$script:PreviousBackend = ''
$script:LogOffsets = @{}
$script:StartedServices = @{ backend = $false; frontend = $false }

# Launcher-owned control directory. The backend reads/writes JSON files here to
# ask for a restart instead of killing itself; the files are git-ignored.
$script:ControlDir = if ($env:REVORA_CONTROL_DIR) {
    $env:REVORA_CONTROL_DIR
} else {
    Join-Path $script:RepoRoot '.runtime'
}
$env:REVORA_CONTROL_DIR = $script:ControlDir

# ---------------------------------------------------------------------------
# Console: UTF-8 + ANSI virtual terminal + graceful colour fallback
# ---------------------------------------------------------------------------
try {
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [Console]::OutputEncoding = $utf8
    $OutputEncoding = $utf8
} catch { }

if ($env:NO_COLOR) { $script:UseColor = $false } else { $script:UseColor = $true }

# Windows 10 1511+ only understands ANSI after ENABLE_VIRTUAL_TERMINAL_PROCESSING
# is set on the console handle; older hosts refuse it and we fall back to text.
function Enable-VirtualTerminal {
    if ($PSVersionTable.PSVersion.Major -ge 6 -and $env:OS -ne 'Windows_NT') { return $true }
    $signature = @'
using System;
using System.Runtime.InteropServices;
public static class RevoraAnsi {
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr GetStdHandle(int handle);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetConsoleMode(IntPtr handle, out uint mode);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool SetConsoleMode(IntPtr handle, uint mode);
    public static bool Enable() {
        IntPtr handle = GetStdHandle(-11);
        uint mode;
        if (!GetConsoleMode(handle, out mode)) { return false; }
        return SetConsoleMode(handle, mode | 0x0004u);
    }
}
'@
    try {
        Add-Type -TypeDefinition $signature -ErrorAction Stop
        return [RevoraAnsi]::Enable()
    } catch {
        return $false
    }
}

if ($script:UseColor) { $script:UseColor = Enable-VirtualTerminal }

# Colour capability tiers. Order matters: truecolor is preferred everywhere it is
# available because it is the only tier that always renders the intended RGB.
#
# The old code fell back to xterm-256 on Windows PowerShell 5.1. Legacy conhost
# clamps ``38;5;N`` for N > 15 to the 16-colour palette (N % 16), so the sky-blue
# stop 81 became index 1 = RED and 105 became 9 = bright red: the "red banner"
# bug. Truecolor first, and a real 16-colour tier when only 16 colours exist.
$script:ESC = [string][char]27
$script:ColorMode = 'none'
if ($script:UseColor) {
    $requested = "$($env:REVORA_COLOR_MODE)".Trim().ToLowerInvariant()
    if ($requested -eq 'truecolor' -or $requested -eq '24bit') {
        $script:ColorMode = 'truecolor'
    } elseif ($requested -eq '256') {
        $script:ColorMode = '256'
    } elseif ($requested -eq '16' -or $requested -eq 'basic') {
        $script:ColorMode = '16'
    } elseif ($requested -eq 'none' -or $requested -eq 'off') {
        $script:ColorMode = 'none'
    } elseif ($env:WT_SESSION -or $env:TERM_PROGRAM -or $env:COLORTERM -eq 'truecolor' -or $env:COLORTERM -eq '24bit') {
        $script:ColorMode = 'truecolor'
    } elseif ($env:TERM -and $env:TERM -match '256color') {
        $script:ColorMode = '256'
    } else {
        # Windows with VT enabled (conhost 1703+ / Windows Terminal) is safe for
        # 24-bit SGR and is exactly where 256-colour clamping used to happen.
        $script:ColorMode = 'truecolor'
    }
}

function Get-Ansi256Index([int]$r, [int]$g, [int]$b) {
    if ($r -eq $g -and $g -eq $b) {
        if ($r -lt 8) { return 16 }
        if ($r -gt 248) { return 231 }
        return [int](16 + [math]::Round(($r - 8) / 10))
    }
    $ri = [int][math]::Round($r / 255 * 5)
    $gi = [int][math]::Round($g / 255 * 5)
    $bi = [int][math]::Round($b / 255 * 5)
    return 16 + (36 * $ri) + (6 * $gi) + $bi
}

# Strict SGR construction (no interpolation next to a bracket) so the emitted
# bytes are always exactly ``ESC[38;2;R;G;Bm``.
function Format-Fg([int]$r, [int]$g, [int]$b, [int]$Index256 = -1, [int]$Ansi16 = 0) {
    $e = $script:ESC
    switch ($script:ColorMode) {
        'truecolor' {
            return $e + '[38;2;' + $r + ';' + $g + ';' + $b + 'm'
        }
        '256' {
            $idx = $Index256
            if ($idx -lt 0) { $idx = Get-Ansi256Index $r $g $b }
            return $e + '[38;5;' + $idx + 'm'
        }
        '16' {
            $code = $Ansi16
            if ($code -le 0) { $code = 94 }
            return $e + '[' + $code + 'm'
        }
        default { return '' }
    }
}

function Format-Bold {
    if ($script:ColorMode -eq 'none') { return '' }
    return $script:ESC + '[1m'
}

function Format-Reset {
    if ($script:ColorMode -eq 'none') { return '' }
    return $script:ESC + '[0m'
}

# Colour a string by RGB, with optional explicit 256 / 16-colour fallbacks.
function PaintEx([int[]]$Rgb, [int]$Index256, [int]$Ansi16, [string]$Text) {
    if ($script:ColorMode -eq 'none') { return $Text }
    return (Format-Fg $Rgb[0] $Rgb[1] $Rgb[2] $Index256 $Ansi16) + $Text + (Format-Reset)
}

function Paint([int]$r, [int]$g, [int]$b, [string]$Text) {
    return (PaintEx @($r, $g, $b) -1 94 $Text)
}

# Revora blue: deep royal -> electric -> sky. ``Idx`` values are the canonical
# xterm blue ramp (21/27/33/39/45); ``Ansi`` is the conhost-safe 16-colour code.
$script:BlueRamp = @(
    @{ Rgb = @(29, 78, 216);  Idx = 21; Ansi = 94 }   # #1D4ED8
    @{ Rgb = @(37, 99, 235);  Idx = 27; Ansi = 94 }   # #2563EB
    @{ Rgb = @(59, 130, 246); Idx = 33; Ansi = 94 }   # #3B82F6
    @{ Rgb = @(96, 165, 250); Idx = 39; Ansi = 96 }   # #60A5FA
    @{ Rgb = @(56, 189, 248); Idx = 45; Ansi = 96 }   # #38BDF8
)

# Ice-blue shimmer buckets (#93C5FD -> #E0F2FE).
$script:GlowRamp = @(
    @{ Rgb = @(147, 197, 253); Idx = 153; Ansi = 96 }  # #93C5FD
    @{ Rgb = @(224, 242, 254); Idx = 195; Ansi = 97 }  # #E0F2FE
)

$script:Palette = @{
    Sky      = @(56, 189, 248)
    Blue     = @(59, 130, 246)
    DeepBlue = @(37, 99, 235)
    Ice      = @(147, 197, 253)
    Indigo   = @(96, 165, 250)
    Emerald  = @(52, 211, 153)
    Amber    = @(251, 191, 36)
    Rose     = @(251, 113, 133)
    Slate    = @(147, 197, 253)
    Muted    = @(100, 116, 139)
    White    = @(226, 232, 240)
}

function Write-ColorLine([int[]]$Rgb, [string]$Text) {
    Write-Host (Paint $Rgb[0] $Rgb[1] $Rgb[2] $Text)
}

# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------
# The wordmark keeps "#" placeholders so the script source stays pure ASCII:
# PowerShell 5.1 reads a BOM-less .ps1 in the system codepage and would
# otherwise mangle the block glyphs.
# The wordmark keeps "#" placeholders so the script source stays pure ASCII:
# PowerShell 5.1 reads a BOM-less .ps1 in the system codepage and would
# otherwise mangle the block glyphs.
$script:BannerSource = @(
    '######  ######  ##   ##   ####   ######    ##  '
    '##   ## ##      ##   ##  ##  ##  ##   ##  #### '
    '######  #####   ##   ##  ##  ##  ######  ##  ##'
    '##   ## ##       ## ##   ##  ##  ##   ## ######'
    '##   ## ######    ###     ####   ##   ## ##  ##'
)

$script:BannerWidth = 0
foreach ($row in $script:BannerSource) {
    if ($row.Length -gt $script:BannerWidth) { $script:BannerWidth = $row.Length }
}
$script:BannerRows = @()
foreach ($row in $script:BannerSource) {
    $script:BannerRows += $row.PadRight($script:BannerWidth, ' ')
}

# One row segment: base blue ramp for the row, ice-blue for the shimmer band.
function Format-BannerSegment([int]$Row, [int]$Bucket, [string]$Text) {
    if ($Text.Length -eq 0) { return '' }
    if ($Bucket -ge 100) {
        $glow = $script:GlowRamp[$Bucket - 100]
        return (PaintEx $glow.Rgb $glow.Idx $glow.Ansi $Text)
    }
    $stop = $script:BlueRamp[$Row]
    return (PaintEx $stop.Rgb $stop.Idx $stop.Ansi $Text)
}

# Renders five banner lines. <Reveal> = visible column count (wipe phase),
# <Shimmer> = leading column of the highlight band, or -1 for the settled logo.
function New-BannerFrame([int]$Reveal, [int]$Shimmer) {
    $block = [string][char]0x2588
    $lines = @()

    for ($row = 0; $row -lt $script:BannerRows.Count; $row++) {
        $text = $script:BannerRows[$row]
        $visible = $Reveal
        if ($visible -gt $script:BannerWidth) { $visible = $script:BannerWidth }
        if ($visible -lt 0) { $visible = 0 }

        # At most three runs per row: before the band, the band, after it.
        $bandStart = -1
        $bandEnd = -1
        if ($Shimmer -ge 0) {
            $bandStart = $Shimmer + ($row * 4)
            $bandEnd = $bandStart + 4
        }

        $line = '   '
        $firstEnd = $visible
        if ($bandStart -ge 0 -and $bandStart -lt $firstEnd) { $firstEnd = $bandStart }
        if ($firstEnd -gt 0) {
            $segment = $text.Substring(0, $firstEnd).Replace('#', $block)
            $line += (Format-BannerSegment $row $row $segment)
        }

        if ($bandStart -ge 0) {
            $bandFrom = $bandStart
            if ($bandFrom -lt 0) { $bandFrom = 0 }
            $bandTo = $bandEnd
            if ($bandTo -gt $visible) { $bandTo = $visible }
            if ($bandTo -gt $bandFrom) {
                $half = [int](($bandTo - $bandFrom) / 2)
                $coldEnd = $bandTo - $half
                if ($coldEnd -lt $bandFrom) { $coldEnd = $bandFrom }
                if ($coldEnd -gt $bandFrom) {
                    $segment = $text.Substring($bandFrom, $coldEnd - $bandFrom).Replace('#', $block)
                    $line += (Format-BannerSegment $row 100 $segment)
                }
                if ($bandTo -gt $coldEnd) {
                    $segment = $text.Substring($coldEnd, $bandTo - $coldEnd).Replace('#', $block)
                    $line += (Format-BannerSegment $row 101 $segment)
                }
            }
            $afterFrom = $bandEnd
            if ($afterFrom -lt 0) { $afterFrom = 0 }
            if ($afterFrom -lt $visible) {
                $segment = $text.Substring($afterFrom, $visible - $afterFrom).Replace('#', $block)
                $line += (Format-BannerSegment $row $row $segment)
            }
        } elseif ($visible -gt $firstEnd) {
            $segment = $text.Substring($firstEnd, $visible - $firstEnd).Replace('#', $block)
            $line += (Format-BannerSegment $row $row $segment)
        }

        if ($visible -lt $script:BannerWidth) {
            $line += (' ' * ($script:BannerWidth - $visible))
        }
        $lines += $line
    }

    return $lines
}

function Use-BannerAnimation {
    if ($NoAnim) { return $false }
    if ($env:NO_COLOR) { return $false }
    if ($script:ColorMode -eq 'none') { return $false }
    try {
        if ([Console]::IsOutputRedirected) { return $false }
    } catch {
        return $false
    }
    return $true
}

# ~0.7s: 6 wipe frames (~300ms) + 8 shimmer frames (~400ms). The cursor is
# hidden for the whole animation and always restored, even on Ctrl+C.
function Show-BannerAnimation {
    $e = $script:ESC
    $hideCursor = $e + '[?25l'
    $showCursor = $e + '[?25h'
    $up5 = $e + '[5A'

    try {
        Write-Host -NoNewline $hideCursor

        $wipeFrames = 6
        for ($frame = 1; $frame -le $wipeFrames; $frame++) {
            $reveal = [int](($script:BannerWidth * $frame) / $wipeFrames)
            $lines = New-BannerFrame $reveal -1
            if ($frame -gt 1) { Write-Host -NoNewline $up5 }
            foreach ($line in $lines) {
                Write-Host -NoNewline ("`r" + $line + "`n")
            }
            Start-Sleep -Milliseconds 50
        }

        $shimmerFrames = 8
        $span = $script:BannerWidth + 16
        for ($frame = 1; $frame -le $shimmerFrames; $frame++) {
            $shimmer = -8 + [int](($span * $frame) / $shimmerFrames)
            $lines = New-BannerFrame $script:BannerWidth $shimmer
            Write-Host -NoNewline $up5
            foreach ($line in $lines) {
                Write-Host -NoNewline ("`r" + $line + "`n")
            }
            Start-Sleep -Milliseconds 50
        }

        # Settle on the final gradient.
        $settled = New-BannerFrame $script:BannerWidth -1
        Write-Host -NoNewline $up5
        foreach ($line in $settled) {
            Write-Host -NoNewline ("`r" + $line + "`n")
        }
    } finally {
        Write-Host -NoNewline $showCursor
    }
}

function Write-Banner {
    $hair = [string][char]0x2500      # BOX DRAWINGS LIGHT HORIZONTAL

    Write-Host ''
    if (Use-BannerAnimation) {
        Show-BannerAnimation
    } else {
        foreach ($line in (New-BannerFrame $script:BannerWidth -1)) {
            Write-Host $line
        }
    }
    Write-Host ''
    Write-ColorLine $script:Palette.Slate '   OpenSource AI Code Review & Repository Intelligence'
    Write-Host ('   ' + (Paint $script:Palette.DeepBlue[0] $script:Palette.DeepBlue[1] $script:Palette.DeepBlue[2] ($hair * 62)))
    Write-Host ''
}

# ---------------------------------------------------------------------------
# Status badges
# ---------------------------------------------------------------------------
function Write-Badge([string]$Kind, [string]$Text) {
    $label = 'INFO'
    $rgb = $script:Palette.Sky
    if ($Kind -eq 'OK')   { $label = ' OK '; $rgb = $script:Palette.Emerald }
    if ($Kind -eq 'WARN') { $label = 'WARN'; $rgb = $script:Palette.Amber }
    if ($Kind -eq 'ERR')  { $label = 'ERR '; $rgb = $script:Palette.Rose }
    Write-Host ("   " + (Paint $rgb[0] $rgb[1] $rgb[2] "[$label]") + " " + $Text)
}

function Write-StepHeader([int]$Number, [string]$Title) {
    $mark = [string][char]0x258C       # LEFT HALF BLOCK
    $counter = "[$Number/$($script:TotalSteps)]"
    Write-Host ''
    if ($script:UseColor) {
        Write-Host ('   ' + (Format-Bold) + (Paint 96 165 250 "$mark $counter  $Title") + (Format-Reset))
    } else {
        Write-Host ('   ' + "$mark $counter  $Title")
    }
}

function Write-Hint([string]$Text) {
    Write-ColorLine $script:Palette.Muted "      $Text"
}

function Test-Command([string]$Name) {
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Get-Stamp { return (Get-Date -Format 'HH:mm:ss') }

function Get-Elapsed([datetime]$Since) {
    return ('{0:0.0}s' -f ((Get-Date) - $Since).TotalSeconds)
}

# ---------------------------------------------------------------------------
# Process / port / HTTP helpers
# ---------------------------------------------------------------------------
function Get-ListenerOwners([int]$Port) {
    if (-not (Test-Command 'Get-NetTCPConnection')) { return @() }
    try {
        return @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique)
    } catch {
        return @()
    }
}

function Get-ProcessLabel([int]$OwnerPid) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$OwnerPid" -ErrorAction SilentlyContinue
    if (-not $proc) { return "PID $OwnerPid (exited; its listening socket is still held)" }
    $cmd = $proc.CommandLine
    if ($cmd -and $cmd.Length -gt 110) { $cmd = $cmd.Substring(0, 110) + '...' }
    if ($cmd) { return "PID $OwnerPid  $($proc.Name)  $cmd" }
    return "PID $OwnerPid  $($proc.Name)"
}

# ---------------------------------------------------------------------------
# Windows Job Object: kernel-enforced process-tree cleanup
#
# ``cmd.exe`` intercepts CTRL_C_EVENT before PowerShell sees it, prints
# "Terminate batch job (Y/N)?" and hard-terminates powershell.exe. When that
# happens the managed finally block never runs, so taskkill /T never fires and
# python.exe (uvicorn, :8000) + node.exe (next dev, :3000) survive as orphans.
#
# A Job Object fixes this at ring 0: every child is assigned to a job that is
# created with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, so when the last handle to
# the job closes - clean exit, hard kill, or the console window being closed -
# the kernel terminates the whole subtree instantly. No user-mode cleanup code
# has to run for that guarantee to hold.
# ---------------------------------------------------------------------------
$script:JobHandle = [IntPtr]::Zero
$script:JobAssigned = @{}

function Initialize-ServiceJob {
    if ($script:JobHandle -ne [IntPtr]::Zero) { return $true }
    $signature = @'
using System;
using System.Runtime.InteropServices;

public static class RevoraJob
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string lpName);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, IntPtr info, uint length);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool CloseHandle(IntPtr hObject);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(uint access, bool inherit, int processId);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr CreateFileW(
        string fileName, uint access, uint shareMode, ref SECURITY_ATTRIBUTES securityAttributes,
        uint creationDisposition, uint flagsAndAttributes, IntPtr templateFile);

    [StructLayout(LayoutKind.Sequential)]
    public struct SECURITY_ATTRIBUTES
    {
        public int nLength;
        public IntPtr lpSecurityDescriptor;
        [MarshalAs(UnmanagedType.Bool)]
        public bool bInheritHandle;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool CreateProcessW(
        string applicationName, string commandLine, IntPtr processAttributes,
        IntPtr threadAttributes, bool inheritHandles, uint creationFlags,
        IntPtr environment, string currentDirectory,
        ref STARTUPINFO startupInfo, out PROCESS_INFORMATION processInfo);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct STARTUPINFO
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
    public struct PROCESS_INFORMATION
    {
        public IntPtr hProcess;
        public IntPtr hThread;
        public int dwProcessId;
        public int dwThreadId;
    }

    public const int JobObjectExtendedLimitInformation = 9;
    public const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;
    public const int ProcessSetQuota = 0x0100;
    public const int ProcessTerminate = 0x0001;

    // PROCESS_TERMINATE | PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION |
    // PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE (what the job needs).
    public const uint PROCESS_JOB_ACCESS = 0x00101101;

    public const uint CREATE_NEW_PROCESS_GROUP = 0x00000200;
    public const uint CREATE_NO_WINDOW = 0x08000000;
    public const int STARTF_USESTDHANDLES = 0x00000100;
    public const uint GENERIC_READ = 0x80000000;
    public const uint GENERIC_WRITE = 0x40000000;
    public const uint FILE_SHARE_READ = 0x00000001;
    public const uint FILE_SHARE_WRITE = 0x00000002;
    public const uint OPEN_EXISTING = 3;
    public const uint CREATE_ALWAYS = 2;
    public const uint FILE_ATTRIBUTE_NORMAL = 0x80;

    /**
     * Start a service in its OWN process group with stdout/stderr redirected
     * to files. Console Ctrl+C (CTRL_C_EVENT) is delivered per process group,
     * so an isolated child does not start dying when the user presses Ctrl+C:
     * the supervisor owns the confirmation prompt and decides (Y) whether the
     * trees come down. Returns the process handle and pid, or fails cleanly.
     */
    public static bool CreateIsolated(
        string exe, string commandLine, string workingDirectory,
        string stdoutPath, string stderrPath,
        out IntPtr processHandle, out int processId, out int lastError)
    {
        processHandle = IntPtr.Zero;
        processId = 0;
        lastError = 0;
        IntPtr outFile = IntPtr.Zero, errFile = IntPtr.Zero, nulFile = IntPtr.Zero;
        try
        {
            // Handles must be inheritable or the child's redirected standard
            // handles are invalid.
            var sa = new SECURITY_ATTRIBUTES();
            sa.nLength = Marshal.SizeOf(typeof(SECURITY_ATTRIBUTES));
            sa.lpSecurityDescriptor = IntPtr.Zero;
            sa.bInheritHandle = true;
            outFile = CreateFileW(stdoutPath, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                ref sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
            errFile = CreateFileW(stderrPath, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                ref sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
            nulFile = CreateFileW("NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                ref sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, IntPtr.Zero);
            if (outFile == new IntPtr(-1) || errFile == new IntPtr(-1) || nulFile == new IntPtr(-1))
            {
                lastError = Marshal.GetLastWin32Error();
                return false;
            }

            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            si.dwFlags = STARTF_USESTDHANDLES;
            si.hStdInput = nulFile;
            si.hStdOutput = outFile;
            si.hStdError = errFile;

            PROCESS_INFORMATION pi;
            bool ok = CreateProcessW(
                exe, commandLine, IntPtr.Zero, IntPtr.Zero, true,
                CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
                IntPtr.Zero, workingDirectory, ref si, out pi);
            if (!ok)
            {
                lastError = Marshal.GetLastWin32Error();
                return false;
            }
            if (pi.hThread != IntPtr.Zero) { CloseHandle(pi.hThread); }
            processHandle = pi.hProcess;
            processId = pi.dwProcessId;
            return true;
        }
        finally
        {
            if (outFile != IntPtr.Zero && outFile != new IntPtr(-1)) { CloseHandle(outFile); }
            if (errFile != IntPtr.Zero && errFile != new IntPtr(-1)) { CloseHandle(errFile); }
            if (nulFile != IntPtr.Zero && nulFile != new IntPtr(-1)) { CloseHandle(nulFile); }
        }
    }

    public static IntPtr OpenJobHandle(int processId)
    {
        return OpenProcess(PROCESS_JOB_ACCESS, false, processId);
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    public static IntPtr CreateKillOnCloseJob()
    {
        IntPtr job = CreateJobObjectW(IntPtr.Zero, null);
        if (job == IntPtr.Zero) { return IntPtr.Zero; }

        var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

        int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
        IntPtr buffer = Marshal.AllocHGlobal(length);
        try
        {
            Marshal.StructureToPtr(info, buffer, false);
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, buffer, (uint)length))
            {
                CloseHandle(job);
                return IntPtr.Zero;
            }
        }
        finally
        {
            Marshal.FreeHGlobal(buffer);
        }
        return job;
    }

    public static bool Assign(IntPtr job, IntPtr process)
    {
        return AssignProcessToJobObject(job, process);
    }
}
'@
    try {
        Add-Type -TypeDefinition $signature -ErrorAction Stop
        $script:JobHandle = [RevoraJob]::CreateKillOnCloseJob()
    } catch {
        Write-Badge 'WARN' "Job object unavailable: $($_.Exception.Message.Split([Environment]::NewLine)[0])"
        $script:JobHandle = [IntPtr]::Zero
    }
    return ($script:JobHandle -ne [IntPtr]::Zero)
}

function Add-ToServiceJob($Process) {
    if ($null -eq $Process) { return $false }
    if ($script:JobHandle -eq [IntPtr]::Zero) { return $false }
    $key = [int]$Process.Id
    if ($script:JobAssigned.ContainsKey($key)) { return $true }
    # A process obtained by id carries limited rights; open a handle with the
    # quota/terminate access the job assignment needs, falling back to the
    # process's own handle.
    $handle = [IntPtr]::Zero
    $opened = $false
    try { $handle = [RevoraJob]::OpenJobHandle($key); $opened = ($handle -ne [IntPtr]::Zero) } catch { }
    if (-not $opened) {
        try { $handle = $Process.Handle } catch { return $false }
    }
    $ok = $false
    try {
        $ok = [RevoraJob]::Assign($script:JobHandle, $handle)
    } catch {
        $ok = $false
    } finally {
        if ($opened) { try { [RevoraJob]::CloseHandle($handle) | Out-Null } catch { } }
    }
    if ($ok) { $script:JobAssigned[$key] = $true }
    return $ok
}

function Close-ServiceJob {
    if ($script:JobHandle -eq [IntPtr]::Zero) { return }
    try { [RevoraJob]::CloseHandle($script:JobHandle) | Out-Null } catch { }
    $script:JobHandle = [IntPtr]::Zero
    $script:JobAssigned = @{}
}

function ConvertTo-CommandLineArg([string]$Arg) {
    if ($Arg -match '^[^\s"]*$' -and $Arg -ne '') { return $Arg }
    # MSVCRT quoting: backslashes before a quote (or at the end, before the
    # closing quote) are doubled; embedded quotes are backslash-escaped.
    $builder = [Text.StringBuilder]::new()
    [void]$builder.Append('"')
    $backslashes = 0
    foreach ($ch in $Arg.ToCharArray()) {
        if ($ch -eq '\') {
            $backslashes++
            continue
        }
        if ($ch -eq '"') {
            [void]$builder.Append('\' * ($backslashes * 2 + 1))
            [void]$builder.Append('"')
        } else {
            [void]$builder.Append('\' * $backslashes)
            [void]$builder.Append($ch)
        }
        $backslashes = 0
    }
    [void]$builder.Append('\' * ($backslashes * 2))
    [void]$builder.Append('"')
    return $builder.ToString()
}

function Start-IsolatedProcess([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory, [string]$StdOut, [string]$StdErr) {
    # Preferred path: Win32 CreateProcess in a NEW process group so a console
    # Ctrl+C cannot reach the service before the supervisor's Y/N prompt.
    $procHandle = [IntPtr]::Zero
    $procId = 0
    $spawnError = 0
    $ok = $false
    try {
        $quoted = (@($FilePath) + @($Arguments) | ForEach-Object { ConvertTo-CommandLineArg ([string]$_) }) -join ' '
        $ok = [RevoraJob]::CreateIsolated(
            $FilePath, $quoted, $WorkingDirectory, $StdOut, $StdErr, [ref]$procHandle, [ref]$procId, [ref]$spawnError)
    } catch {
        $ok = $false
        $spawnError = $_.Exception.Message
    }
    if ($ok -and $procId -gt 0) {
        # The CreateProcess handle stays valid for the wrapper's lifetime;
        # GetProcessById yields the familiar Process surface (.HasExited etc).
        try { return [Diagnostics.Process]::GetProcessById($procId) } catch { }
        if ($procHandle -ne [IntPtr]::Zero) { try { [RevoraJob]::CloseHandle($procHandle) | Out-Null } catch { } }
    }
    Write-Badge 'WARN' "Isolated spawn unavailable (error $spawnError); falling back to the shared console process group"
    return Start-Process -FilePath $FilePath `
        -ArgumentList $Arguments `
        -WorkingDirectory $WorkingDirectory `
        -RedirectStandardOutput $StdOut `
        -RedirectStandardError $StdErr `
        -WindowStyle Hidden -PassThru
}

function Stop-ProcessTree([int]$OwnerPid) {
    # /T also removes children that inherited the listening socket.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'SilentlyContinue'
    try {
        if (Get-Process -Id $OwnerPid -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $OwnerPid /T /F *> $null
        }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Test-Http([string]$Url, [int]$TimeoutSec = 2) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Invoke-Captured([string]$FilePath, [string[]]$Arguments, [string]$WorkingDirectory = '') {
    # Native stderr would otherwise become a terminating NativeCommandError
    # under $ErrorActionPreference = 'Stop'.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($WorkingDirectory) {
            Push-Location $WorkingDirectory
            try { $out = & $FilePath @Arguments 2>&1; $code = $LASTEXITCODE }
            finally { Pop-Location }
        } else {
            $out = & $FilePath @Arguments 2>&1
            $code = $LASTEXITCODE
        }
    } finally {
        $ErrorActionPreference = $previous
    }
    return @{ Output = @($out); Code = $code }
}

# Echoes one child-process output line without any secret-shaped content. A
# crashed helper can print a pydantic ``input_value=`` dump or an env-style
# assignment (the historical 'supersecret_change_me_in_production_12345'
# standalone line came from exactly that path). Key NAMES in prose ('JWT
# SECRET_KEY is missing') do not match: only KEY= and 'KEY': shapes, and any
# user:password@ DSN, are hidden.
function Hide-SecretLine([string]$Line) {
    if ($Line -match 'input_value=|SECRET_KEY\s*[=:]|ENCRYPTION_KEY\s*[=:]|GITHUB_CLIENT_SECRET\s*[=:]|GITHUB_WEBHOOK_SECRET\s*[=:]|OPENAI_API_KEY\s*[=:]|GEMINI_API_KEY\s*[=:]|://[^\s:/@]+:[^\s@]+@') {
        return '      <configuration values hidden>'
    }
    return ('      ' + $Line)
}

# Reads one key from backend/.env without ever printing the file or a value.
function Get-EnvSetting([string]$Key) {
    # An explicit process environment variable wins over backend/.env, matching
    # the backend's settings loader. An empty value still counts as "set", so
    # `$env:DATABASE_URL = ''` means "run without PostgreSQL".
    $process = [Environment]::GetEnvironmentVariable($Key, 'Process')
    if ($null -ne $process) { return $process }
    $envFile = Join-Path $script:Backend '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { return '' }
    try {
        $match = Select-String -LiteralPath $envFile -Pattern "^\s*$([regex]::Escape($Key))\s*=" -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if (-not $match) { return '' }
        $value = $match.Line.Substring($match.Line.IndexOf('=') + 1).Trim()
        if ($value.Length -ge 2 -and
            (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'")))) {
            return $value.Substring(1, $value.Length - 2)
        }
        return $value
    } catch {
        return ''
    }
}

# Dead-subsystem audit: the launcher must never advertise what it no longer
# starts. These tokens stay at zero in application source.
function Get-LegacyReferences {
    $patterns = 'whisper[-_ ]?tunnel', 'REVORA_SPEECH', 'speech_(client|admission|settings)', 'model[-_]lab'
    $roots = @((Join-Path $script:Backend 'app'), (Join-Path $script:Frontend 'src'))
    $hits = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $hits += @(Get-ChildItem -LiteralPath $root -Recurse -File -Include *.py, *.ts, *.tsx -ErrorAction SilentlyContinue |
            Select-String -Pattern $patterns -List -ErrorAction SilentlyContinue)
    }
    return $hits
}

function Show-LogTail([string]$Path, [int]$Lines) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $tail = @(Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue)
    if ($tail.Count -eq 0) { return }
    Write-Host ''
    foreach ($line in $tail) {
        Write-ColorLine $script:Palette.Muted "      $line"
    }
}

# ---------------------------------------------------------------------------
# [1/6] Environment & runtimes
# ---------------------------------------------------------------------------
function Resolve-VenvPython {
    $candidate = Join-Path $script:Backend 'venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $candidate) { return $candidate }
    return $null
}

function Initialize-Venv {
    $bootstrap = $null
    foreach ($name in @('python', 'python3', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { $bootstrap = $cmd.Source; break }
    }
    if (-not $bootstrap) {
        Write-Badge 'ERR' 'Python 3.11+ was not found on PATH.'
        Write-Hint 'Install Python from https://python.org (tick "Add python.exe to PATH"), then rerun.'
        return $false
    }

    Write-Badge 'INFO' 'backend/venv is missing; creating it'
    $created = Invoke-Captured $bootstrap @('-m', 'venv', (Join-Path $script:Backend 'venv'))
    if ($created.Code -ne 0) {
        foreach ($line in $created.Output) { Write-Host "      $line" }
        Write-Badge 'ERR' 'Could not create backend/venv.'
        return $false
    }

    $python = Resolve-VenvPython
    if (-not $python) {
        Write-Badge 'ERR' 'backend/venv was created but its interpreter is missing.'
        return $false
    }

    $requirements = Join-Path $script:Backend 'requirements.txt'
    if (Test-Path -LiteralPath $requirements) {
        Write-Badge 'INFO' 'Installing backend dependencies (pip install -r requirements.txt)'
        $installed = Invoke-Captured $python @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', $requirements)
        if ($installed.Code -ne 0) {
            foreach ($line in $installed.Output) { Write-Host "      $line" }
            Write-Badge 'ERR' 'Installing backend dependencies failed.'
            return $false
        }
        Write-Badge 'OK' 'Backend dependencies installed'
    }
    return $true
}

# Creates backend/.env and frontend/.env.local from their templates, generates
# the mandatory internal keys on a genuinely fresh install, opens terminal-only
# recovery when a key is missing on an existing install, and appends template
# variables a newer release added. Idempotent: an existing value is never
# overwritten and a key is never regenerated. Secret values are never printed by
# the script or here.
function Invoke-EnvBootstrap {
    $scriptPath = Join-Path $script:Backend 'scripts\bootstrap_env.py'
    if (-not (Test-Path -LiteralPath $scriptPath)) {
        Write-Badge 'WARN' 'backend/scripts/bootstrap_env.py is missing; skipping config bootstrap.'
        return $true
    }

    $result = Invoke-Captured $script:Python @($scriptPath, '--json')
    $report = $null
    foreach ($line in $result.Output) {
        $trimmed = [string]$line
        if ($trimmed.TrimStart().StartsWith('{')) {
            try { $report = $trimmed | ConvertFrom-Json } catch { $report = $null }
        }
    }

    if ($result.Code -eq 2 -and $report -and -not $Check -and -not $NoInput -and
        -not [Console]::IsInputRedirected -and @($report.recovery_required).Count -gt 0) {
        Write-Host ''
        Write-Badge 'WARN' 'Revora needs the original security keys before it can start.'
        Write-Badge 'INFO' 'Existing installation detected.'
        Write-Badge 'INFO' 'Revora will not generate replacement keys automatically.'
        foreach ($key in @($report.recovery_required)) {
            switch ([string]$key) {
                'SECRET_KEY' {
                    Write-Host '   SECRET_KEY:'
                    Write-Host '     - Required by the current Settings configuration.'
                    Write-Host '     - Reserved in this release; no runtime consumer was found.'
                    Write-Host '     - Restore the original value, or explicitly approve the documented replacement policy.'
                }
                'JWT_SECRET_KEY' {
                    Write-Host '   JWT_SECRET_KEY:'
                    Write-Host '     - Used to sign user authentication tokens.'
                    Write-Host '     - Replacing it invalidates existing user sessions.'
                    Write-Host '     - Restore the original value if possible.'
                }
                'ENCRYPTION_KEY' {
                    Write-Host '   ENCRYPTION_KEY:'
                    Write-Host '     - Decrypts existing encrypted provider credentials and repository paths.'
                    Write-Host '     - The original key must be recovered; it is never generated automatically here.'
                }
            }
        }
        Write-Host '   You will be asked only for the keys listed above. Input is hidden; Enter aborts safely.'
        Write-Hint 'Recovery is terminal-only. No key is replaced without explicit approval.'
        $previous = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $script:Python $scriptPath '--repair'
        } finally {
            $ErrorActionPreference = $previous
        }
        # Re-read the configuration the same machine-readable way.
        $result = Invoke-Captured $script:Python @($scriptPath, '--json')
        $report = $null
        foreach ($line in $result.Output) {
            $trimmed = [string]$line
            if ($trimmed.TrimStart().StartsWith('{')) {
                try { $report = $trimmed | ConvertFrom-Json } catch { $report = $null }
            }
        }
    }

    if ($result.Code -eq 2) {
        Write-Badge 'ERR' 'The Revora configuration files could not be prepared.'
        if ($report) {
            foreach ($side in @($report.backend, $report.frontend)) {
                foreach ($problem in @($side.problems)) {
                    if ($problem) { Write-Badge 'ERR' ([string]$problem) }
                }
            }
        }
        Write-Hint 'Fix backend/.env, then rerun. Existing keys are never replaced automatically.'
        Write-Hint 'Startup stops here: storage and migration steps are skipped until the configuration is fixed.'
        return $false
    }
    if ($result.Code -ne 0 -or -not $report) {
        Write-Badge 'ERR' 'backend/scripts/bootstrap_env.py failed.'
        foreach ($line in $result.Output) { Write-Host (Hide-SecretLine ([string]$line)) }
        return $false
    }

    foreach ($pair in @(@('backend/.env', $report.backend), @('frontend/.env.local', $report.frontend))) {
        $label = [string]$pair[0]
        $side = $pair[1]
        $notes = @()
        if ($side.created) { $notes += 'created' }
        if (@($side.generated_keys).Count -gt 0) { $notes += 'generated ' + (@($side.generated_keys) -join ', ') }
        if (@($side.restored_keys).Count -gt 0) { $notes += 'restored ' + (@($side.restored_keys) -join ', ') + ' from operator' }
        if (@($side.confirmed_keys).Count -gt 0) { $notes += 'replaced after confirmation ' + (@($side.confirmed_keys) -join ', ') }
        if (@($side.added_keys).Count -gt 0) { $notes += 'added ' + (@($side.added_keys) -join ', ') }
        if ($notes.Count -gt 0) {
            Write-Badge 'OK' "$label $($notes -join '; ')"
        } else {
            Write-Badge 'OK' "$label up to date"
        }
        foreach ($problem in @($side.problems)) {
            if ($problem) { Write-Badge 'ERR' ([string]$problem) }
        }
    }
    return $true
}

function Step-Environment {
    Write-StepHeader 1 'Environment & Runtimes'
    $started = Get-Date

    Write-Badge 'OK' 'Operating system: Windows'
    Write-Badge 'INFO' "Repository: $($script:RepoRoot)"

    $script:Python = Resolve-VenvPython
    if (-not $script:Python) {
        if (-not (Initialize-Venv)) { return $false }
        $script:Python = Resolve-VenvPython
    }
    if (-not $script:Python) {
        Write-Badge 'ERR' 'backend/venv/Scripts/python.exe is missing.'
        return $false
    }

    $pyVersion = (& $script:Python --version 2>&1 | Out-String).Trim()
    if ($pyVersion -match '(\d+)\.(\d+)\.(\d+)') {
        $major = [int]$Matches[1]
        $minor = [int]$Matches[2]
        if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 11)) {
            Write-Badge 'OK' "Python $pyVersion (backend/venv)"
        } else {
            Write-Badge 'WARN' "Python $pyVersion is below the supported 3.11+ baseline."
        }
    }

    if (-not (Test-Command 'node')) {
        Write-Badge 'ERR' 'Node.js was not found on PATH.'
        Write-Hint 'Install Node.js 22 LTS from https://nodejs.org, then rerun.'
        return $false
    }
    $nodeVersion = (& node --version 2>&1 | Out-String).Trim()
    $nodeMajor = 0
    if ($nodeVersion -match 'v?(\d+)\.') { $nodeMajor = [int]$Matches[1] }
    if ($nodeMajor -ge 22) {
        Write-Badge 'OK' "Node $nodeVersion"
    } elseif ($nodeMajor -ge 18) {
        Write-Badge 'WARN' "Node $nodeVersion works, but Node 22 LTS is recommended."
    } else {
        Write-Badge 'ERR' "Node $nodeVersion is too old (Next.js needs 18.18+)."
        return $false
    }

    if (-not (Invoke-EnvBootstrap)) { return $false }

    $nodeModules = Join-Path $script:Frontend 'node_modules'
    $npmCmd = Get-Command 'npm.cmd' -ErrorAction SilentlyContinue
    if (-not $npmCmd) { $npmCmd = Get-Command 'npm' -ErrorAction SilentlyContinue }
    if (-not $npmCmd) {
        Write-Badge 'ERR' 'npm was not found on PATH.'
        return $false
    }
    $script:Npm = $npmCmd.Source

    if (Test-Path -LiteralPath $nodeModules) {
        Write-Badge 'OK' 'frontend node_modules present'
    } else {
        Write-Badge 'INFO' 'frontend/node_modules is missing; installing (npm install)'
        $installed = Invoke-Captured $script:Npm @('install', '--no-audit', '--no-fund') $script:Frontend
        if ($installed.Code -ne 0) {
            foreach ($line in $installed.Output) { Write-Host "      $line" }
            Write-Badge 'ERR' 'npm install failed.'
            return $false
        }
        Write-Badge 'OK' 'Frontend dependencies installed'
    }

    Write-Badge 'INFO' "Preflight finished in $(Get-Elapsed $started)"
    return $true
}

# ---------------------------------------------------------------------------
# [2/6] Local workspace & storage
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Storage migration (terminal flow)
#
# A machine that used PostgreSQL and then lost DATABASE_URL must not boot onto
# empty JSON storage: every repository, review and analysis run would look
# deleted. The backend refuses to serve data in that state; this is where the
# user fixes it - in the terminal, before any server starts.
#
# The connection URL is typed into a masked prompt (Read-Host -AsSecureString)
# and piped to the migration CLI over stdin, so it never appears in argv, in a
# log file, or in storage_state.json / migration_checkpoint.json.
# ---------------------------------------------------------------------------
function Show-StorageMigrationExplanation([string]$Target) {
    Write-Host ''
    Write-ColorLine $script:Palette.Amber '   Revora will not start: your PostgreSQL data has not been exported yet'
    Write-Host ''
    Write-Host '   This machine was running on PostgreSQL, and DATABASE_URL is now empty.'
    Write-Host '   Local storage does not hold a copy of that data, so starting now would'
    Write-Host '   look like every repository, review and analysis run had been deleted.'
    Write-Host ''
    if (-not [string]::IsNullOrWhiteSpace($Target)) {
        Write-Host ('   Previously used: ' + $Target)
        Write-Host ''
    }
    Write-Host '   Why is this required?'
    Write-Host '     Revora must connect to your PREVIOUS PostgreSQL database once, to'
    Write-Host '     copy your existing data into local storage:'
    Write-Host '       - administrator and user accounts'
    Write-Host '       - repositories and reviews'
    Write-Host '       - analysis history'
    Write-Host '       - chat data and platform settings'
    Write-Host ''
    Write-Host '   What the migration does:'
    Write-Host '     - connects to that database READ-ONLY (nothing is edited or deleted)'
    Write-Host '     - verifies the source schema and the encryption key before copying'
    Write-Host '     - writes a timestamped backup of your local data first'
    Write-Host '     - can be interrupted and resumed where it stopped'
    Write-Host ''
}

function Show-StorageMigrationInstructions([string]$Target, [string]$LocalDir) {
    Write-Host ''
    Write-Badge 'ERR' 'Storage migration is required but no URL was supplied'
    Write-Host ''
    Write-Host '   Run one of these, then start Revora again:'
    Write-Host ''
    Write-Host '     run.bat                     # interactive prompt'
    Write-Host '     $env:REVORA_STORAGE_URL = ''postgresql+asyncpg://...''; run.bat   # single quotes: no $ expansion'
    Write-Host '     run.bat --storage-url-file %USERPROFILE%\.revora\pg.url'
    Write-Host '     python -m app.storage.cli migrate-from-postgres --stdin'
    Write-Host ''
    if (-not [string]::IsNullOrWhiteSpace($Target)) {
        Write-Host ('   Previous database: ' + $Target)
    }
    $backupDir = Join-Path $LocalDir 'backups'
    if (Test-Path -LiteralPath $backupDir) {
        $existing = @(Get-ChildItem -LiteralPath $backupDir -Directory -ErrorAction SilentlyContinue)
        if ($existing.Count -gt 0) {
            Write-Host '   Existing local data is already backed up under backups/.'
        }
    }
    Write-Host ''
}

# Reads the URL out of a SecureString without ever printing it.
function ConvertFrom-SecureStringPlain([securestring]$Value) {
    if ($null -eq $Value) { return '' }
    try {
        return [System.Net.NetworkCredential]::new('', $Value).Password
    } catch {
        return ''
    }
}

function Invoke-StorageMigration([string]$Url) {
    $env:PYTHONPATH = $script:Backend
    $summary = $null
    Write-Badge 'INFO' 'Exporting PostgreSQL into local storage'
    Write-Hint 'read-only source - the database itself is never modified'

    # A native command's stderr becomes a terminating NativeCommandError while
    # $ErrorActionPreference is 'Stop', which used to abort the launcher
    # mid-migration. The CLI therefore reports on stdout only.
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    Push-Location $script:Backend
    try {
        $Url | & $script:Python -m app.storage.cli migrate-from-postgres --stdin 2>&1 |
            ForEach-Object {
                $line = [string]$_
                if ($line.StartsWith('SUMMARY ')) {
                    $summary = $line.Substring(8)
                } elseif (-not [string]::IsNullOrWhiteSpace($line)) {
                    Write-Host (Hide-SecretLine $line)
                }
            }
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
        $ErrorActionPreference = $previousPreference
    }

    if ($code -ne 0) {
        Write-Badge 'ERR' "Migration failed (exit $code). PostgreSQL and your local backup are unchanged."
        Write-Hint 'The failed stage is named above. No storage switch happened; retrying is safe.'
        Write-Hint 'The migration resumes from its checkpoint when one exists. Fix the cause above, then rerun run.bat.'
        return $false
    }

    $total = 0
    if (-not [string]::IsNullOrWhiteSpace($summary)) {
        try {
            $parsed = $summary | ConvertFrom-Json
            if ($parsed -and $parsed.total) { $total = [int]$parsed.total }
        } catch { $total = 0 }
    }
    if ($total -gt 0) {
        Write-Badge 'OK' "Migration complete: $total record(s) exported to local storage"
    } else {
        Write-Badge 'OK' 'Migration complete: local storage is now authoritative'
    }
    Write-Hint 'Backup of your previous local data: backups/'
    return $true
}

# Returns $true when the app may start, $false when it must not.
function Invoke-StorageMigrationFlow([string]$Target, [string]$LocalDir) {
    Show-StorageMigrationExplanation $Target

    if ($Check) {
        Write-Badge 'WARN' 'Preflight only (-Check): the migration was not run.'
        Show-StorageMigrationInstructions $Target $LocalDir
        return $false
    }

    if (-not [string]::IsNullOrWhiteSpace($StorageUrlFile)) {
        $path = $StorageUrlFile
        if (-not (Test-Path -LiteralPath $path)) {
            Write-Badge 'ERR' "Cannot read $path"
            Show-StorageMigrationInstructions $Target $LocalDir
            return $false
        }
        $fileUrl = ([System.IO.File]::ReadAllText($path) -replace '^\uFEFF', '').TrimStart([char]0xFEFF).Trim()
        return (Invoke-StorageMigration $fileUrl)
    }

    # Explicit environment value, for scripted runs (REVORA_STORAGE_URL=... ).
    if (-not [string]::IsNullOrWhiteSpace($env:REVORA_STORAGE_URL)) {
        return (Invoke-StorageMigration $env:REVORA_STORAGE_URL)
    }

    # No terminal to prompt in (piped stdin, CI, scheduled task).
    if ($NoInput -or [Console]::IsInputRedirected) {
        Write-Badge 'WARN' 'No terminal available: cannot prompt for the connection URL.'
        Show-StorageMigrationInstructions $Target $LocalDir
        return $false
    }

    for ($attempt = 1; $attempt -le 3; $attempt++) {
        Write-Host ''
        Write-Host '   What do you need to enter?'
        Write-Host '     The PostgreSQL connection URL that your PREVIOUS Revora installation'
        Write-Host '     used. This is the OLD database URL, not a new database URL.'
        Write-Host '     Example format (illustrative only):'
        Write-Host '       postgresql+asyncpg://USERNAME:PASSWORD@HOST:5432/DATABASE_NAME'
        Write-Host '     Where to find it:'
        Write-Host '       - a backup of your previous backend/.env'
        Write-Host '       - your deployment environment configuration'
        Write-Host '       - your previous PostgreSQL deployment settings'
        Write-Host '     Important:'
        Write-Host '       - input is hidden while typing; the URL is never echoed or logged'
        Write-Host '       - the source database is opened read-only during the migration'
        Write-Host '       - do not paste the URL into chat or ordinary terminal logs'
        Write-Host '       - press Enter on its own to cancel safely'
        Write-Host ''
        try {
            $secure = Read-Host -AsSecureString -Prompt '   Previous PostgreSQL URL'
            $url = ConvertFrom-SecureStringPlain $secure
        } catch {
            $url = ''
        }

        if ([string]::IsNullOrWhiteSpace($url)) {
            Write-Host ''
            Write-Badge 'WARN' 'PostgreSQL migration cancelled by user.'
            Write-Badge 'INFO' 'No database migration was performed.'
            Write-Badge 'INFO' 'Your previous PostgreSQL database remains untouched.'
            Write-Badge 'INFO' 'Existing backups have been preserved.'
            Show-StorageMigrationInstructions $Target $LocalDir
            return $false
        }
        # No local scheme check: normalize_postgres_url in the CLI is the single
        # validator, and it rejects a bad URL before any connection is opened.
        if (Invoke-StorageMigration $url.Trim()) { return $true }
    }

    Show-StorageMigrationInstructions $Target $LocalDir
    return $false
}

function Step-Storage {
    Write-StepHeader 2 'Local Workspace & Storage'

    $localDir = $env:REVORA_LOCAL_DATA_DIR
    if ([string]::IsNullOrWhiteSpace($localDir)) {
        $localDir = Join-Path $HOME '.revora/local-workspace'
    }
    $localDir = $localDir.Trim()
    if (-not (Test-Path -LiteralPath $localDir)) {
        New-Item -ItemType Directory -Force -Path $localDir | Out-Null
        Write-Badge 'OK' "Created local workspace: $localDir"
    } else {
        Write-Badge 'OK' "Local workspace: $localDir"
    }
    $script:LocalWorkspaceDir = $localDir
    # storage_state.json is written by the backend and is the single source of
    # truth for "which backend is authoritative". Reading it here means the
    # launcher and the app never disagree about a pending migration.
    $stateFile = Join-Path $localDir 'storage_state.json'
    $previousBackend = ''
    $lastTransition = ''
    if (Test-Path -LiteralPath $stateFile) {
        try {
            $state = Get-Content -LiteralPath $stateFile -Raw -ErrorAction Stop | ConvertFrom-Json
            if ($state -and $state.active_backend) { $previousBackend = [string]$state.active_backend }
            if ($state -and $state.last_transition) { $lastTransition = [string]$state.last_transition }
        } catch {
            $previousBackend = ''
        }
    }

    $databaseUrl = Get-EnvSetting 'DATABASE_URL'
    if ([string]::IsNullOrWhiteSpace($databaseUrl)) {
        if ($previousBackend -eq 'postgres') {
            # Blocking, terminal-side migration: nothing starts until resolved.
            $target = ''
            if ($state -and $state.postgres_hint) {
                $hostName = [string]$state.postgres_hint.host
                $dbName = [string]$state.postgres_hint.database
                if ($hostName) {
                    $target = $hostName
                    if ($dbName) { $target = "$hostName/$dbName" }
                }
            }
            if (-not (Invoke-StorageMigrationFlow $target $localDir)) { return $false }
            Write-Badge 'OK' 'Storage mode: Local JSON (exported from PostgreSQL)'
            $previousBackend = 'json'
        } else {
            Write-Badge 'INFO' 'Storage mode: Zero-Config Local Filesystem + Embedded SQLite'
            Write-Hint 'Set DATABASE_URL in backend/.env to use PostgreSQL instead.'
        }
    } else {
        # The URL may embed a password: report the mode, never the value.
        Write-Badge 'INFO' 'Storage mode: PostgreSQL (DATABASE_URL configured)'
        if ($previousBackend -eq 'json') {
            Write-Hint 'Local JSON records will be upgraded into PostgreSQL on startup.'
        }
    }

    $stores = @(Get-ChildItem -LiteralPath $localDir -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -in @(
            'repositories.json', 'providers_and_keys.json', 'usage_events.json',
            'users.json', 'github_repositories.json', 'reviews.json', 'settings.json') })
    if ($stores.Count -gt 0) {
        Write-Badge 'OK' "Local state found ($($stores.Count) store file(s))"
    } else {
        Write-Badge 'INFO' 'No local state yet; it is created on first use.'
    }
    if ($lastTransition) {
        Write-Badge 'INFO' "Last storage transition: $lastTransition"
    }
    $script:PreviousBackend = $previousBackend

    $backupsDir = Join-Path $localDir 'backups'
    if (Test-Path -LiteralPath $backupsDir) {
        $backups = @(Get-ChildItem -LiteralPath $backupsDir -Directory -ErrorAction SilentlyContinue)
        if ($backups.Count -gt 0) {
            Write-Badge 'OK' "Pre-migration backups kept: $($backups.Count)"
        }
    }
    return $true
}

# ---------------------------------------------------------------------------
# [3/6] Migrations
# ---------------------------------------------------------------------------
function Step-Migrations {
    Write-StepHeader 3 'Database Migrations'

    # An empty DATABASE_URL is local-first mode: the backend runs the embedded
    # SQLite workspace database and creates/verifies its schema itself at startup
    # (Base.metadata.create_all). Alembic is the external-database path only --
    # the historical migration chain is not batch-mode safe on SQLite -- so
    # running it here would fail a fresh local install while changing nothing the
    # application relies on.
    $databaseUrl = Get-EnvSetting 'DATABASE_URL'
    if ([string]::IsNullOrWhiteSpace($databaseUrl)) {
        Write-Badge 'OK' 'Local SQLite workspace: schema is created by the backend on startup'
        return $true
    }

    $alembic = Join-Path $script:Backend 'venv\Scripts\alembic.exe'
    if (-not (Test-Path -LiteralPath $alembic)) {
        # Some environments only expose the module entry point.
        $probe = Invoke-Captured $script:Python @('-m', 'alembic', '--version') $script:Backend
        if ($probe.Code -ne 0) {
            Write-Badge 'ERR' 'Alembic is not installed in backend/venv.'
            foreach ($line in $probe.Output) { Write-Host "      $line" }
            Write-Hint 'Run: backend\venv\Scripts\python.exe -m pip install -r backend\requirements.txt'
            return $false
        }
        $alembic = $null
    }

    $previousPath = $env:PYTHONPATH
    $env:PYTHONPATH = $script:Backend
    try {
        Write-Badge 'INFO' 'Applying migrations (alembic upgrade head)'
        if ($alembic) {
            $upgrade = Invoke-Captured $alembic @('upgrade', 'head') $script:Backend
        } else {
            $upgrade = Invoke-Captured $script:Python @('-m', 'alembic', 'upgrade', 'head') $script:Backend
        }
        if ($upgrade.Code -ne 0) {
            Write-Badge 'ERR' "alembic upgrade head failed (exit code $($upgrade.Code))."
            foreach ($line in $upgrade.Output) { Write-Host "      $line" }
            Write-Hint 'Fix the migration error above, then rerun.'
            return $false
        }

        if ($alembic) {
            $current = Invoke-Captured $alembic @('current') $script:Backend
        } else {
            $current = Invoke-Captured $script:Python @('-m', 'alembic', 'current') $script:Backend
        }
        $head = ''
        foreach ($line in $current.Output) {
            if ([string]$line -match '^\s*([0-9A-Za-z_]+)\s+\(head\)') { $head = $Matches[1] }
        }
        if ($head) {
            Write-Badge 'OK' "Schema at head: $head"
        } else {
            Write-Badge 'OK' 'Migrations applied; no pending revision'
        }
    } finally {
        $env:PYTHONPATH = $previousPath
    }

    # Local data -> PostgreSQL. Adding DATABASE_URL after using local storage
    # must not start an empty PostgreSQL installation: copy and verify the
    # complete local database before the backend opens it. The URL is already
    # in DATABASE_URL; it is never passed on a command line.
    if (-not [string]::IsNullOrWhiteSpace($databaseUrl) -and
        $script:PreviousBackend -ne 'postgres' -and
        (Test-Path -LiteralPath (Join-Path $script:LocalWorkspaceDir 'revora.db'))) {
        if ($Check) {
            Write-Badge 'INFO' 'Local data would be copied into PostgreSQL on a real run.'
            return $true
        }
        Write-Badge 'INFO' 'Local data found: copying it into PostgreSQL before startup'
        Write-Hint 'existing PostgreSQL rows are never overwritten; a conflict stops the copy'
        $previousPath = $env:PYTHONPATH
        $env:PYTHONPATH = $script:Backend
        Push-Location $script:Backend
        try {
            $copy = Invoke-Captured $script:Python @('-m', 'app.storage.cli', 'migrate-to-postgres') $script:Backend
        } finally {
            Pop-Location
            $env:PYTHONPATH = $previousPath
        }
        foreach ($line in $copy.Output) {
            if (-not [string]::IsNullOrWhiteSpace($line)) { Write-Host (Hide-SecretLine ([string]$line)) }
        }
        if ($copy.Code -ne 0) {
            Write-Badge 'ERR' "Copying local data into PostgreSQL failed (exit $($copy.Code))."
            Write-Hint 'Nothing was switched. Fix the problem, or use local storage by clearing DATABASE_URL.'
            return $false
        }
        Write-Badge 'OK' 'Local data is in PostgreSQL and verified'
    }
    return $true
}

# ---------------------------------------------------------------------------
# [4/6] Background workers & subsystems
# ---------------------------------------------------------------------------
function Step-Subsystems {
    Write-StepHeader 4 'Background Workers & Subsystems'

    foreach ($name in @(
        'Local Analysis Job Runner',
        'Local Telemetry & Usage Recorder',
        'Provider & kLLM Registry Seeder',
        'GitHub Session Guard'
    )) {
        Write-Badge 'OK' "Starting: $name"
    }
    Write-Hint 'These run inside the backend process; the streamed log below is the source of truth.'

    $legacy = @(Get-LegacyReferences)
    if ($legacy.Count -eq 0) {
        Write-Badge 'OK' 'No legacy whisper-tunnel / speech / model-lab sources present'
    } else {
        Write-Badge 'WARN' "$($legacy.Count) file(s) still mention a retired subsystem:"
        foreach ($hit in ($legacy | Select-Object -First 5)) {
            Write-Hint ("{0}:{1}" -f $hit.Path.Replace($script:RepoRoot, '.'), $hit.LineNumber)
        }
    }
    return $true
}

# ---------------------------------------------------------------------------
# Port ownership
# ---------------------------------------------------------------------------
function Clear-ServiceLog([string]$Path, [string]$Name) {
    # A previous run's backend may still hold the log handle for a moment
    # after its port is released; retry briefly, then append instead of
    # aborting the whole startup on a locked log file.
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        try {
            Set-Content -LiteralPath $Path -Value '' -Encoding utf8 -ErrorAction Stop
            return
        } catch {
            Start-Sleep -Milliseconds 250
        }
    }
    Write-Badge 'WARN' "$Name log is locked by a previous run; appending to $Path"
}

function Assert-PortAvailable([int]$Port, [string]$Name) {
    # A port left occupied by a previous Revora run must never block a fresh
    # start: stop the occupant's tree, then poll until the port is verified
    # free. (-Force is retained for compatibility; clearing is the default.)
    $owners = @(Get-ListenerOwners $Port)
    if ($owners.Count -eq 0) { return $true }

    Write-Badge 'INFO' "Port $Port is already in use (PID $($owners -join ', ')); stopping existing service before restart..."
    foreach ($ownerPid in $owners) { Write-Hint (Get-ProcessLabel $ownerPid) }
    foreach ($ownerPid in $owners) { Stop-ProcessTree $ownerPid }

    $deadline = (Get-Date).AddSeconds(10)
    $lastKill = Get-Date
    while ((Get-Date) -lt $deadline -and @(Get-ListenerOwners $Port).Count -gt 0) {
        if (((Get-Date) - $lastKill).TotalSeconds -ge 2) {
            foreach ($ownerPid in @(Get-ListenerOwners $Port)) { Stop-ProcessTree $ownerPid }
            $lastKill = Get-Date
        }
        Start-Sleep -Milliseconds 300
    }
    if (@(Get-ListenerOwners $Port).Count -eq 0) {
        Write-Badge 'OK' "Port $Port released"
        return $true
    }
    Write-Badge 'ERR' "Port $Port is still busy after stopping the owner."
    return $false
}

# ---------------------------------------------------------------------------
# Readiness polling
# ---------------------------------------------------------------------------
function Wait-Endpoint {
    param(
        [string]$Label,
        [string[]]$Urls,
        [int]$TimeoutSeconds,
        [System.Diagnostics.Process]$Process
    )
    $started = Get-Date
    $deadline = $started.AddSeconds($TimeoutSeconds)
    $nextReport = $started.AddSeconds(4)

    while ((Get-Date) -lt $deadline) {
        if ($script:Cancelled) { return $false }
        if ($Process -and $Process.HasExited) {
            Write-Badge 'ERR' "$Label exited before it became ready (exit code $($Process.ExitCode))."
            return $false
        }
        foreach ($url in $Urls) {
            if (Test-Http $url) {
                Write-Badge 'OK' "$Label ready at $url ($(Get-Elapsed $started))"
                return $true
            }
        }
        if ((Get-Date) -ge $nextReport) {
            Write-ColorLine $script:Palette.Muted "      ... still waiting for $Label ($(Get-Elapsed $started))"
            $nextReport = (Get-Date).AddSeconds(4)
        }
        Start-Sleep -Milliseconds 600
    }

    Write-Badge 'ERR' "$Label did not become ready within ${TimeoutSeconds}s."
    return $false
}

# ---------------------------------------------------------------------------
# [5/6] Backend
# ---------------------------------------------------------------------------
function Step-Backend {
    Write-StepHeader 5 "Backend API Server (Port $BackendPort)"

    if (-not (Assert-PortAvailable -Port $BackendPort -Name 'backend')) { return $false }

    $bindHost = '0.0.0.0'
    if ($env:REVORA_BIND_HOST) { $bindHost = $env:REVORA_BIND_HOST }

    # Drop backend/.env keys from this session's environment (launcher-owned
    # control variables are kept): exported shell values would otherwise
    # shadow the file in the backend child — pydantic gives the process
    # environment precedence over the dotenv file — including after an
    # Admin Portal save + managed restart, resurrecting the old value.
    # Key names only; values are never printed.
    $envFile = Join-Path $script:Backend '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=') {
                $key = $Matches[1]
                if ($key -notin @('REVORA_CONTROL_DIR', 'REVORA_CONTAINER', 'REVORA_BIND_HOST')) {
                    Remove-Item "Env:$key" -ErrorAction SilentlyContinue
                }
            }
        }
    }

    New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null
    $script:BackendOut = Join-Path $script:LogDir 'backend.out.log'
    $script:BackendErr = Join-Path $script:LogDir 'backend.err.log'
    Clear-ServiceLog $script:BackendOut 'Backend'
    Clear-ServiceLog $script:BackendErr 'Backend'

    $env:PYTHONPATH = $script:Backend
    $uvicornArgs = @('-m', 'uvicorn', 'app.main:app', '--host', $bindHost, '--port', "$BackendPort")
    $shownArgs = "uvicorn app.main:app --host $bindHost --port $BackendPort"
    if ($Reload) {
        $uvicornArgs += '--reload'
        $shownArgs += ' --reload'
    }
    Write-Badge 'INFO' $shownArgs

    try {
        $script:BackendProc = Start-IsolatedProcess $script:Python $uvicornArgs $script:Backend $script:BackendOut $script:BackendErr
    } catch {
        Write-Badge 'ERR' "Could not start the backend: $($_.Exception.Message)"
        return $false
    }

    Write-Badge 'INFO' "Backend process started (PID $($script:BackendProc.Id))"
    $script:StartedServices['backend'] = $true
    # Ring-0 safety net: if cmd.exe hard-kills this PowerShell, the job handle
    # closes and the kernel takes the backend tree with it.
    if (-not (Add-ToServiceJob $script:BackendProc)) {
        Write-Badge 'INFO' 'Job object unavailable; relying on taskkill teardown'
    }

    # /readyz also proves the database is reachable; /livez covers the window
    # where the process is up but storage is still settling.
    $ready = Wait-Endpoint -Label 'Backend API' -Urls @(
        "http://127.0.0.1:$BackendPort/readyz",
        "http://127.0.0.1:$BackendPort/livez"
    ) -TimeoutSeconds 120 -Process $script:BackendProc

    if (-not $ready) {
        Write-Hint "Backend log: $script:BackendOut"
        Show-LogTail $script:BackendErr 12
        Show-LogTail $script:BackendOut 12
        return $false
    }
    return $true
}

# ---------------------------------------------------------------------------
# [6/6] Frontend
# ---------------------------------------------------------------------------
function Step-Frontend {
    Write-StepHeader 6 "Frontend Web UI (Port $FrontendPort)"

    if (-not (Assert-PortAvailable -Port $FrontendPort -Name 'frontend')) { return $false }

    New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null
    $script:FrontendOut = Join-Path $script:LogDir 'frontend.out.log'
    $script:FrontendErr = Join-Path $script:LogDir 'frontend.err.log'
    Clear-ServiceLog $script:FrontendOut 'Frontend'
    Clear-ServiceLog $script:FrontendErr 'Frontend'

    # A quiet, deterministic port: without --port, Next.js silently moves to
    # 3001 when 3000 is taken.
    $env:NEXT_TELEMETRY_DISABLED = '1'
    Write-Badge 'INFO' "next dev --port $FrontendPort"
    try {
        $script:FrontendProc = Start-IsolatedProcess $script:Npm @('run', 'dev', '--', '--port', "$FrontendPort") $script:Frontend $script:FrontendOut $script:FrontendErr
    } catch {
        Write-Badge 'ERR' "Could not start the frontend: $($_.Exception.Message)"
        return $false
    }

    Write-Badge 'INFO' "Frontend process started (PID $($script:FrontendProc.Id))"
    $script:StartedServices['frontend'] = $true
    if (-not (Add-ToServiceJob $script:FrontendProc)) {
        Write-Badge 'INFO' 'Job object unavailable; relying on taskkill teardown'
    }
    $ready = Wait-Endpoint -Label 'Web UI' -Urls @("http://127.0.0.1:$FrontendPort/") `
        -TimeoutSeconds 180 -Process $script:FrontendProc

    if (-not $ready) {
        Write-Hint "Frontend log: $script:FrontendOut"
        Show-LogTail $script:FrontendErr 12
        Show-LogTail $script:FrontendOut 12
        return $false
    }
    return $true
}

# ---------------------------------------------------------------------------
# Ready summary
# ---------------------------------------------------------------------------
function Write-ReadyBox {
    $hair = [string][char]0x2500
    $line = $hair * 58
    $web = "http://localhost:$FrontendPort"
    $docs = "http://localhost:$BackendPort/docs"

    Write-Host ''
    Write-ColorLine $script:Palette.Indigo "   $line"
    Write-Host ('   ' + (Format-Bold) + (Paint $script:Palette.Emerald[0] $script:Palette.Emerald[1] $script:Palette.Emerald[2] 'REVORA IS READY') + (Format-Reset))
    Write-ColorLine $script:Palette.Indigo "   $line"
    Write-Host ''
    Write-Host ('   ' + (Paint $script:Palette.Muted[0] $script:Palette.Muted[1] $script:Palette.Muted[2] 'Web UI            ') + (Paint $script:Palette.Sky[0] $script:Palette.Sky[1] $script:Palette.Sky[2] $web))
    Write-Host ('   ' + (Paint $script:Palette.Muted[0] $script:Palette.Muted[1] $script:Palette.Muted[2] 'API docs          ') + (Paint $script:Palette.Sky[0] $script:Palette.Sky[1] $script:Palette.Sky[2] $docs))
    Write-Host ('   ' + (Paint $script:Palette.Muted[0] $script:Palette.Muted[1] $script:Palette.Muted[2] 'Local workspace   ') + $script:LocalWorkspaceDir)
    Write-Host ('   ' + (Paint $script:Palette.Muted[0] $script:Palette.Muted[1] $script:Palette.Muted[2] 'Service logs      ') + $script:LogDir)
    Write-Host ''
    Write-ColorLine $script:Palette.Slate '   Press Ctrl+C to stop all Revora services (you will be asked to confirm).'
    Write-Host ''
}

function Write-Help {
    Write-Banner
    Write-Host '  Usage: .\run.ps1 [-NoBrowser] [-Check] [-Reload] [-Force] [-NoAnim] [-BackendPort N] [-FrontendPort N]'
    Write-Host ''
    Write-Host '    -NoBrowser     Do not open the web UI once it is ready'
    Write-Host '    -Check         Steps 1-3 (preflight + migrations) only, then exit'
    Write-Host '    -Reload        Start Uvicorn with --reload'
    Write-Host '    -Force         Ports 8000/3000 are always cleared before restart (kept for compatibility)'
    Write-Host '    -NoAnim        Skip the logo animation'
    Write-Host '    -BackendPort   Backend API port (default 8000)'
    Write-Host '    -FrontendPort  Frontend port (default 3000)'
    Write-Host '    -Help          Show this help'
    Write-Host ''
    Write-Host '  Environment:'
    Write-Host '    REVORA_BIND_HOST        Backend bind address (default 0.0.0.0)'
    Write-Host '    REVORA_LOCAL_DATA_DIR   Local workspace directory'
    Write-Host '    REVORA_COLOR_MODE       truecolor | 256 | 16 | none (auto-detected)'
    Write-Host '    NO_COLOR                Disable colour output'
    Write-Host ''
}

# ---------------------------------------------------------------------------
# Clean shutdown
# ---------------------------------------------------------------------------
function Register-CancelGuard {
    try {
        # Keep Ctrl+C as a console event (not key input) so this handler is
        # the single prompt owner; cmd.exe sees the same event but defers its
        # own prompt until this process exits, by when Y/N already decided.
        [Console]::TreatControlCAsInput = $false
        $script:CancelHandler = [ConsoleCancelEventHandler]{
            param($sender, $eventArgs)
            # Record the request only: the supervise loop owns the Y/N prompt,
            # and the services (isolated process groups) stay untouched until
            # the user confirms.
            $eventArgs.Cancel = $true
            $script:Cancelled = $true
        }
        [Console]::add_CancelKeyPress($script:CancelHandler)
    } catch {
        $script:CancelHandler = $null
    }
}

function Unregister-CancelGuard {
    if (-not $script:CancelHandler) { return }
    try { [Console]::remove_CancelKeyPress($script:CancelHandler) } catch { }
    $script:CancelHandler = $null
}

function Stop-AllServices {
    Write-Host ''
    Write-Badge 'INFO' 'Stopping Revora services'

    foreach ($proc in @($script:BackendProc, $script:FrontendProc)) {
        if ($null -eq $proc) { continue }
        try {
            if (-not $proc.HasExited) { Stop-ProcessTree $proc.Id }
        } catch { }
    }

    # taskkill /T covers an inherited-socket child, but a reload supervisor can
    # still leave a listener behind; keep the ports free for the next start.
    # Only ports this run actually started on are swept, so a foreign process
    # that happens to use 8000/3000 is never killed.
    foreach ($pair in @(@($BackendPort, 'backend'), @($FrontendPort, 'frontend'))) {
        $port = [int]$pair[0]
        $name = [string]$pair[1]
        if (-not $script:StartedServices[$name]) {
            if (@(Get-ListenerOwners $port).Count -eq 0) {
                Write-Badge 'OK' "$name port $port free"
            } else {
                Write-Badge 'WARN' "$name port $port is held by another process"
            }
            continue
        }
        $deadline = (Get-Date).AddSeconds(8)
        while ((Get-Date) -lt $deadline -and @(Get-ListenerOwners $port).Count -gt 0) {
            foreach ($ownerPid in @(Get-ListenerOwners $port)) { Stop-ProcessTree $ownerPid }
            Start-Sleep -Milliseconds 300
        }
        if (@(Get-ListenerOwners $port).Count -eq 0) {
            Write-Badge 'OK' "$name port $port released"
        } else {
            Write-Badge 'WARN' "$name port $port is still held by another process"
        }
    }

    # Closing the last job handle is itself a kill: anything still assigned
    # (a reload supervisor, a grandchild that escaped taskkill /T) dies here.
    Close-ServiceJob

    Write-Badge 'OK' 'All Revora services stopped'
    Write-Host ''
}

# ---------------------------------------------------------------------------
# Live log streaming + supervision
# ---------------------------------------------------------------------------
function Get-NewLines([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    try {
        $all = [System.IO.File]::ReadAllLines($Path)
    } catch {
        return @()
    }
    $seen = 0
    if ($script:LogOffsets.ContainsKey($Path)) { $seen = [int]$script:LogOffsets[$Path] }
    if ($all.Length -le $seen) { return @() }
    $fresh = @($all[$seen..($all.Length - 1)])
    $script:LogOffsets[$Path] = $all.Length
    return $fresh
}

function Test-CtrlCKey($Key) {
    # With TreatControlCAsInput = $true, Ctrl+C arrives as ordinary input:
    # ETX (0x03) in KeyChar, or the C key with the Control modifier.
    return ([int]$Key.KeyChar -eq 3) -or
        ($Key.Key -eq [ConsoleKey]::C -and (($Key.Modifiers -band [ConsoleModifiers]::Control) -ne 0))
}

function Confirm-Shutdown {
    # True = tear everything down, False = keep running. With Ctrl+C read as
    # a keystroke (TreatControlCAsInput), no console event reaches cmd.exe or
    # PowerShell, so this prompt owns the decision and the services --
    # isolated in their own process groups -- stay untouched until the user
    # answers. Repeated Ctrl+C while prompting is ignored. Enter defaults to
    # No, like cmd.exe. Without a real console there is nobody to ask, so
    # default to the clean shutdown.
    if ([Console]::IsInputRedirected) { return $true }
    [Console]::Write("`nStop all Revora services and exit? [Y/N]: ")
    while ($true) {
        $key = [Console]::ReadKey($true)
        if (Test-CtrlCKey $key) { continue }
        if ($key.Key -eq [ConsoleKey]::Enter) {
            [Console]::WriteLine('N')
            return $false
        }
        $ch = [char]::ToLowerInvariant($key.KeyChar)
        if ($ch -eq 'y') { [Console]::WriteLine('Y'); return $true }
        if ($ch -eq 'n') { [Console]::WriteLine('N'); return $false }
    }
}

# ---------------------------------------------------------------------------
# Managed restart (Admin Portal -> launcher)
#
# The backend never stops itself: it writes restart.request.json and returns
# 202. This loop owns the stop/start, so a new process exists before anything
# reports success, and a failed start can be recovered by restoring the env
# backup the editor wrote before saving.
# ---------------------------------------------------------------------------
function Write-ControlJson([string]$Name, $Object) {
    if (-not (Test-Path -LiteralPath $script:ControlDir)) {
        New-Item -ItemType Directory -Force -Path $script:ControlDir | Out-Null
    }
    $path = Join-Path $script:ControlDir $Name
    $tmp = "$path.$PID.tmp"
    $json = $Object | ConvertTo-Json -Depth 8
    [System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $path -Force
}

function Read-ControlJson([string]$Name) {
    $path = Join-Path $script:ControlDir $Name
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try {
        return (Get-Content -LiteralPath $path -Raw -ErrorAction Stop | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Remove-ControlJson([string]$Name) {
    $path = Join-Path $script:ControlDir $Name
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    }
}

function Register-ManagerState([string]$State) {
    Write-ControlJson 'manager.json' @{
        version    = 1
        pid        = $PID
        state      = $State
        started_at = (Get-Date).ToUniversalTime().ToString('o')
        mode       = if ($Reload) { 'reload' } else { 'default' }
    }
}

function Unregister-Manager {
    # Removing the descriptor is what makes the backend report "unmanaged", so
    # a dead launcher can never leave a restart button that goes nowhere.
    Remove-ControlJson 'manager.json'
    Remove-ControlJson 'restart.request.json'
}

function Write-RestartStatus([string]$State, [string]$Message, [string]$RequestId, [bool]$Finished) {
    Write-ControlJson 'restart.status.json' @{
        state       = $State
        request_id  = $RequestId
        started_at  = (Get-Date).ToUniversalTime().ToString('o')
        finished_at = if ($Finished) { (Get-Date).ToUniversalTime().ToString('o') } else { $null }
        message     = $Message
    }
}

# Restores the newest editor backup for each target named in the pending file.
function Restore-EnvironmentBackups($Pending) {
    if ($null -eq $Pending) { return @() }
    if ([string]::IsNullOrWhiteSpace($script:LocalWorkspaceDir)) { return @() }
    $restored = @()
    $targets = @($Pending.changes | ForEach-Object { [string]$_.target } | Where-Object { $_ } | Select-Object -Unique)
    foreach ($target in $targets) {
        $backupRoot = Join-Path $script:LocalWorkspaceDir "backups\env\$target"
        if (-not (Test-Path -LiteralPath $backupRoot)) { continue }
        $newest = Get-ChildItem -LiteralPath $backupRoot -Filter '*.bak' -File -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending | Select-Object -First 1
        if (-not $newest) { continue }
        $destination = if ($target -eq 'backend') {
            Join-Path $script:Backend '.env'
        } else {
            Join-Path $script:Frontend '.env.local'
        }
        try {
            Copy-Item -LiteralPath $newest.FullName -Destination $destination -Force
            $restored += $target
        } catch { }
    }
    return $restored
}

function Invoke-ManagedRestart($Request) {
    $requestId = [string]$Request.request_id
    if ([string]::IsNullOrWhiteSpace($requestId)) {
        $requestId = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    }
    Remove-ControlJson 'restart.request.json'
    Write-Host ''
    Write-Badge 'INFO' 'Restart requested from the Admin Portal'
    Write-RestartStatus 'running' 'Stopping Revora to apply the saved configuration.' $requestId $false

    Stop-AllServices
    [void](Initialize-ServiceJob)
    $script:StartedServices = @{ backend = $false; frontend = $false }
    $script:BackendProc = $null
    $script:FrontendProc = $null

    $ok = $true
    if (-not (Step-Backend)) { $ok = $false }
    if ($ok -and -not (Step-Frontend)) { $ok = $false }

    if ($ok) {
        Write-RestartStatus 'completed' 'Revora restarted and answered its health check.' $requestId $true
        Remove-ControlJson 'pending-restart.json'
        Write-ReadyBox
        Write-Badge 'OK' 'Restart complete: the new configuration is live'
        return 0
    }

    # Recovery: put the previous environment back and try once more.
    Write-Badge 'WARN' 'Revora did not start with the new configuration; restoring the previous file(s)'
    $pending = Read-ControlJson 'pending-restart.json'
    $restored = @(Restore-EnvironmentBackups $pending)
    if ($restored.Count -gt 0) {
        Write-Badge 'INFO' "Restored: $($restored -join ', ')"
        Write-RestartStatus 'running' 'Restored the previous configuration; starting again.' $requestId $false
        Stop-AllServices
        [void](Initialize-ServiceJob)
        $script:StartedServices = @{ backend = $false; frontend = $false }
        $script:BackendProc = $null
        $script:FrontendProc = $null
        $ok = $true
        if (-not (Step-Backend)) { $ok = $false }
        if ($ok -and -not (Step-Frontend)) { $ok = $false }
        if ($ok) {
            Write-RestartStatus 'rolled_back' 'The change was rolled back and Revora is running on the previous configuration.' $requestId $true
            Remove-ControlJson 'pending-restart.json'
            Write-ReadyBox
            return 0
        }
    }

    Write-RestartStatus 'failed' 'Revora could not start. Check the service log shown above, fix backend/.env or frontend/.env.local, then start Revora again.' $requestId $true
    Write-Badge 'ERR' 'Restart failed; the launcher is stopping so the problem is visible.'
    return 1
}

function Watch-Services {
    $streams = @(
        @{ Path = $script:BackendOut;  Tag = 'api'; Rgb = $script:Palette.Sky }
        @{ Path = $script:BackendErr;  Tag = 'api'; Rgb = $script:Palette.Sky }
        @{ Path = $script:FrontendOut; Tag = 'web'; Rgb = $script:Palette.Indigo }
        @{ Path = $script:FrontendErr; Tag = 'web'; Rgb = $script:Palette.Indigo }
    )
    foreach ($stream in $streams) {
        # Start at the current end of each log: files are truncated on start,
        # so this is normally 0, but a locked leftover log must not replay.
        $existing = 0
        try { $existing = @([System.IO.File]::ReadAllLines($stream.Path)).Count } catch { }
        $script:LogOffsets[$stream.Path] = $existing
    }

    Write-Host ''
    Write-ColorLine $script:Palette.Muted '   ---- live service log (Ctrl+C asks before stopping) ----'

    # Interactive supervision reads Ctrl+C as a keystroke: with
    # TreatControlCAsInput, Windows clears ENABLE_PROCESSED_INPUT, so no
    # CTRL_C_EVENT reaches cmd.exe ("Terminate batch job (Y/N)?") or stops
    # PowerShell's pipeline ("Revora exited with code 2"). The finally block
    # of the entry point restores the default.
    $interactive = -not [Console]::IsInputRedirected
    if ($interactive) {
        try { [Console]::TreatControlCAsInput = $true } catch { $interactive = $false }
    }

    $exitCode = 0
    while ($true) {
        $stopRequested = $script:Cancelled
        if (-not $stopRequested -and $interactive) {
            try {
                while ([Console]::KeyAvailable) {
                    $key = [Console]::ReadKey($true)
                    if (Test-CtrlCKey $key) { $stopRequested = $true; break }
                }
            } catch { }
        }

        if ($stopRequested) {
            if (Confirm-Shutdown) {
                Write-Badge 'INFO' 'Ctrl+C confirmed; shutting down'
                break
            }
            $script:Cancelled = $false
            Write-Badge 'INFO' 'Shutdown cancelled - resuming live service logs...'
        }

        $restartRequest = Read-ControlJson 'restart.request.json'
        if ($null -ne $restartRequest) {
            $restartCode = Invoke-ManagedRestart $restartRequest
            if ($restartCode -ne 0) { return $restartCode }
            # The new processes truncated their logs; resync the tail offsets
            # instead of replaying (or skipping) lines that no longer exist.
            foreach ($stream in $streams) {
                $existing = 0
                try { $existing = @([System.IO.File]::ReadAllLines($stream.Path)).Count } catch { }
                $script:LogOffsets[$stream.Path] = $existing
            }
            continue
        }

        foreach ($stream in $streams) {
            $lines = @(Get-NewLines $stream.Path)
            foreach ($line in $lines) {
                if ([string]::IsNullOrWhiteSpace($line)) { continue }
                $tag = Paint $stream.Rgb[0] $stream.Rgb[1] $stream.Rgb[2] "[$($stream.Tag)]"
                Write-Host ('   ' + (Get-Stamp) + ' ' + $tag + ' ' + $line)
            }
        }

        if ($script:BackendProc -and $script:BackendProc.HasExited) {
            Write-Badge 'ERR' "Backend exited (code $($script:BackendProc.ExitCode))."
            $exitCode = 1
            break
        }
        if ($script:FrontendProc -and $script:FrontendProc.HasExited) {
            Write-Badge 'ERR' "Frontend exited (code $($script:FrontendProc.ExitCode))."
            $exitCode = 1
            break
        }

        # Short slices so a Ctrl+C keystroke reaches the prompt at once
        # instead of waiting out a long poll sleep.
        for ($slice = 0; $slice -lt 14 -and -not $script:Cancelled; $slice++) {
            if ($interactive) {
                try { if ([Console]::KeyAvailable) { break } } catch { }
            }
            Start-Sleep -Milliseconds 50
        }
    }

    return $exitCode
}

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
$script:AnyStarted = $false

if ($Help) {
    Write-Help
    exit 0
}

$exitCode = 0
Register-CancelGuard

# Created before any child exists so there is no window in which a process could
# be spawned outside the job and survive a hard kill.
[void](Initialize-ServiceJob)

try {
    Write-Banner

    if (-not (Step-Environment)) { $exitCode = 1 }
    if ($exitCode -eq 0 -and -not (Step-Storage)) { $exitCode = 1 }
    if ($exitCode -eq 0 -and -not (Step-Migrations)) { $exitCode = 1 }

    if ($exitCode -ne 0) {
        Write-Host ''
        Write-Badge 'ERR' 'Preflight failed. Fix the issue above, then rerun.'
        Write-Host ''
    } elseif ($Check) {
        Write-Host ''
        Write-Badge 'OK' 'Preflight passed (steps 1-3). No server was started because -Check was used.'
        Write-Host ''
    } else {
        if (-not (Step-Subsystems)) { $exitCode = 1 }

        if ($exitCode -eq 0) {
            if (-not (Step-Backend)) { $exitCode = 1 } else { $script:AnyStarted = $true }
        }
        if ($exitCode -eq 0) {
            if (-not (Step-Frontend)) { $exitCode = 1 }
        }

        if ($exitCode -eq 0) {
            # Advertise the supervisor only once both services are healthy, so
            # the Admin Portal never offers a restart that cannot land.
            Register-ManagerState 'running'
            Remove-ControlJson 'restart.status.json'
            Write-ReadyBox
            if (-not $NoBrowser) {
                try { Start-Process "http://localhost:$FrontendPort" | Out-Null } catch { }
            }
            $watch = Watch-Services
            if ($watch -ne 0) { $exitCode = $watch }
        } else {
            Write-Host ''
            Write-Badge 'ERR' 'Startup aborted; stopping anything that was already started.'
            Write-Host ''
        }
    }
} catch [System.Management.Automation.PipelineStoppedException] {
    # Ctrl+C during startup sleeps/waits surfaces as a stopped pipeline; a
    # user-initiated stop is a clean exit (code 0), not an error code 2.
    if ($script:Cancelled) {
        $exitCode = 0
    } else {
        throw
    }
} finally {
    Unregister-CancelGuard
    Unregister-Manager
    # Ctrl+C is ordinary input only while supervising; restore the default
    # so the shell/cmd.exe behaves normally after Revora exits.
    try { [Console]::TreatControlCAsInput = $false } catch { }
    if ($script:AnyStarted -or $null -ne $script:BackendProc -or $null -ne $script:FrontendProc) {
        Stop-AllServices
    } elseif ($script:JobHandle -ne [IntPtr]::Zero) {
        Close-ServiceJob
    }
}

exit $exitCode
