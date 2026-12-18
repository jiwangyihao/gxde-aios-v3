// Linux server regression: real Cordis, DSH, adapter, catalog and executor. The
// isolated child stands in only for the Windows pipe; it can never grant a lease.
import assert from 'node:assert/strict';
import { copyFile, cp, mkdir, symlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { mock } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { boot } from '@deepseek-ai/dsh-app-boot';
import { CuaDriver } from '@trycua/cua-driver';
import { contextHome } from './context-host.mjs';
import { prepareComputerUseProfile } from '../scripts/local-profile.mjs';

const { home } = await contextHome();
assert.equal(process.platform, 'linux');
const source = fileURLToPath(new URL('..', import.meta.url));
const root = join(home, 'host'), modules = join(root, 'node_modules');
const entry = join(root, 'scripts/computer-use-runtime.mjs');
await mkdir(dirname(entry), { recursive: true });
await copyFile(join(source, 'scripts/computer-use-runtime.mjs'), entry);
await symlink(join(source, 'node_modules'), join(home, 'node_modules'), 'dir');
const list = mock.method(CuaDriver.prototype, 'listToolsJson');
const dispatch = mock.method(CuaDriver.prototype, 'callTool', () => assert.fail('unauthorized SDK dispatch'));
const platform = Object.getOwnPropertyDescriptor(process, 'platform');
Object.defineProperty(process, 'platform', { value: 'win32' });
const runtime = await import(pathToFileURL(entry));
runtime.guardNativeComputerUse(root);
const server = { id: 'webserver', name: '@deepseek-ai/dsh-host-webserver', inject: ['tools'], config: { host: '127.0.0.1', port: 0 } };
const profile = { layers: [], patches: [{ insert: [server] }], skippedBundles: [] };
const installation = { root, require: createRequire(entry) };
const config = join(root, 'config.json');
await writeFile(config, JSON.stringify([server]));
process.env.SystemRoot = join(home, 'local');
const pipe = join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe');
await mkdir(dirname(pipe), { recursive: true });
let working;
async function launch({ enabled = true, collision = false } = {}) {
  const selection = Object.freeze(enabled ? { version: 1, enabled, provider: 'cua-driver-native' } : { version: 1, enabled });
  const { patches } = prepareComputerUseProfile(profile, installation, {
    computerUse: enabled, binding: enabled ? { providerName: selection.provider } : null,
  });
  return boot('consent-test', config, patches, async ctx => {
    ctx.provide('launchEnvironment', Object.freeze({ gxdeComputerUse: selection }));
    for (const id of ['session', 'session-projection', 'llm', 'system-prompt', 'tools', 'tool-executor-native',
      'agent', 'agent-loop', 'fs-local', 'working-directory', 'tool-working-directory']) {
      const plugin = await import('@deepseek-ai/dsh-' + id);
      await ctx.plugin(plugin.default ?? plugin, {});
    }
    working = ctx.get('tools').get('working_directory');
    assert.ok(working);
    if (collision) ctx.get('tools').register({ ...working, name: 'cua_driver_native__click' });
  }, pathToFileURL(entry).href);
}
async function ordinary(edition) {
  const host = await launch({ enabled: false });
  try {
    assert.ok(host.get('webServer').port > 0);
    assert.equal(host.get('computerUse'), undefined);
    assert.equal(host.get('gxdeWindowsSafety'), undefined);
    assert.deepEqual(host.get('tools').definitions(), [working]);
    assert.equal(list.mock.callCount(), 0);
    console.log(`${edition}: ordinary Host listening, Computer Use off`);
  } finally { await host.fiber.dispose(); }
}

await ordinary('slim');
for (const pkg of ['@deepseek-ai/dsh-computer-use', runtime.windowsAdapter]) {
  await cp(join(source, 'node_modules', pkg), join(modules, pkg), { recursive: true });
}
const consent = join(modules, runtime.windowsConsent);
await mkdir(consent);
for (const file of runtime.consentFiles) {
  await copyFile(join(source, '../gxde-aios-platform/windows-consent', file), join(consent, file));
}
await ordinary('complete');
await assert.rejects(import(pathToFileURL(join(consent, 'index.mjs'))), /managed local consent entry/);
await assert.rejects(import(pathToFileURL(join(modules, runtime.windowsAdapter, 'lib/index.js'))), /managed local consent entry/);

// The stock loader only warns about optional failures. A missing safety process
// or an SDK startup failure must instead prevent the required webserver starting.
await assert.rejects(launch(), /Windows local safety channel unavailable/);
await writeFile(pipe, `#!${process.execPath}
const input = require('node:readline').createInterface({ input: process.stdin });
input.on('line', line => {
  const { method, id } = JSON.parse(line);
  if (method === 'ready') console.log(JSON.stringify({ id, ready: !process.env.TEST_HOTKEY_BUSY }));
  if (method === 'request') console.log(JSON.stringify({ event: 'stopped', source: 'test-pipe' }));
});\n`, { mode: 0o700 });
process.env.TEST_HOTKEY_BUSY = '1';
await assert.rejects(launch(), /emergency hotkey unavailable/);
delete process.env.TEST_HOTKEY_BUSY;
list.mock.mockImplementationOnce(async () => { throw Error('catalog unavailable'); });
await assert.rejects(launch(), /catalog unavailable/);
await assert.rejects(launch({ collision: true }), /already registered outside local consent/);
console.log('Rejected: direct imports, absent safety process, unavailable hotkey, SDK load error, occupied native name');
const host = await launch();
Object.defineProperty(process, 'platform', platform);
let handle;
try {
  runtime.requireWindowsConsent(host);
  assert.ok(host.get('webServer').port > 0);
  const safety = host.get('gxdeWindowsSafety'), tools = host.get('tools');
  const agents = host.get('agents');
  handle = await agents.create({ sessionId: 'windows-consent', meta: { cwd: home } });
  const exec = { agent: handle.agent, signal: AbortSignal.timeout(5000) };
  const catalog = JSON.parse(await list.mock.calls.at(-1).result).tools;
  const native = catalog.map(tool => 'cua_driver_native__' + tool.name);
  const expected = ['working_directory', 'gxde_windows_request_permission', ...native].sort();
  assert.equal(tools.get('working_directory'), working);
  assert.deepEqual(tools.definitions().map(tool => tool.name).sort(), expected);
  const prompt = await host.get('systemPrompt').assemble({ scope: handle.agent });
  assert.deepEqual(prompt.tools.map(tool => tool.name).sort(), expected);
  const call = async (name, args) => {
    const { results } = await agents.withInitiator(handle.agent, () => tools.execute({ ...exec,
      calls: [{ id: name, type: 'tool-call', name, arguments: JSON.stringify(args) }] }));
    return results[0].result;
  };
  assert.equal((await call('working_directory', {})).value.cwd, home);
  const bounds = { pid: process.pid, window_id: 1 };
  for (const name of native) await assert.rejects(tools.get(name).execute(bounds, exec), /No local window lease/);
  const read = tools.get('cua_driver_native__get_window_state');
  assert.equal((await call(read.name, bounds)).isError, true);
  const request = tools.get('gxde_windows_request_permission');
  const args = { ...bounds, level: 'observe', ttlMs: 1000 };
  await assert.rejects(request.execute(args, exec), /permission stopped/);
  assert.deepEqual(safety.snapshot(), { state: 'stopped', source: 'test-pipe' });
  await assert.rejects(request.execute(args, exec), /terminal/);
  await assert.rejects(read.execute(bounds, exec), /terminal/);
  assert.throws(() => runtime.requireWindowsConsent(host), /active local consent/);
  const owner = [...host.get('loader').entries()].find(row => row.options.id === 'gxde-windows-local-consent');
  await owner.fiber.dispose();
  assert.equal(host.get('gxdeWindowsSafety'), undefined);
  assert.equal(host.get('computerUse').providerName, undefined);
  assert.deepEqual(tools.definitions(), [working]);
  await assert.rejects(read.execute(bounds, exec), /terminal/);
  assert.equal(dispatch.mock.callCount(), 0);
  console.log(`Real SDK catalog: ${native.length}; all denied, working_directory preserved, prompt unique, stop terminal, provider released`);
} finally {
  await handle?.dispose();
  await host.fiber.dispose();
}
