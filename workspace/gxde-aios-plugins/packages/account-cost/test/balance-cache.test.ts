import { expect, spyOn, test } from 'bun:test';
import { setImmediate as tick } from 'node:timers/promises';
import { BalanceSnapshots } from '../src/balance-cache.js';
import { fetchBalance, type SelectedBilling } from 'gxde-plugin-balance/reader';
import type { Account } from '../src/types.js';

// Deterministic contract/race samples. The installed-plugin HTTP path is exercised in balance-host.test.ts.
const account: Account = { id: 'selected', name: 'Controlled account', providerId: 'fixture', protocol: 'openai',
  baseUrl: 'https://api.deepseek.com/v1', models: [], credentialRef: 'UNUSED_BALANCE_TEST' };
const target: SelectedBilling = { accountId: account.id, origin: 'https://api.deepseek.com', scope: 'account', source: '/user/balance' };
const signal = new AbortController().signal;
const funds = (value: number, headers?: HeadersInit) => Response.json({ balance_infos: [{ currency: 'CNY', total_balance: value }] }, { headers });

function delayedReads() {
  const calls: Array<{ network: AbortSignal; finish: (response: Response) => void }> = [];
  const cache = new BalanceSnapshots((_url, init) => {
    const pending = Promise.withResolvers<Response>();
    calls.push({ network: init.signal!, finish: pending.resolve });
    return pending.promise;
  }, signal, 5000);
  const read = (key: string, caller = signal) => cache.read(account, target, key, caller);
  return { calls, cache, read };
}

test('identical simultaneous reads share I/O, not caller cancellation or mutable balances', async () => {
  const { calls, read } = delayedReads(), first = new AbortController();
  const one = read('local-one', first.signal), two = read('local-one'), three = read('local-one');
  expect(calls).toHaveLength(1);
  first.abort();
  await expect(one).rejects.toMatchObject({ reason: 'cancelled' });
  expect(calls[0].network.aborted).toBe(false);
  calls[0].finish(funds(12.34));
  const [a, b] = await Promise.all([two, three]);
  a.remaining![0].amount = 999;
  expect(b.remaining).toEqual([{ amount: 12.34, currency: 'CNY' }]);
  expect(await read('local-one')).toEqual({ ...b, cached: true });
  expect(calls).toHaveLength(1);
});

test('the last cancellation releases the shared request and a late reply cannot prime the cache', async () => {
  const { calls, read } = delayedReads(), caller = new AbortController();
  const lost = read('local-cancel', caller.signal);
  caller.abort();
  await expect(lost).rejects.toMatchObject({ reason: 'cancelled' });
  expect(calls[0].network.aborted).toBe(true);
  const next = read('local-cancel');
  expect(calls).toHaveLength(2);
  calls[1].finish(funds(8));
  const settled = await next;
  calls[0].finish(funds(999)); // deliberately uncooperative transport
  await tick();
  expect(settled.remaining).toEqual([{ amount: 8, currency: 'CNY' }]);
  expect(await read('local-cancel')).toEqual({ ...settled, cached: true });
});

test('rotating the selected credential cancels the old call and cannot reuse its amount', async () => {
  const { calls, read } = delayedReads();
  const previous = read('before-rotation'), current = read('after-rotation');
  expect(calls).toHaveLength(2); expect(calls[0].network.aborted).toBe(true);
  calls[1].finish(funds(0)); const zero = await current;
  calls[0].finish(funds(100));
  await expect(previous).rejects.toMatchObject({ reason: 'account-changed' });
  expect(zero.remaining).toEqual([{ amount: 0, currency: 'CNY' }]);
  expect(await read('after-rotation')).toEqual({ ...zero, cached: true });
});

test('a shorter response lifetime wins; the exact expiry and a failed refresh never return the old zero', async () => {
  let observed = Date.parse('2026-12-02T04:00:00Z'), calls = 0;
  const clock = spyOn(Date, 'now').mockImplementation(() => observed);
  try {
    const cache = new BalanceSnapshots(async () => ++calls === 1 ? funds(0, { Age: '7', 'Cache-Control': 'max-age=10' })
      : calls === 2 ? new Response(null, { status: 403 }) : funds(4), signal, 5000);
    const read = () => cache.read(account, target, 'local-expiry', signal);
    const first = await read(); expect(first.expiresAt).toBe(observed + 3000);
    observed += 2999; expect(await read()).toEqual({ ...first, cached: true });
    observed++; await expect(read()).rejects.toMatchObject({ reason: 'unauthorized', httpStatus: 403 });
    expect((await read()).remaining).toEqual([{ amount: 4, currency: 'CNY' }]);
    expect(calls).toBe(3);
  } finally { clock.mockRestore(); }
});

test.each(['no-store', 'no-cache', 'max-age=0'])('%s gives a direct observation, never a cached success', async policy => {
  let calls = 0;
  const cache = new BalanceSnapshots(async () => funds(++calls, { 'Cache-Control': policy }), signal, 5000);
  const first = await cache.read(account, target, 'local-live', signal);
  const second = await cache.read(account, target, 'local-live', signal);
  expect(first.expiresAt).toBe(first.checkedAt);
  expect(second.cached).toBe(false);
  expect(second.remaining).toEqual([{ amount: 2, currency: 'CNY' }]);
});

test.each([
  [{ Age: '30' }, 'expired'], [{ Expires: 'Tue, 01 Jan 2002 00:00:00 GMT' }, 'expired'],
  [{ Warning: '110 proxy "Response is stale"' }, 'expired'], [{ Age: 'invalid' }, 'invalid-data'],
  [{ 'Cache-Control': 'max-age=oops' }, 'invalid-data'], [{ 'Cache-Control': 'max-age=0', Age: '1' }, 'expired'],
] as const)('a stale or invalid freshness signal %o cannot certify a zero', async (headers, reason) => {
  await expect(fetchBalance(target, 'local-freshness', async () => funds(0, headers), signal))
    .rejects.toMatchObject({ reason, failedAt: '/user/balance' });
});

test('a unit reflecting the selected key is not returned as an amount or a provider error', async () => {
  const secret = 'local-unit-canary';
  const dashboard: SelectedBilling = { accountId: 'dashboard', scope: 'account', origin: 'https://fixture.invalid', source: '/v1/dashboard/billing/usage' };
  await expect(fetchBalance(dashboard, secret, async () => Response.json({ object: 'list', total_usage: 0, currency: secret }), signal))
    .rejects.toMatchObject({ reason: 'invalid-data', message: 'account-cost: invalid data' });
});
