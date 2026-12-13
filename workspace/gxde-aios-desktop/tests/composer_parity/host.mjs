// Composer-specific controller; the distribution startHost and F014 passive observer
// remain the actual Host/auth/dispatch/history implementations. Only Qt submits/cancels.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { brotliDecompressSync, gunzipSync, inflateSync } from 'node:zlib';
import { plain, projectEvent, safeTag, sha256 } from '../window_turn/observer.mjs';

const output = process.stdout.write.bind(process.stdout);
const emit = value => output(JSON.stringify(value) + '\n');
for (const stream of [process.stdout, process.stderr]) stream.write = (_chunk, enc, cb) => {
  (typeof enc === 'function' ? enc : cb)?.(); return true;
};
const state = '/mnt/profile/f014', runtime = '/mnt/runtime';
const provider = 'composer-private-loopback', model = 'composer-text-only';
const credential = 'COMPOSER_PRIVATE_MODEL', secret = randomUUID();
const spec = {prompt: 'Composer default Enter.', draft: 'Composer newer unsent draft.',
  prefix: 'Composer local reply ', middle: '', suffix: ''};
const modelCalls = [], pending = new Map(), receipts = [], problems = [];
const replyHolds = [], replySource = 'installed-startHost-native-http-dispatch-reply';
let promptHold = null;
let host, server, origin, cookie, identity, manifest, phase = 'isolation';
const crossing = process.env.F010_CROSS_SESSION === '1';
const cold = crossing && process.argv[2] === '--cold';
let monitor;

function chunk(response, call, delta, finish_reason = null) {
  response.write('data: ' + JSON.stringify({id: call.id, object: 'chat.completion.chunk',
    created: 1700000000, model, choices: [{index: 0, delta, finish_reason}]}) + '\n\n');
}
async function startProvider() {
  server = createServer(async (request, response) => {
    try {
      assert.ok(!cold, 'Cold read dispatched a model request');
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      assert.equal(request.method, 'POST'); assert.equal(request.url, '/v1/chat/completions');
      assert.equal(request.headers.authorization, `Bearer ${secret}`);
      let bytes = 0; const chunks = [];
      for await (const part of request) {
        bytes += part.length; assert.ok(bytes < 262144); chunks.push(part);
      }
      const body = JSON.parse(Buffer.concat(chunks));
      assert.equal(body.model, model); assert.equal(body.stream, true); assert.equal(body.tools?.length ?? 0, 0);
      const users = body.messages.filter(message => message.role === 'user').map(message => plain(message.content));
      const call = {id: randomUUID(), ordinal: modelCalls.length + 1,
        sessionId: safeTag(request.headers['x-f014-session']),
        preparationId: safeTag(request.headers['x-f014-preparation']),
        userTextHashes: users.map(sha256),
        imageBlocks: body.messages.flatMap(message => Array.isArray(message.content) ? message.content : [])
          .filter(block => block.type === 'image_url').length,
        startedAt: Date.now(), finished: false, closed: false, aborted: false};
      assert.ok(call.sessionId && call.preparationId && modelCalls.length < 12);
      modelCalls.push(call);
      const timer = setTimeout(() => { problems.push('PROVIDER_HOLD_DEADLINE'); response.destroy(); }, 60000);
      response.once('finish', () => { call.finished = true; });
      response.once('close', () => {
        clearTimeout(timer); pending.delete(call.id);
        call.closed = true; call.aborted = !response.writableFinished; call.closedAt = Date.now();
      });
      pending.set(call.id, {response, call, timer});
      response.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-store'});
      chunk(response, call, {role: 'assistant', content: `Composer local reply ${call.ordinal}.`});
    } catch (error) {
      problems.push('PROVIDER_' + (safeTag(error.code) ?? safeTag(error.name)));
      if (!response.headersSent) response.writeHead(400);
      response.end();
    }
  });
  const port = cold ? Number(new URL(JSON.parse(await readFile(join(state, 'observer-config.json'))).baseURL).port) : 0;
  server.listen(port, '127.0.0.1'); await once(server, 'listening');
}

