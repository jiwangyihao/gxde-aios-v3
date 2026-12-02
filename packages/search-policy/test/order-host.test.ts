import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('F095: default order over local search grants, explicit pin, actual limit and independent live session', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-search-order-'));
  try {
    const prefix = 'GXDE_SEARCH_ORDER ';
    const output = await testNode(new URL('./order-host.mjs', import.meta.url), home);
    const lines = output.split('\n').filter(l => l.startsWith(prefix)); expect(lines).toHaveLength(1);
    const report = JSON.parse(lines[0]!.slice(prefix.length));
    expect(report.defaultOrder).toEqual(['dashscope', 'deepseek', 'exa', 'perplexity']);
    expect(report.steps.pin.receiver).toEqual(['perplexity']);
    expect(report.steps.noGrant.credentialReads).toEqual([]);
    expect(report.steps.denied201).toMatchObject({receiver: [], credentialReads: [], status: 'WEB_SEARCH_QUOTA_EXCEEDED', used: 200});
    expect(report.sessionDispatches).toEqual([200,1]);
    if (process.env.GXDE_SEARCH_ORDER_EVIDENCE_DIR) {
      const dir = resolve(process.env.GXDE_SEARCH_ORDER_EVIDENCE_DIR); await mkdir(dir, {recursive: true, mode: 0o700});
      await writeFile(join(dir, 'order.json'), JSON.stringify(report, null, 2) + '\n', {mode: 0o600});
    }
  } finally { await rm(home, {recursive: true, force: true}); }
}, 30_000);
