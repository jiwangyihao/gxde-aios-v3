// Synthetic protocol cases for the shared stock-DSH loopback host, not commercial-provider proof.
export default function cases({ grounding, providers, link, canary }) {
  const narration = grounding.deepseek.content[0];
  const sourced = {
    sources: grounding.deepseekSources,
    contains: grounding.deepseekSources.map(source => source.title),
    excludes: [canary, narration.text, narration.citations[1].url, narration.citations[1].cited_text, 'Duplicate'],
  };
  const proseURL = link('deepseek-prose-only');
  const prose = {
    type: 'text',
    text: `${canary} A narrated answer cites [1] ${proseURL}.`,
    citations: [{ type: 'web_search_result_location', url: proseURL, cited_text: canary }],
  };
  const rejected = {
    type: 'web_search_tool_result',
    tool_use_id: 'fixture-rejected-search',
    content: { type: 'web_search_tool_result_error', error_code: 'max_uses_exceeded' },
  };
  return [
    {
      id: 'deepseek-native-sourced',
      query: grounding.query,
      response: { json: grounding.deepseek },
      expect: sourced,
      replay: true,
    },
    {
      id: 'deepseek-prose-only',
      response: { json: { content: [prose] } },
      expect: { code: 'WEB_NO_SEARCH_PERFORMED', excludes: [canary, proseURL] },
    },
    {
      id: 'deepseek-declared-tool-only',
      response: { json: { content: [{ type: 'server_tool_use', id: 'fixture-declared-search',
        name: 'web_search', input: { query: grounding.query } }] } },
      expect: { code: 'WEB_NO_SEARCH_PERFORMED', excludes: [canary] },
    },
    {
      id: 'deepseek-native-tool-rejected',
      response: { json: { content: [prose, rejected] } },
      expect: { code: 'WEB_PROVIDER_ERROR', excludes: [canary, proseURL] },
    },
    {
      id: 'deepseek-useful-and-rejected-tools',
      response: { json: { ...grounding.deepseek, content: [...grounding.deepseek.content, rejected, prose] } },
      expect: { ...sourced, partial: true, excludes: [...sourced.excludes, proseURL] },
    },
    {
      id: 'deepseek-explicit-error-with-plausible-results',
      response: { json: { ...grounding.deepseek, type: 'error', error: { type: 'api_error', message: canary } } },
      expect: { code: 'WEB_PROVIDER_ERROR', excludes: [canary, ...grounding.deepseekSources.map(source => source.url)] },
    },
    {
      id: 'deepseek-no-usable-result-url',
      response: { json: { content: [prose, { type: 'web_search_tool_result', content: [
        { type: 'web_search_result', url: 'javascript:invalid', title: canary },
        { type: 'web_search_result', url: '', title: canary },
        { type: 'other', url: link('deepseek-not-a-web-result'), title: canary },
      ] }] } },
      expect: { code: 'WEB_NO_SOURCES', excludes: [canary, proseURL] },
    },
    {
      id: 'deepseek-http-authorization-failure',
      response: { status: 401, json: { type: 'error', error: { type: 'authentication_error', message: canary } } },
      expect: { code: 'WEB_HTTP_ERROR', httpStatus: 401, excludes: [canary] },
    },
  ];
}
