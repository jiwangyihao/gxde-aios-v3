// Owned synthetic Exa API responses, not an Exa implementation or MCP bridge.
// The caller supplies the real official native plugin and records raw results.
export const cases = [
  {
    query: 'exa-numbered-highlights',
    request: { query: 'exa-numbered-highlights', maxResults: 4 },
    response: {
      status: 200,
      headers: { 'content-type': 'application/json' },
      body: {
        requestId: 'synthetic-numbered-highlights',
        results: [
          {
            id: 'upstream-7',
            title: 'Second URL first',
            url: 'https://fixtures.invalid/b?key=a%20b#section-7',
            publishedDate: '2026-01-07T00:00:00.000Z',
            highlights: [' \t', '  [7] First retained highlight; cross-reference [2].  ', 'Not the selected highlight.'],
            text: 'Full text is not the native snippet.'
          },
          {
            id: 'upstream-2',
            title: 'First URL second',
            url: 'https://fixtures.invalid/a#section-2',
            highlights: ['[2] Second retained highlight.']
          },
          {
            id: 'upstream-9',
            title: 'Text-only row',
            url: 'https://fixtures.invalid/text-only',
            highlights: ['', '  '],
            text: '[9] Actual upstream full text, deliberately not a highlight.'
          }
        ]
      }
    },
    expected: {
      result: {
        sources: [
          {
            url: 'https://fixtures.invalid/b?key=a%20b#section-7',
            title: 'Second URL first',
            snippet: '  [7] First retained highlight; cross-reference [2].  ',
            publishedAt: '2026-01-07T00:00:00.000Z'
          },
          {
            url: 'https://fixtures.invalid/a#section-2',
            title: 'First URL second',
            snippet: '[2] Second retained highlight.'
          }
        ],
        truncated: false
      },
      requests: 1
    },
    limitation: 'Literal citation markers survive only inside snippets; no answer, full text, numbered source IDs, or dropped-row replacement is synthesized.'
  },
  {
    query: 'exa-text-only',
    request: { query: 'exa-text-only', maxResults: 4 },
    response: {
      status: 200,
      headers: { 'content-type': 'application/json' },
      body: {
        results: [{
          title: 'A full-text-only result',
          url: 'https://fixtures.invalid/full-text',
          text: '[11] Upstream text exists, but the native adapter requires highlights.'
        }]
      }
    },
    expected: { result: { sources: [], truncated: false }, requests: 1 },
    limitation: 'This is source-less success despite upstream text; retain this gap instead of adding a fallback.'
  },
  {
    query: 'exa-empty',
    request: { query: 'exa-empty', maxResults: 4 },
    response: {
      status: 200,
      headers: { 'content-type': 'application/json' },
      body: { results: [] }
    },
    expected: { result: { sources: [], truncated: false }, requests: 1 }
  },
  {
    query: 'exa-missing-results',
    request: { query: 'exa-missing-results', maxResults: 4 },
    response: {
      status: 200,
      headers: { 'content-type': 'application/json' },
      body: { requestId: 'synthetic-missing-results' }
    },
    expected: { result: { sources: [], truncated: false }, requests: 1 },
    limitation: 'The native adapter does not distinguish a missing results field from an empty list.'
  },
  {
    query: 'exa-429-json',
    request: { query: 'exa-429-json', maxResults: 4 },
    response: {
      status: 429,
      headers: { 'content-type': 'application/json', 'retry-after': '1' },
      body: { error: 'Synthetic Exa quota exhausted' }
    },
    expected: {
      error: { code: 'WEB_PROVIDER_ERROR', message: 'Synthetic Exa quota exhausted' },
      requests: 1
    },
    limitation: 'The error is not a successful empty result, but its message loses HTTP 429 and there is no separate HTTP status property. Retry-After does not cause a retry.'
  },
  {
    query: 'exa-429-text',
    request: { query: 'exa-429-text', maxResults: 4 },
    response: {
      status: 429,
      headers: { 'content-type': 'text/plain', 'retry-after': '1' },
      body: 'Synthetic non-JSON rate-limit response'
    },
    expected: {
      error: { code: 'WEB_PROVIDER_ERROR', message: 'Exa API error (HTTP 429)' },
      requests: 1
    },
    limitation: 'The status number survives only in the fallback error message; there is still no separate HTTP status property or retry.'
  }
];

// Serialize object bodies as JSON and string bodies verbatim at the receiver.
// Throw on unknown queries rather than disguising missing coverage as success.
export function respond(body, query = body.query) {
  const row = cases.find((candidate) => candidate.query === query);
  if (!row) throw new Error(`Unknown synthetic Exa query: ${query}`);
  return row.response;
}
