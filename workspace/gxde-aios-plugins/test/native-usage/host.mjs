// Disposable native billing proof. Run via run.mjs, never with an existing user profile.
// Only the upstream HTTP receiver is synthetic; inference, events, persistence and projections are native.
import assert from 'node:assert/strict';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {contextHome, startContextHost} from '../context-host.mjs';

const output = process.stdout.write.bind(process.stdout), errorOutput = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = function (_chunk, encoding, callback) {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
const presence = process.argv[2]?.startsWith('presence-') === true;
const prefix = 'GXDE_NATIVE_USAGE_PROOF ', provider = 'f082-owned', model = 'f082-meter';
const credentialName = 'F082_OWNED_MODEL_KEY';
const tokens = {inputTokens:8, outputTokens:2, totalTokens:10};
const cadBill = amount => ({amount, currency:'CAD', source:'upstream'});
const inputOnly = {inputTokens:8, outputTokens:0, missingTokens:{output:true}};
const outputOnly = {inputTokens:0, outputTokens:2, missingTokens:{input:true}};
const cases = presence ? [
  {id:'input-only', wire:{prompt_tokens:8}, counts:inputOnly},
  {id:'output-only', wire:{completion_tokens:2}, counts:outputOnly},
  {id:'zero-input', wire:{prompt_tokens:0, completion_tokens:2},
    counts:{inputTokens:0, outputTokens:2, totalTokens:2}, estimate:0.014},
  {id:'zero-output', wire:{prompt_tokens:8, completion_tokens:0},
    counts:{inputTokens:8, outputTokens:0, totalTokens:8}, estimate:0.024},
  {id:'complete', wire:{prompt_tokens:8, completion_tokens:2, total_tokens:10}, counts:tokens, estimate:0.038},
  {id:'zero-tokens', wire:{prompt_tokens:0, completion_tokens:0, total_tokens:0},
    counts:{inputTokens:0, outputTokens:0, totalTokens:0, zeroTokensReported:true}, estimate:0},
  {id:'input-only-reported-zero', wire:{prompt_tokens:8},
    counts:inputOnly, reportedCost:cadBill(0)},
  {id:'input-only-reported-positive', wire:{prompt_tokens:8},
    counts:inputOnly, reportedCost:cadBill(0.125)},
  {id:'output-only-reported-zero', wire:{completion_tokens:2},
    counts:outputOnly, reportedCost:cadBill(0)},
  {id:'output-only-reported-positive', wire:{completion_tokens:2},
    counts:outputOnly, reportedCost:cadBill(0.125)},
  {id:'bill-only-zero', wire:{},
    counts:{inputTokens:0, outputTokens:0, missingTokens:{input:true, output:true}}, reportedCost:cadBill(0)},
  {id:'bill-only-positive', wire:{},
    counts:{inputTokens:0, outputTokens:0, missingTokens:{input:true, output:true}}, reportedCost:cadBill(0.125)},
  {id:'bill-before-tokens', frames:[
    {cost:0.125, currency:'CAD'},
    {prompt_tokens:8, completion_tokens:2, total_tokens:10},
  ], counts:tokens, reportedCost:cadBill(0.125), estimate:0.038},
  {id:'bill-after-tokens-zero', frames:[
    {prompt_tokens:8, completion_tokens:2, total_tokens:10, cost:0.125, currency:'CAD'},
    {cost:0, currency:'CAD'},
  ], counts:tokens, reportedCost:cadBill(0), estimate:0.038},
  {id:'input-before-bill', frames:[{prompt_tokens:8}, {cost:0.125, currency:'CAD'}], counts:inputOnly, reportedCost:cadBill(0.125)},
  {id:'bill-before-input', frames:[{cost:0.125, currency:'CAD'}, {prompt_tokens:8}], counts:inputOnly, reportedCost:cadBill(0.125)},
  {id:'output-before-zero-bill', frames:[{completion_tokens:2}, {cost:0, currency:'CAD'}], counts:outputOnly, reportedCost:cadBill(0)},
  {id:'zero-bill-before-output', frames:[{cost:0, currency:'CAD'}, {completion_tokens:2}], counts:outputOnly, reportedCost:cadBill(0)},
  {id:'no-usage'},
] : [
  {id:'explicit-zero', reportedCost:{amount:0, currency:'USD', source:'upstream'}},
  {id:'missing'},
  {id:'positive', reportedCost:{amount:0.125, currency:'USD', source:'upstream'}},
].map(sample => ({...sample, wire:{prompt_tokens:8, completion_tokens:2, total_tokens:10}, counts:tokens}));
const countKeys = ['inputTokens', 'outputTokens', 'totalTokens', 'missingTokens', 'zeroTokensReported'];
const pricing = origin => ({currency:'CAD', perTokens:1000, input:3, output:7,
  origin, source:'custom', revision:'native-usage-per-thousand-v1'});
const observedTypes = new Set(['turn/start', 'turn/end', 'step/start', 'step/end', 'user/message',
  'assistant/message', 'assistant/attempt', 'llm/retry', 'tool/call', 'tool/result']);
const digest = text => createHash('sha256').update(text).digest('hex');
let stage = 'isolation', host, receiver, failure, report;
const disposers = [], streams = [];

function textOf(content) {
  if (typeof content === 'string') return content;
  assert.ok(Array.isArray(content) && content.every(part => part.type === 'text'));
  return content.map(part => part.text).join('');
}
// Native context injections also have the user role; only complete, unique sample markers identify our submissions.
function samplePrompt(messages) {
  const identities = new Set();
  let requestId, prompt;
  for (const message of messages) {
    if (message.role !== 'user') continue;
    const text = textOf(message.content), match = /^F082 sample ([a-f0-9-]{36})$/.exec(text);
    if (!match) continue;
    assert.equal(identities.has(match[1]), false);
    identities.add(match[1]);
    requestId = match[1]; prompt = text;
  }
  assert.ok(requestId);
  return {requestId, promptDigest:digest(prompt)};
}
function reported(value, sample) {
  assert.ok(value && typeof value === 'object');
  // Never fall back to estimatedCost or pi-ai's catalog-derived cost, including its zero default.
  assert.equal(Object.hasOwn(value, 'reportedCost'), Object.hasOwn(sample, 'reportedCost'));
  if (Object.hasOwn(sample, 'reportedCost')) assert.deepEqual(value.reportedCost, sample.reportedCost);
}
function usage(value, sample, plan, requireEstimate = true) {
  if (!sample.counts) {
    assert.equal(value ?? null, null, 'No upstream usage is not an explicit zero-token sample');
    return;
  }
  reported(value, sample);
  for (const key of countKeys) {
    assert.equal(Object.hasOwn(value, key), Object.hasOwn(sample.counts, key), `${sample.id}: presence of ${key}`);
    if (Object.hasOwn(sample.counts, key)) assert.deepEqual(value[key], sample.counts[key]);
  }
  if (!presence) return;
  const route = value.route;
  assert.ok(route);
  assert.equal(route.provider, provider); assert.equal(route.model, model);
  assert.equal(route.origin, plan.origin);
  assert.ok(Number.isSafeInteger(route.at) && route.at >= plan.beforePrompt && route.at <= plan.receivedAt);
  assert.deepEqual(route.pricing, pricing(plan.origin));
  if (!Object.hasOwn(sample, 'estimate')) {
    assert.equal(Object.hasOwn(value, 'estimatedCost'), false,
      'Unknown input/output dimensions cannot become a whole-call estimate, even with an independent bill');
    return;
  }
  // A passive llm/stream observer can run before the pricing middleware; settled usage cannot.
  if (!requireEstimate && !Object.hasOwn(value, 'estimatedCost')) return;
  const cost = value.estimatedCost;
  assert.ok(cost);
  assert.ok(Math.abs(cost.amount - sample.estimate) <= Number.EPSILON);
  assert.equal(cost.currency, 'CAD'); assert.equal(cost.perTokens, 1000);
  assert.equal(cost.source, 'custom'); assert.equal(cost.revision, route.pricing.revision);
  assert.equal(cost.at, route.at); assert.deepEqual(cost.rate, route.pricing);
}
function usageSummary(value) {
  if (value == null) return null;
  const summary = {};
  for (const key of [...countKeys, 'reportedCost']) if (Object.hasOwn(value, key)) summary[key] = value[key];
  if (presence && Object.hasOwn(value, 'estimatedCost')) {
    const {amount, currency, perTokens, source} = value.estimatedCost;
    summary.estimatedCost = {amount, currency, perTokens, source};
  }
  return summary;
}
function reportedTotals(samples) {
  const totals = {};
  for (const {reportedCost:cost} of samples) if (cost) totals[cost.currency] = (totals[cost.currency] ?? 0) + cost.amount;
  return totals;
}
function resultRow(assistant, sample, projected) {
  return {id:sample.id, usage:usageSummary(assistant.usage),
    ...(presence ? {reportedTotals:projected.reportedTotals} : {})};
}
function eventView(event) {
  const data = event.data;
  const row = {seq:event.seq, type:event.type};
  if (data.turn !== undefined) row.turn = data.turn;
  if (data.step !== undefined) row.step = data.step;
  if (event.type === 'user/message') Object.assign(row, {
    messageId:data.id, sourceKind:data.source.kind, contentDigest:digest(textOf(data.content)),
    ...(data.source.rpcId === undefined ? {} : {requestId:data.source.rpcId}),
  });
  if (event.type === 'assistant/message') Object.assign(row, {
    messageId:data.message.id, provider:data.message.source.provider, model:data.message.source.model,
    contentDigest:digest(textOf(data.message.content)), usage:structuredClone(data.usage ?? null),
    streamUsage:data.stream.filter(record => record.type === 'chunk' && record.chunk.type === 'usage')
      .map(record => structuredClone(record.chunk.usage)),
  });
  if (event.type === 'turn/end') row.reason = data.reason.kind;
  return row;
}
const selectedEvents = events => events.filter(event => observedTypes.has(event.type)).map(eventView);
function checkEvents(events, sample, plan) {
  const one = type => {
    const rows = events.filter(event => event.type === type);
    assert.equal(rows.length, 1);
    return rows[0];
  };
  assert.ok(events.every((event, index) => index === 0 || event.seq > events[index - 1].seq));
  assert.ok(!events.some(event => ['assistant/attempt', 'llm/retry', 'tool/call', 'tool/result'].includes(event.type)));
  const submissions = events.filter(event => event.type === 'user/message' && Object.hasOwn(event, 'requestId'));
  assert.equal(submissions.length, 1);
  const user = submissions[0], assistant = one('assistant/message');
  assert.equal(user.sourceKind, 'user');
  const start = one('turn/start'), end = one('turn/end'), step = one('step/start'), stepEnd = one('step/end');
  assert.equal(user.requestId, plan.requestId);
  assert.equal(user.contentDigest, plan.promptDigest);
  assert.equal(assistant.contentDigest, plan.responseDigest);
  assert.equal(assistant.provider, provider); assert.equal(assistant.model, model);
  assert.equal(assistant.turn, start.turn); assert.equal(end.turn, start.turn);
  assert.equal(step.turn, assistant.turn); assert.equal(stepEnd.turn, assistant.turn);
  assert.equal(step.step, assistant.step); assert.equal(stepEnd.step, assistant.step);
  assert.ok(start.seq < assistant.seq && user.seq < assistant.seq && step.seq < assistant.seq &&
    assistant.seq < stepEnd.seq && stepEnd.seq < end.seq);
  assert.equal(end.reason, 'completed');
  usage(assistant.usage, sample, plan);
  assert.equal(assistant.streamUsage.length, sample.counts ? 1 : 0);
  if (sample.counts) usage(assistant.streamUsage[0], sample, plan, false);
  return assistant;
}
async function publicEvents(sessionId) {
  const page = await host.rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:64}});
  assert.equal(page.hasMore, false);
  return selectedEvents(page.records.filter(record => record.type === 'event').map(record => record.event));
}
async function durableEvents(sessionId) {
  const handle = await host.ctx.sessionPersistence.open(sessionId, 'read');
  try { return selectedEvents((await handle.read()).events); }
  finally { await handle.close(); }
}
async function projection(sessionId, sample, assistant, plan, totals) {
  const cut = await host.rpc('session/projections', {request:{sessionId}});
  assert.equal(cut.kind, 'sequenced'); assert.ok(cut.asOfSeq >= assistant.seq);
  const {lastUsage, reportedTotals} = cut.values.sessionStats;
  usage(lastUsage, sample, plan);
  assert.deepEqual(usageSummary(lastUsage), usageSummary(assistant.usage));
  // Estimates never enter billed totals; an explicit upstream zero creates a real currency entry.
  assert.deepEqual(reportedTotals, totals);
  return {asOfSeq:cut.asOfSeq, lastUsage, reportedTotals};
}

