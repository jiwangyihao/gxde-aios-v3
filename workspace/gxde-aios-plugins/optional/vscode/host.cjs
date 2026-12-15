const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { realpath } = require('node:fs/promises');
const { isAbsolute, join } = require('node:path');
const { Readable, Writable } = require('node:stream');
const { pathToFileURL } = require('node:url');
const { previewEdit } = require('./preview.cjs');

// A fresh client, ACP session and approval ledger per command. DSH owns the
// actual edit; the editor has no write tool and never replays a decision.
async function ask({ host, root, prompt, review, report, signal }) {
  if (!isAbsolute(host)) throw new Error('请在用户设置中指定本机 GXDE AIOS Host 的绝对路径。');
  const directory = await realpath(host);
  const { installedRuntime, runtimeFile, runtimeModule, requireInstalledPackages } =
    await import(pathToFileURL(join(directory, 'scripts/runtime-manifest.mjs')).href);
  const runtime = installedRuntime(directory);
  if (!runtime) throw new Error('所选目录不是已安装的 GXDE AIOS Host。');
  requireInstalledPackages(runtime);
  const node = runtimeFile(runtime, runtime.manifest.node, 'Node', true);
  const bin = runtimeModule(runtime, '@deepseek-ai/dsh/lib/bin.js');
  const acp = await import(pathToFileURL(runtimeModule(runtime, '@agentclientprotocol/sdk')).href);
  const { agent, client } = acp.methods;
  const calls = new Map();
  let sessionId;
  function update({ params }) {
    if (!sessionId || params.sessionId !== sessionId) return;
    const item = params.update;
    if (item.sessionUpdate === 'agent_message_chunk' && item.content.type === 'text') report(item.content.text);
    if (item.sessionUpdate === 'tool_call') {
      const id = item.toolCallId;
      calls.set(id, !calls.has(id) && item.title === 'edit' ? item.rawInput : null);
    } else if (item.sessionUpdate === 'tool_call_update' && ['completed', 'failed'].includes(item.status)) {
      calls.set(item.toolCallId, null);
    }
  }
  async function permission({ params, signal: request }) {
    const cancelled = { outcome: { outcome: 'cancelled' } };
    if (!sessionId || params.sessionId !== sessionId || signal.aborted || request.aborted) return cancelled;
    const id = params.toolCall.toolCallId;
    const input = calls.get(id);
    calls.set(id, null);
    const choose = kind => params.options.find(option => option.kind === kind)?.optionId;
    const allow = choose('allow_once'), reject = choose('reject_once');
    if (!allow || !reject || allow === reject) return cancelled;
    let approved = false;
    if (input) {
      try {
        const proposal = await previewEdit(root, input);
        const active = AbortSignal.any([signal, request]);
        active.throwIfAborted();
        if (await review(proposal, active)) {
          approved = await proposal.unchanged();
          if (!approved) report('文件在审批时发生变化，本次编辑已拒绝。');
        }
      } catch (error) {
        report(`未能确认差异，已拒绝：${error.message}`);
      }
    } else {
      report('已拒绝不属于本次文本编辑的授权请求。');
    }
    if (signal.aborted || request.aborted) return cancelled;
    return { outcome: { outcome: 'selected', optionId: approved ? allow : reject } };
  }

  signal.throwIfAborted();
  const child = spawn(node, [bin, 'acp', '--patch', join(__dirname, 'review.patch.json')], {
    cwd: root, env: { ...process.env, DSH_PERMISSION_MODE: 'read-only' }, stdio: ['pipe', 'pipe', 'ignore'],
  });
  await once(child, 'spawn');
  const closed = once(child, 'close');
  const stop = () => child.kill();
  signal.addEventListener('abort', stop, { once: true });
  try {
    signal.throwIfAborted();
    const stream = acp.ndJsonStream(Writable.toWeb(child.stdin), Readable.toWeb(child.stdout));
    await acp.client({ name: 'gxde-aios-companion' })
      .onNotification(client.session.update, update)
      .onRequest(client.session.requestPermission, permission)
      .connectWith(stream, async ctx => {
        await ctx.request(agent.initialize, { protocolVersion: acp.PROTOCOL_VERSION, clientCapabilities: {} });
        ({ sessionId } = await ctx.request(agent.session.new, { cwd: root, mcpServers: [] }));
        if (!sessionId) throw new Error('未获得本次会话 ID。');
        const { stopReason } = await ctx.request(agent.session.prompt, {
          sessionId, prompt: [{ type: 'text', text: prompt }],
        });
        await ctx.request(agent.session.close, { sessionId });
        if (stopReason !== 'end_turn') report(`会话已停止：${stopReason}`);
      });
  } finally {
    signal.removeEventListener('abort', stop);
    child.stdin.end();
    const timer = setTimeout(() => child.kill('SIGKILL'), 3000).unref();
    try { await closed; } finally { clearTimeout(timer); }
  }
}

module.exports = { ask };
