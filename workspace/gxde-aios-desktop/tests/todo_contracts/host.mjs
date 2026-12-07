// Disposable installed-host witness. Only the two original business routes are observed;
// no control command accepts a mutation, credential, replacement handler or response.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { readFile, realpath } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { brotliDecompressSync, gunzipSync, inflateSync } from 'node:zlib';

const emit = process.stdout.write.bind(process.stdout);
const send = value => emit(JSON.stringify(value) + '\n');
// Boot diagnostics can contain the owner's ephemeral launch link.
for (const stream of [process.stdout, process.stderr]) stream.write = (_chunk, enc, cb) => {
  if (typeof enc === 'function') enc(); else cb?.();
  return true;
};
const routes = {todo:'/api/gxde-todo/v1/users', portal:'/api/gxde-portal/v1/staging'};
const root = '/mnt/runtime', profile = process.argv[2] === '--second-owner' ? '/mnt/profile/owner-b' : '/mnt/profile/owner';
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const completed = [], bytesOf = (chunk, encoding) => typeof chunk === 'string'
  ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : undefined) : Buffer.from(chunk);
const channelStart = channel('http.server.request.start');
// Only the read-state fixture marks its forwarded desktop GETs; exclude observer snapshots.
const desktopReads = [];
let host, cookie, origin, invalid = false, seq = 0, phase = 'isolation';
function onRequest({request, response}) {
  if (request.method === 'GET' && request.url === routes.todo && request.headers['x-gxde-readstate'] === 'desktop') {
    const read = {sequence:desktopReads.length + 1, status:null};
    desktopReads.push(read);
    response.once('finish', () => { read.status = response.statusCode; });
  }
  if (request.method !== 'POST') return;
  const service = Object.keys(routes).find(key => routes[key] === request.url);
  if (!service) return;
  const sequence = ++seq, incoming = [], outgoing = [];
  const read = request.read;
  request.read = function(...args) {
    const bytes = Reflect.apply(read, this, args);
    if (bytes != null) incoming.push(bytesOf(bytes));
    return bytes;
  };
  for (const method of ['write','end']) {
    const original = response[method];
    response[method] = function(...args) {
      if (args[0] != null && typeof args[0] !== 'function') outgoing.push(bytesOf(args[0], args[1]));
      return Reflect.apply(original, this, args);
    };
  }
  response.once('close', () => { if (!response.writableFinished) invalid = true; });
  response.once('finish', () => {
    try {
      const wire = Buffer.concat(outgoing), body = Buffer.concat(incoming);
      const encoding = response.getHeader('content-encoding') ?? 'identity';
      const decode = {identity: x => x, gzip:gunzipSync, br:brotliDecompressSync, deflate:inflateSync}[encoding];
      completed.push({sequence, service, status:response.statusCode, remotePort:request.socket.remotePort,
        request:JSON.parse(body), response:JSON.parse(decode(wire)), requestSha256:sha(body), replySha256:sha(wire)});
    } catch { invalid = true; }
  });
}
async function snapshot(service) {
  const response = await fetch(origin + routes[service], {headers:{Cookie:cookie}, redirect:'error', signal:AbortSignal.timeout(5000)});
  assert.equal(response.status, 200);
  const data = await response.json(); assert.equal(data.ok, true);
  return data.snapshot;
}
async function observe() {
  const [todo, portal] = await Promise.all([snapshot('todo'),snapshot('portal')]);
  assert.equal(invalid, false, 'An observed business request did not yield a complete JSON receipt');
  return {todo, portal, posts:completed.slice().sort((a,b) => a.sequence-b.sequence), pid:process.pid,
    ...(desktopReads.length ? {desktopReads} : {})};
}
async function proveIdle(snapshot) {
  const todo = host.ctx.get('gxdeTodo'), portal = host.ctx.get('gxdePortal');
  assert.deepEqual(await todo.readUsers(),snapshot.todo);
  assert.deepEqual(portal.snapshot({hostId:portal.hostId,workspaceId:null,sessionId:null}),snapshot.portal);
  assert.equal(completed.length, seq);
}
try {
  assert.equal(process.env.HOME, profile + '/home'); assert.equal(process.env.M9_TEST_HOME, process.env.HOME);
  assert.equal(process.env.DSH_HOME, profile + '/dsh');
  assert.ok(!process.env.GXDE_DSH_LAUNCH_URL && Object.keys(networkInterfaces()).every(x => x === 'lo'));
  const manifest = JSON.parse(await readFile(join(root,'gxde-host-runtime.json')));
  assert.equal(await realpath(process.execPath), await realpath(join(root,manifest.node)));
  const entry = join(root,manifest.entry), resolve = createRequire(join(root,'package.json')).resolve;
  const inputs = {};
  for (const [id, path] of Object.entries({entry, todo:resolve('gxde-plugin-todo'),portal:resolve('gxde-plugin-portal')})) {
    inputs[id] = {path:await realpath(path), sha256:sha(await readFile(path))};
    assert.ok(inputs[id].path.startsWith(root+'/'));
  }
  phase = 'distribution-start';
  channelStart.subscribe(onRequest);
  const {startHost} = await import(pathToFileURL(entry));
  host = await startHost({args:['--port','0']});
  phase = 'native-login';
  const url = new URL(host.ctx.get('connection').authenticatedUrl(host.ctx.get('webApp').getAdvertisedUrl()));
  assert.equal(url.hostname,'127.0.0.1'); assert.equal(url.protocol,'http:'); assert.ok(url.port);
  origin = url.origin;
  const login = await fetch(url,{redirect:'manual', signal:AbortSignal.timeout(5000)});
  assert.ok([302,303].includes(login.status));
  cookie = login.headers.getSetCookie().map(x => x.split(';')[0]).find(x => x.startsWith('dsh-auth-'));
  assert.ok(cookie); await login.body?.cancel();
  phase = 'authority-read';
  const initial = await observe(); await proveIdle(initial);
  // This first frame is private; the controller removes launchUrl before logging anything.
  send({ready:true, launchUrl:url.href, origin, inputs, versions:manifest.versions, ...initial});
  const input = createInterface({input:process.stdin, crlfDelay:Infinity});
  let quit = false;
  for await (const line of input) {
    assert.ok(line === 'observe' || line === 'quit');
    const view = await observe();
    if (line === 'observe') send(view);
    else {
      phase = 'shutdown'; await proveIdle(view); await host.shutdown.shutdown(0); host = null;
      send({bye:true,...view}); quit = true; break;
    }
  }
  input.close(); assert.ok(quit);
} catch (error) {
  // Never put native exception messages or the authenticated address in the evidence.
  send({failed:phase, kind:error.name, code:typeof error.code === 'string' ? error.code : undefined});
  process.exitCode = 1;
} finally {
  channelStart.unsubscribe(onRequest);
  if (host) await host.shutdown.shutdown(1);
}
