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
        return child.on('domain/changed', change => { if (change.domain === 'workspace') push(); }, { global: true });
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
    function workspaceFor(id: string | undefined) {
      if (!id || child.workspaceRegistry.archivedSessionIds.includes(id as SessionId)) return;
      return child.workspaceRegistry.list().find(w => w.sessionIds.includes(id as SessionId));
    }
    ui.on('toggle-pin', async ({ sessionId }, { value }, authority?: NativeRequestAuthority) => {
      if (authority?.owner !== true) return { toast: pinOwnerRequired };
      if (value !== undefined && (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length)) {
        return { toast: '置顶按钮不接受额外参数。' };
      }
      if (!canPin(sessionId)) return { toast: '请选择未归档的工作区会话。' };
      const pinned = child.workspaceRegistry.pinnedSessionIds.includes(sessionId);
      try {
        if (pinned) await child.workspaceController.unpinSession({ sessionId });
        else await child.workspaceController.pinSession({ sessionId });
        return { toast: pinned ? '已取消置顶当前会话' : '已置顶当前会话' };
      } catch {
        return { toast: '未能确认置顶状态，请重新核对。' };
      }
    });
    ui.on('workspace-path', ({ sessionId }, { value }, authority?: NativeRequestAuthority) => {
      if (authority?.owner !== true) return { toast: '仅主机所有者可读取工作区路径。' };
      if (value !== undefined && (value === null || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length)) {
        return { toast: '插入工作区不接受额外参数。' };
      }
      const ws = workspaceFor(sessionId);
      if (!ws) return { toast: '请选择未归档的工作区会话。' };
      const label = typeof ws.title === 'string' && ws.title.trim() ? `${ws.title.trim()} (${ws.path})` : ws.path;
      return { insert: `当前工作区：${label}\n`.slice(0, 1800) };
    });
    // follow registers the reader before yielding its complete, access-filtered baseline.
    // Never seed a subscription from a separate (potentially older) registry read.
    async function followPin(id: SessionId, signal: AbortSignal, publish: (pin: boolean | undefined) => void) {
      let workspaceId: string | undefined;
      let archived = false, pinned = false;
      let last: boolean | undefined;
      for await (const frame of child.workspaceController.follow(signal)) {
        if (signal.aborted) return;
        switch (frame.type) {
          case 'baseline':
          case 'replace':
            workspaceId = frame.value.items.find(w => w.sessionIds.includes(id))?.workspaceId;
            archived = frame.value.archivedSessionIds.includes(id);
            pinned = frame.value.pinnedSessionIds.includes(id);
            break;
          case 'pinned': pinned = frame.pinnedSessionIds.includes(id); break;
          case 'archived': archived = frame.archivedSessionIds.includes(id); break;
          case 'upsert':
            if (frame.workspace.sessionIds.includes(id)) workspaceId = frame.workspace.workspaceId;
            else if (workspaceId === frame.workspace.workspaceId) workspaceId = undefined;
            break;
          case 'remove': if (workspaceId === frame.workspaceId) workspaceId = undefined; break;
          case 'order': continue;
        }
        const state = workspaceId && !archived ? pinned : undefined;
        if (frame.type === 'baseline' || state !== last) publish(state);
        last = state;
      }
    }
    // Cancellation belongs to the subscriber. Any other end (including EOF) retires
    // the displayed value and the other half of a paired workspace/turn stream.
    function watch(stop: AbortController, feed: Promise<void>, emit: (value: null) => void) {
      function ended() {
        if (stop.signal.aborted) return;
        stop.abort();
        emit(null);
      }
      void feed.then(ended, ended);
    }
    if (typeof ui.strip === 'function') {
      ui.strip('workspace-status', ({ sessionId }, emit) => {
        if (!sessionId) { emit(null); return; }
        const stop = new AbortController();
        watch(stop, followPin(sessionId as SessionId, stop.signal, pinned => {
          emit(pinned === undefined ? null : { text: pinned ? '工作区 · 已置顶' : '工作区 · 未置顶' });
        }), emit);
        return () => stop.abort();
      });
    }
    if (typeof ui.turnNote !== 'function') return;
    ui.turnNote('workspace-turn', ({sessionId}, emit) => {
      if (!inWorkspace(sessionId)) { emit({}); return; }
      const stop = new AbortController();
      const turns = new Set<number>();
      let label: string | undefined;
      function publish() {
        if (!label) { emit(null); return; }
        const notes: Record<string, { text: string }> = {};
        for (const turn of turns) notes[turn] = { text: label };
        emit(notes);
      }
      function include({event}:SessionEventEntry) {
        if (event.type !== 'turn/start') return false;
        const d = event.data;
        if (!d || typeof d !== 'object' || Array.isArray(d) || typeof d.turn !== 'number' || !Number.isSafeInteger(d.turn)) return false;
        turns.add(d.turn);
        if (turns.size > 64) turns.delete(turns.keys().next().value!);
        return true;
      }
      async function readTurns() {
        // Passive: subscription cannot start a model, replay an input or run a tool.
        for await (const frame of child.sessionController.follow({address:{kind:'session',sessionId:sessionId as SessionId},maxMessages:128}, stop.signal)) {
          if (stop.signal.aborted) break;
          if (frame.type === 'snapshot') { turns.clear(); frame.records.forEach(include); }
          else if (frame.type !== 'event' || !include(frame)) continue;
          publish();
        }
      }
      watch(stop, followPin(sessionId, stop.signal, pinned => {
        label = pinned === undefined ? undefined : pinned ? 'Code workspace · 已置顶' : 'Code workspace';
        publish();
      }), emit);
      watch(stop, readTurns(), emit);
      return () => stop.abort();
    });
  });
}
