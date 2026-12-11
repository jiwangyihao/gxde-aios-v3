import { accessSync, constants, lstatSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { requireDarwinDependencies, requireMachO, requireNativeEnvironment, requireNodeIdentity } from './native-runtime.mjs';
import { requireWindowsPE, requireWindowsDependencies } from './windows-runtime.mjs';
import { computerUseHelper, computerUsePackage, computerUsePeers, computerUseProviderName, readComputerUsePackage, requireComputerUseHelper } from './computer-use-runtime.mjs';

export const runtimeManifestName = 'gxde-host-runtime.json';
const distributionRoot = fileURLToPath(new URL('..', import.meta.url));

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
    || Object.values(manifest.versions).some(value => typeof value !== 'string' || !value)) {
    throw new Error('Installed host runtime manifest is missing its package versions');
  }
  runtime.manifest = manifest;
  const node = runtimeFile(runtime, manifest.node, 'Node executable', true);
  if (manifest.platform === 'darwin') requireMachO(node, manifest.arch, true);
  if (manifest.platform === 'win32') requireWindowsPE(node, manifest.arch, true);
  runtimeFile(runtime, manifest.entry, 'entry');
  if (manifest.browserExecutable !== null) {
    const browser = runtimeFile(runtime, manifest.browserExecutable, 'managed Chromium executable', true);
    if (manifest.platform === 'darwin') requireMachO(browser, manifest.arch, true);
    if (manifest.platform === 'win32') requireWindowsPE(browser, manifest.arch, true);
  }
  return runtime;
}

/** Validate the host before importing it, so Node cannot use an ancestor checkout as a fallback. */
export function requireInstalledHost(runtime) {
  requireNodeIdentity(runtimeFile(runtime, runtime.manifest.node, 'Node executable', true), {
    platform: runtime.manifest.platform, arch: runtime.manifest.arch, version: runtime.manifest.versions.node,
  }, { platform: process.platform, arch: process.arch, version: process.versions.node, execPath: process.execPath });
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
  if (Object.hasOwn(runtime.manifest ?? {}, 'computerUse')) requireInstalledComputerUse(runtime);
}

/** One opt-in capability, bound to this installation; never resolve a helper through PATH. */
export function requireInstalledComputerUse(runtime) {
  if (!Object.hasOwn(runtime?.manifest ?? {}, 'computerUse')) {
    throw new Error('Installed host runtime has no packaged computer-use capability. Prepare it with --computer-use-provider and --computer-use-helper before enabling --computer-use.');
  }
  const { manifest } = runtime, capability = manifest.computerUse;
  if (process.platform !== 'linux' || manifest.platform !== 'linux' || manifest.arch !== process.arch) {
    throw new Error('Installed computer-use capability requires native Linux with a matching architecture');
  }
  if (!capability || capability.package !== computerUsePackage || capability.provider !== computerUseProviderName
    || capability.helper !== computerUseHelper || typeof capability.helperSha256 !== 'string'
    || !/^[a-f0-9]{64}$/.test(capability.helperSha256)) {
    throw new Error('Installed host runtime has an invalid computer-use capability manifest');
  }
  const metadata = runtimeFile(runtime, `node_modules/${computerUsePackage}/package.json`, 'computer-use package metadata');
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
  const canonical = new Map();
  for (const [name, version] of Object.entries(computerUsePeers)) {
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
  for (const anchor of [provider.files.get('index.mjs'), canonical.get('@deepseek-ai/dsh-computer-use'),
    runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'), runtimeModule(runtime, '@deepseek-ai/dsh-app-boot')]) {
    const consumer = { ...runtime, require: createRequire(anchor) };
    for (const [specifier, entry] of canonical) {
      if (runtimeModule(consumer, specifier) !== entry) {
        throw new Error(`Installed computer-use requires one canonical peer installation: ${specifier}`);
      }
    }
  }
  const helperPath = runtimeFile(runtime, computerUseHelper, 'computer-use helper', true);
  if (requireComputerUseHelper(helperPath, manifest.arch) !== capability.helperSha256) {
    throw new Error('Installed computer-use helper SHA-256 digest does not match the runtime manifest; reinstall the complete payload');
  }
  return { helperPath, patchPath: provider.files.get('cordis.patch.yml'), providerName: computerUseProviderName };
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

export function managedBrowserConfig(runtime) {
  for (const specifier of ['@deepseek-ai/dsh-browser-use',
    '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp', '@playwright/mcp', 'playwright', 'playwright-core']) {
    runtimeModule(runtime, specifier);
  }
  const mcpManifest = runtimeModule(runtime, '@playwright/mcp/package.json');
  runtimeFile(runtime, relative(runtime.root, resolve(mcpManifest, '..', 'cli.js')).split(sep).join('/'), 'Playwright MCP entry');
  if (runtime.manifest.browserExecutable === null) {
    throw new Error('Installed host runtime has no managed Chromium. Prepare it with --browser-cache before enabling --browser-use.');
  }
  const executablePath = runtimeFile(runtime, runtime.manifest.browserExecutable, 'managed Chromium executable', true);
  if (runtime.manifest.platform === 'darwin') requireMachO(executablePath, runtime.manifest.arch, true);
  if (runtime.manifest.platform === 'win32') requireWindowsPE(executablePath, runtime.manifest.arch, true);
  return { mode: 'launch', headless: true, executablePath };
}
