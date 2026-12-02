import type { StagedItem } from './types.js';

export const inlineTextByteLimit = 512 * 1024;

// gxde-ai-see src/chat/chatattachments.cpp:36-41,147-157; MIME values are not normalized.
export function isInlineTextMime(mime: string): boolean {
  return mime.startsWith('text/') || mime === 'application/json' || mime === 'application/xml'
    || mime === 'application/x-yaml' || mime === 'application/javascript';
}

export function fileLabel(name: string): string {
  const leaf = name.slice(Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\')) + 1)
    .replace(/^[a-z]:/iu, '')
    .replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, '').trim();
  return leaf && leaf !== '.' && leaf !== '..' ? leaf : 'attachment';
}

// Preserve a leading UTF-8 BOM as U+FEFF in the body (ignoreBOM disables its stripping).
// Non-streaming decode resets the decoder for each attachment, including after a failure.
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });

export function selectedFileBody(mime: string, bytes: Uint8Array): string | undefined {
  if (bytes.byteLength > inlineTextByteLimit || !isInlineTextMime(mime)) return undefined;
  let body: string;
  try { body = utf8.decode(bytes); } catch { return undefined; }
  // TAB, LF and CR are ordinary text; other C0 controls and DEL/C1 indicate binary content.
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u.test(body)) return undefined;
  return body;
}

export function selectedFileText(name: string, mime: string, bytes: Uint8Array): string | undefined {
  const body = selectedFileBody(mime, bytes);
  return body === undefined ? undefined : `【附件】${fileLabel(name)}\n${body}`;
}

/** Metadata only. The caller must verify the staged CAS bytes before projecting this reference. */
export function fileReferenceText(item: Pick<StagedItem, 'name' | 'mediaType' | 'blob' | 'id'>): string {
  const { sha256, byteLength } = item.blob!;
  return `【附件引用】${fileLabel(item.name)}\n`
    + `Local Portal reference: portal:${item.id}:sha256:${sha256}\n`
    + `Size: ${byteLength} bytes\nMIME: ${item.mediaType}\n`
    + 'Reference only; file contents have not been provided. The provider cannot read this local Portal reference.';
}
