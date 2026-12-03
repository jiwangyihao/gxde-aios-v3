import { expect, test } from 'bun:test';
import { mkdtemp, readlink, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

for(const mode of ['normal','cancel'] as const){
  test.skipIf(process.platform!=='linux')('F109: real local spawn '+mode+' releases its private file and permits the next delegation',async()=>{
    const home=await mkdtemp(join(tmpdir(),'gxde-f109-'));
    const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url));
    const script=fileURLToPath(new URL('./local-child-cancel-host.mjs',import.meta.url));
    const evidence=process.env.GXDE_F109_EVIDENCE_DIR;
    try{
      const c=Bun.spawn(['/usr/bin/unshare','--user','--map-root-user','--net','--pid','--fork','--kill-child=KILL','--mount-proc','--','/bin/sh','-ec',
        '/usr/bin/ip link set lo up; /usr/bin/dbus-daemon --session --fork --nopidfile --address="$DBUS_SESSION_BUS_ADDRESS"; exec "$@"',
        'gxde-f109',node,script,mode],{cwd:home,stdin:'ignore',stdout:'pipe',stderr:'pipe',timeout:22000,killSignal:'SIGKILL',env:{
          PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
          XDG_STATE_HOME:join(home,'state'),DBUS_SESSION_BUS_ADDRESS:'unix:abstract=gxde-f109-private',DBUS_SYSTEM_BUS_ADDRESS:'unix:abstract=gxde-f109-no-system',
          CI:'true',OTEL_SDK_DISABLED:'true',DSH_TELEMETRY_DISABLED:'1',F109_OUTER_PID:await readlink('/proc/self/ns/pid'),F109_OUTER_NET:await readlink('/proc/self/ns/net'),
        }});
      const [exit,out,err]=await Promise.all([c.exited,new Response(c.stdout).text(),new Response(c.stderr).text()]);
      if(evidence)await writeFile(join(evidence,mode+'.exit'),exit+'\n',{mode:0o600,flag:'wx'});
      if(exit!==0)throw Error('F109 '+mode+': '+(/^F109_FAILED ([\w-]+)$/m.exec(err)?.[1]??'launcher')+'; exit '+exit);
      const lines=out.split('\n').filter(s=>s.startsWith('GXDE_F109 '));expect(lines).toHaveLength(1);
      const r=JSON.parse(lines[0]!.slice('GXDE_F109 '.length));const canceled=mode==='cancel';
      expect(r.first.childTerminal.kind).toBe(canceled?'aborted':'completed');expect(r.first.delivery.successDigestDelivered).toBe(!canceled);
      expect(r.first.resource).toEqual({fdClosed:true,agentReleased:true,disposedEvents:1,readReturned:canceled?0:1});
      expect(r.afterFollowup.firstCompletedEnds).toBe(canceled?0:1);expect(r.followup.delivery.successDigestDelivered).toBe(true);
      expect(r.duringTask).toEqual({httpRequests:0,blockedOperations:0});
      if(evidence)await writeFile(join(evidence,mode+'.json'),JSON.stringify(r,null,2)+'\n',{mode:0o600,flag:'wx'});
    }finally{await rm(home,{recursive:true,force:true});}
  },27000);
}
