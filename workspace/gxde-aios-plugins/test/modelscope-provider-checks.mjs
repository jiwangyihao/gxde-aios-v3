#!/usr/bin/env node
// Synthetic wire tests against the real registered DSH implementation. No vendor
// inference is sent, no personal profile is read, and no credentials are persisted.
// Usage: <host-node> modelscope-provider-checks.mjs <installed-host> <private-output> [<built-provider-package>]
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire, registerHooks } from 'node:module';
import { isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const vendorBase = 'https://api-inference.modelscope.cn/v1';
const ns = 'gxde-modelscope';
const syntheticToken = 'synthetic-modelscope-test-not-a-vendor-token';
const configured = { id: 'synthetic-owner/retained-chat', name: 'Synthetic retained model', contextWindow: 4096, maxTokens: 512, input: ['text'] };
const digest = value => createHash('sha256').update(value).digest('hex');
const script = fileURLToPath(import.meta.url);

async function child(phase, hostRoot, packageRoot) {
  assert.equal(process.version, 'v24.12.0');
  const anchor = pathToFileURL(join(hostRoot, 'package.json')).href;
  // Only this test process redirects package resolution to a read-only installed
  // ecosystem. Product files and installed node_modules are never modified.
  registerHooks({ resolve(specifier, context, next) {
    if (specifier === 'gxde-plugin-modelscope') return next(pathToFileURL(join(packageRoot, 'dist/index.js')).href, context);
    if (specifier.startsWith('@') || specifier.startsWith('gxde-') || specifier === 'dsh-go-bridge' || specifier === 'ds-harness-remote') {
      return next(specifier, { ...context, parentURL: anchor });
    }
    return next(specifier, context);
  } });
  const { contextHome, startContextHost } = await import('./context-host.mjs');
  const root = await contextHome(phase === 'write' ? 'restartable' : 'reopen');
  const { prepareProfile } = await import('@deepseek-ai/dsh/profile-boot');
  const { loadOverlayPatches } = await import('@deepseek-ai/dsh-app-boot');
  const profile = prepareProfile('web');
  const layer = loadOverlayPatches('dsh', join(packageRoot, 'cordis.patch.yml'));
  assert.equal(layer.flatMap(patch => patch.insert ?? []).filter(row => row.id === ns).length, 1);
  if (phase === 'write') {
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...layer]), { mode: 0o600 });
  }
  let mode = 'nonempty';
  const requests = [];
  const fixture = createServer(async (request, response) => {
    let text = '';
    for await (const part of request) text += part;
    requests.push({ path: request.url, method: request.method, authorization: request.headers.authorization,
      headers: request.headers, body: text ? JSON.parse(text) : undefined });
    if (request.url === '/v1/models') {
      if (mode === 'http-error') { response.writeHead(503).end('Synthetic upstream failure'); return; }
      if (mode === 'redirect') { response.writeHead(302, { location: 'https://invalid.example/credential-sink' }).end(); return; }
      if (mode === 'disconnect') { response.destroy(); return; }
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(mode === 'malformed' ? '{"data":{}}'
        : JSON.stringify({ object: 'list', data: mode === 'empty' ? [] : [{ id: 'synthetic-owner/discovered-chat' }, { id: 'synthetic-owner/discovered-chat' }] }));
      return;
    }
    assert.equal(request.url, '/v1/chat/completions');
    assert.equal(request.headers.authorization, `Bearer ${syntheticToken}`);
    assert.equal(JSON.parse(text).model, configured.id);
    response.writeHead(200, { 'content-type': 'text/event-stream' });
    for (const value of [
      { id: 'synthetic-completion', object: 'chat.completion.chunk', choices: [{ index: 0, delta: { role: 'assistant', content: 'Synthetic ModelScope transport reply' }, finish_reason: null }] },
      { id: 'synthetic-completion', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }], usage: { prompt_tokens: 8, completion_tokens: 2, total_tokens: 10 } },
    ]) response.write(`data: ${JSON.stringify(value)}\n\n`);
    response.end('data: [DONE]\n\n');
  });
  fixture.listen(0, '127.0.0.1');
  await once(fixture, 'listening');
  const origin = `http://127.0.0.1:${fixture.address().port}`;
  const bin = join(root.home, 'empty-bin');
  if (phase === 'write') await mkdir(bin, { mode: 0o700 });
  process.env.PATH = bin;
  let host;
  const transcript = [];
  try {
    host = await startContextHost({ ...root, allowedOrigins: [origin],
      allowChild: (kind, program, _args, options) => kind === 'spawnSync' && program === 'systemd-run' && options?.env?.PATH === bin,
    });
    const { ctx } = host;
    const fencedFetch = globalThis.fetch;
    globalThis.fetch = async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      if (url.origin === new URL(vendorBase).origin) {
        assert.ok(['/v1/models', '/v1/chat/completions'].includes(url.pathname));
        transcript.push({ url: request.url, method: request.method });
        return fencedFetch(new Request(origin + url.pathname + url.search, request));
      }
      return fencedFetch(request);
    };
    const descriptor = () => ctx.settings.describe().find(row => row.ns === ns);
    const storedBytes = () => readFile(profile.patchPath);
    const saved = () => descriptor().value.providers.modelscope.models;
    const directory = ctx.llm.listConfigurableProviders().find(row => row.provider === 'modelscope');
    assert.deepEqual(directory, {
      provider: 'modelscope', displayName: 'ModelScope', settingsNs: ns, settingsPath: ['providers', 'modelscope'],
      declared: false, defaultBaseURL: vendorBase, nativeAuth: { env: ['MODELSCOPE_ACCESS_TOKEN'], oauth: false },
    });
    assert.ok(ctx.llm.listProviders().some(row => row.id === 'modelscope' && row.name === 'ModelScope'));
    if (phase === 'write') {
      assert.deepEqual(saved(), []);
      // Host-local owner operation through the genuine Settings/configEditor
      // contract. A web login cookie alone is NOT this settings authority.
      await ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [configured] }], descriptor().revision);
    }
    assert.deepEqual(saved(), [configured]);
    const baseline = await storedBytes();
    const baselineRevision = descriptor().revision;
    const discovery = () => ctx.llm.discoverModels(ns, { provider: 'modelscope' });
    mode = 'nonempty';
    assert.deepEqual(await discovery(), [{ id: 'synthetic-owner/discovered-chat' }]);
    assert.deepEqual(saved(), [configured]);
    mode = 'empty';
    assert.deepEqual(await discovery(), []);
    for (mode of ['http-error', 'malformed', 'disconnect', 'redirect']) {
      await assert.rejects(discovery, error => error.code === 'DISCOVERY_FAILED');
      assert.deepEqual(await storedBytes(), baseline);
    }
    const countBeforeInvalid = requests.length;
    await assert.rejects(() => ctx.llm.discoverModels(ns, { provider: 'modelscope', baseURL: origin }), /official/);
    await assert.rejects(() => ctx.llm.discoverModels(ns, { provider: 'renamed-generic' }), /official/);
    assert.equal(requests.length, countBeforeInvalid);
    mode = 'nonempty';
    const aborted = new AbortController(); aborted.abort();
    await assert.rejects(() => ctx.llm.discoverModels(ns, { provider: 'modelscope' }, aborted.signal), error => error.code === 'ABORTED');
    // This is the Host bootstrap principal, not an ordinary account login. Its
    // native controller must reject destructive empty adoption on validation.
    const emptyAdoption = await host.rpcFrame('settings/mutate', { ns, ops: [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [] }], expectedRevision: baselineRevision });
    assert.equal(emptyAdoption.result.ok, false);
    assert.equal(emptyAdoption.result.error.code, 'settings/rejected');
    for (const emptyWrite of [
      () => ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [] }], baselineRevision),
      () => ctx.settings.update(ns, { providers: { modelscope: { models: [] } } }, baselineRevision),
      () => ctx.settings.replace(ns, { providers: {} }, baselineRevision),
    ]) {
      await assert.rejects(emptyWrite, /empty ModelScope catalog/);
      assert.deepEqual(saved(), [configured]);
      assert.deepEqual(await storedBytes(), baseline);
    }
    await assert.rejects(() => ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'baseURL'], value: origin }], baselineRevision), /official/);
    await assert.rejects(() => ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [{ id: configured.id }] }], baselineRevision));
    await assert.rejects(() => ctx.settings.mutate(ns, [{ op: 'set', path: ['providers', 'modelscope', 'models'], value: [configured] }], baselineRevision - 1), error => error.code === 'SETTINGS_CONFLICT');
    assert.equal(descriptor().revision, baselineRevision);
    assert.deepEqual(await storedBytes(), baseline);
    assert.ok((await ctx.llm.listModels('modelscope')).some(row => row.id === configured.id));
    const chunks = [];
    for await (const chunk of ctx.llm.stream({ provider: 'modelscope', model: configured.id,
      messages: [{ role: 'user', content: [{ type: 'text', text: 'Synthetic test request' }] }], maxTokens: 16 })) chunks.push(chunk);
    assert.equal(chunks.filter(chunk => chunk.type === 'text-delta').map(chunk => chunk.text).join(''), 'Synthetic ModelScope transport reply');
    assert.ok(chunks.some(chunk => chunk.type === 'finish' && chunk.reason.kind === 'stop'));
    const { attributionHeaders } = await import('@deepseek-ai/dsh-llm');
    for (const request of requests) {
      for (const [key, value] of Object.entries(attributionHeaders())) assert.equal(request.headers[key.toLowerCase()], value);
      if (request.path === '/v1/models') assert.equal(request.authorization, undefined);
    }
    assert.deepEqual(await storedBytes(), baseline);
    assert.equal(host.network.blocked, 0);
    const report = { phase, implementation: 'genuine DSH ModelScope provider', transport: 'synthetic loopback interception; NOT vendor inference',
      directory, registration: 'native llm', settingsAuthority: 'native host-local owner and Host bootstrap principal; NOT an ordinary-login authorization test', emptyAdoptionRejection: emptyAdoption.result.error.code,
      settingsDigest: digest(baseline), configuredModel: configured.id, preservedAfterEmptyAndErrors: true,
      nonemptyInferenceAfterPreservation: true, coldRestart: phase === 'cold',
      attributionVerified: true, noCatalogCredentials: true, requests: transcript };
    process.stdout.write('GXDE_MODELSCOPE_RESULT ' + JSON.stringify(report) + '\n');
  } finally {
    await host?.close();
    fixture.closeAllConnections();
    await new Promise(resolve => fixture.close(resolve));
  }
}

