import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { deepseekEvidence, geminiEvidence } from '../src/grounding.js';
import { BackendError } from '../src/shared.js';

const grounding = JSON.parse(readFileSync(new URL('../fixtures/grounding.json', import.meta.url), 'utf8'));
const canary = 'BUILTIN_GROUNDING_REJECTED_CONTENT_MUST_NOT_ESCAPE';
const rejected = { type: 'web_search_tool_result',
  content: { type: 'web_search_tool_result_error', error_code: 'max_uses_exceeded', message: canary } };

function expectFailure(parse: () => unknown, code: string) {
  let failure: unknown;
  try { parse(); } catch (error) { failure = error; }
  expect(failure).toBeInstanceOf(BackendError);
  expect((failure as BackendError).code).toBe(code);
  expect((failure as BackendError).message).toBe(code);
  expect(JSON.stringify(failure).includes(canary)).toBe(false);
}

test('useful DeepSeek results remain partial regardless of rejected sibling order', () => {
  for (const content of [[rejected, ...grounding.deepseek.content], [...grounding.deepseek.content, rejected]]) {
    const evidence = deepseekEvidence({ content }, grounding.query);
    expect(evidence.sources).toEqual(grounding.deepseekSources);
    expect(evidence.searchCount).toBe(1);
    expect(evidence.partial).toBe(true);
    expect(evidence.partialNote).toContain('provider rejected');
    expect(evidence.answerText).toBeUndefined();
    expect(JSON.stringify(evidence).includes(canary)).toBe(false);
  }
});

test('rejected DeepSeek searches do not become empty-success diagnoses through sibling rows', () => {
  for (const content of [
    [rejected, rejected],
    [rejected, { type: 'web_search_tool_result', content: [] }],
    [{ type: 'web_search_tool_result', content: [{ type: 'web_search_result', url: 'javascript:invalid' }] }, rejected],
  ]) {
    expectFailure(() => deepseekEvidence({ content }, grounding.query), 'WEB_PROVIDER_ERROR');
  }
  expectFailure(() => deepseekEvidence({ content: [{ type: 'web_search_tool_result', content: [] }] }, grounding.query),
    'WEB_NO_SOURCES');
});

test('explicit provider errors precede plausible native source fields', () => {
  expectFailure(() => deepseekEvidence({ ...grounding.deepseek, type: 'error' }, grounding.query), 'WEB_PROVIDER_ERROR');
  expectFailure(() => deepseekEvidence({ ...grounding.deepseek, error: { type: 'api_error', message: canary } }, grounding.query),
    'WEB_PROVIDER_ERROR');
  expectFailure(() => geminiEvidence({ ...grounding.gemini, error: { code: 403, message: canary, status: 'PERMISSION_DENIED' } }),
    'WEB_PROVIDER_ERROR');
});

test('Gemini prompt and candidate safety blocks outrank plausible web grounding', () => {
  const candidate = { ...grounding.gemini.candidates[0], content: { parts: [{ text: canary }] } };
  for (const response of [
    { promptFeedback: { blockReason: 'SAFETY', blockReasonMessage: canary } },
    { candidates: [candidate], promptFeedback: { blockReason: 'SAFETY', blockReasonMessage: canary } },
    { candidates: [candidate], promptFeedback: { safetyRatings: [{ category: 'HARM_CATEGORY_DANGEROUS_CONTENT', blocked: true }] } },
    { candidates: [{ ...candidate, safetyRatings: [{ category: 'HARM_CATEGORY_DANGEROUS_CONTENT', blocked: true }] }] },
    { candidates: [{ ...candidate, finishReason: 'SAFETY' }] },
  ]) {
    expectFailure(() => geminiEvidence(response), 'WEB_PROVIDER_ERROR');
  }
});

test('unblocked Gemini safety feedback retains per-Part citation support', () => {
  const safetyRatings = [{ category: 'HARM_CATEGORY_DANGEROUS_CONTENT', probability: 'NEGLIGIBLE', blocked: false }];
  const evidence = geminiEvidence({ ...grounding.gemini, promptFeedback: { safetyRatings },
    candidates: [{ ...grounding.gemini.candidates[0], safetyRatings }] });
  expect(evidence.sources.map(source => source.url)).toEqual(grounding.deepseekSources.map((source: { url: string }) => source.url));
  expect(evidence.answerText).toBe(grounding.geminiAnswer);
  expect(evidence.citations).toEqual(grounding.geminiCitations);
  expect(evidence.partial).toBe(false);
});
