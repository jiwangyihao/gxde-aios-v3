// Only owned HTTP replies are fixtures; selection, requests, events and accounting are real Host services.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { credentialRef } from '@deepseek-ai/dsh-credentials';

const CN = 'p5-qwencloud-standard-cn';
const INTERNATIONAL = 'p5-qwencloud-standard-international';
const TOKEN = 'p5-qwencloud-token-plan';
const MODEL = 'qwen-plus';
const STANDARD_ONLY = 'p5-qwencloud-standard-only';
const CONTEXT_WINDOW = 262144;
const MODEL_NAME = 'QwenCloud synthetic shared model';
const dimensions = ['inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheWriteTokens', 'totalTokens', 'reasoningTokens'];
const wireTokens = {
  prompt_tokens: 31, completion_tokens: 7, total_tokens: 38,
  prompt_tokens_details: { cached_tokens: 9, cache_write_tokens: 4 },
};
const normalizedTokens = { inputTokens: 18, outputTokens: 7, cacheReadTokens: 9, cacheWriteTokens: 4, totalTokens: 38 };

function account(key, feature, path, ids) {
  return {
    key, feature, path,
    models: ids.map(id => ({ id, name: MODEL_NAME, input: ['text'], contextWindow: CONTEXT_WINDOW, maxTokens: 128 })),
    directory: ids.map(id => ({ id, display_name: MODEL_NAME, context_window: CONTEXT_WINDOW, max_tokens: 128, input_modalities: ['text'] })),
    config: { compat: { supportsFinishReason: true }, retryPolicy: { mode: 'normal', maxRetries: 0 } },
  };
}

export const accounts = [
  account(CN, 'F073', '/compatible-mode/v1', [MODEL, STANDARD_ONLY]),
  account(INTERNATIONAL, 'F073', '/compatible-mode/v1', [MODEL, STANDARD_ONLY]),
  account(TOKEN, 'F074', '/v1', [MODEL]),
];

const standardCases = [
  { label: 'cn-cny', key: CN, money: { cost: 0.125, currency: 'CNY' }, unit: 'CNY' },
  { label: 'international-usd', key: INTERNATIONAL, money: { cost: 0.25, currency: 'USD' }, unit: 'USD' },
  // Deliberately invert the region-looking labels: the explicit response unit must win.
  { label: 'cn-explicit-usd', key: CN, money: { cost: 0.5, currency: 'USD' }, unit: 'USD' },
  { label: 'international-explicit-cny', key: INTERNATIONAL, money: { cost: 0.75, currency: 'CNY' }, unit: 'CNY' },
  { label: 'cn-unit-absent', key: CN, money: { cost: 0.375 }, unit: null },
  { label: 'international-unit-unknown', key: INTERNATIONAL, money: { cost: 0.625, currency: 'XXX' }, unit: null },
];

function recordEvidence(record) {
  return {
    id: record.id, accountId: record.accountId, model: record.model, usageSource: record.usageSource,
    requestedAt: record.requestedAt ?? null, partial: record.partial,
    usage: Object.fromEntries(dimensions.filter(key => Object.hasOwn(record.usage, key)).map(key => [key, record.usage[key]])),
    reported: record.reported === null ? null : { amount: record.reported.amount, currency: record.reported.currency },
    estimate: {
      kind: record.estimate.kind, status: record.estimate.status, amount: record.estimate.amount,
      currency: record.estimate.currency, knownSubtotal: record.estimate.knownSubtotal,
      missingDimensions: record.estimate.missingDimensions, missingPrices: record.estimate.missingPrices,
    },
    native: record.native ? {
      provider: record.native.provider, seq: record.native.seq, turn: record.native.turn,
      step: record.native.step, eventType: record.native.eventType,
      unverifiedZeroDimensions: record.native.unverifiedZeroDimensions ?? [],
    } : null,
  };
}

function sourceClaim(usage) {
  if (!usage) return null;
  return {
    source: 'owned-synthetic-http-response', prompt_tokens: usage.prompt_tokens,
    completion_tokens: usage.completion_tokens, total_tokens: usage.total_tokens,
    cached_tokens: usage.prompt_tokens_details.cached_tokens,
    cache_write_tokens: usage.prompt_tokens_details.cache_write_tokens,
    costFieldPresent: Object.hasOwn(usage, 'cost'), cost: usage.cost ?? null,
    currencyFieldPresent: Object.hasOwn(usage, 'currency'), currency: usage.currency ?? null,
  };
}

