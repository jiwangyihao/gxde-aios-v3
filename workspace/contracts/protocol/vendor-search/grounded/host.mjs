// A real installed DSH session and its passive cold reader. Only HTTP peers are synthetic.
import { googleFollowUp, vector } from './vectors.mjs';
import assert from 'node:assert/strict';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, readdir, readlink, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import net from 'node:net';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';

const hash = value => createHash('sha256').update(value).digest('hex');
const home = process.cwd(), out = '/mnt/run/', ns = 'llm-pi-ai';
const phase = process.argv[2], hot = phase === 'hot';
assert.ok(hot || phase === 'cold');
const bytes = await readFile(out + 'boundary.json'), proof = JSON.parse(bytes);
const { row } = proof;
assert.equal(proof.schema, 'grounded-search-v1');
const spec = vector(row, proof.paired);
assert.equal(process.argv.length, 3); assert.equal(process.getuid(), 1000);
assert.equal(process.execPath, '/mnt/host/node_modules/node/bin/node');
assert.equal(fileURLToPath(import.meta.url), '/mnt/cases/' + row + '/host.mjs');
assert.equal(hash(await readFile(new URL(import.meta.url))), proof.inputSha256['host.mjs']);
assert.equal(home, proof.home); assert.equal(home, process.env.HOME);
assert.match(home, /^\/tmp\/grounded-[\w-]+$/);
for (const kind of ['net','mnt','pid']) assert.equal(await readlink('/proc/self/ns/' + kind), proof.namespaces[kind]);
process.umask(0o077);
if (hot) {
  assert.deepEqual(await readdir(home), []);
  for (const dir of ['dsh','agents','state','config','data','runtime','cache','tmp','workspace']) await mkdir(join(home, dir));
}

function networkBoundary(initial) {
  const allowed = new Set(), restorers = [], network = {blocked: 0};
  const add = value => {
    const url = new URL(value);
    assert.ok(url.protocol === 'http:' && url.hostname === '127.0.0.1' && Number(url.port) > 0 && !url.username && !url.password,
      'Fixtures require explicit private loopback listeners');
    allowed.add(url.origin);
  };
  initial.forEach(add);
  function replace(obj, key, fn) {
    const original = obj[key]; restorers.push(() => { obj[key] = original; }); obj[key] = fn(original);
  }
  function deny(kind) {
    const error = new Error('Context fixture denied a non-fixture operation'); network.blocked++;
    const owner = /\/node_modules\/@deepseek-ai\/(dsh-[a-z0-9-]+)\/lib\/[^:\n]+:(\d+):\d+/.exec(error.stack ?? '');
    network.firstDenied ??= kind + (owner ? '_' + owner[1] + '_' + owner[2] : '');
    throw error;
  }
  replace(globalThis, 'fetch', original => function(input, init) {
    const url = new URL(input instanceof Request ? input.url : input);
    if (!allowed.has(url.origin) || url.username || url.password) return deny('fetch');
    return original(input, init);
  });
  replace(net.Socket.prototype, 'connect', original => function(...args) {
    const option = Array.isArray(args[0]) ? args[0][0] : args[0];
    const {host, port, path} = typeof option === 'object' && option !== null ? option : {host: args[1], port: option};
    if (path || host !== '127.0.0.1' || !allowed.has('http://127.0.0.1:' + port)) return deny('socket');
    return original.apply(this, args);
  });
  for (const resolver of [dns, dns.promises]) {
    replace(resolver, 'lookup', original => function(host, ...args) {
      if (host !== '127.0.0.1') return deny('dns'); return original.call(this, host, ...args);
    });
    for (const key of Object.keys(resolver).filter(key => key.startsWith('resolve') || key === 'reverse')) replace(resolver, key, () => () => deny('dns'));
  }
  for (const key of ['connect', 'send']) replace(dgram.Socket.prototype, key, () => () => deny('udp'));
  for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) replace(childProcess, key, () => () => deny(key));
  syncBuiltinESMExports();
  return {add, network, restore() { for (const undo of restorers.reverse()) undo(); syncBuiltinESMExports(); }};
}

const report = {schema:'grounded-session-v1', row, phase, pid:process.pid, status:'INCOMPLETE',
  boundarySha256:hash(bytes), wire:[], invalidRequests:0, deviceVerdict:null};
