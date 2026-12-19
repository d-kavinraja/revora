<#
.SYNOPSIS
  Install, smoke-test and uninstall the Revora Cloud MSI on a disposable Windows runner.

.DESCRIPTION
  Intended for GitHub-hosted Windows runners (elevated, disposable):
    1. installs the MSI quietly
    2. verifies the install directory, executable, Desktop and Start Menu shortcuts
    3. attempts a bounded launch smoke test (reported, never fatal: a headless
       runner cannot prove GUI behaviour or authenticated flows)
    4. uninstalls and verifies the files and shortcuts are gone

  Exits 0 only when install, shortcut checks and uninstall all pass.

.PARAMETER ArtifactDir
  Directory containing the downloaded MSI (searched recursively).

.PARAMETER MsiPath
  Explicit MSI path; wins over -ArtifactDir.

.PARAMETER AllowLocal
  Permit running outside GitHub Actions. The MSI is installed and removed.
#>
[CmdletBinding()]
param(
    [string]$ArtifactDir = "",
    [string]$MsiPath = "",
    [int]$LaunchSeconds = 10,
    [switch]$AllowLocal
)

$ErrorActionPreference = "Continue"

function Fail([string]$Message) {
    Write-Host "INSTALL TEST FAILED: $Message" -ForegroundColor Red
    exit 1
}
function Info([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

if (-not $env:GITHUB_ACTIONS -and -not $AllowLocal) {
    Fail "refusing to install/uninstall on a non-CI machine without -AllowLocal"
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail "this script must run elevated"
}

if (-not $MsiPath) {
    $searchRoot = if ($ArtifactDir) { $ArtifactDir } else { Join-Path $env:TEMP "revora-install-test" }
    $found = Get-ChildItem $searchRoot -Recurse -Filter *.msi -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $found) { Fail "no MSI found under $searchRoot" }
    $MsiPath = $found.FullName
}
$MsiPath = (Resolve-Path $MsiPath).Path
Info "MSI: $MsiPath"

$installDir = Join-Path $env:ProgramFiles "Revora Cloud"
$desktopShortcut = Join-Path ([Environment]::GetFolderPath("CommonDesktopDirectory")) "Revora Cloud.lnk"
$startMenuRoot = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs"

$installLog = Join-Path $env:TEMP "revora-msi-install.log"
$uninstallLog = Join-Path $env:TEMP "revora-msi-uninstall.log"

Info "installing quietly"
$install = Start-Process msiexec.exe -ArgumentList "/i `"$MsiPath`" /qn /norestart /l*v `"$installLog`"" -Wait -PassThru
if ($install.ExitCode -notin @(0, 3010)) {
    Fail "installer exited $($install.ExitCode) (see $installLog)"
}
Write-Host "installer exit code: $($install.ExitCode)"

Start-Sleep -Seconds 3
if (-not (Test-Path $installDir)) { Fail "install directory missing: $installDir" }
$exe = Get-ChildItem $installDir -Filter *.exe -Recurse | Select-Object -First 1
if (-not $exe) { Fail "no executable installed under $installDir" }
Info "installed executable: $($exe.FullName)"
if (-not (Test-Path $desktopShortcut)) { Fail "Desktop shortcut missing: $desktopShortcut" }
$startMenuShortcut = Get-ChildItem $startMenuRoot -Recurse -Filter "Revora Cloud.lnk" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $startMenuShortcut) { Fail "Start Menu shortcut missing under $startMenuRoot" }
Info "Desktop shortcut: $desktopShortcut"
Info "Start Menu shortcut: $($startMenuShortcut.FullName)"

# Bounded launch smoke: reported, never fatal. Hosted runners have no
# interactive desktop, so this can only prove that the process starts.
$launchResult = "not attempted"
try {
    $process = Start-Process -FilePath $exe.FullName -PassThru
    Start-Sleep -Seconds $LaunchSeconds
    if ($process.HasExited) {
        $launchResult = "process exited early (code $($process.ExitCode)); a headless runner cannot prove GUI behaviour"
    } else {
        $launchResult = "process alive after ${LaunchSeconds}s (GUI and login NOT tested)"
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
} catch {
    $launchResult = "launch threw: $($_.Exception.Message)"
}
Write-Host "LAUNCH SMOKE: $launchResult" -ForegroundColor Yellow

Get-Process -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        if ($_.Path -and $_.Path.StartsWith($installDir, [StringComparison]::OrdinalIgnoreCase)) {
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
    } catch { }
}

Info "uninstalling quietly"
$uninstall = Start-Process msiexec.exe -ArgumentList "/x `"$MsiPath`" /qn /norestart /l*v `"$uninstallLog`"" -Wait -PassThru
if ($uninstall.ExitCode -notin @(0, 3010)) {
    Fail "uninstaller exited $($uninstall.ExitCode) (see $uninstallLog)"
}
Write-Host "uninstaller exit code: $($uninstall.ExitCode)"

Start-Sleep -Seconds 3
if (Test-Path $installDir) { Fail "install directory still present after uninstall: $installDir" }
if (Test-Path $desktopShortcut) { Fail "Desktop shortcut still present after uninstall" }
$leftover = Get-ChildItem $startMenuRoot -Recurse -Filter "Revora Cloud.lnk" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($leftover) { Fail "Start Menu shortcut still present after uninstall: $($leftover.FullName)" }

Write-Host ""
Write-Host "INSTALL TEST PASSED (install, shortcuts, uninstall)" -ForegroundColor Green
Write-Host "LAUNCH SMOKE: $launchResult"
exit 0
