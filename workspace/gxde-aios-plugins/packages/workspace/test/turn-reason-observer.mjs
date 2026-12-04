// Passive Cordis consumers on the stock Web Host. The client and model receiver live in a different process.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const receive = async () => (await once(process, 'message', {signal:AbortSignal.timeout(15000)}))[0];
const emit = packet => new Promise((resolve, reject) => process.send(packet, error => error ? reject(error) : resolve()));
let host, phase = 'isolation';
try {
  const incoming = receive();
  await emit({type:'listening'});
  const {origin, provider, model, secret} = await incoming;
  const home = await contextHome();
  const url = new URL(origin);
  assert.equal(url.origin, origin); assert.equal(url.hostname, '127.0.0.1'); assert.equal(url.protocol, 'http:');
  const credential = 'GXDE_' + randomUUID().replaceAll('-', '');
  phase = 'boot';
  host = await startContextHost({...home, allowedOrigins:[origin], patches:[
    {id:'agent-default-model',config:{provider,model}},
    {id:'llm-pi-ai',config:{providers:{[provider]:{api:'openai-completions',baseURL:origin+'/v1',apiKeyEnv:credential,
      models:[{id:model,input:['text'],contextWindow:32768}],timeoutMs:12000,retryPolicy:{mode:'normal',maxRetries:0}}}}},
  ]});
  const {ctx,rpc} = host;
  assert.equal(ctx.profileContext.name,'web'); assert.ok(ctx.profileContext.startedBundles.includes('@deepseek-ai/dsh-base'));
  await rpc('credentials/set',{ref:credential,value:secret});
  // The process capability only crosses this private IPC pipe, never stdout or the evidence file.
  const subscription = receive();
  await emit({type:'ready',launch:ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl())});
  phase = 'subscribe';
  const {cancelled, peer, faultMode} = await subscription;
  assert.ok(cancelled && peer && cancelled !== peer); assert.ok(['control','reject'].includes(faultMode));
  const owns = id => id === cancelled || id === peer;
  const ends = [], stopping = [], rejected = [], warnings = [];
  const warned = Promise.withResolvers();
  const fault = new Error('synthetic cancelled-notice '+randomUUID());
  const offLog = ctx.logger.exporter({colors:false,export(record) {
    if (record.type !== 'warn' || record.args[0] !== 'session "'+cancelled+'": session/event listener rejected: '+String(fault)) return;
    warnings.push('cancelled-notice'); warned.resolve();
  }});
  try {
    // Unlike the published completed-turn failure test, only the user's aborted notification fails here.
    await ctx.plugin({name:'turn-reason-cancel-observer',apply(scope) {
      scope.on('session/event',(session,event) => {
        if(session.id !== cancelled || event.type !== 'turn/end' || event.data.reason.kind !== 'aborted') return;
        if (faultMode === 'reject') { rejected.push(event.seq); return Promise.reject(fault); }
      });
    }});
    await ctx.plugin({name:'turn-reason-consumer',apply(scope) {
      scope.on('agent/turn-stopping',({agent,turn,signal}) => {
        if(owns(agent.id)) stopping.push({sessionId:agent.id,turn,aborted:signal.aborted});
      });
      scope.on('session/event',(session,event) => {
        if(owns(session.id) && event.type === 'turn/end') ends.push({sessionId:session.id,
          event:{type:event.type,seq:event.seq,time:event.time,data:event.data}, nextSeq:session.seq});
      });
    }});
    const finish = receive();
    await emit({type:'observing'});
    phase = 'report'; assert.equal((await finish).type,'finish');
    if (faultMode === 'reject') await Promise.race([warned.promise, once(AbortSignal.timeout(3000),'abort').then(()=>{throw Error('Missing observer diagnostic');})]);
    assert.equal(host.network.blocked,0);
    await emit({type:'report',ends,stopping,rejected,warnings,networkRefusals:host.network.blocked});
  } finally { offLog(); }
} catch {
  if(process.connected) await emit({type:'failed',phase});
  process.exitCode = 1;
} finally {
  await host?.close();
  if(process.connected) process.disconnect();
}
