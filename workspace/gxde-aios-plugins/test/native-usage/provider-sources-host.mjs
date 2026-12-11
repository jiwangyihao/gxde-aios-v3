// F061/F069: real DSH Host, credential service, settings, discovery and session controller.
// Only the HTTP receivers and credentials are synthetic. The legacy A2A USE_CCPA
// handoff is unmigrated; this fixture exercises native account selection only.
import assert from 'node:assert/strict';
import {randomBytes, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {contextHome, startContextHost} from '../context-host.mjs';

const output = process.stdout.write.bind(process.stdout), diagnostic = process.stderr.write.bind(process.stderr);
// Only a successful, explicitly projected report crosses the fixture boundary.
for (const io of [process.stdout, process.stderr]) io.write = (_value, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
const namespace = 'llm-pi-ai', model = 'gemini-2.5-flash';
const ordinary = 'ordinary-local-account', ordinaryModel = 'synthetic-ordinary-model';
const idealab = 'idealab', idealabModel = 'synthetic-configured-idealab';
const references = {provider:'F061_PROVIDER_KEY', gateway:'F061_GATEWAY_KEY', ordinary:'F061_ORDINARY_KEY',
  idealab:'F069_IDEALAB_KEY', absent:'F061_MISSING_KEY', cloud:'GOOGLE_CLOUD_API_KEY'};
const keySources = ['ambientGemini', 'legacyCloud', 'provider', 'gateway', 'cloud', 'cloudRecord', 'ordinary', 'idealab'];
let host, serialized, failure, stage = 'profile';
const receivers = [], calls = [];
let wireFailures = 0, listing = 'nonempty';

async function listen(label, port, keys) {
  const server = createServer(async (request, response) => {
    try {
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      const url = new URL(request.url, 'http://127.0.0.1');
      const key = request.headers['x-goog-api-key'] ?? url.searchParams.get('key') ?? request.headers.authorization?.replace(/^Bearer /, '');
      const source = keySources.find(name => keys[name] === key);
      assert.ok(source);
      const body = [];
      let size = 0;
      for await (const chunk of request) { size += chunk.length; assert.ok(size <= 524288); body.push(chunk); }
      const text = Buffer.concat(body).toString('utf8');
      const observed = JSON.stringify(request.headers) + request.url + text;
      assert.ok(keySources.every(name => name === source || !observed.includes(keys[name])));
      assert.ok(keySources.every(name => !text.includes(keys[name])));
      calls.push({receiver:label, method:request.method, path:url.pathname, source,
        ...(label === idealab && request.method === 'GET' ? {listing} : {})});
      if (request.method === 'GET') {
        assert.equal(label, idealab); assert.equal(url.pathname, '/v1/models'); assert.equal(source, idealab);
        if (listing === 'unavailable') { response.writeHead(503).end('Synthetic unavailable'); return; }
        response.writeHead(200, {'content-type':'application/json'}).end(JSON.stringify({data:
          listing === 'empty' ? [] : [{id:'synthetic-listed-idealab'}]}));
        return;
      }
      assert.equal(request.method, 'POST');
      if (label === 'google' || label === 'vertex') {
        const tenant = {provider:'provider', ambientGemini:'ambient', gateway:'gateway'}[source];
        assert.equal(url.pathname, label === 'vertex' ? `/v1/publishers/google/models/${model}:streamGenerateContent`
          : `/${tenant}/v1beta/models/${model}:streamGenerateContent`);
        assert.ok(label === 'vertex' ? ['cloud','cloudRecord'].includes(source) : tenant);
        assert.ok(JSON.parse(text).contents.length);
        response.writeHead(200, {'content-type':'text/event-stream'});
        response.end(`data: ${JSON.stringify({responseId:`f061-${source}`, modelVersion:model, candidates:[{
          index:0, content:{role:'model', parts:[{text:`reply:${source}`}]}, finishReason:'STOP',
        }]})}\n\n`);
        return;
      }
      assert.equal(url.pathname, '/v1/chat/completions'); assert.equal(source, label === ordinary ? 'ordinary' : label);
      assert.equal(JSON.parse(text).model, label === idealab ? idealabModel : ordinaryModel);
      response.writeHead(200, {'content-type':'text/event-stream'});
      for (const chunk of [
        {id:`f069-${label}`, object:'chat.completion.chunk', choices:[{index:0, delta:{role:'assistant', content:`reply:${label}`}, finish_reason:null}]},
        {id:`f069-${label}`, object:'chat.completion.chunk', choices:[{index:0, delta:{}, finish_reason:'stop'}],
          usage:{prompt_tokens:8, completion_tokens:2, total_tokens:10}},
      ]) response.write(`data: ${JSON.stringify(chunk)}\n\n`);
      response.end('data: [DONE]\n\n');
    } catch {
      wireFailures++;
      if (!response.headersSent) response.writeHead(400);
      response.end();
    }
  });
  server.listen(port ?? 0, '127.0.0.1'); await once(server, 'listening'); receivers.push(server);
  return server.address().port;
}

function summarizeEvents(events) {
  return events.flatMap(({type, seq, data}) => {
    if (type === 'turn/end') return [{type, seq, reason:data.reason.kind, code:data.reason.error?.code ?? null}];
    if (type === 'assistant/attempt') return [{type, seq, usagePresent:data.usage != null}];
    if (type !== 'assistant/message') return [];
    const {provider, model} = data.message.source;
    const usage = data.usage;
    return [{type, seq, provider, model, usage:usage ? {
      inputTokens:usage.inputTokens, outputTokens:usage.outputTokens, totalTokens:usage.totalTokens,
      route:{provider:usage.route?.provider, model:usage.route?.model, origin:usage.route?.origin},
    } : null}];
  });
}
function checkHistory(history, provider, modelId, origin, successful, failed) {
  const messages = history.filter(row => row.type === 'assistant/message');
  assert.equal(messages.length, successful);
  for (const row of messages) {
    assert.equal(row.provider, provider); assert.equal(row.model, modelId);
    assert.deepEqual(row.usage, {inputTokens:8, outputTokens:2, totalTokens:10, route:{provider, model:modelId, origin}});
  }
  const ends = history.filter(row => row.type === 'turn/end');
  assert.deepEqual(ends.map(row => row.reason), [...Array(successful).fill('completed'), ...Array(failed).fill('error')]);
  assert.ok(ends.filter(row => row.reason === 'error').every(row => row.code === 'NO_ADAPTER'));
  assert.ok(history.filter(row => row.type === 'assistant/attempt').every(row => row.usagePresent === false));
}

try {
  const phase = process.argv[2]; assert.ok(['write','reopen'].includes(phase));
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const statePath = join(root.home, 'provider-sources-state.json');
  const saved = phase === 'reopen' ? JSON.parse(await readFile(statePath, 'utf8')) : undefined;
  // The runner gives each invocation a fresh scrubbed HOME; synthetic values
  // only survive in that test-owned state across the two processes.
  const keys = saved?.keys ?? Object.fromEntries(keySources.map(name => [name, randomBytes(24).toString('hex')]));
  assert.equal(new Set(Object.values(keys)).size, keySources.length);
  process.env.GEMINI_API_KEY = keys.ambientGemini;
  process.env.GOOGLE_API_KEY = keys.legacyCloud;
  const ports = {};
  for (const label of ['google','vertex',ordinary,idealab]) ports[label] = await listen(label, saved?.ports[label], keys);
  const origin = label => `http://127.0.0.1:${ports[label]}`;
  const modelConfig = id => ({id, contextWindow:4096, maxTokens:128, input:['text']});
  const retryPolicy = {mode:'normal', maxRetries:0};
  const compatible = (label, id, apiKeyEnv) => ({api:'openai-completions', baseURL:origin(label)+'/v1', apiKeyEnv,
    models:[modelConfig(id)], retryPolicy});
  const google = (tenant, ref) => ({baseURL:origin('google')+`/${tenant}/v1beta`, ...(ref ? {apiKeyEnv:ref} : {}), models:[modelConfig(model)], retryPolicy});
  const vertex = ref => ({baseURL:origin('vertex')+'/v1', ...(ref ? {apiKeyEnv:ref} : {}), models:[modelConfig(model)], retryPolicy});
  if (phase === 'write') {
    const {prepareProfile} = await import('@deepseek-ai/dsh/profile-boot');
    const profile = prepareProfile('web');
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, {id:namespace, config:{providers:{
      [ordinary]:compatible(ordinary, ordinaryModel, references.ordinary), google:google('provider', references.provider),
      'google-vertex':vertex(references.cloud),
    }}}]), {mode:0o600});
  }
  host = await startContextHost({...root, allowedOrigins:Object.keys(ports).map(origin), patches:[
    {id:'agent-default-model', config:{provider:ordinary, model:ordinaryModel}},
  ]});
  const {credentialRef, credentialKey} = await import('@deepseek-ai/dsh-credentials');
  const {ctx, rpc, rpcFrame} = host;
  const report = {phase, credentialSources:{}, streams:{}, refusals:{}, catalog:{}, calls};
  const describe = async () => (await rpc('settings/describe')).namespaces.find(row => row.ns === namespace);
  const settings = async () => (await describe()).value.providers;
  const directory = () => rpc('llm/listConfigurableProviders');
  const listed = provider => ctx.llm.listModels(provider);
  const registered = async provider => (await rpc('llm/listProviders')).some(row => row.id === provider);
  const setProfile = async (provider, value) => {
    const ns = await describe();
    const path = ['providers', provider];
    const operation = value === undefined ? {op:'unset', path} : {op:'set', path, value};
    await rpc('settings/mutate', {ns:namespace, expectedRevision:ns.revision, ops:[operation]});
  };
  const sourceOf = async ref => {
    const resolved = await ctx.credentials.resolve(credentialRef(ref));
    if (!resolved) return null;
    const label = keySources.find(name => keys[name] === resolved.value);
    assert.ok(label); return {source:resolved.source, label};
  };
  const direct = async (provider, id) => {
    let text = '', finish;
    for await (const row of ctx.llm.stream({provider, model:id,
      messages:[{role:'user', content:[{type:'text', text:'Synthetic native request'}]}], maxTokens:32})) {
      if (row.type === 'text-delta') text += row.text;
      if (row.type === 'finish') finish = row.reason;
    }
    return {text, finish};
  };
  const success = async (label, provider, id, receiver, source) => {
    const count = calls.length;
    const result = await direct(provider, id);
    assert.equal(result.text, `reply:${source}`); assert.equal(result.finish?.kind, 'stop');
    assert.equal(calls.length, count+1);
    assert.equal(calls.at(-1).receiver, receiver); assert.equal(calls.at(-1).source, source);
    report.streams[label] = {status:'completed', source};
  };
  const streamRefusal = async (label, provider, id, code) => {
    const count = calls.length;
    const result = await direct(provider, id);
    assert.equal(result.text, ''); assert.equal(result.finish?.kind, 'error'); assert.equal(result.finish.failure.code, code);
    assert.equal(calls.length, count); report.refusals[label] = code;
  };
  const choose = async (sessionId, provider, id) => (await rpcFrame('session/selectModel', {request:{sessionId, provider, model:id}})).result;
  const refusedSelection = async (label, sessionId, provider, id) => {
    const count = calls.length;
    const result = await choose(sessionId, provider, id);
    assert.equal(result.ok, false); assert.equal(result.error.code, 'session/model-unavailable');
    assert.deepEqual(result.error.details, {provider, model:id}); assert.equal(calls.length, count);
    report.refusals[label] = result.error.code;
  };
  const prompt = async (sessionId, text) => {
    const result = await rpc('session/prompt', {request:{sessionId, requestId:randomUUID(), mode:'queue', content:[{type:'text', text}]}});
    assert.equal(result.accepted, true);
    assert.equal((await rpc('session/wait', {request:{sessionId, timeoutMs:6000}})).reason, 'idle');
    await ctx.sessions.flush(ctx.sessions.get(sessionId));
  };
  const history = async sessionId => {
    const page = await rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:128}});
    assert.equal(page.hasMore, false);
    return summarizeEvents(page.records.filter(row => row.type === 'event').map(row => row.event));
  };

  if (phase === 'write') {
    stage = 'credential-sources';
    const ordinaryBaseline = structuredClone((await settings())[ordinary]);
    for (const name of ['provider','gateway','cloud','ordinary','idealab']) await ctx.credentials.set(credentialRef(references[name]), keys[name]);
    for (const [ref, label, layer] of [['GEMINI_API_KEY','ambientGemini','env'], ['GOOGLE_API_KEY','legacyCloud','env'],
      ...['provider','gateway','cloud','ordinary','idealab'].map(name => [references[name],name,'file'])]) {
      const observed = await sourceOf(ref); assert.deepEqual(observed, {label, source:layer}); report.credentialSources[label] = layer;
    }
    const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
    const session = async () => (await rpc('session/create', {request:{workspaceId:workspace.workspaceId, agentPreset:'standard'}})).sessionId;
    const neighbor = await session(); assert.equal((await choose(neighbor, ordinary, ordinaryModel)).ok, true);
    const googleFlow = ctx.authorization.describe(credentialKey(namespace, 'google'));
    assert.ok(googleFlow); assert.ok(!googleFlow.methods.some(row => row.id === 'oauth'));
    const count = calls.length;
    await assert.rejects(() => ctx.authorization.begin({key:credentialKey(namespace, 'google'), method:'oauth', interaction:{
      notify(){assert.fail('Unexpected notice');}, async prompt(){assert.fail('Unexpected prompt');},
    }}), error => error.code === 'UNKNOWN_METHOD');
    assert.equal(calls.length, count); report.refusals.googleOAuth = 'UNKNOWN_METHOD';
    await success('providerAccount', 'google', model, 'google', 'provider');
    await setProfile('google', google('ambient'));
    await success('ambientGemini', 'google', model, 'google', 'ambientGemini');
    await setProfile('google', google('gateway', references.gateway));
    await success('gatewayKey', 'google', model, 'google', 'gateway');
    await setProfile('google', google('missing', references.absent));
    await streamRefusal('gatewayKey', 'google', model, 'MISSING_CREDENTIAL');
    await refusedSelection('gatewaySelection', neighbor, 'google', model);
    await success('vertexKey', 'google-vertex', model, 'vertex', 'cloud');
    await setProfile('google-vertex', vertex());
    const record = credentialKey(namespace, 'google-vertex'), prompts = [];
    const authorized = await ctx.authorization.begin({key:record, method:'api-key', interaction:{
      notify(){assert.fail('Unexpected notice');}, async prompt(question){prompts.push(question.kind); return question.kind === 'select' ? 'api-key' : keys.cloudRecord;},
    }});
    assert.equal(authorized.status, 'authorized'); assert.deepEqual(prompts, ['select','secret']);
    await success('vertexRecord', 'google-vertex', model, 'vertex', 'cloudRecord');

    stage = 'vertex-admission';
    await ctx.credentials.deleteRecord(record); await ctx.credentials.unset(credentialRef(references.cloud));
    assert.equal(await sourceOf(references.cloud), null);
    const keylessSession = await session(); assert.equal((await choose(keylessSession, ordinary, ordinaryModel)).ok, true);
    assert.equal((await settings())['google-vertex'].apiKeyEnv, undefined);
    const before = calls.length;
    const selected = await choose(keylessSession, 'google-vertex', model);
    // A configured native catalog may permit selection before native ADC/key
    // availability is known. A future earlier refusal is also acceptable.
    if (selected.ok) {
      assert.deepEqual(selected.value.selected, {provider:'google-vertex', model});
      await prompt(keylessSession, 'Synthetic unavailable Vertex request');
      const rows = await history(keylessSession);
      assert.equal(rows.filter(row => row.type === 'assistant/message').length, 0);
      assert.equal(rows.at(-1)?.reason, 'error'); assert.ok(rows.at(-1)?.code);
      report.keylessVertex = {selection:'accepted', turnEnd:rows.at(-1).code};
      assert.equal((await choose(keylessSession, ordinary, ordinaryModel)).ok, true);
    } else {
      assert.equal(selected.error.code, 'session/model-unavailable');
      report.keylessVertex = {selection:'refused', code:selected.error.code};
    }
    assert.equal(calls.length, before);
    // Explicitly name the absent credential for this migration candidate.
    await setProfile('google-vertex', vertex(references.cloud));
    await refusedSelection('vertexSelection', neighbor, 'google-vertex', model);
    await streamRefusal('vertexKey', 'google-vertex', model, 'MISSING_CREDENTIAL');
    await setProfile('google', google('provider', references.provider));
    await prompt(neighbor, 'Synthetic ordinary account after refused migration candidates');
    assert.equal(calls.length, before+1); assert.equal(calls.at(-1).receiver, ordinary);

    stage = 'idealab-discovery';
    assert.equal((await directory()).some(row => row.provider === idealab), false);
    const discover = () => rpcFrame('llm/discoverModels', {settingsNs:namespace, request:{provider:idealab}});
    const priorRequests = calls.length;
    const absent = (await discover()).result;
    assert.equal(absent.ok, false); assert.equal(absent.error.code, 'llm/model-discovery-rejected');
    assert.equal(calls.length, priorRequests); report.catalog.builtin = 'absent';
    await setProfile(idealab, compatible(idealab, idealabModel, references.idealab));
    const configured = structuredClone((await settings())[idealab]);
    assert.equal((await directory()).find(row => row.provider === idealab)?.declared, true);
    assert.equal(await registered(idealab), true);
    report.catalog.configured = (await listed(idealab)).map(row => row.id);
    assert.deepEqual(report.catalog.configured, [idealabModel]);
    let result = (await discover()).result;
    assert.equal(result.ok, true); report.catalog.listed = result.value.map(row => row.id);
    assert.deepEqual(report.catalog.listed, ['synthetic-listed-idealab']);
    listing = 'empty'; result = (await discover()).result;
    assert.equal(result.ok, true); assert.deepEqual(result.value, []); report.catalog.empty = [];
    assert.deepEqual((await settings())[idealab], configured);
    const unsupported = await session(); assert.equal((await choose(unsupported, idealab, idealabModel)).ok, true);
    listing = 'nonempty'; await prompt(unsupported, 'Synthetic configured account');
    assert.equal(calls.at(-1).receiver, idealab);
    listing = 'unavailable'; result = (await discover()).result;
    assert.equal(result.ok, false); assert.equal(result.error.code, 'llm/model-discovery-rejected');
    report.catalog.unavailable = result.error.code;
    assert.deepEqual((await listed(idealab)).map(row => row.id), [idealabModel]);
    assert.deepEqual((await settings())[idealab], configured);
    report.catalog.retainedAfterFailedDiscovery = true;

    stage = 'operator-removal';
    // The endpoint failure is passive. Only the following explicit native
    // owner operations disable this account, with a distinct credential ref.
    const removalCount = calls.length;
    await ctx.credentials.unset(credentialRef(references.idealab));
    assert.deepEqual(await listed(idealab), []); await setProfile(idealab, undefined);
    assert.equal(await registered(idealab), false);
    assert.equal((await directory()).some(row => row.provider === idealab), false);
    report.catalog.operatorRemoved = true;
    await refusedSelection('idealabSelection', neighbor, idealab, idealabModel);
    await prompt(unsupported, 'Synthetic removed account');
    await streamRefusal('idealabStream', idealab, idealabModel, 'NO_ADAPTER');
    assert.equal(calls.length, removalCount);
    assert.deepEqual((await settings())[ordinary], ordinaryBaseline);
    assert.deepEqual(await sourceOf(references.ordinary), {source:'file', label:'ordinary'});
    await prompt(neighbor, 'Synthetic neighboring account after removal');
    assert.equal(calls.length, removalCount+1); assert.equal(calls.at(-1).receiver, ordinary);
    report.idealabHistory = await history(unsupported); report.ordinaryHistory = await history(neighbor);
    checkHistory(report.idealabHistory, idealab, idealabModel, origin(idealab), 1, 1);
    checkHistory(report.ordinaryHistory, ordinary, ordinaryModel, origin(ordinary), 2, 0);
    await writeFile(statePath, JSON.stringify({keys, ports, neighbor, unsupported, ordinaryBaseline}), {mode:0o600});
  } else {
    stage = 'cold-selection';
    assert.equal(await registered(idealab), false);
    assert.equal((await directory()).some(row => row.provider === idealab), false);
    assert.equal(await sourceOf(references.idealab), null);
    assert.deepEqual((await settings())[ordinary], saved.ordinaryBaseline);
    assert.deepEqual(await sourceOf(references.ordinary), {source:'file', label:'ordinary'});
    assert.equal(calls.length, 0);
    await refusedSelection('idealabSelection', saved.neighbor, idealab, idealabModel);
    await refusedSelection('vertexSelection', saved.neighbor, 'google-vertex', model);
    await streamRefusal('idealabStream', idealab, idealabModel, 'NO_ADAPTER');
    await streamRefusal('vertexKey', 'google-vertex', model, 'MISSING_CREDENTIAL');
    await prompt(saved.unsupported, 'Synthetic removed account after reopen');
    assert.equal(calls.length, 0);
    await prompt(saved.neighbor, 'Synthetic ordinary account after reopen');
    assert.equal(calls.length, 1); assert.equal(calls[0].receiver, ordinary);
    report.idealabHistory = await history(saved.unsupported); report.ordinaryHistory = await history(saved.neighbor);
    checkHistory(report.idealabHistory, idealab, idealabModel, origin(idealab), 1, 2);
    checkHistory(report.ordinaryHistory, ordinary, ordinaryModel, origin(ordinary), 3, 0);
    await success('providerAccount', 'google', model, 'google', 'provider');
  }
  stage = 'network-boundary';
  assert.equal(wireFailures, 0); assert.equal(host.network.blocked, 0);
  report.blocked = host.network.blocked;
  serialized = JSON.stringify(report);
  assert.ok(keySources.every(name => !serialized.includes(keys[name])));
} catch (error) {
  // Preserve only the fixture stage and source line, never native diagnostics or input values.
  const line = /\/provider-sources-host\.mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  failure = [stage, line && 'line-' + line].filter(Boolean).join('-');
} finally {
  try {
    await host?.close();
    if (host) assert.equal(host.network.blocked, 0);
    assert.equal(wireFailures, 0);
  } catch { failure ??= 'shutdown'; }
  for (const server of receivers) { const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed; }
}
if (failure) {
  diagnostic('GXDE_NATIVE_USAGE_FAILED provider-sources-'+failure+'\n');
  process.exitCode = 1;
} else output('GXDE_PROVIDER_SOURCES '+serialized+'\n');
