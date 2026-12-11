// Observe the real post-commit session/event notification, not an intervention in turn stopping.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { readlink } from 'node:fs/promises';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';
import { bounded, KNOWN, LocalAdapter, localReceiver, MODEL } from '../../../test/context-loopback.mjs';

const inputs = ['Read the first local edition label.', 'Read the second local edition label.', 'Read the final local edition label.'];
let stage = 'isolation';
async function verify(mode) {
  assert.ok(mode === 'resolve' || mode === 'reject');
  assert.equal(process.pid, 1);
  for (const ns of ['net','pid']) assert.notEqual(await readlink('/proc/self/ns/' + ns), process.env['GXDE_OUTER_' + ns.toUpperCase()]);
  assert.equal(process.env.DBUS_SESSION_BUS_ADDRESS, 'unix:abstract=gxde-f108-private');
  assert.equal(process.env.DISPLAY, undefined); assert.equal(process.env.WAYLAND_DISPLAY, undefined);
  const root = await contextHome(), receiver = await localReceiver();
  const gate = Promise.withResolvers(), settled = Promise.withResolvers(), warned = Promise.withResolvers();
  const failure = new Error('f108-owned-turn-end-' + randomUUID()), callbacks = [], order = [];
  let host, offLog, offProbe, firstOutcome = 'not-called', warnings = 0;
  try {
    stage = 'boot';
    host = await startContextHost({ ...root, allowedOrigins: [receiver.origin], patches: [
      {id:'llm-pi-ai',disabled:true}, {id:'agent-default-model',config:{provider:KNOWN,model:MODEL}},
    ] });
    const {ctx,rpc} = host;
    ctx.llm.registerAdapter([KNOWN], new LocalAdapter(receiver.origin));
    const {workspace} = await rpc('workspace/create', {request:{path:root.workspace}});
    const {sessionId} = await rpc('session/create', {request:{workspaceId:workspace.workspaceId,agentPreset:'standard'}});
    const {selected} = await rpc('session/selectModel', {request:{sessionId,provider:KNOWN,model:MODEL}});
    assert.deepEqual(selected, {provider:KNOWN,model:MODEL});
    const warning = 'session "' + sessionId + '": session/event listener rejected: ' + String(failure);
    offLog = ctx.logger.exporter({colors:false, export(record) {
      if (record.type !== 'warn' || record.args[0] !== warning) return;
      warnings++; order.push('host-reported-rejection'); warned.resolve();
    }});
    function record(subscriber, session, event) {
      order.push(subscriber);
      callbacks.push({subscriber, turn:event.data.turn, seq:event.seq, reason:event.data.reason, logLength:session.seq});
    }
    // These are ordinary Cordis plugins with no commands, tools or I/O of their own.
    await ctx.plugin({name:'f108-turn-end-probe', apply(scope) {
      offProbe = scope.on('session/event', (session, event) => {
        if (session.id !== sessionId || event.type !== 'turn/end') return;
        record('probe',session,event);
        if (firstOutcome !== 'not-called') return; // Only the first callback is held or faulted.
        firstOutcome = 'pending';
        return gate.promise.then(() => {
          firstOutcome = mode === 'reject' ? 'rejected' : 'fulfilled';
          order.push(firstOutcome); settled.resolve();
          if (mode === 'reject') throw failure; // The promise returned to the dispatcher rejects.
        });
      });
    }});
    await ctx.plugin({name:'f108-turn-end-consumer', apply(scope) {
      scope.on('session/event', (session,event) => {
        if (session.id === sessionId && event.type === 'turn/end') record('later-subscriber',session,event);
      });
    }});
    async function events() {
      const page = await rpc('session/events', {request:{address:{kind:'session',sessionId},maxMessages:128}});
      assert.equal(page.hasMore,false); return page.records.filter(r=>r.type==='event').map(r=>r.event);
    }
    async function prompt(input, probeRegistered = true) {
      const {cursor} = await rpc('session/state', {request:{sessionId}}), requestId = randomUUID(), before = receiver.calls.length;
      const ack = await rpc('session/prompt', {request:{sessionId,requestId,mode:'queue',content:[{type:'text',text:input}]}});
      assert.equal(ack.accepted,true);
      const wait = await rpc('session/wait', {request:{sessionId,timeoutMs:4000}}); assert.equal(wait.reason,'idle');
      const fresh = (await events()).filter(e=>e.seq>cursor);
      const one = (type, matches=()=>true) => {
        const found=fresh.filter(e=>e.type===type && matches(e));
        if (found.length!==1) throw Object.assign(new Error('Unexpected native event count'),{code:'count-'+type.replace('/','-')+'-'+found.length});
        return found[0];
      };
      const start=one('turn/start'), user=one('user/message',e=>e.data.source?.kind==='user' && e.data.source.rpcId===requestId);
      const assistant=one('assistant/message'), stepEnd=one('step/end'), end=one('turn/end');
      assert.deepEqual(user.data.content,[{type:'text',text:input}]);
      assert.deepEqual(assistant.data.message.content,[{type:'text',text:'ok'}]);
      assert.equal(assistant.data.message.source.provider,KNOWN); assert.equal(assistant.data.message.source.model,MODEL);
      assert.ok(start.seq<user.seq && user.seq<assistant.seq && assistant.seq<stepEnd.seq && stepEnd.seq<end.seq);
      assert.equal(start.data.turn,end.data.turn); assert.deepEqual(end.data.reason,{kind:'completed'});
      const arrivals=receiver.calls.slice(before); assert.deepEqual(arrivals.map(r=>[r.provider,r.outcome]),[[KNOWN,'success']]);
      const participants=callbacks.filter(e=>e.turn===end.data.turn);
      assert.deepEqual(participants.map(e=>e.subscriber),probeRegistered?['probe','later-subscriber']:['later-subscriber']);
      assert.ok(participants.every(e=>e.seq===end.seq && e.logLength===end.seq+1 && e.reason.kind==='completed'));
      order.push('client-read-end');
      return {requestId,input,turn:end.data.turn,startSeq:start.seq,userSeq:user.seq,assistantSeq:assistant.seq,stepEndSeq:stepEnd.seq,
        endSeq:end.seq,endReason:end.data.reason,wait:wait.reason,httpReceipts:arrivals.length,assistantMessageId:assistant.data.message.id};
    }
    stage = 'first-turn'; const first = await prompt(inputs[0]);
    const observedBeforeSettlement = firstOutcome === 'pending'; assert.ok(observedBeforeSettlement);
    stage = 'settlement'; gate.resolve(); await bounded(settled.promise);
    if (mode === 'reject') await bounded(warned.promise);
    stage = 'next-turn'; const next = await prompt(inputs[1]);
    assert.notEqual(next.requestId,first.requestId); assert.notEqual(next.assistantMessageId,first.assistantMessageId);
    assert.ok(first.endSeq<next.startSeq); assert.equal(next.turn,first.turn+1);
    stage = 'remove-probe'; offProbe(); offProbe = undefined;
    const afterRemoval = await prompt(inputs[2],false);
    assert.ok(next.endSeq<afterRemoval.startSeq); assert.equal(afterRemoval.turn,next.turn+1);
    const turns = [first,next,afterRemoval];
    const terminals=(await events()).filter(e=>e.type==='turn/end').map(e=>({seq:e.seq,reason:e.data.reason}));
    assert.deepEqual(terminals,turns.map(t=>({seq:t.endSeq,reason:t.endReason})));
    assert.deepEqual(order,['probe','later-subscriber','client-read-end',mode==='reject'?'rejected':'fulfilled',
      ...(mode==='reject'?['host-reported-rejection']:[]),'probe','later-subscriber','client-read-end','later-subscriber','client-read-end']);
    assert.equal(warnings,mode==='reject'?1:0); assert.equal(receiver.failure,false); assert.equal(host.network.blocked,0);
    return {mode,sessionId,observedBeforeSettlement,firstOutcome,warnings,order,callbacks,turns,terminals,probeRemovedBeforeTurn:afterRemoval.turn,blockedOperations:host.network.blocked};
  } finally {
    gate.resolve(); offProbe?.(); offLog?.();
    try { await host?.close(); } finally { await receiver.close(); }
  }
}
try { console.log('GXDE_F108_END ' + JSON.stringify(await verify(process.argv[2]))); }
catch (err) {
  const line=String(err?.stack).match(/lifecycle-turn-end-host\.mjs:(\d+)/)?.[1] ?? 'host';
  const label=[stage,line,err?.code].filter(Boolean).join('-').replace(/[^\w-]/g,'-');
  process.stderr.write('F108_FAILED '+label+'\n'); process.exitCode=1;
}
