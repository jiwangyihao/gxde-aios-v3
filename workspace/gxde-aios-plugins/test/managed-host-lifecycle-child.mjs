#!/usr/bin/env node
// Private child of managed-host-lifecycle.mjs. No listening control socket or HTTP shutdown route.
// Only the inherited parent IPC pipe can request success-path shutdown.shutdown(0).
import childProcess from 'node:child_process';
import dns from 'node:dns';
import dgram from 'node:dgram';
import net from 'node:net';
import { writeFileSync } from 'node:fs';
import { lstat, readFile, realpath } from 'node:fs/promises';
import { syncBuiltinESMExports } from 'node:module';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { ProbeFailure, check, safeFailure, inspectRuntime, assertBundledNode, privateEnvironment,
  samePath, isWithin, nativeServiceDiagnostic, checkServiceReadback } from './managed-host-lifecycle.mjs';

// A fail-closed test boundary, not a provider or response simulator. Stock Node/HTTP still does all I/O.
// The only admitted network destination is the actual server bound by the native Host to port 0.
function privateOperations() {
  let origin;
  const listeners = new Set();
  const counts = { deniedOperations: 0, privateHttpRequests: 0 };
  function deny(kind) {
    counts.deniedOperations++;
    throw new ProbeFailure('prohibited-' + kind);
  }
  const originalFetch = globalThis.fetch;
  globalThis.fetch = function (input, init) {
    const url = new URL(input instanceof Request ? input.url : input);
    if (!origin || url.origin !== origin || url.username || url.password) return deny('fetch');
    counts.privateHttpRequests++;
    return originalFetch(input, init);
  };
  const originalConnect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0];
    const options = first !== null && typeof first === 'object' ? first : { port: first, host: args[1] };
    if (options.path || options.host !== '127.0.0.1' || !origin || `http://127.0.0.1:${options.port}` !== origin) return deny('socket');
    return Reflect.apply(originalConnect, this, args);
  };
  const originalListen = net.Server.prototype.listen;
  net.Server.prototype.listen = function (...args) {
    const options = args[0] !== null && typeof args[0] === 'object' ? args[0] : { port: args[0], host: args[1] };
    if (options.path || options.host !== '127.0.0.1' || Number(options.port) !== 0) return deny('listener');
    const result = Reflect.apply(originalListen, this, args);
    listeners.add(this);
    return result;
  };
  for (const resolver of [dns, dns.promises]) {
    const lookup = resolver.lookup;
    resolver.lookup = function (host, ...args) {
      if (host !== '127.0.0.1') return deny('dns');
      return Reflect.apply(lookup, this, [host, ...args]);
    };
    for (const key of Object.keys(resolver)) {
      if (key.startsWith('resolve') || key === 'reverse' || key === 'lookupService') resolver[key] = () => deny('dns');
    }
  }
  for (const key of ['bind', 'connect', 'send']) dgram.Socket.prototype[key] = () => deny('udp');
  for (const key of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
    childProcess[key] = () => deny('subprocess');
  }
  syncBuiltinESMExports();
  return {
    counts,
    allow(url) {
      check(url.protocol === 'http:' && url.hostname === '127.0.0.1' && Number(url.port) > 0
        && !url.username && !url.password && !url.search && !url.hash, 'private-native-origin-required');
      check([...listeners].some(server => {
        const address = server.address();
        return address && typeof address === 'object' && address.address === '127.0.0.1' && address.port === Number(url.port);
      }), 'native-loopback-listener-required');
      origin = url.origin;
    },
  };
}

