// Run via gemini.test.mjs: only the Google HTTP receiver and data are synthetic.
import assert from 'node:assert/strict';
import {randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {contextHome, startContextHost} from '../context-host.mjs';

const out = process.stdout.write.bind(process.stdout), err = process.stderr.write.bind(process.stderr);
for (const io of [process.stdout, process.stderr]) io.write = (_value, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
const provider = 'google', model = 'gemini-2.5-flash', callId = 'f060_read_one';
const signature = Buffer.from('F060 owned replay signature').toString('base64');
const png = 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFElEQVR4nGP4z8DwHwyBNBAw/AcAR8oI+ItOQ4UAAAAASUVORK5CYII=';
const routes = {
  initial:{side:'left', tenant:'initial', samples:['missing', 'missing-total', 'empty', 'prompt-only'], buckets:[8, 2, 0]},
  alpha:{side:'left', tenant:'alpha', samples:['cumulative', 'continuation'], buckets:[40, 4, 0]},
  other:{side:'right', tenant:'alpha', samples:['zero'], buckets:[0, 0, 0]},
  tenant:{side:'left', tenant:'beta', samples:['trailing-missing'], buckets:[47, 5, 8]},
};
const expected = {
  missing:undefined, cumulative:{inputTokens:40, outputTokens:4, totalTokens:44}, continuation:undefined,
  'missing-total':{inputTokens:8, outputTokens:2}, empty:undefined, 'prompt-only':undefined,
  zero:{inputTokens:0, outputTokens:0, totalTokens:0},
  'trailing-missing':{inputTokens:47, outputTokens:5, totalTokens:60, cacheReadTokens:8},
};
const eventTypes = new Set(['assistant/message', 'assistant/attempt', 'tool/call', 'tool/result', 'turn/end', 'approval/asked']);
const arrivals = Promise.withResolvers(), release = Promise.withResolvers();
const receivers = [], wires = [], streams = [], tools = [], fileReads = [], disposers = [], rejected = [];
const emitted = new Map();
let host, args, ownedLine, failure, report, stage = 'profile';
// A loopback origin must declare its own modality; it cannot inherit the commercial catalog's.
const profile = route => ({baseURL:route.baseURL, apiKeyEnv:route.ref, models:[{id:model, input:['text', 'image'], maxTokens:128}],
  timeoutMs:9000, streamIdleTimeoutMs:8500, retryPolicy:{mode:'normal', maxRetries:0}});
const counters = (input, output, total = input + output) => ({promptTokenCount:input, candidatesTokenCount:output, totalTokenCount:total});
const reply = id => 'F060 reply: ' + id;
function frame(id, parts, stop, usageMetadata) {
  return {responseId:'f060-' + id, modelVersion:model,
    candidates:[{index:0, content:{role:'model', parts}, ...(stop ? {finishReason:'STOP'} : {})}],
    ...(usageMetadata === undefined ? {} : {usageMetadata})};
}
function bodyFor(id) {
  if (id === 'cumulative') return [
    frame(id, [{functionCall:{name:'read', id:callId, args}, thoughtSignature:signature}], false, counters(32, 3)),
    frame(id, [], false, counters(37, 4)), frame(id, [], false, counters(40, 4)),
    frame(id, [], true, {}),
  ];
  if (id === 'trailing-missing') return [
    frame(id, [{text:reply(id)}], false, {...counters(55, 3, 60), cachedContentTokenCount:8, thoughtsTokenCount:2}),
    frame(id, [], false, {promptTokenCount:99}), frame(id, [], true),
  ];
  if (id === 'missing-total') return [
    frame(id, [{text:reply(id)}], false, counters(4, 1)),
    frame(id, [], true, {promptTokenCount:8, candidatesTokenCount:2}),
  ];
  if (id === 'empty') return [frame(id, [{text:reply(id)}], true, {})];
  if (id === 'prompt-only') return [frame(id, [{text:reply(id)}], true, {promptTokenCount:8})];
  return [frame(id, [{text:reply(id)}], true, id === 'zero' ? counters(0, 0) : undefined)];
}

async function listen(side) {
  const server = createServer(async (req, res) => {
    try {
      assert.equal(req.socket.remoteAddress, '127.0.0.1');
      assert.equal(req.method, 'POST');
      const route = Object.values(routes).find(route => route.side === side && req.url ===
        `/${route.tenant}/v1beta/models/${model}:streamGenerateContent?alt=sse`);
      assert.ok(route, 'Unexpected origin or tenant');
      assert.equal(req.headers['x-goog-api-key'] === route.key, true);
      assert.ok(Object.values(routes).every(other => other === route ||
        !Object.values(req.headers).some(value => String(value).includes(other.key))));
      const chunks = []; let size = 0;
      for await (const chunk of req) { size += chunk.length; assert.ok(size <= 524288); chunks.push(chunk); }
      const contents = JSON.parse(Buffer.concat(chunks));
      const parts = contents.contents.flatMap(content => content.parts);
      const users = parts.flatMap(part => /^F060 sample: (\S+)$/.exec(part.text ?? '')?.[1] ?? []);
      const invocations = parts.filter(part => part.functionCall);
      const results = parts.filter(part => part.functionResponse).map(part => part.functionResponse);
      const id = users.at(-1) === 'cumulative' && results.length ? 'continuation' : users.at(-1);
      assert.ok(route.samples.includes(id) && !wires.some(wire => wire.id === id));
      const images = parts.filter(part => part.inlineData).map(part => part.inlineData);
      assert.deepEqual(images, ['cumulative', 'continuation'].includes(id) ? [{mimeType:'image/png', data:png}] : []);
      if (id === 'continuation') {
        assert.equal(invocations.length, 1);
        assert.equal(invocations[0].functionCall.name, 'read');
        assert.deepEqual(invocations[0].functionCall.args, args);
        assert.equal(invocations[0].thoughtSignature, signature);
        assert.equal(results.length, 1);
        assert.equal(results[0].name, 'read');
        assert.equal(Object.hasOwn(results[0].response, 'error'), false);
        assert.ok(results[0].response.output.includes('2: ' + ownedLine));
        assert.doesNotMatch(results[0].response.output, /F060_OTHER_LINE/);
      } else {
        assert.equal(invocations.length, 0); assert.equal(results.length, 0);
        assert.ok(!JSON.stringify(parts).includes(ownedLine));
      }
      const wire = {id, route, ended:false}; wires.push(wire);
      if (id === 'cumulative') {
        assert.ok(contents.tools.some(tool => tool.functionDeclarations?.some(fn => fn.name === 'read')));
        arrivals.resolve(); await release.promise;
      }
      res.writeHead(200, {'content-type':'text/event-stream'});
      for (const row of bodyFor(id)) res.write('data: ' + JSON.stringify(row) + '\n\n');
      res.end(); wire.ended = true;
    } catch (error) {
      rejected.push(error);
      if (!res.headersSent) res.writeHead(400);
      res.end();
    }
  });
  server.listen(0, '127.0.0.1'); receivers.push(server); await once(server, 'listening');
  return 'http://127.0.0.1:' + server.address().port;
}

function eventView({type, seq, data, sourceEventSeqs}) {
  if (type === 'assistant/message') return {type, seq,
    response:data.message.source.replayState?.response, content:data.message.content,
    usage:data.usage ?? null, usages:data.stream.filter(row => row.type === 'chunk' && row.chunk.type === 'usage').map(row => row.chunk.usage)};
  if (type === 'tool/call') return {type, seq, callId:data.callId, name:data.name, arguments:data.arguments};
  if (type === 'tool/result') return {type, seq, callId:data.message.toolCallId, isError:data.message.isError === true, sourceEventSeqs};
  return {type, seq, ...(type === 'turn/end' ? {reason:data.reason.kind} : {})};
}
const selected = events => events.filter(event => eventTypes.has(event.type)).map(eventView);
function checkUsage(actual, id, route) {
  if (expected[id] === undefined) {
    assert.equal(actual, null, `${id}: no counters were reported`);
    return null;
  }
  assert.ok(actual, `${id}: reported counters must be present`);
  const {route:attribution, ...counts} = actual;
  assert.deepEqual(counts, expected[id]);
  assert.ok(Number.isSafeInteger(attribution?.at) && attribution.at > 0);
  assert.deepEqual(attribution, {provider, model, origin:new URL(route.baseURL).origin, at:attribution.at});
  return counts;
}

function checkStream(usages, id, route) {
  assert.equal(usages.length, Number(expected[id] !== undefined), `${id}: exactly one sample iff reported`);
  checkUsage(usages[0] ?? null, id, route);
}

function checkEvents(route, events) {
  assert.ok(events.every((event, i) => i === 0 || events[i - 1].seq < event.seq));
  assert.ok(!events.some(event => ['approval/asked', 'assistant/attempt'].includes(event.type)));
  const turns = route === routes.alpha ? 1 : route.samples.length;
  assert.deepEqual(events.filter(event => event.type === 'turn/end').map(event => event.reason), Array(turns).fill('completed'));
  const calls = events.filter(event => event.type === 'tool/call'), results = events.filter(event => event.type === 'tool/result');
  assert.equal(calls.length, Number(route === routes.alpha)); assert.equal(results.length, calls.length);
  if (calls.length) {
    assert.equal(calls[0].name, 'read'); assert.equal(calls[0].callId, callId);
    assert.deepEqual(JSON.parse(calls[0].arguments), args);
    assert.deepEqual(results[0], {type:'tool/result', seq:results[0].seq, callId, isError:false, sourceEventSeqs:[calls[0].seq]});
    assert.ok(results[0].seq > calls[0].seq);
  }
  const messages = events.filter(event => event.type === 'assistant/message');
  assert.equal(messages.length, route.samples.length);
  return messages.map((message, index) => {
    const id = route.samples[index];
    assert.equal(message.response?.api, 'google-generative-ai');
    assert.equal(message.response?.provider, provider);
    assert.equal(message.response?.responseId, 'f060-' + id);
    if (id !== 'cumulative') assert.ok(JSON.stringify(message.content).includes(reply(id)));
    checkStream(message.usages, id, route);
    assert.deepEqual(message.usage, message.usages[0] ?? null);
    return [id, checkUsage(message.usage, id, route)];
  });
}

async function history(route) {
  const {ctx, rpc} = host, {sessionId} = route;
  const page = await rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:128}});
  assert.equal(page.hasMore, false);
  const events = selected(page.records.filter(row => row.type === 'event').map(row => row.event));
  const handle = await ctx.sessionPersistence.open(sessionId, 'read');
  try { assert.deepEqual(selected((await handle.read()).events), events); }
  finally { await handle.close(); }
  const projection = await rpc('session/projections', {request:{sessionId}});
  const [uncachedInputTokens, outputTokens, cacheReadTokens] = route.buckets;
  assert.equal(projection.kind, 'sequenced');
  assert.deepEqual(projection.values.tokenUsage, {uncachedInputTokens, outputTokens, cacheReadTokens, cacheWriteTokens:0});
  return {events, tokenUsage:projection.values.tokenUsage};
}

