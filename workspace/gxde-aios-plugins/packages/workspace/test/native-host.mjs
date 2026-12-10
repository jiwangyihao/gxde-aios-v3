// Runs in a throwaway DSH_HOME using the installation pinned in bun.lock, under Node 24.
import assert from 'node:assert/strict';
import { readFile, mkdir, realpath, symlink, writeFile } from 'node:fs/promises';
import { resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadLayeredEnv } from '@deepseek-ai/dsh-app-boot';
import { prepareProfile, runProfile } from '@deepseek-ai/dsh/profile-boot';
import { captureMux, captureUi, normalizeCases, record, writeCapture } from './capture.mjs';
const sharedDir=process.env.GXDE_CONTRACTS_DIR ?? fileURLToPath(new URL('../../../../contracts/',import.meta.url));
const contract=JSON.parse(await readFile(join(sharedDir,'contract.json'),'utf8')); assert.equal(contract.version,1);
const shared=JSON.parse(await readFile(join(sharedDir,contract.parts.protocol,'samples.json'),'utf8')).cases;
const sample=id=>structuredClone(shared[id]);
const dir = resolve('project'); await mkdir(dir);
const profile = prepareProfile('web');
const modules = join(profile.dir,'node_modules'); await mkdir(modules,{recursive:true});
await symlink(fileURLToPath(new URL('..',import.meta.url)),join(modules,'gxde-plugin-workspace'),'junction');
const bridgePatch=resolve('bridge.patch.json');
await writeFile(bridgePatch,JSON.stringify([{insert:[{id:'dsh-go-bridge',name:fileURLToPath(import.meta.resolve('dsh-go-bridge'))}]}]));
const {ctx,shutdown} = await runProfile({profile:'web', args:['--no-open','--host','127.0.0.1','--port','0'],
  environment:loadLayeredEnv('gxde-workspace-test'), patchFiles:[bridgePatch,fileURLToPath(new URL('../cordis.patch.yml',import.meta.url))]});
