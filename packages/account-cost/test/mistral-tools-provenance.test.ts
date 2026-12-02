import {expect, test} from 'bun:test';
import {execFile} from 'node:child_process';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {delimiter, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

test('F064 extension: native Mistral read-tool stream preserves in-flight price source and never invents a bill', async () => {
  const home = await mkdtemp(join(process.env.M9_TEST_HOME ?? tmpdir(), 'f064-tools-price-'));
  const output = process.env.GXDE_F064_EXTENSION_EVIDENCE_DIR ? resolve(process.env.GXDE_F064_EXTENSION_EVIDENCE_DIR) : undefined;
  const require = createRequire(import.meta.url), manifest = require.resolve('node/package.json');
  const binary = join(dirname(manifest), require(manifest).bin.node);
  const args = [fileURLToPath(new URL('./mistral-tools-provenance-host.mjs', import.meta.url)), ...(output ? [output] : [])];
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
    execFile(binary, args, {cwd: home, env, timeout: 30000, maxBuffer: 8 * 1024 * 1024}, (error, stdout, stderr) =>
      completed.resolve({code: error?.code ?? 0, signal: error?.signal ?? null, stdout, stderr}));
    const result = await completed.promise;
    const prefix = 'GXDE_F064_TOOLS_PRICE ', reports = result.stdout.split('\n').filter(line => line.startsWith(prefix));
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
    expect(proof.tool.modelRequests).toBe(2);
    expect(proof.tool.executions).toBe(1);
    expect(proof.tool.observedReads).toBe(1);
    expect(proof.tool.returnedLineNumbers).toEqual([2]);
    expect(proof.tool.utf8SplitAcrossWrites).toBe(true);
    expect(proof.tool.nativeToolResultMatched).toBe(true);
    expect(proof.tool.secondRequestResultMatched).toBe(true);
    expect(proof.tool.terminal).toBe('completed');
    expect(proof.sourceEdit.afterNativeArgumentFragments).toBe(1);
    expect(proof.sourceEdit.toolExecutionsBeforeEdit).toBe(0);
    expect(proof.sourceEdit.settlementsBeforeEdit).toBe(0);
    expect(proof.price.records[0].estimate.catalogUnavailable).toBe('non-catalog-endpoint');
    expect(proof.price.records[0].estimate.amount).toBeNull();
    expect(proof.price.records[1].estimate.source).toBe(proof.sourceEdit.newPricing.source);
    expect(proof.price.records[1].estimate.currency).toBe('EUR');
    expect(proof.price.records.map((r: {reported: unknown}) => r.reported)).toEqual([null, null]);
    expect(proof.price.actualBilling).toEqual({status: 'unsupported', reason: 'unsupported-source', networkRequests: 0, verified: false});
    expect(proof.isolation.blockedOperations).toBe(0);
  } finally {await rm(home, {recursive: true, force: true});}
}, 35000);
