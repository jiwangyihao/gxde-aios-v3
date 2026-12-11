import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { readFile, stat, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { checkView } from '@dsh-go/plugin-kit/check';
import { contextHome } from '../../../test/context-host.mjs';
import { openFileTurns } from '../../../test/file-tool-turns.mjs';

const root = await contextHome();
const git = '/usr/bin/git';
await promisify(execFile)(git, ['init', '-q'], { cwd: root.workspace, timeout: 3000 });
const path = 'note.txt', file = join(root.workspace, path);
const internal = join(root.workspace, 'unselected.txt'), external = join(root.home, 'outside-receipt.txt');
const before = '前一版\r\n保持末尾字节', after = '下一版\n保持末尾字节\n';
const internalText = 'Unselected workspace effect.\n', externalText = 'Separate local receipt.\n';
for (const [target, content] of [[file, before], [internal, 'Unselected baseline.\n']]) {
  await writeFile(target, content, { mode: 0o600, flag: 'wx' });
}
const host = await openFileTurns(root, {
  patches: [{ id: 'workspace-changes', disabled: false }, { insert: [{ id: 'dsh-go-bridge', name: import.meta.resolve('dsh-go-bridge') }] }],
  allowChild(operation, program, args) {
    if (operation === 'spawn' && program === git) return true;
    return operation === 'spawnSync' && ['systemd-run', 'systemctl'].includes(program) && args[0] === '--user';
  },
});
try {
  const { ctx } = host;
  assert.ok(ctx.workspaceChanges);
  const session = await host.create('F145 local file restore');
  const { sessionId: other } = await host.rpc('session/create', {
    request: { workspaceId: host.workspaceId, agentPreset: 'standard' },
  });
  assert.notEqual(other, session.id);
  assert.equal(ctx.sessions.get(other).header.cwd, root.workspace);
  await host.turn(session, 'observe file before replacing it', 'read', { file_path: path });
  const off = ctx.on('fs/observed', (target, observation, actor) => {
    if (actor?.agent?.id === session.id && actor.name === 'write' && observation.kind === 'present' && ctx.fs.processPath(target) === file) {
      writeFileSync(internal, internalText);
    }
  });
  const write = await host.turn(session, 'replace the selected file', 'write', { file_path: path, content: after }).finally(off);
  assert.equal(write.execution.isError, false);
  assert.equal(await readFile(file, 'utf8'), after);
  await writeFile(external, externalText, { mode: 0o600, flag: 'wx' });
  const fileStats = await Promise.all([internal, external].map(target => stat(target, { bigint: true })));
  const sequence = (await host.events(session.id)).findLast(event => event.type === 'workspace/changes').seq;
  const summary = ctx.workspaceChanges.summary(session.id, sequence);
  assert.equal(summary.total, 2);
  assert.deepEqual(summary.files.map(item => item.path), [path, 'unselected.txt']);
  assert.equal(await readFile(internal, 'utf8'), internalText);
  assert.notEqual(summary.snapshot.before, summary.snapshot.after);

  const login = new URL(ctx.connection.authenticatedUrl(ctx.webApp.getAdvertisedUrl()));
  const response = await fetch(login, { redirect: 'manual' });
  const cookie = response.headers.getSetCookie().find(value => value.startsWith('dsh-auth-'))?.split(';')[0];
  await response.body?.cancel();
  assert.ok(cookie);
  const pkg = 'gxde-plugin-workspace', id = 'file-checkpoint';
  const caps = 'v=1&app=0.10.0&locale=zh-CN&surfaces=panels,session.tab&components=text,stack,actions';
  async function view(sid) {
    const result = await fetch(new URL(`/dsh-go/v1/views/${pkg}/${id}?${caps}&sessionId=${sid}`, login.origin), { headers: { cookie } });
    assert.equal(result.status, 200);
    const doc = await result.json();
    const checked = checkView(doc.view, { budget: 'panel', data: doc.data });
    assert.ok(checked.ok && !checked.fatal && !checked.placeholders, JSON.stringify(checked));
    return doc.view;
  }
  async function invoke(sid, value, anonymous = false) {
    const response = await fetch(new URL('/dsh-go/v1/invoke', login.origin), {
      method: 'POST', headers: { 'content-type': 'application/json', ...(!anonymous && { cookie }) },
      body: JSON.stringify({ v: 1, pkg, id, surface: 'panel', scope: { sessionId: sid }, action: 'restore-file', value }),
    });
    if (anonymous) {
      assert.equal(response.status, 401);
      await response.body?.cancel();
      return { status: response.status };
    }
    assert.equal(response.status, 200);
    const reply = await response.json();
    assert.deepEqual(reply.issues, []);
    return reply.effects.find(item => item.type === 'toast').text;
  }

  const selected = await view(session.id);
  assert.equal(selected.type, 'stack');
  const labels = selected.children.filter(item => item.type === 'text').map(item => item.text);
  assert.ok(labels.includes(`文件 ${JSON.stringify(path)}`), JSON.stringify(selected));
  assert.ok(labels.includes(`当前内容 ${JSON.stringify(after)}`));
  assert.ok(labels.includes(`恢复为 ${JSON.stringify(before)}`));
  assert.ok(labels.some(label => label.includes('工作区外的效果') && label.includes('会话历史')));
  const button = selected.children.find(item => item.type === 'actions').items[0].action;
  assert.deepEqual(button, { id: 'restore-file', args: { seq: sequence, index: 0 } });
  const anonymous = await invoke(session.id, button.args, true);
  const forged = await invoke(session.id, { ...button.args, unexpected: true });
  assert.match(forged, /请选择/);
  const wrongSession = await invoke(other, button.args);
  assert.match(wrongSession, /无法恢复/);
  assert.equal(await readFile(file, 'utf8'), after);
  async function permit(mode) {
    const { result } = await host.rpc('commands/execute', {
      agentId: session.id, line: '/permission ' + mode, submittedAttachments: [],
    });
    assert.equal(result.text, 'preset ' + mode);
  }
  await permit('read-only');
  const readonly = await invoke(session.id, button.args);
  assert.match(readonly, /权限不允许/);
  assert.equal(await readFile(file, 'utf8'), after);
  assert.ok(!(await view(session.id)).children.some(item => item.type === 'actions'));
  await permit('workspace-write');

  const restored = await invoke(session.id, button.args);
  assert.equal(restored, '已恢复所选文件的内容。');
  assert.deepEqual(await readFile(file), Buffer.from(before));
  const restoredView = await view(session.id);
  assert.ok(restoredView.children.some(item => item.text === '已恢复文件 "note.txt"'));
  assert.ok(!restoredView.children.some(item => item.type === 'actions'));
  const restoredVersion = await stat(file, { bigint: true });
  assert.equal(await invoke(session.id, button.args), restored);
  assert.equal((await stat(file, { bigint: true })).ino, restoredVersion.ino);
  const later = after + 'A separate later edit.\n';
  await writeFile(file, later, { mode: 0o600 });
  const stale = await invoke(session.id, button.args);
  assert.match(stale, /保留较新的内容/);
  assert.equal(await readFile(file, 'utf8'), later);

  const untracked = 'new-file.txt';
  const added = await host.turn(session, 'create one new file', 'write', { file_path: untracked, content: 'New file.\n' });
  assert.equal(added.execution.isError, false);
  const unsupported = await view(session.id);
  assert.match(JSON.stringify(unsupported), /缺少完整/);
  assert.ok(!unsupported.children.some(item => item.type === 'actions'));
  assert.equal(await readFile(join(root.workspace, untracked), 'utf8'), 'New file.\n');

  const retained = await Promise.all([internal, external].map(async (target, index) => {
    const afterStat = await stat(target, { bigint: true });
    assert.equal(afterStat.ino, fileStats[index].ino);
    assert.equal(afterStat.mtimeNs, fileStats[index].mtimeNs);
    return await readFile(target, 'utf8');
  }));
  assert.deepEqual(retained, [internalText, externalText]);
  assert.equal(host.network.blocked, 0);
  console.log('GXDE_F145_CHECKPOINT ' + JSON.stringify({ summary, selected, restored, stale, unsupported, anonymous, forged,
    sameWorkspaceSession: { refusal: wrongSession, cwdMatches: ctx.sessions.get(other).header.cwd === root.workspace },
    readonly, byteAccurate: true, retained, network: host.network.blocked }));
} finally {
  await host.close();
}
