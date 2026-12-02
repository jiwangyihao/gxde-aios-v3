import {expect, test} from 'bun:test';
import {execFile} from 'node:child_process';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {delimiter, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

test('P5: native provider availability, streamed tools, safe catalog adoption, explicit units and no plan fallback', async () => {
  const home = await mkdtemp(join(process.env.M9_TEST_HOME ?? tmpdir(), 'p5-native-'));
  const output = process.env.GXDE_P5_EVIDENCE_DIR ? resolve(process.env.GXDE_P5_EVIDENCE_DIR) : undefined;
  const require = createRequire(import.meta.url), manifest = require.resolve('node/package.json');
  const binary = join(dirname(manifest), require(manifest).bin.node);
  const args = [fileURLToPath(new URL('./p5-host.mjs', import.meta.url)), ...(output ? [output] : [])];
  const env: NodeJS.ProcessEnv = {
    PATH: dirname(binary) + delimiter + process.env.PATH, HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
    DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
    XDG_CONFIG_HOME: join(home, 'config'), XDG_DATA_HOME: join(home, 'data'), XDG_STATE_HOME: join(home, 'state'),
    XDG_CACHE_HOME: join(home, 'cache'), XDG_RUNTIME_DIR: join(home, 'runtime'), TMPDIR: join(home, 'tmp'),
    ...(process.env.SystemRoot ? {SystemRoot: process.env.SystemRoot} : {}),
    OTEL_SDK_DISABLED: 'true', DSH_TELEMETRY_DISABLED: '1', CI: 'true',
  };
  try {
    if (output) await mkdir(output, {recursive: true, mode: 0o700});
    const startedAt = new Date().toISOString();
    const completed = Promise.withResolvers<{code: string | number; signal: string | null; stdout: string; stderr: string}>();
    execFile(binary, args, {cwd: home, env, timeout: 40000, maxBuffer: 8 * 1024 * 1024}, (error, stdout, stderr) =>
      completed.resolve({code: error?.code ?? 0, signal: error?.signal ?? null, stdout, stderr}));
    const result = await completed.promise;
    const prefix = 'GXDE_P5_BATCH ', reports = result.stdout.split('\n').filter(line => line.startsWith(prefix));
    const diagnostic = /^GXDE_CONTEXT_CHECK_FAILED [a-zA-Z0-9_-]+$/m.exec(result.stderr)?.[0] ?? 'Native diagnostics withheld';
    if (output) {
      await writeFile(join(output, 'host-command.json'), JSON.stringify({binary, args, cwd: home, env, startedAt,
        finishedAt: new Date().toISOString(), exitCode: result.code, signal: result.signal, privateProfileRemovedAfterRun: true}, null, 2) + '\n', {mode: 0o600});
      await writeFile(join(output, 'host.exit'), String(result.code) + '\n', {mode: 0o600});
      await writeFile(join(output, 'host.diagnostics.json'), JSON.stringify({diagnostic, stdoutBytes: Buffer.byteLength(result.stdout),
        stderrBytes: Buffer.byteLength(result.stderr), rawLogsWithheld: true}, null, 2) + '\n', {mode: 0o600});
    }
    expect(result.code, diagnostic).toBe(0);
    expect(reports).toHaveLength(1);
    const proof = JSON.parse(reports[0]!.slice(prefix.length));
    expect(Object.keys(proof.rows).sort()).toEqual(['F069', 'F070', 'F071', 'F073', 'F074']);
    expect(proof.runtime.blockedOperations).toBe(0);
    expect(proof.receipts.every((r: {credentialMatched: boolean; cookieAbsent: boolean}) => r.credentialMatched && r.cookieAbsent)).toBe(true);
    expect(proof.rows.F069.disabled.catalog).toEqual([]);
    expect(proof.rows.F069.disabled.selectorRefusal.code).toBe('session/model-unavailable');
    expect(proof.rows.F071.afterEmpty).toEqual(proof.rows.F071.before);
    expect(proof.rows.F071.explicitSavedIds).toEqual(['modelscope-local', 'modelscope-shared']);
    expect(proof.rows.F071.explicitDeletedIds).toEqual([]);
    expect(proof.rows.F071.alreadyEmptyRefreshAccepted).toBe(true);
    expect(proof.rows.F070.cases).toHaveLength(2);
    for (const row of proof.rows.F070.cases) {
      expect(row.receipts).toHaveLength(2);
      expect(row.nativeObservations.outcome.returnedLineNumbers).toEqual([2]);
      expect(row.nativeEvents.end.reason).toBe('completed');
    }
    expect(proof.rows.F073.nativeMoney.providerMoneyPropagated).toBe(false);
    expect(proof.rows.F073.trustedReceiptComparison.includedInNativeTotals).toBe(false);
    expect(proof.rows.F074.counts.refusalTokenHTTP).toBe(1);
    expect(proof.rows.F074.counts.refusalStandardHTTP).toBe(0);
    expect(proof.rows.F074.unsupportedModel.newHTTP).toBe(0);
  } finally {await rm(home, {recursive: true, force: true});}
}, 45000);
