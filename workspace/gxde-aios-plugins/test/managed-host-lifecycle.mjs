#!/usr/bin/env node
// Run with the manifest-selected bundled Node, never a PATH/system Node:
//   <bundled-node> test/managed-host-lifecycle.mjs <runtime-prefix> <new-probe-root>
// Optional: --relocate-owned-runtime-to <absent-prefix> (explicitly asserts sole ownership).
// Relocation is a same-filesystem rename after generation 1 exits; no copying or live-prefix discovery.
// Keep both QA scripts outside that runtime. The final runtime and all probe data are preserved.
// Windows requires local drive paths and Windows PowerShell 5.1 to seal the new root's ACL.
import { spawn, execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream, writeFileSync } from 'node:fs';
import { lstat, mkdir, mkdtemp, readFile, realpath, rename, stat, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

export class ProbeFailure extends Error {
  constructor(code) { super(code); this.code = code; }
}
export function check(condition, code) {
  if (!condition) throw new ProbeFailure(code);
}
export function safeFailure(error) {
  return error instanceof ProbeFailure ? error.code : 'operation-failed';
}

const rootDirectories = Object.freeze(['home', 'dsh', 'agents', 'config', 'cache', 'data', 'state', 'run',
  'appdata', 'localappdata', 'tmp', 'workspace', 'receipts']);
const rootOperations = new Set(['validate-root-path', 'resolve-parent', 'create-root', 'create-windows-bootstrap', 'seal-windows-acl',
  'stat-root', 'validate-root-type', 'resolve-root', 'validate-root-owner', 'write-owner-marker',
  ...rootDirectories.map(name => 'create-directory:' + name), 'write-launch-patch', 'complete']);
const rootErrorCategories = Object.freeze({ EEXIST: 'already-exists', ENOENT: 'missing-path',
  ENOTDIR: 'not-a-directory', EISDIR: 'is-a-directory', EACCES: 'access-denied', EPERM: 'operation-not-permitted',
  ENAMETOOLONG: 'path-too-long', EROFS: 'read-only-filesystem', ENOSPC: 'storage-full', EDQUOT: 'storage-full',
  EIO: 'io-failure', EMFILE: 'file-handle-limit', ENFILE: 'file-handle-limit', EBUSY: 'resource-busy',
  EINVAL: 'invalid-argument', ERR_INVALID_ARG_TYPE: 'invalid-argument' });
/** No message, path, stack, identity, ACL or arbitrary error code crosses this boundary. */
export function privateRootDiagnostic(operation, error) {
  const code = error && typeof error === 'object' && typeof error.code === 'string' ? error.code : '';
  return { operation: rootOperations.has(operation) ? operation : 'unknown',
    errorCategory: Object.hasOwn(rootErrorCategories, code) ? rootErrorCategories[code] : 'unknown' };
}

const nativeServicePhases = new Set(['empty-service-state', 'native-service-writes', 'native-service-reopen', 'consumer-assertions']);
const nativeServiceOperations = new Set(['check-owner-continuation', 'portal-read', 'todo-read',
  'portal-http-read', 'check-portal-http-readback', 'todo-http-read', 'check-todo-http-readback',
  'check-first-generation-input', 'check-empty-service-state', 'portal-stage', 'check-portal-stage-receipt',
  'todo-add-first', 'todo-add-second', 'check-todo-add-receipts', 'todo-read-inserted', 'check-todo-insertion-order',
  'todo-move-first', 'todo-complete-first', 'check-todo-completion-receipt', 'check-written-portal',
  'check-written-todo-order', 'check-written-todo-completion', 'check-written-todo-order-revision',
  'check-first-generation-receipts', 'check-persisted-service-records', 'check-consumer-portal',
  'check-consumer-todo', 'check-network-boundary']);
// Exact declared PortalError/TodoError codes, not arbitrary exception content or prefix matching.
const portalErrorCategories = Object.freeze({ scope: 'portal-scope', revision: 'portal-revision', limit: 'portal-limit',
  invalid: 'portal-invalid', missing: 'portal-missing', closed: 'portal-closed', busy: 'portal-busy',
  corrupt: 'portal-corrupt', unavailable: 'portal-unavailable' });
const todoErrorCategories = Object.freeze({ 'todo/stale-row': 'todo-stale-row', 'todo/stale-order': 'todo-stale-order',
  'todo/not-found': 'todo-not-found', 'todo/wrong-owner': 'todo-wrong-owner' });
const nativeErrorCategories = new Set([...Object.values(rootErrorCategories), ...Object.values(portalErrorCategories),
  ...Object.values(todoErrorCategories), 'probe-failure', 'type-error', 'syntax-error', 'range-error', 'timeout', 'aborted', 'unknown']);
function nativeServiceDetails(operation, errorCategory) {
  return { operation: nativeServiceOperations.has(operation) ? operation : 'unknown',
    errorCategory: nativeErrorCategories.has(errorCategory) ? errorCategory : 'unknown' };
}
export function nativeServiceDiagnostic(phase, operation, error) {
  if (!nativeServicePhases.has(phase)) return;
  let category = 'unknown';
  if (error instanceof ProbeFailure) category = 'probe-failure';
  else if (error && typeof error === 'object') {
    const code = typeof error.code === 'string' ? error.code : '';
    if (Object.hasOwn(rootErrorCategories, code)) category = rootErrorCategories[code];
    else if (error.name === 'PortalError' && Object.hasOwn(portalErrorCategories, code)) category = portalErrorCategories[code];
    else if (Object.hasOwn(todoErrorCategories, code)) category = todoErrorCategories[code];
    else if (error instanceof TypeError) category = 'type-error';
    else if (error instanceof SyntaxError) category = 'syntax-error';
    else if (error instanceof RangeError) category = 'range-error';
    else if (error instanceof DOMException && error.name === 'TimeoutError') category = 'timeout';
    else if (error instanceof DOMException && error.name === 'AbortError') category = 'aborted';
  }
  return nativeServiceDetails(operation, category);
}
/** Reapply the same finite vocabulary at the parent IPC boundary; never copy extra fields. */
export function generationFailure(message) {
  const phase = typeof message.phase === 'string' && /^[a-z-]{1,64}$/.test(message.phase) ? message.phase : 'child';
  const code = typeof message.code === 'string' && /^[a-z0-9-]{1,96}$/.test(message.code) ? message.code : 'child-failed';
  return { phase, code, ...(nativeServicePhases.has(phase) ? nativeServiceDetails(message.operation, message.errorCategory) : {}) };
}
export function checkServiceReadback(actual, expected, code) {
  check(isDeepStrictEqual(actual, expected), code);
}

export const samePath = (left, right) => relative(left, right) === '';
export function isWithin(root, path) {
  const tail = relative(root, path);
  return tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail);
}
function localPath(path) {
  // UNC and device paths can access a remote share even before a host is started.
  check(process.platform !== 'win32' || /^[A-Za-z]:\\/.test(path), 'local-drive-path-required');
  return path;
}
async function hashFile(path) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  return hash.digest('hex');
}
async function payloadFile(root, value) {
  check(typeof value === 'string' && value.length > 0 && !isAbsolute(value)
    && !/[\\:\x00-\x1f]/.test(value)
    && value.split('/').every(part => part && part !== '.' && part !== '..'), 'invalid-manifest-path');
  const path = await realpath(join(root, value));
  check(isWithin(root, path) && !samePath(root, path) && (await stat(path)).isFile(), 'payload-file-outside-runtime');
  return path;
}

