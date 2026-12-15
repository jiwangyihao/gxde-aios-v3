import { createHash, randomUUID, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { AgentCard, Role, SSE_HEADERS, TaskState, formatSSEEvent, formatSSEErrorEvent } from '@a2a-js/sdk';
import { LegacyJsonRpcTransportHandler } from '@a2a-js/sdk/compat/v0_3/server';
import { ContentTypeNotSupportedError, RequestMalformedError, TaskNotCancelableError } from '@a2a-js/sdk/errors';
import { AgentEvent, DefaultRequestHandler, InMemoryTaskStore, JsonRpcTransportHandler, ServerCallContext } from '@a2a-js/sdk/server';

export const name = 'gxde-a2a-text';
export const inject = ['llm'];
const host = '127.0.0.1';
const endpoint = '/a2a';
const modes = ['text/plain'];
const legacyPath = '/.well-known/agent.json';
const cardPath = '/.well-known/agent-card.json';
const digest = value => createHash('sha256').update(value).digest();
const tokenPattern = /^[A-Za-z0-9_.~-]{24,256}$/;

function configuredPeers(peers) {
  if (!peers || typeof peers !== 'object' || Array.isArray(peers) || !Object.keys(peers).length) {
    throw new Error('Configure at least one A2A peer');
  }
  const peersByDigest = new Map();
  for (const [userName, env] of Object.entries(peers)) {
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(userName) || typeof env !== 'string' || !/^[A-Z][A-Z0-9_]*$/.test(env)) {
      throw new Error('Invalid A2A peer name or credential reference');
    }
    const token = process.env[env];
    if (!tokenPattern.test(token ?? '')) {
      throw new Error('Invalid A2A peer name, token variable, or token');
    }
    const key = digest(`Bearer ${token}`);
    if ([...peersByDigest.keys()].some(prior => timingSafeEqual(key, prior))) throw new Error('A2A peer tokens must be distinct');
    peersByDigest.set(key, { isAuthenticated: true, userName });
  }
  return peersByDigest;
}

function makeCard(agentName, port) {
  const url = `http://${host}:${port}${endpoint}`;
  return {
    name: agentName, description: 'Single-turn text responses via DeepSeek Harness', version: '0.1.0',
    supportedInterfaces: ['1.0', '0.3'].map(protocolVersion => ({ url, protocolVersion, protocolBinding: 'JSONRPC', tenant: '' })),
    defaultInputModes: modes, defaultOutputModes: modes,
    capabilities: { streaming: true, pushNotifications: false, extensions: [] },
    skills: [{ id: 'text', name: 'Text response', description: 'Respond to one text request', tags: ['text'] }],
    securitySchemes: { bearer: { scheme: { $case: 'httpAuthSecurityScheme', value: { scheme: 'Bearer' } } } },
    securityRequirements: [{ schemes: { bearer: { list: [] } } }],
  };
}

function checkInput(request) {
  const message = request.message;
  if (message?.role !== Role.ROLE_USER || message.taskId || message.contextId || message.referenceTaskIds?.length) {
    throw new RequestMalformedError('Send one new user message without task or context references');
  }
  if (!message.parts.length || message.parts.some(part => part.content?.$case !== 'text'
    || (part.mediaType && part.mediaType !== 'text/plain') || part.filename || Object.keys(part.metadata ?? {}).length)) {
    throw new ContentTypeNotSupportedError('Only plain text message parts are supported');
  }
  if (!message.parts.some(part => part.content.value.trim())) throw new RequestMalformedError('Send nonempty text');
}

class TextRequests extends DefaultRequestHandler {
  async sendMessage(request, context) {
    checkInput(request);
    return super.sendMessage(request, context);
  }

  async *sendMessageStream(request, context) {
    checkInput(request);
    yield* super.sendMessageStream(request, context);
  }
}

function executor(llm, provider, model) {
  const running = new Map();
  const busyPeers = new Set();
  return {
    async execute({ taskId, contextId, context, userMessage }, bus) {
      const peer = context.user.userName;
      const status = state => ({ state, timestamp: new Date().toISOString() });
      const publishState = state => bus.publish(AgentEvent.statusUpdate({ taskId, contextId, status: status(state) }));
      if (busyPeers.has(peer)) {
        bus.publish(AgentEvent.task({ id: taskId, contextId, status: status(TaskState.TASK_STATE_REJECTED), artifacts: [], history: [] }));
        return;
      }
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(new Error('A2A text timeout')), 60_000);
      const work = { controller, finished: Promise.withResolvers() };
      running.set(taskId, work);
      busyPeers.add(peer);
      try {
        bus.publish(AgentEvent.task({ id: taskId, contextId, status: status(TaskState.TASK_STATE_WORKING), artifacts: [], history: [] }));
        const content = userMessage.parts.map(part => ({ type: 'text', text: part.content.value }));
        const blocks = [];
        let finish;
        for await (const chunk of llm.stream({ provider, model, messages: [{ role: 'user', content }],
          maxTokens: 1024, signal: controller.signal })) {
          if (chunk.type === 'block-end' && chunk.block.type === 'text') blocks.push(chunk.block.text);
          if (chunk.type === 'finish') finish = chunk.reason.kind;
        }
        controller.signal.throwIfAborted();
        if (finish !== 'stop' || !blocks.some(text => text.trim())) throw new Error('No completed text response');
        bus.publish(AgentEvent.artifactUpdate({ taskId, contextId, lastChunk: true, artifact: {
          artifactId: randomUUID(), name: 'Response', parts: blocks.map(value => ({
            content: { $case: 'text', value }, mediaType: 'text/plain',
          })),
        } }));
        publishState(TaskState.TASK_STATE_COMPLETED);
      } catch {
        publishState(work.cancelled ? TaskState.TASK_STATE_CANCELED : TaskState.TASK_STATE_FAILED);
      } finally {
        clearTimeout(timeout);
        busyPeers.delete(peer);
        running.delete(taskId);
        work.finished.resolve();
      }
    },
    async cancelTask(taskId) {
      const work = running.get(taskId);
      if (!work) throw new TaskNotCancelableError();
      work.cancelled = true;
      work.controller.abort();
      await work.finished.promise;
    },
    close() {
      for (const { controller } of running.values()) controller.abort();
    },
  };
}

