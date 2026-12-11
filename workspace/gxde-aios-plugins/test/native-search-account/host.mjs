// Run only as the IPC child of run.mjs after replay.py has admitted the private namespace.
// The installed Host owns inference, tool execution, credentials, settings and persistence.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { readFile, readlink, readdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const MODEL = 'owned-shared-model', SEARCH_MODEL = 'owned-search-model';
const ACCOUNTS = ['alpha', 'beta'];
const REFS = {alpha:'F092_ALPHA_KEY', beta:'F092_BETA_KEY', messages:'F092_MESSAGES_KEY', api:'F092_API_KEY'};
const MARKERS = ['searchPrompt', 'query', 'callId', 'toolReply', 'hotPrompt', 'hotReply', 'coldPrompt', 'coldReply'];
const DISABLED = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-fetch-http',
  'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'ds-harness-remote',
  'gxde-plugin-remote-companion'];
const hash = value => createHash('sha256').update(value).digest('hex');
const canonical = value => JSON.stringify(value, (_key, item) => item && typeof item === 'object' && !Array.isArray(item)
  ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item);
const digest = value => hash(canonical(value));
const textOf = content => content.filter(block => block.type === 'text').map(block => block.text).join('\n');
const flatten = rows => rows.flatMap(row => [row, ...(row.group && Array.isArray(row.config) ? flatten(row.config) : [])]);
let stage = 'boundary', host, ctx, rpc, setup, sessionId, route, homePatch, boot, report, failure, baselineAccounts;
const emitted = [], toolResults = [], snapshots = {}, submitted = new Map(), releases = [];

function receive() {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => finish(new Error('ipc-timeout')), 12000);
    timer.unref();
    const message = value => finish(null, value);
    const disconnected = () => finish(new Error('ipc-disconnected'));
    function finish(error, value) {
      clearTimeout(timer); process.off('message', message); process.off('disconnect', disconnected);
      if (error) reject(error); else resolve(value);
    }
    process.once('message', message); process.once('disconnect', disconnected);
  });
}
const send = value => new Promise((resolve, reject) => process.send(value, error => error ? reject(error) : resolve()));

async function gate() {
  assert.equal(process.env.F092_BOUNDARY, '/mnt/run/f092-boundary.json');
  assert.equal(process.version, 'v24.12.0'); assert.equal(process.platform, 'linux');
  assert.equal(process.execPath, '/mnt/host/node_modules/node/bin/node');
  assert.match(fileURLToPath(import.meta.url), /^\/mnt\/cases\/(?:[A-Za-z0-9_-]+\/)*host\.mjs$/);
  assert.equal(typeof process.send, 'function');
  const proof = JSON.parse(await readFile(process.env.F092_BOUNDARY, 'utf8'));
  assert.equal(proof.schema, 'f092-isolated-headless-v1'); assert.equal(proof.isolated, true);
  assert.equal(proof.sourceBaseline, '59d08f21001601a06dbe73b4765af09e9245c195');
  assert.equal(proof.runtimeSource, '716ea878cbe3cd181a4208de9a329336c2c5e5f6');
  assert.equal(proof.uid, 1000); assert.equal(process.getuid(), proof.uid); assert.equal(process.geteuid(), proof.uid);
  assert.equal(process.cwd(), proof.privateHome); assert.equal(process.env.HOME, proof.privateHome);
  assert.match(proof.privateHome, /^\/tmp\/f092-home-[A-Za-z0-9_-]+$/);
  for (const [key, directory] of Object.entries({DSH_HOME:'dsh', DSH_AGENTS_HOME:'agents', XDG_RUNTIME_DIR:'runtime',
    XDG_CACHE_HOME:'cache', XDG_CONFIG_HOME:'config', XDG_DATA_HOME:'data', XDG_STATE_HOME:'state', TMPDIR:'tmp'})) {
    assert.equal(process.env[key], join(proof.privateHome, directory));
  }
  assert.deepEqual(proof.interfaces, ['lo']); assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  for (const name of ['net', 'pid', 'mnt']) assert.equal(await readlink('/proc/self/ns/' + name), proof.namespaces[name]);
  assert.equal(proof.inputSha256['host.mjs'], hash(await readFile(fileURLToPath(import.meta.url))));
  assert.equal(process.env.DSH_TELEMETRY_DISABLED, '1'); assert.equal(process.env.OTEL_SDK_DISABLED, 'true');
  for (const key of Object.keys(process.env)) assert.ok(!/(?:_proxy|_api_key|_access_token)$/i.test(key));
  for (const key of ['NODE_OPTIONS', 'LD_PRELOAD', 'DISPLAY', 'WAYLAND_DISPLAY', 'DSH_WEB_SEARCH_PROVIDER']) assert.ok(!process.env[key]);
  process.umask(0o077);
  return proof;
}

