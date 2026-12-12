// Real in-process DSH spawn, dispatch, cancellation, settlement and history. The model driver is a bounded fixture.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { channel } from 'node:diagnostics_channel';
import { mkdir, open, readFile, readlink, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
// In the installed case the only resolver is the distribution's validated runtime.
const installed = ['installed-cancel','installed-default'].includes(process.argv[2])
  ? await import('./local-child-installed.mjs') : null;
const resolveModule = installed?.resolveModule ?? (name => import.meta.resolve(name));
const { LlmAdapter } = await import(resolveModule('@deepseek-ai/dsh-llm'));
const { defineTool } = await import(resolveModule('@deepseek-ai/dsh-tools'));

const provider='f109-local-fixture', model='finite-input', parentPreset='f109-parent', childPreset='f109-child', readTool='read_owned_sample';
const digest=bytes=>createHash('sha256').update(bytes).digest('hex');
const receiptText=hash=>'Read-only sample SHA-256: '+hash;
const text=parts=>parts.filter(p=>p.type==='text').map(p=>p.text).join('\n');
const deferred=()=>Promise.withResolvers();
// The timeout is a failure guard, never evidence that an operation began, stopped or released anything.
function gate(promise, signal) {
  const life=signal?AbortSignal.any([signal,AbortSignal.timeout(6000)]):AbortSignal.timeout(6000);
  life.throwIfAborted();
  return new Promise((resolve,reject)=>{
    const abort=()=>{life.removeEventListener('abort',abort);reject(life.reason);};
    life.addEventListener('abort',abort,{once:true});
    promise.then(v=>{life.removeEventListener('abort',abort);resolve(v);},e=>{life.removeEventListener('abort',abort);reject(e);});
  });
}
function* call(name,id,args){
  const b={type:'tool-call',id,name,arguments:JSON.stringify(args)};
  yield {type:'block-start',index:0,blockType:b.type};yield {type:'tool-call-delta',index:0,id,name,argumentsDelta:b.arguments};
  yield {type:'block-end',index:0,block:b};yield {type:'finish',reason:{kind:'tool-calls'}};
}
function* reply(value){
  yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text:value};
  yield {type:'block-end',index:0,block:{type:'text',text:value}};yield {type:'finish',reason:{kind:'stop'}};
}
class Inputs extends LlmAdapter {
  owners=new Map(); children=new Map();
  async resolveModel(id,m){assert.equal(id,provider);assert.equal(m,model);return {provider:id,id:m,name:'Local fixture',context:{contextWindow:65536}};}
  async listModels(id){return [await this.resolveModel(id,model)];}
  async *stream(o){
    assert.equal(o.provider,provider);assert.equal(o.model,model);o.signal.throwIfAborted();
    const p=this.children.get(o.sessionId);
    if(p){
      assert.deepEqual((o.tools??[]).map(t=>t.name),[readTool]);
      assert.ok(!JSON.stringify(o.messages).includes(p.parentInput));
      if(!p.readRequested){p.readRequested=true;yield* call(readTool,p.readCall,{});return;}
      const result=o.messages.find(m=>m.role==='tool' && m.toolCallId===p.readCall);
      assert.ok(result && !result.isError);const received=text(result.content);assert.equal(received,p.expectedDigest);
      p.childReplies++;yield* reply(receiptText(received));return;
    }
    const owner=this.owners.get(o.sessionId);assert.ok(owner);
    const a=owner.current;
    if(a && !a.spawnRequested && o.messages.some(m=>m.role==='user' && m.source?.rpcId===a.requestId)){
      assert.ok(o.tools.some(t=>t.name==='spawn'));a.spawnRequested=true;
      yield* call('spawn',a.spawnCall,{description:a.label,prompt:'Read only the supplied local sample.',cwd:'child-data'});return;
    }
    if(a && !a.parentAtGate && o.messages.some(m=>m.role==='tool'&&m.toolCallId===a.spawnCall&&!m.isError)){
      a.parentAtGate=true;a.parentReady.resolve();await gate(a.releaseParent.promise,o.signal);
    }
    for(const [id,child]of this.children){
      if(child.owner!==owner)continue;
      const notice=o.messages.find(m=>m.role==='user' && m.source?.kind==='subagent-settled' && m.source.senderSessionId===id);
      if(notice)child.parentReadback=notice.id;
    }
    yield* reply('Local request acknowledged.');
  }
}
let stage='isolation';
async function verify(mode){
  let dev;
  if(!installed){
    assert.ok(mode==='normal'||mode==='cancel');assert.equal(process.pid,1);
    for(const n of ['pid','net'])assert.notEqual(await readlink('/proc/self/ns/'+n),process.env['F109_OUTER_'+n.toUpperCase()]);
    assert.equal(process.env.DISPLAY,undefined);assert.equal(process.env.WAYLAND_DISPLAY,undefined);
    assert.equal(process.env.DBUS_SESSION_BUS_ADDRESS,'unix:abstract=gxde-f109-private');
    dev=await import('../../../test/context-host.mjs');
  }
  const root=installed?installed.root:await dev.contextHome();
  const preset=resolveModule('@deepseek-ai/dsh-agent-preset'),engine=new Inputs();
  stage='boot';const patches=[
    {id:'llm-pi-ai',disabled:true},{id:'agent-default-model',config:{provider,model}},
    {insert:[...(installed?[]:[{id:'gxde-local-child-cancel',name:resolveModule('gxde-plugin-workspace/local-child-cancel')}]),
      {id:childPreset,name:preset,config:{id:childPreset,name:'Owned file only',plugins:[]}},
      {id:parentPreset,name:preset,config:{id:parentPreset,name:'Local delegation',plugins:[{id:'native-local-spawn',
        name:resolveModule('@deepseek-ai/dsh-tool-subagent'),config:{provider:'spawn',toolName:'spawn',agentPreset:childPreset,maxDepth:1}}]}}]},
  ];
  const host=installed?await installed.boot(patches):await dev.startContextHost({...root,patches});
  let exitCode=1;
  const {ctx}=host,peer=ctx.connection.createPeer({principal:{kind:'owner'}}),grants=[],starts=[],ends=[],disposals=[],notices=[];
  const owners=[];
  // The profile bootstrap is local. During the actual task even the human control calls use the native in-process gateway.
  const rpc=(namespace,method,args)=>ctx.typertGateway.invoke({namespace,method,args,peer,signal:AbortSignal.timeout(5000)});
  let httpRequests=0;const requests=channel('undici:request:create'),http=()=>{httpRequests++;};requests.subscribe(http);
  async function events(address){const page=await rpc('session','events',{request:{address,maxMessages:128}});assert.equal(page.hasMore,false);return page.records.filter(r=>r.type==='event').map(r=>r.event);}
  const parentAddress=parent=>({kind:'session',sessionId:parent.id});
  const childAddress=(parent,id)=>({kind:'subagent',parentSessionId:parent.id,childSessionId:id,mode:'continuable'});
  try{
    ctx.llm.registerAdapter([provider],engine);assert.equal(typeof ctx.subagents.getProvider('spawn')?.prepareContinuable,'function');
    for(const name of ['owner-a','owner-b']){
      const cwd=join(root.workspace,name),childDir=join(cwd,'child-data'),sample=join(childDir,'sample.txt');
      await mkdir(childDir,{mode:0o700,recursive:true});
      const input=Buffer.from(`Owned ${name} F109 sample\n`);
      await writeFile(sample,input,{flag:'wx',mode:0o600});
      const {workspace}=await rpc('workspace','create',{request:{path:cwd}});
      const {sessionId}=await rpc('session','create',{request:{workspaceId:workspace.workspaceId,agentPreset:parentPreset}});
      const {agent:parent}=await ctx.sessionController.resolveAgent(sessionId);
      assert.equal(parent.id,sessionId);assert.equal(parent.session.header.cwd,cwd);
      assert.deepEqual((await rpc('session','selectModel',{request:{sessionId,provider,model}})).selected,{provider,model});
      const title=`F109 ${name} ${randomUUID()}`;
      const named=await rpc('session','rename',{request:{sessionId,title}});assert.equal(named.title,title);
      const owner={name,parent,workspaceId:workspace.workspaceId,cwd,childDir,sample,input,expectedDigest:digest(input),title,titleSeq:named.seq};
      owners.push(owner);engine.owners.set(sessionId,owner);
      parent.ctx.on('subagent/start',info=>{
        const p=owner.current,child=ctx.agents.get(info.id);
        if(!p||!child||child.session.header.parentSession!==parent.id)return;
        p.child=child;p.runId=info.runId;engine.children.set(info.id,p);
        starts.push({id:info.id,runId:info.runId,provider:info.provider,local:info.local});p.order.push('subagent/start');
      });
      parent.ctx.on('subagent/end',info=>{
        const p=engine.children.get(info.id);if(!p||p.owner!==owner)return;
        ends.push({id:info.id,runId:info.runId,reason:info.stopReason});p.order.push('subagent/end');p.ended.resolve();
      });
      parent.ctx.on('agent/inbox/inserted',({agent,message})=>{
        if(agent===parent&&message.source.kind==='subagent-settled')notices.push({id:message.id,childId:message.source.senderSessionId});
      });
    }
    const [owner,neighbor]=owners;
    assert.notEqual(owner.parent.id,neighbor.parent.id);assert.notEqual(owner.workspaceId,neighbor.workspaceId);
    ctx.on('agent/created',({agent})=>{
      if(!engine.owners.has(agent.session.header.parentSession)||agent.session.header.agentPreset!==childPreset)return;
      agent.ctx.tools.restrict({allow:[]});
      agent.ctx.tools.register(defineTool({name:readTool,description:'Read the single fixed fixture file. No path or command input.',parameters:{},
        output:{schema:{type:'string'},render:(_args,value)=>[{type:'text',text:value}]},
        async execute(args,exec){
          const p=engine.children.get(agent.id);assert.ok(p);assert.deepEqual(args,{});assert.equal(exec.agent,agent);assert.equal(exec.callId,p.readCall);
          const {childDir,sample,expectedDigest}=p.owner;
          assert.equal(await ctx.workingDirectory.ensure(agent,exec.signal),childDir);assert.equal(++p.invocations,1);
          const fd=await open(sample,'r');p.file=fd;p.openFd=fd.fd;
          try{
            const raw=await fd.readFile();const hash=digest(raw);assert.equal(hash,expectedDigest);p.bytes=raw.length;
            p.signal=exec.signal;p.order.push('file-read');p.started.resolve();await gate(p.releaseFile.promise,exec.signal);
            exec.signal.throwIfAborted();p.fileSuccesses++;return hash;
          }finally{await fd.close();p.order.push('file-closed');p.closed.resolve();}
        }}));
    });
    ctx.on('agent/disposed',({agent})=>{const p=engine.children.get(agent.id);if(p){disposals.push(agent.id);p.order.push('agent/disposed');}});
    ctx.on('tools/result',(exec,result)=>{
      if(engine.owners.has(exec.agent?.id)&&exec.name==='spawn')grants.push({callId:exec.callId,id:result.value?.subagentId,isError:result.isError});
    });
    async function begin(owner,kind){
      const {parent,input,expectedDigest}=owner;
      const p={owner,kind,label:'inspect owned sample '+randomUUID(),parentInput:'Parent-only '+randomUUID(),requestId:randomUUID(),
        spawnCall:'spawn_'+randomUUID(),readCall:'read_'+randomUUID(),expectedDigest,started:deferred(),parentReady:deferred(),
        closed:deferred(),ended:deferred(),releaseFile:deferred(),releaseParent:deferred(),fileSuccesses:0,childReplies:0,invocations:0,order:[]};
      owner.current=p;stage=kind+'-start';
      const ack=await rpc('session','prompt',{request:{sessionId:parent.id,requestId:p.requestId,mode:'queue',content:[{type:'text',text:p.parentInput}]}});assert.equal(ack.accepted,true);
      await gate(Promise.all([p.started.promise,p.parentReady.promise]));stage=kind+'-live';
      const child=p.child,header=child.session.header;assert.notEqual(child.id,parent.id);
      assert.equal(header.origin,'subagent');assert.equal(header.parentSession,parent.id);assert.equal(header.delegationDepth,1);
      assert.equal(header.agentPreset,childPreset);assert.equal(header.isSeeded,false);assert.equal(header.cwd,owner.cwd);
      assert.equal(ctx.agents.get(child.id),child);assert.equal(child.status,'running');assert.equal(parent.status,'running');
      assert.equal(p.signal.aborted,false);assert.equal((await p.file.stat()).size,input.length);
      const initial=await events(childAddress(parent,child.id));const descriptor=initial.find(e=>e.type==='subagent/descriptor');
      assert.equal(descriptor?.data.provider,'spawn');assert.equal(descriptor.data.label,p.label);
      const readCall=initial.find(e=>e.type==='tool/call'&&e.data.callId===p.readCall);
      assert.ok(readCall);assert.ok(!initial.some(e=>e.type==='turn/end'));
      const spawn=grants.filter(g=>g.callId===p.spawnCall);assert.deepEqual(spawn,[{callId:p.spawnCall,id:child.id,isError:false}]);
      p.raw={promptAck:ack,descriptor,readCall,spawn:spawn[0]};
      return p;
    }
    async function finish(p){
      const {owner:{parent,expectedDigest,workspaceId,name,title,titleSeq},child,kind}=p;
      const cancelParent=kind==='cancel'||kind==='default';
      if(cancelParent){
        p.order.push('parent-cancel-request');
        p.raw.cancelAck=await rpc('session','cancel',{request:{sessionId:parent.id}});assert.equal(p.raw.cancelAck.accepted,true);
      }
      if(kind==='default'){
        // No opt-in: wait for a committed parent abort, not a timer, before releasing its child.
        await gate(parent.whenIdle());
        const log=await events(parentAddress(parent));
        const terminal=log.findLast(e=>e.type==='turn/end');
        assert.equal(terminal.data.reason.kind,'aborted');assert.equal(terminal.data.reason.reason.kind,'user');
        assert.equal(ctx.agents.get(child.id),child);assert.equal(child.status,'running');assert.equal(p.signal.aborted,false);
        assert.equal(ends.filter(e=>e.id===child.id).length,0);
        const size=(await p.file.stat()).size;assert.equal(size,p.owner.input.length);
        p.raw.withoutPropagation={parentTerminalSeq:terminal.seq,childStatus:child.status,signalAborted:p.signal.aborted,openBytes:size};
        p.order.push('still-live-after-parent-abort');
      }
      if(kind!=='cancel')p.releaseFile.resolve();
      await gate(Promise.all([p.closed.promise,p.ended.promise]));stage=kind+'-retired';
      let closedError;
      assert.equal(p.file.fd,-1);await assert.rejects(()=>p.file.stat(),err=>{closedError=err.code;return closedError==='EBADF';});
      assert.equal(ctx.agents.get(child.id),undefined);assert.equal(disposals.filter(id=>id===child.id).length,1);
      assert.equal(p.fileSuccesses,kind==='cancel'?0:1);assert.equal(p.childReplies,kind==='cancel'?0:1);
      assert.equal(p.signal.aborted,kind==='cancel');
      p.releaseFile.resolve();p.releaseParent.resolve(); // The late release cannot cause the cancelled file operation to succeed.
      await gate(parent.whenIdle());stage=kind+'-journal';
      const [childLog,parentLog]=await Promise.all([events(childAddress(parent,child.id)),events(parentAddress(parent))]);
      const terminal=childLog.filter(e=>e.type==='turn/end');assert.equal(terminal.length,1);const [end]=terminal;
      const subEnd=ends.filter(e=>e.id===child.id);assert.equal(subEnd.length,1);assert.equal(subEnd[0].runId,p.runId);
      const stop=kind==='cancel'?'aborted':'completed';assert.equal(end.data.reason.kind,stop);assert.equal(subEnd[0].reason,stop);
      if(kind==='cancel')assert.equal(end.data.reason.reason.kind,'parent');
      const user=parentLog.find(e=>e.type==='user/message'&&e.data.source?.rpcId===p.requestId);assert.ok(user);
      const turn=parentLog.findLast(e=>e.type==='turn/start'&&e.seq<user.seq).data.turn;
      const parentEnd=parentLog.find(e=>e.type==='turn/end'&&e.data.turn===turn);
      assert.equal(parentEnd.data.reason.kind,cancelParent?'aborted':'completed');
      if(cancelParent)assert.equal(parentEnd.data.reason.reason.kind,'user');
      const titleEvent=parentLog.find(e=>e.type==='session/title'&&e.seq===titleSeq);
      assert.equal(titleEvent?.data.title,title);
      const messages=parentLog.filter(e=>e.type==='user/message'&&e.data.source?.kind==='subagent-settled'&&e.data.source.senderSessionId===child.id);
      assert.equal(messages.length,1);assert.equal(messages[0].data.id,p.parentReadback);assert.equal(notices.filter(m=>m.childId===child.id).length,1);
      const delivered=text(messages[0].data.content);assert.equal(delivered.includes(receiptText(expectedDigest)),kind!=='cancel');
      const readResults=childLog.filter(e=>e.type==='tool/result'&&e.data.message.toolCallId===p.readCall);assert.equal(readResults.length,1);
      assert.equal(readResults[0].data.message.isError??false,kind==='cancel');
      if(kind!=='cancel') assert.equal(text(readResults[0].data.message.content),expectedDigest);
      assert.equal(ctx.agents.get(child.id),undefined); // Passive history access is not a new residency.
      const receipt={kind,owner:name,parentId:parent.id,parentTitle:title,childId:child.id,runId:p.runId,requestId:p.requestId,workspaceId,
        spawnCallId:p.spawnCall,readCallId:p.readCall,scope:{childCwd:'child-data',file:name+'/child-data/sample.txt',bytesRead:p.bytes,sha256:expectedDigest,tools:[readTool],parentOnlyInputAbsent:true},
        before:{childRunning:true,parentRunning:true,fdOpen:true,nativeReadCallPresent:true,childTerminalAbsent:true},order:p.order,
        parentTerminal:parentEnd.data.reason,childTerminal:end.data.reason,subagentEnd:subEnd[0],
        resource:{fdClosed:true,agentReleased:true,disposedEvents:1,readReturned:p.fileSuccesses},
        delivery:{childSuccessfulReply:p.childReplies,readResultIsError:readResults[0].data.message.isError??false,
          parentNoticeId:messages[0].data.id,parentNoticeSeq:messages[0].seq,modelSawNotice:true,successDigestDelivered:delivered.includes(receiptText(expectedDigest))}};
      if(installed)receipt.fileWitness={openFd:p.openFd,closedFd:p.file.fd,closedError,signalAborted:p.signal.aborted};
      receipt.journal={...p.raw,title:titleEvent,parentTerminal:parentEnd,childTerminal:end,readResult:readResults[0],settledNotice:messages[0]};
      return receipt;
    }
    const target=await begin(owner,mode),unrelated=await begin(neighbor,'neighbor');
    stage='cross-lineage';
    const crossed=[childAddress(owner.parent,unrelated.child.id),childAddress(neighbor.parent,target.child.id)],refusals=[];
    for(const address of crossed)await assert.rejects(()=>events(address),error=>{
      assert.equal(error.code,'subagent/unauthorized');refusals.push({address,code:error.code});return true;
    });
    const first=await finish(target);stage='neighbor-still-live';
    assert.equal(ctx.agents.get(unrelated.child.id),unrelated.child);
    assert.equal(unrelated.child.status,'running');assert.equal(neighbor.parent.status,'running');
    assert.equal(unrelated.signal.aborted,false);assert.equal((await unrelated.file.stat()).size,neighbor.input.length);
    const stillOpen=Buffer.alloc(neighbor.input.length);
    const {bytesRead}=await unrelated.file.read(stillOpen,0,stillOpen.length,0);
    assert.equal(bytesRead,stillOpen.length);assert.ok(stillOpen.equals(neighbor.input));
    const neighborLog=await events(childAddress(neighbor.parent,unrelated.child.id));
    assert.equal(neighborLog.filter(e=>e.type==='turn/end').length,0);
    assert.equal(ends.filter(e=>e.id===unrelated.child.id).length,0);
    const neighborDuring={id:unrelated.child.id,runId:unrelated.runId,childStatus:unrelated.child.status,parentStatus:neighbor.parent.status,
      signalAborted:unrelated.signal.aborted,fileBytes:(await unrelated.file.stat()).size,eventSequence:neighborLog.map(({seq,type})=>({seq,type}))};
    neighborDuring.openFd=unrelated.file.fd;neighborDuring.readSha256=digest(stillOpen);
    const neighborResult=await finish(unrelated),followup=await finish(await begin(owner,'followup'));stage='after-followup';
    assert.equal(new Set([first.childId,neighborResult.childId,followup.childId]).size,3);
    assert.equal(new Set([first.runId,neighborResult.runId,followup.runId]).size,3);
    const catalog=await ctx.subagents.listChildren(owner.parent.id),neighborCatalog=await ctx.subagents.listChildren(neighbor.parent.id);
    assert.deepEqual(new Set(catalog.map(c=>c.id)),new Set([first.childId,followup.childId]));
    assert.deepEqual(neighborCatalog.map(c=>c.id),[neighborResult.childId]);
    assert.equal(ctx.agents.get(first.childId),undefined);assert.equal(ctx.agents.get(followup.childId),undefined);
    const laterChild=await events(childAddress(owner.parent,first.childId)),laterParent=await events(parentAddress(owner.parent));
    const lateNotices=laterParent.filter(e=>e.type==='user/message'&&e.data.source?.kind==='subagent-settled'&&e.data.source.senderSessionId===first.childId);
    assert.equal(lateNotices.length,1);assert.equal(lateNotices[0].data.id,first.delivery.parentNoticeId);
    if(mode==='cancel'){
      assert.ok(!laterChild.some(e=>e.type==='turn/end'&&e.data.reason.kind==='completed'));
      assert.ok(!laterChild.some(e=>e.type==='assistant/message'&&text(e.data.message.content).includes(receiptText(owner.expectedDigest))));
      assert.equal(ends.filter(e=>e.id===first.childId&&e.reason==='completed').length,0);
    }
    assert.equal(starts.length,3);assert.equal(ends.length,3);assert.ok(starts.every(s=>s.local&&s.provider==='spawn'));
    for(const owner of owners)assert.ok((await readFile(owner.sample)).equals(owner.input));
    assert.equal(httpRequests,0);if(!installed)assert.equal(host.network.blocked,0);
    exitCode=mode==='default'?3:0;
    return {mode,installation:host.installation,runtime:{node:process.version,platform:process.platform,arch:process.arch,pid:process.pid,uid:process.getuid(),
      pidNamespace:await readlink('/proc/self/ns/pid'),netNamespace:await readlink('/proc/self/ns/net')},first,followup,neighbor:neighborResult,
      crossLineageRefusals:refusals,neighborAfterTarget:neighborDuring,starts,ends,disposals,afterFollowup:{firstNoticeStillUnique:true,firstStillReleased:true,
      firstCompletedEnds:ends.filter(e=>e.id===first.childId&&e.reason==='completed').length,
      catalogIds:catalog.map(c=>c.id),neighborCatalogIds:neighborCatalog.map(c=>c.id),sameHost:true,sameParent:true,inputUnchanged:true},duringTask:{httpRequests,blockedOperations:host.network?.blocked}};
  }finally{
    for(const owner of owners){owner.current?.releaseFile.resolve();owner.current?.releaseParent.resolve();}
    requests.unsubscribe(http);try{await peer.dispose();}finally{await host.close(exitCode);}
  }
}
try {console.log('GXDE_F109 '+JSON.stringify(await verify(installed?installed.mode:process.argv[2])));}
catch(error){
  const frame=String(error?.stack).match(/local-child-(installed|cancel-host)\.mjs:(\d+)/);
  process.stderr.write('F109_FAILED '+[stage,frame?.[1],frame?.[2],error?.syscall,error?.code].filter(Boolean).join('-').replace(/[^\w-]/g,'-')+'\n');
  process.exitCode=1;
}
