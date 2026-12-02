import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F079: account/model-scoped native overrides reach real requests, survive restart, and clear without inventing missing capacity',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-window-policy-'));
  try{const prefix='GXDE_MODEL_WINDOW ';const line=await contextProofOutput(new URL('./model-window-host.mjs',import.meta.url),home,prefix);
    const r=JSON.parse(line.slice(prefix.length));expect(r.views.baseA.catalogWindow).toBe(56000);expect(r.views.baseA.runtimeWindow).toBe(48000);
    expect(r.turns['edited-a'].contextEvent.data.contextWindow).toBe(88000);expect(r.turns['unchanged-b'].contextEvent.data.contextWindow).toBe(96000);
    expect(r.views.reopened.overrideWindow).toBe(88000);expect(r.views.afterDiscovery.catalogWindow).toBeNull();expect(r.views.cleared.runtimeWindow).toBe(48000);
    expect(r.views.clearedMoved.knownWindow).toBeNull();expect(r.views.onlyInListing.runtimeWindow).toBeNull();expect(r.invalid.before).toEqual(r.invalid.after);
    expect(r.blockedOperations).toEqual([0,0]);
    if(process.env.GXDE_MODEL_WINDOW_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_MODEL_WINDOW_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'windows.json'),JSON.stringify(r,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
