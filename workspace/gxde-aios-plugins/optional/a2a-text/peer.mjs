import { randomUUID } from 'node:crypto';
import { Role } from '@a2a-js/sdk';
import { ClientFactory, DefaultAgentCardResolver, JsonRpcTransportFactory } from '@a2a-js/sdk/client';

export class ClientInputError extends Error {}

export function loopback(origin) {
  const peer = new URL(origin);
  if (peer.origin !== origin || peer.protocol !== 'http:' || peer.hostname !== '127.0.0.1' || !peer.port) {
    throw new ClientInputError('An explicit HTTP loopback origin is required');
  }
  return peer.origin;
}

async function fetchPeer(url, options, timeout) {
  const deadline = AbortSignal.timeout(timeout);
  const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline;
  const response = await fetch(url, { ...options, redirect: 'error', signal });
  if (!response.ok) {
    await response.body?.cancel();
    throw new ClientInputError(`A2A endpoint returned HTTP ${response.status}`);
  }
  return response;
}

export async function discover(origin, expectedName, version, signal) {
  const legacyCompat = { enabled: true };
  const resolver = new DefaultAgentCardResolver({ legacyCompat, fetchImpl: (url, init) => {
    const headers = new Headers(init?.headers);
    headers.set('A2A-Version', version);
    return fetchPeer(url, { ...init, headers, signal }, 5_000);
  } });
  const card = await resolver.resolve(loopback(origin));
  const binding = card.supportedInterfaces.find(entry => entry.protocolBinding === 'JSONRPC'
    && (entry.protocolVersion === version || entry.protocolVersion?.startsWith(`${version}.`)));
  const target = binding && new URL(binding.url);
  if (card.name !== expectedName || !target || target.origin !== origin || target.username || target.password || target.hash || binding.tenant) {
    throw new ClientInputError('A2A Agent Card identity or endpoint does not match the configured peer');
  }
  return { card, binding, target };
}

export function connect({ card, binding, target }, token) {
  if (!/^[A-Za-z0-9_.~-]{24,256}$/.test(token ?? '')) throw new ClientInputError('Set GXDE_A2A_TOKEN for this peer');
  const transport = new JsonRpcTransportFactory({ legacyCompat: { enabled: true }, fetchImpl: (url, init) => {
    if (new URL(url).href !== target.href) throw new ClientInputError('A2A endpoint changed');
    const headers = new Headers(init?.headers);
    headers.set('Authorization', `Bearer ${token}`);
    return fetchPeer(url, { ...init, headers }, 65_000);
  } });
  return new ClientFactory({ transports: [transport] }).createFromAgentCard({ ...card, supportedInterfaces: [binding] });
}

export function textRequest(card, text, operation) {
  if (operation === 'stream' && !card.capabilities?.streaming) throw new ClientInputError('The peer does not advertise streaming');
  if (!card.defaultInputModes.includes('text/plain')) throw new ClientInputError('The peer does not advertise plain text input');
  if (typeof text !== 'string' || !text.trim()) throw new ClientInputError('Provide nonempty text');
  if (Buffer.byteLength(text) > 16_000) throw new ClientInputError('Text input exceeds 16,000 bytes');
  return {
    message: { role: Role.ROLE_USER, messageId: randomUUID(), parts: [{ content: { $case: 'text', value: text }, mediaType: 'text/plain' }] },
    configuration: { returnImmediately: operation === 'submit' },
  };
}
