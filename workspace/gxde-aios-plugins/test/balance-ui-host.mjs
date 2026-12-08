// Stock DSH/Qt witness; only the owned billing receivers supply synthetic data.
// Parent first closes output/artifact paths and creates fresh tmpfs/net/mnt/pid/X11.
// node test/balance-ui-host.mjs <app-executable> <observer-python-script> <legacy|dialog> <refresh-fixture>
// GXDE_BALANCE_SAFE_FD is the sole observational output: validated safeDecision lines.
// Observer stdin/stderr are DEVNULL; fd 3 writes commands, fd 4 reads {ok: bool|null}.
// Private GXDE_BALANCE_BOOTSTRAP is input only, never a readiness reply or a file.
import { generateKeyPairSync, randomUUID, X509Certificate } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { lookup } from 'node:dns/promises';
import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { fstatSync, lstatSync, mkdtempSync, readFileSync, readdirSync, readlinkSync,
  realpathSync, statfsSync, statSync, writeSync } from 'node:fs';
import { createServer } from 'node:http';
import { createServer as createSecureServer } from 'node:https';
import { connect as connectTcp } from 'node:net';
import { networkInterfaces } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { setDefaultCACertificates } from 'node:tls';
import { gunzipSync } from 'node:zlib';
import { validDecision, encodeDecision } from './balance-safe-decision.mjs';

const packageName = 'gxde-plugin-balance';
const panelPath = '/dsh-go/v1/views/' + packageName + '/balance';
const invokePath = '/dsh-go/v1/invoke';
const contributionsPath = '/dsh-go/v1/contributions';
const sessionTitle = 'Balance witness';
const phases = ['nonzero', 'zero', 'refused', 'unsupported', 'missing'];
// Public fixture references, not generated account identifiers. Even a native
// Loader config write-back cannot serialize a generated secret/reference here.
const refs = { deepseek: 'DEEPSEEK_API_KEY', gateway: 'GXDE_BALANCE_GATEWAY_KEY' };
const sources = {
  deepseek: { origin: 'https://api.deepseek.com', path: '/user/balance' },
  gateway: { origin: '', path: '/api/usage/token/', statusPath: '/api/status' },
};
const state = Object.fromEntries(phases.map(phase => [phase, {
  views: 0, models: 0, queries: 0, queried: false, checked: false, checks: 0, decisions: 0,
  decisionReady: Promise.withResolvers(),
}]));
const stopped = Promise.withResolvers();
const releases = [], receivers = [], sockets = new Set(), denylist = new Set();
let safeFd, host, observer, observerClosed, observerResult, credentials, nativeRefs;
let sessionId, serverPort, tunnelOrigin, activeView, activeOperation;
let balancePhase = 'nonzero', dataPhase = 'unqueried', stage = 'setup', mode, changingPhase = false, queryArmed = false;
let poisoned = false, completed = false, done = false, discovered = false, nativeOutputRejected = false;
let unauthorizedViews = 0, unauthorizedInvokes = 0, commandCount = 0, decisionCount = 0, commands = Promise.resolve();
let legacyRows = 0, legacyDraining = false, legacyDeadline;
function refusalExit() {
  return nativeOutputRejected ? 74 : 1;
}

function requireState(condition) {
  if (!condition) throw new Error('Balance witness refused');
}


function writeDecision(record) {
  requireState(safeFd !== undefined);
  const bytes = encodeDecision(record);
  let offset = 0;
  while (offset < bytes.length) offset += writeSync(safeFd, bytes, offset, bytes.length - offset);
}

function fail(failurePhase = stage, reported = false, drainLegacy = false) {
  const alreadyPoisoned = poisoned;
  poisoned = true;
  process.exitCode = refusalExit();
  if (!alreadyPoisoned && !reported && safeFd !== undefined) {
    try {
      writeDecision({ phase: failurePhase, value_gate_rejected: null, shape_gate_rejected: null,
        all_nodes_in_dialog: null, rejecting_nodes_in_dialog: null, allowed: false });
    } catch { /* A broken safe pipe is failure, never a fallback to stderr. */ }
  }
  if (drainLegacy && !alreadyPoisoned && mode === 'legacy') {
    // The original refusal irrevocably fails the run. Only the second denied
    // comparison row may still leave; no command can advance a poisoned phase.
    legacyDraining = true;
    legacyDeadline = setTimeout(() => fail(), 10000);
    return;
  }
  legacyDraining = false;
  clearTimeout(legacyDeadline);
  stopped.resolve();
}

// Installed before importing product code or generating any private input. The
// OS descriptors must already be DEVNULL; JS output additionally poisons the run.
for (const stream of [process.stdout, process.stderr]) {
  stream.write = function (chunk, encoding, callback) {
    if (chunk?.length) {
      nativeOutputRejected = true;
      fail('output-boundary');
    }
    const doneWriting = typeof encoding === 'function' ? encoding : callback;
    if (typeof doneWriting === 'function') queueMicrotask(doneWriting);
    return true;
  };
}
process.on('uncaughtException', () => fail());
process.on('unhandledRejection', () => fail());
process.on('SIGTERM', () => fail('cleanup'));
process.on('SIGINT', () => fail('cleanup'));
process.on('exit', () => {
  if (!completed) fail('cleanup');
  if (poisoned || !completed) process.exitCode = refusalExit();
});

