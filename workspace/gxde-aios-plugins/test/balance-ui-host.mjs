// Real stock-host/Qt witness. The only simulated services are isolated billing receivers;
// the shipping plugin, credentials, bridge, authentication and view documents stay native.
// Launch inside the distribution X11 runner's private net/mnt/pid namespace with:
//   /etc/hosts: 127.0.0.1 api.deepseek.com
//   NODE_EXTRA_CA_CERTS=<private CA>, GXDE_BALANCE_TLS_CERT=<SAN server certificate>,
//   GXDE_BALANCE_TLS_KEY=<server key>. TLS files live outside the two empty arguments.
// No fetch replacement, origin rewriting, observer HTTP client, or model request.
import assert from 'node:assert/strict';
import { createHash, randomUUID, X509Certificate } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { lookup } from 'node:dns/promises';
import { once } from 'node:events';
import { appendFileSync, chmodSync, closeSync, lstatSync, mkdirSync, openSync, readFileSync,
  readdirSync, readlinkSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createServer as createSecureServer } from 'node:https';
import { connect as connectTcp } from 'node:net';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { StringDecoder } from 'node:string_decoder';
import { gunzipSync } from 'node:zlib';

const packageName = 'gxde-plugin-balance';
const panelPath = `/dsh-go/v1/views/${packageName}/balance`;
const contributionsPath = '/dsh-go/v1/contributions';
const sessionTitle = 'Balance witness';
const phases = ['nonzero', 'zero', 'refused', 'missing'];
const sources = {
  deepseek: { origin: 'https://api.deepseek.com', path: '/user/balance' },
  gateway: { origin: '', path: '/api/usage/token/', statusPath: '/api/status' },
};
const tunnelOrigin = process.env.HTTPS_PROXY; // Allocated solely for this namespace by the test launcher.
const hostId = randomUUID();
const output = process.stdout.write.bind(process.stdout);
const errorOutput = process.stderr.write.bind(process.stderr);
const stopped = Promise.withResolvers();
const files = [], releases = [], receivers = [], sockets = new Set(), secrets = new Set();
const activeViews = new Set();
const completedViews = Object.fromEntries(phases.map(phase => [phase, 0]));
const counts = { deepseekBalance: 0, gatewayBalance: 0, gatewayStatus: 0,
  model: 0, prompt: 0, unexpected: 0, nativeBalance: 0, nativeBalance401: 0 };
let root, receipt, host, lifecycle, counters, upstream, transport, restoreOutput, input;
let sessionId, serverPort, balancePhase = 'nonzero', stopReason, failedCode, changingPhase = false;
let ownsRoot = false, receiverSerial = 0, commands = Promise.resolve();

