#!/usr/bin/env node
import { createHash } from 'node:crypto';
import { Agent as HttpAgent, request as httpRequest } from 'node:http';
import { Agent as HttpsAgent, request as httpsRequest } from 'node:https';

const NAMESPACE = 'gxde-plugin-search-policy';
const URL_BYTES = 4096;
const SECRET_BYTES = 16384;
const FILE_BYTES = 16384;
const RESPONSE_BYTES = 4 * 1024 * 1024;
const DEADLINE_MS = 10000;
const USAGE = `Usage: gxde-search-settings export
       gxde-search-settings import <selected-file.json>
       gxde-search-settings bind <provider> <ref>
       gxde-search-settings unbind <provider>
       gxde-search-settings key-set <ref>
       gxde-search-settings key-unset <ref>
       gxde-search-settings key-status <ref>
       gxde-search-settings --help
Pipe the local DSH browser launch URL on stdin line 1, then EOF.
For key-set only, pipe the secret on stdin line 2 before EOF.
Never put the launch URL or a secret in command arguments. Interactive stdin is refused.
Providers: dashscope, deepseek, exa, perplexity, gemini.
Refs: POSIX names ([A-Za-z_][A-Za-z0-9_]*), at most 128 characters.
`;
const DIAGNOSTICS = {
  arguments: 'Invalid command or arguments.',
  input: 'Invalid private input. Pipe the native loopback launch URL; key-set also requires one secret line.',
  file: 'Invalid selected preferences file. Select a bounded local regular JSON file containing only portable preferences.',
  authentication: 'Local DSH authentication failed.',
  host: 'Local DSH request failed or returned an invalid response.',
  namespace: 'The search settings namespace is unavailable.',
  readonly: 'Local search settings are not writable.',
  conflict: 'Search settings changed concurrently. Re-run the command against the current settings.',
  unavailable: 'Search settings CLI dependencies are unavailable.',
};
class CliFailure extends Error {
  constructor(kind) { super(DIAGNOSTICS[kind]); this.kind = kind; }
}
const fail = kind => { throw new CliFailure(kind); };
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const validRef = value => typeof value === 'string' && value.length <= 128 && /^[A-Za-z_][A-Za-z0-9_]*$/.test(value);
const utf8 = bytes => new TextDecoder('utf-8', { fatal: true }).decode(bytes);

function commandArgs(argv, isSearchProvider) {
  const [command, ...args] = argv;
  const arity = new Map([['export', 0], ['import', 1], ['bind', 2], ['unbind', 1], ['key-set', 1], ['key-unset', 1], ['key-status', 1]]);
  if (arity.get(command) !== args.length || args.some(arg => !arg || arg.length > 4096 || /[\u0000-\u001f\u007f]/u.test(arg))) fail('arguments');
  if ((command === 'bind' || command === 'unbind') && !isSearchProvider(args[0])) fail('arguments');
  if (command === 'bind' && !validRef(args[1])) fail('arguments');
  if (command.startsWith('key-') && !validRef(args[0])) fail('arguments');
  return { command, args };
}

function launchURL(line) {
  // Match the original spelling, before URL normalization can accept numeric aliases,
  // backslashes, userinfo, encoded paths, repeated parameters or dot segments.
  if (!/^https?:\/\/(?:127\.0\.0\.1|\[::1\])(?::[1-9][0-9]{0,4})?\/\?token=[A-Za-z0-9_-]{43}$/.test(line)) fail('input');
  try { return new URL(line); } catch { fail('input'); }
}

async function privateInput(needsSecret) {
  if (process.stdin.isTTY) fail('input');
  const limit = URL_BYTES + 2 + (needsSecret ? SECRET_BYTES + 2 : 0);
  const chunks = [];
  let size = 0;
  const timer = setTimeout(() => process.stdin.destroy(new CliFailure('input')), DEADLINE_MS);
  try {
    for await (const chunk of process.stdin) {
      size += chunk.length;
      if (size > limit) fail('input');
      chunks.push(chunk);
    }
    let text = utf8(chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size));
    if (text.endsWith('\n')) text = text.slice(0, -1);
    const lines = text.split('\n').map(line => line.endsWith('\r') ? line.slice(0, -1) : line);
    if (lines.length !== (needsSecret ? 2 : 1) || Buffer.byteLength(lines[0]) > URL_BYTES) fail('input');
    const url = launchURL(lines[0]);
    const secret = lines[1];
    if (needsSecret && (!secret.trim() || Buffer.byteLength(secret) > SECRET_BYTES || /[\u0000-\u001f\u007f]/u.test(secret))) fail('input');
    return { url, secret };
  } catch { fail('input'); }
  finally { clearTimeout(timer); }
}

