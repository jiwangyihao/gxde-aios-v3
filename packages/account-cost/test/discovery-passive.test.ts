import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F077: listing models for saved accounts does not adopt candidates or change either session selection or the next-session default',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-passive-discovery-'));
  try{
    const prefix='GXDE_PASSIVE_DISCOVERY ',line=await contextProofOutput(new URL('./discovery-passive-host.mjs',import.meta.url),home,prefix);
    const report=JSON.parse(line.slice(prefix.length)),c=report.cases;
    expect(c['a-updated'].result).toEqual([{id:'new-a-next'}]);expect(c.empty.result).toEqual([]);expect(c['b-refused'].result).toBeNull();
    expect(c['account-not-saved'].received).toEqual([]);expect(c['anthropic-refused'].received.map((r:{status:number})=>r.status)).toEqual([401,403]);
    expect(c['native-refused'].frame.code).toBe('llm/model-discovery-rejected');
    for(const v of Object.values(c) as {before:unknown;after:unknown}[]){expect(v.before).toEqual(report.baseline);expect(v.after).toEqual(v.before);}
    expect(report.afterNewSession.selection).toEqual(report.baseline.active);
    if(process.env.GXDE_DISCOVERY_EVIDENCE_DIR){const out=resolve(process.env.GXDE_DISCOVERY_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'discovery.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
