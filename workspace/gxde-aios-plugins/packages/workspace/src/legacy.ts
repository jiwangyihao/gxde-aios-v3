import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { copyFile, link, lstat, mkdir, open, readFile, readdir, realpath, unlink, writeFile } from 'node:fs/promises';
import type { FileHandle } from 'node:fs/promises';
import { basename, dirname, join, relative, sep } from 'node:path';

const hash = (bytes: Uint8Array | string) => createHash('sha256').update(bytes).digest('hex');
function checkDigest(id: string, actual: string) {
  if (actual !== id) throw new Error('Legacy archive integrity mismatch');
}

/** Hash the exact snapshot (not decoded JSON), with bounded memory even on recovery to another volume. */
async function verifySnapshot(path: string, id: string, output?: FileHandle): Promise<number> {
  const src = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
  try {
    if (!(await src.stat()).isFile()) throw new Error('Legacy archive is not a regular file');
    const digest = createHash('sha256');
    let size = 0;
    for await (const chunk of src.createReadStream()) {
      digest.update(chunk);
      if (output) await output.writeFile(chunk);
      size += chunk.length;
    }
    checkDigest(id, digest.digest('hex'));
    return size;
  } finally { await src.close(); }
}
const obj = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === 'object' && !Array.isArray(x);
export interface LegacyMessage extends Record<string, unknown> { role: 'system' | 'user' | 'assistant'; content: string }
export interface LegacyConversation extends Record<string, unknown> { id: string; title: string; messages: LegacyMessage[] }
export interface LegacyStore extends Record<string, unknown> {
  conversations?: LegacyConversation[];
  workspaces?: {path: string; sessions: LegacyConversation[]}[];
}
function isChat(x: unknown): x is LegacyConversation {
  return obj(x) && typeof x.id === 'string' && x.id.length > 0 && typeof x.title === 'string' &&
    Array.isArray(x.messages) && x.messages.every(m => obj(m) && (m.role === 'system' || m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string');
}
/** See ChatBridge::loadConversations and useChat's v1 save effect. Preserve unknown fields, not just text. */
function decode(bytes: Uint8Array): LegacyStore {
  const x: unknown = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  if (!obj(x) || (x.version !== undefined && x.version !== 1) || (x.workspaces === undefined && x.conversations === undefined) ||
      (x.conversations !== undefined && !(Array.isArray(x.conversations) && x.conversations.every(isChat))) ||
      (x.workspaces !== undefined && !(Array.isArray(x.workspaces) && x.workspaces.every(w => obj(w) && typeof w.path === 'string' && w.path.length > 0 && Array.isArray(w.sessions) && w.sessions.every(isChat))))) {
    throw new TypeError('Invalid GXDE chat.json v1; nothing imported');
  }
  return x as LegacyStore;
}
export class LegacyArchive {
  readonly #dir: string;
  constructor(root: string, hostId: string) { this.#dir = join(root, hash(hostId)); }
  #file(id: string) {
    if (!/^[a-f0-9]{64}$/.test(id)) throw new TypeError('Invalid archive digest');
    return join(this.#dir, id + '.json');
  }
  /** Explicit local import. No original id becomes a live DSH session, tool call or permission. */
  async importFile(source: string) {
    const bytes = await readFile(source), store = decode(bytes), id = hash(bytes);
    await mkdir(this.#dir, { recursive: true, mode: 0o700 });
    const tmp = join(this.#dir, randomUUID() + '.tmp');
    await writeFile(tmp, bytes, { flag: 'wx', mode: 0o600 });
    let added = true;
    try { await link(tmp, this.#file(id)); }
    catch (e) {
      if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e;
      await verifySnapshot(this.#file(id), id);
      added = false;
    }
    finally { await unlink(tmp); }
    return { id, added, conversations: (store.conversations?.length ?? 0) + (store.workspaces ?? []).reduce((n, w) => n + w.sessions.length, 0) };
  }
  async list(): Promise<string[]> {
    try { return (await readdir(this.#dir)).filter(s => /^[a-f0-9]{64}\.json$/.test(s)).map(s => s.slice(0,64)).sort(); }
    catch (e) { if ((e as NodeJS.ErrnoException).code === 'ENOENT') return []; throw e; }
  }
  async read(id: string): Promise<LegacyStore> {
    const bytes = await readFile(this.#file(id));
    checkDigest(id, hash(bytes));
    return decode(bytes);
  }
  /** Export a verified, independent byte copy. Never replace or follow an existing destination. */
  async restoreFile(id: string, destination: string): Promise<{ id: string; bytes: number }> {
    const source = this.#file(id);
    const leaf = basename(destination);
    if (!leaf || leaf === '.' || leaf === '..' || destination.endsWith(sep) || destination.endsWith('/')) {
      throw new TypeError('A new destination file is required');
    }
    const parent = await realpath(dirname(destination)), target = join(parent, leaf);
    const root = await realpath(dirname(this.#dir));
    if (/^[0-9a-f]{64}$/i.test(relative(root, target).split(sep)[0])) {
      throw new Error('Choose a recovery file outside the managed archive');
    }
    // Fast refusal for existing files (including dangling symlinks). Publication below still
    // excludes a competing creator that wins after this check.
    const existing = await lstat(target).catch((error: NodeJS.ErrnoException) => {
      if (error.code !== 'ENOENT') throw error;
    });
    if (existing) throw Object.assign(new Error('Recovery target already exists'), { code: 'EEXIST' });
    // Stage beside the destination, not as a hard link to the archive: editing the restored
    // file must never change this snapshot. Publish only after the last byte verifies.
    const temp = join(parent, '.gxde-chat-restore-' + randomUUID() + '.tmp');
    const out = await open(temp, 'wx', 0o600);
    try {
      let bytes: number;
      try { bytes = await verifySnapshot(source, id, out); await out.sync(); }
      finally { await out.close(); }
      try { await link(temp, target); }
      catch (error) {
        // Some removable volumes cannot hard-link. The native exclusive copy still refuses
        // any existing target; EEXIST is never a reason to retry or overwrite it.
        const code = (error as NodeJS.ErrnoException).code;
        if (code !== 'ENOTSUP' && code !== 'EOPNOTSUPP' && code !== 'EPERM' && code !== 'ENOSYS') throw error;
        await copyFile(temp, target, constants.COPYFILE_EXCL);
      }
      return { id, bytes };
    } finally { await unlink(temp); }
  }
  /** Removes only the imported snapshot; never touches chat.json or a native session. */
  forget(id: string) { return unlink(this.#file(id)); }
}
