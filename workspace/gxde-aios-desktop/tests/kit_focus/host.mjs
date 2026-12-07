// Observes the shipping balance panel in a disposable, loopback-only Host.
// Only the credential-change command changes state; the driver cannot invoke an action.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const output = process.stdout.write.bind(process.stdout);
const quiet = (_chunk, enc, cb) => { (typeof enc === 'function' ? enc : cb)?.(); return true; };
process.stdout.write = process.stderr.write = quiet;
const reply = value => output(JSON.stringify(value) + '\n'); // unnamed private pipe
const pkg = 'gxde-plugin-balance';
const refName = 'GXDE_PANEL_FOCUS_ACCOUNT';
const receipt = { data: 0, patch: 0, configuredFrames: 0, views: 0, posts: 0, current: 0,
  ok: 0, source: 0, unexpected: 0, inference: 0 };
let host, receiver, restore, stage = 'private-home';
try {
  assert.equal(process.env.HOME, '/work/host');
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  const runtime = '/runtime';
  const load = createRequire(join(runtime, 'package.json')).resolve;
  const { credentialRef } = await import(pathToFileURL(load('@deepseek-ai/dsh-credentials')));
  const { WsConnection } = await import(new URL('./native/ws.js', pathToFileURL(load('dsh-go-bridge'))));
  // Tap the installed encoder at its real send boundary. Never supply, rewrite or replay frames.
  const send = WsConnection.prototype.send;
  WsConnection.prototype.send = function(text) {
    const sent = send.call(this, text);
    if (sent) {
      const frame = JSON.parse(text);
      const value = (frame.t === 'data' ? frame.data : frame.t === 'patch' ? frame.merge : null)?.gateway?.value;
      if (typeof value === 'string') {
        receipt[frame.t]++;
        if (value === '未查询，请显式查询') receipt.configuredFrames++;
      }
    }
    return sent;
  };
  restore = () => { WsConnection.prototype.send = send; };
  receiver = createServer((req, res) => {
    if (req.method === 'GET' && req.url === '/api/status' && !req.headers.authorization) receipt.source++;
    else receipt.unexpected++;
    res.writeHead(403).end();
  });
  await new Promise((resolve, reject) => receiver.once('error', reject).listen(0, '127.0.0.1', resolve));
  const overlay = join(process.env.HOME, 'local.json');
  await writeFile(overlay, JSON.stringify([
    ...['llm-pi-ai', 'session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'session-telemetry-otel',
      'desktop-product-telemetry', 'product-analytics'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: pkg, config: { gateway: { origin: `http://127.0.0.1:${receiver.address().port}`, credentialRef: refName } } },
  ]), { flag: 'wx', mode: 0o600 });
  stage = 'installed-host';
  const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')));
  host = await startHost({ patchFiles: [overlay], args: ['--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host, ref = credentialRef(refName);
  assert.equal(await ctx.credentials.resolve(ref), undefined);
  assert.equal(await ctx.credentials.resolve(credentialRef('DEEPSEEK_API_KEY')), undefined);
  const path = join(process.env.HOME, 'project'); await mkdir(path, { mode: 0o700 });
  const { workspace } = await ctx.workspaceController.create({ path });
  const { sessionId } = await ctx.sessionController.create({ workspaceId: workspace.workspaceId });
  await ctx.sessionController.rename({ sessionId, title: 'Balance witness' });
  ctx.on('llm/stream', () => { receipt.inference++; throw new Error('No inference in a panel test'); }, { global: true });
  ctx.webServer.server.prependListener('request', (req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname === `/dsh-go/v1/views/${pkg}/balance`) receipt.views++;
    if (url.pathname !== '/dsh-go/v1/invoke' || req.method !== 'POST') return;
    receipt.posts++;
    // Do not start flowing or read the request ahead of the authenticated route.
    const emit = req.emit; let size = 0, chunks = [];
    req.emit = function(event, ...args) {
      if (event === 'data') { size += args[0].length; if (size <= 8192) chunks.push(args[0]); }
      if (event === 'end') {
        req.emit = emit;
        try {
          const b = size <= 8192 && JSON.parse(Buffer.concat(chunks));
          if (b.v === 1 && b.pkg === pkg && b.surface === 'panel' && b.id === 'balance' && b.action === 'query'
              && b.scope?.sessionId === sessionId && b.userGesture === true && (req.headers.cookie || req.headers.authorization)) receipt.current++;
        } catch { receipt.unexpected++; } finally { chunks = []; }
      }
      return emit.call(this, event, ...args);
    };
    res.once('finish', () => { if (res.statusCode === 200) receipt.ok++; });
  });
  stage = 'observe';
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  assert.equal(new URL(launchUrl).hostname, '127.0.0.1');
  reply({ ready: true, launchUrl });
  let changed = false;
  for await (const cmd of createInterface({ input: process.stdin, terminal: false })) {
    if (cmd === 'configure' && !changed) { changed = true; await ctx.credentials.set(ref, randomUUID()); }
    else assert.equal(cmd, 'observe');
    reply(receipt);
  }
} catch { reply({ failed: stage }); process.exitCode = 1; }
finally {
  try { await host?.shutdown.shutdown(process.exitCode || 0); }
  finally { restore?.(); if (receiver?.listening) await new Promise(resolve => receiver.close(resolve)); }
}
