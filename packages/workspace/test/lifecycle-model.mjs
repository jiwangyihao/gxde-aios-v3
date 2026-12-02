import assert from 'node:assert/strict';
import { defineTool } from '@deepseek-ai/dsh-tools';
import { expandAssistantStream } from '@deepseek-ai/dsh-llm';
import { KNOWN, bounded } from '../../../test/context-loopback.mjs';

const chunks=['block-start','text-delta','block-end','usage','finish'];
const toolName='edition_reference';
const marker=k=>'F108-own-'+k;
// One request and one step for this particular fixture; do not infer one step per user turn in general.
export async function verifyModelHooks({ctx,create,preset,prompt,receiver,mark}) {
  const agent=await create(preset), off=[], cases={}; let row, fault, toolCalls=0, notices=[];
  const log=ctx.logger.exporter({export(record){
    if(record.type==='warn' && record.args.some(v=>String(v).includes(marker('frame')))) notices.push(record.type);
  }});
  const add=key=>row.push(key);
  function enable(){
    off.push(agent.ctx.tools.register(defineTool({name:toolName,description:'Read a synthetic edition label.',parameters:{},
      output:{schema:{type:'string'},render:(_args,v)=>[{type:'text',text:v}]},execute(){toolCalls++;return 'Paper edition.';}}),{
      when({agent:owner}){assert.equal(owner,agent);add('select');if(fault==='selection')throw Error(marker(fault));return fault!=='unselected';}
    }));
    off.push(ctx.on('agent/pre-step',({agent:owner},next)=>{if(owner===agent){add('pre-step');if(fault==='step')throw Error(marker(fault));}return next();},{prepend:true}));
    off.push(ctx.on('agent/turn-stopping',({agent:owner})=>{if(owner===agent){add('turn-stopping');if(fault==='stopping')throw Error(marker(fault));}}));
    off.push(ctx.on('llm/stream',(options,next)=>{
      if(options.sessionId!==agent.id || options.purpose!==undefined)return next();
      add('request');assert.ok(Object.isFrozen(options));
      if(fault==='before')throw Error(marker(fault));
      add(options.tools?.some(t=>t.name===toolName)?'declared':'not-declared');
      const upstream=next(); return (async function*(){for await(const chunk of upstream){
        add('yield:'+chunk.type);if(fault==='chunk' && chunk.type==='text-delta')throw Error(marker(fault));yield chunk;
      }add('drained');})();
    },{prepend:true}));
    off.push(ctx.on('agent/assistant-stream',({agent:owner,frame})=>{
      if(owner!==agent)return;
      if(frame.type==='start')add({type:'start',attemptId:frame.attemptId,turn:frame.turn,step:frame.step});
      if(frame.type==='chunk') {add({type:'chunk',kind:frame.chunk.type,index:frame.index,attemptId:frame.attemptId});
        if(fault==='frame' && frame.chunk.type==='text-delta') throw Error(marker('frame'));}
      if(frame.type==='end')add({type:'end',attemptId:frame.attemptId,index:frame.index,outcome:frame.outcome});
    }));
  }
  function disable(){while(off.length)off.pop()();}
  async function run(key,expectedHTTP,expectedRecord,expectedChunks,enabled){
    mark('model-'+key);fault=key;row=[];notices=[];const calls=receiver.count(KNOWN);
    const {fresh,requestId}=await prompt(agent,'Read the synthetic edition label, '+key+'.');
    const of=t=>fresh.filter(e=>e.type===t);
    const ends=of('turn/end'),starts=of('turn/start');assert.equal(ends.length,1);assert.equal(starts.length,1);
    const end=ends[0],turn=end.data.turn,reason=end.data.reason;assert.equal(starts[0].data.turn,turn);
    const records=fresh.filter(e=>['assistant/message','assistant/attempt'].includes(e.type));assert.equal(records.length,expectedRecord?1:0);
    const record=records[0],durable=record?expandAssistantStream(record.data.stream).map(v=>v.chunk.type):[];
    assert.deepEqual(durable,expectedChunks);assert.equal(record?.type,expectedRecord);
    if(record)assert.ok(starts[0].seq<record.seq && record.seq<end.seq && record.data.turn===turn);
    if(record?.type==='assistant/message')assert.deepEqual(record.data.message.content,[{type:'text',text:'ok'}]);
    const received=receiver.count(KNOWN)-calls;assert.equal(received,expectedHTTP);
    const error=['selection','step','before','chunk','stopping'].includes(key);
    assert.equal(reason.kind,error?'error':'completed');if(error){assert.ok(reason.error.message.includes(marker(key)));if(key==='selection')assert.equal(reason.error.code,'TOOL_ACTIVATION_FAILED');}
    const phases=row.filter(x=>typeof x==='string'),frames=row.filter(x=>typeof x==='object');
    const pre=key!=='selection',dispatch=pre && key!=='step';
    const prefix=['select',...(pre?['pre-step']:[]),...(dispatch?['request']:[])];
    const upstream=key==='before'||!dispatch?[]:key==='chunk'?['block-start','text-delta']:chunks;
    const expected=[...prefix,...(upstream.length?[key==='unselected'?'not-declared':'declared']:[]),...upstream.map(x=>'yield:'+x),
      ...(upstream.length===chunks.length?['drained','turn-stopping']:[])];
    assert.deepEqual(phases,enabled?expected:[]);
    if(enabled && record){
      assert.equal(frames.length,durable.length+2);const [first]=frames,last=frames.at(-1);
      assert.equal(first.type,'start');assert.equal(first.turn,turn);assert.equal(first.step,record.data.step);
      assert.ok(frames.every(f=>f.attemptId===first.attemptId));
      assert.deepEqual(frames.slice(1,-1).map(f=>[f.type,f.index,f.kind]),durable.map((kind,i)=>['chunk',i,kind]));
      assert.deepEqual(last,{type:'end',attemptId:first.attemptId,index:durable.length,outcome:{kind:'committed',eventType:record.type,seq:record.seq}});
    }else assert.deepEqual(frames,[]);
    assert.equal(notices.length,key==='frame'?1:0);
    return {requestId,turn,sessionId:agent.id,hooks:phases,attemptId:frames[0]?.attemptId??null,frames:frames.length,
      http:received,settlement:record?.type??null,settledSeq:record?.seq??null,chunks:durable,end:reason.kind,errorCode:reason.error?.code??null,warnings:notices.length};
  }
  try {
    cases.beforeEnable=await run('off',1,'assistant/message',chunks,false);enable();
    for(const [key,hits,type,packed] of [['enabled',1,'assistant/message',chunks],['unselected',1,'assistant/message',chunks],
      ['selection',0,undefined,[]],['step',0,undefined,[]],['before',0,undefined,[]],['chunk',1,'assistant/attempt',['block-start']],
      ['frame',1,'assistant/message',chunks],['stopping',1,'assistant/message',chunks]]) cases[key]=await run(key,hits,type,packed,true);
    disable();cases.afterDisable=await run('off',1,'assistant/message',chunks,false);
    assert.equal(toolCalls,0);return {cases,toolBodiesRun:toolCalls};
  } finally {disable();log();}
}

