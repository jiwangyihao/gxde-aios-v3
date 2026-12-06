// F088: test-owned stored events through stock DSH projections and an explicit local Platform wallet.
// These deterministic usage fixtures are not inference receipts, prices or recovered user history.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, readlink, stat, writeFile} from 'node:fs/promises';
import {createServer, Server} from 'node:http';
import {createRequire} from 'node:module';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {gunzipSync} from 'node:zlib';
import {contextHome, startContextHost} from '../../gxde-aios-plugins/test/context-host.mjs';

const stdout = process.stdout.write.bind(process.stdout);
const stderr = process.stderr.write.bind(process.stderr);
let suppressedOutputWrites = 0;
// Installed Host diagnostics may contain model catalogs, private paths or launch URLs.
// Only the explicitly whitelisted protocol below leaves this disposable process.
const quietWrite = (_chunk, encoding, callback) => {
  suppressedOutputWrites++;
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
process.stdout.write = quietWrite;
process.stderr.write = quietWrite;

const requireInstalled = createRequire(new URL('../../gxde-aios-plugins/package.json', import.meta.url));
const installed = name => pathToFileURL(requireInstalled.resolve(name)).href;
const line = value => stdout((typeof value === 'string' ? value : JSON.stringify(value)) + '\n');
const scopeKeys = ['a', 'b', 'empty'];
const titles = {a: 'Accounting A stored usage', b: 'Accounting B stored usage', empty: 'Accounting empty session'};
const usageFixtures = {
  a: [{inputTokens: 11, outputTokens: 5, cacheReadTokens: 7, cacheWriteTokens: 2, totalTokens: 25},
    {inputTokens: 23, outputTokens: 13, cacheReadTokens: 3, cacheWriteTokens: 4, totalTokens: 43}],
  b: [{inputTokens: 31, outputTokens: 17, cacheReadTokens: 11, cacheWriteTokens: 1, totalTokens: 60}],
  empty: [],
};
const source = {kind: 'model', provider: 'deepseek', model: 'deepseek-chat'};
const viewport = process.env.GXDE_ACCOUNTING_VIEWPORT === '1';
// Long decimal strings and many rows exercise scrolling without inventing prices or rounding money.
const walletPayload = viewport ? {
  normal_wallets: Array.from({length: 24}, (_, index) => ({currency: index % 2 ? 'CNY' : 'USD',
    balance: '123456789012345678901234567890.' + '1234567890'.repeat(6) + String(730001 + index)})),
  bonus_wallets: Array.from({length: 24}, (_, index) => ({currency: index % 2 ? 'CNY' : 'USD',
    balance: '0.' + '9876543210'.repeat(6) + String(840001 + index)})),
} : {
  normal_wallets: [{currency: 'USD', balance: '27.375'}, {currency: 'CNY', balance: '0E-16'}],
  bonus_wallets: [{currency: 'USD', balance: '0.000'}, {currency: 'CNY', balance: '4.125'}],
};
const walletExpected = {status: 'ready', value: walletPayload.normal_wallets, bonusWallets: walletPayload.bonus_wallets};
const wire = {accountGetState: 0, accountGetBalance: 0, bridgeViews: 0, balanceSessions: [],
  sessionEvents: 0, sessionProjections: 0, sessionPrompts: 0,
  otherHostRequests: 0, observerSessionEvents: 0, observerSessionProjections: 0};
const wallet = {queries: 0, authenticatedQueries: 0, deniedQueries: 0, unexpectedCalls: 0,
  invalidClientHeaders: 0, responseDecodeFailures: 0, denialArmed: false, responses: []};
let inferenceRequests = 0, stage = 'isolation', host, receiver, stopInference;
const originalEmit = Server.prototype.emit;

// Observe responses AFTER the authentic gateway/controller has handled them. No RPC shim,
// fabricated Host return value, credential bypass, or interception of the desktop's requests.
function tapWalletResponse(response) {
  const chunks = [];
  let size = 0;
  const capture = (chunk, encoding) => {
    if (chunk === undefined || chunk === null) return;
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, typeof encoding === 'string' ? encoding : undefined);
    size += bytes.length;
    if (size <= 65_536) chunks.push(bytes);
  };
  const write = response.write, end = response.end;
  response.write = function(chunk, encoding, callback) {
    capture(chunk, encoding);
    return write.call(this, chunk, encoding, callback);
  };
  response.end = function(chunk, encoding, callback) {
    capture(chunk, encoding);
    return end.call(this, chunk, encoding, callback);
  };
  response.once('finish', () => {
    const encoding = response.getHeader('content-encoding') || 'identity';
    const meta = {encoding, bytes: size, httpStatus: response.statusCode};
    wallet.lastReply = meta;
    try {
      assert.ok(size <= 65_536);
      const bytes = Buffer.concat(chunks);
      assert.ok(encoding === 'identity' || encoding === 'gzip');
      const frame = JSON.parse((encoding === 'gzip' ? gunzipSync(bytes, {maxOutputLength:65_536}) : bytes).toString('utf8'));
      meta.envelope = frame.type; meta.ok = frame.result?.ok;
      assert.equal(frame.type, 'server-response');
      assert.equal(frame.result.ok, true);
      const value = frame.result.value;
      if (value !== null && value.status !== 'failed') assert.deepEqual(value, walletExpected);
      const safe = value === null ? null : value.status === 'failed' ? {status:'failed'} : {
        status:value.status, value:value.value, bonusWallets:value.bonusWallets};
      wallet.responses.push({httpStatus: response.statusCode, value: safe});
      // Keep the long viewport snapshots within the same bounded observation protocol.
      if (wallet.responses.length > (viewport ? 4 : 16)) wallet.responses.shift();
    } catch {
      wallet.responseDecodeFailures++;
    }
  });
}

