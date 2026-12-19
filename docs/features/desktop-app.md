# Revora Cloud desktop app

The Revora Cloud desktop app is a native window around the deployed Revora
Cloud website. It is a convenience shell for people who want Revora as an
installed application instead of a browser tab.

- Website loaded: <https://revora-pr.vercel.app/>
- Application name / window title: **Revora Cloud**
- Bundle identifier: `com.revora.cloud`
- Application version: `1.0.0` (independent of the Revora repository version)

**It requires an internet connection.** All product behaviour - authentication,
repositories, reviews, chat, providers, settings - stays on the deployed website
and its backend. The desktop shell adds a window, an installer and a persistent
WebView profile; it contains no Revora server, database or repository engine.

## What it is not

This is **not Revora Local**. It does not run the backend, SQLite/JSON storage,
PostgreSQL, the review pipeline, the retrieval engine or a local repository
engine, and it does not provide offline analysis. Revora Local is the
self-hosted browser UI plus backend described in
[Unified deployment](../architecture/unified-deployment.md); that runtime is not
packaged here. The desktop shell is a website wrapper only.

## Architecture

The shell is built with [Pake](https://github.com/tw93/Pake) (Tauri 2 plus the
operating system's WebView: WebView2 on Windows, WKWebView on macOS,
WebKitGTK on Linux). Pake is fetched from source at a pinned revision recorded
in `desktop/config/pake-revision.txt` and is never committed; the GitHub
workflows bootstrap it from a clean checkout.

The configuration is `desktop/config/revora-app.json`, validated against the
cached upstream schema by `desktop/scripts/validate-config.py`:

| Setting | Value |
|---|---|
| URL | `https://revora-pr.vercel.app/` |
| Name / title | Revora Cloud |
| Identifier | `com.revora.cloud` |
| Version | 1.0.0 |
| Window | 1440×900, minimum 1024×680, native decorations |
| Profile | Persistent (`incognito: false`), last URL restored |
| Downloads | System Downloads directory (`downloadDir: ""`) |
| New windows | Enabled for auth popups |
| Internal navigation | `revora-pr.vercel.app` (`safeDomain`) |

External links open in the default browser. Top-level navigations (the GitHub
OAuth hand-off) stay in the app; the OAuth callback returns to the Revora
origin, which is inside `safeDomain`.

Icons are derived from the existing Revora logo
(`frontend/public/revora-logo.png`) by `desktop/scripts/make-icons.py`.

## Supported platforms

| Platform | Architecture | Formats |
|---|---|---|
| Windows | x64 | MSI (ARM64 is not built) |
| macOS | Universal (Apple Silicon + Intel) | DMG, zipped APP |
| Linux | x86_64 | DEB, RPM, AppImage |

Installers are produced **only** by the native GitHub Actions runners in
`.github/workflows/desktop-{windows,macos,linux}.yml`; no local compilation is
required. Artifacts are uploaded to the workflow run and are not published as a
GitHub Release.

## Install

Installers are published as GitHub Release assets (the stable `releases/latest/download/<filename>` links used by the website) and are also available as CI artifacts. Release assets:

| Platform | Release assets |
|---|---|
| Windows x64 | `Revora.Cloud.msi` |
| macOS universal | `Revora.Cloud.dmg`, `Revora.Cloud.app.zip` |
| Linux x64 | `revora-cloud.deb`, `revora-cloud.rpm`, `revora-cloud.AppImage` |
| All platforms | `SHA256SUMS.txt` (combined manifest) |

The release workflow attaches them from the platform artifacts; each artifact ZIP contains exactly one top-level folder, `installers/`, with the platform installers and that platform's `SHA256SUMS.txt` (same artifact names as before: `revora-cloud-windows-x64`, `revora-cloud-macos-universal`, `revora-cloud-linux-x64`). The ZIP itself is not the installer. Logs, verification reports and per-file checksums stay in the workflow job log and are never uploaded as separate artifacts. Verify every file against `SHA256SUMS.txt` before installing.

### Windows

Extract the artifact and run `Revora.Cloud.msi` (per-machine, elevation required). It installs to `Program Files\Revora Cloud` and creates Desktop and Start Menu shortcuts plus an uninstall entry. The MSI is not Authenticode-signed, so SmartScreen may show an unknown-publisher warning. Uninstall from Settings → Apps; the per-user WebView profile is kept.

### macOS

1. Extract the artifact ZIP.
2. Open `Revora.Cloud.dmg`.
3. Drag **Revora Cloud** into **Applications**.
4. Eject the DMG.
5. If macOS blocks the first launch: right-click the app → **Open**, or use **System Settings → Privacy & Security → Open Anyway**.

Builds are currently **ad-hoc signed and not notarized**; the DMG background does not remove Gatekeeper warnings. `Revora.Cloud.app.zip` is a secondary direct-launch option. Quit with Cmd+Q. Uninstall by deleting the app.

