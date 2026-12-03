// Test-only Cordis probe for the installed launcher. No provider, policy, approval
// answerer, model route, Session message, or browser implementation is installed here.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { appendFileSync, chmodSync, createReadStream, existsSync, lstatSync, readFileSync,
  readlinkSync, realpathSync, rmSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { isAbsolute, join, relative, resolve, sep } from 'node:path';
import { createInterface } from 'node:readline';
import { installMcpWireCapture } from './official-mcp-wire.mjs';

export const name = 'gxde-installed-official-mcp-probe';
export const inject = ['connection', 'webApp', 'webServer', 'sessions', 'sessionController',
  'tools', 'agents', 'workspaceRegistry', 'pluginInventory', 'gxdePortal', 'gxdeTodo'];

const PREFIX = 'mcp__playwright-mcp__';
const ALLOWED = new Set(['browser_navigate', 'browser_snapshot', 'browser_click', 'browser_take_screenshot']
  .map(value => PREFIX + value));
const MAX_COMMAND = 64 * 1024;
// A response contains both the actual event result and the native batch. Each may
// contain the same original image; neither is replaced by a manufactured summary.
const MAX_RESPONSE = 40 * 1024 * 1024;
const CALL_TIMEOUT_MS = 45000;

function fail(code, message) {
  throw Object.assign(new Error(message), {code});
}

function errorValue(error) {
  return {name: String(error?.name ?? 'Error').slice(0, 128),
    code: String(error?.code ?? 'PROBE_ERROR').slice(0, 128),
    message: String(error?.message ?? error).slice(0, 2048)};
}

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function ownedDirectory(path, label) {
  assert.ok(typeof path === 'string' && isAbsolute(path), label + ' must be absolute');
  const actual = realpathSync(path), info = statSync(actual);
  assert.ok(info.isDirectory(), label + ' must be a directory');
  assert.equal(info.uid, process.getuid(), label + ' must be owned by the test user');
  assert.equal(info.mode & 0o077, 0, label + ' must be private');
  return actual;
}

function privateFile(path) {
  const info = lstatSync(path);
  assert.ok(info.isFile(), 'Probe input/journal must be a regular file, not a symlink');
  assert.equal(info.uid, process.getuid());
  assert.equal(info.mode & 0o077, 0);
  return info;
}

function insideFile(root, path) {
  const actual = realpathSync(path), suffix = relative(root, actual);
  assert.ok(suffix && suffix !== '..' && !suffix.startsWith('..' + sep) && !isAbsolute(suffix),
    'Installed dependency or executable escapes the managed runtime');
  assert.ok(statSync(actual).isFile());
  return actual;
}

