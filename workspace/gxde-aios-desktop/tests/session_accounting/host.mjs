// Native accounting witness for the installed web recipe. Run only in the private seat.
// The loopback owns HTTP replies, never Session events, projections, or an LLM adapter.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createReadStream } from 'node:fs';
import { mkdir, readFile, readlink, realpath, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';

// The one readiness URL is IPC for the window driver, not a receipt or a log.
const emit = process.stdout.write.bind(process.stdout);
for (const stream of [process.stdout, process.stderr]) stream.write = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding(); else callback?.();
  return true;
};
const line = value => new Promise((resolve, reject) =>
  emit(JSON.stringify(value) + '\n', error => error ? reject(error) : resolve()));
const hash = value => createHash('sha256').update(value).digest('hex');
const text = content => typeof content === 'string' ? content :
  (content ?? []).filter(part => part.type === 'text').map(part => part.text).join('');
const has = (value, key) => value != null && Object.hasOwn(value, key);
const keys = value => value == null ? [] : Object.keys(value).sort();

async function fingerprint(module, path) {
  const digest = createHash('sha256');
  let bytes = 0;
  for await (const chunk of createReadStream(path)) { digest.update(chunk); bytes += chunk.length; }
  return { module, bytes, sha256: digest.digest('hex') };
}

const reconnect = process.env.GXDE_ACCOUNTING_SCENARIO === 'reconnect';
const provider = 'f088-accounting-local', model = 'accounting-explicit', capacity = 262144;
const titles = { A: 'Accounting A', B: 'Accounting B' }, ids = {};
const secret = randomUUID(), credential = 'GXDE_ACCEPTANCE_ACCOUNTING';
const overlay = '/work/host/accounting.patch.json';
// These prices are deliberately synthetic HTTP metadata, NOT configured model rates,
// a native Session cost, a provider bill, or evidence of native multicurrency support.
const cases = new Map(reconnect ? [
  ['F081 A measured', { session: 'A', usage: { prompt_tokens: 160, completion_tokens: 12,
    total_tokens: 172, prompt_tokens_details: { cached_tokens: 24, cache_write_tokens: 8 }, cost: 0.31, currency: 'USD' } }],
  ['F081 B missing', { session: 'B', usage: null }],
  ['F081 B measured', { session: 'B', usage: { prompt_tokens: 77, completion_tokens: 7,
    total_tokens: 84, prompt_tokens_details: { cached_tokens: 9, cache_write_tokens: 5 }, cost: 0.47, currency: 'EUR' } }],
] : [
  ['F088 A one', { session: 'A', usage: { prompt_tokens: 120, completion_tokens: 16,
    total_tokens: 136, prompt_tokens_details: { cached_tokens: 0, cache_write_tokens: 0 }, cost: 0.12, currency: 'USD' } }],
  ['F088 A two', { session: 'A', usage: { prompt_tokens: 240, completion_tokens: 24,
    total_tokens: 264, prompt_tokens_details: { cached_tokens: 0, cache_write_tokens: 0 }, cost: 0.34, currency: 'EUR' } }],
  ['F088 B missing', { session: 'B', usage: null }],
  ['F088 B zero', { session: 'B', usage: { prompt_tokens: 0, completion_tokens: 0,
    total_tokens: 0, prompt_tokens_details: { cached_tokens: 0, cache_write_tokens: 0 } } }],
  ['F088 B unpriced', { session: 'B', usage: { prompt_tokens: 32, completion_tokens: 4,
    total_tokens: 36, prompt_tokens_details: { cached_tokens: 0, cache_write_tokens: 0 } } }],
]);
const receipts = [], prompts = [];
let balancePanelQueries = 0, loginWalletQueries = 0, failure = null, phase = 'isolation';
let server, host, rpc, input, provenance, reconnectObserver;
let overlayCreated = false, readPosition = 0;

function observedError(error) {
  // Never publish exception messages, request headers, profiles, paths, or URLs.
  const names = ['AssertionError', 'AbortError', 'TimeoutError', 'SyntaxError', 'TypeError'];
  return { phase, code: names.includes(error?.name) ? error.name : 'fixture-failure',
    line: Number(error?.stack?.match(/host\.mjs:(\d+)/)?.[1]) || null };
}

