import { expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { Context } from '@deepseek-ai/cordis';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import * as plugin from '../src/index.js';

test('F080: account export retains both configurations, not their managed credentials or host bindings', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-f080-export-'));
  const ctx = new Context();
  try {
    await ctx.plugin(LocalCredentials, { path: join(home, 'credentials.yaml'), dshHome: home, watch: false });
    await ctx.plugin(plugin, { hostId: 'export-host', statePath: join(home, 'accounts.json') });
    const accounts = ctx.gxdeAccountCost;
    const rows = ['left', 'right'].map(id => ({ id, name: 'Same label', providerId: 'same-provider', protocol: 'openai' as const,
      baseUrl: 'http://127.0.0.1/v1', billing: 'none' as const, models: [{ id: 'model-' + id }] }));
    const excluded: string[] = [];
    for (const row of rows) {
      const ref = credentialRef('GXDE_F080_EXPORT_' + row.id), value = randomUUID(), nativeProvider = 'local-route-' + row.id;
      await ctx.credentials.set(ref, value);
      expect((await ctx.credentials.describe(ref)).configured).toBe(true);
      accounts.saveAccount({ ...row, credentialRef: ref, nativeProvider });
      excluded.push(value, ref, nativeProvider);
    }
    const exported = accounts.exportAccounts();
    expect(excluded.every(value => !exported.includes(value))).toBe(true);
    let data: unknown;
    try { data = JSON.parse(exported); } catch { throw new Error('Invalid account export; contents withheld'); }
    expect(Array.isArray(data) && data.length === rows.length && rows.every(row => data.some(item => isDeepStrictEqual(item, row)))).toBe(true);
  } finally {
    try { await ctx.fiber.dispose(); } finally { await rm(home, { recursive: true, force: true }); }
  }
});
