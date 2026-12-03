// F014 controller: real DSH, read-only native observation, one bounded local model
// stream. Only the physical desktop composer may submit a prompt.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { appendFile, mkdir, readFile, readdir, readlink, realpath, stat, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { createConnection } from 'node:net';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { plain, projectEvent, safeTag, sha256 } from './observer.mjs';

const caseName = process.argv[2];
const state = process.env.F014_STATE;
const run = process.env.F014_RUN;
const errors = [];
const diagnostics = new Set();
const stdout = process.stdout.write.bind(process.stdout);
const emit = value => stdout(JSON.stringify(value) + '\n');
// The native profile's diagnostic output is not a protocol, and may contain a
// launch capability. Keep only fixed diagnostic classes, never raw Host logs.
function nativeLog(chunk, encoding, callback) {
  for (const tag of String(chunk).match(/\b(?:StartupError|MODULE_NOT_FOUND|ERR_[A-Z_]+|InvalidArgumentError)\b/g) ?? []) diagnostics.add(tag);
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
}
process.stdout.write = nativeLog;
process.stderr.write = nativeLog;
const errorTag = (where, error) => `${where}:${safeTag(error?.code) ?? safeTag(error?.name) ?? 'ERROR'}`;
// The namespace permissionPresets is not a write verb: classify the operation, not its prefix.
const isPolicyWrite = method => /policy|permission|approval/i.test(method) &&
  /^(?:set|update|apply|decide|answer|grant|revoke|reset)/i.test(method.split('/').at(-1));
const caseId = `${caseName}-${randomUUID().slice(0, 8)}`;
// Use ordinary words for the on-screen receipt: a random hex ID has visually ambiguous glyphs in OCR.
const words = ['amber', 'cedar', 'garden', 'meadow', 'orchard', 'book', 'green', 'brown',
  'gold', 'north', 'south', 'rose', 'park', 'stone', 'water', 'tree'];
const receipt = Array.from(caseId.slice(-8), digit => words[Number.parseInt(digit, 16)]).join(' ');
const spec = {
  title: `Amber observation ${caseId}`,
  guardTitle: `Unused indigo ${caseId}`,
  prompt: `List the public garden entries for ${caseId}.`,
  draft: `F014 unsent ${caseId}: amber  linen stays here.`,
  prefix: Array.from({length: 64}, (_, index) => `Folio ${101 + index}    ${['Amber meadow', 'Cedar garden', 'Linen orchard', 'Indigo garden'][index % 4]}.`).join('\n\n'),
  middle: `\n\nAbsent-window milestone ${caseId}: the silver heron crossed the garden.`,
  suffix: `\n\nGarden book complete: ${receipt}.`,
};
const provider = 'f014-private-loopback';
const modelName = 'window-turn-text';
const credential = 'F014_PRIVATE_MODEL';
const secret = randomUUID();
const holdMs = 180000;
const calls = [];
// Transport interruption for the private session-switch witness. The stock
// listener, auth, mux and history still handle every protocol message.
const testMuxSockets = new Set();
let testMuxConnections = 0;
let modelServer, host, reader, identity, sessionId, guardId, guardBaseline, originalTurn = null;
let modelOrder = 0, held = null, modelProblem = null, modelClosed = false, lastView = null;
let preparationComplete = false, finished = false, journalPath;
let setupObserverOrder = 0;

