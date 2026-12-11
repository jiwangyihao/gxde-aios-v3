// Independent installed-Host exercise: owner CLI, stock command dispatch, and kernel lock evidence only.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, open, readFile, realpath, stat } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const FLOCK = '/usr/bin/flock';
const CHILD_ENV = Object.freeze({ __proto__: null, NODE_V8_COVERAGE: undefined });
const PYTHON = '/usr/bin/python3';
const LIMIT = 65_536;
const utf8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const sameFile = (a, b) => a.dev === b.dev && a.ino === b.ino;
function fail(code) { const error = new Error('shared-' + code); error.code = error.message; return error; }
function check(value, code) { if (!value) throw fail(code); }
function safe(error) { return /^shared-[a-z0-9-]+$/.test(error?.code ?? '') ? error : fail('unexpected-error'); }
function summary(value) { return { bytes: Buffer.byteLength(value), sha256: createHash('sha256').update(value).digest('hex') }; }
function identity(status) { return { dev: status.dev.toString(), ino: status.ino.toString(), uid: Number(status.uid) }; }
function payload(marker, size) {
  const head = 'F107 shared ' + marker + ' Ω\n', tail = '\n\t  ';
  return head + marker[0].repeat(size - Buffer.byteLength(head + tail)) + tail;
}
async function observe(read, code) {
  const deadline = Date.now() + 3500;
  for (;;) {
    const value = await read();
    if (value) return value;
    check(Date.now() < deadline, code);
    await delay(10);
  }
}
async function processIdentity(pid) {
  try {
    const text = await readFile(`/proc/${pid}/stat`, 'utf8');
    const fields = text.slice(text.lastIndexOf(')') + 2).trim().split(/\s+/);
    check(fields.length > 19 && /^\d+$/.test(fields[19]), 'process-identity');
    return { pid, birth: fields[19], parentPid: Number(fields[1]), state: fields[0] };
  } catch (error) { if (['ENOENT', 'ESRCH'].includes(error.code)) return null; throw error; }
}
const processKey = value => value.pid + ':' + value.birth;
async function reaped(processes) {
  for (const expected of processes) {
    const current = await processIdentity(expected.pid);
    check(!current || current.birth !== expected.birth, 'process-not-reaped');
  }
}
async function fileLocks(status) {
  const major = ((status.dev >> 8n) & 0xfffn) | ((status.dev >> 32n) & 0xfffff000n);
  const minor = (status.dev & 0xffn) | ((status.dev >> 12n) & 0xffffff00n);
  const text = await readFile('/proc/locks', 'utf8');
  check(text.length < 4 * 1024 * 1024, 'lock-table-bound');
  const result = [];
  for (const line of text.split('\n')) {
    const match = /^\d+:\s+(->\s+)?FLOCK\s+ADVISORY\s+(READ|WRITE)\s+(-?\d+)\s+([0-9a-f]+):([0-9a-f]+):(\d+)\s+0\s+EOF\s*$/.exec(line);
    if (match && BigInt('0x' + match[4]) === major && BigInt('0x' + match[5]) === minor && BigInt(match[6]) === status.ino) {
      result.push({ waiting: Boolean(match[1]), mode: match[2], pid: Number(match[3]) });
    }
  }
  return result;
}
async function systemImages() {
  // These two fixed OS programs are not package programs. A mapped-root private
  // namespace must supply its immutable /usr; UID equality alone is not trust.
  const lines = (await readFile('/proc/self/mountinfo', 'utf8')).trimEnd().split('\n');
  // The same trusted Python already running replay.py holds the test lock until stdin reaches EOF.
  const python = await realpath(PYTHON);
  check(python.startsWith('/usr/'), 'system-python-outside-usr');
  const mounts = lines.map(line => line.split(' ')).filter(parts =>
    [FLOCK, PYTHON, python].some(path => path === parts[4] || path.startsWith(parts[4].replace(/\/$/, '') + '/')));
  const readOnly = mounts.some(parts => parts[4] === '/usr')
    && mounts.filter(parts => parts[4] === '/usr' || parts[4].startsWith('/usr/')).every(parts => parts[5].split(',').includes('ro'));
  let rootOwned = true;
  for (const path of ['/', '/usr', '/usr/bin']) {
    const status = await lstat(path, { bigint: true });
    check(status.isDirectory() && !(status.mode & 0o022n) && await realpath(path) === path, 'system-directory');
    rootOwned &&= status.uid === 0n;
  }
  const initialMap = readOnly || /^\s*0\s+0\s+4294967295\s*$/.test(await readFile('/proc/self/uid_map', 'utf8'));
  const images = {};
  try {
    for (const [key, path] of [['flock', FLOCK], ['python', python]]) {
      if (key === 'python' && path !== PYTHON) check(readOnly, 'system-python-link-needs-immutable-usr');
      const named = await lstat(path, { bigint: true });
      check(named.isFile() && !(named.mode & 0o6022n) && Boolean(named.mode & 0o111n)
        && await realpath(path) === path && (readOnly || (initialMap && rootOwned && named.uid === 0n)), 'system-executable');
      const handle = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
      const image = images[key] = { handle };
      image.status = await handle.stat({ bigint: true });
      const header = Buffer.allocUnsafe(4);
      const read = await handle.read(header, 0, header.length, 0);
      check(sameFile(named, image.status) && named.ctimeNs === image.status.ctimeNs
        && read.bytesRead === header.length && header.equals(Buffer.from([0x7f, 0x45, 0x4c, 0x46])), 'pinned-system-elf');
    }
    return images;
  } catch (error) {
    await Promise.allSettled(Object.values(images).map(image => image.handle.close()));
    throw error;
  }
}
async function holdFile(file, binding, images) {
  const handle = await open(file, constants.O_RDWR | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  let child, closed, timer, exited = false, spawnError = false, expired = false;
  const stop = () => { if (child && !exited) child.kill('SIGKILL'); };
  try {
    const status = await handle.stat({ bigint: true });
    check(sameFile(status, binding) && status.isFile() && status.nlink === 1n, 'blocker-inode');
    // Keep the lock-holding PID alive so the kernel exposes queued readers/writers in this PID namespace.
    // Only the pinned tools and this fixed literal program run. No package argument or stdin bytes are supplied.
    child = spawn('/proc/self/fd/4', ['--exclusive', '--no-fork', '--timeout', '3', '/proc/self/fd/3',
      '/proc/self/fd/5','-ISB','-c','import os; os.read(0,1)'], {
      cwd: '/', env: CHILD_ENV, stdio: ['pipe', 'ignore', 'ignore', handle.fd, images.flock.handle.fd, images.python.handle.fd],
    });
    closed = new Promise(resolve => {
      child.once('error', () => { spawnError = true; });
      child.once('exit', () => { exited = true; });
      child.once('close', (code, signal) => { exited = true; resolve({ code, signal, spawnError }); });
    });
    child.stdin.on('error', stop);
    timer = setTimeout(() => { expired = true; stop(); }, 7000);
    const owner = await observe(async () => {
      check(!exited && !spawnError, 'blocker-early-exit');
      const held = (await fileLocks(binding)).find(lock => !lock.waiting && lock.pid === child.pid && lock.mode === 'WRITE');
      if (!held) return null;
      const owner = await processIdentity(child.pid);
      check(owner?.parentPid === process.pid, 'blocker-owned-child');
      if (!sameFile(await stat(`/proc/${child.pid}/exe`, { bigint: true }), images.python.status)) return null;
      return owner;
    }, 'blocker-not-held');
    const evidence = { ...owner, inode: identity(binding), exclusiveLockObserved: true, pinnedFlockAndPython: true, emptyEnvironment: true };
    let release;
    return {
      evidence,
      close() {
        return release ??= (async () => {
          try {
            child.stdin.end();
            const result = await closed;
            evidence.exit = { ...result, reaped: true };
            check(!expired && !result.spawnError && result.code === 0 && result.signal === null, 'blocker-release-exit');
            await reaped([owner]);
          } finally {
            clearTimeout(timer);
            stop();
            await closed;
            await handle.close();
          }
        })();
      },
    };
  } catch (error) {
    clearTimeout(timer);
    stop();
    await closed;
    await handle.close();
    throw error;
  }
}
async function waiterEvidence(lock, binding, images) {
  const owner = await processIdentity(lock.pid);
  check(owner && owner.state !== 'Z' && owner.parentPid !== process.pid, 'live-host-waiter');
  check(sameFile(await stat(`/proc/${lock.pid}/exe`, { bigint: true }), images.flock.status), 'waiter-system-flock');
  check(sameFile(await stat(`/proc/${lock.pid}/fd/3`, { bigint: true }), binding), 'waiter-pinned-inode');
  const args = (await readFile(`/proc/${lock.pid}/cmdline`, 'utf8')).split('\0').filter(Boolean);
  check(args.length === 5 && args[0] === '/proc/self/fd/4' && args[1] === (lock.mode === 'WRITE' ? '--exclusive' : '--shared')
    && args[2] === '--timeout' && /^[1-9][0-9]*$/.test(args[3]) && args[4] === '3', 'waiter-fixed-argv');
  check((await readFile(`/proc/${lock.pid}/environ`)).length === 0, 'waiter-empty-environment');
  check((await processIdentity(lock.pid))?.birth === owner.birth, 'waiter-lifetime');
  return { ...owner, mode: lock.mode, kernelWaiting: true, pinnedInode: identity(binding), systemExecutableMatch: true, fixedArgv: true, emptyEnvironment: true };
}
async function hostWorkers(parentPid, workerImage) {
  const text = await readFile(`/proc/${parentPid}/task/${parentPid}/children`, 'utf8');
  const children = text.trim().split(/\s+/).filter(Boolean).map(Number);
  check(children.length < 128, 'host-child-bound');
  const workers = [];
  for (const pid of children) {
    try {
      if (!sameFile(await stat(`/proc/${pid}/exe`, { bigint: true }), workerImage)) continue;
      const value = await processIdentity(pid);
      check(value?.parentPid === parentPid && value.state !== 'Z', 'live-static-worker');
      workers.push(value);
    } catch (error) { if (!['ENOENT', 'ESRCH'].includes(error.code)) throw error; }
  }
  return workers;
}

export async function verifySharedFile(context) {
  const { hostRoot, sessionId, secondSessionId, file, fileB, a, b, cli, rpc, events } = context;
  const fixtures = { A: a, B: b }, sessions = { A: sessionId, B: secondSessionId };
  const evidence = { scope: 'same-inode-independent-packages-and-native-sessions', cases: [], commands: [] };
  const calls = [], processes = [];
  let images, held, failure, changed = false;
  let original, originalB, binding, workerImage, inventory;
  const grants = value => value.grants.map(grant => grant.op + ':' + grant.resource).sort();
  async function inventoryState() {
    const values = await cli('shared-owner-list', ['list']);
    return ['A', 'B'].map(role => {
      const fixture = fixtures[role], value = values.find(item => item.id === fixture.id);
      check(value?.digest === fixture.digest && value.enabled, 'original-enabled-packages');
      return { role, grants: grants(value) };
    });
  }
  async function manage(role, verb, op, target) {
    const fixture = fixtures[role];
    return cli('shared-' + role.toLowerCase() + '-' + verb + '-' + op,
      [verb, fixture.id, fixture.digest, op, 'note', ...(target === undefined ? [] : [target])]);
  }
  async function start(role, op, { input, text, reason, label } = {}) {
    const command = fixtures[role].value.commands.filter(value => value.op === op && value.resource === 'note');
    check(command.length === 1, 'fixture-file-command');
    const name = 'gxext-' + command[0].name;
    const catalog = await rpc('commands/list', { agentId: sessions[role] });
    check(catalog.filter(value => value.name === name).length === 1, 'native-command-listed');
    const before = new Set((await events(role)).filter(event => event.type === 'command/run').map(event => event.data.commandId));
    const call = { role, name, before, settled: false };
    calls.push(call);
    call.done = (async () => {
      const value = await rpc('commands/execute', { agentId: sessions[role], line: '/' + name + (input === undefined ? '' : ' ' + input), submittedAttachments: [] });
      check(value && /^[\w:.-]{1,160}$/.test(value.commandId ?? ''), 'native-command-id');
      check(!call.commandId || call.commandId === value.commandId, 'pending-command-identity');
      const result = value.result;
      check(result && Object.keys(result).sort().join(',') === 'kind,text'
        && result.kind === (reason ? 'error' : 'success') && typeof result.text === 'string', 'native-result');
      const page = await events(role), pair = page.filter(event => event.data?.commandId === value.commandId);
      check(pair.map(event => event.type).join(',') === 'command/run,command/done'
        && pair[0].data.name === name && pair[1].data.text === result.text && pair[0].seq < pair[1].seq, 'native-event-pair');
      if (reason) check([...new Set(result.text.match(/\bF107_[A-Z_]+\b/g) ?? [])].join(',') === reason, 'native-explicit-reason');
      else check(result.text === (op === 'write' ? `Wrote ${Buffer.byteLength(input)} bytes.` : text), 'native-exact-result');
      const receipt = { case: label, session: role, name, commandId: value.commandId, route: 'commands/execute',
        ...(input === undefined ? {} : { input: summary(input) }),
        result: { kind: result.kind, ...(reason ? { reason } : { ...summary(result.text), exactMatch: true }) },
        events: pair.map(event => ({ type: event.type, seq: event.seq })) };
      evidence.commands.push(receipt);
      return receipt;
    })();
    call.done.then(() => { call.settled = true; }, () => { call.settled = true; });
    return call;
  }
  async function pendingEvent(call) {
    const page = await events(call.role);
    const runs = page.filter(event => event.type === 'command/run' && event.data.name === call.name && !call.before.has(event.data.commandId));
    check(runs.length === 1 && !page.some(event => event.type === 'command/done' && event.data.commandId === runs[0].data.commandId), 'native-still-running');
    call.commandId = runs[0].data.commandId;
    return { commandId: call.commandId, type: runs[0].type, seq: runs[0].seq, session: call.role };
  }
  async function queued(count, active) {
    return observe(async () => {
      check(active.every(call => !call.settled), 'command-settled-before-lock');
      const locks = await fileLocks(binding), waiters = locks.filter(lock => lock.waiting);
      check(locks.some(lock => !lock.waiting && lock.pid === held.evidence.pid && lock.mode === 'WRITE'), 'external-lock-still-held');
      check(waiters.length <= count, 'unexpected-file-waiter');
      return waiters.length === count ? waiters : null;
    }, 'kernel-waiter-not-observed');
  }
  async function pair(inputA, inputB, reason) {
    held = await holdFile(file, binding, images);
    const blocker = held.evidence;
    const first = await start('A', 'write', { input: inputA, reason, label: reason ? 'queued-a-revoked' : 'queued-a-complete' });
    const waiterA = await waiterEvidence((await queued(1, [first]))[0], binding, images);
    check(waiterA.mode === 'WRITE', 'exclusive-writer-a');
    const workerA = await hostWorkers(waiterA.parentPid, workerImage);
    check(workerA.length === 1, 'one-a-static-worker');
    const second = await start('B', 'write', { input: inputB, label: reason ? 'queued-b-after-a-revoke' : 'queued-b-complete' });
    const waiters = await queued(2, [first, second]);
    check(waiters.some(value => value.pid === waiterA.pid), 'a-remains-queued');
    const waiterB = await waiterEvidence(waiters.find(value => value.pid !== waiterA.pid), binding, images);
    check(waiterB.mode === 'WRITE' && waiterB.parentPid === waiterA.parentPid, 'independent-host-writers');
    const workers = await hostWorkers(waiterB.parentPid, workerImage);
    const workerB = workers.filter(value => processKey(value) !== processKey(workerA[0]));
    check(workers.length === 2 && workerB.length === 1, 'two-static-workers');
    processes.push(waiterA, waiterB, ...workers);
    return { first, second, waiterA, waiterB, workerA, workerB, workers, blocker,
      running: [await pendingEvent(first), await pendingEvent(second)] };
  }
  async function nativeReadback(text, label) {
    for (const role of ['A', 'B']) await (await start(role, 'read', { text, label: label + '-' + role.toLowerCase() })).done;
  }
  try {
    check(sessionId !== secondSessionId && a.id !== b.id && a.file === file && b.file === fileB, 'independent-inputs');
    binding = await stat(file, { bigint: true });
    const bindingB = await stat(fileB, { bigint: true });
    check(binding.isFile() && bindingB.isFile() && !sameFile(binding, bindingB), 'original-distinct-files');
    original = await readFile(file); originalB = await readFile(fileB);
    check(original.length > 0 && original.length <= LIMIT && originalB.length <= LIMIT, 'original-file-bound');
    utf8.decode(original); utf8.decode(originalB);
    inventory = await inventoryState();
    check(inventory.every(value => ['read:note', 'write:note'].every(key => value.grants.includes(key))), 'original-file-grants');
    images = await systemImages();
    workerImage = await stat(join(hostRoot, 'scripts', 'gxde-restricted-worker'), { bigint: true });
    check(workerImage.isFile(), 'installed-static-worker');
    evidence.inode = identity(binding);
    changed = true;
    for (const role of ['A', 'B']) for (const op of ['read', 'write']) await manage(role, 'grant', op, file);
    await nativeReadback(utf8.decode(original), 'shared-original-read');

    const inputA = payload('A-full', LIMIT), inputB = payload('B-short', 24579);
    const writes = await pair(inputA, inputB);
    check((await readFile(file)).equals(original), 'queued-writes-have-no-effect');
    await held.close(); held = undefined;
    const results = await Promise.all([writes.first.done, writes.second.done]);
    await reaped([writes.waiterA, writes.waiterB, ...writes.workers]);
    const complete = await readFile(file);
    const winner = complete.equals(Buffer.from(inputA)) ? 'A' : complete.equals(Buffer.from(inputB)) ? 'B' : null;
    check(winner, 'torn-write-or-truncate');
    check((await readFile(fileB)).equals(originalB), 'unbound-b-file-unchanged');
    await nativeReadback(utf8.decode(complete), 'shared-complete-readback');
    evidence.cases.push({ case: 'two-full-queued-writes', blocker: writes.blocker, waiters: [writes.waiterA, writes.waiterB],
      workers: writes.workers, running: writes.running, results, final: { ...summary(complete), exactPayload: winner }, reaped: true });

    held = await holdFile(file, binding, images);
    const readBlocker = held.evidence;
    const reader = await start('B', 'read', { text: utf8.decode(complete), label: 'queued-shared-reader' });
    const readWaiter = await waiterEvidence((await queued(1, [reader]))[0], binding, images);
    check(readWaiter.mode === 'READ', 'reader-shared-flock');
    const readWorkers = await hostWorkers(readWaiter.parentPid, workerImage);
    check(readWorkers.length === 1, 'one-reading-static-worker');
    processes.push(readWaiter, ...readWorkers);
    const reading = await pendingEvent(reader);
    await held.close(); held = undefined;
    const readResult = await reader.done;
    await reaped([readWaiter, ...readWorkers]);
    evidence.cases.push({ case: 'whole-file-shared-read', blocker: readBlocker, waiter: readWaiter, workers: readWorkers,
      running: reading, result: readResult, exactReadback: summary(complete), reaped: true });

    const revoked = await pair(payload('A-revoked', 60007), payload('B-survives', 41003), 'F107_REVOKED');
    check((await readFile(file)).equals(complete), 'second-queue-no-effect');
    await manage('A', 'revoke', 'write');
    // Check actual process disappearance immediately after owner acknowledgement,
    // before awaiting the command's RPC. A transport timeout is never cessation.
    await reaped([revoked.waiterA, ...revoked.workerA]);
    check((await readFile(file)).equals(complete), 'revoked-writer-zero-change');
    const revokedResult = await revoked.first.done;
    const remaining = await queued(1, [revoked.second]);
    check(remaining[0].pid === revoked.waiterB.pid && remaining[0].mode === 'WRITE'
      && (await processIdentity(revoked.workerB[0].pid))?.birth === revoked.workerB[0].birth, 'b-survives-a-revocation');
    const bStillRunning = await pendingEvent(revoked.second);
    const nextDenied = await (await start('A', 'write', { input: 'F107 next A must not write', reason: 'F107_DENIED', label: 'next-a-write-denied' })).done;
    check((await readFile(file)).equals(complete), 'next-a-denial-zero-change');
    check((await queued(1, [revoked.second]))[0].pid === revoked.waiterB.pid, 'only-b-still-waiting');
    await held.close(); held = undefined;
    const allowedResult = await revoked.second.done;
    await reaped([revoked.waiterB, ...revoked.workerB]);
    const afterRevoke = await readFile(file), expectedB = payload('B-survives', 41003);
    check(afterRevoke.equals(Buffer.from(expectedB)), 'surviving-b-exact-file');
    await nativeReadback(expectedB, 'shared-revocation-readback');
    evidence.cases.push({ case: 'revoke-queued-a-only', blocker: revoked.blocker, waiters: [revoked.waiterA, revoked.waiterB],
      workers: revoked.workers, running: revoked.running, aReapedAtOwnerReplyObservation: true,
      unchangedAtRevocation: summary(complete), bStillRunning, results: [revokedResult, allowedResult, nextDenied],
      final: summary(afterRevoke), exactPayload: 'B', reaped: true });
  } catch (error) { failure = safe(error); }
  finally {
    try {
      try { await held?.close(); } catch (error) { failure ??= safe(error); }
      held = undefined;
      if (changed) {
        // Real owner revocation drains effects even if an RPC or observation failed.
        const drains = await Promise.allSettled(['A', 'B'].map(role => manage(role, 'revoke', 'write')));
        await Promise.allSettled(calls.map(call => call.done));
        check(drains.every(result => result.status === 'fulfilled'), 'owner-cleanup-drain');
        await reaped(processes);
        const probe = await holdFile(file, binding, images);
        await probe.close();
        for (const role of ['A', 'B']) for (const op of ['read', 'write']) await manage(role, 'grant', op, role === 'A' ? file : fileB);
        await (await start('A', 'write', { input: utf8.decode(original), label: 'restore-original-a-bytes' })).done;
        await (await start('A', 'read', { text: utf8.decode(original), label: 'restored-a-native-read' })).done;
        await (await start('B', 'read', { text: utf8.decode(originalB), label: 'restored-b-native-read' })).done;
        check((await readFile(file)).equals(original) && (await readFile(fileB)).equals(originalB), 'restored-exact-files');
        check(JSON.stringify(await inventoryState()) === JSON.stringify(inventory), 'restored-original-grants');
        evidence.cleanup = { externalLocksReleased: true, exclusiveLockReacquired: probe.evidence,
          helpersAndWorkersReaped: true, ownerGrantsRestored: true, exactFilesRestored: true };
      }
    } catch (error) { failure ??= safe(error); }
    finally {
      await Promise.allSettled(calls.map(call => call.done));
      const closes = await Promise.allSettled(Object.values(images ?? {}).map(image => image.handle.close()));
      if (closes.some(result => result.status !== 'fulfilled')) failure ??= fail('system-image-close');
    }
  }
  if (failure) throw failure;
  return evidence;
}
