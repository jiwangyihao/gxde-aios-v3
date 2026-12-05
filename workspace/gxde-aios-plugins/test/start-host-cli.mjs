import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { contextHome } from './context-host.mjs';
import { verifyUnconfiguredRemote } from './remote-control.mjs';

const { home } = await contextHome();
process.env.M9_TEST_HOME = home;
process.env.XDG_STATE_HOME = join(home, 'state');
await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
const overlay = join(home, 'cli.patch.json');
await writeFile(overlay, JSON.stringify([
  { id: 'web-runtime', config: { openBrowser: false, printUrl: true, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
]), { mode: 0o600 });
const ready = Promise.withResolvers(), finished = Promise.withResolvers();
const child = spawn(process.execPath, [fileURLToPath(new URL('../scripts/start-host.mjs', import.meta.url)),
  'web', '--patch', overlay, '--no-open', '--host', '127.0.0.1', '--port', '0'],
  { cwd: home, env: process.env, stdio: ['ignore', 'pipe', 'pipe'] });
let output = '', errors = '';
child.on('error', error => ready.reject(error));
child.on('close', (code, signal) => {
  finished.resolve({ code, signal });
  ready.reject(new Error('Distribution CLI ended before readiness: ' + code + '/' + signal + '\n'
    + errors.replace(/([?&]token=)[^\s&]+/gi, '$1[redacted]')));
});
child.stderr.setEncoding('utf8');
child.stderr.on('data', chunk => { if (errors.length < 16384) errors += chunk; });
child.stdout.setEncoding('utf8');
child.stdout.on('data', chunk => {
  output += chunk;
  if (output.length > 1024 * 1024) return ready.reject(new Error('Excessive startup output'));
  for (const match of output.matchAll(/http:\/\/127\.0\.0\.1:\d+[^\s"'<>]*/g)) {
    const url = new URL(match[0]);
    if (url.searchParams.has('token')) ready.resolve(url);
  }
});
const deadline = setTimeout(() => ready.reject(new Error('Distribution CLI readiness timed out')), 10000);
try {
  const url = await ready.promise;
  const caps = 'v=1&app=0.10.0&surfaces=panels&locale=en-US';
  const endpoint = new URL('/dsh-go/v1/views/gxde-plugin-workspace/group?' + caps, url);
  assert.equal((await fetch(endpoint)).status, 401);
  const login = await fetch(url, { redirect: 'manual' });
  const cookie = login.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  assert.ok(cookie);
  const view = await fetch(endpoint, { headers: { cookie } });
  assert.equal(view.status, 200);
  const document = await view.json();
  assert.equal(document.data.label, 'No workspace selected');
  assert.equal(document.view.type, 'text');
  await verifyUnconfiguredRemote(url, cookie);
  output = '';
} finally {
  clearTimeout(deadline);
  if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM');
  const status = await finished.promise;
  assert.deepEqual(status, { code: 0, signal: null });
}
console.log('GXDE_DISTRIBUTION_CLI_VERIFIED');