function validateSetup(proof) {
  assert.ok(['hot', 'cold'].includes(setup.phase)); assert.ok(ACCOUNTS.includes(setup.selected));
  assert.equal(setup.selected, proof.selected);
  assert.deepEqual(Object.keys(setup).sort(), (setup.phase === 'hot'
    ? ['phase', 'selected', 'origins', 'markers', 'keys'] : ['phase', 'selected', 'origins', 'markers', 'sessionId']).sort());
  assert.deepEqual(Object.keys(setup.origins).sort(), Object.keys(REFS).sort());
  for (const origin of Object.values(setup.origins)) {
    const url = new URL(origin);
    assert.equal(url.origin, origin); assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.1');
    assert.ok(url.port); assert.equal(url.username, ''); assert.equal(url.password, '');
  }
  assert.equal(new Set(Object.values(setup.origins)).size, 4);
  assert.deepEqual(Object.keys(setup.markers).sort(), [...MARKERS].sort());
  for (const value of Object.values(setup.markers)) assert.match(value, /^[A-Za-z0-9_-]{8,200}$/);
  assert.equal(new Set(Object.values(setup.markers)).size, MARKERS.length);
  assert.match(setup.markers.callId, /^call_[0-9a-f]{32}$/);
  if (setup.phase === 'hot') {
    assert.deepEqual(Object.keys(setup.keys).sort(), Object.keys(REFS).sort());
    for (const value of Object.values(setup.keys)) assert.ok(typeof value === 'string' && value.length >= 24 && value.length <= 256);
    assert.equal(new Set(Object.values(setup.keys)).size, 4);
  } else assert.match(setup.sessionId, /^[A-Za-z0-9_-]{1,128}$/);
  route = {provider:'f092-' + setup.selected, model:MODEL};
}

function configuration() {
  return {
    providers:Object.fromEntries(ACCOUNTS.map(account => ['f092-' + account, {
      api:'openai-completions', baseURL:setup.origins[account] + '/v1', apiKeyEnv:REFS[account],
      timeoutMs:8000, streamIdleTimeoutMs:8000, retryPolicy:{mode:'normal', maxRetries:0},
      models:[{id:MODEL, input:['text'], contextWindow:262144, maxTokens:128}],
    }])),
    messages:{apiKeyEnv:REFS.messages, baseURL:setup.origins.messages + '/anthropic/v1', model:SEARCH_MODEL,
      apiVersion:'2023-06-01', maxUses:1, maxTokens:64},
    api:{apiKeyEnv:REFS.api, baseURL:setup.origins.api + '/v1/tools', count:2, sendOriginalQuestion:false},
  };
}

async function authenticate() {
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.equal(url.hostname, '127.0.0.1'); assert.equal(url.protocol, 'http:');
  const login = await fetch(url, {redirect:'manual', signal:AbortSignal.timeout(6000)});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie); await login.body?.cancel();
  return async (method, args = {}) => {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, url.origin), {method:'POST', redirect:'error',
      signal:AbortSignal.timeout(12000), headers:{cookie, 'content-type':'application/json'},
      body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response'); assert.equal(frame.rpcId, rpcId); assert.equal(frame.result.ok, true);
    return frame.result.value;
  };
}

