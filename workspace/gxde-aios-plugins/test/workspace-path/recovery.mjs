import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import { syncBuiltinESMExports } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const run = promisify(execFile);
const self = fileURLToPath(import.meta.url);
const codes = ['EACCES', 'EPERM', 'EIO', 'ESTALE', 'ENOENT', 'ENOTDIR'];
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const json = async path => JSON.parse(await fs.readFile(path, 'utf8'));

async function child(root, variant, phase, operation, code) {
  const { stdout, stderr } = await run(process.execPath,
    [self, '--phase', root, variant, phase, operation ?? '', code ?? ''], {
      cwd: root, timeout: 10000, env: {
        PATH: process.env.PATH, HOME: root, USERPROFILE: root, TMPDIR: root,
        DSH_HOME: join(root, 'dsh'), DSH_AGENTS_HOME: join(root, 'agents'),
        OTEL_SDK_DISABLED: 'true', CI: 'true',
        ...(process.env.SystemRoot ? { SystemRoot: process.env.SystemRoot } : {}),
      },
    });
  process.stdout.write(stdout);
  assert.equal(stderr, '');
  return JSON.parse(stdout.trim().split('\n').at(-1));
}

async function phase(root, variant, action, operation, code) {
  // Inject only OS observations of synthetic workspace paths. Registry, domain,
  // JSONL persistence, command handlers and feeds are the shipped implementations.
  let failure;
  let barrier;
  let observations = 0;
  const paths = new Set([join(root, 'main'), join(root, 'alias'), join(root, 'unknown')]);
  for (const name of ['realpath', 'stat']) {
    const native = fs[name];
    fs[name] = async function (path, ...args) {
      const current = failure;
      if (current?.operation === name && paths.has(String(path))) {
        observations++;
        if (barrier && !barrier.used) {
          barrier.used = true;
          barrier.entered.resolve();
          await barrier.release.promise;
        }
        throw Object.assign(new Error(`synthetic recoverable ${current.code}`), { code: current.code });
      }
      return native.call(this, path, ...args);
    };
  }
  syncBuiltinESMExports();
  const { Context } = await import('@deepseek-ai/cordis');
  const { default: Storage } = await import('@deepseek-ai/dsh-storage');
  const StorageJson = await import('@deepseek-ai/dsh-storage-json');
  const StorageDomain = await import('@deepseek-ai/dsh-storage-domain');
  const Persistence = await import('@deepseek-ai/dsh-session-persistence-jsonl');
  const { SESSION_FORMAT_VERSION, SessionId } = await import('@deepseek-ai/dsh-session');
  const entry = import.meta.resolve('@deepseek-ai/dsh-workspace');
  const { default: Registry, WorkspaceId, workspaceDomainSpec } = await import(
    variant === 'bundle' ? entry : new URL('types/index.js', entry));
  const controller = import.meta.resolve('@deepseek-ai/dsh-api-workspace-controller');
  const { WorkspaceCommands } = await import(new URL('types/commands.js', controller));
  const { WorkspaceFeed } = await import(new URL('types/feed.js', controller));
  const disk = join(root, 'domains', 'workspace.json');
  let host;
  async function open(mount = true) {
    const ctx = new Context();
    const writes = [];
    const fibers = [];
    ctx.on('domain/changed', change => {
      if (change.domain === 'workspace') writes.push(structuredClone(change));
    }, { global: true });
    async function use(plugin, config) {
      const fiber = ctx.plugin(plugin, config);
      fibers.push(fiber);
      await fiber;
    }
    host = { ctx, writes, async close() {
      for (const fiber of fibers.splice(0).reverse()) await fiber.dispose();
      await ctx.fiber.dispose();
    } };
    await use(Storage);
    await use(StorageJson, { root: join(root, 'domains') });
    await use(StorageDomain, { backend: 'json' });
    await use(Persistence, { root: join(root, 'sessions'), compression: 'none' });
    host.mount = () => use(Registry);
    if (mount) await host.mount();
    return host;
  }
  async function session(id, cwd) {
    const header = {
      id: SessionId(id), version: SESSION_FORMAT_VERSION, createdAt: 1000,
      isSeeded: false, delegationDepth: 0, ...(cwd === undefined ? {} : { cwd }),
    };
    const handle = await host.ctx.sessionPersistence.create(header);
    try { await handle.flush(); } finally { await handle.close(); }
    const path = host.ctx.sessionPersistence.locate(header).path;
    return { id, path, bytes: (await fs.readFile(path)).toString('base64') };
  }
  const baseline = () => new WorkspaceFeed(host.ctx).baseline();
  async function check(expected) {
    assert.deepEqual(baseline(), expected.baseline);
    assert.equal((await fs.readFile(disk)).toString('base64'), expected.bytes);
    for (const saved of expected.sessions) {
      assert.equal((await fs.readFile(saved.path)).toString('base64'), saved.bytes);
    }
  }
  async function save(expected) {
    expected.baseline = baseline();
    expected.bytes = (await fs.readFile(disk)).toString('base64');
    await fs.writeFile(join(root, 'expected.json'), JSON.stringify(expected));
  }
  let receipt;
  try {
    if (action === 'seed') {
      for (const name of ['main', 'other', 'unknown']) await fs.mkdir(join(root, name));
      await fs.symlink(join(root, 'main'), join(root, 'alias'), 'junction');
      await open();
      const main = await host.ctx.workspaceRegistry.create(join(root, 'main'), 'Synthetic main');
      const other = await host.ctx.workspaceRegistry.create(join(root, 'other'), 'Synthetic other');
      const sessions = [];
      for (const [id, cwd] of [['keep', main.path], ['alias', join(root, 'alias')], ['archived', main.path]]) {
        sessions.push(await session(id, cwd));
        await main.attachSession(SessionId(id));
      }
      await host.ctx.workspaceRegistry.pinSession(SessionId('alias'));
      await host.ctx.workspaceRegistry.archiveSession(SessionId('archived'));
      await save({ mainId: main.id, otherId: other.id, sessions });
    } else if (action === 'fault' || action === 'recover' || action === 'unmounted') {
      const expected = await json(join(root, 'expected.json'));
      if (action === 'fault') failure = { operation, code };
      await open();
      await check(expected);
      assert.equal(host.writes.length, 0, 'startup must not persist a path access failure');
      const registry = host.ctx.workspaceRegistry;
      const main = registry.get(WorkspaceId(expected.mainId));
      const commands = new WorkspaceCommands(host.ctx);
      const before = main?.orderRevision;
      if (action === 'fault') {
        assert.ok(observations > 0, 'the requested OS failure must actually be observed');
        if (operation === 'stat') assert.equal(await main.status(), 'missing-dir');
        await session(`trigger-${operation}-${code}`, join(root, 'other'));
        barrier = { entered: Promise.withResolvers(), release: Promise.withResolvers(), used: false };
        const refresh = assert.rejects(main.attachSession(SessionId(`trigger-${operation}-${code}`)));
        await Promise.race([barrier.entered.promise, refresh.then(() => {
          throw new Error('cache-miss attachment did not enter the path observation');
        })]);
        try {
          await Promise.all([
            main.setTitle(main.title),
            main.attachSession(main.sessionIds[0]),
            commands.insertSessionBefore({ workspaceId: main.id, sessionId: main.sessionIds[0],
              beforeSessionId: main.sessionIds[0], expectedOrderRevision: before }),
          ]);
          await check(expected);
          assert.equal(host.writes.length, 0, 'in-flight scans cannot prune existing members');
        } finally { barrier.release.resolve(); }
        await refresh;
        barrier = undefined;
        await check(expected);
        // Unknown paths remain untrusted: neither new membership nor registration
        // can be inferred from the unresolved marker used for old candidates.
        await session(`unknown-${operation}-${code}`, join(root, 'unknown'));
        await assert.rejects(main.attachSession(SessionId(`unknown-${operation}-${code}`)));
        await assert.rejects(commands.create({ path: join(root, 'unknown') }));
        await check(expected);
        await commands.rename({ workspaceId: main.id, title: `Retained through ${operation} ${code}` });
        assert.deepEqual(main.sessionIds, expected.baseline.items.find(value => value.workspaceId === main.id).sessionIds);
        assert.equal(main.orderRevision, before, 'an intentional rename must not prune unresolved members');
        assert.equal(host.writes.length, 1, 'only the requested title change may write');
        await save(expected);
      } else if (action === 'unmounted') {
        assert.equal(await main.status(), 'missing-dir');
      } else {
        if (main) assert.equal(await main.status(), 'ok');
        assert.equal(observations, 0);
      }
    } else if (action === 'controls') {
      const expected = await json(join(root, 'expected.json'));
      await open();
      const registry = host.ctx.workspaceRegistry;
      const main = registry.get(WorkspaceId(expected.mainId));
      const other = registry.get(WorkspaceId(expected.otherId));
      const commands = new WorkspaceCommands(host.ctx);
      failure = { operation: 'realpath', code: 'EIO' };
      barrier = { entered: Promise.withResolvers(), release: Promise.withResolvers(), used: false };
      await session('older-trigger', other.path);
      const older = assert.rejects(main.attachSession(SessionId('older-trigger')));
      await Promise.race([barrier.entered.promise, older.then(() => {
        throw new Error('older scan did not reach its barrier');
      })]);
      try {
        // A newer successful scan proves a real symlink migration. The older
        // delayed EIO result must not overwrite it after recovery.
        failure = undefined;
        await fs.rm(join(root, 'alias'));
        await fs.symlink(other.path, join(root, 'alias'), 'junction');
        await session('newer-trigger', other.path);
        await other.attachSession(SessionId('newer-trigger'));
      } finally { barrier.release.resolve(); }
      await older;
      barrier = undefined;
      const oldRevision = main.orderRevision;
      await main.setTitle(main.title);
      assert.deepEqual(main.sessionIds, ['archived', 'keep']);
      assert.notEqual(main.orderRevision, oldRevision);
      await other.attachSession(SessionId('alias'));
      assert.ok(other.sessionIds.includes('alias'), 'a verified destination still admits migration');
      await fs.rm(join(root, 'alias'));
      await fs.symlink(main.path, join(root, 'alias'), 'junction');
      await main.attachSession(SessionId('alias'));
      await other.setTitle(other.title);
      failure = { operation: 'realpath', code: 'EACCES' };
      const detach = main.detachSession(SessionId('alias'));
      await Promise.all([detach, assert.rejects(main.attachSession(SessionId('alias')),
        error => error.cause?.code === 'EACCES', 'a queued detach requires a fresh admission check')]);
      assert.deepEqual(main.sessionIds, ['archived', 'keep'], 'explicit detach still removes only its named member');
      failure = undefined;
      if (process.platform !== 'win32' && process.getuid() !== 0) {
        // stat and realpath still work on a directory whose own search bit was revoked.
        const mode = (await fs.stat(main.path)).mode & 0o777;
        const before = await fs.readFile(disk);
        await fs.chmod(main.path, 0);
        try {
          assert.equal(await fs.realpath(main.path), main.path);
          await assert.rejects(fs.access(main.path, fs.constants.X_OK), { code: 'EACCES' });
          await assert.rejects(main.attachSession(SessionId('alias')), { code: 'EACCES' });
          await assert.rejects(commands.create({ path: main.path }), error => error.cause?.code === 'EACCES');
          assert.deepEqual(await fs.readFile(disk), before);
        } finally { await fs.chmod(main.path, mode); }
        await main.attachSession(SessionId('alias'));
        assert.deepEqual(main.sessionIds, ['alias', 'archived', 'keep']);
      }
      const created = await commands.create({ path: join(root, 'unknown') });
      assert.equal(created.created, true, 'first visit succeeds only after a real verified observation');
      await commands.delete({ workspaceId: main.id });
      assert.equal(registry.get(main.id), undefined);
      assert.equal((await fs.stat(main.path)).isDirectory(), true);
      await save(expected);
    } else if (action === 'bootstrap') {
      await fs.mkdir(join(root, 'unknown'));
      await open(false);
      await session('first-visit', join(root, 'unknown'));
      failure = { operation: 'realpath', code: 'EIO' };
      await host.mount();
      assert.ok(observations > 0);
      assert.deepEqual(host.ctx.workspaceRegistry.list(), [], 'first-visit failure must not bootstrap an unverified directory');
      failure = undefined;
      const workspace = await host.ctx.workspaceRegistry.create(join(root, 'unknown'));
      await workspace.attachSession(SessionId('first-visit'));
      assert.deepEqual(workspace.sessionIds, ['first-visit']);
    } else if (action === 'invalid') {
      await fs.mkdir(join(root, 'main'));
      await fs.writeFile(join(root, 'not-directory'), 'synthetic file');
      await open(false);
      const saved = [];
      for (const [id, cwd] of [['absent-cwd', undefined], ['file-cwd', join(root, 'not-directory')]]) {
        saved.push(await session(id, cwd));
      }
      const domain = await host.ctx.storageDomain.open(workspaceDomainSpec);
      const id = WorkspaceId('synthetic-invalid');
      await domain.table('workspaces').put(id, {
        path: join(root, 'main'), title: 'Invalid candidates', sessionIds: saved.map(value => SessionId(value.id)),
        orderRevision: 'old-revision', createdAt: '2026-01-01T00:00:00.000Z', updatedAt: '2026-01-01T00:00:00.000Z',
      });
      await domain.global.set({ initialized: true, workspaceIds: [id], archivedSessionIds: [], pinnedSessionIds: [] });
      await domain.close();
      await host.mount();
      assert.deepEqual(host.ctx.workspaceRegistry.get(id).sessionIds, []);
      assert.notEqual(host.ctx.workspaceRegistry.get(id).orderRevision, 'old-revision');
      // v4 persistence itself refuses relative headers. Exercise malformed
      // paths at the real workspace API instead of fabricating impossible logs.
      const commands = new WorkspaceCommands(host.ctx);
      const beforeRejected = await fs.readFile(disk);
      for (const path of ['relative', join(root, 'bad\0path')]) {
        await assert.rejects(commands.create({ path }));
        await assert.rejects(host.ctx.workspaceRegistry.resolveByPath(path));
      }
      assert.deepEqual(await fs.readFile(disk), beforeRejected);
      await save({ mainId: id, sessions: saved });
    } else throw new Error(`Unknown phase: ${action}`);
    const bytes = await fs.readFile(disk);
    receipt = { phase: action, variant, operation, code, pid: process.pid,
      observations, writes: host.writes.length, diskSha256: hash(bytes), baseline: baseline() };
  } finally { if (host) await host.close(); }
  console.log(JSON.stringify(receipt));
}

