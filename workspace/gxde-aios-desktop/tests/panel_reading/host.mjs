// Stock installed Host + unchanged ecosystem Usage + an explicitly selected test-only catalog.
// No HTTP client, callback invocation, model call, or fabricated native wire frame.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { EventEmitter } from 'node:events';
import { mkdir, readFile, readdir, realpath, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { networkInterfaces } from 'node:os';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { gunzipSync } from 'node:zlib';

const output = process.stdout.write.bind(process.stdout);
const quiet = (_chunk, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
process.stdout.write = process.stderr.write = quiet;
const reply = value => output(JSON.stringify(value) + '\n'); // unnamed private pipe only
const runId = randomBytes(16).toString('hex');
const HOME = '/work/host', READING = 'gxde-test-panel-reading', USAGE = 'dsh-go-example-usage';
const SESSION_TITLE = 'Panel reading';
const labels = Array.from({ length: 8 }, (_, i) => 'reading-usage-' + String(i + 1).padStart(2, '0'));
const counts = { readingPosts: 0, usagePosts: 0, usageUpdates: 0 };
const changed = new EventEmitter(), connections = new Map(), views = new Map(), receivedItems = [];
let host, input, catalog, scope, restoreSend, requestObserver, update;
let stage = 'private-home', fault, pending = 0, usageChanged = false, usageEvents = 0;

function fail(where) {
  fault ??= where;
  input?.close();
  changed.emit('change');
}
function healthy() {
  if (fault) { stage = fault; throw new Error('Private witness failed'); }
}
function witness(where, operation) {
  try { operation(); } catch { fail(where); }
}
function until(predicate, where) {
  healthy();
  if (predicate()) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const finish = error => {
      clearTimeout(timer);
      changed.off('change', check);
      error ? reject(error) : resolve();
    };
    const check = () => {
      try { healthy(); if (predicate()) finish(); } catch (error) { finish(error); }
    };
    const timer = setTimeout(() => {
      stage = where;
      finish(new Error('Private witness deadline'));
    }, 4000);
    changed.on('change', check);
    check();
  });
}
function validateData(pkg, data) {
  if (pkg === READING) assert.deepEqual(data, catalog.snapshot());
  else {
    assert.deepEqual(data.models.map(row => row.title), labels);
    assert.deepEqual(data.models.map(row => row.trailing),
      ['800', '700', '600', '500', '400', '300', '200', usageChanged ? '175' : '100']);
    assert.equal(data.today.total, usageChanged ? '3.7k' : '3.6k');
    assert.equal(data.session.total, usageChanged ? '75' : '0');
    // The unmodified example deliberately supplies neither row IDs nor row actions.
    assert.ok(data.models.every(row => !Object.hasOwn(row, 'id') && !Object.hasOwn(row, 'action')));
  }
}
async function activeSubscription(pkg) {
  let selected;
  await until(() => {
    selected = undefined;
    for (const connection of connections.values()) {
      for (const sub of connection.subs.values()) {
        if (sub.pkg !== pkg) continue;
        assert.equal(selected, undefined);
        selected = sub;
      }
    }
    return selected?.ready === true && views.has(pkg);
  }, 'native-subscription');
  return selected;
}
function tapResponse(response) {
  let size = 0, chunks = [];
  const take = (chunk, encoding) => {
    if (chunk == null || typeof chunk === 'function') return;
    const bytes = typeof chunk === 'string' ? Buffer.from(chunk, typeof encoding === 'string' ? encoding : 'utf8') : chunk;
    size += bytes.length;
    if (size <= 65536) chunks.push(bytes);
    else chunks = [];
  };
  const write = response.write, end = response.end;
  response.write = function(chunk, encoding, callback) {
    take(chunk, encoding); return write.call(this, chunk, encoding, callback);
  };
  response.end = function(chunk, encoding, callback) {
    take(chunk, encoding); return end.call(this, chunk, encoding, callback);
  };
  return () => {
    assert.ok(size > 0 && size <= 65536);
    let bytes = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size);
    const encoding = response.getHeader('content-encoding');
    if (encoding === 'gzip') bytes = gunzipSync(bytes, { maxOutputLength: 65536 });
    else assert.ok(encoding === undefined || encoding === 'identity');
    return JSON.parse(bytes.toString('utf8'));
  };
}

