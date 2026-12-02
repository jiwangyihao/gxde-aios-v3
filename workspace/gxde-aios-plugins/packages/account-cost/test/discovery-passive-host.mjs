// Only the model directory is a fixture. DSH, its authenticated RPC, credentials, accounts and live session are real.
import assert from 'node:assert/strict';
import {createHash,randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile,stat} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';

const names=['a','b','anthropic','gemini'];
const token=Object.fromEntries(names.map(n=>[n,randomUUID()])),ref=n=>'GXDE_PRIVATE_DISCOVERY_'+n.toUpperCase();
const provider=k=>'private-discovery-'+k, account=k=>'account-'+k;
const pinned='selected-before-discovery',alternative='selectable-but-inactive';
const echo='directory-refusal-'+randomUUID();let phase='setup',host,plan,receiverFault;
const requests=[];
const server=createServer((req,res)=>{try{
  assert.ok(plan?.steps.length,'Unexpected directory or inference request');
  const {path,auth,status,body,cursor,version}=plan.steps.shift(),key=token[plan.owner];
  const u=new URL(req.url,'http://127.0.0.1');assert.equal(req.method,'GET');assert.equal(u.pathname,path);assert.equal(req.headers.cookie,undefined);
  assert.ok(req.headers.authorization===(auth==='bearer'?'Bearer '+key:undefined),'Bearer identity mismatch');
  assert.ok(req.headers['x-api-key']===(auth==='x-api-key'?key:undefined),'Anthropic identity mismatch');
  assert.ok(u.searchParams.get('key')===(auth==='query'?key:null),'Gemini identity mismatch');
  assert.equal(req.headers['anthropic-version'],version);
  const args=[...(auth==='query'?['key']:[]),...(cursor?[cursor[0]]:[])].sort();assert.deepEqual([...u.searchParams.keys()].sort(),args);
  if(cursor)assert.equal(u.searchParams.get(cursor[0]),cursor[1]);
  requests.push({case:plan.name,method:req.method,path,status,accountId:account(plan.owner),credentialMatched:true,auth,queryKeys:args,cursor:cursor??null,
    anthropicVersion:version??null,profileHeader:req.headers['x-fixture-catalog']??null});
  res.writeHead(status,{'content-type':'application/json'}).end(JSON.stringify(body));
}catch(e){receiverFault=e;res.writeHead(400).end();}});
const row=(path,auth,status,body,extra={})=>({path,auth,status,body,...extra});
const plain=(body,status=200)=>row('/open/v1/models','bearer',status,body);
const anth=(auth,status,body,extra={})=>row('/claude/v1/models',auth,status,body,{version:'2023-06-01',...extra});
const gem=(body,cursor)=>row('/gem/v1beta/models','query',200,body,cursor?{cursor:['pageToken',cursor]}:{});
async function fileSummary(path){const [bytes,s]=await Promise.all([readFile(path),stat(path,{bigint:true})]);
  return {sha256:createHash('sha256').update(bytes).digest('hex'),identity:[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].map(String)};}
