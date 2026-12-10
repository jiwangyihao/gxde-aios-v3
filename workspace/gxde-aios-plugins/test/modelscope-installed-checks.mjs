#!/usr/bin/env node
// Distribution regression, distinct from modelscope-provider-checks.mjs:
// no resolver hooks, provider imports, provider-row inserts, or profile seeding.
// Usage: <installed-node> modelscope-installed-checks.mjs <installed-host> <private-output> [--require-route-metadata]
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire, syncBuiltinESMExports } from 'node:module';
import net from 'node:net';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';

const script = fileURLToPath(import.meta.url);
const ns = 'gxde-modelscope';
const vendorBase = 'https://api-inference.modelscope.cn/v1';
const token = 'synthetic-installed-modelscope-not-a-vendor-token';
const model = { id: 'synthetic-owner/installed-chat', name: 'Synthetic installed model', contextWindow: 16384, maxTokens: 128, input: ['text', 'image'] };
const untyped = { id: 'synthetic-owner/unknown-modalities', contextWindow: 8192, maxTokens: 256 };
const models = [model, untyped];
const hash = value => createHash('sha256').update(value).digest('hex');
const reply = 'Synthetic installed transport reply';
const image = { type: 'image', mediaType: 'image/png',
  data: 'iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAACXBIWXMAAAPoAAAD6AG1e1JrAAAAEklEQVQImWMwjV9gGr+AAUIBACASBNFTJy2RAAAAAElFTkSuQmCC' };