async function receive(request, response) {
  assert.equal(request.socket.remoteAddress, '127.0.0.1');
  assert.equal(request.headers.authorization === 'Bearer ' + secret, true);
  assert.equal(request.headers.cookie, undefined);
  if (request.method === 'GET' && request.url === '/v1/models') {
    response.writeHead(200, { 'content-type': 'application/json' })
      .end(JSON.stringify({ data: [{ id: model }] }));
    return;
  }
  assert.equal(request.method, 'POST');
  assert.equal(request.url, '/v1/chat/completions');
  let size = 0;
  const chunks = [];
  for await (const chunk of request) {
    size += chunk.length;
    assert.ok(size <= 1024 * 1024);
    chunks.push(chunk);
  }
  const raw = Buffer.concat(chunks, size), body = JSON.parse(raw);
  assert.equal(raw.includes(secret), false);
  assert.equal(body.model, model);
  assert.equal(body.stream, true);
  const userMessages = body.messages.filter(message => message.role === 'user').map(message => text(message.content));
  const pending = prompts.filter(prompt => !receipts.some(receipt => receipt.tag === prompt.tag)
    && userMessages.some(message => message.split('\n').some(part => part.trim() === prompt.tag)));
  assert.equal(pending.length, 1, 'unattributed HTTP request');
  const { tag, sessionId, requestId } = pending[0], sample = cases.get(tag);
  assert.equal(sessionId, ids[sample.session]);
  const sourceId = 'owned-accounting-' + (receipts.length + 1);
  const event = (delta, finish_reason, usage) => 'data: ' + JSON.stringify({
    id: sourceId, object: 'chat.completion.chunk',
    created: 1700000000, model: body.model, choices: [{ index: 0, delta, finish_reason }],
    ...(usage === null ? {} : { usage }),
  }) + '\n\n';
  const wire = Buffer.from(event({ role: 'assistant', content: 'Ack ' + tag }, null, null)
    + event({}, 'stop', sample.usage) + 'data: [DONE]\n\n');
  // Read the serialized frames that are passed unchanged to end(), not the case declaration.
  const frames = wire.toString('utf8').split('\n\n').filter(frame => frame && frame !== 'data: [DONE]')
    .map(frame => JSON.parse(frame.slice('data: '.length)));
  const terminal = frames.at(-1), usage = has(terminal, 'usage') ? terminal.usage : null;
  assert.ok(frames.every(frame => frame.id === sourceId));
  const row = {
    tag, sessionId, requestId, sourceId: terminal.id, model: terminal.model, usage,
    usageFieldPresent: has(terminal, 'usage'), usageFramePresence: frames.map(frame => has(frame, 'usage')),
    costFieldPresent: has(usage, 'cost'), currencyFieldPresent: has(usage, 'currency'),
    reportedAmount: usage?.cost ?? null, reportedCurrency: usage?.currency ?? null,
    endpointMoneyScope: has(usage, 'cost') || has(usage, 'currency') ? 'synthetic-endpoint-only' : null,
    requestSha256: hash(raw), requestBytes: size, responseSha256: hash(wire), responseBytes: wire.length,
    responseFrameCount: frames.length, status: null, finished: false,
  };
  receipts.push(row);
  const finished = once(response, 'finish', { signal: AbortSignal.timeout(6000) });
  response.writeHead(200, { 'content-type': 'text/event-stream' }).end(wire);
  await finished;
  row.status = response.statusCode;
  row.finished = response.writableFinished;
  assert.equal(row.finished, true);
}

// Passive wire observation only: the stock HTTP handler still parses and executes
// every request. Reading/opening the wallet is not a query; only its native action is.
function observeDesktop(request, response) {
  const path = request.url?.split('?', 1)[0];
  if (request.method !== 'POST') return;
  if (path === '/api/account/getBalance') { loginWalletQueries++; return; }
  if (path !== '/api/session/prompt' && path !== '/dsh-go/v1/invoke') return;
  const chunks = [];
  let size = 0, row;
  request.on('data', chunk => {
    size += chunk.length;
    if (size <= 1024 * 1024) chunks.push(chunk);
  });
  request.once('end', () => {
    try {
      assert.ok(size <= 1024 * 1024);
      const frame = JSON.parse(Buffer.concat(chunks, size));
      if (path === '/dsh-go/v1/invoke') {
        if (frame.pkg === 'gxde-plugin-balance' && frame.id === 'balance'
            && frame.surface === 'panel' && frame.action === 'query') balancePanelQueries++;
        return;
      }
      assert.equal(frame.method, 'session/prompt');
      const prompt = frame.payload.args.request, tag = text(prompt.content), sample = cases.get(tag);
      assert.ok(sample, 'unexpected desktop prompt');
      assert.equal(prompt.sessionId, ids[sample.session]);
      assert.equal(typeof prompt.requestId, 'string');
      assert.equal(prompts.some(previous => previous.tag === tag || previous.requestId === prompt.requestId), false);
      row = { requestId: prompt.requestId, sessionId: prompt.sessionId, tag, status: null };
      prompts.push(row);
    } catch (error) {
      failure ??= observedError(error);
    }
  });
  response.once('finish', () => { if (row) row.status = response.statusCode; });
}

