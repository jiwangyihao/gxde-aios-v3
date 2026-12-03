// The stock DSH web profile handles both clients. Observe its finished reads without
// replacing handlers, advertising a fixture version or exporting authentication data.
import assert from 'node:assert/strict';
import { channel } from 'node:diagnostics_channel';
import { once } from 'node:events';
import { appendFileSync, closeSync, readFileSync, writeFileSync, writeSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [cli, manifestFile, mode, readyFd] = process.argv.slice(2);
const home = process.cwd();
assert.equal(process.env.HOME, home);
assert.equal(process.env.DSH_HOME, join(home, 'dsh'));
assert.ok(mode === 'loaded' || mode === 'absent');
const manifest = JSON.parse(readFileSync(manifestFile));
assert.equal(manifest.name, 'dsh-go-bridge');
const installed = createRequire(cli);
const fromInstall = name => import(pathToFileURL(installed.resolve(name)).href);
const { loadLayeredEnv } = await fromInstall('@deepseek-ai/dsh-app-boot');
const { runProfile } = await fromInstall('@deepseek-ai/dsh/profile-boot');
const patchFiles = [];
if (mode === 'loaded') {
  const patch = join(home, 'about.patch.json');
  writeFileSync(patch, JSON.stringify([{insert: [{id: manifest.name, name: resolve(dirname(manifestFile), manifest.main)}]}]), {flag: 'wx'});
  patchFiles.push(patch);
}
const route = '/dsh-go/v1/contributions';
const completed = channel('http.server.response.finish');
const observe = ({request, response}) => {
  const url = new URL(request.url, 'http://localhost');
  if (request.method !== 'GET' || url.pathname !== route) return;
  const receipt = {client: request.headers['x-about-witness'] === 'probe' ? 'probe' : 'desktop',
    authenticatedCookie: /(?:^|;\s*)dsh-auth-[^=]+=/.test(request.headers.cookie || ''),
    app: url.searchParams.get('app'), locale: url.searchParams.get('locale'),
    protocol: url.searchParams.get('v'), status: response.statusCode};
  appendFileSync(join(home, 'reads.jsonl'), JSON.stringify(receipt) + '\n');
};
completed.subscribe(observe);
const {ctx, shutdown} = await runProfile({profile: 'web', environment: loadLayeredEnv('dsh'),
  args: ['--no-open', '--host', '127.0.0.1', '--port', '0'], patchFiles});
try {
  const origin = ctx.get('webApp').getAdvertisedUrl();
  const launch = () => ctx.get('connection').authenticatedUrl(origin);
  const loopback = new URL(origin);
  assert.equal(loopback.hostname, '127.0.0.1');
  const active = Boolean(ctx.get('dshGo'));
  assert.equal(active, mode === 'loaded');
  const login = await fetch(launch(), {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  assert.ok([302, 303].includes(login.status));
  const cookie = login.headers.getSetCookie().map(c => c.split(';')[0]).find(c => c.startsWith('dsh-auth-'));
  assert.ok(cookie);
  const url = new URL(route, origin);
  url.search = new URLSearchParams({v: '1', app: 'about-probe', locale: 'en-GB', surfaces: 'panels', components: 'text'});
  const response = await fetch(url, {headers: {cookie, 'x-about-witness': 'probe'}, redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const mime = (response.headers.get('content-type') || '').split(';')[0];
  const payload = mime === 'application/json' ? await response.json() : null;
  if (active) {
    assert.equal(response.status, 200); assert.equal(payload?.v, 1);
    assert.equal(payload.bridge, manifest.version); assert.ok(Array.isArray(payload.plugins));
  } else {
    assert.ok(response.status === 404 || (response.status === 200 && mime === 'text/html'));
    assert.equal(payload?.bridge, undefined);
  }
  const wire = {path: route, status: response.status, contentType: mime, protocol: payload?.v ?? null,
    bridge: payload?.bridge ?? null, bridgeServicePresent: active};
  // The login URL crosses only a private pipe to the desktop launcher. Never archive it.
  writeSync(Number(readyFd), JSON.stringify({launch: launch(), wire}) + '\n'); closeSync(Number(readyFd));
  process.stdin.resume(); await once(process.stdin, 'end');
} finally {
  completed.unsubscribe(observe);
  await shutdown.shutdown(0);
}
