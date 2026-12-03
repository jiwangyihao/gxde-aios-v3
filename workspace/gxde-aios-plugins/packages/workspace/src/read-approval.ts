import type { Context } from '@deepseek-ai/cordis';
import type {} from '@deepseek-ai/dsh-tools';
import type { Workspace } from '@deepseek-ai/dsh-workspace';

export const name = 'gxde-workspace-read-approval';
export const inject = ['tools'];

/** A workspace read has no standing grant. Only this native tool call can consume its answer. */
export function apply(ctx: Context): void {
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (exec.name !== 'read') return next();
    const prior = await next();
    if (prior.kind === 'deny' || prior.kind === 'cancel') return prior;

    const sessionId = exec.agent?.session.id;
    let owner: Workspace | undefined;
    if (sessionId) {
      for (const workspace of ctx.get('workspaceRegistry')?.list() ?? []) {
        if (!workspace.sessionIds.includes(sessionId)) continue;
        if (owner) return { kind: 'deny', reason: 'Cannot approve a read with ambiguous workspace ownership.' };
        owner = workspace;
      }
    }
    if (!owner) return { kind: 'deny', reason: 'Cannot approve a read without a registered workspace session.' };
    const args = exec.arguments;
    if (!args || typeof args !== 'object' || !('file_path' in args) || typeof args.file_path !== 'string' || !args.file_path) {
      return { kind: 'deny', reason: 'Cannot approve a read without a file path.' };
    }
    // The registry owns the workspace identity. The file argument is a request, not a verified realpath.
    const workspace = JSON.stringify(owner.path), file = JSON.stringify(args.file_path);
    const en = `Workspace ${workspace} requests a one-time read of ${file}.`;
    const zh = `工作区 ${workspace} 请求读取 ${file}。仅允许本次调用，不授权其他工作区。`;
    const previous = prior.kind === 'ask' ? prior.reason : undefined;
    const display = prior.kind === 'ask' ? prior.displayReason : undefined;
    const append = (scope: string, reason?: string) => reason ? `${scope}\n${reason}` : scope;
    return { kind: 'ask', reason: append(en, previous), displayReason: {
      en: append(en, display?.en ?? previous), zh: append(zh, display?.zh ?? display?.en ?? previous),
    } };
  }, { prepend: true });
}
