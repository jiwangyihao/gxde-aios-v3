import { afterEach, describe, expect, test } from 'bun:test';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chargeFor, estimate, nativeUsage, normalizeUsage, providerUsage, usageDimensions } from '../src/accounting.js';
import { scopeKey, scopeValue, Store } from '../src/store.js';
import type { Account, Estimate, Money, NativeSettlement, RequestRecord, Scope, State, Tariff } from '../src/types.js';

// Pure value and persistence cases, not evidence of stock DSH adopting provider-reported money.
const tariff: Tariff = { currency: 'EUR', source: 'isolated value test', input: 2, output: 3, cachedRead: 0.5, cachedWrite: 4 };
const account: Account = {
  id: 'account-a', name: 'Isolated value test', providerId: 'openrouter', protocol: 'openai',
  baseUrl: 'https://gateway.invalid/v1', credentialRef: 'UNCONFIGURED_TEST_KEY', nativeProvider: 'native-a',
  models: [{ id: 'model-a', pricing: tariff }],
};
const scope: Scope = { hostId: 'host-a', workspaceId: 'workspace-a', sessionId: 'session-a' };
const priced: Estimate = {
  kind: 'tariff-estimate', status: 'priced', currency: 'EUR', amount: 1.25, knownSubtotal: 1.25,
  missingDimensions: [], missingPrices: [], source: 'previous tariff snapshot',
};
const native: NativeSettlement = { provider: 'native-a', seq: 7, turn: 0, step: 0, eventType: 'assistant/message' };
const zeros = { inputTokens: 0, outputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0 };
const directories: string[] = [];
afterEach(() => {
  for (const directory of directories.splice(0)) rmSync(directory, { recursive: true, force: true });
});

function request(patch: Partial<RequestRecord> = {}): RequestRecord {
  return {
    id: 'request-a', scope, accountId: account.id, model: 'model-a',
    usage: { inputTokens: 50, outputTokens: 10, cacheReadTokens: 0, cacheWriteTokens: 0 },
    usageSource: 'native-normalized', partial: false, reported: null, estimate: priced, ...patch,
  };
}

function state(requests: RequestRecord[] = [request()]): State {
  return { version: 1, accounts: [account], routes: [{ scope, accountId: account.id, model: 'model-a' }], requests };
}

function stateFile(source: string): string {
  const directory = mkdtempSync(join(tmpdir(), 'gxde-usage-values-'));
  directories.push(directory);
  const path = join(directory, 'state.json');
  writeFileSync(path, source, { mode: 0o600 });
  return path;
}

function rejectState(source: string): void {
  const path = stateFile(source);
  expect(() => new Store(path)).toThrow('cannot load account state');
  expect(readFileSync(path, 'utf8')).toBe(source);
}

const invalidCosts: Array<[string, unknown]> = [
  ['missing', undefined], ['null', null], ['negative', -0.01], ['NaN', NaN],
  ['infinite', Infinity], ['negative infinite', -Infinity], ['numeric string', '0'],
  ['empty string', ''], ['boolean', false], ['object', {}], ['array', []],
];

