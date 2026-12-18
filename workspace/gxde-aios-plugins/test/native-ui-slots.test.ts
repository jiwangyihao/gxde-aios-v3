import { test, expect } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

test('all 6 declarative UI slots work end-to-end with production plugins and reject stale/invalid state', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-n05-slots-'));
  try {
    const out = await testNode(new URL('./native-ui-slots-host.mjs', import.meta.url), root, [], true);
    expect(out).toContain('GXDE_ALL_SIX_UI_SLOTS_VERIFIED');
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}, 30000);
