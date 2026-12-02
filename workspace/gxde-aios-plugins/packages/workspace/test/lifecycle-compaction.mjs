import assert from 'node:assert/strict';
import { KNOWN, SUMMARY, THRESHOLD } from '../../../test/context-loopback.mjs';

const tag=k=>'F108-compaction-'+k;
function point(e){
  if(['compaction/start','compaction/summary','compaction/end'].includes(e.type))return {stage:e.type.slice(11),seq:e.seq,id:e.data.compactionId};
  if(e.type==='user/message' && e.surfaceOp?.op==='replace' && e.data.source?.kind==='compact-checkpoint')return {stage:'replace',seq:e.seq,id:e.data.source.compactionId};
}
export async function verifyCompactionHooks({ctx,rpc,create,events,prompt,preset,receiver,mark}) {
  const cases={}, off=[]; let current;
  const stop=()=>{while(off.length)off.pop()();};
  const warn=ctx.logger.exporter({export(row){
    if(!current || row.type!=='warn')return;
    const text=row.args.filter(v=>typeof v==='string').join(' ');
    if(text.includes(tag(current.fault)))current.warnings.push(text.includes('continuing the turn')?'continue':'observer');
  }});
  function start(){
    off.push(ctx.on('session/event',(s,e)=>{
      if(s!==current?.agent.session)return;
      const seen=point(e);if(!seen)return;
      current.seen.push({...seen,committed:s.eventAt(e.seq)?.type===e.type});
      if(seen.stage===current.fault)throw Error(tag(current.fault));
    }));
    off.push(ctx.on('compaction/summary-error',({session,sourceEventSeqs},next)=>{
      if(session!==current?.agent.session)return next();
      current.recovery.push([...sourceEventSeqs]);
      if(current.fault==='recovery')throw Error(tag('recovery'));return next();
    },{prepend:true}));
  }
  const seed=async a=>{const {fresh}=await prompt(a,'Birch notes. '.repeat(160));assert.equal(fresh.find(e=>e.type==='turn/end')?.data.reason.kind,'completed');};
  async function run(key,agent,{manual=true,outcome='success',enabled=true,fault='none'}={}){
    mark('compact-'+key);
    const cursor=(await rpc('session/state',{request:{sessionId:agent.id}})).cursor;
    const before=receiver.count(SUMMARY),ordinary=receiver.count(KNOWN),nodes=[...agent.session.surface.nodes];
    current={agent,fault,seen:[],recovery:[],warnings:[]};
    if(outcome!=='noop')receiver.plan(outcome);
    const command=manual?await rpc('commands/execute',{agentId:agent.id,line:'/compact',submittedAttachments:[]}):null;
    if(!manual)await prompt(agent,'Continue with the pressure check.');
    const fresh=(await events(agent.id)).filter(e=>e.seq>cursor), rows=fresh.map(point).filter(Boolean);
    const want=outcome==='noop'?[]:outcome==='success'?['start','summary','replace','end']:['start','end'];
    assert.deepEqual(rows.map(r=>r.stage),want);
    assert.deepEqual(current.seen,enabled?rows.map(r=>({...r,committed:true})):[]);
    const summaryHTTP=receiver.count(SUMMARY)-before,normalHTTP=receiver.count(KNOWN)-ordinary;
    assert.equal(summaryHTTP,outcome==='noop'?0:1); assert.equal(normalHTTP,manual?0:1);
    assert.equal(current.recovery.length,enabled && outcome==='failure'?1:0);
    for(const selected of current.recovery){assert.ok(selected.length>0 && selected.every(seq=>nodes.includes(seq)));}
    const startEvent=fresh.find(e=>e.type==='compaction/start'),endEvent=fresh.find(e=>e.type==='compaction/end');
    const turn=fresh.find(e=>e.type==='turn/end');
    if(rows.length){
      assert.ok(rows.every(row=>row.id===startEvent.data.compactionId));
      assert.ok(rows.every((r,i)=>i===0||rows[i-1].seq<r.seq));
      assert.equal(startEvent.data.turn,manual?null:turn.data.turn);assert.equal(endEvent.data.turn,startEvent.data.turn);
      for(const e of fresh.filter(e=>e.type.startsWith('compaction/')))assert.equal(e.data.sourceCommandId,command?.commandId);
      assert.equal(Object.hasOwn(endEvent.data,'error'),outcome==='failure');
      if(fault==='recovery')assert.ok(endEvent.data.error.includes(tag(fault)));
      if(outcome==='success'){
        const summary=fresh.find(e=>e.type==='compaction/summary'),replacement=fresh.find(e=>e.surfaceOp?.op==='replace');
        assert.equal(summary.data.provider,SUMMARY);assert.equal(summary.data.llmStreamCall,true);
        assert.deepEqual(replacement.sourceEventSeqs,[startEvent.seq,summary.seq,...summary.data.shadowedSeqs]);
        assert.ok(summary.data.shadowedSeqs.length && agent.session.surface.nodes.includes(replacement.seq));
      }else if(manual)assert.deepEqual(agent.session.surface.nodes,nodes);
    }
    if(manual){
      assert.ok(command && typeof command.commandId==='string' && !turn);
      assert.equal(command.result.kind,outcome==='failure'?'error':'success');
      if(outcome==='noop')assert.equal(command.result.text,'No compactable history yet.');
      if(outcome==='success')assert.equal(command.result.sourceEventSeq,rows[1].seq);
      if(outcome==='failure')assert.match(command.result.text,/could not produce a useful summary/);
      assert.ok(fresh.some(e=>e.type==='command/done' && e.data.commandId===command.commandId && e.data.kind===command.result.kind));
    }else{
      assert.equal(turn.data.reason.kind,'completed');assert.ok(fresh.some(e=>e.type==='assistant/message' && e.data.turn===turn.data.turn));
    }
    if(['start','summary','end'].includes(fault))assert.deepEqual(current.warnings,['observer']);
    if(!manual && fault==='recovery')assert.ok(current.warnings.includes('continue'));
    const summary={sessionId:agent.id,action:manual?'/compact':'turn pressure',commandId:command?.commandId??null,turn:turn?.data.turn??null,
      transactionId:rows[0]?.id??null,journal:rows,observed:current.seen.map(r=>r.stage),recoveryCalls:current.recovery.length,
      summaryHTTP,normalHTTP,terminal:command?.result.kind??turn.data.reason.kind,warnings:current.warnings};current=undefined;return summary;
  }
  async function pressurized(){
    const a=await create(preset);await seed(a);await prompt(a,'Continue the synthetic notes.');
    const before=ctx.tokenMeter.measure(a.session);assert.ok(before.totalTokens<THRESHOLD);
    await prompt(a,'c'.repeat(4*(THRESHOLD-before.surfaceTokens+32)));
    assert.ok(ctx.tokenMeter.measure(a.session).totalTokens>=THRESHOLD);return a;
  }
  try{
    const manual=await create(preset);start();cases.empty=await run('empty',manual,{outcome:'noop'});stop();
    await seed(manual);cases.beforeEnable=await run('before-enable',manual,{enabled:false});start();
    for(const key of ['enabled','start','summary','end']){await seed(manual);cases[key]=await run(key,manual,{fault:key==='enabled'?'none':key});}
    await seed(manual);cases.serviceFailure=await run('summary-refusal',manual,{outcome:'failure'});
    cases.recoveryFailure=await run('recovery-failure',manual,{outcome:'failure',fault:'recovery'});
    cases.nextSuccess=await run('after-failure',manual);
    const automatic=await pressurized();cases.autoFailure=await run('pressure-failure',automatic,{manual:false,outcome:'failure',fault:'recovery'});
    assert.ok(ctx.tokenMeter.measure(automatic.session).totalTokens>=THRESHOLD);
    cases.autoSuccess=await run('pressure-success',automatic,{manual:false});stop();
    await seed(manual);cases.afterDisable=await run('after-disable',manual,{enabled:false});
    cases.autoDisabled=await run('pressure-disabled',await pressurized(),{manual:false,enabled:false});
    return cases;
  }finally{stop();warn();}
}
