import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

test('F066: native account discovery is read-only and only its fresh complete catalog can be saved', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-account-catalog-'));
  try {
    const prefix = 'GXDE_ACCOUNT_CATALOG ';
    const line = await contextProofOutput(new URL('./account-catalog-host.mjs', import.meta.url), home, prefix);
    const report = JSON.parse(line.slice(prefix.length));
    expect(report.responses).toMatchObject({wrongEndpoint: 400, wrongAccount: 409, wrongSubject: 409, incomplete: 409,
      empty: 422, revoked: 409, refused: 502, oversize: 413, stale: 409, inFlightStale: 409,
      changedCredential: 409, missingKey: 400, replacementKey: 400, revokedReplacement: 409});
    expect(report.finalModels).toEqual(['sg-plus', 'sg-fast']);
    expect(report.rejectedListRequests).toBe(0);
    expect(report.blockedNetworkOperations).toBe(0);
  } finally { await rm(home, {recursive: true, force: true}); }
}, 30_000);
