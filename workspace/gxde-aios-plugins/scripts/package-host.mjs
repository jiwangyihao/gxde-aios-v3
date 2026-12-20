#!/usr/bin/env node
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { access, chmod, copyFile, cp, lstat, mkdir, mkdtemp, readdir, readFile, readlink, realpath, rename, rm, symlink, unlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs, promisify } from 'node:util';
import { browserLauncher, browserPackages, browserScripts, installedRuntime, requireComputerUsePayload, requireControlOnlyPayload,
  requireInstalledPackages, requireInstalledNativeModules,
  runtimeFile, runtimeManifestName, runtimeModule } from './runtime-manifest.mjs';
import { requireMachO, requireNativeEnvironment, requireNodeIdentity } from './native-runtime.mjs';
import { requireWindowsPE } from './windows-runtime.mjs';
import { computerUseFiles, computerUseHelper as computerUseHelperFile, computerUseHelperVersion, computerUsePackage,
  computerUseTargets, consentFiles, macAdapter, macBundle, macUI, readComputerUsePackage, requireComputerUseHelper,
  windowsAdapter, windowsConsent, windowsToolPeers } from './computer-use-runtime.mjs';
import { fileSha256 } from './host-preparation.mjs';
import { copyInstalledDependencies, inspectInstalledInput } from './installed-host-input.mjs';
import { prepareTerminal, terminalPackage } from './terminal-release.mjs';
import { prepareAcp } from './acp-release.mjs';

const root = fileURLToPath(new URL('..', import.meta.url));
const run = promisify(execFile);
const nativeChildEnv = () => process.platform === 'win32'
  ? Object.fromEntries(['SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA']
    .filter(key => process.env[key] !== undefined).map(key => [key, process.env[key]])) : {};
const selectedWorkspaces = new Set(['@gxde-aios/plugin-kit', 'gxde-plugin-workspace', 'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance', 'gxde-plugin-remote-companion', 'gxde-plugin-modelscope', 'gxde-plugin-session-deletion']);
const hostScripts = ['start-host.mjs', 'start-portal.mjs', 'local-profile.mjs', 'runtime-manifest.mjs',
  'native-runtime.mjs', 'windows-runtime.mjs', 'computer-use-runtime.mjs'];
const json = async path => JSON.parse(await readFile(path, 'utf8'));
const inside = (root, path) => {
  const value = relative(root, path);
  return value === '' || (value !== '..' && !value.startsWith('..' + sep) && !isAbsolute(value));
};

/** Never clear or replace a populated directory, including through a symlink. */
export async function requireEmptyOutput(path) {
  let stat;
  try { stat = await lstat(path); }
  catch (error) { if (error.code === 'ENOENT') return; throw error; }
  if (!stat.isDirectory() || stat.isSymbolicLink() || (await readdir(path)).length !== 0) {
    throw new Error('--output must be a new or empty directory, not a symlink; nothing was replaced');
  }
}

async function walkLinks(directory, visit, publicPermissions = false) {
  if (publicPermissions) await chmod(directory, 0o755);
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isSymbolicLink()) await visit(path);
    else if (entry.isDirectory()) await walkLinks(path, visit, publicPermissions);
    else if (publicPermissions) await chmod(path, (await lstat(path)).mode & 0o111 ? 0o755 : 0o644);
  }
}

/** Windows junction targets are absolute and ordinary symlink creation needs extra privileges.
 * Materialize only in-payload aliases; the resulting Host needs neither after relocation.
 */