const routes = { portal: '/api/gxde-portal/v1/staging', todo: '/api/gxde-todo/v1/users' };
async function authentication(ctx, origin) {
  const receipt = { unauthenticated: {}, login: null, authenticated: {} };
  for (const [name, path] of Object.entries(routes)) {
    const response = await fetch(new URL(path, origin), { redirect: 'manual', signal: AbortSignal.timeout(5000) });
    receipt.unauthenticated[name] = response.status;
    await response.body?.cancel();
    check(response.status === 401, 'native-unauthenticated-request-not-denied');
  }
  // The real native bootstrap credential and cookie never leave this process, even on failure.
  const loginUrl = new URL(ctx.get('connection').authenticatedUrl(origin.href));
  check(loginUrl.origin === origin.origin && !loginUrl.username && !loginUrl.password, 'native-login-origin-mismatch');
  const login = await fetch(loginUrl, { redirect: 'manual', signal: AbortSignal.timeout(5000) });
  receipt.login = login.status;
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';', 1)[0];
  await login.body?.cancel();
  check([302, 303].includes(login.status) && typeof cookie === 'string' && cookie.includes('='), 'native-login-cookie-required');
  return {
    receipt,
    async read(name) {
      const response = await fetch(new URL(routes[name], origin), { headers: { cookie }, redirect: 'manual', signal: AbortSignal.timeout(5000) });
      receipt.authenticated[name] = response.status;
      check(response.status === 200, 'native-authenticated-service-read-failed');
      const value = await response.json();
      check(value.ok === true && value.snapshot, 'native-service-snapshot-required');
      return value.snapshot;
    },
  };
}

function records(portal, todo) {
  // Only known, self-made business fields are receipt data. Never serialize a Context or native config.
  return {
    portal: {
      scope: { hostId: portal.scope.hostId, workspaceId: portal.scope.workspaceId, sessionId: portal.scope.sessionId },
      revision: portal.revision,
      items: portal.items.map(item => ({ id: item.id, kind: item.kind, text: item.text, name: item.name,
        mediaType: item.mediaType, pinned: item.pinned, checked: item.checked, createdAt: item.createdAt, updatedAt: item.updatedAt })),
    },
    todo: {
      owner: { namespace: todo.owner.namespace, hostId: todo.owner.hostId, workspaceId: todo.owner.workspaceId, sessionId: todo.owner.sessionId },
      orderRevision: todo.orderRevision,
      items: todo.items.map(item => ({ id: item.id, namespace: item.namespace, hostId: item.hostId,
        workspaceId: item.workspaceId, sessionId: item.sessionId, text: item.text, done: item.done,
        revision: item.revision, createdAt: item.createdAt, updatedAt: item.updatedAt })),
    },
  };
}

