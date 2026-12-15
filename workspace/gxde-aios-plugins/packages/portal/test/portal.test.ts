import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as portal from '../src/index.js';
import type { DshPromptContent, PortalConfig, PortalScope, StageInput } from '../src/index.js';

interface Fixture {
  sources: { see: string; dsh: string };
  binaries: { base64: string; sha256: string }[];
  opaqueImage: { name: string; hex: string };
  native: { image: { type: 'image'; mediaType: string; data: string; name: string }; file: { type: 'file'; receiptId: string } };
  legacy: { version: number; items: { type: number; id: string; uri: string; text: string; name: string; checked: boolean; pinned: boolean; createdAt: number }[] };
}
// Fixtures cite See's actual numeric enum, staging.json writer and DSH's native prompt serialization.
const fixture = JSON.parse(readFileSync(new URL('../fixtures/staging-native.json', import.meta.url), 'utf8')) as Fixture;
const binary = (index: number) => Buffer.from(fixture.binaries[index].base64, 'base64');
const scope: PortalScope = { hostId: 'desktop-a', workspaceId: 'workspace-a', sessionId: 'session-a' };
let directory: string;
let disposers: (() => Promise<void>)[];

beforeEach(() => { directory = mkdtempSync(join(tmpdir(), 'gxde-portal-test-')); disposers = []; });
afterEach(async () => {
  for (const dispose of disposers.reverse()) await dispose();
  rmSync(directory, { recursive: true, force: true });
});

async function boot(config: PortalConfig = {}) {
  const ctx = new Context();
  const fiber = await ctx.plugin(portal, { dataDir: join(directory, 'portal'), hostId: scope.hostId, ...config });
  disposers.push(() => fiber.dispose());
  const service = ctx.get('gxdePortal');
  if (!service) throw new Error('Cordis did not publish the portal service');
  return { ctx, fiber, service };
}

function imageInput(name = fixture.native.image.name) {
  return { kind: 'image' as const, name, mediaType: fixture.native.image.mediaType, bytes: Buffer.from(fixture.native.image.data, 'base64') };
}

