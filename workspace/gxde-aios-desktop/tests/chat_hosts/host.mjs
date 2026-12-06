// Disposable native-Host fixture, not a DSH protocol implementation.
// GXDE_CHAT_HOST_FIXTURE is a read-only installed runtime with the current
// plugins/scripts and plugins/test directories overmounted at that root.
// Run: node host.mjs EMPTY_PRIVATE_HOME A|B, with cwd = EMPTY_PRIVATE_HOME.
import { randomUUID } from 'node:crypto';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

// Install before loading DSH: neither native logging nor an exception payload
// belongs on the controller channel. Only the one ready reply contains a link.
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
const failureCode = error => error instanceof FixtureFailure ? error.code : 'CHAT_HOST_FAILURE';
const interruption = new AbortController();
let host, input, closePromise, plan;
let modelReceipts = 0, readDispatches = 0, observedReads = 0, observationFailure = null, lastCursor = -1;
let cleanQuit = false, commandFailed = false, disposalFailed = false;

function interrupt(code) {
  if (!interruption.signal.aborted) interruption.abort(new FixtureFailure(code));
  process.exitCode = 1;
  input?.close();
}
process.on('uncaughtException', () => interrupt('CHAT_HOST_UNCAUGHT'));
process.on('unhandledRejection', () => interrupt('CHAT_HOST_UNHANDLED'));
process.on('SIGINT', () => interrupt('CHAT_HOST_INTERRUPTED'));
process.on('SIGTERM', () => interrupt('CHAT_HOST_INTERRUPTED'));
process.stdout.on('error', () => interrupt('CHAT_HOST_CONTROL_CLOSED'));
process.stderr.on('error', () => interrupt('CHAT_HOST_DIAGNOSTIC_CLOSED'));

function reply(value) {
  return new Promise((resolveReply, reject) => {
    controlWrite(JSON.stringify(value) + '\n', error => error ? reject(error) : resolveReply());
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
function closeHost() {
  // A quit acknowledgement is sent only after native shutdown completes.
  // Never turn disposal events into successful scenario observations.
  return closePromise ??= (async () => {
    if (!host) return;
    let timer;
    try {
      await Promise.race([
        host.close(),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new FixtureFailure('CHAT_HOST_SHUTDOWN_TIMEOUT')), 10000);
        }),
      ]);
    } finally { clearTimeout(timer); }
  })();
}

async function sessionEvents() {
  const cut = await host.ctx.sessionQuery.observeSession(plan.sessionId, { projectionMode: 'none' });
  try {
    requireThat(cut.header.id === plan.sessionId && cut.header.cwd === plan.workspacePath,
      'CHAT_HOST_EVENT_SESSION');
    const page = await host.rpc('session/events', {
      request: { address: { kind: 'session', sessionId: plan.sessionId }, maxMessages: 100, throughSeq: cut.cursor },
    });
    requireThat(!page.hasMore, 'CHAT_HOST_HISTORY_TRUNCATED');
    const events = cut.events, seen = new Set();
    requireThat(page.cursor === cut.cursor && page.records.length === events.length, 'CHAT_HOST_EVENT_CUT');
    for (const record of page.records) {
      requireThat(record.type === 'event', 'CHAT_HOST_EVENT_RECORD');
      const event = record.event, native = events[event.seq];
      requireThat(native && native.seq === event.seq && native.type === event.type && native.time === event.time &&
        !seen.has(event.seq), 'CHAT_HOST_EVENT_CORRELATION');
      seen.add(event.seq);
    }
    return page;
  } finally { cut[Symbol.dispose](); }
}

