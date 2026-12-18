import { test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

test('Computer Use requires local CLI admission and a packaged helper before Host startup', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-computer-use-cli-'));
  try {
    await testNode(new URL('./computer-use-cli.mjs', import.meta.url), home);
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);

test.skipIf(process.platform !== 'linux' || process.arch !== 'x64')('Windows consent preserves inherited tools and guards the real Cua catalog', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-windows-consent-'));
  try {
    await testNode(new URL('./windows-consent.mjs', import.meta.url), home);
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);
