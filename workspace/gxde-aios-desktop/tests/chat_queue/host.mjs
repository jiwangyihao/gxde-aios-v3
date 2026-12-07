// Private installed-Host witness for keyboard editing in the shipping --chat window.
// Every mode accepts observe only. --dialog-focus adds passive creation/event
// counts and one final readback at EOF, immediately before stock Host shutdown.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const send = process.stdout.write.bind(process.stdout);
const quiet = (_data, enc, cb) => { (typeof enc === 'function' ? enc : cb)?.(); return true; };
process.stdout.write = quiet;
process.stderr.write = quiet;
const reply = obj => send(JSON.stringify(obj) + '\n');
const digest = text => createHash('sha256').update(text).digest('hex');
let host, stage = 'private-home';
try {
  const runtime = resolve(process.argv[2]);
  const dialogFocus = process.argv[3] === '--dialog-focus';
  const home = process.env.HOME;
  assert.equal(home, '/work/host');
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  const cwd = join(home, 'project');
  await mkdir(cwd, { mode: 0o700 });
  stage = 'start-installed-host';
  const overlay = join(home, 'offline.json');
  await writeFile(overlay, JSON.stringify([
    ...['session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account', 'session-telemetry-otel',
      'desktop-product-telemetry', 'product-analytics'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ]), { flag: 'wx', mode: 0o600 });
  const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href);
  host = await startHost({ patchFiles: [overlay], args: ['--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host;
  stage = 'seed-native-inbox';
  const { createUserMessage } = await import(pathToFileURL(createRequire(join(runtime, 'package.json')).resolve('@deepseek-ai/dsh-llm')).href);
  const { ref } = await ctx.gxdeWorkspace.openDirectory(cwd);
  const { sessionId } = await ctx.gxdeWorkspace.createSession(ref);
  const title = 'Queue keyboard check';
  await ctx.sessionController.rename({ sessionId, title });
  const { agent } = await ctx.sessionController.resolveAgent(sessionId);
  assert.equal(agent.id, sessionId);
  assert.equal(agent.inbox.hasPending, false);
  const { server } = ctx.webServer;
  const writes = [];
  let prompts = 0, inference = 0, tools = 0, observing = false;
  const native = { createdSessions: 0, inboxSplices: 0, userMessages: 0, turnStarts: 0 };
  if (dialogFocus) {
    ctx.on('session/created', () => { if (observing) native.createdSessions++; }, { global: true });
    ctx.on('session/event', (_session, event) => {
      if (!observing) return;
      if (event.type === 'user/message') native.userMessages++;
      if (event.type === 'turn/start') native.turnStarts++;
      if (event.type === 'agent/inbox/spliced') native.inboxSplices++;
    }, { global: true });
  }
  ctx.on('llm/stream', (_request, next) => { inference++; return next(); }, { global: true });
  ctx.on('tools/execute', (_request, next) => { tools++; return next(); }, { global: true });
  // Count HTTP arrivals without consuming bodies; the native inbox event supplies
  // the actual mutation, and the independent sequenced projection supplies readback.
  server.prependListener('request', (req, res) => {
    if (!observing || req.method !== 'POST') return;
    const path = req.url.split('?', 1)[0];
    if (path === '/api/session/prompt') prompts++;
    if (path !== '/api/session/updateQueue') return;
    const wire = { status: null, consumed: false };
    writes.push(wire);
    let chunks = [], bytes = 0;
    const emit = req.emit;
    req.emit = function(event, ...args) {
      if (event === 'data') {
        bytes += args[0].length;
        if (bytes <= 65536) chunks.push(args[0]); else chunks = [];
      } else if (event === 'end') {
        req.emit = emit;
        if (bytes <= 65536) {
          const frame = JSON.parse(Buffer.concat(chunks).toString());
          const request = frame.payload?.args?.request;
          if (frame.type === 'client-request' && frame.method === 'session/updateQueue' && request) {
            const content = request.action?.content;
            Object.assign(wire, { consumed: true, sessionId: request.sessionId, itemId: request.itemId,
              kind: request.action?.kind, textSha256: Array.isArray(content) && content.length === 1 && content[0].type === 'text'
                ? digest(content[0].text) : null });
          }
        }
        chunks = [];
      }
      return emit.call(this, event, ...args);
    };
    res.once('finish', () => { wire.status = res.statusCode; });
  });
  for (const text of ['First queued message - unchanged', 'Second queued message - edit here']) {
    agent.inbox.append('next-turn', createUserMessage({ source: { kind: 'user', rpcId: randomUUID() }, content: [{ type: 'text', text }] }));
  }
  await ctx.sessions.flush(agent.session);
  async function readback() {
    const cut = await ctx.sessionController.projections({ sessionId }, AbortSignal.timeout(5000));
    assert.equal(cut.kind, 'sequenced');
    const pending = cut.values.inbox;
    assert.deepEqual(pending['next-step'], []);
    assert.deepEqual(pending['next-turn'], agent.inbox.nextTurn);
    return { items: pending['next-turn'].map(m => ({ id: m.id, text: m.content[0].text, messageSha256: digest(JSON.stringify(m)) })),
      writes, prompts, inference, tools,
      ...(dialogFocus ? { native, listenerOpen: server.listening } : {}) };
  }
  const initial = await readback();
  assert.equal(initial.items.length, 2);
  assert.notEqual(initial.items[0].id, initial.items[1].id);
  observing = true;
  stage = 'observe';
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  assert.equal(new URL(launchUrl).hostname, '127.0.0.1');
  reply({ ready: true, launchUrl, sessionId, title, ...initial }); // private stdout pipe only
  for await (const op of createInterface({ input: process.stdin, terminal: false })) {
    assert.equal(op, 'observe');
    reply(await readback());
  }
  if (dialogFocus) reply({ finalBeforeShutdown: true, ...await readback() });
} catch {
  reply({ ok: false, stage });
  process.exitCode = 1;
} finally {
  await host?.shutdown.shutdown(process.exitCode || 0);
}
