# Building and installing Revora Cloud on Linux

## Prerequisites

A Debian/Ubuntu-based build host is the reference environment (Pake's Linux
CI uses Ubuntu). Git, Node.js ≥ 22.12, Rust via rustup, and:

```bash
sudo apt-get update
sudo apt-get install -y \
  libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev \
  librsvg2-dev libsoup-3.0-dev libjavascriptcoregtk-4.1-dev \
  build-essential curl wget file libxdo-dev libssl-dev pkg-config \
  rpm patchelf
```

`rpm` is needed for RPM output; `patchelf` for AppImage tooling. On
Fedora/RHEL build hosts use `libappindicator-gtk3-devel` and `rpm-build`.

## Build

From the repository root:

```bash
bash ./desktop/scripts/bootstrap-pake.sh
bash ./desktop/scripts/build-linux.sh deb,rpm,appimage
python3 ./desktop/scripts/verify-build.py linux
```

Other Pake formats (`zst`, ARM64 variants) can be requested, but the first
release covers x86_64 DEB, RPM and AppImage. Pake can report overall success
with one failed format only in `warnings`, so the script re-checks every
requested format.

## Install

- **DEB**: `sudo apt install ./revora-cloud_*.deb`
- **RPM**: `sudo dnf install ./revora-cloud-*.rpm`
- **AppImage**: `chmod +x revora-cloud-*.AppImage && ./revora-cloud-*.AppImage`

The DEB/RPM install the icon and a "Revora Cloud" launcher entry. Uninstall
with the distribution's package manager; AppImage uninstall is deleting the
file. Per-user WebView data persists until removed manually.

## Troubleshooting

- Missing appindicator library: install `libayatana-appindicator3-dev`.
- AppImage/linuxdeploy failures: retry with `NO_STRIP=1`, or prefer the DEB.
- Wayland input quirks: try `PAKE_LINUX_WEBKIT_SAFE_MODE=0` or `=1`, or use
  the DEB/RPM on affected compositors.
- Blank window: usually a missing WebKitGTK runtime on the target machine;
  the DEB declares its dependencies.

## CI

`.github/workflows/desktop-linux.yml` on `ubuntu-24.04`, manual dispatch
only. It verifies all three formats, installs/removes the DEB on the runner
and the RPM in a Fedora container, and uploads `revora-cloud-linux-x64`.
