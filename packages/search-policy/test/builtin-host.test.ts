import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

// Separate process, private host and report per provider. -t gemini|dashscope|deepseek selects just one route.
for (const provider of ['gemini', 'dashscope', 'deepseek']) {
  test(provider + ': installed native search, structural evidence and credential ownership', async () => {
    const home = await mkdtemp(join(tmpdir(), 'gxde-builtin-' + provider + '-'));
    try {
      const output = await testNode(new URL('./builtin-host.mjs', import.meta.url), home, [provider]);
      const prefix = 'GXDE_BUILTIN_SEARCH ';
      const lines = output.split('\n').filter(line => line.startsWith(prefix));
      expect(lines.length).toBe(1);
      // A failing privacy assertion must not echo the value that failed it.
      expect(/private-(?:search-secret|chat-account|chat-model|upstream-detail)-|GXDE_TEST_SEARCH_|Bearer /.test(lines[0]!)).toBe(false);
      const report = JSON.parse(lines[0]!.slice(prefix.length));
      expect(report.provider).toBe(provider);
      expect(report.entry).toBe('ctx.web.search');
      expect(report.missingCredential).toMatchObject({ code: 'WEB_PROVIDER_CREDENTIAL_MISSING', dispatched: 0, quota: { used: 0 } });
      expect(report.exhausted).toMatchObject({ code: 'WEB_SEARCH_QUOTA_EXCEEDED', dispatched: 0, quota: { remaining: 0 } });
      expect(report.receivedByProvider).toEqual(report.attemptedByProvider);
      expect(report.receivedByProvider[provider]).toBe(report.exhausted.quota.used);
      expect(report.boundary).toMatchObject({ modelRouteUnchanged: true, sessionLogUnchanged: true, modelPrompted: false });
      expect(report.resultLinkHits).toBe(0);
      if (process.env.GXDE_BUILTIN_SEARCH_EVIDENCE_DIR) {
        const dir = resolve(process.env.GXDE_BUILTIN_SEARCH_EVIDENCE_DIR);
        await mkdir(dir, { recursive: true, mode: 0o700 });
        await writeFile(join(dir, provider + '.json'), JSON.stringify(report, null, 2) + '\n', { mode: 0o600 });
      }
    } finally { await rm(home, { recursive: true, force: true }); }
  }, 30_000);
}
