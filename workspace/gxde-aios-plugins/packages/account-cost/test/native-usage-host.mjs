// Controlled SSE is the provider boundary; DSH, pi-ai, Cordis and the account-cost plugin are unmodified.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readFileSync, statSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

assert.equal(process.version, 'v24.12.0', 'Use test/isolated-node.ts and the pinned Node');
process.umask(0o077);
const root = process.cwd();
assert.equal(resolve(process.env.HOME), root, 'An isolated HOME is required');
assert.equal(resolve(process.env.DSH_HOME), join(root, 'dsh'));
for (const [variable, directory] of Object.entries({
  XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp',
})) {
  process.env[variable] = join(root, directory);
  await mkdir(process.env[variable], { recursive: true, mode: 0o700 });
}
process.env.DSH_TELEMETRY_DISABLED = '1';
const workspace = join(root, 'workspace');
await mkdir(workspace, { mode: 0o700 });
const statePath = join(root, 'native-accounts.json');
const hostId = 'native-usage-host';
const dimensions = ['inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheWriteTokens', 'totalTokens', 'reasoningTokens'];
const uncertainZeros = ['inputTokens', 'outputTokens', 'totalTokens'];
const sameModel = 'gxde-controlled-same-model', switchedModel = 'gxde-controlled-switched-model';
// Binary-exact synthetic rates keep integration sums exact; these are not provider-reported prices or charges.
const tariff = { currency: 'EUR', source: 'explicit synthetic test tariff per million tokens',
  input: 125000, output: 250000, cachedRead: 62500, cachedWrite: 500000 };
const routes = {
  a: { accountId: 'account-a', provider: 'openrouter', credential: 'GXDE_USAGE_A', token: 'local-only-' + randomUUID(), models: [sameModel] },
  b: { accountId: 'account-b', provider: 'gxde-usage-other', credential: 'GXDE_USAGE_B', token: 'local-only-' + randomUUID(), models: [sameModel, switchedModel] },
};
const cases = [
  {
    id: 'positive', session: 'a', route: 'a', model: sameModel,
    wire: { prompt_tokens: 31, completion_tokens: 7, total_tokens: 38,
      prompt_tokens_details: { cached_tokens: 9, cache_write_tokens: 4 }, completion_tokens_details: { reasoning_tokens: 2 },
      cost: 0.0125, currency: 'EUR', is_byok: false },
    native: { inputTokens: 18, outputTokens: 7, cacheReadTokens: 9, cacheWriteTokens: 4, totalTokens: 38 },
    estimatedAmount: 6.5625,
  },
  {
    id: 'absent-money-missing-cache-write', session: 'b', route: 'b', model: sameModel,
    wire: { prompt_tokens: 41, completion_tokens: 11, total_tokens: 52, prompt_tokens_details: { cached_tokens: 5 } },
    native: { inputTokens: 36, outputTokens: 11, cacheReadTokens: 5, totalTokens: 52 },
  },
  {
    id: 'explicit-zero-money', session: 'a', route: 'a', model: sameModel,
    wire: { prompt_tokens: 19, completion_tokens: 4, total_tokens: 23,
      prompt_tokens_details: { cached_tokens: 3, cache_write_tokens: 2 }, cost: 0, currency: 'EUR', is_byok: false },
    native: { inputTokens: 14, outputTokens: 4, cacheReadTokens: 3, cacheWriteTokens: 2, totalTokens: 23 },
    estimatedAmount: 3.9375,
  },
  {
    id: 'negative-money-unknown-currency', session: 'a', route: 'a', model: sameModel,
    wire: { prompt_tokens: 13, completion_tokens: 5, total_tokens: 18,
      prompt_tokens_details: { cached_tokens: 2, cache_write_tokens: 1 }, cost: -0.5, currency: 'unknown-unit', is_byok: false },
    native: { inputTokens: 10, outputTokens: 5, cacheReadTokens: 2, cacheWriteTokens: 1, totalTokens: 18 },
    estimatedAmount: 3.125,
  },
  {
    id: 'explicit-zero-counters', session: 'a', route: 'a', model: sameModel,
    wire: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, prompt_tokens_details: { cached_tokens: 0, cache_write_tokens: 0 } },
    native: { inputTokens: 0, outputTokens: 0, totalTokens: 0 }, unverifiedZeros: true,
  },
  {
    id: 'switched-route-absent-usage', session: 'a', route: 'b', model: switchedModel,
    native: { inputTokens: 0, outputTokens: 0, totalTokens: 0 }, unverifiedZeros: true,
  },
];
const expectedUsage = scenario => scenario.unverifiedZeros ? {} : scenario.native;
const expectedSummary = selected => {
  const priced = selected.filter(scenario => scenario.estimatedAmount !== undefined);
  const amount = priced.reduce((sum, scenario) => sum + scenario.estimatedAmount, 0);
  return {
    requests: selected.length, partialRequests: 0, reported: {},
    estimated: priced.length ? { EUR: { amount, requests: priced.length } } : {},
    unknownReportedRequests: selected.length, unpricedRequests: selected.length - priced.length,
    charged: priced.length ? { EUR: { amount, reportedRequests: 0, estimatedRequests: priced.length } } : {},
    unknownChargeRequests: selected.length - priced.length,
    tokens: Object.fromEntries(dimensions.map(dimension => {
      const known = selected.map(expectedUsage).flatMap(usage => usage[dimension] === undefined ? [] : [usage[dimension]]);
      return [dimension, { knownSubtotal: known.length ? known.reduce((sum, count) => sum + count, 0) : null,
        knownRequests: known.length, unknownRequests: selected.length - known.length }];
    })),
  };
};
function ledgerSnapshot() {
  const stat = statSync(statePath, { bigint: true });
  return { bytes: readFileSync(statePath, 'utf8'), identity: [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].map(String) };
}