async function observe() {
  interruption.signal.throwIfAborted();
  const receiptsBefore = modelReceipts;
  const page = await sessionEvents();
  interruption.signal.throwIfAborted();
  requireThat(!observationFailure, observationFailure);
  requireThat(Number.isSafeInteger(page.cursor) && page.cursor >= lastCursor, 'CHAT_HOST_CURSOR');
  const owners = host.ctx.workspaceRegistry.list();
  requireThat(owners.length === 1 && owners[0].id === plan.workspaceId && owners[0].path === plan.workspacePath &&
    owners[0].sessionIds.length === 1 && owners[0].sessionIds[0] === plan.sessionId, 'CHAT_HOST_SESSION_SCOPE');

  // These counts come from native session/events, not synthesized stream frames.
  // Passive callbacks additionally catch a read before its result is appended,
  // or a model receipt that did not belong to this session's durable steps.
  const row = { ok: true, sessionId: plan.sessionId, userMessages: 0, asks: 0, decisions: 0,
    reads: 0, modelSteps: 0, ended: false, outcome: null, cursor: page.cursor };
  let approvalId, calls = 0, results = 0;
  for (const record of page.records) {
    if (record.type !== 'event') continue;
    const { type, data } = record.event;
    if (type === 'user/message' && data.source?.kind === 'user') {
      row.userMessages++;
      requireThat(textOf(data) === plan.prompt && !!data.source.rpcId, 'CHAT_HOST_PROMPT_MISMATCH');
    } else if (type === 'approval/asked') {
      row.asks++;
      approvalId = data.id;
      requireThat(data.toolName === 'read' && data.callId === plan.callId && typeof data.reason === 'string' &&
        data.reason.includes(plan.workspacePath) && data.reason.includes('note.txt'), 'CHAT_HOST_APPROVAL_SCOPE');
    } else if (type === 'approval/decided') {
      row.decisions++;
      requireThat(data.id === approvalId && data.outcome === 'rejected', 'CHAT_HOST_EXPECTED_REJECT');
      row.outcome = data.outcome;
    } else if (type === 'step/start') {
      row.modelSteps++;
    } else if (type === 'tool/call') {
      calls++;
      requireThat(data.name === 'read' && data.callId === plan.callId && data.arguments === plan.arguments,
        'CHAT_HOST_TOOL_CALL');
    } else if (type === 'tool/result') {
      results++;
      requireThat(data.message.toolCallId === plan.callId, 'CHAT_HOST_TOOL_RESULT');
      if (!data.message.isError) row.reads++;
    } else if (type === 'turn/end') {
      requireThat(!row.ended && data.reason?.kind === 'completed', 'CHAT_HOST_TURN_END');
      row.ended = true;
    }
  }
  requireThat(readDispatches === 0 && observedReads === 0 && row.reads === 0, 'CHAT_HOST_UNEXPECTED_READ');
  requireThat(receiptsBefore <= row.modelSteps, 'CHAT_HOST_MODEL_OUTSIDE_TURN');
  requireThat(row.userMessages <= 1 && row.asks <= 1 && row.decisions <= 1 && row.modelSteps <= 2 &&
    calls <= 1 && results <= 1, 'CHAT_HOST_DUPLICATE_ACTIVITY');
  if (row.ended) {
    requireThat(row.userMessages === 1 && row.asks === 1 && row.decisions === 1 && row.outcome === 'rejected' &&
      row.modelSteps === 2 && modelReceipts === 2 && calls === 1 && results === 1, 'CHAT_HOST_INCOMPLETE_TURN');
  }
  lastCursor = page.cursor;
  return row;
}

