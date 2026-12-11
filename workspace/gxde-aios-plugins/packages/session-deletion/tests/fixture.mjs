// SPDX-License-Identifier: MIT
// Author: PublicOwnerAuthor. Real official services, synthetic private profiles only.
import { Context } from '@deepseek-ai/cordis';
import Sessions from '@deepseek-ai/dsh-session';
import Agents from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import Llm from '@deepseek-ai/dsh-llm';
import Tools from '@deepseek-ai/dsh-tools';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import * as NativeExecutor from '@deepseek-ai/dsh-tool-executor-native';
import Projections from '@deepseek-ai/dsh-session-projection';
import * as Persistence from '@deepseek-ai/dsh-session-persistence-jsonl';
import WebServer from '@deepseek-ai/dsh-host-webserver';
import Credentials from '@deepseek-ai/dsh-credentials-local';
import * as Connection from '@deepseek-ai/dsh-client-connection';
import { createLaunchEnvironmentSnapshot, DSH_LAUNCH_ENVIRONMENT_KEY } from '@deepseek-ai/dsh-launch-environment';
import * as Deletion from '../index.mjs';
import { join } from 'node:path';
import Storage from '@deepseek-ai/dsh-storage';
import * as StorageJson from '@deepseek-ai/dsh-storage-json';
import * as StorageDomain from '@deepseek-ai/dsh-storage-domain';
import Workspace from '@deepseek-ai/dsh-workspace';
import ProjectionCache from '@deepseek-ai/dsh-session-projection-cache';
import Query from '@deepseek-ai/dsh-session-query-sqlite';

export async function fixture(root, { http = false, compression = 'zstd', derived = false, projectionPlugin = ProjectionCache } = {}) {
  const ctx = new Context();
  ctx.provide(DSH_LAUNCH_ENVIRONMENT_KEY, createLaunchEnvironmentSnapshot([]));
  const fibers = [];
  async function mount(plugin, config) {
    const fiber = ctx.plugin(plugin, config);
    fibers.push(fiber);
    await fiber.await();
  }
  await mount(Sessions);
  await mount(Projections);
  await mount(Agents);
  await mount(Llm);
  await mount(SystemPrompt, { includeHarnessIdentity: false });
  await mount(Tools);
  await mount(NativeExecutor);
  await mount(Persistence, { root: join(root, 'sessions'), compression });
  if (derived) {
    await mount(Storage);
    await mount(StorageJson, { root: join(root, 'derived') });
    await mount(StorageDomain, { backend: 'json' });
    await mount(Workspace);
    await mount(projectionPlugin, { writeEveryEvents: 10, writeIntervalMs: 200 });
    await mount(Query, { path: join(root, 'search.sqlite') });
  }
  await mount(AgentLoop, { agents: [], maxParallelToolCalls: 1 });
  let origin, cookie;
  if (http) {
    await mount(WebServer, { host: '127.0.0.1', port: 0 });
    await mount(Credentials, { path: join(root, 'credentials.yaml'), watch: false });
    await mount(Connection);
    ctx.webServer.register({ kind: 'exact', path: '/', handler(req, res) {
      if (ctx.connection.authorizeIndex(req, res)) res.end('synthetic fixture');
    }});
    await mount(Deletion);
    origin = ctx.webServer.getOrigin();
    const login = await fetch(ctx.connection.authenticatedUrl(origin + '/'), { redirect: 'manual' });
    cookie = login.headers.getSetCookie().map(value => value.split(';')[0]).join('; ');
    if (!cookie) throw new Error('Official browser owner admission did not issue a cookie.');
  }
  let disposing;
  return { ctx, origin, cookie, close() {
    return disposing ??= (async () => {
      for (const fiber of fibers.reverse()) await fiber.dispose();
    })();
  }};
}
export async function snapshot(ctx, id) {
  const stat = await ctx.sessionPersistence.stat(id);
  if (!stat) return undefined;
  const handle = await ctx.sessionPersistence.open(id, 'read');
  try { return { stat, events: (await handle.read()).events }; }
  finally { await handle.close(); }
}
