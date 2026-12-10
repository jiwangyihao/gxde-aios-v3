// Independent reference expectations: never import the product's tariff lookup or estimate math.
import assert from 'node:assert/strict';

export const historicalProofPrefix = 'GXDE_HISTORICAL_USAGE_PROOF ';
const million = 1_000_000;
const instants = dates => dates.map(date => Date.parse(date));

export const historicalScenarios = {
  mistral: {
    origin:'https://api.mistral.ai', model:'mistral-large-4',
    at:instants(['2026-10-22T00:00:00Z', '2026-11-15T00:00:00Z']),
    unknownDates:instants(['2026-10-20T00:00:00Z', '2026-12-11T00:00:00Z']),
    uncoveredGap:instants(['2026-10-29T06:00:00Z', '2026-10-29T12:00:06.999Z']),
    rates:[
      {
        origin:'https://api.mistral.ai', tier:'standard', currency:'USD', perTokens:million,
        input:1.36, output:4.18, cachedRead:0.14,
        source:'https://web.archive.org/web/20261021010020/https://docs.mistral.ai/models/mistral-large-4-0',
        revision:'mistral-large-4-global-usd-observed-2026-10-21',
        effectiveFrom:Date.parse('2026-10-21T01:00:20.000Z'), effectiveTo:Date.parse('2026-10-29T03:02:43.001Z'),
        effectiveFromBasis:'observed', effectiveToBasis:'last-observed',
        observedThrough:'2026-10-29T03:02:43.000Z',
        observedThroughSource:'https://web.archive.org/web/20261029030243/https://docs.mistral.ai/models/mistral-large-4-0',
      },
      {
        origin:'https://api.mistral.ai', tier:'standard', currency:'USD', perTokens:million,
        input:0.7, output:2.1, cachedRead:0.07,
        // December 10 official-page capture; the announcement separately establishes the lower bound.
        source:'https://docs.mistral.ai/models/mistral-large-4-0',
        sourceSha256:'aa2bdcb5c386d00eb4588dbde0e85aa63c07b896b2b26a2d7dfdb176de09b09d',
        announcementSource:'https://web.archive.org/web/20261029141730/https://mistral.ai/news/mistral-large-4-oss/',
        revision:'mistral-large-4-global-usd-2026-10-29-reviewed-2026-12-10',
        effectiveFrom:Date.parse('2026-10-29T12:00:07.000Z'), effectiveTo:Date.parse('2026-12-11T00:00:00.000Z'),
        effectiveFromBasis:'announcement', effectiveToBasis:'local-review-utc-day',
        estimateBasis:'latest-published-as-of-review',
        reviewedAt:Date.parse('2026-12-10T11:58:03.336Z'), asOf:'2026-12-10T11:58:03.336Z',
        observedThrough:'2026-12-10T11:58:03.336Z',
        observedThroughSource:'https://docs.mistral.ai/models/mistral-large-4-0',
      },
    ],
  },
  deepseek: {
    origin:'https://api.deepseek.com', model:'deepseek-flash',
    // Monday, 09:00 and 12:00 Asia/Shanghai: peak, then the off-peak lunch interval.
    at:instants(['2026-09-14T01:00:00Z', '2026-09-14T04:00:00Z']),
    unknownDates:instants(['2026-09-10T03:59:59.999Z', '2027-01-01T00:00:00Z']),
    rates:[
      {input:2, output:8, cachedRead:0.04, period:'peak'},
      {input:1, output:4, cachedRead:0.02, period:'off-peak'},
    ].map(rate => ({
      ...rate, currency:'CNY', perTokens:million,
      source:'https://api-docs.deepseek.com/news/news260910/',
      priceSource:'https://api-docs.deepseek.com/zh-cn/img/v4.1_260910_price_cn.jpeg',
      scheduleSource:'https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg',
      calendarSource:'https://www.gov.cn/zhengce/content/202511/content_7047090.htm',
      revision:'deepseek-flash-cny-2026-09-10', timeZone:'Asia/Shanghai',
      effectiveFrom:Date.parse('2026-09-10T04:00:00Z'),
      effectiveFromBasis:'announcement', effectiveToBasis:'last-observed', applicability:'historical',
      supplierEffectiveFrom:Date.parse('2026-09-10T04:00:00Z'),
      supplierEffectiveFromSource:'https://api-docs.deepseek.com/news/news260910/',
      reviewPriceSource:'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
      reviewScheduleSource:'https://api-docs.deepseek.com/quick_start/pricing/',
    })),
  },
};

export function assertReference(result, actual, at) {
  assert.equal(result.kind, 'reference-estimate', 'A hypothetical comparison must not masquerade as a charge');
  assert.deepEqual(result.actual, actual, 'Return the native lastUsage without rewriting its actual route');
  assert.deepEqual(result.comparison.map(row => row.at), at);
}

export function assertHistoricalComparison(result, actual, scenario) {
  assertReference(result, actual, scenario.at);
  for (const [index, row] of result.comparison.entries()) {
    const expected = scenario.rates[index], estimate = row.estimate;
    assert.ok(estimate && Number.isFinite(estimate.amount) && estimate.amount > 0);
    for (const key of ['currency', 'perTokens', 'source', 'revision']) assert.equal(estimate[key], expected[key]);
    assert.equal(estimate.at, row.at);
    assert.ok(estimate.rate, 'An amount without its rate provenance is not a reference estimate');
    for (const [key, value] of Object.entries(expected)) assert.deepEqual(estimate.rate[key], value, key);
    assert.equal(estimate.rate.cachedWrite, undefined, 'Neither standard policy supplies a cache-write price');
    const {effectiveFrom:from, effectiveTo:to} = estimate.rate;
    assert.ok(Number.isSafeInteger(from) && Number.isSafeInteger(to), 'Coverage bounds must be epoch milliseconds');
    assert.ok(row.at >= from && row.at < to, 'A quote must be within its evidence coverage');
    if (scenario === historicalScenarios.deepseek) {
      assert.ok(Number.isFinite(estimate.rate.reviewedAt) && estimate.rate.reviewedAt >= row.at);
      assert.equal(estimate.rate.evidenceUntil, estimate.rate.reviewedAt + 1);
      assert.equal(to, estimate.rate.evidenceUntil, 'Historical coverage ends at evidence, not an inferred supplier expiry');
    }
    if (scenario === historicalScenarios.mistral && index === 1) {
      assert.equal(Date.parse(estimate.rate.asOf), estimate.rate.reviewedAt);
      assert.equal(to, (Math.floor(estimate.rate.reviewedAt / 86_400_000) + 1) * 86_400_000,
        'The cutoff is the next UTC midnight under local review policy, not a vendor expiry');
    }
    // Eight uncached input tokens and two output tokens, not ten input tokens or a second cache bucket.
    const amount = (8 * expected.input + 2 * expected.output) / million;
    assert.ok(Math.abs(estimate.amount - amount) <= Number.EPSILON * amount * 8,
      'The hypothetical amount must use the measured disjoint token buckets');
    assert.notEqual(estimate.amount, actual.reportedCost.amount, 'Reference prices are not the synthetic upstream charge');
  }
  const [first, second] = result.comparison.map(row => row.estimate);
  assert.notEqual(first.amount, second.amount);
  if (scenario === historicalScenarios.deepseek) assert.equal(first.amount / second.amount, 2);
  else assert.notEqual(first.revision, second.revision);
}

export function assertUnpricedComparison(result, actual, at) {
  assertReference(result, actual, at);
  assert.deepEqual(result.comparison, at.map(value => ({at:value, estimate:null})),
    'Unknown evidence is no estimate, never a zero charge');
}
