// Real startHost cold starts over synthetic, test-owned profiles only.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { dirname, join, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import net from 'node:net';
import childProcess from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';
import { contextHome } from './context-host.mjs';
import { verifyUnconfiguredRemote } from './remote-control.mjs';

const [scenario, phase] = process.argv.slice(2);
const scenarios = ['cli-overlay', 'home-overlay', 'cli-disabled-rows', 'cli-disable-patch',
  'saved', 'saved-disabled', 'saved-removed', 'bundle-removed', 'disabled', 'legacy-reuse', 'legacy-overlay',
  'legacy-saved', 'legacy-disabled', 'legacy-removed'];
assert.ok(scenarios.includes(scenario));
assert.ok(['first', 'restart', 'again'].includes(phase));
const { home } = await contextHome(phase === 'first' ? 'restartable' : 'reopen');
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, { recursive: true, mode: 0o700 });
const bin = join(home, 'empty-bin');
await mkdir(bin, { recursive: true, mode: 0o700 });
process.env.PATH = bin;
process.env.MODELSCOPE_ACCESS_TOKEN = 'synthetic-profile-supply-not-a-vendor-token';
const deny = () => { throw new Error('Profile supply fixture denied external I/O'); };
let loopback;
const nativeFetch = globalThis.fetch, connect = net.Socket.prototype.connect;
globalThis.fetch = (input, init) => {
  const url = new URL(input instanceof Request ? input.url : input);
  if (url.origin !== loopback || url.username || url.password) return deny();
  return nativeFetch(input, init);
};
net.Socket.prototype.connect = function (...args) {
  const option = Array.isArray(args[0]) ? args[0][0] : args[0];
  const { host, port, path } = typeof option === 'object' && option !== null ? option : { host: args[1], port: option };
  if (path || host !== '127.0.0.1' || 'http://127.0.0.1:' + port !== loopback) return deny();
  return connect.apply(this, args);
};
for (const method of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
  const original = childProcess[method];
  childProcess[method] = function (program, args, options) {
    assert.ok(method === 'spawnSync' && program === 'systemd-run' && options?.env?.PATH === bin,
      'Profile supply fixture denies unrelated subprocesses');
    return original.call(this, program, args, options);
  };
}
syncBuiltinESMExports();
const { readProfileManifest, writeProfileBundles } = await import('@deepseek-ai/dsh-app-boot');
const { prepareProfile } = await import('@deepseek-ai/dsh/profile-boot');
const { startHost } = await import('../scripts/start-host.mjs');
const provider = 'gxde-plugin-modelscope', companion = 'gxde-plugin-remote-companion', native = 'ds-harness-remote';
const profile = prepareProfile('web');
assert.ok(profile.dir.startsWith(join(home, 'dsh') + sep));
const saved = scenario.startsWith('saved') || scenario === 'legacy-saved';
const temporary = ['cli-overlay', 'home-overlay', 'cli-disabled-rows', 'legacy-overlay'].includes(scenario);
const disabledRows = scenario === 'saved-disabled' || scenario === 'cli-disabled-rows';
const modelId = saved ? 'synthetic-modelscope' : 'gxde-modelscope';
const nativeId = saved ? 'synthetic-native-remote' : native;
const model = { id: 'synthetic/profile-supply', name: 'Saved synthetic model', contextWindow: 4096, maxTokens: 128, input: ['text'] };
const rows = [
  { id: modelId, name: import.meta.resolve(provider), disabled: disabledRows,
    config: { providers: { modelscope: { models: [model] } } } },
  { id: nativeId, name: import.meta.resolve(native), disabled: disabledRows, inject: ['webServer'],
    config: { enabled: true, role: 'host', logLevel: 'warn', sidebar: { entry: 'compact' },
      terminal: { enabled: false }, remoteTools: { enabled: false }, hostControl: { enabled: false },
      codex: { enabled: false }, cursor: { enabled: false }, acp: { enabled: false } } },
];
const overlay = scenario === 'home-overlay' ? join(process.env.DSH_HOME, 'cordis.patch.yml') : join(home, 'temporary.patch.json');
const safety = join(home, 'no-external-services.patch.json');
const fixtureFile = join(home, 'fixture.json');
let fixture;
if (phase === 'first') {
  const manifest = readProfileManifest('dsh', profile.dir);
  const marker = scenario === 'legacy-disabled' ? { version: 1, mode: 'disabled' }
    : scenario === 'legacy-removed' ? { version: 1, mode: 'bundle' }
    : scenario.startsWith('legacy-') ? { version: 1, mode: 'reuse' } : undefined;
  const dependencies = { ...manifest.dependencies };
  if (scenario === 'disabled') {
    const modules = join(profile.dir, 'node_modules');
    await mkdir(modules, { recursive: true });
    for (const pkg of [provider, native]) {
      const packagePath = fileURLToPath(import.meta.resolve(pkg + '/package.json'));
      const metadata = JSON.parse(await readFile(packagePath, 'utf8'));
      dependencies[pkg] = metadata.version;
      await symlink(dirname(packagePath), join(modules, pkg), process.platform === 'win32' ? 'junction' : 'dir');
    }
  }
  fixture = { dependencies, metadata: 'synthetic-profile-supply-retained' };
  writeProfileBundles(profile.dir, { ...manifest, dependencies,
    userMetadata: { retained: fixture.metadata },
    gxdeHost: { unrelatedSetting: fixture.metadata, ...(marker ? { modelscope: marker, remoteCompanion: marker } : {}) },
  }, manifest.dsh.profile.bundles);
  if (saved) await writeFile(profile.patchPath, JSON.stringify([
    { insert: [{ id: 'synthetic-user-group', name: 'cordis:group', group: true, config: rows }] },
  ]), { mode: 0o600 });
  if (temporary || scenario === 'cli-disable-patch') await writeFile(overlay, JSON.stringify(
    scenario === 'cli-disable-patch' ? [{ id: modelId, disabled: true }, { id: nativeId, disabled: true }]
      : [{ insert: rows }]), { mode: 0o600 });
  await writeFile(safety, JSON.stringify([
    ...['session-title-llm', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
      'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { mode: 0o600 });
  await writeFile(fixtureFile, JSON.stringify(fixture), { mode: 0o600 });
} else {
  fixture = JSON.parse(await readFile(fixtureFile, 'utf8'));
  if (temporary || scenario === 'cli-disable-patch') await rm(overlay, { force: true });
}
const patchBefore = await readFile(profile.patchPath);
const homeBefore = scenario === 'home-overlay' && phase === 'first' ? await readFile(overlay) : undefined;
const manifestBefore = await readFile(join(profile.dir, 'package.json'));
const patchFiles = [safety, ...((temporary || scenario === 'cli-disable-patch') && phase === 'first' && scenario !== 'home-overlay' ? [overlay] : [])];
const host = await startHost({ patchFiles, args: ['--port', '0'] });
try {
  const { ctx } = host;
  const manifest = readProfileManifest('dsh', profile.dir);
  assert.deepEqual(await readFile(profile.patchPath), patchBefore, 'Startup must preserve all saved user patches byte-for-byte');
  if (homeBefore) assert.deepEqual(await readFile(overlay), homeBefore, 'Startup must not rewrite home overlays');
  assert.deepEqual(manifest.dependencies, fixture.dependencies);
  assert.equal(manifest.userMetadata.retained, fixture.metadata);
  assert.equal(manifest.gxdeHost.unrelatedSetting, fixture.metadata);
  const removed = (scenario === 'saved-removed' || scenario === 'bundle-removed') && phase !== 'first';
  const rowExpected = !['disabled', 'legacy-disabled', 'legacy-removed'].includes(scenario) && !removed;
  const active = rowExpected && scenario !== 'saved-disabled'
    && !(phase === 'first' && ['cli-disabled-rows', 'cli-disable-patch'].includes(scenario));
  if (active) {
    // Web readiness precedes asynchronous native identity/control setup.
    // Exercise the real authenticated control endpoint before reading services.
    loopback = ctx.get('webApp').getAdvertisedUrl();
    const login = await fetch(ctx.get('connection').authenticatedUrl(loopback), { redirect: 'manual' });
    const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
    assert.ok(cookie);
    await login.body?.cancel();
    await verifyUnconfiguredRemote(loopback, cookie);
  }
  const entries = [...ctx.get('loader').entries()];
  const modelEntries = entries.filter(entry => ['gxde-modelscope', 'synthetic-modelscope'].includes(entry.options.id));
  const nativeEntries = entries.filter(entry => [native, 'synthetic-native-remote'].includes(entry.options.id));
  assert.equal(modelEntries.length, rowExpected ? 1 : 0, 'ModelScope must have exactly one registration, including nested saved rows');
  assert.equal(nativeEntries.length, rowExpected ? 1 : 0, 'Remote must have exactly one native registration');
  assert.equal(ctx.llm.listConfigurableProviders().filter(row => row.provider === 'modelscope').length, active ? 1 : 0);
  assert.equal(ctx.llm.listProviders().filter(row => row.id === 'modelscope').length, active ? 1 : 0);
  assert.equal(Boolean(ctx.get('dshRemote')), active);
  assert.ok(entries.filter(entry => entry.options.id === companion).length <= 1, 'Never insert a duplicate facade');
  if (active) {
    assert.ok(ctx.get('gxdeRemoteCompanion'));
    assert.equal((await ctx.get('gxdeRemoteCompanion').refreshRemote()).available, true);
    if (saved || (temporary && phase === 'first')) {
      assert.equal(nativeEntries[0].options.config.logLevel, 'warn');
      assert.equal(nativeEntries[0].options.config.sidebar.entry, 'compact');
      assert.ok((await ctx.llm.listModels('modelscope')).some(row => row.id === model.id && row.name === model.name));
    }
  }
  const supplied = rowExpected && !saved && !(temporary && phase === 'first');
  for (const pkg of [provider, companion]) {
    assert.equal(manifest.dsh.profile.bundles.filter(name => name === pkg).length, Number(supplied));
    assert.equal(ctx.get('profileContext').startedBundles.includes(pkg), supplied);
  }
  if (temporary && phase === 'first') {
    assert.deepEqual(await readFile(join(profile.dir, 'package.json')), manifestBefore,
      'A launch-only replacement must not persist a supply decision, including legacy poisoned reuse');
  }
  if (phase === 'again' || removed) {
    assert.deepEqual(await readFile(join(profile.dir, 'package.json')), manifestBefore,
      'Restart must preserve a settled supply decision, including later user removal');
  }
  if (saved) {
    for (const marker of [manifest.gxdeHost.modelscope, manifest.gxdeHost.remoteCompanion]) {
      assert.equal(marker.mode, 'reuse');
      assert.equal(marker.source, 'profile');
    }
  } else if (supplied) {
    assert.equal(manifest.gxdeHost.modelscope.mode, 'bundle');
    assert.equal(manifest.gxdeHost.remoteCompanion.mode, 'bundle');
  }
  console.log('GXDE_PROFILE_SUPPLY_RESULT ' + JSON.stringify({ scenario, phase, active,
    modelRegistrations: modelEntries.length, nativeRegistrations: nativeEntries.length,
    bundles: manifest.dsh.profile.bundles, markers: manifest.gxdeHost,
    savedPatchSha256: createHash('sha256').update(patchBefore).digest('hex'), savedPatchesUnchanged: true }));
} finally {
  await host.shutdown.shutdown(0);
}
if (scenario === 'saved-removed' && phase === 'first') await writeFile(profile.patchPath, '[]\n', { mode: 0o600 });
if (scenario === 'bundle-removed' && phase === 'first') {
  const manifest = readProfileManifest('dsh', profile.dir);
  writeProfileBundles(profile.dir, manifest, manifest.dsh.profile.bundles.filter(pkg => pkg !== provider && pkg !== companion));
}