async function accountReceipt() {
  // Read persisted native layers, not an expected-value file or a settings RPC echo.
  const profile = boot.loadProfileDirectory('dsh', ctx.profileContext.dir, ctx.profileContext.installAnchor);
  const home = boot.loadOptionalPatches('dsh', homePatch) ?? [];
  const noLiteralCredentials = value => {
    if (value === null || typeof value !== 'object') return;
    for (const [key, item] of Object.entries(value)) {
      assert.ok(!/^(?:apiKey|headers|authorization|cookie|password|secret|token|accessToken|refreshToken)$/i.test(key));
      noLiteralCredentials(item);
    }
  };
  for (const patch of [...profile.patches, ...home]) {
    if (['llm-pi-ai', 'web-search-deepseek', 'web-deepseek-api'].includes(patch.id)) noLiteralCredentials(patch.config);
  }
  const persisted = flatten(boot.composeEntries([...profile.layers.map(layer => layer.patches), profile.patches, home]));
  const effective = flatten(boot.composeEntries([boot.readProfilePatches('dsh', ctx.profileContext)]));
  const live = ctx.configEditor.entries();
  const row = (rows, id) => {
    const found = rows.filter(entry => entry.id === id);
    assert.equal(found.length, 1); return found[0];
  };
  const config = id => {
    const stored = row(persisted, id), composed = row(effective, id);
    const active = live.filter(entry => entry.options.id === id);
    assert.equal(active.length, 1); assert.equal(active[0].fiber.state, 2);
    assert.notEqual(stored.disabled, true); assert.notEqual(composed.disabled, true);
    assert.deepEqual(composed.config, stored.config); assert.deepEqual(active[0].options.config, stored.config);
    return stored.config;
  };
  const expected = configuration();
  const models = config('llm-pi-ai'), messages = config('web-search-deepseek'), api = config('web-deepseek-api');
  assert.deepEqual(models, {providers:expected.providers}); assert.deepEqual(messages, expected.messages); assert.deepEqual(api, expected.api);
  const providerOrder = Object.keys(models.providers);
  assert.deepEqual(providerOrder, ['f092-alpha', 'f092-beta']);
  const defaultModel = config('agent-default-model'), web = config('web');
  assert.deepEqual(defaultModel, route); assert.deepEqual(ctx.agentDefaultModel.currentSelection(), defaultModel);
  assert.equal(web.searchProvider, 'deepseek-official'); assert.equal(ctx.web.config.searchProvider.get(), web.searchProvider);
  assert.equal(ctx.web.config.fetchProvider.get(), web.fetchProvider);
  // A native editor may reformat or extend the profile; semantic account bindings must not change.
  for (const path of [homePatch, ctx.profileContext.patchPath]) {
    const raw = await readFile(path, 'utf8');
    for (const key of Object.values(setup.keys ?? {})) assert.ok(!raw.includes(key));
  }
  const receipt = {providerOrder, providers:models.providers, searchService:messages, api, defaultModel,
    web:{searchProvider:web.searchProvider, fetchProvider:web.fetchProvider}};
  const sha256 = digest(receipt);
  if (baselineAccounts !== undefined) assert.equal(sha256, baselineAccounts);
  baselineAccounts = sha256;
  return {sha256, configuration:receipt};
}

async function availability() {
  const registered = await rpc('llm/listProviders');
  const accounts = [];
  for (const account of ACCOUNTS) {
    const provider = 'f092-' + account;
    assert.equal(registered.filter(item => item.id === provider).length, 1);
    // Stock pi-ai listModels reads this explicit catalog and credentials, never /models discovery.
    const models = await ctx.llm.listModels(provider), credential = await ctx.credentials.describe(REFS[account]);
    assert.equal(credential.configured, true);
    assert.deepEqual(models.map(model => ({provider:model.provider, model:model.id})), [{provider, model:MODEL}]);
    accounts.push({provider, model:models[0].id, credentialRef:REFS[account], configured:credential.configured});
  }
  const search = [];
  for (const [id, ref] of [['deepseek-official', REFS.messages], ['deepseek-search-api', REFS.api]]) {
    const provider = ctx.web.searchProviders.get(id);
    assert.ok(provider); const available = provider.available(), ready = await provider.ready(route.provider);
    const credential = await ctx.credentials.describe(ref);
    assert.equal(available, true); assert.equal(ready, true); assert.equal(credential.configured, true);
    search.push({id, credentialRef:ref, available, ready, configured:credential.configured});
  }
  return {accounts, search};
}

