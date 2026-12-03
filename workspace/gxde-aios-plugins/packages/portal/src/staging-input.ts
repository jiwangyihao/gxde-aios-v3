import { PortalError } from './types.js';
import type { StageInput } from './types.js';
import type { Limits } from './storage.js';
import { isRecord } from './type-guard.js';

export const stageBatchLimits = Object.freeze({ items: 200, bytes: 30 * 1024 * 1024 });

/** Validate before queueing or copying caller-owned bytes; paths are never StageInput. */
export function validateStageInput(input: StageInput, limits: Pick<Limits, 'maxTextBytes' | 'maxBlobBytes'>): number {
  if (!isRecord(input) || !['text', 'image', 'file'].includes(input.kind)) throw new PortalError('invalid', 'Unsupported staging content.');
  const keys = input.kind === 'text' ? ['kind', 'name', 'text'] : ['kind', 'name', 'mediaType', 'bytes'];
  if (Object.keys(input).some(key => !keys.includes(key))) throw new PortalError('invalid', 'Unsupported staging field.');
  if ((input.kind !== 'text' || input.name !== undefined)
    && (typeof input.name !== 'string' || input.name.length > 1024 || input.name.includes('\0'))) {
    throw new PortalError('invalid', 'Invalid display name.');
  }
  if (input.kind === 'text') {
    if (typeof input.text !== 'string') throw new PortalError('invalid', 'Text must be a string.');
    const size = Buffer.byteLength(input.text, 'utf8');
    if (size > limits.maxTextBytes) throw new PortalError('limit', 'Text byte limit exceeded.');
    return size;
  }
  if (!(input.bytes instanceof Uint8Array)) throw new PortalError('invalid', 'Attachment bytes must be a Uint8Array.');
  if (input.bytes.byteLength > limits.maxBlobBytes) throw new PortalError('limit', 'Attachment byte limit exceeded.');
  if (typeof input.mediaType !== 'string' || input.mediaType.length > 255
    || !/^[a-z0-9][a-z0-9!#$&^_.+-]*\/[a-z0-9][a-z0-9!#$&^_.+-]*$/.test(input.mediaType)) {
    throw new PortalError('invalid', 'A valid media type is required.');
  }
  if (input.kind === 'image' && !input.mediaType.startsWith('image/') && input.mediaType !== 'application/octet-stream') {
    throw new PortalError('invalid', 'Image content requires an image media type or opaque binary content.');
  }
  return input.bytes.byteLength;
}
