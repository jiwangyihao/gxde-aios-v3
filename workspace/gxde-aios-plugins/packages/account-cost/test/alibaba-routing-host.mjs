// Three owned HTTP receivers exercise the unmodified DSH Host, native settings/selector and account-cost plugin.
// Alibaba labels identify synthetic configured accounts, not a claim about vendor presets, entitlement or live endpoints.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const require = createRequire(import.meta.url);
const evidenceDir = process.argv[2] ? resolve(process.argv[2]) : undefined;
const shared = 'qwen-plus';
const plans = ['coding', 'standard', 'token'];
const fixtures = Object.fromEntries(plans.map((plan, i) => [plan, {
  plan, accountId: 'alibaba-' + plan, provider: 'owned-alibaba-' + plan,
  credentialRef: 'GXDE_P2_' + plan.toUpperCase(), secret: 'synthetic-w6-' + plan + '-' + randomUUID(),
  path: plan === 'standard' ? '/compatible-mode/v1' : '/v1', only: 'p2-' + plan + '-only',
  // Leave room above native compaction headroom; this suite measures routing, not pressure failure.
  context: 131072 * (i + 1), revision: 1, generation: 1,
}]));
const requests = [], turns = [], failures = [], servers = [], credentials = [];
let host, phase = 'isolation', active;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const text = content => typeof content === 'string' ? content : content.filter(p => p.type === 'text').map(p => p.text).join('');
const catalog = f => [
  {id: shared, display_name: f.plan + ' shared ' + f.revision, context_window: f.context, max_tokens: 128, input_modalities: ['text']},
  {id: f.only, display_name: f.plan + ' exclusive', context_window: f.context, max_tokens: 128, input_modalities: ['text']},
];
const observed = f => catalog(f).map(m => ({id: m.id, name: m.display_name, contextWindowSize: m.context_window, maxTokens: 128, inputModalities: ['text']}));

async function output(name, value) {
  if (evidenceDir) await writeFile(join(evidenceDir, name), JSON.stringify(value, null, 2) + '\n', {mode: 0o600});
}

async function receiver(f) {
  const server = createServer((req, res) => {void (async () => {
    const chunks = []; let size = 0;
    for await (const chunk of req) {size += chunk.length; assert.ok(size <= 512 * 1024); chunks.push(chunk);}
    const rawBody = Buffer.concat(chunks, size).toString('utf8');
    const received = {id: requests.length, receiver: f.plan, origin: f.origin, method: req.method, path: req.url,
      credentialGeneration: f.generation, credentialMatched: req.headers.authorization === 'Bearer ' + f.secret,
      cookieAbsent: req.headers.cookie === undefined};
    requests.push(received);
    assert.ok(received.credentialMatched, 'credential reached the wrong receiver');
    assert.ok(received.cookieAbsent, 'native Host cookie must not reach the provider');
    if (req.method === 'GET') {
      assert.equal(req.url, f.path + '/models');
      received.response = {status: 200, body: {data: catalog(f)}};
      res.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify(received.response.body));
      return;
    }
    assert.equal(req.method, 'POST'); assert.equal(req.url, f.path + '/chat/completions');
    assert.ok(active); assert.equal(active.plan, f.plan, 'selected account reached the wrong endpoint');
    const body = JSON.parse(rawBody);
    assert.equal(body.model, active.model); assert.equal(body.stream, true);
    received.markerMatched = body.messages.some(m => m.role === 'user' && text(m.content) === active.marker);
    assert.ok(received.markerMatched);
    received.model = body.model; received.stream = body.stream;
    assert.ok([shared, f.only].includes(body.model), 'model belongs to a different account');
    received.case = active.label; received.requestId = active.requestId; received.sessionId = active.scope.sessionId;
    const reply = 'Received ' + f.plan + ' ' + body.model + ' ' + active.requestId;
    active.reply = reply;
    const chunk = (delta, finish_reason) => 'data: ' + JSON.stringify({id: 'owned-' + active.requestId,
      object: 'chat.completion.chunk', created: 1700000000, model: body.model,
      choices: [{index: 0, delta, finish_reason}]}) + '\n\n';
    const sse = chunk({role: 'assistant', content: reply}, null) + chunk({}, 'stop') + 'data: [DONE]\n\n';
    received.response = {status: 200, contentType: 'text/event-stream', reply, finishReason: 'stop'};
    res.writeHead(200, {'content-type': 'text/event-stream'}).end(sse);
  })().catch(error => {
    failures.push({receiver: f.plan, code: error.code ?? 'receiver-error'});
    if (!res.headersSent) res.writeHead(400);
    res.end();
  });});
  servers.push(server); server.listen(0, '127.0.0.1'); await once(server, 'listening');
  f.origin = 'http://127.0.0.1:' + server.address().port; f.baseUrl = f.origin + f.path;
}

