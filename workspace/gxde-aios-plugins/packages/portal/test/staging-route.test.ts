import { afterEach, beforeEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import * as Connection from '@deepseek-ai/dsh-client-connection';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import WebServer from '@deepseek-ai/dsh-host-webserver';
// Native non-owner principal typing only; no sharing service is started.
import type {} from '@deepseek-ai/dsh-experimental-liveshare';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, readdir, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as portal from '../src/index.js';
import type { PortalScope, PortalSnapshot } from '../src/index.js';

const path = '/api/gxde-portal/v1/staging';
let directory: string;
let ctx: Context;
let service: portal.PortalService;
let scope: PortalScope;
let origin: string;
let unload: () => Promise<void>;
let restartConnection: () => Promise<unknown>;
interface Client {
  headers: Record<string, string>;
  request(method?: string, body?: unknown, suffix?: string): Promise<Response>;
}
interface Reply {
  ok: boolean;
  code?: string;
  maxItems?: number;
  snapshot?: PortalSnapshot;
  itemIds?: string[];
  data?: string;
  sha256?: string;
  byteLength?: number;
}
const hash = (value: Uint8Array | string) => createHash('sha256').update(value).digest('hex');
const storeRoot = () => join(directory, 'store', 'hosts', hash(service.hostId));
const saved = () => readFile(join(storeRoot(), 'index.json'));
const fileInput = (name = 'original.bin', bytes = Buffer.from([0, 7, 255])) => ({
  kind: 'file', name, mediaType: 'application/octet-stream', data: bytes.toString('base64'),
});

beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), 'gxde-portal-route-'));
  ctx = new Context();
  // Optional injection must activate even when Portal precedes the native connection service.
  const fiber = await ctx.plugin(portal, {
    dataDir: join(directory, 'store'), hostId: 'portal-route-host',
    maxItems: 8, maxBlobBytes: 1024, maxTextBytes: 1024, maxStoredBytes: 4096,
  });
  unload = () => fiber.dispose();
  service = ctx.get('gxdePortal')!;
  scope = { hostId: service.hostId, workspaceId: null, sessionId: null };
  await ctx.plugin(LocalCredentials, { path: join(directory, 'credentials.yaml'), dshHome: directory, watch: false });
  const connection = await ctx.plugin(Connection);
  restartConnection = () => connection.restart();
  await ctx.plugin(WebServer, { host: '127.0.0.1', port: 0 });
  origin = ctx.webServer.getOrigin();
});

afterEach(async () => {
  await ctx?.fiber.dispose();
  await rm(directory, { recursive: true, force: true });
});

