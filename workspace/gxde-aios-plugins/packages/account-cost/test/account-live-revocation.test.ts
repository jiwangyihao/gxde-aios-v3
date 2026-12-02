import { expect, test } from 'bun:test';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F080: after native unset the same live account client refuses A before dispatch and still reads B', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-f080-live-'));
  try {
    const prefix = 'GXDE_F080_LIVE ';
    const line = await contextProofOutput(new URL('./account-live-revocation-host.mjs', import.meta.url), home, prefix);
    const report = JSON.parse(line.slice(prefix.length));
    const received = (a: number, b: number) => ({ a, b, unexpected: 0, wrongCredential: 0 });
    expect(report.facts).toEqual({ noFallback: true, bothManaged: true, baselineA: true, baselineB: true, revokedRefused: true,
      survivingBFresh: true, aNoLongerConfigured: true, bStillManaged: true, sameAccountClient: true, noBlockedOperations: true });
    expect(report.receipts).toEqual({ setup: received(0, 0), baseline: received(1, 1), nextA: received(0, 0), nextB: received(0, 1) });
    const evidence = process.env.GXDE_F080_LIVE_EVIDENCE_DIR;
    if (evidence) await writeFile(join(evidence, 'live.json'), JSON.stringify(report) + '\n', { mode: 0o600, flag: 'wx' });
  } finally { await rm(home, { recursive: true, force: true }); }
}, 30000);
