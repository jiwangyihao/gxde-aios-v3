import {test, expect} from 'bun:test';
import {runF064} from './f064-two-origins.mjs';

test.skipIf(process.platform !== 'linux')('F064 keeps complementary metadata origin-owned through native discovery, adoption, request and cold history', async () => {
  const {live, cold} = await runF064();
  const [a, b] = live.rows;
  expect(a.origin).not.toBe(b.origin);
  expect(a.model).toBe('mistral-large-4');
  expect(b.model).toBe(a.model);
  expect(a.route.contextWindow).toBe(16384);
  expect(Object.hasOwn(a.route, 'pricing')).toBe(false);
  expect(a.estimatedCost).toBeNull();
  expect(Object.hasOwn(b.route, 'contextWindow')).toBe(false);
  expect(b.estimatedCost.amount).toBeCloseTo(0.000608, 12);
  expect(b.estimatedCost.currency).toBe('CAD');
  expect(b.estimatedCost.perTokens).toBe(1_000_000);
  expect(b.estimatedCost.rate).toEqual(b.route.pricing);
  expect(b.estimatedCost.rate.origin).toBe(b.origin);
  expect(b.estimatedCost.source).toBe('provider');
  expect(b.estimatedCost.rate.cachedRead).toBe(1);
  expect(Object.hasOwn(b.estimatedCost.rate, 'cachedWrite')).toBe(false);
  expect(cold.rows).toEqual(live.rows);
}, 65000);

test.skipIf(process.platform !== 'linux')('F064/W8 native custom denominators preserve explicit zero rates and never reprice frozen history', async () => {
  const {live, cold} = await runF064({denominators: true});
  const [a, b] = live.rows;
  expect(a.estimatedCost.perTokens).toBe(1000);
  expect(b.estimatedCost.perTokens).toBe(1_000_000);
  expect(a.estimatedCost.currency).toBe('CAD');
  expect(a.estimatedCost.amount).toBeCloseTo(0.608, 12);
  expect(b.estimatedCost.amount).toBeCloseTo(0.000608, 12);
  expect(a.estimatedCost.source).toBe('custom');
  expect(a.estimatedCost.rate.cachedRead).toBe(0);
  expect(a.estimatedCost.rate.cachedWrite).toBe(0);
  expect(a.estimatedCost.rate.origin).toBe(a.origin);
  expect(b.estimatedCost.rate.origin).toBe(b.origin);
  expect(Object.hasOwn(b.estimatedCost.rate, 'cachedWrite')).toBe(false);
  expect(cold.rows).toEqual(live.rows);
}, 65000);
