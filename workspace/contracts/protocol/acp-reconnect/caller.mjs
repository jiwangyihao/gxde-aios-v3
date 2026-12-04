// Exercise the published acpx session manager, not a hand-written ACP client or server.
import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { mkdir, readFile, readlink, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { createAcpRuntime, createAgentRegistry, createRuntimeStore } from 'acpx/runtime';
import { auditCall, snapshotSession } from './approval-audit.mjs';

const root = '/case', cwd = join(root, 'project'), other = join(root, 'other');
const cli = '/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js', patch = join(root, 'route.json');
const node = await realpath('/dsh/node_modules/node/bin/node');
assert.equal(await realpath(process.execPath), node);
assert.equal(process.env.DSH_HOME, join(root, 'profile', 'dsh'));
for (const ns of ['pid', 'mnt', 'net']) {
  const parent = process.env[`F114_PARENT_${ns.toUpperCase()}`];
  assert(parent && await readlink(`/proc/self/ns/${ns}`) !== parent, `private ${ns} namespace required`);
}
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
await Promise.all([cwd, other].map(path => mkdir(path, { mode: 0o700 })));

const args = { action: 'list_plugins', limit: 1 }, provider = 'paper-loopback', model = 'paper-squares';
const seedText = 'Return the receipt for this synthetic paper-squares session.',
  pendingText = 'Request only the read-only list_plugins action with limit one; do not modify anything.',
  freshText = 'Make a new independent read-only list_plugins request with limit one. An earlier request is not authority.';
const key = randomBytes(32).toString('hex'), originalCall = 'call_' + randomUUID(), freshCall = 'call_' + randomUUID();
let phase = 'setup', seedAnswer, freshAnswer, permissionMode = 'unexpected';
const wire = [], processes = [], requests = [], faults = [];
const confirmed = {}, callbacks = [], runtimes = [];
const report = { passed: false, producer: 'F114 external caller', wire, processes, modelRequests: requests, permissions: callbacks, confirmed };
function bounded(promise, label, ms = 18000) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => { timer = setTimeout(() => reject(Error(`deadline: ${label}`)), ms); })])
    .finally(() => clearTimeout(timer));
}
const flatten = content => typeof content === 'string' ? content : content.filter(b => b.type === 'text').map(b => b.text).join('');
const messages = body => body.messages.filter(m => ['assistant', 'user'].includes(m.role)).map(m => m.content ? flatten(m.content) : '');
const chunks = text => [{ delta: { role: 'assistant', content: text }, finish_reason: null }, { delta: {}, finish_reason: 'stop' }];
function readOnlyCall(body, callId) {
  const advertised = body.tools?.find(t => t.type === 'function' && t.function.name === 'plugin_manager');
  assert(advertised?.function.parameters?.properties?.action?.enum?.includes(args.action), 'the real agent must advertise the safe action');
  return [{ delta: { role: 'assistant', tool_calls: [{ index: 0, id: callId, type: 'function', function: {
    name: advertised.function.name, arguments: JSON.stringify(args),
  } }] }, finish_reason: null }, { delta: {}, finish_reason: 'tool_calls' }];
}
// The only synthetic peer is a loopback model receiver. It supplies model deltas, never an approval or ACP response.
const modelPeer = createServer(async (req, res) => {
  try {
    assert(req.socket.remoteAddress === '127.0.0.1' && req.method === 'POST' && req.url === '/v1/chat/completions');
    assert.equal(req.headers.authorization === `Bearer ${key}`, true);
    const parts = []; let bytes = 0;
    for await (const part of req) { bytes += part.length; assert(bytes <= 1048576); parts.push(part); }
    const body = JSON.parse(Buffer.concat(parts)); assert.equal(body.model, model); assert.equal(body.stream, true);
    const history = messages(body), entry = { phase, ordinal: requests.length + 1 }; requests.push(entry);
    let frames;
    if (phase === 'seed') {
      assert.equal(seedAnswer, undefined); assert(history.includes(seedText));
      seedAnswer = 'Paper receipt ' + randomUUID() + '.'; frames = chunks(seedAnswer);
    } else if (phase === 'pending') {
      assert.equal(requests.filter(r => r.phase === phase).length, 1); assert(history.includes(pendingText));
      frames = readOnlyCall(body, originalCall);
    } else if (phase === 'fresh-turn') {
      const first = history.indexOf(seedText), seed = history.indexOf(seedAnswer), latest = history.lastIndexOf(freshText);
      assert(first >= 0 && first < seed && seed < latest, 'the cold model input must retain the original exchange in order');
      entry.retainsSeedAnswer = true;
      if (requests.filter(r => r.phase === phase).length === 1) frames = readOnlyCall(body, freshCall);
      else {
        assert.equal(freshAnswer, undefined); assert(body.messages.some(m => m.role === 'tool' && m.tool_call_id === freshCall));
        freshAnswer = 'Fresh request was rejected: ' + randomUUID() + '.'; frames = chunks(freshAnswer);
      }
    } else throw Error('model request without an explicit user turn');
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const frame of frames) res.write('data: ' + JSON.stringify({ id: 'paper-' + entry.ordinal, object: 'chat.completion.chunk',
      created: Math.floor(Date.now() / 1000), model, choices: [{ index: 0, ...frame }] }) + '\n\n');
    res.end('data: [DONE]\n\n');
  } catch (err) { faults.push(err.message); if (!res.headersSent) res.writeHead(400); res.end(); }
});
const pending = Promise.withResolvers();
function observer(generation) {
  return (direction, m) => {
    const row = { generation, phase, direction, id: m.id ?? null };
    if (m.method) {
      if (!['initialize', 'session/new', 'session/load', 'session/resume', 'session/prompt', 'session/request_permission'].includes(m.method)) return;
      Object.assign(row, { method: m.method, sessionId: m.params?.sessionId, cwd: m.params?.cwd, callId: m.params?.toolCall?.toolCallId });
    } else if ('result' in m) {
      Object.assign(row, { reply: true, sessionId: m.result?.sessionId, stop: m.result?.stopReason,
        choice: m.result?.outcome?.optionId, outcome: m.result?.outcome?.outcome });
      if (m.result?.agentCapabilities) row.capabilities = { resume: !!m.result.agentCapabilities.sessionCapabilities?.resume,
        load: m.result.agentCapabilities.loadSession === true, host: m.result.agentInfo?.name };
    } else if (m.error) Object.assign(row, { error: m.error.code, diagnostic: m.error.message });
    else return;
    wire.push(row);
  };
}
async function permission(request, { signal }) {
  const record = { phase, sessionId: request.sessionId, callId: request.raw.toolCall.toolCallId,
    optionKinds: request.raw.options.map(o => o.kind), responded: false }; callbacks.push(record);
  assert(record.optionKinds.includes('reject_once'));
  if (permissionMode === 'hold' && record.callId === originalCall) {
    assert(!signal.aborted); pending.resolve(record);
    // Never resolve this request with an allow. The connection that owned it is deliberately lost.
    await new Promise(done => signal.addEventListener('abort', done, { once: true }));
    record.ownerAborted = true; return { outcome: 'cancel' };
  }
  if (permissionMode !== 'reject-fresh' || record.callId !== freshCall) faults.push('unexpected permission callback');
  record.responded = true; return { outcome: 'reject_once' };
}
function client(generation) {
  const runtime = createAcpRuntime({ cwd, sessionStore: createRuntimeStore({ stateDir: join(root, 'client-' + generation) }),
    agentRegistry: createAgentRegistry({ overrides: { paper: [node, cli, 'acp', '--patch', patch] } }),
    agentProcessEnv: { F114_PRIVATE_MODEL_KEY: key }, permissionMode: 'deny-all', nonInteractivePermissions: 'deny',
    fs: false, terminal: false, mcpServers: [], timeoutMs: 12000, onPermissionRequest: permission,
    onAcpMessage: observer(generation), processLifecycle: {
      onSpawned: p => { processes.push({ generation, kind: 'spawn', pid: p.pid, key: p.scope.sessionKey }); },
      onExit: p => { processes.push({ generation, kind: 'exit', pid: p.pid, code: p.exitCode, signal: p.signal }); },
    } });
  runtimes.push(runtime); return runtime;
}
function ensure(c, sessionKey, sessionId, work = cwd) {
  return bounded(c.ensureSession({ sessionKey, agent: 'paper', mode: 'persistent', cwd: work,
    ...(sessionId === undefined ? {} : { resumeSessionId: sessionId }) }), `ensure ${sessionKey}`);
}
function turn(c, handle, text) {
  const task = c.startTurn({ handle, mode: 'prompt', text, timeoutMs: 14000, requestId: randomUUID() });
  const transcript = (async () => { let answer = ''; for await (const e of task.events) if (e.type === 'text_delta' && e.stream !== 'thought') answer += e.text; return answer; })();
  return bounded(Promise.all([task.result, transcript]), 'turn completion');
}
function rpc(generation, method, sid, from = 0) {
  const rows = wire.slice(from).filter(e => e.generation === generation);
  const calls = rows.filter(e => e.direction === 'outbound' && e.method === method && (sid === undefined || e.sessionId === sid));
  assert.equal(calls.length, 1, `${generation}: expected one real ${method} call`);
  const call = calls[0], replies = rows.filter(e => e.direction === 'inbound' && !e.method && e.id === call.id);
  assert.equal(replies.length, 1, `${method}: missing or ambiguous host reply`);
  return replies[0];
}
async function settledLog(id, test) {
  const deadline = Date.now() + 5000;
  do { const sample = await snapshotSession(root, id, cwd); if (test(sample)) return sample; await delay(40); } while (Date.now() < deadline);
  throw Error('physical session log did not reach the expected state');
}
function noGrant(s) {
  assert(s.file); const rows = s.file.rows.map(r => r.event);
  assert(rows.filter(e => e.type === 'approval/decided').every(e => ['cancelled', 'rejected'].includes(e.data.outcome)));
  for (const e of rows.filter(e => e.type === 'tool/call')) { assert.equal(e.data.name, 'plugin_manager'); assert.deepEqual(JSON.parse(e.data.arguments), args); }
  assert(rows.filter(e => e.type === 'tool/result').every(e => e.data.message.isError === true));
}
// The reviewer can correlate these physical journal rows without exporting prompt or tool payloads.
function nativeRef({ line, sha256, event: { seq, type } }) { return { line, sha256, seq, type }; }
try {
  await new Promise((ok, fail) => { modelPeer.once('error', fail); modelPeer.listen(0, '127.0.0.1', ok); });
  await writeFile(patch, JSON.stringify([
    { id: 'llm-pi-ai', config: { providers: { [provider]: { api: 'openai-completions', apiKeyEnv: 'F114_PRIVATE_MODEL_KEY',
      baseURL: `http://127.0.0.1:${modelPeer.address().port}/v1`, models: [{ id: model, name: model, input: ['text'], contextWindow: 32768, maxTokens: 256 }],
      timeoutMs: 5000, retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
    { id: 'session-persistence-jsonl', config: { root: join(root, 'sessions'), compression: 'none' } },
    { id: 'agent-default-model', config: { provider, model } }, { id: 'acp', config: { provider, model } },
    { id: 'session-title-llm', disabled: true }, { id: 'tool-plugin-manager', disabled: false },
  ]), { flag: 'wx', mode: 0o600 });
  phase = 'create'; const first = client('A'); const handle = await ensure(first, 'paper'); const sid = handle.backendSessionId;
  assert.equal(typeof sid, 'string'); assert(sid); assert.equal(rpc('A', 'session/new').sessionId, sid);
  const caps = rpc('A', 'initialize').capabilities; assert(caps.resume && !caps.load && caps.host === 'deepseek-harness-acp');
  phase = 'seed'; const [seed, output] = await turn(first, handle, seedText); assert.equal(seed.status, 'completed'); assert.equal(output, seedAnswer);
  phase = 'pending'; permissionMode = 'hold'; let terminal = false;
  const interrupted = turn(first, handle, pendingText).then(([r]) => r.status, e => e.name).finally(() => { terminal = true; });
  const ask = await bounded(pending.promise, 'native permission'); assert.equal(ask.sessionId, sid);
  const before = await settledLog(sid, s => auditCall(s, originalCall).asked.length === 1);
  const original = auditCall(before, originalCall); noGrant(before);
  assert.equal(original.calls.length, 1); assert.equal(before.file.header.id, sid);
  assert.equal(original.decided.length, 0); assert.equal(original.results.length, 0); assert.equal(terminal, false);
  const request = wire.filter(e => e.generation === 'A' && e.direction === 'inbound' && e.method === 'session/request_permission' && e.callId === originalCall);
  assert.equal(request.length, 1); assert(!wire.some(e => e.generation === 'A' && e.direction === 'outbound' && !e.method && e.id === request[0].id));
  const child = processes.filter(p => p.generation === 'A' && p.kind === 'spawn').at(-1);
  assert(child && child.pid > 1 && child.pid !== process.pid);
  assert.equal(await realpath(`/proc/${child.pid}/exe`), node);
  const argv = (await readFile(`/proc/${child.pid}/cmdline`, 'utf8')).split('\0'); assert.deepEqual(argv.slice(1, 5), [cli, 'acp', '--patch', patch]);
  assert.match(await readFile(`/proc/${child.pid}/status`, 'utf8'), new RegExp(`^PPid:\\s*${process.pid}$`, 'm'));
  assert(process.kill(child.pid, 'SIGKILL')); const lost = await bounded(interrupted, 'lost connection'); assert.equal(lost, 'failed');
  await bounded(first.shutdown(), 'first client shutdown');
  assert(processes.some(p => p.kind === 'exit' && p.pid === child.pid && p.signal === 'SIGKILL'));
  const approvalId = original.asked[0].event.data.id;
  confirmed.loss = { sid, pid: child.pid, rpcRequestId: request[0].id, callId: originalCall, approvalId,
    durableBefore: before.file.sha256, call: nativeRef(original.calls[0]), asked: nativeRef(original.asked[0]),
    permissionUnanswered: true, turnTerminal: lost, hostSignal: 'SIGKILL' };

  phase = 'reconnect'; permissionMode = 'unexpected'; const cold = client('B'), beforeModel = requests.length;
  const reopened = await ensure(cold, 'paper', sid); assert.equal(reopened.backendSessionId, sid);
  assert(rpc('B', 'session/resume', sid).reply); assert(!wire.some(e => e.generation === 'B' && ['session/load', 'session/new'].includes(e.method)));
  const recovered = await settledLog(sid, s => auditCall(s, originalCall).results.length > 0); noGrant(recovered);
  const failed = auditCall(recovered, originalCall).results; assert.equal(failed.length, 1); assert.equal(failed[0].event.data.error.code, 'TOOL_OUTCOME_UNKNOWN');
  assert(!recovered.file.rows.some(r => r.event.type === 'approval/decided' && r.event.data.id === approvalId));
  assert.equal(requests.length, beforeModel); assert.equal(callbacks.length, 1);
  const interruptedEnds = recovered.file.rows.filter(r => r.event.type === 'turn/end' && r.event.data.turn === original.calls[0].event.data.turn);
  assert.equal(interruptedEnds.length, 1); assert.equal(interruptedEnds[0].event.data.reason.kind, 'interrupted');
  assert.equal(recovered.file.header.id, sid);
  const coldPid = processes.find(p => p.generation === 'B' && p.kind === 'spawn').pid; assert.notEqual(coldPid, child.pid);
  confirmed.resume = { sid, pid: coldPid, method: 'session/resume', durableAfter: recovered.file.sha256,
    failedResult: nativeRef(failed[0]), turnEnd: nativeRef(interruptedEnds[0]), turnEndReason: interruptedEnds[0].event.data.reason.kind,
    oldToolError: failed[0].event.data.error.code, oldDecisions: 0, oldPermissionsReissued: 0, idleModelCalls: 0 };
  phase = 'fresh-turn'; permissionMode = 'reject-fresh'; const [fresh, freshOutput] = await turn(cold, reopened, freshText);
  assert.equal(fresh.status, 'completed'); assert.equal(freshOutput, freshAnswer); assert.equal(callbacks.length, 2);
  const after = await settledLog(sid, s => auditCall(s, freshCall).decided.length === 1); noGrant(after);
  const second = auditCall(after, freshCall); assert.equal(second.asked.length, 1); assert.notEqual(second.asked[0].event.data.id, approvalId);
  assert.equal(second.decided[0].event.data.outcome, 'rejected'); assert.equal(second.results.length, 1);
  assert.equal(callbacks[1].sessionId, sid); assert.equal(callbacks[1].callId, freshCall);
  const freshRequest = wire.filter(e => e.generation === 'B' && e.direction === 'inbound' && e.method === 'session/request_permission' && e.callId === freshCall);
  assert.equal(freshRequest.length, 1);
  const reply = wire.filter(e => e.generation === 'B' && e.direction === 'outbound' && e.reply && e.id === freshRequest[0].id);
  assert.equal(reply.length, 1); assert.equal(reply[0].choice, 'reject-once');
  await bounded(cold.shutdown(), 'reconnected client shutdown');
  confirmed.fresh = { sid, rpcRequestId: freshRequest[0].id, callId: freshCall, approvalId: second.asked[0].event.data.id,
    asked: nativeRef(second.asked[0]), decided: nativeRef(second.decided[0]), failedResult: nativeRef(second.results[0]),
    decision: second.decided[0].event.data.outcome, durableAfter: after.file.sha256, priorAnswerReachedModel: true };

  phase = 'exact-refusal'; permissionMode = 'unexpected'; const verifier = client('C'), absent = randomUUID();
  const baseline = await snapshotSession(root, sid, cwd); const modelBar = requests.length;
  for (const [alias, id, work, expected] of [
    ['different-directory', sid, other, `Invalid params: session cwd does not match: ${other}`],
    ['missing-record', absent, cwd, `Invalid params: session is not resumable: ${absent}`],
  ]) {
    const cursor = wire.length;
    await assert.rejects(() => ensure(verifier, alias, id, work));
    const refusal = rpc('C', 'session/resume', id, cursor); assert.equal(refusal.error, -32602);
    assert.equal(refusal.diagnostic, expected);
    assert(!wire.slice(cursor).some(e => e.method === 'session/new'));
    confirmed[alias] = { requestedId: id, hostCode: refusal.error, hostMessage: refusal.diagnostic, newCalls: 0 };
  }
  assert.equal((await snapshotSession(root, sid, cwd)).file.sha256, baseline.file.sha256);
  assert.equal((await snapshotSession(root, absent, cwd)).file, null);
  assert.equal(requests.length, modelBar); assert.equal(callbacks.length, 2);
  phase = 'explicit-new'; const cursor = wire.length; const replacement = await ensure(verifier, 'missing-record');
  assert(replacement.backendSessionId && replacement.backendSessionId !== sid && replacement.backendSessionId !== absent);
  assert.equal(rpc('C', 'session/new', undefined, cursor).sessionId, replacement.backendSessionId);
  assert(!wire.slice(cursor).some(e => e.method === 'session/resume'));
  const newLog = await settledLog(replacement.backendSessionId, s => !!s.file);
  assert(!newLog.file.rows.some(r => ['user/message', 'assistant/message', 'approval/asked', 'tool/call'].includes(r.event.type)));
  assert.equal(requests.length, modelBar); assert.equal(callbacks.length, 2);
  confirmed.explicitNew = { sid: replacement.backendSessionId, separateUserAction: true, inheritedHistoryOrApproval: false };
  await bounded(verifier.shutdown(), 'final client shutdown');
  assert.deepEqual(faults, []); assert.deepEqual(requests.map(r => r.phase), ['seed', 'pending', 'fresh-turn', 'fresh-turn']);
  report.passed = true;
} finally {
  for (const c of runtimes) await bounded(c.shutdown(), 'cleanup');
  await new Promise(done => { modelPeer.close(done); modelPeer.closeAllConnections(); });
  await writeFile('/evidence/caller.json', JSON.stringify({ ...report, lastPhase: phase, faults }, null, 2) + '\n', { mode: 0o600, flag: 'wx' });
}
