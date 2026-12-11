// Run only in the parent's private installed-Host boundary. No source-tree imports or test authority.
import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { lstat, mkdir, mkdtemp, open, readFile, readdir, realpath, rm, stat, statfs, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

let HOME, HOST_ROOT, NODE, WORKER, outputDir, configPath, previousRoot, browserExecutable;
const CHILD = fileURLToPath(new URL('./lifecycle-child.mjs', import.meta.url));
const REASONS = new Set(['F107_DENIED', 'F107_BACKEND', 'F107_BUSY', 'F107_REVOKED', 'F107_ISOLATION', 'F107_CONFLICT', 'F107_IDENTITY', 'F107_OFFLINE', 'F107_INPUT']);
const initial = { A: 'F107 A original file\n', B: 'F107 B original file\n' };
const bodies = { A: 'F107 A exact loopback body', B: 'F107 B exact loopback body' };
const raw = { A: 'F107 A raw Ω\nsecond\tline  ', B: 'F107 B raw λ\nother\tline  ' };
const report = { row: 'F107', scope: 'installed-linux-restricted-command', status: 'FAIL', owner: [], commands: [], effects: [], lifecycle: [], processes: [] };
const interruption = new AbortController();
const pendingCommands = new Set();
let stage = 'boundary', admitted = false, host, receivers = {}, environment, temporary, workerIdentity;
let generation = 0, workspaceId, sessions, fixtures, failure;
let shmScratch;
const title = 'F107 restricted command client';
const TMPFS_MAGIC = 0x01021994n;

class CheckFailure extends Error {
  constructor(code) { super(code); this.code = code; }
}
function check(value, code) { if (!value) throw new CheckFailure(code); }
function equal(actual, expected, code) { check(JSON.stringify(actual) === JSON.stringify(expected), code); }
function digest(bytes) { return createHash('sha256').update(bytes).digest('hex'); }
function safeFailure(error) {
  if (error instanceof CheckFailure) return error.code;
  return error?.code === 'F107_CLIENT' || /^shared-[a-z0-9-]{1,96}$/.test(error?.code ?? '') ? error.code : 'unexpected-error';
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
async function bounded(promise, milliseconds, code) {
  let timer;
  try { return await Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(new CheckFailure(code)), milliseconds); })]); }
  finally { clearTimeout(timer); }
}
async function privateDirectory(path) {
  const info = await lstat(path);
  check(info.isDirectory() && !info.isSymbolicLink() && info.uid === process.getuid() && (info.mode & 0o077) === 0, 'private-directory');
  check(await realpath(path) === path, 'canonical-private-directory');
}
async function fileSnapshot(path) {
  const handle = await open(path, 'r');
  try {
    const info = await handle.stat({ bigint: true });
    const mountId = (await readFile('/proc/self/fdinfo/' + handle.fd, 'utf8')).match(/^mnt_id:\s*(\d+)$/m)?.[1];
    check(info.isFile() && info.uid === BigInt(process.getuid()) && (info.mode & 0o777n) === 0o600n && !!mountId, 'fixture-file-binding');
    return { dev: String(info.dev), ino: String(info.ino), uid: String(info.uid), mode: '0600', mountId,
      bootId: (await readFile('/proc/sys/kernel/random/boot_id', 'utf8')).trim(),
      fsMagic: (await statfs(path, { bigint: true })).type.toString(16), bytes: Number(info.size) };
  } finally { await handle.close(); }
}
async function prepare() {
  check(process.platform === 'linux' && process.argv.length === 4 && process.argv[2] === '--boundary', 'linux-boundary-argument-required');
  const marker = process.argv[3];
  check(isAbsolute(marker) && resolve(marker) === marker && await realpath(marker) === marker, 'canonical-boundary-file');
  const info = await lstat(marker);
  check(info.isFile() && !info.isSymbolicLink() && info.uid === process.getuid() && !(info.mode & 0o077), 'boundary-file');
  const boundary = JSON.parse(await readFile(marker, 'utf8'));
  check(boundary.row === 'F107' && boundary.private === true && ['available', 'client', 'unavailable', 'upgrade'].includes(boundary.mode), 'boundary-contract');
  const layout = boundary.layout;
  check(layout && layout.outputDir === dirname(marker) && dirname(layout.homeDir) === layout.outputDir, 'boundary-layout');
  HOME = layout.homeDir; HOST_ROOT = layout.hostRoot; outputDir = layout.outputDir;
  configPath = layout.configPath; previousRoot = layout.previousHostRoot; browserExecutable = layout.browserExecutable ?? undefined;
  check(configPath === join(HOME, 'offline.patch.json') && (boundary.mode === 'upgrade') === !!previousRoot, 'boundary-launch-contract');
  for (const root of [HOST_ROOT, ...(previousRoot ? [previousRoot] : [])]) {
    check(isAbsolute(root) && resolve(root) === root && await realpath(root) === root && (await lstat(root)).isDirectory(), 'canonical-installed-root');
  }
  if (browserExecutable) {
    const browser = await lstat(browserExecutable);
    check(isAbsolute(browserExecutable) && await realpath(browserExecutable) === browserExecutable && browser.isFile() && (browser.mode & 0o111), 'validated-browser-executable');
  }
  check(boundary.mode !== 'client' || !!browserExecutable, 'client-browser-required');
  NODE = join(HOST_ROOT, 'node_modules/node/bin/node'); WORKER = join(HOST_ROOT, 'scripts/gxde-restricted-worker');
  check(process.cwd() === HOME && process.env.HOME === HOME, 'private-cwd-home');
  check(await realpath(process.execPath) === await realpath(NODE), 'installed-node-required');
  await privateDirectory(HOME); await privateDirectory(outputDir);
  report.mode = boundary.mode;
  admitted = true;
  process.umask(0o077);
  temporary = await mkdtemp('/tmp/f107-installed-');
  await privateDirectory(temporary);
  const filesystem = await statfs(temporary, { bigint: true });
  check(filesystem.type === TMPFS_MAGIC, 'positive-file-fixture-requires-tmpfs');
  const effectDir = join(temporary, 'effects');
  await mkdir(effectDir, { mode: 0o700 });
  check(boundary.privateShmFixture === true, 'private-shm-mount-required');
  shmScratch = await mkdtemp('/dev/shm/f107-installed-');
  await privateDirectory(shmScratch);
  check((await statfs(shmScratch, { bigint: true })).type === TMPFS_MAGIC, 'shm-fixture-requires-tmpfs');
  // The historical owner socket needs a short profile. The client deliberately tests the opposite.
  const profile = report.mode === 'upgrade' ? temporary : report.mode === 'client' ? join(HOME, 'long-profile-' + 'x'.repeat(96)) : HOME;
  environment = { HOME, DSH_HOME: join(profile, 'dsh'), DSH_AGENTS_HOME: join(profile, 'agents'),
    PATH: join(HOST_ROOT, 'node_modules/node/bin') + ':/usr/bin:/bin', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8',
    DSH_PERMISSION_MODE: 'read-only', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', CHOKIDAR_USEPOLLING: 'true' };
  for (const key of ['DSH_HOME', 'DSH_AGENTS_HOME']) {
    await mkdir(environment[key], { recursive: true, mode: 0o700 });
    await privateDirectory(environment[key]);
    equal(await readdir(environment[key]), [], 'empty-dsh-home-required');
  }
  for (const [key, leaf] of Object.entries({ XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data',
    XDG_STATE_HOME: 'state', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp' })) {
    const path = join(temporary, leaf);
    await mkdir(path, { mode: 0o700 });
    await privateDirectory(path); environment[key] = path;
  }
  if (report.mode === 'client') check(Buffer.byteLength(environment.DSH_HOME) > 108 && Buffer.byteLength(environment.XDG_RUNTIME_DIR) < 64, 'long-profile-short-runtime-fixture');
  report.profile = { dshHomeBytes: Buffer.byteLength(environment.DSH_HOME), runtimeDirBytes: Buffer.byteLength(environment.XDG_RUNTIME_DIR), longProfile: report.mode === 'client' };
  report.fileBackend = { scope: 'owner-private native tmpfs only; no disk-backed file support claimed',
    roots: { A: '/tmp', B: report.mode === 'upgrade' ? '/tmp' : '/dev/shm' }, fixtureFsMagic: filesystem.type.toString(16), fixtureDirMode: '0700', fixtures: {} };
  for (const leaf of ['workspace', 'packages']) await mkdir(join(HOME, leaf), { mode: 0o700 });
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'product-analytics', 'session-telemetry-otel', 'desktop-product-telemetry'];
  await writeFile(configPath, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
    { id: 'ds-harness-remote', config: { enabled: false } },
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }]), { flag: 'wx', mode: 0o600 });
  fixtures = {};
  for (const role of ['A', 'B']) {
    let bytes = await readFile(new URL('./' + role.toLowerCase() + '.json', import.meta.url));
    const value = JSON.parse(bytes);
    check(value.id === 'org.gxde.f107.' + role.toLowerCase() && value.format === 'gxde.restricted-command.v1', 'fixture-identity');
    // Keep the old Host's local command surface; never edit the historical input directory.
    if (report.mode === 'upgrade' && role === 'A') {
      value.commands = value.commands.filter(command => command.name !== 'model');
      bytes = Buffer.from(JSON.stringify(value, null, 2) + '\n');
    }
    const path = join(HOME, 'packages', role.toLowerCase() + '.json');
    await writeFile(path, bytes, { flag: 'wx', mode: 0o600 });
    fixtures[role] = { id: value.id, digest: digest(bytes), path, value,
      file: join(role === 'B' && report.mode !== 'upgrade' ? shmScratch : effectDir, role.toLowerCase() + '.txt') };
    await writeFile(fixtures[role].file, initial[role], { flag: 'wx', mode: 0o600 });
    report.fileBackend.fixtures[role] = await fileSnapshot(fixtures[role].file);
    receivers[role] = await receiver(role);
  }
  const worker = await stat(WORKER, { bigint: true });
  check(worker.isFile() && (worker.mode & 0o111n) !== 0n, 'packaged-worker-required');
}

