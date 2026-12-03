import { expect, test } from 'bun:test';
import { createHash } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

const sha256 = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');

test('owned receipt routes settle actual SSE charges once across accounts, attempts, and a cold real host', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-f082-reported-'));
  const home = join(root, 'home');
  // testNode intentionally does not inherit arbitrary environment variables. Only the private path is passed as an argument.
  const evidence = process.env.GXDE_F082_EVIDENCE_DIR ? resolve(process.env.GXDE_F082_EVIDENCE_DIR) : join(root, 'evidence');
  try {
    await mkdir(home, { mode: 0o700 });
    await mkdir(evidence, { recursive: true, mode: 0o700 });
    const directory = await lstat(evidence);
    expect(directory.isDirectory() && !directory.isSymbolicLink()).toBe(true);
    expect(directory.mode & 0o077).toBe(0);
    expect(directory.uid).toBe(process.getuid!());
    const script = new URL('./reported-provider-host.mjs', import.meta.url);
    const liveOutput = await testNode(script, home, ['live', evidence]);
    expect(liveOutput).toContain('GXDE_F082_REPORTED_PROVIDER_LIVE_VERIFIED');
    // One writer per Store: the first isolated Node process must exit before the fresh plugin opens it.
    const coldOutput = await testNode(script, home, ['cold', evidence]);
    expect(coldOutput).toContain('GXDE_F082_REPORTED_PROVIDER_COLD_VERIFIED');
    const liveBytes = await readFile(join(evidence, 'reported-provider-live.json'));
    const coldBytes = await readFile(join(evidence, 'reported-provider-cold.json'));
    const live = JSON.parse(liveBytes.toString()), cold = JSON.parse(coldBytes.toString());
    expect(cold.pid).not.toBe(live.pid);
    expect(cold.receiversStarted).toBe(0);
    expect(live.blockedOperations).toBe(0); expect(cold.blockedOperations).toBe(0);
    expect(cold.scopes).toEqual(live.scopes);
    expect(cold.before).toEqual(cold.after);
    expect(cold.before.sha256).toBe(live.store.sha256);
    expect(live.completionOrder).toEqual(['positive', 'zero', 'missing-cost', 'invalid-currency', 'missing-currency']);
    expect(live.overlappingRequests).toEqual(['zero', 'positive']);
    expect(live.accounts[0].name).toBe(live.accounts[1].name);
    expect(live.accounts[0].models[0].id).toBe(live.accounts[1].models[0].id);
    expect(live.accounts[0].models[0].name).toBe(live.accounts[1].models[0].name);
    expect(live.accounts[0].baseUrl).not.toBe(live.accounts[1].baseUrl);
    expect(live.accounts[0].credentialRef).not.toBe(live.accounts[1].credentialRef);
    expect(live.accounts[0].models[0].pricing).not.toEqual(live.accounts[1].models[0].pricing);
    expect(live.cases.zero.record.reported).toEqual({ amount: 0, currency: 'USD' });
    expect(live.cases.zero.record.estimate.amount).toBeGreaterThan(0);
    expect(live.cases.zero.charged).toEqual({ source: 'reported', amount: 0, currency: 'USD' });
    expect(live.cases.positive.record.reported).toEqual({ amount: 0.125, currency: 'EUR' });
    expect(live.cases.positive.charged).toEqual({ source: 'reported', amount: 0.125, currency: 'EUR' });
    expect(live.cases['missing-cost'].record.reported).toBeNull();
    expect(live.cases['missing-cost'].charged.source).toBe('estimated');
    expect(live.cases['missing-cost'].charged.currency).toBe('GBP');
    expect(live.cases['invalid-currency'].record.reported).toEqual({ amount: 0.5, currency: null });
    expect(live.cases['missing-currency'].record.reported).toEqual({ amount: 0.25, currency: null });
    expect(live.readback.a.summary.reported).toEqual({ USD: { amount: 0, requests: 1 } });
    expect(live.readback.b.summary.reported).toEqual({ EUR: { amount: 0.125, requests: 1 } });
    expect(live.readback.a.summary.charged.USD).toMatchObject({ reportedRequests: 1, estimatedRequests: 2 });
    expect(live.readback.a.summary.charged.USD.amount).toBeCloseTo(0.0234, 12);
    expect(live.readback.b.summary.charged.EUR).toEqual({ amount: 0.125, reportedRequests: 1, estimatedRequests: 0 });
    expect(live.readback.b.summary.charged.GBP.amount).toBeCloseTo(0.0243, 12);
    for (const account of ['a', 'b']) {
      expect(cold.readback[account].rows).toEqual(live.readback[account].rows);
      expect(cold.readback[account].summary).toEqual(live.readback[account].summary);
    }
    const storeLive = await readFile(join(evidence, 'reported-provider-store-live.json'));
    const storeCold = await readFile(join(evidence, 'reported-provider-store-cold.json'));
    expect(storeCold.equals(storeLive)).toBe(true);
    const stored = JSON.parse(storeCold.toString());
    expect(stored.requests).toEqual(live.storedRequests);
    expect(stored.requests).toHaveLength(5);
    const artifactIndex = { ...live.artifacts, ...cold.artifacts,
      'reported-provider-live.json': { sha256: sha256(liveBytes), bytes: liveBytes.length },
      'reported-provider-cold.json': { sha256: sha256(coldBytes), bytes: coldBytes.length } };
    for (const [name, expected] of Object.entries(artifactIndex) as [string, { sha256: string; bytes: number }][]) {
      expect(name).toMatch(/^[a-z0-9.-]+$/);
      const path = join(evidence, name), raw = await readFile(path), info = await lstat(path);
      expect(info.isFile() && !info.isSymbolicLink()).toBe(true); expect(info.mode & 0o777).toBe(0o600);
      expect(raw.length).toBe(expected.bytes); expect(sha256(raw)).toBe(expected.sha256);
    }
    for (const label of ['zero', 'positive', 'missing-cost', 'invalid-currency', 'missing-currency']) {
      const result = live.cases[label], request = JSON.parse(await readFile(join(evidence, label + '.request.json'), 'utf8'));
      const response = await readFile(join(evidence, label + '.response.sse'), 'utf8');
      const chunks = response.split('\n\n').filter(line => line.startsWith('data: ') && line !== 'data: [DONE]').map(line => JSON.parse(line.slice(6)));
      const usageOnly = chunks.filter(chunk => chunk.usage !== undefined);
      expect(usageOnly).toHaveLength(1); expect(usageOnly[0].choices).toEqual([]);
      expect(usageOnly[0].usage).toEqual(result.request.usage);
      expect(chunks.every(chunk => chunk.id === live.repeatedResponseId)).toBe(true);
      expect(chunks.findIndex(chunk => chunk.choices[0]?.finish_reason === 'stop')).toBeLessThan(chunks.indexOf(usageOnly[0]));
      expect(JSON.stringify(request.messages)).toContain(result.identity.marker);
      expect(result.record.scope).toEqual(result.identity.scope);
      expect(result.record.native.seq).toBe(result.completionSeq);
      expect(result.record.native.provider).toBe(result.request.provider);
      expect(result.request.authenticated).toBe(true);
    }
    const missing = await readFile(join(evidence, 'missing-cost.response.sse'), 'utf8');
    expect(missing).toContain('Quoted USD 900.50');
    expect(live.cases['missing-cost'].request.usage.cost).toBeUndefined();
    await writeFile(join(evidence, 'reported-provider.json'), JSON.stringify({ schema: 1,
      proof: 'owned-openai-chat-completions-native-request-charge', live, cold, artifacts: artifactIndex,
      scope: 'Two owned loopback accounts; production AccountCost opt-in routes, native sessions and persisted Store; no commercial billing claim.' }, null, 2) + '\n',
    { mode: 0o600, flag: 'wx' });
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}, 45000);
