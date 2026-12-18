// Read-only installed CLI witness: imports identify code; no apply, tool, grant or reset is invoked.
import assert from 'node:assert/strict';
import { readFile, readlink, realpath } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, relative, isAbsolute } from 'node:path';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

export const name = 'gxde-computer-use-installed-observer';
export const inject = ['tools', 'webApp', 'connection'];

export async function apply(ctx) {
  const root = await realpath(process.env.GXDE_COMPUTER_USE_RUNTIME);
  const selected = process.env.GXDE_COMPUTER_USE_EXPECTED === 'enabled';
  const manifest = JSON.parse(await readFile(join(root, 'gxde-host-runtime.json'), 'utf8'));
  assert.equal(await realpath(process.execPath), await realpath(join(root, manifest.node)));
  assert.equal(await realpath(process.argv[1]), await realpath(join(root, manifest.entry)));
  const requireInstalled = createRequire(join(root, 'package.json'));
  const helper = '/usr/bin/gxde-computer-use';
  if (selected) assert.equal(await realpath(manifest.computerUse.helper), helper);
  const launch = ctx.root.get('launchEnvironment');
  assert.ok(Object.isFrozen(launch) && Object.isFrozen(launch.gxdeComputerUse));
  assert.deepEqual(launch.gxdeComputerUse, selected
    ? { version: 1, enabled: true, helperPath: helper, helperSha256: manifest.computerUse.helperSha256 }
    : { version: 1, enabled: false });
  assert.throws(() => { launch.gxdeComputerUse.enabled = !selected; }, TypeError);
  const registryFile = selected && await realpath(requireInstalled.resolve('@deepseek-ai/dsh-computer-use'));
  const providerFile = selected && await realpath(requireInstalled.resolve('gxde-dsh-computer-use'));
  for (const file of selected ? [registryFile, providerFile] : []) {
    const path = relative(root, file);
    assert.ok(path && !path.startsWith('..') && !isAbsolute(path), 'Capability member must belong to this installation');
  }
  const [registryModule, providerModule] = selected ? await Promise.all([
    import(pathToFileURL(registryFile).href), import(pathToFileURL(providerFile).href),
  ]) : [];
  const deadline = Date.now() + 5000;
  while (selected && ctx.get('computerUse')?.providerName !== 'gxde-computer-use-linux' && Date.now() < deadline) await delay(25);
  const registry = ctx.get('computerUse');
  const rows = [...ctx.get('loader').entries()];
  const registries = rows.filter(row => selected && row.moduleNamespace?.default === registryModule.default);
  const providers = rows.filter(row => selected && row.moduleNamespace?.apply === providerModule.apply);
  const toolNames = ctx.get('tools').definitions().map(tool => tool.name).filter(name => name.startsWith('gxde_desktop_')).sort();
  const safety = ctx.get('gxdeDesktopSafety');
  if (selected) {
    assert.equal(registry?.providerName, 'gxde-computer-use-linux');
    assert.equal(registries.length, 1, 'Exactly one official registry must own the provider');
    assert.equal(providers.length, 1, 'Exactly one installed Linux provider must load');
    assert.equal(await realpath(providers[0].options.config.helperPath), helper, 'Native config must bind this installation helper');
    assert.ok(toolNames.includes('gxde_desktop_list'));
    assert.ok(safety);
    assert.notEqual(safety.snapshot().state, 'active', 'Discovery is not a native lease');
  } else {
    assert.equal(registry?.providerName, undefined);
    assert.equal(rows.some(row => row.options.id === 'gxde-computer-use-linux'), false);
    assert.deepEqual(toolNames, []);
    assert.equal(safety, undefined);
  }
  assert.ok(!toolNames.includes('gxde_desktop_reset'), 'No remote reset tool may be exposed');
  const children = (await readFile('/proc/self/task/' + process.pid + '/children', 'utf8')).trim().split(/\s+/).filter(Boolean);
  let helperChildren = 0;
  for (const pid of children) {
    try { if (await realpath('/proc/' + pid + '/exe') === helper) helperChildren++; }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  assert.equal(helperChildren, 0, 'Discovery must not start the lazy supervised helper');
  console.log('GXDE_N06_DISCOVERY ' + JSON.stringify({ selected, pid: process.pid,
    node: process.execPath, entry: process.argv[1], platform: process.platform,
    launchBinding: launch.gxdeComputerUse,
    providerName: registry?.providerName ?? null, registryEntries: registries.length, providerEntries: providers.length,
    modules: selected ? { registry: relative(root, registryFile), provider: relative(root, providerFile) } : null,
    helper, configuredHelper: providers[0]?.options.config.helperPath ?? null,
    helperChildren, tools: toolNames, safetyState: safety?.snapshot().state ?? null,
    networkNamespace: await readlink('/proc/self/ns/net'), pidNamespace: await readlink('/proc/self/ns/pid'),
    toolCallsMadeByObserver: 0, inputOrGrantCalled: false }));
}
