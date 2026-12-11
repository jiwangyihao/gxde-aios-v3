// Private pipes only. Application logs, profile, keys and session transcripts stay off the evidence mount.
import assert from 'node:assert/strict';
import { writeSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const mode = process.argv[2];
assert.ok(['seed', 'warm', 'cold', 'import'].includes(mode));
const home = '/tmp/credential-qa/' + (mode === 'import' ? 'import' : 'host');
assert.equal(process.cwd(), home);
assert.equal(process.env.DSH_HOME, home + '/dsh');
const entry = '/mnt/runtime/scripts/start-host.mjs';
const installed = createRequire(entry);
const load = name => import(pathToFileURL(installed.resolve(name)));
const { prepareProfile } = await load('@deepseek-ai/dsh/profile-boot');
const { LocalCredentialProvider } = await load('@deepseek-ai/dsh-credentials-local');
const { startHost } = await import(entry);
if (mode === 'seed' || mode === 'import') {
  const profile = prepareProfile('web');
  assert.equal(profile.patchPath, home + '/dsh/profiles/web/cordis.patch.yml');
  await mkdir('project', {mode: 0o700});
  await writeFile(profile.patchPath, JSON.stringify([...profile.patches,
    {id:'web-runtime',config:{printUrl:false,openBrowser:false,surfaceContext:false}},
    {id:'session-controller',config:{nativeOpen:false}},
    ...['ds-harness-remote','gxde-plugin-remote-companion','session-title-llm','session-title-first-prompt-llm','session-title-all-prompts'].map(id=>({id,disabled:true})),
  ]), {mode: 0o600});
}
const host = await startHost({args:['--port','0'], patchFiles:mode === 'import' ? ['/tmp/credential-qa/routes.json'] : []});
const commands = createInterface({input:process.stdin,terminal:false});
const send = value => writeSync(Number(process.env.F080_PIPE_FD), JSON.stringify(value)+'\n');
try {
  const {ctx} = host;
  const source = ctx.get('credentials');
  const counts = {promptRequests:0};
  ctx.get('webServer').server.prependListener('request', req => {
    if (req.method==='POST' && req.url?.split('?',1)[0]==='/api/session/prompt') ++counts.promptRequests;
  });
  // Only the driving process receives the launch capability on an anonymous descriptor.
  send({link:ctx.get('connection').authenticatedUrl(ctx.get('webApp').getAdvertisedUrl()),
        fileProvider:source instanceof LocalCredentialProvider});
  for await (const op of commands) {
    if (op==='quit') { send({stopping:true}); break; }
    assert.equal(op,'counts');send(counts);
  }
} finally {
  commands.close();process.stdin.destroy();await host.shutdown.shutdown(0);
}