export async function inspectRuntime(prefix) {
  const root = await realpath(localPath(resolve(prefix)));
  check((await stat(root)).isDirectory(), 'runtime-directory-required');
  const manifestPath = await payloadFile(root, 'gxde-host-runtime.json');
  const bytes = await readFile(manifestPath);
  const manifest = JSON.parse(bytes.toString('utf8'));
  check(manifest.schemaVersion === 1 && manifest.platform === process.platform && manifest.arch === process.arch,
    'native-manifest-platform-required');
  check(typeof manifest.versions?.node === 'string' && /^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/.test(manifest.versions.node),
    'manifest-node-version-required');
  check(manifest.entry?.split('/').at(-1) === 'start-host.mjs', 'installed-start-host-entry-required');
  const node = await payloadFile(root, manifest.node);
  const entry = await payloadFile(root, manifest.entry);
  check(/^\d+$/.test(process.versions.modules ?? ''), 'native-node-abi-required');
  return {
    root, node, entry,
    binding: {
      manifest: { file: 'gxde-host-runtime.json', schemaVersion: manifest.schemaVersion,
        sha256: createHash('sha256').update(bytes).digest('hex') },
      node: { file: manifest.node, platform: manifest.platform, arch: manifest.arch,
        version: manifest.versions.node, abi: process.versions.modules, sha256: await hashFile(node) },
      entry: { file: manifest.entry, sha256: await hashFile(entry) },
    },
  };
}
export async function assertBundledNode(runtime) {
  check(samePath(await realpath(process.execPath), runtime.node), 'manifest-bundled-node-required');
  check(process.versions.node === runtime.binding.node.version && process.platform === runtime.binding.node.platform
    && process.arch === runtime.binding.node.arch, 'bundled-node-identity-mismatch');
  check(!process.env.NODE_OPTIONS && !process.env.NODE_PATH && process.execArgv.length === 0,
    'unmodified-bundled-node-launch-required');
}

