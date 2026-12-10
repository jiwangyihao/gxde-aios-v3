// Private child of installed-web-picker.mjs. Product imports resolve from HOST_ROOT only.
// UI writes come exclusively from stock controls; RPC is restricted to reads and one native turn.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {createServer} from 'node:http';
import {mkdir, readFile, readdir, writeFile} from 'node:fs/promises';
import {createRequire, syncBuiltinESMExports} from 'node:module';
import {join, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import net from 'node:net';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';

const phase = process.argv[2];
const reopening = phase === 'reopen';
const root = process.env.GXDE_PICKER_ROOT;
const installation = process.env.GXDE_PICKER_INSTALLATION;
const home = process.env.HOME;
const workspace = join(home, 'workspace');
const installedRequire = createRequire(join(installation, 'package.json'));
const json = (name, value) => writeFile(join(root, name), JSON.stringify(value, null, 2) + '\n', {flag: 'wx', mode: 0o600});
const owns = (value, key) => Object.hasOwn(value, key);
const actions = [], releases = [], uiRequests = [], uiResponses = [];
let stage = 'owned-home', host, browser, page, receiver, fence, rpc, traceStarted = false, failure;

// Refuse non-loopback I/O rather than substituting any model, catalog, Web asset or RPC response.
// Chromium itself is additionally confined by the caller's network sandbox and browser route guard.
function networkBoundary() {
  const allowed = new Set(), restore = [], state = {blocked: 0, denied: []};
  const deny = kind => { state.blocked++; state.denied.push(kind); throw new Error('Picker fixture denied ' + kind); };
  const replace = (object, name, wrap) => {
    const original = object[name]; object[name] = wrap(original); restore.push(() => { object[name] = original; });
  };
  const add = origin => {
    const url = new URL(origin);
    assert.ok(url.protocol === 'http:' && url.hostname === '127.0.0.1' && Number(url.port) > 0);
    allowed.add(url.origin);
  };
  replace(globalThis, 'fetch', original => function(input, init) {
    const url = new URL(input instanceof Request ? input.url : input);
    if (!allowed.has(url.origin) || url.username || url.password) return deny('fetch');
    return original(input, init);
  });
  replace(net.Socket.prototype, 'connect', original => function(...args) {
    const option = Array.isArray(args[0]) ? args[0][0] : args[0];
    const {host, port, path} = typeof option === 'object' && option !== null ? option : {host: args[1], port: option};
    if (path || host !== '127.0.0.1' || !allowed.has('http://127.0.0.1:' + port)) return deny('socket');
    return original.apply(this, args);
  });
  for (const resolver of [dns, dns.promises]) {
    replace(resolver, 'lookup', original => function(host, ...args) {
      if (host !== '127.0.0.1') return deny('dns');
      return original.call(this, host, ...args);
    });
    for (const name of Object.keys(resolver).filter(name => name.startsWith('resolve') || name === 'reverse')) {
      replace(resolver, name, () => () => deny('dns'));
    }
  }
  for (const name of ['connect', 'send']) replace(dgram.Socket.prototype, name, () => () => deny('udp'));
  for (const name of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork']) {
    replace(childProcess, name, original => function(...args) {
      const isolatedPath = (args[2]?.env?.PATH ?? process.env.PATH) === join(home, 'empty-bin');
      const capabilityProbe = isolatedPath && !args[2]?.shell && (
        (name === 'spawnSync' && args[0] === 'systemd-run') || (name === 'execFileSync' && args[0] === 'which'));
      if (!capabilityProbe && (reopening || name !== 'spawn' || args[0] !== process.env.GXDE_PICKER_CHROMIUM)) {
        const command = String(args[0]).split(/\s+/, 1)[0].split('/').at(-1);
        return deny(name + ':' + command);
      }
      return original.apply(this, args);
    });
  }
  syncBuiltinESMExports();
  return {add, state, restore() { for (const undo of restore.reverse()) undo(); syncBuiltinESMExports(); }};
}

async function setupHome() {
  assert.equal(process.version, 'v24.12.0');
  assert.ok(['write', 'reopen'].includes(phase));
  assert.equal(resolve(process.cwd()), resolve(home));
  assert.equal(resolve(home), join(resolve(root), 'home'));
  assert.equal(process.env.DSH_HOME, join(home, 'dsh'));
  assert.equal(process.env.DSH_AGENTS_HOME, join(home, 'agents'));
  process.umask(0o077);
  const marker = join(home, '.installed-web-picker-owned');
  if (reopening) assert.equal(await readFile(marker, 'utf8'), root);
  else {
    assert.deepEqual(await readdir(home), []);
    await writeFile(marker, root, {flag: 'wx', mode: 0o600});
  }
  for (const [key, name] of Object.entries({XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache',
    XDG_DATA_HOME: 'data', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp'})) {
    process.env[key] = join(home, name);
    if (!reopening) await mkdir(process.env[key], {mode: 0o700});
  }
  process.env.PATH = join(home, 'empty-bin'); // Probe the target without reaching systemd or desktop tools.
  if (!reopening) for (const path of [process.env.PATH, process.env.DSH_HOME, process.env.DSH_AGENTS_HOME, workspace]) {
    await mkdir(path, {mode: 0o700});
  }
}

async function startReceiver() {
  const suffix = randomUUID().slice(0, 8);
  const plan = {provider: 'picker-fixture', displayName: 'Picker fixture',
    newId: 'picker-new-' + suffix, skippedId: 'picker-unselected-' + suffix,
    foreignId: 'picker-foreign-price-' + suffix, keyRef: 'GXDE_PICKER_FIXTURE_KEY',
    gets: 0, posts: 0, rejected: 0,
    rates: {currency: 'CAD', perTokens: 1000, input: 3, output: 7, cachedRead: 0, cachedWrite: 0},
    description: 'Controlled fixture: CAD 3 input / CAD 7 output per 1000 tokens; cache rates explicitly zero.'};
  const key = process.env[plan.keyRef];
  assert.ok(key);
  const server = createServer(async (request, response) => {
    try {
      assert.equal(request.socket.remoteAddress, '127.0.0.1');
      assert.equal(request.headers.authorization, 'Bearer ' + key);
      if (request.method === 'GET' && request.url === '/v1/models') {
        assert.equal(plan.gets++, 0, 'Fetch must produce exactly one native catalog request');
        response.writeHead(200, {'content-type': 'application/json'});
        response.end(JSON.stringify({object: 'list', data: [
          {id: plan.retained.id, name: 'Do not overwrite the retained row',
            pricing: {...plan.rates, input: 99, revision: 'different-discovery-rate'}, priceDescription: 'Not the retained description'},
          {id: plan.newId, name: 'New priced picker model', context_length: 8192, max_output_tokens: 64,
            input: ['text'], pricing: {...plan.rates, revision: 'controlled-picker-rate-v1'}, priceDescription: plan.description},
          {id: plan.skippedId, pricing: {...plan.rates, revision: 'controlled-unselected-v1'}},
          {id: plan.foreignId, pricing: {...plan.rates, origin: 'http://127.0.0.1:1', revision: 'wrong-origin'}},
        ]}));
        return;
      }
      assert.equal(request.method, 'POST');
      assert.equal(request.url, '/v1/chat/completions');
      assert.equal(plan.posts++, 0, 'Only one actual inference may reach the receiver');
      plan.receivedAt = Date.now();
      let size = 0;
      const chunks = [];
      for await (const chunk of request) { size += chunk.length; assert.ok(size <= 131072); chunks.push(chunk); }
      const body = JSON.parse(Buffer.concat(chunks));
      assert.equal(body.model, plan.newId);
      assert.equal(body.stream, true);
      assert.ok(body.messages.some(message => message.role === 'user'));
      plan.request = body;
      const chunk = (delta, finish_reason, usage) => ({id: 'picker-controlled-stream', model: plan.newId,
        object: 'chat.completion.chunk', created: 1, choices: [{index: 0, delta, finish_reason}], ...(usage ? {usage} : {})});
      response.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-cache'});
      response.write('data: ' + JSON.stringify(chunk({role: 'assistant', content: 'Controlled picker response.'}, null)) + '\n\n');
      response.write('data: ' + JSON.stringify(chunk({}, 'stop', {
        prompt_tokens: 8, completion_tokens: 2, total_tokens: 10, prompt_tokens_details: {cached_tokens: 0},
      })) + '\n\n');
      response.end('data: [DONE]\n\n');
    } catch (error) {
      plan.rejected++;
      plan.failure = error.message;
      if (!response.headersSent) response.writeHead(400, {'content-type': 'text/plain'});
      response.end('Controlled fixture rejected the request.');
    }
  });
  await new Promise((resolveListen, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolveListen); });
  plan.origin = 'http://127.0.0.1:' + server.address().port;
  plan.retained = {id: 'picker-retained', name: 'Retained configured model', input: ['text'], maxTokens: 64,
    pricing: {currency: 'EUR', perTokens: 1_000_000, input: 11, output: 13, cachedRead: 0,
      origin: plan.origin, source: 'custom', revision: 'retained-config-v1'},
    priceDescription: 'Keep this original configured description.'};
  return {plan, server};
}

async function seed(plan) {
  const {prepareProfile} = await import(pathToFileURL(installedRequire.resolve('@deepseek-ai/dsh/profile-boot')).href);
  const profile = prepareProfile('web');
  assert.ok(profile.patchPath.startsWith(process.env.DSH_HOME + '/'));
  // This is the sole model configuration seed: only the pre-existing retained row.
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, {id: 'llm-pi-ai', config: {providers: {
    [plan.provider]: {displayName: plan.displayName, api: 'openai-completions', baseURL: plan.origin + '/v1',
      apiKeyEnv: plan.keyRef, timeoutMs: 5000, streamIdleTimeoutMs: 5000, retryPolicy: {mode: 'normal', maxRetries: 0},
      models: [plan.retained]},
  }}}]), {mode: 0o600});
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek', 'web-deepseek-api',
    'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
    'preset-minimal', 'preset-ptc', 'preset-cordis'];
  await writeFile(join(home, 'picker-overlay.private.json'), JSON.stringify([
    ...disabled.map(id => ({id, disabled: true})),
    {id: 'ds-harness-remote', config: {enabled: false}},
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    {id: 'agent-default-model', config: {provider: plan.provider, model: plan.retained.id}},
    {id: 'preset-standard', config: {id: 'standard', name: 'Controlled picker turn', plugins: [
      {id: 'persona', name: '@deepseek-ai/dsh-persona', config: {
        prefix: 'Return one short response.', complete: true, includeRuntimeContext: false,
      }},
    ]}},
  ]), {flag: 'wx', mode: 0o600});
}

