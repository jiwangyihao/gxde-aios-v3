// F088: isolated stock Host, retained W3 facts, and an explicitly local Platform wallet.
// This is a usage-only history projection, NOT a recovered transcript or a new receipt.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, readlink, stat, writeFile} from 'node:fs/promises';
import {createServer, Server} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath, pathToFileURL} from 'node:url';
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
const digest = value => createHash('sha256').update(value).digest('hex');
const line = value => stdout((typeof value === 'string' ? value : JSON.stringify(value)) + '\n');
const scopeKeys = ['a', 'b', 'empty'];
const titles = {a: 'W4 A retained usage', b: 'W4 B retained usage', empty: 'W4 Empty retained scope'};
const receiptDigest = '83adbe8472caaab12afbb6559052734982d9b33bc4d0549fdbfcd0495b08dac8';
const walletPayload = {
  normal_wallets: [{currency: 'USD', balance: '27.375'}, {currency: 'CNY', balance: '0E-16'}],
  bonus_wallets: [{currency: 'USD', balance: '0.000'}, {currency: 'CNY', balance: '4.125'}],
};
const walletExpected = {status: 'ready', value: walletPayload.normal_wallets, bonusWallets: walletPayload.bonus_wallets};
const wire = {accountGetState: 0, accountGetBalance: 0, bridgeViews: 0, sessionEvents: 0, sessionProjections: 0,
  otherHostRequests: 0, observerBridgeViews: 0, observerSessionEvents: 0, observerSessionProjections: 0};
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
      if (wallet.responses.length > 16) wallet.responses.shift();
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
    else if (path === '/dsh-go/v1/views/gxde-plugin-account-cost/account-cost') {
      wire.bridgeViews++;
      if (observer) wire.observerBridgeViews++;
    } else if (path === '/api/session/events') {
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
  const receiptPath = process.argv[3] ? resolve(process.argv[3])
    : fileURLToPath(new URL('../../gxde-aios-plugins/.tmp/session-usage/native-usage.json', import.meta.url));
  stage = 'retained-evidence';
  const receiptBytes = await readFile(receiptPath);
  assert.equal(digest(receiptBytes), receiptDigest, 'Expected the retained W3 receipt, not newly seeded model calls');
  const retained = JSON.parse(receiptBytes);
  assert.equal(retained.live.versions.dsh, '0.2.2-rc.1');
  assert.deepEqual(retained.cold.scopes, retained.live.scopes);
  const scopes = retained.cold.scopes;
  const {hostId, workspaceId} = scopes.a.scope;
  const sessions = Object.fromEntries(scopeKeys.map(key => [key, {id: scopes[key].scope.sessionId, title: titles[key]}]));
  assert.equal(new Set(scopeKeys.map(key => sessions[key].id)).size, 3);
  for (const key of scopeKeys) {
    assert.equal(scopes[key].scope.hostId, hostId);
    assert.equal(scopes[key].scope.workspaceId, workspaceId);
    for (const row of scopes[key].rows) {
      assert.deepEqual(row.scope, scopes[key].scope);
      assert.equal(row.reported, null);
      const completion = retained.live.completions.find(item => item.scope.sessionId === row.scope.sessionId && item.nativeEvent.seq === row.native.seq);
      assert.ok(completion);
      assert.deepEqual(completion.ledger, row);
      assert.equal(completion.nativeEvent.type, 'assistant/message');
    }
  }
  assert.deepEqual(scopes.a.summary.estimated, {EUR: {amount: 13.625, requests: 3}});
  assert.equal(scopes.a.summary.unpricedRequests, 2);
  assert.deepEqual(scopes.b.summary.estimated, {});
  assert.equal(scopes.b.summary.unpricedRequests, 1);
  assert.equal(scopes.empty.rows.length, 0);

  stage = 'installed-packages';
  const dshVersion = JSON.parse(await readFile(new URL('../package.json', installed('@deepseek-ai/dsh/profile-boot')), 'utf8')).version;
  assert.equal(dshVersion, '0.2.2-rc.1');
  const [{Context}, {default: Storage}, storageJson, storageDomain, {workspaceDomainSpec}, {credentialKey}, {costView}] = await Promise.all([
    import(installed('@deepseek-ai/cordis')), import(installed('@deepseek-ai/dsh-storage')),
    import(installed('@deepseek-ai/dsh-storage-json')), import(installed('@deepseek-ai/dsh-storage-domain')),
    import(installed('@deepseek-ai/dsh-workspace')), import(installed('@deepseek-ai/dsh-credentials')),
    import(new URL('./panel.js', installed('gxde-plugin-account-cost'))),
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
      await domain.table('workspaces').put(workspaceId, {path: isolation.workspace, title: 'W4 retained W3 usage',
        sessionIds: [], createdAt: timestamp, updatedAt: timestamp});
      await domain.global.set({initialized: true, workspaceIds: [workspaceId], archivedSessionIds: [], pinnedSessionIds: []});
    } finally { await domain.close(); }
  } finally { for (const fiber of fibers.reverse()) await fiber.dispose(); }

  // Only the connection metadata is relocated. The six historical RequestRecords, including
  // original account IDs, settled amounts and missing dimensions, are imported without mutation.
  // No new recordRequest/recordProviderUsage call, tariff calculation or balance query is made.
  stage = 'ledger-restore';
  const originalRoutes = {
    a: {accountId: 'account-a', provider: 'openrouter', credential: 'GXDE_USAGE_A'},
    b: {accountId: 'account-b', provider: 'gxde-usage-other', credential: 'GXDE_USAGE_B'},
  };
  const rows = scopeKeys.flatMap(key => scopes[key].rows);
  const accounts = Object.entries(originalRoutes).map(([key, route]) => ({
    id: route.accountId, name: 'Controlled loopback account ' + key, providerId: route.provider,
    nativeProvider: route.provider, protocol: 'openai', baseUrl: platformOrigin + '/native/' + key + '/v1',
    credentialRef: route.credential, billing: 'none',
    models: [...new Set(rows.filter(row => row.accountId === route.accountId).map(row => row.model))]
      .map(id => ({id, ...(key === 'a' ? {pricing: retained.live.tariff} : {})})),
  }));
  const finalRoute = retained.live.replay.currentRoute;
  assert.deepEqual(finalRoute.scope, scopes.a.scope);
  const statePath = join(isolation.home, 'retained-account-cost.json');
  const importedState = JSON.stringify({version: 1, accounts,
    routes: [finalRoute, {scope: scopes.empty.scope, accountId: finalRoute.accountId, model: finalRoute.model}], requests: rows});
  await writeFile(statePath, importedState, {flag: 'wx', mode: 0o600});
  const providers = Object.fromEntries(accounts.map(account => [account.nativeProvider, {
    api: 'openai-completions', baseURL: account.baseUrl, apiKeyEnv: account.credentialRef,
    models: account.models.map(model => ({id: model.id, input: ['text']})),
    timeoutMs: 2000, retryPolicy: {mode: 'normal', maxRetries: 0},
  }]));

  stage = 'stock-host';
  host = await startContextHost({...isolation, workspaceConfig: {hostId}, allowedOrigins: [platformOrigin], patches: [
    {id: 'storage-json', config: {root: storageRoot}},
    {id: 'credentials', config: {watch: false}},
    {id: 'deepseek-account', config: {platformOrigin, inferenceOrigin: platformOrigin, allowLoopbackHttp: true,
      requestTimeoutMs: 2000, balanceTimeoutMs: 2000, logoutMaxRetries: 0}},
    {id: 'llm-pi-ai', config: {providers}},
    {id: 'agent-default-model', config: {provider: originalRoutes.a.provider, model: accounts[0].models[0].id}},
    {insert: [{id: 'dsh-go-bridge', name: installed('dsh-go-bridge')},
      {id: 'gxde-plugin-account-cost', name: installed('gxde-plugin-account-cost'), config: {hostId, statePath}}]},
  ]});
  const {ctx} = host;
  stopInference = ctx.on('llm/stream', () => {
    inferenceRequests++;
    throw new Error('W4 retained-evidence fixture forbids inference');
  });
  assert.ok(ctx.gxdeAccountCost && ctx.dshGo && ctx.workspaceRegistry && ctx.sessionTitle);
  const workspace = ctx.workspaceRegistry.get(workspaceId);
  assert.ok(workspace);
  assert.equal(workspace.path, isolation.workspace);
  assert.equal(ctx.gxdeAccountCost.hostId, hostId);

  stage = 'private-wallet-grant';
  const grantKey = credentialKey('deepseek-account-platform', 'default');
  await ctx.credentials.modifyRecord(grantKey, async previous => {
    assert.equal(previous, undefined);
    return {kind: 'grant', payload: {version: 1, token, issuer: platformOrigin}};
  });
  assert.equal((await ctx.deepseekAccount.getState()).status, 'credential-stored');

  const projected = {};
  stage = 'native-usage-projection';
  for (const key of scopeKeys) {
    const completions = retained.live.completions.filter(item => item.scope.sessionId === sessions[key].id)
      .sort((a, b) => a.nativeEvent.seq - b.nativeEvent.seq);
    const end = completions.length ? completions.at(-1).nativeEvent.seq + 3 : 1;
    const seed = Array.from({length: end}, (_, seq) => ({type: 'plugin:gxde-accounting/omitted-history', seq,
      time: fixtureTime + seq, ignorable: true,
      data: {origin: 'W4 test scaffolding', reason: 'Original transcript event not retained; no historical content claimed'}}));
    const completionSeqs = new Set();
    const place = (seq, type, data, surface = false) => {
      assert.equal(seed[seq].type, 'plugin:gxde-accounting/omitted-history');
      seed[seq] = {type, seq, time: fixtureTime + seq, data, ...(surface ? {surfaceOp: 'append'} : {})};
    };
    for (const completion of completions) {
      const {seq, turn, step, source, usage, usageChunks} = completion.nativeEvent;
      // Brackets and headers make the usage-only projection readable by stock consumers.
      // Their positions/times are scaffold, not claims about the missing W3 transcript.
      place(seq - 5, 'turn/start', {turn});
      place(seq - 4, 'step/start', {turn, step});
      place(seq - 3, 'request/header', {header: {config: {provider: source.provider, model: source.model}},
        reason: completion === completions[0] ? 'initial' : 'change'});
      place(seq - 2, 'request/context', {provider: source.provider, model: source.model});
      place(seq, 'assistant/message', {turn, step, usage,
        message: {id: 'w4-usage-projection-' + randomUUID(), role: 'assistant', source, content: []},
        stream: usageChunks.map(chunk => ({type: 'chunk', time: fixtureTime + seq, chunk: {type: 'usage', usage: chunk}})),
      }, true);
      place(seq + 1, 'step/end', {turn, step});
      place(seq + 2, 'turn/end', {turn, reason: {kind: 'completed'}});
      completionSeqs.add(seq);
    }
    const session = ctx.sessions.create(sessions[key].id, {seed, meta: {cwd: isolation.workspace,
      createdAt: fixtureTime, isSeeded: false}});
    ctx.sessionTitle.rename(session, sessions[key].title);
    await ctx.sessions.flush(session);
    await workspace.attachSession(session.id);
    assert.ok(workspace.sessionIds.includes(session.id));
    projected[key] = {completions, completionSeqs: [...completionSeqs],
      scaffoldSeqs: seed.filter(event => !completionSeqs.has(event.seq)).map(event => event.seq)};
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
    const {id, title} = sessions[key], expected = scopes[key];
    const actualRows = ctx.gxdeAccountCost.listRequests(expected.scope);
    const summary = ctx.gxdeAccountCost.summaryForSession(id);
    assert.deepEqual(actualRows, expected.rows);
    assert.deepEqual(summary, expected.summary);
    const projection = await rpc('session/projections', {request: {sessionId: id}});
    const history = await rpc('session/events', {request: {address: {kind: 'session', sessionId: id}, maxMessages: 100}});
    assert.equal(history.hasMore, false);
    const events = history.records.map(record => record.event);
    assert.equal(events.filter(event => event.type === 'user/message').length, 0);
    const completions = projected[key].completions.map(original => {
      const event = events.find(event => event.seq === original.nativeEvent.seq);
      assert.equal(event.type, original.nativeEvent.type);
      assert.equal(event.data.turn, original.nativeEvent.turn);
      assert.equal(event.data.step, original.nativeEvent.step);
      assert.deepEqual(event.data.message.source, original.nativeEvent.source);
      assert.deepEqual(event.data.message.content, []);
      assert.deepEqual(event.data.usage, original.nativeEvent.usage);
      assert.deepEqual(event.data.stream.map(record => record.chunk.usage), original.nativeEvent.usageChunks);
      return {seq: event.seq, turn: event.data.turn, step: event.data.step, usage: event.data.usage,
        sourceMatchesRetained: true, nativeMoney: null};
    });
    assert.equal(events.filter(event => event.type === 'assistant/message').length, completions.length);
    assert.equal(projection.values.title, title);
    const panelUrl = new URL('/dsh-go/v1/views/gxde-plugin-account-cost/account-cost', origin);
    panelUrl.search = new URLSearchParams({v: '1', app: '0.1.0', locale: 'en-US', sessionId: id}).toString();
    const response = await fetch(panelUrl, {headers: observerHeaders, redirect: 'error', signal: AbortSignal.timeout(5000)});
    assert.equal(response.status, 200);
    const panel = await response.json();
    assert.equal(panel.v, 1);
    assert.equal(panel.pkg, 'gxde-plugin-account-cost');
    assert.equal(panel.id, 'account-cost');
    assert.deepEqual(panel.view, costView(summary));
    return {id, title, scope: expected.scope, summary,
      projection: {asOfSeq: projection.asOfSeq, contextPressure: numericProjection(projection.values.contextPressure),
        tokenUsage: numericProjection(projection.values.tokenUsage),
        sessionStats: numericProjection(projection.values.sessionStats)},
      completions, records: actualRows.map(row => ({id: row.id, accountId: row.accountId, usage: row.usage,
        rowSha256: digest(JSON.stringify(row)), usageSource: row.usageSource, reported: row.reported,
        unverifiedZeroDimensions: row.native.unverifiedZeroDimensions ?? []})),
      bridge: {pkg: panel.pkg, id: panel.id, view: panel.view},
      provenance: {preservedCompletionSeqs: projected[key].completionSeqs, scaffoldSeqs: projected[key].scaffoldSeqs}};
  }
  const provenance = {
    source: '.tmp/session-usage/native-usage.json', sha256: receiptDigest,
    fullNativeTranscriptAvailable: false, liveAndColdRowsEqual: true,
    ledger: 'Unchanged W3 cold.scopes rows restored by the installed AccountCost Store; no new settlements',
    native: 'Usage-only projection through stock SessionStore.create and Workspace.attachSession; NOT the original full history',
    preserved: ['hostId', 'workspaceId', 'sessionId', 'ledger rows including accountId and estimate',
      'completion seq/type/turn/step/source/usage', 'usage chunk values and order'],
    scaffolding: ['private cwd relocation', 'workspace timestamps/title', 'session header/timestamps/title',
      'gap records', 'turn/step brackets and terminal reason', 'request header/context positions',
      'assistant message IDs and empty content', 'usage chunk timestamps'],
    absent: ['original messages', 'original complete stream', 'original timing', 'native Money', 'provider invoice'],
    tariff: 'Retained explicit synthetic W3 tariff estimate, not a provider report',
    wallet: 'Independent test-owned Platform service through stock account/getBalance and managed local grant; not W3 /user/balance or gateway snapshots',
  };
  async function observation() {
    const beforeQueries = wallet.queries;
    const observedSessions = {};
    for (const key of scopeKeys) observedSessions[key] = await observeSession(key);
    assert.equal(await readFile(statePath, 'utf8'), importedState, 'Observation must not write another accounting record');
    // No balance read is performed here. The parent separately requires no automatic UI reads.
    return {schema: 1, walletQueries: wallet.queries, inferenceRequests, sessions: observedSessions,
      wallet: {expected: walletExpected, responses: wallet.responses, authenticatedQueries: wallet.authenticatedQueries,
        client:wallet.client, lastReply:wallet.lastReply,
        deniedQueries: wallet.deniedQueries, denialArmed: wallet.denialArmed, invalidClientHeaders: wallet.invalidClientHeaders,
        responseDecodeFailures: wallet.responseDecodeFailures, sourceQueriesDuringObservation: wallet.queries - beforeQueries},
      wire: {...wire, unexpectedUpstreamCalls: wallet.unexpectedCalls, blockedNetworkOperations: host.network.blocked},
      provenance: {...provenance, ledgerBytesUnchanged: true}, suppressedNativeOutputWrites: suppressedOutputWrites};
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
