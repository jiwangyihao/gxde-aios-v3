import { afterEach, beforeEach, describe, expect, spyOn, test } from 'bun:test';
import { createHash } from 'node:crypto';
import { existsSync, linkSync, mkdirSync, mkdtempSync, readFileSync, readlinkSync, readdirSync, renameSync, rmSync, statSync, symlinkSync, truncateSync, writeFileSync } from 'node:fs';
import * as fs from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import * as localInput from '@gxde-aios/plugin-kit/local-input';
import { PortalService } from '../src/index.js';
import type { PortalConfig, PortalScope } from '../src/index.js';
import { legacyPathReason } from '../src/legacy-resource.js';

interface LegacyRow { type: number; id: string; uri: string; text: string; name: string; checked: boolean; pinned: boolean; createdAt: number }
interface LegacyIndex { version: number; items: LegacyRow[] }
const fixture = JSON.parse(readFileSync(new URL('../fixtures/migration-safety.json', import.meta.url), 'utf8')) as LegacyIndex;
const scope: PortalScope = { hostId: 'migration-host', workspaceId: 'workspace', sessionId: 'session' };
const originalImage = Buffer.from('50360a3220310a3235350a00ff80ff0001', 'hex');
const sha256 = (value: string | Buffer) => createHash('sha256').update(value).digest('hex');
let directory: string;
let services: PortalService[];
let restorers: (() => void)[];

beforeEach(() => { directory = mkdtempSync(join(tmpdir(), 'gxde-portal-migration-')); services = []; restorers = []; });
afterEach(async () => {
  for (const restore of restorers.reverse()) restore();
  for (const service of services.reverse()) await service.close();
  rmSync(directory, { recursive: true, force: true });
});

function boot(config: PortalConfig = {}): PortalService {
  const service = new PortalService({ hostId: scope.hostId, dataDir: join(directory, 'portal'), ...config });
  services.push(service);
  return service;
}
function index(rows: LegacyRow[], path = join(directory, 'staging.json')): string {
  writeFileSync(path, JSON.stringify({ version: 1, items: rows }));
  return path;
}
function text(id: string, value = id): LegacyRow {
  return { type: 1, id, uri: '', text: value, name: id, checked: false, pinned: false, createdAt: 1700000000000 };
}
function file(id: string, uri: string, type = 0): LegacyRow { return { ...text(id), type, uri, text: '' }; }
function archivePath(): string { return join(directory, 'portal', 'hosts', sha256(scope.hostId), 'index.json'); }
function assertUnpublished(service: PortalService): void {
  expect(service.snapshot(scope)).toEqual({ scope, revision: 0, items: [] });
  expect(existsSync(archivePath())).toBe(false);
  expect(readdirSync(join(directory, 'portal', 'hosts', sha256(scope.hostId), 'blobs'))).toEqual([]);
}
function setupSafetyFixture() {
  const resources = join(directory, 'resources'), outside = join(directory, 'resources-other');
  mkdirSync(resources); mkdirSync(outside);
  writeFileSync(join(resources, 'original.ppm'), originalImage);
  writeFileSync(join(resources, 'note.txt'), 'Selected note\n');
  writeFileSync(join(resources, 'config.ini'), '[synthetic-secret]\nvalue=not-content\n');
  writeFileSync(join(outside, 'existing.txt'), 'Not selected\n');
  symlinkSync(join(outside, 'existing.txt'), join(resources, 'file-link.txt'));
  symlinkSync(outside, join(resources, 'linked-dir'));
  linkSync(join(outside, 'existing.txt'), join(resources, 'hardlink.txt'));
  const rows = structuredClone(fixture.items);
  for (const row of rows) row.uri = row.uri.replaceAll('$RESOURCES', resources).replaceAll('$OUTSIDE', outside);
  return { resources, outside, stagingPath: index(rows), rows };
}

