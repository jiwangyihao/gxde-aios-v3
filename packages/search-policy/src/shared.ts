import { once } from 'node:events';
import { WebError } from '@deepseek-ai/dsh-web';
import type { RequestedProvider, SearchAttempt, SearchProvider, SessionQuota } from './types.js';

/** Error text deliberately excludes provider bodies, endpoints and exception causes (which can contain keys). */
export class SearchPolicyError extends WebError {
  constructor(
    code: string,
    message: string,
    readonly requestedProvider: RequestedProvider,
    readonly selectedProvider: SearchProvider | null,
    readonly attempts: readonly SearchAttempt[],
    readonly quota?: SessionQuota,
    readonly fallbackUsed = false,
  ) {
    super(message, code);
  }
}

export class BackendError extends Error {
  constructor(readonly code: string, readonly httpStatus?: number) {
    super(code);
  }
}

export function record(value: unknown): Record<string, unknown> | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

export function text(value: unknown): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined;
}

export function webURL(value: unknown): string | undefined {
  if (typeof value !== 'string' || !/^https?:\/\//i.test(value)) return undefined;
  try {
    const url = new URL(value);
    if (url.username || url.password) return undefined;
    return url.href;
  } catch {
    return undefined;
  }
}

/** Race only local credential work; HTTP cancellation is passed to fetch and its body reader. */
export async function abortable<T>(work: () => Promise<T>, signal: AbortSignal): Promise<T> {
  signal.throwIfAborted();
  const cleanup = new AbortController();
  const aborted = once(signal, 'abort', { signal: cleanup.signal }).then(() => {
    throw signal.reason;
  });
  try {
    return await Promise.race([Promise.resolve().then(() => {
      signal.throwIfAborted();
      return work();
    }), aborted]);
  } finally {
    cleanup.abort();
  }
}