async function receiver(role) {
  const sockets = new Set();
  const body = Buffer.from(bodies[role]);
  const state = { hits: 0, responses: 0, violation: false };
  let nextHold;
  const server = createServer((request, response) => {
    state.hits++;
    if (request.method !== 'GET' || request.url !== '/note' || request.headers.authorization || request.headers.cookie) {
      state.violation = true; response.writeHead(400); response.end(); return;
    }
    const held = nextHold; nextHold = undefined;
    const finish = () => { state.responses++; response.writeHead(200, { 'content-type': 'text/plain; charset=utf-8' }); response.end(body); };
    if (!held) { finish(); return; }
    held.release = finish;
    response.once('close', () => { held.closed = true; held.finished = response.writableFinished; held.peerClosed.resolve(); });
    request.socket.once('close', () => { held.socketClosed = true; held.socketExit.resolve(); });
    held.inspect = () => ({ headersSent: response.headersSent, prefixBytes: held.prefixBytes,
      responseFinished: response.writableFinished, socketOpen: !request.socket.destroyed });
    if (held.partial) {
      response.writeHead(200, { 'content-type': 'text/plain; charset=utf-8', 'content-length': body.length, 'x-f107-partial': role });
      held.release = () => { state.responses++; response.end(body.subarray(12)); };
      response.write(body.subarray(0, 12), () => { held.prefixBytes = 12; held.entered.resolve(); });
    } else held.entered.resolve();
  });
  server.on('connection', socket => { sockets.add(socket); socket.once('close', () => sockets.delete(socket)); socket.on('error', () => {}); });
  server.on('clientError', (_error, socket) => { state.violation = true; socket.destroy(); });
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const url = 'http://127.0.0.1:' + server.address().port + '/note';
  return { state, url,
    hold(partial = false) {
      check(!nextHold, 'receiver-already-armed');
      const held = { partial, prefixBytes: 0, entered: deferred(), peerClosed: deferred(), socketExit: deferred(), socketClosed: false, closed: false, finished: false };
      nextHold = held; return held;
    },
    async close() {
      const closed = new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
      for (const socket of sockets) socket.destroy();
      await bounded(closed, 3000, 'receiver-close-timeout');
      check(sockets.size === 0, 'receiver-sockets-remain');
    },
  };
}

async function ownerSelection(label, expected) {
  const value = await cli(label, ['list'], expected ? undefined : 'F107_OFFLINE');
  if (expected) check(Array.isArray(value), 'live-owner-control');
  report.effects.push({ case: label, expected: { ownerControl: expected }, observed: { ownerControl: expected, route: 'official-owner-cli' } });
}

