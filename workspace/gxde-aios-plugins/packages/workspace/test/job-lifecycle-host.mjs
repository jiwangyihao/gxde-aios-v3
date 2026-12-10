// Only the LLM's tool requests and the bounded worker are fixtures. Shell, sandbox,
// admission, job registry, controller, output and process termination are the installed Host's.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { readFile, stat, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { contextHome } from '../../../test/context-host.mjs';
import { requireJobSlot } from './job-lifecycle-slot.mjs';

const slot = await requireJobSlot().catch(error => {
  process.stderr.write('GXDE_JOB_REFUSED ' + error.message + '\n');
  process.exit(2);
});
// A refused slot must not even import a Host plugin. The executor owns PID 1.
const [{loadLayeredEnv}, {runProfile}, {LlmAdapter}] = await Promise.all([
  import('@deepseek-ai/dsh-app-boot'),
  import('@deepseek-ai/dsh/profile-boot'),
  import('@deepseek-ai/dsh-llm'),
]);

const provider='f099-owned',model='job-observer';
const run=promisify(execFile), bounded=ms=>AbortSignal.timeout(ms);
let stage='isolation';
class JobRequests extends LlmAdapter {
  plan;
  async resolveModel(p,m){assert.equal(p,provider);assert.equal(m,model);return {provider,id:model,name:'Owned job requests',context:{contextWindow:65536}};}
  async listModels(p){return [await this.resolveModel(p,model)];}
  async *stream(o){
    assert.ok(o.provider===provider && o.model===model && !o.purpose);o.signal?.throwIfAborted();
    const p=this.plan;
    if(p && p.steps<2){assert.equal(o.sessionId,p.sessionId);
      if(++p.steps===1){
        assert.ok(o.tools.some(t=>t.name===p.name));assert.ok(o.messages.some(m=>m.source?.rpcId===p.requestId && m.role==='user'));
        const b={type:'tool-call',id:p.callId,name:p.name,arguments:JSON.stringify(p.args)};
        yield {type:'block-start',index:0,blockType:b.type};yield {type:'tool-call-delta',index:0,id:b.id,name:b.name,argumentsDelta:b.arguments};
        yield {type:'block-end',index:0,block:b};yield {type:'finish',reason:{kind:'tool-calls'}};return;
      }
      const matches=o.messages.filter(m=>m.role==='tool' && m.toolCallId===p.callId);assert.equal(matches.length,1);p.seen=matches[0];
    }
    // The stock human-cancel path may wake the agent. Acknowledge without starting another task.
    const text='Observation finished.';yield {type:'block-start',index:0,blockType:'text'};yield {type:'text-delta',index:0,text};
    yield {type:'block-end',index:0,block:{type:'text',text}};yield {type:'finish',reason:{kind:'stop'}};
  }
}

