---
id: desktop-overview
title: Revora Cloud Desktop — Overview
sidebar_label: Desktop Overview
slug: /desktop-overview
section: Desktop App
order: 16
description: What Revora Cloud Desktop is, which platforms and packages it ships for, and how it differs from Revora Local.
---

# Revora Cloud Desktop

**Revora Cloud Desktop** is a dedicated desktop application for the deployed
Revora Cloud platform. This build opens
[https://revora-pr.vercel.app/](https://revora-pr.vercel.app/) in its own
application window, so you sign in and work exactly as you do in the browser —
with a dock/taskbar presence, a desktop shortcut, and no browser tabs to manage.

> [!IMPORTANT]
> Revora Cloud Desktop is **not** a standalone local backend. It does not run
> the Revora server, the review pipeline, or any AI provider on your machine.
> Everything still executes on the deployed Revora Cloud instance you sign in
> to, using the providers, models, and API keys configured there.

## Availability

**Status: Available** - GitHub Release **v1.4.0** ships the desktop app (app
version 1.0.0) as described in
[Downloads & checksums](/docs/desktop-downloads) and
[release notes](https://github.com/d-kavinraja/revora/releases/tag/v1.4.0).

| Platform | Packages | Architecture | Install guide |
|---|---|---|---|
| Windows | `Revora.Cloud.msi` | 64-bit (x64) | [Install on Windows](/docs/desktop-windows) |
| macOS | `Revora.Cloud.dmg`, `Revora.Cloud.app.zip` | Universal (Apple silicon + Intel) | [Install on macOS](/docs/desktop-macos) |
| Linux (Debian-based) | `revora-cloud.deb` | 64-bit (x86_64) | [Debian, Ubuntu, Mint & Pop!_OS](/docs/desktop-linux-debian) |
| Linux (RPM-based) | `revora-cloud.rpm` | 64-bit (x86_64) | [Fedora & RPM distributions](/docs/desktop-linux-rpm) |
| Linux (portable) | `revora-cloud.AppImage` | 64-bit (x86_64) | [AppImage](/docs/desktop-linux-appimage) |

Not every Linux distribution is individually tested just because DEB, RPM,
and AppImage packages exist. Each Linux guide states exactly what was verified
and what is expected to work. See [Install on Linux](/docs/desktop-linux) for
the summary.

## What the desktop app does — and does not do

- Opens the deployed Revora Cloud site (`https://revora-pr.vercel.app/`) in a
  dedicated window with standard sign-in.
- Is installed and removed like any other desktop application on your OS.
- Does **not** bundle a local Revora backend, local review engine, or local
  model runtime.
- Does **not** replace the browser experience; the web app remains fully
  usable without the desktop app.

## Revora Cloud Desktop vs. Revora Local

These are two separate products. Do not confuse them.

| | Revora Cloud Desktop | Revora Local |
|---|---|---|
| Status | **Available** — this documentation covers it | **Planning and development** |
| Connects to | The deployed Revora Cloud platform | A future local-first application experience |
| Downloads | Windows, macOS, and Linux packages above | **None yet** — there is no Revora Local download |
| Local backend bundled | No | Planned as its own product; not part of the Cloud desktop installers |

Revora Local is being planned and developed as a separate local-first
application for local execution and local repository workflows. It is not
released, no installers exist for it, and the Cloud desktop packages on this
site do not contain it. When Revora Local is ready, it will be presented here
separately with its own availability status.

## Next steps

- [Downloads & checksums](/docs/desktop-downloads) — get the correct package
  for your operating system and verify it.
- [Install on Windows](/docs/desktop-windows) ·
  [Install on macOS](/docs/desktop-macos) ·
  [Install on Linux](/docs/desktop-linux)
- [Desktop troubleshooting](/docs/desktop-troubleshooting)
