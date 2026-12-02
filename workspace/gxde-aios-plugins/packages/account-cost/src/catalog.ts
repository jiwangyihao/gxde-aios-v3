import { estimate } from './accounting.js';
import { deepseekCatalogRate } from './deepseek-tariff.js';
import { mistralCatalogRate } from './mistral-tariff.js';
import type { Account, CatalogMiss, CatalogOrigin, Estimate, Protocol, Usage } from './types.js';

export function requestTime(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || Math.abs(value) > 8_640_000_000_000_000) {
    throw new TypeError('account-cost: requestedAt must be a valid Unix instant in milliseconds');
  }
  return value;
}

/** Only documented standard roots, not regional, batch, unrelated same-host paths, or provider names. */
export function catalogOrigin(protocol: Protocol, base: string): CatalogOrigin | undefined {
  // Account endpoints are sanitized by saveAccount; a runtime adapter endpoint need not be.
  const url = URL.parse(base);
  if (!url || url.username || url.password || url.search || url.hash) return undefined;
  const path = url.pathname.replace(/\/$/, '');
  const standard = protocol === 'openai' && (path === '' || path === '/v1');
  if (url.origin === 'https://api.mistral.ai' && standard) return url.origin;
  if (url.origin === 'https://api.deepseek.com' && (standard ||
      (protocol === 'anthropic' && (path === '/anthropic' || path === '/anthropic/v1')))) return url.origin;
  return undefined;
}

function unavailable(usage: Usage, reason: CatalogMiss): Estimate {
  const result = estimate(usage);
  result.catalogUnavailable = reason;
  return result;
}

/** No I/O. A local quote describes this configured account; an automatic native settlement additionally needs transport evidence. */
export function estimateAt(account: Account, model: string, usage: Usage, at: number | undefined, verifiedNativeEndpoint?: boolean): Estimate {
  const custom = account.models.find(entry => entry.id === model)?.pricing;
  if (custom) return estimate(usage, custom); // even partial custom prices win; never blend two tariffs
  const origin = catalogOrigin(account.protocol, account.baseUrl);
  if (!origin) return unavailable(usage, 'non-catalog-endpoint');
  if (verifiedNativeEndpoint === false) return unavailable(usage, 'endpoint-unverified');
  if (at === undefined) return unavailable(usage, 'request-time-unknown');
  const rate = origin === 'https://api.mistral.ai' ? mistralCatalogRate(model, at) : deepseekCatalogRate(model, at);
  if (!rate) return unavailable(usage, 'no-covered-rate');
  const { version, fromInclusive, untilExclusive, timeZone, band, input, output, cachedRead, scheduleSource } = rate;
  // Both public tables quote cache hits and uncached input, not a separate cache-creation product.
  // A separately supplied write bucket needs its own evidenced rate; never charge it by analogy.
  const result = estimate(usage, rate);
  result.catalog = { version, fromInclusive, untilExclusive, timeZone, band, origin,
    ...(scheduleSource === undefined ? {} : { scheduleSource }),
    via: verifiedNativeEndpoint === true ? 'adapter-endpoint' : 'configured-account',
    perTokens: 1_000_000, input, output, cachedRead };
  return result;
}
