import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

interface Pair { sourceSessionId:string; childSessionId:string }
interface ColdRead {
  process:number; hostId:string; modelCalls:number; query:{sessionId:string};
  native:{seeded:boolean; inheritedEventCount:number; parentSession:string|null; hasParentField:boolean; origin:string|null;
    ancestors:string[]; root:string; complete:boolean; persisted:boolean; live:boolean};
  plugin:(Pair & {via:string})|null;
}

test('F008: one child ID after host process exit; observed HTTP provenance is separate from native ancestry', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-fork-lineage-'));
  const script = new URL('./fork-lineage-host.mjs', import.meta.url), prefix = 'GXDE_FORK_SOURCE ';
  async function run(args:string[]) { return JSON.parse((await contextProofOutput(script, home, prefix, args)).slice(prefix.length)); }
  try {
    const writer = await run(['create']) as {runtime:string; process:number; hostId:string; modelCalls:number; nativeForks:Pair[]; unobservedChild:string; failedCode:string};
    expect(writer.nativeForks).toHaveLength(2); expect(writer.failedCode).toBe('session/fork-unavailable');
    expect(writer.modelCalls).toBe(0);
    async function cold(id:string, seeded:boolean):Promise<ColdRead> {
      // testNode has already joined the writer. It passes no parent ID, title, workspace ID, or pair table to this process.
      const observed:ColdRead = await run(['lookup',id]);
      expect(observed.process).not.toBe(writer.process); expect(observed.hostId).toBe(writer.hostId);
      expect(observed.query).toEqual({sessionId:id}); expect(observed.modelCalls).toBe(0);
      expect(observed.native).toMatchObject({seeded, parentSession:null, hasParentField:false, origin:null,
        ancestors:[], root:id, complete:true, persisted:true, live:false});
      if (seeded) expect(observed.native.inheritedEventCount).toBeGreaterThan(0);
      else expect(observed.native.inheritedEventCount).toBe(0);
      return observed;
    }
    const children=[];
    for (const pair of writer.nativeForks) {
      const read = await cold(pair.childSessionId, true);
      expect(read.plugin).toEqual({...pair, via:'observed-http-session/fork'});
      children.push(read);
    }
    const original = await cold(writer.nativeForks[0]!.sourceSessionId, false); expect(original.plugin).toBeNull();
    const unobserved = await cold(writer.unobservedChild, true); expect(unobserved.plugin).toBeNull();
    if (process.env.GXDE_FORK_EVIDENCE_DIR) {
      const dir=resolve(process.env.GXDE_FORK_EVIDENCE_DIR); await mkdir(dir,{recursive:true,mode:0o700});
      // All IDs are synthetic. No request bodies, credentials, profile paths, message text or comparison table is stored in the Host by this test.
      await writeFile(join(dir,'lineage.json'), JSON.stringify({dsh:'0.2.2-rc.1',writer,children,original,unobserved,
        queryEntry:'ctx.gxdeWorkspace.forkSource(sessionId)', nativeEntry:'ctx.sessionQuery.traceSession(sessionId)',
        separateProcesses:true, expectedSourceSuppliedToReader:false, nativeParentModified:false, modelCalls:0,
        scope:'Observed authenticated HTTP session/fork success only; no claim of a universal native lineage event.'},null,2)+'\n',{mode:0o600});
    }
  } finally { await rm(home,{recursive:true,force:true}); }
},45_000);
