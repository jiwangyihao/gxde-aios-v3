// The receiver supplies only Anthropic Messages SSE. DSH owns the account route, session, parser and read tool.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {expandAssistantStream} from '@deepseek-ai/dsh-llm';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';

const route={provider:'owned-messages',model:'paper-messages'},account='messages-account';
const secret=randomUUID(),ref='GXDE_F063_FIXTURE',requestId=randomUUID(),marker='Messages sample '+requestId;
const note='受测的第二行 '+randomUUID(),reason=['检查两个','独立的纸本。'],signature=['fixture-signature-',randomUUID()],intro='我会查阅纸本。',answer='纸本查阅结束。';
const reads=['paper.txt','absent.txt'].map((file_path,i)=>({id:'toolu_'+randomUUID().replaceAll('-',''),name:'read',input:{file_path,offset:i===0?2:1,limit:1}}));
const text=content=>typeof content==='string'?content:content.filter(b=>b.type==='text').map(b=>b.text).join('\n');
const requests=[],sent=[];let phase='setup',receiverError,host;
function events(step){
  const out=[],event=(type,fields={})=>out.push({type,...fields});
  const block=(index,initial,deltas)=>{event('content_block_start',{index,content_block:initial});for(const delta of deltas)event('content_block_delta',{index,delta});event('content_block_stop',{index});};
  event('message_start',{message:{id:'msg_paper_'+step,type:'message',role:'assistant',model:route.model,content:[],stop_reason:null,stop_sequence:null,usage:{input_tokens:16,output_tokens:0}}});
  if(step===1){
    block(0,{type:'thinking',thinking:''},[...reason.map(thinking=>({type:'thinking_delta',thinking})),...signature.map(v=>({type:'signature_delta',signature:v}))]);
    block(1,{type:'text',text:''},[{type:'text_delta',text:intro}]);
    reads.forEach(({id,name,input},i)=>{const pieces=['{"file_path":',JSON.stringify(input.file_path),',"offset":'+input.offset+',"limit":1}'];
      block(2+i,{type:'tool_use',id,name,input:{}},pieces.map(partial_json=>({type:'input_json_delta',partial_json})));});
  }else block(0,{type:'text',text:''},[{type:'text_delta',text:answer}]);
  event('message_delta',{delta:{stop_reason:step===1?'tool_use':'end_turn',stop_sequence:null},usage:{output_tokens:12}});event('message_stop');return out;
}
const server=createServer((req,res)=>{void(async()=>{
  const path=new URL(req.url,'http://127.0.0.1').pathname;
  assert.ok(req.method==='POST' && path==='/v1/messages');assert.ok(req.headers['x-api-key']===secret && !req.headers.authorization && !req.headers.cookie);
  assert.equal(req.headers['anthropic-version'],'2023-06-01');const chunks=[];let size=0;
  for await(const b of req){size+=b.length;assert.ok(size<=256*1024);chunks.push(b);}const body=JSON.parse(Buffer.concat(chunks,size));
  const step=requests.length+1;assert.ok(step<=2);assert.equal(body.model,route.model);assert.equal(body.stream,true);assert.equal(body.thinking?.type,'enabled');
  assert.ok(body.messages.some(m=>m.role==='user' && text(m.content)===marker));const tool=body.tools.find(t=>t.name==='read');assert.ok(tool?.input_schema?.properties.file_path);
  const assistantIndex=body.messages.findIndex(m=>m.role==='assistant' && Array.isArray(m.content) && m.content.some(b=>b.type==='tool_use'));
  const record={method:req.method,path,version:req.headers['anthropic-version'],authenticated:true,model:body.model,stream:body.stream,thinking:body.thinking,tool:{name:tool.name,input_schema:tool.input_schema}};
  if(step===1){assert.equal(assistantIndex,-1);assert.ok(!body.messages.some(m=>Array.isArray(m.content) && m.content.some(b=>b.type==='tool_result')));}
  else{
    assert.notEqual(assistantIndex,-1);const assistant=body.messages[assistantIndex],user=body.messages[assistantIndex+1];assert.equal(user?.role,'user');
    assert.deepEqual(assistant.content,[{type:'thinking',thinking:reason.join(''),signature:signature.join('')},{type:'text',text:intro},...reads.map(r=>({type:'tool_use',...r}))]);
    assert.deepEqual(user.content.map(b=>b.type),['tool_result','tool_result']);assert.equal(new Set(user.content.map(b=>b.tool_use_id)).size,2);
    for(const [i,call]of reads.entries()){const block=user.content.find(b=>b.tool_use_id===call.id);assert.ok(block);assert.equal(block.is_error,i===1);
      assert.equal(text(block.content).includes(note),i===0);if(i===1)assert.ok(text(block.content).length>0);}
    record.assistant=assistant;record.user=user;
  }
  requests.push(record);const stream=events(step);sent.push(stream);res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
  for(const e of stream)res.write('event: '+e.type+'\ndata: '+JSON.stringify(e)+'\n\n');res.end();
})().catch(error=>{receiverError??=error;if(!res.headersSent)res.writeHead(400,{'content-type':'application/json'});res.end('{"type":"error","error":{"type":"invalid_request_error","message":"Fixture refused request"}}');});});

