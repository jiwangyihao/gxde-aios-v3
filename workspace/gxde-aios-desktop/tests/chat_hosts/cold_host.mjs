// Disposable installed-DSH fixture; no protocol routes or backend answers.
// Run: node cold_host.mjs EMPTY_PRIVATE_HOME, with cwd = EMPTY_PRIVATE_HOME.
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual } from 'node:util';

process.umask(0o077);
// Only the bounded private controller channel may carry the one launch link.
// Native logs and exception payloads must never escape to stdout or stderr.
const controlWrite = process.stdout.write.bind(process.stdout);
const diagnosticWrite = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) {
  stream.write = (_chunk, encoding, callback) => {
    const done = typeof encoding === 'function' ? encoding : callback;
    if (typeof done === 'function') queueMicrotask(done);
    return true;
  };
}
class FixtureFailure extends Error {
  constructor(code) { super(code); this.code = code; }
}
function requireThat(condition, code) {
  if (!condition) throw new FixtureFailure(code);
}
const failureCode = error => error instanceof FixtureFailure ? error.code : 'COLD_HOST_FAILURE';
const interruption = new AbortController();
const plans = new Map(), bySession = new Map();
const wire = { prompts: 0, replies: 0 };
let host, input, rawServer, closePromise, observationFailure;
let readySent = false, cleanQuit = false, commandFailed = false, disposalFailed = false;

function interrupt(code) {
  if (!interruption.signal.aborted) interruption.abort(new FixtureFailure(code));
  process.exitCode = 1;
  input?.close();
}
process.on('uncaughtException', () => interrupt('COLD_HOST_UNCAUGHT'));
process.on('unhandledRejection', () => interrupt('COLD_HOST_UNHANDLED'));
process.on('SIGINT', () => interrupt('COLD_HOST_INTERRUPTED'));
process.on('SIGTERM', () => interrupt('COLD_HOST_INTERRUPTED'));
process.stdout.on('error', () => interrupt('COLD_HOST_CONTROL_CLOSED'));
process.stderr.on('error', () => interrupt('COLD_HOST_DIAGNOSTIC_CLOSED'));

function reply(value) {
  const line = JSON.stringify(value) + '\n';
  requireThat(Buffer.byteLength(line) <= 16384, 'COLD_HOST_REPLY_SIZE');
  return new Promise((resolveReply, reject) => {
    controlWrite(line, error => error ? reject(error) : resolveReply());
  });
}
function textOf(message) {
  let text = '', first = true;
  for (const part of message.content) {
    if (part.type !== 'text') continue;
    if (!first) text += '\n';
    text += part.text;
    first = false;
  }
  return text;
}
function requireModel(condition, code) {
  if (!condition) {
    observationFailure ??= code;
    throw new FixtureFailure(code);
  }
}
function answerMatches(message, plan) {
  if (message.isError || message.content.length !== 1 || message.content[0].type !== 'text') return false;
  let value;
  try { value = JSON.parse(message.content[0].text); }
  catch { return false; }
  if (!Array.isArray(value?.answers) || value.answers.length !== 1) return false;
  const answer = value.answers[0];
  return answer?.id === plan.questionId && Array.isArray(answer.selected) && answer.selected.length === 1 &&
    answer.selected[0] === plan.choice && answer.custom === undefined;
}
function countRequest(request) {
  // Observe method/path only on DSH's actual HTTP listener. Do not consume,
  // replace, decode, retain, or log any authentication header or request body.
  if (request.method !== 'POST') return;
  const path = request.url?.split('?', 1)[0];
  if (path === '/api/session/prompt') wire.prompts++;
  else if (path === '/api/$events/result') wire.replies++;
}
function closeHost() {
  return closePromise ??= (async () => {
    if (!host) return;
    let timer;
    try {
      await Promise.race([
        host.close(),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new FixtureFailure('COLD_HOST_SHUTDOWN_TIMEOUT')), 10000);
        }),
      ]);
    } finally {
      clearTimeout(timer);
      rawServer?.removeListener('request', countRequest);
    }
  })();
}