export async function finishLinks(directory, discarded = [], publicPermissions = false, platform = process.platform) {
  async function copyInside(source, destination, ancestors = new Set()) {
    const actual = await realpath(source);
    if (!inside(directory, actual)) throw new Error(`Runtime link leaves the payload: ${relative(directory, source)}`);
    const stat = await lstat(actual);
    if (stat.isDirectory()) {
      if (ancestors.has(actual)) throw new Error('Cyclic runtime directory link');
      ancestors.add(actual);
      await mkdir(destination);
      for (const entry of await readdir(actual)) await copyInside(join(actual, entry), join(destination, entry), ancestors);
      ancestors.delete(actual);
    } else if (stat.isFile()) await copyFile(actual, destination);
    else throw new Error(`Unsupported runtime link target: ${relative(directory, actual)}`);
  }
  await walkLinks(directory, async path => {
    const target = await readlink(path);
    const resolved = resolve(dirname(path), target);
    if (discarded.some(workspace => inside(workspace, resolved))) {
      await rm(path, { recursive: true });
      return;
    }
    const actual = await realpath(path);
    if (!inside(directory, actual)) throw new Error(`Runtime link leaves the payload: ${relative(directory, path)}`);
    if (platform === 'win32') {
      if (actual === path || inside(actual, path)) throw new Error('Cyclic runtime directory link');
      await rm(path, { recursive: true });
      await copyInside(actual, path);
    } else if (isAbsolute(target)) {
      await unlink(path);
      await symlink(relative(dirname(path), actual), path);
    }
  }, publicPermissions);
}

async function localRuntimeFiles(directory, manifest) {
  const entries = new Set(manifest.main ? [manifest.main] : []);
  if (manifest.dsh?.bundle?.patch) entries.add(manifest.dsh.bundle.patch);
  for (const path of typeof manifest.bin === 'string' ? [manifest.bin] : Object.values(manifest.bin ?? {})) entries.add(path);
  for (const name of await readdir(directory)) if (/^(licen[cs]e|copying|notice)([.-]|$)/i.test(name)) entries.add(name);
  // The runtime includes compiled module trees or explicit standalone entries, not source tests and receipts.
  function exports(value) {
    if (typeof value === 'string') entries.add(value);
    else if (value && typeof value === 'object') {
      for (const [condition, entry] of Object.entries(value)) if (condition !== 'types' && condition !== 'bun') exports(entry);
    }
  }
  exports(manifest.exports);
  const files = new Set();
  for (const path of entries) {
    const absolute = resolve(directory, path);
    if (!inside(directory, absolute)) throw new Error(`Package file leaves ${manifest.name}: ${path}`);
    try {
      if (!(await lstat(absolute)).isFile()) throw new Error('Expected a regular package entry');
      await access(absolute, constants.R_OK);
    } catch (cause) { throw new Error(`Missing runtime file ${manifest.name}/${path}; build the selected packages first`, { cause }); }
    const member = relative(directory, absolute);
    if (member !== 'package.json') files.add(member.startsWith('dist' + sep) ? 'dist' : member);
  }
  return files;
}

// Bun selects os/cpu peers, but 1.3.14 also installs musl packages on glibc.
// The pinned PTY, flock and Koffi distributions carry several targets inside a single package.
async function selectLinuxGlibcBinaries(staging) {
  const modules = join(staging, 'node_modules');
  const arch = process.arch;
  const pty = join(modules, 'node-pty');
  const prebuilds = join(pty, 'prebuilds');
  if (!(await lstat(join(prebuilds, `linux-${arch}`, 'pty.node'))).isFile()) {
    throw new Error(`Missing Linux/${arch} PTY prebuild`);
  }
  const discarded = [
    join(pty, 'third_party', 'conpty'),
    join(modules, `@deepseek-ai/node-addon-system-linux-${arch}`, 'bin', 'musl'),
    join(modules, `@koromix/koffi-linux-${arch}`, `musl_${arch}`),
  ];
  for (const entry of await readdir(prebuilds, { withFileTypes: true })) {
    if (entry.isDirectory() && entry.name !== `linux-${arch}`) discarded.push(join(prebuilds, entry.name));
  }
  for (const name of [`@img/sharp-linuxmusl-${arch}`, `@img/sharp-libvips-linuxmusl-${arch}`,
    `@napi-rs/canvas-linux-${arch}-musl`, `node-addon-require-builtin-linux-${arch}-musl`]) {
    const directory = join(modules, name);
    let manifest;
    try { manifest = await json(join(directory, 'package.json')); }
    catch (error) { if (error.code === 'ENOENT') continue; throw error; }
    if (manifest.name !== name || !Array.isArray(manifest.libc) || !manifest.libc.includes('musl') || manifest.libc.includes('glibc')) {
      throw new Error(`Cannot identify musl-only payload ${name}`);
    }
    discarded.push(directory);
  }
  for (const path of discarded) await rm(path, { recursive: true, force: true });
}

