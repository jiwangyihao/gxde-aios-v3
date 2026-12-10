// Run through run.mjs: a new private HOME, the pinned Node, and no inherited provider credentials.
// All endpoint metadata and responses here are controlled QA inputs, not Mistral tariff/capacity claims.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { contextHome, startContextHost } from '../context-host.mjs';

const MODEL = 'mistral-large-4';
const PROVIDERS = {A: 'f064-capacity', B: 'f064-pricing'};
const B_RATES = {currency: 'CAD', perTokens: 1_000_000, input: 3, output: 7, cachedRead: 1};
const PHASES = ['write', 'reopen', 'denominators-write', 'denominators-reopen'];
const phase = process.argv[2];
const denominators = phase?.startsWith('denominators-') === true;
const reopening = phase?.endsWith('reopen') === true;
const scenario = denominators ? 'denominators' : 'complementary';
const owns = (value, key) => value !== null && typeof value === 'object' && Object.hasOwn(value, key);
const emit = process.stdout.write.bind(process.stdout);
const emitFailure = process.stderr.write.bind(process.stderr);
const silent = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding();
  if (typeof callback === 'function') callback();
  return true;
};
// Native diagnostics can contain authenticated local control URLs. Never forward them, even on failure.
process.stdout.write = silent;
process.stderr.write = silent;
let stage = 'arguments', failed = false, host, report;
const endpoints = [], stops = [];
const watchdog = setTimeout(() => {
  emitFailure('GXDE_NATIVE_USAGE_FAILED deadline\n');
  process.exit(2);
}, 30_000);
watchdog.unref();

function providerPatch(plans) {
  return {id: 'llm-pi-ai', config: {providers: Object.fromEntries(plans.map(plan => [plan.provider, {
    displayName: 'F064 controlled origin ' + plan.id,
    api: 'openai-completions', baseURL: plan.origin + '/v1', apiKeyEnv: plan.keyRef,
    timeoutMs: 5000, streamIdleTimeoutMs: 5000, retryPolicy: {mode: 'normal', maxRetries: 0},
    models: [{id: MODEL, input: ['text'], maxTokens: 64}],
  }]))}};
}

const patches = [
  {id: 'agent-default-model', config: {provider: PROVIDERS.A, model: MODEL}},
  {id: 'preset-standard', config: {id: 'standard', name: 'F064 controlled origins', plugins: [
    {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {
      prefix: 'Return one short response.', complete: true, includeRuntimeContext: false,
    }},
  ]}},
];

async function endpoint(id) {
  const plan = {
    id, provider: PROVIDERS[id], keyRef: 'GXDE_F064_' + id + '_KEY', key: randomUUID(),
    gets: 0, posts: 0, rejected: false,
    listing: {id: MODEL, object: 'model', owned_by: 'controlled-f064-' + id.toLowerCase(),
      ...(id === 'A' ? {context_length: 16384} : {pricing: {...B_RATES}})},
  };
  // This is a newly generated, disposable bearer value, not a credential read from a user store.
  process.env[plan.keyRef] = plan.key;
  const server = createServer(async (request, response) => {
    try {
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      assert.equal(request.headers.authorization === 'Bearer ' + plan.key, true);
      if (request.method === 'GET' && request.url === '/v1/models') {
        assert.equal(plan.gets++, 0, 'Exactly one native discovery GET per origin');
        response.writeHead(200, {'content-type': 'application/json'});
        response.end(JSON.stringify({object: 'list', data: [plan.listing]}));
        return;
      }
      assert.equal(request.method, 'POST');
      assert.equal(request.url, '/v1/chat/completions');
      assert.equal(plan.posts++, 0, 'Exactly one native inference POST per origin');
      assert.ok(plan.sessionId);
      plan.receivedAt = Date.now();
      let size = 0;
      const chunks = [];
      for await (const chunk of request) {
        size += chunk.length;
        assert.ok(size <= 131072, 'Bounded local request');
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks));
      assert.equal(body.model, MODEL);
      assert.equal(body.stream, true);
      const chunk = (delta, finish_reason, usage) => ({
        id: 'f064-' + id, object: 'chat.completion.chunk', created: 1, model: MODEL,
        choices: [{index: 0, delta, finish_reason}], ...(usage ? {usage} : {}),
      });
      response.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-cache'});
      response.write('data: ' + JSON.stringify(chunk({role: 'assistant', content: 'Controlled sample.'}, null)) + '\n\n');
      response.write('data: ' + JSON.stringify(chunk({}, 'stop', {
        prompt_tokens: 128, completion_tokens: 32, total_tokens: 160,
        prompt_tokens_details: {cached_tokens: 0},
      })) + '\n\n');
      response.end('data: [DONE]\n\n');
    } catch {
      plan.rejected = true;
      if (!response.headersSent) response.writeHead(400, {'content-type': 'text/plain'});
      response.end('Controlled fixture request rejected.');
    }
  });
  endpoints.push({plan, server});
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  plan.origin = 'http://127.0.0.1:' + server.address().port;
  return plan;
}

