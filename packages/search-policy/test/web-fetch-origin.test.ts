import {test,expect} from 'bun:test';
import {execFile} from 'node:child_process';
import {mkdir,mkdtemp,readlink,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';

// Never run on the operator's network as a fallback. Only two new HTTP listeners on private loopback.
test.skipIf(process.platform!=='linux')('F100: stock web_fetch preserves successful final origins and distinguishes empty pages, status, refusal, failed transport and cancellation',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-fetch-origins-'));
  try{
    const node=fileURLToPath(new URL('../../../node_modules/node/bin/node',import.meta.url));
    const script=fileURLToPath(new URL('./web-fetch-origin-host.mjs',import.meta.url));
    const env={PATH:dirname(node)+':/usr/bin:/bin',HOME:home,USERPROFILE:home,DSH_HOME:join(home,'dsh'),DSH_AGENTS_HOME:join(home,'agents'),
      CI:'true',DSH_TELEMETRY_DISABLED:'1',OTEL_SDK_DISABLED:'true',GXDE_FETCH_OUTER_NET:await readlink('/proc/self/ns/net')};
    let stdout:string;
    try{({stdout}=await promisify(execFile)('unshare',['--user','--map-root-user','--net','--','/bin/sh','-ec','ip link set lo up; exec "$@"','private-fetch',node,script],
      {env,cwd:home,timeout:24000,maxBuffer:1024*1024}));}catch(e){const marker=/^GXDE_FETCH_FAILED ([\w-]+)$/m.exec((e as {stderr?:string}).stderr??'');
      throw Error('Isolated F100 Host failed: '+(marker?.[1]??'launcher')+'; no external-network fallback');}
    const prefix='GXDE_FETCH_ORIGINS ',lines=stdout.split('\n').filter(x=>x.startsWith(prefix));expect(lines).toHaveLength(1);
    const observation=JSON.parse(lines[0]!.slice(prefix.length)),c=observation.cases;
    expect(observation.interfaces).toEqual(['lo']);expect(observation.provider).toBe('http');
    expect(c.redirect.requestedUrl).not.toBe(c.redirect.result.data.meta.url);expect(c.redirect.hops.map((h:{status:number})=>h.status)).toEqual([302,307,200]);
    expect(c.empty.canonical.value).toMatchObject({statusCode:200,body:{content:''}});expect(c.httpStatus.canonical).toMatchObject({isError:false,value:{statusCode:503}});
    expect(c.undecodable.result.data.error.code).toBe('WEB_UNSUPPORTED_CONTENT_TYPE');expect(c.crossOrigin.result.data.error.code).toBe('WEB_REDIRECT_BLOCKED');
    expect(observation.secondOriginRequests).toBe(0);expect(c.transport.result.data.error.code).toBe('WEB_PROVIDER_ERROR');
    expect(c.cancelled.terminal).toBe('aborted');expect(c.afterCancel.canonical.value.statusCode).toBe(200);
    if(process.env.GXDE_WEB_FETCH_EVIDENCE_DIR){const out=resolve(process.env.GXDE_WEB_FETCH_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'fetch.json'),JSON.stringify(observation,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
