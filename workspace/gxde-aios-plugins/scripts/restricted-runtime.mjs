import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, open, readFile, readdir, readlink, realpath, stat, statfs } from 'node:fs/promises';
import http from 'node:http';
import https from 'node:https';
import { isIP } from 'node:net';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

// This codec is shared only with the fixed, statically linked restricted-worker.c.
const TEXT_MAX = 65_536;
const NAME_MAX = 128;
const FRAME_MAX = 17 + 2 * NAME_MAX + 2 * TEXT_MAX;
const TYPE = { READY: 1, PROBE: 2, PROBED: 3, COMMAND: 4, EFFECT: 5, RESULT: 6, DONE: 7 };
const OP = { text: 0, read: 1, write: 2, get: 3 };
const ROOT = fileURLToPath(new URL('..', import.meta.url));
const WORKER = fileURLToPath(new URL('./gxde-restricted-worker', import.meta.url));
const FLOCK = '/usr/bin/flock';
// Node otherwise copies ambient coverage settings even into an explicit env:{}.
const CHILD_ENV = Object.freeze({ __proto__: null, NODE_V8_COVERAGE: undefined });
const NOFOLLOW = constants.O_NOFOLLOW | constants.O_NONBLOCK;
const PATH_ONLY = 0x200000 | constants.O_NOFOLLOW; // Linux O_PATH: inspect without opening a device/FIFO for I/O.
const MOUNTINFO_MAX = 1_048_576;
const MOUNT_COUNT_MAX = 4096;
const METADATA_CHUNK = 16_384;
const FILE_ANCHORS = ['/tmp', '/dev/shm'];
const TMPFS_MAGIC = 0x01021994n;
const BOOT_ID_PATTERN = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const EMPTY = Buffer.alloc(0);
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const messages = {
  F107_DENIED: 'The restricted operation is not permitted.',
  F107_BACKEND: 'The file storage or its required lock is unavailable, not admitted, or no longer matches its binding.',
  F107_REVOKED: 'The restricted invocation is no longer authorized.',
  F107_ISOLATION: 'The required restricted worker isolation is unavailable or failed.',
  F107_CONFLICT: 'The restricted command conflicts with an existing registration.',
  F107_IDENTITY: 'The restricted package identity does not match.',
};
const systemRoots = ['/proc', '/sys', '/dev', '/etc', '/usr', '/bin', '/sbin', '/lib', '/lib64', '/boot', '/run',
  '/var/lib', '/var/spool', '/var/log', '/var/cache', '/var/run'];

function failure(code = 'F107_DENIED') {
  const error = new Error(`${code}: ${messages[code]}`);
  error.code = code;
  return error;
}

function safeError(error, fallback = 'F107_DENIED') {
  const code = typeof error?.code === 'string' ? error.code : /^F107_[A-Z]+\b/.exec(error?.message ?? '')?.[0];
  return failure(Object.hasOwn(messages, code) ? code : fallback);
}

function check(signal) {
  if (signal?.aborted) throw safeError(signal.reason, 'F107_REVOKED');
}

function invocation(signal) {
  const controller = new AbortController();
  const cancel = () => controller.abort(safeError(signal.reason, 'F107_REVOKED'));
  if (signal?.aborted) cancel();
  else signal?.addEventListener('abort', cancel, { once: true });
  const timer = setTimeout(() => controller.abort(failure('F107_ISOLATION')), 10_000);
  return {
    signal: controller.signal,
    dispose() { clearTimeout(timer); signal?.removeEventListener('abort', cancel); },
  };
}

function exactKeys(value, keys) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
}

function bytes(value) {
  if (typeof value !== 'string' || value.length > TEXT_MAX) throw failure();
  const buffer = Buffer.from(value, 'utf8');
  if (buffer.length > TEXT_MAX || utf8.decode(buffer) !== value) throw failure();
  return buffer;
}

function name(value) {
  return typeof value === 'string' && value.length <= NAME_MAX && /^[a-z][a-z0-9_-]*$/.test(value);
}

function commandRecord(command, rawInput) {
  if (!command || !Object.hasOwn(OP, command.op) || !name(command.name)
    || !exactKeys(command, ['name', 'op', command.op === 'text' ? 'value' : 'resource'])) throw failure();
  const record = { op: command.op, name: Buffer.from(command.name), input: bytes(rawInput) };
  if (command.op === 'text') Object.assign(record, { resource: undefined, value: bytes(command.value) });
  else {
    if (!name(command.resource)) throw failure();
    Object.assign(record, { resource: command.resource, value: EMPTY });
  }
  return record;
}

function fields(prefix, values) {
  const length = 1 + values.reduce((total, value) => total + 4 + value.length, 0);
  if (length > FRAME_MAX) throw failure('F107_ISOLATION');
  const result = Buffer.allocUnsafe(length);
  result[0] = prefix;
  let offset = 1;
  for (const value of values) {
    result.writeUInt32BE(value.length, offset);
    offset += 4;
    value.copy(result, offset);
    offset += value.length;
  }
  return result;
}

class Codec {
  constructor(stream) {
    this.iterator = stream[Symbol.asyncIterator]();
    this.pending = EMPTY;
    this.total = 0;
  }

  async take(size) {
    if (this.pending.length >= size) {
      const result = this.pending.subarray(0, size);
      this.pending = this.pending.subarray(size);
      return result;
    }
    const result = Buffer.allocUnsafe(size);
    let offset = 0;
    while (offset < size) {
      if (!this.pending.length) {
        const next = await this.iterator.next();
        if (next.done) throw failure('F107_ISOLATION');
        this.total += next.value.length;
        if (this.total > 3 * (FRAME_MAX + 12)) throw failure('F107_ISOLATION');
        this.pending = next.value;
      }
      const length = Math.min(size - offset, this.pending.length);
      this.pending.copy(result, offset, 0, length);
      this.pending = this.pending.subarray(length);
      offset += length;
    }
    return result;
  }

