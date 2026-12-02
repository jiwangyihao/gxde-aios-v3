import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F078 precondition: independent native operators with different interaction modes have the same owner access baseline',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-operator-admission-'));
  try{
    const prefix='GXDE_OPERATOR_ADMISSION ',line=await contextProofOutput(new URL('./operator-admission-host.mjs',import.meta.url),home,prefix);
    const p=JSON.parse(line.slice(prefix.length));expect(p.distinctPeers).toBe(2);
    expect(p.operators.map((o:{admitted:{interactions:string;principalKind:string}})=>o.admitted)).toEqual([{interactions:'none',principalKind:'owner'},{interactions:'answer',principalKind:'owner'}]);
    expect(p.operators.map((o:{accessBaseline:unknown})=>o.accessBaseline)).toEqual([{type:'baseline',owner:true},{type:'baseline',owner:true}]);
    if(process.env.GXDE_OPERATOR_EVIDENCE_DIR){const dir=resolve(process.env.GXDE_OPERATOR_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});await writeFile(join(dir,'operator-admission.json'),JSON.stringify(p,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
