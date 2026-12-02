// Local Responses/SSE acceptance shapes; no model invocation or result-page access.
export default function cases({ providers, link, canary }) {
  const fixture = providers.dashscope.response;
  const search = { ...fixture.output[0], id: 'fixture-search' };
  const message = { ...fixture.output[1], id: 'fixture-answer' };
  const source = { url: search.action.sources[0].url, title: search.action.sources[0].title };
  const sources = [source];
  const answer = message.content.map(part => part.text ?? '').join('');
  const partialText = 'A partial finding from the committed search.';
  const partialNote = 'Partial search evidence: the DashScope response did not complete; do not present it as a complete answer.';
  const done = (item, output_index = 0) => ({ type: 'response.output_item.done', output_index, item });
  const terminal = (output, status = 'completed', extra = {}) => ({
    type: status === 'incomplete' ? 'response.incomplete' : 'response.completed',
    response: { status, output, usage: fixture.usage, ...extra },
  });
  const sourced = (contains = [answer], partial = false) => ({
    sources, contains: partial ? [...contains, partialNote] : contains, excludes: [canary], partial,
  });
  const failure = (code, httpStatus) => ({ code, ...(httpStatus ? { httpStatus } : {}), excludes: [canary] });
  const rejectedURL = link('dashscope-rejected-result');
  const failedSearch = {
    ...search, id: 'fixture-failed-search', status: 'failed',
    action: { query: 'An unexecuted fixture query', sources: [{ url: rejectedURL, title: canary }] },
  };
  const refusal = { ...message, content: [{ type: 'refusal', refusal: canary }] };
  const reusedSearch = { ...search, action: { ...search.action,
    queries: [...search.action.queries, 'GXDE search policy documentation'],
  } };
  const docsURL = link('dashscope-provider-docs');
  const credentialURL = new URL(link('dashscope-credential-result'));
  credentialURL.username = 'fixture';
  credentialURL.password = 'fixture';
  const metadataSource = { ...source, snippet: 'A provider-supplied search excerpt.',
    text: 'A provider-supplied summary, not a fetched page.', publishedDate: '2026-12-01' };
  const docsSource = { url: docsURL, title: 'Provider documentation', date: '2026-11-30' };
  const metadataText = 'Search 🔎 supports providers.';
  const metadataMessage = { ...message, content: [{ type: 'output_text', text: metadataText, annotations: [
    { type: 'url_citation', url: source.url, title: source.title, start_index: 0, end_index: metadataText.length },
  ] }] };

  return [
    {
      id: 'dashscope-completed-reuse', query: providers.query, replay: true,
      response: { events: [done(reusedSearch), done(message, 1), terminal([reusedSearch, message], 'completed', {
        usage: { x_tools: { web_search: { count: 7 } } },
      })] },
      // Provider query/billing counts are not HTTP dispatches or native presentation reads.
      expect: { ...sourced(), excludes: [canary, `${answer}\n${answer}`] },
    },
    {
      id: 'dashscope-source-fields-and-duplicates',
      response: { events: [terminal([{ ...search, action: { query: providers.query, sources: [
        metadataSource, { ...source, title: canary }, docsSource,
        { url: 'javascript:invalid', title: canary }, { url: credentialURL.href, title: canary },
      ] } }, metadataMessage])] },
      expect: { sources: [
        { ...source, snippet: metadataSource.snippet, summary: metadataSource.text, publishedAt: metadataSource.publishedDate },
        { url: docsURL, title: docsSource.title, publishedAt: docsSource.date },
      ], contains: [metadataText], excludes: [canary, credentialURL.href, 'javascript:invalid'] },
    },
    {
      id: 'dashscope-interrupted-after-committed-search',
      response: { events: [done(search), { type: 'response.output_text.delta', delta: partialText }] },
      expect: sourced([partialText], true),
    },
    {
      id: 'dashscope-stalled-before-committed-search',
      response: { events: [
        { type: 'response.output_item.added', output_index: 0, item: { ...search, status: 'in_progress' } },
        { type: 'response.output_text.delta', delta: canary },
      ], holdOpen: true },
      expect: failure('WEB_TIMEOUT'),
    },
    {
      id: 'dashscope-stalled-without-committed-source',
      response: { events: [done({ ...search, action: { query: providers.query, sources: [] } }),
        { type: 'response.output_text.delta', delta: canary }], holdOpen: true },
      expect: failure('WEB_TIMEOUT'),
    },
    {
      id: 'dashscope-stalled-after-committed-source',
      response: { events: [done(search), { type: 'response.output_text.delta', delta: partialText }], holdOpen: true },
      expect: sourced([partialText], true),
    },
    {
      id: 'dashscope-incomplete-snapshot-retains-search',
      response: { events: [done(search), terminal([message], 'incomplete', {
        incomplete_details: { reason: 'max_output_tokens' },
      })] },
      expect: sourced([answer], true),
    },
    {
      id: 'dashscope-sparse-completed-snapshot-is-partial',
      response: { events: [done(search), terminal([message])] },
      expect: sourced([answer], true),
    },
    {
      id: 'dashscope-terminal-without-output-retains-committed-items',
      response: { events: [done(search), done(message, 1), terminal(undefined)] },
      expect: sourced(),
    },
    {
      id: 'dashscope-terminal-failure-replaces-same-item-id',
      response: { events: [done(search), terminal([{ ...failedSearch, id: search.id }, message])] },
      expect: failure('WEB_NO_SEARCH_PERFORMED'),
    },
    {
      id: 'dashscope-terminal-failure-replaces-same-output-index',
      response: { events: [done({ ...search, id: undefined }), terminal([{ ...failedSearch, id: undefined }, message])] },
      expect: failure('WEB_NO_SEARCH_PERFORMED'),
    },
    {
      id: 'dashscope-distinct-failed-item-cannot-replace-committed-search',
      response: { events: [done(search), terminal([failedSearch, message])] },
      expect: { ...sourced([answer], true), excludes: [canary, rejectedURL] },
    },
    ...['in_progress', 'failed'].map(status => ({
      id: `dashscope-${status}-message-withheld`,
      response: { events: [done(search), { type: 'response.output_text.delta', delta: canary }, terminal([
        search, { ...message, status, content: [{ type: 'output_text', text: canary, annotations: [
          { type: 'url_citation', url: rejectedURL, title: canary, start_index: 0, end_index: canary.length },
        ] }] },
      ])] },
      expect: { ...sourced([], true), excludes: [canary, rejectedURL] },
    })),
    {
      id: 'dashscope-usage-and-citations-without-search',
      response: { events: [terminal([message], 'completed', { usage: { x_tools: { web_search: { count: 9 } } } })] },
      expect: failure('WEB_NO_SEARCH_PERFORMED'),
    },
    {
      id: 'dashscope-completed-search-without-sources',
      response: { events: [terminal([{ ...search, action: { query: providers.query, sources: [] } },
        { ...message, content: [{ type: 'output_text', text: canary }] }])] },
      expect: failure('WEB_NO_SOURCES'),
    },
    ...['queued', 'in_progress', 'searching', 'incomplete', 'failed', 'cancelled'].map(status => ({
      id: `dashscope-${status}-search-is-not-executed`,
      response: { events: [done({ ...search, status }), terminal([{ ...search, status }, message])] },
      expect: failure('WEB_NO_SEARCH_PERFORMED'),
    })),
    ...[401, 403].map(status => ({
      id: `dashscope-http-${status}-denial`,
      response: { status, json: { error: { code: 'AccessDenied', message: canary } } },
      expect: failure('WEB_HTTP_ERROR', status),
    })),
    ...['failed', 'cancelled'].map(status => ({
      id: `dashscope-terminal-${status}-rejects-stale-sources`,
      response: { events: [done(search), { type: `response.${status}`, response: {
        status, output: [search, message], error: { code: 'AccessDenied', message: canary },
      } }] },
      expect: failure('WEB_PROVIDER_ERROR'),
    })),
    {
      id: 'dashscope-completed-envelope-with-failed-status',
      response: { events: [done(search), terminal([search, message], 'failed')] },
      expect: failure('WEB_PROVIDER_ERROR'),
    },
    {
      id: 'dashscope-terminal-error-rejects-stale-sources',
      response: { events: [done(search), terminal([search, message], 'completed', {
        error: { code: 'AccessDenied', message: canary },
      })] },
      expect: failure('WEB_PROVIDER_ERROR'),
    },
    {
      id: 'dashscope-terminal-refusal-rejects-stale-sources',
      response: { events: [done(search), terminal([search, refusal])] },
      expect: failure('WEB_PROVIDER_ERROR'),
    },
    {
      id: 'dashscope-committed-refusal-cannot-be-overwritten',
      response: { events: [done(search), done(refusal, 1), terminal([search, message])] },
      expect: failure('WEB_PROVIDER_ERROR'),
    },
    ...['delta', 'done'].map(type => ({
      id: `dashscope-refusal-${type}-rejects-stale-sources`,
      response: { events: [done(search), { type: `response.refusal.${type}`, [type === 'delta' ? 'delta' : 'refusal']: canary }] },
      expect: failure('WEB_PROVIDER_ERROR'),
    })),
    {
      id: 'dashscope-content-filter-rejects-stale-sources',
      response: { events: [done(search), terminal([search, message], 'incomplete', {
        incomplete_details: { reason: 'content_filter' },
      })] },
      expect: failure('WEB_PROVIDER_ERROR'),
    },
  ];
}
