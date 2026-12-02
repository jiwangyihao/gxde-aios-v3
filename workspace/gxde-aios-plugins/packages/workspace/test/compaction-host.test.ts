import { test, expect } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('native Host pressure, missing capacity and genuine compaction transactions', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-compaction-'));
  try {
    const prefix = 'GXDE_COMPACTION_VERIFIED ';
    const line = await contextProofOutput(new URL('./compaction-host.mjs', import.meta.url), home, prefix);
    const evidence = JSON.parse(line.slice(prefix.length));
    expect(evidence.automatic.beforeThreshold.largestCheckedTokens).toBeLessThan(evidence.pressure.thresholdTokens);
    expect(evidence.pressure.estimatedPressureTokens).toBeGreaterThanOrEqual(evidence.pressure.thresholdTokens);
    expect(evidence.automatic.pending.summaries).toBe(0);
    expect(evidence.automatic.success.summaries).toBe(1);
    expect(evidence.manual.failed.summaries).toBe(0);
    expect(evidence.manual.aborted.summaries).toBe(0);
    expect(evidence.manual.success.durable).toBe(true);
    expect(evidence.routes.unknown.windowState).toBe('absent');
    expect(evidence.switch.targetRequests).toBe(0);
    if (process.env.GXDE_CONTEXT_EVIDENCE_DIR) {
      const directory = resolve(process.env.GXDE_CONTEXT_EVIDENCE_DIR);
      await mkdir(directory, {recursive: true, mode: 0o700});
      await writeFile(join(directory, 'compaction.json'), JSON.stringify(evidence, null, 2) + '\n', {mode: 0o600});
    }
  } finally { await rm(home, {recursive: true, force: true}); }
}, 25000);