// Observe metadata probes as well as reads. Expand a live descriptor path while
// its FD still exists so an unapproved lookup cannot hide behind /proc/self/fd.
function observeFilesystem(): string[] {
  const paths: string[] = [];
  const originals = { open: fs.open, lstat: fs.lstat, stat: fs.stat, realpath: fs.realpath, readFile: fs.readFile, access: fs.access, readdir: fs.readdir, opendir: fs.opendir };
  function traced<F extends (...args: never[]) => unknown>(original: F): F {
    return ((...args: Parameters<F>) => {
      let path = String(args[0]);
      const descriptor = /^\/proc\/self\/fd\/(\d+)(\/.*)?$/.exec(path);
      if (descriptor) path = readlinkSync(`/proc/self/fd/${descriptor[1]}`) + (descriptor[2] ?? '');
      paths.push(path);
      return Reflect.apply(original, undefined, args);
    }) as F;
  }
  const spies = [
    spyOn(fs, 'open').mockImplementation(traced(originals.open)),
    spyOn(fs, 'lstat').mockImplementation(traced(originals.lstat)),
    spyOn(fs, 'stat').mockImplementation(traced(originals.stat)),
    spyOn(fs, 'realpath').mockImplementation(traced(originals.realpath)),
    spyOn(fs, 'readFile').mockImplementation(traced(originals.readFile)),
    spyOn(fs, 'access').mockImplementation(traced(originals.access)),
    spyOn(fs, 'readdir').mockImplementation(traced(originals.readdir)),
    spyOn(fs, 'opendir').mockImplementation(traced(originals.opendir)),
  ];
  restorers.push(() => { for (const spy of spies) spy.mockRestore(); });
  return paths;
}
function expectUnprobed(paths: readonly string[], denied: readonly string[]): void {
  expect(paths.filter(path => denied.some(root => path === root || path.startsWith(`${root}/`)))).toEqual([]);
}

