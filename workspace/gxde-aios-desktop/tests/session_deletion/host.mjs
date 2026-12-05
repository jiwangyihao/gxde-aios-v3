#!/usr/bin/env node
// Run inside the runner's private, loopback-only namespace. F005_MODULES selects
// one complete, independently delivered installation; this test never patches it.
// stdout is private JSONL IPC, NOT a log. In particular, never retain the ready URL.
import {createHash, randomUUID} from 'node:crypto';
import {channel} from 'node:diagnostics_channel';
import {once} from 'node:events';
import {appendFileSync, closeSync, openSync} from 'node:fs';
import {lstat, mkdir, readFile, readdir, realpath, unlink, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {networkInterfaces} from 'node:os';
import {dirname, isAbsolute, join, resolve, sep} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {brotliDecompressSync, gunzipSync, inflateSync} from 'node:zlib';

const output = process.stdout.write.bind(process.stdout);
const diagnostic = process.stderr.write.bind(process.stderr);
// Native boot diagnostics may contain credentials. Only our allowlisted records
// leave the process, and only the ready frame may contain the login capability.
const quiet = (_chunk, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
process.stdout.write = quiet;
process.stderr.write = quiet;
process.umask(0o077);

const [mode, stateArg] = process.argv.slice(2);
const letters = ['A', 'B', 'C', 'D'];
const titles = Object.fromEntries(letters.map(letter => [letter, `F005 ${letter}`]));
const capabilityPath = '/dsh-go/v1/sessions/deletion';
const deletePath = '/dsh-go/v1/sessions/delete';
const seedMethods = new Set(['workspace/create', 'session/create', 'session/rename']);
const secrets = new Set();
const deleteRequests = [];
const pending = new Set();
const sockets = new Set();
const releases = [];
let stage = 'scope', state, host, input, logFd, lockFd, fixture, origin, cookie, WebSocket;
let stopWitness, captureFailure, seeded = false, supported = false, normal = false;
let sequence = 0, modelCalls = 0, toolCalls = 0, promptEvents = 0;

function check(condition, code) {
  if (!condition) throw Object.assign(new Error(code), {f005: code});
}
function same(left, right) { return JSON.stringify(left) === JSON.stringify(right); }
function safeId(id) { return typeof id === 'string' && /^[A-Za-z0-9_-]{1,256}$/.test(id); }
function knownId(id) { return safeId(id) && Object.values(fixture.ids).includes(id); }
function encode(value) {
  const text = JSON.stringify(value);
  check(!/(?:https?:\/\/|[?&]token=|dsh-auth-|Bearer\s)/i.test(text), 'secret-in-evidence');
  for (const secret of secrets) check(!text.includes(secret), 'capability-in-evidence');
  return text;
}
function record(kind, value = {}) {
  if (logFd !== undefined) appendFileSync(logFd, encode({kind, mode, sequence: ++sequence, ...value}) + '\n');
}
function send(value) { output(encode(value) + '\n'); }
async function bounded(promise, code, ms = 8000) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(Object.assign(new Error(code), {f005: code})), ms);
    })]);
  } finally { clearTimeout(timer); }
}
async function privateDirectory(path) {
  const info = await lstat(path);
  check(info.isDirectory() && !info.isSymbolicLink() && (info.mode & 0o077) === 0 &&
    info.uid === process.getuid() && await realpath(path) === path, 'nonprivate-directory');
}

function configuration(installed) {
  // Ordinary public profile configuration, not replacement services. Keep the
  // real scheduler enabled: disabling it would mask a genuinely delivered seam.
  const disabled = ['session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app',
    'ui-sidebar-browser', 'workspace-changes', 'tool-working-directory',
    'preset-minimal', 'preset-ptc', 'preset-cordis'];
  return [
    ...disabled.map(id => ({id, disabled: true})),
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    {insert: [
      {id: 'f005-empty-preset', name: '@deepseek-ai/dsh-agent-preset', config: {id: 'f005-empty', plugins: []}},
      {id: 'dsh-go-bridge', name: installed.resolve('dsh-go-bridge')},
    ]},
  ];
}

