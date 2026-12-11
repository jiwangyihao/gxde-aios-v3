// Boot the installed recipe twice. This observer never submits, edits, or seeds a session.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { Server } from 'node:http';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { zstdDecompressSync } from 'node:zlib';

const stdout = process.stdout.write.bind(process.stdout);
const stderr = process.stderr.write.bind(process.stderr);
// Stock startup diagnostics can contain authenticated URLs. Keep only our protocol.
const quiet = (_chunk, encoding, callback) => {
  if (typeof encoding === 'function') encoding();
  else if (typeof callback === 'function') callback();
  return true;
};
process.stdout.write = quiet;
process.stderr.write = quiet;
const emit = (prefix, value) => stdout(prefix + (value === undefined ? '' : ' ' + JSON.stringify(value)) + '\n');
const sha = value => createHash('sha256').update(value).digest('hex');
const wire = {sessionPrompts: 0, observerPrompts: 0, walletCommands: 0,
  balanceViews: 0, balanceActions: 0, sessionCreates: 0, invalidPromptFrames: 0, prompts: []};
const originalEmit = Server.prototype.emit;
// Passive observation of genuine installed HTTP inputs. No replacement handler,
// synthetic RPC response, invocation of a command, or alteration of a request.
Server.prototype.emit = function(event, ...args) {
  if (event === 'request') {
    const [request, response] = args;
    const path = request.url?.split('?')[0];
    if (path === '/api/account/getBalance') wire.walletCommands++;
    if (path === '/dsh-go/v1/views/gxde-plugin-balance/balance') wire.balanceViews++;
    if (path?.startsWith('/dsh-go/v1/actions/gxde-plugin-balance/')) wire.balanceActions++;
    if (path === '/api/session/create') wire.sessionCreates++;
    if (path === '/api/session/prompt') {
      wire.sessionPrompts++;
      const observer = request.headers['x-gxde-pricing-observer'] === '1';
      if (observer) wire.observerPrompts++;
      const chunks = [];
      request.on('data', chunk => chunks.push(chunk));
      request.on('end', () => {
        try {
          const frame = JSON.parse(Buffer.concat(chunks).toString('utf8'));
          const prompt = frame.payload.args.request;
          const marker = prompt.content.filter(block => block.type === 'text').map(block => block.text).join('\n');
          assert.ok(['F083 no-rate', 'F083 upstream-zero', 'F083 missing-usage', 'W8 pricing A', 'W8 pricing B'].includes(marker));
          const row = {rpcId: frame.rpcId, requestId: prompt.requestId, sessionId: prompt.sessionId, marker, observer};
          wire.prompts.push(row);
          response.once('finish', () => { row.status = response.statusCode; });
        } catch { wire.invalidPromptFrames++; }
      });
    }
  }
  return originalEmit.call(this, event, ...args);
};

