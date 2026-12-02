import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

// Actual exported plugin under the pinned Node: no installation config, provider credential, or model traffic.
test('the dated catalog is usable offline and preserves the exact selected rates after a cold restart', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-tariff-catalog-'));
  try {
    const runner = new URL('./tariff-consumer.mjs', import.meta.url);
    const run = async (mode: string) => JSON.parse((await testNode(runner, home, [mode])).trim().split('\n').at(-1)!);
    const live = await run('record');
    const cold = await run('read'); // the first writer has exited
    expect(cold.processId).not.toBe(live.processId);
    expect(cold.processZone).not.toBe(live.processZone);
    expect(cold.rows).toEqual(live.rows);
    expect(cold.summary).toEqual(live.summary);
    expect(cold.ledgerBytesUnchanged).toBe(true);
    expect([live.fetchCalls, cold.fetchCalls]).toEqual([0, 0]);
    if (process.env.GXDE_TARIFF_EVIDENCE_DIR) {
      const dir = resolve(process.env.GXDE_TARIFF_EVIDENCE_DIR);
      await mkdir(dir, { recursive: true, mode: 0o700 });
      await writeFile(join(dir, 'catalog.json'), JSON.stringify({ kind: 'dated-local-tariff-estimates', live, cold }, null, 2) + '\n', { mode: 0o600 });
    }
  } finally { await rm(home, { recursive: true, force: true }); }
}, 30000);
