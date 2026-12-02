import { execFile } from 'node:child_process';
import { mkdir,mkdtemp,readlink,rm,writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname,join,resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

/** Never fall back to the operator's network, HOME, model or session. */
export async function localPortalReport(script:URL) {
  const home=await mkdtemp(join(tmpdir(),'gxde-local-factory-'));
  try{
    const node=fileURLToPath(new URL('../node_modules/node/bin/node',import.meta.url));
    const env={PATH:dirname(node)+':/usr/bin:/bin',LANG:'C.UTF-8',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
      CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',GXDE_PORTAL_OUTER_NET:await readlink('/proc/self/ns/net')};
    let stdout:string;try{({stdout}=await promisify(execFile)('/usr/bin/unshare',['--user','--map-root-user','--net','--','/bin/sh','-ec','/usr/bin/ip link set lo up; exec "$@"',
      'private-portal',node,fileURLToPath(script)],{cwd:home,env,timeout:24000,maxBuffer:1024*1024}));}
    catch(e){const match=/^GXDE_FACTORY_FAILED ([\w-]+)$/m.exec((e as {stderr?:string}).stderr??'');throw Error('Private Portal action failed: '+(match?.[1]??'launcher')+'; no network fallback');}
    const prefix='GXDE_FACTORY_OBSERVED ',rows=stdout.split('\n').filter(l=>l.startsWith(prefix));if(rows.length!==1)throw Error('Missing unique local action report');
    return JSON.parse(rows[0]!.slice(prefix.length));
  }finally{await rm(home,{recursive:true,force:true});}
}
export async function saveLocalReport(dir:string|undefined,name:string,report:unknown){if(!dir)return;
  const out=resolve(dir);await mkdir(out,{recursive:true,mode:0o700});await writeFile(join(out,name),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