async function nativeProfile(plan) {
  const owners = await host.rpc('llm/listConfigurableProviders', {});
  const owner = owners.find(row => row.provider === plan.provider);
  assert.ok(owner, 'The native adapter must own this configurable provider');
  const description = await host.rpc('settings/describe', {});
  assert.equal(description.writable, true);
  const ns = description.namespaces.find(row => row.ns === owner.settingsNs);
  assert.ok(ns);
  const value = owner.settingsPath.reduce((current, key) => current[key], ns.value);
  assert.equal(value.baseURL, plan.origin + '/v1');
  return {owner, ns, value};
}

async function saveModel(plan, model) {
  const before = await nativeProfile(plan);
  await host.rpc('settings/mutate', {ns: before.ns.ns, expectedRevision: before.ns.revision,
    ops: [{op: 'set', path: [...before.owner.settingsPath, 'models'], value: [model]}]});
  const after = await nativeProfile(plan);
  assert.deepEqual(after.value.models, [model], 'Native scoped settings must preserve the complete supported model');
  return after.value.models[0];
}

function priceContract(price, origin, source) {
  assert.ok(price && typeof price === 'object');
  assert.equal(price.origin, origin);
  assert.equal(new URL(price.origin).origin, price.origin);
  assert.equal(price.source, source);
  assert.match(price.currency, /^[A-Z]{3}$/);
  assert.ok(Number.isSafeInteger(price.perTokens) && price.perTokens > 0);
  assert.equal(typeof price.revision, 'string');
  assert.ok(price.revision.trim().length > 0);
  for (const key of ['input', 'output', 'cachedRead', 'cachedWrite']) {
    if (owns(price, key)) assert.ok(Number.isFinite(price[key]) && price[key] >= 0);
    else assert.ok(key === 'cachedRead' || key === 'cachedWrite', 'Input and output rates are required');
  }
}

function assertUsage(usage, expected, requireCost = true) {
  assert.ok(usage);
  assert.equal(usage.inputTokens, 128);
  assert.equal(usage.outputTokens, 32);
  assert.equal(usage.totalTokens, 160);
  const route = usage.route;
  assert.ok(route, 'The real native adapter must freeze request provenance');
  assert.equal(route.provider, expected.provider);
  assert.equal(route.model, MODEL);
  assert.equal(route.origin, expected.origin);
  assert.equal(new URL(route.origin).origin, route.origin);
  assert.ok(Number.isSafeInteger(route.at) && route.at >= expected.beforePrompt && route.at <= expected.receivedAt,
    'The route timestamp belongs to the actual request start, not projection time');
  if (expected.id === 'A') assert.equal(route.contextWindow, 16384);
  else assert.equal(owns(route, 'contextWindow'), false, 'Unknown B capacity must not borrow A or a runtime fallback');
  if (!expected.pricing) {
    assert.equal(owns(route, 'pricing'), false, 'Capacity-only A has no advertised or configured rate');
    assert.equal(owns(usage, 'estimatedCost'), false, 'Unknown pricing is absent, not a fabricated zero estimate');
    return;
  }
  assert.deepEqual(route.pricing, expected.pricing);
  if (!requireCost && !owns(usage, 'estimatedCost')) return;
  const cost = usage.estimatedCost;
  assert.ok(cost, 'The authoritative native message must contain its estimate');
  assert.ok(Number.isFinite(cost.amount));
  assert.ok(Math.abs(cost.amount - expected.amount) <= Number.EPSILON * Math.max(1, expected.amount));
  assert.equal(cost.currency, expected.pricing.currency);
  assert.equal(cost.perTokens, expected.pricing.perTokens);
  assert.equal(cost.source, expected.pricing.source);
  assert.equal(cost.revision, expected.pricing.revision);
  assert.equal(cost.at, route.at);
  assert.deepEqual(cost.rate, expected.pricing, 'The estimate carries the entire frozen origin-owned price');
}

