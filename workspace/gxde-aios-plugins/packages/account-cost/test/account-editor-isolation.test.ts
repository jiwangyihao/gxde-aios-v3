import { expect, test } from 'bun:test';
import { createHash } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('editing or deleting B invalidates its unsent calls, not the equal-label account A or its session', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-f059-editor-'));
  const evidence = process.env.GXDE_F059_EVIDENCE_DIR ? resolve(process.env.GXDE_F059_EVIDENCE_DIR) : join(root, 'evidence');
  try {
    const home = join(root, 'home'); await mkdir(home, { mode: 0o700 }); await mkdir(evidence, { recursive: true, mode: 0o700 });
    const info = await lstat(evidence); expect(info.isDirectory() && !info.isSymbolicLink() && (info.mode & 0o077) === 0).toBe(true);
    const output = await testNode(new URL('./account-editor-isolation-host.mjs', import.meta.url), home, [evidence]);
    const bytes = await readFile(join(evidence, 'account-editor.json'));
    const sha = (body: Buffer) => createHash('sha256').update(body).digest('hex');
    expect(output).toContain('GXDE_F059_EDITOR ' + sha(bytes));
    const { receipts, refused, stored, accounts, scopes, sessions, artifacts, blocked } = JSON.parse(bytes.toString());
    expect(blocked).toBe(0);
    expect(accounts.a.name).toBe(accounts.b.name); expect(accounts.b.id).toBe(accounts.edited.id);
    expect(new Set([accounts.a.baseUrl, accounts.b.baseUrl, accounts.edited.baseUrl]).size).toBe(3);
    expect(new Set([accounts.a.credentialRef, accounts.b.credentialRef, accounts.edited.credentialRef]).size).toBe(3);
    expect([stored.baseline.order, stored.edited.order, stored.deleted.order, stored.final.order]).toEqual([['b', 'a'], ['b', 'a'], ['a'], ['a']]);
    expect(receipts).toEqual([
      ['old', 'b-before'], ['a', 'a-prepared'], ['a', 'a-after-edit'], ['edited', 'b-after-edit'], ['a', 'a-after-delete'],
    ].map(([receiver, label]) => expect.objectContaining({ receiver, label, authorized: true })));
    for (const [name, count] of [['afterCredential', 1], ['afterEdit', 1], ['afterDelete', 4]] as const) {
      expect(refused[name]).toEqual({ kind: 'error', code: 'INVALID_PREPARED_CALL', receiptsBefore: count, receiptsAfter: count });
    }
    for (const label of ['a-after-edit', 'a-after-delete']) expect(sessions[label].sessionId).toBe(scopes.a.sessionId);
    for (const label of ['b-before', 'b-after-edit']) expect(sessions[label].sessionId).toBe(scopes.b.sessionId);
    const before = JSON.parse(await readFile(join(evidence, stored.baseline.file), 'utf8'));
    const survivingRoutes = before.routes.filter(({ accountId }: { accountId: string }) => accountId === 'a');
    expect(survivingRoutes).toHaveLength(1);
    for (const stage of ['edited', 'deleted', 'final']) {
      const disk = JSON.parse(await readFile(join(evidence, stored[stage].file), 'utf8'));
      expect(disk.accounts).toEqual(stage === 'edited' ? [accounts.edited, accounts.a] : [accounts.a]);
      expect(disk.routes).toEqual(stage === 'edited' ? before.routes : survivingRoutes);
    }
    for (const [file, hash] of Object.entries(artifacts)) {
      if (typeof hash !== 'string') throw new TypeError(`Missing digest for ${file}`);
      expect(sha(await readFile(join(evidence, file)))).toBe(hash);
    }
  } finally { await rm(root, { recursive: true, force: true }); }
}, 30000);
