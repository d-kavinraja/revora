---
id: desktop-macos
title: Install on macOS
sidebar_label: macOS Install
slug: /desktop-macos
section: Desktop App
order: 19
description: Install Revora Cloud Desktop on macOS from the DMG or app ZIP (universal Intel + Apple silicon), handle Gatekeeper for the unsigned build, and uninstall it.
---

# Install on macOS

Revora Cloud Desktop for macOS ships as a **universal** application (one
binary for both Apple silicon and Intel, verified in the shipped app). The
app is version 1.0.0, bundle identifier `com.revora.cloud`, and its bundle
declares a minimum system version of macOS 10.13. Two packages contain the
same app — choose either:

- `Revora Cloud.dmg` — standard disk-image installer.
- `Revora Cloud.app.zip` — the application itself, archived.

## 1. Download and verify

1. Download
   [Revora Cloud.dmg](https://github.com/d-kavinraja/revora/releases/latest/download/Revora%20Cloud.dmg)
   (or
   [Revora Cloud.app.zip](https://github.com/d-kavinraja/revora/releases/latest/download/Revora%20Cloud.app.zip))
   and
   [SHA256SUMS.txt](https://github.com/d-kavinraja/revora/releases/latest/download/SHA256SUMS.txt)
   from the latest [GitHub Release](https://github.com/d-kavinraja/revora/releases/latest).
2. (Recommended) Verify the checksums as shown in
   [Downloads & checksums](/docs/desktop-downloads). If a hash does not
   match `SHA256SUMS.txt`, re-download instead of installing.

## 2a. Install from the DMG

1. Double-click `Revora Cloud.dmg` to open it.
2. Drag **Revora Cloud.app** into the **Applications** folder.
3. Eject the disk image.

## 2b. Install from the app ZIP

1. Double-click `Revora Cloud.app.zip`. Finder extracts
   `Revora Cloud.app`.
2. Drag **Revora Cloud.app** into **Applications**.

> [!NOTE]
> **No permission-changing command is needed for the ZIP.** The shipped
> `Revora Cloud.app.zip` already stores the application executable
> (`Contents/MacOS/pake-revoracloud`) with executable permission (`0755`),
> and Finder extraction preserves it. Do not run `chmod` on the app — there
> is nothing to fix. If you extract with a third-party tool, make sure it
> preserves file permissions, which Finder does by default.

## 3. Launch the app (Gatekeeper)

The current macOS build is **ad-hoc signed only** (not notarized by Apple),
and files downloaded in a browser carry the quarantine attribute. The first
launch may therefore be blocked by Gatekeeper with a message that the app
"cannot be opened" or is from an unidentified developer. This is expected
for an unsigned build — the app is not broken.

Safe ways to launch it:

1. In **Applications**, **right-click** (or Control-click)
   **Revora Cloud.app** and choose **Open**, then confirm **Open** in the
   dialog. This one-time approval is the simplest method.
2. If macOS still blocks it, open **System Settings → Privacy & Security**
   and, under the security message for Revora Cloud, click
   **Open Anyway**, then authenticate. You may need to repeat this once.

On first successful launch the app opens the deployed Revora Cloud site
(`https://revora-pr.vercel.app/`) in its own window. Sign in there with your
normal Revora account, exactly as in the browser. The desktop app does not
run a local backend — see the [overview](/docs/desktop-overview).

> [!WARNING]
> Never disable Gatekeeper globally (for example with
> `sudo spctl --master-disable`) to run Revora Cloud. Use the per-app
> **Open** / **Open Anyway** approval above. Only approve the app if you
> downloaded it from the Revora workflow linked above and its checksum
> matches `SHA256SUMS.txt`.

## 4. Uninstall

1. Quit Revora Cloud (`Cmd+Q`, or right-click its Dock icon → **Quit**).
2. In **Applications**, drag **Revora Cloud.app** to the Trash and empty the
   Trash.

Removing the app deletes the application bundle only. Local WebKit/app data
for bundle identifier `com.revora.cloud` may remain under
`~/Library/Application Support/com.revora.cloud` and
`~/Library/Caches/com.revora.cloud`; delete those folders only if you want a
complete local cleanup. Uninstalling the desktop app does **not** delete
your Revora Cloud account or any cloud-side data — that data lives on the
deployed instance, not in the desktop app.
