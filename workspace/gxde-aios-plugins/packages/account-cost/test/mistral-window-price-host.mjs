// Two private data-plane accounts; the canonical Mistral account is for offline quoting only.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, stat, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join, resolve} from 'node:path';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {getBuiltinModels} from '@earendil-works/pi-ai/providers/all';
import {providerUsage} from 'gxde-plugin-account-cost';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const model = 'mistral-large-4', older = 'mistral-large-2512', display = 'Mistral Large';
const tariff = {currency:'CAD', source:'Owned price-only account, local CAD per million tokens', input:12, output:48, cachedRead:3, cachedWrite:6};
const accounts = {
  window: {provider:'mistral', cap:97, directory:[{id:model, display_name:display, max_context_length:122880,
    max_output_tokens:3072, price_description:'Owned directory text: USD 71 per million; not an account tariff.'}, {id:older}]},
  price: {provider:'f064-local-price', cap:151, directory:[{id:model, display_name:display, max_output_tokens:2048}]},
};
const out = resolve(process.argv[2]), hash = b => createHash('sha256').update(b).digest('hex');
for (const [key,a] of Object.entries(accounts)) Object.assign(a, {id:'f064-'+key, ref:'GXDE_F064_REF_'+key.toUpperCase(),
  secret:randomUUID(), requestId:randomUUID(), gets:0, posts:0});
const markers = Object.fromEntries(Object.entries(accounts).map(([key,a]) => [key, 'Window and price sample '+a.requestId]));
const keep = async (name,bytes) => {
  const b = Buffer.isBuffer(bytes) ? bytes : Buffer.from(bytes);
  for (const a of Object.values(accounts)) assert.ok(!b.includes(a.secret), 'Credential in retained payload');
  await writeFile(join(out,name),b,{flag:'wx',mode:0o600});
  return {file:name,bytes:b.length,sha256:hash(b)};
};
const flat = content => typeof content==='string' ? content : content.filter(b=>b.type==='text').map(b=>b.text).join('');
const peers = [], arrivals = {}, directories = {};
let host, fault, phase = 'isolation';
async function receive(key,req,res) {
  const a = accounts[key];
  assert.equal(req.socket.remoteAddress,'127.0.0.1');assert.equal(req.socket.localPort,a.port);
  assert.ok(req.headers.authorization==='Bearer '+a.secret && !req.headers.cookie,'Unexpected private credential');
  if (req.method==='GET' && req.url==='/v1/models') {
    assert.equal(++a.gets,1);const raw=JSON.stringify({data:a.directory});
    directories[key]={receivedAt:new Date().toISOString(),authenticated:true,artifact:await keep(key+'-directory.json',raw)};
    res.writeHead(200,{'content-type':'application/json'}).end(raw);return;
  }
  assert.equal(req.method,'POST');assert.equal(req.url,'/v1/chat/completions');assert.equal(++a.posts,1);
  const chunks=[];let size=0;for await (const c of req) {size+=c.length;assert.ok(size<=256*1024);chunks.push(c);}
  const bytes=Buffer.concat(chunks,size),body=JSON.parse(bytes),users=body.messages.filter(m=>m.role==='user').map(m=>flat(m.content));
  assert.equal(users.reduce((count,t)=>count+t.split(markers[key]).length-1,0),1);
  assert.ok(!users.some(t=>Object.entries(markers).some(([k,v])=>k!==key&&t.includes(v))));
  assert.equal(body.model,model);assert.equal(body.stream,true);assert.equal(body.max_tokens,a.cap);
  const usage={prompt_tokens:60,completion_tokens:15,total_tokens:75,prompt_tokens_details:{cached_tokens:20,cache_write_tokens:key==='price'?4:0}};
  const reply='Received '+a.requestId;
  const event=(delta,stop,extra={})=>'data: '+JSON.stringify({id:'owned-'+a.requestId,object:'chat.completion.chunk',model,
    choices:[{index:0,delta,finish_reason:stop}],...extra})+'\n\n';
  const sse=event({role:'assistant',content:reply},null)+event({},'stop',{usage})+'data: [DONE]\n\n';
  const [input,output]=await Promise.all([keep(key+'-request.json',bytes),keep(key+'-response.sse',sse)]);
  arrivals[key]={account:a.id,port:a.port,path:req.url,authenticated:true,requestId:a.requestId,receivedAt:new Date().toISOString(),input,output,reply};
  res.writeHead(200,{'content-type':'text/event-stream'}).end(sse);
}