async function prepare() {
  check(process.argv.length === 4 && ['seed', 'reopen'].includes(mode), 'usage-seed-or-reopen-private-state-dir');
  const [major, minor] = process.versions.node.split('.').map(Number);
  check(process.platform === 'linux' && (major > 24 || major === 24 && minor >= 9), 'requires-linux-node-24-9-or-later');
  check(!process.env.NODE_OPTIONS && !process.env.NODE_PATH && process.execArgv.length === 0, 'injected-node-options');
  const modulesArg = process.env.F005_MODULES;
  check(typeof modulesArg === 'string' && isAbsolute(modulesArg), 'requires-absolute-f005-modules');
  const modules = await realpath(modulesArg);
  check(modules === resolve(modulesArg), 'modules-must-be-canonical');
  check((await realpath(process.execPath)).startsWith(modules + sep), 'use-node-from-selected-installation');
  check(typeof stateArg === 'string' && isAbsolute(stateArg), 'requires-absolute-private-state');
  state = resolve(stateArg);
  check(state !== modules && !state.startsWith(modules + sep) && !modules.startsWith(state + sep), 'state-overlaps-runtime');
  if (mode === 'seed') {
    await mkdir(state, {mode: 0o700}).catch(error => { if (error.code !== 'EEXIST') throw error; });
  }
  await privateDirectory(state);
  if (mode === 'seed') check((await readdir(state)).length === 0, 'seed-requires-empty-state');
  const interfaces = networkInterfaces();
  check(Object.keys(interfaces).length === 1 && interfaces.lo?.every(item => item.internal), 'requires-loopback-only-network-namespace');
  check((await readFile('/proc/net/route', 'utf8')).trim().split('\n').slice(1).every(row => row.startsWith('lo\t')), 'external-network-route');
  lockFd = openSync(join(state, 'driver.lock'), 'wx', 0o600);
  const profilePaths = {HOME: 'home', USERPROFILE: 'home', DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents',
    XDG_CONFIG_HOME: 'config', XDG_DATA_HOME: 'data', XDG_CACHE_HOME: 'cache', XDG_STATE_HOME: 'xdg-state',
    XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp'};
  for (const name of new Set([...Object.values(profilePaths), 'workspace', 'evidence'])) {
    const path = join(state, name);
    if (mode === 'seed') await mkdir(path, {mode: 0o700});
    await privateDirectory(path);
  }
  // No inherited accounts, API keys, proxy, dotenv, or user plugin configuration.
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, {PATH: `${dirname(process.execPath)}:/usr/bin:/bin`, LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8',
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', CHOKIDAR_USEPOLLING: 'true',
    NO_PROXY: '127.0.0.1,localhost', F005_MODULES: modules});
  for (const [key, leaf] of Object.entries(profilePaths)) process.env[key] = join(state, leaf);
  process.chdir(join(state, 'workspace'));
  logFd = openSync(join(state, 'evidence', `${mode}-${randomUUID()}.jsonl`), 'wx', 0o600);
  record('isolation', {pid: process.pid, node: process.version, networkInterfaces: Object.keys(interfaces),
    profile: 'private-synthetic', runtimeModules: modules});
  const installed = createRequire(join(modules, '.f005-resolver.cjs'));
  const settings = JSON.stringify(configuration(installed)) + '\n';
  if (mode === 'seed') await writeFile(join(state, 'host-settings.json'), settings, {flag: 'wx', mode: 0o600});
  else {
    fixture = JSON.parse(await readFile(join(state, 'fixture.json'), 'utf8'));
    check(fixture.schema === 1 && fixture.test === 'F005-session-deletion' && fixture.modules === modules &&
      same(fixture.titles, titles) && same(Object.keys(fixture.ids ?? {}), letters) &&
      Object.values(fixture.ids).every(safeId) && new Set(Object.values(fixture.ids)).size === 4 &&
      safeId(fixture.workspaceId), 'invalid-private-fixture');
    check(await readFile(join(state, 'host-settings.json'), 'utf8') === settings, 'profile-settings-changed');
  }
  const packages = [];
  for (const name of ['@deepseek-ai/dsh', '@deepseek-ai/dsh-api-session-controller',
    '@deepseek-ai/dsh-api-workspace-controller', '@deepseek-ai/dsh-session-persistence-jsonl',
    '@deepseek-ai/dsh-agent-loop', '@deepseek-ai/dsh-session-projection', '@deepseek-ai/dsh-session-query',
    '@deepseek-ai/dsh-schedule', '@deepseek-ai/dsh-workspace', 'dsh-go-bridge']) {
    const root = join(modules, name);
    check((await realpath(root)).startsWith(modules + sep), 'package-outside-selected-installation');
    const manifest = JSON.parse(await readFile(join(root, 'package.json'), 'utf8'));
    check(manifest.name === name && typeof manifest.version === 'string', 'invalid-package-identity');
    const entry = name === '@deepseek-ai/dsh' ? installed.resolve(name + '/profile-boot') : installed.resolve(name);
    packages.push({name, version: manifest.version, entrySha256: createHash('sha256').update(await readFile(entry)).digest('hex')});
  }
  record('runtime', {packages, bridge: 'delivered-optional-extension-not-stock-dsh-api', profileConfiguration: configuration(installed)});
  return {modules, installed, packages};
}

