import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

interface Seen {sessionId:string;cwd:string;winner:{source:string;provider:string;path:string;modelInvocable:boolean;userInvocable:boolean};
  menu:{path:string;description:string;modelInvocable:boolean}[];tool:{body?:string;base?:string;provider?:string;refused?:string}}
interface Report {preset:string;name:string;observations:Record<'userOnly'|'collision'|'sibling'|'noModel'|'noUser'|'neither'|'withdrawn',Seen>;
  conflictWarning:string;observedEdits:number;permissions:object;modelRequests:number;deniedOperations:number}

test('F106: a session selects one local skill by name; invocation flags do not unshadow another copy, withdrawal does',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-skill-conflict-'));
  try {
    const prefix='GXDE_SKILL_CONFLICT ';
    const row:Report=JSON.parse((await contextProofOutput(new URL('./skill-conflict-host.mjs',import.meta.url),home,prefix)).slice(prefix.length));
    expect(row.preset).toBe('standard'); expect(row.observedEdits).toBe(5);
    const cases=row.observations, name=row.name;
    const user={source:'user-dsh',path:'dsh/skills/'+name+'/SKILL.md',description:'Personal notebook description.',body:'The notebook cover is amber.'};
    const project={source:'project-dsh',path:'workspace/project/.dsh/skills/'+name+'/SKILL.md',description:'Project notebook description.',body:'The notebook cover is indigo.'};
    function selection(result:Seen,copy:typeof user,model:boolean,human:boolean) {
      expect(result.winner).toEqual({source:copy.source,provider:'filesystem',path:copy.path,modelInvocable:model,userInvocable:human});
      expect(result.menu).toEqual(human?[{path:copy.path,description:copy.description,modelInvocable:model}]:[]);
      expect(result.tool).toEqual(model?{body:copy.body,base:dirname(copy.path),provider:'filesystem'}:
        {refused:'skill "'+name+'" is not available for model invocation'});
    }
    selection(cases.userOnly,user,true,true); selection(cases.collision,project,true,true); selection(cases.sibling,user,true,true);
    expect(row.conflictWarning).toBe('skill "'+name+'" from user-dsh ignored because a higher-priority skill already exists');
    selection(cases.noModel,project,false,true); selection(cases.noUser,project,true,false);
    selection(cases.neither,project,false,false); selection(cases.withdrawn,user,true,true);
    for(const [k,v] of Object.entries(cases)) {
      if(k==='sibling') { expect(v.sessionId).not.toBe(cases.userOnly.sessionId); expect(v.cwd).toBe('workspace/sibling'); }
      else { expect(v.sessionId).toBe(cases.userOnly.sessionId); expect(v.cwd).toBe('workspace/project/nested'); }
    }
    expect(row.permissions).toEqual({before:'workspace-write',after:'workspace-write',sandbox:'workspace-write',approval:'ask'});
    expect(row.modelRequests).toBe(0); expect(row.deniedOperations).toBe(0);
    if(process.env.GXDE_SKILL_EVIDENCE_DIR) {
      const dir=resolve(process.env.GXDE_SKILL_EVIDENCE_DIR); await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'conflict.json'),JSON.stringify({dsh:'0.2.2-rc.1',...row},null,2)+'\n',{mode:0o600});
    }
  } finally { await rm(home,{recursive:true,force:true}); }
},25_000);
