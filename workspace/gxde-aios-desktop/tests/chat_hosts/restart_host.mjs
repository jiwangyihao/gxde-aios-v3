// Native DSH restart fixture. The pipe observes state or closes this owned Host; it cannot send prompts or decisions.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { glob, mkdir, readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createInterface } from 'node:readline';
import { zstdDecompressSync } from 'node:zlib';

process.umask(0o077);
const control = process.stdout.write.bind(process.stdout);
const diagnostic = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = (_data, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (typeof done === 'function') queueMicrotask(done);
  return true;
};
const send = value => new Promise((yes, no) => control(JSON.stringify(value) + '\n', e => e ? no(e) : yes()));
const text = message => message.content.filter(p => p.type === 'text').map(p => p.text).join('\n');
const [homeArg, owner, portArg, phase] = process.argv.slice(2);
assert(['A', 'B'].includes(owner) && ['fresh', 'reopen'].includes(phase));
const home = resolve(homeArg), port = Number(portArg);
assert(process.cwd() === home && Number.isSafeInteger(port) && port > 1024 && port < 65536);
Object.assign(process.env, { HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
  DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents') });
const fixture = process.env.GXDE_CHAT_HOST_FIXTURE;
const { contextHome } = await import(pathToFileURL(join(fixture, 'test/context-host.mjs')));
const root = await contextHome(phase === 'fresh' ? 'restartable' : 'reopen');
const { installedRuntime, runtimeModule } = await import(pathToFileURL(join(fixture, 'scripts/runtime-manifest.mjs')));
const { desktopWorkspaceLayer } = await import(pathToFileURL(join(fixture, 'scripts/local-profile.mjs')));
const runtime = installedRuntime(fixture);
assert(runtime?.manifest.versions.node === '24.12.0');
assert(runtime.manifest.versions['@deepseek-ai/dsh'] === '0.2.2-rc.1');
const [{ prepareProfile, runProfile }, { loadLayeredEnv, composeEntries }, { LlmAdapter }] = await Promise.all([
  import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'))),
  import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-app-boot'))),
  import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-llm'))),
]);
const profile = prepareProfile('web');
if (phase === 'fresh') await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...desktopWorkspaceLayer()]), { mode: 0o600 });
const standard = composeEntries([...profile.layers.map(row => row.patches), profile.patches]).find(row => row.id === 'preset-standard');
assert(standard?.config.plugins.filter(row => row.id === 'tool-ask-user').length === 1);
const plugins = standard.config.plugins.map(row => row.id === 'tool-ask-user' ? { ...row,
  name: runtimeModule(runtime, '@deepseek-ai/dsh-tool-ask-user'), config: { ...row.config, mode: 'legacy' } } : row);
const provider = 'gxde-restart-' + owner.toLowerCase(), model = 'distinct-native-intents';
const disabled = ['session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account', 'web-search-deepseek',
  'web-deepseek-api', 'web-fetch-http', 'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
  'workspace-changes', 'tool-working-directory', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
  'preset-minimal', 'preset-ptc', 'preset-cordis'];
