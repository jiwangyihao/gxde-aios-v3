// External application: use the released business SDK, not its wire library or a UI plugin kit.
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { mkdir, readFile, readdir, readlink, realpath, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { networkInterfaces } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { DeepSeekHarness, JsonRpcResponseError } from '@deepseek-ai/dsh-sdk-client';

const { DSH_HOME: home, F119_PARENT_NET, F119_PARENT_PID, F119_PARENT_MNT } = process.env;
assert.equal(home, '/case/profile/dsh');
for (const [ns, parent] of Object.entries({ net: F119_PARENT_NET, pid: F119_PARENT_PID, mnt: F119_PARENT_MNT })) {
  assert(parent && await readlink(`/proc/self/ns/${ns}`) !== parent, `private ${ns} namespace required`);
}
assert.deepEqual(Object.keys(networkInterfaces()), ['lo']);
assert.deepEqual(await readdir(home), []);
const json = async file => JSON.parse(await readFile(file, 'utf8'));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const sdk = '@deepseek-ai/dsh-sdk-client', stock = '@deepseek-ai/dsh';
const packages = {};
for (const name of [sdk, stock, '@deepseek-ai/dsh-sdk-jsonrpc-server', '@deepseek-ai/dsh-sdk-protocol']) {
  const manifest = fileURLToPath(import.meta.resolve(`${name}/package.json`));
  const meta = await json(manifest);
  assert.equal(meta.name, name);
  assert.equal(meta.version, '0.2.2-rc.1');
  let entry = name === stock ? join(dirname(manifest), meta.bin.dsh) : fileURLToPath(import.meta.resolve(name));
  entry = await realpath(entry);
  assert(entry.startsWith('/deps/node_modules/'));
  packages[name] = { version: meta.version, entry, sha256: digest(await readFile(entry)) };
}

const project = '/case/project', coldCwd = '/case/other-project', store = join(home, 'sessions');
const markers = ['/case/project/first', '/case/project/second', '/case/project/continued'];
await Promise.all([...markers, coldCwd].map(path => mkdir(path, { recursive: true, mode: 0o700 })));
let modelRequests = 0;
const meter = createServer((_req, res) => { modelRequests++; res.writeHead(503).end(); });
await new Promise((resolve, reject) => { meter.once('error', reject); meter.listen(0, '127.0.0.1', resolve); });
const patch = '/case/route.json', provider = 'external-only', model = 'directory-check';
const hosts = [], rejected = [];

// Observe the SDK's own subprocess at the OS boundary; never supply a clientFactory or a replacement server.
async function hostPid() {
  const children = (await readFile(`/proc/self/task/${process.pid}/children`, 'utf8')).trim().split(/\s+/).filter(Boolean);
  const matching = [];
  for (const child of children) {
    const args = (await readFile(`/proc/${child}/cmdline`, 'utf8')).split('\0');
    if (args[1] === packages[stock].entry && args[2] === '--profile' && args[3] === 'sdk') matching.push(Number(child));
  }
  assert.equal(matching.length, 1, 'expected one stock SDK host child');
  return matching[0];
}
async function usingHost(stage, cwd, fn) {
  const harness = new DeepSeekHarness({ cwd, processCwd: cwd, dshHome: home, patches: [patch], provider, model,
    initializeTimeoutMs: 15000, requestTimeoutMs: 10000 });
  let pid;
  try {
    await harness.start();
    pid = await hostPid();
    return await fn(harness);
  } finally {
    await harness.close();
    if (pid !== undefined) {
      await assert.rejects(realpath(`/proc/${pid}`), { code: 'ENOENT' });
      hosts.push({ stage, pid, reaped: true });
    }
  }
}
async function durable() {
  const logs = new Map();
  for (const path of await readdir(store, { recursive: true })) {
    if (!path.endsWith('.jsonl')) continue;
    const bytes = await readFile(join(store, path));
    const [header, ...events] = bytes.toString('utf8').trimEnd().split('\n').map(row => JSON.parse(row));
    assert.equal(header.type, 'session');
    assert(!logs.has(header.id), 'ambiguous native session artifact');
    assert(!events.some(e => e.type === 'turn/start' || e.type === 'tool/call'), 'unexpected agent work');
    logs.set(header.id, { header, events, sha256: digest(bytes) });
  }
  return logs;
}
function lastCwd(log) { return log.events.filter(e => e.type === 'working-directory/change').at(-1)?.data.cwd; }
async function refuse(label, call, expected) {
  await assert.rejects(call, e => {
    assert(e instanceof JsonRpcResponseError, 'expected the real host error, not a loader or caller exception');
    assert.equal(e.code, -32603);
    assert.equal(e.message, expected);
    rejected.push({ label, code: e.code, message: expected });
    return true;
  });
}

try {
  await writeFile(patch, JSON.stringify([
    { id: 'llm-pi-ai', config: { providers: { [provider]: { api: 'openai-completions',
      baseURL: `http://127.0.0.1:${meter.address().port}/v1`, models: [{ id: model, name: model, input: ['text'], contextWindow: 32768, maxTokens: 128 }] } } } },
    { id: 'session-persistence-jsonl', config: { root: store, compression: 'none' } },
  ]), { flag: 'wx', mode: 0o600 });
  const ids = await usingHost('create', project, async harness => {
    const a = harness.session(), b = harness.session(); // Only handles until a native operation materializes them.
    assert.notEqual(a.id, b.id);
    for (const [session, marker] of [[a, markers[0]], [b, markers[1]]]) {
      assert.equal(await session.getWorkingDirectory(), project);
      assert.equal(await session.setWorkingDirectory(marker), marker);
    }
    return [a.id, b.id];
  });
  const before = await durable();
  assert.deepEqual([...before.keys()].sort(), [...ids].sort());
  for (const [i, id] of ids.entries()) {
    assert.equal(before.get(id).header.cwd, project);
    assert.equal(lastCwd(before.get(id)), markers[i]);
  }

  // A previous GXDE ConversationRecord is not a native DSH session, even when
  // the id is a valid string and the old chat exists. Keep the fixture outside
  // DSH storage: this checks non-import, not a DSH file-format diagnostic.
  const legacyId = randomUUID(), foreign = randomUUID();
  const legacyDir = join(process.env.HOME, '.gemini', 'tmp', 'project', 'chats');
  await mkdir(legacyDir, { recursive: true, mode: 0o700 });
  const legacyFile = join(legacyDir, `session-${legacyId.slice(0, 8)}.json`);
  const stamp = new Date().toISOString();
  const record = { sessionId: legacyId, projectHash: digest(project), startTime: stamp, lastUpdated: stamp, messages: [], kind: 'main' };
  await writeFile(legacyFile, JSON.stringify(record), { flag: 'wx', mode: 0o600 });
  const legacyDigest = digest(await readFile(legacyFile));
  assert.equal((await json(legacyFile)).sessionId, legacyId);
  await usingHost('reject', coldCwd, async harness => {
    // Legacy GXDE ConversationRecord values, not SDK IDs. A known native ID inside the
    // record detects accidental unwrapping; the old kind is not a native protocol tag.
    for (const kind of ['main', 'subagent']) {
      const legacy = { sessionId: ids[0], projectHash: digest(project), startTime: stamp, lastUpdated: stamp, messages: [], kind };
      await refuse(`legacy ${kind} record with an existing native id`, () => harness.resumeSession(legacy),
        'session/resume requires a non-empty sessionId string');
    }
    await refuse('id present only in legacy chat storage', () => harness.resumeSession(legacyId), `session "${legacyId}" not found`);
    await refuse('unknown native id', () => harness.resumeSession(foreign), `session "${foreign}" not found`);
    // session/wait observes ownership without creating an unknown session.
    for (const id of [ids[0], legacyId, foreign]) await refuse('no replacement session', () => harness.client.request('session/wait', { sessionId: id }), `unknown SDK session: ${id}`);
  });
  assert.deepEqual(await durable(), before, 'rejected resumes modified session storage');
  assert.equal(digest(await readFile(legacyFile)), legacyDigest, 'rejected resume rewrote the legacy record');

  const restored = await usingHost('restore', coldCwd, async harness => {
    const found = [];
    for (const i of [1, 0]) {
      const session = await harness.resumeSession(ids[i]);
      assert.equal(session.id, ids[i]);
      const cwd = await session.getWorkingDirectory();
      assert.equal(cwd, markers[i], 'resumed the wrong history or allocated a fresh session');
      found.push({ id: session.id, cwd });
      if (i === 0) assert.equal(await session.setWorkingDirectory(markers[2]), markers[2]);
    }
    return found;
  });
  const after = await durable();
  assert.deepEqual([...after.keys()].sort(), [...ids].sort());
  for (const [i, id] of ids.entries()) {
    const previous = before.get(id), current = after.get(id);
    assert.deepEqual(current.header, previous.header);
    assert.deepEqual(current.events.slice(0, previous.events.length), previous.events, 'original history was replaced');
    assert.equal(lastCwd(current), i === 0 ? markers[2] : markers[1]);
  }
  assert.equal(new Set(hosts.map(s => s.pid)).size, 3);
  assert.equal(modelRequests, 0);
  const fingerprints = map => Object.fromEntries([...map].map(([id, log]) => [id, log.sha256]));
  await writeFile('/evidence/external-result.json', JSON.stringify({ passed: true, packages, node: process.version,
    consumerPid: process.pid, hosts, ids, restored, rejected, modelRequests,
    diskBefore: fingerprints(before), diskAfter: fingerprints(after), unchangedAfterReject: true,
    legacyOnly: { id: legacyId, sha256: legacyDigest, nativeRecordCreated: after.has(legacyId) },
    scope: 'Separate application using the public JS SDK; legacy records rejected as non-string resume arguments, not migrated. No model turns, real accounts, native subagent restoration or plugin-kit.' }, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
} finally {
  await new Promise(resolve => { meter.close(resolve); meter.closeAllConnections(); });
}
