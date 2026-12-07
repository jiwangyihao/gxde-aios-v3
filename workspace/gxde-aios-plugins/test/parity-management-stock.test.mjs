// Opt in after compiling the actual Qt fixture:
// GXDE_PARITY_MANAGEMENT_BINARY=/absolute/build/parity_management_stock bun test test/parity-management-stock.test.mjs
// Dependencies: pinned node@24.12.0, @deepseek-ai/dsh@0.2.2-rc.1 and built workspace plugin.
import {test, expect} from 'bun:test';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {contextProofOutput} from './context-proof.ts';

const binary = process.env.GXDE_PARITY_MANAGEMENT_BINARY;
const nativeTest = binary ? test : test.skip;
nativeTest('real native skill catalogs follow Qt management A/B/A scope and clear on target retirement', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-management-stock-'));
  try {
    const prefix = 'GXDE_MANAGEMENT_STOCK_PROOF ';
    const line = await contextProofOutput(new URL('./parity-management-stock-host.mjs', import.meta.url),
      home, prefix, [resolve(binary)]);
    const report = JSON.parse(line.slice(prefix.length));
    expect(report.runtime).toBe('v24.12.0');
    expect(report.dshVersion).toBe('0.2.2-rc.1');
    expect(report.catalogScope).toBe('current-session-user-invocable');
    expect(report.catalogCompleteness).toBe('not-reported');
    expect(report.modelRequests).toBe(0);
    expect(report.blockedNetwork).toBe(0);
    expect(report.qt.scopeRevisionMonotonic).toBe(true);
    expect(report.qt.reads.map(row => row.phase)).toEqual(['A','B','A-return','A-after-deselect','A-after-login']);
    for (const row of report.qt.reads) {
      const catalog = report.nativeCatalogs[row.phase === 'B' ? 'B' : 'A'];
      expect(row.nativeCatalog).toEqual(catalog);
      expect(row.visibleRows).toEqual(catalog.skills.map(skill => ({id:skill.name, ...skill})));
      expect(row.skillsState).toBe('ready');
      expect(row.memoryAvailable).toBe(false);
      expect(row.skillsWritable).toBe(false);
    }
    const winner = label => report.nativeCatalogs[label].skills.find(row => row.name === 'parity-shared-skill');
    expect(winner('A').description).toBe('Synthetic workspace A winner');
    expect(winner('A').modelInvocable).toBe(false);
    expect(winner('B').description).toBe('Synthetic workspace B winner');
    expect(winner('B').modelInvocable).toBe(true);
    expect(report.qt.clears.map(row => row.phase)).toContain('logout');
    expect(report.qt.clears.map(row => row.phase)).toContain('unconnected-transport-switch');
    for (const row of report.qt.clears) {
      expect(row.skillsState).toBe('unknown');
      expect(row.skillsAvailable).toBe(false);
      expect(row.visibleRows).toEqual([]);
    }
    // Keep actual sanitized native rows available to the parent proof receipt, not only assertions.
    console.log(line);
  } finally {
    await rm(home, {recursive:true, force:true});
  }
}, 30000);
