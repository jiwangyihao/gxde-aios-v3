// Installed Cordis service; these loopback receivers are test fixtures, not a GXDE HTTP API.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, readFile, readdir, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { mock } from 'node:test';

assert.equal(process.version, 'v24.12.0', 'Use test/isolated-node.ts and the pinned Node');
process.umask(0o077);
const home = process.cwd();
assert.equal(resolve(process.env.HOME), home);
assert.equal(resolve(process.env.DSH_HOME), join(home, 'dsh'));
assert.deepEqual(await readdir(home), [], 'The host requires a pre-cleared private HOME');
for (const [name, directory] of Object.entries({
  XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp',
})) {
  process.env[name] = join(home, directory);
  await mkdir(process.env[name], { mode: 0o700 });
}
await mkdir(process.env.DSH_HOME, { mode: 0o700 });
process.env.DSH_TELEMETRY_DISABLED = '1';
process.env.TZ = 'UTC';

// The real local provider reads only this child's synthetic environment; no secret is written to disk.
const identities = {
  a: { ref: 'GXDE_BALANCE_A', value: 'local-balance-a-' + randomUUID() },
  b: { ref: 'GXDE_BALANCE_B', value: 'local-balance-b-' + randomUUID() },
};
for (const identity of Object.values(identities)) process.env[identity.ref] = identity.value;
const cookieCanary = 'balance-cookie-' + randomUUID(), upstreamCanary = 'balance-upstream-' + randomUUID();
const privateValues = [...Object.values(identities).map(identity => identity.value), cookieCanary, upstreamCanary];
function assertPrivateValuesAbsent(text, includeRefs = true) {
  for (const value of [...privateValues, ...(includeRefs ? Object.values(identities).map(identity => identity.ref) : [])]) {
    assert.ok(!text.includes(value), 'Private test data escaped its boundary');
  }
  assert.ok(!text.includes('Bearer '), 'Authorization escaped its boundary');
}

