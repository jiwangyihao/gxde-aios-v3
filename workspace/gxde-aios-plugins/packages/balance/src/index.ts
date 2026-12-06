import type { Context } from '@deepseek-ai/cordis';
import { credentialRef, isCredentialRefName, type CredentialRef } from '@deepseek-ai/dsh-credentials';
import type { SessionController } from '@deepseek-ai/dsh-api-session-controller';
import { SessionId } from '@deepseek-ai/dsh-session/types';
import type {} from '@deepseek-ai/dsh-token-meter/client';
import type {} from '@deepseek-ai/dsh-session-stats/types';
import type { DshGoService, ViewMetricComponent } from '@dsh-go/plugin-kit';
import z from '@deepseek-ai/schemastery';
import { BillingError, checkSignal, fetchBalance, untilAbort, type SelectedBilling } from './reader.js';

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

async function balance(ctx: Context, source: Source, signal: AbortSignal): Promise<ViewMetricComponent> {
  const show = (value: string, caption = source.caption) => metric(source.label, value, caption);
  if ('status' in source) return show(source.status);
  try {
    const key = await untilAbort(ctx.credentials.resolve(source.ref), signal);
    if (!key) return show('未配置');
    checkSignal(signal);
    const { snapshot } = await fetchBalance(source.target, key.value, fetch, signal);
    const value = snapshot.unlimited ? '不限额' : snapshot.remaining?.map(money =>
      String(money.amount) + ' ' + (money.currency ?? '币种未知')).join('；') || '未提供余额';
    return show(value, source.caption + ' · 查询时间 ' + new Date(snapshot.checkedAt).toISOString());
  } catch (err) {
    // Only public failure categories and HTTP codes leave the host, never a credential, exception text or upstream body.
    if (err instanceof BillingError && err.httpStatus !== undefined && err.httpStatus !== 200) {
      const label = err.reason === 'unsupported-source' ? '不支持此余额接口' : '查询失败';
      return show(label + '（HTTP ' + err.httpStatus + '）');
    }
    return show(signal.aborted ? '查询超时或已取消' : '查询失败');
  }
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
    child.effect(() => () => life.abort());
    const ui = (child as Context & { dshGo: DshGoService }).dshGo;
    ui.panel('balance', { async view(scope) {
      // Each explicit open/reload reads afresh. Bound this read below the native bridge's 3s view deadline.
      const signal = AbortSignal.any([life.signal, AbortSignal.timeout(2400)]);
      const [account, token, session] = await Promise.all([
        balance(child, official, signal), balance(child, gateway, signal), sessionFigures(child.sessionController, scope.sessionId, signal),
      ]);
      return { type: 'stack', children: [account, token, ...session] };
    } });
  });
}
