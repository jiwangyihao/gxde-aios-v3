// Official web/base Host + shipping balance plugin + actual headless desktop objects.
// Only the model/billing HTTP receivers are synthetic. Never replace native services,
// projections, controllers, HTTP routes, authentication, or the balance plugin.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createHash, randomBytes} from 'node:crypto';
import {once} from 'node:events';
import {access, mkdir, readFile, realpath, stat, writeFile} from 'node:fs/promises';
import {constants} from 'node:fs';
import {createServer} from 'node:http';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {contextHome, startContextHost} from './context-host.mjs';

// Native/Qt diagnostics are never evidence. The parent receives one allowlisted
// report, or one fixed stage token; no exception message, key, or login URL.
const output = process.stdout.write.bind(process.stdout), errorOutput = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = function (_chunk, encoding, callback) {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
const prefix = 'GXDE_HEADER_STOCK_PROOF ', qtPrefix = 'GXDE_HEADER_QT ';
const known = 'deepseek-header-synthetic', unknown = 'header-undeclared', model = 'deepseek-header-model';
const executionWindow = 262144; // Exceeds the stock compaction headroom without changing its policy.
const modelRef = 'PARITY_HEADER_MODEL_KEY', gatewayRef = 'PARITY_HEADER_GATEWAY_KEY';
const usage = {
  declared: {prompt_tokens:1024, completion_tokens:256, total_tokens:1280, prompt_tokens_details:{cached_tokens:256}},
  undeclared: {prompt_tokens:83, completion_tokens:4, total_tokens:87, prompt_tokens_details:{cached_tokens:11}},
};
const modelKey = randomBytes(32).toString('hex'), keyA = randomBytes(32).toString('hex'), keyB = randomBytes(32).toString('hex');
const privateValues = [modelKey, keyA, keyB];
let stage = 'isolation', failure, host, receiver, child, childClosed, childResult, childTimer, qtFailure, report;
let offRequests, failureSessionId, lastQtObservation;

async function bounded(promise, milliseconds = 2000) {
  let timer;
  try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('deadline')), milliseconds); })]); }
  finally { clearTimeout(timer); }
}
function safe(value) {
  const text = JSON.stringify(value);
  assert.ok(text.length <= 256 * 1024 && !privateValues.some(secret => text.includes(secret)));
  assert.ok(!/\bBearer\s|[?&]token=|dsh-auth-|"(?:authorization|cookie|launchUrl|apiKey)"/i.test(text));
  return value;
}
async function providerReceiver() {
  const calls = [];
  let poisoned = false, modelPlan, balancePlan;
  const server = createServer((req, res) => {
    void (async () => {
      const path = req.url;
      assert.equal(req.headers.cookie, undefined);
      if (req.method === 'POST' && ['/declared/v1/chat/completions', '/undeclared/v1/chat/completions'].includes(path)) {
        const route = path.split('/')[1];
        assert.equal(modelPlan, route); modelPlan = undefined;
        assert.equal(req.headers.authorization, 'Bearer ' + modelKey);
        const chunks = []; let bytes = 0;
        for await (const chunk of req) { bytes += chunk.length; assert.ok(bytes <= 1024 * 1024); chunks.push(chunk); }
        const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
        assert.equal(body.model, model); assert.equal(body.stream, true);
        assert.ok(Array.isArray(body.messages) && body.messages.some(message => message.role === 'user'));
        const rawUsage = structuredClone(usage[route]);
        calls.push({kind:'model', method:req.method, path, model:body.model, stream:body.stream, usage:rawUsage});
        res.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store'});
        const frame = value => res.write('data: ' + JSON.stringify({id:'header-synthetic-reply', object:'chat.completion.chunk',
          created:1700000000, model, ...value}) + '\n\n');
        frame({choices:[{index:0, delta:{role:'assistant', content:'One synthetic header reply.'}, finish_reason:null}]});
        frame({choices:[{index:0, delta:{}, finish_reason:'stop'}]});
        frame({choices:[], usage:rawUsage});
        res.end('data: [DONE]\n\n');
        return;
      }
      assert.equal(req.method, 'GET');
      assert.ok(balancePlan && ['/api/status', '/api/usage/token/'].includes(path));
      let body;
      if (path === '/api/status') {
        assert.equal(req.headers.authorization, undefined);
        assert.equal(balancePlan.status++, 0);
        body = {success:true, data:{quota_per_unit:100, quota_display_type:balancePlan.unit,
          ...(balancePlan.unit === 'CNY' ? {usd_exchange_rate:7} : {})}};
      } else {
        assert.equal(balancePlan.status, 1); assert.equal(balancePlan.token++, 0);
        assert.equal(req.headers.authorization, 'Bearer ' + balancePlan.key);
        body = {success:true, data:{total_used:500, total_available:balancePlan.available, unlimited_quota:false}};
      }
      const responseHeaders = {'content-type':'application/json', 'cache-control':'no-store'};
      calls.push({kind:'balance', method:req.method, path, responseHeaders, response:structuredClone(body)});
      res.writeHead(200, responseHeaders).end(JSON.stringify(body));
    })().catch(() => { poisoned = true; if (!res.headersSent) res.writeHead(500); res.end(); });
  });
  server.requestTimeout = 4000;
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  return {
    origin:'http://127.0.0.1:' + server.address().port, calls,
    model(route) { assert.equal(modelPlan, undefined); modelPlan = route; },
    balance(unit, key, available) {
      if (balancePlan) assert.ok(balancePlan.status === 1 && balancePlan.token === 1);
      balancePlan = {unit, key, available, status:0, token:0};
    },
    check(models, balances) {
      assert.equal(poisoned, false);
      assert.equal(calls.filter(call => call.kind === 'model').length, models);
      assert.equal(calls.filter(call => call.kind === 'balance').length, balances);
    },
    async close() { const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await bounded(closed); },
  };
}

