import { test,expect } from 'bun:test';
import { execFile } from 'node:child_process';
import { mkdir,mkdtemp,readlink,rm,writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname,join,resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

test.skipIf(process.platform!=='linux')('F099: stopping an owned running bash job releases its worker lock without rolling back its durable marker',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-owned-job-'));
  try{const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url)),script=fileURLToPath(new URL('./job-lifecycle-host.mjs',import.meta.url));
    const env={PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
      CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',GXDE_OUTER_PID:await readlink('/proc/self/ns/pid'),GXDE_OUTER_NET:await readlink('/proc/self/ns/net')};
    let stdout:string;try{({stdout}=await promisify(execFile)('/usr/bin/unshare',['--user','--map-root-user','--net','--pid','--fork','--kill-child','--mount-proc','--',
      '/bin/sh','-ec','/usr/bin/ip link set lo up; exec "$@"','private-job',node,script],{cwd:home,env,timeout:28000,maxBuffer:1024*1024}));}
    catch(e){const reason=/^GXDE_JOB_FAILED ([\w-]+)$/m.exec((e as {stderr?:string}).stderr??'');throw Error('Private F099 Host failed: '+(reason?.[1]??'launcher')+'; no unconfined fallback');}
    const prefix='GXDE_JOB_LIFECYCLE ',lines=stdout.split('\n').filter(l=>l.startsWith(prefix));expect(lines).toHaveLength(1);
    const report=JSON.parse(lines[0]!.slice(prefix.length)),{marker}=report;
    expect(report.foreground.canonical.value).toMatchObject({kind:'foreground',exitCode:0});expect(report.launch.canonical.value.jobId).toBe(report.jobId);
    expect(report.output.canonical.value.job.status).toBe('running');expect(report.kill.result.value.outcome).toBe('requested');
    expect(report.frames.at(-1).job).toMatchObject({id:report.jobId,owner:report.sessionId,status:'killed'});expect(report.repeat.result.value.outcome).toBe('already-finished');
    expect(marker.before.lock).toBe('held');expect(marker.after).toEqual({...marker.before,lock:'released'});
    if(process.env.GXDE_JOB_EVIDENCE_DIR){const out=resolve(process.env.GXDE_JOB_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'jobs.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},33000);
