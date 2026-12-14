<#
.SYNOPSIS
  Fetch, verify and build the pinned Pake CLI for reproducible desktop builds.

.DESCRIPTION
  The vendored Pake tree is not committed (desktop/.gitignore). This script:
    1. git init/fetch the exact revision from desktop/config/pake-revision.txt
    2. verifies HEAD equals the pinned SHA and package.json equals the
       expected Pake version
    3. installs the pinned pnpm through corepack and builds dist/cli.js

  It never overwrites a dirty checkout: -Force only moves a clean tree.

.PARAMETER PakeDir
  Checkout location. Defaults to desktop/vendor/Pake.

.PARAMETER Force
  Move an existing clean checkout to the pinned revision.

.PARAMETER SkipBuild
  Only fetch and verify the source; do not build the CLI.
#>
[CmdletBinding()]
param(
    [string]$PakeDir = "",
    [switch]$Force,
    [switch]$SkipBuild
)

$ErrorActionPreference = "Continue"

function Fail([string]$Message) {
    Write-Host "BOOTSTRAP FAILED: $Message" -ForegroundColor Red
    exit 1
}
function Info([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

$ScriptsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DesktopDir = Split-Path -Parent $ScriptsDir
$RevisionFile = Join-Path $DesktopDir "config\pake-revision.txt"
if (-not $PakeDir) { $PakeDir = Join-Path $DesktopDir "vendor\Pake" }

if (-not (Test-Path $RevisionFile)) { Fail "revision file not found: $RevisionFile" }
$values = @{}
foreach ($line in Get-Content $RevisionFile) {
    if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
    $idx = $line.IndexOf('=')
    $values[$line.Substring(0, $idx).Trim()] = $line.Substring($idx + 1).Trim()
}
$RepoUrl = $values['repository']
$Pin = $values['revision']
$PakeVersion = $values['pake_cli_version']
$PnpmVersion = $values['pnpm_version']
$NodeMin = $values['node_min_version']
if (-not $RepoUrl -or -not $Pin -or -not $PakeVersion) {
    Fail "revision file is missing repository/revision/pake_cli_version"
}
if ($Pin -notmatch '^[0-9a-f]{40}$') { Fail "revision '$Pin' is not a full 40-character commit SHA" }

foreach ($cmd in @("git", "node", "corepack")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Fail "required tool not found on PATH: $cmd"
    }
}
$NodeVersion = (& node --version).Trim().TrimStart("v")
if ([version]$NodeVersion -lt [version]$NodeMin) {
    Fail "Node.js >= $NodeMin required (found $NodeVersion)"
}
Info "node $NodeVersion, git $(& git --version)"

if (-not (Test-Path (Join-Path $PakeDir ".git"))) {
    Info "initializing Pake checkout at $PakeDir"
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $PakeDir) | Out-Null
    & git init -q $PakeDir
    if ($LASTEXITCODE -ne 0) { Fail "git init failed" }
    & git -C $PakeDir remote add origin $RepoUrl
    if ($LASTEXITCODE -ne 0) { Fail "git remote add failed" }
    $FreshInit = $true
} else {
    $FreshInit = $false
}

$Origin = (& git -C $PakeDir remote get-url origin 2>$null | Out-String).Trim()
if ($Origin -ne $RepoUrl) { Fail "checkout origin is '$Origin', expected '$RepoUrl'" }

# --verify keeps an unborn branch from printing the literal "HEAD".
$HeadSha = (& git -C $PakeDir rev-parse --verify HEAD 2>$null | Out-String).Trim()
if (-not $HeadSha) { $FreshInit = $true }
if ($HeadSha -ne $Pin) {
    if (-not $Force -and -not $FreshInit) {
        Fail "checkout is at '$(if ($HeadSha) { $HeadSha } else { 'nothing' })', expected $Pin. Re-run with -Force to move it (a dirty checkout is never overwritten)."
    }
    $dirty = (& git -C $PakeDir status --porcelain | Out-String).Trim()
    if ($dirty) { Fail "checkout has local changes; refusing to move it" }
    Info "fetching pinned revision $Pin"
    & git -C $PakeDir fetch --depth 1 origin $Pin
    if ($LASTEXITCODE -ne 0) {
        Write-Host "shallow fetch by SHA failed; falling back to a full fetch" -ForegroundColor Yellow
        & git -C $PakeDir fetch origin
        if ($LASTEXITCODE -ne 0) { Fail "git fetch failed" }
    }
    & git -C $PakeDir checkout -q --detach $Pin
    if ($LASTEXITCODE -ne 0) { Fail "git checkout $Pin failed" }
    $HeadSha = (& git -C $PakeDir rev-parse HEAD | Out-String).Trim()
    if ($HeadSha -ne $Pin) { Fail "checkout is at $HeadSha after fetch, expected $Pin" }
}
Info "Pake source revision verified: $HeadSha"

$ActualVersion = (& node -e "console.log(require(process.argv[1] + '/package.json').version)" $PakeDir | Out-String).Trim()
if ($ActualVersion -ne $PakeVersion) {
    Fail "Pake package version is '$ActualVersion', expected '$PakeVersion'"
}

if (-not $SkipBuild) {
    $env:COREPACK_ENABLE_DOWNLOAD_PROMPT = "0"
    Info "building the pinned Pake CLI"
    Push-Location $PakeDir
    try {
        $ActualPnpm = (& corepack pnpm --version | Out-String).Trim()
        if ($LASTEXITCODE -ne 0) { Fail "corepack pnpm is unavailable" }
        if ($ActualPnpm -ne $PnpmVersion) { Fail "pnpm is '$ActualPnpm', expected '$PnpmVersion'" }
        & corepack pnpm install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { Fail "pnpm install failed" }
        & corepack pnpm run cli:build
        if ($LASTEXITCODE -ne 0) { Fail "pnpm run cli:build failed" }
    } finally {
        Pop-Location
    }
    $CliJs = Join-Path $PakeDir "dist\cli.js"
    if (-not (Test-Path $CliJs)) { Fail "CLI build did not produce $CliJs" }
    $CliVersion = (& node $CliJs --version | Out-String).Trim()
    if ($CliVersion -notmatch [regex]::Escape($PakeVersion)) {
        Fail "CLI reports '$CliVersion', expected pake-cli $PakeVersion"
    }
    Info "Pake CLI verified: $CliVersion"
}

Info "Pake bootstrap OK: $Pin (pake-cli $PakeVersion)"
exit 0
