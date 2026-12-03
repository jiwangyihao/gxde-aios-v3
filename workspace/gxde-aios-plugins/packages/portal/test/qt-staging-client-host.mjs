// Real Cordis/DSH components used by the native Qt consumer regression tests.
// Only the test process receives the launch capability, over its private pipe.
import assert from 'node:assert/strict';
import { mkdir, lstat, realpath } from 'node:fs/promises';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import * as connection from '@deepseek-ai/dsh-client-connection';
import LocalCredentials from '@deepseek-ai/dsh-credentials-local';
import WebServer from '@deepseek-ai/dsh-host-webserver';
import * as portal from 'gxde-plugin-portal';

process.umask(0o077);
const root = process.cwd();
assert.equal(process.version, 'v24.12.0');
assert.equal(await realpath(root), root);
assert.equal(process.env.HOME, root);
assert.equal(process.env.DSH_HOME, join(root, 'dsh'));
assert.equal((await lstat(root)).mode & 0o077, 0);
await mkdir(process.env.DSH_HOME, { recursive: true, mode: 0o700 });
const config = { dataDir: join(root, 'store'), hostId: 'qt-portal-regression' };
if (process.argv[2] === '--expect-busy') {
  assert.throws(() => new portal.PortalService(config), err => err instanceof portal.PortalError && err.code === 'busy');
  console.log('PORTAL_TEST_WRITER_BUSY');
} else await serve();

async function serve() {
  const ctx = new Context();
  try {
    await ctx.plugin(LocalCredentials, { path: join(root, 'credentials.yaml'), dshHome: process.env.DSH_HOME, watch: false });
    await ctx.plugin(connection);
    await ctx.plugin(portal, config);
    await ctx.plugin(WebServer, { host: '127.0.0.1', port: 0 });
    // The minimal host has no web UI. Use the same native root-token exchange as the full web profile.
    ctx.webServer.register({ kind: 'exact', path: '/', handler(req, res) {
      if (ctx.connection.authorizeIndex(req, res)) res.writeHead(204).end();
    } });
    const origin = new URL(ctx.webServer.getOrigin());
    assert.equal(origin.hostname, '127.0.0.1');
    const url = ctx.connection.authenticatedUrl(origin.href);
    process.stdout.write('PORTAL_TEST_READY ' + JSON.stringify({ url }) + '\n');
    for await (const _ of process.stdin) break;
  } finally { await ctx.fiber.dispose(); }
}
