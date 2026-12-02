// Dedicated pinned-Node process: Portal selection -> native receipt -> real local model receiver.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { readFile, realpath, stat, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { isAbsolute, join, relative, resolve, sep } from 'node:path';
import { isDeepStrictEqual } from 'node:util';
import { startPortalHost } from '../../../test/portal-host.mjs';

const require = createRequire(import.meta.url);
const nativeVersion = require('@deepseek-ai/dsh/package.json').version;
assert.equal(nativeVersion, '0.2.2-rc.1');
assert.equal(process.versions.node, require('node/package.json').version);
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const sentinel = `GXDE_NATIVE_BINARY_${randomUUID()}`;
const payload = Buffer.concat([Buffer.from(`Benign generated attachment: ${sentinel}\n`),
  Buffer.from([0, 128, 255, 10]), Buffer.from('This fixture is not inline prompt text.\n')]);
const name = 'benign-native-receipt.bin';
const source = resolve(name), root = resolve('native-receipt-host');
await writeFile(source, payload, { flag: 'wx', mode: 0o600 });
const typedText = 'Acknowledge the attached file handle only; do not open or describe its contents.\n';
const { ctx, ready, close } = await startPortalHost(root);
let report;
try {
  const sessions = ctx.get('sessionController'), portal = ctx.get('gxdePortal'), sender = ctx.get('gxdePortalSend');
  const attachments = ctx.get('attachments'), llm = ctx.get('llm');
  assert.ok(sessions && portal && sender && attachments && llm);
  const targetSessionId = ready.targetSessionId, otherSessionId = ready.otherSessionId;
  assert.notEqual(targetSessionId, otherSessionId);
  const scope = { hostId: ready.hostId, workspaceId: null, sessionId: null };
  const target = { hostId: ready.hostId, workspaceId: ready.workspaceId, sessionId: targetSessionId };
  const expectedFile = { attachmentId: `sha256:${sha256(payload)}`, bytes: payload.length, name };
  const insideRoot = path => { const suffix = relative(root, path); return suffix !== '' && suffix !== '..' && !suffix.startsWith(`..${sep}`) && !isAbsolute(suffix); };
  const nativePath = attachments.fileHostPath(expectedFile);
  assert.ok(typeof nativePath === 'string' && insideRoot(nativePath), 'Native storage must belong to this disposable host');
  const nativeCopyPresent = async () => {
    try { return (await stat(nativePath)).isFile(); }
    catch (error) { if (error.code === 'ENOENT') return false; throw error; }
  };
  const signal = () => AbortSignal.timeout(7000);
  const lines = async name => (await readFile(join(root, name), 'utf8')).split('\n').filter(Boolean).map(line => JSON.parse(line));
  const counts = async () => {
    const [wire, received] = await Promise.all([lines('wire.jsonl'), lines('receive.jsonl')]);
    const requests = wire.filter(row => row.phase === 'request');
    const posts = path => requests.filter(row => row.method === 'POST' && row.path === path).length;
    return { httpRequests: requests.length, httpBinaryUploads: posts('/api/session/uploadFileBinary'),
      httpEncodedUploads: posts('/api/fileUploads/upload'), httpPrompts: posts('/api/session/prompt'),
      modelRequests: received.length, targetModelRequests: received.filter(row => row.sessionId === targetSessionId).length,
      otherModelRequests: received.filter(row => row.sessionId === otherSessionId).length };
  };
  const snapshot = async () => {
    const [target, other, requests, nativeCopy] = await Promise.all([
      sessions.state({ sessionId: targetSessionId }, signal()),
      sessions.state({ sessionId: otherSessionId }, signal()), counts(), nativeCopyPresent(),
    ]);
    return { target, other, requests, nativeCopy };
  };
  const change = (before, after) => ({
    requests: Object.fromEntries(Object.entries(after.requests).map(([key, count]) => [key, count - before.requests[key]])),
    targetCursor: { before: before.target.cursor, after: after.target.cursor, delta: after.target.cursor - before.target.cursor },
    otherCursor: { before: before.other.cursor, after: after.other.cursor, delta: after.other.cursor - before.other.cursor },
    nativeCopy: { before: before.nativeCopy, after: after.nativeCopy, delta: Number(after.nativeCopy) - Number(before.nativeCopy) },
    targetStateUnchanged: isDeepStrictEqual(before.target, after.target),
    otherStateUnchanged: isDeepStrictEqual(before.other, after.other),
  });
  const zero = { httpRequests: 0, httpBinaryUploads: 0, httpEncodedUploads: 0, httpPrompts: 0,
    modelRequests: 0, targetModelRequests: 0, otherModelRequests: 0 };
  const assertChange = (before, after, expected, unchanged = true) => {
    const measured = change(before, after);
    assert.deepEqual(measured.requests, { ...zero, ...expected });
    assert.equal(measured.otherStateUnchanged, true, 'The other session changed');
    if (unchanged) {
      assert.equal(measured.targetStateUnchanged, true, 'A non-admitted selection changed the target session');
      assert.equal(measured.nativeCopy.delta, 0, 'Staging, preparing, or discarding must not store native bytes');
    }
    return measured;
  };

  const beforeStage = await snapshot();
  assert.deepEqual(beforeStage.requests, zero, 'A fresh host must not upload, prompt, or call a model');
  assert.equal(beforeStage.nativeCopy, false);
  // Only this explicit generated-file choice authorizes acquisition; typed strings never do.
  const staged = await portal.stageFile(scope, { path: source }, portal.snapshot(scope).revision, signal());
  assert.equal(staged.item.kind, 'file');
  assert.deepEqual(staged.item.blob, { sha256: sha256(payload), byteLength: payload.length });
  assert.deepEqual(portal.readBytes(scope, staged.item.id), payload);
  const sourceSnapshot = portal.snapshot(scope);
  const selection = { expectedRevision: sourceSnapshot.revision, itemIds: [staged.item.id],
    uploadFileIds: [staged.item.id], text: typedText };
  const afterStage = await snapshot();
  const stageDelta = assertChange(beforeStage, afterStage, {});

  const discarded = sender.prepare(scope, target, selection);
  const afterPrepare = await snapshot();
  const prepareDelta = assertChange(afterStage, afterPrepare, {});
  assert.equal(discarded.discard(), true);
  await assert.rejects(discarded.send(signal()), { code: 'closed' });
  const afterDiscard = await snapshot();
  const discardDelta = assertChange(afterPrepare, afterDiscard, {});

  assert.ok(isDeepStrictEqual(portal.snapshot(scope), sourceSnapshot), 'Preparing or discarding a draft must retain its Portal source');

  const chosenTarget = { ...target };
  const draft = sender.prepare(scope, chosenTarget, selection);
  chosenTarget.sessionId = otherSessionId;
  assert.deepEqual(draft.target, target, 'Changing the current target must not retarget a prepared send');
  const beforeSend = await snapshot();
  assertChange(afterDiscard, beforeSend, {});
  assert.equal(beforeSend.nativeCopy, false);
  const admitted = await draft.send(signal());
  assert.deepEqual(admitted, { status: 'admitted', target, requestId: draft.requestId });
  const settled = await sessions.wait({ sessionId: targetSessionId, timeoutMs: 6000 }, signal());
  assert.equal(settled.reason, 'idle');
  const page = await sessions.events({ address: { kind: 'session', sessionId: targetSessionId }, maxMessages: 100 }, signal());
  const events = page.records.map(record => record.event);
  const users = events.filter(event => event.type === 'user/message');
  const submittedUsers = users.filter(event => event.data.source?.rpcId === draft.requestId);
  assert.equal(submittedUsers.length, 1, 'Exactly one committed user message must belong to this Portal send');
  const user = submittedUsers[0];
  assert.equal(user.data.source.kind, 'user');
  assert.equal(user.data.source.rpcId, draft.requestId, 'The durable native message must bind to this Portal send');
  assert.deepEqual(user.data.content, [{ type: 'text', text: typedText }, { type: 'file', attachment: expectedFile }]);
  const storedRef = user.data.content[1].attachment;
  const start = events.slice(0, events.indexOf(user)).findLast(event => event.type === 'turn/start');
  assert.ok(start);
  const end = events.slice(events.indexOf(user) + 1).find(event => event.type === 'turn/end' && event.data.turn === start.data.turn);
  assert.equal(end?.data.reason.kind, 'completed');
  assert.ok(JSON.stringify(settled.output.records).includes(ready.reply), 'The actual receiver reply must be committed');

  // Observe the native saved copy only after checking that its path belongs to this disposable host.
  const hostPath = attachments.fileHostPath(storedRef);
  assert.ok(typeof hostPath === 'string' && insideRoot(hostPath), 'Stored bytes must remain inside the generated sandbox');
  assert.ok(insideRoot(await realpath(hostPath)), 'Stored bytes must not escape through a symlink');
  const savedStat = await stat(hostPath);
  assert.equal(savedStat.isFile(), true);
  assert.equal(savedStat.size, payload.length);
  assert.equal(savedStat.mode & 0o222, 0, 'Native file advice must truthfully describe a read-only copy');
  const savedDigest = createHash('sha256');
  let savedBytes = 0;
  for await (const chunk of attachments.readFileStream(storedRef, signal())) { savedDigest.update(chunk); savedBytes += chunk.byteLength; }
  assert.equal(savedBytes, payload.length);
  assert.equal(savedDigest.digest('hex'), sha256(payload));

  assert.equal(typeof llm.fileRequestText, 'function', 'Pinned DSH must expose its exact native file projection');
  const handleText = llm.fileRequestText(storedRef);
  const mappedPath = ctx.get('fs')?.processPathFromHostPath(hostPath);
  const { fileHandleText } = await import('@deepseek-ai/dsh-llm');
  assert.ok(handleText === fileHandleText(storedRef, mappedPath), 'Native projection must use the actual attachment/filesystem mapping');
  assert.ok(handleText.includes(name) && handleText.includes(`${savedBytes} bytes`) && handleText.includes(`sha256:${sha256(payload).slice(0, 8)}`));
  const readablePath = mappedPath !== undefined;
  if (readablePath) {
    assert.ok(handleText.includes('verbatim read-only copy saved at'));
    assert.ok(handleText.includes('Read that path with your file tools'));
    assert.ok(handleText.includes('copy it to a writable location before modifying it'));
    assert.ok(!handleText.includes('cannot access a readable path'));
  } else {
    assert.ok(handleText.includes('cannot access a readable path'));
    assert.ok(handleText.includes('Report that limitation') && handleText.includes('do not claim to have read it'));
    assert.ok(!handleText.includes('copy saved at'));
  }

  const received = await lines('receive.jsonl');
  assert.equal(received.length, 1);
  const row = received[0];
  assert.equal(row.status, 'accepted');
  assert.equal(row.sessionId, targetSessionId);
  assert.equal(row.route, 'target');
  assert.equal(row.model, ready.models.target.model);
  assert.equal(row.toolCount, 0);
  assert.equal(row.userMessageCount, users.length);
  assert.equal(row.images.length, 0);
  assert.equal(row.content.length, users.length);
  assert.ok(row.content.every(part => part.type === 'text'));
  // Native context can also contribute committed user messages. Account for all of them,
  // while checking the selected file's exact request-correlated occurrence independently.
  // Stock pi-ai concatenates each text-only message's parts without adding a separator.
  const projectedUsers = users.map(event => event.data.content.map(part => {
    if (part.type === 'text') return part.text;
    assert.equal(event, user, 'Only the selected user message may carry a file');
    assert.equal(part.type, 'file');
    assert.deepEqual(part.attachment, storedRef);
    return llm.fileRequestText(part.attachment);
  }).join(''));
  const exactlyNativeText = isDeepStrictEqual(row.texts, projectedUsers)
    && row.texts.filter(text => text === typedText + handleText).length === 1;
  assert.equal(exactlyNativeText, true, 'Receiver must match committed native text, with only the native handle for this file and no fabricated body');
  const sentinelAbsent = !row.texts.some(text => text.includes(sentinel) || text.includes('\0'));
  const base64Absent = !row.texts.some(text => text.includes(payload.toString('base64')) || text.includes(Buffer.from(sentinel).toString('base64')));
  assert.equal(sentinelAbsent, true);
  assert.equal(base64Absent, true);
  if (row.attribution.source === 'primed-native-route-model') assert.equal(row.attribution.provider, ready.models.target.provider);
  else assert.equal(row.attribution.source, 'native-session-header');
  const nativeEvents = await lines('native-events.jsonl');
  const prepared = nativeEvents.filter(event => event.kind === 'model-prepared');
  assert.equal(prepared.length, 1);
  assert.equal(prepared[0].sessionId, targetSessionId);
  assert.equal(prepared[0].provider, ready.models.target.provider);
  assert.equal(prepared[0].model, row.model);
  assert.ok(nativeEvents.some(event => event.kind === 'session-event' && event.sessionId === targetSessionId && event.type === 'user/message' && event.seq === user.seq));
  const fileBound = user.data.source.rpcId === admitted.requestId && isDeepStrictEqual(storedRef, expectedFile);
  assert.equal(fileBound, true, 'The native file reference must bind to this Portal send and its target');
  const afterSend = await snapshot();
  const sendDelta = assertChange(beforeSend, afterSend, { modelRequests: 1, targetModelRequests: 1 }, false);
  assert.deepEqual(sendDelta.nativeCopy, { before: false, after: true, delta: 1 });
  assert.ok(sendDelta.targetCursor.delta > 0);
  assert.equal(afterSend.target.running, false);
  assert.ok(isDeepStrictEqual(beforeStage.other, afterSend.other), 'The other session must remain entirely untouched');
  const retainedSource = portal.snapshot(scope);
  const sourceRetained = isDeepStrictEqual(retainedSource, sourceSnapshot);
  const sourceBytesRetained = portal.readBytes(scope, staged.item.id).equals(payload);
  const chosenFileRetained = (await readFile(source)).equals(payload);
  assert.equal(sourceRetained, true, 'Sending is a copy, not consumption of the Portal source');
  assert.equal(sourceBytesRetained, true);
  assert.equal(chosenFileRetained, true);
  const totalDelta = assertChange(beforeStage, afterSend, { modelRequests: 1, targetModelRequests: 1 }, false);

  // Allow-list observations only: no raw receipt, auth value, file contents, or filesystem path in evidence.
  report = { nativeVersion, nodeVersion: process.versions.node, branch: 'portal-selected-file-native-receipt',
    transport: 'in-process-gxdePortalSend', targetSessionId, otherSessionId,
    beforeStage: { requests: beforeStage.requests, nativeCopy: beforeStage.nativeCopy,
      targetCursor: beforeStage.target.cursor, otherCursor: beforeStage.other.cursor },
    source: { scope, itemId: staged.item.id, revisionBefore: sourceSnapshot.revision, revisionAfter: retainedSource.revision,
      retained: sourceRetained, bytesRetained: sourceBytesRetained, chosenFileRetained },
    file: { name: storedRef.name, bytes: storedRef.bytes, sha256: storedRef.attachmentId.slice(7), savedBytes, bound: fileBound },
    receiptBinding: { bound: fileBound, evidence: 'native-user/message-file-reference', callerReceiptObserved: Object.hasOwn(admitted, 'receiptId') },
    stageDelta, prepareDelta, discardDelta,
    prompt: { status: admitted.status, sessionId: admitted.target.sessionId, requestId: admitted.requestId,
      sourceRpcId: user.data.source.rpcId, userMessageSeq: user.seq, turnEnd: end.data.reason.kind, delta: sendDelta },
    receiver: { sessionId: row.sessionId, model: row.model, route: row.route, attribution: row.attribution,
      requests: received.length, tools: row.toolCount, images: row.images.length, userMessages: row.userMessageCount,
      submittedUserMessages: submittedUsers.length,
      projection: 'fileHandleText', comparison: 'ctx.llm.fileRequestText(storedRef)',
      branch: readablePath ? 'read-only-saved-path' : 'unavailable-path-advice', readablePath,
      savedCopyReadOnly: (savedStat.mode & 0o222) === 0, exactlyNativeText, sentinelAbsent, base64Absent }, totalDelta };
  const serialized = JSON.stringify(report);
  for (const privateValue of [ready.launchUrl, ...new URL(ready.launchUrl).searchParams.values(),
    root, source, hostPath, mappedPath, sentinel, payload.toString('base64')]) {
    if (privateValue) assert.ok(!serialized.includes(privateValue), 'Evidence must contain only sanitized observations');
  }
} finally { await close(); }
console.log(JSON.stringify(report));
