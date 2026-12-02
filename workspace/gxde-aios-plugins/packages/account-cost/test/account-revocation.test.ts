import { expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const checks = {
  seed: ['metadataIntact', 'exportOmitsBothMarkers'],
  revoke: ['metadataIntact', 'distinctManagedValues', 'baselineA', 'baselineB', 'unsetAcknowledged'],
  cold: ['metadataIntact', 'revokedValueAbsent', 'revokedNotConfigured', 'stoppedBeforeDiscovery', 'retainedValueManaged', 'unaffectedDiscovery'],
} as const;
type Phase = keyof typeof checks;

test('F080: revoking one stored reference survives a cold client without disabling the other account', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-f080-cold-'));
  const node = fileURLToPath(new URL('../../../node_modules/node/bin/node', import.meta.url));
  const script = fileURLToPath(new URL('./account-revocation-client.mjs', import.meta.url));
  const markers = { a: randomUUID(), b: randomUUID() };
  const counts = () => ({ a: 0, b: 0, unexpected: 0, wrongCredential: 0 });
  const receipts = { seed: counts(), revoke: counts(), cold: counts() };
  const facts: Record<string, boolean> = {}, exits: Partial<Record<Phase, number>> = {};
  let phase: Phase = 'seed';
  const server = Bun.serve({ hostname: '127.0.0.1', port: 0, fetch(request) {
    const u = new URL(request.url), id = u.pathname === '/a/models' ? 'a' : u.pathname === '/b/models' ? 'b' : undefined;
    const tally = receipts[phase];
    if (!id || request.method !== 'GET' || u.search) { tally.unexpected++; return new Response(null, { status: 404 }); }
    tally[id]++; // Count even an unauthorized request: an HTTP refusal is not revocation.
    if (request.headers.get('authorization') !== 'Bearer ' + markers[id]) { tally.wrongCredential++; return new Response(null, { status: 403 }); }
    return Response.json({ data: [{ id: id + '-' + phase }] });
  }});
  try {
    for (const next of ['seed', 'revoke', 'cold'] as const) {
      phase = next;
      const child = Bun.spawn([node, script, phase, server.url.origin], { cwd: home, env: {
        PATH: dirname(node), HOME: home, USERPROFILE: home, DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'),
        XDG_CONFIG_HOME: join(home, 'config'), XDG_DATA_HOME: join(home, 'data'), XDG_CACHE_HOME: join(home, 'cache'), XDG_STATE_HOME: join(home, 'state'),
        CI: 'true', DSH_TELEMETRY_DISABLED: '1', OTEL_SDK_DISABLED: 'true',
      }, stdin: phase === 'seed' ? new Blob([JSON.stringify([markers.a, markers.b])]) : 'ignore',
      stdout: 'pipe', stderr: 'ignore', timeout: 8000, killSignal: 'SIGKILL' });
      // Waiting for exit (not just stdout) ensures the writer is gone before reopening exactly the same profile.
      const [exit, output] = await Promise.all([child.exited, new Response(child.stdout).text()]);
      exits[phase] = exit; expect(exit).toBe(0);
      const lines = output.split('\n').filter(line => line.startsWith('F080 '));
      expect(lines.length === 1).toBe(true);
      let values: Record<string, unknown>;
      try { values = JSON.parse(lines[0]!.slice(5)); } catch { throw new Error('Invalid F080 report; child output withheld'); }
      for (const key of checks[phase]) { const value = values?.[key] === true; facts[phase + '_' + key] = value; expect(value).toBe(true); }
    }
    expect(receipts.seed).toEqual({ a: 0, b: 0, unexpected: 0, wrongCredential: 0 });
    expect(receipts.revoke).toEqual({ a: 1, b: 1, unexpected: 0, wrongCredential: 0 });
    expect(receipts.cold).toEqual({ a: 0, b: 1, unexpected: 0, wrongCredential: 0 });
    const evidence = process.env.GXDE_F080_EVIDENCE_DIR;
    if (evidence) await writeFile(join(evidence, 'revocation.json'), JSON.stringify({ facts, receipts, exits }) + '\n', { mode: 0o600, flag: 'wx' });
  } finally { server.stop(true); await rm(home, { recursive: true, force: true }); }
}, 30000);
