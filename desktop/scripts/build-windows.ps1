<#
.SYNOPSIS
  Build the Revora Cloud desktop Windows installer (MSI) with the pinned Pake CLI.

.DESCRIPTION
  Runs the Pake CLI from desktop/vendor/Pake (built by bootstrap-pake.ps1) with
  --json against desktop/config/revora-app.json. Success is decided ONLY by the
  Pake exit code, the JSON result, and the verified existence of every reported
  output. Logs go to desktop/logs, checksums to desktop/checksums, installers to
  installers/windows.

  This script never builds Pake's dependencies from a cold checkout: run
  desktop/scripts/bootstrap-pake.ps1 first (the GitHub workflow does).

  Exit codes: 0 success; 2 invalid input; 3 build failure; 4 missing
  environment/prerequisites; 1 unexpected.

.PARAMETER Target
  Windows target architecture: x64 (default) or arm64.

.PARAMETER KeepBinary
  Also emit the standalone executable (--keep-binary). Off by default.

.PARAMETER WindowsToolchain
  msvc (default, needs VS Build Tools) or gnu (MinGW/MSYS2, x64 only).
#>
[CmdletBinding()]
param(
    [ValidateSet("x64", "arm64")][string]$Target = "x64",
    [switch]$KeepBinary,
    [ValidateSet("msvc", "gnu")][string]$WindowsToolchain = "msvc"
)

# NOTE: deliberately "Continue" -- Windows PowerShell 5.1 turns native-command
# stderr into terminating errors under "Stop". Every native exit code is
# checked explicitly below.
$ErrorActionPreference = "Continue"

function Fail([string]$Message, [int]$Code) {
    Write-Host "BUILD FAILED: $Message" -ForegroundColor Red
    exit $Code
}
function Info([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

# ---------- Paths ----------
$ScriptsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DesktopDir = Split-Path -Parent $ScriptsDir
$RepoRoot = Split-Path -Parent $DesktopDir
$VendorPake = Join-Path $DesktopDir "vendor\Pake"
$CliJs = Join-Path $VendorPake "dist\cli.js"
$RevisionFile = Join-Path $DesktopDir "config\pake-revision.txt"
$Config = Join-Path $DesktopDir "config\revora-app.json"
$Icon = Join-Path $DesktopDir "icons\revora.ico"
$ChecksumScript = Join-Path $ScriptsDir "generate-checksums.py"
$OutDir = Join-Path $RepoRoot "installers\windows"
$LogDir = Join-Path $DesktopDir "logs"
$ChecksumDir = Join-Path $DesktopDir "checksums"
$LogFile = Join-Path $LogDir "build-windows-$Target.log"
$ErrFile = Join-Path $LogDir "build-windows-$Target.stderr.log"
$JsonFile = Join-Path $LogDir "build-windows-$Target.result.json"

foreach ($d in @($OutDir, $LogDir, $ChecksumDir)) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
"" | Out-File -FilePath $LogFile -Encoding utf8
function Log([string]$Line) {
    Write-Host $Line
    $Line | Out-File -FilePath $LogFile -Encoding utf8 -Append
}

# ---------- Pinned inputs ----------
$values = @{}
foreach ($line in Get-Content $RevisionFile) {
    if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
    $idx = $line.IndexOf('=')
    $values[$line.Substring(0, $idx).Trim()] = $line.Substring($idx + 1).Trim()
}
$Pin = $values['revision']
$NodeMin = $values['node_min_version']
if (-not $Pin) { Fail "No revision pin in $RevisionFile" 4 }

# ---------- Prerequisites ----------
Info "Checking prerequisites"
foreach ($cmd in @("git", "node", "python")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Fail "Required tool not found on PATH: $cmd" 4
    }
}
$nodeVersion = (& node --version).Trim().TrimStart("v")
Log "node $nodeVersion"
if ([version]$nodeVersion -lt [version]$NodeMin) { Fail "Node.js >= $NodeMin required (found $nodeVersion)." 4 }

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    $toolchainBin = Get-ChildItem "$env:USERPROFILE\.rustup\toolchains\*\bin\cargo.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($toolchainBin) {
        $env:PATH = "$($toolchainBin.DirectoryName);$env:PATH"
        Log "cargo not on PATH; prepended $($toolchainBin.DirectoryName)"
    }
}
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Fail "Rust/Cargo not found. Install with rustup (https://www.rust-lang.org/tools/install), Rust >= 1.85." 4
}
Log "cargo $(& cargo --version)"

