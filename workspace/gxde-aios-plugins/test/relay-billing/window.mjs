import { spawn } from 'node:child_process';
import { readlink, writeFile } from 'node:fs/promises';
import { relayEndpoint, startRelay } from './fixture.mjs';

const mode = process.argv[2];
const modes = new Set(['token', 'dashboard']);
const unit = 'relay-credits';
const states = new Set(['missing', 'idle', 'success', 'unavailable']);
const childPhases = new Set(['bootstrap', 'display', 'start-qt', 'main-window', 'select-session', 'enable-panel',
  'command', 'open', 'refresh', 'observe', 'query', 'shutdown', 'complete',
  ...[...states].flatMap(state => ['panel-' + state, 'header-' + state])]);
const exceptionKinds = new Set([null, 'assertion', 'dbus', 'os', 'key', 'timeout', 'pipe', 'other']);

class Refused extends Error {
  constructor(code) { super(code); this.code = code; }
}
function require(value, code) { if (!value) throw new Refused(code); }
function exactKeys(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).sort().join(',') === keys.slice().sort().join(',');
}
function integer(value) { return Number.isSafeInteger(value) && value >= 0; }
function delay(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }
async function bounded(promise, ms, code) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Refused(code)), ms);
    })]);
  } finally { clearTimeout(timer); }
}

class WindowDriver {
  constructor() {
    this.pending = null;
    this.buffer = '';
    this.failed = false;
    this.finished = null;
    this.exit = null;
    this.child = spawn('/usr/bin/python3', ['-B', '/tests/relay_billing/window.py', mode], {
      stdio: ['pipe', 'pipe', 'ignore'], env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
    });
    this.exited = new Promise(resolve => {
      this.child.once('close', (code, signal) => {
        this.exit = { code, signal };
        this.reject('driver-exit');
        resolve(this.exit);
      });
    });
    this.child.once('error', () => this.reject('driver-start'));
    this.child.stdin.on('error', () => this.reject('driver-pipe'));
    this.child.stdout.on('data', chunk => {
      if (chunk.some(byte => byte > 127) || this.buffer.length + chunk.length > 16384) {
        this.reject('driver-output');
        return;
      }
      this.buffer += chunk.toString('ascii');
      const end = this.buffer.indexOf('\n');
      if (end < 0) return;
      if (end !== this.buffer.length - 1) {
        this.reject('driver-output');
        return;
      }
      let value;
      try { value = JSON.parse(this.buffer.slice(0, end)); }
      catch { this.reject('driver-output'); return; }
      this.buffer = '';
      if (value?.kind === 'finished') this.finished = value;
      if (!this.pending) {
        if (!this.finished) this.reject('driver-output');
        return;
      }
      const pending = this.pending;
      this.pending = null;
      clearTimeout(pending.timer);
      pending.resolve(value);
    });
  }
  reject(code) {
    this.failed = true;
    if (!this.pending) return;
    const pending = this.pending;
    this.pending = null;
    clearTimeout(pending.timer);
    pending.reject(new Refused(code));
  }
  ask(value, timeout = 24000) {
    require(!this.pending && !this.failed && this.exit === null, 'driver-state');
    return new Promise((resolve, reject) => {
      this.pending = { resolve, reject, timer: setTimeout(() => this.reject('driver-timeout'), timeout) };
      this.child.stdin.write(JSON.stringify(value) + '\n');
    });
  }
  async close() {
    if (this.exit !== null) return this.exit;
    // Python handles TERM by closing its owned Qt window and then tearing down X11.
    if (!this.finished) this.child.kill('SIGTERM');
    try { return await bounded(this.exited, 16000, 'driver-close'); }
    catch {
      this.child.kill('SIGKILL');
      return await bounded(this.exited, 3000, 'driver-close');
    }
  }
}

const receipt = {
  schema: 1,
  target: { executable: '/app/desktop', entrypoint: '--chat', action: '查询余额' },
  mode: modes.has(mode) ? mode : 'invalid', passed: false, phase: 'setup', reason: null,
  startedAt: new Date().toISOString(), finishedAt: null,
  responsePolicy: 'no-store',
  meanings: mode === 'dashboard'
    ? { metric: '中转账期已用', amountMeaning: 'account-period-used', used: 12.34, currency: 'unknown',
      remainingProjection: 'absent', headerRemaining: 'absent' }
    : { metric: '中转余额', amountMeaning: 'token-remaining', remaining: 0, used: 7,
      usedLabel: '令牌已用', unit, unlimited: false },
  qtPid: null, qtExit: null, normalShutdown: false, driverExit: null,
  queryActions: 0, observations: [], finalCounts: null, fixtureStopped: false,
};
let lab, driver, final, responseState = 'success', completed = false;
const expectedRequests = [];

