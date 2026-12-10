// One real installed native request; later comparisons are hypothetical reads, never a model replay.
// Run through historical.mjs so neither phase can use an existing profile or inherited credential.
import assert from 'node:assert/strict';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {contextHome, startContextHost} from '../context-host.mjs';
import {historicalProofPrefix, historicalScenarios, assertHistoricalComparison, assertUnpricedComparison} from './historical-cases.mjs';

const output = process.stdout.write.bind(process.stdout), errorOutput = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = function (_chunk, encoding, callback) {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
const provider = 'historical-owned', model = 'historical-usage-meter', credentialName = 'HISTORICAL_OWNED_MODEL_KEY';
const reportedCost = {amount:0.125, currency:'USD', source:'upstream'};
const digest = text => createHash('sha256').update(text).digest('hex');
const canonical = value => JSON.parse(JSON.stringify(value));
const streams = [], disposers = [];
let stage = 'isolation', host, receiver, report, failure, emitted = 0, agentsCreated = 0;
let coldSessionCreations = 0;

function textOf(content) {
  if (typeof content === 'string') return content;
  assert.ok(Array.isArray(content) && content.every(part => part.type === 'text'));
  return content.map(part => part.text).join('');
}
function assertUsage(value) {
  assert.ok(value);
  assert.equal(value.inputTokens, 8); assert.equal(value.outputTokens, 2); assert.equal(value.totalTokens, 10);
  assert.equal(value.cacheReadTokens ?? 0, 0); assert.equal(value.cacheWriteTokens ?? 0, 0);
  assert.deepEqual(value.reportedCost, reportedCost);
}
function patches(origin) {
  return [
    {id:'agent-default-model', config:{provider, model}},
    {id:'preset-standard', config:{id:'standard', name:'Owned historical usage fixture', plugins:[
      {id:'persona', name:'@deepseek-ai/dsh-persona', config:{prefix:'Return one short reply.', complete:true, includeRuntimeContext:false}},
    ]}},
    {id:'llm-pi-ai', config:{providers:{[provider]:{
      api:'openai-completions', baseURL:origin + '/v1', apiKeyEnv:credentialName,
      timeoutMs:5000, streamIdleTimeoutMs:5000, retryPolicy:{mode:'normal', maxRetries:0},
      models:[{id:model, input:['text'], contextWindow:262144, maxTokens:64}],
    }}}},
  ];
}
async function upstream(plan, secret) {
  let requests = 0, rejected = 0, finished = 0;
  const server = createServer((request, response) => {
    requests++;
    void (async () => {
      assert.equal(requests, 1, 'Historical comparison must never replay inference');
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      assert.equal(request.method, 'POST'); assert.equal(request.url, '/v1/chat/completions');
      assert.equal(request.headers.authorization === 'Bearer ' + secret, true);
      assert.equal(request.headers.cookie, undefined);
      const chunks = []; let size = 0;
      for await (const chunk of request) { size += chunk.length; assert.ok(size <= 131072); chunks.push(chunk); }
      const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      assert.equal(body.model, model); assert.equal(body.stream, true);
      // Native context can append another user-role message; identify the submitted prompt, not its position.
      let submissions = 0;
      for (const message of body.messages) {
        if (message.role === 'user' && digest(textOf(message.content)) === plan.promptDigest) submissions++;
      }
      assert.equal(submissions, 1);
      response.once('finish', () => { finished++; });
      response.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store'});
      const responseId = 'historical-' + randomUUID();
      const frame = value => response.write('data: ' + JSON.stringify({id:responseId,
        object:'chat.completion.chunk', created:1, model, ...value}) + '\n\n');
      frame({choices:[{index:0, delta:{role:'assistant', content:plan.response}, finish_reason:null}]});
      frame({choices:[{index:0, delta:{}, finish_reason:'stop'}]});
      // This charge is deliberately synthetic, distinct from every official reference estimate.
      frame({choices:[], usage:{prompt_tokens:8, completion_tokens:2, total_tokens:10,
        prompt_tokens_details:{cached_tokens:0}, cost:reportedCost.amount, currency:reportedCost.currency}});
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
    origin:'http://127.0.0.1:' + server.address().port,
    check() { assert.equal(rejected, 0); assert.equal(requests, 1); assert.equal(finished, 1); },
    async close() {
      const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed;
    },
  };
}
async function snapshot(sessionId, cold) {
  if (cold) assert.equal(host.ctx.sessions.get(sessionId), undefined);
  const projection = await host.rpc('session/projections', {request:{sessionId}});
  assert.equal(projection.kind, 'sequenced');
  const page = await host.rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:64}});
  assert.equal(page.hasMore, false);
  const publicEvents = page.records.filter(record => record.type === 'event').map(record => record.event);
  const handle = await host.ctx.sessionPersistence.open(sessionId, 'read');
  let durable;
  try { durable = canonical((await handle.read()).events); }
  finally { await handle.close(); }
  if (cold) assert.equal(host.ctx.sessions.get(sessionId), undefined);
  return {projection, publicEvents, durable};
}
function assertMeasured(snapshot, plan, origin) {
  const one = type => {
    const rows = snapshot.durable.filter(event => event.type === type);
    assert.equal(rows.length, 1); return rows[0];
  };
  assert.ok(!snapshot.durable.some(event => ['llm/retry', 'assistant/attempt', 'tool/call', 'tool/result'].includes(event.type)));
  const submissions = snapshot.durable.filter(event => event.type === 'user/message' && event.data.source?.rpcId !== undefined);
  assert.equal(submissions.length, 1, 'Exactly one independent RPC submission belongs to this fixture');
  const user = submissions[0], assistant = one('assistant/message'), end = one('turn/end');
  assert.equal(user.data.source.rpcId, plan.requestId);
  assert.equal(digest(textOf(user.data.content)), plan.promptDigest);
  assert.equal(digest(textOf(assistant.data.message.content)), plan.responseDigest);
  assert.equal(assistant.data.message.source.provider, provider); assert.equal(assistant.data.message.source.model, model);
  assert.equal(end.data.reason.kind, 'completed');
  for (const authoritative of [user, assistant, end]) {
    const publicRows = snapshot.publicEvents.filter(event => event.seq === authoritative.seq);
    assert.equal(publicRows.length, 1); assert.deepEqual(publicRows[0], authoritative);
  }
  const stats = snapshot.projection.values.sessionStats;
  assert.deepEqual(stats.lastUsage, assistant.data.usage);
  assert.deepEqual(stats.reportedTotals, {USD:reportedCost.amount});
  assertUsage(stats.lastUsage);
  const streamUsage = assistant.data.stream.filter(record => record.type === 'chunk' && record.chunk.type === 'usage');
  assert.equal(streamUsage.length, 1); assertUsage(streamUsage[0].chunk.usage);
  assert.ok(snapshot.projection.asOfSeq >= assistant.seq);
  const {route} = stats.lastUsage;
  assert.ok(route, 'Native lastUsage must preserve the route that performed the request');
  assert.equal(route.provider, provider); assert.equal(route.model, model); assert.equal(route.origin, origin);
  assert.equal(route.contextWindow, 262144);
  assert.ok(Number.isFinite(route.at) && route.at >= plan.startedAt && route.at <= plan.settledAt);
  assert.equal(route.pricing, undefined, 'An unpriced loopback route must not inherit an official tariff');
  assert.equal(stats.lastUsage.estimatedCost, undefined, 'Unknown actual pricing is not a zero estimate');
  return stats.lastUsage;
}

try {
  assert.equal(process.platform, 'linux'); assert.equal(process.argv.length, 3);
  const match = /^(write|reopen)-(mistral|deepseek|both)$/.exec(process.argv[2]); assert.ok(match);
  const [, phase, mode] = match, cold = phase === 'reopen';
  const root = await contextHome(cold ? 'reopen' : 'restartable');
  const stateFile = join(root.home, 'historical-state.json'), bin = join(root.home, 'empty-bin');
  process.env.XDG_STATE_HOME = join(root.home, 'state');
  if (!cold) await Promise.all([bin, process.env.XDG_STATE_HOME].map(path => mkdir(path, {mode:0o700})));
  process.env.PATH = bin;
  const allowChild = (kind, program, _args, options) => kind === 'spawnSync' && program === 'systemd-run' &&
    options?.env?.PATH === bin && !options.shell;
  const saved = cold ? JSON.parse(await readFile(stateFile, 'utf8')) : undefined;
  if (cold) assert.equal(saved.mode, mode);
  const requestId = cold ? undefined : randomUUID();
  const prompt = cold ? undefined : 'Historical usage sample ' + requestId;
  const response = cold ? undefined : 'Historical usage reply ' + randomUUID();
  const plan = cold ? saved.plan : {requestId, response, promptDigest:digest(prompt), responseDigest:digest(response)};
  const secret = cold ? undefined : randomBytes(32).toString('hex');
  if (!cold) receiver = await upstream(plan, secret);
  const origin = receiver?.origin ?? saved.origin;
  stage = phase + '-boot';
  // Cold read allows only the native control listener; there is no model receiver or allowed upstream.
  host = await startContextHost({...root, allowChild, patches:patches(origin), allowedOrigins:receiver ? [origin] : []});
  const {ctx, rpc} = host;
  assert.equal(ctx.profileContext.name, 'web');
  assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'));
  disposers.push(ctx.on('llm/stream', async function* (options, next) {
    const row = {sessionId:options.sessionId, provider:options.provider, model:options.model, usage:[]};
    streams.push(row);
    for await (const chunk of next()) {
      if (chunk.type === 'usage') row.usage.push(structuredClone(chunk.usage));
      yield chunk;
    }
  }, {global:true, prepend:true}));
  disposers.push(ctx.on('session/event', () => { emitted++; }, {global:true}));
  disposers.push(ctx.on('agent/created', () => { agentsCreated++; }, {global:true}));
  if (cold) disposers.push(ctx.on('session/created', session => {
    if (session.id === saved.ref.sessionId) coldSessionCreations++;
  }, {global:true}));

  let ref;
  if (!cold) {
    stage = 'measured-request';
    const {credentialRef} = await import('@deepseek-ai/dsh-credentials');
    await ctx.credentials.set(credentialRef(credentialName), secret);
    const {ref:workspaceRef} = await ctx.gxdeWorkspace.openDirectory(root.workspace);
    const {sessionId} = await rpc('session/create', {request:{workspaceId:workspaceRef.workspaceId, agentPreset:'standard'}});
    ref = {...workspaceRef, sessionId};
    await rpc('session/selectModel', {request:{sessionId, provider, model}});
    plan.startedAt = Date.now();
    assert.equal((await rpc('session/prompt', {request:{sessionId, requestId, mode:'queue', content:[{type:'text', text:prompt}]}})).accepted, true);
    assert.equal((await rpc('session/wait', {request:{sessionId, timeoutMs:6500}})).reason, 'idle');
    plan.settledAt = Date.now();
    receiver.check();
    assert.equal(streams.length, 1);
    assert.equal(streams[0].sessionId, sessionId); assert.equal(streams[0].provider, provider); assert.equal(streams[0].model, model);
    assert.equal(streams[0].usage.length, 1); assertUsage(streams[0].usage[0]);
    await ctx.sessions.flush(ctx.sessions.get(sessionId));
  } else {
    ref = saved.ref;
    assert.equal(ctx.sessions.get(ref.sessionId), undefined, 'A fresh Host must not restore an active Session');
    assert.equal(streams.length, 0); assert.equal(agentsCreated, 0); assert.equal(emitted, 0);
    assert.equal(coldSessionCreations, 0);
  }
  stage = phase + '-scope';
  assert.equal(ref.hostId, ctx.gxdeWorkspace.hostId);
  assert.ok(ctx.workspaceRegistry.get(ref.workspaceId)?.sessionIds.includes(ref.sessionId),
    'Cold registry initialization must retain the real workspace/session link');
  const before = await snapshot(ref.sessionId, cold);
  if (cold) assert.deepEqual(before, saved.snapshot);
  const actual = assertMeasured(before, plan, origin);
  const baseline = {streams:streams.length, events:emitted, agents:agentsCreated};
  const assertReadOnly = () => {
    assert.equal(streams.length, baseline.streams); assert.equal(emitted, baseline.events); assert.equal(agentsCreated, baseline.agents);
    if (cold) {
      assert.equal(ctx.sessions.get(ref.sessionId), undefined, 'Comparison may not activate a cold Session');
      assert.equal(coldSessionCreations, 0, 'A cold Session may not be activated and then disposed between observations');
    }
    if (receiver) receiver.check();
  };
  const compare = async query => {
    const result = await ctx.gxdeWorkspace.compareUsage(ref, query, AbortSignal.timeout(5000));
    assertReadOnly(); return result;
  };
  const comparisons = [];
  for (const name of mode === 'both' ? ['mistral', 'deepseek'] : [mode]) {
    const scenario = historicalScenarios[name], query = {origin:scenario.origin, model:scenario.model, at:scenario.at};
    stage = phase + '-' + name + '-quotes';
    const result = await compare(query);
    assertHistoricalComparison(result, actual, scenario);
    for (const [negative, override] of [
      ['unknown-source', {origin:'https://unpriced.invalid'}],
      ['loopback-source', {origin}],
      ['unknown-model', {model:scenario.model + '-unpriced'}],
      ['unknown-date', {at:scenario.unknownDates}],
      ...(scenario.uncoveredGap ? [['uncovered-gap', {at:scenario.uncoveredGap}]] : []),
    ]) {
      stage = phase + '-' + name + '-' + negative;
      const unsupported = {...query, ...override};
      assertUnpricedComparison(await compare(unsupported), actual, unsupported.at);
    }
    stage = phase + '-' + name + '-scope';
    for (const wrong of [{...ref, hostId:'other-' + ref.hostId}, {...ref, workspaceId:'unknown-workspace'}]) {
      await assert.rejects(async () => ctx.gxdeWorkspace.compareUsage(wrong, query, AbortSignal.timeout(5000)), RangeError);
      assertReadOnly();
    }
    comparisons.push({scenario:name, kind:result.kind, origin:scenario.origin, model:scenario.model, comparison:result.comparison,
      negatives:{unknownSource:true, loopbackSource:true, unknownModel:true, unknownDate:true,
        ...(scenario.uncoveredGap ? {uncoveredGap:true} : {}), wrongHost:true, wrongWorkspace:true}});
  }
  stage = phase + '-unchanged';
  assert.deepEqual(await snapshot(ref.sessionId, cold), before, 'Comparison must not rewrite native history or projections');
  assertReadOnly();
  if (!cold) await writeFile(stateFile, JSON.stringify({mode, origin, ref, plan, snapshot:before}), {flag:'wx', mode:0o600});
  else { assert.equal(streams.length, 0); assert.equal(agentsCreated, 0); assert.equal(emitted, 0); }
  assert.equal(host.network.blocked, 0);
  report = {phase, mode, modelRequests:cold ? 0 : 1, nativeStreams:streams.length,
    measured:{source:'synthetic-loopback', inputTokens:8, outputTokens:2, totalTokens:10, reportedCost}, comparisons,
    freshHost:cold, nonActivating:true, historyUnchanged:true, projectionUnchanged:true, actualRouteUnchanged:true, blockedNetwork:0};
} catch (error) {
  const line = /\/historical-(?:host|cases)\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  failure = line ? stage + '-line-' + line : stage;
} finally {
  try {
    if (host) await host.close();
    if (host) assert.equal(host.network.blocked, 0);
    if (receiver) receiver.check();
    if (report) assert.equal(streams.length, report.phase === 'write' ? 1 : 0);
    for (const dispose of disposers.reverse()) await dispose();
  } catch { failure ??= 'shutdown'; }
  try { if (receiver) await receiver.close(); }
  catch { failure ??= 'receiver-close'; }
}
if (failure) {
  errorOutput('GXDE_NATIVE_USAGE_FAILED ' + failure + '\n'); process.exitCode = 1;
} else output(historicalProofPrefix + JSON.stringify(report) + '\n');
