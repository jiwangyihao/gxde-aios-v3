// Actual installed Cordis plugin and local ledger. No DSH inference runtime, credentials or supplier traffic.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import * as plugin from 'gxde-plugin-account-cost';

const mode = process.argv[2];
assert.ok(mode === 'record' || mode === 'read');
const root = process.cwd();
assert.equal(root, process.env.HOME);
assert.equal(join(root, 'dsh'), process.env.DSH_HOME);
assert.equal(process.version, 'v24.12.0');
process.env.TZ = mode === 'record' ? 'America/Los_Angeles' : 'UTC';
process.umask(0o077);
const ctx = new Context(), statePath = join(root, 'rates.json');
const scope = { hostId: 'offline-host', workspaceId: 'workspace', sessionId: 'tariff-samples' };
const model = 'deepseek-v4-flash', mistral = 'mistral-large-latest';
const usage = { inputTokens: 200, outputTokens: 100, cacheReadTokens: 800, cacheWriteTokens: 0 };
const at = Date.parse, peak = at('2026-12-02T03:59:59.999Z'), noon = peak + 1;
const delta = (got, want) => { assert.equal(typeof got, 'number'); assert.ok(Math.abs(got - want) < 1e-12, got + ' != ' + want); };
const account = (id, baseUrl, protocol = 'openai', models = []) => ({ id, name: id, providerId: 'same-brand', protocol,
  baseUrl, credentialRef: 'UNCONFIGURED_FOR_QUOTE', billing: 'none', models });
async function checkNativeBinding(cost) {
  // Exercise the installed listeners with controlled metadata, not an SDK call or upstream response.
  const { mock } = await import('node:test');
  const { SessionStore, SessionId } = await import('@deepseek-ai/dsh-session');
  const { markAgentLoopRequest } = await import('@deepseek-ai/dsh-llm');
  await ctx.plugin(SessionStore);
  const session = ctx.sessions.create(SessionId('local-binding-check')), provider = 'offline-provider';
  const ledgerScope = { ...scope, sessionId: session.id };
  cost.saveAccount({ ...account('binding', 'https://api.deepseek.com'), nativeProvider: provider });
  cost.saveRoute(ledgerScope, 'binding', model);
  const identity = { sessionId: session.id, provider, model };
  const official = 'https://api.deepseek.com/v1';
  const note = (baseURL, props = {}) => {
    const headers = new Headers();
    assert.equal(ctx.waterfall('llm-pi-ai/request-headers', { ...identity, baseURL, ...props }, headers, () => headers), headers);
  };
  const open = (prepare, loop = true) => {
    const request = { ...identity, messages: [] };
    return ctx.waterfall('llm/stream', loop ? markAgentLoopRequest(request) : request, () => (async function* () {
      await prepare(); yield { type: 'usage', usage };
    })());
  };
  let step = 0;
  const settle = async stream => {
    const records = [];
    for await (const chunk of stream) records.push({ type: 'chunk', time: Date.now(), chunk });
    session.append('assistant/attempt', { turn: 0, step: step++, stream: records });
    const row = cost.listRequests(ledgerScope).at(-1);
    assert.equal(row.native.step, step - 1); assert.equal(row.reported, null);
    return row;
  };
  mock.timers.enable({ apis: ['Date'], now: peak });
  try {
    const eligible = open(() => note(official));
    mock.timers.setTime(noon);
    const oldBand = await settle(eligible);
    assert.equal(oldBand.requestedAt, peak); assert.equal(oldBand.estimate.catalog.band, 'peak');
    assert.equal(oldBand.estimate.catalog.via, 'adapter-endpoint'); delta(oldBand.estimate.amount, 0.001232);
    const nextBand = await settle(open(() => note(official)));
    assert.equal(nextBand.requestedAt, noon); assert.equal(nextBand.estimate.catalog.band, 'off-peak'); delta(nextBand.estimate.amount, 0.000616);
    // Same session/model in a nested one-shot is NOT a receipt for the outer request.
    const missing = await settle(open(async () => {
      for await (const inner of open(() => note(official), false)) assert.equal(inner.type, 'usage');
      note(official, { sessionId: 'different-session' }); note(official, { purpose: 'auxiliary' });
    }));
    const moved = await settle(open(() => { note('https://gateway.invalid/v1'); note(official); }));
    for (const row of [missing, moved]) { assert.equal(row.estimate.amount, null); assert.equal(row.estimate.catalogUnavailable, 'endpoint-unverified'); }
    return { kind: 'controlled Cordis metadata; no model adapter or provider request', rows: cost.listRequests(ledgerScope) };
  } finally { mock.timers.reset(); }
}