function launch(binary, qmlPath, options, bootstrap) {
  const frames = [], terminal = Promise.withResolvers();
  terminal.promise.catch(() => {});
  let pending, buffer = '', bytes = 0, diagnosticBytes = 0, protocolFailed = false;
  const fail = () => { protocolFailed = true; terminal.reject(new Error('qt-protocol')); };
  child = spawn(binary, [qmlPath], options);
  childClosed = new Promise(resolveClose => {
    child.once('error', fail);
    child.once('close', (code, signal) => {
      childResult = {code, signal}; resolveClose(childResult);
      if (code !== 0 || signal !== null) fail();
      else terminal.reject(new Error('qt-closed'));
    });
  });
  childTimer = setTimeout(fail, 14000);
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    bytes += Buffer.byteLength(chunk); buffer += chunk;
    if (bytes > 256 * 1024 || Buffer.byteLength(buffer) > 65536) { fail(); return; }
    let end;
    while ((end = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, end); buffer = buffer.slice(end + 1);
      try {
        assert.ok(line.startsWith(qtPrefix) && Buffer.byteLength(line) <= 32768);
        const frame = safe(JSON.parse(line.slice(qtPrefix.length)));
        assert.ok(frame && typeof frame === 'object' && !Array.isArray(frame));
        if (frame.step === 'failure-observation') lastQtObservation = frame;
        if (pending) { const resolveFrame = pending; pending = undefined; resolveFrame(frame); }
        else { assert.ok(frames.length < 2); frames.push(frame); }
      } catch { fail(); }
    }
  });
  let diagnostic = '';
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', chunk => {
    diagnosticBytes += Buffer.byteLength(chunk);
    if (diagnosticBytes > 4096) { fail(); return; }
    diagnostic += chunk;
    const marker = /^GXDE_HEADER_QT_FAILED ([a-z0-9-]{1,40})$/m.exec(diagnostic);
    if (marker) { qtFailure = marker[1]; fail(); }
  });
  child.stdin.on('error', fail);
  const send = value => {
    const line = JSON.stringify(value) + '\n';
    assert.ok(Buffer.byteLength(line) <= 16384 && !childResult && !child.stdin.destroyed);
    child.stdin.write(line);
  };
  send({step:'bootstrap', ...bootstrap});
  return {
    send(step) { send({step}); },
    async next(step) {
      assert.equal(protocolFailed, false);
      const frame = frames.length ? frames.shift() : await Promise.race([
        new Promise(resolveFrame => { assert.equal(pending, undefined); pending = resolveFrame; }), terminal.promise,
      ]);
      assert.equal(protocolFailed, false);
      assert.equal(frame.step, step);
      return frame;
    },
  };
}
async function stopChild() {
  clearTimeout(childTimer);
  if (!child || childResult) return;
  child.stdin.destroy();
  child.kill('SIGTERM');
  try { await bounded(childClosed); }
  catch { child.kill('SIGKILL'); await bounded(childClosed); }
}

