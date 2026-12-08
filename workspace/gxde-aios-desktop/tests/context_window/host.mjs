#!/usr/bin/env node
// F079: stock packaged web Host, native writable settings, and an owned pi-ai receiver.
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {appendFile, mkdir, readFile, readdir, readlink, stat, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {gunzipSync} from 'node:zlib';

// The protocol is JSON lines only; the stock Host may otherwise print credentials or URLs.
const emit = process.stdout.write.bind(process.stdout);
for (const stream of [process.stdout, process.stderr]) stream.write = (_data, encoding, callback) => {
  if (typeof encoding === 'function') encoding(); else callback?.(); return true;
};
const line = value => new Promise((resolve, reject) => emit(JSON.stringify(value) + '\n', error => error ? reject(error) : resolve()));
const check = (condition, code) => { if (!condition) throw Object.assign(new Error(code), {code}); };
const hash = value => createHash('sha256').update(value).digest('hex');
const text = content => typeof content === 'string' ? content : (content ?? []).filter(part => part.type === 'text').map(part => part.text).join('');
const pick = (value, keys) => Object.fromEntries(keys.filter(key => Object.hasOwn(value ?? {}, key)).map(key => [key, value[key]]));
const target = 'capacity-unknown', peer = 'capacity-known', model = 'shared-text', neighbor = 'other-text';
const namespace = 'llm-pi-ai', titles = {target:'Context target', peer:'Context peer'}, ids = {};
const tags = ['F079 before', 'F079 overridden', 'F079 cleared'];
const targetFieldPath = ['providers', target, 'models', '1', 'contextWindow'];
const routes = {
  [target]: {ref:'GXDE_CONTEXT_TARGET', secret:randomUUID(), models:[{id:neighbor, contextWindow:96000}, {id:model}]},
  [peer]: {ref:'GXDE_CONTEXT_PEER', secret:randomUUID(), models:[{id:model, contextWindow:1000000}, {id:neighbor, contextWindow:96000}]},
};
for (const route of Object.values(routes)) Object.assign(route, {collections:0, requests:0});
const writes = [], prompts = [], receipts = [], failures = [], operators = new Set(), pending = new Set();
let receiver, host, rpc, profilePath, phase = 'isolation', discovery, owners, observationIndex = 0, isolated = false;
let requestGeneration = 0;
const diagnostic = (error, source = phase) => ({phase:source,
  code:String(error.code ?? error.name).replace(/[^\w.-]/g, '').slice(0,80),
  line:error.stack?.match(/\/host\.mjs:(\d+)/)?.[1] ?? null});
const remember = (error, source) => { failures.push(diagnostic(error, source)); };

async function receive(req, res) {
  check(req.socket.remoteAddress === '127.0.0.1', 'receiver-not-loopback');
  const provider = Object.keys(routes).find(id => req.url?.startsWith('/' + id + '/v1/'));
  check(provider, 'receiver-unknown-route');
  const route = routes[provider], path = req.url.slice(('/' + provider + '/v1/').length);
  check(req.headers.authorization === 'Bearer ' + route.secret && req.headers.cookie === undefined, 'receiver-auth-or-cookie');
  if (req.method === 'GET' && path === 'models') {
    route.collections++;
    res.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:route.models.map(row => ({
      id:row.id, max_output_tokens:128, ...(row.contextWindow === undefined ? {} : {context_window:row.contextWindow}),
    }))}));
    return;
  }
  check(req.method === 'POST' && path === 'chat/completions', 'receiver-unexpected-operation');
  route.requests++;
  let size = 0; const chunks = [];
  for await (const chunk of req) { size += chunk.length; check(size <= 1024 * 1024, 'receiver-body-too-large'); chunks.push(chunk); }
  const raw = Buffer.concat(chunks, size), body = JSON.parse(raw);
  check(Object.values(routes).every(route => !raw.includes(route.secret)), 'receiver-credential-in-body');
  check(provider === target && body.model === model && body.stream === true, 'receiver-wrong-route-or-mode');
  const users = body.messages.filter(message => message.role === 'user').map(message => text(message.content));
  const matching = prompts.filter(prompt => !receipts.some(receipt => receipt.requestId === prompt.requestId)
    && users.some(content => content.split('\n').some(value => value.trim() === prompt.tag)));
  check(matching.length === 1, 'receiver-unattributed-or-duplicate-request');
  const prompt = matching[0], outputCap = body.max_completion_tokens ?? body.max_tokens ?? null;
  check(outputCap === 128, 'receiver-output-cap-changed');
  check(prompt.tag === tags[receipts.length], 'receiver-marker-order');
  const receipt = {tag:prompt.tag, provider, model, sessionId:prompt.sessionId, requestId:prompt.requestId,
    outputCap, outputCapField:body.max_completion_tokens === undefined ? 'max_tokens' : 'max_completion_tokens',
    authenticated:true, cookieAbsent:true, requestBytes:size, requestSha256:hash(raw), finished:false};
  receipts.push(receipt);
  const answer = 'Ack ' + prompt.tag, usage = {prompt_tokens:83, completion_tokens:4, total_tokens:87};
  const event = (delta, finish_reason, usage) => 'data: ' + JSON.stringify({id:'context-receipt-' + receipts.length,
    object:'chat.completion.chunk', created:1700000000, model, choices:[{index:0, delta, finish_reason}],
    ...(usage ? {usage} : {})}) + '\n\n';
  const response = event({role:'assistant', content:answer}, null) + event({}, 'stop', usage) + 'data: [DONE]\n\n';
  const finished = once(res, 'finish');
  res.writeHead(200, {'content-type':'text/event-stream'}).end(response);
  await finished; Object.assign(receipt, {finished:true, answer, usage, responseSha256:hash(response)});
}

