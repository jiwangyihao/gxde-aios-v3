import { stdin } from 'node:process';
import { ClientInputError, connect, discover, textRequest } from './peer.mjs';

const { GXDE_A2A_TOKEN: token, GXDE_A2A_VERSION: version = '1.0' } = process.env;
const [operation, origin, expectedName, taskId, ...extra] = process.argv.slice(2);
const discovery = new Set(['card', 'send', 'submit', 'stream']);
const taskOperations = new Set(['status', 'cancel']);
const publicErrors = new Set(['TASK_NOT_FOUND', 'TASK_NOT_CANCELABLE', 'CONTENT_TYPE_NOT_SUPPORTED',
  'UNSUPPORTED_OPERATION', 'VERSION_NOT_SUPPORTED', 'REQUEST_MALFORMED']);

async function main() {
  if (!expectedName || extra.length || !['1.0', '0.3'].includes(version)
    || !(discovery.has(operation) && !taskId || taskOperations.has(operation) && taskId)) {
    throw new ClientInputError('Use card|send|submit|stream LOOPBACK_ORIGIN AGENT_NAME or status|cancel LOOPBACK_ORIGIN AGENT_NAME TASK_ID');
  }
  const peer = await discover(origin, expectedName, version);
  if (operation === 'card') return peer.card;
  const client = await connect(peer, token);
  if (operation === 'cancel') return client.cancelTask({ id: taskId });
  if (operation === 'status') return client.getTask({ id: taskId });
  stdin.setEncoding('utf8');
  let text = '';
  for await (const chunk of stdin) {
    text += chunk;
    if (Buffer.byteLength(text) > 16_000) throw new ClientInputError('Text input exceeds 16,000 bytes');
  }
  const request = textRequest(peer.card, text, operation);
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
