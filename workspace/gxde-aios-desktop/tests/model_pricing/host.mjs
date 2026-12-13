// Boot the installed recipe twice. This observer never submits, edits, or seeds a session.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { glob, mkdir, readFile, writeFile } from 'node:fs/promises';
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
  balanceViews: 0, balanceActions: 0, sessionCreates: 0, settingsMutations: 0, prompts: []};
const crossover = process.env.GXDE_CATALOG_PRICING === '1';
if (crossover) wire.catalog = {save: 0, discover: 0, probe: 0, select: 0, account: 0};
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
    if (path === '/api/settings/mutate') wire.settingsMutations++;
    if (crossover && request.method === 'POST') {
      const probe = request.headers['x-gxde-pricing-observer'] === '1';
      if (path === '/api/catalogMetadata/save') wire.catalog[probe ? 'probe' : 'save']++;
      if (path === '/api/catalogMetadata/discover') wire.catalog.discover++;
      if (path === '/api/session/selectModel') wire.catalog.select++;
      if (path === '/api/gxde/accounts') wire.catalog.account++;
    }
    if (path === '/api/session/prompt') {
      wire.sessionPrompts++;
      const observer = request.headers['x-gxde-pricing-observer'] === '1';
      if (observer) wire.observerPrompts++;
      // DSH alone consumes the body. A data listener here would put it into
      // flowing mode before asynchronous connection/request hooks finish.
      const row = {ordinal: wire.sessionPrompts, observer};
      wire.prompts.push(row);
      response.once('finish', () => { row.status = response.statusCode; });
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
      // The crossover's two providers are installed by the official account writer.
      ...(crossover ? [] : [
        {id: 'llm-pi-ai', config: {providers: {'pricing-test': {api: 'openai-completions',
          baseURL: origin.origin + '/v1', apiKeyEnv: 'GXDE_TEST_PRICING_KEY',
          models: [{id: 'sample', input: ['text'], contextWindow: 32768, maxTokens: 128}],
          retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
        {id: 'agent-default-model', config: {provider: 'pricing-test', model: 'sample'}},
      ]),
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
      // The stock recipe stores one versioned JSONL generation per session. Only
      // inspect this UI-created session in this run's private DSH_HOME.
      assert.match(sessionId, /^session-[a-f0-9-]{36}$/);
      const root = join(process.env.DSH_HOME, 'sessions');
      const pattern = `*/${sessionId}/session.v${sessionFormatCatalog.currentVersion}.jsonl.zstd`;
      const files = await Array.fromAsync(glob(pattern, {cwd: root}));
      assert.equal(files.length, 1, 'session-generation-count');
      const physical = await readFile(join(root, files[0]));
      // Node 24 consumes one zstd frame per call. The header and appended
      // event batches are separate frames; a header-only decode is not a log.
      const frames = [];
      for (let offset = 0; offset < physical.length;) {
        const {buffer, engine} = zstdDecompressSync(physical.subarray(offset), {info: true});
        assert.ok(engine.bytesWritten > 0 && engine.bytesWritten <= physical.length - offset);
        frames.push(buffer);
        offset += engine.bytesWritten;
      }
      const plain = Buffer.concat(frames);
      let restore;
      const rows = [];
      for (let start = 0; start < plain.length;) {
        const end = plain.indexOf(10, start);
        assert.ok(end > start, 'incomplete-native-log-line');
        const raw = plain.subarray(start, end + 1);
        const value = JSON.parse(raw.toString('utf8'));
        if (start === 0) {
          assert.equal(value.id, sessionId);
          assert.equal(value.cwd, join(process.cwd(), 'project'));
          restore = sessionFormatCatalog.createRestore(value, {recovery: 'strict', validation: 'transformed'});
        } else {
          restore.decodeRow(value);
          if (value.type === 'assistant/message')
            rows.push({seq: value.seq, sha256: sha(raw), rawBase64: raw.toString('base64')});
        }
        start = end + 1;
      }
      const assistants = restore.finish().events.filter(event => event.type === 'assistant/message');
      assert.ok(rows.length);
      assert.deepEqual(rows.map(row => row.seq), assistants.map(event => event.seq));
      return {assistants, rows, physicalSha256: sha(physical), decodedSha256: sha(plain), frames: frames.length};
    }
    const commands = createInterface({input: process.stdin, terminal: false});
    for await (const text of commands) {
      const command = JSON.parse(text);
      if (command.op === 'observe') emit('W8_PRICING_OBSERVE', wire);
      else if (crossover && command.op === 'resolved') {
        const {provider, model} = command;
        const info = await host.ctx.llm.resolveModelInfo(provider, model);
        const {id, defaultMaxTokens, priceDescription, inputModalities, pricing} = info;
        emit('W8_PRICING_RESOLVED', {id, provider: info.provider, contextWindow: info.context?.contextWindow,
          defaultMaxTokens, priceDescription, inputModalities, pricing});
      }
      else if (command.op === 'durable') {
        try { emit('W8_PRICING_DURABLE', await durable(command.sessionId)); }
        catch (error) {
          // Give the driver an explicit refusal instead of timing out during shutdown.
          emit('W8_PRICING_DURABLE', {failed: true, code: error.code || error.name});
          throw error;
        }
      }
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
