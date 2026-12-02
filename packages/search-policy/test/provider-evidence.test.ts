import { afterEach, describe, expect, test } from 'bun:test';
import { serve } from 'bun';
import { SearchPolicy, SearchPolicyError, type Config } from '../src/index.js';

type Provider = 'exa' | 'perplexity';
interface Call { method: string; path: string; headers: Headers; body: Record<string, unknown> }
const providers: Provider[] = ['exa', 'perplexity'];
const sourceA = 'https://evidence.invalid/a';
const sourceB = 'https://evidence.invalid/b';
const otherSource = 'https://evidence.invalid/citation-only';
const astral = '\u{10400}';
const cleanups: (() => void)[] = [];

afterEach(() => {
  for (const cleanup of cleanups.splice(0).reverse()) cleanup();
});

function loopback(reply: (call: Call) => Response) {
  const calls: Call[] = [];
  const server = serve({
    hostname: '127.0.0.1', port: 0,
    async fetch(request) {
      const call = { method: request.method, path: new URL(request.url).pathname, headers: request.headers,
        body: request.method === 'POST' ? await request.json() as Record<string, unknown> : {} };
      calls.push(call);
      return reply(call);
    },
  });
  cleanups.push(() => { server.stop(true); });
  const config: Config = {
    allowLoopback: true,
    providers: {
      exa: { baseURL: `${server.url}exa`, apiKey: 'exa-evidence-test-key' },
      perplexity: { baseURL: `${server.url}perplexity`, apiKey: 'perplexity-evidence-test-key' },
      dashscope: { enabled: false }, deepseek: { enabled: false }, gemini: { enabled: false },
    },
    timeoutMs: 1000,
  };
  return { calls, config, server };
}

async function search(provider: Provider, data: unknown, maxResults = 50) {
  const host = loopback(() => Response.json(data));
  const result = await new SearchPolicy(host.config).search({ provider, query: 'bounded provider evidence', maxResults });
  return { host, result };
}

async function failure(promise: Promise<unknown>): Promise<SearchPolicyError> {
  try { await promise; } catch (error) {
    expect(error).toBeInstanceOf(SearchPolicyError);
    return error as SearchPolicyError;
  }
  throw new Error('Expected the provider search to fail');
}

function answer(content: string) {
  return [{ message: { content } }];
}

describe('Exa source evidence', () => {
  test('keeps metadata attached to its URL and sends only the requested search', async () => {
    const host = loopback(() => Response.json({ results: [
      { url: `${host.server.url}source/a`, title: 'First source', snippet: 'A snippet', highlights: ['Not the snippet'], text: 'A summary' },
      { url: `${host.server.url}source/a`, title: 'Duplicate must not replace metadata' },
      { url: `${host.server.url}source/b`, title: 'Second source', highlights: ['First highlight', 'Second highlight'], summary: 'B summary' },
    ] }));
    const query = 'An exact query, not an instruction to open a result';
    const result = await new SearchPolicy(host.config).search({ provider: 'exa', query, maxResults: 50 });
    expect(result.sources).toEqual([
      { url: `${host.server.url}source/a`, title: 'First source', snippet: 'A snippet', summary: 'A summary' },
      { url: `${host.server.url}source/b`, title: 'Second source', snippet: 'First highlight\nSecond highlight', summary: 'B summary' },
    ]);
    expect(result.answerText).toBeUndefined();
    expect(result.truncated).toBe(false);
    expect(host.calls.map(call => [call.method, call.path])).toEqual([['POST', '/exa/search']]);
    expect(host.calls[0]!.headers.get('x-api-key')).toBe('exa-evidence-test-key');
    expect(host.calls[0]!.headers.get('authorization')).toBeNull();
    expect(host.calls[0]!.headers.get('cookie')).toBeNull();
    expect(host.calls[0]!.body).toEqual({ query, numResults: 10, contents: { highlights: { highlightsPerUrl: 2 } } });
  });

  test('caps an oversized response at ten sources as well as capping numResults', async () => {
    const results = Array.from({ length: 11 }, (_, index) => ({ url: `https://evidence.invalid/${index}`, title: `Source ${index}` }));
    const { host, result } = await search('exa', { results });
    expect(result.sources).toEqual(results.slice(0, 10));
    expect(result.truncated).toBe(true);
    expect(host.calls[0]!.body.numResults).toBe(10);
  });

  test('uses the smaller requested result count without changing source metadata', async () => {
    const results = [{ url: sourceA, snippet: 'A' }, { url: sourceB, snippet: 'B' }];
    const { host, result } = await search('exa', { results }, 1);
    expect(result.sources).toEqual([results[0]!]);
    expect(result.truncated).toBe(true);
    expect(host.calls[0]!.body.numResults).toBe(1);
  });
});

