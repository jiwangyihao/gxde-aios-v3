import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F063: signed thinking and visible text replay separately; two native read outcomes return to their own tool_use',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-messages-'));
  try{
    const prefix='GXDE_ANTHROPIC_MESSAGES ',line=await contextProofOutput(new URL('./anthropic-messages-host.mjs',import.meta.url),home,prefix);
    const p=JSON.parse(line.slice(prefix.length)),wire=p.requests[1],saved=p.saved;
    expect(wire.assistant.content.map((b:{type:string})=>b.type)).toEqual(['thinking','text','tool_use','tool_use']);
    expect(wire.assistant.content[0].thinking).toBe(saved.first[0].text);expect(wire.assistant.content[1].text).toBe(saved.first[1].text);
    for(const m of saved.matches){const result=wire.user.content.find((b:{tool_use_id:string})=>b.tool_use_id===m.id);
      expect(result.is_error).toBe(m.isError);expect(result.content.includes(p.expectedLine)).toBe(!m.isError);}
    expect(saved.matches.map((m:{isError:boolean})=>m.isError)).toEqual([false,true]);expect(saved.terminal.kind).toBe('completed');expect(p.blockedOperations).toBe(0);
    if(process.env.GXDE_MESSAGES_EVIDENCE_DIR){const out=resolve(process.env.GXDE_MESSAGES_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});await writeFile(join(out,'messages.json'),JSON.stringify(p,null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
