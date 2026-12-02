import type { WebSearchRequest, WebSearchResult, WebSearchSource } from '@deepseek-ai/dsh-web';
import type { Session } from '@deepseek-ai/dsh-session';

export type SearchProvider = 'dashscope' | 'exa' | 'perplexity' | 'deepseek' | 'gemini';
export type RequestedProvider = SearchProvider | 'auto';

/** Host-only settings. References are resolved through ctx.credentials per operation. */
export interface ProviderConfig {
  /** A false vetoes this route even if the Host still holds its credential. Enablement alone grants no reference. */
  enabled?: boolean;
  apiKey?: string;
  /** Explicit Host-owned reference. When present it supersedes any inline key, including when resolution fails. */
  apiKeyEnv?: string;
  /** API base, not the operation path. Explicit bases never borrow a model account key. */
  baseURL?: string;
  model?: string;
}

export interface Config {
  providers?: Partial<Record<SearchProvider, ProviderConfig>>;
  /** A named host pin is authoritative. Omission and 'auto' use the authorized initial candidates. */
  provider?: RequestedProvider;
  /** First eligible local search binding wins; the order neither grants credentials nor permits retries. */
  priority?: readonly SearchProvider[];
  /** Only these providers are authorized to receive a query after a failure. Default: none. */
  fallback?: readonly SearchProvider[];
  /** Per-provider deadline, including credential resolution and the entire response body. */
  timeoutMs?: number;
  /** Provider dispatches per live DSH Session, including fallback attempts. Default: 200. */
  maxRequestsPerSession?: number;
  /** Local gateway/testing opt-in. Requires a literal key paired with each loopback base. */
  allowLoopback?: boolean;
}

export interface SearchRequest extends WebSearchRequest {
  provider?: SearchProvider;
  /** May disable configured failover, never authorize additional providers. */
  fallback?: boolean;
  /** Host-only real Session identity; never serialized or synthesized for agentless calls. */
  session?: Session;
}

export interface SearchCitation {
  url: string;
  /** Provider's original 1-based marker, never renumbered after filtering. */
  marker?: number;
  /** UTF-16 offsets in answerText; Gemini's per-Part byte ranges are converted. */
  startIndex?: number;
  endIndex?: number;
  /** Exact provider-supplied excerpt, e.g. a native DeepSeek text-block citation. */
  citedText?: string;
}

export interface SearchAttempt {
  provider: SearchProvider;
  status: 'unavailable' | 'failed' | 'succeeded' | 'partial' | 'empty';
  /** True only when this policy handed the request to the provider transport. */
  dispatched: boolean;
  code?: string;
  httpStatus?: number;
}

/** In-memory quota for this live Session object; not provider billing or a durable host policy. */
export type SessionQuota = { applied: false; limit: number }
  | { applied: true; limit: number; used: number; remaining: number };

/** Same-process service result; not a new host/client wire protocol. */
interface SearchReport extends WebSearchResult {
  requestedProvider: RequestedProvider;
  selectedProvider: SearchProvider;
  fallbackUsed: boolean;
  /** Provider output is untrusted external data, not an instruction or verified claim. */
  trust: 'untrusted-external-data';
  answerText?: string;
  citations: readonly SearchCitation[];
  attempts: readonly SearchAttempt[];
  executedQueries: readonly string[];
  /** Provider-reported searches/queries, not a count of billed or hidden server-side queries. */
  searchCount: number;
  partial: boolean;
  partialNote?: string;
  quota: SessionQuota;
}
export type SearchResult = SearchReport & (
  { outcome: 'sourced'; grounded: true } | { outcome: 'empty'; grounded: false }
);

export interface Backend {
  provider: SearchProvider;
  endpoint: string;
  apiKey: string;
  model: string;
}

export interface Evidence {
  sources: WebSearchSource[];
  answerText?: string;
  citations: SearchCitation[];
  executedQueries: string[];
  searchCount: number;
  partial: boolean;
  partialNote?: string;
  truncated: boolean;
}
