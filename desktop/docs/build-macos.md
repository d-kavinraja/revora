# Building and installing Revora Cloud on macOS

## Prerequisites

- macOS with Xcode Command Line Tools (`xcode-select --install`)
- Git, Node.js ≥ 22.12, Python 3
- Rust via rustup, plus both targets for a universal build:
  `rustup target add aarch64-apple-darwin x86_64-apple-darwin`

macOS packages cannot be cross-built from Windows or Linux.

## Build

From the repository root:

```bash
bash ./desktop/scripts/bootstrap-pake.sh
bash ./desktop/scripts/build-macos.sh universal   # universal DMG
bash ./desktop/scripts/build-macos.sh app         # universal .app, zipped
python3 ./desktop/scripts/verify-build.py macos
```

`app` adds `--multi-arch` so the APP is universal too. The script validates
Pake's JSON output (a `.app` is a directory, so existence and
`Contents/Info.plist` are checked rather than file size) and zips the APP so it
can be checksummed and uploaded as one artifact.

### DMG background

The DMG window is 680×420 with the app at (190,250) and the Applications
shortcut at (500,250). `desktop/icons/dmg-background.png` (1360×840, 2×) is
injected into the pinned Pake template only for DMG runs, and the original
file is restored byte-for-byte on success, failure or interrupt by an EXIT trap.
The pin and packaging dependencies are unchanged.

## Signing and notarization

Current builds are **ad-hoc signed and not notarized**. Gatekeeper will block
the first launch of a downloaded app. The normal user flow is:

1. Download the artifact ZIP and extract it.
2. Open `Revora Cloud.dmg`.
3. Drag **Revora Cloud** into **Applications**.
4. Eject the DMG.
5. If macOS blocks the first launch: right-click the app → **Open**, or use
   **System Settings → Privacy & Security → Open Anyway**.

The DMG background does not remove Gatekeeper warnings. Never describe these
builds as signed or notarized, and do not present
`xattr -dr com.apple.quarantine` as the standard instruction.

A fully seamless launch needs an Apple Developer account, a Developer ID
Application certificate and notarization credentials stored only in CI
secrets, wired into the Tauri macOS configuration and verified with
`codesign`, `spctl` and `stapler validate`.

**PKG is not part of this phase.** Tauri's macOS bundler provides `app` and
`dmg` only; a `.pkg` would need custom `pkgbuild`/`productbuild` steps and
Developer ID Installer signing. An unsigned PKG is usually worse for users
than a DMG, because the installer itself is blocked. Re-evaluate PKG only
when signing credentials exist.

## Download and artifact layout

The workflow uploads exactly one ZIP artifact,
**`revora-cloud-macos-universal`**, which contains exactly:

```text
installers/
├── Revora Cloud.dmg
├── Revora Cloud.app.zip
└── SHA256SUMS.txt
```

Extract the ZIP, open the `installers/` folder and use the DMG (recommended) or
the APP zip (secondary). The ZIP itself is not the installer. Build logs,
verification report and per-file checksums stay on the runner and in the
workflow job log; they are not part of the download.

## Install and uninstall

Open the DMG, drag **Revora Cloud** to Applications, eject and launch.
Closing the window hides the app to the Dock; quit with Cmd+Q. Uninstall by
deleting the app and, optionally, its per-user data under
`~/Library/Application Support/com.revora.cloud`.

## CI

`.github/workflows/desktop-macos.yml` on `macos-latest` (pull requests touching
`desktop/**` or the workflow, manual dispatch, and reusable `workflow_call` for
the future release pipeline). Authenticated GUI flows cannot be tested on a
headless runner and are reported as not tested.
