// A real installed DSH session and its passive cold reader. Only HTTP peers are synthetic.
import { externalSearch, googleBatch, googleFollowUp, ownershipTurns, vector } from './vectors.mjs';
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
const counts = proof.dashCounts;
const mixed = row === 'F090-F091';
const trackSelection = mixed || counts;
const spec = vector(mixed ? 'F090' : row, proof.paired, counts);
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
const batch = proof.googleBatch;
const showCards = trackSelection || batch || proof.googleTurns;
const scenarios = mixed ? ownershipTurns(spec) : counts ? [spec, externalSearch()]
  : proof.googleTurns ? [spec, googleFollowUp(proof.googleTurns)] : [spec];
const dispatch = sample => batch ? ['model', 'google', 'google', 'model'] : ['model', sample.target ?? spec.target, 'model'];
// Successful mixed turns deliberately reuse the query, even across providers.
// Missing-source controls keep fresh queries. Only the request and call own a result.
const query = () => 'local-query-' + randomUUID();
const repeated = mixed && hot ? query() : undefined;
const plans = scenarios.map((sample, index) => {
  const queries = hot ? (repeated && !sample.missing ? [repeated] : Array.from({length:batch ? 2 : 1}, query))
    : batch ? prior.history.records[0].queries : undefined;
  return {index, queries, sample:batch ? googleBatch(batch, queries) : sample, ...(hot && {
    prompt:'Local source check ' + randomUUID(), callId:'call_' + randomUUID().replaceAll('-', ''), requestId:randomUUID(),
  })};
});
const evidenceType = 'plugin:gxde-grounded-web/search';
const pending = new Map(), recorded = Promise.withResolvers();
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

// Hold both HTTP responses until the two distinct SDK requests are in hand.
// The next response is released by a committed plugin record, not a timer.
async function respondBatch(body, res, row) {
  const {queries, sample} = current;
  const index = queries.indexOf(body.contents[0].parts[0].text);
  assert.ok(index >= 0 && !pending.has(index));
  row.queryIndex = index;
  row.querySha256 = hash(queries[index]);
  pending.set(index, {body, res, row});
  if (pending.size < queries.length) return;
  const first = sample.missing ? 0 : 1;
  report.responseOrder = [];
  function reply(i) {
    const item = pending.get(i);
    assert.ok(!item.res.destroyed);
    Object.assign(item.row, sample.parts[i].respond(item.body, queries[i], item.res), {status:item.res.statusCode});
    report.responseOrder.push(i);
  }
  reply(first);
  const event = await Promise.race([recorded.promise, once(AbortSignal.timeout(5000), 'abort').then(() => {
    throw new Error('The first grounded response was not recorded');
  })]);
  assert.equal(event.data.querySha256, hash(queries[first]));
  report.firstCommitSeq = event.seq;
  reply(1-first);
}

async function listen(receiver) {
  const server = createServer(async (req, res) => {
    const row = {receiver, stage};
    const index = report.wire.length - (current?.wireStart ?? 0);
    report.wire.push(row);
    try {
      assert.ok(hot && stage === 'prompt'); assert.equal(req.socket.remoteAddress, '127.0.0.1');
      const {sample, queries, prompt, callId} = current;
      if (showCards) Object.assign(row, {turn:current.index + 1, callId});
      if (trackSelection) Object.assign(row, {requestId:current.requestId, provider:current.selection});
      assert.equal(receiver, dispatch(sample)[index]); assert.equal(req.method, 'POST');
      const path = receiver === 'model' ? '/v1/chat/completions' : sample.path ?? spec.path;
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
      if (receiver !== 'model') {
        if (batch) return await respondBatch(body, res, row);
        const [query] = queries;
        Object.assign(row, sample.respond(body, query, res), {querySha256:hash(query), status:res.statusCode});
        return;
      }
      assert.equal(body.model, route.model); assert.equal(body.stream, true);
      assert.equal(body.tools.filter(t => t.function?.name === 'web_search').length, 1);
      if (trackSelection) {
        const schema = body.tools.find(t => t.function?.name === 'web_search').function.parameters;
        row.searchArguments = Object.keys(schema.properties);
        assert.deepEqual(row.searchArguments, ['queries']);
      }
      if (batch) {
        const tool = body.tools.find(t=>t.function?.name === 'web_search').function;
        const field = tool.parameters.properties.queries;
        assert.equal(field.type, 'array'); assert.equal(field.items.type, 'string');
        assert.ok(tool.parameters.required.includes('queries'));
        row.queryContract = field.description;
      }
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
        const call = {index:0, id:callId, type:'function', function:{name:'web_search', arguments:JSON.stringify({queries})}};
        row.callId = callId;
        if (batch) row.queryHashes = queries.map(hash);
        else row.querySha256 = hash(queries[0]);
        send({role:'assistant', content:null, tool_calls:[call]}, null); send({}, 'tool_calls');
      } else {
        assert.equal(calls[0].function.name, 'web_search'); assert.equal(calls[0].id, callId);
        assert.deepEqual(JSON.parse(calls[0].function.arguments), {queries});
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
    assert.match(toolText, sample.isGoogle || batch ? /Google Search returned no verifiable grounded answer/ : /DashScope did not return a verifiable search/);
    assert.ok(!toolText.includes('Unverified vendor text.'));
    for (const other of scenarios) if (other.content) assert.ok(!toolText.includes(other.content));
    assert.doesNotMatch(toolText, /https?:\/\/|\[\d+\]/);
    return;
  }
  if (sample.target === 'api') {
    assert.ok(toolText.includes(sample.sources[0].snippet));
    assert.ok(!toolText.includes(spec.content));
  } else assert.equal(toolText.split(sample.content).length, 2);
  // Batch sections have per-query URL legends as well as the merged list.
  if (!batch) for (const {url} of sample.sources) assert.equal(toolText.split(url).length,2);
  if (showCards) {
    assert.deepEqual([...toolText.matchAll(/\]\((https?:\/\/[^)]+)\)/g)].map(m=>m[1]), sample.sources.map(s=>s.url));
  }
  if (mixed) {
    assert.deepEqual([...toolText.matchAll(/^- \[([^\]]+)\]\((https?:\/\/[^)]+)\)/gm)].map(m=>[m[1],m[2]]),
      sample.sources.map(s=>[s.title,s.url]));
  }
  if (proof.googleTurns || mixed) {
    // Only separate turns exclude each other's text. A batch contains both sections.
    for (const other of scenarios) {
      if (other.content && other.content !== sample.content) assert.ok(!toolText.includes(other.content));
    }
  }
}

