#!/usr/bin/env node
// Post-ready consumer for the owned local-decoder QA job. The supervisor retains the
// verified Host/decoder handles. stdin: one fresh synthetic model identity, then EOF.
// The desktop, never this process, sends the question. No authentication data in receipts.
import { createHash, randomUUID } from 'node:crypto';
import { lstat, readFile, readdir, realpath, rename, writeFile } from 'node:fs/promises';
import { isAbsolute, join, relative, resolve, sep } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const ref = 'GXDE_QA_LOCAL_MODEL_KEY';
const selection = { provider: 'qa-local-cpu', model: 'qa-qwen05' };
const digest = text => createHash('sha256').update(text, 'utf8').digest('hex');
const plain = parts => typeof parts === 'string' ? parts : parts.filter(part => part.type === 'text').map(part => part.text).join('');
const asEvents = records => records.filter(record => record.type === 'event').map(record => record.event);
const data = { ok: false, credentialRemoved: null };
let stage = 'arguments', output, rpc, removeCredential = false, interrupted = false;
class ConsumerFailure extends Error {}
function requireOk(condition, code) { if (!condition) throw new ConsumerFailure(code); }
function within(root, path) {
  const tail = relative(root, path);
  return tail === '' || (!tail.startsWith('..' + sep) && tail !== '..' && !isAbsolute(tail));
}
async function privateFile(dir, name) {
  const path = join(dir, name), info = await lstat(path);
  requireOk(info.isFile() && !info.isSymbolicLink() && info.size <= 16384 &&
    (process.platform === 'win32' || (info.uid === process.getuid() && !(info.mode & 0o077))), 'not-private-file');
  return JSON.parse(await readFile(path, 'utf8'));
}
async function publish(name, value) {
  // Our exclusive marker owns these names; a polling UI must never see partial JSON.
  const tmp = join(output, name + '.pending');
  await writeFile(tmp, JSON.stringify(value, null, 2) + '\n', {flag: 'wx', mode: 0o600});
  await rename(tmp, join(output, name));
}
async function modelIdentity() {
  const pieces = []; let size = 0;
  for await (const piece of process.stdin) {
    size += piece.length;
    requireOk(size <= 130, 'invalid-test-identity'); pieces.push(piece);
  }
  const input = Buffer.concat(pieces).toString('utf8');
  requireOk(/^[A-Za-z0-9_-]{32,128}\r?\n$/.test(input), 'invalid-test-identity');
  return input.trimEnd();
}
async function connect(root) {
  const marker = await privateFile(root, '.gxde-owned-test-host.json');
  const lock = await privateFile(root, '.console-owner.lock');
  const boot = await privateFile(root, 'bootstrap.json');
  requireOk(marker.kind === 'gxde-owned-test-host-v1' && Number.isSafeInteger(lock.pid) && lock.pid > 0 && lock.pid === boot.pid, 'wrong-host');
  const origin = new URL(boot.origin), url = new URL(boot.authenticatedUrl);
  requireOk(origin.protocol === 'http:' && origin.hostname === '127.0.0.1' && origin.port && origin.href === origin.origin + '/' &&
    url.origin === origin.origin && !url.username && !url.password && !url.hash && url.pathname === '/' && url.searchParams.has('token'), 'wrong-bootstrap');
  const login = await fetch(url, {redirect:'manual', signal:AbortSignal.timeout(5000)});
  const cookies = login.headers.getSetCookie().filter(v => v.startsWith('dsh-auth-'));
  await login.body?.cancel();
  requireOk([302,303].includes(login.status) && cookies.length === 1, 'host-login-refused');
  const cookie = cookies[0].split(';', 1)[0];
  return async (method, args) => {
    const rpcId = randomUUID();
    const response = await fetch(new URL('/api/' + method, origin), {method:'POST', headers:{cookie, 'content-type':'application/json'},
      body:JSON.stringify({type:'client-request', method, rpcId, payload:{args}}), redirect:'error', signal:AbortSignal.timeout(10000)});
    requireOk(response.status === 200, 'host-http-refused');
    const frame = await response.json();
    requireOk(frame.rpcId === rpcId && frame.result?.ok === true, 'host-rpc-refused');
    return frame.result.value;
  };
}
const configured = async () => (await rpc('credentials/describe', {refs:[ref]}))[ref]?.configured;
for (const signal of ['SIGTERM','SIGINT']) process.once(signal, () => { interrupted = true; });
try {
  requireOk(process.argv.length === 4 && !process.stdin.isTTY, 'expected-private-pipe-and-two-roots');
  const [rootArg, outputArg] = process.argv.slice(2);
  const [root, dest] = await Promise.all([realpath(rootArg),realpath(outputArg)]);
  requireOk(relative(root,resolve(rootArg)) === '' && relative(dest,resolve(outputArg)) === '' &&
    !within(root,dest) && !within(dest,root), 'overlapping-or-noncanonical-roots');
  for (const dir of [root,dest]) {
    const st = await lstat(dir);
    requireOk(st.isDirectory() && (process.platform === 'win32' || (st.uid === process.getuid() && !(st.mode & 0o077))), 'not-private-root');
  }
  // W5 may already have recorded the original child handle in launch.json.
  requireOk((await readdir(dest)).every(name => name === 'launch.json'), 'operator-directory-not-fresh');
  await writeFile(join(dest,'.chat-consumer'), '', {flag:'wx',mode:0o600});
  output = dest;
  stage = 'post-ready-login'; rpc = await connect(root);
  stage = 'fresh-profile';
  requireOk(await configured() === false, 'preexisting-model-credential');
  requireOk((await rpc('session/list',{_request:{}})).items.length === 0, 'preexisting-sessions');
  stage = 'generation-account';
  let identity = await modelIdentity();
  // The supervisor supplies the same model identity it selected for discovery.
  // The Qt client never receives it; the pi-ai account resolves this named ref.
  removeCredential = true;
  await rpc('credentials/set',{ref,value:identity}); identity = undefined;
  requireOk(await configured() === true,'generation-account-not-configured');
  stage = 'new-minimal-session';
  const roster = await rpc('agentPresets/list',{});
  requireOk(roster.presets.some(p => p.id === 'minimal' && !p.broken),'minimal-unavailable');
  const {sessionId,agentPreset} = await rpc('session/create',{request:{agentPreset:'minimal',cwd:join(root,'workspace')}});
  requireOk(typeof sessionId === 'string' && sessionId && agentPreset === 'minimal','session-identity');
  data.sessionId = sessionId;
  const {selected} = await rpc('session/selectModel',{request:{sessionId,...selection}});
  requireOk(selected?.provider === selection.provider && selected.model === selection.model,'unexpected-model-selection');
  const title = 'Local QA ' + randomUUID().slice(0,8);
  await rpc('session/rename',{request:{sessionId,title}});
  const {cursor} = await rpc('session/state',{request:{sessionId}});
  requireOk(Number.isSafeInteger(cursor),'missing-start-cursor');
  const question = `${title}: What is the common name for frozen water? Answer in one short sentence.`;
  // Operator and desktop driver share only a private, non-authenticating handoff.
  await publish('session.json',{sessionId,title,question,selection,startCursor:cursor});
  stage = 'wait-for-qt-turn';
  const deadline = Date.now()+180000;
  let events, end;
  do {
    requireOk(!interrupted && Date.now()<deadline,'qt-turn-not-observed');
    const page = await rpc('session/events',{request:{address:{kind:'session',sessionId},maxMessages:64}});
    requireOk(page.hasMore === false,'incomplete-session-history');
    events = asEvents(page.records).filter(e => e.seq>cursor);
    data.observed = { userRequests: events.filter(e => e.type==='user/message' && e.data.source?.rpcId).length,
      turnStarts: events.filter(e => e.type==='turn/start').length, turnEnds: events.filter(e => e.type==='turn/end').length,
      assistantMessages: events.filter(e => e.type==='assistant/message').length };
    const ends = events.filter(e => e.type==='turn/end'); requireOk(ends.length<=1,'multiple-turns');
    end = ends[0]; if (!end) await delay(250);
  } while (!end);
  const starts=events.filter(e=>e.type==='turn/start'), users=events.filter(e=>e.type==='user/message' && e.data.source?.kind==='user');
  const answers=events.filter(e=>e.type==='assistant/message');
  requireOk(starts.length===1 && users.length===1 && users[0].data.source.rpcId && plain(users[0].data.content)===question &&
    starts[0].seq<users[0].seq && users[0].seq<end.seq,'not-the-selected-qt-request');
  Object.assign(data,{requestId:users[0].data.source.rpcId,userMessageId:users[0].data.id,questionSha256:digest(question),
    endReason:end.data.reason.kind,assistantMessages:answers.length,toolCalls:events.filter(e=>e.type==='tool/call').length});
  if (data.endReason==='error') {
    const status=end.data.reason.error?.status;
    data.upstreamErrorStatus=Number.isInteger(status) && status>=400 && status<=599 ? status : null;
    // The pinned pi-ai adapter may preserve AUTH without a structured HTTP status.
    data.adapterAuthRejected=end.data.reason.error?.code==='AUTH';
  }
  requireOk(data.endReason==='completed' && answers.length===1 && data.toolCalls===0,'no-unique-natural-completion');
  const answer=answers[0], message=answer.data.message, reply=plain(message.content);
  requireOk(message.id && reply.trim() && reply!==question && users[0].seq<answer.seq && answer.seq<end.seq,'unbound-assistant-message');
  stage='independent-session-readback';
  const wait=await rpc('session/wait',{request:{sessionId,afterSeq:cursor,timeoutMs:5000,maxMessages:8}});
  const second=asEvents(wait.output.records).filter(e=>e.type==='assistant/message' && e.seq>cursor);
  requireOk(wait.reason==='idle' && wait.state.running===false && wait.output.truncated===false && second.length===1 &&
    second[0].seq===answer.seq && second[0].data.message.id===message.id &&
    plain(second[0].data.message.content)===reply,'history-readbacks-disagree');
  Object.assign(data,{assistantMessageId:message.id,assistantSeq:answer.seq,replySha256:digest(reply),replyBytes:Buffer.byteLength(reply),
    eventsAndWaitAgree:true});
  stage='complete'; data.ok=true;
} catch (error) { data.ok=false; data.failure=error instanceof ConsumerFailure ? error.message : 'operation-failed'; }
finally {
  data.stage=stage;
  if (removeCredential) {
    try { await rpc('credentials/unset',{ref}); data.credentialRemoved=await configured()===false; }
    catch { data.credentialRemoved=false; }
    if (!data.credentialRemoved) data.ok=false;
  }
  if (output) await publish('result.json',data);
  process.exitCode=data.ok ? 0 : 1;
}
