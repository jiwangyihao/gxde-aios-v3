// One real DSH host. Only the upstream directory and model servers are fixtures, never the adapter or its ledger.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {prepareProfile} from '@deepseek-ai/dsh/profile-boot';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';
import * as mistral from './p1-mistral.mjs';
import * as deepseek from './p1-deepseek.mjs';
import * as kimiZai from './p1-kimi-zai.mjs';

const scenarios=[mistral,deepseek,kimiZai];
const accounts=scenarios.flatMap(m=>m.accounts),byKey=new Map(accounts.map(a=>[a.key,a]));
const native=a=>a.driver==='deepseek';
const ref=a=>'GXDE_P1_'+a.key.replaceAll('-','_').toUpperCase();
const pick=(o,names)=>Object.fromEntries(names.filter(name=>Object.hasOwn(o,name)).map(name=>[name,o[name]]));
const params=['max_tokens','max_completion_tokens','thinking','reasoning_effort','reasoning','thinking_budget','thinking_budget_tokens','output_config','enable_thinking','temperature','top_p','chat_template_kwargs'];
const tokens=new Map(),listings=new Map(),received=[];
let phase='setup',active,listingKey,serverError;

function sendCompletion(res,{id,model,reply,thought,usage}){
  const chunk=(delta,stop,extra={})=>res.write('data: '+JSON.stringify({id,created:1700000000,object:'chat.completion.chunk',model,choices:[{index:0,delta,finish_reason:stop}],...extra})+'\n\n');
  res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-store'});
  if(thought)chunk({role:'assistant',reasoning_content:thought},null);
  chunk({role:'assistant',content:reply},null);chunk({},'stop',{usage});res.end('data: [DONE]\n\n');
}
const server=createServer((req,res)=>{void(async()=>{
  const path=new URL(req.url,'http://127.0.0.1').pathname,parts=/^\/([a-z0-9-]+)\/v1\/(models|messages|chat\/completions)$/.exec(path);
  assert.ok(parts,'Unexpected receiver path');const [,key,operation]=parts,a=byKey.get(key);assert.ok(a);
  const secret=tokens.get(key);assert.ok(secret && !req.headers.cookie);
  assert.ok(native(a)?req.headers['x-api-key']===secret && !req.headers.authorization:req.headers.authorization==='Bearer '+secret && !req.headers['x-api-key'],'Receiver credential mismatch');
  if(native(a))assert.equal(req.headers['anthropic-version'],'2023-06-01');
  if(operation==='models'){
    assert.equal(req.method,'GET');assert.equal(key,listingKey);assert.ok(!listings.has(key));
    listings.set(key,{accountId:key,path,credentialMatched:true,sent:structuredClone(a.directory)});
    res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({data:a.directory}));return;
  }
  assert.ok(active && active.key===key);assert.equal(req.method,'POST');assert.equal(operation,native(a)?'messages':'chat/completions');
  const buffers=[];let size=0;for await(const b of req){size+=b.length;assert.ok(size<=256*1024);buffers.push(b);}
  const body=JSON.parse(Buffer.concat(buffers,size));assert.equal(body.model,active.model);assert.equal(body.stream,true);
  const user=body.messages.filter(m=>m.role==='user').flatMap(m=>typeof m.content==='string'?[m.content]:m.content.filter(b=>b.type==='text').map(b=>b.text));
  assert.equal(user.filter(s=>s.includes(active.marker)).length,1,'Session/request marker did not match');
  assert.equal(++active.count,1,'Additional model request');const options=active.options;
  const wire={accountId:key,sessionId:active.sessionId,requestId:active.requestId,method:req.method,path,model:body.model,credentialMatched:true,params:pick(body,params),requestCount:active.count};
  received.push(wire);
  if(options.rejectField){
    const field=options.rejectField;assert.ok(Object.hasOwn(body,field),'Only reject a field actually received');
    const error={type:'invalid_request_error',param:field,message:'Unsupported field: '+field};Object.assign(wire,{status:400,responseError:error,usage:null});
    res.writeHead(400,{'content-type':'application/json'});res.end(JSON.stringify({error}));return;
  }
  const usage=options.usage??(native(a)?{input_tokens:13,output_tokens:5}:{prompt_tokens:18,completion_tokens:6,total_tokens:24,prompt_tokens_details:{cached_tokens:2,cache_write_tokens:1}});
  Object.assign(wire,{status:200,usage});
  const response={id:'msg_'+active.requestId,model:body.model,reply:active.reply,thought:options.thought,usage};
  if(native(a))deepseek.respondDeepSeek(res,response);else sendCompletion(res,response);
})().catch(e=>{serverError??=e;if(!res.headersSent)res.writeHead(400);res.end();});});

