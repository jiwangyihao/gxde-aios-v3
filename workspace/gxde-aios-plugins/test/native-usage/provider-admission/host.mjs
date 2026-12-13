// Installed DSH only. One real session, two successful prompts, plus a separate
// selection-only control for Vertex without a named reference. No legacy login.
import assert from 'node:assert/strict';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, readdir, readlink, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import net from 'node:net';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';

const hash = value => createHash('sha256').update(value).digest('hex');
const home = process.cwd(), out = '/mnt/run/', ns = 'llm-pi-ai';
const google = {provider:'google', model:'gemini-2.5-flash'};
const vertex = {provider:'google-vertex', model:google.model};
const ordinary = {provider:'deepseek', model:'deepseek-flash'};
const cloudRef = 'GOOGLE_CLOUD_API_KEY', ordinaryRef = 'DEEPSEEK_API_KEY';
const proofBytes = await readFile(out + 'boundary.json');
const proof = JSON.parse(proofBytes);
assert.equal(proof.schema, 'f061-admission-v1');
assert.equal(process.getuid(), 1000);
assert.equal(process.execPath, '/mnt/host/node_modules/node/bin/node');
assert.equal(fileURLToPath(import.meta.url), '/mnt/cases/F061/host.mjs');
assert.equal(proof.inputSha256['host.mjs'], hash(await readFile(new URL(import.meta.url))));
assert.equal(process.argv.length, 2);
assert.match(home, /^\/tmp\/f061-[\w-]+$/);
assert.equal(home, proof.home); assert.equal(home, process.env.HOME);
assert.deepEqual(await readdir(home), []);
for (const name of ['net','pid','mnt']) assert.equal(await readlink('/proc/self/ns/' + name), proof.namespaces[name]);
process.umask(0o077);
for (const dir of ['dsh','agents','state','config','data','runtime','cache','tmp','workspace']) await mkdir(join(home, dir));

// Same private transport boundary as test/context-host.mjs. Only loopback
// receivers and the authenticated Host origin are allowed, never child programs.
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

const report = {schema:'f061-installed-observations-v1', status:'INCOMPLETE', pid:process.pid,
  boundarySha256:hash(proofBytes), deviceVerdict:null, wire:[], cuts:[], rejectedRequests:0};
const keys = Object.fromEntries(['google','legacy','deepseek'].map(k => [k, randomBytes(24).toString('hex')]));
const servers = [], origins = {};
let stage = 'setup', expected, host, fence;
const fail = error => {
  const at = /\/host\.mjs:(\d+):/.exec(error?.stack ?? '')?.[1];
  report.failure ??= {stage, line:at && Number(at)};
};
const noKey = text => Object.values(keys).every(key => !text.includes(key));