// Passive HTTP-byte witness. It neither registers routes nor changes requests,
// status codes, response bytes, engine services, or the deletion capability.
function installDeleteWitness() {
  const starts = channel('http.server.request.start');
  const watch = ({request: req, response: res}) => {
    if (req.method !== 'POST' || req.url?.split('?', 1)[0] !== deletePath) return;
    const entry = {sequence: deleteRequests.length + 1};
    deleteRequests.push(entry); // Request order, not completion order.
    let resolveDone;
    const done = new Promise(resolve => { resolveDone = resolve; });
    pending.add(done);
    const requests = [], responses = [];
    let requestBytes = 0, responseBytes = 0, finished = false;
    const emit = req.emit, write = res.write, end = res.end;
    req.emit = function(event, ...args) {
      if (event === 'data') {
        requestBytes += args[0].length;
        if (requestBytes <= 4096) requests.push(args[0]);
      }
      return Reflect.apply(emit, this, [event, ...args]);
    };
    const capture = (chunk, encoding) => {
      if (chunk === undefined || chunk === null) return;
      const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, typeof encoding === 'string' ? encoding : undefined);
      responseBytes += bytes.length;
      if (responseBytes <= 65536) responses.push(bytes);
    };
    res.write = function(...args) { capture(args[0], args[1]); return Reflect.apply(write, this, args); };
    res.end = function(...args) { capture(args[0], args[1]); return Reflect.apply(end, this, args); };
    const finish = complete => {
      if (finished) return;
      finished = true;
      req.emit = emit;
      try {
        check(requestBytes <= 4096 && responseBytes <= 65536, 'delete-wire-size-limit');
        const request = JSON.parse(Buffer.concat(requests, requestBytes).toString('utf8'));
        check(same(Object.keys(request ?? {}), ['sessionId']) && fixture && knownId(request.sessionId), 'delete-outside-synthetic-fixture');
        entry.id = request.sessionId;
        entry.status = res.statusCode;
        let bytes = Buffer.concat(responses, responseBytes);
        const encoding = res.getHeader('content-encoding') ?? 'identity';
        if (encoding === 'gzip') bytes = gunzipSync(bytes, {maxOutputLength: 65536});
        else if (encoding === 'deflate') bytes = inflateSync(bytes, {maxOutputLength: 65536});
        else if (encoding === 'br') bytes = brotliDecompressSync(bytes, {maxOutputLength: 65536});
        else check(encoding === 'identity', 'unknown-delete-content-encoding');
        let receipt;
        try { receipt = JSON.parse(bytes.toString('utf8')); } catch { receipt = null; }
        const strictReceipt = complete && res.statusCode === 200 &&
          String(res.getHeader('content-type')).split(';', 1)[0].trim().toLowerCase() === 'application/json' &&
          receipt?.deleted === true && receipt.sessionId === entry.id &&
          same(Object.keys(receipt).sort(), ['deleted', 'sessionId']);
        const codes = new Set(['session-active', 'session-related', 'writer-held', 'not-found', 'unavailable', 'failed']);
        record('delete-receipt', {requestSequence: entry.sequence, method: 'POST', path: deletePath,
          request: {sessionId: entry.id}, status: entry.status, complete, strictReceipt,
          receipt: strictReceipt ? {deleted: true, sessionId: receipt.sessionId} : null,
          errorCode: codes.has(receipt?.error?.code) ? receipt.error.code : null});
        check(complete, 'incomplete-delete-response');
        if (entry.status === 200) check(strictReceipt, 'invalid-successful-delete-receipt');
      } catch (error) { captureFailure ??= error.f005 ?? 'delete-witness-failed'; }
      finally { pending.delete(done); resolveDone(); }
    };
    res.once('finish', () => finish(true));
    res.once('close', () => finish(res.writableFinished));
  };
  starts.subscribe(watch);
  return () => starts.unsubscribe(watch);
}