try {
  const phase = process.argv[2]; assert.ok(['write', 'reopen'].includes(phase));
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const statePath = join(root.home, 'f060-state.json');
  const filePath = join(root.workspace, 'f060-owned.txt'); args = {file_path:filePath, offset:2, limit:1};
  const saved = phase === 'reopen' ? JSON.parse(await readFile(statePath, 'utf8')) : undefined;
  const origins = {};
  if (phase === 'write') {
    ownedLine = 'F060_OWNED_' + randomBytes(8).toString('hex');
    await writeFile(filePath, 'F060_OTHER_LINE\n' + ownedLine + '\nF060_OTHER_LINE\n', {flag:'wx', mode:0o400});
    origins.left = await listen('left'); origins.right = await listen('right');
  }
  for (const [name, route] of Object.entries(routes)) Object.assign(route, {ref:'F060_OWNED_' + name.toUpperCase(),
    baseURL:saved?.[name].baseURL ?? `${origins[route.side]}/${route.tenant}/v1beta`,
    ...(saved ? {sessionId:saved[name].sessionId} : {key:randomBytes(24).toString('hex')})});
  const {prepareProfile} = await import('@deepseek-ai/dsh/profile-boot');
  if (phase === 'write') {
    const native = prepareProfile('web');
    await writeFile(native.patchPath, JSON.stringify([...native.patches,
      {id:'llm-pi-ai', config:{providers:{google:profile(routes.initial)}}}]), {mode:0o600});
  }
  host = await startContextHost({...root, allowedOrigins:Object.values(origins), patches:[
    {id:'agent-default-model', config:{provider, model}},
    {id:'tool-fs', config:{read:true, readImage:false, write:false, edit:false, applyPatch:false}},
  ]});
  const {ctx, rpc} = host;
  disposers.push(ctx.on('llm/stream', async function* (options, next) {
    const row = {sessionId:options.sessionId, provider:options.provider, model:options.model, usage:[], finishes:[]};
    streams.push(row);
    for await (const chunk of next()) {
      if (chunk.type === 'usage') row.usage.push(chunk.usage);
      if (chunk.type === 'finish') {
        row.finishes.push(chunk.replayState?.response);
        row.error = chunk.reason.failure?.code;
      }
      yield chunk;
    }
  }, {global:true, prepend:true}));
  disposers.push(ctx.on('session/event', (session, event) => {
    if (!eventTypes.has(event.type)) return;
    const rows = emitted.get(session.id) ?? [];
    rows.push(eventView(event)); emitted.set(session.id, rows);
  }, {global:true}));
  disposers.push(ctx.on('tools/result', (exec, result) => { if (exec.callId === callId) tools.push(result.isError); }));
  disposers.push(ctx.on('fs/observed', (target, _observation, actor) => { if (actor?.callId === callId) fileReads.push(target.displayPath); }));
  const snapshots = {};
  if (phase === 'write') {
    const {credentialRef} = await import('@deepseek-ai/dsh-credentials');
    for (const route of Object.values(routes)) await ctx.credentials.set(credentialRef(route.ref), route.key);
    const owner = (await rpc('llm/listConfigurableProviders')).find(row => row.provider === provider);
    assert.ok(owner);
    const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
    async function choose(route) {
      const settings = await rpc('settings/describe');
      const ns = settings.namespaces.find(row => row.ns === owner.settingsNs);
      await rpc('settings/mutate', {ns:ns.ns, expectedRevision:ns.revision,
        ops:[{op:'set', path:owner.settingsPath, value:profile(route)}]});
    }
    async function prompt(route, id, image = false) {
      if (!route.sessionId) {
        ({sessionId:route.sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}}));
        await rpc('session/selectModel', {request:{sessionId:route.sessionId, provider, model}});
      }
      const content = [{type:'text', text:'F060 sample: ' + id}];
      if (image) content.push({type:'image', data:png, mediaType:'image/png', name:'f060-synthetic.png'});
      assert.equal((await rpc('session/prompt', {request:{sessionId:route.sessionId, requestId:randomUUID(), mode:'queue', content}})).accepted, true);
    }
    async function idle(route) {
      assert.equal((await rpc('session/wait', {request:{sessionId:route.sessionId, timeoutMs:6500}})).reason, 'idle');
      await ctx.sessions.flush(ctx.sessions.get(route.sessionId));
    }
    stage = 'initial-missing';
    for (const id of routes.initial.samples) {
      await prompt(routes.initial, id); await idle(routes.initial);
      assert.equal(wires.at(-1)?.id, id);
      assert.equal(streams.at(-1)?.finishes[0]?.responseId, 'f060-' + id);
    }
    stage = 'other-origin';
    await choose(routes.alpha);
    await prompt(routes.alpha, 'cumulative', true);
    try {
      await Promise.race([arrivals.promise, new Promise((_, reject) => {
        const timeout = new Error('Google tool request did not reach the owned receiver');
        setTimeout(reject, 5000, timeout).unref();
      })]);
      await choose(routes.other); await prompt(routes.other, 'zero'); await idle(routes.other);
      assert.equal(wires.find(wire => wire.id === 'cumulative')?.ended, false);
      assert.equal(wires.find(wire => wire.id === 'zero')?.ended, true);
      await choose(routes.alpha);
    } finally { release.resolve(); }
    stage = 'tool-continuation';
    await idle(routes.alpha);
    assert.deepEqual(tools, [false]); assert.deepEqual(fileReads, [filePath]);
    assert.equal(await readFile(filePath, 'utf8'), 'F060_OTHER_LINE\n' + ownedLine + '\nF060_OTHER_LINE\n');
    const alpha = await history(routes.alpha);
    stage = 'same-origin-tenant';
    await choose(routes.tenant); await prompt(routes.tenant, 'trailing-missing'); await idle(routes.tenant);
    assert.equal(rejected.length, 0);
    assert.deepEqual(wires.map(wire => wire.id), [...routes.initial.samples, 'cumulative', 'zero', 'continuation', 'trailing-missing']);
    assert.ok(wires.every(wire => wire.ended));
    stage = 'live-history';
    for (const [name, route] of Object.entries(routes)) {
      const snapshot = await history(route);
      assert.deepEqual(emitted.get(route.sessionId), snapshot.events);
      if (route === routes.alpha) assert.deepEqual(snapshot, alpha);
      const native = streams.filter(row => row.sessionId === route.sessionId);
      assert.equal(native.length, route.samples.length);
      for (const [i, id] of route.samples.entries()) {
        assert.equal(native[i].provider, provider); assert.equal(native[i].model, model);
        checkStream(native[i].usage, id, route);
        assert.equal(native[i].finishes.length, 1);
        assert.equal(native[i].finishes[0]?.responseId, 'f060-' + id);
      }
      snapshots[name] = {...snapshot, baseURL:route.baseURL, sessionId:route.sessionId};
    }
    await writeFile(statePath, JSON.stringify(snapshots), {flag:'wx', mode:0o600});
  } else {
    stage = 'cold-history';
    for (const [name, route] of Object.entries(routes)) {
      assert.equal(ctx.sessions.get(route.sessionId), undefined);
      snapshots[name] = await history(route);
      assert.deepEqual(snapshots[name].events, saved[name].events);
      assert.deepEqual(snapshots[name].tokenUsage, saved[name].tokenUsage);
    }
  }
  stage = 'settled-usage';
  const cases = Object.fromEntries(Object.entries(routes).map(([name, route]) => [name, checkEvents(route, snapshots[name].events)]));
  report = {phase, cases, requests:wires.length, streams:streams.length, toolRuns:tools.length};
} catch (error) {
  const line = /\/gemini-host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  const wireLine = /\/gemini-host\.mjs:(\d+):\d+/.exec(rejected[0]?.stack ?? '')?.[1];
  const reason = host?.network.firstDenied ?? streams.find(row => row.error)?.error;
  const detail = typeof reason === 'string' ? reason.replaceAll(/[^a-z0-9]+/gi, '-').toLowerCase() : '';
  failure = [stage, line && 'line-' + line, wireLine && 'wire-' + wireLine, detail].filter(Boolean).join('-').slice(0, 64);
} finally {
  try {
    await host?.close();
    if (host) assert.equal(host.network.blocked, 0);
    assert.equal(rejected.length, 0);
    if (report) {
      assert.equal(wires.length, report.requests); assert.equal(streams.length, report.streams);
      assert.equal(tools.length, report.toolRuns);
    }
  } catch { failure ??= 'shutdown'; }
  for (const dispose of disposers.reverse()) dispose();
  for (const receiver of receivers) {
    const closed = once(receiver, 'close'); receiver.close(); receiver.closeAllConnections(); await closed;
  }
}
if (failure) {
  err('GXDE_NATIVE_USAGE_FAILED ' + failure + '\n');
  process.exitCode = 1;
} else out('GXDE_GEMINI_USAGE ' + JSON.stringify(report) + '\n');