describe('Perplexity source selection and original citation markers', () => {
  test('does not union unused citation-only origins into valid structured results or discard a valid answer', async () => {
    const content = 'B supports one fact [1], while A supports another [3].';
    const { host, result } = await search('perplexity', {
      search_results: [{ url: sourceA, title: 'A', snippet: 'A evidence' }, { url: sourceB, title: 'B', date: '2026-12-02' }],
      citations: [sourceB, 'javascript:invalid', sourceA, otherSource], choices: answer(content),
    });
    expect(result.sources).toEqual([
      { url: sourceA, title: 'A', snippet: 'A evidence' }, { url: sourceB, title: 'B', publishedAt: '2026-12-02' },
    ]);
    expect(result.citations).toEqual([{ marker: 1, url: sourceB }, { marker: 3, url: sourceA }]);
    expect(result.answerText).toBe(content);
    expect(result.partial).toBe(false);
    expect(result.content).not.toContain(otherSource);
    expect(host.calls.map(call => call.path)).toEqual(['/perplexity/chat/completions']);
    expect(host.calls[0]!.headers.get('authorization')).toBe('Bearer perplexity-evidence-test-key');
    expect(host.calls[0]!.headers.get('x-api-key')).toBeNull();
    expect(host.calls[0]!.headers.get('cookie')).toBeNull();
    expect(host.calls[0]!.body).toEqual({ model: 'sonar', messages: [{ role: 'user', content: 'bounded provider evidence' }] });
  });

  test.each(['An unretained origin [2].', 'An unknown marker [99].', 'A grouped unmatched marker [1, 2].'])('%s omits unprovable prose', async content => {
    const { result } = await search('perplexity', {
      search_results: [{ url: sourceA }], citations: [sourceA, otherSource], choices: answer(content),
    });
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual([{ marker: 1, url: sourceA }]);
    expect(result.answerText).toBeUndefined();
    expect(result.partial).toBe(true);
    expect(result.content).not.toContain(content);
    expect(result.partialNote).toContain('answer omitted');
  });

  test('preserves duplicate URL markers and first structured metadata without renumbering gaps', async () => {
    const content = 'Two original references to A [1][2], then B [4].';
    const { result } = await search('perplexity', {
      search_results: [{ url: sourceB, title: 'B' }, { url: sourceA, title: 'First A' }, { url: sourceA, title: 'Duplicate A' }],
      citations: [sourceA, sourceA, 'data:invalid', sourceB], choices: answer(content),
    });
    expect(result.sources).toEqual([{ url: sourceB, title: 'B' }, { url: sourceA, title: 'First A' }]);
    expect(result.citations).toEqual([{ marker: 1, url: sourceA }, { marker: 2, url: sourceA }, { marker: 4, url: sourceB }]);
    expect(result.answerText).toBe(content);
  });

  test('uses valid URL-only citations only when no structured results are usable', async () => {
    const content = 'A [2][3] and B [5] have original citation positions.';
    const { result } = await search('perplexity', {
      search_results: [{ url: 'javascript:invalid', title: 'Must not migrate to another URL' }],
      citations: ['data:invalid', sourceA, sourceA, 'https://user:secret@evidence.invalid/private', sourceB],
      choices: answer(content),
    });
    expect(result.sources).toEqual([{ url: sourceA }, { url: sourceB }]);
    expect(result.citations).toEqual([{ marker: 2, url: sourceA }, { marker: 3, url: sourceA }, { marker: 5, url: sourceB }]);
    expect(result.answerText).toBe(content);
  });

  test('accepts a citation-only response without invented source metadata', async () => {
    const { result } = await search('perplexity', { citations: [sourceA], choices: answer('A source [1].') });
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual([{ marker: 1, url: sourceA }]);
    expect(result.answerText).toBe('A source [1].');
  });

  test('does not invent marker indices from structured result rank', async () => {
    const { result } = await search('perplexity', { search_results: [{ url: sourceA }], choices: answer('Unsupported numbering [1].') });
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual([]);
    expect(result.answerText).toBeUndefined();
    expect(result.partial).toBe(true);
  });

  test.each([
    ['References removed evidence [1][3].', undefined, true],
    ['References only retained evidence [3].', 'References only retained evidence [3].', false],
  ] as const)('result count limit: %s', async (content, retainedAnswer, partial) => {
    const { result } = await search('perplexity', {
      search_results: [{ url: sourceA }, { url: sourceB }], citations: [sourceB, 'data:invalid', sourceA], choices: answer(content),
    }, 1);
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual([{ marker: 3, url: sourceA }]);
    expect(result.answerText).toBe(retainedAnswer);
    expect(result.partial).toBe(partial);
    expect(result.truncated).toBe(true);
  });
});

