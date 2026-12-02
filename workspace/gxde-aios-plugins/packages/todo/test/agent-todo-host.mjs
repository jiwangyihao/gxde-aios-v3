// Test-only closed-pipe driver: the Qt process owns the same private HOME and the actual desktop list.
import assert from 'node:assert/strict';
import { stat } from 'node:fs/promises';
import { createInterface } from 'node:readline';
import { contextHome } from '../../../test/context-host.mjs';
import { invokeTask, startTaskHost } from './task-host.mjs';

const emit = value => process.stdout.write('GXDE_AGENT_TODO ' + JSON.stringify(value) + '\n');
async function fileIdentity(path) {
  const s = await stat(path, {bigint: true}); return [String(s.dev), String(s.ino)];
}
let stage = 'prepare';
async function main() {
  assert.ok(!process.stdin.isTTY && !process.stdout.isTTY, 'A private pipe driver is required');
  const config = await contextHome();
  const input = createInterface({input: process.stdin, crlfDelay: Infinity});
  const commands = input[Symbol.asyncIterator]();
  let host;
  const expectCommand = async name => { const command = await commands.next(); assert.ok(!command.done && command.value === name); };
  try {
    host = await startTaskHost(config);
    const {ctx, rpc} = host;
    const {ref} = await ctx.gxdeWorkspace.openDirectory(config.workspace);
    const {sessionId} = await rpc('session/create', {request:{workspaceId:ref.workspaceId}});
    const {agent} = await ctx.sessionController.resolveAgent(sessionId);
    assert.ok(ctx.agents.get(sessionId) === agent && agent.status === 'idle' && !ctx.get('agentTeams'));
    const log = async () => {
      const page = await rpc('session/events', {request:{address:{kind:'session', sessionId}, maxMessages:64}});
      assert.ok(!page.hasMore); return page.records.map(row => row.event);
    };
    const todos = async () => {
      const view = await rpc('session/projections', {request:{sessionId}});
      assert.ok(view.kind === 'sequenced' && Object.hasOwn(view.values, 'todos')); return {todos:view.values.todos, asOfSeq:view.asOfSeq};
    };
    const initial = await todos(); assert.equal(initial.todos, null);
    const identity = Object.fromEntries(await Promise.all(Object.entries({home:config.home, dsh:process.env.DSH_HOME,
      data:process.env.XDG_DATA_HOME, net:'/proc/self/ns/net'}).map(async ([k,p]) => [k, await fileIdentity(p)])));
    emit({kind:'prepared', identity});
    const first = [{content:'Agent: prepare fixture', status:'in_progress'}, {content:'Agent: check fixture', status:'pending'}];
    const second = [{content:first[0].content, status:'completed'}, {content:first[1].content, status:'in_progress'}];
    let last = initial.asOfSeq, writes = 0;
    for (const [command, kind, desired] of [['write', 'written', first], ['update', 'updated', second]]) {
      stage = command; await expectCommand(command);
      const result = await invokeTask(agent, 'todo_write', {todos:desired});
      assert.equal(result.isError, false, 'The native internal todo tool refused the fixture');
      assert.deepEqual(result.value.todos, desired);
      const observed = await todos(), journal = await log(), events = journal.filter(row => row.type === 'todo/write');
      assert.deepEqual(observed.todos, result.value.todos); assert.ok(observed.asOfSeq > last);
      assert.equal(events.length, ++writes); assert.deepEqual(events.at(-1).data.todos, observed.todos);
      // The projection cursor covers all session events, not only todo/write.
      assert.ok(last < events.at(-1).seq && events.at(-1).seq <= observed.asOfSeq); last = observed.asOfSeq;
      // No fabricated model turn: the ownership is the real Session passed to the official executor.
      assert.ok(!journal.some(row => row.type === 'turn/start' || row.type === 'request/header' || row.type === 'assistant/message'));
      assert.ok(agent.status === 'idle' && host.stats.modelRequests === 0 && host.network.blocked === 0);
      emit({kind, todos:observed.todos, asOfSeq:last, counts:result.value.counts, durableWrites:writes});
    }
    stage = 'stop'; await expectCommand('stop');
    await ctx.sessions.flush(agent.session);
    const reader = await ctx.sessionPersistence.open(sessionId, 'read');
    try { assert.deepEqual((await reader.read()).events.filter(e => e.type === 'todo/write').map(e => e.data.todos), [first, second]); }
    finally { await reader.close(); }
    const finished = host; host = undefined; await finished.close();
    assert.equal(finished.stats.modelRequests + finished.network.blocked, 0);
    emit({kind:'closed', todoWrites:writes, modelRequests:finished.stats.modelRequests, blocked:finished.network.blocked,
      persistedReadback:true, tool:'todo_write', projection:'todos', nativePreset:'standard'});
  } finally { input.close(); await host?.close(); }
}
try { await main(); } catch (error) {
  const line = /agent-todo-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_TASK_CHECK_FAILED ' + stage + '_' + (line ?? 'native') + '\n'); process.exitCode = 1;
}
