---
id: desktop-linux-rpm
title: Linux — Fedora & RPM Distributions (RPM)
sidebar_label: Linux RPM Install
slug: /desktop-linux-rpm
section: Desktop App
order: 22
description: Install, launch, and remove Revora Cloud Desktop with the .rpm package on Fedora and other RPM-based distributions.
---

# Linux: Fedora & RPM distributions (RPM)

For Fedora and other RPM-based distributions use `revora-cloud.rpm`
(package `revora-cloud`, version `1.0.0`, architecture `x86_64`). Install and
removal were verified automatically on Fedora 41. RHEL, Rocky Linux,
AlmaLinux, and other RHEL-compatible distributions are expected to install
the same way with `dnf`, but they were **not individually tested** — treat
RHEL-family support as expected, not verified. For Debian-based systems, see
the [DEB guide](/docs/desktop-linux-debian); for a portable file, see the
[AppImage guide](/docs/desktop-linux-appimage).

## Prerequisites

- A 64-bit RPM-based system with `dnf` and an internet connection (for
  dependencies).
- [revora-cloud.rpm](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.rpm)
  downloaded from the latest GitHub Release, with its `SHA256SUMS.txt` — see
  [Downloads & checksums](/docs/desktop-downloads). The commands below run
  in the folder containing the downloaded `revora-cloud.rpm`.

## Install

```bash
sudo dnf install ./revora-cloud.rpm
```

Installing the local `.rpm` path (note `./`) lets `dnf` resolve the declared
dependencies (the WebKitGTK/GTK 3 runtime libraries) in the same command.
Expected outcome: `dnf` reports the `revora-cloud` package installed.

## Launch

- **Application menu:** search for **revora-cloud** and launch it. The menu
  entry is `/usr/share/applications/revora-cloud.desktop`
  (`Name=revora-cloud`, `Exec=pake-revora-cloud`).
- **Terminal:**

```bash
pake-revora-cloud
```

The app opens the deployed Revora Cloud site
(`https://revora-pr.vercel.app/`) in its own window. Sign in there with your
normal account; no local backend is started. See the
[overview](/docs/desktop-overview).

## Uninstall and verify removal

```bash
sudo dnf remove revora-cloud
```

Expected outcome: the package, its menu entry
(`/usr/share/applications/revora-cloud.desktop`), and the
`pake-revora-cloud` binary are removed. Verify:

```bash
rpm -q revora-cloud
```

Expected outcome: `package revora-cloud is not installed`.

Removing the package does not delete your Revora Cloud account or cloud-side
data, and local WebKit cache/data under your home directory
(`~/.local/share`, `~/.cache`) may remain as ordinary user files.

If `dnf` reports unresolved dependencies, do not force the install with
`--nodeps` — that bypasses the dependency check the package needs. Instead,
confirm the system is fully updated (`sudo dnf upgrade`) and retry; see
[Desktop troubleshooting](/docs/desktop-troubleshooting).
