import type { Context } from '@deepseek-ai/cordis';
import type { SessionId } from '@deepseek-ai/dsh-session/types';
import type { DshGoService, View } from '@dsh-go/plugin-kit';

type Refusal = 'unavailable' | 'denied' | 'stale';
type Outcome = Refusal | 'restored' | 'unconfirmed';
type Preview = { kind: 'ready'; path: string; before: string; after: string }
  | { kind: 'restored'; path: string } | { kind: Refusal };
interface WorkspaceChanges {
  fileCheckpoint(id: SessionId): number | undefined;
  summary(id: SessionId, seq: number): { files: { path: string }[]; total: number } | undefined;
  previewRestore(id: SessionId, seq: number, index: number, workspace: string, signal: AbortSignal): Promise<Preview>;
  restoreFile(id: SessionId, seq: number, index: number, workspace: string, signal: AbortSignal): Promise<Outcome>;
}
type Authority = { owner: boolean };

type WorkspaceScope = { sessionId: SessionId; workspace: string };
const ownerRequired = '仅主机所有者可恢复工作区文件。';
const workspaceRequired = '请选择未归档的本机工作区会话。';
const limitation = '每次只恢复所选的小型 UTF-8 文件的内容。其他文件、工作区外的效果和会话历史会保留。';
const result = {
  unavailable: '缺少完整的原始内容或版本。此文件无法恢复。',
  denied: '当前工作区权限不允许恢复此文件。',
  stale: '文件或检查点已更新。已保留较新的内容，请重新查看。',
  restored: '已恢复所选文件的内容。',
  unconfirmed: '无法确认已恢复文件内容。请先检查文件。',
} satisfies Record<Outcome, string>;
const text = (value: string): View => ({ type: 'text', text: value });
const quote = (value: string) => JSON.stringify(value).replace(/[\u007f-\u009f\u202a-\u202e\u2066-\u2069]/gu,
  character => '\\u' + character.charCodeAt(0).toString(16).padStart(4, '0'));

function coordinates(value: unknown) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== 2) return null;
  const { seq, index } = value as Record<string, unknown>;
  return typeof seq === 'number' && Number.isSafeInteger(seq) && seq >= 0
    && typeof index === 'number' && Number.isSafeInteger(index) && index >= 0 && index < 4 ? { seq, index } : null;
}

export function mountCheckpointPanel(ctx: Context, ui: DshGoService) {
  function scope(id: string | undefined): WorkspaceScope | undefined {
    if (id === undefined) return;
    const sessionId = id as SessionId;
    if (ctx.workspaceRegistry.archivedSessionIds.includes(sessionId)) return;
    const workspaces = ctx.workspaceRegistry.list().filter(workspace => workspace.sessionIds.includes(sessionId));
    if (workspaces.length === 1) return { sessionId, workspace: workspaces[0]!.path };
  }
  function recorder(): WorkspaceChanges | undefined {
    const changes = ctx.get('workspaceChanges') as Partial<WorkspaceChanges> | undefined;
    if (typeof changes?.fileCheckpoint === 'function' && typeof changes.previewRestore === 'function'
      && typeof changes.restoreFile === 'function' && typeof changes.summary === 'function') return changes as WorkspaceChanges;
  }
  async function preview(changes: WorkspaceChanges, selected: WorkspaceScope,
    seq: number, index: number, signal: AbortSignal): Promise<Preview> {
    const file = await changes.previewRestore(selected.sessionId, seq, index, selected.workspace, signal);
    if (file.kind === 'ready' && [file.path, file.before, file.after].some(value => quote(value).length > 1400)) {
      return { kind: 'unavailable' };
    }
    return file;
  }
  ui.panel('file-checkpoint', {
    async view({ sessionId }, _caps, authority?: Authority) {
      if (authority?.owner !== true) return text(ownerRequired);
      const selected = scope(sessionId);
      if (!selected) return text(workspaceRequired);
      const children = [text(limitation)];
      const changes = recorder(), seq = changes?.fileCheckpoint(selected.sessionId);
      const summary = seq === undefined ? undefined : changes?.summary(selected.sessionId, seq);
      if (!changes || seq === undefined || !summary) {
        return { type: 'stack', children: [...children, text('此会话当前没有可用的本机文件检查点。')] };
      }
      const signal = AbortSignal.timeout(2000);
      const previews = await Promise.all(summary.files.slice(0, 4).map(async (_file, index): Promise<View[]> => {
        const item = await preview(changes, selected, seq, index, signal).catch((): Preview => ({ kind: 'unavailable' }));
        if (item.kind === 'restored') return [text('已恢复文件 ' + quote(item.path))];
        if (item.kind !== 'ready') {
          // Outside paths must not disclose even the name through the restore surface.
          return [text(result[item.kind])];
        }
        return [text('文件 ' + quote(item.path)), text('当前内容 ' + quote(item.after)), text('恢复为 ' + quote(item.before)),
          { type: 'actions', items: [{ label: '恢复此文件', action: { id: 'restore-file', args: { seq, index } } }] }];
      }));
      children.push(...previews.flat());
      if (summary.total > previews.length) children.push(text('此面板仅显示检查点中的前四项。'));
      return { type: 'stack', children };
    },
    actions: {
      'restore-file': async ({ sessionId }, event, authority?: Authority) => {
        if (authority?.owner !== true) return { toast: ownerRequired };
        const selected = scope(sessionId), coordinate = coordinates(event.value);
        if (!selected || !coordinate) return { toast: workspaceRequired, refresh: true };
        const changes = recorder();
        if (!changes) return { toast: result.unavailable, refresh: true };
        const signal = event.signal ?? AbortSignal.timeout(4000);
        const { seq, index } = coordinate;
        try {
          const state = await ctx.sessionController.state({ sessionId: selected.sessionId }, signal);
          if (state.running || state.queue?.length || state.pendingInput.length) {
            return { toast: '请等当前会话停止操作后再恢复。', refresh: true };
          }
          const item = await preview(changes, selected, seq, index, signal);
          if (item.kind !== 'ready') return { toast: result[item.kind], refresh: true };
          if (scope(sessionId)?.workspace !== selected.workspace) return { toast: workspaceRequired, refresh: true };
          const outcome = await changes.restoreFile(selected.sessionId, seq, index, selected.workspace, signal);
          return { toast: result[outcome], refresh: true };
        } catch {
          return { toast: result.unconfirmed, refresh: true };
        }
      },
    },
  });
}
