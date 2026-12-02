import { extname } from 'node:path/posix';
import type { LinkFileType, PortalLinkInfo } from './types.js';

const extensions = new Map<string, LinkFileType>();
for (const [type, names] of [
  ['image', 'jpg jpeg png gif webp svg bmp avif heic ico'], ['audio', 'mp3 flac wav ogg oga m4a aac opus wma'],
  ['video', 'mp4 mkv webm avi mov flv m4v ts'], ['document', 'pdf doc docx xls xlsx ppt pptx odt ods txt md rtf epub'],
  ['archive', 'zip 7z rar tar gz bz2 xz zst deb rpm apk iso'], ['code', 'json xml html htm js css py c cpp h sh go rs java'],
] as const) for (const suffix of names.split(' ')) extensions.set(suffix, type);
const unsafeChar = /[\p{White_Space}\p{Cc}\\]/u;
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });

export function fileTypeForExtension(extension: string): LinkFileType {
  return extension ? extensions.get(extension) ?? 'unknown' : 'page';
}

function nameOf(part: string): string | null {
  try { const value = decodeURIComponent(part); return value && !/\p{Cc}/u.test(value) ? value : null; }
  catch { return null; }
}
function fileInfo(url: URL) {
  const leaf = nameOf(url.pathname.slice(url.pathname.lastIndexOf('/') + 1));
  const extension = leaf ? extname(leaf).slice(1).toLowerCase() : '';
  return { displayName: leaf ?? (url.hostname || null), extension: extension || null,
    fileType: fileTypeForExtension(extension) };
}
// Do not let WHATWG repair missing slashes, missing authorities or stray percent escapes.
function transport(value: string): URL | null {
  if (!/^(?:https?|ftp):\/\/[^/?#]/iu.test(value) || unsafeChar.test(value) || /%(?![a-f\d]{2})/iu.test(value)) return null;
  const url = URL.parse(value);
  return url?.hostname ? url : null;
}
function decodeThunder(token: string): { decodedUrl: string; url: URL } | null {
  if (!/^[a-z\d+/_-]+={0,2}$/iu.test(token)) return null;
  const normalized = token.replaceAll('-', '+').replaceAll('_', '/');
  const bytes = Buffer.from(normalized, 'base64');
  const canonical = bytes.toString('base64');
  if (normalized !== canonical && normalized !== canonical.replace(/=+$/, '')) return null;
  let decodedUrl: string;
  try { decodedUrl = utf8.decode(bytes); } catch { return null; }
  if (decodedUrl.startsWith('AA')) {
    if (!decodedUrl.endsWith('ZZ')) return null;
    decodedUrl = decodedUrl.slice(2, -2);
  }
  const url = transport(decodedUrl);
  return url && !url.username && !url.password ? { decodedUrl, url } : null;
}

/** Pure description of a whole selected link. No I/O, DNS, shell handoff or recursive decoding. */
export function inspectLink(raw: string): PortalLinkInfo | null {
  const value = raw.trim();
  const www = /^www\.[\p{L}\d-]/iu.test(value);
  const scheme = www ? 'https' : /^([a-z][a-z\d+.-]*):/iu.exec(value)?.[1]?.toLowerCase();
  if (!scheme) return null;
  const base = {raw, scheme, displayName: null, extension: null, fileType: null, webUrl: null};
  const plain = { decodeStatus: 'not-applicable', decodedUrl: null } as const;
  if (scheme === 'thunder') {
    if (!/^thunder:\/\//iu.test(value)) return null;
    // Work on the raw payload; a URL parser may lowercase a host that is actually case-sensitive base64.
    const target = decodeThunder(value.slice('thunder://'.length));
    return target ? { ...base, kind: 'custom', ...fileInfo(target.url), decodeStatus: 'decoded', decodedUrl: target.decodedUrl }
      : { ...base, kind: 'custom', decodeStatus: 'invalid', decodedUrl: null };
  }
  if (unsafeChar.test(value)) return null;
  if (www || scheme === 'http' || scheme === 'https' || scheme === 'ftp') {
    const url = transport(www ? 'https://' + value : value);
    if (!url) return null;
    const http = scheme !== 'ftp';
    return { ...base, kind: http ? 'http' : 'standard', ...fileInfo(url), ...plain,
      webUrl: http && !url.username && !url.password ? url.href : null };
  }
  if (!['magnet', 'mailto', 'tel', 'file'].includes(scheme) && !/^[a-z][a-z\d+.-]*:\/\//iu.test(value)) return null;
  if (scheme === 'ed2k') {
    // ed2k's pipe-delimited file records are not DNS authorities.
    const match = /^ed2k:\/\/\|file\|([^|]+)\|/iu.exec(value);
    return { ...base, kind: 'custom', ...plain, displayName: match ? nameOf(match[1]!) : null };
  }
  const url = URL.parse(value); if (!url) return null;
  if (scheme === 'magnet') {
    // dn is a label, not a resolved download target. An unescaped + stays literal in a Magnet URI.
    const dn = url.search.slice(1).split('&').find(field => field.startsWith('dn='));
    return { ...base, kind: 'custom', ...plain, displayName: dn ? nameOf(dn.slice(3)) : null };
  }
  return { ...base, kind: ['mailto', 'tel', 'file'].includes(scheme) ? 'standard' : 'custom', ...plain,
    displayName: nameOf(url.pathname.slice(url.pathname.lastIndexOf('/') + 1)) ?? (url.hostname || null) };
}
