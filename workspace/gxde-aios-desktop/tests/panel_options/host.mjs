// Isolated stock DSH Host. All invokes come from the installed desktop, never from this observer.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';

const write = process.stdout.write.bind(process.stdout);
process.stdout.write = process.stderr.write = (_chunk, enc, cb) => { (typeof enc === 'function' ? enc : cb)?.(); return true; };
const reply = value => write(JSON.stringify(value) + '\n'); // private anonymous pipe; launch URL is never logged
const runId = randomUUID().replaceAll('-', '');
const directory = fileURLToPath(new URL('./plugin/', import.meta.url));
const home = '/work/host', pkg = 'gxde-test-panel-options', sessionTitle = 'Option witness session';
const load = createRequire('/runtime/package.json').resolve;
let host, stage = 'private-profile';
try {
  assert.equal(process.env.HOME, home);
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  const { loadOverlayPatches } = await import(pathToFileURL(load('@deepseek-ai/dsh-app-boot')));
  const manifest = JSON.parse(await readFile(join(directory, 'package.json'), 'utf8'));
  assert.equal(manifest.name, pkg);
  const extension = loadOverlayPatches('dsh', join(directory, manifest.dsh.bundle.patch));
  assert.equal(extension[0].insert[0].name, pkg);
  extension[0].insert[0].name = join(directory, manifest.main);
  const overlay = join(home, 'profile.json');
  await writeFile(overlay, JSON.stringify([
    ...['session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account', 'session-telemetry-otel',
      'desktop-product-telemetry', 'product-analytics'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }, ...extension,
  ]), { flag: 'wx', mode: 0o600 });
  stage = 'installed-host';
  const { startHost } = await import('/runtime/scripts/start-host.mjs');
  host = await startHost({ patchFiles: [overlay], args: ['--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host;
  const project = join(home, 'project'); await mkdir(project, { mode: 0o700 });
  const { workspace } = await ctx.workspaceController.create({ path: project });
  const { sessionId } = await ctx.sessionController.create({ workspaceId: workspace.workspaceId });
  await ctx.sessionController.rename({ sessionId, title: sessionTitle });
  stage = 'installed-todo';
  const todo = ctx.get('gxdeTodo'), witness = ctx.get('optionsWitness');
  assert.ok(todo && witness);
  assert.deepEqual((await todo.readUsers()).items, []);
  const ids = {};
  for (const key of ['status', 'alpha', 'beta']) ids[key] = (await todo.addUser(todo.owner, key)).id;
  await todo.updateUser({ ...todo.owner, id: ids.alpha }, { done: true }, 1);
  witness.bind(sessionId, ids);
  const posts = [], views = [];
  let unexpected = 0;
  ctx.on('llm/stream', () => { unexpected++; throw new Error('No inference in option test'); }, { global: true });
  ctx.webServer.server.prependListener('request', (req, res) => {
    const path = new URL(req.url, 'http://127.0.0.1').pathname;
    if (path === `/dsh-go/v1/views/${pkg}/choose` && req.method === 'GET')
      res.once('finish', () => views.push(res.statusCode));
    if (path !== '/dsh-go/v1/invoke' || req.method !== 'POST') return;
    const record = { ownerRequest: Boolean(req.headers.cookie || req.headers.authorization) }; posts.push(record);
    // Observe bytes when the real route consumes them; do not start flowing, alter, or replay them.
    const emit = req.emit; let size = 0, chunks = [];
    req.emit = function(event, ...args) {
      if (event === 'data') { size += args[0].length; if (size <= 8192) chunks.push(args[0]); }
      if (event === 'end') {
        req.emit = emit;
        try {
          const b = JSON.parse(Buffer.concat(chunks));
          assert.ok(size <= 8192 && b.v === 1 && b.pkg === pkg && b.id === 'choose' && b.surface === 'panel' && b.userGesture === true);
          assert.deepEqual(b.scope, { sessionId });
          if (b.action === 'status') assert.ok(['open', 'done'].includes(b.value.value));
          else assert.ok(b.action === 'tasks' && Array.isArray(b.value.values) && b.value.values.every(x => x === 'alpha' || x === 'beta'));
          Object.assign(record, { action: b.action, value: b.value, selectedSession: true });
        } catch { unexpected++; }
        chunks = [];
      }
      return emit.call(this, event, ...args);
    };
    res.once('finish', () => { record.http = res.statusCode; });
  });
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  assert.equal(new URL(launchUrl).hostname, '127.0.0.1');
  reply({ ready: true, launchUrl, runId, sessionTitle });
  let invalidated = false;
  stage = 'observe';
  for await (const cmd of createInterface({ input: process.stdin, terminal: false })) {
    if (cmd === 'invalidate') {
      assert.equal(invalidated, false); invalidated = true;
      const ref = { ...todo.owner, id: ids.status }, row = todo.getUser(ref);
      await todo.updateUser(ref, { text: 'status updated independently' }, row.revision);
    } else assert.equal(cmd, 'observe');
    const { items } = await todo.readUsers(); assert.equal(items.length, 3);
    const rows = Object.fromEntries(Object.entries(ids).map(([key, id]) => {
      const row = items.find(row => row.id === id); return [key, [row.done, row.revision]];
    }));
    reply({ posts, views, handled: witness.handled, rows, unexpected });
  }
} catch { reply({ failed: stage }); process.exitCode = 1; }
finally {
  if (host) {
    await host.shutdown.shutdown(process.exitCode || 0);
    if (!process.exitCode) reply({ shutdownComplete: runId });
  }
}