async function main(){
  const root=await contextHome();await writeFile(join(root.workspace,reads[0].input.file_path),'not requested\n'+note+'\nnot requested either',{flag:'wx',mode:0o600});
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
  try{
    phase='boot';host=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'agent-default-model',config:route},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:join(root.home,'accounts.json')}}]},
      {id:'llm-pi-ai',config:{providers:{[route.provider]:{api:'anthropic-messages',baseURL:origin,apiKeyEnv:ref,retryPolicy:{mode:'normal',maxRetries:0},timeoutMs:8000,
        models:[{id:route.model,input:['text'],contextWindow:65536,maxTokens:8192,reasoningEfforts:{off:null,low:'low'}}]}}}}]});
    const {ctx,rpc}=host,cost=ctx.gxdeAccountCost;await ctx.credentials.set(credentialRef(ref),secret);
    cost.saveAccount({id:account,name:'Private Messages account',providerId:'local',protocol:'anthropic',nativeProvider:route.provider,baseUrl:origin,credentialRef:ref,models:[{id:route.model}]});
    phase='route';const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:root.workspace}}),{sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
    const scope={hostId:cost.hostId,workspaceId,sessionId};cost.saveRoute(scope,account,route.model);const {selected}=await cost.applyRoute(scope,'low');assert.deepEqual(selected,{...route,reasoningEffort:'low'});
    const {agent}=await ctx.sessionController.resolveAgent(sessionId);assert.equal(agent.ctx.tools.get('read',agent)?.name,'read');assert.equal(agent.session.header.cwd,root.workspace);
    phase='prompt';const {cursor}=await rpc('session/state',{request:{sessionId}});assert.ok((await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}})).accepted);
    const wait=await rpc('session/wait',{request:{sessionId,timeoutMs:6000}});if(receiverError)throw receiverError;assert.equal(wait.reason,'idle');
    phase='events';const page=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}});assert.ok(!page.hasMore);
    const log=page.records.filter(r=>r.type==='event' && r.event.seq>cursor).map(r=>r.event),of=type=>log.filter(e=>e.type===type);
    const [first,second]=of('assistant/message');assert.equal(of('assistant/message').length,2);assert.equal(requests.length,2);assert.equal(of('user/message').filter(e=>e.data.source?.rpcId===requestId).length,1);
    const content=first.data.message.content;assert.deepEqual(content.slice(0,2),[{type:'reasoning',text:reason.join('')},{type:'text',text:intro}]);
    assert.deepEqual(content.slice(2).map(({type,id,name,arguments:args})=>({type,id,name,input:JSON.parse(args)})),reads.map(r=>({type:'tool-call',...r})));
    assert.deepEqual(second.data.message.content,[{type:'text',text:answer}]);const deltas=expandAssistantStream(first.data.stream).map(({chunk})=>chunk);
    assert.deepEqual(deltas.filter(c=>c.type==='reasoning-delta').map(c=>c.text).join(''),reason.join(''));assert.deepEqual(deltas.filter(c=>c.type==='text-delta').map(c=>c.text).join(''),intro);
    assert.deepEqual([first,second].flatMap(e=>expandAssistantStream(e.data.stream).filter(v=>v.chunk.type==='finish').map(v=>v.chunk.reason.kind)),['tool-calls','stop']);
    const calls=of('tool/call'),results=of('tool/result');assert.equal(calls.length,2);assert.equal(results.length,2);
    const matches=reads.map(({id,name,input},i)=>{const call=calls.find(e=>e.data.callId===id),result=results.find(e=>e.data.message.toolCallId===id);assert.ok(call && result);
      assert.equal(call.data.name,name);assert.deepEqual(JSON.parse(call.data.arguments),input);assert.deepEqual(result.sourceEventSeqs,[call.seq]);const msg=result.data.message;
      assert.equal(msg.role,'tool');assert.equal(msg.isError??false,i===1);const wire=requests[1].user.content.find(b=>b.tool_use_id===id);assert.equal(text(wire.content),text(msg.content));
      return {id,callSeq:call.seq,resultSeq:result.seq,sourceEventSeqs:result.sourceEventSeqs,input,isError:msg.isError??false,content:msg.content};});
    const [end]=of('turn/end');assert.equal(end.data.reason.kind,'completed');assert.equal(host.network.blocked,0);
    const proof={dsh:'0.2.2-rc.1',node:process.version,route:cost.getRoute(scope),selected,sessionId,requestId,expectedLine:note,sent,requests,
      saved:{first:content,second:second.data.message.content,deltaTypes:deltas.map(c=>c.type),matches,terminal:end.data.reason},blockedOperations:host.network.blocked,
      limits:'One API-key Anthropic Messages route on private loopback; signature replay, not cryptographic verification. No commercial service, generation quality or Qt claim.'};
    assert.ok(!JSON.stringify(proof).includes(secret));return proof;
  }finally{try{await host?.close();}finally{await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{console.log('GXDE_ANTHROPIC_MESSAGES '+JSON.stringify(await main()));}
catch(error){const line=String(error?.stack).match(/anthropic-messages-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(error?.code??'error').replace(/[^\w-]/g,'').slice(0,16)+'\n');process.exitCode=1;}
