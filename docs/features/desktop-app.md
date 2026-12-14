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

### Windows

Run the MSI (per-machine, elevation required). It installs to
`Program Files\Revora Cloud` and creates Desktop and Start Menu shortcuts plus
an uninstall entry. Uninstall from Settings → Apps; the per-user WebView
profile is kept.

### macOS

Open the DMG and drag **Revora Cloud** to Applications. Builds are currently
**ad-hoc signed and not notarized**, so Gatekeeper may require
right-click → Open on first launch. Quit with Cmd+Q. Uninstall by deleting the
app.

### Linux

- DEB: `sudo apt install ./revora-cloud_*.deb`
- RPM: `sudo dnf install ./revora-cloud-*.rpm`
- AppImage: `chmod +x revora-cloud-*.AppImage && ./revora-cloud-*.AppImage`

See [desktop/README.md](../../desktop/README.md) for distribution-specific notes.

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
is manual (`workflow_dispatch`), uses `contents: read`, builds on a native
runner, verifies every requested format and uploads artifacts with checksums,
logs and a verification report.

To get installers: push the branch (after approval), open Actions, choose a
workflow, run it, and download the artifact (`revora-cloud-windows-x64`,
`revora-cloud-macos-universal`, `revora-cloud-linux-x64`).

No automatic release or tag-triggered publishing exists. A GitHub Release can be
added later as a separate approved process once the artifacts are proven.

## Verification status

Honest status at the time of writing:

| Claim | Status |
|---|---|
| Desktop configuration, scripts, workflows, docs implemented in this repository | Yes |
| Workflows syntactically validated and unit-tested locally | Yes |
| Workflows executed on GitHub Actions | Not yet (requires authorization) |
| Windows MSI / macOS DMG+APP / Linux DEB+RPM+AppImage produced from this repository | Not yet |
| Installers structurally verified | Not yet (scripts ready; native checks run in CI) |
| Application installed and launched from this repository's build | Not yet |
| Authenticated flows tested | Not yet in CI; Windows reference build confirmed login persistence in the earlier project |
| macOS signing/notarization | Not configured (unsigned by decision) |

The separate reference project in `Revora-Files\Revora-Cloud-Apps` produced a
verified Windows MSI that was installed, launched, login-tested and
uninstalled. That is evidence the approach works; it is not evidence that this
repository's build has run.
