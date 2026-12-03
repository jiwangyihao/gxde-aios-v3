// Exercises the distribution launcher, not a separately assembled browser host.
// Host authentication and tool admission remain entirely native: no ask gate, approval answerer,
// replacement resolver, fake provider, or browser implementation is installed by this test.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { access, mkdir, readlink, stat, writeFile } from 'node:fs/promises';
import { constants } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { startHost } from '../scripts/start-host.mjs';
import { BROWSER_PACKAGE, BROWSER_ENTRY, TOOL_PREFIX, NAVIGATE, PROVIDER, MODEL, TOKEN_REF,
  bounded, browserFixture, textOf } from './distribution-browser-fixture.mjs';

const mode = process.argv[2];
assert.ok(['default-disabled', 'missing-disabled', 'missing-enabled', 'enabled'].includes(mode));
const home = process.cwd(), root = dirname(dirname(fileURLToPath(import.meta.url)));
const require = createRequire(import.meta.url);
let stage = 'isolation';

function browserRows(inventory) {
  return inventory.entries.filter(row => row.moduleName === BROWSER_PACKAGE || row.moduleName.includes('/' + BROWSER_PACKAGE + '/'));
}

async function isolation() {
  assert.equal(process.version, 'v24.12.0', 'Run through the pinned Node test launcher');
  assert.equal(process.pid, 1, 'The test requires its own PID namespace');
  for (const namespace of ['net', 'pid', 'mnt']) {
    assert.notEqual(await readlink('/proc/self/ns/' + namespace), process.env['GXDE_OUTER_' + namespace.toUpperCase()]);
  }
  assert.equal(resolve(process.env.HOME), home);
  assert.equal(process.env.M9_TEST_HOME, home);
  assert.equal(process.env.DSH_HOME, join(home, 'dsh'));
  assert.equal(process.env.DSH_AGENTS_HOME, join(home, 'agents'));
  for (const [key, leaf] of Object.entries({XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data',
    XDG_STATE_HOME: 'state', XDG_RUNTIME_DIR: 'runtime'})) assert.equal(process.env[key], join(home, leaf));
  assert.equal(process.env.TMPDIR, '/tmp');
  const [temporary, backing] = await Promise.all([stat('/tmp'), stat(join(home, 'tmp'))]);
  assert.equal(temporary.dev, backing.dev);
  assert.equal(temporary.ino, backing.ino, 'Short Chromium temp path must bind the private lane directory');
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'SSH_AUTH_SOCK', 'NODE_PATH', 'NODE_OPTIONS']) {
    assert.equal(process.env[key], undefined, key + ' must not be inherited');
  }
  assert.equal(process.env.DBUS_SESSION_BUS_ADDRESS, 'unix:abstract=gxde-distribution-browser-private');
  assert.equal(process.env.DBUS_SYSTEM_BUS_ADDRESS, 'unix:abstract=gxde-distribution-browser-no-system-bus');
  process.umask(0o077);
}

async function assertBackendAbsent() {
  // Both the physical package entry and Node's ordinary import must be absent in this disposable layout.
  await assert.rejects(access(join(root, 'node_modules', BROWSER_PACKAGE)), {code: 'ENOENT'});
  await assert.rejects(import(BROWSER_PACKAGE), error => error.code === 'ERR_MODULE_NOT_FOUND'
    && error.message.includes(BROWSER_PACKAGE));
}

async function apiClient(ctx) {
  const origin = new URL(ctx.webApp.getAdvertisedUrl()).origin;
  assert.equal(new URL(origin).hostname, '127.0.0.1');
  const login = await fetch(ctx.connection.authenticatedUrl(origin), {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  assert.equal(login.status, 303);
  const cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
  assert.ok(cookie, 'The real launch-token exchange did not mint a Host cookie');
  await login.body?.cancel();
  async function request(method, args, authenticated = true) {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, origin), {method: 'POST', redirect: 'error',
      signal: AbortSignal.timeout(10000), headers: {'content-type': 'application/json', origin,
        ...(authenticated ? {cookie} : {})},
      body: JSON.stringify({type: 'client-request', method, rpcId, payload: {args}})});
    return {response, rpcId};
  }
  async function rpc(method, args = {}) {
    const {response, rpcId} = await request(method, args);
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response');
    assert.equal(frame.rpcId, rpcId);
    assert.equal(frame.result.ok, true, 'Native API rejected ' + method + ': ' + JSON.stringify(frame.result.error));
    return frame.result.value;
  }
  return {request, rpc};
}

