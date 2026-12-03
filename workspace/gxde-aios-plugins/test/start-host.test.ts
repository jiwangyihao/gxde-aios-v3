import { test, expect } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

test('distribution CLI starts an authenticated official host and serves the real plugin view', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-distribution-cli-'));
  try {
    const output = await testNode(new URL('./start-host-cli.mjs', import.meta.url), home);
    expect(output).toContain('GXDE_DISTRIBUTION_CLI_VERIFIED');
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);
