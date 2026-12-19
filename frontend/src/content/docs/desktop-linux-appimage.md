---
id: desktop-linux-appimage
title: Linux — AppImage
sidebar_label: Linux AppImage
slug: /desktop-linux-appimage
section: Desktop App
order: 23
description: Run Revora Cloud Desktop portably on any 64-bit Linux distribution with the AppImage: make it executable, launch it, and remove it.
---

# Linux: AppImage

The AppImage (`revora-cloud.AppImage`, 64-bit x86_64) is the portable,
distribution-independent option: a single self-contained file with no
package-manager installation. Its packaged contents — desktop entry, icon,
and application executable — were verified in CI. Launching a GUI still
requires a working desktop session on your distribution.

## Prerequisites

- [revora-cloud.AppImage](https://github.com/d-kavinraja/revora/releases/latest/download/revora-cloud.AppImage)
  downloaded from the latest GitHub Release, with its `SHA256SUMS.txt` — see
  [Downloads & checksums](/docs/desktop-downloads). The commands below run
  in the folder containing the downloaded `revora-cloud.AppImage`.
- A desktop session (the app opens a window). Some distributions also need
  FUSE to run AppImages at all — see
  [troubleshooting](/docs/desktop-troubleshooting) if the file refuses to
  start with a mount error.

## Make it executable and launch

A downloaded AppImage does not have the executable bit set, so grant it on
this file only, then run it:

```bash
chmod +x revora-cloud.AppImage
./revora-cloud.AppImage
```

Expected outcome: the Revora Cloud window opens the deployed site
(`https://revora-pr.vercel.app/`). Sign in there with your normal account;
no local backend is started. See the [overview](/docs/desktop-overview).

You may move the file anywhere you like (for example a folder you use for
portable apps) before or after making it executable — moving the file does
not change how it runs.

## Desktop integration

The AppImage does **not** install an application-menu entry by itself; the
`.desktop` entry (`Name=revora-cloud`, `Exec=pake-revora-cloud`) is bundled
inside the AppImage for identification, not registered with your desktop.
Launch from the terminal (above) or from your file manager. If your file
manager offers "Run as a program"/"Allow launching" for executable files,
you can use it after the `chmod +x` step; menu integration tools are not
part of this package and are not required.

On distributions using DEB or RPM packaging, prefer the
[DEB](/docs/desktop-linux-debian) or [RPM](/docs/desktop-linux-rpm) package
if you want a menu entry and package-manager updates/removal.

## Remove

Delete the file:

```bash
rm revora-cloud.AppImage
```

(Use the path you actually kept the file at.) There is no package database
entry to clean up. Your Revora Cloud account and cloud-side data are
unaffected, and local WebKit cache/data under your home directory
(`~/.local/share`, `~/.cache`) may remain as ordinary user files.
