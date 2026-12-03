import { BillingError } from './billing-error.js';
import type { BalanceValues } from './types.js';

type Json = Record<string, unknown>;

function object(value: unknown): Json {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new BillingError('invalid-data');
  return value as Json;
}

function required(body: Json, key: string): unknown {
  if (!Object.hasOwn(body, key)) throw new BillingError('missing-data');
  return body[key];
}

function flag(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new BillingError('invalid-data');
  return value;
}

function envelope(value: unknown): Json {
  if (value === undefined || value === null) throw new BillingError('missing-data');
  const body = object(value);
  if (body.success === false || body.code === false || (body.error !== undefined && body.error !== null)) {
    throw new BillingError('provider-error');
  }
  if (Object.hasOwn(body, 'success')) flag(body.success);
  if (Object.hasOwn(body, 'code')) flag(body.code);
  return body;
}

function decimal(value: unknown): number {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string') {
    const text = value.trim();
    if (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)) {
      const result = Number(text);
      // A nonzero significand that underflows is missing precision, not a reported zero.
      if (Number.isFinite(result) && (result !== 0 || !/^[+-]?[0.]*[1-9]/.test(text))) return result;
    }
  }
  throw new BillingError('invalid-data');
}

function positive(value: unknown): number {
  const result = decimal(value);
  if (result <= 0) throw new BillingError('invalid-data');
  return result;
}

function nonnegative(value: unknown): number {
  const result = decimal(value);
  if (result < 0) throw new BillingError('invalid-data');
  return result;
}

function unit(value: unknown): string {
  if (typeof value !== 'string') throw new BillingError('invalid-data');
  const currency = value.trim();
  if (currency.length === 0 || currency.length > 64 || /[\u0000-\u001f\u007f-\u009f\u2028-\u202e\u2066-\u2069]/u.test(value)) throw new BillingError('invalid-data');
  return currency;
}

function scaled(value: number, quota: number, multiplier: number): number {
  const result = value / quota * multiplier;
  if (!Number.isFinite(result) || (value !== 0 && result === 0)) throw new BillingError('invalid-data');
  return result;
}

/** Preserve DeepSeek's account balances and their reported components, without conversion. */
export function deepseekBalance(body: unknown): BalanceValues {
  const data = envelope(body);
  const providerAvailable = Object.hasOwn(data, 'is_available') ? flag(data.is_available) : undefined;
  const rows = required(data, 'balance_infos');
  if (!Array.isArray(rows)) throw new BillingError('invalid-data');
  if (rows.length === 0) throw new BillingError('missing-data');
  const remaining: NonNullable<BalanceValues['remaining']> = [];
  for (const row of rows) {
    const value = object(row);
    const currency = required(value, 'currency');
    if (currency !== 'CNY' && currency !== 'USD') throw new BillingError('invalid-data');
    if (remaining.some(balance => balance.currency === currency)) throw new BillingError('invalid-data');
    const balance: NonNullable<BalanceValues['remaining']>[number] = {
      amount: decimal(required(value, 'total_balance')),
      currency,
    };
    if (Object.hasOwn(value, 'granted_balance')) balance.granted = decimal(value.granted_balance);
    if (Object.hasOwn(value, 'topped_up_balance')) balance.toppedUp = decimal(value.topped_up_balance);
    remaining.push(balance);
  }
  return providerAvailable === undefined ? { remaining } : { remaining, providerAvailable };
}

export interface GatewayScale {
  quota: number;
  multiplier: number;
  currency: string;
}

/** Only the explicitly selected New API quota display configuration defines conversion. */
export function gatewayScale(body: unknown): GatewayScale {
  const config = object(required(envelope(body), 'data'));
  const quota = positive(required(config, 'quota_per_unit'));
  const display = required(config, 'quota_display_type');
  if (display === 'USD') return { quota, multiplier: 1, currency: 'USD' };
  if (display === 'CNY') return { quota, multiplier: positive(required(config, 'usd_exchange_rate')), currency: 'CNY' };
  if (display === 'CUSTOM') {
    return {
      quota,
      multiplier: positive(required(config, 'custom_currency_exchange_rate')),
      currency: unit(required(config, 'custom_currency_symbol')),
    };
  }
  throw new BillingError('invalid-data');
}

export function gatewayBalance(body: unknown, scale: GatewayScale): BalanceValues {
  const data = object(required(envelope(body), 'data'));
  if (!Number.isFinite(scale.quota) || scale.quota <= 0 || !Number.isFinite(scale.multiplier) || scale.multiplier <= 0) {
    throw new BillingError('invalid-data');
  }
  const used = nonnegative(required(data, 'total_used'));
  const unlimited = Object.hasOwn(data, 'unlimited_quota') ? flag(data.unlimited_quota) : undefined;
  const available = Object.hasOwn(data, 'total_available') ? decimal(data.total_available) : undefined;
  // Negative quota sentinels are not monetary debt, and cannot establish unlimited access.
  if (available !== undefined && available < 0 && unlimited !== true) throw new BillingError('invalid-data');
  const result: BalanceValues = { used: [{ amount: scaled(used, scale.quota, scale.multiplier), currency: scale.currency }] };
  if (unlimited !== undefined) result.unlimited = unlimited;
  if (available !== undefined && unlimited !== true) {
    result.remaining = [{ amount: scaled(available, scale.quota, scale.multiplier), currency: scale.currency }];
  }
  return result;
}

/** The compatible dashboard reports usage in hundredths, not a remaining balance. */
export function dashboardUsage(body: unknown): BalanceValues {
  const data = envelope(body);
  if (required(data, 'object') !== 'list') throw new BillingError('invalid-data');
  const used = nonnegative(required(data, 'total_usage'));
  const currency = Object.hasOwn(data, 'currency') ? unit(data.currency) : null;
  return { used: [{ amount: scaled(used, 100, 1), currency }] };
}
