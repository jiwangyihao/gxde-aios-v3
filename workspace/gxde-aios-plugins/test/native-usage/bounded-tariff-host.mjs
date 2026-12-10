// A disposable installed host, using stock transports with only the provider wire responses controlled.
import assert from 'node:assert/strict';
import {AsyncLocalStorage} from 'node:async_hooks';
import {randomUUID} from 'node:crypto';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {contextHome, startContextHost} from '../context-host.mjs';

const origin = 'https://api.deepseek.com';
const model = 'deepseek-flash';
const official = 'deepseek-official';
const quoted = 'f085-quoted';
const keyRef = 'F085_OWNED_MODEL_KEY';
const reviewed = Date.parse('2026-12-10T11:58:27.278Z');
const cutoff = reviewed + 1;
const calendarEnd = Date.parse('2026-12-31T16:00:00Z');
const pricing = {origin, source:'custom', revision:'f085-controlled-quote', currency:'CAD', perTokens:1000, input:3, output:7};
const reportedCost = {amount:0.125, currency:'USD', source:'upstream'};
const output = process.stdout.write.bind(process.stdout), errorOutput = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = function (_chunk, encoding, callback) {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};

const patches = [
  {id:'llm-deepseek', disabled:false, config:{baseURL:origin + '/anthropic', apiKeyEnv:keyRef, thinking:'disabled',
    maxTokens:64, models:[{id:model, contextWindow:262144}]}},
  {id:'llm-pi-ai', config:{providers:{[quoted]:{api:'openai-completions', baseURL:origin + '/v1', apiKeyEnv:keyRef,
    timeoutMs:5000, retryPolicy:{mode:'normal', maxRetries:0},
    models:[{id:model, contextWindow:262144, input:['text'], maxTokens:64, pricing}]}}}},
  {id:'agent-default-model', config:{provider:official, model}},
  {id:'preset-standard', config:{id:'standard', name:'Bounded tariff fixture', plugins:[
    {id:'persona', name:'@deepseek-ai/dsh-persona', config:{prefix:'Return one short reply.', complete:true, includeRuntimeContext:false}},
  ]}},
];

