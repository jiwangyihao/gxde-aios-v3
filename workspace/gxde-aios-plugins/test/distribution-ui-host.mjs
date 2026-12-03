// Focused real-distribution witness. No provider fixture, alternate server, or UI implementation.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { appendFileSync, chmodSync, closeSync, lstatSync, mkdirSync, openSync,
  readdirSync, readlinkSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { gunzipSync } from 'node:zlib';

const packageName = 'gxde-plugin-workspace';
const panelPath = `/dsh-go/v1/views/${packageName}/group`;
const contributionsPath = '/dsh-go/v1/contributions';
const sessionTitle = 'Distribution workspace witness';
const output = process.stdout.write.bind(process.stdout);
const errorOutput = process.stderr.write.bind(process.stderr);
const stopped = Promise.withResolvers();
let stopReason, host, offRequests, restoreOutput, root, receipt;
let ownsRoot = false;
const files = [];
const stop = reason => { stopReason ??= reason; stopped.resolve(); };

function inside(parent, path) {
  const tail = relative(parent, path);
  return tail !== '' && tail !== '..' && !tail.startsWith('../') && !isAbsolute(tail);
}
function privateDirectory(path) {
  assert.equal(realpathSync(path), path, 'Private paths must be canonical');
  const info = lstatSync(path);
  assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077), 'Owner-only directory required');
}
function jsonFile(path, value) {
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
}
function journal(name) {
  const fd = openSync(join(receipt, name), 'wx', 0o600);
  files.push(fd);
  return value => appendFileSync(fd, JSON.stringify({ at: Date.now(), ...value }) + '\n');
}

// Buffer complete log lines before redaction, so a split URL cannot leak its token.
// The native runtime is also configured not to print its authenticated launch URL.
function captureOutput(record) {
  const secrets = new Set();
  const scrub = text => {
    let value = text.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '');
    for (const secret of secrets) value = value.replaceAll(secret, '[credential omitted]');
    return value.replace(/https?:\/\/[^\s<>"']+/gi, '[url omitted]')
      .replace(/\b(Bearer\s+|(?:token|authorization|cookie)\s*[:=]\s*)[^\s,;]+/gi, '$1[credential omitted]');
  };
  const streams = [];
  for (const [name, stream] of [['stdout', process.stdout], ['stderr', process.stderr]]) {
    const original = stream.write;
    const decoder = new StringDecoder('utf8');
    let pending = '';
    const flush = () => {
      const lines = pending.split('\n'); pending = lines.pop();
      for (const line of lines) if (line) record({ stream: name, text: scrub(line) });
    };
    stream.write = function (chunk, encoding, callback) {
      pending += typeof chunk === 'string' ? chunk : decoder.write(chunk);
      flush();
      const done = typeof encoding === 'function' ? encoding : callback;
      if (done) queueMicrotask(done);
      return true;
    };
    streams.push(() => {
      pending += decoder.end();
      if (pending) record({ stream: name, text: scrub(pending) });
      stream.write = original;
    });
  }
  return {
    addSecret: value => { if (value) secrets.add(value); },
    close: () => { for (const restore of streams) restore(); },
  };
}

// Observe Node's actual incoming requests. Only the two non-sensitive native-plugin
// responses are copied; every write/end still goes unchanged to the original socket.
// In particular this observer never fetches a view, calls a panel handler, or supplies
// a response. The request/response pair below therefore belongs to the Qt consumer.
function observeHttp(port, record) {
  const incoming = channel('http.server.request.start');
  let serial = 0;
  const observe = ({ request: req, response: res }) => {
    if (req.socket.localPort !== port) return;
    const url = new URL(req.url, 'http://127.0.0.1');
    const entry = { requestId: ++serial, method: req.method, path: url.pathname };
    const capture = req.method === 'GET' && [panelPath, contributionsPath].includes(url.pathname);
    if (capture) {
      entry.query = Object.fromEntries(['v', 'app', 'locale', 'surfaces', 'components', 'sessionId', 'messageId']
        .filter(key => url.searchParams.has(key)).map(key => [key, url.searchParams.get(key)]));
    }
    record({ ...entry, phase: 'request' });
    const chunks = [];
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
      res.write = function (chunk, encoding, callback) {
        take(chunk, encoding);
        return write.call(this, chunk, encoding, callback);
      };
      res.end = function (chunk, encoding, callback) {
        take(chunk, encoding);
        return end.call(this, chunk, encoding, callback);
      };
    }
    res.once('finish', () => {
      const reply = { ...entry, phase: 'response', statusCode: res.statusCode, bytes: size };
      if (capture && res.statusCode === 200) {
        try {
          assert.ok(!overflow, 'Response capture limit exceeded');
          const encoded = Buffer.concat(chunks, size);
          const bytes = res.getHeader('content-encoding') === 'gzip'
            ? gunzipSync(encoded, { maxOutputLength: 256 * 1024 }) : encoded;
          const body = JSON.parse(bytes.toString('utf8'));
          reply.bodySha256 = createHash('sha256').update(bytes).digest('hex');
          if (url.pathname === panelPath) {
            assert.equal(body.pkg, packageName);
            assert.equal(body.id, 'group');
            // This genuine panel's document contains no principal, token, paths or history.
            assert.ok(['No workspace selected', 'Code workspace'].includes(body.data?.label));
            reply.document = body;
          } else {
            reply.workspaceContribution = body.plugins.find(plugin => plugin.pkg === packageName) ?? null;
          }
        } catch {
          reply.captureError = 'Native plugin response could not be retained as bounded JSON';
        }
      }
      record(reply);
    });
    res.once('close', () => {
      if (!res.writableFinished) record({ ...entry, phase: 'aborted' });
    });
  };
  incoming.subscribe(observe);
  return () => incoming.unsubscribe(observe);
}

