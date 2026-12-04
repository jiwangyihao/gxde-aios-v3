// Only the forked process owns the DSH context. This process is a normal HTTP/WS client and the synthetic model server.
import assert from 'node:assert/strict';
import { fork } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { readlink } from 'node:fs/promises';
import { networkInterfaces } from 'node:os';
import { join } from 'node:path';
import { bounded } from '../../../test/context-loopback.mjs';
import { modelFixture } from './turn-reason-model.mjs';
import { connect } from './turn-reason-follow.mjs';

const abortReason = {kind:'aborted', reason:{kind:'user'}}, completed = {kind:'completed'};
const only = (items, label) => { assert.equal(items.length, 1, label); return items[0]; };
const ends = events => events.filter(event => event.type === 'turn/end');
const textOnStream = frames => frames.filter(f => f.type==='chunk' && f.chunk.type==='text-delta').map(f=>f.chunk.text).join('');
const hash = value => createHash('sha256').update(value).digest('hex');
let stage = 'isolation';

async function verify(faultMode) {
  assert.ok(['control','reject'].includes(faultMode)); assert.equal(process.pid,1);
  for(const kind of ['pid','net']) assert.notEqual(await readlink('/proc/self/ns/'+kind),process.env['GXDE_OUTER_'+kind.toUpperCase()]);
  assert.deepEqual(Object.keys(networkInterfaces()),['lo']); assert.equal(process.env.DISPLAY,undefined);
  const model=await modelFixture(), {plans}=model;
  const child=fork(new URL('./turn-reason-observer.mjs',import.meta.url),[],{stdio:['ignore','ignore','ignore','ipc'],execArgv:[]});
  const exited=once(child,'exit');
  const message=async type=>{const [v]=await once(child,'message',{signal:AbortSignal.timeout(10000)});
    if(v.type==='failed')throw Error('Host-'+v.phase); assert.equal(v.type,type); return v;};
  const exchange=(packet,type)=>{const answer=message(type);child.send(packet);return answer;};
  let live,replay;
  try {
    stage='host-start'; await message('listening');
    const {launch}=await exchange({origin:model.origin,provider:model.provider,model:model.model,secret:model.secret},'ready');
    const {rpc,follow}=await connect(launch);
    const {workspace}=await rpc('workspace/create',{request:{path:join(process.cwd(),'workspace')}});
    const create=async()=>{const {sessionId}=await rpc('session/create',{request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}});
      const {selected}=await rpc('session/selectModel',{request:{sessionId,provider:model.provider,model:model.model}});
      assert.deepEqual(selected,{provider:model.provider,model:model.model});return sessionId;};
    const a=await create(), b=await create(); assert.notEqual(a,b);
    await exchange({cancelled:a,peer:b,faultMode},'observing');
    stage='open-follow'; live=await follow([a,b]); const [left,right]=live.feeds;
    for(const f of live.feeds)assert.deepEqual(ends(f.snapshot.records.map(r=>r.event)),[]);
    const prompt=async (id,plan)=>{const requestId=randomUUID(); const ack=await rpc('session/prompt',{request:{sessionId:id,
      requestId,mode:'queue',content:[{type:'text',text:plan.input}]}}); assert.equal(ack.accepted,true);return requestId;};
    const journal=async id=>{const page=await rpc('session/events',{request:{address:{kind:'session',sessionId:id},maxMessages:128}});
      assert.equal(page.hasMore,false);return page.records.map(r=>r.event);};
    const idle=async id=>assert.equal((await rpc('session/wait',{request:{sessionId:id,timeoutMs:5000}})).reason,'idle');
    stage='concurrent-prefixes'; const [ra,rb]=await Promise.all([prompt(a,plans.cancelled),prompt(b,plans.peer)]);
    await model.guard(live.until(()=>textOnStream(left.frames)===plans.cancelled.prefix && textOnStream(right.frames)===plans.peer.prefix));
    // Both requests are genuinely in flight. No synthetic end has been sent; no terminal has been observed.
    assert.equal(plans.cancelled.calls,1); assert.equal(plans.peer.calls,1);
    assert.deepEqual(ends(left.events),[]); assert.deepEqual(ends(right.events),[]);
    stage='cancel-running-session'; const cancel=await rpc('session/cancel',{request:{sessionId:a}});
    assert.deepEqual(cancel,{accepted:true});
    await model.guard(live.until(()=>ends(left.events).length));
    const abortedHttp=await bounded(plans.cancelled.closed.promise);
    assert.deepEqual(abortedHttp,{finished:false}); assert.equal(plans.cancelled.ended,false); await idle(a);
    assert.deepEqual(ends(left.events).map(e=>e.data.reason),[abortReason]);
    assert.deepEqual(ends(right.events),[]); assert.deepEqual(ends(await journal(b)),[]);
    stage='complete-peer'; plans.peer.finish(); await model.guard(live.until(()=>ends(right.events).length)); await idle(b);
    assert.deepEqual(await bounded(plans.peer.closed.promise),{finished:true});
    stage='recover-cancelled-session'; const rr=await prompt(a,plans.recovery);
    await model.guard(live.until(()=>ends(left.events).length===2)); await idle(a);
    assert.deepEqual(await bounded(plans.recovery.closed.promise),{finished:true});
    stage='compare-independent-views'; const journals=await Promise.all([journal(a),journal(b)]);
    await live.close(); live=undefined; replay=await follow([a,b]);
    const observed=await exchange({type:'finish'},'report');
    assert.deepEqual(await exited,[0,null]);
    function contrast(feed,events,reconnected,requests,rolePlans,expectedReasons) {
      // A fresh subscription gives a baseline, not another invocation of the original hook.
      const terminal=ends(events);
      assert.deepEqual(ends(feed.events),terminal);
      assert.deepEqual(ends(reconnected.snapshot.records.map(r=>r.event)),terminal);
      assert.deepEqual(terminal.map(e=>e.data.reason),expectedReasons);
      const local=observed.ends.filter(r=>r.sessionId===feed.sessionId);
      assert.equal(local.length,terminal.length);
      const turns=events.filter(e=>e.type==='turn/start'); assert.equal(turns.length,terminal.length);
      return terminal.map((end,i)=>{
        const start=turns[i], turn=start.data.turn; assert.ok(start.seq<end.seq);
        if(i)assert.ok(terminal[i-1].seq<start.seq && turn===turns[i-1].data.turn+1);
        assert.deepEqual(end.data,{turn,reason:expectedReasons[i]});
        assert.deepEqual(local[i].event,{type:'turn/end',seq:end.seq,time:end.time,data:end.data});
        assert.equal(local[i].nextSeq,end.seq+1);
        const slice=events.filter(e=>e.seq>start.seq && e.seq<end.seq);
        const user=only(slice.filter(e=>e.type==='user/message' && e.data.source.kind==='user'),'one human message');
        const msg=only(slice.filter(e=>e.type==='assistant/message'),'one assistant settlement');
        const stepEnd=only(slice.filter(e=>e.type==='step/end'),'one step end');
        const plan=rolePlans[i], wasCancelled=end.data.reason.kind==='aborted';
        const expected=plan.prefix+(wasCancelled?'':' complete');
        assert.equal(user.data.source.rpcId,requests[i]); assert.deepEqual(user.data.content,[{type:'text',text:plan.input}]);
        assert.ok(user.seq<msg.seq && msg.seq<stepEnd.seq); assert.equal(msg.data.turn,turn); assert.equal(stepEnd.data.turn,turn);
        assert.deepEqual(msg.data.message.content,[{type:'text',text:expected}]);
        assert.equal(msg.data.interrupted,wasCancelled?true:undefined);
        assert.equal(msg.data.message.source.provider,model.provider); assert.equal(msg.data.message.source.model,model.model);
        const attempt=only(feed.frames.filter(f=>f.type==='start'&&f.turn===turn),'one live attempt');
        const frames=feed.frames.filter(f=>f.attemptId===attempt.attemptId);
        assert.equal(textOnStream(frames),expected); const finish=only(frames.filter(f=>f.type==='end'),'one live settlement');
        assert.deepEqual(finish.outcome,{kind:'committed',eventType:'assistant/message',seq:msg.seq}); assert.equal(plan.calls,1);
        assert.equal(slice.some(e=>e.type==='tool/result'),false);
        return {sessionId:feed.sessionId,requestId:requests[i],turn,startSeq:start.seq,userSeq:user.seq,assistantSeq:msg.seq,stepEndSeq:stepEnd.seq,
          end:{type:end.type,seq:end.seq,time:end.time,data:end.data},sampleSha256:hash(expected),interrupted:msg.data.interrupted??false,
          liveChunks:frames.filter(f=>f.type==='chunk').length,streamSettlement:finish.outcome,modelRequests:plan.calls};
      });
    }
    const cancelled=contrast(left,journals[0],replay.feeds[0],[ra,rr],[plans.cancelled,plans.recovery],[abortReason,completed]);
    const peer=contrast(right,journals[1],replay.feeds[1],[rb],[plans.peer],[completed]);
    const stopping=observed.stopping.map(({sessionId,turn,aborted})=>({sessionId,turn,aborted}));
    assert.deepEqual(stopping,[{sessionId:b,turn:peer[0].turn,aborted:false},{sessionId:a,turn:cancelled[1].turn,aborted:false}]);
    assert.deepEqual(observed.rejected,faultMode==='reject'?[cancelled[0].end.seq]:[]);
    assert.deepEqual(observed.warnings,faultMode==='reject'?['cancelled-notice']:[]);
    return {mode:faultMode,provider:model.provider,model:model.model,hostPid:child.pid,clientPid:process.pid,
      cancel:{sessionId:a,accepted:cancel.accepted,bothPrefixesObserved:true,targetResponseEnded:false,peerHadNoEndUntilReleased:true},
      turns:[cancelled[0],peer[0],cancelled[1]],callbackEnds:observed.ends,turnStopping:stopping,rejected:observed.rejected,
      warnings:observed.warnings,networkRefusals:observed.networkRefusals,reconnectedBaselines:replay.feeds.map(f=>({sessionId:f.sessionId,cursor:f.snapshot.cursor,ends:ends(f.snapshot.records.map(r=>r.event)).map(e=>e.seq)}))};
  } finally {
    try { await live?.close(); await replay?.close(); }
    finally { if(child.exitCode===null && child.signalCode===null)child.kill('SIGKILL'); await model.close(); }
  }
}
try { console.log('GXDE_F108_CONTRAST '+JSON.stringify(await verify(process.argv[2]))); }
catch(error){const line=/turn-reason-(?:client|follow|model)\.mjs:(\d+):/.exec(error?.stack??'')?.[1]??'unknown';
  const detail=/^Host-[a-z-]+$/.test(error?.message??'')?error.message:error?.code??error?.name??'failure';
  process.stderr.write('F108_CONTRAST_FAILED '+stage+'-'+line+'-'+String(detail).replace(/[^\w-]/g,'')+'\n');process.exitCode=1;}
