// Two real native pi-ai/DSH turns; only the upstream HTTP model replies are deterministic fixtures.
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
const model='same-model', keys=['a','b'];
const provider=k=>'gxde-test-'+k, tokenRef=k=>'GXDE_LOCAL_TEST_'+k.toUpperCase();
const token=k=>'fixture-only-'+k, prompt=k=>'unique question '+k, answer=k=>'unique answer '+k;
export async function modelFixture() {
  const arrivals=new Map(), both=Promise.withResolvers();
  const server=createServer(async(req,res)=>{
    try {
      const k=keys.find(k=>req.url==='/'+k+'/v1/chat/completions');
      assert.ok(k,'unexpected inference path'); assert.equal(req.headers.authorization,'Bearer '+token(k));
      const chunks=[];for await(const chunk of req) chunks.push(chunk);
      const body=JSON.parse(Buffer.concat(chunks).toString());assert.equal(body.model,model);assert.equal(body.stream,true);
      const submitted=body.messages.filter(m=>m.role==='user');
      assert.ok(JSON.stringify(submitted).includes(prompt(k)));assert.ok(!JSON.stringify(submitted).includes(prompt(k==='a'?'b':'a')));
      assert.ok(!arrivals.has(k),'duplicate inference for the same account');arrivals.set(k,res);
      if(arrivals.size===2)both.resolve();
    } catch(e) {res.writeHead(400).end();both.reject(e);}
  });
  server.listen(0,'127.0.0.1'); await once(server,'listening');
  const base=k=>'http://127.0.0.1:'+server.address().port+'/'+k+'/v1';
  const complete=k=>{
    const res=arrivals.get(k);assert.ok(res&&!res.destroyed,'native request cancelled or absent');
    res.writeHead(200,{'content-type':'text/event-stream'});
    const chunk=(choices,usage)=>res.write('data: '+JSON.stringify({id:'fixture-'+k,object:'chat.completion.chunk',created:1700000000,model,choices,...(usage?{usage}:{})})+'\n\n');
    chunk([{index:0,delta:{role:'assistant',content:answer(k)},finish_reason:null}]);
    chunk([{index:0,delta:{},finish_reason:'stop'}],{prompt_tokens:k==='a'?11:23,completion_tokens:2,total_tokens:k==='a'?13:25,prompt_tokens_details:{cached_tokens:0}});
    res.end('data: [DONE]\n\n');
  };
  return {
    // External Qt conformance drives the same loopback replies after both actual requests arrive.
    arrived:both.promise, complete,
    patches:[{id:'session-title-llm',disabled:true},{id:'llm-pi-ai',config:{providers:Object.fromEntries(keys.map(k=>[provider(k),{
      api:'openai-completions',baseURL:base(k),apiKeyEnv:tokenRef(k),models:[{id:model}],timeoutMs:8000,
    }]))}}],
    async exercise(ctx,firstRef) {
      const accounts=ctx.get('gxdeAccountCost'),sessions=ctx.get('sessionController');
      const refs={a:firstRef,b:await ctx.get('gxdeWorkspace').createSession(firstRef)};
      // Both agents already exist. Selecting A must not override a choice already made for B.
      for(const k of ['b','a']) {
        await ctx.get('credentials').set(credentialRef(tokenRef(k)),token(k));
        accounts.saveAccount({id:k,name:'Test account '+k,providerId:'same-provider',nativeProvider:provider(k),protocol:'openai',
          baseUrl:base(k),credentialRef:tokenRef(k),models:[{id:model,pricing:{currency:'USD',source:'offline tariff',input:1,output:2,cachedRead:0,cachedWrite:0}}]});
        accounts.saveRoute(refs[k],k,model);
        assert.deepEqual((await accounts.applyRoute(refs[k])).selected,{provider:provider(k),model});
      }
      for(const k of keys) {
        const {agent}=await sessions.resolveAgent(refs[k].sessionId);
        assert.deepEqual(agent.model.current(),{provider:provider(k),model});
      }
      const signal=AbortSignal.timeout(6000);
      const accepted=await Promise.all(keys.map(k=>sessions.prompt({sessionId:refs[k].sessionId,requestId:crypto.randomUUID(),mode:'queue',content:[{type:'text',text:prompt(k)}]},signal)));
      assert.ok(accepted.every(x=>x.accepted));
      await Promise.race([both.promise,once(signal,'abort').then(()=>{throw new Error('two model requests never overlapped');})]);
      for(const k of keys) assert.equal((await sessions.state({sessionId:refs[k].sessionId},signal)).running,true);
      for(const k of ['b','a']) {
        complete(k);
        const idle=await sessions.wait({sessionId:refs[k].sessionId,timeoutMs:4000},signal);
        assert.equal(idle.reason,'idle');
        const log=JSON.stringify(idle.output.records);assert.ok(log.includes(answer(k)));assert.ok(!log.includes(answer(k==='a'?'b':'a')));
        const summary=accounts.summary(refs[k]);assert.equal(summary.requests,1);assert.equal(summary.unknownReportedRequests,1);
        if(k==='b')assert.equal((await sessions.state({sessionId:refs.a.sessionId},signal)).running,true);
      }
    },
    async close(){ server.closeAllConnections(); await new Promise(resolve=>server.close(resolve)); },
  };
}
