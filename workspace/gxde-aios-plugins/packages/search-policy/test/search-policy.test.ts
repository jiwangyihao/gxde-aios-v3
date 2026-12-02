import { afterEach, describe, expect, test } from 'bun:test';
import { serve } from 'bun';
import { readFileSync } from 'node:fs';
import { EventEmitter, once } from 'node:events';
import { Context } from '@deepseek-ai/cordis';
import WebRuntime from '@deepseek-ai/dsh-web';
import { SessionStore } from '@deepseek-ai/dsh-session';
import * as plugin from '../src/index.js';
import { SearchPolicy, SearchPolicyError, type Config, type SearchProvider } from '../src/index.js';

// Captured wire shapes are derived from the source references recorded in the fixture.
const fixture = JSON.parse(readFileSync(new URL('../fixtures/providers.json', import.meta.url), 'utf8'));
const grounding = JSON.parse(readFileSync(new URL('../fixtures/grounding.json', import.meta.url), 'utf8'));
const cleanups: (() => void | Promise<void>)[] = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
});

interface Call { path: string; url: string; headers: Headers; body: Record<string, unknown> }
function loopback(reply: (request: Request, call: Call) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const events = new EventEmitter();
  const server = serve({
    hostname: '127.0.0.1', port: 0,
    async fetch(request) {
      const call = { path: new URL(request.url).pathname, url: request.url, headers: request.headers,
        body: await request.json() as Record<string, unknown> };
      calls.push(call);
      events.emit('request');
      return reply(request, call);
    },
  });
  cleanups.push(() => { server.stop(true); });
  const config: Config = {
    allowLoopback: true,
    providers: {
      dashscope: { baseURL: `${server.url}dashscope/compatible-mode/v1`, apiKey: 'dashscope-test-key' },
      exa: { baseURL: `${server.url}exa`, apiKey: 'exa-test-key' },
      perplexity: { baseURL: `${server.url}perplexity`, apiKey: 'perplexity-test-key' },
      deepseek: { baseURL: `${server.url}deepseek/anthropic/v1`, apiKey: 'deepseek-test-key' },
      gemini: { baseURL: `${server.url}gemini/v1beta`, apiKey: 'gemini-test-key' },
    },
    timeoutMs: 500,
  };
  return { calls, events, config, server };
}

function sse(...events: unknown[]): Response {
  return new Response(events.map(event => `data: ${JSON.stringify(event)}\r\n\r\n`).join('') + 'data: [DONE]\r\n\r\n',
    { headers: { 'content-type': 'text/event-stream' } });
}
function success(path: string): Response {
  if (path.endsWith('/responses')) return sse(fixture.dashscope);
  if (path.endsWith('/search')) return Response.json(fixture.exa);
  if (path.endsWith('/messages')) return Response.json(grounding.deepseek);
  if (path.endsWith(':generateContent')) return Response.json(grounding.gemini);
  return Response.json(fixture.perplexity);
}
async function failure(promise: Promise<unknown>): Promise<SearchPolicyError> {
  try { await promise; } catch (error) {
    expect(error).toBeInstanceOf(SearchPolicyError);
    return error as SearchPolicyError;
  }
  throw new Error('Expected the public search operation to fail');
}

const disabled = { dashscope: { enabled: false }, exa: { enabled: false }, perplexity: { enabled: false } };

