import { createHash, randomUUID } from 'node:crypto';
import {
  closeSync, constants, fchmodSync, fstatSync, fsyncSync, lstatSync, openSync,
  readSync, renameSync, unlinkSync, writeFileSync,
} from 'node:fs';
import { isIP } from 'node:net';
import { isAbsolute, resolve } from 'node:path';
import { acquireWriterLock } from '@gxde-aios/plugin-kit/writer-lock';
import { executeRestricted, prepareGrant, probeIsolation } from './restricted-runtime.mjs';

const PACKAGE_FORMAT = 'gxde.restricted-command.v1';
const STORE_FORMAT = 'gxde.restricted-registry.v2';
const LEGACY_STORE = 'gxde.restricted-registry.v1';
const ACTIVE_MARKER = 'gxde.restricted-session.v1\n';
const MAX_PACKAGE = 64 * 1024;
const MAX_PACKAGES = 64;
const MAX_COMMANDS = 32;
const MAX_CAPABILITY = 16 * 1024;
const MAX_STATE = 40 * 1024 * 1024;
const NAME = /^[a-z][a-z0-9_-]*$/;
const DIGEST = /^[a-f0-9]{64}$/;
const OPS = new Set(['read', 'write', 'get']);
// Host and client contributions share a slash menu, but only the former participate in the native registry.
const COMMAND_PREFIX = 'gxext-';
const messages = Object.freeze({
  F107_DENIED: 'The restricted operation is not authorized.',
  F107_INPUT: 'Enter nonempty text to write; attachments are not accepted.',
  F107_REVOKED: 'The restricted authorization is no longer active.',
  F107_BACKEND: 'The file, its storage backend or its required shared lock is unavailable.',
  F107_BUSY: 'This package has an unsettled management operation. Nothing new was scheduled.',
  F107_ISOLATION: 'The required Linux isolation is unavailable.',
  F107_CONFLICT: 'A native command name or restricted-state writer is already in use.',
  F107_IDENTITY: 'The restricted package or bound resource identity does not match.',
});
class RestrictedError extends Error {
  constructor(code, message = messages[code]) {
    super(`${code}: ${message}`);
    this.code = code;
  }
}
const denied = () => new RestrictedError('F107_DENIED');
const revoked = () => new RestrictedError('F107_REVOKED');
const identity = () => new RestrictedError('F107_IDENTITY');
function safeError(error) {
  if (error instanceof RestrictedError) return error;
  return new RestrictedError(Object.hasOwn(messages, error?.code) ? error.code : 'F107_DENIED');
}
function shape(value, keys) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  if (prototype !== Object.prototype && prototype !== null) return false;
  const own = Reflect.ownKeys(value);
  return own.length === keys.length && keys.every(key => {
    const descriptor = Object.getOwnPropertyDescriptor(value, key);
    return descriptor?.enumerable && Object.hasOwn(descriptor, 'value');
  });
}
function name(value) {
  return typeof value === 'string' && value.length <= 128 && NAME.test(value);
}
function packageId(value) {
  return typeof value === 'string' && value.length <= 253 && value.includes('.') &&
    value.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label));
}
function boundedString(value, max) {
  return typeof value === 'string' && value.isWellFormed() && Buffer.byteLength(value) <= max;
}
function absolutePathString(value) {
  return boundedString(value, 4096) && !value.includes('\0') && isAbsolute(value);
}
function pathString(value) {
  return absolutePathString(value) && resolve(value) === value;
}
function roots(values) {
  if (!Array.isArray(values) || !values.every(pathString)) throw denied();
  const unique = [...new Set(values)];
  if (unique.length > 128) throw denied();
  return unique;
}
function parseJSON(bytes) {
  return JSON.parse(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes));
}
function decodePackage(encoded) {
  if (typeof encoded !== 'string' || encoded.length === 0 || encoded.length > Math.ceil(MAX_PACKAGE / 3) * 4 ||
      !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(encoded)) throw denied();
  const bytes = Buffer.from(encoded, 'base64');
  if (bytes.length > MAX_PACKAGE || bytes.toString('base64') !== encoded) throw denied();
  let value;
  try { value = parseJSON(bytes); } catch { throw denied(); }
  if (!shape(value, ['format', 'id', 'version', 'commands']) || value.format !== PACKAGE_FORMAT ||
      !packageId(value.id) || typeof value.version !== 'string' || value.version.length > 64 ||
      !/^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/.test(value.version) ||
      !Array.isArray(value.commands) || value.commands.length === 0 || value.commands.length > MAX_COMMANDS) throw denied();
  const names = new Set();
  for (const command of value.commands) {
    if (!command || !name(command.name) || names.has(command.name)) throw denied();
    if (command.op === 'text') {
      if (!shape(command, ['name', 'op', 'value']) || !boundedString(command.value, MAX_PACKAGE)) throw denied();
    } else if (!shape(command, ['name', 'op', 'resource']) || !OPS.has(command.op) || !name(command.resource)) {
      throw denied();
    }
    names.add(command.name);
    Object.freeze(command);
  }
  Object.freeze(value.commands);
  Object.freeze(value);
  return { package: encoded, manifest: value, digest: createHash('sha256').update(bytes).digest('hex') };
}
function capability(value, op, protectedRoots) {
  let result;
  if (op === 'get') {
    if (!shape(value, ['kind', 'op', 'url']) || value.kind !== 'url' || value.op !== op ||
        !boundedString(value.url, 4096)) throw denied();
    let url;
    try { url = new URL(value.url); } catch { throw denied(); }
    const host = url.hostname.startsWith('[') ? url.hostname.slice(1, -1) : url.hostname;
    if (!['http:', 'https:'].includes(url.protocol) || !isIP(host) || url.username || url.password ||
        url.hash || url.href !== value.url) throw denied();
    result = { kind: 'url', op, url: value.url };
  } else {
    if (!OPS.has(op) || !shape(value, ['kind', 'op', 'path', 'dev', 'ino', 'uid', 'protectedRoots', 'bootId', 'mountId']) ||
        typeof value.bootId !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value.bootId) ||
        typeof value.mountId !== 'string' || !/^[1-9][0-9]{0,19}$/.test(value.mountId) ||
        value.kind !== 'file' || value.op !== op || !pathString(value.path) ||
        typeof value.dev !== 'string' || !/^(0|[1-9][0-9]{0,31})$/.test(value.dev) ||
        typeof value.ino !== 'string' || !/^[1-9][0-9]{0,31}$/.test(value.ino) ||
        !Number.isSafeInteger(value.uid) || value.uid < 0 || Object.is(value.uid, -0)) throw denied();
    // Retain the original object identity binding, adding restrictions only on relocation.
    const allRoots = roots([...roots(value.protectedRoots), ...protectedRoots]);
    result = { kind: 'file', op, path: value.path, dev: value.dev, ino: value.ino,
      uid: value.uid, bootId: value.bootId, mountId: value.mountId, protectedRoots: Object.freeze(allRoots) };
  }
  if (Buffer.byteLength(JSON.stringify(result)) > MAX_CAPABILITY) throw denied();
  return Object.freeze(result);
}
const grantKey = (op, resource) => `${op}\0${resource}`;
function declared(record, op, resource) {
  return record.manifest.commands.some(command => command.op === op && command.resource === resource);
}
function makeRecord(decoded) {
  return { ...decoded, enabled: false, reason: null, active: false, epoch: 0,
    grants: new Map(), disposers: [], calls: new Set() };
}
function restore(bytes, protectedRoots) {
  const records = new Map();
  if (bytes === null) return records;
  try {
    const state = parseJSON(bytes);
    if (!shape(state, ['format', 'packages']) || ![STORE_FORMAT, LEGACY_STORE].includes(state.format) ||
        !Array.isArray(state.packages) || state.packages.length > MAX_PACKAGES) throw identity();
    for (const saved of state.packages) {
      if (!shape(saved, ['id', 'digest', 'package', 'enabled', 'reason', 'grants']) ||
          typeof saved.enabled !== 'boolean' || (saved.reason !== null && !Object.hasOwn(messages, saved.reason)) ||
          !Array.isArray(saved.grants) || saved.grants.length > MAX_COMMANDS) throw identity();
      const record = makeRecord(decodePackage(saved.package));
      if (saved.id !== record.manifest.id || saved.digest !== record.digest || records.has(saved.id)) throw identity();
      record.enabled = saved.enabled;
      record.reason = saved.reason;
      for (const grant of saved.grants) {
        if (!shape(grant, ['op', 'resource', 'capability']) || !OPS.has(grant.op) || !name(grant.resource) ||
            !declared(record, grant.op, grant.resource)) throw identity();
        // V1 file grants identified only an inode, not its storage backend/mount lifetime. Drop,
        // never reopen or auto-upgrade them. Package identities, enablement and URL grants survive.
        if (state.format === LEGACY_STORE && grant.op !== 'get') continue;
        const key = grantKey(grant.op, grant.resource);
        if (record.grants.has(key)) throw identity();
        record.grants.set(key, { op: grant.op, resource: grant.resource,
          capability: capability(grant.capability, grant.op, protectedRoots) });
      }
      records.set(saved.id, record);
    }
  } catch { throw identity(); }
  return records;
}
function requestValue(value) {
  const keys = {
    install: ['action', 'package'], list: ['action'],
    enable: ['action', 'id', 'digest'], disable: ['action', 'id', 'digest'], remove: ['action', 'id', 'digest'],
    grant: ['action', 'id', 'digest', 'op', 'resource', 'target'],
    revoke: ['action', 'id', 'digest', 'op', 'resource'],
  };
  const action = value && Object.getOwnPropertyDescriptor(value, 'action')?.value;
  if (typeof action !== 'string' || !Object.hasOwn(keys, action) || !shape(value, keys[action])) throw denied();
  if (action === 'install') {
    if (typeof value.package !== 'string' || value.package.length > Math.ceil(MAX_PACKAGE / 3) * 4) throw denied();
  } else if (action !== 'list') {
    if (!packageId(value.id)) throw denied();
    if (typeof value.digest !== 'string' || !DIGEST.test(value.digest)) throw identity();
    if ((action === 'grant' || action === 'revoke') && (!OPS.has(value.op) || !name(value.resource))) throw denied();
    if (action === 'grant' && (!boundedString(value.target, 4096) || !value.target || value.target.includes('\0'))) throw denied();
  }
  // Detach the envelope before it waits behind another owner's mutation.
  return Object.fromEntries(keys[action].map(key => [key, value[key]]));
}

