import { createHmac, randomBytes } from 'node:crypto';
import type { Context } from '@deepseek-ai/cordis';
import { credentialRef, isCredentialRefName, type CredentialRef } from '@deepseek-ai/dsh-credentials';
import type { SessionController } from '@deepseek-ai/dsh-api-session-controller';
import { SessionId } from '@deepseek-ai/dsh-session/types';
import type {} from '@deepseek-ai/dsh-token-meter/client';
import type {} from '@deepseek-ai/dsh-session-stats/types';
import type { DshGoService, ViewMetricComponent } from '@dsh-go/plugin-kit';
import z from '@deepseek-ai/schemastery';
import { BillingError, checkSignal, fetchBalance, untilAbort, type SelectedBilling, type Money } from './reader.js';

export const name = 'gxde-plugin-balance';
export const inject = ['credentials', 'sessionController'];
export interface Config { gateway?: { origin?: string; credentialRef?: string; source?: 'token' | 'dashboard' } }
export const Config = z.object({
  gateway: z.object({
    origin: z.string().description('Approved relay origin (HTTPS, or HTTP on numeric loopback).'),
    credentialRef: z.string().description('Dedicated reference in DSH credentials, never a key value.'),
    source: z.union(['token', 'dashboard']).description('Token quota (default) or account dashboard usage; only the selected contract is queried.'),
  }).description('Read-only relay billing, independent of the selected model.'),
});

type Source = { label: string; caption: string } & (
  { target: SelectedBilling; ref: CredentialRef } | { status: '未配置' | '配置无效' }
);
const official = {
  label: 'DeepSeek 余额', caption: '来源：https://api.deepseek.com/user/balance（账户）',
  target: { accountId: 'deepseek', scope: 'account', origin: 'https://api.deepseek.com', source: '/user/balance' },
  ref: credentialRef('DEEPSEEK_API_KEY'),
} satisfies Source;
function gatewaySource(cfg: Config['gateway']): Source {
  const dashboard = cfg?.source === 'dashboard';
  const label = dashboard ? '中转账期已用' : '中转余额';
  if (!cfg?.origin && !cfg?.credentialRef) return { label, caption: '来源：未配置中转站', status: '未配置' };
  const url = cfg.origin && URL.parse(cfg.origin);
  // Approval is host configuration, never a URL or credential from the panel request.
  if (!url || (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(url.hostname)))
      || url.username || url.password || url.href !== url.origin + '/' || url.origin === official.target.origin
      || (cfg.source !== undefined && cfg.source !== 'token' && !dashboard)
      || !cfg.credentialRef || !isCredentialRefName(cfg.credentialRef) || cfg.credentialRef === official.ref) {
    return { label, caption: '来源：中转站配置未获准', status: '配置无效' };
  }
  if (dashboard) return { label, caption: '来源：' + url.origin + '/v1/dashboard/billing/usage（账号账期用量，不是剩余额度）',
    target: { accountId: 'gateway', scope: 'account', origin: url.origin, source: '/v1/dashboard/billing/usage' },
    ref: credentialRef(cfg.credentialRef) };
  return { label, caption: '来源：' + url.origin + '/api/usage/token/（令牌；单位来自 /api/status）',
    target: { accountId: 'gateway', scope: 'apiKey', origin: url.origin, source: '/api/usage/token/' },
    ref: credentialRef(cfg.credentialRef) };
}
const metric = (label: string, value: string, caption: string): ViewMetricComponent => ({ type: 'metric', label, value, caption });

type BalanceValue = { value: string; caption: string; summary?: {
  remaining?: Money[]; used?: Money[]; unlimited?: boolean; checkedAt: number;
} };

const displayMoney = (rows: Money[]) => rows.map(({ amount, currency }) => `${amount} ${currency ?? '币种未知'}`).join('；');

