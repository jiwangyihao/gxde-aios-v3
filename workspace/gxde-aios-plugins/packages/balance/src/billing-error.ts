/// <reference lib="es2024.promise" />
import type { BillingEndpoint, BillingReason } from './types.js';

/** Only public reasons/paths cross the UI boundary, never a provider's body, headers or native error. */
export class BillingError extends Error {
  constructor(readonly reason: BillingReason, readonly httpStatus?: number, readonly failedAt?: BillingEndpoint) {
    super('account-cost: ' + (reason === 'cancelled' ? 'request cancelled' : reason.replaceAll('-', ' ')));
  }
}

export function abortFailure(signal: AbortSignal): BillingError {
  return signal.reason instanceof BillingError ? signal.reason : new BillingError(signal.reason?.name === 'TimeoutError' ? 'timeout' : 'cancelled');
}

export function checkSignal(signal: AbortSignal): void {
  if (signal.aborted) throw abortFailure(signal);
}

/** Detaches this waiter immediately even when the credential provider or a shared read is still busy. */
export function untilAbort<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  const { promise, resolve, reject } = Promise.withResolvers<T>();
  const abort = () => reject(abortFailure(signal));
  if (signal.aborted) abort();
  else signal.addEventListener('abort', abort, { once: true });
  pending.then(value => { signal.removeEventListener('abort', abort); resolve(value); }, error => {
    signal.removeEventListener('abort', abort); reject(error);
  });
  return promise;
}