function privatePath(path) {
  requireState(typeof path === 'string' && isAbsolute(path) && realpathSync(path) === path);
  const info = lstatSync(path);
  requireState(info.isDirectory() && info.uid === process.getuid()
    && !(info.mode & 0o077) && statfsSync(path).type === 0x01021994);
}

function closeBoundary() {
  const inherited = process.env.GXDE_BALANCE_SAFE_FD;
  requireState(typeof inherited === 'string' && /^\d+$/.test(inherited));
  const fd = Number(inherited);
  requireState(Number.isSafeInteger(fd) && fd >= 3 && fstatSync(fd).isFIFO()
    && /^pipe:\[\d+\]$/.test(readlinkSync('/proc/self/fd/' + fd)));
  const flags = /^flags:\s+([0-7]+)$/m.exec(readFileSync('/proc/self/fdinfo/' + fd, 'utf8'));
  requireState(flags && (Number.parseInt(flags[1], 8) & 3) === 1);
  safeFd = fd;
  delete process.env.GXDE_BALANCE_SAFE_FD;
  stage = 'output-boundary';
  for (const outputFd of [1, 2]) {
    requireState(fstatSync(outputFd).isCharacterDevice() && realpathSync('/proc/self/fd/' + outputFd) === '/dev/null');
  }
  requireState(process.argv.length === 6 && process.versions.node.split('.')[0] === '24');
  mode = process.argv[4];
  requireState(mode === 'legacy' || mode === 'dialog');
  for (const path of [process.argv[2], process.argv[3], process.argv[5]]) requireState(isAbsolute(path) && lstatSync(path).isFile());
  process.umask(0o077);
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) privatePath(process.env[key]);
  requireState(readdirSync(process.env.DSH_HOME).length === 0);
  requireState(/^:\d+(?:\.\d+)?$/.test(process.env.DISPLAY ?? '') && process.env.DBUS_SESSION_BUS_ADDRESS);
  // The namespace supervisor retains and seals this anonymous fd for the full
  // Qt lifetime. Inspect metadata only; do not realpath, read, or copy its cookie.
  const authority = /^\/proc\/([1-9]\d*)\/fd\/(\d+)$/.exec(process.env.XAUTHORITY ?? '');
  requireState(authority);
  const authorityInfo = statSync(process.env.XAUTHORITY);
  requireState(authorityInfo.isFile() && authorityInfo.uid === process.getuid()
    && (authorityInfo.mode & 0o777) === 0o600 && statfsSync(process.env.XAUTHORITY).type === 0x01021994
    && /^\/memfd:[^/]+ \(deleted\)$/.test(readlinkSync(process.env.XAUTHORITY)));
  for (const name of ['net', 'mnt', 'pid']) {
    requireState(readlinkSync('/proc/' + authority[1] + '/ns/' + name) === readlinkSync('/proc/self/ns/' + name));
  }
  for (const key of ['WAYLAND_DISPLAY', 'SSH_AUTH_SOCK', 'NODE_OPTIONS', 'NODE_PATH', 'NODE_EXTRA_CA_CERTS',
    'NODE_TLS_REJECT_UNAUTHORIZED', 'NODE_DEBUG', 'NODE_DEBUG_NATIVE', 'SSLKEYLOGFILE', 'OPENSSL_CONF',
    'OPENSSL_MODULES', 'GXDE_BALANCE_TLS_CERT', 'GXDE_BALANCE_TLS_KEY', 'GXDE_BALANCE_BOOTSTRAP',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']) {
    requireState(!process.env[key]);
  }
  for (const key of Object.keys(process.env)) {
    requireState(!/(?:^|_)(?:API_KEY|API_TOKEN|ACCESS_TOKEN|SECRET|PASSWORD|CREDENTIALS?)(?:_|$)/i.test(key));
  }
  for (const name of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()];
    requireState(outer && readlinkSync('/proc/self/ns/' + name) !== outer);
  }
  requireState(Object.values(networkInterfaces()).flat().every(address => address.internal
    && (address.address === '127.0.0.1' || address.address === '::1')));
  const rows = readFileSync('/etc/hosts', 'utf8').split('\n').map(line => line.split('#')[0].trim().split(/\s+/))
    .filter(fields => fields.slice(1).includes('api.deepseek.com'));
  requireState(rows.length && rows.every(fields => fields[0] === '127.0.0.1'));
  stage = 'start-stock-host';
}

function addPrivate(value) {
  if (value) { denylist.add(value); denylist.add(encodeURIComponent(value)); }
}