function client(cookie, origin) {
  const allowed = new Set(['llm/listConfigurableProviders', 'settings/describe', 'session/events', 'session/projections',
    'workspace/create', 'session/create', 'session/selectModel', 'session/prompt', 'session/wait']);
  return async (method, args = {}) => {
    assert.ok(allowed.has(method), 'The observer must never write settings or inject a discovery result');
    if (reopening) assert.ok(['llm/listConfigurableProviders', 'settings/describe', 'session/events', 'session/projections'].includes(method));
    const rpcId = randomUUID();
    const response = await fetch(origin + '/api/' + method, {method: 'POST', redirect: 'error',
      signal: AbortSignal.timeout(8000), headers: {cookie, 'content-type': 'application/json'},
      body: JSON.stringify({type: 'client-request', method, rpcId, payload: {args}})});
    assert.equal(response.status, 200);
    const frame = await response.json();
    assert.equal(frame.type, 'server-response'); assert.equal(frame.rpcId, rpcId); assert.equal(frame.result.ok, true);
    return frame.result.value;
  };
}

async function ownerView(plan) {
  const providers = await rpc('llm/listConfigurableProviders');
  const matches = providers.filter(value => value.provider === plan.provider);
  assert.equal(matches.length, 1);
  const {provider, settingsNs, settingsPath} = matches[0];
  const description = await rpc('settings/describe');
  assert.equal(description.writable, true);
  const namespace = description.namespaces.find(value => value.ns === settingsNs);
  assert.ok(namespace && namespace.revision !== undefined);
  const at = value => settingsPath.reduce((current, key) => current?.[key], value);
  const value = at(namespace.value), user = at(namespace.user);
  assert.equal(value.baseURL, plan.origin + '/v1');
  return {owner: {provider, settingsNs, settingsPath}, revision: namespace.revision,
    value, ...(user === undefined ? {} : {user})};
}

