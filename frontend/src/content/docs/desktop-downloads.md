---
id: desktop-downloads
title: Desktop Downloads & Checksums
sidebar_label: Desktop Downloads
slug: /desktop-downloads
section: Desktop App
order: 17
description: Where the Windows, macOS, and Linux desktop packages come from, what each artifact contains, and how to verify checksums.
---

# Desktop downloads & checksums

Revora Cloud Desktop installers are built by GitHub Actions. There is
**currently no permanent GitHub Release download** for the desktop app, so
installers are distributed as the build artifacts of the latest successful
desktop workflow runs:

| Platform | Download (latest successful build) | Artifact name |
|---|---|---|
| Windows | [Desktop Windows workflow](https://github.com/d-kavinraja/revora/actions/workflows/desktop-windows.yml) | `revora-cloud-windows-x64` |
| macOS | [Desktop macOS workflow](https://github.com/d-kavinraja/revora/actions/workflows/desktop-macos.yml) | `revora-cloud-macos-universal` |
| Linux | [Desktop Linux workflow](https://github.com/d-kavinraja/revora/actions/workflows/desktop-linux.yml) | `revora-cloud-linux-x64` |

> [!WARNING]
> GitHub Actions artifacts are **build artifacts with an expiry**, not
> permanent release assets. Open the workflow page, pick the latest
> successful run, and download the artifact named in the table above before
> it expires. A permanent published Release is planned as a follow-up; its
> download URL will be linked here when it exists. Do not rely on old run
> links copied from elsewhere.

Each downloaded artifact is a ZIP whose only top-level folder is
`installers/`, containing the platform installers plus a `SHA256SUMS.txt`
manifest:

| Artifact | Contents of `installers/` |
|---|---|
| `revora-cloud-windows-x64` | `Revora Cloud.msi`, `SHA256SUMS.txt` |
| `revora-cloud-macos-universal` | `Revora Cloud.dmg`, `Revora Cloud.app.zip`, `SHA256SUMS.txt` |
| `revora-cloud-linux-x64` | `revora-cloud.deb`, `revora-cloud.rpm`, `revora-cloud.AppImage`, `SHA256SUMS.txt` |

Extract the ZIP first, then verify the file you are about to install.

## Verify the download

`SHA256SUMS.txt` lists one SHA-256 hash per installer file (the manifest
does not list itself). Compare the hash of your extracted file with the
matching line in `SHA256SUMS.txt`. If they differ, re-download — do not
install the file.

### Windows

In PowerShell, from the extracted `installers` folder:

```powershell
Get-FileHash ".\Revora Cloud.msi" -Algorithm SHA256
```

Compare the `Hash` value with the `Revora Cloud.msi` line in
`SHA256SUMS.txt`.

### macOS

In Terminal, from the extracted `installers` folder:

```bash
shasum -a 256 "Revora Cloud.dmg" "Revora Cloud.app.zip"
```

Compare each hash with the matching line in `SHA256SUMS.txt`.

### Linux

In a terminal, from the extracted `installers` folder:

```bash
sha256sum -c SHA256SUMS.txt
```

Expected outcome: one `OK` line per installer file listed in the manifest.
Any `FAILED` line means the download is corrupt or altered — re-download it.

## About the unsigned installers

The current desktop installers are **unsigned**:

- The Windows MSI is not code-signed, so Windows SmartScreen may show a
  warning before installation.
- The macOS app is ad-hoc signed only, so Gatekeeper may block the first
  launch.

These warnings are expected for this build and are covered, with safe steps,
in the [Windows guide](/docs/desktop-windows),
[macOS guide](/docs/desktop-macos), and
[troubleshooting page](/docs/desktop-troubleshooting). Never disable
SmartScreen or Gatekeeper globally to install Revora Cloud Desktop.

## Choosing the right package

- **Windows:** always `Revora Cloud.msi` (64-bit).
- **macOS:** `Revora Cloud.dmg` for the standard install, or
  `Revora Cloud.app.zip` if you prefer the application archive. Both contain
  the same universal app (Apple silicon and Intel).
- **Linux:** `.deb` for Debian-based distributions, `.rpm` for Fedora and
  other RPM-based distributions, `.AppImage` for a portable single file.
  See [Install on Linux](/docs/desktop-linux).