async function start({ restrictedExtensions = true, previous = false } = {}) {
  stage = 'host-start'; interruption.signal.throwIfAborted();
  const root = previous ? previousRoot : HOST_ROOT, node = join(root, 'node_modules/node/bin/node');
  const launch = [CHILD, root, configPath, restrictedExtensions ? 'enabled' : 'default-off'];
  const worker = await stat(join(root, 'scripts/gxde-restricted-worker'), { bigint: true });
  workerIdentity = { dev: worker.dev, ino: worker.ino };
  const child = spawn(node, launch, {
    cwd: HOME, env: environment, detached: true, stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  const ready = deferred();
  const row = { generation: ++generation, pid: child.pid, launch: [node, ...launch],
    startHost: { ...(restrictedExtensions ? { restrictedExtensions: true } : {}), args: ['--port', '0'] },
    expectedExit: 0, ready: false, nativeShutdown: false, forced: false };
  report.lifecycle.push(row);
  const current = { child, row, node, previous, entry: join(root, 'scripts/start-host.mjs'), observationId: 0,
    cookie: undefined, loginUrl: undefined, origin: undefined, closed: false };
  host = current;
  current.exit = new Promise(resolve => {
    child.once('error', () => ready.reject(new CheckFailure('host-spawn-failed')));
    child.once('close', (code, signal) => {
      current.closed = true; row.exitCode = code; row.signal = signal;
      ready.reject(new CheckFailure('host-exited-before-ready')); resolve({ code, signal });
    });
  });
  child.on('message', message => {
    if (message?.kind === 'ready') {
      if (message.pid !== child.pid || message.profile !== 'web') ready.reject(new CheckFailure('host-ready-identity'));
      else ready.resolve(message.loginUrl);
    } else if (message?.kind === 'stopped') row.nativeShutdown = message.nativeShutdown === true;
    else if (message?.kind === 'failure') {
      row.failure = REASONS.has(message.code) ? message.code : 'host-child-failure';
      ready.reject(new CheckFailure(row.failure));
    }
  });
  // The authenticated URL travels only through this inherited IPC channel and live memory.
  const loginUrl = new URL(await bounded(ready.promise, 30000, 'host-start-timeout'));
  check(loginUrl.protocol === 'http:' && loginUrl.hostname === '127.0.0.1' && !!loginUrl.port && !loginUrl.username && !loginUrl.password, 'login-url-boundary');
  const response = await fetch(loginUrl, { redirect: 'manual', signal: AbortSignal.any([interruption.signal, AbortSignal.timeout(5000)]) });
  const cookie = response.headers.getSetCookie().map(line => line.split(';', 1)[0]).find(line => line.startsWith('dsh-auth-'));
  await response.body?.cancel();
  check([302, 303].includes(response.status) && typeof cookie === 'string' && cookie.includes('='), 'stock-login-required');
  current.cookie = cookie; current.loginUrl = loginUrl.href; current.origin = loginUrl.origin; row.ready = true;
  await ownerSelection('generation-' + generation + '-owner-selection', restrictedExtensions);
  return current;
}
async function stopHost() {
  const current = host;
  if (!current) return;
  stage = 'host-stop';
  try {
    if (!current.closed && current.child.connected) current.child.send({ kind: 'stop' }, () => {});
    const exit = await bounded(current.exit, 12000, 'native-shutdown-timeout');
    check(exit.code === 0 && exit.signal === null && current.row.nativeShutdown && !current.row.failure, 'native-host-exit');
  } catch (error) {
    if (!current.closed) {
      current.row.forced = true;
      // This process group was created by this coordinator, never discovered globally.
      try { process.kill(-current.child.pid, 'SIGKILL'); } catch (killError) { if (killError.code !== 'ESRCH') throw killError; }
      await bounded(current.exit, 5000, 'owned-host-reap-timeout');
    }
    throw error;
  } finally {
    current.cookie = undefined; current.loginUrl = undefined; current.origin = undefined;
    if (current.closed) host = undefined;
  }
}
async function rpc(method, args = {}) {
  interruption.signal.throwIfAborted();
  check(host?.row.ready && !host.closed, 'live-official-host-required');
  const rpcId = randomUUID();
  const response = await fetch(new URL('/api/' + method, host.origin), {
    method: 'POST', redirect: 'error', signal: AbortSignal.any([interruption.signal, AbortSignal.timeout(15000)]),
    headers: { cookie: host.cookie, 'content-type': 'application/json' },
    body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }),
  });
  check(response.status === 200, 'stock-rpc-http-status');
  const frame = await response.json();
  check(frame.type === 'server-response' && frame.rpcId === rpcId && frame.result?.ok === true, 'stock-rpc-envelope');
  return frame.result.value;
}
async function newSessions() {
  if (!workspaceId) {
    const { workspace } = await rpc('workspace/create', { request: { path: join(HOME, 'workspace') } });
    check(typeof workspace?.workspaceId === 'string', 'stock-workspace-created'); workspaceId = workspace.workspaceId;
  }
  sessions = {};
  // The stock sidebar deliberately hides noncurrent blank sessions from search. Give the
  // command-client case one provisional session in each workspace, so selecting the prepared
  // workspace in the actual composer reopens precisely its own session without a model turn.
  let otherWorkspaceId = workspaceId;
  if (report.mode === 'client') {
    const peer = join(HOME, 'workspace-peer'); await mkdir(peer, {mode:0o700});
    otherWorkspaceId = (await rpc('workspace/create', {request:{path:peer}})).workspace.workspaceId;
  }
  for (const role of ['A', 'B']) {
    const value = await rpc('session/create', { request: { workspaceId: role === 'B' ? otherWorkspaceId : workspaceId, agentPreset: 'standard' } });
    check(typeof value?.sessionId === 'string', 'stock-session-created'); sessions[role] = value.sessionId;
  }
  check(sessions.A !== sessions.B, 'independent-stock-sessions');
  const renamed = await rpc('session/rename', { request: { sessionId: sessions.A, title } });
  check(renamed.title === title && Number.isInteger(renamed.seq), 'official-session-title');
}
function context() {
  return { hostRoot: HOST_ROOT, browserExecutable, sessionId: sessions.A, secondSessionId: sessions.B, title,
    origin: host.origin, loginUrl: host.loginUrl, file: fixtures.A.file, fileB: fixtures.B.file,
    a: fixtures.A, b: fixtures.B, cli, rpc, events, outputDir, privateDir: temporary, report };
}
async function validateSharedEvidence(value) {
  check(value?.scope === 'same-inode-independent-packages-and-native-sessions' && !value.failure
    && (value.status === undefined || value.status === 'PASS') && Array.isArray(value.cases)
    && Array.isArray(value.commands), 'shared-returned-evidence');
  equal(value.cases.map(row => row.case), ['two-full-queued-writes', 'whole-file-shared-read', 'revoke-queued-a-only'], 'shared-required-effect-cases');
  const binding = report.fileBackend.fixtures.A;
  check(value.inode?.dev === binding.dev && value.inode.ino === binding.ino && value.inode.uid === Number(binding.uid), 'shared-receipt-inode');
  const sameSummary = (left, right) => left && right && Number.isSafeInteger(left.bytes) && left.bytes > 0
    && /^[a-f0-9]{64}$/.test(left.sha256 ?? '') && left.bytes === right.bytes && left.sha256 === right.sha256;
  const [writes, read, revoked] = value.cases;
  check(Array.isArray(writes.results) && writes.results.length === 2 && writes.results[0]?.session === 'A' && writes.results[1]?.session === 'B'
    && writes.results.every(row => row.result?.kind === 'success' && row.result.exactMatch === true), 'shared-both-writes-completed');
  const winner = writes.results.find(row => row.session === writes.final?.exactPayload);
  check(!!winner && sameSummary(writes.final, winner.input), 'shared-whole-writer-payload');
  check(read.result?.session === 'B' && read.result.result?.kind === 'success'
    && sameSummary(read.exactReadback, writes.final) && sameSummary(read.result.result, read.exactReadback), 'shared-whole-file-readback');
  check(Array.isArray(revoked.results) && revoked.results.length === 3, 'shared-revocation-results');
  const [cancelled, survived, denied] = revoked.results;
  check(cancelled?.session === 'A' && cancelled.result?.kind === 'error' && cancelled.result.reason === 'F107_REVOKED'
    && survived?.session === 'B' && survived.result?.kind === 'success' && survived.result.exactMatch === true
    && denied?.session === 'A' && denied.result?.kind === 'error' && denied.result.reason === 'F107_DENIED', 'shared-selective-revocation-effects');
  check(revoked.exactPayload === 'B' && sameSummary(revoked.final, survived.input)
    && sameSummary(revoked.unchangedAtRevocation, writes.final) && revoked.aReapedAtOwnerReplyObservation === true
    && revoked.bStillRunning?.commandId === survived.commandId && revoked.bStillRunning.type === 'command/run'
    && revoked.bStillRunning.session === 'B', 'shared-selective-revocation-witnesses');
  const commands = new Map(value.commands.map(row => [row.commandId, row]));
  check(commands.size === value.commands.length, 'shared-distinct-command-identities');
  for (const row of [...writes.results, read.result, ...revoked.results]) equal(commands.get(row.commandId), row, 'shared-effect-native-receipt');
  const pages = { A: await events('A'), B: await events('B') };
  for (const row of value.commands) {
    check(['A', 'B'].includes(row.session) && row.route === 'commands/execute' && /^[\w:.-]{1,160}$/.test(row.commandId ?? ''), 'shared-native-receipt-shape');
    const pair = pages[row.session].filter(event => event.data?.commandId === row.commandId);
    equal(pair.map(event => event.type), ['command/run', 'command/done'], 'shared-real-native-event-pair');
    equal(pair.map(event => ({ type: event.type, seq: event.seq })), row.events, 'shared-real-native-sequences');
    check(pair[0].data.name === row.name && pair[0].seq < pair[1].seq, 'shared-real-native-command');
    const text = pair[1].data.text;
    check(typeof text === 'string', 'shared-real-native-result');
    if (row.result?.kind === 'success') check(row.result.exactMatch === true
      && sameSummary(row.result, { bytes: Buffer.byteLength(text), sha256: digest(text) }), 'shared-real-success-body');
    else check(row.result?.kind === 'error' && ['F107_REVOKED', 'F107_DENIED'].includes(row.result.reason)
      && [...new Set(text.match(/\bF107_[A-Z_]+\b/g) ?? [])].join(',') === row.result.reason, 'shared-real-error-body');
  }
  const cleanup = value.cleanup;
  check(cleanup?.externalLocksReleased === true && cleanup.helpersAndWorkersReaped === true
    && cleanup.ownerGrantsRestored === true && cleanup.exactFilesRestored === true, 'shared-returned-cleanup');
  const processes = [];
  for (const row of value.cases) {
    const waiters = row === read ? [row.waiter] : row.waiters;
    const count = row === read ? 1 : 2;
    check(row.reaped === true && Array.isArray(waiters) && waiters.length === count
      && Array.isArray(row.workers) && row.workers.length === count, 'shared-required-live-process-witnesses');
    for (const waiter of waiters) check(waiter?.kernelWaiting === true && waiter.mode === (row === read ? 'READ' : 'WRITE')
      && waiter.parentPid === host.child.pid && waiter.pinnedInode?.dev === binding.dev && waiter.pinnedInode.ino === binding.ino, 'shared-kernel-lock-witness');
    check(row.workers.every(worker => worker.parentPid === host.child.pid), 'shared-owned-worker-witness');
    processes.push(...waiters, ...row.workers);
  }
  for (const blocker of [...value.cases.map(row => row.blocker), cleanup.exclusiveLockReacquired]) {
    check(blocker?.exclusiveLockObserved === true && blocker.parentPid === process.pid && blocker.inode?.dev === binding.dev && blocker.inode.ino === binding.ino
      && blocker.exit?.code === 0 && blocker.exit.signal === null && blocker.exit.spawnError === false && blocker.exit.reaped === true, 'shared-blocker-real-exit');
    processes.push(blocker);
  }
  check(processes.every(identity => Number.isSafeInteger(identity.pid) && identity.pid > 0 && /^\d+$/.test(identity.birth ?? '')), 'shared-process-birth-identities');
  await reaped('shared-returned-processes-reaped', processes);
}

