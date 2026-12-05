#!/usr/bin/env node
// Native Windows bootstrap for the compiled, lock-bound Host source input.
// Official Node ZIP supplies this node.exe and npm.cmd; Bun is an explicit, pinned input.
import { createHash } from 'node:crypto';
import { lstat, mkdir, readFile, realpath } from 'node:fs/promises';
import { delimiter, dirname, isAbsolute, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { requireWindowsPE } from './windows-runtime.mjs';
import { assertSeparatePreparationPaths, canonicalPreparationPath, fileSha256, localPreparationPath, openPreparationAttempt, runPreparationStep } from './host-preparation.mjs';
import { inspectInstalledInput } from './installed-host-input.mjs';

const source = fileURLToPath(new URL('..', import.meta.url));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
let state, attempt;
const cancellation = new AbortController();
const cancel = () => cancellation.abort();
process.on('SIGINT', cancel); process.on('SIGTERM', cancel);
try {
  if (process.platform !== 'win32' || process.arch !== 'x64') throw new Error('Native Windows x64 is required; no cross-target override is supported');
  if (process.env.NODE_OPTIONS || process.env.NODE_PATH) throw new Error('Start with an unmodified official Node, without NODE_OPTIONS or NODE_PATH');
  const { values } = parseArgs({ options: { bun: { type: 'string' }, 'state-root': { type: 'string' }, output: { type: 'string' },
    'reuse-cache-from': { type: 'string' }, 'step-timeout-ms': { type: 'string', default: '180000' },
    'node-sha256': { type: 'string' }, 'bun-sha256': { type: 'string' }, 'node-distribution': { type: 'string' },
    'installed-source': { type: 'string' }, 'install-receipt': { type: 'string' }, 'install-receipt-sha256': { type: 'string' } } });
  for (const name of ['node-sha256', 'bun-sha256']) if (!/^[a-f0-9]{64}$/.test(values[name] ?? '')) throw new Error('--' + name + ' requires the approved executable SHA-256');
  const timeoutMs = Number(values['step-timeout-ms']);
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 2147483647) throw new Error('--step-timeout-ms requires 1 through 2147483647');
  const cacheFrom = values['reuse-cache-from'] === undefined ? null : localPreparationPath(values['reuse-cache-from']);
  const recoveryNames = ['installed-source', 'install-receipt', 'install-receipt-sha256'];
  const recovery = recoveryNames.some(name => values[name] !== undefined);
  if (recovery && (cacheFrom || recoveryNames.some(name => typeof values[name] !== 'string' || !values[name]))) {
    throw new Error('Package-only recovery requires its source, receipt and receipt digest together, without cache reuse');
  }
  if (recovery) for (const name of ['installed-source', 'install-receipt']) localPreparationPath(values[name]);
  for (const name of ['bun', 'state-root', 'output']) localPreparationPath(values[name]);
  const bun = await realpath(values.bun), output = localPreparationPath(values.output);
  state = localPreparationPath(values['state-root']);
  const root = await realpath(localPreparationPath(source));
  for (const path of [bun, root]) localPreparationPath(path);
  const nodeDistribution = await canonicalPreparationPath(values['node-distribution'] ?? dirname(process.execPath));
  assertSeparatePreparationPaths({ source: root, state, output, nodeDistribution, ...(cacheFrom ? { oldState: cacheFrom } : {}) });
  const manifestBytes = await readFile(join(root, 'package.json')), manifest = JSON.parse(manifestBytes);
  const lockBytes = await readFile(join(root, 'bun.lock'));
  if (process.versions.node !== manifest.dependencies.node) throw new Error('Use the exact Node version in the production manifest');
  requireWindowsPE(process.execPath, 'x64', true);
  requireWindowsPE(bun, 'x64', true);
  const systemRoot = process.env.SystemRoot ?? process.env.SYSTEMROOT;
  if (!systemRoot || !isAbsolute(systemRoot)) throw new Error('Windows SystemRoot is required');
  const bunVersion = manifest.packageManager.replace(/^bun@/, '');
  const binding = { platform: process.platform, arch: process.arch, nodeVersion: process.versions.node,
    nodeAbi: process.versions.modules, nodeExecutable: await realpath(process.execPath), nodeSha256: await fileSha256(process.execPath, values['node-sha256']),
    bunVersion, bunExecutable: bun, bunSha256: await fileSha256(bun, values['bun-sha256']), source: root, output,
    manifestSha256: digest(manifestBytes), lockSha256: digest(lockBytes),
    preparationEntrySha256: await fileSha256(fileURLToPath(import.meta.url)),
    preparationSupportSha256: await fileSha256(fileURLToPath(new URL('./host-preparation.mjs', import.meta.url))) };
  const installed = recovery ? await inspectInstalledInput({ candidateRoot: root, installedSource: values['installed-source'],
    receiptPath: values['install-receipt'], receiptSha256: values['install-receipt-sha256'], output, state }) : null;
  attempt = await openPreparationAttempt(state, binding, cacheFrom);
  if (installed) { attempt.receipt.installedDependencyInput = installed.provenance; await attempt.save(); }
  process.stdout.write(JSON.stringify({ status: 'preparing', receipt: attempt.path, timeoutMs,
    cacheReuse: attempt.receipt.previous?.reuse ?? null }) + '\n');
  const path = name => join(state, name);
  const environment = {
    HOME: path('home'), USERPROFILE: path('home'), APPDATA: path('appdata'), LOCALAPPDATA: path('localappdata'),
    DSH_HOME: path('dsh'), DSH_AGENTS_HOME: path('agents'), XDG_CONFIG_HOME: path('config'), XDG_DATA_HOME: path('data'),
    XDG_STATE_HOME: path('state'), XDG_CACHE_HOME: path('cache'), XDG_RUNTIME_DIR: path('run'),
    TMPDIR: path('tmp'), TEMP: path('tmp'), TMP: path('tmp'),
    BUN_INSTALL_CACHE_DIR: attempt.caches?.['bun-cache'] ?? path('bun-cache'),
    npm_config_cache: attempt.caches?.['npm-cache'] ?? path('npm-cache'),
    PATH: [dirname(process.execPath), dirname(bun), join(systemRoot, 'System32')].join(delimiter),
    SystemRoot: systemRoot, WINDIR: systemRoot, ComSpec: join(systemRoot, 'System32', 'cmd.exe'),
    CI: 'true', OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: '1',
  };
  for (const value of new Set(Object.values(environment).filter(value => value.startsWith(state + sep)))) {
    await mkdir(value, { recursive: true, mode: 0o700 });
    if (!(await lstat(value)).isDirectory() || relative(await realpath(value), value)) throw new Error('Private build path is not a canonical directory');
  }
  const step = (name, binary, args, deadline = timeoutMs) => runPreparationStep(attempt, name, binary, args,
    { cwd: root, env: environment, timeoutMs: deadline, signal: cancellation.signal });
  const version = await step('bun-version', bun, ['--version'], 10000);
  if ((await readFile(version.stdout, 'utf8')).trim() !== bunVersion) throw new Error('Use the exact Bun version in packageManager');
  const selected = ['gxde-aios-plugins', '@gxde-aios/plugin-kit', 'gxde-plugin-workspace', 'gxde-plugin-portal', 'gxde-plugin-todo', 'gxde-plugin-balance', 'gxde-plugin-remote-companion'];
  if (!installed) await step('install', bun, ['install', '--production', '--frozen-lockfile', '--backend=copyfile', '--verbose', ...selected.flatMap(name => ['--filter', name])]);
  const packageArgs = ['scripts/package-host.mjs', '--output', output, '--node-distribution', nodeDistribution];
  if (installed) packageArgs.push('--installed-source', values['installed-source'], '--install-receipt', values['install-receipt'], '--install-receipt-sha256', values['install-receipt-sha256']);
  await step('package', process.execPath, packageArgs);
  if (digest(await readFile(join(root, 'bun.lock'))) !== binding.lockSha256) throw new Error('The source production lock changed');
  const runtime = JSON.parse(await readFile(join(output, 'gxde-host-runtime.json'), 'utf8'));
  if (runtime.platform !== 'win32' || runtime.arch !== 'x64' || runtime.versions.node !== process.versions.node) throw new Error('Unexpected installed runtime identity');
  const probeRoot = join(state, 'host-lifecycle');
  await step('host-lifecycle', join(output, runtime.node), [join(root, 'test', 'managed-host-lifecycle.mjs'), output, probeRoot]);
  const hostProofPath = join(probeRoot, 'receipts', 'result.json');
  const hostProof = JSON.parse(await readFile(hostProofPath, 'utf8'));
  if (hostProof.ok !== true || hostProof.generations?.length !== 2
    || hostProof.generations.some(row => row.close?.code !== 0 || row.close?.signal !== null || !row.shutdownAcknowledged)) {
    throw new Error('The installed Host did not complete its native two-generation startup/persistence check');
  }
  attempt.receipt.hostProof = { path: hostProofPath, sha256: await fileSha256(hostProofPath) };
  attempt.receipt.runtime = runtime;
  attempt.receipt.ok = true;
  attempt.receipt.status = 'prepared-and-host-verified';
  process.stdout.write(JSON.stringify({ prepared: true, hostStarted: true, runtime: output,
    receipt: attempt.path, hostProof: hostProofPath, nodeVersion: process.versions.node, nodeAbi: process.versions.modules }) + '\n');
} catch (error) {
  process.exitCode = 1;
  if (attempt) {
    attempt.receipt.error = { message: error.message, code: error.code ?? null };
    attempt.receipt.status = 'failed';
  }
  process.stderr.write('prepare-windows-host: ' + error.message + '\n');
} finally {
  process.removeListener('SIGINT', cancel); process.removeListener('SIGTERM', cancel);
  if (attempt) {
    attempt.receipt.finished = new Date().toISOString();
    await attempt.save();
  }
}