function makeTLS() {
  const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
  const key = Buffer.from(privateKey.export({ type: 'pkcs8', format: 'pem' }));
  try {
    // Node stdio uses sockets. This fixed pipeline gives OpenSSL a reopenable
    // anonymous stdin; private key bytes never become a file or shell argument.
    const command = '/bin/cat | exec /usr/bin/openssl req -new -x509 -key /dev/stdin -out -'
      + ' -config /dev/null -batch -sha256 -days 1 -subj /CN=api.deepseek.com'
      + ' -addext subjectAltName=DNS:api.deepseek.com -addext basicConstraints=critical,CA:TRUE'
      + ' -addext keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign'
      + ' -addext extendedKeyUsage=serverAuth';
    const result = spawnSync('/bin/sh', ['-c', command], {
      input: key, stdio: ['pipe', 'pipe', 'pipe'], maxBuffer: 32 * 1024, timeout: 10000,
      cwd: process.env.TMPDIR, env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' },
    });
    requireState(!result.error && result.status === 0 && result.signal === null && result.stderr.length === 0);
    const cert = result.stdout.toString('ascii');
    requireState(/^-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\n$/.test(cert));
    const certificate = new X509Certificate(cert);
    requireState(certificate.ca && certificate.verify(publicKey)
      && certificate.checkHost('api.deepseek.com') === 'api.deepseek.com');
    setDefaultCACertificates([cert]);
    return { key, cert };
  } catch { key.fill(0); throw new Error('Balance TLS setup refused'); }
}

function trackSocket(socket) {
  sockets.add(socket);
  socket.once('close', () => sockets.delete(socket));
  socket.on('error', () => { if (!done && !poisoned) fail(); });
  return socket;
}

async function listen(server) {
  receivers.push(server);
  server.headersTimeout = 3000;
  server.requestTimeout = 3000;
  server.on('connection', trackSocket);
  server.on('error', () => fail());
  server.on('clientError', (_error, socket) => { fail(); socket.destroy(); });
  const listening = once(server, 'listening');
  server.listen(0, '127.0.0.1');
  await listening;
  requireState(!poisoned);
  return server.address().port;
}

async function startBillingTunnel(tlsPort) {
  const server = createServer((_req, res) => { res.writeHead(403).end(); fail(); });
  server.on('connect', (req, client, head) => {
    if (req.method !== 'CONNECT' || req.url !== 'api.deepseek.com:443' || client.remoteAddress !== '127.0.0.1'
      || !activeOperation?.authorized || changingPhase || balancePhase === 'missing' || poisoned) {
      client.end('HTTP/1.1 403 Forbidden\r\n\r\n'); fail(); return;
    }
    const target = trackSocket(connectTcp(tlsPort, '127.0.0.1', () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      if (head.length) target.write(head);
      client.pipe(target).pipe(client);
    }));
    target.on('error', () => client.destroy());
    client.on('error', () => target.destroy());
    client.on('close', () => target.destroy());
    target.on('close', () => client.destroy());
  });
  tunnelOrigin = 'http://127.0.0.1:' + await listen(server);
}

function route(origin, path) {
  if (origin === sources.deepseek.origin && path === sources.deepseek.path) return 0;
  if (origin === sources.gateway.origin && path === sources.gateway.path) return 1;
  if (origin === sources.gateway.origin && path === sources.gateway.statusPath) return 2;
  return -1;
}

// Passive diagnostics only: no fetch replacement, origin rewrite or observer
// client can substitute for the actual Qt-triggered native balance request.
function observeOutbound() {
  for (const [name, kind] of [['undici:request:create', 'undici'], ['http.client.request.start', 'http']]) {
    const events = channel(name);
    const observe = ({ request }) => {
      try {
        const origin = kind === 'undici' ? String(request.origin) : request.protocol + '//' + request.getHeader('host');
        if (request.method === 'CONNECT' && origin === tunnelOrigin && request.path === 'api.deepseek.com:443') {
          requireState(activeOperation?.authorized && balancePhase !== 'missing' && !changingPhase && !poisoned);
          return;
        }
        const url = new URL(request.path, origin);
        const guard = kind === 'http' && url.origin === 'http://127.0.0.1:' + serverPort
          && url.pathname === '/dsh-go-guard-canary' && !request.getHeader('authorization') && !request.getHeader('cookie');
        requireState(request.method === 'GET' && !url.search && !url.hash && !url.username && !url.password);
        if (guard) return;
        const index = route(url.origin, url.pathname);
        requireState(index >= 0 && activeOperation?.authorized && balancePhase !== 'missing' && !changingPhase && !poisoned);
        requireState(++activeOperation.outgoing[index] === 1);
      } catch { fail(); }
    };
    events.subscribe(observe);
    releases.push(() => events.unsubscribe(observe));
  }
}

