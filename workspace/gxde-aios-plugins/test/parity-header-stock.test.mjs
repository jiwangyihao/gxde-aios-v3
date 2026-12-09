import {test, expect} from 'bun:test';
import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {isAbsolute, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {contextProofOutput} from './context-proof.ts';

// Parent builds the narrow Qt target first. No product build or fixture fallback
// is launched here. Credentials/authentication never enter environment or argv.
// GXDE_PARITY_HEADER_QT=/absolute/parity_header_stock \
// GXDE_PARITY_HEADER_EVIDENCE=/private/evidence/header-stock.json \
//   bun test ./test/parity-header-stock.test.mjs
// The evidence destination is optional, exclusive-create, and contains only the
// host actor's allowlisted report. The fresh synthetic profile is always removed.
const binary = process.env.GXDE_PARITY_HEADER_QT;
const nativeTest = binary ? test : test.skip;
nativeTest('actual ChatHeaderData follows native usage and explicitly queried balance without account inference', async () => {
  expect(typeof binary === 'string' && isAbsolute(binary)).toBe(true);
  const qml = fileURLToPath(new URL('../../gxde-aios-desktop/qml/ChatHeaderData.qml', import.meta.url));
  const evidence = process.env.GXDE_PARITY_HEADER_EVIDENCE;
  if (evidence !== undefined) expect(isAbsolute(evidence)).toBe(true);
  const home = await mkdtemp(join(tmpdir(), 'gxde-header-stock-'));
  try {
    const prefix = 'GXDE_HEADER_STOCK_PROOF ';
    const line = await contextProofOutput(new URL('./parity-header-stock-host.mjs', import.meta.url),
      home, prefix, [resolve(binary), qml]);
    const report = JSON.parse(line.slice(prefix.length));
    expect(report.status).toBe('passed');
    expect(report.passiveHeaderBalanceCalls).toBe(0);
    expect(report.passivePanelBalanceCalls).toBe(0);
    expect(report.explicitQueries).toBe(2);
    expect(report.modelCalls).toBe(2);
    expect(report.blockedNetwork).toBe(0);
    expect(report.observations.context.context.contextText).toBe('12.5%');
    expect(report.observations.undeclared.context.contextText).toBe('—%');
    expect(report.observations.positive.balance.balanceText).toBe('12.5 USD');
    expect(report.observations.zero.balance.balanceText).toBe('0 CNY');
    expect(report.observations.changed.balance.balanceText).toBe('—');
    expect(report.observations.unset.balance.balanceText).toBe('—');
    expect(report.officialCredentialConfigured).toBe(false);
    expect(report.inferredModelAccount).toBe(false);
    expect(report.qtExit).toEqual({code:0, signal:null});
    expect(report.cleanup).toEqual({qt:true, host:true, receiver:true});
    if (evidence) await writeFile(evidence, JSON.stringify(report, null, 2) + '\n', {flag:'wx', mode:0o600});
  } catch (error) {
    const diagnostic = join(home, 'header-safe-failure.json');
    if (evidence && existsSync(diagnostic))
      await writeFile(evidence + '.failure.json', await readFile(diagnostic), {flag:'wx', mode:0o600});
    throw error;
  } finally {
    await rm(home, {recursive:true, force:true});
  }
}, 30000);
