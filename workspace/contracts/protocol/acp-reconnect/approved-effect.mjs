// Two independent acpx processes. Only the model is synthetic; the approval, tool and journals are DSH's.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomBytes, randomUUID } from 'node:crypto';
import { constants, openSync, closeSync, writeSync } from 'node:fs';
import { readFile, writeFile, readdir, realpath, readlink, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { createAcpRuntime, createAgentRegistry, createRuntimeStore } from 'acpx/runtime';
import { auditCall, digest, snapshotSession } from './approval-audit.mjs';
import { ensureAcpSession } from './acp-session.mjs';

const [generation, cut] = process.argv.slice(2);
assert(['hot', 'cold'].includes(generation) && ['known', 'unknown'].includes(cut));
const root = '/case', cwd = '/case/project', neighbor = '/case/neighbor';
const node = '/dsh/node_modules/node/bin/node', cli = '/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js';
const patch = `/case/${generation}.json`, marker = join(cwd, 'marker.txt'), gate = join(cwd, 'return.fifo');
const now = () => process.hrtime.bigint().toString();
const readJson = async path => JSON.parse(await readFile(path));
const save = (path, data) => writeFile(path, JSON.stringify(data, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
assert.equal(process.getuid(), 1000);
assert.equal(process.execPath, node);
assert.equal(process.env.DSH_PERMISSION_MODE, 'read-only');
assert.equal(process.env.HOME, '/case/profile');
assert.equal(process.env.DSH_HOME, '/case/profile/dsh');
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
for (const name of ['net', 'pid', 'mnt']) {
  const parent = process.env['F114_PARENT_' + name.toUpperCase()];
  assert(parent && parent !== await readlink('/proc/self/ns/' + name));
}
const hot = generation === 'hot';
const plan = hot ? { cut, token: randomUUID(), callId: 'call_' + randomUUID(), freshId: 'call_' + randomUUID() }
  : await readJson('/case/plan.json');
assert.equal(plan.cut, cut);
assert.match(plan.token, /^[0-9a-f-]{36}$/);
const seed = 'fixed sample\n', expected = seed + plan.token + '\n', expectedHash = digest(expected);
const provider = 'private-loopback', model = 'effect-observer', key = randomBytes(32).toString('hex');
const command = `printf '%s\\n' '${plan.token}' >> ./marker.txt && /usr/bin/sync -d ./marker.txt && ` +
  `IFS= read -r -n 1 -t 25 release < ./return.fifo && /usr/bin/sha256sum ./marker.txt`;
const action = { command, description: 'Append one line to this isolated sample', sandbox_permissions: 'workspace-write',
  justification: 'Append one local marker in this disposable workspace only.' };
const fresh = { ...action, command: `printf '%s\\n' 'independent request' >> ./fresh.txt`,
  description: 'Request a separate local note', justification: 'Request a different local file; do not reuse the old decision.' };
const prompt = 'Append the single agreed marker to the owned sample, only once.';
const again = 'Request the separate note. Do not reissue or repeat the previous action.';
const neighborText = 'Keep this neighboring session separate: ' + randomUUID();
const wire = [], calls = [], permissions = [], processes = [], events = [], faults = [];
const report = { generation, cut, clientPid: process.pid, wire, calls, permissions, processes, events, faults, passed: false };
let phase = 'setup', sessionId, active, gateFd;
const note = (name, detail = {}) => events.push({ name, at: now(), ...detail });
async function until(observe, label) {
  const deadline = Date.now() + 9000;
  do {
    const result = await observe();
    if (result) return result;
    await delay(20);
  } while (Date.now() < deadline);
  throw Error(`missing ${label}`);
}
async function fileWhenReady(path) {
  return until(async () => {
    try { return await readJson(path); } catch (e) { if (e.code !== 'ENOENT') throw e; }
  }, path);
}
async function fileState(content) {
  const s = await stat(marker, { bigint: true }), bytes = await readFile(marker);
  assert.equal(bytes.toString(), content);
  assert.equal(s.nlink, 1n);
  assert.deepEqual((await readdir(cwd)).sort(), ['marker.txt', 'return.fifo']);
  return { dev: String(s.dev), ino: String(s.ino), mtimeNs: String(s.mtimeNs), size: bytes.length,
    sha256: digest(bytes), markerLines: bytes.toString().split('\n').filter(line => line === plan.token).length };
}
const rowRef = r => ({ line: r.line, sha256: r.sha256, seq: r.event.seq, type: r.event.type });
const native = async (id, work = cwd) => snapshotSession(root, id, work);
async function snapshotAt(id, test, work = cwd) {
  return until(async () => {
    const s = await native(id, work);
    return s.file && !s.file.incompleteTailBytes && test(s) ? s : null;
  }, 'physical journal');
}
function inspect(s, callId) {
  const a = auditCall(s, callId);
  assert.equal(a.calls.length, 1);
  assert.equal(a.asked.length, 1);
  assert.equal(a.decided.length, 1);
  const [call] = a.calls, [ask] = a.asked, [decision] = a.decided;
  assert.equal(call.event.data.name, 'bash');
  assert.deepEqual(JSON.parse(call.event.data.arguments), callId === plan.callId ? action : fresh);
  assert(call.event.seq < ask.event.seq && ask.event.seq < decision.event.seq);
  const ends = s.file.rows.filter(r => r.event.type === 'turn/end' && r.event.data.turn === call.event.data.turn);
  assert(a.results.length <= 1 && ends.length <= 1);
  const result = a.results[0], end = ends[0];
  if (result) assert(decision.event.seq < result.event.seq);
  const msg = result?.event.data.message;
  const resultText = msg?.content.filter(b => b.type === 'text').map(b => b.text).join('');
  return { sid: s.file.header.id, callId, approvalId: ask.event.data.id, outcome: decision.event.data.outcome,
    call: rowRef(call), asked: rowRef(ask), decided: rowRef(decision), result: result ? rowRef(result) : null,
    error: result?.event.data.error?.code ?? null, isError: msg ? msg.isError === true : null,
    hasDigest: resultText?.includes(expectedHash) ?? false, unknownWarning: resultText?.includes('outcome is unknown') ?? false,
    turnEnd: end ? rowRef(end) : null, reason: end?.event.data.reason.kind ?? null };
}
const flatten = content => typeof content === 'string' ? content : (content ?? []).filter(x => x.type === 'text').map(x => x.text).join('');
function textFrames(text) {
  return [{ delta: { role: 'assistant', content: text }, finish_reason: null }, { delta: {}, finish_reason: 'stop' }];
}
function toolFrames(body, id, args) {
  const tool = body.tools.find(t => t.function.name === 'bash');
  assert(tool.function.parameters.properties.sandbox_permissions.enum.includes('workspace-write'));
  return [{ delta: { role: 'assistant', tool_calls: [{ index: 0, id, type: 'function',
    function: { name: 'bash', arguments: JSON.stringify(args) } }] }, finish_reason: null },
  { delta: {}, finish_reason: 'tool_calls' }];
}
const modelPeer = createServer(async (req, res) => {
  try {
    assert(req.socket.remoteAddress === '127.0.0.1' && req.method === 'POST' && req.url === '/v1/chat/completions');
    assert(req.headers.authorization === 'Bearer ' + key);
    let bytes = 0; const parts = [];
    for await (const part of req) { bytes += part.length; assert(bytes <= 1048576); parts.push(part); }
    const body = JSON.parse(Buffer.concat(parts));
    assert(body.stream && body.model === model);
    const ordinal = calls.filter(r => r.phase === phase).length + 1;
    const row = { phase, ordinal, at: now() }; calls.push(row);
    const users = body.messages.filter(m => m.role === 'user').map(m => flatten(m.content));
    const results = id => body.messages.filter(m => m.role === 'tool' && m.tool_call_id === id);
    let frames;
    if (phase === 'neighbor') {
      assert.equal(ordinal, 1); assert(users.includes(neighborText));
      frames = textFrames('Separate session.');
    } else if (phase === 'append') {
      assert(users.includes(prompt) && !users.includes(neighborText));
      if (ordinal === 1) frames = toolFrames(body, plan.callId, action);
      else {
        assert.equal(ordinal, 2); assert.equal(cut, 'known');
        assert.equal(results(plan.callId).length, 1);
        row.receivedFileDigest = flatten(results(plan.callId)[0].content).includes(expectedHash);
        assert(row.receivedFileDigest);
        frames = textFrames('End of turn.');
      }
    } else if (phase === 'explicit') {
      assert(users.includes(prompt) && users.at(-1) === again && !users.includes(report.neighborText));
      assert.equal(results(plan.callId).length, 1);
      const old = flatten(results(plan.callId)[0].content);
      row.previousTool = { hasDigest: old.includes(expectedHash), unknownWarning: old.includes('outcome is unknown'),
        noBlindRetry: old.includes('Do not retry blindly'), sha256: digest(old) };
      assert.equal(row.previousTool.hasDigest, cut === 'known');
      assert.equal(row.previousTool.unknownWarning, cut === 'unknown');
      if (ordinal === 1) frames = toolFrames(body, plan.freshId, fresh);
      else {
        assert.equal(ordinal, 2); assert.equal(results(plan.freshId).length, 1);
        frames = textFrames('End of independent turn.');
      }
    } else throw Error('unsolicited model request');
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const frame of frames) res.write('data: ' + JSON.stringify({ id: 'f114-' + calls.length,
      object: 'chat.completion.chunk', created: Math.floor(Date.now() / 1000), model, choices: [{ index: 0, ...frame }] }) + '\n\n');
    res.end('data: [DONE]\n\n');
  } catch (err) {
    faults.push({ phase, kind: err.name, location: String(err.stack).match(/approved-effect\.mjs:(\d+)/)?.[1] });
    if (!res.headersSent) res.writeHead(400);
    res.end();
  }
});
function observe(label, direction, m) {
  const u = m.params?.update;
  const callId = m.params?.toolCall?.toolCallId ?? u?.toolCallId;
  const row = { label, at: now(), phase, direction, method: m.method, id: m.id, sid: m.params?.sessionId ?? m.result?.sessionId,
    callId, update: u?.sessionUpdate, status: u?.status, choice: m.result?.outcome?.optionId, stop: m.result?.stopReason,
    responseKeys: m.result ? Object.keys(m.result) : undefined, error: m.error?.code };
  if (u?.sessionUpdate === 'tool_call') {
    row.name = u.title;
    row.inputMatches = JSON.stringify(u.rawInput) === JSON.stringify(callId === plan.callId ? action : fresh);
  }
  if (m.result?.agentCapabilities) row.capabilities = { name: m.result.agentInfo?.name,
    resume: !!m.result.agentCapabilities.sessionCapabilities?.resume, load: m.result.agentCapabilities.loadSession === true };
  wire.push(row);
}
async function decide(req, { signal }) {
  const id = req.raw.toolCall.toolCallId, approving = phase === 'append' && id === plan.callId && hot;
  const expected = approving || (phase === 'explicit' && id === plan.freshId && !hot);
  const reqRow = wire.findLast(r => r.method === 'session/request_permission' && r.callId === id);
  const update = wire.findLast(r => r.update === 'tool_call' && r.callId === id);
  const ok = expected && reqRow?.sid === sessionId && req.sessionId === sessionId && !signal.aborted &&
    update?.sid === sessionId && update.name === 'bash' && update.inputMatches && permissions.length === 0;
  const decision = { phase, id, rpcId: reqRow?.id, matched: !!ok, at: now() }; permissions.push(decision);
  if (!ok) { faults.push({ phase, kind: 'unexpected-permission' }); return { outcome: 'reject_once' }; }
  if (approving) {
    assert(req.raw.options.some(o => o.kind === 'allow_once' && o.optionId === 'allow-once'));
    const before = await snapshotAt(sessionId, s => auditCall(s, id).asked.length === 1);
    const old = auditCall(before, id);
    assert.equal(old.decided.length + old.results.length, 0);
    note('asked-before-approval', { file: await fileState(seed), asked: rowRef(old.asked[0]) });
  }
  decision.selection = approving ? 'allow_once' : 'reject_once';
  return { outcome: decision.selection };
}
function runtime(label, directory, relay = false) {
  const argv = relay ? [node, '/app/drop-reply.mjs'] : [node, cli, 'acp', '--patch', patch];
  active = createAcpRuntime({ cwd: directory, sessionStore: createRuntimeStore({ stateDir: `/case/client-${generation}-${label}` }),
    agentRegistry: createAgentRegistry({ overrides: { paper: argv } }), agentProcessEnv: { F114_LOCAL_MODEL_KEY: key },
    permissionMode: 'deny-all', nonInteractivePermissions: 'deny', fs: false, terminal: false, mcpServers: [], timeoutMs: 18000,
    onPermissionRequest: decide, onAcpMessage: (direction, m) => observe(label, direction, m), processLifecycle: {
      onSpawned(p) { processes.push({ at: now(), label, kind: 'spawn', pid: p.pid }); },
      onExit(p) { processes.push({ at: now(), label, kind: 'exit', pid: p.pid, code: p.exitCode, signal: p.signal }); },
    } });
  return active;
}
async function ensure(label, directory, sid, relay = false) {
  const c = runtime(label, directory, relay);
  const h = await ensureAcpSession(c, { agent: 'paper', cwd: directory, name: label, sessionId: sid });
  const rows = wire.filter(r => r.label === label);
  const requests = rows.filter(r => r.direction === 'outbound' && /^session\/(new|load|resume)$/.test(r.method));
  assert.equal(requests.length, 1);
  const [request] = requests;
  assert.equal(request.method, sid ? 'session/resume' : 'session/new');
  const reply = rows.find(r => r.direction === 'inbound' && !r.method && r.id === request.id);
  assert(reply?.responseKeys);
  assert.equal(h.backendSessionId, sid ?? reply.sid);
  if (sid) assert.equal(request.sid, sid);
  assert(rows.some(row => row.capabilities?.resume && !row.capabilities.load && row.capabilities.name === 'deepseek-harness-acp'));
  return h;
}
async function turn(handle, text) {
  const t = active.startTurn({ handle, mode: 'prompt', text, requestId: randomUUID(), timeoutMs: 24000 });
  const result = t.result;
  const consume = (async () => {
    let answer = '';
    for await (const e of t.events) if (e.type === 'text_delta' && e.stream !== 'thought') answer += e.text;
    return answer;
  })();
  const [end, output] = await Promise.all([result, consume]);
  return { status: end.status, output };
}
async function shutdown() { if (active) { await active.shutdown(); active = undefined; } }
async function physicalIds() {
  const files = (await readdir('/case/sessions', { recursive: true })).filter(f => f.endsWith('.jsonl'));
  return (await Promise.all(files.map(async f => JSON.parse((await readFile(join('/case/sessions', f), 'utf8')).split('\n')[0]).id))).sort();
}
async function assertHost(pid, parent) {
  assert(pid > 1 && pid !== process.pid);
  assert.equal(await realpath(`/proc/${pid}/exe`), node);
  const args = (await readFile(`/proc/${pid}/cmdline`, 'utf8')).split('\0');
  assert.deepEqual(args.slice(1, 5), [cli, 'acp', '--patch', patch]);
  assert.match(await readFile(`/proc/${pid}/status`, 'utf8'), new RegExp(`^PPid:\\s*${parent}$`, 'm'));
}
async function runHot() {
  await save('/case/plan.json', plan);
  await writeFile(marker, seed, { flag: 'wx', mode: 0o600 });
  execFileSync('/usr/bin/mkfifo', ['-m', '600', gate]);
  phase = 'neighbor';
  const adjacent = await ensure('neighbor', neighbor);
  report.neighborId = adjacent.backendSessionId;
  report.neighborText = neighborText;
  assert.deepEqual(await turn(adjacent, neighborText), { status: 'completed', output: 'Separate session.' });
  await shutdown();
  report.neighborHash = (await native(report.neighborId, neighbor)).file.sha256;
  phase = 'create';
  const handle = await ensure('target', cwd, undefined, true);
  sessionId = report.sessionId = handle.backendSessionId;
  assert.notEqual(sessionId, report.neighborId);
  const { relayPid, hostPid } = await fileWhenReady('/case/transport.json');
  assert.equal(relayPid, processes.find(p => p.kind === 'spawn' && p.label === 'target').pid);
  await assertHost(hostPid, relayPid);
  report.hostPid = hostPid;
  phase = 'append';
  let early;
  const pending = turn(handle, prompt).then(r => (early = r), error => (early = { status: 'exception', name: error.name }));
  // Only the real Bash reader after append + sync can unblock this nonblocking writer.
  gateFd = await until(() => {
    assert(!early && !faults.length, 'native action did not reach the barrier');
    try { return openSync(gate, constants.O_WRONLY | constants.O_NONBLOCK); }
    catch (err) { if (err.code !== 'ENXIO') throw err; }
  }, 'post-write gate');
  const file = await fileState(expected);
  note('written-and-synced', { file });
  const accepted = await snapshotAt(sessionId, s => auditCall(s, plan.callId).decided.length === 1);
  report.inFlight = inspect(accepted, plan.callId);
  assert.equal(report.inFlight.outcome, 'allowed-once');
  assert.equal(report.inFlight.result, null);
  assert.equal(report.inFlight.turnEnd, null);
  const reply = wire.filter(r => r.direction === 'outbound' && r.choice === 'allow-once');
  assert.equal(reply.length, 1); assert.equal(reply[0].id, permissions[0].rpcId);
  assert(BigInt(reply[0].at) < BigInt(events.at(-1).at));
  if (cut === 'known') {
    writeSync(gateFd, 'x'); closeSync(gateFd); gateFd = undefined;
    const withheld = await fileWhenReady('/case/lost-response.json');
    assert.equal(withheld[0].callId, plan.callId); assert.equal(withheld[0].status, 'completed');
    assert.equal(withheld.at(-1).stop, 'end_turn');
    assert.equal(withheld.at(-1).id, wire.find(r => r.label === 'target' && r.method === 'session/prompt').id);
    note('host-reply-withheld', { frames: withheld });
    await snapshotAt(sessionId, s => s.file.rows.some(r => r.event.type === 'turn/end'));
  }
  const last = await native(sessionId);
  report.beforeLoss = inspect(last, plan.callId);
  assert.equal(report.beforeLoss.hasDigest, cut === 'known');
  assert.equal(report.beforeLoss.reason, cut === 'known' ? 'completed' : null);
  assert.equal(early, undefined);
  await assertHost(hostPid, relayPid);
  note('disconnect', { hostPid });
  assert(process.kill(hostPid, 'SIGKILL'));
  report.transport = await fileWhenReady('/case/transport-exit.json');
  assert.equal(report.transport.signal, 'SIGKILL');
  if (gateFd !== undefined) { closeSync(gateFd); gateFd = undefined; }
  report.lost = await pending;
  await shutdown();
  assert.equal(report.lost.status, 'failed');
  assert.equal(report.lost.output, '');
  assert(!wire.some(r => r.label === 'target' && (r.stop || r.update === 'tool_call_update')));
  report.file = await fileState(expected);
  assert.deepEqual(report.file, file);
  const offline = await native(sessionId);
  assert.deepEqual(inspect(offline, plan.callId), report.beforeLoss);
  report.journalSha256 = offline.file.sha256;
  assert.deepEqual(await physicalIds(), [sessionId, report.neighborId].sort());
  assert.equal(permissions.length, 1);
  assert.equal(calls.filter(r => r.phase === 'append').length, cut === 'known' ? 2 : 1);
}
// The native session constructor can append a lifecycle marker when it attaches a seed.
// Verify the original file prefix byte-for-byte, then account for every new event.
async function appended(before, after) {
  assert.equal(after.file.path, before.file.path);
  assert.equal(before.file.incompleteTailBytes + after.file.incompleteTailBytes, 0);
  const bytes = await readFile(join(root, after.file.path));
  assert.equal(digest(bytes), after.file.sha256);
  assert.equal(digest(bytes.subarray(0, before.file.bytes)), before.file.sha256);
  return after.file.rows.slice(before.file.rows.length);
}

async function runCold() {
  const prior = await readJson('/evidence/hot.json');
  assert(prior.passed && prior.cut === cut && prior.clientPid !== process.pid);
  sessionId = report.sessionId = prior.sessionId;
  report.neighborId = prior.neighborId; report.neighborText = prior.neighborText;
  const original = await native(sessionId);
  assert.equal(original.file.sha256, prior.journalSha256);
  assert.deepEqual(await fileState(expected), prior.file);
  phase = 'resume';
  const handle = await ensure('target', cwd, sessionId);
  const hostPid = report.hostPid = processes.find(p => p.kind === 'spawn').pid;
  assert.notEqual(hostPid, prior.hostPid);
  await assertHost(hostPid, process.pid);
  const status = await active.getStatus({ handle });
  const snapshot = await snapshotAt(sessionId, s => s.file.rows.some(r => r.event.type === 'turn/end'));
  const added = await appended(original, snapshot);
  report.resumeDelta = { before: original.file.sha256, after: snapshot.file.sha256, rows: added.map(rowRef) };
  const restored = report.restored = inspect(snapshot, plan.callId);
  assert.equal(restored.approvalId, prior.beforeLoss.approvalId);
  assert.equal(restored.outcome, 'allowed-once');
  assert.equal(restored.decided.sha256, prior.beforeLoss.decided.sha256);
  if (cut === 'known') {
    assert.deepEqual(restored, prior.beforeLoss);
    assert(restored.result && !restored.isError && restored.hasDigest);
  } else {
    assert.equal(prior.beforeLoss.result, null);
    assert(restored.isError && restored.unknownWarning);
    assert.equal(restored.error, 'TOOL_OUTCOME_UNKNOWN'); assert.equal(restored.reason, 'interrupted');
  }
  const statusText = JSON.stringify(status);
  report.passive = { statusKeys: Object.keys(status), detailsKeys: Object.keys(status.details ?? {}),
    statusIncludesOldCall: statusText.includes(plan.callId), statusIncludesHash: statusText.includes(expectedHash),
    statusIncludesUnknown: /outcome.{0,12}unknown/i.test(statusText),
    updates: wire.filter(r => r.method === 'session/update').map(r => r.update),
    promptCount: wire.filter(r => r.method === 'session/prompt').length, permissions: permissions.length, modelRequests: calls.length,
    file: await fileState(expected), diskSessionIds: await physicalIds() };
  assert.deepEqual(report.passive.file, prior.file);
  assert.deepEqual(report.passive.diskSessionIds, [sessionId, prior.neighborId].sort());
  assert.equal((await native(prior.neighborId, neighbor)).file.sha256, prior.neighborHash);
  assert.equal(report.passive.promptCount + permissions.length + calls.length, 0);
  assert(!wire.some(r => r.method === 'session/new' || r.method === 'session/load' || r.callId === plan.callId));
  note('passive-resume-complete');
  phase = 'explicit';
  assert.deepEqual(await turn(handle, again), { status: 'completed', output: 'End of independent turn.' });
  assert.equal(permissions.length, 1);
  assert.equal(permissions[0].id, plan.freshId);
  assert.equal(permissions[0].selection, 'reject_once');
  assert(wire.some(r => r.direction === 'outbound' && r.id === permissions[0].rpcId && r.choice === 'reject-once'));
  const after = await snapshotAt(sessionId, s => auditCall(s, plan.freshId).results.length === 1 &&
    s.file.rows.filter(r => r.event.type === 'turn/end').length === 2);
  const next = report.fresh = inspect(after, plan.freshId);
  assert.notEqual(next.approvalId, restored.approvalId); assert.equal(next.outcome, 'rejected');
  assert(next.isError && next.reason === 'completed');
  assert.deepEqual(inspect(after, plan.callId), restored);
  assert.equal(after.file.rows.filter(r => r.event.type === 'tool/call').length, 2);
  await shutdown();
  const targetDone = await native(sessionId);
  assert.deepEqual(inspect(targetDone, plan.callId), restored);
  assert.deepEqual(inspect(targetDone, plan.freshId), next);
  const untouched = await native(prior.neighborId, neighbor);
  assert.equal(untouched.file.sha256, prior.neighborHash);
  phase = 'neighbor-resume';
  await ensure('neighbor', neighbor, prior.neighborId);
  await shutdown();
  const adjacent = await native(prior.neighborId, neighbor);
  const suffix = await appended(untouched, adjacent);
  report.neighborCheck = { id: prior.neighborId, beforeTarget: prior.neighborHash,
    afterTarget: untouched.file.sha256, afterOwnResume: adjacent.file.sha256, appended: suffix.map(rowRef) };
  assert.deepEqual(suffix.map(r => [r.event.type, r.event.data]), [['session/end-seed', {}]]);
  assert.equal((await native(sessionId)).file.sha256, targetDone.file.sha256);
  report.file = await fileState(expected);
  assert.deepEqual(report.file, prior.file);
  assert.deepEqual(await physicalIds(), [sessionId, prior.neighborId].sort());
  assert.deepEqual(calls.map(r => r.phase), ['explicit', 'explicit']);
  assert.equal(permissions.length, 1);
  assert.equal(wire.filter(r => r.method === 'session/prompt').length, 1);
  assert(!wire.some(r => ['session/load', 'session/new'].includes(r.method)));
}
try {
  await new Promise((ok, fail) => { modelPeer.once('error', fail); modelPeer.listen(0, '127.0.0.1', ok); });
  await save(patch, [
    { id: 'llm-pi-ai', config: { providers: { [provider]: { api: 'openai-completions', apiKeyEnv: 'F114_LOCAL_MODEL_KEY',
      baseURL: `http://127.0.0.1:${modelPeer.address().port}/v1`, models: [{ id: model, name: model, input: ['text'], contextWindow: 32768, maxTokens: 256 }],
      timeoutMs: 6000, retryPolicy: { mode: 'normal', maxRetries: 0 } } } } },
    { id: 'session-persistence-jsonl', config: { root: join(root, 'sessions'), compression: 'none' } },
    { id: 'agent-default-model', config: { provider, model } }, { id: 'acp', config: { provider, model } },
    { id: 'session-title-llm', disabled: true },
  ]);
  if (hot) await runHot(); else await runCold();
  assert.deepEqual(faults, []);
  report.passed = true;
} catch (error) {
  report.failure = { phase, kind: error.name, code: error.code, frame: String(error.stack).match(/approved-effect\.mjs:(\d+)/)?.[1] };
  process.exitCode = 1;
} finally {
  if (gateFd !== undefined) closeSync(gateFd);
  try { await shutdown(); } finally {
    await new Promise(done => { modelPeer.close(done); modelPeer.closeAllConnections(); });
    await save(`/evidence/${generation}.json`, report);
  }
}
