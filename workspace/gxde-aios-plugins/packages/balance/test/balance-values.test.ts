import { describe, expect, test } from 'bun:test';
import { BillingError } from '../src/billing-error.js';
import { dashboardUsage, deepseekBalance, gatewayBalance, gatewayScale } from '../src/balance-values.js';

function expectFailure(parse: () => unknown, reason: 'missing-data' | 'invalid-data' | 'provider-error'): BillingError {
  let failure: unknown;
  try { parse(); } catch (error) { failure = error; }
  expect(failure).toBeInstanceOf(BillingError);
  expect(failure).toMatchObject({ reason });
  return failure as BillingError;
}

const usd = { quota: 500000, multiplier: 1, currency: 'USD' };

// Inline response shapes follow the local providerBilling.ts and providers.json sources.
// These tests only parse values; HTTP, credentials, freshness and caching belong to the caller.
describe('DeepSeek balance values', () => {
  test('keeps both currencies and per-row components without summing them', () => {
    expect(deepseekBalance({
      is_available: true,
      balance_infos: [
        { currency: 'CNY', total_balance: '12.34', granted_balance: '0', topped_up_balance: '12.34' },
        { currency: 'USD', total_balance: 2.5, granted_balance: 0.5, topped_up_balance: 2 },
      ],
    })).toEqual({
      providerAvailable: true,
      remaining: [
        { amount: 12.34, currency: 'CNY', granted: 0, toppedUp: 12.34 },
        { amount: 2.5, currency: 'USD', granted: 0.5, toppedUp: 2 },
      ],
    });
  });

  test.each([0, '0.00', '0e-1000'])('accepts reported zero %s even when the account is unavailable', total => {
    expect(deepseekBalance({ is_available: false, balance_infos: [{ currency: 'USD', total_balance: total }] })).toEqual({
      providerAvailable: false, remaining: [{ amount: 0, currency: 'USD' }],
    });
  });

  test('preserves debt and does not infer account usability or recompute a total from components', () => {
    expect(deepseekBalance({ balance_infos: [
      { currency: 'CNY', total_balance: '-1.25', granted_balance: 2, topped_up_balance: '-4' },
      { currency: 'USD', total_balance: -0.5 },
    ] })).toEqual({ remaining: [
      { amount: -1.25, currency: 'CNY', granted: 2, toppedUp: -4 },
      { amount: -0.5, currency: 'USD' },
    ] });
  });

  test('accepts finite decimal strings without treating them as a different numeric base', () => {
    expect(deepseekBalance({ balance_infos: [
      { currency: 'USD', total_balance: ' +2.5e-1 ', granted_balance: '.125', topped_up_balance: '0.125' },
    ] })).toEqual({ remaining: [{ amount: 0.25, currency: 'USD', granted: 0.125, toppedUp: 0.125 }] });
  });

  test.each([
    ['absent balances', {}, 'missing-data'],
    ['empty balances', { balance_infos: [] }, 'missing-data'],
    ['absent total', { balance_infos: [{ currency: 'CNY' }] }, 'missing-data'],
    ['absent currency', { balance_infos: [{ total_balance: 0 }] }, 'missing-data'],
    ['non-array balances', { balance_infos: {} }, 'invalid-data'],
    ['null balances', { balance_infos: null }, 'invalid-data'],
    ['null row', { balance_infos: [null] }, 'invalid-data'],
    ['unsupported currency', { balance_infos: [{ currency: 'EUR', total_balance: 1 }] }, 'invalid-data'],
    ['noncanonical currency', { balance_infos: [{ currency: 'usd', total_balance: 1 }] }, 'invalid-data'],
    ['null currency', { balance_infos: [{ currency: null, total_balance: 1 }] }, 'invalid-data'],
    ['duplicate currency', { balance_infos: [{ currency: 'USD', total_balance: 1 }, { currency: 'USD', total_balance: 0 }] }, 'invalid-data'],
    ['malformed later row', { balance_infos: [{ currency: 'CNY', total_balance: 1 }, { currency: 'USD', total_balance: null }] }, 'invalid-data'],
  ] as const)('rejects %s rather than returning a partial snapshot', (_name, body, reason) => {
    expectFailure(() => deepseekBalance(body), reason);
  });

  test.each([
    ['null', null], ['undefined', undefined], ['boolean', false], ['array', []], ['object', {}],
    ['empty', ''], ['whitespace', '  '], ['hexadecimal', '0x10'], ['binary', '0b10'], ['octal', '0o10'],
    ['separators', '1_000'], ['locale number', '1,000'], ['NaN', NaN], ['infinity', Infinity],
    ['overflow', '1e400'], ['positive underflow', '1e-1000'], ['negative underflow', '-1e-1000'],
    ['decimal underflow', `0.${'0'.repeat(324)}1`],
  ] as const)('rejects an invalid total: %s', (_name, total_balance) => {
    expectFailure(() => deepseekBalance({ balance_infos: [{ currency: 'USD', total_balance }] }), 'invalid-data');
  });

  test.each([
    ['granted_balance', null], ['granted_balance', '0x10'], ['granted_balance', '1e-1000'],
    ['topped_up_balance', undefined], ['topped_up_balance', Infinity], ['topped_up_balance', ''],
  ] as const)('rejects an invalid optional %s', (field, value) => {
    expectFailure(() => deepseekBalance({ balance_infos: [{ currency: 'USD', total_balance: 1, [field]: value }] }), 'invalid-data');
  });

  test.each([null, undefined, 'false', 0])('rejects a present non-boolean availability flag: %s', is_available => {
    expectFailure(() => deepseekBalance({ is_available, balance_infos: [{ currency: 'USD', total_balance: 0 }] }), 'invalid-data');
  });
});