try {
  assert.equal(process.argv.length, 4);
  const binary = await realpath(resolve(process.argv[2])), qmlPath = await realpath(resolve(process.argv[3]));
  const sourceRoot = fileURLToPath(new URL('../../', import.meta.url));
  assert.equal(qmlPath, await realpath(join(sourceRoot, 'gxde-aios-desktop/qml/ChatHeaderData.qml')));
  assert.ok((await stat(binary)).isFile()); await access(binary, constants.X_OK);
  const root = await contextHome();
  process.env.XDG_STATE_HOME = join(root.home, 'state'); await mkdir(process.env.XDG_STATE_HOME, {mode:0o700});
  const emptyBin = join(root.home, 'empty-bin'); await mkdir(emptyBin, {mode:0o700}); process.env.PATH = emptyBin;
  const qtEnv = Object.fromEntries(['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'].map(name => [name, process.env[name]]));
  Object.assign(qtEnv, {PATH:emptyBin, LANG:'C.UTF-8', QT_QPA_PLATFORM:'offscreen', QT_QUICK_BACKEND:'software',
    GXDE_PARITY_HEADER_ISOLATED:'1', DBUS_SESSION_BUS_ADDRESS:'unix:path=' + join(root.home, 'no-session-bus'),
    DBUS_SYSTEM_BUS_ADDRESS:'unix:path=' + join(root.home, 'no-system-bus')});
  const qtOptions = {cwd:root.home, env:qtEnv, stdio:['pipe', 'pipe', 'pipe'], shell:false};
  let launched = false;
  const allowChild = (kind, program, args, options) => {
    // Match the existing context fixtures: an empty PATH makes this native
    // capability probe fail ENOENT, without contacting the user's service manager.
    if (kind === 'spawnSync' && program === 'systemd-run' && options?.env?.PATH === emptyBin && !options.shell) return true;
    if (kind !== 'spawn' || program !== binary || options !== qtOptions || launched
        || !Array.isArray(args) || args.length !== 1 || args[0] !== qmlPath) return false;
    launched = true; return true;
  };
  receiver = await providerReceiver();
  const provider = route => ({api:'openai-completions', baseURL:receiver.origin + '/' + route + '/v1', apiKeyEnv:modelRef,
    defaultContextWindow:executionWindow, models:[{id:model, input:['text'], maxTokens:512, ...(route === 'declared' ? {contextWindow:8192} : {})}],
    timeoutMs:3500, retryPolicy:{mode:'normal', maxRetries:0}});
  stage = 'native-boot';
  host = await startContextHost({...root, allowChild, allowedOrigins:[receiver.origin], patches:[
    {id:'agent-default-model', config:{provider:known, model}},
    {id:'llm-pi-ai', config:{providers:{[known]:provider('declared'), [unknown]:provider('undeclared')}}},
    {insert:[
      {id:'gxde-plugin-balance', name:import.meta.resolve('gxde-plugin-balance'),
        config:{gateway:{origin:receiver.origin, credentialRef:gatewayRef}}},
      {id:'dsh-go-bridge', name:import.meta.resolve('dsh-go-bridge')},
    ]},
  ]});
  const {ctx, rpc} = host;
  assert.equal(ctx.profileContext.name, 'web');
  assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base') && ctx.dshGo);
  const {credentialRef} = await import('@deepseek-ai/dsh-credentials');
  const modelCredential = credentialRef(modelRef), gatewayCredential = credentialRef(gatewayRef);
  const officialCredential = credentialRef('DEEPSEEK_API_KEY');
  const nativeStore = [];
  async function credential(ref, value, operation) {
    if (value === undefined) await ctx.credentials.unset(ref); else await ctx.credentials.set(ref, value);
    const resolved = await ctx.credentials.resolve(ref), description = await ctx.credentials.describe(ref);
    if (value === undefined) assert.ok(resolved === undefined && !description.configured);
    else assert.ok(resolved?.value === value && resolved.source === 'file' && description.configured && description.writable);
    nativeStore.push({operation, configured:description.configured, ...(value === undefined ? {} : {source:resolved.source})});
  }
  await credential(modelCredential, modelKey, 'model-set');
  await credential(gatewayCredential, keyA, 'gateway-set');
  assert.equal(await ctx.credentials.resolve(officialCredential), undefined);
  assert.equal((await ctx.credentials.describe(officialCredential)).configured, false);
  const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
  const {sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId}});
  failureSessionId = sessionId;
  await rpc('session/selectModel', {request:{sessionId, provider:known, model}});

  // Observe real request arrivals without changing a native handler or response.
  const nativeRequests = [];
  const listener = req => {
    const path = req.url?.split('?')[0];
    if (typeof path === 'string' && (path.startsWith('/api/') || path.startsWith('/dsh-go/')))
      nativeRequests.push({method:req.method, path});
  };
  ctx.webServer.server.on('request', listener);
  offRequests = () => ctx.webServer.server.off('request', listener);
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const launchAddress = new URL(launchUrl);
  assert.equal(launchAddress.hostname, '127.0.0.1'); assert.equal(launchAddress.protocol, 'http:');
  privateValues.push(launchUrl, ...launchAddress.searchParams.values());
  stage = 'qt-start';
  const qt = launch(binary, qmlPath, qtOptions, {launchUrl, sessionId});
  const observations = {};
  observations.passive = await qt.next('passive');
  receiver.check(0, 0);
  assert.equal(observations.passive.context.contextText, '—%');
  assert.equal(observations.passive.balance.balanceText, '—');
  assert.equal(observations.passive.pluginData.deepseek.value, '未配置');
  assert.equal(observations.passive.pluginData.gateway.value, '未查询，请显式查询');
  const passiveViews = nativeRequests.filter(row => row.path === '/dsh-go/v1/views/gxde-plugin-balance/balance').length;
  assert.ok(passiveViews > 0);

  stage = 'reported-context';
  receiver.model('declared'); qt.send('prompt');
  observations.context = await qt.next('context'); receiver.check(1, 0);
  assert.equal(observations.context.context.contextRatio, usage.declared.prompt_tokens / 8192);
  assert.equal(observations.context.capacity.reportedTokens, usage.declared.prompt_tokens);
  assert.notEqual(observations.context.capacity.reportedTokens, usage.declared.total_tokens);
  async function nativeProjection() {
    const cut = await rpc('session/projections', {request:{sessionId}});
    assert.equal(cut.kind, 'sequenced');
    return safe({contextPressure:cut.values.contextPressure, tokenUsage:cut.values.tokenUsage, modelSelection:cut.values.modelSelection});
  }
  const nativeDeclared = await nativeProjection();
  assert.equal(nativeDeclared.contextPressure.pressureTokens, 1024);
  assert.ok(nativeDeclared.contextPressure.projectedTokens > 1024);
  assert.equal(nativeDeclared.tokenUsage.uncachedInputTokens, 768);
  assert.equal(nativeDeclared.tokenUsage.cacheReadTokens, 256);
  assert.equal(nativeDeclared.tokenUsage.outputTokens, 256);
  stage = 'passive-open'; qt.send('open-panel');
  observations.panel = await qt.next('panel'); receiver.check(1, 0);
  assert.ok(nativeRequests.filter(row => row.path === '/dsh-go/v1/views/gxde-plugin-balance/balance').length > passiveViews);
  assert.equal(observations.panel.balance.balanceText, '—');

  stage = 'explicit-positive';
  receiver.balance('USD', keyA, 1250); qt.send('query-positive');
  observations.positive = await qt.next('positive'); receiver.check(1, 2);
  assert.equal(observations.positive.balance.balanceText, '12.5 USD');
  assert.deepEqual(observations.positive.pluginData.gateway.summary.remaining, [{amount:12.5, currency:'USD'}]);
  assert.equal(observations.positive.pluginData.deepseek.summary, undefined);
  stage = 'native-credential-change';
  await credential(gatewayCredential, keyB, 'gateway-change'); receiver.check(1, 2); qt.send('credential-changed');
  observations.changed = await qt.next('changed'); receiver.check(1, 2);
  assert.equal(observations.changed.balance.balanceText, '—');
  assert.equal(observations.changed.pluginData.gateway.summary, undefined);
  stage = 'explicit-zero';
  receiver.balance('CNY', keyB, 0); qt.send('query-zero');
  observations.zero = await qt.next('zero'); receiver.check(1, 4);
  assert.equal(observations.zero.balance.balanceText, '0 CNY');
  assert.deepEqual(observations.zero.pluginData.gateway.summary.remaining, [{amount:0, currency:'CNY'}]);
  assert.equal(observations.zero.balance.balanceRows[0].source, 'gateway');
  stage = 'native-credential-unset';
  await credential(gatewayCredential, undefined, 'gateway-unset'); receiver.check(1, 4); qt.send('credential-unset');
  observations.unset = await qt.next('unset'); receiver.check(1, 4);
  assert.equal(observations.unset.balance.balanceText, '—');
  assert.equal(observations.unset.pluginData.gateway.summary, undefined);

  stage = 'unknown-window';
  receiver.model('undeclared'); qt.send('undeclared-prompt');
  observations.undeclared = await qt.next('undeclared'); receiver.check(2, 4);
  assert.equal(observations.undeclared.capacity.reportedTokens, 83);
  assert.equal(observations.undeclared.capacity.window, undefined);
  assert.equal(observations.undeclared.context.contextText, '—%');
  assert.equal(observations.undeclared.route.provider, unknown);
  assert.equal(observations.undeclared.route.model, model);
  const nativeUndeclared = await nativeProjection();
  const runtimeModel = await ctx.llm.resolveModelInfo(unknown, model);
  assert.equal(runtimeModel.context.contextWindow, executionWindow); // An execution default is not a model declaration.
  assert.equal(await ctx.credentials.resolve(officialCredential), undefined);
  stage = 'qt-clean-exit'; qt.send('finish'); await qt.next('done');
  child.stdin.end();
  assert.deepEqual(await bounded(childClosed), {code:0, signal:null}); clearTimeout(childTimer);
  receiver.check(2, 4); assert.equal(host.network.blocked, 0);
  const sources = {};
  for (const path of ['gxde-aios-desktop/tests/parity_header_stock.cpp', 'gxde-aios-desktop/qml/ChatHeaderData.qml',
    'gxde-aios-plugins/test/parity-header-stock-host.mjs', 'gxde-aios-plugins/packages/balance/src/index.ts'])
    sources[path] = createHash('sha256').update(await readFile(join(sourceRoot, path))).digest('hex');
  report = safe({status:'passed', runtime:process.version, recipe:'context-host.mjs / official web + dsh-base',
    providerAdapter:'@deepseek-ai/dsh-llm-pi-ai', sources, observations, nativeDeclared, nativeUndeclared,
    undeclaredExecutionDefault:runtimeModel.context.contextWindow, receiver:receiver.calls, nativeRequests, nativeStore,
    passiveHeaderBalanceCalls:0, passivePanelBalanceCalls:0, explicitQueries:2, modelCalls:2,
    officialCredentialConfigured:false, inferredModelAccount:false, nativeStoreChangeRetires:true, nativeStoreUnsetRetires:true,
    blockedNetwork:host.network.blocked, qtExit:childResult, cleanup:{qt:true, host:false, receiver:false}});
} catch {
  failure = qtFailure ? 'qt-' + qtFailure : stage;
  if (host && failureSessionId) {
    const cut = await host.rpc('session/projections', {request:{sessionId:failureSessionId}}).catch(() => null);
    const values = cut?.kind === 'sequenced' ? cut.values : {};
    const diagnostic = safe({status:'failed', stage:failure, receiver:receiver?.calls ?? [], client:lastQtObservation,
      native:{modelSelection:values.modelSelection, contextPressure:values.contextPressure, tokenUsage:values.tokenUsage}});
    await writeFile(join(process.env.HOME, 'header-safe-failure.json'), JSON.stringify(diagnostic, null, 2) + '\n',
      {flag:'wx', mode:0o600});
  }
} finally {
  try { await stopChild(); } catch { failure ??= 'qt-cleanup'; }
  try { offRequests?.(); await host?.close(); if (report) report.cleanup.host = true; }
  catch { failure ??= 'host-cleanup'; }
  try { await receiver?.close(); if (report) report.cleanup.receiver = true; }
  catch { failure ??= 'receiver-cleanup'; }
}
if (failure || !report) {
  errorOutput('GXDE_CONTEXT_CHECK_FAILED header-' + (failure ?? 'missing-report') + '\n');
  process.exitCode = 1;
} else {
  try { assert.equal(host.network.blocked, 0); output(prefix + JSON.stringify(safe(report)) + '\n'); }
  catch { errorOutput('GXDE_CONTEXT_CHECK_FAILED header-report-boundary\n'); process.exitCode = 1; }
}
