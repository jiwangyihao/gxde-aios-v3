// One provider per isolated invocation: installed Cordis plugin, stock host, real live Agent, no model turn.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { bootSearchHost, closeSearchServer, installSearchFence, isolateSearchHome } from './search-sandbox.mjs';
import geminiCases from './builtin-gemini.mjs';
import dashscopeCases from './builtin-dashscope.mjs';
import deepseekCases from './builtin-deepseek.mjs';

const { home, workspace } = await isolateSearchHome();
const selected = process.argv[2];
const routes = {
  gemini: { endpoint: 'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent', cases: geminiCases },
  dashscope: { endpoint: 'https://dashscope.aliyuncs.com/compatible-mode/v1/responses', cases: dashscopeCases },
  deepseek: { endpoint: 'https://api.deepseek.com/anthropic/v1/messages', cases: deepseekCases },
};
assert.ok(Object.hasOwn(routes, selected));
const providers = Object.keys(routes), route = routes[selected];
const privateRoute = { provider: 'private-chat-account-' + randomUUID(), model: 'private-chat-model-' + randomUUID() };
const secret = () => 'private-search-secret-' + randomUUID();
const stored = Object.fromEntries(providers.map(provider => [provider, secret()]));
const rotated = secret(), chatKey = secret(), canary = 'private-upstream-detail-' + randomUUID();
const ref = provider => 'GXDE_TEST_SEARCH_' + provider.toUpperCase();
const privateValues = [...Object.values(privateRoute), ...Object.values(stored), rotated, chatKey, canary, ...providers.map(ref)];
const assertSafe = value => assert.ok(privateValues.every(item => !JSON.stringify(value).includes(item)), 'A private value escaped the fixture boundary');
const counts = Object.fromEntries(providers.map(provider => [provider, 0]));
const attempted = { ...counts }, observations = [], results = {};
let active, hits = 0, generation = 'A';
const failed = Promise.withResolvers();
void failed.promise.catch(() => {});
const guard = promise => Promise.race([promise, failed.promise]);

function checkBody(body, query) {
  assertSafe(body);
  if (selected === 'gemini') {
    assert.deepEqual(body.contents, [{ role: 'user', parts: [{ text: query }] }]);
    assert.deepEqual(body.tools, [{ googleSearch: {} }]); assert.equal(typeof body.systemInstruction?.parts?.[0]?.text, 'string');
    return { tool: 'googleSearch', query };
  }
  if (selected === 'dashscope') {
    assert.equal(body.model, 'qwen3.8-flash'); assert.equal(body.input, 'Perform a web search for the query: ' + query);
    assert.deepEqual(body.tools, [{ type: 'web_search' }]); assert.equal(body.stream, true); assert.equal(body.store, false);
    assert.equal(body.previous_response_id, undefined); assert.equal(typeof body.instructions, 'string');
    return { tool: 'web_search', sideModel: body.model, stream: true, store: false, query };
  }
  assert.deepEqual(body, { model: 'deepseek-v4-flash', max_tokens: 4096,
    messages: [{ role: 'user', content: [{ type: 'text', text: 'Perform a web search for the query: ' + query }] }],
    thinking: { type: 'disabled' }, tools: [{ type: 'web_search_20250305', name: 'web_search', max_uses: 5 }] });
  return { tool: body.tools[0].type, maxUses: 5, sideModel: body.model, query };
}

// Record structural input for independent checking; never copy provider error/narration or credential-bearing URLs.
function localSources(values, getURL) {
  if (!Array.isArray(values)) return [];
  return values.flatMap((value, index) => {
    const raw = getURL(value), url = typeof raw === 'string' ? URL.parse(raw) : null;
    return url && url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port === String(trap.address().port) &&
      !url.username && !url.password ? [{ index, url: url.href }] : [];
  });
}