describe('New API quota configuration', () => {
  test('uses the explicit USD scale and the explicit CNY exchange rate', () => {
    expect(gatewayScale({ data: { quota_per_unit: 500000, quota_display_type: 'USD' } })).toEqual(usd);
    expect(gatewayScale({ success: true, data: { quota_per_unit: '500000', quota_display_type: 'CNY', usd_exchange_rate: '7' } })).toEqual({
      quota: 500000, multiplier: 7, currency: 'CNY',
    });
  });

  test.each([
    ['credits', 0.25, 1000, 0.5], ['积分', 2, 20000, 4], ['◇', 0.01, 500000, 0.02],
  ] as const)('preserves custom unit %s with its own exchange rate', (currency, multiplier, quota, expected) => {
    const scale = gatewayScale({ data: {
      quota_display_type: 'CUSTOM', quota_per_unit: quota,
      custom_currency_symbol: currency, custom_currency_exchange_rate: multiplier,
    } });
    expect(scale).toEqual({ quota, multiplier, currency });
    expect(gatewayBalance({ code: true, data: { total_used: quota * 2 } }, scale)).toEqual({ used: [{ amount: expected, currency }] });
  });

  test.each([
    ['absent data', {}, 'missing-data'],
    ['absent quota', { data: { quota_display_type: 'USD' } }, 'missing-data'],
    ['absent display', { data: { quota_per_unit: 1 } }, 'missing-data'],
    ['absent CNY rate', { data: { quota_per_unit: 1, quota_display_type: 'CNY' } }, 'missing-data'],
    ['absent custom rate', { data: { quota_per_unit: 1, quota_display_type: 'CUSTOM', custom_currency_symbol: 'credits' } }, 'missing-data'],
    ['absent custom symbol', { data: { quota_per_unit: 1, quota_display_type: 'CUSTOM', custom_currency_exchange_rate: 1 } }, 'missing-data'],
    ['null data', { data: null }, 'invalid-data'],
    ['array data', { data: [] }, 'invalid-data'],
    ['unsupported display', { data: { quota_per_unit: 1, quota_display_type: 'TOKENS' } }, 'invalid-data'],
    ['null display', { data: { quota_per_unit: 1, quota_display_type: null } }, 'invalid-data'],
  ] as const)('rejects %s rather than guessing configuration', (_name, body, reason) => {
    expectFailure(() => gatewayScale(body), reason);
  });

  test.each([0, -1, null, undefined, '0x10', Infinity, '1e-1000'])('rejects invalid quota %s', quota_per_unit => {
    expectFailure(() => gatewayScale({ data: { quota_per_unit, quota_display_type: 'USD' } }), 'invalid-data');
  });

  test.each([0, -1, null, undefined, true, '0x10', NaN, Infinity, '1e-1000'])('rejects invalid exchange rate %s', rate => {
    expectFailure(() => gatewayScale({ data: { quota_per_unit: 1, quota_display_type: 'CNY', usd_exchange_rate: rate } }), 'invalid-data');
    expectFailure(() => gatewayScale({ data: {
      quota_per_unit: 1, quota_display_type: 'CUSTOM', custom_currency_symbol: 'credits', custom_currency_exchange_rate: rate,
    } }), 'invalid-data');
  });

  test.each(['', '  ', null, undefined, 1, 'x'.repeat(65), 'cr\nedits', 'USD\u202eCNY'])('rejects invalid custom unit %s', custom_currency_symbol => {
    expectFailure(() => gatewayScale({ data: {
      quota_per_unit: 1, quota_display_type: 'CUSTOM', custom_currency_symbol, custom_currency_exchange_rate: 1,
    } }), 'invalid-data');
  });
});

