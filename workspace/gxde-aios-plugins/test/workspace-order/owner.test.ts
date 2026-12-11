import { test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from '../isolated-node';

test('F124: official workspace owner revision, durable membership and guarded wire regression cases', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-order-owner-'));
  try {
    await testNode(new URL('./owner.mjs', import.meta.url), home);
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 25000);
