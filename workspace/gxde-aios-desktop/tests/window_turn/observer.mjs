// Private F014 profile instrumentation. No prompt, cancellation, session mutation,
// approval, or process-management operation is exposed by this plugin.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { appendFileSync, chmodSync, existsSync, readFileSync, readlinkSync, realpathSync, rmSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export const name = 'f014-window-turn-observer';
export const inject = ['sessions', 'connection', 'webApp', 'credentials'];
export const sha256 = value => createHash('sha256').update(value).digest('hex');
export const plain = blocks => typeof blocks === 'string' ? blocks :
  (blocks ?? []).filter(block => block.type === 'text').map(block => block.text).join('');
export const safeTag = value => typeof value === 'string' && /^[A-Za-z0-9_./:$-]{1,180}$/.test(value) ? value : null;

// Keep identities and exact public fixture text, not system prompts, tool arguments,
// model requests, arbitrary failures, credentials, or authentication headers.
export function projectEvent(event, spec, turn = null) {
  const data = event.data;
  const row = {type: event.type, seq: event.seq, time: event.time, turn: data.turn ?? turn};
  if (data.step !== undefined) row.step = data.step;
  if (event.surfaceOp !== undefined) row.surfaceOp = event.surfaceOp;
  if (event.sourceEventSeqs !== undefined) row.sourceEventSeqs = event.sourceEventSeqs;
  if (event.type === 'user/message') {
    const text = plain(data.content);
    Object.assign(row, {messageId: data.id, source: safeTag(data.source?.kind),
      requestId: data.source?.rpcId ?? null, text: text === spec.prompt ? text : null,
      sha256: sha256(text), originalPrompt: text === spec.prompt,
      unsentDraftReceived: text.includes(spec.draft)});
  } else if (event.type === 'assistant/message' || event.type === 'assistant/attempt') {
    const text = data.message ? plain(data.message.content) : null;
    const expected = spec.prefix + spec.middle + spec.suffix;
    const chunks = (data.stream ?? []).flatMap(record => record.type === 'text-chunks' ? record.texts :
      record.chunk?.type === 'text-delta' ? [record.chunk.text] : []);
    Object.assign(row, {messageId: data.message?.id ?? null, interrupted: data.interrupted === true,
      text: text !== null && expected.startsWith(text) ? text : null,
      sha256: text === null ? null : sha256(text), exactText: text === expected,
      chunks: chunks.map(chunk => ({bytes: Buffer.byteLength(chunk), sha256: sha256(chunk)}))});
  } else if (event.type === 'turn/end') {
    Object.assign(row, {reason: safeTag(data.reason.kind), cause: safeTag(data.reason.reason?.kind),
      errorCode: safeTag(data.reason.error?.code)});
  } else if (event.type === 'tool/call' || event.type === 'tool/result') {
    Object.assign(row, {callId: data.callId ?? data.message?.toolCallId ?? null,
      name: safeTag(data.name), error: !!(data.error || data.message?.isError)});
  } else if (event.type.startsWith('approval/')) {
    Object.assign(row, {approvalId: data.id ?? null, callId: data.callId ?? null,
      outcome: safeTag(data.outcome)});
  }
  return row;
}

