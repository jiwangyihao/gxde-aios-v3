import { test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from '../isolated-node';

for (const variant of ['bundle', 'modular']) {
  for (const operation of ['realpath', 'stat']) {
    test(`P0-01: ${variant} ${operation} path recovery and real process restarts`, async () => {
      const home = await mkdtemp(join(tmpdir(), 'gxde-workspace-path-'));
      try {
        process.stdout.write(await testNode(new URL('./recovery.mjs', import.meta.url), home, [variant, operation]));
      } finally {
        await rm(home, { recursive: true, force: true });
      }
    }, 25000);
  }
}
