import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

type Project = 'A'|'B';
interface Seen {project:Project;sessionId:string;marker:string;projectMarkers:string[];sharedMarker:string;paths:string[];source:string;asOfSeq:number}
interface Receipt {pid:number;hostId:string;identity:Record<string,string[]>;ids:Record<Project,{sessionId:string;workspaceId:string}>;
  writes:(Seen & {operation:string})[];reads:(Seen & {matches:{path:string;lineNumber:number;line:string}[]})[];modelCalls:number;blocked:number}

test('F105: project writes, search and refreshed instructions stay in the selected workspace across A/B/A and cold reopen', async () => {
  const home=await mkdtemp(join(tmpdir(),'gxde-project-memory-'));
  const script=new URL('./project-memory-host.mjs',import.meta.url), prefix='GXDE_PROJECT_MEMORY ';
  const run=async (mode:string):Promise<Receipt> => JSON.parse((await contextProofOutput(script,home,prefix,[mode])).slice(prefix.length));
  try {
    const live=await run('write'), cold=await run('reopen');
    expect(cold.pid).not.toBe(live.pid); expect(cold.hostId).toBe(live.hostId); expect(cold.identity).toEqual(live.identity);
    expect(live.ids.A.workspaceId).not.toBe(live.ids.B.workspaceId);
    const sessions=new Set([live.ids.A.sessionId,live.ids.B.sessionId,cold.ids.A.sessionId,cold.ids.B.sessionId]);
    expect(sessions.size).toBe(4);
    for (const p of ['A','B'] as const) expect(cold.ids[p].workspaceId).toBe(live.ids[p].workspaceId);
    expect(live.writes.map(w=>[w.project,w.operation])).toEqual([['A','create'],['B','create'],['A','update']]);
    expect(cold.writes).toEqual([]);
    const [a1,b,a2]=live.writes.map(w=>w.marker) as [string,string,string];
    expect(new Set([a1,b,a2]).size).toBe(3);
    const shared=live.writes[0]!.sharedMarker;
    function verify(report:Receipt, expected:[Project,string][]) {
      expect(report.modelCalls).toBe(0); expect(report.blocked).toBe(0);
      expect(report.reads.map(r=>[r.project,r.marker])).toEqual(expected);
      for (const [i,[p,token]] of expected.entries()) {
        const row=report.reads[i]!;
        expect(row.sessionId).toBe(report.ids[p].sessionId);
        expect(row.projectMarkers).toEqual([token]); expect(row.matches).toHaveLength(1); expect(row.matches[0]?.line).toBe(token);
        expect(row.source).toBe('agent-instructions'); expect(row.sharedMarker).toBe(shared);
        expect(row.paths).toHaveLength(2); expect(row.paths).toContain('AGENTS.md'); expect(row.paths).toContain('$DSH_HOME/AGENTS.md');
      }
    }
    verify(live,[['A',a1],['B',b],['A',a1],['B',b],['A',a2]]);
    expect(live.writes[2]!.asOfSeq).toBeGreaterThan(live.reads[2]!.asOfSeq);
    verify(cold,[['A',a2],['B',b],['A',a2]]);
    if (process.env.GXDE_MEMORY_EVIDENCE_DIR) {
      const dir=resolve(process.env.GXDE_MEMORY_EVIDENCE_DIR); await mkdir(dir,{recursive:true,mode:0o700});
      await writeFile(join(dir,'isolation.json'),JSON.stringify({dsh:'0.2.2-rc.1',preset:'standard',query:{pattern:'^F105_PROJECT_',include:'AGENTS.md',path:'.'},
        live,cold,scope:'Project-relative retrieval and agent-instructions refresh; not a filesystem ACL, companion sync, legacy importer or automatic extraction.'},null,2)+'\n',{mode:0o600});
    }
  } finally { await rm(home,{recursive:true,force:true}); }
},45_000);
