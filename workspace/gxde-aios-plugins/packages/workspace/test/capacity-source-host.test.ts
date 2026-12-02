import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F024: identical pi-ai budgets do not make an undisclosed endpoint window known', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-capacity-source-'));
  try {
    const prefix = 'GXDE_CAPACITY_SOURCE ';
    const line = await contextProofOutput(new URL('./capacity-source-host.mjs', import.meta.url), home, prefix);
    const report = JSON.parse(line.slice(prefix.length));
    expect(report.observations.disclosed).toMatchObject({listedWindow:1_000_000, adapterWindow:1_000_000});
    expect(report.observations.undisclosed).toMatchObject({listedWindow:null, adapterWindow:1_000_000});
    expect(report).toMatchObject({modelListRequests:2, inferenceRequests:0, blockedNetworkOperations:0});
    if (process.env.GXDE_CONTEXT_EVIDENCE_DIR) {
      const dir = resolve(process.env.GXDE_CONTEXT_EVIDENCE_DIR); await mkdir(dir, {recursive:true, mode:0o700});
      await writeFile(join(dir, 'capacity-source.json'), JSON.stringify(report, null, 2) + '\n', {mode:0o600});
    }
  } finally { await rm(home, {recursive:true, force:true}); }
}, 30_000);
