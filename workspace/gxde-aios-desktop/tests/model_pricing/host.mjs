// Private Linux integration test: boot the installed recipe on the same disposable profile twice.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, writeFile } from 'node:fs/promises';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const [mode, receiver] = process.argv.slice(2);
assert.equal(process.cwd(), '/tmp/pricing/host');
assert.equal(process.env.DSH_HOME, '/tmp/pricing/host/dsh');
assert.ok(['seed', 'reopen'].includes(mode));
const origin = new URL(receiver);
assert.equal(origin.hostname, '127.0.0.1');
const installed = createRequire('/mnt/runtime/scripts/start-host.mjs');
const { prepareProfile } = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh/profile-boot')));
const { startHost } = await import('/mnt/runtime/scripts/start-host.mjs');
if (mode === 'seed') {
  const p = prepareProfile('web');
  assert.equal(p.patchPath, '/tmp/pricing/host/dsh/profiles/web/cordis.patch.yml');
  await mkdir('project', { mode: 0o700 });
  await writeFile(p.patchPath, JSON.stringify([...p.patches,
    {id:'web-runtime', config:{openBrowser:false, printUrl:false, surfaceContext:false}},
    {id:'session-controller', config:{nativeOpen:false}},
    ...['ds-harness-remote','gxde-plugin-remote-companion','session-title-llm','session-title-first-prompt-llm','session-title-all-prompts'].map(id => ({id, disabled:true})),
    {id:'llm-pi-ai', config:{providers:{'pricing-test':{api:'openai-completions', baseURL:origin.origin+'/v1', apiKeyEnv:'GXDE_TEST_PRICING_KEY',
      models:[{id:'sample',input:['text'],contextWindow:32768,maxTokens:128}], retryPolicy:{mode:'normal',maxRetries:0}}}}},
    {id:'agent-default-model',config:{provider:'pricing-test',model:'sample'}},
  ]), {mode:0o600});
}
const host = await startHost({args:['--port','0']});
try {
  const active = host.ctx.get('profileContext');
  assert.ok(active.startedBundles.includes('@deepseek-ai/dsh-base'));
  const link = host.ctx.get('connection').authenticatedUrl(host.ctx.get('webApp').getAdvertisedUrl());
  process.stdout.write('W8_PRICING_READY '+JSON.stringify({link})+'\n');
  const commands = createInterface({ input: process.stdin, terminal: false });
  for await (const op of commands) {
    assert.equal(op, 'quit');
    process.stdout.write('W8_PRICING_STOP\n');
    break;
  }
  commands.close();
  process.stdin.destroy();
} finally { await host.shutdown.shutdown(0); }