function assertPrice(price, plan) {
  assert.deepEqual(price, {...plan.rates, origin: plan.origin, source: 'provider', revision: 'controlled-picker-rate-v1'});
  assert.equal(new URL(price.origin).origin, price.origin);
  assert.equal(owns(price, 'cachedRead'), true); assert.equal(price.cachedRead, 0);
  assert.equal(owns(price, 'cachedWrite'), true); assert.equal(price.cachedWrite, 0);
}

function eventView(event) {
  if (event.type === 'assistant/message') return {seq: event.seq, type: event.type,
    usage: structuredClone(event.data.usage), source: structuredClone(event.data.message.source)};
  if (event.type === 'turn/end') return {seq: event.seq, type: event.type, reason: event.data.reason?.kind};
}

async function sessionView(sessionId, flush = false) {
  const projection = await rpc('session/projections', {request: {sessionId}});
  assert.equal(projection.kind, 'sequenced');
  const result = await rpc('session/events', {request: {address: {kind: 'session', sessionId}, maxMessages: 64}});
  assert.equal(result.hasMore, false);
  const events = result.records.filter(row => row.type === 'event').map(row => eventView(row.event)).filter(Boolean);
  const messages = events.filter(event => event.type === 'assistant/message');
  assert.equal(messages.length, 1);
  assert.equal(events.filter(event => event.type === 'turn/end' && event.reason === 'completed').length, 1);
  assert.deepEqual(projection.values.sessionStats?.lastUsage, messages[0].usage);
  if (flush) await host.ctx.sessions.flush(host.ctx.sessions.get(sessionId));
  const log = await host.ctx.sessionPersistence.open(sessionId, 'read');
  try { assert.deepEqual((await log.read()).events.map(eventView).filter(Boolean), events); }
  finally { await log.close(); }
  return {sessionId, asOfSeq: projection.asOfSeq, events, usage: messages[0].usage};
}