async function main() {
  let config, host, boundary, operation = Promise.resolve(), stopping;
  let failed = false, resultSent = false, ownerRequested = false, nativeShutdownCompleted = false;
  let naturalBeforeExit = false, exitPath, intentionalDisconnect = false, phase = 'control';
  let serviceOperation = null;

  function send(message) {
    return new Promise((accept, reject) => {
      if (!config || !process.connected) { reject(new ProbeFailure('private-owner-disconnected')); return; }
      try {
        process.send({ ...message, runId: config.runId, generation: config.generation }, error => {
          if (error) reject(new ProbeFailure('private-ipc-failed')); else accept();
        });
      } catch { reject(new ProbeFailure('private-ipc-failed')); }
    });
  }
  // Only run() failures carry its current operation; asynchronous/control failures have no inferred callee.
  function fail(error, atOperation) {
    if (failed) return;
    failed = true;
    process.exitCode = 1;
    void send({ kind: 'failure', phase, code: safeFailure(error),
      ...nativeServiceDiagnostic(phase, atOperation, error) }).catch(() => {});
  }
  function continuing() {
    serviceOperation = 'check-owner-continuation';
    check(!ownerRequested && !failed, 'owner-stopped-before-result');
  }
  function disconnect() {
    intentionalDisconnect = true;
    process.removeListener('message', command);
    if (process.connected) process.disconnect();
  }
  function stop() {
    if (stopping) return stopping;
    stopping = (async () => {
      await operation;
      phase = 'shutdown';
      if (host) {
        // Do not replace this with signal delivery, fiber disposal, process.exit(0), or store.close().
        await host.shutdown.shutdown(0);
        nativeShutdownCompleted = true;
      }
      if (boundary) check(boundary.counts.deniedOperations === 0, 'prohibited-operation-during-lifecycle');
      if (host && ownerRequested) await send({ kind: 'shutdown-complete' });
      process.exitCode = failed || !resultSent || !ownerRequested || !nativeShutdownCompleted ? 1 : 0;
      disconnect();
    })().catch(error => { fail(error); disconnect(); });
    return stopping;
  }

  async function run(input) {
    phase = 'private-input';
    check(input && /^[0-9a-f-]{36}$/.test(input.runId) && [1, 2].includes(input.generation)
      && typeof input.root === 'string' && typeof input.runtime === 'string', 'private-start-input-required');
    config = input;
    const root = resolve(config.root);
    check(samePath(await realpath(root), root) && samePath(process.cwd(), join(root, 'workspace')), 'private-working-root-required');
    const marker = JSON.parse(await readFile(join(root, '.managed-host-lifecycle-owner.json'), 'utf8'));
    check(marker.schemaVersion === 1 && marker.runId === config.runId, 'private-root-owner-mismatch');
    const rootInfo = await lstat(root);
    check(rootInfo.isDirectory() && !rootInfo.isSymbolicLink(), 'private-root-required');
    if (process.platform !== 'win32') check(rootInfo.uid === process.getuid() && (rootInfo.mode & 0o077) === 0, 'private-root-permissions-required');
    exitPath = join(root, 'receipts', `generation-${config.generation}-exit.json`);
    phase = 'runtime-identity';
    const runtime = await inspectRuntime(config.runtime);
    await assertBundledNode(runtime);
    check(isDeepStrictEqual(runtime.binding, config.binding), 'runtime-binding-changed');
    const environment = privateEnvironment(root, runtime.node);
    for (const [key, value] of Object.entries(environment)) check(process.env[key] === value, 'private-environment-mismatch');
    for (const key of ['HOME', 'USERPROFILE', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
      'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'APPDATA', 'LOCALAPPDATA', 'TMPDIR', 'TMP', 'TEMP']) {
      const path = await realpath(process.env[key]);
      const info = await lstat(process.env[key]);
      check(isWithin(root, path) && !samePath(root, path) && samePath(path, process.env[key])
        && info.isDirectory() && !info.isSymbolicLink(), 'private-environment-directory-required');
      if (process.platform !== 'win32') check(info.uid === process.getuid() && (info.mode & 0o077) === 0, 'private-directory-permissions-required');
    }
    process.umask(0o077);
    continuing();
    boundary = privateOperations();
    phase = 'native-boot';
    const { startHost } = await import(pathToFileURL(runtime.entry).href);
    check(typeof startHost === 'function', 'installed-start-host-export-required');
    host = await startHost({ args: ['--port', '0'], patchFiles: [join(root, 'launch.patch.json')] });
    continuing();
    const { ctx } = host;
    check(typeof host.shutdown?.shutdown === 'function', 'native-shutdown-controller-required');
    const profile = ctx.get('profileContext');
    check(profile?.name === 'web' && profile.startedBundles.includes('@deepseek-ai/dsh-base'), 'official-native-web-profile-required');
    check(samePath(await realpath(profile.home), environment.DSH_HOME) && isWithin(environment.DSH_HOME, await realpath(profile.dir)),
      'native-profile-outside-probe');
    const portal = ctx.get('gxdePortal'), todo = ctx.get('gxdeTodo'), workspace = ctx.get('gxdeWorkspace');
    check(portal && todo && workspace && typeof portal.hostId === 'string' && portal.hostId.length > 0
      && portal.hostId === todo.hostId && workspace.hostId === portal.hostId, 'shared-native-services-required');
    check(!ctx.get('browserUse') && !ctx.get('computerUse') && !ctx.get('dshRemote') && !ctx.get('gxdeRemoteCompanion'),
      'unrelated-capability-active');
    check(ctx.root.get('launchEnvironment')?.gxdeComputerUse?.enabled === false, 'computer-use-must-remain-disabled');
    const scope = { hostId: portal.hostId, workspaceId: null, sessionId: null };
    check(isDeepStrictEqual(todo.owner, { namespace: 'user', ...scope }), 'canonical-todo-owner-required');
    const origin = new URL(ctx.get('webApp').getAdvertisedUrl());
    boundary.allow(origin);
    phase = 'native-authentication';
    const auth = await authentication(ctx, origin);
    continuing();

    async function readServices() {
      serviceOperation = 'portal-read';
      const portalSnapshot = await portal.readSnapshot(scope);
      serviceOperation = 'todo-read';
      const todoSnapshot = await todo.readUsers();
      serviceOperation = 'portal-http-read';
      const portalReadback = await auth.read('portal');
      serviceOperation = 'check-portal-http-readback';
      checkServiceReadback(portalReadback, portalSnapshot, 'portal-http-service-mismatch');
      serviceOperation = 'todo-http-read';
      const todoReadback = await auth.read('todo');
      serviceOperation = 'check-todo-http-readback';
      checkServiceReadback(todoReadback, todoSnapshot, 'todo-http-service-mismatch');
      return { portalSnapshot, todoSnapshot };
    }
    const portalText = `Managed Host lifecycle ${config.runId}\n  Private Portal text: 持久化 café.\n`;
    const firstText = `Lifecycle ${config.runId}: complete exactly this Todo`;
    const secondText = `Lifecycle ${config.runId}: retain this Todo as pending`;
    let observed;
    if (config.generation === 1) {
      phase = 'empty-service-state';
      serviceOperation = 'check-first-generation-input';
      check(config.expected === null, 'first-generation-cannot-adopt-expectations');
      const initial = await readServices();
      serviceOperation = 'check-empty-service-state';
      check(initial.portalSnapshot.items.length === 0 && initial.portalSnapshot.revision === 0
        && initial.todoSnapshot.items.length === 0, 'initial-business-state-not-empty');
      continuing();
      phase = 'native-service-writes';
      serviceOperation = 'portal-stage';
      const staged = await portal.stage(scope, { kind: 'text', name: 'Managed Host lifecycle text', text: portalText }, initial.portalSnapshot.revision);
      serviceOperation = 'check-portal-stage-receipt';
      check(!staged.deduplicated && typeof staged.item.id === 'string' && staged.item.id.length > 0
        && staged.item.kind === 'text' && staged.item.text === portalText, 'portal-write-receipt-mismatch');
      continuing();
      serviceOperation = 'todo-add-first';
      const first = await todo.addUser(todo.owner, firstText);
      continuing();
      serviceOperation = 'todo-add-second';
      const second = await todo.addUser(todo.owner, secondText);
      serviceOperation = 'check-todo-add-receipts';
      check(typeof first.id === 'string' && first.id.length > 0 && typeof second.id === 'string' && second.id.length > 0
        && first.id !== second.id && first.done === false && second.done === false, 'todo-add-receipt-mismatch');
      serviceOperation = 'todo-read-inserted';
      const inserted = await todo.readUsers();
      serviceOperation = 'check-todo-insertion-order';
      check(isDeepStrictEqual(inserted.items.map(item => item.id), [second.id, first.id]), 'todo-insertion-order-mismatch');
      continuing();
      // Deliberately persist a non-default order, so restart cannot pass by reconstructing insertion order.
      serviceOperation = 'todo-move-first';
      await todo.moveUser(first, second.id, inserted.orderRevision);
      continuing();
      serviceOperation = 'todo-complete-first';
      const completed = await todo.updateUser(first, { done: true }, first.revision);
      serviceOperation = 'check-todo-completion-receipt';
      check(completed.id === first.id && completed.text === firstText && completed.done === true
        && completed.revision === first.revision + 1, 'target-completion-receipt-mismatch');
      observed = await readServices();
      serviceOperation = 'check-written-portal';
      check(observed.portalSnapshot.items.length === 1 && observed.portalSnapshot.items[0].id === staged.item.id
        && observed.portalSnapshot.items[0].text === portalText, 'portal-written-state-mismatch');
      serviceOperation = 'check-written-todo-order';
      check(isDeepStrictEqual(observed.todoSnapshot.items.map(item => item.id), [first.id, second.id]), 'todo-written-order-mismatch');
      serviceOperation = 'check-written-todo-completion';
      check(isDeepStrictEqual(observed.todoSnapshot.items, [completed, second]), 'completion-changed-another-todo');
      serviceOperation = 'check-written-todo-order-revision';
      check(observed.todoSnapshot.orderRevision !== inserted.orderRevision, 'todo-order-change-not-retained');
    } else {
      phase = 'native-service-reopen';
      serviceOperation = 'check-first-generation-receipts';
      check(config.expected?.portal && config.expected?.todo, 'first-generation-receipts-required');
      observed = await readServices();
      // Expected data is the first child's actual service receipts, not a seeded store or fixed identifiers.
      serviceOperation = 'check-persisted-service-records';
      check(isDeepStrictEqual(records(observed.portalSnapshot, observed.todoSnapshot), config.expected), 'persisted-service-records-mismatch');
    }
    phase = 'consumer-assertions';
    serviceOperation = 'check-consumer-portal';
    check(observed.portalSnapshot.items.length === 1 && observed.portalSnapshot.items[0].kind === 'text'
      && observed.portalSnapshot.items[0].text === portalText, 'original-portal-text-not-retained');
    serviceOperation = 'check-consumer-todo';
    check(observed.todoSnapshot.items.length === 2 && observed.todoSnapshot.items[0].text === firstText
      && observed.todoSnapshot.items[0].done === true && observed.todoSnapshot.items[1].text === secondText
      && observed.todoSnapshot.items[1].done === false, 'original-todo-order-or-completion-not-retained');
    serviceOperation = 'check-network-boundary';
    check(boundary.counts.deniedOperations === 0, 'prohibited-operation-during-lifecycle');
    continuing();
    serviceOperation = null;
    const result = {
      binding: runtime.binding, node: { platform: process.platform, arch: process.arch, version: process.versions.node,
        abi: process.versions.modules, execPath: runtime.node },
      installedEntry: runtime.entry, profile: 'web', port: Number(origin.port), authentication: auth.receipt,
      operations: { ...boundary.counts }, records: records(observed.portalSnapshot, observed.todoSnapshot),
      reopened: config.generation === 2,
    };
    await send({ kind: 'result', result });
    resultSent = true;
    phase = 'awaiting-owner-shutdown';
  }

  let started = false;
  function command(message) {
    if (!started && message?.kind === 'start') {
      started = true;
      operation = run(message).catch(error => { fail(error, serviceOperation); });
      return;
    }
    if (config && message?.kind === 'shutdown' && message.runId === config.runId && message.generation === config.generation && !ownerRequested) {
      ownerRequested = true;
      void stop();
      return;
    }
    fail(new ProbeFailure('unexpected-owner-command'));
    void stop();
  }
  process.on('message', command);
  process.on('uncaughtException', error => { fail(error); void stop(); });
  process.on('unhandledRejection', error => { fail(error); void stop(); });
  process.on('disconnect', () => {
    if (intentionalDisconnect) return;
    fail(new ProbeFailure('private-owner-disconnected'));
    void stop();
    // Parent death must never leave an unowned Host behind. This targets only this process, on failure.
    setTimeout(() => process.exit(1), 8000).unref();
  });
  process.on('beforeExit', () => { naturalBeforeExit = true; });
  process.on('exit', code => {
    const succeeded = !failed && resultSent && ownerRequested && nativeShutdownCompleted && naturalBeforeExit && code === 0;
    if (!succeeded) process.exitCode = 1;
    if (!exitPath) return;
    try {
      writeFileSync(exitPath, JSON.stringify({ schemaVersion: 1, runId: config.runId, generation: config.generation,
        pid: process.pid, code: process.exitCode ?? code, ownerRequested, nativeShutdownCompleted, naturalBeforeExit, succeeded }) + '\n',
      { flag: 'wx', mode: 0o600 });
    } catch { process.exitCode = 1; }
  });
}

if (typeof process.send !== 'function' || !process.connected) {
  process.exitCode = 2;
  process.stdout.write(JSON.stringify({ schemaVersion: 1, ok: false, failure: 'private-parent-ipc-required' }) + '\n');
} else {
  await main();
}