async function browserInput(cache, destination) {
  if (cache === undefined) return null;
  if (typeof cache !== 'string' || !cache.trim()) throw new Error('--browser-cache requires a managed Chromium cache root');
  try {
    const root = await realpath(resolve(cache));
    if (inside(root, await canonicalOutput(destination))) throw new Error('--output must be outside the browser cache');
    const { browserTarget, inspectBrowserCache } = await import('./browser-runtime.mjs');
    const target = browserTarget(process.platform, process.arch, { cache: root });
    const binding = inspectBrowserCache(root, target);
    return { source: join(root, target.browserDirectory, target.folder), target, binding };
  } catch (cause) {
    throw new Error(`Invalid --browser-cache: ${cause.message}`, { cause });
  }
}

async function copyBrowser(staging, input, versions) {
  if (!input) return { browserExecutable: null };
  const { source, target, binding } = input;
  const destination = join(staging, 'browsers', target.browserDirectory, target.folder);
  // Copy only the admitted distribution, preserving relative .framework links and signatures.
  await cp(source, destination, { recursive: true, verbatimSymlinks: true, force: false, errorOnExist: true });
  versions.chromium = target.chromiumVersion;
  return binding;
}

// Project the two roots and their exclusive closure out of the private install only.
// Use the pinned Bun JSONC parser; keep every other resolution, integrity and patch frozen.
async function controlOnlyInstall(staging, source) {
  const { stdout } = await run('bun', ['--eval',
    'process.stdout.write(JSON.stringify(Bun.JSONC.parse(await Bun.file("bun.lock").text())))'], { cwd: root, maxBuffer: 4 * 1024 * 1024 });
  const lock = JSON.parse(stdout);
  for (const name of browserPackages) {
    delete source.dependencies[name];
    delete lock.workspaces[''].dependencies[name];
    delete lock.packages[name];
  }
  await writeFile(join(staging, 'package.json'), JSON.stringify(source));
  await writeFile(join(staging, 'bun.lock'), JSON.stringify(lock));
}

// Recovery copies an already installed, receipt-bound tree. Never change that input.
async function omitInstalledBrowser(staging) {
  const modules = join(staging, 'node_modules');
  for (const bin of await readdir(join(modules, '.bin'))) {
    if (browserLauncher.test(bin)) await rm(join(modules, '.bin', bin));
  }
  for (const name of browserPackages) {
    // The frozen graph has only @playwright/mcp in this scope.
    await rm(join(modules, name === '@playwright/mcp' ? '@playwright' : name), { recursive: true, force: true });
  }
}

/** Windows npm Node capsules omit notices; bind the full official ZIP notice to the packaged binary. */
export async function copyNativeNodeLicense(nodePackage, platform = process.platform, arch = process.arch, nodeDistribution = dirname(process.execPath)) {
  const family = platform === 'darwin' && arch === 'arm64' ? 'node-bin' : 'node';
  const nodeRequire = createRequire(join(nodePackage, 'package.json'));
  const nativePlatform = platform === 'win32' ? 'win' : platform;
  const nativeNode = dirname(nodeRequire.resolve(family + '-' + nativePlatform + '-' + arch + '/package.json'));
  if (platform !== 'win32') {
    await copyFile(join(nativeNode, 'LICENSE'), join(nodePackage, 'LICENSE'));
    return;
  }
  const release = await json(fileURLToPath(new URL('./windows-node-release.json', import.meta.url)));
  const manifest = await json(join(nodePackage, 'package.json')), nativeManifest = await json(join(nativeNode, 'package.json'));
  if (release.schemaVersion !== 1 || release.platform !== platform || release.arch !== arch
    || manifest.version !== release.version || nativeManifest.name !== 'node-win-' + arch || nativeManifest.version !== release.version) {
    throw new Error('Windows Node license input does not match the pinned Node version and architecture');
  }
  if (typeof nodeDistribution !== 'string' || !isAbsolute(nodeDistribution)) throw new Error('An absolute official Node distribution directory is required');
  const official = await realpath(nodeDistribution), managed = await realpath(nodePackage);
  if (inside(official, managed) || inside(managed, official) || !inside(managed, await realpath(nativeNode))) {
    throw new Error('Official Node input must be separate from the managed Node package and its native capsule');
  }
  const licensePath = runtimeFile({ root: official }, release.license, 'official Node LICENSE');
  const bytes = await readFile(licensePath);
  if (bytes.length !== release.licenseBytes || createHash('sha256').update(bytes).digest('hex') !== release.licenseSha256) {
    throw new Error('Official Windows Node LICENSE does not match the approved complete notices');
  }
  await fileSha256(runtimeFile({ root: official }, release.executable, 'official Node executable'), release.executableSha256);
  await fileSha256(runtimeFile({ root: managed }, 'bin/node.exe', 'packaged Node executable'), release.executableSha256);
  await writeFile(join(managed, 'LICENSE'), bytes);
  return { version: release.version, platform, arch, file: 'node_modules/node/LICENSE',
    sha256: release.licenseSha256, executableSha256: release.executableSha256,
    matchingReleaseArchive: release.archive, matchingReleaseArchiveSha256: release.archiveSha256 };
}

