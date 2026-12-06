// Stock-host witness: only owner lifecycle operations and private transport faults; never invoke a panel handler.
import assert from 'node:assert/strict';
import { channel } from 'node:diagnostics_channel';
import { createHash } from 'node:crypto';
import { appendFileSync, closeSync, existsSync, lstatSync, mkdirSync, openSync,
  readdirSync, readFileSync, readlinkSync, realpathSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { gunzipSync } from 'node:zlib';

const schemaVersion = 1;
const packageName = 'gxde-plugin-workspace';
const panelId = 'session-pin';
const contributionsPath = '/dsh-go/v1/contributions';
const panelPath = `/dsh-go/v1/views/${packageName}/${panelId}`;
const invokePath = '/dsh-go/v1/invoke';
const sessionTitle = 'W4 action subject';
const controlTitle = 'W4 untouched session';
const output = process.stdout.write.bind(process.stdout);
const errorOutput = process.stderr.write.bind(process.stderr);
const stopped = Promise.withResolvers();
const descriptors = [];
const counters = {
  originalActionCount: 0, successfulActionResponses: 0, pinTransitions: 0,
  controlPinTransitions: 0, authenticatedRequests: 0, unauthenticatedRequests: 0,
  otherRequests: 0, pendingPluginRequests: 0, modelRequests: 0, userMessages: 0,
  withheldActionResponses: 0,
};
let host, input, offRequests, lifecycle, readyPath, registry, selectedId, controlId;
let stage = 'arguments', stopReason, sequence = 0, shutdownReturned = false;
const stop = reason => { stopReason ??= reason; stopped.resolve(); };

// Stock diagnostics can contain launch credentials, paths, and account data. Do
// not retain them at all, even transiently in a line-oriented receipt. Only the
// fixed supervisor messages below use the original stdout/stderr functions.
for (const stream of [process.stdout, process.stderr]) {
  stream.write = function (_chunk, encoding, callback) {
    const done = typeof encoding === 'function' ? encoding : callback;
    if (typeof done === 'function') queueMicrotask(done);
    return true;
  };
}

function inside(parent, path) {
  const tail = relative(parent, path);
  return tail !== '' && tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail);
}
function privateDirectory(path) {
  if (!existsSync(path)) mkdirSync(path, { mode: 0o700 });
  const info = lstatSync(path);
  assert.equal(realpathSync(path), path, 'Canonical private directory required');
  assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077),
    'Owner-only directory required');
  assert.equal(readdirSync(path).length, 0, 'Fresh private directory required');
}
function jsonFile(path, value) {
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
}
function journal(path, wire = false) {
  const fd = openSync(path, 'wx', 0o600);
  descriptors.push(fd);
  return row => appendFileSync(fd, JSON.stringify({ schemaVersion, at: Date.now(),
    ...(wire ? { sequence: ++sequence } : {}), ...row }) + '\n');
}
function sessionRole(id) {
  if (id === undefined || id === null || id === '') return null;
  return id === selectedId ? 'selected' : id === controlId ? 'control' : 'other';
}
function authority() {
  // The official getter returns the durable registry projection. Never call a
  // pin/unpin method here or read/write its persistence files as a substitute.
  const pinned = registry.pinnedSessionIds;
  const archived = registry.archivedSessionIds;
  return {
    pinnedSessionIds: pinned.map(sessionRole),
    selectedPinned: pinned.includes(selectedId), controlPinned: pinned.includes(controlId),
    selectedArchived: archived.includes(selectedId), controlArchived: archived.includes(controlId),
  };
}
function safeIssues(issues) {
  assert.ok(Array.isArray(issues));
  const codes = new Set(['bad-effect', 'bad-request', 'invalid-view', 'no-handler', 'too-many',
    'too-long', 'unsupported', 'unsupported-version', 'needs-app', 'plugin-error', 'timeout']);
  return issues.map(issue => ({ code: codes.has(issue.code) ? issue.code : 'other',
    severity: ['warn', 'error'].includes(issue.severity) ? issue.severity : 'other' }));
}
function safePanel(item) {
  return { id: item.id, title: item.title, placement: item.placement,
    ...(typeof item.ready === 'boolean' ? { ready: item.ready } : {}),
    ...(typeof item.live === 'boolean' ? { live: item.live } : {}) };
}
function safeView(node, depth = 0) {
  assert.ok(node && typeof node === 'object' && depth < 16);
  if (node.type === 'stack') {
    assert.ok(Array.isArray(node.children) && node.children.length <= 32);
    return { type: node.type, children: node.children.map(child => safeView(child, depth + 1)) };
  }
  if (node.type === 'text') {
    assert.ok(['当前会话未置顶', '当前会话已置顶', '请选择未归档的工作区会话。'].includes(node.text));
    return { type: node.type, text: node.text };
  }
  assert.equal(node.type, 'actions');
  assert.ok(Array.isArray(node.items) && node.items.length <= 8);
  return { type: node.type, items: node.items.map(item => {
    assert.ok(['置顶此会话', '取消置顶'].includes(item.label));
    assert.ok(['pin-session', 'unpin-session'].includes(item.action?.id));
    return { label: item.label, action: { id: item.action.id } };
  }) };
}
function safeQuery(url) {
  const query = {};
  const patterns = {
    v: /^\d+(,\d+)*$/, app: /^\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?$/,
    locale: /^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{2,8})*$/,
    surfaces: /^[a-z.]+(?:,[a-z.]+)*$/, components: /^[a-z.-]+(?:,[a-z.-]+)*$/,
    features: /^[a-z.-]+(?:,[a-z.-]+)*$/,
  };
  for (const [key, pattern] of Object.entries(patterns)) {
    const value = url.searchParams.get(key);
    if (value !== null) query[key] = value.length <= 2048 && pattern.test(value) ? value : '[omitted]';
  }
  if (url.searchParams.has('sessionId')) query.sessionId = sessionRole(url.searchParams.get('sessionId'));
  return query;
}
function boundedBody(limit) {
  let chunks = [], size = 0, overflow = false;
  return {
    take(chunk, encoding) {
      if (chunk === undefined || chunk === null || typeof chunk === 'function' || overflow) return;
      const bytes = typeof chunk === 'string'
        ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
      size += bytes.byteLength;
      if (size > limit) { overflow = true; chunks = []; }
      else chunks.push(bytes);
    },
    json(encoding) {
      assert.ok(!overflow && size > 0, 'Bounded JSON required');
      let bytes = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size);
      if (encoding === 'gzip') bytes = gunzipSync(bytes, { maxOutputLength: limit });
      else assert.ok(encoding === undefined || encoding === 'identity', 'Unsupported content encoding');
      return JSON.parse(bytes.toString('utf8'));
    },
    get bytes() { return size; },
  };
}

