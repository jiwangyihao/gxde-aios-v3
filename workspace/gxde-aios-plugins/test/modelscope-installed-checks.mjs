#!/usr/bin/env node
// Distribution regression, distinct from modelscope-provider-checks.mjs:
// no resolver hooks, provider imports, provider-row inserts, or profile seeding.
// Usage: <installed-node> modelscope-installed-checks.mjs <installed-host> <private-output> [--require-route-metadata]
import assert from 'node:assert/strict';
import childProcess from 'node:child_process';
import { createHash } from 'node:crypto';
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

async function exercise(phase, runtime, requireRouteMetadata) {
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const bin = join(root.home, 'empty-bin');
  if (phase === 'write') await mkdir(bin, { mode: 0o700 });
  process.env.PATH = bin;
  const requests = [];
  let mode = 'nonempty';
  const fixture = createServer(async (request, response) => {
    let body = '';
    for await (const part of request) body += part;
    if (request.url === '/v1/models') {
      assert.equal(request.headers.authorization, undefined);
      if (mode === 'error') { response.writeHead(503).end('Synthetic catalog failure'); return; }
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ object: 'list', data: mode === 'empty' ? [] : [{ id: model.id }] }));
      return;
    }
    assert.equal(request.url, '/v1/chat/completions');
    assert.equal(request.method, 'POST');
    assert.equal(request.headers.authorization, `Bearer ${token}`);
    const payload = JSON.parse(body);
    assert.equal(payload.model, model.id);
    assert.equal(payload.max_tokens, model.maxTokens);
    response.writeHead(200, { 'content-type': 'text/event-stream' });
    for (const event of [
      { id: 'synthetic-installed-chat', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { role: 'assistant', content: 'Synthetic installed transport reply' }, finish_reason: null }] },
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
    assert.equal(new URL(options.origin).origin, new URL(vendorBase).origin);
    assert.ok((options.method === 'GET' && options.path === '/v1/models')
      || (options.method === 'POST' && options.path === '/v1/chat/completions'));
    requests.push({ origin: String(options.origin), path: options.path, method: options.method });
    return client.dispatch({ ...options, origin: fixtureOrigin }, handler);
  } });
  const connect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function (...args) {
    const value = Array.isArray(args[0]) ? args[0][0] : args[0];
    const options = value && typeof value === 'object' ? value : { port: value, host: args[1] };
    assert.ok(!options.path && options.host === '127.0.0.1' && Number(options.port) === port,
      'Only the test-owned HTTP receiver may be contacted');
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
      'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser'].map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } },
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
    const discover = () => ctx.llm.discoverModels(ns, { provider: 'modelscope' });
    assert.deepEqual(await discover(), [{ id: model.id }]);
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
    for (const row of [listed[1], unknown]) {
      if (!requireRouteMetadata && row.inputModalities !== undefined) assert.deepEqual(row.inputModalities, []);
      else assert.ok(!Object.hasOwn(row, 'inputModalities'));
    }
    const prepared = await ctx.llm.prepareCall({ provider: 'modelscope', model: model.id });
    assert.deepEqual(prepared.inputModalities, model.input);
    assert.equal(prepared.context?.contextWindow, model.contextWindow);
    assert.equal(prepared.config.maxTokens, model.maxTokens);
    const chunks = [];
    for await (const chunk of prepared.stream({ ...prepared.config,
      messages: [{ role: 'user', content: [{ type: 'text', text: 'Synthetic installed test' }] }] })) chunks.push(chunk);
    assert.equal(chunks.filter(chunk => chunk.type === 'text-delta').map(chunk => chunk.text).join(''), 'Synthetic installed transport reply');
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
    const result = { phase, nativeDistributionRegistration: true, noProviderSeeding: true, noResolutionHooks: true,
      nativeSettingsSaved: true, settingsDigest: hash(before), coldReuse: phase === 'cold',
      emptyAndErrorPreserved: true, inference: 'synthetic loopback response through installed provider', requests,
      modelInfo: exact, omittedInputModalities: unknown.inputModalities ?? null,
      usageRoute: usage.route ?? null };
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
