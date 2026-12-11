import {test, expect} from 'bun:test';
import {execFile} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdir,mkdtemp,readFile,rm,stat,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {delimiter,dirname,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';
const exec=promisify(execFile);

test.skipIf(process.platform!=='linux')('F096: reads and listings honor the session workspace and Linux file permissions',async()=>{
  const scratch=await mkdtemp(join(tmpdir(),'gxde-read-scope-'));
  try{
    const queued=process.env.GXDE_FILE_QUEUE_HOME!==undefined,home=queued?resolve(process.env.GXDE_FILE_QUEUE_HOME!):join(scratch,'home');
    let prior,receiptSha256:string|undefined;
    if(queued){
      if(!process.env.GXDE_F098_RECEIPT) throw Error('Queue verification requires the F098 host receipt for this workspace');
      const bytes=await readFile(process.env.GXDE_F098_RECEIPT);receiptSha256=createHash('sha256').update(bytes).digest('hex');prior=JSON.parse(bytes.toString('utf8'));
      expect(prior.workspace).toBe(join(home,'workspace'));const s=await stat(prior.workspace,{bigint:true});
      expect(prior.workspaceIdentity).toEqual({dev:String(s.dev),ino:String(s.ino)});
    }else await mkdir(home,{mode:0o700});
    const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url));
    const script=fileURLToPath(new URL('./file-read-scope-host.mjs',import.meta.url));
    const args=['--no-new-privs',...(process.getuid?.()===0?['--bounding-set=-all','--inh-caps=-all','--ambient-caps=-all']:[]),node,script,queued?'reopen':'new'];
    let stdout:string;
    try{({stdout}=await exec('/usr/bin/setpriv',args,{cwd:home,timeout:20000,env:{PATH:dirname(node)+delimiter+'/usr/bin:/bin',
      HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),CI:'true',OTEL_SDK_DISABLED:'true'}}));}
    catch(e){const msg=(e as {stderr?:string}).stderr??'';const marker=/^GXDE_FILE_READ_FAILED ([A-Za-z0-9_-]+)$/m.exec(msg);
      throw Error('F096 restricted Host failed: '+(marker?.[1]??'launcher')+'; no privileged fallback');}
    const lines=stdout.split('\n').filter(s=>s.startsWith('GXDE_FILE_READ_SCOPE '));expect(lines).toHaveLength(1);
    const report=JSON.parse(lines[0]!.slice('GXDE_FILE_READ_SCOPE '.length));
    if(queued){expect(report.scope.hostId).toBe(prior.hostId);expect(report.scope.workspaceId).toBe(prior.workspaceId);
      expect(report.scope.workspaceIdentity).toEqual(prior.workspaceIdentity);report.f098ReceiptSha256=receiptSha256;}
    const c=report.cases;expect(c.panelRead.frame.result.value).toMatchObject({offset:2,lines:2,eof:false});
    expect(c.panelList.frame.result.value.entries).toHaveLength(4);expect(c.panelNestedList.frame.result.value.entries[0].name).toBe('cover.txt');
    expect(c.agentRead.execution.value.lines).toEqual([{number:2,text:'Second line: 青色。'},{number:3,text:'Third line: crème.'}]);
    expect(report.kernel).toEqual({file:'EACCES',directory:'EACCES'});expect(report.caps.noNewPrivs).toBe('1');
    for (const key of ['panelOutsideFile', 'panelOutsideBytes', 'panelOutsideStat', 'panelOutsideDirectory']) {
      expect(c[key].frame.result.error.code).toBe('workspace-file/outside-workspace');
    }
    expect(c.agentClosedFile.modelMessage.isError).toBe(true);
    expect(c.agentOutsideFile.modelMessage.isError).toBe(true);
    expect(c.agentOutsideFile.observations).toEqual([]);
    expect(c.secondWorkspaceRead.frame.result.value.text).toMatch(/^F096_OUTSIDE_/);
    expect(c.secondWorkspaceList.frame.result.value.entries).toHaveLength(1);
    expect(report.unapprovedBytesReturned).toBe(false);expect(report.permissions).toEqual({before:'workspace-write',after:'workspace-write'});
    if(process.env.GXDE_FILE_READ_EVIDENCE_DIR){const out=resolve(process.env.GXDE_FILE_READ_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'reads.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
  }finally{await rm(scratch,{recursive:true,force:true});}
},25000);
