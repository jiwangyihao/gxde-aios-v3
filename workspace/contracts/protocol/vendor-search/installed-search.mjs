// Installed-only observer. Native DSH owns registration, settings, tool execution and presentation.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readFile, readlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { cases as exaCases } from './exa/cases.mjs';
import { checkStageResult } from './stage-result.mjs';

const stage = process.argv[2], cold = stage === 'F095-cold';
assert.ok(['F093', 'F094', 'F095', 'F095-cold'].includes(stage));
assert.equal(process.version, 'v24.12.0');
assert.equal(process.cwd(), process.env.HOME);
assert.equal(process.getuid(), 1000);
const namespaces = {};
for (const name of ['net', 'mnt', 'pid']) {
  const outer = process.env['SEARCH_OUTER_' + name.toUpperCase()];
  const current = await readlink('/proc/self/ns/' + name);
  assert.ok(outer && outer !== current, `Independent ${name} namespace required`);
  namespaces[name] = { outer, current };
}
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
assert.match(await readFile('/proc/self/status', 'utf8'), /^NoNewPrivs:\s+1$/m);
assert.match(await readFile('/proc/self/status', 'utf8'), /^CapEff:\s+0+$/m);
for (const name of ['EXA_API_KEY', 'PERPLEXITY_API_KEY', 'DEEPSEEK_API_KEY', 'DSH_WEB_SEARCH_PROVIDER', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY']) assert.ok(process.env[name] === undefined, `${name} must be unset`);

const pplFixtures = await readFile(new URL('./perplexity/fixtures.json', import.meta.url), 'utf8');
let pplCases;
const keys = { exa: randomUUID(), perplexity: randomUUID() };
const privateValues = Object.values(keys);
if (stage !== 'F094') process.env.EXA_API_KEY = keys.exa;
if (stage === 'F094' || stage === 'F095') process.env.PERPLEXITY_API_KEY = keys.perplexity;
const result = { stage, namespaces, interfaces: ['lo'], settings: [], calls: [], http: [], unexpected: [], modelStreams: 0 };
const listeners = [];
let host, agent, rpc, active;
let checking = 'startup';
const providers = ['exa', 'perplexity'];
const counts = () => Object.fromEntries([...providers, 'other'].map(id => [id, result.http.filter(v => v.provider === id).length]));

async function listen(provider) {
  const server = createServer(async (req, res) => {
    const hit = { provider, callId: active?.id ?? null };
    result.http.push(hit);
    try {
      assert.ok(active && provider === active.provider, 'Request sent to an unselected receiver or outside a call');
      const chunks = []; for await (const chunk of req) chunks.push(chunk);
      const body = JSON.parse(Buffer.concat(chunks));
      const auth = req.headers.authorization === 'Bearer ' + keys[provider];
      hit.credentialMatched = auth;
      assert.ok(auth, 'Wrong source credential'); assert.equal(req.method, 'POST');
      let status, headers, wire;
      if (provider === 'exa') {
        assert.equal(req.url, '/search');
        assert.deepEqual(body, {query: active.query, type: 'auto', contents: {highlights: {highlightsPerUrl: 2}}, numResults: 8});
        const row = exaCases.find(item => item.query === active.query);
        ({status, headers} = row.response);
        wire = typeof row.response.body === 'string' ? row.response.body : JSON.stringify(row.response.body);
      } else {
        assert.equal(provider, 'perplexity'); assert.equal(req.url, '/chat/completions');
        assert.deepEqual(body, {model: 'sonar', max_tokens: 128, messages: [{role: 'user', content: active.query}], search_recency_filter: 'week'});
        const row = pplCases.find(item => item.id === active.query);
        status = row.httpStatus ?? 200; headers = {'content-type': 'application/json', ...row.headers};
        wire = row.rawResponse ?? JSON.stringify(row.response);
      }
      Object.assign(hit, {method: req.method, path: req.url, body, status}); // Only after checking the complete owned request shape.
      res.writeHead(status, headers); res.end(wire);
    } catch {
      result.unexpected.push({provider, callId: hit.callId}); res.writeHead(500); res.end('Unexpected owned request');
    }
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  listeners.push(server); return 'http://127.0.0.1:' + server.address().port;
}

async function describe() {
  const d = await rpc('settings/describe', {}); assert.equal(d.writable, true);
  const web = d.namespaces.find(n => n.ns === 'web'); assert.ok(web);
  assert.equal(web.value.searchProvider, host.ctx.web.config.searchProvider.get()); return web;
}
async function select(provider, staleRevision) {
  checking = 'settings: ' + provider;
  const before = await describe();
  const frame = await rpc('settings/update', {ns: 'web', patch: {searchProvider: provider}, expectedRevision: staleRevision ?? before.revision}, true);
  const after = await describe();
  result.settings.push({ requested: provider, expectedRevision: staleRevision ?? before.revision, ok: frame.ok,
    previous: before.value.searchProvider, effective: after.value.searchProvider, revision: after.revision,
    user: after.user?.searchProvider, error: frame.error?.code });
  if (staleRevision !== undefined) {
    assert.equal(frame.ok, false); assert.equal(after.revision, before.revision); assert.deepEqual(after.value, before.value);
  } else {
    assert.equal(frame.ok, true, JSON.stringify(frame.error)); assert.equal(after.value.searchProvider, provider);
    assert.equal(after.user.searchProvider, provider); assert.ok(after.revision > before.revision); return before.revision;
  }
}

async function call(provider, query, expected, shouldSend = true) {
  checking = query;
  assert.equal((await describe()).value.searchProvider, provider);
  const id = randomUUID(), args = { queries: [query] }, signal = AbortSignal.timeout(6500);
  const set = await agent.ctx.tools.resolve({agent, modelSelection: {provider:'fixture', model:'never-called'}, signal});
  const before = counts();
  active = { id, provider, query, events: [] };
  try {
    const tool = agent.ctx.tools.get('web_search', agent, set); assert.ok(tool);
    const batch = await host.ctx.agents.withInitiator(agent, () => agent.ctx.tools.execute({agent, signal, toolSet: set,
      calls: [{type:'tool-call', id, name:'web_search', arguments:JSON.stringify(args)}]}));
    assert.equal(batch.results.length, 1); assert.equal(batch.results[0].callId, id);
    const raw = batch.results[0].result;
    const fields = obj => ({isError: obj.isError, content: obj.content, value: obj.value, meta: obj.meta, error: obj.error});
    assert.equal(active.events.length, 1); assert.deepEqual(fields(active.events[0]), fields(raw));
    const view = tool.presentResult?.(args, raw);
    const after = counts();
    for (const name of Object.keys(before)) assert.equal(after[name] - before[name], Number(shouldSend && name === provider));
    if (expected.error) {
      assert.equal(raw.isError, true); assert.equal(raw.error.info.code, expected.error.code);
      assert.equal(raw.value, undefined); assert.equal(view, undefined);
      if (expected.error.message) assert.equal(raw.error.message, expected.error.message);
      if (expected.error.messagePrefix) assert.ok(raw.error.message.startsWith(expected.error.messagePrefix));
    } else {
      assert.equal(raw.isError, false); assert.deepEqual(raw.value, expected.result);
      assert.deepEqual(raw.meta.sources, expected.result.sources); assert.deepEqual(view.sources, raw.meta.sources);
      assert.equal(view.card, 'web'); assert.equal(view.answer, expected.result.content); assert.equal(raw.meta.answer, view.answer);
      const text = raw.content.map(block => block.text).join('\n');
      for (const source of expected.result.sources) assert.ok(text.includes(source.url));
      if (expected.result.content) assert.ok(text.includes(expected.result.content));
      if (!expected.result.content && !expected.result.sources.length) assert.ok(text.includes('No results found.'));
    }
    // Record only validated fields. Never serialize a raw error, request header, or unverified provider output.
    const returned = raw.isError ? {isError:true, error:{code:raw.error.info.code,
      ...(expected.error.message !== undefined ? {message:raw.error.message} : {})}} : {isError:false, value:raw.value};
    result.calls.push({id, provider, query, before, after, returned, toolResultEvents: active.events.length,
      presentation: raw.isError ? null : {card:view.card, answer:view.answer, sources:view.sources}});
  } finally { active = undefined; set.dispose(); }
}
const exa = row => call('exa', row.query, row.expected);
const ppl = row => call('perplexity', row.id, row.expectedError ? {error: row.expectedError} : {result: row.expected});
const unavailable = id => call(id, 'not-authorized', {error:{code:'WEB_PROVIDER_CONFIGURED_UNAVAILABLE'}}, false);
try {
  const origins = {};
  for (const id of [...providers, 'other']) origins[id] = await listen(id);
  pplCases = JSON.parse(pplFixtures.replaceAll('$CITATION_ORIGIN', origins.other)).cases;
  for (const row of pplCases) {
    if (!row.addRuntimeUserinfo) continue;
    // This invalid metadata URL is generated in memory; it must not become a card source or reach the receiver.
    const invalid = new URL(row.response.citations[0]);
    invalid.username = randomUUID();
    invalid.password = randomUUID();
    privateValues.push(invalid.username, invalid.password);
    row.response.search_results.push({url:invalid.href, snippet:'Never borrow'});
  }
  if (stage === 'F094') {
    result.citationSentinel = origins.other;
    const entry = '/work/addon/perplexity/package/lib/index.js';
    const {distributionPatch} = JSON.parse(await readFile(new URL('./perplexity/release.json', import.meta.url)));
    result.perplexityEntrySha256 = createHash('sha256').update(await readFile(entry)).digest('hex');
    assert.equal(result.perplexityEntrySha256, distributionPatch.installedEntrySha256);
    const [registration] = JSON.parse(await readFile('/work/addon/perplexity.patch.json'));
    assert.equal(registration.insert[0].name, entry);
  }
  const overlay = join(process.env.TMPDIR, `${stage}.patch.json`);
  const disable = ['session-title-llm','session-telemetry-otel','desktop-product-telemetry','product-analytics',
    'workspace-changes','tool-working-directory','directory-picker','open-in-app','ui-sidebar-browser','preset-minimal','preset-ptc','preset-cordis'];
  const patches = [...disable.map(id => ({id, disabled:true})),
    {id:'ds-harness-remote',config:{enabled:false}}, {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
    {id:'session-controller',config:{nativeOpen:false}},
    ...(stage === 'F094' ? [] : [{id:'web-search-exa',config:{baseURL:origins.exa,highlightsPerResult:2}}]),
    ...(stage === 'F093' ? [] : [{id:'web-search-perplexity',config:{baseURL:origins.perplexity,maxTokens:128,searchRecency:'week'}}]),
    {id:'web-search-deepseek',config:{baseURL:origins.other}}, {id:'web-deepseek-api',config:{baseURL:origins.other}}];
  await writeFile(overlay, JSON.stringify(patches), {mode:0o600,flag:'wx'});
  const {startHost} = await import('/opt/host/scripts/start-host.mjs');
  result.overlay = stage === 'F093' ? 'exa' : stage === 'F094' ? 'perplexity' : 'both';
  host = await startHost({patchFiles:[`/work/addon/${result.overlay}.patch.json`, overlay], args:['--port','0']});
  const {ctx} = host; assert.ok(ctx.gxdeWorkspace && ctx.settings.writable);
  ctx.on('llm/stream', async function* (opts, next) { result.modelStreams++; yield* next(); }, {global:true, prepend:true});
  const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  const login = await fetch(url, {redirect:'manual'});
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  assert.ok(cookie); await login.body?.cancel();
  privateValues.push(cookie.slice(cookie.indexOf('=') + 1), ...url.searchParams.values());
  const request = (method, args, rpcId, ownerCookie) => fetch(new URL('/api/' + method, url.origin), {
    method:'POST', redirect:'error', signal:AbortSignal.timeout(6000), headers:{cookie:ownerCookie, 'content-type':'application/json'},
    body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}})});
  rpc = async (method, args, frameOnly = false) => {
    const rpcId = randomUUID();
    const res = await request(method, args, rpcId, cookie);
    assert.equal(res.status, 200); const reply = await res.json(); assert.equal(reply.rpcId, rpcId);
    if (frameOnly) return reply.result;
    assert.ok(reply.result.ok, 'Native owner RPC refused the request'); return reply.result.value;
  };
  const view = await describe(); result.initial = {effective:view.value.searchProvider, user:view.user?.searchProvider, revision:view.revision};
  assert.equal(result.initial.effective, cold ? 'perplexity' : 'deepseek-official');
  result.inventory = Object.fromEntries([...ctx.web.searchProviders.values()].map(p => [p.id,p.available()]));
  assert.equal(result.inventory.exa, stage === 'F094' ? undefined : true);
  assert.equal(result.inventory.perplexity, stage === 'F093' ? undefined : !cold);
  const opened = await rpc('workspace/create',{request:{path:join(process.env.HOME,'workspace')}});
  const {sessionId} = await rpc('session/create',{request:{workspaceId:opened.workspace.workspaceId, agentPreset:'standard'}});
  agent = (await ctx.sessionController.resolveAgent(sessionId)).agent;
  ctx.on('tools/result', (execution, event) => { if (execution.agent === agent && execution.callId === active?.id) active.events.push(event); });
  assert.equal(result.http.length, 0, 'Discovery and registration must not issue search requests');
  if (stage === 'F093') {
    await select('exa'); for (const row of exaCases) await exa(row);
  } else if (stage === 'F094') {
    await select('perplexity'); for (const row of pplCases) await ppl(row);
    checking = 'aborted Perplexity request';
    const prior = counts();
    await assert.rejects(ctx.agents.withInitiator(agent, () => ctx.web.search({query:'aborted-before-send'}, AbortSignal.abort())), {code:'WEB_ABORTED'});
    assert.deepEqual(counts(), prior); result.preAborted = {code:'WEB_ABORTED', httpRequests:0};
  } else if (!cold) {
    checking = 'unauthenticated settings write';
    const invalidSession = randomUUID(); privateValues.push(invalidSession);
    const denied = await request('settings/update', {ns:'web', patch:{searchProvider:'perplexity'}, expectedRevision:view.revision},
      randomUUID(), cookie.slice(0, cookie.indexOf('=') + 1) + invalidSession);
    await denied.body?.cancel(); assert.equal(denied.status, 401);
    const still = await describe(); assert.deepEqual(still.value, view.value); assert.equal(still.revision, view.revision);
    result.unauthenticatedWrite = {httpStatus:denied.status, revisionUnchanged:true};
    const previous = await select('exa'); await select('perplexity', previous);
    await exa(exaCases.find(r => r.query === 'exa-429-json'));
    await exa(exaCases.find(r => r.query === 'exa-empty'));
    await select('perplexity'); await ppl(pplCases[0]);
    await ppl(pplCases.find(r => r.id === 'http-401'));
  } else {
    assert.equal(result.initial.user, 'perplexity'); await unavailable('perplexity');
    await select('exa');
    await exa(exaCases.find(r => r.query === 'exa-429-json'));
    await exa(exaCases[0]);
  }
  result.checksComplete = true;
} catch {
  result.failure = {check:checking};
} finally {
  // DSH uses this code for both a normal dispose and a forced process.exit(). Until the
  // receivers are drained and a complete report is written, a forced exit must be a failure.
  const previousExit = Number(process.exitCode) || 0;
  const pendingExit = previousExit || 1;
  process.exitCode = pendingExit;
  result.hostStopped = false;
  try {
    if (host) {
      await host.shutdown.shutdown(pendingExit);
      result.hostStopped = true;
    }
  } catch {
    result.failure ??= {check:'host shutdown'};
  }
  const drained = await Promise.allSettled(listeners.map(s => new Promise((resolve, reject) =>
    s.close(err => err ? reject(err) : resolve()))));
  result.receiversClosed = listeners.length === 3 && drained.every(s => s.status === 'fulfilled') && listeners.every(s => !s.listening);
  result.afterShutdown = counts();
  if (previousExit) result.failure ??= {check:'process status before shutdown'};
  if (!result.failure) {
    try { checkStageResult(stage, result, pplCases); }
    catch { result.failure = {check:'stage completeness'}; }
  }
  const output = JSON.stringify(result,null,2) + '\n';
  if (privateValues.some(value => value && output.includes(value))) throw new Error('Unsafe verification output; not written');
  await writeFile('/out/' + stage + '.json', output, {mode:0o600,flag:'wx'});
  process.exitCode = result.failure ? pendingExit : 0;
}
if (result.failure) console.error(result.failure);
else console.log(stage, 'calls:', result.calls.length, 'fully drained traffic:', result.afterShutdown);
