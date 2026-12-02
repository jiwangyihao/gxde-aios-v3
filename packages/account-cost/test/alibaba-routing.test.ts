import {beforeAll, expect, test} from 'bun:test';
import {execFile} from 'node:child_process';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {delimiter, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

interface Turn {label: string; plan: string; model: string; selected: {provider: string; model: string}; receiptId: number; terminal: string}
interface Proof {
  F065: {result: string}; F066: {result: string}; F067: {result: string}; turns: Turn[];
  isolation: {blockedOperations: number};
  catalog: {initialAccounts: Record<string, {baseUrl: string; models: unknown[]}>; savedAccounts: Record<string, {baseUrl: string; models: unknown[]}>;
    crossAccountSelectionRefused: boolean; duplicateNativeBindingRefused: boolean};
  tokenForeignModel: {rejected: boolean; receiptCountBefore: number; receiptCountAfter: number; otherSessionUnchanged: boolean};
}
let proof: Proof;
beforeAll(async () => {
  const base = process.env.M9_TEST_HOME ?? tmpdir();
  const home = await mkdtemp(join(base, 'p2-alibaba-'));
  const output = process.env.GXDE_P2_EVIDENCE_DIR ? resolve(process.env.GXDE_P2_EVIDENCE_DIR) : undefined;
  const require = createRequire(import.meta.url), manifest = require.resolve('node/package.json');
  const binary = join(dirname(manifest), require(manifest).bin.node);
  const args = [fileURLToPath(new URL('./alibaba-routing-host.mjs', import.meta.url)), ...(output ? [output] : [])];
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
    execFile(binary, args, {cwd: home, env, timeout: 25000, maxBuffer: 8 * 1024 * 1024}, (error, stdout, stderr) =>
      completed.resolve({code: error?.code ?? 0, signal: error?.signal ?? null, stdout, stderr}));
    const result = await completed.promise;
    const prefix = 'GXDE_ALIBABA_ROUTING ';
    const reports = result.stdout.split('\n').filter(line => line.startsWith(prefix));
    const diagnostic = /^GXDE_CONTEXT_CHECK_FAILED [a-zA-Z0-9_-]+$/m.exec(result.stderr)?.[0] ?? 'Native diagnostics withheld';
    if (output) {
      await writeFile(join(output, 'host.diagnostics.json'), JSON.stringify({diagnostic, stdoutBytes: Buffer.byteLength(result.stdout),
        stderrBytes: Buffer.byteLength(result.stderr), rawLogsWithheld: true}, null, 2) + '\n', {mode: 0o600});
      await writeFile(join(output, 'host.exit'), String(result.code) + '\n', {mode: 0o600});
      await writeFile(join(output, 'host-command.json'), JSON.stringify({binary, args, cwd: home, env, startedAt,
        finishedAt: new Date().toISOString(), exitCode: result.code, signal: result.signal,
        profileRemovedAfterRun: true, rerun: 'Create a new empty private HOME; the Bun test does this automatically.'}, null, 2) + '\n', {mode: 0o600});
    }
    expect(result.code, diagnostic).toBe(0);
    expect(reports).toHaveLength(1);
    proof = JSON.parse(reports[0]!.slice(prefix.length));
    expect(proof.isolation.blockedOperations).toBe(0);
    if (output) {
      const raw = JSON.parse(await readFile(join(output, 'receipts.json'), 'utf8'));
      expect(raw.failures).toEqual([]);
      for (const turn of proof.turns) {
        const received = raw.requests.find((r: {id: number}) => r.id === turn.receiptId);
        expect(received.receiver).toBe(turn.plan);
        expect(received.model).toBe(turn.model);
        expect(received.credentialMatched).toBe(true);
        expect(received.cookieAbsent).toBe(true);
        expect(received.markerMatched).toBe(true);
        expect(received.credentialGeneration).toBe(turn.label === 'coding-rotated' ? 2 : 1);
      }
    }
  } finally {await rm(home, {recursive: true, force: true});}
}, 30000);

test('F065: native Coding/Standard selection and rotated credentials reach only their account endpoint', () => {
  expect(proof.F065.result).toBe('pass');
  for (const label of ['coding-shared', 'standard-shared', 'coding-again', 'coding-rotated', 'standard-after-rotation']) {
    const turn = proof.turns.find(t => t.label === label)!;
    expect(turn.terminal).toBe('completed');
    expect(turn.selected).toEqual({provider: 'owned-alibaba-' + turn.plan, model: turn.model});
  }
  expect(proof.catalog.duplicateNativeBindingRefused).toBe(true);
});

test('F066: Standard discovery and selective save retain independent endpoints and model metadata', () => {
  const {initialAccounts: before, savedAccounts: after} = proof.catalog;
  expect(proof.F066.result).toBe('pass');
  expect(after['alibaba-coding']).toEqual(before['alibaba-coding']);
  expect(after['alibaba-token']).toEqual(before['alibaba-token']);
  expect(after['alibaba-standard']!.models).not.toEqual(before['alibaba-standard']!.models);
  expect(new Set(Object.values(after).map(a => a.baseUrl)).size).toBe(3);
  expect(proof.catalog.crossAccountSelectionRefused).toBe(true);
});

test('F067: Token shared/private model switches, foreign-model refusal and separate sessions never cross route', () => {
  expect(proof.F067.result).toBe('pass');
  for (const label of ['token-shared', 'token-own-model', 'token-after-refusal', 'token-after-rotation']) {
    const turn = proof.turns.find(t => t.label === label)!;
    expect(turn.selected).toEqual({provider: 'owned-alibaba-token', model: turn.model});
    expect(turn.terminal).toBe('completed');
  }
  expect(proof.tokenForeignModel.rejected).toBe(true);
  expect(proof.tokenForeignModel.receiptCountAfter).toBe(proof.tokenForeignModel.receiptCountBefore);
  expect(proof.tokenForeignModel.otherSessionUnchanged).toBe(true);
});
