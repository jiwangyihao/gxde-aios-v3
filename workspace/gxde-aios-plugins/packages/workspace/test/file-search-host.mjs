// F097. The loopback responder only requests a fixed tool by name and receives its answer; it does not search or render results.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { appendFile, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';
import { rgPath } from '@vscode/ripgrep';
import { buildGlobCommand, buildGrepCommand, GREP_MAX_LINE_BYTES } from '@deepseek-ai/dsh-tool-fs-search';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const provider='local-file-search', model='search-receipts', credential='F097_LOOPBACK_ONLY';
const searches={
  pairGlob:['glob',{pattern:'ledger.txt',path:'pair'}], pairGrep:['grep',{pattern:'^Filed note:',include:'ledger.txt',path:'pair'}],
  absentGlob:['glob',{pattern:'missing-ledger.txt',path:'pair'}], absentGrep:['grep',{pattern:'^Missing note:',include:'ledger.txt',path:'pair'}],
  index:['glob',{pattern:'card-*.txt',path:'cards'}], marks:['grep',{pattern:'^Ink ',include:'sheet.txt',path:'rows'}],
  long:['grep',{pattern:'^Margin:',include:'margin.txt',path:'width'}],
};
const textOf=c=>{if(typeof c==='string')return c;assert.ok(Array.isArray(c) && c.length===1 && c[0].type==='text');return c[0].text;};
let phase='private-home';

async function receiver(){
  let plan, failure;
  const secret=randomUUID();
  const server=createServer((req,res)=>{void(async()=>{
    assert.ok(plan && req.method==='POST' && req.url==='/v1/chat/completions' && req.headers.authorization==='Bearer '+secret);
    const chunks=[];let bytes=0;for await(const chunk of req){bytes+=chunk.length;assert.ok(bytes<1024*1024);chunks.push(chunk);}
    const body=JSON.parse(Buffer.concat(chunks).toString('utf8'));
    assert.equal(body.model,model);assert.equal(body.stream,true);
    const first=++plan.requests===1;assert.ok(plan.requests<=2,'Unexpected model retry or additional tool step');
    const frame=(delta,finish_reason)=>res.write('data: '+JSON.stringify({id:'local-search-fixture',object:'chat.completion.chunk',
      created:1700000000,model,choices:[{index:0,delta,finish_reason}]})+'\n\n');
    res.writeHead(200,{'content-type':'text/event-stream'});
    if(first){
      const found=body.tools.filter(t=>t.function?.name===plan.name);assert.equal(found.length,1);
      plan.advertised=found[0].function.description;
      frame({role:'assistant',tool_calls:[{index:0,id:plan.callId,type:'function',function:{name:plan.name,arguments:JSON.stringify(plan.args)}}]},null);
      frame({},'tool_calls');
    }else{
      const received=body.messages.filter(m=>m.role==='tool' && m.tool_call_id===plan.callId);
      assert.equal(received.length,1);plan.received=received[0]; // raw provider message, not an executor-local value
      frame({role:'assistant',content:'Search result received.'},null);frame({},'stop');
    }
    res.end('data: [DONE]\n\n');
  })().catch(error=>{failure=error;if(!res.headersSent)res.writeHead(400);res.end();});});
  server.listen(0,'127.0.0.1');await once(server,'listening');
  return {origin:'http://127.0.0.1:'+server.address().port,secret,start(value){plan=value;},check(){if(failure)throw failure;},
    async close(){const closed=once(server,'close');server.close();server.closeAllConnections();await closed;}};
}

