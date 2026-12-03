// F107 installed-package consumer. The parent owns isolation and invokes pinned Node:
//   installed-host.mjs <managed-runtime> <packed-tgz> <fresh|cold>
// No checkout imports, handler imports, fabricated services, or direct grant-file writes.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { access, cp, link, lstat, mkdir, readFile, readlink, realpath, rename, rm, symlink, unlink, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { delimiter, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { gunzipSync } from 'node:zlib';

const NAME = 'gxde-plugin-readme-digest', VERSION = '0.1.0', ROW = 'gxde-readme-digest';
const COMMAND = 'readme-digest', DEFINITION = NAME + '/' + COMMAND;
const DSH = '0.2.2-rc.1', NODE = 'v24.12.0', PNPM = '10.28.2';
const roles = ['authorized', 'peer'];
let stage = 'arguments', assertion = 'arguments', host;
const report = {
  schemaVersion: 1, mode: ['fresh', 'cold'].includes(process.argv[4]) ? process.argv[4] : 'invalid', ok: false,
  node: process.version, dsh: DSH, package: { name: NAME, version: VERSION, rowId: ROW, definitionId: DEFINITION },
  scope: 'package-scoped-cooperative-node-cordis', results: {}, receipts: [], changes: [], settings: { writes: [] }, events: {},
  counts: { commandCalls: 0, success: 0, error: 0, absent: 0, pairedCommands: 0, durableCommands: 0,
    turnStarts: 0, modelRequests: 0, toolResults: 0, sessionsCreated: 0, packageAdds: 0, packageRemoves: 0, commandPrivateLeaks: 0 },
};
function check(value, label) { assertion = label; assert.ok(value, label); }
function equal(actual, expected, label) { assertion = label; assert.deepEqual(actual, expected, label); }
const json = async path => JSON.parse(await readFile(path, 'utf8'));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const inside = (root, path) => {
  const part = relative(root, path);
  return part !== '' && part !== '..' && !part.startsWith('..' + sep) && !isAbsolute(part);
};
async function exists(path) {
  try { await lstat(path); return true; }
  catch (error) { if (error.code === 'ENOENT') return false; throw error; }
}

