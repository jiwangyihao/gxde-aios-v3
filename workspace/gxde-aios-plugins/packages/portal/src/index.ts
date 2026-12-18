import type { Context } from '@deepseek-ai/cordis';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { localInputPath, readSelectedIndex } from '@gxde-aios/plugin-kit/local-input';
import { randomUUID } from 'node:crypto';
import { open, realpath } from 'node:fs/promises';
import { basename, isAbsolute } from 'node:path';
import { actionsFor, extractLinks, imageByteLimit, inlineImageTypes, mediaTypeFor, promptFor, segmentWords } from './factory.js';
import { inspectLink } from './link-info.js';
import { dominantColor } from './image-color.js';
import { defaultDataDir, digest, errorCode, PortalStorage, sameScope, scopeKey, validateScope, validateState } from './storage.js';
import type { ImportStamp } from './storage.js';
import { mountSender } from './delivery.js';
import { isRecord } from './type-guard.js';
import { fileLabel, fileReferenceText, inlineTextByteLimit, isInlineTextMime, selectedFileBody, selectedFileText } from './selected-file.js';
import { LegacyResourceError, legacyPathReason, legacyResourceDirs, readLegacyResource } from './legacy-resource.js';
import { stagingRoute } from './route.js';
import { mountPortalPanel } from './panel.js';
import { commitFromHost } from './writer-transport.js';
import type { PreparedCommit, WriterPeer } from './writer-transport.js';
import { mountLocalWriter } from './local-writer.js';
export { openLocalStaging } from './local-writer.js';
import { stageBatchLimits, validateStageInput } from './staging-input.js';
import { PortalError } from './types.js';
import type { ComposerDraft, DeliveryOutcome, DeliveryTicket, DraftRequest, DshPromptContent, FactoryAction, FactoryActionId, FactoryResult, FileReceiptBinding, MigrationOptions, MigrationReport, PendingFile, PortalConfig, PortalScope, PortalSnapshot, SpeechPreparation, StageFileInput, StageInput, StagedItem, StageResult } from './types.js';

const validLegacyId = (value: unknown): value is string => typeof value === 'string' && value.length > 0 && value.length <= 1024 && !value.includes('\0');

export * from './types.js';
export { PortalSender, type PortalAdmission, type PortalSelection, type PortalSendDraft } from './delivery.js';
export const name = 'gxde-plugin-portal';

declare module '@deepseek-ai/cordis' {
  interface Context { gxdePortal: PortalService; }
}

interface Prepared { item: StagedItem; bytes?: Uint8Array; }
/** In-process only. A native receipt can only be minted after these verified, user-selected bytes are staged. */
export interface AuthorizedFile { type:'authorized-file'; file:PendingFile; bytes:Uint8Array }
const itemKey = (item: StagedItem): string => JSON.stringify([item.kind, item.name, item.mediaType, item.text ?? item.blob?.sha256, item.sourcePath ?? null]);
// A desktop drop may present one image both as a named file and as inline image bytes.
// Keep the first row's presentation and pin; ordinary files still have filename identity.
const desktopItemKey = (item: StagedItem): string => item.kind === 'image' && !item.sourcePath
  ? JSON.stringify([item.kind, item.mediaType, item.blob!.sha256]) : itemKey(item);
const hasOwn = (object: object, key: PropertyKey): boolean => Object.prototype.hasOwnProperty.call(object, key);

/** Local business service. Its scope is isolation metadata, not an authentication credential. */
export class PortalService {
  readonly hostId: string;
  #storage: PortalStorage;
  #tail: Promise<unknown> = Promise.resolve();
  #closed = false;
  #closing?: Promise<void>;
  #deliveries = new Map<string, DeliveryTicket>();

  constructor(config: PortalConfig = {}, private readonly peer?: WriterPeer) {
    this.hostId = resolveHostId(config.hostId, config.dataDir);
    this.#storage = new PortalStorage(config.dataDir ?? defaultDataDir(), this.hostId, config, !!peer);
  }

