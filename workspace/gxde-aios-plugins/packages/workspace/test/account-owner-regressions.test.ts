import { expect, test } from 'bun:test';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { contextProofOutput } from '../../../test/context-proof.js';

async function runCase(scenario: string, phases: string[], race?: string) {
  const home = await mkdtemp(join(tmpdir(), 'gxde-account-owner-'));
  const prefix = 'GXDE_ACCOUNT_OWNER ';
  try {
    const reports = [];
    // Each invocation execs the pinned Node in the same attested private HOME. No in-process restart.
    for (const phase of phases) {
      const args = [scenario, phase, ...(race === undefined ? [] : [race])];
      const line = await contextProofOutput(new URL('./account-owner-regressions.mjs', import.meta.url), home, prefix, args);
      const report = JSON.parse(line.slice(prefix.length));
      expect(report).toMatchObject({scenario, phase, cold: phase !== 'write', unrelatedUnchanged: true,
        unexpectedRequests: 0, blockedNetworkOperations: 0});
      reports.push(report);
    }
    return reports;
  } finally { await rm(home, {recursive: true, force: true}); }
}

test('D-KEY-01: same URL credential replacement drops A-only IDs and supplier fields immediately and after B catalog/cold reopen', async () => {
  const reports = await runCase('credential', ['write', 'catalog', 'cold']);
  expect(reports.map(row => row.models)).toEqual([['shared'], ['shared', 'only-b'], ['shared', 'only-b']]);
  expect(reports.map(row => row.nativeListRequests)).toEqual([{A: 1, B: 0}, {A: 0, B: 1}, {A: 0, B: 0}]);
  expect(reports.map(row => row.supplierFieldsAbsent)).toEqual([true, true, true]);
  expect(reports[1].coldRotationVerified).toBe(true);
  expect(reports.every(row => row.exclusiveFreshReference && row.retiredReferenceUnconfigured)).toBe(true);
}, 65_000);

test('DEFAULT-02: native secondary default survives rename/rotation; an excluding catalog needs explicit selection', async () => {
  const reports = await runCase('default', ['write', 'catalog', 'cold']);
  expect(reports.map(row => row.defaultModel)).toEqual(['secondary', 'first', 'first']);
  expect(reports.map(row => row.models)).toEqual([['first', 'secondary'], ['first', 'replacement'], ['first', 'replacement']]);
  expect(reports.every(row => row.activeIdConfirmed && row.defaultSelectionConfirmed)).toBe(true);
  expect(reports.map(row => row.nativeListRequests)).toEqual([{A: 0, B: 0}, {A: 0, B: 2}, {A: 0, B: 0}]);
  expect(reports[0]).toMatchObject({ordinaryRotationPreserved: true, unconfiguredExplicitEdit: 503,
    unconfiguredRefusalUnchanged: true, replacementRepairPreserved: true});
  expect(reports[1]).toMatchObject({coldSecondaryVerified: true, refusedCatalog: 409,
    refusalCode: 'active-account', refusalUnchanged: true, explicitSelectionSaved: true});
}, 65_000);

test('DEFAULT-03: switching from supported high to plain persists the destination without inherited effort, including cold reopen', async () => {
  const reports = await runCase('effort', ['write', 'cold']);
  expect(reports.every(row => row.defaultModel === 'plain' && row.reasoningEffortPresent === false && row.destinationReferenceConfirmed)).toBe(true);
  expect(reports.map(row => row.nativeListRequests)).toEqual([{A: 0, B: 0}, {A: 0, B: 0}]);
  expect(reports[0]).toMatchObject({sourceAcceptedHigh: true, destinationRejectedHigh: true, destinationAcceptedAbsentEffort: true});
}, 45_000);

for (const race of ['staged-bind', 'old-retire', 'staged-cleanup', 'default-readback', 'provider-readback', 'default-owner']) {
  const ownerRace = race === 'provider-readback' || race === 'default-owner';
  const activeRotation = ownerRace || race === 'default-readback';
  test('D-KEY-01 credential generation race ' + race + ' preserves newer native values through cold reopen', async () => {
    const reports = await runCase('generation', ['write', 'cold'], race);
    for (const report of reports) {
      expect(report).toMatchObject({generationRace: race, newerCredentialRetained: !ownerRace,
        concurrentOwnerChangeRetained: ownerRace, bothReferencesRetained: true, oldReferenceUnretired: true,
        defaultUnchanged: !activeRotation, providerUnchanged: !activeRotation && race !== 'old-retire',
        nativeListRequests: {A: 0, B: 0}});
      expect([409, 500]).toContain(report.refusalStatus);
      expect(['conflict', 'partial-failure']).toContain(report.refusalCode);
    }
    expect(reports[1].refusalStatus).toBe(reports[0].refusalStatus);
    expect(reports[1].refusalCode).toBe(reports[0].refusalCode);
  }, 45_000);
}
