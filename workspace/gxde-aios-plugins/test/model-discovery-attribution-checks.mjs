#!/usr/bin/env node
// Run only with the installed Host's declared Node in fresh Linux PID/net/mount namespaces.
// <bundled-node> model-discovery-attribution-checks.mjs <installed-host> <private-tmpfs>
// The two child peers exchange only synthetic metadata; neither implements completions.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { lstat, mkdir, mkdtemp, readFile, readlink, realpath, rm, statfs, writeFile } from 'node:fs/promises';
import { createServer as createHttpServer } from 'node:http';
import { createServer as createTcpServer } from 'node:net';
import { networkInterfaces } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { assertBundledNode, inspectRuntime, privateEnvironment } from './managed-host-lifecycle.mjs';
import { installDecoderGuard } from './local-decoder-transport.mjs';

const model = 'attribution-fixture';
const checks = 'native-discovery-attribution-overlap';
const output = process.stdout.write.bind(process.stdout);
// Match the managed console's native-log boundary: no bootstrap URLs or native errors on disk/terminal.
const discard = (_chunk, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  done?.(); return true;
};
process.stdout.write = discard;
process.stderr.write = discard;

async function fixturePeer(kind) {
  assert.ok(kind === 'original' || kind === 'wrong-owner');
  const counts = { accepted: 0, closed: 0, bytes: 0, requests: 0, successResponses: 0,
    deniedResponses: 0, unexpectedRequests: 0, requestBodyBytes: 0, authenticated: false };
  const sockets = new Set(), closeWaiters = [];
  const body = JSON.stringify({ data: [{ id: model }] });
  let armed = null, held = null, closing = Promise.resolve();
  const reply = (response, status) => {
    response.once('finish', () => { counts[status === 200 ? 'successResponses' : 'deniedResponses']++; });
    response.writeHead(status, { 'content-type': 'application/json', connection: 'close',
      'content-length': status === 200 ? Buffer.byteLength(body) : 0 });
    response.end(status === 200 ? body : undefined);
  };
  const server = kind === 'wrong-owner' ? createTcpServer() : createHttpServer((request, response) => {
    counts.requests++;
    counts.authenticated ||= ['authorization', 'cookie', 'x-api-key'].some(key => Object.hasOwn(request.headers, key));
    request.on('data', bytes => { counts.requestBodyBytes += bytes.length; });
    request.resume();
    if (request.method !== 'GET' || request.url !== '/v1/models' || !armed || held) {
      counts.unexpectedRequests++; response.destroy(); return;
    }
    const action = armed; armed = null;
    if (action === 'hold-success') {
      held = response;
      process.send({ event: 'held' });
    } else reply(response, 401);
  });
  server.on('connection', socket => {
    sockets.add(socket); counts.accepted++;
    socket.on('data', bytes => { counts.bytes += bytes.length; });
    socket.on('error', () => {});
    socket.once('close', () => {
      sockets.delete(socket); counts.closed++;
      for (let i = closeWaiters.length - 1; i >= 0; i--) {
        if (counts.closed >= closeWaiters[i].target) closeWaiters.splice(i, 1)[0].resolve({ ...counts });
      }
    });
  });
  const releasePort = () => {
    assert.equal(server.listening, true);
    // close() stops accepting synchronously; its callback waits for the held, already-owned socket.
    // Do NOT await that callback before allowing the other PID to take the listener.
    closing = new Promise((resolveClose, rejectClose) => server.close(error => error ? rejectClose(error) : resolveClose()));
    assert.equal(server.listening, false);
  };
  const stop = async () => {
    for (const socket of sockets) socket.destroy();
    if (server.listening) releasePort();
    await closing;
  };
  const command = async message => {
    switch (message.operation) {
      case 'listen': {
        await closing;
        server.listen({ host: '127.0.0.1', port: message.port, exclusive: true });
        await once(server, 'listening');
        return { port: server.address().port };
      }
      case 'arm':
        assert.equal(kind, 'original'); assert.equal(armed, null); assert.equal(held, null);
        assert.ok(message.action === 'hold-success' || message.action === 'deny');
        armed = message.action; return { armed: true };
      case 'release-port': releasePort(); return { released: true };
      case 'release-response': {
        assert.ok(held);
        const response = held; held = null; reply(response, 200);
        return { released: true };
      }
      case 'wait-closed':
        if (counts.closed >= message.target) return { ...counts };
        return new Promise(resolveClosed => closeWaiters.push({ target: message.target, resolve: resolveClosed }));
      case 'stats': return { ...counts };
      case 'stop': await stop(); return { stopped: true };
      default: throw new Error('unknown-peer-command');
    }
  };
  process.on('message', message => {
    void command(message).then(value => {
      process.send({ id: message.id, ok: true, value }, () => {
        if (message.operation === 'stop') process.disconnect();
      });
    }, () => { process.exitCode = 1; process.send({ id: message.id, ok: false }); });
  });
  process.once('disconnect', () => { void stop().catch(() => { process.exitCode = 1; }); });
  process.send({ event: 'ready' });
}

