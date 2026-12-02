// F095: installed, editable host profile. Observe real credential resolutions and HTTP receipts; no model turns.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { bootSearchHost, closeSearchServer, installSearchFence, isolateSearchHome } from './search-sandbox.mjs';

const {home, workspace} = await isolateSearchHome();
const endpoints = {
  dashscope: 'https://dashscope.aliyuncs.com/compatible-mode/v1/responses', deepseek: 'https://api.deepseek.com/anthropic/v1/messages',
  exa: 'https://api.exa.ai/search', perplexity: 'https://api.perplexity.ai/chat/completions',
};
const ids = Object.keys(endpoints), route = {provider: randomUUID(), model: randomUUID()};
const refs = Object.fromEntries(ids.map(p => [p, 'GXDE_ROUTE_' + p.toUpperCase()]));
const missing = 'GXDE_ROUTE_UNPROVISIONED';
const keys = Object.fromEntries(ids.map(p => [p, randomUUID()]));
const readsByName = new Map([...ids.map(p => [refs[p], p]), [missing, 'unprovisioned']]);
const count = Object.fromEntries(ids.map(p => [p, 0]));
const steps = {}, replies = {};
let current, host, fence, undoResolve, passed = false, linkVisits = 0;
const failed = Promise.withResolvers(); void failed.promise.catch(() => {});
const guard = work => Promise.race([work, failed.promise]);
const trap = createServer((_req, res) => { linkVisits++; res.writeHead(410).end(); failed.reject(new Error('A result URL was opened')); });
const receiver = createServer((req, res) => { void (async () => {
  const p = req.url?.slice(1);
  assert.ok(current && p === current.expected && Object.hasOwn(count, p), 'Wrong search receiver');
  assert.equal(req.method, 'POST'); count[p]++; current.received.push(p);
  assert.ok(req.headers.authorization === (p === 'exa' ? undefined : 'Bearer ' + keys[p]), 'Wrong bearer binding');
  assert.ok(req.headers['x-api-key'] === (p === 'exa' || p === 'deepseek' ? keys[p] : undefined), 'Wrong key binding');
  assert.ok(!req.headers.cookie && !req.headers['x-goog-api-key']);
  const chunks = []; let size = 0;
  for await (const chunk of req) { size += chunk.length; assert.ok(size < 4096); chunks.push(chunk); }
  const body = JSON.parse(Buffer.concat(chunks, size).toString('utf8'));
  const query = p === 'exa' ? body.query : p === 'perplexity' ? body.messages[0].content :
    (p === 'dashscope' ? body.input : body.messages[0].content[0].text).replace(/^Perform a web search for the query: /, '');
  assert.equal(query, current.query);
  if (current.status !== 200) { res.writeHead(current.status).end(); return; }
  res.writeHead(200, { 'content-type': p === 'dashscope' ? 'text/event-stream' : 'application/json' }).end(replies[p]);
})().catch(error => { failed.reject(error); if (!res.headersSent) res.writeHead(500); res.end(); }); });

