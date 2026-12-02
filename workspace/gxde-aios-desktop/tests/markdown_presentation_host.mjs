// F011 source replay, not fresh inference or a reconstruction of W1's complete history.
// Only this disposable stock DSH Host is seeded; the shipping Qt process receives native APIs.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {readFile, readlink, stat, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {contextHome, startContextHost} from '../../gxde-aios-plugins/test/context-host.mjs';

const stdout = process.stdout.write.bind(process.stdout);
const stderr = process.stderr.write.bind(process.stderr);
const quiet = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
};
// Native diagnostics may contain the disposable authenticated launch URL.
process.stdout.write = quiet;
process.stderr.write = quiet;
const line = value => stdout((typeof value === 'string' ? value : JSON.stringify(value)) + '\n');
const pkgs = createRequire(new URL('../../gxde-aios-plugins/package.json', import.meta.url));
const load = name => import(pathToFileURL(pkgs.resolve(name)).href);
const sha = value => createHash('sha256').update(value).digest('hex');
const codeSha = 'ec221174f4ebbaec16ab81f456774293b8b94fbdadd5689cf01f38085477dfb5';
const expected = {
  normal: ['ffd46eece86023805d5c6b11afa95f4c1f461804aa28143226351bcb7dee7e45', 'completed', 'assistant/message'],
  stopped: ['d11d9f966cb197cd6b6b83c2242a2030eeeed53451b75714ec98dd194b872656', 'aborted', 'assistant/message'],
  error: ['6e5a1f2b5319c438a387ee41564d98c8057352f989c2a2a59eb79d918808d201', 'error', 'assistant/attempt'],
};
const secondaryBlocks = [
  {marker: 'first-only-marker', tail: 'first-tail', code: 'const first = "first-only-marker";  \n// ' + 'first  long  '.repeat(18) + 'first-tail\n'},
  {marker: 'second-only-marker', tail: 'second-tail', code: '\tlet second = "second-only-marker";  \n// ' + 'second  wide  '.repeat(17) + 'second-tail\n'},
];
const secondary = '补充上下标（非 W1）：$x_i^2$。\n\n第一补充代码。\n\n```javascript\n'
  + secondaryBlocks[0].code + '```\n\n第二补充代码。\n\n```javascript\n' + secondaryBlocks[1].code + '```\n\n补充结束。';
const mutation = /\/(?:prompt|cancel|create|delete|rename|fork|edit|retry|regenerate|setModel|setPreset)$/;
let host, stopInference, stage = 'isolation', inferenceRequests = 0;
const wire = [], sessions = {}, receipts = {};

