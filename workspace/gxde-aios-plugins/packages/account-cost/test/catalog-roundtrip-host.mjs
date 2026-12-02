// The two modes run in separate pinned Node processes. Only the writer owns the loopback model directory.
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {readFile, stat} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {credentialRef} from '@deepseek-ai/dsh-credentials';
import {contextHome, startContextHost} from '../../../test/context-host.mjs';

const mode=process.argv[2];
assert.ok(mode==='write' || mode==='cold');
const ids={first:'catalog-a',second:'catalog-b'}, shared='same-id', fresh='new-vision', manual='local-only', sparse='id-only';
const note='此为上游说明，非计费单价。\r\nQuoted USD 900 per million.\tVersion 2.';
const tariff={currency:'EUR',source:'Explicit account A price',input:2,output:7};
const commonA={id:shared,name:'A shared',contextWindowSize:65536,maxTokens:2048,inputModalities:['text'],priceDescription:'Retained local A description',pricing:tariff};
const newA={id:fresh,name:'镜头 [redacted]',contextWindowSize:131072,maxTokens:4096,inputModalities:['text','image'],priceDescription:note+' [redacted]'};
const localA={id:manual,name:'Manual image',contextWindowSize:16384,maxTokens:128,inputModalities:['image'],priceDescription:'Manual description only'};
const commonB={id:shared,name:'B shared',contextWindowSize:32768,maxTokens:512,inputModalities:['image'],priceDescription:'Only B sees this price notice'};
const keptA=[newA,localA,commonA,{id:sparse}],keptB=[commonB,{id:'b-private',contextWindowSize:8192}];
const digest=b=>createHash('sha256').update(b).digest('hex');
const visible=rows=>rows.map(({id,name,models})=>({id,name,models})).sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0);
const expected=visible([{id:ids.first,name:'Renamed A',models:keptA},{id:ids.second,name:'Same provider name',models:keptB}]);
let phase='isolation';