function requestCounts() {
  const counts = { total: 0, metadata: 0, token: 0, dashboard: 0, http200: 0, http503: 0, pending: 0, other: 0 };
  for (const request of lab.requests) {
    ++counts.total;
    const kind = relayEndpoint(request.path);
    if (kind) ++counts[kind];
    else ++counts.other;
    if (request.status === 200) ++counts.http200;
    else if (request.status === 503) ++counts.http503;
    else if (request.status === undefined) ++counts.pending;
    else ++counts.other;
  }
  return counts;
}
function assertRequests() {
  require(lab.requests.length === expectedRequests.length, 'receiver-count');
  for (let i = 0; i < expectedRequests.length; ++i) {
    const actual = lab.requests[i], expected = expectedRequests[i];
    require(actual.path === expected.path && actual.account === expected.account && actual.status === expected.status,
      'receiver-route-status');
  }
}
function addQuery(account, success) {
  if (mode === 'token') {
    expectedRequests.push({ path: '/api/status', account: null, status: success ? 200 : 503 });
    if (success) expectedRequests.push({ path: '/api/usage/token/', account, status: 200 });
  } else expectedRequests.push({ path: '/v1/dashboard/billing/usage', account, status: success ? 200 : 503 });
}
function money(rows, amount, currency) {
  return Array.isArray(rows) && rows.length === 1 && rows[0].amount === amount && (currency === null
    ? !Object.hasOwn(rows[0], 'currency') : rows[0].currency === currency);
}
async function assertOfficialView(state) {
  const document = await lab.view();
  const value = document.data?.gateway;
  const metrics = document.view?.children;
  require(value && Array.isArray(metrics), 'official-view');
  const label = mode === 'dashboard' ? '中转账期已用' : '中转余额';
  require(metrics.filter(metric => metric.type === 'metric' && metric.label === label).length === 1, 'official-label');
  if (mode === 'dashboard') require(!metrics.some(metric => metric.label === '中转余额'), 'remaining-label');
  const expected = { missing: '未配置', idle: '未查询，请显式查询', unavailable: '服务暂不可用（HTTP 503）',
    success: mode === 'dashboard' ? '12.34 币种未知' : '0 ' + unit }[state];
  require(value.value === expected, 'official-state');
  if (state !== 'success') {
    require(!Object.hasOwn(value, 'summary'), 'stale-projection');
    require(!/12\.34|relay-credits|令牌已用|查询时间|USD/.test(value.caption), 'stale-caption');
    return;
  }
  const summary = value.summary;
  require(summary && Number.isFinite(summary.checkedAt) && summary.checkedAt > 0, 'checked-time');
  if (mode === 'dashboard') {
    require(money(summary.used, 12.34, null) && !Object.hasOwn(summary, 'remaining')
      && !Object.hasOwn(summary, 'unlimited') && !value.value.includes('USD'), 'period-used-projection');
  } else {
    require(money(summary.remaining, 0, unit) && money(summary.used, 7, unit)
      && summary.unlimited === false && value.caption.includes('令牌已用：7 ' + unit), 'token-projection');
  }
}
function acceptFinished(value) {
  require(exactKeys(value, ['kind', 'passed', 'phase', 'exceptionKind', 'observerLine', 'qtPid', 'qtExit',
    'normalShutdown', 'queryActions']) && value.kind === 'finished' && typeof value.passed === 'boolean'
    && childPhases.has(value.phase) && exceptionKinds.has(value.exceptionKind) && integer(value.observerLine)
    && (value.qtPid === null || (integer(value.qtPid) && value.qtPid > 0))
    && (value.qtExit === null || Number.isSafeInteger(value.qtExit))
    && typeof value.normalShutdown === 'boolean' && integer(value.queryActions), 'driver-output');
  require(receipt.qtPid === null || receipt.qtPid === value.qtPid, 'qt-pid');
  final = value;
  receipt.qtPid = value.qtPid;
  receipt.qtExit = value.qtExit;
  receipt.normalShutdown = value.normalShutdown;
  receipt.queryActions = value.queryActions;
  if (!value.passed) receipt.diagnostic = { phase: value.phase, kind: value.exceptionKind, observerLine: value.observerLine };
}
async function observation(phase, op, state) {
  receipt.phase = phase;
  const row = await driver.ask({ op, state });
  if (row?.kind === 'finished') {
    acceptFinished(row);
    throw new Refused('qt-observation');
  }
  const queryActions = receipt.queryActions + (op === 'query' ? 1 : 0);
  require(exactKeys(row, ['kind', 'op', 'state', 'panelScoped', 'headerMatches', 'queryActions'])
    && row.kind === 'observed' && row.op === op && row.state === state && row.panelScoped === true
    && row.headerMatches === true && row.queryActions === queryActions, 'driver-output');
  receipt.queryActions = queryActions;
  // This is a passive projection read, never an action invocation. Only Qt can query in this case.
  await assertOfficialView(state);
  assertRequests();
  receipt.observations.push({ phase, state, observedAt: new Date().toISOString(), panelScoped: true,
    headerMatches: true, officialProjectionMatches: true, queryActions, requests: requestCounts() });
}

