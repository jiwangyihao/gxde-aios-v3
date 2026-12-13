// Installed pair test only. No tool name, arguments, path or session supplied by the socket peer.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdir} from 'node:fs/promises';
import {join} from 'node:path';

const services = ['f115_note', 'f115_peer'];
const nameOf = service => `mcp__${service}__public_note`;

export function ownedNotes(ctx, root) {
  const attempts = [], results = [];
  let modelRequests = 0, agent;
  ctx.on('llm/stream', (_, next) => { modelRequests++; return next(); }, {global: true, prepend: true});
  ctx.on('tools/execute', (execution, next) => {
    attempts.push({id: execution.callId, name: execution.name, agent: execution.agent});
    return next();
  }, {global: true, prepend: true});
  ctx.on('tools/result', (execution, result) => {
    results.push({id: execution.callId, name: execution.name, agent: execution.agent, result});
  }, {global: true});

  return async function exercise(repaired) {
    const live = repaired ? services : services.slice(0, 1);
    const tools = ctx.tools.definitions().map(t => t.name).filter(n => n.startsWith('mcp__')).sort();
    assert.deepEqual(tools, live.map(nameOf));
    assert.equal(ctx.tools.get('public_note'), undefined);
    if (!agent) {
      const cwd = join(root, 'pair-' + process.pid);
      await mkdir(cwd, {mode: 0o700});
      const {sessionId} = await ctx.sessionController.create({cwd, agentPreset: 'standard'});
      ({agent} = await ctx.sessionController.resolveAgent(sessionId));
      assert.equal(agent.session.header.cwd, cwd);
      assert.equal(agent.id, sessionId);
    }
    const calls = [];
    for (const service of live) {
      const name = nameOf(service), id = randomUUID();
      assert.equal(agent.ctx.tools.get(name, agent)?.name, name);
      const before = attempts.length;
      const batch = await ctx.agents.withInitiator(agent, () => agent.ctx.tools.execute({
        agent, signal: AbortSignal.timeout(5000), calls: [{type: 'tool-call', name, id, arguments: '{}'}],
      }));
      assert.equal(batch.results.length, 1);
      const [row] = batch.results;
      assert.equal(row.callId, id);
      assert.equal(row.result.isError, false);
      for (const events of [attempts, results]) {
        assert.equal(events.length, before + 1);
        assert.equal(events[before].id, id);
        assert.equal(events[before].name, name);
        assert.equal(events[before].agent, agent);
      }
      assert.deepEqual(results[before].result.value, row.result.value);
      const [block] = row.result.value.content;
      assert.equal(block.type, 'text');
      const reply = JSON.parse(block.text);
      assert.equal(reply.note, 'F115 public local note.');
      assert.equal(reply.service, service);
      assert.ok(Number.isSafeInteger(reply.pid) && reply.pid > 1);
      assert.ok(Number.isSafeInteger(reply.ordinal) && reply.ordinal > 0);
      assert.ok(Number.isSafeInteger(reply.requestId) || typeof reply.requestId === 'string');
      const sha = value => createHash('sha256').update(value).digest('hex');
      calls.push({name, id, service, pid: reply.pid, ordinal: reply.ordinal,
        requestDigest: sha(JSON.stringify(reply.requestId)), noteDigest: sha(reply.note), resultDigest: sha(block.text)});
    }
    assert.equal(modelRequests, 0);
    return {tools, calls, executions: attempts.length, modelRequests, session: agent.id};
  };
}
