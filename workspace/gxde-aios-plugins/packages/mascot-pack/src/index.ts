import type { Context } from '@deepseek-ai/cordis';
import { openPack } from './files.js';
import type { ReaderMode } from './files.js';
import { limits, PackError, parseManifest, requirePack, sameCredits, text } from './manifest.js';
import type { AssetDeclaration, MascotManifest, Problem, Theme } from './manifest.js';
import { validatePng } from './png.js';

export const name = 'gxde-plugin-mascot-pack';
export type { AssetDeclaration, MascotManifest, Theme } from './manifest.js';
export { isLocalPackDirectory } from './files.js';

/** Trusted host policy, not fields in mascot.json and not a new wire format.
 * Approval pins every image and local notice, plus the exact manifest bytes.
 * Nothing shipped by this plugin is an approved community artwork. */
export interface ApprovedPack {
  readonly id: string;
  /** Absolute or root-relative directory, strictly below Config.root. */
  readonly directory: string;
  readonly manifestSha256: string;
  readonly approval: string;
  readonly files: Readonly<Record<string, string>>;
}

export interface Preferences {
  readonly selectedId: string | null;
  readonly enabled: boolean;
  readonly theme: Theme;
}

export interface Config extends Partial<Preferences> {
  /** No default root, research discovery, recursive scanning or network loads. */
  readonly root?: string;
  readonly packs?: readonly ApprovedPack[];
  /** auto retains Linux procfs fencing; portable always uses identity proofs. */
  readonly reader?: ReaderMode;
}

export interface AssetInfo extends AssetDeclaration {
  readonly sha256: string;
  readonly bytes: number;
  readonly width: number;
  readonly height: number;
  /** Exact bounded UTF-8 notice; render as text, never HTML or Markdown. */
  readonly licenseText?: string;
}

export interface PackInfo {
  readonly manifest: MascotManifest;
  readonly approval: string;
  readonly assets: Readonly<Record<Theme, AssetInfo>>;
}

export type Selection = Preferences & (
  | { readonly status: 'active'; readonly visible: true; readonly image: Blob; readonly credits: AssetInfo; readonly pack: PackInfo }
  | {
      readonly status: 'none'; readonly visible: false; readonly image: null; readonly credits: null;
      readonly reason: Problem | 'unselected' | 'disabled' | 'loading' | 'disposed';
      readonly detail?: string;
    }
);

export interface MascotPackService {
  readonly current: Selection;
  list(): Promise<readonly PackInfo[]>;
  /** Selection never changes the enabled preference. */
  select(id: string | null): Promise<Selection>;
  disable(): Promise<Selection>;
  enable(): Promise<Selection>;
  setTheme(theme: Theme): Promise<Selection>;
  refresh(): Promise<Selection>;
}

declare module '@deepseek-ai/cordis' {
  interface Context { gxdeMascotPack: MascotPackService }
  interface Events { 'gxde/mascot-pack-changed'(selection: Selection): void }
}

interface LoadedPack {
  readonly info: PackInfo;
  readonly images: Readonly<Record<Theme, Blob>>;
}

const cancelled = Symbol('cancelled pack load');

function hash(value: unknown): string {
  requirePack(typeof value === 'string' && /^[a-f0-9]{64}$/i.test(value), 'unapproved', 'Approval needs an exact SHA-256');
  return value.toLowerCase();
}


function fileProblem(error: unknown): PackError | undefined {
  if (error instanceof PackError) return error;
  if (error === null || typeof error !== 'object' || !('code' in error)) return;
  switch (error.code) {
    case 'ENOENT':
    case 'ENOTDIR': return new PackError('missing', 'Pack file is missing');
    case 'ELOOP':
    case 'ENAMETOOLONG': return new PackError('path', 'Unsafe pack file path');
    case 'EACCES':
    case 'EPERM':
    case 'EIO':
    case 'EMFILE':
    case 'ENFILE': return new PackError('unreadable', 'Pack file cannot be read');
    case 'ENOTSUP':
    case 'EOPNOTSUPP':
    case 'ENOSYS':
    case 'EINVAL': return new PackError('unreadable', 'Filesystem cannot safely open pack files');
  }
}


