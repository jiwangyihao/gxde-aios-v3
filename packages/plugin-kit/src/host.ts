import { randomUUID } from 'node:crypto';
import { linkSync, mkdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { dshHomePath } from '@deepseek-ai/dsh-home-paths';

/** A local grouping key shared by W3 stores, never an authentication or pairing credential. */
export function resolveHostId(configured?: string, root = dshHomePath('gxde')): string {
  if (configured !== undefined) {
    if (!configured.trim() || configured !== configured.trim()) throw new TypeError('Invalid hostId');
    return configured;
  }
  const file = join(root, 'host-id');
  const readId = () => {
    const id = readFileSync(file, 'utf8').trim();
    if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id)) throw new Error('Invalid stored GXDE host-id');
    return id;
  };
  try { return readId(); } catch (e) { if ((e as NodeJS.ErrnoException).code !== 'ENOENT') throw e; }
  mkdirSync(root, { recursive: true, mode: 0o700 });
  const id = randomUUID(), tmp = join(root, '.' + id);
  writeFileSync(tmp, id + '\n', { flag: 'wx', mode: 0o600 });
  try {
    try { linkSync(tmp, file); return id; }
    catch (e) { if ((e as NodeJS.ErrnoException).code !== 'EEXIST') throw e; return readId(); }
  } finally { unlinkSync(tmp); }
}