async function sessionEvents(plan) {
  const cut = await host.ctx.sessionQuery.observeSession(plan.sessionId, { projectionMode: 'none' });
  try {
    const owner = host.ctx.workspaceRegistry.get(plan.workspaceId);
    requireThat(owner?.id === plan.workspaceId && owner.path === plan.cwd && owner.sessionIds.length === 1 &&
      owner.sessionIds[0] === cut.header.id && cut.header.id === plan.sessionId && cut.header.cwd === owner.path,
    'COLD_HOST_SESSION_SCOPE');
    const page = await host.rpc('session/events', {
      request: { address: { kind: 'session', sessionId: cut.header.id }, maxMessages: 100, throughSeq: cut.cursor },
    });
    requireThat(!page.hasMore && page.cursor === cut.cursor && page.records.length === cut.events.length,
      'COLD_HOST_EVENT_CUT');
    for (let index = 0; index < page.records.length; index++) {
      const record = page.records[index], native = cut.events[index];
      requireThat(record.type === 'event' && native && record.event.seq === index && native.seq === index &&
        isDeepStrictEqual(record.event, native), 'COLD_HOST_EVENT_CORRELATION');
    }
    return { page, sessionId: cut.header.id, workspaceId: owner.id, cwd: cut.header.cwd };
  } finally { cut[Symbol.dispose](); }
}

async function observeCase(plan) {
  const receiptsBefore = plan.modelReceipts;
  const { page, sessionId, workspaceId, cwd } = await sessionEvents(plan);
  requireThat(Number.isSafeInteger(page.cursor) && page.cursor >= plan.lastCursor, 'COLD_HOST_CURSOR');
  const row = { sessionId, workspaceId, cwd, cursor: page.cursor,
    historyHash: createHash('sha256').update(JSON.stringify(page.records)).digest('hex'),
    prompts: 0, modelCalls: 0, toolCalls: 0, toolResults: 0, readDispatches: plan.readDispatches,
    asks: 0, decisions: 0, approvalId: null, outcome: null, callId: null, pending: null,
    completed: false, finalText: null, answerMatched: false };
  let turn, step, callTurn, callStep, turns = 0;
  for (const { event } of page.records) {
    const { type, data } = event;
    if (type === 'turn/start') {
      requireThat(++turns === 1, 'COLD_HOST_EXTRA_TURN');
      turn = data.turn;
    } else if (type === 'user/message' && data.source?.kind === 'user') {
      row.prompts++;
      requireThat(textOf(data) === plan.prompt && typeof data.source.rpcId === 'string' && data.source.rpcId.length > 0,
        'COLD_HOST_PROMPT');
    } else if (type === 'step/start') {
      requireThat(turn !== undefined && data.turn === turn && !row.completed, 'COLD_HOST_STEP_OWNER');
      row.modelCalls++;
      step = data.step;
    } else if (type === 'tool/call') {
      row.toolCalls++;
      requireThat(row.modelCalls === 1 && data.turn === turn && data.step === step && data.name === plan.tool &&
        data.callId === plan.callId && data.arguments === plan.arguments, 'COLD_HOST_TOOL_CALL');
      row.callId = data.callId;
      callTurn = data.turn;
      callStep = data.step;
    } else if (type === 'approval/asked') {
      row.asks++;
      requireThat(plan.key === 'a' && row.toolCalls === 1 && row.decisions === 0 &&
        typeof data.id === 'string' && data.id.length > 0 && data.toolName === plan.tool &&
        data.callId === row.callId && typeof data.reason === 'string' &&
        data.reason.includes(cwd) && data.reason.includes('note.txt'), 'COLD_HOST_APPROVAL_SCOPE');
      row.approvalId = data.id;
    } else if (type === 'approval/decided') {
      row.decisions++;
      requireThat(plan.key === 'a' && row.asks === 1 && row.toolResults === 0 && data.id === row.approvalId &&
        data.outcome === 'rejected', 'COLD_HOST_NATIVE_DENIAL');
      row.outcome = data.outcome;
    } else if (type === 'tool/result') {
      row.toolResults++;
      requireThat(row.toolCalls === 1 && data.turn === callTurn && data.step === callStep &&
        data.message.toolCallId === row.callId, 'COLD_HOST_RESULT_LINK');
      if (plan.key === 'a') {
        requireThat(row.decisions === 1 && row.outcome === 'rejected' && data.message.isError === true,
          'COLD_HOST_DENIED_RESULT');
      } else {
        row.answerMatched = answerMatches(data.message, plan);
        requireThat(row.answerMatched && plan.dispatches === 1, 'COLD_HOST_NATIVE_ANSWER');
      }
    } else if (type === 'assistant/message') {
      const text = textOf(data.message);
      if (text) {
        requireThat(row.toolResults === 1 && row.modelCalls === 2 && data.turn === turn && data.step === step &&
          row.finalText === null && text === plan.finalText && !data.interrupted, 'COLD_HOST_FINAL_TEXT');
        row.finalText = text;
      }
    } else if (type === 'turn/end') {
      requireThat(!row.completed && data.turn === turn && data.reason?.kind === 'completed', 'COLD_HOST_TURN_END');
      row.completed = true;
    }
  }
  requireThat(plan.readDispatches === 0 && receiptsBefore <= row.modelCalls && row.prompts <= 1 &&
    row.modelCalls <= 2 && row.toolCalls <= 1 && row.toolResults <= 1 && row.asks <= 1 && row.decisions <= 1 &&
    plan.dispatches <= (plan.key === 'a' ? 0 : 1), 'COLD_HOST_EXTRA_ACTIVITY');
  if (row.completed) {
    requireThat(row.prompts === 1 && row.modelCalls === 2 && plan.modelReceipts === 2 && row.toolCalls === 1 &&
      row.toolResults === 1 && row.finalText === plan.finalText &&
      (plan.key === 'a' ? row.asks === 1 && row.decisions === 1 && row.outcome === 'rejected'
        : row.asks === 0 && row.decisions === 0 && row.answerMatched), 'COLD_HOST_INCOMPLETE_TURN');
  }
  if (page.cursor === plan.lastCursor) requireThat(row.historyHash === plan.lastHash, 'COLD_HOST_HISTORY_CHANGED');
  plan.lastCursor = page.cursor;
  plan.lastHash = row.historyHash;
  return row;
}

