// Private two-host F032 fixture. Stock DSH owns authentication, uploads, receipts,
// attachment storage and session commits; this process only observes them.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createReadStream } from 'node:fs';
import { mkdir, readFile, readdir, realpath, stat, writeFile } from 'node:fs/promises';
import http from 'node:http';
import { createRequire } from 'node:module';
import { dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const send = process.stdout.write.bind(process.stdout);
const diagnostics = { bytes: 0, chunks: 0 };
for (const stream of [process.stdout, process.stderr]) stream.write = (chunk, encoding, done) => {
  diagnostics.bytes += Buffer.byteLength(chunk, typeof encoding === 'string' ? encoding : undefined);
  diagnostics.chunks++;
  if (typeof encoding === 'function') encoding();
  else if (typeof done === 'function') done();
  return true;
};
const emit = value => send(JSON.stringify(value) + '\n');
const hash = value => createHash('sha256').update(value).digest('hex');
const paths = new Map([
  ['/api/gxde-portal/v1/staging', 'staging'],
  ['/api/session/uploadFileBinary', 'binary'],
  ['/api/fileUploads/upload', 'legacy'],
  ['/api/session/prompt', 'prompt'],
  ['/api/session/list', 'discovery'],
]);
const ingress = [];
let host, model, input, sessionId, workspaceId, origin, home, role, closing;
const modelReceipts = [];
const pending = new Set();
const emitRequest = http.Server.prototype.emit;
// IncomingMessage.push is the HTTP parser's body ingress, before a route reads or
// rejects it. Unlike a 'data' listener this does not start/consume the stream.
// No headers, queries, credentials or body buffers are retained by the observer.
http.Server.prototype.emit = function(event, ...args) {
  if (event === 'request') {
    const [req, res] = args;
    const kind = paths.get(new URL(req.url, 'http://127.0.0.1').pathname);
    if (kind) {
      assert.ok(ingress.length < 4000);
      const row = { sequence: ingress.length + 1, kind, method: req.method,
        at: Date.now(), bodyBytes: 0, complete: false, status: null };
      ingress.push(row);
      const digest = createHash('sha256'), push = req.push;
      req.push = function(chunk, encoding) {
        if (chunk === null) {
          row.bodySha256 = digest.digest('hex'); row.complete = true;
        } else {
          row.bodyBytes += Buffer.byteLength(chunk, encoding);
          digest.update(chunk, encoding);
        }
        return Reflect.apply(push, this, arguments);
      };
      res.once('finish', () => { row.status = res.statusCode; });
      res.once('close', () => { if (!res.writableFinished) row.aborted = true; });
    }
  }
  return Reflect.apply(emitRequest, this, [event, ...args]);
};

async function digestFile(path) {
  const digest = createHash('sha256'); let byteLength = 0;
  for await (const chunk of createReadStream(path)) { digest.update(chunk); byteLength += chunk.length; }
  return { sha256: digest.digest('hex'), byteLength };
}

async function modelRequest(req, res, token, modelId) {
  // This is a loopback no-tool model endpoint, not an alternate file/auth lane.
  // Original .bin bytes terminate at DSH's real attachment store, not the model.
  const row = { bodyBytes: 0, bodySha256: null, accepted: false, userTexts: [] };
  modelReceipts.push(row);
  const chunks = [], digest = createHash('sha256');
  for await (const chunk of req) {
    row.bodyBytes += chunk.length; digest.update(chunk);
    assert.ok(row.bodyBytes <= 1024 * 1024);
    chunks.push(chunk);
  }
  row.bodySha256 = digest.digest('hex');
  assert.equal(req.method, 'POST');
  assert.equal(req.url, '/v1/chat/completions');
  assert.equal(req.headers.authorization, 'Bearer ' + token);
  const body = JSON.parse(Buffer.concat(chunks, row.bodyBytes));
  assert.equal(body.model, modelId);
  assert.equal(body.stream, true);
  assert.equal(body.tools?.length ?? 0, 0);
  for (const message of body.messages) {
    if (message.role !== 'user') continue;
    const parts = typeof message.content === 'string' ? [{ type: 'text', text: message.content }] : message.content;
    for (const part of parts) {
      assert.equal(part.type, 'text');
      const bytes = Buffer.from(part.text);
      row.userTexts.push({ byteLength: bytes.length, sha256: hash(bytes) });
    }
  }
  row.accepted = true;
  res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
  const chunk = (delta, finish_reason) => res.write('data: ' + JSON.stringify({
    id: 'w8-connected-' + modelReceipts.length, object: 'chat.completion.chunk',
    created: Math.floor(Date.now() / 1000), model: modelId,
    choices: [{ index: 0, delta, finish_reason }],
  }) + '\n\n');
  chunk({ role: 'assistant', content: 'The native file reference was received.' }, null);
  chunk({}, 'stop');
  res.end('data: [DONE]\n\n');
}

async function observe() {
  const { ctx } = host;
  const sessions = ctx.get('sessionController');
  const state = await sessions.state({ sessionId }, AbortSignal.timeout(5000));
  const page = await sessions.events({ address: { kind: 'session', sessionId }, maxMessages: 100 }, AbortSignal.timeout(5000));
  const events = page.records.map(row => row.event);
  const users = events.filter(event => event.type === 'user/message' && event.data.source?.kind === 'user');
  const messages = [];
  for (const event of users) {
    const files = [], texts = [];
    for (const part of event.data.content) {
      if (part.type === 'text') texts.push({ byteLength: Buffer.byteLength(part.text), sha256: hash(part.text) });
      else {
        assert.equal(part.type, 'file');
        const ref = part.attachment;
        const path = ctx.get('attachments').fileHostPath(ref);
        const canonical = await realpath(path), suffix = relative(home, canonical);
        assert.ok(suffix && !isAbsolute(suffix) && suffix !== '..' && !suffix.startsWith('..' + sep));
        const info = await stat(canonical);
        assert.ok(info.isFile() && (info.mode & 0o222) === 0);
        const saved = await digestFile(canonical);
        assert.equal('sha256:' + saved.sha256, ref.attachmentId);
        assert.equal(saved.byteLength, ref.bytes);
        files.push({ attachmentId: ref.attachmentId, ...saved, readOnly: true });
      }
    }
    assert.ok(event.data.source.rpcId);
    messages.push({ rpcId: event.data.source.rpcId, files, texts });
  }
  const portal = ctx.get('gxdePortal');
  const snapshot = portal.snapshot({ hostId: portal.hostId, workspaceId: null, sessionId: null });
  return { ok: true, role, pid: process.pid, origin, sessionId, workspaceId, hostId: portal.hostId,
    ingress: ingress.map(row => ({ ...row })), messages, modelReceipts,
    session: { cursor: state.cursor, running: state.running,
      completedTurns: events.filter(event => event.type === 'turn/end' && event.data.reason?.kind === 'completed').length },
    staging: { revision: snapshot.revision, items: snapshot.items.length }, diagnostics: { ...diagnostics } };
}

async function close() {
  return closing ??= (async () => {
    if (host) await host.shutdown.shutdown(0);
    if (model) {
      const closed = new Promise((done, reject) => model.close(error => error ? reject(error) : done()));
      model.closeAllConnections(); await closed;
    }
    await Promise.allSettled(pending);
    http.Server.prototype.emit = emitRequest;
  })();
}

try {
  assert.equal(process.argv.length, 5, 'expected runtime, empty home, role');
  const runtime = resolve(process.argv[2]); home = resolve(process.argv[3]); role = process.argv[4];
  assert.ok(['A', 'B'].includes(role));
  assert.equal(process.version, 'v24.12.0');
  assert.equal(process.cwd(), home);
  assert.equal(await realpath(home), home);
  assert.deepEqual(await readdir(home), []);
  const info = await stat(home);
  assert.ok(info.uid === process.getuid() && !(info.mode & 0o077));
  process.umask(0o077);
  for (const name of ['home', 'dsh', 'agents', 'workspace', 'config', 'cache', 'data', 'tmp', 'run'])
    await mkdir(join(home, name), { mode: 0o700 });
  Object.assign(process.env, { HOME: join(home, 'home'), USERPROFILE: join(home, 'home'),
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    XDG_CONFIG_HOME: join(home, 'config'), XDG_CACHE_HOME: join(home, 'cache'),
    XDG_DATA_HOME: join(home, 'data'), XDG_RUNTIME_DIR: join(home, 'run'), TMPDIR: join(home, 'tmp'),
    OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', CI: 'true' });
  const packages = createRequire(pathToFileURL(join(runtime, 'package.json')));
  const load = id => import(pathToFileURL(packages.resolve(id)).href);
  assert.equal(packages('@deepseek-ai/dsh/package.json').version, '0.2.2-rc.1');
  const [{ runProfile }, { loadLayeredEnv, loadOverlayPatches }, { credentialRef }] = await Promise.all([
    load('@deepseek-ai/dsh/profile-boot'), load('@deepseek-ai/dsh-app-boot'), load('@deepseek-ai/dsh-credentials'),
  ]);
  const layer = loadOverlayPatches('dsh', packages.resolve('gxde-plugin-workspace/cordis.patch.yml'));
  for (const patch of layer) for (const row of patch.insert ?? []) row.name = packages.resolve(row.name);
  const provider = 'w8-connected-file', modelId = 'w8-native-reference', credential = 'W8_CONNECTED_FILE';
  const token = randomUUID();
  model = http.createServer((req, res) => {
    const task = modelRequest(req, res, token, modelId).catch(() => {
      process.exitCode = 1;
      if (!res.headersSent) res.writeHead(400);
      res.end();
    });
    pending.add(task); void task.finally(() => pending.delete(task));
  });
  model.listen(0, '127.0.0.1'); await once(model, 'listening');
  const disabled = ['hmr', 'session-title-llm', 'llm-deepseek', 'llm-deepseek-account',
    'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel',
    'desktop-product-telemetry', 'product-analytics', 'workspace-changes', 'tool-working-directory',
    'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
  const portalEntry = packages.resolve('gxde-plugin-portal');
  const bridgeEntry = packages.resolve('dsh-go-bridge');
  const overlay = [...layer, ...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'sandbox-policy', config: { mode: 'read-only', workspaceRoot: join(home, 'workspace') } },
    { id: 'agent-default-model', config: { provider, model: modelId } },
    { id: 'preset-standard', config: { id: 'standard', name: 'W8 file transport, no tools', plugins: [
      { id: 'persona', name: packages.resolve('@deepseek-ai/dsh-persona'),
        config: { prefix: 'Acknowledge the native file reference only.', complete: true, includeRuntimeContext: false } },
    ] } },
    { id: 'llm-pi-ai', config: { providers: { [provider]: {
      api: 'openai-completions', displayName: 'W8 private model receiver',
      baseURL: `http://127.0.0.1:${model.address().port}/v1`, apiKeyEnv: credential,
      models: [{ id: modelId, input: ['text'] }], timeoutMs: 6000, retryPolicy: { mode: 'normal', maxRetries: 0 },
    } } } },
    { insert: [{ id: 'dsh-go-bridge', name: bridgeEntry },
      { id: 'gxde-plugin-portal', name: portalEntry,
        config: { hostId: 'w8-connected-' + role, dataDir: join(home, 'dsh/gxde/portal') } }] },
  ];
  const patch = join(home, 'private.patch.json');
  await writeFile(patch, JSON.stringify(overlay), { flag: 'wx', mode: 0o600 });
  process.chdir(join(home, 'workspace'));
  host = await runProfile({ profile: 'web', environment: loadLayeredEnv('w8-connected-transfer'),
    patchFiles: [patch], args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
  const { ctx } = host;
  await ctx.get('credentials').set(credentialRef(credential), token);
  const { ref } = await ctx.get('gxdeWorkspace').openDirectory(join(home, 'workspace'));
  const created = await ctx.get('gxdeWorkspace').createSession(ref);
  sessionId = created.sessionId; workspaceId = ref.workspaceId;
  assert.ok(sessionId && workspaceId);
  const title = 'W8 connected host ' + role;
  await ctx.get('sessionController').rename({ sessionId, title });
  const selection = { provider, model: modelId };
  assert.deepEqual((await ctx.get('sessionController').selectModel({ sessionId, ...selection })).selected, selection);
  const launchUrl = ctx.get('connection').authenticatedUrl(ctx.get('webApp').getAdvertisedUrl());
  const url = new URL(launchUrl);
  assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.1'); assert.ok(url.port);
  origin = url.origin;
  emit({ ready: true, launchUrl, title, ...(await observe()), runtime: {
    node: process.version, dsh: '0.2.2-rc.1', portalEntrySha256: hash(await readFile(portalEntry)),
    bridgeEntrySha256: hash(await readFile(bridgeEntry)),
  } });
  input = createInterface({ input: process.stdin, terminal: false });
  let quit = false;
  for await (const line of input) {
    const command = JSON.parse(line);
    assert.deepEqual(Object.keys(command), ['op']);
    assert.ok(['observe', 'quit'].includes(command.op));
    const observation = await observe();
    if (command.op === 'quit') { quit = true; input.close(); await close(); }
    emit(observation);
    if (quit) break;
  }
  assert.ok(quit, 'controller closed without orderly disposal');
} catch {
  process.exitCode = 1;
  emit({ ok: false, error: 'CONNECTED_TRANSFER_HOST_FAILURE' });
} finally {
  input?.close();
  try { await close(); } catch { process.exitCode = 1; }
}
