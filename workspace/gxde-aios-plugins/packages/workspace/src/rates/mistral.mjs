// Standard global inference only. These are estimate inputs, never reported charges.
// The preview window is bounded by independent archived observations, not vendor
// effective dates. The lower post-release bound is the announcement's timestamp,
// not midnight: "Starting today" does not establish an earlier intraday cutover.
// The preview's exclusive upper bound includes its last observed millisecond.
// The latest published estimate is as of reviewedAt. Local policy keeps that
// review usable through its complete UTC day, excluding the next midnight;
// this is neither a vendor expiry date nor a promise of unchanged future prices.
// No launch promotion, regional surcharge, batch/priority tier, currency
// conversion or cache-write price is inferred. Standard global inference only.

const OFFICIAL_ORIGIN = 'https://api.mistral.ai';

const rates = [
  {
    origin: OFFICIAL_ORIGIN,
    tier: 'standard',
    currency: 'USD',
    perTokens: 1_000_000,
    input: 1.36,
    output: 4.18,
    cachedRead: 0.14,
    source: 'https://web.archive.org/web/20261021010020/https://docs.mistral.ai/models/mistral-large-4-0',
    revision: 'mistral-large-4-global-usd-observed-2026-10-21',
    effectiveFrom: 1792544420000,
    effectiveTo: 1793242963001,
    effectiveFromBasis: 'observed',
    effectiveToBasis: 'last-observed',
    observedThrough: '2026-10-29T03:02:43.000Z',
    observedThroughSource: 'https://web.archive.org/web/20261029030243/https://docs.mistral.ai/models/mistral-large-4-0',
  },
  {
    origin: OFFICIAL_ORIGIN,
    tier: 'standard',
    currency: 'USD',
    perTokens: 1_000_000,
    input: 0.7,
    output: 2.1,
    cachedRead: 0.07,
    source: 'https://docs.mistral.ai/models/mistral-large-4-0',
    sourceSha256: 'aa2bdcb5c386d00eb4588dbde0e85aa63c07b896b2b26a2d7dfdb176de09b09d',
    announcementSource: 'https://web.archive.org/web/20261029141730/https://mistral.ai/news/mistral-large-4-oss/',
    revision: 'mistral-large-4-global-usd-2026-10-29-reviewed-2026-12-10',
    effectiveFrom: 1793275207000,
    effectiveTo: 1796947200000,
    effectiveFromBasis: 'announcement',
    effectiveToBasis: 'local-review-utc-day',
    estimateBasis: 'latest-published-as-of-review',
    reviewedAt: 1796903883336,
    asOf: '2026-12-10T11:58:03.336Z',
    observedThrough: '2026-12-10T11:58:03.336Z',
    observedThroughSource: 'https://docs.mistral.ai/models/mistral-large-4-0',
  },
].map(Object.freeze);

/**
 * Look up an evidence-bounded standard global USD estimate policy.
 * origin must already be a canonical HTTPS origin, not a base URL or provider ID.
 * at is a finite epoch-millisecond number; no wall clock or date coercion is used.
 * effectiveFrom/effectiveTo are numeric epoch-millisecond coverage bounds,
 * qualified by effectiveFromBasis/effectiveToBasis, not verified billing dates.
 * The latest estimate is reviewed as of reviewedAt and usable through that UTC
 * day by local quote policy, not by an inferred vendor price-validity promise.
 */
export function lookupMistralRate({ origin, model, at }) {
  if (origin !== OFFICIAL_ORIGIN
      || (model !== 'mistral-large-4' && model !== 'mistral-large-4-0')
      || !Number.isFinite(at)) return undefined;

  for (const rate of rates) {
    if (at >= rate.effectiveFrom && at < rate.effectiveTo) return rate;
  }
  return undefined;
}
