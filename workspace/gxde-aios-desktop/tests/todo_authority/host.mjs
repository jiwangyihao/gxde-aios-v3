#!/usr/bin/env node
// Adapted from W8 F050: one stock DSH owner and its staged public Todo plugin.
// Only the two shipping Qt processes may submit todo mutations.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {channel} from 'node:diagnostics_channel';
import {openSync, writeSync} from 'node:fs';
import {mkdir, readFile, readdir, readlink, realpath, stat, writeFile} from 'node:fs/promises';
import {createRequire, registerHooks} from 'node:module';
import {dirname, isAbsolute, join, resolve, sep} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {brotliDecompressSync, gunzipSync, inflateSync} from 'node:zlib';

const env = process.env, generation = Number(process.argv[2]);
const endpoint = '/api/gxde-todo/v1/users';
const stdout = process.stdout.write.bind(process.stdout);
const quiet = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
};
// Native logs can contain the login capability. Only the protocol may use stdout.
process.stdout.write = quiet;
process.stderr.write = quiet;
const send = value => stdout(JSON.stringify(value) + '\n');
const secrets = new Set();
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const inside = (path, root) => path.startsWith(root + sep);
const safeMessage = error => {
  let message = String(error.message ?? error);
  for (const secret of secrets) message = message.replaceAll(secret, '[capability omitted]');
  return message.replace(/https?:\/\/\S+|dsh-auth-\S+|(?:[?&]token=)\S+|Bearer\s+\S+/gi, '[capability omitted]');
};
let host, input, unwatch, hooks, logFd, owner, origin, identity, previous;
let phase = 'environment', shutdownComplete = false, quitRequested = false, observationError;
const writes = [], pending = new Set(), loaded = new Map();
let processIdentity, sequence = 0;
// Private stdin-only barrier: delay delivery of one real response, never the mutation itself.
let replyBarrier;
const record = (kind, fields = {}) => {
  const line = JSON.stringify({kind, generation, pid: process.pid, phase, ...fields}) + '\n';
  for (const secret of secrets) assert.ok(!line.includes(secret), 'Refusing to persist a login capability');
  assert.ok(!/dsh-auth-|[?&]token=/i.test(line), 'Refusing to persist authentication material');
  writeSync(logFd, line);
};
const startTicks = text => text.slice(text.lastIndexOf(')') + 2).split(' ')[19];
const fingerprints = () => [...loaded.values()].sort((a, b) => a.path.localeCompare(b.path));

function validateSnapshot(snapshot) {
  assert.ok(snapshot && Array.isArray(snapshot.items), 'Native owner snapshot is missing');
  assert.ok(typeof snapshot.orderRevision === 'string' && snapshot.orderRevision.length, 'Native owner sort revision is missing');
  assert.equal(typeof snapshot.owner?.hostId, 'string');
  assert.ok(snapshot.owner.hostId.length > 0);
  const canonical = {namespace: 'user', hostId: snapshot.owner.hostId, workspaceId: null, sessionId: null};
  assert.deepEqual(snapshot.owner, canonical, 'Native GET must select the canonical user owner');
  if (owner) assert.deepEqual(snapshot.owner, owner, 'Native owner changed');
  const ids = new Set();
  for (const item of snapshot.items) {
    for (const [key, value] of Object.entries(canonical)) assert.equal(item[key], value, 'Todo escaped its owner');
    assert.equal(typeof item.id, 'string');
    assert.ok(item.id.length > 0 && !ids.has(item.id), 'Todo identity is empty or duplicated');
    ids.add(item.id);
    assert.equal(typeof item.text, 'string');
    assert.equal(typeof item.done, 'boolean');
    assert.ok(Number.isSafeInteger(item.revision) && item.revision > 0);
    assert.ok(Number.isSafeInteger(item.createdAt) && item.createdAt >= 0);
    assert.ok(Number.isSafeInteger(item.updatedAt) && item.updatedAt >= item.createdAt);
  }
}