function serve(source, values, req, res) {
  const origin = sources[source].origin;
  const index = route(origin, req.url);
  const statusRequest = index === 2;
  const ownerMatch = statusRequest ? req.headers.authorization === undefined
    : req.headers.authorization === 'Bearer ' + values[source];
  const query = activeOperation;
  const planned = index >= 0 && req.method === 'GET' && req.headers.host === new URL(origin).host
    && req.socket.remoteAddress === '127.0.0.1' && !req.headers.cookie
    && (!req.headers['content-length'] || req.headers['content-length'] === '0') && !req.headers['transfer-encoding']
    && (source !== 'deepseek' || req.socket.servername === 'api.deepseek.com')
    && ownerMatch && query?.authorized && balancePhase !== 'missing' && !changingPhase && !poisoned;
  if (!planned) { res.writeHead(400).end(); req.resume(); fail(); return; }
  if (++query.received[index] !== 1) { res.writeHead(400).end(); req.resume(); fail(); return; }
  let statusCode = 200, body;
  if (!statusRequest && query.phase === 'refused') {
    statusCode = 403; body = { success: false };
  } else if (!statusRequest && query.phase === 'unsupported') {
    statusCode = source === 'deepseek' ? 404 : 405;
    body = { success: false, message: values[source] };
  } else if (statusRequest) {
    body = { success: true, data: { quota_per_unit: 500000, quota_display_type: 'USD' } };
  } else if (source === 'deepseek') {
    const amount = query.phase === 'zero' ? 0 : 12.34;
    body = { is_available: amount !== 0, balance_infos: [{ currency: 'CNY', total_balance: String(amount),
      granted_balance: '0', topped_up_balance: String(amount) }] };
  } else {
    const amount = query.phase === 'zero' ? 0 : 7.5;
    body = { success: true, data: { total_available: amount * 500000, total_used: 0, unlimited_quota: false } };
  }
  req.on('data', chunk => { if (chunk.length) fail(); });
  req.resume();
  res.once('finish', () => {
    if (res.statusCode !== statusCode || ++query.finished[index] !== 1 || activeOperation !== query) fail();
  });
  res.once('close', () => { if (!res.writableFinished) fail(); });
  res.writeHead(statusCode, { 'content-type': 'application/json', 'cache-control': 'no-store' }).end(JSON.stringify(body));
}

function checkDocument(body, phase) {
  requireState(body.v === 1 && body.pkg === packageName && body.id === 'balance' && body.view?.type === 'stack'
    && body.live === true && typeof body.rev === 'string' && body.rev.length > 0);
  const children = body.view.children;
  requireState(Array.isArray(children) && children.length === 5 && children.slice(0, 4).every(node => node.type === 'metric'));
  const expected = phase === 'nonzero' ? ['12.34 CNY', '7.5 USD'] : phase === 'zero' ? ['0 CNY', '0 USD']
    : phase === 'refused' ? ['查询失败（HTTP 403）', '查询失败（HTTP 403）']
    : phase === 'unsupported' ? ['不支持此余额接口（HTTP 404）', '不支持此余额接口（HTTP 405）']
    : phase === 'unqueried' ? ['未查询，请显式查询', '未查询，请显式查询'] : ['未配置', '未配置'];
  requireState(children[0].label === 'DeepSeek 余额' && children[1].label === '中转余额'
    && children[2].label === '会话用量' && children[3].label === '会话统计');
  requireState(body.data && Object.keys(body.data).length === 2);
  for (const [index, source] of ['deepseek', 'gateway'].entries()) {
    for (const field of ['value', 'caption']) {
      const binding = children[index][field];
      requireState(binding && Object.keys(binding).length === 1 && binding.$ === 'data.' + source + '.' + field);
    }
    const model = body.data[source];
    requireState(model && model.value === expected[index]);
    const caption = '来源：' + sources[source].origin + sources[source].path
      + (source === 'deepseek' ? '（账户）' : '（令牌；单位来自 /api/status）');
    if (phase === 'nonzero' || phase === 'zero') {
      const prefix = caption + (source === 'gateway' ? ' · 令牌已用：0 USD' : '') + ' · 查询时间 ';
      requireState(typeof model.caption === 'string' && model.caption.startsWith(prefix));
      const timestamp = model.caption.slice(prefix.length);
      requireState(new Date(timestamp).toISOString() === timestamp);
    } else requireState(model.caption === caption);
  }
  requireState(typeof children[2].value === 'string' && typeof children[3].value === 'string'
    && children[2].caption === '来源：DSH token-meter · 已记录的输入、输出、缓存读写，不是余额或费用'
    && children[3].caption === '来源：DSH session-stats · 已记录的会话');
  const actions = children[4];
  requireState(actions.type === 'actions' && Array.isArray(actions.items) && actions.items.length === 1
    && actions.items[0].label === '查询余额' && actions.items[0].action?.id === 'query'
    && Object.keys(actions.items[0].action).length === 1);
}

function completeRequests(operation, expected) {
  return [operation.outgoing, operation.received, operation.finished].every(counts => counts.every(count => count === expected));
}