describe('real provider routes and native citations', () => {
  test('Exa sends a bounded search with its own header and maps native source fields', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'exa', maxResults: 2 });
    expect(host.calls).toHaveLength(1);
    expect(host.calls[0]!.path).toBe('/exa/search');
    expect(host.calls[0]!.headers.get('x-api-key')).toBe('exa-test-key');
    expect(host.calls[0]!.headers.get('authorization')).toBeNull();
    expect(host.calls[0]!.body).toEqual({ query: fixture.query, numResults: 2, contents: { highlights: { highlightsPerUrl: 2 } } });
    expect(result.sources).toEqual(fixture.nativeResult.sources);
    expect(result.requestedProvider).toBe('exa');
    expect(result.selectedProvider).toBe('exa');
    expect(result.answerText).toBeUndefined();
    expect(result.truncated).toBe(false);
    expect(result.grounded).toBe(true);
  });

  test('Perplexity preserves citation numbering independently of search_results order', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'perplexity' });
    expect(host.calls[0]!.path).toBe('/perplexity/chat/completions');
    expect(host.calls[0]!.headers.get('authorization')).toBe('Bearer perplexity-test-key');
    expect(host.calls[0]!.headers.get('x-api-key')).toBeNull();
    expect(host.calls[0]!.body).toEqual({ model: 'sonar', messages: [{ role: 'user', content: fixture.query }] });
    expect(result.citations).toEqual([
      { marker: 1, url: 'https://example.net/docs' }, { marker: 3, url: 'https://example.org/release' },
    ]);
    expect(result.answerText).toBe(fixture.perplexity.choices[0].message.content);
    expect(result.content).toContain('[1] https://example.net/docs');
    expect(result.sources[0]!.title).toBe('Release announcement');
    expect(result.sources[1]!.publishedAt).toBe('2026-12-01');
    expect(result.sources.every(source => !source.url.includes('javascript:'))).toBe(true);
  });

  test('Perplexity falls back to URL-only citations, never invented titles', async () => {
    const host = loopback(() => Response.json({ citations: ['https://example.org/only'],
      search_results: [{ url: 'data:bad' }], choices: [{ message: { content: 'A cited finding [1].' } }] }));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'perplexity' });
    expect(result.sources).toEqual([{ url: 'https://example.org/only' }]);
    expect(result.answerText).toBe('A cited finding [1].');
  });

  test('result limits omit an answer whose references no longer match retained evidence', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'perplexity', maxResults: 1 });
    expect(result.truncated).toBe(true);
    expect(result.partial).toBe(true);
    expect(result.answerText).toBeUndefined();
    expect(result.citations).toEqual([{ marker: 3, url: 'https://example.org/release' }]);
    expect(result.content).toContain('answer omitted');
  });

  test('DashScope uses Responses SSE, search only, and real annotation offsets', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'dashscope' });
    expect(host.calls[0]!.path).toBe('/dashscope/compatible-mode/v1/responses');
    expect(host.calls[0]!.headers.get('authorization')).toBe('Bearer dashscope-test-key');
    expect(host.calls[0]!.body).toMatchObject({ model: 'qwen3.8-flash', stream: true, store: false,
      input: `Perform a web search for the query: ${fixture.query}`, tools: [{ type: 'web_search' }] });
    expect(result.answerText).toBe('GXDE supports search providers.');
    expect(result.citations).toEqual([{ url: 'https://example.org/release', startIndex: 0, endIndex: 30 }]);
    expect(result.searchCount).toBe(1);
    expect(result.executedQueries).toEqual([fixture.query]);
    expect(result.partial).toBe(false);
    expect(host.calls).toHaveLength(1); // No autonomous page-opening requests.
  });

  test('a truncated DashScope stream only returns explicitly marked, sourced partial evidence', async () => {
    const host = loopback(() => sse(
      { type: 'response.output_item.done', item: fixture.dashscope.response.output[0] },
      { type: 'response.output_text.delta', delta: 'A partial finding.' },
    ));
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'dashscope' });
    expect(result.partial).toBe(true);
    expect(result.partialNote).toContain('did not complete');
    expect(result.attempts).toEqual([{ provider: 'dashscope', status: 'partial', dispatched: true }]);
    expect(result.sources).toEqual([{ url: 'https://example.org/release', title: 'Release announcement' }]);
  });
});