function stop(reason) { stopReason ??= reason; stopped.resolve(); }
function fail(code) {
  if (!failedCode) {
    failedCode = code;
    process.exitCode = 1;
    lifecycle?.({ phase: 'failed', balancePhase, code });
  }
  stop('witness-failed');
}
function inside(parent, path) {
  const tail = relative(parent, path);
  return tail !== '' && tail !== '..' && !tail.startsWith('../') && !isAbsolute(tail);
}
function privatePath(path, directory) {
  assert.equal(realpathSync(path), path, 'Private paths must be canonical');
  const info = lstatSync(path);
  assert.ok((directory ? info.isDirectory() : info.isFile()) && info.uid === process.getuid()
    && !(info.mode & 0o077), 'Owner-only witness paths required');
}
function addSecret(value) {
  if (value) { secrets.add(value); secrets.add(encodeURIComponent(value)); }
}
function publicJSON(value) {
  const text = JSON.stringify(value);
  for (const secret of secrets) assert.ok(!text.includes(secret), 'Private evidence refused');
  assert.ok(!/\bBearer\s+|[?&#](?:token|auth|key|authorization|secret|ticket)=[^\s"&]+/i.test(text),
    'Authenticated evidence refused');
  return text;
}
function jsonFile(path, value, publicEvidence = false) {
  writeFileSync(path, (publicEvidence ? publicJSON(value) : JSON.stringify(value)) + '\n', { flag: 'wx', mode: 0o600 });
}
function journal(name) {
  const fd = openSync(join(receipt, name), 'wx', 0o600);
  files.push(fd);
  return value => appendFileSync(fd, publicJSON({ at: Date.now(), hostId, ...value }) + '\n');
}
function snapshot(reason) { counters({ balancePhase, reason, counts: { ...counts } }); }
function upstreamCount() { return counts.deepseekBalance + counts.gatewayBalance + counts.gatewayStatus; }

// Keep complete lines before scrubbing, as in distribution-ui-host.mjs. Its helpers
// are not exported; importing that executable would start a second stock Host.
function captureOutput(record) {
  const scrub = text => {
    let value = text.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '');
    for (const secret of secrets) value = value.replaceAll(secret, '[credential omitted]');
    return value.replace(/https?:\/\/[^\s<>"']+/gi, '[url omitted]')
      .replace(/\b(?:Bearer\s+|(?:token|authorization|cookie)\s*[:=]\s*)[^\s,;]+/gi, '[authorization omitted]');
  };
  const restorers = [];
  for (const [name, stream] of [['stdout', process.stdout], ['stderr', process.stderr]]) {
    const original = stream.write, decoder = new StringDecoder('utf8');
    let pending = '', overflow = false;
    const line = text => record({ stream: name, text: overflow ? '[oversized log omitted]' : scrub(text) });
    stream.write = function (chunk, encoding, callback) {
      const text = typeof chunk === 'string' ? chunk : decoder.write(chunk);
      for (const part of text.split(/(?<=\n)/)) {
        if (!overflow) pending += part;
        if (pending.length > 65536) { pending = ''; overflow = true; }
        if (part.endsWith('\n')) {
          if (pending.trim() || overflow) line(pending.trimEnd());
          pending = ''; overflow = false;
        }
      }
      const done = typeof encoding === 'function' ? encoding : callback;
      if (done) queueMicrotask(done);
      return true;
    };
    restorers.push(() => {
      pending += decoder.end();
      if (pending || overflow) line(pending);
      stream.write = original;
    });
  }
  return () => { for (const restore of restorers) restore(); };
}

function route(origin, path) {
  if (origin === sources.deepseek.origin && path === sources.deepseek.path)
    return { source: 'deepseek', counter: 'deepseekBalance' };
  if (origin === sources.gateway.origin && path === sources.gateway.path)
    return { source: 'gateway', counter: 'gatewayBalance' };
  if (origin === sources.gateway.origin && path === sources.gateway.statusPath)
    return { source: 'gateway', counter: 'gatewayStatus' };
}
function modelPath(path) { return /\/(?:chat\/completions|completions|messages|responses|models)(?:\/|$|\?)/.test(path); }

// Passive outgoing diagnostics complement receiver arrivals, including failed attempts.
// They do not replace fetch, DNS, TLS, a transport, or an application response.
function observeOutbound() {
  for (const [name, kind] of [['undici:request:create', 'undici'], ['http.client.request.start', 'http']]) {
    const events = channel(name);
    const observe = ({ request }) => {
      try {
        const origin = kind === 'undici' ? String(request.origin)
          : request.protocol + '//' + request.getHeader('host');
        if (request.method === 'CONNECT' && origin === tunnelOrigin && request.path === 'api.deepseek.com:443') return;
        const url = new URL(request.path, origin), match = route(url.origin, url.pathname);
        // Inventory invokes the stock bridge's unauthenticated self-test. It is
        // an internal authorization check, never a billing or model endpoint.
        const guardProbe = kind === 'http' && url.origin === 'http://127.0.0.1:' + serverPort
          && url.pathname === '/dsh-go-guard-canary' && !request.getHeader('authorization') && !request.getHeader('cookie');
        const planned = request.method === 'GET' && !url.search && !url.hash && !url.username && !url.password
          && (guardProbe || (!!match && balancePhase !== 'missing' && activeViews.size > 0 && !changingPhase));
        transport({ balancePhase, phase: 'request', transport: kind, planned,
          source: guardProbe ? 'native-guard' : match?.source ?? 'unplanned',
          method: request.method === 'GET' ? 'GET' : '[unplanned]',
          origin: match || guardProbe ? url.origin : '[unplanned]', path: match || guardProbe ? url.pathname : '[unplanned]',
          nativeRequestIds: [...activeViews] });
        if (!planned) {
          counts.unexpected++;
          if (modelPath(url.pathname)) counts.model++;
          snapshot('unplanned-outgoing-request'); fail('unplanned-outgoing-request');
        }
      } catch { fail('outgoing-observation'); }
    };
    events.subscribe(observe);
    releases.push(() => events.unsubscribe(observe));
  }
}

function serve(source, values, req, res) {
  const origin = sources[source].origin;
  const match = route(origin, req.url);
  const statusRequest = match?.counter === 'gatewayStatus';
  const ownerMatch = statusRequest ? req.headers.authorization === undefined
    : req.headers.authorization === 'Bearer ' + values[source];
  const expectedHost = new URL(origin).host;
  const planned = !!match && req.method === 'GET' && req.headers.host === expectedHost
    && req.socket.remoteAddress === '127.0.0.1' && !req.headers.cookie
    && (!req.headers['content-length'] || req.headers['content-length'] === '0') && !req.headers['transfer-encoding']
    && (source !== 'deepseek' || req.socket.servername === 'api.deepseek.com')
    && ownerMatch && balancePhase !== 'missing' && activeViews.size > 0 && !changingPhase;
  if (match) counts[match.counter]++;
  if (!planned) { counts.unexpected++; if (modelPath(req.url)) counts.model++; }
  const entry = { requestId: ++receiverSerial, balancePhase, source, origin,
    path: match ? req.url : '[unplanned]', method: req.method === 'GET' ? 'GET' : '[unplanned]',
    ownerMatch, authorizationPresent: req.headers.authorization !== undefined,
    nativeRequestIds: [...activeViews], count: match ? counts[match.counter] : counts.unexpected };
  let statusCode = 200, outcome = 'available', body, amount, currency;
  if (!planned) { statusCode = 400; outcome = 'rejected'; body = { success: false }; }
  else if (!statusRequest && balancePhase === 'refused') {
    statusCode = 403; outcome = 'refused'; body = { success: false };
  } else if (statusRequest) {
    outcome = 'configuration';
    body = { success: true, data: { quota_per_unit: 500000, quota_display_type: 'USD' } };
  } else if (source === 'deepseek') {
    amount = balancePhase === 'zero' ? 0 : 12.34; currency = 'CNY';
    body = { is_available: amount !== 0, balance_infos: [{ currency, total_balance: String(amount),
      granted_balance: '0', topped_up_balance: String(amount) }] };
  } else {
    amount = balancePhase === 'zero' ? 0 : 7.5; currency = 'USD';
    body = { success: true, data: { total_available: amount * 500000, total_used: 0, unlimited_quota: false } };
  }
  res.once('finish', () => {
    upstream({ ...entry, statusCode: res.statusCode, outcome, ...(amount === undefined ? {} : { amount, currency }) });
    snapshot('upstream-response');
    if (!planned) fail('unplanned-receiver-request');
  });
  res.once('close', () => {
    if (!res.writableFinished) { upstream({ ...entry, outcome: 'aborted' }); fail('receiver-response-aborted'); }
  });
  req.resume();
  res.writeHead(statusCode, { 'content-type': 'application/json', 'cache-control': 'no-store' }).end(JSON.stringify(body));
}

async function listen(server, port) {
  receivers.push(server);
  server.headersTimeout = 3000; server.requestTimeout = 3000;
  server.on('connection', socket => { sockets.add(socket); socket.once('close', () => sockets.delete(socket)); });
  server.on('error', () => fail('receiver-error'));
  server.on('clientError', (_error, socket) => { counts.unexpected++; fail('invalid-receiver-request'); socket.destroy(); });
  const listening = once(server, 'listening');
  server.listen(port, '127.0.0.1');
  await listening;
}

// Standard HTTP CONNECT transports the unmodified, certificate-verified TLS stream.
// One authority and one local listener only; this cannot proxy arbitrary destinations.
async function startBillingTunnel(tlsPort) {
  const proxy = new URL(tunnelOrigin);
  assert.equal(proxy.origin, tunnelOrigin);
  assert.ok(proxy.protocol === 'http:' && proxy.hostname === '127.0.0.1' && Number(proxy.port) > 1023);
  const server = createServer((_req, res) => { res.writeHead(403).end(); fail('unexpected-proxy-request'); });
  server.on('connect', (req, client, head) => {
    if (req.url !== 'api.deepseek.com:443' || client.remoteAddress !== '127.0.0.1' || !activeViews.size || changingPhase || balancePhase === 'missing') {
      client.end('HTTP/1.1 403 Forbidden\r\n\r\n'); fail('unexpected-connect'); return;
    }
    const target = connectTcp(tlsPort, '127.0.0.1', () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      if (head.length) target.write(head);
      client.pipe(target).pipe(client);
    });
    target.on('error', () => client.destroy()); client.on('error', () => target.destroy());
    client.on('close', () => target.destroy()); target.on('close', () => client.destroy());
  });
  await listen(server, Number(proxy.port));
}

// Observe the actual consumer's socket, not a second fetch or a direct panel call.
// Only bounded, privacy-checked native balance/discovery documents are retained.
function observeHttp(record) {
  const incoming = channel('http.server.request.start');
  let serial = 0;
  const observe = ({ request: req, response: res }) => {
    if (req.socket.localPort !== serverPort) return;
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      const balance = url.pathname === panelPath, discovery = url.pathname === contributionsPath;
      const capture = req.method === 'GET' && (balance || discovery);
      const entry = { requestId: ++serial, balancePhase, method: req.method, path: url.pathname,
        peerAddress: req.socket.remoteAddress, peerPort: req.socket.remotePort };
      if (capture) entry.query = Object.fromEntries(['v', 'app', 'locale', 'surfaces', 'components', 'sessionId', 'messageId']
        .filter(key => url.searchParams.has(key)).map(key => [key, url.searchParams.get(key)]));
      publicJSON(entry);
      if (balance) {
        entry.sessionMatch = entry.query?.sessionId === sessionId;
        entry.authorizationNegativeControl = !url.search && !req.headers.cookie && !req.headers.authorization;
        if (changingPhase || activeViews.size || req.method !== 'GET') fail('unplanned-native-read');
        activeViews.add(entry.requestId);
      }
      if (url.pathname === '/api/session/prompt') {
        counts.prompt++; snapshot('unexpected-prompt'); fail('unexpected-prompt');
      }
      record({ ...entry, phase: 'request' });
      const before = upstreamCount(), chunks = [];
      let size = 0, overflow = false;
      const take = (chunk, encoding) => {
        if (!capture || chunk === undefined || chunk === null || typeof chunk === 'function') return;
        const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
        size += bytes.byteLength;
        if (size > 256 * 1024) { overflow = true; chunks.length = 0; }
        if (!overflow) chunks.push(bytes);
      };
      if (capture) {
        const write = res.write, end = res.end;
        res.write = function (chunk, encoding, callback) { take(chunk, encoding); return write.call(this, chunk, encoding, callback); };
        res.end = function (chunk, encoding, callback) { take(chunk, encoding); return end.call(this, chunk, encoding, callback); };
      }
      res.once('finish', () => {
        try {
          const reply = { ...entry, phase: 'response', statusCode: res.statusCode, bytes: size };
          if (capture && res.statusCode === 200) {
            assert.ok(!overflow, 'Response capture limit exceeded');
            const encoded = Buffer.concat(chunks, size);
            const bytes = res.getHeader('content-encoding') === 'gzip'
              ? gunzipSync(encoded, { maxOutputLength: 256 * 1024 }) : encoded;
            const body = JSON.parse(bytes.toString('utf8'));
            if (balance) {
              assert.ok(entry.sessionMatch && !entry.authorizationNegativeControl, 'Successful balance reads require the native session');
              assert.equal(body.pkg, packageName); assert.equal(body.id, 'balance');
              publicJSON(body); reply.document = body;
              completedViews[entry.balancePhase]++;
            } else {
              reply.balanceContribution = body.plugins.find(plugin => plugin.pkg === packageName) ?? null;
              assert.ok(reply.balanceContribution, 'The stock host must publish its balance contribution');
              publicJSON(reply.balanceContribution);
            }
            reply.bodySha256 = createHash('sha256').update(bytes).digest('hex');
          }
          if (balance) {
            counts.nativeBalance++;
            if (res.statusCode === 401) {
              counts.nativeBalance401++;
              assert.ok(entry.authorizationNegativeControl, 'Expected the separate unauthenticated negative control');
              assert.equal(upstreamCount(), before, 'Unauthorized views must not query balances');
            } else assert.equal(res.statusCode, 200, 'Unexpected balance view status');
          }
          record(reply);
          if (balance) { activeViews.delete(entry.requestId); snapshot('native-response'); }
        } catch {
          activeViews.delete(entry.requestId);
          record({ ...entry, phase: 'response', statusCode: res.statusCode, captureError: 'Native evidence refused' });
          fail('native-response-capture');
        }
      });
      res.once('close', () => {
        if (!res.writableFinished) {
          activeViews.delete(entry.requestId); record({ ...entry, phase: 'aborted' });
          if (balance) fail('native-view-aborted');
        }
      });
    } catch { fail('native-request-observation'); }
  };
  incoming.subscribe(observe);
  releases.push(() => incoming.unsubscribe(observe));
}

