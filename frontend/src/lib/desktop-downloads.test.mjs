import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  DESKTOP_ASSETS,
  DESKTOP_CHECKSUM_URL,
  DESKTOP_RELEASE,
  availableDesktopAssets,
  desktopAssets,
} from './desktop-downloads.ts';

const REPO = 'https://github.com/d-kavinraja/revora';
const PREFIX = `${REPO}/releases/latest/download/`;
const source = readFileSync(new URL('./desktop-downloads.ts', import.meta.url), 'utf8');
const docsDir = new URL('../content/docs/', import.meta.url);

// GitHub stores release asset names with unsafe characters replaced by dots.
const installerFiles = [
  'Revora.Cloud.msi',
  'Revora.Cloud.dmg',
  'Revora.Cloud.app.zip',
  'revora-cloud.deb',
  'revora-cloud.rpm',
  'revora-cloud.AppImage',
];

test('exactly six installer assets with unique ids and filenames', () => {
  assert.equal(DESKTOP_ASSETS.length, 6);
  assert.equal(new Set(DESKTOP_ASSETS.map((asset) => asset.id)).size, 6);
  assert.deepEqual(
    DESKTOP_ASSETS.map((asset) => asset.file).sort(),
    [...installerFiles].sort(),
  );
});

test('every asset uses the stable latest-release URL with an encoded filename', () => {
  for (const asset of DESKTOP_ASSETS) {
    assert.equal(asset.url, PREFIX + encodeURIComponent(asset.file));
    assert.ok(!asset.url.includes(' '), `${asset.id}: URL must be encoded`);
    // Compare the parsed origin and path, not a substring of the URL: a
    // substring check cannot prove which host a URL really points at.
    const parsed = new URL(asset.url);
    const repoUrl = new URL(REPO);
    assert.equal(parsed.origin, repoUrl.origin, `${asset.id}: must be on GitHub`);
    assert.ok(
      parsed.pathname.startsWith(`${repoUrl.pathname}/releases/latest/download/`),
      `${asset.id}: must point at the Revora release assets`,
    );
  }
  // The stored names contain only URL-safe characters, so nothing is encoded.
  assert.ok(DESKTOP_ASSETS.every((asset) => !asset.url.includes('%')));
});

test('the checksum manifest is linked separately and is not an installer', () => {
  assert.equal(DESKTOP_CHECKSUM_URL, PREFIX + 'SHA256SUMS.txt');
  assert.ok(!DESKTOP_ASSETS.some((asset) => asset.file === 'SHA256SUMS.txt'));
  assert.ok(!DESKTOP_ASSETS.some((asset) => asset.url === DESKTOP_CHECKSUM_URL));
});

test('platform groups expose every package with the primary first', () => {
  const counts = { Windows: 1, macOS: 2, Linux: 3 };
  for (const [platform, count] of Object.entries(counts)) {
    const assets = desktopAssets(platform);
    assert.equal(assets.length, count, platform);
    assert.equal(assets[0].primary, true, `${platform}: primary comes first`);
    assert.equal(assets.filter((asset) => asset.primary).length, 1, `${platform}: one primary`);
    assert.ok(assets.every((asset) => asset.platform === platform));
  }
});

test('the v1.4.0 release is published and offers every asset', () => {
  assert.equal(DESKTOP_RELEASE.tag, 'v1.4.0');
  assert.equal(DESKTOP_RELEASE.version, '1.4.0');
  assert.equal(DESKTOP_RELEASE.published, true);
  assert.deepEqual(availableDesktopAssets(), [...DESKTOP_ASSETS]);
});

test('availability is gated by the release flag and never mutates the catalog', () => {
  const before = [...DESKTOP_ASSETS];
  if (DESKTOP_RELEASE.published) {
    assert.deepEqual(availableDesktopAssets(), before);
  } else {
    assert.deepEqual(availableDesktopAssets(), []);
  }
  assert.deepEqual([...DESKTOP_ASSETS], before);
});

test('release metadata is internally consistent', () => {
  assert.match(DESKTOP_RELEASE.tag, /^v\d+\.\d+\.\d+$/);
  assert.equal(`v${DESKTOP_RELEASE.version}`, DESKTOP_RELEASE.tag);
  assert.equal(DESKTOP_RELEASE.pageUrl, `${REPO}/releases/tag/${DESKTOP_RELEASE.tag}`);
  assert.equal(DESKTOP_RELEASE.latestPageUrl, `${REPO}/releases/latest`);
  assert.equal(DESKTOP_RELEASE.checksumFile, 'SHA256SUMS.txt');
});

test('download URLs stay version-independent for future releases', () => {
  // Only the displayed tag/version changes between releases; the asset URLs
  // must keep using the stable latest-release prefix.
  for (const asset of [...DESKTOP_ASSETS, { url: DESKTOP_CHECKSUM_URL }]) {
    assert.ok(asset.url.startsWith(PREFIX), asset.url);
    assert.ok(!asset.url.includes(DESKTOP_RELEASE.tag), 'asset URLs must not pin a tag');
  }
});

test('no runtime GitHub API call is made to resolve downloads', () => {
  for (const forbidden of ['api.github.com', 'fetch(', 'XMLHttpRequest', 'useEffect', 'await ']) {
    assert.ok(!source.includes(forbidden), `desktop-downloads.ts must not contain ${forbidden}`);
  }
  assert.ok(source.includes('encodeURIComponent'));
});

test('documentation release links use only canonical asset filenames', () => {
  const files = readdirSync(docsDir).filter((name) => name.startsWith('desktop-') && name.endsWith('.md'));
  assert.ok(files.length >= 9);
  let seen = 0;
  for (const name of files) {
    const text = readFileSync(new URL(name, docsDir), 'utf8');
    for (const match of text.matchAll(/releases\/latest\/download\/([^)\s"']+)/g)) {
      seen += 1;
      const decoded = decodeURIComponent(match[1]);
      assert.ok(
        installerFiles.includes(decoded) || decoded === 'SHA256SUMS.txt',
        `${name}: unexpected release asset ${decoded}`,
      );
      assert.ok(!match[1].includes(' '), `${name}: release URL must be encoded`);
    }
  }
  assert.ok(seen > 0, 'the desktop docs must link the release assets');
});

test('each platform guide links its own release assets', () => {
  const guides = {
    'desktop-windows.md': ['Revora.Cloud.msi'],
    'desktop-macos.md': ['Revora.Cloud.dmg', 'Revora.Cloud.app.zip'],
    'desktop-linux.md': ['revora-cloud.deb', 'revora-cloud.rpm', 'revora-cloud.AppImage'],
    'desktop-linux-debian.md': ['revora-cloud.deb'],
    'desktop-linux-rpm.md': ['revora-cloud.rpm'],
    'desktop-linux-appimage.md': ['revora-cloud.AppImage'],
  };
  for (const [name, files] of Object.entries(guides)) {
    const text = readFileSync(new URL(name, docsDir), 'utf8');
    for (const file of files) {
      assert.ok(
        text.includes(`releases/latest/download/${encodeURIComponent(file)}`),
        `${name}: missing release link for ${file}`,
      );
    }
  }
});

test('the downloads page no longer presents Actions artifacts as downloads', () => {
  const text = readFileSync(new URL('desktop-downloads.md', docsDir), 'utf8');
  assert.ok(!text.includes('actions/workflows/desktop-'), 'desktop-downloads.md must use release links');
  for (const file of installerFiles) {
    assert.ok(text.includes(encodeURIComponent(file)), `desktop-downloads.md: missing ${file}`);
  }
});