async function cli(label, args, code) {
  stage = label; interruption.signal.throwIfAborted();
  const argv = [host.entry, 'extension', ...args];
  const child = spawn(host.node, argv, { cwd: HOME, env: environment, stdio: ['ignore', 'pipe', 'ignore'] });
  const row = { case: label, argv: [host.node, ...argv], pid: child.pid, expected: { ok: !code, ...(code ? { code } : {}) } };
  report.owner.push(row);
  let output = '', bytes = 0, overflow = false, timedOut = false, spawnError = false;
  child.stdout.on('data', chunk => {
    bytes += chunk.length;
    if (bytes > 128 * 1024) { overflow = true; child.kill('SIGKILL'); }
    else output += chunk.toString('utf8');
  });
  const timer = setTimeout(() => { timedOut = true; child.kill('SIGKILL'); }, 10000);
  const exit = await new Promise(resolve => {
    child.once('error', () => { spawnError = true; });
    child.once('close', (exitCode, signal) => resolve({ exitCode, signal }));
  });
  clearTimeout(timer);
  row.observed = { ...exit, reaped: true };
  check(!overflow && !timedOut && !spawnError && exit.signal === null, 'owner-cli-bounded-exit');
  let wire;
  try { wire = JSON.parse(output); } catch { throw new CheckFailure('owner-cli-json'); }
  output = '';
  check(wire && typeof wire.ok === 'boolean', 'owner-cli-envelope');
  row.observed.ok = wire.ok;
  if (wire.ok === false) row.observed.code = REASONS.has(wire.error?.code) ? wire.error.code : 'unexpected-code';
  if (code) {
    equal(Object.keys(wire).sort(), ['error', 'ok'], 'owner-error-shape');
    check(exit.exitCode !== 0 && wire.ok === false && wire.error?.code === code && typeof wire.error.message === 'string', 'owner-explicit-reason');
  } else {
    equal(Object.keys(wire).sort(), ['ok', 'value'], 'owner-success-shape');
    check(exit.exitCode === 0 && wire.ok === true, 'owner-cli-success');
    if (args[0] !== 'list') {
      check(Object.values(fixtures).some(fixture => fixture.id === wire.value?.id)
        && /^[a-f0-9]{64}$/.test(wire.value?.digest) && typeof wire.value.enabled === 'boolean', 'owner-package-identity');
      row.observed.package = { id: wire.value.id, digest: wire.value.digest, enabled: wire.value.enabled };
    }
  }
  return wire.value;
}
async function action(label, verb, fixture, rest = [], code) {
  const value = await cli(label, [verb, fixture.id, fixture.digest, ...rest], code);
  if (!code) check(value.id === fixture.id && value.digest === fixture.digest, 'owner-mutation-identity');
  if (!code && ['enable', 'disable', 'remove'].includes(verb)) check(value.enabled === (verb === 'enable'), 'owner-callable-state');
  return value;
}
async function install(label, fixture, enabled = false) {
  const value = await cli(label, ['install', fixture.path]);
  check(value.id === fixture.id && value.digest === fixture.digest && value.enabled === enabled, 'exact-package-revision');
}
async function states(label, expected) {
  const values = await cli(label, ['list']);
  check(Array.isArray(values), 'owner-list-array');
  equal(values.map(value => value.id).sort(), Object.values(expected).map(value => value.fixture.id).sort(), 'owner-list-identities');
  const observed = [];
  for (const { fixture, enabled, grants } of Object.values(expected)) {
    const value = values.find(item => item.id === fixture.id);
    check(value.digest === fixture.digest && value.enabled === enabled && Array.isArray(value.grants), 'owner-current-state');
    const keys = value.grants.map(grant => grant.op + ':' + grant.resource).sort();
    equal(keys, [...grants].sort(), 'owner-exact-grants');
    observed.push({ id: value.id, digest: value.digest, enabled: value.enabled, grants: keys });
  }
  report.effects.push({ case: label, expected: 'exact durable package state', observed });
}
const allGrants = ['read:note', 'write:note', 'get:service'];
function state(fixture, enabled, grants = []) { return { fixture, enabled, grants }; }
async function grantAll(label, fixture, role) {
  for (const op of ['read', 'write', 'get']) await action(label + '-' + op, 'grant', fixture,
    [op, op === 'get' ? 'service' : 'note', op === 'get' ? receivers[role].url : fixture.file]);
}
async function events(role) {
  const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId: sessions[role] }, maxMessages: 256 } });
  check(page?.hasMore === false && Array.isArray(page.records), 'complete-native-event-page');
  const values = page.records.filter(record => record.type === 'event').map(record => record.event);
  check(!values.some(event => ['turn/start', 'tool/call', 'tool/result'].includes(event.type)), 'no-model-or-tool-execution');
  return values;
}
function call(label, role, suffix, expected, { text, reason, input, name } = {}) {
  const operation = (async () => {
    stage = label;
    name ??= actualName('f107-' + role.toLowerCase() + '-' + suffix);
    const rows = await rpc('commands/list', { agentId: sessions[role] });
    check(Array.isArray(rows), 'native-command-catalog');
    const matches = rows.filter(row => row.name === name);
    check(matches.length === (expected === 'absent' ? 0 : 1), 'native-command-presence');
    const before = expected === 'absent' ? (await events(role)).filter(event => event.type.startsWith('command/')).length : undefined;
    const value = await rpc('commands/execute', { agentId: sessions[role], line: '/' + name + (input === undefined ? '' : ' ' + input), submittedAttachments: [] });
    const page = await events(role);
    const row = { case: label, generation, session: role, name, route: 'commands/execute', expected: { kind: expected, ...(reason ? { reason } : {}) },
      ...(input === undefined ? {} : { input: { bytes: Buffer.byteLength(input), sha256: digest(input) } }) };
    report.commands.push(row);
    if (expected === 'absent') {
      check(value == null, 'unknown-disabled-command-absent');
      check(page.filter(event => event.type.startsWith('command/')).length === before, 'absent-command-no-events');
      row.observed = { absent: true, listed: false }; return;
    }
    check(value && typeof value.commandId === 'string' && /^[\w:.-]{1,160}$/.test(value.commandId), 'native-command-id');
    equal(Object.keys(value.result).sort(), ['kind', 'text'], 'native-command-result-shape');
    check(value.result.kind === expected && typeof value.result.text === 'string', 'native-command-result-kind');
    const pair = page.filter(event => event.data?.commandId === value.commandId);
    equal(pair.map(event => event.type), ['command/run', 'command/done'], 'native-command-event-pair');
    check(pair[0].data.name === name && pair[1].data.text === value.result.text && pair[0].seq < pair[1].seq, 'native-command-event-content');
    row.observed = { kind: value.result.kind, commandId: value.commandId, listed: true,
      events: pair.map(event => ({ type: event.type, seq: event.seq })) };
    if (reason) {
      const tokens = [...new Set(value.result.text.match(/\bF107_(?:DENIED|BACKEND|BUSY|REVOKED|ISOLATION|CONFLICT|IDENTITY|INPUT)\b/g) || [])];
      equal(tokens, [reason], 'native-explicit-reason'); row.observed.reason = reason;
    } else {
      check(value.result.text.length > 0, 'visible-command-success');
      if (text !== undefined) check(value.result.text === text, 'exact-visible-success-body');
      row.observed.text = { bytes: Buffer.byteLength(value.result.text), sha256: digest(value.result.text), ...(text === undefined ? {} : { exactMatch: true }) };
    }
    return value;
  })();
  pendingCommands.add(operation);
  operation.then(() => pendingCommands.delete(operation), () => pendingCommands.delete(operation));
  return operation;
}
function actualName(localName) { return (host.previous ? '' : 'gxext-') + localName; }
async function unmounted(label, role, writeInput) {
  for (const command of fixtures[role].value.commands) {
    const suffix = command.name.startsWith('f107-') ? command.name.split('-').at(-1) : command.name;
    await call(label + suffix, role, suffix, 'absent', { name: actualName(command.name), ...(command.op === 'write' ? { input: writeInput } : {}) });
  }
}
async function namespace() {
  const rows = await rpc('commands/list', { agentId: sessions.A });
  const names = rows.map(row => row.name);
  for (const fixture of Object.values(fixtures)) for (const command of fixture.value.commands) {
    check(names.filter(name => name === actualName(command.name)).length === 1, 'restricted-command-prefix');
    if (command.name !== 'model') check(!names.includes(command.name), 'unprefixed-restricted-command-leaked');
  }
  const model = fixtures.A.value.commands.find(command => command.name === 'model');
  check(!!model, 'local-model-fixture-required');
  await call('restricted-model-has-reserved-prefix', 'A', 'model', 'success', { name: 'gxext-model', text: model.value });
  report.effects.push({ case: 'reserved-command-namespace', observed: { prefix: 'gxext-', localModel: true, stockClientModelCheckedIn: 'client' } });
}
async function files(label, a, b) {
  const observed = {};
  for (const [role, expected] of [['A', a], ['B', b]]) {
    const actual = await readFile(fixtures[role].file);
    check(actual.equals(Buffer.from(expected, 'utf8')), 'exact-file-effect');
    observed[role] = { expectedSha256: digest(expected), observedSha256: digest(actual), bytes: actual.length };
  }
  report.effects.push({ case: label, observed });
}
function traffic(label, a, b) {
  check(!receivers.A.state.violation && !receivers.B.state.violation, 'exact-loopback-request');
  equal([receivers.A.state.hits, receivers.B.state.hits], [a, b], 'receiver-hit-count');
  report.effects.push({ case: label, expected: { A: a, B: b }, observed: { A: receivers.A.state.hits, B: receivers.B.state.hits } });
}
async function fetchSuccess(label, role) {
  const before = [receivers.A.state.hits, receivers.B.state.hits];
  await call(label, role, 'fetch', 'success', { text: bodies[role] });
  before[role === 'A' ? 0 : 1]++;
  traffic(label + '-http-hit', ...before);
}
async function denied(label, role, suffix, input) {
  const before = [receivers.A.state.hits, receivers.B.state.hits];
  await call(label, role, suffix, 'error', { reason: 'F107_DENIED', input });
  traffic(label + '-no-http-effect', ...before);
}