if ($WindowsToolchain -eq "msvc") {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $vsPath = $null
    if (Test-Path $vswhere) {
        $vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    }
    if (-not $vsPath) {
        Fail "Visual Studio Build Tools with 'Desktop development with C++' not detected (vswhere + VC.Tools.x86.x64). Install it, or retry with -WindowsToolchain gnu if you have MSYS2." 4
    }
    Log "Visual Studio Build Tools: $vsPath"
}

# ---------- Vendored Pake ----------
if (-not (Test-Path $VendorPake)) {
    Fail "Pake source missing at $VendorPake. Run desktop\scripts\bootstrap-pake.ps1 first." 4
}
if (-not (Test-Path $CliJs)) {
    Fail "Pake CLI not built at $CliJs. Run desktop\scripts\bootstrap-pake.ps1 first." 4
}
$vendorHead = (& git -C $VendorPake rev-parse HEAD | Out-String).Trim()
if ($vendorHead -ne $Pin) {
    Fail "Pake checkout is at $vendorHead, expected pin $Pin. Run bootstrap-pake.ps1 -Force." 4
}
$vendorBefore = (& git -C $VendorPake status --porcelain | Out-String).Trim()
$vendorCleanBefore = [string]::IsNullOrWhiteSpace($vendorBefore)
Log "Pake revision: $vendorHead"
Log "pake-cli (vendored) $(& node $CliJs --version)"

if (-not (Test-Path $Config)) { Fail "Config not found: $Config" 2 }
if (-not (Test-Path $Icon)) { Fail "Windows icon not found: $Icon (run make-icons.py first)." 2 }

# ---------- Seed the WiX toolset cache (Tauri downloader workaround) ----------
# Tauri's bundler downloads WiX 3.14 itself and caches it at
# %LOCALAPPDATA%\tauri\WixTools-3.14.1. On some networks its internal downloader
# times out even though the same URL downloads fine with curl, so seed the cache
# directly. The zip is verified against the bundler's pinned SHA-256 first.
$wixDir = Join-Path $env:LOCALAPPDATA "tauri\WixTools-3.14.1"
$wixRequired = @("candle.exe", "candle.exe.config", "darice.cub", "light.exe", "light.exe.config",
    "wconsole.dll", "winterop.dll", "wix.dll", "WixUIExtension.dll", "WixUtilExtension.dll")
$wixMissing = $wixRequired | Where-Object { -not (Test-Path (Join-Path $wixDir $_)) }
if ($wixMissing) {
    Info "WiX toolset cache incomplete ($wixDir); seeding it directly"
    $wixZip = Join-Path $env:TEMP "wix314-binaries.zip"
    $wixUrl = "https://github.com/wixtoolset/wix3/releases/download/wix3141rtm/wix314-binaries.zip"
    $wixSha256 = "6ac824e1642d6f7277d0ed7ea09411a508f6116ba6fae0aa5f2c7daa2ff43d31"
    $seeded = $false
    try {
        if (-not (Test-Path $wixZip) -or ((Get-FileHash -Algorithm SHA256 $wixZip).Hash.ToLower() -ne $wixSha256)) {
            if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
                & curl.exe -L --retry 3 --retry-delay 5 --connect-timeout 30 -o $wixZip $wixUrl *>> $LogFile
            } else {
                Invoke-WebRequest -Uri $wixUrl -OutFile $wixZip -UseBasicParsing -TimeoutSec 900
            }
        }
        if (((Get-FileHash -Algorithm SHA256 $wixZip).Hash.ToLower()) -eq $wixSha256) {
            New-Item -ItemType Directory -Force -Path $wixDir | Out-Null
            Expand-Archive -Path $wixZip -DestinationPath $wixDir -Force
            $seeded = -not ($wixRequired | Where-Object { -not (Test-Path (Join-Path $wixDir $_)) })
        } else {
            Log "WARNING: WiX zip SHA-256 mismatch; not seeding cache."
        }
    } catch {
        Log "WARNING: WiX cache seeding failed ($($_.Exception.Message)); the bundler will try its own download."
    }
    if ($seeded) { Log "WiX toolset cache seeded: $wixDir" }
}

