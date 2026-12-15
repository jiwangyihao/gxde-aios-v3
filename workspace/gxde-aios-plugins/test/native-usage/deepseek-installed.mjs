// One real installed session. The model receivers own the wire observations;
// the client reads back settled events through the installed HTTP controller.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {writeSync} from 'node:fs';
import {glob, mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {networkInterfaces} from 'node:os';

const phase = process.argv[2], cold = phase === 'cold';
assert.ok(cold || phase === 'warm');
assert.equal(process.cwd(), '/tmp/home');
assert.equal(process.env.DSH_HOME, '/tmp/home/dsh');
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
const installed = createRequire('/runtime/scripts/start-host.mjs');
const native = 'deepseek-official', control = 'price-control';
const flash = 'deepseek-flash', pro = 'deepseek-v4-pro';
const sha = value => createHash('sha256').update(value).digest('hex');
const emit = value => writeSync(3, JSON.stringify({phase, ...value}) + '\n');
const keyRef = slot => `SYNTHETIC_${slot}_KEY`;
const origins = {}, keys = {}, servers = [], calls = [], streams = [];
let host, active, receiverError, stage = 'boot', events = 0;

function messages({model, effort, id, counts}) {
  const [input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens] = counts;
  const usage = {input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens};
  const frames = [{type:'message_start', message:{type:'message', role:'assistant', id, model, content:[],
    stop_reason:null, stop_sequence:null, usage:{...usage, output_tokens:output_tokens === undefined ? undefined : 0}}}];
  const thinking = effort !== 'off';
  if (thinking) frames.push(
    {type:'content_block_start', index:0, content_block:{type:'thinking', thinking:''}},
    {type:'content_block_delta', index:0, delta:{type:'thinking_delta', thinking:`thought ${id}`}},
    {type:'content_block_stop', index:0});
  const index = Number(thinking);
  frames.push({type:'content_block_start', index, content_block:{type:'text', text:''}},
    {type:'content_block_delta', index, delta:{type:'text_delta', text:`answer ${id}`}},
    {type:'content_block_stop', index},
    {type:'message_delta', delta:{stop_reason:'end_turn', stop_sequence:null}, ...(counts.length ? {usage} : {})},
    {type:'message_stop'});
  return frames.map(f => `event: ${f.type}\ndata: ${JSON.stringify(f)}\n\n`).join('');
}

function completions({id, model, counts, bill}) {
  const [input, output, , write] = counts;
  const usage = {prompt_tokens:input + write, completion_tokens:output, total_tokens:input + output + write,
    prompt_tokens_details:{cache_write_tokens:write}, ...bill};
  return [{choices:[{index:0, delta:{role:'assistant', content:`answer ${id}`}, finish_reason:null}]},
    {choices:[{index:0, delta:{}, finish_reason:'stop'}]}, {choices:[], usage}]
    .map(f => 'data: ' + JSON.stringify({id, model, created:1, object:'chat.completion.chunk', ...f}) + '\n\n')
    .join('') + 'data: [DONE]\n\n';
}

async function listen(slot, port = 0) {
  keys[slot] = randomUUID();
  const server = createServer(async (req, res) => {
    calls.push(slot);
    try {
      const p = active;
      assert.ok(!cold && p && p.slot === slot && !p.received);
      assert.equal(req.method, 'POST');
      assert.equal(req.socket.remoteAddress, '127.0.0.1');
      let raw = '';
      for await (const bytes of req) raw += bytes;
      const body = JSON.parse(raw);
      assert.equal(body.model, p.model);
      assert.equal(body.stream, true);
      assert.equal(body.messages.filter(m => m.role === 'user' && JSON.stringify(m.content).includes(p.id)).length, 1);
      if (p.provider === native) {
        assert.equal(req.url, '/anthropic/v1/messages');
        assert.ok(req.headers['x-api-key'] === keys[slot] && !req.headers.authorization);
        assert.equal(req.headers['x-deepseek-harness-session-id'], p.sessionId);
        assert.equal(body.thinking.type, p.effort === 'off' ? 'disabled' : 'enabled');
        if (p.effort === 'off') assert.ok(!Object.hasOwn(body, 'output_config'));
        else assert.equal(body.output_config.effort, p.effort);
      } else {
        assert.equal(req.url, '/v1/chat/completions');
        assert.ok(req.headers.authorization === 'Bearer ' + keys[slot] && !req.headers['x-api-key']);
        assert.equal(body.reasoning_effort, p.effort);
      }
      p.received = Date.now();
      res.writeHead(200, {'content-type':'text/event-stream'});
      res.end(p.provider === native ? messages(p) : completions(p));
    } catch (error) {
      receiverError ??= error;
      res.writeHead(400).end();
    }
  });
  servers.push(server);
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  origins[slot] = 'http://127.0.0.1:' + server.address().port;
}

async function client(ctx) {
  const login = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.equal(login.hostname, '127.0.0.1');
  const response = await fetch(login, {redirect:'manual'});
  const cookie = response.headers.getSetCookie().map(v => v.split(';')[0]).find(v => v.startsWith('dsh-auth-'));
  await response.body?.cancel();
  assert.ok(cookie && [302, 303].includes(response.status));
  return async (method, args = {}) => {
    const rpcId = randomUUID();
    const r = await fetch(login.origin + '/api/' + method, {method:'POST', redirect:'error',
      signal:AbortSignal.timeout(15000), headers:{cookie, 'content-type':'application/json'},
      body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
    const frame = await r.json();
    assert.equal(r.status, 200);
    assert.equal(frame.rpcId, rpcId);
    assert.ok(frame.result.ok, method);
    return frame.result.value;
  };
}

function checkUsage(p, usage) {
  const {route, estimatedCost, reportedCost, ...tokens} = usage;
  const [input, output, read, write] = p.counts;
  const expected = {inputTokens:input ?? 0, outputTokens:output ?? 0};
  if (read || (read === 0 && p.provider === native)) expected.cacheReadTokens = read;
  if (write || (write === 0 && p.provider === native)) expected.cacheWriteTokens = write;
  if (output === undefined) expected.missingTokens = input === undefined ? {input:true, output:true} : {output:true};
  else {
    expected.totalTokens = input + output + read + write;
    if (!expected.totalTokens) expected.zeroTokensReported = true;
  }
  assert.deepEqual(tokens, expected);
  assert.equal(route.origin, origins[p.slot]);
  assert.equal(route.provider, p.provider);
  assert.equal(route.model, p.model);
  assert.ok(!route.standardRateEligible && p.before <= route.at && route.at <= p.received);
  assert.deepEqual(route.pricing, p.rate);
  assert.deepEqual(reportedCost, p.bill && {source:'upstream', amount:p.bill.cost, currency:p.bill.currency});
  if (p.estimate === undefined) assert.equal(estimatedCost, undefined);
  else {
    assert.deepEqual(estimatedCost.rate, p.rate);
    assert.equal(estimatedCost.at, route.at);
    assert.equal(estimatedCost.amount, p.estimate);
    for (const key of ['currency','perTokens','revision','source']) assert.equal(estimatedCost[key], p.rate[key]);
  }
}

async function replay() {
  const previous = cold ? JSON.parse(await readFile('history.json', 'utf8')) : null;
  for (const slot of ['A','B','C']) await listen(slot, previous?.ports[slot]);
  const {prepareProfile} = await import(installed.resolve('@deepseek-ai/dsh/profile-boot'));
  const {startHost} = await import('/runtime/scripts/start-host.mjs');
  if (!cold) {
    await mkdir('project');
    const profile = prepareProfile('web');
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
      {id:'web-runtime', config:{openBrowser:false, printUrl:false, surfaceContext:false}},
      {id:'session-controller', config:{nativeOpen:false}},
      ...['ds-harness-remote','gxde-plugin-remote-companion','session-title-llm','session-title-first-prompt-llm',
        'session-title-all-prompts'].map(id => ({id, disabled:true})),
      {id:'deepseek-account', config:{platformOrigin:origins.A, inferenceOrigin:origins.A, allowLoopbackHttp:true}}
    ]));
  }
  host = await startHost({args:['--port', '0']});
  const {ctx} = host, rpc = await client(ctx);
  ctx.on('session/event', () => { events++; }, {global:true});
  ctx.on('llm/stream', async function* (options, next) {
    const sample = {sessionId:options.sessionId, provider:options.provider, model:options.model,
      effort:options.reasoningEffort, usage:[]};
    streams.push(sample);
    for await (const chunk of next()) {
      if (chunk.type === 'usage') sample.usage.push(chunk.usage);
      yield chunk;
    }
  }, {global:true, prepend:true});
  const settings = async ns => (await rpc('settings/describe')).namespaces.find(row => row.ns === ns);
  async function replace(ns, section) {
    await rpc('settings/replace', {ns, section, expectedRevision:(await settings(ns)).revision});
    assert.deepEqual((await settings(ns)).user, section);
  }
  const account = slot => ({baseURL:origins[slot] + '/anthropic', apiKeyEnv:keyRef(slot)});
  const catalog = () => rpc('catalogMetadata/read', {request:{provider:control}});
  const ref = previous?.ref ?? {};
  const history = previous?.history ?? [];
  const totals = previous?.totals ?? {};
  async function snapshot() {
    const {sessionId} = ref;
    const page = await rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:128}});
    assert.equal(page.hasMore, false);
    const log = page.records.filter(r => r.type === 'event').map(r => r.event);
    const rows = log.filter(e => e.type === 'assistant/message');
    assert.ok(!log.some(e => ['llm/retry','assistant/attempt','tool/call'].includes(e.type)));
    assert.equal(rows.length, history.length + Number(!!active));
    assert.deepEqual(rows.slice(0, history.length).map(row => sha(JSON.stringify(row))), history);
    const {values} = await rpc('session/projections', {request:{sessionId}});
    assert.deepEqual(values.sessionStats.lastUsage, rows.at(-1).data.usage);
    assert.deepEqual(values.sessionStats.reportedTotals, totals);
    const files = await Array.fromAsync(glob(`dsh/sessions/*/${sessionId}/session.v*.jsonl.zstd`));
    assert.equal(files.length, 1);
    const digest = {events:sha(JSON.stringify(log)), durable:sha(await readFile(files[0])),
      projection:sha(JSON.stringify([values.modelSelection, values.sessionStats]))};
    return {log, row:rows.at(-1), selection:values.modelSelection.lastUsed, digest};
  }
  if (cold) {
    stage = 'cold-read';
    assert.deepEqual((await settings('llm-deepseek')).user, account('A'));
    assert.deepEqual((await catalog()).models[0].pricing, previous.rate);
    assert.deepEqual((await snapshot()).digest, previous.digest);
    assert.equal(ctx.sessions.get(ref.sessionId), undefined);
    return previous.digest;
  }

  stage = 'configure';
  const {credentialRef} = await import(installed.resolve('@deepseek-ai/dsh-credentials'));
  for (const slot of Object.keys(keys)) await ctx.credentials.set(credentialRef(keyRef(slot)), keys[slot]);
  await replace('llm-deepseek', account('A'));
  await replace('llm-pi-ai', {providers:{[control]:{api:'openai-completions', baseURL:origins.C + '/v1',
    apiKeyEnv:keyRef('C'), models:[{id:flash, contextWindow:1048576, input:['text'], maxTokens:256,
      reasoningEfforts:{low:'low', high:'high'}, compat:{supportsReasoningEffort:true}}],
    retryPolicy:{mode:'normal', maxRetries:0}}}});
  const {workspaceId} = (await ctx.gxdeWorkspace.openDirectory('/tmp/home/project')).ref;
  const {sessionId} = await rpc('session/create', {request:{workspaceId, agentPreset:'standard'}});
  Object.assign(ref, {sessionId, workspaceId, hostId:ctx.gxdeWorkspace.hostId});
  let rate;
  async function price(input, output) {
    stage = 'change-price';
    const before = await snapshot();
    const {provider, revision, snapshot:source, subject, models} = await catalog();
    const pricing = {currency:'CNY', perTokens:1000000, input, output, cachedRead:input / 50,
      source:'custom', origin:origins.C, revision:randomUUID()};
    await rpc('catalogMetadata/save', {request:{provider, revision, snapshot:source, subject, models:[{...models[0], pricing}]}});
    const saved = (await catalog()).models[0].pricing;
    assert.deepEqual(saved, {...pricing, revision:saved.revision});
    assert.notEqual(saved.revision, rate?.revision);
    rate = saved;
    assert.deepEqual((await snapshot()).digest, before.digest);
  }
  async function send(slot, model, effort, counts, bill, estimate) {
    stage = `${history.length + 1}-${slot}-${effort}`;
    const provider = slot === 'C' ? control : native, id = randomUUID();
    const selection = {provider, model, reasoningEffort:effort};
    await rpc('session/selectModel', {request:{sessionId, ...selection}});
    const p = active = {slot, model, effort, counts, bill, estimate, provider, id, sessionId,
      rate:provider === control ? rate : undefined, before:Date.now()};
    const result = await rpc('session/prompt', {request:{sessionId, requestId:id, mode:'queue', content:[{type:'text', text:`sample ${id}`}]}});
    assert.equal(result.accepted, true);
    assert.equal((await rpc('session/wait', {request:{sessionId, timeoutMs:12000}})).reason, 'idle');
    if (receiverError) throw receiverError;
    assert.ok(p.received && calls.length === history.length + 1 && calls.length === streams.length);
    await ctx.sessions.flush(ctx.sessions.get(sessionId));
    if (bill) totals[bill.currency] = (totals[bill.currency] ?? 0) + bill.cost;
    const {log, row, selection:last} = await snapshot();
    const header = log.findLast(e => e.type === 'request/header' && e.seq < row.seq).data.header.config;
    for (const [name, value] of Object.entries(selection)) assert.equal(header[name], value);
    assert.deepEqual(last, selection);
    assert.equal(log.findLast(e => e.type === 'user/message' && e.data.source?.kind === 'user').data.source.rpcId, id);
    const end = log.findLast(e => e.type === 'turn/end');
    assert.equal(end.data.reason.kind, 'completed');
    assert.equal(end.data.turn, row.data.turn);
    const {message, usage, stream} = row.data;
    assert.deepEqual(message.content.map(b => [b.type,b.text]), [
      ...(provider === native && effort !== 'off' ? [['reasoning', `thought ${id}`]] : []), ['text', `answer ${id}`]]);
    assert.deepEqual(stream.filter(c => c.type === 'chunk' && c.chunk.type === 'usage').map(c => c.chunk.usage), [usage]);
    const observed = streams.at(-1);
    assert.equal(observed.usage.length, 1);
    assert.deepEqual([observed.sessionId, observed.provider, observed.model, observed.effort], [sessionId, provider, model, effort]);
    const {estimatedCost, ...measured} = usage;
    const {estimatedCost:streamEstimate, ...streamed} = observed.usage[0];
    assert.deepEqual(JSON.parse(JSON.stringify(streamed)), measured);
    if (streamEstimate) assert.deepEqual(streamEstimate, estimatedCost);
    checkUsage(p, usage);
    if (provider === native && model === flash) {
      const query = {origin:'https://api.deepseek.com', model, at:[Date.UTC(2026,8,15,3,59), Date.UTC(2026,8,15,4)]};
      const comparison = await ctx.gxdeWorkspace.compareUsage(ref, query, AbortSignal.timeout(5000));
      assert.deepEqual(comparison.actual, usage);
      assert.deepEqual(comparison.comparison.map(c => c.estimate?.amount ?? null), counts[3] ? [null,null] : [0.00014644,0.00007322]);
    }
    history.push(sha(JSON.stringify(row)));
    emit({turn:row.data.turn, request:sha(id), slot, model, effort, counts, total:usage.totalTokens ?? null,
      reported:usage.reportedCost ?? null, estimated:estimatedCost?.amount ?? null, revision:estimatedCost?.revision ?? null});
    active = undefined;
  }
  await send('A', flash, 'high', [37,9,11,0]);
  await price(2, 8);
  await send('C', flash, 'low', [37,9,0,0], {cost:0, currency:'USD'}, 0.000146);
  await replace('llm-deepseek', account('B'));
  await send('B', flash, 'off', [37,9,11,0]);
  await send('B', flash, 'max', [37,9,11,3]);
  await price(1, 4);
  await send('C', flash, 'high', [37,9,0,0], undefined, 0.000073);
  await send('C', flash, 'low', [37,9,0,3], {cost:0.125, currency:'CAD'});
  await send('B', pro, 'low', [8,2,4,0]);
  await send('B', pro, 'high', [0,0,0,0]);
  await replace('llm-deepseek', account('A'));
  await send('A', pro, 'max', [7,undefined,0,0]);
  await send('A', pro, 'low', []);
  await send('A', pro, 'high', [11,5,2,0]);
  stage = 'save-history';
  const {digest} = await snapshot();
  const ports = Object.fromEntries(Object.entries(origins).map(([slot, url]) => [slot, Number(new URL(url).port)]));
  await writeFile('history.json', JSON.stringify({ports, ref, digest, history, rate, totals}), {flag:'wx'});
  return digest;
}

try {
  let digest;
  try { digest = await replay(); } finally {
    await host?.shutdown.shutdown(0);
    await Promise.all(servers.map(s => new Promise(resolve => { s.close(resolve); s.closeAllConnections(); })));
  }
  assert.equal(calls.length, cold ? 0 : 11);
  assert.equal(streams.length, calls.length);
  if (cold) assert.equal(events, 0);
  emit({requests:calls.length, streams:streams.length, events, digest});
} catch (error) {
  // Never serialize Host errors, settings, headers or the profile.
  const lines = (receiverError ?? error).stack?.match(/case\.mjs:\d+/g);
  emit({failed:stage, lines});
  process.exitCode = 1;
}
