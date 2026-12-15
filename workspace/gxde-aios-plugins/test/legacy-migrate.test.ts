import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {testNode} from './isolated-node.js';
for(const kind of ['staging','todo']) test('local '+kind+' migration: explicit selection, isolated cold read, independent scope',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-legacy-'+kind+'-'));
  try {
    const trace=process.env.GXDE_MIGRATION_SYSCALL_AUDIT==='1';
    const out=await testNode(new URL('./legacy-migrate-flow.mjs',import.meta.url),root,trace?[kind,'--trace']:[kind]);
    const proof=JSON.parse(out.trim().split('\n').at(-1)!);
    expect(proof.kind).toBe(kind);expect(proof.readPid).not.toBe(proof.importPid);
    expect(proof.cliActivity).toEqual({sockets:0,http:0,fetch:0,children:0});
    if(kind==='staging'&&trace)expect(proof.syscallAudit).toMatchObject({forbiddenProbes:0,outboundInternetCalls:0,approvedCacheObserved:true,approvedFileObserved:true});
    if(process.env.GXDE_MIGRATION_EVIDENCE_DIR){const dir=process.env.GXDE_MIGRATION_EVIDENCE_DIR;await mkdir(dir,{recursive:true,mode:0o700});await writeFile(join(dir,kind+'.json'),JSON.stringify(proof,null,2)+'\n',{mode:0o600});}
  } finally {await rm(root,{recursive:true,force:true});}
},25000);

test('profile import keeps enforced DSH file policies and skips non-equivalent profiles individually', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-profile-migration-'));
  try {
    const out = await testNode(new URL('./profile-migration-flow.mjs', import.meta.url), root);
    const { imported, skipped } = JSON.parse(out);
    expect(imported.map((entry:{name:string}) => entry.name)).toContain('ordinary');
    expect(skipped).toContainEqual({index:1, name:'container', reason:'unsupported-profile-requirements'});
    expect(skipped).toContainEqual({index:4, name:'existing', reason:'profile-exists'});
  } finally { await rm(root, {recursive:true, force:true}); }
}, 20000);
