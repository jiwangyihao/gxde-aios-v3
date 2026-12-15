import { randomUUID } from 'node:crypto';
import { stdin } from 'node:process';
import { Role } from '@a2a-js/sdk';
import { ClientFactory, DefaultAgentCardResolver, JsonRpcTransportFactory } from '@a2a-js/sdk/client';

const { GXDE_A2A_TOKEN: token, GXDE_A2A_VERSION: version = '1.0' } = process.env;
const [operation, origin, expectedName, taskId, ...extra] = process.argv.slice(2);
const discovery = new Set(['card', 'send', 'submit', 'stream']);
const taskOperations = new Set(['status', 'cancel']);
class ClientInputError extends Error {}
const publicErrors = new Set(['TASK_NOT_FOUND', 'TASK_NOT_CANCELABLE', 'CONTENT_TYPE_NOT_SUPPORTED',
  'UNSUPPORTED_OPERATION', 'VERSION_NOT_SUPPORTED', 'REQUEST_MALFORMED']);

async function fetchPeer(url, options, timeout) {
  const response = await fetch(url, { ...options, redirect: 'error', signal: AbortSignal.timeout(timeout) });
  if (!response.ok) {
    await response.body?.cancel();
    throw new ClientInputError(`A2A endpoint returned HTTP ${response.status}`);
  }
  return response;
}

async function main() {
  if (!expectedName || extra.length || !['1.0', '0.3'].includes(version)
    || !(discovery.has(operation) && !taskId || taskOperations.has(operation) && taskId)) {
    throw new ClientInputError('Use card|send|submit|stream LOOPBACK_ORIGIN AGENT_NAME or status|cancel LOOPBACK_ORIGIN AGENT_NAME TASK_ID');
  }
  const peer = new URL(origin);
  if (peer.origin !== origin || peer.protocol !== 'http:' || peer.hostname !== '127.0.0.1' || !peer.port) {
    throw new ClientInputError('An explicit HTTP loopback origin is required');
  }
  const legacyCompat = { enabled: true };
  const resolver = new DefaultAgentCardResolver({ legacyCompat, fetchImpl: (url, init) => {
    const headers = new Headers(init?.headers);
    headers.set('A2A-Version', version);
    return fetchPeer(url, { ...init, headers }, 5_000);
  } });
  const card = await resolver.resolve(peer.origin);
  const binding = card.supportedInterfaces.find(entry => entry.protocolBinding === 'JSONRPC'
    && (entry.protocolVersion === version || entry.protocolVersion?.startsWith(`${version}.`)));
  const target = binding && new URL(binding.url);
  if (card.name !== expectedName || !target || target.origin !== peer.origin || target.username || target.password || target.hash || binding.tenant) {
    throw new ClientInputError('A2A Agent Card identity or endpoint does not match the configured peer');
  }
  if (operation === 'card') return card;
  if (!/^[A-Za-z0-9_.~-]{24,256}$/.test(token ?? '')) throw new ClientInputError('Set GXDE_A2A_TOKEN for this peer');

  const transport = new JsonRpcTransportFactory({ legacyCompat, fetchImpl: (url, init) => {
    if (new URL(url).href !== target.href) throw new ClientInputError('A2A endpoint changed');
    const headers = new Headers(init?.headers);
    headers.set('Authorization', `Bearer ${token}`);
    return fetchPeer(url, { ...init, headers }, 65_000);
  } });
  const client = await new ClientFactory({ transports: [transport] }).createFromAgentCard({ ...card, supportedInterfaces: [binding] });
  if (operation === 'cancel') return client.cancelTask({ id: taskId });
  if (operation === 'status') return client.getTask({ id: taskId });
  if (operation === 'stream' && !card.capabilities?.streaming) throw new ClientInputError('The peer does not advertise streaming');
  if (!card.defaultInputModes.includes('text/plain')) throw new ClientInputError('The peer does not advertise plain text input');

  stdin.setEncoding('utf8');
  let text = '';
  for await (const chunk of stdin) {
    text += chunk;
    if (Buffer.byteLength(text) > 16_000) throw new ClientInputError('Text input exceeds 16,000 bytes');
  }
  if (!text.trim()) throw new ClientInputError('Provide text on standard input');
  const request = {
    message: { role: Role.ROLE_USER, messageId: randomUUID(), parts: [{ content: { $case: 'text', value: text }, mediaType: 'text/plain' }] },
    configuration: { returnImmediately: operation === 'submit' },
  };
  if (operation === 'stream') {
    for await (const event of client.sendMessageStream(request)) console.log(JSON.stringify(event));
    return;
  }
  return client.sendMessage(request);
}

try {
  const result = await main();
  if (result !== undefined) console.log(JSON.stringify(result));
} catch (error) {
  // The peer controls wire error messages. Do not print their contents.
  if (error instanceof ClientInputError) console.error(error.message);
  else if (publicErrors.has(error?.reason)) console.error(`A2A request failed (${error.reason})`);
  else console.error('A2A connection or payload error');
  process.exitCode = 1;
}