/** The production first-launch boundary. Windows admission must finish before launch is reachable. */
export async function preparePackagedNode(staging, versions, { nodeDistribution, platform = process.platform,
  arch = process.arch, launch = run } = {}) {
  const nodeRelative = 'node_modules/node/bin/' + (platform === 'win32' ? 'node.exe' : 'node');
  const node = runtimeFile({ root: staging }, nodeRelative, 'Node executable', true);
  if (platform === 'darwin') requireMachO(node, arch, true);
  if (platform === 'win32') requireWindowsPE(node, arch, true);
  const nodePackage = join(staging, 'node_modules', 'node');
  const nodeLicense = platform === 'win32' ? await copyNativeNodeLicense(nodePackage, platform, arch, nodeDistribution) : undefined;
  try {
    const { stdout } = await launch(node, ['--input-type=module', '--eval',
      'process.stdout.write(JSON.stringify({platform:process.platform,arch:process.arch,version:process.versions.node,execPath:process.execPath}));'],
    { cwd: staging, env: nativeChildEnv(), timeout: 10000 });
    requireNodeIdentity(node, { platform, arch, version: versions.node }, JSON.parse(stdout));
  } catch (cause) {
    throw new Error(`Bundled Node verification failed for ${node}: ${cause.message}. Reinstall the pinned Node package on this native host before packaging.`, { cause });
  }
  if (platform !== 'win32') await copyNativeNodeLicense(nodePackage, platform, arch, nodeDistribution);
  return { nodeRelative, node, nodePackage, nodeLicense };
}

// Resolve an output that need not exist yet without creating anything in an input tree.
async function canonicalOutput(path) {
  try { return await realpath(path); }
  catch (error) {
    if (error.code !== 'ENOENT') throw error;
    const parent = dirname(path);
    if (parent === path) throw error;
    return join(await canonicalOutput(parent), relative(parent, path));
  }
}

async function computerUseInput(selected, provider, helper, version, output) {
  if (typeof selected !== 'boolean') throw new TypeError('--computer-use requires an explicit boolean selection');
  const supplied = [provider, helper, version].some(value => value !== undefined);
  if (!selected && !supplied) return null;
  if (process.platform !== 'linux') {
    if (supplied) throw new Error('The standalone computer-use provider and helper require native Linux');
    return {};
  }
  if (!selected || provider === undefined || helper === undefined || version === undefined) {
    throw new Error('--computer-use, --computer-use-provider, --computer-use-helper and --computer-use-version must be supplied together');
  }
  if (version !== computerUseHelperVersion) throw new Error('Expected gxde-computer-use (= ' + computerUseHelperVersion + ')');
  if (typeof provider !== 'string' || !provider || typeof helper !== 'string' || !isAbsolute(helper)) {
    throw new Error('--computer-use-provider must be a package directory and --computer-use-helper must be an absolute file');
  }
  const input = readComputerUsePackage(resolve(provider));
  const helperPath = await realpath(helper);
  for (const destination of [output, await canonicalOutput(output)]) {
    for (const source of [resolve(provider), input.directory, helper, helperPath]) {
      if (inside(source, destination) || inside(destination, source)) {
        throw new Error('--output must not overlap the computer-use provider or helper input');
      }
    }
  }
  if (helperPath !== helper || !helperPath.endsWith(computerUseHelperFile)) {
    throw new Error('--computer-use-helper must be an original, non-linked usr/bin/gxde-computer-use file');
  }
  const helperSha256 = requireComputerUseHelper(helperPath);
  if (process.arch === 'x64' && helperSha256 !== '6236b823a228abd90a3cb6b28672022b81b2f5c7bcb6704dcf181447dbffb8ae') {
    throw new Error('Unexpected gxde-computer-use 1.1.0 amd64 helper SHA-256 digest');
  }
  return { ...input, helperSha256 };
}