export async function apply(ctx) {
  const state = process.env.F014_STATE;
  assert.equal(state, '/mnt/profile/f014', 'private observer state required');
  assert.equal(realpathSync(state), state, 'observer state must not be redirected');
  assert.equal(statSync(state).mode & 0o077, 0, 'observer state must be private');
  assert.equal(process.env.HOME, '/mnt/profile/home', 'private home required');
  assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh', 'private DSH home required');
  assert.equal(process.env.DSH_AGENTS_HOME, '/mnt/profile/agents', 'private agent home required');
  assert.equal(realpathSync(process.cwd()), join(state, 'work'), 'private working directory required');
  for (const [kind, key] of [['net', 'F014_OUTER_NET'], ['mnt', 'F014_OUTER_MNT'], ['pid', 'F014_OUTER_PID']]) {
    assert.ok(process.env[key], 'outer namespace identity required');
    assert.notEqual(readlinkSync(`/proc/self/ns/${kind}`), process.env[key], 'private namespaces required');
  }
  const config = JSON.parse(readFileSync(join(state, 'observer-config.json'), 'utf8'));
  assert.equal(config.case, process.env.F014_CASE, 'case identity differs');
  const origin = new URL(config.baseURL);
  assert.equal(origin.hostname, '127.0.0.1', 'private model loopback required');
  assert.equal(origin.protocol, 'http:', 'private model protocol required');
  const logPath = join(state, 'observer.jsonl');
  const previous = existsSync(logPath) ? readFileSync(logPath, 'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) : [];
  const generation = previous.filter(row => row.kind === 'observer-mounted').length + 1;
  let order = previous.at(-1)?.order ?? 0;
  const mark = (kind, fields = {}) => appendFileSync(logPath,
    JSON.stringify({kind, order: ++order, at: Date.now(), pid: process.pid, generation, ...fields}) + '\n', {mode: 0o600});
  const proc = readFileSync('/proc/self/stat', 'utf8');
  const identity = {pid: process.pid, parentPid: process.ppid, nodeVersion: process.version,
    startTicks: proc.slice(proc.lastIndexOf(')') + 2).split(' ')[19],
    executable: realpathSync('/proc/self/exe'),
    // Never publish arbitrary arguments: these are the only supported carriers.
    argv: config.case === 'owned' ? [process.env.GXDE_DSH_NODE, process.env.GXDE_DSH_CLI,
      'web', '--no-open', '--host', '127.0.0.1', '--port', '0'] : null};
  if (config.case === 'owned') {
    const argv = readFileSync('/proc/self/cmdline', 'utf8').split('\0').filter(Boolean);
    assert.equal(identity.executable, realpathSync(process.env.GXDE_DSH_NODE), 'owned runtime is not the installed Node');
    assert.equal(realpathSync(argv[1]), realpathSync(process.env.GXDE_DSH_CLI), 'owned entry is not the installed DSH CLI');
    assert.deepEqual(argv.slice(2), identity.argv.slice(2), 'owned process is not the stock DSH web CLI');
    identity.argv = argv;
    assert.equal(realpathSync(`/proc/${process.ppid}/exe`), realpathSync(process.env.F014_DESKTOP),
      'owned CLI is not parented by the real desktop');
  }
  mark('observer-mounted', {identity});
  process.once('exit', code => mark('process-exited', {code}));

  // Configure only the fixture's own model credential in its virgin private
  // runtime. This is not a user/session mutation or a synthetic model response.
  const packages = createRequire(pathToFileURL(process.env.GXDE_DSH_CLI));
  const { credentialRef } = await import(pathToFileURL(packages.resolve('@deepseek-ai/dsh-credentials')).href);
  const secretPath = join(state, 'provider-key');
  assert.equal(statSync(secretPath).mode & 0o077, 0, 'model credential must be private');
  await ctx.credentials.set(credentialRef(config.credential), readFileSync(secretPath, 'utf8'));

  const socketPath = join(state, `observer-${process.pid}.sock`);
  const peers = new Set();
  const server = createServer(socket => {
    peers.add(socket);
    socket.once('close', () => peers.delete(socket));
    socket.on('error', error => {
      if (!['EPIPE', 'ECONNRESET'].includes(error.code)) mark('observer-error', {code: safeTag(error.code)});
    });
    socket.setTimeout(3000, () => socket.destroy());
    let command = '';
    socket.on('data', chunk => {
      command += chunk.toString('utf8');
      if (command.length > 32 || (command.includes('\n') && command !== 'login\n')) {
        socket.destroy();
        return;
      }
      if (command !== 'login\n') return;
      const advertised = new URL(ctx.webApp.getAdvertisedUrl());
      if (advertised.protocol !== 'http:' || advertised.hostname !== '127.0.0.1') {
        mark('observer-error', {code: 'NONPRIVATE_ORIGIN'});
        socket.destroy();
        return;
      }
      socket.end(JSON.stringify({pid: process.pid, generation, identity,
        launchUrl: ctx.connection.authenticatedUrl(advertised.href)}) + '\n');
    });
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(socketPath, resolve);
  });
  chmodSync(socketPath, 0o600);
  server.unref();
  ctx.effect(() => () => {
    for (const socket of peers) socket.destroy();
    server.close();
    rmSync(socketPath, {force: true});
    mark('observer-disposed');
  });

  ctx.on('connection/request', (request, response, next) => {
    const method = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname).replace(/^\/api\//, '');
    if (request.method !== 'POST' || !safeTag(method)) return next();
    const id = randomUUID();
    const reader = request.headers['x-f014-observer'] === 'setup' ? 'setup' :
      request.headers['x-f014-observer'] === 'read-only' ? 'fixture' : 'desktop';
    mark('rpc-start', {id, method, reader});
    // Observe only buffers the native bridge actually reads. A data listener
    // would put IncomingMessage into flowing mode before its async iterator
    // owns the body. This per-request wrapper returns the exact original value
    // and never reads, resumes, pauses, drains, or changes a request itself.
    const chunks = [];
    let size = 0;
    const nativeRead = request.read;
    request.read = function (length) {
      const chunk = nativeRead.call(this, length);
      if (chunk !== null) {
        size += chunk.length;
        if (size <= 262144) chunks.push(chunk);
      }
      return chunk;
    };
    request.once('end', () => {
      request.read = nativeRead;
      if (size > 262144) { mark('rpc-body', {id, error: 'OVERSIZE'}); return; }
      try {
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
        const args = body.payload?.args;
        const input = args?.request ?? args?._request;
        mark('rpc-body', {id, rpcId: safeTag(body.rpcId),
          requestId: method === 'session/prompt' ? safeTag(input?.requestId) : null,
          sessionId: safeTag(input?.sessionId ?? input?.address?.sessionId),
          methodMatches: body.method === method});
      } catch { mark('rpc-body', {id, error: 'INVALID_JSON'}); }
    });
    response.once('finish', () => mark('rpc-finished', {id, status: response.statusCode}));
    response.once('close', () => {
      request.read = nativeRead;
      mark('rpc-closed', {id, finished: response.writableFinished});
    });
    return next();
  });
  ctx.on('llm/stream', (request, next) => {
    mark('model-call', {sessionId: request.sessionId});
    return next();
  }, {global: true});
  ctx.on('llm-pi-ai/request-headers', (request, headers, next) => {
    const id = randomUUID();
    mark('prepared', {id, sessionId: request.sessionId, routeMatches:
      request.provider === config.provider && request.model === config.model && request.baseURL === config.baseURL});
    headers.set('x-f014-session', request.sessionId);
    headers.set('x-f014-preparation', id);
    return next();
  });
  ctx.on('agent/assistant-stream', ({agent, frame}) => {
    const row = {sessionId: agent.id, type: frame.type, attempt: frame.attemptId,
      revision: frame.revision, index: frame.index ?? null, turn: frame.turn ?? null, step: frame.step ?? null};
    if (frame.type === 'chunk') {
      row.chunkType = frame.chunk.type;
      if (frame.chunk.type === 'text-delta') {
        row.bytes = Buffer.byteLength(frame.chunk.text);
        row.sha256 = sha256(frame.chunk.text);
      }
    }
    if (frame.type === 'end') row.outcome = frame.outcome;
    mark('frame', row);
  }, {global: true});
  const turns = new Map();
  ctx.on('session/event', (session, event) => {
    if (event.type === 'turn/start') turns.set(session.id, event.data.turn);
    mark('event', {sessionId: session.id, event: projectEvent(event, config.spec, turns.get(session.id) ?? null)});
  }, {global: true});
}
