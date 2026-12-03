// Two independent loopback peers; the stock pi-ai adapter and DSH own selection, transport and settlement.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, readFile, stat, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join, resolve} from 'node:path';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {chargeFor, providerUsage} from 'gxde-plugin-account-cost';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const model='deepseek-v4-pro', display='Private DeepSeek Pro';
// Binary-exact test rates per million; not a vendor tariff. B deliberately has no local tariff.
const tariff={currency:'CAD',source:'Account A local test tariff, per million tokens',input:31250,output:125000,cachedRead:15625,cachedWrite:62500};
const directory={id:model,display_name:display,price_description:'Directory description only: USD 90 / million input.'};
const routes={a:{level:'high',cap:131},b:{level:'low',cap:179}};
for(const [key,r] of Object.entries(routes)) Object.assign(r,{account:'account-'+key,provider:'f068-deepseek-'+key,
  ref:'GXDE_F068_'+key.toUpperCase(),token:randomUUID(),gets:0,posts:0});
const samples={
  estimated:{key:'a',effort:'high',usage:{prompt_tokens:37,prompt_cache_hit_tokens:11,prompt_cache_miss_tokens:26,
    prompt_tokens_details:{cache_write_tokens:3},completion_tokens:9,completion_tokens_details:{reasoning_tokens:4},total_tokens:46}},
  reported:{key:'b',effort:'high',usage:{prompt_tokens:24,prompt_cache_hit_tokens:8,prompt_cache_miss_tokens:16,
    prompt_tokens_details:{cache_write_tokens:2},completion_tokens:6,completion_tokens_details:{reasoning_tokens:2},total_tokens:30,cost:0.1875,currency:'USD'}},
  missing:{key:'a',effort:'off'},
};
for(const [label,s] of Object.entries(samples)){s.label=label;s.requestId=randomUUID();s.marker='F068 '+s.requestId;s.received=Promise.withResolvers();s.sent=Promise.withResolvers();}
const byMarker=new Map(Object.values(samples).map(s=>[s.marker,s]));
const hash=b=>createHash('sha256').update(b).digest('hex'),out=resolve(process.argv[2]);
const save=(name,bytes)=>writeFile(join(out,name),bytes,{flag:'wx',mode:0o600});
const text=content=>typeof content==='string'?content:content.filter(v=>v.type==='text').map(v=>v.text).join('');
const trace=[],releaseA=Promise.withResolvers(),failure=Promise.withResolvers(),servers=[];let host,phase='isolation',bad;
failure.promise.catch(()=>{});
async function bounded(p,label){let timer;try{return await Promise.race([p,failure.promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(label)),7000);})]);}finally{clearTimeout(timer);}}
function record(event,s){trace.push({ordinal:trace.length+1,event,sample:s.label,account:routes[s.key].account,requestId:s.requestId});}

async function peer(key,req,res){
  const route=routes[key];assert.equal(req.socket.remoteAddress,'127.0.0.1');assert.equal(req.socket.localPort,route.port);
  assert.ok(req.headers.authorization==='Bearer '+route.token&&req.headers.cookie===undefined,'Wrong private account credential');
  if(req.method==='GET'&&req.url==='/v1/models'){
    route.gets++;assert.equal(route.gets,1);const raw=JSON.stringify({data:[directory]});await save(key+'-directory.json',raw);
    res.writeHead(200,{'content-type':'application/json'}).end(raw);return;
  }
  route.posts++;assert.equal(req.method,'POST');assert.equal(req.url,'/v1/chat/completions');
  const chunks=[];let size=0;for await(const c of req){size+=c.length;assert.ok(size<=256*1024);chunks.push(c);}
  const bytes=Buffer.concat(chunks,size),body=JSON.parse(bytes);assert.equal(body.model,model);assert.equal(body.stream,true);
  for(const r of Object.values(routes))assert.ok(!bytes.includes(r.token),'Credential in request body');
  const markers=body.messages.filter(v=>v.role==='user').map(v=>text(v.content)).filter(v=>byMarker.has(v));
  const s=byMarker.get(markers.at(-1));assert.ok(s&&s.key===key&&!s.wire,'Wrong account, missing marker or duplicate delivery');
  assert.ok(markers.every(m=>byMarker.get(m).key===key),'Foreign account prompt in history');
  const inputFile=s.label+'-request.json',outputFile=s.label+'-response.sse';await save(inputFile,bytes);
  s.wire={account:route.account,provider:route.provider,port:req.socket.localPort,method:req.method,path:req.url,authenticated:true,
    marker:markers.at(-1),model:body.model,params:Object.fromEntries(Object.entries(body).filter(([k])=>!['messages','tools','model'].includes(k))),
    inputFile,inputSha256:hash(bytes),outputFile};record('received',s);s.received.resolve();
  if(s===samples.estimated)await bounded(releaseA.promise,'priced request still held');
  const thought=body.thinking?.type==='enabled'?'Thought '+route.account+' '+body.reasoning_effort:undefined;
  const reply='Reply '+s.requestId+' '+(body.reasoning_effort??body.thinking?.type);
  const chunk=(delta,finish_reason,usage)=>'data: '+JSON.stringify({id:'owned-'+s.requestId,object:'chat.completion.chunk',model,
    choices:[{index:0,delta,finish_reason}],...(usage===undefined?{}:{usage})})+'\n\n';
  const output=(thought?chunk({role:'assistant',reasoning_content:thought},null):'')+
    chunk({role:'assistant',content:reply},null)+chunk({},'stop',s.usage)+'data: [DONE]\n\n';
  await save(outputFile,output);const done=once(res,'finish');res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-store'}).end(output);
  await done;Object.assign(s.wire,{status:res.statusCode,outputSha256:hash(output),reply,thought});record('response-finished',s);s.sent.resolve();
}