describe('authorized policy and honest failures', () => {
  test('auto chooses the first configured credential without sending requests to others', async () => {
    const host = loopback((_, call) => success(call.path));
    host.config.providers!.dashscope = { enabled: false };
    const result = await new SearchPolicy(host.config).search({ query: fixture.query });
    expect(result.requestedProvider).toBe('auto');
    expect(result.selectedProvider).toBe('deepseek');
    expect(result.fallbackUsed).toBe(false);
    expect(host.calls.map(call => call.path)).toEqual(['/deepseek/anthropic/v1/messages']);
  });

  test('ordinary selection is not an implicit retry chain', async () => {
    const host = loopback(() => new Response('Do not expose: dashscope-test-key', { status: 503 }));
    const error = await failure(new SearchPolicy(host.config).search({ query: fixture.query }));
    expect(host.calls).toHaveLength(1);
    expect(error.code).toBe('WEB_HTTP_ERROR');
    expect(error.requestedProvider).toBe('auto');
    expect(error.selectedProvider).toBe('dashscope');
    expect(error.attempts).toEqual([{ provider: 'dashscope', status: 'failed', code: 'WEB_HTTP_ERROR', httpStatus: 503, dispatched: true }]);
    expect(JSON.stringify(error)).not.toContain('dashscope-test-key');
    expect(error.message).not.toContain('dashscope-test-key');
  });

  test('explicit failover obeys fallback order and keeps each key in its provider request', async () => {
    const host = loopback((_, call) => call.path.endsWith('/responses')
      ? new Response('upstream unavailable', { status: 503 }) : success(call.path));
    host.config.fallback = ['perplexity', 'exa'];
    const result = await new SearchPolicy(host.config).search({ query: fixture.query });
    expect(host.calls.map(call => call.path)).toEqual(['/dashscope/compatible-mode/v1/responses', '/perplexity/chat/completions']);
    expect(host.calls[1]!.headers.get('authorization')).toBe('Bearer perplexity-test-key');
    expect(JSON.stringify(host.calls[1]!.body)).not.toContain('dashscope-test-key');
    expect(result.requestedProvider).toBe('auto');
    expect(result.selectedProvider).toBe('perplexity');
    expect(result.fallbackUsed).toBe(true);
    expect(result.attempts.map(attempt => attempt.status)).toEqual(['failed', 'succeeded']);
    expect(result.content).toContain('requested=auto; selected=perplexity; fallback=true');
  });

  test('a disabled primary can use only an authorized fallback; callers can disable fallback', async () => {
    const host = loopback((_, call) => success(call.path));
    host.config.providers!.dashscope = { enabled: false };
    host.config.fallback = ['exa'];
    const policy = new SearchPolicy(host.config);
    const result = await policy.search({ query: fixture.query, provider: 'dashscope' });
    expect(result.selectedProvider).toBe('exa');
    expect(result.requestedProvider).toBe('dashscope');
    expect(result.fallbackUsed).toBe(true);
    expect(result.attempts[0]!.status).toBe('unavailable');
    const error = await failure(policy.search({ query: fixture.query, provider: 'dashscope', fallback: false }));
    expect(error.code).toBe('WEB_PROVIDER_NOT_AUTHORIZED');
    expect(host.calls).toHaveLength(1);
  });

  test('a legal empty Exa result is terminal and does not use an authorized recovery route', async () => {
    const host = loopback(() => Response.json({ results: [] }));
    host.config.fallback = ['perplexity'];
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'exa' });
    expect(result).toMatchObject({ outcome: 'empty', grounded: false, sources: [], citations: [], fallbackUsed: false,
      attempts: [{ provider: 'exa', status: 'empty', dispatched: true }] });
    expect(result.answerText).toBeUndefined();
    expect(result.content).toContain('No results found.');
    expect(host.calls.map(call => call.path)).toEqual(['/exa/search']);
  });

  test.each(['perplexity', 'dashscope'] as const)('%s cannot turn unsourced generated text into grounded evidence', async provider => {
    const host = loopback(() => provider === 'dashscope'
      ? sse({ type: 'response.completed', response: { status: 'completed', output: [
        { type: 'web_search_call', status: 'completed', action: { sources: [] } },
        { type: 'message', content: [{ text: 'Unsourced assertion' }] },
      ] } }) : Response.json({ choices: [{ message: { content: 'Unsourced assertion https://example.org/not-a-citation' } }] }));
    const error = await failure(new SearchPolicy(host.config).search({ query: fixture.query, provider }));
    expect(error.code).toBe(provider === 'perplexity' ? 'WEB_UNSOURCED_ANSWER' : 'WEB_NO_SOURCES');
    expect(error.message).not.toContain('Unsourced assertion');
    expect(host.calls).toHaveLength(1);
  });

  test('per-call selection cannot replace a pin or promote a fallback-only route to primary', async () => {
    const host = loopback((_, call) => success(call.path));
    host.config.priority = ['exa'];
    host.config.fallback = ['perplexity'];
    for (const settings of [host.config, { ...host.config, provider: 'exa' as const }]) {
      const denied = await failure(new SearchPolicy(settings).search({ query: fixture.query, provider: 'perplexity', fallback: true }));
      expect(denied).toMatchObject({ code: 'WEB_PROVIDER_NOT_AUTHORIZED', selectedProvider: null, attempts: [] });
    }
    expect(host.calls).toEqual([]);
  });

  test('a failed dispatch remains visible when the only authorized fallback is disabled', async () => {
    const host = loopback(() => new Response('private provider detail', { status: 429 }));
    host.config.fallback = ['perplexity'];
    host.config.providers!.perplexity!.enabled = false;
    const [session] = await nativeSessions();
    const err = await failure(new SearchPolicy(host.config).search({ provider: 'exa', query: fixture.query, session }));
    expect(err).toMatchObject({ code: 'WEB_RATE_LIMITED', selectedProvider: 'exa', fallbackUsed: false,
      attempts: [{ provider: 'exa', dispatched: true, code: 'WEB_RATE_LIMITED', httpStatus: 429 },
        { provider: 'perplexity', dispatched: false, code: 'WEB_PROVIDER_NOT_AUTHORIZED' }],
      quota: { applied: true, used: 1 } });
    expect(err.message).not.toContain('private provider detail');
    expect(host.calls.map(call => call.path)).toEqual(['/exa/search']);
  });

  test('no-search narration and failed search items never satisfy grounding', async () => {
    const host = loopback(() => sse({ type: 'response.completed', response: { status: 'completed', output: [
      { type: 'web_search_call', status: 'failed', action: { sources: [{ url: 'https://example.org/fake' }] } },
      { type: 'message', content: [{ text: 'A model-only answer' }] },
    ] } }));
    const error = await failure(new SearchPolicy(host.config).search({ query: fixture.query, provider: 'dashscope' }));
    expect(error.code).toBe('WEB_NO_SEARCH_PERFORMED');
  });

  test.each(['exa', 'perplexity', 'dashscope'] as const)('%s rejects malformed wire data', async provider => {
    const host = loopback(() => new Response(provider === 'dashscope' ? 'data: not-json\n\n' : '{"invalid":',
      { headers: { 'content-type': provider === 'dashscope' ? 'text/event-stream' : 'application/json' } }));
    expect((await failure(new SearchPolicy(host.config).search({ query: fixture.query, provider }))).code).toBe('WEB_INVALID_RESPONSE');
  });

  test('ungrounded provider failure falls back transparently to actual search evidence', async () => {
    const host = loopback((_, call) => call.path.endsWith('/chat/completions')
      ? Response.json({ choices: [{ message: { content: 'No sources' } }] }) : success(call.path));
    host.config.fallback = ['exa'];
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'perplexity' });
    expect(result.selectedProvider).toBe('exa');
    expect(result.attempts[0]).toEqual({ provider: 'perplexity', status: 'failed', code: 'WEB_UNSOURCED_ANSWER', dispatched: true });
    expect(result.content).not.toContain('No sources');
    expect(result.grounded).toBe(true);
  });
});

