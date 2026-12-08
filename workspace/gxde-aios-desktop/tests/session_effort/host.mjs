// Acceptance fixture: observe the installed web recipe, not an in-process model adapter.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { once } from 'node:events';
import { readFile, writeFile, mkdir, readlink } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';

const emit = process.stdout.write.bind(process.stdout);
for (const stream of [process.stdout, process.stderr]) stream.write = (_s, enc, cb) => {
  if (typeof enc === 'function') enc(); else cb?.(); return true;
};
const line = value => new Promise((resolve, reject) => emit(JSON.stringify(value)+'\n', e => e ? reject(e) : resolve()));
const provider = 'effort-local', capable = 'paper', twin = 'stone', plain = 'plain-thinking';
const values = {low:'low',high:'high',off:null};
const rows = [{id:capable,name:'Paper',reasoningEfforts:values},{id:twin,name:'Stone',reasoningEfforts:values},
  {id:plain,name:'Plain Thinking',reasoningEfforts:false}];
const titles={A:'Effort A',B:'Effort B'}, ids={}, receipts=[], writes=[], prompts=[], operators=new Set();
const ref='GXDE_ACCEPTANCE_EFFORT', secret=randomUUID();
const hash = x => createHash('sha256').update(x).digest('hex');
const pick=(obj,keys)=>Object.fromEntries(keys.filter(k=>Object.hasOwn(obj??{},k)).map(k=>[k,obj[k]]));
const text = content => typeof content==='string' ? content : (content??[]).filter(p=>p.type==='text').map(p=>p.text).join('');
const effortKeys=['reasoning_effort','reasoning','thinking','thinking_budget','thinking_token_budget','chat_template_args','chat_template_kwargs'];
const routeKeys=['provider','model','reasoningEffort'];
let server, host, rpc, boot, failure, phase='isolation';
function observedError(e){return {phase,code:String(e.code??e.name).replace(/[^\w.-]/g,'').slice(0,60),line:e.stack?.match(/host\.mjs:(\d+)/)?.[1]};}
async function receive(req,res){
  assert.equal(req.socket.remoteAddress,'127.0.0.1');
  assert.equal(req.headers.authorization==='Bearer '+secret,true); assert.equal(req.headers.cookie,undefined);
  if(req.method==='GET' && req.url==='/v1/models'){
    res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify({data:rows.map(r=>({id:r.id}))}));return;
  }
  assert.equal(req.method,'POST');assert.equal(req.url,'/v1/chat/completions');
  let size=0;const chunks=[];for await(const part of req){size+=part.length;assert.ok(size<=1024*1024);chunks.push(part);}
  const raw=Buffer.concat(chunks,size), body=JSON.parse(raw); assert.ok(!raw.includes(secret));
  const userMessages = body.messages.filter(m => m.role === 'user').map(m => text(m.content));
  const tags = prompts.filter(p => p.origin === 'desktop' && !receipts.some(r => r.tag === p.tag)
    && userMessages.some(s => s.split('\n').some(line => line.trim() === p.tag))).map(p => p.tag);
  const row = {tag: tags.length === 1 ? tags[0] : null, model:body.model, fields:pick(body,effortKeys),
    bodyKeys:Object.keys(body).sort(), userShape:userMessages.map(s => ({bytes:Buffer.byteLength(s), sha256:hash(s)})),
    sha256:hash(raw), bytes:size, finished:false};
  receipts.push(row);
  assert.equal(tags.length, 1, 'unattributed model request');
  const tag = tags[0]; assert.equal(receipts.filter(r => r.tag === tag).length, 1, 'duplicate model request');
  assert.equal(body.stream, true, 'non-streaming model request');
  const event=(delta,finish_reason,usage)=>'data: '+JSON.stringify({id:'owned-completion-'+receipts.length,object:'chat.completion.chunk',created:1700000000,model:body.model,choices:[{index:0,delta,finish_reason}],...(usage?{usage}:{})})+'\n\n';
  const finished=once(res,'finish');res.writeHead(200,{'content-type':'text/event-stream'}).end(event({role:'assistant',content:'Ack '+tag},null)+event({},'stop',{prompt_tokens:8,completion_tokens:2,total_tokens:10})+'data: [DONE]\n\n');await finished;row.finished=true;
}
function observeQt(req,res){
  const path=req.url?.split('?',1)[0];if(req.method!=='POST'|| !['/api/session/selectModel','/api/session/prompt'].includes(path))return;
  const chunks=[];let size=0,row;req.on('data',chunk=>{size+=chunk.length;if(size<=1024*1024)chunks.push(chunk);});
  req.once('end',()=>{try{
    assert.ok(size<=1024*1024);const f=JSON.parse(Buffer.concat(chunks)),q=f.payload.args.request;
    assert.equal('/api/'+f.method,path);assert.ok(typeof f.rpcId==='string');
    row={rpcId:f.rpcId,origin:operators.has(f.rpcId)?'fixture':'desktop',sessionId:q.sessionId,
      ...(path.endsWith('/selectModel')?{selection:pick(q,routeKeys),keys:Object.keys(q).sort()}:{requestId:q.requestId,tag:text(q.content)})};
    (path.endsWith('/selectModel')?writes:prompts).push(row);
  }catch(e){failure??=observedError(e);}});res.once('finish',()=>{if(row)row.status=res.statusCode;});
}
async function snapshot(){
  const sessions={};for(const [k,sessionId] of Object.entries(ids)){
    const {values}=await rpc('session/projections',{request:{sessionId}});
    const {records,hasMore}=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}});assert.equal(hasMore,false);
    const es=records.filter(x=>x.type==='event').map(x=>x.event), last=t=>es.findLast(x=>x.type===t)?.data;
    const user=es.findLast(x=>x.type==='user/message'&&x.data.source?.kind==='user')?.data;
    const msg=last('assistant/message')?.message;
    const end = last('turn/end')?.reason;
    sessions[k]={next:values.modelSelection?.next??null,lastUsed:values.modelSelection?.lastUsed??null,
      header:pick(last('request/header')?.header?.config,routeKeys),lastUser:user?{tag:text(user.content),id:user.source.rpcId}:null,
      answer:msg?text(msg.content):null,end:end?.kind??null,endCode:end?.error?.code??null,
      turns:es.filter(e=>e.type==='turn/end').length};
  }
  return {sessions,writes,prompts,receipts,failure:failure ?? null};
}
async function main(){
  assert.equal(process.cwd(),'/work/host');assert.equal(process.env.DSH_HOME,'/work/host/dsh');
  for(const ns of ['net','mnt','pid'])assert.notEqual(await readlink('/proc/self/ns/'+ns),process.env['GXDE_DISTRIBUTION_OUTER_'+ns.toUpperCase()]);
  process.umask(0o077);server=createServer((q,s)=>receive(q,s).catch(e=>{failure??=observedError(e);if(!s.headersSent)s.writeHead(400);s.end();}));
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
  const overlay='/work/host/effort.patch.json';await writeFile(overlay,JSON.stringify([
    {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
    {id:'session-controller',config:{nativeOpen:false}},
    ...['ds-harness-remote','gxde-plugin-remote-companion','session-title-llm','session-title-first-prompt-llm','session-title-all-prompts'].map(id=>({id,disabled:true})),
    {id:'llm-pi-ai',config:{providers:{[provider]:{displayName:'Effort lab',api:'openai-completions',baseURL:origin+'/v1',apiKeyEnv:ref,
      compat:{supportsReasoningEffort:true},timeoutMs:6000,retryPolicy:{mode:'normal',maxRetries:0},
      // Keep the stock model-switch compaction headroom and retained history within this synthetic model window.
      models:rows.map(r=>({...r,input:['text'],maxTokens:128,contextWindow:262144}))}}}},
    {id:'agent-default-model',config:{provider,model:capable}}
  ]),{mode:0o600});
  phase='managed-start';const manifest=JSON.parse(await readFile('/runtime/gxde-host-runtime.json','utf8'));
  assert.equal(manifest.entry,'scripts/start-host.mjs');assert.equal(manifest.versions['@deepseek-ai/dsh'],'0.2.2-rc.1');
  const {startHost}=await import('/runtime/scripts/start-host.mjs');host=await startHost({args:['--port','0'],patchFiles:[overlay]});
  const {ctx}=host;const profile=ctx.get('profileContext');assert.equal(profile.name,'web');assert.ok(profile.startedBundles.includes('@deepseek-ai/dsh-base'));
  const address=new URL(ctx.get('webApp').getAdvertisedUrl());assert.equal(address.hostname,'127.0.0.1');boot=ctx.get('connection').authenticatedUrl(address.href);
  const login=await fetch(boot,{redirect:'manual'});const cookie=login.headers.getSetCookie().find(v=>v.startsWith('dsh-auth-'))?.split(';',1)[0];assert.ok(cookie);await login.body?.cancel();
  rpc=async(method,args={})=>{
    const rpcId=randomUUID();operators.add(rpcId);
    const res=await fetch(new URL('/api/'+method,address),{method:'POST',redirect:'error',signal:AbortSignal.timeout(8000),headers:{cookie,'content-type':'application/json'},body:JSON.stringify({type:'client-request',method,rpcId,payload:{args}})});
    const frame=await res.json();assert.equal(res.status,200);assert.equal(frame.rpcId,rpcId);if(!frame.result.ok){const e=new Error('native-operation-refused');e.code=frame.result.error?.code;throw e;}return frame.result.value;
  };
  phase='owned-sessions';await rpc('credentials/set',{ref,value:secret});const dir='/work/host/project';await mkdir(dir,{mode:0o700});
  const {workspace}=await rpc('workspace/create',{request:{path:dir}});
  const group=(await rpc('session/modelCatalog')).groups.find(g=>g.id===provider);assert.ok(group);
  const catalog=Object.fromEntries(group.models.map(m=>[m.id,m.reasoning??null]));
  for(const m of [capable,twin])assert.deepEqual(catalog[m]?.efforts.map(e=>e.id),['off','low','high']);assert.equal(catalog[plain],null);
  for(const k of ['A','B']){
    const {sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}});ids[k]=sessionId;
    await rpc('session/rename',{request:{sessionId,title:titles[k]}});await rpc('session/selectModel',{request:{sessionId,provider,model:capable}});
  }
  ctx.webServer.server.prependListener('request',observeQt);
  phase='operator';await line({ready:true,launchUrl:boot,ids,titles,provider,capable,twin,plain,catalog,profile:profile.name,baseBundle:true});
  const input=createInterface({input:process.stdin,terminal:false});for await(const cmd of input){
    if(cmd==='quit'){await line({stopping:true});break;}
    if(cmd==='switch-open-menu')await rpc('session/selectModel',{request:{sessionId:ids.A,provider,model:twin,reasoningEffort:'off'}});
    else assert.equal(cmd,'observe');
    const current=await snapshot();
    if(failure){await writeFile('/receipts/failed-observation.json',JSON.stringify(current,null,2)+'\n',{mode:0o600});throw Object.assign(new Error('receiver-failed'),{code:failure.code});}
    await line(current);
  }
}
try{await main();}catch(error){process.exitCode=1;await line({error:observedError(error),receiverError:failure});}finally{
  if(server?.listening){const ended=once(server,'close');server.close();server.closeAllConnections();await ended;}
  if(host)await host.shutdown.shutdown(process.exitCode||0);
}
