import {expect, test} from 'bun:test';
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {createServer, type Server} from 'node:http';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {delimiter, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

type Endpoint = 'old' | 'token';
type Receipt = {id: number; receiver: Endpoint; method?: string; path?: string; credentialOwner: string;
  credentialMarker: string | null; cookieAbsent: boolean; status?: number; label?: string; marker?: string;
  model?: string; stream?: boolean; maxTokens?: number; reply?: string; responseBody?: object};
type Result = {code: number; signal: string | null; stdout: string; stderr: string};
const require = createRequire(import.meta.url), manifest = require.resolve('node/package.json');
const binary = resolve(dirname(manifest), require(manifest).bin.node);
const hash = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');

test('F074: switching two native sessions to an available or refusing Token Plan never sends post-switch traffic to the healthy old endpoint', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-f074-')), home = join(root, 'home');
  await mkdir(home, {mode: 0o700});
  const out = process.env.GXDE_F074_EVIDENCE_DIR ? resolve(process.env.GXDE_F074_EVIDENCE_DIR) : undefined;
  if (out) await mkdir(out, {recursive: true, mode: 0o700});
  const output = async (name: string, value: unknown) => {
    if (out) await writeFile(join(out, name), JSON.stringify(value, null, 2) + '\n', {mode: 0o600});
  };
  const runId = randomUUID(), keys: Endpoint[] = ['old', 'token'];
  const fixture = {
    old: {origin: '', path: '/compatible-mode/v1', marker: 'non-secret-f074-old-' + runId},
    token: {origin: '', path: '/v1', marker: 'non-secret-f074-token-' + runId},
  };
  const receipts: Receipt[] = [], receiverErrors: string[] = [], servers: Server[] = [], commands: object[] = [];
  try {
    for (const key of keys) {
      const server = createServer((req, res) => {void (async () => {
        const credentialOwner = keys.find(name => req.headers.authorization === 'Bearer ' + fixture[name].marker);
        const receipt: Receipt = {id: receipts.length, receiver: key, method: req.method, path: req.url,
          credentialOwner: credentialOwner ?? 'unrecognized', credentialMarker: credentialOwner ? fixture[credentialOwner].marker : null,
          cookieAbsent: req.headers.cookie === undefined};
        receipts.push(receipt);
        assert.equal(credentialOwner, key); assert.ok(receipt.cookieAbsent);
        assert.equal(req.method, 'POST'); assert.equal(req.url, fixture[key].path + '/chat/completions');
        const parts: Buffer[] = []; let size = 0;
        for await (const part of req) {size += part.length; assert.ok(size < 512 * 1024); parts.push(part);}
        const body = JSON.parse(Buffer.concat(parts, size).toString('utf8'));
        const marker = body.messages.filter((row: {role: string}) => row.role === 'user')
          .map((row: {content: string | {type: string; text?: string}[]}) => typeof row.content === 'string' ? row.content
            : row.content.filter(part => part.type === 'text').map(part => part.text).join(''))
          .findLast((text: string) => text.startsWith('F074|'));
        assert.match(marker, /^F074\|(baseline|switch|cold)-(available|refused)\|[\w-]+$/);
        const label = marker.split('|')[1];
        assert.equal(body.model, 'qwen-plus'); assert.equal(body.stream, true);
        assert.equal(body.max_tokens ?? body.max_completion_tokens, 61);
        Object.assign(receipt, {label, marker, model: body.model, stream: body.stream, maxTokens: body.max_tokens ?? body.max_completion_tokens});
        if (key === 'token' && label.endsWith('-refused')) {
          const responseBody = {error: {type: 'owned_token_plan_refusal', code: 'owned_token_plan_refusal',
            message: 'F074 owned Token Plan receiver explicitly refuses this request'}};
          Object.assign(receipt, {status: 401, responseBody});
          res.writeHead(401, {'content-type': 'application/json'}).end(JSON.stringify(responseBody)); return;
        }
        // The old receiver stays healthy for every phase; no fixture rule masks a fallback by rejecting it.
        const reply = 'F074 ' + key + ' ack ' + marker;
        Object.assign(receipt, {status: 200, reply});
        const chunk = (delta: object, finish_reason: string | null) => 'data: ' + JSON.stringify({id: 'owned-' + receipt.id,
          object: 'chat.completion.chunk', created: 1700000000, model: body.model, choices: [{index: 0, delta, finish_reason}]}) + '\n\n';
        res.writeHead(200, {'content-type': 'text/event-stream'}).end(chunk({role: 'assistant', content: reply}, null) + chunk({}, 'stop') + 'data: [DONE]\n\n');
      })().catch(error => {receiverErrors.push(error instanceof Error ? error.message : String(error)); if (!res.headersSent) res.writeHead(400); res.end();});});
      servers.push(server);
      const listening = once(server, 'listening'); server.listen(0, '127.0.0.1'); await listening;
      const address = server.address(); assert.ok(address && typeof address !== 'string');
      fixture[key].origin = 'http://127.0.0.1:' + address.port;
    }
    const hotFixturePath = join(root, 'hot-fixture.json'), coldFixturePath = join(root, 'cold-fixture.json');
    const coldFixture = Object.fromEntries(keys.map(key => [key, {origin: fixture[key].origin, path: fixture[key].path}]));
    await writeFile(hotFixturePath, JSON.stringify(fixture), {mode: 0o600});
    await writeFile(coldFixturePath, JSON.stringify(coldFixture), {mode: 0o600});
    const sourceHashes: Record<string, string> = {};
    for (const path of ['./token-plan-no-fallback.test.ts', './token-plan-no-fallback-host.mjs',
      '../src/index.ts', '../src/store.ts', '../src/accounting.ts', '../src/native-catalog.ts', '../src/catalog.ts',
      '../dist/index.js', '../dist/store.js', '../dist/accounting.js', '../dist/native-catalog.js', '../dist/catalog.js',
      '../../../test/context-host.mjs', '../../workspace/dist/index.js']) sourceHashes[path] = hash(await readFile(new URL(path, import.meta.url)));
    await output('inputs-before-test.json', {sourceHashes, binary, hotFixture: fixture, coldFixture, markersAreNonSecret: true});
    async function run(mode: 'hot' | 'cold', scopes?: unknown) {
      const args = [fileURLToPath(new URL('./token-plan-no-fallback-host.mjs', import.meta.url)), mode,
        mode === 'hot' ? hotFixturePath : coldFixturePath, ...(scopes ? [JSON.stringify(scopes)] : [])];
      const env = {PATH: dirname(binary) + delimiter + process.env.PATH, HOME: home, USERPROFILE: home, M9_TEST_HOME: home,
        DSH_HOME: join(home, 'dsh'), DSH_AGENTS_HOME: join(home, 'agents'), XDG_CONFIG_HOME: join(home, 'config'),
        XDG_CACHE_HOME: join(home, 'cache'), XDG_DATA_HOME: join(home, 'data'), XDG_STATE_HOME: join(home, 'state'),
        XDG_RUNTIME_DIR: join(home, 'runtime'), TMPDIR: join(home, 'tmp'), OTEL_SDK_DISABLED: 'true', CI: 'true',
        ...(process.env.SystemRoot ? {SystemRoot: process.env.SystemRoot} : {}),
        ...(process.env.GXDE_CONTRACTS_DIR ? {GXDE_CONTRACTS_DIR: resolve(process.env.GXDE_CONTRACTS_DIR)} : {})};
      const startedAt = new Date().toISOString(), done = Promise.withResolvers<Result>();
      const child = execFile(binary, args, {cwd: home, env, timeout: 20000, maxBuffer: 1024 * 1024}, (error, stdout, stderr) => {
        done.resolve({code: error ? typeof error.code === 'number' ? error.code : -1 : 0, signal: error?.signal ?? null, stdout, stderr});
      });
      const result = await done.promise;
      const command = {mode, binary, args, cwd: home, env, pid: child.pid, startedAt, finishedAt: new Date().toISOString(), exitCode: result.code, signal: result.signal};
      commands.push(command); await output(mode + '.command.json', command);
      if (out) {
        await writeFile(join(out, mode + '.stdout.log'), result.stdout, {mode: 0o600});
        await writeFile(join(out, mode + '.stderr.log'), result.stderr, {mode: 0o600});
        await writeFile(join(out, mode + '.exit'), String(result.code) + '\n', {mode: 0o600});
      }
      expect(result.code, 'Native ' + mode + ' Host exit; diagnostics in private evidence').toBe(0);
      const lines = result.stdout.split('\n').filter(line => line.startsWith('GXDE_F074 ')); expect(lines).toHaveLength(1);
      return JSON.parse(lines[0]!.slice('GXDE_F074 '.length));
    }
    const hot = await run('hot'); expect(servers.every(server => server.listening)).toBe(true);
    const cold = await run('cold', hot.scopes); expect(servers.every(server => server.listening)).toBe(true);
    expect(receiverErrors).toEqual([]); expect(hot.pid).not.toBe(cold.pid); expect(cold.scopes).toEqual(hot.scopes);
    expect(cold.restored.accounts).toEqual(hot.persisted.accounts); expect(cold.restored.routes).toEqual(hot.persisted.routes);
    expect(cold.restored.nativeConfig).toEqual(hot.persisted.nativeConfig); expect(cold.restored.store).toEqual(hot.persisted.store);
    expect(cold.restored.profile.sha256).toBe(hot.persisted.profile.sha256);
    expect(cold.runtime).toEqual(hot.runtime); expect(hot.blockedOperations + cold.blockedOperations).toBe(0);
    expect(hot.switches).toHaveLength(2); expect(cold.switches).toEqual([]);
    for (const switched of hot.switches) {
      expect(switched.before.route.accountId).toBe('owned-qwencloud-standard');
      expect(switched.before.selected.provider).toBe('owned-qwencloud-standard');
      expect(switched.after.route.accountId).toBe('owned-qwencloud-token-plan');
      expect(switched.after.selected).toEqual({provider: 'owned-qwencloud-token-plan', model: 'qwen-plus'});
    }
    const turns = [...hot.turns, ...cold.turns];
    expect(turns.map(turn => turn.label)).toEqual(['baseline-available', 'baseline-refused', 'switch-available', 'switch-refused', 'cold-available', 'cold-refused']);
    expect(receipts.map(row => [row.receiver, row.label, row.status])).toEqual([
      ['old', 'baseline-available', 200], ['old', 'baseline-refused', 200], ['token', 'switch-available', 200],
      ['token', 'switch-refused', 401], ['token', 'cold-available', 200], ['token', 'cold-refused', 401],
    ]);
    for (const turn of turns) {
      const received = receipts.filter(row => row.marker === turn.marker); expect(received).toHaveLength(1);
      const key: Endpoint = turn.label.startsWith('baseline-') ? 'old' : 'token';
      expect(received[0]).toMatchObject({receiver: key, method: 'POST', credentialOwner: key, credentialMarker: fixture[key].marker,
        cookieAbsent: true, model: 'qwen-plus', stream: true, maxTokens: 61, status: turn.expectedStatus});
      expect(turn.after).toEqual(turn.before);
      expect(turn.config).toEqual({provider: key === 'old' ? 'owned-qwencloud-standard' : 'owned-qwencloud-token-plan', model: 'qwen-plus', maxTokens: 61});
      expect(turn.terminal.kind).toBe(turn.expectedStatus === 200 ? 'completed' : 'error');
      if (turn.expectedStatus === 401) expect(turn.terminal.error.code).toBe('AUTH');
    }
    const afterFirstSwitch = receipts.slice(2);
    const oldAfterSwitch = afterFirstSwitch.filter(row => row.receiver === 'old').length;
    expect(oldAfterSwitch).toBe(0);
    const counts = {oldBaseline: receipts.filter(row => row.receiver === 'old' && row.label?.startsWith('baseline-')).length,
      afterFirstSwitch: {old: oldAfterSwitch, token: afterFirstSwitch.length - oldAfterSwitch},
      warmAvailable: receipts.filter(row => row.label === 'switch-available').length,
      warmRefused: receipts.filter(row => row.label === 'switch-refused').length,
      coldAvailable: receipts.filter(row => row.label === 'cold-available').length,
      coldRefused: receipts.filter(row => row.label === 'cold-refused').length};
    await output('proof.json', {feature: 'F074', hot, cold, receipts, receiverErrors, counts, commands, sourceHashes,
      oldListenerStayedOpen: true, coldFixtureHadNoCredentialMarkers: true,
      limits: ['Configured QwenCloud-labelled compatible accounts through real AccountCost and native Host APIs; no built-in vendor preset, public endpoint, plan entitlement or billing claim.',
        'Owned successful responses and explicit HTTP 401 refusal with maxRetries=0; not every possible provider failure or retry policy.',
        'Backend settings, saved routes, native selection, durable sessions and real HTTP consumption only; no Qt or account-admin RPC, and no F078 gate changes.']});
  } finally {
    await output('receipts.json', {fixture, markersAreNonSecret: true, receipts, receiverErrors});
    for (const server of servers) if (server.listening) {
      const closed = Promise.withResolvers<void>(); server.close(() => closed.resolve()); server.closeAllConnections(); await closed.promise;
    }
    await rm(root, {recursive: true, force: true});
  }
}, 35000);