// Passive HTTP tap: forward every byte unchanged, retaining only the allowed mutation fields.
// No settings service method, persistence method, native event, or client response is replaced.
function observeDesktop(req, res) {
  const path = req.url?.split('?', 1)[0];
  if (req.method !== 'POST' || !['/api/settings/mutate', '/api/settings/update', '/api/settings/replace', '/api/session/prompt'].includes(path)) return;
  requestGeneration++;
  let size = 0, responseSize = 0, row; const chunks = [], responseChunks = [];
  let settle; const completed = new Promise(resolve => { settle = resolve; }); pending.add(completed);
  res.once('close', () => { pending.delete(completed); settle(); });
  req.on('data', chunk => { size += chunk.length; if (size <= 1024 * 1024) chunks.push(chunk); });
  req.once('end', () => { try {
    check(size <= 1024 * 1024, 'desktop-request-too-large');
    const frame = JSON.parse(Buffer.concat(chunks, size)), args = frame.payload.args;
    check('/api/' + frame.method === path && typeof frame.rpcId === 'string' && !operators.has(frame.rpcId), 'desktop-request-origin');
    if (path === '/api/session/prompt') {
      const request = args.request, tag = text(request.content);
      check(request.sessionId === ids.target && tags.includes(tag), 'desktop-prompt-scope');
      check(typeof request.requestId === 'string' && request.requestId.length > 0 && request.requestId.length < 200, 'desktop-request-id');
      check(!prompts.some(prompt => prompt.requestId === request.requestId || prompt.tag === tag), 'desktop-duplicate-prompt');
      row = {rpcId:frame.rpcId, origin:'desktop', sessionId:request.sessionId, requestId:request.requestId, tag};
      prompts.push(row);
    } else {
      check(path === '/api/settings/mutate', 'desktop-whole-settings-write');
      check(args.ns === namespace && Array.isArray(args.ops) && args.ops.length === 1, 'desktop-settings-namespace-or-count');
      const operation = args.ops[0];
      check(JSON.stringify(operation.path) === JSON.stringify(targetFieldPath), 'desktop-settings-field-scope');
      check(operation.op === 'set' || operation.op === 'unset', 'desktop-settings-operation');
      check(Number.isSafeInteger(args.expectedRevision) && args.expectedRevision >= 0, 'desktop-settings-revision-missing');
      check(operation.op !== 'set' || (Number.isSafeInteger(operation.value) && operation.value >= 1), 'desktop-invalid-context-value');
      row = {rpcId:frame.rpcId, origin:'desktop', namespace, path:operation.path, op:operation.op,
        ...(operation.op === 'set' ? {value:operation.value} : {}), expectedRevision:args.expectedRevision, status:null, ok:null};
      writes.push(row);
    }
  } catch (error) { remember(error, 'desktop-request'); } });
  if (path === '/api/settings/mutate') {
    const capture = (chunk, encoding) => {
      if (chunk === undefined || chunk === null || typeof chunk === 'function') return;
      const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, typeof encoding === 'string' ? encoding : undefined);
      responseSize += bytes.length; if (responseSize <= 1024 * 1024) responseChunks.push(bytes);
    };
    const write = res.write, end = res.end;
    res.write = function(chunk, encoding, callback) { capture(chunk, encoding); return write.call(this, chunk, encoding, callback); };
    res.end = function(chunk, encoding, callback) { capture(chunk, encoding); return end.call(this, chunk, encoding, callback); };
  }
  res.once('finish', () => {
    try {
      if (row) {
        row.status = res.statusCode;
        if (path === '/api/settings/mutate') {
          check(responseSize <= 1024 * 1024, 'settings-response-too-large');
          const encoding = res.getHeader('content-encoding') ?? 'identity';
          check(encoding === 'identity' || encoding === 'gzip', 'unknown-settings-response-encoding');
          const wire = responseChunks.length === 1 ? responseChunks[0] : Buffer.concat(responseChunks, responseSize);
          const body = encoding === 'gzip' ? gunzipSync(wire, {maxOutputLength:1024 * 1024}) : wire;
          const frame = JSON.parse(body);
          row.responseEncoding = encoding;
          check(frame.rpcId === row.rpcId && typeof frame.result?.ok === 'boolean', 'settings-response-identity');
          row.ok = frame.result.ok;
          if (row.ok) row.revision = frame.result.value.revision;
          else row.errorCode = String(frame.result.error?.code ?? 'unknown').replace(/[^\w/.-]/g, '').slice(0,80);
        }
      }
    } catch (error) { remember(error, 'desktop-response'); }
    pending.delete(completed); settle();
  });
}

