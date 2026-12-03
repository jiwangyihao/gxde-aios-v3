// Real AccountCost selection and native Host consumption. Only the two owned HTTP receivers are fixtures.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdir, readFile, stat, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const [mode, fixturePath, serializedScopes] = process.argv.slice(2);
const ids = {old: 'owned-qwencloud-standard', token: 'owned-qwencloud-token-plan'};
const model = 'qwen-plus', hostId = 'owned-f074', ns = 'llm-pi-ai', cases = ['available', 'refused'];
const require = createRequire(import.meta.url), hash = bytes => createHash('sha256').update(bytes).digest('hex');
let phase = 'home';
async function fileSnapshot(path) {
  const [bytes, info] = await Promise.all([readFile(path), stat(path, {bigint: true})]);
  return {sha256: hash(bytes), identity: [info.dev, info.ino, info.size, info.mtimeNs, info.ctimeNs].map(String)};
}
async function run() {
  assert.ok(mode === 'hot' || mode === 'cold');
  const root = await contextHome(mode === 'hot' ? 'restartable' : 'reopen');
  assert.equal(process.env.M9_TEST_HOME, root.home);
  for (const name of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY']) assert.equal(process.env[name], undefined);
  if (mode === 'hot') await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
  const fixture = JSON.parse(await readFile(fixturePath, 'utf8'));
  // Mint references for this private hot profile; cold startup only resolves persisted references.
  const refs = mode === 'hot'
    ? Object.fromEntries(Object.keys(ids).map(key => [key, 'GXDE_F074_' + randomUUID().replaceAll('-', '_')]))
    : null;
  const profile = prepareProfile('web'), statePath = join(root.home, 'accounts.json');
  for (const key of ['old', 'token']) {
    const url = new URL(fixture[key].origin);
    assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.1'); assert.ok(url.port);
    assert.ok(!url.username && !url.password && !url.search && !url.hash);
  }
  assert.notEqual(fixture.old.origin, fixture.token.origin);
  if (mode === 'hot') {
    const providers = Object.fromEntries(['old', 'token'].map(key => [ids[key], {api: 'openai-completions',
      baseURL: fixture[key].origin + fixture[key].path, apiKeyEnv: refs[key], timeoutMs: 6000,
      compat: {supportsFinishReason: true}, retryPolicy: {mode: 'normal', maxRetries: 0},
      models: [{id: model, name: 'Owned shared QwenCloud model', input: ['text'], contextWindow: 49152, maxTokens: 31}]}]));
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, {id: ns, config: {providers}},
      {insert: [{id: 'gxde-plugin-account-cost', name: import.meta.resolve('gxde-plugin-account-cost'), config: {hostId, statePath}}]},
    ]), {mode: 0o600});
  }
  const loaded = {};
  for (const [name, path] of Object.entries({accountCost: fileURLToPath(import.meta.resolve('gxde-plugin-account-cost')),
    store: fileURLToPath(new URL('../dist/store.js', import.meta.url)), workspace: fileURLToPath(import.meta.resolve('gxde-plugin-workspace')),
    nativeAdapter: require.resolve('@deepseek-ai/dsh-llm-pi-ai'), sessionController: require.resolve('@deepseek-ai/dsh-api-session-controller')})) {
    loaded[name] = {path, sha256: hash(await readFile(path))};
  }
  phase = 'boot';
  const h = await startContextHost({...root, allowedOrigins: [fixture.old.origin, fixture.token.origin], patches: [
    // This deliberately remains the old route even during cold hydration of the saved Token selections.
    {id: 'agent-default-model', config: {provider: ids.old, model}},
    {id: 'preset-standard', config: {id: 'standard', name: 'Owned F074', plugins: [
      {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {prefix: 'Reply briefly.', complete: true, includeRuntimeContext: false}},
    ]}},
  ]});
  try {
    const {ctx, rpc, rpcFrame} = h, cost = ctx.gxdeAccountCost;
    assert.ok(cost && ctx.settings.writable); assert.equal(ctx.settings.documentPath, profile.patchPath);
    const describe = async () => (await rpc('settings/describe')).namespaces.find(row => row.ns === ns);
    const evidence = {mode, pid: process.pid, node: process.version, executable: process.execPath,
      runtime: {plugin: require('../package.json').version, dsh: require('@deepseek-ai/dsh/package.json').version, loaded},
      bootDefault: {provider: ids.old, model}, switches: [], turns: []};
    let scopes = {};
    if (mode === 'hot') {
      phase = 'seed';
      for (const key of ['old', 'token']) await ctx.credentials.set(credentialRef(refs[key]), fixture[key].marker);
      const descriptor = await describe();
      const saved = await rpcFrame('settings/mutate', {ns, expectedRevision: descriptor.revision, ops: ['old', 'token'].map(key =>
        ({op: 'set', path: ['providers', ids[key], 'models', '0', 'maxTokens'], value: 61}))});
      assert.equal(saved.result.ok, true, saved.result.error?.code);
      evidence.nativeSave = {rpcId: saved.rpcId, accepted: true, maxTokens: 61};
      for (const key of ['old', 'token']) cost.saveAccount({id: ids[key], name: key === 'old' ? 'QwenCloud Standard owned route' : 'QwenCloud Token Plan owned route',
        providerId: 'QwenCloud', protocol: 'openai', nativeProvider: ids[key], baseUrl: fixture[key].origin + fixture[key].path,
        credentialRef: refs[key], billing: 'none', models: [{id: model, contextWindowSize: 49152, maxTokens: 61, inputModalities: ['text']}]});
      const {workspace} = await rpc('workspace/create', {request: {path: root.workspace}});
      for (const name of cases) {
        const {sessionId} = await rpc('session/create', {request: {workspaceId: workspace.workspaceId, agentPreset: 'standard'}});
        scopes[name] = {hostId, workspaceId: workspace.workspaceId, sessionId};
        cost.saveRoute(scopes[name], ids.old, model);
        assert.deepEqual((await cost.applyRoute(scopes[name])).selected, {provider: ids.old, model});
      }
    } else {
      // No credential/account/profile mutation and no saveRoute/applyRoute/selectModel call in this branch.
      scopes = JSON.parse(serializedScopes);
      assert.deepEqual(Object.keys(scopes).sort(), cases);
      for (const scope of Object.values(scopes)) assert.equal(scope.hostId, hostId);
    }
    evidence.scopes = scopes;
    const agents = {};
    for (const name of cases) agents[name] = (await ctx.sessionController.resolveAgent(scopes[name].sessionId)).agent;
    const state = name => ({route: cost.getRoute(scopes[name]), selected: agents[name].model.current()});
    async function snapshot() {
      const descriptor = await describe();
      return {accounts: cost.listAccounts(), scopes, routes: Object.fromEntries(cases.map(name => [name, state(name)])),
        nativeConfig: Object.fromEntries(['old', 'token'].map(key => [key, descriptor.value.providers[ids[key]]])),
        store: await fileSnapshot(statePath), profile: await fileSnapshot(profile.patchPath)};
    }
    const catalog = await rpc('session/modelCatalog');
    evidence.nativeCatalog = ['old', 'token'].map(key => {
      const group = catalog.groups.find(row => row.id === ids[key]); assert.ok(group?.models.some(row => row.id === model));
      return {provider: ids[key], models: group.models.map(row => row.id)};
    });
    async function turn(name, receiver, label, expectedStatus = 200) {
      phase = label;
      const scope = scopes[name], provider = ids[receiver], before = state(name);
      assert.deepEqual(before.selected, {provider, model}); assert.equal(before.route.accountId, provider);
      const {cursor} = await rpc('session/state', {request: {sessionId: scope.sessionId}});
      const requestId = randomUUID(), marker = 'F074|' + label + '|' + requestId;
      assert.ok((await rpc('session/prompt', {request: {sessionId: scope.sessionId, requestId, mode: 'queue', content: [{type: 'text', text: marker}]}})).accepted);
      assert.equal((await rpc('session/wait', {request: {sessionId: scope.sessionId, timeoutMs: 5500}})).reason, 'idle');
      const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId: scope.sessionId}, maxMessages: 256}});
      assert.equal(page.hasMore, false);
      const log = page.records.filter(row => row.type === 'event').map(row => row.event), events = log.filter(event => event.seq > cursor);
      const users = events.filter(event => event.type === 'user/message' && event.data.source?.rpcId === requestId);
      const attempts = events.filter(event => event.type === 'assistant/message' || event.type === 'assistant/attempt');
      const ends = events.filter(event => event.type === 'turn/end');
      assert.equal(users.length, 1); assert.equal(attempts.length, 1); assert.equal(ends.length, 1);
      const [user] = users, [attempt] = attempts, [end] = ends;
      const selection = log.findLast(event => event.type === 'model/selection' && event.seq <= cursor);
      assert.ok(selection); assert.equal(selection.data.provider, provider); assert.equal(selection.data.model, model);
      const header = log.findLast(event => event.type === 'request/header' && event.seq < attempt.seq);
      assert.ok(header && user.seq < attempt.seq && header.seq < attempt.seq && attempt.seq < end.seq);
      assert.deepEqual(header.data.header.config, {provider, model, maxTokens: 61});
      if (expectedStatus === 200) {
        assert.equal(end.data.reason.kind, 'completed'); assert.equal(attempt.type, 'assistant/message');
        assert.equal(attempt.data.message.source.provider, provider); assert.equal(attempt.data.message.source.model, model);
        assert.equal(attempt.data.message.content.filter(part => part.type === 'text').map(part => part.text).join(''), 'F074 ' + receiver + ' ack ' + marker);
      } else {
        assert.equal(end.data.reason.kind, 'error'); assert.equal(end.data.reason.error?.code, 'AUTH');
        assert.ok(attempt.type === 'assistant/attempt' || attempt.data.interrupted === true);
        if (end.data.reason.error.status !== undefined) assert.equal(end.data.reason.error.status, 401);
      }
      assert.deepEqual(state(name), before, 'Neither success nor refusal may silently change the saved or native route');
      const record = cost.listRequests(scope).at(-1);
      assert.equal(record.id, 'native:' + attempt.seq); assert.equal(record.accountId, provider); assert.equal(record.native.provider, provider);
      evidence.turns.push({case: name, label, requestId, sessionId: scope.sessionId, marker, expectedStatus, before, after: state(name),
        headerSeq: header.seq, config: header.data.header.config, selectionSeq: selection.seq, attemptSeq: attempt.seq,
        attemptType: attempt.type, terminal: end.data.reason, record: {id: record.id, accountId: record.accountId, provider: record.native.provider}});
    }
    if (mode === 'hot') {
      // Complete both healthy old-route controls before either switch, so the global cutover has no later old traffic.
      for (const name of cases) await turn(name, 'old', 'baseline-' + name);
      for (const name of cases) {
        phase = 'select-token-' + name;
        const before = state(name), saved = cost.saveRoute(scopes[name], ids.token, model);
        const selected = (await cost.applyRoute(scopes[name])).selected;
        assert.deepEqual(selected, {provider: ids.token, model});
        evidence.switches.push({case: name, before, saved, nativeResult: selected, after: state(name)});
        await turn(name, 'token', 'switch-' + name, name === 'refused' ? 401 : 200);
      }
    } else {
      phase = 'cold-restored'; evidence.restored = await snapshot();
      for (const name of cases) {
        assert.deepEqual(state(name).selected, {provider: ids.token, model}); assert.equal(state(name).route.accountId, ids.token);
        await turn(name, 'token', 'cold-' + name, name === 'refused' ? 401 : 200);
      }
    }
    evidence.persisted = await snapshot();
    assert.equal(h.network.blocked, 0); evidence.blockedOperations = h.network.blocked;
    return evidence;
  } finally {await h.close();}
}
try {console.log('GXDE_F074 ' + JSON.stringify(await run()));}
catch (error) {
  const line = String(error?.stack).match(/token-plan-no-fallback-host\.mjs:(\d+)/)?.[1] ?? 'host';
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '-' + line + '-' + String(error?.code ?? 'error').replace(/[^\w-]/g, '').slice(0, 20) + '\n');
  process.stderr.write(String(error?.stack ?? error).replace(/([?&]token=)[^\s&]+/gi, '$1[redacted]') + '\n');
  process.exitCode = 1;
}
