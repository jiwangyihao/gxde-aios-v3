import { test,expect } from 'bun:test';
import { mkdtemp,rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';
test('official base distribution loads Portal/Todo and serves an authenticated declarative view',async()=>{
  const root=await mkdtemp(join(tmpdir(),'gxde-profile-'));
  try {
    const out=await testNode(new URL('./profile.mjs',import.meta.url),root);
    expect(out).toContain('GXDE_PROFILE_VERIFIED');
  } finally { await rm(root,{recursive:true,force:true}); }
},30000);
