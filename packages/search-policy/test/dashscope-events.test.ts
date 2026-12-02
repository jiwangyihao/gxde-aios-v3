import { expect, test } from 'bun:test';
import { serve } from 'bun';
import { readFileSync } from 'node:fs';
import { SearchPolicy } from '../src/index.js';

const fixture = JSON.parse(readFileSync(new URL('../fixtures/providers.json', import.meta.url), 'utf8'));

test('repeated committed DashScope items preserve one execution and UTF-16 citation spans', async () => {
  const paths: string[] = [];
  let payload = '';
  const server = serve({
    hostname: '127.0.0.1', port: 0,
    fetch(request) {
      paths.push(new URL(request.url).pathname);
      return new Response(payload, { headers: { 'content-type': 'text/event-stream' } });
    },
  });
  try {
    const source = { ...fixture.dashscope.response.output[0].action.sources[0],
      url: new URL('never-opened-result', server.url).href };
    const annotation = (start_index: number, end_index: number) => ({
      type: 'url_citation', url: source.url, title: source.title, start_index, end_index,
    });
    const search = { ...fixture.dashscope.response.output[0], id: 'fixture-search',
      action: { query: fixture.query, sources: [source, { ...source, title: 'Duplicate source' }] } };
    const message = { type: 'message', id: 'fixture-answer', status: 'completed', content: [
      { type: 'output_text', text: 'Search 🔎 ', annotations: [annotation(7, 9)] },
      { type: 'output_text', text: 'evidence.', annotations: [
        annotation(0, 9), annotation(-1, 2), annotation(0, 10), annotation(0.5, 2), annotation(5, 2),
      ] },
    ] };
    const secondMessage = { type: 'message', id: 'fixture-second-answer', content: [
      { type: 'output_text', text: 'Second.', annotations: [annotation(0, 7)] },
    ] };
    const events = [
      { type: 'response.output_item.done', output_index: 0, item: search },
      { type: 'response.output_item.done', output_index: 0, item: search },
      { type: 'response.output_item.done', output_index: 1, item: message },
      { type: 'response.output_item.done', output_index: 1, item: message },
      { type: 'response.output_item.done', output_index: 2, item: secondMessage },
    ];
    payload = events.map(event => `data: ${JSON.stringify(event)}\r\n\r\n`).join('') + 'data: [DONE]\r\n\r\n';
    const result = await new SearchPolicy({
      provider: 'dashscope', allowLoopback: true, timeoutMs: 500,
      providers: {
        dashscope: { baseURL: `${server.url}dashscope/compatible-mode/v1`, apiKey: 'dashscope-event-fixture-key' },
        exa: { enabled: false }, perplexity: { enabled: false }, deepseek: { enabled: false }, gemini: { enabled: false },
      },
    }).search({ query: fixture.query });
    expect(result.sources).toEqual([source]);
    expect(result.answerText).toBe('Search 🔎 evidence.\nSecond.');
    expect(result.citations).toEqual([
      { url: source.url, startIndex: 7, endIndex: 9 },
      { url: source.url, startIndex: 10, endIndex: 19 },
      { url: source.url, startIndex: 20, endIndex: 27 },
    ]);
    expect(result.executedQueries).toEqual([fixture.query]);
    expect(result.searchCount).toBe(1);
    expect(result.partial).toBe(true);
    expect(result.partialNote).toContain('did not complete');
    expect(paths).toEqual(['/dashscope/compatible-mode/v1/responses']);
  } finally {
    server.stop(true);
  }
});