async function main() {
  const root = await contextHome();
  assert.equal(process.env.M9_TEST_HOME, root.home);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY']) assert.equal(process.env[key], undefined);
  await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
  if (evidenceDir) await mkdir(evidenceDir, {recursive: true, mode: 0o700});
  for (const plan of plans) await receiver(fixtures[plan]);
  const ns = 'llm-pi-ai', statePath = join(root.home, 'accounts.json');
  try {
    phase = 'host';
    host = await startContextHost({...root, allowedOrigins: plans.map(p => fixtures[p].origin), patches: [
      {id: 'agent-default-model', config: {provider: fixtures.coding.provider, model: shared}},
      {insert: [{id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: {hostId: 'owned-p2', statePath}}]},
    ]});
    const {ctx, rpc, rpcFrame} = host, cost = ctx.gxdeAccountCost;
    assert.ok(cost && ctx.settings.writable);
    const descriptor = async () => (await rpc('settings/describe')).namespaces.find(n => n.ns === ns);
    const providers = Object.fromEntries(plans.map(plan => {
      const f = fixtures[plan];
      return [f.provider, {api: 'openai-completions', baseURL: f.baseUrl, apiKeyEnv: f.credentialRef,
        retryPolicy: {mode: 'normal', maxRetries: 0}, timeoutMs: 5000, compat: {supportsFinishReason: true},
        models: [shared, f.only].map(id => ({id, input: ['text'], contextWindow: f.context, maxTokens: 128}))}];
    }));
    phase = 'native-settings';
    const beforeSettings = await descriptor();
    const settingsFrame = await rpcFrame('settings/mutate', {ns, expectedRevision: beforeSettings.revision,
      ops: plans.map(plan => ({op: 'set', path: ['providers', fixtures[plan].provider], value: providers[fixtures[plan].provider]}))});
    assert.equal(settingsFrame.result.ok, true, JSON.stringify(settingsFrame.result));
    const afterSettings = await descriptor();
    for (const f of Object.values(fixtures)) assert.partialDeepStrictEqual(afterSettings.value.providers[f.provider], providers[f.provider]);
    const savedProfile = await readFile(ctx.settings.documentPath, 'utf8');
    for (const f of Object.values(fixtures)) {assert.ok(savedProfile.includes(f.baseUrl)); assert.ok(savedProfile.includes(f.credentialRef));}
    assert.equal(requests.length, 0, 'native settings edits must not dispatch provider requests');
    for (const f of Object.values(fixtures)) {
      await ctx.credentials.set(credentialRef(f.credentialRef), f.secret);
      credentials.push({plan: f.plan, credentialRef: f.credentialRef, value: f.secret, generation: 1});
      cost.saveAccount({id: f.accountId, name: 'Alibaba', providerId: 'alibaba', protocol: 'openai',
        baseUrl: f.baseUrl, credentialRef: f.credentialRef, nativeProvider: f.provider, billing: 'none', models: []});
    }
    phase = 'catalogs';
    const accounts = () => Object.fromEntries(cost.listAccounts().map(a => [a.id, a]));
    const seeded = await readFile(statePath, 'utf8');
    const previews = await Promise.all(plans.map(plan => cost.previewModelCatalog(fixtures[plan].accountId)));
    assert.equal(await readFile(statePath, 'utf8'), seeded, 'preview unexpectedly persisted account state');
    for (const [i, plan] of plans.entries()) {
      assert.deepEqual(previews[i].models, observed(fixtures[plan]));
      assert.throws(() => previews[i].save([fixtures[plans[(i + 1) % plans.length]].only]), /not in this account/);
      previews[i].save();
    }
    assert.equal(failures.length, 0);
    const initialAccounts = accounts();
    phase = 'standard-save';
    fixtures.standard.revision = 2;
    const standardPreview = await cost.previewModelCatalog(fixtures.standard.accountId);
    assert.deepEqual(standardPreview.models, observed(fixtures.standard));
    assert.deepEqual(accounts(), initialAccounts);
    standardPreview.save([fixtures.standard.only, shared]);
    const savedAccounts = accounts();
    for (const plan of ['coding', 'token']) assert.deepEqual(savedAccounts[fixtures[plan].accountId], initialAccounts[fixtures[plan].accountId]);
    assert.deepEqual(savedAccounts[fixtures.standard.accountId].models, observed(fixtures.standard).reverse());
    assert.deepEqual(JSON.parse(await readFile(statePath, 'utf8')).accounts, cost.listAccounts());
    const duplicateBefore = await readFile(statePath, 'utf8');
    assert.throws(() => cost.saveAccount({...savedAccounts[fixtures.standard.accountId], nativeProvider: fixtures.coding.provider}), /cannot identify two accounts/);
    assert.equal(await readFile(statePath, 'utf8'), duplicateBefore);
    const {workspace: {workspaceId}} = await rpc('workspace/create', {request: {path: root.workspace}});
    async function session() {
      const {sessionId} = await rpc('session/create', {request: {workspaceId, agentPreset: 'standard'}});
      return {hostId: cost.hostId, workspaceId, sessionId};
    }
    const mainScope = await session(), otherScope = await session();
    async function turn(label, plan, model, scope = mainScope) {
      phase = label; const f = fixtures[plan], requestId = randomUUID();
      const before = requests.length;
      cost.saveRoute(scope, f.accountId, model);
      const selected = (await cost.applyRoute(scope)).selected;
      assert.deepEqual(selected, {provider: f.provider, model});
      assert.equal(requests.length, before, 'selection unexpectedly dispatched a prompt');
      const marker = 'W6 ' + label + ' ' + requestId;
      active = {label, plan, model, scope, requestId, marker};
      const cursor = (await rpc('session/state', {request: {sessionId: scope.sessionId}})).cursor;
      assert.ok((await rpc('session/prompt', {request: {sessionId: scope.sessionId, requestId, mode: 'queue', content: [{type: 'text', text: marker}]}})).accepted);
      assert.equal((await rpc('session/wait', {request: {sessionId: scope.sessionId, timeoutMs: 5000}})).reason, 'idle');
      assert.deepEqual(failures, []);
      const rows = (await rpc('session/events', {request: {address: {kind: 'session', sessionId: scope.sessionId}, maxMessages: 128}})).records
        .filter(r => r.type === 'event' && r.event.seq > cursor).map(r => r.event);
      const answer = rows.findLast(e => e.type === 'assistant/message'), end = rows.findLast(e => e.type === 'turn/end');
      await output('turn-' + label + '.json', {label, scope, selected, requestId, receiptIds: requests.slice(before).map(r => r.id),
        userSeq: rows.find(e => e.type === 'user/message' && e.data.source?.rpcId === requestId)?.seq,
        answerSeq: answer?.seq, turnEndSeq: end?.seq, terminal: end?.data.reason.kind,
        errorCode: end?.data.reason.error?.code, errorStatus: end?.data.reason.error?.status});
      assert.equal(end?.data.reason.kind, 'completed', JSON.stringify(end?.data.reason)); assert.ok(answer && end.seq > answer.seq);
      assert.equal(text(answer.data.message.content), active.reply);
      assert.equal(answer.data.message.source.provider, f.provider); assert.equal(answer.data.message.source.model, model);
      const received = requests.slice(before); assert.equal(received.length, 1); assert.equal(received[0].receiver, plan);
      const ledger = cost.listRequests(scope).at(-1);
      assert.equal(ledger.accountId, f.accountId); assert.equal(ledger.native.provider, f.provider); assert.equal(ledger.model, model);
      const result = {label, plan, model, scope, requestId, selected, receiptId: received[0].id,
        answer: {seq: answer.seq, source: answer.data.message.source, content: answer.data.message.content}, terminal: end.data.reason.kind,
        ledger: {id: ledger.id, accountId: ledger.accountId, provider: ledger.native.provider, model: ledger.model}};
      turns.push(result); active = undefined; return result;
    }
    await turn('coding-shared', 'coding', shared);
    await turn('standard-shared', 'standard', shared);
    await turn('token-shared', 'token', shared);
    await turn('coding-again', 'coding', shared);
    await turn('standard-own-model', 'standard', fixtures.standard.only, otherScope);
    await turn('token-own-model', 'token', fixtures.token.only);
    const otherBefore = (await ctx.sessionController.resolveAgent(otherScope.sessionId)).agent.model.current();
    assert.deepEqual(otherBefore, {provider: fixtures.standard.provider, model: fixtures.standard.only});
    phase = 'token-foreign-model';
    const beforeRefusal = requests.length;
    const selectedBefore = (await ctx.sessionController.resolveAgent(mainScope.sessionId)).agent.model.current();
    cost.saveRoute(mainScope, fixtures.token.accountId, fixtures.coding.only);
    let refusal;
    await assert.rejects(() => cost.applyRoute(mainScope), error => {
      refusal = {code: error.code};
      return error.code === 'session/model-unavailable';
    });
    const afterRefusal = requests.length;
    assert.equal(afterRefusal, beforeRefusal);
    assert.deepEqual((await ctx.sessionController.resolveAgent(mainScope.sessionId)).agent.model.current(), selectedBefore);
    cost.saveRoute(mainScope, fixtures.token.accountId, fixtures.token.only);
    await turn('token-after-refusal', 'token', fixtures.token.only);
    assert.deepEqual((await ctx.sessionController.resolveAgent(otherScope.sessionId)).agent.model.current(), otherBefore);
    phase = 'coding-rotation';
    const oldCoding = fixtures.coding.secret;
    fixtures.coding.secret = 'synthetic-w6-coding-rotated-' + randomUUID();
    fixtures.coding.generation = 2;
    credentials.push({plan: 'coding', credentialRef: fixtures.coding.credentialRef, value: fixtures.coding.secret, generation: 2});
    await ctx.credentials.set(credentialRef(fixtures.coding.credentialRef), fixtures.coding.secret);
    assert.deepEqual(await cost.discoverModels(fixtures.coding.accountId), observed(fixtures.coding));
    await turn('coding-rotated', 'coding', fixtures.coding.only);
    await turn('standard-after-rotation', 'standard', shared, otherScope);
    await turn('token-after-rotation', 'token', shared);
    const stored = await readFile(statePath, 'utf8');
    for (const {value} of credentials) assert.ok(!stored.includes(value) && !savedProfile.includes(value));
    assert.ok(!stored.includes(oldCoding)); assert.deepEqual(failures, []); assert.equal(host.network.blocked, 0);
    const hashes = {};
    for (const path of ['src/index.ts', 'src/store.ts', 'src/providers.ts', 'src/types.ts', 'dist/index.js', 'dist/providers.js', 'dist/store.js'])
      hashes[path] = digest(await readFile(new URL('../' + path, import.meta.url)));
    const product = {seed: '16bd1c6660368c1718980cd37fb8017f7a8256ee', plugin: require('../package.json').version,
      dsh: require('@deepseek-ai/dsh/package.json').version, cordis: require('@deepseek-ai/cordis/package.json').version,
      node: process.version, sourceAndRuntimeSha256: hashes};
    const proof = {product, pid: process.pid, isolation: {home: root.home, dshHome: process.env.DSH_HOME,
      xdg: Object.fromEntries(Object.entries(process.env).filter(([k]) => k.startsWith('XDG_'))),
      blockedOperations: host.network.blocked, hostDesktopConnected: false},
      settings: {method: 'settings/mutate', rpcId: settingsFrame.rpcId, revisionBefore: beforeSettings.revision,
        revisionAfter: afterSettings.revision, providers, persistedSha256: digest(savedProfile)},
      catalog: {initialAccounts, savedAccounts, crossAccountSelectionRefused: true, duplicateNativeBindingRefused: true},
      turns, tokenForeignModel: {rejected: true, refusal, receiptCountBefore: beforeRefusal, receiptCountAfter: afterRefusal, selectedBefore,
        otherSessionUnchanged: true}, requestCount: requests.length,
      F065: {result: 'pass', cases: ['coding-shared', 'standard-shared', 'coding-again', 'coding-rotated', 'standard-after-rotation']},
      F066: {result: 'pass', cases: ['standard-shared', 'standard-own-model', 'standard-after-rotation']},
      F067: {result: 'pass', cases: ['token-shared', 'token-own-model', 'token-after-refusal', 'token-after-rotation']},
      limits: ['Configured synthetic accounts only; no Alibaba preset/editor implementation was added.',
        'Native settings RPC and session selector only; no Qt/browser UI or commercial endpoint was exercised.',
        'No vendor entitlement, real regional availability, billing, quota or plan reset claim.']};
    await output('proof.json', proof); return proof;
  } finally {
    try {await host?.close();}
    finally {
      for (const server of servers) if (server.listening) {
        const closed = Promise.withResolvers(); server.close(closed.resolve); server.closeAllConnections(); await closed.promise;
      }
      await output('receipts.json', {credentialsAreSynthetic: true, credentials: credentials.map(({value, ...identity}) => identity), requests, failures});
    }
  }
}
try {console.log('GXDE_ALIBABA_ROUTING ' + JSON.stringify(await main()));}
catch (error) {
  const line = String(error.stack).match(/alibaba-routing-host\.mjs:(\d+)/)?.[1];
  await output('failure.json', {phase, code: error.code ?? 'host-error', line});
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '\n'); process.exitCode = 1;
}
