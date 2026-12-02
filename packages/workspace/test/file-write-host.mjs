// Dedicated private writer. Keep the same owned profile for passive Qt replay; the parent removes it afterwards.
import assert from 'node:assert/strict';
import { contextHome } from '../../../test/context-host.mjs';
import { openFileTurns } from '../../../test/file-tool-turns.mjs';
import { verifyWrites } from './file-write-cases.mjs';

let phase='prepare';
try{
  const root=await contextHome('restartable'),host=await openFileTurns(root);
  let report;
  try{
    const evidence=await verifyWrites({...host,mark:s=>{phase=s;}});
    await host.ctx.sessionPersistence.flush();assert.equal(host.network.blocked,0);
    report={dsh:'0.2.2-rc.1',node:process.version,preset:'standard',hostId:host.ctx.gxdeWorkspace.hostId,
      workspaceId:host.workspaceId,workspace:root.workspace,modelTransport:'local test adapter; no external inference',...evidence};
  }finally{await host.close();}
  console.log('GXDE_FILE_WRITES '+JSON.stringify(report));
}catch(error){const at=/(file-(?:write-(?:cases|host)|tool-turns))[.]mjs:(\d+):\d+/.exec(error?.stack??'');
  process.stderr.write('GXDE_CONTEXT_CHECK_FAILED '+phase+'_'+(at?.[2]??'native')+'\n');process.exitCode=1;}
