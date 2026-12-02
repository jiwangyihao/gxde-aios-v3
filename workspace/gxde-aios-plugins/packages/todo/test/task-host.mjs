// Model-free acceptance harness. The production Cordis registrations, tool policies, executor and journal stay in charge.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { startContextHost } from '../../../test/context-host.mjs';

export async function startTaskHost(isolation, { team = false } = {}) {
  const patches = [
    {id: 'llm-pi-ai', disabled: true},
    {insert: [{id: 'gxde-plugin-todo', name: import.meta.resolve('gxde-plugin-todo')}]},
  ];
  if (team) {
    // Apply the shipped opt-in layer verbatim; no duplicate team store, tool or root plan controller.
    const { loadOverlayPatches } = await import('@deepseek-ai/dsh-app-boot');
    const layer = fileURLToPath(import.meta.resolve('@deepseek-ai/dsh-experimental-agent-team-profile/cordis.patch.yml'));
    patches.push(...loadOverlayPatches('dsh', layer));
  }
  const host = await startContextHost({...isolation, patches});
  try {
    const {ctx} = host;
    assert.ok(ctx.gxdeTodo && Boolean(ctx.get('agentTeams')) === team, 'Unexpected native task composition');
    const stats = {modelRequests: 0};
    ctx.on('llm/stream', (_request, next) => { stats.modelRequests++; return next(); }, {prepend: true});
    return {...host, stats};
  } catch (error) { await host.close(); throw error; }
}

/** Unconditional native tools support an explicit live agent outside a model step. Do not invent turn/step records. */
export async function invokeTask(agent, name, args) {
  const id = randomUUID();
  const batch = await agent.ctx.tools.execute({agent, signal: AbortSignal.timeout(5000),
    calls: [{type: 'tool-call', id, name, arguments: JSON.stringify(args)}]});
  assert.ok(batch.results.length === 1 && batch.results[0].callId === id, 'Uncorrelated native tool response');
  return batch.results[0].result;
}
