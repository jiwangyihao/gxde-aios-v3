import {test, expect} from 'bun:test';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {contextProofOutput} from './context-proof.ts';

test('native session model, effort and permission controls stay route- and session-bound', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-session-options-'));
  try {
    const prefix = 'GXDE_SESSION_OPTIONS_PROOF ';
    const line = await contextProofOutput(new URL('./parity-session-options-host.mjs', import.meta.url), home, prefix);
    expect(JSON.parse(line.slice(prefix.length))).toEqual({
      nativeCatalog:true, modelProviderReadback:true, supportedEffortReadback:true,
      noInventedDefault:true, unsupportedEffortUnchanged:true, permissionReadback:true,
      crossSessionIsolation:true, modelRequests:0, blockedNetwork:0,
    });
  } finally {
    await rm(home, {recursive:true, force:true});
  }
}, 30000);
