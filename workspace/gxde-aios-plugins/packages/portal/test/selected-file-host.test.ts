import {expect,test} from 'bun:test';
import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {testNode} from '../../../test/isolated-node.js';

test('selected text is inline while unshared ordinary files are references at the native model',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-f018-selected-'));
  try {
    const output=await testNode(new URL('./selected-file-host.mjs',import.meta.url),root);
    const evidence=JSON.parse(output.trim().split('\n').at(-1)!);
    expect(evidence.selectedText.receivedSha256).toBe(evidence.selectedText.originalSha256);
    expect(evidence.observedSessionId).toBe(evidence.targetSessionId);
    expect(evidence).toMatchObject({manualUnchanged:true,selectedFilesNotUploaded:true,sourceSnapshotRetained:true,
      afterMissing:{models:0,uploads:0},afterSend:{models:1,other:0,uploads:0}});
    if(process.env.GXDE_F018_EVIDENCE_DIR){
      const dir=process.env.GXDE_F018_EVIDENCE_DIR;await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'selected-files.json'),JSON.stringify(evidence,null,2)+'\n',{mode:0o600});
    }
  } finally {await rm(root,{recursive:true,force:true});}
},25000);