function sendJson(res, data, headers) {
  res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers });
  res.end(JSON.stringify(data));
}

function listener(card, identities, handler) {
  const modern = new JsonRpcTransportHandler(handler);
  const legacy = new LegacyJsonRpcTransportHandler(handler);
  const legacyCard = {
    name: card.name, description: card.description, version: card.version,
    url: card.supportedInterfaces[0].url, protocolVersion: '0.3.0', preferredTransport: 'JSONRPC',
    capabilities: { streaming: true, pushNotifications: false, stateTransitionHistory: false },
    defaultInputModes: modes, defaultOutputModes: modes, skills: card.skills,
    securitySchemes: { bearer: { type: 'http', scheme: 'bearer' } }, security: [{ bearer: [] }],
  };
  const wireCard = AgentCard.toJSON(card);
  return async (req, res) => {
    const requestedVersion = req.headers['a2a-version'] ?? '0.3';
    const isLegacy = requestedVersion === '0.3' || requestedVersion === '0.3.0';
    if (req.method === 'GET' && [cardPath, legacyPath].includes(req.url)) {
      return sendJson(res, isLegacy ? legacyCard : wireCard, { Vary: 'A2A-Version' });
    }
    if (req.method !== 'POST' || req.url !== endpoint) return res.writeHead(404).end();
    const presented = digest(req.headers.authorization ?? '');
    let user;
    for (const [expected, identity] of identities) {
      if (timingSafeEqual(expected, presented)) user = identity;
    }
    if (!user) return res.writeHead(401, { 'WWW-Authenticate': 'Bearer' }).end();
    if (!isLegacy && requestedVersion !== '1.0') return res.writeHead(400).end();
    if (req.headers['content-type']?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') {
      return res.writeHead(415).end();
    }
    const parts = [];
    let bytes = 0;
    try {
      for await (const chunk of req.iterator({ destroyOnReturn: false })) {
        bytes += chunk.length;
        if (bytes > 24 * 1024) return res.writeHead(413, { Connection: 'close' }).end();
        parts.push(chunk);
      }
      const context = new ServerCallContext({ user, requestedVersion, tenant: 'gxde-a2a-text' });
      const transport = isLegacy ? legacy : modern;
      const result = await transport.handle(Buffer.concat(parts, bytes).toString('utf8'), context);
      if (!(Symbol.asyncIterator in result)) return sendJson(res, result);
      res.writeHead(200, SSE_HEADERS);
      const disconnected = new AbortController();
      res.once('close', () => disconnected.abort());
      try {
        for await (const frame of result) {
          if (res.destroyed) break;
          if (!res.write(formatSSEEvent(frame))) await once(res, 'drain', { signal: disconnected.signal });
        }
      } catch (error) {
        if (!res.destroyed) {
          const mapError = isLegacy ? LegacyJsonRpcTransportHandler.mapToLegacyJSONRPCError : JsonRpcTransportHandler.mapToJSONRPCError;
          res.write(formatSSEErrorEvent(mapError(error)));
        }
      }
      res.end();
    } catch {
      if (!res.headersSent && !res.destroyed) res.writeHead(500).end();
    }
  };
}

export async function apply(ctx, {
  agentName = 'GXDE A2A Text',
  port = Number(process.env.GXDE_A2A_PORT),
  provider = process.env.GXDE_A2A_PROVIDER,
  model = process.env.GXDE_A2A_MODEL,
  peers = process.env.GXDE_A2A_PEERS === undefined ? { local: 'GXDE_A2A_TOKEN' } : JSON.parse(process.env.GXDE_A2A_PEERS),
} = {}) {
  if (!agentName?.trim() || !provider?.trim() || !model?.trim() || !Number.isInteger(port) || port < 1024 || port > 65535) {
    throw new Error('Configure an A2A agent name, loopback port, provider and model');
  }
  const identities = configuredPeers(peers);
  await ctx.effect(async () => {
    const runner = executor(ctx.llm, provider, model);
    const card = makeCard(agentName, port);
    const handler = new TextRequests(card, new InMemoryTaskStore(), runner);
    const server = createServer({ requestTimeout: 15_000, headersTimeout: 10_000 }, listener(card, identities, handler));
    await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, host, resolve);
    });
    return () => {
      runner.close();
      server.close();
      server.closeAllConnections();
    };
  });
}
