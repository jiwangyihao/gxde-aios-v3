import { createHash, randomUUID } from 'node:crypto';
import { closeSync, constants, existsSync, fstatSync, fsyncSync, mkdirSync, openSync, readFileSync, readSync, readdirSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { acquireWriterLock } from '@gxde-aios/plugin-kit/writer-lock';
import { PortalError } from './types.js';
import type { MigrationReport, PortalConfig, PortalScope, PortalSnapshot, StagedItem } from './types.js';
import { isRecord } from './type-guard.js';


export class StagingCapacityError extends PortalError {
  constructor(readonly maxItems: number) { super('limit', 'Staging item limit reached; remove items explicitly.'); }
}

export interface Limits {
  maxItems: number;
  maxScopes: number;
  maxBlobBytes: number;
  maxTextBytes: number;
  maxStoredBytes: number;
}

export interface ImportStamp {
  key: string;
  imported: number;
  deduplicated: number;
  skipped: MigrationReport['skipped'];
  /** Imported or deduplicated source IDs remain complete even after a user deletes the target item. */
  completed?: string[];
}

export interface State {
  version: 1;
  hostId: string;
  buckets: PortalSnapshot[];
  imports: ImportStamp[];
}

export const digest = (bytes: Uint8Array | string): string => createHash('sha256').update(bytes).digest('hex');
export const scopeKey = (scope: PortalScope): string => JSON.stringify([scope.hostId, scope.workspaceId, scope.sessionId]);
export const sameScope = (a: PortalScope, b: PortalScope): boolean => scopeKey(a) === scopeKey(b);
export const errorCode = (error: unknown): string | undefined => isRecord(error) && typeof error.code === 'string' ? error.code : undefined;
const hashPattern = /^[a-f0-9]{64}$/;
const identifier = (value: unknown): value is string => typeof value === 'string' && value.length > 0 && value.length <= 1024 && !value.includes('\0');

export function validateScope(scope: PortalScope, hostId: string): void {
  if (!scope || scope.hostId !== hostId || !identifier(scope.hostId)
    || !(scope.workspaceId === null || identifier(scope.workspaceId))
    || !(scope.sessionId === null || identifier(scope.sessionId))) {
    throw new PortalError('scope', 'Scope must match the bound host and contain explicit workspace/session identifiers or null.');
  }
}

export function defaultDataDir(): string {
  if (process.env.DSH_HOME) return join(process.env.DSH_HOME, 'gxde', 'portal');
  return join(process.env.XDG_DATA_HOME || join(homedir(), '.local', 'share'), 'gxde-aios', 'portal');
}

export function resolveLimits(config: PortalConfig): Limits {
  const limits: Limits = {
    maxItems: config.maxItems ?? 200,
    maxScopes: config.maxScopes ?? 1000,
    maxBlobBytes: config.maxBlobBytes ?? 30 * 1024 * 1024,
    maxTextBytes: config.maxTextBytes ?? 1024 * 1024,
    maxStoredBytes: config.maxStoredBytes ?? 256 * 1024 * 1024,
  };
  for (const [key, value] of Object.entries(limits)) {
    if (!Number.isSafeInteger(value) || value <= 0) throw new PortalError('invalid', `${key} must be a positive safe integer.`);
  }
  return limits;
}

function validItem(value: unknown): value is StagedItem {
  if (!isRecord(value) || !identifier(value.id) || !['text', 'image', 'file'].includes(String(value.kind))
    || typeof value.name !== 'string' || typeof value.mediaType !== 'string'
    || typeof value.pinned !== 'boolean' || typeof value.checked !== 'boolean'
    || !Number.isSafeInteger(value.createdAt) || !Number.isSafeInteger(value.updatedAt)) return false;
  if (value.sourcePath !== undefined && typeof value.sourcePath !== 'string') return false;
  if (value.legacy !== undefined && (!isRecord(value.legacy) || typeof value.legacy.stagingPath !== 'string' || typeof value.legacy.id !== 'string')) return false;
  if (value.kind === 'text') return typeof value.text === 'string' && value.blob === undefined;
  return value.text === undefined && isRecord(value.blob) && typeof value.blob.sha256 === 'string'
    && hashPattern.test(value.blob.sha256) && Number.isSafeInteger(value.blob.byteLength) && Number(value.blob.byteLength) >= 0;
}

export function validateState(state: unknown, hostId: string): State {
  if (!isRecord(state) || state.version !== 1 || state.hostId !== hostId || !Array.isArray(state.buckets) || !Array.isArray(state.imports)) {
    throw new PortalError('corrupt', 'Unrecognized portal index; refusing to overwrite it.');
  }
  const keys = new Set<string>();
  for (const bucket of state.buckets) {
    if (!isRecord(bucket) || !isRecord(bucket.scope) || !Number.isSafeInteger(bucket.revision) || Number(bucket.revision) < 0
      || !Array.isArray(bucket.items) || !bucket.items.every(validItem)) throw new PortalError('corrupt', 'Invalid portal scope or item.');
    validateScope(bucket.scope as unknown as PortalScope, hostId);
    const key = scopeKey(bucket.scope as unknown as PortalScope);
    if (keys.has(key) || new Set(bucket.items.map((item) => item.id)).size !== bucket.items.length) throw new PortalError('corrupt', 'Duplicate scope or item identity.');
    keys.add(key);
  }
  for (const stamp of state.imports) {
    if (!isRecord(stamp) || typeof stamp.key !== 'string' || !Number.isSafeInteger(stamp.imported)
      || !Number.isSafeInteger(stamp.deduplicated) || !Array.isArray(stamp.skipped)
      || !stamp.skipped.every((row: unknown) => isRecord(row) && Number.isSafeInteger(row.index) && typeof row.id === 'string' && typeof row.reason === 'string'
        && (row.name === undefined || typeof row.name === 'string') && (row.uri === undefined || typeof row.uri === 'string'))
      || (stamp.completed !== undefined && (!Array.isArray(stamp.completed) || !stamp.completed.every(identifier)
        || new Set(stamp.completed).size !== stamp.completed.length))) {
      throw new PortalError('corrupt', 'Invalid migration ledger.');
    }
  }
  return state as unknown as State;
}

function atomicWrite(path: string, bytes: string | Uint8Array): void {
  const temporary = `${path}.${randomUUID()}.tmp`;
  const fd = openSync(temporary, 'wx', 0o600);
  try {
    writeFileSync(fd, bytes);
    fsyncSync(fd);
  } catch (error) {
    unlinkSync(temporary);
    throw error;
  } finally {
    closeSync(fd);
  }
  try {
    renameSync(temporary, path);
  } catch (error) {
    unlinkSync(temporary);
    throw error;
  }
}

function syncDirectory(path: string): void {
  // Windows FlushFileBuffers cannot flush a read-only directory handle.
  // atomicWrite still syncs each writable file before replacing its destination.
  if (process.platform === 'win32') return;
  const fd = openSync(path, 'r');
  try { fsyncSync(fd); } finally { closeSync(fd); }
}

/** SQLite's exclusive transaction holds an OS-released lock for the entire writer lifetime. */
export class PortalStorage {
  readonly root: string;
  readonly blobDir: string;
  readonly limits: Limits;
  #state?: State;
  #releaseLock?: () => void;
  #closed = false;

  constructor(dataDir: string, readonly hostId: string, config: PortalConfig, readonly follower = false) {
    validateScope({ hostId, workspaceId: null, sessionId: null }, hostId);
    this.limits = resolveLimits(config);
    this.root = join(resolve(dataDir), 'hosts', digest(hostId));
    this.blobDir = join(this.root, 'blobs');
    if (follower) return; // Only the authenticated writer creates, collects or commits files.
    mkdirSync(this.blobDir, { recursive: true, mode: 0o700 });
    this.#releaseLock = acquireWriterLock(join(this.root,'writer.sqlite'), () => new PortalError('busy','This host portal store already has a live writer.'));
    try {
      this.#state = this.readIndex();
      // Keep unreadable originals in the index; validate their CAS bytes only when
      // requested so one damaged attachment cannot hide or block unrelated items.
      this.collectGarbage();
      for (const filename of readdirSync(this.root)) {
        if (/^index\.json\.[0-9a-f-]+\.tmp$/.test(filename)) unlinkSync(join(this.root, filename));
      }
    } catch (error) {
      this.close();
      throw error;
    }
  }


  private readIndex(): State {
    const index = join(this.root, 'index.json');
    try { return validateState(JSON.parse(readFileSync(index, 'utf8')), this.hostId); }
    catch (error) {
      if (errorCode(error) !== 'ENOENT') throw error;
      return { version: 1, hostId: this.hostId, buckets: [], imports: [] };
    }
  }

  get state(): State { return this.#state ?? this.readIndex(); }

  blobPath(hash: string): string {
    if (!hashPattern.test(hash)) throw new PortalError('invalid', 'Invalid content hash.');
    return join(this.blobDir, hash);
  }

  /** A reference-only send still verifies the saved original. Do not allocate its full body for a hint. */
  verifyBlob(item: StagedItem): void { this.readVerified(item,false); }

  readBytes(item: StagedItem): Buffer { return this.readVerified(item,true); }

  /** Inert display only. The whole original still has to match its digest, including bytes outside the preview. */
  readHeaderHex(item: StagedItem): string { return this.readVerified(item,32).toString('hex'); }

  private readVerified(item: StagedItem, retain: true | number): Buffer;
  private readVerified(item: StagedItem, retain: false): void;
  private readVerified(item: StagedItem, retain: boolean | number): Buffer | void {
    if (!item.blob) throw new PortalError('invalid', 'Text has no binary attachment.');
    const { byteLength, sha256 }=item.blob;
    const corrupt=()=>new PortalError('corrupt', 'Stored original failed integrity verification: '+item.id);
    let fd: number | undefined;
    try {
      fd=openSync(this.blobPath(sha256),constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
      const stat=fstatSync(fd);
      if (!stat.isFile() || stat.size!==byteLength) throw corrupt();
      const kept = retain === true ? byteLength : retain === false ? 0 : Math.min(retain,byteLength);
      // Protect the retained prefix; reuse the rest of this buffer for streaming the checksum.
      const buffer=Buffer.allocUnsafe(kept + Math.min(64*1024,byteLength-kept));
      const hash=createHash('sha256');
      for(let pos=0;pos<byteLength;) {
        const offset=Math.min(pos,kept), count=Math.min(buffer.length-offset,byteLength-pos);
        const n=readSync(fd,buffer,offset,count,pos); if(!n) throw corrupt();
        hash.update(buffer.subarray(offset,offset+n)); pos+=n;
      }
      if (fstatSync(fd).size!==byteLength || hash.digest('hex')!==sha256) throw corrupt();
      if (retain !== false) return kept===buffer.length ? buffer : buffer.subarray(0,kept);
    } catch(error) {
      if (errorCode(error)==='ENOENT') throw new PortalError('missing','Stored blob is missing for item '+item.id+'.');
      throw error;
    } finally { if(fd!==undefined) closeSync(fd); }
  }

  commit(next: State, blobs: ReadonlyMap<string, Uint8Array> = new Map()): void {
    if (this.#closed || this.follower) throw new PortalError('closed', 'This process cannot write the portal store.');
    if (next.buckets.length > this.limits.maxScopes) throw new PortalError('limit', 'Scope limit reached.');
    let total = 0;
    const unique = new Map<string, number>();
    for (const bucket of next.buckets) {
      if (bucket.items.length > this.limits.maxItems) throw new StagingCapacityError(this.limits.maxItems);
      for (const item of bucket.items) {
        if (item.blob) unique.set(item.blob.sha256, item.blob.byteLength);
        else total += Buffer.byteLength(item.text!, 'utf8');
      }
    }
    for (const size of unique.values()) total += size;
    if (total > this.limits.maxStoredBytes) throw new PortalError('limit', 'Host storage byte limit reached.');
    try {
      for (const [hash, bytes] of blobs) {
        if (!unique.has(hash)) continue;
        const path = this.blobPath(hash);
        if (!existsSync(path)) atomicWrite(path, bytes);
        else if (!readFileSync(path).equals(bytes)) throw new PortalError('corrupt', 'Existing content-addressed blob differs from its content.');
      }
      syncDirectory(this.blobDir);
      atomicWrite(join(this.root, 'index.json'), JSON.stringify(next));
      this.#state = next;
      syncDirectory(this.root);
    } finally {
      this.collectGarbage();
    }
  }

  private collectGarbage(): void {
    const referenced = new Set(this.state.buckets.flatMap((bucket) => bucket.items.flatMap((item) => item.blob ? [item.blob.sha256] : [])));
    for (const filename of readdirSync(this.blobDir)) {
      if ((hashPattern.test(filename) && !referenced.has(filename)) || /^[a-f0-9]{64}\.[0-9a-f-]+\.tmp$/.test(filename)) unlinkSync(join(this.blobDir, filename));
    }
  }

  close(): void {
    if (this.#closed) return;
    this.#closed = true;
    this.#releaseLock?.();
  }
}
