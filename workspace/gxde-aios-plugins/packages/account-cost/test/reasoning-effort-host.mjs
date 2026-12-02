// Two private accounts advertise a model with the same ID. Only the directory declarations and the
// loopback endpoints are fixtures: DSH validates, persists, builds the request and streams the reply.
import assert from 'node:assert/strict';
import {createHash,randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile,stat,writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {isDeepStrictEqual} from 'node:util';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';

const shared='same-reasoner',plain='plain-paper';
const provider=k=>'effort-'+k,account=k=>'account-'+k,ref=k=>'GXDE_TEST_EFFORT_'+k.toUpperCase();
const keys={a:randomUUID(),b:randomUUID()};
const advertised={a:{off:null,low:'low',high:'high',xhigh:'xhigh'},b:{off:null,medium:'low',high:'medium',max:'high'}};
const wire=[],positive={},refusals={};let phase='setup',current,problem;
const server=createServer((req,res)=>{void(async()=>{
  assert.ok(current && req.method==='POST' && req.url==='/'+current.key+'/v1/chat/completions','Unplanned request');
  assert.ok(req.headers.authorization==='Bearer '+keys[current.key] && !req.headers.cookie,'Wrong test account');
  const chunks=[];let size=0;for await(const b of req){size+=b.length;assert.ok(size<=256*1024);chunks.push(b);}
  const body=JSON.parse(Buffer.concat(chunks,size));assert.equal(body.model,current.model);assert.equal(body.stream,true);
  const latest=body.messages.filter(m=>m.role==='user').flatMap(m=>typeof m.content==='string'?[m.content]:m.content.map(x=>x.text)).filter(t=>t?.startsWith('Effort sample ')).at(-1);
  assert.equal(latest,current.marker);assert.equal(++current.count,1);
  const received=Object.fromEntries(['reasoning_effort','reasoning','thinking','thinking_budget'].filter(k=>Object.hasOwn(body,k)).map(k=>[k,body[k]]));
  wire.push({label:current.label,sessionId:current.sessionId,requestId:current.requestId,accountId:account(current.key),provider:provider(current.key),model:body.model,path:req.url,authenticated:true,received});
  res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
  const send=(delta,finish_reason)=>res.write('data: '+JSON.stringify({id:'effort-fixture',created:1700000000,object:'chat.completion.chunk',model:body.model,choices:[{index:0,delta,finish_reason}]})+'\n\n');
  send({role:'assistant',content:'Ack '+current.requestId},null);send({},'stop');res.end('data: [DONE]\n\n');
})().catch(e=>{problem=e;if(!res.headersSent)res.writeHead(400);res.end();});});
async function fileState(path){const [bytes,s]=await Promise.all([readFile(path),stat(path,{bigint:true})]);
  return {sha256:createHash('sha256').update(bytes).digest('hex'),identity:[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].map(String)};}
async function main(){
  const root=await contextHome();let host;
  try{
    server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
    const profile=prepareProfile('web'),state=join(root.home,'accounts.json');
    const providers=Object.fromEntries(['a','b'].map(k=>[provider(k),{api:'openai-completions',baseURL:origin+'/'+k+'/v1',apiKeyEnv:ref(k),
      compat:{thinkingFormat:'openai',supportsReasoningEffort:true},retryPolicy:{mode:'normal',maxRetries:0},
      ...(k==='a'?{reasoning:'low'}:{}),models:[{id:shared,name:'Same display name',reasoningEfforts:advertised[k]},
        ...(k==='b'?[{id:plain,reasoningEfforts:false}]:[])]}]));
    // The native default-model writer must have a writable profile, not a higher priority command-line override.
    await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:'llm-pi-ai',config:{providers}},
      {id:'agent-default-model',config:{provider:provider('a'),model:shared}},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:state}}]}]),{mode:0o600});
    phase='boot';host=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'preset-standard',config:{id:'standard',name:'Owned effort test',
      plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}}]});
    const {ctx,rpc,rpcFrame}=host,cost=ctx.gxdeAccountCost;assert.ok(cost);
    for(const k of ['a','b']){await ctx.credentials.set(credentialRef(ref(k)),keys[k]);cost.saveAccount({id:account(k),name:'Same display name',providerId:'same brand',protocol:'openai',
      baseUrl:origin+'/'+k+'/v1',nativeProvider:provider(k),credentialRef:ref(k),models:providers[provider(k)].models.map(m=>({id:m.id}))});}
    phase='catalog';const {groups}=await rpc('session/modelCatalog');const catalogs={};
    for(const k of ['a','b']){catalogs[k]=groups.find(g=>g.id===provider(k)).models;const sharedEntry=catalogs[k].find(m=>m.id===shared);
      assert.deepEqual(sharedEntry.reasoning.efforts.map(e=>e.id),Object.keys(advertised[k]));}
    assert.equal(catalogs.a[0].reasoning.defaultEffort,'low');assert.equal(catalogs.b.find(m=>m.id===plain).reasoning,undefined);
    const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:root.workspace}});
    async function create(key,model){const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
      const scope={hostId:cost.hostId,workspaceId,sessionId};cost.saveRoute(scope,account(key),model);
      return {scope,key,model,agent:(await ctx.sessionController.resolveAgent(sessionId)).agent};}
    const a=await create('a',shared),b=await create('b',shared),p=await create('b',plain);
    const selection=(s,id)=>({provider:provider(s.key),model:s.model,...(id===undefined?{}:{reasoningEffort:id})});
    async function select(s,id,entry){const intended=selection(s,id),changed=Promise.withResolvers();
      const observe=()=>{if(isDeepStrictEqual(ctx.agentDefaultModel.currentSelection(),intended))changed.resolve();};
      const off=ctx.on('loader/volatile-update',observe,{global:true}),offSettings=ctx.on('settings/document-updated',observe);let timer;
      try{const value=entry==='plugin'?await cost.applyRoute(s.scope,id):await rpc('session/selectModel',{request:{sessionId:s.scope.sessionId,...intended}});
        assert.deepEqual(value.selected,intended);assert.deepEqual(s.agent.model.current(),intended);observe();
        // selectModel persists the next-session default asynchronously. Observe the actual commit before comparing later refusals.
        await Promise.race([changed.promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Default not committed')),3500);})]);return value;
      }finally{clearTimeout(timer);offSettings();off();}}
    const events=async s=>{const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:s.scope.sessionId},maxMessages:128}});
      assert.ok(!page.hasMore);return page.records.filter(r=>r.type==='event').map(r=>r.event);};
    async function stateOf(s){const log=await events(s);return {active:s.agent.model.current(),defaultModel:ctx.agentDefaultModel.currentSelection(),
      selected:log.filter(e=>e.type==='model/selection').map(e=>({seq:e.seq,data:e.data})),cursor:(await rpc('session/state',{request:{sessionId:s.scope.sessionId}})).cursor,
      route:cost.getRoute(s.scope),accounts:await fileState(state),profile:await fileState(profile.patchPath),modelRequests:wire.length};}
    async function reject(label,s,id,entry){phase=label;const intended=selection(s,id),before=await stateOf(s);let failure;
      if(entry==='plugin'){try{await cost.applyRoute(s.scope,id);}catch(e){failure={code:e.code,message:e.message,details:e.details};}}
      else{const f=await rpcFrame('session/selectModel',{request:{sessionId:s.scope.sessionId,...intended}});assert.equal(f.result.ok,false);failure=f.result.error;}
      assert.equal(failure?.code,'session/model-unavailable');assert.deepEqual(failure.details,{provider:intended.provider,model:intended.model});assert.ok(failure.message.includes(id));
      const after=await stateOf(s);assert.deepEqual(after,before);refusals[label]={entry,requested:intended,error:failure,before,after};}
    async function turn(label,s,id,expectedWire,entry='plugin'){
      phase=label;const sessionId=s.scope.sessionId,receipt=await select(s,id,entry),requestId=randomUUID(),marker='Effort sample '+requestId;
      const selected=(await events(s)).findLast(e=>e.type==='model/selection');assert.deepEqual(selected?.data,receipt.selected);
      const cursor=(await rpc('session/state',{request:{sessionId}})).cursor;current={key:s.key,model:s.model,label,sessionId,requestId,marker,count:0};
      const {accepted}=await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}});assert.ok(accepted);
      assert.equal((await rpc('session/wait',{request:{sessionId,timeoutMs:5500}})).reason,'idle');if(problem)throw problem;assert.equal(current.count,1);current=undefined;
      const log=await events(s),user=log.find(e=>e.seq>cursor && e.type==='user/message' && e.data.source?.rpcId===requestId),answer=log.findLast(e=>e.type==='assistant/message');
      assert.ok(user && answer?.seq>user.seq);assert.equal(answer.data.message.content.map(x=>x.text??'').join(''),'Ack '+requestId);
      const header=log.findLast(e=>e.type==='request/header' && e.seq<answer.seq),end=log.findLast(e=>e.type==='turn/end');assert.equal(end.data.reason.kind,'completed');
      const effective=id===undefined && s.key==='a'?'low':id;assert.deepEqual(header.data.header.config,{...selection(s,effective)});
      const hit=wire.at(-1);assert.deepEqual(hit.received,expectedWire===null?{}:{reasoning_effort:expectedWire});
      positive[label]={entry,selected:receipt.selected,selectionEvent:selected,header:header.data.header,requestId,sessionId,receiver:hit,terminal:end.data.reason.kind};}
    await turn('a-high',a,'high','high');await reject('a-max-not-offered',a,'max','plugin');
    await turn('b-high-maps-medium',b,'high','medium');await reject('b-low-only-on-a',b,'low','native');
    assert.deepEqual(a.agent.model.current(),selection(a,'high'));
    await turn('b-max-maps-high',b,'max','high','native');await turn('a-default-low',a,undefined,'low');
    await turn('a-explicit-off',a,'off',null);await turn('b-nonreasoning-default',p,undefined,null);
    await reject('plain-high',p,'high','plugin');await reject('plain-off-is-not-an-option',p,'off','native');
    await turn('a-xhigh',a,'xhigh','xhigh');await reject('a-unknown',a,'not-an-effort','native');
    const fresh=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
    const next=(await ctx.sessionController.resolveAgent(fresh.sessionId)).agent.model.current();assert.deepEqual(next,selection(a,'xhigh'));
    assert.equal(host.network.blocked,0);assert.equal(wire.length,7);assert.equal(problem,undefined);
    return {dsh:'0.2.2-rc.1',node:process.version,catalogs,declared:advertised,positive,refusals,newSessionDefault:next,wire,blockedOperations:host.network.blocked,
      limits:'Two self-owned loopback openai-completions routes; the declared effort mapping is model-specific. No Qt menu, other wire protocol, commercial provider, cost or thinking-token claim.'};
  }finally{try{await host?.close();}finally{if(server.listening)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{console.log('GXDE_REASONING_EFFORT '+JSON.stringify(await main()));}
catch(e){const line=String(e?.stack).match(/reasoning-effort-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'').slice(0,10)+'\n');process.exitCode=1;}
