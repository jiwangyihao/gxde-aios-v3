import type { Context } from '@deepseek-ai/cordis';
import type { SessionId } from '@deepseek-ai/dsh-session/types';
import type { SessionEventEntry } from '@deepseek-ai/dsh-api-session-controller';
import type { DshGoService } from '@dsh-go/plugin-kit';

/** Expose grouping only: no paths, session history, titles, account IDs or permissions in a contribution. */
export function mountWorkspacePanel(ctx: Context) {
  ctx.inject(['dshGo','workspaceRegistry','sessionController'], child => {
    const ui = (child as Context & {dshGo:DshGoService}).dshGo;
    function inWorkspace(id: string | undefined) {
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
