import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

const features=['F064','F068','F072','F075'] as const;
test('P1: native per-account dispatch keeps model, capability, price and refusal evidence independent',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-p1-'));
  try{
    const prefix='GXDE_P1_BATCH ',line=await contextProofOutput(new URL('./p1-host.mjs',import.meta.url),home,prefix);
    const {rows,...host}=JSON.parse(line.slice(prefix.length));expect(Object.keys(rows).sort()).toEqual([...features]);
    const [listed,sparse]=rows.F064.cases;
    expect(listed.turn.wire.model).toBe(sparse.turn.wire.model);expect(listed.turn.wire.accountId).not.toBe(sparse.turn.wire.accountId);
    expect(listed.turn.session.context.contextWindow).toBe(listed.window.knownWindow);expect(sparse.window.knownWindow).toBeNull();
    expect(listed.turn.ledger[0].reported).toBeNull();expect(listed.turn.ledger[0].estimate.source).toBe(listed.directory.adopted[0].pricing.source);
    expect(sparse.turn.summary.unknownChargeRequests).toBe(1);expect(host.blockedOperations).toBe(0);
    if(process.env.GXDE_P1_EVIDENCE_DIR){
      const dir=resolve(process.env.GXDE_P1_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      await Promise.all(features.map(id=>writeFile(join(dir,id+'.json'),JSON.stringify({feature:id,host,...rows[id]},null,2)+'\n',{mode:0o600})));
    }
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
