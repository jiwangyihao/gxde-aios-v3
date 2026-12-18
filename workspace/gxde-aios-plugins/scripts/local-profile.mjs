import { fileURLToPath, pathToFileURL } from 'node:url';
import { accessSync, readFileSync } from 'node:fs';
import { findPackageJSON } from 'node:module';
import { dirname, isAbsolute, relative, sep } from 'node:path';
import { isJsExpr } from '@deepseek-ai/cordis-plugin-loader';
import { composeEntries, loadOverlayPatches, loadProfileDirectory, readProfileManifest, writeProfileBundles } from '@deepseek-ai/dsh-app-boot';
import { installedRuntime, managedBrowserConfig, requireInstalledComputerUse, runtimeFile, runtimeModule } from './runtime-manifest.mjs';
import { computerUsePackage, computerUseProviderName, macAdapter, macBundle, macUI, windowsAdapter, windowsConsent } from './computer-use-runtime.mjs';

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
function bundleLayer(pkg, runtime, patchPath = localPath(pkg + '/cordis.patch.yml', runtime)) {
  const layer = loadOverlayPatches('dsh', patchPath);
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

function hasPlugin(entries, id, pkg) {
  const path = localPath(pkg, installedRuntime());
  const visit = rows => rows.some(row => row.id === id || row.name === pkg
    || (typeof row.name === 'string' && (row.name.startsWith('file:') ? fileURLToPath(row.name) : row.name) === path)
    || ((row.group || row.name === 'cordis:group' || row.name === '@deepseek-ai/cordis-plugin-group')
      && Array.isArray(row.config) && visit(row.config)));
  return visit(entries);
}

// Legacy reuse markers did not distinguish saved rows from launch-only overlays.
// Once a saved registration is attested, later user removal remains authoritative.
const needsSupplyDecision = marker => marker?.version !== 1
  || (marker.mode === 'reuse' && marker.source !== 'profile');

/** Provision once through the native profile, without replacing user configuration. */
export function prepareRemoteCompanionProfile(profile, installAnchor, overlays = []) {
  const companion = 'gxde-plugin-remote-companion', native = 'ds-harness-remote';
  const manifest = readProfileManifest('dsh', profile.dir);
  const bundles = manifest.dsh?.profile?.bundles ?? [];
  const dependencies = manifest.dependencies ?? {};
  let provisioning = manifest.gxdeHost?.remoteCompanion;
  const companionSelected = bundles.includes(companion);
  const nativeSelected = bundles.includes(native);
  const companionDisabled = !companionSelected && Object.hasOwn(dependencies, companion)
    && provisioning?.normalizedCompanion !== true;
  const nativeDisabled = !nativeSelected && Object.hasOwn(dependencies, native);
  const normalizeCompanion = companionSelected && (nativeSelected || nativeDisabled);
  const layers = normalizeCompanion ? profile.layers.filter(layer => layer.packageName !== companion) : profile.layers;
  const savedLayers = [...layers.map(layer => layer.patches), profile.patches];
  const savedRows = composeEntries(savedLayers);
  const rows = overlays.length ? composeEntries([...savedLayers, overlays]) : savedRows;
  const nativePresent = hasPlugin(rows, native, native);
  const savedNative = nativeSelected || hasPlugin(savedRows, native, native);
  let reuseNative = provisioning?.mode === 'reuse';
  if (normalizeCompanion || needsSupplyDecision(provisioning)) {
    const mode = companionDisabled || nativeDisabled ? 'disabled'
      : companionSelected && !normalizeCompanion ? 'bundle' : savedNative || nativePresent ? 'reuse' : 'bundle';
    reuseNative = mode === 'reuse';
    // A launch-only replacement suppresses duplicates for this invocation, not
    // future default supply. In particular, do not perpetuate a poisoned marker.
    if (mode !== 'reuse' || savedNative) {
      provisioning = { version: 1, mode, ...(mode === 'reuse' ? { source: 'profile' } : {}),
        ...(normalizeCompanion || provisioning?.normalizedCompanion ? { normalizedCompanion: true } : {}) };
      const selected = normalizeCompanion ? bundles.filter(name => name !== companion)
        : mode === 'bundle' && !companionSelected ? [...bundles, companion] : bundles;
      writeProfileBundles(profile.dir, {
        ...manifest, gxdeHost: { ...manifest.gxdeHost, remoteCompanion: provisioning },
      }, selected);
      profile = loadProfileDirectory('dsh', profile.dir, installAnchor);
    }
  }
  const selected = profile.layers.some(layer => layer.packageName === companion);
  if (profile.skippedBundles.some(bundle => bundle.packageName === companion)) {
    throw new Error('Required gxde-plugin-remote-companion bundle could not load; reinstall the complete companion package.');
  }
  // Reuse settings/authentication owned by the native row. An existing facade
  // also remains authoritative, including an explicitly disabled facade row.
  const reuse = reuseNative && !selected && nativePresent && !nativeDisabled
    && !companionDisabled && !hasPlugin(rows, companion, companion);
  return { profile, remoteCompanion: reuse ? 'reuse' : false };
}

/** Install the provider as native profile base once, never as a settings-shadowing overlay. */
export function prepareModelScopeProfile(profile, installAnchor, overlays = []) {
  const providerPackage = 'gxde-plugin-modelscope';
  const manifest = readProfileManifest('dsh', profile.dir);
  if (needsSupplyDecision(manifest.gxdeHost?.modelscope)) {
    const bundles = manifest.dsh?.profile?.bundles ?? [];
    const selected = bundles.includes(providerPackage);
    const disabled = !selected && Object.hasOwn(manifest.dependencies ?? {}, providerPackage);
    const savedLayers = [...profile.layers.map(layer => layer.patches), profile.patches];
    const savedRows = composeEntries(savedLayers);
    const savedProvider = hasPlugin(savedRows, 'gxde-modelscope', providerPackage);
    const rows = overlays.length ? composeEntries([...savedLayers, overlays]) : savedRows;
    const mode = selected ? 'bundle' : disabled ? 'disabled' : savedProvider ? 'reuse' : 'bundle';
    if (mode === 'bundle' && !selected && hasPlugin(rows, 'gxde-modelscope', providerPackage)) return profile;
    writeProfileBundles(profile.dir, {
      ...manifest, gxdeHost: { ...manifest.gxdeHost, modelscope: {
        version: 1, mode, ...(mode === 'reuse' ? { source: 'profile' } : {}),
      } },
    }, mode === 'bundle' && !selected ? [...bundles, providerPackage] : bundles);
    profile = loadProfileDirectory('dsh', profile.dir, installAnchor);
  }
  // A durable decision survives native disable/uninstall. Launch-only reuse
  // never creates one; legacy unproven reuse is reconsidered above.
  if (profile.skippedBundles.some(bundle => bundle.packageName === providerPackage)) {
    throw new Error('Selected gxde-plugin-modelscope bundle could not load; reinstall the complete provider package.');
  }
  return profile;
}

// Neither the native Windows SDK nor the macOS helper may be selected or reconfigured by a profile.
const nativePackages = new Set([windowsConsent, windowsAdapter, macAdapter, macBundle, macUI,
  'dsh-computer-use-windows', 'dsh-codex-computer-use']);
function nativeComputerUsePatches(runtime, binding, selected) {
  if (selected.providers.length || selected.registries.length) {
    throw new Error('Native Computer Use requires a single installation-owned registry and provider.');
  }
  const guarded = runtimeFile(runtime, 'scripts/computer-use-runtime.mjs', 'local computer-use entry');
  if (process.platform === 'win32') {
    // DSH warns about optional plugin failures. Its required webserver must not
    // listen or announce readiness before the local consent fiber is active.
    const servers = selected.rows.filter(({ row }) => row.id === 'webserver');
    if (servers.length !== 1 || servers[0].disabled) throw new Error('Windows Computer Use requires one enabled Host webserver');
    const { inject } = servers[0].row;
    return [{ insert: [
      entry('computer-use', '@deepseek-ai/dsh-computer-use', {}, runtime),
      { id: 'gxde-windows-local-consent', name: guarded },
    ] }, { id: 'webserver', inject: Array.isArray(inject)
      ? [...inject, 'gxdeWindowsSafety'] : { ...inject, gxdeWindowsSafety: null } }];
  }
  // The stock bundle's only conditional is its Darwin check. Materialize it here, before JSON serialization.
  const rows = composeEntries([bundleLayer(macBundle, runtime, binding.patchPath)]);
  const required = ['@deepseek-ai/dsh-computer-use', macAdapter, macUI];
  if (rows.length !== required.length || rows.some((row, i) => row.name !== runtimeModule(runtime, required[i]))) {
    throw new Error('Invalid official macOS Computer Use permission bundle');
  }
  return [{ insert: rows.map(({ id, name }, i) => ({ id, name: i === 1 ? guarded : name })) }];
}

/** Prepare local rows without persisting enables or helper paths; the root launch record governs activation. */
export function prepareComputerUseProfile(profile, runtime, { computerUse = false, overlays = [],
  binding = computerUse ? requireInstalledComputerUse(runtime) : null } = {}) {
  const originalProfile = profile;
  const providerPackage = computerUsePackage, registryPackage = '@deepseek-ai/dsh-computer-use';
  const providerName = computerUseProviderName;
  const packages = new Map();
  const packageOf = name => {
    if (typeof name !== 'string') return undefined;
    if (!isAbsolute(name) && !name.startsWith('file:')) {
      const slash = name.indexOf('/', name.startsWith('@') ? name.indexOf('/') + 1 : 0);
      return slash < 0 ? name : name.slice(0, slash);
    }
    if (!packages.has(name)) {
      const manifest = findPackageJSON(isAbsolute(name) ? pathToFileURL(name).href : name);
      packages.set(name, manifest ? JSON.parse(readFileSync(manifest, 'utf8')).name : undefined);
    }
    return packages.get(name);
  };
  const inspect = entries => {
    const rows = [], registries = [], providers = [];
    const visit = (entries, disabled = false, conditional = false) => {
      for (const row of entries) {
        const inactive = disabled || row.disabled === true;
        const uncertain = conditional || (row.disabled !== undefined && typeof row.disabled !== 'boolean');
        const pkg = packageOf(row.name);
        if (!inactive && nativePackages.has(pkg)) {
          throw new Error('Native Computer Use must use the trusted local --computer-use selection, not a profile or adapter override.');
        }
        const target = pkg === providerPackage || row.id === providerName ? providers
          : pkg === registryPackage || row.id === 'computer-use' ? registries : null;
        const record = { row, pkg, disabled: inactive };
        rows.push(record);
        if (target) {
          if (!inactive && uncertain) throw new Error('Computer Use activation must use an unconditional local selection; conditional disabled rows are ambiguous.');
          target.push(record);
        }
        if ((row.group || row.name === 'cordis:group' || row.name === '@deepseek-ai/cordis-plugin-group') && Array.isArray(row.config)) {
          visit(row.config, inactive, uncertain);
        }
      }
    };
    visit(entries);
    return { rows, registries, providers };
  };
  const compose = (selected, patches = []) => composeEntries([...selected.layers.map(layer => layer.patches), selected.patches, overlays, patches]);
  let selected = inspect(compose(profile));
  if (profile.skippedBundles.some(bundle => nativePackages.has(bundle.packageName))) {
    throw new Error('Unavailable native Computer Use bundle; use the trusted local --computer-use selection.');
  }
  if (!computerUse) {
    if (selected.providers.some(row => !row.disabled) || profile.skippedBundles.some(bundle => bundle.packageName === providerPackage)) {
      throw new Error('GXDE Computer Use requires the trusted local --computer-use option and a validated installed Linux helper.');
    }
    return { profile, patches: [] };
  }
  if (process.platform !== 'linux') return { profile, patches: nativeComputerUsePatches(runtime, binding, selected) };

  // Resolve launch-owned inserts through all saved and CLI settings first. Keep the
  // result in invocation overlays, not transient bundle layers that native HMR drops.
  const canonical = bundleLayer(providerPackage, runtime, binding.patchPath);
  const declared = composeEntries([canonical]);
  const missing = new Set(declared.filter(row => !(row.id === providerName ? selected.providers : selected.registries).length).map(row => row.id));
  if (missing.size) {
    const patches = canonical.map(patch => patch.insert ? { ...patch, insert: patch.insert.filter(row => missing.has(row.id)) } : patch);
    profile = { ...profile, layers: [...profile.layers, {
      packageName: providerPackage, packageDir: dirname(binding.patchPath), patchPaths: [binding.patchPath], patches,
    }] };
    selected = inspect(compose(profile));
  }
  const patches = missing.size ? [{ insert: selected.rows.filter(({ row }) => missing.has(row.id)).map(({ row }) => row) }] : [];
  for (const [rows, pkg, label] of [[selected.registries, registryPackage, 'registry'], [selected.providers, providerPackage, 'provider']]) {
    if (rows.filter(row => !row.disabled).length > 1) throw new Error('Duplicate enabled Computer Use ' + label + ' rows; select one authority explicitly.');
    const canonicalName = declared.find(row => packageOf(row.name) === pkg).name;
    for (const { row, disabled, pkg: actualPackage } of rows) {
      if (disabled) continue;
      if (actualPackage !== pkg || localPath(row.name, runtime) !== canonicalName) {
        throw new Error('Computer Use ' + label + ' must use its canonical same-installation package.');
      }
    }
  }
  const active = selected.providers.find(row => !row.disabled)?.row;
  if (!active) return { profile: originalProfile, patches };
  if (!selected.registries.some(row => !row.disabled)) {
    throw new Error('Computer Use provider cannot activate while the official registry is disabled.');
  }
  if (!active.id || selected.rows.filter(({ row }) => row.id === active.id).length !== 1) {
    throw new Error('Computer Use provider needs a unique explicit row id to bind its installed helper.');
  }
  if (active.config !== undefined && (active.config === null || typeof active.config !== 'object'
    || Array.isArray(active.config) || isJsExpr(active.config))) {
    throw new Error('Computer Use provider configuration must be an object with a locally bound helperPath.');
  }
  // This overlay runs after home/profile/CLI configuration, but never enables a row.
  patches.push({ id: active.id, config: { ...active.config, helperPath: binding.helperPath } });
  const effective = inspect(compose(originalProfile, patches)).providers.filter(row => !row.disabled);
  if (effective.length !== 1 || effective[0].row.config?.helperPath !== binding.helperPath) {
    throw new Error('Computer Use provider helperPath is not bound in the effective profile; use a provider row addressable by native patches.');
  }
  return { profile: originalProfile, patches };
}

// Check the effective rows, not just the generated inserts: native --patch
// overlays run last and could otherwise switch to an unverified browser or CDP.
function requireBrowserSelection(profile, home, patches, overlays, selected) {
  const rows = composeEntries([...profile.layers.map(layer => layer.patches), profile.patches, home, patches, overlays]);
  const expected = new Map(selected.map(row => [row.id, row]));
  function visit(entries, conditional = false) {
    for (const row of entries) {
      if (row.disabled === true) continue;
      const uncertain = conditional || (row.disabled !== undefined && row.disabled !== false);
      const name = typeof row.name === 'string' && row.name.startsWith('file:') ? fileURLToPath(row.name) : row.name;
      if (row.id === 'browser-use' || row.id === 'experimental-browser-use-playwright-mcp'
        || (typeof name === 'string' && /(?:^|[\\/])@deepseek-ai[\\/]dsh-(?:browser-use|experimental-browser-use-playwright-mcp)(?:[\\/]|$)/.test(name))) {
        const binding = expected.get(row.id);
        if (!binding || uncertain || name !== binding.name || (binding.config && (row.config?.mode !== 'launch'
          || row.config.headless !== true || row.config.executablePath !== binding.config.executablePath))) {
          throw new Error('Browser Use requires --browser-use and the verified managed Chromium; profile or --patch overrides are not allowed.');
        }
        expected.delete(row.id);
      }
      if ((row.group || row.name === 'cordis:group' || row.name === '@deepseek-ai/cordis-plugin-group') && Array.isArray(row.config)) {
        visit(row.config, uncertain);
      }
    }
  }
  visit(rows);
  if (expected.size) throw new Error('A profile or --patch disabled the managed --browser-use provider or registry.');
}

/** Desktop overlay; native DSH owns models, credentials, sessions and authorization. */
export function localProfile({ browserUse = false, remoteCompanion = true, browserProfile, browserHome = [], browserOverlays = [] } = {}) {
  if (typeof browserUse !== 'boolean') throw new TypeError('browserUse must be an explicit local boolean selection');
  const runtime = installedRuntime();
  const browserConfig = browserUse && runtime ? managedBrowserConfig(runtime) : undefined;
  const browser = browserUse ? [
    entry('browser-use', '@deepseek-ai/dsh-browser-use', {}, runtime),
    entry('experimental-browser-use-playwright-mcp', '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp',
      { config: browserConfig ?? { mode: 'launch', headless: true } }, runtime),
  ] : [];
  if (browserUse && !runtime && !JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).packageManager) {
    throw new Error('Cannot enable --browser-use without the managed Host manifest. Reinstall the complete Host.');
  }
  const remote = remoteCompanion ? bundleLayer('gxde-plugin-remote-companion', runtime) : [];
  if (remoteCompanion === 'reuse') {
    for (const patch of remote) if (patch.insert) patch.insert = patch.insert.filter(row => row.id !== 'ds-harness-remote');
  }
  const patches = [
    ...bundleLayer('gxde-plugin-workspace', runtime),
    ...bundleLayer('gxde-plugin-portal', runtime),
    ...bundleLayer('gxde-plugin-todo', runtime),
    ...bundleLayer('gxde-plugin-balance', runtime),
    ...remote,
    { insert: [
      entry('dsh-go-bridge', 'dsh-go-bridge', {}, runtime),
      entry('gxde-plugin-session-deletion', 'gxde-plugin-session-deletion', {}, runtime),
      ...browser,
    ] },
  ];
  if (runtime && browserProfile) requireBrowserSelection(browserProfile, browserHome, patches, browserOverlays, browser);
  return patches;
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href===import.meta.url) {
  process.stdout.write(JSON.stringify(localProfile(),null,2)+'\n');
}