async function checkPrompts(ctx, root, phase, payloads) {
  const sessions = ctx.sessionController;
  const signal = AbortSignal.timeout(12_000);
  const statePath = join(root.home, 'modelscope-image-session.json');
  const selection = id => ({ provider: 'modelscope', model: id });
  const events = async sessionId => {
    const page = await sessions.events({ address: { kind: 'session', sessionId }, maxMessages: 16 }, signal);
    assert.equal(page.hasMore, false);
    return page.records.filter(row => row.type === 'event').map(row => row.event);
  };
  const select = async (sessionId, id) => {
    const route = selection(id);
    assert.deepEqual((await sessions.selectModel({ sessionId, ...route })).selected, route);
  };
  const create = async () => (await sessions.create({ cwd: root.workspace, agentPreset: 'standard' })).sessionId;
  const content = text => ({ type: 'text', text });
  const send = (sessionId, requestId, parts) => sessions.prompt({ sessionId, requestId, mode: 'queue', content: parts }, signal);
  const waitIdle = async sessionId => {
    assert.equal((await sessions.wait({ sessionId, timeoutMs: 4000 }, signal)).reason, 'idle');
  };
  const nativeCalls = [];
  const dispose = ctx.on('llm/stream', (options, next) => {
    nativeCalls.push({ sessionId: options.sessionId, provider: options.provider, model: options.model });
    return next();
  }, { global: true, prepend: true });
  const initialPayloads = payloads.length;
  const accept = async (sessionId, id, parts) => {
    const requestId = randomUUID();
    const cursor = (await events(sessionId)).at(-1)?.seq ?? -1;
    const count = nativeCalls.length;
    assert.deepEqual(await send(sessionId, requestId, parts), { accepted: true });
    await waitIdle(sessionId);
    const turn = (await events(sessionId)).filter(event => event.seq > cursor);
    assert.equal(turn.find(event => event.type === 'turn/end')?.data.reason.kind, 'completed');
    assert.ok(turn.some(event => event.type === 'assistant/message' && event.data.message.content
      .some(part => part.type === 'text' && part.text === reply)));
    assert.deepEqual(nativeCalls.slice(count), [{ sessionId, ...selection(id) }]);
    assert.equal(payloads.length, initialPayloads + nativeCalls.length);
    assert.equal(payloads.at(-1).model, id);
    const user = turn.find(event => event.type === 'user/message' && event.data.source.rpcId === requestId);
    assert.ok(user, 'Accepted prompt must exist in the native journal');
    return { user, parts: payloads.at(-1).messages.filter(message => message.role === 'user')
      .flatMap(message => typeof message.content === 'string' ? [content(message.content)] : message.content) };
  };
  try {
    const isImage = part => part.type === 'image_url';
    const textSession = await create();
    await select(textSession, untyped.id);
    const text = 'Synthetic prompt on an undeclared route';
    const textTurn = await accept(textSession, untyped.id, [content(text)]);
    assert.ok(textTurn.parts.some(part => part.type === 'text' && part.text === text));
    assert.ok(!textTurn.parts.some(isImage));
    const rejectedId = randomUUID();
    const rejected = { code: 'session/attachment-invalid', details: { reason: 'MODEL_DOES_NOT_SUPPORT_IMAGES' } };
    await assert.rejects(() => send(textSession, rejectedId, [content('Must not reach the receiver'), image]), rejected);
    await waitIdle(textSession);
    assert.ok(!(await events(textSession)).some(event => event.type === 'user/message' && event.data.source.rpcId === rejectedId));
    assert.equal(nativeCalls.length, 1);
    assert.equal(payloads.length, initialPayloads + 1);

    const sessionId = await create();
    await select(sessionId, model.id);
    const vision = await accept(sessionId, model.id, [content('Synthetic vision prompt'), image]);
    assert.ok(vision.parts.some(part => isImage(part) && part.image_url.url.startsWith('data:image/')));
    const attachment = vision.user.data.content.find(part => part.type === 'image')?.attachment;
    assert.match(attachment?.attachmentId, /^sha256:[a-f0-9]{64}$/);
    const history = phase === 'write' ? { sessionId, seq: vision.user.seq, attachment }
      : JSON.parse(await readFile(statePath, 'utf8'));
    if (phase === 'cold') assert.equal(ctx.sessions.get(history.sessionId), undefined);
    const original = async () => (await events(history.sessionId)).find(event => event.seq === history.seq)
      ?.data.content.find(part => part.type === 'image')?.attachment;
    assert.deepEqual(await original(), history.attachment);
    await select(history.sessionId, untyped.id);
    const projected = await accept(history.sessionId, untyped.id, [content('Keep the original image in history')]);
    assert.ok(!projected.parts.some(isImage));
    assert.ok(projected.parts.some(part => part.type === 'text' && part.text.includes('image omitted because this model accepts text only')
      && part.text.includes(history.attachment.attachmentId.slice(0, 15))));
    assert.deepEqual(await original(), history.attachment);
    if (phase === 'write') {
      await ctx.sessions.flush(ctx.sessions.get(history.sessionId));
      await writeFile(statePath, JSON.stringify(history), { flag: 'wx', mode: 0o600 });
    }
    assert.equal(nativeCalls.length, 3);
    return { plainTextAccepted: true, newImageRejection: rejected.details.reason, rejectedModelCalls: 0,
      visionImageAccepted: true, historicalImageProjected: true, originalImageRetained: true,
      historyColdReopened: phase === 'cold', modelCalls: nativeCalls.length };
  } finally {
    dispose();
  }
}

