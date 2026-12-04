// External DSH consumer: a real authenticated mux socket, with evidence scoped by stream id.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { bounded } from '../../../test/context-loopback.mjs';

export async function connect(launch) {
  const url = new URL(launch);
  assert.equal(url.protocol, 'http:'); assert.equal(url.hostname, '127.0.0.1');
  const login = await fetch(url, {redirect:'manual', signal:AbortSignal.timeout(5000)});
  const cookie = login.headers.getSetCookie().map(v=>v.split(';')[0]).find(s=>s.startsWith('dsh-auth-'));
  assert.ok([302,303].includes(login.status) && cookie); await login.body?.cancel();
  async function rpc(method, args) {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/'+method, url.origin), {method:'POST', redirect:'error', signal:AbortSignal.timeout(6000),
      headers:{cookie, 'content-type':'application/json'},body:JSON.stringify({type:'client-request',method,rpcId,payload:{args}})});
    assert.equal(response.status,200); const reply = await response.json();
    assert.equal(reply.type,'server-response'); assert.equal(reply.rpcId,rpcId); assert.ok(reply.result.ok,method);
    return reply.result.value;
  }
  async function follow(ids) {
    const endpoint=new URL('/api/remote.mux',url.origin); endpoint.protocol='ws:';
    const socket=new WebSocket(endpoint,{headers:{cookie}}), subscriptions=new Map();
    const feeds=ids.map(sessionId=>{
      const rec={id:randomUUID(),sessionId,events:[],frames:[],snapshot:null}; subscriptions.set(rec.id,rec); return rec;
    });
    let changed=Promise.withResolvers(), failure, closed=false;
    function wake(){const old=changed;changed=Promise.withResolvers();old.resolve();}
    socket.addEventListener('close',()=>{closed=true;wake();});
    socket.addEventListener('error',()=>{failure=Error('Mux socket failed');wake();});
    socket.addEventListener('message',({data})=>{
      try {
        const msg=JSON.parse(data), rec=subscriptions.get(msg.streamId);
        assert.ok(rec && msg.type==='item','Unexpected subscription or mux frame');
        const item=msg.value;
        if(item.type==='snapshot'){assert.equal(rec.snapshot,null);assert.equal(item.header.id,rec.sessionId);assert.equal(item.hasMore,false);rec.snapshot=item;}
        else {assert.ok(rec.snapshot,'Missing opening snapshot'); if(item.type==='event')rec.events.push(item.event);
          else {assert.equal(item.type,'assistant-stream');rec.frames.push(item.frame);}}
      } catch(error){failure=error;}
      wake();
    });
    const until=predicate=>bounded((async()=>{for(;;){if(failure)throw failure;assert.ok(!closed,'Subscription closed early');const v=predicate();if(v)return v;await changed.promise;}})());
    const close=async()=>{if(socket.readyState===WebSocket.CLOSED)return;const done=once(socket,'close',{signal:AbortSignal.timeout(3000)});socket.close();await done;};
    try {
      await once(socket,'open',{signal:AbortSignal.timeout(4000)});
      for(const f of feeds)socket.send(JSON.stringify({type:'open',streamId:f.id,endpoint:'session/follow',payload:{args:{request:{address:{kind:'session',sessionId:f.sessionId},assistantStream:true,maxMessages:128}}}}));
      await until(()=>feeds.every(f=>f.snapshot));
      return {feeds,until,close};
    } catch(error){await close();throw error;}
  }
  return {rpc,follow};
}