function observedUser(event, sessionId) {
  if (!event) return null;
  const tag = text(event.data.content), sample = cases.get(tag);
  assert.ok(sample, 'unexpected native user message');
  assert.equal(sessionId, ids[sample.session]);
  const id = event.data.source.rpcId;
  assert.ok(prompts.some(prompt => prompt.requestId === id && prompt.sessionId === sessionId && prompt.tag === tag));
  return { id, tag };
}

function cutEvents(cut, page) {
  assert.equal(page.cursor, cut.asOfSeq);
  assert.equal(page.hasMore, false);
  const events = page.records.filter(record => record.type === 'event').map(record => record.event);
  assert.ok(events.every((event, index) => Number.isSafeInteger(event.seq) && event.seq <= cut.asOfSeq
    && (index === 0 || event.seq > events[index - 1].seq)));
  if (reconnect) {
    assert.ok(has(cut.values, 'tokenUsage'), 'native tokenUsage projection missing');
    assert.ok(has(cut.values, 'sessionStats'), 'native sessionStats projection missing');
  }
  return events;
}

async function nativeCut(sessionId) {
  for (let attempt = 0; attempt < 4; attempt++) {
    const cut = await rpc('session/projections', { request: { sessionId } });
    assert.equal(cut?.kind, 'sequenced');
    const page = await rpc('session/events', { request: {
      address: { kind: 'session', sessionId }, throughSeq: cut.asOfSeq, maxMessages: 128,
    } });
    const after = await rpc('session/projections', { request: { sessionId } });
    assert.equal(after?.kind, 'sequenced');
    // Retry only a moving native cut; exhaustion is a failure, never a synthetic snapshot.
    if (cut.asOfSeq !== after.asOfSeq || page.cursor !== cut.asOfSeq) continue;
    return { cut, page, events: cutEvents(cut, page), afterSeq: after.asOfSeq };
  }
  assert.fail('native projection/event cut did not stabilize');
}

