// Run only as /case/host.mjs token|dashboard under the supplied isolated launcher.
import { writeFileSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import { startRelay } from './fixture.mjs';

const mode = process.argv[2];
if (!['token', 'dashboard'].includes(mode) || process.argv.length !== 3) {
  process.stderr.write('relay-host: expected token or dashboard\n');
  process.exit(2);
}
const source = mode === 'token' ? '/api/usage/token/' : '/v1/dashboard/billing/usage';
const receiptPath = `/receipts/host-${mode}.json`;
const receipt = {
  mode, status: 'running', startedAt: Date.now(),
  circumstances: {
    host: 'stock-host-through-supplied-fixture', credentials: 'synthetic-managed',
    observations: 'official-view-and-authenticated-native-stream',
    authentication: 'checked-by-fixture-receiver-not-inferred-from-display',
    requestWindows: 'overlapping-query-windows-are-not-individual-upstream-ownership',
  },
  phases: [],
};
let lab, phase, receiverFailure, finalizing;
let lastRevision;
const clients = [], pending = new Set(), gates = new Set(), plans = new Map();
let statusPlan;

class Failure extends Error {
  constructor(code) { super(code); this.code = code; }
}
function need(condition, code) { if (!condition) throw new Failure(code); }
function codeOf(error, fallback) { return error instanceof Failure ? error.code : fallback; }
function save() {
  try { writeFileSync(receiptPath, JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 }); }
  catch {
    process.stderr.write('relay-host: receipt-write-failed\n');
    process.exit(1);
  }
}
async function bounded(action, milliseconds, code) {
  let timer;
  try {
    return await Promise.race([
      Promise.resolve().then(action),
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Failure(code)), milliseconds); }),
    ]);
  } finally { clearTimeout(timer); }
}
function route(path) {
  return path === '/api/status' ? 'status' : path === '/api/usage/token/' ? 'token'
    : path === '/v1/dashboard/billing/usage' ? 'dashboard' : 'unexpected';
}
function accountName(account) {
  return account === null ? 'anonymous' : account === 'A' ? 'first' : account === 'B' ? 'second' : 'unexpected';
}
function counts() {
  const result = { status: 0, token: 0, dashboard: 0, first: 0, second: 0, unexpected: 0 };
  for (const request of lab?.requests ?? []) {
    const endpoint = route(request.path), account = accountName(request.account);
    ++result[endpoint];
    if (account === 'first' || account === 'second') ++result[account];
    if ((endpoint === 'status' && account !== 'anonymous')
        || (endpoint !== 'status' && account !== 'first' && account !== 'second')) ++result.unexpected;
  }
  return result;
}
function requestWindow(start) {
  return lab.requests.slice(start).map(request => ({
    endpoint: route(request.path), credential: accountName(request.account),
    httpStatus: Number.isInteger(request.status) && request.status >= 100 && request.status <= 599 ? request.status : null,
  }));
}
function expectOperations(before, first, second = 0) {
  const total = first + second, now = counts();
  const expected = {
    status: mode === 'token' ? total : 0, token: mode === 'token' ? total : 0,
    dashboard: mode === 'dashboard' ? total : 0, first, second, unexpected: 0,
  };
  for (const key of Object.keys(expected)) need(now[key] - before[key] === expected[key], `requests.${key}`);
  need(!receiverFailure, receiverFailure ?? 'receiver.failed');
}
function gate() {
  let arrive, release;
  const result = {
    arrived: new Promise(resolve => { arrive = resolve; }),
    ready: new Promise(resolve => { release = resolve; }),
    released: false,
    arrive() { result.arrivedAt ??= Date.now(); arrive(); },
    release() {
      if (result.released) return;
      result.released = true;
      result.releasedAt = Date.now();
      release();
    },
  };
  gates.add(result);
  return result;
}
function sample(used, remaining) {
  const expected = { used: [{ amount: used, currency: 'USD' }] };
  if (mode === 'dashboard') return { body: { object: 'list', total_usage: used * 100, currency: 'USD' }, expected };
  expected.remaining = [{ amount: remaining, currency: 'USD' }];
  expected.unlimited = false;
  return {
    scale: { success: true, data: { quota_per_unit: 100, quota_display_type: 'USD' } },
    body: { success: true, data: { total_used: used * 100, total_available: remaining * 100, unlimited_quota: false } },
    expected,
  };
}
function arm(account, spec, { hold = false, status = 200, freshness } = {}) {
  const plan = { account, spec, status, freshness, gate: hold ? gate() : undefined, phase };
  plans.set(account, plan);
  statusPlan = plan;
  return plan;
}
async function respond({ path, account }) {
  const isStatus = path === '/api/status';
  const plan = isStatus ? statusPlan : plans.get(account);
  if ((isStatus && (mode !== 'token' || account !== null)) || (!isStatus && path !== source)
      || !plan || (!isStatus && account !== 'A' && account !== 'B')) {
    receiverFailure ??= 'receiver.unplanned-route-or-credential';
    return { status: 503, body: {} };
  }
  if (!isStatus && plan.gate) {
    plan.gate.arrive();
    await plan.gate.ready;
  }
  const now = Date.now(), status = isStatus ? 200 : plan.status;
  const headers = { 'cache-control': 'no-store' };
  const offered = { endpoint: route(path), credential: accountName(account), offeredAt: now, offeredStatus: status, cache: 'no-store' };
  if (plan.freshness) {
    const { maxAge, age } = plan.freshness;
    headers['cache-control'] = `private, max-age=${maxAge}`;
    headers.date = new Date(now).toUTCString();
    headers.age = String(age);
    Object.assign(offered, {
      cache: 'private-max-age', date: Date.parse(headers.date), ageSeconds: age, maxAgeSeconds: maxAge,
    });
  }
  plan.phase.responseOffers.push(offered);
  save();
  return { status, headers, body: isStatus ? plan.spec.scale : plan.spec.body };
}
const states = new Map([
  ['未配置', 'unconfigured'], ['未查询，请显式查询', 'unqueried'], ['账户已变化，请显式查询', 'unqueried'],
  ['查询中…', 'loading'], ['不支持此余额接口（HTTP 405）', 'unsupported'],
  ['服务暂不可用（HTTP 503）', 'unavailable'], ['查询超时或已取消', 'cancelled'],
]);
function money(rows) {
  need(Array.isArray(rows) && rows.length === 1, 'view.money-shape');
  return rows.map(row => {
    need(row && Number.isFinite(row.amount), 'view.money-amount');
    // Native panel merge-patches omit null members. An absent currency is not USD.
    const currency = Object.hasOwn(row, 'currency') ? row.currency : null;
    need([null, 'USD', 'CNY', 'credits'].includes(currency), 'view.money-unit');
    return { amount: row.amount, currency };
  });
}
async function view(purpose, publication = 'current') {
  // The official action terminal and the throttled data feed are independent. Only skip
  // the already-observed revision or an explicitly transient loading state, not a wrong result.
  const deadline = performance.now() + 1400;
  let doc, previousReads = 0;
  for (;;) {
    doc = await bounded(() => lab.view(), 1800, 'view.deadline');
    need(typeof doc.rev === 'string' && doc.rev.length > 0, 'view.missing-revision');
    if (publication === 'current' || (doc.rev !== lastRevision &&
        (publication !== 'result' || doc.data?.gateway?.value !== '查询中…'))) break;
    need(performance.now() < deadline, 'view.new-publication-deadline');
    ++previousReads;
    await delay(15);
  }
  const changedRevision = lastRevision !== doc.rev;
  lastRevision = doc.rev;
  const raw = doc?.data?.gateway, official = doc?.data?.deepseek;
  need(raw && typeof raw.value === 'string' && typeof raw.caption === 'string', 'view.gateway-shape');
  need(official?.value === '未配置' && official.summary === undefined, 'view.deepseek-not-unconfigured');
  need(Array.isArray(doc.view?.children), 'view.children-missing');
  const metric = doc.view.children.find(child => child.type === 'metric' && child.value?.$ === 'data.gateway.value');
  need(metric?.caption?.$ === 'data.gateway.caption', 'view.gateway-binding');
  need(metric.label === (mode === 'token' ? '中转余额' : '中转账期已用'), 'view.gateway-label');
  need(raw.caption.includes(lab.origin + source), 'view.source-disclosure');
  need(raw.caption.includes(mode === 'token' ? '（令牌；单位来自 /api/status）' : '（账号账期用量，不是剩余额度）'), 'view.scope-disclosure');
  const safe = { purpose, observedAt: Date.now(), changedRevision, previousReads, state: states.get(raw.value) ?? 'unrecognized', summary: null };
  if (raw.summary !== undefined) {
    const summary = raw.summary;
    need(summary && Number.isSafeInteger(summary.checkedAt) && summary.checkedAt > 0 && summary.checkedAt <= safe.observedAt, 'view.checked-at');
    safe.state = 'available';
    safe.summary = { checkedAt: summary.checkedAt };
    if (summary.used !== undefined) {
      safe.summary.used = money(summary.used);
      safe.usedCurrencyDisclosed = Object.hasOwn(summary.used[0], 'currency');
    }
    if (summary.remaining !== undefined) safe.summary.remaining = money(summary.remaining);
    if (summary.unlimited !== undefined) {
      need(typeof summary.unlimited === 'boolean', 'view.unlimited-shape');
      safe.summary.unlimited = summary.unlimited;
    }
  }
  phase.observations.push(safe);
  save();
  return { raw, safe };
}
function expectState(observation, state) {
  need(observation.safe.state === state, `view.expected-${state}`);
  need(observation.raw.summary === undefined, 'view.stale-summary');
  need(!observation.raw.caption.includes('查询时间') && !observation.raw.caption.includes('令牌已用：'), 'view.stale-summary-caption');
}
const display = rows => rows.map(row => `${row.amount} ${row.currency ?? '币种未知'}`).join('；');
function expectSuccess(observation, expected, since) {
  const { raw, safe } = observation;
  need(safe.state === 'available', 'view.expected-available');
  for (const key of ['used', 'remaining', 'unlimited']) {
    need(JSON.stringify(safe.summary[key]) === JSON.stringify(expected[key]), `view.${key}-mismatch`);
  }
  need(safe.summary.checkedAt >= since, 'view.old-checked-at');
  const value = mode === 'dashboard' ? display(expected.used)
    : expected.unlimited ? '不限额' : expected.remaining ? display(expected.remaining) : '未提供余额';
  need(raw.value === value, 'view.display-value');
  need(raw.caption.includes('查询时间 ' + new Date(safe.summary.checkedAt).toISOString()), 'view.observation-time-disclosure');
  if (mode === 'token') need(raw.caption.includes('令牌已用：' + display(expected.used)), 'view.independent-used-display');
  else need(!raw.caption.includes('令牌已用：'), 'view.dashboard-not-token-usage');
}
async function begin(client, purpose) {
  const row = { purpose, startedAt: Date.now(), before: counts(), pending: 'awaiting' };
  const start = lab.requests.length;
  phase.queries.push(row);
  save();
  const id = await bounded(() => client.invoke(), 1800, 'query.pending-deadline');
  need(typeof id === 'string' && id.length > 0, 'query.pending-missing');
  row.pending = 'received';
  row.pendingAt = Date.now();
  row.atPending = counts();
  const handle = { client, id, row, start };
  pending.add(handle);
  save();
  return handle;
}
async function settle(handle, cancelled = false, publication = cancelled ? 'current' : 'result') {
  const frame = await bounded(() => handle.client.settled(handle.id), 2200, 'query.settlement-deadline');
  const row = handle.row;
  row.settledAt = Date.now();
  row.terminal = frame?.t === 'done' || frame?.t === 'void' ? frame.t : 'unexpected';
  if (frame?.t === 'void') row.reason = frame.reason === 'cancelled' ? 'cancelled' : 'other';
  row.after = counts();
  row.requests = requestWindow(handle.start);
  save();
  need(frame?.pending === handle.id, 'query.settlement-correlation');
  need(cancelled ? frame.t === 'void' && frame.reason === 'cancelled' : frame.t === 'done', 'query.unexpected-terminal');
  pending.delete(handle);
  const observed = await view(row.purpose + '-settled', publication);
  row.observation = observed.safe;
  save();
  return observed;
}
async function query(spec, purpose) {
  const before = counts(), handle = await begin(clients[0], purpose);
  const observed = await settle(handle);
  expectSuccess(observed, spec.expected, handle.row.startedAt);
  expectOperations(before, 1);
  return observed;
}
async function select(account) {
  await bounded(() => lab.select(account), 1800, 'selection.deadline');
}
async function runPhase(name, action) {
  phase = { name, status: 'running', startedAt: Date.now(), before: counts(), queries: [], observations: [], responseOffers: [] };
  receipt.phases.push(phase);
  const start = lab?.requests.length ?? 0;
  save();
  try {
    await action();
    need(!receiverFailure, receiverFailure ?? 'receiver.failed');
    need(counts().unexpected === 0, 'requests.unexpected');
    phase.status = 'passed';
  } catch (error) {
    phase.status = 'failed';
    phase.failure = codeOf(error, 'phase.operation-failed');
    throw error;
  } finally {
    phase.finishedAt = Date.now();
    phase.after = counts();
    phase.requests = lab ? requestWindow(start) : [];
    save();
  }
}
async function exercise() {
  await runPhase('initial-unset-passive', async () => {
    lab = await bounded(() => startRelay(mode, respond), 10000, 'fixture.start-deadline');
    clients.push(await bounded(() => lab.client(), 2000, 'client.first-connect-deadline'));
    clients.push(await bounded(() => lab.client(), 2000, 'client.second-connect-deadline'));
    expectState(await view('initial-unset'), 'unconfigured');
    expectOperations(phase.before, 0);
    await select('A');
    expectState(await view('first-selected-unqueried', 'changed'), 'unqueried');
    expectOperations(phase.before, 0);
  });

  await runPhase(mode === 'token' ? 'explicit-token-units-and-independent-used' : 'dashboard-account-used-and-unit-disclosure', async () => {
    const cases = mode === 'token' ? [
      {
        purpose: 'custom-unit',
        scale: { success: true, data: { quota_per_unit: 1000, quota_display_type: 'CUSTOM', custom_currency_exchange_rate: 2.5, custom_currency_symbol: 'credits' } },
        body: { success: true, data: { total_used: 1200, total_available: 4000, unlimited_quota: false } },
        expected: { used: [{ amount: 3, currency: 'credits' }], remaining: [{ amount: 10, currency: 'credits' }], unlimited: false },
      },
      {
        purpose: 'cny-zero-not-unlimited',
        scale: { success: true, data: { quota_per_unit: 100, quota_display_type: 'CNY', usd_exchange_rate: 7 } },
        body: { success: true, data: { total_used: 200, total_available: 0, unlimited_quota: false } },
        expected: { used: [{ amount: 14, currency: 'CNY' }], remaining: [{ amount: 0, currency: 'CNY' }], unlimited: false },
      },
      {
        purpose: 'usd-unlimited-without-remaining',
        scale: { success: true, data: { quota_per_unit: 1000, quota_display_type: 'USD' } },
        body: { success: true, data: { total_used: 1250, total_available: 0, unlimited_quota: true } },
        expected: { used: [{ amount: 1.25, currency: 'USD' }], unlimited: true },
      },
    ] : [
      { purpose: 'disclosed-unit', body: { object: 'list', total_usage: 1234, currency: 'CNY' }, expected: { used: [{ amount: 12.34, currency: 'CNY' }] } },
      { purpose: 'absent-unit-not-usd', body: { object: 'list', total_usage: 6789 }, expected: { used: [{ amount: 67.89, currency: null }] } },
    ];
    for (const spec of cases) { arm('A', spec); await query(spec, spec.purpose); }
    expectOperations(phase.before, cases.length);
  });

  for (const [status, state] of [[405, 'unsupported'], [503, 'unavailable']]) {
    await runPhase(`http-${status}-clears-old-summary`, async () => {
      arm('A', sample(17, 19), { status });
      expectState(await settle(await begin(clients[0], `http-${status}`)), state);
      expectOperations(phase.before, 1);
    });
    if (status === 405) {
      await runPhase('immediate-retry-after-405', async () => {
        const spec = sample(23, 29);
        arm('A', spec);
        await query(spec, 'retry-405-no-backoff');
      });
    }
  }

  await runPhase('immediate-retry-after-503-two-clients-one-cancelled', async () => {
    const spec = sample(31, 37), held = arm('A', spec, { hold: true });
    const [first, second] = await Promise.all([
      begin(clients[0], 'shared-cancelled-waiter'), begin(clients[1], 'shared-surviving-waiter'),
    ]);
    need(first.id !== second.id, 'coalescing.distinct-pending-missing');
    await bounded(() => held.gate.arrived, 1000, 'coalescing.receiver-not-held');
    expectState(await view('two-pending-response-held', 'changed'), 'loading');
    expectOperations(phase.before, 1);
    first.row.cancelRequestedAt = Date.now();
    await bounded(() => first.client.cancel(first.id), 1000, 'coalescing.cancel-deadline');
    expectState(await settle(first, true), 'loading');
    expectOperations(phase.before, 1);
    need(!held.gate.released && Date.now() - first.row.startedAt < 1800, 'coalescing.hold-budget');
    held.gate.release();
    phase.responseReleasedAt = held.gate.releasedAt;
    expectSuccess(await settle(second), spec.expected, second.row.startedAt);
    expectOperations(phase.before, 1);
  });

  await runPhase('cache-hit-then-real-aged-freshness-expiry', async () => {
    // Across the two isolated modes, exercise both a stricter HTTP window and the
    // local 30-second cap. Age reduces either window to two real seconds.
    const freshness = mode === 'token' ? { maxAge: 3, age: 1 } : { maxAge: 120, age: 28 };
    phase.freshnessCircumstance = mode === 'token' ? 'http-max-age-minus-age' : 'thirty-second-policy-minus-age';
    const spec = sample(41, 43);
    arm('A', spec, { freshness });
    const fresh = await query(spec, 'cacheable-fresh-read');
    const beforeHit = counts(), hit = await begin(clients[0], 'within-window-cache-hit');
    const reused = await settle(hit, false, 'current');
    expectSuccess(reused, spec.expected, fresh.safe.summary.checkedAt);
    need(reused.safe.summary.checkedAt === fresh.safe.summary.checkedAt, 'cache.checked-at-changed');
    expectOperations(beforeHit, 0);
    const waitStartedAt = Date.now();
    await delay(Math.max(0, fresh.safe.summary.checkedAt + 2075 - Date.now()));
    phase.freshnessWait = { startedAt: waitStartedAt, finishedAt: Date.now() };
    const next = sample(47, 53);
    arm('A', next);
    const renewed = await query(next, 'expired-cache-new-read');
    need(renewed.safe.summary.checkedAt > fresh.safe.summary.checkedAt, 'cache.expired-check-time-not-renewed');
    expectOperations(phase.before, 2);
    // The expiry replacement forbids reuse: an identical immediate request must
    // reach the receiver too, without a selection change or an artificial clock.
    const repeated = await query(next, 'no-store-identical-immediate-read');
    need(repeated.safe.summary.checkedAt >= renewed.safe.summary.checkedAt, 'cache.no-store-check-time');
    expectOperations(phase.before, 3);
  });

  await runPhase('held-first-switch-second-release-return-first', async () => {
    const firstSpec = sample(59, 61), secondSpec = sample(67, 71), returnedSpec = sample(73, 79);
    const held = arm('A', firstSpec, { hold: true, freshness: { maxAge: 120, age: 0 } });
    const first = await begin(clients[0], 'first-credential-held');
    await bounded(() => held.gate.arrived, 1000, 'switch.first-response-not-held');
    expectState(await view('first-query-held', 'changed'), 'loading');
    expectOperations(phase.before, 1);
    const beforeSelection = counts();
    arm('B', secondSpec, { freshness: { maxAge: 120, age: 0 } });
    await select('B');
    expectState(await view('second-selected-unqueried', 'changed'), 'unqueried');
    expectOperations(beforeSelection, 0);
    const second = await begin(clients[1], 'second-explicit-fetch-before-first-release');
    const secondView = await settle(second);
    expectSuccess(secondView, secondSpec.expected, second.row.startedAt);
    expectOperations(phase.before, 1, 1);
    need(!held.gate.released && Date.now() - first.row.startedAt < 1800, 'switch.hold-budget');
    held.gate.release();
    phase.firstResponseReleasedAt = held.gate.releasedAt;
    const afterFirst = await settle(first, false, 'current');
    expectSuccess(afterFirst, secondSpec.expected, second.row.startedAt);
    need(afterFirst.safe.summary.checkedAt === secondView.safe.summary.checkedAt, 'switch.late-first-overwrote-second');
    expectOperations(phase.before, 1, 1);
    const beforeReturn = counts();
    arm('A', returnedSpec);
    await select('A');
    expectState(await view('returned-first-unqueried-without-old-summary', 'changed'), 'unqueried');
    expectOperations(beforeReturn, 0);
    await query(returnedSpec, 'returned-first-explicit-fresh-read');
    expectOperations(phase.before, 2, 1);
  });

  await runPhase('unset-removes-summary-and-never-fetches', async () => {
    await select(null);
    expectState(await view('unset-passive', 'changed'), 'unconfigured');
    expectState(await settle(await begin(clients[0], 'unset-explicit-query'), false, 'current'), 'unconfigured');
    expectState(await view('unset-passive-again'), 'unconfigured');
    expectOperations(phase.before, 0);
  });
}
async function finish(failure) {
  if (failure) { receipt.status = 'failed'; receipt.failure ??= failure; save(); }
  if (finalizing) return finalizing;
  finalizing = (async () => {
    const beforeCleanup = counts();
    for (const held of gates) held.release();
    for (const handle of pending) {
      try { await bounded(() => handle.client.cancel(handle.id), 500, 'cleanup.cancel-deadline'); }
      catch { receipt.failure ??= 'cleanup.cancel-failed'; }
    }
    for (const client of clients) {
      try { await bounded(() => client.close(), 1000, 'cleanup.close-deadline'); }
      catch { receipt.failure ??= 'cleanup.close-failed'; }
    }
    if (lab) {
      try {
        await bounded(() => lab.stop(), 4000, 'fixture.stop-deadline');
        receipt.fixtureBoundary = 'passed';
      } catch (error) {
        receipt.fixtureBoundary = 'failed';
        receipt.failure ??= codeOf(error, 'fixture.stop-or-boundary-failed');
      }
    } else receipt.fixtureBoundary = 'not-reached';
    if (receiverFailure) receipt.failure ??= receiverFailure;
    receipt.counts = counts();
    if (!receipt.failure && Object.keys(beforeCleanup).some(key => receipt.counts[key] !== beforeCleanup[key])) {
      receipt.failure = 'requests.arrived-during-cleanup';
    }
    receipt.finishedAt = Date.now();
    receipt.status = receipt.failure ? 'failed' : 'passed';
    save();
    process.stdout.write(`relay-host ${mode}: ${receipt.status}\n`);
    if (receipt.failure) process.stderr.write(`relay-host: ${receipt.failure}\n`);
    process.exitCode = receipt.failure ? 1 : 0;
  })();
  return finalizing;
}
process.once('uncaughtException', () => { void finish('process.uncaught-exception').then(() => process.exit(1)); });
process.once('unhandledRejection', () => { void finish('process.unhandled-rejection').then(() => process.exit(1)); });
process.once('SIGTERM', () => { void finish('process.terminated').then(() => process.exit(1)); });
process.once('SIGINT', () => { void finish('process.interrupted').then(() => process.exit(1)); });
save();
try {
  await exercise();
  await finish();
} catch (error) {
  await finish(codeOf(error, 'host.operation-failed'));
}
process.exit(process.exitCode ?? 1);