async function upstream(plans, secret) {
  const calls = [];
  let requests = 0, rejected = 0;
  const server = createServer((request, response) => {
    requests++;
    void (async () => {
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      assert.equal(request.method, 'POST'); assert.equal(request.url, '/v1/chat/completions');
      assert.equal(request.headers.authorization === 'Bearer ' + secret, true);
      assert.equal(request.headers.cookie === undefined, true);
      const chunks = []; let size = 0;
      for await (const chunk of request) { size += chunk.length; assert.ok(size <= 131072); chunks.push(chunk); }
      const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      assert.equal(body.model, model); assert.equal(body.stream, true);
      // Derive the identity from actual wire input, not an active-plan label or arrival order.
      const {requestId, promptDigest} = samplePrompt(body.messages), plan = plans.get(requestId);
      assert.ok(plan && !calls.some(call => call.requestId === requestId));
      assert.equal(promptDigest, plan.promptDigest);
      plan.receivedAt = Date.now();
      const rawUsages = plan.sample.frames ?? (plan.sample.wire === undefined ? [] : [{...plan.sample.wire,
        ...(plan.sample.reportedCost ? {cost:plan.sample.reportedCost.amount, currency:plan.sample.reportedCost.currency} : {})}]);
      const receipt = {requestId, promptDigest, responseDigest:digest(plan.response),
        usages:rawUsages, finished:false};
      calls.push(receipt);
      response.once('finish', () => { receipt.finished = true; });
      response.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store'});
      const responseId = 'f082-' + randomUUID();
      const frame = value => response.write('data: ' + JSON.stringify({id:responseId,
        object:'chat.completion.chunk', created:1, model, ...value}) + '\n\n');
      frame({choices:[{index:0, delta:{role:'assistant', content:plan.response}, finish_reason:null}]});
      frame({choices:[{index:0, delta:{}, finish_reason:'stop'}]});
      for (const usage of rawUsages) frame({choices:[], usage});
      response.end('data: [DONE]\n\n');
    })().catch(() => {
      rejected++;
      if (!response.headersSent) response.writeHead(400);
      response.end();
    });
  });
  server.requestTimeout = 5000;
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  return {
    origin:'http://127.0.0.1:' + server.address().port, calls,
    check(count) {
      assert.equal(rejected, 0); assert.equal(requests, count); assert.equal(calls.length, count);
      assert.ok(calls.every(call => call.finished));
    },
    async close() {
      const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed;
    },
  };
}
function patches(origin) {
  return [
    {id:'agent-default-model', config:{provider, model}},
    {id:'preset-standard', config:{id:'standard', name:'Owned usage fixture', plugins:[
      {id:'persona', name:'@deepseek-ai/dsh-persona', config:{prefix:'Return one short reply.', complete:true, includeRuntimeContext:false}},
    ]}},
    {id:'llm-pi-ai', config:{providers:{[provider]:{
      api:'openai-completions', baseURL:origin + '/v1', apiKeyEnv:credentialName,
      timeoutMs:5000, streamIdleTimeoutMs:5000, retryPolicy:{mode:'normal', maxRetries:0},
      models:[{id:model, input:['text'], contextWindow:262144, maxTokens:64,
        ...(presence ? {pricing:pricing(origin)} : {})}],
    }}}},
  ];
}