function sessionSnapshot(sessionId, { cut, page, events, afterSeq, maxMessages = 128 }, position) {
  const last = type => events.findLast(event => event.type === type);
  const assistant = last('assistant/message'), context = last('request/context');
  const users = events.filter(event => event.type === 'user/message' && event.data.source?.kind === 'user');
  const lastUser = observedUser(users.at(-1), sessionId);
  const assistantUser = observedUser(users.findLast(event => assistant && event.seq < assistant.seq), sessionId);
  const usage = assistant?.data.usage ?? null, values = cut.values;
  const answer = assistant ? text(assistant.data.message.content) : null;
  // Read only the persisted response identifier, never publish the replay envelope.
  const nativeResponseId = assistant?.data.message.source?.replayState?.response?.responseId ?? null;
  if (assistant) assert.equal(answer, 'Ack ' + assistantUser?.tag);
  const receipt = assistantUser && receipts.find(row => row.tag === assistantUser.tag);
  if (assistant) {
    assert.ok(receipt, 'native assistant has no owned endpoint receipt');
    assert.equal(receipt.sessionId, sessionId);
    assert.equal(receipt.requestId, assistantUser.id);
    assert.equal(nativeResponseId, receipt.sourceId, 'HTTP/native response ID mismatch');
  }
  let countsMatch = null, countComparisons = null, records;
  if (receipt?.finished && receipt.usage !== null && assistant) {
    if (reconnect) {
      const wire = receipt.usage, details = wire.prompt_tokens_details;
      countComparisons = {
        uncachedInputTokens: usage?.inputTokens === wire.prompt_tokens - details.cached_tokens - details.cache_write_tokens,
        cacheReadTokens: usage?.cacheReadTokens === details.cached_tokens,
        cacheWriteTokens: usage?.cacheWriteTokens === details.cache_write_tokens,
        outputTokens: usage?.outputTokens === wire.completion_tokens,
        totalTokens: usage?.totalTokens === wire.total_tokens,
      };
      countsMatch = Object.values(countComparisons).every(Boolean);
    } else {
      countsMatch = usage !== null && usage.inputTokens === receipt.usage.prompt_tokens
        && usage.outputTokens === receipt.usage.completion_tokens && usage.totalTokens === receipt.usage.total_tokens;
    }
    assert.equal(countsMatch, true, 'HTTP/native token mismatch');
  }
  if (reconnect) {
    records = [];
    let user, steps = 0, turns = 0, previousTurn;
    for (const event of events) {
      if (event.type === 'user/message' && event.data.source?.kind === 'user') {
        user = observedUser(event, sessionId);
        records.push({ type: event.type, seq: event.seq, tag: user.tag, requestId: user.id });
      } else if (event.type === 'assistant/message') {
        assert.ok(user);
        const responseId = event.data.message.source?.replayState?.response?.responseId ?? null;
        assert.equal(text(event.data.message.content), 'Ack ' + user.tag);
        assert.equal(responseId, receipts.find(row => row.requestId === user.id)?.sourceId);
        records.push({ type: event.type, seq: event.seq, tag: user.tag, requestId: user.id,
          responseId, usage: event.data.usage ?? null });
      } else if (event.type === 'step/end') {
        steps++;
        if (previousTurn !== event.data.turn) turns++;
        previousTurn = event.data.turn;
      }
    }
    assert.ok(records.length <= cases.size * 2);
    assert.equal(values.sessionStats.steps, steps);
    assert.equal(values.sessionStats.turns, turns);
    if (last('turn/end')) assert.ok(steps > 0 && turns > 0);
  }
  // These are original native projections, not a fold or estimate rebuilt by this observer.
  // Stock mapUsage may normalize missing and explicit all-zero usage identically.
  return {
    sessionId, usage, seq: assistant?.seq ?? null, tokenUsage: values.tokenUsage ?? null,
    sessionStats: values.sessionStats ?? null,
    ...(reconnect ? { requestId: assistantUser?.id ?? null, responseId: nativeResponseId, records } : {}),
    cost: values.cost ?? null, contextWindow: context?.data.contextWindow ?? null,
    contextPressure: values.contextPressure ?? null, contextBreakdown: values.contextBreakdown ?? null,
    moneyScopes: {
      upstreamReported: receipt ? { sourceId: receipt.sourceId, scope: receipt.endpointMoneyScope,
        amountFieldPresent: receipt.costFieldPresent, amount: receipt.reportedAmount,
        currencyFieldPresent: receipt.currencyFieldPresent, currency: receipt.reportedCurrency } : null,
      forwardedNative: { costFieldPresent: has(usage, 'cost'), cost: usage?.cost ?? null,
        currencyFieldPresent: has(usage, 'currency'), currency: usage?.currency ?? null },
      localEstimate: { computedByObserver: false, sdkValueObserved: false, amount: null, currency: null },
    },
    end: last('turn/end')?.data.reason.kind ?? null, answer, lastUser,
    turns: events.filter(event => event.type === 'turn/end').length,
    provenance: {
      readPosition: position, asOfSeq: cut.asOfSeq, eventCursor: page.cursor,
      ...(reconnect ? { source: position === null ? 'session/follow.snapshot' : 'session/projections+session/events' } : {}),
      projectionBeforeSeq: cut.asOfSeq, projectionAfterSeq: afterSeq,
      eventFirstSeq: events[0]?.seq ?? null, eventLastSeq: events.at(-1)?.seq ?? null,
      eventRecordCount: page.records.length, eventHasMore: page.hasMore,
      eventThroughSeq: cut.asOfSeq, eventMaxMessages: maxMessages,
      assistantUsagePresent: has(assistant?.data, 'usage'), assistantUsageKeys: keys(usage),
      tokenUsagePresent: has(values, 'tokenUsage'), costPresent: has(values, 'cost'),
      sessionStatsPresent: has(values, 'sessionStats'),
      contextPressurePresent: has(values, 'contextPressure'), contextBreakdownPresent: has(values, 'contextBreakdown'),
      requestContextSeq: context?.seq ?? null, contextWindowPresent: has(context?.data, 'contextWindow'),
      nativeUsageHasCost: has(usage, 'cost'), nativeUsageHasCurrency: has(usage, 'currency'),
      comparison: assistantUser ? { tag: assistantUser.tag, requestId: assistantUser.id,
        sessionId, sourceId: nativeResponseId, endpointSourceId: receipt?.sourceId ?? null, assistantSeq: assistant.seq,
        endpointUsagePresent: receipt?.usageFieldPresent ?? null,
        endpointMoneyScope: receipt?.endpointMoneyScope ?? null, countsMatch,
        ...(reconnect ? { countComparisons } : {}) } : null,
    },
  };
}

