// Real MCP startup witness: mounted only by tst_mcp_startup_stock in a fresh test root.
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {mkdir, writeFile} from 'node:fs/promises';
import net from 'node:net';
import {join} from 'node:path';

export const inject = ['tools', 'sessionController', 'agents'];
export async function apply(ctx) {
  const root = process.env.GXDE_MCP_TEST_CASE;
  assert.ok(root && root.startsWith(process.env.GXDE_MCP_TEST_ROOT + '/'));
  let agent;
  const server = net.createServer(socket => {
    let input = '';
    socket.setEncoding('utf8');
    socket.on('data', chunk => {
      input += chunk;
      if (input.length > 1024) return socket.destroy();
      if (!input.includes('\n')) return;
      socket.removeAllListeners('data');
      void (async () => {
        const {call} = JSON.parse(input);
        const names = ctx.tools.definitions().map(tool => tool.name).filter(name => name.startsWith('mcp__f115_')).sort();
        const notes = [];
        if (call) {
          if (!agent) {
            const cwd = join(root, 'tool-workspace');
            await mkdir(cwd, {mode: 0o700, recursive: true});
            const {sessionId} = await ctx.sessionController.create({cwd, agentPreset: 'standard'});
            ({agent} = await ctx.sessionController.resolveAgent(sessionId));
          }
          for (const name of names) {
            assert.ok(['mcp__f115_note__public_note', 'mcp__f115_peer__public_note'].includes(name));
            const id = randomUUID();
            const batch = await ctx.agents.withInitiator(agent, () => agent.ctx.tools.execute({
              agent, signal: AbortSignal.timeout(5000), calls: [{type: 'tool-call', name, id, arguments: '{}'}],
            }));
            assert.equal(batch.results.length, 1);
            const [row] = batch.results;
            assert.equal(row.callId, id);
            assert.equal(row.result.isError, false);
            const note = JSON.parse(row.result.value.content[0].text);
            assert.equal(note.note, 'F115 public local note.');
            notes.push({name, service: note.service, pid: note.pid});
          }
        }
        socket.end(JSON.stringify({ok: true, names, notes}) + '\n');
      })().catch(() => socket.end('{"ok":false}\n'));
    });
  });
  ctx.effect(() => () => new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve())), 'MCP test probe');
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  await writeFile(join(root, 'probe.json'), JSON.stringify({port: server.address().port}), {mode: 0o600});
}