const receiver = createServer((req, res) => {
  const provider = providers.find(p => req.url === '/' + p + new URL(routes[p].endpoint).pathname);
  if (provider) counts[provider]++;
  void (async () => {
    const scenario = active;
    assert.ok(scenario && provider === selected && !scenario.arrived, 'Unexpected or repeated search dispatch');
    scenario.arrived = true;
    assert.equal(req.method, 'POST'); assert.equal(req.headers['content-type'], 'application/json');
    const key = generation === 'A' ? stored[selected] : rotated;
    const expectedKeys = selected === 'gemini' ? { 'x-goog-api-key': key } : selected === 'deepseek'
      ? { 'x-api-key': key, authorization: 'Bearer ' + key, 'anthropic-version': '2023-06-01' } : { authorization: 'Bearer ' + key };
    for (const name of ['x-api-key', 'authorization', 'x-goog-api-key', 'anthropic-version', 'x-dsh-auth-token', 'cookie', 'referer', 'proxy-authorization']) {
      assert.ok(req.headers[name] === expectedKeys[name], 'Wrong account or unexpected authorization header');
    }
    for (const [name, value] of Object.entries(req.headers)) if (!(name in expectedKeys)) assertSafe(value);
    const chunks = []; let length = 0;
    for await (const chunk of req) { length += chunk.length; assert.ok(length <= 4096); chunks.push(chunk); }
    const request = checkBody(JSON.parse(Buffer.concat(chunks, length).toString('utf8')), scenario.query);
    const { json, events, holdOpen, status = 200 } = scenario.response;
    const trace = { scenario: scenario.id, provider, endpoint: route.endpoint, credentialGeneration: generation, request, httpStatus: status };
    if (holdOpen) {
      scenario.closed = once(res, 'close').then(() => { trace.clientClosedStall = !res.writableEnded; });
      void scenario.closed.catch(failed.reject);
    }
    observations.push(trace);
    if (events !== undefined) {
      res.writeHead(status, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' }); res.flushHeaders();
      for (const event of events) res.write('data: ' + JSON.stringify(event) + '\n\n');
      trace.streamEvents = events.map(event => event.type);
      trace.committedSearchItems = events.filter(e => e.type === 'response.output_item.done' && e.item?.type === 'web_search_call')
        .map(e => ({ status: e.item.status, urls: localSources(e.item.action?.sources, row => row?.url) }));
      trace.heldOpen = holdOpen === true;
      const terminal = events.find(event => event.type === 'response.completed');
      const providerCount = terminal?.response?.usage?.x_tools?.web_search?.count;
      if (typeof providerCount === 'number') trace.providerReportedToolUses = providerCount;
      if (!holdOpen) res.end('data: [DONE]\n\n');
      // For a stall the fixture sends no terminal frame. Only the product deadline or cleanup closes it.
    } else {
      assert.ok(!holdOpen);
      res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(json));
      if (selected === 'gemini') {
        const c = json?.candidates?.[0], metadata = c?.groundingMetadata;
        trace.finishReason = c?.finishReason;
        trace.promptBlocked = Boolean(json?.promptFeedback?.blockReason);
        trace.webChunks = localSources(metadata?.groundingChunks, row => row?.web?.uri);
        trace.supports = (metadata?.groundingSupports ?? []).map(s => ({ part: s.segment?.partIndex,
          startByte: s.segment?.startIndex, endByte: s.segment?.endIndex, chunkIndices: s.groundingChunkIndices }));
      } else if (selected === 'deepseek') {
        const blocks = Array.isArray(json?.content) ? json.content : [];
        trace.blockTypes = blocks.map(block => block.type);
        trace.toolResults = blocks.filter(block => block.type === 'web_search_tool_result').map(block => ({
          rejected: block.content?.type === 'web_search_tool_result_error', urls: localSources(block.content, row => row?.type === 'web_search_result' ? row.url : undefined),
        }));
        trace.textCitations = blocks.filter(block => block.type === 'text').flatMap(block => localSources(block.citations, row => row?.url));
      }
    }
  })().catch(error => { failed.reject(error); if (!res.headersSent) res.writeHead(500); res.end(); });
});
const trap = createServer((req, res) => { hits++; failed.reject(new Error('A result URL was opened')); res.writeHead(410).end(); });
let host, mounted, fence, passed = false;
try {
  receiver.listen(0, '127.0.0.1'); trap.listen(0, '127.0.0.1');
  await Promise.all([once(receiver, 'listening'), once(trap, 'listening')]);
  const origin = 'http://127.0.0.1:' + receiver.address().port, resultOrigin = 'http://127.0.0.1:' + trap.address().port;
  const link = path => resultOrigin + '/' + path.replace(/^\/+/, '');
  fence = installSearchFence(origin, resultOrigin, url => {
    const provider = providers.find(p => url === routes[p].endpoint);
    if (provider) attempted[provider]++;
    if (provider !== selected || !active) return undefined;
    return origin + '/' + provider + new URL(url).pathname;
  }, failed.reject);
  const fixture = async name => JSON.parse((await readFile(new URL('../fixtures/' + name + '.json', import.meta.url), 'utf8'))
    .replaceAll('https://example.org', link('org')).replaceAll('https://example.net', link('net')));
  const [grounding, providersFixture] = await Promise.all([fixture('grounding'), fixture('providers')]);
  const cases = route.cases({ grounding, providers: providersFixture, link, canary });
  assert.ok(cases.length > 1 && cases[0].replay === true && new Set(cases.map(c => c.id)).size === cases.length);
  const boot = await guard(bootSearchHost(home, workspace, privateRoute)); host = boot.host;
  const { ctx } = host, { plugin, webTool } = boot;
  assert.ok(ctx.web instanceof boot.WebRuntime);
  const { credentialRef } = await import('@deepseek-ai/dsh-credentials');
  // The primary model account is a usable-looking decoy. An explicitly named but missing search ref must not inherit it.
  for (const name of providers) if (name !== selected) await ctx.credentials.set(credentialRef(ref(name)), stored[name]);
  const { workspace: ws } = await ctx.workspaceController.create({ path: workspace });
  const { sessionId } = await ctx.sessionController.create({ workspaceId: ws.workspaceId });
  const { agent } = await ctx.sessionController.resolveAgent(sessionId);
  assert.ok(agent.session instanceof boot.Session && ctx.sessions.get(sessionId) === agent.session && ctx.agents.get(sessionId) === agent);
  assert.deepEqual(agent.model.current(), privateRoute); assert.equal(agent.status, 'idle');
  const initialSeq = agent.session.seq; privateValues.push(sessionId, ws.workspaceId);
  const providerOptions = Object.fromEntries(providers.map(name => [name, { apiKeyEnv: ref(name) }]));
  mounted = await ctx.plugin(plugin, { provider: selected, fallback: [], priority: providers,
    providers: { ...providerOptions, exa: { enabled: false }, perplexity: { enabled: false } },
    primaryAccount: { protocol: 'openai', baseURL: 'https://dashscope.aliyuncs.com/compatible-mode/v1', apiKey: chatKey },
    timeoutMs: selected === 'dashscope' ? 700 : 2000, maxRequestsPerSession: cases.length });
  const search = (query, maxResults = 4) => guard(ctx.agents.withInitiator(agent, () => ctx.web.search({ query, maxResults })));
  const checkDenied = async (code, spent) => {
    const before = fence.transport.fetchCalls;
    const error = await search('Controlled pre-dispatch check').then(() => { throw new Error('Search should not have dispatched'); }, e => e);
    assert.ok(error instanceof plugin.SearchPolicyError && error instanceof boot.WebError);
    assert.equal(error.code, code); assert.equal(error.selectedProvider, null); assert.equal(error.fallbackUsed, false);
    assert.equal(error.quota?.used, spent); assert.ok(error.attempts.every(attempt => !attempt.dispatched));
    assert.equal(fence.transport.fetchCalls, before);
    return { code: error.code, dispatched: 0, quota: error.quota, attempts: error.attempts };
  };
  assert.equal(await ctx.web.searchReady(), false);
  const missingCredential = await checkDenied('WEB_PROVIDER_CREDENTIAL_MISSING', 0);
  await ctx.credentials.set(credentialRef(ref(selected)), stored[selected]);
  assert.equal(await ctx.web.searchReady(), true); assert.equal(fence.transport.fetchCalls, 0);
  let used = 0;
  for (const entry of cases) {
    if (used === 1) { generation = 'B'; await ctx.credentials.set(credentialRef(ref(selected)), rotated); }
    const query = entry.query ?? ('Controlled ' + selected + ' search: ' + entry.id);
    active = { id: entry.id, query, response: entry.response, arrived: false };
    const before = { ...counts }, beforeFetch = fence.transport.fetchCalls;
    let outcome, error;
    try { outcome = await search(query, entry.maxResults); } catch (e) { error = e; }
    assert.ok(active.arrived, 'No request reached the selected receiver for ' + entry.id);
    if (entry.response.holdOpen) { await guard(active.closed); assert.equal(observations.at(-1).clientClosedStall, true); }
    active = undefined;
    assert.equal(fence.transport.fetchCalls - beforeFetch, 1);
    const delta = Object.fromEntries(providers.map(p => [p, counts[p] - before[p]]));
    assert.deepEqual(delta, Object.fromEntries(providers.map(p => [p, Number(p === selected)])));
    used++;
    const record = { dispatches: delta, credentialGeneration: generation };
    if (entry.expect.code) {
      assert.ok(error instanceof plugin.SearchPolicyError && error instanceof boot.WebError, 'No typed provider-specific failure: ' + entry.id);
      const exposed = error.message + '\n' + JSON.stringify(error);
      assertSafe(exposed); assert.equal(error.code, entry.expect.code);
      for (const value of entry.expect.excludes ?? []) assert.ok(!exposed.includes(value), 'Untrusted failure content escaped: ' + entry.id);
      assert.equal(error.fallbackUsed, false); assert.equal(error.selectedProvider, selected);
      assert.equal(error.attempts.length, 1); assert.equal(error.attempts[0].dispatched, true);
      if (entry.expect.httpStatus !== undefined) assert.equal(error.attempts[0].httpStatus, entry.expect.httpStatus);
      assert.deepEqual(error.quota, { applied: true, limit: cases.length, used, remaining: cases.length - used });
      record.error = { code: error.code, message: error.message, selected: error.selectedProvider,
        fallback: error.fallbackUsed, attempts: error.attempts, quota: error.quota };
    } else {
      if (error) throw error;
      assertSafe(outcome); assert.deepEqual(Object.keys(outcome).sort(), ['content', 'sources', 'truncated']);
      assert.deepEqual(outcome.sources, entry.expect.sources);
      assert.ok(outcome.content.includes('requested=' + selected + '; selected=' + selected + '; fallback=false; grounded=true; outcome=sourced; partial=' + !!entry.expect.partial));
      assert.ok(outcome.content.includes('Session quota: ' + used + '/' + cases.length + ' '));
      for (const value of entry.expect.contains ?? []) assert.ok(outcome.content.includes(value), 'Missing expected content: ' + entry.id);
      for (const value of entry.expect.excludes ?? []) assert.ok(!outcome.content.includes(value), 'Unexpected content: ' + entry.id);
      record.result = outcome; record.partial = !!entry.expect.partial; record.renderedQuota = { used, limit: cases.length };
      if (entry.replay) {
        const meta = JSON.stringify(webTool.searchMetaFromValue(outcome)), initial = fence.transport.fetchCalls;
        for (let pass = 0; pass < 2; pass++) {
          const card = webTool.presentSearchResult({ queries: [query] }, { meta: JSON.parse(meta) });
          assert.equal(card?.kind, 'search'); assert.equal(card.answer, outcome.content);
          assert.deepEqual(card.sources.map(s => s.url), outcome.sources.map(s => s.url));
        }
        record.replay = { projection: 'dsh-tool-web.presentSearchResult', count: 2, extraDispatches: fence.transport.fetchCalls - initial };
        assert.equal(record.replay.extraDispatches, 0);
      }
    }
    results[entry.id] = record;
  }
  const exhausted = await checkDenied('WEB_SEARCH_QUOTA_EXCEEDED', used);
  assert.deepEqual(counts, attempted); assert.equal(counts[selected], cases.length);
  assert.equal(hits, 0); assert.equal(fence.transport.resultLinkAttempts, 0); assert.equal(fence.transport.blockedCalls, 0);
  assert.equal(fence.transport.subprocessAttempts, 0); assert.equal(fence.transport.fetchCalls, cases.length);
  assert.equal(agent.session.seq, initialSeq); assert.equal(agent.status, 'idle'); assert.deepEqual(agent.model.current(), privateRoute);
  const evidence = { schema: 1, provider: selected, entry: 'ctx.web.search', host: 'stock DSH runProfile(web) with real initiating Agent', runtime: process.version,
    versions: boot.versions, endpoint: route.endpoint, outcomes: results, observations, attemptedByProvider: attempted, receivedByProvider: counts,
    missingCredential, exhausted, resultLinkHits: hits, transport: fence.transport,
    boundary: { selectedCredentialRefResolvedByHost: true, keyRotatedWithoutRemount: true, modelRouteUnchanged: true, sessionLogUnchanged: true,
      commercialServiceTested: false, modelPrompted: false, qtTested: false, noExtractorOrResultFetch: true } };
  assertSafe(evidence); passed = true;
  console.log('GXDE_BUILTIN_SEARCH ' + JSON.stringify(evidence));
} finally {
  try { await mounted?.dispose(); await host?.shutdown.shutdown(passed ? 0 : 1); }
  finally { await Promise.all([closeSearchServer(receiver), closeSearchServer(trap)]); fence?.restore(); }
}
