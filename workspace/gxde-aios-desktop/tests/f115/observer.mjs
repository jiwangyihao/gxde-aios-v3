// Loaded early ONLY by the private test's NODE_OPTIONS, then mounted as an
// ordinary plugin by $DSH_HOME/cordis.patch.yml. The CLI itself stays stock.
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import {createHash} from 'node:crypto';
import dns from 'node:dns';
import dgram from 'node:dgram';
import {chmodSync, closeSync, existsSync, lstatSync, openSync, readFileSync,
  readlinkSync, readSync, realpathSync, writeFileSync} from 'node:fs';
import {syncBuiltinESMExports} from 'node:module';
import net from 'node:net';
import {join} from 'node:path';
import {StringDecoder} from 'node:string_decoder';
import {pathToFileURL} from 'node:url';

const TOOL = 'mcp__f115_note__public_note';
const PREFIX = 'mcp__f115_note__';
const STATE = Symbol.for('gxde.f115.passive-host-witness');

function digest(path) {
  const hash = createHash('sha256');
  const fd = openSync(path, 'r');
  const buffer = Buffer.allocUnsafe(64 * 1024);
  try {
    let length;
    while ((length = readSync(fd, buffer, 0, buffer.length, null))) hash.update(buffer.subarray(0, length));
    return hash.digest('hex');
  } finally { closeSync(fd); }
}

function processIdentity(pid) {
  const text = readFileSync(`/proc/${pid}/stat`, 'utf8');
  const fields = text.slice(text.lastIndexOf(')') + 2).trim().split(/\s+/);
  return {ppid: Number(fields[1]), startTime: fields[19]};
}

function privateDirectory(path, uid) {
  assert.equal(realpathSync(path), path, 'F115 private path must be canonical');
  const info = lstatSync(path);
  assert.ok(info.isDirectory() && info.uid === uid && (info.mode & 0o077) === 0, 'F115 private directory ownership');
}

function frames(state, consume) {
  const decoder = new StringDecoder('utf8');
  let pending = '';
  return chunk => {
    if (state.fault) return;
    pending += decoder.write(typeof chunk === 'string' ? Buffer.from(chunk) : chunk);
    if (pending.length > 65536) { state.fault = 'oversized-mcp-frame'; state.notify?.(); return; }
    let end;
    while ((end = pending.indexOf('\n')) !== -1) {
      const line = pending.slice(0, end);
      pending = pending.slice(end + 1);
      try { consume(JSON.parse(line)); }
      catch { state.fault = 'invalid-mcp-frame'; }
    }
    state.notify?.();
  };
}

function observeChild(state, child) {
  const trace = {pid: child.pid ?? null, exitCode: null, signal: null, exited: false};
  state.children.push(trace);
  const requests = new Map();
  const outgoing = frames(state, frame => {
    if (frame.id !== undefined) requests.set(frame.id, frame.method);
    switch (frame.method) {
      case 'server/discover':
      case 'initialize':
      case 'notifications/initialized':
      case 'notifications/cancelled':
      case 'ping': break;
      case 'tools/list': state.toolLists++; break;
      case 'tools/call': state.toolCalls++; break;
      default: state.fault = 'unexpected-mcp-request';
    }
  });
  const incoming = frames(state, frame => {
    const method = requests.get(frame.id);
    requests.delete(frame.id);
    if (method === 'initialize') {
      assert.equal(frame.result?.protocolVersion, '2025-11-25');
      assert.equal(frame.result?.serverInfo?.name, 'f115-readonly');
      assert.equal(frame.result?.instructions, 'F115_SAMPLE=public; argv=--stdio');
      state.handshakes++;
    }
    if (method === 'tools/list') assert.deepEqual(frame.result?.tools?.map(tool => tool.name), ['public_note']);
  });
  const write = child.stdin.write;
  child.stdin.write = function(chunk, ...args) {
    outgoing(chunk);
    return write.call(this, chunk, ...args);
  };
  child.stdout.on('data', incoming);
  child.once('spawn', () => { trace.pid = child.pid; });
  child.once('exit', (exitCode, signal) => {
    Object.assign(trace, {exitCode, signal, exited: true});
    state.notify?.();
  });
}

