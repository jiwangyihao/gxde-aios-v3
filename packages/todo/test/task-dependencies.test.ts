import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F103: official task readbacks and claims follow the prerequisite, not plan mode', async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-dependency-'));
  try {
    const prefix='GXDE_DEPENDENCIES ';
    const line=await contextProofOutput(new URL('./task-dependencies.mjs',import.meta.url),home,prefix);
    const report=JSON.parse(line.slice(prefix.length));
    expect(report.before.b).toMatchObject({id:'B',status:'pending',blockedBy:['A'],ready:false});
    expect(report.working.ready).toEqual([]); expect(report.blockedClaim).toBe('TEAM_TASK_BLOCKED');
    expect(report.unlocked.b).toMatchObject({id:'B',status:'pending',blockedBy:['A'],ready:true});
    expect(report.unlocked.ready).toEqual(['B']); expect(report.after.b).toMatchObject({owner:'lead',status:'in_progress'});
    expect(report.plan).toMatchObject({observedActive:[true,false],changedTaskBoard:false});
    expect(report).toMatchObject({journalWrites:5,coldReadMatches:true,modelRequests:0,blockedNetworkOperations:0});
    if(process.env.GXDE_TASK_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_TASK_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'dependencies.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
  }finally {await rm(home,{recursive:true,force:true});}
},30000);
