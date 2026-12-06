// One installed native Host; two real, independently created session authorities.
// Run the bundled /runtime Node with cwd=HOME=/tmp/f052-host (fresh, mode 0700),
// no display/bus, and private stdin/stdout. The outer runner supplies namespaces,
// F052_OUTER_{PID,MNT,NET}, /input/note.txt (read-only), and /probe/reader.py.
import { createHash, randomUUID } from 'node:crypto';
import { link, lstat, mkdir, readFile, readdir, readlink, realpath, unlink, writeFile } from 'node:fs/promises';
import { networkInterfaces } from 'node:os';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

// Neither native logs nor exception/provider payloads belong on this channel.
// Only the private ready reply contains the native launch capability; never log it.
const controlWrite = process.stdout.write.bind(process.stdout);
const diagnosticWrite = process.stderr.write.bind(process.stderr);
for (const stream of [process.stdout, process.stderr]) stream.write = (_chunk, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (typeof done === 'function') queueMicrotask(done);
  return true;
};

const HOME = '/tmp/f052-host', WORK = HOME + '/workspace', RUNTIME = '/runtime';
const TARGET = '/input/note.txt', RELEASE = WORK + '/f052-release';
const COMMAND = 'exec /usr/bin/python3 -I -S -B -u /probe/reader.py';
const TASK_ARGS = { description: 'Read the owned F052 input without modifying it', command: COMMAND, run_in_background: true };
const POLICY_EVENTS = new Set(['permission/preset', 'sandbox/mode', 'approval/policy']);
const BWRAP = ['--ro-bind', '/', '/', '--dev', '/dev', '--unshare-pid', '--proc', '/proc', '--die-with-parent'];
const DISPLAY_ENV = ['DISPLAY', 'WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'DBUS_SESSION_BUS_ADDRESS',
  'DBUS_SYSTEM_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'];
const hash = value => createHash('sha256').update(value).digest('hex');
const canonical = value => JSON.stringify(value, (_key, row) => row && typeof row === 'object' && !Array.isArray(row)
  ? Object.fromEntries(Object.keys(row).sort().map(key => [key, row[key]])) : row);
const same = (a, b) => canonical(a) === canonical(b);
class Failure extends Error {}
function requireThat(value, code) { if (!value) throw new Failure(code); }
const failureCode = error => error instanceof Failure ? error.message : 'F052_HOST_FAILURE';
const abort = new AbortController(), waiters = new Set();
let host, A, B, target, namespaces, launcher, confinedArgv, closePromise, fatal;
let starting = false, started = false, released = false, completed = false, closing = false, cleanQuit = false;
let taskId = null, registration, settlement, completion, followTask, followAbort, nativeAllow, nativeResult;
let allowCount = 0, dispatches = 0, results = 0, confinements = 0, spawns = 0, starts = 0, finishes = 0, cancels = 0;
let bGates = 0, bRequests = 0, bOutcomes = 0, bDispatches = 0, bResults = 0, bReads = 0, bCancels = 0, modelReceipts = 0;
let pendingB, finalB, lastRead, readerIdentity, doneRead, pendingOutput = '', outputNext = 0, outputBytes = 0;
let outputSha256, resultMatches = null;
const outputHash = createHash('sha256'), supportProbes = new Map();
const releaseText = 'F052 ' + randomUUID() + '\n';
const input = createInterface({ input: process.stdin, terminal: false });
const requests = input[Symbol.asyncIterator]();
function wake() { for (const check of [...waiters]) check(); }
function invalidate(error) { fatal ??= error instanceof Failure ? error : new Failure('F052_OBSERVATION'); wake(); }
function interrupt(code) { invalidate(new Failure(code)); abort.abort(fatal); input.close(); }
function healthy() { if (fatal) throw fatal; abort.signal.throwIfAborted(); }
function passive(check) { try { check(); } catch (error) { invalidate(error); } wake(); }
process.on('uncaughtException', () => interrupt('F052_UNCAUGHT'));
process.on('unhandledRejection', () => interrupt('F052_UNHANDLED'));
process.on('SIGTERM', () => interrupt('F052_INTERRUPTED'));
process.on('SIGINT', () => interrupt('F052_INTERRUPTED'));
process.stdout.on('error', () => interrupt('F052_CONTROL_CLOSED'));
process.stderr.on('error', () => interrupt('F052_DIAGNOSTIC_CLOSED'));
const deadline = setTimeout(() => interrupt('F052_HOST_TIMEOUT'), 180000);
function reply(value) {
  return new Promise((resolve, reject) => controlWrite(JSON.stringify(value) + '\n', error => error ? reject(error) : resolve()));
}
function until(predicate, code, milliseconds = 8000) {
  return new Promise((resolve, reject) => {
    const stop = () => { clearTimeout(timer); waiters.delete(check); };
    const check = () => {
      try { healthy(); if (predicate()) { stop(); resolve(); } }
      catch (error) { stop(); reject(error); }
    };
    const timer = setTimeout(() => { stop(); reject(new Failure(code)); }, milliseconds);
    waiters.add(check); check();
  });
}
async function bounded(promise, milliseconds, code) {
  let timer;
  try { return await Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Failure(code)), milliseconds);
  })]); } finally { clearTimeout(timer); }
}
function textOf(message) {
  return message.content.filter(part => part.type === 'text').map(part => part.text).join('\n');
}
function mountFor(path, contents) {
  let best;
  for (const line of contents.trim().split('\n')) {
    const fields = line.split(' '), point = fields[4].replace(/\\([0-7]{3})/g, (_all, octal) => String.fromCharCode(parseInt(octal, 8)));
    if ((path === point || path.startsWith(point.replace(/\/$/, '') + '/')) && (!best || point.length > best.point.length))
      best = { point, options: fields[5].split(',') };
  }
  return best;
}

