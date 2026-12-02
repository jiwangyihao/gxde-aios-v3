import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import type { BigIntStats } from 'node:fs';
import { lstat, open, realpath, stat } from 'node:fs/promises';
import type { FileHandle } from 'node:fs/promises';
import { isAbsolute, relative, resolve, sep } from 'node:path';
import { requirePack } from './manifest.js';

export type ReaderMode = 'auto' | 'portable';

export interface VerifiedFile {
  readonly bytes: Buffer<ArrayBuffer>;
  readonly canonical: string;
}

export interface PackReader {
  read(file: string, cap: number, sha256: string, check: () => void): Promise<VerifiedFile>;
  /** Re-prove every path and identity immediately before accepting a pack. */
  accept(): Promise<void>;
  close?: () => Promise<void>;
}

interface Boundary {
  rootInput: string;
  root: string;
  rootIdentity: BigIntStats;
  packInput: string;
  pack: string;
  packIdentity: BigIntStats;
}

interface Snapshot {
  requested: string;
  canonical: string;
  identity: BigIntStats;
}

const directoryFlags = constants.O_RDONLY | (constants.O_DIRECTORY ?? 0) | (constants.O_NOFOLLOW ?? 0);
const fileFlags = constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0);

function contained(parent: string, child: string): boolean {
  const part = relative(parent, child);
  return part !== '' && part !== '..' && !part.startsWith(`..${sep}`) && !isAbsolute(part);
}

/** Pure lexical preflight, with no filesystem I/O. Containment and identity
 * proofs are still required after this check. Reject namespace lookalikes on
 * every OS, including UNC and DOS/NT device paths with mixed separators. */
export function isLocalPackDirectory(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && !value.includes('\0') &&
    !/^[\\/]{2}/.test(value) &&
    !/^[\\/](?:\?\?|GLOBAL\?\?|Device|GLOBALROOT|DosDevices)(?:[\\/]|$)/i.test(value) &&
    (!/^[a-z][a-z0-9+.-]*:/i.test(value) || /^[a-z]:[\\/]/i.test(value));
}

function identifiable(value: BigIntStats): void {
  // Some virtual/network filesystems do not provide useful file identities.
  // No guessed inode, path-only proof, or unverified fallback is acceptable.
  requirePack(typeof value.dev === 'bigint' && value.dev >= 0n && typeof value.ino === 'bigint' && value.ino > 0n, 'path', 'Filesystem cannot prove a stable file identity');
}

function sameIdentity(a: BigIntStats, b: BigIntStats): boolean {
  identifiable(a);
  identifiable(b);
  return a.dev === b.dev && a.ino === b.ino;
}

function regular(value: BigIntStats): void {
  identifiable(value);
  requirePack(value.isFile() && value.nlink === 1n, 'path', 'Pack members must be regular files with exactly one hard link');
}

function unchanged(a: BigIntStats, b: BigIntStats): void {
  regular(a);
  regular(b);
  requirePack(sameIdentity(a, b) && a.size === b.size && a.mtimeNs === b.mtimeNs && a.ctimeNs === b.ctimeNs, 'integrity', 'Pack file identity or contents changed while reading');
}

async function directoryIdentity(path: string): Promise<BigIntStats> {
  const value = await lstat(path, { bigint: true });
  identifiable(value);
  requirePack(value.isDirectory(), 'path', 'Pack boundary must be a real directory');
  return value;
}

async function proveBoundary(boundary: Boundary): Promise<void> {
  requirePack(await realpath(boundary.rootInput) === boundary.root && await realpath(boundary.packInput) === boundary.pack, 'path', 'Configured pack boundary changed');
  requirePack(await realpath(boundary.root) === boundary.root && await realpath(boundary.pack) === boundary.pack, 'path', 'Canonical pack boundary changed');
  const root = await directoryIdentity(boundary.root);
  const pack = await directoryIdentity(boundary.pack);
  requirePack(sameIdentity(root, boundary.rootIdentity) && sameIdentity(pack, boundary.packIdentity), 'path', 'Pack directory identity changed');
}

async function proveFile(boundary: Boundary, snapshot: Snapshot): Promise<void> {
  await proveBoundary(boundary);
  requirePack(await realpath(snapshot.requested) === snapshot.canonical && await realpath(snapshot.canonical) === snapshot.canonical && contained(boundary.pack, snapshot.canonical), 'path', 'Pack file path changed or escaped');
  unchanged(snapshot.identity, await lstat(snapshot.canonical, { bigint: true }));
}

async function snapshotFile(boundary: Boundary, file: string): Promise<Snapshot> {
  await proveBoundary(boundary);
  const requested = resolve(boundary.pack, file);
  requirePack(contained(boundary.pack, requested), 'path', 'Pack file path escapes');
  const canonical = await realpath(requested);
  requirePack(contained(boundary.pack, canonical), 'path', 'Pack file symlink escapes');
  const identity = await lstat(canonical, { bigint: true });
  regular(identity);
  return { requested, canonical, identity };
}

/** On Linux, walk real canonical components relative to open directory FDs.
 * O_NOFOLLOW protects every component, not only the leaf. This path is never
 * retried through the portable reader after a containment or open failure. */