try {
  require(modes.has(mode) && process.argv.length === 3, 'mode');
  require(process.env.M9_LANE === '/mnt' && process.env.HOME === process.env.M9_TEST_HOME
    && process.env.DBUS_SESSION_BUS_ADDRESS, 'isolation');
  for (const namespace of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + namespace.toUpperCase()];
    require(outer && await readlink('/proc/self/ns/' + namespace) !== outer, 'isolation');
  }
  receipt.phase = 'fixture-start';
  lab = await startRelay(mode, ({ path }) => {
    const endpoint = relayEndpoint(path);
    if (responseState === 'unavailable') return { status: 503, headers: { 'cache-control': 'no-store' }, body: { error: 'unavailable' } };
    if (endpoint === 'metadata') return { headers: { 'cache-control': 'no-store' }, body: { success: true, data: {
      quota_per_unit: 1000, quota_display_type: 'CUSTOM', custom_currency_symbol: unit, custom_currency_exchange_rate: 2,
    } } };
    if (endpoint === 'token') return { headers: { 'cache-control': 'no-store' }, body: { success: true, data: {
      total_available: 0, total_used: 3500, unlimited_quota: false,
    } } };
    require(endpoint === 'dashboard', 'receiver-route');
    return { headers: { 'cache-control': 'no-store' }, body: { object: 'list', total_usage: 1234 } };
  });
  receipt.phase = 'qt-start';
  driver = new WindowDriver();
  const ready = await driver.ask({ op: 'start', launchUrl: lab.launchUrl, sessionId: lab.sessionId, origin: lab.origin }, 45000);
  if (ready?.kind === 'finished') {
    acceptFinished(ready);
    throw new Refused('qt-start');
  }
  require(exactKeys(ready, ['kind', 'qtPid']) && ready.kind === 'ready' && integer(ready.qtPid) && ready.qtPid > 0,
    'driver-output');
  receipt.qtPid = ready.qtPid;
  assertRequests();
  await observation('open-missing', 'open', 'missing');
  await observation('refresh-missing', 'refresh', 'missing');
  receipt.phase = 'select-credential';
  await lab.select('A');
  await observation('select-idle', 'observe', 'idle');
  await observation('refresh-idle', 'refresh', 'idle');
  await observation('passive-idle', 'observe', 'idle');
  addQuery('A', true);
  await observation('query-success', 'query', 'success');
  await observation('refresh-success', 'refresh', 'success');
  await observation('passive-success', 'observe', 'success');
  receipt.phase = 'switch-credential';
  await lab.select('B');
  await observation('switch-idle', 'observe', 'idle');
  await observation('refresh-switched', 'refresh', 'idle');
  addQuery('B', true);
  await observation('query-switched-success', 'query', 'success');
  responseState = 'unavailable';
  addQuery('B', false);
  await observation('query-unavailable', 'query', 'unavailable');
  await observation('refresh-unavailable', 'refresh', 'unavailable');
  await observation('passive-unavailable', 'observe', 'unavailable');
  receipt.phase = 'unset-credential';
  await lab.select(null);
  await observation('unset-missing', 'observe', 'missing');
  require(receipt.queryActions === 3, 'query-actions');
  completed = true;
} catch (error) {
  receipt.reason = error instanceof Refused ? error.code : 'fixture-or-driver';
} finally {
  if (driver) {
    try {
      if (!final && driver.exit === null && !driver.failed) acceptFinished(await driver.ask({ op: 'shutdown' }, 16000));
    } catch (error) {
      receipt.reason ??= error instanceof Refused ? error.code : 'driver-cleanup';
    }
    try {
      const exit = await driver.close();
      if (!final && driver.finished) acceptFinished(driver.finished);
      receipt.driverExit = Number.isSafeInteger(exit.code) ? exit.code : null;
      require(final?.passed && final.normalShutdown && final.qtExit === 0 && exit.code === 0 && exit.signal === null,
        'normal-shutdown');
    } catch (error) {
      receipt.reason ??= error instanceof Refused ? error.code : 'driver-cleanup';
    }
  }
  if (lab) {
    try {
      // A small bounded quiet interval also catches actions arriving after the last Qt observation.
      await delay(150);
      assertRequests();
    } catch (error) {
      receipt.reason ??= error instanceof Refused ? error.code : 'receiver-final';
    }
    try { await lab.stop(); receipt.fixtureStopped = true; }
    catch { receipt.reason ??= 'fixture-stop'; }
    receipt.finalCounts = requestCounts();
    try { assertRequests(); } catch { receipt.reason ??= 'receiver-final'; }
  }
  receipt.passed = completed && receipt.reason === null && receipt.fixtureStopped
    && receipt.normalShutdown && receipt.qtExit === 0 && receipt.driverExit === 0;
  if (receipt.passed) receipt.phase = 'complete';
  receipt.finishedAt = new Date().toISOString();
  try {
    require(modes.has(mode), 'mode');
    await writeFile('/receipts/window-' + mode + '.json', JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  } catch {
    receipt.passed = false;
    receipt.reason = 'receipt-write';
  }
  process.stdout.write(JSON.stringify({ mode: receipt.mode, passed: receipt.passed, phase: receipt.phase,
    reason: receipt.reason, qtPid: receipt.qtPid, qtExit: receipt.qtExit }) + '\n');
  process.exitCode = receipt.passed ? 0 : 1;
}
