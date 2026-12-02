import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F023: saved and cleared user instructions have native source, role and profile scope across session reopen', async () => {
  const home = await mkdtemp(join(tmpdir(),'gxde-preference-'));
  try {
    const prefix='GXDE_PREFERENCE ';
    const line=await contextProofOutput(new URL('./preference-host.mjs',import.meta.url),home,prefix);
    const result=JSON.parse(line.slice(prefix.length));
    expect(result.hostBoots).toBe(3);
    expect(result.cases.explicit_setting).toMatchObject({activePreference:true,preferenceSource:'runtime-context',directSource:'user'});
    expect(result.cases.suppressed.activePreference).toBe(false);
    expect(result.cases.resumed_with_setting.activePreference).toBe(true);
    expect(result.cases.cleared_existing.activePreference).toBe(false);
    expect(result.cases.resumed_after_clear.activePreference).toBe(false);
    expect(result.material).toEqual({httpReads:1,toolRuns:1,role:'tool',source:'tool',linkVisits:0});
    expect(result).toMatchObject({permissionsUnchanged:true,blockedNetworkOperations:0,oldSnapshotSuperseded:true});
    if (process.env.GXDE_CONTEXT_EVIDENCE_DIR) {
      const dir=resolve(process.env.GXDE_CONTEXT_EVIDENCE_DIR); await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'preference.json'),JSON.stringify(result,null,2)+'\n',{mode:0o600});
    }
  } finally { await rm(home,{recursive:true,force:true}); }
},30_000);