describe('real Cordis portal staging', () => {
  test('round-trips distinct binary files with identical names, original images and exact text through restart', async () => {
    const { ctx, fiber, service } = await boot();
    const a = join(directory, 'a'), b = join(directory, 'b');
    mkdirSync(a); mkdirSync(b);
    const pathA = join(a, 'same.bin'), pathB = join(b, 'same.bin');
    writeFileSync(pathA, binary(0)); writeFileSync(pathB, binary(1));
    const first = await service.stageFile(scope, { path: pathA }, 0);
    const second = await service.stageFile(scope, { path: pathB }, 1);
    expect(first.item.name).toBe(second.item.name);
    expect(first.item.blob?.sha256).toBe(fixture.binaries[0].sha256);
    expect(second.item.blob?.sha256).toBe(fixture.binaries[1].sha256);
    expect(first.item.id).not.toBe(second.item.id);
    const image = await service.stage(scope, imageInput(), 2);
    const text = ` \r\n${'中文🙂'.repeat(2400)}\u0000\n `;
    const textItem = await service.stage(scope, { kind: 'text', text }, 3);
    const snapshot = service.snapshot(scope);
    rmSync(pathA); rmSync(pathB);
    await fiber.restart();
    const restarted = ctx.get('gxdePortal')!;
    expect(() => service.snapshot(scope)).toThrow('disposed');
    expect(restarted.snapshot(scope)).toEqual(snapshot);
    expect(restarted.readBytes(scope, first.item.id)).toEqual(binary(0));
    expect(restarted.readBytes(scope, second.item.id)).toEqual(binary(1));
    expect(restarted.readBytes(scope, image.item.id)).toEqual(Buffer.from(fixture.native.image.data, 'base64'));
    const draft = restarted.projectDraft(scope, { itemIds: [textItem.item.id, image.item.id], expectedRevision: 4 });
    expect(draft.status).toBe('ready');
    if (draft.status !== 'ready') throw new Error('Expected inline draft');
    expect(draft.content).toEqual([{ type: 'text', text }, fixture.native.image]);
    expect(restarted.snapshot(scope)).toEqual(snapshot);
  });

  test('owns input bytes and snapshots, keeps CAS dedupe separate from filename identity', async () => {
    const { service } = await boot({ maxStoredBytes: 15 });
    const input = binary(0);
    const pending = service.stage(scope, { kind: 'file', name: 'one.bin', mediaType: 'application/octet-stream', bytes: input }, 0);
    input.fill(0);
    const first = await pending;
    first.item.name = 'changed outside';
    first.snapshot.items[0].pinned = true;
    expect(service.readBytes(scope, first.item.id)).toEqual(binary(0));
    expect(service.snapshot(scope).items[0].name).toBe('one.bin');
    expect(service.snapshot(scope).items[0].pinned).toBe(false);
    // Two names preserve their metadata, but one physical blob fits the 15-byte host quota.
    const anotherName = await service.stage(scope, { kind: 'file', name: 'two.bin', mediaType: 'application/octet-stream', bytes: binary(0) }, 1);
    expect(anotherName.item.id).not.toBe(first.item.id);
    expect(anotherName.item.blob).toEqual(first.item.blob);
    const duplicate = await service.stage(scope, { kind: 'file', name: 'one.bin', mediaType: 'application/octet-stream', bytes: binary(0) }, 2);
    expect(duplicate.deduplicated).toBe(true);
    expect(duplicate.snapshot.items.map((item) => item.id)).toEqual([first.item.id, anotherName.item.id]);
    await expect(service.stage(scope, { kind: 'file', name: 'one.bin', mediaType: 'application/octet-stream', bytes: binary(1) }, 3)).rejects.toMatchObject({ code: 'limit' });
    expect(service.snapshot(scope).revision).toBe(3);
    await service.remove(scope, [first.item.id], 3);
    expect(service.readBytes(scope, anotherName.item.id)).toEqual(binary(0));
  });

  test('stages an owned atomic batch in first-input order with only this request in its receipt', async () => {
    const { ctx, fiber, service } = await boot();
    const original = { kind: 'text' as const, text: 'Pinned duplicate' };
    const first = await service.stage(scope, original, 0);
    await service.update(scope, first.item.id, { pinned: true, checked: true }, 1);
    const control = await service.stage(scope, { kind: 'text', text: 'Unselected control' }, 2);
    const bytes = binary(0);
    const file = { kind: 'file' as const, name: 'batch.bin', mediaType: 'application/octet-stream', bytes };
    const pending = service.stageBatch(scope, [original, file, original, { kind: 'text', text: 'Last input' }, file], 3);
    bytes.fill(0);
    original.text = 'Changed after admission';
    const result = await pending;
    expect(result.snapshot.revision).toBe(4);
    expect(result.snapshot.items.map(item => item.name)).toEqual(['Pinned duplicate', 'batch.bin', 'Last input', 'Unselected control']);
    expect(result.itemIds).toEqual(result.snapshot.items.slice(0, 3).map(item => item.id));
    expect(result.itemIds[0]).toBe(first.item.id);
    expect(result.itemIds).not.toContain(control.item.id);
    expect(result.snapshot.items[0]).toMatchObject({ pinned: true, checked: true, createdAt: first.item.createdAt });
    expect(result.snapshot.items[3]).toEqual(control.item);
    expect(service.readBytes(scope, result.itemIds[1])).toEqual(binary(0));
    await fiber.restart();
    const reopened = ctx.get('gxdePortal')!;
    expect(reopened.snapshot(scope)).toEqual(result.snapshot);
    const again = await reopened.stageBatch(scope, [{ kind: 'text', text: 'Last input' }, { ...file, bytes: binary(0) }], 4);
    expect(again.itemIds).toEqual([result.itemIds[2], result.itemIds[1]]);
    expect(again.snapshot.items.map(item => item.id)).toEqual([result.itemIds[2], result.itemIds[1], first.item.id, control.item.id]);
  });

  test('refuses an entire malformed or over-limit batch without publishing an earlier input', async () => {
    const { service } = await boot({ maxItems: 3, maxBlobBytes: 15, maxTextBytes: 8, maxStoredBytes: 20 });
    const baseline = (await service.stage(scope, { kind: 'text', text: 'keep' }, 0)).snapshot;
    const file = { kind: 'file' as const, name: 'new.bin', mediaType: 'application/octet-stream', bytes: binary(0) };
    const cases: { inputs: unknown; code: string }[] = [
      { inputs: [], code: 'invalid' },
      { inputs: null, code: 'invalid' },
      { inputs: [{ kind: 'text', text: 'first' }, { ...file, bytes: [1, 2] }], code: 'invalid' },
      { inputs: [{ kind: 'text', text: 'first' }, { ...file, mediaType: 'not a mime' }], code: 'invalid' },
      { inputs: [{ kind: 'text', text: 'first' }, { ...file, name: null }], code: 'invalid' },
      { inputs: [{ kind: 'text', text: 'first', sourcePath: '/not-an-input' }], code: 'invalid' },
      { inputs: [{ ...file, bytes: new Uint8Array(16) }], code: 'limit' },
      { inputs: [{ kind: 'text', text: '123456789' }], code: 'limit' },
      { inputs: Array.from({ length: 201 }, () => ({ kind: 'text', text: 'same' })), code: 'limit' },
      { inputs: [file, { kind: 'text', text: '12345678' }], code: 'limit' },
      // Fits the incoming byte bound, but the existing control makes the commit exceed the host quota.
      { inputs: [file, { kind: 'text', text: '12' }], code: 'limit' },
      { inputs: ['a', 'b', 'c'].map(text => ({ kind: 'text', text })), code: 'limit' },
    ];
    for (const { inputs, code } of cases) {
      await expect(service.stageBatch(scope, inputs as StageInput[], 1)).rejects.toMatchObject({ code });
      expect(service.snapshot(scope)).toEqual(baseline);
    }
    await expect(service.stageBatch({ ...scope, hostId: 'not-this-host' }, [file], 1)).rejects.toMatchObject({ code: 'scope' });
    expect(service.snapshot(scope)).toEqual(baseline);
  });

  test('serializes batch receipts, reads and single-item writers with one CAS and cancellation boundary', async () => {
    const { service } = await boot();
    const first = service.stageBatch(scope, [{ kind: 'text', text: 'First' }, imageInput()], 0);
    const captured = service.readSnapshot(scope);
    const competing = service.stage(scope, { kind: 'text', text: 'Stale single writer' }, 0);
    const outcomes = await Promise.allSettled([first, captured, competing]);
    expect(outcomes.map(result => result.status)).toEqual(['fulfilled', 'fulfilled', 'rejected']);
    const result = await first;
    expect(await captured).toEqual(result.snapshot);
    await expect(competing).rejects.toMatchObject({ code: 'revision' });
    const changed = service.update(scope, result.itemIds[0], { pinned: true }, 1);
    const staleBytes = service.readStagedBytes(scope, result.itemIds[1], 1);
    const later = await Promise.allSettled([changed, staleBytes]);
    expect(later.map(value => value.status)).toEqual(['fulfilled', 'rejected']);
    await expect(staleBytes).rejects.toMatchObject({ code: 'revision' });
    const attachment = await service.readStagedBytes(scope, result.itemIds[1], 2);
    expect(attachment.bytes).toEqual(imageInput().bytes);
    expect({ sha256: attachment.sha256, byteLength: attachment.byteLength }).toEqual(result.snapshot.items[1].blob!);
    const controller = new AbortController();
    const cancelled = service.stageBatch(scope, [{ kind: 'text', text: 'Cancelled A' }, { kind: 'text', text: 'Cancelled B' }], 2, controller.signal);
    controller.abort();
    await expect(cancelled).rejects.toMatchObject({ name: 'AbortError' });
    expect(service.snapshot(scope)).toEqual(await changed);
    expect(result.snapshot.items[0].pinned).toBe(false);
  });

  test('isolates host, workspace and session, including delivery tickets and binary reads', async () => {
    const { service } = await boot();
    const otherHost = { ...scope, hostId: 'desktop-b' };
    const { service: secondHost } = await boot({ hostId: otherHost.hostId });
    const item = await service.stage(scope, imageInput(), 0);
    const otherWorkspace = { ...scope, workspaceId: 'workspace-b' };
    const otherSession = { ...scope, sessionId: 'session-b' };
    expect(service.snapshot(otherWorkspace).items).toEqual([]);
    expect(service.snapshot(otherSession).items).toEqual([]);
    expect(secondHost.snapshot(otherHost).items).toEqual([]);
    expect(() => service.snapshot(otherHost)).toThrow(portal.PortalError);
    expect(() => secondHost.readBytes(otherHost, item.item.id)).toThrow(portal.PortalError);
    expect(() => service.readBytes(otherSession, item.item.id)).toThrow(portal.PortalError);
    const scoped = await service.stage(otherWorkspace, imageInput(), 0);
    expect(scoped.item.id).not.toBe(item.item.id);
    const ticket = service.beginDelivery(scope, [item.item.id], 1);
    await expect(service.completeDelivery(otherSession, ticket.deliveryId, 'delivered')).rejects.toMatchObject({ code: 'missing' });
    expect(service.readBytes(scope, item.item.id)).toEqual(imageInput().bytes);
    await service.completeDelivery(scope, ticket.deliveryId, 'cancelled');
    expect(service.snapshot(scope).items.map((entry) => entry.id)).toEqual([item.item.id]);
  });

  test('orders, pins and revisions survive; stale and competing writes cannot consume newer state', async () => {
    const { ctx, fiber, service } = await boot();
    const a = await service.stage(scope, { kind: 'text', text: 'A' }, 0);
    const b = await service.stage(scope, { kind: 'text', text: 'B' }, 1);
    const ordered = await service.reorder(scope, [a.item.id, b.item.id], 2);
    expect(ordered.items.map((entry) => entry.text)).toEqual(['A', 'B']);
    const ticket = service.beginDelivery(scope, [a.item.id], 3);
    await service.update(scope, a.item.id, { pinned: true, checked: true }, 3);
    await expect(service.completeDelivery(scope, ticket.deliveryId, 'delivered')).rejects.toMatchObject({ code: 'revision' });
    await expect(service.remove(scope, [a.item.id], 3)).rejects.toMatchObject({ code: 'revision' });
    await expect(service.reorder(scope, [b.item.id, a.item.id], 3)).rejects.toMatchObject({ code: 'revision' });
    const racing = await Promise.allSettled([
      service.update(scope, b.item.id, { name: 'first writer' }, 4),
      service.update(scope, b.item.id, { name: 'stale writer' }, 4),
    ]);
    expect(racing.map((result) => result.status)).toEqual(['fulfilled', 'rejected']);
    const snapshot = service.snapshot(scope);
    expect(snapshot.items[0]).toMatchObject({ id: a.item.id, pinned: true, checked: true });
    expect(snapshot.items[1].name).toBe('first writer');
    await fiber.restart();
    expect(ctx.get('gxdePortal')!.snapshot(scope)).toEqual(snapshot);
  });

  test('consumes only explicit successful external delivery and keeps pinned, cancelled and unknown items', async () => {
    const { ctx, fiber, service } = await boot();
    const a = await service.stage(scope, { kind: 'text', text: 'unpinned' }, 0);
    const b = await service.stage(scope, { kind: 'text', text: 'pinned' }, 1);
    await service.update(scope, b.item.id, { pinned: true }, 2);
    for (const outcome of ['cancelled', 'failed', 'unknown', 'internal-move'] as const) {
      const ticket = service.beginDelivery(scope, [a.item.id, b.item.id], 3);
      expect((await service.completeDelivery(scope, ticket.deliveryId, outcome)).items.map((entry) => entry.id)).toEqual([b.item.id, a.item.id]);
    }
    const oldTicket = service.beginDelivery(scope, [a.item.id], 3);
    await fiber.restart();
    const restarted = ctx.get('gxdePortal')!;
    await expect(restarted.completeDelivery(scope, oldTicket.deliveryId, 'delivered')).rejects.toMatchObject({ code: 'missing' });
    const fresh = restarted.beginDelivery(scope, [a.item.id, b.item.id], 3);
    expect((await restarted.completeDelivery(scope, fresh.deliveryId, 'delivered')).items.map((entry) => entry.id)).toEqual([b.item.id]);
    await expect(restarted.completeDelivery(scope, fresh.deliveryId, 'delivered')).rejects.toMatchObject({ code: 'missing' });
  });

  test('cancelled bytes and in-flight file staging never publish data or advance the revision', async () => {
    const { service } = await boot();
    const controller = new AbortController();
    const pending = service.stage(scope, imageInput(), 0, controller.signal);
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    const source = join(directory, 'cancel.bin');
    writeFileSync(source, binary(0));
    const fileController = new AbortController();
    const filePending = service.stageFile(scope, { path: source }, 0, fileController.signal);
    queueMicrotask(() => fileController.abort());
    await expect(filePending).rejects.toMatchObject({ name: 'AbortError' });
    expect(service.snapshot(scope)).toEqual({ scope, revision: 0, items: [] });
    expect(readFileSync(source)).toEqual(binary(0));
  });

  test('applies item/text/blob/host limits atomically without evicting pinned content', async () => {
    const { service } = await boot({ maxItems: 1, maxBlobBytes: 15, maxTextBytes: 4, maxStoredBytes: 15 });
    const a = await service.stage(scope, { kind: 'file', name: 'one', mediaType: 'application/octet-stream', bytes: binary(0) }, 0);
    await service.update(scope, a.item.id, { pinned: true }, 1);
    await expect(service.stage(scope, { kind: 'text', text: 'ok' }, 2)).rejects.toMatchObject({ code: 'limit' });
    await expect(service.stage({ ...scope, sessionId: 'b' }, { kind: 'text', text: '12345' }, 0)).rejects.toMatchObject({ code: 'limit' });
    await expect(service.stage({ ...scope, sessionId: 'b' }, { kind: 'file', name: 'big', mediaType: 'application/octet-stream', bytes: new Uint8Array(16) }, 0)).rejects.toMatchObject({ code: 'limit' });
    await expect(service.stage({ ...scope, sessionId: 'b' }, { kind: 'text', text: 'x' }, 0)).rejects.toMatchObject({ code: 'limit' });
    expect(service.snapshot(scope).items).toEqual([{ ...a.item, pinned: true, updatedAt: service.snapshot(scope).items[0].updatedAt }]);
    expect(service.snapshot(scope).revision).toBe(2);
    expect(service.snapshot({ ...scope, sessionId: 'b' }).revision).toBe(0);
  });
});

