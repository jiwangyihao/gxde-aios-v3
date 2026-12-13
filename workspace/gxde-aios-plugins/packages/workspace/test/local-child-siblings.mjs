// local-child-replay.py server HOST NEW_OUTPUT siblings. The installed Host owns
// dispatch, cancellation, settlement and persistence. Only model input and files
// are synthetic. No command, arbitrary file parameter or remote endpoint.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { mkdir, open, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { boot, resolveModule, root } from './local-child-installed.mjs';

const { LlmAdapter } = await import(resolveModule('@deepseek-ai/dsh-llm'));
const { defineTool } = await import(resolveModule('@deepseek-ai/dsh-tools'));
const phase = process.argv[3];
assert.ok(['hot', 'cold'].includes(phase));
const out = '/mnt/run';
const report = { phase, home: root.home, pid: process.pid, status: 'FAIL', stage: 'boot',
  starts: [], ends: [], disposed: [], timeline: [], modelCalls: 0, httpRequests: 0 };
const provider = 'f109-siblings', model = 'bounded-input', readTool = 'read_owned_sample';
const parentPreset = 'f109-parent', childPreset = 'f109-child';
const roles = ['older', 'done', 'active'];
const children = new Map();
const sha = value => createHash('sha256').update(value).digest('hex');
const text = content => content.filter(p => p.type === 'text').map(p => p.text).join('\n');
const sample = role => join(root.workspace, role, 'sample.txt');
const input = role => Buffer.from(`F109 ${role} only\n`);
const tick = (event, role) => report.timeline.push({ event, role });
const once = (rows, predicate) => {
  const hits = rows.filter(predicate);
  assert.equal(hits.length, 1);
  return hits[0];
};
const wait = (promise, signal) => new Promise((resolve, reject) => {
  const timeout = AbortSignal.timeout(9000);
  const life = signal ? AbortSignal.any([timeout, signal]) : timeout;
  life.throwIfAborted();
  const abort = () => reject(life.reason);
  life.addEventListener('abort', abort, { once: true });
  promise.then(resolve, reject).finally(() => life.removeEventListener('abort', abort));
});
function* requestTool(name, id, args) {
  const block = { type: 'tool-call', name, id, arguments: JSON.stringify(args) };
  yield { type: 'block-start', index: 0, blockType: block.type };
  yield { type: 'tool-call-delta', index: 0, id, name, argumentsDelta: block.arguments };
  yield { type: 'block-end', index: 0, block };
  yield { type: 'finish', reason: { kind: 'tool-calls' } };
}
function* answer(value) {
  yield { type: 'block-start', index: 0, blockType: 'text' };
  yield { type: 'text-delta', index: 0, text: value };
  yield { type: 'block-end', index: 0, block: { type: 'text', text: value } };
  yield { type: 'finish', reason: { kind: 'stop' } };
}

class Inputs extends LlmAdapter {
  async resolveModel(id, name) {
    assert.equal(id, provider);
    assert.equal(name, model);
    return { provider, id: model, name: 'Bounded input', context: { contextWindow: 65536 } };
  }
  async listModels(id) { return [await this.resolveModel(id, model)]; }
  async *stream(o) {
    report.modelCalls++;
    o.signal.throwIfAborted();
    const task = children.get(o.sessionId);
    if (task) {
      assert.deepEqual(o.tools.map(t => t.name), [readTool]);
      assert.ok(!JSON.stringify(o.messages).includes('Parent-only'));
      const result = o.messages.find(m => m.role === 'tool' && m.toolCallId === task.readId);
      if (!result) return yield* requestTool(readTool, task.readId, {});
      assert.ok(!result.isError);
      const value = text(result.content);
      assert.equal(value, task.digest);
      task.replies++;
      return yield* answer('Read ' + value);
    }
    assert.equal(o.sessionId, report.parentId);
    const turn = this.turn;
    if (turn && o.messages.some(m => m.source?.rpcId === turn.requestId)) {
      for (const job of turn.jobs) {
        if (!job.requested) {
          assert.ok(o.tools.some(t => t.name === 'spawn'));
          this.launching = job;
          job.requested = true;
          return yield* requestTool('spawn', job.spawnId, {
            description: job.label, cwd: job.role, prompt: 'Read the fixed sample once.',
          });
        }
        const result = once(o.messages, m => m.role === 'tool' && m.toolCallId === job.spawnId);
        assert.ok(!result.isError && text(result.content).includes(job.child.id));
      }
      this.turn = undefined;
      turn.ready.resolve();
      if (turn.hold) await wait(turn.hold.promise, o.signal);
    }
    yield* answer('Acknowledged.');
  }
}

