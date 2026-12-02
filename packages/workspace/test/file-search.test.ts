import { expect,test } from 'bun:test';
import { mkdir,mkdtemp,rm,writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join,resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F097: native location and line search retain sources; at-cap, capped and empty answers reach the next model request intact',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-file-search-'));
  try{
    const prefix='GXDE_FILE_SEARCH ',raw=await contextProofOutput(new URL('./file-search-host.mjs',import.meta.url),home,prefix);
    const report=JSON.parse(raw.slice(prefix.length)),c=report.cases;
    expect(report.dsh).toBe('0.2.2-rc.1');expect(report.preset).toBe('standard');expect(report.backend).toMatchObject({shell:false,spawns:9});
    expect(c.pairGlob.result.data.meta).toMatchObject({total:2,truncated:false});expect(c.pairGrep.result.data.meta.files).toHaveLength(2);
    for(const k of ['absentGlob','absentGrep'])expect(c[k].result.data.meta).toMatchObject({total:0,truncated:false});
    expect(c.atGlob.result.data.meta).toMatchObject({total:100,truncated:false});expect(c.overGlob.result.data.meta).toMatchObject({total:101,truncated:true});
    expect(c.atGrep.result.data.meta).toMatchObject({total:250,truncated:false});expect(c.overGrep.result.data.meta).toMatchObject({total:251,truncated:true});
    expect(c.lineBytes.result.data.meta).toMatchObject({total:2,truncated:false});expect(c.lineBytes.result.data.meta.files[0].matches[1].line).toEndWith(' (line truncated)');
    expect(report.recovery.glob.omittedFromPreview).toHaveLength(1);expect(report.recovery.grep.omittedFromPreview).toHaveLength(1);
    expect(report.blockedOperations).toBe(0);
    if(process.env.GXDE_FILE_SEARCH_EVIDENCE_DIR){
      const dir=resolve(process.env.GXDE_FILE_SEARCH_EVIDENCE_DIR);await mkdir(dir,{recursive:true,mode:0o700});
      // Preserve the journal, the unmodified matching role:tool messages, and copies of the temporary Host spill files.
      await writeFile(join(dir,'results.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});
      for(const key of ['overGlob','overGrep','absentGlob','absentGrep'])await writeFile(join(dir,key+'.txt'),c[key].result.data.message.content[0].text,{mode:0o600});
      for(const key of ['glob','grep'])await writeFile(join(dir,key+'-complete.txt'),report.recovery[key].originalText,{mode:0o600});
    }
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
