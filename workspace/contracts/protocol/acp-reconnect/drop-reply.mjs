// One-way loss injector. No JSON-RPC messages are constructed here.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, writeFileSync } from 'node:fs';
import { digest } from './approval-audit.mjs';

assert.equal(process.cwd(), '/case/project');
const { callId, cut } = JSON.parse(readFileSync('/case/plan.json'));
const node = '/dsh/node_modules/node/bin/node';
assert.equal(process.execPath, node);
const host = spawn(node, ['/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js', 'acp', '--patch', '/case/hot.json'],
  { stdio: ['pipe', 'pipe', 'inherit'] });
const exit = once(host, 'exit');
const dropped = [];
const record = (file, data) => writeFileSync('/case/' + file, JSON.stringify(data), { flag: 'wx', mode: 0o600 });
record('transport.json', { relayPid: process.pid, hostPid: host.pid });
process.stdin.pipe(host.stdin);
let tail = Buffer.alloc(0);
for await (const chunk of host.stdout) {
  tail = tail.length ? Buffer.concat([tail, chunk]) : chunk;
  assert(tail.length <= 2 ** 20);
  for (let end; (end = tail.indexOf(10)) !== -1;) {
    const raw = tail.subarray(0, end + 1);
    tail = tail.subarray(end + 1);
    const msg = JSON.parse(raw), update = msg.params?.update;
    const lose = cut === 'known' && update?.sessionUpdate === 'tool_call_update' &&
      update.toolCallId === callId && update.status === 'completed';
    if (!lose && !dropped.length) {
      if (!process.stdout.write(raw)) await once(process.stdout, 'drain');
      continue;
    }
    dropped.push({ at: process.hrtime.bigint().toString(), sha256: digest(raw), bytes: raw.length,
      method: msg.method, id: msg.id, sessionId: msg.params?.sessionId, kind: update?.sessionUpdate,
      callId: update?.toolCallId, status: update?.status, stop: msg.result?.stopReason });
    if (msg.result?.stopReason) record('lost-response.json', dropped);
  }
}
const [code, signal] = await exit;
record('transport-exit.json', { hostPid: host.pid, code, signal, dropped, partialBytes: tail.length });
process.stdin.unpipe(host.stdin);
process.stdin.destroy();
