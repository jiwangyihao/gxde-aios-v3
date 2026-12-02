import { Buffer } from 'node:buffer';
import type { WebSearchSource } from '@deepseek-ai/dsh-web';
import { BackendError, record, text, webURL } from './shared.js';
import type { Evidence, SearchCitation } from './types.js';

// Frozen native references: @deepseek-ai/dsh-web-search-deepseek@0.2.2-rc.1
// lib/index.js:40-80,104-144; GXDE core@13ed7b77 packages/core/src/tools/web-search.ts:138-221.
// Gemini Segment offsets are per-Part UTF-8 byte offsets (@google/genai Segment), not JS indices.
const array = (value: unknown): unknown[] => Array.isArray(value) ? value : [];

export function deepseekEvidence(data: Record<string, unknown>, query: string): Evidence {
  if ((data.error !== undefined && data.error !== null && data.error !== false) || data.type === 'error') {
    throw new BackendError('WEB_PROVIDER_ERROR');
  }
  if (!Array.isArray(data.content)) throw new BackendError('WEB_INVALID_RESPONSE');
  const blocks = data.content.map(record);
  const results = blocks.filter(block => block?.type === 'web_search_tool_result');
  if (!results.length) throw new BackendError('WEB_NO_SEARCH_PERFORMED');
  const excerpts = new Map<string, string>();
  for (const block of blocks) {
    if (block?.type !== 'text') continue;
    for (const rawCitation of array(block.citations)) {
      const citation = record(rawCitation);
      const url = webURL(citation?.url);
      const excerpt = text(citation?.cited_text);
      if (url && excerpt && !excerpts.has(url)) excerpts.set(url, excerpt);
    }
  }
  const sources = new Map<string, WebSearchSource>();
  const citations: SearchCitation[] = [];
  let searchCount = 0;
  let rejected = false;
  for (const block of results) {
    // Native error objects reject this search; useful sibling results remain explicitly partial.
    if (!Array.isArray(block!.content)) {
      if (record(block!.content)?.type === 'web_search_tool_result_error') rejected = true;
      continue;
    }
    searchCount++;
    for (const rawItem of block!.content) {
      const item = record(rawItem);
      const url = webURL(item?.url);
      if (item?.type !== 'web_search_result' || !url || sources.has(url)) continue;
      const title = text(item.title);
      const publishedAt = text(item.page_age);
      const snippet = excerpts.get(url);
      sources.set(url, { url, ...(title ? { title } : {}), ...(publishedAt ? { publishedAt } : {}),
        ...(snippet ? { snippet } : {}) });
      if (snippet) citations.push({ url, citedText: snippet });
    }
  }
  if (!sources.size) throw new BackendError(rejected ? 'WEB_PROVIDER_ERROR' : 'WEB_NO_SOURCES');
  // Match the native adapter: structured results and cited excerpts, not the side model's prose.
  return { sources: [...sources.values()], citations, executedQueries: [query], searchCount,
    partial: rejected, truncated: false,
    ...(rejected ? { partialNote: 'Partial DeepSeek search evidence: the provider rejected one or more web searches.' } : {}) };
}

