import type { Context } from '@deepseek-ai/cordis';
import type { SessionId } from '@deepseek-ai/dsh-session/types';
import type { SessionEventEntry } from '@deepseek-ai/dsh-api-session-controller';
import type { DshGoService, InvokeHandler } from '@dsh-go/plugin-kit';
import { mountCheckpointPanel } from './checkpoint-panel.js';

/** Host-only third callback argument supplied by the distribution's bridge patch, never wire scope. */
type NativeRequestAuthority = { readonly owner: boolean };
const pinOwnerRequired = '仅主机所有者可查看或修改会话置顶。';

/** Mount native workspace panels and the passive turn note. */
export function mountWorkspacePanel(ctx: Context) {
  ctx.inject(['dshGo','workspaceRegistry','workspaceController','sessionController'], child => {
    const ui = (child as Context & {dshGo:DshGoService}).dshGo;
    mountCheckpointPanel(child, ui);
    function inWorkspace(id: string | undefined): id is SessionId {
      return id !== undefined && child.workspaceRegistry.list().some(w => w.sessionIds.includes(id as SessionId));
    }
    ui.panel('group', {
      view: { type:'text', text:{ $:'data.label' } },
      data(scope, emit) {
        const push = () => emit({ label: inWorkspace(scope.sessionId) ? 'Code workspace' : 'No workspace selected' });
        push();
        return child.on('domain/changed', change => { if (change.domain === 'workspace') push(); });
      },
    });

    function canPin(id: string | undefined): id is SessionId {
      return inWorkspace(id) && !child.workspaceRegistry.archivedSessionIds.includes(id);
    }
    const setPinned = (wanted: boolean): InvokeHandler => async ({ sessionId }, { value }, authority?: NativeRequestAuthority) => {
      if (authority?.owner !== true) return { toast: pinOwnerRequired };
      if (value !== undefined && (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length)) {
        return { toast: '置顶按钮不接受额外参数。' };
      }
      if (!canPin(sessionId)) return { toast: '请选择未归档的工作区会话。', refresh: true };
      if (child.workspaceRegistry.pinnedSessionIds.includes(sessionId) !== wanted) {
        try {
          if (wanted) await child.workspaceController.pinSession({ sessionId });
          else await child.workspaceController.unpinSession({ sessionId });
        } catch {
          // A stale session or a storage refusal is not a successful pin; never expose host diagnostics.
          return { toast: '未能确认置顶状态，请重新核对。', refresh: true };
        }
      }
      return { refresh: true };
    };
    ui.panel('session-pin', {
      view({ sessionId }, _caps, authority?: NativeRequestAuthority) {
        if (authority?.owner !== true) return { type: 'text', text: pinOwnerRequired };
        if (!canPin(sessionId)) return { type: 'text', text: '请选择未归档的工作区会话。' };
        const pinned = child.workspaceRegistry.pinnedSessionIds.includes(sessionId);
        return { type: 'stack', children: [
          { type: 'text', text: pinned ? '当前会话已置顶' : '当前会话未置顶' },
          { type: 'actions', items: [{ label: pinned ? '取消置顶' : '置顶此会话',
            action: { id: pinned ? 'unpin-session' : 'pin-session' } }] },
        ] };
      },
      actions: { 'pin-session': setPinned(true), 'unpin-session': setPinned(false) },
    });
    if (typeof ui.turnNote !== 'function') return;
    ui.turnNote('workspace-turn', ({sessionId}, emit) => {
      if (!inWorkspace(sessionId)) { emit({}); return; }
      const stop = new AbortController();
      const turns = new Map<number,{text:string}>();
      function include({event}:SessionEventEntry) {
        if (event.type !== 'turn/start') return false;
        const d = event.data;
        if (!d || typeof d !== 'object' || Array.isArray(d) || typeof d.turn !== 'number' || !Number.isSafeInteger(d.turn)) return false;
        turns.set(d.turn, {text:'Code workspace'});
        if (turns.size > 64) turns.delete(turns.keys().next().value!);
        return true;
      }
      async function readTurns() {
        // Passive: subscription cannot start a model, replay an input or run a tool.
        for await (const frame of child.sessionController.follow({address:{kind:'session',sessionId:sessionId as SessionId},maxMessages:128}, stop.signal)) {
          if (stop.signal.aborted) break;
          if (frame.type === 'snapshot') { turns.clear(); frame.records.forEach(include); }
          else if (frame.type !== 'event' || !include(frame)) continue;
          emit(Object.fromEntries(turns));
        }
      }
      void readTurns().catch(() => { if (!stop.signal.aborted) emit(null); });
      return () => stop.abort();
    });
  });
}