async function selectedPreferences(path, validatePreferences) {
  try {
    const { readLocalRegularFile } = await import('@gxde-aios/plugin-kit/local-input');
    return validatePreferences(JSON.parse(utf8(await readLocalRegularFile(path, FILE_BYTES))));
  } catch { fail('file'); }
}

function localClient(url) {
  const secure = url.protocol === 'https:';
  const origin = url.origin;
  // A private core Agent does not inherit the global Agent or environment proxy routing.
  const agent = new (secure ? HttpsAgent : HttpAgent)({ keepAlive: false, proxyEnv: {} });
  const request = secure ? httpsRequest : httpRequest;
  let cookie;
  let sequence = 0;

  function exchange(path, body, login = false) {
    return new Promise((resolve, reject) => {
      const kind = login ? 'authentication' : 'host';
      let req;
      let settled = false;
      const finish = (error, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (error) { req?.destroy(); reject(new CliFailure(kind)); }
        else resolve(value);
      };
      const timer = setTimeout(() => finish(true), DEADLINE_MS);
      try {
        req = request(new URL(path, origin), {
          agent, method: login ? 'GET' : 'POST', maxHeaderSize: 16384,
          rejectUnauthorized: true,
          headers: login ? { Accept: 'text/html' } : {
            Accept: 'application/json', 'Content-Type': 'application/json',
            'Content-Length': Buffer.byteLength(body), Cookie: cookie,
          },
        }, response => {
          const allowed = login ? response.statusCode === 302 || response.statusCode === 303 : response.statusCode === 200;
          if (!allowed || Number(response.headers['content-length']) > RESPONSE_BYTES || response.headers['content-encoding']) {
            response.destroy(); finish(true); return;
          }
          const chunks = [];
          let size = 0;
          response.on('data', chunk => {
            size += chunk.length;
            if (size > RESPONSE_BYTES) { response.destroy(); finish(true); }
            else if (!login) chunks.push(chunk);
          });
          response.once('error', () => finish(true));
          response.once('aborted', () => finish(true));
          response.once('end', () => {
            if (!response.complete) { finish(true); return; }
            finish(false, { headers: response.headers, bytes: login ? undefined : chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, size) });
          });
        });
        req.once('error', () => finish(true));
        req.end(body);
      } catch { finish(true); }
    });
  }

  async function login() {
    const response = await exchange(url.pathname + url.search, undefined, true);
    // Never follow a redirect, including a same-origin one. Only the native clean
    // root redirect establishes this browser-cookie exchange as successful.
    let destination;
    try { destination = new URL(response.headers.location, origin); } catch { fail('authentication'); }
    if (typeof response.headers.location !== 'string' || destination.origin !== origin || destination.pathname !== '/' ||
        destination.search || destination.hash || destination.username || destination.password) fail('authentication');
    const audience = secure ? origin : url.host;
    const name = 'dsh-auth-' + createHash('sha256').update(audience).digest('base64url');
    const cookies = response.headers['set-cookie'];
    if (!Array.isArray(cookies)) fail('authentication');
    for (const entry of cookies) {
      const pair = entry.split(';', 1)[0];
      if (!pair.startsWith(name + '=')) continue;
      if (cookie || pair.length > 4096 || !/^v1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(pair.slice(name.length + 1))) fail('authentication');
      cookie = pair;
    }
    if (!cookie) fail('authentication');
  }

  async function rpc(method, args) {
    if (!cookie || !['settings/describe', 'settings/mutate', 'credentials/describe', 'credentials/set', 'credentials/unset'].includes(method)) fail('host');
    const rpcId = 'search-settings-' + ++sequence;
    const body = JSON.stringify({ type: 'client-request', method, rpcId, payload: { args } });
    const response = await exchange('/api/' + method, body);
    let frame;
    try { frame = JSON.parse(utf8(response.bytes)); } catch { fail('host'); }
    if (!record(frame) || frame.type !== 'server-response' || frame.rpcId !== rpcId || !record(frame.result)) fail('host');
    if (frame.result.ok !== true) {
      if (record(frame.result.error) && frame.result.error.code === 'settings/conflict') fail('conflict');
      fail('host');
    }
    return frame.result.value;
  }

  return { login, rpc, close: () => agent.destroy() };
}