const overlay = join(home, 'restart-overlay.patch.json');
await writeFile(overlay, JSON.stringify([...disabled.map(id => ({ id, disabled: true })),
  { id: 'web-runtime', config: { openBrowser: false, printUrl: false, surfaceContext: false } },
  { id: 'session-controller', config: { nativeOpen: false } },
  { id: 'agent-default-model', config: { provider, model } },
  { id: 'preset-standard', config: { ...standard.config, plugins } },
]), { mode: 0o600 });
let running, input;
const wire = { prompts: 0, replies: 0 }, receipts = {}, dispatches = {};
let fault = null;
const plans = new Map(), bySession = new Map();
try {
  running = await runProfile({ profile: 'web', environment: loadLayeredEnv('gxde-context-test'),
    patchFiles: [overlay], args: ['--no-open', '--host', '127.0.0.1', '--port', String(port)] });
  const { ctx } = running;
  assert(ctx.gxdeWorkspace && ctx.approval && ctx.typertGateway);
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const endpoint = new URL(launchUrl);
  assert(endpoint.hostname === '127.0.0.1' && Number(endpoint.port) === port);
  const login = await fetch(launchUrl, { redirect: 'manual', signal: AbortSignal.timeout(5000) });
  const cookie = login.headers.getSetCookie().map(row => row.split(';')[0]).find(row => row.startsWith('dsh-auth-'));
  assert([302, 303].includes(login.status) && cookie);
  await login.body?.cancel();
  async function rpc(method, args) {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, endpoint.origin), { method: 'POST',
      headers: { cookie, 'content-type': 'application/json' }, redirect: 'error', signal: AbortSignal.timeout(8000),
      body: JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } }) });
    assert(response.status === 200);
    const frame = await response.json();
    assert(frame.type === 'server-response' && frame.rpcId === rpcId);
    if (!frame.result.ok) throw Object.assign(new Error('Native RPC refused'), {
      code: 'NATIVE_RPC_' + method.replace('/', '_') + '_' + String(frame.result.error?.code ?? 'UNKNOWN'),
    });
    return frame.result.value;
  }
  class IntentModel extends LlmAdapter {
    async resolveModel(route, id) {
      assert(route === provider && id === model);
      return { provider, id, name: 'N02 restart synthetic ' + owner, context: { contextWindow: 65536 } };
    }
    async listModels(route) { return [await this.resolveModel(route, model)]; }
    async *stream(options) {
      const spec = bySession.get(options.sessionId);
      try {
        assert(phase === 'fresh' && spec && !options.purpose && options.provider === provider && options.model === model);
        const ordinal = ++receipts[spec.lane];
        const users = options.messages.filter(row => row.role === 'user' && row.source?.kind === 'user');
        const tools = options.messages.filter(row => row.role === 'tool');
        assert(users.length === 1 && text(users[0]) === spec.prompt);
        if (ordinal === 1) {
          assert(tools.length === 0 && options.tools.some(row => row.name === spec.tool));
          const block = { type: 'tool-call', id: spec.callId, name: spec.tool, arguments: spec.arguments };
          yield { type: 'block-start', index: 0, blockType: 'tool-call' };
          yield { type: 'tool-call-delta', index: 0, id: spec.callId, name: spec.tool, argumentsDelta: spec.arguments };
          yield { type: 'block-end', index: 0, block };
          yield { type: 'finish', reason: { kind: 'tool-calls' } };
        } else {
          assert(ordinal === 2 && tools.length === 1 && tools[0].toolCallId === spec.callId);
          if (spec.lane === 'a') assert(tools[0].isError === true);
          else {
            const answers = JSON.parse(text(tools[0])).answers;
            assert(answers.length === 1 && answers[0].id === spec.questionId && answers[0].selected.length === 1 && answers[0].selected[0] === spec.choice);
          }
          yield { type: 'block-start', index: 0, blockType: 'text' };
          yield { type: 'text-delta', index: 0, text: spec.finalText };
          yield { type: 'block-end', index: 0, block: { type: 'text', text: spec.finalText } };
          yield { type: 'finish', reason: { kind: 'stop' } };
        }
      } catch (error) { fault = 'NATIVE_MODEL_CONTRACT'; throw error; }
    }
  }
  ctx.llm.registerAdapter([provider], new IntentModel());
  const planFile = join(home, 'restart-plans.json');
  let specs;
  if (phase === 'fresh') {
    specs = {};
    for (const lane of ['a', 'b']) {
      const cwd = join(root.workspace, 'restart-' + owner + '-' + lane);
      await mkdir(cwd, { mode: 0o700 });
      if (lane === 'a') await writeFile(join(cwd, 'note.txt'), 'Synthetic note owned only by ' + owner + '.\n', { flag: 'wx', mode: 0o600 });
      const { workspace } = await rpc('workspace/create', { request: { path: cwd } });
      const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
      const spec = { owner, lane, sessionId, workspaceId: workspace.workspaceId, cwd,
        title: 'N02 restart ' + owner + '-' + lane, callId: 'restart_' + owner + '_' + lane + '_' + randomUUID(),
        tool: lane === 'a' ? 'read' : 'ask_user_question',
        prompt: lane === 'a' ? 'Read the synthetic private note belonging to restart host ' + owner + '.'
          : 'Ask which synthetic ' + (owner === 'A' ? 'badge' : 'ribbon') + ' restart host ' + owner + ' should keep.',
        finalText: lane === 'a' ? 'N02 restart ' + owner + ' denial recorded without reading.'
          : 'N02 restart ' + owner + ' recorded the ' + (owner === 'A' ? 'violet badge.' : 'green ribbon.') };
      if (lane === 'b') Object.assign(spec, { questionId: 'restart-' + owner + '-choice',
        question: 'Which synthetic ' + (owner === 'A' ? 'badge' : 'ribbon') + ' should host ' + owner + ' keep?',
        choice: owner === 'A' ? 'Choose violet badge' : 'Choose green ribbon' });
      spec.arguments = JSON.stringify(lane === 'a' ? { file_path: 'note.txt' } : { questions: [{ id: spec.questionId,
        question: spec.question, header: 'N02 restart ' + owner + ' choice',
        options: [{ label: 'Keep amber (Recommended)' }, { label: spec.choice }], multi_select: false }] });
      await rpc('session/rename', { request: { sessionId, title: spec.title } });
      await rpc('session/selectModel', { request: { sessionId, provider, model } });
      specs[lane] = spec;
    }
    await writeFile(planFile, JSON.stringify(specs), { flag: 'wx', mode: 0o600 });
  } else specs = JSON.parse(await readFile(planFile, 'utf8'));
  for (const [lane, spec] of Object.entries(specs)) {
    assert(spec.owner === owner && spec.lane === lane && spec.cwd.startsWith(root.workspace + '/'));
    plans.set(lane, spec); bySession.set(spec.sessionId, spec);
    receipts[lane] = 0; dispatches[lane] = 0;
  }
  ctx.on('tools/execute', (exec, next) => {
    const spec = bySession.get(exec.agent?.session.id);
    if (!spec || exec.name !== spec.tool || exec.callId !== spec.callId) fault = 'FOREIGN_TOOL_DISPATCH';
    if (spec) { dispatches[spec.lane]++; if (spec.lane === 'a') fault = 'DENIED_READ_DISPATCHED'; }
    return next();
  });
  // Reopen through the native session owner. It, not this fixture, owns crash repair.
  for (const spec of plans.values()) {
    const { agent } = await ctx.sessionController.resolveAgent(spec.sessionId);
    const workspace = ctx.workspaceRegistry.get(spec.workspaceId);
    assert(agent.session.header.id === spec.sessionId && agent.session.header.cwd === spec.cwd &&
      workspace.path === spec.cwd && workspace.sessionIds.length === 1 && workspace.sessionIds[0] === spec.sessionId &&
      ctx.approval.effectivePolicy(agent.session) === 'ask');
  }
  ctx.webServer.server.prependListener('request', request => {
    if (request.method !== 'POST') return;
    const path = request.url?.split('?', 1)[0];
    if (path === '/api/session/prompt') wire.prompts++;
    if (path === '/api/$events/result') wire.replies++;
  });
  let diskCapture = 0;
  async function durableFiles() {
    const cases = {}, directory = '/tmp/artifacts/durable';
    await mkdir(directory, { recursive: true, mode: 0o700 });
    const capture = ++diskCapture;
    for (const [lane, spec] of plans) {
      const root = join(process.env.DSH_HOME, 'sessions');
      const files = await Array.fromAsync(glob(`*/${spec.sessionId}/session.v*.jsonl.zstd`, { cwd: root }));
      assert(files.length === 1);
      const physical = await readFile(join(root, files[0])), frames = [];
      for (let offset = 0; offset < physical.length;) {
        const { buffer, engine } = zstdDecompressSync(physical.subarray(offset), { info: true });
        assert(engine.bytesWritten > 0 && engine.bytesWritten <= physical.length - offset);
        frames.push(buffer);
        offset += engine.bytesWritten;
      }
      const plain = Buffer.concat(frames);
      assert(plain.at(-1) === 10);
      const lines = plain.toString('utf8').trimEnd().split('\n');
      const [header, ...events] = lines.map(line => JSON.parse(line));
      assert(header.id === spec.sessionId && header.cwd === spec.cwd);
      events.forEach((event, index) => assert(event.seq === index));
      const name = `${owner}-${phase}-${capture}-${lane}.jsonl.zstd`;
      await writeFile(join(directory, name), physical, { flag: 'wx', mode: 0o600 });
      cases[lane] = { sessionId: spec.sessionId, cwd: spec.cwd, artifact: 'durable/' + name,
        physicalSha256: createHash('sha256').update(physical).digest('hex'),
        plainSha256: createHash('sha256').update(plain).digest('hex'), frames: frames.length,
        rowHashes: lines.slice(1).map(line => createHash('sha256').update(line + '\n').digest('hex')), events };
    }
    return { owner, cases };
  }
  async function observe() {
    assert(!fault, fault);
    const cases = {};
    for (const [lane, spec] of plans) {
      const cut = await ctx.sessionQuery.observeSession(spec.sessionId, { projectionMode: 'none' });
      try {
        const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId: spec.sessionId }, maxMessages: 200, throughSeq: cut.cursor } });
        assert(!page.hasMore && page.cursor === cut.cursor && page.records.length === cut.events.length);
        page.records.forEach((row, index) => assert(row.type === 'event' && row.event.seq === index));
        assert.deepEqual(page.records.map(row => row.event), cut.events);
        const events = page.records.map(row => row.event);
        const of = type => events.filter(row => row.type === type);
        for (const row of of('tool/call')) assert(row.data.callId === spec.callId && row.data.name === spec.tool && row.data.arguments === spec.arguments);
        for (const row of of('user/message').filter(row => row.data.source?.kind === 'user')) assert(text(row.data) === spec.prompt);
        for (const row of of('tool/result')) assert(row.data.message.toolCallId === spec.callId);
        for (const row of of('approval/asked')) assert(lane === 'a' && row.data.callId === spec.callId && row.data.reason.includes(spec.cwd));
        const pending = ctx.typertGateway.getPendingRemoteEvents().filter(row => String(row.agentId) === spec.sessionId).map(row => row.event);
        cases[lane] = { sessionId: spec.sessionId, workspaceId: spec.workspaceId, cwd: spec.cwd,
          cursor: page.cursor, historyHash: createHash('sha256').update(JSON.stringify(page.records)).digest('hex'),
          records: page.records, pending, modelReceipts: receipts[lane], dispatches: dispatches[lane] };
      } finally { cut[Symbol.dispose](); }
    }
    assert(!fault, fault);
    return { ok: true, owner, phase, hostPid: process.pid, wire: { ...wire }, cases };
  }
  await send({ ready: true, launchUrl, cases: specs, owner, phase, hostPid: process.pid });
  input = createInterface({ input: process.stdin, terminal: false });
  for await (const line of input) {
    const command = JSON.parse(line);
    assert(Object.keys(command).length === 1 && ['observe', 'durable', 'quit'].includes(command.op));
    if (command.op === 'durable') { await send(await durableFiles()); continue; }
    const row = await observe();
    if (command.op === 'quit') { await running.shutdown.shutdown(0); running = null; }
    await send(row);
    if (command.op === 'quit') { input.close(); break; }
  }
} catch (error) {
  const location = /restart_host\.mjs:(\d+):(\d+)/.exec(error?.stack ?? '');
  diagnostic('RESTART_HOST_FAILED ' + (error?.code ?? error?.name ?? 'unknown') +
    (location ? ' at fixture line ' + location[1] : '') + '\n');
  process.exitCode = 1;
} finally {
  input?.close();
  await running?.shutdown.shutdown(0);
}