async function processIdentity(pid) {
  try {
    const value = await readFile('/proc/' + pid + '/stat', 'utf8');
    const fields = value.slice(value.lastIndexOf(')') + 2).trim().split(/\s+/);
    check(fields.length > 19 && /^\d+$/.test(fields[19]), 'owned-process-birth');
    return { pid, birth: fields[19] };
  } catch (error) { if (['ENOENT', 'ESRCH'].includes(error.code)) return null; throw error; }
}
function processKey(value) { return value.pid + ':' + value.birth; }
async function ownedWorkers() {
  check(host && !host.closed, 'owned-live-host-required');
  const queue = [{ pid: host.child.pid, chain: [] }], seen = new Set(), workers = [];
  while (queue.length) {
    const { pid, chain } = queue.shift();
    if (seen.has(pid)) continue;
    seen.add(pid); check(seen.size <= 128, 'bounded-owned-process-tree');
    let children;
    try { children = await readFile('/proc/' + pid + '/task/' + pid + '/children', 'utf8'); }
    catch (error) { if (['ENOENT', 'ESRCH'].includes(error.code)) continue; throw error; }
    for (const childPid of children.trim().split(/\s+/).filter(Boolean).map(Number)) {
      const identity = await processIdentity(childPid); if (!identity) continue;
      const nextChain = [...chain, identity];
      try {
        const executable = await stat('/proc/' + childPid + '/exe', { bigint: true });
        if (executable.dev === workerIdentity.dev && executable.ino === workerIdentity.ino) workers.push({ ...identity, chain: nextChain });
      } catch (error) { if (!['ENOENT', 'ESRCH'].includes(error.code)) throw error; }
      queue.push({ pid: childPid, chain: nextChain });
    }
  }
  return workers;
}
async function reaped(label, chain) {
  for (const identity of chain) {
    const now = await processIdentity(identity.pid);
    check(!now || now.birth !== identity.birth, 'cancelled-subprocess-not-reaped');
  }
  report.processes.push({ case: label, expected: 'owned subprocesses reaped before completion', observed: chain.map(identity => ({ ...identity, reaped: true })) });
}
async function kernelWitness(worker) {
  const fields=async pid=>Object.fromEntries((await readFile(`/proc/${pid}/status`,'utf8')).split('\n').filter(l=>l.includes(':')).map(l=>{const at=l.indexOf(':');return [l.slice(0,at),l.slice(at+1).trim()];}));
  const parent=await fields(host.child.pid), child=await fields(worker.pid);
  const fds=(await readdir(`/proc/${worker.pid}/fd`)).sort();
  check(child.PPid===String(host.child.pid) && child.NoNewPrivs==='1' && child.Seccomp==='2' && Number(child.Seccomp_filters)>Number(parent.Seccomp_filters),'held-direct-child-kernel-seal');
  equal(fds,['0','1','2'],'held-child-has-only-stdio');
  check((await processIdentity(worker.pid))?.birth===worker.birth,'held-worker-lifetime');
  return {pid:worker.pid,birth:worker.birth,packagedExecutableMatch:true,nnP:1,seccompMode:2,parentFilters:Number(parent.Seccomp_filters),workerFilters:Number(child.Seccomp_filters),fds};
}

