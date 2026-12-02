// Measurement around real local Portal actions. No production request handler is replaced.
import assert from 'node:assert/strict';
import { networkInterfaces } from 'node:os';
import { readFile,readdir,readlink } from 'node:fs/promises';
import { join,resolve } from 'node:path';
import { startPortalHost } from './portal-host.mjs';

async function traffic(root,ctx,sessionId){
  const net=(await readFile('/proc/net/dev','utf8')).split('\n').find(l=>/^\s*lo:/.test(l));assert.ok(net);
  const c=net.split(':')[1].trim().split(/\s+/).map(Number);
  const rows=async n=>(await readFile(join(root,n),'utf8')).split('\n').filter(Boolean).map(l=>JSON.parse(l));
  const [wire,events,models,files,state]=await Promise.all([rows('wire.jsonl'),rows('native-events.jsonl'),rows('receive.jsonl'),
    readdir(join(root,'received')),ctx.sessionController.state({sessionId},AbortSignal.timeout(2500))]);
  return {loopback:{rxBytes:c[0],rxPackets:c[1],txBytes:c[8],txPackets:c[9]},wireRequests:wire.filter(e=>e.phase==='request').map(e=>e.path),
    modelPreparations:events.filter(e=>e.kind==='model-prepared').length,modelReceipts:models.length,receivedFiles:files,sessionCursor:state.cursor};
}
export async function observePortal(action){
  const namespaces={outer:process.env.GXDE_PORTAL_OUTER_NET,inner:await readlink('/proc/self/ns/net')};assert.ok(namespaces.outer && namespaces.inner!==namespaces.outer);
  const interfaces=Object.keys(networkInterfaces());assert.deepEqual(interfaces,['lo']);
  const root=resolve('local-host'),host=await startPortalHost(root);
  try{
    const {ctx,ready}=host,scope={hostId:ready.hostId,workspaceId:ready.workspaceId,sessionId:ready.targetSessionId};
    const before=await traffic(root,ctx,scope.sessionId);assert.deepEqual(before.wireRequests,[]);assert.equal(before.modelReceipts,0);
    const observation=await action({ctx,scope,root,portal:ctx.gxdePortal});
    const after=await traffic(root,ctx,scope.sessionId);assert.deepEqual(after,before,'Local action changed loopback traffic, request logs or the session');
    return {dsh:'0.2.2-rc.1',node:process.version,scope,namespaces,interfaces,observation,before,after};
  }finally{await host.close();}
}