async function run() {
  const [hostArg, outputArg, packageArg] = process.argv.slice(2);
  assert.ok(hostArg && outputArg && isAbsolute(hostArg) && isAbsolute(outputArg));
  const hostRoot = await realpath(hostArg);
  const manifest = JSON.parse(await readFile(join(hostRoot, 'gxde-host-runtime.json')));
  const node = await realpath(join(hostRoot, manifest.node));
  assert.equal(await realpath(process.execPath), node, 'Run with the installed Host Node');
  const packageRoot = packageArg ? await realpath(packageArg)
    : resolve(createRequire(join(hostRoot, 'package.json')).resolve('gxde-plugin-modelscope/package.json'), '..');
  const packageMetadata = JSON.parse(await readFile(join(packageRoot, 'package.json')));
  assert.equal(packageMetadata.name, 'gxde-plugin-modelscope');
  await mkdir(outputArg, { recursive: true, mode: 0o700 });
  const owned = await mkdtemp(join(outputArg, 'synthetic-modelscope-'));
  const home = join(owned, 'home'); await mkdir(home, { mode: 0o700 });
  const environment = { HOME: home, DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    PATH: '', LANG: 'C.UTF-8', MODELSCOPE_ACCESS_TOKEN: syntheticToken,
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true' };
  const reports = [];
  for (const phase of ['write', 'cold']) {
    const result = await new Promise((resolve, reject) => {
      const process = spawn(node, [script, '--child', phase, hostRoot, packageRoot], { cwd: home, env: environment, stdio: ['ignore', 'pipe', 'pipe'] });
      let stdout = '', stderr = '';
      process.stdout.setEncoding('utf8').on('data', value => { stdout += value; });
      process.stderr.setEncoding('utf8').on('data', value => { stderr += value; });
      const timer = setTimeout(() => process.kill('SIGKILL'), 25_000);
      process.once('error', reject);
      process.once('close', code => {
        clearTimeout(timer);
        const line = stdout.split('\n').find(line => line.startsWith('GXDE_MODELSCOPE_RESULT '));
        if (code !== 0 || !line) reject(new Error(`Synthetic ${phase} failed (${code})\n${stderr}\n${stdout}`));
        else resolve(JSON.parse(line.slice('GXDE_MODELSCOPE_RESULT '.length)));
      });
    });
    reports.push(result);
  }
  assert.equal(reports[0].settingsDigest, reports[1].settingsDigest);
  const result = { package: packageMetadata.name, version: packageMetadata.version, node: manifest.versions.node,
    sourceHash: digest(await readFile(join(packageRoot, 'dist/index.js'))), reports };
  await writeFile(join(owned, 'results.json'), JSON.stringify(result, null, 2) + '\n', { mode: 0o600 });
  process.stdout.write(JSON.stringify(result, null, 2) + '\n');
}

if (process.argv[2] === '--child') await child(process.argv[3], process.argv[4], process.argv[5]);
else await run();