function assertRoute(usage, plan, descriptor) {
  assert.equal(usage.inputTokens, 8); assert.equal(usage.outputTokens, 2); assert.equal(usage.totalTokens, 10);
  const route = usage.route;
  assert.equal(route.provider, plan.provider); assert.equal(route.model, plan.newId);
  assert.equal(route.origin, plan.origin); assert.equal(route.contextWindow, 8192);
  assert.ok(Number.isSafeInteger(route.at) && route.at >= plan.beforePrompt && route.at <= plan.receivedAt);
  assertPrice(route.pricing, plan);
  assert.deepEqual(route.pricing, descriptor.pricing, 'The settled native route must carry the formal model description price');
  assert.ok(Math.abs(usage.estimatedCost.amount - 0.038) <= Number.EPSILON);
  assert.equal(usage.estimatedCost.currency, 'CAD'); assert.equal(usage.estimatedCost.perTokens, 1000);
  assert.deepEqual(usage.estimatedCost.rate, descriptor.pricing);
  assert.equal(usage.estimatedCost.revision, descriptor.pricing.revision);
  assert.equal(usage.estimatedCost.at, route.at);
  assert.equal(owns(usage, 'reportedCost'), false, 'The controlled wire reports tokens, not a billed charge');
}

async function sample(name) {
  // DOM/ARIA and the actual screenshot are passive observations, never page scripts or altered UI.
  await page.screenshot({path: join(root, name + '.private.png'), fullPage: true});
  await writeFile(join(root, name + '.private.aria.txt'), await page.locator('body').ariaSnapshot(), {flag: 'wx', mode: 0o600});
  actions.push({at: Date.now(), observation: name});
}

