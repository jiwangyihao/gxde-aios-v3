import type { RequestedProvider, SearchProvider } from './types.js';

/** qwen-web-search.ts::selectBackend tests DashScope first, then web-search-providers.ts::searchServices. */
export const DEFAULT_PRIORITY: readonly SearchProvider[] = Object.freeze(['dashscope', 'deepseek', 'exa', 'perplexity']);
export const SEARCH_PROVIDERS = Object.freeze(['dashscope', 'deepseek', 'exa', 'perplexity', 'gemini'] as const);
export const DEFAULT_TIMEOUT_MS = 120_000;
export const DEFAULT_SESSION_LIMIT = 200;

export function isSearchProvider(value: unknown): value is SearchProvider {
  return SEARCH_PROVIDERS.includes(value as SearchProvider);
}

/** Portable display/ordering preferences, not a Host credential binding, fallback grant or spending limit. */
export interface SearchPreferences {
  provider: RequestedProvider;
  priority: SearchProvider[];
  timeoutMs: number;
}

function invalid(): never { throw new TypeError('Invalid portable search preferences'); }

/** Import only a plain JSON object containing exactly these three bounded values. No echoed input on error. */
export function validatePreferences(input: unknown): SearchPreferences {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) return invalid();
  const keys = Object.keys(input);
  if (keys.length !== 3 || !Object.hasOwn(input, 'provider') || !Object.hasOwn(input, 'priority') || !Object.hasOwn(input, 'timeoutMs')) return invalid();
  const { provider, priority, timeoutMs } = input as Record<string, unknown>;
  if ((provider !== 'auto' && !isSearchProvider(provider)) || !Array.isArray(priority) || !priority.length ||
      priority.length > SEARCH_PROVIDERS.length || !priority.every(isSearchProvider) || new Set(priority).size !== priority.length ||
      typeof timeoutMs !== 'number' || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 600_000) return invalid();
  return { provider, priority: [...priority], timeoutMs };
}

/** The native described namespace may also contain local enablement/presence markers. Never copy or recursively scrub it. */
export function projectPreferences(value: unknown): SearchPreferences {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return invalid();
  const v = value as Record<string, unknown>;
  return validatePreferences({ provider: v.provider === undefined ? 'auto' : v.provider,
    priority: v.priority === undefined ? DEFAULT_PRIORITY : v.priority, timeoutMs: v.timeoutMs === undefined ? DEFAULT_TIMEOUT_MS : v.timeoutMs });
}