try {
  assert.equal(process.argv[2], process.cwd());
  for (const ns of ['net', 'pid']) {
    assert.ok(process.env['GXDE_MARKDOWN_OUTER_' + ns.toUpperCase()]);
    assert.notEqual(await readlink('/proc/self/ns/' + ns), process.env['GXDE_MARKDOWN_OUTER_' + ns.toUpperCase()]);
  }
  assert.equal((await stat(process.cwd())).mode & 0o077, 0);
  const isolation = await contextHome();
  const fixtureDir = resolve(process.env.GXDE_MARKDOWN_FIXTURE_DIR);
  stage = 'retained-source';
  for (const [key, [sourceHash, terminal, settlement]] of Object.entries(expected)) {
    const bytes = await readFile(join(fixtureDir, key, 'run.json'));
    const value = JSON.parse(bytes);
    assert.equal(value.case, key);
    assert.equal(value.host, 'DSH 0.2.2-rc.1');
    assert.equal(value.sourceSha256, sourceHash);
    assert.equal(sha(value.source), sourceHash);
    assert.equal(Buffer.byteLength(value.source), value.sourceBytes);
    assert.equal(value.logicalChunks.join(''), value.source);
    assert.equal(value.nativeTerminal.reason, terminal);
    assert.equal(value.nativeSettlement.length, 1);
    assert.equal(value.nativeSettlement[0].type, settlement);
    assert.equal(value.nativeSettlement[0].recordedDeltas.join(''), value.source);
    if (key !== 'error') assert.equal(value.nativeSettlement[0].committedText, value.source);
    else assert.equal(value.nativeSettlement[0].committedText, null);
    receipts[key] = {value, fileSha256: sha(bytes)};
  }
  assert.equal(sha(receipts.normal.value.codeSource), codeSha);
  assert.equal(receipts.normal.value.codeSourceSha256, codeSha);
  assert.equal(receipts.normal.value.sourceBytes, 428);
  assert.equal(receipts.stopped.value.nativeSettlement[0].interrupted, true);
  assert.equal(receipts.stopped.value.nativeTerminal.cause, 'user');
  assert.equal(receipts.error.value.nativeTerminal.errorCode, 'PI_AI_ERROR');
  assert.equal(receipts.error.value.nativeTerminal.errorMessage, 'Provider finish_reason: content_filter');

  stage = 'stock-storage';
  const [{Context}, {default: Storage}, storageJson, storageDomain, {workspaceDomainSpec}, {AssistantStreamAccumulator}] = await Promise.all([
    load('@deepseek-ai/cordis'), load('@deepseek-ai/dsh-storage'), load('@deepseek-ai/dsh-storage-json'),
    load('@deepseek-ai/dsh-storage-domain'), load('@deepseek-ai/dsh-workspace'), load('@deepseek-ai/dsh-llm'),
  ]);
  const version = JSON.parse(await readFile(pkgs.resolve('@deepseek-ai/dsh-api-session-controller/package.json'))).version;
  assert.equal(version, '0.2.2-rc.1');
  const hostId = 'f011-replay-' + randomUUID(), workspaceId = 'workspace-' + randomUUID();
  const storageRoot = join(isolation.home, 'dsh', 'storages');
  // Identity/timestamps are explicitly replay scaffolding, never new W1 receipts.
  const timestamp = Date.now(), seedContext = new Context(), fibers = [];
  try {
    fibers.push(await seedContext.plugin(Storage));
    fibers.push(await seedContext.plugin(storageJson, {root: storageRoot}));
    fibers.push(await seedContext.plugin(storageDomain, {backend: 'json'}));
    const domain = await seedContext.storageDomain.open(workspaceDomainSpec);
    try {
      const iso = new Date(timestamp).toISOString();
      await domain.table('workspaces').put(workspaceId, {path: isolation.workspace, title: 'F011 retained-source replay',
        sessionIds: [], createdAt: iso, updatedAt: iso});
      await domain.global.set({initialized: true, workspaceIds: [workspaceId], archivedSessionIds: [], pinnedSessionIds: []});
    } finally { await domain.close(); }
  } finally { for (const fiber of fibers.reverse()) await fiber.dispose(); }
  host = await startContextHost({...isolation, workspaceConfig: {hostId}, patches: [
    {id: 'storage-json', config: {root: storageRoot}}, {id: 'credentials', config: {watch: false}},
  ]});
  const {ctx} = host;
  stopInference = ctx.on('llm/stream', () => {
    inferenceRequests++;
    throw new Error('F011 source replay forbids inference');
  });
  const workspace = ctx.workspaceRegistry.get(workspaceId);
  assert.ok(workspace && workspace.path === isolation.workspace);
  ctx.on('connection/request', (request, response, next) => {
    const path = new URL(request.url, 'http://127.0.0.1').pathname;
    if (path.startsWith('/api/')) wire.push({path, method: request.method, response,
      observation: request.headers['x-f011-source-observer'] === '1' ? 'read-only fixture observer' : 'shipping Qt native client'});
    return next();
  });

  stage = 'source-projection';
  for (const key of [...Object.keys(expected), 'secondary']) {
    const retained = receipts[key]?.value;
    const source = retained?.source ?? secondary;
    const original = retained?.nativeSettlement[0];
    const terminal = retained?.nativeTerminal ?? {seq: 5, type: 'turn/end', turn: 1, reason: 'completed', cause: null, errorCode: null, errorMessage: null};
    const settlement = original ?? {seq: 3, type: 'assistant/message', turn: 1, step: 1, committedText: source,
      interrupted: false, recordedDeltas: [source]};
    const seed = Array.from({length: terminal.seq + 1}, (_, seq) => ({seq, time: timestamp + seq,
      type: 'plugin:f011-replay/omitted-history', ignorable: true,
      data: {origin: 'explicit replay scaffolding', reason: 'The original event was not retained; no historical action claimed'}}));
    const place = (seq, type, data, surface = false) => {
      assert.equal(seed[seq].type, 'plugin:f011-replay/omitted-history');
      seed[seq] = {seq, time: timestamp + seq, type, data, ...(surface ? {surfaceOp: 'append'} : {})};
    };
    place(settlement.seq - 2, 'turn/start', {turn: settlement.turn});
    place(settlement.seq - 1, 'step/start', {turn: settlement.turn, step: settlement.step});
    const accumulator = new AssistantStreamAccumulator();
    for (const [index, text] of settlement.recordedDeltas.entries()) {
      accumulator.push({time: timestamp + index, chunk: {type: 'text-delta', index: 0, text}});
    }
    const data = {turn: settlement.turn, step: settlement.step, stream: accumulator.snapshot()};
    if (settlement.type === 'assistant/message') {
      data.message = {id: 'f011-source-replay-' + randomUUID(), role: 'assistant',
        source: {kind: 'model', provider: 'f011-source-replay', model: 'not-a-new-inference'}, content: [{type: 'text', text: source}]};
      if (settlement.interrupted) data.interrupted = true;
    }
    place(settlement.seq, settlement.type, data, settlement.type === 'assistant/message');
    place(terminal.seq - 1, 'step/end', {turn: settlement.turn, step: settlement.step});
    const reason = {kind: terminal.reason};
    if (terminal.cause) reason.reason = {kind: terminal.cause};
    if (terminal.errorCode) reason.error = {code: terminal.errorCode, message: terminal.errorMessage};
    place(terminal.seq, 'turn/end', {turn: terminal.turn, reason});
    const id = 'session-' + randomUUID();
    const title = key === 'secondary' ? 'F011 secondary super-sub fixture (not W1)' : 'F011 W1 ' + key + ' source replay';
    const session = ctx.sessions.create(id, {seed, meta: {cwd: isolation.workspace, createdAt: timestamp, isSeeded: false}});
    ctx.sessionTitle.rename(session, title);
    await ctx.sessions.flush(session);
    await workspace.attachSession(id);
    sessions[key] = {id, title, source, sourceSha256: sha(source), retainedSessionId: retained?.sessionId ?? null,
      originalReceiptSha256: receipts[key]?.fileSha256 ?? null, expectedTerminal: terminal,
      expectedSettlement: settlement, baseline: sha(JSON.stringify(session.snapshotEvents()))};
  }

  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const origin = new URL(launchUrl).origin;
  const login = await fetch(launchUrl, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie);
  await login.body?.cancel();
  async function historyOf(sessionId) {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/session/events', origin), {method: 'POST', redirect: 'error',
      signal: AbortSignal.timeout(5000), headers: {cookie, 'content-type': 'application/json', 'x-f011-source-observer': '1'},
      body: JSON.stringify({type: 'client-request', method: 'session/events', rpcId,
        payload: {args: {request: {address: {kind: 'session', sessionId}, maxMessages: 100}}}})});
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response');
    assert.equal(frame.rpcId, rpcId);
    assert.equal(frame.result.ok, true);
    return frame.result.value;
  }

  const provenance = {
    mode: 'retained-source-replay', originalCompleteHistoryAvailable: false, freshInference: false,
    nativeRoute: 'stock SessionStore.create / Workspace.attachSession / session/events and shipping Qt session/follow',
    preserved: ['W1 raw source bytes', 'logical delta text and order', 'settlement type/seq/turn/step/interrupted',
      'turn/end seq/turn/reason/cause/errorCode/errorMessage'],
    scaffold: ['fresh host/workspace/session/message identities', 'private cwd and titles', 'timestamps',
      'omitted-history gap events', 'turn/start and step brackets', 'model source metadata', 'packed stream timing'],
    absent: ['new send/stop actions', 'new provider requests', 'original complete native history', 'original timing'],
    secondary: {source: secondary, origin: 'explicit non-W1 superscript/subscript fixture', inferred: false},
  };
  async function observe() {
    const observed = {};
    for (const [key, spec] of Object.entries(sessions)) {
      const session = ctx.sessions.get(spec.id);
      assert.equal(sha(JSON.stringify(session.snapshotEvents())), spec.baseline, 'UI observation changed replay history');
      const history = await historyOf(spec.id);
      assert.equal(history.hasMore, false);
      const events = history.records.map(record => record.event);
      assert.equal(events.filter(event => event.type === 'user/message' || event.type === 'tool/call').length, 0);
      const terminal = events.filter(event => event.type === 'turn/end');
      const settlements = events.filter(event => event.type === 'assistant/message' || event.type === 'assistant/attempt');
      assert.equal(terminal.length, 1); assert.equal(settlements.length, 1);
      assert.equal(terminal[0].data.reason.kind, spec.expectedTerminal.reason);
      assert.equal(settlements[0].type, spec.expectedSettlement.type);
      const actual = settlements[0].data;
      const recorded = actual.stream.flatMap(record => record.type === 'text-chunks' ? record.texts : []);
      assert.deepEqual(recorded, spec.expectedSettlement.recordedDeltas);
      assert.equal(actual.interrupted === true, spec.expectedSettlement.interrupted);
      if (actual.message) assert.equal(actual.message.content.map(part => part.text).join(''), spec.source);
      observed[key] = {id: spec.id, sourceSha256: spec.sourceSha256, unchanged: true,
        terminal: terminal[0], settlement: settlements[0], userMessages: 0, toolCalls: 0};
    }
    const calls = wire.map(({path, method, response, observation}) => ({path, method,
      status: response.headersSent ? response.statusCode : null, observation}));
    assert.equal(calls.filter(call => mutation.test(call.path)).length, 0);
    assert.equal(inferenceRequests, 0);
    assert.equal(host.network.blocked, 0);
    return {sessions: observed, wire: calls, inferenceRequests, blockedNetworkOperations: host.network.blocked,
      mutationRequests: 0, provenance, dsh: version, node: process.version};
  }
  stage = 'ready';
  const ready = {launchUrl,
    sessions: Object.fromEntries(Object.entries(sessions).map(([key, {baseline, expectedSettlement, ...value}]) => [key, value])),
    code: receipts.normal.value.codeSource, codeSha256: codeSha, secondaryBlocks, provenance};
  await observe();
  await writeFile(join(isolation.home, 'ready.json'), JSON.stringify(ready), {mode: 0o600, flag: 'wx'});
  line('READY');
  for await (const command of createInterface({input: process.stdin})) {
    if (command === 'quit') break;
    assert.equal(command, 'observe');
    stage = 'observation';
    const value = JSON.stringify(await observe());
    assert.ok(Buffer.byteLength(value) < 262144);
    line(value);
    stage = 'ready';
  }
} catch (error) {
  const kind = /^[A-Za-z0-9_]+$/.test(error?.name ?? '') ? error.name : 'Error';
  stderr('MARKDOWN_HOST_FAILED ' + stage + ' ' + kind + '\n');
  process.exitCode = 1;
} finally {
  const code = process.exitCode ?? 0;
  try { stopInference?.(); await host?.close(); }
  finally { process.stdout.write = stdout; process.stderr.write = stderr; process.exitCode = code; }
}