describe('usage value provenance', () => {
  test.each([...invalidCosts, ['fractional', 1.5], ['unsafe integer', Number.MAX_SAFE_INTEGER + 1]] as Array<[string, unknown]>)('invalid %s counts remain unknown', (_name, value) => {
    const input = Object.fromEntries(usageDimensions.map(dimension => [dimension, value]));
    expect(normalizeUsage(input)).toEqual({});
    expect(nativeUsage(input)).toEqual({ usage: {}, unverifiedZeroDimensions: [] });
  });

  test('native required zeros are unverified while sourced and optional zeros remain exact', () => {
    const input = Object.freeze({ ...zeros, totalTokens: 0, reasoningTokens: 0 });
    expect(normalizeUsage(input)).toEqual(input);
    const normalized = nativeUsage(input);
    expect(normalized).toEqual({
      usage: { cacheReadTokens: 0, cacheWriteTokens: 0, reasoningTokens: 0 },
      unverifiedZeroDimensions: ['inputTokens', 'outputTokens', 'totalTokens'],
    });
    const value = estimate(normalized.usage, tariff);
    expect(value.missingDimensions).toEqual(['inputTokens', 'outputTokens']);
    expect(chargeFor({ reported: null, estimate: value })).toBeNull();
    expect(chargeFor({ reported: null, estimate: estimate(normalizeUsage(input), tariff) })).toEqual({ source: 'estimated', amount: 0, currency: 'EUR' });
  });

  test('nonzero native total and reasoning survive without inferring missing cache counts', () => {
    const input = { inputTokens: 8, outputTokens: 4, totalTokens: 17, reasoningTokens: 2 };
    expect(nativeUsage(input)).toEqual({ usage: input, unverifiedZeroDimensions: [] });
    expect(estimate(nativeUsage(input).usage, tariff).missingDimensions).toEqual(['cacheReadTokens', 'cacheWriteTokens']);
    expect(nativeUsage(undefined)).toEqual({ usage: {}, unverifiedZeroDimensions: [] });
  });

  test('advisory totals and reasoning do not create tariff buckets or additional charges', () => {
    const usage = { inputTokens: 80, outputTokens: 20, cacheReadTokens: 10, cacheWriteTokens: 5 };
    const baseline = estimate(usage, tariff);
    expect(baseline.status).toBe('priced');
    expect(estimate({ ...usage, totalTokens: 115, reasoningTokens: 7 }, tariff)).toEqual(baseline);
  });

  test('supported OpenAI cache writes partition uncached input, without subtracting them from cache reads', () => {
    const payload = {
      prompt_tokens: 100, completion_tokens: 20, total_tokens: 120,
      prompt_tokens_details: { cached_tokens: 30, cache_write_tokens: 10 },
      completion_tokens_details: { reasoning_tokens: 7 },
    };
    const expected = { inputTokens: 60, outputTokens: 20, cacheReadTokens: 30, cacheWriteTokens: 10, totalTokens: 120, reasoningTokens: 7 };
    expect(providerUsage(account, payload)).toEqual({ usage: expected, reported: null });
    expect(providerUsage(account, { ...payload, prompt_cache_miss_tokens: 70 }).usage).toEqual(expected);
  });

  test('supported top-level aliases preserve reasoning as a subset and do not synthesize totals', () => {
    expect(providerUsage(account, { prompt_tokens: 10, completion_tokens: 4, cached_tokens: 2, reasoning_tokens: 3 }).usage).toEqual({
      inputTokens: 8, outputTokens: 4, cacheReadTokens: 2, cacheWriteTokens: 0, reasoningTokens: 3,
    });
  });

  test.each([null, -1, '0', NaN])('an invalid separate cache-write count %s is not assumed zero', cacheWrite => {
    const { usage } = providerUsage(account, { prompt_tokens: 10, completion_tokens: 2, prompt_tokens_details: { cached_tokens: 4, cache_write_tokens: cacheWrite } });
    expect(usage).toEqual({ outputTokens: 2, cacheReadTokens: 4 });
    expect(estimate(usage, tariff).missingDimensions).toEqual(['inputTokens', 'cacheWriteTokens']);
  });

  test('Gemini totals remain advisory and thoughts remain a subset of billed output', () => {
    expect(providerUsage({ ...account, protocol: 'gemini' }, {
      promptTokenCount: 100, cachedContentTokenCount: 40, candidatesTokenCount: 20, thoughtsTokenCount: 6, totalTokenCount: 126,
    }).usage).toEqual({ inputTokens: 60, outputTokens: 26, cacheReadTokens: 40, totalTokens: 126, reasoningTokens: 6 });
  });
});