async function verify() {
  await isolation();
  if (mode.startsWith('missing-')) await assertBackendAbsent();
  else await access(fileURLToPath(import.meta.resolve(BROWSER_PACKAGE + '/package.json')));
  if (mode === 'missing-enabled') {
    stage = 'missing-package';
    let failure;
    await assert.rejects(startHost({browserUse: true, args: ['--no-open', '--host', '127.0.0.1', '--port', '0']}), error => {
      failure = error;
      return error.code === 'ERR_MODULE_NOT_FOUND' && error.message.includes(BROWSER_PACKAGE);
    });
    return {mode, packagePresent: false, ready: false, state: 'missing-package',
      failure: {code: failure.code, message: failure.message}};
  }

  const enabled = mode === 'enabled';
  if (enabled) {
    assert.ok(process.env.M9_BROWSER_EXECUTABLE, 'Supply a disposable Chrome for Testing binary with M9_BROWSER_EXECUTABLE');
    await access(process.env.M9_BROWSER_EXECUTABLE, constants.X_OK);
  }
  const fixture = await browserFixture();
  let host;
  const releases = [];
  try {
    const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
      'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
      'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
    const patch = join(home, 'browser-test.patch.json');
    await writeFile(patch, JSON.stringify([...disabled.map(id => ({id, disabled: true})),
      {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
      {id: 'session-controller', config: {nativeOpen: false}}, ...fixture.patches,
      ...(enabled ? [{id: BROWSER_ENTRY, config: {mode: 'launch', headless: true,
        executablePath: process.env.M9_BROWSER_EXECUTABLE, toolCallTimeoutMs: 10000}}] : [])]), {flag: 'wx', mode: 0o600});
    stage = 'start-host';
    host = await startHost({...(mode === 'default-disabled' ? {} : {browserUse: enabled}),
      args: ['--no-open', '--host', '127.0.0.1', '--port', '0'], patchFiles: [patch]});
    const {ctx} = host;
    assert.ok(ctx.get('gxdePortal') && ctx.get('gxdeTodo') && ctx.get('gxdeWorkspace'), 'The real distribution must remain usable');
    const registry = ctx.get('browserUse');
    const inventory = await ctx.get('pluginInventory').list();
    const rows = browserRows(inventory);
    if (enabled) {
      assert.equal(registry?.providerName, 'playwright-mcp');
      assert.equal(rows.length, 1);
      assert.equal(rows[0].enabled, true);
      assert.equal(rows[0].fiberPhase, 'active');
    } else {
      assert.equal(registry, undefined, 'Disabled is not a ready registry');
      assert.deepEqual(rows, [], 'The disabled distribution must not mount the backend');
    }
    assert.equal(ctx.tools.schemas().some(tool => tool.name.startsWith(TOOL_PREFIX)), false,
      'Browser tools must not leak into the global tool scope');
    await ctx.credentials.set(credentialRef(TOKEN_REF), fixture.secret);
    const {request, rpc} = await apiClient(ctx);
    const directory = join(home, 'workspace');
    await mkdir(directory, {mode: 0o700});
    stage = 'create-native-session';
    const {workspace: {workspaceId}} = await rpc('workspace/create', {request: {path: directory}});
    const {sessionId} = await rpc('session/create', {request: {workspaceId, agentPreset: 'standard'}});
    const {selected} = await rpc('session/selectModel', {request: {sessionId, provider: PROVIDER, model: MODEL}});
    assert.deepEqual(selected, {provider: PROVIDER, model: MODEL});
    const {agent} = await ctx.sessionController.resolveAgent(sessionId);
    const tools = ctx.tools.schemas(agent).filter(tool => tool.name.startsWith(TOOL_PREFIX));
    if (enabled) {
      assert.ok(tools.some(tool => tool.name === NAVIGATE), 'Real MCP discovery did not register navigation');
      assert.ok(tools.some(tool => tool.name === TOOL_PREFIX + 'browser_snapshot'), 'Real MCP discovery did not register snapshots');
      assert.equal(typeof ctx.tools.get(NAVIGATE, agent).execute, 'function');
    } else assert.deepEqual(tools, []);

    const plan = fixture.plan(enabled), results = new Map();
    const callIds = new Set(plan.calls.map(call => call.id));
    let executionAttempts = 0, approvalRequests = 0;
    const pending = () => ctx.typertGateway.getPendingRemoteEvents().filter(event => event.agentId === sessionId && event.event === 'approval/request');
    const ours = execution => execution.agent === agent && callIds.has(execution.callId);
    // This native pipeline event includes unknown-tool rejection, not just browser execution.
    // Observers delegate unchanged and never supply an approval decision.
    releases.push(ctx.on('tools/execute', (execution, next) => {
      if (ours(execution)) executionAttempts++;
      return next();
    }, {prepend: true}));
    releases.push(ctx.on('tools/result', (execution, result) => { if (ours(execution)) results.set(execution.callId, result); }));
    releases.push(ctx.on('approval/request', (request, next) => {
      if (request.agent === agent && callIds.has(request.callId)) approvalRequests++;
      return next();
    }, {prepend: true}));
    const prompt = {request: {sessionId, requestId: plan.requestId, mode: 'queue', content: [{type: 'text', text: plan.prompt}]}};
    const before = await rpc('session/state', {request: {sessionId}});
    stage = 'unauthenticated-refusal';
    const {response: refused} = await request('session/prompt', prompt, false);
    assert.equal(refused.status, 401, 'The native Host must reject a cookie-less API request even from loopback');
    await refused.body?.cancel();
    const after = await rpc('session/state', {request: {sessionId}});
    assert.equal(after.cursor, before.cursor, 'An unauthenticated prompt changed the Session log');
    assert.equal(after.running, false);
    assert.equal(fixture.modelRequests, 0);
    assert.equal(fixture.pageRequests, 0);
    assert.equal(executionAttempts, 0);
    assert.equal(results.size, 0);
    assert.equal(approvalRequests, 0);
    assert.deepEqual(pending(), []);
    const unauthenticated = {status: refused.status, modelRequests: fixture.modelRequests,
      pageRequests: fixture.pageRequests, toolExecutionAttempts: executionAttempts, sessionChanged: after.cursor !== before.cursor};

    stage = 'authenticated-local-turn';
    assert.equal((await rpc('session/prompt', prompt)).accepted, true);
    await bounded(plan.completed.promise, 'The real browser tool result reaching the model', 16000);
    assert.equal((await rpc('session/wait', {request: {sessionId, timeoutMs: 5000}})).reason, 'idle');
    fixture.assertHealthy();
    const page = await rpc('session/events', {request: {address: {kind: 'session', sessionId}, maxMessages: 128}});
    assert.equal(page.hasMore, false);
    const events = page.records.filter(row => row.type === 'event').map(row => row.event).filter(event => event.seq > before.cursor);
    const calls = events.filter(event => event.type === 'tool/call' && callIds.has(event.data.callId));
    const recorded = events.filter(event => event.type === 'tool/result' && callIds.has(event.data.message.toolCallId));
    assert.equal(calls.length, plan.calls.length);
    assert.equal(recorded.length, plan.calls.length);
    assert.equal(results.size, plan.calls.length);
    for (const expected of plan.calls) {
      const call = calls.find(event => event.data.callId === expected.id);
      const entry = recorded.find(event => event.data.message.toolCallId === expected.id);
      const result = results.get(expected.id);
      assert.equal(call.data.name, expected.name);
      assert.deepEqual(JSON.parse(call.data.arguments), expected.args);
      assert.deepEqual(entry.sourceEventSeqs, [call.seq]);
      assert.deepEqual(entry.data.message.content, result.content);
      assert.equal(entry.data.message.isError === true, result.isError);
      assert.equal(plan.readbacks[expected.id], textOf(result.content));
    }
    assert.equal(events.findLast(event => event.type === 'turn/end')?.data.reason.kind, 'completed');
    assert.deepEqual(pending(), []);
    const asked = events.filter(event => event.type === 'approval/asked' && callIds.has(event.data.callId));
    const decisions = events.filter(event => event.type === 'approval/decided' && asked.some(ask => ask.data.id === event.data.id));
    assert.equal(approvalRequests, asked.length);
    assert.equal(decisions.length, asked.length);
    assert.equal(asked.length, 0, 'The pinned official browser chain has no per-call ask gate; this is not an approval grant');
    const lastCall = plan.calls.at(-1), readback = plan.readbacks[lastCall.id];
    let operation;
    if (!enabled) {
      assert.equal(results.get(lastCall.id).isError, true);
      assert.match(readback, /unknown tool "mcp__playwright-mcp__browser_navigate"/i);
      assert.equal(executionAttempts, 1);
      assert.equal(fixture.pageRequests, 0);
      operation = {status: 'unavailable', diagnostic: readback};
    } else {
      for (const call of plan.calls) assert.equal(results.get(call.id).isError, false, plan.readbacks[call.id]);
      assert.equal(executionAttempts, 2);
      assert.equal(fixture.pageRequests, 1);
      assert.ok(readback.includes(fixture.marker), 'The official snapshot did not return the owned page content:\n' + readback);
      operation = {status: 'local-page', marker: fixture.marker, returnedText: readback,
        navigationText: plan.readbacks[plan.calls[0].id]};
    }
    return {mode, ready: enabled && operation.status === 'local-page', state: enabled ? 'registered' : 'not-mounted',
      packagePresent: !mode.startsWith('missing-'), provider: registry?.providerName ?? null, toolNames: tools.map(tool => tool.name),
      versions: enabled ? {backend: require(BROWSER_PACKAGE + '/package.json').version,
        mcp: require('@playwright/mcp/package.json').version} : undefined,
      unauthenticated, authenticated: {hostAuthenticated: true, perCallApproval: 'not-requested',
        approvalRequests, approvalOutcomes: decisions.map(event => event.data.outcome), pendingApprovals: pending().length,
        toolExecutionAttempts: executionAttempts, pageRequests: fixture.pageRequests, replayedToModel: true, operation}};
  } finally {
    for (const release of releases.reverse()) await release();
    try { await host?.shutdown.shutdown(0); } finally { await fixture.close(); }
  }
}

try {
  const result = await verify();
  console.log('GXDE_DISTRIBUTION_BROWSER ' + JSON.stringify(result));
} catch (error) {
  console.error('GXDE_DISTRIBUTION_BROWSER_FAILED ' + stage);
  console.error(error);
  process.exitCode = 1;
}
