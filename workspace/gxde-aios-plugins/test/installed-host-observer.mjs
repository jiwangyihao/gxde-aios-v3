// Passive fixture plugin loaded by the real installed CLI through its ordinary home overlay.
// No host start/stop, browser registration, tool replacement, ask gate or approval answerer.
import assert from 'node:assert/strict';
import { appendFileSync, chmodSync, existsSync, readFileSync, readlinkSync, realpathSync, rmSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export const name = 'gxde-installed-lifecycle-observer';
export const inject = ['connection', 'webApp', 'webServer', 'credentials', 'sessions', 'sessionController',
  'tools', 'agents', 'gxdePortal', 'gxdeTodo'];

export async function apply(ctx) {
  const root = realpathSync(process.env.GXDE_INSTALLED_WITNESS_ROOT);
  const runtime = realpathSync(process.env.GXDE_INSTALLED_RUNTIME);
  assert.equal(process.version, 'v24.12.0');
  assert.equal(process.env.HOME, process.env.M9_TEST_HOME);
  assert.equal(statSync(root).mode & 0o077, 0);
  const manifest = JSON.parse(readFileSync(join(runtime, 'gxde-host-runtime.json'), 'utf8'));
  assert.equal(realpathSync(process.execPath), realpathSync(resolve(runtime, manifest.node)));
  assert.equal(realpathSync(process.argv[1]), realpathSync(resolve(runtime, manifest.entry)));
  for (const kind of ['net', 'mnt', 'pid']) {
    assert.notEqual(readlinkSync('/proc/self/ns/' + kind), process.env['GXDE_INSTALLED_OUTER_' + kind.toUpperCase()]);
  }
  const fixture = JSON.parse(readFileSync(join(root, 'receiver.json'), 'utf8'));
  const requireInstalled = createRequire(join(runtime, 'package.json'));
  const { credentialRef } = await import(pathToFileURL(requireInstalled.resolve('@deepseek-ai/dsh-credentials')).href);
  await ctx.credentials.set(credentialRef(fixture.tokenRef), fixture.secret);
  const journal = join(root, 'host-events.jsonl');
  const previous = existsSync(journal) ? readFileSync(journal, 'utf8').split('\n').filter(Boolean).map(JSON.parse) : [];
  const generation = previous.filter(row => row.kind === 'mounted').length + 1;
  const mark = (kind, data = {}) => appendFileSync(journal, JSON.stringify({kind, pid: process.pid, generation,
    at: Date.now(), ...data}) + '\n', {mode: 0o600});
  const counters = {modelCalls: 0, toolAttempts: 0, approvalRequests: 0};
  mark('mounted', {parentPid: process.ppid, node: process.execPath, entry: process.argv[1], nodeVersion: process.version,
    browserFlag: process.argv.includes('--browser-use')});
  process.once('exit', code => mark('process-exit', {code}));

  const socketPath = join(process.env.XDG_RUNTIME_DIR, 'gxde-installed-' + process.pid + '.sock');
  const peers = new Set();
  const server = createServer(socket => {
    peers.add(socket);
    socket.once('close', () => peers.delete(socket));
    socket.on('error', error => { if (!['ECONNRESET', 'EPIPE'].includes(error.code)) throw error; });
    socket.setTimeout(3000, () => socket.destroy());
    let command = '';
    socket.on('data', chunk => {
      command += chunk.toString('utf8');
      if (command.length > 16) { socket.destroy(); return; }
      if (!command.includes('\n')) return;
      if (!['login\n', 'state\n'].includes(command)) { socket.destroy(); return; }
      const origin = new URL(ctx.webApp.getAdvertisedUrl());
      assert.equal(origin.protocol, 'http:');
      assert.equal(origin.hostname, '127.0.0.1');
      const state = {pid: process.pid, generation, port: Number(origin.port), counters,
        provider: ctx.get('browserUse')?.providerName ?? null,
        nativeBundles: ctx.get('profileContext').startedBundles,
        services: {portal: !!ctx.get('gxdePortal'), todo: !!ctx.get('gxdeTodo')}};
      if (command === 'login\n') state.launchUrl = ctx.connection.authenticatedUrl(origin.href);
      socket.end(JSON.stringify(state) + '\n');
    });
  });
  server.once('error', () => { throw new Error('Installed witness socket failed'); });
  await new Promise(resolve => server.listen(socketPath, resolve));
  chmodSync(socketPath, 0o600);
  server.unref();
  mark('observer-ready', {socketPath});
  ctx.effect(() => async () => {
    for (const peer of peers) peer.destroy();
    await new Promise(resolve => server.close(resolve));
    rmSync(socketPath, {force: true});
    mark('disposed');
  });
  ctx.on('llm/stream', (request, next) => {
    counters.modelCalls++;
    mark('model-call', {sessionId: request.sessionId});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/execute', (execution, next) => {
    counters.toolAttempts++;
    mark('tool-attempt', {sessionId: execution.agent.session.id, callId: execution.callId});
    return next();
  }, {global: true, prepend: true});
  ctx.on('approval/request', (request, next) => {
    counters.approvalRequests++;
    mark('approval-request', {callId: request.callId});
    return next();
  }, {global: true, prepend: true});
  ctx.on('session/event', (session, event) => {
    const data = event.data;
    if (event.type === 'tool/call') mark('tool-call', {sessionId: session.id, seq: event.seq,
      callId: data.callId, name: data.name});
    if (event.type === 'tool/result') mark('tool-result', {sessionId: session.id, seq: event.seq,
      callId: data.message.toolCallId, isError: data.message.isError === true});
    if (event.type === 'turn/end') mark('turn-end', {sessionId: session.id, seq: event.seq, reason: data.reason.kind});
  }, {global: true});
}
