// Private IPC controls lifetime and read-only stream observation, never product authority.
import { lstat, readFile, realpath } from 'node:fs/promises';
import { channel } from 'node:diagnostics_channel';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [root, config, selection] = process.argv.slice(2);
const reasons = new Set(['F107_DENIED', 'F107_REVOKED', 'F107_ISOLATION', 'F107_CONFLICT', 'F107_IDENTITY', 'F107_INPUT']);
let host, stopping, failed = false, stopRequested = false;
const targets = new Map(), partial = new Map(), timers = new Set();
let requests = new WeakMap();

function requireThat(value, code) {
  if (!value) throw Object.assign(new Error(code), { code });
}
function send(value) {
  return new Promise((resolve, reject) => {
    if (!process.connected) { reject(new Error('IPC_CLOSED')); return; }
    process.send(value, error => error ? reject(error) : resolve());
  });
}
function safeCode(error) {
  return reasons.has(error?.code) ? error.code : 'F107_QA_HOST_FAILURE';
}

// Only the explicitly armed loopback receivers and the broker's one-shot agents qualify.
// No data/readable listener, read(), resume(), or handler replacement touches the body.
function requestStarted({ request }) {
  const target = targets.get(request.getHeader('host'));
  if (!target || request.method !== 'GET' || request.path !== '/note'
    || request.getHeader('authorization') || request.getHeader('cookie')
    || request.agent?.keepAlive !== false || request.agent.maxSockets !== 1
    || request.agent.options.maxCachedSessions !== 0) return;
  requests.set(request, target);
}
function responseStarted({ request, response }) {
  const target = requests.get(request);
  if (!target || response.statusCode !== 200 || response.headers['x-f107-partial'] !== target.role
    || response.headers['content-length'] !== String(target.bodyBytes) || request.reusedSocket) return;
  const header = `HTTP/${response.httpVersion} ${response.statusCode} ${response.statusMessage}\r\n`
    + response.rawHeaders.reduce((text, value, index, values) => index % 2 ? text : text + value + ': ' + values[index + 1] + '\r\n', '') + '\r\n';
  const prior = partial.get(target.role);
  partial.set(target.role, { response, socket: request.socket, headerBytes: Buffer.byteLength(header), count: (prior?.count ?? 0) + 1 });
}
channel('http.client.request.start').subscribe(requestStarted);
channel('http.client.response.finish').subscribe(responseStarted);

function snapshot() {
  return ['A', 'B'].map(role => {
    const value = partial.get(role), response = value?.response;
    const bodyBytesReceived = value ? value.socket.bytesRead - value.headerBytes : 0;
    return { role, streams: value?.count ?? 0, status: response?.statusCode ?? 0,
      consumed: response?.readableDidRead === true, buffered: response?.readableLength ?? 0,
      bodyBytesReceived, consumedBytes: bodyBytesReceived - (response?.readableLength ?? 0),
      incomplete: response?.complete === false && !response.readableEnded && !response.destroyed,
      socketOpen: !!value && !value.socket.destroyed };
  });
}
async function observe(message) {
  requireThat(Number.isSafeInteger(message.id) && message.id > 0 && !stopRequested, 'F107_QA_OBSERVATION');
  if (message.kind === 'observe-partial') {
    requireThat(Array.isArray(message.targets) && message.targets.length === 2, 'F107_QA_OBSERVATION');
    targets.clear(); partial.clear(); requests = new WeakMap();
    for (const [index, target] of message.targets.entries()) {
      requireThat(target.role === ['A', 'B'][index] && Number.isInteger(target.port) && target.port > 0 && target.port <= 65535
        && Number.isInteger(target.bodyBytes) && target.bodyBytes > 12 && target.bodyBytes <= 65536, 'F107_QA_OBSERVATION');
      targets.set('127.0.0.1:' + target.port, target);
    }
    requireThat(targets.size === 2, 'F107_QA_OBSERVATION');
    await send({ kind: 'partial-armed', id: message.id });
    return;
  }
  const deadline = performance.now() + 2000;
  const sample = () => {
    const states = snapshot();
    const consumed = states.every(state => state.streams === 1 && state.status === 200 && state.consumed
      && state.buffered === 0 && state.bodyBytesReceived === 12 && state.consumedBytes === 12 && state.incomplete && state.socketOpen);
    if (consumed || performance.now() >= deadline) {
      void send({ kind: 'partial-read-states', id: message.id, consumed, states }).catch(() => { failed = true; });
    } else if (!stopRequested) {
      const timer = setTimeout(() => { timers.delete(timer); sample(); }, 5);
      timers.add(timer);
    }
  };
  sample();
}
async function stop() {
  return stopping ??= (async () => {
    for (const timer of timers) clearTimeout(timer);
    timers.clear();
    channel('http.client.request.start').unsubscribe(requestStarted);
    channel('http.client.response.finish').unsubscribe(responseStarted);
    targets.clear(); partial.clear();
    try {
      if (host) await host.shutdown.shutdown(failed ? 1 : 0);
      if (process.connected) await send({ kind: 'stopped', pid: process.pid, nativeShutdown: !!host });
    } catch {
      failed = true;
      if (process.connected) await send({ kind: 'failure', code: 'F107_QA_SHUTDOWN_FAILURE' }).catch(() => {});
    } finally {
      process.exitCode = failed || !stopRequested ? 1 : 0;
      if (process.connected) process.disconnect();
    }
  })();
}