async function click(locator, name) {
  await locator.click();
  actions.push({at: Date.now(), action: 'click', control: name});
}

function requestFrame(request) {
  if (request.method() !== 'POST' || !new URL(request.url()).pathname.startsWith('/api/')) return;
  return request.postDataJSON();
}

async function responseFrame(response, method) {
  assert.equal(response.status(), 200);
  const request = requestFrame(response.request()), frame = await response.json();
  assert.equal(request.method, method); assert.equal(frame.type, 'server-response');
  assert.equal(frame.rpcId, request.rpcId); assert.equal(frame.result.ok, true);
  const record = {method, request, response: frame};
  uiResponses.push(record);
  return record;
}

async function browserJourney(plan, url) {
  const loaded = await import(pathToFileURL(process.env.GXDE_PICKER_PLAYWRIGHT).href);
  const {chromium} = loaded.default ?? loaded;
  browser = await chromium.launchPersistentContext(join(home, 'chromium-profile'), {
    executablePath: process.env.GXDE_PICKER_CHROMIUM, headless: true, locale: 'en-US',
    viewport: {width: 1440, height: 1000}, serviceWorkers: 'block',
    args: ['--no-sandbox', '--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  });
  browser.setDefaultTimeout(12000);
  const browserVersion = browser.browser().version();
  const blocked = [];
  await browser.route('**/*', route => {
    if (new URL(route.request().url()).origin === url.origin) return route.continue();
    blocked.push(route.request().url()); return route.abort('blockedbyclient');
  });
  await browser.tracing.start({screenshots: true, snapshots: true, sources: false}); traceStarted = true;
  page = browser.pages()[0] ?? await browser.newPage();
  page.on('request', request => {
    const frame = requestFrame(request);
    if (frame?.method === 'settings/mutate' || frame?.method === 'llm/discoverModels') {
      uiRequests.push({at: Date.now(), stage, frame});
    }
  });
  stage = 'owner-browser-login';
  await page.goto(url.href, {waitUntil: 'domcontentloaded'});
  const cookies = await browser.cookies(url.origin);
  const ownerCookie = cookies.find(cookie => cookie.name.startsWith('dsh-auth-'));
  assert.ok(ownerCookie, 'Only the stock owner-login redirect may establish browser authority');
  assert.equal(new URL(page.url()).origin, url.origin);
  assert.equal(new URL(page.url()).search, '', 'The owner-login secret must be consumed before screenshots');
  rpc = client(ownerCookie.name + '=' + ownerCookie.value, url.origin);
  actions.push({at: Date.now(), action: 'owner-login', cookieEstablished: true});
  const welcome = page.getByRole('heading', {name: 'Preview Notice', exact: true});
  await page.addLocatorHandler(welcome, () => click(page.getByRole('button', {name: 'Continue', exact: true}), 'Continue (stock preview notice)'));
  stage = 'open-model-settings';
  const launcher = page.getByRole('button', {name: /^(Account menu|Settings)$/}).first();
  await launcher.waitFor();
  const label = await launcher.getAttribute('aria-label');
  await click(launcher, label);
  if (label === 'Account menu') await click(page.getByRole('menuitem', {name: 'Settings', exact: true}), 'Settings menu item');
  const settings = page.getByRole('dialog', {name: 'Settings', exact: true});
  await settings.waitFor();
  await click(settings.getByRole('button', {name: 'Models', exact: true}), 'Models settings section');
  const before = await ownerView(plan);
  assert.equal(before.value.models.length, 1);
  assert.partialDeepStrictEqual(before.value.models[0], plan.retained);
  await click(settings.getByRole('button', {name: /^Edit .*Picker fixture/}), 'Edit Picker fixture');
  await click(settings.locator('summary').filter({hasText: 'Customized settings'}), 'Customized settings');
  await sample('01-before-fetch');
  const ownerWrites = () => uiRequests.filter(row => row.frame.method === 'settings/mutate'
    && row.frame.payload.args.ns === before.owner.settingsNs);
  assert.equal(ownerWrites().length, 0);
  stage = 'stock-fetch';
  const discoveryResponse = page.waitForResponse(response => requestFrame(response.request())?.method === 'llm/discoverModels');
  await click(settings.getByRole('button', {name: 'Fetch available models', exact: true}), 'Fetch available models');
  const discovery = await responseFrame(await discoveryResponse, 'llm/discoverModels');
  assert.equal(discovery.request.payload.args.settingsNs, before.owner.settingsNs);
  const candidates = discovery.response.result.value;
  const selected = candidates.find(model => model.id === plan.newId);
  assert.ok(selected); assertPrice(selected.pricing, plan); assert.equal(selected.priceDescription, plan.description);
  const foreign = candidates.find(model => model.id === plan.foreignId);
  assert.ok(foreign); assert.equal(owns(foreign, 'pricing'), false, 'Discovery must refuse a different origin\'s quote');
  const picker = page.getByRole('dialog', {name: 'Choose models', exact: true});
  await picker.waitFor();
  assert.equal(await picker.getByRole('checkbox', {name: plan.retained.id, exact: true}).isChecked(), true);
  const checkbox = picker.getByRole('checkbox', {name: plan.newId, exact: true});
  assert.equal(await checkbox.isChecked(), false, 'The new model must not already be configured or selected');
  await sample('02-fetched-unselected');
  stage = 'stock-select';
  await checkbox.check();
  actions.push({at: Date.now(), action: 'check', control: plan.newId});
  assert.equal(await checkbox.isChecked(), true);
  for (const id of [plan.skippedId, plan.foreignId]) assert.equal(await picker.getByRole('checkbox', {name: id, exact: true}).isChecked(), false);
  await sample('03-picked');
  await click(picker.getByRole('button', {name: 'Update list', exact: true}), 'Update list');
  await picker.waitFor({state: 'hidden'});
  assert.equal(await settings.getByRole('textbox', {name: 'Model ID 2', exact: true}).inputValue(), plan.newId);
  const draft = await ownerView(plan);
  assert.deepEqual(draft, before, 'Confirming the picker edits a draft only; the native owner must be unchanged until commit');
  assert.equal(ownerWrites().length, 0);
  await sample('04-draft-before-commit');
  stage = 'stock-save';
  // The stock package labels this action Apply; some distributions use Save. Record the real label.
  const commitButton = settings.getByRole('button', {name: /^(Save|Apply)$/});
  const commitLabel = (await commitButton.innerText()).trim();
  const savedResponse = page.waitForResponse(response => {
    const frame = requestFrame(response.request());
    return frame?.method === 'settings/mutate' && frame.payload.args.ns === before.owner.settingsNs;
  });
  await click(commitButton, commitLabel);
  const mutation = await responseFrame(await savedResponse, 'settings/mutate');
  assert.equal(mutation.request.payload.args.expectedRevision, before.revision);
  await settings.getByRole('status').filter({hasText: /^Saved .*Picker fixture/}).waitFor();
  const after = await ownerView(plan);
  assert.notEqual(after.revision, before.revision);
  assert.deepEqual(after.owner, before.owner);
  assert.equal(ownerWrites().length, 1, 'Exactly one stock owner commit, not a hidden test-side write');
  assert.equal(after.value.models.length, 2);
  assert.deepEqual(after.value.models.find(model => model.id === plan.retained.id), before.value.models[0],
    'A kept row must retain its entire effective configuration, not the newly discovered quote');
  const adopted = after.value.models.find(model => model.id === plan.newId);
  const expected = {id: selected.id, name: selected.name, contextWindow: selected.contextWindow,
    maxTokens: selected.maxTokens, input: selected.inputModalities, pricing: selected.pricing, priceDescription: selected.priceDescription};
  assert.partialDeepStrictEqual(adopted, expected);
  assert.partialDeepStrictEqual(after.user.models.find(model => model.id === plan.newId), expected);
  assertPrice(adopted.pricing, plan);
  assert.equal(adopted.priceDescription, plan.description);
  await sample('05-committed');
  assert.equal(plan.gets, 1); assert.equal(plan.posts, 0); assert.equal(plan.rejected, 0);
  assert.deepEqual(blocked, [], 'The stock browser must not request a non-Host origin');
  return {before, after, selected, discovery, mutation, commitLabel, browserVersion};
}

try {
  await setupHome();
  let plan, checkpoint;
  if (reopening) {
    checkpoint = JSON.parse(await readFile(join(root, 'checkpoint.private.json'), 'utf8'));
    plan = checkpoint.plan;
  } else {
    receiver = await startReceiver(); plan = receiver.plan;
    stage = 'native-provider-bootstrap'; await seed(plan);
  }
  fence = networkBoundary();
  if (!reopening) fence.add(plan.origin);
  stage = reopening ? 'cold-stock-launch' : 'stock-launch';
  const {startHost} = await import(pathToFileURL(join(installation, 'scripts/start-host.mjs')).href);
  host = await startHost({patchFiles: [join(home, 'picker-overlay.private.json')], args: ['--port', '0']});
  assert.ok(host.ctx.settings.writable && host.ctx.gxdeWorkspace);
  const url = new URL(host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl()));
  fence.add(url.origin);
  let streamCalls = 0;
  const streamUsages = [], nativeEvents = [];
  releases.push(host.ctx.on('llm/stream', async function* (_options, next) {
    streamCalls++;
    for await (const chunk of next()) { if (chunk.type === 'usage') streamUsages.push(structuredClone(chunk.usage)); yield chunk; }
  }, {global: true, prepend: true}));
  releases.push(host.ctx.on('session/event', (session, event) => {
    const view = eventView(event); if (view) nativeEvents.push({sessionId: session.id, event: view});
  }, {global: true}));
  if (reopening) {
    stage = 'cold-owner-login';
    const login = await fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
    assert.ok([302, 303].includes(login.status));
    const cookie = login.headers.getSetCookie().map(line => line.split(';')[0]).find(line => line.startsWith('dsh-auth-'));
    assert.ok(cookie); await login.body?.cancel(); rpc = client(cookie, url.origin);
    stage = 'cold-public-projection';
    const session = await sessionView(checkpoint.session.sessionId);
    assert.deepEqual(session, checkpoint.session);
    stage = 'cold-owner-and-model-description';
    const owner = await ownerView(plan);
    const descriptor = await host.ctx.llm.resolveModelInfo(plan.provider, plan.newId, AbortSignal.timeout(5000));
    assert.deepEqual(descriptor, checkpoint.descriptor); assertPrice(descriptor.pricing, plan);
    assert.equal(descriptor.priceDescription, plan.description); assertRoute(session.usage, plan, descriptor);
    assert.equal(streamCalls, 0); assert.equal(fence.state.blocked, 0);
    await json('reopen.private.json', {pid: process.pid, phase, owner, descriptor, session,
      inferenceRequests: 0, streamCalls, network: fence.state,
      proof: 'New process; old receiver is gone; only Host-origin I/O allowed; no pricing reconstruction or resend.'});
  } else {
    const ui = await browserJourney(plan, url);
    stage = 'formal-model-description';
    const descriptor = await host.ctx.llm.resolveModelInfo(plan.provider, plan.newId, AbortSignal.timeout(5000));
    assert.equal(descriptor.provider, plan.provider); assert.equal(descriptor.id, plan.newId);
    assertPrice(descriptor.pricing, plan); assert.equal(descriptor.priceDescription, ui.selected.priceDescription);
    assert.equal(descriptor.context.contextWindow, 8192);
    stage = 'one-native-inference';
    const created = await rpc('workspace/create', {request: {path: workspace}});
    const {sessionId} = await rpc('session/create', {request: {workspaceId: created.workspace.workspaceId, agentPreset: 'standard'}});
    await rpc('session/selectModel', {request: {sessionId, provider: plan.provider, model: plan.newId}});
    plan.beforePrompt = Date.now();
    const accepted = await rpc('session/prompt', {request: {sessionId, requestId: randomUUID(), mode: 'queue',
      content: [{type: 'text', text: 'Return the controlled picker response.'}]}});
    assert.equal(accepted.accepted, true);
    assert.equal((await rpc('session/wait', {request: {sessionId, timeoutMs: 6500}})).reason, 'idle');
    const session = await sessionView(sessionId, true);
    assertRoute(session.usage, plan, descriptor);
    assert.partialDeepStrictEqual(session.events.find(event => event.type === 'assistant/message').source,
      {kind: 'model', provider: plan.provider, model: plan.newId});
    assert.deepEqual(nativeEvents.filter(row => row.sessionId === sessionId).map(row => row.event), session.events);
    assert.equal(streamCalls, 1); assert.ok(streamUsages.length > 0);
    for (const usage of streamUsages) assert.deepEqual(usage.route, session.usage.route);
    assert.equal(plan.gets, 1); assert.equal(plan.posts, 1); assert.equal(plan.rejected, 0);
    assert.equal(fence.state.blocked, 0);
    assert.deepEqual(await ownerView(plan), ui.after, 'Inference must not rewrite the stock picker configuration');
    const record = {pid: process.pid, phase, ...ui, descriptor, session, nativeEvents, streamUsages,
      discoveryRequests: plan.gets, inferenceRequests: plan.posts, streamCalls, network: fence.state,
      modelDescriptionRead: 'ctx.llm.resolveModelInfo, unchanged installed service',
      inferenceDriver: 'Authenticated native session APIs; model configuration was written only by browser controls'};
    await json('write.private.json', record);
    await json('checkpoint.private.json', {plan, after: ui.after, descriptor, session});
    await json('receiver.private.json', plan);
  }
} catch (error) {
  failure = {stage, message: error.message, stack: error.stack, network: fence?.state};
  if (page) { try { await sample('failure-' + stage); } catch (captureError) { failure.captureError = captureError.message; } }
} finally {
  const cleanupErrors = [];
  if (!reopening) {
    try { await json('ui-actions.private.json', {actions, requests: uiRequests, responses: uiResponses}); }
    catch (error) { cleanupErrors.push(error.message); }
  }
  if (traceStarted) {
    try { await browser.tracing.stop({path: join(root, 'browser-trace.private.zip')}); }
    catch (error) { cleanupErrors.push(error.message); }
  }
  try { await browser?.close(); } catch (error) { cleanupErrors.push(error.message); }
  for (const release of releases.reverse()) release();
  try { await host?.shutdown.shutdown(0); } catch (error) { cleanupErrors.push(error.message); }
  if (receiver) {
    receiver.server.closeAllConnections();
    await new Promise(resolveClose => receiver.server.close(resolveClose));
  }
  fence?.restore();
  if (cleanupErrors.length) failure = {...failure, stage: failure?.stage ?? 'cleanup', cleanupErrors};
  if (failure) { await json(phase + '-failure.private.json', failure); process.exitCode = 1; }
}