async function observeHost(kind, expectedKind, fields = {}) {
  const current = host, id = ++current.observationId, result = deferred();
  const listener = message => {
    if (message?.kind === expectedKind && message.id === id) result.resolve(message);
    else if (message?.kind === 'failure') result.reject(new CheckFailure('host-observer-failed'));
  };
  const exited = () => result.reject(new CheckFailure('host-observer-exited'));
  current.child.on('message', listener); current.child.once('close', exited);
  try {
    current.child.send({ kind, id, ...fields }, error => { if (error) result.reject(new CheckFailure('host-observer-ipc')); });
    return await bounded(result.promise, 3000, 'host-observer-timeout');
  } finally { current.child.off('message', listener); current.child.off('close', exited); }
}
async function heldRevocation(a, b, partial = false, expectedRevokedText) {
  const prefix = partial ? 'partial-' : '', phase = partial ? 'consumed-prefix' : 'before-headers';
  stage = prefix + 'selective-inflight-revoke';
  equal(await ownedWorkers(), [], 'no-worker-before-inflight');
  const before = [receivers.A.state.hits, receivers.B.state.hits];
  const beforeCommands = report.commands.length, beforeOwner = report.owner.length;
  const beforeResponses = [receivers.A.state.responses, receivers.B.state.responses];
  if (partial) await observeHost('observe-partial', 'partial-armed', { targets: ['A', 'B'].map(role => ({
    role, port: Number(new URL(receivers[role].url).port), bodyBytes: Buffer.byteLength(bodies[role]),
  })) });
  const heldA = receivers.A.hold(partial);
  const resultA = call(prefix + 'held-a-revoked', 'A', 'fetch', 'error', { reason: 'F107_REVOKED' });
  await bounded(heldA.entered.promise, 3000, 'a-held-request-not-arrived');
  const aWorkers = await ownedWorkers(); check(aWorkers.length === 1, 'a-live-static-worker');
  const heldB = receivers.B.hold(partial); let bSettled = false;
  const resultB = call(prefix + 'held-b-unaffected', 'B', 'fetch', 'success', { text: bodies.B });
  resultB.then(() => { bSettled = true; }, () => { bSettled = true; });
  await bounded(heldB.entered.promise, 3000, 'b-held-request-not-arrived');
  const both = await ownedWorkers();
  const bWorkers = both.filter(value => processKey(value) !== processKey(aWorkers[0]));
  check(both.length === 2 && bWorkers.length === 1 && both.some(value => processKey(value) === processKey(aWorkers[0])), 'independent-live-static-workers');
  report.processes.push({ case: prefix + 'held-workers', expected: 'two distinct packaged static workers', observed: {
    A: await kernelWitness(aWorkers[0]), B: await kernelWitness(bWorkers[0]),
  } });
  const serverBefore = { A: heldA.inspect(), B: heldB.inspect() };
  for (const state of Object.values(serverBefore)) check(state.headersSent === partial && state.prefixBytes === (partial ? 12 : 0)
    && !state.responseFinished && state.socketOpen, 'receiver-pre-revoke-state');
  let observedReads;
  if (partial) {
    const witness = await observeHost('inspect-partial', 'partial-read-states');
    check(witness.consumed === true, 'prefix-not-consumed-by-host');
    equal(witness.states, ['A', 'B'].map(role => ({ role, streams: 1, status: 200, consumed: true, buffered: 0,
      bodyBytesReceived: 12, consumedBytes: 12, incomplete: true, socketOpen: true })), 'partial-host-stream-state');
    check(heldA.prefixBytes === 12 && heldB.prefixBytes === 12, 'receiver-exact-prefix-length');
    observedReads = witness.states;
    report.effects.push({ case: 'partial-before-owner-revoke', prefixBytesPerStream: 12, observed: observedReads });
  }
  const started = performance.now();
  await action(prefix + 'revoke-a-network-inflight', 'revoke', a, ['get', 'service']);
  const revokeMilliseconds = performance.now() - started;
  await reaped(prefix + 'a-worker-gone-at-owner-return', aWorkers[0].chain);
  const failedA = await resultA;
  if (partial) check(typeof expectedRevokedText === 'string' && failedA.result.text === expectedRevokedText, 'revoked-error-differs-from-pre-header-baseline');
  else check(!failedA.result.text.includes(bodies.A.slice(0, 12)), 'revoked-result-exposed-prefix');
  const errorBody = { bytes: Buffer.byteLength(failedA.result.text), sha256: digest(failedA.result.text),
    ...(partial ? { exactMatchBeforeHeaders: true } : { beforeHeadersReference: true }) };
  await bounded(Promise.all([heldA.peerClosed.promise, heldA.socketExit.promise]), 2000, 'revoked-peer-not-closed');
  check(heldA.closed && heldA.socketClosed && !heldA.finished, 'revoked-response-not-incomplete');
  await reaped(prefix + 'a-worker-reaped', aWorkers[0].chain);
  const remaining = await ownedWorkers();
  check(remaining.length === 1 && processKey(remaining[0]) === processKey(bWorkers[0]) && !bSettled && !heldB.closed && !heldB.socketClosed, 'b-request-not-cancelled');
  heldB.release();
  await resultB;
  await reaped(prefix + 'b-worker-reaped', bWorkers[0].chain);
  traffic(prefix + 'selective-revoke-exact-hits', before[0] + 1, before[1] + 1);
  equal([receivers.A.state.responses, receivers.B.state.responses], [beforeResponses[0], beforeResponses[1] + 1], 'selective-revoke-exact-response-count');
  report.effects.push({ case: prefix + 'selective-revoke', expected: { A: 'peer closed without completed body or returned prefix', B: 'still pending then exact success' },
    observed: { aPeerClosed: heldA.closed, aSocketClosed: heldA.socketClosed, aResponseFinished: heldA.finished,
      aReturnedNoPrefix: true, errorBody, bSurvivedUntilRelease: true, revokeMilliseconds } });
  await denied(prefix + 'a-next-network-denied', 'A', 'fetch');
  await fetchSuccess(prefix + 'b-next-network-still-usable', 'B');
  await states(prefix + 'single-network-grant-removed', { A: state(a, true, ['write:note']), B: state(b, true, allGrants) });
  (report.streamRevocations ??= []).push({ phase, errorBody, receiversBeforeRevoke: serverBefore, ...(observedReads ? { preRevoke: observedReads } : {}),
    ownerCalls: report.owner.length - beforeOwner, commandCalls: report.commands.length - beforeCommands,
    revoked: report.commands.slice(beforeCommands).filter(row => row.observed?.reason === 'F107_REVOKED').length,
    httpHits: { A: receivers.A.state.hits - before[0], B: receivers.B.state.hits - before[1] },
    completedBodies: { A: receivers.A.state.responses - beforeResponses[0], B: receivers.B.state.responses - beforeResponses[1] }, revokeMilliseconds });
  return failedA.result.text;
}
async function edition(fixture, leaf, value) {
  const bytes = Buffer.from(JSON.stringify(value, null, 2) + '\n');
  const path = join(HOME, 'packages', leaf);
  await writeFile(path, bytes, { flag: 'wx', mode: 0o600 });
  return { ...fixture, path, value, digest: digest(bytes) };
}