function errorReceipt(content, info, isError) {
  const text = textOf(content);
  assert.equal(isError, true); assert.equal(info?.name, 'WebError'); assert.equal(info?.code, 'WEB_PROVIDER_ERROR');
  assert.ok(text.includes('DeepSeek API error (HTTP 429)'));
  assert.ok(text.includes('F092_SYNTHETIC_MESSAGES_RATE_LIMIT'));
  assert.ok(text.includes(setup.origins.messages + '/anthropic/v1/messages'));
  assert.ok(!text.includes('No results found.'));
  return {name:info.name, code:info.code, isError, contentSha256:hash(text), http429InContent:true, emptySuccess:false};
}

function checkRoutes(events) {
  for (const event of events) {
    const selection = event.type === 'model/selection' ? event.data
      : event.type === 'request/header' ? event.data.header.config
      : event.type === 'request/context' ? event.data : null;
    if (selection) {
      assert.equal(selection.provider, route.provider); assert.equal(selection.model, route.model);
    }
    if (event.type === 'assistant/message') {
      assert.equal(event.data.message.source.provider, route.provider); assert.equal(event.data.message.source.model, route.model);
    }
  }
}

function audit(events, completed) {
  const {markers} = setup;
  events.forEach((event, index) => assert.equal(event.seq, index));
  checkRoutes(events);
  assert.ok(!events.some(event => ['assistant/attempt', 'llm/retry'].includes(event.type)));
  const selections = events.filter(event => event.type === 'model/selection');
  assert.equal(selections.length, 1); assert.deepEqual(selections[0].data, route);
  const starts = events.filter(event => event.type === 'turn/start'), ends = events.filter(event => event.type === 'turn/end');
  assert.equal(starts.length, completed); assert.equal(ends.length, completed);
  const prompts = events.filter(event => event.type === 'user/message' && event.data.source?.rpcId !== undefined);
  assert.equal(prompts.length, completed);
  const calls = events.filter(event => event.type === 'tool/call'), results = events.filter(event => event.type === 'tool/result');
  const searches = events.filter(event => event.type === 'web/deepseek-search-llm-request');
  assert.equal(calls.length, completed ? 1 : 0); assert.equal(results.length, calls.length); assert.equal(searches.length, calls.length);
  const headers = []; let turn = null, step = null;
  for (const event of events) {
    if (event.type === 'turn/start') { turn = event.data.turn; step = null; }
    if (event.type === 'step/start') { assert.equal(event.data.turn, turn); step = event.data.step; }
    if (event.type === 'request/header') {
      assert.ok(event.seq > selections[0].seq && turn !== null && step !== null);
      const config = event.data.header.config;
      assert.ok(event.data.header.tools?.some(tool => tool.name === 'web_search'));
      headers.push({seq:event.seq, turn, step, reason:event.data.reason, provider:config.provider, model:config.model});
    }
    if (event.type === 'turn/end') { turn = null; step = null; }
  }
  assert.equal(headers.length > 0, completed > 0);
  if (completed === 3) assert.ok(headers.some(header => header.turn === starts[2].data.turn && header.reason === 'resume'));
  const expected = [[markers.searchPrompt, markers.toolReply], [markers.hotPrompt, markers.hotReply], [markers.coldPrompt, markers.coldReply]];
  const turns = starts.map((start, index) => {
    const end = ends[index], user = prompts[index];
    assert.equal(end.data.turn, start.data.turn); assert.equal(end.data.reason.kind, 'completed');
    assert.ok(start.seq < user.seq && user.seq < end.seq); assert.equal(user.data.source.kind, 'user');
    assert.equal(textOf(user.data.content), expected[index][0]);
    if (submitted.has(expected[index][0])) assert.equal(user.data.source.rpcId, submitted.get(expected[index][0]));
    const entries = events.filter(event => event.seq > start.seq && event.seq < end.seq);
    const assistants = entries.filter(event => event.type === 'assistant/message');
    const steps = entries.filter(event => event.type === 'step/start'), finished = entries.filter(event => event.type === 'step/end');
    assert.equal(assistants.length, index === 0 ? 2 : 1); assert.equal(steps.length, assistants.length); assert.equal(finished.length, steps.length);
    for (let i = 0; i < assistants.length; i++) {
      const assistant = assistants[i];
      assert.equal(assistant.data.turn, start.data.turn); assert.equal(steps[i].data.turn, start.data.turn);
      assert.equal(finished[i].data.turn, start.data.turn); assert.equal(assistant.data.step, steps[i].data.step);
      assert.equal(finished[i].data.step, assistant.data.step);
      assert.ok(steps[i].seq < assistant.seq && assistant.seq < finished[i].seq);
    }
    assert.equal(textOf(assistants.at(-1).data.message.content), expected[index][1]);
    return {turn:start.data.turn, startSeq:start.seq, endSeq:end.seq, requestId:user.data.source.rpcId,
      promptSha256:hash(textOf(user.data.content)), replySha256:hash(textOf(assistants.at(-1).data.message.content)),
      steps:steps.map(event => event.data.step), assistantSeqs:assistants.map(event => event.seq), reason:end.data.reason.kind};
  });
  let search = null;
  if (completed) {
    const call = calls[0], result = results[0], request = searches[0];
    assert.equal(call.data.name, 'web_search'); assert.equal(call.data.callId, markers.callId);
    assert.deepEqual(JSON.parse(call.data.arguments), {queries:[markers.query]});
    assert.equal(call.data.turn, starts[0].data.turn); assert.equal(call.data.step, 1);
    assert.equal(result.data.turn, call.data.turn); assert.equal(result.data.step, call.data.step);
    assert.equal(result.data.message.toolCallId, call.data.callId);
    assert.ok(call.seq < request.seq && request.seq < result.seq && result.seq < ends[0].seq);
    const toolAssistant = events.find(event => event.type === 'assistant/message' && event.data.turn === call.data.turn && event.data.step === call.data.step);
    const toolCalls = toolAssistant.data.message.content.filter(block => block.type === 'tool-call');
    assert.equal(toolCalls.length, 1); assert.equal(toolCalls[0].id, call.data.callId); assert.equal(toolCalls[0].name, call.data.name);
    assert.deepEqual(JSON.parse(toolCalls[0].arguments), {queries:[markers.query]});
    assert.deepEqual(request.data, {endpoint:setup.origins.messages + '/anthropic/v1/messages', apiVersion:'2023-06-01', body:{
      model:SEARCH_MODEL, max_tokens:64, messages:[{role:'user', content:[{type:'text', text:'Perform a web search for the query: ' + markers.query}]}],
      tools:[{type:'web_search_20250305', name:'web_search', max_uses:1}], thinking:{type:'disabled'},
    }});
    search = {turn:call.data.turn, step:call.data.step, callId:call.data.callId, tool:call.data.name,
      callSeq:call.seq, requestSeq:request.seq, resultSeq:result.seq, querySha256:hash(markers.query),
      request:{endpoint:request.data.endpoint, apiVersion:request.data.apiVersion, model:request.data.body.model,
        maxUses:request.data.body.tools[0].max_uses, bodySha256:digest(request.data.body)},
      error:errorReceipt(result.data.message.content, result.data.error, result.data.message.isError)};
  }
  return {selections:selections.map(event => ({seq:event.seq, provider:event.data.provider, model:event.data.model})), requestHeaders:headers, turns, search};
}

