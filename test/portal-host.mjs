// Test-only real DSH web host. Importing this module loads no native DSH module.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { appendFileSync, closeSync, openSync } from 'node:fs';
import { chmod, lstat, mkdir, readdir, realpath, rename, rm, unlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, join, resolve } from 'node:path';

const routeDefinitions = [
  { key: 'target', model: 'portal-target-vision', title: 'Portal target — image + text', input: ['text', 'image'] },
  { key: 'other', model: 'portal-other-vision', title: 'Portal other — isolation check', input: ['text', 'image'] },
  { key: 'textOnly', model: 'portal-text-only', title: 'Portal text-only — image rejection', input: ['text'] },
];
const reply = 'Portal fixture received the native model request.';
const observedPaths = new Set(['/api/session/prompt', '/api/session/uploadFileBinary', '/api/fileUploads/upload']);
let activeHost = false;

async function reserveDirectory(directory) {
  const root = resolve(directory);
  const forbidden = [process.cwd(), process.env.HOME, process.env.USERPROFILE, process.env.DSH_HOME, process.env.DSH_AGENTS_HOME];
  if (root === dirname(root) || forbidden.some(path => path && resolve(path) === root)) {
    throw new Error('Portal host requires a fresh private directory, not an existing user or working directory');
  }
  // Reject symlink aliases before creating anything; do not follow a supplied user-home link.
  if (await realpath(dirname(root)) !== dirname(root)) throw new Error('Portal host directory parent must be canonical');
  try { await mkdir(root, { mode: 0o700 }); } catch (error) { if (error.code !== 'EEXIST') throw error; }
  const stat = await lstat(root);
  if (!stat.isDirectory() || stat.isSymbolicLink() || stat.uid !== process.getuid() || (await readdir(root)).length) {
    throw new Error('Portal host refuses nonempty, foreign-owned, or symlink directories');
  }
  await chmod(root, 0o700);
  // Exclusive reservation also rejects two supervisors racing over the same empty sandbox.
  await writeFile(join(root, '.portal-host-owner'), 'Disposable portal integration sandbox\n', { flag: 'wx', mode: 0o600 });
  return root;
}

