import { expect, test } from 'bun:test';
import { execFile } from 'node:child_process';
import { mkdir, mkdtemp, readlink, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const node = fileURLToPath(new URL('../../../node_modules/node/bin/node', import.meta.url));
const client = fileURLToPath(new URL('./turn-reason-client.mjs', import.meta.url));
type EndReason = {kind:'completed'} | {kind:'aborted'; reason:{kind:'user'}};
interface Turn {
  sessionId:string; turn:number; end:{seq:number; data:{turn:number;reason:EndReason}};
  interrupted:boolean; modelRequests:number;
}
interface Report {
  mode:string; hostPid:number; clientPid:number; turns:Turn[];
  callbackEnds:{sessionId:string; event:{seq:number; data:{turn:number;reason:EndReason}}}[];
  turnStopping:{sessionId:string; turn:number}[]; warnings:string[]; rejected:number[];
  networkRefusals:number; reconnectedBaselines:{sessionId:string; ends:number[]}[];
}

for (const mode of ['control','reject'] as const) {
  test.skipIf(process.platform !== 'linux')('F108: a user-cancelled partial turn stays distinct from its live peer (' + mode + ')', async () => {
    const home=await mkdtemp(join(tmpdir(),'gxde-turn-reasons-'));
    const rawDir=process.env.GXDE_F108_REASON_DIR;
    const evidence=rawDir ? resolve(rawDir) : undefined;
    try {
      if(evidence) await mkdir(evidence,{recursive:true,mode:0o700});
      let stdout:string;
      try {
        ({stdout}=await exec('/usr/bin/unshare',['--user','--map-root-user','--net','--pid','--fork','--kill-child=KILL','--mount-proc','--',
          '/bin/sh','-ec','/usr/bin/ip link set lo up; /usr/bin/dbus-daemon --session --fork --nopidfile --address="$DBUS_SESSION_BUS_ADDRESS"; exec "$@"',
          'gxde-turn-reasons',node,client,mode],{cwd:home,timeout:30_000,killSignal:'SIGKILL',maxBuffer:512*1024,env:{
            PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
            XDG_STATE_HOME:join(home,'state'),CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',
            DBUS_SESSION_BUS_ADDRESS:'unix:abstract=gxde-turn-reasons-test',DBUS_SYSTEM_BUS_ADDRESS:'unix:abstract=gxde-turn-reasons-no-system',
            GXDE_OUTER_PID:await readlink('/proc/self/ns/pid'),GXDE_OUTER_NET:await readlink('/proc/self/ns/net'),
          }}));
      } catch(err) {
        const e=err as {stderr?:string;code?:number|string;signal?:string};
        const label=/^F108_CONTRAST_FAILED ([\w-]+)$/m.exec(e.stderr??'')?.[1]??'private-launcher';
        throw Error('F108 '+mode+': '+label+'; exit '+String(e.code??e.signal??'unknown'));
      }
      const prefix='GXDE_F108_CONTRAST ',lines=stdout.split('\n').filter(l=>l.startsWith(prefix));
      expect(lines).toHaveLength(1);
      const original=lines[0]!.slice(prefix.length), r=JSON.parse(original) as Report;
      expect(r.mode).toBe(mode); expect(r.hostPid).not.toBe(r.clientPid);
      expect(r.turns.map(t=>t.end.data.reason)).toEqual([{kind:'aborted',reason:{kind:'user'}},{kind:'completed'},{kind:'completed'}]);
      expect(r.turns.map(t=>[t.interrupted,t.modelRequests])).toEqual([[true,1],[false,1],[false,1]]);
      const [cancel,peer,next]=r.turns as [Turn,Turn,Turn];
      expect(peer.sessionId).not.toBe(cancel.sessionId); expect(next.sessionId).toBe(cancel.sessionId); expect(next.turn).toBe(cancel.turn+1);
      expect(r.callbackEnds.map(e=>[e.sessionId,e.event.seq,e.event.data])).toEqual(r.turns.map(t=>[t.sessionId,t.end.seq,t.end.data]));
      expect(r.turnStopping.map(t=>[t.sessionId,t.turn])).toEqual([[peer.sessionId,peer.turn],[next.sessionId,next.turn]]);
      expect(r.reconnectedBaselines.map(s=>[s.sessionId,s.ends])).toEqual([[cancel.sessionId,[cancel.end.seq,next.end.seq]],[peer.sessionId,[peer.end.seq]]]);
      expect(r.rejected).toEqual(mode==='reject'?[cancel.end.seq]:[]); expect(r.warnings).toEqual(mode==='reject'?['cancelled-notice']:[]);
      expect(r.networkRefusals).toBe(0);
      if(evidence) await writeFile(join(evidence,mode+'.json'),original+'\n',{flag:'wx',mode:0o600});
    } finally { await rm(home,{recursive:true,force:true}); }
  },40_000);
}