async function run(){
  const root=await contextHome();assert.equal((await stat(out)).mode&0o077,0);
  for(const name of ['DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS'])assert.equal(process.env[name],undefined);
  const profile=prepareProfile('web'),statePath=join(root.home,'accounts.json'),providers={};
  for(const [key,r]of Object.entries(routes)){
    const server=createServer((req,res)=>{void peer(key,req,res).catch(e=>{bad??=e;failure.reject(e);if(!res.headersSent)res.writeHead(500);res.end();});});
    servers.push(server);server.listen(0,'127.0.0.1');await once(server,'listening');r.port=server.address().port;r.origin='http://127.0.0.1:'+r.port;
    providers[r.provider]={api:'openai-completions',baseURL:r.origin+'/v1',apiKeyEnv:r.ref,retryPolicy:{mode:'normal',maxRetries:0},timeoutMs:10000,
      models:[{id:model,name:display,contextWindow:32768,maxTokens:r.cap,reasoningEfforts:{off:null,high:r.level}}],
      compat:{thinkingFormat:'deepseek',supportsReasoningEffort:true,supportsDeveloperRole:false,supportsStore:false,maxTokensField:'max_tokens'}};
  }
  assert.notEqual(routes.a.port,routes.b.port);
  await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:'llm-pi-ai',disabled:true},{insert:[
    {id:'owned-f068-pi',name:'@deepseek-ai/dsh-llm-pi-ai',config:{providers}},
    {id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath}}]}]),{mode:0o600});
  phase='host';host=await startContextHost({...root,allowedOrigins:Object.values(routes).map(r=>r.origin),patches:[
    {id:'agent-default-model',config:{provider:routes.a.provider,model}},{id:'preset-standard',config:{id:'standard',name:'F068 owned compatible accounts',
      plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}}]});
  const {ctx,rpc}=host,cost=ctx.gxdeAccountCost;const catalogs={};
  for(const [key,r]of Object.entries(routes)){
    phase='configure-'+key;await ctx.credentials.set(credentialRef(r.ref),r.token);
    cost.saveAccount({id:r.account,name:display,providerId:'deepseek',nativeProvider:r.provider,protocol:'openai',baseUrl:r.origin+'/v1',credentialRef:r.ref,
      billing:'none',models:key==='a'?[{id:model,pricing:tariff}]:[]});
    r.catalog=await cost.refreshModels(r.account);const [adopted]=r.catalog.models;assert.equal(adopted.priceDescription,directory.price_description);
    assert.deepEqual(adopted.pricing,key==='a'?tariff:undefined);
    const native=(await rpc('session/modelCatalog')).groups.find(g=>g.id===r.provider)?.models.find(m=>m.id===model);
    assert.deepEqual(native?.reasoning?.efforts.map(v=>v.id),['off','high']);
    catalogs[key]={account:r.account,provider:r.provider,port:r.port,adopted,native,declared:providers[r.provider].models[0]};
    const path=join(root.workspace,key);await mkdir(path,{mode:0o700});const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path}});
    const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});r.scope={hostId:cost.hostId,workspaceId,sessionId};cost.saveRoute(r.scope,r.account,model);
  }
  assert.notEqual(routes.a.scope.workspaceId,routes.b.scope.workspaceId);assert.notEqual(routes.a.scope.sessionId,routes.b.scope.sessionId);
  async function submit(s){const r=routes[s.key],sessionId=r.scope.sessionId;phase='submit-'+s.label;
    const {selected}=await cost.applyRoute(r.scope,s.effort);assert.deepEqual(selected,{provider:r.provider,model,reasoningEffort:s.effort});s.selected=selected;
    const {cursor}=await rpc('session/state',{request:{sessionId}});s.cursor=cursor;
    const result=await rpc('session/prompt',{request:{sessionId,requestId:s.requestId,mode:'queue',content:[{type:'text',text:s.marker}]}});assert.equal(result.accepted,true);
    await bounded(s.received.promise,'no account-bound POST');
  }
  async function settle(s){const r=routes[s.key],sessionId=r.scope.sessionId;phase='settle-'+s.label;await bounded(s.sent.promise,'missing complete response');
    assert.equal((await bounded(rpc('session/wait',{request:{sessionId,timeoutMs:5000}}),'turn did not stop')).reason,'idle');
    const page=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}});assert.ok(!page.hasMore);
    const log=page.records.filter(v=>v.type==='event').map(v=>v.event),turn=log.filter(e=>e.seq>s.cursor);
    const user=turn.find(e=>e.type==='user/message'&&e.data.source?.rpcId===s.requestId),answers=turn.filter(e=>e.type==='assistant/message'),ends=turn.filter(e=>e.type==='turn/end');
    assert.equal(answers.length,1);assert.equal(ends.length,1);const [answer]=answers,[end]=ends;assert.ok(user&&user.seq<answer.seq&&answer.seq<end.seq);
    assert.equal(text(user.data.content),s.marker);assert.equal(end.data.reason.kind,'completed');assert.equal(answer.data.message.source.provider,r.provider);assert.equal(answer.data.message.source.model,model);
    assert.equal(text(answer.data.message.content),s.wire.reply);const thoughts=answer.data.message.content.filter(v=>v.type==='reasoning').map(v=>v.text);
    assert.deepEqual(thoughts,s.wire.thought?[s.wire.thought]:[]);
    const header=log.findLast(e=>e.seq<answer.seq&&e.type==='request/header').data.header.config;
    assert.equal(header.provider,r.provider);assert.equal(header.model,model);assert.equal(header.reasoningEffort,s.effort);
    const row=cost.listRequests(r.scope).find(v=>v.native?.seq===answer.seq);assert.ok(row);assert.deepEqual(row.scope,r.scope);
    assert.equal(row.id,'native:'+answer.seq);assert.equal(row.accountId,r.account);assert.equal(row.model,model);assert.equal(row.native.provider,r.provider);
    assert.equal(row.native.eventType,'assistant/message');assert.equal(row.partial,false);assert.equal(row.usageSource,'native-normalized');assert.equal(row.reported,null);
    const output=await readFile(join(out,s.wire.outputFile));assert.equal(hash(output),s.wire.outputSha256);
    const usage=output.toString('utf8').split('\n').filter(line=>line.startsWith('data: {')).map(line=>JSON.parse(line.slice(6))).filter(v=>Object.hasOwn(v,'usage'));
    assert.ok(usage.length<=1);const sourceUsage=usage[0]?.usage??null;
    // Decode the actual raw response separately, without injecting a second billable row into this session.
    const decoded=sourceUsage===null?null:providerUsage(r.catalog,sourceUsage);record('native-settled',s);
    return {requestId:s.requestId,scope:r.scope,selected:s.selected,wire:s.wire,sourceUsage,decodedProviderReceipt:decoded,
      native:{userSeq:user.seq,header:{provider:header.provider,model:header.model,reasoningEffort:header.reasoningEffort},answerSeq:answer.seq,
        answerUsage:answer.data.usage??null,thoughts,reply:text(answer.data.message.content),endSeq:end.seq,terminal:end.data.reason},row,effectiveCharge:chargeFor(row)};
  }
  await submit(samples.estimated);await submit(samples.reported);const reported=await settle(samples.reported);
  const beforeRelease={a:cost.listRequests(routes.a.scope),b:cost.listRequests(routes.b.scope)};
  assert.equal(beforeRelease.a.length,0);assert.deepEqual(beforeRelease.b,[reported.row]);record('release-held-response',samples.estimated);releaseA.resolve();
  const estimated=await settle(samples.estimated);await submit(samples.missing);const missing=await settle(samples.missing);
  const summaries={},ledgers={};const stored=JSON.parse(await readFile(statePath,'utf8'));assert.equal(stored.requests.length,3);
  for(const [k,r]of Object.entries(routes)){
    const rows=cost.listRequests(r.scope);assert.deepEqual(rows,stored.requests.filter(v=>v.scope.sessionId===r.scope.sessionId));
    summaries[k]=cost.summary(r.scope);assert.deepEqual(cost.summaryForSession(r.scope.sessionId),summaries[k]);
    ledgers[k]=rows.map(v=>({id:v.id,accountId:v.accountId,sessionId:v.scope.sessionId}));assert.equal(r.gets,1);assert.equal(r.posts,k==='a'?2:1);
  }
  assert.equal(host.network.blocked,0);const proof={model,catalogs,trace,beforeRelease,cases:{estimated,reported,missing},ledgers,summaries,
    received:Object.fromEntries(Object.entries(routes).map(([k,r])=>[k,{authenticatedDirectoryGets:r.gets,modelPosts:r.posts,port:r.port}])),blocked:host.network.blocked};
  const raw=JSON.stringify(proof,null,2)+'\n';for(const r of Object.values(routes))assert.ok(!raw.includes(r.token));await save('observations.json',raw);return hash(raw);
}
try{const digest=await run();console.log('GXDE_F068_RECEIPT '+digest);}catch(error){const match=String((bad??error).stack).match(/deepseek-compatible-accounts-host\.mjs:(\d+)/);
  console.error('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+(match?.[1]??'host'));process.exitCode=1;}
finally{releaseA.resolve();try{await host?.close();}finally{await Promise.all(servers.filter(s=>s.listening).map(s=>new Promise(done=>{s.close(done);s.closeAllConnections();})));}}
