---
id: desktop-troubleshooting
title: Desktop Troubleshooting
sidebar_label: Desktop Troubleshooting
slug: /desktop-troubleshooting
section: Desktop App
order: 24
description: Fix common Revora Cloud Desktop problems: unsigned-installer warnings, checksum mismatches, Linux dependency and permission errors, missing menu entries, and leftover data after uninstall.
---

# Desktop troubleshooting

## The installer is unsigned (Windows SmartScreen / macOS Gatekeeper)

The current Windows MSI is unsigned and the macOS app is ad-hoc signed only,
so Windows SmartScreen and macOS Gatekeeper may warn or block the first
install/launch. That is expected for this build; follow the per-app approval
steps in the [Windows guide](/docs/desktop-windows) or
[macOS guide](/docs/desktop-macos). Never disable SmartScreen or Gatekeeper
globally. If you are unsure the file is genuine, verify its checksum first
(see below) — only continue when the hash matches `SHA256SUMS.txt`.

## Checksum mismatch

If `sha256sum -c`, `shasum -a 256`, or `Get-FileHash` output does not match
the corresponding line in `SHA256SUMS.txt`, the download is incomplete or
altered. Delete the file and re-download it from the
[latest release](https://github.com/d-kavinraja/revora/releases/latest) (see
[Downloads & checksums](/docs/desktop-downloads)). Do not install a file whose
checksum differs.

## Windows: installer won't run / "protected your PC"

Confirm you ran the extracted `Revora.Cloud.msi` (not the ZIP), accepted the
UAC prompt, and — for the SmartScreen warning — chose **More info → Run
anyway** after verifying the checksum. If the wizard reports an error,
re-download and verify the checksum, then retry.

## macOS: "app cannot be opened" / damaged app message

The app is ad-hoc signed, not notarized; Gatekeeper's first-launch block is
expected. Right-click the app → **Open** → **Open**. If still blocked, use
**System Settings → Privacy & Security → Open Anyway** once. See the
[macOS guide](/docs/desktop-macos) — including why no `chmod` command is
needed for the ZIP, whose executable is already stored with permission
`0755`. Do not run broad recursive permission changes or disable Gatekeeper.

## Linux: dependency errors during DEB/RPM install

- **DEB:** install the local file so `apt` resolves dependencies:
  `sudo apt install ./revora-cloud.deb`. If a previous attempt left the
  package unconfigured, run `sudo apt install -f`, then retry. The package
  needs the WebKitGTK 4.1 / GTK 3 runtime libraries (`libwebkit2gtk-4.1-0`,
  `libgtk-3-0`, `libayatana-appindicator3-1`, plus `curl` and `wget`).
- **RPM:** install the local file so `dnf` resolves dependencies:
  `sudo dnf install ./revora-cloud.rpm`. Do not force the install with
  `--nodeps`; instead update the system (`sudo dnf upgrade`) and retry.
  Fedora 41 install/removal is verified; RHEL-compatible distributions are
  expected to work but were not individually tested — see the
  [RPM guide](/docs/desktop-linux-rpm).

## Linux: "Permission denied" launching the AppImage

The downloaded AppImage is not executable until you make it so:

```bash
chmod +x revora-cloud.AppImage
./revora-cloud.AppImage
```

Only change the bit on this file. If the AppImage fails with a FUSE/mount
error instead, your distribution is missing the FUSE runtime AppImages need
to mount; install your distribution's FUSE package for AppImages
(commonly `fuse`/`libfuse2`) and retry, or use the
[DEB](/docs/desktop-linux-debian)/[RPM](/docs/desktop-linux-rpm) package.

## Linux: app missing from the application menu

For DEB/RPM installs the package provides
`/usr/share/applications/revora-cloud.desktop`. Check the package is really
installed (`dpkg -l revora-cloud` on Debian-based systems,
`rpm -q revora-cloud` on RPM-based systems), confirm the file exists, and
log out and back in (or restart your desktop shell) so menus refresh. The
AppImage does not install a menu entry — launch it from a terminal as shown
in the [AppImage guide](/docs/desktop-linux-appimage).

## Linux: Wayland vs. X11

No Wayland- or X11-specific configuration ships in the Linux packages; the
app is a standard WebKitGTK window. A blank or crashing window that happens
only in one session type is not a documented package setting — capture your
distribution, desktop environment, and session type (Wayland/X11) when
reporting the issue, and try the other session type to confirm the scope.

## The app opens but sign-in or pages fail

Revora Cloud Desktop opens the deployed Revora Cloud site
(`https://revora-pr.vercel.app/`) and needs internet access to it. If the
window is blank or sign-in loops, open the same URL in your browser: if the
browser cannot reach it either, the problem is network/deployment side, not
the desktop package. Provider keys and model routing are configured in the
web app (**Settings → Providers / API keys / Routing**), not in the desktop
app — see [AI providers & kLLM](/docs/providers-and-kllm).

## Uninstall left files behind

Removing the desktop app (Windows uninstall, dragging the macOS app to
Trash, `apt remove`/`dnf remove`, or deleting the AppImage) removes the
program and shortcuts/menu entries, but local WebKit cache/app data may
remain in your user profile (`~/Library/Application Support` /
`~/Library/Caches` on macOS, `~/.local/share` / `~/.cache` on Linux,
profile AppData on Windows). Those are ordinary user files and safe to
delete manually if you want a complete local cleanup. Uninstalling never
deletes your Revora Cloud account or cloud-side data; to remove those, use
the web app.