function balanceState(ctx: Context, source: Source, salt: Uint8Array, life: AbortSignal, changed: () => void) {
  let current: BalanceValue = { value: 'status' in source ? source.status : '未查询，请显式查询', caption: source.caption };
  let identity: string | undefined;
  let inspected = false, generation = 0;
  let reusableUntil = 0;
  let flight: { done: Promise<void>; controller: AbortController; waiters: number } | undefined;
  // Credential checks use the generation; only the current flight's controller may publish its result.
  function retireCredential() {
    ++generation;
    reusableUntil = 0;
    flight = undefined;
  }
  const show = (value: string, caption = source.caption, summary?: BalanceValue['summary']) => {
    if (life.aborted) return;
    current = { value, caption, ...(summary ? { summary } : {}) };
    changed();
  };
  const localSignal = () => AbortSignal.any([life, AbortSignal.timeout(2400)]);
  async function inspect(signal: AbortSignal) {
    if ('status' in source) return;
    const before = generation;
    const key = await untilAbort(ctx.credentials.resolve(source.ref), signal);
    checkSignal(signal);
    // Only an instance-salted comparison token survives the operation. No key or account identifier leaves the host.
    const next = key ? createHmac('sha256', salt).update(key.value).digest('hex') : undefined;
    if (before !== generation) return key && inspected && identity === next ? { value: key.value, generation } : undefined;
    if (!inspected || identity !== next) {
      retireCredential();
      inspected = true;
      identity = next;
      show(key ? '未查询，请显式查询' : '未配置');
    }
    return key ? { value: key.value, generation } : undefined;
  }
  async function read() {
    const before = generation;
    try { await inspect(localSignal()); }
    catch {
      if (before !== generation) return;
      retireCredential();
      inspected = false;
      identity = undefined;
      show('凭据不可用');
    }
  }
  async function refresh(target: SelectedBilling, key: string, owner: AbortController) {
    const signal = AbortSignal.any([localSignal(), owner.signal]);
    let result: BalanceValue, validUntil = 0;
    try {
      const { snapshot, reusable } = await fetchBalance(target, key, fetch, signal);
      if (reusable && target.source !== '/user/balance') validUntil = snapshot.expiresAt;
      const used = snapshot.used;
      const value = target.source === '/v1/dashboard/billing/usage' && used ? displayMoney(used)
        : snapshot.unlimited ? '不限额' : snapshot.remaining ? displayMoney(snapshot.remaining) : '未提供余额';
      const usageCaption = target.scope === 'apiKey' && used ? ' · 令牌已用：' + displayMoney(used) : '';
      result = { value, caption: source.caption + usageCaption + ' · 查询时间 ' + new Date(snapshot.checkedAt).toISOString(),
        summary: { checkedAt: snapshot.checkedAt, ...(used ? { used } : {}),
          ...(snapshot.remaining ? { remaining: snapshot.remaining.map(({ amount, currency }) => ({ amount, currency })) } : {}),
          ...(snapshot.unlimited !== undefined ? { unlimited: snapshot.unlimited } : {}) } };
    } catch (err) {
      // Do not forward exception text, credentials or upstream bodies, even on a failed query.
      const label = err instanceof BillingError && err.reason === 'unsupported-source' ? '不支持此余额接口'
        : target.source !== '/user/balance' && err instanceof BillingError && (err.reason === 'unreachable' || (err.httpStatus ?? 0) >= 500) ? '服务暂不可用' : '查询失败';
      const value = signal.aborted ? '查询超时或已取消'
        : err instanceof BillingError && err.httpStatus !== undefined && err.httpStatus !== 200
          ? label + '（HTTP ' + err.httpStatus + '）' : label;
      result = { value, caption: source.caption };
    }
    if (flight?.controller !== owner) return;
    // Also covers ambient credential changes, which do not emit reference-updated. Never issue another balance request here.
    await read();
    if (flight?.controller !== owner) return;
    if (signal.aborted) show('查询超时或已取消');
    else {
      reusableUntil = validUntil;
      show(result.value, result.caption, result.summary);
    }
  }
  async function query(signal: AbortSignal) {
    if ('status' in source) return;
    const before = generation;
    let selected;
    try { selected = await inspect(signal); }
    catch {
      if (!signal.aborted && before === generation) {
        retireCredential();
        inspected = false;
        identity = undefined;
        show('凭据不可用');
      }
      return;
    }
    if (!selected || selected.generation !== generation || signal.aborted) return;
    const relay = source.target.source !== '/user/balance';
    if (relay && Date.now() < reusableUntil) return;
    if (!relay || !flight) {
      reusableUntil = 0;
      const controller = new AbortController();
      show('查询中…');
      const done = refresh(source.target, selected.value, controller)
        .finally(() => { if (flight?.controller === controller) flight = undefined; });
      flight = { controller, done, waiters: 0 };
    }
    const joined = flight;
    ++joined.waiters;
    try { await untilAbort(joined.done, signal); }
    catch (error) { if (!signal.aborted) throw error; }
    finally {
      if (--joined.waiters === 0 && signal.aborted) {
        joined.controller.abort();
        if (joined === flight) { flight = undefined; show('查询超时或已取消'); }
      }
    }
  }
  return {
    get value() { return current; }, read, query,
    invalidate() {
      retireCredential();
      identity = undefined;
      inspected = false;
      show('账户已变化，请显式查询');
      return read();
    },
  };
}

