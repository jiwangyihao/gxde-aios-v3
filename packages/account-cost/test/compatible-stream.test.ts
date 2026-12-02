import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F062: a real compatible stream completes one read tool round trip; failed or interrupted calls never dispatch',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-compatible-stream-'));
  try{
    const prefix='GXDE_COMPATIBLE_STREAM ',line=await contextProofOutput(new URL('./compatible-stream-host.mjs',import.meta.url),home,prefix);
    const proof=JSON.parse(line.slice(prefix.length)),c=proof.cases,s=c.success;
    expect(s.gates.map((g:{dispatches:number})=>g.dispatches)).toEqual([0,0]);expect(s.exec).toHaveLength(1);
    expect(s.requests[1].toolMessage.tool_call_id).toBe(s.callId);expect(s.outcomes[0].value.lines).toEqual([{number:2,text:proof.expectedLine}]);
    expect(s.terminal.reason.kind).toBe('completed');expect(c.unauthorized.terminal.reason.error.code).toBe('AUTH');
    expect(c.rateLimited.terminal.reason.error.code).toBe('RATE_LIMIT');expect(c.malformed.terminal.reason.error.code).toBe('MALFORMED_RESPONSE');
    expect(c.earlyEof.terminal.reason.error.code).toBe('TRANSPORT');expect(c.length.terminal.reason.kind).toBe('max-tokens');
    expect(c.cancelled.receiverDisconnected).toBe(true);expect(c.cancelled.exec).toEqual([]);expect(proof.blockedOperations).toBe(0);
    if(process.env.GXDE_COMPATIBLE_STREAM_EVIDENCE_DIR){const out=resolve(process.env.GXDE_COMPATIBLE_STREAM_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'stream.json'),JSON.stringify(proof,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