### Linux

- **DEB/RPM (recommended):** open the package in the software center, or run `sudo apt install ./revora-cloud.deb` / `sudo dnf install ./revora-cloud.rpm`. The package installs the executable, the icon and an application-menu entry for Revora Cloud (the entry's `Name` is the package name, `revora-cloud`); launch from the menu. Packages do not create a desktop icon. Uninstall through the package manager.
- **AppImage:** `chmod +x revora-cloud.AppImage && ./revora-cloud.AppImage`. It creates no menu entry by itself; use Gear Lever/AppImageLauncher if you want integration. Uninstall by deleting the file.

See [desktop/README.md](../../desktop/README.md) and the per-platform guides in `desktop/docs/` for details.

## Authentication and sessions

The app uses the website's existing authentication, unchanged:

- GitHub OAuth is a full-page flow: the site mints a single-use state, redirects
  to GitHub, returns to `/auth/callback` on the same origin, exchanges the code
  through the same-origin BFF, and sets the HttpOnly `revora_auth_token`
  session cookie. The desktop shell never sees or stores tokens.
- The WebView profile is persistent, so cookies and local storage survive
  closing and reopening the app.
- On self-hosted deployments that enable it, the website's local workspace
  option is also available; that is the website's feature, not a desktop
  runtime.
- Third-party providers can, by policy, refuse embedded browsers. The app does
  not bypass such restrictions; if a provider blocks sign-in, complete that
  sign-in in a regular browser. GitHub sign-in is known to work in the Windows
  WebView2 reference build; macOS and Linux WebView behaviour is verified only
  after their builds run.

## Downloads, uploads, clipboard

- Downloads go to the system Downloads directory.
- File uploads use the native file picker through the WebView.
- Clipboard and browser permissions depend on the platform WebView and are
  exercised manually; see the build docs.

## Troubleshooting

- **macOS: "app is damaged" or Gatekeeper blocks launch** - expected for an
  unsigned build; right-click → Open, or remove the quarantine attribute.
- **Linux: blank window** - usually a missing WebKitGTK runtime; install the
  DEB so dependencies are resolved.
- **A login provider refuses sign-in** - embedded-browser policy; use a normal
  browser for that provider.
- **Session lost after an update** - the profile is per-user data keyed by
  `com.revora.cloud`; removing it signs you out.
- **Website unreachable** - the shell shows the WebView/Pake error page; it
  never fakes a successful load.

## Building and releasing

The build system lives in [`desktop/`](../../desktop/README.md). Each workflow
runs on pull requests that touch `desktop/**` or the workflow file itself, on
demand (`workflow_dispatch`), and as a reusable workflow (`workflow_call`) for
the future release pipeline. It uses `contents: read`, builds on a native
runner, verifies every requested format, stages the user-facing installers and
uploads exactly one artifact per platform. Build logs, verification reports and
per-file checksums stay in the job log.

To get installers: open Actions, choose a workflow (desktop pull requests run
them automatically), run it if needed, and download its single artifact
(`revora-cloud-windows-x64`, `revora-cloud-macos-universal` or
`revora-cloud-linux-x64`).

Version tags run `desktop-release.yml`: it validates the tag, reuses these
workflows through `workflow_call`, assembles and verifies the installers, and
publishes a GitHub Release after a second checksum verification (the `publish`
job waits for the `desktop-release` environment approval when reviewers are
configured). The v1.4.0 release is the first one published this way.

## Verification status

Honest status at the time of writing:

| Claim | Status |
|---|---|
| Desktop configuration, scripts, workflows, docs implemented in this repository | Yes |
| Unit tests and static validation of the current tree | Yes (94 desktop tests) |
| Workflows executed on GitHub Actions | Last executed for `a8b2993`: all three succeeded (Windows, macOS, Linux). |
| Windows MSI / macOS DMG+APP / Linux DEB+RPM+AppImage produced from this repository | Yes for `a8b2993`; the artifact ZIPs were downloaded and checked |
| Installers structurally verified | Yes for `a8b2993`: MSI identity/shortcuts, macOS universal binary and code signature, DEB/RPM/AppImage payloads and desktop entries |
| Application installed and launched | On `a8b2993`: Windows MSI install/launch-smoke/uninstall passed; Linux DEB install/remove and RPM container install/remove passed; no macOS install test (headless runner) |
| Authenticated flows tested | Not in CI; the Windows reference build confirmed login persistence in the earlier project |
| macOS signing/notarization | Not configured (unsigned by decision) |

The separate reference project in `Revora-Files\Revora-Cloud-Apps` produced a
verified Windows MSI that was installed, launched, login-tested and
uninstalled. That is evidence the approach works; it is not evidence that this
repository's build has run.