async function prepareComputerUse(staging, input, versions) {
  const modules = join(staging, 'node_modules');
  const platform = input && process.platform;
  // The two official distribution roots have no npm OS constraint. Never ship a second backend.
  if (platform !== 'win32') {
    for (const name of [windowsAdapter, '@trycua', '@ubjs']) await rm(join(modules, name), { recursive: true, force: true });
  }
  if (platform !== 'darwin') {
    for (const name of [macAdapter, macBundle, macUI]) await rm(join(modules, name), { recursive: true, force: true });
  }
  if (!input) return null;
  const target = computerUseTargets[platform];
  const capability = { schemaVersion: 2, package: target.package, provider: target.provider };
  if (platform === 'linux') {
    // Only the JS provider belongs to Host. The separate deb owns the helper and safety center.
    const directory = join(modules, computerUsePackage);
    await mkdir(directory);
    for (const [name, source] of input.files) {
      const destination = join(directory, name);
      await mkdir(dirname(destination), { recursive: true });
      await copyFile(source, destination, constants.COPYFILE_EXCL);
    }
    Object.assign(capability, { helper: computerUseHelperFile, helperVersion: computerUseHelperVersion, helperSha256: input.helperSha256 });
  } else if (platform === 'win32') {
    const source = await realpath(join(root, '../gxde-aios-platform/windows-consent'));
    const directory = join(modules, windowsConsent);
    await mkdir(directory);
    for (const name of consentFiles) {
      await copyFile(runtimeFile({ root: source }, name, 'Windows consent layer'), join(directory, name), constants.COPYFILE_EXCL);
    }
    Object.assign(versions, windowsToolPeers);
  } else {
    const other = process.arch === 'arm64' ? 'x64' : 'arm64';
    await rm(join(modules, macAdapter, 'native/bin/darwin-' + other), { recursive: true, force: true });
  }
  Object.assign(versions, target.versions);
  capability.files = computerUseFiles(staging, platform);
  return capability;
}

