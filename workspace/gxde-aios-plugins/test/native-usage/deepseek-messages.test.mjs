import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';

import {join} from 'node:path';
const adapterFile = process.env.GXDE_NATIVE_USAGE_NODE_MODULES;
const {DeepSeekAdapter, resolveAdapterOptions} = await import(adapterFile
  ? pathToFileURL(join(adapterFile, '@deepseek-ai/dsh-llm-deepseek/lib/index.js')).href
  : '@deepseek-ai/dsh-llm-deepseek');
const nativeFetch = globalThis.fetch;

function fixture({ model = 'deepseek-flash', input = 8, output = 2, cached = 4,
  initialTier = 'standard', finalTier = initialTier, incomplete = false,
  initialUsage, finalUsage, omitFinalUsage = false, omitFinalTier = false } = {}) {
  const events = [
    { type: 'message_start', message: {
      id: 'synthetic-message', type: 'message', role: 'assistant', model, content: [],
      stop_reason: null, stop_sequence: null,
      usage: initialUsage ?? { input_tokens: 1, output_tokens: 0, cache_creation_input_tokens: 0,
        cache_read_input_tokens: 1, ...(initialTier === undefined ? {} : { service_tier: initialTier }) },
    } },
    { type: 'content_block_start', index: 0, content_block: { type: 'text', text: '' } },
    { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: 'synthetic answer' } },
    { type: 'content_block_stop', index: 0 },
  ];
  if (!incomplete) events.push(
    { type: 'message_delta', delta: { stop_reason: 'end_turn', stop_sequence: null },
      ...(omitFinalUsage ? {} : { usage: finalUsage ?? {
        input_tokens: input, output_tokens: output, cache_creation_input_tokens: 0,
        cache_read_input_tokens: cached,
        ...(omitFinalTier || finalTier === undefined ? {} : { service_tier: finalTier }),
      } }) },
    { type: 'message_stop' },
  );
  return events.map(event => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join('');
}

function response(options) {
  return new Response(fixture(options), { headers: { 'content-type': 'text/event-stream' } });
}

function request(provider = 'native-route', model = 'deepseek-flash') {
  return { provider, model, sessionId: 'synthetic-session',
    messages: [{ role: 'user', content: [{ type: 'text', text: 'synthetic prompt' }] }] };
}

function adapter(baseURL, { timing = {}, delayed = false } = {}) {
  const connection = resolveAdapterOptions({ baseURL, thinking: 'disabled', maxTokens: 32,
    streamIdleTimeoutMs: 5000 });
  const counts = { auth: 0, extensions: 0, accepted: 0 };
  const value = new DeepSeekAdapter({
    options: () => connection,
    async resolveAuth() {
      counts.auth++;
      if (delayed) await delay(5);
      timing.auth = Date.now();
      return { headers: { 'x-api-key': 'synthetic-fixture-key' } };
    },
    resolveUserId() { timing.headers = Date.now(); return 'synthetic-anonymous'; },
    async prepareExtensions() {
      counts.extensions++;
      if (delayed) await delay(5);
      timing.extensions = Date.now();
      return { fields: {}, async accept() { counts.accepted++; } };
    },
  });
  return { value, connection, counts };
}

async function collect(value, options) {
  const chunks = [];
  for await (const chunk of value.stream(options)) chunks.push(chunk);
  const usages = chunks.filter(chunk => chunk.type === 'usage');
  assert.equal(usages.length, 1, 'one settlement usage per actual request');
  assert.equal(chunks.filter(chunk => chunk.type === 'finish').length, 1);
  for (const chunk of chunks) {
    assert.equal(Object.hasOwn(chunk, 'route'), false);
    if (chunk.type !== 'usage') assert.equal(Object.hasOwn(chunk, 'usage'), false);
  }
  assert.equal(Object.hasOwn(usages[0].usage, 'reportedCost'), false);
  assert.equal(Object.hasOwn(usages[0].usage, 'estimatedCost'), false);
  return { chunks, usage: usages[0].usage };
}

function privateFieldsAbsent(route) {
  for (const field of ['headers', 'url', 'baseURL', 'body', 'sessionId', 'apiKey']) {
    assert.equal(Object.hasOwn(route, field), false, field);
  }
  const serialized = JSON.stringify(route);
  for (const value of ['synthetic-fixture-key', 'synthetic-session', 'synthetic-anonymous', 'synthetic prompt']) {
    assert.equal(serialized.includes(value), false);
  }
}