async function privateDirectory(path, empty = false) {
  await mkdir(path, {recursive: true, mode: 0o700});
  assert.equal(await realpath(path), path, 'runtime directory is redirected');
  assert.equal((await stat(path)).mode & 0o077, 0, 'runtime directory is not private');
  if (empty) assert.deepEqual(await readdir(path), [], 'fixture runtime must be virgin');
}
async function validateRuntime() {
  assert.ok(['resident', 'exit', 'owned'].includes(caseName), 'unsupported window case');
  assert.equal(process.env.F014_CASE, caseName, 'case environment differs');
  assert.equal(process.env.M9_LANE, '/mnt', 'private lane required');
  assert.equal(state, '/mnt/profile/f014', 'private state required');
  assert.equal(process.env.HOME, '/mnt/profile/home', 'private home required');
  assert.equal(process.env.M9_TEST_HOME, process.env.HOME, 'test home differs');
  assert.equal(process.env.DSH_HOME, '/mnt/profile/dsh', 'private DSH home required');
  assert.equal(process.env.DSH_AGENTS_HOME, '/mnt/profile/agents', 'private agent home required');
  assert.equal(process.env.F014_MODULES, '/mnt/deps/node_modules', 'private modules required');
  assert.equal(process.env.GXDE_DSH_NODE, '/mnt/deps/node_modules/node/bin/node', 'installed Node required');
  assert.equal(process.env.GXDE_DSH_CLI, '/mnt/deps/node_modules/@deepseek-ai/dsh/lib/bin.js', 'installed CLI required');
  assert.equal(process.version, 'v24.12.0', 'pinned Node required');
  assert.ok(run?.startsWith('/mnt/evidence/') && !run.includes('/../'), 'private evidence directory required');
  assert.equal(process.env.TMPDIR, '/mnt/tmp', 'private temporary directory required');
  for (const key of ['XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR']) {
    assert.ok(process.env[key]?.startsWith('/mnt/profile/') && !process.env[key].includes('/../'), 'private XDG directory required');
  }
  for (const [kind, key] of [['net', 'F014_OUTER_NET'], ['mnt', 'F014_OUTER_MNT'], ['pid', 'F014_OUTER_PID']]) {
    assert.ok(process.env[key], 'outer namespace identity required');
    assert.notEqual(await readlink(`/proc/self/ns/${kind}`), process.env[key], 'private namespace required');
  }
  await privateDirectory(state, true);
  await privateDirectory(process.env.DSH_HOME, true);
  await privateDirectory(process.env.DSH_AGENTS_HOME, true);
  await privateDirectory(process.env.HOME);
  await privateDirectory(run);
  journalPath = join(run, 'host-journal.jsonl');
  await writeFile(journalPath, '', {flag: 'wx', mode: 0o600});
}
const journal = value => appendFile(journalPath, JSON.stringify({at: Date.now(), ...value}) + '\n', {mode: 0o600});