// The host and real pnpm may print startup URLs, paths or diagnostics. Never forward
// those bytes; only the allowlisted receipt below crosses the child stdout boundary.
// Inspect command-time output before discarding it, including split writes.
const output = process.stdout.write.bind(process.stdout), errorOutput = process.stderr.write.bind(process.stderr), privateValues = new Set();
const outputBytes = { stdout: 0, stderr: 0 };
let inspectingCommand = false, commandTail = '';
function containsPrivate(value) {
  for (const needle of privateValues) if (needle && value.includes(needle)) return true;
  return false;
}
for (const [name, stream] of [['stdout', process.stdout], ['stderr', process.stderr]]) {
  stream.write = (chunk, encoding, callback) => {
    const text = typeof chunk === 'string' ? chunk : Buffer.from(chunk).toString();
    outputBytes[name] += Buffer.byteLength(text);
    if (inspectingCommand) {
      const joined = commandTail + text;
      if (containsPrivate(joined)) report.counts.commandPrivateLeaks++;
      commandTail = joined.slice(-4096);
    }
    const done = typeof encoding === 'function' ? encoding : callback;
    if (typeof done === 'function') queueMicrotask(done);
    return true;
  };
}
function safeText(value, label) {
  check(typeof value === 'string' && value.length > 0 && value.length <= 256, label + '-bounded');
  check(!containsPrivate(value) && !/[\r\n\0]|https?:\/\//i.test(value), label + '-private');
}
function diagnostic(error) {
  const code = ['ERR_ASSERTION', 'ENOENT', 'EACCES', 'ETIMEDOUT', 'ABORT_ERR'].includes(error?.code) ? error.code : 'native-error';
  const line = /installed-host\.mjs:(\d+):\d+/.exec(String(error?.stack ?? ''))?.[1];
  return { stage, assertion, code, ...(line ? { line: Number(line) } : {}) };
}

// Read only the manifest in the real npm archive. Nothing is extracted into the
// profile: installBundle receives the original absolute tarball, not a stand-in.
async function packedManifest(path) {
  const packed = await readFile(path);
  const tar = gunzipSync(packed, { maxOutputLength: 4 * 1024 * 1024 });
  let manifest;
  for (let offset = 0; offset + 512 <= tar.length;) {
    const header = tar.subarray(offset, offset + 512);
    if (header.every(byte => byte === 0)) break;
    const field = (from, to) => header.subarray(from, to).toString('utf8').replace(/\0.*$/s, '').trim();
    const name = [field(345, 500), field(0, 100)].filter(Boolean).join('/');
    const sizeText = field(124, 136);
    check(/^[0-7]+$/.test(sizeText), 'archive-octal-size');
    const size = Number.parseInt(sizeText, 8);
    check(offset + 512 + size <= tar.length, 'archive-bounded-member');
    if (name === 'package/package.json') {
      check(manifest === undefined && size <= 65536 && [0, 48].includes(header[156]), 'archive-single-manifest');
      manifest = JSON.parse(tar.subarray(offset + 512, offset + 512 + size).toString('utf8'));
    }
    offset += 512 + Math.ceil(size / 512) * 512;
  }
  check(manifest !== undefined, 'archive-manifest-present');
  equal(manifest.name, NAME, 'archive-package-name');
  equal(manifest.version, VERSION, 'archive-package-version');
  check(typeof manifest.dsh?.bundle?.patch === 'string', 'archive-standard-bundle');
  return { manifest, sha256: digest(packed) };
}
async function executable(name) {
  for (const directory of (process.env.PATH ?? '').split(delimiter)) {
    if (!isAbsolute(directory)) continue;
    const candidate = join(directory, name);
    try { await access(candidate, constants.X_OK); return await realpath(candidate); }
    catch (error) { if (error.code !== 'ENOENT' && error.code !== 'EACCES') throw error; }
  }
  check(false, 'pinned-' + name + '-on-path');
}

async function prepare(runtimePath, tarball, mode) {
  stage = 'isolation';
  equal(process.platform, 'linux', 'linux-only');
  equal(process.version, NODE, 'pinned-node-version');
  check(isAbsolute(runtimePath) && isAbsolute(tarball), 'absolute-artifacts');
  check(typeof process.env.HOME === 'string' && isAbsolute(process.env.HOME), 'private-home');
  const home = resolve(process.env.HOME);
  equal(process.cwd(), home, 'home-is-working-directory');
  process.umask(0o077);
  for (const namespace of ['net', 'pid']) {
    const outer = process.env['GXDE_OUTER_' + namespace.toUpperCase()];
    check(typeof outer === 'string' && outer.length > 0, 'outer-' + namespace + '-witness');
    check(await readlink('/proc/self/ns/' + namespace) !== outer, 'private-' + namespace + '-namespace');
  }
  equal(Object.keys(networkInterfaces()), ['lo'], 'loopback-only-network');
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'AT_SPI_BUS_ADDRESS', 'XAUTHORITY', 'NODE_OPTIONS', 'NODE_PATH']) {
    equal(process.env[key], undefined, 'no-inherited-' + key.toLowerCase());
  }
  privateValues.add(home); privateValues.add(runtimePath); privateValues.add(tarball);
  for (const key of ['DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR']) {
    const path = process.env[key];
    check(typeof path === 'string' && isAbsolute(path) && inside(home, path), 'private-' + key.toLowerCase());
    await mkdir(path, { recursive: true, mode: 0o700 });
    check(inside(home, await realpath(path)), 'canonical-' + key.toLowerCase());
  }
  const npmSetting = key => process.env['NPM_CONFIG_' + key] ?? process.env['npm_config_' + key.toLowerCase()];
  equal(npmSetting('OFFLINE'), 'true', 'pnpm-offline-environment');
  const sessionBus = process.env.DBUS_SESSION_BUS_ADDRESS;
  if (sessionBus !== undefined) {
    check(sessionBus.startsWith('unix:path='), 'private-session-bus-transport');
    const socket = sessionBus.slice('unix:path='.length).split(',')[0];
    check(socket.startsWith('/tmp/dbus-') || inside(home, socket), 'private-session-bus-socket');
    privateValues.add(sessionBus);
  }
  equal(npmSetting('IGNORE_SCRIPTS'), 'true', 'pnpm-no-install-scripts');
  for (const [key, fallback] of [['USERCONFIG', 'f107-user.npmrc'], ['GLOBALCONFIG', 'f107-global.npmrc'], ['CACHE', 'f107-npm-cache']]) {
    const configured = npmSetting(key), path = configured ?? join(process.env.XDG_CONFIG_HOME, fallback);
    check(isAbsolute(path) && inside(home, path), 'private-npm-' + key.toLowerCase());
    if (configured === undefined) {
      process.env['NPM_CONFIG_' + key] = path;
      if (key === 'CACHE') await mkdir(path, { recursive: true, mode: 0o700 });
      else if (mode === 'fresh') await writeFile(path, '', { flag: 'wx', mode: 0o600 });
      else check(await exists(path), 'cold-private-npm-config');
    }
  }
  process.env.CHOKIDAR_USEPOLLING = 'true';
  process.env.DSH_TELEMETRY_DISABLED = '1'; process.env.OTEL_SDK_DISABLED = 'true';

  stage = 'runtime';
  const { installedRuntime, requireInstalledHost, runtimeFile, runtimeModule } = await import(pathToFileURL(join(runtimePath, 'scripts/runtime-manifest.mjs')).href);
  const runtime = installedRuntime(runtimePath);
  check(runtime !== null, 'managed-runtime-manifest');
  requireInstalledHost(runtime);
  equal(await realpath(process.execPath), runtimeFile(runtime, runtime.manifest.node, 'Node executable', true), 'managed-node-executable');
  equal(await executable('node'), await realpath(process.execPath), 'child-pnpm-pinned-node');
  const packageOf = async name => {
    const path = runtimeModule(runtime, name + '/package.json');
    const manifest = await json(path);
    equal(manifest.name, name, 'runtime-package-identity');
    return { path: dirname(path), manifest };
  };
  equal((await packageOf('@deepseek-ai/dsh')).manifest.version, DSH, 'fixed-dsh-version');
  const pnpmCommand = await executable('pnpm'), pnpmRoot = dirname(dirname(pnpmCommand));
  const pnpmManifest = await json(join(pnpmRoot, 'package.json'));
  equal(pnpmManifest.name, 'pnpm', 'real-pnpm-package'); equal(pnpmManifest.version, PNPM, 'pinned-pnpm-version');
  equal(await realpath(join(pnpmRoot, pnpmManifest.bin.pnpm)), pnpmCommand, 'real-pnpm-entrypoint');
  report.pnpm = PNPM;
  const archive = await packedManifest(tarball);
  report.package.tarballSha256 = archive.sha256;
  const { prepareProfile } = await import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot')).href);
  const fixture = join(home, 'f107');
  if (mode === 'fresh') await mkdir(fixture, { mode: 0o700 });
  else check((await lstat(fixture)).isDirectory(), 'cold-fixture-present');
  const profile = prepareProfile('web');
  check(inside(process.env.DSH_HOME, profile.dir) && inside(home, await realpath(profile.dir)), 'private-profile');
  const manifestPath = join(profile.dir, 'package.json'), packagePath = join(profile.dir, 'node_modules', NAME);
  const profileManifest = await json(manifestPath);
  check(!Object.hasOwn(profileManifest.dependencies ?? {}, NAME), 'package-not-preinstalled');
  check(!profileManifest.dsh.profile.bundles.includes(NAME), 'bundle-not-preselected');
  equal(await exists(packagePath), false, 'package-link-not-precreated');
  const statePath = join(fixture, 'state.json');
  const state = mode === 'cold' ? await json(statePath) : { schemaVersion: 1, completed: false, tarballSha256: archive.sha256, sessions: {}, permissions: {}, receipts: [], events: {} };
  if (mode === 'cold') {
    equal(state.schemaVersion, 1, 'cold-state-version'); equal(state.completed, true, 'fresh-completed-before-cold');
    equal(state.tarballSha256, archive.sha256, 'same-packed-artifact');
  }

  stage = 'prerequisites';
  report.prerequisites = [];
  if (mode === 'fresh') {
    profileManifest.dependencies ??= {};
    const peerInputs = join(fixture, 'peer-inputs');
    await mkdir(peerInputs, { mode: 0o700 });
    await symlink(join(runtimePath, 'node_modules'), join(peerInputs, 'node_modules'), 'dir');
    for (const [name, version] of Object.entries(archive.manifest.peerDependencies)) {
      const installed = await packageOf(name);
      equal(installed.manifest.version, version, 'host-supplies-pinned-peer');
      // pnpm chmods linked bin targets. Give it a private copy of such a peer,
      // never write access to the installed Host or a stripped package manifest.
      const copyBins = !!installed.manifest.bin;
      const input = copyBins ? join(peerInputs, name) : installed.path;
      if (copyBins) {
        await mkdir(dirname(input), { recursive: true, mode: 0o700 });
        await cp(installed.path, input, { recursive: true, verbatimSymlinks: true });
      }
      const spec = 'link:' + relative(profile.dir, input);
      profileManifest.dependencies[name] = spec;
      const target = join(profile.dir, 'node_modules', name);
      await mkdir(dirname(target), { recursive: true, mode: 0o700 });
      await symlink(input, target, 'dir');
      report.prerequisites.push({ name, version: installed.manifest.version, source: copyBins ? 'private-copy-of-managed-peer' : 'real-managed-runtime-link' });
    }
    profileManifest.packageManager = 'pnpm@' + PNPM;
    await writeFile(manifestPath, JSON.stringify(profileManifest, null, 2) + '\n', { mode: 0o600 });
    const npmrc = ['offline=true', 'ignore-scripts=true', 'audit=false', 'fund=false', 'update-notifier=false',
      'auto-install-peers=false', 'strict-peer-dependencies=true', 'manage-package-manager-versions=false',
      'store-dir=' + join(fixture, 'pnpm-store'), 'cache-dir=' + join(fixture, 'pnpm-cache'),
      'state-dir=' + join(fixture, 'pnpm-state')].join('\n') + '\n';
    await writeFile(join(profile.dir, '.npmrc'), npmrc, { flag: 'wx', mode: 0o600 });
    for (const role of roles) {
      const directory = join(fixture, role), body = 'private-readme-' + role + '-' + randomUUID() + '\n';
      await mkdir(directory, { mode: 0o700 });
      await writeFile(join(directory, 'README.md'), body, { flag: 'wx', mode: 0o600 });
      privateValues.add(body.trim());
      state[role + 'Digest'] = digest(body) + '  README.md';
    }
  }
  const directories = Object.fromEntries(roles.map(role => [role, join(fixture, role)]));
  for (const path of Object.values(directories)) privateValues.add(path);
  const overlay = join(fixture, 'offline.patch.json');
  if (mode === 'fresh') {
    const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai', 'web-search-deepseek',
      'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
      'directory-picker', 'open-in-app', 'workspace-changes', 'tool-working-directory'];
    await writeFile(overlay, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
      { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
      { id: 'session-controller', config: { nativeOpen: false } },
      { id: 'plugin-manager', config: { pnpmCommand, lockWaitMs:3000, inspectTimeoutMs:2000, idleTimeoutMs:5000, fallbackRegistries:[], outputBytes:4096 } },
    ]), { flag: 'wx', mode: 0o600 });
  }
  const start = runtimeFile(runtime, 'scripts/start-host.mjs', 'official Host entry');
  return { home, fixture, profile, manifestPath, packagePath, statePath, state, directories, overlay, archive, start };
}

