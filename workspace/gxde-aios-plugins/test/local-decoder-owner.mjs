// Read-only OS evidence for an operator-selected, already supervised local decoder.
// Only AF_INET 127.0.0.1 is admitted. No enumeration of other processes or reading their files.
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, open, readdir, readFile, readlink, realpath } from 'node:fs/promises';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { endianness } from 'node:os';
import { createRequire } from 'node:module';
import { check, ProbeFailure } from './managed-host-lifecycle.mjs';

const loopback = '127.0.0.1';
const isLocal = path => typeof path === 'string' && isAbsolute(path) && resolve(path) === path
  && (process.platform !== 'win32' || /^[a-z]:\\/i.test(path));

export async function readDecoderDescriptor(file, expectedDigest) {
  check(typeof expectedDigest === 'string' && /^[0-9a-f]{64}$/.test(expectedDigest), 'decoder-descriptor-digest-required');
  check(isLocal(file), 'local-decoder-descriptor-required');
  const info = await lstat(file);
  check(info.isFile() && info.nlink === 1 && info.size > 0 && info.size <= 8192
    && relative(await realpath(file), file) === '', 'owned-decoder-descriptor-required');
  if (process.platform !== 'win32') check(info.uid === process.getuid() && !(info.mode & 0o077), 'private-decoder-descriptor-required');
  const bytes = await readFile(file);
  check(createHash('sha256').update(bytes).digest('hex') === expectedDigest, 'decoder-descriptor-digest-mismatch');
  const value = JSON.parse(bytes.toString('utf8'));
  check(value?.version === 1 && Object.keys(value).sort().join(',') === 'creation,image,model,pid,port,sha256,version'
    && Number.isSafeInteger(value.pid) && value.pid > 0 && value.pid <= 0xffffffff
    && Number.isInteger(value.port) && value.port > 0 && value.port <= 65535
    && typeof value.creation === 'string' && /^[1-9][0-9]{0,19}$/.test(value.creation)
    && isLocal(value.image) && typeof value.sha256 === 'string' && /^[a-f0-9]{64}$/.test(value.sha256)
    && typeof value.model === 'string' && /^[a-zA-Z0-9_.-]{1,96}$/.test(value.model), 'invalid-decoder-descriptor');
  return Object.freeze(value);
}

async function digest(file) {
  const hash = createHash('sha256');
  for await (const data of createReadStream(file)) hash.update(data);
  return hash.digest('hex');
}

// MIB_TCPTABLE_OWNER_PID (AF_INET): count, then six DWORDs per row. Addresses/ports are network bytes.
// A listener and the client's forward row are never server-side ownership evidence.
export function windowsReverseOwner(table, clientPort, serverPort) {
  check(table.length >= 4, 'invalid-decoder-socket-table');
  const count = table.readUInt32LE(0);
  check(count <= Math.floor((table.length - 4) / 24), 'invalid-decoder-socket-table');
  let owner = null;
  for (let row = 0, offset = 4; row < count; row++, offset += 24) {
    if (table.readUInt32LE(offset) !== 5 || table.readUInt32BE(offset + 4) !== 0x7f000001
      || table.readUInt16BE(offset + 8) !== serverPort || table.readUInt32BE(offset + 12) !== 0x7f000001
      || table.readUInt16BE(offset + 16) !== clientPort) continue;
    check(owner === null, 'ambiguous-decoder-socket');
    owner = table.readUInt32LE(offset + 20);
  }
  return owner;
}

export function isReverseOwnerClass(value) {
  return value === 'zero' || value === 'current-host' || value === 'other-nonzero';
}

// The caller already holds this socket and a bound original process; classification never grants admission.
export function assertOriginalWindowsPeer(owner, expectedPid, currentHostPid) {
  if (owner === expectedPid) return;
  const error = new ProbeFailure('decoder-peer-not-original');
  if (Number.isInteger(owner) && owner >= 0 && owner <= 0xffffffff
    && Number.isInteger(currentHostPid) && currentHostPid > 0 && currentHostPid <= 0xffffffff) {
    error.reverseOwnerClass = owner === 0 ? 'zero' : owner === currentHostPid ? 'current-host' : 'other-nonzero';
  }
  throw error;
}