try {
  receiver.listen(0, '127.0.0.1'); trap.listen(0, '127.0.0.1');
  await Promise.all([once(receiver, 'listening'), once(trap, 'listening')]);
  const origin = 'http://127.0.0.1:' + receiver.address().port, result = 'http://127.0.0.1:' + trap.address().port;
  const fixture = async file => JSON.parse((await readFile(new URL('../fixtures/' + file + '.json', import.meta.url), 'utf8'))
    .replaceAll('https://example.org', result + '/org').replaceAll('https://example.net', result + '/net'));
  const [samples, grounding] = await Promise.all([fixture('providers'), fixture('grounding')]);
  replies.dashscope = 'data: ' + JSON.stringify(samples.dashscope) + '\n\ndata: [DONE]\n\n';
  replies.deepseek = JSON.stringify(grounding.deepseek); replies.perplexity = JSON.stringify(samples.perplexity);
  replies.exa = JSON.stringify({ results: [{ url: result + '/exa', title: 'Local routing evidence' }] });
  fence = installSearchFence(origin, result, url => {
    const p = ids.find(id => endpoints[id] === url);
    return p && p === current?.expected ? origin + '/' + p : undefined;
  }, failed.reject);
  // No priority, pin, fallback list or spending-limit override: these are product defaults.
  const boot = await guard(bootSearchHost(home, workspace, route, { searchConfig: {
    providers: Object.fromEntries(ids.map(id => [id, { apiKeyEnv: refs[id] }])) } }));
  host = boot.host; const { ctx } = host, ns = boot.plugin.name;
  assert.ok(ctx.web instanceof boot.WebRuntime && ctx.gxdeSearchPolicy);
  const policy = ctx.gxdeSearchPolicy;
  const { credentialRef } = await import('@deepseek-ai/dsh-credentials');
  for (const p of ids) await ctx.credentials.set(credentialRef(refs[p]), keys[p]);
  await ctx.credentials.set(credentialRef('GEMINI_API_KEY'), randomUUID()); // deliberately NOT a search binding
  const { LocalCredentialProvider } = await import('@deepseek-ai/dsh-credentials-local');
  const proto = LocalCredentialProvider.prototype, resolve = proto.resolve;
  // Count only reads made during each call; every read still goes through the actual isolated host provider.
  proto.resolve = function(ref) {
    if (current) current.reads.push(readsByName.get(ref) ?? 'unassigned');
    return resolve.call(this, ref);
  };
  undoResolve = () => { proto.resolve = resolve; };
  const { workspace: ws } = await ctx.workspaceController.create({ path: workspace });
  function assertModelRoute(agent) {
    const current = agent.model.current();
    assert.ok(current?.provider === route.provider && current.model === route.model, 'Search changed the selected model route');
  }
  async function session() {
    const { sessionId } = await ctx.sessionController.create({ workspaceId: ws.workspaceId });
    const { agent } = await ctx.sessionController.resolveAgent(sessionId);
    assert.ok(ctx.sessions.get(sessionId) === agent.session && agent.session instanceof boot.Session);
    assertModelRoute(agent); return {agent, seq: agent.session.seq, used: 0};
  }
  const first = await session(), second = await session(); assert.ok(first.agent.session !== second.agent.session, 'Expected two distinct live sessions');
  const descriptor = () => ctx.settings.describe({redactSecrets: true}).find(d => d.ns === ns);
  const initial = descriptor(); assert.deepEqual(initial.value.priority, ids); assert.equal(initial.value.provider, 'auto');
  async function configure(patch) {
    await ctx.settings.update(ns, patch, descriptor().revision);
    assert.ok(ctx.gxdeSearchPolicy === policy, 'Live setting changes must not reset a session budget');
  }
  async function exercise(label, expected, {pin = 'auto', reads = expected ? [expected] : [], status = 200, error, on = first} = {}) {
    const before = fence.transport.fetchCalls, query = 'Controlled route: ' + label;
    const probe = current = {query, expected, status, reads: [], received: []};
    let value, caught;
    try { value = await guard(ctx.agents.withInitiator(on.agent, () => ctx.web.search({query, maxResults: 2}))); }
    catch (e) { caught = e; }
    finally { current = undefined; }
    assert.deepEqual(probe.received, expected ? [expected] : []); assert.deepEqual(probe.reads, reads);
    assert.equal(fence.transport.fetchCalls - before, probe.received.length); on.used += probe.received.length;
    if (error) {
      assert.ok(caught instanceof boot.WebError, 'Expected native web error for ' + label);
      assert.equal(caught.code, error);
      if (caught instanceof boot.plugin.SearchPolicyError) {
        assert.equal(caught.fallbackUsed, false); assert.equal(caught.selectedProvider, expected ?? null);
        assert.equal(caught.quota?.used, on.used); assert.equal(caught.quota.limit, 200);
        assert.deepEqual(caught.attempts.filter(row => row.dispatched).map(row => row.provider), probe.received);
      }
    } else {
      if (caught) throw caught;
      assert.deepEqual(Object.keys(value).sort(), ['content', 'sources', 'truncated']);
      assert.ok(value.sources.length && value.sources.every(s => new URL(s.url).origin === result));
      assert.ok(value.content.includes('requested=' + pin + '; selected=' + expected + '; fallback=false; grounded=true;'));
      assert.ok(value.content.includes('Session quota: ' + on.used + '/200 '), 'Unexpected live session budget: ' + label);
    }
    return { requested: pin, receiver: probe.received, credentialReads: probe.reads, status: error ?? 'sourced', used: on.used };
  }
  steps.allGranted = await exercise('all four granted', 'dashscope');
  await configure({provider: 'perplexity'});
  steps.pin = await exercise('explicit pin over four granted', 'perplexity', {pin: 'perplexity'});
  await configure({provider: 'auto'});
  steps.noImplicitFallback = await exercise('other initial candidates are not retries', 'dashscope', {status: 503, error: 'WEB_HTTP_ERROR'});
  for (const [disabled, winner] of [['dashscope','deepseek'], ['deepseek','exa'], ['exa','perplexity']]) {
    await configure({providers: { [disabled]: {enabled: false} }});
    steps['nextAfter_' + disabled] = await exercise('skip disabled ' + disabled, winner);
  }
  await configure({provider: 'gemini'});
  steps.noGrant = await exercise('globally named key but no binding', undefined, {pin: 'gemini', error: 'WEB_PROVIDER_CONFIGURED_UNAVAILABLE'});
  await configure({provider: 'exa', providers: {exa: {enabled: true, apiKeyEnv: missing}}});
  steps.missing = await exercise('explicit binding absent', undefined, {pin: 'exa', reads: ['unprovisioned'], error: 'WEB_PROVIDER_CREDENTIAL_MISSING'});
  await configure({providers: {exa: {apiKeyEnv: refs.exa}}});
  const start = first.used;
  while (first.used < 200) steps.atLimit = await exercise('default boundary ' + (first.used + 1), 'exa', {pin: 'exa'});
  steps.denied201 = await exercise('201st call', undefined, {pin: 'exa', error: 'WEB_SEARCH_QUOTA_EXCEEDED'});
  steps.independent = await exercise('other live session', 'exa', {pin: 'exa', on: second});
  steps.firstStillExhausted = await exercise('first session stays exhausted', undefined, {pin: 'exa', error: 'WEB_SEARCH_QUOTA_EXCEEDED'});
  for (const {agent, seq} of [first, second]) { assert.equal(agent.status, 'idle'); assert.equal(agent.session.seq, seq); assertModelRoute(agent); }
  const transport = fence.transport;
  assert.equal(Object.values(count).reduce((a,b) => a+b, 0), 201); assert.equal(transport.fetchCalls, 201);
  assert.equal(linkVisits + transport.blockedCalls + transport.resultLinkAttempts + transport.subprocessAttempts, 0);
  const report = {entry: 'ctx.web.search', settings: 'editable DSH web profile', runtime: process.version, versions: boot.versions,
    defaultOrder: initial.value.priority, steps, fillCount: first.used - start, actualHTTP: count,
    sessionDispatches: [first.used, second.used], transport, resultLinkVisits: linkVisits, modelRouteUnchanged: true,
    sessionLogUnchanged: true, modelPrompted: false, commercialServiceTested: false, qtTested: false};
  const serialized = JSON.stringify(report);
  assert.ok([...Object.values(keys), ...Object.values(refs), missing, ...Object.values(route), home, first.agent.session.id, second.agent.session.id]
    .every(item => !serialized.includes(item)), 'Private state escaped report');
  console.log('GXDE_SEARCH_ORDER ' + serialized); passed = true;
} finally {
  undoResolve?.();
  try { await host?.shutdown.shutdown(passed ? 0 : 1); }
  finally { await Promise.all([closeSearchServer(receiver), closeSearchServer(trap)]); fence?.restore(); }
}