async function main() {
  const [mode, receiver] = process.argv.slice(2);
  assert.equal(process.cwd(), '/tmp/pricing/host');
  assert.equal(process.env.DSH_HOME, '/tmp/pricing/host/dsh');
  assert.ok(['seed', 'reopen'].includes(mode));
  const origin = new URL(receiver);
  assert.equal(origin.hostname, '127.0.0.1');
  const installed = createRequire('/mnt/runtime/scripts/start-host.mjs');
  const { prepareProfile } = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh/profile-boot')));
  const { sessionFormatCatalog } = await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh-session-format-catalog')));
  const { startHost } = await import('/mnt/runtime/scripts/start-host.mjs');
  if (mode === 'seed') {
    const p = prepareProfile('web');
    assert.equal(p.patchPath, '/tmp/pricing/host/dsh/profiles/web/cordis.patch.yml');
    await mkdir('project', { mode: 0o700 });
    await writeFile(p.patchPath, JSON.stringify([...p.patches,
      {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
      {id: 'session-controller', config: {nativeOpen: false}},
      ...['ds-harness-remote', 'gxde-plugin-remote-companion', 'session-title-llm', 'session-title-first-prompt-llm', 'session-title-all-prompts']
        .map(id => ({id, disabled: true})),
      {id: 'deepseek-account', config: {platformOrigin: origin.origin, inferenceOrigin: origin.origin,
        allowLoopbackHttp: true, requestTimeoutMs: 2000, balanceTimeoutMs: 2000, logoutMaxRetries: 0}},
      {id: 'llm-pi-ai', config: {providers: {'pricing-test': {api: 'openai-completions',
        baseURL: origin.origin + '/v1', apiKeyEnv: 'GXDE_TEST_PRICING_KEY',
        models: [{id: 'sample', input: ['text'], contextWindow: 32768, maxTokens: 128}],
        retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
      {id: 'agent-default-model', config: {provider: 'pricing-test', model: 'sample'}},
    ]), {mode: 0o600});
  }
  const host = await startHost({args: ['--port', '0']});
  try {
    assert.ok(host.ctx.get('profileContext').startedBundles.includes('@deepseek-ai/dsh-base'));
    const identity = {};
    for (const [name, path] of Object.entries({
      manifest: '/mnt/runtime/gxde-host-runtime.json', entry: '/mnt/runtime/scripts/start-host.mjs',
      profile: installed.resolve('@deepseek-ai/dsh/profile-boot'),
      provider: installed.resolve('@deepseek-ai/dsh-llm-pi-ai'),
      accountController: installed.resolve('@deepseek-ai/dsh-api-account-controller'),
      accountPlatform: installed.resolve('@deepseek-ai/dsh-deepseek-account-platform'),
    })) identity[name] = sha(await readFile(path));
    const link = host.ctx.get('connection').authenticatedUrl(host.ctx.get('webApp').getAdvertisedUrl());
    emit('W8_PRICING_READY', {link, identity});
    async function durable(sessionId) {
      // The backend's read handle and the actual stored bytes are independent
      // witnesses. The installed codec identifies rows; it never writes them.
      const persistence = host.ctx.get('sessionPersistence');
      const handle = await persistence.open(sessionId, 'read');
      let events;
      try { events = (await handle.read()).events; }
      finally { await handle.close(); }
      const assistants = events.filter(event => event.type === 'assistant/message');
      assert.ok(assistants.length);
      const encoded = assistants.map(event => JSON.stringify(sessionFormatCatalog.encodeCurrentEvent(event)));
      const files = (await readdir(persistence.root, {recursive: true})).filter(path => /\.jsonl(?:\.zstd)?$/.test(path));
      const matches = [];
      for (const path of files) {
        const physical = await readFile(join(persistence.root, path));
        const plain = path.endsWith('.zstd') ? zstdDecompressSync(physical) : physical;
        const lines = plain.toString('utf8').split('\n');
        if (!encoded.every(line => lines.includes(line))) continue;
        const rows = encoded.map((line, index) => {
          assert.equal(lines.filter(value => value === line).length, 1);
          const raw = Buffer.from(lines[lines.indexOf(line)] + '\n');
          return {seq: assistants[index].seq, sha256: sha(raw), rawBase64: raw.toString('base64')};
        });
        matches.push({physicalSha256: sha(physical), decodedSha256: sha(plain), rows});
      }
      assert.equal(matches.length, 1, 'Expected one genuine native session artifact');
      return {assistants, ...matches[0]};
    }
    const commands = createInterface({input: process.stdin, terminal: false});
    for await (const text of commands) {
      const command = JSON.parse(text);
      if (command.op === 'observe') emit('W8_PRICING_OBSERVE', wire);
      else if (command.op === 'durable') emit('W8_PRICING_DURABLE', await durable(command.sessionId));
      else {
        assert.equal(command.op, 'quit');
        emit('W8_PRICING_STOP', wire);
        break;
      }
    }
    commands.close();
    process.stdin.destroy();
  } finally {
    Server.prototype.emit = originalEmit;
    await host.shutdown.shutdown(0);
  }
}

try { await main(); }
catch (error) {
  stderr('F083_HOST_FAILURE ' + (error instanceof assert.AssertionError ? 'assertion' : 'runtime') + '\n');
  process.exitCode = 1;
}