function win32Owner(koffi, expected) {
  const sysroot = process.env.SystemRoot;
  check(isLocal(sysroot), 'local-windows-system-root-required');
  const kernel = koffi.load(join(sysroot, 'System32', 'kernel32.dll'));
  const ip = koffi.load(join(sysroot, 'System32', 'iphlpapi.dll'));
  const bind = (lib, name, result, args) => lib.func('__stdcall', name, result, args);
  const openProcess = bind(kernel, 'OpenProcess', 'void *', ['uint32', 'int', 'uint32']);
  const close = bind(kernel, 'CloseHandle', 'int', ['void *']);
  const pid = bind(kernel, 'GetProcessId', 'uint32', ['void *']);
  const wait = bind(kernel, 'WaitForSingleObject', 'uint32', ['void *', 'uint32']);
  const times = bind(kernel, 'GetProcessTimes', 'int', ['void *', 'void *', 'void *', 'void *', 'void *']);
  const imageName = bind(kernel, 'QueryFullProcessImageNameW', 'int', ['void *', 'uint32', 'void *', 'void *']);
  const tcp = bind(ip, 'GetExtendedTcpTable', 'uint32', ['void *', 'void *', 'int', 'uint32', 'int', 'uint32']);
  // QUERY_LIMITED_INFORMATION | SYNCHRONIZE, non-inheritable. This is OUR handle, not the supervisor's HANDLE value.
  const handle = openProcess(0x1000 | 0x100000, 0, expected.pid);
  check(handle != null && handle !== 0n, 'decoder-query-handle-refused');
  const alive = () => { check(wait(handle, 0) === 258 && pid(handle) === expected.pid, 'decoder-not-original-process'); };
  try {
    alive();
    const time = Buffer.alloc(32);
    check(times(handle, time.subarray(0, 8), time.subarray(8, 16), time.subarray(16, 24), time.subarray(24))
      && time.readBigUInt64LE().toString() === expected.creation, 'decoder-creation-mismatch');
    const name = Buffer.alloc(32768 * 2), length = Buffer.alloc(4); length.writeUInt32LE(name.length / 2);
    check(imageName(handle, 0, name, length), 'decoder-image-unavailable');
    const path = name.toString('utf16le', 0, length.readUInt32LE() * 2);
    check(isLocal(path), 'local-decoder-image-required');
    return { alive, image: path, bytes: path, close: () => close(handle), match(clientPort, serverPort) {
      const size = Buffer.alloc(4);
      const initial = tcp(null, size, 0, 2, 4, 0); // OWNER_PID_CONNECTIONS, not LISTENER
      check(initial === 122 || initial === 0, 'decoder-socket-table-unavailable');
      const n = size.readUInt32LE(); check(n >= 4 && n <= 16 * 1024 * 1024, 'invalid-decoder-socket-table');
      const data = Buffer.alloc(n), status = tcp(data, size, 0, 2, 4, 0);
      if (status === 122) return false; // Table grew. Resample only while THIS socket remains live.
      check(status === 0 && size.readUInt32LE() <= n, 'decoder-socket-table-unavailable');
      const owner = windowsReverseOwner(data.subarray(0, size.readUInt32LE()), clientPort, serverPort);
      if (owner === null) return false;
      assertOriginalWindowsPeer(owner, expected.pid, process.pid);
      return true;
    } };
  } catch (error) { close(handle); throw error; }
}

async function linuxOwner(expected) {
  const handle = await open('/proc/' + expected.pid, 'r');
  // An open proc directory refers to this process instance, not a later reuse of its numeric PID.
  const proc = '/proc/self/fd/' + handle.fd;
  const alive = async () => {
    const stat = await readFile(proc + '/stat', 'utf8');
    const fields = stat.slice(stat.lastIndexOf(') ') + 2).split(' ');
    check(!['Z', 'X', 'x'].includes(fields[0]) && fields[19] === expected.creation, 'decoder-not-original-process');
  };
  const addr = endianness() === 'LE' ? '0100007F:' : '7F000001:';
  const addrPort = p => addr + p.toString(16).toUpperCase().padStart(4, '0');
  try {
    await alive();
    return { alive, image: await readlink(proc + '/exe'), bytes: proc + '/exe', close: () => handle.close(), async match(clientPort, serverPort) {
      const local = addrPort(serverPort), remote = addrPort(clientPort);
      let inode = null;
      for (const line of (await readFile(proc + '/net/tcp', 'utf8')).trimEnd().split('\n').slice(1)) {
        const columns = line.trim().split(/\s+/);
        if (columns[1] !== local || columns[2] !== remote || columns[3] !== '01') continue;
        check(inode === null, 'ambiguous-decoder-socket'); inode = columns[9];
      }
      if (!inode || inode === '0') return false;
      for (const name of await readdir(proc + '/fd')) {
        try { if (await readlink(proc + '/fd/' + name) === 'socket:[' + inode + ']') return true; }
        catch (error) { if (error.code !== 'ENOENT') throw error; } // FD closed during this snapshot.
      }
      return false;
    } };
  } catch (error) { await handle.close(); throw error; }
}

export async function openDecoderOwner(runtime, expected) {
  check(process.platform === 'linux' || process.platform === 'win32' && process.arch === 'x64', 'unsupported-decoder-owner-platform');
  const require = createRequire(join(runtime.root, 'package.json'));
  let owner;
  if (process.platform === 'win32') {
    // Resolve the dependency of the installed Windows consumer, not a global or a QA checkout.
    const consumer = require.resolve('@deepseek-ai/dsh-win32-process');
    const resolveKoffi = createRequire(consumer), file = resolveKoffi.resolve('koffi');
    for (const item of [consumer, file]) {
      const tail = relative(runtime.root, await realpath(item));
      check(tail && !isAbsolute(tail) && !tail.startsWith('..'), 'installed-decoder-dependency-required');
    }
    owner = win32Owner(resolveKoffi(file), expected);
  } else owner = await linuxOwner(expected);
  try {
    check(relative(await realpath(owner.image), await realpath(expected.image)) === '', 'decoder-image-mismatch');
    check(await digest(owner.bytes) === expected.sha256, 'decoder-image-digest-mismatch');
    await owner.alive(); return owner;
  } catch (error) { await owner.close(); throw error; }
}

export function socketPorts(socket, expectedPort) {
  check(!socket.destroyed && socket.writable && socket.readyState === 'open' && socket.localAddress === loopback
    && socket.remoteAddress === loopback && socket.remoteFamily === 'IPv4' && socket.remotePort === expectedPort
    && Number.isInteger(socket.localPort) && socket.localPort > 0, 'decoder-socket-changed');
  return [socket.localPort, socket.remotePort];
}