async function listen(provider) {
  const server = createServer(async (req, res) => {
    try {
      assert.equal(req.socket.remoteAddress, '127.0.0.1');
      assert.equal(req.method, 'POST');
      const turn = expected;
      assert.equal(turn?.provider, provider); assert.equal(turn.received, false);
      turn.received = true;
      const gemini = provider === google.provider;
      const path = gemini ? '/v1beta/models/' + google.model + ':streamGenerateContent' : '/v1/chat/completions';
      assert.equal(req.url, path + (gemini ? '?alt=sse' : ''));
      const {authorization, 'x-goog-api-key':geminiKey, ...other} = req.headers;
      assert.ok(gemini ? geminiKey === keys.google && !authorization : authorization === 'Bearer ' + keys.deepseek && !geminiKey);
      const chunks = []; let length = 0;
      for await (const chunk of req) { length += chunk.length; assert.ok(length <= 524288); chunks.push(chunk); }
      const raw = Buffer.concat(chunks).toString('utf8');
      assert.ok(noKey(raw + req.url + JSON.stringify(other)));
      const body = JSON.parse(raw);
      if (!gemini) { assert.equal(body.model, ordinary.model); assert.equal(body.stream, true); }
      const users = (gemini ? body.contents : body.messages).filter(row => row.role === 'user');
      // Gemini can carry a later system reminder as another user message.
      const texts = users.flatMap(row => {
        const blocks = gemini ? row.parts : row.content;
        return typeof blocks === 'string' ? [blocks] : blocks.map(part => part.text);
      });
      assert.equal(texts.filter(text => text === turn.prompt).length, 1);
      const row = {provider, method:req.method, path, model:turn.model, origin:origins[provider],
        source:gemini ? 'GEMINI_API_KEY:env' : 'DEEPSEEK_API_KEY:file', matchingSource:true,
        promptSha256:hash(turn.prompt), replySha256:hash(turn.reply)};
      report.wire.push(row);
      res.writeHead(200, {'content-type':'text/event-stream'});
      const send = value => res.write('data: ' + JSON.stringify(value) + '\n\n');
      if (gemini) {
        send({responseId:randomUUID(), modelVersion:google.model, candidates:[{index:0,
          content:{role:'model', parts:[{text:turn.reply}]}, finishReason:'STOP'}],
          usageMetadata:{promptTokenCount:8, candidatesTokenCount:2, totalTokenCount:10}});
      } else {
        const frame = {id:randomUUID(), object:'chat.completion.chunk'};
        send({...frame, choices:[{index:0, delta:{role:'assistant', content:turn.reply}, finish_reason:null}]});
        send({...frame, choices:[{index:0, delta:{}, finish_reason:'stop'}],
          usage:{prompt_tokens:8, completion_tokens:2, total_tokens:10}});
        res.write('data: [DONE]\n\n');
      }
      res.end(); row.status = res.statusCode;
    } catch (error) {
      report.rejectedRequests++; fail(error);
      if (!res.headersSent) res.writeHead(400);
      res.end();
    }
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening'); servers.push(server);
  origins[provider] = 'http://127.0.0.1:' + server.address().port;
}

async function run() {
  // Synthetic environment values are created only inside the admitted empty HOME.
  process.env.GEMINI_API_KEY = keys.google;
  process.env.GOOGLE_API_KEY = keys.legacy;
  for (const {provider} of [google, vertex, ordinary]) await listen(provider);
  fence = networkBoundary(Object.values(origins));
  const {installedRuntime, runtimeModule} = await import('/mnt/host/scripts/runtime-manifest.mjs');
  const runtime = installedRuntime(); assert.equal(runtime.root, '/mnt/host');
  const installed = id => import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/' + id)).href);
  const {prepareProfile} = await installed('dsh/profile-boot');
  const {credentialRef, credentialKey} = await installed('dsh-credentials');
  const profile = prepareProfile('web');
  assert.ok(profile.patchPath.startsWith(process.env.DSH_HOME + '/'));
  // Explicit capacities for the loopbacks. A 32k test window cannot cover the
  // installed compactor's 65,536-token headroom when changing providers.
  const config = ({provider, model}, ref) => ({baseURL:origins[provider] + (provider === 'google' ? '/v1beta' : '/v1'),
    ...(ref ? {apiKeyEnv:ref} : {}), models:[{id:model, contextWindow:provider === 'deepseek' ? 1000000 : 1048576,
      maxTokens:128, input:['text']}],
    retryPolicy:{mode:'normal', maxRetries:0}});
  const providers = {google:config(google), 'google-vertex':config(vertex, cloudRef), deepseek:config(ordinary, ordinaryRef)};
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, {id:ns, config:{providers}},
    {id:'agent-default-model', config:ordinary}]), {mode:0o600});
  const disabled = ['session-title-llm','llm-deepseek','llm-deepseek-account','web-search-deepseek','web-deepseek-api',
    'web-fetch-http','session-telemetry-otel','desktop-product-telemetry','product-analytics','workspace-changes',
    'directory-picker','open-in-app','ds-harness-remote','gxde-plugin-remote-companion','dsh-go-bridge'];
  const overlay = join(home, 'offline.patch.json');
  await writeFile(overlay, JSON.stringify([...disabled.map(id => ({id, disabled:true})),
    {id:'web-runtime', config:{openBrowser:false, printUrl:false, surfaceContext:false}},
    {id:'session-controller', config:{nativeOpen:false}}]), {flag:'wx', mode:0o600});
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
  stage = 'directory';
  const directory = await rpc('llm/listConfigurableProviders');
  report.catalog = {};
  for (const {provider} of [google, vertex, ordinary]) {
    const row = directory.find(r => r.provider === provider && r.settingsNs === ns);
    assert.equal(row.declared, false); assert.ok(!row.error);
    const flow = ctx.authorization.describe(credentialKey(ns, provider));
    report.catalog[provider] = {declared:row.declared, nativeAuth:row.nativeAuth, methods:flow.methods.map(m => m.id)};
  }
  assert.deepEqual(report.catalog.google.nativeAuth, {env:['GEMINI_API_KEY'], oauth:false});
  assert.deepEqual(report.catalog.google.methods, ['api-key']);
  assert.deepEqual(report.catalog['google-vertex'].methods, ['api-key']);
  await rpc('credentials/set', {ref:ordinaryRef, value:keys.deepseek});
  const describe = ref => ctx.credentials.describe(credentialRef(ref));
  report.sources = {};
  for (const ref of ['GEMINI_API_KEY','GOOGLE_API_KEY',cloudRef,ordinaryRef,'GOOGLE_APPLICATION_CREDENTIALS']) {
    const info = await describe(ref); report.sources[ref] = info.source ?? null;
  }
  assert.deepEqual(report.sources, {GEMINI_API_KEY:'env', GOOGLE_API_KEY:'env', GOOGLE_CLOUD_API_KEY:null,
    DEEPSEEK_API_KEY:'file', GOOGLE_APPLICATION_CREDENTIALS:null});
  const settings = async () => (await rpc('settings/describe')).namespaces.find(v => v.ns === ns);
  const change = async (route, ref) => {
    const value = config(route, ref);
    await rpc('settings/mutate', {ns, expectedRevision:(await settings()).revision,
      ops:[{op:'set', path:['providers', route.provider], value}]});
    const saved = (await settings()).value.providers[route.provider];
    assert.equal(saved.apiKeyEnv, ref); assert.equal(saved.baseURL, value.baseURL);
    assert.equal(saved.models[0].id, route.model);
  };
  const {workspace} = await rpc('workspace/create', {request:{path:join(home, 'workspace')}});
  const create = async () => (await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}})).sessionId;
  const id = await create(); report.sessionId = id;
  const select = async (sessionId, route) => (await rpcFrame('session/selectModel', {request:{sessionId, ...route}})).result;
  const current = async sessionId => (await ctx.sessionController.resolveAgent(sessionId)).agent.model.current();
  const defaultModel = () => ctx.agentDefaultModel.currentSelection();
  const waitDefault = async route => {
    // selectModel acknowledges the session before the stock asynchronous default save.
    const deadline = Date.now() + 3000;
    while (defaultModel().provider !== route.provider && Date.now() < deadline) await delay(20);
    assert.deepEqual(defaultModel(), route);
  };
  const events = async sessionId => {
    await ctx.sessions.flush(ctx.sessions.get(sessionId));
    const log = await ctx.sessionPersistence.open(sessionId, 'read');
    try { return (await log.read()).events; } finally { await log.close(); }
  };
  const cut = async (label, sessionId = id) => {
    const active = await current(sessionId), history = await events(sessionId);
    const selection = history.filter(e => e.type === 'model/selection').map(e => ({seq:e.seq, ...e.data}));
    const state = {active, default:defaultModel(), selection, requests:report.wire.length,
      headers:history.filter(e => e.type === 'request/header').length, turns:history.filter(e => e.type === 'turn/end').length};
    report.cuts.push({label, sessionId, ...state});
    assert.equal(report.rejectedRequests, 0);
    return state;
  };
  const turn = async route => {
    const requestId = randomUUID(), marker = 'F061 ' + randomUUID(), reply = 'answer ' + randomUUID();
    const count = report.wire.length;
    expected = {...route, prompt:marker, reply, received:false};
    const value = await rpc('session/prompt', {request:{sessionId:id, requestId, mode:'queue', content:[{type:'text', text:marker}]}});
    assert.equal(value.accepted, true);
    const waited = await rpc('session/wait', {request:{sessionId:id, timeoutMs:8000}});
    assert.equal(waited.reason, 'idle');
    expected = undefined;
    const log = await events(id), ends = log.filter(e => e.type === 'turn/end');
    const last = ends.at(-1), reason = last?.data.reason;
    if (reason?.kind !== 'completed' || report.wire.length !== count + 1) {
      const recent = log.filter(e => e.seq > (ends.at(-2)?.seq ?? -1));
      const route = recent.findLast(e => e.type === 'request/header')?.data.header.config;
      report.failedTurn = {requestId, terminal:reason?.kind, code:reason?.error?.code,
        provider:route?.provider, model:route?.model, received:report.wire.length - count,
        events:recent.map(e => e.type)};
    }
    assert.equal(report.wire.length, count + 1);
    assert.equal(ends.length, count + 1); assert.equal(ends.at(-1).data.reason.kind, 'completed');
    const messages = log.filter(e => e.type === 'assistant/message'); assert.equal(messages.length, ends.length);
    const submitted = log.filter(e => e.type === 'user/message' && e.data.source?.rpcId === requestId);
    assert.equal(submitted.length, 1);
    const [user] = submitted, assistant = messages.at(-1);
    const header = log.filter(e => e.type === 'request/header').at(-1);
    assert.equal(user.data.source.kind, 'user');
    const text = blocks => blocks.filter(b => b.type === 'text').map(b => b.text).join('');
    assert.equal(text(user.data.content), marker); assert.equal(text(assistant.data.message.content), reply);
    for (const observed of [header.data.header.config, assistant.data.message.source]) {
      assert.equal(observed.provider, route.provider); assert.equal(observed.model, route.model);
    }
    assert.equal(assistant.data.usage.route.origin, origins[route.provider]);
    assert.ok(user.seq > (ends.at(-2)?.seq ?? -1) && user.seq < assistant.seq);
    assert.ok(header.seq < assistant.seq && assistant.seq < ends.at(-1).seq);
    return {...route, requestId, userSeq:user.seq, headerSeq:header.seq, assistantSeq:assistant.seq,
      endSeq:ends.at(-1).seq, terminal:ends.at(-1).data.reason.kind, replySha256:hash(text(assistant.data.message.content))};
  };
  stage = 'gemini-env';
  assert.deepEqual((await select(id, google)).value.selected, google);
  await waitDefault(google);
  report.supported = await turn(google);
  stage = 'ordinary-selection';
  assert.deepEqual((await select(id, ordinary)).value.selected, ordinary);
  await waitDefault(ordinary);
  const before = await cut('ordinary-selected');
  assert.deepEqual(before.active, ordinary); assert.equal(before.requests, 1);
  assert.deepEqual(before.selection.map(s => s.provider), [google.provider, ordinary.provider]);
  const baseline = (await settings()).value.providers.deepseek;
  stage = 'unsupported-google-oauth';
  const key = credentialKey(ns, google.provider);
  let interactions = 0;
  const refuseInteraction = () => { interactions++; throw new Error('Unexpected external interaction'); };
  await assert.rejects(ctx.authorization.begin({key, method:'oauth', interaction:{prompt:refuseInteraction, notify:refuseInteraction}}),
    error => { report.authorization = {method:'oauth', error:error.code, interactions}; return error.code === 'UNKNOWN_METHOD'; });
  assert.equal(interactions, 0); assert.equal(await ctx.credentials.readRecord(key), undefined);
  assert.deepEqual(await cut('oauth-refused'), before);
  const rejectReference = async (route, ref) => {
    assert.equal((await describe(ref)).configured, false);
    assert.equal((await settings()).value.providers[route.provider].apiKeyEnv, ref);
    assert.deepEqual(await ctx.llm.listModels(route.provider), []);
    const result = await select(id, route);
    assert.equal(result.ok, false); assert.equal(result.error.code, 'session/model-unavailable');
    assert.deepEqual(result.error.details, route);
    assert.deepEqual(await cut(route.provider + '-missing-reference'), before);
    return {provider:route.provider, ref, code:result.error.code, selected:false};
  };
  stage = 'missing-reference';
  const missing = 'F061_MISSING_KEY';
  await change(google, missing);
  assert.equal((await describe('GEMINI_API_KEY')).source, 'env');
  report.refusals = [await rejectReference(google, missing), await rejectReference(vertex, cloudRef)];

  // Deliberately separate a catalog-only selection from a verified sign-in.
  // Never prompt Vertex or access cloud metadata, even if selection succeeds.
  stage = 'vertex-without-reference';
  const probe = await create(); assert.notEqual(probe, id);
  await change(vertex, undefined);
  assert.equal(await ctx.credentials.readRecord(credentialKey(ns, vertex.provider)), undefined);
  const advertised = (await ctx.llm.listModels(vertex.provider)).map(m => m.id);
  const prior = await cut('vertex-before', probe);
  assert.deepEqual(prior.active, ordinary);
  const response = await select(probe, vertex);
  const control = report.unreferencedVertex = {advertised, outcome:response.ok ? 'accepted' : 'refused',
    code:response.error?.code ?? null, promptSent:false};
  if (response.ok) {
    assert.deepEqual(response.value.selected, vertex); assert.deepEqual(await current(probe), vertex);
    assert.ok(advertised.includes(vertex.model));
    await waitDefault(vertex);
  } else {
    assert.equal(response.error.code, 'session/model-unavailable'); assert.deepEqual(await current(probe), prior.active);
  }
  const after = await cut('vertex-after', probe);
  assert.equal(after.requests, 1); assert.equal(after.headers, 0); assert.equal(after.turns, 0);
  assert.equal(after.selection.length, prior.selection.length + Number(response.ok));
  stage = 'ordinary-followup';
  // No repair, reselection, or credential write after any of the refusals.
  assert.deepEqual(await current(id), ordinary);
  assert.deepEqual((await settings()).value.providers.deepseek, baseline);
  report.followup = await turn(ordinary);
  const last = await cut('ordinary-completed');
  assert.deepEqual(last.active, ordinary); assert.deepEqual(last.selection, before.selection);
  assert.equal(last.turns, 2); assert.equal(last.requests, 2);
  control.defaultAfterFollowup = last.default;
  report.defaultProbe = {sessionId:await create()};
  report.defaultProbe.selected = await current(report.defaultProbe.sessionId);
  assert.deepEqual(report.defaultProbe.selected, last.default);
  assert.deepEqual((await settings()).value.providers.deepseek, baseline);
  assert.equal((await describe(ordinaryRef)).source, 'file');
  report.ordinaryProfileSha256 = hash(JSON.stringify(baseline));
}

try {
  await run();
} catch (error) { fail(error); }
finally {
  stage = 'shutdown';
  try {
    if (host) { await host.shutdown.shutdown(0); report.disposed = true; }
    report.blocked = fence?.network.blocked;
    assert.equal(report.blocked, 0); assert.equal(report.rejectedRequests, 0);
    assert.deepEqual(report.wire.map(r => [r.provider, r.status]), [['google',200],['deepseek',200]]);
  } catch (error) { fail(error); }
  fence?.restore();
  for (const server of servers) {
    const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed;
  }
}
if (report.failure) process.exitCode = 1;
else report.status = 'OBSERVED';
const result = JSON.stringify(report, null, 2) + '\n';
assert.ok(noKey(result));
await writeFile(out + 'observations.json', result, {flag:'wx', mode:0o600});
