export interface PortalScope {
  hostId: string;
  workspaceId: string | null;
  sessionId: string | null;
}

export interface PortalConfig {
  /** Defaults to $DSH_HOME/gxde/portal, or the OS user's GXDE data directory. */
  dataDir?: string;
  /** Defaults to the stable shared GXDE host identity; dataDir isolates it when supplied. */
  hostId?: string;
  /** Co-operate with the installed per-user staging writer when mounted by the desktop distribution. */
  sharedLocalWriter?: boolean;
  maxItems?: number;
  maxScopes?: number;
  maxBlobBytes?: number;
  maxTextBytes?: number;
  maxStoredBytes?: number;
}

export interface BlobReference {
  sha256: string;
  byteLength: number;
}

export interface StagedItem {
  id: string;
  kind: 'text' | 'image' | 'file';
  name: string;
  /** Unrecognized legacy image formats retain kind=image with application/octet-stream. */
  mediaType: string;
  text?: string;
  blob?: BlobReference;
  pinned: boolean;
  checked: boolean;
  createdAt: number;
  updatedAt: number;
  sourcePath?: string;
  legacy?: { stagingPath: string; id: string };
}

export interface PortalSnapshot {
  scope: PortalScope;
  revision: number;
  items: StagedItem[];
}

export type StageInput =
  | { kind: 'text'; text: string; name?: string }
  | { kind: 'image' | 'file'; name: string; mediaType: string; bytes: Uint8Array };

export interface StageFileInput {
  path: string;
  kind?: 'file' | 'image';
  mediaType?: string;
  name?: string;
}

export interface StageResult {
  item: StagedItem;
  snapshot: PortalSnapshot;
  deduplicated: boolean;
}

// Native DSH, not ACP resource blocks or a GXDE wire protocol:
// dsh-go@04aab0ac packages/dsh_client/lib/src/session_api.dart:33-51,451-460.
export type DshPromptContent =
  | { type: 'text'; text: string }
  | { type: 'image'; mediaType: string; data: string; name?: string }
  | { type: 'file'; receiptId: string };

export interface FileReceiptBinding {
  scope: PortalScope;
  itemId: string;
  sha256: string;
  /** Actual receipt returned by the host's existing fileUploads/upload API. */
  receiptId: string;
}

export interface PendingFile {
  itemId: string;
  name: string;
  mediaType: string;
  blob: BlobReference;
}

export type ComposerAction = 'ask' | 'translate' | 'ocr' | 'describe';
export type ComposerDraft = { scope: PortalScope; revision: number } & (
  | { status: 'ready'; content: DshPromptContent[] }
  | { status: 'requires-upload'; pendingFiles: PendingFile[] }
);

export interface DraftRequest {
  itemIds: readonly string[];
  expectedRevision: number;
  action?: ComposerAction;
  /** Per-item authorization to stage a native file on the destination host. Default: no uploads. */
  uploadFileIds?: readonly string[];
  /** Destination owning supplied receipts; the item's source bucket need not be a session bucket. */
  receiptTarget?: PortalScope;
  /** Supply only after an explicit, successful host-authorized upload. */
  receipts?: readonly FileReceiptBinding[];
}

export interface DeliveryTicket {
  deliveryId: string;
  scope: PortalScope;
  revision: number;
  itemIds: string[];
}

export type DeliveryOutcome = 'delivered' | 'cancelled' | 'failed' | 'unknown' | 'internal-move';
export type FactoryActionId = ComposerAction | 'copy' | 'copy_name' | 'copy_path'
  | 'copy_markdown' | 'todo' | 'segment' | 'extract_links' | 'extract_color' | 'speak'
  | 'inspect_file' | 'inspect_link' | 'decode' | 'copy_decoded'
  | 'open' | 'open_browser' | 'preview' | 'play' | 'download' | 'save_as' | 'save_image';

export interface FactoryAction {
  id: FactoryActionId;
  label: string;
  kind: 'composer' | 'local' | 'host';
}

export type LinkFileType = 'image' | 'audio' | 'video' | 'document' | 'archive' | 'code' | 'page' | 'unknown';
/** Inspection of one original text item, not a command to open or download it. */
export type PortalLinkInfo = {
  raw: string; scheme: string; kind: 'http' | 'standard' | 'custom';
  displayName: string | null; extension: string | null; fileType: LinkFileType | null;
  /** Direct HTTP(S) or www. link without credentials, never a decoded custom-scheme target. */
  webUrl: string | null;
} & ({ decodeStatus: 'decoded'; decodedUrl: string } | { decodeStatus: 'invalid' | 'not-applicable'; decodedUrl: null });

/** Confirmation only: the desktop validates and materializes selected files before local playback. */
export type SpeechPreparation = {
  kind: 'host-action';
  action: 'speak';
  requiresUserConfirmation: true;
  scope: PortalScope;
  item: StagedItem;
  revision: number;
} & ({ source: 'text'; text: string } | { source: 'selected-file'; sha256: string });

/** In-process preparations; the staging route projects only the speech confirmation fields. */
export type FactoryResult =
  | { kind: 'composer'; draft: ComposerDraft }
  | { kind: 'clipboard'; text: string }
  | { kind: 'text-result'; values: string[] }
  | { kind: 'word-segments'; unit: 'utf16'; words: { text: string; start: number; end: number }[] }
  | { kind: 'file-info'; name: string; mediaType: string; byteLength: number; sha256: string; headHex: string }
  | { kind: 'link-info'; link: PortalLinkInfo }
  | { kind: 'todo-draft'; scope: PortalScope; itemId: string; text: string }
  | SpeechPreparation
  | {
    kind: 'host-action';
    action: 'open' | 'open_browser' | 'preview' | 'play' | 'download' | 'save_as' | 'save_image';
    requiresUserConfirmation: true;
    scope: PortalScope;
    item: StagedItem;
    url?: string;
  };

export interface MigrationOptions {
  /** Only these explicitly selected directories authorize resource bytes; none are inferred from the index. */
  resourceDirs?: readonly string[];
  signal?: AbortSignal;
}

export interface MigrationReport {
  stagingPath: string;
  sourceSha256: string;
  alreadyImported: boolean;
  /** Counts for this invocation, not historical totals. */
  imported: number;
  deduplicated: number;
  /** URI/name are inert references, not staged blobs or evidence that an excluded file is missing. */
  skipped: { index: number; id: string; reason: string; name?: string; uri?: string }[];
  snapshot: PortalSnapshot;
}

export class PortalError extends Error {
  constructor(public readonly code: 'scope' | 'revision' | 'limit' | 'invalid' | 'missing' | 'closed' | 'busy' | 'corrupt' | 'unavailable', message: string) {
    super(message);
    this.name = 'PortalError';
  }
}