const READ_FLAGS = constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK;
const DIRECTORY_FLAGS = READ_FLAGS | constants.O_DIRECTORY;
const sameVersion = (a, b) => a.dev === b.dev && a.ino === b.ino && a.size === b.size &&
  a.mtimeNs === b.mtimeNs && a.ctimeNs === b.ctimeNs;
class PrivateStore {
  directory;
  releaseLock;
  registryIdentity = null;
  activeIdentity = null;
  constructor(path) {
    if (!pathString(path)) throw identity();
    this.uid = BigInt(process.geteuid());
    try {
      this.directory = openSync('/', DIRECTORY_FLAGS);
      // Open each component beneath the previous descriptor, never a symlink ancestor.
      for (const component of path.split('/').filter(Boolean)) {
        const next = openSync(`/proc/self/fd/${this.directory}/${component}`, DIRECTORY_FLAGS);
        closeSync(this.directory);
        this.directory = next;
      }
      const stat = fstatSync(this.directory, { bigint: true });
      if (!stat.isDirectory() || stat.uid !== this.uid || (stat.mode & 0o7777n) !== 0o700n) throw identity();
      // Never open/close an existing SQLite anchor with a raw descriptor: closing
      // one can release another connection's POSIX locks in this same process.
      try {
        const fd = openSync(this.path('writer.sqlite'), constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
        try { fchmodSync(fd, 0o600); fsyncSync(fd); } finally { closeSync(fd); }
      } catch (error) { if (error.code !== 'EEXIST') throw error; }
      const before = lstatSync(this.path('writer.sqlite'), { bigint: true });
      this.checkFile(before);
      this.releaseLock = acquireWriterLock(this.path('writer.sqlite'), () => new RestrictedError('F107_CONFLICT'));
      const after = lstatSync(this.path('writer.sqlite'), { bigint: true });
      this.checkFile(after);
      if (before.dev !== after.dev || before.ino !== after.ino) throw identity();
      fsyncSync(this.directory);
    } catch (error) {
      this.close(false);
      throw error instanceof RestrictedError ? error : identity();
    }
  }
  path(name) { return `/proc/self/fd/${this.directory}/${name}`; }
  checkFile(stat) {
    if (!stat.isFile() || stat.uid !== this.uid || stat.nlink !== 1n || (stat.mode & 0o7777n) !== 0o600n) throw identity();
  }
  openPrivate(name) {
    let fd;
    try {
      fd = openSync(this.path(name), READ_FLAGS);
      this.checkFile(fstatSync(fd, { bigint: true }));
      return fd;
    } catch (error) {
      if (fd !== undefined) closeSync(fd);
      throw error;
    }
  }
  read(name, limit) {
    let fd;
    try { fd = this.openPrivate(name); }
    catch (error) { if (error.code === 'ENOENT') return null; throw error; }
    try {
      const before = fstatSync(fd, { bigint: true });
      if (before.size > BigInt(limit)) throw identity();
      const bytes = Buffer.allocUnsafe(Number(before.size) + 1);
      let length = 0;
      while (length < bytes.length) {
        const count = readSync(fd, bytes, length, bytes.length - length, null);
        if (count === 0) break;
        length += count;
      }
      if (length !== Number(before.size) || !sameVersion(before, fstatSync(fd, { bigint: true }))) throw identity();
      return { bytes: bytes.subarray(0, length), identity: before };
    } finally { closeSync(fd); }
  }
  load() {
    const registry = this.read('registry.json', MAX_STATE);
    this.registryIdentity = registry?.identity ?? null;
    return registry?.bytes ?? null;
  }
  begin() {
    const active = this.read('active', 64);
    if (active !== null) {
      if (active.bytes.toString('utf8') !== ACTIVE_MARKER) throw identity();
      this.activeIdentity = active.identity;
      return true;
    }
    const fd = openSync(this.path('active'), constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
    try {
      fchmodSync(fd, 0o600);
      writeFileSync(fd, ACTIVE_MARKER);
      fsyncSync(fd);
      this.activeIdentity = fstatSync(fd, { bigint: true });
    } finally { closeSync(fd); }
    fsyncSync(this.directory);
    return false;
  }
  checkSlot(name, expected) {
    let current;
    try { current = lstatSync(this.path(name), { bigint: true }); }
    catch (error) { if (error.code === 'ENOENT' && expected === null) return; throw error; }
    this.checkFile(current);
    if (expected === null || !sameVersion(current, expected)) throw identity();
  }
  save(records) {
    const content = JSON.stringify({ format: STORE_FORMAT, packages: [...records.values()].map(record => ({
      id: record.manifest.id, digest: record.digest, package: record.package,
      enabled: record.enabled, reason: record.reason, grants: [...record.grants.values()],
    })) });
    if (Buffer.byteLength(content) > MAX_STATE) throw denied();
    this.checkSlot('registry.json', this.registryIdentity);
    this.checkSlot('active', this.activeIdentity);
    const temporary = this.path(`.registry-${randomUUID()}.tmp`);
    let fd;
    let renamed = false;
    try {
      fd = openSync(temporary, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
      fchmodSync(fd, 0o600);
      writeFileSync(fd, content);
      fsyncSync(fd);
      renameSync(temporary, this.path('registry.json'));
      renamed = true;
      fsyncSync(this.directory);
      this.registryIdentity = fstatSync(fd, { bigint: true });
    } finally {
      if (fd !== undefined) closeSync(fd);
      if (!renamed && fd !== undefined) unlinkSync(temporary);
    }
  }
  close(clean) {
    try {
      if (clean && this.activeIdentity !== null) {
        this.checkSlot('active', this.activeIdentity);
        unlinkSync(this.path('active'));
        fsyncSync(this.directory);
      }
    } finally {
      try { this.releaseLock?.(); }
      finally {
        this.releaseLock = undefined;
        if (this.directory !== undefined) { closeSync(this.directory); this.directory = undefined; }
      }
    }
  }
}

/** The caller supplies the genuine, settled host Cordis context, not a package-controlled context. */
export async function openRestrictedManager(ctx, stateDir, { protectedRoots = [] } = {}) {
  if (process.platform !== 'linux') throw new RestrictedError('F107_ISOLATION');
  if (!Array.isArray(protectedRoots) || !protectedRoots.every(absolutePathString)) throw denied();
  // Owner directory URLs can retain a trailing separator; persisted bindings stay strict.
  const protection = roots([...protectedRoots.map(root => resolve(root)), stateDir]);
  let store;
  let records = new Map();
  const allCalls = new Set();
  let ready = false;
  let closing = false;
  let fault = null;
  // An unsettled effect holds this package, not every owner's management request. Do not queue late re-enables.
  const mutations = new Map();
  let closePromise;

  function assertOpen() {
    if (fault) throw fault;
    if (closing) throw revoked();
  }
  function selected(request) {
    const record = records.get(request.id);
    if (!record || record.digest !== request.digest) throw identity();
    return record;
  }
  function summary(record) {
    return { id: record.manifest.id, digest: record.digest, version: record.manifest.version,
      enabled: ready && !closing && !fault && record.enabled && record.active,
      grants: [...record.grants.values()].map(({ op, resource }) => ({ op, resource })),
      ...(record.reason === null ? {} : { reason: record.reason }) };
  }
  function unregister(record) {
    let failed = false;
    for (const dispose of record.disposers.splice(0).reverse()) {
      try { dispose(); } catch { failed = true; }
    }
    return failed;
  }
  function suspend(record) {
    record.active = false;
    record.epoch++;
    const calls = [...record.calls];
    for (const call of calls) call.controller.abort(revoked());
    return calls.map(call => call.done);
  }
  function poison(message) {
    fault ??= new RestrictedError('F107_DENIED', message);
    for (const record of records.values()) {
      record.enabled = false;
      record.reason = 'F107_DENIED';
      suspend(record);
      unregister(record);
    }
    return fault;
  }
  function dispose(record) {
    if (unregister(record)) throw poison('Native command teardown failed; all restricted commands are stopped.');
  }
  function save() {
    try { store.save(records); }
    catch {
      throw poison('Restricted state could not be committed; all restricted commands are stopped. A restart clears unclean permissions.');
    }
  }
  function drainAll() {
    return Promise.allSettled([...allCalls].map(call => call.done));
  }
  function resume(record) {
    assertOpen();
    record.active = record.enabled;
  }
  function invoke(record, command, invocation) {
    // A disposed host cannot start a new child through an already-resolved native handler.
    if (closing || fault || !ready) return Promise.resolve({ kind: 'error', text: (fault ?? revoked()).message });
    if (!record.enabled || !record.active) return Promise.resolve({ kind: 'error', text: revoked().message });
    const epoch = record.epoch;
    const controller = new AbortController();
    const signal = AbortSignal.any([invocation.signal, controller.signal]);
    const call = { controller, done: null };
    const authorize = (op, resource) => {
      if (signal.aborted) throw safeError(signal.reason?.code ? signal.reason : revoked());
      if (closing || fault || !ready || !record.enabled || !record.active || record.epoch !== epoch) throw revoked();
      if (records.get(record.manifest.id) !== record) throw identity();
      if (op !== command.op || resource !== command.resource) throw denied();
      if (op === 'text') return undefined;
      const grant = record.grants.get(grantKey(op, resource));
      if (!grant) throw denied();
      return grant.capability;
    };
    record.calls.add(call);
    allCalls.add(call);
    call.done = (async () => {
      try {
        // Even a missing resource grant goes through the fixed isolated worker first.
        // DSH leaves the separator after /name in rawInput. Only the first separator is syntax.
        const raw = invocation.rawInput;
        const input = /^[\t\n\r ]/.test(raw) ? raw.slice(1) : raw;
        if (command.op === 'write' && !input.length) throw new RestrictedError('F107_INPUT');
        const text = await executeRestricted(command, input, { signal, authorize });
        authorize(command.op, command.resource);
        return { kind: 'success', text };
      } catch (error) {
        return { kind: 'error', text: safeError(error).message };
      } finally { record.calls.delete(call); allCalls.delete(call); }
    })();
    return call.done;
  }
  function register(record) {
    try {
      for (const command of record.manifest.commands) {
        record.disposers.push(ctx.commands.register({
          definitionId: `gxde.restricted/${record.manifest.id}/${record.digest}/${command.name}`,
          name: COMMAND_PREFIX + command.name,
          ...(command.op === 'write' ? {input: {hint: 'Text to write (no attachments)', attachments: false}} : {}),
          description: `Restricted ${command.op} command from ${record.manifest.id}.`,
          recordInput: false,
          handler: invocation => invoke(record, command, invocation),
        }));
      }
    } catch (error) {
      // Only exact disposers from this attempt are touched; an incumbent is never removed.
      dispose(record);
      if (typeof error?.message === 'string' && /^command "[a-z][a-z0-9_-]*" is already registered(?: |$)/.test(error.message)) {
        throw new RestrictedError('F107_CONFLICT');
      }
      throw safeError(error);
    }
  }
  async function mutate(request, decoded) {
    assertOpen();
    if (request.action === 'install') {
      const previous = records.get(decoded.manifest.id);
      if (previous?.digest === decoded.digest) return summary(previous);
      if (!previous && records.size >= MAX_PACKAGES) throw denied();
      let pending = [];
      if (previous) {
        previous.enabled = false;
        previous.grants.clear();
        pending = suspend(previous);
        dispose(previous);
      }
      const record = makeRecord(decoded);
      records.set(record.manifest.id, record);
      save();
      await Promise.allSettled(pending);
      assertOpen();
      return summary(record);
    }
    const record = selected(request);
    if (request.action === 'enable') {
      if (record.enabled && record.active) return summary(record);
      try { await probeIsolation(); }
      catch {
        assertOpen();
        record.enabled = false;
        record.reason = 'F107_ISOLATION';
        save();
        throw new RestrictedError('F107_ISOLATION');
      }
      assertOpen();
      try { register(record); }
      catch (error) {
        record.enabled = false;
        record.reason = safeError(error).code;
        if (!fault) save();
        throw error;
      }
      record.enabled = true;
      record.reason = null;
      save();
      resume(record);
      return summary(record);
    }
    if (request.action === 'grant' || request.action === 'revoke') {
      if (!declared(record, request.op, request.resource)) throw denied();
      const key = grantKey(request.op, request.resource);
      if (request.action === 'grant') {
        const bound = capability(await prepareGrant(request.op, request.target, { protectedRoots: protection }), request.op, protection);
        assertOpen();
        const pending = suspend(record);
        record.grants.set(key, { op: request.op, resource: request.resource, capability: bound });
        save();
        await Promise.allSettled(pending);
      } else {
        // The live grant disappears before any awaited work or persistence operation.
        record.grants.delete(key);
        const pending = suspend(record);
        save();
        await Promise.allSettled(pending);
      }
      resume(record);
      return summary(record);
    }
    record.enabled = false;
    record.reason = 'F107_REVOKED';
    const pending = suspend(record);
    dispose(record);
    if (request.action === 'remove') {
      record.grants.clear();
      records.delete(record.manifest.id);
    }
    save();
    await Promise.allSettled(pending);
    assertOpen();
    return { ...summary(record), ...(request.action === 'remove' ? { removed: true } : {}) };
  }
  function request(value) {
    let input, decoded;
    const refusal = error => { const safe = safeError(error); return { ok: false, error: { code: safe.code, message: safe.message } }; };
    try {
      assertOpen();
      input = requestValue(value);
      if (input.action === 'list') return Promise.resolve({ ok: true, value: [...records.values()].map(summary) });
      if (input.action === 'install') decoded = decodePackage(input.package);
      const id = decoded ? decoded.manifest.id : input.id;
      if (mutations.has(id)) throw new RestrictedError('F107_BUSY');
      // Registration, identity replacement and the fsynced commit are synchronous. Only the affected ID
      // stays busy across preparation and drain. Shutdown waits for every admitted management call.
      const result = Promise.resolve().then(() => mutate(input, decoded)).then(
        value => ({ ok: true, value }), async error => { if (fault) await drainAll(); return refusal(error); },
      ).finally(() => mutations.delete(id));
      mutations.set(id, result);
      return result;
    } catch (error) { return Promise.resolve(refusal(error)); }
  }
  function close() {
    if (closePromise) return closePromise;
    closing = true;
    for (const record of records.values()) {
      suspend(record);
      if (unregister(record)) fault ??= new RestrictedError('F107_DENIED', 'Native command teardown failed; restricted commands are stopped.');
    }
    closePromise = (async () => {
      await Promise.allSettled(mutations.values());
      await drainAll();
      try { store.close(fault === null); }
      catch { fault ??= new RestrictedError('F107_DENIED', 'Restricted state could not be closed safely.'); }
      if (fault) throw fault;
    })();
    return closePromise;
  }

  try {
    store = new PrivateStore(stateDir);
    records = restore(store.load(), protection);
    const unclean = store.begin();
    if (unclean) {
      // A failed write or process death must not resurrect an older enabled/grant snapshot.
      for (const record of records.values()) {
        record.enabled = false;
        record.reason = 'F107_REVOKED';
        record.grants.clear();
      }
    }
    const enabled = [...records.values()].filter(record => record.enabled);
    if (enabled.length) {
      let isolated = true;
      try { await probeIsolation(); } catch { isolated = false; }
      for (const record of enabled) {
        if (!isolated) {
          record.enabled = false;
          record.reason = 'F107_ISOLATION';
          continue;
        }
        try { register(record); record.reason = null; }
        catch (error) {
          if (fault) throw fault;
          record.enabled = false;
          record.reason = safeError(error).code;
        }
      }
    }
    save();
    for (const record of records.values()) record.active = record.enabled;
    ready = true;
    return Object.freeze({ request, close });
  } catch (error) {
    closing = true;
    for (const record of records.values()) { suspend(record); unregister(record); }
    await drainAll();
    try { store?.close(false); } catch { /* Preserve the original safe startup refusal. */ }
    throw safeError(error);
  }
}
