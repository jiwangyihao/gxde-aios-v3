import { test,expect } from 'bun:test';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir,mkdtemp,open,readFile,readlink,rm,writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join,resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

test.skipIf(process.platform!=='linux')('F099: stopping an owned running bash job releases its worker lock without rolling back its durable marker',async()=>{
  const dir=await mkdtemp(join(tmpdir(),'gxde-owned-job-'));
  try{
    const source = fileURLToPath(new URL('../../../',import.meta.url));
    const runtime = resolve(process.env.GXDE_JOB_HOST ?? source);
    const testDir = 'packages/workspace/test';
    const home = '/mnt/run/home';
    await mkdir(join(dir,'home'),{mode:0o700});
    await writeFile(join(dir,'passwd'),`runner:x:1000:1000::${home}:/bin/sh\n`,{mode:0o600});
    await writeFile(join(dir,'group'),'runner:x:1000:\n',{mode:0o600});
    const args=['--unshare-all','--unshare-user','--new-session','--die-with-parent','--clearenv',
      '--uid','1000','--gid','1000','--cap-drop','ALL','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin',
      '--symlink','usr/sbin','/sbin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
      '--proc','/proc','--dev','/dev','--tmpfs','/tmp','--tmpfs','/run','--dir','/etc',
      '--ro-bind-try','/etc/ld.so.cache','/etc/ld.so.cache','--ro-bind',join(dir,'passwd'),'/etc/passwd',
      '--ro-bind',join(dir,'group'),'/etc/group','--ro-bind',runtime,'/mnt/host',
      '--bind',join(dir,'home'),home,'--chdir',home,'--symlink','/mnt/host/node_modules','/mnt/plugins/node_modules'];
    for (const file of [`${testDir}/job-lifecycle-host.mjs`,`${testDir}/job-lifecycle-slot.mjs`,'test/context-host.mjs']) {
      args.push('--ro-bind',join(source,file),'/mnt/plugins/'+file);
    }
    const env={PATH:'/mnt/host/node_modules/node/bin:/usr/bin:/bin',HOME:home,USERPROFILE:home,
      DSH_HOME:home+'/dsh',DSH_AGENTS_HOME:home+'/agents',LANG:'C.UTF-8',LC_ALL:'C.UTF-8',
      CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true'};
    for(const [k,v] of Object.entries(env)) args.push('--setenv',k,v);
    for(const ns of ['pid','net','mnt']) args.push('--setenv','GXDE_OUTER_'+ns.toUpperCase(),await readlink('/proc/self/ns/'+ns));
    args.push('--','/usr/bin/setpriv','--no-new-privs','/mnt/host/node_modules/node/bin/node',`/mnt/plugins/${testDir}/job-lifecycle-host.mjs`);
    // Bun's piped stdio uses socket pairs. Give the child the same noninteractive descriptors as W9.
    const path=join(dir,'child.log'), log=await open(path,'wx',0o600);
    let code,signal;
    try {
      const child=spawn('/usr/bin/bwrap',args,{cwd:dir,env:{PATH:'/usr/bin:/bin'},stdio:['ignore',log.fd,log.fd],
        timeout:28000,killSignal:'SIGKILL'});
      [code,signal]=await once(child,'close');
      expect((await log.stat()).size).toBeLessThan(1024*1024);
    } finally { await log.close(); }
    const stdout=await readFile(path,'utf8');
    if(code!==0 || signal) throw Error('Private F099 Host failed: '+(/^GXDE_JOB_(?:REFUSED|FAILED) (.+)$/m.exec(stdout)?.[1]??signal??code)+'; no unconfined fallback');
    const prefix='GXDE_JOB_LIFECYCLE ',lines=stdout.split('\n').filter(l=>l.startsWith(prefix));expect(lines).toHaveLength(1);
    const report=JSON.parse(lines[0]!.slice(prefix.length)),{marker}=report;
    expect(report.foreground.canonical.value).toMatchObject({kind:'foreground',exitCode:0});expect(report.launch.canonical.value.jobId).toBe(report.jobId);
    expect(report.output.canonical.value.job.status).toBe('running');expect(report.kill.result.value.outcome).toBe('requested');
    expect(report.frames.at(-1).job).toMatchObject({id:report.jobId,owner:report.sessionId,status:'killed'});expect(report.repeat.result.value.outcome).toBe('already-finished');
    expect(marker.before.lock).toBe('held');expect(marker.after).toEqual({...marker.before,lock:'released'});
    if(process.env.GXDE_JOB_EVIDENCE_DIR){const out=resolve(process.env.GXDE_JOB_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'jobs.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600,flag:'wx'});}
  }finally{await rm(dir,{recursive:true,force:true});}
},33000);