function part(response, call, delta, finishReason = null) {
  assert.ok(!response.destroyed && !response.writableEnded, 'original model response is no longer writable');
  response.write('data: ' + JSON.stringify({id: call.id, object: 'chat.completion.chunk',
    created: 1700000000, model: modelName, choices: [{index: 0, delta, finish_reason: finishReason}]}) + '\n\n');
}
function middle(response, call) {
  assert.equal(call.sentMiddle, null, 'middle was already emitted');
  part(response, call, {content: spec.middle});
  call.sentMiddle = ++modelOrder;
}
function suffix(response, call) {
  assert.notEqual(call.sentMiddle, null, 'middle must precede suffix');
  assert.equal(call.sentSuffix, null, 'suffix was already emitted');
  part(response, call, {content: spec.suffix});
  call.sentSuffix = ++modelOrder;
  part(response, call, {}, 'stop');
  call.sentStop = ++modelOrder;
  response.end('data: [DONE]\n\n');
}
async function startModel() {
  modelServer = createServer(async (request, response) => {
    let call;
    try {
      assert.equal(request.socket.remoteAddress, '127.0.0.1', 'model peer is not private loopback');
      assert.equal(request.method, 'POST', 'unexpected model method');
      assert.equal(request.url, '/v1/chat/completions', 'unexpected model route');
      assert.ok(request.headers.authorization === `Bearer ${secret}`, 'model credential rejected');
      const chunks = [];
      let bytes = 0;
      for await (const chunk of request) {
        bytes += chunk.length;
        assert.ok(bytes <= 262144, 'model request exceeded bounded input');
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      const texts = body.messages.filter(message => message.role === 'user').map(message => plain(message.content));
      const allText = body.messages.map(message => plain(message.content)).join('\n');
      call = {id: `f014-${caseId}-${calls.length + 1}`, received: ++modelOrder, at: Date.now(),
        sessionId: safeTag(request.headers['x-f014-session']), preparationId: safeTag(request.headers['x-f014-preparation']),
        originalPrompt: texts.some(text => text.includes(spec.prompt)),
        originalPromptCount: texts.filter(text => text.includes(spec.prompt)).length,
        unsentDraftReceived: allText.includes(spec.draft), userMessages: texts.length,
        toolDefinitions: body.tools?.length ?? 0, modelMatches: body.model === modelName,
        stream: body.stream === true, sentPrefix: null, sentMiddle: null, sentSuffix: null, sentStop: null,
        closed: false, aborted: false, finished: false, closeOrder: null, duplicate: calls.length !== 0};
      calls.push(call);
      response.once('finish', () => { call.finished = true; call.finishOrder = ++modelOrder; });
      response.once('close', () => {
        call.closed = true;
        call.aborted = !response.writableFinished;
        call.closeOrder = ++modelOrder;
        if (held?.call === call) clearTimeout(held.timer);
        if (call.aborted) modelProblem ??= 'ORIGINAL_STREAM_CLOSED_EARLY';
      });
      assert.equal(body.model, modelName, 'unexpected model route');
      assert.equal(body.stream, true, 'streaming model required');
      assert.equal(body.tools?.length ?? 0, 0, 'no-tools fixture offered a tool');
      assert.ok(call.sessionId && call.preparationId, 'native preparation identity missing');
      assert.ok(calls.length <= 8, 'bounded provider request count exceeded');
      response.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-store'});
      part(response, call, {role: 'assistant', content: spec.prefix});
      call.sentPrefix = ++modelOrder;
      if (calls.length === 1) {
        held = {response, call, timer: setTimeout(() => {
          modelProblem ??= 'HELD_STREAM_DEADLINE';
          call.deadlineExceeded = true;
          response.destroy();
        }, holdMs)};
      } else {
        // Do not suppress/retry a duplicate or pretend it is the original call.
        // Record it and answer it; exactly-once assertions must reject the run.
        modelProblem ??= 'DUPLICATE_MODEL_REQUEST';
        middle(response, call);
        suffix(response, call);
      }
    } catch (error) {
      modelProblem ??= errorTag('provider', error);
      if (call) call.error = errorTag('provider', error);
      if (!response.headersSent) response.writeHead(400);
      response.end();
    }
  });
  modelServer.requestTimeout = 10000;
  modelServer.headersTimeout = 10000;
  modelServer.listen(0, '127.0.0.1');
  await once(modelServer, 'listening');
}
function modelView() {
  return {calls, pending: held !== null && !held.response.destroyed && !held.response.writableEnded,
    problem: modelProblem, closed: modelClosed, holdDeadlineMs: holdMs};
}
async function installProfile() {
  const work = join(state, 'work');
  await privateDirectory(work, true);
  process.chdir(work);
  const baseURL = `http://127.0.0.1:${modelServer.address().port}/v1`;
  await writeFile(join(state, 'provider-key'), secret, {flag: 'wx', mode: 0o600});
  await writeFile(join(state, 'observer-config.json'), JSON.stringify({case: caseName, caseId, provider,
    model: modelName, credential, baseURL, spec}), {flag: 'wx', mode: 0o600});
  const disabled = ['hmr', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
    'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
    'preset-minimal', 'preset-ptc', 'preset-cordis', 'session-title-llm'];
  const patch = [{insert: [{id: 'f014-window-turn-observer', name: fileURLToPath(new URL('./observer.mjs', import.meta.url))}]},
    ...disabled.map(id => ({id, disabled: true})),
    {id: 'web-runtime', config: {openBrowser: false, printUrl: caseName === 'owned', surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    {id: 'sandbox-policy', config: {mode: 'read-only', workspaceRoot: work}},
    {id: 'agent-default-model', config: {provider, model: modelName}},
    {id: 'preset-standard', config: {id: 'standard', name: 'Private text, no tools', plugins: [
      {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {
        prefix: 'Use the supplied public text.', complete: true, includeRuntimeContext: false}},
    ]}},
    {id: 'llm-pi-ai', config: {providers: {[provider]: {api: 'openai-completions', baseURL,
      apiKeyEnv: credential, models: [{id: modelName, input: ['text']}],
      timeoutMs: holdMs + 10000, retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
  ];
  await writeFile(join(process.env.DSH_HOME, 'cordis.patch.yml'), JSON.stringify(patch), {flag: 'wx', mode: 0o600});
}
async function observerRows() {
  try {
    const source = await readFile(join(state, 'observer.jsonl'), 'utf8');
    // appendFileSync writes one complete row, but a read can coincide with the
    // current append. Only complete newline-terminated records are evidence.
    return source.slice(0, source.lastIndexOf('\n') + 1).split('\n').filter(Boolean).map(JSON.parse);
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw error;
  }
}
function observerView(rows) {
  return {mounted: rows.filter(row => row.kind === 'observer-mounted'),
    disposed: rows.filter(row => row.kind === 'observer-disposed'),
    exits: rows.filter(row => row.kind === 'process-exited')};
}
async function loginSocket(pid) {
  const path = join(state, `observer-${pid}.sock`);
  const metadata = await stat(path);
  assert.ok(metadata.isSocket() && metadata.uid === process.getuid() && (metadata.mode & 0o077) === 0,
    'observer socket ownership differs');
  return new Promise((resolve, reject) => {
    const socket = createConnection(path);
    let text = '';
    socket.setTimeout(4000, () => socket.destroy(new Error('observer login timed out')));
    socket.once('error', reject);
    socket.once('connect', () => socket.write('login\n'));
    socket.on('data', chunk => {
      text += chunk.toString('utf8');
      if (text.length > 16384) socket.destroy(new Error('observer login exceeded limit'));
    });
    socket.once('end', () => {
      try { resolve(JSON.parse(text)); } catch (error) { reject(error); }
    });
  });
}
async function responseJSON(response) {
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    assert.ok(size <= 2 * 1024 * 1024, 'native response exceeded bounded input');
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}
class NativeReader {
  constructor(origin, cookie) { this.origin = origin; this.cookie = cookie; this.setup = true; }
  async rpc(method, args) {
    const allowed = ['session/list', 'session/events'];
    if (this.setup) allowed.push('session/create', 'session/rename');
    assert.ok(allowed.includes(method), 'fixture attempted a non-read native operation');
    const rpcId = randomUUID();
    const response = await fetch(`${this.origin}/api/${method}`, {method: 'POST',
      signal: AbortSignal.timeout(8000), headers: {'Content-Type': 'application/json', Accept: 'application/json',
        Cookie: this.cookie, 'X-F014-Observer': this.setup ? 'setup' : 'read-only'},
      body: JSON.stringify({type: 'client-request', rpcId, method, payload: {args}})});
    if (response.status !== 200) errors.push(`native-rpc:${method}:HTTP_${response.status}`);
    assert.equal(response.status, 200, 'signed native RPC was rejected');
    const value = await responseJSON(response);
    assert.equal(value.rpcId, rpcId, 'native RPC identity differs');
    if (value.result?.ok !== true) errors.push(`native-rpc:${method}:${safeTag(value.result?.error?.code) ?? 'REJECTED'}`);
    assert.equal(value.result?.ok, true, 'native RPC failed');
    return value.result.value;
  }
  async inventory() {
    const {items} = await this.rpc('session/list', {_request: {}});
    assert.equal(new Set(items.map(row => row.sessionId)).size, items.length, 'duplicate native session identity');
    return items.map(row => ({sessionId: row.sessionId, title: row.title, running: row.running,
      updatedAt: row.updatedAt}));
  }
  async events(id) {
    const page = await this.rpc('session/events', {request: {address: {kind: 'session', sessionId: id}, maxMessages: 200}});
    assert.equal(page.hasMore, false, 'native history is incomplete');
    assert.ok(page.records.every(row => row.type === 'event'), 'native history contains an unsupported record');
    return page.records.map(row => row.event);
  }
  async create(title) {
    const result = await this.rpc('session/create', {request: {cwd: join(state, 'work')}});
    await this.rpc('session/rename', {request: {sessionId: result.sessionId, title}});
    return result.sessionId;
  }
}
async function authenticate(launchUrl) {
  const url = new URL(launchUrl);
  assert.equal(url.protocol, 'http:', 'native authentication is not local HTTP');
  assert.equal(url.hostname, '127.0.0.1', 'native authentication is not private loopback');
  assert.ok(url.port && !url.username && !url.password, 'invalid native origin');
  const response = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(8000)});
  assert.ok([302, 303].includes(response.status), 'native launch-token exchange failed');
  const cookie = response.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  await response.arrayBuffer();
  assert.ok(cookie, 'native signed authentication cookie missing');
  return new NativeReader(url.origin, cookie);
}
async function ready() {
  assert.equal(preparationComplete, false, 'fixture setup may run only once');
  const deadline = Date.now() + 30000;
  let login;
  while (Date.now() < deadline) {
    const mounted = (await observerRows()).filter(row => row.kind === 'observer-mounted');
    assert.ok(mounted.length <= 1, 'more than one native host was started');
    if (mounted.length === 1) {
      try { login = await loginSocket(mounted[0].pid); break; }
      catch (error) { if (!['ENOENT', 'ECONNREFUSED'].includes(error.code)) throw error; }
    }
    await delay(40);
  }
  assert.ok(login, 'native profile observer did not become ready');
  identity = login.identity;
  assert.equal(login.pid, identity.pid, 'observer identity differs');
  assert.equal(identity.nodeVersion, 'v24.12.0', 'native Node version differs');
  if (caseName !== 'owned') assert.equal(identity.pid, process.pid, 'external host identity differs');
  reader = await authenticate(login.launchUrl);
  const initial = await reader.inventory();
  assert.deepEqual(initial, [], 'native session store must be virgin');
  // Native inventory is newest-first. The control is older than the real
  // target; no Qt state, journal timestamp, or disk draft is manufactured.
  guardId = await reader.create(spec.guardTitle);
  await delay(2);
  sessionId = await reader.create(spec.title);
  assert.notEqual(sessionId, guardId, 'target and guard identities collided');
  const inventory = await reader.inventory();
  assert.equal(inventory.length, 2, 'fixture session inventory differs');
  assert.equal(inventory[0].sessionId, sessionId, 'target is not first in native inventory');
  guardBaseline = await reader.events(guardId);
  // The stock host writes its initial sandbox/approval policies when the two sessions are created.
  setupObserverOrder = (await observerRows()).at(-1).order;
  reader.setup = false;
  preparationComplete = true;
  const result = {ready: true, case: caseName, caseId, providerPid: process.pid, hostReady: true,
    pid: identity.pid, hostPid: identity.pid, origin: reader.origin, identity, spec, sessionId, guardId,
    inventory, defaultSessionId: inventory[0].sessionId, setupObserverOrder};
  // The capability exists only in this pipe response, never the evidence log.
  // Owned Qt has already authenticated via its stock child launch path.
  if (caseName !== 'owned') result.launchUrl = login.launchUrl;
  await journal({kind: 'ready', ...result, launchUrl: undefined});
  return result;
}
async function hostAlive() {
  if (!identity) return false;
  try {
    const source = await readFile(`/proc/${identity.pid}/stat`, 'utf8');
    const fields = source.slice(source.lastIndexOf(')') + 2).split(' ');
    return fields[0] !== 'Z' && fields[19] === identity.startTicks;
  } catch (error) { if (error.code === 'ENOENT') return false; throw error; }
}
function assembleWire(rows) {
  const entries = new Map();
  for (const row of rows) {
    if (row.kind === 'rpc-start') entries.set(row.id, {id: row.id, order: row.order, at: row.at,
      method: row.method, reader: row.reader, rpcId: null, requestId: null, status: null, closed: false});
    else if (row.kind.startsWith('rpc-')) {
      const entry = entries.get(row.id);
      if (!entry) continue;
      if (row.kind === 'rpc-body') Object.assign(entry, {rpcId: row.rpcId ?? null, requestId: row.requestId ?? null,
        sessionId: row.sessionId ?? null, methodMatches: row.methodMatches ?? null, error: row.error ?? null});
      if (row.kind === 'rpc-finished') Object.assign(entry, {status: row.status, finishedOrder: row.order});
      if (row.kind === 'rpc-closed') Object.assign(entry, {closed: true, finished: row.finished});
    }
  }
  return [...entries.values()];
}
function project(events) {
  let turn = null;
  return events.map(event => {
    if (event.type === 'turn/start') turn = event.data.turn;
    return projectEvent(event, spec, turn);
  });
}
function decorate(view, rows, phase, alive) {
  const wire = assembleWire(rows);
  const frames = rows.filter(row => row.kind === 'frame');
  const prepared = rows.filter(row => row.kind === 'prepared');
  const events = view.events.map(event => {
    const settlement = frames.find(frame => frame.sessionId === sessionId && frame.type === 'end' &&
      frame.outcome?.kind === 'committed' && frame.outcome.seq === event.seq);
    return settlement ? {...event, attempt: settlement.attempt} : event;
  });
  originalTurn ??= events.find(event => event.type === 'turn/start')?.turn ?? null;
  const end = events.find(event => event.type === 'turn/end' && event.turn === originalTurn);
  const replies = events.filter(event => event.type === 'assistant/message' && event.turn === originalTurn);
  const countMethod = method => wire.filter(entry => entry.method === method).length;
  const countEvent = type => rows.filter(row => row.kind === 'event' && row.event.type === type).length;
  const observer = observerView(rows);
  const observedErrors = rows.filter(row => row.kind === 'observer-error').map(row => `observer:${row.code}`);
  return {...view, phase, at: Date.now(), case: caseName, caseId, sessionId, guardId,
    hostPid: identity.pid, origin: reader.origin, identity, hostAlive: alive, turn: originalTurn,
    events, wire, frames, prepared, model: modelView(), observer,
    terminal: end ? {turn: end.turn, reason: end.reason, cause: end.cause, errorCode: end.errorCode, seq: end.seq} : null,
    assistantText: replies.some(event => event.text === null) ? null : replies.map(event => event.text).join(''),
    counts: {prompts: countMethod('session/prompt'), cancels: countMethod('session/cancel'),
      modelCalls: prepared.length, modelReceipts: calls.length, llmStreamHooks: rows.filter(row => row.kind === 'model-call').length,
      userRecords: rows.filter(row => row.kind === 'event' && row.event.type === 'user/message' && row.event.source === 'user').length,
      assistantMessages: countEvent('assistant/message'), assistantAttempts: countEvent('assistant/attempt'),
      turnsStarted: countEvent('turn/start'), turnsEnded: countEvent('turn/end'),
      toolCalls: countEvent('tool/call'), toolResults: countEvent('tool/result'),
      approvalsAsked: countEvent('approval/asked'), approvalsDecided: countEvent('approval/decided'),
      eventReplies: countMethod('$events/result'), questionReplies: countMethod('userQuestions/answer'),
      commandExecutions: countMethod('commands/execute'),
      policyWrites: wire.filter(row => isPolicyWrite(row.method)).length,
      desktopSessionCreates: wire.filter(row => row.reader === 'desktop' && row.method === 'session/create').length},
    errors: [...errors, ...observedErrors], diagnostics: [...diagnostics]};
}
async function observe(phase) {
  assert.ok(preparationComplete, 'native host is not ready');
  assert.ok(typeof phase === 'string' && /^[A-Za-z0-9_-]{1,64}$/.test(phase), 'invalid observation phase');
  const alive = await hostAlive();
  let view;
  if (alive) {
    const inventory = await reader.inventory();
    const target = inventory.find(row => row.sessionId === sessionId);
    const guard = inventory.find(row => row.sessionId === guardId);
    assert.ok(target && guard, 'native target/control disappeared');
    const nativeEvents = await reader.events(sessionId);
    const guardEvents = await reader.events(guardId);
    const guardHash = sha256(JSON.stringify(guardEvents));
    const baselineHash = sha256(JSON.stringify(guardBaseline));
    view = {running: target.running, inventory, events: project(nativeEvents),
      nativeEventCount: nativeEvents.length, nativeEventsSha256: sha256(JSON.stringify(nativeEvents)),
      guard: {unchanged: guardHash === baselineHash, running: guard.running,
        eventCount: guardEvents.length, baselineEventCount: guardBaseline.length,
        sha256: guardHash, baselineSha256: baselineHash},
      cached: false, snapshotSource: 'signed-native-read', snapshotAt: Date.now()};
  } else {
    assert.ok(lastView, 'native host disappeared before its first observation');
    view = {...lastView, cached: true, snapshotSource: 'last-native-read-plus-observer-journal',
      lastObservedRunning: lastView.running, running: false};
  }
  const rows = await observerRows();
  if (!alive) {
    // Preserve an actual shutdown/cancellation suffix rather than presenting the
    // last successful snapshot as if it came from the now-dead process.
    const bySeq = new Map(view.events.map(event => [event.seq, event]));
    for (const row of rows) if (row.kind === 'event' && row.sessionId === sessionId) bySeq.set(row.event.seq, row.event);
    view.events = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
    const guardJournal = rows.filter(row => row.kind === 'event' && row.sessionId === guardId);
    view.guard = {...view.guard, unchanged: view.guard.unchanged && !guardJournal.some(row =>
      row.event.seq > (guardBaseline.at(-1)?.seq ?? -1)), observedEventCount: guardJournal.length};
  }
  lastView = decorate(view, rows, phase, alive);
  await journal({kind: 'observation', ...lastView});
  return lastView;
}
async function cleanup() {
  const pendingAtQuit = modelView().pending;
  const hostWasAlive = await hostAlive();
  if (pendingAtQuit) errors.push('cleanup:ORIGINAL_TURN_STILL_PENDING');
  if (caseName === 'owned' && hostWasAlive) errors.push('cleanup:OWNED_HOST_NOT_STOPPED_BY_GUI');
  let disposeReturned = false;
  if (host) {
    try {
      await host.shutdown.shutdown(errors.length || modelProblem ? 1 : 0);
      disposeReturned = true;
    } catch (error) { errors.push(errorTag('native-shutdown', error)); }
  }
  if (held) {
    clearTimeout(held.timer);
    if (!held.response.destroyed && !held.response.writableEnded) {
      held.call.abandonedByCleanup = true;
      held.response.destroy();
    }
  }
  if (modelServer?.listening) {
    const closed = new Promise(resolve => modelServer.close(resolve));
    modelServer.closeAllConnections();
    await closed;
    modelClosed = true;
  }
  const rows = await observerRows();
  const observer = observerView(rows);
  const exited = observer.exits.find(row => row.pid === identity?.pid);
  const disposed = observer.disposed.some(row => row.pid === identity?.pid);
  const completed = lastView?.terminal?.reason === 'completed' && lastView?.running === false &&
    lastView?.assistantText === spec.prefix + spec.middle + spec.suffix;
  const wire = assembleWire(rows);
  const promptRpcs = wire.filter(row => row.method === 'session/prompt');
  const eventRows = rows.filter(row => row.kind === 'event');
  const users = eventRows.filter(row => row.event.type === 'user/message' && row.event.source === 'user');
  const replies = eventRows.filter(row => row.event.type === 'assistant/message');
  const starts = eventRows.filter(row => row.event.type === 'turn/start');
  const ends = eventRows.filter(row => row.event.type === 'turn/end');
  const prepared = rows.filter(row => row.kind === 'prepared');
  const frames = rows.filter(row => row.kind === 'frame');
  const frameStarts = frames.filter(row => row.type === 'start');
  const frameEnds = frames.filter(row => row.type === 'end');
  const sideEffectMethods = new Set(['session/cancel', 'session/steer', 'session/enqueue', 'session/fork',
    'session/create', 'session/rename', 'session/delete', 'session/archive', 'commands/execute',
    '$events/result', 'userQuestions/answer']);
  const proof = {
    oneDesktopPrompt: promptRpcs.length === 1 && promptRpcs[0].reader === 'desktop' && promptRpcs[0].status === 200,
    sameRequest: users.length === 1 && users[0].sessionId === sessionId && users[0].event.originalPrompt === true &&
      !!users[0].event.messageId && !!users[0].event.requestId && users[0].event.requestId === promptRpcs[0]?.requestId,
    oneModelRequest: calls.length === 1 && calls[0].sessionId === sessionId && calls[0].originalPromptCount === 1 &&
      !calls[0].unsentDraftReceived && calls[0].toolDefinitions === 0 && calls[0].sentMiddle !== null &&
      calls[0].sentSuffix !== null && calls[0].sentStop !== null && calls[0].finished && calls[0].closed && !calls[0].aborted,
    samePreparation: prepared.length === 1 && prepared[0].routeMatches && prepared[0].sessionId === sessionId &&
      prepared[0].id === calls[0]?.preparationId,
    stableAssistantAttempt: new Set(frames.map(row => row.attempt)).size === 1 &&
      frames.every(row => row.sessionId === sessionId) && frameStarts.length === 1 && frameEnds.length === 1 &&
      frameStarts[0].turn === originalTurn && frameEnds[0].outcome?.kind === 'committed' &&
      frameEnds[0].outcome?.eventType === 'assistant/message' && frameEnds[0].outcome?.seq === replies[0]?.event.seq,
    oneCompletedNativeReply: !!(completed && replies.length === 1 && replies[0].sessionId === sessionId &&
      replies[0].event.exactText && !replies[0].event.interrupted && starts.length === 1 && ends.length === 1 &&
      starts[0].event.turn === originalTurn && ends[0].event.turn === originalTurn && ends[0].event.reason === 'completed' &&
      !eventRows.some(row => row.event.type === 'assistant/attempt')),
    noSideEffects: !eventRows.some(row => row.order > setupObserverOrder &&
      /^(tool|approval|policy|permission|sandbox)\//.test(row.event.type)) &&
      !wire.some(row => row.reader !== 'setup' && (sideEffectMethods.has(row.method) || isPolicyWrite(row.method))),
    guardUnchanged: lastView?.guard?.unchanged === true && !eventRows.some(row => row.sessionId === guardId &&
      row.event.seq > (guardBaseline?.at(-1)?.seq ?? -1)),
  };
  const ok = !!(Object.values(proof).every(Boolean) && !pendingAtQuit && !modelProblem && errors.length === 0 &&
    !rows.some(row => row.kind === 'observer-error') && observer.mounted.length === 1 && disposed &&
    (caseName === 'owned' ? !hostWasAlive && exited?.code === 0 : disposeReturned));
  const result = {bye: true, ok, proof, case: caseName,
    host: {pid: identity?.pid ?? null, mode: caseName === 'owned' ? 'qt-owned-cli' : 'external-native-profile',
      aliveBeforeCleanup: hostWasAlive, disposed, disposeReturned,
      // The external host shares this controller process; its actual exit code
      // is the driver's waitpid result, not a prediction made before returning.
      exitCode: exited?.code ?? null},
    model: {...modelView(), pendingAtQuit}, observer, errors: [...errors], diagnostics: [...diagnostics],
    originalTerminal: lastView?.terminal ?? null,
    finalEvents: rows.filter(row => row.kind === 'event' && row.sessionId === sessionId).map(row => row.event)};
  if (journalPath) await journal({kind: 'shutdown', ...result});
  if (!ok) process.exitCode = 1;
  return result;
}

let input;
try {
  await validateRuntime();
  await startModel();
  await installProfile();
  if (caseName === 'owned') {
    const initial = {ready: true, case: caseName, caseId, providerPid: process.pid, hostReady: false, spec};
    await journal({kind: 'ready', ...initial});
    emit(initial);
  } else {
    const packages = createRequire(pathToFileURL(process.env.GXDE_DSH_CLI));
    const load = id => import(pathToFileURL(packages.resolve(id)).href);
    const [{runProfile}, {loadLayeredEnv}] = await Promise.all([load('@deepseek-ai/dsh/profile-boot'), load('@deepseek-ai/dsh-app-boot')]);
    host = await runProfile({profile: 'web', environment: loadLayeredEnv('f014-window-turn'), patchFiles: [],
      args: ['--no-open', '--host', '127.0.0.1', '--port', '0']});
    if (process.env.F014_DRIVER === 'session_scope.py') {
      host.ctx.webServer.server.on('upgrade', (req, socket) => {
        if (new URL(req.url, 'http://127.0.0.1').pathname !== '/api/remote.mux') return;
        testMuxSockets.add(socket);
        testMuxConnections++;
        socket.once('close', () => testMuxSockets.delete(socket));
      });
    }
    emit(await ready());
  }
  input = createInterface({input: process.stdin, crlfDelay: Infinity});
  for await (const line of input) {
    assert.ok(line.length <= 1024, 'controller command exceeded bounded input');
    const command = JSON.parse(line);
    if (command.op === 'ready') emit(await ready());
    else if (command.op === 'observe') emit(await observe(command.phase));
    else if (command.op === 'interrupt-desktop-follow' || command.op === 'desktop-follow-state') {
      assert.equal(process.env.F014_DRIVER, 'session_scope.py');
      const state = {connections: testMuxConnections, live: testMuxSockets.size};
      if (command.op === 'interrupt-desktop-follow') {
        assert.equal(state.live, 1, 'Expected exactly one desktop mux client on this private host');
        for (const socket of testMuxSockets) socket.destroy();
      }
      emit(state);
    } else if (command.op === 'advance') {
      assert.ok(held, 'original model request is not held');
      middle(held.response, held.call);
      emit({ok: true});
    } else if (command.op === 'release') {
      assert.ok(held, 'original model request is not held');
      suffix(held.response, held.call);
      clearTimeout(held.timer);
      emit({ok: true});
    } else if (command.op === 'quit') {
      emit(await cleanup());
      finished = true;
      break;
    } else throw new Error('unsupported controller operation');
  }
  if (!finished) {
    errors.push('controller:INPUT_ENDED_BEFORE_QUIT');
    await cleanup();
    finished = true;
  }
} catch (error) {
  errors.push(errorTag('controller', error));
  emit({ok: false, ready: false, case: caseName, error: errors.at(-1), errors: [...errors]});
  process.exitCode = 1;
  if (!finished) {
    try { emit(await cleanup()); }
    catch (cleanupError) { emit({bye: true, ok: false, error: errorTag('cleanup', cleanupError)}); }
  }
} finally {
  input?.close();
  process.stdin.pause();
}
