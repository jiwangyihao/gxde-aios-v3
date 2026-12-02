import { BillingError, abortFailure, checkSignal } from './billing-error.js';
import { deepseekBalance, dashboardUsage, gatewayBalance, gatewayScale } from './balance-values.js';
import type { Transport } from './providers.js';
import type { Account, AvailableBilling, BalanceValues, Billing, BillingEndpoint, BillingSource } from './types.js';

const ttlMs = 30_000;
export interface BillingTarget { accountId: string; origin: string; scope: Billing['scope']; source?: BillingSource }
export type SelectedBilling = BillingTarget & { source: BillingSource };

export function billingTarget(account: Account): BillingTarget {
  const { origin, pathname } = new URL(account.baseUrl), path = pathname.replace(/\/$/, '');
  const standard = path === '' || path === '/v1';
  let source: BillingSource | undefined;
  if (origin === 'https://api.deepseek.com') {
    if ((account.billing ?? 'auto') === 'auto' && ((account.protocol === 'openai' && standard) ||
        (account.protocol === 'anthropic' && (path === '/anthropic' || path === '/anthropic/v1')))) source = '/user/balance';
  } else if (standard) {
    if (account.billing === 'gateway') source = '/api/usage/token/';
    if (account.billing === 'dashboard') source = '/v1/dashboard/billing/usage';
  }
  return { accountId: account.id, origin, scope: account.billing === 'gateway' ? 'apiKey' : 'account', ...(source && { source }) };
}

export function billingFailure(target: BillingTarget, failure: BillingError): Billing {
  const { reason, httpStatus, failedAt } = failure;
  return { ...target, kind: 'provider-billing', checkedAt: Date.now(),
    status: reason === 'unsupported-source' || reason === 'disabled' ? 'unsupported' : 'unavailable', reason,
    ...(httpStatus === undefined ? {} : { httpStatus }), ...(failedAt ? { failedAt } : {}) };
}

interface Freshness { expiresAt: number; reusable: boolean }
/** Bound reuse by the 30-second local policy AND any stricter HTTP freshness evidence; these are not provider ledger timestamps. */
function freshness(headers: Headers, now: number): Freshness {
  const age = headers.get('age'), date = headers.get('date'), expires = headers.get('expires');
  if (age !== null && !/^\d+$/.test(age)) throw new BillingError('invalid-data');
  const servedAt = date === null ? now : Date.parse(date);
  if (!Number.isFinite(servedAt)) throw new BillingError('invalid-data');
  const ageMs = Math.max(0, now - servedAt, Number(age ?? 0) * 1000);
  const cc = headers.get('cache-control') ?? '';
  const maximum = /(?:^|,)\s*max-age\s*=\s*"?(\d+)"?\s*(?:,|$)/i.exec(cc);
  if (!maximum && /(?:^|,)\s*max-age\s*(?:=|,|$)/i.test(cc)) throw new BillingError('invalid-data');
  const limit = maximum ? Number(maximum[1]) * 1000 : Infinity;
  // A fresh origin response may forbid all reuse; it is still an observation, not a zero balance.
  const reusable = limit > 0 && !/(?:^|,)\s*(?:no-store|no-cache)\s*(?:[,=]|$)/i.test(cc);
  if (limit === 0 && (Number(age ?? 0) > 0 || now - servedAt >= 1000)) throw new BillingError('expired');
  let deadline = now + Math.min(ttlMs, limit || ttlMs) - ageMs;
  if (expires !== null) {
    const until = Date.parse(expires);
    if (!Number.isFinite(until)) throw new BillingError('invalid-data');
    deadline = Math.min(deadline, until);
  }
  if (deadline <= now || /(?:^|,)\s*11[01]\s/.test(headers.get('warning') ?? '')) throw new BillingError('expired');
  return { expiresAt: deadline, reusable };
}

function httpFailure(status: number): BillingError {
  if (status === 304) return new BillingError('expired', status);
  if (status >= 300 && status < 400) return new BillingError('redirect-refused', status);
  if (status === 401 || status === 403) return new BillingError('unauthorized', status);
  if (status === 404 || status === 405) return new BillingError('unsupported-source', status);
  if (status === 429) return new BillingError('rate-limited', status);
  if (status === 408 || status === 504) return new BillingError('timeout', status);
  return new BillingError(status === 204 ? 'missing-data' : 'provider-error', status);
}

async function readValue<T>(transport: Transport, origin: string, path: BillingEndpoint, key: string | undefined,
    signal: AbortSignal, parse: (body: unknown) => T): Promise<Freshness & { value: T }> {
  checkSignal(signal);
  let response: Response | undefined;
  let validated = false;
  try {
    response = await transport(origin + path, { method: 'GET', headers: key === undefined ? {} : { Authorization: 'Bearer ' + key },
      redirect: 'manual', credentials: 'omit', cache: 'no-store', signal });
    checkSignal(signal);
    if (response.redirected || response.type === 'opaqueredirect') throw new BillingError('redirect-refused');
    if (response.status !== 200) throw httpFailure(response.status);
    const times = freshness(response.headers, Date.now());
    let raw: unknown;
    try { raw = await response.json(); } catch { throw new BillingError('invalid-data'); }
    checkSignal(signal);
    const value = parse(raw);
    validated = true;
    return { ...times, value };
  } catch (error) {
    const cause = signal.aborted ? abortFailure(signal) : error instanceof BillingError ? error : new BillingError('unreachable');
    // Never relay a body, a native fetch/JSON error or a provider-supplied URL.
    throw new BillingError(cause.reason, cause.httpStatus ?? response?.status, path);
  } finally {
    if (!validated && response && !response.bodyUsed) void response.body?.cancel().catch(() => {});
  }
}

export async function fetchBalance(target: SelectedBilling, key: string, transport: Transport, signal: AbortSignal): Promise<{ snapshot: AvailableBilling; reusable: boolean }> {
  const read = <T>(path: BillingEndpoint, auth: string | undefined, parse: (raw: unknown) => T) => readValue(transport, target.origin, path, auth, signal, parse);
  let result: Freshness & { value: BalanceValues };
  if (target.source === '/api/usage/token/') {
    const scale = await read('/api/status', undefined, gatewayScale);
    if (scale.value.currency !== 'CNY' && scale.value.currency !== 'USD' && scale.value.currency.includes(key)) throw new BillingError('invalid-data', 200, '/api/status');
    if (scale.expiresAt <= Date.now()) throw new BillingError('expired', 200, '/api/status');
    result = await read(target.source, key, raw => gatewayBalance(raw, scale.value));
    if (scale.expiresAt <= Date.now()) throw new BillingError('expired', 200, '/api/status');
    result.expiresAt = Math.min(result.expiresAt, scale.expiresAt);
    result.reusable &&= scale.reusable;
  } else result = await read(target.source, key, target.source === '/user/balance' ? deepseekBalance : dashboardUsage);
  // Values from a gateway may include an arbitrary display unit. Do not return a reflected bearer to callers.
  if (target.source === '/v1/dashboard/billing/usage' && result.value.used?.some(value => value.currency?.includes(key))) {
    throw new BillingError('invalid-data', 200, target.source);
  }
  checkSignal(signal);
  const checkedAt = Date.now();
  if (result.expiresAt <= checkedAt) throw new BillingError('expired', 200, target.source);
  return { snapshot: { ...target, ...result.value, kind: 'provider-billing', status: 'available', cached: false, checkedAt,
    expiresAt: result.reusable ? result.expiresAt : checkedAt }, reusable: result.reusable };
}