// These are service-boundary checks only; no native sender, PNG/F009 workflow,
// network request, real HOME data, or external user tool is involved.
describe('legacy staging grant boundary', () => {
  test('an explicitly selected index alone imports inline URLs, never any resource bytes or outside metadata', async () => {
    const service = boot(), { resources, outside, stagingPath } = setupSafetyFixture();
    const probes = observeFilesystem();
    const network = spyOn(globalThis, 'fetch').mockRejectedValue(new Error('Migration must never fetch a URL'));
    restorers.push(() => network.mockRestore());
    const report = await service.importSeeStaging(scope, stagingPath, 0);
    expect(report).toMatchObject({ imported: 1, deduplicated: 0, alreadyImported: false });
    expect(report.snapshot.items.map(item => [item.kind, item.text, item.blob])).toEqual([
      ['text', 'https://example.invalid/not-fetched', undefined],
    ]);
    expect(report.skipped.map(row => [row.id, row.reason])).toEqual([
      ['cached-original', 'resource-not-authorized'], ['file-reference', 'resource-not-authorized'],
      ['outside-existing', 'resource-not-authorized'], ['outside-missing', 'resource-not-authorized'],
      ['remote-image', 'remote-uri'], ['traversal', 'unsafe-path'], ['approved-missing', 'resource-not-authorized'],
      ['configuration', 'restricted-source'], ['symlink', 'resource-not-authorized'], ['symlink-parent', 'resource-not-authorized'],
      ['hardlink', 'resource-not-authorized'], ['invalid', 'invalid-item'], ['empty-text', 'empty-text'],
    ]);
    expect(report.skipped[0]).toMatchObject({ name: 'Cached original', uri: join(resources, 'original.ppm') });
    expect(probes).toContain(stagingPath);
    expectUnprobed(probes, [resources, outside]);
    expect(network).not.toHaveBeenCalled();
    const repeat = await service.importSeeStaging(scope, stagingPath, report.snapshot.revision);
    expect(repeat).toMatchObject({ imported: 0, deduplicated: 0, alreadyImported: true });
    expect(repeat.snapshot).toEqual(report.snapshot);
    expectUnprobed(probes, [resources, outside]);
  });

  test('only the exact granted regular files become blobs; excluded and approved-missing references have distinct reasons', async () => {
    const service = boot(), { resources, outside, stagingPath, rows } = setupSafetyFixture();
    const source = readFileSync(stagingPath), sourceMtime = statSync(stagingPath).mtimeMs;
    const probes = observeFilesystem();
    const report = await service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [resources] });
    expect(report).toMatchObject({ imported: 3, deduplicated: 0, alreadyImported: false });
    expect(report.snapshot.items.map(item => [item.legacy?.id, item.kind, item.pinned, item.checked, item.createdAt, item.updatedAt])).toEqual([
      ['cached-original', 'image', true, false, rows[0].createdAt, rows[0].createdAt],
      ['inline-url', 'text', false, true, rows[1].createdAt, rows[1].createdAt],
      ['file-reference', 'file', false, false, rows[2].createdAt, rows[2].createdAt],
    ]);
    expect(service.readBytes(scope, report.snapshot.items[0].id)).toEqual(originalImage);
    expect(service.readBytes(scope, report.snapshot.items[2].id).toString()).toBe('Selected note\n');
    expect(report.skipped.map(row => [row.id, row.reason])).toEqual([
      ['outside-existing', 'resource-not-authorized'], ['outside-missing', 'resource-not-authorized'],
      ['remote-image', 'remote-uri'], ['traversal', 'unsafe-path'], ['approved-missing', 'missing-file'],
      ['configuration', 'restricted-source'], ['symlink', 'symlink-source'], ['symlink-parent', 'symlink-source'],
      ['hardlink', 'hardlinked-source'], ['invalid', 'invalid-item'], ['empty-text', 'empty-text'],
    ]);
    expectUnprobed(probes, [outside, join(resources, 'config.ini')]);
    expect(readFileSync(stagingPath)).toEqual(source);
    expect(statSync(stagingPath).mtimeMs).toBe(sourceMtime);
    expect(readFileSync(join(resources, 'original.ppm'))).toEqual(originalImage);
    expect(readFileSync(join(resources, 'note.txt'), 'utf8')).toBe('Selected note\n');
  });

  test('raw UNC, device, URI, relative, credential and traversal references are rejected before filesystem lookup', async () => {
    const service = boot(), resources = join(directory, 'resources');
    mkdirSync(resources);
    const restrictedNames = ['config.ini', 'config.json', 'auth.json', 'AUTH.JSON', 'auth-backup.json', 'credentials.local.json', 'tokens_backup.json'];
    for (const name of restrictedNames) writeFileSync(join(resources, name), 'Synthetic credential fixture; never migration content');
    const cases = [
      ['//server/share/file', 'unsafe-path'], ['\\\\server\\share\\file', 'unsafe-path'], ['\\\\?\\C:\\device', 'unsafe-path'],
      ['C:/device', 'unsafe-path'], ['/dev/null', 'restricted-source'], ['file:///etc/passwd', 'remote-uri'],
      ['https://example.invalid/image', 'remote-uri'], ['relative.txt', 'non-absolute-source'],
      [`${resources}/../outside.txt`, 'unsafe-path'], [join(resources, '.ssh', 'id_ed25519'), 'restricted-source'],
      [join(resources, '.env'), 'restricted-source'], [join(resources, 'credentials.json'), 'restricted-source'],
      ['/./dev/null', 'restricted-source'], ['/./etc/passwd', 'restricted-source'],
      ...restrictedNames.flatMap(name => ['', '/', '/.', '//./'].map(suffix => [`${resources}/${name}${suffix}`, 'restricted-source'])),
    ];
    const stagingPath = index(cases.map(([uri], position) => file(String(position), uri)));
    const probes = observeFilesystem();
    const report = await service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [resources] });
    expect(report.imported).toBe(0);
    expect(report.skipped.map(row => row.reason)).toEqual(cases.map(([, reason]) => reason));
    expectUnprobed(probes, [resources, '/dev', '/etc']);
    expect(report.snapshot.items).toEqual([]);
  });

  test.each(['config.ini/', 'config.ini/.', 'auth.json/', 'auth.json/.'])('normalized restricted directory grant %s is rejected without probing it', async spelling => {
    const service = boot(), resources = join(directory, 'resources');
    mkdirSync(resources);
    const stagingPath = index([text('inline')]);
    const probes = observeFilesystem();
    await expect(service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [`${resources}/${spelling}`] })).rejects.toMatchObject({ code: 'invalid' });
    expectUnprobed(probes, [resources]);
    assertUnpublished(service);
  });

  test('native Windows rooted drives remain eligible while POSIX foreign drives, UNC and devices stay excluded', () => {
    const localPaths = ['C:/legacy/staging.json', 'C:\\legacy\\staging.json', 'd:/Legacy/Cache', 'D:\\Legacy\\Cache\\', 'C:/legacy\\staging.json'];
    for (const path of localPaths) {
      expect(legacyPathReason(path, 'win32')).toBeUndefined();
      expect(legacyPathReason(path, 'linux')).toBe('unsafe-path');
    }
    const excluded = [
      ['C:relative.json', 'unsafe-path'], ['//server/share/staging.json', 'unsafe-path'], ['\\\\server\\share\\staging.json', 'unsafe-path'],
      ['\\\\?\\C:\\legacy\\staging.json', 'unsafe-path'], ['\\??\\C:\\legacy\\staging.json', 'unsafe-path'],
      ['C:/legacy/NUL.txt', 'unsafe-path'], ['C:/legacy/file.txt:stream', 'unsafe-path'],
      ['C:\\legacy\\..\\outside.json', 'unsafe-path'], ['relative.json', 'non-absolute-source'],
      ['https://example.invalid/staging.json', 'remote-uri'], ['file:///C:/legacy/staging.json', 'remote-uri'],
      ['C:/legacy/config.ini/', 'restricted-source'], ['C:\\legacy\\auth.json\\.', 'restricted-source'],
      ['C:/legacy/auth-backup.json//./', 'restricted-source'], ['C:\\legacy\\.ssh\\id_ed25519', 'restricted-source'],
    ] as const;
    for (const [path, reason] of excluded) expect(legacyPathReason(path, 'win32')).toBe(reason);
  });

  test('a replaced directory grant is rejected before any substituted member is probed', async () => {
    const service = boot(), resources = join(directory, 'resources');
    mkdirSync(resources); writeFileSync(join(resources, 'note.txt'), 'Authorized bytes');
    const stagingPath = index([text('inline'), file('reference', join(resources, 'note.txt'))]);
    const bind = localInput.bindLocalDirectory;
    const binding = spyOn(localInput, 'bindLocalDirectory').mockImplementation(async path => {
      const granted = await bind(path);
      renameSync(resources, `${resources}-selected`);
      mkdirSync(resources); writeFileSync(join(resources, 'note.txt'), 'Substituted bytes');
      return granted;
    });
    restorers.push(() => binding.mockRestore());
    const probes = observeFilesystem();
    const report = await service.importSeeStaging(scope, stagingPath, 0, { resourceDirs: [resources] });
    expect(report).toMatchObject({ imported: 1, skipped: [{ id: 'reference', reason: 'source-changed' }] });
    expect(report.snapshot.items.map(item => item.text)).toEqual(['inline']);
    expectUnprobed(probes, [join(resources, 'note.txt')]);
  });

  test.each(['symlink', 'parent-symlink', 'hardlink', 'directory'] as const)('selected index %s is rejected atomically', async kind => {
    const service = boot(), original = join(directory, 'original');
    mkdirSync(original);
    const source = index([text('text')], join(original, 'staging.json'));
    let selected = join(directory, 'selected.json');
    if (kind === 'symlink') symlinkSync(source, selected);
    else if (kind === 'hardlink') linkSync(source, selected);
    else if (kind === 'directory') mkdirSync(selected);
    else { symlinkSync(original, join(directory, 'alias')); selected = join(directory, 'alias', 'staging.json'); }
    await expect(service.importSeeStaging(scope, selected, 0)).rejects.toMatchObject({
      code: kind === 'hardlink' ? 'hardlinked-source' : kind === 'directory' ? 'not-regular-file' : 'symlink-source',
    });
    assertUnpublished(service);
  });
});

