// F078: real official discovery, Settings/CAS, native consumers and a separate-process cold reopen.
// Usage: <installed-node> catalog-metadata-host.mjs <installed-host> <catalog-module|installed> <private-evidence> [qt-actor]
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import net from 'node:net';
import dns from 'node:dns';
import { createRequire, syncBuiltinESMExports } from 'node:module';
import { join, resolve } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';

const saveOnly = process.argv.includes('--save-only');
const windowActor = process.argv.includes('--window');
const [hostPath, controllerPath, evidencePath, qtActor] = process.argv.slice(2).filter(value => value !== '--save-only' && value !== '--window')
  .map((value, index) => index === 1 && value === 'installed' ? value : resolve(value));
assert.ok(hostPath && controllerPath && evidencePath);
assert.ok(!windowActor || qtActor);
const provider = 'catalog-owned', guard = 'catalog-guard', absent = 'openai', empty = 'anthropic';
const rich = 'catalog-rich', bare = 'catalog-id-only';
const paired = 'catalog-quote-pair', quoteA = 'new-quote-a', quoteB = 'new-quote-b';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const version = ({ provider, subject, revision, snapshot, discoveryTokens }) => ({ provider, subject, revision, snapshot,
  ...(discoveryTokens === undefined ? {} : { discoveryTokens }) });
const privateKeys = ['HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'];

