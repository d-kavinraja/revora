# Building and installing Revora Cloud on Windows

## Prerequisites

- Windows 10/11 x64
- Git, Node.js ≥ 22.12, Python 3 (verification scripts)
- Rust via rustup (the pin in `desktop/config/pake-revision.txt` is used)
- Visual Studio Build Tools with "Desktop development with C++"
- WebView2 runtime (preinstalled on current Windows; the installer handles
  end-user machines the usual Tauri way)

## Build

From the repository root:

```powershell
./desktop/scripts/bootstrap-pake.ps1
./desktop/scripts/build-windows.ps1 -Target x64
python ./desktop/scripts/verify-build.py windows
./desktop/scripts/inspect-msi.ps1
```

Optional variants: `-Target arm64` (needs ARM64 build tools; not built by
default) and `-KeepBinary` (standalone executable).

The build script requires the Pake checkout at the pinned revision and a
built CLI. It runs Pake with `--config ... --json` and reports success only
when the exit code, the JSON result and every reported output agree. The
first build compiles Rust dependencies and can take 10-20 minutes.

### WiX download timeout

Tauri's bundler downloads WiX 3.14 itself. When that download times out, the
script seeds `%LOCALAPPDATA%\tauri\WixTools-3.14.1` with a hash-verified zip.
No action is needed unless the script's logic is replaced.

## Download and artifact layout

The workflow uploads two ZIP artifacts:

- **`revora-cloud-windows-x64`** (user-facing) contains exactly:

  ```text
  installers/
  ├── Revora Cloud.msi
  └── SHA256SUMS.txt
  ```

- `revora-cloud-windows-x64-diagnostics` contains the build log, the Pake
  stderr log, the Pake result JSON, the verification report and the
  individual `.sha256` files.

GitHub delivers both as ZIP files. Extract the user artifact, **open the
`installers/` folder**, and run the MSI - the ZIP is not the installer.

## Install

Run `Revora Cloud.msi` (per-machine, elevation required). It installs to
`Program Files\Revora Cloud` and creates a Desktop shortcut, a Start Menu
entry and an uninstall entry.

The MSI is not Authenticode-signed, so Windows SmartScreen may warn about an
unknown publisher; choose "More info → Run anyway" if you trust the source.
Uninstall through Settings → Apps. The per-user WebView profile
(`%APPDATA%\com.revora.cloud`, `%LOCALAPPDATA%\com.revora.cloud`,
`%APPDATA%\Revora Cloud\EBWebView`) is left behind by design; delete it for a
clean slate.

## Verification

`verify-build.py windows` checks the artifact, checksums and (on Windows)
the MSI identity/shortcut tables. The workflow additionally runs
`test-install-windows.ps1`, which installs the MSI quietly, checks the
shortcuts, attempts a bounded launch smoke test (reported, not a GUI proof),
and uninstalls.

## CI

`.github/workflows/desktop-windows.yml` on `windows-latest`. The build is
manual-dispatch, plus a temporary push trigger on the desktop branch.