async function verify(){
  const {home,workspace}=await contextHome();const nonce=randomUUID();
  const foregroundText='foreground '+nonce+'\n',note='already committed: '+nonce+'\n',ready='marker durable: '+nonce+'\n';
  const marker=join(workspace,'marker.bin');
  // File lock lifetime is that of this worker, not that of the Host, the reader, or its job record.
  await writeFile(join(workspace,'worker.py'),[
    'import fcntl, os, time', 'with open("marker.bin", "xb", buffering=0) as f:', '    fcntl.flock(f, fcntl.LOCK_EX)',
    '    f.write('+JSON.stringify(note)+'.encode("ascii"))','    os.fsync(f.fileno())', '    print('+JSON.stringify(ready.trimEnd())+', flush=True)',
    '    time.sleep(16)', '    f.write(b"natural completion\\n")', '    print("natural completion", flush=True)',
  ].join('\n')+'\n',{mode:0o600,flag:'wx'});
  async function markerObservation(){
    const b=await readFile(marker),s=await stat(marker);
    const {stdout}=await run('/usr/bin/python3',['-I','-S','-B','-c',[
      'import fcntl, sys', 'with open(sys.argv[1], "rb") as f:', '    try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)',
      '    except BlockingIOError: print("held")', '    else: print("released")',
    ].join('\n'),marker],{cwd:workspace,timeout:2000});
    return {bytes:b.toString('utf8'),sha256:createHash('sha256').update(b).digest('hex'),dev:s.dev,ino:s.ino,lock:stdout.trim()};
  }
  let host;
  try{
    stage='host';const overlay=join(home,'owned-jobs.patch.json');await writeFile(overlay,JSON.stringify([
      {id:'agent-default-model',config:{provider,model}}, {id:'web-runtime',config:{openBrowser:false,printUrl:false,surfaceContext:false}},
      {id:'session-controller',config:{nativeOpen:false}}, ...['session-title-llm','workspace-changes','llm-pi-ai','llm-deepseek','llm-deepseek-account',
        'session-telemetry-otel','desktop-product-telemetry','product-analytics'].map(id=>({id,disabled:true})),
    ]),{mode:0o600,flag:'wx'});
    host=await runProfile({profile:'web',environment:loadLayeredEnv('gxde-owned-jobs'),patchFiles:[overlay],args:['--no-open','--host','127.0.0.1','--port','0']});
    const {ctx}=host,adapter=new JobRequests();ctx.llm.registerAdapter([provider],adapter);
    const loginUrl=new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));assert.equal(loginUrl.hostname,'127.0.0.1');
    const login=await fetch(loginUrl,{redirect:'manual',signal:bounded(3000)});const cookie=login.headers.getSetCookie().map(v=>v.split(';')[0]).find(v=>v.startsWith('dsh-auth-'));
    assert.ok([302,303].includes(login.status) && cookie);await login.body?.cancel();
    async function control(method,args){const rpcId=randomUUID();const res=await fetch(new URL('/api/'+method,loginUrl.origin),{method:'POST',redirect:'error',signal:bounded(7500),
      headers:{cookie,'content-type':'application/json'},body:JSON.stringify({type:'client-request',method,rpcId,payload:{args}})});
      assert.equal(res.status,200);const frame=await res.json();assert.equal(frame.type,'server-response');assert.equal(frame.rpcId,rpcId);assert.ok(frame.result.ok,frame.result.error?.code);return frame;}
    const {sessionId}=(await control('session/create',{request:{cwd:workspace,agentPreset:'standard'}})).result.value;
    await control('session/selectModel',{request:{sessionId,provider,model}});const {agent}=await ctx.sessionController.resolveAgent(sessionId);
    assert.equal(agent.session.header.cwd,workspace);assert.equal(ctx.agentPresets.presetForSession(agent.session),'standard');
    const permission=async()=>(await control('session/projections',{request:{sessionId}})).result.value.values.permissions.currentValue;
    const initialPermission=await permission();assert.equal(initialPermission,'workspace-write');
    async function turn(label,name,args){stage=label;const p={sessionId,name,args,callId:'job_'+randomUUID().replaceAll('-',''),requestId:randomUUID(),steps:0};
      const results=[];const off=ctx.on('tools/result',(e,r)=>{if(e.agent?.id===sessionId && e.callId===p.callId && e.name===name)results.push(r);});adapter.plan=p;
      try{const ack=await control('session/prompt',{request:{sessionId,requestId:p.requestId,mode:'queue',content:[{type:'text',text:label}]}});assert.ok(ack.result.value.accepted);
        const wait=await control('session/wait',{request:{sessionId,timeoutMs:6000}});assert.equal(wait.result.value.reason,'idle');
        const ev=(await control('session/events',{request:{address:{kind:'session',sessionId},maxMessages:128}})).result.value;assert.ok(!ev.hasMore);
        const rows=ev.records.map(x=>x.event).filter(Boolean);const call=rows.find(e=>e.type==='tool/call' && e.data.callId===p.callId);
        const result=rows.find(e=>e.type==='tool/result' && e.data.message.toolCallId===p.callId);assert.ok(call && result && results.length===1 && p.steps===2);
        const [canonical]=results;assert.equal(call.data.name,name);assert.deepEqual(JSON.parse(call.data.arguments),args);assert.deepEqual(result.sourceEventSeqs,[call.seq]);
        assert.deepEqual(result.data.message,p.seen);assert.deepEqual(p.seen.content,canonical.content);assert.equal(canonical.isError,false,result.data.error?.code);
        return {requestId:p.requestId,call,result,canonical,modelMessage:p.seen};
      }finally{adapter.plan=undefined;await off();}}
    const fg=await turn('foreground','bash',{description:'Read back our foreground fixture line',command:"printf 'foreground %s\\n' "+nonce});
    const v=fg.canonical.value;assert.equal(v.kind,'foreground');assert.equal(v.exitCode,0);assert.equal(v.timedOut,false);assert.equal(v.aborted,false);
    assert.equal(v.cwd,workspace);assert.equal(v.stdout.text,foregroundText);assert.equal(v.stderr.text,'');assert.ok(fg.modelMessage.content[0].text.includes(foregroundText.trim()));
    assert.equal(v.sandbox?.mode,initialPermission);assert.equal(v.sandbox.denied,false);
    assert.ok(['full','partial'].includes(v.sandbox.enforcement),'No native shell confinement reported');
    const launch=await turn('background','bash',{description:'Hold a lock on our fixture marker',command:'exec /usr/bin/python3 -I -S -B ./worker.py',run_in_background:true});
    assert.equal(launch.canonical.value.kind,'background');assert.equal(launch.canonical.value.cwd,workspace);const jobId=launch.canonical.value.jobId;
    assert.match(jobId,/^bash-[\w-]+$/);assert.ok(launch.modelMessage.content[0].text.includes(jobId));const ref={sessionId,jobId};
    const frames=[],signal=bounded(10000),follow=ctx.jobController.follow(ref,signal);
    try{
      stage='follow';const head=await follow.next();assert.ok(!head.done && head.value.type==='opened');frames.push(head.value);
      const opened=head.value.job;assert.equal(opened.owner,sessionId);assert.equal(opened.id,jobId);assert.equal(opened.status,'running');let out='';
      while(!out.includes(ready)){const n=await follow.next();assert.ok(!n.done && n.value.type==='output','Job stopped without its durable-ready output');
        frames.push(n.value);out+=n.value.chunks.filter(c=>c.channel==='stdout').map(c=>c.text).join('');}assert.equal(out,ready);
      const listed=await turn('list-running','job_list',{});assert.ok(listed.canonical.value.some(j=>j.id===jobId && j.status==='running'));
      const output=await turn('read-running','job_output',{job_id:jobId});assert.equal(output.canonical.value.job.status,'running');assert.equal(output.canonical.value.text,ready);
      assert.ok(output.modelMessage.content[0].text.includes(ready));stage='before-kill';const before=await markerObservation();assert.equal(before.bytes,note);assert.equal(before.lock,'held');
      stage='cancel';const kill=await control('job/kill',{request:ref});assert.deepEqual(kill.result.value,{outcome:'requested'});
      for await(const f of follow)frames.push(f);
      const last=frames.at(-1);assert.equal(last.type,'status');assert.equal(last.job.owner,sessionId);assert.equal(last.job.id,jobId);assert.equal(last.job.status,'killed');
      assert.ok(last.job.finishedAt>=last.job.startedAt);assert.match(last.job.detail,/cancelled by the user/);
      const roster=ctx.jobController.list({sessionId},bounded(1000));let finalRoster;try{finalRoster=(await roster.next()).value;}finally{await roster.return();}
      assert.ok(finalRoster.jobs.some(j=>j.id===jobId && j.status==='killed'));const repeat=await control('job/kill',{request:ref});assert.equal(repeat.result.value.outcome,'already-finished');
      stage='after-kill';const after=await markerObservation();assert.equal(after.lock,'released');assert.deepEqual(after,{...before,lock:'released'});
      const finalPermission=await permission();assert.equal(finalPermission,initialPermission);
      return {dsh:'0.2.2-rc.1',node:process.version,preset:'standard',...slot,sessionId,jobId,
        workspace,permission:{before:initialPermission,after:finalPermission},foreground:fg,launch,listed,output,frames,kill,finalRoster,repeat,marker:{before,after},
        limits:'Linux private Host; job/list and job/follow are the controller streams; job/kill is authenticated loopback HTTP. No GUI, automatic timeout promotion, other sessions, or restart claim.'};
    }finally{await follow.return();}
  }finally{await host?.shutdown.shutdown(0);}
}
try{const report=await verify();console.log('GXDE_JOB_LIFECYCLE '+JSON.stringify(report));}
catch(e){const line=String(e?.stack).match(/job-lifecycle-host\.mjs:(\d+)/)?.[1]??'host';
  process.stderr.write('GXDE_JOB_FAILED '+stage+'-'+line+'-'+String(e?.code??'error').replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