export async function apply(ctx) {
  const root = ownedDirectory(process.env.GXDE_INSTALLED_WITNESS_ROOT, 'Probe root');
  const runtime = realpathSync(process.env.GXDE_INSTALLED_RUNTIME);
  const home = ownedDirectory(process.env.HOME, 'HOME');
  assert.equal(process.env.HOME, process.env.M9_TEST_HOME);
  assert.equal(process.env.USERPROFILE, process.env.HOME);
  assert.equal(process.umask() & 0o077, 0o077, 'The installed host must inherit a private umask');
  for (const [key, leaf] of Object.entries({DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents',
    XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data', XDG_STATE_HOME: 'state'})) {
    assert.equal(ownedDirectory(process.env[key], key), join(home, leaf));
  }
  const socketRoot = ownedDirectory(process.env.XDG_RUNTIME_DIR, 'XDG_RUNTIME_DIR');
  // The existing installed Qt helper uses /tmp/r, not HOME/runtime.
  assert.equal(socketRoot, realpathSync('/tmp/r'));
  assert.equal(process.env.TMPDIR, '/tmp');
  for (const key of ['NODE_PATH', 'NODE_OPTIONS', 'GXDE_DSH_NODE', 'GXDE_DSH_CLI', 'GXDE_DSH_LAUNCH_URL']) {
    assert.equal(process.env[key], undefined, key + ' must not override the installed launcher');
  }
  const namespaces = {};
  for (const kind of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_INSTALLED_OUTER_' + kind.toUpperCase()];
    assert.ok(outer, 'Missing outer namespace witness: ' + kind);
    const inner = readlinkSync('/proc/self/ns/' + kind);
    assert.notEqual(inner, outer, 'Host must run in a private ' + kind + ' namespace');
    namespaces[kind] = {inner, outer};
  }
  const interfaces = readFileSync('/proc/net/dev', 'utf8').split('\n').slice(2)
    .filter(line => line.includes(':')).map(line => line.slice(0, line.indexOf(':')).trim());
  assert.deepEqual(interfaces, ['lo'], 'Only the owned loopback interface may be present');
  const manifest = JSON.parse(readFileSync(insideFile(runtime, join(runtime, 'gxde-host-runtime.json')), 'utf8'));
  assert.equal(manifest.schemaVersion, 1);
  assert.equal(manifest.platform, process.platform);
  assert.equal(manifest.arch, process.arch);
  assert.equal(process.version, 'v24.12.0');
  assert.equal(process.versions.node, manifest.versions.node);
  assert.equal(realpathSync(process.execPath), insideFile(runtime, resolve(runtime, manifest.node)));
  assert.equal(realpathSync(process.argv[1]), insideFile(runtime, resolve(runtime, manifest.entry)));
  const requireInstalled = createRequire(join(runtime, 'package.json'));
  const packages = {};
  for (const specifier of ['@deepseek-ai/dsh-tools', '@deepseek-ai/dsh-tool-executor-native',
    '@deepseek-ai/dsh-browser-use', '@deepseek-ai/dsh-experimental-browser-use-runtime',
    '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp', '@deepseek-ai/dsh-mcp-client',
    '@playwright/mcp', 'playwright', 'playwright-core']) {
    const packagePath = insideFile(runtime, requireInstalled.resolve(specifier + '/package.json'));
    const entry = insideFile(runtime, requireInstalled.resolve(specifier));
    const metadata = JSON.parse(readFileSync(packagePath, 'utf8'));
    assert.equal(metadata.name, specifier);
    const expected = specifier.startsWith('@deepseek-ai/') ? '0.2.2-rc.1'
      : specifier === '@playwright/mcp' ? '0.0.80' : '1.63.0-alpha-2026-08-31';
    assert.equal(metadata.version, expected, 'Installed dependency differs from the frozen acceptance version');
    packages[specifier] = {version: metadata.version, entry, packagePath};
  }
  const configPath = join(root, 'probe-config.json');
  assert.ok(privateFile(configPath).size <= MAX_COMMAND, 'Probe config is too large');
  const config = JSON.parse(readFileSync(configPath, 'utf8'));
  assert.ok(object(config) && Object.keys(config).length === 2);
  const project = ownedDirectory(config.project, 'Owned workspace');
  assert.equal(config.project, project, 'Use the canonical owned workspace path');
  const page = new URL(config.pageOrigin);
  assert.equal(page.protocol, 'http:');
  assert.equal(page.hostname, '127.0.0.1');
  assert.ok(page.port && !page.username && !page.password && !page.search && !page.hash);
  assert.equal(page.pathname, '/');
  assert.equal(config.pageOrigin, page.origin, 'pageOrigin must contain only the owned origin');
  const browserFlag = process.argv.includes('--browser-use');
  if (browserFlag) insideFile(runtime, resolve(runtime, manifest.browserExecutable));

  const journal = join(root, 'host-events.jsonl');
  let generation = 1;
  if (existsSync(journal)) {
    privateFile(journal);
    const lines = createInterface({input: createReadStream(journal), crlfDelay: Infinity});
    // Both this probe and installed-host-observer write kind first. Do not parse
    // or retain prior screenshot payloads merely to count lifecycle generations.
    for await (const line of lines) if (line.startsWith('{"kind":"mounted",')) generation++;
  }
  const counters = {modelCalls: 0, toolAttempts: 0, toolResults: 0, approvalRequests: 0,
    approvalAsked: 0, approvalDecided: 0, toolChanges: 0};
  const observerErrors = [];
  const mark = (kind, data = {}) => {
    try {
      const line = JSON.stringify({kind, pid: process.pid, generation, at: Date.now(), ...data}) + '\n';
      if (Buffer.byteLength(line) > MAX_RESPONSE) fail('PROBE_RECORD_TOO_LARGE', 'Native record exceeds the private journal bound');
      appendFileSync(journal, line, {mode: 0o600});
    } catch (error) {
      if (observerErrors.length < 8) observerErrors.push(errorValue(error));
    }
  };
  mark('mounted', {parentPid: process.ppid, node: process.execPath, entry: process.argv[1],
    nodeVersion: process.version, browserFlag, runtime, home, project, namespaces, packages});
  assert.equal(observerErrors.length, 0, 'Cannot write the private lifecycle journal');
  const wire = installMcpWireCapture({runtime, output: root, generation});
  process.once('exit', code => mark('process-exit', {code, counters, observerErrors}));
  let prepared;
  let active;
  let stopping = false;
  const pendingCalls = new Map();

  const provider = () => ctx.get('browserUse')?.providerName ?? null;
  const globalBrowserTools = () => ctx.tools.schemas().filter(tool => tool.name.startsWith(PREFIX)).map(tool => tool.name);
  const registration = agent => {
    const tools = ctx.tools.schemas(agent).filter(tool => tool.name.startsWith(PREFIX));
    const definitions = tools.map(tool => {
      const definition = ctx.tools.get(tool.name, agent);
      return {name: tool.name, outputSchema: definition.output.schema,
        timeoutMs: definition.timeoutMs ?? null, hasExecute: typeof definition.execute === 'function'};
    });
    return {provider: provider(), agentId: agent.id, sessionId: agent.session.id,
      cwd: agent.session.header.cwd, tools, definitions, globalBrowserTools: globalBrowserTools()};
  };
  ctx.on('llm/stream', (request, next) => {
    counters.modelCalls++;
    mark('model-call', {sessionId: request.sessionId});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/execute', (execution, next) => {
    counters.toolAttempts++;
    mark('tool-attempt', {sessionId: execution.agent?.session.id, callId: execution.callId, name: execution.name});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/result', (execution, result) => {
    counters.toolResults++;
    const pending = pendingCalls.get(execution.callId);
    if (pending && pending.agent === execution.agent && pending.name === execution.name) {
      pending.result = result;
      pending.events++;
      mark('tool-result', {sessionId: execution.agent.session.id, callId: execution.callId,
        name: execution.name, result});
    } else mark('tool-result', {sessionId: execution.agent?.session.id, callId: execution.callId,
      name: execution.name, isError: result.isError, probeCall: false});
  }, {global: true});
  ctx.on('approval/request', (request, next) => {
    counters.approvalRequests++;
    mark('approval-request', {sessionId: request.agent?.session.id, callId: request.callId});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/change', () => { counters.toolChanges++; }, {global: true});
  ctx.on('agent/created', ({agent}) => {
    if (agent.session.header.cwd === project) mark('agent-registered', registration(agent));
  }, {global: true});
  ctx.on('session/event', (session, event) => {
    if (event.type === 'approval/asked') counters.approvalAsked++;
    if (event.type === 'approval/decided') counters.approvalDecided++;
    if (event.type === 'approval/asked' || event.type === 'approval/decided') {
      mark(event.type, {sessionId: session.id, seq: event.seq, id: event.data.id, outcome: event.data.outcome});
    }
  }, {global: true});

  function state() {
    const origin = new URL(ctx.webApp.getAdvertisedUrl());
    assert.equal(origin.protocol, 'http:');
    assert.equal(origin.hostname, '127.0.0.1');
    assert.ok(origin.port);
    const nativeBundles = ctx.get('profileContext').startedBundles;
    assert.ok(nativeBundles.includes('@deepseek-ai/dsh-base'), 'The official native base profile must be mounted');
    return {pid: process.pid, generation, port: Number(origin.port), counters: {...counters}, provider: provider(),
      nativeBundles, services: {portal: !!ctx.get('gxdePortal'), todo: !!ctx.get('gxdeTodo')}, observerErrors, wire: wire.snapshot()};
  }

  async function ownedSession(sessionId) {
    if (typeof sessionId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/u.test(sessionId)) {
      fail('PROBE_SESSION', 'A real native Session id is required');
    }
    if (prepared && prepared.agent.id !== sessionId) fail('PROBE_SESSION', 'This generation is already bound to another Session');
    const session = ctx.sessions.get(sessionId);
    if (!session || session.header.origin === 'subagent' || session.header.parentSession !== undefined
      || typeof session.header.cwd !== 'string' || realpathSync(session.header.cwd) !== project) {
      fail('PROBE_SESSION', 'Only an existing native root Session in the owned workspace may be probed');
    }
    const workspace = await ctx.workspaceRegistry.resolveByPath(project);
    if (!workspace || workspace.path !== project || !workspace.sessionIds.includes(sessionId)) {
      fail('PROBE_WORKSPACE', 'Session is not attached to the real owned native Workspace');
    }
    const boundary = ctx.agents.turnBoundaryOf(session);
    if (boundary.lastTurn !== 0 || boundary.openTurnStartSeq !== null) fail('PROBE_TURN', 'Probe requires an unprompted Session');
    return {session, workspace};
  }

  async function prepare(sessionId, signal) {
    const {session, workspace} = await ownedSession(sessionId);
    signal.throwIfAborted();
    // Official resolveAgent owns activation and awaits agent/created, including
    // mountSessionMcp. Native session/create may already have eagerly done this;
    // never remount it or create a replacement Agent to manufacture a handshake.
    const liveBefore = ctx.agents.get(sessionId);
    const found = await ctx.sessionController.resolveAgent(sessionId);
    if ('error' in found) throw found.error;
    signal.throwIfAborted();
    const agent = found.agent;
    if (agent.id !== sessionId || agent.session !== session || ctx.agents.get(sessionId) !== agent
      || (prepared && prepared.agent !== agent)) fail('PROBE_AGENT', 'Native Agent identity changed');
    if (agent.inbox.nextTurn.length || agent.inbox.nextStep.length) fail('PROBE_TURN', 'Native Session has pending input');
    const observed = registration(agent);
    assert.equal(observed.provider, browserFlag ? 'playwright-mcp' : null, 'Native provider differs from the explicit launcher choice');
    assert.deepEqual(observed.globalBrowserTools, [], 'Official browser tools must remain Agent-scoped');
    if (browserFlag) {
      for (const toolName of ALLOWED) assert.ok(observed.tools.some(tool => tool.name === toolName),
        'Official native MCP registration did not supply ' + toolName);
    } else assert.deepEqual(observed.tools, [], 'Default-off launch registered browser tools');
    const inventory = (await ctx.pluginInventory.list()).entries.filter(row =>
      typeof row.moduleName === 'string' && /(?:dsh-browser-use|dsh-experimental-browser-use-playwright-mcp)(?:\/|$)/u.test(row.moduleName))
      .map(row => ({moduleName: row.moduleName, enabled: row.enabled, fiberPhase: row.fiberPhase}));
    prepared ??= {agent, navigated: false, refs: new Set()};
    const value = {...observed, workspaceId: workspace.id, agent: {id: agent.id, sessionId, cwd: session.header.cwd},
      liveBeforeResolve: liveBefore === agent, inventory, counters: {...counters}, observerErrors, wire: wire.snapshot()};
    mark('probe-prepared', value);
    return {ok: true, value};
  }

  function validateCall(command) {
    if (!ALLOWED.has(command.name)) fail('PROBE_TOOL', 'Only the four owned-loopback Playwright browser tools are allowed');
    if (!object(command.arguments)) fail('PROBE_ARGUMENTS', 'arguments must be a JSON object');
    if (Object.hasOwn(command.arguments, 'filename')) fail('PROBE_ARGUMENTS', 'Caller-selected output files are not allowed');
    if (command.name === PREFIX + 'browser_navigate') {
      if (typeof command.arguments.url !== 'string') fail('PROBE_URL', 'Navigation requires the owned loopback URL');
      const target = new URL(command.arguments.url);
      if (target.origin !== page.origin || target.username || target.password || /[\s\\]/u.test(command.arguments.url)) {
        fail('PROBE_URL', 'Navigation is restricted to the configured owned loopback origin');
      }
    } else {
      if (!prepared?.navigated) fail('PROBE_PAGE', 'A successful owned-loopback navigation is required first');
      if (Object.hasOwn(command.arguments, 'url')) fail('PROBE_URL', 'Only browser_navigate accepts a URL');
      if (command.name === PREFIX + 'browser_click' || Object.hasOwn(command.arguments, 'target')) {
        if (typeof command.arguments.target !== 'string' || !prepared.refs.has(command.arguments.target)) {
          fail('PROBE_REF', 'target must be a real ref returned by the latest native browser_snapshot');
        }
      }
    }
  }

  async function call(command, signal) {
    validateCall(command);
    const {session} = await ownedSession(command.sessionId);
    if (!prepared || prepared.agent.session !== session || ctx.agents.get(command.sessionId) !== prepared.agent) {
      fail('PROBE_NOT_PREPARED', 'prepare must resolve this exact native Agent before calling a tool');
    }
    const agent = prepared.agent;
    if (agent.inbox.nextTurn.length || agent.inbox.nextStep.length) fail('PROBE_TURN', 'Native Session has pending input');
    signal.throwIfAborted();
    const callId = 'installed-mcp-' + randomUUID();
    const argumentsJson = JSON.stringify(command.arguments);
    const pending = {agent, name: command.name, result: null, events: 0};
    pendingCalls.set(callId, pending);
    mark('probe-call', {sessionId: command.sessionId, callId, name: command.name,
      arguments: command.arguments, argumentsJson});
    let batch = null;
    try {
      // ToolBatchInput/ToolCallBlock from installed dsh-tools and dsh-llm:
      // no log, turn, step, fake message, toolSet, executor replacement, or direct
      // definition.execute. The selected native provider and pipeline own policy.
      batch = await ctx.agents.withInitiator(agent, () => ctx.tools.execute({agent, signal,
        calls: [{type: 'tool-call', id: callId, name: command.name, arguments: argumentsJson}]}));
      if (pending.events !== 1) fail('PROBE_RESULT_EVENT', 'Native execution did not emit exactly one matching tools/result event');
      if (!pending.result.isError && command.name === PREFIX + 'browser_navigate') {
        prepared.navigated = true;
        prepared.refs.clear();
      }
      if (!pending.result.isError && command.name === PREFIX + 'browser_snapshot') {
        prepared.refs.clear();
        for (const block of pending.result.value.content) {
          if (block.type === 'text') {
            for (const match of block.text.matchAll(/\[ref=([^\]\s]+)\]/gu)) prepared.refs.add(match[1]);
          }
        }
      }
      mark('probe-call-completed', {sessionId: command.sessionId, callId, name: command.name,
        isError: pending.result.isError, resultEvents: pending.events, concluded: batch.concluded});
      return {ok: true, value: {sessionId: command.sessionId, callId, name: command.name,
        result: pending.result, batch, counters: {...counters}, observerErrors, wire: wire.snapshot()}};
    } catch (error) {
      // A ToolBatchExecutionError owns its real partial batch; never replace an
      // observed failure with a fabricated success or lose its canonical result.
      const value = {sessionId: command.sessionId, callId, name: command.name, result: pending.result,
        batch: batch ?? error?.partial ?? null, counters: {...counters}, observerErrors, wire: wire.snapshot()};
      mark('probe-call-failed', {sessionId: command.sessionId, callId, name: command.name,
        error: errorValue(error), resultEvents: pending.events});
      return {ok: false, error: errorValue(error), value};
    } finally {
      pendingCalls.delete(callId);
    }
  }

  const socketPath = join(socketRoot, 'gxde-installed-' + process.pid + '.sock');
  assert.ok(Buffer.byteLength(socketPath) < 108, 'Private Unix socket path is too long');
  const peers = new Set();
  const server = createServer(socket => {
    peers.add(socket);
    let responded = false, started = false, size = 0;
    let chunks = [];
    let operation;
    const send = (value, limit = MAX_RESPONSE) => {
      if (responded || socket.destroyed) return;
      let line = JSON.stringify(value) + '\n';
      if (Buffer.byteLength(line) >= limit) line = JSON.stringify({ok: false,
        error: {name: 'Error', code: 'PROBE_RESPONSE_TOO_LARGE', message: 'Native response exceeds the private socket bound; inspect private originals'}}) + '\n';
      responded = true;
      socket.end(line);
    };
    socket.once('close', () => {
      peers.delete(socket);
      operation?.controller.abort(new Error('Private probe client disconnected'));
    });
    socket.on('error', error => {
      if (!['ECONNRESET', 'EPIPE'].includes(error.code)) mark('observer-socket-error', {error: errorValue(error)});
    });
    socket.setTimeout(3000, () => {
      operation?.controller.abort(new Error('Private probe command timed out'));
      send({ok: false, error: {name: 'Error', code: 'PROBE_TIMEOUT',
        message: 'Private probe deadline elapsed; any native work remains owned until it drains or the host stops'}});
      socket.destroySoon();
    });
    socket.on('data', chunk => {
      if (started) return;
      size += chunk.length;
      if (size > MAX_COMMAND) {
        started = true;
        send({ok: false, error: {name: 'Error', code: 'PROBE_COMMAND_TOO_LARGE', message: 'JSON command exceeds 64 KiB'}});
        return;
      }
      chunks.push(chunk);
      if (!chunk.includes(10)) return;
      started = true;
      try {
        const bytes = Buffer.concat(chunks, size);
        chunks = null;
        if (bytes.indexOf(10) !== bytes.length - 1) fail('PROBE_COMMAND', 'Send exactly one newline-terminated command per connection');
        const text = new TextDecoder('utf-8', {fatal: true}).decode(bytes.subarray(0, -1));
        if (text === 'state' || text === 'login') {
          const value = state();
          // Auth material is returned only in memory to the existing owner-only
          // helper. Neither this response nor its URL is written to a journal.
          if (text === 'login') value.launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
          send(value, 16384);
          return;
        }
        const command = JSON.parse(text);
        if (!object(command) || !['prepare', 'call'].includes(command.op)) fail('PROBE_COMMAND', 'Only prepare and call JSON operations are supported');
        const keys = command.op === 'prepare' ? ['op', 'sessionId'] : ['op', 'sessionId', 'name', 'arguments'];
        if (Object.keys(command).length !== keys.length || keys.some(key => !Object.hasOwn(command, key))) {
          fail('PROBE_COMMAND', 'Unexpected or missing command fields');
        }
        if (stopping) fail('PROBE_STOPPING', 'Installed probe is disposing');
        if (active) fail('PROBE_BUSY', 'A native probe operation is still running');
        operation = {controller: new AbortController()};
        active = operation;
        socket.setTimeout(CALL_TIMEOUT_MS + 15000);
        const signal = AbortSignal.any([operation.controller.signal, AbortSignal.timeout(CALL_TIMEOUT_MS)]);
        operation.done = (async () => {
          try {
            const response = command.op === 'prepare' ? await prepare(command.sessionId, signal) : await call(command, signal);
            send(response);
          } catch (error) {
            mark('probe-command-failed', {op: command.op, error: errorValue(error)});
            send({ok: false, error: errorValue(error), counters: {...counters}, wire: wire.snapshot()});
          } finally {
            active = undefined;
          }
        })();
      } catch (error) {
        send({ok: false, error: errorValue(error)});
      }
    });
  });
  server.maxConnections = 8;
  server.on('error', error => mark('observer-server-error', {error: errorValue(error)}));
  ctx.effect(() => async () => {
    stopping = true;
    const running = active;
    running?.controller.abort(new Error('Installed probe is disposing'));
    for (const peer of peers) peer.destroy();
    try {
      if (server.listening) await new Promise((done, reject) => server.close(error => error ? reject(error) : done()));
      await running?.done;
    } finally {
      try { wire.dispose(); } finally {
        rmSync(socketPath, {force: true});
        mark('disposed', {counters, observerErrors, wire: wire.snapshot()});
      }
    }
  });
  await new Promise((done, reject) => {
    server.once('error', reject);
    server.listen(socketPath, () => { server.off('error', reject); done(); });
  });
  chmodSync(socketPath, 0o600);
  assert.ok(lstatSync(socketPath).isSocket());
  assert.equal(lstatSync(socketPath).mode & 0o777, 0o600);
  server.unref();
  mark('observer-ready', {socketPath});
}