const stop = new AbortController();
try {
  const service=ctx.get('gxdeWorkspace'); assert.ok(service,'workspace patch did not register its service');
  const origin=ctx.get('webApp').getAdvertisedUrl();
  const login=await fetch(ctx.get('connection').authenticatedUrl(origin),{redirect:'manual'});
  assert.ok([302,303].includes(login.status),'stock loopback login did not redirect');
  const cookie=login.headers.getSetCookie().map(s=>s.split(';')[0]).find(s=>s.startsWith('dsh-auth-')); assert.ok(cookie,'missing authority-bound cookie');
  const cases={};
  async function rpc(frame, caseId) {
    const res=await fetch(new URL('/api/'+frame.method,origin),{method:'POST',headers:{'Content-Type':'application/json',cookie},body:JSON.stringify(frame)});
    assert.equal(res.status,200); const response=await res.json(); assert.equal(response.type,'server-response'); assert.equal(response.rpcId,frame.rpcId);
    if(caseId) cases[caseId]=record({request:frame,response});
    return response.result;
  }
  const first=await service.openDirectory(dir); assert.equal(first.created,true);
  const ws=sample('workspace-create').request; ws.payload.args.request.path=dir;
  const same=await rpc(ws,'workspace-create'); assert.equal(same.ok,true);
  assert.equal(same.value.created,shared['workspace-create'].response.result.value.created); assert.deepEqual(same.value.workspace,first.workspace);
  const initialWorkspace=same.value.workspace;
  assert.equal(typeof initialWorkspace.workspaceId,'string'); assert.ok(initialWorkspace.workspaceId.length>0);
  assert.equal(initialWorkspace.workspaceId,first.ref.workspaceId);
  assert.equal(initialWorkspace.path,await realpath(dir)); assert.equal(initialWorkspace.title,'project');
  assert.deepEqual(initialWorkspace.sessionIds,[]);
  for (const instant of [initialWorkspace.createdAt,initialWorkspace.updatedAt]) {
    assert.equal(typeof instant,'string'); assert.ok(Number.isFinite(Date.parse(instant)));
    assert.equal(new Date(instant).toISOString(),instant);
  }
  assert.ok(Date.parse(initialWorkspace.createdAt)<=Date.parse(initialWorkspace.updatedAt));
  assert.equal(typeof initialWorkspace.orderRevision,'string'); assert.ok(initialWorkspace.orderRevision.length>0);
  const invalid=sample('unary-error').request; invalid.payload.args.request.path=join(dir,'missing');
  const failure=await rpc(invalid,'workspace-invalid-path'); assert.equal(failure.error.code,shared['unary-error'].response.result.error.code);
  await assert.rejects(service.openDirectory(join(dir,'missing')));
  const foreignCase=shared['workspace-foreign-host'];
  const foreign={...first.ref,hostId:foreignCase.input.hostId};
  await assert.rejects(service.createSession(foreign), e=>{
    cases['workspace-foreign-host']={provenance:{kind:'captured-function',source:'WorkspaceService.createSession'},origin:'gxde-extension',input:foreign,error:{name:e.name,message:e.message}};
    assert.deepEqual({name:e.name,message:e.message},foreignCase.error); return e instanceof RangeError;
  });
  const secondDir=join(dir,'second'); await mkdir(secondDir); const second=await service.openDirectory(secondDir);
  const body=sample('session-create').request; body.payload.args.request.workspaceId=first.ref.workspaceId;
  const [a,b,overWire]=await Promise.all([service.createSession(first.ref),service.createSession(first.ref),rpc(body,'session-create')]);
  assert.equal(overWire.ok,true,JSON.stringify(overWire)); assert.equal(new Set([a.sessionId,b.sessionId,overWire.value.sessionId]).size,3);
  cases['workspace-ref']={provenance:{kind:'captured-function',source:'WorkspaceService.createSession'},origin:'gxde-extension',input:first.ref,value:a};
  const local=shared['workspace-ref']; assert.deepEqual(Object.keys(a).sort(),Object.keys(local.value).sort());
  assert.deepEqual({hostId:a.hostId,workspaceId:a.workspaceId},first.ref); assert.notEqual(a.sessionId,first.ref.workspaceId);
  assert.throws(()=>service.followSession({...a,workspaceId:second.ref.workspaceId},stop.signal),/not in this workspace/);
  const feeds=[a,b].map(ref=>service.followSession(ref,stop.signal)[Symbol.asyncIterator]());
  try {
    const [x,y]=await Promise.all(feeds.map(f=>f.next().then(r=>r.value)));
    assert.deepEqual([x.type,x.header.id,y.type,y.header.id],['snapshot',a.sessionId,'snapshot',b.sessionId]);
    const distinct=['first session','second session'];
    const receipts=await Promise.all([a,b].map((r,i)=>ctx.get('sessionController').rename({sessionId:r.sessionId,title:distinct[i]})));
    for (let i=0;i<feeds.length;i++) {
      // The opening snapshot may precede other native session setup records.
      let matched=false;
      for await (const frame of feeds[i]) if (frame.type==='event' && frame.event.seq===receipts[i].seq) {
        assert.equal(frame.event.type,'session/title'); assert.equal(frame.event.data.title,distinct[i]); matched=true; break;
      }
      assert.ok(matched,'subscription ended before its own title receipt');
    }
    const reconnect=service.followSession(a,stop.signal)[Symbol.asyncIterator]();
    try { const snap=(await reconnect.next()).value; assert.equal(snap.header.id,a.sessionId); assert.ok(snap.cursor>x.cursor);
      assert.equal(snap.records.findLast(r=>r.event.type==='session/title')?.event.data.title,distinct[0]); }
    finally { await reconnect.return(); }
    const groups=service.followWorkspaces(stop.signal)[Symbol.asyncIterator]();
    try { const base=(await groups.next()).value; assert.equal(base.type,'baseline'); assert.deepEqual(new Set(base.value.items.find(w=>w.workspaceId===first.ref.workspaceId).sessionIds),new Set([a.sessionId,b.sessionId,overWire.value.sessionId])); }
    finally { await groups.return(); }
    await captureUi(origin,cookie,a.sessionId);
    await captureMux(origin,cookie,shared,a.sessionId,first.ref.workspaceId,distinct[0],cases);
    const stopRequest=sample('session-cancel').request; stopRequest.payload.args.request.sessionId=a.sessionId;
    const cancel=await rpc(stopRequest,'session-cancel'); assert.equal(cancel.ok,shared['session-cancel'].response.result.ok);
    await writeCapture('protocol.json',{version:1,cases:normalizeCases(cases)});
  } finally { stop.abort(); await Promise.all(feeds.map(f=>f.return())); }
  console.log('GXDE_WORKSPACE_VERIFIED');
} finally { await shutdown.shutdown(0); }