async function configure() {
  assert.equal(process.env.HOME, '/mnt/profile/home');
  assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh');
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  assert.equal(process.version, 'v24.12.0');
  const work = join(state, 'work');
  if (!cold) await mkdir(work, {mode: 0o700});
  process.chdir(work);
  if (cold) return join(state, 'composer.patch.json');
  const baseURL = `http://127.0.0.1:${server.address().port}/v1`;
  await writeFile(join(state, 'provider-key'), secret, {flag: 'wx', mode: 0o600});
  await writeFile(join(state, 'observer-config.json'), JSON.stringify({case: 'exit', provider,
    model, credential, baseURL, spec}), {flag: 'wx', mode: 0o600});
  const disabled = ['hmr', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
    'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
    'preset-minimal', 'preset-ptc', 'preset-cordis', 'session-title-llm'];
  const patch = [{insert: [{id: 'f014-window-turn-observer',
    name: fileURLToPath(new URL('../window_turn/observer.mjs', import.meta.url))}]},
    ...disabled.map(id => ({id, disabled: true})),
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    {id: 'sandbox-policy', config: {mode: 'read-only', workspaceRoot: work}},
    {id: 'agent-default-model', config: {provider, model}},
    {id: 'preset-standard', config: {id: 'standard', name: 'Composer private text without tools', plugins: [
      {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {
        prefix: 'Use the supplied public text.', complete: true, includeRuntimeContext: false}},
    ]}},
    {id: 'llm-pi-ai', config: {providers: {[provider]: {api: 'openai-completions', baseURL,
      apiKeyEnv: credential, models: [{id: model, input: ['text']}], timeoutMs: 65000,
      retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
  ];
  const file = join(state, 'composer.patch.json');
  await writeFile(file, JSON.stringify(patch), {flag: 'wx', mode: 0o600});
  return file;
}

// Observe genuine dispatch replies, including native denials. An explicitly armed
// hold buffers only the next prompt's HTTP bytes; dispatch, policy, and result stay native.
function observeReplies(request, response) {
  const method = new URL(request.url, origin).pathname.slice('/api/'.length);
  if (request.method !== 'POST' || !['session/create', 'session/prompt', 'session/cancel'].includes(method)) return;
  const hold = method === 'session/prompt' && promptHold && !promptHold.response ? promptHold : null;
  const requestChunks = [], chunks = [], delivered = [];
  let requestBytes = 0, bytes = 0, requestInfo;
  // The native bridge remains the sole body reader, as in the passive observer.
  const nativeRead = request.read;
  request.read = function(length) {
    const value = Reflect.apply(nativeRead, this, [length]);
    if (value !== null) {
      requestBytes += value.length;
      if (requestBytes <= 262144) requestChunks.push(value);
    }
    return value;
  };
  request.once('end', () => {
    request.read = nativeRead;
    try {
      assert.ok(requestBytes <= 262144);
      const wire = Buffer.concat(requestChunks), body = JSON.parse(wire);
      const args = body.payload?.args, input = args?.request ?? args?._request;
      assert.equal(body.method, method);
      requestInfo = {rpcId: safeTag(body.rpcId), requestId: safeTag(input?.requestId),
        sessionId: safeTag(input?.sessionId ?? input?.address?.sessionId), requestMode: safeTag(input?.mode),
        requestBytes, requestSha256: sha256(wire)};
    } catch { problems.push('NATIVE_REQUEST_NOT_JSON'); }
  });
  const decodeReply = wire => {
    assert.ok(requestInfo && bytes <= 262144);
    const encoding = response.getHeader('content-encoding') ?? 'identity';
    const decode = {identity: value => value, gzip: gunzipSync, br: brotliDecompressSync, deflate: inflateSync}[encoding];
    assert.ok(decode, 'Unsupported native reply encoding');
    const body = JSON.parse(decode(wire, {maxOutputLength: 262144}));
    assert.equal(body.rpcId, requestInfo.rpcId);
    return {source: replySource, method, ...requestInfo, status: response.statusCode,
      encoding, wireBytes: wire.length, wireSha256: sha256(wire),
      ok: body.result?.ok, accepted: body.result?.value?.accepted ?? null,
      ...(method === 'session/create' ? {createdSessionId: safeTag(body.result?.value?.sessionId)} : {}),
      errorCode: safeTag(body.result?.error?.code), reason: safeTag(body.result?.error?.details?.reason)};
  };
  const originals = {write: response.write, end: response.end};
  if (hold) {
    hold.response = response;
    if (crossing) hold.writtenBefore = response.socket.bytesWritten;
    hold.record.capturedAt = Date.now();
    hold.timer = setTimeout(() => { problems.push('NATIVE_REPLY_HOLD_DEADLINE'); response.destroy(); }, 20000);
    hold.release = () => {
      assert.ok(hold.record.native && hold.record.releasedAt === null);
      clearTimeout(hold.timer); hold.record.releasedAt = Date.now();
      for (const operation of hold.operations) {
        if (operation.value) delivered.push(operation.value);
        Reflect.apply(originals[operation.name], response, operation.args);
      }
      hold.operations.length = 0;
    };
  }
  for (const name of ['write', 'end']) {
    response[name] = function(...args) {
      const [data, encoding] = args;
      let value;
      if (typeof data === 'string' || Buffer.isBuffer(data) || data instanceof Uint8Array) {
        value = typeof data === 'string' ? Buffer.from(data, typeof encoding === 'string' ? encoding : undefined) : Buffer.from(data);
        bytes += value.length;
        if (bytes <= 262144) chunks.push(value);
      }
      if (hold && hold.record.releasedAt === null) {
        assert.ok(bytes <= 262144);
        if (value) args[0] = value; // Own the original bytes until physical-seat release.
        if (name === 'write' && typeof args.at(-1) === 'function') {
          // Acknowledge bounded buffering, so native compression can finish producing its reply.
          const callback = args.pop(); queueMicrotask(callback);
        }
        hold.operations.push({name, args, value});
        if (name === 'end') {
          try {
            hold.record.native = decodeReply(Buffer.concat(chunks));
            hold.record.nativeReadyAt = Date.now();
          } catch { problems.push('NATIVE_REPLY_NOT_JSON'); }
        }
        return name === 'write' ? true : this;
      }
      if (value && bytes <= 262144) delivered.push(value);
      return Reflect.apply(originals[name], this, args);
    };
  }
  response.once('finish', () => {
    try {
      const receipt = {...decodeReply(Buffer.concat(delivered)), at: Date.now(), holdId: hold?.record.id ?? null};
      if (hold) {
        assert.equal(receipt.wireSha256, hold.record.native.wireSha256);
        assert.equal(receipt.wireBytes, hold.record.native.wireBytes);
        hold.record.finishedAt = receipt.at;
      }
      receipts.push(receipt);
    } catch { problems.push('NATIVE_REPLY_NOT_JSON'); }
  });
}
async function rpc(method, args) {
  assert.ok(['session/list', 'session/events'].includes(method));
  const rpcId = randomUUID();
  const response = await fetch(origin + '/api/' + method, {method: 'POST', signal: AbortSignal.timeout(5000),
    headers: {'Content-Type': 'application/json', Cookie: cookie, 'X-F014-Observer': 'read-only'},
    body: JSON.stringify({type: 'client-request', rpcId, method, payload: {args}})});
  assert.equal(response.status, 200); const result = await response.json();
  assert.equal(result.rpcId, rpcId); assert.equal(result.result?.ok, true);
  return result.result.value;
}
async function snapshot() {
  const {items} = await rpc('session/list', {_request: {}});
  const sessions = [];
  for (const item of items) {
    const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId: item.sessionId}, maxMessages: 200}});
    assert.equal(page.hasMore, false);
    let turn = null;
    const events = page.records.map(record => {
      assert.equal(record.type, 'event'); const event = record.event;
      if (event.type === 'turn/start') turn = event.data.turn;
      const row = projectEvent(event, spec, turn);
      if (event.type === 'user/message') row.text = plain(event.data.content);
      if (event.type === 'assistant/message') row.text = plain(event.data.message?.content);
      return row;
    });
    sessions.push({sessionId: item.sessionId, title: item.projections?.values?.title, running: item.running, events,
      nativeSha256: sha256(JSON.stringify(page)), nativeRecordCount: page.records.length});
  }
  const text = await readFile(join(state, 'observer.jsonl'), 'utf8');
  const rows = text.slice(0, text.lastIndexOf('\n') + 1).split('\n').filter(Boolean).map(JSON.parse)
    .filter(row => row.pid === process.pid);
  const wire = new Map();
  for (const row of rows) {
    if (row.kind === 'rpc-start') wire.set(row.id, {...row});
    else if (row.kind.startsWith('rpc-') && wire.has(row.id)) Object.assign(wire.get(row.id), row, {kind: 'rpc'});
  }
  const calls = [...wire.values()].filter(row => row.reader === 'desktop');
  const methodCount = method => calls.filter(row => row.method === method).length;
  const events = sessions.flatMap(session => session.events);
  return {snapshotSource: 'signed-native-session-list-and-events', at: Date.now(), identity,
    ...(monitor && {connections: monitor.connections}),
    sessions, wire: calls, receipts: [...receipts], replyHolds, modelCalls, pending: [...pending.keys()],
    prepared: rows.filter(row => row.kind === 'prepared'), frames: rows.filter(row => row.kind === 'frame'),
    counts: {prompts: methodCount('session/prompt'), cancels: methodCount('session/cancel'),
      creates: methodCount('session/create'), model: modelCalls.length,
      userMessages: events.filter(event => event.type === 'user/message' && event.source === 'user').length,
      starts: events.filter(event => event.type === 'turn/start').length,
      ends: events.filter(event => event.type === 'turn/end').length,
      enqueues: methodCount('session/enqueue'), steers: methodCount('session/steer'), forks: methodCount('session/fork'),
      tools: events.filter(event => event.type === 'tool/call').length},
    problems: [...problems, ...rows.filter(row => row.kind === 'observer-error').map(row => row.code)]};
}

