import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { constants, createReadStream } from 'node:fs';
import { chmod, copyFile, lstat, mkdir, mkdtemp, open, readdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { basename, dirname, isAbsolute, join, posix, relative, sep, win32 } from 'node:path';

const kind = 'gxde-native-windows-host-preparation';
const errorFields = error => ({ name: error.name, code: error.code ?? null, errno: error.errno ?? null, syscall: error.syscall ?? null });
const inside = (root, path) => { const tail = relative(root, path); return tail !== '' && tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail); };

export function localPreparationPath(value, platform = process.platform) {
  const paths = platform === 'win32' ? win32 : posix;
  if (typeof value !== 'string' || !paths.isAbsolute(value) || value.includes('\0')) throw new Error('Preparation requires an absolute local path');
  if (platform === 'win32' && !/^[A-Za-z]:[\\/]/.test(value)) throw new Error('Only selected local-drive paths are supported');
  const path = paths.resolve(value);
  if (platform === 'win32' && path.slice(3).split('\\').some(part => !part || /[. ]$|[:<>"|?*\x00-\x1f]/.test(part)
    || /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(part))) {
    throw new Error('Noncanonical Windows preparation path');
  }
  return path;
}

export function assertSeparatePreparationPaths(namedPaths, platform = process.platform) {
  const paths = platform === 'win32' ? win32 : posix;
  const values = Object.entries(namedPaths).map(([name, path]) => [name, localPreparationPath(path, platform)]);
  const contains = (root, path) => {
    const tail = paths.relative(root, path);
    return tail === '' || tail !== '..' && !tail.startsWith('..' + paths.sep) && !paths.isAbsolute(tail);
  };
  for (let a = 0; a < values.length; a++) for (let b = a + 1; b < values.length; b++) {
    if (contains(values[a][1], values[b][1]) || contains(values[b][1], values[a][1])) {
      throw new Error('Preparation directories overlap: ' + values[a][0] + ' / ' + values[b][0]);
    }
  }
}

export async function canonicalPreparationPath(value) {
  const requested = localPreparationPath(value);
  let actual;
  try { actual = await realpath(requested); }
  catch (error) {
    if (error.code !== 'ENOENT') throw error;
    actual = join(await realpath(dirname(requested)), basename(requested));
  }
  localPreparationPath(actual);
  if (relative(requested, actual)) throw new Error('Preparation path and its parent must be canonical: ' + requested);
  return actual;
}

const processOutcome = () => ({ pid: null, spawned: false, exitObserved: false, exit: null, signal: null,
  spawnError: null, processError: null, close: null });
function observeProcess(child, record, onClose) {
  child.once('spawn', () => { record.spawned = true; record.pid = child.pid; });
  child.once('error', error => { record[record.spawned ? 'processError' : 'spawnError'] = errorFields(error); });
  child.once('exit', (code, signal) => {
    if (record.spawned) { record.exitObserved = true; record.exit = code; record.signal = signal; }
  });
  child.once('close', (code, signal) => { record.close = { code, signal }; onClose(); });
}

export async function fileSha256(path, expected) {
  if (expected !== undefined && !/^[a-f0-9]{64}$/.test(expected)) throw new Error('An approved lowercase SHA-256 is required');
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  const actual = hash.digest('hex');
  if (expected !== undefined && actual !== expected) throw new Error('Approved tool SHA-256 mismatch: ' + path);
  return actual;
}

// New files (optionally filesystem copy-on-write), never hardlinks or preserved directory links.
// A linked/special cache entry is refused rather than followed outside the approved cache.
async function copyDownloadCache(source, destination) {
  const info = await lstat(source);
  if (info.isSymbolicLink() || (!info.isDirectory() && !info.isFile())) {
    throw new Error('Cannot safely copy linked or special cache input; omit --reuse-cache-from to use a new empty cache');
  }
  if (info.isDirectory()) {
    await mkdir(destination, { mode: 0o700 });
    for (const name of await readdir(source)) await copyDownloadCache(join(source, name), join(destination, name));
  } else {
    await copyFile(source, destination, constants.COPYFILE_EXCL | constants.COPYFILE_FICLONE);
    await chmod(destination, (info.mode & 0o777) | 0o200);
  }
}

/** Each run gets fresh source installation, state and output; only download caches may be reused. */
export async function openPreparationAttempt(state, binding, cacheFrom) {
  const selected = { source: localPreparationPath(binding.source), state: localPreparationPath(state), output: localPreparationPath(binding.output) };
  if (cacheFrom) cacheFrom = localPreparationPath(cacheFrom);
  assertSeparatePreparationPaths({ ...selected, ...(cacheFrom ? { oldState: cacheFrom } : {}) });
  for (const [name, path] of Object.entries(selected)) selected[name] = await canonicalPreparationPath(path);
  assertSeparatePreparationPaths(selected);
  const absent = async path => {
    try { await lstat(path); } catch (error) { if (error.code === 'ENOENT') return; throw error; }
    throw new Error('Preparation requires an absent path: ' + path);
  };
  await absent(state);
  await absent(binding.output);
  await absent(join(binding.source, 'node_modules'));
  let previous = null, cacheSources = null;
  if (cacheFrom) {
    cacheFrom = await canonicalPreparationPath(cacheFrom);
    const info = await lstat(cacheFrom);
    if (!info.isDirectory() || info.isSymbolicLink()) throw new Error('Cache source must be its original canonical state directory');
    const receiptPath = join(cacheFrom, 'result.json'), file = await realpath(receiptPath);
    if (!inside(cacheFrom, file) || !(await lstat(receiptPath)).isFile()) throw new Error('Cache receipt must be a regular file inside its original state root');
    const bytes = await readFile(file), prior = JSON.parse(bytes);
    if (prior.kind !== kind || prior.ok !== false || !Array.isArray(prior.steps) || !prior.steps.length
      || prior.status === 'running') throw new Error('Cache reuse requires a failed preparation receipt');
    const previousPaths = { oldSource: localPreparationPath(prior.source), oldState: cacheFrom, oldOutput: localPreparationPath(prior.output) };
    assertSeparatePreparationPaths({ ...selected, ...previousPaths });
    for (const [name, path] of Object.entries(previousPaths)) previousPaths[name] = await canonicalPreparationPath(path);
    assertSeparatePreparationPaths({ ...selected, ...previousPaths });
    for (const field of ['platform', 'arch', 'nodeVersion', 'nodeAbi', 'bunVersion', 'manifestSha256', 'lockSha256']) {
      if (prior[field] !== binding[field]) throw new Error('Cache identity mismatch: ' + field);
    }
    for (const [name, field] of [['package.json', 'manifestSha256'], ['bun.lock', 'lockSha256']]) {
      if (createHash('sha256').update(await readFile(join(prior.source, name))).digest('hex') !== binding[field]) throw new Error('Previous source identity changed: ' + name);
    }
    if (relative(await realpath(localPreparationPath(prior.nodeExecutable)), await realpath(localPreparationPath(binding.nodeExecutable)))) throw new Error('Cache Node executable changed');
    const oldBun = prior.bunExecutable ?? prior.steps.find(step => step.name === 'install')?.binary;
    if (!oldBun || relative(await realpath(localPreparationPath(oldBun)), await realpath(localPreparationPath(binding.bunExecutable)))) throw new Error('Cache Bun executable changed');
    for (const field of ['nodeSha256', 'bunSha256']) if (prior[field] !== undefined && prior[field] !== binding[field]) throw new Error('Cache tool bytes changed: ' + field);
    cacheSources = {};
    for (const name of ['bun-cache', 'npm-cache']) {
      const path = join(cacheFrom, name), actual = await realpath(path), stat = await lstat(path);
      if (!stat.isDirectory() || stat.isSymbolicLink() || relative(actual, path) || !inside(cacheFrom, actual)) throw new Error('Download cache must stay inside its private original state root');
      cacheSources[name] = actual;
    }
    previous = { path: file, sha256: createHash('sha256').update(bytes).digest('hex'), schemaVersion: prior.schemaVersion ?? 1,
      reuse: 'read-only-cache-copy', sourceInstallationReused: false, outputReused: false };
  }
  await mkdir(state, { mode: 0o700 });
  const directory = await mkdtemp(join(state, 'attempt-'));
  const caches = cacheSources ? Object.fromEntries(Object.keys(cacheSources).map(name => [name, join(state, name)])) : null;
  const path = join(state, 'result.json');
  const receipt = { kind, schemaVersion: 3, ...binding, started: new Date().toISOString(), previous, cacheSources, caches,
    ok: false, status: 'running', steps: [] };
  const save = () => writeFile(path, JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  await save();
  if (cacheSources) {
    try {
      for (const [name, source] of Object.entries(cacheSources)) await copyDownloadCache(source, caches[name]);
      receipt.cacheCopyComplete = true;
      await save();
    } catch (error) {
      receipt.status = 'failed';
      receipt.error = { phase: 'cache-copy', message: error.message, code: error.code ?? null };
      receipt.finished = new Date().toISOString();
      await save();
      throw error;
    }
  }
  return { directory, path, receipt, caches, save };
}

/** Stream child output to owned files; exit, signal, spawn errors and owner termination stay distinct. */
export async function runPreparationStep(attempt, name, binary, args, { cwd, env, timeoutMs, signal }) {
  if (!/^[a-z][a-z-]*$/.test(name) || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 2147483647) throw new Error('Invalid preparation step or deadline');
  const record = { ...processOutcome(), name, binary, args, cwd, started: new Date().toISOString(), finished: null,
    timeoutMs, durationMs: null, timedOut: false, aborted: false,
    termination: null, stdout: join(attempt.directory, name + '.stdout.log'), stderr: join(attempt.directory, name + '.stderr.log') };
  const stdout = await open(record.stdout, 'wx', 0o600);
  let stderr;
  try { stderr = await open(record.stderr, 'wx', 0o600); }
  catch (error) { await stdout.close(); throw error; }
  attempt.receipt.steps.push(record);
  const started = performance.now();
  let child, timer, escalation, stopping, cleanupError;
  const closed = Promise.withResolvers();
  const active = () => record.spawned && child.exitCode === null && child.signalCode === null;
  async function terminate(reason) {
    if (stopping || !active()) return stopping;
    record.timedOut = reason === 'deadline'; record.aborted = reason === 'owner-cancel';
    record.termination = { ...processOutcome(), reason, method: process.platform === 'win32' ? 'owned-taskkill-tree' : 'owned-process-group', targetPid: child.pid, error: null };
    stopping = (async () => {
      if (process.platform === 'win32') {
        const systemRoot = env.SystemRoot ?? env.SYSTEMROOT;
        record.termination.stdout = join(attempt.directory, name + ".termination.stdout.log");
        record.termination.stderr = join(attempt.directory, name + ".termination.stderr.log");
        let toolOut, toolErr;
        try {
          toolOut = await open(record.termination.stdout, "wx", 0o600);
          toolErr = await open(record.termination.stderr, "wx", 0o600);
          const terminator = spawn(join(systemRoot, "System32", "taskkill.exe"), ["/PID", String(child.pid), "/T", "/F"],
            { env, windowsHide: true, stdio: ["ignore", toolOut.fd, toolErr.fd] });
          const limit = setTimeout(() => {
            record.termination.utilityDeadlineTriggered = true;
            terminator.kill("SIGKILL");
            if (active()) child.kill("SIGKILL");
          }, 5000);
          await new Promise(resolve => observeProcess(terminator, record.termination, resolve)).finally(() => clearTimeout(limit));
        } catch (error) { record.termination.error = errorFields(error); }
        finally {
          for (const handle of [toolOut, toolErr]) if (handle) {
            try { await handle.close(); } catch (error) { record.termination.logError = errorFields(error); }
          }
        }
        if ((record.termination.exit !== 0 || record.termination.error || record.termination.spawnError || record.termination.processError) && active()) {
          record.termination.fallback = "owned-child-SIGKILL";
          child.kill("SIGKILL");
        }
      } else {
        try { process.kill(-child.pid, 'SIGTERM'); }
        catch (error) { if (error.code !== 'ESRCH') record.termination.error = errorFields(error); }
        escalation = setTimeout(() => {
          if (!active()) return;
          record.termination.escalated = true;
          try { process.kill(-child.pid, 'SIGKILL'); }
          catch (error) { if (error.code !== 'ESRCH') record.termination.error = errorFields(error); }
        }, 1000);
      }
    })();
    return stopping;
  }
  const abort = () => { void terminate('owner-cancel'); };
  try {
    await attempt.save();
    if (signal?.aborted) { record.aborted = true; throw new Error('Preparation cancelled before spawn'); }
    child = spawn(binary, args, { cwd, env, windowsHide: true, detached: process.platform !== 'win32', stdio: ['ignore', stdout.fd, stderr.fd] });
    observeProcess(child, record, () => closed.resolve());
    timer = setTimeout(() => { void terminate('deadline'); }, timeoutMs);
    signal?.addEventListener('abort', abort, { once: true });
    await attempt.save();
    await closed.promise;
    if (stopping) await stopping;
  } finally {
    clearTimeout(timer); clearTimeout(escalation); signal?.removeEventListener('abort', abort);
    if (active()) { await terminate('owner-cancel'); await closed.promise; clearTimeout(escalation); }
    record.finished = new Date().toISOString();
    record.durationMs = Math.round(performance.now() - started);
    for (const handle of [stdout, stderr]) { try { await handle.close(); } catch (error) { cleanupError ??= error; } }
    await attempt.save();
  }
  if (cleanupError) throw cleanupError;
  if (!record.spawned || !record.exitObserved || record.exit !== 0 || record.signal !== null || record.spawnError || record.processError || record.timedOut || record.aborted) {
    const failure = new Error(name + ' failed; inspect the private attempt receipt and stdout/stderr');
    failure.code = record.spawnError?.code ?? (record.timedOut ? 'STEP_TIMEOUT' : record.aborted ? 'STEP_CANCELLED' : 'STEP_FAILED');
    throw failure;
  }
  return record;
}