// A real approval capability call in an actual open turn. Deny the harmless query; do not grant, dispatch a tool or change policy.
export async function verifyApprovalHooks({ctx,create,preset,prompt,mark}) {
  const agent=await create(preset); const toolName='edition_reference',cases={};
  const owner=req=>req.agent===agent && req.toolName===toolName; let entered,release,taps,refusals,mode;
  const gate=ctx.on('agent/pre-step',async(p,next)=>{if(p.agent===agent){entered.resolve();await release.promise;}return next();},{prepend:true});
  const reject=ctx.on('approval/request',(req,next)=>{if(!owner(req))return next();refusals++;return Promise.resolve('rejected');},{prepend:true});
  let remove;
  const enable=()=>ctx.on('approval/request',(req,next)=>{if(owner(req)){taps++;if(mode==='fault')throw Error(marker('approval'));}return next();},{prepend:true});
  try {
    for(const key of ['off','on','fault','removed']){
      mark('approval-'+key);mode=key;taps=refusals=0;if(key==='on')remove=enable();if(key==='removed'){remove();remove=undefined;}
      entered=Promise.withResolvers();release=Promise.withResolvers();
      const turn=prompt(agent,'Synthetic permission question.'); const settled=turn.then(x=>({x}),error=>({error}));
      let outcome;
      try{await bounded(Promise.race([entered.promise,settled.then(()=>{throw Error('Turn never reached the open-step barrier');})]));
        outcome=await ctx.approval.request({agent,toolName,reason:'Inspect the local edition label.',signal:AbortSignal.timeout(2000)});
      }finally{release.resolve();}
      const completed=await settled;if(completed.error)throw completed.error;
      const {fresh}=completed.x;const audit=fresh.filter(e=>e.type==='approval/asked'||e.type==='approval/decided');
      assert.deepEqual(audit.map(e=>e.type),['approval/asked','approval/decided']);assert.equal(audit[0].data.id,audit[1].data.id);
      assert.equal(audit[0].data.toolName,toolName);assert.equal(audit[1].data.outcome,outcome);
      assert.equal(outcome,key==='fault'?'unavailable':'rejected'); assert.equal(taps,key==='on'||key==='fault'?1:0);assert.equal(refusals,key==='fault'?0:1);
      const start=fresh.find(e=>e.type==='turn/start'),end=fresh.find(e=>e.type==='turn/end');assert.ok(start.seq<audit[0].seq && audit[1].seq<end.seq);
      assert.equal(end.data.reason.kind,'completed');cases[key]={sessionId:agent.id,turn:start.data.turn,id:audit[0].data.id,hook:taps,answerer:refusals,outcome,end:end.data.reason.kind};
    }
    return cases;
  }finally{release?.resolve();remove?.();reject();gate();}
}