function observeHttp() {
  const incoming = channel('http.server.request.start');
  const observe = ({ request: req, response: res }) => {
    if (req.socket.localPort !== serverPort) return;
    try {
      const url = new URL(req.url, 'http://127.0.0.1:' + serverPort);
      if (url.pathname === '/api/session/prompt') { fail(); return; }
      const balance = url.pathname === panelPath, invoking = url.pathname === invokePath;
      const discovery = url.pathname === contributionsPath && req.method === 'GET';
      if (!balance && !invoking && !discovery) return;
      let view, operation;
      const negative = !url.search && !req.headers.cookie && !req.headers.authorization;
      if (balance || invoking) {
        requireState(!activeView && !activeOperation && !changingPhase && !done && !poisoned
          && req.method === (balance ? 'GET' : 'POST') && req.socket.remoteAddress === '127.0.0.1'
          && url.origin === 'http://127.0.0.1:' + serverPort);
      }
      if (balance) {
        requireState(negative || (url.searchParams.get('sessionId') === sessionId
          && (req.headers.cookie || req.headers.authorization)));
        view = { phase: balancePhase, dataPhase };
        activeView = view;
      } else if (invoking) {
        requireState(!url.search && (negative || (queryArmed && state[balancePhase].queries === 0)));
        operation = { phase: balancePhase, authorized: false, responded: false,
          outgoing: [0, 0, 0], received: [0, 0, 0], finished: [0, 0, 0] };
        activeOperation = operation;
        if (!negative) {
          requireState(req.headers['content-type']?.split(';', 1)[0].trim() === 'application/json');
          const input = [];
          let inputSize = 0;
          const emit = req.emit;
          // Observe only bytes the stock bridge consumes; never start flowing
          // before its asynchronous route checks attach the real JSON reader.
          const tappedEmit = function (event, ...args) {
            if (event === 'data') {
              inputSize += args[0].length;
              if (inputSize > 8192) { input.length = 0; fail(); }
              else if (!poisoned) input.push(args[0]);
            }
            if (event === 'end') {
              try {
                requireState(!poisoned && activeOperation === operation);
                const body = JSON.parse(Buffer.concat(input, inputSize).toString('utf8'));
                requireState(body && Object.keys(body).length === 10 && body.v === 1 && body.pkg === packageName
                  && body.id === 'balance' && body.surface === 'panel' && body.action === 'query' && body.userGesture === true
                  && body.scope?.sessionId === sessionId && Object.keys(body.scope).length === 1
                  && body.value && typeof body.value === 'object' && !Array.isArray(body.value) && Object.keys(body.value).length === 0
                  && typeof body.locale === 'string' && body.locale.length <= 35
                  && typeof body.stream === 'string' && body.stream.length > 0 && body.stream.length <= 64);
                queryArmed = false;
                state[operation.phase].queries++;
                operation.authorized = true;
              } catch { fail(); }
            }
            if (event === 'end' || event === 'close' || event === 'aborted' || event === 'error') {
              input.length = 0;
              if (req.emit === tappedEmit) req.emit = emit;
            }
            return emit.call(this, event, ...args);
          };
          req.emit = tappedEmit;
        }
      }
      const chunks = [];
      let size = 0, overflow = false;
      const take = (chunk, encoding) => {
        if (chunk === undefined || chunk === null || typeof chunk === 'function' || overflow) return;
        const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
        size += bytes.byteLength;
        if (size > 256 * 1024) { overflow = true; chunks.length = 0; fail(); return; }
        chunks.push(bytes);
      };
      const write = res.write, end = res.end;
      res.write = function (chunk, encoding, callback) { take(chunk, encoding); return write.call(this, chunk, encoding, callback); };
      res.end = function (chunk, encoding, callback) { take(chunk, encoding); return end.call(this, chunk, encoding, callback); };
      res.once('finish', () => {
        try {
          requireState(!overflow && !poisoned);
          if ((balance || invoking) && negative) {
            requireState(res.statusCode === 401 && (!operation || completeRequests(operation, 0)));
            if (balance) unauthorizedViews++;
            else { unauthorizedInvokes++; activeOperation = undefined; }
          } else if (res.statusCode === 200) {
            const encoding = res.getHeader('content-encoding');
            requireState(encoding === undefined || encoding === 'identity' || encoding === 'gzip');
            const encoded = Buffer.concat(chunks, size);
            const bytes = encoding === 'gzip' ? gunzipSync(encoded, { maxOutputLength: 256 * 1024 }) : encoded;
            const body = JSON.parse(bytes.toString('utf8'));
            if (balance) {
              checkDocument(body, view.dataPhase);
              if (state[view.phase].queried) state[view.phase].models++;
              else state[view.phase].views++;
            } else if (invoking) {
              requireState(operation.authorized && body.v === 1 && Array.isArray(body.effects) && body.effects.length === 0
                && Array.isArray(body.issues) && body.issues.length === 0 && typeof body.pending?.id === 'string'
                && body.pending.id.length > 0 && body.pending.id.length <= 64
                && body.pending.label === '查询余额' && body.pending.timeoutMs === 5000);
              operation.responded = true;
            } else {
              requireState(Array.isArray(body.plugins) && body.plugins.some(plugin => plugin.pkg === packageName));
              discovered = true;
            }
          } else requireState(discovery && res.statusCode === 401);
        } catch { fail(); }
        finally { chunks.length = 0; if (view) activeView = undefined; }
      });
      res.once('close', () => {
        chunks.length = 0;
        if (!res.writableFinished) { if (view) activeView = undefined; fail(); }
      });
    } catch { fail(); }
  };
  incoming.subscribe(observe);
  releases.push(() => incoming.unsubscribe(observe));
}