try {
  assert.equal(process.argv.length, 4, 'Usage: node test/balance-ui-host.mjs <empty-private-root> <empty-receipts>');
  assert.equal(process.versions.node.split('.')[0], '24', 'Use the pinned Node 24 runtime');
  process.umask(0o077);
  const lane = realpathSync(process.env.M9_LANE);
  root = resolve(process.argv[2]); receipt = resolve(process.argv[3]);
  for (const path of [root, receipt]) {
    assert.ok(inside(lane, path), 'Witness files must stay in the private lane');
    privatePath(path, true); assert.equal(readdirSync(path).length, 0, 'Fresh witness directories required');
  }
  assert.ok(root !== receipt && !inside(root, receipt) && !inside(receipt, root));
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) {
    assert.ok(inside(lane, process.env[key]), 'Private profile paths required'); privatePath(process.env[key], true);
  }
  assert.equal(process.env.HOME, process.env.M9_TEST_HOME);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS', 'XAUTHORITY',
    'SSH_AUTH_SOCK', 'NODE_OPTIONS', 'NODE_PATH', 'NODE_TLS_REJECT_UNAUTHORIZED', 'DEEPSEEK_API_KEY',
    'HTTP_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']) {
    assert.equal(process.env[key], undefined, 'Host must not inherit desktop, credentials, or transport overrides');
  }
  for (const name of ['net', 'mnt', 'pid']) {
    const outer = process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()];
    assert.ok(outer); assert.notEqual(readlinkSync('/proc/self/ns/' + name), outer);
  }
  const tlsFiles = ['NODE_EXTRA_CA_CERTS', 'GXDE_BALANCE_TLS_CERT', 'GXDE_BALANCE_TLS_KEY'].map(key => {
    const path = resolve(process.env[key]);
    assert.ok(inside(lane, path) && !inside(root, path) && !inside(receipt, path));
    privatePath(path, false); return readFileSync(path);
  });
  const [caPEM, cert, key] = tlsFiles;
  const ca = new X509Certificate(caPEM), leaf = new X509Certificate(cert);
  assert.ok(ca.ca && leaf.verify(ca.publicKey)); assert.equal(leaf.checkHost('api.deepseek.com'), 'api.deepseek.com');
  const hostRows = readFileSync('/etc/hosts', 'utf8').split('\n').map(line => line.split('#')[0].trim().split(/\s+/))
    .filter(fields => fields.slice(1).includes('api.deepseek.com'));
  assert.ok(hostRows.length && hostRows.every(fields => fields[0] === '127.0.0.1'), 'Private official-host mapping required');
  const addresses = await lookup('api.deepseek.com', { all: true });
  assert.ok(addresses.length && addresses.every(row => row.address === '127.0.0.1' && row.family === 4));
  writeFileSync(join(root, '.balance-ui-owner'), 'Disposable native balance witness\n', { flag: 'wx', mode: 0o600 });
  ownsRoot = true;
  const refs = { deepseek: 'DEEPSEEK_API_KEY', gateway: 'GXDE_BALANCE_' + randomUUID().replaceAll('-', '') };
  const values = { deepseek: 'synthetic-deepseek-' + randomUUID(), gateway: 'synthetic-gateway-' + randomUUID() };
  for (const value of [...Object.values(refs), ...Object.values(values)]) addSecret(value);
  jsonFile(join(root, 'evidence-denylist.json'), [...Object.values(refs), ...Object.values(values)]);
  lifecycle = journal('lifecycle.jsonl'); counters = journal('counters.jsonl');
  upstream = journal('upstream.jsonl'); transport = journal('transport.jsonl');
  restoreOutput = captureOutput(journal('stock-host.jsonl'));
  lifecycle({ phase: 'start-requested', balancePhase, entrypoint: 'scripts/start-host.mjs', browserUse: false });
  const official = createSecureServer({ key, cert }, (req, res) => serve('deepseek', values, req, res));
  await listen(official, 0);
  await startBillingTunnel(official.address().port);
  const gateway = createServer((req, res) => serve('gateway', values, req, res));
  await listen(gateway, 0); sources.gateway.origin = 'http://127.0.0.1:' + gateway.address().port;
  observeOutbound();
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'directory-picker', 'open-in-app'];
  const overlay = join(root, 'offline.patch.json');
  jsonFile(overlay, [...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: packageName, config: { gateway: { origin: sources.gateway.origin, credentialRef: refs.gateway } } },
  ]);
  const sample = join(root, 'sample'); mkdirSync(sample, { mode: 0o700 }); process.chdir(sample);
  const { startHost } = await import('../scripts/start-host.mjs');
  const { credentialRef } = await import('@deepseek-ai/dsh-credentials');
  const args = ['--no-open', '--host', '127.0.0.1', '--port', '0'];
  host = await startHost({ browserUse: false, args, patchFiles: [overlay] });
  const { ctx } = host;
  const get = name => { const service = ctx.get(name); assert.ok(service, 'Missing native service: ' + name); return service; };
  const profile = get('profileContext');
  assert.equal(profile.name, 'web'); assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  get('dshGo');
  const credentials = get('credentials');
  const nativeRefs = Object.values(refs).map(credentialRef);
  assert.ok((await Promise.all(nativeRefs.map(ref => credentials.describe(ref)))).every(info => !info.configured));
  for (const source of ['deepseek', 'gateway']) await credentials.set(credentialRef(refs[source]), values[source]);
  assert.ok((await Promise.all(nativeRefs.map(ref => credentials.describe(ref))))
    .every(info => info.configured && info.source === 'file'));
  releases.push(ctx.on('llm/stream', () => {
    counts.model++; snapshot('unexpected-model-call'); fail('unexpected-model-call');
    throw new Error('Balance witness forbids inference');
  }, { global: true, prepend: true }));
  releases.push(ctx.on('session/event', (_session, event) => {
    if (event.type === 'user/message') { counts.prompt++; snapshot('unexpected-user-message'); fail('unexpected-user-message'); }
  }, { global: true }));
  const origin = new URL(get('webApp').getAdvertisedUrl());
  serverPort = get('webServer').port;
  assert.equal(origin.protocol, 'http:'); assert.equal(origin.hostname, '127.0.0.1'); assert.equal(Number(origin.port), serverPort);
  observeHttp(journal('requests.jsonl'));
  // Empty native session only. No Workspace view is used as balance evidence.
  const { workspace } = await get('workspaceController').create({ path: sample });
  ({ sessionId } = await get('sessionController').create({ workspaceId: workspace.workspaceId }));
  await get('sessionController').rename({ sessionId, title: sessionTitle });
  const launchUrl = get('connection').authenticatedUrl(origin.href);
  addSecret(launchUrl);
  const launch = new URL(launchUrl);
  for (const value of launch.searchParams.values()) addSecret(value);
  if (launch.hash) addSecret(launch.hash.slice(1));
  jsonFile(join(receipt, 'startup.json'), {
    hostId, node: process.version, profile: profile.name, startedBundles: profile.startedBundles,
    entrypoint: 'scripts/start-host.mjs', browserUse: false, args, offlineDisabledRows: disabled,
    bridge: 'dsh-go-bridge', package: packageName, panel: 'balance', panelTitle: '账户余额', sessionId, sessionTitle, sources,
    seed: 'Empty native workspace/session; synthetic credentials in native managed storage; no inference',
    requestObservation: 'Passive native HTTP responses and outgoing diagnostics; independent private TLS/HTTP receiver arrivals',
    renderer: 'Shipping ExtensionHost -> KitPanel -> KitView -> KitNode',
    isolation: 'Private net/mnt/pid; loopback-only CONNECT carries end-to-end HTTPS with the official hostname and a private CA; gateway is numeric loopback',
    scope: 'Balance plugin documents only; no model prompts, browser, account ledger or Workspace-view proof',
  }, true);
  jsonFile(join(root, 'ready.json'), { launchUrl, sessionId, sessionTitle });
  chmodSync(join(root, 'ready.json'), 0o600);
  snapshot('ready'); lifecycle({ phase: 'ready', balancePhase, pid: process.pid });
  const changePhase = async line => {
    const match = /^phase (zero|refused|missing)$/.exec(line);
    assert.ok(match && !failedCode && !activeViews.size && completedViews[balancePhase] > 0, 'Invalid phase transition');
    const next = match[1]; assert.equal(next, phases[phases.indexOf(balancePhase) + 1], 'Phases must advance in order');
    changingPhase = true;
    if (next === 'missing') {
      for (const ref of nativeRefs) await credentials.unset(ref);
      assert.ok((await Promise.all(nativeRefs.map(ref => credentials.describe(ref)))).every(info => !info.configured));
    }
    balancePhase = next; changingPhase = false;
    snapshot('phase-changed'); lifecycle({ phase: 'phase-changed', balancePhase });
    output('BALANCE_PHASE ' + balancePhase + '\n');
  };
  input = createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false });
  input.on('line', line => { commands = commands.then(() => changePhase(line)).catch(() => fail('phase-command')); });
  input.once('close', () => { void commands.then(() => stop('supervisor-stdin-closed')); });
  output('DISTRIBUTION_HOST_READY\n');
  await stopped.promise;
  await commands;
  assert.ok(!failedCode && !activeViews.size && phases.every(phase => completedViews[phase] > 0), 'Incomplete balance witness');
  assert.ok(counts.nativeBalance401 > 0, 'Native unauthenticated refusal must be observed');
  assert.equal(counts.model, 0); assert.equal(counts.prompt, 0); assert.equal(counts.unexpected, 0);
  snapshot('final'); lifecycle({ phase: 'complete', balancePhase, completedViews });
} catch (error) {
  process.exitCode = 1;
  lifecycle?.({ phase: 'failed', balancePhase, code: failedCode ?? 'host-witness', errorType: error.name });
  errorOutput('BALANCE_HOST_FAILED: see private sanitized host receipts\n');
} finally {
  input?.close(); process.stdin.pause();
  if (ownsRoot) {
    rmSync(join(root, 'ready.json'), { force: true });
    rmSync(join(root, 'evidence-denylist.json'), { force: true });
  }
  try {
    if (host) {
      lifecycle?.({ phase: 'cleanup-requested', balancePhase, reason: stopReason ?? 'startup-failed', naturalProductExit: false });
      await host.shutdown.shutdown(Number(process.exitCode ?? 0));
      lifecycle?.({ phase: 'stock-shutdown-returned', balancePhase, naturalProductExit: false });
    }
  } catch {
    process.exitCode = 1; lifecycle?.({ phase: 'failed', balancePhase, code: 'stock-shutdown' });
  } finally {
    for (const release of releases.reverse()) release();
    for (const socket of sockets) socket.destroy();
    for (const server of receivers) if (server.listening) await new Promise(resolve => server.close(resolve));
    restoreOutput?.();
    for (const fd of files) closeSync(fd);
  }
}
