import type { Account, Estimate, Money, NativeSettlement, RequestRecord, Tariff, Usage } from './types.js';

export const usageDimensions = [
  'inputTokens', 'outputTokens', 'cacheReadTokens', 'cacheWriteTokens', 'totalTokens', 'reasoningTokens',
] as const;

export function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : {};
}

export function count(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

export function amount(value: unknown): number | undefined {
  if (typeof value !== 'number' && (typeof value !== 'string' || !value.trim())) return undefined;
  const result = Number(value);
  return Number.isFinite(result) ? result : undefined;
}

export function currency(value: unknown): string | null {
  return typeof value === 'string' && /^[A-Z]{3}$/.test(value) ? value : null;
}

// A syntactically valid three-letter placeholder (e.g. XXX or ZZZ) is not a payable unit.
const payableUnits = new Set(Intl.supportedValuesOf('currency'));
export function reportedCurrency(value: unknown): string | null {
  return typeof value === 'string' && value !== 'XXX' && payableUnits.has(value) ? value : null;
}

export function normalizeUsage(value: unknown): Usage {
  const raw = object(value);
  const usage: Usage = {};
  for (const key of usageDimensions) {
    const n = count(raw[key]);
    if (n !== undefined) usage[key] = n;
  }
  return usage;
}

/** DSH/pi-ai initialize required counts to zero; the native contract cannot prove those wire zeros. */
export function nativeUsage(value: unknown): { usage: Usage; unverifiedZeroDimensions: NonNullable<NativeSettlement['unverifiedZeroDimensions']> } {
  const usage = normalizeUsage(value);
  const unverifiedZeroDimensions: NonNullable<NativeSettlement['unverifiedZeroDimensions']> = [];
  for (const dimension of ['inputTokens', 'outputTokens', 'totalTokens'] as const) {
    if (usage[dimension] !== 0) continue;
    delete usage[dimension];
    unverifiedZeroDimensions.push(dimension);
  }
  return { usage, unverifiedZeroDimensions };
}

/** No fallback cache tariff, currency conversion, or invented zero dimensions. */
export function estimate(usage: Usage, tariff?: Tariff): Estimate {
  const missingDimensions: string[] = [];
  const missingPrices: string[] = [];
  let subtotal = 0;
  let known = false;
  for (const [dimension, price] of [
    ['inputTokens', 'input'], ['outputTokens', 'output'],
    ['cacheReadTokens', 'cachedRead'], ['cacheWriteTokens', 'cachedWrite'],
  ] as const) {
    const tokens = count(usage[dimension]);
    const rate = tariff?.[price];
    if (tokens === undefined) {
      missingDimensions.push(dimension);
    } else if (tokens === 0) {
      known = true;
    } else if (typeof rate !== 'number' || !Number.isFinite(rate) || rate < 0) {
      missingPrices.push(price);
    } else {
      subtotal += tokens * rate / 1_000_000;
      known = true;
    }
  }
  const unit = currency(tariff?.currency);
  const complete = unit !== null && missingDimensions.length === 0 && missingPrices.length === 0;
  if (!Number.isFinite(subtotal)) throw new Error('account-cost: estimate exceeds numeric range');
  return {
    kind: 'tariff-estimate', status: complete ? 'priced' : known && unit ? 'partial' : 'unpriced',
    currency: unit, amount: complete ? subtotal : null,
    knownSubtotal: known && unit ? subtotal : null, missingDimensions, missingPrices,
    ...(tariff ? { source: tariff.source } : {}),
  };
}

/** One effective charge; historical estimates remain unchanged and are never added to reports. */
export function chargeFor(record: Pick<RequestRecord, 'reported' | 'estimate'>): { source: 'reported' | 'estimated'; amount: number; currency: string } | null {
  const reported = record.reported;
  const reportedUnit = reportedCurrency(reported?.currency);
  if (reported && reportedUnit !== null && Number.isFinite(reported.amount) && reported.amount >= 0) {
    return { source: 'reported', amount: reported.amount, currency: reportedUnit };
  }
  const estimate = record.estimate;
  const estimatedUnit = currency(estimate.currency);
  if (estimate.status !== 'priced' || estimate.amount === null || estimatedUnit === null || !Number.isFinite(estimate.amount) || estimate.amount < 0) return null;
  return { source: 'estimated', amount: estimate.amount, currency: estimatedUnit };
}

/** Monetary evidence from a provider's structured usage object, never a catalog-derived total. */
export function providerMoney(baseUrl: string, payload: unknown): Money | null {
  const raw = object(payload), cost = raw.cost;
  if (typeof cost !== 'number' || !Number.isFinite(cost) || cost < 0) return null;
  // Only the documented official OpenRouter origin supplies an omitted unit.
  const unit = raw.currency === undefined && new URL(baseUrl).origin === 'https://openrouter.ai' ? 'USD' : raw.currency;
  return { amount: cost, currency: reportedCurrency(unit) };
}

/**
 * Wire mapping: gxde-ai-core@13ed7b77 packages/core/src/providers/contentGenerator.ts
 * (OpenAI cost/currency/cache counters), and native DSH TokenUsage's disjoint convention.
 * pi-ai@1.7.0 api/openai-completions.js also supports separate cache writes and reasoning.
 * Missing cache-read counters stay unknown; provider input totals must not be double-counted.
 */
export function providerUsage(account: Account, payload: unknown): { usage: Usage; reported: Money | null } {
  const raw = object(payload);
  let usage: Usage;
  if (account.protocol === 'anthropic') {
    usage = normalizeUsage({
      inputTokens: raw.input_tokens, outputTokens: raw.output_tokens,
      cacheReadTokens: raw.cache_read_input_tokens, cacheWriteTokens: raw.cache_creation_input_tokens,
    });
  } else if (account.protocol === 'gemini') {
    const input = count(raw.promptTokenCount);
    const cached = count(raw.cachedContentTokenCount);
    const output = count(raw.candidatesTokenCount);
    const thoughts = count(raw.thoughtsTokenCount);
    usage = normalizeUsage({
      inputTokens: input !== undefined && cached !== undefined && cached <= input ? input - cached : undefined,
      // Gemini reports thoughts separately; absence cannot establish a zero thought bill.
      outputTokens: output !== undefined && thoughts !== undefined ? output + thoughts : undefined,
      cacheReadTokens: cached,
      totalTokens: raw.totalTokenCount, reasoningTokens: thoughts,
    });
  } else {
    const input = count(raw.prompt_tokens);
    const details = object(raw.prompt_tokens_details);
    const hit = count(details.cached_tokens ?? raw.prompt_cache_hit_tokens ?? raw.cached_tokens);
    const miss = count(raw.prompt_cache_miss_tokens);
    // Retain the existing no-separate-write convention only when the field is absent.
    const write = details.cache_write_tokens === undefined ? 0 : count(details.cache_write_tokens);
    const uncached = miss ?? (input !== undefined && hit !== undefined && hit <= input ? input - hit : undefined);
    usage = normalizeUsage({
      inputTokens: uncached !== undefined && write !== undefined && write <= uncached ? uncached - write : undefined,
      outputTokens: raw.completion_tokens,
      cacheReadTokens: hit,
      cacheWriteTokens: write,
      totalTokens: raw.total_tokens,
      // completion_tokens already includes reasoning; keep the subset without adding it.
      reasoningTokens: object(raw.completion_tokens_details).reasoning_tokens ?? raw.reasoning_tokens,
    });
    if (input !== undefined && hit !== undefined && (hit > input || (miss !== undefined && miss + hit !== input))) {
      delete usage.inputTokens;
      delete usage.cacheReadTokens;
    }
  }
  return { usage, reported: providerMoney(account.baseUrl, raw) };
}