describe('empty, unsourced and malformed responses remain distinct', () => {
  const emptyCases: [Provider, unknown][] = [
    ['exa', { results: [] }],
    ['perplexity', { search_results: [] }],
    ['perplexity', { citations: [] }],
    ['perplexity', { search_results: [], citations: [], choices: [] }],
    ['perplexity', { search_results: [], citations: [], choices: answer(' \n\t ') }],
  ];
  test.each(emptyCases)('%s explicit empty evidence is not a fabricated sourced answer (%j)', async (provider, data) => {
    const { host, result } = await search(provider, data);
    expect(result.sources).toEqual([]);
    expect(result.citations).toEqual([]);
    expect(result.answerText).toBeUndefined();
    expect(result.searchCount).toBe(1);
    expect(result.grounded).toBe(false);
    expect(result.outcome).toBe('empty');
    expect(result.partial).toBe(false);
    expect(result.truncated).toBe(false);
    expect(host.calls).toHaveLength(1);
  });

  test.each([
    { choices: answer(`An answer with a prose URL ${sourceA}, not structured evidence.`) },
    { search_results: [], citations: [], choices: answer('An answer without sources.') },
    { search_results: [{ url: 'data:invalid' }], citations: ['javascript:invalid'], choices: answer('An answer with invalid sources [1].') },
  ])('Perplexity prose without usable sources is withheld (%j)', async data => {
    const host = loopback(() => Response.json(data));
    const error = await failure(new SearchPolicy(host.config).search({ provider: 'perplexity', query: 'unsourced' }));
    expect(error.code).toBe('WEB_UNSOURCED_ANSWER');
    expect(error.message).not.toContain('An answer');
    expect(JSON.stringify(error)).not.toContain(sourceA);
    expect(host.calls).toHaveLength(1);
  });

  const failures: [Provider, unknown, string][] = [
    ['exa', {}, 'WEB_INVALID_RESPONSE'],
    ['exa', { results: null }, 'WEB_INVALID_RESPONSE'],
    ['exa', { results: {} }, 'WEB_INVALID_RESPONSE'],
    ['exa', { results: '[]' }, 'WEB_INVALID_RESPONSE'],
    ['exa', { results: [null, { url: 'javascript:invalid' }, { url: 'https://user:secret@evidence.invalid/private' }] }, 'WEB_NO_SOURCES'],
    ['perplexity', {}, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { choices: [] }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: {} }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { citations: null }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: [], citations: '[]' }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: [], choices: {} }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: [], choices: [{ message: { content: {} } }] }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: [], choices: [null] }, 'WEB_INVALID_RESPONSE'],
    ['perplexity', { search_results: [{ url: 'data:invalid' }], citations: [] }, 'WEB_NO_SOURCES'],
    ['perplexity', { search_results: [], citations: ['javascript:invalid'] }, 'WEB_NO_SOURCES'],
    ['perplexity', { citations: [{ url: sourceA }] }, 'WEB_NO_SOURCES'],
  ];
  test.each(failures)('%s rejects invalid evidence (%j) with %s', async (provider, data, code) => {
    const host = loopback(() => Response.json(data));
    const error = await failure(new SearchPolicy(host.config).search({ provider, query: 'invalid evidence' }));
    expect(error.code).toBe(code);
    expect(host.calls).toHaveLength(1);
  });
});

