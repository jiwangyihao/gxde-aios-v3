// Published real-time list prices, not a bill. The supplier does not give a start/end
// date for this schedule. Use the completed review through that UTC day only (the
// same local freshness policy as the Mistral as-of quote). Do not backdate/extend it.
const REVIEWED = Date.parse('2026-12-11T03:41:14.103Z');
const UNTIL = Date.parse('2026-12-12T00:00:00Z');
const CN = 'https://maas.qianwenaiapi.com';
const SG = 'https://maas.qwencloudapi.com';
const CN_DOC = 'https://platform.qianwenai.com/docs';
const SG_DOC = 'https://docs.qwencloud.com';

// All input in a request chooses ONE band for all its tokens (decimal K/M).
// Cache prices are the actual model-page cells, not percentages rounded from
// list prices. In particular, Singapore Global's rounded numbers differ.
function schedule(origin, region, deploymentScope, currency, docs, sourceSha256, lower, upper) {
  const meta = {origin, region, deploymentScope, currency, perTokens: 1_000_000,
    source: `${docs}/developer-guides/getting-started/model-prices`, sourceSha256,
    cachePriceSource: `${docs}/models/qwen3-7-plus`, revision: `qwen3.7-plus/${deploymentScope}/2026-12-11`,
    estimateBasis: 'published-list-price', scopeBasis: origin === SG ? 'workspace-owner-declaration' : 'endpoint',
    reviewedAt: REVIEWED, effectiveFrom: REVIEWED, effectiveFromBasis: 'observed',
    effectiveTo: UNTIL, effectiveToBasis: 'local-review-utc-day'};
  return [lower, upper].map(([input, output, implicitRead, explicitRead, explicitWrite], i) => {
    const base = Object.freeze({...meta, input, output, inputTokensOver: i ? 256_000 : 0, inputTokensUpTo: i ? 1_000_000 : 256_000});
    return {base, implicit: Object.freeze({...base, cacheMode: 'implicit', cachedRead: implicitRead}),
      explicit: Object.freeze({...base, cacheMode: 'explicit', cachedRead: explicitRead, cachedWrite: explicitWrite})};
  });
}

const china = schedule(CN, 'cn-qianwenai', 'china', 'CNY', CN_DOC,
  'c4c808fa2d65764b48c9c3c6aebae74b3c577849e3842329f69106486c7c3658', [2, 8, 0.4, 0.2, 2.5], [6, 24, 1.2, 0.6, 7.5]);
const sgDigest = 'fe958be2cc7048193c15427d8ef755c5e2cca8e886204e53e97b477ab1cd0aef';
const international = schedule(SG, 'intl-qwencloud', 'international', 'USD', SG_DOC, sgDigest,
  [0.4, 1.6, 0.08, 0.04, 0.5], [1.2, 4.8, 0.24, 0.12, 1.5]);
const global = schedule(SG, 'intl-qwencloud', 'global', 'USD', SG_DOC, sgDigest,
  [0.276, 1.101, 0.056, 0.028, 0.344], [0.826, 3.301, 0.166, 0.083, 1.032]);

/** Exact Standard origin, requested model and original call time; never use the current settings or model ID alone. */
export function lookupQwenCloudRate({origin, model, at}, usage, scope) {
  if (model !== 'qwen3.7-plus' || !Number.isSafeInteger(at) || at < REVIEWED || at >= UNTIL) return;
  // https://docs.qwencloud.com/developer-guides/getting-started/regions — the unprefixed
  // international host is Singapore, but does not distinguish its two workspace scopes.
  const tiers = origin === CN && scope === undefined ? china : origin !== SG ? undefined
    : scope === 'international' ? international : scope === 'global' ? global : undefined;
  if (!tiers || usage.missingTokens?.input || usage.missingTokens?.output || usage.missingTokens?.cache) return;
  const {inputTokens: input, outputTokens: output, cacheReadTokens: read = 0, cacheWriteTokens: write = 0, qwenCacheMode} = usage;
  if (![input, output, read, write].every(n => Number.isSafeInteger(n) && n >= 0)) return;
  const totalInput = input + read + write;
  if (totalInput <= 0 || totalInput > 1_000_000) return;
  const band = tiers[Number(totalInput > 256_000)];
  if (!read && !write) {
    // A historic normalized sample without a cache breakdown cannot establish no hits
    // above the documented minimum cacheable prefix. Never reprice it as fully uncached.
    if (totalInput >= 1_024 && !qwenCacheMode && usage.cacheReadTokens === undefined) return;
    return band.base;
  }
  if (qwenCacheMode === 'explicit') return band.explicit;
  if (qwenCacheMode === 'implicit' && !write) return band.implicit;
}