export function privateEnvironment(root, node, bootstrap = false) {
  const path = name => bootstrap ? root : join(root, name);
  const home = path('home');
  // Deliberate allowlist: no inherited providers, credentials, proxies, shell profiles or Node overrides.
  const environment = {
    HOME: home, USERPROFILE: home, DSH_HOME: path('dsh'), DSH_AGENTS_HOME: path('agents'),
    XDG_CONFIG_HOME: path('config'), XDG_CACHE_HOME: path('cache'), XDG_DATA_HOME: path('data'),
    XDG_STATE_HOME: path('state'), XDG_RUNTIME_DIR: path('run'),
    APPDATA: path('appdata'), LOCALAPPDATA: path('localappdata'),
    TMPDIR: path('tmp'), TMP: path('tmp'), TEMP: path('tmp'),
    PATH: dirname(node), USER: 'gxde-lifecycle', USERNAME: 'gxde-lifecycle',
    LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', TZ: 'UTC', NO_COLOR: '1',
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', CHOKIDAR_USEPOLLING: 'true',
  };
  if (process.platform === 'win32') {
    const windows = localPath(resolve(process.env.SystemRoot ?? process.env.SYSTEMROOT ?? ''));
    check(isAbsolute(process.env.SystemRoot ?? process.env.SYSTEMROOT ?? ''), 'windows-system-root-required');
    Object.assign(environment, { SystemRoot: windows, WINDIR: windows, SystemDrive: windows.slice(0, 2),
      ComSpec: join(windows, 'System32', 'cmd.exe'), HOMEDRIVE: home.slice(0, 2), HOMEPATH: home.slice(2) });
  }
  return environment;
}

// A derived USERPROFILE/AppData must not collide with independently-created runtime data.
// Console reopens also get a new profile: never adopt or delete a previous bootstrap directory.
export async function createWindowsBootstrap(root, node, onStep) {
  onStep?.('create-windows-bootstrap');
  const cwd = await mkdtemp(join(root, '.acl-bootstrap-'));
  return { cwd, env: { ...privateEnvironment(cwd, node, true), GXDE_LIFECYCLE_PRIVATE_ROOT: root } };
}