async function main(){
  const root=await contextHome();process.env.XDG_STATE_HOME=join(root.home,'state');await mkdir(process.env.XDG_STATE_HOME,{mode:0o700});
  for(const name of ['DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS'])assert.equal(process.env[name],undefined);
  assert.equal(byKey.size,accounts.length);assert.equal(new Set(accounts.map(a=>a.provider)).size,accounts.length);
  server.listen(0,'127.0.0.1');await once(server,'listening');const origin='http://127.0.0.1:'+server.address().port,base=a=>origin+'/'+a.key+'/v1';let host;
  try{
    const profile=prepareProfile('web'),statePath=join(root.home,'p1-accounts.json');const providers={},inserts=[];
    for(const a of accounts){
      tokens.set(a.key,randomUUID());const config={...a.config,baseURL:base(a),apiKeyEnv:ref(a),models:a.models,retryPolicy:{mode:'normal',maxRetries:0}};
      if(native(a)){
        assert.equal(a.provider,'deepseek-official');inserts.push({id:'p1-native-deepseek',name:'@deepseek-ai/dsh-llm-deepseek-api-key',config});
      }else providers[a.provider]={api:'openai-completions',timeoutMs:6000,...config};
    }
    // Insert the adapter's actual base row. A deployed DSH profile and its /models listing are independent sources.
    inserts.push({id:'p1-compatible-providers',name:'@deepseek-ai/dsh-llm-pi-ai',config:{providers}},
      {id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath}});
    await writeFile(profile.patchPath,JSON.stringify([...profile.patches,{id:'llm-pi-ai',disabled:true},{insert:inserts}]),{mode:0o600});
    phase='boot';host=await startContextHost({...root,allowedOrigins:[origin],patches:[{id:'agent-default-model',config:{provider:accounts[0].provider,model:accounts[0].models[0].id}},
      {id:'preset-standard',config:{id:'standard',name:'P1 isolated sessions',plugins:[{id:'persona',name:'@deepseek-ai/dsh-persona',config:{prefix:'Answer the short test prompt.',complete:true,includeRuntimeContext:false}}]}}]});
    const {ctx,rpc}=host,cost=ctx.gxdeAccountCost;assert.ok(cost);
    for(const a of accounts){phase='directory-'+a.key;
      await ctx.credentials.set(credentialRef(ref(a)),tokens.get(a.key));
      cost.saveAccount({id:a.key,name:'P1 private account',providerId:'P1',nativeProvider:a.provider,protocol:native(a)?'anthropic':'openai',baseUrl:base(a),credentialRef:ref(a),models:a.localModels??[]});
      listingKey=a.key;const adopted=await cost.refreshModels(a.key,AbortSignal.timeout(5000));listingKey=undefined;
      if(serverError)throw serverError;listings.get(a.key).adopted=adopted.models;
    }
    const {groups}=await rpc('session/modelCatalog');
    const {workspace:{workspaceId}}=await rpc('workspace/create',{request:{path:root.workspace}});
    const create=async(key,model)=>{
      const a=byKey.get(key);assert.ok(a);const {sessionId}=await rpc('session/create',{request:{workspaceId,agentPreset:'standard'}});
      const scope={hostId:cost.hostId,workspaceId,sessionId};const route=cost.saveRoute(scope,key,model);return {a,scope,route,sessionId};
    };
    const selected=async({a,scope},model,effort)=>{
      const expected={provider:a.provider,model,...(effort===undefined?{}:{reasoningEffort:effort})},v=(await cost.applyRoute(scope,effort)).selected;
      assert.deepEqual(v,expected);return v;
    };
    const catalogGroup=key=>groups.find(g=>g.id===byKey.get(key).provider);
    const env={
      listing:key=>listings.get(key),catalogGroup,catalog:key=>catalogGroup(key).models,
      window:(key,model)=>cost.readModelWindow(key,model,AbortSignal.timeout(4000)),
      async refuseEffort(key,model,effort){
        phase='refuse-'+key;const s=await create(key,model);await selected(s,model,undefined);
        const {agent}=await ctx.sessionController.resolveAgent(s.sessionId),before=agent.model.current(),requestsBefore=received.length;
        let error;try{await cost.applyRoute(s.scope,effort);}catch(e){error={code:e.code,message:e.message};}
        assert.equal(error?.code,'session/model-unavailable');assert.ok(error.message.includes(effort));
        const after=agent.model.current(),requestsAfter=received.length;assert.deepEqual(after,before);assert.equal(requestsAfter,requestsBefore);
        return {sessionId:s.sessionId,requested:{provider:s.a.provider,model,reasoningEffort:effort},error,before,after,requestsBefore,requestsAfter};
      },
      async turn(key,model,options={}){
        phase='turn-'+key;const s=await create(key,model),selection=await selected(s,model,options.effort),requestId=randomUUID(),marker='P1 input '+requestId,reply='P1 reply '+requestId;
        const {cursor}=await rpc('session/state',{request:{sessionId:s.sessionId}}),start=received.length;
        active={key,model,sessionId:s.sessionId,requestId,options,marker,reply,count:0};
        try{
          assert.ok((await rpc('session/prompt',{request:{sessionId:s.sessionId,requestId,mode:'queue',content:[{type:'text',text:marker}]}})).accepted);
          const idle=await rpc('session/wait',{request:{sessionId:s.sessionId,timeoutMs:5500}});if(serverError)throw serverError;
          assert.equal(idle.reason,'idle');assert.equal(received.length-start,1);assert.equal(active.count,1);
          const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:s.sessionId},maxMessages:128}});assert.ok(!page.hasMore);
          const all=page.records.filter(r=>r.type==='event').map(r=>r.event),events=all.filter(e=>e.seq>cursor),one=t=>events.findLast(e=>e.type===t);
          const user=events.find(e=>e.type==='user/message' && e.data.source?.rpcId===requestId),end=one('turn/end'),message=one('assistant/message'),attempt=one('assistant/attempt');
          assert.ok(user,'Missing correlated input');assert.ok(end && end.seq>user.seq,'Missing turn settlement');
          const record=message??attempt;assert.ok(record && record.seq>user.seq && record.seq<end.seq);
          const atSettlement=t=>all.findLast(e=>e.type===t && e.seq<record.seq),h=atSettlement('request/header'),c=atSettlement('request/context');
          assert.ok(h,'No effective request header');assert.ok(c,'No effective request context');
          const terminal=end.data.reason,content=message?.data.message.content??[];
          if(options.rejectField){assert.equal(terminal.kind,'error');assert.ok(!message);}
          else{assert.equal(terminal.kind,'completed');assert.equal(message.data.message.source.provider,s.a.provider);assert.equal(message.data.message.source.model,model);
            assert.deepEqual(content.filter(b=>b.type==='text').map(b=>b.text),[reply]);}
          const ledger=cost.listRequests(s.scope);assert.equal(ledger.length,1);
          assert.equal(ledger[0].native.seq,record.seq);assert.equal(ledger[0].scope.sessionId,s.sessionId);assert.equal(ledger[0].accountId,key);
          const wire=received[start];return {requestId,sessionId:s.sessionId,route:s.route,selected:selection,wire,
            session:{userSeq:user.seq,answerSeq:record.seq,turnEndSeq:end.seq,content,header:{seq:h.seq,config:h.data.header.config},context:{seq:c.seq,...pick(c.data,['model','provider','contextWindow'])},terminal},
            ledger,summary:cost.summary(s.scope)};
        }finally{active=undefined;}
      },
    };
    const rows={};for(const m of scenarios)Object.assign(rows,await m.run(env));
    assert.equal(host.network.blocked,0);assert.deepEqual(Object.keys(rows).sort(),['F064','F068','F072','F075']);assert.equal(listings.size,accounts.length);
    const proof={dsh:'0.2.2-rc.1',node:process.version,hostStarts:1,isolatedAccounts:accounts.length,authenticatedDirectoryGets:listings.size,modelPosts:received.length,
      blockedOperations:host.network.blocked,privateLoopbackOnly:true,rows};
    const bytes=JSON.stringify(proof);for(const token of tokens.values())assert.ok(!bytes.includes(token));assert.ok(!bytes.includes(root.home),'Evidence unexpectedly includes private host paths');
    return bytes;
  }finally{try{await host?.close();}finally{await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{console.log('GXDE_P1_BATCH '+await main());}
catch(error){const where=String((serverError??error)?.stack).match(/p1-([\w-]+)\.mjs:(\d+)/);const tag=(phase+'-'+(where?where[1]+'-'+where[2]:'host')).slice(0,48);process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+tag+'\n');process.exitCode=1;}
