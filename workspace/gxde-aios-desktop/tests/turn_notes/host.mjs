// Passive witness for the installed Workspace note and pin surfaces. The only
// owner writes are private setup and official loader lifecycle operations.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readFile, readlink, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';

const output = process.stdout.write.bind(process.stdout);
const diagnostic = process.stderr.write.bind(process.stderr);
const quiet = (_chunk, encoding, done) => { (typeof encoding === 'function' ? encoding : done)?.(); return true; };
process.stdout.write = process.stderr.write = quiet;
const reply = value => new Promise((resolve, reject) => output(JSON.stringify(value) + '\n', error => error ? reject(error) : resolve()));
const pkg = 'gxde-plugin-workspace', noteId = 'workspace-turn', panelId = 'session-pin';
const provider = 'turn-note-local', model = 'one-reply', ref = 'GXDE_ACCEPTANCE_TURN_NOTE';
const secret = randomUUID(), question = 'Please reply with the word Ready.';
const ids = {}, titles = { A: 'Note A', B: 'Note B' };
const invokes = { A: 0, B: 0, other: 0 }, noteScopes = { A: 0, B: 0, other: 0 };
const noteTurns = { A: new Set(), B: new Set() }, promptRequests = { A: [], B: [] };
const scopeKeys = ['sessionId', 'turnId', 'messageId', 'callId'];
const queryKeys = ['v', 'app', 'locale', 'surfaces', 'components', 'features'];
let host, receiver, input, rpc, workspaceEntryId, fiberState, restoreWs, offModel;
let noteInvokes = 0, modelRequests = 0, llmRequests = 0, failure, stage = 'isolation';
const role = id => id === ids.A ? 'A' : id === ids.B ? 'B' : 'other';
const plain = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const ordered = values => [...values].sort((a, b) => a - b);
function text(content) {
  if (typeof content === 'string') return content;
  assert.ok(Array.isArray(content) && content.every(part => part?.type === 'text' && typeof part.text === 'string'));
  return content.map(part => part.text).join('');
}
function observe(where, operation) {
  try { operation(); } catch { failure ??= where; }
}
function checkScope(scope, sessionOnly = false) {
  assert.ok(plain(scope));
  assert.ok(Object.keys(scope).every(key => scopeKeys.includes(key)));
  if (sessionOnly) {
    assert.deepEqual(Object.keys(scope), ['sessionId']);
    assert.notEqual(role(scope.sessionId), 'other');
  }
}
function active() {
  const entry = host.ctx.get('loader').resolve(workspaceEntryId);
  const enabled = !entry.disabled && entry.fiber !== undefined;
  assert.equal(host.ctx.get('gxdeWorkspace') !== undefined, enabled);
  if (enabled) assert.equal(entry.fiber.state, fiberState);
  return enabled;
}

