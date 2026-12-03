import { expect, test } from 'bun:test';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('Gemini image and read settle per call, excluding a simultaneous same-provider request for another endpoint', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-f060-'));
  try {
    const home = join(root, 'home'), evidence = process.env.GXDE_F060_EVIDENCE_DIR ? resolve(process.env.GXDE_F060_EVIDENCE_DIR) : join(root, 'evidence');
    await mkdir(home, { mode: 0o700 }); await mkdir(evidence, { recursive: true, mode: 0o700 });
    const out = await testNode(new URL('./gemini-request-ownership-host.mjs', import.meta.url), home, [evidence]);
    const bytes = await readFile(join(evidence, 'observations.json')), digest = (v: Buffer) => createHash('sha256').update(v).digest('hex');
    expect(out).toContain('GXDE_F060_VERIFIED ' + digest(bytes));
    const r = JSON.parse(bytes.toString()), original = await readFile(join(evidence, 'palette.png'));
    expect(digest(original)).toBe(r.image.sha256);
    expect(r.scopes.picture.sessionId).not.toBe(r.scopes.other.sessionId); expect(r.scopes.picture.workspaceId).not.toBe(r.scopes.other.workspaceId);
    expect(new URL(r.baseUrl).origin).toBe(new URL(r.mismatchedSavedBaseUrl).origin); expect(r.baseUrl).not.toBe(r.mismatchedSavedBaseUrl);
    expect(r.initialSavedBaseUrl + '/v1beta').toBe(r.baseUrl);
    expect(r.mismatched.nativeUsage.totalTokens).toBe(98); expect(r.mismatched.accountRows).toBe(0);
    expect(r.responseOrder).toEqual(['different-path', 'image', 'tool-result']);
    const [first, follow] = r.matching.rows;
    expect(first).toMatchObject({ scope: r.scopes.picture, accountId: r.accountId, id: 'native:' + r.matching.assistantSeqs[0],
      usage: { inputTokens: 24, outputTokens: 13, cacheReadTokens: 7, totalTokens: 44 }, reported: null });
    expect(follow).toMatchObject({ scope: r.scopes.picture, accountId: r.accountId, id: 'native:' + r.matching.assistantSeqs[1], reported: null });
    expect(follow.usage).toEqual({}); expect(r.matching.summary.tokens.totalTokens).toEqual({ knownSubtotal: 44, knownRequests: 1, unknownRequests: 1 });
    expect(r.matching.summary.unknownChargeRequests).toBe(2); expect(r.blockedOperations).toBe(0);
    for (const [name, hash] of Object.entries(r.files)) {
      if (typeof hash !== 'string') throw new TypeError('Missing artifact hash');
      expect(digest(await readFile(join(evidence, name)))).toBe(hash);
    }
  } finally { await rm(root, { recursive: true, force: true }); }
}, 30000);
