import { Client, SSEClientTransport } from '@modelcontextprotocol/client';
import { createMcpToolDefinition } from '@deepseek-ai/dsh-mcp-client';
import { legacyEndpoint } from './legacy-config.mjs';

/** @import {Context} from '@deepseek-ai/cordis' */
/** @import {} from '@deepseek-ai/dsh-user-approval' */
export const name = 'gxde-mcp-text-legacy';
export const inject = ['tools', 'approval'];
const publicName = 'mcp__gxde_text_legacy__describe';
const timeout = 5000;

/** Opt-in client for this text example, not a proxy for arbitrary MCP servers or tools.
 * @param {Context} ctx @param {{url: string}} config */
export async function apply(ctx, config) {
  const endpoint = legacyEndpoint(config?.url);
  const lifetime = new AbortController();
  const client = new Client({name, version:'1.0.0'}, {capabilities:{}, versionNegotiation:{mode:'legacy'}});
  const transport = new SSEClientTransport(endpoint, {
    fetch: (input, init) => {
      const target = new URL(input instanceof Request ? input.url : String(input));
      if (target.origin !== endpoint.origin || target.username || target.password || target.hash) {
        throw new Error('Legacy MCP SSE refused an endpoint outside the configured origin.');
      }
      return fetch(input, {...init, credentials:'omit', redirect:'error',
        signal:init?.signal ? AbortSignal.any([lifetime.signal, init.signal]) : lifetime.signal});
    },
  });
  /** @type {(() => void) | undefined} */
  let unregister;
  /** @type {Promise<void> | undefined} */
  let closing;
  function withdraw() {
    lifetime.abort();
    unregister?.();
    unregister = undefined;
  }
  function close() {
    withdraw();
    return closing ??= client.close();
  }
  client.onclose = withdraw;
  // EventSource can reconnect by itself. This explicitly configured tool needs a new handshake and discovery instead.
  client.onerror = () => { void close().catch(() => ctx.logger.warn('Could not close the legacy MCP text connection.')); };
  ctx.effect(() => close, 'legacy MCP text connection');

  // Client.connect starts EventSource before its JSON-RPC timeout begins. Bound both the endpoint event and handshake.
  const startup = AbortSignal.any([lifetime.signal, AbortSignal.timeout(timeout)]);
  /** @type {PromiseWithResolvers<never>} */
  const interrupted = Promise.withResolvers();
  const onAbort = () => interrupted.reject(new Error('Legacy MCP SSE startup stopped.'));
  startup.addEventListener('abort', onAbort, {once:true});
  let stage = 'GET event stream / endpoint event / initialize';
  try {
    await Promise.race([client.connect(transport, {signal:startup, timeout}), interrupted.promise]);
    stage = 'tools/list';
    const {tools} = await Promise.race([client.listTools({}, {signal:startup, timeout}), interrupted.promise]);
    startup.throwIfAborted();
    const matches = tools.filter(t => t.name === 'describe');
    stage = 'discovering exactly one describe tool';
    if (matches.length !== 1 || matches[0].execution?.taskSupport === 'required') throw new Error(stage);
    const [tool] = matches;
    stage = 'registering the discovered tool';
    unregister = ctx.tools.register(createMcpToolDefinition(ctx, {
      name:publicName, rawName:'describe', description:'Read the identity or limits of the configured local MCP text example.',
      inputSchema:tool.inputSchema, outputSchema:tool.outputSchema,
      async call(args, execution) {
        if (!execution.agent) throw new Error('MCP describe needs a session and an explicit approval; nothing was sent.');
        const {topic, delayMs} = args;
        if ((topic !== 'identity' && topic !== 'limits') || Object.keys(args).some(k => k !== 'topic' && k !== 'delayMs') ||
            (delayMs !== undefined && (typeof delayMs !== 'number' || !Number.isInteger(delayMs) || delayMs < 0 || delayMs > 2000))) {
          throw new Error('MCP describe expects identity or limits, with an optional delay of 0–2000 ms.');
        }
        const signal = AbortSignal.any([lifetime.signal, execution.signal]);
        signal.throwIfAborted();
        const decision = await ctx.approval.request({agent:execution.agent, toolName:publicName, callId:execution.callId,
          reason:`Read ${topic} from the local MCP text example at ${endpoint.origin}?`, signal});
        if (decision !== 'allowed-once') throw new Error(`MCP describe was not sent: approval ${decision}.`);
        signal.throwIfAborted();
        try {
          return await client.callTool({name:tool.name, arguments:args}, {signal, timeout, toolDefinition:tool});
        } catch {
          signal.throwIfAborted();
          throw new Error('Legacy MCP SSE tools/call failed; no retry or alternate transport was used.');
        }
      },
    }));
  } catch {
    await close();
    throw new Error(`Legacy MCP SSE failed during ${stage}. A legacy GET event stream and its same-origin POST endpoint are required; no alternate transport was used.`);
  } finally {
    startup.removeEventListener('abort', onAbort);
  }
}
