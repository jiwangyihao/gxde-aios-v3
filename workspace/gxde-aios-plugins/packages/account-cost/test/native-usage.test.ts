import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('stock DSH usage is session/account scoped, preserves unknown money, and survives a cold process', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-native-usage-'));
  try {
    const liveOutput = await testNode(new URL('./native-usage-host.mjs', import.meta.url), home);
    expect(liveOutput).toContain('GXDE_NATIVE_USAGE_LIVE_VERIFIED');
    // Awaiting process exit above is intentional: the isolated ledger supports one writer, not concurrent hosts.
    const coldOutput = await testNode(new URL('./native-usage-cold.mjs', import.meta.url), home);
    expect(coldOutput).toContain('GXDE_NATIVE_USAGE_COLD_VERIFIED');
    const live = JSON.parse(await readFile(join(home, 'native-usage-live.json'), 'utf8'));
    const cold = JSON.parse(await readFile(join(home, 'native-usage-cold.json'), 'utf8'));
    expect(cold.processId).not.toBe(live.processId);
    expect(cold.scopes).toEqual(live.scopes);
    expect(cold.verifiedRows).toBe(live.counters.nativeCompletions);
    expect(live.replay).toMatchObject({ addedRows: 0, ledgerWrites: 0, summaryUnchanged: true, wrongSessionRows: 0 });
    // The helper deliberately does not inherit arbitrary env. Only this sanitized artifact leaves the sandbox.
    if (process.env.GXDE_USAGE_EVIDENCE_DIR) {
      const directory = resolve(process.env.GXDE_USAGE_EVIDENCE_DIR);
      await mkdir(directory, { recursive: true, mode: 0o700 });
      await writeFile(join(directory, 'native-usage.json'), JSON.stringify({
        schema: 1, proof: 'controlled-loopback-native-usage', live, cold,
      }, null, 2) + '\n', { mode: 0o600 });
    }
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 45000);
