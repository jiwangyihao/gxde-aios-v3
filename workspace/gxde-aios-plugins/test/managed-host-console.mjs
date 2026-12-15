#!/usr/bin/env node
// Local QA console only: the installed official Host owns all service, data and authentication behavior.
// <bundled-node> managed-host-console.mjs <runtime> <owned-data-root> [--patch <official-overlay> [--decoder-owner <supervisor-descriptor> <descriptor-sha256> [--discovery-auth]]]
// --discovery-auth consumes GXDE_QA_DISCOVERY_KEY from the supervisor's private child environment for one model-list request only.
// Type stop (or close stdin) for native graceful shutdown. Read bootstrap.json privately; never print it.
import { mkdir, lstat, open, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';
import { check, samePath, isWithin, inspectRuntime, assertBundledNode, privateEnvironment, sealWindowsRoot, safeFailure, privateRootDiagnostic } from './managed-host-lifecycle.mjs';

const output = process.stdout.write.bind(process.stdout);
const [runtimeArg, rootArg, ...extra] = process.argv.slice(2);
let host, lock, root, decoderGuard, discoveryHandle, locked = false, muted = false, input;
let phase = 'console-arguments', lastCompleted = null, bootstrapOwned = false;
// Called only after the previous step returned. Skipped optional steps are never reported.
function begin(step) { lastCompleted = phase; phase = step; }
const stdout = process.stdout.write, stderr = process.stderr.write;
try {
  const authenticatedDiscovery = extra.length === 6 && extra[5] === '--discovery-auth';
  const guarded = (extra.length === 5 || authenticatedDiscovery) && extra[0] === '--patch' && extra[2] === '--decoder-owner';
  check(runtimeArg && rootArg && (extra.length === 0 || extra.length === 2 && extra[0] === '--patch' || guarded), 'usage-runtime-data-root-optional-patch-and-decoder');
  let discoveryKey = authenticatedDiscovery ? process.env.GXDE_QA_DISCOVERY_KEY : undefined;
  delete process.env.GXDE_QA_DISCOVERY_KEY; // Never pass this identity to the installed Host environment or its children.
  begin('runtime-identity');
  const runtime = await inspectRuntime(runtimeArg);
  await assertBundledNode(runtime);
  begin('root-path');
  root = resolve(rootArg);
  check(process.platform !== 'win32' || /^[A-Za-z]:\\/.test(root), 'local-drive-root-required');
  check(!isWithin(runtime.root, root) && !isWithin(root, runtime.root), 'separate-data-root-required');
  check(samePath(await realpath(dirname(root)), dirname(root)), 'canonical-root-parent-required');
  let patch = null;
  if (extra.length) {
    begin('overlay-path');
    patch = await realpath(resolve(extra[1]));
  }
  const decoderFile = guarded ? resolve(extra[3]) : null;
  begin('root-admission');
  let fresh = false;
  try { await mkdir(root, { mode: 0o700 }); fresh = true; }
  catch (error) { if (error.code !== 'EEXIST') throw error; }
  const info = await lstat(root);
  check(info.isDirectory() && !info.isSymbolicLink() && samePath(await realpath(root), root), 'private-root-required');
  if (process.platform !== 'win32') check(info.uid === process.getuid() && (info.mode & 0o077) === 0, 'private-root-permissions-required');
  const marker = join(root, '.gxde-owned-test-host.json');
  if (!fresh) check(JSON.parse(await readFile(marker, 'utf8')).kind === 'gxde-owned-test-host-v1', 'unknown-data-root-refused');
  if (process.platform === 'win32') {
    begin('windows-acl');
    await sealWindowsRoot(root, runtime.node, fresh);
  }
  if (fresh) {
    begin('owner-marker');
    await writeFile(marker, JSON.stringify({ kind: 'gxde-owned-test-host-v1' }) + '\n', { flag: 'wx', mode: 0o600 });
  }
  begin('owner-lock');
  lock = await open(join(root, '.console-owner.lock'), 'wx', 0o600);
  locked = true;
  await lock.writeFile(JSON.stringify({ pid: process.pid }) + '\n');
  begin('private-environment');
  const environment = privateEnvironment(root, runtime.node);
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'APPDATA', 'LOCALAPPDATA', 'TMPDIR']) {
    await mkdir(environment[key], { recursive: true, mode: 0o700 });
    const stat = await lstat(environment[key]);
    check(stat.isDirectory() && !stat.isSymbolicLink() && samePath(await realpath(environment[key]), environment[key]), 'private-data-directory-required');
  }
  const workspace = join(root, 'workspace');
  await mkdir(workspace, { recursive: true, mode: 0o700 });
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, environment);
  process.chdir(workspace);
  begin('console-patch');
  const local = join(root, 'console.patch.json');
  await writeFile(local, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'ds-harness-remote', disabled: true }, { id: 'gxde-plugin-remote-companion', disabled: true },
  ]), { mode: 0o600 });
  const stopped = Promise.withResolvers();
  input = createInterface({ input: process.stdin, terminal: false });
  input.on('line', line => { if (line.trim() === 'stop') stopped.resolve(); });
  input.on('close', () => stopped.resolve());
  // Native logs may contain a bootstrap URL. Keep them off terminal and off disk.
  const discard = (_chunk, encoding, callback) => { const done = typeof encoding === 'function' ? encoding : callback; done?.(); return true; };
  process.stdout.write = discard; process.stderr.write = discard; muted = true;
  if (decoderFile) {
    begin('decoder-guard');
    const { installDecoderGuard } = await import('./local-decoder-transport.mjs');
    decoderGuard = await installDecoderGuard(runtime, decoderFile, extra[4]);
  }
  begin('host-entry-import');
  const { startHost } = await import(pathToFileURL(runtime.entry).href);
  begin('host-start');
  host = await startHost({ args: ['--port', '0'], patchFiles: [local, ...(patch ? [patch] : [])] });
  begin('host-bind');
  const origin = new URL(host.ctx.get('webApp').getAdvertisedUrl());
  check(origin.hostname === '127.0.0.1' && Number(origin.port) > 0, 'private-loopback-required');
  begin('portal-service-lookup');
  check(host.ctx.get('gxdePortal'), 'formal-single-writer-services-required');
  begin('todo-service-lookup');
  check(host.ctx.get('gxdeTodo'), 'formal-single-writer-services-required');
  if (decoderGuard) {
    begin('model-discovery');
    if (authenticatedDiscovery) check(discoveryKey?.trim(), 'decoder-discovery-identity-required');
    discoveryHandle = decoderGuard.createDiscovery();
    await discoveryHandle.run(host, discoveryKey);
    discoveryKey = undefined;
  }
  begin('bootstrap-build');
  const bootstrap = join(root, 'bootstrap.json');
  const payload = JSON.stringify({ origin: origin.origin,
    authenticatedUrl: host.ctx.get('connection').authenticatedUrl(origin.href), pid: process.pid }) + '\n';
  begin('bootstrap-create');
  const handle = await open(bootstrap, 'wx', 0o600);
  bootstrapOwned = true;
  try {
    begin('bootstrap-write');
    await handle.writeFile(payload);
    begin('bootstrap-close');
  } finally { await handle.close(); }
  begin('ready-publication');
  output(JSON.stringify({ ready: true, phase, lastCompleted, pid: process.pid, origin: origin.origin, bootstrapFile: bootstrap, dataRoot: root,
    ...(decoderGuard ? { decoderOwnershipChecked: true, discovery: discoveryHandle.snapshot() } : {}),
    node: { version: process.versions.node, abi: process.versions.modules, platform: process.platform, arch: process.arch },
    stop: 'Type stop or close stdin; never taskkill for normal shutdown' }) + '\n');
  begin('owner-wait');
  await stopped.promise;
  begin('owner-shutdown');
  await host.shutdown.shutdown(0);
  host = null;
  output(JSON.stringify({ stopped: true, normalShutdown: true, dataRoot: root }) + '\n');
} catch (error) {
  process.exitCode = 1;
  const discovery = discoveryHandle?.snapshot();
  const ioCategory = privateRootDiagnostic(undefined, error).errorCategory;
  output(JSON.stringify({ ready: false, error: safeFailure(error), phase, lastCompleted, ...(discovery ? { discovery } : {}),
    ...(ioCategory !== 'unknown' ? { ioCategory } : {}) }) + '\n');
} finally {
  input?.close();
  // Any remaining Host is being cleaned up after failure. Native shutdown sets the process exit code.
  if (host) { try { await host.shutdown.shutdown(1); } catch { process.exitCode = 1; } }
  if (decoderGuard) {
    try { await decoderGuard.close(); } catch { process.exitCode = 1; }
    output(JSON.stringify({ decoderConnections: decoderGuard.stats }) + '\n');
  }
  if (locked) {
    const clean = async (step, action) => {
      try { await action(); } catch (error) {
        process.exitCode = 1;
        output(JSON.stringify({ cleanupFailure: step, ioCategory: privateRootDiagnostic(undefined, error).errorCategory }) + '\n');
      }
    };
    if (bootstrapOwned) await clean('remove-bootstrap', () => rm(join(root, 'bootstrap.json'), { force: true }));
    await clean('close-owner-lock', () => lock.close());
    await clean('remove-owner-lock', () => rm(join(root, '.console-owner.lock')));
  }
  if (muted) { process.stdout.write = stdout; process.stderr.write = stderr; }
}