async function observe() {
  requireThat(host.ctx.workspaceRegistry.list().length === 2, 'COLD_HOST_WORKSPACE_COUNT');
  // Bracket the asynchronous history reads with passive native pending samples.
  // A new waterfall must never be paired with its session's earlier event cut.
  for (let attempt = 0; attempt < 4; attempt++) {
    interruption.signal.throwIfAborted();
    const pendingBefore = host.ctx.typertGateway.getPendingRemoteEvents();
    const cases = {};
    for (const [key, plan] of plans) cases[key] = await observeCase(plan);
    const pendingAfter = host.ctx.typertGateway.getPendingRemoteEvents();
    if (!isDeepStrictEqual(pendingBefore, pendingAfter)) continue;
    for (const item of pendingAfter) {
      const plan = bySession.get(String(item.agentId));
      const kind = item.event === 'approval/request' ? 'approval'
        : item.event === 'user-questions/request' ? 'question' : null;
      requireThat(plan && kind === (plan.key === 'a' ? 'approval' : 'question') && cases[plan.key].pending === null,
        'COLD_HOST_PENDING_SCOPE');
      cases[plan.key].pending = kind;
    }
    for (const row of Object.values(cases)) requireThat(!row.completed || row.pending === null, 'COLD_HOST_SETTLED_PENDING');
    requireThat(!observationFailure, observationFailure);
    requireThat(host.network.blocked === 0, 'COLD_HOST_NETWORK_BOUNDARY');
    requireThat(wire.prompts <= 2 && wire.replies <= 2, 'COLD_HOST_EXTRA_WRITES');
    interruption.signal.throwIfAborted();
    return { ok: true, hostPid: process.pid, wire: { ...wire }, cases };
  }
  throw new FixtureFailure('COLD_HOST_OBSERVATION_BUSY');
}