function decodeNotice(bytes: Buffer): string {
  let notice: string;
  try {
    notice = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (error) {
    if (!(error instanceof TypeError)) throw error;
    throw new PackError('invalid', 'License notice must be UTF-8');
  }
  requirePack(notice.trim().length > 0 && !/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(notice), 'invalid', 'License notice must be nonempty plain text');
  return notice;
}

async function loadPack(rootPath: string | undefined, approved: ApprovedPack, mode: ReaderMode, check: () => void): Promise<LoadedPack> {
  check();
  const manifestHash = hash(approved.manifestSha256);
  const approval = text(approved.approval, 'approval');
  requirePack(approved.files && typeof approved.files === 'object' && !Array.isArray(approved.files), 'unapproved', 'Per-file hashes are required');
  const reader = await openPack(rootPath, approved.directory, mode);
  try {
    const { bytes } = await reader.read('mascot.json', limits.jsonBytes, manifestHash, check);
    const manifest = parseManifest(bytes);
    requirePack(manifest.id === approved.id, 'integrity', 'Pack id disagrees with approval');
    const files = new Set<string>();
    for (const asset of Object.values(manifest.assets)) {
      files.add(asset.path);
      if (asset.licenseFile) files.add(asset.licenseFile);
    }
    requirePack(Object.keys(approved.files).length === files.size && [...files].every((path) => Object.hasOwn(approved.files, path)), 'unapproved', 'Approval must cover exactly all images and notices');
    const loaded = new Map<string, { bytes: Buffer<ArrayBuffer>; canonical: string; digest: string }>();
    const read = async (file: string, cap: number) => {
      const cached = loaded.get(file);
      if (cached) return cached;
      const digest = hash(approved.files[file]);
      const result = await reader.read(file, cap, digest, check);
      const value = { ...result, digest };
      loaded.set(file, value);
      return value;
    };
    const infos = {} as Record<Theme, AssetInfo>;
    const images = {} as Record<Theme, Blob>;
    const canonicalImages = new Map<string, { declaration: AssetDeclaration; image: Blob; width: number; height: number }>();
    for (const theme of ['light', 'dark'] as const) {
      const declaration = manifest.assets[theme];
      const imageFile = await read(declaration.path, limits.imageBytes);
      let image = canonicalImages.get(imageFile.canonical);
      if (image) {
        requirePack(sameCredits(image.declaration, declaration), 'invalid', 'One canonical image has conflicting per-file credits');
      } else {
        const dimensions = validatePng(imageFile.bytes);
        image = { declaration, image: new Blob([imageFile.bytes], { type: 'image/png' }), ...dimensions };
        canonicalImages.set(imageFile.canonical, image);
      }
      const licenseText = declaration.licenseFile === undefined ? undefined : decodeNotice((await read(declaration.licenseFile, limits.noticeBytes)).bytes);
      check();
      images[theme] = image.image;
      infos[theme] = Object.freeze({ ...declaration, sha256: imageFile.digest, bytes: imageFile.bytes.length, width: image.width, height: image.height, ...(licenseText === undefined ? {} : { licenseText }) });
    }
    await reader.accept();
    check();
    return { info: Object.freeze({ manifest, approval, assets: Object.freeze(infos) }), images: Object.freeze(images) };
  } finally {
    await reader.close?.();
  }
}

function preferences(config: Partial<Preferences>): Preferences {
  return Object.freeze({ selectedId: config.selectedId ?? null, enabled: config.enabled ?? true, theme: config.theme ?? 'light' });
}

class MascotPacks implements MascotPackService {
  #packs: ReadonlyMap<string, ApprovedPack | null>;
  #preferences = preferences({});
  #current: Selection = Object.freeze({ ...this.#preferences, status: 'none', visible: false, image: null, credits: null, reason: 'unselected' });
  #revision = 0;
  #disposed = false;

  constructor(
    private readonly root: string | undefined,
    private readonly reader: ReaderMode,
    packs: readonly ApprovedPack[],
    private readonly save: (update: Partial<Preferences>) => Promise<void>,
    private readonly changed: (selection: Selection) => void,
  ) {
    requirePack(Array.isArray(packs), 'invalid', 'packs must be an explicit approval list');
    const entries = new Map<string, ApprovedPack | null>();
    for (const pack of packs) {
      const id = text(pack.id, 'approved id');
      // Ambiguous ids are never advertised; unrelated approved packs still work.
      entries.set(id, entries.has(id) ? null : pack);
    }
    this.#packs = entries;
  }

  get current(): Selection { return this.#current; }

  #publish(selection: Selection): void {
    this.#current = Object.freeze(selection);
    this.changed(this.#current);
  }

  #none(reason: Extract<Selection, { status: 'none' }>['reason'], detail?: string): void {
    this.#publish({ ...this.#preferences, status: 'none', visible: false, image: null, credits: null, reason, ...(detail === undefined ? {} : { detail }) });
  }

  async restore(value: Preferences): Promise<void> {
    if (this.#disposed) return;
    this.#preferences = value;
    const revision = ++this.#revision;
    if (!value.enabled) { this.#none('disabled'); return; }
    if (value.selectedId === null) { this.#none('unselected'); return; }
    const approved = this.#packs.get(value.selectedId);
    if (!approved) { this.#none(approved === null ? 'invalid' : 'missing'); return; }
    if (value.theme !== 'light' && value.theme !== 'dark') { this.#none('invalid', 'Unsupported theme'); return; }
    this.#none('loading');
    const check = () => { if (this.#disposed || revision !== this.#revision) throw cancelled; };
    try {
      const loaded = await loadPack(this.root, approved, this.reader, check);
      check();
      this.#publish({ ...value, status: 'active', visible: true, image: loaded.images[value.theme], credits: loaded.info.assets[value.theme], pack: loaded.info });
    } catch (error) {
      if (error === cancelled || this.#disposed || revision !== this.#revision) return;
      const problem = fileProblem(error);
      if (!problem) throw error;
      this.#none(problem.code, problem.message);
    }
  }

  async list(): Promise<readonly PackInfo[]> {
    if (this.#disposed) return [];
    const results: PackInfo[] = [];
    const check = () => { if (this.#disposed) throw cancelled; };
    for (const approved of this.#packs.values()) {
      if (!approved) continue;
      try {
        const loaded = await loadPack(this.root, approved, this.reader, check);
        check();
        results.push(loaded.info);
      } catch (error) {
        if (error === cancelled) return [];
        if (!fileProblem(error)) throw error;
      }
    }
    return Object.freeze(results);
  }

  async #update(update: Partial<Preferences>): Promise<Selection> {
    if (!this.#disposed) await this.save(update);
    return this.#current;
  }

  select(id: string | null): Promise<Selection> { return this.#update({ selectedId: id }); }
  disable(): Promise<Selection> { return this.#update({ enabled: false }); }
  enable(): Promise<Selection> { return this.#update({ enabled: true }); }
  setTheme(theme: Theme): Promise<Selection> { return this.#update({ theme }); }

  async refresh(): Promise<Selection> {
    await this.restore(this.#preferences);
    return this.#current;
  }

  dispose(): void {
    this.#disposed = true;
    this.#revision++;
    this.#none('disposed');
  }
}

/** W2 HANDOFF: zero approved distributable community images. An empty config
 * stays image-free. Cordis's real config-update/commit lifecycle persists user
 * selection, theme and the independent enabled flag through the host loader. */
export async function apply(ctx: Context, config: Config = {}): Promise<() => void> {
  const service = new MascotPacks(
    config.root,
    config.reader ?? 'auto',
    config.packs ?? [],
    async (update) => { await ctx.fiber.update({ ...(ctx.fiber.rawConfig as Config | undefined), ...update }); },
    (selection) => ctx.emit('gxde/mascot-pack-changed', selection),
  );
  // Cordis scopes internal/update listeners to their owning fiber already;
  // traced Fiber proxies do not have cross-context reference identity.
  ctx.on('internal/update', (updated: Config, next) => {
    if (updated.root !== config.root || updated.packs !== config.packs || updated.reader !== config.reader) return next();
    return service.restore(preferences(updated));
  });
  await service.restore(preferences(config));
  ctx.provide('gxdeMascotPack', service);
  return () => service.dispose();
}
