import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { realpath } from 'node:fs/promises';
import { Readable, Writable } from 'node:stream';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { runtimeModule } from './runtime-manifest.mjs';

const output = value => process.stdout.write(JSON.stringify(value) + '\n');

export async function runAcp(runtime, args) {
  const { values, tokens } = parseArgs({ args, tokens: true, options: {
    new: { type: 'boolean' }, list: { type: 'boolean' }, resume: { type: 'string' },
    name: { type: 'string' }, patch: { type: 'string', multiple: true }, prompt: { type: 'string' },
  } });
  const actions = tokens.filter(t => ['new', 'list', 'resume'].includes(t.name));
  if (actions.length !== 1 || values.list && (values.prompt !== undefined || values.name !== undefined)) {
    throw new Error('Choose one of --new, --list or --resume ID; --list takes no name or prompt');
  }
  for (const { name, value } of tokens) {
    if (typeof value === 'string' && !value.trim()) throw new Error(`Missing --${name} value`);
  }
  const cwd = await realpath(process.cwd());
  const acp = await import(pathToFileURL(runtimeModule(runtime, '@agentclientprotocol/sdk')).href);
  const bin = runtimeModule(runtime, '@deepseek-ai/dsh/lib/bin.js');
  const patches = (values.patch ?? []).flatMap(file => ['--patch', file]);
  const child = spawn(process.execPath, [bin, 'acp', ...patches], { cwd, stdio: ['pipe', 'pipe', 'inherit'] });
  await once(child, 'spawn');
  const closed = once(child, 'close');
  const { agent, client } = acp.methods;
  const protocol = acp.ndJsonStream(Writable.toWeb(child.stdin), Readable.toWeb(child.stdout));
  let sessionId;
  try {
    await acp.client({ name: 'gxde-aios-cli' })
      .onRequest(client.session.requestPermission, () => ({ outcome: { outcome: 'cancelled' } }))
      .onNotification(client.session.update, ({ params }) => {
        if (params.sessionId === sessionId) output(params);
      })
      .connectWith(protocol, async ctx => {
        const init = await ctx.request(agent.initialize, { protocolVersion: acp.PROTOCOL_VERSION, clientCapabilities: {} });
        if (values.list) {
          let cursor;
          do {
            const page = await ctx.request(agent.session.list, { cwd, cursor });
            for (const session of page.sessions) output(session);
            cursor = page.nextCursor;
          } while (cursor);
          return;
        }
        const target = { cwd, mcpServers: [] };
        if (values.new) {
          ({ sessionId } = await ctx.request(agent.session.new, target));
        } else {
          if (!init.agentCapabilities?.sessionCapabilities?.resume) throw new Error('ACP resume is unavailable');
          // ACP resume acknowledges the requested ID, without returning a new ID.
          // A display label is never used to select or create another session.
          const reply = await ctx.request(agent.session.resume, { ...target, sessionId: values.resume });
          if (reply.sessionId !== undefined && reply.sessionId !== values.resume) throw new Error('ACP session mismatch');
          sessionId = values.resume;
        }
        if (!sessionId) throw new Error('Missing ACP session ID');
        output({ sessionId, cwd, name: values.name });
        if (values.prompt !== undefined) {
          const result = await ctx.request(agent.session.prompt, { sessionId, prompt: [{ type: 'text', text: values.prompt }] });
          output({ sessionId, stopReason: result.stopReason });
        }
        await ctx.request(agent.session.close, { sessionId });
      });
  } finally {
    child.stdin.end();
    const timer = setTimeout(() => child.kill(), 3000).unref();
    const [code, signal] = await closed;
    clearTimeout(timer);
    if (code !== 0) process.exitCode = code ?? (signal ? 1 : 0);
  }
}