if (proof.paired) report.paired = true;
const prior = hot ? undefined : JSON.parse(await readFile(out + 'hot.json', 'utf8'));
if (prior) { assert.equal(prior.status, 'PASS'); assert.equal(prior.boundarySha256, report.boundarySha256); }
const route = {provider:'deepseek', model:'deepseek-flash'};
const selected = spec.provider, alternate = 'deepseek-official';
const refs = {model:'QA_MODEL_KEY', api:'QA_API_KEY', messages:'QA_MESSAGES_KEY',
  google:'QA_GOOGLE_SEARCH_KEY', dashscope:'QA_DASHSCOPE_SEARCH_KEY'};
const keys = hot ? Object.fromEntries(Object.keys(refs).map(id => [id, randomBytes(24).toString('hex')])) : {};
const clean = text => Object.values(keys).every(k => !text.includes(k));
const scenarios = proof.googleTurns ? [spec, googleFollowUp(proof.googleTurns)] : [spec];
const plans = scenarios.map((sample, index) => ({sample, index, ...(hot && {
  query:'local-query-' + randomUUID(), prompt:'Local source check ' + randomUUID(),
  callId:'call_' + randomUUID().replaceAll('-', ''), requestId:randomUUID(),
})}));
let current, viewer, viewerExit;
const servers = [], origins = {}, tools = [];
const textOf = content => typeof content === 'string' ? content : content.filter(b => b.type === 'text').map(b => b.text).join('\n');
const digest = value => hash(JSON.stringify(value, (_,v) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v));
let stage = 'listeners', host, fence;
function fail(error) {
  const line = /\/host\.mjs:(\d+):/.exec(error?.stack ?? '')?.[1];
  report.failure ??= {stage, line:line && Number(line)};
}

async function listen(receiver) {
  const server = createServer(async (req, res) => {
    const row = {receiver, stage};
    const index = report.wire.length - (current?.index ?? 0) * 3;
    report.wire.push(row);
    try {
      assert.ok(hot && stage === 'prompt'); assert.equal(req.socket.remoteAddress, '127.0.0.1');
      const {sample, query, prompt, callId} = current;
      if (proof.googleTurns) Object.assign(row, {turn:current.index + 1, callId});
      assert.equal(receiver, ['model',spec.target,'model'][index]); assert.equal(req.method, 'POST');
      const path = receiver === 'model' ? '/v1/chat/completions' : spec.path;
      assert.equal(req.url, path);
      const {authorization, 'x-goog-api-key':googleKey, ...rest} = req.headers;
      assert.ok(!rest.cookie && !rest['x-dsh-auth-token'] && !rest['openai-organization'] && !rest['openai-project']);
      assert.ok(receiver === 'google' ? !authorization && googleKey === keys.google
        : !googleKey && authorization === 'Bearer ' + keys[receiver]);
      const parts = []; let length = 0;
      for await (const chunk of req) { length += chunk.length; assert.ok(length <= 524288); parts.push(chunk); }
      const raw = Buffer.concat(parts).toString('utf8'); assert.ok(clean(raw + JSON.stringify(rest)));
      const body = JSON.parse(raw);
      Object.assign(row, {method:req.method, path, matchingSource:true, requestSha256:hash(raw)});
      if (receiver === spec.target) {
        Object.assign(row, sample.respond(body, query, res), {querySha256:hash(query), status:res.statusCode});
        return;
      }
      assert.equal(body.model, route.model); assert.equal(body.stream, true);
      assert.equal(body.tools.filter(t => t.function?.name === 'web_search').length, 1);
      const user = body.messages.filter(m => m.role === 'user' && textOf(m.content) === prompt);
      assert.equal(user.length, 1);
      // Prior turns are valid model context, not calls made for this question.
      const suffix = body.messages.slice(body.messages.indexOf(user[0]) + 1);
      const replies = suffix.filter(m => m.role === 'tool');
      const calls = suffix.flatMap(m => m.tool_calls ?? []);
      assert.equal(replies.length, index === 0 ? 0 : 1); assert.equal(calls.length, replies.length);
      row.status = 200; row.promptSha256 = hash(prompt);
      const id = randomUUID();
      const send = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id, object:'chat.completion.chunk',
        created:1, model:route.model, choices:[{index:0, delta, finish_reason}]}) + '\n\n');
      res.writeHead(200, {'content-type':'text/event-stream'});
      if (index === 0) {
        const call = {index:0, id:callId, type:'function', function:{name:'web_search', arguments:JSON.stringify({queries:[query]})}};
        row.callId = callId; row.querySha256 = hash(query);
        send({role:'assistant', content:null, tool_calls:[call]}, null); send({}, 'tool_calls');
      } else {
        assert.equal(calls[0].function.name, 'web_search'); assert.equal(calls[0].id, callId);
        assert.deepEqual(JSON.parse(calls[0].function.arguments), {queries:[query]});
        assert.equal(replies[0].tool_call_id, callId);
        const toolText = textOf(replies[0].content);
        checkToolText(toolText, sample);
        const answer = sample.reply;
        row.toolTextSha256 = hash(toolText); row.callId = callId; row.replySha256 = hash(answer);
        send({role:'assistant', content:answer}, null); send({}, 'stop');
      }
      res.end('data: [DONE]\n\n');
    } catch (error) {
      report.invalidRequests++; fail(error);
      if (!res.headersSent) res.writeHead(400);
      res.end();
    }
  });
  server.listen(prior?.ports[receiver] ?? 0, '127.0.0.1'); await once(server, 'listening'); servers.push(server);
  origins[receiver] = 'http://127.0.0.1:' + server.address().port;
}