let fetchCalls = 0;
// Test-process guard: even a future accidental discovery or balance probe must not leave the machine.
globalThis.fetch = async () => { fetchCalls++; throw new Error('Offline tariff consumer attempted a fetch'); };
try {
  const beforeCold = mode === 'read' && await readFile(statePath);
  await ctx.plugin(LocalCredentials, { path: join(root, 'empty-credentials.yaml'), dshHome: process.env.DSH_HOME, watch: false });
  await ctx.plugin(plugin, { statePath, hostId: scope.hostId });
  const cost = ctx.get('gxdeAccountCost'); assert.ok(cost);
  const firstInput = { id: 'mistral', model: mistral, accountId: 'm', usage, requestedAt: peak };
  if (mode === 'record') {
    cost.saveAccount(account('m', 'https://api.mistral.ai/v1'));
    cost.saveAccount(account('d', 'https://api.deepseek.com'));
    // Same model/brand is not proof of the priced deployment or billing product.
    const exclusions = [];
    for (const [base, protocol, modelId] of [
      ['https://gateway.invalid/v1', 'openai', mistral], ['https://api.mistral.ai.evil.invalid/v1', 'openai', mistral],
      ['https://api.mistral.ai:444/v1', 'openai', mistral], ['https://api.mistral.ai/region/eu', 'openai', mistral],
      ['https://api.mistral.ai/v1/batch', 'openai', mistral], ['https://api.deepseek.com/private', 'openai', model],
      ['https://api.deepseek.com/anthropic', 'openai', model], ['https://api.mistral.ai/v1', 'gemini', mistral],
    ]) {
      cost.saveAccount(account('other', base, protocol));
      const q = cost.estimateRequest('other', modelId, usage, peak);
      assert.equal(q.amount, null); assert.equal(q.catalogUnavailable, 'non-catalog-endpoint');
      exclusions.push({ base, protocol, reason: q.catalogUnavailable });
    }
    cost.saveAccount(account('d-messages', 'https://api.deepseek.com/anthropic/', 'anthropic'));
    delta(cost.estimateRequest('d-messages', model, usage, peak).amount, 0.001232);
    for (const t of [NaN, Infinity, 123.5, '2026-12-02', null]) assert.throws(() => cost.estimateRequest('m', mistral, usage, t), /requestedAt/);
    for (const [id, mdl, when] of [['m', 'mistral-large-next', peak], ['d', 'deepseek-chat', noon], ['m', mistral, at('2026-12-03T00:00:00Z')], ['d', model, at('2026-12-02T16:00:00Z')]]) {
      const q = cost.estimateRequest(id, mdl, usage, when); assert.equal(q.catalogUnavailable, 'no-covered-rate'); assert.equal(q.amount, null);
    }
    const incWrites = cost.estimateRequest('m', mistral, { ...usage, inputTokens: 180, cacheWriteTokens: 20 }, peak);
    assert.equal(incWrites.amount, null); assert.deepEqual(incWrites.missingPrices, ['cachedWrite']);
    delta(incWrites.knownSubtotal, 0.000392);
    assert.deepEqual(cost.listRequests(scope), [], 'quotes must not create consumption');
    const rows = [cost.recordRequest(scope, firstInput)]; delta(rows[0].estimate.amount, 0.000406);
    for (const [id, mdl, instant, amount] of [
      ['aug-saturday', model, '2026-08-22T02:00:00Z', 0.00158], ['aug-sunday', model, '2026-08-23T02:00:00Z', 0.00079],
      ['before-cut', model, '2026-09-10T03:59:59.999Z', 0.00158], ['at-cut', model, '2026-09-10T04:00:00Z', 0.000616],
      ['holiday', model, '2026-10-07T02:00:00Z', 0.000616], ['workday', model, '2026-10-08T02:00:00Z', 0.001232],
      ['pro', 'deepseek-v4-pro', '2026-12-02T02:00:00Z', 0.00474], ['pro-noon', 'deepseek-v4-pro', '2026-12-02T04:00:00Z', 0.00237],
    ]) {
      const row = cost.recordProviderUsage(scope, 'd', mdl, id, { prompt_tokens: 1000, completion_tokens: 100, prompt_cache_hit_tokens: 800 }, false, at(instant));
      assert.deepEqual(row.usage, usage); delta(row.estimate.amount, amount);
      assert.deepEqual(row.estimate, cost.estimateRequest('d', mdl, usage, at(instant)));
      assert.equal(row.estimate.catalog.perTokens, 1_000_000); assert.equal(row.estimate.catalog.via, 'configured-account'); rows.push(row);
    }
    const undated = cost.recordRequest(scope, { id: 'undated', accountId: 'd', model, usage });
    assert.equal(undated.estimate.catalogUnavailable, 'request-time-unknown'); assert.equal(undated.estimate.amount, null);
    const partial = cost.recordRequest(scope, { id: 'missing-usage', accountId: 'd', model, requestedAt: noon, usage: { inputTokens: 200, outputTokens: 100, cacheReadTokens: 800 } });
    assert.equal(partial.estimate.amount, null); assert.equal(partial.estimate.status, 'partial'); assert.deepEqual(partial.estimate.missingDimensions, ['cacheWriteTokens']);
    const future = cost.recordRequest(scope, { id: 'unsupported-day', accountId: 'm', model: mistral, usage, requestedAt: at('2027-01-01T02:00:00Z') });
    assert.equal(future.estimate.catalogUnavailable, 'no-covered-rate'); assert.equal(future.estimate.amount, null);
    const customAccount = pricing => account('m', 'https://api.mistral.ai/v1', 'openai', [{ id: mistral, pricing }]);
    cost.saveAccount(customAccount({ source: 'explicit incomplete user price', currency: 'EUR', input: 10, output: 20 }));
    const onlyCustom = cost.estimateRequest('m', mistral, usage, peak);
    assert.equal(onlyCustom.amount, null); assert.deepEqual(onlyCustom.missingPrices, ['cachedRead']); assert.equal(onlyCustom.catalog, undefined);
    cost.saveAccount(customAccount({ source: 'explicit local plan', currency: 'EUR', input: 10, output: 20, cachedRead: 2 }));
    const custom = cost.recordRequest(scope, { ...firstInput, id: 'custom' }); delta(custom.estimate.amount, 0.0056);
    assert.equal(custom.estimate.currency, 'EUR'); assert.equal(custom.estimate.catalog, undefined);
    assert.deepEqual(cost.recordRequest(scope, firstInput), rows[0]);
    assert.throws(() => cost.recordRequest(scope, { ...firstInput, requestedAt: noon }), /conflicting request identity/);
    const readback = cost.listRequests(scope), summary = cost.summary(scope);
    assert.deepEqual(readback, [...rows, undated, partial, future, custom]);
    assert.ok(readback.every(row => row.reported === null)); assert.deepEqual(summary.reported, {});
    assert.deepEqual(Object.keys(summary.estimated).sort(), ['CNY', 'EUR', 'USD']); assert.equal(summary.unknownChargeRequests, 3);
    const dispatch = await checkNativeBinding(cost);
    console.log(JSON.stringify({ processId: process.pid, processZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      usage, scope, rows: readback, summary, exclusions, dispatch, fetchCalls }));
  } else {
    const rows = cost.listRequests(scope), original = rows.find(row => row.id === 'mistral');
    delta(original.estimate.amount, 0.000406); delta(cost.estimateRequest('m', mistral, usage, peak).amount, 0.0056);
    delta(cost.estimateRequest('d', model, usage, peak).amount, 0.001232);
    delta(cost.estimateRequest('d', model, usage, noon).amount, 0.000616);
    assert.deepEqual(cost.recordRequest(scope, firstInput), original); // idempotent even with a different active currency/tariff
    assert.deepEqual(await readFile(statePath), beforeCold);
    console.log(JSON.stringify({ processId: process.pid, processZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      rows, summary: cost.summary(scope), ledgerBytesUnchanged: true, fetchCalls }));
  }
  assert.equal(fetchCalls, 0);
} finally { await ctx.fiber.dispose(); }
