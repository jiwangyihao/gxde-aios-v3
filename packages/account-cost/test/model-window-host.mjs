// A private Web profile, real pi-ai model calls and a loopback receiver. No access to operator profiles or keys.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { prepareProfile } from '@deepseek-ai/dsh/profile-boot';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const shared='same-model', adjacent='adjacent', unreported='unreported', listingOnly='catalog-only';
const ids={a:'window-route-a',b:'window-route-b',c:'openai'}, keys={a:randomUUID(),b:randomUUID(),c:randomUUID()};
const ref=k=>'GXDE_WINDOW_'+k.toUpperCase(), account=k=>'account-'+k;
const limits={a:48000,b:96000,adjacent:64000,override:88000};
const basis={a:[{id:shared,contextWindow:limits.a,maxTokens:64},{id:adjacent,contextWindow:limits.adjacent,maxTokens:77},{id:unreported,maxTokens:89}],
  b:[{id:shared,contextWindow:limits.b,maxTokens:64}]};
let stage='isolation',origin,host,service,current,withdraw=false,problem,boots=0;
const listings=[],receipts=[],turns={},views={},fences=[];
const server=createServer((req,res)=>{void(async()=>{
  const m=/^\/([abc])\/v1\/(models|chat\/completions)$/.exec(req.url);
  assert.ok(m && !req.headers.cookie,'Unexpected request');const [,key,operation]=m;assert.ok(req.headers.authorization==='Bearer '+keys[key]);
  if(req.method==='GET' && operation==='models'){
    const rows=key==='a'?[{id:shared,...(withdraw?{}:{context_window:56000})},{id:adjacent,context_length:limits.adjacent},{id:unreported},{id:listingOnly}]:[{id:shared}];
    listings.push({account:account(key),authenticated:true,rows});res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify({data:rows}));return;
  }
  assert.ok(current && operation==='chat/completions' && req.method==='POST' && current.key===key);
  const chunks=[];let size=0;for await(const c of req){size+=c.length;assert.ok(size<192*1024);chunks.push(c);}
  const body=JSON.parse(Buffer.concat(chunks,size));assert.equal(body.model,current.model);assert.equal(body.stream,true);
  assert.ok(body.messages.some(message=>message.role==='user' && (typeof message.content==='string'?message.content===current.marker:message.content.some(p=>p.text===current.marker))));
  assert.equal(++current.count,1);receipts.push({case:current.label,account:account(key),model:body.model,path:req.url,requestId:current.requestId,authenticated:true});
  res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});
  const send=(delta,finish_reason)=>res.write('data: '+JSON.stringify({id:'owned-window',created:1700000000,object:'chat.completion.chunk',model:body.model,choices:[{index:0,delta,finish_reason}]})+'\n\n');
  send({role:'assistant',content:current.reply},null);send({},'stop');res.end('data: [DONE]\n\n');
})().catch(e=>{problem=e;res.writeHead(res.headersSent?res.statusCode:400);res.end();});});
const hash=async path=>createHash('sha256').update(await readFile(path)).digest('hex');
const matches=(value,expected)=>{for(const [k,v] of Object.entries(expected))assert.deepEqual(value[k],v,k);return value;};
async function main(){
  const root=await contextHome('restartable');server.listen(0,'127.0.0.1');await once(server,'listening');origin='http://127.0.0.1:'+server.address().port;
  const profile=prepareProfile('web'),statePath=join(root.home,'owned-accounts.json'),ns='owned-window-adapter';
  const providers=Object.fromEntries(Object.entries(ids).map(([k,id])=>[id,{baseURL:origin+'/'+k+'/v1',apiKeyEnv:ref(k),
    ...(k==='c'?{}:{api:'openai-completions',models:basis[k]}),timeoutMs:4000,retryPolicy:{mode:'normal',maxRetries:0}}]));
  // Inserting the adapter as a base row in the private profile gives Settings a genuine inherited catalog.
  // The user-level config editor remains the sole writer of overrides, including on a cold Host boot.
  await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:'llm-pi-ai',disabled:true},{insert:[
    {id:ns,name:'@deepseek-ai/dsh-llm-pi-ai',config:{providers}},
    {id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath}}]}]),{mode:0o600});
  const patches=[{id:'agent-default-model',config:{provider:ids.a,model:shared}},{id:'preset-standard',config:{id:'standard',name:'Owned context-window calls',plugins:[
    {id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Answer the short sample.',complete:true,includeRuntimeContext:false}}]}}];
  async function boot(){host=await startContextHost({...root,allowedOrigins:[origin],patches});boots++;service=host.ctx.get('gxdeAccountCost');assert.ok(service);}
  async function stop(){if(host){const old=host;host=undefined;await old.close();fences.push(old.network.blocked);assert.equal(old.network.blocked,0);}}
  const read=(k,id=shared)=>service.readModelWindow(account(k),id);
  const set=async(k,id,value)=>service.setModelWindow(account(k),id,value,(await read(k,id)).revision);
  const disk=async()=>({profile:await hash(profile.patchPath),accounts:await hash(statePath),received:receipts.length});
  const signal=()=>AbortSignal.timeout(5000);
  const declare=(k,models)=>service.saveAccount({id:account(k),providerId:'same display brand',name:'Same display name',protocol:'openai',nativeProvider:ids[k],
    baseUrl:origin+'/'+k+'/v1',credentialRef:ref(k),models});
  async function request(label,k,expected,id=shared){stage='request-'+label;assert.equal(problem,undefined);
    const {ctx,rpc}=host;const {workspace}=await rpc('workspace/create',{request:{path:root.workspace}});
    const {sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}});
    const scope={hostId:service.hostId,workspaceId:workspace.workspaceId,sessionId};service.saveRoute(scope,account(k),id);
    assert.deepEqual((await service.applyRoute(scope)).selected,{provider:ids[k],model:id});
    const requestId=randomUUID(),marker='Local-Window-'+requestId,reply='Reply-'+requestId;
    current={key:k,model:id,label,requestId,marker,reply,count:0};
    const ack=await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}});assert.ok(ack.accepted);
    const wait=await rpc('session/wait',{request:{sessionId,timeoutMs:5500}});assert.equal(wait.reason,'idle');if(problem)throw problem;assert.equal(current.count,1);
    const events=(await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}})).records.filter(r=>r.type==='event').map(r=>r.event);
    const user=events.find(e=>e.type==='user/message' && e.data.source?.rpcId===requestId),header=events.findLast(e=>e.type==='request/context'),answer=events.findLast(e=>e.type==='assistant/message');
    assert.ok(user && header && answer && header.seq<answer.seq && user.seq<answer.seq);matches(header.data,{provider:ids[k],model:id,contextWindow:expected});
    assert.equal(answer.data.message.content.map(x=>x.text??'').join(''),reply);const terminal=events.findLast(e=>e.type==='turn/end').data.reason.kind;assert.equal(terminal,'completed');
    const capacity=(await rpc('session/projections',{request:{sessionId}})).values.contextPressure;assert.equal(capacity.contextWindow,expected);
    turns[label]={account:account(k),sessionId,requestId,receiver:receipts.at(-1),contextEvent:header,projectionWindow:capacity.contextWindow,answerSeq:answer.seq,terminal};current=undefined;
  }
  try{
    stage='initial';await boot();for(const k of ['a','b','c'])await host.ctx.credentials.set(credentialRef(ref(k)),keys[k]);
    declare('a',[]);declare('b',[]);await service.refreshModels(account('a'),signal());await service.refreshModels(account('b'),signal());
    views.baseA=matches(await read('a'),{runtimeWindow:48000,inheritedWindow:48000,catalogWindow:56000,knownWindow:48000,source:'profile',overrideWindow:null,writable:true});
    views.baseB=matches(await read('b'),{runtimeWindow:96000,catalogWindow:null,knownWindow:96000,overrideWindow:null});
    views.unreported=matches(await read('a',unreported),{runtimeWindow:1000000,knownWindow:null,overrideWindow:null,catalogWindow:null,source:'adapter-only'});
    views.onlyInListing=matches(await read('a',listingOnly),{runtimeWindow:null,knownWindow:null,writable:false,source:'unknown'});
    await request('base-a','a',48000);
    stage='reject';const beforeInvalid=await disk();const invalid=[];
    for(const [label,n] of [['zero',0],['negative',-1],['fractional',0.5],['numeric-string','65536'],['nan',NaN],['infinite',Infinity],['unsafe',Number.MAX_SAFE_INTEGER+1]]){
      await assert.rejects(service.setModelWindow(account('a'),shared,n,views.baseA.revision),RangeError);invalid.push(label);}
    const afterInvalid=await disk();assert.deepEqual(afterInvalid,beforeInvalid);assert.equal((await read('a')).revision,views.baseA.revision);
    stage='edit';views.edited=matches(await set('a',shared,limits.override),{source:'user-override',runtimeWindow:88000,knownWindow:88000,overrideWindow:88000,inheritedWindow:48000,catalogWindow:56000});
    assert.equal((await disk()).accounts,beforeInvalid.accounts);assert.notEqual((await disk()).profile,beforeInvalid.profile);
    const beforeStale=await disk();await assert.rejects(service.setModelWindow(account('b'),shared,65536,views.baseB.revision),e=>e.code==='SETTINGS_CONFLICT');assert.deepEqual(await disk(),beforeStale);
    views.neighbor=matches(await read('a',adjacent),{runtimeWindow:64000,overrideWindow:null});views.otherAccount=matches(await read('b'),{runtimeWindow:96000,overrideWindow:null});
    await request('edited-a','a',88000);await request('unchanged-b','b',96000);
    stage='refresh';withdraw=true;await service.refreshModels(account('a'),signal());views.afterDiscovery=matches(await read('a'),{catalogWindow:null,overrideWindow:88000,runtimeWindow:88000});
    stage='restart';await stop();await boot();views.reopened=matches(await read('a'),{runtimeWindow:88000,knownWindow:88000,overrideWindow:88000,catalogWindow:null});await request('reopened-a','a',88000);
    stage='reorder';const edit=await read('a');const reordered=[{...basis.a[2],name:'Keep this label'},{...basis.a[0],contextWindow:88000},basis.a[1]];
    await host.ctx.settings.mutate(ns,[{op:'set',path:['providers',ids.a,'models'],value:reordered}],edit.revision);
    views.moved=matches(await set('a',unreported,32000),{inheritedWindow:null,overrideWindow:32000,runtimeWindow:32000});
    views.clearedMoved=matches(await set('a',unreported,null),{knownWindow:null,overrideWindow:null,runtimeWindow:1000000});
    const movedInfo=await host.ctx.llm.resolveModelInfo(ids.a,unreported,signal());assert.equal(movedInfo.name,'Keep this label');assert.equal(movedInfo.defaultMaxTokens,89);
    views.cleared=matches(await set('a',shared,null),{source:'profile',inheritedWindow:48000,overrideWindow:null,knownWindow:48000,runtimeWindow:48000,catalogWindow:null});
    assert.equal((await read('a',adjacent)).runtimeWindow,64000);assert.equal((await read('b')).runtimeWindow,96000);
    await request('cleared-a','a',48000);await request('no-disclosure','a',1000000,unreported);
    stage='catalog-route';const cModels=await host.ctx.llm.listModels(ids.c);assert.ok(cModels.length);const shipped=cModels[0].id;declare('c',[{id:shipped}]);
    const cBefore=await read('c',shipped);assert.ok(cBefore.runtimeWindow>0 && cBefore.knownWindow===null);
    const cDuring=await set('c',shipped,cBefore.runtimeWindow+1234);assert.equal(cDuring.knownWindow,cBefore.runtimeWindow+1234);
    const cCleared=await set('c',shipped,null);assert.equal(cCleared.overrideWindow,null);assert.equal(cCleared.runtimeWindow,cBefore.runtimeWindow);
    const catalog={shipped,before:cBefore,during:cDuring,cleared:cCleared};
    stage='finish';await stop();assert.equal(boots,2);assert.equal(receipts.length,6);assert.equal(listings.length,3);assert.equal(problem,undefined);
    return {dsh:'0.2.2-rc.1',node:process.version,boots,views,turns,listings,receipts,invalid:{inputs:invalid,before:beforeInvalid,after:afterInvalid,staleCode:'SETTINGS_CONFLICT'},catalog,blockedOperations:fences,
      limits:'Local Host and live pi-ai Settings. request/context is the Host budget, not an OpenAI wire parameter or an upstream capacity assertion. No Qt rendering or public vendor call.'};
  }finally{await stop();}
}
try{const report=await main();console.log('GXDE_MODEL_WINDOW '+JSON.stringify(report));}
catch(e){const line=String(e?.stack).match(/model-window-host\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'').slice(0,16)+'\n');process.exitCode=1;}
finally{if(server.listening)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}