function phaseReady() {
  if (poisoned) return false;
  if (activeView || activeOperation || queryArmed || changingPhase || !discovered
    || !state[balancePhase].queried || state[balancePhase].models === 0) return null;
  return true;
}

function queryReady() {
  return activeOperation?.authorized && activeOperation.phase === balancePhase && activeOperation.responded
    && completeRequests(activeOperation, balancePhase === 'missing' ? 0 : 1);
}

async function checkCredentials(missing, values) {
  for (let index = 0; index < nativeRefs.length; index++) {
    const ref = nativeRefs[index];
    const info = await credentials.describe(ref), resolved = await credentials.resolve(ref);
    requireState(missing ? !info.configured && resolved === undefined
      : info.configured && info.source === 'file' && resolved?.source === 'file'
        && resolved.value === values[Object.keys(refs)[index]]);
  }
}

function readLines(stream, limit, consume, drainLegacy = false) {
  let pending = '', closed = false;
  stream.setEncoding('utf8');
  stream.on('data', chunk => {
    if (closed || (poisoned && !(drainLegacy && legacyDraining))) return;
    let start = 0;
    while (start < chunk.length) {
      const newline = chunk.indexOf('\n', start), end = newline < 0 ? chunk.length : newline;
      if (pending.length + end - start > limit) { pending = ''; closed = true; fail('output-boundary'); return; }
      pending += chunk.slice(start, end);
      if (newline < 0) return;
      const line = pending;
      pending = '';
      try { consume(line); } catch { closed = true; fail('output-boundary'); return; }
      if (poisoned && !(drainLegacy && legacyDraining)) return;
      start = newline + 1;
    }
  });
  stream.once('end', () => { if (pending) fail('output-boundary'); pending = ''; closed = true; });
  stream.on('error', () => fail('output-boundary'));
}

function parseRecord(line) {
  const record = JSON.parse(line);
  // This protocol uses only fixed ASCII keys/enum values. Reject duplicate keys,
  // escaped alternate spellings and trailing material rather than losing them.
  requireState(line.replace(/[ \t\r]/g, '') === JSON.stringify(record));
  return record;
}

function receiveDecision(line) {
  requireState(++decisionCount <= 32);
  const record = parseRecord(line);
  requireState(validDecision(record));
  requireState(!poisoned || (legacyDraining && legacyRows === 1 && record.phase === 'diagnose-dialog-only'));
  let sampledPhase;
  if (record.phase.startsWith('negative-')) {
    requireState(!record.allowed);
    if (record.phase === 'negative-value') requireState(record.value_gate_rejected === true);
    if (record.phase === 'negative-shape') requireState(record.value_gate_rejected === false && record.shape_gate_rejected === true);
    if (record.phase === 'negative-unknown') requireState(['value_gate_rejected', 'shape_gate_rejected', 'all_nodes_in_dialog']
      .some(key => record[key] === null));
  } else if (record.phase.startsWith('diagnose-')) {
    requireState(mode === 'legacy' && balancePhase === 'nonzero' && !changingPhase && !done
      && !record.allowed && state.nonzero.checked && legacyRows < 2
      && record.phase === (legacyRows === 0 ? 'diagnose-render-nonzero' : 'diagnose-dialog-only'));
  } else if (record.phase.startsWith('render-')) {
    const phase = record.phase.slice('render-'.length);
    requireState(mode === 'dialog' && phase === balancePhase && !changingPhase && !done);
    if (record.allowed) {
      requireState(state[phase].checked && phaseReady() === true && state[phase].decisions === 0);
      sampledPhase = phase;
    }
  } else requireState(!record.allowed);
  writeDecision(record);
  if (record.phase.startsWith('diagnose-')) {
    if (++legacyRows === 1) fail(record.phase, true, true);
    return;
  }
  if (sampledPhase) {
    state[sampledPhase].decisions = 1;
    state[sampledPhase].decisionReady.resolve();
  }
  if (!record.phase.startsWith('negative-') && !record.allowed) fail(record.phase, true);
}

function reply(ok) {
  if (ok !== null && typeof ok !== 'boolean') { fail('output-boundary'); return; }
  observer.stdio[4].write(JSON.stringify({ ok }) + '\n');
}
// Stdout and the control pipe have independent delivery order. A command may
// arrive first, but it cannot advance the phase until that phase's row has been
// validated and forwarded. Failure/EOF wakes the waiter without granting it.
async function awaitCurrentDecision() {
  const phase = balancePhase;
  if (state[phase].decisions === 0) {
    const timeout = setTimeout(() => fail('output-boundary'), 10000);
    try { await Promise.race([state[phase].decisionReady.promise, stopped.promise]); }
    finally { clearTimeout(timeout); }
  }
  requireState(!poisoned && !observerResult && !done && balancePhase === phase
    && state[phase].decisions === 1 && state[phase].checked && phaseReady() === true);
}