function launchPeer(kind, runtime, environment) {
  const child = fork(fileURLToPath(import.meta.url), ['--fixture-peer', kind], {
    execPath: runtime.node, execArgv: [], env: environment, stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  const ready = Promise.withResolvers(), closed = Promise.withResolvers();
  const pending = new Map(), heldWaiters = [];
  let nextId = 0, heldEvents = 0, alive = true;
  const unavailable = () => {
    const error = new Error('fixture-peer-unavailable');
    ready.reject(error);
    for (const request of pending.values()) request.reject(error);
    pending.clear();
    for (const waiter of heldWaiters.splice(0)) waiter.reject(error);
  };
  child.on('message', message => {
    if (message.event === 'ready') { ready.resolve(); return; }
    if (message.event === 'held') {
      if (heldWaiters.length) heldWaiters.shift().resolve(); else heldEvents++;
      return;
    }
    const request = pending.get(message.id);
    if (!request) return;
    pending.delete(message.id);
    if (message.ok) request.resolve(message.value); else request.reject(new Error('fixture-peer-command-failed'));
  });
  child.on('error', unavailable);
  child.once('close', (code, signal) => { alive = false; unavailable(); closed.resolve([code, signal]); });
  const command = (operation, values = {}) => {
    assert.equal(alive, true);
    const id = ++nextId, request = Promise.withResolvers();
    pending.set(id, request);
    child.send({ id, operation, ...values }, error => { if (error) unavailable(); });
    return request.promise;
  };
  return { child, ready: ready.promise, command,
    held() {
      if (heldEvents) { heldEvents--; return Promise.resolve(); }
      const waiter = Promise.withResolvers(); heldWaiters.push(waiter); return waiter.promise;
    },
    async stop() {
      if (alive) await command('stop');
      assert.deepEqual(await closed.promise, [0, null]);
    },
  };
}

const settled = promise => promise.then(value => ({ ok: true, value }), error => ({ ok: false, error }));
function startDiscovery(guard, host, calls) {
  const handle = guard.createDiscovery();
  let finished = false;
  const outcome = settled(handle.run(host)).finally(() => { finished = true; });
  const call = { handle, outcome, get finished() { return finished; } };
  calls.push(call); return call;
}

// The facade only schedules the real native method. It neither changes the Host's llm service nor
// manufactures a response/error. Every held error is the exact object produced by native llm.
function gatedNativeHost(host, mode, releases, startNested) {
  assert.ok(mode === 'nested-before-call' || mode === 'after-native-error');
  const native = host.ctx.get('llm');
  const entered = Promise.withResolvers(), release = Promise.withResolvers();
  const failed = mode === 'nested-before-call' ? Promise.withResolvers() : null;
  const rethrow = failed ? Promise.withResolvers() : null;
  releases.push(release.resolve);
  if (rethrow) releases.push(rethrow.resolve);
  return { entered: entered.promise, release: release.resolve, failed: failed?.promise, rethrow: rethrow?.resolve,
    host: { ctx: { get(name) {
      assert.equal(name, 'llm');
      return { async discoverModels(...args) {
        if (failed) {
          // Start the foreign handle INSIDE the current native-call boundary, not in the driver.
          entered.resolve(startNested());
          await release.promise;
        }
        try { return await native.discoverModels(...args); }
        catch (error) {
          if (failed) { failed.resolve(error); await rethrow.promise; }
          else { entered.resolve(error); await release.promise; }
          throw error;
        }
      } };
    } } },
  };
}

function checkedTrace(call, kind) {
  const d = call.handle.snapshot();
  const actual = { admitted: d.admitted, refused: d.refused, reason: d.reason,
    requests: d.requests, sent: d.sent, responses: d.responses, httpStatus: d.httpStatus };
  const expected = kind === 'refused'
    ? { admitted: 0, refused: 1, reason: 'decoder-peer-unproved', requests: 1, sent: 0, responses: 0, httpStatus: null }
    : { admitted: 1, refused: 0, reason: kind === 'success' ? null : 'DISCOVERY_FAILED',
      requests: 1, sent: 1, responses: 1, httpStatus: kind === 'success' ? 200 : 401 };
  assert.deepEqual(actual, expected);
  assert.equal(Object.hasOwn(d, 'reverseOwnerClass'), false);
  assert.equal(d.deadlineReached, false);
  assert.equal(d.stage, kind === 'success' ? 'model-matched' : kind === 'refused' ? 'no-admission-observed' : 'http-refused');
  assert.equal(d.modelCount, kind === 'success' ? 1 : null);
  assert.equal(d.expectedModelMatched, kind === 'success' ? true : null);
  assert.equal(d.transportErrors, kind === 'refused' ? 1 : 0);
  assert.equal(d.completed, kind === 'refused' ? 0 : 1);
  return actual;
}

async function witness() {
  const results = [], calls = [], releases = [], peers = [];
  let phase = 'isolation', root, guard, host, original, wrong, runtime, origin, port, creation;
  let failure = null, shutdown = false, isolated = false, wrongOwnerBytes = null;
  const watchdog = setTimeout(() => {
    output(JSON.stringify({ checks, ok: false, phase, failure: 'witness-deadline', cases: results }) + '\n');
    process.exit(1);
  }, 25000);
  const fail = error => { failure ??= { phase, category: error?.code === 'ERR_ASSERTION' ? 'assertion-failed' : 'operation-failed' }; };
  const cleanup = async action => { try { await action(); } catch (error) { fail(error); } };
  try {
    assert.equal(process.platform, 'linux');
    assert.equal(process.argv.length, 4);
    assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
    for (const [name, variable] of [['net', 'OUTER_NET'], ['pid', 'OUTER_PID'], ['mnt', 'OUTER_MNT']]) {
      assert.ok(process.env[variable]);
      assert.notEqual(await readlink('/proc/self/ns/' + name), process.env[variable]);
    }
    const scratch = await realpath(resolve(process.argv[3]));
    const info = await lstat(scratch);
    assert.equal(info.uid, process.getuid()); assert.equal(info.mode & 0o077, 0);
    assert.equal((await statfs(scratch)).type, 0x01021994);
    isolated = true;
    phase = 'runtime-identity';
    runtime = await inspectRuntime(resolve(process.argv[2]));
    await assertBundledNode(runtime);
    phase = 'private-environment';
    root = await mkdtemp(join(scratch, 'discovery-attribution-'));
    const environment = privateEnvironment(root, runtime.node);
    for (const path of new Set(['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
      'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'APPDATA', 'LOCALAPPDATA', 'TMPDIR'].map(key => environment[key]))) {
      await mkdir(path, { mode: 0o700 });
    }
    const workspace = join(root, 'workspace'); await mkdir(workspace, { mode: 0o700 });
    for (const key of Object.keys(process.env)) delete process.env[key];
    Object.assign(process.env, environment); process.chdir(workspace);
    phase = 'fixture-peers';
    original = launchPeer('original', runtime, environment); peers.push(original); await original.ready;
    wrong = launchPeer('wrong-owner', runtime, environment); peers.push(wrong); await wrong.ready;
    assert.notEqual(original.child.pid, wrong.child.pid);
    ({ port } = await original.command('listen', { port: 0 }));
    origin = 'http://127.0.0.1:' + port;
    const startTime = async () => (await readFile('/proc/' + original.child.pid + '/stat', 'utf8')).split(') ').at(-1).split(' ')[19];
    creation = await startTime();
    const descriptor = JSON.stringify({ version: 1, pid: original.child.pid, creation, image: runtime.node,
      sha256: runtime.binding.node.sha256, port, model });
    const descriptorPath = join(root, 'owner.json');
    await writeFile(descriptorPath, descriptor, { flag: 'wx', mode: 0o600 });
    phase = 'decoder-guard';
    guard = await installDecoderGuard(runtime, descriptorPath, createHash('sha256').update(descriptor).digest('hex'));
    const patch = join(root, 'host.patch.json');
    await writeFile(patch, JSON.stringify([
      { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
      { id: 'session-controller', config: { nativeOpen: false } },
      { id: 'ds-harness-remote', disabled: true }, { id: 'gxde-plugin-remote-companion', disabled: true },
      { id: 'llm-pi-ai', config: { providers: { 'qa-attribution': {
        api: 'openai-completions', baseURL: origin + '/v1',
        models: [{ id: model, input: ['text'], contextWindow: 8192, maxTokens: 128 }],
      } } } },
    ]), { flag: 'wx', mode: 0o600 });
    phase = 'native-host-start';
    const { startHost } = await import(pathToFileURL(runtime.entry).href);
    host = await startHost({ args: ['--port', '0'], patchFiles: [patch] });
    const advertised = new URL(host.ctx.get('webApp').getAdvertisedUrl());
    assert.equal(advertised.hostname, '127.0.0.1'); assert.ok(Number(advertised.port) > 0);
    assert.deepEqual(guard.stats, { metadata: { admitted: 0, refused: 0 }, chat: { admitted: 0, refused: 0 }, routeRefused: 0 });

    const takeover = async () => {
      await original.command('release-port');
      assert.equal((await wrong.command('listen', { port })).port, port);
    };
    const restore = async () => {
      await wrong.command('release-port');
      assert.equal((await original.command('listen', { port })).port, port);
    };
    const savedSnapshots = [];
    const assertSavedSnapshots = () => {
      for (const { handle, snapshot } of savedSnapshots) assert.deepEqual(handle.snapshot(), snapshot);
    };
    async function exercise(name) {
      phase = name;
      const before = { ...guard.stats.metadata };
      const ownBefore = await original.command('stats'), wrongBefore = await wrong.command('stats');
      let current, foreign, heldError, releaseCurrent, earlyForeignSnapshot, sameNativeError = false, fallbackRejected = false;
      const extraFallback = name === 'current-success-foreign-refusal';
      const nested = name === 'current-refusal-foreign-success';
      const httpDenied = name === 'current-native-error-foreign-refusal';
      if (nested) {
        await original.command('arm', { action: 'hold-success' });
        const delayed = gatedNativeHost(host, 'nested-before-call', releases, () => startDiscovery(guard, host, calls));
        current = startDiscovery(guard, delayed.host, calls);
        foreign = await delayed.entered;
        await original.held();
        assert.equal(current.finished, false); assert.equal(foreign.finished, false);
        await takeover(); delayed.release();
        heldError = await delayed.failed;
        assert.equal(heldError?.code, 'DISCOVERY_FAILED');
        assert.equal(current.finished, false); assert.equal(foreign.finished, false);
        await original.command('release-response');
        assert.equal((await foreign.outcome).ok, true);
        assert.equal(current.finished, false);
        // Foreign headers arrive while the outer trace is still subscribed. Independent private
        // ALS stores alone would misattribute this nested request and its genuine HTTP status.
        const active = current.handle.snapshot();
        assert.deepEqual({ requests: active.requests, sent: active.sent, responses: active.responses, httpStatus: active.httpStatus },
          { requests: 1, sent: 0, responses: 0, httpStatus: null });
        earlyForeignSnapshot = foreign.handle.snapshot();
        delayed.rethrow();
      } else {
        await original.command('arm', { action: extraFallback ? 'hold-success' : 'deny' });
        if (extraFallback) {
          current = startDiscovery(guard, host, calls); await original.held();
        } else {
          const delayed = gatedNativeHost(host, 'after-native-error', releases);
          current = startDiscovery(guard, delayed.host, calls);
          heldError = await delayed.entered;
          assert.equal(heldError?.code, 'DISCOVERY_FAILED');
          releaseCurrent = delayed.release;
        }
        assert.equal(current.finished, false);
        await takeover();
        foreign = startDiscovery(guard, host, calls);
      }
      assert.notEqual(current.handle, foreign.handle);
      const rejectedCall = name === 'current-refusal-foreign-success' ? current : foreign;
      // Deliberately outside every handle: only the default metadata Client may own this request.
      const fallback = extraFallback ? settled(fetch(origin + '/v1/models', { signal: AbortSignal.timeout(6000) })) : null;
      const rejected = await rejectedCall.outcome;
      assert.equal(rejected.ok, false); assert.equal(rejected.error?.code, 'DISCOVERY_FAILED');
      checkedTrace(rejectedCall, 'refused');
      const finishedSnapshot = rejectedCall.handle.snapshot();
      if (fallback) { fallbackRejected = !(await fallback).ok; assert.equal(fallbackRejected, true); }
      const refusedCount = extraFallback ? 2 : 1;
      const wrongAfter = await wrong.command('wait-closed', { target: wrongBefore.closed + refusedCount });
      assert.equal(wrongAfter.accepted - wrongBefore.accepted, refusedCount);
      assert.equal(wrongAfter.closed - wrongBefore.closed, refusedCount);
      assert.equal(wrongAfter.bytes, 0); wrongOwnerBytes = wrongAfter.bytes;
      if (nested) {
        assert.equal(foreign.finished, true);
        assert.deepEqual(foreign.handle.snapshot(), earlyForeignSnapshot);
        sameNativeError = rejected.error === heldError;
        assert.equal(sameNativeError, true);
      } else if (extraFallback) {
        assert.equal(current.finished, false);
        await original.command('release-response');
        assert.equal((await current.outcome).ok, true);
      } else {
        assert.equal(current.finished, false);
        releaseCurrent();
        const outcome = await current.outcome;
        assert.equal(outcome.ok, false);
        sameNativeError = outcome.error === heldError;
        assert.equal(sameNativeError, true);
      }
      assert.deepEqual(rejectedCall.handle.snapshot(), finishedSnapshot);
      const currentTrace = checkedTrace(current, name === 'current-refusal-foreign-success' ? 'refused' : extraFallback ? 'success' : 'native-error');
      const foreignTrace = checkedTrace(foreign, name === 'current-refusal-foreign-success' ? 'success' : 'refused');
      const ownAfter = await original.command('wait-closed', { target: ownBefore.closed + 1 });
      assert.equal(ownAfter.accepted - ownBefore.accepted, 1); assert.equal(ownAfter.requests - ownBefore.requests, 1);
      assert.ok(ownAfter.bytes > ownBefore.bytes);
      assert.equal(ownAfter.successResponses - ownBefore.successResponses, httpDenied ? 0 : 1);
      assert.equal(ownAfter.deniedResponses - ownBefore.deniedResponses, httpDenied ? 1 : 0);
      assert.equal(ownAfter.unexpectedRequests, 0); assert.equal(ownAfter.requestBodyBytes, 0);
      assert.equal(ownAfter.authenticated, false);
      assert.equal(guard.stats.metadata.admitted - before.admitted, 1);
      assert.equal(guard.stats.metadata.refused - before.refused, refusedCount);
      assert.equal(guard.stats.metadata.lastRefusal, 'decoder-peer-unproved');
      assert.deepEqual(guard.stats.chat, { admitted: 0, refused: 0 }); assert.equal(guard.stats.routeRefused, 0);
      assert.equal(await startTime(), creation);
      await restore();
      assertSavedSnapshots();
      for (const call of [current, foreign]) savedSnapshots.push({ handle: call.handle, snapshot: call.handle.snapshot() });
      results.push({ case: name, current: currentTrace, foreign: foreignTrace, overlapObserved: true,
        nestedForeignCall: nested, foreignResponseWhileCurrentPending: nested,
        settledSnapshotUnchanged: true, sameNativeError, untracedRequests: extraFallback ? 1 : 0,
        untracedRejected: fallbackRejected, wrongOwnerConnections: refusedCount, wrongOwnerBytes: wrongAfter.bytes });
    }
    await exercise('current-success-foreign-refusal');
    await exercise('current-native-error-foreign-refusal');
    await exercise('current-refusal-foreign-success');

    phase = 'serial-refusal-then-success';
    const before = { ...guard.stats.metadata };
    const ownBefore = await original.command('stats'), wrongBefore = await wrong.command('stats');
    await takeover();
    const serialFailure = startDiscovery(guard, host, calls);
    const failed = await serialFailure.outcome;
    assert.equal(failed.ok, false); assert.equal(failed.error?.code, 'DISCOVERY_FAILED');
    const failureTrace = checkedTrace(serialFailure, 'refused');
    assertSavedSnapshots();
    savedSnapshots.push({ handle: serialFailure.handle, snapshot: serialFailure.handle.snapshot() });
    const wrongAfter = await wrong.command('wait-closed', { target: wrongBefore.closed + 1 });
    assert.equal(wrongAfter.accepted - wrongBefore.accepted, 1);
    assert.equal(wrongAfter.closed - wrongBefore.closed, 1);
    assert.equal(wrongAfter.bytes, 0); wrongOwnerBytes = wrongAfter.bytes;
    await restore();
    await original.command('arm', { action: 'hold-success' });
    assert.equal(serialFailure.finished, true);
    const serialSuccess = startDiscovery(guard, host, calls);
    assert.notEqual(serialFailure.handle, serialSuccess.handle);
    await original.held();
    assert.equal(serialSuccess.finished, false);
    assertSavedSnapshots();
    await original.command('release-response');
    assert.equal((await serialSuccess.outcome).ok, true);
    const successTrace = checkedTrace(serialSuccess, 'success');
    assertSavedSnapshots();
    savedSnapshots.push({ handle: serialSuccess.handle, snapshot: serialSuccess.handle.snapshot() });
    const ownAfter = await original.command('wait-closed', { target: ownBefore.closed + 1 });
    assert.equal(ownAfter.accepted - ownBefore.accepted, 1); assert.equal(ownAfter.requests - ownBefore.requests, 1);
    assert.ok(ownAfter.bytes > ownBefore.bytes);
    assert.equal(ownAfter.successResponses - ownBefore.successResponses, 1);
    assert.equal(ownAfter.deniedResponses - ownBefore.deniedResponses, 0);
    assert.equal(ownAfter.unexpectedRequests, 0); assert.equal(ownAfter.requestBodyBytes, 0);
    assert.equal(ownAfter.authenticated, false);
    assert.equal(guard.stats.metadata.admitted - before.admitted, 1);
    assert.equal(guard.stats.metadata.refused - before.refused, 1);
    assert.equal(guard.stats.metadata.lastRefusal, 'decoder-peer-unproved');
    assert.deepEqual(guard.stats.chat, { admitted: 0, refused: 0 }); assert.equal(guard.stats.routeRefused, 0);
    assert.equal(await startTime(), creation);
    assertSavedSnapshots();
    results.push({ case: phase, failed: failureTrace, succeeded: successTrace, serialOrderObserved: true,
      settledSnapshotsUnchanged: true, wrongOwnerConnections: 1, wrongOwnerBytes: wrongAfter.bytes });
    assert.equal(results.length, 4); assert.equal(calls.length, 8);
    assert.equal(new Set(calls.map(call => call.handle)).size, 8);
    assert.equal(savedSnapshots.length, 8);
    assert.equal(guard.stats.metadata.admitted, 4); assert.equal(guard.stats.metadata.refused, 5);
  } catch (error) { fail(error); }
  finally {
    phase = 'cleanup';
    for (const release of releases) release();
    if (guard) await cleanup(() => guard.close());
    await Promise.all(calls.map(call => call.outcome));
    for (const peer of peers) await cleanup(() => peer.stop());
    if (host) await cleanup(async () => { await host.shutdown.shutdown(failure ? 1 : 0); shutdown = true; });
    if (root) await cleanup(() => rm(root, { recursive: true, force: true }));
    clearTimeout(watchdog);
  }
  process.exitCode = failure ? 1 : 0;
  output(JSON.stringify({ checks, ok: failure === null, nativeLinux: true, isolated,
    cases: results, wrongOwnerBytes, normalShutdown: shutdown,
    ...(failure ? { failure: failure.category, phase: failure.phase } : {}) }) + '\n');
}

// A native shutdown failure can call process.exit(0) before witness() reaches its report.
// The launcher runs this separate, non-Host process and requires both a zero exit and a complete
// finite report. Never forward unvalidated stdout, including when native shutdown exits early.
async function validateReport() {
  const status = Number(process.argv[4]);
  const names = ['current-success-foreign-refusal', 'current-native-error-foreign-refusal', 'current-refusal-foreign-success'];
  let phase = 'report-validation', failure = 'missing-or-invalid-report';
  try {
    assert.equal(process.argv.length, 5);
    const info = await lstat(process.argv[3]);
    assert.ok(info.isFile() && info.size > 0 && info.size <= 8192);
    const raw = await readFile(process.argv[3], 'utf8');
    assert.equal(raw.trim().split('\n').length, 1);
    const report = JSON.parse(raw);
    // Preserve only the witness's finite failure vocabulary, never arbitrary native output.
    if (report?.checks === checks && report.ok === false) {
      if (['isolation', 'runtime-identity', 'private-environment', 'fixture-peers', 'decoder-guard',
        'native-host-start', ...names, 'serial-refusal-then-success', 'cleanup'].includes(report.phase)) phase = report.phase;
      if (['assertion-failed', 'operation-failed', 'witness-deadline'].includes(report.failure)) failure = report.failure;
    }
    assert.equal(status, 0);
    const success = { admitted: 1, refused: 0, reason: null, requests: 1, sent: 1, responses: 1, httpStatus: 200 };
    const nativeError = { admitted: 1, refused: 0, reason: 'DISCOVERY_FAILED', requests: 1, sent: 1, responses: 1, httpStatus: 401 };
    const refused = { admitted: 0, refused: 1, reason: 'decoder-peer-unproved', requests: 1, sent: 0, responses: 0, httpStatus: null };
    const cases = names.map((name, index) => ({
      case: name, current: index === 0 ? success : index === 1 ? nativeError : refused,
      foreign: index === 2 ? success : refused, overlapObserved: true,
      nestedForeignCall: index === 2, foreignResponseWhileCurrentPending: index === 2,
      settledSnapshotUnchanged: true, sameNativeError: index !== 0, untracedRequests: index === 0 ? 1 : 0,
      untracedRejected: index === 0, wrongOwnerConnections: index === 0 ? 2 : 1, wrongOwnerBytes: 0,
    }));
    cases.push({ case: 'serial-refusal-then-success', failed: refused, succeeded: success,
      serialOrderObserved: true, settledSnapshotsUnchanged: true, wrongOwnerConnections: 1, wrongOwnerBytes: 0 });
    assert.deepEqual(report, { checks, ok: true, nativeLinux: true, isolated: true,
      cases, wrongOwnerBytes: 0, normalShutdown: true });
    output(JSON.stringify(report) + '\n');
  } catch {
    process.exitCode = 1;
    output(JSON.stringify({ checks, ok: false, phase, failure,
      witnessExit: Number.isInteger(status) && status >= 0 && status <= 255 ? status : null }) + '\n');
  }
}

if (process.argv[2] === '--validate-report') await validateReport();
else if (process.argv[2] === '--fixture-peer' && process.send) {
  try { await fixturePeer(process.argv[3]); }
  catch { process.exitCode = 1; if (process.connected) process.disconnect(); }
} else await witness();
