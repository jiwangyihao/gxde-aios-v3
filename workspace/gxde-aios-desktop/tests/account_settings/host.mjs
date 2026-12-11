// Run only inside account_settings/window.py's isolated seat with a packaged Host.
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const home = '/tmp/f059/host';
assert.equal(process.cwd(), home);
assert.equal(process.env.DSH_HOME, home + '/dsh');
const runtime = '/mnt/runtime/scripts/start-host.mjs';
const installed = createRequire(runtime);
const { prepareProfile } = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh/profile-boot')));
const { startHost } = await import(runtime);
if (process.argv[2] === 'first') {
  const profile = prepareProfile('web');
  assert.equal(profile.patchPath, home + '/dsh/profiles/web/cordis.patch.yml');
  await mkdir('project', { mode: 0o700 });
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
    {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
    {id: 'session-controller', config: {nativeOpen: false}},
    ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm',
      'session-title-first-prompt-llm', 'session-title-all-prompts'].map(id => ({id, disabled: true})),
  ]), {mode: 0o600});
}
const host = await startHost({args: ['--port', '0']});
const commands = createInterface({input: process.stdin, terminal: false});
try {
  assert.ok(host.ctx.get('profileContext').startedBundles.includes('@deepseek-ai/dsh-base'));
  const connection = host.ctx.get('connection');
  const writes = {accountPosts: 0, credentialEvents: 0};
  host.ctx.get('webServer').server.prependListener('request', req => {
    if (req.method === 'POST' && req.url?.split('?', 1)[0] === '/api/gxde/accounts') writes.accountPosts++;
  });
  host.ctx.on('credentials/reference-updated', () => { writes.credentialEvents++; }, {global: true});
  // The inherited anonymous pipe is not stdout, argv, a log or an evidence file.
  const { writeSync } = await import('node:fs');
  const reply = value => writeSync(Number(process.env.F059_PIPE_FD), JSON.stringify(value) + '\n');
  reply({ready: true, link: connection.authenticatedUrl(host.ctx.get('webApp').getAdvertisedUrl())});
  for await (const op of commands) {
    if (op === 'quit') { reply({stopping: true}); break; }
    assert.equal(op, 'counts');
    reply(writes);
  }
} finally {
  commands.close();
  process.stdin.destroy();
  await host.shutdown.shutdown(0);
}
