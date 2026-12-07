// Installed-DSH question fixture, following ../chat_hosts/cold_host.mjs.
// The only model fixture is an LlmAdapter emitting supported stock tool calls.
// The private pipe can observe, cancel one owned turn, or quit; never answer.
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { isDeepStrictEqual as equal } from 'node:util';

process.umask(0o077);
const output = process.stdout.write.bind(process.stdout);
for (const stream of [process.stdout, process.stderr]) {
  stream.write = (_chunk, encoding, callback) => {
    const done = typeof encoding === 'function' ? encoding : callback;
    if (typeof done === 'function') queueMicrotask(done);
    return true;
  };
}
class Failure extends Error {}
const need = (value, code) => { if (!value) throw new Failure(code); };
const textOf = message => message.content.filter(part => part.type === 'text').map(part => part.text).join('\n');
const digest = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
const plans = new Map(), sessions = new Map(), deliveries = new Map();
const wire = { prompts: 0, replies: 0, continued: 0, cancels: 0 };
let host, input, restoreSend, observationFailure, closePromise, quitting = false;
let withdrawalRequested = false, readySent = false;
const failObservation = error => { observationFailure ??= error instanceof Failure ? error.message : 'observer-failed'; };
const reply = value => new Promise((done, reject) => {
  const line = JSON.stringify(value) + '\n';
  need(Buffer.byteLength(line) < 32768, 'control-reply-too-large');
  output(line, error => error ? reject(error) : done());
});

function answerMatches(message, plan) {
  if (message.isError || message.content.length !== 1 || message.content[0].type !== 'text') return false;
  try { return equal(JSON.parse(message.content[0].text), { answers: plan.answers }); }
  catch { return false; }
}

function observeDelivery(socket, text, streams) {
  if (typeof text !== 'string') return;
  const frame = JSON.parse(text), event = frame.value;
  if (frame.type !== 'item' || !event || typeof event !== 'object') return;
  let stream = streams.get(socket);
  if (event.type === 'ready' && typeof event.clientId === 'string') {
    need(!stream, 'extra-event-generation');
    stream = { id: frame.streamId, clientId: event.clientId };
    streams.set(socket, stream);
  }
  if (!stream || stream.id !== frame.streamId) return;
  if (event.type === 'waterfall') {
    const plan = sessions.get(event.agentId);
    need(event.event === 'user-questions/request' && plan && plan.dispatches === 1 && !plan.delivery &&
      !event.request.wait && equal(event.request.questions, plan.questions), 'unexpected-stock-question');
    need(typeof event.eventId === 'string' && !deliveries.has(event.eventId), 'event-id-not-unique');
    // Legacy frames have no callId: correlate their exact question batch and
    // Agent identity with the one native tools/execute and durable tool/call.
    plan.delivery = { eventId: event.eventId, sessionId: plan.sessionId, callId: plan.callId,
      clientId: stream.clientId, cancelled: false };
    deliveries.set(event.eventId, plan);
  } else if (event.type === 'cancel') {
    const plan = deliveries.get(event.eventId);
    need(plan && !plan.delivery.cancelled, 'unexpected-wire-cancellation');
    plan.delivery.cancelled = true;
  }
}