/** Prepare a native payload from the existing lock, not a second profile recipe or dependency store. */
export async function packageHost({ output, browserCache, computerUse: selectedComputerUse = false,
  computerUseProvider, computerUseHelper, computerUseVersion,
  installedSource, installReceipt, installReceiptSha256, nodeDistribution, restrictedCommands = false } = {}) {
  if (typeof restrictedCommands !== 'boolean') throw new TypeError('restrictedCommands must be an explicit boolean selection');
  if (restrictedCommands && (process.platform !== 'linux' || process.arch !== 'x64')) {
    throw new Error('--restricted-commands requires native Linux x64; no cross-target or fallback worker is available');
  }
  if (typeof output !== 'string' || !output) throw new Error('--output is required');
  const destination = resolve(output);
  await requireEmptyOutput(destination);
  const recovery = [installedSource, installReceipt, installReceiptSha256];
  if (recovery.some(value => value !== undefined) && recovery.some(value => typeof value !== 'string' || !value)) {
    throw new Error('--installed-source, --install-receipt and --install-receipt-sha256 must be supplied together');
  }
  const computerUseSource = await computerUseInput(selectedComputerUse, computerUseProvider, computerUseHelper, computerUseVersion, destination);
  if (process.platform !== 'linux' && !(process.platform === 'darwin' && ['x64', 'arm64'].includes(process.arch))
    && !(process.platform === 'win32' && process.arch === 'x64')) {
    throw new Error(`Host runtime packaging does not support ${process.platform}/${process.arch}; use native Linux, macOS x64/arm64 or Windows x64, without cross-target overrides`);
  }
  requireNativeEnvironment();
  const browserSource = await browserInput(browserCache, destination);
  const controlOnly = selectedComputerUse && !browserSource;
  const source = await json(join(root, 'package.json'));
  const expectedBun = source.packageManager.replace(/^bun@/, '');
  const installed = installedSource ? await inspectInstalledInput({ candidateRoot: root, installedSource,
    receiptPath: installReceipt, receiptSha256: installReceiptSha256, output: destination }) : null;
  const bunVersion = installed ? installed.receipt.bunVersion : (await run('bun', ['--version'])).stdout.trim();
  if (bunVersion !== expectedBun) throw new Error(`Packaging requires pinned Bun ${expectedBun}, not ${bunVersion}`);
  const workspaces = [];
  for (const entry of await readdir(join(root, 'packages'), { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const path = join('packages', entry.name);
    const manifest = await json(join(root, path, 'package.json'));
    const files = selectedWorkspaces.has(manifest.name) ? await localRuntimeFiles(join(root, path), manifest) : null;
    workspaces.push({ path, manifest, files });
  }
  for (const name of selectedWorkspaces) {
    if (!workspaces.some(workspace => workspace.manifest.name === name)) throw new Error(`Missing runtime workspace: ${name}`);
  }
  await mkdir(dirname(destination), { recursive: true });
  const staging = await realpath(await mkdtemp(join(dirname(destination), '.gxde-host-runtime-')));
  try {
    await copyFile(join(root, 'bunfig.toml'), join(staging, 'bunfig.toml'));
    if (controlOnly && !installed) await controlOnlyInstall(staging, source);
    else for (const name of ['package.json', 'bun.lock']) await copyFile(join(root, name), join(staging, name));
    if (!installed) {
      for (const name of ['vendor', 'patches']) await cp(join(root, name), join(staging, name), { recursive: true });
      // Bun rejects a frozen pruned-workspace lock. Preserve install metadata until it finishes.
      for (const workspace of workspaces) {
        await mkdir(join(staging, workspace.path), { recursive: true });
        await copyFile(join(root, workspace.path, 'package.json'), join(staging, workspace.path, 'package.json'));
      }
    }
    if (installed) {
      await copyInstalledDependencies(installed, staging, workspaces);
      if (controlOnly) await omitInstalledBrowser(staging);
    } else {
      const filters = [source.name, ...selectedWorkspaces].flatMap(name => ['--filter', name]);
      const { stdout, stderr } = await run('bun', ['install', '--production', '--frozen-lockfile', '--backend=copyfile', ...filters], {
        cwd: staging, env: { ...process.env, PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: '1' }, maxBuffer: 4 * 1024 * 1024,
      });
      process.stdout.write(stdout);
      process.stderr.write(stderr);
    }
    for (const workspace of workspaces) {
      if (installed || !workspace.files) continue;
      for (const file of workspace.files) {
        await cp(join(root, workspace.path, file), join(staging, workspace.path, file), {
          recursive: true, verbatimSymlinks: true, force: false, errorOnExist: true,
          filter: path => !/(?:\.d\.[cm]?ts|\.map|\.tsbuildinfo)$/.test(path),
        });
      }
    }
    await mkdir(join(staging, 'scripts'));
    for (const file of controlOnly ? hostScripts : [...hostScripts, ...browserScripts]) {
      await copyFile(join(root, 'scripts', file), join(staging, 'scripts', file));
    }
    if (process.platform === 'linux') {
      for (const file of ['start-cli.mjs', 'acp-client.mjs', 'acp-session.mjs']) {
        await copyFile(join(root, 'scripts', file), join(staging, 'scripts', file));
      }
    }
    let restrictedBinding;
    await copyFile(join(root, 'scripts/restricted-control.mjs'), join(staging, 'scripts/restricted-control.mjs'));
    if (restrictedCommands) {
      for (const name of ['restricted-manager.mjs', 'restricted-runtime.mjs']) {
        await copyFile(join(root, 'scripts', name), join(staging, 'scripts', name));
      }
      const { buildRestrictedWorker } = await import('./restricted-worker-build.mjs');
      await buildRestrictedWorker(join(staging, 'scripts'));
      const worker = 'scripts/gxde-restricted-worker';
      restrictedBinding = { format: 'gxde.restricted-command.v1', worker, workerSha256: await fileSha256(join(staging, worker)) };
    }
    const discarded = workspaces.filter(workspace => !workspace.files).map(workspace => join(staging, workspace.path));
    // Resolve native bundle entries only after Windows workspace junctions become portable directories.
    if (process.platform === 'win32') await finishLinks(staging, discarded);
    // Materialize the package's one authoritative bundle against this payload. Relative
    // file entries survive installation moves and cannot fall back to profile/ancestor modules.
    const payload = { root: staging, require: createRequire(join(staging, 'package.json')) };
    const { loadOverlayPatches } = await import(pathToFileURL(runtimeModule(payload, '@deepseek-ai/dsh-app-boot')).href);
    const companionPatch = runtimeModule(payload, 'gxde-plugin-remote-companion/cordis.patch.yml');
    const companionLayer = loadOverlayPatches('dsh', companionPatch);
    for (const patch of companionLayer) for (const row of patch.insert ?? []) {
      const path = row.name.startsWith('file:')
        ? runtimeFile(payload, relative(staging, fileURLToPath(row.name)).split(sep).join('/'), 'companion bundle entry')
        : runtimeModule(payload, row.name);
      row.name = './' + relative(dirname(companionPatch), path).split(sep).join('/');
    }
    await writeFile(companionPatch, JSON.stringify(companionLayer, null, 2) + '\n');
    const versions = { bun: bunVersion };
    for (const name of new Set([...Object.keys(source.dependencies), ...selectedWorkspaces, '@playwright/mcp', 'playwright', 'playwright-core'])) {
      if (controlOnly && browserPackages.includes(name)) continue;
      const manifest = await json(join(staging, 'node_modules', name, 'package.json'));
      versions[name] = manifest.version;
      const expected = source.dependencies[name];
      if (expected && /^\d/.test(expected) && manifest.version !== expected) throw new Error(`Installed ${name} ${manifest.version}, expected ${expected}`);
    }
    const computerUse = await prepareComputerUse(staging, computerUseSource, versions);
    const { nodeRelative, node, nodePackage, nodeLicense } = await preparePackagedNode(staging, versions, { nodeDistribution });
    // node's trusted installer fetches its native archive. Keep its binary and license,
    // not a duplicate executable, development headers or the installer's nested npm lock.
    await rm(join(nodePackage, 'node_modules'), { recursive: true, force: true });
    if (process.platform === 'win32') await rm(join(nodePackage, 'bin/node'), { force: true });
    const browser = await copyBrowser(staging, browserSource, versions);
    // Remove links while their targets still exist, including any unselected workspace bins.
    await finishLinks(staging, discarded);
    if (process.platform === 'linux' && ['x64', 'arm64'].includes(process.arch) && process.report.getReport().header.glibcVersionRuntime) {
      await selectLinuxGlibcBinaries(staging);
    }
    if (process.platform === 'win32' || installed) await rm(join(staging, 'packages'), { recursive: true, force: true });
    else for (const path of discarded) await rm(path, { recursive: true });
    for (const path of [...(installed ? [] : ['vendor', 'patches']), 'bun.lock', 'bunfig.toml']) await rm(join(staging, path), { recursive: true });
    // Both the frozen install and the independent installed-input copy are now materialized.
    await prepareAcp(payload);
    const terminal = await prepareTerminal(staging);
    await writeFile(join(staging, 'package.json'), JSON.stringify({
      name: source.name, version: source.version, private: true, type: source.type, engines: source.engines,
      bin: { 'gxde-aios-host': './scripts/start-host.mjs',
        ...(process.platform === 'linux' ? { 'gxde-aios-cli': './scripts/start-cli.mjs' } : {}) },
      ...(process.platform === 'linux' ? { dependencies: {
        '@deepseek-ai/dsh': versions['@deepseek-ai/dsh'], [terminalPackage]: versions[terminalPackage],
      } } : {}),
    }, null, 2) + '\n');
    await writeFile(join(staging, runtimeManifestName), JSON.stringify({
      schemaVersion: 1, platform: process.platform, arch: process.arch,
      node: nodeRelative, entry: 'scripts/start-host.mjs', ...browser, versions,
      terminal,
      ...(restrictedBinding ? { restrictedCommands: restrictedBinding } : {}),
      ...(nodeLicense ? { nodeLicense } : {}),
      ...(installed ? { installedDependencyInput: installed.provenance } : {}),
      ...(computerUse ? { computerUse } : {}),
    }, null, 2) + '\n', { flag: 'wx' });
    // Publish readable artifacts even when preparation used a private HOME and restrictive umask.
    await finishLinks(staging, [], true);
    const runtime = installedRuntime(staging);
    requireInstalledPackages(runtime);
    if (controlOnly) requireControlOnlyPayload(runtime);
    else if (computerUse) requireComputerUsePayload(runtime);
    if (process.platform === 'win32') {
      // Use the installed Node, not the packager's Node/Bun ABI, to load selected native addons.
      await run(node, ['--input-type=module', '--eval',
        'import { installedRuntime, requireInstalledHost } from "./scripts/runtime-manifest.mjs"; requireInstalledHost(installedRuntime());'],
      { cwd: staging, env: nativeChildEnv(), timeout: 15000 });
    } else requireInstalledNativeModules(runtime);
    if (browserSource) {
      // Re-read the staged bytes with the bundled Node. Windows GUI Chrome has no stdout --version contract.
      await run(node, ['scripts/browser-cache.mjs', 'verify', '--host', staging, '--launch'], {
        cwd: staging, env: nativeChildEnv(), timeout: 45000,
      });
    }
    await requireEmptyOutput(destination);
    // rename replaces only a new/empty directory; it never recursively deletes the user's output.
    await rename(staging, destination);
    return destination;
  } finally {
    await rm(staging, { recursive: true, force: true });
  }
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try {
    const { values } = parseArgs({ options: {
      output: { type: 'string' }, 'browser-cache': { type: 'string' }, help: { type: 'boolean', short: 'h' },
      'computer-use-provider': { type: 'string' }, 'computer-use-helper': { type: 'string' },
      'computer-use': { type: 'boolean', default: false }, 'computer-use-version': { type: 'string' },
      'installed-source': { type: 'string' }, 'install-receipt': { type: 'string' },
      'install-receipt-sha256': { type: 'string' }, 'node-distribution': { type: 'string' },
      'restricted-commands': { type: 'boolean', default: false },
    } });
    if (values.help) process.stdout.write('Usage: node scripts/package-host.mjs --output <new-or-empty-directory> [--browser-cache <managed-browser-cache>] [--computer-use] [--restricted-commands]\n'
      + 'Linux --computer-use requires --computer-use-provider <unpacked-provider> --computer-use-helper <absolute-staging-root>/usr/bin/gxde-computer-use --computer-use-version 1.1.0. Windows and macOS use their native locked packages.\n'
      + 'Build the selected runtime packages first. Uses the frozen production lock, or read-only --installed-source with --install-receipt and --install-receipt-sha256. Windows requires the exact official --node-distribution (defaults beside the packager Node) for complete notices. Restricted commands are opt-in, native Linux x64 only, and require a local GNU C compiler and GNU ld; the default package never builds or exports a worker.\n');
    else process.stdout.write(`Prepared host runtime: ${await packageHost({
      output: values.output, browserCache: values['browser-cache'],
      computerUseProvider: values['computer-use-provider'], computerUseHelper: values['computer-use-helper'],
      computerUse: values['computer-use'], computerUseVersion: values['computer-use-version'],
      installedSource: values['installed-source'], installReceipt: values['install-receipt'],
      installReceiptSha256: values['install-receipt-sha256'], nodeDistribution: values['node-distribution'],
      restrictedCommands: values['restricted-commands'],
    })}\n`);
  } catch (error) {
    process.stderr.write(`package-host: ${error.message}\n${error.stderr || ''}`);
    process.exitCode = 1;
  }
}
