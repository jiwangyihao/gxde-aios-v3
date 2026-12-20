import { accessSync, constants, lstatSync, readFileSync, readdirSync, realpathSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { requireDarwinDependencies, requireMachO, requireNativeEnvironment, requireNodeIdentity } from './native-runtime.mjs';
import { requireWindowsPE, requireWindowsDependencies } from './windows-runtime.mjs';
import { isDeepStrictEqual } from 'node:util';
import { computerUseFiles, computerUseHelper, computerUseHelperVersion, computerUsePackage, computerUsePeers,
  computerUseTargets, consentFiles, macAdapter, macBundle, macUI, nativeComputerUseFiles, readComputerUsePackage,
  requireSystemComputerUse, windowsAdapter, windowsConsent, windowsToolPeers } from './computer-use-runtime.mjs';

export const runtimeManifestName = 'gxde-host-runtime.json';
const distributionRoot = fileURLToPath(new URL('..', import.meta.url));
// Verify each optional backend's versions only when that backend is selected.
const browserVersions = ['playwright', 'playwright-core', '@playwright/mcp',
  '@deepseek-ai/dsh-browser-use', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp'];
export const browserPackages = Object.freeze([...browserVersions, '@deepseek-ai/dsh-experimental-browser-use-runtime']);
export const browserScripts = Object.freeze(['browser-runtime.mjs', 'browser-cache.mjs', 'browser-pins.json']);
export const browserLauncher = /^playwright(?:-core|-mcp)?(?:\.(?:bunx|exe|cmd|ps1))?$/i;
const optionalVersions = new Set(['chromium', ...browserPackages,
  '@deepseek-ai/dsh-computer-use', ...Object.keys(computerUseTargets[process.platform]?.versions ?? {})]);

function relativeFile(value, label) {
  if (typeof value !== 'string' || !value || isAbsolute(value) || value.includes('\\')
    || value.split('/').some(part => !part || part === '.' || part === '..')) {
    throw new Error(`Installed host runtime ${label} must be a relative file inside the managed payload`);
  }
  return value;
}

/** Resolve both lexical paths and symlinks inside the managed installation. */
export function runtimeFile(runtime, path, label, executable = false) {
  relativeFile(path, label);
  const candidate = resolve(runtime.root, path);
  let actual;
  try {
    actual = realpathSync(candidate);
    const inside = relative(runtime.root, actual);
    if (!inside || inside === '..' || inside.startsWith('..' + sep) || isAbsolute(inside)) {
      throw new Error('path leaves the managed payload');
    }
    if (!statSync(actual).isFile()) throw new Error('not a regular file');
    accessSync(actual, executable ? constants.X_OK : constants.R_OK);
  } catch (cause) {
    throw new Error(`Installed host runtime ${label} is missing, inaccessible or outside the managed payload: ${path}. Recreate or reinstall the complete managed payload; do not substitute files from another installation.`, { cause });
  }
  return actual;
}

export function runtimeModule(runtime, specifier) {
  let path;
  try {
    path = runtime.require.resolve(specifier);
  } catch (cause) {
    throw new Error(`Installed host runtime is missing required package: ${specifier}`, { cause });
  }
  return runtimeFile(runtime, relative(runtime.root, path).split(sep).join('/'), `package ${specifier}`);
}

/** No manifest means the unchanged source-worktree API, not a managed installation. */
export function installedRuntime(root = distributionRoot) {
  const path = join(root, runtimeManifestName);
  try {
    lstatSync(path);
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
  const runtime = { root: realpathSync(root), require: createRequire(join(root, 'package.json')) };
  const manifest = JSON.parse(readFileSync(runtimeFile(runtime, runtimeManifestName, 'manifest'), 'utf8'));
  if (!manifest || manifest.schemaVersion !== 1 || manifest.platform !== process.platform || manifest.arch !== process.arch) {
    throw new Error(`Installed host runtime manifest ${path} has an unsupported schema, platform or architecture; install a schema 1 payload for ${process.platform}/${process.arch}.`);
  }
  requireNativeEnvironment();
  if (!manifest.versions || typeof manifest.versions !== 'object' || Array.isArray(manifest.versions)
    || typeof manifest.versions.node !== 'string'
    || Object.entries(manifest.versions).some(([name, value]) => (typeof value !== 'string' || !value) && !optionalVersions.has(name))) {
    throw new Error('Installed host runtime manifest is missing its package versions');
  }
  runtime.manifest = manifest;
  const node = runtimeFile(runtime, manifest.node, 'Node executable', true);
  if (manifest.platform === 'darwin') requireMachO(node, manifest.arch, true);
  if (manifest.platform === 'win32') requireWindowsPE(node, manifest.arch, true);
  runtimeFile(runtime, manifest.entry, 'entry');
  return runtime;
}

/** Validate the host before importing it, so Node cannot use an ancestor checkout as a fallback. */
export function requireInstalledNode(runtime) {
  requireNodeIdentity(runtimeFile(runtime, runtime.manifest.node, 'Node executable', true), {
    platform: runtime.manifest.platform, arch: runtime.manifest.arch, version: runtime.manifest.versions.node,
  }, { platform: process.platform, arch: process.arch, version: process.versions.node, execPath: process.execPath });
}

export function requireInstalledHost(runtime) {
  requireInstalledNode(runtime);
  requireInstalledPackages(runtime);
  requireInstalledNativeModules(runtime);
}

/** Validate required packages both before publishing and before loading an installation. */
export function requireInstalledPackages(runtime) {
  for (const specifier of ['@deepseek-ai/dsh/profile-boot', '@deepseek-ai/dsh-app-boot',
    '@deepseek-ai/dsh-base', 'dsh-go-bridge', '@gxde-aios/plugin-kit/host',
    '@gxde-aios/plugin-kit/local-input', '@gxde-aios/plugin-kit/writer-lock',
    'gxde-plugin-workspace', 'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance',
    'gxde-plugin-modelscope', 'gxde-plugin-modelscope/package.json', 'gxde-plugin-modelscope/cordis.patch.yml',
    'gxde-plugin-session-deletion',
    'gxde-plugin-remote-companion', 'gxde-plugin-remote-companion/package.json',
    'gxde-plugin-remote-companion/cordis.patch.yml', 'ds-harness-remote',
    'ds-harness-remote/package.json', 'ds-harness-remote/cordis.patch.yml', 'ds-harness-remote/client']) {
    runtimeModule(runtime, specifier);
  }
  // packageHost materializes this standard patch as JSON (also valid YAML), with
  // installation-relative file names. Check it before importing the native Loader.
  const patchPath = runtimeModule(runtime, 'gxde-plugin-remote-companion/cordis.patch.yml');
  const patches = JSON.parse(readFileSync(patchPath, 'utf8'));
  const rows = patches.flatMap(patch => patch.insert ?? []);
  for (const name of ['ds-harness-remote', 'gxde-plugin-remote-companion']) {
    const entries = rows.filter(row => row.id === name);
    if (entries.length !== 1 || typeof entries[0].name !== 'string' || !entries[0].name.startsWith('./')) {
      throw new Error('Installed host runtime requires one materialized companion bundle entry for ' + name);
    }
    const path = resolve(dirname(patchPath), entries[0].name);
    const file = runtimeFile(runtime, relative(runtime.root, path).split(sep).join('/'), 'bundle entry ' + name);
    if (file !== runtimeModule(runtime, name)) {
      throw new Error('Installed host runtime companion bundle does not reference its required package: ' + name);
    }
  }
}

/** Optional capability admission is deliberately separate from ordinary Host startup. */
export function requireInstalledComputerUse(runtime) {
  const binding = requireComputerUsePayload(runtime);
  if (process.platform === 'linux') requireSystemComputerUse(runtime.manifest.computerUse);
  return binding;
}

// A renamed package or an npm alias can still install the browser backend. Ignore
// upstream devDependencies and test scripts: they do not participate in Host startup.
function checkControlPackage(path) {
  const pkg = JSON.parse(readFileSync(path, 'utf8'));
  const reject = name => { throw new Error(`Control-only Host contains a browser reference in ${path}: ${name}`); };
  const check = name => {
    if (name === 'chromium' || browserPackages.includes(name)) reject(name);
  };
  check(pkg.name);
  for (const field of ['dependencies', 'optionalDependencies', 'peerDependencies']) {
    for (const [name, spec] of Object.entries(pkg[field] ?? {})) {
      check(name);
      if (typeof spec === 'string' && spec.startsWith('npm:')) check(spec.slice(4).replace(/@[^@/]*$/, ''));
    }
  }
  for (const names of [pkg.bundleDependencies, pkg.bundledDependencies]) {
    if (Array.isArray(names)) names.forEach(check);
  }
  function checkEntry(value) {
    if (typeof value === 'string') {
      const target = value.replaceAll('\\', '/');
      const marker = 'node_modules/';
      const specifier = target.includes(marker) ? target.slice(target.lastIndexOf(marker) + marker.length) : target;
      if (browserScripts.includes(target.slice(target.lastIndexOf('/') + 1))
        || browserPackages.some(name => specifier === name || specifier.startsWith(name + '/'))) reject(value);
    } else if (value && typeof value === 'object') {
      for (const target of Object.values(value)) checkEntry(target);
    }
  }
  if (pkg.bin && typeof pkg.bin === 'object') {
    for (const name of Object.keys(pkg.bin)) if (browserLauncher.test(name)) reject(name);
  }
  for (const target of [pkg.bin, pkg.main, pkg.exports, pkg.imports]) checkEntry(target);
  for (const key of ['preinstall', 'install', 'postinstall', 'prestart', 'start', 'poststart']) {
    const command = pkg.scripts?.[key];
    if (command && /(?:^|[\s/\\])(?:playwright(?:-core|-mcp)?|browser-(?:runtime|cache)\.mjs)(?:\s|$)/.test(command)) reject(key);
  }
}

/** Release gate only: an installed dual-capability Host can still use control if its browser is damaged. */
export function requireControlOnlyPayload(runtime) {
  const { root, manifest } = runtime;
  if (manifest.browserExecutable !== null || ['browserRevision', 'browserSource', 'browserSha256', 'browserTreeSha256'].some(key => Object.hasOwn(manifest, key))
    || ['chromium', ...browserPackages].some(name => Object.hasOwn(manifest.versions, name))) {
    throw new Error('Control-only Host must not declare a browser');
  }
  if (lstatSync(join(root, 'browsers'), { throwIfNoEntry: false })) throw new Error('Control-only Host contains browsers');
  for (const name of browserScripts) {
    if (lstatSync(join(root, 'scripts', name), { throwIfNoEntry: false })) {
      throw new Error('Control-only Host contains a browser script or pin: ' + name);
    }
  }

  // Check nested packages and launchers, including materialized Windows shims. A directory
  // named chromium containing a third-party LICENSE is not a browser executable.
  const executable = /^(?:chrome|chromium|chrome-headless-shell|headless_shell|chrome_crashpad_handler|chrome-sandbox|Google Chrome for Testing)(?:\.exe)?$/i;
  function checkTree(directory, parent) {
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      const name = entry.name;
      if (parent === 'node_modules' && (name === '@playwright' || browserPackages.includes(name))
        || parent === '@deepseek-ai' && browserPackages.includes('@deepseek-ai/' + name)
        || parent === '.bin' && browserLauncher.test(name)
        || !entry.isDirectory() && executable.test(name)) {
        throw new Error('Control-only Host contains a browser component: ' + join(directory, name));
      }
      if (entry.isDirectory()) checkTree(join(directory, name), name);
      else if (name === 'package.json') {
        const path = join(directory, name);
        checkControlPackage(entry.isSymbolicLink() ? runtimeFile(runtime, relative(root, path).split(sep).join('/'), 'package metadata') : path);
      }
    }
  }
  checkTree(root);
  return requireComputerUsePayload(runtime);
}

/** The packager checks its own files before publication, not the build machine's installed deb. */
export function requireComputerUsePayload(runtime) {
  if (!Object.hasOwn(runtime?.manifest ?? {}, 'computerUse')) {
    throw new Error('Installed host runtime has no packaged computer-use capability. Install a Host packaged with --computer-use.');
  }
  const { manifest } = runtime, capability = manifest.computerUse;
  const target = computerUseTargets[process.platform];
  if (!target || manifest.platform !== process.platform || manifest.arch !== process.arch) {
    throw new Error('Installed computer-use capability requires a matching native platform and architecture');
  }
  const linux = process.platform === 'linux';
  if (capability?.schemaVersion !== 2 || capability.package !== target.package || capability.provider !== target.provider
    || linux && (capability.helper !== computerUseHelper || capability.helperVersion !== computerUseHelperVersion
      || typeof capability.helperSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(capability.helperSha256))
    || !linux && ['helper', 'helperVersion', 'helperSha256'].some(key => Object.hasOwn(capability, key))) {
    throw new Error('Installed host runtime has an invalid computer-use capability manifest');
  }
  const entry = runtimeFile(runtime, 'node_modules/' + target.package + '/package.json', 'computer-use package metadata');
  const binding = linux ? linuxProvider(runtime, entry) : nativeProvider(runtime, target);
  requireComputerUsePeers(runtime, target);
  if (!isDeepStrictEqual(computerUseFiles(runtime.root, process.platform), capability.files)) {
    throw new Error('Installed computer-use files do not match their SHA-256 digests');
  }
  return { ...binding, providerName: target.provider };
}

function linuxProvider(runtime, metadata) {
  const { manifest } = runtime;
  const provider = readComputerUsePackage(dirname(metadata));
  if (manifest.versions?.[computerUsePackage] !== provider.manifest.version) {
    throw new Error('Installed computer-use provider version does not match the runtime manifest');
  }
  for (const [specifier, name] of [[computerUsePackage, 'index.mjs'],
    [`${computerUsePackage}/package.json`, 'package.json'], [`${computerUsePackage}/bridge`, 'bridge.mjs'],
    [`${computerUsePackage}/cordis.patch.yml`, 'cordis.patch.yml']]) {
    if (runtimeModule(runtime, specifier) !== provider.files.get(name)) {
      throw new Error(`Installed computer-use package must resolve from its canonical package directory: ${specifier}`);
    }
  }
  return { helperPath: computerUseHelper, patchPath: provider.files.get('cordis.patch.yml') };
}

function nativeProvider(runtime, target) {
  const { platform, arch, versions, computerUse } = runtime.manifest;
  const file = (path, executable = false) => runtimeFile(runtime, 'node_modules/' + path, 'computer-use ' + path, executable);
  for (const [name, version] of Object.entries(target.versions)) {
    const metadata = JSON.parse(readFileSync(file(name + '/package.json'), 'utf8'));
    if (metadata.name !== name || metadata.version !== version || versions[name] !== version) {
      throw new Error('Installed computer-use requires exact package ' + name + '@' + version);
    }
  }
  for (const [path, digest] of Object.entries(nativeComputerUseFiles(platform, arch))) {
    const native = file(path, platform === 'darwin');
    if (computerUse.files?.['node_modules/' + path] !== digest) throw new Error('Unrecognized official computer-use binary: ' + path);
    if (platform === 'win32') requireWindowsPE(native, arch);
    else requireMachO(native, arch, true);
  }
  if (platform === 'win32') {
    for (const name of consentFiles) file(windowsConsent + '/' + name);
    for (const path of ['@trycua/cua-driver/dist/index.js', '@trycua/cua-driver/dist/native/node-runtime.js',
      '@ubjs/node/typescript/dist/resolve-lib.js', '@ubjs/core/dist/esm/index.js']) file(path);
    if (runtimeModule(runtime, windowsConsent) !== file(windowsConsent + '/index.mjs')
      || runtimeModule(runtime, windowsAdapter) !== file(windowsAdapter + '/lib/index.js')) {
      throw new Error('Windows computer-use requires the canonical consent layer and official adapter');
    }
    return {};
  }
  const dir = macAdapter + '/native/bin/darwin-' + arch + '/';
  const current = JSON.parse(readFileSync(file(dir + 'current.json'), 'utf8'));
  const app = dir + current.bundle + '/DSH Computer Use.app/Contents/';
  if (!Object.hasOwn(nativeComputerUseFiles(platform, arch), app + 'MacOS/dsh-cua-native')
    || runtimeModule(runtime, macAdapter) !== file(macAdapter + '/lib/index.js')
    || runtimeModule(runtime, macUI) !== file(macUI + '/lib/index.js')) {
    throw new Error('macOS computer-use requires the pinned official application and permission UI');
  }
  file(app + 'Info.plist');
  file(app + '_CodeSignature/CodeResources');
  return { helperPath: file(app + 'MacOS/dsh-cua-native', true), patchPath: file(macBundle + '/cordis.patch.yml') };
}

function requireComputerUsePeers(runtime, target) {
  const { manifest } = runtime;
  const canonical = new Map();
  const peers = process.platform === 'win32' ? { ...computerUsePeers, ...windowsToolPeers } : computerUsePeers;
  for (const [name, version] of Object.entries(peers)) {
    const path = runtimeFile(runtime, `node_modules/${name}/package.json`, `computer-use peer ${name}`);
    const peer = JSON.parse(readFileSync(path, 'utf8'));
    if (peer.name !== name || peer.version !== version || manifest.versions?.[name] !== version) {
      throw new Error(`Installed computer-use requires exact peer ${name}@${version}`);
    }
    if (runtimeModule(runtime, `${name}/package.json`) !== path) {
      throw new Error(`Installed computer-use peer metadata is not canonical: ${name}`);
    }
    const specifiers = [name, `${name}/package.json`];
    if (name === '@deepseek-ai/dsh-computer-use') specifiers.push(`${name}/brand`);
    for (const specifier of specifiers) {
      const entry = runtimeModule(runtime, specifier);
      runtimeFile({ root: dirname(path) }, relative(dirname(path), entry).split(sep).join('/'), `computer-use peer entry ${specifier}`);
      canonical.set(specifier, entry);
    }
  }
  // The provider, official registry and Host must share the same Cordis/registry identity,
  // including the brand export. Same-version private copies are still different registries.
  const consumers = [target.package, ...(process.platform === 'win32' ? [windowsAdapter] : process.platform === 'darwin' ? [macUI] : [])];
  for (const anchor of [...consumers.map(name => runtimeModule(runtime, name)), canonical.get('@deepseek-ai/dsh-computer-use'),
    runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'), runtimeModule(runtime, '@deepseek-ai/dsh-app-boot')]) {
    const consumer = { ...runtime, require: createRequire(anchor) };
    for (const [specifier, entry] of canonical) {
      if (runtimeModule(consumer, specifier) !== entry) {
        throw new Error(`Installed computer-use requires one canonical peer installation: ${specifier}`);
      }
    }
  }
}

/** Packaging and startup share the same selected native files, without loading foreign addons. */
export function requireInstalledNativeModules(runtime) {
  if (runtime.manifest.platform === 'win32') {
    try {
      return requireWindowsDependencies(runtime, (path, executable) => runtimeFile(runtime,
        relative(runtime.root, path).split(sep).join('/'), 'Windows native dependency', executable));
    } catch (cause) {
      throw new Error(`Installed Windows/${runtime.manifest.arch} host dependencies are unusable: ${cause.message}. Recreate the payload on native Windows x64 with the frozen lock and optional dependencies enabled.`, { cause });
    }
  }
  if (runtime.manifest.platform !== 'darwin') return;
  try {
    return requireDarwinDependencies(runtime, (path, executable) => runtimeFile(runtime,
      relative(runtime.root, path).split(sep).join('/'), 'native dependency', executable));
  } catch (cause) {
    throw new Error(`Installed Darwin/${runtime.manifest.arch} host dependencies are unusable: ${cause.message}. Recreate the payload on the matching native Mac with optional dependencies enabled.`, { cause });
  }
}

/** Resolve the exact chain used by the official provider and CLI, not just root hoists. */
export function requireBrowserPackages(runtime, target) {
  const provider = '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp';
  const entries = new Map();
  for (const [name, version] of Object.entries(target.browserVersions)) {
    const path = runtimeFile(runtime, `node_modules/${name}/package.json`, `${name} metadata`);
    const metadata = JSON.parse(readFileSync(path, 'utf8'));
    if (metadata.name !== name || metadata.version !== version || (runtime.manifest && runtime.manifest.versions[name] !== version)
      || runtimeModule(runtime, `${name}/package.json`) !== path) {
      throw new Error(`Expected the pinned ${name}@${version} inside this installation`);
    }
    const entry = runtimeModule(runtime, name);
    runtimeFile({ root: dirname(path) }, relative(dirname(path), entry).split(sep).join('/'), `${name} entry`);
    entries.set(name, entry);
  }
  const cli = runtimeFile(runtime, 'node_modules/@playwright/mcp/cli.js', 'Playwright MCP entry');
  for (const [anchor, name] of [[entries.get(provider), '@playwright/mcp/package.json'],
    [cli, 'playwright'], [cli, 'playwright-core'], [entries.get('playwright'), 'playwright-core']]) {
    if (runtimeModule({ ...runtime, require: createRequire(anchor) }, name) !== runtimeModule(runtime, name)) {
      throw new Error(`The browser provider must use the packaged ${name}, not a nested replacement`);
    }
  }
  runtimeModule({ ...runtime, require: createRequire(entries.get(provider)) }, '@deepseek-ai/dsh-experimental-browser-use-runtime/mcp');
  const descriptor = runtimeFile(runtime, 'node_modules/playwright-core/browsers.json', 'Playwright browser metadata');
  const chromium = JSON.parse(readFileSync(descriptor, 'utf8')).browsers.find(row => row.name === 'chromium');
  if (chromium?.revision !== target.browserRevision || chromium.browserVersion !== target.playwrightChromiumVersion) {
    throw new Error(`Pinned Playwright requires Chromium descriptor ${target.playwrightChromiumVersion} revision ${target.browserRevision}`);
  }
}

export function managedBrowserConfig(runtime) {
  const manifest = runtime?.manifest;
  if (manifest?.browserExecutable == null) {
    throw new Error('Installed host runtime has no managed Chromium. Prepare it with --browser-cache before enabling --browser-use.');
  }
  try {
    // The optional verifier itself must not be a dependency of ordinary startup.
    const { browserTarget, inspectBrowserCache } = createRequire(import.meta.url)('./browser-runtime.mjs');
    const target = browserTarget(manifest.platform, manifest.arch, { chromium: Object.hasOwn(manifest, 'browserSource') });
    relativeFile(manifest.browserExecutable, 'managed Chromium executable');
    if (manifest.platform !== process.platform || manifest.arch !== process.arch || manifest.versions.chromium !== target.chromiumVersion
      || manifest.browserSource !== target.browserSource
      || manifest.browserRevision !== target.browserRevision || manifest.browserExecutable !== `browsers/${target.browserDirectory}/${target.executable}`
      || manifest.browserSha256 !== target.executableSha256 || manifest.browserTreeSha256 !== target.treeSha256) {
      throw new Error(`Expected Chromium ${target.chromiumVersion} revision ${target.browserRevision} for ${target.platform}/${target.arch} at its pinned path with matching SHA-256`);
    }
    requireBrowserPackages(runtime, target);
    inspectBrowserCache(join(runtime.root, 'browsers'), target, true);
    const executablePath = runtimeFile(runtime, manifest.browserExecutable, 'managed Chromium executable', true);
    return { mode: 'launch', headless: true, executablePath };
  } catch (cause) {
    throw new Error(`Cannot enable --browser-use: ${cause.message}. Reinstall the complete Host with --browser-cache.`, { cause });
  }
}
