import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { estimate, providerUsage, type Account, type Usage, type Tariff } from '../src/index.js';

interface CapturedEstimate {
  input: { usage: Usage; tariff?: Tariff };
  value: ReturnType<typeof estimate>;
}
interface CapturedProviderUsage {
  input: { account: Account; payload: unknown };
  value: ReturnType<typeof providerUsage>;
}

test('the W1 frozen cost contract is produced by the same callable implementation', () => {
  // Sole cross-host fixture owned by W1; no second public schema in this package.
  const shared = JSON.parse(readFileSync(new URL('../../../../contracts/protocol/samples.json', import.meta.url), 'utf8')) as { cases: Record<string, CapturedEstimate | CapturedProviderUsage> };
  for (const id of ['cost-snapshot', 'cost-partial', 'cost-unknown-tariff']) {
    const sample = shared.cases[id] as CapturedEstimate;
    expect(estimate(sample.input.usage, sample.input.tariff)).toEqual(sample.value);
  }
  const reported = shared.cases['cost-reported-unknown-unit'] as CapturedProviderUsage;
  expect(providerUsage(reported.input.account, reported.input.payload)).toEqual(reported.value);
});