const preset = resolveModule('@deepseek-ai/dsh-agent-preset');
const host = await boot([
  { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
  { insert: [
    { id: childPreset, name: preset, config: { id: childPreset, name: 'Fixed file', plugins: [] } },
    { id: parentPreset, name: preset, config: { id: parentPreset, name: 'Local delegation', plugins: [
      { id: 'native-local-spawn', name: resolveModule('@deepseek-ai/dsh-tool-subagent'),
        config: { provider: 'spawn', toolName: 'spawn', agentPreset: childPreset, maxDepth: 1 } },
    ] } },
  ] },
]);
report.installation = host.installation;
const { ctx } = host;
const engine = new Inputs();
const peer = ctx.connection.createPeer({ principal: { kind: 'owner' } });
const rpc = (namespace, method, request) => ctx.typertGateway.invoke({ namespace, method, args: { request },
  peer, signal: AbortSignal.timeout(5000) });
const session = (method, request) => rpc('session', method, request);
async function events(childId) {
  const address = childId ? { kind: 'subagent', parentSessionId: report.parentId, childSessionId: childId, mode: 'continuable' }
    : { kind: 'session', sessionId: report.parentId };
  const page = await session('events', { address, maxMessages: 128 });
  assert.equal(page.hasMore, false);
  return page.records.filter(r => r.type === 'event').map(r => r.event);
}

function watch(parent) {
  parent.ctx.on('subagent/start', info => {
    report.starts.push({ id: info.id, runId: info.runId, provider: info.provider, local: info.local });
    const job = engine.launching;
    if (!job) return;
    engine.launching = undefined;
    job.child = ctx.agents.get(info.id);
    job.runId = info.runId;
    children.set(info.id, job);
    tick('start', job.role);
  });
  parent.ctx.on('subagent/end', info => {
    report.ends.push({ id: info.id, runId: info.runId, reason: info.stopReason });
    const job = children.get(info.id);
    if (job) { tick('end', job.role); job.ended.resolve(); }
  });
  parent.ctx.on('agent/inbox/inserted', ({ agent, message }) => {
    if (agent !== parent || message.source.kind !== 'subagent-settled') return;
    const job = children.get(message.source.senderSessionId);
    if (job) { job.notice = message.id; job.notified.resolve(); }
  });
  ctx.on('agent/disposed', ({ agent }) => {
    if (children.has(agent.id)) report.disposed.push(agent.id);
  });
  ctx.on('agent/created', ({ agent }) => {
    if (agent.session.header.parentSession !== parent.id) return;
    agent.ctx.tools.restrict({ allow: [] });
    agent.ctx.tools.register(defineTool({ name: readTool, description: 'Read one fixed sample.', parameters: {},
      output: { schema: { type: 'string' }, render: (_, value) => [{ type: 'text', text: value }] },
      async execute(args, exec) {
        const job = children.get(agent.id);
        assert.deepEqual(args, {});
        assert.equal(exec.agent, job.child);
        assert.equal(exec.callId, job.readId);
        assert.equal(await ctx.workingDirectory.ensure(agent, exec.signal), join(root.workspace, job.role));
        assert.equal(++job.reads, 1);
        const file = job.file = await open(sample(job.role), 'r');
        try {
          const digest = sha(await file.readFile());
          assert.equal(digest, job.digest);
          job.signal = exec.signal;
          job.openFd = file.fd;
          tick('read', job.role);
          job.live.resolve();
          await wait(job.release.promise, exec.signal);
          exec.signal.throwIfAborted();
          return digest;
        } finally {
          await file.close();
          tick('closed', job.role);
        }
      },
    }));
  });
}

function makeJob(role) {
  return { role, label: role + '-' + randomUUID(), digest: sha(input(role)), reads: 0, replies: 0,
    spawnId: 'spawn_' + randomUUID(), readId: 'read_' + randomUUID(), live: Promise.withResolvers(),
    release: Promise.withResolvers(), ended: Promise.withResolvers(), notified: Promise.withResolvers() };
}
async function launch(parent, jobs, hold) {
  const turn = engine.turn = { requestId: randomUUID(), jobs, hold, ready: Promise.withResolvers() };
  const ack = await session('prompt', { sessionId: parent.id, requestId: turn.requestId, mode: 'queue',
    content: [{ type: 'text', text: 'Parent-only ' + turn.requestId }] });
  assert.equal(ack.accepted, true);
  await wait(Promise.all([turn.ready.promise, ...jobs.map(job => job.live.promise)]));
  for (const job of jobs) {
    assert.equal(job.child.session.header.parentSession, parent.id);
    assert.equal(job.child.session.header.agentPreset, childPreset);
    assert.equal(job.child.session.header.delegationDepth, 1);
    job.requestId = turn.requestId;
    const start = once(report.starts, s => s.id === job.child.id);
    assert.ok(start.local && start.provider === 'spawn' && start.runId === job.runId);
  }
  return turn.requestId;
}
async function stillRunning(job) {
  assert.equal(ctx.agents.get(job.child.id), job.child);
  assert.equal(job.child.status, 'running');
  assert.equal(job.signal.aborted, false);
  assert.equal(job.file.fd, job.openFd);
  const bytes = Buffer.alloc(input(job.role).length);
  assert.equal((await job.file.read(bytes, 0, bytes.length, 0)).bytesRead, bytes.length);
  assert.equal(sha(bytes), job.digest);
  const log = await events(job.child.id);
  assert.ok(!log.some(e => e.type === 'turn/end'));
  assert.equal(once(log, e => e.type === 'tool/call').data.callId, job.readId);
  tick('still-running', job.role);
  return { id: job.child.id, fd: job.file.fd, sha256: sha(bytes), signalAborted: job.signal.aborted, status: job.child.status };
}
async function retired(job) {
  await wait(Promise.all([job.ended.promise, job.notified.promise]));
  const aborted = job.role === 'active';
  const end = once(report.ends, e => e.id === job.child.id);
  assert.equal(end.runId, job.runId);
  assert.equal(end.reason, aborted ? 'aborted' : 'completed');
  assert.equal(job.signal.aborted, aborted);
  assert.equal(job.reads, 1);
  assert.equal(job.replies, aborted ? 0 : 1);
  assert.equal(ctx.agents.get(job.child.id), undefined);
  assert.equal(report.disposed.filter(id => id === job.child.id).length, 1);
  assert.equal(job.file.fd, -1);
  await assert.rejects(job.file.stat(), { code: 'EBADF' });
  return { role: job.role, id: job.child.id, runId: job.runId, label: job.label, requestId: job.requestId,
    spawnId: job.spawnId, readId: job.readId, sha256: job.digest, noticeId: job.notice, replies: job.replies,
    signalAborted: job.signal.aborted, openFd: job.openFd, closedFd: job.file.fd, closedError: 'EBADF' };
}

// Read real parent/child journals both before shutdown and after restart.
// Stable identities and per-record digests catch duplicated or reassigned results.
async function journal(parentId, jobs) {
  const catalog = await ctx.subagents.listChildren(parentId);
  assert.deepEqual(catalog.map(c => c.id), jobs.map(j => j.id));
  const parent = await events();
  const notices = parent.filter(e => e.type === 'user/message' && e.data.source?.kind === 'subagent-settled');
  assert.equal(notices.length, jobs.length);
  const turns = [];
  for (const job of jobs) {
    const user = once(parent, e => e.type === 'user/message' && e.data.source?.rpcId === job.requestId);
    const turn = parent.findLast(e => e.type === 'turn/start' && e.seq < user.seq).data.turn;
    const stop = once(parent, e => e.type === 'turn/end' && e.data.turn === turn);
    assert.equal(stop.data.reason.kind, job.role === 'older' ? 'completed' : 'aborted');
    if (job.role !== 'older') assert.equal(stop.data.reason.reason.kind, 'user');
    const launch = once(parent, e => e.type === 'tool/call' && e.data.callId === job.spawnId);
    assert.ok(user.seq < launch.seq && launch.seq < stop.seq);
    const launchResult = once(parent, e => e.type === 'tool/result' && e.data.message.toolCallId === job.spawnId);
    assert.ok(text(launchResult.data.message.content).includes(job.id));
    const log = await events(job.id);
    const descriptor = once(log, e => e.type === 'subagent/descriptor');
    assert.equal(descriptor.data.provider, 'spawn');
    assert.equal(descriptor.data.label, job.label);
    const call = once(log, e => e.type === 'tool/call');
    const result = once(log, e => e.type === 'tool/result');
    const end = once(log, e => e.type === 'turn/end');
    assert.equal(call.data.callId, job.readId);
    assert.equal(result.data.message.toolCallId, job.readId);
    assert.ok(call.seq < result.seq && result.seq < end.seq);
    const aborted = job.role === 'active';
    assert.equal(end.data.reason.kind, aborted ? 'aborted' : 'completed');
    if (aborted) assert.equal(end.data.reason.reason.kind, 'parent');
    assert.equal(result.data.message.isError ?? false, aborted);
    const notice = once(notices, n => n.data.source.senderSessionId === job.id);
    assert.equal(notice.data.id, job.noticeId);
    const delivered = text(notice.data.content);
    const returned = text(result.data.message.content);
    if (!aborted) assert.equal(returned, job.sha256);
    for (const other of jobs) {
      const expected = other === job && !aborted;
      assert.equal(delivered.includes(other.sha256), expected);
      assert.equal(returned.includes(other.sha256), expected);
    }
    assert.equal(sha(await readFile(sample(job.role))), job.sha256);
    assert.equal(ctx.agents.get(job.id), undefined);
    turns.push({ role: job.role, parentId, turn, requestId: job.requestId, parentEnd: stop.data.reason,
      childId: job.id, spawnId: job.spawnId, readId: job.readId, terminal: end.data.reason,
      noticeId: notice.data.id, noticeSeq: notice.seq, noticeSha256: sha(delivered),
      readError: result.data.message.isError ?? false, resultSha256: sha(returned),
      sampleSha256: job.sha256, childLogSha256: sha(JSON.stringify(log)), eventCount: log.length });
  }
  assert.ok(turns[0].turn < turns[1].turn && turns[1].turn === turns[2].turn);
  return { turns, catalog: catalog.map(c => c.id), parentEvents: parent.length,
    parentLogSha256: sha(JSON.stringify(parent)) };
}

async function hot() {
  report.stage = 'create';
  const { workspace } = await rpc('workspace', 'create', { path: root.workspace });
  report.workspaceId = workspace.workspaceId;
  const { sessionId } = await session('create', { workspaceId: report.workspaceId, agentPreset: parentPreset });
  report.parentId = sessionId;
  const { agent: parent } = await ctx.sessionController.resolveAgent(sessionId);
  assert.equal(parent.id, sessionId);
  assert.deepEqual((await session('selectModel', { sessionId, provider, model })).selected, { provider, model });
  watch(parent);
  const jobs = roles.map(makeJob);
  const [older, done, active] = jobs;
  const hold = Promise.withResolvers();
  try {
    for (const role of roles) {
      await mkdir(join(root.workspace, role), { mode: 0o700 });
      await writeFile(sample(role), input(role), { flag: 'wx', mode: 0o600 });
    }
    report.stage = 'older-turn';
    await launch(parent, [older]);
    await wait(parent.whenIdle());
    report.olderBefore = await stillRunning(older);
    report.stage = 'two-siblings';
    await launch(parent, [done, active], hold);
    for (const values of [jobs.map(j => j.child.id), jobs.map(j => j.runId), jobs.map(j => j.openFd)]) {
      assert.equal(new Set(values).size, 3);
    }
    report.stage = 'first-completion';
    done.release.resolve();
    const completed = report.completed = await retired(done);
    const completedLog = await events(completed.id);
    assert.equal(once(completedLog, e => e.type === 'turn/end').data.reason.kind, 'completed');
    assert.equal(parent.status, 'running');
    report.activeBefore = await stillRunning(active);
    report.stage = 'parent-cancel';
    tick('parent-cancel');
    report.cancel = await session('cancel', { sessionId });
    assert.equal(report.cancel.accepted, true);
    const cancelled = report.cancelled = await retired(active);
    active.release.resolve();
    hold.resolve();
    await wait(parent.whenIdle());
    report.stage = 'prior-turn-survived';
    assert.deepEqual(await events(completed.id), completedLog);
    report.olderAfter = await stillRunning(older);
    assert.deepEqual(report.olderAfter, report.olderBefore);
    older.release.resolve();
    const survived = report.survived = await retired(older);
    await wait(parent.whenIdle());
    report.stage = 'settled-history';
    assert.equal(report.starts.length, 3);
    assert.equal(report.ends.length, 3);
    assert.equal(report.disposed.length, 3);
    report.jobs = [survived, completed, cancelled];
    report.journal = await journal(sessionId, report.jobs);
  } finally {
    for (const job of jobs) job.release.resolve();
    hold.resolve();
  }
}

async function cold() {
  report.stage = 'cold-passive';
  const previous = JSON.parse(await readFile(join(out, 'hot.json'), 'utf8'));
  report.parentId = previous.parentId;
  assert.equal(ctx.agents.get(report.parentId), undefined);
  report.journal = await journal(report.parentId, previous.jobs);
  assert.deepEqual(report.journal, previous.journal);
  assert.equal(ctx.agents.get(report.parentId), undefined);
  report.stage = 'reopen-parent';
  const { agent: parent } = await ctx.sessionController.resolveAgent(report.parentId);
  assert.equal(parent.id, previous.parentId);
  assert.equal(parent.session.header.cwd, root.workspace);
  assert.equal(ctx.agents.get(report.parentId), parent);
  await wait(parent.whenIdle());
  const current = await events();
  const originalCount = report.journal.parentEvents;
  report.reopened = { id: parent.id, status: parent.status,
    historySha256: sha(JSON.stringify(current.slice(0, originalCount))),
    appended: current.slice(originalCount).map(({ seq, type }) => ({ seq, type })) };
  assert.equal(report.reopened.status, 'idle');
  assert.equal(report.reopened.historySha256, report.journal.parentLogSha256);
  const restored = await journal(parent.id, previous.jobs);
  assert.deepEqual(restored.turns, report.journal.turns);
  assert.deepEqual(restored.catalog, report.journal.catalog);
  // Resuming a persisted session appends the DSH seed boundary. No new
  // messages, invocations, results or additional lifecycle events are due.
  assert.deepEqual(report.reopened.appended, [{ seq: originalCount, type: 'session/end-seed' }]);
  assert.deepEqual(current.at(-1).data, {});
  assert.equal(restored.parentLogSha256, sha(JSON.stringify(current)));
  assert.equal(report.modelCalls, 0);
  assert.equal(report.createdChildren.length, 0);
}

const requests = channel('undici:request:create');
const count = () => { report.httpRequests++; };
requests.subscribe(count);
try {
  ctx.llm.registerAdapter([provider], engine);
  report.createdChildren = [];
  ctx.on('agent/created', ({ agent }) => {
    if (agent.session.header.parentSession) report.createdChildren.push(agent.id);
  });
  if (phase === 'hot') await hot();
  else await cold();
  assert.equal(report.httpRequests, 0);
  report.stage = 'complete';
  report.status = 'PASS';
} catch (error) {
  report.failure = { name: error.name, code: error.code,
    line: error.stack?.match(/local-child-siblings\.mjs:(\d+:\d+)/)?.[1] };
} finally {
  requests.unsubscribe(count);
  try {
    await peer.dispose();
    await writeFile(join(out, phase + '.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
  } finally {
    await host.close(report.status === 'PASS' ? 0 : 1);
  }
}