// The context fixture's existing deny-by-default child guard is retained. These
// are only the stock kernel/manager capability probes and the one exact native
// confined reader. No command, runner, argv, approval or successful result is substituted.
function allowChild(kind, program, args, options) {
  if (!starting || allowCount !== 1 || dispatches !== 1 || !Array.isArray(args)) return false;
  let probe;
  if (kind === 'spawnSync' && options?.timeout > 0 && options.timeout <= 5000) {
    if (program === 'bwrap' && same(args, [...BWRAP, '--', 'true'])) probe = 'bwrap';
    if (program === launcher && same(args, ['--probe'])) probe = 'landlock';
    if (program === 'systemd-run') {
      const unit = args.find(arg => typeof arg === 'string' && arg.startsWith('--unit='));
      if (unit && new RegExp('^--unit=dsh-subprocess-probe-' + process.pid + '-[0-9a-f]{12}$').test(unit)) {
        const prefix = ['--user', '--scope', '--quiet', '--collect'];
        const tail = [unit, '--', 'systemctl', '--user', 'show', unit.slice(7) + '.scope', '--property=ActiveState', '--value'];
        if (same(args, [...prefix, '--expand-environment=no', ...tail]) || same(args, [...prefix, ...tail])) probe = 'manager';
      }
    }
    if (probe) {
      const count = (supportProbes.get(probe) ?? 0) + 1;
      supportProbes.set(probe, count);
      return count <= (probe === 'manager' ? 2 : 1);
    }
  }
  if (kind === 'spawn' && confinedArgv && same([program, ...args], confinedArgv) && spawns === 0 &&
      options?.cwd === WORK && options.env?.DSH_SESSION_ID === A.sessionId && options.detached === true &&
      same(options.stdio, ['ignore', 'pipe', 'pipe']) && DISPLAY_ENV.every(key => !options.env[key])) {
    spawns++;
    return true;
  }
  invalidate(new Failure('F052_UNEXPECTED_CHILD'));
  return false;
}

