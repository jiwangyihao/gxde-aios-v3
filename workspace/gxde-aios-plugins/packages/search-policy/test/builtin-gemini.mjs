// Synthetic replies only. grounding.json cites the pinned generateContent / GroundingMetadata contracts.
export default function cases({ grounding, link, canary }) {
  const sources = grounding.gemini.candidates[0].groundingMetadata.groundingChunks
    .filter(chunk => chunk.web?.uri?.startsWith(link(''))).map(({ web }) => ({ url: web.uri, title: web.title }));
  return [
    { id: 'unicode-web-support', response: { json: grounding.gemini }, replay: true,
      expect: { sources, contains: ['前言\n中文𠀀事实[3]。', '[3] ' + link('net/docs')],
        excludes: ['Private reasoning', '[2]', link('org/not-google-web-grounding')] } },
    { id: 'source-less-prose', response: { json: { candidates: [{ finishReason: 'STOP',
      content: { parts: [{ text: canary + ' ' + link('not-a-citation') }] }, groundingMetadata: { webSearchQueries: ['query only'],
        groundingChunks: [{ retrievedContext: { uri: link('not-web') } }, { web: { uri: 'data:unusable' } }],
        groundingSupports: [{ segment: { startIndex: 0, endIndex: 2 }, groundingChunkIndices: [0] }] } }] } },
      expect: { code: 'WEB_NO_SOURCES' } },
    { id: 'token-limited', response: { json: { candidates: [{ ...grounding.gemini.candidates[0], finishReason: 'MAX_TOKENS' }] } },
      expect: { partial: true, sources, contains: ['中文𠀀事实[3]。'], excludes: ['Private reasoning'] } },
    { id: 'blocked-with-plausible-sources', response: { json: { ...grounding.gemini,
      promptFeedback: { blockReason: 'SAFETY', blockReasonMessage: canary } } }, expect: { code: 'WEB_PROVIDER_ERROR' } },
  ];
}