export function geminiEvidence(data: Record<string, unknown>): Evidence {
  if ((data.error !== undefined && data.error !== null && data.error !== false) || data.type === 'error') {
    throw new BackendError('WEB_PROVIDER_ERROR');
  }
  const promptFeedback = record(data.promptFeedback);
  if (text(promptFeedback?.blockReason) ||
      array(promptFeedback?.safetyRatings).some(rating => record(rating)?.blocked === true)) {
    throw new BackendError('WEB_PROVIDER_ERROR');
  }
  const candidate = record(array(data.candidates)[0]);
  if (!candidate) throw new BackendError('WEB_INVALID_RESPONSE');
  if (array(candidate.safetyRatings).some(rating => record(rating)?.blocked === true) ||
      (candidate.finishReason !== undefined && candidate.finishReason !== 'STOP' && candidate.finishReason !== 'MAX_TOKENS')) {
    throw new BackendError('WEB_PROVIDER_ERROR');
  }
  const metadata = record(candidate.groundingMetadata);
  const chunks = array(metadata?.groundingChunks);
  const chunkURLs = new Map<number, string>();
  const sources = new Map<string, WebSearchSource>();
  chunks.forEach((rawChunk, index) => {
    // Retrieved-context, maps, and model text URLs do not stand in for Google web grounding.
    const web = record(record(rawChunk)?.web);
    const url = webURL(web?.uri);
    if (!url) return;
    chunkURLs.set(index, url);
    const title = text(web?.title);
    if (!sources.has(url)) sources.set(url, { url, ...(title ? { title } : {}) });
  });
  if (!sources.size) throw new BackendError('WEB_NO_SOURCES');

  let answerText = '';
  const parts = new Map<number, { text: string; offset: number; bytes?: Buffer }>();
  array(record(candidate.content)?.parts).forEach((rawPart, index) => {
    const part = record(rawPart);
    if (typeof part?.text !== 'string' || part.thought === true) return;
    if (answerText) answerText += '\n';
    parts.set(index, { text: part.text, offset: answerText.length });
    answerText += part.text;
  });
  const citations: SearchCitation[] = [];
  const supportedChunks = new Set<number>();
  for (const rawSupport of array(metadata?.groundingSupports)) {
    const support = record(rawSupport);
    const segment = record(support?.segment);
    if (!segment) continue;
    const partIndex = segment.partIndex ?? 0;
    const start = segment.startIndex ?? 0;
    const end = segment.endIndex;
    if (typeof partIndex !== 'number' || !Number.isInteger(partIndex) ||
      typeof start !== 'number' || !Number.isInteger(start) || start < 0 ||
      typeof end !== 'number' || !Number.isInteger(end) || end <= start) continue;
    const part = parts.get(partIndex);
    if (!part) continue;
    const bytes = part.bytes ??= Buffer.from(part.text, 'utf8');
    if (end > bytes.length || (bytes[start]! & 0xc0) === 0x80 ||
      (end < bytes.length && (bytes[end]! & 0xc0) === 0x80)) continue;
    const citedText = bytes.toString('utf8', start, end);
    if (typeof segment.text === 'string' && segment.text !== citedText) continue;
    const startIndex = part.offset + bytes.toString('utf8', 0, start).length;
    const endIndex = startIndex + citedText.length;
    for (const index of new Set(array(support?.groundingChunkIndices))) {
      if (typeof index !== 'number' || !Number.isInteger(index)) continue;
      const url = chunkURLs.get(index);
      if (!url) continue;
      citations.push({ url, marker: index + 1, startIndex, endIndex });
      supportedChunks.add(index);
    }
  }
  for (const [index, url] of chunkURLs) {
    if (!supportedChunks.has(index)) citations.push({ url, marker: index + 1 });
  }
  const executedQueries = array(metadata?.webSearchQueries).filter((query): query is string => !!text(query));
  const partial = candidate.finishReason !== 'STOP';
  return { sources: [...sources.values()], citations, ...(answerText ? { answerText } : {}), executedQueries,
    // These are reported queries, not a billing claim or a fabricated count of hidden searches.
    searchCount: executedQueries.length, partial, truncated: false,
    ...(partial ? { partialNote: 'Partial Google grounding: the provider did not report normal completion.' } : {}) };
}

/** Add provider-supported markers for display without changing the raw text or its stored offsets. */
export function citedAnswer(evidence: Evidence): string | undefined {
  const answer = evidence.answerText;
  if (!answer) return answer;
  const insertions = new Map<number, Set<number>>();
  for (const citation of evidence.citations) {
    if (citation.marker === undefined || citation.endIndex === undefined) continue;
    let markers = insertions.get(citation.endIndex);
    if (!markers) insertions.set(citation.endIndex, markers = new Set());
    markers.add(citation.marker);
  }
  if (!insertions.size) return answer;
  const parts: string[] = [];
  let cursor = 0;
  for (const [index, markers] of [...insertions].sort(([a], [b]) => a - b)) {
    parts.push(answer.slice(cursor, index), ...[...markers].map(marker => `[${marker}]`));
    cursor = index;
  }
  parts.push(answer.slice(cursor));
  return parts.join('');
}
