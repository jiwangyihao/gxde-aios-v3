import type { Context } from '@deepseek-ai/cordis';
import type { LlmEstimatedCost, LlmUsageRate, TokenUsage } from '@deepseek-ai/dsh-llm';
import type {} from '@deepseek-ai/dsh-session-stats/types';
import { lookupMistralRate } from './rates/mistral.mjs';
import { lookupDeepSeekRate, projectDeepSeekRate } from './rates/deepseek.mjs';

type Reference = {origin: string; model: string; at: number};
export interface QuoteComparison {origin: string; model: string; at: readonly number[]}

function evidencedRate(ref: Reference): LlmUsageRate | undefined {
  return lookupMistralRate(ref) ?? lookupDeepSeekRate(ref);
}

/** Only disjoint, measured token buckets contribute. A missing price is not a free token. */
export function estimateUsage(usage: TokenUsage, rate: LlmUsageRate, at: number): LlmEstimatedCost | undefined {
  if (usage.missingTokens?.input || usage.missingTokens?.output) return undefined;
  const counts = [usage.inputTokens, usage.outputTokens, usage.cacheReadTokens ?? 0, usage.cacheWriteTokens ?? 0];
  if (!counts.every(n => Number.isSafeInteger(n) && n >= 0)) return undefined;
  if (!counts.some(n => n > 0) && usage.zeroTokensReported !== true) return undefined;
  const prices = [rate.input, rate.output, rate.cachedRead, rate.cachedWrite];
  let weighted = 0;
  for (let i = 0; i < counts.length; i++) {
    if (counts[i] === 0) continue;
    const price = prices[i];
    if (price === undefined) return undefined;
    weighted += counts[i] * price;
  }
  const amount = weighted / rate.perTokens;
  if (!Number.isFinite(amount)) return undefined;
  return {amount, currency:rate.currency, source:rate.source, revision:rate.revision, perTokens:rate.perTokens, at, rate};
}

export function compareUsage(actual: TokenUsage, query: QuoteComparison) {
  if (!Array.isArray(query.at) || query.at.length !== 2 || !query.at.every(Number.isSafeInteger))
    throw new RangeError('Two explicit UTC epoch-millisecond instants are required');
  return {kind: 'reference-estimate' as const, actual, comparison: query.at.map(at => {
    const ref = {origin: query.origin, model: query.model, at};
    const rate = evidencedRate(ref) ?? projectDeepSeekRate(ref);
    return {at, estimate: (rate && estimateUsage(actual, rate, at)) ?? null};
  })};
}

export function mountUsageCost(ctx: Context): void {
  ctx.on('llm/stream', async function* (_options, next) {
    for await (const chunk of next()) {
      if (chunk.type === 'usage') {
        const {route} = chunk.usage;
        const rate = route?.pricing ?? (route?.standardRateEligible ? evidencedRate(route) : undefined);
        if (route && rate && (!rate.origin || rate.origin === route.origin)) {
          const estimatedCost = estimateUsage(chunk.usage, rate, route.at);
          if (estimatedCost) { yield {...chunk, usage:{...chunk.usage, estimatedCost}}; continue; }
        }
      }
      yield chunk;
    }
  }, {global:true});
}