$wvKey = "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
if (Test-Path $wvKey) {
    Log "WebView2 runtime present: $((Get-ItemProperty $wvKey).pv)"
} else {
    Log "WARNING: WebView2 runtime not detected on this machine (build still possible; end-user machines get it via the installer)."
}

# ---------- Build the app ----------
Info "Building Revora Cloud Desktop for Windows ($Target)"
$cliArgs = @($CliJs, "--config", $Config, "--icon", $Icon, "--targets", $Target,
    "--windows-toolchain", $WindowsToolchain, "--json")
if ($KeepBinary) { $cliArgs += "--keep-binary" }
Log "node $($cliArgs -join ' ')"

Push-Location $OutDir
try {
    $stdout = & node @cliArgs 2> $ErrFile | Out-String
    $exitCode = $LASTEXITCODE
} finally { Pop-Location }

$stdout.Trim() | Out-File -FilePath $JsonFile -Encoding utf8
Get-Content $ErrFile -ErrorAction SilentlyContinue | Out-File -FilePath $LogFile -Encoding utf8 -Append

if ($exitCode -ne 0) {
    Log "Pake exited with code $exitCode. Stderr tail:"
    Get-Content $ErrFile -Tail 30 -ErrorAction SilentlyContinue | ForEach-Object { Log $_ }
    exit $exitCode
}

try {
    $result = $stdout | ConvertFrom-Json
} catch {
    Fail "Could not parse Pake --json stdout. See $JsonFile and $LogFile." 1
}
if (-not $result.ok) {
    $err = $result.error
    Log "Pake reported failure: $($err.code) - $($err.message)"
    if ($err.hint) { Log "Hint: $($err.hint)" }
    exit 3
}

$outputs = @($result.outputs)
$msi = $outputs | Where-Object { $_.format -eq "msi" } | Select-Object -First 1
if (-not $msi) {
    Log "No MSI in Pake outputs: $($outputs | ConvertTo-Json -Compress)"
    Fail "Expected an MSI output but Pake returned none." 3
}
foreach ($output in $outputs) {
    $outputPath = [string]$output.path
    if (-not [System.IO.Path]::IsPathRooted($outputPath)) {
        $outputPath = Join-Path $OutDir $outputPath
    }
    if (-not (Test-Path $outputPath)) { Fail "Reported output missing: $outputPath" 3 }
    if ((Get-Item $outputPath).Length -eq 0) { Fail "Reported output is empty: $outputPath" 3 }
}

# ---------- Checksums ----------
& python $ChecksumScript --dir $OutDir --output (Join-Path $ChecksumDir "SHA256SUMS-windows-$Target.txt") --per-file-dir $ChecksumDir *>> $LogFile
if ($LASTEXITCODE -ne 0) { Fail "Checksum generation failed (see $LogFile)." 1 }

# ---------- Restore vendored files mutated by the build ----------
if ($vendorCleanBefore) {
    $generated = @(
        "src-tauri/tauri.conf.json", "src-tauri/pake.json",
        "src-tauri/tauri.macos.conf.json", "src-tauri/tauri.windows.conf.json",
        "src-tauri/tauri.linux.conf.json", "src-tauri/icons", "src-tauri/png"
    )
    & git -C $VendorPake checkout -- $generated 2>$null | Out-Null
    Log "Restored build-generated files in vendor\Pake (was clean before build)."
} else {
    Log "WARNING: vendor\Pake had local changes before the build; generated files left untouched."
}

# ---------- Report ----------
Write-Host ""
Write-Host "BUILD SUCCEEDED (Windows $Target)" -ForegroundColor Green
Write-Host "  MSI:       $($msi.path)"
Write-Host "  Log:       $LogFile"
Write-Host "  JSON:      $JsonFile"
Write-Host "  Checksums: $(Join-Path $ChecksumDir "SHA256SUMS-windows-$Target.txt")"
if ($result.warnings) { Write-Host "  Warnings: $($result.warnings -join '; ')" }
exit 0