function assertUnknownNativeMoney(summary, count) {
  assert.equal(summary.requests, count);
  assert.deepEqual(summary.reported, {});
  assert.deepEqual(summary.estimated, {});
  assert.deepEqual(summary.charged, {});
  assert.equal(summary.unknownReportedRequests, count);
  assert.equal(summary.unknownChargeRequests, count);
  assert.equal(summary.unpricedRequests, count);
}

async function assertIndependentCredentials(e, saved) {
  assert.equal(new Set(saved.map(item => item.credentialRef)).size, accounts.length);
  const values = new Set();
  for (const item of saved) {
    const resolved = await e.ctx.credentials.resolve(credentialRef(item.credentialRef));
    // Never put resolved values, references, headers or whole account objects in evidence/errors.
    assert.ok(typeof resolved?.value === 'string' && resolved.value.length > 0, 'Owned synthetic credential must resolve');
    assert.ok(!values.has(resolved.value), 'Each QwenCloud account must use a different synthetic credential');
    values.add(resolved.value);
  }
}

export async function run(e) {
  const saved = accounts.map(item => e.saved(item.key));
  assert.equal(new Set(saved.map(item => item.baseUrl)).size, accounts.length);
  await assertIndependentCredentials(e, saved);
  const catalogs = [];
  for (const [index, definition] of accounts.entries()) {
    const current = saved[index], endpoint = new URL(current.baseUrl);
    assert.ok(endpoint.protocol === 'http:' && ['127.0.0.1', '[::1]', 'localhost'].includes(endpoint.hostname), 'Only owned loopback endpoints are allowed');
    assert.ok(!endpoint.username && !endpoint.password && !endpoint.search && !endpoint.hash, 'Fixture endpoint must not carry credentials or query data');
    assert.ok(endpoint.pathname === definition.path, 'The account must retain its declared Standard or Token endpoint path');
    assert.equal(current.id, definition.key);
    assert.equal(current.nativeProvider, definition.key);
    assert.equal(current.protocol, 'openai');
    assert.ok(current.models.every(model => model.pricing === undefined), 'These scenarios must not turn local estimates into provider money');
    assert.deepEqual(current.models.map(model => model.id).sort(), definition.models.map(model => model.id).sort());
    const catalog = await e.catalog(definition.key);
    assert.ok(catalog.some(model => model.id === MODEL), 'Shared model must be available on every configured account');
    assert.equal(catalog.some(model => model.id === STANDARD_ONLY), definition.key !== TOKEN);
    const window = await e.cost.readModelWindow(definition.key, MODEL);
    assert.equal(window.runtimeWindow, CONTEXT_WINDOW);
    assert.equal(window.catalogWindow, CONTEXT_WINDOW);
    catalogs.push({ accountId: definition.key, provider: current.nativeProvider, modelIds: catalog.map(model => model.id),
      modelLabel: MODEL_NAME, endpointPath: endpoint.pathname, runtimeWindow: window.runtimeWindow, catalogWindow: window.catalogWindow });
  }

  let active;
  for (const definition of accounts) {
    e.handle(definition.key, async ({ body, res, receipt }) => {
      const pending = active;
      assert.ok(pending && pending.key === definition.key, 'A native request reached an unselected account; fallback is not allowed');
      assert.equal(++pending.received, 1, 'Exactly one HTTP attempt is allowed per native turn');
      assert.ok(receipt.accountId === definition.key && receipt.method === 'POST', 'Wrong receiver account or HTTP method');
      assert.ok(receipt.path === definition.path + '/chat/completions', 'Wrong selected endpoint path');
      assert.ok(receipt.credentialMatched === true && receipt.cookieAbsent === true, 'Receiver credential isolation failed');
      assert.ok(body.model === MODEL && body.stream === true, 'Native request model/stream mismatch');
      assert.ok(Array.isArray(body.messages), 'Native messages are required');
      let matches = 0;
      for (const message of body.messages) {
        if (message.role === 'assistant') matches = 0;
        if (message.role !== 'user') continue;
        if (typeof message.content === 'string') matches += Number(message.content.includes(pending.marker));
        else if (Array.isArray(message.content)) {
          for (const part of message.content) if (part.type === 'text' && typeof part.text === 'string') matches += Number(part.text.includes(pending.marker));
        }
      }
      assert.equal(matches, 1, 'The current native user turn must carry this session/request marker exactly once');
      Object.assign(receipt, {
        feature: pending.feature, case: pending.label, requestId: pending.requestId, sessionId: pending.scope.sessionId,
        model: MODEL, stream: true, markerMatched: true, responseStatus: pending.status,
      });
      if (pending.status === 401) {
        res.writeHead(401, { 'content-type': 'application/json' }).end(JSON.stringify({
          error: { type: 'p5_token_plan_refusal', code: 'p5_token_plan_refusal', message: 'Owned Token Plan fixture refuses this known model request' },
        }));
        return;
      }
      const usage = pending.wire;
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
      const chunk = (delta, finish_reason, counts) => res.write('data: ' + JSON.stringify({
        id: 'p5-qwencloud-' + pending.requestId, object: 'chat.completion.chunk', created: 1700000000, model: MODEL,
        choices: [{ index: 0, delta, finish_reason }], ...(counts ? { usage: counts } : {}),
      }) + '\n\n');
      chunk({ role: 'assistant', content: pending.reply }, null);
      chunk({}, 'stop', usage);
      res.end('data: [DONE]\n\n');
      pending.emittedUsage = usage;
    });
  }

  async function turn(scope, key, feature, label, money = {}, status = 200) {
    const receiptStart = e.receipts.length, beforeLedger = e.cost.listRequests(scope);
    const selected = await e.select(scope, key, MODEL);
    assert.equal(selected.provider, key);
    assert.equal(selected.model, MODEL);
    assert.equal(e.receipts.length, receiptStart, 'Selection alone must not dispatch a provider request');
    const { cursor } = await e.rpc('session/state', { request: { sessionId: scope.sessionId } });
    const requestId = randomUUID();
    const pending = active = {
      scope, key, feature, label, requestId, status, received: 0,
      marker: 'P5 QwenCloud ' + label + ' ' + requestId,
      reply: 'Owned QwenCloud acknowledgement ' + requestId, wire: { ...wireTokens, ...money },
    };
    try {
      const prompt = await e.rpc('session/prompt', { request: {
        sessionId: scope.sessionId, requestId, mode: 'queue', content: [{ type: 'text', text: pending.marker }],
      } });
      assert.ok(prompt.accepted, 'Native Host must accept the prompt');
      const wait = await e.rpc('session/wait', { request: { sessionId: scope.sessionId, timeoutMs: 5000 } });
      e.assertReceivers();
      assert.equal(wait.reason, 'idle');
    } finally {
      active = undefined;
    }
    const receipts = e.receipts.slice(receiptStart), log = await e.events(scope), events = log.filter(event => event.seq > cursor);
    assert.equal(receipts.length, 1, 'No retry, discovery or fallback receipt may accompany the selected native request');
    assert.equal(pending.received, 1);
    const [receipt] = receipts;
    assert.ok(receipt.accountId === key && receipt.requestId === requestId && receipt.sessionId === scope.sessionId, 'Receipt must correlate with this native request');
    const users = events.filter(event => event.type === 'user/message' && event.data.source?.rpcId === requestId);
    const attempts = events.filter(event => event.type === 'assistant/message' || event.type === 'assistant/attempt');
    const ends = events.filter(event => event.type === 'turn/end');
    const selection = log.findLast(event => event.type === 'model/selection' && event.seq <= cursor);
    assert.ok(selection && selection.data.provider === key && selection.data.model === MODEL, 'Native selection event must identify this account/model');
    assert.equal(users.length, 1);
    assert.equal(attempts.length, 1);
    assert.equal(ends.length, 1);
    const [user] = users, [attempt] = attempts, [end] = ends;
    const header = log.findLast(event => event.type === 'request/header' && event.seq < attempt.seq);
    assert.ok(header, 'The native attempt must have an effective request header');
    assert.equal(header.data.header.config.provider, key);
    assert.equal(header.data.header.config.model, MODEL);
    assert.ok(user.seq < attempt.seq && header.seq < attempt.seq && attempt.seq < end.seq, 'The effective header must precede the native attempt and settlement');
    assert.equal(events.filter(event => event.type === 'tool/call' || event.type === 'tool/result').length, 0);
    if (status === 200) {
      assert.equal(end.data.reason.kind, 'completed');
      assert.equal(attempt.type, 'assistant/message');
      assert.equal(attempt.data.message.source.provider, key);
      assert.equal(attempt.data.message.source.model, MODEL);
      assert.ok(attempt.data.message.content.map(part => part.type === 'text' ? part.text : '').join('') === pending.reply, 'Native assistant must expose the owned response');
      assert.ok(pending.emittedUsage, 'Successful fixture must actually send usage');
    } else {
      assert.equal(end.data.reason.kind, 'error');
      assert.ok(end.data.reason.error?.code === 'AUTH', 'Native 401 must remain an AUTH error, not a successful fallback');
      assert.ok(attempt.type === 'assistant/attempt' || attempt.data.interrupted === true, 'Refused request must remain an unsuccessful native attempt');
      if (end.data.reason.error.status !== undefined) assert.equal(end.data.reason.error.status, 401);
    }
    const ledger = e.cost.listRequests(scope);
    assert.equal(ledger.length, beforeLedger.length + 1, 'One native attempt must settle exactly once');
    assert.deepEqual(ledger.slice(0, beforeLedger.length), beforeLedger, 'Switching accounts must not rewrite earlier settlements');
    const record = ledger.at(-1);
    assert.equal(record.id, 'native:' + attempt.seq);
    assert.equal(record.scope.sessionId, scope.sessionId);
    assert.equal(record.accountId, key);
    assert.equal(record.model, MODEL);
    assert.equal(record.usageSource, 'native-normalized');
    assert.equal(record.native.provider, key);
    assert.equal(record.native.seq, attempt.seq);
    assert.equal(record.native.eventType, attempt.type);
    assert.equal(record.native.turn, attempt.data.turn);
    assert.equal(record.native.step, attempt.data.step);
    assert.equal(record.partial, status !== 200);
    assert.deepEqual(record.usage, status === 200 ? normalizedTokens : {});
    assert.equal(record.reported, null, 'Unsupported native cost/currency extensions must not become paid money');
    assert.equal(record.estimate.amount, null);
    assert.equal(record.estimate.currency, null);
    assert.equal(record.estimate.status, 'unpriced');
    assertUnknownNativeMoney(e.cost.summary(scope), ledger.length);
    const nativeError = status === 401 ? { code: end.data.reason.error.code, status: end.data.reason.error.status ?? null } : null;
    return {
      emittedUsage: pending.emittedUsage,
      evidence: {
        label, accountId: key, provider: key, model: MODEL, sessionId: scope.sessionId, requestId,
        sourceClaims: sourceClaim(pending.emittedUsage),
        selection: { seq: selection.seq, provider: selection.data.provider, model: selection.data.model },
        receiver: { id: receipt.id, accountId: receipt.accountId, method: receipt.method, path: receipt.path,
          model: receipt.model, stream: receipt.stream, requestId: receipt.requestId, sessionId: receipt.sessionId,
          credentialMatched: receipt.credentialMatched, cookieAbsent: receipt.cookieAbsent,
          markerMatched: receipt.markerMatched, responseStatus: receipt.responseStatus },
        nativeEvents: {
          user: { seq: user.seq, rpcId: user.data.source.rpcId },
          header: { seq: header.seq, reused: header.seq <= cursor, provider: header.data.header.config.provider, model: header.data.header.config.model },
          assistant: { seq: attempt.seq, type: attempt.type, turn: attempt.data.turn, step: attempt.data.step, replyMatched: status === 200 },
          terminal: { seq: end.seq, kind: end.data.reason.kind, error: nativeError },
        },
        settlement: recordEvidence(record),
        counts: { http: receipts.length, nativeAttempts: attempts.length, newSettlements: ledger.length - beforeLedger.length,
          standardReceipts: receipts.filter(item => item.accountId === CN || item.accountId === INTERNATIONAL).length,
          tokenReceipts: receipts.filter(item => item.accountId === TOKEN).length },
      },
    };
  }

  const standardScope = await e.session(), standardRows = [], comparisons = [];
  // These are explicitly non-native comparison ledgers, never a second settlement of a native request.
  // They demonstrate the trusted importer on captured response claims and are not added to native totals.
  const trustedScopes = new Map([CN, INTERNATIONAL].map(key => [key, {
    hostId: e.hostId, workspaceId: null, sessionId: 'p5-qwencloud-trusted-comparison-' + randomUUID(),
  }]));
  for (const scenario of standardCases) {
    const { evidence, emittedUsage } = await turn(standardScope, scenario.key, 'F073', scenario.label, scenario.money);
    standardRows.push(evidence);
    const scope = trustedScopes.get(scenario.key), id = 'trusted-comparison:' + evidence.requestId;
    const countBefore = e.cost.listRequests(scope).length;
    const record = e.cost.recordProviderUsage(scope, scenario.key, MODEL, id, emittedUsage);
    assert.equal(record.usageSource, 'provider');
    assert.equal(record.native, undefined);
    assert.deepEqual(record.usage, normalizedTokens);
    assert.deepEqual(record.reported, { amount: scenario.money.cost, currency: scenario.unit });
    assert.equal(record.estimate.amount, null);
    assert.equal(record.estimate.currency, null);
    assert.deepEqual(e.cost.recordProviderUsage(scope, scenario.key, MODEL, id, emittedUsage), record);
    assert.equal(e.cost.listRequests(scope).length, countBefore + 1, 'Re-importing a receipt must not charge it twice');
    assertUnknownNativeMoney(e.cost.summary(standardScope), standardRows.length);
    comparisons.push({ label: scenario.label, scopeKind: 'trusted-receipt-comparison-only', comparisonScope: scope,
      sourceReceiptId: evidence.receiver.id, sourceRequestId: evidence.requestId, includedInNativeTotals: false,
      sourceClaims: evidence.sourceClaims, record: recordEvidence(record), idempotentReimport: true });
  }
  const importedSummaries = [CN, INTERNATIONAL].map(key => {
    const scope = trustedScopes.get(key), summary = e.cost.summary(scope);
    const units = key === CN ? { CNY: { amount: 0.125, requests: 1 }, USD: { amount: 0.5, requests: 1 } }
      : { USD: { amount: 0.25, requests: 1 }, CNY: { amount: 0.75, requests: 1 } };
    assert.equal(summary.requests, 3);
    assert.deepEqual(summary.reported, units);
    assert.deepEqual(summary.estimated, {});
    assert.deepEqual(summary.charged, Object.fromEntries(Object.entries(units).map(([unit, value]) => [unit, {
      amount: value.amount, reportedRequests: value.requests, estimatedRequests: 0,
    }])));
    assert.equal(summary.unknownReportedRequests, 1);
    assert.equal(summary.unknownChargeRequests, 1);
    return { accountId: key, scopeKind: 'trusted-receipt-comparison-only', comparisonScope: scope, includedInNativeTotals: false, summary };
  });

  const switchingScope = await e.session();
  const standardSuccess = (await turn(switchingScope, CN, 'F074', 'switch-standard-success')).evidence;
  const tokenSuccess = (await turn(switchingScope, TOKEN, 'F074', 'switch-token-success')).evidence;
  const tokenRefusal = (await turn(switchingScope, TOKEN, 'F074', 'token-known-model-401', {}, 401)).evidence;
  assert.equal(tokenRefusal.counts.standardReceipts, 0);
  assert.equal(tokenRefusal.counts.tokenReceipts, 1);
  const { agent } = await e.ctx.sessionController.resolveAgent(switchingScope.sessionId);
  const selectedBefore = agent.model.current(), routeBefore = e.cost.getRoute(switchingScope);
  assert.equal(selectedBefore.provider, TOKEN);
  assert.equal(selectedBefore.model, MODEL);
  const receiptBefore = e.receipts.length, ledgerBefore = e.cost.listRequests(switchingScope);
  const { cursor } = await e.rpc('session/state', { request: { sessionId: switchingScope.sessionId } });
  const rejection = await e.rpcFrame('session/selectModel', { request: {
    sessionId: switchingScope.sessionId, provider: TOKEN, model: STANDARD_ONLY,
  } });
  e.assertReceivers();
  assert.equal(rejection.result.ok, false);
  assert.ok(rejection.result.error.code === 'session/model-unavailable', 'Token must reject a Standard-only model natively');
  assert.equal(rejection.result.error.details.provider, TOKEN);
  assert.equal(rejection.result.error.details.model, STANDARD_ONLY);
  const afterRejection = (await e.events(switchingScope)).filter(event => event.seq > cursor);
  assert.equal(e.receipts.length, receiptBefore, 'Unsupported Token selection must make no HTTP request');
  assert.deepEqual(agent.model.current(), selectedBefore, 'Unsupported Token model must not select Standard implicitly');
  assert.deepEqual(e.cost.getRoute(switchingScope), routeBefore);
  assert.deepEqual(e.cost.listRequests(switchingScope), ledgerBefore);
  assert.equal(afterRejection.filter(event => ['model/selection', 'request/header', 'assistant/message', 'assistant/attempt', 'turn/end'].includes(event.type)).length, 0);
  assert.deepEqual(ledgerBefore.map(record => record.accountId), [CN, TOKEN, TOKEN]);
  const switchingSummary = e.cost.summary(switchingScope);
  assertUnknownNativeMoney(switchingSummary, 3);
  assert.equal(switchingSummary.partialRequests, 1);
  const standardSummary = e.cost.summary(standardScope);
  assertUnknownNativeMoney(standardSummary, standardCases.length);
  assert.equal(standardSummary.partialRequests, 0);
  const credentialIndependence = { distinctReferences: true, distinctResolvedSyntheticValues: true, exactReceiverCredentialMatching: true };

  return {
    F073: {
      result: 'native-endpoints-verified-with-native-money-gap', catalogs: catalogs.filter(item => item.accountId !== TOKEN),
      credentialIndependence, sameModelAcrossAccounts: MODEL, nativeSessionId: standardScope.sessionId,
      nativeRows: standardRows, nativeSummary: standardSummary,
      nativeMoney: { providerMoneyPropagated: false, reportedAsPaid: false, localEstimatesUsed: false,
        unknownReportedRequests: standardSummary.unknownReportedRequests, unknownChargeRequests: standardSummary.unknownChargeRequests },
      trustedReceiptComparison: { nativeSettlement: false, includedInNativeTotals: false, rows: comparisons, summaries: importedSummaries },
      counts: { nativeHTTP: standardRows.reduce((sum, row) => sum + row.counts.http, 0), nativeSettlements: standardSummary.requests,
        trustedComparisonRecords: importedSummaries.reduce((sum, row) => sum + row.summary.requests, 0) },
      limits: [
        'CN/international are synthetic account labels and owned loopback paths, not vendor-region availability or billing evidence.',
        'Native DSH TokenUsage does not carry the fixture cost/currency extension: all native monetary amounts remain unknown, not paid or free.',
        'CNY/USD, inverted region labels, absent unit and XXX are verified only through real recordProviderUsage in separate comparison scopes; never sum those with native settlements.',
        'No real balance, charge, quota, entitlement, public endpoint or UI was exercised; no local tariff was configured.',
      ],
    },
    F074: {
      result: 'pass', catalog: catalogs.find(item => item.accountId === TOKEN), credentialIndependence,
      sessionId: switchingScope.sessionId, rows: [standardSuccess, tokenSuccess, tokenRefusal], summary: switchingSummary,
      unsupportedModel: { requestedProvider: TOKEN, requestedModel: STANDARD_ONLY, error: { code: rejection.result.error.code },
        selectedBefore: { provider: selectedBefore.provider, model: selectedBefore.model },
        selectedAfter: { provider: agent.model.current().provider, model: agent.model.current().model },
        receiptCountBefore: receiptBefore, receiptCountAfter: e.receipts.length, newHTTP: e.receipts.length - receiptBefore,
        nativeEventCount: afterRejection.length, ledgerCountBefore: ledgerBefore.length, ledgerCountAfter: e.cost.listRequests(switchingScope).length,
        routeUnchanged: true },
      counts: { nativeHTTP: standardSuccess.counts.http + tokenSuccess.counts.http + tokenRefusal.counts.http,
        nativeSettlements: switchingSummary.requests, refusalTokenHTTP: tokenRefusal.counts.tokenReceipts,
        refusalStandardHTTP: tokenRefusal.counts.standardReceipts, unsupportedModelHTTP: e.receipts.length - receiptBefore },
      limits: [
        'One real session switches Standard to a successfully exercised Token account; a later owned 401 produces the actual native AUTH terminal error with no Standard fallback.',
        'The unsupported model exists on Standard, not Token, and is rejected by the real native selector without a provider request.',
        'Retry policy is explicitly zero. This covers the configured known-model 401 and unavailable-model paths, not every vendor error or subscription policy.',
        'Only owned synthetic accounts were used. No live plan access, monetary settlement, UI or unrelated tool execution is claimed.',
      ],
    },
  };
}