  async receive(type) {
    const header = await this.take(12);
    const size = header.readUInt32BE(8);
    if (header.toString('ascii', 0, 4) !== 'GXDE' || header[4] !== 1 || header[5] !== type
      || header[6] || header[7] || size > FRAME_MAX) throw failure('F107_ISOLATION');
    return this.take(size);
  }

  async end() {
    if (this.pending.length || !(await this.iterator.next()).done) throw failure('F107_ISOLATION');
  }
}

function sameFile(a, b) {
  return a.dev === b.dev && a.ino === b.ino;
}

function trustedFile(status, executable = false) {
  return status.isFile() && status.nlink === 1n && !(status.mode & 0o022n)
    && (status.uid === 0n || status.uid === BigInt(process.getuid()))
    && (!executable || (status.mode & 0o111n) !== 0n);
}

async function readAt(handle, length, position = 0) {
  const buffer = Buffer.allocUnsafe(length);
  const { bytesRead } = await handle.read(buffer, 0, length, position);
  if (bytesRead !== length) throw failure('F107_ISOLATION');
  return buffer;
}

async function verifyWorkerImage(worker, signal) {
  const { handle, pinned, digest } = worker;
  const hash = createHash('sha256'), buffer = Buffer.allocUnsafe(TEXT_MAX);
  for (let position = 0; position < Number(pinned.size);) {
    check(signal);
    const { bytesRead } = await handle.read(buffer, 0, Math.min(buffer.length, Number(pinned.size) - position), position);
    if (!bytesRead) throw failure('F107_ISOLATION');
    hash.update(buffer.subarray(0, bytesRead));
    position += bytesRead;
  }
  const current = await handle.stat({ bigint: true });
  if (hash.digest('hex') !== digest || !sameFile(current, pinned) || !trustedFile(current, true)
    || current.size !== pinned.size || current.ctimeNs !== pinned.ctimeNs) throw failure('F107_ISOLATION');
  check(signal);
}

async function trustedWorker(signal) {
  if (process.platform !== 'linux' || !['x64', 'arm64'].includes(process.arch)
    || process.getuid() === 0 || process.getgid() === 0
    || process.geteuid() !== process.getuid() || process.getegid() !== process.getgid()) throw failure('F107_ISOLATION');
  let handle;
  try {
    check(signal);
    const path = await realpath(WORKER);
    if (path !== WORKER || !trustedFile(await lstat(path, { bigint: true }), true)) throw failure('F107_ISOLATION');
    handle = await open(path, constants.O_RDONLY | NOFOLLOW);
    const pinned = await handle.stat({ bigint: true });
    if (!trustedFile(pinned, true) || pinned.mode & 0o6000n || pinned.size < 64n || pinned.size > 8n * 1024n * 1024n) throw failure('F107_ISOLATION');
    const header = await readAt(handle, 64);
    if (!header.subarray(0, 7).equals(Buffer.from([0x7f, 0x45, 0x4c, 0x46, 2, 1, 1]))
      || header.readUInt16LE(16) !== 2 || header.readUInt16LE(18) !== (process.arch === 'x64' ? 62 : 183)
      || header.readUInt16LE(54) !== 56) throw failure('F107_ISOLATION');
    const count = header.readUInt16LE(56), offset = header.readBigUInt64LE(32);
    if (!count || count > 128 || offset < 64n || offset + BigInt(count * 56) > pinned.size) throw failure('F107_ISOLATION');
    const programs = await readAt(handle, count * 56, Number(offset));
    for (let index = 0; index < count; index++) {
      const type = programs.readUInt32LE(index * 56);
      if (type === 2 || type === 3) throw failure('F107_ISOLATION'); // No dynamic segment or interpreter.
    }
    let manifestHandle, digest;
    try {
      const manifestPath = join(ROOT, 'gxde-host-runtime.json');
      const named = await lstat(manifestPath, { bigint: true });
      if (!trustedFile(named) || await realpath(manifestPath) !== manifestPath) throw failure('F107_ISOLATION');
      manifestHandle = await open(manifestPath, constants.O_RDONLY | NOFOLLOW);
      const status = await manifestHandle.stat({ bigint: true });
      if (!sameFile(named, status) || !trustedFile(status) || !status.size || status.size > 1024n * 1024n) throw failure('F107_ISOLATION');
      const manifest = JSON.parse((await readAt(manifestHandle, Number(status.size))).toString('utf8'));
      const after = await manifestHandle.stat({ bigint: true });
      const entry = manifest.restrictedCommands;
      if (after.size !== status.size || after.ctimeNs !== status.ctimeNs
        || !sameFile(after, await lstat(manifestPath, { bigint: true }))
        || manifest.schemaVersion !== 1 || manifest.platform !== 'linux' || manifest.arch !== process.arch
        || !exactKeys(entry, ['format', 'worker', 'workerSha256'])
        || entry.format !== 'gxde.restricted-command.v1' || entry.worker !== 'scripts/gxde-restricted-worker'
        || typeof entry.workerSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(entry.workerSha256)) throw failure('F107_ISOLATION');
      digest = entry.workerSha256;
    } finally { await manifestHandle?.close(); }
    const worker = { handle, pinned, digest };
    await verifyWorkerImage(worker, signal);
    return worker;
  } catch (error) {
    await handle?.close();
    throw safeError(signal?.aborted ? signal.reason : error, 'F107_ISOLATION');
  }
}