async function client(): Promise<Client> {
  const login = await fetch(ctx.connection.authenticatedUrl(`${origin}/connect`), { redirect: 'manual', headers: { Origin: origin } });
  expect(login.status).toBe(302);
  const cookie = login.headers.get('set-cookie')?.split(';', 1)[0];
  if (!cookie) throw new Error('Native Connection did not issue an API cookie');
  const headers = { Cookie: cookie, Origin: origin, 'Content-Type': 'application/json' };
  return {
    headers,
    request(method = 'GET', body?: unknown, suffix = '') {
      return fetch(`${origin}${path}${suffix}`, { method, headers, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
    },
  };
}

async function snapshot(owner: Client): Promise<PortalSnapshot> {
  const response = await owner.request();
  expect(response.status).toBe(200);
  expect(response.headers.get('cache-control')).toBe('no-store');
  const result = await response.json() as Reply;
  expect(result.ok).toBe(true);
  return result.snapshot!;
}

async function post(owner: Client, body: unknown, status = 200): Promise<Reply> {
  const response = await owner.request('POST', body);
  expect(response.status).toBe(status);
  expect(response.headers.get('cache-control')).toBe('no-store');
  const result = await response.json() as Reply;
  expect(result.ok).toBe(status === 200);
  return result;
}

describe('native authenticated Portal staging route', () => {
  test('one text save from an empty bucket returns the ID and text retained after reopening', async () => {
    const writer = await client(), reader = await client();
    const before = await snapshot(reader);
    expect(before).toEqual({ scope, revision: 0, items: [] });
    const text = 'Fresh Portal fixture — 同步\nsecond line';
    const added = await post(writer, { op: 'stage', expectedRevision: before.revision, items: [{ kind: 'text', text }] });
    const live = await snapshot(reader);
    expect(live.items).toHaveLength(1);
    expect(live.items[0].id).toBeTruthy();
    expect(added.itemIds).toEqual([live.items[0].id]);
    expect(live.items[0]).toMatchObject({ kind: 'text', text });
    expect(live.revision).toBe(1);
    expect(added.snapshot).toEqual(live);
    await unload();
    const cold = new portal.PortalService({ dataDir: join(directory, 'store'), hostId: scope.hostId });
    try { expect(await cold.readSnapshot(scope)).toEqual(live); }
    finally { await cold.close(); }
  });

  test('shares the exact wire across owners and restores batch order, pinning and saved originals cold', async () => {
    const first = await client(), second = await client();
    expect(await snapshot(first)).toEqual({ scope, revision: 0, items: [] });
    const original = Buffer.from([0, 7, 255]);
    const added = await post(first, { op: 'stage', expectedRevision: 0, items: [
      { kind: 'text', text: 'Exact\r\ntext\u0000', name: 'Text' }, fileInput(),
      { kind: 'image', name: 'opaque.img', mediaType: 'application/octet-stream', data: 'AQID' }, fileInput(),
    ] });
    const [textId, fileId, imageId] = added.itemIds!;
    expect(added.itemIds).toEqual(added.snapshot!.items.map(item => item.id));
    expect(added.snapshot!.items.map(item => item.name)).toEqual(['Text', 'original.bin', 'opaque.img']);
    expect(added.snapshot!.revision).toBe(1);
    expect(await snapshot(second)).toEqual(added.snapshot!);
    expect(await post(second, { op: 'bytes', itemId: fileId, expectedRevision: 1 })).toEqual({
      ok: true, data: original.toString('base64'), sha256: hash(original), byteLength: original.byteLength,
    });
    const pinned = await post(second, { op: 'update', itemId: fileId, patch: { pinned: true }, expectedRevision: 1 });
    expect(pinned.snapshot!.items.find(item => item.id === fileId)!.pinned).toBe(true);
    const reordered = await post(first, { op: 'reorder', itemIds: [imageId, fileId, textId], expectedRevision: 2 });
    expect(reordered.snapshot!.items.map(item => item.id)).toEqual([imageId, fileId, textId]);
    const removed = await post(second, { op: 'remove', itemIds: [textId], expectedRevision: 3 });
    expect(removed.snapshot!.items.map(item => item.id)).toEqual([imageId, fileId]);
    const duplicate = await post(first, { op: 'stage', items: [fileInput(), fileInput()], expectedRevision: 4 });
    expect(duplicate.itemIds).toEqual([fileId]);
    expect(duplicate.snapshot!.items.map(item => item.id)).toEqual([fileId, imageId]);
    expect(duplicate.snapshot!.items[0].pinned).toBe(true);
    const bytes = await saved();
    await restartConnection();
    const renewed = await client();
    expect(await snapshot(renewed)).toEqual(duplicate.snapshot!);
    await unload();
    const withdrawn = await renewed.request();
    expect(withdrawn.status).toBe(404);
    await withdrawn.text();
    const reopened = new portal.PortalService({ dataDir: join(directory, 'store'), hostId: scope.hostId });
    try {
      expect(reopened.snapshot(scope)).toEqual(duplicate.snapshot!);
      expect(reopened.readBytes(scope, fileId)).toEqual(original);
      expect(await saved()).toEqual(bytes);
    } finally { await reopened.close(); }
  });

  test('requires native carrier authentication and an owner Peer before this exact route can run', async () => {
    for (const method of ['GET', 'POST']) {
      const response = await fetch(`${origin}${path}`, {
        method, headers: { Origin: origin, 'Content-Type': 'application/json' },
        ...(method === 'POST' ? { body: JSON.stringify({ op: 'stage', expectedRevision: 0, items: [{ kind: 'text', text: 'Denied' }] }) } : {}),
      });
      expect(response.status).toBe(401);
      await response.text();
    }
    const crossOrigin = await fetch(`${origin}${path}`, { headers: { Origin: 'https://other.invalid' } });
    expect(crossOrigin.status).toBe(403);
    await crossOrigin.text();
    const viewer = ctx.connection.createPeer({
      principal: { kind: 'share-viewer', shareId: 'isolated-test-share', actor: { providerId: 'test', tenantId: 'test', subjectId: 'test' } },
      interactions: 'none',
    });
    try {
      const handler = ctx.connection.createSharedFetchHandler('/api');
      for (const method of ['GET', 'POST']) {
        const response = await handler.fetch(new Request(`${origin}${path}`, {
          method, headers: { 'Content-Type': 'application/json' },
          ...(method === 'POST' ? { body: JSON.stringify({ op: 'stage', expectedRevision: 0, items: [{ kind: 'text', text: 'Denied' }] }) } : {}),
        }), viewer);
        expect(response.status).toBe(403);
        await response.text();
      }
    } finally { await viewer.dispose(); }
    const owner = await client();
    for (const response of [await owner.request('DELETE'), await owner.request('GET', undefined, '/other')]) {
      expect(response.status).toBe(404);
      await response.text();
    }
    expect(service.snapshot(scope)).toEqual({ scope, revision: 0, items: [] });
    await expect(saved()).rejects.toMatchObject({ code: 'ENOENT' });
  });

  test('refuses malformed inputs, noncanonical binary and host-path requests without a partial add', async () => {
    const owner = await client();
    const sentinel = join(directory, 'not-selected.bin');
    await writeFile(sentinel, 'Never submitted to Portal');
    const baseline = await post(owner, { op: 'stage', expectedRevision: 0, items: [{ kind: 'text', text: 'Control' }] });
    const before = await saved();
    const stage = { op: 'stage', expectedRevision: 1, items: [{ kind: 'text', text: 'First would be valid' }] };
    for (const body of [
      null, [], {}, { ...stage, expectedRevision: undefined }, { ...stage, expectedRevision: -1 },
      { ...stage, expectedRevision: 1.5 }, { ...stage, expectedRevision: '1' }, { ...stage, expectedRevision: Number.MAX_SAFE_INTEGER + 1 },
      { ...stage, scope: { hostId: 'other-host', workspaceId: null, sessionId: null } }, { ...stage, sourcePath: sentinel },
      { ...stage, items: [] }, { ...stage, items: [null] }, { ...stage, items: [...stage.items, { kind: 'text', text: 42 }] },
      { ...stage, items: [...stage.items, { kind: 'text', text: 'x', name: null }] },
      { ...stage, items: [...stage.items, { kind: 'file', name: 'file', mediaType: 'application/octet-stream', path: sentinel }] },
      { ...stage, items: [...stage.items, { ...fileInput(), sourcePath: sentinel }] },
      { ...stage, items: [...stage.items, { ...fileInput(), mediaType: 'invalid' }] },
      { ...stage, items: [...stage.items, { ...fileInput(), kind: 'image', mediaType: 'text/plain' }] },
      ...['Zg', 'Zg=', 'Zh==', 'Zm9=', 'Zm9v\n', '____', '%%%%', '===='].map(data => ({ ...stage, items: [...stage.items, { ...fileInput(), data }] })),
      { op: 'stageFile', expectedRevision: 1, path: sentinel },
      { op: 'bytes', expectedRevision: 1, itemId: baseline.itemIds![0], path: sentinel },
      { op: 'remove', expectedRevision: 1, itemIds: [baseline.itemIds![0], baseline.itemIds![0]] },
      { op: 'update', expectedRevision: 1, itemId: baseline.itemIds![0], patch: {} },
      { op: 'update', expectedRevision: 1, itemId: baseline.itemIds![0], patch: { pinned: 'true' } },
      { op: 'update', expectedRevision: 1, itemId: baseline.itemIds![0], patch: { pinned: true, name: 'Not on this wire' } },
    ]) {
      expect(await post(owner, body, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    }
    const malformed = await fetch(`${origin}${path}`, { method: 'POST', headers: owner.headers, body: '{' });
    expect(malformed.status).toBe(400);
    expect(await malformed.json()).toEqual({ ok: false, code: 'portal/invalid-request' });
    const invalidUtf8 = await fetch(`${origin}${path}`, { method: 'POST', headers: owner.headers, body: Buffer.from([0xff]) });
    expect(invalidUtf8.status).toBe(400);
    await invalidUtf8.text();
    const wrongType = await fetch(`${origin}${path}`, { method: 'POST', headers: { ...owner.headers, 'Content-Type': 'text/plain' }, body: JSON.stringify(stage) });
    expect(wrongType.status).toBe(400);
    await wrongType.text();
    for (const items of [
      [{ kind: 'text', text: 'x'.repeat(1025) }],
      [fileInput('too-big.bin', Buffer.alloc(1025))],
      Array.from({ length: 201 }, () => ({ kind: 'text', text: 'same' })),
      Array.from({ length: 5 }, (_, i) => ({ kind: 'text', text: String(i).repeat(1000) })),
    ]) expect(await post(owner, { ...stage, items }, 413)).toEqual({ ok: false, code: 'portal/limit' });
    const tooMany = Array.from({ length: 9 }, (_, i) => ({ kind: 'text', text: `new-${i}` }));
    expect(await post(owner, { ...stage, items: tooMany }, 413)).toEqual({ ok: false, code: 'portal/limit', maxItems: 8 });
    expect(await post(owner, { op: 'bytes', expectedRevision: 1, itemId: sentinel }, 404)).toEqual({ ok: false, code: 'portal/missing' });
    expect(await snapshot(owner)).toEqual(baseline.snapshot!);
    expect(await saved()).toEqual(before);
    expect((await readFile(sentinel)).toString()).toBe('Never submitted to Portal');
  });

  test('keeps the global scope fixed and serves only verified bytes for the named item at its revision', async () => {
    const owner = await client();
    const privateScope = { ...scope, workspaceId: 'private-workspace' };
    const hidden = await service.stage(privateScope, { kind: 'file', name: 'private.bin', mediaType: 'application/octet-stream', bytes: Buffer.from('Private') }, 0);
    expect(await snapshot(owner)).toEqual({ scope, revision: 0, items: [] });
    const query = await owner.request('GET', undefined, '?workspaceId=private-workspace&sourcePath=/not-an-input');
    expect(query.status).toBe(400);
    await query.text();
    const added = await post(owner, { op: 'stage', expectedRevision: 0, items: [fileInput(), { kind: 'text', text: 'Not binary' }] });
    const fileId = added.itemIds![0], textId = added.itemIds![1];
    expect(await post(owner, { op: 'bytes', itemId: hidden.item.id, expectedRevision: 1 }, 404)).toEqual({ ok: false, code: 'portal/missing' });
    expect(await post(owner, { op: 'bytes', itemId: textId, expectedRevision: 1 }, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    const pinned = await post(owner, { op: 'update', itemId: fileId, patch: { pinned: true }, expectedRevision: 1 });
    expect(await post(owner, { op: 'bytes', itemId: fileId, expectedRevision: 1 }, 409)).toEqual({ ok: false, code: 'portal/revision' });
    expect((await post(owner, { op: 'bytes', itemId: fileId, expectedRevision: 2 })).data).toBe(fileInput().data);
    const blob = pinned.snapshot!.items[0].blob!;
    await writeFile(join(storeRoot(), 'blobs', blob.sha256), Buffer.from([1, 7, 255]));
    expect(await post(owner, { op: 'bytes', itemId: fileId, expectedRevision: 2 }, 500)).toEqual({ ok: false, code: 'portal/corrupt' });
    expect(service.snapshot(privateScope)).toEqual(hidden.snapshot);
    expect(await snapshot(owner)).toEqual(pinned.snapshot!);
    await rm(join(storeRoot(), 'blobs', blob.sha256));
    expect(await post(owner, { op: 'bytes', itemId: fileId, expectedRevision: 2 }, 404)).toEqual({ ok: false, code: 'portal/missing' });
  });

  test('projects real speech preparation for exact selected text and links without mutating staging', async () => {
    const owner = await client();
    const added = await post(owner, { op: 'stage', expectedRevision: 0, items: [
      { kind: 'text', text: '原文\r\nSpeech 🌱 $(not-a-command)', name: 'Selected text' },
      { kind: 'text', text: 'https://example.invalid/read?x=1#fragment', name: 'Selected link' },
    ] });
    const before = await saved();
    for (const item of added.snapshot!.items) {
      const prepared = await service.prepareAction(scope, item.id, 'speak', 1);
      expect(prepared).toEqual({
        kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope, item,
        revision: 1, source: 'text', text: item.text,
      });
      if (prepared.source !== 'text') throw new Error('Expected selected speech text');
      expect(await post(owner, { op: 'prepareAction', action: 'speak', itemId: item.id, expectedRevision: 1 })).toEqual({
        ok: true, action: prepared.action, requiresUserConfirmation: prepared.requiresUserConfirmation,
        itemId: prepared.item.id, revision: prepared.revision, source: prepared.source, text: prepared.text,
      });
    }
    expect(await snapshot(owner)).toEqual(added.snapshot!);
    expect(await saved()).toEqual(before);
  });

  test('rejects arbitrary speech-route actions, bad selections and scope or payload overrides without mutations', async () => {
    const owner = await client();
    const added = await post(owner, { op: 'stage', expectedRevision: 0, items: [
      { kind: 'text', text: 'Selected speech' }, fileInput('looks-readable.txt', Buffer.from('Opaque printable bytes')),
      { kind: 'image', name: 'image.png', mediaType: 'image/png', data: 'AQID' },
      { kind: 'file', name: 'note.xml', mediaType: 'application/xml', data: Buffer.from('<note>Not desktop speech</note>').toString('base64') },
      { kind: 'file', name: 'audio.wav', mediaType: 'audio/wav', data: 'AQID' },
    ] });
    const privateScope = { ...scope, workspaceId: 'private-workspace', sessionId: 'private-session' };
    const hidden = await service.stage(privateScope, { kind: 'text', text: 'Never disclose this text' }, 0);
    const before = await saved();
    const request = { op: 'prepareAction', action: 'speak', itemId: added.itemIds![0], expectedRevision: 1 };
    for (const action of ['ask', 'copy', 'segment', 'inspect_file', 'open', 'download', 'play', 'exec', null, undefined]) {
      expect(await post(owner, { ...request, action }, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    }
    for (const itemId of ['', 'x'.repeat(1025), 'bad\0id', 1, null, [], {}, undefined]) {
      expect(await post(owner, { ...request, itemId }, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    }
    for (const fields of [
      { scope: privateScope }, { path: join(directory, 'not-selected.txt') }, { sourcePath: '/not-a-selection' },
      { text: 'Caller supplied speech' }, { source: 'text' }, { sha256: '0'.repeat(64) },
      { itemIds: added.itemIds }, { receipts: [] }, { uploadFileIds: added.itemIds },
      { expectedRevision: -1 }, { expectedRevision: 1.5 }, { expectedRevision: '1' },
    ]) expect(await post(owner, { ...request, ...fields }, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    expect(await post(owner, { ...request, expectedRevision: 0 }, 409)).toEqual({ ok: false, code: 'portal/revision' });
    for (const itemId of ['not-a-staged-item', hidden.item.id]) {
      expect(await post(owner, { ...request, itemId }, 404)).toEqual({ ok: false, code: 'portal/missing' });
    }
    for (const itemId of added.itemIds!.slice(1)) {
      expect(service.actions(scope, itemId).map(action => action.id)).not.toContain('speak');
      await expect(service.prepareAction(scope, itemId, 'speak', 1)).rejects.toMatchObject({ code: 'invalid' });
      expect(await post(owner, { ...request, itemId }, 400)).toEqual({ ok: false, code: 'portal/invalid-request' });
    }
    expect(await snapshot(owner)).toEqual(added.snapshot!);
    expect(service.snapshot(privateScope)).toEqual(hidden.snapshot);
    expect(await saved()).toEqual(before);
  });

  test('prepares selected-file speech from verified CAS metadata without returning bytes or reopening source paths', async () => {
    const owner = await client();
    const source = join(directory, 'chosen.txt'), original = Buffer.from('Chosen text\r\n原文');
    await writeFile(source, original);
    const chosen = await service.stageFile(scope, { path: source }, 0);
    await rm(source);
    const added = await post(owner, { op: 'stage', expectedRevision: 1, items: [
      { kind: 'file', name: 'chosen.json', mediaType: 'application/json', data: Buffer.from('{"text":"朗读"}').toString('base64') },
      { kind: 'file', name: 'chosen.note', mediaType: 'text/x-gxde-note', data: Buffer.from('Unregistered ordinary text MIME').toString('base64') },
    ] });
    const before = await saved();
    for (const item of added.snapshot!.items) {
      expect(service.actions(scope, item.id).map(action => action.id)).toContain('speak');
      const prepared = await service.prepareAction(scope, item.id, 'speak', 2);
      expect(prepared).toEqual({
        kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope, item,
        revision: 2, source: 'selected-file', sha256: item.blob!.sha256,
      });
      if (prepared.source !== 'selected-file') throw new Error('Expected desktop-selected file preparation');
      expect(await post(owner, { op: 'prepareAction', action: 'speak', itemId: item.id, expectedRevision: 2 })).toEqual({
        ok: true, action: prepared.action, requiresUserConfirmation: prepared.requiresUserConfirmation,
        itemId: prepared.item.id, revision: prepared.revision, source: prepared.source, sha256: prepared.sha256,
      });
    }
    const blobPath = join(storeRoot(), 'blobs', chosen.item.blob!.sha256);
    const damaged = Buffer.from(original); damaged[0] ^= 1;
    await writeFile(blobPath, damaged);
    const request = { op: 'prepareAction', action: 'speak', itemId: chosen.item.id, expectedRevision: 2 };
    expect(await post(owner, request, 500)).toEqual({ ok: false, code: 'portal/corrupt' });
    await rm(blobPath);
    expect(await post(owner, request, 404)).toEqual({ ok: false, code: 'portal/missing' });
    expect(await snapshot(owner)).toEqual(added.snapshot!);
    expect(await saved()).toEqual(before);
  });

  test('stores local-reference descriptors as opaque submitted bytes, never as host read authority', async () => {
    const owner = await client();
    const descriptor = Buffer.from(JSON.stringify({ path: join(directory, 'does-not-exist'), signature: 'not-a-local-authorization' }));
    const added = await post(owner, { op: 'stage', expectedRevision: 0, items: [{
      kind: 'file', name: 'Local reference', mediaType: 'application/vnd.gxde.portal-local-reference+json', data: descriptor.toString('base64'),
    }] });
    expect(added.snapshot!.items[0].sourcePath).toBeUndefined();
    expect(await post(owner, { op: 'bytes', itemId: added.itemIds![0], expectedRevision: 1 })).toEqual({
      ok: true, data: descriptor.toString('base64'), sha256: hash(descriptor), byteLength: descriptor.byteLength,
    });
    const before = await saved();
    expect(await service.prepareAction(scope, added.itemIds![0], 'speak', 1)).toEqual({
      kind: 'host-action', action: 'speak', requiresUserConfirmation: true, scope, item: added.snapshot!.items[0],
      revision: 1, source: 'selected-file', sha256: hash(descriptor),
    });
    // This is not signature authorization: only the desktop may decode and accept the signed local reference.
    expect(await post(owner, { op: 'prepareAction', action: 'speak', itemId: added.itemIds![0], expectedRevision: 1 })).toEqual({
      ok: true, action: 'speak', requiresUserConfirmation: true, itemId: added.itemIds![0],
      revision: 1, source: 'selected-file', sha256: hash(descriptor),
    });
    await expect(service.prepareAction(scope, added.itemIds![0], 'ask', 1)).rejects.toMatchObject({ code: 'invalid' });
    expect(await snapshot(owner)).toEqual(added.snapshot!);
    expect(await saved()).toEqual(before);
  });

  test('admits one competing batch and refuses every stale operation without losing the winner', async () => {
    const first = await client(), second = await client();
    const requests = ['A', 'B'].map((text, index) => (index === 0 ? first : second).request('POST', {
      op: 'stage', expectedRevision: 0, items: [{ kind: 'text', text: `${text} one` }, { kind: 'text', text: `${text} two` }],
    }));
    const responses = await Promise.all(requests);
    expect(responses.map(response => response.status).sort()).toEqual([200, 409]);
    const results = await Promise.all(responses.map(response => response.json() as Promise<Reply>));
    const winner = results.find(result => result.ok)!;
    expect(results.find(result => !result.ok)).toEqual({ ok: false, code: 'portal/revision' });
    expect(winner.snapshot!.revision).toBe(1);
    expect(winner.snapshot!.items.map(item => item.text)).toEqual(winner.snapshot!.items[0].text === 'A one' ? ['A one', 'A two'] : ['B one', 'B two']);
    const before = await saved();
    for (const mutation of [
      { op: 'stage', items: [{ kind: 'text', text: 'Stale' }] },
      { op: 'update', itemId: winner.itemIds![0], patch: { pinned: true } },
      { op: 'remove', itemIds: [winner.itemIds![0]] },
      { op: 'reorder', itemIds: [...winner.itemIds!].reverse() },
      { op: 'bytes', itemId: winner.itemIds![0] },
      { op: 'prepareAction', action: 'speak', itemId: winner.itemIds![0] },
    ]) expect(await post(second, { ...mutation, expectedRevision: 0 }, 409)).toEqual({ ok: false, code: 'portal/revision' });
    expect(await snapshot(first)).toEqual(winner.snapshot!);
    expect(await saved()).toEqual(before);
  });

  test('reports a real failed batch commit without a receipt, partial items or orphaned blobs', async () => {
    const owner = await client();
    const added = await post(owner, { op: 'stage', expectedRevision: 0, items: [{ kind: 'text', text: 'Durable control' }] });
    const before = await saved();
    const index = join(storeRoot(), 'index.json'), backup = join(directory, 'saved-index.json');
    const blobs = await readdir(join(storeRoot(), 'blobs'));
    await rename(index, backup);
    await mkdir(index);
    try {
      expect(await post(owner, { op: 'stage', expectedRevision: 1, items: [fileInput(), { kind: 'text', text: 'Never committed' }] }, 500))
        .toEqual({ ok: false, code: 'portal/storage-failure' });
      expect(await snapshot(owner)).toEqual(added.snapshot!);
      expect(await readdir(join(storeRoot(), 'blobs'))).toEqual(blobs);
      expect(await readFile(backup)).toEqual(before);
    } finally {
      await rm(index, { recursive: true });
      await rename(backup, index);
    }
    expect(await saved()).toEqual(before);
    await service.close();
    const unavailable = await owner.request();
    expect(unavailable.status).toBe(503);
    expect(await unavailable.json()).toEqual({ ok: false, code: 'portal/closed' });
  });
});