function tapNative(WsConnection) {
  const states = new WeakMap(), send = WsConnection.prototype.send, dispatch = WsConnection.prototype.emit;
  // Observe the real decoder/encoder boundaries. Never originate, replace or replay a frame.
  WsConnection.prototype.emit = function(event, ...args) {
    if (event === 'message') observe('native-input', () => {
      const frame = JSON.parse(args[0]);
      if (frame.t === 'hello') {
        assert.ok(Array.isArray(frame.v) && frame.v.includes(1));
        assert.ok(!states.has(this));
        states.set(this, new Map());
      } else if (frame.t === 'sub') {
        assert.ok(Object.keys(frame).every(key => ['t', 'sub', 'pkg', 'id', 'scope', 'rev'].includes(key)));
        const subs = states.get(this); assert.ok(subs);
        assert.equal(typeof frame.sub, 'string');
        assert.equal(typeof frame.pkg, 'string'); assert.equal(typeof frame.id, 'string');
        const note = frame.pkg === pkg && frame.id === noteId;
        checkScope(frame.scope ?? {}, note);
        const key = role(frame.scope?.sessionId);
        if (note) noteScopes[key]++;
        // Subscription ids are connection-local; the original pkg/id/session tuple owns data.
        subs.set(frame.sub, { pkg: frame.pkg, id: frame.id, key });
      } else if (frame.t === 'unsub') states.get(this)?.delete(frame.sub);
    });
    if (event === 'close') states.delete(this);
    return dispatch.call(this, event, ...args);
  };
  WsConnection.prototype.send = function(value) {
    const sent = send.call(this, value);
    if (sent) observe('native-output', () => {
      const frame = JSON.parse(value), subs = states.get(this);
      if (!['data', 'patch', 'sync', 'end'].includes(frame.t)) return;
      const sub = subs?.get(frame.sub); assert.ok(sub);
      if (frame.t === 'end') { subs.delete(frame.sub); return; }
      if (sub.pkg !== pkg || sub.id !== noteId || frame.t === 'sync') return;
      const data = frame.t === 'data' ? frame.data : frame.merge;
      if (data === null) return;
      assert.ok(plain(data));
      for (const [key, note] of Object.entries(data)) {
        assert.match(key, /^(0|[1-9]\d*)$/); assert.ok(Number.isSafeInteger(Number(key)));
        if (note === null) continue;
        assert.ok(plain(note)); assert.deepEqual(Object.keys(note), ['text']);
        assert.equal(note.text, 'Code workspace');
        noteTurns[sub.key].add(Number(key));
      }
    });
    return sent;
  };
  return () => { WsConnection.prototype.send = send; delete WsConnection.prototype.emit; };
}

function observeHttp(req) {
  const url = new URL(req.url, 'http://127.0.0.1');
  const native = url.pathname.startsWith('/dsh-go/v1/');
  const prompt = url.pathname === '/api/session/prompt';
  const invoke = url.pathname === '/dsh-go/v1/invoke';
  if (!native && !prompt) return;
  const authenticated = host.ctx.get('connection').requestRejection(req) === undefined;
  if (url.pathname === '/dsh-go/v1/contributions' || url.pathname.startsWith('/dsh-go/v1/views/')) {
    observe('native-query', () => {
      assert.ok(authenticated);
      assert.ok([...url.searchParams.keys()].every(key => queryKeys.includes(key) || scopeKeys.includes(key)));
      const scope = Object.fromEntries([...url.searchParams].filter(([key]) => scopeKeys.includes(key)));
      checkScope(scope, url.pathname === `/dsh-go/v1/views/${pkg}/${panelId}`);
    });
  }
  if (req.method !== 'POST' || (!invoke && !prompt)) return;
  let chunks = [], size = 0;
  const emit = req.emit;
  // A data listener would consume a rejected body. Tap only bytes the real route reads.
  req.emit = function(event, ...args) {
    if (event === 'data') {
      size += args[0].length;
      if (size <= 1024 * 1024) chunks.push(args[0]); else chunks = [];
    }
    if (event === 'end') {
      req.emit = emit;
      observe(prompt ? 'desktop-prompt' : 'native-invoke', () => {
        assert.ok(size > 0 && size <= 1024 * 1024);
        const body = JSON.parse(chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size));
        if (prompt) {
          assert.ok(authenticated); assert.equal(body.type, 'client-request'); assert.equal(body.method, 'session/prompt');
          assert.equal(typeof body.rpcId, 'string');
          const request = body.payload.args.request, key = role(request.sessionId);
          assert.equal(key, 'A'); assert.equal(text(request.content), question);
          assert.ok(typeof request.requestId === 'string' && request.requestId.length > 0);
          promptRequests[key].push(request.requestId); assert.equal(promptRequests[key].length, 1);
          return;
        }
        checkScope(body.scope ?? {}, body.pkg === pkg && [panelId, noteId].includes(body.id));
        if (body.surface === 'turn.note' || (body.pkg === pkg && body.id === noteId)) { noteInvokes++; return; }
        if (!authenticated || body.pkg !== pkg || body.surface !== 'panel' || body.id !== panelId) { invokes.other++; return; }
        assert.equal(body.v, 1); assert.equal(body.userGesture, true);
        assert.ok(['pin-session', 'unpin-session'].includes(body.action));
        assert.deepEqual(body.value, {});
        assert.ok(body.context === undefined || (plain(body.context) && Object.keys(body.context).length === 0));
        assert.ok(Object.keys(body).every(key => ['v', 'pkg', 'surface', 'id', 'action', 'value', 'scope', 'context', 'locale', 'stream', 'userGesture'].includes(key)));
        invokes[role(body.scope.sessionId)]++;
      });
      chunks = [];
    }
    return emit.call(this, event, ...args);
  };
}

