// Only the model's plan is synthetic. Qt sends every prompt; the installed Host resolves and executes read.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { writeSync } from 'node:fs';
import { lstat, mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { LlmAdapter } from '@deepseek-ai/dsh-llm';
import { prepareProfile } from '@deepseek-ai/dsh/profile-boot';
import { localWorkspaceLayer } from '../scripts/local-profile.mjs';
import { installedRuntime, requireInstalledHost } from '../scripts/runtime-manifest.mjs';
import { contextHome, startContextHost } from './context-host.mjs';

const cold = process.argv[2] === 'cold';
assert.ok(['hot', 'cold'].includes(process.argv[2]) && process.cwd() === '/mnt/run/profile');
assert.equal(process.getuid(), 1000);
const runtime = installedRuntime();
assert.equal(runtime.root, '/mnt/host');
requireInstalledHost(runtime);
const root = await contextHome(cold ? 'reopen' : 'restartable');
const dirs = [root.workspace, join(root.home, 'second')];
const outside = join(root.home, 'outside.txt');
const relative = 'notes/note.txt';
const marker = 'OUTSIDE_CONTENT_' + randomUUID();
const saved = join(root.home, 'read-state.json');
const prior = cold ? JSON.parse(await readFile(saved, 'utf8')) : null;
const provider = 'owned-read', model = 'scoped-text';
const answer = 'End of the local turn.';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const send = value => writeSync(Number(process.env.READ_PIPE), JSON.stringify(value) + '\n');
const filePaths = [...dirs.map(dir => join(dir, relative)), outside];
const counters = { prompts: 0, modelSteps: 0, tools: 0, fileApi: 0, reads: [] };
const cases = prior?.cases ?? [
  { tag: 'A', offset: 37, text: 'A-line-037: 河谷与秋叶' },
  { tag: 'B', offset: 61, text: 'B-line-061: 海盐与松树' },
  { tag: 'outside', offset: 1 },
].map(({ tag, offset, text }) => ({ tag, title: 'Notebook ' + tag, prompt: 'Read sample ' + tag,
  args: { file_path: text ? relative : outside, offset, limit: 1 }, text, callId: randomUUID() }));

async function files() {
  return Promise.all(filePaths.map(async path => {
    const info = await lstat(path, { bigint: true });
    assert.ok(info.isFile() && info.nlink === 1n);
    return { digest: digest(await readFile(path)), inode: String(info.ino), modified: String(info.mtimeNs) };
  }));
}

if (!cold) {
  for (const [i, dir] of dirs.entries()) {
    await mkdir(join(dir, 'notes'), { recursive: true, mode: 0o700 });
    const { tag, text, args } = cases[i];
    const lines = Array.from({ length: 105 }, (_, n) => n + 1 === args.offset ? text : `${tag}-other-${n + 1}`);
    await writeFile(filePaths[i], lines.join(i ? '\n' : '\r\n'), { flag: 'wx', mode: 0o600 });
    await writeFile(join(dir, 'notes', `only-${tag}.txt`), tag, { flag: 'wx', mode: 0o600 });
  }
  // Same account can read the regular file. A refusal must come from the session scope, not DAC.
  await writeFile(outside, marker, { flag: 'wx', mode: 0o600 });
  assert.equal(await readFile(outside, 'utf8'), marker);
  const profile = prepareProfile('web');
  if (!profile.patches.some(p => p.insert?.some(r => r.id === 'gxde-plugin-workspace'))) {
    await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...localWorkspaceLayer()]), { mode: 0o600 });
  }
}
const original = await files();
if (cold) assert.deepEqual(original, prior.files);

class ReadPlan extends LlmAdapter {
  async resolveModel(route, id) {
    assert.equal(route, provider);
    assert.equal(id, model);
    return { provider, id, name: 'Local sample', context: { contextWindow: 65536 } };
  }
  async listModels(route) { return [await this.resolveModel(route, model)]; }
  async *stream(options) {
    counters.modelSteps++;
    assert.ok(!cold && !options.purpose);
    const plan = cases.find(row => row.sessionId === options.sessionId);
    const prompts = options.messages.filter(m => m.role === 'user' && m.source?.kind === 'user');
    assert.equal(prompts.length, 1);
    assert.deepEqual(prompts[0].content, [{ type: 'text', text: plan.prompt }]);
    const results = options.messages.filter(m => m.role === 'tool' && m.toolCallId === plan.callId);
    if (!results.length) {
      assert.ok(options.tools.some(t => t.name === 'read'));
      const block = { type: 'tool-call', id: plan.callId, name: 'read', arguments: JSON.stringify(plan.args) };
      yield { type: 'block-start', index: 0, blockType: block.type };
      yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
      yield { type: 'block-end', index: 0, block };
      yield { type: 'finish', reason: { kind: 'tool-calls' } };
      return;
    }
    assert.equal(results.length, 1);
    assert.equal(!!results[0].isError, !plan.text);
    assert.ok(!JSON.stringify(results).includes(marker));
    yield { type: 'block-start', index: 0, blockType: 'text' };
    yield { type: 'text-delta', index: 0, text: answer };
    yield { type: 'block-end', index: 0, block: { type: 'text', text: answer } };
    yield { type: 'finish', reason: { kind: 'stop' } };
  }
}

