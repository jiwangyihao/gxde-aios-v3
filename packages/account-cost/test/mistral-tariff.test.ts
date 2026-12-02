import { expect, test } from 'bun:test';
import { mistralCatalogRate } from '../src/mistral-tariff.js';

const aliases = ['mistral-large-latest', 'mistral-large-4', 'mistral-large-4-0'];
const fromInclusive = Date.parse('2026-12-01T13:27:40Z');
const untilExclusive = Date.parse('2026-12-03T00:00:00Z');
const expectedRate = {
  currency: 'USD',
  source: 'https://docs.mistral.ai/inference/pricing?currency=usd',
  input: 0.7,
  output: 2.1,
  cachedRead: 0.07,
  version: 'mistral-large-4-global-usd-63339dab3340-2026-12-02',
  fromInclusive,
  untilExclusive,
  timeZone: 'UTC',
  band: 'standard',
} as const;

test.each(aliases)('%s has the cited global standard USD prices per million tokens', (model) => {
  expect(mistralCatalogRate(model, Date.parse('2026-12-02T12:00:00Z'))).toEqual(expectedRate);
  // Cache writes are not independently quoted by these public tariffs.
  expect(mistralCatalogRate(model, fromInclusive)).not.toHaveProperty('cachedWrite');
});

test.each(aliases)('%s is priced only inside the all-alias evidence window', (model) => {
  expect(mistralCatalogRate(model, fromInclusive - 1)).toBeUndefined();
  expect(mistralCatalogRate(model, fromInclusive)).toEqual(expectedRate);
  expect(mistralCatalogRate(model, fromInclusive + 1)).toEqual(expectedRate);
  expect(mistralCatalogRate(model, untilExclusive - 1)).toEqual(expectedRate);
  expect(mistralCatalogRate(model, untilExclusive)).toBeUndefined();
  expect(mistralCatalogRate(model, untilExclusive + 1)).toBeUndefined();
});

test.each([
  '',
  'Mistral-large-latest',
  'mistral-Large-4-0',
  'mistral-large',
  'mistral-large-latest ',
  ' mistral-large-4',
  'mistral-large-4-0\n',
  'mistral-large-4-0-26-10',
  'mistral-large-4-1',
  'mistral-large-3',
  'mistral-large-latest:free',
  'mistral-small-latest',
  'deepseek-v4-pro',
])('rejects unsupported or near alias %j', (model) => {
  expect(mistralCatalogRate(model, fromInclusive)).toBeUndefined();
});

test('mutating a returned tariff cannot change later prices or their evidence window', () => {
  const rate = mistralCatalogRate(aliases[0], fromInclusive)!;
  for (const [key, value] of Object.entries({
    currency: 'EUR',
    source: 'https://example.invalid/pricing',
    input: 99,
    output: 99,
    cachedRead: 99,
    cachedWrite: 99,
    version: 'unrelated-product',
    fromInclusive: 0,
    untilExclusive: 0,
    timeZone: 'Asia/Shanghai',
    band: 'peak',
  })) {
    // Reflect.set also exercises frozen values without throwing in strict mode.
    Reflect.set(rate, key, value);
  }
  for (const model of aliases) {
    expect(mistralCatalogRate(model, fromInclusive)).toEqual(expectedRate);
    expect(mistralCatalogRate(model, untilExclusive - 1)).toEqual(expectedRate);
    expect(mistralCatalogRate(model, fromInclusive - 1)).toBeUndefined();
    expect(mistralCatalogRate(model, untilExclusive)).toBeUndefined();
  }
});