function audit(log, {sample, index, requestId, callId, queries}) {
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
  assert.deepEqual(JSON.parse(fn[0].arguments), args);
  assert.equal(args.queries.length,batch ? 2 : 1);
  if (queries) assert.deepEqual(args.queries,queries);
  assert.equal(call.data.name, 'web_search'); assert.equal(call.data.callId, result.data.message.toolCallId);
  assert.deepEqual(result.sourceEventSeqs, [call.seq]);
  const failed = sample.missing === true;
  assert.equal(result.data.message.isError, failed);
  const sources = all(evidenceType);
  const expected = batch ? sample.parts : [sample];
  const queryHashes = args.queries.map(hash);
  assert.equal(new Set(queryHashes).size, expected.length);
  const external = sample.target === 'api';
  assert.equal(sources.length, external ? 0 : expected.filter(p=>!p.missing).length);
  for (const [i, part] of expected.entries()) {
    const matches = sources.filter(e => e.data.querySha256 === queryHashes[i]);
    assert.equal(matches.length,part.missing || external ? 0 : 1);
    if (part.missing || external) continue;
    const [source] = matches;
    assert.equal(source.ignorable,true);
    assert.ok(call.seq < source.seq && source.seq < result.seq);
    assert.deepEqual(source.data, {callId:call.data.callId, provider:part.provider,
      model:part.isGoogle ? 'gemini-2.5-flash' : 'qwen3.8-flash', querySha256:queryHashes[i],
      answerSha256:hash(batch ? sample.answers[i] : part.content), urls:part.sources.map(s=>s.url), ...part.evidence});
  }
  const [source] = sources;
  if (batch) assert.deepEqual(sources.map(e=>queryHashes.indexOf(e.data.querySha256)),failed ? [0] : [1,0]);
  if (failed) {
    assert.equal(result.data.error.code, 'WEB_PROVIDER_ERROR');
    assert.equal(result.data.meta?.answer, undefined);
    assert.deepEqual(result.data.meta?.sources ?? [], []);
  } else {
    assert.deepEqual(result.data.meta, {sources:sample.sources, truncated:false,
      ...(sample.content !== undefined ? {answer:sample.content} : {})});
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
    promptSha256:hash(textOf(user.data.content)), toolTextSha256:hash(toolText),
    ...(batch ? {queries:args.queries, queryHashes} : {querySha256:queryHashes[0]}),
    callId:call.data.callId, tool:call.data.name, toolCalls:all('tool/call').length,
    ...(showCards ? {error:result.data.error?.code ?? null} : {searchCount:source.data.searchCount ?? null}),
    evidence:batch ? sources.map(e=>e.data) : source?.data ?? null,
    meta:result.data.meta ?? null, replySha256:hash(textOf(reply.data.message.content)),
    terminal:end.data.reason.kind, turn:start.data.turn,
    seq:{user:user.seq, invocation:invocation.seq, call:call.seq, evidence:batch ? sources.map(e=>e.seq) : source?.seq ?? null,
      result:result.seq, reply:reply.seq, end:end.seq}};
  if (trackSelection) {
    record.provider = hot ? report.choices[index].provider : prior.choices[index].provider;
    assert.equal(record.provider, sample.provider);
    record.countSource = source?.data.countSource ?? null;
    record.searchCount = source?.data.searchCount ?? null;
  }
  if (hot) {
    const length = dispatch(sample).length;
    const wire = report.wire.slice(index*length, (index+1)*length);
    const first = wire[0], search = wire[1], next = wire.at(-1);
    assert.equal(record.callId, callId);
    assert.equal(record.requestId, requestId); assert.equal(record.callId, first.callId);
    assert.equal(record.promptSha256, first.promptSha256);
    assert.equal(record.toolTextSha256, next.toolTextSha256); assert.equal(record.replySha256, next.replySha256);
    if (trackSelection) {
      assert.ok(wire.every(r=>r.provider === sample.provider && r.callId === callId && r.requestId === requestId));
      assert.equal(search.receiver,sample.target);
    }
    if (batch || sample.isGoogle) {
      if (batch) {
        assert.deepEqual(first.queryHashes,queryHashes);
        assert.deepEqual(report.responseOrder,failed ? [0,1] : [1,0]);
        assert.equal(report.firstCommitSeq,source.seq);
      }
      for (const [i, part] of expected.entries()) {
        const requests = wire.filter(r=>r.receiver === 'google' && r.querySha256 === queryHashes[i]);
        assert.equal(requests.length,1);
        if (part.missing) assert.equal(requests[0].supports,0);
        else assert.equal(hash(part.evidence.original.map(p=>p.text).join('')), requests[0].originalSha256);
      }
    } else {
      assert.equal(record.querySha256, search.querySha256);
      if (external) {
        assert.equal(search.resultLimit,2);
        assert.equal(search.reportedCount,undefined);
        assert.equal(record.searchCount,null);
      } else if (failed) {
        assert.deepEqual(search.doneIds,sample.evidence.callIds);
        assert.equal(search.reportedCount,sample.evidence.searchCount);
        assert.equal(search.sourceCount,0);
        assert.equal(record.searchCount,null);
      } else {
        assert.equal(search.doneIds.at(-1),search.finalId);
        assert.deepEqual(source.data.callIds,search.doneIds);
        const reported = search.reportedCount !== undefined;
        assert.equal(source.data.countSource,reported ? 'usage.x_tools.web_search.count' : 'completed-items');
        assert.equal(record.searchCount,reported ? search.reportedCount : new Set(search.doneIds).size);
      }
    }
    assert.deepEqual(tools[index], {id:callId, isError:failed, digest:record.toolTextSha256, meta:record.meta});
  }
  return record;
}