async function diskSnapshot(directory = home, prefix = '') {
  const result = [];
  for (const entry of (await readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
    const path = join(directory, entry.name), relative = join(prefix, entry.name);
    if (entry.isDirectory()) {
      result.push({ path: relative, directory: true });
      result.push(...await diskSnapshot(path, relative));
    } else {
      assert.ok(entry.isFile(), 'The private sandbox must not contain links or special files');
      const bytes = await readFile(path), metadata = await stat(path, { bigint: true });
      assertPrivateValuesAbsent(bytes.toString('utf8'), false); // Account configuration may contain reference names, never values.
      assert.ok(!bytes.includes('"provider-billing"') && !bytes.includes('"balance_infos"'), 'A balance was persisted');
      result.push({ path: relative, sha256: createHash('sha256').update(bytes).digest('hex'),
        identity: [metadata.dev, metadata.ino, metadata.size, metadata.mtimeNs, metadata.ctimeNs].map(String) });
    }
  }
  return result;
}

const officialURL = 'https://api.deepseek.com/user/balance';
const unsupportedOrigin = 'https://api.deepseek.com.not-official.invalid';
const received = [], pending = [];
const failure = Promise.withResolvers();
void failure.promise.catch(() => {});
let redirectedRequests = 0, fetchCalls = 0, blockedCalls = 0, unsupportedAttempts = 0, redirectedAttempts = 0;
const receiver = createServer((request, response) => {
  // Date alone is mocked below; never let the real HTTP clock make a fresh fixture look stale.
  response.sendDate = false;
  void (async () => {
    const expected = pending.shift();
    assert.ok(expected, 'Unplanned receiver request');
    assert.equal(request.method, 'GET');
    assert.ok(request.url === expected.path, 'Unexpected receiver path');
    assert.ok(request.headers.cookie === undefined && request.headers.referer === undefined,
      'Browser state reached a billing receiver');
    let bytes = 0;
    for await (const chunk of request) bytes += chunk.length;
    assert.equal(bytes, 0, 'Billing GET must not send a body');
    const owner = Object.entries(identities).find(([, identity]) => request.headers.authorization === 'Bearer ' + identity.value)?.[0];
    if (expected.owner === undefined) {
      assert.ok(request.headers.authorization === undefined, 'The New API status endpoint must remain anonymous');
    } else {
      // Boolean assertions avoid printing authorization values, including on failure.
      assert.ok(owner === expected.owner, 'The receiver rejected a mismatched account credential');
    }
    received.push({ path: expected.path, accountId: owner ? 'account-' + owner : null, status: expected.status });
    response.writeHead(expected.status, { 'content-type': 'application/json',
      'set-cookie': 'balance_test=' + cookieCanary + '; Path=/; HttpOnly', ...expected.headers });
    response.end(JSON.stringify(expected.payload));
  })().catch(error => {
    failure.reject(error);
    if (!response.headersSent) response.writeHead(400);
    response.end();
  });
});
const redirectTarget = createServer((request, response) => {
  redirectedRequests++;
  request.resume();
  response.sendDate = false;
  response.writeHead(403);
  response.end();
});
async function stop(server) {
  if (!server.listening) return;
  const closed = once(server, 'close');
  server.close();
  server.closeAllConnections();
  await closed;
}
const nativeFetch = globalThis.fetch;
let ctx, evidence;
try {
  receiver.listen(0, '127.0.0.1');
  await once(receiver, 'listening');
  redirectTarget.listen(0, '127.0.0.1');
  await once(redirectTarget, 'listening');
  const origin = 'http://127.0.0.1:' + receiver.address().port;
  const redirectedOrigin = 'http://127.0.0.1:' + redirectTarget.address().port;
  const statusURL = origin + '/api/status', quotaURL = origin + '/api/usage/token/';
  const dashboardURL = origin + '/v1/dashboard/billing/usage';
  const allowed = new Set([officialURL, statusURL, quotaURL, dashboardURL]);
  globalThis.fetch = async (url, init) => {
    fetchCalls++;
    if (typeof url !== 'string' || !allowed.has(url)) {
      blockedCalls++;
      if (typeof url === 'string' && url.startsWith(unsupportedOrigin)) unsupportedAttempts++;
      if (typeof url === 'string' && url.startsWith(redirectedOrigin)) redirectedAttempts++;
      throw new Error('Balance proof refused a non-approved destination');
    }
    assert.ok(pending[0]?.url === url, 'Only the explicitly armed billing endpoint may be fetched');
    assert.equal(init.method, 'GET');
    assert.equal(init.redirect, 'manual');
    assert.equal(init.credentials, 'omit');
    assert.equal(init.cache, 'no-store');
    assert.ok(init.signal instanceof AbortSignal, 'The request must retain its cancellation signal');
    assert.ok(init.body === undefined, 'Billing requests must not carry a body');
    const headers = new Headers(init.headers);
    assert.ok(!headers.has('cookie') && !headers.has('referer') && !headers.has('proxy-authorization'),
      'The transport must not forward browser or proxy state');
    // Match the complete official URL BEFORE mapping. Production origin/path matching is never relaxed.
    return nativeFetch(url === officialURL ? origin + '/user/balance' : url, init);
  };

  // Import only after HOME/DSH_HOME, synthetic environment and the process-local network guard are established.
  const [{ Context }, { default: LocalCredentials }, { SessionStore, SessionId }, plugin] = await Promise.all([
    import('@deepseek-ai/cordis'), import('@deepseek-ai/dsh-credentials-local'),
    import('@deepseek-ai/dsh-session'), import('gxde-plugin-account-cost'),
  ]);
  ctx = new Context();
  await ctx.plugin(LocalCredentials, { path: join(process.env.DSH_HOME, '.credentials.yaml'),
    dshHome: process.env.DSH_HOME, watch: false });
  await ctx.plugin(SessionStore);
  const hostId = 'balance-proof-host', statePath = join(home, 'accounts.json');
  await ctx.plugin(plugin, { hostId, statePath, timeoutMs: 2000 });
  const service = ctx.gxdeAccountCost;
  assert.ok(service && typeof service.readBilling === 'function', 'The installed plugin must provide readBilling');
  const sameModel = 'same-controlled-model';
  const account = (id, baseUrl, owner, billing) => ({ id, name: id, providerId: 'same-provider', protocol: 'openai',
    baseUrl, credentialRef: identities[owner].ref, billing, models: [{ id: sameModel }] });
  service.saveAccount(account('account-a', 'https://api.deepseek.com/v1', 'a', 'auto'));
  service.saveAccount(account('account-b', 'https://api.deepseek.com/v1', 'b', 'auto'));
  service.saveAccount(account('gateway', origin + '/v1', 'a', 'gateway'));
  service.saveAccount(account('dashboard', origin + '/v1', 'b', 'dashboard'));
  service.saveAccount(account('unsupported', unsupportedOrigin + '/v1', 'a', 'auto'));
  const scope = { hostId, workspaceId: null, sessionId: 'balance-active-session' };
  const session = ctx.sessions.create(SessionId(scope.sessionId));
  service.saveRoute(scope, 'account-a', sameModel);
  const summaryBefore = JSON.stringify(service.summary(scope)), sessionBefore = session.seq;
  const diskBefore = await diskSnapshot();
  // Do not fake setTimeout, sockets or fetch: only local snapshot timestamps/expiry need a predictable clock.
  mock.timers.enable({ apis: ['Date'], now: Date.parse('2026-12-02T12:00:00Z') });

  const results = {};
  const wire = (url, owner, payload, status = 200, headers = {}) => ({
    url, path: new URL(url).pathname, owner, payload, status, headers,
  });
  async function read(label, accountId, replies, options = {}) {
    assert.equal(pending.length, 0);
    pending.push(...replies);
    const before = received.length, attemptsBefore = fetchCalls;
    const result = await Promise.race([service.readBilling(accountId, undefined, options), failure.promise]);
    assert.equal(pending.length, 0, 'Every armed receiver request must be consumed');
    assert.equal(received.length - before, replies.length);
    assert.equal(fetchCalls - attemptsBefore, replies.length, 'No discovery, fallback or unplanned retry is allowed');
    assertPrivateValuesAbsent(JSON.stringify(result));
    assert.equal(result.kind, 'provider-billing');
    assert.equal(result.accountId, accountId);
    if (!result.cached) assert.equal(result.checkedAt, Date.now(), 'A live result reports its observation/attempt instant');
    results[label] = result;
    return result;
  }
  function available(result, origin, scope, source, values) {
    assert.ok(Number.isSafeInteger(result.expiresAt) && result.expiresAt >= result.checkedAt &&
      result.expiresAt <= result.checkedAt + 30_000, 'Local reuse must not outlive the 30-second bound');
    assert.deepEqual(result, { kind: 'provider-billing', accountId: result.accountId, origin, scope, source,
      checkedAt: Date.now(), status: 'available', cached: false, expiresAt: result.expiresAt, ...values });
  }
  function unavailable(result, origin, status, reason, httpStatus, source) {
    const allowedKeys = new Set(['kind', 'accountId', 'origin', 'scope', 'source', 'checkedAt', 'status', 'reason', 'httpStatus', 'failedAt']);
    assert.ok(Object.keys(result).every(key => allowedKeys.has(key)), 'Failure must not retain any balance, cache or upstream fields');
    assert.equal(result.origin, origin);
    assert.equal(result.scope, 'account');
    assert.equal(result.status, status);
    assert.equal(result.reason, reason);
    if (httpStatus !== undefined) assert.equal(result.httpStatus, httpStatus);
    assert.equal(result.source, source);
    assert.equal(Object.hasOwn(result, 'failedAt'), source !== undefined);
    assert.equal(result.failedAt, source, 'HTTP failures must identify the armed endpoint, not a redirected origin');
  }

  // Same shapes as providers.json / upstream providerBilling.ts, with nonzero components retained per currency.
  const multi = { is_available: true, balance_infos: [
    { currency: 'CNY', total_balance: '12.34', granted_balance: '2.34', topped_up_balance: '10' },
    { currency: 'USD', total_balance: '2.50', granted_balance: '0.50', topped_up_balance: '2' },
  ] };
  const zero = value => ({ is_available: false, balance_infos: [
    { currency: 'CNY', total_balance: value, granted_balance: value, topped_up_balance: value },
  ] });
  const denied = owner => ({ message: upstreamCanary, supplied: identities[owner].value,
    reference: identities[owner].ref, session: cookieCanary });
  const positive = await read('official', 'account-a', [wire(officialURL, 'a', multi)]);
  available(positive, 'https://api.deepseek.com', 'account', '/user/balance', { providerAvailable: true, remaining: [
    { amount: 12.34, currency: 'CNY', granted: 2.34, toppedUp: 10 },
    { amount: 2.5, currency: 'USD', granted: 0.5, toppedUp: 2 },
  ] });
  const zeroValues = { providerAvailable: false, remaining: [{ amount: 0, currency: 'CNY', granted: 0, toppedUp: 0 }] };
  available(await read('zero', 'account-b', [wire(officialURL, 'b', zero('0'))]),
    'https://api.deepseek.com', 'account', '/user/balance', zeroValues);
  const secondZero = await read('zeroAgain', 'account-b', [wire(officialURL, 'b', zero(0))], { refresh: true });
  available(secondZero, 'https://api.deepseek.com', 'account', '/user/balance', zeroValues);
  mock.timers.setTime(positive.checkedAt + 5000);
  const kept = await read('accountACached', 'account-a', []);
  assert.deepEqual(kept, { ...positive, cached: true }, 'B must not replace A; a hit keeps the actual observation time');
  unavailable(await read('refreshDenied', 'account-a', [wire(officialURL, 'a', denied('a'), 401)], { refresh: true }),
    'https://api.deepseek.com', 'unavailable', 'unauthorized', 401, '/user/balance');
  // A failed force refresh clears the former positive amount; failures themselves cannot suppress the next HTTP read.
  unavailable(await read('afterRefreshDenied', 'account-a', [wire(officialURL, 'a', denied('a'), 401)]),
    'https://api.deepseek.com', 'unavailable', 'unauthorized', 401, '/user/balance');
  mock.timers.setTime(secondZero.expiresAt + 1);
  unavailable(await read('expiredThenDenied', 'account-b', [wire(officialURL, 'b', denied('b'), 401)]),
    'https://api.deepseek.com', 'unavailable', 'unauthorized', 401, '/user/balance');
  unavailable(await read('missing', 'account-b', [wire(officialURL, 'b', { is_available: false })]),
    'https://api.deepseek.com', 'unavailable', 'missing-data', undefined, '/user/balance');
  unavailable(await read('staleZero', 'account-b', [wire(officialURL, 'b', zero('0'), 200, { Age: '30' })]),
    'https://api.deepseek.com', 'unavailable', 'expired', 200, '/user/balance');
  unavailable(await read('invalid', 'account-b', [wire(officialURL, 'b', { balance_infos: [{ currency: 'CNY', total_balance: '' }] })]),
    'https://api.deepseek.com', 'unavailable', 'invalid-data', 200, '/user/balance');

  available(await read('gateway', 'gateway', [
    wire(statusURL, undefined, { data: { quota_per_unit: 500000, quota_display_type: 'CNY', usd_exchange_rate: 7 } }),
    wire(quotaURL, 'a', { success: true, data: { total_used: 1000000, total_available: 500000, unlimited_quota: false } }),
  ]), origin, 'apiKey', '/api/usage/token/', { used: [{ amount: 14, currency: 'CNY' }],
    remaining: [{ amount: 7, currency: 'CNY' }], unlimited: false });
  available(await read('dashboard', 'dashboard', [wire(dashboardURL, 'b', { object: 'list', total_usage: 1234 })]),
    origin, 'account', '/v1/dashboard/billing/usage', { used: [{ amount: 12.34, currency: null }] });
  unavailable(await read('unsupported', 'unsupported', []), unsupportedOrigin, 'unsupported', 'unsupported-source');
  unavailable(await read('redirectRefused', 'dashboard', [wire(dashboardURL, 'b', denied('b'), 302,
    { location: redirectedOrigin + '/must-not-receive' })], { refresh: true }),
  origin, 'unavailable', 'redirect-refused', 302, '/v1/dashboard/billing/usage');

  assert.equal(blockedCalls, 0, 'Unsupported origins must be rejected before reaching even the test transport');
  assert.equal(unsupportedAttempts, 0);
  assert.equal(redirectedAttempts, 0);
  assert.equal(redirectedRequests, 0, 'The second origin must receive neither a request nor credentials');
  const summary = service.summary(scope);
  assert.equal(summary.requests, 0);
  assert.deepEqual(summary.reported, {});
  assert.deepEqual(summary.estimated, {});
  assert.deepEqual(service.listRequests(scope), []);
  assert.ok(JSON.stringify(summary) === summaryBefore, 'Balance reads changed the active session ledger');
  assert.equal(session.seq, sessionBefore, 'Balance reads appended native session events');
  assert.ok(ctx.sessions.get(session.id) === session, 'The original session must remain active');
  const diskAfter = await diskSnapshot();
  assert.deepEqual(diskAfter, diskBefore, 'Billing must not write balances, secrets, or a second disk cache');
  assert.deepEqual(JSON.parse(await readFile(statePath, 'utf8')).requests, []);
  const byPath = {};
  for (const call of received) byPath[call.path] = (byPath[call.path] ?? 0) + 1;
  evidence = { schema: 1, proof: 'installed-cordis-balance-loopback', runtime: process.version, results,
    receiver: { calls: received.length, byPath, observations: received, redirectedRequests },
    transport: { calls: fetchCalls, blockedCalls, unsupportedAttempts, redirectedAttempts },
    session: { id: session.id, summary, logUnchanged: true },
    persistence: { unchanged: true, inspectedFiles: diskAfter.filter(entry => !entry.directory).length } };
  assertPrivateValuesAbsent(JSON.stringify(evidence));
} finally {
  try { await ctx?.fiber.dispose(); }
  finally {
    mock.timers.reset();
    globalThis.fetch = nativeFetch;
    for (const identity of Object.values(identities)) delete process.env[identity.ref];
    await Promise.all([stop(receiver), stop(redirectTarget)]);
  }
}
// Only this sanitized result leaves the subprocess. The test wrapper optionally writes one evidence file.
console.log(JSON.stringify(evidence));