try {
  requireThat(process.platform === 'linux' && typeof process.send === 'function', 'F107_QA_PRIVATE_CHILD');
  requireThat(process.argv.length === 5 && ['enabled', 'default-off'].includes(selection), 'F107_QA_CHILD_ARGUMENT');
  requireThat(isAbsolute(root) && resolve(root) === root && await realpath(root) === root, 'F107_QA_INSTALLED_ROOT');
  const manifest = JSON.parse(await readFile(join(root, 'gxde-host-runtime.json'), 'utf8'));
  requireThat(manifest.node === 'node_modules/node/bin/node', 'F107_QA_INSTALLED_NODE');
  requireThat(await realpath(process.execPath) === await realpath(join(root, manifest.node)), 'F107_QA_INSTALLED_NODE');
  const home = process.cwd(), homeInfo = await lstat(home);
  requireThat(home === process.env.HOME && await realpath(home) === home && homeInfo.isDirectory()
    && homeInfo.uid === process.getuid() && !(homeInfo.mode & 0o077), 'F107_QA_PRIVATE_HOME');
  requireThat(isAbsolute(config) && resolve(config) === config && dirname(config) === home && await realpath(config) === config, 'F107_QA_CONFIG_PATH');
  const configInfo = await lstat(config);
  requireThat(configInfo.isFile() && !configInfo.isSymbolicLink() && configInfo.uid === process.getuid() && !(configInfo.mode & 0o077), 'F107_QA_CONFIG_FILE');
  const entry = join(root, 'scripts', 'start-host.mjs');
  requireThat(await realpath(entry) === entry, 'F107_QA_OFFICIAL_ENTRY');
  process.umask(0o077);
  process.on('message', message => {
    if (['observe-partial', 'inspect-partial'].includes(message?.kind)) {
      void observe(message).catch(() => { failed = true; void send({ kind: 'failure', code: 'F107_QA_OBSERVATION' }).catch(() => {}); });
      return;
    }
    if (message?.kind !== 'stop' || stopRequested) return;
    stopRequested = true;
    if (host) void stop();
  });
  process.once('disconnect', () => {
    if (!stopRequested) { failed = true; stopRequested = true; if (host) void stop(); }
  });
  const { startHost } = await import(pathToFileURL(entry).href);
  const options = { args: ['--port', '0'], patchFiles: [config] };
  if (selection === 'enabled') options.restrictedExtensions = true;
  host = await startHost(options);
  requireThat(typeof host.shutdown?.shutdown === 'function', 'F107_QA_NATIVE_SHUTDOWN');
  const { ctx } = host;
  const profile = ctx.get('profileContext');
  requireThat(profile?.name === 'web' && profile.startedBundles.includes('@deepseek-ai/dsh-base'), 'F107_QA_STOCK_PROFILE');
  for (const name of ['commands', 'sessions', 'sessionController', 'connection', 'webApp', 'gxdePortal', 'gxdeTodo']) {
    requireThat(!!ctx.get(name), 'F107_QA_NATIVE_SERVICE');
  }
  const origin = new URL(ctx.webApp.getAdvertisedUrl());
  requireThat(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && !!origin.port, 'F107_QA_LOOPBACK');
  const login = new URL(ctx.connection.authenticatedUrl(origin.href));
  requireThat(login.origin === origin.origin && !login.username && !login.password, 'F107_QA_LOGIN_ORIGIN');
  if (stopRequested) await stop();
  else await send({ kind: 'ready', pid: process.pid, profile: 'web', loginUrl: login.href });
} catch (error) {
  failed = true;
  if (process.connected) await send({ kind: 'failure', code: safeCode(error) }).catch(() => {});
  await stop();
}
