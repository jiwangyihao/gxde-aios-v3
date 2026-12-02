import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {testNode} from '../../../test/isolated-node.js';
for (const mode of ['cordis','http','provider-error']) test('persistent Portal original and text reach only the selected real model: '+mode,async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-portal-phase2-'));
  try {
    const stdout=await testNode(new URL('./phase2-host.mjs',import.meta.url),root,[mode]);
    const report=JSON.parse(stdout.trim().split('\n').at(-1)!);
    expect(report).toMatchObject({mode,admission:'accepted',modelRequests:1,otherSessionRequests:0,uploads:0,missingOriginal:'retained'});
    if(process.env.GXDE_PORTAL_EVIDENCE_DIR){
      const dir=process.env.GXDE_PORTAL_EVIDENCE_DIR;await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,mode+'.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});
    }
  } finally {await rm(root,{recursive:true,force:true});}
},25000);
