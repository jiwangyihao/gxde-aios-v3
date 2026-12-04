// Passive witness for the unchanged upstream Usage package on the stock host.
// Never calls a panel/data handler, opens an HTTP client, or replaces a response.
import assert from 'node:assert/strict';
import { channel } from 'node:diagnostics_channel';
import { createHash } from 'node:crypto';
import { appendFileSync, copyFileSync, existsSync, lstatSync, mkdirSync, readFileSync,
  readdirSync, readlinkSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { gunzipSync } from 'node:zlib';

const PACKAGE = 'dsh-go-example-usage';
const VIEW = `/dsh-go/v1/views/${PACKAGE}/usage`;
const CONTRIBUTIONS = '/dsh-go/v1/contributions';
const SESSION_TITLE = 'Installed usage acceptance';
const output = process.stdout.write.bind(process.stdout);
const errors = process.stderr.write.bind(process.stderr);
// Stock launch diagnostics may contain capabilities. Do not retain them, even
// temporarily; only fixed supervisor messages and allowlisted receipts escape.
for (const stream of [process.stdout, process.stderr]) {
  stream.write = function (_chunk, encoding, callback) {
    const done = typeof encoding === 'function' ? encoding : callback;
    if (done) queueMicrotask(done);
    return true;
  };
}
const stopped = Promise.withResolvers();
const counters = { requests: 0, authenticated: 0, panelRequests: 0, invokes: 0,
  modelRequests: 0, userMessages: 0 };
let stage = 'arguments', host, input, readyPath, unsubscribe, receipt, scenario;
let sequence = 0, stopReason, shutdownReturned = false;
const stop = reason => { stopReason ??= reason; stopped.resolve(); };
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
function json(path, value) {
  writeFileSync(path, JSON.stringify(value, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
}
function record(file, value) {
  appendFileSync(join(receipt, file), JSON.stringify({ schemaVersion: 1, at: Date.now(), ...value }) + '\n', { mode: 0o600 });
}
function inside(parent, path) {
  const tail = relative(parent, path);
  return tail !== '' && tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail);
}
function fresh(path) {
  if (!existsSync(path)) mkdirSync(path, { mode: 0o700 });
  const info = lstatSync(path);
  assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077));
  assert.equal(realpathSync(path), path);
  assert.equal(readdirSync(path).length, 0);
}
function fingerprint(root, leaf) {
  const path = realpathSync(join(root, leaf));
  assert.ok(inside(root, path));
  return { path: leaf, sha256: sha256(readFileSync(path)) };
}
function bodyTap() {
  let chunks = [], length = 0, overflow = false;
  return {
    take(chunk, encoding) {
      if (chunk == null || typeof chunk === 'function' || overflow) return;
      const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
      length += bytes.byteLength;
      if (length > 256 * 1024) { overflow = true; chunks = []; }
      else chunks.push(bytes);
    },
    finish(encoding) {
      assert.ok(!overflow && length > 0);
      const wire = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, length);
      let bytes = wire;
      if (encoding === 'gzip') bytes = gunzipSync(wire, { maxOutputLength: 256 * 1024 });
      else assert.ok(encoding === undefined || encoding === 'identity');
      return { value: JSON.parse(bytes.toString('utf8')), bytes: length, wireSha256: sha256(wire) };
    },
  };
}
function chartFrom(document) {
  assert.equal(document.pkg, PACKAGE); assert.equal(document.id, 'usage');
  assert.equal(document.view?.type, 'stack');
  const charts = document.view.children.filter(node => node.type === 'chart');
  assert.equal(charts.length, 1);
  const chart = charts[0];
  assert.equal(chart.kind, 'bar');
  assert.deepEqual(chart.categories, { $: 'data.week.labels' });
  assert.deepEqual(chart.series, [{ name: 'tokens', values: { $: 'data.week.values' } }]);
  const { labels, values } = document.data.week;
  assert.ok(Array.isArray(labels) && labels.length === 7 && labels.every(label => typeof label === 'string'));
  assert.ok(Array.isArray(values) && values.length === labels.length
    && values.every(value => Number.isFinite(value) && value >= 0));
  return { kind: chart.kind, caption: chart.caption, series: 'tokens',
    source: 'Original authenticated native GET response; bindings resolved only for comparison',
    readings: labels.map((category, index) => ({ category, value: values[index],
      text: category + ': ' + String(values[index]),
      accessibleName: 'tokens · ' + category + ': ' + String(values[index]) })) };
}
function observe(port, connection) {
  const incoming = channel('http.server.request.start');
  let requestId = 0;
  const observer = ({ request, response }) => {
    if (request.socket.localPort !== port) return;
    const pathname = new URL(request.url, 'http://127.0.0.1').pathname;
    const target = pathname === VIEW || pathname === CONTRIBUTIONS;
    const rejection = connection.requestRejection(request);
    counters.requests++;
    if (rejection === undefined) counters.authenticated++;
    if (pathname === VIEW) counters.panelRequests++;
    if (pathname === '/dsh-go/v1/invoke') counters.invokes++;
    const entry = { requestId: ++requestId, method: request.method,
      path: target ? pathname : pathname === '/dsh-go/v1/invoke' ? pathname : '/[other]',
      peerAddress: request.socket.remoteAddress, peerPort: request.socket.remotePort,
      authentication: rejection === undefined ? 'authenticated' : 'rejected', guardRejection: rejection ?? null };
    record('events.jsonl', { ...entry, sequence: ++sequence, phase: 'request' });
    const tap = target && request.method === 'GET' ? bodyTap() : null;
    if (tap) {
      const write = response.write, end = response.end;
      response.write = function (chunk, encoding, callback) {
        tap.take(chunk, encoding);
        return write.call(this, chunk, encoding, callback);
      };
      response.end = function (chunk, encoding, callback) {
        tap.take(chunk, encoding);
        return end.call(this, chunk, encoding, callback);
      };
    }
    let completed = false;
    function complete(phase) {
      if (completed) return;
      completed = true;
      const row = { ...entry, sequence: ++sequence, phase, statusCode: response.statusCode };
      if (tap && phase === 'response' && response.statusCode === 200) {
        try {
          const body = tap.finish(response.getHeader('content-encoding'));
          Object.assign(row, { bytes: body.bytes, wireSha256: body.wireSha256 });
          if (pathname === VIEW) {
            row.chart = chartFrom(body.value);
            // The unchanged Usage document has no auth/session fields. Retain the
            // real view and aggregate data, not a reconstructed service result.
            row.document = { v: body.value.v, pkg: body.value.pkg, id: body.value.id,
              title: body.value.title, view: body.value.view, data: body.value.data,
              rev: body.value.rev, live: body.value.live, issues: body.value.issues };
          } else {
            assert.ok(Array.isArray(body.value.plugins));
            row.plugins = body.value.plugins.map(plugin => ({ pkg: plugin.pkg, version: plugin.version,
              title: plugin.title, native: plugin.native, state: plugin.state,
              contributes: { panels: (plugin.contributes?.panels ?? []).map(panel => ({ id: panel.id,
                title: panel.title, placement: panel.placement })) } }));
          }
        } catch {
          row.captureError = 'Original response was not the expected bounded upstream native document';
        }
      }
      record('events.jsonl', row);
    }
    response.once('finish', () => complete('response'));
    response.once('close', () => { if (!response.writableFinished) complete('aborted'); });
  };
  incoming.subscribe(observer);
  return () => incoming.unsubscribe(observer);
}
process.once('exit', exitCode => {
  if (receipt) record('lifecycle.jsonl', { phase: 'process-exited', exitCode, shutdownReturned, counters });
});

