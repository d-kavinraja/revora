# Revora Cloud desktop build system

This directory builds the **Revora Cloud** desktop application: a native
window (Pake / Tauri 2 + the system WebView) that loads the deployed Revora
Cloud website at <https://revora-pr.vercel.app/>.

It is a website wrapper only. It does **not** package the Revora backend,
Revora Local, SQLite/PostgreSQL, the repository engine or any local runtime.
The app needs an internet connection and uses the website's existing
authentication.

User-facing documentation lives at
[`docs/features/desktop-app.md`](../docs/features/desktop-app.md).

## Identity

| Property | Value |
|---|---|
| Name / window title | Revora Cloud |
| Bundle identifier | `com.revora.cloud` |
| Version | `1.0.0` (independent of the Revora repository version) |
| Website | `https://revora-pr.vercel.app/` |
| Window | 1440×900, min 1024×680, native decorations |
| Profile | Persistent (cookies/local storage survive restarts) |
| Downloads | System Downloads directory |
| External links | Default browser |
| Internal navigation | `revora-pr.vercel.app` (`safeDomain`) |

## Downloads (GitHub Actions artifacts)

Each workflow uploads exactly one ZIP artifact per platform - three in total:

| Artifact | Contents |
|---|---|
| `revora-cloud-windows-x64` | `Revora Cloud.msi` and `SHA256SUMS.txt` |
| `revora-cloud-macos-universal` | `Revora Cloud.dmg`, `Revora Cloud.app.zip` and `SHA256SUMS.txt` |
| `revora-cloud-linux-x64` | `revora-cloud.deb`, `revora-cloud.rpm`, `revora-cloud.AppImage` and `SHA256SUMS.txt` |

Build logs, verification reports and per-file checksums stay on the runner and
in the workflow job log; they are never uploaded as separate artifacts.

Exactly what the user artifact contains (after extracting the ZIP, open the `installers/` folder - the ZIP itself is not the installer):

```text
revora-cloud-windows-x64/          revora-cloud-macos-universal/       revora-cloud-linux-x64/
└── installers/                    └── installers/                    └── installers/
    ├── Revora Cloud.msi               ├── Revora Cloud.dmg               ├── revora-cloud.deb
    └── SHA256SUMS.txt                 ├── Revora Cloud.app.zip           ├── revora-cloud.rpm
                                       └── SHA256SUMS.txt                 ├── revora-cloud.AppImage
                                                                          └── SHA256SUMS.txt
```

Nothing else is in the user artifact - no `desktop/`, logs, reports, JSON metadata or
individual `.sha256` files.

GitHub always delivers Actions artifacts as **ZIP** files named after the
artifact; the file set and relative layout inside are what the workflows
control. After extracting, verify with:

```bash
sha256sum -c SHA256SUMS.txt        # macOS/Linux
```
```powershell
Get-Content SHA256SUMS.txt | ForEach-Object { $h, $f = $_ -split '\s+', 2; if ((Get-FileHash -Algorithm SHA256 $f).Hash -ne $h.ToUpper()) { throw "checksum mismatch: $f" } }
```

Installation guides: [Windows](docs/build-windows.md),
[macOS](docs/build-macos.md), [Linux](docs/build-linux.md).

## Layout

```text
desktop/
  config/    revora-app.json, pake.schema.json, pake-revision.txt (the pin)
  icons/     source logo, generated .ico/.icns/.png, dmg-background.png
  scripts/   bootstrap, build, inspect, verify, stage, checksum, icon generation
  tests/     pytest suite for config, bootstrap, checksums, verification, workflows
  docs/      per-OS build/install guides and Pake license texts
  vendor/    Pake checkout at build time (gitignored, never committed)
```

Installers are written to `../installers/<platform>/`, logs to
`desktop/logs/`, checksums to `desktop/checksums/`, verification reports to
`desktop/reports/`, and staged user downloads to `artifacts/<platform>/`.
All generated output is gitignored.

## The Pake pin

`config/pake-revision.txt` is the single source of truth:

```text
repository=https://github.com/tw93/Pake.git
revision=<40-character commit SHA>
pake_cli_version=3.22.0
rust_toolchain=1.95.0
pnpm_version=10.26.2
node_min_version=22.12.0
```

`vendor/Pake` is **not committed**. `scripts/bootstrap-pake.*` clones the
pinned revision, verifies HEAD, `package.json` and the built CLI version, and
builds the CLI with the pinned pnpm through corepack. It refuses to move a
dirty checkout (`--force` only moves a clean one).

To update the pin: edit `pake-revision.txt`, delete or move `vendor/Pake`,
and re-run the bootstrap. Update tests/docs if the expected version changes.

## Local commands

Prerequisites: Git, Node.js ≥ 22.12, Rust ≥ 1.85 (the pin installs 1.95.0),
Python 3 with Pillow (icons), plus the platform toolchain (Visual Studio Build
Tools on Windows, Xcode CLT on macOS, WebKitGTK/GTK dev packages on Linux).

```powershell
# Windows
./desktop/scripts/bootstrap-pake.ps1
./desktop/scripts/build-windows.ps1 -Target x64
python ./desktop/scripts/verify-build.py windows
./desktop/scripts/inspect-msi.ps1
```

```bash
# macOS
bash ./desktop/scripts/bootstrap-pake.sh
bash ./desktop/scripts/build-macos.sh universal
bash ./desktop/scripts/build-macos.sh app      # zipped to "Revora Cloud.app.zip"
python3 ./desktop/scripts/verify-build.py macos

# Linux
bash ./desktop/scripts/bootstrap-pake.sh
bash ./desktop/scripts/build-linux.sh deb,rpm,appimage
python3 ./desktop/scripts/verify-build.py linux
```

Regenerate icons after changing the logo:

```bash
python desktop/scripts/make-icons.py
```

Run the build-system tests:

```bash
python -m pytest desktop/tests -q
```

## GitHub Actions

Three independent workflows (`.github/workflows/desktop-*.yml`) build on
native runners: `windows-latest`, `macos-latest`, `ubuntu-24.04`. They run on
pull requests that touch `desktop/**` or the workflow itself, on manual
dispatch, and as reusable workflows (`workflow_call`) for the future release
pipeline. They bootstrap Pake from a clean checkout, build, verify, checksum,
stage the user-facing installers and upload exactly one artifact per platform.
Build logs and verification reports stay in the job log. They never publish a
release and never use signing secrets.

The workflows and scripts can only be fully validated when those runs are
authorized. Until then, no installer from this directory is claimed built.

## Licenses

The desktop shell is built with [Pake](https://github.com/tw93/Pake)
(GPL-3.0-or-later with the Pake Output Exception). Upstream license texts
are preserved in `docs/licenses/`. Revora branding is not Pake branding.
