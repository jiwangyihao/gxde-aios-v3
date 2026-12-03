// Test-only observation of the installed provider's real child; never a transport or server.
import { createHash } from 'node:crypto';
import { closeSync, constants, openSync, readFileSync, realpathSync, writeFileSync, writeSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';

const FRAME_LIMIT = 16 * 1024 * 1024;
const JOURNAL_LIMIT = 128 * 1024 * 1024;
const RECORD_LIMIT = 8192;
const PROCESS_LIMIT = 32;
const PENDING_LIMIT = 128;
const IMAGE_LIMIT = 32;
const ERROR_LIMIT = 64;
const PNG_SIGNATURE = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

function replaceMethod(target, key, invoke) {
  const descriptor = Object.getOwnPropertyDescriptor(target, key);
  const original = target[key];
  let enabled = true;
  function observed(...args) {
    if (!enabled) return Reflect.apply(original, this, args);
    return invoke(original, this, args);
  }
  Object.defineProperty(target, key, {...descriptor, value: observed, configurable: true,
    writable: true, enumerable: descriptor?.enumerable ?? false});
  return () => {
    enabled = false;
    // A subsequently installed hook belongs to its installer, not to this observer.
    if (target[key] !== observed) return;
    if (descriptor) Object.defineProperty(target, key, descriptor);
    else delete target[key];
  };
}

function lineFramer(direction, onFrame, onError, limit) {
  const decoder = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true});
  let buffer = Buffer.alloc(0), length = 0, dropping = false, ended = false;
  const error = (code, details = {}) => onError({code, direction, ...details});
  function append(bytes) {
    const required = length + bytes.length;
    if (required > buffer.length) {
      const next = Buffer.allocUnsafe(Math.min(limit, Math.max(required, 4096, buffer.length * 2)));
      buffer.copy(next, 0, 0, length);
      buffer = next;
    }
    bytes.copy(buffer, length);
    length = required;
  }
  function deliver(bytes) {
    let raw, message;
    try { raw = decoder.decode(bytes); }
    catch { error('invalid-utf8'); return; }
    try { message = JSON.parse(raw); }
    catch { error('invalid-json'); return; }
    try { onFrame({direction, raw, message, bytes: bytes.length}); }
    catch { error('frame-capture'); }
  }
  return {
    push(bytes) {
      if (!bytes.length) return;
      if (ended) { error('bytes-after-end'); return; }
      let start = 0;
      while (start < bytes.length) {
        const newline = bytes.indexOf(10, start);
        const end = newline === -1 ? bytes.length : newline;
        const size = end - start;
        if (dropping) {
          if (newline !== -1) dropping = false;
        } else if (length + size > limit) {
          length = 0;
          dropping = newline === -1;
          error('frame-limit', {limit});
        } else if (newline !== -1) {
          if (length) {
            append(bytes.subarray(start, end));
            const frame = buffer.subarray(0, length);
            length = 0;
            deliver(frame);
          } else {
            deliver(bytes.subarray(start, end));
          }
        } else if (size) {
          append(bytes.subarray(start, end));
        }
        start = newline === -1 ? bytes.length : newline + 1;
      }
    },
    finish() {
      if (ended) return;
      ended = true;
      if (length) error('unterminated-frame', {bytes: length});
      buffer = Buffer.alloc(0);
      length = 0;
      dropping = false;
    },
  };
}

function chunkBytes(chunk, encoding) {
  if (Buffer.isBuffer(chunk)) return chunk;
  if (ArrayBuffer.isView(chunk)) return Buffer.from(chunk.buffer, chunk.byteOffset, chunk.byteLength);
  return Buffer.from(chunk, encoding);
}

