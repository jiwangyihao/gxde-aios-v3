// Actual prepared payload: no source modules are imported by the spawned host.
import assert from 'node:assert/strict';
import { spawn, execFile } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { promisify } from 'node:util';
import { contextHome } from './context-host.mjs';
import { verifyUnconfiguredRemote } from './remote-control.mjs';

const {home} = await contextHome();
process.env.M9_TEST_HOME = home;
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, {mode: 0o700});
const runtime = resolve(process.argv[2]);
const manifest = JSON.parse(await readFile(join(runtime, 'gxde-host-runtime.json'), 'utf8'));
assert.equal(manifest.browserExecutable, null, 'Use the actual no-browser payload');
assert.equal(manifest.versions['ds-harness-remote'], '0.6.9');
assert.ok(manifest.versions['gxde-plugin-remote-companion'], 'The built companion must be shipped');
const node = join(runtime, manifest.node), entry = join(runtime, manifest.entry);
const overlay = join(home, 'smoke.patch.json');
await writeFile(overlay, JSON.stringify([
  {id: 'web-runtime', config: {openBrowser: false, printUrl: true, surfaceContext: false}},
  {id: 'session-controller', config: {nativeOpen: false}},
]), {mode: 0o600});
const ready = Promise.withResolvers(), closed = Promise.withResolvers();
const child = spawn(node, [entry, 'web', '--patch', overlay, '--port', '0'],
  {cwd: home, env: process.env, stdio: ['ignore', 'pipe', 'pipe']});
let buffered = '', diagnostic = '';
child.on('error', error => ready.reject(error));
child.on('close', (code, signal) => {
  closed.resolve({code, signal});
  ready.reject(new Error('Prepared host ended before readiness: ' + code + '/' + signal + ': ' + diagnostic));
});
child.stdout.setEncoding('utf8');
child.stdout.on('data', chunk => {
  buffered += chunk;
  assert.ok(buffered.length < 1024 * 1024);
  for (const match of buffered.matchAll(/http:\/\/127\.0\.0\.1:\d+[^\s"'<>]*/g)) {
    const url = new URL(match[0]);
    if (url.searchParams.has('token')) ready.resolve(url);
  }
});
child.stderr.setEncoding('utf8');
child.stderr.on('data', chunk => { if (diagnostic.length < 8192) diagnostic += chunk.replace(/([?&]token=)[^\s&]+/g, '$1[redacted]'); });
const timeout = setTimeout(() => ready.reject(new Error('Prepared host readiness timed out')), 12000);
try {
  const url = await ready.promise;
  const endpoint = new URL('/dsh-go/v1/views/gxde-plugin-workspace/group?v=1&app=0.10.0&surfaces=panels&locale=en-US', url);
  assert.equal((await fetch(endpoint)).status, 401);
  const login = await fetch(url, {redirect: 'manual'});
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok(cookie);
  const response = await fetch(endpoint, {headers: {cookie}});
  assert.equal(response.status, 200);
  const document = await response.json();
  assert.equal(document.data.label, 'No workspace selected');
  await verifyUnconfiguredRemote(url, cookie);
  buffered = '';
} finally {
  clearTimeout(timeout);
  if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
  assert.deepEqual(await closed.promise, {code: 0, signal: null});
}
await assert.rejects(promisify(execFile)(node, [entry, 'web', '--browser-use', '--port', '0'],
  {cwd: home, env: process.env, timeout: 10000}), error => error.code === 1
  && !error.stdout.includes('dsh web: ') && error.stderr.includes('no managed Chromium'));
console.log('GXDE_PACKAGED_HOST_SMOKE ' + JSON.stringify({defaultHostUsable: true, nativeUnauthenticatedStatus: 401,
  authenticatedView: 'No workspace selected', remoteHostUnconfigured: true, nativePairing: 'SERVER_NOT_CONFIGURED',
  explicitBrowserEnableRefused: true, stopExit: 0}));
