import { BillingError, type BillingTarget, type Billing, type BillingSource } from 'gxde-plugin-balance/reader';
import type { Account } from './types.js';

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
