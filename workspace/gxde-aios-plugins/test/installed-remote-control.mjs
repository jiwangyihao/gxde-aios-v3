// Exercise only an installed payload and an unmodified official loopback Server.
// The upstream minimal Server does not implement QR device pairing; a refusal is not success.
import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { spawn } from 'node:child_process';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

import { writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const [runtimeArg, serverArg, outputArg, installedDshHome] = process.argv.slice(2);
const runtime = resolve(runtimeArg), output = resolve(outputArg);
const home = join(output, 'home');
await mkdir(home, { recursive: true, mode: 0o700 });
const env = { PATH: '/usr/bin:/bin', HOME: home, M9_TEST_HOME: home,
  DSH_HOME: installedDshHome ? resolve(installedDshHome) : join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
  XDG_CONFIG_HOME: join(home, 'config'), XDG_DATA_HOME: join(home, 'data'), XDG_STATE_HOME: join(home, 'state'),
  XDG_CACHE_HOME: join(home, 'cache'), XDG_RUNTIME_DIR: join(home, 'run'), TMPDIR: join(home, 'tmp'),
  LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1',
  GXDE_REMOTE_WITNESS_RUNTIME: runtime, GXDE_REMOTE_WITNESS_STATE: join(output, 'observed-state.json') };
for (const path of Object.values(env).filter(value => value.startsWith(home + '/'))) await mkdir(path, { recursive: true, mode: 0o700 });
const nodePackage = JSON.parse(await readFile(join(runtime, 'node_modules/node/package.json'), 'utf8'));
const dshPackage = JSON.parse(await readFile(join(runtime, 'node_modules/@deepseek-ai/dsh/package.json'), 'utf8'));
const manifest = installedDshHome ? null : JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json'), 'utf8'));
const node = join(runtime, 'node_modules/node', nodePackage.bin.node);
if (installedDshHome) {
  const base = createRequire(join(runtime, 'package.json'));
  for (const name of ['gxde-plugin-remote-companion', 'ds-harness-remote']) {
    assert.throws(() => base.resolve(name), { code: 'MODULE_NOT_FOUND' }, 'Stock DSH must not supply a same-name built-in');
  }
}
const entry = join(runtime, installedDshHome ? 'node_modules/@deepseek-ai/dsh/lib/bin.js' : manifest.entry);
env.GXDE_REMOTE_WITNESS_ENTRY = entry;
env.GXDE_REMOTE_WITNESS_PACKAGES = installedDshHome ? join(env.DSH_HOME, 'profiles/web') : runtime;
const { createRemoteServer } = await import(pathToFileURL(resolve(serverArg)).href);
const reservation = createServer();
await new Promise((done, reject) => { reservation.once('error', reject); reservation.listen(0, '127.0.0.1', done); });
const port = reservation.address().port;
await new Promise((done, reject) => reservation.close(error => error ? reject(error) : done()));
const origin = 'http://127.0.0.1:' + port;
const account = randomUUID() + '@example.test';
const password = randomBytes(32).toString('base64url');
const serverConfig = { account, password, publicUrl: origin,
  dataFile: join(output, 'server/state.json'), logLevel: 'error' };
let revokedAuthorization;
let revokedDevice;
function makeServer() {
  const instance = createRemoteServer(serverConfig);
  // Observe only our synthetic Host's native self-revocation. The bearer stays
  // in memory; neither it nor any account response is written to the receipt.
  instance.server.prependListener('request', request => {
    if (request.method === 'DELETE' && request.url === '/api/v1/devices/self') {
      revokedAuthorization = request.headers.authorization;
      assert.ok(revokedAuthorization?.startsWith('Bearer '), 'Native self-revocation requires a real device bearer');
      revokedDevice = instance.store.authenticate(revokedAuthorization.slice(7)).descriptor;
    }
  });
  return instance;
}
let server = makeServer();
async function listenServer() {
  await new Promise((done, reject) => { server.server.once('error', reject); server.server.listen(port, '127.0.0.1', done); });
}
await listenServer();
const overlay = join(output, 'observer.patch.json');
await writeFile(overlay, JSON.stringify([
  { id: 'web-runtime', config: { openBrowser: false, printUrl: true, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
  { insert: [{ id: 'gxde-installed-remote-observer', name: fileURLToPath(new URL('./remote-installed-observer.mjs', import.meta.url)) }] },
]), { mode: 0o600 });
const receipt = { scope: 'Installed CLI and real official minimal Server on owned loopback; no physical device',
  versions: manifest?.versions ?? { node: nodePackage.version, '@deepseek-ai/dsh': dshPackage.version },
  runtime, launchMode: installedDshHome ? 'native-installed-plugin' : 'managed-host',
  serverOrigin: origin, qrPairingCompleted: false,
  qrPairingBoundary: 'Official minimal Server has no device-pairing implementation', generations: [] };
let running;
async function until(read, predicate, label, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await read();
    if (predicate(value)) return value;
    await delay(50);
  }
  throw new Error('Timed out: ' + label);
}
async function observed() {
  try { return JSON.parse(await readFile(env.GXDE_REMOTE_WITNESS_STATE, 'utf8')); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
async function launch() {
  const ready = Promise.withResolvers(), closed = Promise.withResolvers();
  const child = spawn(node, [entry, 'web', '--patch', overlay, '--no-open', '--host', '127.0.0.1', '--port', '0'], { cwd: home, env, stdio: ['ignore', 'pipe', 'pipe'] });
  let buffered = '';
  child.once('error', () => ready.reject(new Error('Installed Host could not spawn')));
  child.once('close', (code, signal) => { closed.resolve({ code, signal }); ready.reject(new Error('Installed Host closed before readiness')); });
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', text => {
    recordDiagnostics(text);
    buffered += text;
    if (buffered.length > 1048576) return ready.reject(new Error('Excessive Host output'));
    for (const match of buffered.matchAll(/http:\/\/127\.0\.0\.1:\d+[^\s"'<>]*/g)) {
      const url = new URL(match[0]);
      if (url.searchParams.has('token')) ready.resolve(url);
    }
  });
  const errorCodes = new Set(), missingPackages = new Set(), errorTypes = new Set();
  child.stderr.setEncoding('utf8');
  function recordDiagnostics(text) {
    for (const match of text.matchAll(/\bERR_[A-Z0-9_]+\b/g)) errorCodes.add(match[0]);
    for (const match of text.matchAll(/Cannot find (?:package|module) ['"]([@A-Za-z0-9_./-]+)['"]/g)) missingPackages.add(match[1]);
    for (const match of text.matchAll(/\b(?:TypeError|ReferenceError|SyntaxError)\b/g)) errorTypes.add(match[0]);
    writeFileSync(join(output, 'startup-diagnostics.json'), JSON.stringify({ pid: child.pid,
      errorCodes: [...errorCodes], missingPackages: [...missingPackages], errorTypes: [...errorTypes],
      rawMessagesRetained: false }), { mode: 0o600 });
  }
  child.stderr.on('data', recordDiagnostics);
  const timeout = setTimeout(() => ready.reject(new Error('Installed CLI readiness timed out')), 15000);
  running = { child, closed };
  let url;
  try { url = await ready.promise; } finally { clearTimeout(timeout); buffered = ''; }
  const login = await fetch(url, { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok(cookie, 'Native local authentication did not issue its cookie');
  const endpoint = url.origin;
  const invoke = async (method, payload = {}, authenticated = true) => {
    const response = await fetch(new URL('/ds-harness-remote/' + method, endpoint), {
      method: 'POST', headers: { 'content-type': 'application/json', ...(authenticated ? { cookie } : {}) },
      body: JSON.stringify({ type: 'client-request', rpcId: randomUUID(), method, payload }),
    });
    return { http: response.status, result: response.headers.get('content-type')?.includes('application/json') ? (await response.json()).result : undefined };
  };
  await until(() => invoke('status'), value => value.http === 200 && value.result?.ok && value.result.value?.hostAuthorizationAvailable, 'native Remote control startup');
  await until(observed, value => value?.pid === child.pid && value.companion.available, 'installed companion injection');
  return invoke;
}
async function stop() {
  if (!running) return;
  const { child, closed } = running;
  if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
  const timeout = setTimeout(() => { if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL'); }, 10000);
  const result = await closed.promise.finally(() => clearTimeout(timeout));
  running = null;
  assert.deepEqual(result, { code: 0, signal: null }, 'Installed Host did not stop normally');
  return result;
}
try {
  let invoke = await launch();
  for (const method of ['status', 'settings.get', 'host.pairing.start', 'host.pairing.status', 'host.pairing.confirm', 'host.pairing.cancel']) {
    assert.equal((await invoke(method, {}, false)).http, 401, 'Unauthenticated Remote route was not denied');
  }
  const first = await observed();
  assert.equal(first.desktopControlServicePresent, false);
  assert.equal(first.companion.authorized, false);
  assert.equal((await invoke('settings.server.set', { serverUrl: origin })).result?.ok, true, 'Native server selection was not saved');
  const settings = await invoke('settings.get');
  assert.equal(settings.result?.value?.config?.serverUrl, origin, 'Selected loopback server was not read back');
  const pairing = await invoke('host.pairing.start');
  assert.equal(pairing.result?.ok, false, 'A minimal server cannot complete native QR pairing');
  assert.equal(pairing.result?.error?.details?.remoteCode, 'PAIRING_UNSUPPORTED', 'Unsupported pairing was not reported by the real native endpoint');
  const login = await invoke('host.account.login', { email: account, password });
  assert.equal(login.result?.ok, true, 'Temporary account authorization against the real loopback server failed');
  login.result = undefined;
  const online = await until(() => invoke('status'), value => value.result?.value?.host?.online === true, 'real Host server connection');
  const witness = await until(observed, value => value?.companion.authorized === true && value.companion.online === true, 'companion native status');
  assert.deepEqual(witness.counters, { modelRequests: 0, toolExecutions: 0, approvalRequests: 0 });
  await server.close();
  await until(() => invoke('status'), value => value.result?.value?.host?.online === false, 'real Server outage observed');
  server = makeServer();
  await listenServer();
  // Remote 0.6.9 waits up to 30 seconds before reconnecting, even on loopback.
  await until(() => invoke('status'), value => value.result?.value?.host?.online === true,
    'same Server state recovered after outage', 30000 + 15000);
  const recovered = await until(observed, value => value?.companion.online === true, 'companion recovered after Server outage');
  assert.deepEqual(recovered.counters, { modelRequests: 0, toolExecutions: 0, approvalRequests: 0 });
  receipt.serverOutageRecovered = true;
  receipt.generations.push({ modules: witness.modules, nativeBundles: witness.nativeBundles,
    companion: witness.companion, counters: witness.counters, nativeHostOnline: online.result.value.host.online, stop: await stop() });
  invoke = await launch();
  assert.equal((await invoke('settings.get')).result?.value?.config?.serverUrl, origin, 'Native server selection did not survive restart');
  await until(() => invoke('status'), value => value.result?.value?.host?.online === true, 'saved native authorization after restart');
  const restarted = await until(observed, value => value?.companion.online === true, 'restarted companion');
  assert.equal((await invoke('settings.logout')).result?.ok, true, 'Native logout was not accepted');
  await until(() => invoke('status'), value => value.result?.value?.host?.authorized === false, 'native authorization removal');
  const loggedOut = await until(observed, value => value?.companion.authorized === false, 'companion native authorization removal');
  assert.deepEqual(loggedOut.counters, { modelRequests: 0, toolExecutions: 0, approvalRequests: 0 });
  assert.ok(revokedAuthorization?.startsWith('Bearer '), 'The real Host did not revoke its synthetic device credential');
  const revoked = await fetch(new URL('/api/v1/me', origin), {
    headers: { authorization: revokedAuthorization }, signal: AbortSignal.timeout(5000),
  });
  assert.equal(revoked.status, 401, 'The revoked Host credential was still accepted');
  const revokedCode = (await revoked.json()).error?.code;
  // The official Store deletes the token records on revoke. Its old bearer is
  // AUTH_INVALID; the retained device tombstone is separately DEVICE_REVOKED.
  assert.equal(revokedCode, 'AUTH_INVALID', 'The revoked token record was not invalidated');
  assert.throws(() => server.store.get(revokedDevice.deviceId),
    error => error.code === 'DEVICE_REVOKED' && error.status === 403, 'The revoked device tombstone was not retained');
  revokedAuthorization = undefined;
  receipt.revokedCredential = { request: 'GET /api/v1/me', http: 401, code: revokedCode,
    selfRevocationAuthenticated: true, deviceTombstone: 'DEVICE_REVOKED',
    scope: 'Synthetic account-owned Host self-revocation, not a phone pairing relationship' };
  receipt.generations.push({ modules: restarted.modules, companionBeforeLogout: restarted.companion,
    serverSettingPersisted: true, nativeAuthorizationRecovered: true, nativeLogoutObserved: true, stop: await stop() });
  receipt.unauthenticatedStatus = 401;
  receipt.pairingErrorCode = 'PAIRING_UNSUPPORTED';
  receipt.status = 'installed-control-and-account-connection-passed-qr-pairing-unavailable';
  await writeFile(join(output, 'result.json'), JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  console.log('GXDE_INSTALLED_REMOTE_CONTROL ' + JSON.stringify({ status: receipt.status, generations: receipt.generations.length, qrPairingCompleted: false }));
} finally {
  try { await stop(); }
  finally {
    try { await server.close(); }
    finally {
      revokedAuthorization = undefined;
      await Promise.all([home, join(output, 'server'), overlay].map(path => rm(path, { recursive: true, force: true })));
    }
  }
}