async function run(){
  const {home,workspace}=await contextHome(mode==='write'?'restartable':'reopen');
  const statePath=join(home,'accounts.json');
  async function disk(){const [b,s]=await Promise.all([readFile(statePath),stat(statePath,{bigint:true})]);
    return {rows:visible(JSON.parse(b).accounts),sha256:digest(b),identity:[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].map(String),mode:Number(s.mode&0o777n)};}
  let host,server,origin,serverError;
  const requests=[],tokens={first:randomUUID(),second:randomUUID()},extra='not-a-model-field-'+randomUUID();
  try{
    if(mode==='write'){
      server=createServer((req,res)=>{try{
        assert.equal(req.method,'GET');assert.equal(req.url,'/v1/models');assert.equal(req.headers.cookie,undefined);
        const key=Object.keys(tokens).find(k=>req.headers.authorization==='Bearer '+tokens[k]);assert.ok(key,'Unrecognized test account');
        const rows=key==='first' ? [
          {id:shared,display_name:'A shared',context_window:65536,max_tokens:2048,input_modalities:['text'],pricing:{currency:'USD',input:899},internal:extra},
          {id:fresh,displayName:'镜头 '+tokens.first,context_length:131072,max_output_tokens:4096,inputModalities:['text','image'],price_description:note+' '+tokens.first,authorization:extra},
          {id:fresh,context_window:1,price_description:'Duplicate must not take precedence'},
          {id:sparse,context_window:0,max_output_tokens:-5,inputModalities:['unrecognized'],price_description:'',internal:extra},
          {id:'skip-'+tokens.first},
        ] : [{id:shared,display_name:commonB.name,max_context_length:32768,maxOutputTokens:512,inputModalities:['image'],price_description:commonB.priceDescription},
          {name:'models/b-private',inputTokenLimit:8192}];
        requests.push({method:req.method,path:req.url,accountId:ids[key],authenticated:true,rowsSent:rows.length});
        res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify({data:rows}));
      }catch(e){serverError=e;res.writeHead(400).end();}});
      server.listen(0,'127.0.0.1');await once(server,'listening');origin='http://127.0.0.1:'+server.address().port;
    }
    phase='boot';host=await startContextHost({home,workspace,allowedOrigins:origin?[origin]:[],patches:[{id:'llm-pi-ai',disabled:true},
      {insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{hostId:'owned-meta',statePath}}]}]});
    const service=host.ctx.gxdeAccountCost;assert.ok(service);
    const usage={inputTokens:1000000,outputTokens:0,cacheReadTokens:0,cacheWriteTokens:0};
    const prices=()=>({explicit:service.estimateRequest(ids.first,shared,usage,0),textOnly:service.estimateRequest(ids.first,fresh,usage,0),
      otherAccount:service.estimateRequest(ids.second,shared,usage,0)});
    if(mode==='cold'){
      phase='reopen';const before=await disk(),rows=visible(service.listAccounts());assert.deepEqual(rows,expected);assert.deepEqual(rows,before.rows);
      const quote=prices();assert.equal(quote.explicit.amount,2);assert.equal(quote.textOnly.amount,null);assert.equal(quote.otherAccount.amount,null);
      const after=await disk();assert.deepEqual(after,before);assert.equal(host.network.blocked,0);
      return {pid:process.pid,node:process.version,rows,quote,before,after,fixtureDirectoryStarted:false,blockedOperations:host.network.blocked};
    }
    phase='seed';for(const k of ['first','second']){
      const ref='GXDE_TEST_CATALOG_'+k.toUpperCase();await host.ctx.credentials.set(credentialRef(ref),tokens[k]);
      service.saveAccount({id:ids[k],providerId:'shared-brand',name:'Same provider name',protocol:'openai',baseUrl:origin+'/v1',credentialRef:ref,
        models:k==='first'?[{id:shared,priceDescription:commonA.priceDescription,pricing:{...tariff}},localA,{id:'not-selected'}]:[]});}
    const seeded=await disk();
    phase='preview';const [a,b]=await Promise.all([service.previewModelCatalog(ids.first),service.previewModelCatalog(ids.second)]);
    if(serverError)throw serverError;const offered={a:a.models,b:b.models};assert.deepEqual(offered.a,[commonA,newA,{id:sparse}]);assert.deepEqual(offered.b,keptB);
    const afterPreview=await disk();assert.deepEqual(afterPreview,seeded);
    const detached=a.models;detached[0].pricing.input=999;detached[1].inputModalities.pop();detached[1].priceDescription='replaced only in the editor';
    assert.deepEqual(a.models,offered.a);assert.throws(()=>a.save(['b-private']),/not in this account/);assert.throws(()=>a.save([fresh,fresh]),/duplicate model/);
    const afterRefusals=await disk();assert.deepEqual(afterRefusals,seeded);
    phase='save';const bSaved=b.save();assert.deepEqual(bSaved.models,keptB);
    const selected=[fresh,manual,shared,sparse];const aSaved=a.save(selected);assert.deepEqual(aSaved.models,keptA);assert.deepEqual((await disk()).rows,visible([aSaved,bSaved]));
    assert.throws(()=>a.save([shared]),/changed since catalog preview/);
    phase='stale';const stale=await service.previewModelCatalog(ids.first);if(serverError)throw serverError;
    const renamed=service.saveAccount({...aSaved,name:'Renamed A'});assert.deepEqual(renamed.models,keptA);
    const changed=await disk();assert.throws(()=>stale.save([shared]),/changed since catalog preview/);const afterStale=await disk();assert.deepEqual(afterStale,changed);
    const rows=visible(service.listAccounts());assert.deepEqual(rows,expected);assert.deepEqual(rows,changed.rows);
    const quote=prices();assert.equal(quote.explicit.amount,2);assert.equal(quote.explicit.currency,'EUR');assert.equal(quote.textOnly.status,'unpriced');
    assert.equal(quote.textOnly.amount,null);assert.equal(quote.otherAccount.amount,null);
    const bytes=await readFile(statePath,'utf8');for(const secret of [...Object.values(tokens),extra])assert.ok(!bytes.includes(secret),'Private value reached account storage');
    assert.ok(!bytes.includes('Bearer ')&&!bytes.includes('authorization')&&!bytes.includes('"internal"'));if(process.platform!=='win32')assert.equal(changed.mode,0o600);
    assert.deepEqual(requests.map(r=>r.accountId).sort(),[ids.first,ids.first,ids.second]);assert.equal(host.network.blocked,0);
    return {pid:process.pid,node:process.version,entry:'gxdeAccountCost.previewModelCatalog → save(ids) → saveAccount → listAccounts',offered,selected,rows,quote,requests,
      unchanged:{preview:[seeded.sha256,afterPreview.sha256],refused:[seeded.sha256,afterRefusals.sha256],stale:[changed.sha256,afterStale.sha256]},
      stored:changed,blockedOperations:host.network.blocked};
  }finally{try{await host?.close();}finally{if(server?.listening)await new Promise(resolve=>{server.close(resolve);server.closeAllConnections();});}}
}
try{const value=await run();console.log('GXDE_CATALOG_ROUNDTRIP '+JSON.stringify(value));}
catch(e){const line=String(e?.stack).match(/catalog-roundtrip-host\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