async function openContained(parent: FileHandle, parentPath: string, canonical: string, flags: number): Promise<FileHandle> {
  requirePack(contained(parentPath, canonical), 'path', 'Pack path escapes its directory');
  const parts = relative(parentPath, canonical).split(sep);
  const opened: FileHandle[] = [];
  let current = parent;
  try {
    for (let i = 0; i < parts.length; i++) {
      const handle = await open(`/proc/self/fd/${current.fd}/${parts[i]}`, i === parts.length - 1 ? flags : directoryFlags);
      opened.push(handle);
      current = handle;
    }
    requirePack(await realpath(`/proc/self/fd/${current.fd}`) === canonical, 'path', 'Pack path changed while opening');
    opened.pop();
    return current;
  } finally {
    for (const handle of opened.reverse()) await handle.close();
  }
}

async function hasProcFd(mode: ReaderMode): Promise<boolean> {
  if (mode === 'portable' || process.platform !== 'linux') return false;
  try {
    return (await stat('/proc/self/fd')).isDirectory();
  } catch (error) {
    if (error && typeof error === 'object' && 'code' in error && (error.code === 'ENOENT' || error.code === 'ENOTDIR')) return false;
    throw error;
  }
}

async function verifiedRead(boundary: Boundary, snapshot: Snapshot, handle: FileHandle, cap: number, sha256: string, check: () => void): Promise<VerifiedFile> {
  const identity = await handle.stat({ bigint: true });
  unchanged(snapshot.identity, identity);
  requirePack(identity.size > 0n && identity.size <= BigInt(cap), 'size', 'Pack file byte limit exceeded');
  await proveFile(boundary, snapshot);
  unchanged(identity, await handle.stat({ bigint: true }));
  check();
  const size = Number(identity.size);
  const bytes = Buffer.allocUnsafe(size + 1);
  let length = 0;
  while (length < bytes.length) {
    const result = await handle.read(bytes, length, bytes.length - length, null);
    check();
    if (!result.bytesRead) break;
    length += result.bytesRead;
  }
  requirePack(length === size, 'integrity', 'Pack file changed size while reading');
  unchanged(identity, await handle.stat({ bigint: true }));
  await proveFile(boundary, snapshot);
  check();
  const verified = bytes.subarray(0, length);
  // Paths are not an authentication mechanism. Even if an OS cannot atomically
  // open a relative path, no bytes escape this reader unless their trusted pin
  // matches and handle/path identities survived the before/after checks.
  requirePack(createHash('sha256').update(verified).digest('hex') === sha256, 'integrity', 'Approved asset bytes changed');
  return { bytes: verified, canonical: snapshot.canonical };
}

export async function openPack(rootPath: string | undefined, directory: string, mode: ReaderMode): Promise<PackReader> {
  requirePack(mode === 'auto' || mode === 'portable', 'invalid', 'Unsupported filesystem reader');
  requirePack(isLocalPackDirectory(rootPath), 'missing', 'No local pack root configured');
  requirePack(isLocalPackDirectory(directory), 'path', 'Pack directory must be local');
  const rootInput = resolve(rootPath);
  const root = await realpath(rootInput);
  const packInput = resolve(root, directory);
  requirePack(contained(root, packInput), 'path', 'Pack must be strictly below configured root');
  const pack = await realpath(packInput);
  requirePack(contained(root, pack), 'path', 'Pack directory escapes configured root');
  const boundary: Boundary = { rootInput, root, rootIdentity: await directoryIdentity(root), packInput, pack, packIdentity: await directoryIdentity(pack) };
  await proveBoundary(boundary);
  let rootHandle: FileHandle | undefined;
  let packHandle: FileHandle | undefined;
  if (await hasProcFd(mode)) {
    rootHandle = await open(root, directoryFlags);
    try {
      requirePack(await realpath(`/proc/self/fd/${rootHandle.fd}`) === root && sameIdentity(boundary.rootIdentity, await rootHandle.stat({ bigint: true })), 'path', 'Pack root changed while opening');
      packHandle = await openContained(rootHandle, root, pack, directoryFlags);
      requirePack(sameIdentity(boundary.packIdentity, await packHandle.stat({ bigint: true })), 'path', 'Pack directory changed while opening');
    } catch (error) {
      await packHandle?.close();
      await rootHandle.close();
      throw error;
    }
  }
  const snapshots: Snapshot[] = [];
  const closingPack = packHandle, closingRoot = rootHandle;
  return {
    async read(file, cap, sha256, check) {
      check();
      const snapshot = await snapshotFile(boundary, file);
      const handle = packHandle
        ? await openContained(packHandle, pack, snapshot.canonical, fileFlags)
        : await open(snapshot.canonical, fileFlags);
      try {
        const result = await verifiedRead(boundary, snapshot, handle, cap, sha256, check);
        snapshots.push(snapshot);
        return result;
      } finally {
        await handle.close();
      }
    },
    async accept() {
      await proveBoundary(boundary);
      for (const snapshot of snapshots) await proveFile(boundary, snapshot);
    },
    ...(closingPack ? { close: async () => { try { await closingPack.close(); } finally { await closingRoot!.close(); } } } : {}),
  };
}
