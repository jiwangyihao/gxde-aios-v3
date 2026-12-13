// Linux: node test/installed-voice-input.mjs HOST_ROOT CHROMIUM NEW_PRIVATE_OUTPUT
// Only stock Web controls drive dictation and Send. No recording device, model
// assets, audio shim, page injection or external network is required.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readlinkSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { networkInterfaces, tmpdir } from 'node:os';
import { basename, dirname, join, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { contextHome } from './context-host.mjs';

const hostDir = '/mnt/host', testDir = '/mnt/qa', home = '/tmp/home', out = '/mnt/results';
const node = `${hostDir}/node_modules/node/bin/node`;
const bundle = '@deepseek-ai/dsh-experimental-voice-input-bundle';
const draft = 'Keep this draft', message = draft + ' as text only.', reply = 'Local text received.';
const model = { provider: 'voice-check', model: 'private-text' };
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const save = (file, value) => writeFileSync(file, JSON.stringify(value, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
const load = file => JSON.parse(readFileSync(file));

function server(host, chrome, output) {
  host = realpathSync(host);
  chrome = realpathSync(chrome);
  output = resolve(output);
  assert.equal(load(join(host, 'gxde-host-runtime.json')).versions['@deepseek-ai/dsh'], '0.2.2-rc.1');
  assert.ok(['chrome', 'chromium', 'headless_shell'].includes(basename(chrome)));
  for (const input of [host, dirname(chrome), import.meta.dirname]) assert.ok(!output.startsWith(input + sep));
  mkdirSync(output, { mode: 0o700 });
  const scratch = mkdtempSync(join(tmpdir(), 'voice-system-'));
  try {
    writeFileSync(join(scratch, 'passwd'), 'qa:x:1000:1000::/tmp/home:/bin/sh\n');
    writeFileSync(join(scratch, 'group'), 'qa:x:1000:\n');
    const args = ['--unshare-all', '--unshare-user', '--uid', '1000', '--gid', '1000', '--cap-drop', 'ALL',
      '--die-with-parent', '--new-session', '--clearenv', '--ro-bind', '/usr', '/usr',
      '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
      '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
      '--dir', '/etc', '--ro-bind', join(scratch, 'passwd'), '/etc/passwd', '--ro-bind', join(scratch, 'group'), '/etc/group',
      '--ro-bind-try', '/etc/ld.so.cache', '/etc/ld.so.cache', '--ro-bind-try', '/etc/fonts', '/etc/fonts',
      '--ro-bind', host, hostDir, '--ro-bind', dirname(chrome), '/mnt/browser', '--dir', testDir,
      '--ro-bind', import.meta.filename, `${testDir}/voice.mjs`,
      '--ro-bind', join(import.meta.dirname, 'context-host.mjs'), `${testDir}/context-host.mjs`, '--bind', output, out,
      '--chdir', '/tmp', '--setenv', 'HOME', home, '--setenv', 'DSH_HOME', home + '/dsh',
      '--setenv', 'DSH_AGENTS_HOME', home + '/agents', '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'LANG', 'C.UTF-8'];
    for (const ns of ['user', 'net', 'mnt', 'pid']) args.push('--setenv', `OUTER_${ns}`, readlinkSync(`/proc/self/ns/${ns}`));
    args.push('--', '/usr/bin/setpriv', '--no-new-privs', node, `${testDir}/voice.mjs`, 'inside', basename(chrome));
    const result = spawnSync('/usr/bin/bwrap', args, { stdio: ['ignore', 'inherit', 'inherit'], timeout: 80000 });
    save(join(output, 'outer.json'), { code: result.status, signal: result.signal });
    assert.ifError(result.error);
    assert.equal(result.signal, null);
    process.exitCode = result.status;
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}

function isolated() {
  assert.equal(process.getuid(), 1000);
  assert.equal(process.execPath, node);
  assert.equal(import.meta.filename, `${testDir}/voice.mjs`);
  assert.equal(process.env.HOME, home);
  for (const ns of ['user', 'net', 'mnt', 'pid']) {
    const outer = process.env[`OUTER_${ns}`];
    const inner = readlinkSync(`/proc/self/ns/${ns}`);
    assert.ok(outer && outer !== inner && inner === readlinkSync(`/proc/1/ns/${ns}`));
  }
  assert.match(readFileSync('/proc/self/status', 'utf8'), /^NoNewPrivs:\s+1$/m);
  assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
  assert.equal(readFileSync('/proc/net/route', 'utf8').trim().split('\n').length, 1);
  for (const path of ['/dev/snd', '/dev/audio', '/dev/dsp', '/dev/video0', '/run/user', '/run/pulse']) assert.ok(!existsSync(path));
  for (const key of ['DISPLAY', 'WAYLAND_DISPLAY', 'PULSE_SERVER', 'PIPEWIRE_REMOTE', 'DBUS_SESSION_BUS_ADDRESS']) {
    assert.equal(process.env[key], undefined);
  }
}

function inside(executable) {
  isolated();
  mkdirSync(home, { mode: 0o700 });
  const results = [];
  for (const phase of ['enable', 'browser']) {
    const child = spawnSync(node, [import.meta.filename, phase, executable], {
      cwd: home, stdio: 'ignore', timeout: phase === 'enable' ? 15000 : 55000,
    });
    save(join(out, `${phase}-exit.json`), { code: child.status, signal: child.signal });
    assert.ifError(child.error);
    const result = load(join(out, `${phase}.json`));
    console.log(JSON.stringify({ phase, status: result.status, stage: result.stage, code: child.status }));
    assert.equal(child.status, 0, phase);
    assert.equal(result.status, 'passed', phase);
    results.push(result);
  }
  assert.notEqual(results[0].pid, results[1].pid);
  assert.equal(results[1].activation, results[0].bundle);
}

// A controlled text-only OpenAI-compatible endpoint. The browser must never
// contact this listener directly; its only permitted origin is the real Host.
async function listen(report) {
  const server = createServer(async (req, res) => {
    const hit = { stage: report.stage, accepted: false };
    report.receipts.push(hit);
    try {
      assert.equal(req.method, 'POST');
      assert.equal(req.url, '/v1/chat/completions');
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        assert.ok(size <= 262144);
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks));
      assert.equal(body.model, model.model);
      assert.equal(body.stream, true);
      // A provider's user-role rows can include Host context. Match the
      // typed text here and reconcile every row with its session source below.
      const users = body.messages.filter(row => row.role === 'user').map(({ content }) =>
        typeof content === 'string' ? content : content.map(part => {
          assert.equal(part.type, 'text');
          return part.text;
        }).join(''));
      report.wireUserHashes = users.map(hash);
      const typed = users.indexOf(message);
      assert.ok(typed >= 0 && typed === users.lastIndexOf(message));
      hit.textSha256 = report.wireUserHashes[typed];
      assert.equal(report.receipts.length, 1);
      assert.equal(hit.stage, 'send');
      hit.accepted = true;
      const chunk = (delta, finish_reason) => 'data: ' + JSON.stringify({ id: 'local-voice-check',
        object: 'chat.completion.chunk', created: 1, model: model.model, choices: [{ index: 0, delta, finish_reason }] }) + '\n\n';
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache' });
      res.end(chunk({ role: 'assistant', content: reply }, null) + chunk({}, 'stop') + 'data: [DONE]\n\n');
    } catch (error) {
      hit.failure = { kind: error.name, line: error.stack?.match(/voice\.mjs:(\d+:\d+)/)?.[1] };
      res.writeHead(400).end();
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  return server;
}

async function start(receiver) {
  const disabled = ['hmr', 'session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
    'workspace-changes', 'directory-picker', 'open-in-app', 'ds-harness-remote', 'gxde-plugin-remote-companion', 'dsh-go-bridge'];
  const patches = [...disabled.map(id => ({ id, disabled: true })),
    { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
    { id: 'session-controller', config: { nativeOpen: false } }];
  if (receiver) {
    const keyRef = 'GXDE_VOICE_LOOPBACK';
    process.env[keyRef] = randomUUID();
    patches.push({ id: 'agent-default-model', config: model }, { id: 'llm-pi-ai', config: { providers: {
      [model.provider]: { displayName: 'Private text', api: 'openai-completions', apiKeyEnv: keyRef,
        baseURL: `http://127.0.0.1:${receiver.address().port}/v1`, retryPolicy: { mode: 'normal', maxRetries: 0 },
        models: [{ id: model.model, name: 'Private text', input: ['text'], contextWindow: 32768, maxTokens: 128 }] },
    } } }, { id: 'preset-standard', config: { id: 'standard', name: 'Local text', plugins: [
      { id: 'persona', name: '@deepseek-ai/dsh-persona', config: { prefix: 'Answer briefly.', complete: true, includeRuntimeContext: false } },
    ] } });
  }
  const file = join(home, receiver ? 'client.patch.json' : 'enable.patch.json');
  save(file, patches);
  const { startHost } = await import(pathToFileURL(join(hostDir, 'scripts/start-host.mjs')));
  return startHost({ patchFiles: [file], args: ['--port', '0'] });
}

// Chromium's precise coverage is passive: no patched media methods, extra
// controls, synthetic grants or injected application state. Check the actual
// instance methods in the installed voice module, not just the absence of RPCs.
function recordingCoverage(entries) {
  const modules = entries.filter(e => e.source?.includes('function VoiceSetupDialog('));
  assert.equal(modules.length, 1);
  const [{ source, functions }] = modules;
  const calls = {};
  for (const [name, signature] of Object.entries({
    dialog: 'function VoiceSetupDialog(', input: 'function VoiceInput(',
    capture: 'async start(onError)', microphone: 'async preview(onError)',
  })) {
    const offset = source.indexOf(signature);
    assert.ok(offset >= 0, name);
    const ranges = functions.map(fn => fn.ranges[0]).filter(r => r.startOffset >= offset &&
      r.startOffset < offset + signature.length && r.endOffset > offset + signature.length);
    assert.equal(ranges.length, 1, name);
    calls[name] = ranges[0].count;
  }
  assert.ok(calls.dialog > 0 && calls.input > 0);
  assert.equal(calls.capture, 0);
  assert.equal(calls.microphone, 0);
  return { ...calls, sourceSha256: hash(source) };
}

async function browserJourney(ctx, executable, report) {
  const require = createRequire(join(hostDir, 'package.json'));
  const { chromium } = require('playwright');
  const login = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  assert.ok(login.protocol === 'http:' && login.hostname === '127.0.0.1' && login.port);
  const origin = login.origin;
  const traffic = report.traffic = { prompts: [], speech: [], otherOrigins: 0, streams: 0 };
  function observe(method) {
    if (method === 'session/prompt' || method === 'subagent/prompt') traffic.prompts.push({ method, stage: report.stage });
    if (method.startsWith('speech/')) traffic.speech.push({ method, stage: report.stage });
  }
  const release = ctx.on('connection/request', (request, _response, next) => {
    const path = new URL(request.url, origin).pathname;
    if (path.startsWith('/api/')) observe(path.slice(5));
    return next();
  });
  const unhook = ctx.on('llm/stream', async function* (_options, next) {
    traffic.streams++;
    yield* next();
  }, { global: true, prepend: true });
  report.stage = 'private-chromium';
  const server = await chromium.launchServer({
    executablePath: join('/mnt/browser', executable), host: '127.0.0.1', headless: true, timeout: 15000,
    env: { HOME: home, TMPDIR: join(home, 'tmp'), XDG_RUNTIME_DIR: join(home, 'runtime'),
      XDG_CACHE_HOME: join(home, 'cache'), XDG_CONFIG_HOME: join(home, 'config'), PATH: '/usr/bin:/bin', LANG: 'C.UTF-8' },
    args: ['--disable-audio-input', '--disable-audio-output', '--no-proxy-server', '--disable-background-networking',
      '--disable-component-update', '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  });
  let browser, page;
  try {
    browser = await chromium.connect(server.wsEndpoint());
    report.browser = { version: browser.version(), pid: server.process().pid };
    const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1440, height: 960 },
      acceptDownloads: false, serviceWorkers: 'block' });
    assert.deepEqual(await context.cookies(), []);
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin === origin) return route.continue();
      traffic.otherOrigins++;
      return route.abort('blockedbyclient');
    });
    report.stage = 'login';
    const auth = await context.request.get(login.href, { maxRedirects: 0, timeout: 6000 });
    assert.ok([302, 303].includes(auth.status()));
    await auth.dispose();
    assert.ok((await context.cookies(origin)).some(c => c.httpOnly && c.name.startsWith('dsh-auth-')));
    const rpc = async (method, args) => {
      assert.ok(['workspace/create', 'session/events', 'session/wait'].includes(method));
      const rpcId = randomUUID();
      const response = await context.request.post(`${origin}/api/${method}`, { timeout: 9500,
        data: { type: 'client-request', method, rpcId, payload: { args } } });
      assert.equal(response.status(), 200, method);
      const frame = await response.json();
      await response.dispose();
      assert.equal(frame.rpcId, rpcId);
      assert.equal(frame.result.ok, true, method);
      return frame.result.value;
    };
    report.stage = 'create-workspace';
    await rpc('workspace/create', { request: { path: join(home, 'workspace') } });
    page = await context.newPage();
    page.setDefaultTimeout(6500);
    await page.coverage.startJSCoverage({ resetOnNavigation: false, reportAnonymousScripts: true });
    const clientPrompts = report.clientPrompts = [];
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (path === '/api/session/prompt' || path === '/api/subagent/prompt') {
        const payload = request.postDataJSON().payload.args.request;
        clientPrompts.push({ path, stage: report.stage, sessionId: payload.sessionId, requestId: payload.requestId,
          content: payload.content.map(part => ({ type: part.type, sha256: hash(part.text ?? '') })) });
      }
    });
    page.on('websocket', socket => {
      if (new URL(socket.url()).host !== login.host) traffic.otherOrigins++;
      socket.on('framesent', ({ payload }) => {
        if (typeof payload !== 'string') return;
        let frame;
        try { frame = JSON.parse(payload); } catch { return; }
        if (frame.type !== 'open' || typeof frame.endpoint !== 'string') return;
        observe(frame.endpoint);
        if (['session/prompt', 'subagent/prompt'].includes(frame.endpoint)) clientPrompts.push({ path: frame.endpoint, stage: report.stage });
      });
    });
    for (const [name, action] of [['Preview Notice', 'Continue'], ['Add an API key to get started', 'Configure later']]) {
      const dialog = page.getByRole('dialog', { name, exact: true });
      await page.addLocatorHandler(dialog, () => dialog.getByRole('button', { name: action, exact: true }).click(), { times: 1 });
    }
    report.stage = 'workspace-picker';
    await page.goto(origin + '/', { waitUntil: 'domcontentloaded' });
    const button = name => page.getByRole('button', { name, exact: true });
    await button('Choose workspace').click();
    await page.getByRole('menu').getByText('workspace', { exact: true }).click();
    const selected = page.locator('[role="treeitem"][data-row-key^="session:"][aria-selected="true"]');
    await selected.waitFor({ state: 'visible' });
    // Opening a workspace can create a new provisional conversation. Observe
    // the one the client actually selected, not a separately created session.
    const rowKey = await selected.getAttribute('data-row-key');
    assert.match(rowKey, /^session:session-[\w-]+$/);
    const sessionId = rowKey.slice('session:'.length);
    report.sessionId = sessionId;
    const events = async () => {
      const result = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 64 } });
      assert.equal(result.hasMore, false);
      return result.records.filter(row => row.type === 'event').map(({ event }) => {
        const { type, seq, data } = event;
        const row = { type, seq };
        if (type === 'user/message') {
          row.source = data.source.kind;
          row.requestId = data.source.rpcId;
          row.textSha256 = hash(data.content.map(part => {
            assert.equal(part.type, 'text');
            return part.text;
          }).join(''));
        }
        if (type === 'turn/end') row.reason = data.reason.kind;
        return row;
      });
    };
    const composer = page.locator('[data-composer-input][contenteditable="true"]');
    const trigger = button('Open voice input setup');
    const dialog = page.getByRole('dialog', { name: 'Set up voice input before recording', exact: true });
    const capture = async label => {
      assert.equal(new URL(page.url()).origin, origin);
      await page.screenshot({ path: join(out, label + '.png') });
      const value = await composer.textContent();
      const snapshot = { label, textSha256: hash(value), setupVisible: await dialog.isVisible(),
        activity: await page.locator('[data-voice-activity]').count(), session: await selected.getAttribute('data-row-key'),
        prompts: clientPrompts.length, hostPrompts: traffic.prompts.length, streams: traffic.streams, hits: report.receipts.length };
      report.observations.push(snapshot);
      assert.equal(snapshot.session, `session:${sessionId}`);
      assert.equal(snapshot.activity, 0);
      if (label !== 'reply') {
        assert.equal(snapshot.setupVisible, label === 'setup');
        assert.equal(value, label === 'continued' ? message : draft);
        assert.deepEqual([snapshot.prompts, snapshot.hostPrompts, snapshot.streams, snapshot.hits], [0, 0, 0, 0]);
      }
    };
    report.stage = 'draft';
    await composer.click();
    await composer.pressSequentially(draft);
    await trigger.waitFor({ state: 'visible' });
    assert.equal(await trigger.getAttribute('aria-haspopup'), 'dialog');
    report.microphone = await page.evaluate(async () => (await navigator.permissions.query({name: 'microphone'})).state);
    assert.notEqual(report.microphone, 'granted');
    await capture('draft');
    report.stage = 'voice-setup';
    await trigger.click();
    await dialog.waitFor({ state: 'visible' });
    await dialog.getByText(/First use requires downloading and preparing local recognition models/).waitFor();
    // Visibility alone includes the first, nearly transparent fade-in frame.
    await dialog.evaluate(async element => {
      await new Promise(requestAnimationFrame);
      const transitions = [];
      for (let node = element; node; node = node.parentElement) {
        for (const animation of node.getAnimations()) {
          if (Number.isFinite(animation.effect?.getComputedTiming().endTime)) transitions.push(animation.finished);
        }
      }
      await Promise.all(transitions);
    });
    await capture('setup');
    report.stage = 'cancel';
    await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await capture('cancelled');
    report.stage = 'continue-text';
    await composer.click();
    await composer.press('End');
    await composer.pressSequentially(message.slice(draft.length));
    await capture('continued');
    report.before = await events();
    assert.ok(!report.before.some(e => ['turn/start', 'user/message', 'assistant/message', 'tool/call'].includes(e.type)));
    assert.equal(report.receipts.length, 0);
    report.stage = 'send';
    await button('Send message').click();
    await page.getByText(reply, { exact: true }).first().waitFor({ state: 'visible' });
    assert.equal((await rpc('session/wait', { request: { sessionId, timeoutMs: 6000 } })).reason, 'idle');
    await capture('reply');
    report.after = await events();
    report.stage = 'recording-coverage';
    report.coverage = recordingCoverage(await page.coverage.stopJSCoverage());
    await context.close();
    report.stage = 'submission-correlation';
    assert.equal(traffic.otherOrigins, 0);
    assert.ok(traffic.speech.some(x => x.method === 'speech/follow'));
    assert.ok(traffic.speech.every(x => ['speech/follow', 'speech/catalog'].includes(x.method)));
    assert.deepEqual(traffic.prompts, [{ method: 'session/prompt', stage: 'send' }]);
    const users = report.after.filter(row => row.type === 'user/message');
    const submissions = users.filter(row => row.source === 'user');
    assert.equal(submissions.length, 1);
    const [{ requestId, textSha256 }] = submissions;
    assert.ok(requestId);
    assert.equal(textSha256, hash(message));
    assert.deepEqual(report.wireUserHashes, users.map(row => row.textSha256));
    // The stock agent loop appends its runtime snapshot as a user/message,
    // but only the actual submission carries a client request ID.
    assert.ok(users.every(row => row.source === 'user' ||
      (row.source === 'runtime-context' && row.requestId === undefined)));
    assert.deepEqual(clientPrompts, [{ path: '/api/session/prompt', stage: 'send', sessionId, requestId,
      content: [{ type: 'text', sha256: hash(message) }] }]);
    assert.equal(traffic.streams, 1);
    assert.deepEqual(report.receipts, [{ stage: 'send', accepted: true, textSha256: hash(message) }]);
    for (const type of ['turn/start', 'assistant/message', 'turn/end']) assert.equal(report.after.filter(e => e.type === type).length, 1, type);
    assert.equal(report.after.find(e => e.type === 'turn/end').reason, 'completed');
    assert.ok(!report.after.some(e => e.type === 'tool/call'));
  } catch (error) {
    if (page && !page.isClosed() && new URL(page.url()).origin === origin) {
      await page.screenshot({ path: join(out, 'failure.png') });
    }
    throw error;
  } finally {
    release();
    unhook();
    await browser?.close();
    await server.close();
    report.browserExit = { code: server.process().exitCode, signal: server.process().signalCode };
    assert.deepEqual(report.browserExit, { code: 0, signal: null });
  }
}

