// F022-only private profile observer. No session writes, approvals or lifecycle actions.
// The login capability crosses an owner-only Unix socket in memory, never a log/file.
import assert from 'node:assert/strict';
import { channel } from 'node:diagnostics_channel';
import { appendFileSync, existsSync, readFileSync, readlinkSync, realpathSync, rmSync, statSync } from 'node:fs';
import { createServer } from 'node:net';
import { join } from 'node:path';

export const name = 'w4-owned-restart-observer';
export const inject = ['sessions', 'connection', 'webApp'];

export function apply(ctx) {
  const root = process.env.W4_OWNED_ROOT;
  assert.equal(root, '/tmp/g/host');
  assert.equal(realpathSync(root), root);
  assert.equal(statSync(root).mode & 0o077, 0);
  assert.ok(realpathSync(process.env.HOME).startsWith('/tmp/g/'));
  assert.equal(process.env.DSH_HOME, join(root, 'dsh'));
  for (const [kind, key] of [['net', 'W1_OUTER_NET'], ['mnt', 'W1_OUTER_MNT'], ['pid', 'W4_OUTER_PID']]) {
    assert.ok(process.env[key]);
    assert.notEqual(readlinkSync(`/proc/self/ns/${kind}`), process.env[key]);
  }
  const path = join(root, 'observations.jsonl');
  const previous = existsSync(path) ? readFileSync(path, 'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) : [];
  const generation = 1 + previous.filter(row => row.kind === 'observer-mounted').length;
  const mark = (kind, fields = {}) => appendFileSync(path, JSON.stringify({kind, pid: process.pid, generation, ...fields}) + '\n', {mode: 0o600});
  mark('observer-mounted', {parentPid: process.ppid, nodeVersion: process.version});
  // Unlike plugin disposal, this witnesses the whole real process's normal exit.
  process.once('exit', code => mark('process-exited', {code}));

  const socketPath = join(root, `observer-${process.pid}.sock`);
  const peers = new Set();
  const server = createServer(socket => {
    peers.add(socket);
    socket.once('close', () => peers.delete(socket));
    socket.on('error', error => {
      if (error.code !== 'ECONNRESET' && error.code !== 'EPIPE') throw error;
    });
    socket.setTimeout(2000, () => socket.destroy());
    let command = '';
    socket.on('data', chunk => {
      command += chunk.toString('utf8');
      if (command.length > 32 || (command.includes('\n') && command !== 'login\n')) {
        socket.destroy();
        return;
      }
      if (command !== 'login\n') return;
      const origin = new URL(ctx.webApp.getAdvertisedUrl());
      assert.equal(origin.hostname, '127.0.0.1');
      assert.equal(origin.protocol, 'http:');
      // The public authentication handshake still occurs over the stock HTTP server.
      // This socket exposes neither RPC execution nor process-management operations.
      socket.end(JSON.stringify({pid: process.pid, generation, launchUrl: ctx.connection.authenticatedUrl(origin.href)}) + '\n');
    });
  });
  server.once('error', () => { throw new Error('private observer socket failed'); });
  server.listen(socketPath);
  server.unref();
  ctx.effect(() => () => {
    for (const socket of peers) socket.destroy();
    server.close();
    rmSync(socketPath, {force: true});
    mark('observer-disposed');
  });

  const tool = channel('w1.private.public-stamp');
  const ran = sessionId => mark('tool-body', {sessionId});
  tool.subscribe(ran);
  ctx.effect(() => () => tool.unsubscribe(ran));

  const mutations = new Map([
    ['/api/session/prompt', 'prompt'], ['/api/session/cancel', 'cancel'],
    ['/api/$events/result', 'event-reply'], ['/api/userQuestions/answer', 'question-reply'],
  ]);
  const reads = new Set(['/api/session/list', '/api/session/events']);
  ctx.on('connection/request', (request, response, next) => {
    const path = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
    const method = mutations.get(path);
    if (request.method === 'POST' && method) {
      mark('rpc', {method});
      response.once('finish', () => mark('rpc-finished', {method, status: response.statusCode}));
    }
    if (request.method === 'POST' && reads.has(path)) {
      // A fixed, non-secret observer tag prevents fixture reads counting as Qt reads.
      const reader = request.headers['x-w4-observer'] === 'read-only' ? 'fixture' : 'desktop';
      response.once('finish', () => mark('read-finished', {path, reader, status: response.statusCode}));
    }
    return next();
  });
  ctx.on('llm/stream', (request, next) => {
    mark('model-call', {sessionId: request.sessionId});
    return next();
  }, {global: true});
  ctx.on('session/event', (session, event) => {
    const data = event.data;
    const tag = {sessionId: session.id, seq: event.seq, type: event.type};
    if (event.type === 'user/message' && data.source.kind === 'user') mark('event', {...tag, requestId: data.source.rpcId});
    if (event.type === 'tool/call') mark('event', {...tag, callId: data.callId, name: data.name});
    if (event.type === 'tool/result') mark('event', {
      ...tag, callId: data.message.toolCallId, error: !!(data.error || data.message.isError),
      stamp: data.message.content.some(part => part.type === 'text' && part.text === 'Public garden stamp'),
    });
    if (event.type === 'approval/asked') mark('event', {...tag, approvalId: data.id, callId: data.callId});
    if (event.type === 'approval/decided') mark('event', {...tag, approvalId: data.id, outcome: data.outcome});
    if (event.type === 'turn/end') mark('event', {...tag, turn: data.turn, reason: data.reason.kind, cause: data.reason.reason?.kind});
  }, {global: true});
}
