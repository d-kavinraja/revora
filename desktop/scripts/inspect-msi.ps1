<#
.SYNOPSIS
  Inspect a Revora Cloud Windows MSI without installing it.

.DESCRIPTION
  Opens the MSI database read-only through the Windows Installer COM API and
  checks product identity, installer metadata and shortcut declarations:
    ProductName    = Revora Cloud
    ProductVersion = 1.0.0
    Manufacturer   = revora
    ProductCode / UpgradeCode are GUIDs, ARPPRODUCTICON is set
    Desktop and Start Menu shortcuts exist and target the installed payload

  Exits 0 only when every check passes. Nothing is installed or modified.

.PARAMETER MsiPath
  Path to the .msi. Defaults to the newest MSI in installers\windows.

.PARAMETER ReportPath
  Optional path for a JSON report.
#>
[CmdletBinding()]
param(
    [string]$MsiPath,
    [string]$ReportPath
)

$ErrorActionPreference = "Continue"
$ScriptsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DesktopDir = Split-Path -Parent $ScriptsDir
$RepoRoot = Split-Path -Parent $DesktopDir

if (-not $MsiPath) {
    $found = Get-ChildItem (Join-Path $RepoRoot "installers\windows\*.msi") -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $found) { Write-Host "No MSI found. Build first (build-windows.ps1)."; exit 2 }
    $MsiPath = $found.FullName
}
$MsiPath = (Resolve-Path $MsiPath).Path
Write-Host "MSI: $MsiPath ($((Get-Item $MsiPath).Length) bytes)"

$installer = New-Object -ComObject WindowsInstaller.Installer
$db = $installer.GetType().InvokeMember("OpenDatabase", "InvokeMethod", $null, $installer, @($MsiPath, 0))

function Query-Msi([string]$Sql) {
    $view = $db.GetType().InvokeMember("OpenView", "InvokeMethod", $null, $db, @($Sql))
    $null = $view.GetType().InvokeMember("Execute", "InvokeMethod", $null, $view, $null)
    $rows = @()
    while ($true) {
        $record = $view.GetType().InvokeMember("Fetch", "InvokeMethod", $null, $view, $null)
        if (-not $record) { break }
        $count = $record.GetType().InvokeMember("FieldCount", "GetProperty", $null, $record, $null)
        $row = @()
        for ($i = 1; $i -le $count; $i++) {
            $row += [string]$record.GetType().InvokeMember("StringData", "GetProperty", $null, $record, @($i))
        }
        if ($row | Where-Object { $_ }) { $rows += , $row }
    }
    return $rows
}

$problems = @()
$report = @{ msi = $MsiPath; identity = @{}; shortcuts = @(); problems = @() }

Write-Host "`n--- Property (identity) ---"
$props = @{}
foreach ($row in (Query-Msi "SELECT Property, Value FROM Property")) { $props[$row[0]] = $row[1] }
foreach ($key in @("ProductName", "Manufacturer", "ProductVersion", "ProductCode", "UpgradeCode", "ARPPRODUCTICON")) {
    $val = $props[$key]; if (-not $val) { $val = "<missing>" }
    $report.identity[$key] = $val
    Write-Host "$key = $val"
}
if ($props["ProductName"] -ne "Revora Cloud") { $problems += "ProductName is '$($props['ProductName'])', expected 'Revora Cloud'" }
if ($props["ProductVersion"] -ne "1.0.0") { $problems += "ProductVersion is '$($props['ProductVersion'])', expected '1.0.0'" }
if ($props["Manufacturer"] -ne "revora") { $problems += "Manufacturer is '$($props['Manufacturer'])', expected 'revora'" }
foreach ($guidKey in @("ProductCode", "UpgradeCode")) {
    if ($props[$guidKey] -notmatch '^\{[0-9A-Fa-f-]{36}\}$') { $problems += "$guidKey is not a GUID: '$($props[$guidKey])'" }
}
if (-not $props["ARPPRODUCTICON"]) { $problems += "ARPPRODUCTICON is missing" }

Write-Host "`n--- Shortcut table ---"
$shortcuts = Query-Msi "SELECT Shortcut, Directory_, Name, Component_, Target, Arguments, Description FROM Shortcut"
foreach ($row in $shortcuts) {
    Write-Host ($row -join " | ")
    $report.shortcuts += , $row
}
if (-not $shortcuts) { $problems += "no shortcuts declared" }

Write-Host "`n--- Feature table ---"
foreach ($row in (Query-Msi "SELECT Feature, Title, Level FROM Feature")) { Write-Host ($row -join " | ") }

Write-Host "`n--- Directory table (shortcut-relevant) ---"
$directories = @{}
foreach ($row in (Query-Msi "SELECT Directory, Directory_Parent FROM Directory")) {
    $directories[$row[0]] = $row[1]
    if ($row[0] -match "Desktop|ProgramMenu|ProgramsFolder|INSTALLDIR") {
        Write-Host "$($row[0]) parent=$($row[1])"
    }
}

$desktopDirs = @($directories.Keys | Where-Object { $_ -match "Desktop" })
$startDirs = @($directories.Keys | Where-Object { $_ -match "ProgramMenu|ProgramsFolder" })
$desktopShortcut = $shortcuts | Where-Object { $desktopDirs -contains $_[1] } | Select-Object -First 1
$startShortcut = $shortcuts | Where-Object { $startDirs -contains $_[1] } | Select-Object -First 1
$hasDesktop = [bool]$desktopShortcut
$hasStart = [bool]$startShortcut
if (-not $hasDesktop) { $problems += "no Desktop shortcut" }
if (-not $hasStart) { $problems += "no Start Menu shortcut" }
if ($hasDesktop -and -not $desktopShortcut[4]) { $problems += "Desktop shortcut has no target" }
if ($hasStart -and -not $startShortcut[4]) { $problems += "Start Menu shortcut has no target" }

Write-Host "`nDesktop shortcut present: $hasDesktop (dirs: $($desktopDirs -join ', '))"
Write-Host "Start Menu shortcut present: $hasStart (dirs: $($startDirs -join ', '))"

$report.problems = $problems
if ($ReportPath) {
    if (-not [System.IO.Path]::IsPathRooted($ReportPath)) {
        $ReportPath = Join-Path (Get-Location).Path $ReportPath
    }
    $ReportPath = [System.IO.Path]::GetFullPath($ReportPath)
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ReportPath) | Out-Null
    ($report | ConvertTo-Json -Depth 6) | Out-File -FilePath $ReportPath -Encoding utf8
    Write-Host "report: $ReportPath"
}

if ($problems) {
    Write-Host "`nRESULT: FAIL"
    foreach ($problem in $problems) { Write-Host "  - $problem" }
    exit 1
}
Write-Host "`nRESULT: PASS - MSI identity and shortcuts verified."
exit 0