function eventView(event) {
  if (event.type === 'assistant/message') return {
    seq: event.seq, type: event.type, usage: structuredClone(event.data.usage), source: structuredClone(event.data.message.source),
  };
  if (event.type === 'turn/end') return {seq: event.seq, type: event.type, reason: event.data.reason?.kind};
  return null;
}

async function sessionSnapshot(sessionId, flush = false) {
  const page = await host.rpc('session/events', {request: {address: {kind: 'session', sessionId}, maxMessages: 64}});
  assert.equal(page.hasMore, false);
  const history = page.records.filter(row => row.type === 'event').map(row => eventView(row.event)).filter(Boolean);
  const messages = history.filter(event => event.type === 'assistant/message');
  assert.equal(messages.length, 1);
  assert.equal(history.filter(event => event.type === 'turn/end' && event.reason === 'completed').length, 1);
  const projection = await host.rpc('session/projections', {request: {sessionId}});
  assert.equal(projection.kind, 'sequenced');
  assert.deepEqual(projection.values.sessionStats?.lastUsage, messages[0].usage);
  if (flush) await host.ctx.sessions.flush(host.ctx.sessions.get(sessionId));
  const handle = await host.ctx.sessionPersistence.open(sessionId, 'read');
  try {
    const durable = (await handle.read()).events.map(eventView).filter(Boolean);
    assert.deepEqual(durable, history, 'Public events must agree with the durable native log');
  } finally { await handle.close(); }
  return {history, usage: messages[0].usage, asOfSeq: projection.asOfSeq};
}

function reportRow(plan, usage) {
  return {endpoint: plan.id, provider: plan.provider, model: MODEL, origin: plan.origin,
    contextWindow: usage.route.contextWindow ?? null,
    route: usage.route, estimatedCost: usage.estimatedCost ?? null};
}

