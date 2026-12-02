import { expect, test } from 'bun:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { testNode } from '../../../test/isolated-node.js';

test('Portal explicitly uploads a selected binary to only its native target and retains the source', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-native-file-receipt-'));
  try {
    const stdout = await testNode(new URL('./native-file-receipt.mjs', import.meta.url), root);
    const report = JSON.parse(stdout.trim().split('\n').at(-1)!);
    expect(report).toMatchObject({
      nativeVersion: '0.2.2-rc.1', branch: 'portal-selected-file-native-receipt', transport: 'in-process-gxdePortalSend',
      beforeStage: { nativeCopy: false, requests: { httpRequests: 0, httpBinaryUploads: 0, httpEncodedUploads: 0, httpPrompts: 0, modelRequests: 0 } },
      file: { bound: true }, source: { retained: true, bytesRetained: true, chosenFileRetained: true },
      receiptBinding: { bound: true, evidence: 'native-user/message-file-reference', callerReceiptObserved: false },
      prompt: { status: 'admitted', turnEnd: 'completed' },
      receiver: { requests: 1, tools: 0, images: 0, submittedUserMessages: 1, projection: 'fileHandleText',
        exactlyNativeText: true, sentinelAbsent: true, base64Absent: true },
      totalDelta: { requests: { httpRequests: 0, httpBinaryUploads: 0, httpEncodedUploads: 0, httpPrompts: 0,
        modelRequests: 1, targetModelRequests: 1, otherModelRequests: 0 }, otherStateUnchanged: true,
        nativeCopy: { before: false, after: true, delta: 1 } },
    });
    for (const phase of ['stageDelta', 'prepareDelta', 'discardDelta']) expect(report[phase]).toMatchObject({
      targetStateUnchanged: true, otherStateUnchanged: true, nativeCopy: { before: false, after: false, delta: 0 },
      requests: { httpRequests: 0, httpBinaryUploads: 0, httpEncodedUploads: 0, httpPrompts: 0,
        modelRequests: 0, targetModelRequests: 0, otherModelRequests: 0 },
    });
    expect(report.prompt.sourceRpcId).toBe(report.prompt.requestId);
    expect(report.receiver.sessionId).toBe(report.targetSessionId);
    expect(report.receiver.sessionId).not.toBe(report.otherSessionId);
    if (process.env.GXDE_F018_EVIDENCE_DIR) {
      const directory = process.env.GXDE_F018_EVIDENCE_DIR;
      await mkdir(directory, { recursive: true, mode: 0o700 });
      await writeFile(join(directory, 'native-receipt.json'), JSON.stringify(report, null, 2) + '\n', { mode: 0o600 });
    }
  } finally { await rm(root, { recursive: true, force: true }); }
}, 25000);