describe('reported value parsing and effective charge projection', () => {
  test.each(invalidCosts)('rejects %s provider cost instead of reporting a free request', (_name, cost) => {
    expect(providerUsage(account, { cost, currency: 'USD' }).reported).toBeNull();
  });

  test('unknown-unit zero is retained as a report, separately from missing money', () => {
    const reported = providerUsage(account, { cost: 0 }).reported;
    expect(reported).toEqual({ amount: 0, currency: null });
    expect(providerUsage(account, {}).reported).toBeNull();
    const record = Object.freeze({ reported: Object.freeze(reported!), estimate: priced });
    expect(chargeFor(record)).toEqual({ source: 'estimated', amount: 1.25, currency: 'EUR' });
    expect(record.reported).toEqual({ amount: 0, currency: null });
    expect(chargeFor({ reported, estimate: estimate({ inputTokens: 10 }, tariff) })).toBeNull();
  });

  test.each([0, 0.125])('only the documented official origin supplies the missing USD unit for %s', cost => {
    expect(providerUsage({ ...account, baseUrl: 'https://openrouter.ai/api/v1' }, { cost }).reported).toEqual({ amount: cost, currency: 'USD' });
    for (const baseUrl of ['https://openrouter.ai.gateway.invalid/v1', 'https://api.openrouter.ai/v1', 'https://openrouter.ai:444/api/v1']) {
      expect(providerUsage({ ...account, baseUrl }, { cost }).reported).toEqual({ amount: cost, currency: null });
    }
    expect(providerUsage({ ...account, baseUrl: 'https://openrouter.ai/api/v1' }, { cost, currency: 'tokens' }).reported).toEqual({ amount: cost, currency: null });
  });

  test.each(['', 'usd', 'US$', 'ZZZ', 'XXX', 0, false])('an unusable explicit unit %s does not become a free known-currency charge', unit => {
    const reported = providerUsage(account, { cost: 0, currency: unit }).reported;
    expect(reported).toEqual({ amount: 0, currency: null });
    expect(chargeFor({ reported, estimate: estimate({}) })).toBeNull();
  });

  test.each([0, 0.125])('valid reported %s wins without adding or converting the EUR estimate', amount => {
    expect(chargeFor({ reported: { amount, currency: 'USD' }, estimate: priced })).toEqual({ source: 'reported', amount, currency: 'USD' });
  });

  test.each(invalidCosts)('an invalid %s reported amount cannot win the projection', (_name, amount) => {
    expect(chargeFor({ reported: { amount, currency: 'USD' } as Money, estimate: priced })).toEqual({ source: 'estimated', amount: 1.25, currency: 'EUR' });
  });

  test('a partial known subtotal or an unpriced record is never selected as a charge', () => {
    const partial = estimate({ inputTokens: 10 }, tariff);
    expect(partial.knownSubtotal).toBeGreaterThan(0);
    expect(chargeFor({ reported: null, estimate: partial })).toBeNull();
    expect(chargeFor({ reported: null, estimate: estimate({}) })).toBeNull();
    expect(chargeFor({ reported: null, estimate: { ...priced, amount: 0, knownSubtotal: 0 } })).toEqual({ source: 'estimated', amount: 0, currency: 'EUR' });
  });
});

