import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdir,writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const source = 'packages/workspace/test/native-host.mjs (@deepseek-ai/dsh 0.2.2-rc.1, isolated loopback)';
export const record = (fields) => ({provenance:{kind:'captured-host',source},...structuredClone(fields)});
export async function writeCapture(name,value){
  const dir=process.env.GXDE_CAPTURE_DIR; if(!dir) return;
  await mkdir(dir,{recursive:true,mode:0o700}); await writeFile(join(dir,name),JSON.stringify(value,null,2)+'\n',{mode:0o600});
}
/** No HTTP headers, tokens, settings files or user content enter the recorder. */
export function normalizeCases(cases){
  const ids=new Map(); const uuid=/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
  const home=process.env.HOME;
  return JSON.parse(JSON.stringify(cases,(key,v)=>{
    if(typeof v==='number' && /^(time|createdAt|updatedAt|timestamp)$/i.test(key)) return 1700000000000;
    if(typeof v!=='string') return v;
    if(/^\d{4}-\d\d-\d\dT\d\d:/.test(v)) return '2023-11-14T22:13:20.000Z';
    return v.replaceAll(home,'/example').replace(uuid,id=>{
      if(!ids.has(id)) ids.set(id,'00000000-0000-4000-8000-'+String(ids.size+1).padStart(12,'0'));
      return ids.get(id);
    });
  }));
}
export async function captureUi(origin,cookie,sessionId){
  const caps='v=1&app=0.10.0&locale=en-US&surfaces=panels,turn.note,session.tab&components=text';
  const path='/dsh-go/v1/contributions?'+caps;
  const anonymous=await fetch(new URL(path,origin)); assert.ok([401,403].includes(anonymous.status),'bridge must not publish anonymously');
  const get=async(url)=>{const res=await fetch(new URL(url,origin),{headers:{cookie}}); assert.equal(res.status,200); return res.json();};
  const live=await get(path); const row=live.plugins.find(p=>p.pkg==='gxde-plugin-workspace');
  assert.equal(row?.state,'ok',JSON.stringify(row)); assert.ok(row.native);
  assert.equal(row.contributes.panels.find(p=>p.id==='group')?.ready,true);
  assert.equal(row.contributes['turn.note'].find(n=>n.id==='workspace-turn')?.ready,true);
  const view=await get('/dsh-go/v1/views/gxde-plugin-workspace/group?'+caps+'&sessionId='+encodeURIComponent(sessionId));
  assert.equal(view.data?.label,'Code workspace',JSON.stringify(view));
  await writeCapture('live-contributions.json',live);
}
/** Reconnect a real authenticated /api/remote.mux socket, not just an in-process iterator. */
export async function captureMux(origin,cookie,shared,sessionId,workspaceId,title,cases){
  for(let gen=0;gen<2;gen++){
    const url=new URL('/api/remote.mux',origin); url.protocol='ws:';
    const ws=new WebSocket(url,{headers:{cookie}});
    const pending=new Map(); const frames=[];
    const first=(id)=>new Promise((resolve,reject)=>{
      const timeout=setTimeout(()=>reject(new Error('No DSH mux item for '+id)),3500);
      pending.set(id,m=>{clearTimeout(timeout);if(m.type==='item')resolve(m);else reject(new Error(JSON.stringify(m)));});
    });
    ws.addEventListener('message',e=>{const m=JSON.parse(e.data);const f=pending.get(m.streamId); if(f){pending.delete(m.streamId); f(m);}});
    async function open(frame){ const response=first(frame.streamId); ws.send(JSON.stringify(frame)); return await response; }
    try {
      await once(ws,'open',{signal:AbortSignal.timeout(3500)});
      const handshake=structuredClone(shared['mux-open'].frames[0]); handshake.streamId=crypto.randomUUID();
      const ready=await open(handshake); assert.equal(ready.value.type,shared['mux-open'].frames[1].value.type);
      if(gen===0) cases['mux-open']=record({frames:[handshake,ready]});
      const expected=shared[gen?'session-follow-reconnect':'session-follow'];
      const follow=structuredClone(expected.frames[0]);
      follow.streamId=crypto.randomUUID();follow.payload.args.request.address.sessionId=sessionId;
      const snapshot=await open(follow); assert.equal(snapshot.value.type,expected.frames[1].value.type); assert.equal(snapshot.value.header.id,sessionId);
      assert.deepEqual(Object.keys(snapshot.value).sort(),Object.keys(expected.frames[1].value).sort());
      assert.equal(snapshot.value.records.findLast(r=>r.event.type==='session/title')?.event.data.title,title);
      frames.push(follow,snapshot);
      const cancel={...expected.frames.at(-1),streamId:follow.streamId};assert.equal(cancel.type,'cancel');ws.send(JSON.stringify(cancel));frames.push(cancel);
      cases[gen?'session-follow-reconnect':'session-follow']=record({frames});
      if(!gen){ const expectedGroup=shared['workspace-follow']; const wf=structuredClone(expectedGroup.frames[0]); wf.streamId=crypto.randomUUID();
        const baseline=await open(wf); assert.equal(baseline.value.type,expectedGroup.frames[1].value.type); assert.ok(baseline.value.value.items.some(w=>w.workspaceId===workspaceId));
        cases['workspace-follow']=record({frames:[wf,baseline]}); }
    } finally { if(ws.readyState===WebSocket.OPEN){const closed=once(ws,'close',{signal:AbortSignal.timeout(3500)});ws.close();await closed;} }
  }
}
