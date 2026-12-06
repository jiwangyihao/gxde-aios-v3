import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('Todo keeps file durability and reopen boundaries when Windows directory flush is unavailable', async () => {
  const home = await mkdtemp(join(tmpdir(), 'gxde-todo-durability-'));
  try {
    const output = await testNode(new URL('./durability-platform-host.mjs', import.meta.url), home);
    const prefix = 'GXDE_TODO_DURABILITY ';
    const line = output.split('\n').find(value => value.startsWith(prefix));
    expect(line).toBeDefined();
    const proof = JSON.parse(line!.slice(prefix.length));
    expect(proof.nativePlatform).toBe(process.platform);
    expect(proof.windowsFirstAdd).toMatchObject({ returned: true, revision: 1, done: false,
      fileFlushedBeforeRename: true, directoryFlushAttempted: false, authoritativeFileMatches: true, reopenedSameRecord: true });
    expect(proof.fileFlushFailure).toMatchObject({ rejected: true, causeCode: 'EPERM', replacementNotReached: true,
      oldFileAndMemoryUnchanged: true, temporaryRemoved: true, laterExplicitMutationAllowed: true });
    expect(proof.replacementFailure).toMatchObject({ rejected: true, oldFileAndMemoryUnchanged: true,
      temporaryRemoved: true, reopenedOriginalRecord: true });
    expect(proof.postReplacementFailure).toMatchObject({ rejected: true, causeCode: 'EIO', firstRecordPresentInFinalFile: true,
      noSuccessReceipt: true, liveReadAndWriteBlocked: true, noSecondRecord: true, reopenUsesAuthoritativeFile: true });
    if (process.platform !== 'win32') expect(proof.nativeNonWindows).toMatchObject({ executed: true, directoryFlushRetained: true, reopenedSameRecord: true });
    if (process.env.GXDE_TODO_DURABILITY_EVIDENCE_DIR) {
      const evidence = resolve(process.env.GXDE_TODO_DURABILITY_EVIDENCE_DIR);
      await mkdir(evidence, { recursive: true, mode: 0o700 });
      await writeFile(join(evidence, 'durability.json'), JSON.stringify(proof, null, 2) + '\n', { mode: 0o600 });
    }
  } finally { await rm(home, { recursive: true, force: true }); }
}, 30000);
