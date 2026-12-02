// A real standard DSH session consumes HTTP SSE. No LLM adapter, tool handler, session event, or permission is replaced.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {setImmediate as yieldToIO} from 'node:timers/promises';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {expandAssistantStream} from '@deepseek-ai/dsh-llm';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const route={provider:'owned-openai-compatible',model:'paper-catalog'}, ref='GXDE_F062_FIXTURE', apiKey=randomUUID();
const filename='目录-甲.txt', visible='Private second line '+randomUUID(), hidden=['First line '+randomUUID(),'Last line '+randomUUID()];
const pieces=['{"file_path":"','目录-','甲.txt","offset":2,','"limit":1}'];
const flat=content=>typeof content==='string'?content:content.filter(b=>b.type==='text').map(b=>b.text).join('');
const httpErrors={badRequest:[400,'INVALID_REQUEST'],unauthorized:[401,'AUTH'],rateLimited:[429,'RATE_LIMIT'],unavailable:[503,'SERVER']};
const streamErrors={malformed:'MALFORMED_RESPONSE',earlyEof:'TRANSPORT'};
let host,active,phase='home';const requests=[],cases={};
const serverFailure=Promise.withResolvers();serverFailure.promise.catch(()=>{});
function bounded(p,label){let timer;return Promise.race([p,serverFailure.promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Timeout: '+label)),4500);})]).finally(()=>clearTimeout(timer));}
const sse=(delta,finish_reason)=>'data: '+JSON.stringify({id:'owned-completion',object:'chat.completion.chunk',created:1700000000,model:route.model,choices:[{index:0,delta,finish_reason}]})+'\n\n';
const server=createServer((req,res)=>{void(async()=>{
  const p=active;assert.ok(p && req.method==='POST' && req.url==='/v1/chat/completions');assert.ok(req.headers.authorization==='Bearer '+apiKey && !req.headers.cookie);
  let size=0;const data=[];for await(const buf of req){size+=buf.length;assert.ok(size<=256*1024);data.push(buf);}const body=JSON.parse(Buffer.concat(data,size));
  assert.equal(body.model,route.model);assert.equal(body.stream,true);assert.ok(body.messages.some(m=>m.role==='user' && flat(m.content)===p.marker));
  const def=body.tools.find(t=>t.type==='function' && t.function?.name==='read');assert.ok(def?.function.parameters.properties.file_path);
  const r={requestId:p.requestId,sessionId:p.sessionId,path:req.url,method:req.method,model:body.model,stream:body.stream,authenticated:true,
    step:++p.requests,tool:{type:def.type,name:def.function.name,parameters:def.function.parameters},sent:[]};requests.push(r);
  if(r.step===2){
    assert.equal(p.label,'success');const prior=body.messages.flatMap(m=>m.role==='assistant'?(m.tool_calls??[]):[]).filter(c=>c.id===p.callId);
    const results=body.messages.filter(m=>m.role==='tool' && m.tool_call_id===p.callId);assert.equal(prior.length,1);assert.equal(results.length,1);
    assert.equal(prior[0].type,'function');assert.equal(prior[0].function.name,'read');assert.deepEqual(JSON.parse(prior[0].function.arguments),JSON.parse(pieces.join('')));
    const text=flat(results[0].content);assert.ok(text.includes('2: '+visible));for(const h of hidden)assert.ok(!text.includes(h));
    r.requestedCall=prior[0];r.toolMessage=results[0];r.http=200;
    res.writeHead(200,{'content-type':'text/event-stream'});for(const part of ['Notebook ','received.']){r.sent.push({content:part});res.write(sse({content:part},null));}
    r.sent.push({finish_reason:'stop'});res.end(sse({},'stop')+'data: [DONE]\n\n');return;
  }
  assert.equal(r.step,1);assert.ok(!body.messages.some(m=>m.role==='tool'));assert.ok(!JSON.stringify(body.messages).includes(visible));
  if(Object.hasOwn(httpErrors,p.label)){const [status]=httpErrors[p.label];r.http=status;
    res.writeHead(status,{'content-type':'application/json'}).end(JSON.stringify({error:{message:'Test directory temporarily declined this model request',type:'fixture_refusal'}}));return;}
  r.http=200;res.writeHead(200,{'content-type':'text/event-stream'});res.on('close',()=>{p.socketClosed.resolve(!res.writableEnded);});
  async function argument(fragment,first=false){const call={index:0,...(first?{id:p.callId,type:'function'}:{}),function:{...(first?{name:'read'}:{}),arguments:fragment}};
    r.sent.push({tool_calls:[call]});const raw=Buffer.from(sse({...(first?{role:'assistant'}:{}),tool_calls:[call]},null));
    // A UTF-8 code point straddles two socket writes; SSE events also carry distinct argument fragments.
    const at=raw.indexOf(Buffer.from('目'));if(at>=0){res.write(raw.subarray(0,at+1));await yieldToIO();r.splitUtf8=true;res.write(raw.subarray(at+1));}else res.write(raw);}
  await argument(pieces[0],true);await bounded(p.releasePrefix.promise,'prefix gate');
  if(p.label==='cancelled')return; // Only the caller closes this unfinished response.
  if(p.label==='earlyEof'){r.eofWithoutFinish=true;res.end();return;}
  if(p.label==='malformed'){await argument('broken" invalid}');r.sent.push({finish_reason:'tool_calls'});res.end(sse({},'tool_calls')+'data: [DONE]\n\n');return;}
  if(p.label==='length'){r.sent.push({finish_reason:'length'});res.end(sse({},'length')+'data: [DONE]\n\n');return;}
  assert.equal(p.label,'success');for(const part of pieces.slice(1))await argument(part);
  await bounded(p.releaseFinish.promise,'finish gate');r.sent.push({finish_reason:'tool_calls'});res.end(sse({},'tool_calls')+'data: [DONE]\n\n');
})().catch(e=>{serverFailure.reject(e);if(!res.headersSent)res.writeHead(400);res.end();});});

async function main(){
  const root=await contextHome();await writeFile(join(root.workspace,filename),[hidden[0],visible,hidden[1]].join('\n'),{flag:'wx',mode:0o600});
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
  try{
    phase='boot';host=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'agent-default-model',config:route},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:join(root.home,'owned-accounts.json')}}]},
      {id:'llm-pi-ai',config:{providers:{[route.provider]:{api:'openai-completions',baseURL:origin+'/v1',apiKeyEnv:ref,compat:{supportsFinishReason:true},
        retryPolicy:{mode:'normal',maxRetries:0},timeoutMs:9500,models:[{id:route.model,input:['text'],contextWindow:65536,maxTokens:512}]}}}}]});
    const {ctx,rpc}=host,cost=ctx.gxdeAccountCost;assert.ok(cost);await ctx.credentials.set(credentialRef(ref),apiKey);
    cost.saveAccount({id:'paper-account',name:'Owned compatible account',providerId:'local',protocol:'openai',nativeProvider:route.provider,baseUrl:origin+'/v1',credentialRef:ref,models:[{id:route.model}]});
    const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:root.workspace}});
    async function log(id){const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});assert.ok(!page.hasMore);return page.records.filter(r=>r.type==='event').map(r=>r.event);}
    const belongs=(p,e)=>p && e.agent?.id===p.sessionId && e.callId===p.callId && e.name==='read';
    const off=[ctx.on('agent/assistant-stream',({agent,frame})=>{
      const p=active;if(!p || agent.id!==p.sessionId || frame.type!=='chunk')return;const c=frame.chunk;
      if(c.type==='tool-call-delta' && c.argumentsDelta){p.deltas.push({attemptId:frame.attemptId,index:frame.index,id:c.id,name:c.name,argumentsDelta:c.argumentsDelta});
        const text=p.deltas.map(d=>d.argumentsDelta).join('');if(text===pieces[0])p.first.resolve();if(text===pieces.join(''))p.complete.resolve();}
    }),ctx.on('tools/execute',(e,next)=>{if(belongs(active,e))active.exec.push({callId:e.callId,name:e.name,args:e.args});return next();}),
    ctx.on('fs/observed',(target,observation,actor)=>{if(belongs(active,actor))active.reads.push({callId:actor.callId,path:target.displayPath,kind:observation.kind});}),
    ctx.on('tools/result',(e,result)=>{if(belongs(active,e))active.outcomes.push(result);})];
    try{
      for(const label of ['success',...Object.keys(httpErrors),'malformed','earlyEof','length','cancelled']){
        phase=label;const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});const scope={hostId:cost.hostId,workspaceId,sessionId};
        cost.saveRoute(scope,'paper-account',route.model);assert.deepEqual((await cost.applyRoute(scope)).selected,route);
        const {agent}=await ctx.sessionController.resolveAgent(sessionId);assert.equal(agent.session.header.cwd,root.workspace);assert.equal(agent.ctx.tools.get('read',agent)?.name,'read');
        const requestId=randomUUID(),callId='call_'+randomUUID().replaceAll('-',''),marker='Private stream '+requestId;
        const p=active={label,requestId,sessionId,callId,marker,requests:0,deltas:[],exec:[],reads:[],outcomes:[],gates:[],
          first:Promise.withResolvers(),complete:Promise.withResolvers(),releasePrefix:Promise.withResolvers(),releaseFinish:Promise.withResolvers(),socketClosed:Promise.withResolvers()};
        const {cursor}=await rpc('session/state',{request:{sessionId}});const reqStart=requests.length;
        assert.ok((await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}})).accepted);
        const snapshot=async name=>{const rows=(await log(sessionId)).filter(e=>e.seq>cursor);
          const gate={name,observed:p.deltas.map(d=>d.argumentsDelta).join(''),running:(await rpc('session/state',{request:{sessionId}})).running,
            dispatches:p.exec.length,reads:p.reads.length,durableCalls:rows.filter(e=>e.type==='tool/call').length,results:p.outcomes.length};p.gates.push(gate);
          assert.ok(gate.running);assert.deepEqual([gate.dispatches,gate.reads,gate.durableCalls,gate.results],[0,0,0,0]);};
        if(!Object.hasOwn(httpErrors,label)){
          await bounded(p.first.promise,'first host delta');await snapshot('partial-arguments');
          if(label==='cancelled'){await rpc('session/cancel',{request:{sessionId}});assert.equal(await bounded(p.socketClosed.promise,'disconnect'),true);}
          p.releasePrefix.resolve();
          if(label==='success'){await bounded(p.complete.promise,'complete JSON');await snapshot('complete-arguments-before-finish');p.releaseFinish.resolve();}
        }
        const wait=await bounded(rpc('session/wait',{request:{sessionId,timeoutMs:4000}}),'idle');assert.equal(wait.reason,'idle');
        const rows=(await log(sessionId)).filter(e=>e.seq>cursor),calls=rows.filter(e=>e.type==='tool/call'),results=rows.filter(e=>e.type==='tool/result');
        const end=rows.findLast(e=>e.type==='turn/end'),user=rows.find(e=>e.type==='user/message' && e.data.source?.rpcId===requestId);assert.ok(user && end && user.seq<end.seq);
        const settlement=rows.filter(e=>e.type==='assistant/attempt'||e.type==='assistant/message').map(e=>({seq:e.seq,type:e.type,step:e.data.step,
          chunks:expandAssistantStream(e.data.stream).map(({chunk:c})=>c.type==='finish'?{type:c.type,reason:c.reason}:c),content:e.data.message?.content}));
        const endReason=end.data.reason;
        if(label==='success'){
          assert.equal(endReason.kind,'completed');assert.equal(p.requests,2);assert.equal(calls.length,1);assert.equal(results.length,1);
          assert.deepEqual(p.deltas.map(d=>d.argumentsDelta),pieces);const [call]=calls,[result]=results,[out]=p.outcomes;
          assert.equal(call.data.name,'read');assert.equal(call.data.callId,callId);assert.deepEqual(JSON.parse(call.data.arguments),JSON.parse(pieces.join('')));
          assert.deepEqual(settlement.flatMap(e=>e.chunks.filter(c=>c.type==='tool-call-delta' && c.argumentsDelta).map(c=>c.argumentsDelta)),pieces);
          assert.deepEqual(settlement.flatMap(e=>e.chunks.filter(c=>c.type==='finish').map(c=>c.reason.kind)),['tool-calls','stop']);
          assert.deepEqual(result.sourceEventSeqs,[call.seq]);assert.equal(result.data.message.toolCallId,callId);assert.equal(result.data.message.role,'tool');
          assert.equal(p.exec.length,1);assert.equal(p.reads.length,1);assert.equal(p.outcomes.length,1);assert.equal(out.isError,false);
          assert.equal(out.value.path,join(root.workspace,filename));assert.deepEqual(out.value.lines,[{number:2,text:visible}]);
          assert.equal(flat(requests.at(-1).toolMessage.content),flat(result.data.message.content));assert.deepEqual(result.data.message.content,out.content);
          assert.deepEqual(settlement.at(-1).content,[{type:'text',text:'Notebook received.'}]);assert.ok(requests[reqStart].splitUtf8);
        }else{
          assert.equal(p.requests,1);
          assert.deepEqual({dispatches:p.exec.length,reads:p.reads.length,outcomes:p.outcomes.length,calls:calls.length,results:results.length},
            {dispatches:0,reads:0,outcomes:0,calls:0,results:0});
          const kind=label==='cancelled'?'aborted':label==='length'?'max-tokens':'error';
          if(endReason.kind!==kind){phase=label+'-ended-'+endReason.kind;assert.fail('Wrong terminal state');}
          if(kind==='error'){const code=httpErrors[label]?.[1]??streamErrors[label];if(endReason.error?.code!==code){phase=label+'-'+String(endReason.error?.code);assert.fail('Wrong mapped error');}}
        }
        cases[label]={sessionId,requestId,callId,route:cost.getRoute(scope),gates:p.gates,deltas:p.deltas,exec:p.exec,reads:p.reads,outcomes:p.outcomes,
          requests:requests.slice(reqStart),calls,results,settlement,terminal:{seq:end.seq,reason:endReason},...(label==='cancelled'?{receiverDisconnected:true}:{})};active=undefined;
      }
      assert.equal(host.network.blocked,0);return {dsh:'0.2.2-rc.1',node:process.version,protocol:'openai-completions',filename,expectedLine:visible,pieces,cases,blockedOperations:host.network.blocked,
        limits:'One installed compatible chat/completions route, real native read tool and a controlled SSE sender. No public vendor, Responses API, embeddings, or Qt rendering.'};
    }finally{active?.releasePrefix.resolve();active?.releaseFinish.resolve();for(const dispose of off)dispose();}
  }finally{try{await host?.close();}finally{if(server.listening)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{console.log('GXDE_COMPATIBLE_STREAM '+JSON.stringify(await main()));}
catch(e){const line=String(e?.stack).match(/compatible-stream-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'').slice(0,12)+'\n');process.exitCode=1;}