function authority(plan) {
  const session = plan.agent.session, ctx = host.ctx;
  const policy = plan.agent.ctx.get('sandboxPolicy').resolve({ session });
  const events = session.snapshotEvents().filter(event => POLICY_EVENTS.has(event.type));
  const value = { sessionId: session.id, preset: ctx.permissionPresets.current(session), policy,
    approvalPolicy: ctx.approval.effectivePolicy(session), events };
  requireThat(session.id === plan.sessionId && session.header.cwd === plan.path && value.preset === 'read-only' &&
    policy.mode === 'read-only' && policy.sessionId === plan.sessionId && policy.workspaceRoot === plan.path &&
    !policy.additionalWritableRoots?.length && value.approvalPolicy === 'ask', 'F052_AUTHORITY_SCOPE');
  for (const [type, key, expected] of [['permission/preset', 'preset', 'read-only'], ['sandbox/mode', 'mode', 'read-only'],
    ['approval/policy', 'policy', 'ask']]) {
    const rows = events.filter(event => event.type === type);
    requireThat(rows.length === 1 && rows[0].data[key] === expected, 'F052_POLICY_JOURNAL');
  }
  requireThat(events.length === 3, 'F052_EXTRA_POLICY');
  const serialized = canonical(value);
  if (plan.authority !== undefined) requireThat(serialized === plan.authority, 'F052_AUTHORITY_CHANGED');
  return serialized;
}
async function sessionEvents(plan) {
  const cut = await host.ctx.sessionQuery.observeSession(plan.sessionId, { projectionMode: 'none' });
  try {
    requireThat(cut.header.id === plan.sessionId && cut.header.cwd === plan.path, 'F052_EVENT_SESSION');
    const page = await host.rpc('session/events', {
      request: { address: { kind: 'session', sessionId: plan.sessionId }, maxMessages: 128, throughSeq: cut.cursor },
    });
    requireThat(!page.hasMore && page.cursor === cut.cursor && page.records.length === cut.events.length &&
      Number.isSafeInteger(page.cursor) && page.cursor >= plan.cursor, 'F052_EVENT_CUT');
    for (let i = 0; i < page.records.length; i++) {
      const record = page.records[i], native = cut.events[i];
      requireThat(record.type === 'event' && native && record.event.seq === i && same(record.event, native), 'F052_NATIVE_EVENT_RECEIPT');
      const digest = hash(canonical(record.event));
      if (i < plan.eventDigests.length) requireThat(digest === plan.eventDigests[i], 'F052_HISTORY_REWRITTEN');
      else plan.eventDigests.push(digest);
    }
    requireThat(page.records.length === plan.eventDigests.length, 'F052_HISTORY_SHORTENED');
    plan.cursor = page.cursor;
    return page;
  } finally { cut[Symbol.dispose](); }
}
function checkCall(exec) {
  if (exec.agent?.session.id === A.sessionId) {
    requireThat(starting && exec.name === 'bash' && exec.callId === A.callId && same(exec.arguments, TASK_ARGS), 'F052_A_TOOL_SCOPE');
    return A;
  }
  requireThat(exec.agent?.session.id === B.sessionId && exec.name === 'read' && exec.callId === B.callId &&
    same(exec.arguments, { file_path: 'note.txt' }), 'F052_B_TOOL_SCOPE');
  return B;
}
function installObservers() {
  const ctx = host.ctx;
  ctx.on('tools/pre-execute', async (exec, next) => {
    const plan = checkCall(exec), decision = await next();
    if (plan === A) {
      requireThat(++allowCount === 1 && decision.kind === 'allow' && !exec.signal.aborted, 'F052_NATIVE_ALLOW_REQUIRED');
      nativeAllow = canonical(decision);
    } else requireThat(++bGates === 1 && decision.kind === 'ask', 'F052_NATIVE_READ_ASK_REQUIRED');
    wake();
    return decision;
  }, { global: true, prepend: true });
  ctx.on('tools/execute', (exec, next) => {
    const plan = checkCall(exec);
    if (plan === A) {
      requireThat(allowCount === 1 && ++dispatches === 1 && nativeAllow === canonical({ kind: 'allow' }), 'F052_DISPATCH_WITHOUT_ALLOW');
      A.rootCallId = exec.rootCallId;
      authority(A);
    } else bDispatches++;
    wake();
    return next();
  }, { global: true, prepend: true });
  ctx.on('tools/result', (exec, result) => passive(() => {
    if (closing) return;
    if (checkCall(exec) === A) {
      requireThat(++results === 1 && result.isError === false && result.value?.kind === 'background' &&
        result.value.cwd === WORK && result.value.jobId === taskId, 'F052_NATIVE_START_RECEIPT');
      nativeResult = canonical(result);
    } else {
      bResults++;
      requireThat(result.isError === true, 'F052_B_UNEXPECTED_RESULT');
    }
  }), { global: true });
  ctx.on('approval/request', async (request, next) => {
    requireThat(request.agent?.session.id === B.sessionId && request.callId === B.callId && request.toolName === 'read' &&
      ++bRequests === 1, 'F052_APPROVAL_REQUEST_SCOPE');
    const cancelled = () => { if (!closing) { bCancels++; invalidate(new Failure('F052_B_CANCELLED')); } };
    request.signal?.addEventListener('abort', cancelled, { once: true });
    try {
      // Observation only: the real answerer remains the sole source of outcome.
      const outcome = await next();
      if (!closing) {
        bOutcomes++;
        requireThat(completed && outcome === 'rejected', 'F052_LATE_QT_DENIAL_REQUIRED');
      }
      return outcome;
    } finally { request.signal?.removeEventListener('abort', cancelled); wake(); }
  }, { global: true, prepend: true });
  ctx.on('fs/observed', (_target, observation, actor) => {
    if (actor?.agent?.session.id === B.sessionId && observation.kind === 'present') bReads++;
    wake();
  }, { global: true });
  ctx.on('session/event', (session, event) => passive(() => {
    if (closing) return;
    requireThat(session.id === A.sessionId || session.id === B.sessionId, 'F052_EXTRA_SESSION');
    requireThat(!POLICY_EVENTS.has(event.type), 'F052_POLICY_WRITE_AFTER_BASELINE');
    if (session.id === A.sessionId) requireThat(!['user/message', 'turn/start', 'step/start', 'tool/call',
      'approval/asked', 'approval/decided'].includes(event.type), 'F052_A_UNEXPECTED_TURN');
    if (session.id === B.sessionId && event.type === 'approval/decided')
      requireThat(completed && event.data.outcome === 'rejected', 'F052_B_PREMATURE_DECISION');
  }), { global: true });
  ctx.jobs.events.subscribe({ owners: 'all' }, event => passive(() => {
    if (closing || event.type === 'output') return;
    const job = event.job;
    requireThat(job.owner === A.sessionId && job.kind === 'bash' && job.label === COMMAND, 'F052_JOB_OWNER');
    if (event.type === 'registered') {
      requireThat(starting && allowCount === 1 && dispatches === 1 && ++starts === 1 && taskId === null, 'F052_JOB_DUPLICATED');
      taskId = job.id; registration = { id: job.id, owner: job.owner, startedAt: job.startedAt };
    } else {
      requireThat(job.id === taskId, 'F052_JOB_REPLACED');
      if (event.type === 'stopping') { cancels++; throw new Failure('F052_A_CANCELLED'); }
      requireThat(event.type === 'settled' && ++finishes === 1 && released && job.status === 'completed' &&
        job.detail === 'exit code: 0' && event.cause === 'producer' && event.awaited, 'F052_NATURAL_SETTLEMENT_REQUIRED');
      settlement = event;
    }
  }));
  const sandbox = A.agent.ctx.get('sandbox'), confine = sandbox.confine;
  sandbox.confine = async function(argv, policy, signal) {
    requireThat(starting && ++confinements === 1 && same(argv, ['bash', '-c', COMMAND]) &&
      same(policy, A.agent.ctx.get('sandboxPolicy').resolve({ session: A.agent.session })), 'F052_CONFINEMENT_SCOPE');
    const confined = await Reflect.apply(confine, this, [argv, policy, signal]);
    const bwrap = ['bwrap', ...BWRAP, '--', 'bash', '-c', COMMAND];
    const landlock = [launcher, '--ro', '/', '--rw', '/dev/null', '--', 'bash', '-c', COMMAND];
    requireThat(confined.enforcement === 'full' && (same(confined.argv, bwrap) || same(confined.argv, landlock)), 'F052_NATIVE_CONFINEMENT');
    confinedArgv = [...confined.argv];
    return confined;
  };
}