// Exported only for framing/passivity edge tests using ordinary Node streams, not an MCP fixture.
export function observeStdioFrames({stdin, stdout, onFrame, onError, maxFrameBytes = FRAME_LIMIT}) {
  const hooks = [];
  let disposed = false;
  const report = error => { try { onError(error); } catch { /* Observation cannot replace a native error. */ } };
  const guard = (direction, action) => {
    try { action(); }
    catch { report({code: 'stdio-capture', direction}); }
  };
  const input = lineFramer('stdin', onFrame, report, maxFrameBytes);
  const output = lineFramer('stdout', onFrame, report, maxFrameBytes);
  const captureInput = args => {
    const chunk = args[0];
    if (chunk === undefined || chunk === null || typeof chunk === 'function') return;
    const encoding = typeof args[1] === 'string' && args[1] ? args[1] : stdin._writableState.defaultEncoding;
    input.push(chunkBytes(chunk, encoding));
  };
  try {
    for (const key of ['write', 'end']) hooks.push(replaceMethod(stdin, key, (original, receiver, args) => {
      // A native throw escapes unchanged; a false return is still a real backpressured write.
      const result = Reflect.apply(original, receiver, args);
      if (receiver === stdin) guard('stdin', () => captureInput(args));
      return result;
    }));
    hooks.push(replaceMethod(stdin, 'emit', (original, receiver, args) => {
      if (receiver === stdin && (args[0] === 'finish' || args[0] === 'close')) guard('stdin', () => input.finish());
      return Reflect.apply(original, receiver, args);
    }));
    hooks.push(replaceMethod(stdout, 'emit', (original, receiver, args) => {
      if (receiver === stdout) guard('stdout', () => {
        if (args[0] === 'data') {
          // The installed SDK receives Buffers. A prior text decoder would lose original byte evidence.
          if (typeof args[1] === 'string') report({code: 'encoded-stdout', direction: 'stdout'});
          else output.push(chunkBytes(args[1]));
        } else if (args[0] === 'end' || args[0] === 'close') output.finish();
      });
      // No data/readable listener, resume(), read(), pipe() or replacement chunk is introduced.
      return Reflect.apply(original, receiver, args);
    }));
  } catch {
    report({code: 'stdio-hook-install'});
    for (const undo of hooks.reverse()) guard('lifecycle', undo);
    hooks.length = 0;
  }
  return {
    dispose() {
      if (disposed) return;
      disposed = true;
      guard('stdin', () => input.finish());
      guard('stdout', () => output.finish());
      for (const undo of hooks.reverse()) guard('lifecycle', undo);
    },
  };
}

