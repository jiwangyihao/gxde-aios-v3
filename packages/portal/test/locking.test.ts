import { afterEach, expect, test } from 'bun:test';
import { Context } from '@deepseek-ai/cordis';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import * as portal from '../src/index.js';

interface WorkerConfig { dataDir: string; hostId: string; name: string; data: string; }
type WorkerMessage =
  | { event: 'waiting' }
  | { event: 'active' | 'wrote'; itemId: string; data: string }
  | { event: 'busy'; code: string }
  | { event: 'error'; message: string };

const cleanup: (() => void | Promise<void>)[] = [];
afterEach(async () => { for (const dispose of cleanup.splice(0).reverse()) await dispose(); });

function startWriter(config: WorkerConfig) {
  const child = spawn(process.execPath, [fileURLToPath(new URL('./writer-process.ts', import.meta.url)), JSON.stringify(config)], { stdio: ['pipe', 'pipe', 'pipe'] });
  const exited = once(child, 'exit').then(() => undefined);
  let diagnostics = '';
  child.stderr.on('data', (chunk: Buffer) => { diagnostics += chunk.toString(); });
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })[Symbol.asyncIterator]();
  const kill = async () => { child.kill('SIGKILL'); await exited; };
  cleanup.push(kill);
  return {
    send(command: string) { child.stdin.write(`${command}\n`); },
    async next(): Promise<WorkerMessage> {
      const line = await lines.next();
      if (line.done) throw new Error(`Writer exited without a result: ${diagnostics}`);
      return JSON.parse(line.value) as WorkerMessage;
    },
    kill,
    exited,
  };
}

test('abrupt writer exit releases ownership; two real Cordis processes cannot race restart or garbage collection', async () => {
  const directory = mkdtempSync(join(tmpdir(), 'gxde-portal-lock-'));
  cleanup.push(() => rmSync(directory, { recursive: true, force: true }));
  const vectors = JSON.parse(readFileSync(new URL('../fixtures/staging-native.json', import.meta.url), 'utf8')) as { binaries: { base64: string }[] };
  const scope = { hostId: 'lock-test-host', workspaceId: 'workspace', sessionId: 'session' };
  const common = { dataDir: directory, hostId: scope.hostId };
  const owner = startWriter({ ...common, name: 'original', data: vectors.binaries[0].base64 });
  expect(await owner.next()).toEqual({ event: 'waiting' });
  owner.send('start');
  const original = await owner.next();
  expect(original.event).toBe('active');
  if (original.event !== 'active') throw new Error(JSON.stringify(original));
  // SIGKILL bypasses every Cordis disposer and JS finally block.
  await owner.kill();

  const contenders = [
    startWriter({ ...common, name: 'contender-a', data: vectors.binaries[1].base64 }),
    startWriter({ ...common, name: 'contender-b', data: Buffer.concat([Buffer.from(vectors.binaries[1].base64, 'base64'), Buffer.from([42])]).toString('base64') }),
  ];
  expect(await Promise.all(contenders.map((worker) => worker.next()))).toEqual([{ event: 'waiting' }, { event: 'waiting' }]);
  for (const worker of contenders) worker.send('start');
  const reports = await Promise.all(contenders.map((worker) => worker.next()));
  expect(reports.map((report) => report.event).sort()).toEqual(['active', 'busy']);
  const winnerIndex = reports[0].event === 'active' ? 0 : 1;
  const winner = contenders[winnerIndex], loser = contenders[1 - winnerIndex];
  const active = reports[winnerIndex];
  if (active.event !== 'active') throw new Error(JSON.stringify(active));
  expect(reports[1 - winnerIndex]).toEqual({ event: 'busy', code: 'busy' });
  await loser.exited;
  // The losing connection's close must not release the winner's ownership.
  const blocked = startWriter({ ...common, name: 'still-blocked', data: vectors.binaries[0].base64 });
  expect(await blocked.next()).toEqual({ event: 'waiting' });
  blocked.send('start');
  expect(await blocked.next()).toEqual({ event: 'busy', code: 'busy' });
  await blocked.exited;
  winner.send('write');
  const finalWrite = await winner.next();
  expect(finalWrite.event).toBe('wrote');
  if (finalWrite.event !== 'wrote') throw new Error(JSON.stringify(finalWrite));
  await winner.kill();

  const ctx = new Context();
  const fiber = await ctx.plugin(portal, common);
  cleanup.push(() => fiber.dispose());
  const service = ctx.get('gxdePortal');
  if (!service) throw new Error('Cordis did not publish the restarted service');
  const snapshot = service.snapshot(scope);
  expect(snapshot.revision).toBe(3);
  expect(snapshot.items.map((item) => item.id)).toEqual([finalWrite.itemId, active.itemId, original.itemId]);
  for (const record of [original, active, finalWrite]) {
    expect(service.readBytes(scope, record.itemId)).toEqual(Buffer.from(record.data, 'base64'));
  }
}, 10_000);
