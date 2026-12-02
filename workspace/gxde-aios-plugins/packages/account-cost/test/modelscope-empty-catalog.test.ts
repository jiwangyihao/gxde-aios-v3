import {expect, test} from 'bun:test';
import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {createHash, randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdir, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {delimiter, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

type Receipt = {id: number; method?: string; path?: string; credentialMatched: boolean; cookieAbsent: boolean;
  status?: number; kind?: string; catalogIds?: string[]; model?: string; stream?: boolean; maxTokens?: number; marker?: string; reply?: string};
type Result = {code: number; signal: string | null; stdout: string; stderr: string};
const require = createRequire(import.meta.url), manifest = require.resolve('node/package.json');
const binary = resolve(dirname(manifest), require(manifest).bin.node);
const hash = (value: Buffer) => createHash('sha256').update(value).digest('hex');

test('F071: successful empty refresh and failed refresh preserve a consumed ModelScope configuration across a cold Host', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gxde-f071-')), home = join(root, 'home'), fixturePath = join(root, 'fixture.json');
  await mkdir(home, {mode: 0o700});
  const out = process.env.GXDE_F071_EVIDENCE_DIR ? resolve(process.env.GXDE_F071_EVIDENCE_DIR) : undefined;
  if (out) await mkdir(out, {recursive: true, mode: 0o700});
  const output = async (name: string, value: unknown) => {
    if (out) await writeFile(join(out, name), JSON.stringify(value, null, 2) + '\n', {mode: 0o600});
  };
  const token = 'synthetic-f071-' + randomUUID(), receipts: Receipt[] = [], receiverErrors: string[] = [];
  const catalogs = [
    {kind: 'empty', status: 200, body: {data: []}},
    {kind: 'request-failed', status: 503, body: {error: {message: 'Owned directory unavailable'}}},
    {kind: 'nonempty', status: 200, body: {data: [
      {id: 'owned-valid-model', display_name: 'Directory replacement', context_window: 65536, max_tokens: 121, input_modalities: ['text']},
      {id: 'catalog-only-model', context_window: 32768},
    ]}},
  ];
  let directoryIndex = 0;
  const server = createServer((req, res) => {void (async () => {
    const receipt: Receipt = {id: receipts.length, method: req.method, path: req.url,
      credentialMatched: req.headers.authorization === 'Bearer ' + token, cookieAbsent: req.headers.cookie === undefined};
    receipts.push(receipt);
    assert.ok(receipt.credentialMatched); assert.ok(receipt.cookieAbsent);
    if (req.method === 'GET') {
      assert.equal(req.url, '/v1/models');
      const catalog = catalogs[directoryIndex++]; assert.ok(catalog, 'Unexpected directory request');
      Object.assign(receipt, {kind: catalog.kind, status: catalog.status, catalogIds: catalog.body.data?.map(row => row.id)});
      res.writeHead(catalog.status, {'content-type': 'application/json'}).end(JSON.stringify(catalog.body));
      return;
    }
    assert.equal(req.method, 'POST'); assert.equal(req.url, '/v1/chat/completions');
    const parts: Buffer[] = []; let size = 0;
    for await (const part of req) {size += part.length; assert.ok(size < 512 * 1024); parts.push(part);}
    const body = JSON.parse(Buffer.concat(parts, size).toString('utf8'));
    const marker = body.messages.filter((row: {role: string}) => row.role === 'user')
      .map((row: {content: string | {type: string; text?: string}[]}) => typeof row.content === 'string' ? row.content
        : row.content.filter(part => part.type === 'text').map(part => part.text).join(''))
      .findLast((text: string) => text.startsWith('F071-'));
    assert.equal(body.model, 'owned-valid-model'); assert.equal(body.stream, true);
    assert.equal(body.max_tokens ?? body.max_completion_tokens, 93); assert.match(marker, /^F071-/);
    const reply = 'Ack ' + marker;
    Object.assign(receipt, {model: body.model, stream: body.stream, maxTokens: body.max_tokens ?? body.max_completion_tokens, marker, reply, status: 200});
    const chunk = (delta: object, finish_reason: string | null) => 'data: ' + JSON.stringify({id: 'owned-' + receipt.id,
      object: 'chat.completion.chunk', created: 1700000000, model: body.model, choices: [{index: 0, delta, finish_reason}]}) + '\n\n';
    res.writeHead(200, {'content-type': 'text/event-stream'}).end(chunk({role: 'assistant', content: reply}, null) + chunk({}, 'stop') + 'data: [DONE]\n\n');
  })().catch(error => {receiverErrors.push(error instanceof Error ? error.message : String(error)); if (!res.headersSent) res.writeHead(400); res.end();});});
  const commands: object[] = [];
  try {
    const listening = once(server, 'listening'); server.listen(0, '127.0.0.1'); await listening;
    const address = server.address(); assert.ok(address && typeof address !== 'string');
    const origin = 'http://127.0.0.1:' + address.port;
    await writeFile(fixturePath, JSON.stringify({origin, token}), {mode: 0o600});
    const sourceHashes: Record<string, string> = {};
    for (const path of ['./modelscope-empty-catalog.test.ts', './modelscope-empty-catalog-host.mjs',
      '../src/index.ts', '../src/providers.ts', '../src/store.ts', '../src/catalog.ts', '../src/native-catalog.ts', '../src/accounting.ts',
      '../dist/index.js', '../dist/providers.js', '../dist/store.js', '../dist/catalog.js', '../dist/native-catalog.js', '../dist/accounting.js',
      '../../../test/context-host.mjs', '../../workspace/dist/index.js']) sourceHashes[path] = hash(await readFile(new URL(path, import.meta.url)));
    await output('inputs-before-test.json', {sourceHashes, binary, origin});
    async function run(mode: 'hot' | 'cold', scope?: unknown) {
      const args = [fileURLToPath(new URL('./modelscope-empty-catalog-host.mjs', import.meta.url)), mode, fixturePath,
        ...(scope ? [JSON.stringify(scope)] : [])];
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
      const lines = result.stdout.split('\n').filter(line => line.startsWith('GXDE_F071 ')); expect(lines).toHaveLength(1);
      return JSON.parse(lines[0]!.slice('GXDE_F071 '.length));
    }
    const hot = await run('hot'), cold = await run('cold', hot.scope);
    expect(receiverErrors).toEqual([]); expect(directoryIndex).toBe(3);
    expect(hot.pid).not.toBe(cold.pid); expect(cold.scope).toEqual(hot.scope);
    expect(cold.restored.account).toEqual(hot.persisted.account); expect(cold.restored.route).toEqual(hot.persisted.route);
    expect(cold.restored.selected).toEqual(hot.persisted.selected); expect(cold.restored.nativeConfig).toEqual(hot.persisted.nativeConfig);
    expect(cold.restored.store).toEqual(hot.persisted.store); expect(cold.restored.profile.sha256).toBe(hot.persisted.profile.sha256);
    expect(cold.restored.selected.model).not.toBe(cold.bootDefault.model);
    expect(cold.runtime).toEqual(hot.runtime); expect(hot.blockedOperations + cold.blockedOperations).toBe(0);
    const gets = receipts.filter(row => row.method === 'GET'), posts = receipts.filter(row => row.method === 'POST');
    expect(gets.map(row => [row.kind, row.status, row.catalogIds ?? null])).toEqual([
      ['empty', 200, []], ['request-failed', 503, null], ['nonempty', 200, ['owned-valid-model', 'catalog-only-model']],
    ]);
    expect(hot.cases.empty.after).toEqual(hot.cases.empty.before);
    expect(hot.cases['request-failed'].after).toEqual(hot.cases['request-failed'].before);
    const turns = [...hot.turns, ...cold.turns];
    expect(turns.map(turn => turn.label)).toEqual(['seed', 'after-empty', 'after-request-failed', 'cold-before-control', 'after-nonempty']);
    expect(posts).toHaveLength(turns.length);
    for (const turn of turns) {
      const received = posts.filter(row => row.marker === turn.marker); expect(received).toHaveLength(1);
      expect(received[0]).toMatchObject({model: 'owned-valid-model', maxTokens: 93, stream: true, credentialMatched: true, cookieAbsent: true, status: 200});
      expect(turn.config).toEqual({provider: 'owned-modelscope', model: 'owned-valid-model', maxTokens: 93});
      expect(turn.terminal).toBe('completed');
    }
    const proof = {feature: 'F071', hot, cold, receipts, receiverErrors, commands, sourceHashes,
      limits: ['Configured ModelScope-labelled OpenAI-compatible account, owned loopback and synthetic credential only; no vendor availability or entitlement claim.',
        'Trusted AccountCost service, native settings, persisted session and real native model requests; not an authenticated account-admin RPC or Qt editor.',
        'The nonempty control updates the account catalog only; it does not claim automatic synchronization into native adapter models.']};
    expect(JSON.stringify(proof)).not.toContain(token);
    await output('proof.json', proof);
  } finally {
    await output('receipts.json', {catalogResponses: catalogs, receipts, receiverErrors});
    if (server.listening) {const closed = Promise.withResolvers<void>(); server.close(() => closed.resolve()); server.closeAllConnections(); await closed.promise;}
    await rm(root, {recursive: true, force: true});
  }
}, 35000);