async function isolationProof(child, worker, signal) {
  if (!Number.isSafeInteger(child.pid) || child.pid <= 1 || child.pid === process.pid) throw failure('F107_ISOLATION');
  const base = `/proc/${child.pid}`;
  const parent = await readFile('/proc/self/status', 'utf8');
  const status = await readFile(`${base}/status`, 'utf8');
  const field = (text, key) => new RegExp(`^${key}:[ \\t]*(.*)$`, 'm').exec(text)?.[1].trim();
  const sameIds = (text, key, id) => {
    const ids = field(text, key)?.split(/\s+/);
    return ids?.length === 4 && ids.every(value => value === String(id));
  };
  const filterCount = text => {
    const value = field(text, 'Seccomp_filters');
    return /^(0|[1-9][0-9]*)$/.test(value ?? '') ? Number(value) : NaN;
  };
  const uid = process.getuid(), gid = process.getgid();
  const parentFilters = filterCount(parent), childFilters = filterCount(status);
  if (!uid || !gid || process.geteuid() !== uid || process.getegid() !== gid
    || ![parent, status].every(text => sameIds(text, 'Uid', uid) && sameIds(text, 'Gid', gid))
    || field(status, 'PPid') !== String(process.pid) || field(status, 'NoNewPrivs') !== '1' || field(status, 'Seccomp') !== '2'
    || !Number.isSafeInteger(parentFilters) || !Number.isSafeInteger(childFilters) || childFilters < parentFilters + 1
    || !['CapInh', 'CapPrm', 'CapEff', 'CapAmb'].every(key => /^0+$/.test(field(status, key) ?? ''))) throw failure('F107_ISOLATION');
  const executable = await stat(`${base}/exe`, { bigint: true });
  if (!sameFile(executable, worker.pinned) || executable.size !== worker.pinned.size
    || executable.ctimeNs !== worker.pinned.ctimeNs) throw failure('F107_ISOLATION');
  const descriptors = await readdir(`${base}/fd`);
  if (descriptors.sort().join(',') !== '0,1,2') throw failure('F107_ISOLATION');
  const streams = [child.stdin, child.stdout, child.stderr], seen = new Set();
  for (let fd = 0; fd <= 2; fd++) {
    // Node's explicit pipe stdio uses either pipes or AF_UNIX stream sockets.
    // Pin the comparison to the actual corresponding parent stream descriptor.
    const parentFd = streams[fd]?._handle?.fd;
    if (!Number.isSafeInteger(parentFd) || parentFd < 0) throw failure('F107_ISOLATION');
    const local = await stat(`/proc/self/fd/${parentFd}`, { bigint: true });
    const remote = await stat(`${base}/fd/${fd}`, { bigint: true });
    if (!((local.isFIFO() && remote.isFIFO() && sameFile(local, remote))
      || (local.isSocket() && remote.isSocket() && !sameFile(local, remote)))) throw failure('F107_ISOLATION');
    const identity = `${remote.dev}:${remote.ino}`;
    if (seen.has(identity)) throw failure('F107_ISOLATION');
    seen.add(identity);
  }
  // Recheck the pinned image after exec, before disclosing any command data.
  await verifyWorkerImage(worker, signal);
}

async function jail(mode, signal) {
  const worker = await trustedWorker(signal);
  let child, closed, exited = false;
  const stop = () => {
    if (!child) return;
    child.stdin?.destroy();
    child.stdout?.resume();
    child.stderr?.resume();
    if (!exited) child.kill('SIGKILL');
  };
  try {
    check(signal);
    // exec the attested open inode, never a second pathname lookup or PATH search.
    // The fixed static helper closes fd 3 before installing its mandatory filter.
    child = spawn('/proc/self/fd/3', [mode], {
      cwd: '/', env: CHILD_ENV, stdio: ['pipe', 'pipe', 'pipe', worker.handle.fd],
    });
    let spawnError;
    closed = new Promise(resolveClose => {
      child.once('error', error => { spawnError = error; });
      child.once('exit', () => { exited = true; });
      child.once('close', (code, exitSignal) => { exited = true; resolveClose({ code, exitSignal, spawnError }); });
    });
    child.stdin.on('error', () => {});
    let stderrBytes = 0;
    child.stderr.on('data', chunk => { stderrBytes += chunk.length; stop(); });
    child.stderr.on('error', stop);
    signal.addEventListener('abort', stop, { once: true });
    if (signal.aborted) stop();
    const codec = new Codec(child.stdout);
    const ready = await codec.receive(TYPE.READY);
    check(signal);
    if (ready.length || stderrBytes) throw failure('F107_ISOLATION');
    await isolationProof(child, worker, signal);
    check(signal);
    return {
      async send(type, payload = EMPTY) {
        check(signal);
        const header = Buffer.alloc(12);
        header.write('GXDE', 0, 'ascii'); header[4] = 1; header[5] = type; header.writeUInt32BE(payload.length, 8);
        // A probe has no payload. A second zero-byte write can lose its callback when the
        // worker exits immediately after consuming the header. Await only the actual data write.
        await new Promise((done, reject) => {
          const written = error => error ? reject(failure('F107_ISOLATION')) : done();
          if (payload.length === 0) child.stdin.write(header, written);
          else {
            child.stdin.write(header, error => { if (error) reject(failure('F107_ISOLATION')); });
            child.stdin.write(payload, written);
          }
        });
        check(signal);
      },
      async receive(type) { const payload = await codec.receive(type); check(signal); return payload; },
      async finish() {
        child.stdin.end();
        await codec.end();
        const status = await closed;
        check(signal);
        if (status.spawnError || status.code !== 0 || status.exitSignal || stderrBytes) throw failure('F107_ISOLATION');
      },
      async close() {
        signal.removeEventListener('abort', stop);
        stop();
        await closed; // Node reaps this direct child and drains its streams.
        await worker.handle.close();
      },
    };
  } catch (error) {
    signal.removeEventListener('abort', stop);
    stop();
    await closed;
    await worker.handle.close();
    throw safeError(signal.aborted ? signal.reason : error, 'F107_ISOLATION');
  }
}

