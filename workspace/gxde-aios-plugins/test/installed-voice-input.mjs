// Linux: node test/installed-voice-input.mjs HOST_ROOT CHROMIUM NEW_PRIVATE_OUTPUT [cancel|denied|unavailable|transcribe ASSET_DIR]
// Default: cancel unprepared setup. Offline cases use only Chromium synthetic
// input. Transcription requires local FFmpeg with the flite filter.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readlinkSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { networkInterfaces, tmpdir } from 'node:os';
import { basename, dirname, join, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { contextHome } from './context-host.mjs';

const hostDir = '/mnt/host', testDir = '/mnt/qa', home = '/tmp/home', out = '/mnt/results';
const node = `${hostDir}/node_modules/node/bin/node`;
const bundle = '@deepseek-ai/dsh-experimental-voice-input-bundle';
const draft = 'Keep this draft', continuation = ' as text only.', reply = 'Local text received.';
const phrase = 'Hello world. This is a test.';
const initialText = scenario => scenario === 'transcribe' ? draft + ': ' : draft;
const submission = report => report.scenario === 'transcribe'
  ? initialText(report.scenario) + report.transcript.text : draft + continuation;
const model = { provider: 'voice-check', model: 'private-text' };
const recordsAudio = scenario => scenario === 'cancel' || scenario === 'transcribe';
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const save = (file, value) => writeFileSync(file, JSON.stringify(value, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
const load = file => JSON.parse(readFileSync(file));

function server(host, chrome, output, scenario = 'setup', assets) {
  assert.ok(['setup', 'cancel', 'denied', 'unavailable', 'transcribe'].includes(scenario));
  assert.ok(scenario === 'setup' ? assets === undefined : !!assets);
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
    if (assets) {
      // Keep the profile empty until contextHome attests it. Only the three
      // managed files are mounted; the provider verifies its own size/hash lock.
      const lock = load(join(host, 'node_modules/@deepseek-ai/dsh-experimental-speech-to-text-sensevoice/runtime/assets.json'));
      for (const [dir, asset] of [['sensevoice-onnx', lock.models.int8], ['sensevoice-onnx', lock.tokens], ['silero', lock.vad]]) {
        assert.equal(basename(asset.name), asset.name);
        args.push('--ro-bind', realpathSync(join(assets, asset.name)), join('/mnt/models', dir, asset.name));
      }
    }
    args.push('--', '/usr/bin/setpriv', '--no-new-privs', node, `${testDir}/voice.mjs`, 'inside', basename(chrome), scenario);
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

function inside(executable, scenario) {
  isolated();
  mkdirSync(home, { mode: 0o700 });
  const results = [];
  for (const phase of ['enable', 'browser']) {
    const child = spawnSync(node, [import.meta.filename, phase, executable, scenario], {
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
      const message = submission(report);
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

// Passive Chromium coverage: distinguish stop-and-transcribe from cancellation
// and from a permission failure before a track was acquired.
function recordingCoverage(entries, scenario) {
  const modules = entries.filter(e => e.source?.includes('function VoiceSetupDialog('));
  assert.equal(modules.length, 1);
  const [{ source, functions }] = modules;
  const calls = {};
  for (const [name, signature] of Object.entries({
    dialog: 'function VoiceSetupDialog(', input: 'function VoiceInput(',
    capture: 'async start(onError)', microphone: 'async preview(onError)',
    ...(scenario === 'setup' ? {} : {
      finish: 'async stop(maxDurationSeconds)', release: 'async release()',
      stopTrack: 'this.stream?.getTracks().forEach((track) =>',
      ...(scenario === 'transcribe' ? { finishTrack: 'this.stream?.getTracks().forEach((track) =>' } : {}),
    }),
  })) {
    // stop() ends the live track; release() also cleans up on every exit.
    const start = name === 'stopTrack' ? source.indexOf('async release()') :
      name === 'finishTrack' ? source.indexOf('async stop(maxDurationSeconds)') : 0;
    const offset = source.indexOf(signature, start);
    assert.ok(offset >= 0, name);
    const ranges = functions.map(fn => fn.ranges[0]).filter(r => r.startOffset >= offset &&
      r.startOffset < offset + signature.length && r.endOffset > offset + signature.length);
    assert.equal(ranges.length, 1, name);
    calls[name] = ranges[0].count;
  }
  assert.ok(calls.dialog > 0 && calls.input > 0);
  const attempts = scenario === 'setup' ? 0 : 1;
  assert.equal(calls.capture, attempts);
  assert.equal(calls.microphone, attempts);
  if (attempts) {
    assert.equal(calls.finish, scenario === 'transcribe' ? 1 : 0);
    assert.equal(calls.release, 1);
    assert.equal(calls.stopTrack, recordsAudio(scenario) ? 1 : 0);
    if (scenario === 'transcribe') assert.equal(calls.finishTrack, 1);
  }
  return { ...calls, sourceSha256: hash(source) };
}

function synthesize(report) {
  const path = join(out, 'phrase.wav');
  const voice = 'rms';
  const result = spawnSync('/usr/bin/ffmpeg', ['-nostdin', '-hide_banner', '-loglevel', 'error', '-n',
    '-f', 'lavfi', '-i', `flite=text=${phrase}:voice=${voice}`, '-af', 'adelay=500:all=1,apad=pad_dur=0.5',
    '-ar', '48000', '-ac', '1', '-c:a', 'pcm_s16le', '-bitexact', path], { timeout: 6000, stdio: 'ignore' });
  report.synthesis = { phrase, voice, code: result.status, signal: result.signal };
  assert.ifError(result.error);
  assert.equal(result.status, 0);
  const wav = readFileSync(path);
  assert.equal(wav.toString('ascii', 36, 40), 'data');
  const seconds = wav.readUInt32LE(40) / wav.readUInt32LE(28);
  assert.ok(seconds > 1 && seconds < 10);
  Object.assign(report.synthesis, { seconds, bytes: wav.length, sha256: hash(wav) });
}

// Keep a read-only handle to the same browser recorder across the click.
// Neither the MediaRecorder constructor nor the page's media APIs are patched.
async function observeRecorder(cdp) {
  const objectGroup = 'dictation';
  const { result } = await cdp.send('Runtime.evaluate', { expression: 'MediaRecorder.prototype', objectGroup });
  const { objects } = await cdp.send('Runtime.queryObjects', { prototypeObjectId: result.objectId, objectGroup });
  return async () => {
    const { result: { value } } = await cdp.send('Runtime.callFunctionOn', {
      objectId: objects.objectId, returnByValue: true, functionDeclaration: `function () {
        return this.map(recorder => ({ state: recorder.state, tracks: recorder.stream.getAudioTracks()
          .map(track => ({ id: track.id, state: track.readyState })) }));
      }`,
    });
    assert.equal(value.length, 1);
    assert.equal(value[0].tracks.length, 1);
    return value[0];
  };
}

async function stopAndTranscribe(page, activity, report) {
  // Let the one-shot file finish after the first measured waveform sample.
  await delay(Math.ceil(report.synthesis.seconds * 1000));
  report.stage = 'stop-and-transcribe';
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/speech/transcribe', { timeout: 20000 }),
    activity.getByRole('button', { name: 'Stop and transcribe', exact: true }).click(),
  ]);
  const request = response.request().postDataJSON();
  const { providerId, language, audioBase64 } = request.payload.args.request;
  const wav = Buffer.from(audioBase64, 'base64');
  report.recognition = { rpcId: request.rpcId, providerId, language, status: response.status(),
    bytes: wav.length, sha256: hash(wav), sampleRate: wav.readUInt32LE(24) };
  assert.equal(providerId, report.provider.id);
  assert.equal(report.recognition.sampleRate, 16000);
  assert.equal(response.status(), 200);
  const frame = await response.json();
  assert.ok(request.rpcId && frame.rpcId === request.rpcId);
  report.recognition.ok = frame.result.ok;
  assert.equal(frame.result.ok, true);
  const { text, audioSeconds, inferenceSeconds } = frame.result.value;
  report.transcript = { text, audioSeconds, inferenceSeconds };
  assert.equal(audioSeconds, (wav.length - 44) / 32000);
  assert.ok(inferenceSeconds > 0);
  // Match the spoken words, but compare the exact returned punctuation and
  // casing separately in the draft, session event, and model receipt.
  const words = value => value.toLowerCase().match(/[a-z]+/g);
  assert.deepEqual(words(text), words(phrase));
}

async function microphoneJourney(page, report, trigger, capture) {
  const recording = recordsAudio(report.scenario);
  const transcribe = report.scenario === 'transcribe';
  const activity = page.locator('[data-voice-activity]');
  const audio = report.audio = [];
  const cdp = await page.context().newCDPSession(page);
  for (const event of ['WebAudio.contextCreated', 'WebAudio.contextChanged']) {
    cdp.on(event, ({ context }) => audio.push({ id: context.contextId, stage: report.stage, state: context.contextState }));
  }
  cdp.on('WebAudio.contextWillBeDestroyed', ({ contextId }) =>
    audio.push({ id: contextId, stage: report.stage, state: 'destroyed' }));
  await cdp.send('WebAudio.enable');
  let readRecorder;
  report.stage = recording ? 'recording' : report.scenario;
  await trigger.click();
  if (recording) {
    await activity.getByRole('button', { name: 'Stop and transcribe', exact: true }).waitFor();
    const waveform = activity.getByRole('img', { name: 'Recording…', exact: true });
    await waveform.waitFor({ state: 'visible' });
    report.recordingLabel = await waveform.getAttribute('aria-label');
    readRecorder = await observeRecorder(cdp);
    const before = report.recorderBefore = await readRecorder();
    assert.equal(before.state, 'recording');
    assert.equal(before.tracks[0].state, 'live');
    // The official waveform's silent baseline is two SVG units high. Wait
    // for an actual measured signal from Chromium's generated audio source.
    const signal = await page.waitForFunction(() => Array.from(
      document.querySelectorAll('[data-voice-activity="recording"] svg[role="img"] line'),
      line => line.y2.baseVal.value - line.y1.baseVal.value).find(height => height > 2.1));
    report.signalHeight = await signal.jsonValue();
    await signal.dispose();
    assert.ok(audio.some(row => row.state === 'running'));
    await capture('recording', 'recording');
  } else {
    const status = activity.getByRole('status');
    await status.waitFor();
    await activity.getByRole('button', { name: 'Record again', exact: true }).waitFor();
    report.feedback = await status.innerText();
    assert.equal(report.feedback, report.scenario === 'unavailable'
      ? 'Microphone unavailable. Choose another input device.'
      : 'Microphone access is disabled. Allow it in browser and system settings.');
    await capture(report.scenario, 'feedback');
  }
  if (transcribe) await stopAndTranscribe(page, activity, report);
  else {
    report.stage = recording ? 'cancel' : 'dismiss';
    await activity.getByRole('button', { name: 'Cancel', exact: true }).click();
  }
  await activity.waitFor({ state: 'detached' });
  await trigger.waitFor();
  assert.ok(await trigger.isEnabled());
  await capture(transcribe ? 'transcribed' : recording ? 'cancelled' : 'dismissed');
  if (recording) {
    const after = report.recorderAfter = await readRecorder();
    await cdp.send('Runtime.releaseObjectGroup', { objectGroup: 'dictation' });
    assert.deepEqual(after, { state: 'inactive', tracks: [{ id: report.recorderBefore.tracks[0].id, state: 'ended' }] });
    // Resampling creates a separate offline context. Only the live recording
    // context can witness microphone shutdown.
    const { id } = audio.find(row => row.stage === 'recording' && row.state === 'running');
    if (!transcribe) assert.ok(audio.every(row => row.id === id));
    assert.ok(audio.some(row => row.id === id && row.stage === report.stage && ['closed', 'destroyed'].includes(row.state)));
  } else assert.deepEqual(audio, []);
  await cdp.detach();
}

async function browserJourney(ctx, executable, report) {
  const { scenario } = report;
  const setup = scenario === 'setup';
  const transcribe = scenario === 'transcribe';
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
    args: [setup || scenario === 'unavailable' ? '--disable-audio-input' : '--use-fake-device-for-media-stream',
      ...(transcribe ? [`--use-file-for-fake-audio-capture=${out}/phrase.wav%noloop`] : []),
      '--disable-audio-output', '--no-proxy-server', '--disable-background-networking',
      '--disable-component-update', '--disable-sync', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  });
  let browser, page;
  try {
    browser = await chromium.connect(server.wsEndpoint());
    report.browser = { version: browser.version(), pid: server.process().pid };
    const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1440, height: 960 },
      acceptDownloads: false, serviceWorkers: 'block' });
    assert.deepEqual(await context.cookies(), []);
    // Chromium denies every permission omitted from this per-origin list.
    if (!setup) await context.grantPermissions(scenario === 'denied' ? [] : ['microphone'], { origin });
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
    const trigger = button(setup ? 'Open voice input setup' : 'Start recording');
    const dialog = page.getByRole('dialog', { name: 'Set up voice input before recording', exact: true });
    const capture = async (label, expectedPhase = null) => {
      assert.equal(new URL(page.url()).origin, origin);
      await page.screenshot({ path: join(out, label + '.png') });
      const value = await page.locator('[data-composer-input]').textContent();
      const phases = await page.locator('[data-voice-activity]').evaluateAll(nodes => nodes.map(node => node.dataset.voiceActivity));
      const snapshot = { label, textSha256: hash(value), setupVisible: await dialog.isVisible(),
        activity: phases.length, phases, session: await selected.getAttribute('data-row-key'),
        prompts: clientPrompts.length, hostPrompts: traffic.prompts.length, streams: traffic.streams, hits: report.receipts.length };
      report.observations.push(snapshot);
      assert.equal(snapshot.session, `session:${sessionId}`);
      assert.deepEqual(phases, expectedPhase ? [expectedPhase] : []);
      if (label !== 'reply') {
        assert.equal(snapshot.setupVisible, label === 'setup');
        assert.equal(value, ['continued', 'transcribed'].includes(label) ? submission(report) : initialText(scenario));
        assert.deepEqual([snapshot.prompts, snapshot.hostPrompts, snapshot.streams, snapshot.hits], [0, 0, 0, 0]);
      }
    };
    report.stage = 'draft';
    await composer.click();
    await composer.pressSequentially(initialText(scenario));
    await trigger.waitFor({ state: 'visible' });
    assert.equal(await trigger.getAttribute('aria-haspopup'), setup ? 'dialog' : null);
    report.microphone = await page.evaluate(async () => (await navigator.permissions.query({name: 'microphone'})).state);
    if (setup) assert.notEqual(report.microphone, 'granted');
    else assert.equal(report.microphone, scenario === 'denied' ? 'denied' : 'granted');
    if (scenario === 'unavailable') {
      // Permission was granted; Chromium itself must see no input, not an API override or a denied prompt.
      report.audioInputs = await page.evaluate(async () =>
        (await navigator.mediaDevices.enumerateDevices()).filter(device => device.kind === 'audioinput').length);
      assert.equal(report.audioInputs, 0);
    }
    await capture('draft');
    if (setup) {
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
    } else {
      // Watch the original editor until voice input returns to idle. A final
      // text comparison alone could miss an insertion followed by a reset.
      const changes = await composer.evaluateHandle(editor => {
        let edits = 0;
        const observer = new MutationObserver(records => { edits += records.length; });
        observer.observe(editor, { subtree: true, characterData: true, childList: true });
        return () => {
          observer.disconnect();
          return { connected: editor.isConnected, edits };
        };
      });
      await microphoneJourney(page, report, trigger, capture);
      report.draftChanges = await changes.evaluate(finish => finish());
      await changes.dispose();
      assert.ok(report.draftChanges.connected);
      if (!transcribe) assert.equal(report.draftChanges.edits, 0);
    }
    if (!transcribe) {
      report.stage = 'continue-text';
      await composer.click();
      await composer.press('End');
      await composer.pressSequentially(continuation);
      await capture('continued');
    }
    const message = submission(report);
    report.stage = 'before-send';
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
    report.coverage = recordingCoverage(await page.coverage.stopJSCoverage(), scenario);
    await context.close();
    report.stage = 'submission-correlation';
    assert.equal(traffic.otherOrigins, 0);
    assert.ok(traffic.speech.some(x => x.method === 'speech/follow'));
    assert.deepEqual(traffic.speech.filter(x => !['speech/follow', 'speech/catalog'].includes(x.method)),
      transcribe ? [{ method: 'speech/transcribe', stage: 'stop-and-transcribe' }] : []);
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

async function exercise(phase, executable, scenario) {
  isolated();
  const enabling = phase === 'enable';
  await contextHome(enabling ? 'restartable' : 'reopen');
  const report = { phase, scenario, pid: process.pid, node: process.version, status: 'failed', stage: 'start', receipts: [], observations: [] };
  let host, receiver;
  try {
    if (!enabling && scenario === 'transcribe') {
      report.stage = 'offline-synthesis';
      synthesize(report);
      report.stage = 'start';
    }
    if (!enabling && scenario !== 'setup') {
      const root = join(process.env.DSH_HOME, 'speech-to-text', 'sensevoice');
      mkdirSync(root, { recursive: true, mode: 0o700 });
      symlinkSync('/mnt/models', join(root, 'models'));
    }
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
      const state = scenario === 'setup' ? 'unprepared' : 'standby';
      assert.deepEqual(report.provider, { id: 'sensevoice-local', location: 'host-local', state });
      await browserJourney(ctx, executable, report);
      report.providerAfter = speech.catalog().providers.find(p => p.id === report.provider.id).preparation.phase;
      assert.equal(report.providerAfter, scenario === 'transcribe' ? 'ready' : state);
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

const [, , mode, executable, argument, scenario, assets] = process.argv;
if (mode === 'inside') inside(executable, argument);
else if (mode === 'enable' || mode === 'browser') await exercise(mode, executable, argument);
else server(mode, executable, argument, scenario, assets);
