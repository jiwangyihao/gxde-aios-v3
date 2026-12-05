import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, mkdir, mkdtemp, open, readFile, realpath, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, join, relative, sep } from 'node:path';

const kind = 'gxde-native-windows-host-preparation';
const errorFields = error => ({ name: error.name, code: error.code ?? null, errno: error.errno ?? null, syscall: error.syscall ?? null });
const inside = (root, path) => { const tail = relative(root, path); return tail !== '' && tail !== '..' && !tail.startsWith('..' + sep) && !isAbsolute(tail); };

export async function fileSha256(path, expected) {
  if (expected !== undefined && !/^[a-f0-9]{64}$/.test(expected)) throw new Error('An approved lowercase SHA-256 is required');
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  const actual = hash.digest('hex');
  if (expected !== undefined && actual !== expected) throw new Error('Approved tool SHA-256 mismatch: ' + path);
  return actual;
}

/** Each run gets fresh source installation, state and output; only download caches may be reused. */
export async function openPreparationAttempt(state, binding, cacheFrom) {
  const absent = async path => {
    try { await lstat(path); } catch (error) { if (error.code === 'ENOENT') return; throw error; }
    throw new Error('Preparation requires an absent path: ' + path);
  };
  await absent(state);
  await absent(binding.output);
  await absent(join(binding.source, 'node_modules'));
  if (relative(await realpath(dirname(state)), dirname(state))) throw new Error('State parent must be canonical');
  let previous = null, caches = null;
  if (cacheFrom) {
    const info = await lstat(cacheFrom);
    if (!info.isDirectory() || info.isSymbolicLink() || relative(await realpath(cacheFrom), cacheFrom)) throw new Error('Cache source must be its original canonical state directory');
    if (cacheFrom === state || inside(cacheFrom, state) || inside(state, cacheFrom)) throw new Error('New state must not overlap the previous state');
    const receiptPath = join(cacheFrom, 'result.json'), file = await realpath(receiptPath);
    if (!inside(cacheFrom, file) || !(await lstat(receiptPath)).isFile()) throw new Error('Cache receipt must be a regular file inside its original state root');
    const bytes = await readFile(file), prior = JSON.parse(bytes);
    if (prior.kind !== kind || prior.ok !== false || !Array.isArray(prior.steps) || !prior.steps.length
      || prior.status === 'running') throw new Error('Cache reuse requires a failed preparation receipt');
    for (const field of ['platform', 'arch', 'nodeVersion', 'nodeAbi', 'bunVersion', 'manifestSha256', 'lockSha256']) {
      if (prior[field] !== binding[field]) throw new Error('Cache identity mismatch: ' + field);
    }
    for (const [oldPath, newPath] of [[prior.source, binding.source], [prior.output, binding.output]]) {
      if (typeof oldPath !== 'string' || oldPath === newPath || inside(oldPath, newPath) || inside(newPath, oldPath)) throw new Error('Do not reuse a previous source installation or output');
    }
    for (const [name, field] of [['package.json', 'manifestSha256'], ['bun.lock', 'lockSha256']]) {
      if (createHash('sha256').update(await readFile(join(prior.source, name))).digest('hex') !== binding[field]) throw new Error('Previous source identity changed: ' + name);
    }
    if (relative(await realpath(prior.nodeExecutable), await realpath(binding.nodeExecutable))) throw new Error('Cache Node executable changed');
    const oldBun = prior.bunExecutable ?? prior.steps.find(step => step.name === 'install')?.binary;
    if (!oldBun || relative(await realpath(oldBun), await realpath(binding.bunExecutable))) throw new Error('Cache Bun executable changed');
    for (const field of ['nodeSha256', 'bunSha256']) if (prior[field] !== undefined && prior[field] !== binding[field]) throw new Error('Cache tool bytes changed: ' + field);
    caches = {};
    for (const name of ['bun-cache', 'npm-cache']) {
      const path = join(cacheFrom, name), actual = await realpath(path), stat = await lstat(path);
      if (!stat.isDirectory() || stat.isSymbolicLink() || relative(actual, path) || !inside(cacheFrom, actual)) throw new Error('Download cache must stay inside its private original state root');
      caches[name] = actual;
    }
    previous = { path: file, sha256: createHash('sha256').update(bytes).digest('hex'), schemaVersion: prior.schemaVersion ?? 1,
      reuse: 'download-cache-only', sourceInstallationReused: false, outputReused: false };
  }
  await mkdir(state, { mode: 0o700 });
  const directory = await mkdtemp(join(state, 'attempt-'));
  const path = join(state, 'result.json');
  const receipt = { kind, schemaVersion: 2, ...binding, started: new Date().toISOString(), previous, caches,
    ok: false, status: 'running', steps: [] };
  const save = () => writeFile(path, JSON.stringify(receipt, null, 2) + '\n', { mode: 0o600 });
  await save();
  return { directory, path, receipt, caches, save };
}

/** Stream child output to owned files; exit, signal, spawn errors and owner termination stay distinct. */
export async function runPreparationStep(attempt, name, binary, args, { cwd, env, timeoutMs, signal }) {
  if (!/^[a-z][a-z-]*$/.test(name) || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 2147483647) throw new Error('Invalid preparation step or deadline');
  const record = { name, binary, args, cwd, pid: null, started: new Date().toISOString(), finished: null,
    timeoutMs, durationMs: null, exit: null, signal: null, timedOut: false, aborted: false, spawnError: null,
    termination: null, stdout: join(attempt.directory, name + '.stdout.log'), stderr: join(attempt.directory, name + '.stderr.log') };
  const stdout = await open(record.stdout, 'wx', 0o600);
  let stderr;
  try { stderr = await open(record.stderr, 'wx', 0o600); }
  catch (error) { await stdout.close(); throw error; }
  attempt.receipt.steps.push(record);
  const started = performance.now();
  let child, timer, escalation, stopping, cleanupError;
  const closed = Promise.withResolvers();
  const active = () => child && child.exitCode === null && child.signalCode === null;
  async function terminate(reason) {
    if (stopping || !active()) return stopping;
    record.timedOut = reason === 'deadline'; record.aborted = reason === 'owner-cancel';
    record.termination = { reason, method: process.platform === 'win32' ? 'owned-taskkill-tree' : 'owned-process-group', targetPid: child.pid, exit: null, signal: null, error: null };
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
          await new Promise(resolve => {
            terminator.once("error", error => { record.termination.error = errorFields(error); });
            terminator.once("close", (code, signal) => { record.termination.exit = code; record.termination.signal = signal; resolve(); });
          }).finally(() => clearTimeout(limit));
        } catch (error) { record.termination.error = errorFields(error); }
        finally {
          for (const handle of [toolOut, toolErr]) if (handle) {
            try { await handle.close(); } catch (error) { record.termination.logError = errorFields(error); }
          }
        }
        if ((record.termination.exit !== 0 || record.termination.error) && active()) {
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
    record.pid = child.pid ?? null;
    child.once('error', error => { record.spawnError = errorFields(error); });
    child.once('close', (code, signal) => { record.exit = code; record.signal = signal; closed.resolve(); });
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
  if (record.exit !== 0 || record.signal !== null || record.spawnError || record.timedOut || record.aborted) {
    const failure = new Error(name + ' failed; inspect the private attempt receipt and stdout/stderr');
    failure.code = record.spawnError?.code ?? (record.timedOut ? 'STEP_TIMEOUT' : record.aborted ? 'STEP_CANCELLED' : 'STEP_FAILED');
    throw failure;
  }
  return record;
}