async function atomicJson(root, name, value) {
  const temporary = join(root, `.${name}.${randomUUID()}`);
  await writeFile(temporary, JSON.stringify(value, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
  await rename(temporary, join(root, name));
}

function jsonLines(root, name) {
  const fd = openSync(join(root, name), 'wx', 0o600);
  return { append(value) { appendFileSync(fd, JSON.stringify(value) + '\n'); }, close() { closeSync(fd); } };
}

async function receiveContent(root, body, record) {
  assert.ok(Array.isArray(body.messages), 'Model request needs messages');
  for (const [messageIndex, message] of body.messages.entries()) {
    if (message.role !== 'user') continue;
    record.userMessageCount++;
    const parts = typeof message.content === 'string' ? [{ type: 'text', text: message.content }] : message.content;
    assert.ok(Array.isArray(parts), 'User message needs ordered content');
    for (const [partIndex, part] of parts.entries()) {
      if (part.type === 'text' && typeof part.text === 'string') {
        const textIndex = record.texts.push(part.text) - 1;
        record.content.push({ messageIndex, partIndex, type: 'text', textIndex });
      } else if (part.type === 'image_url') {
        // Only actual inline image bytes qualify. Native handle/placeholder text stays text.
        const match = /^data:(image\/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/]*={0,2})$/.exec(part.image_url?.url);
        assert.ok(match, 'Receiver accepts inline image data only');
        const bytes = Buffer.from(match[2], 'base64');
        assert.ok(bytes.length && bytes.toString('base64') === match[2], 'Image encoding must be canonical');
        const imageIndex = record.images.length;
        const file = `received/${record.requestId}-${imageIndex}.bin`;
        await writeFile(join(root, file), bytes, { flag: 'wx', mode: 0o600 });
        record.images.push({ mediaType: match[1], sha256: createHash('sha256').update(bytes).digest('hex'), byteLength: bytes.length, file });
        record.content.push({ messageIndex, partIndex, type: 'image', imageIndex });
      } else {
        throw new Error('Unsupported user content part');
      }
    }
  }
}

/**
 * Starts one disposable native web profile, taking ownership of process environment/cwd until close().
 * Call in a dedicated Node 24 test process, with an absent or empty privateDirectory. Never reuse it.
 * ready.json is the ONLY published location for the raw authenticated launch URL; never print ready.
 * beforeBoot(dshHome), when supplied, runs after isolation but before native imports/store opening.
 */
export async function startPortalHost(privateDirectory, { beforeBoot } = {}) {
  if (activeHost) throw new Error('Only one portal host may own this process');
  activeHost = true;
  const saved = { env: { ...process.env }, cwd: process.cwd(), umask: process.umask() };
  const processEvents = ['SIGTERM', 'SIGINT', 'uncaughtException', 'unhandledRejection'];
  const previousListeners = new Map(processEvents.map(name => [name, new Set(process.listeners(name))]));
  let root, host, server, closed, nativeListeners = [], sequence = 0, wireSequence = 0;
  const logs = [], disposers = [], pending = new Set();
  const routes = routeDefinitions.map(route => ({ ...route, provider: `gxde-portal-${route.key}`, credential: `GXDE_PORTAL_${route.key.toUpperCase()}`, token: `synthetic-portal-${randomUUID()}` }));
  const log = name => { const stream = jsonLines(root, name); logs.push(stream); return stream; };
  const captureListeners = () => {
    nativeListeners = processEvents.flatMap(name => process.listeners(name).filter(fn => !previousListeners.get(name).has(fn)).map(fn => [name, fn]));
  };
  const close = () => closed ??= (async () => {
    const failures = [];
    const attempt = async fn => { try { await fn(); } catch (error) { failures.push(error); } };
    if (root) await attempt(() => rm(join(root, 'ready.json'), { force: true }));
    // Native shutdown sets process.exitCode; never turn a failing test into a successful process.
    if (host) await attempt(() => host.shutdown.shutdown(Number(process.exitCode ?? 0)));
    if (server) await attempt(async () => {
      const stopped = new Promise((done, reject) => server.close(error => error ? reject(error) : done()));
      server.closeAllConnections();
      await stopped;
    });
    await Promise.allSettled(pending);
    for (const dispose of disposers) await attempt(dispose);
    for (const stream of logs) await attempt(() => stream.close());
    for (const [name, fn] of nativeListeners) process.removeListener(name, fn);
    process.chdir(saved.cwd);
    for (const key of Object.keys(process.env)) delete process.env[key];
    Object.assign(process.env, saved.env);
    process.umask(saved.umask);
    activeHost = false;
    if (failures.length) throw new AggregateError(failures, 'Portal fixture teardown failed');
  })();
  try {
    root = await reserveDirectory(privateDirectory);
    process.umask(0o077);
    for (const name of ['home', 'dsh', 'agents', 'workspace', 'tmp', 'received', 'config', 'cache', 'data', 'runtime']) {
      await mkdir(join(root, name), { mode: 0o700 });
    }
    for (const key of Object.keys(process.env)) delete process.env[key];
    Object.assign(process.env, {
      PATH: `${dirname(process.execPath)}:/usr/bin:/bin`, HOME: join(root, 'home'), USERPROFILE: join(root, 'home'),
      DSH_HOME: join(root, 'dsh'), DSH_AGENTS_HOME: join(root, 'agents'), TMPDIR: join(root, 'tmp'),
      XDG_CONFIG_HOME: join(root, 'config'), XDG_CACHE_HOME: join(root, 'cache'), XDG_DATA_HOME: join(root, 'data'),
      XDG_RUNTIME_DIR: join(root, 'runtime'), LANG: 'C.UTF-8', CI: 'true', OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1',
    });
    process.chdir(join(root, 'workspace'));
    await beforeBoot?.(process.env.DSH_HOME);
    const receives = log('receive.jsonl'), wire = log('wire.jsonl'), events = log('native-events.jsonl');
    const handleRequest = async (req, res) => {
      const route = routes.find(route => req.url === `/${route.key}/v1/chat/completions`);
      // Count only traffic admitted to a primed native model route, never probes or bad credentials.
      if (req.method !== 'POST' || !route?.sessionId) {
        res.writeHead(404, { connection: 'close' }).end(); return;
      }
      if (req.headers.authorization !== `Bearer ${route.token}`) {
        res.writeHead(401, { connection: 'close' }).end(); return;
      }
      const record = { requestId: ++sequence, receivedAt: Date.now(), sessionId: null, model: null, route: route.key,
        attribution: null, texts: [], images: [], content: [], userMessageCount: 0, toolCount: 0, status: 'rejected' };
      try {
        const chunks = []; let length = 0;
        for await (const chunk of req) {
          length += chunk.length;
          assert.ok(length <= 32 * 1024 * 1024, 'Model request exceeds fixture limit');
          chunks.push(chunk);
        }
        const body = JSON.parse(Buffer.concat(chunks, length).toString('utf8'));
        assert.equal(body.model, route.model);
        assert.equal(body.stream, true);
        const headerNames = ['x-session-id', 'x-session-affinity', 'session_id'].filter(name => req.headers[name] !== undefined);
        for (const name of headerNames) assert.equal(req.headers[name], route.sessionId, 'Native session header disagrees with primed route');
        // Stock custom OpenAI routes may omit session-affinity headers. The official
        // request-headers hook below checks the real native sessionId before I/O;
        // route+model attribution is therefore never guessed from prompt text.
        record.sessionId = route.sessionId;
        record.model = body.model;
        record.attribution = headerNames.length ? { source: 'native-session-header', headerNames }
          : { source: 'primed-native-route-model', provider: route.provider };
        record.toolCount = body.tools?.length ?? 0;
        assert.equal(record.toolCount, 0, 'Fixture models must have no tools');
        await receiveContent(root, body, record);
        record.status = 'accepted';
        // One-shot local fault injection only; no fault-control route on the product or receiver.
        try { await unlink(join(root,'reject-next-'+route.key)); record.status='provider-rejected'; }
        catch(e) { if(e.code!=='ENOENT') throw e; }
      } catch {
        record.error = 'INVALID_MODEL_REQUEST';
      }
      // Every image file is closed before its receive row becomes visible to Qt/W3.
      receives.append(record);
      if (record.status === 'provider-rejected') {
        res.writeHead(422,{'content-type':'application/json'}).end(JSON.stringify({error:{message:'Portal fixture rejected this request.',type:'invalid_request_error'}})); return;
      }
      if (record.status !== 'accepted') { res.writeHead(400).end('Invalid fixture model request'); return; }
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
      const chunk = (choices, usage) => res.write('data: ' + JSON.stringify({ id: `portal-${record.requestId}`,
        object: 'chat.completion.chunk', created: Math.floor(Date.now() / 1000), model: record.model, choices, ...(usage ? { usage } : {}) }) + '\n\n');
      chunk([{ index: 0, delta: { role: 'assistant', content: reply }, finish_reason: null }]);
      chunk([{ index: 0, delta: {}, finish_reason: 'stop' }], { prompt_tokens: 10, completion_tokens: 9, total_tokens: 19 });
      res.end('data: [DONE]\n\n');
    };
    server = createServer((req, res) => {
      const task = handleRequest(req, res).catch(() => {
        if (!res.headersSent) res.writeHead(500);
        res.end();
        process.exitCode = 1;
      });
      pending.add(task);
      void task.finally(() => pending.delete(task));
    });
    server.requestTimeout = 8000;
    server.headersTimeout = 8000;
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    for (const route of routes) route.baseURL = `http://127.0.0.1:${server.address().port}/${route.key}/v1`;

    // These are deliberately dynamic: no native imports precede HOME/DSH_HOME isolation.
    const [{ loadLayeredEnv }, { runProfile }, { credentialRef }, { localProfile }] = await Promise.all([
      import('@deepseek-ai/dsh-app-boot'), import('@deepseek-ai/dsh/profile-boot'),
      import('@deepseek-ai/dsh-credentials'), import('../scripts/local-profile.mjs'),
    ]);
    const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
      'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'tool-working-directory',
      'directory-picker', 'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
    const patches = [...localProfile(), ...disabled.map(id => ({ id, disabled: true })),
      { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
      { id: 'session-controller', config: { nativeOpen: false } },
      { id: 'sandbox-policy', config: { mode: 'workspace-write', workspaceRoot: join(root, 'workspace') } },
      { id: 'agent-default-model', config: { provider: routes[0].provider, model: routes[0].model } },
      { id: 'preset-standard', config: { id: 'standard', name: 'Portal fixture — no tools', plugins: [
        { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: 'Reply briefly to the supplied text and images.', complete: true, includeRuntimeContext: false } },
      ] } },
      { id: 'llm-pi-ai', config: { providers: Object.fromEntries(routes.map(route => [route.provider, {
        api: 'openai-completions', displayName: route.title, baseURL: route.baseURL, apiKeyEnv: route.credential,
        models: [{ id: route.model, input: route.input }], timeoutMs: 8000, retryPolicy: { mode: 'normal', maxRetries: 0 },
      }])) } },
    ];
    const overlay = join(root, 'portal.patch.json');
    await writeFile(overlay, JSON.stringify(patches), { flag: 'wx', mode: 0o600 });
    try {
      host = await runProfile({ profile: 'web', environment: loadLayeredEnv('gxde-portal-fixture'), patchFiles: [overlay],
        args: ['--no-open', '--host', '127.0.0.1', '--port', '0'] });
    } finally { captureListeners(); }
    const { ctx } = host;
    const sessions = ctx.get('sessionController'), workspace = ctx.get('gxdeWorkspace');
    assert.ok(sessions && workspace, 'Native session/workspace services are required');
    const { ref } = await workspace.openDirectory(join(root, 'workspace'));
    for (const route of routes) {
      const session = await workspace.createSession(ref);
      route.sessionId = session.sessionId;
      await ctx.get('credentials').set(credentialRef(route.credential), route.token);
      await sessions.rename({ sessionId: route.sessionId, title: route.title });
      const selection = { provider: route.provider, model: route.model };
      assert.deepEqual((await sessions.selectModel({ sessionId: route.sessionId, ...selection })).selected, selection);
      assert.deepEqual((await sessions.resolveAgent(route.sessionId)).agent.model.current(), selection);
    }
    const sessionIds = new Set(routes.map(route => route.sessionId));
    disposers.push(ctx.on('llm-pi-ai/request-headers', (request, _headers, next) => {
      const route = routes.find(route => route.provider === request.provider && route.model === request.model);
      if (!route || request.sessionId !== route.sessionId || request.baseURL !== route.baseURL) {
        throw new Error('Portal fixture route must retain its exact primed native session');
      }
      events.append({ kind: 'model-prepared', at: Date.now(), sessionId: request.sessionId, provider: request.provider, model: request.model });
      return next();
    }));
    disposers.push(ctx.on('session/event', (session, event) => {
      if (!sessionIds.has(session.id)) return;
      // User-role events also carry injected context. Never copy content or principal metadata.
      const source = event.type === 'user/message' ? event.data.source : undefined;
      events.append({ kind: 'session-event', at: Date.now(), sessionId: session.id, type: event.type, seq: event.seq,
        source: source && { kind: source.kind, rpcId: source.rpcId } });
    }));
    // Official authenticated carrier hook: neither consume the body nor wrap any method.
    // A transport 200 can contain an RPC failure. These are HTTP entries, NOT successful admissions.
    disposers.push(ctx.on('connection/request', (req, res, next) => {
      const url = new URL(req.url, 'http://127.0.0.1');
      if (!observedPaths.has(url.pathname)) return next();
      // Only the binary-upload POST route actually addresses its session in the URL.
      // RPC bodies own their session identity; an unrelated query is not evidence.
      const querySession = req.method === 'POST' && url.pathname === '/api/session/uploadFileBinary'
        ? url.searchParams.get('sessionId') : null;
      const entry = { requestId: ++wireSequence, method: req.method, path: url.pathname,
        sessionId: sessionIds.has(querySession) ? querySession : null,
        sessionIdSource: sessionIds.has(querySession) ? 'native-url-query' : 'unobserved-without-reading-body' };
      wire.append({ ...entry, phase: 'request', at: Date.now() });
      res.once('finish', () => wire.append({ ...entry, phase: 'response', at: Date.now(), statusCode: res.statusCode }));
      res.once('close', () => { if (!res.writableFinished) wire.append({ ...entry, phase: 'aborted', at: Date.now() }); });
      return next();
    }));
    const origin = new URL(ctx.get('webApp').getAdvertisedUrl());
    assert.equal(origin.hostname, '127.0.0.1');
    assert.equal(origin.protocol, 'http:');
    const ready = { launchUrl: ctx.get('connection').authenticatedUrl(origin.href), hostId: ref.hostId, workspaceId: ref.workspaceId,
      targetSessionId: routes[0].sessionId, otherSessionId: routes[1].sessionId, textOnlySessionId: routes[2].sessionId,
      titles: Object.fromEntries(routes.map(route => [route.key, route.title])), reply,
      models: Object.fromEntries(routes.map(({ key, provider, model }) => [key, { provider, model }])) };
    await atomicJson(root, 'observations.json', {
      modelRequests: 'Count receive.jsonl rows; images are only decoded inline image_url data, never handle or placeholder text. content preserves user-message/part order; file is relative to this directory.',
      attribution: 'Use native session headers when present; otherwise exact unique primed provider/route/model, guarded by the official llm-pi-ai/request-headers native sessionId hook. No prompt-text inference.',
      wire: 'Count wire.jsonl phase=request by method/path: authenticated native HTTP entries only. Responses are transport status, not business acceptance; no unauthenticated/WS/direct-call counts. Body-only sessionId is null.',
      nativeEvents: 'native-events.jsonl is the official session/event post-commit feed plus native model preparation. user/message source.kind distinguishes user input from injected context; source.rpcId is the inner SessionPromptRequest.requestId, not the transport envelope rpcId. Distinct session seq values identify distinct durable events. These are not prompt HTTP counts or upload admissions.',
      rejection: 'Optional test-only reject-next-target (or -other/-textOnly) file: consume once and return HTTP 422 on that route after recording the received bytes.',
      privacy: 'No request headers, cookies, credentials, RPC bodies or raw launch URL are logged. Only this disposable sandbox is used; no public provider routes, tools, browser launch or remote pairing.',
      routes: routes.map(({ key, provider, model, title, input, sessionId }) => ({ key, provider, model, title, input, sessionId })),
    });
    await atomicJson(root, 'ready.json', ready);
    return { ctx, ready, close };
  } catch (error) {
    await close();
    throw error;
  }
}