try {
  assert.equal(process.argv.length, 8,
    'Usage: installed_usage_host.mjs runtime plugin state receipts scenario ledger-or-dash');
  process.umask(0o077);
  const [runtimeArg, pluginArg, stateArg, receiptsArg, selectedScenario, ledger] = process.argv.slice(2);
  scenario = selectedScenario;
  assert.ok(['stock-default', 'installed-empty', 'installed-ledger'].includes(scenario));
  const runtime = realpathSync(runtimeArg), plugin = realpathSync(pluginArg);
  const state = resolve(stateArg);
  receipt = resolve(receiptsArg);
  fresh(state); fresh(receipt);
  assert.equal(realpathSync(process.execPath), realpathSync(join(runtime, 'node_modules/node/bin/node')));
  stage = 'private-environment';
  assert.equal(process.platform, 'linux');
  assert.ok(Object.entries(networkInterfaces()).every(([name, addresses]) => name === 'lo'
    && addresses.every(address => address.internal)));
  const namespaces = Object.fromEntries(['net', 'mnt', 'pid'].map(name => [name, readlinkSync('/proc/self/ns/' + name)]));
  for (const name of Object.keys(namespaces)) assert.notEqual(namespaces[name], process.env['USAGE_OUTER_' + name.toUpperCase()]);
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, { PATH: dirname(process.execPath) + ':/usr/bin:/bin', LANG: 'C.UTF-8',
    LC_ALL: 'C.UTF-8', TZ: 'UTC', NO_COLOR: '1', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true' });
  for (const [key, leaf] of Object.entries({ HOME: 'home', DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents',
    XDG_CONFIG_HOME: 'config', XDG_DATA_HOME: 'data', XDG_CACHE_HOME: 'cache', XDG_STATE_HOME: 'state',
    XDG_RUNTIME_DIR: 'run', TMPDIR: 'tmp' })) {
    process.env[key] = join(state, leaf); mkdirSync(process.env[key], { mode: 0o700 });
  }
  const workspace = join(state, 'workspace'); mkdirSync(workspace, { mode: 0o700 }); process.chdir(workspace);
  const ledgerPath = join(process.env.DSH_HOME, 'cache', PACKAGE, 'days.json');
  assert.ok(!existsSync(ledgerPath));
  let ledgerInput = { source: 'fresh empty profile; no ledger supplied', existsBeforeStart: false };
  if (scenario === 'installed-ledger') {
    assert.notEqual(ledger, '-');
    mkdirSync(dirname(ledgerPath), { mode: 0o700, recursive: true });
    copyFileSync(ledger, ledgerPath);
    ledgerInput = { source: 'explicit preconfigured aggregate ledger; not observed model calls', existsBeforeStart: true,
      sha256: sha256(readFileSync(ledgerPath)), size: lstatSync(ledgerPath).size };
  } else assert.equal(ledger, '-');
  const require = createRequire(join(runtime, 'package.json'));
  function metadata(specifier, expected = specifier) {
    const entry = realpathSync(require.resolve(specifier));
    assert.ok(inside(runtime, entry));
    let directory = dirname(entry);
    while (inside(runtime, directory) && !existsSync(join(directory, 'package.json'))) directory = dirname(directory);
    const manifest = JSON.parse(readFileSync(join(directory, 'package.json'), 'utf8'));
    assert.equal(manifest.name, expected);
    return { entry, manifest };
  }
  const manifest = JSON.parse(readFileSync(join(plugin, 'package.json'), 'utf8'));
  assert.equal(manifest.name, PACKAGE); assert.equal(manifest.version, '0.1.0');
  const entry = realpathSync(join(plugin, manifest.main)); assert.ok(inside(plugin, entry));
  const distribution = JSON.parse(readFileSync(join(runtime, 'gxde-host-runtime.json'), 'utf8'));
  assert.ok(!(PACKAGE in distribution.versions), 'Usage is an ecosystem addition, not stock default distribution');
  const bridge = metadata('dsh-go-bridge'), cli = metadata('@deepseek-ai/dsh/profile-boot', '@deepseek-ai/dsh');
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app'];
  const patches = [...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }];
  stage = 'official-bundle-registration';
  let registration = { selected: false, packagePresentInStockManifest: false };
  if (scenario !== 'stock-default') {
    const { loadOverlayPatches } = await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-app-boot')).href);
    const patchPath = realpathSync(join(plugin, manifest.dsh.bundle.patch));
    assert.ok(inside(plugin, patchPath));
    const bundle = loadOverlayPatches('dsh', patchPath);
    assert.equal(bundle.length, 1); assert.equal(bundle[0].insert.length, 1);
    const row = bundle[0].insert[0];
    assert.equal(row.id, PACKAGE); assert.equal(row.name, PACKAGE);
    // Same package-owned bundle registration and absolute entry resolution as
    // stock scripts/local-profile.mjs. No CLI/package-manager/network install.
    row.name = entry;
    patches.push(...bundle);
    registration = { selected: true, packagePresentInStockManifest: false,
      method: 'loadOverlayPatches(dsh, package.dsh.bundle.patch) -> startHost.patchFiles -> official Loader',
      resolution: 'Package row name resolved to installed main; package files unchanged',
      cliPackageManagerUsed: false, patch: patchPath, entry };
  }
  const overlay = join(state, 'offline-and-package.patch.json'); json(overlay, patches);
  stage = 'stock-host-start';
  record('lifecycle.jsonl', { phase: 'start-requested', scenario });
  const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href);
  host = await startHost({ browserUse: false,
    args: ['--no-open', '--host', '127.0.0.1', '--port', '0'], patchFiles: [overlay] });
  const get = name => { const value = host.ctx.get(name); assert.ok(value); return value; };
  const profile = get('profileContext'), connection = get('connection'), server = get('webServer');
  assert.equal(profile.name, 'web'); assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  assert.equal(connection.allowsRemoteAuthorities, false); get('dshGo');
  const origin = new URL(get('webApp').getAdvertisedUrl());
  assert.equal(origin.protocol, 'http:'); assert.equal(origin.hostname, '127.0.0.1');
  assert.equal(Number(origin.port), server.port);
  stage = 'active-official-loader-chain';
  const entries = [...get('loader').entries()];
  function active(path) {
    return entries.find(item => !item.disabled && item.fiber && (item.options?.name === path
      || (typeof item.options?.name === 'string' && item.options.name.startsWith('file:')
        && fileURLToPath(item.options.name) === path)));
  }
  assert.ok(active(bridge.entry));
  assert.equal(Boolean(active(entry)), scenario !== 'stock-default');
  host.ctx.on('llm/stream', (_request, next) => { counters.modelRequests++; return next(); }, { global: true });
  host.ctx.on('session/event', (_session, event) => {
    if (event.type === 'user/message' && event.data?.source?.kind === 'user') counters.userMessages++;
  }, { global: true });
  // An empty real session makes the official session-tab route available. It
  // has no assistant messages and is never sent a prompt or a fake usage event.
  const adapter = get('gxdeWorkspace');
  const { ref } = await adapter.openDirectory(workspace);
  const { sessionId } = await adapter.createSession(ref);
  await get('sessionController').rename({ sessionId, title: SESSION_TITLE });
  unsubscribe = observe(server.port, connection);
  const versions = { node: process.versions.node, [cli.manifest.name]: cli.manifest.version,
    [bridge.manifest.name]: bridge.manifest.version };
  for (const name of profile.startedBundles) versions[name] = metadata(name).manifest.version;
  if (registration.selected) versions[PACKAGE] = manifest.version;
  json(join(receipt, 'startup.json'), { schemaVersion: 1, scenario, profile: profile.name,
    startedBundles: profile.startedBundles, versions, hostPort: server.port, hostPid: process.pid,
    manifest, registration, ledgerInput, namespaces, offlineDisabledRows: disabled,
    packageFiles: ['package.json', 'cordis.patch.yml', 'lib/index.js', 'lib/view.js', 'lib/ledger.js', 'lib/tally.js']
      .map(path => fingerprint(plugin, path)),
    runtimeFiles: ['gxde-host-runtime.json', 'scripts/start-host.mjs', 'scripts/local-profile.mjs',
      relative(runtime, bridge.entry), relative(runtime, cli.entry)].map(path => fingerprint(runtime, path)),
    pluginChain: [{ package: bridge.manifest.name, version: bridge.manifest.version, entry: bridge.entry, active: true },
      { package: PACKAGE, version: manifest.version, entry, active: Boolean(active(entry)) }],
    observation: 'Pass-through HTTP byte tap plus Connection.requestRejection; no observer HTTP client',
    dataOrigin: 'Unmodified upstream usageView/usageData/Ledger, not a synthetic chart vector',
    session: { title: SESSION_TITLE, createdBy: 'official gxdeWorkspace.createSession', empty: true } });
  readyPath = join(state, 'ready.json');
  json(readyPath, { launchUrl: connection.authenticatedUrl(origin.href), sessionTitle: SESSION_TITLE });
  stage = 'supervisor';
  input = createInterface({ input: process.stdin, terminal: false });
  input.on('line', value => {
    if (value.trim() === 'quit') stop('supervisor-quit');
    else if (value.trim()) { process.exitCode = 1; stop('invalid-command'); }
  });
  input.once('close', () => stop('supervisor-stdin-closed'));
  record('lifecycle.jsonl', { phase: 'ready' }); output('INSTALLED_USAGE_READY\n');
  await stopped.promise;
} catch (error) {
  process.exitCode = 1;
  if (receipt) record('lifecycle.jsonl', { phase: 'failed', stage, errorType: error?.name ?? 'Error' });
  errors('INSTALLED_USAGE_FAILED: ' + stage + '\n');
} finally {
  if (readyPath) rmSync(readyPath, { force: true });
  input?.close(); process.stdin.pause(); unsubscribe?.();
  if (host) {
    record('lifecycle.jsonl', { phase: 'cleanup-requested', reason: stopReason ?? 'startup-failed', counters });
    await host.shutdown.shutdown(Number(process.exitCode ?? 0));
    shutdownReturned = true;
    record('lifecycle.jsonl', { phase: 'stock-shutdown-returned' });
  }
}
