import { createHash } from 'node:crypto';
import { accessSync, closeSync, constants, lstatSync, openSync, readdirSync, readFileSync, readlinkSync, readSync, realpathSync } from 'node:fs';
import { isAbsolute, join, relative, sep } from 'node:path';
import { requireMachO } from './native-runtime.mjs';
import { requireWindowsPE } from './windows-runtime.mjs';

// The Playwright descriptor identifies the driver baseline, not the version of a separate Chromium build.
export function browserTarget(platform = process.platform, arch = process.arch, { cache, chromium = false } = {}) {
  if (process.env.PLAYWRIGHT_HOST_PLATFORM_OVERRIDE) throw new Error('Unset PLAYWRIGHT_HOST_PLATFORM_OVERRIDE; native targets only');
  const { chromiumVersion, browserRevision, browserVersions, targets, chromiumTargets } = JSON.parse(readFileSync(new URL('./browser-pins.json', import.meta.url), 'utf8'));
  const key = `${platform}-${arch}`, pins = targets[key], candidate = chromiumTargets[key];
  const common = { platform, arch, browserRevision, browserVersions, browserDirectory: `chromium-${browserRevision}`,
    playwrightChromiumVersion: chromiumVersion };
  if (!pins) throw new Error(`No pinned Chromium for ${platform}/${arch}`);
  const { target } = pins;
  const folder = `chrome-${target}`;
  const binary = platform === 'darwin' ? 'Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
    : platform === 'win32' ? 'chrome.exe' : 'chrome';
  if (cache && candidate) {
    const revision = join(cache, common.browserDirectory);
    requireDirectory(revision);
    const names = readdirSync(revision);
    chromium = names.includes(candidate.folder);
    if (chromium && names.includes(folder)) throw new Error('Ambiguous managed Chromium cache');
  }
  if (chromium) {
    if (!candidate) throw new Error(`No independent Chromium pin for ${platform}/${arch}`);
    return { ...common, ...candidate, browserSource: candidate.url };
  }
  return { ...common, ...pins, folder, executable: `${folder}/${binary}`, chromiumVersion,
    url: `https://storage.googleapis.com/chrome-for-testing-public/${chromiumVersion}/${target}/${folder}.zip` };
}

export function browserFileSha256(path, buffer = Buffer.allocUnsafe(1024 * 1024)) {
  const hash = createHash('sha256');
  const fd = openSync(path, 'r');
  try {
    let size;
    while ((size = readSync(fd, buffer)) > 0) hash.update(buffer.subarray(0, size));
    return hash.digest('hex');
  } finally { closeSync(fd); }
}

function requireDirectory(path) {
  if (!lstatSync(path).isDirectory()) throw new Error(`Expected a real Chromium directory, not a link: ${path}`);
}

/** Hash exactly the subtree we ship. No cache markers, other revisions, local
 * profiles or download origins. The revision-relative names are portable. */
export function inspectBrowserCache(cache, target = browserTarget(undefined, undefined, { cache }), installed = false) {
  const { platform, arch, folder, executable, browserDirectory, browserRevision, chromiumVersion } = target;
  const revision = join(cache, browserDirectory), bundle = join(revision, folder);
  requireDirectory(cache);
  requireDirectory(revision);
  requireDirectory(bundle);
  if (installed && (readdirSync(cache).length !== 1 || readdirSync(revision).length !== 1)) {
    throw new Error('Unexpected content in the managed Chromium cache');
  }
  const tree = createHash('sha256'), buffer = Buffer.allocUnsafe(1024 * 1024);
  let browserSha256;
  function visit(directory, prefix) {
    // Per-directory byte order, depth first. Never follow Framework aliases.
    for (const bytes of readdirSync(directory, { encoding: 'buffer' }).sort(Buffer.compare)) {
      const name = bytes.toString(), path = join(directory, name), key = `${prefix}/${name}`;
      const info = lstatSync(path);
      if (info.isDirectory()) {
        visit(path, key);
      } else if (info.isSymbolicLink()) {
        const link = readlinkSync(path);
        if (platform !== 'darwin' || isAbsolute(link) || link.split('/').includes('..')) {
          throw new Error(`Unsupported or external Chromium link: ${key}`);
        }
        const actual = relative(bundle, realpathSync(path));
        if (!actual || actual === '..' || actual.startsWith('..' + sep) || isAbsolute(actual)) {
          throw new Error(`Chromium link leaves the bundle: ${key}`);
        }
        tree.update(JSON.stringify([key, 'link', link]) + '\n');
      } else {
        if (!info.isFile()) throw new Error(`Unexpected Chromium file type: ${key}`);
        const digest = browserFileSha256(path, buffer);
        tree.update(JSON.stringify([key, 'file', digest]) + '\n');
        if (key === executable) browserSha256 = digest;
      }
    }
  }
  visit(bundle, folder);
  const browserTreeSha256 = tree.digest('hex');
  if (browserSha256 !== target.executableSha256 || browserTreeSha256 !== target.treeSha256) {
    throw new Error(`Chromium ${chromiumVersion} ${platform}/${arch} tree SHA-256 mismatch: ${browserTreeSha256}`);
  }
  const executablePath = join(revision, executable);
  if (platform !== 'win32') accessSync(executablePath, constants.X_OK);
  if (platform === 'linux') accessSync(join(bundle, 'chrome_crashpad_handler'), constants.X_OK);
  if (platform === 'darwin') requireMachO(executablePath, arch, true);
  if (platform === 'win32') requireWindowsPE(executablePath, arch, true);
  return { browserExecutable: `browsers/${browserDirectory}/${executable}`, browserRevision, browserSha256, browserTreeSha256,
    ...(target.browserSource && { browserSource: target.browserSource }) };
}
