import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F076: account-bound reasoning levels reach the wire; rejected choices neither change state nor dispatch',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-effort-'));
  try{const prefix='GXDE_REASONING_EFFORT ',line=await contextProofOutput(new URL('./reasoning-effort-host.mjs',import.meta.url),home,prefix);
    const r=JSON.parse(line.slice(prefix.length)),yes=r.positive;
    expect(yes['a-high'].receiver.received).toEqual({reasoning_effort:'high'});expect(yes['b-high-maps-medium'].receiver.received).toEqual({reasoning_effort:'medium'});
    expect(yes['a-default-low'].header.adapterDefaults.reasoningEffort).toBe(true);expect(yes['a-explicit-off'].receiver.received).toEqual({});expect(yes['b-nonreasoning-default'].receiver.received).toEqual({});
    for(const row of Object.values(r.refusals) as {before:unknown;after:unknown;error:{code:string}}[]){expect(row.error.code).toBe('session/model-unavailable');expect(row.before).toEqual(row.after);}
    expect(r.newSessionDefault.reasoningEffort).toBe('xhigh');expect(r.blockedOperations).toBe(0);
    if(process.env.GXDE_REASONING_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_REASONING_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'efforts.json'),JSON.stringify(r,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