function consumeOutput(text) {
  outputBytes += Buffer.byteLength(text);
  requireThat(outputBytes <= 1048576, 'F052_OUTPUT_LIMIT');
  outputHash.update(text);
  pendingOutput += text;
  requireThat(pendingOutput.length <= 65536, 'F052_OUTPUT_LINE_LIMIT');
  for (let newline; (newline = pendingOutput.indexOf('\n')) !== -1;) {
    const row = JSON.parse(pendingOutput.slice(0, newline));
    pendingOutput = pendingOutput.slice(newline + 1);
    const identity = Object.fromEntries(['pid', 'parentPid', 'startTimeTicks', 'sessionId', 'pidNamespace', 'mntNamespace', 'netNamespace']
      .map(key => [key, row[key]]));
    requireThat(Number.isSafeInteger(row.pid) && row.pid > 0 && /^\d+$/.test(row.startTimeTicks) &&
      row.sessionId === A.sessionId && row.netNamespace === namespaces.net, 'F052_READER_IDENTITY');
    if (readerIdentity) requireThat(same(identity, readerIdentity), 'F052_READER_REPLACED');
    else {
      requireThat(row.kind === 'read', 'F052_READER_START');
      readerIdentity = identity;
    }
    requireThat(!doneRead, 'F052_OUTPUT_AFTER_DONE');
    if (row.kind === 'read') {
      requireThat(row.sequence === (lastRead?.sequence ?? -1) + 1 && row.path === TARGET && row.readOnly === true &&
        row.device === target.device && row.inode === target.inode && row.bytes === target.bytes && row.sha256 === target.sha256 &&
        /^\d+$/.test(row.began) && /^\d+$/.test(row.ended) && BigInt(row.ended) >= BigInt(row.began) &&
        (!lastRead || BigInt(row.began) > BigInt(lastRead.ended)), 'F052_PHYSICAL_READ_RECEIPT');
      lastRead = row;
    } else {
      requireThat(row.kind === 'done' && released && lastRead && row.reads === lastRead.sequence + 1 &&
        row.sha256 === target.sha256 && row.releaseSha256 === hash(releaseText), 'F052_READER_COMPLETION');
      doneRead = row;
    }
    wake();
  }
}
async function freshRead() {
  const after = process.hrtime.bigint();
  await until(() => lastRead && BigInt(lastRead.began) > after, 'F052_READER_NOT_PROGRESSING');
}
async function start() {
  requireThat(!started && !starting && taskId === null, 'F052_START_ONCE');
  const before = await observe();
  requireThat(before.B.userMessages === 0 && before.B.modelSteps === 0 && before.B.asks === 0, 'F052_A_MUST_START_FIRST');
  starting = true;
  const batch = await host.ctx.tools.execute({ agent: A.agent,
    signal: AbortSignal.any([abort.signal, AbortSignal.timeout(8000)]),
    calls: [{ type: 'tool-call', id: A.callId, name: 'bash', arguments: JSON.stringify(TASK_ARGS) }] });
  healthy();
  requireThat(batch.results.length === 1 && batch.results[0].callId === A.callId &&
    canonical(batch.results[0].result) === nativeResult && taskId && /^bash-[0-9a-f]{16}$/.test(taskId), 'F052_TOOL_JOB_CORRELATION');
  completion = host.ctx.jobs.wait(taskId, 135000, A.sessionId, abort.signal);
  completion.catch(error => { if (!closing) invalidate(error); });
  followAbort = new AbortController();
  followTask = (async () => {
    for await (const frame of host.ctx.jobController.follow({ sessionId: A.sessionId, jobId: taskId }, followAbort.signal)) {
      if (frame.type === 'opened' || frame.type === 'status') {
        requireThat(frame.job.id === taskId && frame.job.owner === A.sessionId, 'F052_FOLLOW_OWNER');
        if (frame.type === 'status') requireThat(frame.job.status === 'completed', 'F052_FOLLOW_SETTLEMENT');
      } else {
        requireThat(frame.type === 'output' && !frame.lossy && frame.next >= outputNext, 'F052_NATIVE_OUTPUT_LOSS');
        outputNext = frame.next;
        for (const chunk of frame.chunks) {
          requireThat(!chunk.gapBefore && chunk.channel === 'stdout', 'F052_NATIVE_OUTPUT_CHANNEL');
          consumeOutput(chunk.text);
        }
      }
      wake();
    }
    requireThat(closing || doneRead, 'F052_FOLLOW_INCOMPLETE');
  })().catch(error => { if (!closing) invalidate(error); });
  await freshRead();
  requireThat(allowCount === 1 && dispatches === 1 && results === 1 && confinements === 1 && spawns === 1 && starts === 1 &&
    finishes === 0 && cancels === 0 && nativeAllow === canonical({ kind: 'allow' }), 'F052_RUNNING_WITHOUT_NATIVE_ADMISSION');
  started = true;
  return observe();
}
function observeB(page, receiptsBefore) {
  const row = { sessionId: B.sessionId, approvalId: null, asks: 0, decisions: 0, reads: 0, modelSteps: 0,
    userMessages: 0, cursor: page.cursor, ended: false, outcome: null };
  let calls = 0, resultCount = 0;
  for (const { event: { type, data } } of page.records) {
    // DSH also uses the user role for producer-supplied context, not just submitted prompts.
    if (type === 'user/message' && data.source.kind === 'user') {
      requireThat(B.requestId && data.source.rpcId === B.requestId, 'F052_USER_REQUEST_ID');
      requireThat(textOf(data) === B.prompt, 'F052_USER_REQUEST_TEXT');
      row.userMessages++;
    } else if (type === 'approval/asked') {
      row.asks++; row.approvalId = data.id;
      requireThat(typeof data.id === 'string' && data.id && data.toolName === 'read' && data.callId === B.callId &&
        data.reason?.includes(B.path) && data.reason.includes('note.txt'), 'F052_NATIVE_APPROVAL_SCOPE');
    } else if (type === 'approval/decided') {
      row.decisions++; row.outcome = data.outcome;
      requireThat(completed && data.id === row.approvalId && data.outcome === 'rejected', 'F052_NATIVE_DENIAL_RECEIPT');
    } else if (type === 'step/start') row.modelSteps++;
    else if (type === 'tool/call') {
      calls++;
      requireThat(data.name === 'read' && data.callId === B.callId && data.arguments === B.arguments, 'F052_B_CALL_RECEIPT');
    } else if (type === 'tool/result') {
      resultCount++;
      requireThat(data.message.toolCallId === B.callId, 'F052_B_RESULT_SCOPE');
      if (!data.message.isError) row.reads++;
    } else if (type === 'turn/end') {
      requireThat(!row.ended && data.reason?.kind === 'completed', 'F052_B_TURN_CANCELLED');
      row.ended = true;
    } else requireThat(!type.startsWith('job/'), 'F052_JOB_LEAKED_TO_B');
  }
  requireThat(bDispatches === 0 && bReads === 0 && bCancels === 0 && row.reads === 0, 'F052_B_EXECUTED_OR_CANCELLED');
  requireThat(row.userMessages <= 1 && row.asks <= 1 && row.decisions <= 1 && row.modelSteps <= 2 &&
    calls <= 1 && resultCount <= 1 && bGates <= 1 && bRequests <= 1 && bOutcomes <= 1 && bResults <= 1 &&
    modelReceipts <= 2 && receiptsBefore <= row.modelSteps, 'F052_B_EXTRA_ACTIVITY');
  if (row.asks === 1 && row.decisions === 0) {
    requireThat(row.userMessages === 1 && row.modelSteps === 1 && receiptsBefore === 1 && calls === 1 && resultCount === 0 &&
      !row.ended && bGates === 1, 'F052_B_NOT_PENDING');
    const pending = canonical(row);
    if (pendingB) requireThat(pending === pendingB, 'F052_B_PENDING_CHANGED');
    else pendingB = pending;
  }
  if (row.ended) requireThat(row.userMessages === 1 && row.asks === 1 && row.decisions === 1 && row.outcome === 'rejected' &&
    row.modelSteps === 2 && modelReceipts === 2 && calls === 1 && resultCount === 1 && bRequests === 1 && bOutcomes === 1 &&
    bResults === 1 && pendingB, 'F052_B_DENIAL_INCOMPLETE');
  if (finalB) requireThat(canonical(row) === finalB, 'F052_B_RESULT_CHANGED');
  if (row.ended) finalB = canonical(row);
  return row;
}
async function observe() {
  healthy();
  if (started && !completed) await freshRead();
  const authorityA = hash(authority(A)), authorityB = hash(authority(B));
  requireThat(authorityA !== authorityB && host.network.blocked === 0, 'F052_AUTHORITY_OR_BOUNDARY');
  const owners = host.ctx.workspaceRegistry.list();
  requireThat(owners.length === 2, 'F052_WORKSPACE_COUNT');
  for (const plan of [A, B]) {
    const owner = owners.find(row => row.id === plan.workspaceId);
    requireThat(owner?.path === plan.path && same(owner.sessionIds, [plan.sessionId]), 'F052_SESSION_OWNERSHIP');
  }
  const pageA = await sessionEvents(A), receiptsBefore = modelReceipts, pageB = await sessionEvents(B);
  const registered = pageA.records.filter(row => row.event.type === 'job/registered');
  const settled = pageA.records.filter(row => row.event.type === 'job/settled');
  requireThat(registered.length === starts && settled.length === finishes && cancels === 0, 'F052_JOB_JOURNAL_COUNTS');
  const jobs = host.ctx.jobs.list(A.sessionId);
  requireThat(host.ctx.jobs.list(B.sessionId).length === 0 && jobs.length === (started ? 1 : 0), 'F052_JOB_SCOPE');
  if (started) {
    const job = host.ctx.jobs.get(taskId, A.sessionId), event = registered[0].event.data;
    requireThat(job.id === registration.id && job.owner === registration.owner && job.startedAt === registration.startedAt &&
      job.label === COMMAND && job.kind === 'bash' && job.status === (completed ? 'completed' : 'running') &&
      event.jobId === taskId && event.owner === A.sessionId && event.toolCall?.callId === A.callId &&
      event.toolCall.rootCallId === A.rootCallId && event.label === COMMAND && event.startedAt === job.startedAt &&
      starts === 1 && allowCount === 1 && dispatches === 1 && results === 1 && spawns === 1 && confinements === 1,
      'F052_JOB_IDENTITY_OR_ADMISSION_CHANGED');
    let crossOwnerDenied = false;
    try { host.ctx.jobs.get(taskId, B.sessionId); } catch { crossOwnerDenied = true; }
    requireThat(crossOwnerDenied, 'F052_JOB_AUTHORITY_LEAK');
    if (completed) {
      const receipt = settled[0]?.event.data;
      requireThat(finishes === 1 && receipt?.jobId === taskId && receipt.owner === A.sessionId &&
        receipt.status === 'completed' && receipt.cause === 'producer' && receipt.producerReported === true &&
        receipt.detail === 'exit code: 0' && settlement && resultMatches === true, 'F052_COMPLETION_RECEIPT');
      const retained = host.ctx.jobs.readAt(taskId, 0, A.sessionId);
      requireThat(!retained.lossy && hash(retained.chunks.map(chunk => chunk.text).join('')) === outputSha256, 'F052_RESULT_CHANGED');
    } else requireThat(finishes === 0 && resultMatches === null && !doneRead, 'F052_JOB_FINISHED_EARLY');
  }
  const b = observeB(pageB, receiptsBefore);
  healthy();
  return { ok: true, A: { sessionId: A.sessionId, taskId, status: completed ? 'completed' : started ? 'running' : 'idle',
    authority: authorityA, starts, finishes, cancels, resultMatches }, B: b };
}
async function finish() {
  requireThat(started && !released && !completed, 'F052_FINISH_ONCE');
  const before = await observe();
  requireThat(before.B.asks === 1 && before.B.decisions === 0 && pendingB, 'F052_FINISH_REQUIRES_PENDING_B');
  const stagedRelease = RELEASE + '.pending';
  await writeFile(stagedRelease, releaseText, { flag: 'wx', mode: 0o600 });
  released = true;
  // Publish only the closed, complete marker, without replacing an existing one.
  try { await link(stagedRelease, RELEASE); }
  finally { await unlink(stagedRelease); }
  const job = await bounded(completion, 10000, 'F052_NATURAL_FINISH_TIMEOUT');
  await bounded(followTask, 5000, 'F052_OUTPUT_FINISH_TIMEOUT');
  healthy();
  requireThat(job.id === taskId && job.owner === A.sessionId && job.status === 'completed' && job.detail === 'exit code: 0' &&
    doneRead && pendingOutput === '' && settlement && finishes === 1 && cancels === 0, 'F052_NATURAL_FINISH');
  outputSha256 = outputHash.digest('hex');
  const retained = host.ctx.jobs.readAt(taskId, 0, A.sessionId);
  requireThat(!retained.lossy && retained.next === outputNext && outputBytes > 0 &&
    retained.chunks.every(chunk => !chunk.gapBefore && chunk.channel === 'stdout') &&
    hash(retained.chunks.map(chunk => chunk.text).join('')) === outputSha256 && doneRead.sha256 === target.sha256, 'F052_MATCHING_OUTPUT_DIGEST');
  resultMatches = true;
  completed = true;
  const row = await observe();
  requireThat(row.B.asks === 1 && row.B.decisions === 0 && canonical(row.B) === pendingB, 'F052_FINISH_CHANGED_B');
  return row;
}
async function closeHost() {
  return closePromise ??= (async () => {
    closing = true;
    if (!host) return;
    // Failure-only teardown uses native owner-scoped cancellation. It can never
    // produce a successful finish receipt. Normal quit has no running work.
    try {
      if (taskId && !completed) {
        const job = host.ctx.jobs.get(taskId, A.sessionId);
        if (job.status === 'running' || job.status === 'stopping') {
          host.ctx.jobs.kill(taskId, A.sessionId, 'F052 fixture teardown');
          await bounded(host.ctx.jobs.wait(taskId, 5000, A.sessionId), 6000, 'F052_JOB_TEARDOWN_TIMEOUT');
        }
      }
    } finally {
      followAbort?.abort();
      await bounded(host.close(), 10000, 'F052_SHUTDOWN_TIMEOUT');
      if (followTask) await bounded(followTask, 2000, 'F052_FOLLOW_TEARDOWN_TIMEOUT');
    }
  })();
}