function installBoundary(state) {
  const {config} = state;
  const deny = () => {
    state.denied++;
    state.fault = 'unowned-operation';
    state.notify?.();
    throw new Error('F115 private host refused an unowned operation');
  };
  const replace = (object, key, factory) => { object[key] = factory(object[key]); };
  for (const key of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
    replace(childProcess, key, original => function(command, args, options) {
      if (key !== 'spawn' || typeof command !== 'string'
          || createHash('sha256').update(command).digest('hex') !== config.sampleCommandHash
          || realpathSync(command) !== config.node
          || !Array.isArray(args) || args.length !== 3 || args[0] !== config.sample || args[1] !== '--stdio'
          || createHash('sha256').update(args[2]).digest('hex') !== config.sampleArgumentHash
          || options?.shell || options?.detached || options?.env?.F115_SAMPLE !== 'public'
          || options.env.NODE_OPTIONS
          || (options.cwd !== undefined && options.cwd !== '' && options.cwd !== config.root)) return deny();
      const child = original.call(this, command, args, options);
      observeChild(state, child);
      return child;
    });
  }
  replace(globalThis, 'fetch', original => (value, options) => {
    const url = new URL(value instanceof Request ? value.url : value);
    if (url.origin !== state.webOrigin || url.username || url.password) return deny();
    return original(value, options);
  });
  const loopback = host => ['127.0.0.1', '::1', 'localhost'].includes(host);
  replace(net.Socket.prototype, 'connect', original => function(...args) {
    const input = Array.isArray(args[0]) ? args[0][0] : args[0];
    const options = typeof input === 'object' && input !== null ? input : {port: input, host: args[1]};
    if (options.path || !loopback(options.host ?? 'localhost')
        || !state.webPort || Number(options.port) !== state.webPort) return deny();
    return original.apply(this, args);
  });
  replace(net.Server.prototype, 'listen', original => function(...args) {
    const input = args[0];
    const options = typeof input === 'object' && input !== null ? input
      : typeof input === 'string' ? {path: input} : {port: input, host: args[1]};
    if (options.path ? options.path !== config.socket : !loopback(options.host)) return deny();
    return original.apply(this, args);
  });
  for (const resolver of [dns, dns.promises]) {
    replace(resolver, 'lookup', original => function(host, ...args) {
      if (!loopback(host)) return deny();
      return original.call(this, host, ...args);
    });
    for (const key of Object.keys(resolver).filter(key => key.startsWith('resolve') || key === 'reverse')) {
      replace(resolver, key, () => deny);
    }
  }
  for (const key of ['connect', 'send']) replace(dgram.Socket.prototype, key, () => deny);
  syncBuiltinESMExports();
}

function preload() {
  assert.ok(process.env.F115_WITNESS, 'F115 observer requires an explicit private test environment');
  const config = JSON.parse(process.env.F115_WITNESS);
  if (config.preloaded) {
    assert.equal(process.env.NODE_OPTIONS, '--import=' + pathToFileURL(config.observer).href);
    delete process.env.NODE_OPTIONS;
  } else {
    assert.equal(process.env.NODE_OPTIONS, undefined);
  }
  assert.equal(config.uid, process.getuid());
  privateDirectory(config.root, config.uid);
  privateDirectory(config.dshHome, config.uid);
  assert.equal(process.env.HOME, config.root);
  assert.equal(process.env.DSH_HOME, config.dshHome);
  assert.equal(process.cwd(), config.root);
  assert.notEqual(process.env.F115_SAMPLE, 'public', 'handshake must be supplied by the saved MCP row');
  assert.equal(realpathSync('/proc/self/exe'), config.node);
  assert.equal(realpathSync(process.argv[1]), config.cli);
  const overlay = join(config.dshHome, 'gxde-desktop-mcp-stdio.json');
  const argv = ['web', '--no-open', '--host', '127.0.0.1', '--port', '0'];
  if (existsSync(overlay)) argv.push('--patch', overlay);
  assert.deepEqual(process.argv.slice(2), argv);
  const identity = processIdentity(process.pid);
  assert.equal(identity.ppid, process.ppid);
  assert.equal(processIdentity(process.ppid).ppid, config.ownerPid);
  for (const kind of ['net', 'pid']) {
    const namespace = readlinkSync(`/proc/self/ns/${kind}`);
    assert.equal(namespace, config.namespaces[kind]);
    assert.notEqual(namespace, config.outer[kind]);
  }
  for (const key of ['node', 'cli', 'observer', 'sample']) {
    assert.equal(digest(key === 'node' ? '/proc/self/exe' : config[key]), config.hashes[key], 'F115 image hash changed');
  }
  process.umask(0o077);
  const state = {config, ...identity, ready: false, mounted: false, denied: 0, fault: null,
    toolLists: 0, toolCalls: 0, handshakes: 0, hostToolResults: 0, children: []};
  process.once('exit', exitCode => {
    writeFileSync(join(config.root, 'f115-host-exit.json'), JSON.stringify({
      pid: process.pid, ppid: state.ppid, startTime: state.startTime, exitCode,
      toolCalls: state.toolCalls, toolLists: state.toolLists, denied: state.denied,
      hostToolResults: state.hostToolResults, fault: state.fault,
      sampleRunning: state.children.filter(child => !child.exited).length,
      sampleExits: state.children.filter(child => child.exited).map(({pid, exitCode, signal}) => ({pid, exitCode, signal})),
    }) + '\n', {flag: 'wx', mode: 0o600});
  });
  if (config.preloaded) installBoundary(state);
  return state;
}

const state = globalThis[STATE] ??= preload();
export const name = 'f115-registry-observer';
export const inject = ['tools', 'hmr', 'webApp', 'webServer', 'connection',
  ...(state.config.paired ? ['sessionController', 'agents'] : [])];