function observeHttp(request, response) {
  if (request.method !== 'POST') return;
  const path = request.url?.split('?', 1)[0];
  if (path === '/api/session/prompt') wire.prompts++;
  if (path === '/api/session/cancel') wire.cancels++;
  if (path === '/api/userQuestions/answer') wire.continued++;
  if (path !== '/api/$events/result') return;
  wire.replies++;
  // Passive listeners share the native HTTP stream. No headers are inspected;
  // no request, response, routing, authentication or gateway decision is changed.
  let bytes = 0, chunks = [], receipt;
  request.on('data', chunk => {
    bytes += chunk.length;
    if (bytes <= 32768) chunks.push(chunk);
    else { chunks = []; observationFailure ??= 'result-body-too-large'; }
  });
  request.once('end', () => {
    try {
      need(bytes <= 32768, 'result-body-too-large');
      const frame = JSON.parse(Buffer.concat(chunks).toString('utf8'));
      chunks = [];
      const args = frame.payload?.args, plan = deliveries.get(args?.eventId);
      need(frame.type === 'client-request' && frame.method === '$events/result' && plan &&
        !plan.response && plan.delivery.clientId === args.clientId && !plan.delivery.cancelled,
      'response-not-original-delivery');
      need(plan.key !== 'withdraw', 'late-response-after-withdrawal');
      const outcome = args.outcome;
      need(plan.key === 'submit' ? outcome?.kind === 'result' && equal(outcome.value, { answers: plan.answers })
        : outcome?.kind === 'rejected' && outcome.error?.name === 'UserQuestionError' &&
          outcome.error?.code === 'ASK_CANCELLED', 'response-outcome-mismatch');
      receipt = plan.response = { sessionId: plan.sessionId, eventId: args.eventId, callId: plan.callId,
        callIdSource: 'native-tool-call', kind: outcome.kind, code: outcome.error?.code ?? null, originalClient: true,
        answerMatched: plan.key === 'submit', http: null };
    } catch (error) { failObservation(error); }
  });
  response.once('finish', () => {
    if (receipt) receipt.http = response.statusCode;
    else observationFailure ??= 'response-finished-without-observation';
  });
}

async function observePlan(plan) {
  const cut = await host.ctx.sessionQuery.observeSession(plan.sessionId, { projectionMode: 'none' });
  try {
    need(cut.header.id === plan.sessionId && cut.header.cwd === plan.cwd, 'native-session-owner');
    const row = { sessionId: plan.sessionId, callId: plan.callId, cursor: cut.cursor,
      historyHash: digest(cut.events), prompts: 0, calls: 0, results: 0, modelReceipts: plan.modelReceipts,
      consumerMatched: plan.consumerMatched, dispatches: plan.dispatches, pending: false,
      delivery: plan.delivery ? { eventId: plan.delivery.eventId, sessionId: plan.delivery.sessionId,
        callId: plan.delivery.callId, callIdSource: 'native-tool-call', cancelled: plan.delivery.cancelled } : null,
      response: plan.response ?? null, nativeCancellationCode: null, end: null, final: false };
    let turn, step, callTurn, callStep;
    for (const { type, data } of cut.events) {
      // The stock preset records its initial policy; it is not an approval request or decision.
      if (type.startsWith('approval/'))
        need(type === 'approval/policy' && turn === undefined && data.policy === 'ask', 'unexpected-approval');
      if (type === 'user/message' && data.source?.kind === 'user') {
        need(++row.prompts === 1 && data.source.rpcId && textOf(data) === plan.prompt, 'wrong-user-prompt');
      } else if (type === 'turn/start') {
        need(turn === undefined, 'extra-turn'); turn = data.turn;
      } else if (type === 'step/start') {
        need(data.turn === turn, 'wrong-step-turn'); step = data.step;
      } else if (type === 'tool/call') {
        need(++row.calls === 1 && data.turn === turn && data.step === step &&
          data.callId === plan.callId && data.name === 'ask_user_question' && data.arguments === plan.arguments,
        'wrong-native-tool-call');
        callTurn = data.turn; callStep = data.step;
      } else if (type === 'tool/result') {
        need(++row.results === 1 && row.calls === 1 && data.turn === callTurn && data.step === callStep &&
          data.message.toolCallId === plan.callId, 'wrong-native-result-owner');
        need(plan.key === 'submit' ? answerMatches(data.message, plan) : data.message.isError === true,
          'wrong-stock-consumer-result');
        if (plan.key === 'cancel') {
          need(data.error?.name === 'UserQuestionError' && data.error?.code === 'ASK_CANCELLED', 'wrong-native-rejection-code');
          row.nativeCancellationCode = data.error.code;
        }
      } else if (type === 'assistant/message' && textOf(data.message)) {
        need(!row.final && data.turn === turn && data.step === step && !data.interrupted &&
          textOf(data.message) === plan.finalText && plan.consumerMatched, 'unexpected-final-text');
        row.final = true;
      } else if (type === 'turn/end') {
        need(!row.end && data.turn === turn, 'wrong-native-turn-end');
        row.end = data.reason;
        need(plan.key === 'withdraw' ? withdrawalRequested && row.end?.kind === 'aborted' &&
          row.end.reason?.kind === 'user' : row.end?.kind === 'completed', 'unexpected-turn-end');
      }
    }
    if (row.end && plan.key !== 'withdraw') need(row.prompts === 1 && row.calls === 1 && row.results === 1 &&
      row.modelReceipts === 2 && row.consumerMatched && row.final, 'consumer-did-not-complete');
    need(plan.modelReceipts <= (plan.key === 'withdraw' ? 1 : 2), 'extra-model-receipt');
    return row;
  } finally { cut[Symbol.dispose](); }
}