async function prove(){
  const root=await contextHome(), workspace=root.workspace;
  const bin=join(root.home,'empty-bin');await mkdir(bin);process.env.PATH=bin;
  const spillRoot=join(root.home,'search-spill');
  const allowed=new Set(Object.values(searches).map(([name,args])=>JSON.stringify(['--no-config',...(name==='glob'?buildGlobCommand(args):buildGrepCommand(args))])));
  const spawns=[];
  function allowChild(kind,program,args,options){
    if(!options || options.shell || !Array.isArray(args))return false;
    // In this private empty PATH the native user-systemd discovery probe can only return ENOENT.
    if(kind==='spawnSync' && program==='systemd-run' && options.env?.PATH===bin)return true;
    if(kind!=='spawn' || program!==rgPath || options.cwd!==workspace || !allowed.has(JSON.stringify(args)))return false;
    spawns.push({executable:program,cwd:options.cwd,argv:[...args]});return true;
  }
  const endpoint=await receiver();let host;
  try{
    phase='host';host=await startContextHost({...root,allowChild,allowedOrigins:[endpoint.origin],patches:[
      {id:'agent-default-model',config:{provider,model}},
      {id:'spill-local',config:{root:spillRoot,cleanupPeriodDays:0}}, // only this run's temporary artifacts, no sweep of other roots
      {id:'llm-pi-ai',config:{providers:{[provider]:{api:'openai-completions',baseURL:endpoint.origin+'/v1',apiKeyEnv:credential,
        models:[{id:model,input:['text'],contextWindow:131072}],timeoutMs:3500,retryPolicy:{mode:'normal',maxRetries:0}}}}},
    ]});
    const {ctx,rpc}=host;
    await rpc('credentials/set',{ref:credential,value:endpoint.secret});
    const opened=await rpc('workspace/create',{request:{path:workspace}});
    const {sessionId}=await rpc('session/create',{request:{workspaceId:opened.workspace.workspaceId}});
    const {agent}=await ctx.sessionController.resolveAgent(sessionId);
    assert.equal(ctx.workingDirectory.get(agent.session),workspace);
    const preset=ctx.agentPresets.presetForSession(agent.session)??ctx.agentPresets.defaultId;assert.equal(preset,'standard');
    const descriptions={};for(const name of ['glob','grep','read']){
      const def=agent.ctx.tools.get(name,agent);assert.equal(def?.name,name);descriptions[name]=def.description;
    }
    const globCap=Number(/Returns up to (\d+) paths/.exec(descriptions.glob)?.[1]),grepCap=Number(/Returns up to (\d+) matches/.exec(descriptions.grep)?.[1]);
    assert.equal(globCap,100);assert.equal(grepCap,250);assert.equal(GREP_MAX_LINE_BYTES,2000);
    const files=new Map();
    async function put(relative,lines){const path=join(workspace,relative);await mkdir(dirname(path),{recursive:true,mode:0o700});
      await writeFile(path,lines.join('\n')+'\n',{flag:'wx',mode:0o600});files.set(normalize(relative),lines);}
    const amber='pair/amber shelf/ledger.txt',indigo='pair/indigo shelf/ledger.txt';
    const east='rows/east/sheet.txt',west='rows/west/sheet.txt';
    const card=i=>'cards/card-'+String(i).padStart(3,'0')+'.txt',mark=(side,i)=>'Ink '+side+String(i).padStart(3,'0');
    const width='Margin: '+' café'.repeat((GREP_MAX_LINE_BYTES-8)/6);assert.equal(Buffer.byteLength(width),GREP_MAX_LINE_BYTES);
    await Promise.all([put(amber,['Amber desk.','Filed note: amber notebook.']),put(indigo,['Indigo desk.','A blank page.','Paper sample.','Filed note: indigo notebook.']),
      put(east,['East sheet.',...Array.from({length:grepCap/2},(_,i)=>mark('E',i+1))]),
      put(west,['West sheet.','Second heading.',...Array.from({length:grepCap/2},(_,i)=>mark('W',i+1))]),put('width/margin.txt',[width,width+'Z']),
      ...Array.from({length:globCap},(_,i)=>put(card(i+1),['Index card '+(i+1)+'.']))]);
    const cases={};
    async function search(label,query){
      phase=label;const [name,args]=query,plan={name,args,callId:'call_f097_'+label,requests:0};endpoint.start(plan);
      const {cursor}=await rpc('session/state',{request:{sessionId}}),requestId=randomUUID(),previous=spawns.length;
      assert.ok((await rpc('session/prompt',{request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:'Look up the local notebook sample: '+label+'.'}]}})).accepted);
      const wait=await rpc('session/wait',{request:{sessionId,timeoutMs:6500}});endpoint.check();assert.equal(wait.reason,'idle');assert.equal(plan.requests,2);
      assert.equal(spawns.length,previous+1);assert.equal(plan.advertised,descriptions[name]);
      const page=await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}});assert.equal(page.hasMore,false);
      const records=page.records.filter(r=>r.type==='event' && r.event.seq>cursor).map(r=>r.event);
      const calls=records.filter(e=>e.type==='tool/call'),results=records.filter(e=>e.type==='tool/result');assert.equal(calls.length,1);assert.equal(results.length,1);
      const [call]=calls,[result]=results,msg=result.data.message;
      assert.ok(call.data.callId===plan.callId && msg.toolCallId===call.data.callId && call.data.name===name);
      assert.deepEqual(JSON.parse(call.data.arguments),args);assert.deepEqual(result.sourceEventSeqs,[call.seq]);
      assert.ok(msg.role==='tool' && msg.source.kind==='tool' && !msg.isError);
      assert.equal(textOf(msg.content),textOf(plan.received.content));assert.equal(records.findLast(e=>e.type==='turn/end')?.data.reason.kind,'completed');
      cases[label]={requestId,call,result,received:plan.received,backend:spawns[previous]}; // original order and bytes in the text fields
      return {text:textOf(plan.received.content),meta:result.data.meta};
    }
    function paths(meta,total,retained){assert.equal(meta.shape,'paths');assert.equal(meta.total,total);assert.equal(meta.truncated,total>retained);
      assert.equal(meta.paths.length,retained);assert.equal(new Set(meta.paths.map(p=>normalize(p))).size,retained);}
    function matches(out,total,retained){const {meta,text}=out;assert.equal(meta.shape,'matches');assert.equal(meta.total,total);assert.equal(meta.truncated,total>retained);
      assert.equal(meta.files.reduce((sum,f)=>sum+f.matches.length,0),retained);
      const header=total>retained?'Found '+retained+' of '+total+' matches':'Found '+total+' matches';
      const body=meta.files.map(f=>[f.path,...f.matches.map(m=>'Line '+m.lineNumber+': '+m.line)].join('\n')).join('\n\n');
      const visible=header+'\n\n'+body;if(retained===total)assert.equal(text,visible);else assert.ok(text.startsWith(visible+'\n\n('));
    }
    function locator(text,kind){const prefix=kind==='glob'?'Full sorted result stored at: ':'Full grep result stored at: ';
      const start=text.indexOf(prefix),end=text.indexOf('. Use read with offset/limit,',start);assert.ok(start>=0 && end>start);return text.substring(start+prefix.length,end);}
    let seq=0;const sourceReads={};
    async function readSources(names){
      const targets=new Map();for(const path of names){const key=normalize(path);assert.ok(files.has(key) && !isAbsolute(key),'Unknown search path');
        if(!Object.hasOwn(sourceReads,key))targets.set(key,path);}
      if(!targets.size)return;
      const calls=[...targets.values()].map(path=>({type:'tool-call',id:'read_f097_'+(++seq),name:'read',arguments:JSON.stringify({file_path:path})}));
      const batch=await agent.ctx.tools.execute({agent,signal:AbortSignal.timeout(7000),maxParallelToolCalls:8,calls});assert.equal(batch.results.length,calls.length);
      for(const [i,{callId,result}] of batch.results.entries()){
        const path=JSON.parse(calls[i].arguments).file_path,key=normalize(path);assert.equal(callId,calls[i].id);assert.equal(result.isError,false);
        const v=result.value;assert.equal(v.path,resolve(workspace,path));assert.deepEqual(v.lines.map(l=>l.text),files.get(key));assert.equal(v.totalLines,v.lines.length);
        sourceReads[key]={callId,argument:path,value:v};
      }
    }
    function checkLines(groups){const seen=new Set();for(const file of groups){const key=normalize(file.path),v=sourceReads[key].value;
      for(const {lineNumber,line} of file.matches){const actual=v.lines[lineNumber-1],id=key+':'+lineNumber;assert.ok(!seen.has(id));seen.add(id);
        assert.deepEqual(actual,{number:lineNumber,text:line});}}
      return seen;}
    const smallNames=await search('pairGlob',searches.pairGlob), smallHits=await search('pairGrep',searches.pairGrep);
    paths(smallNames.meta,2,2);assert.equal(smallNames.text,smallNames.meta.paths.join('\n'));
    assert.deepEqual(new Set(smallNames.meta.paths.map(p=>normalize(p))),new Set([amber,indigo].map(p=>normalize(p))));
    matches(smallHits,2,2);await readSources(smallNames.meta.paths);
    assert.deepEqual(checkLines(smallHits.meta.files),new Set([normalize(amber)+':2',normalize(indigo)+':4']));
    const noFiles=await search('absentGlob',searches.absentGlob),noText=await search('absentGrep',searches.absentGrep);
    paths(noFiles.meta,0,0);assert.equal(noFiles.text,'No files found');assert.deepEqual(noText.meta,{shape:'matches',files:[],truncated:false,total:0});assert.equal(noText.text,'No matches found');
    const atNames=await search('atGlob',searches.index),atHits=await search('atGrep',searches.marks);
    paths(atNames.meta,globCap,globCap);assert.equal(atNames.text,atNames.meta.paths.join('\n'));matches(atHits,grepCap,grepCap);
    await put(card(globCap+1),['Index card '+(globCap+1)+'.']);const extra=mark('W',grepCap/2+1);
    await appendFile(join(workspace,west),extra+'\n');files.get(normalize(west)).push(extra);
    const overNames=await search('overGlob',searches.index),overHits=await search('overGrep',searches.marks);
    paths(overNames.meta,globCap+1,globCap);assert.ok(overNames.text.startsWith(overNames.meta.paths.join('\n')+'\n\n(Showing '+globCap+' of '+(globCap+1)+' paths. '));
    matches(overHits,grepCap+1,grepCap);
    const long=await search('lineBytes',searches.long);matches(long,2,2);assert.equal(long.meta.files.length,1);
    assert.deepEqual(long.meta.files[0].matches,[{lineNumber:1,line:width},{lineNumber:2,line:width+' (line truncated)'}]);
    phase='sources';await readSources([...atNames.meta.paths,...overNames.meta.paths,...overHits.meta.files.map(f=>f.path),long.meta.files[0].path]);
    assert.deepEqual(new Set(atNames.meta.paths.map(p=>normalize(p))),new Set(Array.from({length:globCap},(_,i)=>normalize(card(i+1)))));
    for(const p of overNames.meta.paths)assert.match(normalize(p),/^cards[/\\]card-\d{3}\.txt$/);
    const inside=checkLines(overHits.meta.files);assert.equal(inside.size,grepCap);assert.equal(checkLines(atHits.meta.files).size,grepCap);
    assert.deepEqual(sourceReads[normalize(long.meta.files[0].path)].value.lines[1],{number:2,text:width+'Z'});
    const recovery={};
    for(const [kind,out] of [['glob',overNames],['grep',overHits]]){
      phase='recovery-'+kind;const file=locator(out.text,kind);assert.ok((await realpath(file)).startsWith(spillRoot+sep));
      const id='spill_f097_'+kind,args={file_path:file,limit:400};const {results}=await agent.ctx.tools.execute({agent,signal:AbortSignal.timeout(4000),
        calls:[{type:'tool-call',name:'read',id,arguments:JSON.stringify(args)}]});assert.ok(results.length===1 && results[0].callId===id && !results[0].result.isError);
      const stored=await readFile(file,'utf8'),v=results[0].result.value;assert.equal(v.path,file);assert.equal(v.lines.map(row=>row.text).join('\n'),stored);
      let missing;
      if(kind==='glob'){
        const full=stored.split('\n');assert.equal(full.length,globCap+1);assert.deepEqual(new Set(full.map(p=>normalize(p))),new Set(Array.from({length:globCap+1},(_,i)=>normalize(card(i+1)))));
        const kept=new Set(out.meta.paths);missing=full.filter(p=>!kept.has(p));assert.equal(missing.length,1);await readSources(missing);
      }else{
        const [header,...blocks]=stored.split('\n\n');assert.equal(header,'Found '+(grepCap+1)+' matches');
        const groups=blocks.map(block=>{const [path,...lines]=block.split('\n');return {path,matches:lines.map(l=>{const hit=/^Line (\d+): (.*)$/.exec(l);assert.ok(hit);return {lineNumber:Number(hit[1]),line:hit[2]};})};});
        const all=checkLines(groups);assert.equal(all.size,grepCap+1);for(const id of inside)assert.ok(all.has(id));missing=[...all].filter(id=>!inside.has(id));assert.equal(missing.length,1);
      }
      recovery[kind]={locator:file,originalText:stored,readCallId:id,linesRead:v.totalLines,omittedFromPreview:missing};
    }
    assert.equal(spawns.length,Object.keys(cases).length);assert.equal(host.network.blocked,0);
    const pkg=await readFile(new URL('../../../node_modules/@deepseek-ai/dsh/package.json',import.meta.url),'utf8');
    return {dsh:JSON.parse(pkg).version,node:process.version,preset,sessionId,workspaceId:opened.workspace.workspaceId,workspace,
      tools:descriptions,backend:{executable:rgPath,shell:false,spawns:spawns.length},limits:{glob:globCap,grep:grepCap,grepLineBytes:GREP_MAX_LINE_BYTES},
      cases,sourceReads,recovery,blockedOperations:host.network.blocked};
  }finally{try{await host?.close();}finally{await endpoint.close();}}
}
try{console.log('GXDE_FILE_SEARCH '+JSON.stringify(await prove()));}
catch(error){const line=/file-search-host[.]mjs:(\d+):\d+/.exec(error?.stack??'')?.[1];process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+(line??'native')+'\n');process.exitCode=1;}
