// Actual installed startHost API: simultaneous roots, native Include and reload. No desktop operations.
import assert from 'node:assert/strict';
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';

const [runtimeArg, outputArg] = process.argv.slice(2);
assert.ok(runtimeArg && outputArg, 'Usage: computer-use-launch-context.mjs INSTALLED_RUNTIME OUTPUT');
const { home } = await contextHome();
process.env.M9_TEST_HOME = home;
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
process.env.gxdeComputerUse = JSON.stringify({ version: 1, enabled: true });
const root = await realpath(resolve(runtimeArg)), output = resolve(outputArg);
const manifest = JSON.parse(await readFile(join(root, 'gxde-host-runtime.json'), 'utf8'));
assert.equal(await realpath(process.execPath), await realpath(join(root, manifest.node)));
const installed = createRequire(join(root, 'package.json'));
const providerFile = installed.resolve('gxde-dsh-computer-use');
const registryFile = installed.resolve('@deepseek-ai/dsh-computer-use');
const providerModule = await import(pathToFileURL(providerFile).href);
const helper = await realpath(manifest.computerUse.helper);
assert.equal(helper, '/usr/bin/gxde-computer-use');
const { startHost } = await import(pathToFileURL(join(root, manifest.entry)).href);
const base = [
  { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
];
const basic = join(home, 'local.patch.json'), included = join(home, 'included.json');
const includeOverlay = join(home, 'include.patch.json'), collision = join(home, 'collision.patch.json');
await writeFile(basic, JSON.stringify(base));
await writeFile(included, JSON.stringify([
  { id: 'included-registry', name: pathToFileURL(registryFile).href },
  { id: 'included-provider', name: pathToFileURL(providerFile).href, config: { helperPath: helper } },
]));
await writeFile(includeOverlay, JSON.stringify([...base, { insert: [
  { id: 'owned-include', name: 'cordis:include', config: { path: included } },
] }]));
await writeFile(collision, JSON.stringify([...base, { insert: [
  { id: 'gxde-plugin-workspace', name: pathToFileURL(providerFile).href, config: { helperPath: '/untrusted/helper' } },
] }]));
let enabled, disabled;
const observations = [];
const desktopTools = ctx => ctx.get('tools').definitions().map(tool => tool.name).filter(name => name.startsWith('gxde_desktop_')).sort();
try {
  await assert.rejects(startHost({ computerUse: true, patchFiles: [collision], args: ['--port', '0'] }), /unique explicit row id/);
  enabled = await startHost({ computerUse: true, patchFiles: [basic], args: ['--port', '0'] });
  await enabled.ctx.get('loader').await();
  const selected = enabled.ctx.root.get('launchEnvironment');
  assert.deepEqual(selected.gxdeComputerUse, { version: 1, enabled: true, helperPath: helper, helperSha256: manifest.computerUse.helperSha256 });
  assert.ok(enabled.ctx.get('computerUse'), 'The installed registry must load when reusing a provisioned profile');
  assert.equal(enabled.ctx.get('computerUse').providerName, 'gxde-computer-use-linux');
  assert.ok(desktopTools(enabled.ctx).includes('gxde_desktop_list'));

  disabled = await startHost({ patchFiles: [includeOverlay], args: ['--port', '0'] });
  const loader = disabled.ctx.get('loader');
  await loader.await();
  const unselected = disabled.ctx.root.get('launchEnvironment');
  assert.notEqual(disabled.ctx.root, enabled.ctx.root);
  assert.notEqual(unselected, selected);
  assert.notEqual(unselected.gxdeComputerUse, selected.gxdeComputerUse);
  assert.deepEqual(unselected.gxdeComputerUse, { version: 1, enabled: false });
  for (const value of [selected, selected.gxdeComputerUse, unselected, unselected.gxdeComputerUse]) assert.ok(Object.isFrozen(value));
  const entry = [...loader.entries()].find(row => row.options.id === 'included-provider');
  assert.equal(entry?.moduleNamespace?.apply, providerModule.apply, 'The native Include must actually import the installed provider');
  for (const phase of ['include-start', 'include-reload']) {
    if (phase === 'include-reload') {
      await entry.update({ disabled: true });
      await entry.update({ disabled: false });
      await loader.await();
    }
    await assert.rejects(entry.fiber.await(), /not enabled by this managed host/);
    assert.equal(disabled.ctx.get('computerUse').providerName, undefined);
    assert.equal(disabled.ctx.get('gxdeDesktopSafety'), undefined);
    assert.deepEqual(desktopTools(disabled.ctx), []);
    assert.equal(disabled.ctx.root.get('launchEnvironment'), unselected);
    assert.equal(enabled.ctx.root.get('launchEnvironment'), selected);
    assert.equal(enabled.ctx.get('computerUse').providerName, 'gxde-computer-use-linux');
    observations.push({ phase, includedProvider: providerFile, rejected: true,
      enabledRoot: selected.gxdeComputerUse, disabledRoot: unselected.gxdeComputerUse,
      enabledProvider: enabled.ctx.get('computerUse').providerName, disabledTools: desktopTools(disabled.ctx) });
  }
  const children = (await readFile('/proc/self/task/' + process.pid + '/children', 'utf8')).trim().split(/\s+/).filter(Boolean);
  for (const pid of children) {
    try { assert.notEqual(await realpath('/proc/' + pid + '/exe'), helper, 'Registration must not launch the helper'); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
} finally {
  for (const host of [disabled, enabled]) if (host) await host.shutdown.shutdown(0);
}
await mkdir(output, { recursive: true, mode: 0o700 });
const proof = { schema: 'gxde.n06.installed-launch-context.v1', root, versions: manifest.versions,
  collisionRejected: true, observations, nativeInputExercised: false, helperExecuted: false };
await writeFile(join(output, 'result.json'), JSON.stringify(proof, null, 2) + '\n', { mode: 0o600 });
console.log('GXDE_N06_LAUNCH_CONTEXT ' + JSON.stringify(proof));
