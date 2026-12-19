---
id: desktop-linux-debian
title: Linux — Debian, Ubuntu, Mint & Pop!_OS (DEB)
sidebar_label: Linux DEB Install
slug: /desktop-linux-debian
section: Desktop App
order: 21
description: Install, launch, and remove Revora Cloud Desktop on Debian-based distributions (Ubuntu, Linux Mint, Pop!_OS) with the .deb package.
---

# Linux: Debian, Ubuntu, Mint & Pop!_OS (DEB)

For Debian-based distributions use `revora-cloud.deb` (package
`revora-cloud`, version `1.0.0`, architecture `amd64`). Install and removal
were verified automatically on Ubuntu 24.04. Linux Mint and Pop!_OS use the
same `apt`/`dpkg` packaging and are expected to work the same way, but they
were not individually tested. For other families, see
[Fedora & RPM](/docs/desktop-linux-rpm) or the
[AppImage guide](/docs/desktop-linux-appimage).

## Prerequisites

- A 64-bit Debian-based system with `apt` and an internet connection (for
  dependencies).
- [revora-cloud.deb](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.deb)
  downloaded from the latest GitHub Release, with its `SHA256SUMS.txt` — see
  [Downloads & checksums](/docs/desktop-downloads). The commands below run
  in the folder containing the downloaded `revora-cloud.deb`.

The package declares these dependencies, which `apt` resolves automatically
when you install the local `.deb` file: `curl`, `wget`,
`libwebkit2gtk-4.1-0`, `libgtk-3-0`, and `libayatana-appindicator3-1`.

## Install

```bash
sudo apt install ./revora-cloud.deb
```

Installing a local `.deb` path (note `./`) lets `apt` fetch and install the
declared dependencies in the same command. Expected outcome: `apt` reports
`revora-cloud (1.0.0)` set up successfully.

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
sudo apt remove revora-cloud
```

Expected outcome: the package, its menu entry
(`/usr/share/applications/revora-cloud.desktop`), and the
`pake-revora-cloud` binary are removed. Verify:

```bash
dpkg -l revora-cloud
```

Expected outcome: no entry with status `ii` (installed) for `revora-cloud`;
`dpkg` reports no matching installed package, and
`which pake-revora-cloud` prints nothing.

Removing the package does not delete your Revora Cloud account or cloud-side
data, and local WebKit cache/data under your home directory
(`~/.local/share`, `~/.cache`) may remain as ordinary user files.

If installation stops with a dependency error, run
`sudo apt install -f` to let `apt` complete the pending configuration, then
retry the install command above. See
[Desktop troubleshooting](/docs/desktop-troubleshooting).
