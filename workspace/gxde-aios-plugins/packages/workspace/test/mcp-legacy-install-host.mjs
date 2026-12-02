// F116/F117 only: real DSH installation, client, approval, session and tool execution.
// Both the fixed-text example and the model boundary run inside the test's private network namespace.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readlink} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';
import {startLegacySse,TEXT} from '../../../examples/mcp-text/server.mjs';
import {prepareInstall} from './mcp-explicit-install.mjs';

const toolName='mcp__gxde_text_legacy__describe', provider='mcp-local-text',model='tool-reader';
const ref=credentialRef('GXDE_MCP_FIXTURE'),secret=randomUUID();
const text=parts=>typeof parts==='string'?parts:parts.filter(p=>p.type==='text').map(p=>p.text).join('\n');
const bounded=async(promise,ms=5500)=>{let timer;try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Private operation deadline')),ms);})]);}finally{clearTimeout(timer);}};
let stage='setup',requestFailure;
function observations(){
  const entries=[],waiters=new Set();
  return {entries,observe(row){entries.push(row);for(const w of waiters)if(w.predicate(row))w.resolve(row);},
    async after(from,predicate){const match=entries.slice(from).find(predicate);if(match)return match;
      const pending=Promise.withResolvers(),w={predicate,resolve:pending.resolve};waiters.add(w);
      try{return await bounded(pending.promise);}finally{waiters.delete(w);}}
  };
}
async function modelReceiver(){
  let plan;const nonSse=[];
  const server=createServer((req,res)=>{void(async()=>{
    if(req.url==='/not-a-legacy-stream'){
      nonSse.push(req.method);res.writeHead(415,{'content-type':'text/plain'}).end('No legacy SSE transport at this endpoint.');return;
    }
    assert.equal(req.url,'/v1/chat/completions');assert.equal(req.method,'POST');assert.ok(req.headers.authorization==='Bearer '+secret && !req.headers.cookie);
    let size=0;const chunks=[];for await(const b of req){size+=b.length;assert.ok(size<=512*1024);chunks.push(b);}const body=JSON.parse(Buffer.concat(chunks,size));
    assert.equal(body.model,model);assert.equal(body.stream,true);const p=plan;
    res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-store'});
    const id='cmpl-'+randomUUID(),emit=(delta,finish_reason)=>res.write('data: '+JSON.stringify({id,object:'chat.completion.chunk',created:1700000000,model,choices:[{index:0,delta,finish_reason}]})+'\n\n');
    if(!p){emit({role:'assistant',content:'Local package operation observed.'},null);emit({},'stop');}
    else {
      assert.ok(body.messages.some(m=>m.role==='user' && text(m.content)===p.marker));assert.ok(++p.modelPosts<=2);
      if(p.modelPosts===1){
        const def=body.tools.find(t=>t.type==='function' && t.function.name===toolName);assert.ok(def?.function.parameters.properties.topic);
        emit({role:'assistant',tool_calls:[{index:0,id:p.callId,type:'function',function:{name:toolName,arguments:JSON.stringify(p.args)}}]},null);emit({},'tool_calls');
      }else{
        assert.notEqual(p.kind,'cancel');const results=body.messages.filter(m=>m.role==='tool' && m.tool_call_id===p.callId);
        assert.equal(results.length,1);p.readback=text(results[0].content);
        if(p.kind==='deny')assert.match(p.readback,/not sent: approval rejected/i);
        else if(p.kind==='withdraw')assert.match(p.readback,/not sent: approval cancelled/i);
        else assert.equal(p.readback,TEXT[p.args.topic]);
        emit({role:'assistant',content:p.reply},null);emit({},'stop');
      }
    }
    res.end('data: [DONE]\n\n');
  })().catch(err=>{requestFailure??=err;if(!res.headersSent)res.writeHead(400);res.end();});});
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
  return {origin,nonSse,select(next){plan=next;},close:()=>new Promise(r=>{server.close(r);server.closeAllConnections();})};
}
// Keep one native interaction client attached from delivery through its late reply.
async function withdrawPending(ctx,agentId,callId,prompt,disableEntry){
  const peer=ctx.connection.createPeer({principal:{kind:'owner'}}),lifetime=new AbortController();
  let frames;
  try{
    const stream=await ctx.typertGateway.wireStream.open('$events',{args:{}},{async *[Symbol.asyncIterator](){}},peer,lifetime.signal);
    frames=stream[Symbol.asyncIterator]();
    const receive=match=>bounded((async()=>{for(;;){const {done,value}=await frames.next();assert.equal(done,false);if(match(value))return value;}})());
    const {clientId}=await receive(frame=>frame.type==='ready');
    await prompt();
    const question=await receive(f=>f.type==='waterfall' && f.event==='approval/request' && f.agentId===agentId && f.request.callId===callId);
    assert.equal(question.request.toolName,toolName);
    const pending=()=>ctx.typertGateway.getPendingRemoteEvents().filter(e=>e.agentId===agentId && e.event==='approval/request').length;
    assert.equal(pending(),1);
    const disable=await disableEntry();
    const cancelled=await receive(f=>f.type==='cancel' && f.eventId===question.eventId);
    const pendingAfter=pending();assert.equal(pendingAfter,0);
    const method='$events/result',rpcId=randomUUID();
    const response=await ctx.connection.createSharedFetchHandler('/api').fetch(new Request('http://localhost/api/'+method,{
      method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({type:'client-request',method,rpcId,
        payload:{args:{clientId,eventId:question.eventId,outcome:{kind:'result',value:'allowed-once'}}}})}),peer);
    assert.equal(response.status,200);const reply=await response.json();
    // The native gateway acknowledges a well-formed stale reply; it does not grant it.
    assert.equal(reply.type,'server-response');assert.equal(reply.rpcId,rpcId);assert.equal(reply.result.ok,true);
    return {disable,eventId:question.eventId,cancelEventId:cancelled.eventId,pendingAfter,lateReplyAcknowledged:reply.result.ok};
  }finally{lifetime.abort();try{await frames?.return?.();}finally{await peer.dispose();}}
}

async function verify(){
  assert.equal(process.pid,1);for(const ns of ['net','pid'])assert.notEqual(await readlink('/proc/self/ns/'+ns),process.env['GXDE_OUTER_'+ns.toUpperCase()]);
  assert.equal(process.env.DISPLAY,undefined);assert.equal(process.env.WAYLAND_DISPLAY,undefined);
  assert.equal(process.env.DBUS_SESSION_BUS_ADDRESS,'unix:abstract=gxde-mcp-private');
  const root=await contextHome(),audit=observations();const server=await startLegacySse({observe:r=>audit.observe(r)});let modelServer,host;
  try{
    modelServer=await modelReceiver();const origin='http://127.0.0.1:'+server.port;
    const installation=await prepareInstall(root,{legacyUrl:origin+'/sse'});
    stage='boot';host=await startContextHost({...root,allowedOrigins:[origin,modelServer.origin],allowChild:installation.allowChild,patches:[...installation.patches,
      {id:'agent-default-model',config:{provider,model}},{id:'llm-pi-ai',config:{providers:{[provider]:{api:'openai-completions',baseURL:modelServer.origin+'/v1',apiKeyEnv:ref,
        models:[{id:model,input:['text'],contextWindow:131072,maxTokens:256}],timeoutMs:6000,retryPolicy:{mode:'normal',maxRetries:0}}}}}]});
    const {ctx,rpc,rpcFrame}=host;await ctx.credentials.set(ref,secret);
    const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:root.workspace}});
    const create=async()=>{const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});const {selected}=await rpc('session/selectModel',{request:{sessionId,provider,model}});
      assert.deepEqual(selected,{provider,model});return {agent:(await ctx.sessionController.resolveAgent(sessionId)).agent,sessionId,workspaceId};};
    const e={ctx,rpc,rpcFrame,bounded,create,mark:s=>{stage=s;}};const events=async id=>{const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});
      assert.ok(!page.hasMore);return page.records.filter(r=>r.type==='event').map(r=>r.event);};
    const installed=await installation.install(e);assert.equal(audit.entries.filter(v=>v.event==='legacy-http-contact').length,0);

    stage='unsupported-endpoint';const profile=prepareProfile('web');const mod=await import(pathToFileURL(join(profile.dir,'node_modules',installed.name,'legacy-sse.mjs')).href);
    const wrong=ctx.plugin(mod,{url:modelServer.origin+'/not-a-legacy-stream'});let diagnostic;
    try{await wrong;}catch(error){diagnostic=String(error.message);assert.match(diagnostic,/Legacy MCP SSE failed during .*no alternate transport/i);}finally{await wrong.dispose();}
    assert.ok(diagnostic);assert.deepEqual(modelServer.nonSse,['GET']);
    const select=async(method,args)=>{
      stage=(args.enabled?'enable-':'disable-')+(Object.hasOwn(args,'name')?'bundle':'entry');
      const frame=await rpcFrame(method,args);
      if(!frame.result.ok)throw Object.assign(new Error('Native activation RPC refused'),{code:frame.result.error?.code??'rpc-refused'});
      const {application,changed,enabled,error}=frame.result.value;
      if(application!=='applied')throw Object.assign(new Error('Native activation did not apply'),{code:error?.code??application});
      return {rpcId:frame.rpcId,method,application,changed,enabled};
    };
    stage='select';const bundleSelection=await select('pluginManager/setBundleEnabled',{name:installed.name,enabled:true});
    const bundle=(await ctx.pluginManager.listBundles()).find(b=>b.name===installed.name);const row=bundle.rows.find(v=>v.rowId==='gxde-mcp-text-legacy');assert.ok(row?.entryId);
    const s=await create(),tools=s.agent.ctx.tools;assert.equal(tools.get(toolName,s.agent),undefined);assert.equal(audit.entries.filter(v=>v.event==='legacy-http-contact').length,0);
    const enable=await select('pluginManager/setPluginEnabled',{id:row.entryId,enabled:true});assert.ok(tools.get(toolName,s.agent));
    const handshake=audit.entries.find(v=>v.event==='initialize'),endpoint=audit.entries.find(v=>v.event==='legacy-sse-endpoint');
    assert.ok(handshake && endpoint && audit.entries.some(v=>v.event==='tools-list'));assert.equal(handshake.connectionId,endpoint.connectionId);assert.equal(endpoint.pathname,'/messages');
    assert.equal(audit.entries.filter(v=>v.event==='legacy-sse-open').length,1);assert.ok(audit.entries.some(v=>v.event==='legacy-http-contact' && v.method==='GET' && v.pathname==='/sse'));
    const connectionId=handshake.connectionId;
    async function exercise(kind,topic,disableEntry){
      stage='tool-'+kind;const requestId=randomUUID(),p={kind,marker:'Private example '+requestId,reply:'Readback '+requestId,callId:'call_'+randomUUID().replaceAll('-',''),args:{topic,...kind==='cancel'?{delayMs:2000}:{}},modelPosts:0};
      modelServer.select(p);const start=audit.entries.length;
      const outcome=kind==='deny'?'rejected':kind==='withdraw'?'cancelled':'allowed-once';
      const answer=kind==='withdraw'?undefined:ctx.on('approval/request',(q,next)=>{if(q.agent!==s.agent || q.toolName!==toolName)return next();assert.equal(q.callId,p.callId);return Promise.resolve(outcome);},{prepend:true});
      try{
        const {cursor}=await rpc('session/state',{request:{sessionId:s.sessionId}});
        const prompt=async()=>assert.equal((await rpc('session/prompt',{request:{sessionId:s.sessionId,requestId,mode:'queue',content:[{type:'text',text:p.marker}]}})).accepted,true);
        const withdrawal=kind==='withdraw'?await withdrawPending(ctx,s.agent.id,p.callId,prompt,disableEntry):await prompt();
        if(kind==='cancel'){
          const begun=await audit.after(start,x=>x.event==='call-start');assert.equal(begun.connectionId,connectionId);
          await rpc('session/cancel',{request:{sessionId:s.sessionId}});
          await audit.after(start,x=>x.event==='call-aborted' && x.requestId===begun.requestId && x.reason==='protocol-cancel');
        }
        const wait=await rpc('session/wait',{request:{sessionId:s.sessionId,timeoutMs:5000}});if(requestFailure)throw requestFailure;assert.equal(wait.reason,'idle');
        const rows=(await events(s.sessionId)).filter(r=>r.seq>cursor),call=rows.find(r=>r.type==='tool/call' && r.data.callId===p.callId),
          result=rows.find(r=>r.type==='tool/result' && r.data.message.toolCallId===p.callId),user=rows.find(r=>r.type==='user/message' && r.data.source?.rpcId===requestId),end=rows.findLast(r=>r.type==='turn/end');
        const questions=rows.filter(r=>r.type==='approval/asked' && r.data.callId===p.callId && r.data.toolName===toolName);
        assert.equal(questions.length,1);const [ask]=questions,decisions=rows.filter(r=>r.type==='approval/decided' && r.data.id===ask.data.id);
        assert.equal(decisions.length,1);const [decision]=decisions;
        assert.ok(user && call && ask && decision && end);assert.equal(call.data.name,toolName);assert.deepEqual(JSON.parse(call.data.arguments),p.args);
        assert.equal(decision.data.outcome,outcome);assert.ok(user.seq<call.seq && call.seq<ask.seq && ask.seq<decision.seq && decision.seq<end.seq);
        const observed=audit.entries.slice(start),wireCalls=observed.filter(v=>v.event==='call-start');assert.equal(wireCalls.length,outcome==='allowed-once'?1:0);
        if(withdrawal){withdrawal.wirePosts=observed.filter(v=>v.event==='legacy-http-contact' && v.method==='POST').length;assert.equal(withdrawal.wirePosts,0);}
        const wireId=wireCalls[0]?.requestId??null;
        if(wireId!==null){assert.equal(wireCalls[0].connectionId,connectionId);assert.equal(wireCalls[0].topic,topic);assert.ok(observed.some(v=>v.event==='legacy-http-contact' && v.method==='POST' && v.pathname==='/messages'));}
        if(kind==='cancel'){
          assert.equal(end.data.reason.kind,'aborted');assert.equal(p.modelPosts,1);assert.ok(observed.some(v=>v.event==='cancel-notification' && v.connectionId===connectionId && v.requestId===wireId && v.matched));
          assert.ok(!observed.some(v=>v.event==='call-complete'&&v.requestId===wireId));
        }else{
          assert.equal(end.data.reason.kind,'completed');assert.equal(p.modelPosts,2);assert.ok(result);assert.deepEqual(result.sourceEventSeqs,[call.seq]);
          assert.equal(result.data.message.isError??false,outcome!=='allowed-once');assert.equal(text(result.data.message.content),p.readback);
          if(kind==='allow'){assert.equal(p.readback,TEXT[topic]);assert.ok(observed.some(v=>v.event==='legacy-sse-message' && v.connectionId===connectionId && v.requestId===wireId && v.kind==='result'));}
          const last=rows.findLast(r=>r.type==='assistant/message');assert.deepEqual(last.data.message.content,[{type:'text',text:p.reply}]);
        }
        return {kind,topic,sessionId:s.sessionId,requestId,toolName,callId:p.callId,sourceCallSeq:call.seq,approval:{id:ask.data.id,askedSeq:ask.seq,decidedSeq:decision.seq,outcome:decision.data.outcome},
          wireRequestId:wireId,connectionId,serverCalls:wireCalls.length,modelPosts:p.modelPosts,terminal:end.data.reason.kind,returnedText:kind==='allow'?p.readback:null,
          nativeResultSeq:result?.seq??null,replayedToModel:kind!=='cancel',cancelSeen:observed.some(v=>v.event==='cancel-notification'&&v.matched),toolBodyCompleted:observed.some(v=>v.event==='call-complete'),...withdrawal?{withdrawal}:{}};
      }finally{answer?.();modelServer.select(undefined);}
    }
    const denied=await exercise('deny','identity'),allowed=await exercise('allow','identity'),cancelled=await exercise('cancel','limits'),afterCancel=await exercise('allow','limits');
    const beforeClose=audit.entries.length;
    const withdrawn=await exercise('withdraw','identity',()=>select('pluginManager/setPluginEnabled',{id:row.entryId,enabled:false}));
    const disable=withdrawn.withdrawal.disable;
    await audit.after(beforeClose,v=>v.event==='legacy-sse-close'&&v.connectionId===connectionId);assert.equal(tools.get(toolName,s.agent),undefined);
    const deselect=await select('pluginManager/setBundleEnabled',{name:installed.name,enabled:false});const removed=await installation.remove(e);assert.equal(tools.get(toolName,s.agent),undefined);
    assert.equal(host.network.blocked,0);await server.close();assert.ok(audit.entries.some(v=>v.event==='legacy-http-close' && v.listening===false));
    const proof={runtime:{dsh:'0.2.2-rc.1',sdk:'2.2.0',node:process.version,pnpm:'10.28.2',isolatedHost:true,blockedOperations:host.network.blocked},
      F116:{transport:'legacy-http-sse',negotiatedVersion:handshake.protocolVersion,connectionId,endpoint:{method:endpoint.method,pathname:endpoint.pathname,sameOrigin:endpoint.sameOrigin},
        events:audit.entries,unsupported:{diagnostic,methods:modelServer.nonSse,registeredTool:false},cancelled,afterCancel,disable,connectionClosed:true,listenerClosed:true,
        limits:'Only the new legacy GET/SSE plus separate POST branch. No native stdio or Streamable HTTP retest, alternate transport fallback, external endpoints or authentication claims.'},
      F117:{installation:installed.observations,bundleSelection,enable,tool:{name:toolName,denied,allowed,withdrawn},deselect,removal:removed.observations,
        limits:'Explicit native install/remove with a local package and real offline pnpm. The fixture answers the actual Host approval service; not a human clicking a GUI, marketplace install, remote service, or multi-user grant.'}};
    const bytes=JSON.stringify(proof);assert.ok(!bytes.includes(secret)&&!bytes.includes(root.home)&&!bytes.includes('?sessionId='));return bytes;
  }finally{try{await host?.close();}finally{try{await modelServer?.close();}finally{await server.close();}}}
}
try{console.log('GXDE_LEGACY_MCP '+await verify());}
catch(error){const cause=requestFailure??error,loc=String(cause?.stack).match(/mcp-(?:legacy-install-host|explicit-install)\.mjs:(\d+)/);const tag=[stage,loc?.[1],String(cause?.code??'').replace(/[^\w-]/g,'-')].filter(Boolean).join('-');process.stderr.write('GXDE_MCP_FAILED '+tag.slice(0,90)+'\n');process.exitCode=1;}