if (!process.env.GXDE_CATALOG_PHASE) {
  await mkdir(evidencePath, { recursive: true, mode: 0o700 });
  const home = await mkdtemp(join(evidencePath, 'catalog-home-'));
  const paths = { HOME: home, DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    XDG_CONFIG_HOME: join(home, 'config'), XDG_CACHE_HOME: join(home, 'cache'), XDG_DATA_HOME: join(home, 'data'),
    XDG_STATE_HOME: join(home, 'state'), XDG_RUNTIME_DIR: join(home, 'runtime'), TMPDIR: join(home, 'tmp') };
  for (const path of Object.values(paths)) await mkdir(path, { recursive: true, mode: 0o700 });
  const phases = [];
  for (const phase of ['warm', 'cold']) {
    const child = spawn(process.execPath, [fileURLToPath(import.meta.url), hostPath, controllerPath, evidencePath,
      ...(qtActor ? [qtActor] : []), ...(saveOnly ? ['--save-only'] : []), ...(windowActor ? ['--window'] : [])], {
      cwd: home, env: { ...paths, PATH: '/usr/bin:/bin', LANG: 'C.UTF-8', GXDE_CATALOG_PHASE: phase,
        OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', CHOKIDAR_USEPOLLING: 'true' },
      stdio: ['ignore', 'pipe', 'pipe', 'ipc'],
    });
    const timer = setTimeout(() => child.kill('SIGKILL'), windowActor && phase === 'warm' ? 95000 : 45000);
    let report, logs = '';
    child.on('message', value => { report = value; });
    for (const stream of [child.stdout, child.stderr]) stream.on('data', value => { logs = (logs + value).slice(-24000); });
    const [code, signal] = await once(child, 'exit');
    clearTimeout(timer);
    await writeFile(join(evidencePath, `catalog-${phase}.log`), logs, { mode: 0o600 });
    assert.equal(code, 0, `catalog ${phase} failed (${signal ?? 'exit'}); see private phase log`);
    assert.equal(report?.ok, true);
    phases.push(report);
  }
  assert.notEqual(phases[0].pid, phases[1].pid);
  assert.deepEqual(phases[0].models, phases[1].models);
  assert.deepEqual(phases[0].mixedDiscovery, phases[1].mixedDiscovery);
  const scope = saveOnly ? 'authorized-save-cas-cold-consumer' : 'full-catalog';
  await writeFile(join(evidencePath, 'catalog-result.json'), JSON.stringify({ ok: true, scope, phases }, null, 2) + '\n', { mode: 0o600 });
  console.log((saveOnly ? 'F078_SAVE_CAS_PASS ' : 'F078_CATALOG_PASS ') + JSON.stringify({ scope,
    phases: phases.map(({ phase, assertions, nativeConsumer, mixedDiscovery, qt }) => ({ phase, assertions, nativeConsumer, mixedDiscovery, qt })), separateProcesses: true }));
} else {
  process.umask(0o077);
  const phase = process.env.GXDE_CATALOG_PHASE, home = process.env.HOME;
  assert.ok(home.startsWith(evidencePath + '/') && process.cwd() === home);
  for (const key of privateKeys) assert.ok(process.env[key]?.startsWith(home));
  let networkAttempts = 0, firstBlocked;
  const allowed = new Set(), originalFetch = globalThis.fetch, originalConnect = net.Socket.prototype.connect;
  const denyNetwork = kind => {
    networkAttempts++;
    const error = new Error('Catalog fixture blocked a non-fixture network operation');
    firstBlocked ??= kind + ':' + (error.stack?.match(/\/node_modules\/((?:@[^/]+\/)?[^/]+)\//)?.[1] ?? 'unknown');
    throw error;
  };
  globalThis.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input);
    if (!allowed.has(url.origin)) denyNetwork('fetch');
    return originalFetch(input, init);
  };
  net.Socket.prototype.connect = function (...args) {
    const option = Array.isArray(args[0]) ? args[0][0] : args[0];
    const { host, port, path } = typeof option === 'object' && option !== null ? option : { host: args[1], port: option };
    if (path ? !path.startsWith(home + '/') : host !== '127.0.0.1' || !allowed.has('http://127.0.0.1:' + port)) denyNetwork('socket');
    return originalConnect.apply(this, args);
  };
  for (const resolver of [dns, dns.promises]) {
    const lookup = resolver.lookup;
    resolver.lookup = function (host, ...args) { if (host !== '127.0.0.1') denyNetwork('dns'); return lookup.call(this, host, ...args); };
  }
  syncBuiltinESMExports();
  const installed = createRequire(join(hostPath, 'package.json'));
  const load = specifier => import(pathToFileURL(installed.resolve(specifier)).href);
  const { prepareProfile } = await load('@deepseek-ai/dsh/profile-boot');
  const { startHost } = await import(pathToFileURL(join(hostPath, 'scripts/start-host.mjs')).href);
  let host, server, listMode = 'rich', collectionRequests = 0, otherRequests = 0, modelRequests = 0, stage = 'prepare';
  const assertions = [], report = { phase, pid: process.pid, node: process.version, assertions, qt: false };
  const configFile = join(home, 'owned-catalog-fixture.json');
  let fixture;
  const secret = 'synthetic-' + randomUUID();
  process.env.GXDE_CATALOG_SYNTHETIC = secret;
  try {
    if (phase === 'warm') {
      server = createServer((request, response) => {
        request.resume();
        if (request.method !== 'GET' || !['/v1/models', '/pair/v1/models'].includes(request.url) || request.headers.cookie
          || request.headers.authorization !== 'Bearer ' + secret) {
          otherRequests++; response.writeHead(405).end(); return;
        }
        collectionRequests++;
        if (request.url === '/pair/v1/models') {
          const rows = [{ id: quoteA, name: 'New quote A', context_length: 8192, max_output_tokens: 128,
            pricing: { currency: 'CAD', perTokens: 1000, input: 1, output: 2 } },
          { id: quoteB, name: 'New quote B', context_length: 16384, max_output_tokens: 256,
            pricing: { currency: 'CAD', perTokens: 1000, input: 3, output: 4 } }];
          response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ data: rows }));
          return;
        }
        if (listMode === 'malformed') { response.writeHead(200, { 'content-type': 'application/json' }).end('{"data":null}'); return; }
        if (listMode === 'error') { response.writeHead(503).end(); return; }
        const rows = listMode === 'empty' ? [] : [{ id: rich, display_name: 'Owned rich model', context_length: 73531,
          max_output_tokens: 917, input: ['text', 'image'], price_description: 'Synthetic tariff, not a charge',
          pricing: { currency: 'CAD', perTokens: 1000, input: 0, output: 0.125, cachedRead: 0, cachedWrite: 0.025 } }, { id: bare }];
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ data: rows }));
      });
      server.listen(0, '127.0.0.1'); await once(server, 'listening');
      const endpoint = 'http://127.0.0.1:' + server.address().port + '/v1';
      allowed.add(new URL(endpoint).origin);
      fixture = { endpoint, guard: { api: 'openai-completions', baseURL: endpoint, apiKeyEnv: 'GXDE_CATALOG_GUARD',
        models: [{ id: rich, contextWindow: 12000, maxTokens: 73 }], headers: { 'x-owned-guard': 'unchanged' } } };
      await writeFile(configFile, JSON.stringify(fixture), { mode: 0o600, flag: 'wx' });
      const prepared = prepareProfile('web');
      const disabled = ['llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
        'session-title-llm', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics', 'workspace-changes',
        'ui-deliverables', 'ds-harness-remote', 'gxde-plugin-remote-companion'];
      await writeFile(prepared.patchPath, JSON.stringify([...prepared.patches, ...disabled.map(id => ({ id, disabled: true })),
        { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
        { id: 'llm-pi-ai', config: { providers: {
          [provider]: { api: 'openai-completions', baseURL: endpoint, apiKeyEnv: 'GXDE_CATALOG_SYNTHETIC', models: [{ id: 'configured-guard' }],
            headers: { 'x-owned-target': 'unchanged' } }, [guard]: fixture.guard, [absent]: { api: 'openai-completions' },
          [empty]: { models: [] },
          [paired]: { api: 'openai-completions', baseURL: new URL('/pair/v1', endpoint).href,
            apiKeyEnv: 'GXDE_CATALOG_SYNTHETIC', models: [{ id: 'pair-configured-guard' }] },
        } } },
        ...(controllerPath === 'installed' ? [] : [{ insert: [{ id: 'catalog-metadata-test', name: controllerPath }] }]),
      ]), { mode: 0o600 });
    } else fixture = JSON.parse(await readFile(configFile, 'utf8'));
    stage = 'official-host';
    host = await startHost({ args: ['--port', '0'] });
    const { ctx } = host;
    assert.ok(ctx.catalogMetadata, 'The real catalog production service must be registered');
    ctx.on('llm/stream', (_request, next) => { modelRequests++; return next(); }, { prepend: true });
    const url = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
    allowed.add(url.origin);
    const login = await fetch(url, { redirect: 'manual' });
    const cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
    assert.ok([302, 303].includes(login.status) && cookie); await login.body?.cancel();
    async function frame(method, args = {}) {
      const rpcId = randomUUID();
      const response = await fetch(new URL('/api/' + method, url.origin), { method: 'POST',
        headers: { cookie, 'content-type': 'application/json' }, signal: AbortSignal.timeout(12000),
        body: JSON.stringify({ type: 'client-request', rpcId, method, payload: { args } }) });
      assert.equal(response.status, 200);
      const message = await response.json(); assert.equal(message.rpcId, rpcId);
      assert.ok(!JSON.stringify(message).includes(secret), 'Synthetic credential must never enter catalog replies');
      return message.result;
    }
    async function rpc(method, args = {}) {
      const result = await frame(method, args);
      assert.equal(result.ok, true, 'RPC rejected: ' + method + ' ' + result.error?.code);
      return result.value;
    }
    const read = () => rpc('catalogMetadata/read', { request: { provider } });
    const write = (view, rows) => rpc('catalogMetadata/save', { request: { ...version(view), models: rows } });
    const bytes = () => readFile(ctx.settings.documentPath);
    const raw = () => structuredClone(ctx.configEditor.entries().find(entry => entry.options.id === 'llm-pi-ai').options.config.providers);
    const otherConfig = () => digest(JSON.stringify(ctx.configEditor.entries().filter(entry => entry.options.id !== 'llm-pi-ai')
      .map(entry => [entry.options.id, entry.options.config])));
    const untouchedNamespaces = otherConfig();
    async function refused(request, expected) {
      const before = await bytes();
      const result = await frame('catalogMetadata/save', { request });
      assert.equal(result.ok, false); if (expected) assert.equal(result.error.code, expected);
      assert.equal(digest(await bytes()), digest(before));
      assertions.push(expected ?? 'invalid-without-write');
    }
    async function consumer(rows) {
      const catalog = await rpc('session/modelCatalog');
      const group = catalog.groups.find(group => group.id === provider);
      assert.ok(group && group.models.some(model => model.id === rich) && group.models.some(model => model.id === bare));
      const resolved = await ctx.llm.resolveModelInfo(provider, rich);
      assert.equal(resolved.context.contextWindow, 73531);
      assert.equal(resolved.defaultMaxTokens, 917);
      assert.equal(resolved.priceDescription, 'Synthetic tariff, not a charge');
      assert.deepEqual(resolved.inputModalities, ['text', 'image']);
      assert.equal(resolved.pricing.currency, 'CAD');
      assert.equal(resolved.pricing.input, 0);
      assert.equal(resolved.pricing.perTokens, 1000);
      assert.deepEqual(resolved.pricing, rows[0].pricing);
      const unknown = await ctx.llm.resolveModelInfo(provider, bare);
      assert.equal(unknown.pricing, undefined);
      assert.equal(unknown.priceDescription, undefined);
      assert.equal(unknown.defaultMaxTokens, undefined);
      const guarded = await ctx.llm.resolveModelInfo(guard, rich);
      assert.equal(guarded.context.contextWindow, 12000);
      assert.equal(guarded.defaultMaxTokens, 73);
      assert.equal(guarded.pricing, undefined);
      assert.equal(guarded.priceDescription, undefined);
      assert.deepEqual(raw()[guard], fixture.guard);
      assert.equal(raw()[provider].apiKeyEnv, 'GXDE_CATALOG_SYNTHETIC');
      assert.deepEqual(raw()[provider].headers, { 'x-owned-target': 'unchanged' });
      assert.equal(otherConfig(), untouchedNamespaces);
      assert.equal(networkAttempts, 0);
      assert.equal(modelRequests, 0);
      return { sessionModelCatalog: true, resolvedCapacity: 73531, outputCap: 917, priceDescription: true,
        fullPricing: true, unknownPricing: true, sameIdOtherProviderUnchanged: true, modelRequests: 0 };
    }
    async function pairedConsumer(expected) {
      const view = await rpc('catalogMetadata/read', { request: { provider: paired } });
      assert.deepEqual(view.models, expected);
      const [a, b] = await Promise.all([quoteA, quoteB].map(id => ctx.llm.resolveModelInfo(paired, id)));
      assert.deepEqual(a.pricing, expected[0].pricing);
      assert.deepEqual(b.pricing, expected[1].pricing);
      assert.equal(a.pricing.source, 'custom');
      assert.equal(b.pricing.source, 'provider');
      return { modifiedSource: a.pricing.source, modifiedRevision: a.pricing.revision,
        untouchedSource: b.pricing.source, untouchedRevision: b.pricing.revision };
    }
    stage = 'read';
    const first = await read();
    const directory = (await rpc('catalogMetadata/list')).providers;
    for (const id of [provider, guard, absent, empty, paired]) assert.ok(directory.some(row => row.provider === id));
    assert.ok(!directory.some(row => row.provider === 'google'), 'An unconfigured shipped provider is not activated by catalog reads');
    assertions.push('configured-directory-without-model-row-filter');
    if (phase === 'warm') {
      const absentView = await rpc('catalogMetadata/read', { request: { provider: absent } });
      assert.equal(absentView.modelsPresent, false); assert.deepEqual(absentView.models, []); assertions.push('absent-not-empty');
      const emptyView = await rpc('catalogMetadata/read', { request: { provider: empty } });
      assert.equal(emptyView.modelsPresent, true); assert.deepEqual(emptyView.models, []);
      assertions.push('configured-empty-directory-selectable');
      stage = saveOnly ? 'manual-metadata' : 'discovery';
      const beforeDiscovery = await bytes();
      const discovered = saveOnly ? { ...first, models: [{ id: rich, name: 'Owned rich model', contextWindow: 73531,
        maxTokens: 917, input: ['text', 'image'], priceDescription: 'Synthetic tariff, not a charge',
        pricing: { currency: 'CAD', perTokens: 1000, input: 0, output: 0.125, cachedRead: 0, cachedWrite: 0.025,
          origin: new URL(fixture.endpoint).origin, source: 'custom', revision: randomUUID() } }, { id: bare }] }
        : await rpc('catalogMetadata/discover', { request: version(first) });
      if (!saveOnly) assert.equal(digest(await bytes()), digest(beforeDiscovery));
      assert.deepEqual(discovered.models[1], { id: bare });
      const richRow = discovered.models[0];
      assert.equal(richRow.name, 'Owned rich model'); assert.equal(richRow.contextWindow, 73531); assert.equal(richRow.maxTokens, 917);
      assert.deepEqual(richRow.input, ['text', 'image']); assert.equal(richRow.priceDescription, 'Synthetic tariff, not a charge');
      assert.equal(richRow.pricing.currency, 'CAD'); assert.equal(richRow.pricing.origin, new URL(fixture.endpoint).origin);
      assert.equal(richRow.pricing.source, saveOnly ? 'custom' : 'provider'); assert.ok(richRow.pricing.revision);
      assertions.push(saveOnly ? 'explicit-rich-and-id-only-input' : 'rich-and-id-only-discovery-no-write');
      stage = 'authorized-save';
      let saved = await write(discovered, discovered.models);
      if (saveOnly) {
        assert.notEqual(saved.models[0].pricing.revision, richRow.pricing.revision);
        assert.match(saved.models[0].pricing.revision, /^[0-9a-f-]{36}$/);
        richRow.pricing.revision = saved.models[0].pricing.revision;
      }
      assert.deepEqual(saved.models, discovered.models); assert.ok(saved.revision > first.revision);
      assert.deepEqual((await read()).models, saved.models); assertions.push('authorized-durable-save');
      stage = 'quote-provenance';
      const editedQuote = structuredClone(saved.models);
      editedQuote[0].pricing.output = 0.25;
      const custom = await write({ ...saved, discoveryTokens: discovered.discoveryTokens }, editedQuote);
      assert.equal(custom.models[0].pricing.source, 'custom');
      assert.match(custom.models[0].pricing.revision, /^[0-9a-f-]{36}$/);
      assert.notEqual(custom.models[0].pricing.revision, richRow.pricing.revision);
      const unchangedQuote = await write(custom, custom.models);
      assert.deepEqual(unchangedQuote.models, custom.models);
      if (saveOnly) {
        saved = await write(unchangedQuote, discovered.models);
        assert.notEqual(saved.models[0].pricing.revision, richRow.pricing.revision);
        richRow.pricing.revision = saved.models[0].pricing.revision;
      } else {
        const refreshed = await rpc('catalogMetadata/discover', { request: version(unchangedQuote) });
        saved = await write(refreshed, refreshed.models);
      }
      assert.deepEqual(saved.models, discovered.models);
      assertions.push(saveOnly ? 'custom-uuid-no-revision-reuse' : 'provider-proof-and-custom-uuid-no-revision-reuse');
      stage = 'reject-subject';
      const other = ctx.connection.createPeer({ principal: { kind: 'owner' } });
      const denied = ctx.connection.createPeer({ principal: { kind: 'share-viewer', shareId: 'catalog-owned-share',
        actor: { providerId: 'synthetic', tenantId: 'synthetic', subjectId: 'synthetic-reader' } } });
      for (const [peer, code] of [[other, 'catalog/subject-changed'], [denied, 'remote-access/denied']]) {
        const before = await bytes();
        if (peer === denied) {
          for (const method of ['list', 'read']) {
            await assert.rejects(ctx.typertGateway.invoke({ namespace: 'catalogMetadata', method,
              args: method === 'read' ? { request: { provider } } : {}, peer, signal: AbortSignal.timeout(5000) }),
            error => error.code === 'remote-access/denied');
          }
          assertions.push('restricted-authenticated-share-peer-read-denied');
        }
        await assert.rejects(ctx.typertGateway.invoke({ namespace: 'catalogMetadata', method: 'save',
          args: { request: { ...version(saved), models: [{ id: 'should-not-write' }] } }, peer, signal: AbortSignal.timeout(5000) }), error => error.code === code);
        assert.equal(digest(await bytes()), digest(before)); assertions.push(code);
        await peer.dispose();
      }
      // An actual DSH reader grant is not a management grant, even if it admits the catalog method.
      const reader = ctx.connection.createPeer({ principal: { kind: 'catalog-test-reader' } });
      const releaseReader = ctx.remoteAccess.registerPolicy('catalog-test-reader', { bindings: () => [{
        resource: { kind: 'global' }, role: { name: 'catalog-test-reader', resource: 'global',
          actions: ['catalogMetadata/read', 'catalogMetadata/save', 'settings/describe'] },
      }] });
      try {
        const invoke = (method, request) => ctx.typertGateway.invoke({ namespace: 'catalogMetadata', method,
          args: { request }, peer: reader, signal: AbortSignal.timeout(5000) });
        const readerView = await invoke('read', { provider });
        const before = await bytes();
        await assert.rejects(invoke('save', { ...version(readerView), models: readerView.models }),
          error => error.code === 'remote-access/denied');
        assert.equal(digest(await bytes()), digest(before));
        assertions.push('catalog-access-is-not-settings-management');
      } finally { releaseReader(); await reader.dispose(); }
      stage = 'committed-readback-revoked';
      const principal = { kind: 'catalog-test-writer' };
      const writer = ctx.connection.createPeer({ principal });
      let active = true;
      const releaseWriter = ctx.remoteAccess.registerPolicy(principal.kind, { bindings: () => active ? [{
        resource: { kind: 'global' }, role: { name: 'catalog-test-writer', resource: 'global',
          actions: ['catalogMetadata/read', 'catalogMetadata/save', 'settings/describe', 'settings/mutate'] },
      }] : [] });
      let releaseRevocation;
      try {
        const invoke = (method, request) => ctx.typertGateway.invoke({ namespace: 'catalogMetadata', method,
          args: { request }, peer: writer, signal: AbortSignal.timeout(5000) });
        const writerView = await invoke('read', { provider }), changed = structuredClone(writerView.models);
        changed[0].name = 'Committed before read permission was revoked';
        releaseRevocation = ctx.on('settings/document-updated', ns => {
          if (ns === writerView.settingsNs && active) { active = false; ctx.remoteAccess.invalidate(principal); }
        });
        await assert.rejects(invoke('save', { ...version(writerView), models: changed }),
          error => error.code === 'catalog/save-unconfirmed');
        const committed = await read();
        assert.deepEqual(committed.models, changed);
        assert.ok(committed.revision > writerView.revision);
        assertions.push('committed-write-with-revoked-readback-is-unconfirmed-not-unwritten');
        saved = await write(committed, writerView.models);
      } finally { releaseRevocation?.(); releaseWriter(); await writer.dispose(); }
      await refused({ ...version(first), models: discovered.models }, 'catalog/conflict');
      await refused({ ...version(saved), provider: guard, models: saved.models }, 'catalog/conflict');
      await refused({ ...version(saved), discoveryTokens: 1, models: saved.models }, 'catalog/invalid');
      await refused({ ...version(saved), discoveryTokens: { [rich]: 1 }, models: saved.models }, 'catalog/invalid');
      stage = 'malformed';
      for (const rows of [null, [null], [{ id: bare }, { id: bare }], [{ id: '' }], [{ id: rich, contextWindow: null }],
        [{ id: rich, input: ['unreported'] }], [{ id: rich, pricing: { currency: 'CAD', input: 1, output: 2 } }],
        [{ ...richRow, pricing: { ...richRow.pricing, perTokens: 0 } }],
        [{ ...richRow, pricing: { ...richRow.pricing, origin: 'https://wrong-source.invalid' } }],
        [{ id: rich, apiKey: secret }]]) await refused({ ...version(saved), models: rows }, 'catalog/invalid');
      await refused(version(saved), 'catalog/invalid');
      for (const field of ['name', 'input', 'compat', 'priceDescription', 'pricing']) {
        await refused({ ...version(saved), models: [{ id: rich, [field]: null }] }, 'catalog/invalid');
      }
      await refused({ ...version(saved), models: [] }, 'catalog/write-rejected'); assertions.push('native-empty-save-rejected');
      stage = 'empty-discovery';
      for (const mode of ['empty', 'malformed', 'error']) {
        listMode = mode;
        const before = await bytes();
        const result = await frame('catalogMetadata/discover', { request: version(saved) });
        if (mode === 'empty') { assert.equal(result.ok, true); assert.deepEqual(result.value.models, []); }
        else { assert.equal(result.ok, false); assert.equal(result.error.code, 'catalog/discovery-failed'); }
        assert.equal(digest(await bytes()), digest(before)); assertions.push(mode + '-discovery-preserves-catalog');
      }
      listMode = 'rich';
      stage = 'concurrent-cas';
      const a = structuredClone(saved.models), b = structuredClone(saved.models);
      a[0].name = 'Concurrent A'; b[0].name = 'Concurrent B';
      const attempts = await Promise.all([a, b].map(models => frame('catalogMetadata/save', { request: { ...version(saved), models } })));
      assert.equal(attempts.filter(result => result.ok).length, 1);
      assert.ok(['catalog/conflict', 'settings/conflict'].includes(attempts.find(result => !result.ok).error.code));
      saved = await write(await read(), discovered.models); assertions.push('atomic-concurrent-cas');
      if (qtActor) {
        stage = 'native-qt';
        const actor = spawn(qtActor, [], { env: process.env, stdio: ['pipe', 'pipe', 'pipe'] });
        actor.stdin.end(JSON.stringify({ url: String(url), provider, discover: !saveOnly }));
        let text = '', diagnostics = ''; actor.stdout.on('data', value => { text += value; });
        actor.stderr.on('data', value => { diagnostics = (diagnostics + value).slice(-4000); });
        const timer = setTimeout(() => actor.kill('SIGKILL'), windowActor ? 75000 : 12000);
        const [code] = await once(actor, 'exit'); clearTimeout(timer);
        assert.equal(code, 0, 'Native Qt actor failed: ' + diagnostics);
        assert.match(text, /F078_QT_CATALOG_PASS/); report.qt = true;
        saved = await read();
      }
      stage = 'mixed-discovered-quotes';
      const pairBefore = await rpc('catalogMetadata/read', { request: { provider: paired } });
      assert.ok(pairBefore.models.every(row => row.id !== quoteA && row.id !== quoteB));
      const pairDiscovery = await rpc('catalogMetadata/discover', { request: version(pairBefore) });
      assert.deepEqual(pairDiscovery.models.map(row => row.id), [quoteA, quoteB]);
      const editedPair = structuredClone(pairDiscovery.models);
      editedPair[0].pricing.output = 2.5;
      const pairSaved = await write(pairDiscovery, editedPair);
      assert.equal(pairSaved.models[0].pricing.source, 'custom');
      assert.match(pairSaved.models[0].pricing.revision, /^[0-9a-f-]{36}$/);
      assert.notEqual(pairSaved.models[0].pricing.revision, pairDiscovery.models[0].pricing.revision);
      assert.deepEqual(pairSaved.models[0], { ...editedPair[0], pricing: { ...editedPair[0].pricing,
        source: 'custom', revision: pairSaved.models[0].pricing.revision } });
      assert.deepEqual(pairSaved.models[1], pairDiscovery.models[1]);
      assert.equal(pairSaved.models[1].pricing.source, 'provider');
      assert.equal(pairSaved.models[1].pricing.revision, pairDiscovery.models[1].pricing.revision);
      report.mixedDiscovery = await pairedConsumer(pairSaved.models);
      await writeFile(join(home, 'paired-models.json'), JSON.stringify(pairSaved.models), { mode: 0o600 });
      assertions.push('first-discovery-edit-A-preserves-new-B-provider-fingerprint');
      saved = await read();
      report.nativeConsumer = await consumer(saved.models);
      report.models = saved.models;
      await writeFile(join(home, 'saved-version.json'), JSON.stringify(version(saved)), { mode: 0o600 });
      await writeFile(join(home, 'saved-models.json'), JSON.stringify(saved.models), { mode: 0o600 });
      assert.equal(otherRequests, 0); report.collectionRequests = collectionRequests;
    } else {
      stage = 'cold-consumer';
      const expected = JSON.parse(await readFile(join(home, 'saved-models.json'), 'utf8'));
      assert.deepEqual(first.models, expected); assert.deepEqual(first.models[1], { id: bare });
      report.nativeConsumer = await consumer(first.models); report.models = first.models;
      const old = JSON.parse(await readFile(join(home, 'saved-version.json'), 'utf8'));
      await refused({ ...old, models: expected }, 'catalog/subject-changed');
      // Replacing only the wire subject cannot revive a prior-process snapshot or revision.
      await refused({ ...old, subject: first.subject, revision: first.revision, models: expected }, 'catalog/conflict');
      assertions.push('separate-process-cold-consumer');
      report.mixedDiscovery = await pairedConsumer(JSON.parse(await readFile(join(home, 'paired-models.json'), 'utf8')));
      assertions.push('cold-A-custom-B-original-provider-fingerprint');
    }
    report.ok = true;
    process.send(report);
  } catch (error) {
    console.error('F078_CATALOG_FAILED', JSON.stringify({ stage, name: error.name, code: error.code, assertions, firstBlocked,
      message: String(error.message).replaceAll(secret, '[redacted]'), line: error.stack?.match(/catalog-metadata-host\.mjs:(\d+)/)?.[1] }));
    process.exitCode = 1;
  } finally {
    await host?.shutdown.shutdown(process.exitCode ?? 0);
    if (server?.listening) { const closed = once(server, 'close'); server.close(); server.closeAllConnections(); await closed; }
    process.disconnect?.();
  }
}