function registrySnapshot(ctx) {
  assert.ok(!state.fault && state.denied === 0 && state.toolCalls === 0 && state.hostToolResults === 0,
    'F115 forbidden activity observed');
  const definitions = ctx.tools.definitions();
  const owned = definitions.filter(definition => definition.name.startsWith(PREFIX));
  assert.ok(definitions.every(definition => !definition.name.startsWith('mcp__') || definition.name.startsWith(PREFIX)),
    'F115 found an unowned MCP namespace');
  assert.ok(owned.length <= 1 && owned.every(definition => definition.name === TOOL), 'F115 unexpected sample tool');
  assert.equal(ctx.tools.get(TOOL), owned[0], 'F115 definitions/get disagree');
  assert.equal(ctx.tools.get('public_note'), undefined, 'F115 unnamespaced sample tool');
  return {
    pid: process.pid, ppid: process.ppid, startTime: state.startTime,
    node: state.config.node, hashes: state.config.hashes,
    tools: owned.map(definition => definition.name), toolCalls: state.toolCalls,
    toolLists: state.toolLists, handshakes: state.handshakes,
    hostToolResults: state.hostToolResults, denied: state.denied,
    sampleSpawns: state.children.length,
  };
}

export async function apply(ctx) {
  assert.ok(!state.mounted, 'F115 observer already mounted');
  assert.equal(ctx.get('profileContext')?.home, state.config.dshHome);
  assert.equal(ctx.get('profileContext')?.name, 'web');
  const ready = ctx.get('appReady');
  assert.ok(ready && ctx.hmr, 'F115 requires real application readiness and HMR');
  const origin = new URL(ctx.webApp.getAdvertisedUrl());
  assert.equal(origin.protocol, 'http:');
  assert.equal(origin.hostname, '127.0.0.1');
  state.webOrigin = origin.origin;
  state.webPort = Number(origin.port);
  assert.ok(state.webPort > 0);
  assert.ok(!existsSync(state.config.socket), 'F115 observer socket already exists');
  const clients = new Set();
  const waiters = new Set();
  const notify = () => { for (const check of [...waiters]) check(); };
  state.notify = notify;
  ctx.on('tools/change', notify);
  const pair = state.config.paired ? (await import('./owned-notes.mjs')).ownedNotes(ctx, state.config.root) : null;
  ctx.on('tools/result', () => { state.hostToolResults++; notify(); }, {global: Boolean(pair || state.config.chat)});
  const server = net.createServer(socket => {
    clients.add(socket);
    socket.on('error', () => socket.destroy());
    let pending = '';
    let check;
    let timer;
    let requested = false;
    const finish = response => {
      clearTimeout(timer);
      waiters.delete(check);
      socket.end(JSON.stringify(response) + '\n');
    };
    socket.on('close', () => { clients.delete(socket); waiters.delete(check); clearTimeout(timer); });
    socket.setTimeout(30000, () => socket.destroy());
    socket.on('data', chunk => {
      if (requested) { socket.destroy(); return; }
      pending += chunk.toString('utf8');
      if (pending.length > 1024) { socket.destroy(); return; }
      if (!pending.endsWith('\n')) return;
      let request;
      try {
        request = JSON.parse(pending);
        assert.equal(request.op, pair ? 'owned-notes' : 'snapshot');
        assert.equal(typeof request.expected, 'boolean');
        assert.match(request.request, /^[0-9a-f]{32}$/);
        assert.ok(Number.isInteger(request.timeoutMs) && request.timeoutMs > 0 && request.timeoutMs <= 2147483647);
      } catch { socket.destroy(); return; }
      requested = true;
      socket.setTimeout(0);
      check = () => {
        if (!state.ready) return;
        if (pair) {
          // Never re-enter the call on a tools/change or tools/result notification.
          waiters.delete(check);
          pair(request.expected).then(observed => {
            finish({ok: true, request: request.request, snapshot: {
              pid: process.pid, ppid: process.ppid, startTime: state.startTime, node: state.config.node,
              hashes: state.config.hashes, hostToolResults: state.hostToolResults, ...observed,
            }});
          }, error => {
            const frame = /owned-notes\.mjs:(\d+)/.exec(error?.stack ?? '');
            finish({ok: false, request: request.request, error: 'owned-note-check-failed',
              line: Number(frame?.[1] ?? 0), resultCount: state.hostToolResults});
          });
          return;
        }
        let snapshot;
        try { snapshot = registrySnapshot(ctx); }
        catch { finish({ok: false, request: request.request, error: 'registry-observation-failed'}); return; }
        if ((snapshot.tools.length === 1) === request.expected) finish({ok: true, request: request.request, snapshot});
      };
      timer = setTimeout(() => finish({ok: false, request: request.request, error: 'registry-deadline'}), request.timeoutMs);
      waiters.add(check);
      check();
    });
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(state.config.socket, () => {
      server.off('error', reject);
      server.on('error', () => { state.fault = 'observer-socket-error'; notify(); });
      chmodSync(state.config.socket, 0o600);
      resolve();
    });
  });
  state.mounted = true;
  ctx.effect(() => ready.onReady(() => { state.ready = true; notify(); }));
  ctx.effect(() => async () => {
    state.ready = false;
    state.mounted = false;
    state.notify = undefined;
    const closed = new Promise(resolve => server.close(resolve));
    for (const socket of clients) socket.destroy();
    await closed;
  });
}