async function main(){
  const root=await contextHome(),statePath=join(root.home,'discovery-accounts.json');
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port;
  const openBase=origin+'/open/v1',routes=Object.fromEntries(['a','b'].map(k=>[provider(k),{api:'openai-completions',baseURL:openBase,apiKeyEnv:ref(k),
    models:[{id:pinned},{id:alternative}],headers:{'x-fixture-catalog':k},retryPolicy:{mode:'normal',maxRetries:0}}]));
  const initial={provider:provider('a'),model:pinned};
  try{
    host=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'agent-default-model',config:initial},{id:'llm-pi-ai',config:{providers:routes}},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{hostId:'owned-discovery-host',statePath}}]}]});
    const {ctx,rpc,rpcFrame}=host,service=ctx.gxdeAccountCost,profilePath=ctx.settings.documentPath;assert.ok(service);
    for(const k of names){await ctx.credentials.set(credentialRef(ref(k)),token[k]);
      service.saveAccount({id:account(k),name:'Same account name',providerId:'shared brand',protocol:k==='anthropic'||k==='gemini'?k:'openai',
        baseUrl:k==='anthropic'?origin+'/claude':k==='gemini'?origin+'/gem':openBase,credentialRef:ref(k),
        ...(['a','b'].includes(k)?{nativeProvider:provider(k)}:{}),models:[{id:pinned}]});}
    const {workspace}=await rpc('workspace/create',{request:{path:root.workspace}});const workspaceId=workspace.workspaceId;
    const create=()=>rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
    const {sessionId}=await create(),{agent}=await ctx.sessionController.resolveAgent(sessionId);
    assert.deepEqual(agent.model.current(),initial);const scope={hostId:service.hostId,workspaceId,sessionId};
    service.saveRoute(scope,account('a'),pinned);const directory=await rpc('llm/listConfigurableProviders');
    const sections=Object.fromEntries(['a','b'].map(k=>{const owner=directory.find(o=>o.provider===provider(k));assert.ok(owner?.declared);return [k,owner.settingsNs];}));
    let changes=0;const off=service.onChange(()=>{changes++;});
    async function observe(){const [disk,profile,state]=await Promise.all([fileSummary(statePath),fileSummary(profilePath),rpc('session/state',{request:{sessionId}})]);
      return {accountsFile:disk,profileFile:profile,lists:service.listAccounts().map(a=>({id:a.id,models:a.models.map(m=>m.id)})),route:service.getRoute(scope),
        active:agent.model.current(),defaultModel:ctx.agentDefaultModel.currentSelection(),cursor:state.cursor,running:state.running,accountChangeNotices:changes};}
    const baseline=await observe();assert.deepEqual(baseline.defaultModel,initial);assert.equal(baseline.running,false);const cases={};
    async function exercise(name,owner,steps,expected,entry='plugin'){
      phase=name;plan={name,owner,steps:[...steps]};const first=requests.length,before=await observe();assert.deepEqual(before,baseline);
      let result,error,frame;try{
        if(entry==='native'){
          const f=await rpcFrame('llm/discoverModels',{settingsNs:sections[owner],request:{provider:provider(owner),baseURL:openBase,api:'openai-completions'}});
          frame={type:f.type,rpcId:f.rpcId,ok:f.result.ok,code:f.result.ok?null:f.result.error.code};if(f.result.ok)result=f.result.value;else error=f.result.error.code;
        }else result=await service.discoverModels(account(owner));
      }catch(e){error=e.message;}
      if(receiverFault)throw receiverFault;assert.equal(plan.steps.length,0);plan=undefined;
      if(typeof expected==='string'){assert.equal(error,expected);assert.equal(result,undefined);}
      else {assert.equal(error,undefined);assert.deepEqual(result.map(m=>m.id),expected);}
      const after=await observe();assert.deepEqual(after,before);const received=requests.slice(first);
      if(entry==='native')assert.ok(received.every(x=>x.profileHeader===owner));else assert.ok(received.every(x=>x.profileHeader===null));
      cases[name]={entry,accountId:account(owner),received,result:result??null,error:error??null,frame:frame??null,before,after};
    }
    try{
      await exercise('a-success','a',[plain({data:[{id:alternative},{id:'new-a'},{id:alternative}]})],[alternative,'new-a']);
      await exercise('a-updated','a',[plain({data:[{id:'new-a-next'}]})],['new-a-next']);
      await exercise('b-success','b',[plain({data:[{id:'new-b'}]})],['new-b']);
      await exercise('empty','a',[plain({data:[]})],[]);
      await exercise('b-refused','b',[plain({error:echo},403)],'account-cost: model discovery HTTP 403');
      await exercise('anthropic-paged','anthropic',[anth('x-api-key',200,{data:[{id:'c1'}],has_more:true,last_id:'next-c'}),
        anth('x-api-key',200,{data:[{id:'c1'},{id:'c2'}],has_more:false},{cursor:['after_id','next-c']})],['c1','c2']);
      await exercise('anthropic-refused','anthropic',[anth('x-api-key',401,{error:echo}),anth('bearer',403,{error:echo})],'account-cost: model discovery HTTP 403');
      await exercise('gemini-paged','gemini',[gem({models:[{name:'models/g1'}],nextPageToken:'next-g'}),gem({models:[{name:'models/g1'},{name:'models/g2'}]},'next-g')],['g1','g2']);
      await exercise('account-not-saved','not-saved',[],'account-cost: account not found');
      await exercise('native-success','a',[plain({data:[{id:alternative},{id:'native-only'}]})],[alternative,'native-only'],'native');
      await exercise('native-empty','a',[plain({data:[]})],[],'native');
      await exercise('native-refused','b',[plain({error:echo},403)],'llm/model-discovery-rejected','native');
      phase='new-session';const {sessionId:other}=await create();assert.notEqual(other,sessionId);const otherActive=(await ctx.sessionController.resolveAgent(other)).agent.model.current();
      assert.deepEqual(otherActive,initial);assert.equal(changes,0);assert.equal(host.network.blocked,0);
      const report={dsh:'0.2.2-rc.1',node:process.version,sessionId,baseline,cases,afterNewSession:{sessionId:other,selection:otherActive},
        blockedOperations:host.network.blocked,limits:'Plugin and authenticated native client/Host only. No Qt button, inference, real provider, account activation or explicit adoption.'};
      const encoded=JSON.stringify(report);for(const secret of [...Object.values(token),echo])assert.ok(!encoded.includes(secret),'Private directory data escaped');return report;
    }finally{off();}
  }finally{try{await host?.close();}finally{if(server.listening)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{const report=await main();console.log('GXDE_PASSIVE_DISCOVERY '+JSON.stringify(report));}
catch(e){const line=String(e?.stack).match(/discovery-passive-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'').slice(0,14)+'\n');process.exitCode=1;}