/** Install before resolveAgent; output is the parent-owned 0700 witness directory. */
export function installMcpWireCapture({runtime, output, generation}) {
  const counts = {spawns: 0, frames: 0, requests: 0, responses: 0, notifications: 0};
  const processes = [], images = [], captureErrors = [], cleanups = [];
  let captureErrorCount = 0, active = true, installed = false;
  let identity = null, journal = null, fd = null, journalBytes = 0, journalRecords = 0, journalStopped = false;
  const row = (kind, data) => ({kind, at: Date.now(), generation, pid: process.pid, ...data});
  function error(code, data = {}, persist = true) {
    captureErrorCount++;
    const entry = row('capture-error', {code, ...data});
    if (captureErrors.length < ERROR_LIMIT) captureErrors.push(entry);
    if (persist) record(entry);
  }
  function record(entry) {
    if (fd === null || journalStopped) return false;
    try {
      const bytes = Buffer.from(JSON.stringify(entry) + '\n');
      if (journalRecords >= RECORD_LIMIT || journalBytes + bytes.length > JOURNAL_LIMIT) {
        journalStopped = true;
        error('journal-limit', {}, false);
        return false;
      }
      let offset = 0;
      while (offset < bytes.length) {
        const written = writeSync(fd, bytes, offset, bytes.length - offset);
        if (!written) throw new Error('zero-byte journal write');
        offset += written;
      }
      journalRecords++;
      journalBytes += bytes.length;
      return true;
    } catch {
      journalStopped = true;
      error('journal-write', {}, false);
      return false;
    }
  }
  const guard = (code, data, action) => { try { action(); } catch { error(code, data); } };

  function extractImages(entry, request) {
    const content = entry.message.result?.content;
    if (entry.direction !== 'stdout' || !Array.isArray(content)) return;
    for (let index = 0; index < content.length; index++) {
      const image = content[index];
      if (image?.type !== 'image' || image.mimeType !== 'image/png') continue;
      if (images.length >= IMAGE_LIMIT) { error('image-limit', {pid: entry.pid}); return; }
      guard('image-capture', {pid: entry.pid, responseId: entry.message.id}, () => {
        if (typeof image.data !== 'string') throw new Error('non-string PNG');
        const bytes = Buffer.from(image.data, 'base64');
        if (bytes.toString('base64') !== image.data || !bytes.subarray(0, 8).equals(PNG_SIGNATURE)) {
          throw new Error('invalid PNG encoding');
        }
        const file = 'mcp-image-' + generation + '-' + (images.length + 1) + '.png';
        const path = join(output, file);
        writeFileSync(path, bytes, {flag: 'wx', mode: 0o600});
        const metadata = {pid: entry.pid, generation, responseId: entry.message.id,
          responseSequence: entry.sequence, requestSequence: request?.sequence ?? null, contentIndex: index,
          file, path, bytes: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex')};
        images.push(metadata);
        record(row('image', metadata));
      });
    }
  }

  function observeChild(child, command, argv) {
    counts.spawns++;
    if (processes.length >= PROCESS_LIMIT) { error('process-limit', {pid: child.pid ?? null}); return; }
    const state = {pid: child.pid ?? null, parentPid: process.pid, command, argv: argv.slice(),
      spawnfile: child.spawnfile, spawnargs: child.spawnargs.slice(), spawned: false, exit: null, close: null};
    processes.push(state);
    record(row('spawn', {...state, identity}));
    const pending = {stdin: new Map(), stdout: new Map()};
    const stdio = observeStdioFrames({stdin: child.stdin, stdout: child.stdout,
      onError: details => error(details.code, {pid: state.pid, ...details}),
      onFrame(frame) {
        if (journalStopped) return;
        const {message, direction} = frame;
        const object = message !== null && typeof message === 'object' && !Array.isArray(message);
        const hasId = object && Object.hasOwn(message, 'id');
        let type = 'invalid', request;
        if (object && message.jsonrpc === '2.0') {
          if (typeof message.method === 'string') type = hasId ? 'request' : 'notification';
          else if (hasId && (Object.hasOwn(message, 'result') || Object.hasOwn(message, 'error'))) type = 'response';
        }
        const entry = row('frame', {pid: state.pid, sequence: ++counts.frames, type, ...frame});
        if (hasId) entry.id = message.id;
        if (type === 'request' || type === 'notification') entry.method = message.method;
        if (type === 'request') {
          counts.requests++;
          const requests = pending[direction];
          if (requests.has(message.id)) error('duplicate-request-id', {pid: state.pid, direction});
          if (requests.size >= PENDING_LIMIT) error('pending-request-limit', {pid: state.pid, direction});
          else requests.set(message.id, {sequence: entry.sequence, method: message.method});
        } else if (type === 'notification') counts.notifications++;
        else if (type === 'response') {
          counts.responses++;
          const requests = pending[direction === 'stdout' ? 'stdin' : 'stdout'];
          request = requests.get(message.id);
          if (request) {
            entry.requestSequence = request.sequence;
            entry.method = request.method;
            requests.delete(message.id);
          } else error('unmatched-response', {pid: state.pid, direction});
        } else error('invalid-json-rpc', {pid: state.pid, direction});
        if (record(entry) && type === 'response') extractImages(entry, request);
      },
    });
    cleanups.push(() => stdio.dispose());
    cleanups.push(replaceMethod(child, 'emit', (original, receiver, args) => {
      if (receiver === child) guard('process-event-capture', {pid: state.pid}, () => {
        const event = args[0];
        if (event === 'spawn') {
          state.pid = child.pid ?? null;
          state.spawned = true;
          record(row('spawned', {pid: state.pid}));
        } else if (event === 'exit' || event === 'close') {
          state[event] = {code: args[1], signal: args[2] ?? null};
          record(row(event, {pid: state.pid, ...state[event]}));
          if (event === 'close') stdio.dispose();
        } else if (event === 'error') {
          const code = typeof args[1]?.code === 'string' && /^[A-Z0-9_]{1,64}$/.test(args[1].code) ? args[1].code : null;
          record(row('process-error', {pid: state.pid, code}));
        }
      });
      // In particular, EventEmitter's unhandled-error throw is not swallowed by the capture guard.
      return Reflect.apply(original, receiver, args);
    }));
  }

  const control = {
    snapshot() {
      return structuredClone({generation, active, installed, identity, journal, journalBytes, journalRecords,
        ...counts, pids: processes.map(child => child.pid).filter(pid => pid !== null), processes,
        captureErrorCount, captureErrors, images});
    },
    dispose() {
      if (!active) return;
      active = false;
      for (const cleanup of cleanups.reverse()) guard('hook-dispose', {}, cleanup);
      record(row('disposed', {spawns: counts.spawns, captureErrorCount}));
      if (fd !== null) {
        try { closeSync(fd); }
        catch { error('journal-close', {}, false); }
        fd = null;
      }
    },
  };
  guard('capture-install', {}, () => {
    if (!/^[A-Za-z0-9_-]{1,96}$/.test(String(generation))) throw new Error('unsafe generation');
    journal = join(output, 'mcp-wire-' + generation + '.jsonl');
    fd = openSync(journal, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
    const requireInstalled = createRequire(join(runtime, 'package.json'));
    const provider = requireInstalled.resolve('@deepseek-ai/dsh-experimental-browser-use-playwright-mcp');
    const requireProvider = createRequire(provider);
    const packagePath = requireProvider.resolve('@playwright/mcp/package.json');
    const manifest = JSON.parse(readFileSync(packagePath, 'utf8'));
    if (manifest.name !== '@playwright/mcp') throw new Error('unexpected CLI package');
    const cli = join(dirname(packagePath), 'cli.js');
    const runtimeRoot = realpathSync(runtime);
    const runtimeManifest = JSON.parse(readFileSync(join(runtimeRoot, 'gxde-host-runtime.json'), 'utf8'));
    const browserExecutable = runtimeManifest.browserExecutable === null ? null
      : realpathSync(join(runtimeRoot, runtimeManifest.browserExecutable));
    identity = {runtime: runtimeRoot, provider, packagePath, packageName: manifest.name,
      packageVersion: manifest.version, cli, cliRealpath: realpathSync(cli), node: process.execPath,
      nodeRealpath: realpathSync(process.execPath), nodeVersion: process.version, browserExecutable};
    // Installed stdio.mjs imports cross-spawn; its index.js calls require('child_process').spawn.
    // Hook that shared CJS property, not an ESM namespace or the cached cross-spawn export.
    const childProcess = requireInstalled('node:child_process');
    cleanups.push(replaceMethod(childProcess, 'spawn', (original, receiver, args) => {
      const child = Reflect.apply(original, receiver, args);
      guard('spawn-capture', {}, () => {
        const [command, argv, options] = args;
        if (command !== process.execPath || !Array.isArray(argv) ||
          (argv[0] !== identity.cli && argv[0] !== identity.cliRealpath)) return;
        // The same CLI also accepts authentication flags. Do not copy argv or observe its streams
        // unless this is exactly the native provider's controlled, managed, headless launch.
        if (!isControlledMcpLaunch(argv, options, identity.browserExecutable) || child.spawnfile !== command ||
          child.spawnargs.length !== argv.length + 1 || child.spawnargs[0] !== command ||
          !argv.every((arg, index) => child.spawnargs[index + 1] === arg)) {
          error('uncontrolled-cli-launch');
          return;
        }
        observeChild(child, command, argv);
      });
      return child;
    }));
    installed = true;
    record(row('installed', {identity, frameLimit: FRAME_LIMIT, journalLimit: JOURNAL_LIMIT}));
  });
  return control;
}

// Called only after matching the installed Node/CLI identity. Kept pure for disclosure edge tests.
export function isControlledMcpLaunch(argv, options, browserExecutable) {
  return typeof browserExecutable === 'string' && browserExecutable.length > 0 &&
    argv.length === 7 && argv[1] === '--browser' && argv[2] === 'chromium' &&
    argv[3] === '--isolated' && argv[4] === '--headless' &&
    argv[5] === '--executable-path' && argv[6] === browserExecutable &&
    options?.shell === false && options.argv0 === undefined;
}
