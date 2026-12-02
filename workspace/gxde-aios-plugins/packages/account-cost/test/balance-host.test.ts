import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

// Installed exports under pinned Node, not a constructor-injected service or a production transport exception.
test('installed billing preserves account balances and failures without touching a live session ledger', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-balance-host-'));
  try {
    const output = await testNode(new URL('./balance-host.mjs', import.meta.url), home);
    // Boolean assertion deliberately cannot echo a leaked value into a test failure.
    expect(/GXDE_BALANCE_[AB]\b|local-balance-[ab]-|balance-cookie-|balance-upstream-|Bearer /.test(output)).toBe(false);
    const evidence = JSON.parse(output.trim().split('\n').at(-1)!);
    expect(evidence.receiver.byPath).toEqual({
      '/user/balance': 9, '/api/status': 1, '/api/usage/token/': 1, '/v1/dashboard/billing/usage': 2,
    });
    expect(evidence.receiver.redirectedRequests).toBe(0);
    expect(evidence.results.missing.reason).toBe('missing-data');
    expect(evidence.results.expiredThenDenied).toMatchObject({ status: 'unavailable', reason: 'unauthorized', httpStatus: 401 });
    expect(evidence.results.staleZero).toMatchObject({ status: 'unavailable', reason: 'expired' });
    expect(evidence.results.accountACached.checkedAt).toBe(evidence.results.official.checkedAt);
    expect(evidence.session.summary).toMatchObject({ requests: 0, reported: {}, estimated: {} });
    // The helper inherits no extra environment. Only the already-sanitized result may leave its private HOME.
    if (process.env.GXDE_BALANCE_EVIDENCE_DIR) {
      const directory = resolve(process.env.GXDE_BALANCE_EVIDENCE_DIR);
      await mkdir(directory, { recursive: true, mode: 0o700 });
      await writeFile(join(directory, 'balance.json'), JSON.stringify(evidence, null, 2) + '\n', { mode: 0o600 });
    }
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);
