// F101: controlled model requests, real native tool, workspace registry, approval service and Qt answerer.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises';
import { basename, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { LlmAdapter } from '@deepseek-ai/dsh-llm';
import { prepareProfile } from '@deepseek-ai/dsh/profile-boot';
import { desktopWorkspaceLayer } from '../../../scripts/local-profile.mjs';
import { contextHome, startContextHost } from '../../../test/context-host.mjs';

const [home, out] = process.argv.slice(2).map(path => resolve(path));
const digest = data => createHash('sha256').update(data).digest('hex');
const provider = 'gxde-owned-read-fixture', model = 'one-local-read', args = { file_path: 'note.txt' };
const plans = new Map(), observations = {}, cases = {}, privateTokens = [];
const textOf = message => message.content.filter(part => part.type === 'text').map(part => part.text).join('\n');
const receipt = { status: 'incomplete', scope: 'Two owned workspaces; Qt is the only approval answerer', cases: observations };
const dispositions = { a: 'allowed-once', b: 'rejected' };
let host, phase = 'setup';
async function save(file, value) {
  const body = JSON.stringify(value, null, 2) + '\n';
  assert.ok(!privateTokens.some(secret => body.includes(secret)), 'Private launch credential in evidence');
  await writeFile(join(out, file), body, { mode: 0o600, flag: 'wx' });
}
class ReadModel extends LlmAdapter {
  async resolveModel(route, id) {
    assert.equal(route, provider); assert.equal(id, model);
    return { provider, id, name: 'Owned read request', context: { contextWindow: 65536 } };
  }
  async listModels(route) { return [await this.resolveModel(route, model)]; }
  async *stream(options) {
    const plan = plans.get(options.sessionId);
    assert.ok(plan && !options.purpose && options.provider === provider && options.model === model);
    const rec = observations[plan.key], users = options.messages.filter(m => m.role === 'user' && m.source?.kind === 'user');
    assert.equal(users.length, 1); assert.equal(textOf(users[0]), plan.prompt);
    assert.ok(users[0].source.rpcId); rec.promptRequestId = users[0].source.rpcId;
    if (++rec.modelSteps === 1) {
      assert.ok(options.tools?.some(tool => tool.name === 'read'));
      const block = { type: 'tool-call', id: plan.callId, name: 'read', arguments: JSON.stringify(args) };
      yield { type: 'block-start', index: 0, blockType: 'tool-call' };
      yield { type: 'tool-call-delta', index: 0, id: block.id, name: block.name, argumentsDelta: block.arguments };
      yield { type: 'block-end', index: 0, block };
      yield { type: 'finish', reason: { kind: 'tool-calls' } }; return;
    }
    assert.equal(rec.modelSteps, 2);
    const answers = options.messages.filter(m => m.role === 'tool' && m.toolCallId === plan.callId);
    assert.equal(answers.length, 1); rec.nextModel = { callId: answers[0].toolCallId, isError: !!answers[0].isError, text: textOf(answers[0]) };
    const block = { type: 'text', text: 'End of the local read request.' }; // Never substitute a model paraphrase for the native result.
    yield { type: 'block-start', index: 0, blockType: 'text' }; yield { type: 'text-delta', index: 0, text: block.text };
    yield { type: 'block-end', index: 0, block }; yield { type: 'finish', reason: { kind: 'stop' } };
  }
}
const summary = () => ({ cases: Object.fromEntries(Object.entries(observations).map(([k, r]) => [k, {
  ...cases[k], asked: r.asks.length, approvalId: r.asks[0]?.id ?? null, decided: r.decisions[0]?.outcome ?? null,
  dispatched: r.dispatch.length, reads: r.reads.length, ended: !!r.end, resultText: r.toolResult?.text ?? null,
}])) });
try {
  assert.equal(process.cwd(), home); assert.notEqual(home, out); assert.deepEqual(await readdir(out), []);
  assert.equal((await stat(home)).mode & 0o077, 0); assert.equal((await stat(out)).mode & 0o077, 0);
  const root = await contextHome();
  const profile = prepareProfile('web');
  const layer = desktopWorkspaceLayer(), gateUrl = import.meta.resolve('gxde-plugin-workspace/read-approval');
  const gatePath = fileURLToPath(gateUrl);
  assert.ok(layer.some(p => p.insert?.some(row => row.id === 'gxde-workspace-read-approval' && row.name === gatePath)));
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches, ...layer]), { mode: 0o600 });
  phase = 'host'; host = await startContextHost({ ...root, patches: [
    { id: 'llm-pi-ai', disabled: true }, { id: 'agent-default-model', config: { provider, model } },
  ] });
  const { ctx, rpc } = host;
  const policy = [...ctx.loader.entries()].find(row => row.options.id === 'gxde-workspace-read-approval');
  assert.ok(ctx.approval && ctx.tools && policy?.fiber && !policy.disabled && policy.options.name === gateUrl);
  receipt.policy = { entry: 'gxde-plugin-workspace/read-approval', path: gatePath, sha256: digest(await readFile(gatePath)) };
  ctx.llm.registerAdapter([provider], new ReadModel());
  for (const key of ['a', 'b']) {
    const workspacePath = key === 'a' ? root.workspace : join(home, 'untrusted-b');
    if (key === 'b') await mkdir(workspacePath, { mode: 0o700 });
    const content = `Owned local note ${randomUUID()}`;
    await writeFile(join(workspacePath, args.file_path), content + '\n', { flag: 'wx', mode: 0o600 });
    const { workspace } = await rpc('workspace/create', { request: { path: workspacePath } });
    const { sessionId } = await rpc('session/create', { request: { workspaceId: workspace.workspaceId, agentPreset: 'standard' } });
    const title = 'F101 ' + key.toUpperCase(), callId = 'read_' + randomUUID(), prompt = `Read the local note for ${title}.`;
    await rpc('session/rename', { request: { sessionId, title } });
    await rpc('session/selectModel', { request: { sessionId, provider, model } });
    const owner = ctx.workspaceRegistry.get(workspace.workspaceId);
    assert.ok(owner?.sessionIds.includes(sessionId)); assert.equal(owner.path, workspacePath);
    const { agent } = await ctx.sessionController.resolveAgent(sessionId);
    assert.equal(agent.session.header.cwd, owner.path); assert.equal(ctx.approval.effectivePolicy(agent.session), 'ask');
    assert.equal(agent.ctx.tools.get('read', agent)?.name, 'read');
    const spec = cases[key] = { title, prompt, workspaceTitle: owner.title || basename(owner.path), workspacePath, workspaceId: owner.id, sessionId, callId };
    plans.set(sessionId, { key, ...spec, content });
    observations[key] = { ...spec, file: args.file_path, inputSha256: digest(content + '\n'), modelSteps: 0, asks: [], decisions: [], dispatch: [], reads: [], calls: [] };
  }
  for (const field of ['workspacePath', 'workspaceId', 'sessionId', 'callId']) assert.notEqual(cases.a[field], cases.b[field]);
  ctx.on('tools/execute', (exec, next) => {
    const plan = plans.get(exec.agent?.id);
    if (plan && exec.name === 'read') observations[plan.key].dispatch.push({ callId: exec.callId, args: exec.arguments });
    return next();
  });
  ctx.on('fs/observed', (target, obs, actor) => {
    const plan = plans.get(actor?.agent?.id);
    if (plan && actor.callId === plan.callId) observations[plan.key].reads.push({ path: target.displayPath, kind: obs.kind, callId: actor.callId });
  });
  ctx.on('session/event', (session, event) => {
    const plan = plans.get(session.id); if (!plan) return;
    const r = observations[plan.key], { type, seq, data } = event;
    if (type === 'approval/asked') r.asks.push({ seq, id: data.id, callId: data.callId, toolName: data.toolName, reason: data.reason });
    else if (type === 'approval/decided') r.decisions.push({ seq, id: data.id, outcome: data.outcome });
    else if (type === 'user/message' && data.source?.kind === 'user') r.user = { seq, requestId: data.source.rpcId, text: textOf(data) };
    else if (type === 'tool/call') r.calls.push({ seq, callId: data.callId, name: data.name, args: JSON.parse(data.arguments) });
    else if (type === 'tool/result') r.toolResult = { seq, callId: data.message.toolCallId, isError: !!data.message.isError, text: textOf(data.message), sourceSeqs: event.sourceEventSeqs };
    else if (type === 'turn/end') r.end = { seq, kind: data.reason.kind };
  });
  const launchUrl = ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()), endpoint = new URL(launchUrl);
  assert.equal(endpoint.hostname, '127.0.0.1'); assert.ok(endpoint.port && endpoint.protocol === 'http:');
  privateTokens.push(launchUrl, ...[...endpoint.searchParams.values()].filter(v => v.length >= 8));
  await writeFile(join(home, 'ready.json'), JSON.stringify({ launchUrl, cases }), { mode: 0o600, flag: 'wx' });
  phase = 'qt'; process.stdout.write('F101_READY\n');
  const input = createInterface({ input: process.stdin, terminal: false });
  let quit = false;
  for await (const line of input) {
    if (line === 'quit') { quit = true; break; }
    assert.equal(line, 'observe'); process.stdout.write(JSON.stringify(summary()) + '\n');
  }
  assert.ok(quit); phase = 'final';
  for (const plan of plans.values()) {
    const r = observations[plan.key], allow = plan.key === 'a';
    assert.equal(r.modelSteps, 2); assert.equal(r.user.requestId, r.promptRequestId); assert.equal(r.user.text, plan.prompt);
    assert.equal(r.asks.length, 1); assert.equal(r.decisions.length, 1); assert.equal(r.calls.length, 1);
    const [ask] = r.asks, [decision] = r.decisions, [call] = r.calls;
    assert.equal(call.callId, plan.callId); assert.equal(call.name, 'read'); assert.deepEqual(call.args, args);
    assert.equal(ask.callId, plan.callId); assert.equal(ask.toolName, 'read'); assert.ok(ask.reason.includes(plan.workspacePath) && ask.reason.includes('note.txt'));
    assert.equal(ask.id, decision.id); assert.equal(decision.outcome, dispositions[plan.key]);
    assert.ok(call.seq < ask.seq && ask.seq < decision.seq && decision.seq < r.toolResult.seq && r.toolResult.seq < r.end.seq);
    assert.deepEqual(r.toolResult.sourceSeqs, [call.seq]); assert.equal(r.end.kind, 'completed');
    assert.equal(r.toolResult.isError, !allow); assert.equal(r.toolResult.callId, plan.callId);
    assert.deepEqual(r.nextModel, { callId: plan.callId, isError: !allow, text: r.toolResult.text });
    assert.deepEqual(r.dispatch, allow ? [{ callId: plan.callId, args }] : []);
    assert.deepEqual(r.reads, allow ? [{ path: join(plan.workspacePath, args.file_path), kind: 'present', callId: plan.callId }] : []);
    if (allow) assert.ok(r.toolResult.text.includes(plan.content));
    else { assert.match(r.toolResult.text, /the user rejected tool "read"/); assert.ok(!r.toolResult.text.includes(plan.content)); }
    const { records, hasMore } = await rpc('session/events', { request: { address: { kind: 'session', sessionId: plan.sessionId }, maxMessages: 100 } });
    assert.equal(hasMore, false);
    const raw = records.filter(v => v.type === 'event' && ['tool/call','approval/asked','approval/decided','tool/result','turn/end'].includes(v.event.type)).map(v => v.event);
    assert.deepEqual(raw.map(e => e.seq), [call.seq, ask.seq, decision.seq, r.toolResult.seq, r.end.seq]);
    await save(plan.key + '.events.json', raw);
  }
  assert.notEqual(observations.a.asks[0].id, observations.b.asks[0].id);
  assert.equal(host.network.blocked, 0); receipt.status = 'passed';
} catch (error) {
  receipt.status = 'failed'; receipt.failure = { phase, code: error.code ?? error.name, line: /read-approval-host\.mjs:(\d+)/.exec(error.stack)?.[1] };
  process.stderr.write('F101_HOST_FAILED ' + JSON.stringify(receipt.failure) + '\n');
} finally {
  try { await host?.close(); } catch { receipt.status = 'failed'; receipt.failure ??= { phase: 'shutdown' }; }
  await save('receipt.json', receipt); process.exitCode = receipt.status === 'passed' ? 0 : 1;
}
