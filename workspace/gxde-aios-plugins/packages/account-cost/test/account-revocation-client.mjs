// Three separate processes share only one disposable profile. Only the seed receives synthetic values on stdin.
import { readdir } from 'node:fs/promises';
import { join } from 'node:path';
import { text } from 'node:stream/consumers';
import { isDeepStrictEqual } from 'node:util';
import { Context } from '@deepseek-ai/cordis';
import { credentialRef } from '@deepseek-ai/dsh-credentials';
import LocalCredentials, { CREDENTIALS_FILENAME } from '@deepseek-ai/dsh-credentials-local';
import * as accountsPlugin from 'gxde-plugin-account-cost';

async function observe() {
  const [phase, origin] = process.argv.slice(2), home = process.cwd(), dsh = join(home, 'dsh');
  const endpoint = new URL(origin);
  if (process.version !== 'v24.12.0' || process.env.HOME !== home || process.env.DSH_HOME !== dsh ||
      !['seed', 'revoke', 'cold'].includes(phase) || endpoint.protocol !== 'http:' || endpoint.hostname !== '127.0.0.1' ||
      !endpoint.port || origin !== endpoint.origin) throw Error('Expected a private local run');
  if (phase === 'seed' && (await readdir(home)).length) throw Error('Seed requires an empty profile');
  process.umask(0o077);
  const ctx = new Context();
  try {
    await ctx.plugin(LocalCredentials, { path: join(dsh, CREDENTIALS_FILENAME), dshHome: dsh, watch: false });
    await ctx.plugin(accountsPlugin, { hostId: 'f080-local', statePath: join(dsh, 'accounts.json') });
    const store = ctx.credentials, accounts = ctx.gxdeAccountCost;
    const ids = ['a', 'b'], refs = ids.map(id => credentialRef('GXDE_F080_REVOCATION_' + id.toUpperCase()));
    const rows = ids.map(id => ({ id, name: 'Same label', providerId: 'same-provider', protocol: 'openai',
      baseUrl: origin + '/' + id, models: [] }));
    function matchesExport(encoded) {
      const entries = JSON.parse(encoded);
      return Array.isArray(entries) && entries.length === rows.length && rows.every(row => entries.some(item => isDeepStrictEqual(item, row)));
    }
    if (phase === 'seed') {
      const values = JSON.parse(await text(process.stdin));
      if (!Array.isArray(values) || values.length !== 2 || !values.every(v => typeof v === 'string' && v.length > 0) || values[0] === values[1]) throw Error('Expected distinct fixture values');
      for (const [i, row] of rows.entries()) {
        await store.set(refs[i], values[i]);
        accounts.saveAccount({ ...row, credentialRef: refs[i] });
      }
      const exported = accounts.exportAccounts();
      return { metadataIntact: matchesExport(exported), exportOmitsBothMarkers: values.every(v => !exported.includes(v)) };
    }
    const metadataIntact = matchesExport(accounts.exportAccounts());
    const [a, b] = await Promise.all(refs.map(ref => store.resolve(ref)));
    const discovered = async id => isDeepStrictEqual(await accounts.discoverModels(id), [{ id: id + '-' + phase }]);
    if (phase === 'revoke') {
      const distinctManagedValues = a?.source === 'file' && b?.source === 'file' && a.value !== b.value;
      const baselineA = await discovered('a'), baselineB = await discovered('b');
      await store.unset(refs[0]); // The official managed reference operation; do not delete the account or edit the file.
      return { metadataIntact, distinctManagedValues, baselineA, baselineB, unsetAcknowledged: !(await store.describe(refs[0])).configured };
    }
    let stoppedBeforeDiscovery = false;
    try { await accounts.discoverModels('a'); } catch (error) { stoppedBeforeDiscovery = error?.reason === 'credential-unavailable'; }
    return { metadataIntact, revokedValueAbsent: a === undefined, revokedNotConfigured: !(await store.describe(refs[0])).configured,
      stoppedBeforeDiscovery, retainedValueManaged: b?.source === 'file', unaffectedDiscovery: await discovered('b') };
  } finally { await ctx.fiber.dispose(); }
}

try { process.stdout.write('F080 ' + JSON.stringify(await observe()) + '\n'); }
catch { process.exitCode = 1; } // Never print stored, exported, input or transport data, even on failure.
