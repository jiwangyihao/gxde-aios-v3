import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

test('managed host guards preserve user data and enforce native Node, Mach-O and selected DSH dependencies', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-runtime-package-'));
  try {
    const output = await testNode(new URL('./package-host-checks.mjs', import.meta.url), home);
    expect(output).toContain('GXDE_RUNTIME_PACKAGE_GUARDS_VERIFIED');
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);
