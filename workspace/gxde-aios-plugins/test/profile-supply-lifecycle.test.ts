import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

for (const scenario of ['cli-overlay', 'home-overlay', 'cli-disabled-rows', 'cli-disable-patch',
  'saved', 'saved-disabled', 'saved-removed', 'bundle-removed', 'disabled', 'legacy-reuse', 'legacy-overlay',
  'legacy-saved', 'legacy-disabled', 'legacy-removed']) {
  test('Profile supply preserves user intent across cold starts: ' + scenario, async () => {
    const home = await mkdtemp(join(tmpdir(), 'gxde-profile-supply-'));
    try {
      for (const phase of ['first', 'restart', 'again']) {
        const output = await testNode(new URL('./profile-supply-lifecycle.mjs', import.meta.url), home, [scenario, phase]);
        expect(output).toContain('GXDE_PROFILE_SUPPLY_RESULT ');
      }
    } finally {
      await rm(home, { recursive: true, force: true });
    }
  }, 30000);
}