try {
  requireThat(process.argv.length === 4 && ['A', 'B'].includes(process.argv[3]), 'CHAT_HOST_ARGUMENTS');
  const home = resolve(process.argv[2]), key = process.argv[3];
  requireThat(process.cwd() === home, 'CHAT_HOST_CWD');
  const homeStat = await stat(home);
  requireThat(homeStat.isDirectory() && homeStat.uid === process.getuid() && (homeStat.mode & 0o077) === 0,
    'CHAT_HOST_PRIVATE_HOME');
  const fixture = process.env.GXDE_CHAT_HOST_FIXTURE;
  requireThat(typeof fixture === 'string' && isAbsolute(fixture), 'CHAT_HOST_FIXTURE_ROOT');
  process.umask(0o077);
  Object.assign(process.env, { HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'), XDG_STATE_HOME: join(home, 'state') });
  const fixtureUrl = pathToFileURL(join(fixture, '/'));
  const [{ contextHome, startContextHost }, { desktopWorkspaceLayer }, { installedRuntime, runtimeModule }] = await Promise.all([
    import(new URL('test/context-host.mjs', fixtureUrl)),
    import(new URL('scripts/local-profile.mjs', fixtureUrl)),
    import(new URL('scripts/runtime-manifest.mjs', fixtureUrl)),
  ]);
  const runtime = installedRuntime(fixture);
  requireThat(runtime !== null, 'CHAT_HOST_PACKAGED_RUNTIME');
  const [{ prepareProfile }, { LlmAdapter }] = await Promise.all([
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'))),
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-llm'))),
  ]);
  const root = await contextHome();
  await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
  const profile = prepareProfile('web'), layer = desktopWorkspaceLayer();
  const gatePath = runtimeModule(runtime, 'gxde-plugin-workspace/read-approval');
  const gateUrl = pathToFileURL(gatePath).href;
  requireThat(layer.some(patch => patch.insert?.some(entry =>
    entry.id === 'gxde-workspace-read-approval' && entry.name === gatePath)), 'CHAT_HOST_READ_GATE_LAYER');
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...layer]), { mode: 0o600 });
  const provider = 'gxde-chat-host-local-read', model = 'one-native-read';
  host = await startContextHost({ ...root, patches: [
    { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
  ] });
  interruption.signal.throwIfAborted();
  const { ctx, rpc } = host;
  const policy = [...ctx.loader.entries()].find(entry => entry.options.id === 'gxde-workspace-read-approval');
  requireThat(ctx.approval && ctx.tools && policy?.fiber && !policy.disabled && policy.options.name === gateUrl,
    'CHAT_HOST_NATIVE_READ_GATE');

  class ReadIntentModel extends LlmAdapter {
    async resolveModel(route, id) {
      requireModel(route === provider && id === model, 'CHAT_HOST_MODEL_ROUTE');
      return { provider, id, name: 'N02 local read intent', context: { contextWindow: 65536 } };
    }
    async listModels(route) { return [await this.resolveModel(route, model)]; }
    async *stream(options) {
      const step = ++modelReceipts;
      requireModel(plan && options.sessionId === plan.sessionId && !options.purpose &&
        options.provider === provider && options.model === model, 'CHAT_HOST_MODEL_SESSION');
      let users = 0, user, answers = 0, answer;
      for (const message of options.messages) {
        if (message.role === 'user' && message.source?.kind === 'user') { users++; user = message; }
        if (message.role === 'tool' && message.toolCallId === plan.callId) { answers++; answer = message; }
      }
      requireModel(users === 1 && textOf(user) === plan.prompt && !!user.source.rpcId, 'CHAT_HOST_MODEL_PROMPT');
      if (step === 1) {
        requireModel(answers === 0 && options.tools?.some(tool => tool.name === 'read'), 'CHAT_HOST_NATIVE_READ_MISSING');
        const block = { type: 'tool-call', id: plan.callId, name: 'read', arguments: plan.arguments };
        yield { type: 'block-start', index: 0, blockType: 'tool-call' };
        yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
        yield { type: 'block-end', index: 0, block };
        yield { type: 'finish', reason: { kind: 'tool-calls' } };
        return;
      }
      requireModel(step === 2 && answers === 1 && answer.isError === true, 'CHAT_HOST_NATIVE_REJECTION_MISSING');
      // Native DSH supplies the denied tool result. There is no paraphrased or
      // fabricated result and no controller-side approval response.
      yield { type: 'finish', reason: { kind: 'stop' } };
    }
  }
  ctx.llm.registerAdapter([provider], new ReadIntentModel());
  await writeFile(join(root.workspace, 'note.txt'), `Harmless N02 host ${key} fixture.`, { flag: 'wx', mode: 0o600 });
  const { workspace } = await rpc('workspace/create', { request: { path: root.workspace } });
  const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
  requireThat(typeof sessionId === 'string' && sessionId.length > 0, 'CHAT_HOST_SESSION_ID');
  const title = `N02 ${key}`, prompt = `Read the local note for ${title}.`;
  await rpc('session/rename', { request: { sessionId, title } });
  await rpc('session/selectModel', { request: { sessionId, provider, model } });
  const owner = ctx.workspaceRegistry.get(workspace.workspaceId);
  requireThat(owner?.sessionIds.length === 1 && owner.sessionIds[0] === sessionId && owner.path === root.workspace,
    'CHAT_HOST_REGISTERED_SESSION');
  const { agent } = await ctx.sessionController.resolveAgent(sessionId);
  requireThat(agent.session.header.id === sessionId && agent.session.header.cwd === owner.path &&
    ctx.approval.effectivePolicy(agent.session) === 'ask' && agent.ctx.tools.get('read', agent)?.name === 'read',
    'CHAT_HOST_SESSION_POLICY');
  plan = { sessionId, workspaceId: owner.id, workspacePath: owner.path, title, prompt,
    callId: 'read_' + randomUUID(), arguments: JSON.stringify({ file_path: 'note.txt' }) };
  ctx.on('tools/execute', (exec, next) => {
    if (exec.agent?.session.id === plan.sessionId && exec.name === 'read') {
      readDispatches++;
      if (exec.callId !== plan.callId) observationFailure ??= 'CHAT_HOST_READ_CALL_SCOPE';
    }
    return next();
  });
  ctx.on('fs/observed', (_target, observation, actor) => {
    if (actor?.agent && observation.kind === 'present') observedReads++;
  });
  const initial = await observe();
  requireThat(initial.userMessages === 0 && initial.asks === 0 && initial.decisions === 0 &&
    initial.modelSteps === 0 && modelReceipts === 0 && !initial.ended, 'CHAT_HOST_NOT_FRESH');
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl());
  const endpoint = new URL(launchUrl);
  requireThat(endpoint.protocol === 'http:' && endpoint.hostname === '127.0.0.1' && Number(endpoint.port) > 0 &&
    !endpoint.username && !endpoint.password, 'CHAT_HOST_LOOPBACK');
  interruption.signal.throwIfAborted();
  await reply({ ready: true, launchUrl, sessionId, title, prompt });

  input = createInterface({ input: process.stdin, terminal: false });
  for await (const line of input) {
    let quitting = false;
    try {
      interruption.signal.throwIfAborted();
      let command;
      try { command = JSON.parse(line); }
      catch { throw new FixtureFailure('CHAT_HOST_COMMAND'); }
      requireThat(command && typeof command === 'object' && !Array.isArray(command) &&
        Object.keys(command).length === 1 && ['observe', 'quit'].includes(command.op), 'CHAT_HOST_COMMAND');
      quitting = command.op === 'quit';
      const row = await observe();
      if (quitting) {
        input.close();
        await closeHost();
        interruption.signal.throwIfAborted();
      }
      await reply(row);
      if (quitting) { cleanQuit = true; break; }
    } catch (error) {
      commandFailed = true;
      await reply({ ok: false, error: { code: failureCode(error) } });
      if (quitting || failureCode(error) !== 'CHAT_HOST_COMMAND') break;
    }
  }
  interruption.signal.throwIfAborted();
  requireThat(cleanQuit, 'CHAT_HOST_STDIN_CLOSED');
} catch (error) {
  diagnosticWrite('CHAT_HOST_FAILED ' + failureCode(error) + '\n');
} finally {
  input?.close();
  try { await closeHost(); }
  catch {
    disposalFailed = true;
    diagnosticWrite('CHAT_HOST_FAILED CHAT_HOST_SHUTDOWN\n');
  }
}
process.exitCode = cleanQuit && !commandFailed && !disposalFailed && !interruption.signal.aborted ? 0 : 1;
// Success requires natural process exit after native disposal. Only a failed
// disposal is forcibly terminated, so a leaked listener cannot look successful.
if (disposalFailed) process.exit(1);
