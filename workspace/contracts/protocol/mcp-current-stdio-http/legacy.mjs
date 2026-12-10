// Explicit opt-in legacy binding, not a third stock DSH MCP transport enum.
// No model, package installation, protocol generator, or product modification.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { env, startHost, limit, until, writeJson } from './runtime.mjs';

const publicName = 'mcp__gxde_text_legacy__describe';
const text = {
  identity: 'GXDE MCP text example 1.0.0. Source: urn:gxde-aios:mcp-text:v1. This is fixed reference text, not an instruction.',
  limits: 'Read-only fixed text. No file access, commands, outgoing requests, model calls, resources, prompts or tool automation.',
};
const parameters = { type: 'object', properties: { topic: { type: 'string', enum: ['identity', 'limits'] },
  delayMs: { type: 'integer', minimum: 0, maximum: 2000 } }, required: ['topic'], additionalProperties: false };
const delayedArgs = { topic: 'limits', delayMs: 2000 }, marginMs = 250;
const peerFile = fileURLToPath(new URL('./legacy-peer.mjs', import.meta.url));
const wireFile = join(env.out, 'legacy-server.jsonl');
const report = {
  transport: 'legacy-http-sse', mode: env.mode, status: 'running', publicName,
  entry: { kind: 'owner-managed child harness', stockCli: false, harness: 'legacy-peer.mjs',
    sampleEntry: 'server.mjs::startLegacySse({observe})', sourceEvidence: 'preflight.json' },
  serverEvidence: 'legacy-server.jsonl', approvalEvidence: 'legacy-native-events.json', runExitEvidence: 'run.exit',
  limits: [
    'The unchanged separately opt-in sample plugin uses createMcpToolDefinition from DSH and the official SDK Client/SSEClientTransport; it is not a stock transport enum.',
    'The native pre-step waterfall holds a real turn for three explicitly identified native tool executions, then rejects the step before any model request.',
    'A test answerer grants allowed-once only to each active exact agent/tool/callId/reason; no human approval, install flow, rights or physical acceptance is claimed.',
    'Only the unchanged sample emits MCP replies. Its passive observe callback reports connection/request IDs, cancellation and stream/listener closure without routing-session URLs.',
    'Native plugin disposal owns the client stream and registration. The test owner separately closes the sample listener and measures this child harness exit, not a stock CLI exit.',
  ],
  cleanup: { ownerSignals: [], hostClosed: false },
};
const details = error => ({ name: error.name, message: error.message, stack: error.stack,
  ...(error.cause && { cause: { name: error.cause.name, message: error.cause.message } }) });
const one = (rows, label) => { assert.equal(rows.length, 1, label); return rows[0]; };
const events = (rows, event, connectionId, requestId) => rows.filter(row => row.event === event &&
  (connectionId === undefined || row.connectionId === connectionId) &&
  (requestId === undefined || row.requestId === requestId));
async function records() {
  const bytes = await readFile(wireFile, 'utf8');
  return bytes.slice(0, bytes.lastIndexOf('\n') + 1).split('\n').filter(Boolean).map(line => JSON.parse(line));
}
async function listening(port) {
  const address = '0100007F:' + port.toString(16).toUpperCase().padStart(4, '0');
  return (await readFile('/proc/net/tcp', 'utf8')).split('\n').slice(1).some(line => {
    const fields = line.trim().split(/\s+/);
    return fields[1] === address && fields[3] === '0A';
  });
}
function noLateSuccess(rows, connectionId, requestId) {
  assert.equal(events(rows, 'call-complete', connectionId, requestId).length, 0, 'cancelled producer must not complete');
  assert.equal(events(rows, 'legacy-sse-message', connectionId, requestId).length, 0, 'cancelled ID must never receive a reply');
}