Server.prototype.emit = function(event, ...args) {
  if (event === 'request' && this !== receiver) {
    const [request, response] = args;
    const path = request.url?.split('?')[0];
    const observer = request.headers['x-gxde-accounting-observer'] === '1';
    if (path === '/api/account/getBalance') {
      wire.accountGetBalance++;
      tapWalletResponse(response);
    } else if (path === '/api/account/getState') wire.accountGetState++;
    else if (path === '/dsh-go/v1/views/gxde-plugin-balance/balance') {
      wire.bridgeViews++;
      wire.balanceSessions.push(new URL(request.url, 'http://127.0.0.1').searchParams.get('sessionId'));
    } else if (path === '/api/session/prompt') wire.sessionPrompts++;
    else if (path === '/api/session/events') {
      wire.sessionEvents++;
      if (observer) wire.observerSessionEvents++;
    } else if (path === '/api/session/projections') {
      wire.sessionProjections++;
      if (observer) wire.observerSessionProjections++;
    } else wire.otherHostRequests++;
  }
  return originalEmit.call(this, event, ...args);
};

try {
  assert.equal(process.argv[2], process.cwd());
  for (const [namespace, variable] of [['net', 'GXDE_ACCOUNTING_OUTER_NET'], ['pid', 'GXDE_ACCOUNTING_OUTER_PID']]) {
    assert.ok(process.env[variable], 'The Python driver must supply the outer namespace identity');
    assert.notEqual(await readlink('/proc/self/ns/' + namespace), process.env[variable]);
  }
  const homeStat = await stat(process.cwd());
  assert.equal(homeStat.uid, process.getuid());
  assert.equal(homeStat.mode & 0o077, 0);
  // Ambient credentials and proxies must never become inputs to the fixture's stock providers.
  for (const name of Object.keys(process.env)) {
    if (/(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN)$/.test(name) || /^(?:https?|all|no)_proxy$/i.test(name)) delete process.env[name];
  }
  const isolation = await contextHome();
  const hostId = 'accounting-' + randomUUID(), workspaceId = 'workspace-' + randomUUID();
  const sessions = Object.fromEntries(scopeKeys.map(key => [key, {id: 'session-' + randomUUID(), title: titles[key]}]));

  stage = 'installed-packages';
  const dshVersion = JSON.parse(await readFile(new URL('../package.json', installed('@deepseek-ai/dsh/profile-boot')), 'utf8')).version;
  assert.equal(dshVersion, '0.2.2-rc.1');
  const [{Context}, {default: Storage}, storageJson, storageDomain, {workspaceDomainSpec}, {credentialKey}] = await Promise.all([
    import(installed('@deepseek-ai/cordis')), import(installed('@deepseek-ai/dsh-storage')),
    import(installed('@deepseek-ai/dsh-storage-json')), import(installed('@deepseek-ai/dsh-storage-domain')),
    import(installed('@deepseek-ai/dsh-workspace')), import(installed('@deepseek-ai/dsh-credentials')),
  ]);

  stage = 'local-platform';
  const token = 'test-owned-wallet-' + randomUUID();
  receiver = createServer((request, response) => {
    request.resume();
    const path = request.url?.split('?')[0];
    if (path !== '/api/v0/users/get_user_summary' || request.method !== 'GET') {
      wallet.unexpectedCalls++;
      if (/completions|messages|generateContent|responses/.test(path ?? '')) inferenceRequests++;
      response.writeHead(403); response.end(); return;
    }
    wallet.queries++;
    if (request.headers['x-dsh-auth-token'] !== token || request.headers.authorization !== undefined) {
      wallet.unexpectedCalls++;
      response.writeHead(401); response.end(); return;
    }
    wallet.authenticatedQueries++;
    // Record public, non-credential metadata only. No arbitrary/header dump.
    wallet.client = Object.fromEntries(['x-client-platform','x-client-version','x-client-locale',
      'x-client-timezone-offset','x-client-bundle-id'].map(k => [k, request.headers[k] ?? null]));
    // The Host chooses its Platform client tag; it is not the observer's OS or the wallet grant.
    if (!['web', 'desktop-win', 'desktop-mac'].includes(request.headers['x-client-platform']) || !request.headers['x-client-version']
        || !['en_US', 'zh_CN'].includes(request.headers['x-client-locale'])
        || !/^-?\d+$/.test(request.headers['x-client-timezone-offset'] ?? '')
        || request.headers['x-client-bundle-id'] !== '') {
      wallet.invalidClientHeaders++;
      response.writeHead(400); response.end(); return;
    }
    if (wallet.denialArmed) {
      wallet.denialArmed = false;
      wallet.deniedQueries++;
      response.writeHead(503); response.end(); return;
    }
    response.writeHead(200, {'content-type': 'application/json', 'cache-control': 'no-store'});
    response.end(JSON.stringify({code: 0, data: {biz_code: 0, biz_data: walletPayload}}));
  });
  receiver.listen(0, '127.0.0.1');
  await once(receiver, 'listening');
  const platformOrigin = 'http://127.0.0.1:' + receiver.address().port;

  // Use the shipped domain/schema/backend, before there is a live registry or competing writer.
  // WorkspaceRegistry.create() mints another ID: it is NOT a restore operation.
  stage = 'workspace-identity';
  const storageRoot = join(isolation.home, 'dsh', 'storages');
  const fixtureTime = Date.now();
  const seedContext = new Context(), fibers = [];
  try {
    fibers.push(await seedContext.plugin(Storage));
    fibers.push(await seedContext.plugin(storageJson, {root: storageRoot}));
    fibers.push(await seedContext.plugin(storageDomain, {backend: 'json'}));
    const domain = await seedContext.storageDomain.open(workspaceDomainSpec);
    try {
      const timestamp = new Date(fixtureTime).toISOString();
      await domain.table('workspaces').put(workspaceId, {path: isolation.workspace, title: 'Accounting display fixtures',
        sessionIds: [], createdAt: timestamp, updatedAt: timestamp});
      await domain.global.set({initialized: true, workspaceIds: [workspaceId], archivedSessionIds: [], pinnedSessionIds: []});
    } finally { await domain.close(); }
  } finally { for (const fiber of fibers.reverse()) await fiber.dispose(); }

  stage = 'stock-host';
  host = await startContextHost({...isolation, workspaceConfig: {hostId}, allowedOrigins: [platformOrigin], patches: [
    {id: 'storage-json', config: {root: storageRoot}},
    {id: 'credentials', config: {watch: false}},
    {id: 'deepseek-account', config: {platformOrigin, inferenceOrigin: platformOrigin, allowLoopbackHttp: true,
      requestTimeoutMs: 2000, balanceTimeoutMs: 2000, logoutMaxRetries: 0}},
    {insert: [{id: 'dsh-go-bridge', name: installed('dsh-go-bridge')},
      {id: 'gxde-plugin-balance', name: installed('gxde-plugin-balance')}]},
  ]});
  const {ctx} = host;
  stopInference = ctx.on('llm/stream', () => {
    inferenceRequests++;
    throw new Error('Accounting display fixture forbids inference');
  });
  assert.ok(ctx.sessionController && ctx.dshGo && ctx.workspaceRegistry && ctx.sessionTitle);
  const workspace = ctx.workspaceRegistry.get(workspaceId);
  assert.ok(workspace);
  assert.equal(workspace.path, isolation.workspace);

  stage = 'private-wallet-grant';
  const grantKey = credentialKey('deepseek-account-platform', 'default');
  await ctx.credentials.modifyRecord(grantKey, async previous => {
    assert.equal(previous, undefined);
    return {kind: 'grant', payload: {version: 1, token, issuer: platformOrigin}};
  });
  assert.equal((await ctx.deepseekAccount.getState()).status, 'credential-stored');

  const seeded = {};
  stage = 'native-usage-fixtures';
  for (const key of scopeKeys) {
    const seed = [];
    const append = (type, data, surface = false) => seed.push({type, seq: seed.length,
      time: fixtureTime + seed.length, data, ...(surface ? {surfaceOp: 'append'} : {})});
    for (const [index, usage] of usageFixtures[key].entries()) {
      const turn = index + 1, step = 1;
      append('turn/start', {turn});
      append('step/start', {turn, step});
      append('request/header', {header: {config: {provider: source.provider, model: source.model}},
        reason: index === 0 ? 'initial' : 'change'});
      append('request/context', {provider: source.provider, model: source.model});
      append('assistant/message', {turn, step, usage,
        message: {id: 'accounting-fixture-' + randomUUID(), role: 'assistant', source,
          content: [{type: 'text', text: 'Test-owned stored usage; no inference was performed.'}]},
        stream: [{type: 'chunk', time: fixtureTime + seed.length, chunk: {type: 'usage', usage}}],
      }, true);
      append('step/end', {turn, step});
      append('turn/end', {turn, reason: {kind: 'completed'}});
    }
    const session = ctx.sessions.create(sessions[key].id, {seed, meta: {cwd: isolation.workspace,
      createdAt: fixtureTime, isSeeded: false}});
    ctx.sessionTitle.rename(session, sessions[key].title);
    await ctx.sessions.flush(session);
    await workspace.attachSession(session.id);
    assert.ok(workspace.sessionIds.includes(session.id));
    seeded[key] = seed;
  }
  assert.deepEqual(new Set(workspace.sessionIds), new Set(scopeKeys.map(key => sessions[key].id)));

  stage = 'authenticated-observer';
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const origin = new URL(launchUrl).origin;
  const login = await fetch(launchUrl, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie);
  await login.body?.cancel();
  const observerHeaders = {cookie, 'x-gxde-accounting-observer': '1'};
  async function rpc(method, args) {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, origin), {method: 'POST', redirect: 'error',
      signal: AbortSignal.timeout(5000), headers: {...observerHeaders, 'content-type': 'application/json'},
      body: JSON.stringify({type: 'client-request', method, rpcId, payload: {args}})});
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response');
    assert.equal(frame.rpcId, rpcId);
    assert.equal(frame.result.ok, true);
    return frame.result.value;
  }
  // Only numeric/boolean projection facts leave the process, not routes or model catalogs.
  const numericProjection = value => value && typeof value === 'object'
    ? Object.fromEntries(Object.entries(value).filter(([, item]) => item === null || typeof item === 'number' || typeof item === 'boolean')) : null;
  async function observeSession(key) {
    const {id, title} = sessions[key];
    const projection = await rpc('session/projections', {request: {sessionId: id}});
    const history = await rpc('session/events', {request: {address: {kind: 'session', sessionId: id}, maxMessages: 100}});
    assert.equal(history.hasMore, false);
    const events = history.records.map(record => record.event);
    assert.equal(events.filter(event => event.type === 'user/message').length, 0);
    const completions = seeded[key].filter(event => event.type === 'assistant/message').map(original => {
      const event = events.find(event => event.seq === original.seq);
      assert.equal(event.type, original.type);
      assert.deepEqual(event.data, original.data);
      assert.equal(event.data.usage.cost, undefined);
      return {seq: event.seq, turn: event.data.turn, step: event.data.step, usage: event.data.usage,
        source: event.data.message.source, cost: null};
    });
    assert.equal(events.filter(event => event.type === 'assistant/message').length, completions.length);
    const usage = projection.values.tokenUsage, stats = projection.values.sessionStats;
    if (completions.length) assert.ok(usage && stats);
    if (usage) {
      for (const [field, input] of Object.entries({uncachedInputTokens: 'inputTokens', outputTokens: 'outputTokens',
        cacheReadTokens: 'cacheReadTokens', cacheWriteTokens: 'cacheWriteTokens'})) {
        assert.equal(usage[field], usageFixtures[key].reduce((sum, item) => sum + item[input], 0));
      }
    }
    if (stats) {
      assert.equal(stats.turns, completions.length);
      assert.equal(stats.steps, completions.length);
    }
    assert.equal(projection.values.cost ?? null, null, 'Token counts alone must not acquire a monetary price');
    assert.equal(projection.values.title, title);
    return {id, title,
      projection: {asOfSeq: projection.asOfSeq, contextPressure: numericProjection(projection.values.contextPressure),
        tokenUsage: numericProjection(projection.values.tokenUsage), cost: projection.values.cost ?? null,
        sessionStats: numericProjection(projection.values.sessionStats)}, completions};
  }
  const provenance = {
    dshVersion,
    source: 'Test-owned in-memory event fixtures, stored by the installed SessionStore; not inference receipts',
    projections: 'Stock sessionController, token-meter and session-stats; no replacement projection or provider',
    money: 'No Money was supplied; tokens and initialized counters do not imply a fee or a wallet balance',
    wallet: 'Independent test-owned Platform service through stock account/getBalance and a managed local grant',
  };
  async function observation() {
    const beforeQueries = wallet.queries;
    const inventory = await rpc('session/list', {_request: {}});
    const active = new Set(inventory.items.map(item => item.sessionId));
    const observedSessions = {};
    for (const key of scopeKeys) if (active.has(sessions[key].id)) observedSessions[key] = await observeSession(key);
    // No balance read is performed here. The parent separately requires no automatic UI reads.
    return {schema: 2, walletQueries: wallet.queries, inferenceRequests, sessions: observedSessions,
      wallet: {expected: walletExpected, responses: wallet.responses, authenticatedQueries: wallet.authenticatedQueries,
        client:wallet.client, lastReply:wallet.lastReply,
        deniedQueries: wallet.deniedQueries, denialArmed: wallet.denialArmed, invalidClientHeaders: wallet.invalidClientHeaders,
        responseDecodeFailures: wallet.responseDecodeFailures, sourceQueriesDuringObservation: wallet.queries - beforeQueries},
      wire: {...wire, unexpectedUpstreamCalls: wallet.unexpectedCalls, blockedNetworkOperations: host.network.blocked},
      provenance, suppressedNativeOutputWrites: suppressedOutputWrites};
  }

  stage = 'ready-observation';
  await observation();
  assert.equal(wallet.queries, 0);
  assert.equal(inferenceRequests, 0);
  assert.equal(wallet.unexpectedCalls, 0);
  assert.equal(host.network.blocked, 0);
  await writeFile(join(isolation.home, 'ready.json'), JSON.stringify({launchUrl, sessions}), {flag: 'wx', mode: 0o600});
  stage = 'ready';
  line('READY');
  for await (const command of createInterface({input: process.stdin})) {
    if (command === 'quit') break;
    if (command === 'deny-wallet') {
      assert.equal(wallet.denialArmed, false);
      wallet.denialArmed = true;
      line('OK');
    } else if (command === 'check-delete-refusal') {
      stage = 'stock-delete-capability';
      const cap = await fetch(new URL('/dsh-go/v1/sessions/deletion', origin), {headers:observerHeaders, redirect:'error', signal:AbortSignal.timeout(5000)});
      assert.equal(cap.status, 200);
      assert.deepEqual(await cap.json(), {version:1, supported:false});
      stage = 'stock-delete-refusal';
      const response = await fetch(new URL('/dsh-go/v1/sessions/delete', origin), {method: 'POST', redirect: 'error',
        signal: AbortSignal.timeout(5000), headers: {...observerHeaders, 'content-type': 'application/json'},
        body: JSON.stringify({sessionId: sessions.a.id})});
      assert.equal(response.status, 503);
      assert.equal((await response.json()).error.code, 'unavailable');
      const inventory = await rpc('session/list', {_request: {}});
      assert.ok(inventory.items.some(item => item.sessionId === sessions.a.id));
      stage = 'ready';
      line('OK');
    } else if (command === 'observe') {
      stage = 'observation';
      const value = JSON.stringify(await observation());
      assert.ok(Buffer.byteLength(value) <= 65_536, 'Observation exceeds the bounded protocol line');
      line(value);
      stage = 'ready';
    } else throw new Error('Unknown accounting fixture command');
  }
} catch (error) {
  // Never print raw Host errors, assertion operands, config objects, response bodies or URLs.
  const kind = /^[A-Za-z0-9_]+$/.test(error?.name ?? '') ? error.name : 'Error';
  stderr('ACCOUNTING_HOST_FAILED ' + stage + ' ' + kind + '\n');
  process.exitCode = 1;
} finally {
  const code = process.exitCode ?? 0;
  try {
    stopInference?.();
    await host?.close();
  } finally {
    if (receiver?.listening) {
      const closed = once(receiver, 'close');
      receiver.close(); receiver.closeAllConnections();
      await closed;
    }
    Server.prototype.emit = originalEmit;
    process.stdout.write = stdout;
    process.stderr.write = stderr;
    process.exitCode = code;
  }
}