async function receive(req, res) {
  assert.equal(req.socket.remoteAddress, '127.0.0.1');
  assert.equal(req.headers.authorization, 'Bearer ' + secret); assert.equal(req.headers.cookie, undefined);
  if (req.method === 'GET' && req.url === '/v1/models') {
    res.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ data: [{ id: model }] })); return;
  }
  modelRequests++;
  assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
  assert.equal(modelRequests, 1); assert.equal(llmRequests, 1); assert.equal(promptRequests.A.length, 1);
  let size = 0; const chunks = [];
  for await (const part of req) { size += part.length; assert.ok(size <= 1024 * 1024); chunks.push(part); }
  const bytes = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size);
  assert.ok(!bytes.includes(secret));
  const body = JSON.parse(bytes); assert.equal(body.model, model); assert.equal(body.stream, true);
  assert.ok(body.messages.some(message => message.role === 'user' && text(message.content).split('\n').some(line => line.trim() === question)));
  const event = (delta, finish_reason, usage) => 'data: ' + JSON.stringify({ id: 'owned-note-completion', object: 'chat.completion.chunk',
    created: 1700000000, model, choices: [{ index: 0, delta, finish_reason }], ...(usage ? { usage } : {}) }) + '\n\n';
  const finished = once(res, 'finish');
  res.writeHead(200, { 'content-type': 'text/event-stream' }).end(event({ role: 'assistant', content: 'Ready' }, null)
    + event({}, 'stop', { prompt_tokens: 8, completion_tokens: 1, total_tokens: 9 }) + 'data: [DONE]\n\n');
  await finished;
}

async function snapshot() {
  // Freeze observed keys before the readback: a concurrently starting turn cannot
  // make a later frame appear to predate the persisted events read below.
  const notes = { A: ordered(noteTurns.A), B: ordered(noteTurns.B) }, turns = {}, prompts = {};
  for (const key of ['A', 'B']) {
    const sessionId = ids[key];
    const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
    const { values } = await rpc('session/projections', { request: { sessionId } });
    assert.equal(values.modelSelection.next.provider, provider); assert.equal(values.modelSelection.next.model, model);
    assert.equal(page.hasMore, false);
    const events = page.records.filter(record => record.type === 'event').map(record => record.event);
    assert.ok(!events.some(event => ['tool/call', 'approval/asked'].includes(event.type)));
    const starts = events.filter(event => event.type === 'turn/start');
    const ends = events.filter(event => event.type === 'turn/end');
    const users = events.filter(event => event.type === 'user/message' && event.data.source?.kind === 'user');
    const answers = events.filter(event => event.type === 'assistant/message');
    assert.ok(starts.length <= (key === 'A' ? 1 : 0));
    assert.ok(users.length <= (key === 'A' ? 1 : 0)); assert.ok(ends.length <= starts.length);
    for (const event of starts) assert.ok(Number.isSafeInteger(event.data.turn));
    for (const event of users) {
      assert.equal(event.data.source.rpcId, promptRequests[key][0]); assert.equal(text(event.data.content), question);
    }
    for (const event of ends) {
      assert.equal(event.data.reason.kind, 'completed');
      assert.ok(starts.some(start => start.data.turn === event.data.turn && start.seq < event.seq));
      assert.equal(users.length, 1); assert.equal(answers.length, 1); assert.equal(text(answers[0].data.message.content), 'Ready');
      assert.ok(users[0].seq < answers[0].seq && answers[0].seq < event.seq);
      assert.equal(modelRequests, 1); assert.equal(llmRequests, 1);
      assert.equal(values.modelSelection.lastUsed.provider, provider); assert.equal(values.modelSelection.lastUsed.model, model);
    }
    assert.ok(notes[key].every(turn => starts.some(event => event.data.turn === turn)));
    turns[key] = ordered(new Set(ends.map(event => event.data.turn)));
    prompts[key] = users.length;
  }
  const registry = host.ctx.get('workspaceRegistry'), pinned = registry.pinnedSessionIds;
  assert.ok(pinned.every(id => role(id) !== 'other'));
  assert.equal(registry.archivedSessionIds.length, 0);
  assert.ok(modelRequests <= llmRequests && llmRequests <= promptRequests.A.length);
  assert.equal(failure, undefined);
  return { active: active(), pins: { A: pinned.includes(ids.A), B: pinned.includes(ids.B) }, turns,
    invokes: { ...invokes }, noteScopes: { ...noteScopes }, noteTurns: notes, noteInvokes, prompts, modelRequests };
}