async function observe() {
  for (let attempt = 0; attempt < 4; attempt++) {
    const before = host.ctx.typertGateway.getPendingRemoteEvents(), cases = {};
    for (const [key, plan] of plans) cases[key] = await observePlan(plan);
    const after = host.ctx.typertGateway.getPendingRemoteEvents();
    if (!equal(before, after)) continue;
    for (const pending of after) {
      const plan = sessions.get(String(pending.agentId));
      need(plan && pending.event === 'user-questions/request' && !cases[plan.key].pending, 'foreign-pending-event');
      cases[plan.key].pending = true;
    }
    need(!observationFailure, observationFailure);
    need(host.network.blocked === 0 && wire.prompts <= 3 && wire.replies <= 2 && wire.continued === 0 &&
      wire.cancels <= 1, 'unexpected-network-write');
    return { ok: true, mode: 'legacy-foreground', wire: { ...wire }, cases };
  }
  throw new Failure('observation-busy');
}

function closeHost() {
  return closePromise ??= (async () => {
    const server = host?.ctx.webServer.server;
    let timeout;
    try {
      if (host) await Promise.race([host.close(), new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Failure('host-shutdown-timeout')), 10000);
      })]);
    } finally {
      clearTimeout(timeout);
      server?.removeListener('request', observeHttp);
      restoreSend?.();
    }
  })();
}