describe('New API quota values', () => {
  test('converts used and explicitly reported remaining using the configured CNY rate', () => {
    const scale = gatewayScale({ data: { quota_per_unit: 500000, quota_display_type: 'CNY', usd_exchange_rate: 7 } });
    expect(gatewayBalance({ success: true, data: { total_used: 1000000, total_available: 500000, unlimited_quota: false } }, scale)).toEqual({
      used: [{ amount: 14, currency: 'CNY' }], remaining: [{ amount: 7, currency: 'CNY' }], unlimited: false,
    });
  });

  test('distinguishes explicit zero remaining from absent remaining and absent unlimited information', () => {
    expect(gatewayBalance({ data: { total_used: '0', total_available: '0.00' } }, usd)).toEqual({
      used: [{ amount: 0, currency: 'USD' }], remaining: [{ amount: 0, currency: 'USD' }],
    });
    expect(gatewayBalance({ data: { total_used: 0 } }, usd)).toEqual({ used: [{ amount: 0, currency: 'USD' }] });
  });

  test.each([
    ['absent', {}], ['negative sentinel', { total_available: -100 }], ['zero sentinel', { total_available: 0 }],
    ['positive reported quota', { total_available: 500000 }],
  ] as const)('never manufactures remaining or a limit for unlimited quota with %s', (_name, available) => {
    expect(gatewayBalance({ data: { total_used: 1000000, unlimited_quota: true, ...available } }, usd)).toEqual({
      used: [{ amount: 2, currency: 'USD' }], unlimited: true,
    });
  });

  test('does not reinterpret unflagged or contradictory negative quota as monetary debt or unlimited access', () => {
    expectFailure(() => gatewayBalance({ data: { total_used: 0, total_available: -1 } }, usd), 'invalid-data');
    expectFailure(() => gatewayBalance({ data: { total_used: 0, total_available: -100, unlimited_quota: false } }, usd), 'invalid-data');
  });

  test.each([
    ['absent data', {}, 'missing-data'], ['absent used', { data: {} }, 'missing-data'],
    ['null data', { data: null }, 'invalid-data'], ['array data', { data: [] }, 'invalid-data'],
    ['negative used', { data: { total_used: -1 } }, 'invalid-data'],
    ['null used', { data: { total_used: null } }, 'invalid-data'],
    ['undefined used', { data: { total_used: undefined } }, 'invalid-data'],
    ['nondecimal used', { data: { total_used: '0x10' } }, 'invalid-data'],
    ['underflowing used', { data: { total_used: '1e-1000' } }, 'invalid-data'],
    ['nonboolean unlimited', { data: { total_used: 0, unlimited_quota: 'true' } }, 'invalid-data'],
    ['null unlimited', { data: { total_used: 0, unlimited_quota: null } }, 'invalid-data'],
  ] as const)('rejects %s', (_name, body, reason) => {
    expectFailure(() => gatewayBalance(body, usd), reason);
  });

  test.each([null, undefined, '', '0x10', '1e-1000', NaN, Infinity])('rejects malformed reported remaining %s even on unlimited quota', total_available => {
    expectFailure(() => gatewayBalance({ data: { total_used: 0, total_available } }, usd), 'invalid-data');
    expectFailure(() => gatewayBalance({ data: { total_used: 0, total_available, unlimited_quota: true } }, usd), 'invalid-data');
  });

  test.each([
    [-1, 1], [0, 1], [NaN, 1], [Infinity, 1],
    [1, -1], [1, 0], [1, NaN], [1, Infinity], [-1, -1],
  ] as const)('rejects a caller-provided quota %s and multiplier %s without conversion', (quota, multiplier) => {
    const scale = { quota, multiplier, currency: 'USD' };
    expectFailure(() => gatewayBalance({ data: { total_used: 1 } }, scale), 'invalid-data');
    expectFailure(() => gatewayBalance({ data: { total_used: 0 } }, scale), 'invalid-data');
  });

  test.each([
    ['division overflow', Number.MIN_VALUE, 1, 1],
    ['division underflow', Number.MAX_VALUE, 1, Number.MIN_VALUE],
    ['multiplication overflow', 1, 2, Number.MAX_VALUE],
    ['multiplication underflow', 1, Number.MIN_VALUE, 0.1],
  ] as const)('rejects %s instead of inventing zero or a non-finite amount', (_name, quota, multiplier, value) => {
    const scale = gatewayScale({ data: { quota_per_unit: quota, quota_display_type: 'CNY', usd_exchange_rate: multiplier } });
    expectFailure(() => gatewayBalance({ data: { total_used: value } }, scale), 'invalid-data');
    expectFailure(() => gatewayBalance({ data: { total_used: 0, total_available: value } }, scale), 'invalid-data');
  });
});

