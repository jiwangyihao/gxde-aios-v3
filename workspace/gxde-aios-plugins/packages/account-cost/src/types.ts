export type Protocol = 'openai' | 'anthropic' | 'gemini';

/** Internal service data, not a new HTTP/WS protocol. Only the four tariff buckets are disjoint. */
export interface Usage {
  inputTokens?: number;
  outputTokens?: number;
  cacheReadTokens?: number;
  cacheWriteTokens?: number;
  /** Provider/native total, retained as advisory data rather than an extra tariff bucket. */
  totalTokens?: number;
  /** A subset of outputTokens, never an additional charge. */
  reasoningTokens?: number;
}

export interface Tariff {
  currency: string;
  /** User/provider supplied provenance, never inferred from a model display name. */
  source: string;
  input?: number;
  output?: number;
  cachedRead?: number;
  cachedWrite?: number;
}

/** A frozen edition of a public standard-inference price table. Bounds describe evidence, not a vendor expiry. */
export interface CatalogRate extends Tariff {
  input: number;
  output: number;
  cachedRead: number;
  /** Dated time-band notice when distinct from the unit-price publication. */
  scheduleSource?: string;
  version: string;
  fromInclusive: number;
  untilExclusive: number;
  timeZone: 'UTC' | 'Asia/Shanghai';
  band: 'standard' | 'peak' | 'off-peak';
}

export type CatalogOrigin = 'https://api.mistral.ai' | 'https://api.deepseek.com';
export type CatalogMiss = 'non-catalog-endpoint' | 'endpoint-unverified' | 'request-time-unknown' | 'no-covered-rate';
export interface CatalogSnapshot extends Pick<CatalogRate, 'version' | 'fromInclusive' | 'untilExclusive' | 'timeZone' | 'band' | 'input' | 'cachedRead' | 'output' | 'scheduleSource'> {
  origin: CatalogOrigin;
  via: 'configured-account' | 'adapter-endpoint';
  perTokens: 1000000;
}

export interface Model {
  id: string;
  /** Optional catalog facts, not proof of an active route or permission to send images. */
  name?: string;
  maxTokens?: number;
  inputModalities?: ('text' | 'image')[];
  /** Metadata in the adopted account catalog, not a native runtime override. */
  contextWindowSize?: number;
  priceDescription?: string;
  /** All prices are per million tokens. Absent dimensions remain unknown. */
  pricing?: Tariff;
}

/** Local, short-lived edit of exactly one account's catalog. No credential or transport handle is exposed. */
export interface ModelCatalogPreview {
  /** Detached rows in provider order; editing these values cannot change a pending selection. */
  readonly models: readonly Model[];
  /** Omit IDs to adopt the listing, or explicitly select/reorder listed and already saved IDs. */
  save(modelIds?: readonly string[]): Account;
}

/** Token counts from independent sources. An unverified adapter budget is not a known capacity. */
export interface ModelWindow {
  accountId: string;
  model: string;
  nativeProvider: string | null;
  catalogWindow: number | null;
  inheritedWindow: number | null;
  overrideWindow: number | null;
  runtimeWindow: number | null;
  knownWindow: number | null;
  source: 'user-override' | 'profile' | 'adapter-only' | 'unknown';
  revision: number | null;
  writable: boolean;
}

export interface Account {
  id: string;
  name: string;
  providerId: string;
  protocol: Protocol;
  baseUrl: string;
  credentialRef: string;
  /** Existing native DSH provider route, independently configured with this account's credential. */
  nativeProvider?: string;
  /** auto: official DeepSeek only; gateway: opt into New API quota; dashboard: opt into used-amount contract only. */
  billing?: 'auto' | 'gateway' | 'dashboard' | 'none';
  models: Model[];
}

export interface Scope {
  hostId: string;
  workspaceId: string | null;
  sessionId: string;
}

export interface Route {
  scope: Scope;
  accountId: string;
  model: string;
}

export interface Money {
  amount: number;
  /** null means the provider supplied no usable unit; never silently USD. */
  currency: string | null;
}

export type BillingSource = '/user/balance' | '/api/usage/token/' | '/v1/dashboard/billing/usage';
export type BillingEndpoint = BillingSource | '/api/status';
export type BillingReason = 'disabled' | 'unsupported-source' | 'credential-unavailable' | 'unauthorized' | 'expired' |
  'missing-data' | 'invalid-data' | 'unreachable' | 'provider-error' | 'rate-limited' | 'timeout' | 'cancelled' |
  'account-changed' | 'redirect-refused';

export interface BalanceValues {
  used?: Money[];
  /** Each element is one currency. Granted and topped-up balances are components of its total, not additional funds. */
  remaining?: Array<Money & { granted?: number; toppedUp?: number }>;
  /** DeepSeek is_available: permission to make API calls, distinct from successful retrieval of the balance. */
  providerAvailable?: boolean;
  unlimited?: boolean;
}

interface BillingIdentity {
  kind: 'provider-billing';
  accountId: string;
  scope: 'account' | 'apiKey';
  origin: string;
  /** Local observation/attempt instant in Unix milliseconds; not a vendor settlement timestamp. */
  checkedAt: number;
}

export interface AvailableBilling extends BillingIdentity, BalanceValues {
  status: 'available';
  source: BillingSource;
  /** A cache hit retains the original checkedAt; the value must not be displayed as current at or after expiresAt. */
  cached: boolean;
  expiresAt: number;
}

export type Billing = AvailableBilling | (BillingIdentity & { [K in keyof BalanceValues]?: never } & {
  status: 'unsupported' | 'unavailable';
  reason: BillingReason;
  source?: BillingSource;
  failedAt?: BillingEndpoint;
  httpStatus?: number;
});

export interface BillingReadOptions { refresh?: boolean }

export interface Estimate {
  kind: 'tariff-estimate';
  status: 'priced' | 'partial' | 'unpriced';
  currency: string | null;
  amount: number | null;
  knownSubtotal: number | null;
  missingDimensions: string[];
  missingPrices: string[];
  source?: string;
  /** For a catalog estimate, source/currency above and the applied rate snapshot below form one historical fact. */
  catalog?: CatalogSnapshot;
  catalogUnavailable?: CatalogMiss;
}

export interface NativeSettlement {
  provider: string;
  seq: number;
  turn: number;
  step: number;
  eventType: 'assistant/message' | 'assistant/attempt';
  /** Same-attempt structured provider receipt, distinct from normalized tokens and any local estimate. */
  reportedSource?: { field: 'usage.cost'; baseUrl: string };
  /** Native adapters may initialize these required counts without receiving wire usage. */
  unverifiedZeroDimensions?: ('inputTokens' | 'outputTokens' | 'totalTokens')[];
}

export interface RequestRecord {
  id: string;
  scope: Scope;
  accountId: string;
  model: string;
  /** Unix milliseconds at dispatch, or an explicit trusted receipt timestamp; absent on older/undated rows. */
  requestedAt?: number;
  usage: Usage;
  usageSource: 'provider' | 'native-normalized';
  native?: NativeSettlement;
  partial: boolean;
  reported: Money | null;
  estimate: Estimate;
}

export interface State {
  version: 1;
  accounts: Account[];
  routes: Route[];
  requests: RequestRecord[];
}
