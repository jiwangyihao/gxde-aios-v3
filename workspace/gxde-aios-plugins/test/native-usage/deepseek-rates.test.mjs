import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import { lookupDeepSeekRate, projectDeepSeekRate } from '../../packages/workspace/src/rates/deepseek.mjs';

const ORIGIN = 'https://api.deepseek.com';
const MODELS = ['deepseek-flash', 'deepseek-v4-flash', 'deepseek-v4-flash-vision-exp'];
const FROM = Date.parse('2026-09-10T04:00:00Z');
const at = (instant, overrides = {}) => lookupDeepSeekRate({
  origin: ORIGIN, model: 'deepseek-flash', at: Date.parse(instant), ...overrides,
});
const projectAt = (instant, overrides = {}) => projectDeepSeekRate({
  origin: ORIGIN, model: 'deepseek-flash', at: Date.parse(instant), ...overrides,
});

test('the dated CNY table keeps cache hits distinct from uncached input', () => {
  const peak = at('2026-09-11T10:00:00+08:00');
  const offPeak = at('2026-09-11T12:00:00+08:00');
  assert.deepEqual([peak.input, peak.output, peak.cachedRead], [2, 8, 0.04]);
  assert.deepEqual([offPeak.input, offPeak.output, offPeak.cachedRead], [1, 4, 0.02]);
  for (const rate of [peak, offPeak]) {
    assert.equal(rate.currency, 'CNY');
    assert.equal(rate.perTokens, 1_000_000);
    assert.equal(Object.hasOwn(rate, 'cachedWrite'), false);
    assert.equal(rate.source, 'https://api-docs.deepseek.com/news/news260910/');
    assert.equal(rate.priceSource, 'https://api-docs.deepseek.com/zh-cn/img/v4.1_260910_price_cn.jpeg');
    assert.equal(rate.scheduleSource, 'https://api-docs.deepseek.com/img/v4.1_260910_price_en.jpeg');
    assert.equal(rate.calendarSource, 'https://www.gov.cn/zhengce/content/202511/content_7047090.htm');
    assert.equal(rate.revision, 'deepseek-flash-cny-2026-09-10');
    assert.equal(rate.effectiveFrom, FROM);
    assert.equal(rate.effectiveTo, rate.reviewedAt + 1);
    assert.equal(rate.evidenceUntil, rate.reviewedAt + 1);
    assert.equal(rate.reviewPriceSource, 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/');
    assert.equal(rate.reviewScheduleSource, 'https://api-docs.deepseek.com/quick_start/pricing/');
    assert.equal(rate.effectiveFromBasis, 'announcement');
    assert.equal(rate.effectiveToBasis, 'last-observed');
    assert.equal(rate.supplierEffectiveFrom, FROM);
    assert.equal(rate.applicability, 'historical');
    assert.equal(rate.timeZone, 'Asia/Shanghai');
  }
});

test('Flash history starts at the announcement and ends at the source review cutoff', () => {
  for (const model of MODELS) {
    const quote = instant => lookupDeepSeekRate({ origin: ORIGIN, model, at: instant });
    assert.equal(quote(FROM - 1), undefined);
    const historical = quote(FROM);
    assert.equal(historical.period, 'off-peak'); // The change takes effect at noon.
    assert.equal(quote(FROM + 2 * 3_600_000).input, 2);
    assert.equal(quote(historical.effectiveTo - 1).applicability, 'historical');
    assert.equal(quote(historical.effectiveTo), undefined);
    assert.equal(quote(historical.effectiveTo + 1), undefined);
  }
  assert.equal(at('2026-08-17T10:00:00+08:00'), undefined);
  assert.equal(at('2026-12-03T10:00:00+08:00').period, 'peak');
  assert.equal(at('2026-12-10T10:00:00+08:00').applicability, 'historical');
});

test('all four model names reject the exact evidence boundary without projecting implicitly', () => {
  const boundary = at('2026-12-10T10:00:00+08:00').evidenceUntil;
  for (const model of [...MODELS, 'deepseek-v4-pro']) {
    const request = { origin: ORIGIN, model, at: boundary };
    assert.equal(lookupDeepSeekRate(request), undefined, model);
    assert.equal(lookupDeepSeekRate({ ...request, at: boundary + 1 }), undefined, model);
    assert.equal(at('2026-12-11T10:00:00+08:00', { model }), undefined, model);
    const observed = lookupDeepSeekRate({ ...request, at: boundary - 1 });
    assert.equal(observed.effectiveTo, boundary);
    assert.equal(projectDeepSeekRate({ ...request, at: boundary - 1 }), undefined);
    const projected = projectDeepSeekRate(request);
    assert.equal(projected.applicability, 'as-of');
    assert.equal(projected.effectiveFromBasis, 'projection');
    assert.equal(projected.effectiveFrom, boundary);
    assert.equal(projected.evidenceUntil, boundary);
  }
});

test('explicit what-if projections independently use the published Flash and Pro CNY prices', () => {
  for (const [model, peakPrices, offPeakPrices] of [
    ...MODELS.map(model => [model, [2, 8, 0.04], [1, 4, 0.02]]),
    ['deepseek-v4-pro', [9, 27, 0.30], [4.5, 13.5, 0.15]],
  ]) {
    const peak = projectAt('2026-12-11T10:00:00+08:00', { model });
    const offPeak = projectAt('2026-12-11T12:00:00+08:00', { model });
    assert.deepEqual([peak.input, peak.output, peak.cachedRead], peakPrices, model);
    assert.deepEqual([offPeak.input, offPeak.output, offPeak.cachedRead], offPeakPrices, model);
    for (const rate of [peak, offPeak]) {
      assert.equal(rate.currency, 'CNY');
      assert.equal(rate.perTokens, 1_000_000);
      assert.equal(rate.applicability, 'as-of');
      assert.equal(rate.source, 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/');
      assert.equal(rate.scheduleSource, 'https://api-docs.deepseek.com/quick_start/pricing/');
      assert.equal(Object.hasOwn(rate, 'cachedWrite'), false);
    }
    for (const day of ['2026-12-12', '2026-12-13']) {
      assert.equal(projectAt(day + 'T10:00:00+08:00', { model }).period, 'off-peak');
      assert.equal(projectAt(day + 'T14:00:00+08:00', { model }).input, offPeakPrices[0]);
    }
  }
});

test('Pro observation coverage does not invent an earlier supplier effective date', () => {
  const reviewedAt = at('2026-12-10T10:00:00+08:00').reviewedAt;
  const quote = instant => lookupDeepSeekRate({ origin: ORIGIN, model: 'deepseek-v4-pro', at: instant });
  const current = quote(reviewedAt);
  assert.equal(Number.isSafeInteger(current.reviewedAt), true);
  assert.equal(current.effectiveFrom, current.reviewedAt);
  assert.equal(current.effectiveFromBasis, 'observed');
  assert.equal(current.evidenceUntil, current.reviewedAt + 1);
  assert.equal(current.effectiveTo, current.evidenceUntil);
  assert.equal(current.effectiveToBasis, 'last-observed');
  assert.equal(Object.hasOwn(current, 'supplierEffectiveFrom'), false);
  assert.equal(quote(current.reviewedAt - 1), undefined);
  assert.equal(quote(current.reviewedAt).applicability, 'as-of');
  assert.equal(at('2026-12-10T10:00:00+08:00', { model: 'deepseek-v4-pro' }), undefined);
  assert.equal(at('2026-09-14T14:00:00+08:00', { model: 'deepseek-v4-pro' }), undefined);
});

test('explicit projections stop before the unsupported 2027 holiday calendar', () => {
  const end = Date.parse('2026-12-31T16:00:00Z');
  for (const model of [...MODELS, 'deepseek-v4-pro']) {
    const quote = instant => projectDeepSeekRate({ origin: ORIGIN, model, at: instant });
    const last = quote(end - 1);
    assert.equal(last.applicability, 'as-of');
    assert.equal(last.period, 'off-peak');
    assert.equal(last.effectiveTo, end);
    assert.equal(last.effectiveToBasis, 'calendar-coverage');
    assert.equal(quote(end), undefined);
    assert.equal(quote(end + 1), undefined);
    assert.equal(projectAt('2027-09-25T10:00:00+08:00', { model }), undefined);
  }
});

test('each UTC+8 daily boundary is half-open, including lunch and overnight', () => {
  for (const [time, expected] of [
    ['00:00:00.000', 'off-peak'],
    ['08:59:59.999', 'off-peak'],
    ['09:00:00.000', 'peak'],
    ['09:00:00.001', 'peak'],
    ['11:59:59.999', 'peak'],
    ['12:00:00.000', 'off-peak'],
    ['12:00:00.001', 'off-peak'],
    ['13:59:59.999', 'off-peak'],
    ['14:00:00.000', 'peak'],
    ['14:00:00.001', 'peak'],
    ['17:59:59.999', 'peak'],
    ['18:00:00.000', 'off-peak'],
    ['18:00:00.001', 'off-peak'],
    ['23:59:59.999', 'off-peak'],
  ]) {
    assert.equal(at('2026-09-14T' + time + '+08:00').period, expected, time);
  }
  assert.equal(at('2026-09-15T00:00:00+08:00').period, 'off-peak');
  assert.equal(at('2026-09-15T08:59:59.999+08:00').period, 'off-peak');
  assert.equal(at('2026-09-15T09:00:00+08:00').period, 'peak');
});

test('Monday through Friday have peak hours but weekends, including working weekends, do not', () => {
  for (const day of ['14', '15', '16', '17', '18']) {
    for (const time of ['09:00:00', '14:00:00', '17:59:59']) {
      assert.equal(at('2026-09-' + day + 'T' + time + '+08:00').period, 'peak');
    }
  }
  for (const day of ['2026-09-12', '2026-09-13', '2026-09-19', '2026-09-20', '2026-10-10']) {
    for (const time of ['00:00:00', '09:00:00', '11:59:59', '14:00:00', '17:59:59', '23:59:59']) {
      assert.equal(at(day + 'T' + time + '+08:00').period, 'off-peak', day + ' ' + time);
    }
  }
});

test('the evidenced Chinese holidays are off-peak without leaking into adjacent weekdays', () => {
  for (const day of [
    '2026-09-25', '2026-09-26', '2026-09-27',
    '2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04',
    '2026-10-05', '2026-10-06', '2026-10-07',
  ]) {
    for (const time of ['09:00:00', '11:59:59.999', '14:00:00', '17:59:59.999']) {
      assert.equal(at(day + 'T' + time + '+08:00').period, 'off-peak', day + ' ' + time);
    }
  }
  for (const day of ['2026-09-24', '2026-09-28', '2026-09-30', '2026-10-08', '2026-10-09']) {
    assert.equal(at(day + 'T09:00:00+08:00').period, 'peak', day);
    assert.equal(at(day + 'T14:00:00+08:00').period, 'peak', day);
  }
});

test('only the exact canonical official origin can select the tariff', () => {
  for (const origin of [
    undefined, null, '', 'deepseek', 'http://api.deepseek.com',
    'https://api.deepseek.com/', 'https://api.deepseek.com/v1',
    'https://api.deepseek.com/anthropic', 'https://api.deepseek.com/beta',
    'https://api.deepseek.com:443', 'https://API.DEEPSEEK.COM',
    'https://api.deepseek.com?region=cn', 'https://api.deepseek.com#fragment',
    'https://user@api.deepseek.com', 'https://api.deepseek.com.example',
    'https://api.deepseek.com.', 'https://proxy.example', new URL(ORIGIN),
  ]) {
    assert.equal(at('2026-09-14T10:00:00+08:00', { origin }), undefined);
    assert.equal(projectAt('2026-12-11T10:00:00+08:00', { origin }), undefined);
  }
});

test('model families, display names and the cancelled Pro reroute do not inherit a quote', () => {
  for (const model of [
    undefined, null, '', 'deepseek', 'deepseek-chat', 'deepseek-reasoner',
    'deepseek-v4-pro', 'deepseek-v4.1-flash', 'DeepSeek-V4.1-Flash',
    'deepseek-flash-latest', 'deepseek/deepseek-flash', 'deepseek-flash ',
  ]) {
    assert.equal(at('2026-09-14T14:00:00+08:00', { model }), undefined);
    if (model !== 'deepseek-v4-pro') {
      assert.equal(projectAt('2026-12-11T10:00:00+08:00', { model }), undefined);
    }
  }
});

test('the request time must be explicit integer epoch milliseconds', () => {
  for (const instant of [
    undefined, null, true, NaN, Infinity, -Infinity, FROM + 0.5,
    String(FROM), '2026-09-14T10:00:00+08:00', new Date(FROM), BigInt(FROM),
    Number.MIN_SAFE_INTEGER, Number.MAX_SAFE_INTEGER,
  ]) {
    assert.equal(lookupDeepSeekRate({ origin: ORIGIN, model: 'deepseek-flash', at: instant }), undefined);
    assert.equal(projectDeepSeekRate({ origin: ORIGIN, model: 'deepseek-flash', at: instant }), undefined);
  }
  assert.equal(lookupDeepSeekRate({ origin: ORIGIN, model: 'deepseek-flash' }), undefined);
  assert.equal(projectDeepSeekRate({ origin: ORIGIN, model: 'deepseek-flash' }), undefined);
});

test('a caller cannot poison later estimates by mutating a shared quote', () => {
  const reviewed = new Date(at('2026-12-10T10:00:00+08:00').reviewedAt).toISOString();
  for (const [quote, instant, model] of [
    [at, '2026-09-14T10:00:00+08:00', 'deepseek-flash'],
    [at, '2026-09-14T12:00:00+08:00', 'deepseek-flash'],
    [at, reviewed, 'deepseek-v4-pro'],
    [projectAt, '2026-12-11T10:00:00+08:00', 'deepseek-flash'],
    [projectAt, '2026-12-11T12:00:00+08:00', 'deepseek-flash'],
    [projectAt, '2026-12-11T10:00:00+08:00', 'deepseek-v4-pro'],
    [projectAt, '2026-12-11T12:00:00+08:00', 'deepseek-v4-pro'],
  ]) {
    const rate = quote(instant, { model });
    const input = rate.input;
    assert.throws(() => { rate.input = 0; }, TypeError);
    assert.throws(() => { rate.cachedWrite = 0; }, TypeError);
    assert.equal(quote(instant, { model }).input, input);
    assert.equal(quote(instant, { model }).cachedWrite, undefined);
  }
});

test('UTC+8 conversion is unchanged by the host timezone, including DST', () => {
  const moduleUrl = new URL('../../packages/workspace/src/rates/deepseek.mjs', import.meta.url).href;
  const instants = [
    '2026-09-13T16:00:00Z', // Monday 00:00 Beijing, still Sunday in UTC.
    '2026-09-14T00:59:59.999Z',
    '2026-09-14T01:00:00Z',
    '2026-09-14T04:00:00Z',
    '2026-09-14T06:00:00Z',
    '2026-09-14T10:00:00Z',
    '2026-09-25T01:00:00Z', // Mid-Autumn holiday.
    '2026-10-10T01:00:00Z', // Adjusted working Saturday, still off-peak.
    '2026-11-02T01:00:00Z', // After the US DST transition.
  ];
  const script = 'import { lookupDeepSeekRate } from ' + JSON.stringify(moduleUrl) + ';'
    + 'const instants = ' + JSON.stringify(instants) + ';'
    + 'process.stdout.write(JSON.stringify(instants.map(at => lookupDeepSeekRate({'
    + 'origin: "https://api.deepseek.com", model: "deepseek-flash", at: Date.parse(at)'
    + '}).period)));';
  for (const TZ of ['UTC', 'Asia/Shanghai', 'America/Los_Angeles']) {
    const result = execFileSync(process.execPath, ['--input-type=module', '-e', script], {
      env: { ...process.env, TZ }, encoding: 'utf8', timeout: 5000,
    });
    assert.deepEqual(JSON.parse(result), [
      'off-peak', 'off-peak', 'peak', 'off-peak', 'peak', 'off-peak',
      'off-peak', 'off-peak', 'peak',
    ], TZ);
  }
});
