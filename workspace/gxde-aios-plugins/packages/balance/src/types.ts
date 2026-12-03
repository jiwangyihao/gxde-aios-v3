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
