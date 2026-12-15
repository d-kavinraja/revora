---
id: desktop-downloads
title: Desktop Downloads & Checksums
sidebar_label: Desktop Downloads
slug: /desktop-downloads
section: Desktop App
order: 17
description: Where the Windows, macOS, and Linux desktop packages come from, what each release asset is, and how to verify checksums.
---

# Desktop downloads & checksums

Revora Cloud Desktop installers are published as GitHub Release assets of the
Revora repository. The stable links below always resolve to the newest release,
so they keep working after a new version is published:

| Platform | Download | Alternative |
|---|---|---|
| Windows (64-bit) | [Revora Cloud.msi](https://github.com/d-kavinraja/revora/releases/latest/download/Revora%20Cloud.msi) | — |
| macOS (universal) | [Revora Cloud.dmg](https://github.com/d-kavinraja/revora/releases/latest/download/Revora%20Cloud.dmg) | [Revora Cloud.app.zip](https://github.com/d-kavinraja/revora/releases/latest/download/Revora%20Cloud.app.zip) |
| Linux (64-bit) | [revora-cloud.deb](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.deb) | [revora-cloud.rpm](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.rpm), [revora-cloud.AppImage](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.AppImage) |
| Checksums | [SHA256SUMS.txt](https://github.com/d-kavinraja/revora/releases/latest/download/SHA256SUMS.txt) | — |

The release page also carries the release notes and installation links:
[github.com/d-kavinraja/revora/releases/latest](https://github.com/d-kavinraja/revora/releases/latest).

> [!NOTE]
> If a download link answers `404`, the release with the installers is not
> published yet. Until it is, the same installers are available as GitHub
> Actions build artifacts of the latest successful desktop runs
> (`revora-cloud-windows-x64`, `revora-cloud-macos-universal`,
> `revora-cloud-linux-x64`). Those artifacts expire; release assets do not.

## Verify the download

`SHA256SUMS.txt` lists one SHA-256 hash per installer (six lines). It does not
list itself. If a hash differs from the manifest, do not install the file:
download it again.

### Windows

In PowerShell, in the folder that contains the MSI and the manifest:

```powershell
Get-FileHash ".\Revora Cloud.msi" -Algorithm SHA256
```

Compare the `Hash` value with the `Revora Cloud.msi` line in
`SHA256SUMS.txt`.

### macOS

In Terminal, in the download folder:

```bash
shasum -a 256 "Revora Cloud.dmg" "Revora Cloud.app.zip"
```

Compare each hash with the matching line in `SHA256SUMS.txt`.

### Linux

In a terminal, with all files and the manifest in one folder:

```bash
sha256sum -c SHA256SUMS.txt
```

Expected outcome: one `OK` line per installer you downloaded. Any `FAILED`
line means the download is corrupt or altered.

## About the unsigned installers

The current desktop installers are **unsigned**:

- The Windows MSI is not code-signed, so SmartScreen may warn.
- The macOS app is ad-hoc signed only and not notarized, so Gatekeeper may
  block the first launch.

These warnings are expected for this build and are covered, with safe steps,
in the [Windows guide](/docs/desktop-windows),
[macOS guide](/docs/desktop-macos), and
[troubleshooting page](/docs/desktop-troubleshooting). Never disable
SmartScreen or Gatekeeper globally to install Revora Cloud Desktop.

## Choosing the right package

- **Windows:** `Revora Cloud.msi` (64-bit).
- **macOS:** `Revora Cloud.dmg` for the standard install, or
  `Revora Cloud.app.zip` if you prefer the application archive. Both contain
  the same universal app (Apple silicon and Intel).
- **Linux:** `.deb` for Debian-based distributions, `.rpm` for Fedora and
  other RPM-based distributions, `.AppImage` for a portable single file. See
  [Install on Linux](/docs/desktop-linux).
