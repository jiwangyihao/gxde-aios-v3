// Drive the installed billing panel via its advertised authenticated HTTP and WS routes.
import assert from 'node:assert/strict';
import { randomInt, randomUUID } from 'node:crypto';
import { EventEmitter, once } from 'node:events';
import { mkdtemp, mkdir, readlink, statfs, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const runtime = '/runtime', pkg = 'gxde-plugin-balance', id = 'balance';
// Classify actual receiver URLs; protocol paths are public, never credentials.
export function relayEndpoint(path) {
  switch (path) {
    case '/api/status': return 'metadata';
    case '/api/usage/token/': return 'token';
    case '/v1/dashboard/billing/usage': return 'dashboard';
    default: return undefined;
  }
}
const requireInstalled = createRequire(runtime + '/package.json');
const timeout = () => AbortSignal.timeout(6000);
const check = (value, message) => { if (!value) throw new Error(message); };

async function isolated() {
  check(process.env.HOME === '/work/home' && process.env.DSH_HOME === '/work/host/dsh', 'private host required');
  for (const ns of ['pid', 'net', 'mnt']) {
    const parent = process.env['GXDE_DISTRIBUTION_OUTER_' + ns.toUpperCase()];
    check(parent && parent !== await readlink('/proc/self/ns/' + ns), 'isolated namespace required');
  }
  check(Object.keys(networkInterfaces()).every(name => name === 'lo'), 'only loopback permitted');
  check((await statfs('/work')).type === 0x01021994, 'profile must be on private tmpfs');
}

async function nativeClient(origin, cookie, sessionId) {
  const WebSocket = requireInstalled('ws');
  const socket = new WebSocket(origin.replace(/^http:/, 'ws:') + '/dsh-go/v1/stream', { headers: { cookie, origin } });
  const messages = new EventEmitter(), completed = new Map();
  const welcome = once(messages, 'welcome', { signal: timeout() });
  socket.on('error', () => {}); // open/settle waits fail without serializing the transport's exception or URL.
  socket.on('message', raw => {
    const frame = JSON.parse(raw.toString());
    if (frame.t === 'welcome') messages.emit('welcome', frame);
    else if (frame.t === 'done' || frame.t === 'void') {
      completed.set(frame.pending, frame); messages.emit(frame.pending);
    }
  });
  await once(socket, 'open', { signal: timeout() });
  socket.send(JSON.stringify({ t: 'hello', v: [1] }));
  const [{ conn }] = await welcome;
  check(typeof conn === 'string' && conn, 'stream was not admitted');
  return {
    async invoke() {
      const response = await fetch(origin + '/dsh-go/v1/invoke', { method: 'POST', redirect: 'error', signal: timeout(),
        headers: { cookie, 'content-type': 'application/json' }, body: JSON.stringify({ v: 1, pkg, id, surface: 'panel', action: 'query',
          scope: { sessionId }, stream: conn, userGesture: true }) });
      check(response.ok, 'invoke HTTP ' + response.status);
      const result = await response.json();
      check(result.pending?.label === '查询余额' && typeof result.pending.id === 'string', 'no deferred query');
      return result.pending.id;
    },
    async settled(pending) {
      if (!completed.has(pending)) await once(messages, pending, { signal: timeout() });
      const frame = completed.get(pending); completed.delete(pending); return frame;
    },
    cancel(pending) { socket.send(JSON.stringify({ t: 'cancel', pending })); },
    async fence() {
      // Frames sent by the server before this pong have now been dispatched on this client.
      const pong = once(socket, 'pong', { signal: timeout() });
      socket.ping(); await pong;
    },
    async close() {
      if (socket.readyState === WebSocket.CLOSED) return;
      const closed = once(socket, 'close', { signal: timeout() }); socket.close(); await closed;
    },
  };
}

export async function startRelay(mode, respond) {
  await isolated();
  check(mode === 'token' || mode === 'dashboard', 'unapproved relay mode');
  const keys = { A: randomUUID(), B: randomUUID() }, requests = [], clients = [];
  check(keys.A !== keys.B, 'independent sample credentials required');
  const counters = { unexpected: 0, inference: 0, prompts: 0 };
  const receiver = createServer(async (req, res) => {
    const path = req.url, endpoint = relayEndpoint(path), auth = req.headers.authorization;
    const account = auth === 'Bearer ' + keys.A ? 'A' : auth === 'Bearer ' + keys.B ? 'B' : null;
    if (req.method !== 'GET' || req.socket.remoteAddress !== '127.0.0.1' || req.headers.cookie ||
        req.headers['transfer-encoding'] || Number(req.headers['content-length'] ?? 0) !== 0 ||
        !(endpoint === mode && account || mode === 'token' && endpoint === 'metadata' && auth === undefined)) {
      counters.unexpected++; res.writeHead(400).end(); return;
    }
    const row = { path, account }; requests.push(row);
    try {
      const result = await respond({ path, account });
      row.status = result.status ?? 200;
      // Exercise an authenticated provider error that reflects its caller's synthetic credential.
      const body = account && row.status >= 400 ? { ...result.body, message: keys[account] } : result.body;
      if (!res.destroyed) res.writeHead(row.status, { 'content-type': 'application/json', 'cache-control': 'no-store', ...result.headers }).end(JSON.stringify(body));
    } catch { counters.unexpected++; if (!res.destroyed) res.writeHead(500).end(); }
  });
  receiver.listen(0, '127.0.0.1'); await once(receiver, 'listening');
  const relayOrigin = 'http://127.0.0.1:' + receiver.address().port;
  const refName = 'RELAY_BILLING_' + randomInt(2 ** 40);
  const dir = await mkdtemp('/work/relay-'), project = join(dir, 'project'), patch = join(dir, 'overlay.json');
  await mkdir(project, { mode: 0o700 });
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
    'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app', 'hmr',
    'ds-harness-remote', 'gxde-plugin-remote-companion'];
  await writeFile(patch, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: pkg, config: { gateway: { origin: relayOrigin, credentialRef: refName, ...(mode === 'dashboard' ? { source: mode } : {}) } } },
  ]), { flag: 'wx', mode: 0o600 });
  const { startHost } = await import(pathToFileURL(runtime + '/scripts/start-host.mjs'));
  const { credentialRef } = await import(pathToFileURL(requireInstalled.resolve('@deepseek-ai/dsh-credentials')));
  let host, stopped = false;
  async function stop() {
    if (stopped) return; stopped = true;
    try { await Promise.all(clients.map(c => c.close())); }
    finally {
      const closing = once(receiver, 'close'); receiver.close(); receiver.closeAllConnections(); await closing;
      if (host) await host.shutdown.shutdown(0);
    }
    assert.deepEqual(counters, { unexpected: 0, inference: 0, prompts: 0 });
  }
  try {
    host = await startHost({ patchFiles: [patch], args: ['--port', '0'] });
    const get = name => { const service = host.ctx.get(name); check(service, 'missing host service: ' + name); return service; };
    check(get('profileContext').name === 'web' && !host.ctx.get('dshRemote'), 'unexpected host profile');
    host.ctx.on('llm/stream', () => { ++counters.inference; throw new Error('no inference allowed'); }, { global: true, prepend: true });
    host.ctx.on('session/event', (_session, event) => { if (event.type === 'user/message') ++counters.prompts; }, { global: true });
    const origin = new URL(get('webApp').getAdvertisedUrl()).origin;
    check(new URL(origin).hostname === '127.0.0.1', 'non-local host');
    const launchUrl = get('connection').authenticatedUrl(origin + '/');
    async function login() {
      const res = await fetch(launchUrl, { redirect: 'manual', signal: timeout() });
      const cookie = res.headers.getSetCookie().map(line => line.split(';')[0]).find(pair => pair.startsWith('dsh-auth-'));
      await res.body?.cancel(); check([302, 303].includes(res.status) && cookie, 'native login failed'); return cookie;
    }
    const admin = await login();
    const { workspace } = await get('workspaceController').create({ path: project });
    const { sessionId } = await get('sessionController').create({ workspaceId: workspace.workspaceId });
    await get('sessionController').rename({ sessionId, title: 'Balance witness' });
    const ref = credentialRef(refName), credentials = get('credentials');
    check(!await credentials.resolve(ref) && !await credentials.resolve(credentialRef('DEEPSEEK_API_KEY')), 'expected empty private credentials');
    return { origin: relayOrigin, launchUrl, sessionId, credentialRef: ref, requests, counters, stop,
      async select(account) {
        check(account === null || account === 'A' || account === 'B', 'unexpected account selection');
        const method = account === null ? 'credentials/unset' : 'credentials/set', rpcId = randomUUID();
        const args = account === null ? { ref } : { ref, value: keys[account] };
        const res = await fetch(origin + '/api/' + method, { method: 'POST', redirect: 'error', signal: timeout(),
          headers: { cookie: admin, 'content-type': 'application/json' }, body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }) });
        check(res.ok, 'credential selection HTTP ' + res.status);
        const frame = await res.json(); check(frame.rpcId === rpcId && frame.result?.ok === true, 'native credential selection refused');
        const resolved = await credentials.resolve(ref);
        check(account === null ? resolved === undefined : resolved?.source === 'file' && resolved.value === keys[account], 'credential selection mismatch');
      },
      async view() {
        const res = await fetch(origin + '/dsh-go/v1/views/' + pkg + '/' + id + '?sessionId=' + encodeURIComponent(sessionId),
          { headers: { cookie: admin }, redirect: 'error', signal: timeout() });
        check(res.ok, 'panel view HTTP ' + res.status); const doc = await res.json();
        check(doc.pkg === pkg && doc.id === id && doc.live === true && doc.view?.children?.some(node => node.items?.some(item => item.action?.id === 'query')), 'missing native billing panel');
        const data = JSON.stringify(doc.data);
        check(!Object.values(keys).some(value => data.includes(value)), 'credential in panel data');
        return doc;
      },
      async client() { const client = await nativeClient(origin, await login(), sessionId); clients.push(client); return client; },
    };
  } catch (error) { await stop(); throw error; }
}