describe('origin, cancellation, lifecycle boundaries', () => {
  test.each(['exa', 'perplexity', 'dashscope'] as const)('%s refuses redirects without forwarding credentials', async provider => {
    const sink = loopback(() => new Response('must not receive credentials'));
    const host = loopback(() => new Response(null, { status: 307, headers: { location: `${sink.server.url}stolen` } }));
    const error = await failure(new SearchPolicy(host.config).search({ query: fixture.query, provider }));
    expect(error.code).toBe('WEB_PROVIDER_ERROR');
    expect(sink.calls).toEqual([]);
    expect(host.calls).toHaveLength(1);
  });

  test('a provider key cannot be sent to another provider origin or arbitrary HTTP origin', async () => {
    for (const baseURL of ['https://api.perplexity.ai', 'http://api.exa.ai', 'https://api.exa.ai.evil.invalid',
      'https://user:secret@api.exa.ai', 'https://api.exa.ai?credential=secret', 'https://api.exa.ai:444', 'https://api.exa.ai/private']) {
      const policy = new SearchPolicy({ providers: { ...disabled, exa: { apiKey: 'exa-private', baseURL } } });
      const error = await failure(policy.search({ query: fixture.query, provider: 'exa' }));
      expect(error.code).toBe('WEB_INVALID_ENDPOINT');
      expect(error.message).not.toContain('secret');
      expect(error.message).not.toContain('exa-private');
    }
  });

  test('loopback opt-in never borrows environment or model-account credentials', async () => {
    const host = loopback((_, call) => success(call.path));
    const settings = host.config.providers!.exa!;
    const error = await failure(new SearchPolicy({ ...host.config,
      providers: { ...disabled, exa: { baseURL: settings.baseURL, apiKeyEnv: 'GXDE_TEST_LOCAL_REF' } },
    }).search({ query: fixture.query, provider: 'exa' }));
    expect(error.code).toBe('WEB_INVALID_ENDPOINT');
    const forbidden = await failure(new SearchPolicy({ ...host.config, allowLoopback: false })
      .search({ query: fixture.query, provider: 'exa' }));
    expect(forbidden.code).toBe('WEB_INVALID_ENDPOINT');
    expect(host.calls).toEqual([]);
  });

  test('neither a chat account nor conventional keys grant any unbound search route', async () => {
    const previous = process.env.DEEPSEEK_API_KEY;
    process.env.DEEPSEEK_API_KEY = 'only-for-chat';
    try {
      const config = { providers: { deepseek: { enabled: true } }, primaryAccount: {
        protocol: 'openai', baseURL: 'https://dashscope.aliyuncs.com/compatible-mode/v1', apiKey: 'only-for-chat' } };
      const policy = new SearchPolicy(config);
      expect(policy.available()).toBe(false);
      expect(await policy.ready()).toBe(false);
      const err = await failure(policy.search({ query: fixture.query }));
      expect(err.attempts.map(a => [a.provider, a.dispatched, a.code])).toEqual(
        ['dashscope', 'deepseek', 'exa', 'perplexity'].map(id => [id, false, 'WEB_PROVIDER_NOT_AUTHORIZED']));
    } finally {
      if (previous === undefined) delete process.env.DEEPSEEK_API_KEY; else process.env.DEEPSEEK_API_KEY = previous;
    }
  });

  test('an absent explicit reference cannot silently fall back to an inline search key', async () => {
    const policy = new SearchPolicy({ provider: 'dashscope', providers: { dashscope: {
      apiKeyEnv: 'GXDE_MISSING_' + crypto.randomUUID().replaceAll('-', ''), apiKey: 'old-inline-key' } } });
    expect(await policy.ready()).toBe(false);
    const error = await failure(policy.search({ query: fixture.query }));
    expect(error).toMatchObject({ code: 'WEB_PROVIDER_CREDENTIAL_MISSING', selectedProvider: null,
      attempts: [{ provider: 'dashscope', dispatched: false }] });
  });

  test('caller cancellation interrupts an in-flight body and never starts a fallback', async () => {
    const host = loopback(() => new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('{')); } }),
      { headers: { 'content-type': 'application/json' } }));
    host.config.fallback = ['perplexity'];
    const controller = new AbortController();
    const arrived = once(host.events, 'request');
    const errorPromise = failure(new SearchPolicy(host.config).search({ query: fixture.query, provider: 'exa' }, controller.signal));
    await arrived;
    controller.abort('caller-secret-reason');
    const error = await errorPromise;
    expect(error.code).toBe('WEB_ABORTED');
    expect(error.message).not.toContain('caller-secret-reason');
    expect(host.calls.map(call => call.path)).toEqual(['/exa/search']);
  });

  test('a provider deadline interrupts stalled response bodies and permits authorized failover', async () => {
    const host = loopback((_, call) => call.path.endsWith('/search')
      ? new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('{')); } }))
      : success(call.path));
    host.config.timeoutMs = 30;
    host.config.fallback = ['perplexity'];
    const result = await new SearchPolicy(host.config).search({ query: fixture.query, provider: 'exa' });
    expect(result.attempts[0]!.code).toBe('WEB_TIMEOUT');
    expect(result.selectedProvider).toBe('perplexity');
  });

  test('pre-cancellation and invalid input send no request', async () => {
    const host = loopback((_, call) => success(call.path));
    const policy = new SearchPolicy(host.config);
    const controller = new AbortController();
    controller.abort();
    expect((await failure(policy.search({ query: fixture.query }, controller.signal))).code).toBe('WEB_ABORTED');
    for (const request of [{ query: '' }, { query: 'a', maxResults: 0 }, { query: 'a', maxResults: 51 }]) {
      expect((await failure(policy.search(request))).code).toBe('WEB_INVALID_REQUEST');
    }
    expect(host.calls).toEqual([]);
  });

  test('real Cordis and WebRuntime expose native results and unload aborts work and unregisters the provider', async () => {
    const host = loopback((_, call) => success(call.path));
    const ctx = new Context();
    cleanups.push(() => ctx.fiber.dispose());
    await ctx.plugin(WebRuntime, { searchProvider: plugin.providerId });
    const fork = await ctx.plugin(plugin, { ...host.config, provider: 'exa' });
    const policy = ctx.get('gxdeSearchPolicy')!;
    const web = ctx.get('web')!;
    // Local policy fields are not DSH WebSearchRequest fields. The public seam must not honor them.
    const [foreignSession] = await nativeSessions();
    for (const extended of [{ provider: 'perplexity' }, { session: foreignSession }, { fallback: true }]) {
      await expect(web.search({ query: fixture.query, ...extended })).rejects.toMatchObject({ code: 'WEB_INVALID_REQUEST' });
    }
    expect(host.calls).toEqual([]);
    await expect(policy.search({ query: fixture.query, provider: 'exa', session: foreignSession })).rejects.toMatchObject({ code: 'WEB_INVALID_REQUEST' });
    expect(host.calls).toEqual([]);
    const result = await web.search({ query: fixture.query });
    expect(result.sources).toEqual(fixture.nativeResult.sources);
    expect(result.truncated).toBe(fixture.nativeResult.truncated);
    expect(Object.keys(result).sort()).toEqual(['content', 'sources', 'truncated']);
    expect(result.content).toContain('requested=exa; selected=exa');
    expect(await web.searchReady()).toBe(true);
    await fork.dispose();
    expect(ctx.get('gxdeSearchPolicy')).toBeUndefined();
    expect((await failure(policy.search({ query: fixture.query }))).code).toBe('WEB_ABORTED');
    await expect(web.search({ query: fixture.query })).rejects.toMatchObject({ code: 'WEB_PROVIDER_CONFIGURED_MISSING' });
  });

  test('plugin disposal cancels outstanding network work, not just subsequent calls', async () => {
    const host = loopback(() => new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('{')); } })));
    const ctx = new Context();
    cleanups.push(() => ctx.fiber.dispose());
    const fork = await ctx.plugin(plugin, host.config);
    const arrived = once(host.events, 'request');
    const pending = failure(ctx.get('gxdeSearchPolicy')!.search({ query: fixture.query, provider: 'exa' }));
    await arrived;
    await fork.dispose();
    expect((await pending).code).toBe('WEB_ABORTED');
    expect(host.calls).toHaveLength(1);
  });
});