function inside(path, root) { return path === root || path.startsWith(root.endsWith(sep) ? root : root + sep); }
function absolutePath(path) { return typeof path === 'string' && path.length <= 4096 && !path.includes('\0') && isAbsolute(path) && resolve(path) === path; }

async function kernelText(path, limit, signal) {
  let handle;
  try {
    check(signal);
    handle = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW);
    const chunks = [];
    let length = 0;
    for (;;) {
      check(signal);
      const chunk = Buffer.allocUnsafe(Math.min(METADATA_CHUNK, limit + 1 - length));
      const { bytesRead } = await handle.read(chunk, 0, chunk.length, null);
      check(signal);
      if (!bytesRead) break;
      length += bytesRead;
      if (length > limit) throw failure('F107_BACKEND');
      chunks.push(chunk.subarray(0, bytesRead));
    }
    return utf8.decode(chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, length));
  } catch (error) { throw safeError(signal?.aborted ? signal.reason : error, 'F107_BACKEND'); }
  finally { await handle?.close(); }
}

function parseMounts(text) {
  const lines = text.trimEnd().split('\n');
  if (lines.length > MOUNT_COUNT_MAX) throw failure('F107_BACKEND');
  const decode = value => value.replace(/\\(040|011|012|134)/g, (_match, octal) => String.fromCharCode(parseInt(octal, 8)));
  const mounts = [], ids = new Set(), devices = new Map();
  for (const line of lines) {
    const parts = line.split(' '), separator = parts.indexOf('-');
    if (separator < 6 || parts.length !== separator + 4 || !/^[1-9][0-9]{0,19}$/.test(parts[0])
      || !/^[0-9]+$/.test(parts[1]) || !/^[0-9]+:[0-9]+$/.test(parts[2]) || ids.has(parts[0])) throw failure('F107_BACKEND');
    const mount = { id: parts[0], parent: parts[1], device: parts[2], root: decode(parts[3]), point: decode(parts[4]),
      options: parts[5], propagation: parts.slice(6, separator), type: parts[separator + 1],
      source: parts[separator + 2], superOptions: parts[separator + 3] };
    if (!absolutePath(mount.root) || !absolutePath(mount.point)) throw failure('F107_BACKEND');
    ids.add(mount.id);
    devices.set(mount.device, (devices.get(mount.device) ?? 0) + 1);
    mounts.push(mount);
  }
  return { mounts, devices };
}

async function mountView(path, signal) {
  try {
    // Only these literal system anchors may be resolved during trusted startup.
    // A package/user path never chooses an arbitrary mountpoint to look up.
    const anchor = FILE_ANCHORS.find(value => inside(path, value));
    if (!anchor) throw failure('F107_BACKEND');
    const namespace = await stat('/proc/self/ns/mnt', { bigint: true });
    const bootId = (await kernelText('/proc/sys/kernel/random/boot_id', 64, signal)).trim();
    if (!BOOT_ID_PATTERN.test(bootId)) throw failure('F107_BACKEND');
    const text = await kernelText('/proc/self/mountinfo', MOUNTINFO_MAX, signal);
    if (!sameFile(namespace, await stat('/proc/self/ns/mnt', { bigint: true }))) throw failure('F107_BACKEND');
    const { mounts, devices } = parseMounts(text);
    const anchors = mounts.filter(mount => mount.point === anchor);
    if (anchors.length !== 1) throw failure('F107_BACKEND');
    const mount = anchors[0];
    if (mount.type !== 'tmpfs' || mount.root !== '/' || devices.get(mount.device) !== 1
      || mounts.some(other => other.point !== anchor && inside(other.point, anchor) && inside(path, other.point))) throw failure('F107_BACKEND');
    // Bind identity includes namespace and mount metadata, not only a type name.
    // No descendant mount transition (even to another tmpfs) is admitted.
    const signature = JSON.stringify([bootId, namespace.dev.toString(), namespace.ino.toString(), mount]);
    check(signal);
    return { anchor, mount, bootId, signature };
  } catch (error) { throw safeError(signal?.aborted ? signal.reason : error, 'F107_BACKEND'); }
}


async function unchangedMounts(path, view, signal) {
  if ((await mountView(path, signal)).signature !== view.signature) throw failure('F107_BACKEND');
}

async function nativeStatus(handle, mount, signal) {
  try {
    // fdinfo does not ask a target filesystem daemon for attributes. Match its
    // live mount ID to admitted kernel evidence before fstat/statfs on that fd.
    const info = await kernelText(`/proc/self/fdinfo/${handle.fd}`, 4096, signal);
    if (/^mnt_id:[ \t]*([1-9][0-9]*)$/m.exec(info)?.[1] !== mount.id) throw failure('F107_BACKEND');
    const status = await handle.stat({ bigint: true });
    // Never follow an O_PATH symlink indirectly through /proc during statfs.
    if (!status.isDirectory() && !status.isFile()) throw failure();
    const major = ((status.dev >> 8n) & 0xfffn) | ((status.dev >> 32n) & 0xfffff000n);
    const minor = (status.dev & 0xffn) | ((status.dev >> 12n) & 0xffffff00n);
    if (`${major}:${minor}` !== mount.device
      || (await statfs(`/proc/self/fd/${handle.fd}`, { bigint: true })).type !== TMPFS_MAGIC) throw failure('F107_BACKEND');
    check(signal);
    return status;
  } catch (error) { throw safeError(signal?.aborted ? signal.reason : error, 'F107_BACKEND'); }
}

