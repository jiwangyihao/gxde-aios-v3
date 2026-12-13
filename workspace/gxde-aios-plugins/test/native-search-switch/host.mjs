// F095: the installed Host owns tool selection, execution, the follow-up and history.
import assert from 'node:assert/strict';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, readdir, readlink, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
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
assert.equal(proof.schema, 'f095-switch-v1');
assert.equal(process.argv.length, 3); assert.equal(process.getuid(), 1000);
assert.equal(process.execPath, '/mnt/host/node_modules/node/bin/node');
assert.equal(fileURLToPath(import.meta.url), '/mnt/cases/F095/host.mjs');
assert.equal(hash(await readFile(new URL(import.meta.url))), proof.inputSha256['host.mjs']);
assert.equal(home, proof.home); assert.equal(home, process.env.HOME);
assert.match(home, /^\/tmp\/f095-[\w-]+$/);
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

const report = {schema:'f095-switch-session-v1', phase, pid:process.pid, status:'INCOMPLETE',
  boundarySha256:hash(bytes), wire:[], invalidRequests:0, deviceVerdict:null};
const prior = hot ? undefined : JSON.parse(await readFile(out + 'hot.json', 'utf8'));
if (prior) { assert.equal(prior.status, 'PASS'); assert.equal(prior.boundarySha256, report.boundarySha256); }
const route = {provider:'deepseek', model:'deepseek-flash'};
const api = 'deepseek-search-api', messages = 'deepseek-official';
const refs = {model:'F095_MODEL_KEY', api:'F095_API_KEY', messages:'F095_MESSAGES_KEY'};
const keys = hot ? Object.fromEntries(Object.keys(refs).map(id => [id, randomBytes(24).toString('hex')])) : {};
const clean = text => Object.values(keys).every(k => !text.includes(k));
const servers = [], origins = {}, tools = [];
const textOf = content => typeof content === 'string' ? content : content.filter(b => b.type === 'text').map(b => b.text).join('\n');
const digest = value => hash(JSON.stringify(value, (_,v) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v));
let stage = 'listeners', host, fence;
function fail(error) {
  const line = /\/host\.mjs:(\d+):/.exec(error?.stack ?? '')?.[1];
  report.failure ??= {stage, line:line && Number(line)};
}

// Only the model and vendor HTTP responses are synthetic. The user selects
// providers on the stock page; no search router or tool is registered here.
const unready = proof.unready === true;
// With B withdrawn, first respect the advertised tool list. A separate user
// submission then asks the model peer to issue one unadvertised call.
const targets = unready ? ['messages', 'messages', 'api'] : ['api', 'messages', 'messages', 'api'];
const plans = targets.map((receiver, index) => ({
  receiver, index, provider:receiver === 'api' ? api : messages,
  requestId:unready ? undefined : randomUUID(),
  callId:unready && index === 0 ? null : 'call_' + randomUUID().replaceAll('-', ''),
  prompt:(unready ? 'Search the web for local sample ' : 'Local source check ') + randomUUID(), query:'local-query-' + randomUUID(),
  marker:'sample-' + randomUUID(), reply:unready && index === 0 ? 'Local model response without a search.'
    : 'Review the search card for turn ' + (index + 1) + '.',
}));
const expectedWire = plan => !plan.callId ? ['model'] : unready && plan.provider === messages
  ? ['model', 'model'] : ['model', plan.receiver, 'model'];
let current, client, clientClosed;
const counts = () => Object.fromEntries(Object.keys(refs).map(name =>
  [name, report.wire.filter(row => row.receiver === name).length]));
const sourceFor = plan => ({url:'https://example.invalid/' + plan.marker, title:'Local paper', snippet:plan.marker});
const messagesBody = query => ({ model:'local-search', max_tokens:64,
  messages:[{role:'user', content:[{type:'text', text:'Perform a web search for the query: ' + query}]}],
  tools:[{type:'web_search_20250305', name:'web_search', max_uses:1}], thinking:{type:'disabled'} });