const pending = new Map(), received = [], prepared = [], completions = new Map(), users = [], turns = new Map();
const failed = Promise.withResolvers();
void failed.promise.catch(() => {});
let deadline;
const guard = promise => Promise.race([promise, failed.promise, ...(deadline ? [deadline] : [])]);
const promptFor = scenario => 'Controlled native usage case ' + scenario.id;
const replyFor = scenario => 'Controlled reply ' + scenario.id;
function send(entry) {
  const { response, scenario } = entry;
  assert.ok(response && !response.destroyed, 'The real request must still be waiting on the receiver');
  response.writeHead(200, { 'content-type': 'text/event-stream' });
  const chunk = (choices, usage) => response.write('data: ' + JSON.stringify({
    id: 'vendor-' + scenario.id, object: 'chat.completion.chunk', created: 1700000000, model: scenario.model, choices,
    ...(usage === undefined ? {} : { usage }),
  }) + '\n\n');
  chunk([{ index: 0, delta: { role: 'assistant', content: replyFor(scenario) }, finish_reason: null }]);
  chunk([{ index: 0, delta: {}, finish_reason: 'stop' }], scenario.wire);
  response.end('data: [DONE]\n\n');
}
const server = createServer((request, response) => {
  void (async () => {
    const entry = pending.get(request.url);
    assert.ok(entry && !entry.response, 'Only a primed loopback request is allowed');
    assert.equal(request.method, 'POST');
    const route = routes[entry.scenario.route];
    // Boolean assertions deliberately never echo a credential or authorization header.
    assert.ok(request.headers.authorization === 'Bearer ' + route.token, 'Receiver credential mismatch');
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    assert.equal(body.model, entry.scenario.model);
    assert.equal(body.stream, true);
    assert.equal(body.tools?.length ?? 0, 0, 'No native tools may be advertised');
    // DSH may append user-role runtime context after the actual prompt. Match fixture markers in the current turn.
    const current = [];
    for (const { role, content } of body.messages) {
      if (role === 'assistant') current.length = 0;
      if (role !== 'user') continue;
      const parts = typeof content === 'string' ? [content] : content.filter(part => part.type === 'text').map(part => part.text);
      for (const text of parts) for (const scenario of cases) if (text.includes(promptFor(scenario))) {
        assert.equal(scenario.session, entry.scenario.session, 'Receiver saw a prompt from a different session');
        current.push(scenario.id);
      }
    }
    assert.deepEqual(current, [entry.scenario.id], 'Wrong or duplicated native prompt in the current turn');
    assert.equal(entry.prepared, 1, 'The official request hook must identify this request before I/O');
    entry.response = response;
    received.push({
      caseId: entry.scenario.id, provider: route.provider, accountId: route.accountId, model: body.model,
      scope: entry.scope, requestId: entry.requestId,
      receiverCredentialMatched: true, toolCount: 0, providerUsage: entry.scenario.wire ?? null,
    });
    entry.arrived.resolve();
  })().catch(error => {
    failed.reject(error);
    if (!response.headersSent) response.writeHead(400);
    response.end();
  });
});
server.requestTimeout = 8000;
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const origin = 'http://127.0.0.1:' + server.address().port;
for (const [key, route] of Object.entries(routes)) route.baseURL = origin + '/native/' + key + '/v1';
let host, passed = false;
const disposers = [];
try {
  // Native imports happen only after the helper's credential-free environment and private paths are established.
  const [{ loadLayeredEnv }, { runProfile }, { credentialRef }] = await Promise.all([
    import('@deepseek-ai/dsh-app-boot'), import('@deepseek-ai/dsh/profile-boot'), import('@deepseek-ai/dsh-credentials'),
  ]);
  const dshVersion = JSON.parse(readFileSync(new URL('../package.json', import.meta.resolve('@deepseek-ai/dsh/profile-boot')), 'utf8')).version;
  const piVersion = JSON.parse(readFileSync(new URL('../../package.json', import.meta.resolve('@earendil-works/pi-ai/providers/all')), 'utf8')).version;
  assert.equal(dshVersion, '0.2.2-rc.1');
  assert.equal(piVersion, '1.7.0');
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
    'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'tool-working-directory',
    'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
  const overlay = join(root, 'native-usage.patch.json');
  await writeFile(overlay, JSON.stringify([
    ...disabled.map(id => ({ id, disabled: true })),
    { insert: [{ id: 'gxde-plugin-account-cost', name: fileURLToPath(import.meta.resolve('gxde-plugin-account-cost')),
      config: { hostId, statePath } }] },
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'sandbox-policy', config: { mode: 'workspace-write', workspaceRoot: workspace } },
    { id: 'agent-default-model', config: { provider: routes.a.provider, model: sameModel } },
    { id: 'preset-standard', config: { id: 'standard', name: 'Native usage without tools', plugins: [
      { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: 'Reply briefly.', complete: true, includeRuntimeContext: false } },
    ] } },
    { id: 'llm-pi-ai', config: { providers: Object.fromEntries(Object.values(routes).map(route => [route.provider, {
      api: 'openai-completions', baseURL: route.baseURL, apiKeyEnv: route.credential,
      models: route.models.map(id => ({ id, input: ['text'] })), timeoutMs: 8000, retryPolicy: { mode: 'normal', maxRetries: 0 },
    }])) } },
  ]), { flag: 'wx', mode: 0o600 });
  host = await runProfile({ profile: 'web', environment: loadLayeredEnv('gxde-native-usage'), patchFiles: [overlay],
    args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host, accounts = ctx.get('gxdeAccountCost'), sessions = ctx.get('sessionController');
  assert.ok(accounts && sessions, 'Stock host must load the real account-cost and session services');
  const registered = await ctx.get('workspaceController').create({ path: workspace });
  const workspaceId = registered.workspace.workspaceId;
  const scopes = {}, liveSessions = {};
  for (const key of ['a', 'b', 'empty']) {
    const { sessionId } = await sessions.create({ workspaceId });
    scopes[key] = { hostId, workspaceId, sessionId };
    assert.ok(ctx.get('workspaceRegistry').get(workspaceId).sessionIds.includes(sessionId));
    liveSessions[key] = (await sessions.resolveAgent(sessionId)).agent.session;
  }
  assert.equal(new Set(Object.values(scopes).map(scope => scope.sessionId)).size, 3);
  for (const [key, route] of Object.entries(routes)) {
    await ctx.get('credentials').set(credentialRef(route.credential), route.token);
    accounts.saveAccount({ id: route.accountId, name: 'Controlled loopback account ' + key, providerId: route.provider,
      nativeProvider: route.provider, protocol: 'openai', baseUrl: route.baseURL, credentialRef: route.credential,
      billing: 'none', models: route.models.map(id => ({ id, ...(key === 'a' ? { pricing: tariff } : {}) })) });
  }
  const select = async (scope, route, model) => {
    accounts.saveRoute(scope, route.accountId, model);
    assert.deepEqual((await accounts.applyRoute(scope)).selected, { provider: route.provider, model });
    assert.deepEqual((await sessions.resolveAgent(scope.sessionId)).agent.model.current(), { provider: route.provider, model });
  };
  // B is a stock-controller selection, not a pre-saved GXDE route. Native workspace membership owns its scope.
  assert.deepEqual((await sessions.selectModel({ sessionId: scopes.b.sessionId, provider: routes.b.provider, model: sameModel })).selected,
    { provider: routes.b.provider, model: sameModel });
  assert.equal(accounts.getRoute(scopes.b), undefined);
  await select(scopes.a, routes.a, sameModel);
  await select(scopes.empty, routes.b, switchedModel);
  const initialSelections = Object.fromEntries(await Promise.all(['a', 'b'].map(async key => [key,
    { scope: scopes[key], selection: (await sessions.resolveAgent(scopes[key].sessionId)).agent.model.current() }])));
  assert.deepEqual(initialSelections.b.selection, { provider: routes.b.provider, model: sameModel });
  let changes = 0;
  disposers.push(accounts.onChange(() => { changes++; }));
  disposers.push(ctx.on('llm-pi-ai/request-headers', (request, _headers, next) => {
    try {
      const route = Object.values(routes).find(candidate => candidate.provider === request.provider);
      assert.ok(route, 'No public native provider is allowed');
      assert.equal(request.baseURL, route.baseURL);
      const entry = pending.get(new URL(route.baseURL).pathname + '/chat/completions');
      assert.ok(entry, 'Unprimed inference, title or telemetry request');
      assert.equal(request.sessionId, entry.scope.sessionId);
      assert.equal(request.model, entry.scenario.model);
      entry.prepared++;
      prepared.push({ caseId: entry.scenario.id, provider: request.provider, model: request.model, sessionId: request.sessionId,
        explicitLoopbackBase: request.baseURL });
      return next();
    } catch (error) { failed.reject(error); throw error; }
  }));
  const stopCompletionTrace = ctx.on('session/event', (session, event) => {
    if (!Object.values(scopes).some(scope => scope.sessionId === session.id)) return;
    if (event.type === 'turn/start') turns.set(session.id, event.data.turn);
    if (event.type === 'user/message' && event.data.source.kind === 'user') {
      users.push({ sessionId: session.id, seq: event.seq, turn: turns.get(session.id), requestId: event.data.source.rpcId });
    }
    if (event.type !== 'assistant/message' && event.type !== 'assistant/attempt') return;
    // Preserve the exact stock immutable object for redelivery; a foreign-session pairing is not a completion.
    const key = session.id + ':' + event.seq;
    assert.ok(!completions.has(key), 'Stock host published a completion twice');
    completions.set(key, { session, event,
      user: users.findLast(user => user.sessionId === session.id && user.turn === event.data.turn),
      selection: session.requestHeader()?.config });
  });
  const signal = AbortSignal.timeout(12000);
  deadline = once(signal, 'abort').then(() => { throw new Error('Controlled native usage deadline exceeded'); });
  void deadline.catch(() => {});
  const prime = scenario => {
    const scope = scopes[scenario.session], requestId = 'rpc-' + scenario.id + '-' + randomUUID();
    const path = new URL(routes[scenario.route].baseURL).pathname + '/chat/completions';
    const entry = { scenario, scope, requestId, prepared: 0, arrived: Promise.withResolvers(), path };
    pending.set(path, entry);
    return entry;
  };
  const admit = async entry => {
    const receipt = await guard(sessions.prompt({ sessionId: entry.scope.sessionId, requestId: entry.requestId,
      mode: 'queue', content: [{ type: 'text', text: promptFor(entry.scenario) }] }, signal));
    assert.equal(receipt.accepted, true);
    entry.receipt = { accepted: receipt.accepted, requestId: entry.requestId, sessionId: entry.scope.sessionId };
  };
  const settled = [];
  const settle = async entry => {
    send(entry);
    const idle = await guard(sessions.wait({ sessionId: entry.scope.sessionId, timeoutMs: 4000 }, signal));
    assert.equal(idle.reason, 'idle');
    const hit = [...completions.values()].find(item => item.user?.requestId === entry.requestId);
    assert.ok(hit, 'The accepted RPC must produce its own actual completion');
    const { session, event, user, selection } = hit;
    assert.equal(session, liveSessions[entry.scenario.session]);
    assert.ok(session.isOwnSeq(event.seq) && user.seq < event.seq, 'Completion follows its user record in the same live session');
    assert.ok(Object.isFrozen(event) && Object.isFrozen(event.data) && Object.isFrozen(event.data.usage));
    assert.equal(event.type, 'assistant/message');
    assert.equal(event.data.interrupted, undefined);
    assert.equal(event.data.turn, user.turn);
    assert.ok(Number.isSafeInteger(event.data.step) && event.data.step >= 0);
    assert.deepEqual(selection && { provider: selection.provider, model: selection.model },
      { provider: routes[entry.scenario.route].provider, model: entry.scenario.model });
    const actualSource = event.data.message.source;
    const source = { kind: actualSource.kind, provider: actualSource.provider, model: actualSource.model };
    assert.deepEqual(source, { kind: 'model', provider: routes[entry.scenario.route].provider, model: entry.scenario.model });
    assert.equal(event.data.message.content.filter(block => block.type === 'text').map(block => block.text).join(''), replyFor(entry.scenario));
    assert.deepEqual(event.data.usage, entry.scenario.native);
    const usageChunks = event.data.stream.filter(record => record.type === 'chunk' && record.chunk.type === 'usage').map(record => record.chunk.usage);
    assert.deepEqual(usageChunks, [entry.scenario.native]);
    const rows = accounts.listRequests(entry.scope), row = rows.find(candidate => candidate.id === 'native:' + event.seq);
    assert.ok(row, 'Only the real session/event listener may settle the native request');
    assert.notEqual(row.id, entry.requestId);
    assert.notEqual(row.id, 'vendor-' + entry.scenario.id);
    assert.equal(row.accountId, routes[entry.scenario.route].accountId);
    assert.equal(row.model, entry.scenario.model);
    assert.equal(row.usageSource, 'native-normalized');
    assert.equal(row.partial, false);
    assert.equal(row.reported, null, 'Wire/SDK money must not be invented on the stock TokenUsage boundary');
    assert.deepEqual(row.usage, expectedUsage(entry.scenario));
    assert.equal(row.estimate.amount, entry.scenario.estimatedAmount ?? null);
    assert.equal(row.estimate.status, entry.scenario.estimatedAmount === undefined ? 'unpriced' : 'priced');
    assert.deepEqual(row.native, { provider: source.provider, seq: event.seq, turn: event.data.turn, step: event.data.step,
      eventType: event.type, ...(entry.scenario.unverifiedZeros ? { unverifiedZeroDimensions: uncertainZeros } : {}) });
    settled.push({ caseId: entry.scenario.id, scope: entry.scope, admission: entry.receipt, user,
      nativeEvent: { seq: event.seq, turn: event.data.turn, step: event.data.step, type: event.type, frozen: true,
        source, usage: event.data.usage, usageChunks }, ledger: row });
    pending.delete(entry.path);
  };
  const first = prime(cases[0]), other = prime(cases[1]);
  await Promise.all([admit(first), admit(other)]);
  await guard(Promise.all([first.arrived.promise, other.arrived.promise]));
  for (const key of ['a', 'b']) assert.equal((await sessions.state({ sessionId: scopes[key].sessionId }, signal)).running, true);
  await settle(other);
  assert.equal((await sessions.state({ sessionId: scopes.a.sessionId }, signal)).running, true, 'A remains in flight after B settles');
  assert.equal(accounts.listRequests(scopes.a).length, 0, 'B must not settle A');
  await settle(first);
  assert.equal(accounts.listRequests(scopes.empty).length, 0);
  for (const scenario of cases.slice(2)) {
    if (scenario.model === switchedModel) await select(scopes.a, routes.b, switchedModel);
    const entry = prime(scenario);
    await admit(entry);
    await guard(entry.arrived.promise);
    await settle(entry);
  }
  const live = Object.fromEntries(Object.entries(scopes).map(([key, scope]) => {
    const selected = cases.filter(scenario => scenario.session === key);
    const rows = accounts.listRequests(scope), summary = accounts.summary(scope);
    assert.equal(rows.length, selected.length);
    assert.deepEqual(summary, expectedSummary(selected));
    return [key, { scope, rows, summary }];
  }));
  // Read results are detached, including nested accounting facts and native identity.
  const detached = accounts.listRequests(scopes.a);
  detached[0].usage.inputTokens = 999999;
  detached[0].native.seq = -1;
  detached[0].scope.sessionId = 'not-a-session';
  assert.deepEqual(accounts.listRequests(scopes.a), live.a.rows);
  const original = [...completions.values()].find(item => item.user?.requestId === first.requestId);
  assert.deepEqual(liveSessions.a.requestHeader().config.provider, routes.b.provider);
  assert.equal(liveSessions.a.requestHeader().config.model, switchedModel);
  stopCompletionTrace();
  const beforeReplay = ledgerSnapshot(), beforeChanges = changes;
  // Re-deliver only to the same production listener. A host-wide emit would publish a fictitious log append.
  accounts.observe(original.session, original.event);
  accounts.observe(liveSessions.empty, original.event);
  assert.deepEqual(ledgerSnapshot(), beforeReplay, 'Replayed/foreign completion must not rewrite the ledger');
  assert.equal(changes, beforeChanges);
  for (const [key, value] of Object.entries(live)) {
    assert.deepEqual(accounts.listRequests(scopes[key]), value.rows);
    assert.deepEqual(accounts.summary(scopes[key]), value.summary);
  }

  assert.equal(prepared.length, cases.length);
  assert.equal(completions.size, cases.length);
  assert.equal(received.length, cases.length, 'Exactly one receiver request per native completion; no calibration or replay calls');
  assert.equal(users.length, cases.length);
  const evidence = {
    processId: process.pid,
    versions: { node: process.version, dsh: dshVersion, piAi: piVersion },
    boundary: {
      provider: 'Controlled loopback SSE, not official OpenRouter or a verified account charge',
      sdk: 'Pinned source reference only, not an independently measured SDK result: OpenRouter cost parsing precedes DSH mapUsage',
      native: 'Stock DSH mapUsage emits counts only: neither Money, cost, totalFromProvider nor reasoning survives',
      ledger: 'All six rows originated in the stock session/event feed; only the two negative re-deliveries call the same listener directly. No raw provider-receipt API was used.',
      zero: 'Explicit wire zero and absent wire usage both emit stock zero input/output/total; provenance is unverified and excluded',
      identity: 'native:<seq> is a host/session-scoped durable settlement; workspace ownership and user RPC/event/turn correlation are recorded separately',
      tariff: 'A has an explicit synthetic four-bucket tariff; B is unpriced; totalTokens/reasoningTokens add no tariff terms',
    },
    counters: { nativeRequests: cases.length, nativeCompletions: completions.size,
      receiverRequests: received.length, overlappingNativeRequests: 2, replayDeliveries: 2 },
    sourceReferences: [
      { package: '@earendil-works/pi-ai', version: piVersion, file: 'dist/utils/openrouter-cost.js',
        symbols: ['isOpenRouterModel', 'applyOpenRouterReportedCost'], evidence: 'source inspection, not a separate SDK request',
        boundary: 'openrouter provider identity survives loopback override; finite nonnegative cost with is_byok:false marks totalFromProvider; no currency mapping' },
      { package: '@earendil-works/pi-ai', version: piVersion, file: 'dist/api/openai-completions.js', symbol: 'parseChunkUsage' },
      { package: '@deepseek-ai/dsh-llm-pi-ai', version: dshVersion, file: 'lib/index.js', symbol: 'mapUsage' },
    ],
    tariff, initialSelections, receiver: received, prepared, completions: settled, scopes: live,
    automaticRouteBinding: { scope: scopes.b, selectedVia: 'stock sessionController.selectModel', savedGxdeRouteBeforeDispatch: false,
      nativeWorkspaceMember: true, settledRows: live.b.rows.length },
    replay: { delivery: 'same production listener, no Session append or model request', originalScope: scopes.a, settlementId: 'native:' + original.event.seq,
      currentRoute: accounts.getRoute(scopes.a), sameActualFrozenEvent: true, foreignSessionId: scopes.empty.sessionId,
      addedRows: 0, ledgerWrites: 0, summaryUnchanged: true, wrongSessionRows: 0 },
  };
  await writeFile(join(root, 'native-usage-live.json'), JSON.stringify(evidence), { flag: 'wx', mode: 0o600 });
  passed = true;
  console.log('GXDE_NATIVE_USAGE_LIVE_VERIFIED');
} finally {
  for (const dispose of disposers.reverse()) dispose();
  const stopped = new Promise((done, reject) => server.close(error => error ? reject(error) : done()));
  server.closeAllConnections();
  await stopped;
  if (host) await host.shutdown.shutdown(passed ? 0 : 1);
}
