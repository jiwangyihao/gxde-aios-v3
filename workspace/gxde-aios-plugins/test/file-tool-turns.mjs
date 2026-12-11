// Test-only caller of the installed DSH agent loop. Only the model's planned request is synthetic;
// no filesystem, tool handler, admission decision, display status or tool result is replaced.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { writeFile } from 'node:fs/promises';
import { join, sep } from 'node:path';
import { prepareProfile } from '@deepseek-ai/dsh/profile-boot';
import { localWorkspaceLayer } from '../scripts/local-profile.mjs';
import { LlmAdapter } from '@deepseek-ai/dsh-llm';
import { startContextHost } from './context-host.mjs';

const provider='gxde-owned-file-fixture', model='file-turn';
const permitted=new Set(['read','edit','write']);
class FileRequests extends LlmAdapter {
  plans=new Map();
  async resolveModel(route,id,signal){signal?.throwIfAborted();assert.equal(route,provider);assert.equal(id,model);
    return {provider:route,id,name:'Private file fixture',context:{contextWindow:131072},defaultMaxTokens:128};}
  async listModels(route){return [await this.resolveModel(route,model)];}
  async *stream(options){
    options.signal?.throwIfAborted();
    const p=this.plans.get(options.sessionId);assert.ok(p && !options.purpose && options.model===model && options.provider===provider);
    if(++p.requests===1){
      assert.ok(options.tools?.some(t=>t.name===p.name),'Tool not advertised in this actual session');
      assert.ok(options.messages.some(m=>m.role==='user' && m.source?.kind==='user' && m.source.rpcId===p.requestId));
      if(p.gate)await p.gate();options.signal?.throwIfAborted();
      const block={type:'tool-call',id:p.callId,name:p.name,arguments:JSON.stringify(p.args)};
      yield {type:'block-start',index:0,blockType:block.type};yield {type:'tool-call-delta',index:0,id:block.id,name:block.name,argumentsDelta:block.arguments};
      yield {type:'block-end',index:0,block};yield {type:'finish',reason:{kind:'tool-calls'}};
    }else{
      assert.equal(p.requests,2,'Unexpected extra step or retry');
      const received=options.messages.filter(m=>m.role==='tool' && m.toolCallId===p.callId);
      assert.equal(received.length,1);p.modelMessage=received[0];
      const text='End of the fixture turn.'; // Neutral on success and failure: never manufactures a success or error explanation.
      yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text};
      yield {type:'block-end',index:0,block:{type:'text',text}};yield {type:'finish',reason:{kind:'stop'}};
    }
  }
}

export async function openFileTurns(root, { patches = [], allowChild } = {}) {
  assert.equal(process.cwd(),root.home); assert.equal(process.env.DSH_HOME,join(root.home,'dsh'));
  const profile=prepareProfile('web'); assert.ok(profile.patchPath.startsWith(process.env.DSH_HOME+sep));
  if(!profile.patches.some(p=>p.insert?.some(r=>r.id==='gxde-plugin-workspace'))) {
    await writeFile(profile.patchPath,JSON.stringify([...profile.patches,...localWorkspaceLayer()]),{mode:0o600});
  }
  const host = await startContextHost({ ...root, allowChild,
    patches: [{ id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } }, ...patches] });
  const {ctx,rpc}=host;
  try{
    const adapter=new FileRequests();ctx.llm.registerAdapter([provider],adapter);
    const {workspace}=await rpc('workspace/create',{request:{path:root.workspace}}), workspaceId=workspace.workspaceId;
    async function create(title){
      const {sessionId:id}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
      await rpc('session/selectModel',{request:{sessionId:id,provider,model}});await rpc('session/rename',{request:{sessionId:id,title}});
      const {agent}=await ctx.sessionController.resolveAgent(id);assert.equal(agent.session.header.cwd,root.workspace);return {id,title};
    }
    async function events(id){const p=await rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});
      assert.equal(p.hasMore,false);return p.records.filter(r=>r.type==='event').map(r=>r.event);}
    async function turn(session,label,name,args,gate){
      assert.ok(permitted.has(name) && typeof label==='string' && !adapter.plans.has(session.id));
      const {cursor}=await rpc('session/state',{request:{sessionId:session.id}});
      const p={name,args,gate,requests:0,requestId:randomUUID(),callId:'call_'+randomUUID().replaceAll('-','')};
      const observations=[],results=[];
      const mine=e=>e?.callId===p.callId && e.agent?.id===session.id;
      const stopFs=ctx.on('fs/observed',(target,obs,actor)=>{if(mine(actor))observations.push({path:target.displayPath,...obs});});
      const stopTool=ctx.on('tools/result',(exec,result)=>{if(mine(exec))results.push(result);});
      adapter.plans.set(session.id,p);
      try{
        assert.ok((await rpc('session/prompt',{request:{sessionId:session.id,requestId:p.requestId,mode:'queue',content:[{type:'text',text:'File sample: '+label+'.'}]}})).accepted);
        const wait=await rpc('session/wait',{request:{sessionId:session.id,timeoutMs:6500}});assert.equal(wait.reason,'idle');
        const rows=(await events(session.id)).filter(e=>e.seq>cursor),cs=rows.filter(e=>e.type==='tool/call'),rs=rows.filter(e=>e.type==='tool/result');
        assert.equal(cs.length,1);assert.equal(rs.length,1);assert.equal(results.length,1);assert.equal(p.requests,2);
        const [call]=cs,[result]=rs,[execution]=results;const msg=result.data.message;
        assert.ok(call.data.callId===p.callId && call.data.name===name && msg.role==='tool' && msg.source.kind==='tool' && msg.toolCallId===p.callId);
        assert.deepEqual(JSON.parse(call.data.arguments),args);assert.deepEqual(result.sourceEventSeqs,[call.seq]);
        assert.deepEqual(msg,p.modelMessage);assert.equal(msg.isError===true,execution.isError);assert.deepEqual(msg.content,execution.content);
        assert.equal(rows.findLast(e=>e.type==='turn/end')?.data.reason.kind,'completed');assert.ok(!rows.some(e=>e.type==='approval/asked'));
        return {sessionId:session.id,requestId:p.requestId,call,result,modelMessage:p.modelMessage,execution,observations};
      }finally{adapter.plans.delete(session.id);await stopTool();await stopFs();}
    }
    return {...host,root,workspaceId,create,events,turn};
  }catch(e){await host.close();throw e;}
}
