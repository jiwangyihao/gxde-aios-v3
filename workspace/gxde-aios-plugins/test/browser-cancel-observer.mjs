// Passive native plugin, loaded next to installed-host-observer through the ordinary HOME overlay.
// That observer alone owns login, counters and its private socket. This plugin has no control endpoint,
// controller calls, approval handler, tool registration, event append, or cancellation implementation.
import assert from 'node:assert/strict';
import { appendFileSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { lastPrompt, modelMessageEvidence, textEvidence, textOf } from './browser-cancel-receiver.mjs';

export const name = 'gxde-browser-cancel-observer';
export const inject = ['connection', 'sessions', 'agents', 'tools'];

// Frozen SDK references, not observed outcomes. In particular an arbitrary tool-owned error need not
// carry ABORTED: complete() only replaces success, and non-HarnessError throws have no error.info.
export const nativeContracts = {
  version: '0.2.2-rc.1',
  cancel: {source: 'dsh-api-session-controller/lib/index.js:960-965', keepInbox: true, acceptedMeans: 'request acknowledged, not drained'},
  queue: {source: 'dsh-agent-loop/lib/index.js:564-584', afterAbort: 'next-turn'},
  terminal: {source: 'dsh-agent-loop/lib/index.js:800-822', userCancellation: {kind: 'aborted', reason: {kind: 'user'}}},
  mcp: {sources: ['dsh-experimental-browser-use-runtime/lib/types/mcp.js:148-168', 'dsh-mcp-client/lib/index.js:140-147']},
  normalization: {sources: ['dsh-tools/lib/pipeline.js:443-478', 'dsh-tools/lib/pipeline.js:488-565',
    'dsh-tools/lib/pipeline.js:835-863', 'dsh-tools/lib/pipeline.js:909-945', 'dsh-tools/lib/shared-DTdn5dXO.js:566-568'],
    lateSuccess: {isError: true, error: {message: 'tool call aborted', info: {name: 'AbortError', code: 'ABORTED'}}},
    notStarted: {isError: true, error: {message: 'tool call aborted before dispatch', info: {name: 'AbortError', code: 'ABORTED_BEFORE_DISPATCH'}}},
    toolOwnedErrors: 'retained, not relabeled'},
  durableTool: {source: 'dsh-tools/lib/pipeline.js:185-212', error: 'result.error.info, when present', sourceEventSeqs: '[tool/call.seq]'},
  interrupted: {source: 'dsh-agent-loop/lib/index.js:886-928',
    visiblePrefix: 'assistant/message with interrupted:true', noVisiblePrefix: 'assistant/attempt'},
  events: {sources: ['dsh-session/lib/types/types.d.ts:261-396,497-519', 'dsh-agent/lib/types/types.d.ts:90-103',
    'dsh-agent/lib/types/runtime-types.d.ts:132-162'],
    queuedTurn: 'absent; never assign the current turn to inbox/user work',
    promptIdentity: 'dsh-api-session-controller/lib/index.js:4048-4060: source.rpcId is request.requestId'},
  http: {sources: ['dsh-client-connection/lib/types/index.d.ts:19-27', 'dsh-client-connection/lib/index.js:40-100,888-915,1044-1055'],
    requestEnvelope: 'payload.args.request',
    hook: 'connection/request; authenticated native HTTP exchange, unchanged delegation'},
};

const pick = (value, keys) => Object.fromEntries(keys.filter(key => value?.[key] !== undefined).map(key => [key, value[key]]));

function errorEvidence(error, markers) {
  if (typeof error !== 'object' || error === null) return textEvidence(String(error), markers);
  const result = pick(error, ['name', 'code']);
  for (const key of ['message', 'reason']) if (typeof error[key] === 'string') result[key] = textEvidence(error[key], markers);
  if (error.info !== undefined) result.info = errorEvidence(error.info, markers);
  return result;
}

function reasonEvidence(reason, markers) {
  if (typeof reason !== 'object' || reason === null) return textEvidence(String(reason), markers);
  const result = pick(reason, ['kind']);
  if (reason.reason !== undefined) result.reason = reasonEvidence(reason.reason, markers);
  if (reason.error !== undefined) result.error = errorEvidence(reason.error, markers);
  if (reason.failure !== undefined) result.failure = errorEvidence(reason.failure, markers);
  return result;
}

function chunkEvidence(chunk, markers) {
  const result = pick(chunk, ['type', 'index', 'blockType', 'id', 'name']);
  for (const key of ['text', 'argumentsDelta']) if (typeof chunk[key] === 'string') result[key] = textEvidence(chunk[key], markers);
  if (chunk.block !== undefined) result.block = modelMessageEvidence({content: [chunk.block]}, {}, markers).blocks[0];
  if (chunk.reason !== undefined) result.reason = reasonEvidence(chunk.reason, markers);
  return result; // Opaque provider replay state and unrelated accounting payloads are not exported.
}

function streamEvidence(stream, markers) {
  return stream.map(record => {
    const result = pick(record, ['type', 'time0', 'time', 'index', 'dt', 'id', 'name']);
    if (record.texts !== undefined) result.texts = textEvidence(record.texts.join(''), markers);
    if (record.args !== undefined) result.args = textEvidence(record.args.join(''), markers);
    if (record.chunk !== undefined) result.chunk = chunkEvidence(record.chunk, markers);
    return result;
  });
}

export function sessionEventEvidence(sessionId, event, prompts, markers) {
  const result = {sessionId, ...pick(event, ['type', 'seq', 'time', 'sourceEventSeqs', 'surfaceOp', 'ignorable'])};
  const data = event.data;
  result.data = pick(data, ['turn', 'step', 'callId', 'name', 'interrupted', 'requestId', 'attemptId', 'revision', 'index']);
  if (event.type === 'user/message') result.data = modelMessageEvidence(data, prompts, markers);
  if (event.type === 'agent/inbox/spliced') result.data = {...pick(data, ['target', 'start', 'removedCount', 'outcome']),
    inserted: data.inserted.map(message => modelMessageEvidence(message, prompts, markers))};
  if (data.message !== undefined) result.data.message = modelMessageEvidence(data.message, prompts, markers);
  if (typeof data.arguments === 'string') result.data.arguments = textEvidence(data.arguments, markers);
  if (data.reason !== undefined) result.data.reason = reasonEvidence(data.reason, markers);
  if (data.error !== undefined) result.data.error = errorEvidence(data.error, markers);
  if (data.stream !== undefined) result.data.stream = streamEvidence(data.stream, markers);
  const admitted = event.type === 'user/message' ? [result.data]
    : event.type === 'agent/inbox/spliced' ? result.data.inserted : [];
  result.promptTags = [...new Set(admitted.filter(message => message.source?.kind === 'user' && message.prompt)
    .map(message => message.prompt))];
  return result;
}

// This tap does not add a data/readable listener, resume/read/pipe a request, or replace its body.
// It observes data already emitted by the native consumer. Response calls delegate byte-for-byte with
// the original arguments, return values, this and errors. Only these two small RPCs are bounded/copied.
export async function observeHttp(req, res, next, mark, prompts, markers) {
  const endpoint = new URL(req.url, 'http://127.0.0.1').pathname;
  if (req.method !== 'POST' || !['/api/session/cancel', '/api/session/prompt'].includes(endpoint)) return next();
  const collect = () => {
    let bytes = 0, chunks = [];
    return {
      add(chunk, encoding) {
        if (!(typeof chunk === 'string' || chunk instanceof Uint8Array)) return;
        const buffer = typeof chunk === 'string' ? Buffer.from(chunk, encoding) : chunk;
        bytes += buffer.byteLength;
        if (bytes <= 16384) chunks.push(buffer);
        else chunks = [];
      },
      parse() {
        if (bytes > 16384) return {bytes, overflow: true};
        try { return {bytes, value: JSON.parse(Buffer.concat(chunks, bytes))}; }
        catch { return {bytes, invalidJson: true}; }
      },
    };
  };
  const incoming = collect(), outgoing = collect();
  let request;
  const recordRequest = () => {
    if (request !== undefined) return;
    const parsed = incoming.parse(), value = parsed.value;
    request = {...pick(parsed, ['bytes', 'overflow', 'invalidJson']), ...pick(value, ['type', 'rpcId', 'method'])};
    const input = value?.payload?.args?.request;
    if (input !== undefined) {
      request.payload = {args: {request: pick(input, ['sessionId', 'requestId', 'mode'])}};
      if (input.content !== undefined) {
        request.payload.args.request.content = textEvidence(textOf(input.content), markers);
        const prompt = lastPrompt([{role: 'user', content: input.content}], prompts);
        if (prompt !== null) request.payload.args.request.prompt = prompt.task;
      }
    }
    mark('http-request', {endpoint, request});
  };
  const emit = req.emit, write = res.write, end = res.end;
  const tappedEmit = function (event, ...args) {
    if (event === 'data') incoming.add(args[0]);
    if (event === 'end') recordRequest();
    return Reflect.apply(emit, this, [event, ...args]);
  };
  const tappedWrite = function (...args) {
    outgoing.add(args[0], typeof args[1] === 'string' ? args[1] : undefined);
    return Reflect.apply(write, this, args);
  };
  const tappedEnd = function (...args) {
    outgoing.add(args[0], typeof args[1] === 'string' ? args[1] : undefined);
    return Reflect.apply(end, this, args);
  };
  req.emit = tappedEmit;
  res.write = tappedWrite;
  res.end = tappedEnd;
  res.once('finish', () => mark('http-response-finish', {endpoint, rpcId: request?.rpcId, statusCode: res.statusCode}));
  res.once('close', () => mark('http-response-close', {endpoint, rpcId: request?.rpcId,
    statusCode: res.statusCode, finished: res.writableFinished}));
  try { return await next(); }
  catch (error) {
    mark('http-bridge-error', {endpoint, rpcId: request?.rpcId, error: errorEvidence(error, markers)});
    throw error;
  } finally {
    if (req.emit === tappedEmit) req.emit = emit;
    if (res.write === tappedWrite) res.write = write;
    if (res.end === tappedEnd) res.end = end;
    recordRequest();
    const parsed = outgoing.parse(), value = parsed.value;
    const response = {...pick(parsed, ['bytes', 'overflow', 'invalidJson']), ...pick(value, ['type', 'rpcId'])};
    if (value?.result !== undefined) {
      response.result = pick(value.result, ['ok']);
      if (value.result.value !== undefined) response.result.value = pick(value.result.value, ['accepted']);
      if (value.result.error !== undefined) response.result.error = errorEvidence(value.result.error, markers);
    }
    // An HTTP 200 alone is NOT accepted:true. Preserve an absent/failed native acknowledgement.
    mark('http-response', {endpoint, request, response, statusCode: res.statusCode, writableEnded: res.writableEnded});
  }
}

export async function apply(ctx) {
  const root = realpathSync(process.env.GXDE_INSTALLED_WITNESS_ROOT);
  const info = statSync(root);
  assert.equal(process.version, 'v24.12.0');
  assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077));
  const {prompts, markers} = JSON.parse(readFileSync(join(root, 'receiver.json'), 'utf8'));
  assert.ok(prompts.first && prompts.next && Object.keys(markers).length === 4);
  const journal = join(root, 'cancel-events.jsonl');
  const mark = (kind, data = {}) => appendFileSync(journal, JSON.stringify({kind, at: Date.now(), pid: process.pid, ...data}) + '\n', {mode: 0o600});
  const observed = new Set(['turn/start', 'turn/end', 'step/start', 'step/end', 'user/message', 'agent/inbox/spliced',
    'assistant/message', 'assistant/attempt', 'tool/call', 'tool/result']);
  ctx.on('session/event', (session, event) => {
    if (observed.has(event.type)) mark('event', sessionEventEvidence(session.id, event, prompts, markers));
  }, {global: true});
  ctx.on('agent/assistant-stream', ({agent, frame}) => {
    const data = pick(frame, ['type', 'attemptId', 'revision', 'turn', 'step', 'index', 'time', 'outcome']);
    if (frame.chunk !== undefined) data.chunk = chunkEvidence(frame.chunk, markers);
    mark('native-hook', {type: 'agent/assistant-stream', sessionId: agent.session.id, data});
  }, {global: true});
  ctx.on('llm/stream', (request, next) => {
    mark('native-hook', {type: 'llm/stream', ...pick(request, ['sessionId', 'requestId', 'purpose', 'provider', 'model']),
      prompt: lastPrompt(request.messages, prompts, true),
      messages: request.messages.map(message => modelMessageEvidence(message, prompts, markers))});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/result', (execution, result) => {
    mark('native-hook', {type: 'tools/result', sessionId: execution.agent?.session.id,
      ...pick(execution, ['callId', 'name']), signalAborted: execution.signal.aborted,
      result: {isError: result.isError, content: textEvidence(textOf(result.content), markers),
        ...(result.error === undefined ? {} : {error: errorEvidence(result.error, markers)})}});
  }, {global: true});
  ctx.on('connection/request', (request, response, next) => observeHttp(request, response, next, mark, prompts, markers), {global: true});
  mark('observer-ready', {markerHashes: Object.fromEntries(Object.entries(markers).map(([key, marker]) =>
    [key, textEvidence(marker, markers).sha256])), promptHashes: Object.fromEntries(Object.entries(prompts).map(([key, prompt]) =>
    [key, textEvidence(prompt, markers).sha256])), nativeContracts});
  ctx.effect(() => () => mark('observer-disposed'));
}