async function pinFile(path, signal, binding) {
  const view = await mountView(path, signal);
  if (binding && (binding.bootId !== view.bootId || binding.mountId !== view.mount.id)) throw failure('F107_BACKEND');
  const parts = path.slice(view.anchor.length + 1).split('/');
  if (parts.length < 2) throw failure();
  let directory, candidate, privateRoot;
  try {
    try {
      check(signal);
      directory = await open(view.anchor, PATH_ONLY | constants.O_DIRECTORY);
      await unchangedMounts(path, view, signal);
      if (!(await nativeStatus(directory, view.mount, signal)).isDirectory()
        || await readlink(`/proc/self/fd/${directory.fd}`) !== view.anchor) throw failure('F107_BACKEND');
    } catch (error) { throw safeError(signal?.aborted ? signal.reason : error, 'F107_BACKEND'); }
    for (let index = 0; index < parts.length; index++) {
      await unchangedMounts(path, view, signal);
      // Only descendants of the verified literal anchor are user-selected.
      // Each lookup is relative to a pinned directory and never follows links.
      candidate = await open(`/proc/self/fd/${directory.fd}/${parts[index]}`, PATH_ONLY);
      await unchangedMounts(path, view, signal);
      const status = await nativeStatus(candidate, view.mount, signal);
      if (index === parts.length - 1) {
        fileStatus(status);
        if (await readlink(`/proc/self/fd/${candidate.fd}`) !== path
          || await readlink(`/proc/self/fd/${directory.fd}`) !== dirname(path)) throw failure();
        const handle = candidate, parent = directory, privateDirectory = privateRoot;
        candidate = directory = privateRoot = undefined;
        return { handle, parent, privateDirectory, privatePath: view.anchor + '/' + parts[0], view, status, name: parts[index],
          async close() {
            try { await handle.close(); }
            finally { try { await parent.close(); } finally { if (privateDirectory !== parent) await privateDirectory.close(); } }
          },
        };
      }
      if (!status.isDirectory() || status.uid !== BigInt(process.getuid())
        || (index === 0 && (status.mode & 0o7777n) !== 0o700n)) throw failure();
      if (index === 0) privateRoot = candidate;
      if (directory !== privateRoot) await directory.close();
      directory = candidate;
      candidate = undefined;
    }
    throw failure();
  } finally {
    try { await candidate?.close(); }
    finally {
      try { if (directory !== candidate) await directory?.close(); }
      finally { if (privateRoot !== candidate && privateRoot !== directory) await privateRoot?.close(); }
    }
  }
}

function protectedPaths(roots) {
  if (!Array.isArray(roots) || roots.length > 256 || !roots.every(absolutePath)) throw failure();
  // The owner manager supplies canonical boundaries. Resolving control-plane
  // storage here could itself enter a backend that file admission must refuse.
  return [...new Set([resolve(ROOT), ...roots])];
}

function filePolicy(path, roots) {
  // Hidden paths include shell profiles, credential stores and app configuration.
  if (!absolutePath(path) || path === '/' || path.split('/').some(part => part.startsWith('.'))) throw failure();
  // /dev/shm is the sole literal /dev exception, and still requires native-tmpfs
  // admission plus a private user-owned directory; no device effect is allowed.
  if (systemRoots.some(root => inside(path, root) && !(root === '/dev' && inside(path, '/dev/shm')))
    || roots.some(root => inside(path, root))) throw failure();
}

function fileStatus(status) {
  if (!status.isFile() || status.uid !== BigInt(process.getuid()) || status.nlink !== 1n
    || status.size < 0n || status.size > BigInt(TEXT_MAX) || status.mode & 0o6000n) throw failure();
}

async function inspectFile(handle, cap, pin, signal) {
  filePolicy(cap.path, protectedPaths(cap.protectedRoots));
  await unchangedMounts(cap.path, pin.view, signal);
  const mount = pin.view.mount;
  if (cap.bootId !== pin.view.bootId || cap.mountId !== mount.id) throw failure('F107_BACKEND');
  const status = await nativeStatus(handle, mount, signal);
  fileStatus(status);
  if (status.dev.toString() !== cap.dev || status.ino.toString() !== cap.ino || Number(status.uid) !== cap.uid) throw failure();
  const privateStatus = await nativeStatus(pin.privateDirectory, mount, signal);
  if (!privateStatus.isDirectory() || privateStatus.uid !== BigInt(process.getuid())
    || (privateStatus.mode & 0o7777n) !== 0o700n || await readlink(`/proc/self/fd/${pin.privateDirectory.fd}`) !== pin.privatePath) throw failure();
  if (await readlink(`/proc/self/fd/${handle.fd}`) !== cap.path
    || await readlink(`/proc/self/fd/${pin.parent.fd}`) !== dirname(cap.path)) throw failure();
  if (pin.parent !== pin.privateDirectory) {
    const parentStatus = await nativeStatus(pin.parent, mount, signal);
    if (!parentStatus.isDirectory() || parentStatus.uid !== BigInt(process.getuid())) throw failure();
  }
  let named;
  try {
    await unchangedMounts(cap.path, pin.view, signal);
    named = await open(`/proc/self/fd/${pin.parent.fd}/${pin.name}`, PATH_ONLY);
    await unchangedMounts(cap.path, pin.view, signal);
    const current = await nativeStatus(named, mount, signal);
    fileStatus(current);
    if (!sameFile(current, status) || await readlink(`/proc/self/fd/${named.fd}`) !== cap.path) throw failure();
  } finally { await named?.close(); }
  return status;
}

