#!/usr/bin/env node
// Native Windows bootstrap for the compiled, lock-bound Host source input.
// Official Node ZIP supplies this node.exe and npm.cmd; Bun is an explicit, pinned input.
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { delimiter, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs, promisify } from 'node:util';
import { requireWindowsPE } from './windows-runtime.mjs';

const run = promisify(execFile), source = fileURLToPath(new URL('..', import.meta.url));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const within = (root, path) => { const tail = relative(root, path); return tail === '' || tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail); };
let state, receipt;
try {
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Native Windows x64 is required; no cross-target override is supported');
  if (process.env.NODE_OPTIONS || process.env.NODE_PATH) throw new Error('Start with an unmodified official Node, without NODE_OPTIONS or NODE_PATH');
  const { values } = parseArgs({ options: { bun: { type: 'string' }, 'state-root': { type: 'string' }, output: { type: 'string' } } });
  for (const name of ['bun', 'state-root', 'output']) if (!values[name] || !isAbsolute(values[name])) throw new Error('--' + name + ' requires an absolute local path');
  const bun = await realpath(values.bun), output = resolve(values.output);
  state = resolve(values['state-root']);
  const root = await realpath(source);
  for (const path of [bun, output, state, root]) if (!/^[A-Za-z]:\\/.test(path)) throw new Error('Only owned local-drive paths are supported');
  if (within(root, output) || within(output, root) || within(root, state) || within(state, root)
    || within(state, output) || within(output, state)) throw new Error('Source, build state and final output must be separate directories');
  const manifestBytes = await readFile(join(root, 'package.json')), manifest = JSON.parse(manifestBytes);
  const lockBytes = await readFile(join(root, 'bun.lock'));
  if (process.versions.node !== manifest.dependencies.node) throw new Error('Use the exact Node version in the production manifest');
  requireWindowsPE(process.execPath, 'x64', true);
  requireWindowsPE(bun, 'x64', true);
  const systemRoot = process.env.SystemRoot ?? process.env.SYSTEMROOT;
  if (!systemRoot || !isAbsolute(systemRoot)) throw new Error('Windows SystemRoot is required');
  // Reserve fresh state; never adopt a user's existing HOME or npm configuration.
  await mkdir(state, { mode: 0o700 });
  const path = name => join(state, name);
  const environment = {
    HOME: path('home'), USERPROFILE: path('home'), APPDATA: path('appdata'), LOCALAPPDATA: path('localappdata'),
    DSH_HOME: path('dsh'), DSH_AGENTS_HOME: path('agents'), XDG_CONFIG_HOME: path('config'), XDG_DATA_HOME: path('data'),
    XDG_STATE_HOME: path('state'), XDG_CACHE_HOME: path('cache'), XDG_RUNTIME_DIR: path('run'),
    TMPDIR: path('tmp'), TEMP: path('tmp'), TMP: path('tmp'),
    BUN_INSTALL_CACHE_DIR: path('bun-cache'), npm_config_cache: path('npm-cache'),
    PATH: [dirname(process.execPath), dirname(bun), join(systemRoot, 'System32')].join(delimiter),
    SystemRoot: systemRoot, WINDIR: systemRoot, ComSpec: join(systemRoot, 'System32', 'cmd.exe'),
    CI: 'true', OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: '1',
  };
  for (const value of new Set(Object.values(environment).filter(value => value.startsWith(state + sep)))) await mkdir(value, { recursive: true, mode: 0o700 });
  const bunVersion = (await run(bun, ['--version'], { cwd: root, env: environment, timeout: 10000 })).stdout.trim();
  if (manifest.packageManager !== 'bun@' + bunVersion) throw new Error('Use the exact Bun version in packageManager');
  receipt = { kind: 'gxde-native-windows-host-preparation', ok: false, platform: process.platform, arch: process.arch,
    nodeVersion: process.versions.node, nodeAbi: process.versions.modules, nodeExecutable: process.execPath, bunVersion,
    source: root, output, manifestSha256: digest(manifestBytes), lockSha256: digest(lockBytes), steps: [] };
  async function step(name, binary, args) {
    const record = { name, binary, args, exit: null, log: join(state, name + '.log') };
    receipt.steps.push(record);
    try {
      const { stdout, stderr } = await run(binary, args, { cwd: root, env: environment, timeout: 180000, maxBuffer: 8 * 1024 * 1024, windowsHide: true });
      record.exit = 0;
      await writeFile(record.log, stdout + stderr, { mode: 0o600 });
    } catch (error) {
      record.exit = typeof error.code === 'number' ? error.code : null;
      record.signal = error.signal ?? null;
      await writeFile(record.log, (error.stdout ?? '') + (error.stderr ?? ''), { mode: 0o600 });
      throw new Error(name + ' failed; inspect its private log');
    }
  }
  const selected = ['gxde-aios-plugins', '@gxde-aios/plugin-kit', 'gxde-plugin-workspace', 'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance', 'gxde-plugin-remote-companion'];
  await step('install', bun, ['install', '--production', '--frozen-lockfile', '--backend=copyfile', ...selected.flatMap(name => ['--filter', name])]);
  await step('package', process.execPath, ['scripts/package-host.mjs', '--output', output]);
  if (digest(await readFile(join(root, 'bun.lock'))) !== receipt.lockSha256) throw new Error('The source production lock changed');
  const runtime = JSON.parse(await readFile(join(output, 'gxde-host-runtime.json'), 'utf8'));
  if (runtime.platform !== 'win32' || runtime.arch !== 'x64' || runtime.versions.node !== process.versions.node) throw new Error('Unexpected installed runtime identity');
  receipt.runtime = runtime;
  receipt.ok = true;
  await writeFile(join(state, 'result.json'), JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  process.stdout.write(JSON.stringify({ ok: true, runtime: output, receipt: join(state, 'result.json'), nodeVersion: process.versions.node, nodeAbi: process.versions.modules }) + '\n');
} catch (error) {
  process.exitCode = 1;
  if (receipt) {
    receipt.error = error.message;
    await writeFile(join(state, 'result.json'), JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  }
  process.stderr.write('prepare-windows-host: ' + error.message + '\n');
}