function observeHttp(port, connection, manifest, record) {
  const incoming = channel('http.server.request.start');
  let serial = 0, lastPins = authority();
  const sockets = new Set();
  let disconnected = false, rejectedConnections = 0, loseNextReply = false, heldReply;
  let catalogGate;
  const accepted = channel('net.server.socket');
  const observeSocket = ({ socket }) => {
    if (socket.localPort !== port) return;
    if (disconnected) { rejectedConnections++; socket.destroy(); return; }
    sockets.add(socket);
    socket.once('close', () => sockets.delete(socket));
  };
  const observe = ({ request: req, response: res }) => {
    if (req.socket.localPort !== port) return;
    const url = new URL(req.url, 'http://127.0.0.1');
    const kind = url.pathname === contributionsPath ? 'contributions'
      : url.pathname === panelPath ? 'panel-view' : url.pathname === invokePath ? 'invoke' : 'other';
    // Use Connection's read-only admission check, not presence of a cookie or a
    // successful status, to distinguish real authenticated Qt requests.
    const rejection = connection.requestRejection(req);
    const authentication = rejection === undefined ? 'authenticated'
      : rejection === 401 || rejection === 403 ? 'unauthenticated' : 'other';
    if (authentication === 'authenticated') counters.authenticatedRequests++;
    else if (authentication === 'unauthenticated') counters.unauthenticatedRequests++;
    if (kind === 'other') counters.otherRequests++;
    else counters.pendingPluginRequests++;
    const entry = {
      requestId: ++serial, method: req.method, kind,
      path: kind === 'other' ? (url.pathname === '/dsh-go-guard-canary' ? url.pathname : '/[other]') : url.pathname,
      sessionId: kind === 'panel-view' ? sessionRole(url.searchParams.get('sessionId')) : null,
      peerAddress: req.socket.remoteAddress, peerPort: req.socket.remotePort,
      authentication, guardRejection: rejection ?? null,
      ...(kind !== 'other' ? { query: safeQuery(url) } : {}),
    };
    if (kind === 'invoke') entry.authorityBefore = authority();
    record({ ...entry, phase: 'request' });
    const capture = (req.method === 'GET' && ['contributions', 'panel-view'].includes(kind))
      || (req.method === 'POST' && kind === 'invoke');
    const responseBody = capture ? boundedBody(256 * 1024) : null;
    let originalAction = false, requestCaptureError;
    let withhold = false;
    const writtenBefore = req.socket.bytesWritten;
    let restoreRequest = () => {};
    if (req.method === 'POST' && kind === 'invoke') {
      const body = boundedBody(64 * 1024);
      const emit = req.emit;
      // Tapping emitted bytes does not add a data listener, resume the stream,
      // consume bytes, or cause an unauthenticated body to be read by the host.
      const tappedEmit = function (event, ...args) {
        if (event === 'data') body.take(args[0]);
        if (event === 'end') {
          restoreRequest();
          try {
            const value = body.json();
            const matches = value?.pkg === packageName && value.surface === 'panel' && value.id === panelId;
            if (matches) {
              const empty = value.value !== null && typeof value.value === 'object'
                && !Array.isArray(value.value) && Object.keys(value.value).length === 0;
              entry.sessionId = sessionRole(value.scope?.sessionId);
              entry.invoke = { v: Number.isInteger(value.v) ? value.v : null,
                pkg: value.pkg, surface: value.surface, id: value.id,
                action: ['pin-session', 'unpin-session'].includes(value.action) ? value.action : '[omitted]',
                value: empty ? {} : null, scope: { sessionId: entry.sessionId } };
              entry.invokeValueIsEmptyObject = empty;
              entry.invokeScopeFieldCount = value.scope && typeof value.scope === 'object'
                ? Object.keys(value.scope).length : 0;
              originalAction = authentication === 'authenticated';
              if (originalAction) counters.originalActionCount++;
              if (originalAction && loseNextReply) {
                assert.equal(entry.sessionId, 'selected'); assert.equal(value.action, 'pin-session');
                assert.ok(empty); assert.equal(entry.invokeScopeFieldCount, 1);
                loseNextReply = false;
                withhold = true;
              }
            } else entry.invoke = null;
          } catch {
            requestCaptureError = 'Request was not bounded JSON';
          }
        }
        return emit.call(this, event, ...args);
      };
      restoreRequest = () => { if (req.emit === tappedEmit) req.emit = emit; };
      req.emit = tappedEmit;
    }
    if (kind === 'contributions' && catalogGate) {
      // Gzip can write chunks before end(). Hold the entire response at the socket
      // boundary; release the original operations in order, without synthesizing a reply.
      const gate = catalogGate.promise;
      const { flushHeaders, write, end } = res;
      const defer = (send, args) => gate.then(() => { if (!res.destroyed) send.apply(res, args); });
      res.flushHeaders = (...args) => { defer(flushHeaders, args); };
      res.write = (...args) => { defer(write, args); return true; };
      res.end = (...args) => {
        assert.equal(req.socket.bytesWritten, writtenBefore);
        record({ ...entry, phase: 'catalog-held', statusCode: res.statusCode });
        defer(end, args);
        return res;
      };
    }
    if (capture) {
      const write = res.write, end = res.end, flushHeaders = res.flushHeaders;
      res.flushHeaders = function () {
        if (!withhold) return flushHeaders.call(this);
      };
      res.write = function (chunk, encoding, callback) {
        responseBody.take(chunk, encoding);
        if (!withhold) return write.call(this, chunk, encoding, callback);
        const done = typeof encoding === 'function' ? encoding : callback;
        if (done) queueMicrotask(done);
        return true;
      };
      res.end = function (chunk, encoding, callback) {
        responseBody.take(chunk, encoding);
        if (!withhold) return end.call(this, chunk, encoding, callback);
        // The real route has already executed. Suppress delivery, not admission,
        // execution or the response it authored. Do not emit a synthetic finish.
        assert.equal(res.statusCode, 200);
        assert.equal(req.socket.bytesWritten, writtenBefore, 'No response byte may escape the private gate');
        const after = authority();
        assert.ok(after.selectedPinned && !after.controlPinned);
        assert.ok(!entry.authorityBefore.selectedPinned && !entry.authorityBefore.controlPinned);
        counters.withheldActionResponses++;
        const reply = complete('withheld');
        assert.ok(!reply.captureError && !reply.requestCaptureError);
        assert.deepEqual(reply.response.effects, [{ type: 'refresh', id: panelId }]);
        heldReply = { request: req, response: res, entry, writtenBefore, transmittedBytes: 0 };
        return this;
      };
    }
    let completed = false;
    const complete = phase => {
      if (completed) return;
      completed = true;
      restoreRequest();
      if (kind !== 'other') counters.pendingPluginRequests--;
      const after = authority();
      counters.pinTransitions += Number(after.selectedPinned !== lastPins.selectedPinned);
      counters.controlPinTransitions += Number(after.controlPinned !== lastPins.controlPinned);
      lastPins = after;
      if (originalAction && phase === 'response' && res.statusCode === 200) counters.successfulActionResponses++;
      const reply = { ...entry, phase, statusCode: res.statusCode,
        ...(responseBody ? { bytes: responseBody.bytes } : {}),
        ...(kind === 'invoke' ? { authorityAfter: after } : {}) };
      if (requestCaptureError) reply.requestCaptureError = requestCaptureError;
      if (capture && ['response', 'withheld'].includes(phase) && res.statusCode === 200) {
        try {
          const body = responseBody.json(res.getHeader('content-encoding'));
          if (kind === 'panel-view') {
            assert.equal(body.pkg, packageName); assert.equal(body.id, panelId);
            assert.equal(body.title, manifest.dshGo.contributes.panels.find(item => item.id === panelId).title);
            assert.equal(body.data, null);
            assert.ok(body.rev === null || Number.isSafeInteger(body.rev));
            assert.equal(typeof body.live, 'boolean');
            reply.document = { v: body.v, pkg: body.pkg, id: body.id, title: body.title,
              view: safeView(body.view), data: body.data, rev: body.rev, live: body.live,
              issues: safeIssues(body.issues) };
          } else if (kind === 'contributions') {
            const workspace = body.plugins.find(plugin => plugin.pkg === packageName);
            reply.pluginCount = body.plugins.length;
            reply.workspaceContribution = null;
            if (workspace) {
              assert.equal(workspace.version, manifest.version);
              assert.equal(workspace.title, manifest.dshGo.title);
              const panels = workspace.contributes.panels.map(item => {
                const declaration = manifest.dshGo.contributes.panels.find(panel => panel.id === item.id);
                assert.ok(declaration); assert.equal(item.title, declaration.title);
                assert.ok(Array.isArray(item.placement) && item.placement.every(slot => declaration.placement.includes(slot)));
                return safePanel(item);
              });
              assert.ok(['ok', 'degraded', 'unsupported', 'needs-app', 'invalid'].includes(workspace.state));
              assert.equal(typeof workspace.native, 'boolean');
              reply.workspaceContribution = { pkg: workspace.pkg, version: workspace.version, title: workspace.title,
                state: workspace.state, native: workspace.native, contributes: { panels }, issues: safeIssues(workspace.issues) };
            }
          } else if (entry.invoke) {
            assert.ok(Array.isArray(body.effects));
            const effects = body.effects.filter(effect => effect.type === 'refresh' && effect.id === panelId)
              .map(effect => ({ type: effect.type, id: effect.id }));
            reply.response = { v: body.v, effects, issues: safeIssues(body.issues ?? []) };
            reply.effectCount = body.effects.length;
            reply.omittedEffects = body.effects.length - effects.length;
          }
        } catch {
          reply.captureError = 'Native response was not safe bounded plugin JSON';
        }
      }
      record({ ...reply, counters: { ...counters } });
      return reply;
    };
    res.once('finish', () => complete('response'));
    res.once('close', () => { if (!res.writableFinished) complete('aborted'); });
  };
  incoming.subscribe(observe);
  accepted.subscribe(observeSocket);
  return {
    close() {
      incoming.unsubscribe(observe);
      accepted.unsubscribe(observeSocket);
      heldReply?.response.destroy();
      catalogGate?.resolve();
    },
    holdCatalog() {
      assert.equal(catalogGate, undefined);
      catalogGate = Promise.withResolvers();
    },
    releaseCatalog() {
      assert.ok(catalogGate);
      catalogGate.resolve();
      catalogGate = undefined;
    },
    disconnect() {
      assert.ok(!disconnected && !heldReply, 'No other transport fault may overlap');
      const live = [...sockets].filter(socket => !socket.destroyed);
      assert.ok(live.length > 0, 'Live native sockets required');
      const peers = live.map(socket => ({ peerAddress: socket.remoteAddress,
        peerPort: socket.remotePort, localPort: socket.localPort }));
      disconnected = true;
      for (const socket of live) socket.destroy();
      return { operation: 'private-loopback-socket-drop', closedSockets: live.length,
        sockets: peers, hostStillRunning: true };
    },
    reconnect() {
      assert.ok(disconnected);
      disconnected = false;
      return { operation: 'remove-private-socket-drop', rejectedConnections, hostStillRunning: true };
    },
    armLostReply() {
      assert.ok(!disconnected && !loseNextReply && !heldReply && !authority().selectedPinned);
      loseNextReply = true;
      return { operation: 'withhold-next-original-pin-response-after-real-execution' };
    },
    async dropReply() {
      assert.ok(heldReply, 'The original route must finish before its reply is dropped');
      const { request, response, entry, writtenBefore, transmittedBytes } = heldReply;
      assert.equal(request.socket.bytesWritten, writtenBefore);
      await new Promise(resolve => { response.once('close', resolve); response.destroy(); });
      record({ ...entry, phase: 'reply-dropped', transmittedBytes, authorityAfter: authority(), counters: { ...counters } });
      heldReply = undefined;
      return { operation: 'drop-withheld-original-response', requestId: entry.requestId, transmittedBytes };
    },
  };
}