try {
  assert.ok(PHASES.includes(phase));
  stage = 'owned-home';
  const root = await contextHome(reopening ? 'reopen' : 'restartable');
  const checkpointPath = join(root.home, 'f064-snapshot.json');
  if (reopening) {
    stage = 'cold-boot';
    const checkpoint = JSON.parse(await readFile(checkpointPath, 'utf8'));
    assert.equal(checkpoint.scenario, scenario);
    // The write process and both inference receivers are gone. No model origin is authorized on reopen.
    host = await startContextHost({...root, patches});
    let inferenceAttempts = 0;
    stops.push(host.ctx.on('llm/stream', (options, next) => { inferenceAttempts++; return next(); }, {global: true, prepend: true}));
    const rows = [];
    for (const row of checkpoint.sessions) {
      stage = 'cold-projection-' + row.id.toLowerCase();
      // Read the cold public projection before loading history or resolving any agent.
      const cold = await host.rpc('session/projections', {request: {sessionId: row.sessionId}});
      assert.equal(cold.kind, 'sequenced');
      assert.equal(cold.asOfSeq, row.snapshot.asOfSeq);
      assert.deepEqual(cold.values.sessionStats?.lastUsage, row.snapshot.usage);
      assertUsage(cold.values.sessionStats.lastUsage, row.expected);
      const restored = await sessionSnapshot(row.sessionId);
      assert.deepEqual(restored, row.snapshot, 'A new process must not reprice or relabel old history');
      const saved = await nativeProfile(row);
      assert.deepEqual(saved.value.models, [row.currentModel]);
      priceContract(saved.value.models[0].pricing, row.origin, 'custom');
      assert.equal(saved.value.models[0].pricing.input, 0);
      assert.equal(saved.value.models[0].pricing.output, 0);
      assert.equal(saved.value.models[0].pricing.cachedRead, 0);
      assert.equal(owns(saved.value.models[0].pricing, 'cachedWrite'), row.id === 'B');
      if (row.id === 'B') {
        assert.equal(saved.value.models[0].pricing.cachedWrite, 0);
        assert.equal(owns(saved.value.models[0], 'contextWindow'), false);
      }
      rows.push(reportRow(row, restored.usage));
    }
    assert.equal(inferenceAttempts, 0);
    assert.equal(host.network.blocked, 0);
    report = {fixture: 'F064', scenario, phase, cold: true, inferenceRequests: 0, rows,
      unchangedHistoryAfterRateEdit: true, explicitZeroAndUnsetCachePreserved: true};
  } else {
    stage = 'owned-endpoints';
    const plans = [await endpoint('A'), await endpoint('B')];
    assert.notEqual(plans[0].origin, plans[1].origin);
    stage = 'native-profile';
    const {prepareProfile} = await import('@deepseek-ai/dsh/profile-boot');
    const profile = prepareProfile('web');
    assert.ok(profile.patchPath.startsWith(process.env.DSH_HOME + '/'));
    // Only the initial private provider registration is seeded. All model metadata changes use settings/mutate.
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, providerPatch(plans)]), {mode: 0o600});
    host = await startContextHost({...root, patches, allowedOrigins: plans.map(plan => plan.origin)});
    for (const plan of plans) {
      stage = 'native-discovery-' + plan.id.toLowerCase();
      const before = await nativeProfile(plan);
      // Omit provider: the adapter must GET this endpoint rather than choose a built-in vendor catalog.
      const discovered = await host.rpc('llm/discoverModels', {settingsNs: before.owner.settingsNs,
        request: {baseURL: plan.origin + '/v1', api: 'openai-completions', apiKey: plan.key}});
      assert.equal(plan.gets, 1);
      assert.equal(discovered.length, 1);
      const entry = discovered[0];
      assert.equal(entry.id, MODEL);
      if (plan.id === 'A') {
        assert.equal(entry.contextWindow, 16384);
        assert.equal(owns(entry, 'pricing'), false);
      } else {
        assert.equal(owns(entry, 'contextWindow'), false);
        priceContract(entry.pricing, plan.origin, 'provider');
        assert.deepEqual(entry.pricing, {...B_RATES, origin: plan.origin, source: 'provider', revision: entry.pricing.revision});
        assert.equal(owns(entry.pricing, 'cachedWrite'), false);
      }
      const configured = before.value.models.find(model => model.id === entry.id);
      assert.ok(configured, 'Discovery adoption updates the existing scoped model');
      // Preserve native compatibility settings; discovery is not a request to reset unrelated model options.
      const model = {...configured, id: entry.id, ...(entry.name === undefined ? {} : {name: entry.name}), input: ['text'], maxTokens: 64,
        ...(owns(entry, 'contextWindow') ? {contextWindow: entry.contextWindow} : {}),
        ...(owns(entry, 'pricing') ? {pricing: entry.pricing} : {})};
      if (denominators && plan.id === 'A') model.pricing = {
        currency: 'CAD', perTokens: 1000, input: 3, output: 7, cachedRead: 0, cachedWrite: 0,
        origin: plan.origin, source: 'custom', revision: 'f064-a-per-thousand-v1',
      };
      stage = 'native-adoption-' + plan.id.toLowerCase();
      plan.model = await saveModel(plan, model);
      // A same-value native save must preserve the pricing revision and the distinction between zero and unset.
      assert.deepEqual(await saveModel(plan, plan.model), plan.model);
      const resolved = await host.ctx.llm.resolveModelInfo(plan.provider, MODEL, AbortSignal.timeout(5000));
      assert.equal(resolved.provider, plan.provider);
      assert.equal(resolved.id, MODEL);
      if (plan.id === 'A') assert.equal(resolved.context?.contextWindow, 16384);
      else assert.notEqual(resolved.context?.contextWindow, 16384);
    }
    const events = [], streams = [], calls = [];
    stops.push(host.ctx.on('session/event', (session, event) => {
      const view = eventView(event);
      if (view && plans.some(plan => plan.sessionId === session.id)) events.push({sessionId: session.id, view});
    }, {global: true}));
    // Observe the native stream only; no adapter, pricing middleware, usage event, or projection is substituted.
    stops.push(host.ctx.on('llm/stream', async function* (options, next) {
      calls.push({provider: options.provider, model: options.model, sessionId: String(options.sessionId)});
      for await (const chunk of next()) {
        if (chunk.type === 'usage') streams.push({sessionId: String(options.sessionId), usage: structuredClone(chunk.usage)});
        yield chunk;
      }
    }, {global: true, prepend: true}));
    const {workspace} = await host.rpc('workspace/create', {request: {path: root.workspace}});
    const sessions = [];
    for (const plan of plans) {
      stage = 'native-turn-' + plan.id.toLowerCase();
      const {sessionId} = await host.rpc('session/create', {request: {workspaceId: workspace.workspaceId, agentPreset: 'standard'}});
      plan.sessionId = sessionId;
      await host.rpc('session/selectModel', {request: {sessionId, provider: plan.provider, model: MODEL}});
      const beforePrompt = Date.now();
      const accepted = await host.rpc('session/prompt', {request: {
        sessionId, requestId: randomUUID(), mode: 'queue', content: [{type: 'text', text: 'Return the controlled short sample.'}],
      }});
      assert.equal(accepted.accepted, true);
      assert.equal((await host.rpc('session/wait', {request: {sessionId, timeoutMs: 6500}})).reason, 'idle');
      const expected = {id: plan.id, provider: plan.provider, origin: plan.origin, beforePrompt, receivedAt: plan.receivedAt,
        ...(plan.model.pricing ? {pricing: plan.model.pricing, amount: plan.id === 'A' ? 0.608 : 0.000608} : {})};
      const snapshot = await sessionSnapshot(sessionId, true);
      assertUsage(snapshot.usage, expected);
      const source = snapshot.history.find(event => event.type === 'assistant/message').source;
      assert.equal(source.kind, 'model');
      assert.equal(source.provider, plan.provider);
      assert.equal(source.model, MODEL);
      assert.deepEqual(events.filter(row => row.sessionId === sessionId).map(row => row.view), snapshot.history);
      const observed = streams.filter(row => row.sessionId === sessionId);
      assert.ok(observed.length > 0);
      for (const row of observed) assert.deepEqual(row.usage.route, snapshot.usage.route);
      // Depending on middleware order this observer may precede estimation; message/history/projection may not.
      assertUsage(observed.at(-1).usage, expected, false);
      assert.deepEqual(calls.filter(call => call.sessionId === sessionId), [{provider: plan.provider, model: MODEL, sessionId}]);
      assert.equal(plan.posts, 1);
      sessions.push({id: plan.id, provider: plan.provider, origin: plan.origin, sessionId, expected, snapshot});
    }
    assert.notEqual(sessions[0].sessionId, sessions[1].sessionId);
    assert.equal(calls.length, 2, 'No hidden inference request or alternate flow');
    if (denominators) {
      assert.equal(sessions[0].snapshot.usage.route.pricing.cachedRead, 0);
      assert.equal(sessions[0].snapshot.usage.route.pricing.cachedWrite, 0);
      assert.equal(sessions[0].snapshot.usage.estimatedCost.perTokens, 1000);
      assert.equal(sessions[1].snapshot.usage.estimatedCost.perTokens, 1_000_000);
    }
    for (const [index, plan] of plans.entries()) {
      stage = 'frozen-history-' + plan.id.toLowerCase();
      const currentModel = {...plan.model, ...(plan.id === 'A' ? {contextWindow: 8192} : {}), pricing: {
        currency: plan.id === 'A' ? 'USD' : 'CAD', perTokens: plan.id === 'A' ? 1_000_000 : 1000,
        input: 0, output: 0, cachedRead: 0, ...(plan.id === 'B' ? {cachedWrite: 0} : {}),
        origin: plan.origin, source: 'custom', revision: 'f064-' + plan.id.toLowerCase() + '-after-history-v2',
      }};
      await saveModel(plan, currentModel);
      const after = await sessionSnapshot(plan.sessionId, true);
      assert.deepEqual(after, sessions[index].snapshot, 'Current config must not relabel capacity or reprice the frozen turn');
      sessions[index].currentModel = currentModel;
      assert.equal(plan.gets, 1);
      assert.equal(plan.posts, 1);
      assert.equal(plan.rejected, false);
    }
    stage = 'private-checkpoint';
    assert.equal(host.network.blocked, 0);
    await writeFile(checkpointPath, JSON.stringify({schema: 1, scenario, sessions}), {flag: 'wx', mode: 0o600});
    report = {fixture: 'F064', scenario, phase, cold: false, inferenceRequests: 2,
      discoveryRequests: 2, rows: sessions.map(row => reportRow(row, row.snapshot.usage)),
      unchangedHistoryAfterRateEdit: true, explicitZeroAndUnsetCachePreserved: true};
  }
} catch (error) {
  const line = /f064-host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  if (line) stage += '-line-' + line;
  failed = true;
} finally {
  try {
    for (const stop of stops) await stop();
    await host?.close();
  } catch { failed = true; stage = 'cleanup'; }
  for (const {plan, server} of endpoints) {
    delete process.env[plan.keyRef];
    server.closeAllConnections();
    if (server.listening) await new Promise(resolve => server.close(resolve));
  }
  clearTimeout(watchdog);
}
if (failed) {
  emitFailure('GXDE_NATIVE_USAGE_FAILED ' + stage + '\n');
  process.exitCode = 2;
} else {
  emit('GXDE_F064 ' + JSON.stringify(report) + '\n');
}