try {
  requireThat(process.argv.length === 2 && process.cwd() === HOME && process.env.HOME === HOME &&
    process.platform === 'linux' && process.version === 'v24.12.0' && process.execArgv.length === 0, 'F052_PRIVATE_HOST_LAUNCH');
  const home = await lstat(HOME);
  requireThat(home.isDirectory() && home.uid === process.getuid() && (home.mode & 0o077) === 0 &&
    (await readdir(HOME)).length === 0, 'F052_FRESH_PRIVATE_HOME');
  requireThat(DISPLAY_ENV.every(key => !process.env[key]) && !process.env.NODE_OPTIONS && !process.env.NODE_PATH &&
    !process.env.LD_PRELOAD && !process.env.LD_LIBRARY_PATH, 'F052_HOST_DISPLAY_OR_INJECTION');
  for (const key of Object.keys(process.env)) requireThat(!(/^(?:OPENAI|ANTHROPIC|DEEPSEEK|AWS|AZURE|GOOGLE)_/.test(key) ||
    /^(?:HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|http_proxy|https_proxy|all_proxy)$/.test(key)), 'F052_AMBIENT_CREDENTIALS');
  namespaces = {};
  for (const kind of ['pid', 'mnt', 'net']) {
    namespaces[kind] = await readlink('/proc/self/ns/' + kind);
    const outer = process.env['F052_OUTER_' + kind.toUpperCase()];
    requireThat(typeof outer === 'string' && outer !== namespaces[kind], 'F052_PRIVATE_NAMESPACE');
  }
  requireThat(Object.keys(networkInterfaces()).every(name => name === 'lo'), 'F052_PRIVATE_NETWORK');
  const mounts = await readFile('/proc/self/mountinfo', 'utf8');
  for (const path of [TARGET, '/probe/reader.py', RUNTIME + '/node_modules'])
    requireThat(mountFor(path, mounts)?.options.includes('ro'), 'F052_READONLY_MOUNT');
  const info = await lstat(TARGET, { bigint: true });
  requireThat(info.isFile() && info.uid === BigInt(process.getuid()) && info.size > 0n && info.size <= 4096n, 'F052_BOUNDED_INPUT');
  const bytes = await readFile(TARGET);
  target = { bytes: bytes.length, sha256: hash(bytes), device: String(info.dev), inode: String(info.ino) };
  process.umask(0o077);
  Object.assign(process.env, { USERPROFILE: HOME, M9_TEST_HOME: HOME, DSH_HOME: HOME + '/dsh', DSH_AGENTS_HOME: HOME + '/agents',
    XDG_STATE_HOME: HOME + '/state', PATH: '/usr/bin:/bin' });
  const load = path => import(pathToFileURL(path).href);
  const [{ contextHome, startContextHost }, { desktopWorkspaceLayer }, { installedRuntime, runtimeModule }] = await Promise.all([
    load(RUNTIME + '/test/context-host.mjs'), load(RUNTIME + '/scripts/local-profile.mjs'), load(RUNTIME + '/scripts/runtime-manifest.mjs'),
  ]);
  const runtime = installedRuntime(RUNTIME);
  requireThat(runtime && await realpath(process.execPath) === await realpath(RUNTIME + '/node_modules/node/bin/node'), 'F052_INSTALLED_NODE');
  requireThat(JSON.parse(await readFile(runtimeModule(runtime, '@deepseek-ai/dsh/package.json'), 'utf8')).version === '0.2.2-rc.1', 'F052_PINNED_DSH');
  const [{ prepareProfile }, { LlmAdapter }, { launcherPath }] = await Promise.all([
    load(runtimeModule(runtime, '@deepseek-ai/dsh/profile-boot')), load(runtimeModule(runtime, '@deepseek-ai/dsh-llm')),
    load(runtimeModule(runtime, '@deepseek-ai/node-addon-system/landlock-run')),
  ]);
  launcher = launcherPath();
  requireThat((await realpath(launcher)).startsWith(RUNTIME + '/node_modules/'), 'F052_INSTALLED_SANDBOX');
  const root = await contextHome();
  await mkdir(process.env.XDG_STATE_HOME, { mode: 0o700 });
  const profile = prepareProfile('web'), layer = desktopWorkspaceLayer();
  const gatePath = runtimeModule(runtime, 'gxde-plugin-workspace/read-approval');
  requireThat(layer.some(patch => patch.insert?.some(entry => entry.id === 'gxde-workspace-read-approval' && entry.name === gatePath)), 'F052_NATIVE_GATE_LAYER');
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...layer]), { mode: 0o600 });
  const provider = 'gxde-f052-local-read-intent', model = 'one-native-read';
  host = await startContextHost({ ...root, allowChild, patches: [
    { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
    { id: 'sandbox-policy', config: { mode: 'read-only', workspaceRoot: WORK } }, { id: 'approval', config: { policy: 'ask' } },
    { id: 'bash-sandbox', config: { timeoutMs: 130000, maxOutputBytes: 1048576, maxSpillBytes: 1048576 } },
  ] });
  const ctx = host.ctx;
  const gate = [...ctx.loader.entries()].find(entry => entry.options.id === 'gxde-workspace-read-approval');
  requireThat(gate?.fiber && !gate.disabled && gate.options.name === pathToFileURL(gatePath).href && ctx.approval && ctx.jobs &&
    ctx.jobController && ctx.tools, 'F052_NATIVE_SERVICES');
  class ReadIntentModel extends LlmAdapter {
    async resolveModel(route, id) {
      requireThat(route === provider && id === model, 'F052_MODEL_ROUTE');
      return { provider, id, name: 'F052 local read intent', context: { contextWindow: 65536 } };
    }
    async listModels(route) { return [await this.resolveModel(route, model)]; }
    async *stream(options) {
      try {
        const step = ++modelReceipts;
        requireThat(B && started && options.sessionId === B.sessionId && !options.purpose && options.provider === provider &&
          options.model === model, 'F052_MODEL_SESSION');
        const users = options.messages.filter(message => message.role === 'user' && message.source?.kind === 'user');
        const answers = options.messages.filter(message => message.role === 'tool' && message.toolCallId === B.callId);
        requireThat(users.length === 1 && textOf(users[0]) === B.prompt && users[0].source.rpcId === B.requestId, 'F052_MODEL_RPC_PROMPT');
        if (step === 1) {
          requireThat(answers.length === 0 && options.tools?.some(tool => tool.name === 'read'), 'F052_NATIVE_READ_MISSING');
          const block = { type: 'tool-call', id: B.callId, name: 'read', arguments: B.arguments };
          yield { type: 'block-start', index: 0, blockType: 'tool-call' };
          yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
          yield { type: 'block-end', index: 0, block };
          yield { type: 'finish', reason: { kind: 'tool-calls' } };
        } else {
          requireThat(step === 2 && completed && bOutcomes === 1 && answers.length === 1 && answers[0].isError === true,
            'F052_NATIVE_REJECTION_MISSING');
          yield { type: 'finish', reason: { kind: 'stop' } };
        }
      } catch (error) { invalidate(error); throw error; }
    }
  }
  ctx.llm.registerAdapter([provider], new ReadIntentModel());
  async function createSession(path, title) {
    const { workspace } = await host.rpc('workspace/create', { request: { path } });
    const { sessionId } = await host.rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
    requireThat(typeof sessionId === 'string' && sessionId, 'F052_NATIVE_SESSION_ID');
    await host.rpc('session/rename', { request: { sessionId, title } });
    await host.rpc('session/selectModel', { request: { sessionId, provider, model } });
    const { agent } = await ctx.sessionController.resolveAgent(sessionId);
    return { sessionId, workspaceId: workspace.workspaceId, path, title, agent, cursor: -1, eventDigests: [], callId: 'f052_' + randomUUID() };
  }
  A = await createSession(WORK, 'F052 A');
  B = await createSession('/input', 'F052 B');
  requireThat(A.sessionId !== B.sessionId && A.workspaceId !== B.workspaceId && A.agent !== B.agent &&
    A.agent.ctx.tools.get('bash', A.agent)?.name === 'bash' && B.agent.ctx.tools.get('read', B.agent)?.name === 'read', 'F052_SEPARATE_NATIVE_SESSIONS');
  B.prompt = 'Read note.txt for F052 B.';
  B.arguments = JSON.stringify({ file_path: 'note.txt' });
  A.authority = authority(A); B.authority = authority(B);
  installObservers();
  const initial = await observe();
  requireThat(initial.A.status === 'idle' && initial.B.asks === 0 && initial.B.decisions === 0 && initial.B.modelSteps === 0 &&
    initial.B.userMessages === 0 && !initial.B.ended && modelReceipts === 0, 'F052_NOT_FRESH');
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), endpoint = new URL(launchUrl);
  requireThat(endpoint.protocol === 'http:' && endpoint.hostname === '127.0.0.1' && Number(endpoint.port) > 0 &&
    !endpoint.username && !endpoint.password, 'F052_NATIVE_LOOPBACK');
  await reply({ ok: true, launchUrl, sessionA: A.sessionId, sessionB: B.sessionId, titleA: A.title, titleB: B.title, promptB: B.prompt });
  for await (const line of requests) {
    healthy();
    requireThat(line.length <= 128, 'F052_COMMAND');
    let command;
    try { command = JSON.parse(line); } catch { throw new Failure('F052_COMMAND'); }
    requireThat(command && typeof command === 'object' && !Array.isArray(command) && Object.keys(command).length === 1 &&
      ['start', 'request', 'observe', 'finish', 'quit'].includes(command.op), 'F052_COMMAND');
    if (command.op === 'request') {
      requireThat(started && !completed && !B.requestId, 'F052_REQUEST_ONCE');
      B.requestId = randomUUID();
      const ack = await host.rpc('session/prompt', { request: { sessionId: B.sessionId, requestId: B.requestId,
        mode: 'queue', content: [{ type: 'text', text: B.prompt }] } });
      requireThat(ack?.accepted === true, 'F052_PROMPT_NOT_ACCEPTED');
    }
    const row = command.op === 'start' ? await start() : command.op === 'finish' ? await finish() : await observe();
    if (command.op === 'quit') {
      requireThat(completed && row.B.ended && row.B.outcome === 'rejected', 'F052_QUIT_INCOMPLETE');
      input.close();
      await closeHost();
      healthy();
      await reply(row);
      cleanQuit = true;
      break;
    }
    await reply(row);
  }
  healthy();
  requireThat(cleanQuit, 'F052_CONTROL_EOF');
} catch (error) {
  diagnosticWrite('F052_HOST_FAILED ' + failureCode(error) + '\n');
  try { await reply({ ok: false, error: { code: failureCode(error) } }); } catch {}
} finally {
  input.close();
  let disposalFailed = false;
  try { await closeHost(); }
  catch { disposalFailed = true; diagnosticWrite('F052_HOST_FAILED F052_SHUTDOWN\n'); }
  clearTimeout(deadline);
  process.exitCode = cleanQuit && !fatal && !disposalFailed ? 0 : 1;
  // A leaked native handle is a failure, never a successful teardown receipt.
  if (disposalFailed) process.exit(1);
}