try {
  requireThat(process.argv.length === 3, 'COLD_HOST_ARGUMENTS');
  const home = resolve(process.argv[2]);
  requireThat(process.cwd() === home, 'COLD_HOST_CWD');
  const homeStat = await stat(home);
  requireThat(homeStat.isDirectory() && homeStat.uid === process.getuid() && (homeStat.mode & 0o077) === 0,
    'COLD_HOST_PRIVATE_HOME');
  const fixture = process.env.GXDE_CHAT_HOST_FIXTURE;
  requireThat(typeof fixture === 'string' && isAbsolute(fixture), 'COLD_HOST_FIXTURE_ROOT');
  Object.assign(process.env, { HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'), XDG_STATE_HOME: join(home, 'state') });
  const fixtureUrl = pathToFileURL(join(fixture, '/'));
  const [{ contextHome, startContextHost }, { desktopWorkspaceLayer }, { installedRuntime, runtimeModule }] = await Promise.all([
    import(new URL('test/context-host.mjs', fixtureUrl)),
    import(new URL('scripts/local-profile.mjs', fixtureUrl)),
    import(new URL('scripts/runtime-manifest.mjs', fixtureUrl)),
  ]);
  const runtime = installedRuntime(fixture);
  requireThat(runtime !== null && runtime.manifest.versions.node === '24.12.0' &&
    runtime.manifest.versions['@deepseek-ai/dsh'] === '0.2.2-rc.1', 'COLD_HOST_PACKAGED_RUNTIME');
  const [{ prepareProfile }, { LlmAdapter }, { composeEntries }] = await Promise.all([
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'))),
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-llm'))),
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-app-boot'))),
  ]);
  const root = await contextHome();
  await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
  const profile = prepareProfile('web'), layer = desktopWorkspaceLayer();
  const gatePath = runtimeModule(runtime, 'gxde-plugin-workspace/read-approval');
  requireThat(layer.some(patch => patch.insert?.some(entry =>
    entry.id === 'gxde-workspace-read-approval' && entry.name === gatePath)), 'COLD_HOST_READ_GATE_LAYER');
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...layer]), { mode: 0o600 });
  // Preserve the installed standard preset, explicitly selecting its stock
  // blocking question variant rather than accepting an incidental timed default.
  const standard = composeEntries([...profile.layers.map(item => item.patches), profile.patches])
    .find(entry => entry.id === 'preset-standard');
  requireThat(Array.isArray(standard?.config?.plugins) &&
    standard.config.plugins.filter(entry => entry.id === 'tool-ask-user').length === 1, 'COLD_HOST_STANDARD_PRESET');
  const plugins = standard.config.plugins.map(entry => entry.id === 'tool-ask-user' ? { ...entry,
    name: runtimeModule(runtime, '@deepseek-ai/dsh-tool-ask-user'), config: { ...entry.config, mode: 'legacy' } } : entry);
  const provider = 'gxde-cold-local', model = 'two-native-intents';
  host = await startContextHost({ ...root, patches: [
    { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
    { id: 'preset-standard', config: { ...standard.config, plugins } },
  ] });
  interruption.signal.throwIfAborted();
  const { ctx, rpc } = host;
  const policy = [...ctx.loader.entries()].find(entry => entry.options.id === 'gxde-workspace-read-approval');
  requireThat(ctx.approval && ctx.tools && ctx.typertGateway && policy?.fiber && !policy.disabled &&
    policy.options.name === pathToFileURL(gatePath).href, 'COLD_HOST_NATIVE_READ_GATE');
  rawServer = ctx.webServer.server;
  requireThat(rawServer?.listening && typeof rawServer.prependListener === 'function', 'COLD_HOST_HTTP_LISTENER');
  rawServer.prependListener('request', countRequest);

  class IntentModel extends LlmAdapter {
    async resolveModel(route, id) {
      requireModel(route === provider && id === model, 'COLD_HOST_MODEL_ROUTE');
      return { provider, id, name: 'N02 cold synthetic intents', context: { contextWindow: 65536 } };
    }
    async listModels(route) { return [await this.resolveModel(route, model)]; }
    async *stream(options) {
      const plan = bySession.get(options.sessionId);
      requireModel(plan && !options.purpose && options.provider === provider && options.model === model,
        'COLD_HOST_MODEL_SESSION');
      const receipt = ++plan.modelReceipts;
      let users = 0, user, answers = 0, answer;
      for (const message of options.messages) {
        if (message.role === 'user' && message.source?.kind === 'user') { users++; user = message; }
        if (message.role === 'tool') {
          requireModel(message.toolCallId === plan.callId, 'COLD_HOST_MODEL_TOOL_SCOPE');
          answers++;
          answer = message;
        }
      }
      requireModel(users === 1 && textOf(user) === plan.prompt && !!user.source.rpcId, 'COLD_HOST_MODEL_PROMPT');
      if (receipt === 1) {
        const tool = options.tools?.find(item => item.name === plan.tool);
        requireModel(answers === 0 && tool && (plan.key === 'a' ||
          !Object.hasOwn(tool.parameters.properties, 'timeout')), 'COLD_HOST_NATIVE_TOOL');
        const block = { type: 'tool-call', id: plan.callId, name: plan.tool, arguments: plan.arguments };
        yield { type: 'block-start', index: 0, blockType: 'tool-call' };
        yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
        yield { type: 'block-end', index: 0, block };
        yield { type: 'finish', reason: { kind: 'tool-calls' } };
        return;
      }
      requireModel(receipt === 2 && answers === 1 &&
        (plan.key === 'a' ? answer.isError === true : answerMatches(answer, plan)), 'COLD_HOST_NATIVE_RESULT');
      // Only a result supplied by DSH's real tool pipeline permits final text.
      yield { type: 'block-start', index: 0, blockType: 'text' };
      yield { type: 'text-delta', index: 0, text: plan.finalText };
      yield { type: 'block-end', index: 0, block: { type: 'text', text: plan.finalText } };
      yield { type: 'finish', reason: { kind: 'stop' } };
    }
  }
  ctx.llm.registerAdapter([provider], new IntentModel());
  for (const key of ['a', 'b']) {
    const cwd = join(root.workspace, 'cold-' + key), title = 'N02 cold ' + key.toUpperCase();
    await mkdir(cwd, { mode: 0o700 });
    if (key === 'a') await writeFile(join(cwd, 'note.txt'), 'Harmless N02 cold local note.\n', { flag: 'wx', mode: 0o600 });
    const { workspace } = await rpc('workspace/create', { request: { path: cwd } });
    const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
    requireThat(typeof sessionId === 'string' && sessionId.length > 0 && !bySession.has(sessionId), 'COLD_HOST_SESSION_ID');
    await rpc('session/rename', { request: { sessionId, title } });
    await rpc('session/selectModel', { request: { sessionId, provider, model } });
    const owner = ctx.workspaceRegistry.get(workspace.workspaceId);
    const { agent } = await ctx.sessionController.resolveAgent(sessionId);
    requireThat(owner?.path === cwd && owner.sessionIds.length === 1 && owner.sessionIds[0] === sessionId &&
      agent.session.header.id === sessionId && agent.session.header.cwd === cwd &&
      ctx.approval.effectivePolicy(agent.session) === 'ask' &&
      agent.ctx.tools.get('read', agent)?.name === 'read' &&
      agent.ctx.tools.get('ask_user_question', agent)?.name === 'ask_user_question', 'COLD_HOST_REGISTERED_SESSION');
    const plan = { key, sessionId, workspaceId: owner.id, cwd, title,
      prompt: key === 'a' ? 'Read the harmless local note for N02 cold A.' : 'Ask me which synthetic badge N02 cold B should keep.',
      callId: 'cold_' + key + '_' + randomUUID(), tool: key === 'a' ? 'read' : 'ask_user_question',
      finalText: key === 'a' ? 'N02 cold A denial recorded without reading the note.' : 'N02 cold B recorded the violet choice.',
      modelReceipts: 0, dispatches: 0, readDispatches: 0, lastCursor: -1, lastHash: null };
    if (key === 'b') Object.assign(plan, { questionId: 'cold-b-badge',
      question: 'Which synthetic badge should N02 cold B keep?', choice: 'Choose violet' });
    plan.arguments = JSON.stringify(key === 'a' ? { file_path: 'note.txt' } : { questions: [{
      id: plan.questionId, question: plan.question, header: 'N02 cold B badge',
      options: [{ label: 'Keep amber (Recommended)' }, { label: plan.choice }], multi_select: false,
    }] });
    plans.set(key, plan);
    bySession.set(sessionId, plan);
  }
  requireThat(plans.get('a').workspaceId !== plans.get('b').workspaceId, 'COLD_HOST_DISTINCT_WORKSPACES');
  ctx.on('tools/execute', (exec, next) => {
    const plan = bySession.get(exec.agent?.session.id);
    if (!plan || exec.name !== plan.tool || exec.callId !== plan.callId) observationFailure ??= 'COLD_HOST_DISPATCH_SCOPE';
    if (plan) {
      plan.dispatches++;
      if (exec.name === 'read') plan.readDispatches++;
    }
    return next();
  });
  const initial = await observe();
  requireThat(initial.wire.prompts === 0 && initial.wire.replies === 0 && Object.values(initial.cases).every(row =>
    row.prompts === 0 && row.modelCalls === 0 && row.toolCalls === 0 && row.toolResults === 0 && row.asks === 0 &&
    row.decisions === 0 && row.pending === null && !row.completed && row.finalText === null), 'COLD_HOST_NOT_FRESH');
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const endpoint = new URL(launchUrl);
  requireThat(endpoint.protocol === 'http:' && endpoint.hostname === '127.0.0.1' && Number(endpoint.port) > 0 &&
    !endpoint.username && !endpoint.password, 'COLD_HOST_LOOPBACK');
  const cases = {};
  for (const [key, plan] of plans) cases[key] = { sessionId: plan.sessionId, workspaceId: plan.workspaceId,
    cwd: plan.cwd, title: plan.title, prompt: plan.prompt, callId: plan.callId, finalText: plan.finalText,
    ...(key === 'b' ? { question: plan.question, choice: plan.choice } : {}) };
  interruption.signal.throwIfAborted();
  await reply({ ready: true, launchUrl, cases });
  readySent = true;

  input = createInterface({ input: process.stdin, terminal: false });
  for await (const line of input) {
    let quitting = false;
    try {
      interruption.signal.throwIfAborted();
      requireThat(line.length <= 128, 'COLD_HOST_COMMAND');
      let command;
      try { command = JSON.parse(line); }
      catch { throw new FixtureFailure('COLD_HOST_COMMAND'); }
      requireThat(command && typeof command === 'object' && !Array.isArray(command) &&
        Object.keys(command).length === 1 && ['observe', 'quit'].includes(command.op), 'COLD_HOST_COMMAND');
      quitting = command.op === 'quit';
      const row = await observe();
      if (quitting) {
        input.close();
        // Keep the pre-shutdown snapshot: cancelling a still-pending test during
        // failure cleanup must not masquerade as a user decision or answer.
        await closeHost();
        interruption.signal.throwIfAborted();
      }
      await reply(row);
      if (quitting) { cleanQuit = true; break; }
    } catch (error) {
      commandFailed = true;
      await reply({ ok: false, error: { code: failureCode(error) } });
      if (quitting || failureCode(error) !== 'COLD_HOST_COMMAND') break;
    }
  }
  interruption.signal.throwIfAborted();
  requireThat(cleanQuit, 'COLD_HOST_STDIN_CLOSED');
} catch (error) {
  diagnosticWrite('COLD_HOST_FAILED ' + failureCode(error) + '\n');
  if (!readySent && !interruption.signal.aborted) {
    try { await reply({ ready: false, error: { code: failureCode(error) } }); }
    catch { /* A closed private pipe has no alternate output channel. */ }
  }
} finally {
  input?.close();
  try { await closeHost(); }
  catch {
    disposalFailed = true;
    diagnosticWrite('COLD_HOST_FAILED COLD_HOST_SHUTDOWN\n');
  }
}
process.exitCode = cleanQuit && !commandFailed && !disposalFailed && !interruption.signal.aborted ? 0 : 1;
// Native disposal must permit a natural zero exit; a leaked listener cannot pass.
if (disposalFailed) process.exit(1);