async function exercise(phase, executable) {
  isolated();
  const enabling = phase === 'enable';
  await contextHome(enabling ? 'restartable' : 'reopen');
  const report = { phase, pid: process.pid, node: process.version, status: 'failed', stage: 'start', receipts: [], observations: [] };
  let host, receiver;
  try {
    if (!enabling) receiver = await listen(report);
    host = await start(receiver);
    const { ctx } = host;
    const manager = ctx.get('pluginManager');
    const row = (await manager.listBundles()).find(item => item.name === bundle);
    assert.ok(row?.official && row.availability === 'installation' && !row.error);
    report.bundle = row.name;
    report.version = row.version;
    if (enabling) {
      report.stage = 'enable';
      const result = await manager.setBundleEnabled(bundle, true);
      report.application = result.application;
      assert.ok(result.changed && !result.error && ['restart-required', 'applied'].includes(result.application));
    } else {
      report.stage = 'cold-voice';
      assert.ok(row.enabled && ctx.get('profileContext').startedBundles.includes(bundle));
      report.activation = row.name;
      const speech = ctx.get('speechController');
      for await (const catalog of speech.follow(AbortSignal.timeout(4000))) {
        const provider = catalog.providers.find(p => p.id === catalog.selection.providerId);
        if (provider.preparation.phase === 'checking') continue;
        report.provider = { id: provider.id, location: provider.location, state: provider.preparation.phase };
        break;
      }
      assert.deepEqual(report.provider, { id: 'sensevoice-local', location: 'host-local', state: 'unprepared' });
      await browserJourney(ctx, executable, report);
      assert.equal(speech.catalog().providers.find(p => p.id === report.provider.id).preparation.phase, 'unprepared');
    }
    report.stage = 'complete';
    report.status = 'passed';
  } catch (error) {
    // Errors may contain a login capability: retain only the assertion site.
    report.failure = { kind: error.name, line: error.stack?.match(/voice\.mjs:(\d+:\d+)/)?.[1] };
    process.exitCode = 1;
  } finally {
    if (receiver) {
      receiver.closeAllConnections();
      await new Promise(resolve => receiver.close(resolve));
    }
    save(join(out, phase + '.json'), report);
    if (host) await host.shutdown.shutdown(report.status === 'passed' ? 0 : 1);
  }
}

const [, , mode, executable, output] = process.argv;
if (mode === 'inside') inside(executable);
else if (mode === 'enable' || mode === 'browser') await exercise(mode, executable);
else server(mode, executable, output);