try {
  assert.equal(process.argv.length, 2);
  assert.equal(process.env.HOME, HOME);
  assert.equal(process.platform, 'linux');
  assert.ok(Object.entries(networkInterfaces()).every(([name, addresses]) => name === 'lo'
    && addresses.every(address => address.internal)));
  assert.deepEqual(await readdir(HOME), []);
  assert.equal(await realpath(process.execPath), await realpath('/runtime/node_modules/node/bin/node'));
  process.umask(0o077);
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, { HOME, PATH: '/runtime/node_modules/node/bin:/usr/bin:/bin',
    LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', TZ: 'UTC', NO_COLOR: '1',
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true' });
  for (const [key, leaf] of Object.entries({ DSH_HOME: 'dsh', DSH_AGENTS_HOME: 'agents',
    XDG_CONFIG_HOME: 'config', XDG_DATA_HOME: 'data', XDG_CACHE_HOME: 'cache',
    XDG_STATE_HOME: 'state', XDG_RUNTIME_DIR: 'run', TMPDIR: 'tmp' })) {
    process.env[key] = join(HOME, leaf);
    await mkdir(process.env[key], { mode: 0o700 });
  }
  const project = join(HOME, 'project');
  await mkdir(project, { mode: 0o700 });
  process.chdir(project);
  const seedDay = new Date().toISOString().slice(0, 10);
  const ledgerDirectory = join(process.env.DSH_HOME, 'cache', USAGE);
  await mkdir(ledgerDirectory, { recursive: true, mode: 0o700 });
  // Preconfigured synthetic aggregates, not evidence of real inference or real accounts.
  await writeFile(join(ledgerDirectory, 'days.json'), JSON.stringify({ v: 2, marks: {}, days: {
    [seedDay]: { totals: { input: 3600, cached: 0, cacheWrite: 0, output: 0, reasoning: 0, calls: 8 },
      models: Object.fromEntries(labels.map((label, i) => [label, (8 - i) * 100])) },
  } }), { flag: 'wx', mode: 0o600 });

  stage = 'native-loader';
  const load = createRequire('/runtime/package.json').resolve;
  const { loadOverlayPatches } = await import(pathToFileURL(load('@deepseek-ai/dsh-app-boot')));
  const { createAssistantMessage } = await import(pathToFileURL(load('@deepseek-ai/dsh-llm/message')));
  const { WsConnection } = await import(new URL('./native/ws.js', pathToFileURL(load('dsh-go-bridge'))));
  const { mergeApply } = await import(new URL('./native/util.js', pathToFileURL(load('dsh-go-bridge'))));
  const patches = [
    ...['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'llm-pi-ai',
      'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
      'desktop-product-telemetry', 'product-analytics', 'directory-picker', 'open-in-app']
      .map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
  ];
  const entries = [];
  for (const [directory, pkg] of [['/usage', USAGE], ['/tests/panel_reading/reading-plugin', READING]]) {
    const manifest = JSON.parse(await readFile(join(directory, 'package.json'), 'utf8'));
    assert.equal(manifest.name, pkg);
    const entry = resolve(directory, manifest.main);
    const bundle = loadOverlayPatches('dsh', resolve(directory, manifest.dsh.bundle.patch));
    assert.equal(bundle.length, 1);
    assert.equal(bundle[0].insert.length, 1);
    assert.equal(bundle[0].insert[0].id, pkg);
    assert.equal(bundle[0].insert[0].name, pkg);
    // The installed local-profile loader uses this same package-owned bundle/absolute-entry resolution.
    bundle[0].insert[0].name = entry;
    patches.push(...bundle);
    entries.push(entry);
  }
  const overlay = join(HOME, 'local.patch.json');
  await writeFile(overlay, JSON.stringify(patches), { flag: 'wx', mode: 0o600 });
  const { startHost } = await import('/runtime/scripts/start-host.mjs');
  host = await startHost({ patchFiles: [overlay], args: ['--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host;
  for (const entry of [load('dsh-go-bridge'), ...entries]) {
    assert.ok([...ctx.loader.entries()].some(item => !item.disabled && item.fiber
      && (item.options?.name === entry || (typeof item.options?.name === 'string'
        && item.options.name.startsWith('file:') && fileURLToPath(item.options.name) === entry))));
  }
  ctx.on('llm/stream', () => { fail('unexpected-inference'); throw new Error('No inference in a panel test'); }, { global: true });
  stage = 'private-session';
  const { workspace } = await ctx.workspaceController.create({ path: project });
  const { sessionId } = await ctx.sessionController.create({ workspaceId: workspace.workspaceId });
  await ctx.sessionController.rename({ sessionId, title: SESSION_TITLE });
  const session = ctx.sessions.get(sessionId);
  assert.ok(session);
  scope = { sessionId };
  catalog = ctx.get('panelReadingCatalog');
  assert.ok(catalog);
  catalog.bindSession(sessionId);
  ctx.on('session/event', (owner, event) => {
    if (event.type === 'user/message') fail('unexpected-prompt');
    if (event.type !== 'assistant/message') return;
    witness('usage-event', () => {
      assert.equal(owner, session);
      assert.equal(usageChanged, true);
      assert.equal(event.data.message.source.provider, 'panel-reading-fixture');
      assert.equal(event.data.message.source.model, labels[7]);
      assert.deepEqual(event.data.usage, { inputTokens: 50, outputTokens: 25, totalTokens: 75 });
      assert.equal(++usageEvents, 1);
    });
  }, { global: true });

  // Observe the installed encoder after its real send, and real client subscriptions before dispatch.
  const send = WsConnection.prototype.send;
  WsConnection.prototype.send = function(text) {
    const sent = send.call(this, text);
    if (!sent) return sent;
    witness('native-stream', () => {
      const frame = JSON.parse(text);
      if (frame.t === 'welcome') {
        const connection = { subs: new Map(), onMessage: text => witness('native-subscription', () => {
          const message = JSON.parse(text);
          if (message.t === 'unsub') connection.subs.delete(message.sub);
          if (message.t !== 'sub') return;
          connection.subs.delete(message.sub);
          if (!((message.pkg === READING && message.id === 'reading') || (message.pkg === USAGE && message.id === 'usage'))) return;
          assert.deepEqual(message.scope, scope);
          connection.subs.set(message.sub, { pkg: message.pkg, rev: message.rev, value: views.get(message.pkg), ready: false });
        }) };
        connections.set(this, connection);
        this.prependListener('message', connection.onMessage);
        this.once('close', () => connections.delete(this));
      }
      const sub = connections.get(this)?.subs.get(frame.sub);
      if (!sub) return;
      assert.notEqual(frame.t, 'end');
      if (frame.t === 'sync') {
        assert.equal(frame.rev, sub.rev);
        assert.ok(sub.value);
        sub.ready = true;
      } else if (frame.t === 'data' || frame.t === 'patch') {
        if (frame.t === 'patch') assert.equal(frame.base, sub.rev);
        sub.value = frame.t === 'data' ? frame.data : mergeApply(sub.value, frame.merge);
        validateData(sub.pkg, sub.value);
        sub.rev = frame.rev;
        sub.ready = true;
        if (sub.pkg === USAGE && frame.t === 'patch') {
          assert.equal(usageChanged, true);
          assert.equal(++counts.usageUpdates, 1);
        }
        if (update?.sub === sub && frame.t === 'patch') update.done = true;
      }
      changed.emit('change');
    });
    return sent;
  };
  restoreSend = () => { WsConnection.prototype.send = send; };

  requestObserver = (request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1');
    const pkg = url.pathname === '/dsh-go/v1/views/' + READING + '/reading' ? READING
      : url.pathname === '/dsh-go/v1/views/' + USAGE + '/usage' ? USAGE : undefined;
    const invoke = url.pathname === '/dsh-go/v1/invoke';
    const finishBody = pkg || invoke ? tapResponse(response) : undefined;
    let body, completed = false;
    if (invoke) {
      pending++;
      witness('invoke-request', () => {
        assert.equal(request.method, 'POST');
        assert.equal(ctx.connection.requestRejection(request), undefined);
      });
      // Do not start flowing or read ahead of the stock authenticated body parser.
      const emit = request.emit;
      let size = 0, chunks = [];
      request.emit = function(event, ...args) {
        if (event === 'data') { size += args[0].length; if (size <= 8192) chunks.push(args[0]); else chunks = []; }
        if (event === 'end') {
          request.emit = emit;
          witness('invoke-scope', () => {
            assert.ok(size > 0 && size <= 8192);
            body = JSON.parse(Buffer.concat(chunks, size).toString('utf8'));
            if (body.pkg === READING && body.id === 'reading') counts.readingPosts++;
            else if (body.pkg === USAGE && body.id === 'usage') counts.usagePosts++;
            else assert.fail();
            assert.equal(body.v, 1);
            assert.equal(body.surface, 'panel');
            assert.deepEqual(body.scope, scope);
            assert.equal(body.userGesture, true);
            assert.equal(body.action, body.pkg === READING ? 'inspect' : 'copy');
            if (body.pkg === READING) {
              assert.deepEqual(body.value, { item: body.value?.item });
              assert.ok(catalog.snapshot().items.some(item => item.id === body.value.item));
              receivedItems.push(body.value.item);
            } else assert.deepEqual(body.value, {});
          });
          chunks = [];
        }
        return emit.call(this, event, ...args);
      };
    }
    response.once('finish', () => {
      completed = true;
      witness('http-response', () => {
        assert.ok(response.statusCode < 400);
        if (!finishBody) return;
        assert.equal(response.statusCode, 200);
        const result = finishBody();
        assert.deepEqual(result.issues, []);
        if (pkg) {
          assert.equal(request.method, 'GET');
          assert.equal(ctx.connection.requestRejection(request), undefined);
          assert.equal(url.searchParams.get('sessionId'), sessionId);
          assert.equal(result.pkg, pkg);
          assert.equal(result.id, pkg === READING ? 'reading' : 'usage');
          assert.ok((pkg === READING ? ['Reading list'] : ['Usage', '用量']).includes(result.title));
          assert.equal(result.live, true);
          validateData(pkg, result.data);
          views.set(pkg, result.data);
        } else {
          assert.ok(body);
          if (body.pkg === READING) {
            assert.equal(result.effects.length, 1);
            assert.equal(result.effects[0].type, 'toast');
            assert.equal(result.effects[0].text, 'Inspected ' + body.value.item);
          } else {
            assert.equal(result.effects.length, 2);
            assert.equal(result.effects[0].type, 'copy');
            assert.equal(result.effects[1].type, 'toast');
            assert.ok(result.effects[0].text.includes('reading-usage-08: ' + (usageChanged ? '175' : '100')));
          }
        }
      });
      if (invoke) pending--;
      changed.emit('change');
    });
    response.once('close', () => { if (!completed) fail('http-aborted'); });
  };
  ctx.webServer.server.prependListener('request', requestObserver);
  stage = 'supervisor';
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  assert.equal(new URL(launchUrl).hostname, '127.0.0.1');
  healthy();
  input = createInterface({ input: process.stdin, terminal: false });
  reply({ ready: true, runId, launchUrl, sessionTitle: SESSION_TITLE });
  for await (const command of input) {
    stage = 'command';
    await until(() => pending === 0, 'invoke-completion');
    assert.deepEqual(catalog.actions, receivedItems);
    if (['middle', 'end', 'remove'].includes(command)) {
      stage = 'catalog-update';
      update = { sub: await activeSubscription(READING), done: false };
      catalog.change(command);
      await until(() => update.done, 'catalog-stream');
      update = undefined;
    } else if (command === 'usage') {
      stage = 'usage-append';
      assert.equal(usageChanged, false);
      assert.equal(new Date().toISOString().slice(0, 10), seedDay);
      update = { sub: await activeSubscription(USAGE), done: false };
      usageChanged = true;
      const time = Date.now();
      const block = { type: 'text', text: 'Synthetic panel-reading usage record; no model was called.' };
      const usage = { inputTokens: 50, outputTokens: 25, totalTokens: 75 };
      const stream = [
        { type: 'block-start', index: 0, blockType: 'text' },
        { type: 'text-delta', index: 0, text: block.text },
        { type: 'block-end', index: 0, block },
        { type: 'usage', usage },
        { type: 'finish', reason: { kind: 'stop' } },
      ].map(chunk => ({ type: 'chunk', time, chunk }));
      // Genuine supported DSH business write: Session validates, persists, and publishes its own event.
      // The unmodified Usage listener consumes that event; no plugin callback or ctx.emit is called here.
      session.append('assistant/message', { turn: 0, step: 0, stream, usage,
        message: createAssistantMessage({ content: [block], source: { provider: 'panel-reading-fixture', model: labels[7] } }),
      }, { surfaceOp: 'append' });
      assert.equal(usageEvents, 1);
      await until(() => update.done, 'usage-stream');
      update = undefined;
    } else assert.equal(command, 'observe');
    healthy();
    assert.deepEqual(catalog.actions, receivedItems);
    reply({ revision: catalog.revision, readingPosts: counts.readingPosts, usagePosts: counts.usagePosts,
      actions: catalog.actions, usageUpdates: counts.usageUpdates });
  }
  await until(() => pending === 0, 'invoke-completion');
  assert.deepEqual(catalog.actions, receivedItems);
  healthy();
} catch {
  reply({ failed: fault ?? stage });
  process.exitCode = 1;
} finally {
  input?.close();
  process.stdin.pause();
  if (requestObserver) host.ctx.webServer.server.removeListener('request', requestObserver);
  restoreSend?.();
  for (const [ws, connection] of connections) ws.removeListener('message', connection.onMessage);
  try {
    if (host) {
      await host.shutdown.shutdown(process.exitCode || 0);
      healthy();
      if (!process.exitCode) reply({ shutdownComplete: runId });
    }
  } catch { if (!process.exitCode) reply({ failed: 'shutdown' }); process.exitCode = 1; }
}
