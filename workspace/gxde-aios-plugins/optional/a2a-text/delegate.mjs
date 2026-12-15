import { TaskState } from '@a2a-js/sdk';
import { connect, discover, loopback, textRequest } from './peer.mjs';

export const name = 'gxde-a2a-client';
export const inject = ['tools', 'approval'];

// Only the owner configures identities. The model supplies neither routing nor authorization.
function destinations(remotes) {
  if (!remotes || Array.isArray(remotes) || typeof remotes !== 'object' || !Object.keys(remotes).length) {
    throw new Error('Configure at least one A2A text destination');
  }
  const tokens = new Set();
  return Object.entries(remotes).map(([alias, entry]) => {
    const { origin, agentName, tokenEnv, sessionIds } = entry ?? {};
    if (!/^[a-z][a-z0-9_]{0,47}$/.test(alias) || typeof agentName !== 'string' || !agentName.trim()
      || /[\r\n]/.test(agentName) || typeof tokenEnv !== 'string' || !/^[A-Z][A-Z0-9_]*$/.test(tokenEnv)
      || !Array.isArray(sessionIds) || !sessionIds.length || sessionIds.some(id => typeof id !== 'string' || !id.trim())) {
      throw new Error('An A2A destination needs an alias, agent name, credential reference and explicit session IDs');
    }
    const token = process.env[tokenEnv];
    if (!/^[A-Za-z0-9_.~-]{24,256}$/.test(token ?? '') || tokens.has(token)) {
      throw new Error('A2A destinations require distinct configured identities');
    }
    tokens.add(token);
    return { toolName: `a2a_${alias}`, origin: loopback(origin), agentName, token, sessions: new Set(sessionIds) };
  });
}

async function delegate(remote, text, signal) {
  const peer = await discover(remote.origin, remote.agentName, '1.0', signal);
  if (!peer.card.defaultOutputModes.includes('text/plain')) throw new Error('Expected a text peer');
  const client = await connect(peer, remote.token);
  const request = textRequest(peer.card, text, 'stream');
  let task;
  try {
    for await (const { payload } of client.sendMessageStream(request, { signal })) {
      const event = payload.value;
      if (!task) {
        if (payload.$case !== 'task' || !event.id || !event.contextId) throw new Error('Missing A2A task');
        task = event;
      } else if (event.taskId !== task.id || event.contextId !== task.contextId) {
        throw new Error('A2A task mismatch');
      }
      if (event.status?.state === TaskState.TASK_STATE_COMPLETED) {
        const result = await client.getTask({ id: task.id }, { signal });
        if (result.id !== task.id || result.contextId !== task.contextId || result.status.state !== TaskState.TASK_STATE_COMPLETED) break;
        const parts = result.artifacts.flatMap(artifact => artifact.parts);
        if (!parts.length || parts.some(p => p.content?.$case !== 'text' || p.mediaType !== 'text/plain')) break;
        return parts.map(p => p.content.value).join('');
      }
    }
    throw new Error('No completed text task');
  } finally {
    // A cancelled receive signal cannot carry its own cancellation request.
    if (signal.aborted && task) await client.cancelTask({ id: task.id }, { signal: AbortSignal.timeout(3000) });
  }
}

export function apply(ctx, { remotes } = {}) {
  const lifetime = new AbortController();
  ctx.effect(() => () => lifetime.abort());
  const targets = destinations(remotes ?? JSON.parse(process.env.GXDE_A2A_REMOTES ?? '{}'));
  const byTool = new Map(targets.map(remote => [remote.toolName, remote]));
  const admitted = (remote, agent) => agent && agent.session.header.origin !== 'subagent' && remote.sessions.has(agent.session.id);
  ctx.on('tools/pre-execute', async (exec, next) => {
    const remote = byTool.get(exec.name);
    if (!remote) return next();
    const prior = await next();
    if (prior.kind === 'deny' || prior.kind === 'cancel') return prior;
    const args = exec.arguments;
    if (!admitted(remote, exec.agent) || !args || Object.keys(args).length !== 1 || typeof args.text !== 'string'
      || !args.text.trim() || Buffer.byteLength(args.text) > 16_000) {
      return { kind: 'deny', reason: 'Expected one scoped A2A text request' };
    }
    const reason = `Send this text once to ${remote.agentName} (${remote.origin}) as ${exec.name}?`;
    return { kind: 'ask', reason: prior.reason ? `${reason}\n${prior.reason}` : reason };
  }, { prepend: true });
  for (const remote of targets) {
    const { toolName, agentName } = remote;
    ctx.tools.register({
      name: toolName,
      description: `Send a single text question to ${agentName}. Requires one-time approval.`,
      parameters: { type: 'object', properties: { text: { type: 'string' } }, required: ['text'], additionalProperties: false },
      output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
      timeoutMs: 70_000,
      async execute(args, exec) {
        const signal = AbortSignal.any([lifetime.signal, exec.signal]);
        try { return await delegate(remote, args.text, signal); }
        catch {
          signal.throwIfAborted();
          // Peer-provided error bodies and transport diagnostics never become model input.
          throw new Error('A2A text delegation failed');
        }
      },
    }, { when: ({ agent }) => admitted(remote, agent) });
  }
}