function checkToolText(toolText, sample) {
  if (sample.missing) {
    assert.match(toolText, /Google Search returned no verifiable grounded answer/);
    assert.ok(!toolText.includes('Unverified vendor text.') && !toolText.includes(spec.content));
    assert.doesNotMatch(toolText, /https?:\/\/|\[\d+\]/);
    return;
  }
  assert.equal(toolText.split(sample.content).length, 2);
  for (const {url} of sample.sources) assert.equal(toolText.split(url).length, 2);
  if (proof.googleTurns) {
    assert.deepEqual([...toolText.matchAll(/\]\((https?:\/\/[^)]+)\)/g)].map(m=>m[1]), sample.sources.map(s=>s.url));
    for (const other of scenarios) {
      if (other !== sample && other.content) assert.ok(!toolText.includes(other.content));
    }
  }
}

function audit(log, {sample, index, requestId, callId, query}) {
  const all = type => log.filter(e => e.type === type);
  const one = type => { const rows = all(type); assert.equal(rows.length, 1); return rows[0]; };
  const start = one('turn/start'), end = one('turn/end'), call = one('tool/call'), result = one('tool/result');
  const users = all('user/message').filter(e => e.data.source?.rpcId);
  const messages = all('assistant/message');
  assert.equal(users.length, 1); assert.equal(messages.length, 2);
  assert.equal(all('web/deepseek-search-llm-request').length, 0);
  assert.equal(all('llm/retry').length, 0); assert.equal(all('assistant/attempt').length, 0);
  assert.equal(all('step/start').length, 2); assert.equal(all('step/end').length, 2);
  const [user] = users, [invocation, reply] = messages;
  const fn = invocation.data.message.content.filter(block => block.type === 'tool-call');
  assert.equal(fn.length, 1); assert.equal(fn[0].id, call.data.callId); assert.equal(fn[0].name, 'web_search');
  const args = JSON.parse(call.data.arguments);
  assert.deepEqual(JSON.parse(fn[0].arguments), args); assert.equal(args.queries.length,1);
  assert.equal(call.data.name, 'web_search'); assert.equal(call.data.callId, result.data.message.toolCallId);
  assert.deepEqual(result.sourceEventSeqs, [call.seq]);
  const failed = sample.missing === true;
  assert.equal(result.data.message.isError, failed);
  const evidenceType = 'plugin:gxde-grounded-web/search';
  const source = failed ? null : one(evidenceType);
  const querySha256 = hash(args.queries[0]);
  if (failed) {
    assert.equal(all(evidenceType).length, 0);
    assert.equal(result.data.error.code, 'WEB_PROVIDER_ERROR');
    assert.equal(result.data.meta?.answer, undefined);
    assert.deepEqual(result.data.meta?.sources ?? [], []);
  } else {
    assert.equal(source.ignorable, true); assert.equal(source.data.callId, call.data.callId);
    assert.ok(call.seq < source.seq && source.seq < result.seq);
    assert.deepEqual(source.data, {callId:call.data.callId, provider:selected,
      model:spec.isGoogle ? 'gemini-2.5-flash' : 'qwen3.8-flash', querySha256,
      answerSha256:hash(sample.content), urls:sample.sources.map(s=>s.url), ...sample.evidence});
    assert.deepEqual(result.data.meta, {sources:sample.sources, truncated:false, answer:sample.content});
  }
  const toolText = textOf(result.data.message.content);
  checkToolText(toolText, sample);
  assert.equal(textOf(reply.data.message.content), sample.reply);
  assert.ok(start.seq < user.seq && user.seq < invocation.seq && invocation.seq < call.seq &&
    call.seq < result.seq && result.seq < reply.seq && reply.seq < end.seq);
  for (const e of [call,result,invocation,reply,end]) assert.equal(e.data.turn, start.data.turn);
  assert.equal(end.data.reason.kind, 'completed');
  for (const m of messages) {
    assert.equal(m.data.message.source.provider, route.provider); assert.equal(m.data.message.source.model, route.model);
  }
  const record = {eventSha256:digest(log.filter(e=>e.seq <= end.seq)), requestId:user.data.source.rpcId,
    promptSha256:hash(textOf(user.data.content)), querySha256, toolTextSha256:hash(toolText),
    callId:call.data.callId, tool:call.data.name, toolCalls:all('tool/call').length,
    ...(proof.googleTurns ? {error:result.data.error?.code ?? null} : {searchCount:spec.isGoogle ? 1 : source.data.searchCount}),
    evidence:source?.data ?? null, meta:result.data.meta ?? null, replySha256:hash(textOf(reply.data.message.content)),
    terminal:end.data.reason.kind, turn:start.data.turn,
    seq:{user:user.seq, invocation:invocation.seq, call:call.seq, evidence:source?.seq ?? null, result:result.seq, reply:reply.seq, end:end.seq}};
  if (hot) {
    const [first, search, next] = report.wire.slice(index*3, index*3+3);
    assert.equal(args.queries[0], query);
    assert.equal(record.callId, callId);
    assert.equal(record.requestId, requestId); assert.equal(record.callId, first.callId);
    assert.equal(record.promptSha256, first.promptSha256); assert.equal(record.querySha256, search.querySha256);
    assert.equal(record.toolTextSha256, next.toolTextSha256); assert.equal(record.replySha256, next.replySha256);
    if (spec.isGoogle) {
      if (failed) assert.equal(search.supports, 0);
      else assert.equal(hash(source.data.original.map(part=>part.text).join('')), search.originalSha256);
    } else {
      assert.equal(search.doneIds.at(-1),search.finalId);
      assert.deepEqual(source.data.callIds,search.doneIds);
      assert.equal(search.reportedCount,record.searchCount);
    }
    assert.deepEqual(tools[index], {id:callId, isError:failed, digest:record.toolTextSha256, meta:record.meta});
  }
  return record;
}