function modelRow(section, provider, id) { return section?.providers?.[provider]?.models?.find(row => row.id === id); }
const explicitWindow = row => Object.hasOwn(row ?? {}, 'contextWindow') ? row.contextWindow : null;
async function settingsSnapshot() {
  const section = (await rpc('settings/describe')).namespaces.find(row => row.ns === namespace);
  check(section?.applies === 'live', 'settings-live-namespace-missing');
  const targetRow = section.value.providers?.[target]?.models?.[targetFieldPath[3]];
  check(targetRow?.id === model, 'settings-target-row-moved');
  const from = (layer, provider = target, id = model) => explicitWindow(modelRow(section[layer], provider, id));
  const [bytes, info] = await Promise.all([readFile(profilePath), stat(profilePath, {bigint:true})]);
  return {namespace, revision:section.revision, writable:host.ctx.get('settings').writable, targetFieldPath,
    configured:from('value'), userWindow:from('user'), baseWindow:from('base'),
    neighborWindow:from('value', target, neighbor), neighborUserWindow:from('user', target, neighbor), neighborBaseWindow:from('base', target, neighbor),
    peerWindow:from('value', peer), peerUserWindow:from('user', peer), peerBaseWindow:from('base', peer),
    outputCap:targetRow.maxTokens, runtimeDefaultWindow:section.value.providers[target].defaultContextWindow,
    sources:Object.fromEntries(['value', 'user', 'base'].map(layer => [layer, {
      contextWindow:from(layer), present:Object.hasOwn(modelRow(section[layer], target, model) ?? {}, 'contextWindow'),
      modelRowId:modelRow(section[layer], target, model)?.id ?? null,
    }])),
    outsideTargetSha256:hash(JSON.stringify(section.value, function(key, value) {
      return this === targetRow && key === 'contextWindow' ? undefined : value;
    })),
    routeRows:Object.fromEntries(Object.keys(routes).map(provider => [provider,
      section.value.providers[provider].models.map(row => pick(row, ['id', 'contextWindow', 'maxTokens']))])),
    settingsFile:{sha256:hash(bytes), identity:[info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].map(String)}};
}