async function authenticate(url) {
  const response = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(8000)});
  const credential = response.headers.getSetCookie().map(value => value.split(';', 1)[0]).find(value => value.startsWith('dsh-auth-'));
  check([302, 303].includes(response.status) && credential, 'native-authentication-failed');
  secrets.add(credential);
  secrets.add(credential.slice(credential.indexOf('=') + 1));
  await response.body?.cancel();
  return credential;
}
async function rpc(method, request = {}) {
  check(method === 'session/list' || mode === 'seed' && !seeded && seedMethods.has(method), 'driver-write-outside-seed');
  const rpcId = randomUUID();
  const args = method === 'session/list' ? {_request: request} : {request};
  const response = await fetch(new URL('/api/' + method, origin), {method: 'POST', redirect: 'error',
    signal: AbortSignal.timeout(8000), headers: {cookie, 'content-type': 'application/json'},
    body: JSON.stringify({type: 'client-request', method, rpcId, payload: {args}})});
  check(response.status === 200, 'native-rpc-http-failed');
  const frame = await response.json();
  check(frame.type === 'server-response' && frame.rpcId === rpcId && frame.result?.ok === true, 'native-rpc-refused');
  const value = frame.result.value;
  // Explicit projection only: never persist arbitrary Host payloads or headers.
  const receipt = method === 'workspace/create' ? {created: value.created, workspaceId: value.workspace?.workspaceId} :
    method === 'session/create' ? {sessionId: value.sessionId} : method === 'session/rename' ? {title: value.title} :
    {ids: value.items?.map(item => item.sessionId)};
  record('authenticated-rpc', {actor: method === 'session/list' ? 'observer' : 'seed', method,
    request: method === 'workspace/create' ? {path: 'private-workspace'} : request,
    status: response.status, ok: frame.result.ok, receipt});
  return value;
}
async function capability() {
  const response = await fetch(new URL(capabilityPath, origin), {redirect: 'error',
    headers: {cookie}, signal: AbortSignal.timeout(8000)});
  let value, raw;
  if (String(response.headers.get('content-type')).split(';', 1)[0].trim().toLowerCase() === 'application/json') {
    raw = await response.text();
    try { value = JSON.parse(raw); } catch { value = null; }
  } else await response.body?.cancel();
  const valid = response.status === 200 && value?.version === 1 && typeof value.supported === 'boolean';
  record('capability', {method: 'GET', path: capabilityPath, status: response.status,
    valid, receipt: valid ? {version: value.version, supported: value.supported} : null,
    rawReceipt: valid && same(Object.keys(value).sort(), ['supported', 'version']) ? raw : null,
    supported: valid ? value.supported : null});
  // A missing/broken endpoint is not an observed negative capability receipt.
  check(valid, 'invalid-native-capability-receipt');
  return value.supported;
}
async function workspaceBaseline() {
  const url = new URL('/api/remote.mux', origin);
  url.protocol = 'ws:';
  const streamId = randomUUID();
  const socket = new WebSocket(url, {headers: {cookie, origin}, perMessageDeflate: false});
  sockets.add(socket);
  const baseline = new Promise((resolve, reject) => {
    socket.once('error', reject);
    socket.once('message', (bytes, binary) => {
      try {
        check(!binary, 'binary-workspace-baseline');
        const frame = JSON.parse(bytes.toString('utf8'));
        check(frame.type === 'item' && frame.streamId === streamId && frame.value?.type === 'baseline', 'invalid-workspace-baseline');
        resolve(frame.value.value);
      } catch (error) { reject(error); }
    });
  });
  // Attach a handler while connection establishment is pending too.
  baseline.catch(() => {});
  try {
    await once(socket, 'open', {signal: AbortSignal.timeout(8000)});
    socket.send(JSON.stringify({type: 'open', streamId, endpoint: 'workspace/follow', payload: {args: {}}}));
    const value = await bounded(baseline, 'workspace-baseline-timeout');
    const closed = once(socket, 'close', {signal: AbortSignal.timeout(3000)});
    socket.send(JSON.stringify({type: 'cancel', streamId}));
    socket.close(1000);
    await closed;
    return value;
  } finally { if (socket.readyState !== WebSocket.CLOSED) socket.terminate(); sockets.delete(socket); }
}
async function observe(phase) {
  const deadline = Date.now() + 8000;
  let list, baseline;
  while (true) {
    check(Date.now() < deadline, 'concurrent-deletion-did-not-settle');
    await bounded(Promise.all([...pending]), 'delete-still-in-flight', Math.max(1, deadline - Date.now()));
    check(!captureFailure, captureFailure ?? 'delete-witness-failed');
    const requestCount = deleteRequests.length;
    list = await rpc('session/list');
    baseline = await workspaceBaseline();
    // A real request arriving during either read invalidates that snapshot;
    // wait for its receipt, then read again without issuing any mutation.
    if (requestCount === deleteRequests.length && pending.size === 0) break;
  }
  check(!captureFailure, captureFailure ?? 'delete-witness-failed');
  check(Array.isArray(list.items) && !list.cursor, 'invalid-or-paginated-session-list');
  const sessionIds = list.items.map(item => item.sessionId);
  check(new Set(sessionIds).size === sessionIds.length && sessionIds.every(knownId), 'unexpected-authoritative-session');
  for (const item of list.items) {
    const letter = letters.find(letter => fixture.ids[letter] === item.sessionId);
    check(item.parentSessionId === undefined && item.running === false && item.blank === true &&
      item.projections?.values?.title === titles[letter], 'nonblank-related-or-retitled-session');
  }
  check(baseline.items?.length === 1 && baseline.items[0].workspaceId === fixture.workspaceId &&
    baseline.archivedSessionIds?.length === 0 && baseline.pinnedSessionIds?.length === 0, 'unexpected-workspace-state');
  const ids = baseline.items[0].sessionIds;
  check(Array.isArray(ids) && new Set(ids).size === ids.length && same([...ids].sort(), [...sessionIds].sort()), 'workspace-list-disagreement');
  check(modelCalls === 0 && toolCalls === 0 && promptEvents === 0, 'unexpected-prompt-model-or-tool');
  const deletePosts = deleteRequests.map(({id, status}) => ({id, status}));
  check(deletePosts.every(entry => knownId(entry.id) && Number.isInteger(entry.status)), 'unfinished-delete-observation');
  record('observation', {phase, ids, listIds: sessionIds, deletePosts, modelCalls, toolCalls, promptEvents});
  return {ids, deletePosts};
}

