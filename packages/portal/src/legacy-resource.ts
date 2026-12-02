import { bindLocalDirectory, readLocalRegularFile } from '@gxde-aios/plugin-kit/local-input';
import { posix, resolve, sep, win32 } from 'node:path';
import { PortalError } from './types.js';

export type LegacyResourceReason = 'remote-uri' | 'non-absolute-source' | 'unsafe-path' | 'restricted-source'
  | 'resource-not-authorized' | 'symlink-source' | 'hardlinked-source' | 'not-regular-file'
  | 'missing-file' | 'source-changed' | 'unreadable-item';

export class LegacyResourceError extends Error {
  constructor(readonly reason: LegacyResourceReason) { super(reason); }
}

// An index reference cannot grant access to application configuration or secrets,
// even when a containing directory was selected for legacy content.
const restrictedDirectory = /^(?:\.ssh|\.gnupg|\.aws|\.azure|\.kube|\.docker|\.config|\.git|keyrings)$/i;
const restrictedFile = /^(?:(?:config|settings|credentials?|secrets?|tokens?|accounts?|auth)(?:[._-]|$)|\.env(?:[._-]|$)|(?:\.netrc|\.npmrc|\.gitconfig|\.git-credentials|id_(?:rsa|dsa|ecdsa|ed25519)(?:\.pub)?)$)/i;
const restrictedExtension = /\.(?:ini|conf|cfg|pem|key|p12|pfx|keystore)$/i;

/** Check raw spelling first, then the normalized target, without any filesystem lookup. */
export function legacyPathReason(value: string, platform: NodeJS.Platform = process.platform): LegacyResourceReason | undefined {
  if (!value || value.length > 4096 || /[\x00-\x1f\x7f]/.test(value)) return 'unsafe-path';
  const windows = platform === 'win32';
  // Separator conversion is lexical only. Callers keep the original native path
  // for resolution and descriptor acquisition; foreign drive paths stay denied.
  const spelling = windows ? value.replaceAll('\\', '/') : value;
  const drive = windows && /^[a-z]:\//i.test(spelling);
  if ((!windows && value.includes('\\')) || spelling.startsWith('//') || (/^[a-z]:/i.test(spelling) && !drive)
    || /^\/(?:\?\?|GLOBAL\?\?|Device|GLOBALROOT|DosDevices)(?:\/|$)/i.test(spelling)) return 'unsafe-path';
  if (/^[a-z][a-z\d+.-]*:/i.test(spelling) && !drive) return 'remote-uri';
  const parts = spelling.split('/');
  if (parts.includes('..')) return 'unsafe-path';
  const nativePath = windows ? win32 : posix;
  if (!nativePath.isAbsolute(value) || (windows && !drive)) return 'non-absolute-source';
  if (windows && (spelling.slice(3).includes(':')
    || parts.slice(1).some(part => /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(part)))) return 'unsafe-path';
  const resolved = nativePath.resolve(value);
  const path = windows ? resolved.replaceAll('\\', '/').slice(2) : resolved;
  const canonicalParts = path.split('/');
  if (/^\/(?:dev|proc|sys|etc|run)(?:\/|$)/.test(path) || /^\/var\/run(?:\/|$)/.test(path)
    || canonicalParts.some(part => restrictedDirectory.test(part))
    || restrictedFile.test(canonicalParts.at(-1)!) || restrictedExtension.test(canonicalParts.at(-1)!)) return 'restricted-source';
  return undefined;
}

interface LegacyResourceGrant {
  path: string;
  binding?: Promise<Awaited<ReturnType<typeof bindLocalDirectory>>>;
}

export function legacyResourceDirs(values: readonly string[]): LegacyResourceGrant[] {
  const roots = new Set<string>();
  for (const value of values) {
    if (typeof value !== 'string' || legacyPathReason(value)) throw new PortalError('invalid', 'Resource grants must name explicit local content directories, without traversal or credential/configuration paths.');
    roots.add(resolve(value));
  }
  return [...roots].map(path => ({ path }));
}

/** Only grants authorize bytes. Outside paths never reach a filesystem operation. */
export async function readLegacyResource(uri: string, roots: readonly LegacyResourceGrant[], maxBytes: number, signal?: AbortSignal): Promise<{ path: string; bytes: Buffer }> {
  const reason = legacyPathReason(uri);
  if (reason) throw new LegacyResourceError(reason);
  const path = resolve(uri);
  let root: LegacyResourceGrant | undefined;
  for (const candidate of roots) {
    if (path.startsWith(candidate.path.endsWith(sep) ? candidate.path : `${candidate.path}${sep}`)
      && (!root || candidate.path.length > root.path.length)) root = candidate;
  }
  if (!root) throw new LegacyResourceError('resource-not-authorized');
  signal?.throwIfAborted();
  try {
    // Bind only a referenced, lexically authorized root. Keep the same identity
    // throughout this import so replacing its path cannot broaden the grant.
    const bound = await (root.binding ??= bindLocalDirectory(root.path));
    const bytes = await readLocalRegularFile(path, maxBytes, { root: bound, signal });
    return { path, bytes };
  } catch (error) {
    const code = error !== null && typeof error === 'object' && 'code' in error ? error.code : undefined;
    if (code === 'limit') throw new PortalError('limit', 'Legacy resource byte limit exceeded.');
    if (code === 'symlink-source' || code === 'hardlinked-source' || code === 'not-regular-file' || code === 'source-changed' || code === 'unsafe-path') throw new LegacyResourceError(code);
    if (code === 'ENOENT') throw new LegacyResourceError('missing-file');
    if (code === 'ELOOP') throw new LegacyResourceError('symlink-source');
    if (code === 'ENOTDIR') throw new LegacyResourceError('not-regular-file');
    if (code === 'EACCES' || code === 'EPERM' || code === 'EIO') throw new LegacyResourceError('unreadable-item');
    throw error;
  }
}