async function command(record) {
  requireState(record && typeof record === 'object' && !Array.isArray(record));
  const keys = Object.keys(record);
  requireState((record.op === 'phase' && keys.length === 2 && keys.includes('phase') && keys.includes('op'))
    || (['passive', 'query', 'queried', 'result', 'check', 'done'].includes(record.op) && keys.length === 1 && keys[0] === 'op'));
  if (poisoned || done) { reply(false); return; }
  if (['passive', 'query', 'queried', 'result', 'check'].includes(record.op)) {
    const phase = state[balancePhase];
    requireState(++phase.checks <= 256);
    let ok;
    if (record.op === 'passive' || record.op === 'query') {
      requireState(!activeOperation && !queryArmed && phase.queries === 0 && !phase.queried);
      ok = !activeView && !changingPhase && discovered
        && phase.views >= (record.op === 'query' && balancePhase === 'nonzero' ? 2 : 1) ? true : null;
      if (record.op === 'query' && ok === true) queryArmed = true;
    } else if (record.op === 'queried' || record.op === 'result') {
      ok = queryReady() ? true : null;
      if (record.op === 'result') {
        requireState(ok === true && phase.queries === 1);
        phase.queried = true;
        dataPhase = balancePhase;
        activeOperation = undefined;
      }
    } else {
      ok = phaseReady();
      if (ok === true) phase.checked = true;
    }
    reply(ok);
    return;
  }
  requireState(++commandCount <= phases.length);
  if (record.op === 'phase') {
    requireState(mode === 'dialog' && state[balancePhase].checked && phaseReady() === true
      && record.phase === phases[phases.indexOf(balancePhase) + 1]);
    await awaitCurrentDecision();
    changingPhase = true;
    stage = 'render-' + record.phase;
    if (record.phase === 'missing') {
      for (const ref of nativeRefs) await credentials.unset(ref);
      await checkCredentials(true);
      dataPhase = 'missing';
    }
    balancePhase = record.phase;
    changingPhase = false;
    reply(true);
    return;
  }
  requireState(mode === 'dialog' && balancePhase === 'missing' && phaseReady() === true
    && unauthorizedViews > 0 && unauthorizedInvokes > 0 && phases.every(phase => state[phase].checked));
  await awaitCurrentDecision();
  requireState(phases.every(phase => state[phase].decisions === 1));
  done = true;
  reply(true);
}

function launchObserver(launchUrl) {
  const environment = { ...process.env, GXDE_BALANCE_BOOTSTRAP: JSON.stringify({
    launchUrl, sessionId, sessionTitle, denylist: [...denylist], sources,
  }), GXDE_BALANCE_COMMAND_FD: '3', GXDE_BALANCE_REPLY_FD: '4' };
  observer = spawn('/usr/bin/python3', ['-B', process.argv[3], '--observe', '--app', process.argv[2], '--mode', mode,
    '--refresh-fixture', process.argv[5]], {
    env: environment, stdio: ['ignore', 'pipe', 'ignore', 'pipe', 'pipe'], detached: true,
  });
  observerClosed = new Promise(resolve => {
    observer.once('close', (code, signal) => { observerResult = { code, signal }; resolve(); stopped.resolve(); });
  });
  observer.on('error', () => fail());
  observer.stdio[4].on('error', () => fail('output-boundary'));
  readLines(observer.stdout, 2048, receiveDecision, true);
  readLines(observer.stdio[3], 256, line => {
    const record = parseRecord(line);
    commands = commands.then(() => command(record)).catch(() => {
      try { reply(null); } catch { /* No secondary output channel. */ }
      fail();
    });
  });
}

async function stopObserver() {
  if (!observer) return;
  const signalGroup = signal => {
    if (!observer.pid) return;
    try { process.kill(-observer.pid, signal); }
    catch (error) { if (error.code !== 'ESRCH') fail('cleanup'); }
  };
  // Also reap descendants after Python has exited; this is owned shutdown, not
  // evidence that the product naturally exited. The outer PID namespace is the
  // parent's final boundary for any child that deliberately changed its group.
  signalGroup('SIGTERM');
  if (!observerResult) {
    let timer;
    await Promise.race([observerClosed, new Promise(resolve => {
      timer = setTimeout(() => { signalGroup('SIGKILL'); resolve(); }, 3000);
    })]);
    clearTimeout(timer);
    await observerClosed;
  }
  signalGroup('SIGKILL');
  for (const stream of observer.stdio) stream?.destroy();
}