describe('explicit dashboard usage', () => {
  test('reports usage only and keeps an absent currency unspecified', () => {
    expect(dashboardUsage({ object: 'list', total_usage: 1234 })).toEqual({ used: [{ amount: 12.34, currency: null }] });
  });

  test('preserves zero and explicit provider-defined units without interpreting usage as remaining', () => {
    expect(dashboardUsage({ object: 'list', total_usage: '0', currency: 'USD' })).toEqual({ used: [{ amount: 0, currency: 'USD' }] });
    expect(dashboardUsage({ object: 'list', total_usage: '250', currency: 'credits' })).toEqual({ used: [{ amount: 2.5, currency: 'credits' }] });
  });

  test.each([
    ['absent object', { total_usage: 0 }, 'missing-data'], ['absent usage', { object: 'list' }, 'missing-data'],
    ['wrong object', { object: 'balance', total_usage: 0 }, 'invalid-data'],
    ['negative usage', { object: 'list', total_usage: -1 }, 'invalid-data'],
    ['null usage', { object: 'list', total_usage: null }, 'invalid-data'],
    ['undefined usage', { object: 'list', total_usage: undefined }, 'invalid-data'],
    ['nondecimal usage', { object: 'list', total_usage: '0x10' }, 'invalid-data'],
    ['non-finite usage', { object: 'list', total_usage: Infinity }, 'invalid-data'],
    ['string underflow', { object: 'list', total_usage: '1e-1000' }, 'invalid-data'],
    ['conversion underflow', { object: 'list', total_usage: Number.MIN_VALUE }, 'invalid-data'],
    ['null currency', { object: 'list', total_usage: 0, currency: null }, 'invalid-data'],
    ['undefined currency', { object: 'list', total_usage: 0, currency: undefined }, 'invalid-data'],
    ['empty currency', { object: 'list', total_usage: 0, currency: '  ' }, 'invalid-data'],
    ['nonstring currency', { object: 'list', total_usage: 0, currency: 1 }, 'invalid-data'],
    ['oversized currency', { object: 'list', total_usage: 0, currency: 'x'.repeat(65) }, 'invalid-data'],
  ] as const)('rejects %s', (_name, body, reason) => {
    expectFailure(() => dashboardUsage(body), reason);
  });
});

const parsers: Array<{ name: string; parse: (body: unknown) => unknown; valid: Record<string, unknown> }> = [
  { name: 'DeepSeek', parse: deepseekBalance, valid: { balance_infos: [{ currency: 'USD', total_balance: 1 }] } },
  { name: 'New API config', parse: gatewayScale, valid: { data: { quota_per_unit: 500000, quota_display_type: 'USD' } } },
  { name: 'New API usage', parse: body => gatewayBalance(body, usd), valid: { data: { total_used: 1 } } },
  { name: 'dashboard', parse: dashboardUsage, valid: { object: 'list', total_usage: 1 } },
];

for (const { name, parse, valid } of parsers) {
  describe(`${name} envelope`, () => {
    test('distinguishes absent content from an invalid root shape', () => {
      expectFailure(() => parse(undefined), 'missing-data');
      expectFailure(() => parse(null), 'missing-data');
      expectFailure(() => parse('not a billing object'), 'invalid-data');
      expectFailure(() => parse([]), 'invalid-data');
    });

    test.each([
      ['success false', { success: false }], ['code false', { code: false }],
      ['provider error', { error: { message: 'synthetic provider failure detail' } }],
    ] as const)('rejects %s even alongside otherwise valid amounts, without echoing provider text', (_name, failure) => {
      const error = expectFailure(() => parse({ ...valid, message: 'synthetic provider failure detail', ...failure }), 'provider-error');
      expect(error.message).not.toContain('synthetic provider failure detail');
    });

    test('rejects malformed success markers rather than trusting accompanying amounts', () => {
      expectFailure(() => parse({ ...valid, success: 'false' }), 'invalid-data');
      expectFailure(() => parse({ ...valid, code: null }), 'invalid-data');
    });
  });
}
