// One private driver, two stock Hosts, and one synthetic Exa receiver. No public network or model turn.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { on, once } from 'node:events';
import { mkdir, readFile, realpath, stat, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, isAbsolute, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { bootSearchHost, closeSearchServer, installSearchFence, isolateSearchHome } from './search-sandbox.mjs';

const namespace = 'gxde-plugin-search-policy';
// Deliberately the same neutral name on both Hosts. It conveys no credential or grant by itself.
const reference = 'SEARCH_PORTABILITY_KEY';
const publicPreferences = { provider: 'exa', priority: ['exa', 'deepseek', 'dashscope', 'perplexity'], timeoutMs: 1700 };
const prefix = 'GXDE_SEARCH_PORTABILITY ';
const script = fileURLToPath(import.meta.url);
const cli = fileURLToPath(new URL('../search-settings.mjs', import.meta.url));
let stage = 'initialization';

function safe(value, privateValues) {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  assert.ok(privateValues.every(item => !text?.includes(item)), 'A private value crossed the output boundary');
}
function inside(path, root) {
  const child = relative(root, path);
  return child !== '' && !isAbsolute(child) && child !== '..' && !child.startsWith('../');
}
function section(descriptors) {
  const matches = descriptors.filter(row => row.ns === namespace);
  assert.ok(matches.length === 1, 'The editable installed search namespace must be unique');
  return matches[0];
}
function checkNamespace(value, privateValues) {
  safe(value, privateValues);
  assert.ok(value.ns === namespace && value.applies === 'live' && value.autoGenerate === true);
  assert.ok(['value', 'base', 'user', 'schema', 'secrets'].every(key => Object.hasOwn(value, key)));
  assert.ok(Number.isInteger(value.revision) && value.revision >= 0);
  assert.ok(Array.isArray(value.secrets));
  assert.ok(value.secrets.every(row => Object.keys(row).sort().join(',') === 'path,set' &&
    Array.isArray(row.path) && row.path.every(part => typeof part === 'string') && typeof row.set === 'boolean'));
  const secret = value.secrets.find(row => row.path.join('.') === 'providers.exa.apiKeyEnv');
  assert.ok(secret, 'The write-only binding must have a presence sidecar');
  for (const layer of [value.value, value.base, value.user]) {
    assert.ok(!Object.hasOwn(layer?.providers?.exa ?? {}, 'apiKeyEnv'), 'A reference must never be readable in form values');
  }
  return { enabled: value.value?.providers?.exa?.enabled === true, refSet: secret.set };
}
// DSH rebuilds a form (and its Schema node IDs) on every describe. The layered values,
// secret-presence flags and revision represent state. checkNamespace still validates the entire wire view.
function settingsState({ schema: _form, ...state }) { return state; }
const digest = value => createHash('sha256').update(value).digest('hex');
async function optionalFile(path) {
  try { return await readFile(path); } catch (error) { if (error.code === 'ENOENT') return Buffer.alloc(0); throw error; }
}
function environment(home) {
  return { PATH: dirname(process.execPath), HOME: home, USERPROFILE: home, DSH_HOME: join(home, 'dsh'),
    DSH_AGENTS_HOME: join(home, 'agents'), XDG_CONFIG_HOME: join(home, 'config'), XDG_CACHE_HOME: join(home, 'cache'),
    XDG_DATA_HOME: join(home, 'data'), XDG_RUNTIME_DIR: join(home, 'runtime'), TMPDIR: join(home, 'tmp'),
    CI: 'true', OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', TZ: 'UTC',
    ...(process.env.SystemRoot ? { SystemRoot: process.env.SystemRoot } : {}) };
}

async function hostMain() {
  assert.ok(process.send, 'A Host fixture requires its private IPC pipe');
  const commands = on(process, 'message');
  const send = value => new Promise((resolve, reject) => process.send(value, error => error ? reject(error) : resolve()));
  const disconnected = () => process.exit(process.exitCode ?? 1);
  process.on('disconnect', disconnected);
  let host, fence, passed = false, inSearch = false;
  let httpRequests = 0;
  const apiRequests = {};
  // Passive accounting only: every request is still handled by the stock server and controllers.
  const incoming = ({ request }) => {
    httpRequests++;
    const method = request.url?.split('?')[0];
    if (method?.startsWith('/api/settings/') || method?.startsWith('/api/credentials/')) {
      apiRequests[method] = (apiRequests[method] ?? 0) + 1;
    }
  };
  const requests = channel('http.server.request.start');
  requests.subscribe(incoming);
  const failed = Promise.withResolvers();
  void failed.promise.catch(() => {});
  const guard = promise => Promise.race([promise, failed.promise]);
  try {
    const first = await commands.next();
    const setup = first.value[0];
    assert.ok(setup.command === 'boot' && ['A', 'B'].includes(setup.label));
    stage = 'private host boot';
    const { home, workspace } = await isolateSearchHome();
    // Synthetic ambient defaults deliberately do not confer authority. The named ref is stored only by the CLI.
    for (const name of ['EXA_API_KEY', 'WEB_SEARCH_API_KEY', 'DASHSCOPE_API_KEY', 'DEEPSEEK_API_KEY', 'PERPLEXITY_API_KEY', 'GEMINI_API_KEY']) {
      process.env[name] = setup.ambient;
    }
    const privateValues = [home, process.env.DSH_HOME, reference, setup.key, setup.ambient, setup.inline, setup.endpoint,
      setup.sideModel, setup.chatKey, ...Object.values(setup.privateRoute)];
    fence = installSearchFence(setup.sourceOrigin, setup.resultOrigin, url =>
      inSearch && url === 'https://api.exa.ai/search' ? setup.sourceOrigin + '/search' : undefined, failed.reject);
    const searchConfig = { provider: 'auto', priority: ['dashscope', 'deepseek', 'exa', 'perplexity'], timeoutMs: 2000,
      maxRequestsPerSession: setup.label === 'A' ? 7 : 11, fallback: [],
      primaryAccount: { protocol: 'openai', baseURL: 'https://dashscope.aliyuncs.com/compatible-mode/v1', apiKey: setup.chatKey },
      providers: { dashscope: { enabled: false }, deepseek: { enabled: false }, gemini: { enabled: false },
        exa: { enabled: false }, perplexity: { enabled: false, apiKey: setup.inline, baseURL: setup.endpoint, model: setup.sideModel } } };
    const boot = await guard(bootSearchHost(home, workspace, setup.privateRoute, { searchConfig }));
    host = boot.host;
    const { ctx } = host;
    assert.ok(ctx.web instanceof boot.WebRuntime && ctx.settings.writable);
    const { workspace: registered } = await guard(ctx.workspaceController.create({ path: workspace }));
    const { sessionId } = await guard(ctx.sessionController.create({ workspaceId: registered.workspaceId }));
    const { agent } = await guard(ctx.sessionController.resolveAgent(sessionId));
    assert.ok(agent.session instanceof boot.Session && ctx.agents.get(sessionId) === agent && ctx.sessions.get(sessionId) === agent.session);
    const initialSeq = agent.session.seq;
    const untouchedAgent = () => {
      assert.ok(agent.status === 'idle' && agent.session.seq === initialSeq, 'A search must not create a model turn');
      assert.ok(JSON.stringify(agent.model.current()) === JSON.stringify(setup.privateRoute), 'The chat account must stay unchanged');
    };
    untouchedAgent();
    const profilePath = await realpath(ctx.settings.documentPath);
    const { CREDENTIALS_FILENAME } = await import('@deepseek-ai/dsh-credentials-local');
    const credentialPath = join(process.env.DSH_HOME, CREDENTIALS_FILENAME);
    assert.ok(inside(profilePath, home) && inside(credentialPath, home));
    const launchURL = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
    privateValues.push(sessionId, registered.workspaceId, profilePath, credentialPath, launchURL);
    const inspect = async () => {
      const redacted = section(ctx.settings.describe({ redactSecrets: true }));
      const binding = checkNamespace(redacted, privateValues);
      const entry = ctx.configEditor.configuration().find(row => row.entry.options.id === namespace)?.entry;
      assert.ok(entry, 'The native Loader, not a programmatic mount, must own the search entry');
      const config = entry.options.config;
      const preserved = ['maxRequestsPerSession', 'fallback', 'primaryAccount'].every(key =>
        isDeepStrictEqual(config[key], searchConfig[key])) &&
        isDeepStrictEqual(config.providers.perplexity, searchConfig.providers.perplexity);
      assert.ok(preserved, 'Portable preference writes must preserve Host-local policy');
      untouchedAgent();
      return { ...binding, revision: redacted.revision, redacted: true, localPolicyPreserved: preserved,
        settingsDigest: digest(JSON.stringify(settingsState(redacted))), configDigest: digest(JSON.stringify(config)),
        profileDigest: digest(await readFile(profilePath)), credentialDigest: digest(await optionalFile(credentialPath)),
        httpRequests, apiRequests: { ...apiRequests }, transport: { ...fence.transport } };
    };
    const initial = await inspect();
    assert.ok(!initial.enabled && !initial.refSet && initial.transport.fetchCalls === 0);
    // These setup facts travel only over a closed IPC pipe, never stdout, stderr, argv or evidence.
    await send({ ok: true, value: { pid: process.pid, launchURL, profilePath, credentialPath, sessionId,
      workspaceId: registered.workspaceId, versions: boot.versions } });
    for await (const [command] of commands) {
      stage = 'host ' + command.command;
      if (command.command === 'inspect') {
        await send({ ok: true, value: await guard(inspect()) });
      } else if (command.command === 'search') {
        const before = fence.transport.fetchCalls;
        let result, error;
        inSearch = true;
        try {
          // Exactly one ordinary native invocation per scenario; no service call or extended request fields.
          result = await guard(ctx.agents.withInitiator(agent, () => ctx.web.search({ query: 'Portable search ownership', maxResults: 1 })));
        } catch (caught) { error = caught; } finally { inSearch = false; }
        const dispatches = fence.transport.fetchCalls - before;
        if (command.allowed) {
          assert.ok(!error, 'A locally bound provider must be available through native web.search');
          safe(result, privateValues);
          assert.ok(JSON.stringify(Object.keys(result).sort()) === JSON.stringify(['content', 'sources', 'truncated']));
          assert.ok(result.sources.length === 1 && result.sources[0].url === setup.resultOrigin + '/source' &&
            result.sources[0].title === 'Host ' + setup.label + ' source' && result.sources[0].snippet === 'Synthetic source for Host ' + setup.label);
          assert.ok(result.content.includes('selected=exa') && result.content.includes('grounded=true') && dispatches === 1);
        } else {
          assert.ok(error instanceof boot.WebError, 'An ungranted provider must be refused by the native web seam');
          safe(error.message + '\n' + JSON.stringify(error), privateValues);
          assert.ok(['WEB_PROVIDER_CONFIGURED_UNAVAILABLE', 'WEB_PROVIDER_NOT_AUTHORIZED', 'WEB_PROVIDER_CREDENTIAL_MISSING'].includes(error.code));
          assert.ok(dispatches === 0 && result === undefined, 'A refusal must precede any provider request');
        }
        untouchedAgent();
        await send({ ok: true, value: { denied: !!error, dispatches, ...(error ? { code: error.code } : { sourceMatched: true }),
          modelRouteUnchanged: true, sessionLogUnchanged: true } });
      } else {
        assert.ok(command.command === 'stop');
        const final = await inspect();
        assert.ok(final.transport.blockedCalls === 0 && final.transport.resultLinkAttempts === 0 && final.transport.subprocessAttempts === 0);
        passed = true;
        await send({ ok: true, value: final });
        break;
      }
    }
  } finally {
    await commands.return();
    try { await host?.shutdown.shutdown(passed ? 0 : 1); }
    finally {
      requests.unsubscribe(incoming);
      fence?.restore();
      process.removeListener('disconnect', disconnected);
      if (process.connected) process.disconnect();
    }
  }
}

async function driverMain() {
  const { home } = await isolateSearchHome();
  const owned = new Set(), hosts = [], privateValues = [home, reference];
  const failed = Promise.withResolvers();
  void failed.promise.catch(() => {});
  const guard = promise => Promise.race([promise, failed.promise]);
  const terminate = () => { for (const child of owned) child.kill('SIGKILL'); process.exit(1); };
  process.once('SIGTERM', terminate);
  const counts = { total: 0, A: 0, B: 0, resultLinks: 0 };
  const observations = [];
  const marker = () => 'portability-private-' + randomUUID();
  const setups = Object.fromEntries(['A', 'B'].map(label => [label, { label, key: marker(), ambient: marker(), inline: marker(),
    endpoint: 'https://portability.invalid/' + marker(), sideModel: marker(), chatKey: marker(),
    privateRoute: { provider: marker(), model: marker() } }]));
  for (const setup of Object.values(setups)) privateValues.push(setup.key, setup.ambient, setup.inline, setup.endpoint,
    setup.sideModel, setup.chatKey, ...Object.values(setup.privateRoute));
  const responseMarker = marker(); privateValues.push(responseMarker);
  let armed, sourceOrigin, resultOrigin, report;
  const receiver = createServer((request, response) => {
    counts.total++;
    void (async () => {
      const expected = armed;
      armed = undefined;
      assert.ok(expected, 'No source request is authorized in this phase');
      const label = ['A', 'B'].find(name => request.headers['x-api-key'] === setups[name].key);
      if (label) counts[label]++;
      assert.ok(label === expected, 'Only the initiating Host may supply its stored credential');
      assert.ok(request.method === 'POST' && request.url === '/search' && request.headers['content-type'] === 'application/json');
      assert.ok(request.headers.host === new URL(sourceOrigin).host);
      assert.ok(!request.headers.authorization && !request.headers.cookie && !request.headers.referer && !request.headers['proxy-authorization']);
      for (const [name, value] of Object.entries(request.headers)) if (name !== 'x-api-key' && name !== 'host') safe(value, privateValues);
      const chunks = []; let bytes = 0;
      for await (const chunk of request) { bytes += chunk.length; assert.ok(bytes <= 4096); chunks.push(chunk); }
      const body = Buffer.concat(chunks, bytes).toString('utf8'); safe(body, privateValues);
      assert.ok(isDeepStrictEqual(JSON.parse(body), { query: 'Portable search ownership', numResults: 1,
        contents: { highlights: { highlightsPerUrl: 2 } } }));
      observations.push({ host: label, ownCredential: true, otherHostCredentialAbsent: true, privateContextAbsent: true });
      response.writeHead(200, { 'content-type': 'application/json', 'set-cookie': 'fixture=' + responseMarker });
      response.end(JSON.stringify({ requestId: responseMarker, results: [{ url: resultOrigin + '/source',
        title: 'Host ' + label + ' source', highlights: ['Synthetic source for Host ' + label] }] }));
    })().catch(() => { failed.reject(new Error('The synthetic source rejected a request')); if (!response.headersSent) response.writeHead(500); response.end(); });
  });
  const trap = createServer((_request, response) => {
    counts.resultLinks++; failed.reject(new Error('A returned source URL was visited')); response.writeHead(410).end();
  });
  const cliCounts = {};
  function startHost(hostHome) {
    const child = spawn(process.execPath, [script, '--host'], { cwd: hostHome, env: environment(hostHome), stdio: ['ignore', 'pipe', 'pipe', 'ipc'] });
    owned.add(child);
    const replies = on(child, 'message');
    const closed = once(child, 'close').then(([code]) => { owned.delete(child); return code; });
    void closed.catch(() => {});
    let stdout = '', stderr = '';
    child.stdout.setEncoding('utf8').on('data', text => { stdout += text; });
    child.stderr.setEncoding('utf8').on('data', text => { stderr += text; });
    const handle = { child, home: hostHome, closed, async ask(command, fields = {}) {
      let timer;
      try {
        child.send({ command, ...fields });
        const reply = await Promise.race([replies.next(), closed.then(() => { throw new Error('Private Host closed unexpectedly'); }),
          new Promise((_, reject) => { timer = setTimeout(() => reject(new Error('Private Host operation timed out')), 8000); })]);
        assert.ok(!reply.done && reply.value[0].ok === true, 'Private Host operation failed');
        return reply.value[0].value;
      } finally { clearTimeout(timer); }
    }, checkOutput() { safe(stdout + stderr, privateValues); } };
    hosts.push(handle);
    return handle;
  }
  async function runCLI(host, args, secret) {
    cliCounts[args[0]] = (cliCounts[args[0]] ?? 0) + 1;
    // The fixed script and relative selected-file names are the only paths in argv; authorization is stdin-only.
    safe(JSON.stringify(args), privateValues.filter(value => value !== reference));
    const result = await guard(new Promise(resolve => {
      const child = execFile(process.execPath, [cli, ...args], { cwd: host.home, env: environment(host.home), timeout: 6000,
        maxBuffer: 512 * 1024, encoding: 'utf8' }, (error, stdout, stderr) => {
        owned.delete(child); resolve({ ok: !error, stdout, stderr });
      });
      owned.add(child);
      child.stdin.on('error', error => { if (error.code !== 'EPIPE') failed.reject(new Error('CLI input pipe failed')); });
      child.stdin.end(host.launchURL + '\n' + (secret === undefined ? '' : secret + '\n'));
    }));
    safe(result.stdout + result.stderr, privateValues);
    return result;
  }
  async function cliOK(host, args, secret) {
    const result = await runCLI(host, args, secret);
    assert.ok(result.ok, 'An actual W3 CLI command failed');
    return result.stdout;
  }
  let rpcId = 0;
  async function login(host) {
    const url = new URL(host.launchURL);
    assert.ok(url.protocol === 'http:' && url.hostname === '127.0.0.1' && !url.username && !url.password);
    host.origin = url.origin; privateValues.push(host.origin, host.launchURL, ...url.searchParams.values());
    const response = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(3000) });
    assert.ok([302, 303].includes(response.status), 'The native browser login must issue its normal cookie');
    const cookies = response.headers.getSetCookie();
    host.cookie = cookies.map(value => value.split(';')[0]).find(value => value.startsWith('dsh-auth-'));
    assert.ok(host.cookie, 'The native authenticated cookie is required');
    privateValues.push(...cookies, host.cookie, host.cookie.slice(host.cookie.indexOf('=') + 1));
    await response.body?.cancel();
  }
  async function rpc(host, method, args = {}) {
    const id = 'portable-' + ++rpcId;
    const response = await fetch(new URL('/api/' + method, host.origin), { method: 'POST', redirect: 'error',
      headers: { 'Content-Type': 'application/json', cookie: host.cookie }, signal: AbortSignal.timeout(3000),
      body: JSON.stringify({ type: 'client-request', method, rpcId: id, payload: { args } }) });
    assert.ok(response.status === 200, 'The native controller must answer the authenticated request');
    const envelope = await response.json();
    assert.ok(envelope.type === 'server-response' && envelope.rpcId === id);
    if (!envelope.result.ok) safe(envelope.result.error, privateValues);
    return envelope.result;
  }
  async function native(host, method, args) {
    const result = await rpc(host, method, args); assert.ok(result.ok, 'A native settings or credential operation failed'); return result.value;
  }
  async function describe(host) {
    const value = await native(host, 'settings/describe');
    assert.ok(value.writable && value.hasDocument);
    const current = section(value.namespaces);
    checkNamespace(current, privateValues);
    return current;
  }
  async function credential(host, configured) {
    const value = (await native(host, 'credentials/describe', { refs: [reference] }))[reference];
    safe(value, privateValues);
    assert.ok(value.configured === configured && value.writable === true &&
      Object.keys(value).every(key => ['configured', 'writable', 'source'].includes(key)));
    const displayed = JSON.parse(await cliOK(host, ['key-status', reference]));
    assert.ok(JSON.stringify(Object.keys(displayed).sort()) === JSON.stringify(['configured', 'writable']) &&
      displayed.configured === configured && displayed.writable === true);
  }
  async function search(host, label, allowed) {
    stage = label;
    const before = counts.total;
    armed = allowed ? host.label : undefined;
    const value = await guard(host.ask('search', { allowed }));
    assert.ok(counts.total - before === Number(allowed) && value.dispatches === Number(allowed) && !armed);
    return { ...value, receiverRequests: counts.total - before };
  }
  try {
    receiver.listen(0, '127.0.0.1'); trap.listen(0, '127.0.0.1');
    await Promise.all([once(receiver, 'listening'), once(trap, 'listening')]);
    sourceOrigin = 'http://127.0.0.1:' + receiver.address().port;
    resultOrigin = 'http://127.0.0.1:' + trap.address().port;
    privateValues.push(sourceOrigin, resultOrigin);
    stage = 'isolated host startup';
    for (const label of ['A', 'B']) {
      const hostHome = join(home, label.toLowerCase()); await mkdir(hostHome, { mode: 0o700 });
      const host = startHost(hostHome); host.label = label;
      Object.assign(host, await guard(host.ask('boot', { ...setups[label], sourceOrigin, resultOrigin })));
      privateValues.push(host.home, host.profilePath, host.credentialPath, host.sessionId, host.workspaceId);
      await login(host);
    }
    const [a, b] = hosts;
    assert.ok(a.pid !== b.pid && a.pid !== process.pid && b.pid !== process.pid && a.home !== b.home &&
      a.profilePath !== b.profilePath && a.credentialPath !== b.credentialPath && a.sessionId !== b.sessionId &&
      a.origin !== b.origin && a.cookie !== b.cookie);
    stage = 'host-local credential provisioning';
    for (const host of hosts) {
      await cliOK(host, ['key-set', reference], setups[host.label].key);
      await credential(host, true);
    }
    const [aStore, bStore, aStat, bStat] = await Promise.all([readFile(a.credentialPath, 'utf8'), readFile(b.credentialPath, 'utf8'),
      stat(a.credentialPath), stat(b.credentialPath)]);
    assert.ok(aStore.includes(setups.A.key) && !aStore.includes(setups.B.key) && bStore.includes(setups.B.key) && !bStore.includes(setups.A.key));
    assert.ok(aStat.dev !== bStat.dev || aStat.ino !== bStat.ino, 'The Hosts must not share a credential file');
    stage = 'native preference edit';
    const original = await describe(a);
    const edited = await native(a, 'settings/mutate', { ns: namespace, expectedRevision: original.revision,
      ops: Object.entries(publicPreferences).map(([key, value]) => ({ op: 'set', path: [key], value })) });
    stage = 'redacted preference readback';
    checkNamespace(edited, privateValues);
    assert.ok(edited.revision > original.revision);
    stage = 'stale revision rejection';
    const stale = await rpc(a, 'settings/mutate', { ns: namespace, expectedRevision: original.revision,
      ops: [{ op: 'set', path: ['timeoutMs'], value: 1800 }] });
    assert.ok(!stale.ok && stale.error?.code === 'settings/conflict', 'A stale write must return the native conflict');
    assert.ok(isDeepStrictEqual(settingsState(await describe(a)), settingsState(edited)), 'A stale write changed the namespace');
    stage = 'host A binding and export';
    await cliOK(a, ['bind', 'exa', reference]);
    assert.ok(JSON.stringify(checkNamespace(await describe(a), privateValues)) === JSON.stringify({ enabled: true, refSet: true }));
    const aState = await a.ask('inspect');
    const exportedText = await cliOK(a, ['export']);
    const exported = JSON.parse(exportedText);
    assert.ok(JSON.stringify(Object.keys(exported).sort()) === JSON.stringify(['priority', 'provider', 'timeoutMs']));
    assert.ok(isDeepStrictEqual(exported, publicPreferences), 'Export must contain exactly the public preference object');
    const scenarios = { aBound: await search(a, 'host A authorized search', true) };
    scenarios.bNoGrant = await search(b, 'host B without local grant', false);
    stage = 'portable-only transfer';
    // This exact public JSON is the only material transferred from A to B. Neither store, profile nor binding is copied.
    await writeFile(join(b.home, 'preferences.json'), exportedText, { flag: 'wx', mode: 0o600 });
    await cliOK(b, ['import', 'preferences.json']);
    const imported = await describe(b);
    assert.ok(JSON.stringify(checkNamespace(imported, privateValues)) === JSON.stringify({ enabled: false, refSet: false }));
    assert.ok(isDeepStrictEqual(JSON.parse(await cliOK(b, ['export'])), publicPreferences));
    scenarios.bImportedNoGrant = await search(b, 'host B imported preferences without grant', false);
    stage = 'authority-containing import rejection';
    await writeFile(join(b.home, 'rejected.json'), JSON.stringify({ ...exported, providers: { exa: { enabled: true,
      apiKeyEnv: reference, apiKey: setups.B.key, baseURL: setups.B.endpoint, model: setups.B.sideModel } },
      primaryAccount: { apiKey: setups.B.chatKey }, fallback: ['perplexity'], maxRequestsPerSession: 999,
      allowLoopback: true, credentials: { [reference]: setups.B.key }, privateDetail: responseMarker }), { flag: 'wx', mode: 0o600 });
    const beforeReject = await b.ask('inspect');
    const rejected = await runCLI(b, ['import', 'rejected.json']);
    assert.ok(!rejected.ok, 'Authority-bearing JSON must be rejected, not partially imported');
    const afterReject = await b.ask('inspect');
    assert.ok(JSON.stringify(beforeReject) === JSON.stringify(afterReject), 'A rejected import must make no HTTP call or shadow change');
    stage = 'host B explicit grant';
    await cliOK(b, ['bind', 'exa', reference]);
    assert.ok(JSON.stringify(checkNamespace(await describe(b), privateValues)) === JSON.stringify({ enabled: true, refSet: true }));
    scenarios.bBound = await search(b, 'host B authorized search', true);
    stage = 'host B unbinding';
    await cliOK(b, ['unbind', 'exa']);
    assert.ok(JSON.stringify(checkNamespace(await describe(b), privateValues)) === JSON.stringify({ enabled: false, refSet: false }));
    await credential(b, true);
    scenarios.bUnbound = await search(b, 'host B unbound with credential retained', false);
    stage = 'native credential removal';
    await cliOK(b, ['key-unset', reference]);
    await credential(b, false);
    const aFinal = await a.ask('inspect');
    assert.ok(aFinal.configDigest === aState.configDigest && aFinal.profileDigest === aState.profileDigest &&
      aFinal.credentialDigest === aState.credentialDigest, 'Host B operations must not change Host A');
    stage = 'private host shutdown';
    const final = [];
    for (const host of hosts) {
      final.push(await host.ask('stop'));
      assert.ok(await host.closed === 0, 'The private Host must shut down cleanly');
      host.checkOutput();
    }
    assert.ok(counts.total === 2 && counts.A === 1 && counts.B === 1 && counts.resultLinks === 0 && observations.length === 2);
    assert.ok(final.every(value => value.redacted && value.localPolicyPreserved && value.transport.fetchCalls === 1 &&
      value.transport.blockedCalls === 0 && value.transport.resultLinkAttempts === 0 && value.transport.subprocessAttempts === 0));
    assert.ok(final.every(value => value.httpRequests > 0 && value.apiRequests['/api/settings/mutate'] > 0 &&
      value.apiRequests['/api/credentials/set'] === 1 && value.apiRequests['/api/credentials/describe'] > 0));
    report = { schema: 1, proof: 'installed-dsh-search-preference-portability', runtime: process.version, versions: a.versions,
      boundary: { hosts: 2, distinctProcesses: true, distinctHomes: true, distinctProfiles: true, distinctCredentialStores: true,
        liveSessions: 2, host: 'stock runProfile(web)', entry: 'ctx.agents.withInitiator(liveAgent, () => ctx.web.search)',
        localServiceSearchCalls: 0, modelPrompted: false, publicNetworkUsed: false, renderedUiClaimed: false },
      portable: { preferences: exported, onlyPublicJSONTransferred: true, importGrantedNothing: true,
        nativeNamespaceRedacted: true, cliDisplaysRedacted: true, localPolicyPreserved: true, staleWriteRejected: true },
      invalidImport: { rejected: true, hostHttpRequests: afterReject.httpRequests - beforeReject.httpRequests,
        providerRequests: afterReject.transport.fetchCalls - beforeReject.transport.fetchCalls, profileUnchanged: true,
        credentialsUnchanged: true, namespaceUnchanged: true, privateValuesAbsent: true },
      credentials: { sameReferenceDifferentValues: true, bothDurablyStored: true, bUnboundStillConfigured: true,
        bUnsetNotConfigured: true, hostAUnchanged: true }, scenarios, receiver: { counts, observations },
      commands: cliCounts, hosts: final.map((value, index) => ({ host: index === 0 ? 'A' : 'B',
        httpRequests: value.httpRequests, apiRequests: value.apiRequests, transport: value.transport })),
      privacy: { nativeAndCliOutputsChecked: true, hostLogsChecked: true, authenticationKeptInPrivatePipes: true,
        modelRouteUnchanged: true, sessionLogsUnchanged: true } };
    safe(report, privateValues);
  } finally {
    for (const child of owned) child.kill('SIGKILL');
    await Promise.allSettled(hosts.map(host => host.closed));
    await Promise.all([closeSearchServer(receiver), closeSearchServer(trap)]);
    process.removeListener('SIGTERM', terminate);
  }
  process.stdout.write(prefix + JSON.stringify(report) + '\n');
}

try {
  if (process.argv[2] === '--host') await hostMain();
  else { assert.ok(process.argv.length === 2); await driverMain(); }
} catch (error) {
  // Include our assertion line, never the native error, private path, argv or compared values.
  const line = /portable-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('Search portability proof failed during ' + stage + (line ? ' (line ' + line + ')' : '') + '.\n');
  process.exitCode = 1;
}
