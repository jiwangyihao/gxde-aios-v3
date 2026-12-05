import { fileURLToPath, pathToFileURL } from 'node:url';
import { accessSync } from 'node:fs';
import { isAbsolute, relative, sep } from 'node:path';
import { composeEntries, loadOverlayPatches, loadProfileDirectory, readProfileManifest, writeProfileBundles } from '@deepseek-ai/dsh-app-boot';
import { installedRuntime, managedBrowserConfig, runtimeFile, runtimeModule } from './runtime-manifest.mjs';

const localPath = (pkg, runtime) => {
  const path = pkg.startsWith('file:') ? fileURLToPath(pkg) : isAbsolute(pkg) ? pkg : null;
  if (runtime) return path === null ? runtimeModule(runtime, pkg)
    : runtimeFile(runtime, relative(runtime.root, path).split(sep).join('/'), 'bundle entry');
  const resolved = path ?? fileURLToPath(import.meta.resolve(pkg));
  accessSync(resolved);
  return resolved;
};
const entry = (id, pkg=id, options={}, runtime=null) => ({id,name:localPath(pkg, runtime),...options});

/** Read the package-owned bundle; resolve inserted rows for this local installation. */
function bundleLayer(pkg, runtime) {
  const layer = loadOverlayPatches('dsh', localPath(pkg + '/cordis.patch.yml', runtime));
  for (const patch of layer) for (const row of patch.insert ?? []) row.name = localPath(row.name, runtime);
  return layer;
}
export function localWorkspaceLayer() {
  return bundleLayer('gxde-plugin-workspace', installedRuntime());
}
/** Explicit opt-in read-approval layer for callers that request the existing adapter. */
export function desktopWorkspaceLayer() {
  const runtime = installedRuntime();
  return [...bundleLayer('gxde-plugin-workspace', runtime),
    {insert:[entry('gxde-workspace-read-approval', 'gxde-plugin-workspace/read-approval', {}, runtime)]}];
}

/** Provision once through the native profile, without replacing user configuration. */
export function prepareRemoteCompanionProfile(profile, installAnchor, overlays = []) {
  const companion = 'gxde-plugin-remote-companion', native = 'ds-harness-remote';
  const manifest = readProfileManifest('dsh', profile.dir);
  const bundles = manifest.dsh?.profile?.bundles ?? [];
  const dependencies = manifest.dependencies ?? {};
  const companionSelected = bundles.includes(companion);
  const nativeSelected = bundles.includes(native);
  const companionDisabled = !companionSelected && Object.hasOwn(dependencies, companion);
  const nativeDisabled = !nativeSelected && Object.hasOwn(dependencies, native);
  const normalizeCompanion = companionSelected && (nativeSelected || nativeDisabled);
  const layers = normalizeCompanion ? profile.layers.filter(layer => layer.packageName !== companion) : profile.layers;
  const rows = composeEntries([...layers.map(layer => layer.patches), profile.patches, overlays]);
  const nativePath = localPath(native, installedRuntime());
  const hasNative = entries => entries.some(row => row.id === native || row.name === native
    || (typeof row.name === 'string' && (row.name.startsWith('file:') ? fileURLToPath(row.name) : row.name) === nativePath)
    || (row.group && Array.isArray(row.config) && hasNative(row.config)));
  const nativePresent = hasNative(rows);
  const existingNative = nativeSelected || nativePresent;
  let provisioning = manifest.gxdeHost?.remoteCompanion;
  if (normalizeCompanion || provisioning?.version !== 1) {
    const mode = companionDisabled || nativeDisabled ? 'disabled'
      : companionSelected && !normalizeCompanion ? 'bundle' : existingNative ? 'reuse' : 'bundle';
    // A removed full companion bundle is not an independently disabled companion:
    // the existing native registration now supplies its facade-only integration.
    provisioning = { version: 1, mode, ...(normalizeCompanion ? { normalizedCompanion: true } : {}) };
    const selected = normalizeCompanion ? bundles.filter(name => name !== companion)
      : mode === 'bundle' && !companionSelected ? [...bundles, companion] : bundles;
    writeProfileBundles(profile.dir, {
      ...manifest, gxdeHost: { ...manifest.gxdeHost, remoteCompanion: provisioning },
    }, selected);
    profile = loadProfileDirectory('dsh', profile.dir, installAnchor);
  }
  const selected = profile.layers.some(layer => layer.packageName === companion);
  if (profile.skippedBundles.some(bundle => bundle.packageName === companion)) {
    throw new Error('Required gxde-plugin-remote-companion bundle could not load; reinstall the complete companion package.');
  }
  // An already-installed native bundle owns its settings and authentication. Reuse it;
  // only the facade row from the same package patch is needed in the launch overlay.
  const reuse = provisioning.mode === 'reuse' && !selected && nativePresent
    && (!companionDisabled || provisioning.normalizedCompanion === true);
  return { profile, remoteCompanion: reuse ? 'reuse' : false };
}
/** Desktop overlay; native DSH owns models, credentials, sessions and authorization. */
export function localProfile({ browserUse = false, remoteCompanion = true } = {}) {
  const runtime = installedRuntime();
  const browserConfig = browserUse && runtime ? managedBrowserConfig(runtime) : { mode: 'launch', headless: true };
  const remote = remoteCompanion ? bundleLayer('gxde-plugin-remote-companion', runtime) : [];
  if (remoteCompanion === 'reuse') {
    for (const patch of remote) if (patch.insert) patch.insert = patch.insert.filter(row => row.id !== 'ds-harness-remote');
  }
  return [
    ...bundleLayer('gxde-plugin-workspace', runtime),
    ...bundleLayer('gxde-plugin-portal', runtime),
    ...bundleLayer('gxde-plugin-todo', runtime),
    ...bundleLayer('gxde-plugin-balance', runtime),
    ...remote,
    { insert: [
      entry('dsh-go-bridge', 'dsh-go-bridge', {}, runtime),
      ...(browserUse ? [
        entry('browser-use', '@deepseek-ai/dsh-browser-use', {}, runtime),
        entry('experimental-browser-use-playwright-mcp', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
          { config: browserConfig }, runtime),
      ] : []),
    ] },
  ];
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  process.stdout.write(JSON.stringify(localProfile(),null,2)+'\n');
}