describe('v1 durable values and identities', () => {
  test('old rows keep their historical estimates and native zeros without invented metadata on load and save', () => {
    const old = state([
      request(),
      request({ id: 'native:1', usage: zeros, estimate: estimate(zeros, tariff) }),
      request({ id: 'unknown-unit', usageSource: 'provider', reported: { amount: 0, currency: null } }),
      request({ id: 'known-zero', usageSource: 'provider', usage: { ...zeros, totalTokens: 0, reasoningTokens: 0 }, reported: { amount: 0, currency: 'USD' }, estimate: estimate(zeros, tariff) }),
    ]);
    const source = JSON.stringify(old, null, 2);
    const path = stateFile(source);
    const store = new Store(path);
    expect(store.state).toEqual(old);
    expect(store.state.requests[0].estimate.amount).toBe(1.25);
    expect(store.state.requests[0]).not.toHaveProperty('native');
    expect(store.state.requests[0].usage).not.toHaveProperty('totalTokens');
    expect(store.state.requests[1].usage.inputTokens).toBe(0);
    expect(readFileSync(path, 'utf8')).toBe(source);
    store.save(store.state);
    expect(new Store(path).state).toEqual(old);
  });

  test('native optional dimensions and unverified-zero provenance survive atomic persistence', () => {
    const normalized = nativeUsage({ inputTokens: 0, outputTokens: 7, totalTokens: 7, reasoningTokens: 3, cacheReadTokens: 0, cacheWriteTokens: 0 });
    const row = request({
      id: 'native:7', usage: normalized.usage, partial: true,
      native: { ...native, eventType: 'assistant/attempt', unverifiedZeroDimensions: normalized.unverifiedZeroDimensions },
      estimate: estimate(normalized.usage, tariff),
    });
    const path = stateFile(JSON.stringify(state([])));
    new Store(path).save(state([row]));
    expect(new Store(path).state).toEqual(state([row]));
    expect(new Store(path).state.requests[0].reported).toBeNull();
  });

  test.each([
    ['negative total', { totalTokens: -1 }], ['null total', { totalTokens: null }],
    ['unsafe total', { totalTokens: Number.MAX_SAFE_INTEGER + 1 }], ['string reasoning', { reasoningTokens: '3' }],
    ['fractional reasoning', { reasoningTokens: 0.5 }], ['unknown dimension', { hiddenTokens: 8 }],
  ])('rejects stored %s rather than silently dropping it', (_name, usage) => {
    rejectState(JSON.stringify({ ...state(), requests: [{ ...request(), usage }] }));
  });

  test.each([
    ['null', null], ['missing provider', { ...native, provider: undefined }],
    ['negative seq', { ...native, seq: -1 }], ['string turn', { ...native, turn: '0' }],
    ['fractional step', { ...native, step: 0.5 }], ['unsupported event', { ...native, eventType: 'user/message' }],
    ['unsupported field', { ...native, extra: true }], ['non-array zeros', { ...native, unverifiedZeroDimensions: 'inputTokens' }],
    ['duplicate zeros', { ...native, unverifiedZeroDimensions: ['inputTokens', 'inputTokens'] }],
    ['optional zero provenance', { ...native, unverifiedZeroDimensions: ['cacheReadTokens'] }],
  ])('rejects %s native metadata without rewriting the ledger', (_name, metadata) => {
    rejectState(JSON.stringify({ ...state(), requests: [{ ...request({ id: 'native:7' }), native: metadata }] }));
  });

  test('rejects native provenance inconsistent with the recorded facts', () => {
    for (const row of [
      request({ id: 'native:7', usageSource: 'provider', native }),
      request({ id: 'native:7', native: { ...native, eventType: 'assistant/attempt' }, partial: false }),
      request({ id: 'native:8', native }),
      request({ id: 'native:7', native: { ...native, unverifiedZeroDimensions: ['inputTokens'] }, usage: { inputTokens: 0 } }),
    ]) rejectState(JSON.stringify(state([row])));
  });

  test.each([-1, '0', null])('rejects stored invalid money %s rather than coercing it', amount => {
    rejectState(JSON.stringify({ ...state(), requests: [{ ...request(), reported: { amount, currency: 'USD' } }] }));
  });

  test('rejects nonfinite JSON numeric amounts and optional counts without replacing the input', () => {
    const source = JSON.stringify(state([request({ usage: { totalTokens: 99 }, reported: { amount: 9, currency: 'USD' } })]));
    rejectState(source.replace('"amount":9', '"amount":1e400'));
    rejectState(source.replace('"totalTokens":99', '"totalTokens":1e400'));
  });

  test('an explicit null workspace remains ungrouped, distinct from a string workspace', () => {
    const ungrouped = { ...scope, workspaceId: null };
    expect(scopeValue(ungrouped)).toEqual(ungrouped);
    expect(scopeKey(ungrouped)).not.toBe(scopeKey({ ...scope, workspaceId: 'null' }));
    const input = state([request({ scope: ungrouped })]);
    input.routes = [{ ...input.routes[0], scope: ungrouped }];
    expect(new Store(stateFile(JSON.stringify(input))).state).toEqual(input);
  });

  test.each([undefined, '', false, 0])('a missing or invalid workspace %s is never inferred as null', workspaceId => {
    const invalid = { ...scope, workspaceId };
    expect(() => scopeValue(invalid as Scope)).toThrow('invalid workspace id');
    rejectState(JSON.stringify({ ...state(), requests: [{ ...request(), scope: invalid }] }));
    rejectState(JSON.stringify({ ...state(), routes: [{ ...state().routes[0], scope: invalid }] }));
  });

  test('rejects duplicate scope/request identities, including identical repeated records', () => {
    for (const second of [request(), request({ model: 'other-model' })]) rejectState(JSON.stringify(state([request(), second])));
  });

  test.each([undefined, native])('native sequence identity spans workspaces even with metadata %s', metadata => {
    const row = request({ id: 'native:7', native: metadata });
    rejectState(JSON.stringify(state([row, { ...row, scope: { ...scope, workspaceId: null } }])));
  });

  test('request and native identities remain isolated by host/session, and provider IDs by complete scope', () => {
    const row = request({ id: 'native:7' });
    const input = state([
      row,
      { ...row, scope: { ...scope, hostId: 'host-b' } },
      { ...row, scope: { ...scope, sessionId: 'session-b' } },
      request({ id: 'provider-a', usageSource: 'provider' }),
      request({ id: 'provider-a', usageSource: 'provider', scope: { ...scope, workspaceId: null } }),
    ]);
    expect(new Store(stateFile(JSON.stringify(input))).state).toEqual(input);
  });

  test('rejects ambiguous stored host/session routes even when workspace scopes differ', () => {
    const input = state();
    input.routes.push({ ...input.routes[0], scope: { ...scope, workspaceId: null } });
    rejectState(JSON.stringify(input));
  });

  test('the same session name on different hosts is not an ambiguous route', () => {
    const input = state();
    input.routes.push({ ...input.routes[0], scope: { ...scope, hostId: 'host-b' } });
    expect(new Store(stateFile(JSON.stringify(input))).state.routes).toEqual(input.routes);
  });
});
