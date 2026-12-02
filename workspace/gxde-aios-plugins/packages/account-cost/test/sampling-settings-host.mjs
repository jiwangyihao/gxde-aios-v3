// The settings client is independent from the fixture HTTP receiver in the Bun test. The two
// invocations boot different Node processes against the same private DSH profile and session.
import assert from 'node:assert/strict';
import {createHash,randomUUID} from 'node:crypto';
import {readFile,stat,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';

const mode=process.argv[2], fixturePath=process.argv[3], ns='llm-pi-ai', provider='private-sampling', model='paper-sampler', ref='GXDE_SAMPLING_TEST';
const route={provider,model}, fields=['temperature','topP','top_p'];let phase='home';
async function fileSnapshot(path){const [b,s]=await Promise.all([readFile(path),stat(path,{bigint:true})]);
  return {sha256:createHash('sha256').update(b).digest('hex'),identity:[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].map(String)};}
async function run(){
  assert.ok(mode==='hot'||mode==='cold');const root=await contextHome(mode==='hot'?'restartable':'reopen');
  const {origin,token}=JSON.parse(await readFile(fixturePath,'utf8'));const endpoint=new URL(origin);
  assert.equal(endpoint.hostname,'127.0.0.1');assert.equal(endpoint.protocol,'http:');assert.ok(endpoint.port);
  const profile=prepareProfile('web'),base=['providers',provider],target=[...base,'models','0'];
  if(mode==='hot'){
    const transport={api:'openai-completions',baseURL:origin+'/v1',apiKeyEnv:ref,retryPolicy:{mode:'normal',maxRetries:0}};
    await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:ns,config:{providers:{
      [provider]:{...transport,models:[{id:model,name:'Paper sampler',contextWindow:48000,maxTokens:41},{id:'historical',maxTokens:29,temperature:0.12,topP:0.18}]},
      openai:{baseURL:origin+'/v1',apiKeyEnv:ref}}}},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:join(root.home,'accounts.json')}}]}]),{mode:0o600});
  }
  phase='boot';const h=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'agent-default-model',config:route},
    {id:'preset-standard',config:{id:'standard',name:'Owned sampling',plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Reply briefly.',complete:true,includeRuntimeContext:false}}]}}]});
  try{
    const {ctx,rpc,rpcFrame}=h;assert.ok(ctx.gxdeAccountCost && ctx.settings.writable);assert.equal(ctx.settings.documentPath,profile.patchPath);
    if(mode==='hot')await ctx.credentials.set(credentialRef(ref),token);
    const descriptor=async()=>(await rpc('settings/describe')).namespaces.find(s=>s.ns===ns);
    const visible=s=>({revision:s.revision,rows:s.value.providers[provider].models.map(m=>Object.fromEntries(['id','maxTokens',...fields].filter(k=>Object.hasOwn(m,k)).map(k=>[k,m[k]]))),
      routeFields:fields.filter(k=>Object.hasOwn(s.value.providers[provider],k))});
    const snapshot=async()=>({settings:visible(await descriptor()),file:await fileSnapshot(profile.patchPath)});
    async function mutate(ops){const {revision}=await descriptor();return rpcFrame('settings/mutate',{ns,expectedRevision:revision,ops});}
    const evidence={mode,pid:process.pid,node:process.version,ns,writes:{}};
    async function success(label,ops){phase=label;const before=await snapshot(),f=await mutate(ops);assert.equal(f.result.ok,true,f.result.error?.code);
      const after=await snapshot();assert.ok(after.settings.revision>before.settings.revision);assert.notEqual(after.file.sha256,before.file.sha256);
      evidence.writes[label]={rpcId:f.rpcId,ok:true,ops,before,after};}
    async function refused(label,field,method,args){phase=label;const before=await snapshot();const f=await rpcFrame(method,{ns,expectedRevision:before.settings.revision,...args});
      assert.equal(f.result.ok,false);const {code,message}=f.result.error;assert.equal(code,'settings/rejected');assert.ok(message.includes(field) && message.includes('saved sampling setting'),message);
      const after=await snapshot();assert.deepEqual(after,before);evidence.writes[label]={rpcId:f.rpcId,method,ok:false,field,code,message,before,after};}
    const set=(path,value)=>({op:'set',path,value});const path=k=>[...target,k];
    if(mode==='hot'){
      phase='old-read';const initial=await snapshot();assert.deepEqual(initial.settings.rows[1],{id:'historical',maxTokens:29,temperature:0.12,topP:0.18});
      evidence.historical={before:initial};await success('repair-old',['temperature','topP'].map(k=>({op:'unset',path:[...base,'models','1',k]})));
      evidence.historical.after=await snapshot();assert.deepEqual(evidence.historical.after.settings.rows[1],{id:'historical',maxTokens:29});
      await success('save-cap',[set(path('maxTokens'),73)]);
      await refused('row-temperature','temperature','settings/mutate',{ops:[set(path('temperature'),0.31)]});
      await refused('row-top-p','topP','settings/mutate',{ops:[set(path('topP'),0.73)]});
      await refused('snake-case','top_p','settings/mutate',{ops:[set(path('top_p'),0.73)]});
      await refused('atomic','temperature','settings/mutate',{ops:[set(path('maxTokens'),17),set(path('temperature'),0)]});
      await refused('route-temperature','temperature','settings/update',{patch:{providers:{[provider]:{temperature:0.31}}}});
      const shipped=(await ctx.llm.listModels('openai'))[0].id;
      await refused('catalog-override','topP','settings/mutate',{ops:[set(['providers','openai','modelOverrides',shipped,'topP'],0.73)]});
    }
    phase='effective';evidence.persisted=await snapshot();assert.deepEqual(evidence.persisted.settings.rows,[{id:model,maxTokens:73},{id:'historical',maxTokens:29}]);
    assert.deepEqual(evidence.persisted.settings.routeFields,[]);
    let sessionId=process.argv[4];if(mode==='hot'){const {workspace}=await rpc('workspace/create',{request:{path:root.workspace}});({sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}}));}
    assert.ok(sessionId);evidence.sessionId=sessionId;const {agent}=await ctx.sessionController.resolveAgent(sessionId);assert.deepEqual(agent.model.current(),route);
    phase='prompt';const requestId=randomUUID(),marker='sampling-'+mode+'-'+requestId,reply='Ack '+marker;
    const cursor=(await rpc('session/state',{request:{sessionId}})).cursor;
    assert.ok((await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}})).accepted);
    assert.equal((await rpc('session/wait',{request:{sessionId,timeoutMs:5500}})).reason,'idle');
    const events=(await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}})).records.filter(r=>r.type==='event').map(r=>r.event);
    const user=events.find(e=>e.seq>cursor && e.type==='user/message' && e.data.source?.rpcId===requestId),answer=events.findLast(e=>e.type==='assistant/message'),end=events.findLast(e=>e.type==='turn/end');
    assert.ok(user && answer?.seq>user.seq && end?.seq>answer.seq);assert.equal(end.data.reason.kind,'completed');assert.equal(answer.data.message.content.map(p=>p.text??'').join(''),reply);
    const header=events.findLast(e=>e.type==='request/header' && e.seq<answer.seq);assert.deepEqual(header.data.header.config,{...route,maxTokens:73});
    evidence.turn={requestId,marker,answerSeq:answer.seq,headerSeq:header.seq,config:header.data.header.config,terminal:end.data.reason.kind};
    if(mode==='hot'){
      // A one-shot caller owns a different contract: explicit temperature reaches this same adapter.
      phase='one-shot';const text='sampling-one-shot-'+randomUUID();let received='',reason;
      for await(const chunk of ctx.llm.stream({...route,temperature:0.31,maxTokens:61,messages:[{role:'user',content:[{type:'text',text}]}],signal:AbortSignal.timeout(4000)})){
        if(chunk.type==='text-delta')received+=chunk.text;else if(chunk.type==='finish')reason=chunk.reason.kind;}
      assert.equal(reason,'stop');assert.equal(received,'Ack '+text);evidence.oneShot={marker:text,temperature:0.31,maxTokens:61,terminal:reason};
    }
    assert.equal(h.network.blocked,0);evidence.blockedOperations=h.network.blocked;return evidence;
  }finally{await h.close();}
}
try{const out=await run();console.log('GXDE_SAMPLING '+JSON.stringify(out));}
catch(e){const line=String(e?.stack).match(/sampling-settings-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'').slice(0,12)+'\n');process.exitCode=1;}