async function sessionSnapshot(id) {
  const {values, asOfSeq} = await rpc('session/projections', {request:{sessionId:id}});
  const {records, hasMore} = await rpc('session/events', {request:{address:{kind:'session', sessionId:id}, maxMessages:256}});
  check(!hasMore, 'session-event-page-truncated');
  // A response may finish while observing. Keep events on the projection's own sequence boundary.
  const events = records.filter(row => row.type === 'event' && row.event.seq <= asOfSeq).map(row => row.event);
  const last = type => events.findLast(event => event.type === type);
  const header = last('request/header'), context = last('request/context'), assistant = last('assistant/message'), end = last('turn/end');
  const user = events.findLast(event => event.type === 'user/message' && event.data.source?.kind === 'user');
  const config = header?.data.header.config, usage = assistant?.data.usage;
  const answer = assistant ? text(assistant.data.message.content) : null;
  check(answer === null || tags.some(tag => answer === 'Ack ' + tag), 'unexpected-assistant-answer');
  return {id, contextWindow:context?.data.contextWindow ?? null, reportedInput:values.contextPressure?.pressureTokens ?? null,
    pressureWindow:values.contextPressure?.contextWindow ?? null, answer, requestId:user?.data.source.rpcId ?? null,
    end:end?.data.reason.kind ?? null, asOfSeq, contextSeq:context?.seq ?? null, turns:events.filter(event => event.type === 'turn/end').length,
    header:header ? {seq:header.seq, ...pick(config, ['provider', 'model', 'maxTokens'])} : null,
    context:context ? {seq:context.seq, ...pick(context.data, ['provider', 'model', 'contextWindow'])} : null,
    next:values.modelSelection?.next ?? null, lastUsed:values.modelSelection?.lastUsed ?? null,
    userSeq:user?.seq ?? null, answerSeq:assistant?.seq ?? null, endSeq:end?.seq ?? null,
    tag:user ? tags.find(tag => tag === text(user.data.content)) ?? null : null,
    answerRoute:assistant ? pick(assistant.data.message.source, ['provider', 'model']) : null,
    usage:usage ? pick(usage, ['inputTokens', 'cacheReadTokens', 'cacheWriteTokens', 'outputTokens', 'totalTokens']) : null,
    eventsSha256:hash(JSON.stringify(events))};
}

async function snapshot() {
  for (let attempt = 0; attempt < 8; attempt++) {
    await Promise.all(pending);
    const generation = requestGeneration;
    const settings = await settingsSnapshot(), session = await sessionSnapshot(ids.target), peerSession = await sessionSnapshot(ids.peer);
    if (generation !== requestGeneration || pending.size !== 0) continue;
    // Only these arrays remain live after the reads; detach them before either evidence sink awaits I/O.
    const evidence = structuredClone({writes, prompts, receipts, failures});
    return {index:++observationIndex, ...settings, ...evidence, session, peerSessionId:ids.peer, peerSession,
      owners, discovery, receiver:Object.fromEntries(Object.entries(routes).map(([id, route]) => [id,
        {collectionRequests:route.collections, modelRequests:route.requests}]))};
  }
  check(false, 'observation-did-not-settle');
}