export async function sealWindowsRoot(root, node, fresh, onStep) {
  const { cwd, env } = await createWindowsBootstrap(root, node, onStep);
  onStep?.('seal-windows-acl');
  // A directory owner may write its DACL without WRITE_OWNER. Never take ownership,
  // and only set permissions on a directory this caller has just created exclusively.
  const command = `
$ErrorActionPreference = 'Stop'
$path = $env:GXDE_LIFECYCLE_PRIVATE_ROOT
$cwd = [Environment]::CurrentDirectory
$attributes = [System.IO.File]::GetAttributes($path)
if ([System.IO.Path]::GetFullPath($path) -cne $path -or [System.IO.Path]::GetDirectoryName($cwd) -cne $path -or
    -not ($attributes -band [System.IO.FileAttributes]::Directory) -or ($attributes -band [System.IO.FileAttributes]::ReparsePoint)) { throw 'private-root-refused' }
$sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$sidType = [System.Security.Principal.SecurityIdentifier]
$actual = [System.IO.Directory]::GetAccessControl($path)
if ($actual.GetOwner($sidType).Value -ne $sid.Value) { throw 'private-root-refused' }
$inherit = [System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit
if (${fresh === true ? '$true' : '$false'}) {
  $entries = [System.IO.Directory]::GetFileSystemEntries($path)
  if ($entries.Length -ne 1 -or $entries[0] -cne $cwd) { throw 'private-root-refused' }
  $acl = New-Object System.Security.AccessControl.DirectorySecurity
  $acl.SetAccessRuleProtection($true, $false)
  $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($sid, 'FullControl', $inherit, 'None', 'Allow')
  $acl.AddAccessRule($rule)
  [System.IO.Directory]::SetAccessControl($path, $acl)
  $actual = [System.IO.Directory]::GetAccessControl($path)
}
$rules = @($actual.GetAccessRules($true, $true, $sidType))
if (-not $actual.AreAccessRulesProtected -or $actual.GetOwner($sidType).Value -ne $sid.Value -or
    $rules.Count -ne 1 -or $rules[0].IsInherited -or $rules[0].IdentityReference.Value -ne $sid.Value -or
    $rules[0].AccessControlType -ne 'Allow' -or $rules[0].FileSystemRights -ne 'FullControl' -or
    $rules[0].InheritanceFlags -ne $inherit -or $rules[0].PropagationFlags -ne 'None') { throw 'private-root-refused' }
[System.Console]::WriteLine('private-root-v1')
`;
  await new Promise((accept, reject) => {
    execFile(join(env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
      ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', command],
      { cwd, env, windowsHide: true, timeout: 10000, maxBuffer: 4096 }, (error, stdout) => {
        if (error || stdout.trim() !== 'private-root-v1') reject(new ProbeFailure('private-windows-acl-failed'));
        else accept();
      });
  });
}

export async function reserveRoot(input, runtime, runId, onStep) {
  onStep?.('validate-root-path');
  const root = localPath(resolve(input));
  check(root !== dirname(root) && !isWithin(runtime.root, root) && !isWithin(root, runtime.root), 'separate-probe-root-required');
  onStep?.('resolve-parent');
  check(samePath(await realpath(dirname(root)), dirname(root)), 'canonical-probe-parent-required');
  // EEXIST is a refusal, including empty roots: never adopt, erase, or "resume" unknown input data.
  onStep?.('create-root');
  try { await mkdir(root, { mode: 0o700 }); }
  catch (error) {
    if (error.code === 'EEXIST') throw new ProbeFailure('probe-root-must-not-exist');
    throw error;
  }
  onStep?.('stat-root');
  const info = await lstat(root);
  onStep?.('validate-root-type');
  check(info.isDirectory() && !info.isSymbolicLink(), 'private-root-required');
  onStep?.('resolve-root');
  check(samePath(await realpath(root), root), 'private-root-required');
  if (process.platform === 'win32') {
    await sealWindowsRoot(root, runtime.node, true, onStep);
  } else {
    onStep?.('validate-root-owner');
    check(info.uid === process.getuid() && (info.mode & 0o077) === 0, 'private-root-permissions-required');
  }
  onStep?.('write-owner-marker');
  await writeFile(join(root, '.managed-host-lifecycle-owner.json'), JSON.stringify({ schemaVersion: 1, runId }), { flag: 'wx', mode: 0o600 });
  for (const name of rootDirectories) {
    onStep?.('create-directory:' + name);
    await mkdir(join(root, name), { mode: 0o700 });
  }
  // Ordinary native launch patches only; neither business service nor authentication is replaced.
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai', 'deepseek-account',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'workspace-changes', 'tool-working-directory',
    'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis',
    'plugin-package-inventory-deepseek', 'ds-harness-remote', 'gxde-plugin-remote-companion'];
  onStep?.('write-launch-patch');
  await writeFile(join(root, 'launch.patch.json'), JSON.stringify([
    ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { flag: 'wx', mode: 0o600 });
  onStep?.('complete');
  return { root };
}

function deadline(promise, ms, code, signal) {
  return new Promise((accept, reject) => {
    const settle = (callback, value) => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
      callback(value);
    };
    const abort = () => settle(reject, new ProbeFailure('owner-interrupted'));
    const timer = setTimeout(() => settle(reject, new ProbeFailure(code)), ms);
    signal?.addEventListener('abort', abort, { once: true });
    promise.then(value => settle(accept, value), error => settle(reject, error));
    if (signal?.aborted) abort();
  });
}
function send(child, message) {
  return new Promise((accept, reject) => {
    if (!child.connected) { reject(new ProbeFailure('private-ipc-closed')); return; }
    try { child.send(message, error => error ? reject(new ProbeFailure('private-ipc-failed')) : accept()); }
    catch { reject(new ProbeFailure('private-ipc-failed')); }
  });
}

async function runGeneration(runtime, sandbox, runId, generation, expected, report, timeoutMs, signal) {
  check(!signal.aborted, 'owner-interrupted');
  const ready = Promise.withResolvers(), closed = Promise.withResolvers();
  // A failed spawn can reject readiness before the initial IPC write finishes.
  void ready.promise.catch(() => {});
  const child = spawn(runtime.node, [fileURLToPath(new URL('./managed-host-lifecycle-child.mjs', import.meta.url))], {
    cwd: join(sandbox.root, 'workspace'), env: privateEnvironment(sandbox.root, runtime.node), windowsHide: true,
    // Native stdout/stderr go directly to the OS null device; never parse or retain a startup URL.
    stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  const receipt = { generation, runtimeRoot: runtime.root, pid: child.pid ?? null, nativeOutput: 'discarded',
    result: null, shutdownRequested: false, shutdownAcknowledged: false, forcedKill: false, close: null, exit: null, failure: null };
  report.generations.push(receipt);
  let resultSeen = false;
  function refuse(code) {
    receipt.failure ??= { phase: 'private-ipc', code };
    ready.reject(new ProbeFailure(code));
  }
  child.on('error', () => refuse('child-process-error'));
  child.on('message', message => {
    if (!message || message.runId !== runId || message.generation !== generation) {
      refuse('unexpected-private-ipc-message'); return;
    }
    if (message.kind === 'result' && !resultSeen) {
      resultSeen = true; receipt.result = message.result; ready.resolve(message.result);
    } else if (message.kind === 'shutdown-complete' && receipt.shutdownRequested && !receipt.shutdownAcknowledged) {
      receipt.shutdownAcknowledged = true;
    } else if (message.kind === 'failure') {
      // Only controlled error codes cross the channel, never exception messages or stacks.
      receipt.failure = generationFailure(message);
      ready.reject(new ProbeFailure('child-' + receipt.failure.code));
    } else refuse('unexpected-private-ipc-message');
  });
  child.once('close', (code, signal) => {
    receipt.close = { code, signal };
    closed.resolve(receipt.close);
    ready.reject(new ProbeFailure('child-exited-before-result'));
  });
  let failure;
  try {
    await send(child, { kind: 'start', runId, generation, root: sandbox.root, runtime: runtime.root,
      binding: runtime.binding, expected });
    await deadline(ready.promise, timeoutMs, 'generation-timeout', signal);
  } catch (error) { failure = error; }
  finally {
    if (child.connected) {
      receipt.shutdownRequested = true;
      try { await send(child, { kind: 'shutdown', runId, generation }); }
      catch (error) { failure ??= error; }
    }
    try { await deadline(closed.promise, 10000, 'native-shutdown-timeout'); }
    catch (error) {
      failure ??= error;
      receipt.forcedKill = true;
      // This exact ChildProcess is the only kill target. No PID files, process groups or name searches.
      child.kill('SIGKILL');
      try { await deadline(closed.promise, 3000, 'owned-child-kill-timeout'); }
      catch (killError) { failure = killError; }
    }
    try {
      const exit = JSON.parse(await readFile(join(sandbox.root, 'receipts', `generation-${generation}-exit.json`), 'utf8'));
      check(exit.runId === runId && exit.generation === generation && exit.pid === receipt.pid, 'exit-receipt-identity-mismatch');
      receipt.exit = { code: exit.code, ownerRequested: exit.ownerRequested === true,
        nativeShutdownCompleted: exit.nativeShutdownCompleted === true, naturalBeforeExit: exit.naturalBeforeExit === true,
        succeeded: exit.succeeded === true };
    } catch { failure ??= new ProbeFailure('native-exit-receipt-missing'); }
    if (receipt.failure) failure ??= new ProbeFailure('child-failed');
    const normal = receipt.close?.code === 0 && receipt.close?.signal === null && !receipt.forcedKill
      && receipt.shutdownAcknowledged && receipt.exit?.code === 0 && receipt.exit.ownerRequested
      && receipt.exit.nativeShutdownCompleted && receipt.exit.naturalBeforeExit && receipt.exit.succeeded;
    if (!normal) failure ??= new ProbeFailure('normal-native-exit-required');
    await writeFile(join(sandbox.root, 'receipts', `generation-${generation}.json`), JSON.stringify(receipt, null, 2) + '\n',
      { flag: 'wx', mode: 0o600 });
  }
  if (failure) throw failure;
  return receipt.result;
}

function options(argv) {
  check(argv.length >= 2, 'usage-runtime-prefix-and-new-probe-root-required');
  const result = { runtime: argv[0], root: argv[1], timeoutMs: 30000, relocate: null };
  for (let index = 2; index < argv.length; index += 2) {
    const key = argv[index], value = argv[index + 1];
    check(typeof value === 'string' && value.length > 0, 'option-value-required');
    if (key === '--relocate-owned-runtime-to' && result.relocate === null) result.relocate = value;
    else if (key === '--timeout-ms') {
      check(/^\d+$/.test(value) && Number(value) >= 1000 && Number(value) <= 120000, 'invalid-generation-timeout');
      result.timeoutMs = Number(value);
    } else throw new ProbeFailure('unknown-or-duplicate-option');
  }
  return result;
}

async function main() {
  const report = { schemaVersion: 1, kind: 'gxde-managed-host-lifecycle', runId: randomUUID(), ok: false,
    probeRoot: null, runtime: null, harness: null, generations: [], relocation: null, failure: null };
  const abort = new AbortController();
  const interrupt = () => abort.abort();
  process.on('SIGINT', interrupt); process.on('SIGTERM', interrupt);
  let sandbox, phase = 'arguments', rootOperation = 'unknown';
  try {
    const args = options(process.argv.slice(2));
    process.umask(0o077);
    phase = 'runtime-identity';
    let runtime = await inspectRuntime(args.runtime);
    await assertBundledNode(runtime);
    report.runtime = runtime.binding;
    report.harness = { driverSha256: await hashFile(fileURLToPath(import.meta.url)),
      childSha256: await hashFile(fileURLToPath(new URL('./managed-host-lifecycle-child.mjs', import.meta.url))) };
    let relocation;
    if (args.relocate !== null) {
      phase = 'relocation-admission';
      relocation = localPath(resolve(args.relocate));
      check(!isWithin(runtime.root, relocation) && !isWithin(relocation, runtime.root)
        && !isWithin(runtime.root, fileURLToPath(import.meta.url)), 'separate-owned-relocation-required');
      check(samePath(await realpath(dirname(relocation)), dirname(relocation)), 'canonical-relocation-parent-required');
      try { await lstat(relocation); throw new ProbeFailure('relocation-destination-must-not-exist'); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
      check(samePath(localPath(resolve(args.runtime)), runtime.root), 'canonical-owned-runtime-required');
      const probe = localPath(resolve(args.root));
      check(!isWithin(probe, relocation) && !isWithin(relocation, probe), 'relocation-outside-probe-required');
      report.relocation = { from: runtime.root, to: relocation, method: 'rename', moved: false };
    }
    phase = 'private-root';
    sandbox = await reserveRoot(args.root, runtime, report.runId, operation => { rootOperation = operation; });
    report.probeRoot = sandbox.root;
    process.once('exit', code => {
      try { writeFileSync(join(sandbox.root, 'receipts', 'driver-exit.json'), JSON.stringify({ schemaVersion: 1,
        runId: report.runId, code, ok: report.ok, completedGenerations: report.generations.filter(row => row.exit?.succeeded).length }) + '\n',
      { flag: 'wx', mode: 0o600 }); } catch { process.exitCode = 1; }
    });
    phase = 'generation-one';
    const first = await runGeneration(runtime, sandbox, report.runId, 1, null, report, args.timeoutMs, abort.signal);
    if (relocation) {
      phase = 'owned-runtime-relocation';
      check(!abort.signal.aborted, 'owner-interrupted');
      // Refuse EXDEV/locked executables; never copy a large package or substitute another runtime.
      await rename(runtime.root, relocation);
      report.relocation.moved = true;
      runtime = { ...runtime, root: relocation, node: await payloadFile(relocation, runtime.binding.node.file),
        entry: await payloadFile(relocation, runtime.binding.entry.file) };
    }
    phase = 'generation-two';
    await runGeneration(runtime, sandbox, report.runId, 2, first.records, report, args.timeoutMs, abort.signal);
    check(!abort.signal.aborted, 'owner-interrupted');
    report.ok = true;
  } catch (error) {
    report.failure = { phase, code: safeFailure(error),
      ...(phase === 'private-root' ? privateRootDiagnostic(rootOperation, error) : {}) };
  }
  finally {
    process.removeListener('SIGINT', interrupt); process.removeListener('SIGTERM', interrupt);
  }
  if (sandbox) {
    try { await writeFile(join(sandbox.root, 'receipts', 'result.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx', mode: 0o600 }); }
    catch { report.ok = false; report.failure = { phase: 'result-receipt', code: 'receipt-write-failed' }; }
  }
  process.exitCode = report.ok ? 0 : 1;
  process.stdout.write(JSON.stringify(report) + '\n');
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  await main();
}