async function exercise(phase, runtime, requireRouteMetadata) {
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const bin = join(root.home, 'empty-bin');
  if (phase === 'write') await mkdir(bin, { mode: 0o700 });
  process.env.PATH = bin;
  const requests = [], payloads = [];
  const blocked = [];
  const requireLoopback = (allowed, message) => {
    if (!allowed) blocked.push(message);
    assert.ok(allowed, message);
  };
  let mode = 'nonempty';
  const fixture = createServer(async (request, response) => {
    let body = '';
    for await (const part of request) body += part;
    if (request.url === '/v1/models') {
      assert.equal(request.headers.authorization, undefined);
      if (mode === 'error') { response.writeHead(503).end('Synthetic catalog failure'); return; }
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ object: 'list', data: mode === 'empty' ? [] : models.map(({ id }) => ({ id })) }));
      return;
    }
    assert.equal(request.url, '/v1/chat/completions');
    assert.equal(request.method, 'POST');
    assert.equal(request.headers.authorization, `Bearer ${token}`);
    const payload = JSON.parse(body);
    const expected = models.find(candidate => candidate.id === payload.model);
    assert.ok(expected);
    assert.equal(payload.max_tokens, expected.maxTokens);
    payloads.push(payload);
    response.writeHead(200, { 'content-type': 'text/event-stream' });
    for (const event of [
      { id: 'synthetic-installed-chat', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { role: 'assistant', content: reply }, finish_reason: null }] },
      { id: 'synthetic-installed-chat', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }], usage: { prompt_tokens: 8, completion_tokens: 2, total_tokens: 10 } },
    ]) response.write(`data: ${JSON.stringify(event)}\n\n`);
    response.end('data: [DONE]\n\n');
  });
  fixture.listen(0, '127.0.0.1'); await once(fixture, 'listening');
  const port = fixture.address().port;
  const fixtureOrigin = `http://127.0.0.1:${port}`;
  const require = createRequire(join(runtime, 'package.json'));
  const { Client, setGlobalDispatcher } = require('undici');
  const client = new Client(fixtureOrigin, { pipelining: 0 });
  // Real installed provider traffic is observed at the standard HTTP transport.
  // This is synthetic wire evidence, not an assertion about a vendor response.
  setGlobalDispatcher({ dispatch(options, handler) {
    const origin = new URL(options.origin).origin;
    requireLoopback(origin === new URL(vendorBase).origin, `Unexpected HTTP origin: ${origin}`);
    requireLoopback((options.method === 'GET' && options.path === '/v1/models')
      || (options.method === 'POST' && options.path === '/v1/chat/completions'), 'Unexpected ModelScope request');
    requests.push({ origin: String(options.origin), path: options.path, method: options.method });
    return client.dispatch({ ...options, origin: fixtureOrigin }, handler);
  } });
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const value = Array.isArray(args[0]) ? args[0][0] : args[0];
    const options = value && typeof value === 'object' ? value : { port: value, host: args[1] };
    requireLoopback(!options.path && options.host === '127.0.0.1' && Number(options.port) === port,
      `Unexpected socket destination: ${options.path ? 'local socket' : `${options.host}:${options.port}`}`);
    return connect.apply(this, args);
  };
  for (const method of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
    const original = childProcess[method];
    childProcess[method] = function (command, args, options) {
      assert.ok(method === 'spawnSync' && command === 'systemd-run' && options?.env?.PATH === bin,
        'Installed test denies unrelated subprocesses');
      return original.call(this, command, args, options);
    };
  }
  syncBuiltinESMExports();
  const safetyPatch = join(root.home, 'no-external-services.patch.json');
  if (phase === 'write') await writeFile(safetyPatch, JSON.stringify([
    ...['session-title-llm', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
      'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
      'ds-harness-remote', 'gxde-plugin-remote-companion'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
    { id: 'agent-default-model', config: { provider: 'modelscope', model: untyped.id } },
    { id: 'preset-standard', config: { id: 'standard', name: 'ModelScope fixture', plugins: [
      { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: 'Return one short reply.', complete: true, includeRuntimeContext: false } },
    ] } },
  ]), { flag: 'wx', mode: 0o600 });
  let host;
  try {
    // This is the installed distribution entry point. It must supply ModelScope
    // itself; the test never imports its module or writes a supplier entry.
    const { startHost } = await import(pathToFileURL(join(runtime, 'scripts/start-host.mjs')).href);
    host = await startHost({ args: ['--port', '0'], patchFiles: [safetyPatch] });
    const { ctx } = host;
    const directory = ctx.llm.listConfigurableProviders().find(row => row.provider === 'modelscope');
    assert.ok(directory, 'Installed startHost did not register ModelScope; check distribution localProfile/package selection');
    assert.equal(directory.settingsNs, ns);
    assert.deepEqual(directory.settingsPath, ['providers', 'modelscope']);
    assert.equal(directory.defaultBaseURL, vendorBase);
    assert.equal(directory.declared, false);
    assert.ok(ctx.llm.listProviders().some(row => row.id === 'modelscope'));
    const descriptor = () => ctx.settings.describe().find(row => row.ns === ns);
    assert.ok(ctx.settings.writable && descriptor(), 'Installed provider has no writable native settings namespace');
    if (phase === 'write') {
      assert.deepEqual(descriptor().value.providers.modelscope.models, []);
      // Native Host-owned settings operation, not direct profile JSON writing
      // and not an ordinary account-login authorization test.
      await ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: models }], descriptor().revision);
    }
    assert.deepEqual(descriptor().value.providers.modelscope.models, models);
    const settingsFile = ctx.settings.documentPath;
    assert.ok(settingsFile.startsWith(root.home + '/'));
    const before = await readFile(settingsFile);
    // Native model selection below persists its own preference, not ModelScope settings.
    const { parse } = require('yaml');
    const modelScopePatches = bytes => parse(bytes.toString()).filter(patch => patch.id === ns);
    const providerSettings = modelScopePatches(before);
    assert.equal(providerSettings.length, 1);
    const discover = () => ctx.llm.discoverModels(ns, { provider: 'modelscope' });
    assert.deepEqual(await discover(), models.map(({ id }) => ({ id })));
    mode = 'empty'; assert.deepEqual(await discover(), []);
    mode = 'error'; await assert.rejects(discover, error => error.code === 'DISCOVERY_FAILED');
    await assert.rejects(() => ctx.settings.mutate(ns,
      [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [] }], descriptor().revision), /empty ModelScope catalog/);
    assert.deepEqual(await readFile(settingsFile), before);
    const listed = await ctx.llm.listModels('modelscope');
    assert.deepEqual(listed.map(row => row.id), models.map(row => row.id));
    const exact = await ctx.llm.resolveModelInfo('modelscope', model.id);
    const unknown = await ctx.llm.resolveModelInfo('modelscope', untyped.id);
    for (const row of [...listed, exact, unknown]) {
      assert.equal(row.provider, 'modelscope');
      assert.ok(!Object.hasOwn(row, 'pricing') && !Object.hasOwn(row, 'priceDescription'));
    }
    assert.deepEqual(listed[0].inputModalities, model.input);
    assert.deepEqual(exact.inputModalities, model.input);
    assert.equal(exact.context?.contextWindow, model.contextWindow);
    assert.equal(exact.defaultMaxTokens, model.maxTokens);
    assert.equal(unknown.context?.contextWindow, untyped.contextWindow);
    const prepared = await ctx.llm.prepareCall({ provider: 'modelscope', model: model.id });
    assert.deepEqual(prepared.inputModalities, model.input);
    assert.equal(prepared.context?.contextWindow, model.contextWindow);
    assert.equal(prepared.config.maxTokens, model.maxTokens);
    const chunks = [];
    for await (const chunk of prepared.stream({ ...prepared.config,
      messages: [{ role: 'user', content: [{ type: 'text', text: 'Synthetic installed test' }] }] })) chunks.push(chunk);
    assert.equal(chunks.filter(chunk => chunk.type === 'text-delta').map(chunk => chunk.text).join(''), reply);
    assert.ok(chunks.some(chunk => chunk.type === 'finish' && chunk.reason.kind === 'stop'));
    const usage = chunks.find(chunk => chunk.type === 'usage')?.usage;
    assert.equal(usage?.totalTokens, 10);
    assert.ok(!Object.hasOwn(usage, 'reportedCost'));
    if (requireRouteMetadata || usage.route !== undefined) {
      assert.equal(usage.route?.provider, 'modelscope');
      assert.equal(usage.route?.model, model.id);
      assert.equal(usage.route?.origin, new URL(vendorBase).origin);
      assert.equal(usage.route?.contextWindow, model.contextWindow);
      assert.ok(!Object.hasOwn(usage.route, 'pricing'));
    }
    assert.deepEqual(await readFile(settingsFile), before);
    assert.equal(payloads.length, 1);
    assert.equal(payloads[0].model, model.id);
    const prompts = await checkPrompts(ctx, root, phase, payloads);
    assert.deepEqual(modelScopePatches(await readFile(settingsFile)), providerSettings);
    assert.deepEqual(listed[1].inputModalities, []);
    assert.deepEqual(unknown.inputModalities, []);
    assert.deepEqual(blocked, []);
    const result = { phase, nativeDistributionRegistration: true, noProviderSeeding: true, noResolutionHooks: true,
      nativeSettingsSaved: true, settingsDigest: hash(JSON.stringify(providerSettings)), coldReuse: phase === 'cold',
      emptyAndErrorPreserved: true, inference: 'synthetic loopback response through installed provider', requests,
      modelInfo: exact, undeclaredCallModalities: unknown.inputModalities,
      usageRoute: usage.route ?? null, prompts, blockedNetworkAttempts: blocked.length };
    process.stdout.write('GXDE_MODELSCOPE_INSTALLED_RESULT ' + JSON.stringify(result) + '\n');
  } finally {
    await host?.shutdown.shutdown(0);
    await client.destroy();
    fixture.closeAllConnections();
    await new Promise(resolve => fixture.close(resolve));
  }
}

