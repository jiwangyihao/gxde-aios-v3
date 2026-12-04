import { accessSync, constants, lstatSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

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
    throw new Error(`Installed host runtime ${label} is missing, inaccessible or outside the managed payload: ${path}`, { cause });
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
    throw new Error('Installed host runtime manifest has an unsupported schema, platform or architecture');
  }
  if (!manifest.versions || typeof manifest.versions !== 'object' || Array.isArray(manifest.versions)
    || typeof manifest.versions.node !== 'string'
    || Object.values(manifest.versions).some(value => typeof value !== 'string' || !value)) {
    throw new Error('Installed host runtime manifest is missing its package versions');
  }
  if (manifest.browserExecutable !== null) relativeFile(manifest.browserExecutable, 'browserExecutable');
  runtime.manifest = manifest;
  runtimeFile(runtime, manifest.node, 'Node executable', true);
  runtimeFile(runtime, manifest.entry, 'entry');
  return runtime;
}

/** Validate the host before importing it, so Node cannot use an ancestor checkout as a fallback. */
export function requireInstalledHost(runtime) {
  if (process.versions.node !== runtime.manifest.versions.node) {
    throw new Error(`Installed host runtime requires its managed Node ${runtime.manifest.versions.node}; running ${process.versions.node}`);
  }
  for (const specifier of ['@deepseek-ai/dsh/profile-boot', '@deepseek-ai/dsh-app-boot',
    '@deepseek-ai/dsh-base', 'dsh-go-bridge', '@gxde-aios/plugin-kit/host',
    '@gxde-aios/plugin-kit/local-input', '@gxde-aios/plugin-kit/writer-lock',
    'gxde-plugin-workspace', 'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance']) {
    runtimeModule(runtime, specifier);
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
  return { mode: 'launch', headless: true,
    executablePath: runtimeFile(runtime, runtime.manifest.browserExecutable, 'managed Chromium executable', true) };
}
