import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

// One stock host, installed exports and real idle Agents; no model turn or public provider request.
test('installed search policy keeps native sources, authorized routes and actual-session quotas separate', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-search-host-'));
  try {
    const output = await testNode(new URL('./search-host.mjs', import.meta.url), home);
    // A boolean assertion avoids echoing credential/account canaries on failure.
    expect(/search-(?:exa-synthetic|perplexity-synthetic|cookie|error-body|private-account|private-model)-|UNSOURCED_PROSE_MUST_NOT_ESCAPE|Bearer /.test(output)).toBe(false);
    const evidence = JSON.parse(output.trim().split('\n').at(-1)!);
    expect(evidence.proof).toBe('installed-dsh-web-search-loopback');
    expect(evidence.boundary).toMatchObject({ host: 'stock runProfile(web)', liveSessions: 2,
      modelPrompted: false, commercialProvidersTested: false, browserOrQtTested: false, localServiceSearchCalls: 0 });
    expect(evidence.receiver.counts).toEqual({ exa: 6, perplexity: 3, resultLinks: 0 });
    expect(evidence.receiver.byPath).toEqual({ '/exa-fixture/search': 6, '/perplexity-fixture/chat/completions': 3 });
    expect(evidence.transport).toMatchObject({ fetchCalls: 9, blockedCalls: 0, resultLinkAttempts: 0, subprocessAttempts: 0 });
    const scenarios = evidence.scenarios;
    expect(scenarios.exaSourced.provenance).toMatchObject({ selected: 'exa', grounded: 'true', outcome: 'sourced', renderedQuota: { used: 1, limit: 2 } });
    expect(scenarios.retainedResultRead).toMatchObject({ entry: 'dsh-tool-web.presentSearchResult', reads: 3, fetchCalls: 0,
      wire: { exa: 0, perplexity: 0, resultLinks: 0 }, renderedQuota: { used: 1, limit: 2 } });
    expect(scenarios.exaEmptyNewDispatch).toMatchObject({ wire: { exa: 1, perplexity: 0, resultLinks: 0 },
      result: { sources: [] }, provenance: { outcome: 'empty', grounded: 'false', fallback: 'false', renderedQuota: { used: 2, limit: 2 } } });
    expect(scenarios.independentSession.provenance.renderedQuota).toEqual({ used: 1, limit: 2 });
    expect(scenarios.noFallback429).toMatchObject({ wire: { exa: 1, perplexity: 0, resultLinks: 0 },
      error: { code: 'WEB_RATE_LIMITED', quota: { applied: true, used: 1, limit: 1 } } });
    expect(scenarios.authorizedFallback).toMatchObject({ wire: { exa: 1, perplexity: 1, resultLinks: 0 },
      provenance: { requested: 'exa', selected: 'perplexity', fallback: 'true', outcome: 'sourced', renderedQuota: { used: 2, limit: 2 } } });
    for (const label of ['exhaustedSession', 'noFallbackRetryBlocked', 'authorizedFallbackQuotaBlocked']) {
      expect(scenarios[label]).toMatchObject({ fetchCalls: 0, wire: { exa: 0, perplexity: 0, resultLinks: 0 },
        error: { code: 'WEB_SEARCH_QUOTA_EXCEEDED', selectedProvider: null, attempts: [] } });
    }
    expect(scenarios.quotaStopsFallback).toMatchObject({ wire: { exa: 1, perplexity: 0, resultLinks: 0 },
      error: { code: 'WEB_SEARCH_QUOTA_EXCEEDED', quota: { applied: true, used: 1, limit: 1 } } });
    expect(scenarios.citationOnly.result.sources).toEqual([{ url: expect.stringMatching(/\/citation-only$/) }]);
    expect(scenarios.citationOnly.provenance).toMatchObject({ selected: 'perplexity', outcome: 'sourced', grounded: 'true' });
    expect(scenarios.proseOnly).toMatchObject({ wire: { exa: 0, perplexity: 1, resultLinks: 0 },
      error: { code: 'WEB_UNSOURCED_ANSWER', quota: { applied: true, used: 2, limit: 2 } } });
    expect(evidence.privacy).toEqual({ accountSelectionUnchanged: true, nativeSessionLogsUnchanged: true,
      providerRequestsContainNoPrivateContext: true, emittedResultsContainNoCredentialsOrSessionIds: true });
    // The child inherits no additional environment. Only its already-sanitized evidence may leave the private HOME.
    if (process.env.GXDE_SEARCH_EVIDENCE_DIR) {
      const directory = resolve(process.env.GXDE_SEARCH_EVIDENCE_DIR);
      await mkdir(directory, { recursive: true, mode: 0o700 });
      await writeFile(join(directory, 'search.json'), JSON.stringify(evidence, null, 2) + '\n', { mode: 0o600 });
    }
  } finally {
    await rm(home, { recursive: true, force: true });
  }
}, 30000);
