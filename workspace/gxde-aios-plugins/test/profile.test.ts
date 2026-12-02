import { test,expect } from 'bun:test';
import { mkdtemp,rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';
test('all eight no-config packages coexist in an unmodified DSH web profile',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-profile-'));
  try {
    const out=await testNode(new URL('./profile.mjs',import.meta.url),root);
    expect(out).toContain('GXDE_PROFILE_VERIFIED');
  } finally { await rm(root,{recursive:true,force:true}); }
},30000);
