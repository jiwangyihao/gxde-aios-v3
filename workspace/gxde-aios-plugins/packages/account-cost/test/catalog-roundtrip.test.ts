import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {contextProofOutput} from '../../../test/context-proof.js';

test('F078: selecting IDs preserves account-scoped discovery metadata and local tariffs across a cold process',async()=>{
  const home=await mkdtemp(join(tmpdir(),'gxde-catalog-roundtrip-'));
  try{
    const script=new URL('./catalog-roundtrip-host.mjs',import.meta.url),prefix='GXDE_CATALOG_ROUNDTRIP ';
    const run=async(mode:string)=>JSON.parse((await contextProofOutput(script,home,prefix,[mode])).slice(prefix.length));
    const writer=await run('write'),reader=await run('cold');
    expect(writer.pid).not.toBe(reader.pid);expect(reader.rows).toEqual(writer.rows);expect(reader.before).toEqual(writer.stored);expect(reader.after).toEqual(reader.before);
    expect(reader.rows[0].models.map((m:{id:string})=>m.id)).toEqual(['new-vision','local-only','same-id','id-only']);
    expect(reader.rows[0].models[0]).toMatchObject({inputModalities:['text','image'],contextWindowSize:131072,maxTokens:4096});
    expect(reader.rows[1].models[0]).toMatchObject({id:'same-id',contextWindowSize:32768,inputModalities:['image']});
    expect(reader.quote.explicit.amount).toBe(2);expect(reader.quote.textOnly.amount).toBeNull();expect(reader.fixtureDirectoryStarted).toBe(false);
    if(process.env.GXDE_CATALOG_METADATA_EVIDENCE_DIR){const out=resolve(process.env.GXDE_CATALOG_METADATA_EVIDENCE_DIR);await mkdir(out,{recursive:true,mode:0o700});
      await writeFile(join(out,'metadata.json'),JSON.stringify({writer,reader,limits:'Plugin directory/edit/storage and two native Host processes only; not a Qt editor or a live vendor.'},null,2)+'\n',{mode:0o600});}
  }finally{await rm(home,{recursive:true,force:true});}
},30000);