async function main() {
  check(process.argv.length === 2, 'host-takes-no-arguments');
  check(process.cwd() === '/work/host' && process.env.HOME === '/work/host'
    && process.env.DSH_HOME === '/work/host/dsh' && process.env.DSH_AGENTS_HOME === '/work/host/agents', 'private-home-required');
  check((await readdir('/work/host')).length === 0, 'private-home-not-empty');
  check(((await stat('/work/host')).mode & 0o077) === 0 && ((await stat('/receipts')).mode & 0o077) === 0, 'private-output-permissions');
  for (const ns of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + ns.toUpperCase()];
    check(typeof outer === 'string' && outer !== await readlink('/proc/self/ns/' + ns), 'missing-private-' + ns + '-namespace');
  }
  check(!Object.entries(process.env).some(([key, value]) => /^(http|https|all)_proxy$/i.test(key) && value), 'proxy-environment-forbidden');
  process.umask(0o077);
  isolated = true;
  receiver = createServer((req, res) => {
    requestGeneration++;
    const operation = receive(req, res).catch(error => {
      remember(error, 'receiver'); if (!res.headersSent) res.writeHead(400); res.end();
    }).finally(() => pending.delete(operation));
    pending.add(operation);
  });
  receiver.requestTimeout = 6000; receiver.headersTimeout = 6000;
  receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
  const origin = 'http://127.0.0.1:' + receiver.address().port;
  const manifest = JSON.parse(await readFile('/runtime/gxde-host-runtime.json', 'utf8'));
  check(manifest.entry === 'scripts/start-host.mjs' && manifest.versions['@deepseek-ai/dsh'] === '0.2.2-rc.1', 'wrong-packaged-runtime');
  const installed = createRequire('/runtime/scripts/start-host.mjs');
  const {prepareProfile} = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh/profile-boot')));
  const profile = prepareProfile('web'); profilePath = profile.patchPath;
  check(profile.dir === '/work/host/dsh/profiles/web' && profilePath === profile.dir + '/cordis.patch.yml', 'profile-outside-private-home');
  const providers = Object.fromEntries(Object.entries(routes).map(([provider, route]) => [provider, {
    displayName:provider, api:'openai-completions', baseURL:origin + '/' + provider + '/v1', apiKeyEnv:route.ref,
    defaultContextWindow:1000000, timeoutMs:6000, retryPolicy:{mode:'normal', maxRetries:0},
    models:route.models.map(row => ({...row, name:row.id, input:['text'], maxTokens:128})),
  }]));
  // Seed the official user document once, BEFORE boot. --patch would leave an immutable overlay above it.
  await writeFile(profilePath, JSON.stringify([...profile.patches,
    {id:'web-runtime', config:{openBrowser:false, printUrl:false, surfaceContext:false}},
    {id:'session-controller', config:{nativeOpen:false}},
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'session-title-first-prompt-llm', 'session-title-all-prompts'].map(id => ({id, disabled:true})),
    {id:namespace, config:{providers}}, {id:'agent-default-model', config:{provider:target, model}},
  ]), {mode:0o600});
  phase = 'managed-start';
  const {startHost} = await import('/runtime/scripts/start-host.mjs');
  host = await startHost({args:['--port', '0']});
  const {ctx} = host, active = ctx.get('profileContext'), settings = ctx.get('settings');
  check(active.name === 'web' && active.patchPath === profilePath && active.startedBundles.includes('@deepseek-ai/dsh-base'), 'stock-profile-not-active');
  check(settings.writable && settings.documentPath === profilePath, 'settings-does-not-own-private-profile');
  const address = new URL(ctx.get('webApp').getAdvertisedUrl());
  check(address.protocol === 'http:' && address.hostname === '127.0.0.1' && Number(address.port) > 0, 'host-not-loopback');
  const launchUrl = ctx.get('connection').authenticatedUrl(address.href);
  const login = await fetch(launchUrl, {redirect:'manual', signal:AbortSignal.timeout(8000)});
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';', 1)[0];
  check(cookie, 'host-authentication-missing'); await login.body?.cancel();
  rpc = async (method, args = {}) => {
    check(method !== 'session/prompt' && (!method.startsWith('settings/') || method === 'settings/describe'), 'observer-write-or-prompt-forbidden');
    const rpcId = randomUUID(); operators.add(rpcId);
    const response = await fetch(new URL('/api/' + method, address), {method:'POST', redirect:'error', signal:AbortSignal.timeout(8000),
      headers:{cookie, 'content-type':'application/json'}, body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
    const frame = await response.json();
    check(response.status === 200 && frame.rpcId === rpcId && frame.result?.ok === true, 'native-' + method.replace('/', '-') + '-refused');
    return frame.result.value;
  };
  phase = 'owned-sessions';
  owners = (await rpc('llm/listConfigurableProviders')).filter(row => Object.hasOwn(routes, row.provider))
    .map(row => pick(row, ['provider', 'declared', 'settingsNs', 'settingsPath']));
  check(owners.length === 2 && owners.every(row => row.declared && row.settingsNs === namespace
    && JSON.stringify(row.settingsPath) === JSON.stringify(['providers', row.provider])), 'configured-route-ownership');
  discovery = {};
  for (const [provider, route] of Object.entries(routes)) {
    await rpc('credentials/set', {ref:route.ref, value:route.secret});
    const listed = await rpc('llm/discoverModels', {settingsNs:namespace,
      request:{provider, api:'openai-completions', baseURL:providers[provider].baseURL}});
    check(listed.length === 2 && route.models.every(row => listed.some(item => item.id === row.id
      && (item.contextWindow ?? null) === (row.contextWindow ?? null))), 'synthetic-discovery-mismatch');
    discovery[provider] = listed.map(row => ({id:row.id, contextWindow:row.contextWindow ?? null}));
  }
  await mkdir('/work/host/project', {mode:0o700});
  const {workspace} = await rpc('workspace/create', {request:{path:'/work/host/project'}});
  for (const [key, provider] of Object.entries({target, peer})) {
    const {sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}}); ids[key] = sessionId;
    await rpc('session/rename', {request:{sessionId, title:titles[key]}});
    await rpc('session/selectModel', {request:{sessionId, provider, model}});
  }
  const initial = await settingsSnapshot();
  check(initial.configured === null && initial.userWindow === null && initial.baseWindow === null
    && initial.neighborWindow === 96000 && initial.peerWindow === 1000000 && initial.outputCap === 128, 'initial-settings-scope');
  check(receipts.length === 0 && failures.length === 0, 'startup-inference-or-failure');
  ctx.webServer.server.prependListener('request', observeDesktop);
  phase = 'operator';
  await line({ready:true, launchUrl, target, peer, model, neighbor, ids, titles, namespace, targetFieldPath});
  for await (const command of createInterface({input:process.stdin, terminal:false})) {
    if (command === 'quit') { await line({stopping:true}); break; }
    check(command === 'observe', 'unknown-host-command');
    const current = await snapshot();
    await appendFile('/receipts/host-observations.jsonl', JSON.stringify(current) + '\n', {mode:0o600});
    await line(current);
  }
}

try { await main(); }
catch (error) { process.exitCode = 1; remember(error); await line({error:diagnostic(error), failures}); }
finally {
  try {
    if (receiver?.listening) await new Promise(resolve => { receiver.close(resolve); receiver.closeAllConnections(); });
    if (failures.length) process.exitCode = 1;
    if (isolated) await writeFile('/receipts/host-summary.json', JSON.stringify({writes, prompts, receipts, failures, observations:observationIndex,
      exit:process.exitCode ?? 0}, null, 2) + '\n', {mode:0o600});
  } finally { if (host) await host.shutdown.shutdown(process.exitCode || 0); }
}