function urlDetails(target) {
  if (typeof target !== 'string' || target.length > 4096 || /[\u0000-\u0020\u007f\\#]/u.test(target)) throw failure();
  const match = /^(https?):\/\/(\[[0-9a-fA-F:.]+\]|[0-9.]+)(?::([0-9]{1,5}))?([/?].*)?$/.exec(target);
  if (!match) throw failure();
  const hostname = match[2].startsWith('[') ? match[2].slice(1, -1) : match[2];
  const family = isIP(hostname);
  if (!family || (match[3] && (Number(match[3]) < 1 || Number(match[3]) > 65535))) throw failure();
  const url = new URL(target);
  const path = match[4] ? (match[4].startsWith('?') ? '/' + match[4] : match[4]) : '/';
  if (url.username || url.password || url.hash || url.pathname + url.search !== path) throw failure();
  return { url: url.href, protocol: url.protocol, hostname: url.hostname.replace(/^\[|\]$/g, ''),
    port: url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80, path, family };
}

function capability(value, op) {
  if (op === 'get') {
    if (!exactKeys(value, ['kind', 'op', 'url']) || value.kind !== 'url' || value.op !== op || urlDetails(value.url).url !== value.url) throw failure();
  } else {
    if (!value || value.kind !== 'file' || value.op !== op) throw failure();
    if (!exactKeys(value, ['kind', 'op', 'path', 'dev', 'ino', 'uid', 'protectedRoots', 'bootId', 'mountId'])
      || !absolutePath(value.path) || typeof value.dev !== 'string' || !/^(0|[1-9][0-9]*)$/.test(value.dev)
      || typeof value.ino !== 'string' || !/^[1-9][0-9]*$/.test(value.ino)
      || !Number.isSafeInteger(value.uid) || value.uid < 0 || !Array.isArray(value.protectedRoots)
      || value.protectedRoots.length > 256 || !value.protectedRoots.every(absolutePath)
      || typeof value.bootId !== 'string' || !BOOT_ID_PATTERN.test(value.bootId)
      || typeof value.mountId !== 'string' || !/^[1-9][0-9]{0,19}$/.test(value.mountId)) throw failure('F107_BACKEND');
  }
  return value;
}

/** Prepare a persistable binding, not a directory grant or authority to choose a later target. */
export async function prepareGrant(op, target, { protectedRoots = [] } = {}) {
  let pin;
  try {
    if (process.platform !== 'linux' || !['read', 'write', 'get'].includes(op)) throw failure();
    if (op === 'get') return { kind: 'url', op, url: urlDetails(target).url };
    const roots = protectedPaths(protectedRoots);
    filePolicy(target, roots);
    pin = await pinFile(target);
    const status = pin.status;
    const cap = { kind: 'file', op, path: target, dev: status.dev.toString(), ino: status.ino.toString(), uid: Number(status.uid),
      protectedRoots: roots, bootId: pin.view.bootId, mountId: pin.view.mount.id };
    await inspectFile(pin.handle, cap, pin);
    return cap;
  } catch (error) { throw safeError(error); }
  finally { await pin?.close(); }
}

function authorizer(command, authorize, signal) {
  let binding;
  return () => {
    check(signal);
    if (typeof authorize !== 'function') throw failure();
    let value;
    try { value = authorize(command.op, command.resource); }
    catch (error) { throw safeError(error); }
    check(signal);
    if (command.op === 'text') {
      if (value?.then) throw failure(); // Authorization is deliberately synchronous.
      return undefined;
    }
    const current = capability(value, command.op);
    const identity = current.kind === 'file'
      ? JSON.stringify([current.op, current.path, current.dev, current.ino, current.uid, current.protectedRoots, current.bootId, current.mountId]) : current.url;
    if (binding !== undefined && binding !== identity) throw failure('F107_REVOKED');
    binding = identity;
    return current;
  };
}

async function lockImage(signal) {
  let handle;
  try {
    const namespace = await stat('/proc/self/ns/mnt', { bigint: true });
    const covering = text => parseMounts(text).mounts.filter(mount => inside(FLOCK, mount.point));
    const mounts = covering(await kernelText('/proc/self/mountinfo', MOUNTINFO_MAX, signal));
    if (!mounts.length || new Set(mounts.map(mount => mount.point)).size !== mounts.length) throw failure('F107_BACKEND');
    const mount = mounts.reduce((a, b) => a.point.length > b.point.length ? a : b);
    const readOnly = mounts.some(value => value.point === '/usr')
      && mounts.filter(value => inside(value.point, '/usr')).every(value => value.options.split(',').includes('ro'));
    let rootOwned = true;
    for (const path of ['/', '/usr', '/usr/bin']) {
      const status = await lstat(path, { bigint: true });
      if (!status.isDirectory() || status.mode & 0o022n || await realpath(path) !== path) throw failure('F107_BACKEND');
      rootOwned &&= status.uid === 0n;
    }
    const named = await lstat(FLOCK, { bigint: true });
    if (!named.isFile() || named.mode & 0o6022n || !(named.mode & 0o111n)
      || await realpath(FLOCK) !== FLOCK) throw failure('F107_BACKEND');
    // Trusted OS installations may hard-link utilities. Unlike user data and
    // the shipped worker, their authority comes from the immutable/root-owned
    // canonical system tree below, not from a single-link ownership test.
    // A read-only OS tree also works when a user namespace maps real root to
    // the invoking UID. A writable tree instead needs actual initial-namespace
    // root ownership; namespace-local UID 0 alone is not that evidence.
    if (!readOnly && !(rootOwned && named.uid === 0n
      && /^\s*0\s+0\s+4294967295\s*$/.test(await kernelText('/proc/self/uid_map', 4096, signal)))) throw failure('F107_BACKEND');
    handle = await open(FLOCK, constants.O_RDONLY | NOFOLLOW);
    // Reject scripts before exec; no implicit ENOEXEC shell fallback is allowed.
    const header = Buffer.allocUnsafe(20);
    const { bytesRead } = await handle.read(header, 0, header.length, 0);
    if (bytesRead !== header.length || header.readUInt32BE(0) !== 0x7f454c46 || header[4] !== 2 || header[5] !== 1
      || (header.readUInt16LE(16) !== 2 && header.readUInt16LE(16) !== 3)
      || header.readUInt16LE(18) !== (process.arch === 'x64' ? 62 : 183)) throw failure('F107_BACKEND');
    const status = await handle.stat({ bigint: true });
    const info = await kernelText(`/proc/self/fdinfo/${handle.fd}`, 4096, signal);
    if (!sameFile(status, named) || status.ctimeNs !== named.ctimeNs || status.size !== named.size
      || /^mnt_id:[ \t]*([1-9][0-9]*)$/m.exec(info)?.[1] !== mount.id
      || await readlink(`/proc/self/fd/${handle.fd}`) !== FLOCK
      || !sameFile(namespace, await stat('/proc/self/ns/mnt', { bigint: true }))
      || JSON.stringify(covering(await kernelText('/proc/self/mountinfo', MOUNTINFO_MAX, signal))) !== JSON.stringify(mounts)) throw failure('F107_BACKEND');
    check(signal);
    return handle;
  } catch (error) {
    await handle?.close();
    throw safeError(signal?.aborted ? signal.reason : error, 'F107_BACKEND');
  }
}

async function lockFile(handle, exclusive, signal) {
  const image = await lockImage(signal);
  let child, closed, exited = false;
  const stop = () => { if (child && !exited) child.kill('SIGKILL'); };
  try {
    check(signal);
    // Linux flock locks belong to the inherited open file description, not to
    // this helper's lifetime. It receives only fixed flags and verified fds:
    // no shell, package command, input bytes, target pathname, or ambient env.
    child = spawn('/proc/self/fd/4', [exclusive ? '--exclusive' : '--shared', '--timeout', '8', '3'], {
      cwd: '/', env: CHILD_ENV, stdio: ['ignore', 'ignore', 'ignore', handle.fd, image.fd],
    });
    let spawnError = false;
    closed = new Promise(resolveClose => {
      child.once('error', () => { spawnError = true; });
      child.once('exit', () => { exited = true; });
      child.once('close', (code, exitSignal) => { exited = true; resolveClose({ code, exitSignal, spawnError }); });
    });
    signal.addEventListener('abort', stop, { once: true });
    if (signal.aborted) stop();
    const status = await closed;
    check(signal);
    if (status.spawnError || status.code !== 0 || status.exitSignal) throw failure('F107_BACKEND');
    // Observe the lock on the parent's fd after the helper is actually reaped.
    const info = await kernelText(`/proc/self/fdinfo/${handle.fd}`, 4096, signal);
    const locks = info.split('\n').filter(line => line.startsWith('lock:'));
    const lock = /^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+(READ|WRITE)\s+-?\d+\s+[0-9a-f]+:[0-9a-f]+:\d+\s+0\s+EOF$/.exec(locks[0] ?? '');
    if (locks.length !== 1 || lock?.[1] !== (exclusive ? 'WRITE' : 'READ')) throw failure('F107_BACKEND');
  } catch (error) { throw safeError(signal.aborted ? signal.reason : error, 'F107_BACKEND'); }
  finally {
    signal.removeEventListener('abort', stop);
    stop();
    await closed;
    await image.close();
  }
}

async function fileEffect(command, authorize, signal) {
  const initial = authorize();
  const cap = { ...initial, protectedRoots: [...initial.protectedRoots] };
  let handle, pin;
  try {
    filePolicy(cap.path, protectedPaths(cap.protectedRoots));
    authorize();
    pin = await pinFile(cap.path, signal, cap);
    await inspectFile(pin.handle, cap, pin, signal);
    authorize();
    // Reopen the already-verified tmpfs inode, never the replaceable pathname.
    // O_NONBLOCK avoids lease waits; it is not a regular-file I/O timeout.
    handle = await open(`/proc/self/fd/${pin.handle.fd}`,
      (command.op === 'write' ? constants.O_WRONLY : constants.O_RDONLY) | constants.O_NONBLOCK);
    await inspectFile(handle, cap, pin, signal);
    authorize();
    await lockFile(handle, command.op === 'write', signal);
    // A queued call may have lost its grant, pathname, inode, or admitted mount.
    // Revalidate all of them under the lock, then authorize synchronously just
    // before the first data syscall. Locks serialize independent Hosts as well.
    const status = await inspectFile(handle, cap, pin, signal);
    authorize();
    if (command.op === 'read') {
      const limit = Number(status.size), output = Buffer.allocUnsafe(limit + 1);
      let position = 0;
      for (;;) {
        authorize();
        const { bytesRead } = await handle.read(output, position, output.length - position, position);
        check(signal);
        position += bytesRead;
        if (position > limit) throw failure();
        if (!bytesRead) break;
      }
      await inspectFile(handle, cap, pin, signal);
      authorize();
      const result = output.subarray(0, position);
      utf8.decode(result);
      return result;
    }
    // Once commit starts, cancellation cannot split write from truncate. Await
    // every issued syscall and the final close before reporting cancellation.
    // This is cooperative serialization, not crash/I/O-failure atomicity: an
    // OS error or process death can leave partial data; no syscall is time-bound.
    let position = 0;
    while (position < command.input.length) {
      const { bytesWritten } = await handle.write(command.input, position, command.input.length - position, position);
      if (!bytesWritten) throw failure('F107_BACKEND');
      position += bytesWritten;
    }
    await handle.truncate(command.input.length);
    return Buffer.from(`Wrote ${command.input.length} bytes.`);
  } catch (error) { throw safeError(signal.aborted ? signal.reason : error, 'F107_BACKEND'); }
  finally {
    // Closing the verified fd releases its OFD lock only after actual I/O and
    // helper reaping, never after a Promise race standing in for cessation.
    try {
      try { await handle?.close(); } finally { await pin?.close(); }
    } catch (error) { throw safeError(signal.aborted ? signal.reason : error, 'F107_BACKEND'); }
  }
}

async function httpEffect(authorize, signal) {
  const target = urlDetails(authorize().url);
  const transport = target.protocol === 'https:' ? https : http;
  const agent = new transport.Agent({ keepAlive: false, maxSockets: 1, maxCachedSessions: 0, proxyEnv: {} });
  let request, response, socket, deadline;
  let requestClosed = Promise.resolve(), socketClosed = Promise.resolve();
  const cancel = () => {
    const error = safeError(signal.reason, 'F107_REVOKED');
    response?.destroy(error); request?.destroy(error); socket?.destroy();
  };
  try {
    authorize();
    request = transport.request({ protocol: target.protocol, hostname: target.hostname, port: target.port, path: target.path,
      method: 'GET', agent, family: target.family, headers: {}, maxHeaderSize: 8192,
      servername: '', rejectUnauthorized: true,
      lookup(_hostname, _options, callback) { callback(failure()); },
    });
    requestClosed = new Promise(done => request.once('close', done));
    request.once('socket', active => {
      socket = active;
      socketClosed = new Promise(done => socket.once('close', done));
      if (signal.aborted) socket.destroy();
    });
    const incoming = new Promise((done, reject) => {
      request.once('error', reject);
      // An unhandled 101 upgrade closes without a response or request error.
      request.once('close', () => { if (!response) reject(failure()); });
      request.once('response', active => {
        response = active;
        response.on('error', () => {});
        done(active);
      });
    });
    signal.addEventListener('abort', cancel, { once: true });
    deadline = setTimeout(() => request.destroy(failure()), 5000);
    if (signal.aborted) cancel();
    request.end();
    response = await incoming;
    authorize();
    if (response.statusCode < 200 || response.statusCode >= 300
      || (response.headers['content-length'] !== undefined && (!/^[0-9]+$/.test(response.headers['content-length'])
        || Number(response.headers['content-length']) > TEXT_MAX))) throw failure();
    const chunks = [];
    let size = 0;
    for await (const chunk of response) {
      authorize();
      size += chunk.length;
      if (size > TEXT_MAX) throw failure();
      chunks.push(chunk);
    }
    authorize();
    const result = Buffer.concat(chunks, size);
    utf8.decode(result);
    return result;
  } finally {
    clearTimeout(deadline);
    signal.removeEventListener('abort', cancel);
    response?.destroy(); request?.destroy(); socket?.destroy(); agent.destroy();
    await requestClosed;
    await socketClosed;
  }
}

/** Prove the actual sealed worker on every call; never cache or simulate isolation. */
export async function probeIsolation() {
  const scope = invocation();
  let worker;
  try {
    worker = await jail('--probe', scope.signal);
    await worker.send(TYPE.PROBE);
    if ((await worker.receive(TYPE.PROBED)).length) throw failure('F107_ISOLATION');
    await worker.finish();
    return true;
  } catch (error) { throw safeError(scope.signal.aborted ? scope.signal.reason : error, 'F107_ISOLATION'); }
  finally { try { await worker?.close(); } finally { scope.dispose(); } }
}

/** Declarative data goes only to an attested sealed worker; the host brokers its exact requests. */
export async function executeRestricted(command, rawInput, { signal, authorize } = {}) {
  const scope = invocation(signal);
  let worker;
  try {
    worker = await jail('--command', scope.signal);
    const record = commandRecord(command, rawInput);
    const live = authorizer(record, authorize, scope.signal);
    const resource = record.resource === undefined ? EMPTY : Buffer.from(record.resource);
    await worker.send(TYPE.COMMAND, fields(OP[record.op], [record.name, resource, record.value, record.input]));
    let result;
    if (record.op === 'text') {
      result = await worker.receive(TYPE.DONE);
      if (!result.equals(record.value)) throw failure('F107_ISOLATION');
      live();
    } else {
      const effect = await worker.receive(TYPE.EFFECT);
      const expected = fields(OP[record.op], [resource, record.op === 'write' ? record.input : EMPTY]);
      if (!effect.equals(expected)) throw failure('F107_ISOLATION');
      result = record.op === 'get' ? await httpEffect(live, scope.signal) : await fileEffect(record, live, scope.signal);
      live();
      await worker.send(TYPE.RESULT, result);
      if (!(await worker.receive(TYPE.DONE)).equals(result)) throw failure('F107_ISOLATION');
    }
    await worker.finish();
    live();
    return utf8.decode(result);
  } catch (error) { throw safeError(scope.signal.aborted ? scope.signal.reason : error); }
  finally { try { await worker?.close(); } finally { scope.dispose(); } }
}
