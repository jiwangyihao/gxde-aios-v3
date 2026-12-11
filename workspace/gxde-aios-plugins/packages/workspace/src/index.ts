import type { Context } from '@deepseek-ai/cordis';
import z from '@deepseek-ai/schemastery';
import type {} from '@deepseek-ai/dsh-agent';
import type {} from '@deepseek-ai/dsh-system-prompt';
import type { WorkspaceController, WorkspaceView } from '@deepseek-ai/dsh-api-workspace-controller';
import type { WorkspaceRegistry } from '@deepseek-ai/dsh-workspace';
import type { SessionController, SessionCreateValue } from '@deepseek-ai/dsh-api-session-controller';
import { dshHomePath } from '@deepseek-ai/dsh-home-paths';
import { resolveHostId } from '@gxde-aios/plugin-kit/host';
import { CatalogMetadataController } from './catalog-metadata.js';
import { mountWorkspacePanel } from './panel.js';
import { LegacyArchive } from './legacy.js';
import { ForkReceipts, type ForkSourceReceipt } from './fork-sources.js';
import { mountForkReceipts } from './fork-observer.js';
import { compareUsage, mountUsageCost, type QuoteComparison } from './usage-cost.js';
import { mountAccounts } from './accounts.js';
export type { ForkSourceReceipt } from './fork-sources.js';

export { LegacyArchive } from './legacy.js';
export const name = 'gxde-plugin-workspace';
export const inject = ['workspaceController', 'sessionController', 'workspaceRegistry'];
export interface WorkspaceRef { readonly hostId: string; readonly workspaceId: WorkspaceView['workspaceId'] }
export interface SessionRef extends WorkspaceRef { readonly sessionId: SessionCreateValue['sessionId'] }
export interface Config { hostId?: string; archiveDir?: string; additionalInstructions?: string }
export const Config = z.object({
  hostId: z.string(), archiveDir: z.string(),
  additionalInstructions: z.string().max(8192).role('textarea')
    .description('Optional user instructions for this profile’s conversations. Clear to stop applying them.')
    .default('').volatile(),
});
interface ActiveConfig extends Omit<Config, 'additionalInstructions'> {
  readonly additionalInstructions: { get(): string };
}
export class WorkspaceService {
  readonly legacy: LegacyArchive;
  constructor(readonly hostId: string, private readonly workspaces: WorkspaceController,
    private readonly sessions: SessionController, private readonly registry: WorkspaceRegistry, archiveDir: string,
    private readonly forkReceipts: ForkReceipts) {
    this.legacy = new LegacyArchive(archiveDir, hostId);
  }
  /** Paths are for the selected host only. The native registry canonicalizes and persists them. */
  async openDirectory(path: string) {
    const result = await this.workspaces.create({ path });
    return { ...result, ref: { hostId: this.hostId, workspaceId: result.workspace.workspaceId } satisfies WorkspaceRef };
  }
  #local(ref: WorkspaceRef) {
    if (ref.hostId !== this.hostId) throw new RangeError('Workspace reference belongs to another host');
  }
  assertSession(ref: SessionRef) {
    this.#local(ref);
    if (!this.registry.get(ref.workspaceId)?.sessionIds.includes(ref.sessionId)) throw new RangeError('Session is not in this workspace');
  }
  async createSession(ref: WorkspaceRef): Promise<SessionRef> {
    this.#local(ref);
    const { sessionId } = await this.sessions.create({ workspaceId: ref.workspaceId });
    return { hostId: this.hostId, workspaceId: ref.workspaceId, sessionId };
  }
  /** Only previously observed local receipts. Null means unknown, not proof that this session has no source. */
  forkSource(childSessionId: string): Promise<ForkSourceReceipt | null> { return this.forkReceipts.lookup(childSessionId); }
  /** Native baseline + ordered changes; restarting a subscription never prompts or activates an agent. */
  followWorkspaces(signal: AbortSignal) { return this.workspaces.follow(signal); }
  followSession(ref: SessionRef, signal: AbortSignal) {
    this.assertSession(ref);
    return this.sessions.follow({ address: { kind:'session',sessionId:ref.sessionId }, assistantStream:true }, signal);
  }
  /** A comparison reads the durable projection without activating a session or changing its price. */
  async compareUsage(ref: SessionRef, query: QuoteComparison, signal: AbortSignal) {
    this.assertSession(ref);
    const cut = await this.sessions.projections({sessionId: ref.sessionId}, signal);
    if (cut?.kind !== 'sequenced' || !cut.values.sessionStats?.lastUsage) throw new RangeError('No settled usage for this session');
    return compareUsage(cut.values.sessionStats.lastUsage, query);
  }
}
declare module '@deepseek-ai/cordis' { interface Context { gxdeWorkspace: WorkspaceService } }
export function apply(ctx: Context, config: ActiveConfig) {
  ctx.plugin(CatalogMetadataController);
  const hostId = resolveHostId(config.hostId);
  const forks = new ForkReceipts(dshHomePath('gxde', 'fork-sources'), hostId);
  ctx.provide('gxdeWorkspace', new WorkspaceService(hostId, ctx.workspaceController,
    ctx.sessionController, ctx.workspaceRegistry, config.archiveDir ?? dshHomePath('gxde', 'legacy-chat'), forks));
  ctx.inject(['llm'], host => mountUsageCost(host));
  ctx.inject(['connection', 'sessions'], host => mountForkReceipts(host, forks));
  ctx.inject(['connection'], host => mountAccounts(host));
  // The loop owns message roles, attribution, snapshot supersession and optional-context suppression.
  // No session log, file, model output or tool can write this setting through this contribution.
  ctx.inject(['systemPrompt', 'agents'], host => {
    host.systemPrompt.context({
      name: 'gxde:user-preferences', order: 300, interpolate: false,
      text: ({agent}) => {
        if (!agent || agent.session.header.origin === 'subagent') return '';
        const preference = config.additionalInstructions.get().trim();
        if (!preference || !host.agents.roots().includes(agent)) return '';
        return 'Additional instructions from the user’s settings:\n' + preference;
      },
    });
  });
  mountWorkspacePanel(ctx);
}
