import { expect, test } from 'bun:test';
import { execFile } from 'node:child_process';
import { mkdtemp, readlink, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

// This negative test must never contact a developer's real local classifier or use an existing DSH profile.
test.skipIf(process.platform !== 'linux')('F112: a refused Gemma request delivers the original prompt to the configured native fallback', async () => {
  const node = fileURLToPath(new URL('../../../node_modules/node/bin/node', import.meta.url));
  const script = fileURLToPath(new URL('./gemma-fallback-host.mjs', import.meta.url));
  const run = async (mode: 'unconfigured' | 'refused') => {
    const home = await mkdtemp(join(tmpdir(),'gxde-f112-'));
    try {
      let stdout: string;
      try { ({stdout} = await promisify(execFile)('/usr/bin/unshare', ['--user','--map-root-user','--net','--',
        '/bin/sh','-ec','/usr/bin/ip link set lo up; exec "$@"','f112',node,script,mode], {cwd:home,timeout:18000,killSignal:'SIGKILL',env:{
        PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
        XDG_STATE_HOME:join(home,'state'),CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true', GXDE_F112_OUTER_NET:await readlink('/proc/self/ns/net'),
      }})); } catch (err) {
        const e = err as {code?:string|number;stderr?:string;signal?:string};
        const tag = /^F112_FAILED ([\w-]+)$/m.exec(e.stderr??'')?.[1]??'launcher';
        throw Error('F112 '+mode+' '+tag+' exit='+String(e.code??e.signal));
      }
      const lines = stdout.split('\n').filter(s=>s.startsWith('GXDE_F112 '));expect(lines).toHaveLength(1);
      return JSON.parse(lines[0]!.slice('GXDE_F112 '.length));
    } finally { await rm(home,{recursive:true,force:true}); }
  };
  const control=await run('unconfigured'), refused=await run('refused');
  expect(refused.inputSha256).toBe(control.inputSha256);
  expect(control.trace).toEqual(['downstream:receipt-only']);
  expect(refused.trace).toEqual(['classifier:POST','classifier-error:ECONNREFUSED','downstream:receipt-only']);
  expect(refused.wire).toEqual(control.wire);
  const dir=process.env.GXDE_F112_EVIDENCE_DIR;
  if(dir) await writeFile(join(dir,'F112.json'),JSON.stringify({control,refused},null,2)+'\n',{flag:'wx',mode:0o600});
},40000);