describe('native DeepSeek and Gemini grounded pathways', () => {
  test('DeepSeek uses native Messages search tools and joins citation excerpts by URL', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: grounding.query, provider: 'deepseek' });
    const call = host.calls[0]!;
    expect(call.path).toBe('/deepseek/anthropic/v1/messages');
    expect(call.headers.get('authorization')).toBe('Bearer deepseek-test-key');
    expect(call.headers.get('x-api-key')).toBe('deepseek-test-key');
    expect(call.headers.get('anthropic-version')).toBe('2023-06-01');
    expect(call.headers.get('x-goog-api-key')).toBeNull();
    expect(call.body).toEqual({ model: 'deepseek-v4-flash', max_tokens: 4096,
      messages: [{ role: 'user', content: [{ type: 'text', text: `Perform a web search for the query: ${grounding.query}` }] }],
      tools: [{ type: 'web_search_20250305', name: 'web_search', max_uses: 5 }], thinking: { type: 'disabled' } });
    expect(result.sources).toEqual(grounding.deepseekSources);
    expect(result.citations).toEqual([{ url: 'https://example.net/docs', citedText: 'Independent credentials are documented.' }]);
    expect(result.answerText).toBeUndefined();
    expect(result.content).not.toContain('Do not substitute');
    expect(result.requestedProvider).toBe('deepseek');
    expect(result.selectedProvider).toBe('deepseek');
    expect(result.searchCount).toBe(1);
    expect(host.calls).toHaveLength(1);
  });

  test('Gemini uses googleSearch, real web grounding chunks, and per-Part UTF-8 support offsets', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: grounding.query, provider: 'gemini' });
    const call = host.calls[0]!;
    expect(call.path).toBe('/gemini/v1beta/models/gemini-2.5-flash:generateContent');
    expect(new URL(call.url).search).toBe('');
    expect(call.headers.get('x-goog-api-key')).toBe('gemini-test-key');
    expect(call.headers.get('authorization')).toBeNull();
    expect(call.headers.get('x-api-key')).toBeNull();
    expect(call.body).toMatchObject({ contents: [{ role: 'user', parts: [{ text: grounding.query }] }], tools: [{ googleSearch: {} }] });
    expect(result.answerText).toBe(grounding.geminiAnswer);
    expect(result.citations).toEqual(grounding.geminiCitations);
    expect(result.content).toContain('中文𠀀事实[3]。');
    expect(result.content).toContain('[3] https://example.net/docs');
    expect(result.content).not.toContain('Private reasoning');
    expect(result.sources.map(source => source.url)).toEqual(['https://example.org/release', 'https://example.net/docs']);
    expect(result.executedQueries).toEqual([grounding.query]);
    expect(result.searchCount).toBe(1);
    expect(result.partial).toBe(false);
  });

  test('Google result bounds never attach a missing citation to a remaining source', async () => {
    const host = loopback((_, call) => success(call.path));
    const result = await new SearchPolicy(host.config).search({ query: grounding.query, provider: 'gemini', maxResults: 1 });
    expect(result.answerText).toBeUndefined();
    expect(result.citations).toEqual([{ url: 'https://example.org/release', marker: 1 }]);
    expect(result.partial).toBe(true);
    expect(result.truncated).toBe(true);
    expect(result.content).not.toContain('事实[3]');
  });

  test.each(['deepseek', 'gemini'] as const)('%s requires its own native search evidence, not prose URLs', async provider => {
    const host = loopback(() => Response.json(provider === 'deepseek'
      ? { content: [{ type: 'text', text: 'https://example.org/not-search', citations: [{ url: 'https://example.org/not-search' }] }] }
      : { candidates: [{ finishReason: 'STOP', content: { parts: [{ text: 'https://example.org/not-search' }] },
        groundingMetadata: { groundingChunks: [{ retrievedContext: { uri: 'https://example.org/not-google-web' } },
          { web: { uri: 'data:invalid' } }] } }] }));
    const error = await failure(new SearchPolicy(host.config).search({ query: grounding.query, provider }));
    expect(error.code).toBe(provider === 'deepseek' ? 'WEB_NO_SEARCH_PERFORMED' : 'WEB_NO_SOURCES');
    expect(host.calls).toHaveLength(1);
  });

  test('DeepSeek server-tool errors cannot masquerade as native search results', async () => {
    const host = loopback(() => Response.json({ content: [{ type: 'web_search_tool_result',
      content: { type: 'web_search_tool_result_error', error_code: 'max_uses_exceeded' } }] }));
    expect((await failure(new SearchPolicy(host.config).search({ query: grounding.query, provider: 'deepseek' }))).code).toBe('WEB_PROVIDER_ERROR');
  });

  test('Google token-limit evidence is partial; blocked candidates are errors', async () => {
    let finishReason = 'MAX_TOKENS';
    const host = loopback(() => Response.json({ candidates: [{ ...grounding.gemini.candidates[0], finishReason }] }));
    const policy = new SearchPolicy(host.config);
    const result = await policy.search({ query: grounding.query, provider: 'gemini' });
    expect(result.partial).toBe(true);
    expect(result.partialNote).toContain('did not report normal completion');
    finishReason = 'SAFETY';
    expect((await failure(policy.search({ query: grounding.query, provider: 'gemini' }))).code).toBe('WEB_PROVIDER_ERROR');
  });

  test('Gemini is explicit-only by default even with a locally bound search key', async () => {
    const host = loopback((_, call) => success(call.path));
    Object.assign(host.config.providers!, disabled, { deepseek: { enabled: false } });
    const policy = new SearchPolicy(host.config);
    expect((await failure(policy.search({ query: grounding.query }))).code).toBe('WEB_PROVIDER_NOT_AUTHORIZED');
    expect(host.calls).toEqual([]);
    expect((await policy.search({ query: grounding.query, provider: 'gemini' })).selectedProvider).toBe('gemini');
  });

  test.each(['deepseek', 'gemini'] as const)('%s fails over only by explicit authorization with provider-specific credentials', async provider => {
    const host = loopback((_, call) => call.path.endsWith('/search') ? success(call.path) : new Response('private upstream body', { status: 429 }));
    const policy = new SearchPolicy(host.config);
    expect((await failure(policy.search({ query: grounding.query, provider }))).code).toBe('WEB_RATE_LIMITED');
    expect(host.calls).toHaveLength(1);
    host.config.fallback = ['exa'];
    const result = await policy.search({ query: grounding.query, provider });
    expect(result.requestedProvider).toBe(provider);
    expect(result.selectedProvider).toBe('exa');
    expect(result.fallbackUsed).toBe(true);
    expect(result.attempts[0]).toEqual({ provider, status: 'failed', code: 'WEB_RATE_LIMITED', httpStatus: 429, dispatched: true });
    const fallbackCall = host.calls[2]!;
    expect(fallbackCall.headers.get('x-api-key')).toBe('exa-test-key');
    expect(fallbackCall.headers.get('x-goog-api-key')).toBeNull();
    expect(fallbackCall.headers.get('authorization')).toBeNull();
    expect(result.content).not.toContain('private upstream body');
  });

  test.each(['deepseek', 'gemini'] as const)('%s blocks redirects and foreign origins', async provider => {
    const sink = loopback(() => new Response('must not receive request'));
    const host = loopback(() => new Response(null, { status: 307, headers: { location: `${sink.server.url}stolen` } }));
    expect((await failure(new SearchPolicy(host.config).search({ query: grounding.query, provider }))).code).toBe('WEB_PROVIDER_ERROR');
    expect(sink.calls).toEqual([]);
    host.config.providers![provider]!.baseURL = provider === 'gemini' ? 'https://api.deepseek.com/anthropic/v1' : 'https://generativelanguage.googleapis.com/v1beta';
    expect((await failure(new SearchPolicy(host.config).search({ query: grounding.query, provider }))).code).toBe('WEB_INVALID_ENDPOINT');
    expect(host.calls).toHaveLength(1);
  });

  test('a Google model name cannot rewrite endpoint paths or carry a credential query', async () => {
    const host = loopback((_, call) => success(call.path));
    host.config.providers!.gemini!.model = '../other:generateContent?key=do-not-leak';
    const error = await failure(new SearchPolicy(host.config).search({ query: grounding.query, provider: 'gemini' }));
    expect(error.code).toBe('WEB_INVALID_CONFIG');
    expect(error.message).not.toContain('do-not-leak');
    expect(host.calls).toEqual([]);
  });

  test.each(['deepseek', 'gemini'] as const)('%s interrupts a stalled response on caller cancellation without failover', async provider => {
    const host = loopback(() => new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('{')); } })));
    host.config.fallback = ['exa'];
    const controller = new AbortController();
    const arrived = once(host.events, 'request');
    const pending = failure(new SearchPolicy(host.config).search({ query: grounding.query, provider }, controller.signal));
    await arrived;
    controller.abort();
    expect((await pending).code).toBe('WEB_ABORTED');
    expect(host.calls).toHaveLength(1);
  });

  test('the native WebRuntime can select Google grounding without any new request/result wire', async () => {
    const host = loopback((_, call) => success(call.path));
    const ctx = new Context();
    cleanups.push(() => ctx.fiber.dispose());
    await ctx.plugin(WebRuntime, { searchProvider: plugin.providerId });
    await ctx.plugin(plugin, { ...host.config, provider: 'gemini' });
    const result = await ctx.get('web')!.search({ query: grounding.query });
    expect(Object.keys(result).sort()).toEqual(['content', 'sources', 'truncated']);
    expect(result.sources.map(source => source.url)).toEqual(['https://example.org/release', 'https://example.net/docs']);
    expect(result.content).toContain('requested=gemini; selected=gemini');
    expect(result.content).toContain('事实[3]');
  });
});

