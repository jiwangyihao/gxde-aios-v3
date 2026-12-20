#!/usr/bin/env node
import { createWriteStream } from 'node:fs';
import { copyFile, lstat, mkdir, mkdtemp, readdir, readFile, realpath, rename, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { browserFileSha256, browserTarget, inspectBrowserCache } from './browser-runtime.mjs';
import { requireNativeEnvironment, requireNodeIdentity } from './native-runtime.mjs';
import { installedRuntime, managedBrowserConfig, requireBrowserPackages, runtimeFile, runtimeModule } from './runtime-manifest.mjs';

const usage = `Usage:
  node scripts/browser-cache.mjs prepare --browser-cache <new-or-empty-directory> [--chromium] [--archive <pinned-zip>]
  Windows x64 --chromium requires --archive produced by:
    python scripts/derive-win-chromium.py <snapshot-zip> <credited-resources.pak> <new-zip>
  node scripts/browser-cache.mjs verify --browser-cache <cache-root> [--launch]
  node scripts/browser-cache.mjs verify --host <host-root> [--launch]
Prepare uses the native frozen Playwright installation. Only prepare without --archive downloads anything.
Verify is static unless --launch is requested. For --host --launch use the bundled Node.
Pass the prepared cache root unchanged to package-host.mjs --browser-cache. Never pass a system browser.\n`;

export async function prepare(cache, archive, runtime, target) {
  if (target.derivedArchiveSha256 && !archive) {
    throw new Error(`Use --archive with the credited ZIP built by derive-win-chromium.py from ${target.url}`);
  }
  if (!target.archiveSha256) throw new Error('Source-built Chromium requires a prebuilt pinned cache; use verify');
  requireBrowserPackages(runtime, target);
  await mkdir(cache, { recursive: true });
  if (!(await lstat(cache)).isDirectory() || (await readdir(cache)).length) {
    throw new Error('--browser-cache must be a new or empty directory, not a link; use verify for existing caches');
  }
  // macOS /var is an alias of /private/var; compare Framework links in the same namespace.
  cache = await realpath(cache);
  const staging = await mkdtemp(join(cache, '.prepare-'));
  try {
    // Extract the same immutable file we hashed, never the caller's mutable input.
    const zip = join(staging, 'chromium.zip');
    if (archive) {
      if (!(await lstat(archive)).isFile()) throw new Error('--archive must be a regular Chromium ZIP');
      await copyFile(archive, zip);
    } else {
      const response = await fetch(target.url, { redirect: 'error', signal: AbortSignal.timeout(180000) });
      if (!response.ok) throw new Error(`Chromium download failed: ${response.status} ${target.url}`);
      await pipeline(response.body, createWriteStream(zip, { flags: 'wx' }));
    }
    const expected = target.derivedArchiveSha256 ?? target.archiveSha256;
    if (browserFileSha256(zip) !== expected) {
      const origin = target.derivedArchiveSha256 ? 'derived from' : 'from';
      throw new Error(`Wrong Chromium archive SHA-256; expected ${expected} ${origin} ${target.url}`);
    }
    const { utils } = runtime.require(runtimeModule(runtime, 'playwright-core/lib/coreBundle'));
    const revision = join(staging, target.browserDirectory);
    await utils.extractZip(zip, { dir: revision });
    for (const name of target.exclude ?? []) await rm(join(revision, target.folder, name), { recursive: true, force: true });
    const binding = inspectBrowserCache(staging, target);
    await rename(revision, join(cache, target.browserDirectory));
    return binding;
  } finally { await rm(staging, { recursive: true, force: true }); }
}

async function launch(runtime, cache, executablePath, target) {
  if (runtime.manifest) {
    requireNodeIdentity(runtimeFile(runtime, runtime.manifest.node, 'Node executable', true),
      { platform: target.platform, arch: target.arch, version: runtime.manifest.versions.node },
      { platform: process.platform, arch: process.arch, version: process.versions.node, execPath: process.execPath });
  }
  // Set the private registry before loading Playwright. Never fall back to its
  // default headless shell, system channels, existing profiles or a debugging port.
  process.env.PLAYWRIGHT_BROWSERS_PATH = cache;
  const { chromium } = runtime.require('playwright');
  if (!target.browserSource && await realpath(chromium.executablePath()) !== executablePath) throw new Error('Playwright selected a different Chromium executable');
  const home = await mkdtemp(join(tmpdir(), 'gxde-chromium-'));
  try {
    const env = { HOME: home, USERPROFILE: home, TEMP: home, TMP: home, TMPDIR: home };
    if (process.platform === 'win32') Object.assign(env, { SystemRoot: process.env.SystemRoot, APPDATA: home, LOCALAPPDATA: home });
    const browser = await chromium.launch({ executablePath, headless: true, env, timeout: 20000 });
    try {
      if (browser.version() !== target.chromiumVersion) throw new Error(`Unexpected running Chromium version: ${browser.version()}`);
      const page = await browser.newPage({ offline: true });
      await page.setContent('<title>GXDE Chromium</title>', { timeout: 5000 });
      if (await page.title() !== 'GXDE Chromium') throw new Error('Chromium could not render the offline probe');
    } finally { await browser.close(); }
  } finally { await rm(home, { recursive: true, force: true }); }
}

async function main() {
  const { values, positionals } = parseArgs({ allowPositionals: true, options: {
    'browser-cache': { type: 'string' }, archive: { type: 'string' }, host: { type: 'string' },
    chromium: { type: 'boolean', default: false },
    launch: { type: 'boolean', default: false }, help: { type: 'boolean', short: 'h' },
  } });
  if (values.help) return process.stdout.write(usage);
  const [action] = positionals, input = values['browser-cache'];
  if (positionals.length !== 1 || !['prepare', 'verify'].includes(action)
    || (input === undefined) === (values.host === undefined) || !(input ?? values.host)?.trim()
    || (action === 'prepare' && (values.host !== undefined || values.launch))
    || (values.chromium && action !== 'prepare')
    || (values.archive !== undefined && (action !== 'prepare' || !values.archive.trim()))) throw new Error(usage);
  requireNativeEnvironment();
  let runtime, cache, binding, executablePath, target;
  if (values.host) {
    runtime = installedRuntime(resolve(values.host));
    ({ executablePath } = managedBrowserConfig(runtime));
    cache = join(runtime.root, 'browsers');
    target = browserTarget(process.platform, process.arch, { chromium: Object.hasOwn(runtime.manifest, 'browserSource') });
    // When a packager runs its trusted source verifier, never import the target scripts.
    for (const file of ['browser-runtime.mjs', 'browser-pins.json', 'browser-cache.mjs']) {
      const installed = runtimeFile(runtime, `scripts/${file}`, file);
      const source = fileURLToPath(new URL(file, import.meta.url));
      if (installed !== source && !(await readFile(installed)).equals(await readFile(source))) {
        throw new Error(`Installed ${file} differs from the release verifier`);
      }
    }
    const { browserRevision, browserExecutable, browserSha256, browserTreeSha256 } = runtime.manifest;
    binding = { browserRevision, browserExecutable, browserSha256, browserTreeSha256 };
    if (target.browserSource) binding.browserSource = target.browserSource;
  } else {
    const root = await realpath(fileURLToPath(new URL('..', import.meta.url)));
    runtime = { root, require: createRequire(join(root, 'package.json')) };
    cache = resolve(input);
    target = browserTarget(process.platform, process.arch, action === 'prepare' ? { chromium: values.chromium } : { cache });
    if (action === 'prepare') binding = await prepare(cache, values.archive, runtime, target);
    else {
      if (values.launch) requireBrowserPackages(runtime, target);
      cache = await realpath(cache);
      binding = inspectBrowserCache(cache, target);
    }
    executablePath = join(cache, target.browserDirectory, target.executable);
  }
  if (values.launch) await launch(runtime, cache, executablePath, target);
  process.stdout.write(JSON.stringify({ action, platform: target.platform, arch: target.arch,
    chromiumVersion: target.chromiumVersion, ...binding, launched: values.launch }) + '\n');
}

if (import.meta.main) main().catch(error => {
  process.stderr.write(`browser-cache: ${error.message}${error.cause ? ` (${error.cause.message})` : ''}\n`);
  process.exitCode = 1;
});