function watchPosts() {
  const sockets = new WeakMap();
  let nextSocket = 0;
  const requests = channel('http.server.request.start');
  const watch = ({request, response}) => {
    if (request.method !== 'POST' || request.url.split('?')[0] !== endpoint) return;
    const socket = request.socket;
    if (!sockets.has(socket)) sockets.set(socket, ++nextSocket);
    const receipt = {sequence: ++sequence, generation, method: 'POST', path: endpoint,
      phaseAtRequest: phase, startedAt: Date.now(),
      connection: {id: `${generation}:${sockets.get(socket)}`, remoteAddress: socket.remoteAddress,
        remotePort: socket.remotePort, localAddress: socket.localAddress, localPort: socket.localPort},
      // A TCP connection is not a Qt PID. The driver supplies physical-action/PID barriers.
      actor: null, attribution: 'transport-only'};
    writes.push(receipt);
    const gate = replyBarrier?.sequence === receipt.sequence ? replyBarrier : undefined;
    const incoming = [], outgoing = [];
    // Tee only reads made by the native body reader: no data listener, extra read,
    // flow-mode change, replacement response, or separate mutation service.
    const read = request.read;
    request.read = function(...args) {
      const chunk = Reflect.apply(read, this, args);
      if (chunk !== null && chunk !== undefined) incoming.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
      return chunk;
    };
    for (const method of ['write', 'end']) {
      const original = response[method];
      response[method] = function(chunk, ...args) {
        if (Buffer.isBuffer(chunk)) outgoing.push(chunk);
        else if (typeof chunk === 'string') outgoing.push(Buffer.from(chunk, typeof args[0] === 'string' ? args[0] : 'utf8'));
        else if (chunk instanceof Uint8Array) outgoing.push(Buffer.from(chunk));
        if (gate) {
          gate.forward.push(() => Reflect.apply(original, this, [chunk, ...args]));
          if (method === 'end') {
            const body = Buffer.concat(outgoing);
            const held = {sequence: receipt.sequence, http: response.statusCode, bytes: body.length, sha256: hash(body)};
            record('native-reply-held', held);
            gate.ready.resolve(held);
          }
          return method === 'write' ? true : this;
        }
        return Reflect.apply(original, this, [chunk, ...args]);
      };
    }
    let complete, finished = false;
    const completion = new Promise(resolve => { complete = resolve; });
    pending.add(completion);
    const finish = aborted => {
      if (finished) return;
      finished = true;
      try {
        receipt.http = response.statusCode;
        receipt.completedAt = Date.now();
        receipt.aborted = aborted;
        receipt.request = JSON.parse(Buffer.concat(incoming).toString('utf8'));
        let bytes = Buffer.concat(outgoing);
        const encoding = String(response.getHeader('content-encoding') ?? 'identity').toLowerCase();
        if (encoding === 'gzip') bytes = gunzipSync(bytes);
        else if (encoding === 'br') bytes = brotliDecompressSync(bytes);
        else if (encoding === 'deflate') bytes = inflateSync(bytes);
        else assert.equal(encoding, 'identity', 'Unrecognized native response encoding');
        receipt.response = JSON.parse(bytes.toString('utf8'));
        // HTTP 200 plus the native owner receipt witnesses exact-route admission;
        // a claimed owner, cookie presence, or caller-supplied actor tag does not.
        receipt.authenticated = receipt.http === 200 && typeof receipt.response.ok === 'boolean'
          && owner !== undefined && JSON.stringify(receipt.response.snapshot?.owner) === JSON.stringify(owner);
        receipt.authenticationBasis = 'native-owner-exact-route-response';
        record('post', receipt);
        assert.equal(request.url, endpoint, 'Qt must use the exact admitted todo route');
        assert.equal(aborted, false, 'Native todo response was aborted');
        assert.equal(generation, 1, 'Cold restored generation must not submit any POST');
      } catch (error) {
        observationError ??= safeMessage(error);
        record('observation-failure', {sequence: receipt.sequence, error: observationError});
      } finally {
        pending.delete(completion);
        complete();
      }
    };
    response.once('finish', () => finish(false));
    response.once('close', () => finish(!response.writableFinished));
  };
  requests.subscribe(watch);
  return () => requests.unsubscribe(watch);
}