try {
  await startProvider(); const patch = await configure(); phase = 'installed-host';
  manifest = JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json')));
  const entry = join(runtime, manifest.entry);
  assert.equal(await realpath(process.execPath), await realpath(join(runtime, manifest.node)));
  const { startHost } = await import(pathToFileURL(entry));
  host = await startHost({args: ['--port', '0'], patchFiles: [patch]});
  const url = new URL(host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl()));
  assert.equal(url.hostname, '127.0.0.1'); origin = url.origin;
  const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  assert.ok([302, 303].includes(login.status));
  cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok(cookie); await login.body?.cancel();
  host.ctx.webServer.server.prependListener('request', observeReplies);
  const rows = (await readFile(join(state, 'observer.jsonl'), 'utf8')).trim().split('\n').map(JSON.parse);
  identity = rows.find(row => row.kind === 'observer-mounted' && row.pid === process.pid).identity;
  if (crossing) {
    const {crossSession} = await import('./cross_session.mjs');
    monitor = await crossSession(host.ctx, state, cold, snapshot, problems);
  }
  const initial = await snapshot();
  if (!crossing) assert.deepEqual(initial.sessions, []);
  emit({ready: true, launchUrl: url.href, origin, spec, ...initial, provenance: {
    ...(monitor && {targets: monitor.sessions}),
    entry, entrySha256: sha256(await readFile(entry)), versions: manifest.versions,
    observer: fileURLToPath(new URL('../window_turn/observer.mjs', import.meta.url)),
    observerSha256: sha256(await readFile(new URL('../window_turn/observer.mjs', import.meta.url)))}});
  phase = 'physical-seat';
  const input = createInterface({input: process.stdin, crlfDelay: Infinity});
  let quit = false;
  for await (const line of input) {
    assert.ok(line.length <= 128);
    if (line === 'observe') emit(await snapshot());
    else if (monitor && line === 'drop-accepted') {
      const held = promptHold;
      const result = await monitor.drop(held, await snapshot());
      promptHold = null; emit(result);
    } else if (monitor && line === 'cut-follow') emit(monitor.cut());
    else if (line === 'prepare-offline-session') {
      assert.equal((await snapshot()).sessions.length, 0);
      const {ref} = await host.ctx.gxdeWorkspace.openDirectory(join(state, 'work'));
      const {sessionId} = await host.ctx.gxdeWorkspace.createSession(ref);
      const title = 'Original offline session';
      await host.ctx.sessionController.rename({sessionId, title});
      emit({sessionId, title});
    }
    else if (line === 'hold-prompt') {
      assert.equal(promptHold, null);
      const record = {id: randomUUID(), armedAt: Date.now(), releasedAt: null, finishedAt: null};
      replyHolds.push(record); promptHold = {record, operations: []}; emit({armed: record.id});
    } else if (line.startsWith('release-prompt ')) {
      assert.equal(line.slice('release-prompt '.length), promptHold?.record.id);
      const held = promptHold; held.release(); promptHold = null; emit({released: held.record.id});
    }
    else if (line === 'release' || (monitor && /^release [AB]$/.test(line))) {
      const target = line === 'release' ? null : monitor.sessions[line.at(-1)].sessionId;
      const matches = [...pending.values()].filter(item => !target || item.call.sessionId === target);
      assert.equal(matches.length, 1);
      const [{response, call, timer}] = matches;
      clearTimeout(timer); chunk(response, call, {content: ' Complete.'}); chunk(response, call, {}, 'stop');
      response.end('data: [DONE]\n\n'); emit({released: call.id});
    } else if (line === 'quit') {
      const final = await snapshot(); await host.shutdown.shutdown(0); host = null;
      emit({bye: true, ...final}); quit = true; break;
    } else throw new Error('Unsupported controller operation');
  }
  input.close(); assert.ok(quit);
} catch (error) {
  emit({failed: phase, kind: error.name, code: safeTag(error.code)}); process.exitCode = 1;
} finally {
  monitor?.dispose();
  if (promptHold) { clearTimeout(promptHold.timer); promptHold.response?.destroy(); }
  if (host) await host.shutdown.shutdown(1);
  for (const {response, timer} of pending.values()) { clearTimeout(timer); response.destroy(); }
  if (server?.listening) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
}