describe('provider and transport errors never become evidence', () => {
  for (const provider of providers) {
    test.each([
      { error: 'sensitive-upstream-body' },
      { error: { message: 'sensitive-upstream-body', code: 'rate_limit_exceeded' } },
      { errors: [{ message: 'sensitive-upstream-body' }] },
      { success: false, message: 'sensitive-upstream-body' },
      { status: 'error', message: 'sensitive-upstream-body' },
      { type: 'error', message: 'sensitive-upstream-body' },
      { statusCode: 503, message: 'sensitive-upstream-body' },
    ])(`${provider} rejects HTTP 200 error envelopes even with apparent sources (%j)`, async envelope => {
      const data = provider === 'exa' ? { results: [{ url: sourceA }], ...envelope }
        : { search_results: [{ url: sourceA }], citations: [sourceA], choices: answer('sensitive-upstream-body [1]'), ...envelope };
      const host = loopback(() => Response.json(data));
      const error = await failure(new SearchPolicy(host.config).search({ provider, query: 'provider error' }));
      expect(error.code).toBe('WEB_PROVIDER_ERROR');
      expect(error.message).not.toContain('sensitive-upstream-body');
      expect(JSON.stringify(error)).not.toContain('sensitive-upstream-body');
      expect(host.calls).toHaveLength(1);
    });

    test.each([[429, 'WEB_RATE_LIMITED'], [503, 'WEB_HTTP_ERROR']] as const)(`${provider} HTTP %s preserves its status without exposing the body`, async (status, code) => {
      const host = loopback(() => Response.json({ results: [{ url: sourceA }], search_results: [{ url: sourceA }], error: 'sensitive-upstream-body' }, { status }));
      const error = await failure(new SearchPolicy(host.config).search({ provider, query: 'HTTP error' }));
      expect(error.code).toBe(code);
      expect(error.attempts.at(-1)).toMatchObject({ provider, code, httpStatus: status });
      expect(error.message).not.toContain('sensitive-upstream-body');
      expect(JSON.stringify(error)).not.toContain(sourceA);
      expect(host.calls).toHaveLength(1);
    });

    test.each(['{"broken":', '[]', 'null'])(`${provider} rejects malformed JSON or non-object bodies (%s)`, async body => {
      const host = loopback(() => new Response(body, { headers: { 'content-type': 'application/json' } }));
      const error = await failure(new SearchPolicy(host.config).search({ provider, query: 'malformed' }));
      expect(error.code).toBe('WEB_INVALID_RESPONSE');
    });
  }
});

