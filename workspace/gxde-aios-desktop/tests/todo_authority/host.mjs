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
const writes = [], gets = [], pending = new Set(), pendingReplies = new Set(), pendingGets = new Set(), loaded = new Map();
const observerReads = new Map(), getCounts = {client: 0, observer: 0, probe: 0};
let processIdentity, sequence = 0, getSequence = 0, droppedReplySequence;
let intentionalAbortCount = 0, unexpectedAbortCount = 0, extraResponseWrites = 0;
// Private stdin-only barrier: hold one native response, never the mutation itself.
let replyBarrier;
const record = (kind, fields = {}) => {
  const line = JSON.stringify({kind, generation, pid: process.pid, phase, ...fields}) + '\n';
  for (const secret of secrets) assert.ok(!line.includes(secret), 'Refusing to persist a login capability');
  assert.ok(!/dsh-auth-|[?&]token=/i.test(line), 'Refusing to persist authentication material');
  writeSync(logFd, line);
};
const observationFailure = (error, fields = {}) => {
  const message = safeMessage(error);
  observationError ??= message;
  record('observation-failure', {...fields, error: message});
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

// The marker identifies only this observer's GET, not a client identity or capability.
// It is consumed once in memory and never appears in evidence or the native route.
const todoGet = async (source, options) => {
  const marker = randomUUID(), observation = {source, seen: false};
  observerReads.set(marker, observation);
  try {
    const response = await fetch(new URL(endpoint, origin), {
      ...options, headers: {...options.headers, 'X-Gxde-Todo-Observer': marker},
    });
    assert.equal(observation.seen, true, 'Observer GET escaped the native transport ledger');
    return response;
  } finally { observerReads.delete(marker); }
};

function watchPosts() {
  const sockets = new WeakMap();
  let nextSocket = 0;
  const requests = channel('http.server.request.start');
  const watch = ({request, response}) => {
    if (!['GET', 'POST'].includes(request.method) || request.url.split('?')[0] !== endpoint) return;
    const socket = request.socket;
    if (!sockets.has(socket)) sockets.set(socket, ++nextSocket);
    const connection = {id: `${generation}:${sockets.get(socket)}`, remoteAddress: socket.remoteAddress,
      remotePort: socket.remotePort, localAddress: socket.localAddress, localPort: socket.localPort};
    if (request.method === 'GET') {
      const marker = request.headers['x-gxde-todo-observer'], observation = observerReads.get(marker);
      const source = observation?.source ?? 'client';
      if (observation) {
        observation.seen = true;
        observerReads.delete(marker);
      }
      const receipt = {sequence: ++getSequence, generation, method: 'GET', path: endpoint, source,
        phaseAtRequest: phase, startedAt: Date.now(), connection, actor: null,
        attribution: source === 'client' ? 'transport-only' : 'private-observer-marker'};
      gets.push(receipt);
      ++getCounts[source];
      if (marker !== undefined && !observation)
        observationFailure(new Error('Unrecognized or reused observer GET marker'), {getSequence: receipt.sequence});
      let complete, finished = false;
      const completion = new Promise(resolve => { complete = resolve; });
      pendingGets.add(completion);
      const finish = aborted => {
        if (finished) return;
        finished = true;
        receipt.http = response.statusCode;
        receipt.completedAt = Date.now();
        receipt.aborted = aborted;
        if (aborted) ++unexpectedAbortCount;
        try {
          record('get', receipt);
          assert.equal(request.url, endpoint, 'Todo GET must use the exact admitted route');
          assert.equal(aborted, false, 'Native Todo GET was aborted');
        } catch (error) { observationFailure(error, {getSequence: receipt.sequence}); }
        finally {
          pendingGets.delete(completion);
          complete();
        }
      };
      response.once('finish', () => finish(false));
      response.once('close', () => finish(!response.writableFinished));
      return;
    }
    const receipt = {sequence: ++sequence, generation, method: 'POST', path: endpoint,
      phaseAtRequest: phase, startedAt: Date.now(), connection,
      // A TCP connection is not a Qt PID. The driver supplies physical-action/PID barriers.
      actor: null, attribution: 'transport-only', authenticated: false, nativeAccepted: false};
    writes.push(receipt);
    const gate = replyBarrier?.sequence === receipt.sequence ? replyBarrier : undefined;
    if (replyBarrier && !gate)
      observationFailure(new Error('An extra POST crossed the held response barrier'), {sequence: receipt.sequence, heldSequence: replyBarrier.sequence});
    const startBytes = socket.bytesWritten, incoming = [], outgoing = [];
    receipt.delivery = {state: gate ? 'held' : 'pending', bytes: 0, finished: false, intentionalAbort: false};
    let complete, completeNative, finished = false, captured = false;
    const completion = new Promise(resolve => { complete = resolve; });
    const nativeCompletion = new Promise(resolve => { completeNative = resolve; });
    pending.add(nativeCompletion);
    pendingReplies.add(completion);
    if (gate) Object.assign(gate, {request, response, socket, startBytes, receipt, completion});
    // Tee only reads made by the native body reader: no data listener, extra read,
    // flow-mode change, replacement response, or separate mutation service.
    const read = request.read;
    request.read = function(...args) {
      const chunk = Reflect.apply(read, this, args);
      if (chunk !== null && chunk !== undefined) incoming.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
      return chunk;
    };
    const captureNative = ended => {
      captured = true;
      receipt.http = response.statusCode;
      receipt.nativeEnded = ended;
      receipt.nativeCompletedAt = ended ? Date.now() : null;
      const body = Buffer.concat(outgoing), requestBody = Buffer.concat(incoming);
      receipt.bytes = body.length;
      receipt.sha256 = hash(body);
      receipt.requestSha256 = hash(requestBody);
      try {
        receipt.request = JSON.parse(requestBody.toString('utf8'));
        let bytes = body;
        const encoding = String(response.getHeader('content-encoding') ?? 'identity').toLowerCase();
        if (encoding === 'gzip') bytes = gunzipSync(bytes);
        else if (encoding === 'br') bytes = brotliDecompressSync(bytes);
        else if (encoding === 'deflate') bytes = inflateSync(bytes);
        else assert.equal(encoding, 'identity', 'Unrecognized native response encoding');
        receipt.response = JSON.parse(bytes.toString('utf8'));
        // Native admission and mutation acceptance are not delivery to Qt. In
        // particular a held, accepted response has not written a success byte.
        receipt.authenticated = receipt.http === 200 && typeof receipt.response.ok === 'boolean'
          && owner !== undefined && JSON.stringify(receipt.response.snapshot?.owner) === JSON.stringify(owner);
        receipt.authenticationBasis = 'native-owner-exact-route-response';
        receipt.nativeAccepted = ended && receipt.authenticated && receipt.response.ok === true;
      } catch (error) { observationFailure(error, {sequence: receipt.sequence}); }
      finally {
        incoming.length = outgoing.length = 0;
        pending.delete(nativeCompletion);
        completeNative();
      }
    };
    for (const method of ['write', 'end', 'flushHeaders', 'writeContinue', 'writeProcessing', 'writeEarlyHints']) {
      const original = response[method];
      response[method] = function(...args) {
        if (captured) {
          ++extraResponseWrites;
          record('native-reply-extra-write', {sequence: receipt.sequence, method});
          observationFailure(new Error('Native response wrote again after end'), {sequence: receipt.sequence, method});
        }
        if (method === 'write' || method === 'end') {
          const chunk = args[0];
          if (Buffer.isBuffer(chunk)) outgoing.push(chunk);
          else if (typeof chunk === 'string') outgoing.push(Buffer.from(chunk, typeof args[1] === 'string' ? args[1] : 'utf8'));
          else if (chunk instanceof Uint8Array) outgoing.push(Buffer.from(chunk));
          if (method === 'end' && !captured) captureNative(true);
        }
        if (gate?.mode === 'holding') {
          gate.forward.push(() => Reflect.apply(original, this, args));
          if (method === 'end' && !gate.held) {
            receipt.delivery.bytes = socket.bytesWritten - startBytes;
            gate.held = {...receipt, delivery: {...receipt.delivery}};
            record('native-reply-held', gate.held);
            if (receipt.delivery.bytes !== 0)
              observationFailure(new Error('Held native response already wrote to its Qt connection'), {sequence: receipt.sequence});
            gate.ready.resolve(gate.held);
          }
          return method === 'write' ? true : method === 'end' ? this : undefined;
        }
        return Reflect.apply(original, this, args);
      };
    }
    const finish = aborted => {
      if (finished) return;
      finished = true;
      if (!captured) captureNative(false);
      const bytes = socket.bytesWritten - startBytes;
      const intentionalAbort = aborted && gate?.dropRequested === true
        && droppedReplySequence === receipt.sequence && gate.response === response && gate.socket === socket
        && receipt.nativeAccepted && bytes === 0 && !response.writableFinished;
      receipt.completedAt = Date.now();
      receipt.aborted = aborted;
      // "delivered" witnesses socket finish, not a claim that Qt read the receipt.
      receipt.delivery = {state: intentionalAbort ? 'dropped' : aborted ? 'aborted' : 'delivered',
        bytes, finished: response.writableFinished, intentionalAbort};
      if (aborted) {
        if (intentionalAbort) ++intentionalAbortCount;
        else ++unexpectedAbortCount;
      }
      try {
        record('post', receipt);
        if (aborted) record('native-reply-aborted', {sequence: receipt.sequence, connection, ...receipt.delivery});
        assert.equal(request.url, endpoint, 'Qt must use the exact admitted todo route');
        assert.ok(!aborted || intentionalAbort, 'Native todo response was unexpectedly aborted');
        assert.ok(!gate?.dropRequested || intentionalAbort, 'The designated dropped response unexpectedly finished');
        assert.equal(receipt.nativeEnded, true, 'Native response ended without a complete native receipt');
        assert.equal(generation, 1, 'Cold restored generation must not submit any POST');
      } catch (error) { observationFailure(error, {sequence: receipt.sequence}); }
      finally {
        gate?.ready.resolve(gate.held ?? {...receipt, delivery: {...receipt.delivery}});
        pendingReplies.delete(completion);
        complete();
      }
    };
    request.once('aborted', () => observationFailure(new Error('Native Todo POST request was aborted'), {sequence: receipt.sequence}));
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
  process.once('exit', code => record('process-exit', {code, process: processIdentity, shutdownComplete, quitRequested,
    postCount: sequence, clientGetCount: getCounts.client, observerGetCount: getCounts.observer, probeGetCount: getCounts.probe,
    intentionalAbortCount, unexpectedAbortCount, extraResponseWrites}));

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
  const anonymous = await todoGet('probe', {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const unauthenticatedStatus = anonymous.status;
  await anonymous.body?.cancel();
  assert.ok([401, 403, 302, 303].includes(unauthenticatedStatus), 'Todo route must not admit an unauthenticated request');
  record('native-sessions', {sessions: nativeSessions, unauthenticatedStatus,
    source: 'official authenticated session/list and session/events; no synthetic events or task ledger'});
  const observe = async kind => {
    await Promise.all(pending);
    // A complete native receipt may be deliberately withheld from Qt. Wait for
    // every other reply, but do not release this one to perform a read-only GET.
    const heldCompletion = replyBarrier?.mode === 'holding' && replyBarrier.held ? replyBarrier.completion : undefined;
    await Promise.all([...pendingReplies].filter(completion => completion !== heldCompletion));
    await Promise.all(pendingGets);
    assert.equal(observationError, undefined, observationError);
    const barrier = sequence;
    const response = await todoGet('observer', {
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
    while (pendingGets.size) await Promise.all(pendingGets);
    assert.ok(sequence === barrier && pending.size === 0, 'A POST crossed the native session observation barrier');
    assert.equal(observationError, undefined, observationError);
    const result = {pid: process.pid, origin, snapshot: value.snapshot, writes, disk, sessions,
      observer: {method: 'GET', path: endpoint, http: response.status, authenticated: true},
      postCount: sequence, pendingPosts: pending.size, pendingReplies: pendingReplies.size, gets, pendingGets: pendingGets.size,
      clientGetCount: getCounts.client, observerGetCount: getCounts.observer, probeGetCount: getCounts.probe,
      droppedReplySequence: droppedReplySequence ?? null, intentionalAbortCount, unexpectedAbortCount, extraResponseWrites};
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
      assert.ok(!replyBarrier && pending.size === 0 && pendingReplies.size === 0);
      const nextSequence = sequence + 1, beforeDisk = await diskSnapshot();
      assert.ok(sequence + 1 === nextSequence && pending.size === 0 && pendingReplies.size === 0, 'A POST crossed reply gate arming');
      replyBarrier = {sequence: nextSequence, mode: 'holding', beforeDisk, ready: Promise.withResolvers(), forward: []};
      record('native-reply-armed', {sequence: nextSequence, beforeDiskSha256: beforeDisk.sha256});
      send({armed: replyBarrier.sequence});
      continue;
    }
    if (['wait-held-reply', 'release-held-reply', 'drop-held-reply'].includes(command.op)) {
      const gate = replyBarrier;
      assert.ok(gate && command.sequence === gate.sequence);
      const held = await gate.ready.promise;
      assert.equal(observationError, undefined, observationError);
      if (command.op === 'wait-held-reply') {
        send({held, disk: await diskSnapshot()});
      } else if (command.op === 'release-held-reply') {
        const callbacks = gate.forward;
        gate.forward = [];
        gate.mode = 'released';
        replyBarrier = undefined;
        record('native-reply-released', held);
        for (const forward of callbacks) forward();
        send({released: held});
      } else {
        assert.equal(generation, 1);
        assert.equal(droppedReplySequence, undefined, 'The acknowledgement-loss fault is one-shot');
        assert.equal(sequence, gate.sequence, 'Another POST crossed the held native response');
        assert.equal(pending.size, 0, 'Native mutation must have finished before dropping its reply');
        assert.ok(pendingReplies.size === 1 && pendingReplies.has(gate.completion), 'Only the designated native reply may be pending');
        assert.equal(held.nativeAccepted, true, 'Only a native accepted response may be dropped');
        assert.equal(held.request.op, 'add', 'Acknowledgement loss must bind to the original add');
        assert.deepEqual(held.request.owner, owner, 'Original POST did not claim the native owner');
        assert.equal(typeof held.request.text, 'string');
        validateSnapshot(held.response.snapshot);
        const beforeIds = new Set(gate.beforeDisk.items.map(row => row.id));
        const added = held.response.snapshot.items.filter(row => !beforeIds.has(row.id));
        assert.equal(added.length, 1, 'Native add did not produce exactly one new identity');
        const row = added[0];
        assert.equal(row.text, held.request.text.trim(), 'Accepted row differs from the original sent text');
        assert.equal(row.done, false);
        assert.equal(row.revision, 1);
        assert.deepEqual(held.response.snapshot.items.filter(item => item.id !== row.id), gate.beforeDisk.items,
          'Native add changed a pre-existing Todo');
        // This fresh disk read is independent of the response body and of any
        // earlier wait-held-reply read. No observer GET or POST runs to repair it.
        const disk = await diskSnapshot();
        assert.deepEqual(disk.items, held.response.snapshot.items, 'Accepted add was not durably committed before acknowledgement loss');
        assert.ok(disk.sha256 && disk.sha256 !== gate.beforeDisk.sha256, 'Native add did not change durable storage');
        assert.equal(observationError, undefined, observationError);
        assert.ok(sequence === gate.sequence && pending.size === 0 && pendingReplies.size === 1
          && pendingReplies.has(gate.completion), 'A POST crossed the pre-drop disk witness');
        assert.equal(gate.request.url, endpoint, 'Drop requires the exact admitted Todo route');
        assert.equal(gate.request.complete, true, 'Original POST body is incomplete');
        assert.equal(gate.request.socket, gate.socket);
        assert.equal(gate.response.socket, gate.socket, 'Drop target is no longer the original Qt connection');
        assert.equal(gate.socket.destroyed, false);
        assert.equal(gate.response.writableEnded, false);
        assert.equal(gate.response.writableFinished, false);
        assert.equal(gate.socket.bytesWritten - gate.startBytes, 0, 'A success byte escaped before the drop');
        const binding = {sequence: gate.sequence, connection: held.connection, owner, id: row.id,
          requestSha256: held.requestSha256, replySha256: held.sha256, diskSha256: disk.sha256,
          unchangedIds: gate.beforeDisk.items.map(item => item.id), bytes: 0};
        record('native-reply-drop-authorized', binding);
        gate.dropRequested = true;
        gate.mode = 'dropped';
        droppedReplySequence = gate.sequence;
        gate.forward.length = 0;
        gate.response.destroy();
        await gate.completion;
        assert.equal(observationError, undefined, observationError);
        assert.deepEqual(gate.receipt.delivery, {state: 'dropped', bytes: 0, finished: false, intentionalAbort: true});
        assert.equal(intentionalAbortCount, 1, 'Exactly one intentional native response abort is allowed');
        const dropped = {...held, owner, id: row.id, diskSha256: disk.sha256,
          completedAt: gate.receipt.completedAt, aborted: gate.receipt.aborted, delivery: {...gate.receipt.delivery}};
        replyBarrier = undefined;
        record('native-reply-dropped', dropped);
        send({dropped, disk});
      }
      continue;
    }
    if (command.op === 'quit') {
      assert.ok(!replyBarrier, 'Release or drop the held reply before orderly shutdown');
      quitRequested = true;
      phase = 'shutdown';
      const final = await observe('final-observation');
      await host.shutdown.shutdown(0);
      host = undefined;
      assert.equal(pending.size, 0, 'A native POST remained during shutdown');
      assert.equal(pendingReplies.size, 0, 'A native reply remained during shutdown');
      assert.equal(pendingGets.size, 0, 'A native Todo GET remained during shutdown');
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
  if (replyBarrier?.response) {
    // Failure disposal never releases held success bytes or blesses another abort.
    replyBarrier.forward.length = 0;
    replyBarrier.mode = 'disposed';
    replyBarrier.response.destroy();
    await replyBarrier.completion;
  }
  try { await host?.shutdown.shutdown(process.exitCode ?? 2); }
  catch (error) {
    process.exitCode = 2;
    if (logFd !== undefined) record('shutdown-failure', {error: safeMessage(error)});
  }
  unwatch?.();
  hooks?.deregister();
}
