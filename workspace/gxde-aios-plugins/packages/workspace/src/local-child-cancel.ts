import { AsyncLocalStorage } from 'node:async_hooks';
import type { Context } from '@deepseek-ai/cordis';
import type { Agent } from '@deepseek-ai/dsh-agent';
import type { Session } from '@deepseek-ai/dsh-session';
import type { SubagentRunId } from '@deepseek-ai/dsh-subagent';
import type {} from '@deepseek-ai/dsh-tools';

/** Opt-in: cancel the native local spawn runs started by tools of the cancelled turn, not the parent's whole catalog. */
export const name = 'gxde-local-child-cancel';
export const inject = ['agents', 'subagents', 'tools'];
interface Turn {
  number: number;
  signal: AbortSignal;
  runs?: Set<SubagentRunId>;
}

export function apply(ctx: Context): void {
  const turns = new WeakMap<Session, Turn>();
  const dispatch = new AsyncLocalStorage<{ parent: Agent; turn: Turn; open: boolean }>();
  const releases = new Map<SubagentRunId, () => void>();
  const draining = new Set<Promise<void>>();

  ctx.on('agent/pre-step', ({ agent, turn, signal }, next) => {
    if (turns.get(agent.session)?.number !== turn) turns.set(agent.session, { number: turn, signal });
    return next();
  });
  ctx.on('tools/execute', (exec, next) => {
    const parent = exec.agent, turn = parent && turns.get(parent.session);
    if (!parent || !turn) return next();
    const source = { parent, turn, open: true };
    return dispatch.run(source, async () => {
      try { return await next(); } finally { source.open = false; }
    });
  });
  ctx.on('subagent/start', ({ provider, local, id, runId }) => {
    const source = dispatch.getStore();
    if (!local || provider !== 'spawn' || !source?.open) return;
    const { parent, turn } = source;
    const child = ctx.agents.get(id);
    if (turns.get(parent.session) !== turn || !child || child.session.header.parentSession !== parent.id) return;

    const release = () => {
      turn.signal.removeEventListener('abort', cancel);
      turn.runs?.delete(runId);
      releases.delete(runId);
    };
    const cancel = () => {
      release();
      // drainChildren authorizes the live direct parent; never interrupt a later residency of the same durable child.
      if (ctx.agents.get(id) !== child || ctx.agents.get(parent.id) !== parent) return;
      const done = ctx.subagents.drainChildren(parent, [id]).catch(() => {
        ctx.logger.warn('Failed to release a local child of a cancelled turn.');
      });
      draining.add(done);
      void done.then(() => draining.delete(done));
    };
    (turn.runs ??= new Set()).add(runId);
    releases.set(runId, release);
    if (turn.signal.aborted) cancel();
    else turn.signal.addEventListener('abort', cancel, { once: true });
  });
  ctx.on('subagent/end', ({ runId }) => { releases.get(runId)?.(); });
  ctx.on('session/event', (session, event) => {
    if (event.type !== 'turn/end') return;
    const turn = turns.get(session);
    if (turn?.number !== event.data.turn) return;
    turns.delete(session);
    turn.runs?.forEach(id => releases.get(id)?.());
  });
  ctx.effect(() => async () => {
    dispatch.disable();
    for (const release of releases.values()) release();
    await Promise.all(draining);
  });
}
