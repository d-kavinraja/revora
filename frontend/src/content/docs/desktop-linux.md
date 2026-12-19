---
id: desktop-linux
title: Install on Linux
sidebar_label: Linux Install
slug: /desktop-linux
section: Desktop App
order: 20
description: Choose the DEB, RPM, or AppImage package for your Linux distribution, including exactly what was verified for each.
---

# Install on Linux

Revora Cloud Desktop for Linux is built for 64-bit (x86_64) systems and
published in the `revora-cloud-linux-x64` GitHub Actions artifact as three
packages. Pick the one that matches your distribution — do not install more
than one format:

| Your distribution family | Package | Guide |
|---|---|---|
| Debian, Ubuntu, Linux Mint, Pop!_OS | `revora-cloud.deb` | [Debian, Ubuntu, Mint & Pop!_OS](/docs/desktop-linux-debian) |
| Fedora, RHEL-compatible | `revora-cloud.rpm` | [Fedora & RPM distributions](/docs/desktop-linux-rpm) |
| Anything else / portable file | `revora-cloud.AppImage` | [AppImage](/docs/desktop-linux-appimage) |

> [!IMPORTANT]
> Having DEB, RPM, and AppImage packages does **not** mean every Linux
> distribution is fully supported or tested. The verification status below
> is exact: install/remove was verified automatically for DEB on an
> Ubuntu 24.04 system and for RPM on Fedora 41; the AppImage's packaged
> contents were verified. GUI launching always requires a real desktop
> session, which CI cannot exercise — launch behaviour on your desktop
> environment can differ.

## What you get, whichever package you choose

- Package name: `revora-cloud`, version `1.0.0`, 64-bit (`amd64` / `x86_64`).
- Application menu entry: **revora-cloud**
  (`/usr/share/applications/revora-cloud.desktop` for DEB/RPM).
- Terminal command: `pake-revora-cloud`.
- The app opens the deployed Revora Cloud site
  (`https://revora-pr.vercel.app/`) in its own window. Sign in there with
  your normal account; the desktop app runs no local backend. See the
  [overview](/docs/desktop-overview).

## Before you install

1. Download the package for your family from the latest
   [GitHub Release](https://github.com/d-kavinraja/revora/releases/latest):
   [revora-cloud.deb](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.deb),
   [revora-cloud.rpm](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.rpm) or
   [revora-cloud.AppImage](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.AppImage),
   plus `SHA256SUMS.txt`.
2. Verify the package with `sha256sum -c SHA256SUMS.txt` next to the
   downloaded manifest, as shown in
   [Downloads & checksums](/docs/desktop-downloads).
3. Follow exactly one guide below.

| Package | Automatically verified | Expected but not individually tested |
|---|---|---|
| DEB | Install, menu/binary check, and removal on Ubuntu 24.04 | Other Debian-based releases (Debian itself, Mint, Pop!_OS) |
| RPM | Install, menu/binary check, and removal on Fedora 41 | RHEL, Rocky Linux, AlmaLinux and other RPM-based systems |
| AppImage | Packaged contents (desktop entry, icon, executable) inspected | Launching on any specific distribution/desktop session |

Problems installing, launching, or removing the app? See
[Desktop troubleshooting](/docs/desktop-troubleshooting).