let lifecycle;
try {
  assert.equal(process.argv.length, 4, 'Usage: node test/distribution-ui-host.mjs <empty-private-root> <empty-receipt-directory>');
  assert.equal(process.versions.node.split('.')[0], '24', 'Use the pinned Node 24 runtime');
  process.umask(0o077);
  const lane = realpathSync(process.env.M9_LANE);
  root = resolve(process.argv[2]); receipt = resolve(process.argv[3]);
  for (const path of [root, receipt]) {
    assert.ok(inside(lane, path), 'Witness files must stay in the private lane');
    privateDirectory(path);
    assert.equal(readdirSync(path).length, 0, 'Fresh witness directories required');
  }
  for (const key of ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) {
    assert.ok(inside(lane, process.env[key]), 'Private profile paths required');
    privateDirectory(process.env[key]);
  }
  assert.equal(process.env.HOME, process.env.M9_TEST_HOME);
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS', 'XAUTHORITY']) {
    assert.equal(process.env[key], undefined, 'Host must not inherit a desktop or session bus');
  }
  for (const name of ['net', 'mnt', 'pid']) {
    assert.ok(process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()]);
    assert.notEqual(readlinkSync('/proc/self/ns/' + name), process.env['GXDE_DISTRIBUTION_OUTER_' + name.toUpperCase()]);
  }
  writeFileSync(join(root, '.distribution-ui-owner'), 'Disposable distribution witness\n', { flag: 'wx', mode: 0o600 });
  ownsRoot = true;
  lifecycle = journal('lifecycle.jsonl');
  const logs = captureOutput(journal('stock-host.jsonl'));
  restoreOutput = logs.close;
  lifecycle({ phase: 'start-requested', entrypoint: 'scripts/start-host.mjs', profile: 'web', browserUse: false });
  const sample = join(root, 'sample'); mkdirSync(sample, { mode: 0o700 }); process.chdir(sample);
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'directory-picker', 'open-in-app'];
  const overlay = join(root, 'offline.patch.json');
  jsonFile(overlay, [...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]);
  // Isolation is already established before any DSH module is imported. startHost
  // composes the official web/base profile and the actual distribution overlay.
  const { startHost } = await import('../scripts/start-host.mjs');
  const args = ['--no-open', '--host', '127.0.0.1', '--port', '0'];
  host = await startHost({ browserUse: false, args, patchFiles: [overlay] });
  const { ctx } = host;
  const get = name => { const service = ctx.get(name); assert.ok(service, `Missing native service: ${name}`); return service; };
  const profile = get('profileContext');
  assert.equal(profile.name, 'web');
  assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'), 'The official dsh-base bundle must have started');
  const server = get('webServer'), connection = get('connection');
  const origin = new URL(get('webApp').getAdvertisedUrl());
  assert.equal(origin.protocol, 'http:'); assert.equal(origin.hostname, '127.0.0.1');
  assert.equal(Number(origin.port), server.port);
  get('dshGo');
  offRequests = observeHttp(server.port, journal('requests.jsonl'));
  // Synthetic, empty local data through the existing adapter/native controllers.
  // No prompts, model routes, account records, or Portal/Todo state are seeded.
  const { ref } = await get('gxdeWorkspace').openDirectory(sample);
  const session = await get('gxdeWorkspace').createSession(ref);
  await get('sessionController').rename({ sessionId: session.sessionId, title: sessionTitle });
  const launchUrl = connection.authenticatedUrl(origin.href);
  logs.addSecret(launchUrl);
  const launch = new URL(launchUrl);
  for (const value of launch.searchParams.values()) logs.addSecret(value);
  if (launch.hash) logs.addSecret(launch.hash.slice(1));
  jsonFile(join(receipt, 'startup.json'), {
    node: process.version, profile: profile.name, startedBundles: profile.startedBundles,
    entrypoint: 'scripts/start-host.mjs', browserUse: false, args, offlineDisabledRows: disabled,
    bridge: 'dsh-go-bridge', package: packageName, panel: 'group', sessionId: session.sessionId, sessionTitle,
    seed: 'Empty local workspace and session created through gxdeWorkspace / native controllers; no inference',
    requestObservation: 'Node http.server.request.start; transparent capture of actual Qt HTTP responses, no observer HTTP client',
    renderer: 'Shipping ExtensionHost -> KitPanel -> KitView -> KitNode',
    scope: 'Native distribution plugin document only; no Portal/Todo storage or lifecycle migration claim',
  });
  jsonFile(join(root, 'ready.json'), { launchUrl, sessionId: session.sessionId, sessionTitle });
  chmodSync(join(root, 'ready.json'), 0o600);
  lifecycle({ phase: 'ready', pid: process.pid });
  process.stdin.on('data', data => { if (data.toString().trim() === 'quit') stop('supervisor-quit'); });
  process.stdin.once('end', () => stop('supervisor-stdin-closed'));
  process.stdin.resume();
  output('DISTRIBUTION_HOST_READY\n');
  await stopped.promise;
} catch (error) {
  process.exitCode = 1;
  lifecycle?.({ phase: 'failed', errorType: error.name });
  errorOutput('DISTRIBUTION_HOST_FAILED: see private sanitized host receipts\n');
} finally {
  if (ownsRoot) rmSync(join(root, 'ready.json'), { force: true });
  if (host) {
    lifecycle?.({ phase: 'cleanup-requested', reason: stopReason ?? 'startup-failed', naturalProductExit: false });
    await host.shutdown.shutdown(Number(process.exitCode ?? 0));
    lifecycle?.({ phase: 'stock-shutdown-returned', naturalProductExit: false });
  }
  offRequests?.();
  process.stdin.pause();
  restoreOutput?.();
  for (const fd of files) closeSync(fd);
}