function readTurns(log) {
  const starts = log.filter(e=>e.type === 'turn/start');
  assert.equal(starts.length, plans.length);
  if (!showCards) return audit(log, plans[0]);
  const records = plans.map((plan, i) => {
    const from = i === 0 ? 0 : starts[i].seq;
    const until = starts[i+1]?.seq ?? Infinity;
    return audit(log.filter(e=>e.seq >= from && e.seq < until), plan);
  });
  for (const field of ['requestId','callId','turn']) {
    assert.equal(new Set(records.map(r=>r[field])).size, records.length);
  }
  if (!batch) {
    const queries = records.map(r=>r.querySha256);
    if (mixed) {
      const successes = records.filter(r=>!r.error);
      assert.ok(successes.every(r=>r.querySha256 === successes[0].querySha256));
      assert.equal(new Set(queries).size, records.length - successes.length + 1);
    } else assert.equal(new Set(queries).size, records.length);
  }
  return {records, journalSha256:digest(log), events:log.length};
}

async function run() {
  for (const name of Object.keys(refs)) await listen(name);
  report.ports = Object.fromEntries(Object.entries(origins).map(([k,v]) => [k,Number(new URL(v).port)]));
  if (showCards) {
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
  const initial = hot ? selected : scenarios.at(-1).provider ?? selected;
  assert.equal(web.value.searchProvider, initial); assert.equal(web.user.searchProvider, initial);
  assert.equal(ctx.web.config.searchProvider.get(), initial);
  report.selection = initial; report.ready = {};
  for (const id of ['google-grounded', 'dashscope', alternate, 'deepseek-search-api']) {
    const provider = ctx.web.searchProviders.get(id);
    if ((id === 'google-grounded' || id === 'dashscope') && id !== initial) {
      assert.equal(provider.available(),false);
      report.ready[id] = false;
      continue;
    }
    assert.ok(provider.available() && await provider.ready(route.provider)); report.ready[id] = true;
  }
  assert.equal(report.wire.length, 0);
  if (hot) {
    const {workspace} = await rpc('workspace/create', {request:{path:join(home,'workspace')}});
    if (showCards) report.workspaceId = workspace.workspaceId;
    report.sessionId = (await rpc('session/create', {request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}})).sessionId;
  } else report.sessionId = prior.sessionId;
  const {sessionId} = report;
  if (batch && hot) ctx.on('session/event', (session, event) => {
    if (session.id === sessionId && event.type === evidenceType && event.data.callId === current?.callId) {
      recorded.resolve(event);
    }
  }, {global:true});
  ctx.on('tools/result', (execution,result) => {
    if (execution.agent?.session.id === sessionId) tools.push({id:execution.callId,isError:result.isError,
      digest:hash(textOf(result.content)),meta:result.meta ?? null});
  }, {global:true});
  if (hot) for (const plan of plans) {
    const {requestId, prompt} = plan;
    if (trackSelection) {
      stage = 'select-search';
      const before = await settings();
      assert.equal(before.value.searchProvider, scenarios[plan.index-1]?.provider ?? selected);
      if (counts && plan.index === 0) {
        // A web namespace accepts one provider, never a combined list.
        const denied = await rpcFrame('settings/update', {ns:'web', expectedRevision:before.revision,
          patch:{searchProvider:scenarios.map(s=>s.provider)}});
        const after = await settings();
        const changed = Object.keys({...before,...after}).filter(key=>digest([before[key]]) !== digest([after[key]]));
        report.combined = {ok:denied.result.ok, code:denied.result.error?.code, changed,
          before:before.revision, after:after.revision, requests:report.wire.length,
          beforeProvider:before.value.searchProvider, afterProvider:after.value.searchProvider};
        assert.equal(denied.result.ok,false);
        assert.equal(denied.result.error.code,'settings/rejected');
        // A generated schema is not a saved setting. Check all other descriptor
        // fields, including the effective value, base, override and revision.
        assert.deepEqual(changed.filter(key=>key !== 'schema'),[]);
      } else if (before.value.searchProvider !== plan.sample.provider) {
        await rpc('settings/update',{ns:'web',expectedRevision:before.revision,patch:{searchProvider:plan.sample.provider}});
      }
      const choice = await settings();
      assert.equal(choice.user.searchProvider,plan.sample.provider);
      plan.selection = ctx.web.selectSearchProvider().id;
      assert.equal(plan.selection,plan.sample.provider);
      if (mixed) {
        for (const id of ['google-grounded', 'dashscope']) {
          assert.equal(ctx.web.searchProviders.get(id).available(), id === plan.selection);
        }
        assert.ok(await ctx.web.selectSearchProvider().ready(route.provider));
      }
      assert.equal(report.wire.length,plan.index*3);
      (report.choices ??= []).push({requestId, provider:plan.selection, revision:choice.revision});
    }
    plan.wireStart = report.wire.length;
    current = plan;
    stage = 'prompt';
    assert.equal((await rpc('session/prompt', {request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:prompt}]}})).accepted,true);
    const waited = await rpc('session/wait',{request:{sessionId,timeoutMs:11000}});
    assert.equal(waited.reason,'idle'); assert.equal(waited.state.running,false); assert.deepEqual(waited.state.pendingInput,[]);
    assert.equal(report.wire.length, plan.wireStart + dispatch(plan.sample).length);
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
  if (proof.paired || trackSelection) {
    // Vendor server-use metadata is not a DSH model charge or a second tool.
    assert.deepEqual(reportedTotals,{});
    report.stats.reportedTotals = reportedTotals;
    if (!hot) assert.deepEqual(report.stats,prior.stats);
  }
  const page = await rpc('session/events',{request:{address:{kind:'session',sessionId},throughSeq:log.length-1,maxMessages:128}});
  assert.equal(page.hasMore,false); assert.equal(digest(page.records.map(r=>r.event)),digest(log));
  assert.equal((await settings()).value.searchProvider,scenarios.at(-1).provider ?? selected);
  if (!hot) assert.equal(ctx.sessions.get(sessionId),undefined);
  if (showCards) {
    stage = 'web-cards';
    viewer.send({login:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), sessionId,
      workspaceId:hot ? report.workspaceId : prior.workspaceId, records:report.history.records});
    const [code, signal] = await viewerExit;
    report.webExit = code;
    report.web = JSON.parse(await readFile(out + phase + '-web.json','utf8'));
    assert.equal(signal,null); assert.equal(code,0); assert.equal(report.web.sessionId,sessionId);
    assert.deepEqual(report.web.cards.map(c=>c.callId), report.history.records.map(r=>r.callId));
    if (trackSelection) assert.deepEqual(report.web.turnCounts,report.history.records.map(r=>r.toolCalls));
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
    assert.deepEqual(report.wire.map(r=>[r.receiver,r.status]),hot ? plans.flatMap(({sample})=>dispatch(sample).map(name=>[name,200])) : []);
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
