// Pinned Host admission diagnostic, not an account-management endpoint or a synthetic permission policy.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {join} from 'node:path';
import {contextHome,startContextHost} from '../../../test/context-host.mjs';

const prefix='GXDE_OPERATOR_ADMISSION ',lookup='session/modelCatalog';
let stage='profile';
async function baseline(origin,cookie){
  const url=new URL('/api/remote.mux',origin);url.protocol='ws:';
  const socket=new WebSocket(url,{headers:{cookie}}),signal=AbortSignal.timeout(3500);
  try{
    await once(socket,'open',{signal});const streamId=randomUUID(),next=once(socket,'message',{signal});
    socket.send(JSON.stringify({type:'open',streamId,endpoint:'remoteAccess/follow',payload:{args:{}}}));
    const [message]=await next,frame=JSON.parse(message.data);assert.equal(frame.type,'item');assert.equal(frame.streamId,streamId);
    socket.send(JSON.stringify({type:'cancel',streamId}));return frame.value;
  }finally{
    if(socket.readyState===WebSocket.OPEN){const closed=once(socket,'close',{signal:AbortSignal.timeout(3500)});socket.close();await closed;}
    else if(socket.readyState===WebSocket.CONNECTING)socket.close();
  }
}
async function main(){
  const root=await contextHome(),host=await startContextHost({...root,patches:[{insert:[{id:'gxde-plugin-account-cost',name:import.meta.resolve('gxde-plugin-account-cost'),config:{statePath:join(root.home,'account-store.json')}}]}]});
  try{
    const {ctx}=host;assert.ok(ctx.gxdeAccountCost);const origin=new URL(ctx.webApp.getAdvertisedUrl()).origin;
    const ids=new Set(),observed=[];
    // Observe normal admission on the actual incoming HTTP request. Do not replace the peer or RPC result.
    const off=ctx.on('connection/request',async(req,_res,next)=>{
      if(req.method==='POST' && req.url==='/api/'+lookup){const admission=ctx.connection.admit(req);assert.ok('peer' in admission);
        const {peer}=admission;assert.ok(!ids.has(peer.id));ids.add(peer.id);
        assert.deepEqual(peer.principal,{kind:'owner'});observed.push({principalKind:peer.principal.kind,interactions:peer.interactions});}
      return next();
    });
    const operators=[];
    try{for(const interactions of ['none','answer']){
      stage='exchange-'+interactions;const target=new URL(ctx.connection.authenticatedUrl(new URL('/connect',origin).href));target.searchParams.set('interactions',interactions);
      const exchanged=await fetch(target,{redirect:'manual',signal:AbortSignal.timeout(3500)});await exchanged.body?.cancel();assert.equal(exchanged.status,302);
      assert.equal(new URL(exchanged.headers.get('location'),target).pathname,'/api/remote.mux');
      const cookie=exchanged.headers.getSetCookie().map(value=>value.split(';',1)[0]).find(value=>value.startsWith('dsh-auth-'));assert.ok(cookie);
      stage='unary-'+interactions;const rpcId=randomUUID(),reply=await fetch(new URL('/api/'+lookup,origin),{method:'POST',headers:{cookie,'content-type':'application/json'},
        body:JSON.stringify({type:'client-request',method:lookup,rpcId,payload:{args:{}}}),signal:AbortSignal.timeout(5000),redirect:'error'});
      assert.equal(reply.status,200);const frame=await reply.json();assert.ok(frame.type==='server-response' && frame.rpcId===rpcId && frame.result.ok);
      assert.equal(observed.length,operators.length+1);assert.equal(observed.at(-1).interactions,interactions);
      stage='baseline-'+interactions;const access=await baseline(origin,cookie);assert.deepEqual(access,{type:'baseline',owner:true});
      operators.push({requestedInteractions:interactions,admitted:observed.at(-1),exchangeStatus:exchanged.status,unary:lookup,unarySucceeded:true,accessBaseline:access});
    }}finally{off();}
    assert.equal(ids.size,2);assert.equal(host.network.blocked,0);
    return {dsh:'0.2.2-rc.1',node:process.version,carrier:'DSH /connect + HTTP RPC + WebSocket remoteAccess/follow',operators,distinctPeers:ids.size,blockedOperations:host.network.blocked,
      scope:'Only native operator admission and access baselines. No account-management route was installed or called; no account, credential or model list is included. This is not a denial, expiration, or Qt editor receipt.'};
  }finally{await host.close();}
}
try{console.log(prefix+JSON.stringify(await main()));}
catch(error){const line=String(error?.stack).match(/operator-admission-host\.mjs:(\d+)/)?.[1]??'host';process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+stage+'-'+line+'\n');process.exitCode=1;}