test('stock adapter performs one loopback request and attributes only its final real translation usage', async t => {
  const received = [];
  const server = createServer(async (req, res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    const wire = JSON.parse(body);
    received.push({ path: req.url, method: req.method, model: wire.model });
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    res.end(fixture({ model: wire.model }));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => {
    server.closeAllConnections();
    return new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  });
  const origin = `http://127.0.0.1:${server.address().port}`;
  const timing = {};
  const { value, connection, counts } = adapter(origin + '/anthropic', { timing, delayed: true });
  const options = request('bound-provider');
  let calls = 0;
  let dispatchedAt;
  globalThis.fetch = (url, init) => {
    assert.equal(new URL(url).origin, origin, 'no outbound provider request');
    calls++;
    dispatchedAt = Date.now();
    const result = nativeFetch(url, init);
    connection.baseURL = 'https://changed.example/anthropic';
    options.provider = 'changed-provider';
    options.model = 'changed-model';
    return result;
  };
  t.after(() => { globalThis.fetch = nativeFetch; });
  const { usage } = await collect(value, options);
  assert.deepEqual(received, [{ path: '/anthropic/v1/messages', method: 'POST', model: 'deepseek-flash' }]);
  assert.equal(calls, 1);
  assert.deepEqual(counts, { auth: 1, extensions: 1, accepted: 1 });
  assert.deepEqual([usage.inputTokens, usage.outputTokens, usage.cacheReadTokens,
    usage.cacheWriteTokens, usage.totalTokens], [8, 2, 4, 0, 14]);
  const route = usage.route;
  assert.equal(route.provider, 'bound-provider');
  assert.equal(route.model, 'deepseek-flash');
  assert.equal(route.origin, origin);
  assert.equal(Object.hasOwn(route, 'standardRateEligible'), false);
  assert.equal(Number.isSafeInteger(route.at), true);
  assert.ok(route.at >= timing.auth && route.at >= timing.extensions && route.at >= timing.headers);
  assert.ok(route.at <= dispatchedAt);
  assert.throws(() => { route.model = 'rewritten'; }, TypeError);
  privateFieldsAbsent(route);
});

test('injected protocol responses enable standard rates only for the official Messages endpoint and reported standard tier', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  const cases = [
    ['https://api.deepseek.com/anthropic', 'standard', 'standard', true],
    ['https://api.deepseek.com/anthropic/v1', 'standard', 'standard', true],
    ['https://api.deepseek.com/anthropic', 'standard', 'priority', false],
    ['https://api.deepseek.com/anthropic', 'standard', null, false],
    ['https://api.deepseek.com/anthropic', null, null, false],
    ['https://api.deepseek.com/anthropic', 'batch', 'batch', false],
    ['https://api.deepseek.com/anthropic', 'regional', 'regional', false],
    ['https://api.deepseek.com/beta/anthropic', 'standard', 'standard', false],
    ['https://api.deepseek.com/v1', 'standard', 'standard', false],
    ['https://proxy.example/anthropic', 'standard', 'standard', false],
    ['https://api.deepseek.com.example/anthropic', 'standard', 'standard', false],
    ['https://api.deepseek.com:9443/anthropic', 'standard', 'standard', false],
    ['http://api.deepseek.com/anthropic', 'standard', 'standard', false],
  ];
  for (const [baseURL, initialTier, finalTier, eligible] of cases) {
    let calls = 0;
    globalThis.fetch = async (url, init) => {
      calls++;
      assert.equal(new URL(url).origin, new URL(baseURL).origin);
      assert.equal(JSON.parse(init.body).model, 'deepseek-flash');
      return response({ initialTier, finalTier });
    };
    const { value } = adapter(baseURL);
    const { usage } = await collect(value, request());
    assert.equal(calls, 1);
    assert.equal(usage.route.origin, new URL(baseURL).origin);
    assert.equal(usage.route.standardRateEligible, eligible ? true : undefined, baseURL + ' / ' + finalTier);
    assert.throws(() => { usage.route.at = 0; }, TypeError);
    privateFieldsAbsent(usage.route);
  }
});

test('a completed stream without authoritative final usage or tier cannot qualify initial counts', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  for (const [options, expectedTokens] of [
    [{ omitFinalUsage: true }, [1, 0, 1, 0, 2]],
    [{ omitFinalTier: true }, [8, 2, 4, 0, 14]],
  ]) {
    let calls = 0;
    globalThis.fetch = async () => { calls++; return response(options); };
    const { value } = adapter('https://api.deepseek.com/anthropic');
    const { usage } = await collect(value, request());
    assert.equal(calls, 1);
    assert.deepEqual([usage.inputTokens, usage.outputTokens, usage.cacheReadTokens,
      usage.cacheWriteTokens, usage.totalTokens], expectedTokens, 'stock token handling is unchanged');
    assert.equal(usage.route.origin, 'https://api.deepseek.com');
    assert.equal(Object.hasOwn(usage.route, 'standardRateEligible'), false);
    assert.throws(() => { usage.route.at = 0; }, TypeError);
  }
});

