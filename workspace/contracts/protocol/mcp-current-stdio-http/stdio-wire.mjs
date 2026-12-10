// --import observer for the owned, unchanged cli.mjs --stdio process only.
// No MCP responses, stdin injection, signal handlers, or replacement transports.
import assert from 'node:assert/strict';
import { createHook } from 'node:async_hooks';
import { closeSync, openSync, writeSync } from 'node:fs';
import { basename, dirname, isAbsolute } from 'node:path';
import { StringDecoder } from 'node:string_decoder';

const file = process.env.F116_STDIO_WIRE;
assert.ok(file && isAbsolute(file));
assert.equal(dirname(file), process.env.F116_STDIO_OUT);
assert.equal(basename(file), 'stdio-server-wire.ndjson');
assert.deepEqual(process.argv.slice(1), [process.env.F116_STDIO_CLI, '--stdio']);
const fd = openSync(file, 'a', 0o600);
let sequence = 0;
function record(event, fields = {}) {
  writeSync(fd, JSON.stringify({pid:process.pid, sequence:++sequence,
    at:Date.now(), monotonicMs:performance.now(), event, ...fields}) + '\n');
}

const decoders = {stdin:new StringDecoder('utf8'), stdout:new StringDecoder('utf8')};
const buffers = {stdin:'', stdout:''};
function frames(direction, chunk, encoding) {
  buffers[direction] += typeof chunk === 'string' ? chunk : decoders[direction].write(chunk);
  const messages = [];
  let newline;
  while ((newline = buffers[direction].indexOf('\n')) >= 0) {
    const line = buffers[direction].slice(0, newline);
    buffers[direction] = buffers[direction].slice(newline + 1);
    if (!line.trim()) continue;
    let message;
    try { message = JSON.parse(line); }
    catch {
      record('non-json-frame', {direction, line, encoding});
      continue;
    }
    record(direction === 'stdin' ? 'server-receive' : 'server-send', {message});
    messages.push(message);
  }
  return messages;
}

let dispatch = [];
const timers = new Map();
// The real producer creates its delay through node:timers/promises during the
// synchronous part of receive(). Observing that Timeout establishes that the
// delayed call actually started, rather than merely being written by a client.
const hook = createHook({
  init(asyncId, type, triggerAsyncId, resource) {
    if (type !== 'Timeout' || dispatch.length !== 1) return;
    const message = dispatch[0];
    if (message.method !== 'tools/call' || message.params?.name !== 'describe' ||
        !message.params.arguments?.delayMs) return;
    const fields = {requestId:message.id, asyncId, triggerAsyncId,
      requestedDelayMs:message.params.arguments.delayMs, nativeDelayMs:resource._idleTimeout};
    timers.set(asyncId, fields);
    record('server-delay-start', fields);
  },
  before(asyncId) {
    const timer = timers.get(asyncId);
    if (timer) record('server-delay-fired', timer);
  },
  destroy(asyncId) {
    const timer = timers.get(asyncId);
    if (!timer) return;
    timers.delete(asyncId);
    record('server-delay-destroy', timer);
  },
});
hook.enable();

const stdin = process.stdin;
const emit = stdin.emit;
stdin.emit = function (event, ...args) {
  if (event === 'data') {
    const previous = dispatch;
    dispatch = frames('stdin', args[0]);
    const listeners = this.listenerCount('data');
    try {
      const returned = Reflect.apply(emit, this, [event, ...args]);
      for (const message of dispatch) record('server-dispatch', {
        method:message.method, requestId:message.id,
        cancelledRequestId:message.method === 'notifications/cancelled' ? message.params.requestId : undefined,
        dataListeners:listeners,
      });
      return returned;
    } finally { dispatch = previous; }
  }
  const returned = Reflect.apply(emit, this, [event, ...args]);
  if (event === 'end' || event === 'close' || event === 'error') record('server-stdin-' + event, {
    readableEnded:this.readableEnded, destroyed:this.destroyed,
    error:event === 'error' ? String(args[0]) : undefined,
  });
  return returned;
};

const stdout = process.stdout;
const write = stdout.write;
stdout.write = function (...args) {
  const returned = Reflect.apply(write, this, args);
  frames('stdout', args[0], typeof args[1] === 'string' ? args[1] : undefined);
  return returned;
};

record('observer-start', {argv:process.argv.slice(1), execArgv:process.execArgv,
  execPath:process.execPath, node:process.versions.node, observer:import.meta.url});
process.on('beforeExit', code => record('server-before-exit', {
  code, stdinEnded:stdin.readableEnded, stdinDestroyed:stdin.destroyed,
}));
process.once('exit', code => {
  record('server-exit', {code, stdinEnded:stdin.readableEnded,
    stdinDestroyed:stdin.destroyed, pendingDelayTimers:[...timers.keys()],
    incompleteStdin:buffers.stdin, incompleteStdout:buffers.stdout});
  hook.disable();
  closeSync(fd);
});