async function durableEvents() {
  const handle = await ctx.sessionPersistence.open(sessionId, 'read');
  try { return (await handle.read()).events; } finally { await handle.close(); }
}

async function snapshot(label, completed) {
  stage = label;
  const session = ctx.sessions.get(sessionId);
  if (session) await ctx.sessions.flush(session);
  const events = await durableEvents();
  const native = audit(events, completed);
  const page = await rpc('session/events', {request:{address:{kind:'session', sessionId}, throughSeq:events.length - 1, maxMessages:128}});
  assert.equal(page.hasMore, false); assert.equal(page.records.every(record => record.type === 'event'), true);
  assert.equal(digest(page.records.map(record => record.event)), digest(events));
  const projection = await rpc('session/projections', {request:{sessionId}});
  assert.equal(projection.kind, 'sequenced'); assert.ok(projection.asOfSeq >= events.length - 1);
  const selection = projection.values.modelSelection;
  assert.deepEqual(selection.next, route); assert.deepEqual(selection.lastUsed, completed ? route : null);
  const state = await rpc('session/state', {request:{sessionId}});
  assert.equal(state.running, false); assert.deepEqual(state.pendingInput, []);
  assert.ok(state.queue === null || state.queue.length === 0);
  if (label === 'cold-read') { assert.equal(ctx.sessions.get(sessionId), undefined); assert.equal(state.active, false); }
  const accounts = await accountReceipt(), ready = await availability();
  checkRoutes(emitted);
  for (const event of emitted) {
    if (event.seq < events.length) assert.equal(digest(event), digest(events[event.seq]));
    else assert.ok(!['model/selection', 'request/header', 'assistant/message', 'tool/call', 'tool/result',
      'web/deepseek-search-llm-request', 'turn/start'].includes(event.type));
  }
  const expectedTools = setup.phase === 'hot' && completed ? 1 : 0;
  assert.equal(toolResults.length, expectedTools);
  if (expectedTools) {
    const {execution, result} = toolResults[0];
    assert.equal(execution.agent.session.id, sessionId); assert.equal(execution.name, 'web_search');
    assert.equal(execution.callId, setup.markers.callId); assert.equal(execution.rootCallId, execution.callId);
    assert.deepEqual(execution.arguments, {queries:[setup.markers.query]}); assert.equal(result.value, undefined);
    assert.deepEqual(errorReceipt(result.content, result.error?.info, result.isError), native.search.error);
  }
  // Shutdown/replay may append housekeeping. The digest covers every full event through the last completed user turn.
  // The audit above still checks ALL events, including any later selection or header, for transient switches.
  const prefix = completed ? events.slice(0, native.turns.at(-1).endSeq + 1) : events;
  return {events:{count:prefix.length, sha256:digest(prefix)}, route:{...selection.next}, accountsSha256:accounts.sha256,
    configuration:accounts.configuration, availability:ready,
    projection:{asOfSeq:projection.asOfSeq, next:selection.next, lastUsed:selection.lastUsed},
    state:{cursor:state.cursor, active:state.active, running:state.running, queued:state.queue?.length ?? null, pendingInput:state.pendingInput.length},
    publicEvents:{count:events.length, sha256:digest(events)}, ...native,
    nativeToolResults:toolResults.length, flushed:session !== undefined};
}