describe('legacy staging retry and archive compatibility', () => {
  test('retry imports only newly granted/available rows and preserves order, user edits, deduplicated tombstones and other scopes', async () => {
    let service = boot();
    const resources = join(directory, 'resources'); mkdirSync(resources);
    writeFileSync(join(resources, 'original.ppm'), originalImage);
    const existing = await service.stage(scope, { kind: 'text', name: 'duplicate', text: 'same' }, 0);
    const other = { ...scope, sessionId: 'other' };
    const otherBefore = (await service.stage(other, { kind: 'text', text: 'Other scope stays untouched' }, 0)).snapshot;
    const rows = [file('first', join(resources, 'original.ppm'), 2), { ...text('duplicate', 'same'), pinned: true, checked: true }, text('keep'), file('late', join(resources, 'late.txt')), text('deleted')];
    const stagingPath = index(rows);
    const first = await service.importSeeStaging(scope, stagingPath, 1);
    expect(first).toMatchObject({ imported: 2, deduplicated: 1 });
    expect(first.snapshot.items[0]).toEqual(existing.item);
    const keep = first.snapshot.items.find(item => item.legacy?.id === 'keep')!;
    const deleted = first.snapshot.items.find(item => item.legacy?.id === 'deleted')!;
    const edited = await service.update(scope, keep.id, { name: 'User-edited name', pinned: true, checked: true }, first.snapshot.revision);
    const retained = edited.items.find(item => item.id === keep.id)!;
    const removed = await service.remove(scope, [deleted.id, existing.item.id], edited.revision);
    await service.close(); service = boot();
    expect(service.snapshot(scope)).toEqual(removed);
    const authorized = await service.importSeeStaging(scope, stagingPath, removed.revision, { resourceDirs: [resources] });
    expect(authorized).toMatchObject({ imported: 1, deduplicated: 0, alreadyImported: false, skipped: [{ id: 'late', reason: 'missing-file' }] });
    expect(authorized.snapshot.items.map(item => item.legacy?.id)).toEqual(['first', 'keep']);
    expect(authorized.snapshot.items[1]).toEqual(retained);
    writeFileSync(join(resources, 'late.txt'), 'Now available');
    const available = await service.importSeeStaging(scope, stagingPath, authorized.snapshot.revision, { resourceDirs: [resources] });
    expect(available).toMatchObject({ imported: 1, deduplicated: 0, skipped: [] });
    expect(available.snapshot.items.map(item => item.legacy?.id)).toEqual(['first', 'keep', 'late']);
    const repeat = await service.importSeeStaging(scope, stagingPath, available.snapshot.revision);
    expect(repeat).toMatchObject({ imported: 0, deduplicated: 0, alreadyImported: true, skipped: [] });
    expect(repeat.snapshot).toEqual(available.snapshot);
    rows[0].uri = join(resources, 'no-longer-present.ppm');
    rows[2].text = 'Legacy source changed after the user edited its target';
    rows.push(text('new-source-row'));
    index(rows, stagingPath);
    const changed = await service.importSeeStaging(scope, stagingPath, repeat.snapshot.revision, { resourceDirs: [resources] });
    expect(changed).toMatchObject({ imported: 1, deduplicated: 0, skipped: [] });
    expect(changed.snapshot.items.map(item => item.legacy?.id)).toEqual(['first', 'keep', 'late', 'new-source-row']);
    expect(changed.snapshot.items[1]).toEqual(retained);
    expect(service.snapshot(other)).toEqual(otherBefore);
  });

  test('the unchanged source is independently eligible in another scope', async () => {
    const service = boot(), resources = join(directory, 'resources'); mkdirSync(resources);
    writeFileSync(join(resources, 'original.ppm'), originalImage);
    const stagingPath = index([file('image', join(resources, 'original.ppm'), 2), text('inline')]);
    const selected = await service.importSeeStaging(scope, stagingPath, 0);
    const other = { ...scope, sessionId: 'other' };
    const independentlyImported = await service.importSeeStaging(other, stagingPath, 0, { resourceDirs: [resources] });
    expect(independentlyImported).toMatchObject({ imported: 2, deduplicated: 0, alreadyImported: false, skipped: [] });
    expect(independentlyImported.snapshot.items.map(item => item.legacy?.id)).toEqual(['image', 'inline']);
    expect(independentlyImported.snapshot.items[1].id).not.toBe(selected.snapshot.items[0].id);
    expect(service.snapshot(scope)).toEqual(selected.snapshot);
    const retry = await service.importSeeStaging(scope, stagingPath, selected.snapshot.revision, { resourceDirs: [resources] });
    expect(retry).toMatchObject({ imported: 1, deduplicated: 0 });
    expect(retry.snapshot.items.map(item => item.legacy?.id)).toEqual(['image', 'inline']);
    expect(service.snapshot(other)).toEqual(independentlyImported.snapshot);
  });

  test('version-1 archives without completed IDs retain deleted imports and retry only old skipped indices', async () => {
    const resources = join(directory, 'resources'); mkdirSync(resources);
    const member = join(resources, 'available.txt'); writeFileSync(member, 'Available now');
    const stagingPath = index([text('deleted-import'), text('deleted-deduplication'), file('late', member)]);
    const key = JSON.stringify([JSON.stringify([scope.hostId, scope.workspaceId, scope.sessionId]), stagingPath, sha256(readFileSync(stagingPath))]);
    mkdirSync(join(directory, 'portal', 'hosts', sha256(scope.hostId)), { recursive: true });
    writeFileSync(archivePath(), JSON.stringify({ version: 1, hostId: scope.hostId, buckets: [{ scope, revision: 3, items: [] }], imports: [
      { key, imported: 1, deduplicated: 1, skipped: [{ index: 2, id: 'late', reason: 'missing-file' }] },
    ] }));
    let service = boot();
    const retried = await service.importSeeStaging(scope, stagingPath, 3, { resourceDirs: [resources] });
    expect(retried).toMatchObject({ imported: 1, deduplicated: 0, skipped: [] });
    expect(retried.snapshot.items.map(item => item.legacy?.id)).toEqual(['late']);
    await service.close(); service = boot();
    const repeat = await service.importSeeStaging(scope, stagingPath, retried.snapshot.revision);
    expect(repeat).toMatchObject({ imported: 0, deduplicated: 0, alreadyImported: true, skipped: [] });
    expect(repeat.snapshot).toEqual(retried.snapshot);
    expect(service.readBytes(scope, repeat.snapshot.items[0].id).toString()).toBe('Available now');
  });

  test.each([
    ['oversized', 'x'.repeat(1025)], ['NUL-containing', 'old\0identity'], ['empty', ''],
  ])('accepted version-1 %s legacy IDs survive retry and cold reopen unchanged', async (_label, legacyId) => {
    const resources = join(directory, 'resources'); mkdirSync(resources);
    const member = join(resources, 'available.txt'); writeFileSync(member, 'Retried original');
    const stagingPath = index([{ ...text(legacyId, 'Original text'), name: 'Source name' }, file('late', member)]);
    const key = JSON.stringify([JSON.stringify([scope.hostId, scope.workspaceId, scope.sessionId]), stagingPath, sha256(readFileSync(stagingPath))]);
    const retained = {
      id: 'retained-user-item', kind: 'text' as const, text: 'Original text', name: 'User-edited name', mediaType: 'text/plain',
      pinned: true, checked: true, createdAt: 1700000000000, updatedAt: 1700000000001,
      legacy: { stagingPath, id: legacyId },
    };
    mkdirSync(join(directory, 'portal', 'hosts', sha256(scope.hostId)), { recursive: true });
    writeFileSync(archivePath(), JSON.stringify({ version: 1, hostId: scope.hostId, buckets: [{ scope, revision: 3, items: [retained] }], imports: [
      { key, imported: 1, deduplicated: 0, skipped: [{ index: 1, id: 'late', reason: 'missing-file' }] },
    ] }));
    let service = boot();
    expect(service.snapshot(scope).items).toEqual([retained]);
    const retried = await service.importSeeStaging(scope, stagingPath, 3, { resourceDirs: [resources] });
    expect(retried).toMatchObject({ imported: 1, deduplicated: 0, skipped: [{ index: 0, id: legacyId, reason: 'invalid-item' }] });
    expect(retried.snapshot.items[0]).toEqual(retained);
    await service.close(); service = boot();
    expect(service.snapshot(scope)).toEqual(retried.snapshot);
    const repeat = await service.importSeeStaging(scope, stagingPath, retried.snapshot.revision);
    expect(repeat).toMatchObject({ imported: 0, deduplicated: 0, alreadyImported: true, skipped: retried.skipped });
    expect(repeat.snapshot).toEqual(retried.snapshot);
    expect(service.readBytes(scope, repeat.snapshot.items[1].id).toString()).toBe('Retried original');
  });
});

