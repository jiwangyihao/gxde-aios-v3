import { expect, test } from 'bun:test';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

// One combined A/B proof; provider protocol proofs live elsewhere and are not replayed here.
test('portable search preferences never transport Host authority or credentials', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-search-portability-'));
  try {
    const output = await testNode(new URL('./portable-host.mjs', import.meta.url), home);
    // A privacy failure must show only a boolean, never the value which escaped.
    expect(/portability-private-|SEARCH_PORTABILITY_KEY|[?&]token=|dsh-auth-|Bearer |https?:\/\//.test(output)).toBe(false);
    const prefix = 'GXDE_SEARCH_PORTABILITY ';
    const lines = output.trim().split('\n');
    expect(lines.length === 1 && lines[0]!.startsWith(prefix)).toBe(true);
    const report = JSON.parse(lines[0]!.slice(prefix.length));
    expect(report.proof).toBe('installed-dsh-search-preference-portability');
    expect(report.runtime).toBe('v24.12.0');
    expect(report.boundary).toMatchObject({ hosts: 2, distinctProcesses: true, distinctHomes: true,
      distinctProfiles: true, distinctCredentialStores: true, liveSessions: 2, host: 'stock runProfile(web)',
      localServiceSearchCalls: 0, modelPrompted: false, publicNetworkUsed: false, renderedUiClaimed: false });
    expect(report.portable).toEqual({ preferences: { provider: 'exa', priority: ['exa', 'deepseek', 'dashscope', 'perplexity'], timeoutMs: 1700 },
      onlyPublicJSONTransferred: true, importGrantedNothing: true, nativeNamespaceRedacted: true,
      cliDisplaysRedacted: true, localPolicyPreserved: true, staleWriteRejected: true });
    expect(report.invalidImport).toEqual({ rejected: true, hostHttpRequests: 0, providerRequests: 0,
      profileUnchanged: true, credentialsUnchanged: true, namespaceUnchanged: true, privateValuesAbsent: true });
    expect(report.credentials).toEqual({ sameReferenceDifferentValues: true, bothDurablyStored: true,
      bUnboundStillConfigured: true, bUnsetNotConfigured: true, hostAUnchanged: true });
    for (const name of ['aBound', 'bBound']) {
      expect(report.scenarios[name]).toEqual({ denied: false, dispatches: 1, sourceMatched: true,
        modelRouteUnchanged: true, sessionLogUnchanged: true, receiverRequests: 1 });
    }
    for (const name of ['bNoGrant', 'bImportedNoGrant', 'bUnbound']) {
      expect(report.scenarios[name]).toMatchObject({ denied: true, dispatches: 0, receiverRequests: 0,
        modelRouteUnchanged: true, sessionLogUnchanged: true });
      expect(['WEB_PROVIDER_CONFIGURED_UNAVAILABLE', 'WEB_PROVIDER_NOT_AUTHORIZED', 'WEB_PROVIDER_CREDENTIAL_MISSING']
        .includes(report.scenarios[name].code)).toBe(true);
    }
    expect(report.receiver.counts).toEqual({ total: 2, A: 1, B: 1, resultLinks: 0 });
    expect(report.receiver.observations).toEqual(['A', 'B'].map(host => ({ host, ownCredential: true,
      otherHostCredentialAbsent: true, privateContextAbsent: true })));
    expect(report.commands).toEqual({ 'key-set': 2, 'key-status': 4, bind: 2, export: 2, import: 2, unbind: 1, 'key-unset': 1 });
    expect(report.hosts.map((host: { host: string }) => host.host)).toEqual(['A', 'B']);
    for (const host of report.hosts) {
      expect(host.httpRequests).toBeGreaterThan(0);
      expect(host.apiRequests['/api/credentials/set']).toBe(1);
      expect(host.apiRequests['/api/settings/mutate']).toBeGreaterThan(0);
      expect(host.transport).toMatchObject({ fetchCalls: 1, blockedCalls: 0, resultLinkAttempts: 0, subprocessAttempts: 0 });
      expect(host.transport.socketConnections).toBeGreaterThan(0);
    }
    expect(report.privacy).toEqual({ nativeAndCliOutputsChecked: true, hostLogsChecked: true,
      authenticationKeptInPrivatePipes: true, modelRouteUnchanged: true, sessionLogsUnchanged: true });
    if (process.env.GXDE_SEARCH_SETTINGS_EVIDENCE_DIR) {
      const directory = resolve(process.env.GXDE_SEARCH_SETTINGS_EVIDENCE_DIR);
      await mkdir(directory, { recursive: true, mode: 0o700 });
      await writeFile(join(directory, 'portability.json'), JSON.stringify(report, null, 2) + '\n', { mode: 0o600 });
    }
  } finally { await rm(home, { recursive: true, force: true }); }
}, 30_000);
