import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

// The worker asserts each native action and correlates its IDs before publishing any evidence.
test('F108: one private Host, real session / model / readonly tool / compaction actions with switchable and failing handlers',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-lifecycle-'));
  try{
    const prefix='GXDE_LIFECYCLE ',line=await contextProofOutput(new URL('./lifecycle-host.mjs',import.meta.url),home,prefix);
    const report=JSON.parse(line.slice(prefix.length));
    expect(report.session.normal.agentSource).toBe('startup');expect(report.session.veto.rolledBack).toBe(true);
    expect(report.session.async.createdBeforeRejection).toBe(true);expect(report.session.dispose.released).toBe(true);
    expect(report.model.cases.before).toMatchObject({http:0,end:'error',settlement:null});
    expect(report.model.cases.chunk).toMatchObject({http:1,end:'error',settlement:'assistant/attempt'});
    expect(report.model.cases.frame).toMatchObject({http:1,end:'completed',settlement:'assistant/message',warnings:1});
    expect(report.model.cases.afterDisable).toMatchObject({http:1,end:'completed',hooks:[]});
    expect(report.approval.fault).toMatchObject({hook:1,outcome:'unavailable'});
    const tool=(phase:string)=>report.tools.cases.find((c:{phase:string})=>c.phase===phase);
    expect(tool('pre-failure')).toMatchObject({bodyReads:0,outcome:'pre-handler-error'});
    expect(tool('post-failure')).toMatchObject({bodyReads:1,outcome:'post-handler-error'});
    expect(tool('final-observer-failure')).toMatchObject({bodyReads:1,outcome:'success',warnings:1});
    expect(tool('cooperative-cancellation')).toMatchObject({bodyReads:0,outcome:'ABORTED_BEFORE_DISPATCH'});
    expect(report.compaction.empty).toMatchObject({journal:[],summaryHTTP:0});
    expect(report.compaction.start).toMatchObject({terminal:'success',warnings:['observer']});
    expect(report.compaction.recoveryFailure).toMatchObject({terminal:'error',recoveryCalls:1});
    expect(report.compaction.autoFailure).toMatchObject({terminal:'completed',recoveryCalls:1});
    expect(report.compaction.afterDisable).toMatchObject({terminal:'success',observed:[],summaryHTTP:1});
    expect(report.permissions).toEqual({before:'workspace-write',after:'workspace-write'});
    expect(report.transport.blockedOperations).toBe(0);
    if(process.env.GXDE_HOOK_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_HOOK_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'lifecycle.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