async function snapshot() {
  const sessions = {}, position = ++readPosition;
  for (const [key, sessionId] of Object.entries(ids)) {
    sessions[key] = sessionSnapshot(sessionId, await nativeCut(sessionId), position);
  }
  return { readPosition: position, sessions, receipts, prompts,
    ...(reconnect ? { connections: reconnectObserver.connections } : {}),
    walletQueries: balancePanelQueries + loginWalletQueries,
    balancePanelQueries, loginWalletQueries, failure, provenance };
}

async function main() {
  assert.equal(process.cwd(), '/work/host');
  assert.equal(process.env.DSH_HOME, '/work/host/dsh');
  assert.equal(process.env.DSH_AGENTS_HOME, '/work/host/agents');
  assert.equal(process.env.DSH_TELEMETRY_DISABLED, '1');
  assert.equal(process.env.OTEL_SDK_DISABLED, 'true');
  for (const namespace of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + namespace.toUpperCase()];
    assert.match(outer ?? '', new RegExp('^' + namespace + ':\\[\\d+\\]$'));
    assert.notEqual(await readlink('/proc/self/ns/' + namespace), outer);
  }
  process.umask(0o077);
  server = createServer((request, response) => receive(request, response).catch(error => {
    failure ??= observedError(error);
    if (!response.headersSent) response.writeHead(400);
    response.end();
  }));
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = 'http://127.0.0.1:' + server.address().port;
  await writeFile(overlay, JSON.stringify([
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm',
      'session-title-first-prompt-llm', 'session-title-all-prompts'].map(id => ({ id, disabled: true })),
    { id: 'llm-pi-ai', config: { providers: { [provider]: {
      displayName: 'Accounting lab', api: 'openai-completions', baseURL: origin + '/v1', apiKeyEnv: credential,
      timeoutMs: 6000, retryPolicy: { mode: 'normal', maxRetries: 0 },
      models: [{ id: model, name: 'Accounting explicit', input: ['text'], reasoningEfforts: false,
        maxTokens: 128, contextWindow: capacity }],
    } } } },
    { id: 'agent-default-model', config: { provider, model } },
  ]), { mode: 0o600 });
  overlayCreated = true;
  phase = 'managed-start';
  const inputBytes = await readFile('/receipts/inputs.sha256');
  const scopeBytes = await readFile('/receipts/input-scope.json');
  const sources = [];
  for (const entry of inputBytes.toString('utf8').trimEnd().split('\n')) {
    const match = /^([a-f0-9]{64})  ([A-Za-z0-9@._/-]+)$/.exec(entry);
    assert.ok(match);
    const [, expected, module] = match;
    assert.ok(!module.startsWith('/') && !module.split('/').includes('..'));
    const path = module.startsWith('runtime/') ? '/' + module
      : module === 'desktop.elf' ? '/app/desktop'
      : module === 'sdk-manifest.json' ? '/kit/share/gxtk7/sdk-manifest.json' : '/tests/' + module;
    const source = await fingerprint(module, path);
    assert.equal(source.sha256, expected, 'selected input changed before native startup');
    sources.push(source);
  }
  if (reconnect) {
    const required = [
      'session_accounting/reconnect-host.mjs',
      ...['dsh-api-gateway', 'dsh-api-session-controller', 'dsh-host-webserver', 'dsh-session-stats']
        .map(name => 'runtime/node_modules/@deepseek-ai/' + name + '/lib/index.js'),
      'runtime/node_modules/@deepseek-ai/dsh-api-gateway/lib/types/stream-protocol.js',
      'runtime/node_modules/@deepseek-ai/dsh-session-stats/package.json',
      'runtime/node_modules/ws/package.json',
      ...['constants', 'websocket', 'websocket-server'].map(name => 'runtime/node_modules/ws/lib/' + name + '.js'),
    ];
    assert.ok(required.every(module => sources.some(source => source.module === module)), 'reconnect source fingerprint missing');
  }
  const manifest = JSON.parse(await readFile('/runtime/gxde-host-runtime.json'));
  assert.equal(manifest.entry, 'scripts/start-host.mjs');
  assert.equal(manifest.node, 'node_modules/node/bin/node');
  assert.equal(await realpath(process.execPath), await realpath('/runtime/' + manifest.node));
  assert.equal(process.versions.node, manifest.versions.node);
  if (reconnect) assert.equal(manifest.versions['@deepseek-ai/dsh'], '0.2.2-rc.1');
  const packageVersions = {};
  for (const name of ['@deepseek-ai/dsh-llm-pi-ai', '@deepseek-ai/dsh-token-meter', '@earendil-works/pi-ai',
    ...(reconnect ? ['@deepseek-ai/dsh-session-stats', 'ws'] : [])]) {
    const pkg = JSON.parse(await readFile('/runtime/node_modules/' + name + '/package.json'));
    assert.equal(pkg.name, name);
    packageVersions[name] = pkg.version;
  }
  provenance = {
    sources, inputScope: JSON.parse(scopeBytes), inputScopeSha256: hash(scopeBytes), inputsSha256: hash(inputBytes),
    dshVersion: manifest.versions['@deepseek-ai/dsh'], packageVersions, nodeVersion: process.versions.node,
    runtimeSelection: 'explicit PACKAGED_HOST runner argument; exact selected files rechecked before import',
    configuredTariff: false,
    sourceProvenance: {
      observer: 'session_accounting/host.mjs', runner: 'session_accounting/run-isolated.sh',
      nativeUsage: { module: 'runtime/node_modules/@deepseek-ai/dsh-llm-pi-ai/lib/index.js', symbol: 'mapUsage' },
      nativeReplay: { module: 'runtime/node_modules/@deepseek-ai/dsh-llm-pi-ai/lib/index.js', symbol: 'toPiReplayState' },
      nativeSettlement: { module: 'runtime/node_modules/@deepseek-ai/dsh-agent-loop/lib/index.js', event: 'assistant/message' },
      sdkResponse: { module: 'runtime/node_modules/@earendil-works/pi-ai/dist/api/openai-completions.js', symbol: 'parseChunkUsage' },
      sdkEstimate: { module: 'runtime/node_modules/@earendil-works/pi-ai/dist/models.js', symbol: 'calculateCost' },
      nativeProjections: { module: 'runtime/node_modules/@deepseek-ai/dsh-token-meter/lib/index.js',
        keys: ['tokenUsage', 'contextPressure', 'contextBreakdown'] },
      ...(reconnect ? {
        nativeSessionStats: { module: 'runtime/node_modules/@deepseek-ai/dsh-session-stats/lib/index.js', key: 'sessionStats' },
        nativeFollow: { module: 'runtime/node_modules/@deepseek-ai/dsh-api-session-controller/lib/index.js', symbol: 'WebController.follow' },
        connectionObserver: { module: 'session_accounting/reconnect-host.mjs',
          parser: 'runtime/node_modules/@deepseek-ai/dsh-api-gateway/lib/types/stream-protocol.js',
          authority: 'stock upgrade/socket close and ws message/successful send callback; no observer-owned follow' },
      } : {}),
    },
    nativeUsage: 'session/events.records[*].event(type=assistant/message).data.usage',
    nativeSequence: 'session/events.records[*].event(type=assistant/message).seq',
    nativeResponseId: 'session/events.records[*].event(type=assistant/message).data.message.source.replayState.response.responseId; scalar only',
    nativeTokenUsage: 'session/projections.values.tokenUsage', nativeCost: 'session/projections.values.cost',
    ...(reconnect ? { nativeSessionStats: 'session/projections.values.sessionStats; unchanged official whole-log projection',
      followSnapshotBoundary: 'original delivered session/follow snapshot only; cursor equals projections.asOfSeq; no second projection read',
      connectionBoundary: 'at most 8 real sockets and 32 follow opens; one sanitized opening snapshot per follow; cancel is a client request, closedOrder is socket close or delivered stream end/error' } : {}),
    nativeCapacity: 'session/events.records[*].event(type=request/context).data.contextWindow',
    nativeContextPressure: 'session/projections.values.contextPressure; unchanged official pressure/prediction projection',
    nativeContextBreakdown: 'session/projections.values.contextBreakdown; unchanged official heuristic token composition, not spend',
    snapshotBoundary: 'at most four projection/events/projection reads; equal before/after watermark and bounded event cursor required',
    responseWireScope: 'SHA-256 and size of the exact SSE body Buffer passed to end(); excludes HTTP headers and transfer framing',
    responseFinish: 'finished is recorded only after ServerResponse finish; native answer/request matching is separate consumption evidence',
    endpointMoney: 'test-only usage.cost/usage.currency; not native spend, provider billing, or FX evidence',
    forwardedNativeMoney: 'only original assistant usage cost/currency and original cost projection; never copied from endpoint metadata',
    localEstimate: 'observer computes no monetary estimate; SDK-internal zero/default rate calculations are not observed native charges',
    missingUsage: 'wire omission and explicit all-zero usage remain distinct receipts; stock SDK initialization and count-only mapUsage can erase that distinction natively; neither means free',
    walletQueries: 'sum of two independent HTTP counts: balance panel query invokes and account/getBalance; neither is a monetary amount',
  };
  const { startHost } = await import('/runtime/scripts/start-host.mjs');
  host = await startHost({ args: ['--port', '0'], patchFiles: [overlay] });
  const { ctx } = host, profile = ctx.get('profileContext');
  assert.equal(profile.name, 'web');
  assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  const address = new URL(ctx.get('webApp').getAdvertisedUrl());
  assert.equal(address.hostname, '127.0.0.1');
  const launchUrl = ctx.get('connection').authenticatedUrl(address.href);
  const login = await fetch(launchUrl, { redirect: 'manual', signal: AbortSignal.timeout(8000) });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';', 1)[0];
  assert.ok(cookie);
  await login.body?.cancel();
  rpc = async (method, args = {}) => {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, address), {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: { cookie, 'content-type': 'application/json' },
      body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }),
    });
    const frame = await response.json();
    assert.equal(response.status, 200);
    assert.equal(frame.rpcId, rpcId);
    assert.equal(frame.result.ok, true, 'native operation refused');
    return frame.result.value;
  };
  phase = 'owned-sessions';
  await rpc('credentials/set', { ref: credential, value: secret });
  const project = '/work/host/project';
  await mkdir(project, { mode: 0o700 });
  const { workspace } = await rpc('workspace/create', { request: { path: project } });
  const group = (await rpc('session/modelCatalog')).groups.find(value => value.id === provider);
  assert.ok(group);
  assert.deepEqual(group.models.map(value => value.id), [model]);
  for (const key of ['A', 'B']) {
    const { sessionId } = await rpc('session/create', { request: {
      workspaceId: workspace.workspaceId, agentPreset: 'standard',
    } });
    ids[key] = sessionId;
    await rpc('session/rename', { request: { sessionId, title: titles[key] } });
    await rpc('session/selectModel', { request: { sessionId, provider, model } });
  }
  ctx.webServer.server.prependListener('request', observeDesktop);
  if (reconnect) {
    const { observeReconnect } = await import('./reconnect-host.mjs');
    reconnectObserver = observeReconnect(ctx.webServer.server, {
      ids,
      snapshot: (sessionId, opening, maxMessages) => sessionSnapshot(sessionId, {
        cut: opening.projections, page: opening, events: cutEvents(opening.projections, opening),
        afterSeq: null, maxMessages,
      }, null),
      failed: error => { failure ??= observedError(error); },
    });
  }
  phase = 'operator';
  await line({ ready: true, launchUrl, ids, titles, provider, model, capacity });
  input = createInterface({ input: process.stdin, terminal: false });
  for await (const command of input) {
    if (command === 'quit') { await line({ stopping: true }); break; }
    assert.equal(command, 'observe');
    await line(await snapshot());
    if (failure) process.exitCode = 1;
  }
}

try {
  await main();
} catch (error) {
  process.exitCode = 1;
  await line({ error: observedError(error), failure });
} finally {
  phase = 'shutdown';
  input?.close();
  if (failure) process.exitCode = 1;
  if (host) host.ctx.webServer.server.removeListener('request', observeDesktop);
  reconnectObserver?.dispose();
  try {
    if (server?.listening) {
      const closed = once(server, 'close');
      server.close();
      server.closeAllConnections();
      await closed;
    }
    if (overlayCreated) await rm(overlay, { force: true });
  } finally {
    if (host) await host.shutdown.shutdown(process.exitCode || 0);
  }
}
