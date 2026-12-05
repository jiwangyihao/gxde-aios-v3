import { afterEach, describe, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { once } from 'node:events';
import { cp, link, readFile, realpath, rename, rm, symlink, truncate, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import { join, resolve, sep } from 'node:path';
import { setImmediate as tick } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';
import * as plugin from '../src/index.js';
import type { ApprovedPack, Config, MascotManifest, Selection, Theme } from '../src/index.js';
import { fixture, materialize } from './support.js';
import type { MaterializedPack as Sandbox, Vector } from './support.js';

// Sole format authority: workspace/contracts/mascot/{pack.schema,behavior,
// conformance}.json. Its generated transparent pixels are never release artwork.
const conformance = await fixture();
const base = conformance.baseManifest as unknown as MascotManifest;
const valid = conformance.cases.find((item) => item.id === 'different-per-file-credits')!;
const provenance = JSON.parse(await readFile(new URL('../fixtures/provenance.json', import.meta.url), 'utf8')) as {
  installable: boolean;
  conformance: string;
};
const disposers: (() => void | Promise<void>)[] = [];
afterEach(async () => {
  for (const dispose of disposers.splice(0).reverse()) await dispose();
});

const digest = (bytes: Uint8Array | string) => createHash('sha256').update(bytes).digest('hex');

async function sandbox(vector: Vector = valid): Promise<Sandbox> {
  const result = await materialize(conformance, vector);
  disposers.push(result.cleanup);
  return result;
}

// This is an explicit test-host approval, not an artwork rights grant. Hash
// expected test bytes even for malformed files so validators, not stale pins,
// decide admission. Missing references retain a valid impossible digest.
async function approval(box: Sandbox, directory = box.directory, manifest = box.manifest as unknown as MascotManifest): Promise<ApprovedPack> {
  const hashed = async (path: string): Promise<string> => {
    const candidate = resolve(directory, path);
    if (!candidate.startsWith(box.sandbox + sep)) return '0'.repeat(64);
    try {
      const canonical = await realpath(candidate);
      if (!canonical.startsWith(box.sandbox + sep)) return '0'.repeat(64);
      return digest(await readFile(canonical));
    } catch (error) {
      if (error && typeof error === 'object' && 'code' in error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')) return '0'.repeat(64);
      throw error;
    }
  };
  const files: Record<string, string> = {};
  for (const asset of Object.values(manifest.assets ?? {})) {
    if (!asset || typeof asset !== 'object') continue;
    for (const path of [asset.path, asset.licenseFile]) if (typeof path === 'string') files[path] = await hashed(path);
  }
  return {
    id: manifest.id,
    directory,
    manifestSha256: await hashed('mascot.json'),
    approval: 'Synthetic conformance only; not W2 approval or a distributable community pack',
    files,
  };
}

async function mountPlugin(config: Config = {}) {
  const ctx = new Context();
  disposers.push(() => ctx.fiber.dispose());
  const runtime = ctx.plugin(plugin, config);
  await runtime.await();
  const service = () => {
    const value = ctx.get('gxdeMascotPack');
    expect(value).toBeDefined();
    return value!;
  };
  return { ctx, runtime, service };
}


function absent(current: Selection): void {
  expect(current.visible).toBe(false);
  expect(current.image).toBeNull();
  expect(current.credits).toBeNull();
  expect(current.status).toBe('none');
}

async function activeCredits(current: Selection, manifest: MascotManifest): Promise<void> {
  expect(current.status).toBe('active');
  if (current.status !== 'active') throw new Error(`Expected active artwork, got ${current.reason}: ${current.detail ?? ''}`);
  const declared = manifest.assets[current.theme];
  expect(current.credits).toMatchObject(declared);
  expect(current.image.type).toBe('image/png');
  expect(digest(new Uint8Array(await current.image.arrayBuffer()))).toBe(current.credits.sha256);
  if (declared.licenseFile) expect(current.credits.licenseText).toContain('SYNTHETIC CONFORMANCE DATA ONLY.');
  else expect(current.credits.licenseText).toBeUndefined();
  expect(current.credits.licenseUrl).toBe(declared.licenseUrl);
  expect(current.credits.licenseFile).toBe(declared.licenseFile);
}

function reason(current: Selection) {
  return current.status === 'none' ? current.reason : undefined;
}

// Exercise the same real-file suite with the Linux FD path and the portable
// authenticated reader. These are Linux executions, not macOS/Windows claims.
for (const reader of ['auto', 'portable'] as const) describe(`reader=${reader}`, () => {
const mount = (config: Config = {}) => mountPlugin({ ...config, reader });
const selected = async (box: Sandbox, extra: Partial<Config> = {}) => mount({ root: box.sandbox, packs: [await approval(box)], selectedId: base.id, ...extra });

describe('W1 shared v2 admission vectors', () => {
  for (const vector of conformance.cases) {
    test(vector.id, async () => {
      const box = await sandbox(vector);
      const app = await selected(box);
      const service = app.service();
      expect(service.current.visible).toBe(vector.expected.available);
      const available = await service.list();
      expect(available.map((pack) => pack.manifest.id)).toEqual(vector.expected.available ? [base.id] : []);
      if (vector.expected.available) {
        await activeCredits(service.current, box.manifest as unknown as MascotManifest);
        await service.setTheme('dark');
        await activeCredits(service.current, box.manifest as unknown as MascotManifest);
      } else {
        absent(service.current);
        if (vector.expected.reason) expect(reason(service.current) === vector.expected.reason).toBe(true);
      }
    });
  }
});

describe('W1 shared presentation sequences', () => {
  for (const sequence of conformance.presentationCases) {
    test(sequence.id, async () => {
      const vector = conformance.cases.find((item) => item.id === sequence.setup.caseId) ?? valid;
      const box = await sandbox(vector);
      const configured = await approval(box);
      const app = await mount({
        root: sequence.setup.rootExists === false ? join(box.sandbox, 'absent-root') : box.sandbox,
        packs: sequence.setup.rootExists === false ? [] : [configured],
        selectedId: sequence.setup.selectedId,
        enabled: sequence.setup.enabled,
        theme: sequence.setup.theme as Theme,
      });
      for (const step of sequence.steps) {
        switch (step.action) {
          case 'snapshot': break;
          case 'theme': await app.service().setTheme(step.theme as Theme); break;
          case 'disable': await app.service().disable(); break;
          case 'enable': await app.service().enable(); break;
          case 'refresh': await app.service().refresh(); break;
          case 'restart': await app.runtime.restart(); break;
          case 'select': await app.service().select(step.selectedId as string | null); break;
          case 'remove-and-refresh':
            await rm(join(box.directory, step.path as string));
            await app.service().refresh();
            break;
          default: throw new Error(`Unimplemented shared action ${step.action}`);
        }
        const current = app.service().current;
        expect(current.visible).toBe(step.expected.visible as boolean);
        expect(current.credits?.path ?? null).toBe(step.expected.creditsPath as string | null);
        if (current.visible) await activeCredits(current, box.manifest as unknown as MascotManifest);
        else absent(current);
        // Native hit regions/dialogs/core UI belong to W4. This service returns
        // no image, interaction definition or current-work credits while absent;
        // it neither creates UI placeholders nor executes pack-defined triggers.
      }
    });
  }
});

test('synthetic fixtures and an unconfigured host do not approve artwork', async () => {
  expect(provenance.installable).toBe(false);
  const canonical = await readFile(new URL(provenance.conformance, new URL('../fixtures/provenance.json', import.meta.url)), 'utf8');
  expect(JSON.parse(canonical)).toEqual(conformance);
  const app = await mount();
  expect(await app.service().list()).toEqual([]);
  for (const id of ['spark.sparky', 'stella']) absent(await app.service().select(id));
  absent(await app.service().disable());
  await app.runtime.restart();
  expect(app.service().current.enabled).toBe(false);
  expect(await app.service().list()).toEqual([]);
});

test('release approval loads the correct Sparky drawing and credit for each theme', async () => {
  const root = fileURLToPath(new URL('../../../../mascot-packs/', import.meta.url));
  const pack: ApprovedPack = JSON.parse(await readFile(join(root, 'spark.sparky.approval.json'), 'utf8'));
  const app = await mount({ root, packs: [pack], selectedId: 'spark.sparky', enabled: true });
  for (const [theme, filename] of [['light', 'figure.png'], ['dark', 'figure-dark.png']] as const) {
    const current = theme === 'light' ? app.service().current : await app.service().setTheme(theme);
    if (current.status !== 'active') throw new Error(`${theme}: ${current.reason}: ${current.detail ?? ''}`);
    expect(current.credits.path).toBe(`art/${filename}`);
    expect(digest(new Uint8Array(await current.image.arrayBuffer()))).toBe(pack.files[`art/${filename}`]);
    expect(current.credits.author).toContain('钛山 Tyson Tan');
    expect(current.credits.source.endsWith(`/assets/images/index/${filename}`)).toBe(true);
    expect(current.credits.license).toBe('CC BY-SA（仅原始设定稿；版本未注明）');
    expect(current.credits.licenseText).toContain('使用 CC BY-SA 许可证进行授权');
  }
  absent(await app.service().disable());
});

test('selection/theme/disable persist through real Cordis commits and reloads', async () => {
  const box = await sandbox();
  const app = await selected(box);
  const committed: Config[] = [];
  app.ctx.on('internal/commit', (fiber, config: Config) => {
    if (fiber.uid === app.runtime.uid) committed.push(config);
  });
  const original = app.service();
  const hiding = original.disable();
  absent(original.current);
  await hiding;
  expect(original.current.enabled).toBe(false);
  await original.setTheme('dark');
  await original.select(base.id);
  expect(committed.at(-1)?.enabled).toBe(false);
  expect(committed.at(-1)?.theme).toBe('dark');
  expect(committed.at(-1)?.selectedId).toBe(base.id);
  await app.runtime.restart();
  absent(original.current);
  expect(reason(original.current)).toBe('disposed');
  expect(app.service().current.enabled).toBe(false);
  await app.service().enable();
  await activeCredits(app.service().current, base);
  expect(app.service().current.theme).toBe('dark');
});

test('disable and unload cancel in-flight loads without stale reactivation', async () => {
  const box = await sandbox();
  const app = await selected(box, { selectedId: null });
  const service = app.service();
  const pending = service.select(base.id);
  await service.disable();
  await pending;
  absent(service.current);
  expect(service.current.enabled).toBe(false);
  const loading = service.enable();
  await app.runtime.dispose();
  await loading;
  expect(app.ctx.get('gxdeMascotPack')).toBeUndefined();
  absent(service.current);
  expect(await service.list()).toEqual([]);
});

for (const file of ['mascot.json', 'art/light.png', 'licenses/light.txt']) {
  test(`trusted pins reject tampered ${file}, including after selection`, async () => {
    const box = await sandbox();
    const app = await selected(box);
    const current = app.service().current;
    await activeCredits(current, base);
    const originalImage = current.image!;
    const replacement = file.endsWith('.png') ? Buffer.from(conformance.blobs['png-dark'].data, 'base64') : Buffer.from((await readFile(join(box.directory, file), 'utf8')) + ' ');
    await writeFile(join(box.directory, file), replacement);
    // An already-read immutable image cannot be poisoned by the file mutation.
    expect(digest(new Uint8Array(await originalImage.arrayBuffer()))).toBe(digest(Buffer.from(conformance.blobs['png-light'].data, 'base64')));
    const updated = await app.service().refresh();
    absent(updated);
    expect(reason(updated)).toBe('integrity');
    expect(await app.service().list()).toEqual([]);
  });
}

test('no admission without explicit host approval of every notice and image', async () => {
  const box = await sandbox();
  const approved = await approval(box);
  const files = { ...approved.files };
  delete files['licenses/light.txt'];
  const app = await mount({ root: box.sandbox, selectedId: base.id, packs: [{ ...approved, files }] });
  absent(app.service().current);
  expect(reason(app.service().current)).toBe('unapproved');
});

test('theme switching revalidates an image replaced by an escaping symlink', async () => {
  const box = await sandbox();
  const app = await selected(box);
  const outside = join(box.sandbox, 'outside.png');
  await writeFile(outside, Buffer.from(conformance.blobs['png-light'].data, 'base64'));
  await rm(join(box.directory, 'art/light.png'));
  await symlink('../../outside.png', join(box.directory, 'art/light.png'));
  absent(await app.service().setTheme('dark'));
  expect(reason(app.service().current)).toBe('path');
});

for (const conflicting of [false, true]) {
  test(`canonical in-pack image aliases ${conflicting ? 'reject conflicting' : 'retain identical'} rights`, async () => {
    const box = await sandbox();
    const manifest = structuredClone(base);
    const dark = { ...manifest.assets.light, path: 'art/alias.png', ...(conflicting ? { author: 'Conflicting author' } : {}) };
    const updated = { ...manifest, assets: { light: manifest.assets.light, dark } };
    await symlink('light.png', join(box.directory, 'art/alias.png'));
    await writeFile(join(box.directory, 'mascot.json'), JSON.stringify(updated));
    const approved = await approval(box, box.directory, updated);
    const app = await mount({ root: box.sandbox, packs: [approved], selectedId: base.id });
    expect(app.service().current.visible).toBe(!conflicting);
    if (!conflicting) {
      await app.service().setTheme('dark');
      await activeCredits(app.service().current, updated);
    } else absent(app.service().current);
  });
}

test('hard links cannot bypass the file containment boundary', async () => {
  const box = await sandbox();
  await link(join(box.directory, 'art/light.png'), join(box.sandbox, 'outside.png'));
  const app = await selected(box);
  absent(app.service().current);
  expect(reason(app.service().current)).toBe('path');
});

test('pack directory and configured root must be distinct and canonically contained', async () => {
  const box = await sandbox();
  const approved = await approval(box);
  const same = await mount({ root: box.directory, packs: [approved], selectedId: base.id });
  absent(same.service().current);
  const escaped = await sandbox();
  const linkPath = join(box.sandbox, 'outside-link');
  await symlink(escaped.directory, linkPath);
  const app = await mount({ root: box.sandbox, packs: [{ ...await approval(escaped), directory: linkPath }], selectedId: base.id });
  absent(app.service().current);
  expect(reason(app.service().current)).toBe('path');
});

test('duplicate ids are not advertised and do not break a different valid selection', async () => {
  const box = await sandbox();
  const first = await approval(box);
  const otherDirectory = join(box.sandbox, 'other');
  await cp(box.directory, otherDirectory, { recursive: true });
  const other = { ...base, id: 'another-explicit-pack' };
  await writeFile(join(otherDirectory, 'mascot.json'), JSON.stringify(other));
  const second = await approval(box, otherDirectory, other);
  const app = await mount({ root: box.sandbox, packs: [first, { ...first }, second], selectedId: base.id });
  absent(app.service().current);
  expect((await app.service().list()).map((pack) => pack.manifest.id)).toEqual([other.id]);
  await app.service().select(other.id);
  await activeCredits(app.service().current, other);
});

test('HTTPS source and license citations cause no network connection', async () => {
  let connections = 0;
  const server = createServer((socket) => { connections++; socket.destroy(); });
  const listening = once(server, 'listening');
  server.listen(0, '127.0.0.1');
  await listening;
  disposers.push(() => {
    const completion = Promise.withResolvers<void>();
    server.close((error) => error ? completion.reject(error) : completion.resolve());
    return completion.promise;
  });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('No loopback address');
  const box = await sandbox();
  const source = `https://127.0.0.1:${address.port}/must-not-fetch`;
  const manifest = { ...base, assets: { light: { ...base.assets.light, source, licenseUrl: source }, dark: { ...base.assets.dark, source, licenseUrl: source } } };
  await writeFile(join(box.directory, 'mascot.json'), JSON.stringify(manifest));
  const app = await mount({ root: box.sandbox, packs: [await approval(box, box.directory, manifest)], selectedId: base.id });
  await activeCredits(app.service().current, manifest);
  await app.service().setTheme('dark');
  await app.service().refresh();
  await tick();
  expect(connections).toBe(0);
});

for (const [file, bytes] of [['mascot.json', 16_385], ['art/light.png', 1_048_577], ['licenses/light.txt', 16_385]] as const) {
  test(`enforces byte limit for ${file} before loading`, async () => {
    const box = await sandbox();
    await truncate(join(box.directory, file), bytes);
    const app = await selected(box);
    absent(app.service().current);
    expect(reason(app.service().current)).toBe('size');
  });
}

for (const [label, transform] of [
  ['duplicate JSON key', (input: Buffer) => Buffer.from(input.toString().replace('"version":2', '"version":2,"\\u0076ersion":2'))],
  ['invalid JSON UTF-8', (input: Buffer) => Buffer.concat([input, Buffer.from([0xc3])])],
  ['unpaired surrogate', (input: Buffer) => Buffer.from(input.toString().replace('Synthetic conformance pixels', '\\ud800'))],
] as const) {
  test(`rejects ${label}`, async () => {
    const box = await sandbox();
    const path = join(box.directory, 'mascot.json');
    await writeFile(path, transform(await readFile(path)));
    const app = await selected(box);
    absent(app.service().current);
    expect(reason(app.service().current)).toBe('invalid');
  });
}

for (const notice of [Buffer.from([0xc3]), Buffer.from('binary\0notice'), Buffer.from(' \n\t')]) {
  test(`rejects non-text or empty license notice ${notice.toString('hex')}`, async () => {
    const box = await sandbox();
    await writeFile(join(box.directory, 'licenses/light.txt'), notice);
    const app = await selected(box);
    absent(app.service().current);
  });
}

// Small independent PNG encodings exercise decoder failure boundaries, not
// implementation text. They remain transparent test pixels inside the sandbox.
function chunk(kind: string, body: Buffer): Buffer {
  const name = Buffer.from(kind);
  let crc = 0xffffffff;
  for (const byte of Buffer.concat([name, body])) {
    crc ^= byte;
    for (let i = 0; i < 8; i++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  const out = Buffer.alloc(body.length + 12);
  out.writeUInt32BE(body.length);
  name.copy(out, 4);
  body.copy(out, 8);
  out.writeUInt32BE((crc ^ 0xffffffff) >>> 0, body.length + 8);
  return out;
}

function png(options: { width?: number; height?: number; color?: number; interlace?: number; raw?: Buffer; compressed?: Buffer; before?: Buffer; after?: Buffer } = {}): Buffer {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(options.width ?? 1, 0);
  header.writeUInt32BE(options.height ?? 1, 4);
  header[8] = 8;
  header[9] = options.color ?? 6;
  header[12] = options.interlace ?? 0;
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', header), options.before ?? Buffer.alloc(0),
    chunk('IDAT', options.compressed ?? deflateSync(options.raw ?? Buffer.alloc(5))), options.after ?? Buffer.alloc(0), chunk('IEND', Buffer.alloc(0)),
  ]);
}

const invalidPngs: [string, () => Buffer][] = [
  ['dimension cap', () => png({ width: 4097 })],
  ['decoded pixel cap', () => png({ width: 4096, height: 4096 })],
  ['invalid scanline filter', () => png({ raw: Buffer.from([5, 0, 0, 0, 0]) })],
  ['excess decompressed data', () => png({ raw: Buffer.alloc(1000) })],
  ['trailing compressed member', () => png({ compressed: Buffer.concat([deflateSync(Buffer.alloc(5)), Buffer.from([1])]) })],
  ['palette sample overflow', () => png({ color: 3, raw: Buffer.from([0, 1]), before: chunk('PLTE', Buffer.from([0, 0, 0])) })],
  ['unknown critical chunk', () => png({ before: chunk('ABCD', Buffer.alloc(0)) })],
  ['compressed metadata bomb', () => png({ before: chunk('zTXt', Buffer.concat([Buffer.from('note\0\0'), deflateSync(Buffer.alloc(1_048_577))])) })],
  ['trailing bytes', () => Buffer.concat([png(), Buffer.from('not an image')])],
  ['CRC corruption', () => { const bytes = png(); bytes[bytes.length - 1] ^= 1; return bytes; }],
];
for (const [label, encoded] of invalidPngs) {
  test(`fully validates PNG: ${label}`, async () => {
    const box = await sandbox();
    await writeFile(join(box.directory, 'art/light.png'), encoded());
    const app = await selected(box);
    absent(app.service().current);
    expect(await app.service().list()).toEqual([]);
  });
}

test('accepts complete Adam7 static PNG without recoloring or transcoding', async () => {
  const box = await sandbox();
  const encoded = png({ interlace: 1 });
  await writeFile(join(box.directory, 'art/light.png'), encoded);
  const app = await selected(box);
  const current = app.service().current;
  await activeCredits(current, base);
  expect(new Uint8Array(await current.image!.arrayBuffer())).toEqual(new Uint8Array(encoded));
});

test('nested directory symlink swap cannot reactivate a selected image', async () => {
  const box = await sandbox();
  const app = await selected(box);
  const outside = join(box.sandbox, 'outside-art');
  await rename(join(box.directory, 'art'), outside);
  await symlink('../outside-art', join(box.directory, 'art'));
  absent(await app.service().refresh());
  expect(reason(app.service().current)).toBe('path');
});

test('selected missing root and unreadable non-file member fail closed', async () => {
  const box = await sandbox();
  const approved = await approval(box);
  const missing = await mount({ root: join(box.sandbox, 'not-present'), packs: [approved], selectedId: base.id });
  absent(missing.service().current);
  expect(reason(missing.service().current)).toBe('missing');
  await rm(join(box.directory, 'art/light.png'));
  await symlink('.', join(box.directory, 'art/light.png'));
  const directory = await mount({ root: box.sandbox, packs: [approved], selectedId: base.id });
  absent(directory.service().current);
  expect(reason(directory.service().current)).toBe('path');
});

test('offline directory preflight rejects UNC and device namespaces', () => {
  for (const first of ['/', '\\']) {
    for (const second of ['/', '\\']) {
      for (const path of [
        `${first}${second}server${first}share`,
        `${first}${second}?${first}UNC${second}server${first}share`,
        `${first}${second}?${first}C:${second}mascots`,
        `${first}${second}.${first}pipe${second}mascots`,
        ...['??', 'GLOBAL??', 'Device', 'GLOBALROOT', 'DosDevices'].map((namespace) => `${first}${namespace}${second}C:${first}mascots`),
      ]) expect(plugin.isLocalPackDirectory(path)).toBe(false);
    }
  }
});

test('offline directory preflight accepts local drive-absolute and POSIX paths', () => {
  for (const path of ['C:\\GXDE\\mascots', 'D:/GXDE/mascots', '/var/lib/gxde/mascots', 'packs/community']) {
    expect(plugin.isLocalPackDirectory(path)).toBe(true);
  }
  for (const path of ['C:relative', 'https://server/mascots', 'file:///mascots', '\0', '', null]) {
    expect(plugin.isLocalPackDirectory(path)).toBe(false);
  }
});

test.skipIf(process.platform === 'win32')('FIFO replacement is rejected without waiting for a writer', async () => {
  const box = await sandbox();
  const approved = await approval(box);
  const file = join(box.directory, 'art/light.png');
  await rm(file);
  const created = spawnSync('mkfifo', [file]);
  expect(created.status).toBe(0);
  const app = await mount({ root: box.sandbox, packs: [approved], selectedId: base.id });
  absent(app.service().current);
  expect(reason(app.service().current)).toBe('path');
});
});
