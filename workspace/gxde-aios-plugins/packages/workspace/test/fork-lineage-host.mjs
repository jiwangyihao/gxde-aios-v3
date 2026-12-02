// The writer returns native caller receipts to the parent test only. Cold workers receive one ID, never an expected source.
import assert from 'node:assert/strict';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

let phase = 'private-profile';
async function main() {
  const [action, id, ...extra] = process.argv.slice(2);
  assert.ok((action === 'create' && !id || action === 'lookup' && !!id) && extra.length === 0);
  const root = await contextHome(action === 'create' ? 'restartable' : 'reopen');
  phase = 'boot';
  const host = await startContextHost({...root, patches: [{id:'llm-pi-ai', disabled:true}]});
  const {ctx, rpc} = host;
  let modelCalls = 0, receipt;
  ctx.on('llm/stream', (_request, next) => { modelCalls++; return next(); }, {prepend:true});
  try {
    if (action === 'create') {
      phase = 'sources';
      const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
      async function source() {
        const {sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId}});
        // Real user metadata gives an explicit boundary without a model, tool, or invented session event.
        const renamed = await rpc('session/rename', {request:{sessionId, title:'Shared synthetic fork title'}});
        assert.ok(Number.isSafeInteger(renamed.seq) && renamed.seq >= 0); return {sessionId, atSeq:renamed.seq};
      }
      const sources = [await source(), await source()];
      assert.notEqual(sources[0].sessionId, sources[1].sessionId);
      phase = 'ordinary-forks';
      const forks = await Promise.all(sources.map(async request => {
        const result = await rpc('session/fork', {request});
        assert.deepEqual(Object.keys(result), ['sessionId']);
        return {sourceSessionId:request.sessionId, childSessionId:result.sessionId};
      }));
      assert.equal(new Set(forks.flatMap(f => [f.sourceSessionId, f.childSessionId])).size,4);
      phase = 'non-http-control';
      const direct = await ctx.sessionController.fork(sources[0]);
      assert.ok(!forks.some(item => item.childSessionId === direct.sessionId));
      phase = 'failed-rpc';
      let failure;
      try { await rpc('session/fork', {request:{...sources[1], atSeq:sources[1].atSeq + 1000}}); }
      catch (error) { failure = error.code; }
      assert.equal(failure, 'session/fork-unavailable');
      // Flush only native Sessions. The test does not call the plugin's writer, drain, or lookup here.
      for (const sessionId of [...sources.map(r => r.sessionId), ...forks.map(r => r.childSessionId), direct.sessionId]) {
        const session = ctx.sessions.get(sessionId); assert.ok(session); await ctx.sessions.flush(session);
      }
      receipt = {nativeForks:forks, unobservedChild:direct.sessionId, failedCode:failure};
    } else {
      phase = 'cold-query';
      assert.ok(!ctx.sessions.get(id) && !ctx.agents.get(id), 'Cold lookup must not activate the requested Session');
      const plugin = await ctx.gxdeWorkspace.forkSource(id);
      const trace = await ctx.sessionQuery.traceSession(id);
      const observed = await ctx.sessionQuery.observeSession(id, {projectionMode:'none'});
      try {
        const h=observed.header;
        assert.ok(observed.source === 'prepared' && !trace.target.live && trace.target.persisted && h.id === id);
        assert.ok(!ctx.sessions.get(id) && !ctx.agents.get(id));
        receipt = {query:{sessionId:id}, plugin, native:{seeded:h.isSeeded, inheritedEventCount:observed.inheritedEventCount,
          parentSession:h.parentSession ?? null, hasParentField:Object.hasOwn(h, 'parentSession'), origin:h.origin ?? null,
          ancestors:trace.ancestors.map(a => a.header.id), root:trace.root?.header.id ?? null, complete:trace.complete,
          persisted:true, live:false}};
      } finally { observed[Symbol.dispose](); }
    }
    assert.equal(modelCalls, 0); assert.equal(host.network.blocked, 0);
    return {runtime:process.version, hostId:ctx.gxdeWorkspace.hostId, process:process.pid, modelCalls, ...receipt};
  } finally { await host.close(); }
}
try { const receipt = await main(); console.log('GXDE_FORK_SOURCE ' + JSON.stringify(receipt)); }
catch (error) {
  const line = /fork-lineage-host[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED ' + phase + '_' + (line ?? 'native') + '\n'); process.exitCode=1;
}