async function searchSettings(client, writing) {
  const description = await client.rpc('settings/describe', {});
  if (!record(description) || typeof description.writable !== 'boolean' || !Array.isArray(description.namespaces)) fail('host');
  let namespace;
  for (const entry of description.namespaces) {
    if (!record(entry) || entry.ns !== NAMESPACE) continue;
    if (namespace) fail('host');
    namespace = entry;
  }
  if (!namespace) fail('namespace');
  if (!record(namespace.value) || !Number.isSafeInteger(namespace.revision) || namespace.revision < 0) fail('host');
  if (writing && !description.writable) fail('readonly');
  return namespace;
}

async function credentialStatus(client, ref) {
  const result = await client.rpc('credentials/describe', { refs: [ref] });
  if (!record(result) || !Object.hasOwn(result, ref)) fail('host');
  const info = result[ref];
  if (!record(info) || typeof info.configured !== 'boolean' || typeof info.writable !== 'boolean') fail('host');
  return { configured: info.configured, writable: info.writable };
}

async function main() {
  const argv = process.argv.slice(2);
  if (argv.length === 1 && argv[0] === '--help') { process.stdout.write(USAGE); return; }
  let preferences;
  try { preferences = await import('./dist/preferences.js'); } catch { fail('unavailable'); }
  const { projectPreferences, validatePreferences, isSearchProvider } = preferences;
  const { command, args } = commandArgs(argv, isSearchProvider);
  if (process.stdin.isTTY) fail('input');
  // Both the selected-file gate and portable-value validation precede all HTTP.
  const imported = command === 'import' ? await selectedPreferences(args[0], validatePreferences) : undefined;
  const input = await privateInput(command === 'key-set');
  const client = localClient(input.url);
  let output;
  try {
    await client.login();
    if (command.startsWith('key-')) {
      if (command === 'key-set') await client.rpc('credentials/set', { ref: args[0], value: input.secret });
      if (command === 'key-unset') await client.rpc('credentials/unset', { ref: args[0] });
      // Unset may expose an ambient Host value. Report what resolves, never claim
      // that deleting one stored key necessarily leaves the reference empty.
      output = await credentialStatus(client, args[0]);
    } else {
      const namespace = await searchSettings(client, command !== 'export');
      if (command === 'export') {
        try { output = projectPreferences(namespace.value); } catch { fail('host'); }
      } else {
        const ops = command === 'import' ? [
          { op: 'set', path: ['provider'], value: imported.provider },
          { op: 'set', path: ['priority'], value: imported.priority },
          { op: 'set', path: ['timeoutMs'], value: imported.timeoutMs },
        ] : [
          { op: 'set', path: ['providers', args[0], 'enabled'], value: command === 'bind' },
          command === 'bind'
            ? { op: 'set', path: ['providers', args[0], 'apiKeyEnv'], value: args[1] }
            : { op: 'unset', path: ['providers', args[0], 'apiKeyEnv'] },
        ];
        const result = await client.rpc('settings/mutate', { ns: NAMESPACE, ops, expectedRevision: namespace.revision });
        if (!record(result) || result.ns !== NAMESPACE || !Number.isSafeInteger(result.revision) || result.revision < namespace.revision) fail('host');
        output = { updated: true };
      }
    }
  } finally { client.close(); }
  process.stdout.write(JSON.stringify(output) + '\n');
}

try { await main(); }
catch (error) {
  const kind = error instanceof CliFailure ? error.kind : 'host';
  const invalid = kind === 'arguments' || kind === 'input' || kind === 'file';
  process.stderr.write(DIAGNOSTICS[kind] + '\n' + (invalid ? USAGE : ''));
  process.exitCode = invalid ? 2 : 1;
}