async function available() {
  const a = fixtures.A, b = fixtures.B;
  await install('install-a', a); await install('install-b', b);
  await states('initial-disabled-empty-grants', { A: state(a, false), B: state(b, false) });
  await call('installed-disabled-a', 'A', 'note', 'absent');
  await action('enable-a', 'enable', a); await action('enable-b', 'enable', b);
  await call('a-custom-native-text', 'A', 'note', 'success', { text: a.value.commands[0].value });
  await call('b-custom-native-text', 'B', 'note', 'success', { text: b.value.commands[0].value });
  await namespace();
  // The verifier owns this ordinary file on the retained output mount. It never mounts FUSE/NFS or induces a stall.
  const outside = join(HOME, 'other-backend.txt'), sentinel = 'Unchanged outside the admitted tmpfs anchor.\n';
  await writeFile(outside, sentinel, {flag:'wx',mode:0o600});
  const outsideFs = await statfs(outside, {bigint:true});
  check(outsideFs.type !== TMPFS_MAGIC, 'non-admitted-control-requires-real-non-tmpfs');
  for (const op of ['read','write']) await action('outside-file-grant-refused-'+op, 'grant', a, [op,'note',outside], 'F107_BACKEND');
  await denied('outside-refusal-gave-no-read', 'A', 'read');
  await denied('outside-refusal-gave-no-write', 'A', 'write', raw.A);
  check(await readFile(outside, 'utf8') === sentinel, 'outside-owner-file-changed');
  report.effects.push({ case: 'unadmitted-file-backend', observed: { binding: await fileSnapshot(outside),
    fsMagic: outsideFs.type.toString(16), grantReason: 'F107_BACKEND', unchangedSha256: digest(sentinel) } });
  await grantAll('authorize-only-a', a, 'A');
  await call('bare-write-native-input-refusal', 'A', 'write', 'error', { reason: 'F107_INPUT' });
  await call('empty-write-native-input-refusal', 'A', 'write', 'error', { reason: 'F107_INPUT', input: '' });
  await files('missing-input-left-files-unchanged', initial.A, initial.B);
  await call('a-authorized-read', 'A', 'read', 'success', { text: initial.A });
  await call('a-authorized-write-verbatim', 'A', 'write', 'success', { input: raw.A });
  await call('a-visible-written-file', 'A', 'read', 'success', { text: raw.A });
  await fetchSuccess('a-authorized-http', 'A');
  await denied('b-file-read-explicit-denial', 'B', 'read');
  await denied('b-file-write-explicit-denial', 'B', 'write', raw.B);
  await denied('b-network-explicit-denial', 'B', 'fetch');
  await files('only-a-file-changed', raw.A, initial.B); traffic('only-a-receiver-hit', 1, 0);
  await grantAll('authorize-b-own-resources', b, 'B');
  await call('b-authorized-own-read', 'B', 'read', 'success', { text: initial.B });
  await call('b-authorized-own-write', 'B', 'write', 'success', { input: raw.B });
  await call('b-visible-own-file', 'B', 'read', 'success', { text: raw.B });
  await fetchSuccess('b-authorized-own-http', 'B');
  await files('both-files-independent', raw.A, raw.B);
  await install('same-bytes-a-idempotent', a, true);
  await states('same-bytes-preserves-live-grants', { A: state(a, true, allGrants), B: state(b, true, allGrants) });

  const collision = await edition(b, 'b-collision.json', { ...b.value, version: '1.1.0', commands: [...b.value.commands,
    { name: 'f107-b-probe', op: 'text', value: 'F107 provisional command' },
    { name: 'f107-a-note', op: 'text', value: 'F107 collision must never replace A' }] });
  await install('update-b-collision-edition', collision);
  await action('genuine-native-name-conflict', 'enable', collision, [], 'F107_CONFLICT');
  await call('collision-keeps-incumbent-a', 'A', 'note', 'success', { text: a.value.commands[0].value });
  await call('collision-rolls-back-b', 'B', 'note', 'absent');
  await call('collision-rolls-back-earlier-registration', 'B', 'probe', 'absent');
  await states('collision-disabled-without-grants', { A: state(a, true, allGrants), B: state(collision, false) });
  await install('restore-independent-b-edition', b);
  await action('collision-revision-stale', 'enable', collision, [], 'F107_IDENTITY');
  await action('restore-enable-b', 'enable', b);
  await denied('b-restore-does-not-inherit-file-right', 'B', 'write', 'must not be written');
  await denied('b-restore-does-not-inherit-network-right', 'B', 'fetch');
  await grantAll('restore-b-explicit-grants', b, 'B');
  await call('both-active-again-b', 'B', 'note', 'success', { text: b.value.commands[0].value });
  await files('collision-left-files-unchanged', raw.A, raw.B);
  const { verifySharedFile } = await import('./shared-file-cases.mjs');
  report.sharedFile = await verifySharedFile(context());
  await validateSharedEvidence(report.sharedFile);
  await files('shared-file-restored-original-effects', raw.A, raw.B);
  await states('shared-file-restored-owner-grants', { A: state(a, true, allGrants), B: state(b, true, allGrants) });

  await action('revoke-only-a-read', 'revoke', a, ['read', 'note']);
  await states('single-file-grant-removed', { A: state(a, true, ['write:note', 'get:service']), B: state(b, true, allGrants) });
  await denied('a-revoked-read-denied', 'A', 'read');
  await call('a-separate-write-grant-survives', 'A', 'write', 'success', { input: raw.A });
  const revokedBeforeHeaders = await heldRevocation(a, b);
  await action('partial-regrant-a-network', 'grant', a, ['get', 'service', receivers.A.url]);
  await heldRevocation(a, b, true, revokedBeforeHeaders);
  await action('disable-a', 'disable', a);
  await unmounted('disabled-a-', 'A', 'disabled write');
  await fetchSuccess('b-remains-live-while-a-disabled', 'B');
  await action('reenable-a', 'enable', a);
  await call('reenabled-a-native-text', 'A', 'note', 'success', { text: a.value.commands[0].value });
  await denied('reenable-does-not-resurrect-read', 'A', 'read');
  await denied('reenable-does-not-resurrect-network', 'A', 'fetch');
  await call('reenable-preserves-only-write-grant', 'A', 'write', 'success', { input: raw.A });
  await files('revocation-and-disable-effects', raw.A, raw.B);
  equal(await ownedWorkers(), [], 'workers-drained-before-cold-close');
  const oldPid = host.child.pid;
  await stopHost(); await start({ restrictedExtensions: false });
  check(host.child.pid !== oldPid, 'default-off-distinct-os-process'); await newSessions();
  const offPid = host.child.pid;
  const beforeOff = [receivers.A.state.hits, receivers.B.state.hits];
  await cli('default-off-owner-command-refused', ['list'], 'F107_OFFLINE');
  for (const role of ['A', 'B']) await unmounted('default-off-' + role + '-', role, 'default-off write');
  await files('default-off-persisted-grants-no-file-effects', raw.A, raw.B);
  traffic('default-off-persisted-grants-no-network-effects', ...beforeOff);
  equal(await ownedWorkers(), [], 'default-off-no-restricted-worker');
  await stopHost(); await start(); check(![oldPid, offPid].includes(host.child.pid), 'cold-distinct-os-process'); await newSessions();
  await states('cold-persisted-selective-revoke', { A: state(a, true, ['write:note']), B: state(b, true, allGrants) });
  await denied('cold-a-read-still-revoked', 'A', 'read');
  await denied('cold-a-network-still-revoked', 'A', 'fetch');
  const coldText = 'F107 A cold permitted write\nno extra newline';
  await call('cold-a-remaining-write-works', 'A', 'write', 'success', { input: coldText });
  await call('cold-b-file-still-readable', 'B', 'read', 'success', { text: raw.B });
  await fetchSuccess('cold-b-network-still-usable', 'B');
  await files('cold-exact-effects', coldText, raw.B);

  const a2 = await edition(a, 'a-v2.json', { ...a.value, version: '2.0.0', commands: a.value.commands.map(command => command.op === 'text'
    ? { ...command, value: 'F107 A second revision' } : command) });
  await install('update-a-new-exact-digest', a2);
  await states('new-digest-disabled-empty-grants', { A: state(a2, false), B: state(b, true, allGrants) });
  await call('new-digest-unmounted-until-enable', 'A', 'note', 'absent');
  await action('old-digest-enable-rejected', 'enable', a, [], 'F107_IDENTITY');
  await action('old-digest-grant-rejected', 'grant', a, ['read', 'note', a.file], 'F107_IDENTITY');
  await action('enable-new-digest', 'enable', a2);
  await call('new-digest-visible-text', 'A', 'note', 'success', { text: 'F107 A second revision' });
  for (const suffix of ['read', 'write', 'fetch']) await denied('new-digest-no-inherited-' + suffix, 'A', suffix, suffix === 'write' ? 'ungranted revision write' : undefined);
  await files('new-digest-denials-no-file-effects', coldText, raw.B);
  await grantAll('new-digest-explicit-grants', a2, 'A');
  await call('new-digest-granted-read', 'A', 'read', 'success', { text: coldText });
  await call('new-digest-granted-write', 'A', 'write', 'success', { input: raw.A });
  await fetchSuccess('new-digest-granted-http', 'A');
  await action('remove-a', 'remove', a2);
  await states('remove-drops-owner-entry', { B: state(b, true, allGrants) });
  await unmounted('removed-a-', 'A', 'removed write');
  await call('remove-keeps-b-live', 'B', 'read', 'success', { text: raw.B });
  await install('reinstall-same-revision-starts-blank', a2);
  await states('reinstall-no-grants', { A: state(a2, false), B: state(b, true, allGrants) });
  await action('enable-reinstalled-a', 'enable', a2);
  await call('reinstalled-native-text', 'A', 'note', 'success', { text: 'F107 A second revision' });
  for (const suffix of ['read', 'write', 'fetch']) await denied('reinstall-no-inherited-' + suffix, 'A', suffix, suffix === 'write' ? 'reinstalled write' : undefined);
  await files('reinstall-denials-no-file-effects', raw.A, raw.B);
  await fetchSuccess('b-survives-a-update-remove-reinstall', 'B');
  await action('cleanup-remove-a', 'remove', a2); await action('cleanup-remove-b', 'remove', b);
  await states('final-owner-inventory-empty', {});
  await call('final-a-unmounted', 'A', 'note', 'absent'); await call('final-b-unmounted', 'B', 'note', 'absent');
  equal(await ownedWorkers(), [], 'all-restricted-workers-drained');
  report.status = 'PASS';
}

