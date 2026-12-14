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

## Signing and notarization

Current builds are **ad-hoc signed and not notarized**. Gatekeeper may refuse
a plain double-click; use right-click → Open (or
`xattr -dr com.apple.quarantine "/Applications/Revora Cloud.app"`). Never
describe these builds as signed or notarized.

A future signed release needs an Apple Developer account, a Developer ID
Application certificate and notarization credentials stored only in CI
secrets, wired into the Tauri macOS configuration, and verified with
`codesign`, `spctl` and `stapler validate`.

## Install

Open the DMG, drag **Revora Cloud** to Applications, eject and launch.
Closing the window hides the app to the Dock; quit with Cmd+Q. Uninstall by
deleting the app and, optionally, its per-user data folder for
`com.revora.cloud`.

## CI

`.github/workflows/desktop-macos.yml` on `macos-latest`, manual dispatch
only. It produces the `revora-cloud-macos-universal` artifact (DMG + APP zip
+ checksums + logs + verification report). Authenticated GUI flows cannot be
tested on a headless runner and are marked as such.