const deadline = setTimeout(() => fail(), 120000);
try {
  closeBoundary();
  const addresses = await lookup('api.deepseek.com', { all: true });
  requireState(addresses.length && addresses.every(row => row.address === '127.0.0.1' && row.family === 4));
  process.env.DSH_TELEMETRY_DISABLED = '1';
  const values = { deepseek: 'synthetic-deepseek-' + randomUUID(), gateway: 'synthetic-gateway-' + randomUUID() };
  for (const value of [...Object.values(refs), ...Object.values(values)]) addPrivate(value);
  const tlsMaterial = makeTLS();
  let official;
  try { official = createSecureServer(tlsMaterial, (req, res) => serve('deepseek', values, req, res)); }
  finally { tlsMaterial.key.fill(0); }
  official.on('tlsClientError', () => fail());
  await startBillingTunnel(await listen(official));
  sources.gateway.origin = 'http://127.0.0.1:' + await listen(createServer((req, res) => serve('gateway', values, req, res)));
  observeOutbound();
  const sample = mkdtempSync(join(process.env.TMPDIR, 'balance-workspace-'));
  process.chdir(sample);
  const [{ runProfile, prepareProfile, INSTALL_ANCHOR }, { createLaunchEnvironmentSnapshot },
    { credentialRef }, { localProfile }] = await Promise.all([
    import('@deepseek-ai/dsh/profile-boot'), import('@deepseek-ai/dsh-launch-environment'),
    import('@deepseek-ai/dsh-credentials'), import('../scripts/local-profile.mjs'),
  ]);
  const environment = createLaunchEnvironmentSnapshot([{ source: 'process', values: {
    ...process.env, HTTPS_PROXY: tunnelOrigin, NO_PROXY: '127.0.0.1,localhost,::1',
  } }]);
  const profile = prepareProfile('web', false);
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'directory-picker', 'open-in-app', 'hmr'];
  profile.patches = [...localProfile({ browserUse: false, remoteCompanion: false }), ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: packageName, config: { gateway: { origin: sources.gateway.origin, credentialRef: refs.gateway } } },
  ];
  // Native runProfile is the same official bootstrap used by start-host.mjs.
  // Inline Profile patches avoid secret-bearing patch files or readiness files.
  host = await runProfile({ profile: 'web', environment, resolvedProfile: { profile, installAnchor: INSTALL_ANCHOR },
    patchFiles: [], args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
  requireState(!poisoned);
  const { ctx } = host;
  const get = name => { const service = ctx.get(name); requireState(service); return service; };
  const nativeProfile = get('profileContext');
  requireState(nativeProfile.name === 'web' && nativeProfile.startedBundles.includes('@deepseek-ai/dsh-base'));
  get('dshGo');
  requireState(!ctx.get('dshRemote'));
  credentials = get('credentials');
  nativeRefs = Object.values(refs).map(credentialRef);
  for (const [index, source] of Object.keys(refs).entries()) await credentials.set(nativeRefs[index], values[source]);
  await checkCredentials(false, values);
  releases.push(ctx.on('llm/stream', () => { fail(); throw new Error('Balance witness forbids inference'); },
    { global: true, prepend: true }));
  releases.push(ctx.on('session/event', (_session, event) => { if (event.type === 'user/message') fail(); }, { global: true }));
  const origin = new URL(get('webApp').getAdvertisedUrl());
  serverPort = get('webServer').port;
  requireState(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && Number(origin.port) === serverPort);
  observeHttp();
  const { workspace } = await get('workspaceController').create({ path: sample });
  ({ sessionId } = await get('sessionController').create({ workspaceId: workspace.workspaceId }));
  await get('sessionController').rename({ sessionId, title: sessionTitle });
  const launchUrl = get('connection').authenticatedUrl(origin.href);
  addPrivate(launchUrl);
  const launch = new URL(launchUrl);
  requireState(launch.origin === origin.origin && !launch.username && !launch.password);
  for (const value of launch.searchParams.values()) addPrivate(value);
  if (launch.hash) addPrivate(launch.hash.slice(1));
  requireState(!poisoned);
  stage = 'start-shipping-qt';
  launchObserver(launchUrl);
  await stopped.promise;
  await commands;
  requireState(!poisoned && done && observerResult?.code === 0 && observerResult.signal === null
    && !activeView && !activeOperation && !queryArmed && unauthorizedViews > 0 && unauthorizedInvokes > 0
    && phases.every(phase => state[phase].checked && state[phase].decisions === 1));
} catch { fail(); }
finally {
  stage = 'cleanup';
  try { await stopObserver(); } catch { fail('cleanup'); }
  try { if (host) await host.shutdown.shutdown(poisoned ? 1 : 0); } catch { fail('cleanup'); }
  for (const release of releases.reverse()) {
    try { await release(); } catch { fail('cleanup'); }
  }
  for (const socket of sockets) socket.destroy();
  for (const server of receivers) {
    try { if (server.listening) await new Promise(resolve => server.close(resolve)); } catch { fail('cleanup'); }
  }
  clearTimeout(deadline);
  clearTimeout(legacyDeadline);
  completed = !poisoned;
  process.exitCode = poisoned ? refusalExit() : 0;
}
