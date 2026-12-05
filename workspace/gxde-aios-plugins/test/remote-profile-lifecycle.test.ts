import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from './isolated-node.js';

for (const [scenario, description, phases] of [
  ['existing', 'reuses an installed native bundle and preserves its user settings and identity', ['first', 'restart', 'removed']],
  ['mixed', 'reuses one existing native Host when both bundles are selected, including after restart and removal', ['first', 'restart', 'removed']],
  ['disabled', 'does not activate a native package explicitly disabled in its profile', ['first', 'restart']],
  ['disabled-mixed', 'keeps native disabled when the full companion bundle was separately selected', ['first', 'restart']],
  ['disabled-companion', 'does not activate a companion package explicitly disabled in its profile', ['first', 'restart']],
  ['managed', 'persists native settings and respects later companion bundle removal', ['first', 'restart', 'removed']],
] as const) {
  test('Remote companion ' + description, async () => {
    const home = await mkdtemp(join(tmpdir(), 'gxde-remote-profile-'));
    try {
      for (const phase of phases) {
        const output = await testNode(new URL('./remote-profile-lifecycle.mjs', import.meta.url), home, [scenario, phase]);
        expect(output).toContain('GXDE_REMOTE_PROFILE_LIFECYCLE_VERIFIED');
      }
    } finally {
      await rm(home, { recursive: true, force: true });
    }
  }, 30000);
}
