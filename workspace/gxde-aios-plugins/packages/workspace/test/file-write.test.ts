import { expect, test } from 'bun:test';
import { execFile } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rm, stat, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { contextProofOutput } from '../../../test/context-proof.js';

// A caller-supplied, initially empty queue home is attested by contextHome('restartable'). It is never deleted here.
// The live F098→F096 handoff reuses that home, not two directories with equal fixture text.
test('F098: native concurrent edits and read-only failure agree with the bytes, model receipt and visible Qt tool cards',async()=>{
  const scratch=await mkdtemp(join(tmpdir(),'gxde-write-proof-'));
  try{
    const home=process.env.GXDE_FILE_QUEUE_HOME ? resolve(process.env.GXDE_FILE_QUEUE_HOME) : join(scratch,'home');
    if(!process.env.GXDE_FILE_QUEUE_HOME)await mkdir(home,{mode:0o700});
    const out=resolve(process.env.GXDE_FILE_WRITE_EVIDENCE_DIR??join(scratch,'receipts'));
    await mkdir(out,{recursive:true,mode:0o700});
    const before=await stat(home,{bigint:true});
    expect(before.isDirectory() && (before.mode&0o077n)===0n).toBe(true);
    const prefix='GXDE_FILE_WRITES ';
    const raw=await contextProofOutput(new URL('./file-write-host.mjs',import.meta.url),home,prefix);
    const report=JSON.parse(raw.slice(prefix.length));
    expect(report.dsh).toBe('0.2.2-rc.1');expect(report.workspace).toBe(join(home,'workspace'));
    const dir=await stat(report.workspace,{bigint:true});
    report.workspaceIdentity={dev:String(dir.dev),ino:String(dir.ino)};
    const cases=report.uiCases as {kind:string;sessionId:string;status:string;tool:string;callId:string;text:string}[];
    expect(cases).toHaveLength(3);expect(new Set(cases.map(row=>row.sessionId)).size).toBe(3);
    for(const [kind,status,tool] of [['winner','complete','edit'],['conflict','error','edit'],['denied','error','write']]){
      expect(cases.find(row=>row.kind===kind)).toMatchObject({kind,status,tool});
    }
    const receipt=join(out,'writes.json');await writeFile(receipt,JSON.stringify(report,null,2)+'\n',{mode:0o600});
    const desktopDir=join(out,'qt');await mkdir(desktopDir,{recursive:true,mode:0o700});
    const driver=fileURLToPath(new URL('./file-write-desktop.py',import.meta.url));
    const run=promisify(execFile);
    try{await run('/usr/bin/python3',['-B',driver,'--home',home,'--receipt',receipt,'--artifacts',desktopDir],
      {env:{PATH:'/usr/bin:/bin',LANG:'C.UTF-8',PYTHONDONTWRITEBYTECODE:'1'},timeout:90000});}
    catch(error){const marker=/^(?:GXDE_[A-Z_]*FAILED|F098_FAILED) ([\w.-]{1,96})$/m.exec((error as {stderr?:string}).stderr??'');
      throw Error('Private Qt verification failed'+(marker?': '+marker[1]:'')+'; see '+desktopDir+'; no fallback to a personal desktop');}
    const desktop=JSON.parse(await readFile(join(desktopDir,'desktop.json'),'utf8'));
    expect(desktop.status).toBe('passed');
  }finally{await rm(scratch,{recursive:true,force:true});}
},115_000);
