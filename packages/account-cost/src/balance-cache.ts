import { createHash } from 'node:crypto';
import { BillingError, checkSignal, untilAbort } from './billing-error.js';
import { fetchBalance, type SelectedBilling } from './balance-query.js';
import type { Transport } from './providers.js';
import type { Account, AvailableBilling, BillingReason } from './types.js';

interface Flight { controller: AbortController; result: Promise<AvailableBilling>; waiters: number }
interface Slot { credential: string; snapshot?: AvailableBilling; flight?: Flight }

/** One private slot per immutable saved account. No secret, balance or failure is written to the account store. */
export class BalanceSnapshots {
  readonly #slots = new WeakMap<Account, Slot>();

  constructor(private readonly transport: Transport, private readonly lifetime: AbortSignal, private readonly timeout: number) {}

  /** A force refresh discards a cached success before resolving credentials; it may still join a live read. */
  expire(account: Account): void {
    const slot = this.#slots.get(account);
    if (slot) slot.snapshot = undefined;
  }

  forget(account: Account, reason: BillingReason = 'account-changed'): void {
    const slot = this.#slots.get(account);
    if (!slot) return;
    this.#slots.delete(account);
    slot.snapshot = undefined;
    slot.flight?.controller.abort(new BillingError(reason));
  }

  async read(account: Account, target: SelectedBilling, key: string, signal: AbortSignal): Promise<AvailableBilling> {
    checkSignal(signal);
    const credential = createHash('sha256').update(key).digest('hex');
    let slot = this.#slots.get(account);
    if (slot?.credential !== credential) {
      if (slot) this.forget(account);
      this.#slots.set(account, slot = { credential });
    }
    const cached = slot.snapshot, now = Date.now();
    if (cached && cached.checkedAt <= now && now < cached.expiresAt) {
      const copy = structuredClone(cached);
      copy.cached = true;
      return copy;
    }
    slot.snapshot = undefined; // forced or expired: even a failure cannot resurrect the last success
    let flight = slot.flight;
    if (!flight || flight.controller.signal.aborted) {
      const controller = new AbortController();
      const network = AbortSignal.any([controller.signal, this.lifetime, AbortSignal.timeout(this.timeout)]);
      const owner = slot;
      const result = fetchBalance(target, key, this.transport, network).then(({ snapshot, reusable }) => {
        checkSignal(network);
        if (reusable) owner.snapshot = snapshot;
        return snapshot;
      }).finally(() => {
        if (owner.flight?.controller === controller) owner.flight = undefined;
      });
      slot.flight = flight = { controller, result, waiters: 0 };
    }
    flight.waiters++;
    try {
      const snapshot = await untilAbort(flight.result, signal);
      checkSignal(signal);
      if (this.#slots.get(account) !== slot) throw new BillingError('account-changed');
      return structuredClone(snapshot);
    } finally {
      if (--flight.waiters === 0 && slot.flight === flight) {
        slot.flight = undefined;
        flight.controller.abort(new BillingError('cancelled'));
      }
    }
  }
}
