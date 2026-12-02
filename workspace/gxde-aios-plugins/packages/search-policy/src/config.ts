import z from '@deepseek-ai/schemastery';
import { DEFAULT_PRIORITY, DEFAULT_TIMEOUT_MS, SEARCH_PROVIDERS } from './preferences.js';
import type { Config as PolicyOptions, ProviderConfig, RequestedProvider, SearchProvider } from './types.js';

/** Cordis owns these stable read cells for the lifetime of one plugin instance. */
interface Live<T> { get(): T }
export interface ActiveSearchConfig {
  provider: Live<RequestedProvider>;
  priority: Live<readonly SearchProvider[]>;
  timeoutMs: Live<number>;
  providers: Record<SearchProvider, Pick<ProviderConfig, 'apiKey' | 'baseURL' | 'model'> & {
    enabled: Live<boolean | undefined>; apiKeyEnv: Live<string | undefined>;
  }>;
  fallback?: readonly SearchProvider[];
  maxRequestsPerSession?: number;
  allowLoopback?: boolean;
}

const id = z.union(SEARCH_PROVIDERS);
const binding = z.object({
  enabled: z.boolean().volatile(),
  // This field is a WRITE-ONLY reference on the native settings surface; not a portable name or a credential value.
  apiKeyEnv: z.string().max(256).pattern(/^[A-Za-z_][A-Za-z0-9_]*$/).role('secret').volatile(),
  // Legacy local deployment knobs are NOT settings-form fields. Never dump a raw Cordis profile as a safe export.
  apiKey: z.string().role('secret'), baseURL: z.string(), model: z.string(),
}).default({});

/** DSH derives the existing settings namespace from volatile fields in this schema. No alternate config store. */
export const searchConfig = z.object({
  provider: z.union(['auto', ...SEARCH_PROVIDERS]).default('auto').volatile(),
  priority: z.array(id).min(1).max(SEARCH_PROVIDERS.length).default([...DEFAULT_PRIORITY]).volatile(),
  timeoutMs: z.number().step(1).min(1).max(600_000).default(DEFAULT_TIMEOUT_MS).volatile(),
  providers: z.object({ dashscope: binding, deepseek: binding, exa: binding, perplexity: binding, gemini: binding }).default({}),
  fallback: z.array(id).max(SEARCH_PROVIDERS.length), maxRequestsPerSession: z.number().step(1).min(1).max(10_000),
  allowLoopback: z.boolean(),
});

/** Volatile cells keep their identity over form edits. Snapshot their values at the beginning of each operation. */
export function liveOptions(config: ActiveSearchConfig): PolicyOptions {
  const providers: Partial<Record<SearchProvider, ProviderConfig>> = {};
  for (const name of SEARCH_PROVIDERS) {
    const row = config.providers[name];
    providers[name] = { get enabled() { return row.enabled.get(); }, get apiKeyEnv() { return row.apiKeyEnv.get(); },
      apiKey: row.apiKey, baseURL: row.baseURL, model: row.model };
  }
  return { providers, get provider() { return config.provider.get(); },
    get priority() { return config.priority.get(); }, get timeoutMs() { return config.timeoutMs.get(); },
    fallback: config.fallback, maxRequestsPerSession: config.maxRequestsPerSession,
    allowLoopback: config.allowLoopback };
}
