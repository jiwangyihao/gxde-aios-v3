import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';

function bytes(value) {
  const buffer = Buffer.isBuffer(value) ? value : Buffer.from(value, 'utf8');
  return {
    utf8: buffer.toString('utf8'),
    base64: buffer.toString('base64'),
    sha256: createHash('sha256').update(buffer).digest('hex'),
    byteLength: buffer.length,
  };
}

async function exactFile(path, expected) {
  const actual = await readFile(path);
  assert.deepEqual(actual, Buffer.from(expected, 'utf8'), `Unexpected complete file bytes: ${path}`);
  return bytes(actual);
}

function rawText(receipt) {
  const content = receipt.result.data.message.content;
  assert.equal(content.length, 1);
  assert.equal(content[0].type, 'text');
  assert.equal(typeof content[0].text, 'string');
  assert.ok(content[0].text.length > 0);
  return content[0].text;
}

function presentVersion(receipt, path) {
  assert.equal(receipt.execution.isError, false);
  assert.equal(receipt.observations.length, 1);
  const observation = receipt.observations[0];
  assert.equal(observation.path, path);
  assert.equal(observation.kind, 'present');
  assert.notEqual(observation.version, undefined);
  assert.notEqual(observation.version, null);
  return observation.version;
}

function assertRead(receipt, path, expected) {
  const lines = expected.split('\n');
  if (lines.at(-1) === '') lines.pop();
  assert.deepEqual(receipt.execution.value, {
    path, offset: 1,
    lines: lines.map((text, index) => ({ number: index + 1, text })),
    totalLines: lines.length,
  });
  return presentVersion(receipt, path);
}

function assertMutation(receipt, path, before, after, operation) {
  assert.deepEqual(receipt.execution.value, {
    path, ...(operation ? { operation } : {}), before, after,
  });
  assert.equal(receipt.execution.error, undefined);
  if (operation) {
    assert.equal(rawText(receipt), `<path>${path}</path>\n<type>file</type>\n<content>\n${operation === 'create' ? 'Created' : 'Updated'} file\n</content>`);
  } else {
    assert.equal(rawText(receipt), `The file ${path} has been updated successfully.`);
  }
  if (before !== null) assert.ok(receipt.execution.meta.diffs.length > 0);
  return presentVersion(receipt, path);
}

function assertFailure(receipt, code, reason) {
  const { execution, result } = receipt;
  assert.equal(execution.isError, true);
  assert.equal(result.data.message.isError, true);
  assert.equal(execution.error.info.code, code);
  assert.equal(result.data.error.code, code);
  assert.match(execution.error.message, reason);
  assert.deepEqual(execution.content, [{ type: 'text', text: `Error: ${execution.error.message}` }]);
  assert.equal(execution.value, undefined);
  assert.equal(execution.meta?.diffs, undefined);
  assert.equal(result.data.meta?.diffs, undefined);
  assert.doesNotMatch(rawText(receipt), /Created file|Updated file|updated successfully|successfully replaced|^@@/m);
  assert.deepEqual(receipt.observations, [], 'A rejected mutation must not publish a successful filesystem observation');
}