describe('bounded untrusted evidence', () => {
  test.each(providers)('%s clips metadata without splitting UTF-16 surrogate pairs', async provider => {
    const rows = [
      { url: sourceA, title: 't'.repeat(255) + astral, snippet: 's'.repeat(2047) + astral,
        text: 'm'.repeat(4095) + astral, date: 'd'.repeat(63) + astral },
      { url: sourceB, highlights: ['h'.repeat(2047) + astral], summary: 'u'.repeat(4095) + astral },
    ];
    const { result } = await search(provider, provider === 'exa' ? { results: rows } : { search_results: rows });
    expect(result.sources).toEqual([
      { url: sourceA, title: 't'.repeat(255), snippet: 's'.repeat(2047), summary: 'm'.repeat(4095), publishedAt: 'd'.repeat(63) },
      { url: sourceB, snippet: 'h'.repeat(2047), summary: 'u'.repeat(4095) },
    ]);
    expect(result.truncated).toBe(true);
  });

  test('bounds highlight count as well as the combined snippet', async () => {
    const highlights = Array.from({ length: 51 }, (_, index) => `highlight ${index}`);
    const { result } = await search('exa', { results: [
      { url: sourceA, highlights }, { url: sourceB, highlights: ['x'.repeat(2047), astral] },
    ] });
    expect(result.sources).toEqual([
      { url: sourceA, snippet: highlights.slice(0, 50).join('\n') },
      { url: sourceB, snippet: 'x'.repeat(2047) + '\n' },
    ]);
    expect(result.truncated).toBe(true);
  });

  test.each(providers)('%s rejects oversized raw and normalized URLs instead of changing their identity', async provider => {
    const prefix = 'https://evidence.invalid/';
    const exactURL = prefix + 'a'.repeat(4096 - prefix.length);
    const rows = [
      { url: exactURL + 'suffix', title: 'Must not be shortened to the allowed URL' },
      { url: prefix + '\u00e9'.repeat(1000), title: 'Normalization exceeds the URL limit' },
      { url: exactURL, title: 'The exact original URL' },
    ];
    const { result } = await search(provider, provider === 'exa' ? { results: rows } : { search_results: rows });
    expect(result.sources).toEqual([{ url: exactURL, title: 'The exact original URL' }]);
    expect(result.truncated).toBe(true);
  });

  test('rejects an oversized citation URL without recovering it from answer prose', async () => {
    const oversized = sourceB + '/'.repeat(4096);
    const { result } = await search('perplexity', { citations: [sourceA, oversized], choices: answer('A [1] and omitted B [2].') });
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual([{ marker: 1, url: sourceA }]);
    expect(result.answerText).toBeUndefined();
    expect(result.partial).toBe(true);
    expect(result.truncated).toBe(true);
  });

  test('retains at most fifty Perplexity structured sources', async () => {
    const rows = Array.from({ length: 51 }, (_, index) => ({ url: `https://evidence.invalid/${index}` }));
    const { result } = await search('perplexity', { search_results: rows });
    expect(result.sources).toEqual(rows.slice(0, 50));
    expect(result.truncated).toBe(true);
  });

  test('limits citation positions without renumbering around invalid entries or retaining dangling prose', async () => {
    const { result } = await search('perplexity', {
      citations: ['javascript:invalid', ...Array.from({ length: 50 }, () => sourceA)], choices: answer('The last original citation [51].'),
    });
    expect(result.sources).toEqual([{ url: sourceA }]);
    expect(result.citations).toEqual(Array.from({ length: 49 }, (_, index) => ({ marker: index + 2, url: sourceA })));
    expect(result.answerText).toBeUndefined();
    expect(result.partial).toBe(true);
    expect(result.truncated).toBe(true);
  });

  test.each([
    ['x'.repeat(8191) + astral, 'x'.repeat(8191)],
    ['x'.repeat(8190) + '[1]', 'x'.repeat(8190)],
  ])('clips oversized answers without split characters or partial numeric markers', async (content, clipped) => {
    const { result } = await search('perplexity', { search_results: [{ url: sourceA }], citations: [sourceA], choices: answer(content) });
    expect(result.answerText).toBe(clipped);
    expect(result.partial).toBe(true);
    expect(result.partialNote).toContain('answer length limit');
    expect(result.truncated).toBe(true);
  });

  test('keeps the original two-million-byte response ceiling', async () => {
    const host = loopback(() => Response.json({ results: [], ignored: 'x'.repeat(2_000_000) }));
    const error = await failure(new SearchPolicy(host.config).search({ provider: 'exa', query: 'oversized response' }));
    expect(error.code).toBe('WEB_RESPONSE_TOO_LARGE');
    expect(host.calls).toHaveLength(1);
  });
});
