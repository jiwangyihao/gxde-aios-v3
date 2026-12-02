// This process starts only after the native host exits; there is never a second ledger writer.
import assert from 'node:assert/strict';
import { readFileSync, statSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

assert.equal(process.version, 'v24.12.0', 'Use test/isolated-node.ts and the pinned Node');
process.umask(0o077);
const root = process.cwd();
assert.equal(resolve(process.env.HOME), root);
assert.equal(resolve(process.env.DSH_HOME), join(root, 'dsh'));
for (const [variable, directory] of Object.entries({
  XDG_CONFIG_HOME: 'config', XDG_CACHE_HOME: 'cache', XDG_DATA_HOME: 'data', XDG_RUNTIME_DIR: 'runtime', TMPDIR: 'tmp',
})) process.env[variable] = join(root, directory);
process.env.DSH_TELEMETRY_DISABLED = '1';
const [{ Context }, { default: LocalCredentialProvider }, plugin] = await Promise.all([
  import('@deepseek-ai/cordis'), import('@deepseek-ai/dsh-credentials-local'), import('gxde-plugin-account-cost'),
]);
const live = JSON.parse(readFileSync(join(root, 'native-usage-live.json'), 'utf8'));
assert.notEqual(process.pid, live.processId, 'Cold read must run in a distinct Node process');
const statePath = join(root, 'native-accounts.json');
function snapshot() {
  const stat = statSync(statePath, { bigint: true });
  return { bytes: readFileSync(statePath, 'utf8'), identity: [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].map(String) };
}
const before = snapshot(), ctx = new Context();
const credentials = await ctx.plugin(LocalCredentialProvider, {
  path: join(root, 'cold-credentials.yaml'), dshHome: process.env.DSH_HOME, watch: false,
});
let fiber;
try {
  fiber = await ctx.plugin(plugin, { hostId: live.scopes.a.scope.hostId, statePath });
  const service = ctx.get('gxdeAccountCost');
  assert.ok(service, 'The actual plugin must reopen the durable ledger');
  const scopes = {};
  for (const [key, expected] of Object.entries(live.scopes)) {
    const rows = service.listRequests(expected.scope), summary = service.summary(expected.scope);
    assert.deepEqual(rows, expected.rows, 'Cold rows must retain native identity, usage and attribution');
    assert.deepEqual(summary, expected.summary, 'Cold token/money summaries must match the live service');
    scopes[key] = { scope: expected.scope, rows, summary };
  }
  const detached = service.listRequests(live.scopes.a.scope);
  detached[0].usage.totalTokens = 999999;
  detached[0].native.provider = 'not-the-provider';
  assert.deepEqual(service.listRequests(live.scopes.a.scope), live.scopes.a.rows);
  assert.equal(scopes.empty.rows.length, 0);
  assert.deepEqual(snapshot(), before, 'Cold reads must not rewrite the ledger');
  await writeFile(join(root, 'native-usage-cold.json'), JSON.stringify({
    processId: process.pid, node: process.version, distinctProcess: true, startedAfterHostExit: true,
    ledgerWrites: 0, verifiedRows: Object.values(scopes).reduce((count, value) => count + value.rows.length, 0), scopes,
  }), { flag: 'wx', mode: 0o600 });
  console.log('GXDE_NATIVE_USAGE_COLD_VERIFIED');
} finally {
  await fiber?.dispose();
  await credentials.dispose();
}