describe('native draft and content factory boundaries', () => {
  test('unavailable media actions neither appear in the menu nor consume originals', async () => {
    const { service } = await boot();
    const audio = await service.stage(scope, { kind: 'file', name: 'sample.wav', mediaType: 'audio/wav', bytes: binary(0) }, 0);
    const image = await service.stage(scope, imageInput(), 1);
    const before = service.snapshot(scope);
    for (const [id, action] of [[audio.item.id, 'transcribe'], [audio.item.id, 'extract_vocals'], [image.item.id, 'remove_background']] as const) {
      expect(service.actions(scope, id).map(entry => entry.id)).not.toContain(action);
      await expect(service.prepareAction(scope, id, action as portal.FactoryActionId, before.revision)).rejects.toThrow('unavailable');
    }
    expect(service.snapshot(scope)).toEqual(before);
  });

  test('uses native DSH image/file shapes, requires explicit scoped upload receipts and never consumes on preparation', async () => {
    const { service } = await boot();
    const image = await service.stage(scope, imageInput(), 0);
    const file = await service.stage(scope, { kind: 'file', name: 'same.bin', mediaType: 'application/octet-stream', bytes: binary(0) }, 1);
    if (!file.item.blob) throw new Error('Expected a binary file blob');
    const ids = [image.item.id, file.item.id];
    expect(service.projectDraft(scope, { itemIds: ids, expectedRevision: 2, uploadFileIds:[file.item.id] })).toEqual({
      scope, revision: 2, status: 'requires-upload', pendingFiles: [{ itemId: file.item.id, name: 'same.bin', mediaType: 'application/octet-stream', blob: file.item.blob }],
    });
    const receipt = { scope, itemId: file.item.id, sha256: file.item.blob.sha256, receiptId: fixture.native.file.receiptId };
    expect(() => service.projectDraft(scope, { itemIds: ids, expectedRevision: 2, receipts: [{ ...receipt, scope: { ...scope, sessionId: 'another' } }] })).toThrow(portal.PortalError);
    expect(() => service.projectDraft(scope, { itemIds: ids, expectedRevision: 2, receipts: [{ ...receipt, sha256: fixture.binaries[1].sha256 }] })).toThrow(portal.PortalError);
    expect(service.projectDraft(scope, { itemIds: ids, expectedRevision: 2, receipts: [receipt] })).toEqual({
      scope, revision: 2, status: 'ready', content: [fixture.native.image, fixture.native.file] satisfies DshPromptContent[],
    });
    expect(service.snapshot(scope).items.map((entry) => entry.id)).toEqual([file.item.id, image.item.id]);
    expect(service.readBytes(scope, file.item.id)).toEqual(binary(0));
  });

  test('preserves unsupported image bytes as an explicit upload requirement and enforces native image count', async () => {
    const { service } = await boot();
    const svg = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"><text>原始</text></svg>');
    const staged = await service.stage(scope, { kind: 'image', name: 'original.svg', mediaType: 'image/svg+xml', bytes: svg }, 0);
    expect(service.projectDraft(scope, { itemIds: [staged.item.id], expectedRevision: 1 }).status).toBe('requires-upload');
    expect(service.readBytes(scope, staged.item.id)).toEqual(svg);
    const ids: string[] = [];
    for (let i = 0; i < 21; i++) ids.push((await service.stage(scope, imageInput(`${i}.png`), i + 1)).item.id);
    expect(() => service.projectDraft(scope, { itemIds: ids, expectedRevision: 22 })).toThrow('image limits');
  });

  test('prepares structured local/host/composer actions without command execution, text truncation or upload', async () => {
    const { service } = await boot();
    const text = `中文内容 https://example.org/a\n${'字'.repeat(9000)}\n$(touch never-run)`;
    const staged = await service.stage(scope, { kind: 'text', text }, 0);
    const actions = service.actions(scope, staged.item.id).map((entry) => entry.id);
    expect(actions).toContain('translate'); expect(actions).toContain('segment'); expect(actions).not.toContain('open_browser');
    expect(await service.prepareAction(scope, staged.item.id, 'copy', 1)).toEqual({ kind: 'clipboard', text });
    expect(await service.prepareAction(scope, staged.item.id, 'extract_links', 1)).toEqual({ kind: 'text-result', values: ['https://example.org/a'] });
    const segmentation = await service.prepareAction(scope, staged.item.id, 'segment', 1);
    if (segmentation.kind !== 'word-segments') throw new Error('Expected local words and source offsets');
    expect(segmentation.words.some(word => word.text === 'touch')).toBe(true);
    expect(segmentation.words.every(word => word.text === text.slice(word.start, word.end))).toBe(true);
    const translated = await service.prepareAction(scope, staged.item.id, 'translate', 1);
    if (translated.kind !== 'composer' || translated.draft.status !== 'ready') throw new Error('Expected a prepared draft');
    expect(translated.draft.content.at(-1)).toEqual({ type: 'text', text });
    expect(await service.prepareAction(scope, staged.item.id, 'todo', 1)).toEqual({ kind: 'todo-draft', scope, itemId: staged.item.id, text });
    expect(await service.prepareAction(scope, staged.item.id, 'speak', 1)).toEqual({
      kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope, item: staged.item,
      revision: 1, source: 'text', text,
    });
    await expect(service.prepareAction(scope, staged.item.id, 'exec' as portal.FactoryActionId, 1)).rejects.toThrow('unavailable');
    expect(service.snapshot(scope).items[0].text).toBe(text);
    const link = await service.stage(scope, { kind: 'text', text: 'https://example.org/file.bin' }, 1);
    expect(await service.prepareAction(scope, link.item.id, 'download', 2)).toMatchObject({ kind: 'host-action', action: 'download', requiresUserConfirmation: true, url: 'https://example.org/file.bin' });
  });

  test('orders speech selection with mutations and captures its scope and confirmation snapshot', async () => {
    const { service } = await boot();
    const staged = await service.stage(scope, { kind: 'text', text: 'Only this selected text' }, 0);
    const boundScope = { ...scope };
    const changed = service.update(scope, staged.item.id, { pinned: true }, 1);
    const stale = service.prepareAction(scope, staged.item.id, 'speak', 1);
    const pending = service.prepareAction(boundScope, staged.item.id, 'speak', 2);
    boundScope.sessionId = 'not-the-selected-session';
    expect((await Promise.allSettled([changed, stale, pending])).map(result => result.status))
      .toEqual(['fulfilled', 'rejected', 'fulfilled']);
    await expect(stale).rejects.toMatchObject({ code: 'revision' });
    const snapshot = await changed, prepared = await pending;
    expect(prepared).toEqual({
      kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope,
      item: snapshot.items[0], revision: 2, source: 'text', text: staged.item.text,
    });
    prepared.scope.sessionId = 'caller-owned-result';
    prepared.item.name = 'caller-owned-item';
    expect(service.snapshot(scope)).toEqual(snapshot);
    const removed = service.remove(scope, [staged.item.id], 2);
    const missing = service.prepareAction(scope, staged.item.id, 'speak', 3);
    expect((await Promise.allSettled([removed, missing])).map(result => result.status)).toEqual(['fulfilled', 'rejected']);
    await expect(missing).rejects.toMatchObject({ code: 'missing' });
    expect(service.snapshot(scope)).toEqual(await removed);
  });

  test('prepares selected-file speech beyond the inline-chat byte limit without decoding or truncating it', async () => {
    const { service } = await boot();
    const bytes = Buffer.alloc(512 * 1024 + 1, 0x61);
    const staged = await service.stage(scope, { kind: 'file', name: 'chosen.txt', mediaType: 'text/plain', bytes }, 0);
    expect(service.actions(scope, staged.item.id).map(action => action.id)).toContain('speak');
    expect(await service.prepareAction(scope, staged.item.id, 'speak', 1)).toEqual({
      kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope, item: staged.item,
      revision: 1, source: 'selected-file', sha256: staged.item.blob!.sha256,
    });
    expect(service.snapshot(scope)).toEqual(staged.snapshot);
    expect(service.readBytes(scope, staged.item.id)).toEqual(bytes);
  });
});