async function run() {
  const [runtimeArg, evidence, flag, ...extra] = process.argv.slice(2);
  assert.ok(extra.length === 0 && (flag === undefined || flag === '--require-route-metadata'));
  assert.ok(isAbsolute(runtimeArg) && isAbsolute(evidence));
  const runtime = await realpath(runtimeArg);
  const manifestBytes = await readFile(join(runtime, 'gxde-host-runtime.json'));
  const manifest = JSON.parse(manifestBytes);
  const node = await realpath(join(runtime, manifest.node));
  assert.equal(await realpath(process.execPath), node, 'Use the installed Host Node');
  assert.ok(manifest.versions['gxde-plugin-modelscope'], 'The installation does not contain ModelScope');
  await mkdir(evidence, { recursive: true, mode: 0o700 });
  const owned = await mkdtemp(join(evidence, 'installed-modelscope-'));
  const home = join(owned, 'home'); await mkdir(home, { mode: 0o700 });
  const reports = [];
  for (const phase of ['write', 'cold']) {
    const result = await new Promise((resolve, reject) => {
      const process = childProcess.spawn(node, [script, '--child', phase, runtime, ...(flag ? [flag] : [])], { cwd: home,
        env: { HOME: home, DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'), PATH: '', LANG: 'C.UTF-8',
          MODELSCOPE_ACCESS_TOKEN: token, DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true' },
        stdio: ['ignore', 'pipe', 'pipe'] });
      let stdout = '', stderr = '';
      process.stdout.setEncoding('utf8').on('data', value => { stdout += value; });
      process.stderr.setEncoding('utf8').on('data', value => { stderr += value; });
      const timer = setTimeout(() => process.kill('SIGKILL'), 25_000);
      process.once('error', reject);
      process.once('close', code => {
        clearTimeout(timer);
        const marker = 'GXDE_MODELSCOPE_INSTALLED_RESULT ';
        const line = stdout.split('\n').find(line => line.startsWith(marker));
        if (code !== 0 || !line) reject(new Error(`Installed ${phase} failed (${code})\n${stderr}\n${stdout}`));
        else resolve(JSON.parse(line.slice(marker.length)));
      });
    });
    reports.push(result);
  }
  assert.equal(reports[0].settingsDigest, reports[1].settingsDigest);
  const result = { package: 'gxde-plugin-modelscope', version: manifest.versions['gxde-plugin-modelscope'],
    node: manifest.versions.node, manifestHash: hash(manifestBytes),
    modelScopeHash: hash(await readFile(createRequire(join(runtime, 'package.json')).resolve('gxde-plugin-modelscope'))),
    adapterHash: hash(await readFile(createRequire(join(runtime, 'package.json')).resolve('@deepseek-ai/dsh-llm-pi-ai'))),
    launchHash: hash(await readFile(join(runtime, 'scripts/start-host.mjs'))),
    profileHash: hash(await readFile(join(runtime, 'scripts/local-profile.mjs'))), reports };
  await writeFile(join(owned, 'results.json'), JSON.stringify(result, null, 2) + '\n', { mode: 0o600 });
  process.stdout.write(JSON.stringify(result, null, 2) + '\n');
}

if (process.argv[2] === '--child') await exercise(process.argv[3], process.argv[4], process.argv[5] === '--require-route-metadata');
else await run();