try {
  process.umask(0o077);
  assert.equal(process.argv.length, 3, 'Use host.mjs 1, 2 (offline reconnect), or 3 (cold clients and host)');
  assert.ok([1, 2, 3].includes(generation));
  const canonicalPath = async key => {
    assert.ok(isAbsolute(env[key] ?? ''), key + ' must be absolute');
    assert.equal(await realpath(env[key]), env[key], key + ' may not escape through symlinks');
    return env[key];
  };
  const lane = await canonicalPath('M9_LANE'), source = await canonicalPath('F050_SOURCE_ROOT');
  assert.equal(source, resolve(dirname(fileURLToPath(import.meta.url)), '../../..'));
  const build = await canonicalPath('F050_BUILD_ROOT'), modules = await canonicalPath('F050_MODULES');
  assert.ok(build !== source && !inside(build, source), 'Use the separate private F050 build');
  assert.equal(modules, join(lane, 'deps/node_modules'));
  const profile = join(lane, 'profile'), root = await canonicalPath('F050_STATE');
  const evidence = await canonicalPath('F050_RUN');
  assert.equal(root, join(profile, 'f050'));
  assert.ok(inside(evidence, join(lane, 'evidence')));
  assert.equal(env.HOME, join(profile, 'home'));
  assert.equal(env.M9_TEST_HOME, env.HOME);
  assert.equal(env.DSH_HOME, join(profile, 'dsh'));
  for (const key of ['HOME', 'DSH_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR']) {
    const path = await canonicalPath(key);
    assert.ok(inside(path, profile), key + ' must be private');
    assert.equal((await stat(path)).mode & 0o077, 0, key + ' must be owner-only');
  }
  for (const kind of ['net', 'mnt', 'pid']) {
    const outer = env['F050_OUTER_' + kind.toUpperCase()];
    assert.match(outer ?? '', new RegExp('^' + kind + ':\\[\\d+\\]$'));
    assert.notEqual(await readlink('/proc/self/ns/' + kind), outer, 'Private namespace required: ' + kind);
  }
  const mounts = (await readFile('/proc/self/mountinfo', 'utf8')).trim().split('\n').map(line => {
    const [mount, fs] = line.split(' - ');
    return {path: mount.split(' ')[4], type: fs.split(' ')[0]};
  });
  const profileMount = mounts.filter(m => m.path === profile || inside(profile, m.path)).sort((a, b) => b.path.length - a.path.length)[0];
  assert.equal(profileMount?.type, 'tmpfs', 'The private profile must live on virgin tmpfs');
  const interfaces = (await readFile('/proc/net/dev', 'utf8')).trim().split('\n').slice(2).map(line => line.split(':')[0].trim());
  assert.deepEqual(interfaces, ['lo'], 'Only private loopback may be available');
  for (const key of ['GXDE_DSH_LAUNCH_URL', 'NODE_OPTIONS', 'NODE_PATH', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'])
    assert.ok(!env[key], 'Refusing inherited host environment: ' + key);
  assert.equal(await realpath(process.execPath), await realpath(join(modules, 'node/bin/node')));
  processIdentity = {pid: process.pid, startTicks: startTicks(await readFile('/proc/self/stat', 'utf8'))};
  logFd = openSync(join(evidence, `host-${generation}.jsonl`), 'wx', 0o600);
  process.once('exit', code => record('process-exit', {code, process: processIdentity, shutdownComplete, quitRequested, postCount: sequence}));

  const plugin = await canonicalPath('F050_PLUGIN');
  assert.equal(plugin, join(build, 'plugins/packages/todo/dist/index.js'));
  const candidatePlugin = {path: plugin, sha256: hash(await readFile(plugin))};
  const productPackages = createRequire(join(build, 'plugins/package.json'));
  assert.equal(await realpath(productPackages.resolve('gxde-plugin-todo')), plugin, 'Public todo package must resolve to the candidate build');
  const registration = {packageName: 'gxde-plugin-todo'};
  const sourcePackage = join(source, 'gxde-aios-plugins/packages/todo');
  for (const [key, name] of [['manifest', 'package.json'], ['patch', 'cordis.patch.yml']]) {
    const path = await realpath(productPackages.resolve('gxde-plugin-todo/' + name));
    assert.equal(path, join(build, 'plugins/packages/todo', name), 'Registration must stay inside the candidate package');
    const bytes = await readFile(path);
    assert.deepEqual(bytes, await readFile(join(sourcePackage, name)), 'Candidate registration differs from the shipped public package');
    registration[key] = {path, source: join(sourcePackage, name), sha256: hash(bytes)};
  }
  const todoDir = dirname(plugin), kitDir = join(build, 'plugins/packages/plugin-kit/dist');
  assert.equal(await realpath(kitDir), kitDir, 'The shared kit must come from this private build');
  const manifestPath = join(modules, '@deepseek-ai/dsh/package.json');
  const manifestBytes = await readFile(manifestPath), manifest = JSON.parse(manifestBytes);
  assert.equal(manifest.version, '0.2.2-rc.1', 'The native owner contract requires DSH 0.2.2-rc.1');
  const runtime = {node: process.version, executable: await realpath(process.execPath),
    dsh: {version: manifest.version, manifest: manifestPath, sha256: hash(manifestBytes)}};
  // Consume the shipped package patch; only bind its public package name to this
  // candidate. Observe the bytes actually handed to Node, not merely staged files.
  hooks = registerHooks({
    resolve(specifier, context, nextResolve) {
      const result = nextResolve(specifier === 'gxde-plugin-todo' ? pathToFileURL(plugin).href : specifier, context);
      if (specifier.startsWith('@gxde-aios/plugin-kit'))
        assert.ok(result.url.startsWith(pathToFileURL(kitDir + sep).href), 'Todo loaded a kit outside the private build');
      return result;
    },
    load(url, context, nextLoad) {
      const result = nextLoad(url, context);
      if (url.startsWith('file:')) {
        const path = fileURLToPath(url);
        if (inside(path, todoDir) || inside(path, kitDir)) {
          assert.ok(result.source !== null && result.source !== undefined, 'Loaded product module has no observable source');
          const bytes = Buffer.isBuffer(result.source) ? result.source : Buffer.from(result.source);
          loaded.set(path, {path, sha256: hash(bytes), bytes: bytes.length});
        }
      }
      return result;
    },
  });
  const packages = createRequire(join(modules, '../package.json'));
  const load = async name => {
    const path = await realpath(packages.resolve(name));
    assert.ok(inside(path, modules), 'Native runtime imports must use staged offline dependencies');
    return import(pathToFileURL(path).href);
  };
  const statePath = join(env.DSH_HOME, 'gxde/todo/state.json');
  const diskSnapshot = async () => {
    let bytes;
    try { bytes = await readFile(statePath); }
    catch (error) {
      if (error.code !== 'ENOENT') throw error;
      return {path: statePath, items: [], sha256: null};
    }
    const state = JSON.parse(bytes);
    assert.equal(state.version, 1);
    assert.ok(Array.isArray(state.users));
    for (const key of ['agents', 'links', 'imports']) assert.deepEqual(state[key], [], 'F050 must not seed another todo namespace');
    return {path: statePath, items: state.users, sha256: hash(bytes)};
  };
  const identityPath = join(root, 'authority.json');
  if (generation === 1) {
    assert.deepEqual(await readdir(env.DSH_HOME), [], 'Generation 1 requires a virgin DSH_HOME');
    assert.deepEqual(await diskSnapshot(), {path: statePath, items: [], sha256: null});
  } else {
    identity = JSON.parse(await readFile(identityPath, 'utf8'));
    assert.equal(identity.run, evidence);
    assert.equal(identity.source, source);
    assert.equal(identity.build, build);
    assert.deepEqual(identity.runtime, runtime);
    assert.deepEqual(identity.registration, registration, 'Cold host changed the shipped package registration');
    const records = (await readFile(join(evidence, `host-${generation - 1}.jsonl`), 'utf8')).trim().split('\n').map(line => JSON.parse(line));
    const exited = records.findLast(entry => entry.kind === 'process-exit');
    assert.ok(exited?.code === 0 && exited.shutdownComplete && exited.quitRequested, 'Original host must have exited normally');
    const priorProcess = records.findLast(entry => entry.kind === 'ready').process;
    assert.deepEqual(exited.process, priorProcess);
    try {
      const live = await readFile(`/proc/${priorProcess.pid}/stat`, 'utf8');
      assert.notEqual(startTicks(live), priorProcess.startTicks, 'Previous host process is still alive');
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
    previous = records.findLast(entry => entry.kind === 'final-observation');
    assert.ok(previous && previous.pid === priorProcess.pid, 'Original durable final observation is missing');
    assert.deepEqual(await diskSnapshot(), previous.disk, 'Database changed between host processes');
    record('original-process-exit', {process: exited.process, code: exited.code, diskSha256: previous.disk.sha256});
  }
  process.chdir(env.HOME);
  env.DSH_TELEMETRY_DISABLED = '1';
  env.OTEL_SDK_DISABLED = 'true';
  env.CHOKIDAR_USEPOLLING = 'true';
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'workspace-changes', 'tool-working-directory',
    'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
  const overlay = join(root, 'host.patch.json');
  const patches = [...disabled.map(id => ({id, disabled: true})),
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}}];
  if (generation === 1) await writeFile(overlay, JSON.stringify(patches), {flag: 'wx', mode: 0o600});
  else assert.deepEqual(JSON.parse(await readFile(overlay, 'utf8')), patches, 'Cold boot must use the same native profile');
  unwatch = watchPosts();
  const [{runProfile}, {loadLayeredEnv}] = await Promise.all([
    load('@deepseek-ai/dsh/profile-boot'), load('@deepseek-ai/dsh-app-boot'),
  ]);
  phase = generation === 1 ? 'boot' : 'cold-boot';
  host = await runProfile({profile: 'web', environment: loadLayeredEnv('todo-session-authority', root),
    patchFiles: [overlay, registration.patch.path], args: ['--no-open', '--host', '127.0.0.1', '--port', String(identity?.port ?? 0)]});
  assert.ok(loaded.has(plugin), 'The compiled F050 plugin was not loaded');
  assert.equal(loaded.get(plugin).sha256, candidatePlugin.sha256, 'Native host did not load the designated candidate plugin bytes');
  assert.ok([...loaded.keys()].some(path => inside(path, kitDir)), 'The compiled shared kit was not loaded');
  const url = new URL(host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl()));
  secrets.add(url.href);
  for (const [key, value] of url.searchParams) if (/token|auth|key|capability/i.test(key) && value) secrets.add(value);
  assert.equal(url.protocol, 'http:');
  assert.equal(url.hostname, '127.0.0.1');
  assert.ok(Number(url.port) > 0);
  origin = url.origin;
  if (identity) {
    assert.equal(origin, identity.origin, 'Cold host changed the native origin');
    assert.equal(Number(url.port), identity.port);
    assert.deepEqual(fingerprints(), identity.modules, 'Cold host loaded different product modules');
  }
  const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
  assert.ok([302, 303].includes(login.status) && cookie, 'Native authentication did not issue the owner cookie');
  secrets.add(cookie);
  secrets.add(cookie.slice(cookie.indexOf('=') + 1));
  await login.body?.cancel();
  // The only fixture writes are creation/renaming of two real native sessions.
  // User Todo mutations are exclusively physical Qt actions; after setup even
  // native session access is limited to official list/events reads.
  let setupSessions = generation === 1;
  const sessionRPC = async (method, args) => {
    const allowed = ['session/list', 'session/events'];
    if (setupSessions) allowed.push('session/create', 'session/rename');
    assert.ok(allowed.includes(method), 'Not an allowed native session operation');
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, origin), {
      method: 'POST', redirect: 'manual', signal: AbortSignal.timeout(8000),
      headers: {cookie, 'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({type: 'client-request', rpcId, method, payload: {args}}),
    });
    assert.equal(response.status, 200, 'Authenticated native session RPC failed');
    const value = await response.json();
    assert.equal(value.rpcId, rpcId);
    assert.equal(value.result?.ok, true, `Official native ${method} refused: ${safeMessage(value.result?.error?.code ?? 'unknown')}`);
    return value.result.value;
  };
  const inventory = async () => {
    const value = await sessionRPC('session/list', {_request: {}});
    return value.items.map(row => row.sessionId);
  };
  if (setupSessions) {
    assert.deepEqual(await inventory(), [], 'Native sessions must be virgin');
    const cwd = join(root, 'session-work');
    await mkdir(cwd, {mode: 0o700});
    for (const title of ['Todo authority chat Amber', 'Todo authority chat Cedar']) {
      const created = await sessionRPC('session/create', {request: {cwd}});
      await sessionRPC('session/rename', {request: {sessionId: created.sessionId, title}});
    }
    setupSessions = false;
  }
  const sessionWitness = async () => {
    const ids = await inventory();
    assert.equal(ids.length, 2, 'The two actual named native sessions must survive');
    assert.notEqual(ids[0], ids[1]);
    const observed = await Promise.all(ids.map(async sessionId => {
      const page = await sessionRPC('session/events', {request: {address: {kind: 'session', sessionId}, maxMessages: 200}});
      assert.equal(page.hasMore, false, 'Incomplete native session history');
      assert.ok(page.records.every(record => record.type === 'event'));
      const events = page.records.map(record => record.event);
      assert.ok(events.every(event => event.type !== 'todo/write'), 'User Todo leaked into native agent tasks');
      const title = events.findLast(event => event.type === 'session/title')?.data?.title;
      assert.equal(typeof title, 'string', 'Native history did not contain a session/title event');
      return {sessionId, title, recordCount: events.length, historySha256: hash(JSON.stringify(events)), todoWriteEvents: 0};
    }));
    observed.sort((a, b) => a.title.localeCompare(b.title));
    assert.deepEqual(observed.map(row => row.title), ['Todo authority chat Amber', 'Todo authority chat Cedar']);
    return observed;
  };
  const nativeSessions = await sessionWitness();
  if (identity) assert.deepEqual(nativeSessions, identity.nativeSessions, 'Restart changed native session identities/history');
  const anonymous = await fetch(new URL(endpoint, origin), {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const unauthenticatedStatus = anonymous.status;
  await anonymous.body?.cancel();
  assert.ok([401, 403, 302, 303].includes(unauthenticatedStatus), 'Todo route must not admit an unauthenticated request');
  record('native-sessions', {sessions: nativeSessions, unauthenticatedStatus,
    source: 'official authenticated session/list and session/events; no synthetic events or task ledger'});
  const observe = async kind => {
    await Promise.all(pending);
    assert.equal(observationError, undefined, observationError);
    const barrier = sequence;
    const response = await fetch(new URL(endpoint, origin), {
      headers: {cookie}, redirect: 'manual', signal: AbortSignal.timeout(5000),
    });
    assert.equal(response.status, 200, 'Authenticated native owner GET failed');
    const value = await response.json();
    assert.equal(value.ok, true, 'Native owner GET refused');
    validateSnapshot(value.snapshot);
    const disk = await diskSnapshot();
    // The driver stops physical actions for a checkpoint. Do not retry or choose
    // a convenient revision if a GUI writes across its GET/disk observation barrier.
    assert.ok(sequence === barrier && pending.size === 0, 'A POST crossed the observation barrier');
    assert.equal(observationError, undefined, observationError);
    assert.deepEqual(disk.items, value.snapshot.items, 'Native GET and durable owner rows disagree');
    if (generation > 1) {
      assert.equal(sequence, 0, 'Cold restored generation must remain read-only');
      assert.deepEqual(value.snapshot, previous.snapshot, 'Cold restored state changed');
      assert.deepEqual(disk, previous.disk, 'Cold boot rewrote or seeded the database');
    }
    const sessions = await sessionWitness();
    assert.deepEqual(sessions, nativeSessions, 'User Todo action changed a native session history');
    assert.ok(sequence === barrier && pending.size === 0, 'A POST crossed the native session observation barrier');
    assert.equal(observationError, undefined, observationError);
    const result = {pid: process.pid, origin, snapshot: value.snapshot, writes, disk, sessions,
      observer: {method: 'GET', path: endpoint, http: response.status, authenticated: true},
      postCount: sequence, pendingPosts: pending.size};
    record(kind, result);
    return result;
  };
  const initial = await observe('initial-observation');
  owner = initial.snapshot.owner;
  assert.equal(sequence, 0, 'Host startup must never seed todos');
  if (generation === 1) {
    assert.deepEqual(initial.snapshot.items, []);
    assert.deepEqual(initial.disk.items, [], 'Native boot may initialize sort metadata, never user rows');
    identity = {run: evidence, source, build, origin, port: Number(url.port), owner,
      process: processIdentity, runtime, registration, modules: fingerprints(), nativeSessions};
    await writeFile(identityPath, JSON.stringify(identity), {flag: 'wx', mode: 0o600});
  } else assert.deepEqual(owner, identity.owner, 'Cold reopen changed the logical tenant');
  phase = 'ready';
  record('ready', {origin, owner, process: processIdentity, runtime, registration, plugin: candidatePlugin, modules: fingerprints(),
    initialPortWasDynamic: generation === 1, postCount: sequence});
  send({ready: true, url: url.href, pid: process.pid, origin, owner, generation, registration, plugin: candidatePlugin, sessions: nativeSessions});
  input = createInterface({input: process.stdin, crlfDelay: Infinity});
  for await (const line of input) {
    const command = JSON.parse(line);
    if (command.op === 'hold-next-reply') {
      assert.equal(generation, 1);
      assert.ok(!replyBarrier && pending.size === 0);
      replyBarrier = {sequence: sequence + 1, ready: Promise.withResolvers(), forward: []};
      send({armed: replyBarrier.sequence});
      continue;
    }
    if (command.op === 'wait-held-reply' || command.op === 'release-held-reply') {
      assert.ok(replyBarrier && command.sequence === replyBarrier.sequence);
      const held = await replyBarrier.ready.promise;
      if (command.op === 'wait-held-reply') {
        send({held, disk: await diskSnapshot()});
      } else {
        const callbacks = replyBarrier.forward;
        replyBarrier = undefined;
        record('native-reply-released', held);
        for (const forward of callbacks) forward();
        send({released: held});
      }
      continue;
    }
    if (command.op === 'quit') {
      quitRequested = true;
      phase = 'shutdown';
      const final = await observe('final-observation');
      await host.shutdown.shutdown(0);
      host = undefined;
      assert.equal(pending.size, 0, 'A native POST remained during shutdown');
      assert.equal(sequence, final.postCount, 'A POST crossed the shutdown observation barrier');
      assert.equal(observationError, undefined, observationError);
      if (generation > 1) assert.equal(sequence, 0);
      shutdownComplete = true;
      record('shutdown-complete', {postCount: sequence});
      send({bye: true});
      break;
    }
    assert.equal(command.op, 'observe', 'Unknown observer command');
    assert.equal(typeof command.phase, 'string');
    phase = command.phase;
    send(await observe('observation'));
  }
  assert.ok(quitRequested, 'Host input closed without an orderly quit');
} catch (error) {
  process.exitCode = 2;
  const failure = {phase, error: {name: error.name, code: error.code ?? null, message: safeMessage(error)}};
  if (logFd !== undefined) record('failure', failure);
  send({ready: false, ...failure});
} finally {
  input?.close();
  try { await host?.shutdown.shutdown(process.exitCode ?? 2); }
  catch (error) {
    process.exitCode = 2;
    if (logFd !== undefined) record('shutdown-failure', {error: safeMessage(error)});
  }
  unwatch?.();
  hooks?.deregister();
}
