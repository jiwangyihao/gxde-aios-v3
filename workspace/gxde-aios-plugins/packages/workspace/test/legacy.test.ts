import { test, expect } from 'bun:test';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { LegacyArchive } from '../src/legacy.js';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { testNode } from '../../../test/isolated-node.js';
const sample = new URL('../fixtures/chat.json', import.meta.url);
test('lossless, concurrent, reversible v1 import; repeated IDs are scoped, never executed', async () => {
  const root = await mkdtemp(join(tmpdir(),'gxde-chat-'));
  try {
    const original = await readFile(sample), source = join(root,'chat.json'); await writeFile(source,original);
    const id = resolveHostId(undefined,root); expect(resolveHostId(undefined,root)).toBe(id);
    const archive = new LegacyArchive(root,id), other = new LegacyArchive(root,'another-host');
    const [a,b] = await Promise.all([archive.importFile(source),archive.importFile(source)]);
    expect(a.conversations).toBe(2); expect(a.id).toBe(b.id); expect(a.added).not.toBe(b.added);
    const reopened = new LegacyArchive(root,id);
    expect(await reopened.list()).toEqual([a.id]); expect(await other.list()).toEqual([]);
    expect(await reopened.read(a.id)).toEqual(JSON.parse(original.toString()));
    await expect(other.read(a.id)).rejects.toThrow();
    await reopened.forget(a.id); expect(await reopened.list()).toEqual([]); expect(await readFile(source)).toEqual(original);
    for (const bad of ['{"version":2,"conversations":[]}','{"workspaces":[{"path":"/tmp","sessions":[{}]}]}','{']) {
      await writeFile(source,bad); await expect(archive.importFile(source)).rejects.toThrow();
      expect(await readFile(source,'utf8')).toBe(bad); expect(await reopened.list()).toEqual([]);
    }
  } finally { await rm(root,{recursive:true,force:true}); }
});

test('local CLI import/show/forget does not touch the source or require a live host', async () => {
  const root = await mkdtemp(join(tmpdir(),'gxde-archive-cli-'));
  try {
    const original = await readFile(sample,'utf8'), source=join(root,'chat.json'); await writeFile(source,original);
    const run = (...args:string[]) => testNode(new URL('../chat-history.mjs',import.meta.url),root,args);
    const { id } = JSON.parse(await run('import',source));
    expect(JSON.parse(await run('list'))).toEqual([id]);
    expect(JSON.parse(await run('show',id))).toEqual(JSON.parse(original));
    await run('forget',id);
    expect(JSON.parse(await run('list'))).toEqual([]);expect(await readFile(source,'utf8')).toBe(original);
    await expect(run('show','../chat.json')).rejects.toThrow('Invalid archive digest');
  } finally { await rm(root,{recursive:true,force:true}); }
});
