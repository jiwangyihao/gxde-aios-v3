// Real, model-free calls through the pinned DSH native executor. Only the two synthetic task aliases leave the test.
import assert from 'node:assert/strict';
import { contextHome } from '../../../test/context-host.mjs';
import { startTaskHost, invokeTask } from './task-host.mjs';

const projection = (h, sessionId) => h.rpc('session/projections', {request:{sessionId}}).then(v => {
  assert.equal(v.kind, 'sequenced'); return v.values;
});
let phase = 'private-home';
async function prove() {
  const isolation = await contextHome(), names = new Map(), calls = {};
  let host, agent, modelRequests = 0, blocked = 0;
  async function boot(team) { host = await startTaskHost(isolation, {team}); }
  async function stop() { if (!host) return; const h=host; host=undefined; await h.close(); modelRequests+=h.stats.modelRequests; blocked+=h.network.blocked; }
  async function create() {
    const {ref} = await host.ctx.gxdeWorkspace.openDirectory(isolation.workspace);
    const {sessionId} = await host.rpc('session/create', {request:{workspaceId:ref.workspaceId}});
    return (await host.ctx.sessionController.resolveAgent(sessionId)).agent;
  }
  async function call(name, args) { calls[name]=(calls[name] ?? 0)+1; return invokeTask(agent,name,args); }
  async function read(name,args) {
    const outcome=await call(name,args); assert.ok(!outcome.isError && outcome.content.length===1);
    assert.equal(outcome.content[0].type,'text');
    const rendered=JSON.parse(outcome.content[0].text); assert.deepEqual(rendered,outcome.value); return rendered;
  }
  const get = id => read('team_task_get',{task_id:id});
  const list = async () => (await read('team_task_list',{ready:true})).tasks.map(row=>row.id);
  const update = (row,action) => read('team_task_update',{task_id:row.id,expected_revision:row.revision,action});
  const alias = id => { assert.ok(names.has(id), 'Unexpected task in private board'); return names.get(id); };
  const summary = row => ({id:alias(row.id),status:row.status,ready:row.ready,blockedBy:row.blockedBy.map(alias),
    revision:row.revision,owner:row.ownerName ?? null});
  let disabledCode;
  try {
    phase='default-profile'; await boot(false); agent=await create();
    const missing=await invokeTask(agent,'team_task_list',{});
    assert.ok(missing.isError && !Object.hasOwn(missing,'value'));
    disabledCode=missing.error.info?.code; assert.equal(disabledCode,'UNKNOWN_TOOL');
    assert.ok(!Object.hasOwn(await projection(host,agent.id),'agentTeam'));
    await stop();

    phase='opt-in'; await boot(true); agent=await create(); const sid=agent.id;
    const membership=host.ctx.agentTeams.membership(agent);
    assert.ok(membership.role==='lead' && membership.root===agent);
    phase='create-tasks';
    const a=await read('team_task_create',{subject:'Prepare sample',description:'Collect sample notes.'});
    const b=await read('team_task_create',{subject:'Review sample',description:'Review the prepared notes.',blocked_by:[a.id]});
    assert.ok(a.id && b.id && a.id!==b.id); names.set(a.id,'A'); names.set(b.id,'B');
    async function observe() {
      const A=await get(a.id), B=await get(b.id), ready=await list();
      const board=(await projection(host,sid)).agentTeam;
      assert.ok(!board.failure && board.members.length===1 && board.members[0].role==='lead');
      assert.deepEqual(board.tasks,[A,B]); return {a:summary(A),b:summary(B),ready:ready.map(alias)};
    }
    const before=await observe();
    assert.ok(before.a.ready && !before.b.ready && before.b.status==='pending'); assert.deepEqual(before.b.blockedBy,['A']);
    assert.deepEqual(before.ready,['A']);
    phase='plan-commands'; const modes=[];
    for (const [line,expected] of [['/plan',true],['/plan off',false]]) {
      const execution=await host.rpc('commands/execute',{agentId:sid,line,submittedAttachments:[]});
      assert.ok(execution?.result.kind==='success'); const values=await projection(host,sid);
      assert.equal(values.plan.active,expected); assert.equal(values.plan.pending,false); modes.push(values.plan.active);
      assert.deepEqual(await observe(),before,'Plan mode must not change task eligibility');
    }
    phase='blocked-claim';
    const denied=await call('team_task_update',{task_id:b.id,expected_revision:before.b.revision,action:'claim'});
    assert.ok(denied.isError && !Object.hasOwn(denied,'value')); assert.equal(denied.error.info?.code,'TEAM_TASK_BLOCKED');
    assert.deepEqual(await get(b.id),b); assert.deepEqual(await list(),[a.id]);
    phase='claim-prerequisite'; const activeA=await update(await get(a.id),'claim');
    const working=await observe(); assert.ok(activeA.status==='in_progress' && working.b.status==='pending' && !working.b.ready);
    assert.deepEqual(working.ready,[]);
    const stale=await call('team_task_update',{task_id:a.id,expected_revision:a.revision,action:'complete'});
    assert.ok(stale.isError && stale.error.info?.code==='TEAM_TASK_STALE_REVISION');
    assert.deepEqual(await get(a.id),activeA);
    phase='unlock'; await update(await get(a.id),'complete'); const unlocked=await observe();
    assert.ok(unlocked.a.status==='completed' && unlocked.b.status==='pending' && unlocked.b.ready);
    assert.equal(unlocked.b.revision,b.revision); assert.deepEqual(unlocked.b.blockedBy,['A']); assert.deepEqual(unlocked.ready,['B']);
    phase='claim-dependent'; const taken=await update(await get(b.id),'claim'); const after=await observe();
    assert.ok(taken.status==='in_progress' && taken.ownerName==='lead'); assert.deepEqual(after.ready,[]);
    const reader=await host.ctx.sessionPersistence.open(sid,'read');
    let journalWrites;
    try {
      const rows=(await reader.read()).events;
      const states=rows.filter(row=>row.type==='team/task').map(row=>row.data.task);
      assert.deepEqual(states.map(row=>[alias(row.id),row.status]),[['A','pending'],['B','pending'],['A','in_progress'],['A','completed'],['B','in_progress']]);
      assert.ok(states.filter(row=>row.id===b.id).every(row=>row.blockedBy.length===1 && row.blockedBy[0]===a.id));
      assert.deepEqual(rows.filter(row=>row.type==='plan/mode').map(row=>row.data.active),modes);
      assert.ok(!rows.some(row=>row.type==='turn/start'||row.type==='assistant/message'||row.type==='request/header'));
      journalWrites=states.length;
    } finally { await reader.close(); }
    const firstAgent=agent; await stop(); phase='cold-board'; await boot(true);
    agent=(await host.ctx.sessionController.resolveAgent(sid)).agent;
    assert.ok(agent!==firstAgent && agent.id===sid); const cold=await observe(); assert.deepEqual(cold,after);
    await stop(); assert.equal(modelRequests+blocked,0);
    return {runtime:process.version,profile:'@deepseek-ai/dsh-experimental-agent-team-profile@0.2.2-rc.1',
      defaultMissingCode:disabledCode,productionToolRenderingMatched:true,before,working,unlocked,after,coldReadMatches:true,
      plan:{observedActive:modes,changedTaskBoard:false,reviewDialogExercised:false},
      blockedClaim:denied.error.info.code,staleWrite:stale.error.info.code,journalWrites,calls,modelRequests,blockedNetworkOperations:blocked,
      scope:'One lead session; readiness permits a claim, not automatic execution'};
  } finally { await stop(); }
}
try { const proof=await prove(); console.log('GXDE_DEPENDENCIES '+JSON.stringify(proof)); }
catch(error){const line=/task-dependencies[.]mjs:(\d+):\d+/.exec(error?.stack ?? '')?.[1];
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+(line??'native')+'\n');process.exitCode=1;}
