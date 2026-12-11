import { expect, test } from 'bun:test';
import { mkdtemp, readlink, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

// Each branch has its own Host, profile, user/net/PID namespaces and session bus. No system bus or display.
for (const mode of ['resolve','reject'] as const) {
  test.skipIf(process.platform!=='linux')('F108: native turn/end observer '+mode+' does not veto committed turns and can be removed',async()=>{
    const home=await mkdtemp(join(tmpdir(),'gxde-f108-end-'));
    const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url));
    const script=fileURLToPath(new URL('./lifecycle-turn-end-host.mjs',import.meta.url));
    const output=process.env.GXDE_F108_TURN_END_DIR;
    try {
      const child=Bun.spawn(['/usr/bin/unshare','--user','--map-root-user','--net','--pid','--fork','--kill-child=KILL','--mount-proc','--',
        '/bin/sh','-ec','/usr/bin/ip link set lo up; /usr/bin/dbus-daemon --session --fork --nopidfile --address="$DBUS_SESSION_BUS_ADDRESS"; exec "$@"',
        'gxde-f108-end',node,script,mode],{cwd:home,timeout:18000,killSignal:'SIGKILL',stdin:'ignore',stdout:'pipe',stderr:'pipe',env:{
          PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
          XDG_STATE_HOME:join(home,'state'),CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',
          DBUS_SESSION_BUS_ADDRESS:'unix:abstract=gxde-f108-private',DBUS_SYSTEM_BUS_ADDRESS:'unix:abstract=gxde-f108-no-system',
          GXDE_OUTER_PID:await readlink('/proc/self/ns/pid'),GXDE_OUTER_NET:await readlink('/proc/self/ns/net'),
        }});
      const [exit,stdout,stderr]=await Promise.all([child.exited,new Response(child.stdout).text(),new Response(child.stderr).text()]);
      if(output) await Promise.all(Object.entries({exit:String(exit)+'\n',stdout,stderr}).map(([ext,raw])=>
        writeFile(join(output,mode+'.'+ext),raw,{flag:'wx',mode:0o600})));
      if(exit!==0) throw Error('Private F108 '+mode+' host: '+(/^F108_FAILED ([\w-]+)$/m.exec(stderr)?.[1]??'launcher')+'; exit '+exit);
      const prefix='GXDE_F108_END ',lines=stdout.split('\n').filter(s=>s.startsWith(prefix));expect(lines).toHaveLength(1);
      const report=JSON.parse(lines[0]!.slice(prefix.length));
      expect(report.mode).toBe(mode); expect(report.observedBeforeSettlement).toBe(true);
      expect(report.firstOutcome).toBe(mode==='reject'?'rejected':'fulfilled');expect(report.warnings).toBe(mode==='reject'?1:0);
      expect(report.turns.map((t:{endReason:{kind:string};httpReceipts:number})=>[t.endReason.kind,t.httpReceipts])).toEqual([['completed',1],['completed',1],['completed',1]]);
      expect(report.callbacks.map((c:{subscriber:string})=>c.subscriber)).toEqual(['probe','later-subscriber','probe','later-subscriber','later-subscriber']);
      if(output) await writeFile(join(output,mode+'.json'),JSON.stringify(report,null,2)+'\n',{flag:'wx',mode:0o600});
    } finally { await rm(home,{recursive:true,force:true}); }
  },25000);
}
