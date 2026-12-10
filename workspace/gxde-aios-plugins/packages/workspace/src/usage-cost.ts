import type { Context } from '@deepseek-ai/cordis';
import type { LlmEstimatedCost, LlmUsageRate, TokenUsage } from '@deepseek-ai/dsh-llm';

/** Only disjoint, measured token buckets contribute. A missing price is not a free token. */
export function estimateUsage(usage: TokenUsage, rate: LlmUsageRate, at: number): LlmEstimatedCost | undefined {
  const counts = [usage.inputTokens, usage.outputTokens, usage.cacheReadTokens ?? 0, usage.cacheWriteTokens ?? 0];
  if (!counts.every(n => Number.isSafeInteger(n) && n >= 0) || !counts.some(n => n > 0)) return undefined;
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

export function mountUsageCost(ctx: Context): void {
  ctx.on('llm/stream', async function* (_options, next) {
    for await (const chunk of next()) {
      if (chunk.type === 'usage') {
        const {route} = chunk.usage;
        if (route?.pricing && route.pricing.origin === route.origin) {
          const estimatedCost = estimateUsage(chunk.usage, route.pricing, route.at);
          if (estimatedCost) { yield {...chunk, usage:{...chunk.usage, estimatedCost}}; continue; }
        }
      }
      yield chunk;
    }
  }, {global:true});
}