function messagesResponse() {
  const usage = {input_tokens:8, output_tokens:2, cache_read_input_tokens:0, cache_creation_input_tokens:0, service_tier:'standard'};
  const events = [
    {type:'message_start', message:{id:'fixture', type:'message', role:'assistant', model, content:[], usage}},
    {type:'content_block_start', index:0, content_block:{type:'text', text:''}},
    {type:'content_block_delta', index:0, delta:{type:'text_delta', text:'Controlled reply.'}},
    {type:'content_block_stop', index:0},
    {type:'message_delta', delta:{stop_reason:'end_turn', stop_sequence:null}, usage},
    {type:'message_stop'},
  ];
  return new Response(events.map(event => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join(''),
    {headers:{'content-type':'text/event-stream'}});
}

function completionsResponse() {
  const frames = [
    {choices:[{index:0, delta:{role:'assistant', content:'Controlled reply.'}, finish_reason:null}]},
    {choices:[{index:0, delta:{}, finish_reason:'stop'}]},
    {choices:[], usage:{prompt_tokens:8, completion_tokens:2, total_tokens:10, cost:reportedCost.amount, currency:reportedCost.currency}},
  ];
  return new Response(frames.map(frame => 'data: ' + JSON.stringify({id:'fixture', object:'chat.completion.chunk',
    created:1, model, ...frame}) + '\n\n').join('') + 'data: [DONE]\n\n', {headers:{'content-type':'text/event-stream'}});
}

function assertHistorical(estimate) {
  assert.equal(estimate.amount, 0.000016);
  assert.equal(estimate.currency, 'CNY'); assert.equal(estimate.perTokens, 1_000_000);
  assert.equal(estimate.source, 'https://api-docs.deepseek.com/news/news260910/');
  assert.equal(estimate.revision, 'deepseek-flash-cny-2026-09-10');
  assert.equal(estimate.at, reviewed);
  assert.equal(estimate.rate.period, 'off-peak');
  assert.equal(estimate.rate.applicability, 'historical');
  assert.equal(estimate.rate.effectiveTo, cutoff);
  assert.equal(estimate.rate.effectiveToBasis, 'last-observed');
}

function assertProjection(estimate, at, period, amount) {
  assert.equal(estimate.amount, amount);
  assert.equal(estimate.currency, 'CNY'); assert.equal(estimate.perTokens, 1_000_000);
  assert.equal(estimate.source, 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/');
  assert.equal(estimate.revision, 'deepseek-flash-cny-asof-2026-12-10');
  assert.equal(estimate.at, at);
  const {rate} = estimate;
  assert.equal(rate.period, period); assert.equal(rate.timeZone, 'Asia/Shanghai');
  assert.equal(rate.source, estimate.source); assert.equal(rate.revision, estimate.revision);
  assert.equal(rate.effectiveFrom, cutoff); assert.equal(rate.effectiveFromBasis, 'projection');
  assert.equal(rate.effectiveTo, calendarEnd); assert.equal(rate.effectiveToBasis, 'calendar-coverage');
  assert.equal(rate.reviewedAt, reviewed); assert.equal(rate.evidenceUntil, cutoff);
  assert.equal(rate.priceSource, estimate.source);
  assert.equal(rate.scheduleSource, 'https://api-docs.deepseek.com/quick_start/pricing/');
  assert.equal(rate.calendarSource, 'https://www.gov.cn/zhengce/content/202511/content_7047090.htm');
}

const requestTimes = [reviewed, cutoff, calendarEnd - 1, calendarEnd];
let host, restoreClock, report, failure, stage = 'isolation';
try {
  const cold = process.argv[2] === 'reopen';
  assert.ok(cold || process.argv[2] === 'write');
  const root = await contextHome(cold ? 'reopen' : 'restartable');
  const state = join(root.home, 'bounded-state.json'), bin = join(root.home, 'empty-bin');
  if (!cold) await mkdir(bin, {mode:0o700});
  process.env.PATH = bin;
  stage = 'boot';
  host = await startContextHost({...root, patches, allowChild:(kind, program, _args, options) =>
    kind === 'spawnSync' && program === 'systemd-run' && options?.env?.PATH === bin && !options.shell});
  const {ctx, rpc} = host;
  let active, requests = 0, streams = 0, events = 0, activations = 0;
  const guardedFetch = globalThis.fetch, wallNow = Date.now;
  const secret = cold ? undefined : randomUUID();
  const requestClock = new AsyncLocalStorage();
  Date.now = () => requestClock.getStore() ?? wallNow();
  restoreClock = () => { Date.now = wallNow; };
  globalThis.fetch = (resource, init) => {
    const url = new URL(resource instanceof Request ? resource.url : resource);
    if (url.origin !== origin) return guardedFetch(resource, init);
    assert.ok(active, 'Only a submitted native request may reach the controlled upstream');
    assert.equal(active.requests++, 0, 'One dispatch per submitted prompt');
    requests++;
    assert.equal(Date.now(), active.at);
    assert.equal(init.method, 'POST');
    const headers = new Headers(init.headers);
    const wire = JSON.parse(init.body);
    assert.equal(wire.model, model); assert.equal(wire.stream, true);
    assert.ok(wire.messages.some(message => message.role === 'user' && JSON.stringify(message.content).includes(active.prompt)));
    if (active.provider === official) {
      assert.equal(url.href, origin + '/anthropic/v1/messages');
      assert.equal(headers.get('x-api-key') === secret, true);
      return Promise.resolve(messagesResponse());
    }
    assert.equal(url.href, origin + '/v1/chat/completions');
    assert.equal(headers.get('authorization') === 'Bearer ' + secret, true);
    return Promise.resolve(completionsResponse());
  };
  ctx.on('llm/stream', async function* (options, next) {
    streams++;
    assert.ok(active);
    assert.equal(options.provider, active.provider); assert.equal(options.model, model);
    // Pin the clock only in the native stream's async context, not in the control server or on the host.
    const at = active.at;
    const chunks = requestClock.run(at, next);
    try {
      while (true) {
        const chunk = await requestClock.run(at, () => chunks.next());
        if (chunk.done) return;
        yield chunk.value;
      }
    } finally { await requestClock.run(at, () => chunks.return()); }
  }, {global:true, prepend:true});
  ctx.on('session/event', () => { events++; }, {global:true});
  ctx.on('session/created', () => { activations++; }, {global:true});

  const makeSession = async (workspaceRef, provider) => {
    const {sessionId} = await rpc('session/create', {request:{workspaceId:workspaceRef.workspaceId, agentPreset:'standard'}});
    await rpc('session/selectModel', {request:{sessionId, provider, model}});
    return {...workspaceRef, sessionId};
  };
  const prompt = async (ref, provider, at) => {
    active = {provider, at, requests:0, prompt:'Bounded tariff prompt ' + randomUUID()};
    const requestId = randomUUID();
    // Keep wire interception scoped to the submitted prompt.
    try {
      assert.equal((await rpc('session/prompt', {request:{sessionId:ref.sessionId, requestId, mode:'queue',
        content:[{type:'text', text:active.prompt}]}})).accepted, true);
      assert.equal((await rpc('session/wait', {request:{sessionId:ref.sessionId, timeoutMs:6500}})).reason, 'idle');
      assert.equal(active.requests, 1);
    } finally { active = undefined; }
    await ctx.sessions.flush(ctx.sessions.get(ref.sessionId));
  };
  const snapshot = async ref => {
    if (cold) assert.equal(ctx.sessions.get(ref.sessionId), undefined);
    const projection = await rpc('session/projections', {request:{sessionId:ref.sessionId}});
    assert.equal(projection.kind, 'sequenced');
    const page = await rpc('session/events', {request:{address:{kind:'session', sessionId:ref.sessionId}, maxMessages:64}});
    assert.equal(page.hasMore, false);
    const publicEvents = page.records.filter(record => record.type === 'event').map(record => record.event);
    const handle = await ctx.sessionPersistence.open(ref.sessionId, 'read');
    let durable;
    try { durable = JSON.parse(JSON.stringify((await handle.read()).events)); }
    finally { await handle.close(); }
    const only = type => durable.filter(event => event.type === type);
    assert.ok(!durable.some(event => ['tool/call', 'tool/result', 'llm/retry'].includes(event.type)));
    const messages = only('assistant/message');
    const turns = only('turn/end');
    assert.deepEqual(turns.map(row => row.data.reason.kind), messages.map(() => 'completed'));
    assert.deepEqual(publicEvents.filter(row => row.type === 'assistant/message' || row.type === 'turn/end'),
      durable.filter(row => row.type === 'assistant/message' || row.type === 'turn/end'));
    const usages = messages.map(row => {
      const chunks = row.data.stream.filter(record => record.type === 'chunk' && record.chunk.type === 'usage');
      assert.deepEqual(chunks.map(record => record.chunk.usage), [row.data.usage]);
      return row.data.usage;
    });
    assert.deepEqual(projection.values.sessionStats.lastUsage, usages.at(-1));
    if (cold) assert.equal(ctx.sessions.get(ref.sessionId), undefined);
    return {projection, publicEvents, durable, usages};
  };
  const assertMeasured = (usage, provider, at) => {
    assert.deepEqual([usage.inputTokens, usage.outputTokens, usage.totalTokens, usage.cacheReadTokens ?? 0,
      usage.cacheWriteTokens ?? 0], [8, 2, 10, 0, 0]);
    const {provider:actualProvider, model:actualModel, origin:actualOrigin, at:actualAt, standardRateEligible} = usage.route;
    assert.deepEqual({provider:actualProvider, model:actualModel, origin:actualOrigin, at:actualAt, standardRateEligible},
      {provider, model, origin, at, standardRateEligible:true});
  };

  let refs, saved;
  if (cold) {
    saved = JSON.parse(await readFile(state, 'utf8'));
    refs = saved.refs;
  } else {
    const {credentialRef} = await import('@deepseek-ai/dsh-credentials');
    await ctx.credentials.set(credentialRef(keyRef), secret);
    const {ref:workspaceRef} = await ctx.gxdeWorkspace.openDirectory(root.workspace);
    refs = [await makeSession(workspaceRef, official), await makeSession(workspaceRef, quoted)];
    for (const [i, at] of requestTimes.entries()) {
      stage = 'messages-request-' + i;
      await prompt(refs[0], official, at);
    }
    stage = 'quoted-request';
    await prompt(refs[1], quoted, cutoff);
  }
  stage = 'durable-boundaries';
  const snapshots = await Promise.all(refs.map(snapshot));
  if (cold) assert.deepEqual(snapshots, saved.snapshots, 'Cold read must preserve earlier fees and absent estimates');
  const [bounded, explicit] = snapshots;
  assert.equal(bounded.usages.length, requestTimes.length);
  assert.deepEqual(bounded.projection.values.sessionStats.reportedTotals, {});
  for (const [i, usage] of bounded.usages.entries()) {
    stage = 'durable-messages-' + i;
    assertMeasured(usage, official, requestTimes[i]);
    assert.equal(Object.hasOwn(usage.route, 'pricing'), false);
    assert.equal(Object.hasOwn(usage, 'reportedCost'), false);
    if (i === 0) assertHistorical(usage.estimatedCost);
    else assert.equal(Object.hasOwn(usage, 'estimatedCost'), false, new Date(requestTimes[i]).toISOString());
  }
  stage = 'durable-configured-quote';
  assert.equal(explicit.usages.length, 1);
  const [quotedUsage] = explicit.usages;
  assertMeasured(quotedUsage, quoted, cutoff);
  assert.deepEqual(quotedUsage.route.pricing, pricing);
  assert.deepEqual(quotedUsage.estimatedCost, {amount:0.038, currency:'CAD', source:'custom', revision:pricing.revision,
    perTokens:1000, at:cutoff, rate:pricing});
  assert.deepEqual(quotedUsage.reportedCost, reportedCost);
  assert.deepEqual(explicit.projection.values.sessionStats.reportedTotals, {USD:0.125});

  stage = 'explicit-comparison';
  const frozen = {events, activations};
  const actual = bounded.usages.at(-1);
  const peak = Date.parse('2026-12-11T01:00:00Z'), lunch = Date.parse('2026-12-11T04:00:00Z');
  const compare = async at => {
    const result = await ctx.gxdeWorkspace.compareUsage(refs[0], {origin, model, at}, AbortSignal.timeout(5000));
    assert.equal(result.kind, 'reference-estimate'); assert.deepEqual(result.actual, actual);
    assert.deepEqual(result.comparison.map(row => row.at), at);
    return result.comparison.map(row => row.estimate);
  };
  const boundary = await compare([reviewed, cutoff]), periods = await compare([peak, lunch]);
  const upper = await compare([calendarEnd - 1, calendarEnd]);
  assertHistorical(boundary[0]); assertProjection(boundary[1], cutoff, 'off-peak', 0.000016);
  assertProjection(periods[0], peak, 'peak', 0.000032); assertProjection(periods[1], lunch, 'off-peak', 0.000016);
  assertProjection(upper[0], calendarEnd - 1, 'off-peak', 0.000016); assert.equal(upper[1], null);
  const comparisons = {boundary, periods, upper};
  if (cold) assert.deepEqual(comparisons, saved.comparisons);
  assert.deepEqual(await Promise.all(refs.map(snapshot)), snapshots, 'A what-if estimate must not write to either history');
  assert.deepEqual({events, activations}, frozen);
  if (cold) assert.equal(activations, 0);
  else await writeFile(state, JSON.stringify({refs, snapshots, comparisons}), {flag:'wx', mode:0o600});
  assert.equal(requests, cold ? 0 : requestTimes.length + 1); assert.equal(streams, requests);
  assert.equal(host.network.blocked, 0);
  report = {cold, requests, streams, historyUnchanged:true, blockedNetwork:0,
    actual:bounded.usages.map(({route, estimatedCost}) => ({at:route.at, estimate:estimatedCost ?? null})),
    quoted:{estimate:quotedUsage.estimatedCost, reportedCost:quotedUsage.reportedCost}, comparisons};
} catch (error) {
  const line = /\/bounded-tariff-host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  failure = line ? stage + '-line-' + line : stage;
} finally {
  restoreClock?.();
  try { if (host) { await host.close(); assert.equal(host.network.blocked, 0); } }
  catch { failure ??= 'shutdown'; }
}
if (failure) {
  errorOutput('GXDE_NATIVE_USAGE_FAILED ' + failure + '\n'); process.exitCode = 1;
} else output('GXDE_BOUNDED_TARIFF_PROOF ' + JSON.stringify(report) + '\n');