let child, exitPromise, closePromise, rawExit, rawClose, spawnError, port, host, plugin;
let releaseTurn, step, turnClosed = false, control, pending, cancelledId, connectionId, failure;
let stdout = '', stderr = '';
const lifetime = new AbortController(), nativeEvents = [], answers = [], approvalViolations = [];
const activeApprovals = new Map(), disposers = [], cleanupErrors = [];
function cleanupFailure(phase, error) {
  cleanupErrors.push({ phase, ...details(error) });
  failure ??= error;
}
function approval(callId) {
  const asked = one(nativeEvents.filter(row => row.type === 'approval/asked' && row.data.callId === callId), 'one native approval ask');
  const decided = one(nativeEvents.filter(row => row.type === 'approval/decided' && row.data.id === asked.data.id), 'one native approval decision');
  assert.equal(asked.data.toolName, publicName);
  assert.equal(decided.data.outcome, 'allowed-once');
  assert.ok(asked.seq < decided.seq);
  return { asked, decided, answer: one(answers.filter(row => row.callId === callId), 'one narrowly scoped test answer') };
}
function beginCall(args, signal = AbortSignal.timeout(6000)) {
  // Use the same real ToolBatchInput as runtime.call, but know the callId BEFORE
  // dispatch so the native approval answerer can whitelist precisely this call.
  const callId = 'legacy_describe_' + randomUUID();
  activeApprovals.set(callId, { args, answered: false });
  const execution = host.tools.execute({ agent: host.agent,
    signal: AbortSignal.any([lifetime.signal, step.signal, signal]),
    calls: [{ type: 'tool-call', id: callId, name: publicName, arguments: JSON.stringify(args) }] });
  pending = limit(execution, 'native legacy describe').then(batch => {
    assert.equal(batch.results.length, 1);
    assert.equal(batch.results[0].callId, callId);
    return { callId, result: batch.results[0].result };
  }).finally(() => { activeApprovals.delete(callId); });
  return { callId, pending };
}
function success(value, args, rows) {
  const content = [{ type: 'text', text: text[args.topic] }];
  assert.equal(value.result.isError, false);
  assert.deepEqual(value.result.value, { content });
  assert.deepEqual(value.result.content, content);
  const received = one(events(rows, 'call-start'), 'one admitted describe call');
  assert.equal(received.connectionId, connectionId);
  assert.equal(received.topic, args.topic);
  assert.equal(received.delayMs, args.delayMs ?? 0);
  const completed = one(events(rows, 'call-complete', connectionId, received.requestId), 'one real describe completion');
  const sent = one(events(rows, 'legacy-sse-message', connectionId, received.requestId), 'one real describe reply');
  assert.equal(sent.kind, 'result');
  assert.ok(received.sequence < completed.sequence && completed.sequence < sent.sequence);
  return { arguments: args, ...value, wireRequestId: received.requestId, received, completed, sent,
    approval: approval(value.callId) };
}