if (process.argv[2] === '--phase') {
  await phase(...process.argv.slice(3));
} else {
  const variants = process.argv[2] ? [process.argv[2]] : ['bundle', 'modular'];
  const operations = process.argv[3] ? [process.argv[3]] : ['realpath', 'stat'];
  for (const variant of variants) {
    await test(`${variant}: recoverable ${operations.join('/')} errors retain durable members across real process restarts`, async t => {
      const base = process.env.GXDE_PATH_QA_ROOT ?? process.cwd();
      await fs.mkdir(base, { recursive: true });
      const root = await fs.mkdtemp(join(base, `path-${variant}-`));
      if (!process.env.GXDE_PATH_QA_ROOT) t.after(() => fs.rm(root, { recursive: true, force: true }));
      let previous = await child(root, variant, 'seed');
      for (const operation of operations) {
        for (const code of codes) {
          const failed = await child(root, variant, 'fault', operation, code);
          const recovered = await child(root, variant, 'recover', operation, code);
          assert.notEqual(failed.pid, recovered.pid);
          assert.equal(failed.diskSha256, recovered.diskSha256);
          assert.deepEqual(failed.baseline, recovered.baseline);
          assert.deepEqual(recovered.baseline.items.map(value => value.sessionIds), previous.baseline.items.map(value => value.sessionIds));
          previous = recovered;
        }
      }
      if (operations.includes('realpath')) {
        // A real vanished directory and dangling alias, without fault injection.
        await fs.rename(join(root, 'main'), join(root, 'held-main'));
        let unavailable;
        try { unavailable = await child(root, variant, 'unmounted'); }
        finally { await fs.rename(join(root, 'held-main'), join(root, 'main')); }
        const restored = await child(root, variant, 'recover');
        assert.notEqual(unavailable.pid, restored.pid);
        assert.equal(unavailable.diskSha256, restored.diskSha256);
        assert.deepEqual(unavailable.baseline, restored.baseline);
        const removed = await child(root, variant, 'controls');
        const reopened = await child(root, variant, 'recover');
        assert.equal(removed.diskSha256, reopened.diskSha256);
        assert.deepEqual(removed.baseline, reopened.baseline);
      }
    });
    if (!operations.includes('realpath')) continue;
    for (const action of ['bootstrap', 'invalid']) {
      await test(`${variant}: ${action} paths do not gain membership from failed validation`, async t => {
        const base = process.env.GXDE_PATH_QA_ROOT ?? process.cwd();
        const root = await fs.mkdtemp(join(base, `path-${action}-${variant}-`));
        if (!process.env.GXDE_PATH_QA_ROOT) t.after(() => fs.rm(root, { recursive: true, force: true }));
        await child(root, variant, action);
      });
    }
  }
}
