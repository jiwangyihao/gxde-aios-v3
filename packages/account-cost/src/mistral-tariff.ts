import type { CatalogRate } from './types.js';

// Fixed legacy baseline: GXDE-OS/gxde-ai-core@13ed7b77a4e2004c4f246f971c6714e30cc454f0,
// packages/core/src/billing/pricing.ts, resolveModelPricing (reviewed 2026-12-01).
// Commit 63339dab3340c4ed390c9b7d4d5faf1964d9b53a recorded all three aliases at
// 2026-12-01T13:27:40Z: the earliest supported evidence, not a provider start date.
// Public prices corroborated 2026-12-02:
// https://docs.mistral.ai/inference/pricing?currency=usd
// https://docs.mistral.ai/models/mistral-large-4-0
// Those pages corroborate the named model, not historical mutable alias mappings.
// Global standard USD per million tokens only; EU regional inference adds 10%.
// The ceiling closes the last corroborated UTC day, not an official expiry.
const standardRate: CatalogRate = Object.freeze({
  currency: 'USD',
  source: 'https://docs.mistral.ai/inference/pricing?currency=usd',
  input: 0.7,
  output: 2.1,
  cachedRead: 0.07,
  version: 'mistral-large-4-global-usd-63339dab3340-2026-12-02',
  fromInclusive: Date.parse('2026-12-01T13:27:40Z'),
  untilExclusive: Date.parse('2026-12-03T00:00:00Z'),
  timeZone: 'UTC',
  band: 'standard',
});

/** The caller validates the timestamp and canonical global provider endpoint. */
export function mistralCatalogRate(model: string, requestedAt: number): CatalogRate | undefined {
  if (
    requestedAt >= standardRate.fromInclusive &&
    requestedAt < standardRate.untilExclusive &&
    (model === 'mistral-large-latest' || model === 'mistral-large-4' || model === 'mistral-large-4-0')
  ) return standardRate;
  return undefined;
}