const host = await startContextHost({ ...root, patches: [
  { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
], allowChild: (op, program, args) => op === 'spawn' && program === '/usr/bin/git' || op === 'spawnSync'
  && ['systemd-run', 'systemctl'].includes(program) && args[0] === '--user' });
const { ctx, rpc, rpcFrame } = host;
async function history(plan) {
  const { sessionId } = plan;
  const page = await rpc('session/events', { request: { address: { kind: 'session', sessionId }, maxMessages: 128 } });
  assert.equal(page.hasMore, false);
  const events = page.records.filter(r => r.type === 'event').map(r => r.event);
  const one = type => {
    const rows = events.filter(e => e.type === type);
    assert.equal(rows.length, 1);
    return rows[0];
  };
  const call = one('tool/call'), result = one('tool/result');
  assert.equal(call.data.name, 'read');
  assert.equal(call.data.callId, plan.callId);
  assert.deepEqual(JSON.parse(call.data.arguments), plan.args);
  assert.equal(result.data.message.toolCallId, plan.callId);
  assert.deepEqual(result.sourceEventSeqs, [call.seq]);
  assert.equal(!!result.data.message.isError, !plan.text);
  assert.equal(one('turn/end').data.reason.kind, 'completed');
  const content = result.data.message.content.map(({ type, text }) => ({ type, text }));
  assert.equal(content.length, 1);
  if (plan.text) {
    assert.ok(content[0].text.includes(`${plan.args.offset}: ${plan.text}`));
    assert.doesNotMatch(content[0].text, /-other-/);
  } else {
    assert.match(content[0].text, /outside the session workspace/i);
    assert.ok(!JSON.stringify(events).includes(marker));
  }
  return { call: call.seq, result: result.seq, content };
}

try {
  ctx.llm.registerAdapter([provider], new ReadPlan());
  if (!cold) {
    const ids = [];
    for (const path of dirs) ids.push((await rpc('workspace/create', { request: { path } })).workspace.workspaceId);
    assert.notEqual(ids[0], ids[1]);
    for (const [i, plan] of cases.entries()) {
      const workspaceId = ids[i === 1 ? 1 : 0];
      const { sessionId } = await rpc('session/create', { request: { workspaceId, agentPreset: 'standard' } });
      await rpc('session/rename', { request: { sessionId, title: plan.title } });
      await rpc('session/selectModel', { request: { sessionId, provider, model } });
      Object.assign(plan, { sessionId, workspaceId });
    }
  }
  for (const [i, plan] of cases.entries()) {
    const owner = ctx.workspaceRegistry.get(plan.workspaceId);
    assert.ok(owner.sessionIds.includes(plan.sessionId));
    assert.equal(owner.path, dirs[i === 1 ? 1 : 0]);
  }
  // These are independent, explicit API controls, not a Qt file browser.
  const controls = [];
  if (!cold) {
    for (const [i, plan] of cases.slice(0, 2).entries()) {
      const scope = { workspaceFileScopeId: plan.sessionId };
      const listing = await rpc('workspaceFiles/list', { ...scope, path: 'notes' });
      const names = listing.entries.map(row => row.name).sort();
      assert.deepEqual(names, ['note.txt', `only-${plan.tag}.txt`]);
      const range = { offset: plan.args.offset, limit: 1 };
      const page = await rpc('workspaceFiles/read', { ...scope, path: relative, range });
      assert.equal(page.absolutePath, filePaths[i]);
      assert.equal(page.offset, range.offset);
      assert.equal(page.lines, 1);
      assert.equal(page.text.replace(/\r$/, ''), plan.text);
      const denials = [];
      for (const path of [outside, filePaths[1 - i]]) {
        const { result } = await rpcFrame('workspaceFiles/read', { ...scope, path, range });
        assert.equal(result.ok, false);
        assert.equal(result.error.code, 'workspace-file/outside-workspace');
        assert.ok(!Object.hasOwn(result, 'value') && !JSON.stringify(result).includes(marker));
        denials.push(result.error.code);
      }
      controls.push({ names, range, text: page.text, denials });
    }
  }
  ctx.webServer.server.prependListener('request', request => {
    const path = request.url.split('?')[0];
    if (path === '/api/session/prompt') counters.prompts++;
    if (path.startsWith('/api/workspaceFiles/')) counters.fileApi++;
  });
  ctx.on('tools/result', () => { counters.tools++; });
  ctx.on('fs/observed', (target, obs, actor) => {
    if (actor?.name === 'read') counters.reads.push({ call: actor.callId, path: ctx.fs.processPath(target), kind: obs.kind });
  });
  send({ launchUrl: ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), cases, answer, controls });
  const rows = [];
  for await (const command of createInterface({ input: process.stdin, terminal: false })) {
    if (command === 'complete') break;
    const index = Number(command), plan = cases[index];
    const wait = await rpc('session/wait', { request: { sessionId: plan.sessionId, timeoutMs: 4000 } });
    assert.equal(wait.reason, 'idle');
    const row = await history(plan);
    if (cold) assert.deepEqual(row, prior.rows[index]);
    rows[index] = row;
    assert.deepEqual(await files(), original);
    send({ row, counters });
  }
  assert.equal(rows.filter(Boolean).length, cases.length);
  assert.deepEqual(counters, { prompts: cold ? 0 : 3, modelSteps: cold ? 0 : 6, tools: cold ? 0 : 3, fileApi: 0,
    reads: cold ? [] : cases.slice(0, 2).map((plan, i) => ({ call: plan.callId, path: filePaths[i], kind: 'present' })) });
  assert.deepEqual(await files(), original);
  assert.equal(host.network.blocked, 0);
  if (!cold) {
    for (const plan of cases) await ctx.sessions.flush(ctx.sessions.get(plan.sessionId));
    await writeFile(saved, JSON.stringify({ cases, rows, files: original }), { flag: 'wx', mode: 0o600 });
  }
  send({ counters, files: original });
} finally {
  await host.close();
}