function readTurns(log) {
  const starts = log.filter(e=>e.type === 'turn/start');
  assert.equal(starts.length, plans.length);
  if (!proof.googleTurns) return audit(log, plans[0]);
  const records = plans.map((plan, i) => {
    const from = i === 0 ? 0 : starts[i].seq;
    const until = starts[i+1]?.seq ?? Infinity;
    return audit(log.filter(e=>e.seq >= from && e.seq < until), plan);
  });
  for (const field of ['requestId','callId','querySha256','turn']) {
    assert.equal(new Set(records.map(r=>r[field])).size, records.length);
  }
  return {records, journalSha256:digest(log), events:log.length};
}

async function run() {
  for (const name of Object.keys(refs)) await listen(name);
  report.ports = Object.fromEntries(Object.entries(origins).map(([k,v]) => [k,Number(new URL(v).port)]));
  if (proof.googleTurns) {
    // The browser runs separately so its own loopback-only requests do not
    // require relaxing the Host's process and network fence.
    viewer = childProcess.fork('/mnt/grounded-cards.mjs', [phase], {stdio:['ignore','ignore','ignore','ipc']});
    viewerExit = once(viewer, 'exit');
  }
  fence = networkBoundary(Object.values(origins));
  const overlay = join(home, 'local.patch.json');
  const registration = '/tmp/grounded/grounded.patch.json';
  const contents = await readFile(registration);
  assert.equal(hash(contents),proof.registrationSha256);
  const config = JSON.parse(contents)[0].insert[0].config;
  config.google.baseURL = origins.google;
  config.dashscope.baseURL = origins.dashscope + '/compatible-mode/v1';
  for (const name of ['google','dashscope']) config[name].apiKeyEnv=refs[name];
  if (hot) {
    const disabled = ['session-title-llm','llm-deepseek','llm-deepseek-account','web-fetch-http','session-telemetry-otel',
      'workspace-changes','directory-picker','open-in-app',
      'desktop-product-telemetry','product-analytics','ds-harness-remote','gxde-plugin-remote-companion','dsh-go-bridge'];
    await writeFile(overlay, JSON.stringify([...disabled.map(id => ({id, disabled:true})),
      {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
      {id:'session-controller',config:{nativeOpen:false}}, {id:'agent-default-model',config:route},
      {id:ns,config:{providers:{[route.provider]:{baseURL:origins.model+'/v1', apiKeyEnv:refs.model,
        retryPolicy:{mode:'normal',maxRetries:0},models:[{id:route.model,input:['text'],contextWindow:262144,maxTokens:256}]}}}},
      {id:'web-search-deepseek',disabled:false,config:{apiKeyEnv:refs.messages, baseURL:origins.messages+'/anthropic/v1',
        model:'local-search',apiVersion:'2023-06-01',maxUses:1,maxTokens:64}},
      {id:'web-deepseek-api',disabled:false,config:{apiKeyEnv:refs.api,baseURL:origins.api+'/v1/tools',count:2,sendOriginalQuestion:false}},
      {id:'gxde-grounded-web',config},
    ]), {mode:0o600,flag:'wx'});
  }
  stage = 'start-host';
  const {startHost} = await import('/mnt/host/scripts/start-host.mjs');
  host = await startHost({args:['--port','0'], patchFiles:[registration,overlay]});
  const {ctx} = host;
  assert.equal(ctx.profileContext.name, 'web'); assert.ok(ctx.settings.writable && ctx.gxdeWorkspace);
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl())); fence.add(url);
  const login = await fetch(url, {redirect:'manual', signal:AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok([302,303].includes(login.status) && cookie, 'Native loopback login did not establish a cookie');
  await login.body?.cancel();
  async function rpcFrame(method, args = {}) {
    assert.match(method, /^[a-zA-Z][a-zA-Z0-9-]*\/[a-zA-Z][a-zA-Z0-9-]*$/);
    const rpcId = randomUUID();
    const res = await fetch(new URL('/api/' + method, url.origin), {method:'POST', redirect:'error', signal:AbortSignal.timeout(8000),
      headers:{cookie, 'content-type':'application/json'}, body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
    assert.equal(res.status, 200); const frame = await res.json();
    assert.ok(frame.type === 'server-response' && frame.rpcId === rpcId, 'Native control response not correlated');
    return frame;
  }
  async function rpc(method, args = {}) {
    const frame = await rpcFrame(method, args);
    if (!frame.result.ok) throw Object.assign(new Error('Native controller refused ' + method), {code:frame.result.error?.code});
    return frame.result.value;
  }
  const events = async sessionId => {
    const session = ctx.sessions.get(sessionId);
    if (session) await ctx.sessions.flush(session);
    const log = await ctx.sessionPersistence.open(sessionId, 'read');
    try { return (await log.read()).events; } finally { await log.close(); }
  };
  stage = 'settings';
  const settings = async () => (await rpc('settings/describe')).namespaces.find(v => v.ns === 'web');
  if (hot) {
    for (const [name,ref] of Object.entries(refs)) await rpc('credentials/set', {ref,value:keys[name]});
    const before = await settings();
    assert.equal(before.value.searchProvider, alternate);
    await rpc('settings/update', {ns:'web', patch:{searchProvider:selected}, expectedRevision:before.revision});
  }
  const web = await settings();
  assert.equal(web.value.searchProvider, selected); assert.equal(web.user.searchProvider, selected);
  assert.equal(ctx.web.config.searchProvider.get(), selected);
  report.selection = selected; report.ready = {};
  for (const id of [selected, alternate, 'deepseek-search-api']) {
    const provider = ctx.web.searchProviders.get(id);
    assert.ok(provider.available() && await provider.ready(route.provider)); report.ready[id] = true;
  }
  assert.equal(ctx.web.searchProviders.get(spec.isGoogle ? 'dashscope' : 'google-grounded').available(),false);
  assert.equal(report.wire.length, 0);
  if (hot) {
    const {workspace} = await rpc('workspace/create', {request:{path:join(home,'workspace')}});
    if (proof.googleTurns) report.workspaceId = workspace.workspaceId;
    report.sessionId = (await rpc('session/create', {request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}})).sessionId;
  } else report.sessionId = prior.sessionId;
  const {sessionId} = report;
  ctx.on('tools/result', (execution,result) => {
    if (execution.agent?.session.id === sessionId) tools.push({id:execution.callId,isError:result.isError,
      digest:hash(textOf(result.content)),meta:result.meta ?? null});
  }, {global:true});
  if (hot) for (const plan of plans) {
    const {requestId, prompt} = plan;
    current = plan;
    stage = 'prompt';
    assert.equal((await rpc('session/prompt', {request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:prompt}]}})).accepted,true);
    const waited = await rpc('session/wait',{request:{sessionId,timeoutMs:11000}});
    assert.equal(waited.reason,'idle'); assert.equal(waited.state.running,false); assert.deepEqual(waited.state.pendingInput,[]);
    assert.equal(report.wire.length, (plan.index+1)*3);
    current = undefined;
  }
  stage = 'durable-events';
  const log = await events(sessionId);
  report.history = readTurns(log);
  if (!hot) assert.deepEqual(report.history, prior.history);
  const projection = await rpc('session/projections', {request:{sessionId}});
  assert.equal(projection.kind,'sequenced');
  const {turns,steps,reportedTotals} = projection.values.sessionStats;
  assert.equal(turns,plans.length); assert.equal(steps,2*plans.length); report.stats = {turns,steps};
  if (proof.paired) {
    // Vendor server-use metadata is not a DSH model charge or a second tool.
    assert.deepEqual(reportedTotals,{});
    report.stats.reportedTotals = reportedTotals;
    if (!hot) assert.deepEqual(report.stats,prior.stats);
  }
  const page = await rpc('session/events',{request:{address:{kind:'session',sessionId},throughSeq:log.length-1,maxMessages:128}});
  assert.equal(page.hasMore,false); assert.equal(digest(page.records.map(r=>r.event)),digest(log));
  assert.equal((await settings()).value.searchProvider,selected);
  if (!hot) assert.equal(ctx.sessions.get(sessionId),undefined);
  if (proof.googleTurns) {
    stage = 'web-cards';
    viewer.send({login:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), sessionId,
      workspaceId:hot ? report.workspaceId : prior.workspaceId, records:report.history.records});
    const [code, signal] = await viewerExit;
    report.webExit = code;
    report.web = JSON.parse(await readFile(out + phase + '-web.json','utf8'));
    assert.equal(signal,null); assert.equal(code,0); assert.equal(report.web.sessionId,sessionId);
    assert.deepEqual(report.web.cards.map(c=>c.callId), report.history.records.map(r=>r.callId));
    assert.equal(report.web.prompts,0); assert.equal(report.web.otherOrigins,0);
    if (!hot) assert.deepEqual(report.web.cards, prior.web.cards);
  }
  report.liveToolResults = tools.length;
}
try { await run(); } catch(error) { fail(error); }
finally {
  stage = 'shutdown';
  try {
    if (viewer?.connected) { viewer.disconnect(); await viewerExit; }
    if (host) { await host.shutdown.shutdown(0); report.disposed = true; }
    report.blocked = fence?.network.blocked;
    if (report.blocked) report.firstDenied = fence.network.firstDenied;
    assert.equal(report.blocked,0); assert.equal(report.invalidRequests,0);
    assert.deepEqual(report.wire.map(r=>[r.receiver,r.status]),hot ? plans.flatMap(()=>[['model',200],[spec.target,200],['model',200]]) : []);
    assert.equal(tools.length,hot ? plans.length : 0);
  } catch(error) { fail(error); }
  fence?.restore();
  for (const server of servers) {
    const closed = once(server,'close'); server.close(); server.closeAllConnections(); await closed;
  }
}
if (report.failure) process.exitCode=1;
else report.status='PASS';
const output=JSON.stringify(report,null,2)+'\n'; assert.ok(clean(output));
await writeFile(out+phase+'.json',output,{flag:'wx',mode:0o600});
