import { estimate, providerUsage, type Account, type Usage, type Tariff } from '../src/index.js';

// Deterministic public-function capture for W1/W4; synthetic inputs only, not a public wire.
const provenance = {
  kind: 'captured-function', origin: 'gxde-extension',
  source: [
    'gxde-aios-plugins/packages/account-cost/src/index.ts',
    'gxde-aios-plugins/packages/account-cost/src/accounting.ts',
    'bun run packages/account-cost/test/capture-cost.ts',
  ],
};
const scope = { hostId: 'fixture-host', workspaceId: 'fixture-workspace', sessionId: 'fixture-session' };
const complete: { usage: Usage; tariff: Tariff } = {
  usage: { inputTokens: 600, outputTokens: 200, cacheReadTokens: 400, cacheWriteTokens: 0 },
  tariff: { currency: 'USD', source: 'synthetic fixture / per million tokens', input: 2, output: 8, cachedRead: 0.5 },
};
const partial: { usage: Usage; tariff: Tariff } = {
  usage: { inputTokens: 600, outputTokens: 200 },
  tariff: { currency: 'CNY', source: 'synthetic fixture / per million tokens', input: 2, output: 8 },
};
const account: Account = {
  id: 'synthetic-account', name: 'Synthetic account', providerId: 'synthetic-gateway', protocol: 'openai',
  baseUrl: 'https://fixture.invalid/v1', credentialRef: 'SYNTHETIC_UNCONFIGURED_REF', models: [],
};
const payload = { prompt_tokens: 1000, completion_tokens: 200, prompt_cache_hit_tokens: 400, cost: 0.05 };
console.log(JSON.stringify({
  'cost-snapshot': { provenance, scope, input: complete, value: estimate(complete.usage, complete.tariff), expect: { status: 'priced', amount: 0.003, currency: 'USD', officialBilling: false } },
  'cost-partial': { provenance, scope, input: partial, value: estimate(partial.usage, partial.tariff), expect: { status: 'partial', amount: null, unknownIsNotZero: true } },
  'cost-unknown-tariff': { provenance, scope, input: { usage: complete.usage }, value: estimate(complete.usage), expect: { status: 'unpriced', currency: null, amount: null } },
  'cost-reported-unknown-unit': { provenance, scope, input: { account, payload }, value: providerUsage(account, payload), expect: { reportedAmount: 0.05, reportedCurrency: null, conversion: false } },
}, null, 2));
