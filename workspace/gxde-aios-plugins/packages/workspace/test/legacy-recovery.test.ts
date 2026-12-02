import {expect,test} from 'bun:test';
import {createHash} from 'node:crypto';
import {access,mkdir,mkdtemp,readFile,readdir,readlink,rm,symlink,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {LegacyArchive} from '../src/legacy.js';
import {testNode} from '../../../test/isolated-node.js';

// All operations, including errors and cold reads, are individual real chat-history processes.
test('F009: read-only import, cold grouped read, original-byte restore and independent forget',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-f009-cli-'));
  try {
    const report=JSON.parse(await testNode(new URL('./cold-archive.mjs',import.meta.url),root));
    expect(report.byteIdentical).toBe(true);expect(report.decodedViewByteIdentical).toBe(false);
    expect(report.restoredSha256).toBe(report.sourceSha256);
    expect(report.observedProcesses.coldShow).not.toBe(report.observedProcesses.import);
    if(process.env.GXDE_F009_EVIDENCE_DIR){
      const dir=process.env.GXDE_F009_EVIDENCE_DIR;await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'cold-archive.json'),JSON.stringify(report,null,2)+'\n',{mode:0o600});
    }
  } finally { await rm(root,{recursive:true,force:true}); }
},20000);

test('recovery verifies every chunk including BOM/trailing bytes; corrupt archives cannot be published or reused',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-f009-integrity-'));
  try {
    const store=join(root,'store'),out=join(root,'out');await mkdir(out);
    const archive=new LegacyArchive(store,'host-a'), foreign=new LegacyArchive(store,'host-b');
    // Cross multiple stream chunks. The BOM, escaping, whitespace and final CRLF all participate in the digest.
    const raw=Buffer.from('\uFEFF{ "version":1, "conversations":[], "extra":'+JSON.stringify('跨块保存🙂 '.repeat(22000))+' }\r\n  ');
    const source=join(root,'source.json');await writeFile(source,raw);
    const {id}=await archive.importFile(source),copy=join(out,'copy.json');
    expect(await archive.restoreFile(id,copy)).toEqual({id,bytes:raw.length});expect((await readFile(copy)).equals(raw)).toBe(true);
    const never=join(out,'never.json');await expect(foreign.restoreFile(id,never)).rejects.toThrow();
    await expect(archive.restoreFile('../outside',never)).rejects.toThrow('Invalid archive digest');
    const privateDir=join(store,createHash('sha256').update('host-a').digest('hex'));
    await expect(archive.restoreFile(id,join(privateDir,'a'.repeat(64)+'.json'))).rejects.toThrow('managed archive');
    const damaged=Buffer.from(raw);damaged[damaged.length-1]^=1;await writeFile(join(privateDir,id+'.json'),damaged);
    await expect(archive.read(id)).rejects.toThrow('integrity mismatch');
    await expect(archive.restoreFile(id,never)).rejects.toThrow('integrity mismatch');
    await expect(archive.importFile(source)).rejects.toThrow('integrity mismatch');
    expect(await readdir(out)).toEqual(['copy.json']);expect((await readFile(copy)).equals(raw)).toBe(true);
    expect((await readFile(source)).equals(raw)).toBe(true);
  } finally { await rm(root,{recursive:true,force:true}); }
});

test('existing symlink, even dangling, is not a new recovery file',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-f009-link-'));
  try {
    const archive=new LegacyArchive(join(root,'store'),'host');
    const {id}=await archive.importFile(fileURLToPath(new URL('../fixtures/chat-recovery-v1.json',import.meta.url)));
    const link=join(root,'link.json'),absent=join(root,'unselected.json');await symlink(absent,link,'file');
    await expect(archive.restoreFile(id,link)).rejects.toMatchObject({code:'EEXIST'});
    expect(await readlink(link)).toBe(absent);await expect(access(absent)).rejects.toMatchObject({code:'ENOENT'});
  } finally { await rm(root,{recursive:true,force:true}); }
});