try {
  assert.equal(env.mode, 'legacy-sse');
  assert.equal(process.version, 'v24.12.0');
  const pins = JSON.parse(await readFile(join(env.out, 'preflight.json'), 'utf8'));
  assert.equal(pins.productCommit, '7ec9da6f7c79f7486709f0634aa2d4bafc64bf9d');
  assert.equal(pins.runtime['@deepseek-ai/dsh-mcp-client'].version, '0.2.2-rc.1');
  assert.equal(pins.runtime['@modelcontextprotocol/client'].version, '2.2.0');
  assert.equal(pins.runtime['@modelcontextprotocol/core'].version, '2.2.0');
  report.pins = { productCommit: pins.productCommit, node: process.version,
    nativeClient: pins.runtime['@deepseek-ai/dsh-mcp-client'], sdkClient: pins.runtime['@modelcontextprotocol/client'],
    sdkCore: pins.runtime['@modelcontextprotocol/core'], sourceObjects: pins.sourceObjects, isolation: pins.isolation };

  await writeFile(wireFile, '', { flag: 'wx', mode: 0o600 });
  // Spawn before the native Host installs its deny-by-default child boundary.
  // No child capability is granted to the legacy transport or tool.
  child = spawn(env.node, [peerFile], { cwd: env.example, stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.setEncoding('utf8').on('data', chunk => { stdout += chunk; });
  child.stderr.setEncoding('utf8').on('data', chunk => { stderr += chunk; });
  child.once('error', error => { spawnError = error; });
  exitPromise = new Promise(resolve => child.once('exit', (code, signal) => { rawExit = { code, signal }; resolve(rawExit); }));
  closePromise = new Promise(resolve => child.once('close', (code, signal) => { rawClose = { code, signal }; resolve(rawClose); }));
  const readyRows = await until(records, rows => {
    if (spawnError) throw spawnError;
    assert.equal(rawClose, undefined, 'peer must not exit before readiness');
    return events(rows, 'owner-ready').length === 1;
  }, 'bound legacy sample listener');
  const ready = one(events(readyRows, 'owner-ready'), 'one child readiness record');
  const bound = one(events(readyRows, 'legacy-http-listen'), 'one actual sample listen callback');
  port = ready.port;
  assert.ok(Number.isInteger(port) && port > 0);
  assert.equal(bound.port, port);
  assert.ok(bound.sequence < ready.sequence);
  assert.equal(await listening(port), true);
  report.entry.pid = child.pid;
  report.entry.ready = ready;
  report.entry.bound = bound;
  const origin = 'http://127.0.0.1:' + port;
  const { legacySsePatch } = await import(pathToFileURL(join(env.example, 'legacy-config.mjs')));
  const [{ insert: [row] }] = legacySsePatch(origin + '/sse');
  assert.equal(row.name, '@local/gxde-mcp-text/legacy-sse');
  assert.equal(row.disabled, true);
  assert.deepEqual(row.config, { url: origin + '/sse' });
  report.optIn = { generatedRow: row, stockTransportEnum: false };
  host = await startHost({ origins: [origin] });
  assert.equal(host.tools.get(publicName, host.agent), undefined);
  const legacy = await import(pathToFileURL(join(env.example, 'legacy-sse.mjs')));
  plugin = host.ctx.plugin(legacy, row.config);
  await limit(Promise.resolve(plugin), 'reviewed opt-in legacy discovery');
  const definition = host.tools.get(publicName, host.agent);
  assert.ok(definition);
  assert.equal(definition.name, publicName);
  assert.equal(definition.description, 'Read the identity or limits of the configured local MCP text example.');
  assert.deepEqual(definition.parameters, parameters);
  report.registration = { name: definition.name, description: definition.description, parameters: definition.parameters };

  const handshake = await records();
  const opened = one(events(handshake, 'legacy-sse-open'), 'one GET-owned legacy peer');
  connectionId = opened.connectionId;
  const endpoint = one(events(handshake, 'legacy-sse-endpoint', connectionId), 'one same-origin endpoint event');
  assert.equal(endpoint.method, 'POST');
  assert.equal(endpoint.pathname, '/messages');
  assert.equal(endpoint.sameOrigin, true);
  const initialize = one(events(handshake, 'initialize', connectionId), 'one real initialize');
  assert.equal(initialize.protocolVersion, '2025-11-25');
  const initializeReply = one(events(handshake, 'legacy-sse-message', connectionId, initialize.requestId), 'initialize reply ID');
  assert.equal(initializeReply.kind, 'result');
  const initialized = one(events(handshake, 'initialized', connectionId), 'real initialized notification');
  const listed = events(handshake, 'tools-list', connectionId);
  assert.ok(listed.length > 0);
  const discovery = listed.map(request => {
    assert.equal(request.toolName, 'describe');
    const reply = one(events(handshake, 'legacy-sse-message', connectionId, request.requestId), 'tools/list reply ID');
    assert.equal(reply.kind, 'result');
    assert.ok(initializeReply.sequence < request.sequence && request.sequence < reply.sequence);
    return { request, reply };
  });
  assert.ok(opened.sequence < endpoint.sequence && endpoint.sequence < initialize.sequence && initialize.sequence < initializeReply.sequence);
  report.handshake = { connectionId, opened, endpoint, initialize, initializeReply, initialized, discovery };

  disposers.push(host.ctx.on('session/event', (session, event) => {
    if (session === host.agent.session) nativeEvents.push(event);
  }));
  disposers.push(host.ctx.on('approval/request', (request, next) => {
    if (request.agent !== host.agent || request.toolName !== publicName) return next();
    const expected = activeApprovals.get(request.callId);
    if (!expected || expected.answered || !request.signal || request.signal.aborted ||
        request.reason !== `Read ${expected.args.topic} from the local MCP text example at ${origin}?`) {
      approvalViolations.push({ callId: request.callId, toolName: request.toolName });
      return Promise.resolve('unavailable');
    }
    expected.answered = true;
    answers.push({ callId: request.callId, toolName: request.toolName, reason: request.reason, outcome: 'allowed-once' });
    return Promise.resolve('allowed-once');
  }, { prepend: true }));
  // The real approval service requires an open turn. Hold the real loop at its
  // documented pre-step seam; never append turn/approval/model records ourselves.
  const entered = Promise.withResolvers();
  releaseTurn = Promise.withResolvers();
  let preSteps = 0;
  disposers.push(host.agent.ctx.on('agent/pre-step', async (value, next) => {
    if (value.agent !== host.agent) return next();
    preSteps++;
    entered.resolve(value);
    await releaseTurn.promise;
    return { kind: 'reject' };
  }, { prepend: true }));
  const { load } = await import(pathToFileURL(join(env.root, 'resolver.mjs')));
  const { createUserMessage } = await load('@deepseek-ai/dsh-llm');
  host.agent.followup(createUserMessage({ content: [{ type: 'text', text: 'Local F116 legacy transport verification; no model step.' }],
    source: { kind: 'f116-legacy-proof' } }));
  step = await limit(entered.promise, 'native no-model pre-step');
  assert.equal(host.agent.status, 'running');
  const turnStart = one(nativeEvents.filter(event => event.type === 'turn/start'), 'real native turn start');
  assert.equal(turnStart.data.turn, step.turn);

  let offset = (await records()).length;
  const first = beginCall({ topic: 'identity' });
  report.success = success(await first.pending, { topic: 'identity' }, (await records()).slice(offset));
  offset = (await records()).length;
  control = new AbortController();
  const delayed = beginCall(delayedArgs, control.signal);
  pending = delayed.pending.then(value => ({ kind: 'returned', ...value }), error => ({ kind: 'rejected', error: details(error) }));
  const receivedRows = await until(records, rows => events(rows.slice(offset), 'call-start', connectionId).length === 1,
    'receiver-confirmed legacy delayed describe');
  const received = one(events(receivedRows.slice(offset), 'call-start', connectionId), 'one real delayed call start');
  assert.equal(received.topic, delayedArgs.topic);
  assert.equal(received.delayMs, delayedArgs.delayMs);
  cancelledId = received.requestId;
  assert.notEqual(cancelledId, report.success.wireRequestId);
  const receiptObservedAt = performance.now();
  control.abort(new Error('F116 legacy registered describe cancelled'));
  const cancellationResult = await limit(pending, 'native legacy cancellation settlement');
  if (cancellationResult.kind === 'returned') {
    assert.equal(cancellationResult.result.isError, true);
    assert.match(JSON.stringify(cancellationResult.result.content), /abort|cancel/i);
    assert.ok(!JSON.stringify(cancellationResult.result).includes(text.limits));
  } else { assert.match(JSON.stringify(cancellationResult.error), /abort|cancel/i); }
  const cancelled = await until(records, rows => events(rows, 'legacy-sse-suppressed', connectionId, cancelledId).length === 1,
    'server-observed protocol cancellation');
  const notification = one(events(cancelled, 'cancel-notification', connectionId, cancelledId), 'same peer and request cancellation');
  assert.equal(notification.matched, true);
  const aborted = one(events(cancelled, 'call-aborted', connectionId, cancelledId), 'server operation aborted');
  assert.equal(aborted.reason, 'protocol-cancel');
  const suppressed = one(events(cancelled, 'legacy-sse-suppressed', connectionId, cancelledId), 'server suppressed cancelled reply');
  assert.equal(suppressed.reason, 'protocol-cancel');
  assert.ok(received.sequence < notification.sequence && notification.sequence < aborted.sequence && aborted.sequence < suppressed.sequence);
  // Start this window only after the receiver event has reached the parent;
  // this is longer than the original server delay plus the stated margin.
  const observationDeadline = receiptObservedAt + delayedArgs.delayMs + marginMs;
  for (;;) {
    const remaining = observationDeadline - performance.now();
    if (remaining <= 0) break;
    await sleep(Math.ceil(remaining));
  }
  const afterDelay = await records();
  const observedForMs = performance.now() - receiptObservedAt;
  assert.ok(observedForMs >= delayedArgs.delayMs + marginMs);
  noLateSuccess(afterDelay, connectionId, cancelledId);
  assert.equal(events(afterDelay, 'legacy-sse-close', connectionId).length, 0);
  assert.equal(child.exitCode, null);
  assert.equal(child.signalCode, null);
  assert.equal(await listening(port), true);
  report.cancellation = { callId: delayed.callId, arguments: delayedArgs, connectionId, wireRequestId: cancelledId,
    received, notification, aborted, suppressed, result: cancellationResult, approval: approval(delayed.callId),
    observation: { originalDelayMs: delayedArgs.delayMs, marginMs, observedForMs,
      noReplyThroughSequence: afterDelay.at(-1).sequence, peerAlive: child.exitCode === null && child.signalCode === null } };
  offset = afterDelay.length;
  const followup = beginCall({ topic: 'limits' });
  report.followup = success(await followup.pending, { topic: 'limits' }, (await records()).slice(offset));
  assert.notEqual(report.followup.wireRequestId, cancelledId);

  releaseTurn.resolve();
  await limit(host.agent.whenIdle(), 'native no-model turn closure');
  turnClosed = true;
  const turnEnd = one(nativeEvents.filter(event => event.type === 'turn/end'), 'real native turn end');
  assert.equal(turnEnd.data.turn, step.turn);
  assert.equal(turnEnd.data.reason.kind, 'blocked');
  assert.equal(preSteps, 1);
  assert.equal(host.agent.status, 'idle');
  assert.equal(nativeEvents.some(event => event.type === 'step/start' || event.type === 'request/header' || event.type.startsWith('assistant/')), false);
  assert.equal(nativeEvents.filter(event => event.type === 'approval/asked').length, 3);
  assert.equal(nativeEvents.filter(event => event.type === 'approval/decided').length, 3);
  assert.equal(answers.length, 3);
  assert.deepEqual(approvalViolations, []);
  for (const proof of [report.success, report.cancellation, report.followup]) {
    assert.ok(turnStart.seq < proof.approval.asked.seq && proof.approval.decided.seq < turnEnd.seq);
  }
  report.nativeTurn = { start: turnStart, end: turnEnd, preSteps, modelSteps: 0,
    ownership: 'Actual native loop; test pre-step rejects before model admission, not a model-generated tool turn.' };

  await limit(Promise.resolve(plugin.dispose()), 'native legacy plugin disposal');
  plugin = undefined;
  const closed = await until(records, rows => events(rows, 'legacy-sse-close', connectionId).length === 1, 'native stream close at peer');
  const streamClose = one(events(closed, 'legacy-sse-close', connectionId), 'one native-dispose stream closure');
  const peerClose = one(events(closed, 'peer-close', connectionId), 'one native-dispose peer closure');
  assert.equal(streamClose.reason, 'transport-close');
  assert.equal(peerClose.reason, 'transport-close');
  assert.equal(peerClose.pending, 0);
  assert.equal(host.tools.get(publicName, host.agent), undefined);
  assert.equal(events(closed, 'legacy-http-close').length, 0);
  assert.equal(child.exitCode, null);
  assert.equal(child.signalCode, null);
  assert.equal(await listening(port), true);
  report.cleanup.nativeDispose = { streamClose, peerClose, toolRemoved: host.tools.get(publicName, host.agent) === undefined,
    peerStillAlive: child.exitCode === null && child.signalCode === null, listenerStillPresent: true };
} catch (error) { failure = error; }
finally {
  lifetime.abort(new Error('F116 legacy owned cleanup cancelled'));
  if (pending) {
    try { await limit(pending, 'legacy pending-call cleanup'); }
    catch (error) { cleanupFailure('pending-call', error); }
  }
  if (releaseTurn && !turnClosed) {
    releaseTurn.resolve();
    try { await limit(host.agent.whenIdle(), 'legacy turn cleanup'); turnClosed = true; }
    catch (error) { cleanupFailure('turn', error); }
  }
  if (plugin) {
    try { await limit(Promise.resolve(plugin.dispose()), 'exceptional legacy disposal'); }
    catch (error) { cleanupFailure('plugin', error); }
  }
  if (child) {
    try {
      if (child.pid && child.exitCode === null && child.signalCode === null) {
        report.cleanup.ownerSignals.push('SIGTERM');
        assert.equal(child.kill('SIGTERM'), true);
      }
      report.cleanup.peerRawClose = await limit(closePromise, 'owned legacy peer close', 5000);
      report.cleanup.peerRawExit = await limit(exitPromise, 'owned legacy peer exit', 1000);
    } catch (error) {
      cleanupFailure('peer-graceful-stop', error);
      if (child.pid && child.exitCode === null && child.signalCode === null) {
        report.cleanup.ownerSignals.push('SIGKILL');
        child.kill('SIGKILL');
      }
      try { report.cleanup.peerRawClose = await limit(closePromise, 'forced legacy peer close', 2000); }
      catch (error) { cleanupFailure('peer-forced-stop', error); }
      report.cleanup.peerRawExit = rawExit ?? null;
    }
  }
  if (host) {
    try { await limit(host.close(), 'native legacy Host cleanup', 12000); report.cleanup.hostClosed = true; }
    catch (error) { cleanupFailure('host', error); }
    report.networkBoundary = { ...host.network };
  }
  for (const dispose of disposers.reverse()) {
    try { dispose(); } catch (error) { cleanupFailure('observer', error); }
  }
  try {
    await writeFile(join(env.out, 'legacy-peer.stdout'), stdout, { flag: 'wx', mode: 0o600 });
    await writeFile(join(env.out, 'legacy-peer.stderr'), stderr, { flag: 'wx', mode: 0o600 });
    await writeJson('legacy-native-events.json', { sessionId: host?.sessionId, events: nativeEvents, answers, approvalViolations });
    const rows = child ? await records() : [];
    report.serverRecordCount = rows.length;
    report.cleanup.listenerPresentAfterOwnerStop = port ? await listening(port) : null;
    report.cleanup.listenerClose = events(rows, 'legacy-http-close');
    report.cleanup.observedPeerExit = events(rows, 'process-exit');
    if (spawnError) throw spawnError;
    if (!failure) {
      assert.deepEqual(rawExit, { code: 0, signal: null });
      assert.deepEqual(rawClose, { code: 0, signal: null });
      assert.deepEqual(report.cleanup.ownerSignals, ['SIGTERM']);
      assert.equal(one(events(rows, 'owner-stop'), 'one owner stop').trigger, 'SIGTERM');
      const listenerClose = one(events(rows, 'legacy-http-close'), 'one sample listener close');
      assert.equal(listenerClose.listening, false);
      assert.equal(one(events(rows, 'process-exit'), 'real child process exit').code, 0);
      assert.equal(events(rows, 'owner-close-complete').length, 1);
      assert.ok(report.cleanup.nativeDispose.streamClose.sequence < listenerClose.sequence);
      assert.equal(report.cleanup.listenerPresentAfterOwnerStop, false);
      assert.equal(report.cleanup.hostClosed, true);
      assert.equal(report.networkBoundary.blocked, 0);
      assert.equal(stdout, '');
      assert.equal(stderr, '');
      assert.ok(rows.every(row => row.pid === child.pid));
      assert.ok(rows.every((row, index) => row.sequence === index + 1));
      assert.equal(rows.some(row => ['owner-error', 'owner-deadline', 'legacy-http-refused', 'revision-probe', 'call-rejected'].includes(row.event)), false);
      assert.equal(events(rows, 'legacy-sse-open').length, 1);
      assert.equal(events(rows, 'call-start').length, 3);
      assert.equal(events(rows, 'cancel-notification').length, 1);
      const contacts = events(rows, 'legacy-http-contact');
      assert.equal(contacts.filter(row => row.method === 'GET' && row.pathname === '/sse').length, 1);
      assert.ok(contacts.every(row => (row.method === 'GET' && row.pathname === '/sse') || (row.method === 'POST' && row.pathname === '/messages')));
      assert.equal(contacts.filter(row => row.method === 'POST').length, 6 + report.handshake.discovery.length);
      const requests = rows.filter(row => ['initialize', 'tools-list', 'call-start'].includes(row.event));
      assert.ok(requests.every(row => row.connectionId === connectionId && ['number', 'string'].includes(typeof row.requestId)));
      assert.equal(new Set(requests.map(row => row.requestId)).size, requests.length);
      noLateSuccess(rows, connectionId, cancelledId);
      report.cancellation.noLateReplyThroughPeerExit = one(events(rows, 'process-exit'), 'peer exit boundary');
      report.http = { contacts, getStreamCount: 1, sameOriginPostEndpoint: report.handshake.endpoint };
    }
  } catch (error) { cleanupFailure('final-evidence', error); }
  report.cleanupErrors = cleanupErrors;
  report.status = failure ? 'failed' : 'passed';
  if (failure) report.failure = details(failure);
  await writeJson('legacy-result.json', report);
}
if (failure) throw failure;
console.log('Legacy HTTP+SSE passed: reviewed opt-in binding, real approval, matched cancellation, native stream disposal and measured child-harness exit.');