function startClient() {
  // The client is a separate installed Node process, started before the Host fence.
  client = childProcess.fork(new URL('./client.mjs', import.meta.url), [], {stdio:['ignore','ignore','ignore','ipc']});
  clientClosed = once(client, 'exit').then(([code, signal]) => {
    report.clientExit = code; report.clientSignal = signal; return {code, signal};
  });
}
async function interact(op, fields = {}) {
  stage = op === 'submit' ? 'prompt' : 'client-' + op;
  const message = once(client, 'message').then(([value]) => value);
  client.send({op, ...fields});
  const response = await Promise.race([message, clientClosed]);
  assert.equal(response.op, op); assert.equal(response.ok, true);
  if (op !== 'open') assert.equal(response.sessionId, report.sessionId);
  return op === 'submit' ? response.requestId : response.sessionId;
}

async function listen(receiver) {
  const server = createServer(async (req, res) => {
    const plan = current, row = {receiver, stage, round:plan?.index + 1};
    report.wire.push(row);
    try {
      assert.ok(hot && stage === 'prompt' && plan);
      const {query, marker, callId, prompt, reply} = plan;
      const offset = report.wire.length - 1 - plan.wireStart;
      assert.equal(req.socket.remoteAddress, '127.0.0.1');
      assert.equal(receiver, expectedWire(plan)[offset]);
      assert.equal(req.method, 'POST');
      const path = {api:'/v1/tools/search', messages:'/anthropic/v1/messages', model:'/v1/chat/completions'}[receiver];
      assert.equal(req.url, path);
      const {authorization, 'x-api-key':apiKey, ...rest} = req.headers;
      assert.ok(authorization === 'Bearer ' + keys[receiver] && !rest.cookie && !rest['x-dsh-auth-token']);
      assert.ok(apiKey === (receiver === 'messages' ? keys.messages : undefined));
      const parts = []; let length = 0;
      for await (const chunk of req) { length += chunk.length; assert.ok(length <= 524288); parts.push(chunk); }
      const raw = Buffer.concat(parts).toString('utf8');
      assert.ok(clean(raw + JSON.stringify(rest)));
      const body = JSON.parse(raw);
      Object.assign(row, {method:req.method, path, matchingSource:true, requestSha256:hash(raw), querySha256:hash(query)});
      if (receiver !== 'model') {
        if (receiver === 'api') assert.deepEqual(body, {query, count:2, need_content:false});
        else {
          assert.equal(req.headers['anthropic-version'], '2023-06-01');
          assert.deepEqual(body, messagesBody(query));
        }
        const payload = JSON.stringify(receiver === 'api' ? {results:[{...sourceFor(plan), date:null}]} : {error:{message:marker}});
        row.status = receiver === 'api' ? 200 : 503;
        row.replySha256 = hash(payload); row.markerSha256 = hash(marker);
        res.writeHead(row.status, {'content-type':'application/json'}).end(payload); return;
      }
      assert.equal(body.model, route.model); assert.equal(body.stream, true);
      row.searchDeclarations = (body.tools ?? []).filter(t => t.function?.name === 'web_search').length;
      assert.equal(row.searchDeclarations, unready && plan.provider === messages ? 0 : 1);
      const messagesForTurn = body.messages.filter(m => m.role === 'user' && textOf(m.content) === prompt);
      assert.equal(messagesForTurn.length, 1);
      // Earlier turns contain their own tool requests and errors. Never count
      // their history as another tool invocation in this round.
      const suffix = body.messages.slice(body.messages.indexOf(messagesForTurn[0]) + 1);
      const replies = suffix.filter(m => m.role === 'tool');
      const calls = suffix.flatMap(m => m.tool_calls ?? []);
      assert.equal(replies.length, offset === 0 ? 0 : 1); assert.equal(calls.length, replies.length);
      row.status = 200; row.promptSha256 = hash(prompt); row.callId = callId;
      const id = randomUUID();
      const send = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id, object:'chat.completion.chunk',
        created:1, model:route.model, choices:[{index:0, delta, finish_reason}]}) + '\n\n');
      res.writeHead(200, {'content-type':'text/event-stream'});
      if (!callId) {
        row.kind = 'no-tool-offered'; row.replySha256 = hash(reply);
        send({role:'assistant', content:reply}, null); send({}, 'stop');
      } else if (offset === 0) {
        const call = {index:0, id:callId, type:'function', function:{name:'web_search', arguments:JSON.stringify({queries:[query]})}};
        row.kind = 'one-tool-call';
        send({role:'assistant', content:null, tool_calls:[call]}, null); send({}, 'tool_calls');
      } else {
        assert.equal(calls[0].function.name, 'web_search'); assert.equal(calls[0].id, callId);
        assert.deepEqual(JSON.parse(calls[0].function.arguments), {queries:[query]});
        assert.equal(replies[0].tool_call_id, callId);
        const text = textOf(replies[0].content);
        assert.ok(!text.includes('No results found.'));
        if (unready && plan.provider === messages) assert.match(text, /unknown tool "web_search"/i);
        else {
          assert.ok(text.includes(marker));
          if (plan.receiver === 'messages') assert.ok(text.includes('HTTP 503') && text.includes(origins.messages + '/anthropic/v1/messages'));
          else assert.ok(text.includes(sourceFor(plan).url));
        }
        row.kind = 'stop-without-retry'; row.toolTextSha256 = hash(text); row.replySha256 = hash(reply);
        send({role:'assistant', content:reply}, null); send({}, 'stop');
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

function audit(log, count) {
  const starts = log.filter(e => e.type === 'turn/start');
  assert.equal(starts.length, count);
  assert.equal(log.filter(e => e.type === 'turn/end').length, count);
  const calls = plans.slice(0, count).filter(plan => plan.callId).length;
  for (const type of ['tool/call', 'tool/result']) assert.equal(log.filter(e => e.type === type).length, calls);
  assert.ok(!log.some(e => ['llm/retry','assistant/attempt'].includes(e.type)));
  return starts.map((start, i) => {
    const rows = log.filter(e => e.seq >= start.seq && e.seq < (starts[i + 1]?.seq ?? Infinity));
    const all = type => rows.filter(e => e.type === type);
    const one = type => { const events = all(type); assert.equal(events.length, 1); return events[0]; };
    const users = all('user/message').filter(e => e.data.source?.kind === 'user');
    assert.equal(users.length, 1);
    if (!plans[i].callId) {
      const user = users[0], reply = one('assistant/message'), end = one('turn/end');
      for (const type of ['tool/call', 'tool/result', 'web/deepseek-search-llm-request']) assert.equal(all(type).length, 0);
      one('step/start'); one('step/end');
      assert.equal(end.data.reason.kind, 'completed');
      assert.ok(start.seq < user.seq && user.seq < reply.seq && reply.seq < end.seq);
      const record = { turn:start.data.turn, requestId:user.data.source.rpcId, promptSha256:hash(textOf(user.data.content)),
        callId:null, tool:null, toolError:null, replySha256:hash(textOf(reply.data.message.content)),
        eventSha256:digest(rows.filter(e => e.seq <= end.seq)), seq:{start:start.seq,user:user.seq,reply:reply.seq,end:end.seq} };
      if (hot) {
        const sent = report.wire[plans[i].wireStart];
        assert.equal(sent.kind, 'no-tool-offered'); assert.equal(record.requestId, plans[i].requestId);
        assert.equal(record.promptSha256, sent.promptSha256); assert.equal(record.replySha256, sent.replySha256);
      }
      return record;
    }
    const [user] = users, call = one('tool/call'), result = one('tool/result'), end = one('turn/end');
    assert.equal(all('step/start').length, 2); assert.equal(all('step/end').length, 2);
    const assistants = all('assistant/message'); assert.equal(assistants.length, 2);
    const [invocation, reply] = assistants, block = invocation.data.message.content.filter(b => b.type === 'tool-call');
    assert.equal(block.length, 1); assert.equal(block[0].id, call.data.callId);
    assert.equal(call.data.name, 'web_search'); assert.equal(block[0].name, call.data.name);
    const args = JSON.parse(call.data.arguments); assert.deepEqual(JSON.parse(block[0].arguments), args);
    assert.equal(args.queries.length, 1);
    const [query] = args.queries, message = result.data.message, toolText = textOf(message.content);
    assert.equal(message.toolCallId, call.data.callId); assert.deepEqual(result.sourceEventSeqs, [call.seq]);
    assert.ok(start.seq < user.seq && user.seq < invocation.seq && invocation.seq < call.seq && call.seq < result.seq &&
      result.seq < reply.seq && reply.seq < end.seq);
    assert.equal(end.data.reason.kind, 'completed');
    for (const event of [invocation,call,result,reply,end]) assert.equal(event.data.turn, start.data.turn);
    const failed = targets[i] === 'messages';
    const search = all('web/deepseek-search-llm-request');
    assert.equal(search.length, failed && !unready ? 1 : 0);
    assert.equal(message.isError, failed);
    if (failed && unready) {
      assert.equal(result.data.error.code, 'UNKNOWN_TOOL');
      assert.match(toolText, /unknown tool "web_search"/i);
    } else if (failed) {
      assert.deepEqual(search[0].data, { endpoint:origins.messages + '/anthropic/v1/messages', apiVersion:'2023-06-01', body:messagesBody(query) });
      assert.ok(call.seq < search[0].seq && search[0].seq < result.seq);
      assert.equal(result.data.error.code, 'WEB_PROVIDER_ERROR'); assert.equal(result.data.error.name, 'WebError');
      assert.ok(toolText.includes('HTTP 503') && !toolText.includes('No results found.'));
    } else assert.equal(result.data.meta.sources.length, 1);
    const record = {turn:start.data.turn, requestId:user.data.source.rpcId, promptSha256:hash(textOf(user.data.content)),
      callId:call.data.callId, querySha256:hash(query), tool:call.data.name, toolError:result.data.error?.code ?? null,
      toolTextSha256:hash(toolText), replySha256:hash(textOf(reply.data.message.content)), eventSha256:digest(rows.filter(e => e.seq <= end.seq)),
      seq:{start:start.seq, user:user.seq, invocation:invocation.seq, call:call.seq, messages:search[0]?.seq ?? null,
        result:result.seq, reply:reply.seq, end:end.seq}};
    if (hot) {
      const plan = plans[i], first = report.wire[plan.wireStart], next = report.wire[plan.wireStart + expectedWire(plan).length - 1];
      assert.equal(record.requestId, plan.requestId); assert.equal(record.callId, plan.callId);
      assert.equal(first.kind, 'one-tool-call'); assert.equal(next.kind, 'stop-without-retry');
      assert.equal(record.callId, first.callId); assert.equal(record.callId, next.callId);
      assert.equal(record.promptSha256, first.promptSha256); assert.equal(record.querySha256, first.querySha256);
      assert.equal(record.replySha256, next.replySha256); assert.equal(record.toolTextSha256, next.toolTextSha256);
      if (!failed || !unready) {
        const vendor = report.wire[plan.wireStart + 1];
        assert.equal(record.querySha256, vendor.querySha256);
        assert.equal(vendor.receiver, plan.receiver); assert.equal(vendor.status, failed ? 503 : 200);
        assert.equal(vendor.markerSha256, hash(plan.marker)); assert.ok(toolText.includes(plan.marker));
        if (!failed) assert.deepEqual(result.data.meta.sources, [sourceFor(plan)]);
      }
      assert.deepEqual(tools.find(t => t.id === record.callId), {id:record.callId, error:record.toolError, digest:record.toolTextSha256});
    }
    return record;
  });
}

async function run() {
  for (const name of Object.keys(refs)) await listen(name);
  report.ports = Object.fromEntries(Object.entries(origins).map(([k,v]) => [k,Number(new URL(v).port)]));
  if (hot) startClient();
  fence = networkBoundary(Object.values(origins));
  const overlay = join(home, 'local.patch.json');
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
    ]), {mode:0o600,flag:'wx'});
  }
  stage = 'start-host';
  const {startHost} = await import('/mnt/host/scripts/start-host.mjs');
  host = await startHost({args:['--port','0'], patchFiles:[overlay]});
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
  async function selected(expected, messagesReady = true) {
    const web = await settings();
    assert.equal(web.value.searchProvider, expected);
    assert.equal(ctx.web.config.searchProvider.get(), expected);
    const ready = {};
    for (const id of [api, messages]) {
      const provider = ctx.web.searchProviders.get(id);
      ready[id] = provider.available() && await provider.ready(route.provider);
      assert.equal(ready[id], id === api || messagesReady);
    }
    assert.equal(await ctx.web.searchReady(route.provider), ready[expected]);
    return { provider:web.value.searchProvider, user:web.user.searchProvider ?? null, revision:web.revision, ready };
  }
  if (hot) {
    for (const [name,ref] of Object.entries(refs)) await rpc('credentials/set', {ref,value:keys[name]});
    report.initial = await selected(messages);
    const {workspace} = await rpc('workspace/create', {request:{path:join(home,'workspace')}});
    report.workspaceId = workspace.workspaceId;
    report.sessionId = await interact('open', {loginUrl:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl())});
    assert.ok(ctx.workspaceRegistry.get(report.workspaceId).sessionIds.includes(report.sessionId));
  } else report.sessionId = prior.sessionId;
  const {sessionId} = report;
  ctx.on('tools/result', (execution,result) => {
    if (execution.agent?.session.id === sessionId) tools.push({id:execution.callId,error:result.error?.info?.code ?? null,digest:hash(textOf(result.content))});
  }, {global:true});
  assert.equal(report.wire.length, 0);
  report.rounds = [];
  if (hot) {
    let last = report.initial;
    if (unready) {
      // Messages is the deployment default. Select API first, then explicitly
      // switch back, so the absence of a user override is not mistaken for consent.
      await interact('select', {api:true});
      last = await selected(api);
      report.prime = last;
      assert.equal(report.wire.length, 0);
    }
    for (const plan of plans) {
      const change = plan.provider !== last.provider;
      const before = counts();
      if (change) await interact('select', {api:plan.provider === api, stay:unready && plan.index === 0});
      stage = 'selection-readback';
      if (unready && plan.index === 0) {
        const beforeUnset = await selected(messages);
        assert.equal(beforeUnset.user, null);
        await interact('configured', {expected:true});
        stage = 'withdraw-messages';
        const info = async () => {
          const state = await rpc('credentials/describe', {refs:[refs.api, refs.messages]});
          return {api:state[refs.api].configured, messages:state[refs.messages].configured};
        };
        const configured = await info();
        assert.deepEqual(configured, {api:true, messages:true});
        const delivery = { notifications:0, liveOwner:ctx.typertGateway.hasLiveClient() };
        const off = ctx.on('credentials/reference-updated', ref => {
          if (ref === refs.messages) delivery.notifications++;
        }, {global:true});
        const unset = await rpcFrame('credentials/unset', {ref:refs.messages}).finally(off);
        assert.equal(unset.result.ok, true);
        const after = await info();
        assert.deepEqual(after, {api:true, messages:false});
        report.withdrawal = {beforeUnset, configured, after, rpcId:unset.rpcId, ok:unset.result.ok, delivery};
        await interact('configured', {expected:false});
        assert.deepEqual(delivery, {notifications:1, liveOwner:true});
      }
      const selectedNow = await selected(plan.provider, !unready);
      if (unready && plan.index === 0) assert.equal(selectedNow.revision, report.withdrawal.beforeUnset.revision);
      assert.equal(selectedNow.revision !== last.revision, change);
      assert.deepEqual(counts(), before);
      const round = {number:plan.index + 1, change, before, ...selectedNow}; report.rounds.push(round);
      plan.wireStart = report.wire.length;
      current = plan; stage = 'prompt';
      if (unready) {
        plan.requestId = await interact('submit', {workspaceId:report.workspaceId, sessionId, prompt:plan.prompt});
        assert.ok(plan.requestId);
      } else {
        assert.equal((await rpc('session/prompt', {request:{sessionId,requestId:plan.requestId,mode:'queue',
          content:[{type:'text',text:plan.prompt}]}})).accepted,true);
      }
      const waited = await rpc('session/wait',{request:{sessionId,timeoutMs:11000}});
      assert.equal(waited.reason,'idle'); assert.equal(waited.state.running,false); assert.deepEqual(waited.state.pendingInput,[]);
      stage = 'durable-events'; current = undefined;
      round.after = counts();
      assert.deepEqual(round.after, {model:before.model + (plan.callId ? 2 : 1), api:before.api + Number(plan.receiver === 'api'),
        messages:before.messages + Number(!unready && plan.receiver === 'messages')});
      report.history = audit(await events(sessionId), round.number);
      assert.deepEqual(await selected(plan.provider, !unready), selectedNow);
      await interact('observe', {workspaceId:report.workspaceId, sessionId, callId:plan.callId, turn:report.history.at(-1).turn,
        failure:plan.receiver === 'messages', marker:plan.marker, reply:plan.reply, unready});
      assert.deepEqual(counts(), round.after); last = selectedNow;
    }
    stage = 'client-close'; client.send({op:'close', unready});
    assert.deepEqual(await clientClosed, {code:0, signal:null});
    const visible = JSON.parse(await readFile(out+'client.json','utf8'));
    assert.equal(visible.status,'PASS');
    assert.deepEqual(visible.cards.map(c => c.callId), report.history.map(h => h.callId));
    for (const [i, card] of visible.cards.entries()) {
      assert.equal(card.sessionId,sessionId); assert.equal(card.replySha256,report.history[i].replySha256);
      if (unready) {
        const sent = visible.submissions[i];
        assert.equal(sent.requestId, report.history[i].requestId);
        assert.equal(sent.promptSha256, report.history[i].promptSha256);
        if (card.state === 'error') assert.equal(card.error.detailSha256, report.history[i].toolTextSha256);
      } else if (plans[i].receiver === 'messages') assert.equal(card.error.markerSha256,hash(plans[i].marker));
    }
  }
  stage = 'readback'; report.selection = await selected(api, !unready);
  const log = await events(sessionId);
  report.history = audit(log, plans.length);
  const page = await rpc('session/events',{request:{address:{kind:'session',sessionId},throughSeq:log.length-1,maxMessages:128}});
  assert.equal(page.hasMore,false); assert.equal(digest(page.records.map(r=>r.event)),digest(log));
  if (!hot) {
    assert.deepEqual(report.history, prior.history);
    assert.equal(ctx.sessions.get(sessionId), undefined);
  }
  report.liveToolResults = tools.length;
}
try { await run(); } catch (error) { fail(error); }
finally {
  stage = 'shutdown';
  try {
    if (client?.connected) { client.send({op:'close'}); await clientClosed; }
    if (host) { await host.shutdown.shutdown(0); report.disposed = true; }
    report.blocked = fence?.network.blocked;
    if (report.blocked) report.firstDenied = fence.network.firstDenied;
    assert.equal(report.blocked,0); assert.equal(report.invalidRequests,0);
    assert.deepEqual(report.wire.map(row=>[row.receiver,row.status]),hot ? plans.flatMap(plan =>
      expectedWire(plan).map(name => [name,name === 'messages' ? 503 : 200])) : []);
    assert.equal(tools.length, hot ? plans.filter(plan => plan.callId).length : 0);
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