async function run() {
  const isolation=await contextHome(),state=join(isolation.home,'accounts.json');
  assert.equal((await stat(out)).mode&0o077,0);
  for(const k of ['DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS'])assert.equal(process.env[k],undefined);
  const providers={};
  for(const [key,a] of Object.entries(accounts)) {
    const server=createServer((req,res)=>{void receive(key,req,res).catch(e=>{fault??=e;if(!res.headersSent)res.writeHead(400);res.end();});});
    peers.push(server);server.listen(0,'127.0.0.1');await once(server,'listening');a.port=server.address().port;a.origin='http://127.0.0.1:'+a.port;
    const list=key==='window'?[{id:model,name:display,contextWindow:81920,maxTokens:a.cap},{id:older,maxTokens:137}]:[{id:model,name:display,maxTokens:a.cap}];
    providers[a.provider]={api:'openai-completions',baseURL:a.origin+'/v1',apiKeyEnv:a.ref,models:list,
      ...(key==='price'?{defaultContextWindow:50000}:{}),compat:{supportsStore:false,supportsDeveloperRole:false,supportsReasoningEffort:false,maxTokensField:'max_tokens'},
      retryPolicy:{mode:'normal',maxRetries:0},timeoutMs:5000};
  }
  assert.notEqual(accounts.window.port,accounts.price.port);
  const profile=prepareProfile('web');
  await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:'llm-pi-ai',disabled:true},{insert:[
    {id:'f064-compatible',name:'@deepseek-ai/dsh-llm-pi-ai',config:{providers}},
    {id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:state}}]}]),{mode:0o600});
  phase='host';host=await startContextHost({...isolation,allowedOrigins:Object.values(accounts).map(a=>a.origin),patches:[
    {id:'agent-default-model',config:{provider:accounts.window.provider,model}},{id:'preset-standard',config:{id:'standard',name:'F064 private session',
      plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}}]});
  const {ctx,rpc}=host,cost=ctx.gxdeAccountCost;
  const installed=Object.fromEntries(getBuiltinModels('mistral').filter(m=>m.id===model||m.id===older).map(m=>[m.id,{
    id:m.id,provider:m.provider,installedApi:m.api,contextWindow:m.contextWindow,maxOutputTokens:m.maxTokens}]));
  const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:isolation.workspace}}),cases={};
  for(const [key,a] of Object.entries(accounts)) {
    phase=key+'-directory';await ctx.credentials.set(credentialRef(a.ref),a.secret);
    cost.saveAccount({id:a.id,name:display,providerId:'mistral',nativeProvider:a.provider,protocol:'openai',baseUrl:a.origin+'/v1',credentialRef:a.ref,
      billing:'none',models:key==='price'?[{id:model,pricing:tariff}]:[]});
    const adopted=await cost.refreshModels(a.id),window=await cost.readModelWindow(a.id,model);
    const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}}),scope={hostId:cost.hostId,workspaceId,sessionId};
    cost.saveRoute(scope,a.id,model);const {selected}=await cost.applyRoute(scope);assert.deepEqual(selected,{provider:a.provider,model});
    phase=key+'-prompt';assert.ok((await rpc('session/prompt',{request:{sessionId,requestId:a.requestId,mode:'queue',content:[{type:'text',text:markers[key]}]}})).accepted);
    const idle=await rpc('session/wait',{request:{sessionId,timeoutMs:5500}});if(fault)throw fault;assert.equal(idle.reason,'idle');
    const page=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}});assert.ok(!page.hasMore);
    const log=page.records.filter(r=>r.type==='event').map(r=>r.event),one=t=>log.findLast(e=>e.type===t);
    const user=log.find(e=>e.type==='user/message'&&e.data.source?.rpcId===a.requestId),answer=one('assistant/message'),end=one('turn/end');
    const header=one('request/header'),context=one('request/context');
    assert.ok(user&&answer&&end&&header&&context&&user.seq<answer.seq&&context.seq<answer.seq&&header.seq<answer.seq&&answer.seq<end.seq);
    assert.equal(flat(user.data.content),markers[key]);assert.equal(flat(answer.data.message.content),arrivals[key].reply);assert.equal(end.data.reason.kind,'completed');
    assert.equal(answer.data.message.source.provider,a.provider);assert.equal(answer.data.message.source.model,model);
    assert.equal(context.data.provider,a.provider);assert.equal(context.data.model,model);assert.equal(context.data.contextWindow,window.runtimeWindow);
    const pressure=(await rpc('session/projections',{request:{sessionId}})).values.contextPressure;assert.equal(pressure.contextWindow,window.runtimeWindow);
    const records=cost.listRequests(scope);assert.equal(records.length,1);const [row]=records;assert.equal(row.accountId,a.id);assert.equal(row.native.seq,answer.seq);
    assert.equal(row.model,model);assert.equal(row.scope.sessionId,sessionId);assert.equal(row.reported,null);
    const sse=await readFile(join(out,arrivals[key].output.file),'utf8');const usages=sse.split('\n').filter(l=>l.startsWith('data: {')).map(l=>JSON.parse(l.slice(6))).filter(c=>c.usage);
    assert.equal(usages.length,1);const rawUsage=usages[0].usage;assert.ok(!Object.hasOwn(rawUsage,'cost')&&!Object.hasOwn(rawUsage,'currency'));
    const decoded=providerUsage(adopted,rawUsage);assert.equal(decoded.reported,null);
    cases[key]={scope,selected,window,adopted:adopted.models,receiver:arrivals[key],directory:directories[key],requestedAt:row.requestedAt,
      context:{seq:context.seq,model:context.data.model,provider:context.data.provider,contextWindow:context.data.contextWindow},projectedBudget:pressure.contextWindow,
      rawUsage,decodedUsage:decoded.usage,userSeq:user.seq,answerSeq:answer.seq,endSeq:end.seq,terminal:end.data.reason,item:row,summary:cost.summary(scope)};
    assert.equal(a.gets,1);assert.equal(a.posts,1);
  }
  phase='offline-reference';const reference='offline-reference';
  // No native provider binding or credential is installed for this account. estimateRequest is a local calculation only.
  cost.saveAccount({id:reference,name:'Historical global standard reference',providerId:'mistral',protocol:'openai',baseUrl:'https://api.mistral.ai/v1',
    credentialRef:'F064_QUOTE_WITHOUT_CREDENTIAL',billing:'none',models:[{id:model},{id:older}]});
  const ledgerBefore=await readFile(state),at=Date.parse('2026-12-02T12:00:00Z'),outside=Date.parse('2026-12-03T00:00:00Z');
  const olderWindow=await cost.readModelWindow(accounts.window.id,older);
  const quoteOnlyWindow=await cost.readModelWindow(reference,model);
  const historical=cost.estimateRequest(reference,model,cases.window.decodedUsage,at);
  const writeNotQuoted=cost.estimateRequest(reference,model,cases.price.decodedUsage,at);
  const otherModel=cost.estimateRequest(reference,older,cases.window.decodedUsage,at);
  const afterEvidence=cost.estimateRequest(reference,model,cases.window.decodedUsage,outside);
  const sameInputPrivate=cost.estimateRequest(accounts.window.id,model,cases.window.decodedUsage,at);
  const ledgerAfter=await readFile(state);assert.ok(ledgerAfter.equals(ledgerBefore));
  const rows=JSON.parse(ledgerAfter).requests;assert.equal(rows.length,2);for(const c of Object.values(cases))assert.deepEqual(rows.find(r=>r.scope.sessionId===c.scope.sessionId),c.item);
  const counters=Object.fromEntries(Object.entries(accounts).map(([k,a])=>[k,{gets:a.gets,posts:a.posts}]));
  assert.deepEqual(counters,{window:{gets:1,posts:1},price:{gets:1,posts:1}});assert.equal(host.network.blocked,0);
  const store=await keep('accounts.json',ledgerAfter);
  const proof={installed,cases,olderWindow,reference:{account:reference,nativeProvider:null,window:quoteOnlyWindow,model,older,
    at:new Date(at).toISOString(),outside:new Date(outside).toISOString(),historical,writeNotQuoted,otherModel,afterEvidence,sameInputPrivate,ledgerUnchanged:true},
    counters,store,blocked:host.network.blocked};
  const report=await keep('observations.json',JSON.stringify(proof,null,2)+'\n');return report.sha256;
}
try {const receipt=await run();console.log('GXDE_F064_WINDOW_PRICE '+receipt);}
catch (e) {const frame=String((fault??e)?.stack).match(/mistral-window-price-host\.mjs:(\d+)/);console.error('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+(frame?.[1]??'host'));process.exitCode=1;}
finally {try {await host?.close();} finally {await Promise.all(peers.filter(s=>s.listening).map(s=>new Promise(done=>{s.close(done);s.closeAllConnections();})));}}