async function nativeSessions() {
  const ctx = new Context();
  cleanups.push(() => ctx.fiber.dispose());
  await ctx.plugin(SessionStore);
  const store = ctx.get('sessions')!;
  return [store.create(), store.create()] as const;
}

describe('quotas attributed to actual native Sessions', () => {
  test('concurrent searches cannot overspend one session or consume another session budget', async () => {
    const [first, second] = await nativeSessions();
    const host = loopback((_, call) => success(call.path));
    host.config.maxRequestsPerSession = 1;
    const policy = new SearchPolicy(host.config);
    const results = await Promise.allSettled([
      policy.search({ query: grounding.query, provider: 'gemini', session: first }),
      policy.search({ query: grounding.query, provider: 'deepseek', session: first }),
    ]);
    expect(results.filter(result => result.status === 'fulfilled')).toHaveLength(1);
    const rejected = results.find(result => result.status === 'rejected') as PromiseRejectedResult;
    expect(rejected.reason.code).toBe('WEB_SEARCH_QUOTA_EXCEEDED');
    expect(host.calls).toHaveLength(1);
    const result = await policy.search({ query: grounding.query, provider: 'exa', session: second });
    expect(result.quota).toEqual({ applied: true, limit: 1, used: 1, remaining: 0 });
    expect(host.calls).toHaveLength(2);
    expect(JSON.stringify(host.calls.map(call => call.body))).not.toContain(first.id);
    expect(JSON.stringify(host.calls.map(call => call.body))).not.toContain(second.id);
  });

  test('each actual failover dispatch consumes quota and exhaustion prevents another disclosure', async () => {
    const [first, second] = await nativeSessions();
    const host = loopback((_, call) => call.path.endsWith('/search') ? success(call.path) : Response.json({ candidates: [{ finishReason: 'STOP' }] }));
    host.config.fallback = ['exa'];
    host.config.maxRequestsPerSession = 1;
    const policy = new SearchPolicy(host.config);
    const error = await failure(policy.search({ query: grounding.query, provider: 'gemini', session: first }));
    expect(error.code).toBe('WEB_SEARCH_QUOTA_EXCEEDED');
    expect(error.attempts).toEqual([
      { provider: 'gemini', status: 'failed', code: 'WEB_NO_SOURCES', dispatched: true },
      { provider: 'exa', status: 'unavailable', code: 'WEB_SEARCH_QUOTA_EXCEEDED', dispatched: false },
    ]);
    expect(host.calls).toHaveLength(1);
    host.config.maxRequestsPerSession = 2;
    const result = await policy.search({ query: grounding.query, provider: 'gemini', session: second });
    expect(result.selectedProvider).toBe('exa');
    expect(result.quota).toEqual({ applied: true, limit: 2, used: 2, remaining: 0 });
    expect(result.content).toContain('Session quota: 2/2');
    expect(host.calls).toHaveLength(3);
  });

  test('missing credentials and pre-cancellation do not spend a provider request', async () => {
    const [session] = await nativeSessions();
    const host = loopback((_, call) => success(call.path));
    host.config.maxRequestsPerSession = 1;
    host.config.providers!.gemini!.enabled = false;
    const policy = new SearchPolicy(host.config);
    expect((await failure(policy.search({ query: grounding.query, provider: 'gemini', session }))).code).toBe('WEB_PROVIDER_NOT_AUTHORIZED');
    host.config.providers!.gemini!.enabled = true;
    const controller = new AbortController();
    controller.abort();
    expect((await failure(policy.search({ query: grounding.query, provider: 'gemini', session }, controller.signal))).code).toBe('WEB_ABORTED');
    const result = await policy.search({ query: grounding.query, provider: 'gemini', session });
    expect(result.quota).toEqual({ applied: true, limit: 1, used: 1, remaining: 0 });
    expect(host.calls).toHaveLength(1);
  });

  test('a cancelled dispatched request stays charged to its session', async () => {
    const [session] = await nativeSessions();
    const host = loopback(() => new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode('{')); } })));
    host.config.maxRequestsPerSession = 1;
    const policy = new SearchPolicy(host.config);
    const controller = new AbortController();
    const arrived = once(host.events, 'request');
    const pending = failure(policy.search({ query: grounding.query, provider: 'deepseek', session }, controller.signal));
    await arrived;
    controller.abort();
    expect((await pending).code).toBe('WEB_ABORTED');
    expect((await failure(policy.search({ query: grounding.query, provider: 'exa', session }))).code).toBe('WEB_SEARCH_QUOTA_EXCEEDED');
    expect(host.calls).toHaveLength(1);
  });

  test('agentless calls explicitly report an unapplied quota rather than sharing a fabricated session', async () => {
    const host = loopback((_, call) => success(call.path));
    host.config.maxRequestsPerSession = 1;
    const policy = new SearchPolicy(host.config);
    for (const provider of ['deepseek', 'gemini'] as const) {
      const result = await policy.search({ query: grounding.query, provider });
      expect(result.quota).toEqual({ applied: false, limit: 1 });
      expect(result.content).toContain('Session quota not applied');
    }
    expect(host.calls).toHaveLength(2);
  });
});
