// Fixed public stdio sample. Only the chat fixture writes its own receipt; no other I/O beyond stdio.
import {createHash, randomUUID} from 'node:crypto';
import {appendFileSync} from 'node:fs';
import {createInterface} from 'node:readline';

if (process.argv.length !== 4 || process.argv[2] !== '--stdio' || process.env.F115_SAMPLE !== 'public') {
  process.stderr.write('F115 sample requires --stdio and its public environment handshake.\n');
  process.exitCode = 64;
} else {
  const tool = {
    name: 'public_note',
    description: 'Return one fixed public note without reading files, using a network, or starting a program.',
    inputSchema: {type: 'object', properties: {}, additionalProperties: false},
    annotations: {readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false},
  };
  const input = createInterface({input: process.stdin, crlfDelay: Infinity, terminal: false});
  let initialized = false;
  let calls = 0;
  const chat = process.env.F115_CHAT_RECEIPT === '1' && process.env.F115_PAIR_SERVICE === 'f115_note';
  const mark = data => appendFileSync('f115-chat-stdio.jsonl',
    JSON.stringify({pid: process.pid, ppid: process.ppid, ...data}) + '\n', {mode: 0o600});
  if (chat) process.once('exit', exitCode => mark({event: 'exit', exitCode, calls}));
  const send = frame => process.stdout.write(JSON.stringify({jsonrpc: '2.0', ...frame}) + '\n');
  const reject = (id, code, message) => send({id, error: {code, message}});
  input.on('line', line => {
    let frame;
    try { frame = JSON.parse(line); }
    catch { reject(null, -32700, 'Invalid JSON'); return; }
    if (frame === null || typeof frame !== 'object' || frame.jsonrpc !== '2.0' || typeof frame.method !== 'string') {
      reject(null, -32600, 'Invalid request'); return;
    }
    if (frame.id === undefined) return;
    switch (frame.method) {
      // SDK 2.x probes a newer era in a disposable process. An ordinary
      // method-not-found reply selects this sample's MCP 2025-11-25 session.
      case 'server/discover': reject(frame.id, -32601, 'Method not found'); break;
      case 'initialize':
        initialized = true;
        send({id: frame.id, result: {
          protocolVersion: '2025-11-25', capabilities: {tools: {listChanged: false}},
          serverInfo: {name: 'f115-readonly', version: '1.0.0'},
          instructions: 'F115_SAMPLE=public; argv=--stdio',
        }});
        break;
      case 'ping': send({id: frame.id, result: {}}); break;
      case 'tools/list':
        if (!initialized) reject(frame.id, -32000, 'Not initialized');
        else send({id: frame.id, result: {tools: [tool]}});
        break;
      case 'tools/call': {
        if (chat) mark({event: 'call', requestId: frame.id, publicNote: frame.params?.name === tool.name});
        const args = frame.params?.arguments ?? {};
        if (!initialized || frame.params?.name !== tool.name || args === null || typeof args !== 'object'
            || Array.isArray(args) || Object.keys(args).length !== 0) {
          reject(frame.id, -32602, 'public_note accepts only an empty object');
        } else {
          const service = process.env.F115_PAIR_SERVICE;
          const note = 'F115 public local note.';
          const receipt = chat ? {nonce: randomUUID()} : {};
          const text = service === 'f115_note' || service === 'f115_peer'
            ? JSON.stringify({note, service, pid: process.pid, requestId: frame.id, ordinal: ++calls, ...receipt}) : note;
          if (chat) mark({event: 'reply', requestId: frame.id, sha256: createHash('sha256').update(text).digest('hex')});
          send({id: frame.id, result: {content: [{type: 'text', text}], isError: false}});
        }
        break;
      }
      default: reject(frame.id, -32601, 'Method not found');
    }
  });
  const stop = () => { input.close(); process.stdin.destroy(); };
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
}