async function main() {
  assert.equal(process.cwd(), '/work/host'); assert.equal(process.env.HOME, '/work/host');
  assert.equal(process.env.DSH_HOME, '/work/host/dsh');
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  for (const name of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()];
    assert.equal(typeof outer, 'string'); assert.notEqual(await readlink('/proc/self/ns/' + name), outer);
  }
  process.umask(0o077);
  assert.equal(await realpath(process.execPath), await realpath('/runtime/node_modules/node/bin/node'));
  const manifest = JSON.parse(await readFile('/runtime/gxde-host-runtime.json', 'utf8'));
  assert.equal(manifest.entry, 'scripts/start-host.mjs'); assert.equal(manifest.versions['@deepseek-ai/dsh'], '0.2.2-rc.1');
  receiver = createServer((req, res) => { void receive(req, res).catch(() => {
    failure ??= 'synthetic-receiver'; if (!res.headersSent) res.writeHead(400); res.end();
  }); });
  receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
  const origin = 'http://127.0.0.1:' + receiver.address().port, overlay = '/work/host/turn-note.patch.json';
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'session-title-first-prompt-llm', 'session-title-all-prompts',
      'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
      'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics'].map(id => ({ id, disabled: true })),
    { id: 'llm-pi-ai', config: { providers: { [provider]: { displayName: 'Note lab', api: 'openai-completions', baseURL: origin + '/v1',
      apiKeyEnv: ref, timeoutMs: 6000, retryPolicy: { mode: 'normal', maxRetries: 0 },
      models: [{ id: model, name: 'Note reply', input: ['text'], reasoningEfforts: false, maxTokens: 64, contextWindow: 262144 }] } } } },
    { id: 'agent-default-model', config: { provider, model } },
  ]), { flag: 'wx', mode: 0o600 });
  stage = 'installed-host';
  const load = createRequire('/runtime/package.json').resolve;
  const entryPath = await realpath(load(pkg));
  const declaration = JSON.parse(await readFile(load(pkg + '/package.json'), 'utf8'));
  assert.ok(declaration.dshGo.contributes['turn.note'].some(item => item.id === noteId));
  const { WsConnection } = await import(new URL('./native/ws.js', pathToFileURL(load('dsh-go-bridge'))));
  restoreWs = tapNative(WsConnection);
  const { startHost } = await import('/runtime/scripts/start-host.mjs');
  host = await startHost({ args: ['--host', '127.0.0.1', '--port', '0'], patchFiles: [overlay] });
  const { ctx } = host, profile = ctx.get('profileContext');
  assert.equal(profile.name, 'web'); assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  const entry = [...ctx.get('loader').entries()].find(candidate => {
    const name = candidate.options?.name;
    return !candidate.disabled && candidate.fiber && (name === entryPath || (typeof name === 'string' && name.startsWith('file:') && fileURLToPath(name) === entryPath));
  });
  assert.ok(entry); workspaceEntryId = entry.id; fiberState = entry.fiber.state; assert.equal(active(), true);
  assert.equal(typeof ctx.get('dshGo').turnNote, 'function');
  const connection = ctx.get('connection'), address = new URL(ctx.get('webApp').getAdvertisedUrl());
  assert.equal(connection.allowsRemoteAuthorities, false); assert.equal(address.hostname, '127.0.0.1'); assert.equal(address.protocol, 'http:');
  const launchUrl = connection.authenticatedUrl(address.href), login = await fetch(launchUrl, { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';', 1)[0];
  assert.ok(cookie); await login.body?.cancel();
  rpc = async (method, args = {}) => {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, address), { method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: { cookie, 'content-type': 'application/json' }, body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }) });
    const frame = await response.json(); assert.equal(response.status, 200); assert.equal(frame.rpcId, rpcId); assert.equal(frame.result.ok, true);
    return frame.result.value;
  };
  stage = 'owned-sessions';
  await rpc('credentials/set', { ref, value: secret }); await mkdir('/work/host/project', { mode: 0o700 });
  const { workspace } = await rpc('workspace/create', { request: { path: '/work/host/project' } });
  await rpc('workspace/rename', { request: { workspaceId: workspace.workspaceId, title: 'Note workspace' } });
  for (const key of ['A', 'B']) {
    const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } }); ids[key] = sessionId;
    await rpc('session/rename', { request: { sessionId, title: titles[key] } });
    await rpc('session/selectModel', { request: { sessionId, provider, model } });
  }
  assert.notEqual(ids.A, ids.B);
  assert.ok(ctx.get('workspaceRegistry').list().some(item => item.sessionIds.includes(ids.A) && item.sessionIds.includes(ids.B)));
  ctx.get('webServer').server.prependListener('request', observeHttp);
  ctx.get('webServer').server.prependListener('upgrade', req => {
    if (new URL(req.url, address).pathname === '/dsh-go/v1/stream') observe('native-auth', () => assert.equal(connection.requestRejection(req), undefined));
  });
  offModel = ctx.on('llm/stream', (_request, next) => {
    llmRequests++; observe('unexpected-inference', () => { assert.equal(llmRequests, 1); assert.equal(promptRequests.A.length, 1); });
    return next();
  }, { global: true });
  const initial = await snapshot();
  assert.deepEqual(initial.pins, { A: false, B: false }); assert.deepEqual(initial.turns, { A: [], B: [] });
  assert.equal(initial.modelRequests, 0);
  stage = 'commands';
  // The capability and raw ids exist only in this unnamed driver pipe, never a receipt.
  await reply({ ready: true, launchUrl, ids, titles });
  input = createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false });
  for await (const command of input) {
    if (command === 'quit') { await reply({ stopping: true }); break; }
    if (command === 'disable' || command === 'enable') {
      const enabled = command === 'enable'; assert.notEqual(active(), enabled);
      stage = 'loader-' + command;
      const loader = ctx.get('loader');
      await loader.update(workspaceEntryId, { disabled: !enabled }); await loader.await();
      assert.equal(active(), enabled); stage = 'commands';
    } else assert.equal(command, 'observe');
    await reply(await snapshot());
  }
  assert.equal(failure, undefined);
}

try { await main(); }
catch { process.exitCode = 1; diagnostic('TURN_NOTES_FAILED: ' + (failure ?? stage) + '\n'); }
finally {
  input?.close();
  try {
    if (receiver?.listening) { const closed = once(receiver, 'close'); receiver.close(); receiver.closeAllConnections(); await closed; }
    if (host) await host.shutdown.shutdown(process.exitCode || 0);
  } catch { process.exitCode = 1; diagnostic('TURN_NOTES_FAILED: shutdown\n'); }
  finally { offModel?.(); restoreWs?.(); }
}