test('native usage distinguishes omitted counters, explicit zeros and counts split across chunks', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  const { value } = adapter('https://api.deepseek.com/anthropic');
  for (const [initialUsage, finalUsage, expected] of [
    [{}, {}, {inputTokens: 0, outputTokens: 0, missingTokens: {input: true, output: true}}],
    [{input_tokens: 7}, {}, {inputTokens: 7, outputTokens: 0, missingTokens: {output: true}}],
    [{}, {output_tokens: 0}, {inputTokens: 0, outputTokens: 0, missingTokens: {input: true}}],
    [{}, {input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0},
      {inputTokens: 0, outputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0, totalTokens: 0, zeroTokensReported: true}],
    [{input_tokens: 0, cache_read_input_tokens: 3}, {output_tokens: 0},
      {inputTokens: 0, outputTokens: 0, cacheReadTokens: 3, totalTokens: 3}],
    [{input_tokens: 8, output_tokens: 0}, {output_tokens: 2}, {inputTokens: 8, outputTokens: 2, totalTokens: 10}],
  ]) {
    globalThis.fetch = async () => response({initialUsage, finalUsage});
    const { usage: { route, ...counts } } = await collect(value, request());
    assert.deepEqual(counts, expected);
    assert.equal(route.standardRateEligible, undefined);
  }
});

test('overlapping native streams keep actual provider, model, origin and usage request-local', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++;
    const model = JSON.parse(init.body).model;
    const pro = model === 'deepseek-v4-pro';
    await delay(pro ? 1 : 5);
    return response({ model, input: pro ? 19 : 7, output: pro ? 4 : 2 });
  };
  const a = adapter('https://one.example/anthropic');
  const b = adapter('https://two.example/anthropic');
  const [first, second] = await Promise.all([
    collect(a.value, request('provider-one', 'deepseek-flash')),
    collect(b.value, request('provider-two', 'deepseek-v4-pro')),
  ]);
  assert.equal(calls, 2);
  assert.deepEqual([first.usage.route.provider, first.usage.route.model, first.usage.route.origin,
    first.usage.inputTokens, first.usage.outputTokens],
  ['provider-one', 'deepseek-flash', 'https://one.example', 7, 2]);
  assert.deepEqual([second.usage.route.provider, second.usage.route.model, second.usage.route.origin,
    second.usage.inputTokens, second.usage.outputTokens],
  ['provider-two', 'deepseek-v4-pro', 'https://two.example', 19, 4]);
  assert.notEqual(first.usage.route, second.usage.route);
});

test('HTTP failures and incomplete SSE never produce settled usage or another request', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  for (const mode of ['http-error', 'incomplete-sse']) {
    let calls = 0;
    globalThis.fetch = async () => {
      calls++;
      return mode === 'http-error'
        ? new Response(JSON.stringify({ error: { type: 'overloaded_error', message: 'synthetic failure' } }), { status: 503 })
        : response({ incomplete: true });
    };
    const { value, counts } = adapter('https://api.deepseek.com/anthropic');
    const chunks = [];
    await assert.rejects(async () => {
      for await (const chunk of value.stream(request())) chunks.push(chunk);
    });
    assert.equal(calls, 1);
    assert.equal(chunks.some(chunk => chunk.type === 'usage' || chunk.type === 'finish'), false);
    assert.equal(counts.accepted, mode === 'http-error' ? 0 : 1);
    if (mode === 'incomplete-sse') assert.equal(chunks.some(chunk => chunk.type === 'text-delta'), true);
  }
});

test('a cancelled native call does not dispatch or fabricate usage', async t => {
  t.after(() => { globalThis.fetch = nativeFetch; });
  let calls = 0;
  globalThis.fetch = async () => { calls++; return response(); };
  const { value } = adapter('https://api.deepseek.com/anthropic');
  const controller = new AbortController();
  controller.abort();
  const chunks = [];
  await assert.rejects(async () => {
    for await (const chunk of value.stream({ ...request(), signal: controller.signal })) chunks.push(chunk);
  });
  assert.equal(calls, 0);
  assert.equal(chunks.some(chunk => chunk.type === 'usage'), false);
});
