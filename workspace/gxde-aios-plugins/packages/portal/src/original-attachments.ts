import { AsyncLocalStorage } from 'node:async_hooks';
import { createHash } from 'node:crypto';
import { statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { originalPromptImages } from './original-policy.js';
import { AttachmentError, AttachmentId, ImageVariantId } from '@deepseek-ai/dsh-attachment';
import type { AttachmentAdmissionPart, ImageAttachmentRef, ImageRequestTarget, RequestImageAttachment, SaveImageAttachment } from '@deepseek-ai/dsh-attachment';
import LocalAttachmentStore, { commitPreparedImageFile, readImageFile } from '@deepseek-ai/dsh-attachment-local';

async function metadataOf(data:Uint8Array,maxPixels:number) {
  const { default:sharp }=await import('sharp');
  return sharp(data,{failOn:'error',limitInputPixels:maxPixels}).metadata();
}

/** A profile choice, not a second attachments service. Stock tools/uploads and pre-existing history
 * keep the native backend. Inline prompt images alone opt into identity normalization: store exactly
 * the user's encoded raster, including metadata, or refuse. Never write originals into the native
 * normalized-object namespace. This policy applies to encoded images in admitPromptContent, not tool-created images. */
export default class PortalOriginalAttachments extends LocalAttachmentStore {
  readonly [originalPromptImages] = true;
  private readonly inline = new AsyncLocalStorage<boolean>();
  private readonly originalRoot = join(this.root, 'gxde-inline-originals-v1');

  override admitPromptContent(content: readonly AttachmentAdmissionPart[]) {
    if (!content.some(p => p.type === 'image' && 'data' in p)) return super.admitPromptContent(content);
    return this.inline.run(true, () => super.admitPromptContent(content));
  }

  override async saveImages(inputs: readonly SaveImageAttachment[]): Promise<readonly ImageAttachmentRef[]> {
    if (!this.inline.getStore()) return super.saveImages(inputs);
    // Stock admitEncodedImages checked canonical base64 and owns these buffers.
    this.validateImageBatch(inputs);
    const refs: ImageAttachmentRef[] = [];
    for (const input of inputs) {
      const { data, mediaType } = input;
      if (data.byteLength > Math.min(this.imageLimits.maxImageBytes,this.normalizationPolicy.maxBytes)) {
        throw new AttachmentError('Original exceeds the image byte budget; not sent or recompressed.', 'IMAGE_TOO_LARGE');
      }
      // Includes native full decode, MIME verification, source pixel/side limits and compression semaphore.
      await super.validateImage(input);
      const meta = await metadataOf(data,this.imageLimits.maxImagePixels);
      if (meta.depth !== 'uchar' || meta.space !== 'srgb' || (meta.pages ?? 1) !== 1 || (meta.orientation ?? 1) !== 1) {
        throw new AttachmentError('Original requires a color, frame or orientation conversion; not sent.', 'UNSUPPORTED_IMAGE_TYPE');
      }
      if (meta.width * meta.height > this.normalizationPolicy.maxPixels || Math.max(meta.width,meta.height) > this.normalizationPolicy.maxDimension) {
        throw new AttachmentError('Original exceeds the normalized image dimensions; not sent or resized.', 'IMAGE_DIMENSION_TOO_LARGE');
      }
      const name=input.name?.split(/[\\/]/u).at(-1)?.replace(/[\u0000-\u001f\u007f]/gu,'').trim().slice(0,255);
      refs.push({attachmentId:AttachmentId('sha256:'+createHash('sha256').update(data).digest('hex')),bytes:data.byteLength,
        mediaType,width:meta.width,height:meta.height,...(name?{name}:{})});
    }
    // Validate the entire batch before the first durable publication. The native CAS primitive
    // rechecks digest/length, handles concurrent producers and fsyncs the object and directory.
    for (const [i,ref] of refs.entries()) await commitPreparedImageFile(this.originalRoot,{data:inputs[i].data,ref});
    return refs;
  }

  private originalPath(ref: ImageAttachmentRef): string | undefined {
    // Let the native backend validate the digest before using it as a path component.
    const path=join(this.originalRoot,relative(this.root,super.imageHostPath(ref)));
    return statSync(path,{throwIfNoEntry:false}) ? path : undefined;
  }
  override imageHostPath(ref:ImageAttachmentRef) { return this.originalPath(ref) ?? super.imageHostPath(ref); }
  override readImage(ref:ImageAttachmentRef,signal?:AbortSignal) {
    return this.originalPath(ref) ? readImageFile(this.originalRoot,ref,signal) : super.readImage(ref,signal);
  }
  override async readImageRequest(ref:ImageAttachmentRef,target:ImageRequestTarget,signal?:AbortSignal):Promise<RequestImageAttachment> {
    signal?.throwIfAborted();
    if (!this.originalPath(ref)) return super.readImageRequest(ref,target,signal);
    if (![target.width,target.height,target.maxBytes].every(n=>Number.isSafeInteger(n)&&n>0) || target.width<ref.width || target.height<ref.height || target.maxBytes<ref.bytes) {
      throw new AttachmentError('Selected model route would resize or recompress this original image.', 'ATTACHMENT_PROJECTION_UNSUPPORTED');
    }
    const {data}=await readImageFile(this.originalRoot,ref,signal);
    const {hasAlpha}=await metadataOf(data,this.imageLimits.maxImagePixels);
    signal?.throwIfAborted();
    const variantId=ImageVariantId('sha256:'+createHash('sha256').update(JSON.stringify(['gxde-inline-original/v1',ref.attachmentId,target.width,target.height,target.maxBytes])).digest('hex'));
    return {variantId,attachment:ref,data,mediaType:ref.mediaType,bytes:ref.bytes,width:ref.width,height:ref.height,depth:'uchar',space:'srgb',hasAlpha};
  }
}
