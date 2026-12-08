// Run only through balance_account_x11.py: stock Host, private tmpfs/net/pid/X11,
// synthetic managed credentials, and a real installed Qt client. No fetch shim.
import { generateKeyPairSync, randomUUID, X509Certificate } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { lookup } from 'node:dns/promises';
import { spawn, spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { fstatSync, lstatSync, mkdtempSync, readFileSync, readdirSync, readlinkSync,
  realpathSync, statfsSync, statSync, writeFileSync, writeSync } from 'node:fs';
import { createServer } from 'node:http';
import { createServer as createSecureServer } from 'node:https';
import { createRequire } from 'node:module';
import { connect as connectTcp } from 'node:net';
import { networkInterfaces } from 'node:os';
import { isAbsolute, join, sep } from 'node:path';
import { setDefaultCACertificates } from 'node:tls';
import { pathToFileURL } from 'node:url';
import { gunzipSync } from 'node:zlib';
import { isDeepStrictEqual } from 'node:util';
import { validDecision } from './balance-safe-decision.mjs';

const wholeRow = process.env.GXDE_BALANCE_WHOLE_ROW === '1';
const diagnosticCase = process.env.GXDE_BALANCE_CASE || '';
const diagnosticScenarios = {
  'b-forbidden': ['passive-open', 'late-a-success', 'b-forbidden'],
  'completed-a-to-b': ['passive-open', 'return-a-query', 'completed-a-to-b', 'return-a-after-completed'],
};
const baseScenarios = ['passive-open', 'passive-reload', 'late-a-success', 'b-forbidden', 'unset',
  'return-a-unqueried', 'return-a-query', 'completed-a-to-b', 'return-a-after-completed',
  'late-a-failure', 'b-to-a-unqueried', 'a-fresh-query', 'cancel-held', 'final-unset'];
const wholeQueries = {
  'nonzero-multi': { fixture: 'multi' }, 'true-zero': { fixture: 'zero' },
  unauthorized: { status: 401 }, unsupported: { status: 404 }, unavailable: { status: 503 },
  'empty-data': { fixture: 'empty' }, 'bad-amount': { fixture: 'invalid' }, 'expired-zero': { fixture: 'expired-zero' },
};
const scenarios = diagnosticCase ? diagnosticScenarios[diagnosticCase] : wholeRow ? [...baseScenarios.slice(0, 2), ...Object.keys(wholeQueries),
  ...baseScenarios.slice(2, -2), 'session-peer', 'peer-b-select', 'peer-b-query', 'session-return',
  'return-a-from-peer', ...baseScenarios.slice(-2)] : baseScenarios;
const providers = ['deepseek', 'gateway'];
const testedProviders = wholeRow ? ['deepseek'] : providers;
const schedule = testedProviders.flatMap(source => scenarios.map(scenario => ({ source, scenario })));
const pkg = 'gxde-plugin-balance';
const viewPath = '/dsh-go/v1/views/' + pkg + '/balance';
const refs = { deepseek: 'DEEPSEEK_API_KEY', gateway: 'GXDE_BALANCE_GATEWAY_KEY' };
const sources = {
  deepseek: { origin: 'https://api.deepseek.com', path: '/user/balance' },
  gateway: { origin: '', path: '/api/usage/token/', statusPath: '/api/status' },
};
const counterKeys = ['deepseek', 'gateway_status', 'gateway_token', 'actions', 'deferred', 'views',
  'subscriptions', 'cancels', 'sets', 'unsets', 'releases', 'aborted', 'finished', 'receivedResponses',
  'liveData', 'syncs', 'unexpected', 'inference'];
const failureReasons = new Set(['assertion', 'output-boundary', 'panel-control', 'credential-selection', 'panel-open',
  'panel-observation', 'panel-receipt', 'panel-membership', 'panel-title', 'metric-labels', 'metric-caption',
  'metric-money', 'pending-query', 'metric-value',
  ...providers.flatMap(provider => ['missing', 'idle', 'loading', 'forbidden', 'unrecognized'].map(state => provider + '-' + state))]);
for (const reason of ['http-observer', 'stream-observer', 'provider-observer']) failureReasons.add(reason);
for (const reason of ['header-balance', 'fees-route', 'session-selection']) failureReasons.add(reason);
for (const reason of ['ui-private-input', 'ui-display', 'ui-start', 'ui-main-window', 'ui-connect',
  'ui-select-session', 'ui-current-session', 'ui-enable-balance']) failureReasons.add(reason);
for (const reason of ['enable-settings', 'enable-section', 'enable-page', 'enable-window', 'enable-switch', 'enable-check', 'enable-close']) failureReasons.add(reason);
const counts = Object.fromEntries(counterKeys.map(key => [key, 0]));
const lastData = {};
const lastSummaries = {};
const subscriptionScopes = new Map();
let mergeData, decodedData = {};
const exceptionKinds = new Set(['assertion', 'guard', 'dbus', 'os', 'key', 'type', 'attribute', 'timeout', 'other']);
const receivers = [], sockets = new Set(), disposers = [], denylist = new Set(), subscriptions = new Set();
const pending = new Map(), requests = new WeakMap(), wakeups = new Set();
const stopped = Promise.withResolvers();
let safeFd, runtime, app, observerPath, host, observer, observerClosed, observerResult;
let credentials, nativeRefs, values, sessionId, peerSessionId, activeSessionId, lastViewScope, lastSubscribedScope;
let serverPort, tunnelOrigin, current, plan;
let credentialOrigin, credentialCookie, credentialRequest;
let position = 0, poisoned = false, done = false, completed = false, shuttingDown = false;
let discovered = false, managedStore = false, stage = 'setup', commands = Promise.resolve();

function need(value) { if (!value) throw new Error('Account witness refused'); }
function keys(value, expected) {
  return value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === expected.length && expected.every(key => Object.hasOwn(value, key));
}
function wake() { for (const resume of wakeups) resume(); wakeups.clear(); }
function emit(row) {
  need(safeFd !== undefined);
  const bytes = Buffer.from(JSON.stringify(row) + '\n');
  let offset = 0;
  while (offset < bytes.length) offset += writeSync(safeFd, bytes, offset, bytes.length - offset);
}
function fail(reason = 'assertion', diagnostic) {
  if (!poisoned) {
    poisoned = true;
    try { emit({ kind: 'failure', source: current?.source ?? 'none', scenario: current?.scenario ?? stage, reason,
      counts: { ...counts }, lastData: { ...lastData },
      ...(diagnostic ? { exceptionKind: diagnostic.exceptionKind, observerLine: diagnostic.observerLine } : {}) }); }
    catch { /* Never fall back to native output. */ }
  }
  process.exitCode = 1;
  wake(); stopped.resolve();
}
for (const stream of [process.stdout, process.stderr]) {
  stream.write = function (chunk, encoding, callback) {
    if (chunk?.length) fail('output-boundary');
    const cb = typeof encoding === 'function' ? encoding : callback;
    if (typeof cb === 'function') queueMicrotask(cb);
    return true;
  };
}
process.on('uncaughtException', () => fail());
process.on('unhandledRejection', () => fail());
process.on('SIGTERM', () => fail());
process.on('SIGINT', () => fail());
process.on('exit', () => { if (!completed) { fail(); process.exitCode = 1; } });

function privateDirectory(path) {
  need(typeof path === 'string' && isAbsolute(path) && realpathSync(path) === path);
  const info = lstatSync(path);
  need(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077)
    && statfsSync(path).type === 0x01021994);
}
function boundary() {
  need(/^\d+$/.test(process.env.GXDE_BALANCE_SAFE_FD ?? ''));
  safeFd = Number(process.env.GXDE_BALANCE_SAFE_FD);
  need(safeFd >= 3 && fstatSync(safeFd).isFIFO() && /^pipe:\[\d+\]$/.test(readlinkSync('/proc/self/fd/' + safeFd)));
  const flags = /^flags:\s+([0-7]+)$/m.exec(readFileSync('/proc/self/fdinfo/' + safeFd, 'utf8'));
  need(flags && (Number.parseInt(flags[1], 8) & 3) === 1);
  delete process.env.GXDE_BALANCE_SAFE_FD;
  for (const fd of [1, 2]) need(fstatSync(fd).isCharacterDevice() && realpathSync('/proc/self/fd/' + fd) === '/dev/null');
  need(process.argv.length === 5 && process.versions.node.split('.')[0] === '24');
  [runtime, app, observerPath] = process.argv.slice(2);
  for (const path of [runtime, app, observerPath]) need(isAbsolute(path) && realpathSync(path) === path);
  need(lstatSync(runtime).isDirectory() && lstatSync(app).isFile() && lstatSync(observerPath).isFile());
  process.umask(0o077);
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) privateDirectory(process.env[key]);
  need(readdirSync(process.env.DSH_HOME).length === 0);
  need(/^:\d+(?:\.\d+)?$/.test(process.env.DISPLAY ?? '') && process.env.DBUS_SESSION_BUS_ADDRESS);
  const authority = /^\/proc\/([1-9]\d*)\/fd\/(\d+)$/.exec(process.env.XAUTHORITY ?? '');
  need(authority);
  const info = statSync(process.env.XAUTHORITY);
  need(info.isFile() && info.uid === process.getuid() && (info.mode & 0o777) === 0o600
    && statfsSync(process.env.XAUTHORITY).type === 0x01021994
    && /^\/memfd:[^/]+ \(deleted\)$/.test(readlinkSync(process.env.XAUTHORITY)));
  for (const name of ['net', 'mnt', 'pid']) {
    const own = readlinkSync('/proc/self/ns/' + name);
    need(own === readlinkSync('/proc/' + authority[1] + '/ns/' + name)
      && process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()]
      && own !== process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()]);
  }
  for (const key of ['WAYLAND_DISPLAY', 'SSH_AUTH_SOCK', 'NODE_OPTIONS', 'NODE_PATH', 'NODE_EXTRA_CA_CERTS',
    'NODE_TLS_REJECT_UNAUTHORIZED', 'NODE_DEBUG', 'NODE_DEBUG_NATIVE', 'SSLKEYLOGFILE', 'OPENSSL_CONF',
    'OPENSSL_MODULES', 'GXDE_BALANCE_BOOTSTRAP', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY',
    'http_proxy', 'https_proxy', 'all_proxy']) need(!process.env[key]);
  for (const key of Object.keys(process.env)) need(!/(?:^|_)(?:API_KEY|API_TOKEN|ACCESS_TOKEN|SECRET|PASSWORD|CREDENTIALS?)(?:_|$)/i.test(key));
  need(Object.values(networkInterfaces()).flat().every(address => address.internal
    && ['127.0.0.1', '::1'].includes(address.address)));
  const rows = readFileSync('/etc/hosts', 'utf8').split('\n').map(line => line.split('#')[0].trim().split(/\s+/))
    .filter(fields => fields.slice(1).includes('api.deepseek.com'));
  need(rows.length && rows.every(fields => fields[0] === '127.0.0.1'));
}
function addPrivate(value) { if (value) { denylist.add(value); denylist.add(encodeURIComponent(value)); } }
function privateData(data, patch = false, selected = true) {
  need(data && typeof data === 'object' && !Array.isArray(data));
  for (const [source, value] of Object.entries(data)) {
    need(providers.includes(source) && value && typeof value === 'object' && !Array.isArray(value));
    for (const [key, field] of Object.entries(value)) {
      need(['value', 'caption', 'summary'].includes(key));
      const text = key === 'summary' ? JSON.stringify(field) : field;
      need(typeof text === 'string' && ![...denylist].some(secret => text.includes(secret)) && !/\bBearer\s+/i.test(text));
    }
  }
  if (!selected) return;
  decodedData = patch ? mergeData(decodedData, data) : data;
  for (const [source, value] of Object.entries(decodedData)) {
    // Classify the decoded public snapshot, not RFC 7386 deletion markers in a wire patch.
    if (typeof value.value === 'string') {
      lastData[source] = {
        kind: value.value === '未配置' ? 'missing'
          : ['未查询，请显式查询', '账户已变化，请显式查询'].includes(value.value) ? 'unqueried'
          : value.value === '查询中…' ? 'loading'
          : value.value.startsWith('查询失败') ? 'failed'
          : value.value.startsWith('不支持此余额接口') ? 'unsupported'
          : ['凭据不可用', '查询超时或已取消'].includes(value.value) ? 'unavailable'
          : value.summary ? 'available' : 'unrecognized',
        summaryPresent: Object.hasOwn(value, 'summary'),
      };
      lastSummaries[source] = value.summary;
    }
  }
}
function producerProof() {
  let expected;
  switch (current.scenario) {
    case 'nonzero-multi': expected = [{ amount: 12.34, currency: 'CNY' }, { amount: 4.56, currency: 'USD' }]; break;
    case 'true-zero': expected = [{ amount: 0, currency: 'CNY' }]; break;
    case 'return-a-query': expected = [{ amount: 12.34, currency: 'CNY' }]; break;
    case 'a-fresh-query': case 'session-peer': expected = [{ amount: 23.45, currency: 'CNY' }]; break;
    case 'peer-b-query': case 'session-return': expected = [{ amount: 34.56, currency: 'CNY' }]; break;
  }
  const summary = lastSummaries[current.source];
  need(lastData[current.source]);
  if (expected) need(summary && Number.isSafeInteger(summary.checkedAt) && summary.checkedAt > 0
    && isDeepStrictEqual(summary.remaining, expected));
  else need(summary === undefined);
  return { ...lastData[current.source], summaryMatched: true };
}
function makeTLS() {
  const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
  const key = Buffer.from(privateKey.export({ type: 'pkcs8', format: 'pem' }));
  try {
    const result = spawnSync('/bin/sh', ['-c', '/bin/cat | exec /usr/bin/openssl req -new -x509 -key /dev/stdin -out -'
      + ' -config /dev/null -batch -sha256 -days 1 -subj /CN=api.deepseek.com'
      + ' -addext subjectAltName=DNS:api.deepseek.com -addext basicConstraints=critical,CA:TRUE'
      + ' -addext keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign -addext extendedKeyUsage=serverAuth'],
    { input: key, stdio: ['pipe', 'pipe', 'pipe'], maxBuffer: 32768, timeout: 10000,
      cwd: process.env.TMPDIR, env: { PATH: '/usr/bin:/bin', LC_ALL: 'C' } });
    need(!result.error && result.status === 0 && result.signal === null && result.stderr.length === 0);
    const cert = result.stdout.toString('ascii'), certificate = new X509Certificate(cert);
    need(certificate.ca && certificate.verify(publicKey) && certificate.checkHost('api.deepseek.com') === 'api.deepseek.com');
    setDefaultCACertificates([cert]);
    return { key, cert };
  } catch { key.fill(0); throw new Error('Account TLS refused'); }
}
function track(socket) {
  sockets.add(socket); socket.once('close', () => sockets.delete(socket));
  // Cancellation is expected to close owned billing sockets, including mid-TLS.
  socket.on('error', () => {});
  return socket;
}
async function listen(server) {
  receivers.push(server); server.headersTimeout = 4000; server.requestTimeout = 4000;
  server.on('connection', track); server.on('error', () => fail());
  server.on('clientError', (_error, socket) => { fail(); socket.destroy(); });
  const ready = once(server, 'listening'); server.listen(0, '127.0.0.1'); await ready;
  return server.address().port;
}
async function tunnel(port) {
  const server = createServer((_req, res) => { res.writeHead(403).end(); fail(); });
  server.on('connect', (req, client, head) => {
    if (req.method !== 'CONNECT' || req.url !== 'api.deepseek.com:443' || client.remoteAddress !== '127.0.0.1'
      || !plan?.invoked || plan.source !== 'deepseek' || poisoned) {
      client.end('HTTP/1.1 403 Forbidden\r\n\r\n'); fail(); return;
    }
    const target = track(connectTcp(port, '127.0.0.1', () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      if (head.length) target.write(head);
      client.pipe(target).pipe(client);
    }));
    target.on('error', () => client.destroy()); client.on('error', () => target.destroy());
    client.on('close', () => target.destroy()); target.on('close', () => client.destroy());
  });
  tunnelOrigin = 'http://127.0.0.1:' + await listen(server);
}
function route(origin, path) {
  if (origin === sources.deepseek.origin && path === sources.deepseek.path) return 'deepseek';
  if (origin === sources.gateway.origin && path === sources.gateway.path) return 'gateway_token';
  if (origin === sources.gateway.origin && path === sources.gateway.statusPath) return 'gateway_status';
}
function expectedRequests(source) { return source === 'deepseek' ? ['deepseek'] : ['gateway_status', 'gateway_token']; }
function observeOutbound() {
  const received = (record, key, status) => {
    try {
      need(status === (key === 'gateway_status' ? 200 : record.status) && ++record.responses[key] === 1);
      counts.receivedResponses++; wake();
    } catch { fail(); }
  };
  const headers = channel('undici:request:headers');
  const onHeaders = ({ request, response }) => {
    const tracked = requests.get(request);
    if (tracked) received(tracked.record, tracked.key, response.statusCode);
  };
  headers.subscribe(onHeaders); disposers.push(() => headers.unsubscribe(onHeaders));
  for (const [name, kind] of [['undici:request:create', 'undici'], ['http.client.request.start', 'http']]) {
    const events = channel(name);
    const listener = ({ request }) => {
      try {
        const origin = kind === 'undici' ? String(request.origin) : request.protocol + '//' + request.getHeader('host');
        if (request.method === 'CONNECT' && origin === tunnelOrigin && request.path === 'api.deepseek.com:443') {
          need(plan?.invoked && plan.source === 'deepseek'); return;
        }
        const url = new URL(request.path, origin);
        if (credentialRequest && url.href === credentialRequest.url) {
          need(request.method === credentialRequest.method && !credentialRequest.seen);
          credentialRequest.seen = true;
          return;
        }
        const canary = kind === 'http' && url.origin === 'http://127.0.0.1:' + serverPort
          && url.pathname === '/dsh-go-guard-canary' && !request.getHeader('authorization') && !request.getHeader('cookie');
        need(request.method === 'GET' && !url.search && !url.hash && !url.username && !url.password);
        if (canary) return;
        const key = route(url.origin, url.pathname);
        need(key && plan?.invoked && expectedRequests(plan.source).includes(key) && !poisoned);
        need(++plan.outgoing[key] === 1);
        const record = plan;
        if (kind === 'undici') requests.set(request, { record, key });
        else request.once('response', response => received(record, key, response.statusCode));
      } catch { counts.unexpected++; fail('provider-observer'); }
    };
    events.subscribe(listener); disposers.push(() => events.unsubscribe(listener));
  }
}
function serve(source, req, res) {
  const record = plan, key = route(sources[source].origin, req.url);
  const status = key === 'gateway_status';
  const authorized = status ? req.headers.authorization === undefined
    : record && req.headers.authorization === 'Bearer ' + values[source][record.account];
  if (!(record?.invoked && record.source === source && key && req.method === 'GET' && authorized
    && req.headers.host === new URL(sources[source].origin).host && req.socket.remoteAddress === '127.0.0.1'
    && !req.headers.cookie && !req.headers['transfer-encoding']
    && (!req.headers['content-length'] || req.headers['content-length'] === '0')
    && (source !== 'deepseek' || req.socket.servername === 'api.deepseek.com') && !poisoned)) {
    counts.unexpected++; res.writeHead(400).end(); req.resume(); fail(); return;
  }
  counts[key]++; record.received[key]++;
  if (record.received[key] !== 1) { res.writeHead(400).end(); fail(); return; }
  const statusCode = status ? 200 : record.status;
  const amount = ['zero', 'expired-zero'].includes(record.fixture) ? 0
    : source === 'deepseek' ? (wholeRow && record.account === 'B' ? 34.56 : record.fresh ? 23.45 : 12.34)
      : (record.fresh ? 11.25 : 7.5);
  const body = status ? { success: true, data: { quota_per_unit: 500000, quota_display_type: 'USD' } }
    : statusCode !== 200 ? { success: false, message: values[source][record.account] }
      : source === 'deepseek' ? { is_available: amount !== 0, balance_infos: [{ currency: 'CNY',
        total_balance: String(amount), granted_balance: '0', topped_up_balance: String(amount) }] }
        : { success: true, data: { total_available: amount * 500000, total_used: 0, unlimited_quota: false } };
  if (record.fixture === 'multi') body.balance_infos.push({ currency: 'USD', total_balance: '4.56',
    granted_balance: '1.23', topped_up_balance: '3.33' });
  if (record.fixture === 'empty') body.balance_infos = [];
  if (record.fixture === 'invalid') body.balance_infos[0].total_balance = 'not-a-decimal';
  req.on('data', bytes => { if (bytes.length) fail(); }); req.resume();
  res.once('finish', () => { counts.finished++; record.finished[key]++; wake(); });
  res.once('close', () => {
    if (!res.writableFinished) { counts.aborted++; record.aborted = true; record.closedAt = performance.now(); }
    wake();
  });
  const respond = () => {
    // Releasing a response after the consumer aborted is recorded, not represented as delivered.
    const headers = record.fixture === 'expired-zero'
      ? { 'content-type': 'application/json', 'cache-control': 'max-age=60', date: new Date(Date.now() - 40000).toUTCString() }
      : { 'content-type': 'application/json', 'cache-control': 'no-store' };
    if (!res.destroyed) res.writeHead(statusCode, headers).end(JSON.stringify(body));
  };
  if (record.hold && !status) { record.respond = respond; record.heldAt = performance.now(); }
  else respond();
  wake();
}
function document(body, scope) {
  need(body.pkg === pkg && body.id === 'balance' && body.view?.type === 'stack');
  const nodes = body.view.children;
  need(Array.isArray(nodes) && nodes.length === 5);
  for (const [index, source] of providers.entries()) {
    need(nodes[index].type === 'metric' && nodes[index].value?.$ === 'data.' + source + '.value'
      && nodes[index].caption?.$ === 'data.' + source + '.caption');
  }
  need(nodes[0].label === 'DeepSeek 余额' && nodes[1].label === '中转余额'
    && nodes[2].type === 'metric' && nodes[2].label === '会话用量'
    && nodes[3].type === 'metric' && nodes[3].label === '会话统计'
    && nodes[4].type === 'actions' && nodes[4].items?.length === 1
    && nodes[4].items[0].label === '查询余额' && nodes[4].items[0].action?.id === 'query');
  if (body.data !== undefined) privateData(body.data, false, scope === activeSessionId);
}
function observeHttp() {
  const events = channel('http.server.request.start');
  const listener = ({ request: req, response: res }) => {
    if (req.socket.localPort !== serverPort) return;
    try {
      const url = new URL(req.url, 'http://127.0.0.1:' + serverPort);
      need(url.pathname !== '/api/session/prompt');
      const view = url.pathname === viewPath, invoke = url.pathname === '/dsh-go/v1/invoke';
      const discovery = url.pathname === '/dsh-go/v1/contributions';
      if (!view && !invoke && !discovery) return;
      let record;
      if (view || invoke) {
        need(req.socket.remoteAddress === '127.0.0.1' && (req.headers.cookie || req.headers.authorization));
        if (view) {
          const scope = url.searchParams.get('sessionId');
          need(req.method === 'GET' && (scope === sessionId || (wholeRow && scope === peerSessionId)));
          lastViewScope = scope;
        }
        else {
          need(req.method === 'POST' && plan && !plan.invoked);
          record = plan;
          let request = '', size = 0;
          // Observe emitted chunks without adding a data listener (which could drain the request before the route reads it).
          const originalEmit = req.emit;
          req.emit = function (event, ...args) {
            if (event === 'data') {
              const chunk = args[0]; size += chunk.length;
              if (size > 8192) { request = ''; fail(); }
              else request += chunk.toString('utf8');
            } else if (event === 'end') {
              try {
                const body = JSON.parse(request);
                need(body.v === 1 && body.pkg === pkg && body.id === 'balance' && body.surface === 'panel'
                  && body.action === 'query' && body.scope?.sessionId === activeSessionId && body.userGesture === true
                  && (body.value === undefined || keys(body.value, [])) && typeof body.stream === 'string');
                record.invoked = true; record.invokedAt = performance.now(); counts.actions++; wake();
              } catch { fail(); }
              finally { request = ''; }
            }
            return originalEmit.call(this, event, ...args);
          };
        }
      }
      const chunks = []; let size = 0;
      const take = (chunk, encoding) => {
        if (chunk === undefined || chunk === null || typeof chunk === 'function') return;
        const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
        size += bytes.byteLength; if (size > 262144) { fail(); return; } chunks.push(bytes);
      };
      const write = res.write, end = res.end;
      res.write = function (chunk, encoding, callback) { take(chunk, encoding); return write.call(this, chunk, encoding, callback); };
      res.end = function (chunk, encoding, callback) { take(chunk, encoding); return end.call(this, chunk, encoding, callback); };
      res.once('finish', () => {
        try {
          if (discovery && res.statusCode === 401) return;
          need(!poisoned && res.statusCode === 200);
          const encoding = res.getHeader('content-encoding');
          need(encoding === undefined || encoding === 'identity' || encoding === 'gzip');
          const encoded = Buffer.concat(chunks, size);
          const body = JSON.parse((encoding === 'gzip' ? gunzipSync(encoded, { maxOutputLength: 262144 }) : encoded).toString('utf8'));
          if (view) { document(body, url.searchParams.get('sessionId')); counts.views++; }
          else if (invoke) {
            need(record.invoked && body.v === 1 && Array.isArray(body.effects) && body.pending?.label === '查询余额'
              && body.pending.timeoutMs === 5000 && typeof body.pending.id === 'string' && !pending.has(body.pending.id));
            record.pending = body.pending.id; pending.set(record.pending, record); counts.deferred++;
          } else {
            need(Array.isArray(body.plugins) && body.plugins.some(plugin => plugin.pkg === pkg)); discovered = true;
          }
          wake();
        } catch { fail('http-observer'); } finally { chunks.length = 0; }
      });
    } catch { fail('http-observer'); }
  };
  events.subscribe(listener); disposers.push(() => events.unsubscribe(listener));
}
// Passive wire taps on the stock server: never invoke, cancel, subscribe, or modify frames.
function websocketParser(masked, consume) {
  let buffer = Buffer.alloc(0), fragments = [], fragmented = false;
  return bytes => {
    try {
      buffer = buffer.length ? Buffer.concat([buffer, bytes]) : Buffer.from(bytes);
      need(buffer.length <= 262144);
      if (!masked && buffer.subarray(0, 4).toString('ascii') === 'HTTP') {
        const end = buffer.indexOf('\r\n\r\n'); if (end < 0) return;
        buffer = buffer.subarray(end + 4);
      }
      while (buffer.length >= 2) {
        const first = buffer[0], second = buffer[1], opcode = first & 15;
        let length = second & 127, offset = 2;
        need(!(first & 112) && Boolean(second & 128) === masked);
        if (length === 126) { if (buffer.length < 4) return; length = buffer.readUInt16BE(2); offset = 4; }
        if (length === 127) { if (buffer.length < 10) return; need(buffer.readUInt32BE(2) === 0); length = buffer.readUInt32BE(6); offset = 10; }
        need(length <= 131072);
        const maskOffset = offset; if (masked) offset += 4;
        if (buffer.length < offset + length) return;
        const payload = Buffer.from(buffer.subarray(offset, offset + length));
        if (masked) for (let index = 0; index < length; index++) payload[index] ^= buffer[maskOffset + (index % 4)];
        buffer = buffer.subarray(offset + length);
        if ([8, 9, 10].includes(opcode)) continue;
        need(opcode === 1 || (opcode === 0 && fragmented));
        fragments.push(payload); fragmented = !(first & 128);
        if (fragmented) continue;
        const message = JSON.parse(Buffer.concat(fragments).toString('utf8')); fragments = [];
        consume(message);
      }
    } catch { if (!shuttingDown) fail('stream-observer'); }
  };
}
function observeStream(server) {
  const listener = (req, socket, head) => {
    if (new URL(req.url, 'http://127.0.0.1').pathname !== '/dsh-go/v1/stream') return;
    const incoming = websocketParser(true, message => {
      if (message.t === 'sub' && message.pkg === pkg && message.id === 'balance') {
        const scope = message.scope?.sessionId;
        need((scope === sessionId || (wholeRow && scope === peerSessionId)) && typeof message.sub === 'string');
        lastSubscribedScope = scope;
        subscriptionScopes.set(message.sub, scope);
        subscriptions.add(message.sub); counts.subscriptions++; wake();
      } else if (message.t === 'cancel') {
        const record = pending.get(message.pending);
        if (record) {
          need(record === plan && record.cancelExpected && !record.cancelled);
          record.cancelled = true; record.cancelAt = performance.now(); counts.cancels++; wake();
        }
      }
    });
    const outgoing = websocketParser(false, message => {
      if (subscriptions.has(message.sub) && (message.t === 'data' || message.t === 'patch')) {
        privateData(message.t === 'data' ? message.data : message.merge,
          message.t === 'patch', subscriptionScopes.get(message.sub) === activeSessionId);
        counts.liveData++; wake();
      }
      if (subscriptions.has(message.sub) && message.t === 'sync') {
        need(typeof message.rev === 'string' && message.rev.length > 0);
        counts.syncs++; wake();
      }
      if (['done', 'void'].includes(message.t) && pending.has(message.pending)) {
        const record = pending.get(message.pending);
        need(message.t === 'done' || (record.cancelExpected && message.reason === 'cancelled'));
        record.settled = true; wake();
      }
    });
    socket.prependListener('data', incoming); if (head.length) incoming(head);
    const write = socket.write;
    socket.write = function (chunk, encoding, callback) {
      outgoing(typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk);
      return write.call(this, chunk, encoding, callback);
    };
    disposers.push(() => { socket.off('data', incoming); socket.write = write; });
  };
  server.on('upgrade', listener); disposers.push(() => server.off('upgrade', listener));
}
async function until(predicate, milliseconds = 6000) {
  const deadline = performance.now() + milliseconds;
  while (!predicate()) {
    need(!poisoned && performance.now() < deadline);
    await new Promise(resolve => {
      const timer = setTimeout(resume, Math.min(100, deadline - performance.now()));
      function resume() { clearTimeout(timer); wakeups.delete(resume); resolve(); }
      wakeups.add(resume);
    });
  }
  need(!poisoned);
}
async function credentialLogin(launchUrl) {
  credentialOrigin = new URL(launchUrl).origin;
  credentialRequest = { method: 'GET', url: launchUrl, seen: false };
  try {
    const response = await fetch(launchUrl, { redirect: 'manual', signal: AbortSignal.timeout(5000) });
    need(credentialRequest.seen && [302, 303].includes(response.status));
    credentialCookie = response.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
    need(credentialCookie);
    addPrivate(credentialCookie);
    addPrivate(credentialCookie.slice(credentialCookie.indexOf('=') + 1));
    await response.body?.cancel();
  } finally { credentialRequest = undefined; }
}
async function credentialWrite(method, args) {
  need(['credentials/set', 'credentials/unset'].includes(method) && credentialCookie && !credentialRequest);
  const rpcId = randomUUID();
  addPrivate(rpcId);
  credentialRequest = { method: 'POST', url: credentialOrigin + '/api/' + method, seen: false };
  try {
    const response = await fetch(credentialRequest.url, { method: 'POST', redirect: 'error',
      headers: { cookie: credentialCookie, 'content-type': 'application/json' },
      body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }),
      signal: AbortSignal.timeout(5000) });
    need(credentialRequest.seen && response.status === 200);
    const frame = await response.json();
    need(frame.type === 'server-response' && frame.rpcId === rpcId && frame.result?.ok === true);
  } finally { credentialRequest = undefined; }
}
async function select(source, account) {
  if (account === null) { await credentialWrite('credentials/unset', { ref: nativeRefs[source] }); counts.unsets++; }
  else { await credentialWrite('credentials/set', { ref: nativeRefs[source], value: values[source][account] }); counts.sets++; }
  for (const candidate of providers) {
    const info = await credentials.describe(nativeRefs[candidate]);
    const resolved = await credentials.resolve(nativeRefs[candidate]);
    const expected = candidate === source ? account : null;
    need(expected === null ? !info.configured && resolved === undefined
      : info.configured && info.source === 'file' && info.writable === true
        && resolved?.source === 'file' && resolved.value === values[candidate][expected]);
  }
  const path = join(process.env.DSH_HOME, '.credentials.yaml'), info = lstatSync(path);
  need(info.isFile() && info.uid === process.getuid() && !(info.mode & 0o077) && statfsSync(path).type === 0x01021994);
  managedStore = true;
}
function arm(account, { hold = false, status = 200, fresh = false, fixture } = {}) {
  plan = { source: current.source, account, hold, status, fresh, fixture, invoked: false, released: false,
    aborted: false, cancelled: false, deliveredBeforeDeadline: false, cancelExpected: current.scenario === 'cancel-held',
    outgoing: { deepseek: 0, gateway_status: 0, gateway_token: 0 },
    received: { deepseek: 0, gateway_status: 0, gateway_token: 0 },
    responses: { deepseek: 0, gateway_status: 0, gateway_token: 0 },
    finished: { deepseek: 0, gateway_status: 0, gateway_token: 0 } };
}
async function release() {
  need(plan?.respond && !plan.released && performance.now() - plan.invokedAt < 2200);
  plan.released = true; counts.releases++; plan.respond(); wake();
  if (!plan.cancelExpected) {
    // Server finish + real client's response headers + stock Deferred completion:
    // neither a disconnected receiver nor the 2400 ms timeout can satisfy this row.
    await until(() => plan.settled && expectedRequests(plan.source).every(key =>
      plan.finished[key] === 1 && plan.responses[key] === 1), Math.max(1, 2200 - (performance.now() - plan.invokedAt)));
    need(!plan.aborted && performance.now() - plan.invokedAt < 2200);
    plan.deliveredBeforeDeadline = true;
  }
}
async function command(record) {
  need(!poisoned && record && typeof record === 'object');
  if (record.op === 'begin') {
    need(keys(record, ['op', 'source', 'scenario']) && !current && position < schedule.length
      && record.source === schedule[position].source && record.scenario === schedule[position].scenario);
    current = { ...schedule[position], before: { ...counts } }; plan = undefined;
    const name = current.scenario, source = current.source;
    if (['passive-open', 'return-a-unqueried', 'return-a-after-completed', 'b-to-a-unqueried'].includes(name)) await select(source, 'A');
    else if (name === 'unset' || name === 'final-unset') await select(source, null);
    else if (name === 'completed-a-to-b') await select(source, 'B');
    else if (name === 'late-a-success') arm('A', { hold: true });
    else if (name === 'b-forbidden') arm('B', { status: 403 });
    else if (name === 'return-a-query') arm('A');
    else if (name === 'late-a-failure') arm('A', { hold: true, status: 403 });
    else if (name === 'a-fresh-query') arm('A', { fresh: true });
    else if (name === 'cancel-held') arm('A', { hold: true, fresh: true });
    else if (wholeRow && Object.hasOwn(wholeQueries, name)) arm('A', wholeQueries[name]);
    else if (name === 'session-peer') activeSessionId = peerSessionId;
    else if (name === 'session-return') activeSessionId = sessionId;
    else if (name === 'peer-b-select') await select(source, 'B');
    else if (name === 'peer-b-query') arm('B');
    else if (name === 'return-a-from-peer') await select(source, 'A');
  } else if (record.op === 'held') {
    need(keys(record, ['op']) && plan?.hold);
    await until(() => plan.respond && plan.pending, 1800);
    need(performance.now() - plan.invokedAt < 1800);
  } else if (record.op === 'switch-release') {
    need(keys(record, ['op']) && ['late-a-success', 'late-a-failure'].includes(current?.scenario));
    await select(current.source, 'B'); await release();
  } else if (record.op === 'cancel-switch') {
    need(keys(record, ['op']) && current?.scenario === 'cancel-held');
    await until(() => plan.cancelled && plan.aborted, 1600);
    await select(current.source, 'B'); await release();
  } else if (record.op === 'record') {
    need(keys(record, wholeRow ? ['op', 'decision', 'headerMatched'] : ['op', 'decision']) && current
      && validDecision(record.decision) && record.decision.allowed);
    if (wholeRow) need(record.headerMatched === true && lastViewScope === activeSessionId && lastSubscribedScope === activeSessionId);
    await until(() => discovered && counts.views > 0 && counts.subscriptions > 0 && counts.liveData + counts.syncs > 0
      && (!plan || (plan.invoked && plan.pending && plan.settled
        && expectedRequests(plan.source).every(key => plan.received[key] === 1 && plan.outgoing[key] === 1)
        && (plan.cancelExpected ? plan.released && plan.cancelled && plan.aborted
          : expectedRequests(plan.source).every(key => plan.finished[key] === 1 && plan.responses[key] === 1)))));
    const beforeQuiet = { ...counts };
    await new Promise(resolve => setTimeout(resolve, current.scenario === 'final-unset' ? 2600 : 300));
    need(!poisoned && managedStore && counts.unexpected === 0 && counts.inference === 0);
    for (const key of ['deepseek', 'gateway_status', 'gateway_token', 'actions']) need(counts[key] === beforeQuiet[key]);
    const delta = Object.fromEntries(counterKeys.map(key => [key, counts[key] - current.before[key]]));
    for (const key of ['deepseek', 'gateway_status', 'gateway_token']) need(delta[key] === (plan && expectedRequests(plan.source).includes(key) ? 1 : 0));
    need(delta.actions === (plan ? 1 : 0) && delta.deferred === (plan ? 1 : 0));
    if (current.scenario === 'passive-open' || current.scenario === 'passive-reload') need(delta.views >= 1 && delta.subscriptions >= 1);
    if (current.scenario === 'cancel-held') need(plan.cancelled && delta.cancels === 1 && delta.views >= 1 && delta.subscriptions >= 1);
    if (current.scenario === 'late-a-success' || current.scenario === 'late-a-failure') need(plan.deliveredBeforeDeadline);
    emit({ kind: 'scenario', source: current.source, scenario: current.scenario, observations: record.decision,
      counts: { ...counts }, delta, managedStore, noHiddenRequests: true,
      heldReleased: plan?.released ?? false, heldAborted: plan?.aborted ?? false,
      heldDeliveredBeforeDeadline: plan?.deliveredBeforeDeadline ?? false, cancelObserved: plan?.cancelled ?? false,
      ...(wholeRow ? { headerMatched: record.headerMatched, producer: producerProof() } : {}) });
    position++; current = undefined; plan = undefined;
  } else if (record.op === 'done') {
    need(keys(record, ['op']) && !current && position === schedule.length); done = true;
  } else if (record.op === 'failed') {
    need(keys(record, ['op', 'reason', 'exceptionKind', 'observerLine']) && failureReasons.has(record.reason)
      && exceptionKinds.has(record.exceptionKind) && Number.isSafeInteger(record.observerLine)
      && record.observerLine >= 0 && record.observerLine < 10000);
    fail(record.reason, record); return;
  } else need(false);
  observer.stdio[4].write('{"ok":true}\n');
}
function readCommands(stream) {
  let pending = Buffer.alloc(0);
  stream.on('data', chunk => {
    if (poisoned) return;
    pending = pending.length ? Buffer.concat([pending, chunk]) : chunk;
    while (pending.includes(10)) {
      const end = pending.indexOf(10);
      if (end > 2048) { fail('output-boundary'); return; }
      const line = pending.subarray(0, end); pending = pending.subarray(end + 1);
      try {
        const record = JSON.parse(line.toString('utf8'));
        commands = commands.then(() => command(record)).catch(() => fail(record.op === 'begin' ? 'credential-selection' : 'panel-receipt'));
      } catch { fail('output-boundary'); }
    }
    if (pending.length > 2048) fail('output-boundary');
  });
  stream.on('end', () => { if (pending.length) fail('output-boundary'); });
  stream.on('error', () => fail());
}
function launch(launchUrl) {
  observer = spawn('/usr/bin/python3', ['-B', observerPath, '--observe', '--app', app,
    ...(wholeRow ? ['--whole-row'] : []), ...(diagnosticCase ? ['--case', diagnosticCase] : [])], {
    env: { ...process.env, GXDE_BALANCE_COMMAND_FD: '3', GXDE_BALANCE_REPLY_FD: '4',
      GXDE_BALANCE_BOOTSTRAP: JSON.stringify({ launchUrl, sessionId, sessionTitle: 'Balance witness', sources, denylist: [...denylist],
        ...(wholeRow ? { peerSessionId, peerSessionTitle: 'Balance witness peer' } : {}) }) },
    stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'], detached: true,
  });
  observerClosed = new Promise(resolve => observer.once('close', (code, signal) => {
    observerResult = { code, signal }; resolve(); stopped.resolve(); wake();
  }));
  observer.on('error', () => fail()); observer.stdio[4].on('error', () => fail());
  readCommands(observer.stdio[3]);
}
async function stopObserver() {
  if (!observer) return;
  const signal = value => { try { process.kill(-observer.pid, value); } catch (error) { if (error.code !== 'ESRCH') fail(); } };
  signal('SIGTERM');
  if (!observerResult) {
    const timer = setTimeout(() => signal('SIGKILL'), 3000);
    await observerClosed; clearTimeout(timer);
  }
  signal('SIGKILL'); for (const stream of observer.stdio) stream?.destroy();
}
const deadline = setTimeout(() => fail(), 180000);
try {
  boundary();
  const addresses = await lookup('api.deepseek.com', { all: true });
  need(addresses.length && addresses.every(row => row.family === 4 && row.address === '127.0.0.1'));
  values = Object.fromEntries(providers.map(source => [source, { A: 'synthetic-' + randomUUID(), B: 'synthetic-' + randomUUID() }]));
  for (const value of [...Object.values(refs), ...Object.values(values).flatMap(accounts => Object.values(accounts))]) addPrivate(value);
  const material = makeTLS();
  let official;
  try { official = createSecureServer(material, (req, res) => serve('deepseek', req, res)); }
  finally { material.key.fill(0); }
  official.on('tlsClientError', () => fail());
  await tunnel(await listen(official));
  sources.gateway.origin = 'http://127.0.0.1:' + await listen(createServer((req, res) => serve('gateway', req, res)));
  observeOutbound(); stage = 'start-stock-host';
  const require = createRequire(join(runtime, 'package.json'));
  const load = async specifier => {
    const path = realpathSync(require.resolve(specifier)); need(path.startsWith(runtime + sep));
    return import(pathToFileURL(path).href);
  };
  const sample = mkdtempSync(join(process.env.TMPDIR, 'balance-account-workspace-')); process.chdir(sample);
  const protocolPath = realpathSync(join(runtime, 'node_modules/dsh-go-bridge/lib/native/util.js'));
  need(protocolPath.startsWith(runtime + sep));
  const [{ credentialRef }, { startHost }, protocol] = await Promise.all([
    load('@deepseek-ai/dsh-credentials'), import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href),
    import(pathToFileURL(protocolPath).href),
  ]);
  mergeData = protocol.mergeApply;
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'directory-picker', 'open-in-app', 'hmr', 'ds-harness-remote', 'gxde-plugin-remote-companion'];
  const overlay = join(process.env.TMPDIR, 'balance-witness.patch.json');
  writeFileSync(overlay, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: pkg, config: { gateway: { origin: sources.gateway.origin, credentialRef: refs.gateway } } }]),
    { mode: 0o600, flag: 'wx' });
  process.env.HTTPS_PROXY = tunnelOrigin;
  process.env.NO_PROXY = '127.0.0.1,localhost,::1';
  host = await startHost({ browserUse: false, computerUse: false, patchFiles: [overlay], args: ['--port', '0'] });
  const get = name => { const service = host.ctx.get(name); need(service); return service; };
  need(get('profileContext').name === 'web' && get('profileContext').startedBundles.includes('@deepseek-ai/dsh-base'));
  get('dshGo'); need(!host.ctx.get('dshRemote')); credentials = get('credentials');
  nativeRefs = Object.fromEntries(providers.map(source => [source, credentialRef(refs[source])]));
  for (const ref of Object.values(nativeRefs)) need(!(await credentials.describe(ref)).configured && await credentials.resolve(ref) === undefined);
  disposers.push(host.ctx.on('llm/stream', () => { counts.inference++; fail(); throw new Error('Inference forbidden'); }, { global: true, prepend: true }));
  disposers.push(host.ctx.on('session/event', (_session, event) => { if (event.type === 'user/message') { counts.inference++; fail(); } }, { global: true }));
  const origin = new URL(get('webApp').getAdvertisedUrl()); serverPort = get('webServer').port;
  need(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && Number(origin.port) === serverPort);
  observeHttp(); observeStream(get('webServer').server);
  const { workspace } = await get('workspaceController').create({ path: sample });
  ({ sessionId } = await get('sessionController').create({ workspaceId: workspace.workspaceId }));
  await get('sessionController').rename({ sessionId, title: 'Balance witness' });
  activeSessionId = sessionId;
  if (wholeRow) {
    ({ sessionId: peerSessionId } = await get('sessionController').create({ workspaceId: workspace.workspaceId }));
    await get('sessionController').rename({ sessionId: peerSessionId, title: 'Balance witness peer' });
    addPrivate(peerSessionId);
  }
  const launchUrl = get('connection').authenticatedUrl(origin.href), url = new URL(launchUrl);
  need(url.origin === origin.origin && !url.username && !url.password);
  addPrivate(launchUrl); addPrivate(sessionId);
  for (const value of url.searchParams.values()) addPrivate(value);
  if (url.hash) addPrivate(url.hash.slice(1));
  await credentialLogin(launchUrl);
  stage = 'start-shipping-qt'; launch(launchUrl);
  await stopped.promise; await commands;
  need(!poisoned && done && position === schedule.length && observerResult?.code === 0 && observerResult.signal === null);
} catch { fail(); }
finally {
  shuttingDown = true; stage = 'cleanup';
  try { await stopObserver(); } catch { fail(); }
  try { if (host) await host.shutdown.shutdown(poisoned ? 1 : 0); } catch { fail(); }
  for (const dispose of disposers.reverse()) { try { await dispose(); } catch { fail(); } }
  for (const socket of sockets) socket.destroy();
  for (const server of receivers) { try { if (server.listening) await new Promise(resolve => server.close(resolve)); } catch { fail(); } }
  clearTimeout(deadline); completed = !poisoned; process.exitCode = poisoned ? 1 : 0;
}
