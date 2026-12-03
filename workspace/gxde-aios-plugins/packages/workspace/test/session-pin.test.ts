import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('the native Workspace button changes only the selected session pin and a cold host reads it back', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-session-pin-'));
  const script = new URL('./session-pin-host.mjs', import.meta.url);
  const run = async (mode: string) => {
    const stdout = await testNode(script, home, [mode], true);
    const row = stdout.split('\n').find(line => line.startsWith('WORKSPACE_SESSION_PIN '));
    if (!row) throw new Error('Missing native pin receipt');
    return JSON.parse(row.slice('WORKSPACE_SESSION_PIN '.length));
  };
  try {
    const fresh = await run('fresh'), cold = await run('cold');
    expect(cold.pid).not.toBe(fresh.pid);
    expect(cold.target).toBe(fresh.target);
    expect(fresh.final).toEqual([fresh.target, ...cold.final]);
    expect([fresh.transition, cold.transition]).toEqual([1, 1]);
  } finally { await rm(home, { recursive: true, force: true }); }
}, 45000);