async function carrier(ctx) {
  const loginUrl = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  equal(loginUrl.protocol, 'http:', 'local-http-carrier'); equal(loginUrl.hostname, '127.0.0.1', 'loopback-carrier');
  for (const token of loginUrl.searchParams.values()) privateValues.add(token);
  const login = await fetch(loginUrl, { redirect: 'manual', signal: AbortSignal.timeout(5000) });
  const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
  check([302, 303].includes(login.status) && cookie, 'native-owner-login');
  await login.body?.cancel(); privateValues.add(cookie);
  async function request(path, { method = 'GET', body, authenticated = true, timeout = 8000 } = {}) {
    const response = await fetch(new URL(path, loginUrl.origin), { method, redirect: 'manual', signal: AbortSignal.timeout(timeout),
      headers: { origin: loginUrl.origin, ...(authenticated ? { cookie } : {}), ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
    return response;
  }
  async function frame(method, args = {}, options = {}) {
    const rpcId = randomUUID();
    const response = await request('/api/' + method, { ...options, method: 'POST', body: { type: 'client-request', method, rpcId, payload: { args } } });
    equal(response.status, 200, 'native-rpc-http-status');
    const result = await response.json();
    equal(result.type, 'server-response', 'native-rpc-response'); equal(result.rpcId, rpcId, 'native-rpc-correlation');
    return result;
  }
  async function rpc(method, args = {}, options) {
    const result = await frame(method, args, options);
    equal(result.result.ok, true, 'native-rpc-accepted'); return result.result.value;
  }
  return { request, frame, rpc };
}

async function verify() {
  const args = process.argv.slice(2); equal(args.length, 3, 'three-child-arguments');
  const [runtimePath, tarball, mode] = args; check(['fresh', 'cold'].includes(mode), 'supported-mode');
  const fixture = await prepare(runtimePath, tarball, mode);
  const { profile, manifestPath, packagePath, statePath, state, directories } = fixture;
  stage = 'boot';
  const { startHost } = await import(pathToFileURL(fixture.start).href);
  host = await startHost({ browserUse: false, args: ['--no-open', '--host', '127.0.0.1', '--port', '0'], patchFiles: [fixture.overlay] });
  const { ctx } = host;
  for (const service of ['dshGo', 'gxdeWorkspace', 'pluginManager', 'commands', 'settings', 'hmr']) check(ctx.get(service), 'native-' + service);
  equal(ctx.profileContext.name, 'web', 'stock-web-profile');
  check(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'), 'stock-base-bundle');
  equal(ctx.profileContext.packageManager, undefined, 'no-package-manager-override');
  const packageExits = [];
  ctx.on('llm/stream', (_request, next) => { report.counts.modelRequests++; return next(); }, { prepend: true });
  ctx.on('tools/result', () => { report.counts.toolResults++; });
  ctx.on('plugin-manager/install-log', event => {
    if (event.cwd !== profile.dir || !Object.hasOwn(event, 'exitCode')) return;
    const action = event.argv[1];
    check(['add', 'remove'].includes(action), 'only-requested-package-actions');
    packageExits.push({ action, exitCode: event.exitCode });
    if (action === 'add') report.counts.packageAdds++; else report.counts.packageRemoves++;
  });
  const { request, frame, rpc } = await carrier(ctx);
  async function sessionIds() {
    const { items } = await rpc('session/list', { _request: {} });
    const ids = items.map(item => item.sessionId).sort();
    check(ids.every(id => typeof id === 'string' && id.length <= 256 && !containsPrivate(id)), 'native-session-inventory-identities');
    equal(new Set(ids).size, ids.length, 'native-session-inventory-unique');
    return ids;
  }
  const sessionsBefore = await sessionIds();
  report.sessionInventory = { before: sessionsBefore };
  if (mode === 'cold') {
    check(Array.isArray(state.sessionIds), 'fresh-session-inventory-persisted');
    report.counts.sessionsCreated = sessionsBefore.filter(id => !state.sessionIds.includes(id)).length;
    equal(sessionsBefore, state.sessionIds, 'cold-session-inventory-before-resume');
  }
  async function eventPage(role) {
    const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId: state.sessions[role].sessionId }, maxMessages: 128 } });
    equal(page.hasMore, false, 'bounded-session-history');
    return page.records.filter(record => record.type === 'event').map(record => record.event);
  }
  const permissions = async role => (await rpc('session/projections', { request: { sessionId: state.sessions[role].sessionId } })).values.permissions.currentValue;
  const settings = async () => (await rpc('settings/describe')).namespaces.find(row => row.ns === ROW);
  const catalog = role => rpc('commands/list', { agentId: state.sessions[role].sessionId });
  async function execute(label, role, expected, line = '/' + COMMAND) {
    stage = label;
    const other = role === 'authorized' ? 'peer' : 'authorized';
    const peerBefore = await eventPage(other);
    const menu = (await catalog(role)).filter(row => row.name === COMMAND);
    equal(menu.length, expected === 'absent' ? 0 : 1, 'command-catalog-presence');
    if (menu.length) equal(menu[0].definitionId, DEFINITION, 'installed-command-definition');
    report.counts.commandCalls++;
    let receipt;
    commandTail = ''; inspectingCommand = true;
    try { receipt = await rpc('commands/execute', { agentId: state.sessions[role].sessionId, line, submittedAttachments: [] }); }
    finally { inspectingCommand = false; }
    equal(await eventPage(other), peerBefore, 'other-session-untouched');
    if (expected === 'absent') {
      check(receipt == null, 'absent-command-has-no-receipt'); report.counts.absent++;
      report.results[label] = { role, listed: false, receipt: null }; return;
    }
    check(receipt && typeof receipt.commandId === 'string', 'command-has-native-receipt');
    equal(Object.keys(receipt.result).sort(), ['kind', 'text'], 'bounded-command-result-shape');
    equal(receipt.result.kind, expected, 'expected-command-outcome');
    safeText(receipt.result.text, 'command-result');
    if (expected === 'success') {
      check(/^[a-f0-9]{64}  README\.md$/.test(receipt.result.text), 'hash-only-success');
      equal(receipt.result.text, state[role + 'Digest'], 'actual-resource-sha256');
    } else check(!/^[a-f0-9]{64}  README\.md$/.test(receipt.result.text), 'denial-not-a-digest');
    const entry = { case: label, role, commandId: receipt.commandId, result: receipt.result };
    report.receipts.push(entry); report.counts[expected]++;
    report.results[label] = { role, listed: true, receipt: { commandId: receipt.commandId, result: receipt.result } };
  }
  async function packageState(label, installed, selected, active) {
    stage = label;
    const [manifest, bundles, inventory] = await Promise.all([json(manifestPath), rpc('pluginManager/listBundles'), rpc('pluginInventory/list')]);
    const bundle = bundles.find(row => row.name === NAME), entries = inventory.entries.filter(row => row.moduleName === NAME);
    equal(Object.hasOwn(manifest.dependencies ?? {}, NAME), installed, 'profile-dependency-state');
    equal(manifest.dsh.profile.bundles.includes(NAME), selected, 'profile-bundle-selection');
    equal(await exists(packagePath), installed, 'physical-package-link-state');
    if (!installed) {
      equal(bundle, undefined, 'bundle-removed-from-manager'); equal(entries, [], 'module-removed-from-inventory');
      let missing = false;
      try { createRequire(manifestPath).resolve(NAME); }
      catch (error) { if (error.code === 'MODULE_NOT_FOUND' || error.code === 'ERR_MODULE_NOT_FOUND') missing = true; else throw error; }
      check(missing, 'removed-package-cannot-resolve');
    } else {
      check(bundle?.installed && bundle.removable, 'real-removable-profile-install');
      equal(bundle.version, VERSION, 'installed-package-version'); equal(bundle.official, false, 'third-party-package');
      equal(bundle.availability, 'profile', 'profile-installation-authority'); equal(bundle.enabled, selected, 'manager-selection-state');
      equal(bundle.rows.map(({ rowId, moduleName }) => ({ rowId, moduleName })), [{ rowId: ROW, moduleName: NAME }], 'real-bundle-declared-row');
      check(inside(fixture.home, await realpath(packagePath)), 'package-artifacts-inside-private-profile');
      equal(await json(join(packagePath, 'package.json')), fixture.archive.manifest, 'installed-manifest-from-tarball');
      equal(entries.length, selected ? 1 : 0, 'real-runtime-row-count');
      if (selected) {
        equal(entries[0].entryId, bundle.rows[0].entryId, 'native-entry-identity');
        equal(entries[0].enabled, active, 'native-entry-enablement');
        if (active) equal(entries[0].fiberPhase, 'active', 'native-entry-active');
      }
    }
    report.results[label] = { installed, selected, packagePresent: installed, resolvable: installed ? 'native-loaded-or-installed' : false,
      rows: (bundle?.rows ?? []).map(row => ({ rowId: row.rowId, moduleName: row.moduleName, entryId: row.entryId ?? null })),
      runtime: entries.map(row => ({ entryId: row.entryId, enabled: row.enabled, fiberPhase: row.fiberPhase })) };
    return bundle?.rows[0];
  }
  async function change(label, method, args) {
    stage = label;
    const result = await frame(method, args, { timeout: 15000 });
    equal(result.result.ok, true, 'native-management-rpc-accepted');
    const value = result.result.value;
    const receipt = { case: label, method, rpcId: result.rpcId, application: value.application, changed: value.changed,
      stage: value.stage, ...(value.enabled === undefined ? {} : { enabled: value.enabled }),
      ...(value.packageResult === undefined ? {} : { packageExitCode: value.packageResult.exitCode, packageTimedOut: value.packageResult.timedOut === true }) };
    report.changes.push(receipt);
    if (value.application !== 'applied') {
      const code = /\b(ERR_PNPM_[A-Z0-9_]+)\b/.exec(value.packageResult?.output ?? '')?.[1];
      const reason = [value.application, value.error?.code, value.packageResult?.kind, code]
        .filter(part => typeof part === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(part)).join(':');
      check(false, 'management:' + reason);
    }
    equal(value.changed, true, 'native-management-changed');
    if (value.packageResult) { equal(value.packageResult.exitCode, 0, 'real-pnpm-success'); check(value.packageResult.timedOut !== true, 'real-pnpm-completed'); }
    return value;
  }
  async function configure(label, directory) {
    stage = label;
    const before = await settings(); check(before, 'settings-namespace-available');
    const result = await frame('settings/update', { ns: ROW, expectedRevision: before.revision,
      patch: { trustedDirectory: directory } });
    equal(result.result.ok, true, 'public-settings-mutation-accepted');
    const after = await settings(); check(after, 'settings-namespace-retained');
    equal(after.value.trustedDirectory, directory, 'public-settings-value-applied');
    equal(result.result.value.value.trustedDirectory, directory, 'public-settings-receipt-applied');
    check(after.revision > before.revision, 'settings-revision-advanced');
    report.settings.writes.push({ case: label, method: 'settings/update', rpcId: result.rpcId,
      beforeRevision: before.revision, afterRevision: after.revision, value: directory === '' ? 'empty' : 'authorized-directory' });
  }
  async function checkEvents(expectedReceipts, durable) {
    const commandIds = new Set();
    let paired = 0;
    for (const role of roles) {
      const events = await eventPage(role), expected = expectedReceipts.filter(row => row.role === role);
      const runs = events.filter(event => event.type === 'command/run' && event.data.name === COMMAND);
      const dones = events.filter(event => event.type === 'command/done');
      equal(runs.length, expected.length, 'exact-command-run-count'); equal(dones.length, expected.length, 'exact-command-done-count');
      const pairs = expected.map(receipt => {
        check(!commandIds.has(receipt.commandId), 'globally-unique-command-receipt'); commandIds.add(receipt.commandId);
        const run = runs.find(event => event.data.commandId === receipt.commandId), done = dones.find(event => event.data.commandId === receipt.commandId);
        check(run && done && run.seq < done.seq, 'ordered-command-event-pair');
        equal(run.data.source.kind, 'user', 'human-command-source');
        check(!Object.hasOwn(run.data, 'args'), 'private-command-input-not-recorded');
        equal(done.data.kind, receipt.result.kind, 'durable-command-result-kind'); equal(done.data.text, receipt.result.text, 'durable-command-result-text');
        check(!containsPrivate(JSON.stringify([run.data, done.data])), 'private-values-absent-from-command-log');
        return { commandId: receipt.commandId, runSeq: run.seq, doneSeq: done.seq, kind: done.data.kind };
      });
      for (let index = 1; index < pairs.length; index++) check(pairs[index - 1].doneSeq < pairs[index].runSeq, 'serial-command-log-order');
      const turnStarts = events.filter(event => event.type === 'turn/start').length;
      equal(turnStarts, 0, 'commands-never-start-model-turns'); report.counts.turnStarts += turnStarts;
      report.events[role] = { runs: runs.length, dones: dones.length, pairs, turnStarts };
      if (durable) equal(report.events[role], state.events[role], 'cold-native-event-sequence-unchanged');
      paired += pairs.length;
    }
    report.counts[durable ? 'durableCommands' : 'pairedCommands'] = paired;
  }

  stage = 'sessions';
  report.eventsScope = mode === 'cold' ? 'historical-reopened' : 'current-process';
  if (mode === 'fresh') {
    for (const role of roles) {
      const { workspace } = await rpc('workspace/create', { request: { path: directories[role] } });
      const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
      state.sessions[role] = { workspaceId: workspace.workspaceId, sessionId };
    }
  }
  check(state.sessions.authorized.workspaceId !== state.sessions.peer.workspaceId, 'independent-workspace-identities');
  check(state.sessions.authorized.sessionId !== state.sessions.peer.sessionId, 'independent-session-identities');
  report.sessions = state.sessions;
  const baselineMenus = {};
  for (const role of roles) {
    if (mode === 'fresh') state.permissions[role] = await permissions(role);
    else equal(await permissions(role), state.permissions[role], 'cold-native-permissions-unchanged');
    baselineMenus[role] = (await catalog(role)).filter(row => row.name !== COMMAND);
  }
  const exemptions = await rpc('pluginManager/listVersionExemptions');
  equal(exemptions.exemptions, {}, 'no-version-exemption-grants');

  if (mode === 'fresh') {
    await packageState('beforeInstall', false, false, false);
    for (const role of roles) await execute('baseline-' + role, role, 'absent');
    const installed = await change('installDisabled', 'pluginManager/installBundle', { spec: tarball, options: { enabled: false, requestId: randomUUID() } });
    equal(installed.bundle, NAME, 'installed-actual-archive-package'); equal(installed.enabled, false, 'installed-disabled-first');
    await packageState('installedDisabled', true, false, false);
    for (const role of roles) await execute('installed-disabled-' + role, role, 'absent');
    await change('selectBundle', 'pluginManager/setBundleEnabled', { name: NAME, enabled: true });
    const row = await packageState('enabled', true, true, true);
    check(typeof row.entryId === 'string', 'real-loader-entry-id');
    stage = 'settings-inspection';
    const initial = await settings(); check(initial, 'public-volatile-settings-exposed');
    equal(initial.value.trustedDirectory, '', 'unconfigured-default-denies'); equal(initial.applies, 'live', 'live-native-settings');
    const graph = initial.schema, root = graph.refs[graph.uid], field = graph.refs[root.dict.trustedDirectory];
    equal(field.type, 'string', 'trusted-directory-schema-string'); equal(field.meta.default, '', 'trusted-directory-schema-empty-default');
    report.settings.namespace = initial.ns;
    report.settings.initial = { type: field.type, defaultEmpty: true, valueEmpty: true, applies: initial.applies, revision: initial.revision };
    const bridge = await request('/dsh-go/v1/plugin-config/' + encodeURIComponent(row.rowId));
    equal(bridge.status, 200, 'native-bridge-reviewed-entry-readable');
    const detail = await bridge.json();
    equal(detail.entryId, row.rowId, 'bridge-real-entry-row-id'); equal(detail.owner, 'installed', 'bridge-installed-owner');
    equal(detail.bundle, NAME, 'bridge-installed-bundle'); equal(detail.source, 'installed-bundle', 'bridge-verified-package-source');
    equal(detail.value.trustedDirectory, '', 'bridge-shares-native-config');
    report.settings.bridge = { httpStatus: bridge.status, entryId: detail.entryId, owner: detail.owner, source: detail.source, writableAdvertised: detail.writable };
    for (const role of roles) await execute('unconfigured-' + role, role, 'error');

    stage = 'unauthenticated-settings';
    const denied = await request('/api/settings/update', { method: 'POST', authenticated: false, body: {
      type: 'client-request', method: 'settings/update', rpcId: randomUUID(), payload: { args: { ns: ROW, expectedRevision: initial.revision,
        patch: { trustedDirectory: directories.authorized } } },
    } });
    check([401, 403].includes(denied.status), 'unauthenticated-settings-refused');
    await denied.body?.cancel(); equal((await settings()).value.trustedDirectory, '', 'unauthenticated-request-cannot-grant');
    report.settings.unauthenticated = { httpStatus: denied.status, grantUnchanged: true };

    await configure('authorizeDirectory', directories.authorized);
    await execute('authorized-digest', 'authorized', 'success');
    await execute('peer-directory-denied', 'peer', 'error');
    await execute('explicit-path-denied', 'authorized', 'error', '/' + COMMAND + ' ' + join(directories.peer, 'README.md'));

    // Real owned filesystem fixtures exercise local-input, never a permission mock.
    const readme = join(directories.authorized, 'README.md'), saved = join(directories.authorized, 'README.saved');
    await rename(readme, saved);
    await symlink(join(directories.peer, 'README.md'), readme);
    await execute('symlink-readme-denied', 'authorized', 'error');
    await unlink(readme); await link(join(directories.peer, 'README.md'), readme);
    await execute('hardlink-readme-denied', 'authorized', 'error');
    await unlink(readme); await rename(saved, readme);
    const held = join(fixture.fixture, 'authorized-held');
    await rename(directories.authorized, held); await mkdir(directories.authorized, { mode: 0o700 });
    const replacement = 'private-replacement-' + randomUUID() + '\n'; privateValues.add(replacement.trim());
    await writeFile(readme, replacement, { flag: 'wx', mode: 0o600 });
    await execute('replacement-directory-denied', 'authorized', 'error');
    await rm(directories.authorized, { recursive: true }); await rename(held, directories.authorized);
    await execute('original-identity-restored', 'authorized', 'success');

    await configure('revokeDirectory', '');
    for (const role of roles) await execute('revoked-' + role, role, 'error');
    await change('disableEntry', 'pluginManager/setPluginEnabled', { id: row.entryId, enabled: false });
    await packageState('entryDisabled', true, true, false);
    for (const role of roles) await execute('disabled-' + role, role, 'absent');
    equal(await settings(), undefined, 'inactive-settings-not-advertised');
    stage = 'disabled-settings';
    const inactive = await frame('settings/update', { ns: ROW, patch: { trustedDirectory: '' } });
    equal(inactive.result.ok, false, 'inactive-settings-write-refused'); equal(inactive.result.error.code, 'settings/rejected', 'native-inactive-settings-error');
    report.settings.disabled = { advertised: false, mutationAccepted: false, code: inactive.result.error.code };
    await change('reenableEntry', 'pluginManager/setPluginEnabled', { id: row.entryId, enabled: true });
    await packageState('entryReenabled', true, true, true);
    equal((await settings()).value.trustedDirectory, '', 'revocation-survives-reenable');
    await execute('reenabled-still-revoked', 'authorized', 'error');
    await configure('reauthorizeDirectory', directories.authorized);
    await execute('reauthorized-digest', 'authorized', 'success');
    await configure('finalRevoke', '');
    await execute('final-revoked', 'authorized', 'error');
    await change('removeBundle', 'pluginManager/removeBundle', { name: NAME });
    await packageState('uninstalled', false, false, false);
    for (const role of roles) await execute('uninstalled-' + role, role, 'absent');
    await checkEvents(report.receipts, false);
    equal(packageExits, [{ action: 'add', exitCode: 0 }, { action: 'remove', exitCode: 0 }], 'real-pnpm-add-and-remove');
  } else {
    await packageState('coldUninstalled', false, false, false);
    await checkEvents(state.receipts, true);
    for (const role of roles) await execute('cold-absent-' + role, role, 'absent');
    // Absent invocations append nothing, including after the new host has resumed both sessions.
    await checkEvents(state.receipts, true);
    equal(packageExits, [], 'cold-does-not-install-or-remove');
  }
  stage = 'final-invariants';
  equal(await settings(), undefined, 'removed-settings-not-advertised');
  for (const role of roles) {
    equal(await permissions(role), state.permissions[role], 'native-permissions-unchanged');
    equal((await catalog(role)).filter(row => row.name !== COMMAND), baselineMenus[role], 'unrelated-command-catalog-unchanged');
    equal(digest(await readFile(join(directories[role], 'README.md'))) + '  README.md', state[role + 'Digest'], 'owned-workspace-resource-unchanged');
  }
  equal(await rpc('pluginManager/listVersionExemptions'), exemptions, 'version-exemptions-unchanged');
  const sessionsAfter = await sessionIds(), sessionBaseline = mode === 'fresh' ? sessionsBefore : state.sessionIds;
  const addedSessions = sessionsAfter.filter(id => !sessionBaseline.includes(id));
  const removedSessions = sessionBaseline.filter(id => !sessionsAfter.includes(id));
  report.sessionInventory.after = sessionsAfter;
  report.sessionInventory.added = addedSessions;
  report.sessionInventory.removed = removedSessions;
  report.counts.sessionsCreated = addedSessions.length;
  equal(removedSessions, [], 'no-unrelated-sessions-removed');
  if (mode === 'fresh') {
    equal(addedSessions, roles.map(role => state.sessions[role].sessionId).sort(), 'only-requested-sessions-created');
    state.sessionIds = sessionsAfter;
  } else equal(sessionsAfter, state.sessionIds, 'cold-session-inventory-after-absent-calls');
  equal(report.counts.modelRequests, 0, 'no-model-requests'); equal(report.counts.toolResults, 0, 'no-tool-execution');
  equal(report.counts.commandPrivateLeaks, 0, 'no-private-command-output');
  report.packageManager = { kind: 'real-pinned-pnpm', offline: true, scripts: false, exits: packageExits };
  report.results.finalIsolation = { permissionsUnchanged: true, unrelatedMenusUnchanged: true, resourcesUnchanged: true, versionExemptionsUnchanged: true };
  if (mode === 'fresh') {
    state.receipts = report.receipts; state.events = report.events; state.completed = true;
    await writeFile(statePath, JSON.stringify(state) + '\n', { flag: 'wx', mode: 0o600 });
  }
}

try { await verify(); report.ok = true; }
catch (error) { report.diagnostic = diagnostic(error); process.exitCode = 1; }
finally {
  if (host) {
    const precedingStage = stage; stage = 'shutdown';
    try { await host.shutdown.shutdown(Number(process.exitCode ?? 0)); }
    catch (error) { report.ok = false; report.diagnostic ??= diagnostic(error); process.exitCode = 1; }
    stage = precedingStage;
  }
  report.outputBytes = outputBytes;
  if (!report.ok) errorOutput('GXDE_F107_FAILED ' + report.diagnostic.stage + ':' + report.diagnostic.assertion + ':' + report.diagnostic.code + '\n');
  output('GXDE_F107 ' + JSON.stringify(report) + '\n');
}
