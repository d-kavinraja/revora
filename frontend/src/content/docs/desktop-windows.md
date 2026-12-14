---
id: desktop-windows
title: Install on Windows
sidebar_label: Windows Install
slug: /desktop-windows
section: Desktop App
order: 18
description: Download, verify, install, launch, sign in to, and uninstall Revora Cloud Desktop on Windows (MSI).
---

# Install on Windows

Revora Cloud Desktop for Windows ships as a 64-bit MSI installer,
`Revora Cloud.msi` (version 1.0.0), requiring a 64-bit Windows installation
and administrator approval (UAC) to install.

## 1. Download and verify

1. Open the [Desktop Windows workflow](https://github.com/d-kavinraja/revora/actions/workflows/desktop-windows.yml)
   and download the `revora-cloud-windows-x64` artifact from the latest
   successful run.
2. Extract the ZIP. You will find `installers\Revora Cloud.msi` and
   `installers\SHA256SUMS.txt`.
3. (Recommended) Verify the checksum as shown in
   [Downloads & checksums](/docs/desktop-downloads). If the hash does not
   match `SHA256SUMS.txt`, re-download the file instead of installing it.
   See [Downloads & checksums](/docs/desktop-downloads) for the artifact
   expiry note.

## 2. Run the installer

Double-click `Revora Cloud.msi` and accept the Windows UAC prompt
(**Yes**) — the installer installs machine-wide under Program Files and
creates:

- a **Start Menu** shortcut named **Revora Cloud**,
- a **Desktop** shortcut named **Revora Cloud**, and
- an **Uninstall Revora Cloud** shortcut in the installation folder.

Follow the setup wizard to completion. No reboot is required.

> [!WARNING]
> **Windows SmartScreen warning:** because this MSI is unsigned, Windows may
> display "Windows protected your PC — Microsoft Defender SmartScreen
> prevented an unrecognized app from starting." This warning alone does not
> mean the installer is broken or malicious. Only continue if you downloaded
> the MSI from the Revora workflow above and its checksum matches
> `SHA256SUMS.txt`. To proceed: click **More info**, then **Run anyway**.
> Do not disable SmartScreen to install the app.

## 3. Launch and sign in

Launch **Revora Cloud** from the Start Menu or the desktop shortcut. The app
opens the deployed Revora Cloud site
(`https://revora-pr.vercel.app/`) in its own window. Sign in there with the
same account you use in the browser; your repositories, reviews, providers,
and keys are managed in the web app, exactly as in the browser. The desktop
app does not run a local backend — see the
[overview](/docs/desktop-overview).

Keep the app window open like any desktop program. It needs an internet
connection to reach the deployed Revora Cloud instance.

## 4. Uninstall

1. Quit Revora Cloud first.
2. Open **Windows Settings → Apps → Installed apps**, find
   **Revora Cloud**, and choose **Uninstall**. (Alternatively, run the
   **Uninstall Revora Cloud** shortcut from the installation folder.)
3. Confirm the removal.

Uninstalling removes the program files and its Start Menu/desktop shortcuts.
WebView cache files may remain under your Windows user profile, and removing
them is optional cleanup. Uninstalling the desktop app does **not** delete
your Revora Cloud account or any of your cloud-side data (repositories,
reviews, settings) — those live on the deployed instance, not in the desktop
app.
