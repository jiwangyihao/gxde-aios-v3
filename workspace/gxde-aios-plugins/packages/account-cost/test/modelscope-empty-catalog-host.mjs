// Exercise the installed Host and durable session, not an isolated discovery adapter.
// ModelScope identifies a configured account; only the owned HTTP boundary is synthetic.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdir, readFile, stat, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const [mode, fixturePath, serializedScope] = process.argv.slice(2);
const provider = 'owned-modelscope', model = 'owned-valid-model', fallback = 'boot-fallback';
const ref = 'GXDE_F071_SYNTHETIC', ns = 'llm-pi-ai', hostId = 'owned-f071';
const require = createRequire(import.meta.url);
const digest = value => createHash('sha256').update(value).digest('hex');
let phase = 'home';
async function fileSnapshot(path) {
  const [bytes, info] = await Promise.all([readFile(path), stat(path, {bigint: true})]);
  return {sha256: digest(bytes), identity: [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].map(String), mode: Number(info.mode & 0o777n)};
}

async function run() {
  assert.ok(mode === 'hot' || mode === 'cold');
  const root = await contextHome(mode === 'hot' ? 'restartable' : 'reopen');
  assert.equal(process.env.M9_TEST_HOME, root.home);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY']) assert.equal(process.env[key], undefined);
  if (mode === 'hot') await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
  const fixture = JSON.parse(await readFile(fixturePath, 'utf8'));
  const url = new URL(fixture.origin);
  assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.1'); assert.ok(url.port);
  const statePath = join(root.home, 'accounts.json'), profile = prepareProfile('web');
  if (mode === 'hot') {
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
      {id: ns, config: {providers: {[provider]: {api: 'openai-completions', baseURL: fixture.origin + '/v1', apiKeyEnv: ref,
        retryPolicy: {mode: 'normal', maxRetries: 0}, models: [
          {id: model, name: 'Owned saved model', contextWindow: 49152, maxTokens: 29},
          {id: fallback, contextWindow: 49152, maxTokens: 17},
        ]}}}},
      {insert: [{id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: {hostId, statePath}}]},
    ]), {mode: 0o600});
  }
  const loaded = {};
  for (const [key, path] of Object.entries({
    accountCost: fileURLToPath(import.meta.resolve('gxde-plugin-account-cost')),
    store: fileURLToPath(new URL('../dist/store.js', import.meta.url)),
    discovery: fileURLToPath(new URL('../dist/providers.js', import.meta.url)),
    workspace: fileURLToPath(import.meta.resolve('gxde-plugin-workspace')),
    nativeAdapter: require.resolve('@deepseek-ai/dsh-llm-pi-ai'),
    sessionController: require.resolve('@deepseek-ai/dsh-api-session-controller'),
  })) loaded[key] = {path, sha256: digest(await readFile(path))};
  phase = 'boot';
  // Deliberately different from the saved choice: cold hydration must not silently use a boot default.
  const h = await startContextHost({...root, allowedOrigins: [fixture.origin], patches: [
    {id: 'agent-default-model', config: {provider, model: fallback}},
    {id: 'preset-standard', config: {id: 'standard', name: 'Owned F071', plugins: [
      {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {prefix: 'Reply briefly.', complete: true, includeRuntimeContext: false}},
    ]}},
  ]});
  let off;
  try {
    const {ctx, rpc, rpcFrame} = h, cost = ctx.gxdeAccountCost;
    assert.ok(cost && ctx.settings.writable); assert.equal(ctx.settings.documentPath, profile.patchPath);
    const descriptor = async () => (await rpc('settings/describe')).namespaces.find(row => row.ns === ns);
    let scope;
    const evidence = {mode, pid: process.pid, node: process.version, executable: process.execPath,
      runtime: {plugin: require('../package.json').version, dsh: require('@deepseek-ai/dsh/package.json').version, loaded},
      bootDefault: {provider, model: fallback}, cases: {}, turns: []};
    if (mode === 'hot') {
      phase = 'seed';
      await ctx.credentials.set(credentialRef(ref), fixture.token);
      const current = await descriptor();
      const saved = await rpcFrame('settings/mutate', {ns, expectedRevision: current.revision,
        ops: [{op: 'set', path: ['providers', provider, 'models', '0', 'maxTokens'], value: 93}]});
      assert.equal(saved.result.ok, true, saved.result.error?.code);
      evidence.nativeSave = {rpcId: saved.rpcId, accepted: true, maxTokens: 93};
      cost.saveAccount({id: provider, name: 'Owned ModelScope account', providerId: 'ModelScope', protocol: 'openai',
        nativeProvider: provider, baseUrl: fixture.origin + '/v1', credentialRef: ref, billing: 'none',
        models: [{id: model, name: 'Saved valid model', contextWindowSize: 49152, maxTokens: 93, inputModalities: ['text'],
          priceDescription: 'Owned local configuration; not vendor billing', pricing: {currency: 'USD', source: 'Owned operator tariff', input: 1, output: 2}}]});
      const {workspace} = await rpc('workspace/create', {request: {path: root.workspace}});
      const {sessionId} = await rpc('session/create', {request: {workspaceId: workspace.workspaceId, agentPreset: 'standard'}});
      scope = {hostId, workspaceId: workspace.workspaceId, sessionId};
      cost.saveRoute(scope, provider, model);
      assert.deepEqual((await cost.applyRoute(scope)).selected, {provider, model});
    } else {
      // No account/config/credential writes or selectModel call in the cold process.
      scope = JSON.parse(serializedScope);
      assert.equal(scope.hostId, hostId);
    }
    evidence.scope = scope;
    const {agent} = await ctx.sessionController.resolveAgent(scope.sessionId);
    assert.deepEqual(agent.model.current(), {provider, model});
    let changes = 0; off = cost.onChange(() => {changes++;});
    async function snapshot() {
      return {account: cost.listAccounts().find(row => row.id === provider), route: cost.getRoute(scope), selected: agent.model.current(),
        nativeConfig: (await descriptor()).value.providers[provider], store: await fileSnapshot(statePath), profile: await fileSnapshot(profile.patchPath)};
    }
    async function turn(label) {
      phase = label;
      const requestId = randomUUID(), marker = 'F071-' + label + '-' + requestId, reply = 'Ack ' + marker;
      const cursor = (await rpc('session/state', {request: {sessionId: scope.sessionId}})).cursor;
      assert.ok((await rpc('session/prompt', {request: {sessionId: scope.sessionId, requestId, mode: 'queue', content: [{type: 'text', text: marker}]}})).accepted);
      assert.equal((await rpc('session/wait', {request: {sessionId: scope.sessionId, timeoutMs: 5500}})).reason, 'idle');
      const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId: scope.sessionId}, maxMessages: 256}});
      assert.equal(page.hasMore, false);
      const allEvents = page.records.filter(row => row.type === 'event').map(row => row.event);
      const events = allEvents.filter(event => event.seq > cursor);
      const user = events.find(event => event.type === 'user/message' && event.data.source?.rpcId === requestId);
      const answer = events.findLast(event => event.type === 'assistant/message'), end = events.findLast(event => event.type === 'turn/end');
      assert.ok(user && answer && end && user.seq < answer.seq && answer.seq < end.seq);
      assert.equal(end.data.reason.kind, 'completed');
      assert.equal(answer.data.message.source.provider, provider);
      assert.equal(answer.data.message.content.filter(part => part.type === 'text').map(part => part.text).join(''), reply);
      // Ordinary later turns inherit the latest durable header until the request envelope changes.
      const header = allEvents.findLast(event => event.type === 'request/header' && event.seq < answer.seq);
      assert.deepEqual(header.data.header.config, {provider, model, maxTokens: 93});
      evidence.turns.push({label, requestId, marker, answerSeq: answer.seq, headerSeq: header.seq, config: header.data.header.config, terminal: end.data.reason.kind});
    }
    if (mode === 'hot') {
      await turn('seed');
      for (const [label, message] of [['empty', 'account-cost: empty model catalog; existing models preserved'],
        ['request-failed', 'account-cost: model discovery HTTP 503']]) {
        phase = label;
        const before = await snapshot(), changesBefore = changes;
        let diagnostic;
        await assert.rejects(() => cost.refreshModels(provider), error => {diagnostic = error.message; return error.message === message;});
        const after = await snapshot();
        assert.deepEqual(after, before); assert.equal(changes, changesBefore);
        evidence.cases[label] = {diagnostic, before, after, changesBefore, changesAfter: changes};
        await turn('after-' + label);
      }
    } else {
      phase = 'cold-restored'; evidence.restored = await snapshot();
      assert.equal(evidence.restored.account.models.length, 1);
      assert.equal(evidence.restored.account.models[0].id, model);
      await turn('cold-before-control');
      phase = 'nonempty';
      const before = await snapshot(), changesBefore = changes;
      const saved = await cost.refreshModels(provider), after = await snapshot();
      assert.deepEqual(saved.models.map(row => row.id), [model, 'catalog-only-model']);
      assert.equal(saved.models[0].name, 'Directory replacement');
      assert.equal(saved.models[0].contextWindowSize, 65536); assert.equal(saved.models[0].maxTokens, 121);
      assert.deepEqual(saved.models[0].pricing, before.account.models[0].pricing);
      assert.equal(saved.models[0].priceDescription, before.account.models[0].priceDescription);
      assert.deepEqual(after.account, saved); assert.deepEqual(after.route, before.route); assert.deepEqual(after.selected, before.selected);
      assert.deepEqual(after.nativeConfig, before.nativeConfig); assert.deepEqual(after.profile, before.profile);
      assert.notEqual(after.store.sha256, before.store.sha256); assert.equal(changes, changesBefore + 1);
      const stored = JSON.parse(await readFile(statePath, 'utf8'));
      assert.deepEqual(stored.accounts.find(row => row.id === provider), saved);
      evidence.cases.nonempty = {before, after, changesBefore, changesAfter: changes,
        boundary: 'Account catalog adoption does not rewrite the independently configured native adapter model list.'};
      await turn('after-nonempty');
    }
    evidence.persisted = await snapshot();
    assert.equal(h.network.blocked, 0); evidence.blockedOperations = h.network.blocked;
    assert.ok(!JSON.stringify(evidence).includes(fixture.token));
    return evidence;
  } finally {off?.(); await h.close();}
}
try {console.log('GXDE_F071 ' + JSON.stringify(await run()));}
catch (error) {
  const line = String(error?.stack).match(/modelscope-empty-catalog-host\.mjs:(\d+)/)?.[1] ?? 'host';
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '-' + line + '-' + String(error?.code ?? 'error').replace(/[^\w-]/g, '').slice(0, 20) + '\n');
  process.exitCode = 1;
}