async function main() {
  const {modules, installed, packages} = await prepare();
  let previous;
  if (mode === 'reopen') {
    previous = JSON.parse(await readFile(join(state, 'closed.json'), 'utf8'));
    check(previous.normal === true && same(previous.packages, packages) && Array.isArray(previous.ids) &&
      previous.ids.every(knownId), 'requires-clean-close-of-same-runtime');
    await unlink(join(state, 'closed.json'));
    record('cold-start', {previousIds: previous.ids});
  }
  const importInstalled = name => import(pathToFileURL(installed.resolve(name)).href);
  stage = 'native-boot';
  stopWitness = installDeleteWitness();
  const {loadLayeredEnv} = await importInstalled('@deepseek-ai/dsh-app-boot');
  const {prepareProfile, runProfile} = await importInstalled('@deepseek-ai/dsh/profile-boot');
  const profile = prepareProfile('web', false);
  check(profile.skippedBundles.length === 0, 'missing-official-profile-bundle');
  host = await runProfile({profile: 'web', environment: loadLayeredEnv('gxde-f005-session-deletion'),
    patchFiles: [join(state, 'host-settings.json')],
    resolvedProfile: {profile, installAnchor: installed.resolve('@deepseek-ai/dsh/package.json')},
    args: ['--no-open', '--host', '127.0.0.1', '--port', '0']});
  check(host.ctx.get('dshGo') && host.ctx.get('webServer'), 'delivered-bridge-not-loaded');
  const advertised = new URL(host.ctx.webApp.getAdvertisedUrl());
  check(advertised.protocol === 'http:' && advertised.hostname === '127.0.0.1' && Number(advertised.port) > 0 &&
    !advertised.username && !advertised.password, 'nonloopback-native-host');
  origin = advertised.origin;
  const url = host.ctx.connection.authenticatedUrl(advertised.href);
  secrets.add(url);
  for (const value of new URL(url).searchParams.values()) if (value) secrets.add(value);
  releases.push(host.ctx.on('llm/stream', () => { modelCalls++; }, {global: true}));
  releases.push(host.ctx.on('tools/pre-execute', () => { toolCalls++; }, {global: true}));
  releases.push(host.ctx.on('session/event', (_session, event) => {
    if (event.type === 'user/message' || event.type === 'assistant/message' || event.type === 'tool/call') promptEvents++;
  }, {global: true}));
  cookie = await authenticate(url);
  ({default: WebSocket} = await importInstalled('ws'));
  supported = await capability();
  if (mode === 'seed') {
    stage = 'authenticated-seed';
    const before = await rpc('session/list');
    const workspaces = await workspaceBaseline();
    check(before.items?.length === 0 && workspaces.items?.length === 0, 'host-profile-not-empty');
    const created = await rpc('workspace/create', {path: join(state, 'workspace')});
    check(created.created === true && safeId(created.workspace?.workspaceId), 'workspace-create-receipt');
    const ids = {};
    // Stock create prepends to the workspace. Reverse creation gives visible ABCD
    // without an ordering ledger, timestamps, prompt, model, or tool execution.
    for (const letter of [...letters].reverse()) {
      const result = await rpc('session/create', {workspaceId: created.workspace.workspaceId, agentPreset: 'f005-empty'});
      check(safeId(result.sessionId) && !Object.values(ids).includes(result.sessionId), 'independent-session-create-receipt');
      ids[letter] = result.sessionId;
      const renamed = await rpc('session/rename', {sessionId: result.sessionId, title: titles[letter]});
      check(renamed.title === titles[letter], 'session-rename-receipt');
    }
    fixture = {schema: 1, test: 'F005-session-deletion', modules, workspaceId: created.workspace.workspaceId,
      ids: Object.fromEntries(letters.map(letter => [letter, ids[letter]])), titles};
    await writeFile(join(state, 'fixture.json'), encode(fixture) + '\n', {flag: 'wx', mode: 0o600});
  }
  seeded = true;
  stage = 'initial-observation';
  const initial = await observe(mode === 'seed' ? 'seed-complete' : 'cold-read');
  check(same(initial.ids, mode === 'seed' ? Object.values(fixture.ids) : previous.ids), 'initial-authoritative-ids-differ');
  record('ready', {ids: fixture.ids, supported});
  // Intentionally bypass encode ONLY here. Parent must consume, not log this line.
  output(JSON.stringify({url, ids: fixture.ids, supported}) + '\n');
  stage = 'commands';
  input = createInterface({input: process.stdin, crlfDelay: Infinity});
  let requestedStop = false;
  for await (const line of input) {
    const command = JSON.parse(line);
    check(command && same(Object.keys(command), ['op']), 'invalid-host-command');
    if (command.op === 'observe') send(await observe('command'));
    else {
      check(command.op === 'stop', 'unknown-host-command');
      requestedStop = true;
      break;
    }
  }
  check(requestedStop, 'stdin-closed-without-stop');
  stage = 'normal-shutdown';
  const final = await observe('before-stop');
  await bounded(host.shutdown.shutdown(0), 'native-shutdown-timeout', 10000);
  host = undefined;
  check(!process.exitCode, 'native-shutdown-failed');
  normal = true;
  await writeFile(join(state, 'closed.json'), encode({normal, ids: final.ids, packages}) + '\n', {flag: 'wx', mode: 0o600});
  record('shutdown', {normal, ids: final.ids, deletePosts: final.deletePosts, modelCalls, toolCalls, promptEvents});
}

try { await main(); }
catch (error) {
  process.exitCode = 1;
  const failure = {stage, code: error.f005 ?? 'native-host-driver-failed'};
  record('failure', failure);
  diagnostic(JSON.stringify(failure) + '\n');
} finally {
  input?.close();
  for (const socket of sockets) socket.terminate();
  if (host) {
    try { await bounded(host.shutdown.shutdown(1), 'cleanup-shutdown-timeout', 10000); }
    catch { process.exitCode = 1; }
  }
  for (const release of releases.reverse()) {
    try { await release(); } catch { process.exitCode = 1; }
  }
  stopWitness?.();
  record('exit', {normal, code: Number(process.exitCode ?? 0)});
  if (logFd !== undefined) closeSync(logFd);
  if (lockFd !== undefined) { closeSync(lockFd); await unlink(join(state, 'driver.lock')); }
}