describe('read-only See migration', () => {
  test('imports actual numeric item types, cached images, order, pins and source bytes without writing to the legacy store', async () => {
    const { ctx, fiber, service } = await boot();
    const legacyDir = join(directory, 'legacy');
    mkdirSync(legacyDir);
    const imagePath = join(legacyDir, 'hash.png'), filePath = join(legacyDir, 'same.bin');
    writeFileSync(imagePath, imageInput().bytes); writeFileSync(filePath, binary(0));
    const raw = structuredClone(fixture.legacy);
    for (const row of raw.items) row.uri = row.uri.replace('$IMAGE', imagePath).replace('$FILE', filePath).replace('$MISSING', join(legacyDir, 'missing.png'));
    const stagingPath = join(legacyDir, 'staging.json');
    writeFileSync(stagingPath, JSON.stringify(raw, null, 2));
    for (const file of [imagePath, filePath, stagingPath]) chmodSync(file, 0o400);
    const original = readFileSync(stagingPath), mtime = statSync(stagingPath).mtimeMs;
    const report = await service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [legacyDir] });
    expect(report).toMatchObject({ imported: 3, deduplicated: 0, alreadyImported: false, skipped: [{ index: 3, id: 'see-missing', reason: 'missing-file' }] });
    expect(report.snapshot.items.map((item) => [item.legacy?.id, item.kind, item.pinned, item.checked, item.createdAt])).toEqual([
      ['see-image', 'image', true, false, 1700000000000], ['see-text', 'text', false, true, 1700000000001], ['see-file', 'file', false, false, 1700000000002],
    ]);
    expect(readFileSync(stagingPath)).toEqual(original);
    expect(statSync(stagingPath).mtimeMs).toBe(mtime);
    expect(readFileSync(imagePath)).toEqual(imageInput().bytes);
    expect(readFileSync(filePath)).toEqual(binary(0));
    rmSync(imagePath); rmSync(filePath);
    await fiber.restart();
    const restarted = ctx.get('gxdePortal')!;
    const items = restarted.snapshot(scope).items;
    expect(restarted.readBytes(scope, items[0].id)).toEqual(imageInput().bytes);
    expect(items[1].text).toBe(fixture.legacy.items[1].text);
    expect(restarted.readBytes(scope, items[2].id)).toEqual(binary(0));
    const again = await restarted.importSeeStaging(scope, stagingPath, 1, { resourceDirs: [legacyDir] });
    expect(again).toMatchObject({ alreadyImported: true, imported: 0, deduplicated: 0 });
    expect(again.snapshot).toEqual(report.snapshot);
    expect(readFileSync(stagingPath)).toEqual(original);
  });

  test('keeps Qt-readable image formats outside the MIME table as opaque bytes across source deletion and restart', async () => {
    const { ctx, fiber, service } = await boot();
    // See recognizes images through QImageReader::canRead, including this binary P6 PPM.
    const bytes = Buffer.from(fixture.opaqueImage.hex, 'hex');
    const imagePath = join(directory, fixture.opaqueImage.name);
    writeFileSync(imagePath, bytes);
    const row = { ...fixture.legacy.items[0], uri: imagePath, name: fixture.opaqueImage.name };
    const stagingPath = join(directory, 'staging.json');
    const original = JSON.stringify({ version: 1, items: [row] });
    writeFileSync(stagingPath, original);
    const report = await service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [directory] });
    expect(report).toMatchObject({ imported: 1, skipped: [] });
    const item = report.snapshot.items[0];
    expect(item).toMatchObject({
      kind: 'image', mediaType: 'application/octet-stream', name: row.name,
      pinned: row.pinned, checked: row.checked, createdAt: row.createdAt,
      sourcePath: imagePath, legacy: { stagingPath, id: row.id },
    });
    expect(readFileSync(stagingPath, 'utf8')).toBe(original);
    expect(service.readBytes(scope, item.id)).toEqual(bytes);
    rmSync(imagePath);
    await fiber.restart();
    const restarted = ctx.get('gxdePortal')!;
    expect(restarted.snapshot(scope)).toEqual(report.snapshot);
    expect(restarted.readBytes(scope, item.id)).toEqual(bytes);
    if (!item.blob) throw new Error('Expected the migrated image to retain its binary blob');
    expect(restarted.projectDraft(scope, { itemIds: [item.id], expectedRevision: 1 })).toEqual({
      scope, revision: 1, status: 'requires-upload',
      pendingFiles: [{ itemId: item.id, name: row.name, mediaType: 'application/octet-stream', blob: item.blob }],
    });
    expect(restarted.projectDraft(scope, {
      itemIds: [item.id], expectedRevision: 1,
      receipts: [{ scope, itemId: item.id, sha256: item.blob.sha256, receiptId: fixture.native.file.receiptId }],
    })).toEqual({ scope, revision: 1, status: 'ready', content: [fixture.native.file] });
    expect(restarted.snapshot(scope)).toEqual(report.snapshot);
  });

  test('migration limit failure and cancellation do not partially import or rewrite input', async () => {
    const { service } = await boot({ maxItems: 1 });
    const path = join(directory, 'staging.json');
    const rows = [fixture.legacy.items[1], { ...fixture.legacy.items[1], id: 'second', text: 'another text' }];
    const raw = JSON.stringify({ version: 1, items: rows });
    writeFileSync(path, raw);
    await expect(service.importSeeStaging(scope, path, 0)).rejects.toMatchObject({ code: 'limit' });
    expect(service.snapshot(scope)).toEqual({ scope, revision: 0, items: [] });
    const controller = new AbortController();
    const importPending = service.importSeeStaging(scope, path, 0, { signal: controller.signal });
    queueMicrotask(() => controller.abort());
    await expect(importPending).rejects.toMatchObject({ name: 'AbortError' });
    expect(readFileSync(path, 'utf8')).toBe(raw);
    expect(service.snapshot(scope).revision).toBe(0);
  });
});
