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
export interface Config { gateway?: { origin?: string; credentialRef?: string } }
export const Config = z.object({
  gateway: z.object({
    origin: z.string().description('Approved New API origin (HTTPS, or HTTP on numeric loopback).'),
    credentialRef: z.string().description('Dedicated reference in DSH credentials, never a key value.'),
  }).description('Optional token balance. Only GET /api/status and /api/usage/token/ are used.'),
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
  const label = '中转余额';
  if (!cfg?.origin && !cfg?.credentialRef) return { label, caption: '来源：未配置中转站', status: '未配置' };
  const url = cfg.origin && URL.parse(cfg.origin);
  // Approval is host configuration, never a URL or credential from the panel request.
  if (!url || (url.protocol !== 'https:' && !(url.protocol === 'http:' && ['127.0.0.1', '[::1]'].includes(url.hostname)))
      || url.username || url.password || url.href !== url.origin + '/' || url.origin === official.target.origin
      || !cfg.credentialRef || !isCredentialRefName(cfg.credentialRef) || cfg.credentialRef === official.ref) {
    return { label, caption: '来源：中转站配置未获准', status: '配置无效' };
  }
  return { label, caption: '来源：' + url.origin + '/api/usage/token/（令牌；单位来自 /api/status）',
    target: { accountId: 'gateway', scope: 'apiKey', origin: url.origin, source: '/api/usage/token/' },
    ref: credentialRef(cfg.credentialRef) };
}
const metric = (label: string, value: string, caption: string): ViewMetricComponent => ({ type: 'metric', label, value, caption });

type BalanceValue = { value: string; caption: string; summary?: {
  remaining?: Money[]; unlimited?: boolean; checkedAt: number;
} };

function balanceState(ctx: Context, source: Source, salt: Uint8Array, life: AbortSignal, changed: () => void) {
  let current: BalanceValue = { value: 'status' in source ? source.status : '未查询，请显式查询', caption: source.caption };
  let identity: string | undefined;
  let inspected = false, revision = 0;
  const show = (value: string, caption = source.caption, summary?: BalanceValue['summary']) => {
    if (life.aborted) return;
    current = { value, caption, ...(summary ? { summary } : {}) };
    changed();
  };
  const localSignal = () => AbortSignal.any([life, AbortSignal.timeout(2400)]);
  async function inspect(signal: AbortSignal) {
    if ('status' in source) return;
    const before = revision;
    const key = await untilAbort(ctx.credentials.resolve(source.ref), signal);
    checkSignal(signal);
    // Only an instance-salted comparison token survives the operation. No key or account identifier leaves the host.
    const next = key ? createHmac('sha256', salt).update(key.value).digest('hex') : undefined;
    if (before !== revision) return key && inspected && identity === next ? { value: key.value, revision } : undefined;
    if (!inspected || identity !== next) {
      ++revision;
      inspected = true;
      identity = next;
      show(key ? '未查询，请显式查询' : '未配置');
    }
    return key ? { value: key.value, revision } : undefined;
  }
  async function read() {
    const before = revision;
    try { await inspect(localSignal()); }
    catch {
      if (before !== revision) return;
      ++revision;
      inspected = false;
      identity = undefined;
      show('凭据不可用');
    }
  }
  async function query(signal: AbortSignal) {
    if ('status' in source) return;
    const before = revision;
    let selected;
    try { selected = await inspect(signal); }
    catch {
      if (before === revision) {
        ++revision;
        inspected = false;
        identity = undefined;
        show(signal.aborted ? '查询超时或已取消' : '凭据不可用');
      }
      return;
    }
    if (!selected || selected.revision !== revision) return;
    const pending = ++revision;
    show('查询中…');
    let result: BalanceValue;
    try {
      const { snapshot } = await fetchBalance(source.target, selected.value, fetch, signal);
      const value = snapshot.unlimited ? '不限额' : snapshot.remaining?.map(money =>
        String(money.amount) + ' ' + (money.currency ?? '币种未知')).join('；') || '未提供余额';
      result = { value, caption: source.caption + ' · 查询时间 ' + new Date(snapshot.checkedAt).toISOString(),
        summary: { checkedAt: snapshot.checkedAt,
          ...(snapshot.remaining ? { remaining: snapshot.remaining.map(({ amount, currency }) => ({ amount, currency })) } : {}),
          ...(snapshot.unlimited !== undefined ? { unlimited: snapshot.unlimited } : {}) } };
    } catch (err) {
      // Do not forward exception text, credentials or upstream bodies, even on a failed query.
      const label = err instanceof BillingError && err.reason === 'unsupported-source' ? '不支持此余额接口' : '查询失败';
      const value = signal.aborted ? '查询超时或已取消'
        : err instanceof BillingError && err.httpStatus !== undefined && err.httpStatus !== 200
          ? label + '（HTTP ' + err.httpStatus + '）' : '查询失败';
      result = { value, caption: source.caption };
    }
    if (pending !== revision) return;
    // Also covers ambient credential changes, which do not emit reference-updated. Never issue another balance request here.
    await read();
    if (pending !== revision) return;
    if (signal.aborted) show('查询超时或已取消');
    else show(result.value, result.caption, result.summary);
  }
  return {
    get value() { return current; }, read, query,
    invalidate() {
      ++revision;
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