export async function verifyWrites(env) {
  const { ctx, rpc, root, workspaceId, create, turn, events, mark } = env;
  const workspace = resolve(root.workspace);
  const nonce = randomUUID();
  const path = join(workspace, `f098-writes-${nonce}.txt`);
  const deniedPath = join(workspace, `f098-writes-${nonce}-denied.txt`);
  const sessions = [];

  async function session(label) {
    const title = `F098 ${label} ${nonce}`;
    const created = await create(title);
    assert.equal(created.title, title);
    assert.ok(!sessions.some(other => other.id === created.id || other.title === created.title));
    assert.equal(ctx.sessions.get(created.id).header.cwd, workspace);
    sessions.push(created);
    return created;
  }

  async function call(owner, label, name, args, gate) {
    assert.ok(args.file_path === path || args.file_path === deniedPath, 'Only the two owned workspace files may be used');
    mark(`f098-writes-${label}`);
    const receipt = await turn(owner, label, name, args, gate);
    const { call: started, result, execution, modelMessage } = receipt;
    assert.equal(receipt.sessionId, owner.id);
    assert.equal(started.type, 'tool/call');
    assert.equal(started.data.name, name);
    assert.deepEqual(JSON.parse(started.data.arguments), args);
    assert.equal(result.type, 'tool/result');
    const message = result.data.message;
    assert.equal(message.role, 'tool');
    assert.equal(message.toolCallId, started.data.callId);
    assert.equal(message.isError, execution.isError);
    assert.deepEqual(message.content, execution.content);
    assert.deepEqual(result.data.error, execution.error?.info);
    assert.deepEqual(result.data.meta, execution.meta);
    assert.equal(modelMessage.toolCallId, message.toolCallId);
    assert.equal(modelMessage.isError, message.isError);
    assert.deepEqual(modelMessage.content, message.content);
    rawText(receipt);
    return receipt;
  }

  const editor = await session('sequential writes');
  const initial = 'F098 café — 初稿\nleft = zéro\nright = 原始\n\nfin = préservé\n';
  const replacement = 'F098 café — 版本二\nleft = un\nright = 第二\n\nfin = préservé\n';
  const editedLeft = replacement.replace('left = un\n', 'left = deux\n');
  const basis = editedLeft.replace('right = 第二\n', 'right = troisième\n');
  const creation = await call(editor, 'create', 'write', { file_path: path, content: initial });
  const createdVersion = assertMutation(creation, path, null, initial, 'create');
  const createdBytes = await exactFile(path, initial);
  const changes = [
    { label: 'whole-file-update', tool: 'write', before: initial, after: replacement,
      args: { file_path: path, content: replacement }, operation: 'update' },
    { label: 'sequential-left-edit', tool: 'edit', before: replacement, after: editedLeft,
      args: { file_path: path, old_string: 'left = un\n', new_string: 'left = deux\n' } },
    { label: 'sequential-right-edit', tool: 'edit', before: editedLeft, after: basis,
      args: { file_path: path, old_string: 'right = 第二\n', new_string: 'right = troisième\n' } },
  ];
  const sequential = [];
  let previousVersion = createdVersion;
  for (const change of changes) {
    const read = await call(editor, `read-before-${change.label}`, 'read', { file_path: path });
    const readVersion = assertRead(read, path, change.before);
    assert.deepEqual(readVersion, previousVersion);
    const before = await exactFile(path, change.before);
    const mutation = await call(editor, change.label, change.tool, change.args);
    const writtenVersion = assertMutation(mutation, path, change.before, change.after, change.operation);
    assert.notDeepEqual(writtenVersion, readVersion);
    const after = await exactFile(path, change.after);
    sequential.push({ label: change.label, read, mutation, readVersion, writtenVersion, before, after });
    previousVersion = writtenVersion;
  }
  const basisRead = await call(editor, 'read-current-race-basis', 'read', { file_path: path });
  const basisVersion = assertRead(basisRead, path, basis);
  assert.deepEqual(basisVersion, previousVersion);
  const basisBytes = await exactFile(path, basis);

  const contenders = [await session('left contender'), await session('right contender')];
  const contenderReads = await Promise.all(contenders.map((owner, index) =>
    call(owner, `read-contender-${index + 1}`, 'read', { file_path: path })));
  for (const read of contenderReads) assert.deepEqual(assertRead(read, path, basis), basisVersion);
  assert.deepEqual(contenderReads[0].execution.value, contenderReads[1].execution.value);
  const edits = [
    { file_path: path, old_string: 'left = deux\n', new_string: 'left = 東京\n' },
    { file_path: path, old_string: 'right = troisième\n', new_string: 'right = quatrième\n' },
  ];
  const expectedOutcomes = edits.map(edit => {
    assert.equal(basis.split(edit.old_string).length - 1, 1);
    return basis.replace(edit.old_string, edit.new_string);
  });
  for (let index = 0; index < edits.length; index++) {
    assert.equal(expectedOutcomes[index].split(edits[1 - index].old_string).length - 1, 1,
      'Either edit must leave the other edit independently matchable');
  }

  // The rendezvous is solely in the two model requests, never in tool handlers.
  const barrierTimeoutMs = 8000;
  const control = new AbortController();
  const arrivals = [];
  let release;
  const arrived = new Promise(resolve => { release = resolve; });
  const expired = new Promise((_, reject) => {
    control.signal.addEventListener('abort', () => reject(control.signal.reason), { once: true });
  });
  const timer = setTimeout(() => control.abort(new Error('F098 concurrent edits exceeded their rendezvous deadline')), barrierTimeoutMs);
  async function gate(owner) {
    control.signal.throwIfAborted();
    assert.ok(!arrivals.includes(owner.id), 'Each contender must arrive exactly once');
    arrivals.push(owner.id);
    if (arrivals.length === contenders.length) release();
    await Promise.race([arrived, expired]);
    control.signal.throwIfAborted();
  }
  let attempts;
  try {
    const settled = await Promise.race([
      Promise.allSettled(contenders.map((owner, index) =>
        call(owner, `concurrent-edit-${index + 1}`, 'edit', edits[index], () => gate(owner)))),
      expired,
    ]);
    for (const row of settled) assert.equal(row.status, 'fulfilled', row.reason?.stack);
    attempts = settled.map(row => row.value);
  } finally {
    clearTimeout(timer);
  }
  assert.equal(arrivals.length, 2);
  assert.equal(attempts.filter(receipt => receipt.execution.isError === false).length, 1);
  assert.equal(attempts.filter(receipt => receipt.execution.isError === true).length, 1);
  const winnerIndex = attempts.findIndex(receipt => receipt.execution.isError === false);
  const loserIndex = 1 - winnerIndex;
  const winner = attempts[winnerIndex], loser = attempts[loserIndex];
  const winningText = expectedOutcomes[winnerIndex];
  const winningVersion = assertMutation(winner, path, basis, winningText);
  assert.notDeepEqual(winningVersion, basisVersion);
  assertFailure(loser, 'FS_STALE_VERSION', /file changed since it was read — re-read the file, then retry/);
  assert.ok(loser.execution.error.message.includes(path));
  const raceBytes = await exactFile(path, winningText);
  assert.equal(raceBytes.utf8.split(edits[loserIndex].old_string).length - 1, 1);
  assert.ok(!raceBytes.utf8.includes(edits[loserIndex].new_string));

  // The original editor is a third session with the same now-stale read basis.
  const staleContent = basis.replace('F098 café — 版本二', 'F098 stale whole-file replacement — 不可用');
  const staleBefore = await exactFile(path, winningText);
  const staleWrite = await call(editor, 'stale-whole-file-write', 'write', { file_path: path, content: staleContent });
  assertFailure(staleWrite, 'FS_STALE_VERSION', /file changed since it was read — re-read the file, then retry/);
  assert.ok(staleWrite.execution.error.message.includes(path));
  const staleAfter = await exactFile(path, winningText);
  assert.deepEqual(staleAfter, staleBefore);

  const protectedText = 'F098 permission — privé\nkeep = café\n\n保留\n';
  const deniedContent = 'F098 forbidden replacement — refusé\nkeep = changed\n\n不应写入\n';
  const protectedCreate = await call(editor, 'create-permission-fixture', 'write', { file_path: deniedPath, content: protectedText });
  assertMutation(protectedCreate, deniedPath, null, protectedText, 'create');
  const protectedBytes = await exactFile(deniedPath, protectedText);
  const deniedSession = await session('read-only denied write');
  const deniedRead = await call(deniedSession, 'read-before-permission-denial', 'read', { file_path: deniedPath });
  assertRead(deniedRead, deniedPath, protectedText);

  async function permissions() {
    return Promise.all(sessions.map(async owner => {
      const projection = await rpc('session/projections', { request: { sessionId: owner.id } });
      return { sessionId: owner.id, currentValue: projection.values.permissions.currentValue };
    }));
  }
  mark('f098-writes-read-only-command');
  const permissionsBefore = await permissions();
  assert.notEqual(permissionsBefore.find(row => row.sessionId === deniedSession.id).currentValue, 'read-only');
  const permissionCommand = await rpc('commands/execute', {
    agentId: deniedSession.id, line: '/permission read-only', submittedAttachments: [],
  });
  assert.equal(permissionCommand.result.kind, 'success');
  assert.equal(permissionCommand.result.text, 'preset read-only');
  const permissionsAfter = await permissions();
  for (let index = 0; index < sessions.length; index++) {
    assert.equal(permissionsAfter[index].currentValue, sessions[index].id === deniedSession.id
      ? 'read-only' : permissionsBefore[index].currentValue, 'Permission changes must remain session-scoped');
  }
  const commandHistory = await events(deniedSession.id);
  const commandRun = commandHistory.find(event => event.type === 'command/run' && event.data.commandId === permissionCommand.commandId);
  const commandDone = commandHistory.find(event => event.type === 'command/done' && event.data.commandId === permissionCommand.commandId);
  assert.equal(commandRun.data.name, 'permission');
  assert.equal(commandDone.data.kind, 'success');
  assert.equal(commandDone.data.text, 'preset read-only');
  const permissionEvents = commandHistory.filter(event => event.seq > commandRun.seq && event.seq < commandDone.seq);
  assert.ok(permissionEvents.some(event => event.type === 'permission/preset' && event.data.preset === 'read-only'));
  assert.ok(permissionEvents.some(event => event.type === 'sandbox/mode' && event.data.mode === 'read-only'));

  const deniedBefore = await exactFile(deniedPath, protectedText);
  const denied = await call(deniedSession, 'read-only-write', 'write', { file_path: deniedPath, content: deniedContent });
  assertFailure(denied, 'FS_SANDBOX_DENIED', /\[sandbox: file access denied under read-only mode\]/);
  const deniedAfter = await exactFile(deniedPath, protectedText);
  assert.deepEqual(deniedAfter, deniedBefore);
  const afterAllCases = await exactFile(path, winningText);
  assert.deepEqual(afterAllCases, raceBytes);

  // Passive history reads only: these three sessions must retain their last tool cards.
  async function uiCase(kind, owner, receipt) {
    const history = await events(owner.id);
    const lastCall = history.filter(event => event.type === 'tool/call').at(-1);
    const lastResult = history.filter(event => event.type === 'tool/result').at(-1);
    assert.deepEqual(lastCall, receipt.call);
    assert.deepEqual(lastResult, receipt.result);
    assert.ok(['edit', 'write'].includes(lastCall.data.name));
    return {
      kind, sessionId: owner.id, title: owner.title, tool: lastCall.data.name,
      status: lastResult.data.message.isError ? 'error' : 'complete',
      callId: lastCall.data.callId, text: rawText(receipt),
    };
  }
  const uiCases = await Promise.all([
    uiCase('winner', contenders[winnerIndex], winner),
    uiCase('conflict', contenders[loserIndex], loser),
    uiCase('denied', deniedSession, denied),
  ]);

  return {
    workspaceId, workspace, sessions,
    sequential: { path, creation, createdVersion, createdBytes, changes: sequential, basisRead },
    race: {
      path, basis: basisBytes, basisVersion, barrier: { timeoutMs: barrierTimeoutMs, arrivals },
      contenders: contenders.map((owner, index) => ({
        session: owner, read: contenderReads[index], edit: attempts[index],
        expectedWinnerOnlyBytes: bytes(expectedOutcomes[index]),
      })),
      winnerSessionId: contenders[winnerIndex].id, conflictSessionId: contenders[loserIndex].id,
      winningVersion, finalBytes: raceBytes, afterAllCases,
    },
    staleWrite: { sessionId: editor.id, basisVersion, attemptedBytes: bytes(staleContent), receipt: staleWrite, before: staleBefore, after: staleAfter },
    denied: {
      path: deniedPath, session: deniedSession, creation: protectedCreate, createdBytes: protectedBytes,
      read: deniedRead, permission: { command: permissionCommand, commandRun, commandDone, events: permissionEvents,
        before: permissionsBefore, after: permissionsAfter },
      attemptedBytes: bytes(deniedContent), receipt: denied, before: deniedBefore, after: deniedAfter,
    },
    uiCases,
  };
}
