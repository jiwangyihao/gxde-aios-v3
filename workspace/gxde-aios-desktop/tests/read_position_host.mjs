#!/usr/bin/env node
// Synthetic history and live replay in a private stock DSH Host. No Qt state,
// provider, prompt, upload, model-selection, or frontend projection is injected.
// stdout is a private JSONL pipe: the first reply contains an authentication URL
// and must never be copied to a log or an evidence artifact.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {channel} from 'node:diagnostics_channel';
import {mkdir, readFile, realpath, stat, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {networkInterfaces} from 'node:os';
import {isAbsolute, join, relative, resolve, sep} from 'node:path';
import {createInterface} from 'node:readline';
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';

const stdout = process.stdout.write.bind(process.stdout);
const quiet = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
};
// Native startup/error diagnostics can contain credentials. Only our bounded,
// non-secret protocol replies may leave the process.
process.stdout.write = quiet;
process.stderr.write = quiet;
const send = value => new Promise((done, reject) => {
  stdout(JSON.stringify(value) + '\n', error => error ? reject(error) : done());
});
class FixtureError extends Error {}
const requireFixture = (condition, message) => {
  if (!condition) throw new FixtureError(message);
};
const inside = (root, path) => {
  const part = relative(root, path);
  return part === '' || (part !== '..' && !part.startsWith('..' + sep) && !isAbsolute(part));
};
const failure = (error, stage) => ({ok: false, stage,
  error: error instanceof FixtureError ? error.message : `Native fixture failed during ${stage}; no raw diagnostics retained.`});

const totalMessages = 80;
// This is the shipping Qt follow window, not a replacement handler or a client setting.
const initialWindow = {maxMessages: 500, turnWindow: {minMessages: 50, minTurns: 2}};
const counts = {prompts: 0, uploads: 0, models: 0, pages: 0};
const sessions = {}, owned = [], releases = [];
let host, input, stage = 'arguments';

