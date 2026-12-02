import { Context } from '@deepseek-ai/cordis';
import { createInterface } from 'node:readline';
import * as portal from '../src/index.js';

// Test-only stdin gate: both real processes attempt Cordis activation after the parent releases them.
const config = JSON.parse(process.argv[2]) as { dataDir: string; hostId: string; name: string; data: string };
const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
const lines = input[Symbol.asyncIterator]();
const emit = (event: object) => process.stdout.write(`${JSON.stringify(event)}\n`);
const scope = { hostId: config.hostId, workspaceId: 'workspace', sessionId: 'session' };

try {
  emit({ event: 'waiting' });
  if ((await lines.next()).value !== 'start') throw new Error('Expected the test start gate');
  const ctx = new Context();
  const fiber = await ctx.plugin(portal, { dataDir: config.dataDir, hostId: config.hostId });
  const service = ctx.get('gxdePortal');
  if (!service) throw new Error('Cordis did not provide the portal service');
  const bytes = Buffer.from(config.data, 'base64');
  const first = await service.stage(scope, { kind: 'file', name: config.name, mediaType: 'application/octet-stream', bytes }, service.snapshot(scope).revision);
  emit({ event: 'active', itemId: first.item.id, data: bytes.toString('base64') });
  for await (const command of lines) {
    if (command === 'write') {
      const more = Buffer.concat([bytes, Buffer.from([0, 254])]);
      const next = await service.stage(scope, { kind: 'file', name: `${config.name}-after-contention`, mediaType: 'application/octet-stream', bytes: more }, service.snapshot(scope).revision);
      emit({ event: 'wrote', itemId: next.item.id, data: more.toString('base64') });
    } else if (command === 'stop') {
      await fiber.dispose();
      break;
    } else throw new Error('Unexpected test command');
  }
} catch (error) {
  if (error instanceof portal.PortalError && error.code === 'busy') emit({ event: 'busy', code: error.code });
  else {
    emit({ event: 'error', message: error instanceof Error ? error.message : String(error) });
    process.exitCode = 1;
  }
} finally {
  input.close();
  process.stdin.destroy();
}