async function checkpoint(label, completed) {
  const cut = await snapshot(label, completed);
  snapshots[label] = cut;
  const continuing = receive();
  continuing.catch(() => {});
  await send({kind:'checkpoint', label, sessionId, snapshot:cut});
  assert.deepEqual(await continuing, {kind:'continue', label});
}

async function prompt(marker) {
  stage = marker === setup.markers.searchPrompt ? 'search-prompt' : setup.phase === 'hot' ? 'hot-prompt' : 'cold-prompt';
  const requestId = randomUUID(); submitted.set(marker, requestId);
  const value = await rpc('session/prompt', {request:{sessionId, requestId, mode:'queue', content:[{type:'text', text:marker}]}});
  assert.equal(value.accepted, true);
  const waited = await rpc('session/wait', {request:{sessionId, timeoutMs:10000, maxMessages:16}});
  assert.equal(waited.reason, 'idle'); assert.equal(waited.state.running, false); assert.deepEqual(waited.state.pendingInput, []);
  assert.equal(waited.output.truncated, false);
}

try {
  // Register before asynchronous gate reads so the one setup message cannot be lost.
  const pendingSetup = receive();
  pendingSetup.catch(() => {});
  const proof = await gate(); setup = await pendingSetup; validateSetup(proof);
  stage = 'profile';
  const require = createRequire('/mnt/host/package.json');
  const profileBoot = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh/profile-boot')).href);
  boot = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-app-boot')).href);
  homePatch = profileBoot.homePatchPath(); assert.equal(homePatch, join(process.env.DSH_HOME, 'cordis.patch.yml'));
  if (setup.phase === 'hot') {
    assert.deepEqual(await readdir(process.env.DSH_HOME), []);
    assert.deepEqual(await readdir(process.env.DSH_AGENTS_HOME), []);
    const config = configuration();
    await writeFile(homePatch, JSON.stringify([
      ...DISABLED.map(id => ({id, disabled:true})),
      {id:'web-runtime', config:{openBrowser:false, printUrl:false, surfaceContext:false}},
      {id:'session-controller', config:{nativeOpen:false}},
      {id:'agent-default-model', config:route},
      {id:'llm-pi-ai', config:{providers:config.providers}},
      {id:'web-search-deepseek', disabled:false, config:config.messages},
      {id:'web-deepseek-api', disabled:false, config:config.api},
    ]), {mode:0o600, flag:'wx'});
  }
  stage = 'boot';
  const {startHost} = await import('/mnt/host/scripts/start-host.mjs');
  host = await startHost({args:['--port', '0']}); ctx = host.ctx;
  assert.equal(ctx.profileContext.name, 'web'); assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'));
  assert.ok(ctx.settings.writable && ctx.configEditor && ctx.sessionPersistence);
  rpc = await authenticate();
  releases.push(ctx.on('session/event', (session, event) => { if (session.id === sessionId) emitted.push(event); }, {global:true}));
  releases.push(ctx.on('tools/result', (execution, result) => {
    if (execution.agent?.session.id === sessionId) toolResults.push({execution, result});
  }, {global:true}));
  let settingsWrite = null;
  if (setup.phase === 'hot') {
    stage = 'credentials';
    for (const name of Object.keys(REFS)) await rpc('credentials/set', {ref:REFS[name], value:setup.keys[name]});
    stage = 'search-settings';
    const described = await rpc('settings/describe'), web = described.namespaces.find(view => view.ns === 'web');
    assert.ok(described.writable && web);
    const updated = await rpc('settings/update', {ns:'web', patch:{searchProvider:'deepseek-official'}, expectedRevision:web.revision});
    assert.equal(updated.value.searchProvider, 'deepseek-official');
    settingsWrite = {ns:'web', beforeRevision:web.revision, afterRevision:updated.revision, searchProvider:updated.value.searchProvider};
    stage = 'session-choice';
    const {workspace} = await rpc('workspace/create', {request:{path:join(process.env.HOME, 'workspace')}});
    ({sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}}));
    const chosen = await rpc('session/selectModel', {request:{sessionId, ...route}});
    assert.deepEqual(chosen.selected, route);
    await checkpoint('before-search', 0);
    await prompt(setup.markers.searchPrompt); await checkpoint('after-search', 1);
    await prompt(setup.markers.hotPrompt); await checkpoint('after-hot-normal', 2);
  } else {
    sessionId = setup.sessionId;
    assert.equal(ctx.sessions.get(sessionId), undefined);
    // No configuration write, key, create/select call or Agent activation precedes this passive cold read.
    await checkpoint('cold-read', 2);
    await prompt(setup.markers.coldPrompt); await checkpoint('after-cold-normal', 3);
  }
  report = {phase:setup.phase, selected:setup.selected, sessionId, snapshots, settingsWrite};
} catch (error) {
  const at = /\/host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  failure = {stage, ...(at ? {at:Number(at)} : {})};
} finally {
  try {
    // Keep passive observers installed throughout real disposal; the runner keeps every receiver alive too.
    if (host) await host.shutdown.shutdown(1); // A forced exit before the final IPC receipt must never be green.
    if (route) checkRoutes(emitted);
    if (report) {
      const finalCut = snapshots[setup.phase === 'hot' ? 'after-hot-normal' : 'after-cold-normal'];
      assert.ok(emitted.every(event => !['model/selection', 'request/header', 'assistant/message', 'tool/call',
        'tool/result', 'web/deepseek-search-llm-request', 'turn/start'].includes(event.type) || event.seq < finalCut.events.count));
      assert.equal(toolResults.length, setup.phase === 'hot' ? 1 : 0);
      report.disposed = true;
    }
    for (const release of releases.reverse()) release();
  } catch (error) {
    const at = /\/host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
    failure ??= {stage:'dispose', ...(at ? {at:Number(at)} : {})};
  }
}
process.exitCode = failure ? 1 : 0;
if (process.connected) {
  try { await send(failure ? {kind:'failed', ...failure} : {kind:'result', data:report}); }
  catch { process.exitCode = 1; }
  process.disconnect();
}
