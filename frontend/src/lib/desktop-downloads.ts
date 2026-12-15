import { REVORA } from './site.ts';

/**
 * Revora Cloud Desktop downloads.
 *
 * Single source of truth for every desktop installer link used by the landing
 * page, /desktop and the documentation. The installers are GitHub Release
 * assets, addressed through the stable `releases/latest/download/<filename>`
 * URL, so no GitHub API call is made at runtime: the links are plain constants
 * that work without JavaScript and without an API rate limit.
 *
 * Asset filenames must match the release assets exactly. GitHub stores them
 * with unsafe characters replaced by dots (`Revora.Cloud.msi`, not
 * `Revora Cloud.msi`), so always use the stored names. The release workflow
 * attaches them from `desktop/scripts/prepare-release.py`.
 *
 * For a new release only this file changes: the displayed `tag`/`version` and
 * `pageUrl` here, while every download URL stays on the stable
 * `releases/latest/download/` prefix.
 */

/** Repository release that ships the desktop installers. */
export const DESKTOP_RELEASE = {
  tag: 'v1.4.0',
  version: '1.4.0',
  /**
   * True now that the v1.4.0 assets are published and verified. When false the
   * UI offers the expiring Actions artifacts instead of dead release links.
   */
  published: true,
  /** Newest release page, whatever its tag. */
  latestPageUrl: `${REVORA.github.repo}/releases/latest`,
  /** This release's notes page. */
  pageUrl: `${REVORA.github.repo}/releases/tag/v1.4.0`,
  /** Combined checksum manifest attached to the release. */
  checksumFile: 'SHA256SUMS.txt',
} as const;

export type DesktopPlatform = 'Windows' | 'macOS' | 'Linux';

export interface DesktopAsset {
  readonly id: string;
  /** Exact release asset filename. */
  readonly file: string;
  readonly label: string;
  readonly platform: DesktopPlatform;
  readonly format: string;
  /** Preferred package for the platform, shown as the primary button. */
  readonly primary: boolean;
  readonly url: string;
}

const assetUrl = (file: string): string =>
  `${REVORA.github.repo}/releases/latest/download/${encodeURIComponent(file)}`;

export const DESKTOP_ASSETS: readonly DesktopAsset[] = [
  {
    id: 'windows-msi',
    file: 'Revora.Cloud.msi',
    label: 'Windows installer (MSI)',
    platform: 'Windows',
    format: 'MSI',
    primary: true,
    url: assetUrl('Revora.Cloud.msi'),
  },
  {
    id: 'macos-dmg',
    file: 'Revora.Cloud.dmg',
    label: 'macOS disk image (DMG)',
    platform: 'macOS',
    format: 'DMG',
    primary: true,
    url: assetUrl('Revora.Cloud.dmg'),
  },
  {
    id: 'macos-app-zip',
    file: 'Revora.Cloud.app.zip',
    label: 'macOS application (ZIP)',
    platform: 'macOS',
    format: 'ZIP',
    primary: false,
    url: assetUrl('Revora.Cloud.app.zip'),
  },
  {
    id: 'linux-deb',
    file: 'revora-cloud.deb',
    label: 'Linux Debian package (DEB)',
    platform: 'Linux',
    format: 'DEB',
    primary: true,
    url: assetUrl('revora-cloud.deb'),
  },
  {
    id: 'linux-rpm',
    file: 'revora-cloud.rpm',
    label: 'Linux RPM package (RPM)',
    platform: 'Linux',
    format: 'RPM',
    primary: false,
    url: assetUrl('revora-cloud.rpm'),
  },
  {
    id: 'linux-appimage',
    file: 'revora-cloud.AppImage',
    label: 'Linux portable app (AppImage)',
    platform: 'Linux',
    format: 'AppImage',
    primary: false,
    url: assetUrl('revora-cloud.AppImage'),
  },
];

/** Download for the combined SHA-256 manifest of all installers. */
export const DESKTOP_CHECKSUM_URL = assetUrl(DESKTOP_RELEASE.checksumFile);

/** Installer assets for one platform, primary package first. */
export function desktopAssets(platform: DesktopPlatform): readonly DesktopAsset[] {
  return DESKTOP_ASSETS.filter((asset) => asset.platform === platform).sort(
    (a, b) => Number(b.primary) - Number(a.primary),
  );
}

/**
 * Assets the UI may offer right now. Empty while the release is unpublished, so
 * no button ever points at an asset that does not exist yet.
 */
export function availableDesktopAssets(): readonly DesktopAsset[] {
  return DESKTOP_RELEASE.published ? DESKTOP_ASSETS : [];
}
