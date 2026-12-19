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
  rpm patchelf cpio desktop-file-utils
```

`rpm` is needed for RPM output, `patchelf` for AppImage tooling,
`desktop-file-utils` for `desktop-file-validate`, `cpio` for RPM payload
extraction. On Fedora/RHEL build hosts use `libappindicator-gtk3-devel` and
`rpm-build`.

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

## Download and artifact layout

The workflow uploads exactly one ZIP artifact, **`revora-cloud-linux-x64`**,
which contains exactly:

```text
installers/
├── revora-cloud.deb
├── revora-cloud.rpm
├── revora-cloud.AppImage
└── SHA256SUMS.txt
```

Extract the ZIP and open the `installers/` folder - the ZIP itself is not the
installer. Build logs, verification report and per-file checksums stay on the
runner and in the workflow job log; they are not part of the download.

## Install

### DEB / RPM (recommended)

Open the package with your distribution's software center (or
`sudo apt install ./revora-cloud.deb` / `sudo dnf install ./revora-cloud.rpm`)
and authorize the install. The package automatically installs:

- the Revora Cloud executable under `/usr/bin`,
- the icon under `/usr/share/icons/hicolor`,
- an application-menu entry for Revora Cloud (the entry's `Name` is the package
  name, `revora-cloud`).

Launch it from the application menu (and pin it there if desired). Packages do
not create a desktop icon; that is standard Linux behaviour, and some desktops
(GNOME) do not show desktop icons at all. Uninstall through the software center
or your package manager.

RPM packages are unsigned, so `dnf` may need `--nogpgcheck` for a local file.

### AppImage

The AppImage is a single portable file:

1. Download `revora-cloud.AppImage`.
2. Make it executable - browsers do not preserve the executable bit:
   `chmod +x revora-cloud.AppImage`.
3. Run it: `./revora-cloud.AppImage`.

It does **not** create an application-menu entry by itself. For menu
integration use an AppImage integration tool such as **Gear Lever** or
**AppImageLauncher**, or move the file to a stable location first (integration
entries point at the file's path). Remove the AppImage by deleting it (and any
integration entry the tool created).

The app never writes integration files into `~/.local/share/applications`
behind your back.

## Troubleshooting

- Missing appindicator library: install `libayatana-appindicator3-dev`.
- AppImage/linuxdeploy failures: retry with `NO_STRIP=1`, or prefer the DEB.
- Wayland input quirks: try `PAKE_LINUX_WEBKIT_SAFE_MODE=0` or `=1`, or use
  the DEB/RPM on affected compositors.
- Blank window: usually a missing WebKitGTK runtime on the target machine;
  the DEB declares its dependencies.
- Flatpak and Snap are intentionally not supported in this phase.

## CI

`.github/workflows/desktop-linux.yml` on `ubuntu-24.04` (pull requests touching
`desktop/**` or the workflow, manual dispatch, and reusable `workflow_call` for
the future release pipeline). It verifies all three formats, installs
and removes the DEB on the runner (checking the installed binary, desktop
entry, icon and cleanup), and installs and removes the RPM in a Fedora
container with its scriptlets enabled (runtime WebKit dependencies are not
installed in that headless container).
