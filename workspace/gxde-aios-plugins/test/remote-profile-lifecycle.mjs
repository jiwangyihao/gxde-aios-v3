import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, symlink, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { contextHome } from './context-host.mjs';
import { remoteValue, verifyUnconfiguredRemote } from './remote-control.mjs';

const [scenario, phase] = process.argv.slice(2);
assert.ok(['existing', 'mixed', 'disabled', 'disabled-mixed', 'disabled-companion', 'managed'].includes(scenario));
assert.ok(['first', 'restart', 'removed'].includes(phase));
const disabled = scenario.startsWith('disabled');
const reuseNative = scenario === 'existing' || scenario === 'mixed';
const mixedRegistration = scenario === 'mixed' || scenario === 'disabled-mixed';
const { home } = await contextHome(phase === 'first' ? 'restartable' : 'reopen');
process.env.M9_TEST_HOME = home;
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, { recursive: true, mode: 0o700 });
const { readProfileManifest, writeProfileBundles } = await import('@deepseek-ai/dsh-app-boot');
const { prepareProfile } = await import('@deepseek-ai/dsh/profile-boot');
const { startHost } = await import('../scripts/start-host.mjs');
const companion = 'gxde-plugin-remote-companion', native = 'ds-harness-remote';
const profile = prepareProfile('web');
const stateFile = join(home, 'remote-lifecycle.json');
const overlay = join(home, 'lifecycle.patch.json');
let expected;
if (phase === 'first') {
  expected = { marker: randomUUID(), logLevel: 'warn' };
  const manifest = readProfileManifest('dsh', profile.dir);
  const dependencies = { ...manifest.dependencies };
  if (scenario !== 'managed') {
    // A genuine installed third-party package, including the disabled-package case.
    const modules = join(profile.dir, 'node_modules');
    await mkdir(modules, { recursive: true });
    const installedPackages = mixedRegistration ? [native, companion]
      : [scenario === 'disabled-companion' ? companion : native];
    for (const installedPackage of installedPackages) {
      const packagePath = fileURLToPath(import.meta.resolve(installedPackage + '/package.json'));
      await symlink(dirname(packagePath), join(modules, installedPackage));
      dependencies[installedPackage] = JSON.parse(await readFile(packagePath, 'utf8')).version;
    }
  }
  expected.dependencies = dependencies;
  const bundles = [...manifest.dsh.profile.bundles,
    ...(mixedRegistration ? [companion] : []), ...(reuseNative ? [native] : [])];
  writeProfileBundles(profile.dir, {
    ...manifest, dependencies, userMetadata: { retained: expected.marker },
    gxdeHost: { unrelatedSetting: expected.marker },
  }, bundles);
  if (reuseNative) {
    await writeFile(profile.patchPath, JSON.stringify([{ id: native, config: {
      enabled: true, role: 'host', logLevel: expected.logLevel, sidebar: { entry: 'compact' },
      terminal: { enabled: false }, remoteTools: { enabled: false }, hostControl: { enabled: false },
      codex: { enabled: false }, cursor: { enabled: false }, acp: { enabled: false },
    } }]), { mode: 0o600 });
  }
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { mode: 0o600 });
} else {
  expected = JSON.parse(await readFile(stateFile, 'utf8'));
}
const beforePatch = await readFile(profile.patchPath, 'utf8');
const { ctx, shutdown } = await startHost({ patchFiles: [overlay], args: ['--port', '0'] });
try {
  const manifest = readProfileManifest('dsh', profile.dir);
  assert.equal(manifest.userMetadata.retained, expected.marker);
  assert.equal(manifest.gxdeHost.unrelatedSetting, expected.marker);
  assert.deepEqual(manifest.dependencies, expected.dependencies, 'Registration must preserve installed user dependencies');
  assert.equal(await readFile(profile.patchPath, 'utf8'), beforePatch, 'Startup must not rewrite user patches');
  const nativeEntries = [...ctx.get('loader').entries()].filter(entry => entry.options.id === native);
  if (disabled || phase === 'removed') {
    assert.equal(ctx.get('dshRemote'), undefined, 'A disabled or removed bundle must remain inactive');
    assert.equal(ctx.get('gxdeRemoteCompanion'), undefined);
    assert.equal(nativeEntries.length, 0, 'Native Loader must not mount an implicit replacement');
  } else {
    assert.equal(nativeEntries.length, 1, 'Only one canonical native service may mount');
    const origin = ctx.get('webApp').getAdvertisedUrl();
    const login = await fetch(ctx.get('connection').authenticatedUrl(origin), { redirect: 'manual' });
    const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
    assert.ok(cookie);
    const settings = await verifyUnconfiguredRemote(origin, cookie);
    assert.ok(ctx.get('dshRemote'));
    assert.ok(ctx.get('gxdeRemoteCompanion'));
    const status = await remoteValue(origin, cookie, 'status');
    if (phase === 'first') expected.deviceId = status.host.deviceId;
    else assert.equal(status.host.deviceId, expected.deviceId, 'Startup must preserve the native device identity');
    if (reuseNative) {
      assert.equal(settings.config.logLevel, expected.logLevel);
      assert.equal(settings.config.sidebar.entry, 'compact');
      assert.ok(ctx.get('profileContext').startedBundles.includes(native));
      assert.ok(!ctx.get('profileContext').startedBundles.includes(companion), 'Reuse the existing native bundle without duplicating it');
    } else {
      assert.ok(ctx.get('profileContext').startedBundles.includes(companion));
      if (phase === 'first') {
        expected.sidebarEntry = settings.config.sidebar?.entry === 'compact' ? 'standard' : 'compact';
        await remoteValue(origin, cookie, 'settings.appearance.set', { sidebarEntry: expected.sidebarEntry });
      }
      assert.equal((await remoteValue(origin, cookie, 'settings.get')).config.sidebar.entry, expected.sidebarEntry,
        'Native settings writes survive recomposition and restart');
    }
    assert.equal((await ctx.get('gxdeRemoteCompanion').refreshRemote()).available, true);
  }
  assert.equal(ctx.get('gxdeDesktopControl'), undefined);
  for (const tool of ctx.get('tools').definitions()) assert.ok(!/^(remote_|companion_)/.test(tool.name));
} finally {
  await shutdown.shutdown(0);
}
await writeFile(stateFile, JSON.stringify(expected), { mode: 0o600 });
if (!disabled && phase === 'restart') {
  const manifest = readProfileManifest('dsh', profile.dir);
  writeProfileBundles(profile.dir, manifest, manifest.dsh.profile.bundles.filter(name => name !== companion && name !== native));
}
console.log('GXDE_REMOTE_PROFILE_LIFECYCLE_VERIFIED');