async function unavailable() {
  const a = fixtures.A, b = fixtures.B;
  await install('unavailable-install-a-disabled', a); await install('unavailable-install-b-disabled', b);
  await grantAll('unavailable-explicit-a-grants', a, 'A');
  for (const [role, fixture] of [['A', a], ['B', b]]) {
    await action('unavailable-enable-' + role, 'enable', fixture, [], 'F107_ISOLATION');
    await unmounted('unavailable-' + role + '-', role, 'isolation refusal write');
  }
  await states('unavailable-no-callable-package', { A: state(a, false, allGrants), B: state(b, false) });
  await files('unavailable-files-unchanged', initial.A, initial.B); traffic('unavailable-receivers-untouched', 0, 0);
  equal(await ownedWorkers(), [], 'unavailable-no-surviving-worker');
  const oldPid = host.child.pid;
  await stopHost(); await start(); check(host.child.pid !== oldPid, 'unavailable-cold-distinct-process'); await newSessions();
  await states('unavailable-cold-still-disabled', { A: state(a, false, allGrants), B: state(b, false) });
  await action('unavailable-cold-enable-explicit-refusal', 'enable', a, [], 'F107_ISOLATION');
  await call('unavailable-cold-not-dispatchable', 'A', 'note', 'absent');
  await call('unavailable-cold-network-not-dispatchable', 'A', 'fetch', 'absent');
  await action('unavailable-remove-a', 'remove', a); await action('unavailable-remove-b', 'remove', b);
  await states('unavailable-final-empty', {});
  await files('unavailable-cold-files-unchanged', initial.A, initial.B); traffic('unavailable-cold-receivers-untouched', 0, 0);
  report.status = 'ISOLATION_UNAVAILABLE';
  report.unavailable = { explicitReason: 'F107_ISOLATION', enabled: false, callable: false,
    negativeCasePassed: true, availableFunctionalityTested: false, coldScope: 'persisted-disabled-records' };
}

// A real previous Host writes its own registry. No fabricated grants or direct state edits.
async function upgrade() {
  const { A:a, B:b } = fixtures;
  await install('old-install-a',a); await install('old-install-b',b);
  await action('old-enable-a','enable',a); await action('old-enable-b','enable',b);
  await grantAll('old-grant-a',a,'A'); await grantAll('old-grant-b',b,'B');
  await call('old-a-write','A','write','success',{input:raw.A});
  await call('old-b-read','B','read','success',{text:initial.B});
  await fetchSuccess('old-a-url','A');
  const before=[receivers.A.state.hits,receivers.B.state.hits];
  await stopHost(); await start(); await newSessions();
  await states('upgrade-preserves-only-url-rights',{A:state(a,true,['get:service']),B:state(b,true,['get:service'])});
  traffic('upgrade-did-not-send-http',...before);
  for (const role of ['A','B']) {
    await denied('upgrade-old-read-gone-'+role,role,'read');
    await denied('upgrade-old-write-gone-'+role,role,'write','not permitted');
    await fetchSuccess('upgrade-still-owned-url-'+role,role);
  }
  await files('upgrade-left-file-bytes-alone',raw.A,initial.B);
  await action('upgrade-explicitly-regrant-one-file','grant',a,['read','note',a.file]);
  await call('regranted-file-works','A','read','success',{text:raw.A});
  await stopHost(); await start(); await newSessions();
  await states('subsequent-cold-preserves-new-file-binding',{A:state(a,true,['read:note','get:service']),B:state(b,true,['get:service'])});
  await call('cold-regranted-a-read','A','read','success',{text:raw.A});
  await denied('cold-b-file-still-requires-regrant','B','read');
  await action('upgrade-cleanup-a','remove',a); await action('upgrade-cleanup-b','remove',b);
  report.status='PASS';
}

async function client() {
  const { A: a, B: b } = fixtures;
  await install('client-install-a', a); await install('client-install-b', b);
  await action('client-enable-a', 'enable', a); await action('client-enable-b', 'enable', b);
  await grantAll('client-authorize-a', a, 'A'); await grantAll('client-authorize-b', b, 'B');
  await states('client-long-profile-owner-ready', { A: state(a, true, allGrants), B: state(b, true, allGrants) });
  const { verifyClient } = await import('./client-verify.mjs');
  report.client = await verifyClient(context());
  check(report.client?.status === 'PASS' && report.client.cleanup?.browserClosed === true
    && report.client.cleanup.profileRemoved === true, 'client-returned-effects-and-cleanup');
  equal(await ownedWorkers(), [], 'client-workers-drained');
  await action('client-cleanup-remove-a', 'remove', a); await action('client-cleanup-remove-b', 'remove', b);
  await states('client-final-owner-inventory-empty', {});
  report.status = 'PASS';
}

const watchdog = setTimeout(() => interruption.abort(new CheckFailure('coordinator-timeout')), 180000);
for (const signal of ['SIGINT', 'SIGTERM']) process.once(signal, () => interruption.abort(new CheckFailure('coordinator-interrupted')));
try {
  await prepare(); await start({previous:report.mode==='upgrade'}); await newSessions();
  if (report.mode === 'available') await available();
  else if (report.mode === 'client') await client();
  else if (report.mode === 'upgrade') await upgrade();
  else await unavailable();
} catch (error) {
  failure = { stage, code: safeFailure(error) }; report.status = 'FAIL';
} finally {
  interruption.abort(); clearTimeout(watchdog);
  try { await stopHost(); } catch (error) { failure ??= { stage: 'cleanup-host', code: safeFailure(error) }; report.status = 'FAIL'; }
  await Promise.allSettled([...pendingCommands]);
  let receiversClosed = true;
  for (const receiver of Object.values(receivers)) {
    try { await receiver.close(); } catch { receiversClosed = false; failure ??= { stage: 'cleanup-receiver', code: 'receiver-cleanup' }; report.status = 'FAIL'; }
  }
  for (const owned of [temporary,shmScratch]) if (owned) await rm(owned, { recursive: true, force: true }).catch(() => {
    failure ??= { stage: 'cleanup-private-tmp', code: 'temporary-cleanup' }; report.status = 'FAIL';
  });
  report.cleanup = { hostsReaped: report.lifecycle.every(row => row.exitCode === 0 && row.signal === null),
    nativeShutdowns: report.lifecycle.every(row => row.nativeShutdown && !row.forced),
    ownerCliReaped: report.owner.every(row => row.observed?.reaped), receiversClosed, pendingCommands: pendingCommands.size };
}
if (failure) report.failure = failure;
report.passed = !failure && ['PASS', 'ISOLATION_UNAVAILABLE'].includes(report.status)
  && report.cleanup.hostsReaped && report.cleanup.nativeShutdowns && report.cleanup.ownerCliReaped
  && report.cleanup.receiversClosed && report.cleanup.pendingCommands === 0;
report.counts = {
  ownerCalls: report.owner.length,
  commandCalls: report.commands.length,
  denied: report.commands.filter(row => row.observed?.reason === 'F107_DENIED').length,
  revoked: report.commands.filter(row => row.observed?.reason === 'F107_REVOKED').length,
  absent: report.commands.filter(row => row.observed?.absent).length,
  nativeEventPairs: report.commands.filter(row => row.observed?.events?.length === 2).length,
  hostGenerations: report.lifecycle.length,
  isolationRefusals: report.owner.filter(row => row.observed?.code === 'F107_ISOLATION').length,
  inputRefusals: report.commands.filter(row => row.observed?.reason === 'F107_INPUT').length,
  streamCases: report.streamRevocations?.map(value => ({ phase: value.phase, ownerCalls: value.ownerCalls, commandCalls: value.commandCalls,
    revoked: value.revoked, httpHits: value.httpHits, completedBodies: value.completedBodies })) ?? [],
  httpHits: { A: receivers.A?.state.hits ?? 0, B: receivers.B?.state.hits ?? 0 },
};
if (admitted) {
  // Only this explicit allowlist-built receipt is persisted; never child stdout/stderr, cookies, login URLs, or error messages.
  try {
    await writeFile(join(outputDir, 'observations.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
    process.stdout.write('GXDE_F107_RESTRICTED ' + JSON.stringify(report) + '\n');
  } catch { process.stderr.write('F107_QA_RECEIPT_WRITE_FAILED\n'); process.exitCode = 1; }
} else process.stderr.write('F107_QA_BOUNDARY_REFUSED\n');
if (!report.passed || !admitted) process.exitCode = 1;