async function sessionFigures(controller: SessionController, id: string | undefined, signal: AbortSignal): Promise<ViewMetricComponent[]> {
  // Non-activating read of the official, durable projections; cached migration hints are not current usage.
  const cut = id ? await controller.projections({ sessionId: SessionId(id) }, signal).catch(() => null) : null;
  const values = cut?.kind === 'sequenced' ? cut.values : undefined;
  const usage = values?.tokenUsage, stats = values?.sessionStats;
  return [metric('会话用量', usage ? (usage.uncachedInputTokens + usage.outputTokens + usage.cacheReadTokens + usage.cacheWriteTokens) + ' tokens' : '不可用',
    '来源：DSH token-meter · 已记录的输入、输出、缓存读写，不是余额或费用'),
    metric('会话统计', stats ? stats.turns + ' 轮 · ' + stats.steps + ' 步' : '不可用', '来源：DSH session-stats · 已记录的会话')];
}

export function apply(ctx: Context, config: Config = {}): void {
  const gateway = gatewaySource(config.gateway);
  ctx.inject(['dshGo'], child => {
    const life = new AbortController();
    const listeners = new Set<(data: Record<string, BalanceValue>) => void>();
    child.effect(() => () => { life.abort(); listeners.clear(); });
    const ui = (child as Context & { dshGo: DshGoService }).dshGo;
    const salt = randomBytes(32);
    const push = () => {
      const data = { deepseek: account.value, gateway: token.value };
      for (const emit of listeners) emit(data);
    };
    const account = balanceState(child, official, salt, life.signal, push);
    const token = balanceState(child, gateway, salt, life.signal, push);
    child.on('credentials/reference-updated', ref => {
      if (ref === official.ref) void account.invalidate();
      if ('ref' in gateway && ref === gateway.ref) void token.invalidate();
    }, { global: true });
    const bound = (source: Source, key: string): ViewMetricComponent => ({ type: 'metric', label: source.label,
      value: { $: 'data.' + key + '.value' }, caption: { $: 'data.' + key + '.caption' } });
    ui.panel('balance', {
      async view(scope) {
        // Reading, subscribing, refreshing and changing accounts are passive. Only the query action calls the provider.
        const signal = AbortSignal.any([life.signal, AbortSignal.timeout(2400)]);
        const [, , session] = await Promise.all([account.read(), token.read(), sessionFigures(child.sessionController, scope.sessionId, signal)]);
        return { type: 'stack', children: [bound(official, 'deepseek'), bound(gateway, 'gateway'), ...session,
          { type: 'actions', items: [{ label: '查询余额', action: { id: 'query' } }] }] };
      },
      data(_scope, emit) {
        listeners.add(emit);
        push();
        return () => { listeners.delete(emit); };
      },
      actions: {
        query(_scope, event) {
          if (event.value !== undefined && (event.value === null || typeof event.value !== 'object'
              || Array.isArray(event.value) || Object.keys(event.value).length)) return { toast: '余额查询不接受额外参数。' };
          return {
            pending: { label: '查询余额', timeoutMs: 5000 },
            async result(cancel) {
              const signal = AbortSignal.any([life.signal, cancel, AbortSignal.timeout(2400)]);
              await Promise.all([account.query(signal), token.query(signal)]);
            },
          };
        },
      },
    });
  });
}
