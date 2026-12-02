import { afterEach, beforeEach, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as portal from '../src/index.js';
import { digest } from '../src/storage.js';

const fixture = JSON.parse(readFileSync(new URL('../fixtures/staging-native.json', import.meta.url), 'utf8')) as {
  binaries: { base64: string }[];
  native: { image: { type: 'image'; mediaType: string; data: string; name: string } };
  legacy: { items: { text: string }[] };
};
const imageBytes = Buffer.from(fixture.native.image.data, 'base64');
const binary = (index: number) => Buffer.from(fixture.binaries[index].base64, 'base64');
const text = fixture.legacy.items[1].text;
const scope: portal.PortalScope = { hostId: 'recovery-host', workspaceId: 'workspace', sessionId: 'session' };
const otherScope = { ...scope, sessionId: 'other-session' };
const disposers: (() => Promise<void>)[] = [];
let directory: string;
let root: string;

beforeEach(() => {
  directory = mkdtempSync(join(tmpdir(), 'gxde-portal-recovery-'));
  root = join(directory, 'portal', 'hosts', digest(scope.hostId));
});
afterEach(async () => {
  for (const dispose of disposers.splice(0).reverse()) await dispose();
  rmSync(directory, { recursive: true, force: true });
});

async function boot() {
  const ctx = new Context();
  const fiber = await ctx.plugin(portal, { dataDir: join(directory, 'portal'), hostId: scope.hostId });
  disposers.push(() => fiber.dispose());
  const service = ctx.get('gxdePortal');
  if (!service) throw new Error('Cordis did not publish the portal service');
  return { fiber, service };
}

function expectPortalError(operation: () => unknown, code: portal.PortalError['code']) {
  try { operation(); } catch (error) {
    expect(error).toBeInstanceOf(portal.PortalError);
    expect(error).toMatchObject({ code });
    return;
  }
  throw new Error('Expected PortalError: ' + code);
}

const sameSizeCorruption = Buffer.from(imageBytes);
sameSizeCorruption[0] ^= 0xff;
for (const [damage, storedBytes, code] of [
  ['missing', undefined, 'missing'],
  ['truncated', imageBytes.subarray(0, imageBytes.length - 1), 'corrupt'],
  ['same-size corrupted', sameSizeCorruption, 'corrupt'],
] as const) {
  test(damage + ' CAS original survives restart as an unreadable entry without blocking other items', async () => {
    const { fiber, service } = await boot();
    const sourcePath = join(directory, fixture.native.image.name);
    writeFileSync(sourcePath, imageBytes);
    const affected = await service.stageFile(scope, { path: sourcePath, kind: 'image', mediaType: fixture.native.image.mediaType }, 0);
    await service.update(scope, affected.item.id, { pinned: true, checked: true }, affected.snapshot.revision);
    const healthy = await service.stage(scope, { kind: 'file', name: 'healthy.bin', mediaType: 'application/octet-stream', bytes: binary(0) }, 2);
    const textItem = await service.stage(scope, { kind: 'text', text, name: 'kept text' }, healthy.snapshot.revision);
    const other = await service.stage(otherScope, { kind: 'text', text, name: 'other text' }, 0);
    const before = service.snapshot(scope);
    const indexPath = join(root, 'index.json');
    const indexBytes = readFileSync(indexPath);
    const blobPath = join(root, 'blobs', affected.item.blob!.sha256);
    await fiber.dispose();
    // Damage only the saved original while no writer is open. The selected source
    // remains intact: returning even those original source bytes would be a fallback.
    if (storedBytes) writeFileSync(blobPath, storedBytes); else rmSync(blobPath);

    const { fiber: recoveredFiber, service: recovered } = await boot();
    expect(recovered.snapshot(scope)).toEqual(before);
    expect(recovered.snapshot(otherScope)).toEqual(other.snapshot);
    expect(recovered.readBytes(scope, healthy.item.id)).toEqual(binary(0));
    expectPortalError(() => recovered.readBytes(scope, affected.item.id), code);
    expectPortalError(() => recovered.projectDraft(scope, {
      itemIds: [textItem.item.id, affected.item.id], expectedRevision: before.revision,
    }), code);
    expect(recovered.projectDraft(scope, { itemIds: [textItem.item.id], expectedRevision: before.revision })).toEqual({
      scope, revision: before.revision, status: 'ready', content: [{ type: 'text', text }],
    });
    expect(recovered.snapshot(scope)).toEqual(before);
    expect(readFileSync(indexPath)).toEqual(indexBytes);
    expect(readFileSync(sourcePath)).toEqual(imageBytes);
    if (storedBytes) expect(readFileSync(blobPath)).toEqual(storedBytes);
    else expect(existsSync(blobPath)).toBe(false);

    const added = await recovered.stage(scope, { kind: 'file', name: 'new.bin', mediaType: 'application/octet-stream', bytes: binary(1) }, before.revision);
    expect(added.snapshot).toEqual({ scope, revision: before.revision + 1, items: [added.item, ...before.items] });
    expect(recovered.snapshot(otherScope)).toEqual(other.snapshot);
    await recoveredFiber.dispose();

    // A later successful commit must also retain the unreadable entry on disk.
    const { service: reopened } = await boot();
    expect(reopened.snapshot(scope)).toEqual(added.snapshot);
    expectPortalError(() => reopened.readBytes(scope, affected.item.id), code);
    expect(reopened.readBytes(scope, added.item.id)).toEqual(binary(1));
    await expect(reopened.remove(scope, [affected.item.id], before.revision)).rejects.toMatchObject({ code: 'revision' });
    expect(reopened.snapshot(scope)).toEqual(added.snapshot);
    const removed = await reopened.remove(scope, [affected.item.id], added.snapshot.revision);
    expect(removed).toEqual({
      scope, revision: added.snapshot.revision + 1,
      items: added.snapshot.items.filter((item) => item.id !== affected.item.id),
    });
    expect(existsSync(blobPath)).toBe(false);
    expect(reopened.readBytes(scope, healthy.item.id)).toEqual(binary(0));
    expect(reopened.readBytes(scope, added.item.id)).toEqual(binary(1));
    expect(reopened.snapshot(otherScope)).toEqual(other.snapshot);
    expect(readFileSync(sourcePath)).toEqual(imageBytes);
  });
}

test('a disappeared source path does not make an intact saved original missing after restart', async () => {
  const { fiber, service } = await boot();
  const sourcePath = join(directory, fixture.native.image.name);
  writeFileSync(sourcePath, imageBytes);
  const image = await service.stageFile(scope, { path: sourcePath, kind: 'image', mediaType: fixture.native.image.mediaType }, 0);
  const textItem = await service.stage(scope, { kind: 'text', text, name: 'kept text' }, image.snapshot.revision);
  const before = service.snapshot(scope);
  const indexPath = join(root, 'index.json');
  const indexBytes = readFileSync(indexPath);
  const blobPath = join(root, 'blobs', image.item.blob!.sha256);
  await fiber.dispose();
  rmSync(sourcePath);

  const { service: recovered } = await boot();
  expect(recovered.snapshot(scope)).toEqual(before);
  expect(recovered.readBytes(scope, image.item.id)).toEqual(imageBytes);
  expect(recovered.projectDraft(scope, { itemIds: [textItem.item.id, image.item.id], expectedRevision: before.revision })).toEqual({
    scope, revision: before.revision, status: 'ready', content: [{ type: 'text', text }, fixture.native.image],
  });
  expect(recovered.snapshot(scope)).toEqual(before);
  expect(readFileSync(indexPath)).toEqual(indexBytes);
  expect(readFileSync(blobPath)).toEqual(imageBytes);
  expect(existsSync(sourcePath)).toBe(false);
});

for (const [damage, raw] of [['malformed JSON', '{'], ['invalid index structure', '{"version":2}']] as const) {
  test(damage + ' remains fatal without rewriting the index or collecting blobs', async () => {
    const { fiber, service } = await boot();
    const staged = await service.stage(scope, { kind: 'file', name: 'original.bin', mediaType: 'application/octet-stream', bytes: binary(0) }, 0);
    const indexPath = join(root, 'index.json');
    const indexBytes = readFileSync(indexPath);
    const blobPath = join(root, 'blobs', staged.item.blob!.sha256);
    await fiber.dispose();
    const orphanPath = join(root, 'blobs', digest(binary(1)));
    writeFileSync(orphanPath, binary(1));
    writeFileSync(indexPath, raw);

    const reopen = () => new portal.PortalService({ dataDir: join(directory, 'portal'), hostId: scope.hostId });
    if (damage === 'malformed JSON') expect(reopen).toThrow(SyntaxError);
    else expectPortalError(reopen, 'corrupt');
    expect(readFileSync(indexPath, 'utf8')).toBe(raw);
    expect(readFileSync(blobPath)).toEqual(binary(0));
    expect(readFileSync(orphanPath)).toEqual(binary(1));

    // Restore the test-damaged index explicitly; the failed constructor must have
    // released its writer lock rather than making the recoverable store stay busy.
    writeFileSync(indexPath, indexBytes);
    const { service: recovered } = await boot();
    expect(recovered.snapshot(scope)).toEqual(staged.snapshot);
    expect(recovered.readBytes(scope, staged.item.id)).toEqual(binary(0));
    expect(existsSync(orphanPath)).toBe(false);
  });
}