try {
  assert.equal(process.platform, 'linux'); assert.equal(process.argv.length, 3);
  assert.ok(['write', 'reopen', 'presence-write', 'presence-reopen'].includes(process.argv[2]));
  const phase = process.argv[2].replace(/^presence-/, '');
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const stateFile = join(root.home, 'native-usage-state.json'), bin = join(root.home, 'empty-bin');
  process.env.XDG_STATE_HOME = join(root.home, 'state');
  if (phase === 'write') await Promise.all([bin, process.env.XDG_STATE_HOME].map(path => mkdir(path, {mode:0o700})));
  process.env.PATH = bin;
  const allowChild = (kind, program, _args, options) => kind === 'spawnSync' && program === 'systemd-run' &&
    options?.env?.PATH === bin && !options.shell;
  const plans = new Map(), emitted = new Map();
  const saved = phase === 'reopen' ? JSON.parse(await readFile(stateFile, 'utf8')) : undefined;
  const secret = phase === 'write' ? randomBytes(32).toString('hex') : undefined;
  if (phase === 'write') receiver = await upstream(plans, secret);
  const origin = receiver?.origin ?? saved.origin;
  stage = phase + '-boot';
  // On reopening, no upstream origin is allowed: any attempted inference also trips the network fence.
  host = await startContextHost({...root, allowChild, patches:patches(origin), allowedOrigins:receiver ? [origin] : []});
  const {ctx, rpc} = host;
  assert.equal(ctx.profileContext.name, 'web');
  assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'));
  disposers.push(ctx.on('llm/stream', async function* (options, next) {
    const row = {sessionId:options.sessionId, provider:options.provider, model:options.model, usages:[]};
    streams.push(row);
    Object.assign(row, samplePrompt(options.messages));
    // Observe only. Call the real chain once and yield the original chunks unchanged.
    for await (const chunk of next()) {
      if (chunk.type === 'usage') row.usages.push(structuredClone(chunk.usage));
      yield chunk;
    }
  }, {global:true, prepend:true}));
  disposers.push(ctx.on('session/event', (session, event) => {
    if (!observedTypes.has(event.type)) return;
    const rows = emitted.get(session.id) ?? [];
    rows.push(eventView(event)); emitted.set(session.id, rows);
  }, {global:true}));

  const results = [];
  if (phase === 'write') {
    const {credentialRef} = await import('@deepseek-ai/dsh-credentials');
    await ctx.credentials.set(credentialRef(credentialName), secret);
    const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
    let sessionId, currentSamples;
    const persisted = [];
    let cursor = -1;
    for (const sample of cases) {
      // Each presence case retains its own lastUsage for the independent cold projection.
      // The original reported-cost scenario still tests cumulative billing in one session.
      if (!sessionId || presence) {
        ({sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}}));
        await rpc('session/selectModel', {request:{sessionId, provider, model}});
        cursor = -1; currentSamples = [];
      }
      currentSamples.push(sample);
      stage = sample.id;
      const requestId = randomUUID(), prompt = 'F082 sample ' + requestId, response = 'F082 reply ' + randomUUID();
      const plan = {sessionId, requestId, sample, response, origin, beforePrompt:Date.now(),
        promptDigest:digest(prompt), responseDigest:digest(response)};
      plans.set(requestId, plan);
      assert.equal((await rpc('session/prompt', {request:{sessionId, requestId, mode:'queue',
        content:[{type:'text', text:prompt}]}})).accepted, true);
      assert.equal((await rpc('session/wait', {request:{sessionId, timeoutMs:6500}})).reason, 'idle');
      receiver.check(persisted.length + 1);
      assert.equal(streams.length, persisted.length + 1);
      const calls = receiver.calls.filter(call => call.requestId === requestId);
      const native = streams.filter(stream => stream.requestId === requestId);
      assert.equal(calls.length, 1); assert.equal(native.length, 1);
      const stream = native[0];
      assert.equal(stream.sessionId, sessionId);
      assert.equal(stream.provider, provider); assert.equal(stream.model, model);
      assert.equal(stream.requestId, requestId); assert.equal(stream.promptDigest, calls[0].promptDigest);
      assert.equal(stream.usages.length, sample.counts ? 1 : 0);
      if (sample.counts) usage(stream.usages[0], sample, plan, false);
      assert.equal(calls[0].responseDigest, plan.responseDigest);
      const events = await publicEvents(sessionId), turnEvents = events.filter(event => event.seq > cursor);
      const assistant = checkEvents(turnEvents, sample, plan);
      assert.deepEqual(emitted.get(sessionId), events);
      const projected = await projection(sessionId, sample, assistant, plan, reportedTotals(currentSamples));
      await ctx.sessions.flush(ctx.sessions.get(sessionId));
      assert.deepEqual(await durableEvents(sessionId), events);
      persisted.push({id:sample.id, sessionId, requestId, origin, beforePrompt:plan.beforePrompt, receivedAt:plan.receivedAt,
        promptDigest:plan.promptDigest, responseDigest:plan.responseDigest, events:turnEvents, projected});
      cursor = events.at(-1).seq;
      results.push(resultRow(assistant, sample, projected));
    }
    assert.equal(new Set(persisted.map(row => row.requestId)).size, cases.length);
    await writeFile(stateFile, JSON.stringify({origin, cases:persisted}), {flag:'wx', mode:0o600});
    report = {phase, cases:results, modelRequests:receiver.calls.length, nativeStreams:streams.length,
      sameSession:new Set(persisted.map(row => row.sessionId)).size === 1,
      authoritativeEvents:true, publicEvents:true, durableEvents:true, projections:true};
  } else {
    stage = 'cold-reopen';
    assert.deepEqual(saved.cases.map(plan => plan.id), cases.map(sample => sample.id));
    for (const [sessionId, plans] of Map.groupBy(saved.cases, plan => plan.sessionId)) {
      // The writer and its HTTP receiver have exited; this Host has no in-memory Session.
      assert.equal(ctx.sessions.get(sessionId), undefined);
      const durable = await durableEvents(sessionId);
      assert.deepEqual(durable, plans.flatMap(plan => plan.events));
      const restored = [], samples = [];
      let cursor = -1;
      for (const plan of plans) {
        const sample = cases.find(sample => sample.id === plan.id);
        const end = plan.events.at(-1).seq;
        const turnEvents = durable.filter(event => event.seq > cursor && event.seq <= end);
        const assistant = checkEvents(turnEvents, sample, plan);
        restored.push({sample, assistant}); samples.push(sample);
        cursor = end;
      }
      const {sample, assistant} = restored.at(-1), plan = plans.at(-1);
      const projected = await projection(sessionId, sample, assistant, plan, reportedTotals(samples));
      assert.deepEqual(projected, plan.projected);
      assert.deepEqual(await publicEvents(sessionId), durable);
      for (const row of restored) results.push(resultRow(row.assistant, row.sample, projected));
    }
    assert.equal(streams.length, 0);
    report = {phase, cases:results, modelRequests:0, nativeStreams:streams.length,
      freshHost:true, durableEvents:true, publicEvents:true, projections:true};
  }
  assert.equal(host.network.blocked, 0);
} catch (error) {
  const line = /\/host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  failure = line ? `${stage}-line-${line}` : stage;
} finally {
  try {
    // Keep the passive stream counter and upstream receiver live through native shutdown.
    if (host) await host.close();
    if (host) assert.equal(host.network.blocked, 0);
    if (receiver) receiver.check(cases.length);
    if (report) assert.equal(streams.length, report.phase === 'write' ? cases.length : 0);
    for (const dispose of disposers.reverse()) await dispose();
  } catch { failure ??= 'shutdown'; }
  try { if (receiver) await receiver.close(); }
  catch { failure ??= 'receiver-close'; }
}
if (failure) {
  errorOutput('GXDE_NATIVE_USAGE_FAILED ' + failure + '\n');
  process.exitCode = 1;
} else {
  output(prefix + JSON.stringify({...report, blockedNetwork:0}) + '\n');
}