  private check(signal?: AbortSignal): void {
    if (this.#closed) throw new PortalError('closed', 'Portal service is disposed.');
    if (this.peer && !this.peer.alive) throw new PortalError('unavailable', 'Local staging writer disconnected.');
    signal?.throwIfAborted();
  }

  private enqueue<T>(operation: () => T | Promise<T>, signal?: AbortSignal): Promise<T> {
    const result = this.#tail.then(() => { this.check(signal); return operation(); });
    this.#tail = result.catch(() => undefined);
    return result;
  }

  private bucket(scope: PortalScope, expectedRevision?: number): PortalSnapshot {
    this.check();
    validateScope(scope, this.hostId);
    const bucket = this.#storage.state.buckets.find((entry) => sameScope(entry.scope, scope))
      ?? { scope: { ...scope }, revision: 0, items: [] };
    if (arguments.length > 1 && (!Number.isSafeInteger(expectedRevision) || expectedRevision !== bucket.revision)) {
      throw new PortalError('revision', `Stale staging revision; current revision is ${bucket.revision}.`);
    }
    return bucket;
  }

  snapshot(scope: PortalScope): PortalSnapshot {
    return structuredClone(this.bucket(scope));
  }

  /** An explicit read may reconnect. An unacknowledged mutation is never replayed. */
  async readSnapshot(scope: PortalScope): Promise<PortalSnapshot> {
    if (this.peer && !this.peer.alive) await this.peer.refresh();
    const boundScope = { ...scope };
    return this.enqueue(() => this.peer ? this.peer.read(boundScope) : this.snapshot(boundScope));
  }

  /** Validate local picker references without loading a single binary or creating a delivery ticket. */
  assertSelection(scope:PortalScope,itemIds:readonly string[],revision:number,uploadFileIds:readonly string[]=[]):void {
    const items=this.select(this.bucket(scope,revision),itemIds);
    if(uploadFileIds.length) this.authorizedFiles(items,uploadFileIds);
  }

  private authorizedFiles(items:readonly StagedItem[],ids:readonly string[]):Set<string> {
    const selected=new Set(ids);
    if (selected.size!==ids.length || ids.some(id=>!items.some(item=>item.id===id && item.kind==='file' && !item.mediaType.startsWith('image/')))) {
      throw new PortalError('invalid','File transfer authorization must name distinct ordinary files in this selection.');
    }
    return selected;
  }

  private select(bucket: PortalSnapshot, itemIds: readonly string[]): StagedItem[] {
    if (!Array.isArray(itemIds) || !itemIds.length || new Set(itemIds).size !== itemIds.length) throw new PortalError('invalid', 'Select distinct staging items.');
    return itemIds.map((id) => {
      const item = bucket.items.find((entry) => entry.id === id);
      if (!item) throw new PortalError('missing', 'Staging item not found in this scope.');
      return item;
    });
  }

  private async commit(bucket: PortalSnapshot, items: StagedItem[], blobs?: ReadonlyMap<string, Uint8Array>, stamp?: ImportStamp): Promise<PortalSnapshot> {
    this.check();
    if (this.peer) return this.peer.commit({ scope: bucket.scope, revision: bucket.revision, items, blobs, stamp });
    if (bucket.revision === Number.MAX_SAFE_INTEGER) throw new PortalError('limit', 'Revision limit reached.');
    const next = { scope: bucket.scope, revision: bucket.revision + 1, items };
    const state = this.#storage.state;
    const index = state.buckets.findIndex((entry) => sameScope(entry.scope, bucket.scope));
    const buckets = state.buckets.slice();
    if (index < 0) buckets.push(next); else buckets[index] = next;
    this.#storage.commit({ ...state, buckets, imports: stamp ? [...state.imports.filter(entry => entry.key !== stamp.key), stamp] : state.imports }, blobs);
    return structuredClone(next);
  }

  [commitFromHost](change: PreparedCommit): Promise<PortalSnapshot> {
    return this.enqueue(() => {
      const { scope, revision, items, blobs, stamp } = change;
      const bucket = this.bucket(scope, revision);
      validateState({ version: 1, hostId: this.hostId, buckets: [{ scope, revision, items }], imports: stamp ? [stamp] : [] }, this.hostId);
      if (blobs?.size) {
        const referenced = new Map(items.flatMap(item => item.blob ? [[item.blob.sha256, item.blob.byteLength] as const] : []));
        for (const [hash, bytes] of blobs) {
          if (!(bytes instanceof Uint8Array) || referenced.get(hash) !== bytes.byteLength || digest(bytes) !== hash)
            throw new PortalError('invalid', 'Staged bytes do not match the selected item.');
        }
      }
      return this.commit(bucket, items, blobs, stamp);
    });
  }

  private prepare(input: StageInput, sourcePath?: string): Prepared {
    validateStageInput(input, this.#storage.limits);
    return this.prepareValidated(input, sourcePath);
  }

  private prepareValidated(input: StageInput, sourcePath?: string): Prepared {
    const now = Date.now();
    const item: StagedItem = {
      id: randomUUID(), kind: input.kind, name: '', mediaType: '',
      pinned: false, checked: false, createdAt: now, updatedAt: now,
    };
    let bytes: Uint8Array | undefined;
    if (input.kind === 'text') {
      // Preserve the entire original string, including whitespace and newlines.
      item.text = input.text;
      item.name = input.name ?? input.text.replace(/\s+/g, ' ').slice(0, 60);
      item.mediaType = 'text/plain';
    } else {
      bytes = input.bytes;
      item.name = input.name;
      item.mediaType = input.mediaType;
      item.blob = { sha256: digest(bytes), byteLength: bytes.byteLength };
    }
    if (sourcePath !== undefined) item.sourcePath = sourcePath;
    return { item, bytes };
  }

  private admitStage(scope: PortalScope, inputs: readonly StageInput[], expectedRevision: number, signal?: AbortSignal): Prepared[] {
    this.check(signal);
    validateScope(scope, this.hostId);
    if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) throw new PortalError('revision', 'A valid staging revision is required.');
    if (!Array.isArray(inputs) || !inputs.length) throw new PortalError('invalid', 'Stage at least one item.');
    if (inputs.length > stageBatchLimits.items) throw new PortalError('limit', 'Staging batch item limit exceeded.');
    let size = 0;
    for (const input of inputs) {
      size += validateStageInput(input, this.#storage.limits);
      if (size > Math.min(stageBatchLimits.bytes, this.#storage.limits.maxStoredBytes)) throw new PortalError('limit', 'Staging batch byte limit exceeded.');
    }
    // Copy only after the entire batch is admitted, before callers can reuse their buffers.
    return inputs.map(input => this.prepareValidated(input.kind === 'text' ? input : { ...input, bytes: Buffer.from(input.bytes) }));
  }

  private async insertBatch(bucket: PortalSnapshot, prepared: readonly Prepared[], keyFor: typeof itemKey, signal?: AbortSignal): Promise<{ snapshot: PortalSnapshot; itemIds: string[] }> {
    const existing = new Map<string, StagedItem>();
    for (const item of bucket.items) {
      const key = keyFor(item);
      if (!existing.has(key)) existing.set(key, item);
    }
    const front = new Map<string, StagedItem>(), blobs = new Map<string, Uint8Array>();
    for (const entry of prepared) {
      const key = keyFor(entry.item);
      if (front.has(key)) continue;
      const previous = existing.get(key);
      const item = previous ? { ...previous, updatedAt: entry.item.updatedAt } : entry.item;
      front.set(key, item);
      if (entry.bytes) blobs.set(item.blob!.sha256, entry.bytes);
    }
    const selected = new Set(Array.from(front.values(), item => item.id));
    const items = [...front.values(), ...bucket.items.filter(item => !selected.has(item.id))];
    this.check(signal);
    const snapshot = await this.commit(bucket, items, blobs);
    return { snapshot, itemIds: [...selected] };
  }

  private async insert(bucket: PortalSnapshot, prepared: Prepared, signal?: AbortSignal): Promise<StageResult> {
    const { snapshot } = await this.insertBatch(bucket, [prepared], itemKey, signal);
    const item = snapshot.items[0];
    return { item: structuredClone(item), snapshot, deduplicated: bucket.items.some(entry => entry.id === item.id) };
  }

  async stage(scope: PortalScope, input: StageInput, expectedRevision: number, signal?: AbortSignal): Promise<StageResult> {
    const boundScope = { ...scope }, prepared = this.admitStage(boundScope, [input], expectedRevision, signal);
    return this.enqueue(() => this.insert(this.bucket(boundScope, expectedRevision), prepared[0], signal), signal);
  }

  /** One CAS and one durable commit; duplicate inputs retain their first position and stable identity. */
  async stageBatch(scope: PortalScope, inputs: readonly StageInput[], expectedRevision: number, signal?: AbortSignal): Promise<{ snapshot: PortalSnapshot; itemIds: string[] }> {
    const boundScope = { ...scope }, prepared = this.admitStage(boundScope, inputs, expectedRevision, signal);
    return this.enqueue(() => this.insertBatch(this.bucket(boundScope, expectedRevision), prepared, desktopItemKey, signal), signal);
  }

  private async readSource(path: string, maxBytes: number, signal?: AbortSignal): Promise<Buffer> {
    this.check(signal);
    const file = await open(path, 'r');
    try {
      const before = await file.stat({ bigint: true });
      if (!before.isFile()) throw new PortalError('invalid', 'Only regular files can be staged.');
      if (before.size > BigInt(maxBytes)) throw new PortalError('limit', 'Source file byte limit exceeded.');
      const bytes = Buffer.allocUnsafe(Number(before.size));
      let position = 0;
      while (position < bytes.length) {
        this.check(signal);
        const { bytesRead } = await file.read(bytes, position, bytes.length - position, position);
        if (!bytesRead) break;
        position += bytesRead;
      }
      const after = await file.stat({ bigint: true });
      this.check(signal);
      if (position !== bytes.length || before.size !== after.size || before.mtimeNs !== after.mtimeNs || before.ctimeNs !== after.ctimeNs) {
        throw new PortalError('invalid', 'Source file changed while being staged; retry with a stable file.');
      }
      return bytes;
    } finally { await file.close(); }
  }

  stageFile(scope: PortalScope, input: StageFileInput, expectedRevision: number, signal?: AbortSignal): Promise<StageResult> {
    const boundScope = { ...scope }, source = { ...input };
    return this.enqueue(async () => {
      const bucket = this.bucket(boundScope, expectedRevision);
      if (!isAbsolute(source.path)) throw new PortalError('invalid', 'Staging requires an explicitly selected absolute file path.');
      let path:string, bytes:Buffer;
      try {path=await realpath(source.path);bytes=await this.readSource(path,this.#storage.limits.maxBlobBytes,signal);}
      catch(error){
        if(errorCode(error)==='ENOENT') throw new PortalError('missing','Selected file no longer exists; nothing was staged.');
        throw error;
      }
      const mediaType = source.mediaType ?? mediaTypeFor(path, bytes);
      const prepared = this.prepare({ kind: source.kind ?? (mediaType.startsWith('image/') ? 'image' : 'file'), name: source.name ?? basename(path), mediaType, bytes }, path);
      return this.insert(bucket, prepared, signal);
    }, signal);
  }

  readBytes(scope: PortalScope, itemId: string): Buffer {
    return this.#storage.readBytes(this.select(this.bucket(scope), [itemId])[0]);
  }

  /** The bytes receipt is bound to one named item at the observed revision, never a caller-supplied path. */
  readStagedBytes(scope: PortalScope, itemId: string, expectedRevision: number): Promise<{ bytes: Buffer; sha256: string; byteLength: number }> {
    const boundScope = { ...scope };
    return this.enqueue(() => {
      const item = this.select(this.bucket(boundScope, expectedRevision), [itemId])[0];
      const bytes = this.#storage.readBytes(item);
      return { bytes, sha256: item.blob!.sha256, byteLength: item.blob!.byteLength };
    });
  }

  update(scope: PortalScope, itemId: string, patch: Partial<Pick<StagedItem, 'name' | 'pinned' | 'checked'>>, expectedRevision: number): Promise<PortalSnapshot> {
    const boundScope = { ...scope }, owned = { ...patch };
    return this.enqueue(() => {
      const bucket = this.bucket(boundScope, expectedRevision), item = this.select(bucket, [itemId])[0];
      if (Object.keys(owned).some((key) => key !== 'name' && key !== 'pinned' && key !== 'checked')
        || (hasOwn(owned, 'name') && (typeof owned.name !== 'string' || owned.name.length > 1024 || owned.name.includes('\0')))
        || (hasOwn(owned, 'pinned') && typeof owned.pinned !== 'boolean') || (hasOwn(owned, 'checked') && typeof owned.checked !== 'boolean')) {
        throw new PortalError('invalid', 'Only name, pinned and checked can be updated.');
      }
      if (Object.entries(owned).every(([key, value]) => item[key as keyof typeof owned] === value)) return structuredClone(bucket);
      return this.commit(bucket, bucket.items.map((entry) => entry.id === itemId ? { ...entry, ...owned, updatedAt: Date.now() } : entry));
    });
  }

  reorder(scope: PortalScope, itemIds: readonly string[], expectedRevision: number): Promise<PortalSnapshot> {
    const boundScope = { ...scope }, order = [...itemIds];
    return this.enqueue(() => {
      const bucket = this.bucket(boundScope, expectedRevision);
      if (order.length !== bucket.items.length) throw new PortalError('invalid', 'Reordering requires every item exactly once.');
      if (!order.length) return structuredClone(bucket);
      const items = this.select(bucket, order);
      if (items.every((entry, index) => entry === bucket.items[index])) return structuredClone(bucket);
      return this.commit(bucket, items);
    });
  }

  remove(scope: PortalScope, itemIds: readonly string[], expectedRevision: number): Promise<PortalSnapshot> {
    const boundScope = { ...scope }, ids = [...itemIds];
    return this.enqueue(() => {
      const bucket = this.bucket(boundScope, expectedRevision);
      this.select(bucket, ids);
      const selected = new Set(ids);
      return this.commit(bucket, bucket.items.filter((entry) => !selected.has(entry.id)));
    });
  }

  beginDelivery(scope: PortalScope, itemIds: readonly string[], expectedRevision: number): DeliveryTicket {
    const bucket = this.bucket(scope, expectedRevision);
    this.select(bucket, itemIds);
    if (this.#deliveries.size >= 256) throw new PortalError('limit', 'Too many pending deliveries; finish or cancel them first.');
    const ticket: DeliveryTicket = { deliveryId: randomUUID(), scope: { ...scope }, revision: bucket.revision, itemIds: [...itemIds] };
    this.#deliveries.set(ticket.deliveryId, ticket);
    return structuredClone(ticket);
  }

  /** Call only after an actual target accepts delivery, never merely on drag start, draft preparation or upload. */
  completeDelivery(scope: PortalScope, deliveryId: string, outcome: DeliveryOutcome): Promise<PortalSnapshot> {
    const boundScope = { ...scope };
    return this.enqueue(() => {
      this.bucket(boundScope);
      if (!['delivered', 'cancelled', 'failed', 'unknown', 'internal-move'].includes(outcome)) throw new PortalError('invalid', 'Delivery needs an explicit outcome.');
      const ticket = this.#deliveries.get(deliveryId);
      if (!ticket || !sameScope(ticket.scope, boundScope)) throw new PortalError('missing', 'No pending delivery in this scope or service generation.');
      this.#deliveries.delete(deliveryId);
      if (outcome !== 'delivered') return this.snapshot(boundScope);
      const bucket = this.bucket(boundScope, ticket.revision);
      this.select(bucket, ticket.itemIds);
      const selected = new Set(ticket.itemIds);
      const items = bucket.items.filter((entry) => entry.pinned || !selected.has(entry.id));
      return items.length === bucket.items.length ? structuredClone(bucket) : this.commit(bucket, items);
    });
  }

  private compose<T>(scope:PortalScope,request:DraftRequest,pending:(item:StagedItem,meta:PendingFile)=>T|undefined):(DshPromptContent|T)[] {
    const bucket = this.bucket(scope, request.expectedRevision), items = this.select(bucket, request.itemIds);
    const action = request.action ?? 'ask', prompt = promptFor(action);
    // No factory action means ordinary, explicitly selected attachments. A named action must be offered for every item.
    if (request.action !== undefined && items.some(item => !actionsFor(item).some(candidate => candidate.id === action))) throw new PortalError('invalid', 'Composer action is not available for this selection.');
    const upload=request.uploadFileIds?.length ? this.authorizedFiles(items,request.uploadFileIds) : undefined;
    const destination=request.receiptTarget ?? scope;
    validateScope(destination,this.hostId);
    const receipts = new Map<string, string>();
    for (const binding of request.receipts ?? []) {
      const item = items.find((entry) => entry.id === binding.itemId);
      if (!item?.blob || destination.sessionId===null || !sameScope(binding.scope,destination) || binding.sha256 !== item.blob.sha256
        || typeof binding.receiptId !== 'string' || !binding.receiptId.trim() || receipts.has(binding.itemId)) {
        throw new PortalError('invalid', 'Upload receipt is not bound to this exact scope and content.');
      }
      receipts.set(binding.itemId, binding.receiptId);
    }
    const inline = (item: StagedItem) => item.kind === 'image' && inlineImageTypes[item.mediaType] === true && item.blob!.byteLength <= imageByteLimit;
    // Every part is projected before an explicitly requested upload or native prompt is issued.
    const images = items.filter(inline);
    if (images.length > 20 || images.reduce((total, item) => total + item.blob!.byteLength, 0) > 200 * 1024 * 1024) throw new PortalError('limit', 'Native DSH inline image limits exceeded.');
    const content:(DshPromptContent|T)[] = prompt ? [{ type: 'text', text: prompt }] : [];
    for (const item of items) {
      if (item.kind==='text') { content.push({type:'text',text:item.text!}); continue; }
      if (inline(item)) {
        content.push({type:'image',mediaType:item.mediaType,data:this.#storage.readBytes(item).toString('base64'),name:item.name}); continue;
      }
      const receipt=receipts.get(item.id);
      if (receipt) { this.#storage.verifyBlob(item); content.push({type:'file',receiptId:receipt}); continue; }
      if (item.kind==='image' || upload?.has(item.id)) {
        const part=pending(item,{itemId:item.id,name:fileLabel(item.name),mediaType:item.mediaType,blob:{...item.blob!}});
        if(part!==undefined)content.push(part); continue;
      }
      let body:string|undefined;
      if(item.blob!.byteLength<=inlineTextByteLimit && isInlineTextMime(item.mediaType)) {
        body=selectedFileText(item.name,item.mediaType,this.#storage.readBytes(item));
      } else this.#storage.verifyBlob(item);
      content.push({type:'text',text:body ?? fileReferenceText(item)});
    }
    return content;
  }

  projectDraft(scope:PortalScope,request:DraftRequest):ComposerDraft {
    const pendingFiles:PendingFile[]=[];
    const content=this.compose<never>(scope,request,(item,meta)=>{this.#storage.verifyBlob(item);pendingFiles.push(meta);return undefined;});
    const base={scope:{...scope},revision:request.expectedRevision};
    return pendingFiles.length ? {...base,status:'requires-upload',pendingFiles} : {...base,status:'ready',content};
  }

  /** Only the explicit send action requests upload bytes. No persisted index paths cross this boundary. */
  materializeSubmission(scope:PortalScope,request:Omit<DraftRequest,'receipts'>):(DshPromptContent|AuthorizedFile)[] {
    return this.compose<AuthorizedFile>(scope,request,(item,file)=>{
      if (item.kind!=='file') throw new PortalError('invalid','This image cannot be sent inline; original retained.');
      return {type:'authorized-file',file,bytes:this.#storage.readBytes(item)};
    });
  }

  actions(scope: PortalScope, itemId: string): FactoryAction[] {
    return actionsFor(this.select(this.bucket(scope), [itemId])[0]);
  }

  prepareAction(scope: PortalScope, itemId: string, action: 'speak', expectedRevision: number, receipts?: readonly FileReceiptBinding[]): Promise<SpeechPreparation>;
  prepareAction(scope: PortalScope, itemId: string, action: FactoryActionId, expectedRevision: number, receipts?: readonly FileReceiptBinding[]): Promise<FactoryResult>;
  async prepareAction(scope: PortalScope, itemId: string, action: FactoryActionId, expectedRevision: number, receipts: readonly FileReceiptBinding[] = []): Promise<FactoryResult> {
    if (action === 'speak') {
      const boundScope = { ...scope };
      return this.enqueue<SpeechPreparation>(() => {
        const bucket = this.bucket(boundScope, expectedRevision), item = this.select(bucket, [itemId])[0];
        if (!actionsFor(item).some(entry => entry.id === 'speak')) throw new PortalError('invalid', 'Unknown or unavailable content-factory action.');
        // Check the saved CAS object without decoding its body or following an original path/reference.
        if (item.kind !== 'text') this.#storage.verifyBlob(item);
        return {
          kind: 'host-action', action: 'speak', requiresUserConfirmation: true,
          scope: boundScope, item: structuredClone(item), revision: bucket.revision,
          ...(item.kind === 'text' ? { source: 'text' as const, text: item.text! }
            : { source: 'selected-file' as const, sha256: item.blob!.sha256 }),
        };
      });
    }
    const item = this.select(this.bucket(scope, expectedRevision), [itemId])[0];
    const link = item.kind === 'text' ? inspectLink(item.text!) : null;
    if (!actionsFor(item, link).some((entry) => entry.id === action)) throw new PortalError('invalid', 'Unknown or unavailable content-factory action.');
    switch (action) {
      case 'ask': case 'translate': case 'ocr': case 'describe':
        return { kind: 'composer', draft: this.projectDraft(scope, { itemIds: [itemId], expectedRevision, action, receipts }) };
      case 'copy': return { kind: 'clipboard', text: item.text! };
      case 'inspect_file': {
        const headHex = this.#storage.readHeaderHex(item);
        return { kind: 'file-info', name: fileLabel(item.name), mediaType: item.mediaType, ...item.blob!, headHex };
      }
      case 'inspect_link': return { kind: 'link-info', link: link! };
      case 'decode': return { kind: 'text-result', values: [link!.decodedUrl!] };
      case 'copy_decoded': return { kind: 'clipboard', text: link!.decodedUrl! };
      case 'copy_name': return { kind: 'clipboard', text: item.name };
      case 'copy_path': return { kind: 'clipboard', text: item.sourcePath! };
      case 'copy_markdown': return { kind: 'clipboard', text: `[${item.name.replace(/[\\[\]]/g, '\\$&')}](<${link!.webUrl!}>)` };
      case 'todo': return { kind: 'todo-draft', scope: { ...scope }, itemId, text: item.text ?? item.name };
      case 'segment': case 'extract_links': {
        const text = item.kind === 'text' ? item.text : selectedFileBody(item.mediaType, this.#storage.readBytes(item));
        if (text === undefined) throw new PortalError('invalid', 'Local text analysis requires a valid UTF-8 text attachment.');
        return action === 'segment' ? segmentWords(text) : { kind: 'text-result', values: extractLinks(text) };
      }
      case 'extract_color':
        if (item.blob!.byteLength > imageByteLimit) throw new PortalError('limit', 'Color analysis accepts images up to 20 MiB.');
        return { kind: 'text-result', values: [await dominantColor(this.#storage.readBytes(item))] };
      default: return {
        kind: 'host-action', action, requiresUserConfirmation: true, scope: { ...scope }, item: structuredClone(item),
        ...(link?.webUrl ? { url: link.webUrl } : {}),
      };
    }
  }

  /** Read-only import: the selected index grants inline text, never access to its file references. */
  importSeeStaging(scope: PortalScope, stagingPath: string, expectedRevision: number, options: MigrationOptions = {}): Promise<MigrationReport> {
    const boundScope = { ...scope }, signal = options.signal;
    const selectedDirs = options.resourceDirs === undefined ? [] : [...options.resourceDirs];
    return this.enqueue(async () => {
      const bucket = this.bucket(boundScope, expectedRevision);
      if (!isAbsolute(stagingPath) || legacyPathReason(stagingPath)) throw new PortalError('invalid', 'Migration requires an explicitly selected local staging index, without traversal or credential/configuration paths.');
      const path = localInputPath(stagingPath), roots = legacyResourceDirs(selectedDirs);
      const raw = await readSelectedIndex(path, 8 * 1024 * 1024), sourceSha256 = digest(raw);
      this.check(signal);
      let legacy: unknown;
      try { legacy = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)); }
      catch { throw new PortalError('invalid', 'Expected a UTF-8 GXDE See staging.json version 1.'); }
      if (!isRecord(legacy) || legacy.version !== 1 || !Array.isArray(legacy.items)) throw new PortalError('invalid', 'Expected GXDE See staging.json version 1.');
      if (legacy.items.length > 10_000) throw new PortalError('limit', 'Legacy staging row limit exceeded.');
      const sourcePrefix = `${JSON.stringify([scopeKey(boundScope), path]).slice(0, -1)},`;
      const key = JSON.stringify([scopeKey(boundScope), path, sourceSha256]);
      const previous = this.#storage.state.imports.find(stamp => stamp.key === key);
      // Keep completed identities, not just surviving item IDs: deletion and later
      // user edits must not make a previously imported source row eligible again.
      const completed = new Set<string>();
      for (const stamp of this.#storage.state.imports) {
        if (stamp.key.startsWith(sourcePrefix)) for (const id of stamp.completed ?? []) completed.add(id);
      }
      for (const item of bucket.items) if (item.legacy?.stagingPath === path && validLegacyId(item.legacy.id)) completed.add(item.legacy.id);
      // Version-1 ledgers predate completed IDs. Their non-skipped row indices are
      // sufficient to retain tombstones when the same source is selected again.
      if (previous && previous.completed === undefined) {
        const skipped = new Set(previous.skipped.map(row => row.index));
        for (const [index, row] of legacy.items.entries()) {
          if (!skipped.has(index) && isRecord(row) && validLegacyId(row.id)) completed.add(row.id);
        }
      }
      const keys = new Set(bucket.items.map(itemKey)), additions = new Map<string, StagedItem>(), blobs = new Map<string, Uint8Array>();
      const skipped: MigrationReport['skipped'] = [], seen = new Set<string>();
      let imported = 0, deduplicated = 0, importBytes = 0;
      // See src/staging/stagingitem.h:21-25, stagingmodel.cpp:76-104,481-530.
      for (const [index, row] of legacy.items.entries()) {
        this.check(signal);
        const id = isRecord(row) && typeof row.id === 'string' ? row.id : '';
        if (!isRecord(row) || (row.type !== 0 && row.type !== 1 && row.type !== 2)
          || !validLegacyId(id) || seen.has(id)
          || typeof row.name !== 'string' || row.name.length > 1024 || row.name.includes('\0')
          || typeof row.checked !== 'boolean' || typeof row.pinned !== 'boolean'
          || !Number.isSafeInteger(row.createdAt) || (row.type === 1 ? typeof row.text !== 'string' : typeof row.uri !== 'string')) {
          skipped.push({ index, id, reason: 'invalid-item' }); continue;
        }
        seen.add(id);
        if (completed.has(id)) continue;
        let prepared: Prepared;
        if (row.type === 1) {
          if (!row.text) { skipped.push({ index, id, reason: 'empty-text' }); continue; }
          prepared = this.prepare({ kind: 'text', text: row.text as string, name: row.name });
        } else {
          let source: { path: string; bytes: Buffer };
          try { source = await readLegacyResource(row.uri as string, roots, this.#storage.limits.maxBlobBytes, signal); }
          catch (error) {
            if (!(error instanceof LegacyResourceError)) throw error;
            skipped.push({ index, id, name: row.name, uri: row.uri as string, reason: error.reason }); continue;
          }
          // Qt-readable formats outside our MIME table remain opaque original bytes.
          const detectedType = mediaTypeFor(source.path, source.bytes);
          const mediaType = row.type === 2 && !detectedType.startsWith('image/') ? 'application/octet-stream' : detectedType;
          prepared = this.prepare({ kind: row.type === 2 ? 'image' : 'file', name: row.name, mediaType, bytes: source.bytes }, source.path);
        }
        const itemIdentity = itemKey(prepared.item);
        if (keys.has(itemIdentity)) {
          deduplicated++;
        } else {
          prepared.item.pinned = row.pinned;
          prepared.item.checked = row.checked;
          prepared.item.createdAt = Number(row.createdAt);
          prepared.item.updatedAt = Number(row.createdAt);
          prepared.item.legacy = { stagingPath: path, id };
          additions.set(id, prepared.item); keys.add(itemIdentity); imported++;
          if (prepared.bytes) {
            const hash = prepared.item.blob!.sha256;
            if (!blobs.has(hash)) { blobs.set(hash, prepared.bytes); importBytes += prepared.bytes.byteLength; }
          } else importBytes += Buffer.byteLength(prepared.item.text!, 'utf8');
        }
        completed.add(id);
        if (bucket.items.length + imported > this.#storage.limits.maxItems) throw new PortalError('limit', 'Migration exceeds the staging item limit.');
        if (importBytes > this.#storage.limits.maxStoredBytes) throw new PortalError('limit', 'Migration exceeds host storage byte limit.');
      }
      this.check(signal);
      let items = bucket.items;
      if (additions.size) {
        // Place retried rows before their next surviving source anchor. Never
        // reorder pre-existing items, including rows a user has moved or edited.
        const anchors = new Map(bucket.items.filter(item => item.legacy?.stagingPath === path).map(item => [item.legacy!.id, item.id]));
        const before = new Map<string, StagedItem[]>();
        let pending: StagedItem[] = [];
        for (const row of legacy.items) {
          if (!isRecord(row) || typeof row.id !== 'string') continue;
          const anchor = anchors.get(row.id);
          if (anchor) {
            if (pending.length) { before.set(anchor, pending); pending = []; }
            anchors.delete(row.id);
          }
          const added = additions.get(row.id);
          if (added) { pending.push(added); additions.delete(row.id); }
        }
        items = [];
        for (const item of bucket.items) {
          const inserted = before.get(item.id);
          if (inserted) items.push(...inserted);
          items.push(item);
        }
        items.push(...pending);
      }
      const alreadyImported = previous !== undefined && imported === 0 && deduplicated === 0;
      const unchanged = alreadyImported && previous.completed?.length === completed.size && previous.skipped.length === skipped.length
        && previous.skipped.every((row, index) => row.index === skipped[index].index && row.id === skipped[index].id
          && row.reason === skipped[index].reason && row.uri === skipped[index].uri && row.name === skipped[index].name);
      const stamp: ImportStamp = { key, imported: (previous?.imported ?? 0) + imported, deduplicated: (previous?.deduplicated ?? 0) + deduplicated, skipped, completed: [...completed] };
      const snapshot = unchanged ? structuredClone(bucket) : await this.commit(bucket, items, blobs, stamp);
      return { stagingPath: path, sourceSha256, alreadyImported, imported, deduplicated, skipped: structuredClone(skipped), snapshot };
    }, signal);
  }

  close(): Promise<void> {
    if (this.#closing) return this.#closing;
    this.#closed = true;
    this.#deliveries.clear();
    this.#closing = this.#tail.then(() => this.#storage.close());
    return this.#closing;
  }
}

export function apply(ctx: Context, config: PortalConfig = {}): void | Promise<void> {
  if (config.sharedLocalWriter) return mountLocalWriter(ctx, config, mount);
  mount(ctx, new PortalService(config));
}

function mount(ctx: Context, service: PortalService, close = () => service.close()): void {
  // Cordis 4.1 owns and withdraws the provision on plugin unload; effect drains local IO.
  ctx.effect(() => close);
  ctx.provide('gxdePortal', service);
  mountSender(ctx, service);
  // Stock Connection authenticates the carrier and admits only owner Peers to exact routes.
  ctx.inject(['connection'], host => {
    host.effect(() => host.connection.fetch.register(stagingRoute(service)), 'gxde-portal: desktop staging route');
  });
  mountPortalPanel(ctx, service);
}