try {
  need(process.argv.length === 3, 'host-arguments');
  const home = resolve(process.argv[2]), info = await stat(home);
  need(process.cwd() === home && info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077),
    'host-home-not-private');
  const fixture = process.env.GXDE_CHAT_HOST_FIXTURE;
  need(fixture === '/fixture', 'fixture-not-isolated');
  const fixtureUrl = pathToFileURL(fixture + '/');
  const [{ contextHome, startContextHost }, { desktopWorkspaceLayer }, { installedRuntime, runtimeModule }] = await Promise.all([
    import(new URL('test/context-host.mjs', fixtureUrl)), import(new URL('scripts/local-profile.mjs', fixtureUrl)),
    import(new URL('scripts/runtime-manifest.mjs', fixtureUrl)),
  ]);
  const runtime = installedRuntime(fixture);
  need(runtime?.manifest.versions.node === '24.12.0' &&
    runtime.manifest.versions['@deepseek-ai/dsh'] === '0.2.2-rc.1', 'wrong-installed-runtime');
  const [{ prepareProfile }, { LlmAdapter }, { composeEntries }] = await Promise.all([
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot'))),
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-llm'))),
    import(pathToFileURL(runtimeModule(runtime, '@deepseek-ai/dsh-app-boot'))),
  ]);
  const root = await contextHome(), profile = prepareProfile('web');
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...desktopWorkspaceLayer()]), { mode: 0o600 });
  const standard = composeEntries([...profile.layers.map(layer => layer.patches), profile.patches])
    .find(entry => entry.id === 'preset-standard');
  need(standard?.config.plugins.filter(entry => entry.id === 'tool-ask-user').length === 1, 'stock-preset-missing');
  const plugins = standard.config.plugins.map(entry => entry.id === 'tool-ask-user' ? { ...entry,
    name: runtimeModule(runtime, '@deepseek-ai/dsh-tool-ask-user'), config: { ...entry.config, mode: 'legacy' } } : entry);
  const WebSocket = createRequire(new URL('package.json', fixtureUrl))('ws');
  const nativeSend = WebSocket.prototype.send, streams = new WeakMap();
  // Tap the actual installed transport's encoded frames; always send untouched.
  WebSocket.prototype.send = function (text, ...args) {
    const result = nativeSend.call(this, text, ...args);
    try { observeDelivery(this, text, streams); } catch (error) { failObservation(error); }
    return result;
  };
  restoreSend = () => { WebSocket.prototype.send = nativeSend; };
  const provider = 'gxde-question-local', model = 'three-stock-questions';
  host = await startContextHost({ ...root, patches: [{ id: 'llm-pi-ai', disabled: true },
    { id: 'agent-default-model', config: { provider, model } },
    { id: 'preset-standard', config: { ...standard.config, plugins } }] });
  host.ctx.webServer.server.prependListener('request', observeHttp);
  class QuestionModel extends LlmAdapter {
    async resolveModel(route, id) {
      need(route === provider && id === model, 'model-route');
      return { provider, id, name: 'Private stock question witness', context: { contextWindow: 65536 } };
    }
    async listModels(route) { return [await this.resolveModel(route, model)]; }
    async *stream(options) {
      try {
        const plan = sessions.get(options.sessionId);
        need(plan && !options.purpose && options.provider === provider && options.model === model, 'model-owner');
        const users = options.messages.filter(item => item.role === 'user' && item.source?.kind === 'user');
        const answers = options.messages.filter(item => item.role === 'tool');
        need(users.length === 1 && textOf(users[0]) === plan.prompt && users[0].source.rpcId, 'model-prompt');
        if (++plan.modelReceipts === 1) {
          const tool = options.tools?.find(item => item.name === 'ask_user_question');
          need(tool && !Object.hasOwn(tool.parameters.properties, 'timeout') && answers.length === 0, 'stock-blocking-tool');
          const block = { type: 'tool-call', id: plan.callId, name: 'ask_user_question', arguments: plan.arguments };
          yield { type: 'block-start', index: 0, blockType: 'tool-call' };
          yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
          yield { type: 'block-end', index: 0, block };
          yield { type: 'finish', reason: { kind: 'tool-calls' } };
          return;
        }
        need(plan.key !== 'withdraw' && plan.modelReceipts === 2 && answers.length === 1 &&
          answers[0].toolCallId === plan.callId && plan.response &&
          (plan.key === 'submit' ? answerMatches(answers[0], plan) : answers[0].isError === true), 'model-consumer-result');
        plan.consumerMatched = true;
        yield { type: 'block-start', index: 0, blockType: 'text' };
        yield { type: 'text-delta', index: 0, text: plan.finalText };
        yield { type: 'block-end', index: 0, block: { type: 'text', text: plan.finalText } };
        yield { type: 'finish', reason: { kind: 'stop' } };
      } catch (error) { failObservation(error); throw error; }
    }
  }
  host.ctx.llm.registerAdapter([provider], new QuestionModel());
  const cwd = join(root.workspace, 'question-card'); await mkdir(cwd, { mode: 0o700 });
  const { workspace } = await host.rpc('workspace/create', { request: { path: cwd } });
  for (const key of ['submit', 'cancel', 'withdraw']) {
    const { sessionId } = await host.rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
    const tag = key.toUpperCase(), title = 'Question card ' + key;
    const options = (labels, details) => labels.map((label, index) => ({ label: tag + ' ' + label, description: tag + ' ' + details[index] }));
    const questions = [
      { id: key + '-color', header: tag + ' Color', question: 'Which synthetic color should ' + key + ' keep?',
        options: options(['Amber', 'Violet', 'Jade'], ['A warm outline.', 'A cool outline.', 'A green outline.']), multiSelect: false },
      { id: key + '-materials', header: tag + ' Materials', question: 'Which synthetic materials should ' + key + ' include?',
        options: options(['Paper card', 'Cloth ribbon', 'Glass bead'], ['A flat paper insert.', 'A soft woven strip.', 'A polished round bead.']), multiSelect: true },
      { id: key + '-note', header: tag + ' Notes', question: 'What should the private note say for ' + key + '?', multiSelect: false },
    ];
    const plan = { key, sessionId, cwd, title, questions, prompt: 'Ask the three private synthetic questions for ' + key + '.',
      callId: 'question_' + key + '_' + randomUUID(), finalText: 'Stock question ' + key + ' consumer matched.',
      modelReceipts: 0, dispatches: 0, consumerMatched: false };
    plan.answers = [{ id: questions[0].id, selected: [questions[0].options[1].label] },
      { id: questions[1].id, selected: [questions[1].options[0].label, questions[1].options[2].label] },
      { id: questions[2].id, selected: [], custom: 'Private violet note.\nSecond synthetic line.' }];
    plan.arguments = JSON.stringify({ questions: questions.map(({ multiSelect, ...question }) => ({ ...question, multi_select: multiSelect })) });
    plans.set(key, plan); sessions.set(sessionId, plan);
    await host.rpc('session/rename', { request: { sessionId, title } });
    await host.rpc('session/selectModel', { request: { sessionId, provider, model } });
  }
  host.ctx.on('tools/execute', (exec, next) => {
    const plan = sessions.get(exec.agent?.session.id);
    if (!plan || exec.name !== 'ask_user_question' || exec.callId !== plan.callId || ++plan.dispatches !== 1)
      observationFailure ??= 'unexpected-tool-dispatch';
    return next();
  });
  const launchUrl = host.ctx.connection.authenticatedUrl(host.ctx.webApp.getAdvertisedUrl());
  const endpoint = new URL(launchUrl);
  need(endpoint.protocol === 'http:' && endpoint.hostname === '127.0.0.1' && endpoint.port && !endpoint.username && !endpoint.password,
    'host-not-loopback');
  const cases = Object.fromEntries([...plans].map(([key, plan]) => [key, { sessionId: plan.sessionId, callId: plan.callId,
    title: plan.title, prompt: plan.prompt, questions: plan.questions, answers: plan.answers, finalText: plan.finalText }]));
  await reply({ ready: true, launchUrl, cases }); readySent = true;
  input = createInterface({ input: process.stdin, terminal: false });
  for await (const line of input) {
    need(line.length <= 64, 'invalid-command');
    const command = JSON.parse(line);
    need(command && Object.keys(command).length === 1 && ['observe', 'withdraw', 'quit'].includes(command.op), 'invalid-command');
    if (command.op === 'withdraw') {
      const current = await observe();
      need(!withdrawalRequested && current.cases.withdraw.pending && !current.cases.withdraw.response, 'withdrawal-not-live');
      withdrawalRequested = true;
      need((await host.rpc('session/cancel', { request: { sessionId: plans.get('withdraw').sessionId } })).accepted,
        'native-cancel-refused');
    }
    const row = await observe();
    if (command.op === 'quit') { await closeHost(); quitting = true; }
    await reply(row);
    if (quitting) break;
  }
  need(quitting, 'controller-closed-before-quit');
} catch (error) {
  process.exitCode = 1;
  try { await reply({ ...(readySent ? { ok: false } : { ready: false }), error: {
    code: error instanceof Failure ? error.message : 'question-host-failed' } }); } catch { /* private pipe closed */ }
} finally {
  input?.close();
  try { await closeHost(); } catch { process.exitCode = 1; }
}
// Do not force a successful exit: leaked stock handles must fail the parent deadline.