process.once('exit', exitCode => {
  if (readyPath) rmSync(readyPath, { force: true });
  lifecycle?.({ phase: 'process-exited', exitCode, stockShutdownReturned: shutdownReturned });
  for (const fd of descriptors) closeSync(fd);
});

try {
  assert.equal(process.argv.length, 5, 'Usage: host.mjs <runtime> <privateStateDir> <publicReceiptDir>');
  assert.equal(process.platform, 'linux');
  assert.equal(process.versions.node.split('.')[0], '24', 'Pinned Node 24 required');
  process.umask(0o077);
  const runtime = realpathSync(resolve(process.argv[2]));
  const root = resolve(process.argv[3]), receipt = resolve(process.argv[4]);
  assert.equal(realpathSync(process.execPath), realpathSync(join(runtime, 'node_modules/node/bin/node')));
  assert.ok(root !== receipt && !inside(root, receipt) && !inside(receipt, root), 'Separate receipt and state directories required');
  for (const path of [root, receipt]) {
    assert.ok(path !== runtime && !inside(runtime, path) && !inside(path, runtime), 'Runtime must remain read-only');
    privateDirectory(path);
  }
  lifecycle = journal(join(receipt, 'lifecycle.jsonl'));
  stage = 'isolation';
  const interfaces = Object.entries(networkInterfaces());
  assert.ok(interfaces.length > 0 && interfaces.every(([name, addresses]) => name === 'lo'
    && addresses.every(address => address.internal)), 'Loopback-only network namespace required');
  const namespaces = Object.fromEntries(['net', 'mnt', 'pid'].map(name => [name, readlinkSync('/proc/self/ns/' + name)]));
  for (const name of Object.keys(namespaces)) {
    const outer = process.env['GXDE_PLUGIN_ACTION_OUTER_' + name.toUpperCase()];
    if (outer) assert.notEqual(namespaces[name], outer, 'Namespace isolation required');
  }
  // No inherited account keys, proxies, .env roots, display, or session bus.
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, { PATH: dirname(process.execPath) + ':/usr/local/bin:/usr/bin:/bin',
    LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', TZ: 'UTC', NO_COLOR: '1', DSH_TELEMETRY_DISABLED: '1' });
  for (const [key, leaf] of Object.entries({ HOME: 'home', DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents',
    XDG_CONFIG_HOME: 'config', XDG_DATA_HOME: 'data', XDG_CACHE_HOME: 'cache',
    XDG_STATE_HOME: 'state', XDG_RUNTIME_DIR: 'run', TMPDIR: 'tmp' })) {
    process.env[key] = join(root, leaf);
    mkdirSync(process.env[key], { mode: 0o700 });
  }
  const sample = join(root, 'workspace');
  mkdirSync(sample, { mode: 0o700 });
  process.chdir(sample);
  const require = createRequire(join(runtime, 'package.json'));
  function metadata(specifier, expectedName = specifier) {
    const entry = realpathSync(require.resolve(specifier));
    assert.ok(inside(runtime, entry), 'Runtime dependency escaped the selected installation');
    let directory = dirname(entry);
    while (inside(runtime, directory) && !existsSync(join(directory, 'package.json'))) directory = dirname(directory);
    const manifest = JSON.parse(readFileSync(join(directory, 'package.json'), 'utf8'));
    assert.equal(manifest.name, expectedName);
    return { entry, manifest };
  }
  const workspace = metadata(packageName), bridge = metadata('dsh-go-bridge');
  const cli = metadata('@deepseek-ai/dsh/profile-boot', '@deepseek-ai/dsh');
  assert.equal(workspace.manifest.version, '0.1.0'); assert.equal(bridge.manifest.version, '0.4.0');
  const manifest = { name: workspace.manifest.name, version: workspace.manifest.version,
    dshGo: { v: workspace.manifest.dshGo.v, title: workspace.manifest.dshGo.title,
      contributes: { panels: workspace.manifest.dshGo.contributes.panels.map(safePanel) } } };
  const declaration = manifest.dshGo.contributes.panels.find(item => item.id === panelId);
  assert.ok(declaration && declaration.placement.includes('session.tab'), 'The real workspace package must declare the pin panel');
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app'];
  const overlay = join(root, 'offline.patch.json');
  jsonFile(overlay, [...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]);
  stage = 'stock-host-start';
  lifecycle({ phase: 'start-requested', entrypoint: 'scripts/start-host.mjs', profile: 'web', browserUse: false });
  const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href);
  host = await startHost({ browserUse: false,
    args: ['--no-open', '--host', '127.0.0.1', '--port', '0'], patchFiles: [overlay] });
  const { ctx } = host;
  const get = name => { const service = ctx.get(name); assert.ok(service, 'Required stock service missing'); return service; };
  const profile = get('profileContext'), connection = get('connection'), server = get('webServer');
  assert.equal(profile.name, 'web'); assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  assert.equal(connection.allowsRemoteAuthorities, false);
  const origin = new URL(get('webApp').getAdvertisedUrl());
  assert.equal(origin.protocol, 'http:'); assert.equal(origin.hostname, '127.0.0.1');
  assert.equal(Number(origin.port), server.port);
  get('dshGo'); get('workspaceController'); registry = get('workspaceRegistry');
  const entries = [...get('loader').entries()];
  let workspaceEntryId;
  const pluginChain = [workspace, bridge].map(({ entry, manifest: pkg }) => {
    const active = entries.find(candidate => {
      const name = candidate.options?.name;
      return !candidate.disabled && candidate.fiber && (name === entry
        || (typeof name === 'string' && name.startsWith('file:') && fileURLToPath(name) === entry));
    });
    assert.ok(active, 'Required real plugin is not active');
    if (pkg.name === packageName) workspaceEntryId = active.id;
    return { package: pkg.name, version: pkg.version, entry: relative(runtime, entry), active: true,
      fiberState: active.fiber.state };
  });
  stage = 'empty-workspace-sessions';
  const adapter = get('gxdeWorkspace');
  const { ref } = await adapter.openDirectory(sample);
  const selected = await adapter.createSession(ref), control = await adapter.createSession(ref);
  selectedId = selected.sessionId; controlId = control.sessionId;
  assert.notEqual(selectedId, controlId);
  await get('sessionController').rename({ sessionId: selectedId, title: sessionTitle });
  await get('sessionController').rename({ sessionId: controlId, title: controlTitle });
  assert.ok(registry.list().some(item => item.sessionIds.includes(selectedId) && item.sessionIds.includes(controlId)));
  const initial = authority();
  assert.equal(initial.pinnedSessionIds.length, 0);
  assert.ok(!initial.selectedArchived && !initial.controlArchived);
  ctx.on('llm/stream', (_request, next) => { counters.modelRequests++; return next(); }, { global: true });
  ctx.on('session/event', (_session, event) => {
    if (event.type === 'user/message' && event.data?.source?.kind === 'user') counters.userMessages++;
  }, { global: true });
  const witness = observeHttp(server.port, connection, manifest, journal(join(receipt, 'events.jsonl'), true));
  offRequests = witness.close;
  const versions = { node: process.versions.node, [cli.manifest.name]: cli.manifest.version,
    [workspace.manifest.name]: workspace.manifest.version, [bridge.manifest.name]: bridge.manifest.version };
  for (const name of profile.startedBundles) versions[name] = metadata(name).manifest.version;
  jsonFile(join(receipt, 'startup.json'), { schemaVersion, at: Date.now(), node: process.version,
    profile: profile.name, startedBundles: profile.startedBundles, versions, pluginChain, manifest,
    sourceChain: ['scripts/start-host.mjs', 'scripts/local-profile.mjs', 'gxde-plugin-workspace/cordis.patch.yml',
      'gxde-plugin-workspace/dist/index.js', 'gxde-plugin-workspace/dist/panel.js'],
    entrypoint: 'scripts/start-host.mjs', browserUse: false, offlineDisabledRows: disabled,
    sourceFingerprints: [join(runtime, 'scripts/start-host.mjs'), join(runtime, 'scripts/local-profile.mjs'),
      workspace.entry, join(dirname(workspace.entry), 'panel.js'), bridge.entry].map(path => ({
        path: relative(runtime, path), sha256: createHash('sha256').update(readFileSync(path)).digest('hex'),
      })),
    hostPort: server.port, observerPid: process.pid, sessionIdEncoding: 'role-alias', sessionTitle, controlTitle,
    authorityMethod: 'scoped-native-invocation-plus-registry-delta', authority: 'workspaceRegistry.pinnedSessionIds',
    originalActionCountMeaning: 'Authenticated original workspace session-pin invoke bodies consumed by the stock host; not a callback hook',
    counterSemantics: { pinTransitions: 'Selected pin changes between authoritative response-time reads',
      otherRequests: 'Non-target routes, independent of authentication',
      successfulActionResponses: 'Original HTTP 200 responses finished on the real socket',
      withheldActionResponses: 'Original HTTP 200 responses withheld only after the real pin committed' },
    observation: 'http.server.request.start; bounded original byte observation; no observer HTTP client or panel invocation',
    faultBoundary: 'private accepted sockets and response delivery only; official Loader owns entry enablement',
    isolation: { loopbackOnly: true, privateEnvironment: true, namespaces }, initial,
  });
  // This is the only outward file containing raw session IDs or a login capability.
  readyPath = join(root, 'ready.json');
  jsonFile(readyPath, { launchUrl: connection.authenticatedUrl(origin.href), sessionId: selectedId,
    sessionTitle, controlSessionId: controlId, controlTitle });
  const snapshot = (phase, details = {}) => {
    const path = join(receipt, phase + '.json'), temporary = path + '.next';
    jsonFile(temporary, { schemaVersion, at: Date.now(), phase, sequence, hostPid: process.pid,
      hostPort: server.port, ...authority(), counters: { ...counters }, ...details });
    renameSync(temporary, path);
    output('PLUGIN_ACTION_' + phase.toUpperCase() + '\n');
  };
  stage = 'supervisor-commands';
  input = createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false });
  const checkpoints = new Set(['opened', 'before', 'after', 'cancelled', 'disabled-idle', 'reenabled-idle',
    'disconnected-idle', 'reconnected-idle', 'committed', 'unknown-idle', 'readback-closed']);
  let commands = Promise.resolve();
  input.on('line', line => {
    commands = commands.then(async () => {
      if (stopReason) return;
      const command = line.trim();
      if (checkpoints.has(command)) snapshot(command);
      else if (command === 'disable' || command === 'enable') {
        const enabled = command === 'enable', loader = get('loader');
        const state = () => {
          const entry = loader.resolve(workspaceEntryId);
          return { enabled: !entry.disabled, fiberState: entry.fiber?.state ?? null,
            workspaceServiceActive: ctx.get('gxdeWorkspace') !== undefined };
        };
        stage = enabled ? 'before-owner-enable' : 'before-owner-disable';
        const before = state();
        assert.notEqual(before.enabled, enabled);
        assert.equal(before.workspaceServiceActive, !enabled);
        // The stock launcher inserts this row in its last overlay. Use its
        // official live owner API, not an earlier profile patch or field writes.
        stage = enabled ? 'official-loader-enable' : 'official-loader-disable';
        await loader.update(workspaceEntryId, { disabled: !enabled });
        await loader.await();
        stage = enabled ? 'after-owner-enable' : 'after-owner-disable';
        const after = state();
        assert.equal(after.enabled, enabled);
        assert.equal(after.workspaceServiceActive, enabled);
        if (enabled) assert.equal(after.fiberState, pluginChain.find(row => row.package === packageName).fiberState);
        registry = get('workspaceRegistry');
        snapshot(command, { ownerOperation: { service: 'loader.update', settledBy: 'loader.await',
          authority: 'trusted local stock-host owner; not a panel action', package: packageName,
          enabled, before, after } });
        stage = 'supervisor-commands';
      } else if (command === 'disconnect') snapshot(command, { fault: witness.disconnect() });
      else if (command === 'hold-catalog') {
        witness.holdCatalog();
        snapshot(command);
      } else if (command === 'release-catalog') {
        witness.releaseCatalog();
        snapshot(command);
      } else if (command === 'reconnect') snapshot(command, { fault: witness.reconnect() });
      else if (command === 'arm-lost-reply') snapshot(command, { fault: witness.armLostReply() });
      else if (command === 'drop-reply') snapshot(command, { fault: await witness.dropReply() });
      else if (command === 'quit') stop('supervisor-quit');
      else if (command !== '') throw new Error('Unknown supervisor command');
    }).catch(() => {
      process.exitCode = 1;
      lifecycle({ phase: 'failed', stage });
      errorOutput('PLUGIN_ACTION_FAILED: ' + stage + '\n');
      stop('supervisor-command-failed');
    });
  });
  input.once('close', () => stop('supervisor-stdin-closed'));
  lifecycle({ phase: 'ready', observerPid: process.pid });
  output('PLUGIN_ACTION_READY\n');
  await stopped.promise;
} catch {
  process.exitCode = 1;
  lifecycle?.({ phase: 'failed', stage });
  errorOutput('PLUGIN_ACTION_FAILED: ' + stage + '\n');
} finally {
  if (readyPath) { rmSync(readyPath, { force: true }); readyPath = undefined; }
  input?.close();
  process.stdin.pause();
  offRequests?.();
  if (host) {
    lifecycle?.({ phase: 'cleanup-requested', reason: stopReason ?? 'startup-failed', exitCode: Number(process.exitCode ?? 0) });
    await host.shutdown.shutdown(Number(process.exitCode ?? 0));
    shutdownReturned = true;
    lifecycle?.({ phase: 'stock-shutdown-returned', exitCode: Number(process.exitCode ?? 0) });
  }
}
