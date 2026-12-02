import { test,expect } from 'bun:test';
import { mkdtemp,rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';
test('standard DSH patch, authenticated workspace/create, parallel session streams and reconnect',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-native-'));
  try {
    const out=await testNode(new URL('./native-host.mjs',import.meta.url),root,[],true);
    expect(out).toContain('GXDE_WORKSPACE_VERIFIED');
  } finally { await rm(root,{recursive:true,force:true}); }
},25000);
