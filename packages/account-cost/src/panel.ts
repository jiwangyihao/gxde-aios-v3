import type { Context } from '@deepseek-ai/cordis';
import type { DshGoService, View } from '@dsh-go/plugin-kit';
import type { AccountCost, Summary } from './index.js';
import { usageDimensions } from './accounting.js';

export const panelId = 'account-cost';

function totals(values: Summary['reported']): string {
  const rows = Object.entries(values);
  return rows.length ? rows.map(([currency, value]) => `${currency} ${value.amount} (${value.requests} requests)`).join('; ') : 'Unknown';
}

const labels: Record<keyof Summary['tokens'], string> = {
  inputTokens: 'Uncached input tokens', outputTokens: 'Output tokens', cacheReadTokens: 'Cache read tokens',
  cacheWriteTokens: 'Cache write tokens', totalTokens: 'Total tokens (not additive)', reasoningTokens: 'Reasoning tokens (within output)',
};

/** Session-only projection: no account metadata, credential references, provider balances or actions. */
export function costView(summary: Summary | undefined): View {
  if (!summary) return { type: 'text', text: 'Select a locally bound session to see its usage. No account data is exposed here.' };
  return {
    type: 'stack', children: [
      ...usageDimensions.map(key => {
        const tally = summary.tokens[key];
        return { type: 'metric' as const, label: labels[key], value: tally.knownSubtotal?.toString() ?? 'Unknown',
          caption: `Known subtotal from ${tally.knownRequests} requests; ${tally.unknownRequests} unknown.` };
      }),
      { type: 'text', text: 'Session cost — provider reports and estimates are separate, not added together.' },
      { type: 'metric', label: 'Provider-reported request charges', value: totals(summary.reported), caption: `${summary.unknownReportedRequests} requests have no known-currency report; this is not a reconciled invoice.` },
      { type: 'metric', label: 'Model tariff estimates', value: totals(summary.estimated), caption: `${summary.unpricedRequests} requests lack sufficient usage or tariff dimensions.` },
      { type: 'metric', label: 'Effective cost (one source per request)',
        value: Object.entries(summary.charged).map(([unit, row]) => `${unit} ${row.amount} (${row.reportedRequests} reported, ${row.estimatedRequests} estimated)`).join('; ') || 'Unknown',
        caption: `${summary.unknownChargeRequests} requests have neither a usable report nor a complete estimate.` },
      { type: 'text', text: `${summary.requests} requests; ${summary.partialRequests} interrupted or incomplete attempts. Unknown is not zero.` },
    ],
  };
}

export function mountPanel(ctx: Context, service: AccountCost): void {
  // Existing dsh-go plugin-kit service, not a new wire or a made-up host method.
  ctx.inject(['dshGo'], child => {
    const bridge = child.get('dshGo') as DshGoService;
    child.effect(() => bridge.panel(panelId, { view: scope => costView(service.summaryForSession(scope.sessionId)) }));
    child.effect(() => service.onChange(() => bridge.refresh(panelId)));
  });
}