async function main() {
  const {values} = parseArgs({options: {runtime: {type: 'string'}, home: {type: 'string'}}});
  requireFixture(values.runtime && values.home,
    'Usage: node tests/read_position_host.mjs --runtime PRIVATE_PLUGINS --home PRIVATE_ROOT');
  stage = 'isolation';
  const root = await realpath(resolve(values.home));
  const runtime = await realpath(resolve(values.runtime));
  const rootStat = await stat(root);
  requireFixture(rootStat.isDirectory() && (rootStat.mode & 0o077) === 0,
    '--home must be an existing private directory (mode 0700).');
  requireFixture(process.platform === 'linux', 'Use the isolated Linux witness namespace.');
  const interfaces = networkInterfaces();
  requireFixture(Object.keys(interfaces).length === 1 && interfaces.lo?.length > 0
    && interfaces.lo.every(address => address.internal),
  'Start in a fresh network namespace with only loopback enabled.');
  for (const key of ['HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR']) {
    requireFixture(process.env[key] && inside(root, resolve(process.env[key])),
      `${key} must point inside --home; use the private driver environment.`);
    await mkdir(process.env[key], {recursive: true, mode: 0o700});
    requireFixture(inside(root, await realpath(process.env[key])), `${key} must not escape --home through a symlink.`);
  }
  process.umask(0o077);
  const dshHome = join(root, 'read-position-dsh');
  const workspacePath = join(root, 'read-position-workspace');
  const agentsHome = join(root, 'read-position-agents');
  const temporary = join(root, 'read-position-tmp');
  // Non-recursive creation deliberately refuses an earlier run's durable state.
  for (const directory of [dshHome, workspacePath, agentsHome, temporary]) await mkdir(directory, {mode: 0o700});
  Object.assign(process.env, {DSH_HOME: dshHome, DSH_AGENTS_HOME: agentsHome, TMPDIR: temporary,
    DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true', CHOKIDAR_USEPOLLING: 'true'});
  process.chdir(workspacePath);

  stage = 'installed-runtime';
  const installed = createRequire(join(runtime, 'package.json'));
  async function installedPath(name) {
    const path = await realpath(installed.resolve(name));
    requireFixture(inside(runtime, path), 'A DSH dependency escapes --runtime; stage the complete installed dependency tree.');
    return path;
  }
  const load = async name => import(pathToFileURL(await installedPath(name)).href);
  const manifest = JSON.parse(await readFile(await installedPath('@deepseek-ai/dsh/package.json'), 'utf8'));
  requireFixture(manifest.version === '0.2.2-rc.1', 'This fixture requires installed DSH 0.2.2-rc.1.');
  requireFixture(process.version === 'v24.12.0', 'Launch with PRIVATE_PLUGINS/node_modules/node/bin/node (24.12.0).');
  const [boot, {runProfile}, {emitAgentEvent}, llm] = await Promise.all([
    load('@deepseek-ai/dsh-app-boot'), load('@deepseek-ai/dsh/profile-boot'),
    load('@deepseek-ai/dsh-agent'), load('@deepseek-ai/dsh-llm'),
  ]);
  const {AssistantStreamAccumulator, createUserMessage, createAssistantMessage} = llm;
  const assistant = text => createAssistantMessage({content: [{type: 'text', text}],
    source: {provider: 'w4-synthetic-replay', model: 'stored-fixture-not-inference'}});
  const compactText = (text, time) => {
    const stream = new AssistantStreamAccumulator();
    stream.push({time, chunk: {type: 'text-delta', index: 0, text}});
    return stream.snapshot();
  };

  stage = 'native-host';
  const disabled = ['session-title-llm', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
    'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry',
    'product-analytics', 'workspace-changes', 'tool-working-directory', 'directory-picker',
    'open-in-app', 'ui-sidebar-browser', 'preset-minimal', 'preset-ptc', 'preset-cordis'];
  const overlay = join(root, 'read-position.patch.json');
  await writeFile(overlay, JSON.stringify([...disabled.map(id => ({id, disabled: true})),
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    {id: 'credentials', config: {watch: false}},
  ]), {flag: 'wx', mode: 0o600});
  host = await runProfile({profile: 'web', environment: boot.loadLayeredEnv('w4-read-position', workspacePath),
    patchFiles: [overlay], args: ['--no-open', '--host', '127.0.0.1', '--port', '0']});
  const {ctx} = host;
  const profile = ctx.get('profileContext');
  requireFixture(profile && inside(dshHome, profile.dir) && profile.home === dshHome,
    'The loaded native profile must belong to this fresh DSH_HOME.');
  const loaded = boot.loadProfileDirectory('dsh', profile.dir, profile.installAnchor);
  const homePatches = boot.loadOptionalPatches('dsh', join(profile.home, 'cordis.patch.yml')) ?? [];
  const activeUserConfigs = loaded.patches.length + homePatches.length;
  requireFixture(activeUserConfigs === 0, 'Native profile/home user configuration must be empty.');

  // Count actual incoming native requests, never fixture stdin commands or the
  // setup-time in-process page assertion. Catalog/settings reads are not models.
  const requests = channel('http.server.request.start');
  const observeRequest = ({request}) => {
    const path = new URL(request.url, 'http://127.0.0.1').pathname;
    if (path === '/api/session/prompt') counts.prompts++;
    else if (path === '/api/session/uploadFileBinary' || path === '/api/fileUploads/upload') counts.uploads++;
    else if (request.method === 'POST' && path === '/api/session/selectModel') counts.models++;
    else if (path === '/api/session/page' || path === '/api/session/events') counts.pages++;
  };
  requests.subscribe(observeRequest);
  releases.push(() => requests.unsubscribe(observeRequest));
  releases.push(ctx.on('llm/stream', (_request, next) => { counts.models++; return next(); }, {global: true}));

  stage = 'native-store';
  const workspace = await ctx.workspaceRegistry.create(workspacePath, 'W4 read-position synthetic history');
  const states = new Map();
  const epoch = Date.now() - 600_000;
  const label = (key, number) => `${key} record ${String(number).padStart(3, '0')}`;
  const textFor = (key, number) => `${label(key, number)}\n\nSynthetic local history paragraph ${number}.`
    + '\n\nThis second paragraph gives the native message a stable reading height.';
  for (const key of ['A', 'B', 'E']) {
    const seed = [];
    const appendSeed = (type, data, surface = false) => seed.push({seq: seed.length, time: epoch + seed.length,
      type, data, ...(surface ? {surfaceOp: 'append'} : {})});
    const turns = key === 'E' ? 0 : totalMessages / 2;
    for (let turn = 1; turn <= turns; turn++) {
      appendSeed('turn/start', {turn});
      appendSeed('step/start', {turn, step: 1});
      appendSeed('user/message', createUserMessage({source: {kind: 'user'},
        content: [{type: 'text', text: textFor(key, turn * 2 - 1)}]}), true);
      const text = textFor(key, turn * 2);
      appendSeed('assistant/message', {turn, step: 1, message: assistant(text),
        stream: compactText(text, epoch + seed.length)}, true);
      appendSeed('step/end', {turn, step: 1});
      appendSeed('turn/end', {turn, reason: {kind: 'completed'}});
    }
    // The installed factory enters the native SessionStore and acquires its
    // durable JSONL writer. No prompt, request/header, or model choice is seeded.
    const id = 'session-w4-' + key.toLowerCase() + '-' + randomUUID();
    const handle = await ctx.agents.create({sessionId: id, seed, meta: {cwd: workspacePath, isSeeded: false}});
    owned.push(handle);
    const title = `W4 read position ${key}`;
    ctx.sessionTitle.rename(handle.agent.session, title);
    await ctx.sessions.flush(handle.agent.session);
    await workspace.attachSession(id);
    sessions[key] = {id, title};
    states.set(key, {agent: handle.agent, turn: turns, revision: 0});
  }

  stage = 'initial-page';
  const firstPages = {};
  for (const key of ['A', 'B', 'E']) {
    const page = await ctx.sessionController.events({address: {kind: 'session', sessionId: sessions[key].id},
      ...initialWindow}, AbortSignal.timeout(5000));
    const messages = page.records.filter(row => row.type === 'event'
      && ['user/message', 'assistant/message'].includes(row.event.type)).map(row => {
      const message = row.event.type === 'user/message' ? row.event.data : row.event.data.message;
      return message.content.filter(block => block.type === 'text').map(block => block.text).join('');
    });
    const expected = key === 'E' ? [] : Array.from({length: 50}, (_, index) => textFor(key, index + 31));
    assert.deepEqual(messages, expected);
    assert.equal(page.hasMore, key !== 'E');
    firstPages[key] = {messages: messages.length, olderMessages: key === 'E' ? 0 : 30, hasMore: page.hasMore,
      ...(key === 'E' ? {} : {first: label(key, 31), last: label(key, 80)})};
  }
  assert.deepEqual(counts, {prompts: 0, uploads: 0, models: 0, pages: 0});
  const origin = new URL(ctx.webApp.getAdvertisedUrl());
  requireFixture(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && origin.port,
    'The native Host must advertise an ephemeral loopback HTTP endpoint.');

  async function appendTail(state, text) {
    return state.agent.runMaintenance(async signal => {
      signal.throwIfAborted();
      const session = state.agent.session, turn = ++state.turn;
      session.append('turn/start', {turn});
      session.append('step/start', {turn, step: 1});
      const event = session.append('assistant/message', {turn, step: 1, message: assistant(text),
        stream: compactText(text, Date.now())}, {surfaceOp: 'append'});
      session.append('step/end', {turn, step: 1});
      session.append('turn/end', {turn, reason: {kind: 'completed'}});
      await ctx.sessions.flush(session);
      return {seq: event.seq, messageId: event.data.message.id};
    });
  }

  async function streamTail(state, text) {
    const characters = Array.from(text);
    requireFixture(characters.length >= 2, 'stream text must contain at least two Unicode characters.');
    const chunks = Math.min(12, characters.length);
    return state.agent.runMaintenance(async signal => {
      const agent = state.agent, session = agent.session, turn = ++state.turn;
      const attemptId = 'w4-replay-' + randomUUID();
      const stream = new AssistantStreamAccumulator();
      let index = 0, committed = false;
      const emit = frame => emitAgentEvent(agent.ctx, agent, 'agent/assistant-stream',
        {frame: {...frame, attemptId, revision: ++state.revision}});
      const push = chunk => {
        const timed = stream.push({time: Date.now(), chunk});
        emit({type: 'chunk', index: index++, time: timed.time, chunk: timed.chunk});
      };
      session.append('turn/start', {turn});
      session.append('step/start', {turn, step: 1});
      emit({type: 'start', turn, step: 1});
      try {
        push({type: 'block-start', index: 0, blockType: 'text'});
        for (let part = 0; part < chunks; part++) {
          await delay(Math.ceil(3000 / chunks), undefined, {signal});
          push({type: 'text-delta', index: 0,
            text: characters.slice(Math.floor(part * characters.length / chunks),
              Math.floor((part + 1) * characters.length / chunks)).join('')});
        }
        // Keep the last increment live briefly before native durable settlement.
        await delay(250, undefined, {signal});
        push({type: 'block-end', index: 0, block: {type: 'text', text}});
        push({type: 'finish', reason: {kind: 'stop'}});
        const event = session.append('assistant/message', {turn, step: 1, message: assistant(text),
          stream: stream.snapshot()}, {surfaceOp: 'append'});
        committed = true;
        emit({type: 'end', index, outcome: {kind: 'committed', eventType: 'assistant/message', seq: event.seq}});
        session.append('step/end', {turn, step: 1});
        session.append('turn/end', {turn, reason: {kind: 'completed'}});
        await ctx.sessions.flush(session);
        return {seq: event.seq, messageId: event.data.message.id, chunks, streamFrames: index + 2};
      } finally {
        if (!committed) emit({type: 'end', index, outcome: {kind: 'abandoned'}});
      }
    });
  }

  stage = 'commands';
  // Synthetic replay uses a real Agent's scoped publication API. The installed
  // controller owns accumulation/reconnect and the actual follow transport; we
  // never manufacture a follow response, projection, or model/provider route.
  await send({ready: true, launchUrl: ctx.connection.authenticatedUrl(origin.href), sessions, activeUserConfigs,
    seed: {messagesPerPopulatedSession: totalMessages, turnsPerPopulatedSession: totalMessages / 2, initialWindow, firstPages},
    capabilities: {append: true, stream: 'native-agent-assistant-stream', maxStreamTextChunks: 12,
      streamMinimumDurationMs: 3250, counts: true, stop: true}});
  input = createInterface({input: process.stdin, crlfDelay: Infinity, terminal: false});
  for await (const line of input) {
    let command;
    try {
      requireFixture(line.length <= 65536, 'Command exceeds the 64 KiB JSONL limit.');
      try { command = JSON.parse(line); }
      catch { throw new FixtureError('Expected one JSON object per input line.'); }
      requireFixture(command && typeof command === 'object' && !Array.isArray(command), 'Expected a JSON command object.');
      requireFixture(['append', 'stream', 'counts', 'stop'].includes(command.op), 'Supported operations: append, stream, counts, stop.');
      if (command.op === 'append' || command.op === 'stream') {
        requireFixture(states.has(command.session), 'session must be A, B, or E.');
        requireFixture(typeof command.text === 'string' && command.text.trim().length > 0 && command.text.length <= 16384,
          'text must be nonblank synthetic text of at most 16384 UTF-16 code units.');
      }
    } catch (error) {
      await send(failure(error, stage));
      continue;
    }
    if (command.op === 'stop') { await send({ok: true}); break; }
    if (command.op === 'counts') { await send({ok: true, ...counts}); continue; }
    const state = states.get(command.session);
    const result = await (command.op === 'stream' ? streamTail(state, command.text) : appendTail(state, command.text));
    await send({ok: true, session: command.session, ...result});
  }
}

try {
  await main();
} catch (error) {
  process.exitCode = 1;
  await send(failure(error, stage));
} finally {
  input?.close();
  for (const release of releases.reverse()) release();
  // The Agent owner drains native storage before the real Host shuts down.
  try {
    for (const handle of owned.reverse()) await handle.dispose();
  } finally {
    await host?.shutdown.shutdown(process.exitCode ?? 0);
  }
}