describe('legacy staging atomic acquisition', () => {
  test('invalid envelopes and invalid UTF-8 never publish earlier-looking rows', async () => {
    const service = boot(), path = join(directory, 'staging.json');
    for (const raw of ['{', JSON.stringify({ version: 2, items: [text('valid')] }), JSON.stringify({ version: 1, items: {} }), Buffer.from([0x7b, 0x22, 0xff, 0x22, 0x3a, 0x31, 0x7d])]) {
      writeFileSync(path, raw);
      await expect(service.importSeeStaging(scope, path, 0)).rejects.toMatchObject({ code: 'invalid' });
      assertUnpublished(service);
    }
  });

  test.each(['blob', 'text', 'stored', 'index'] as const)('%s byte limit failure is atomic', async kind => {
    const config = kind === 'blob' ? { maxBlobBytes: 4 } : kind === 'text' ? { maxTextBytes: 4 } : kind === 'stored' ? { maxStoredBytes: 4 } : {};
    const service = boot(config), resources = join(directory, 'resources'); mkdirSync(resources);
    const member = join(resources, 'note.txt'); writeFileSync(member, '12345');
    const rows = kind === 'blob' ? [text('a'), file('large', member)] : [text('a'), text('large', '12345')];
    const path = index(rows);
    if (kind === 'index') truncateSync(path, 8 * 1024 * 1024 + 1);
    await expect(service.importSeeStaging(scope, path, 0, { resourceDirs: [resources] })).rejects.toMatchObject({ code: 'limit' });
    assertUnpublished(service);
  });

  test('cancelling after approved bytes were acquired publishes neither items, blobs nor a retry stamp', async () => {
    const service = boot(), resources = join(directory, 'resources'); mkdirSync(resources);
    const member = join(resources, 'note.txt'); writeFileSync(member, 'Original bytes');
    const path = index([text('first'), file('member', member)]), controller = new AbortController();
    const read = localInput.readLocalRegularFile;
    const reader = spyOn(localInput, 'readLocalRegularFile').mockImplementation(async (...args) => {
      const bytes = await read(...args);
      if (args[2]?.root) controller.abort();
      return bytes;
    });
    restorers.push(() => reader.mockRestore());
    await expect(service.importSeeStaging(scope, path, 0, { resourceDirs: [resources], signal: controller.signal })).rejects.toMatchObject({ name: 'AbortError' });
    assertUnpublished(service);
    reader.mockRestore();
    const retry = await service.importSeeStaging(scope, path, 0, { resourceDirs: [resources] });
    expect(retry).toMatchObject({ imported: 2, deduplicated: 0, alreadyImported: false, skipped: [] });
  });
});
