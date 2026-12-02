import type { Context } from '@deepseek-ai/cordis';
import { interpolate } from '@deepseek-ai/cordis-plugin-loader';
import type { Config } from '@deepseek-ai/dsh-attachment-local';
import PortalOriginalAttachments from './original-attachments.js';

export const name='gxde-portal-original-attachments';
export const inject=['loader'];
/** Cordis patch.name is a selector, not a rename. Keep the disabled row as the policy
 * source (including the operator's stricter caps and DSH home); never install alongside it. */
export async function apply(ctx:Context):Promise<void> {
  const stock=[...ctx.loader.entries()].find(entry=>entry.options.id==='attachment-local');
  if(!stock?.disabled || stock.options.name!=='@deepseek-ai/dsh-attachment-local') {
    throw new Error('GXDE original images require the disabled stock attachment-local policy row.');
  }
  const config:Config=interpolate(stock.ctx,stock.options.config ?? {});
  await ctx.plugin(PortalOriginalAttachments,config);
}
