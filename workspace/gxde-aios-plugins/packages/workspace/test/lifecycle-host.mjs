import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';
import { bounded, KNOWN, LocalAdapter, localCompactionPreset, localReceiver, MODEL, SUMMARY, UNKNOWN } from '../../../test/context-loopback.mjs';
import { verifySessionHooks } from './lifecycle-session.mjs';
import { verifyToolHooks } from './lifecycle-tools.mjs';
import { verifyModelHooks, verifyApprovalHooks } from './lifecycle-model.mjs';
import { verifyCompactionHooks } from './lifecycle-compaction.mjs';

let phase='private-home';
async function prove(){
  const root=await contextHome(), receiver=await localReceiver(), preset='lifecycle-local'; let host;
  try {
    phase='host'; host=await startContextHost({...root,allowedOrigins:[receiver.origin],patches:[localCompactionPreset(preset),
      {id:'llm-pi-ai',disabled:true},{id:'agent-default-model',config:{provider:KNOWN,model:MODEL}}]});
    const {ctx,rpc}=host; ctx.llm.registerAdapter([KNOWN,UNKNOWN,SUMMARY],new LocalAdapter(receiver.origin));
    const {ref:{workspaceId}}=await ctx.gxdeWorkspace.openDirectory(root.workspace);
    const create=async selected=>{
      const {sessionId}=await rpc('session/create',{request:{workspaceId,...selected?{agentPreset:selected}:{}}});
      const {agent}=await ctx.sessionController.resolveAgent(sessionId);
      assert.equal(agent.id,sessionId); assert.equal(agent.session.header.cwd,root.workspace);
      if(selected){assert.equal(ctx.agentPresets.presetForSession(agent.session),selected);
        await rpc('session/selectModel',{request:{sessionId,provider:KNOWN,model:MODEL}});}
      return agent;
    };
    async function events(id){
      const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});
      assert.equal(page.hasMore,false);return page.records.filter(row=>row.type==='event').map(row=>row.event);
    }
    async function prompt(agent,text){
      const requestId=randomUUID(),sessionId=agent.id;
      const {cursor}=await rpc('session/state',{request:{sessionId}});
      const accepted=await rpc('session/prompt',{request:{sessionId,mode:'queue',requestId,content:[{type:'text',text}]}});
      assert.equal(accepted.accepted,true);await bounded(agent.whenIdle());
      const fresh=(await events(sessionId)).filter(e=>e.seq>cursor);
      assert.ok(fresh.some(e=>e.type==='turn/end'),'An idle driver is not a terminal business receipt');
      return {fresh,requestId};
    }
    const env={root,ctx,rpc,workspaceId,preset,create,events,prompt,receiver,mark:value=>{phase=value;}};
    const guard=await create(); const policy=async()=>(await rpc('session/projections',{request:{sessionId:guard.id}})).values.permissions.currentValue;
    const before=await policy(); phase='session'; const session=await verifySessionHooks(env);
    phase='tool';const tools=await verifyToolHooks(env); assert.equal(receiver.calls.length,0);
    phase='model';const model=await verifyModelHooks(env);phase='approval';const approval=await verifyApprovalHooks(env);
    phase='compaction';const compaction=await verifyCompactionHooks(env);
    const after=await policy();assert.equal(after,before);assert.equal(before,'workspace-write');
    assert.equal(receiver.failure,false);assert.equal(host.network.blocked,0);
    return {dsh:'0.2.2-rc.1',node:process.version,profile:'web',hostId:ctx.gxdeWorkspace.hostId,session,model,tools,approval,compaction,
      transport:{loopbackOnly:true,ordinary:receiver.count(KNOWN),summaries:receiver.count(SUMMARY),blockedOperations:host.network.blocked},permissions:{before,after},
      boundaries:{start:'Session store entry is separate from agent source; tested fresh startup only.',end:'Disposal is live detachment, not a reason-coded legacy exit/logout.',
        model:'One waterfall per model request; stream chunks are not provider GenerateContentResponse objects. A committed message is not one callback per chunk.',
        selection:'Per-tool admission at step preparation; not a global BeforeToolSelection API for replacing Gemini toolConfig.',
        notification:'Observed the approval request/decision, not an OS notification or an authorization grant.',
        compression:'Post-commit transaction observations, not a pre-threshold/veto hook. The summary-error recovery waterfall is separate.',
        timeout:'Caller cancellation and test watchdogs are not an automatic per-hook deadline. No claim of legacy command hooks, JSON schema or per-hook timeout parity.'}};
  }finally{try{await host?.close();}finally{await receiver.close();}}
}
try{console.log('GXDE_LIFECYCLE '+JSON.stringify(await prove()));}
catch(error){
  const loc=/(lifecycle-(?:session|model|tools|compaction|host))[.]mjs:(\d+):\d+/.exec(error?.stack??'');
  const source=loc?loc[1].slice(10)+'_'+loc[2]:'native';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+source+'\n');process.exitCode=1;
}
