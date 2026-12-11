// Only owned HTTP replies are synthetic. The two Host processes and their persisted session are native.
import {fork} from 'node:child_process';
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {lstat, readFile, readdir, readlink, realpath, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {networkInterfaces} from 'node:os';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {isDeepStrictEqual} from 'node:util';

const OUT = '/mnt/run/observations.json', BOUNDARY = '/mnt/run/f092-boundary.json';
const RUNTIME = '716ea878cbe3cd181a4208de9a329336c2c5e5f6';
const BASELINE = '59d08f21001601a06dbe73b4765af09e9245c195';
const MODEL = 'owned-shared-model', SEARCH_MODEL = 'owned-search-model';
const RATE_LIMIT = 'F092_SYNTHETIC_MESSAGES_RATE_LIMIT';
const names = ['alpha', 'beta', 'messages', 'api'];
const labels = {hot:['before-search', 'after-search', 'after-hot-normal'], cold:['cold-read', 'after-cold-normal']};
const order = ['search-call', 'messages-429', 'search-followup', 'hot-normal', 'cold-normal'];
const selected = process.argv[2] ?? 'beta';
const digest = value => createHash('sha256').update(value).digest('hex');
const isHash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const sessionIdOK = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,160}$/.test(value);
const report = {schema:'f092-native-search-account-v1', status:'FAIL', selected:names.slice(0, 2).includes(selected) ? selected : null,
  hot:null, cold:null, exits:{hot:{started:false, exitObserved:false, code:null, signal:null, closed:false}, cold:{started:false, exitObserved:false, code:null, signal:null, closed:false}},
  wire:{receivers:{}, records:[], checkpoints:[], drain:[]}};
const receivers = [], checkpointSnapshots = new Map();
let stage = 'boundary', canWrite = false, boundary, hostPath, keys, markers, origins, baselineProcesses;
let activeChild, window = 'closed', cursor = 0, sessionId, firstAccountsHash, followupErrorHash, totalTimer;
let currentStop = () => {}, failure;

class Fault extends Error {
  constructor(control) { super(control); this.control = control; }
}
function require(condition, control) { if (!condition) throw new Fault(control); }
function recordFailure(error, atStage = stage) {
  failure ??= {stage:atStage, control:error instanceof Fault ? error.control : 'unexpected-error'};
  currentStop();
}
function healthy() { if (failure) throw new Fault('earlier-failure'); }
async function fileDigest(path) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  return hash.digest('hex');
}
async function processes() {
  const rows = new Map();
  for (const name of await readdir('/proc')) {
    if (!/^\d+$/.test(name)) continue;
    let text;
    try { text = await readFile('/proc/' + name + '/stat', 'utf8'); }
    catch (error) { if (error.code === 'ENOENT' || error.code === 'ESRCH') continue; throw error; }
    const fields = text.slice(text.lastIndexOf(')') + 2).split(' ');
    require(fields.length > 19 && /^\d+$/.test(fields[19]), 'process-stat-shape');
    rows.set(Number(name), fields[19]);
  }
  return rows;
}
async function noLingeringProcesses() {
  // This checks survivors in the admitted PID namespace, not short-lived stock startup probes.
  const current = await processes();
  require([...current].every(([pid, start]) => baselineProcesses.get(pid) === start), 'lingering-experiment-process');
}
async function admit() {
  const out = await lstat('/mnt/run');
  require(out.isDirectory() && !out.isSymbolicLink() && out.uid === process.getuid() && (out.mode & 0o777) === 0o700, 'output-ownership');
  canWrite = true;
  require(process.platform === 'linux' && process.version === 'v24.12.0', 'runtime-version');
  require(process.argv.length <= 3 && ['alpha', 'beta'].includes(selected), 'selection');
  require(process.getuid() === 1000 && process.geteuid() === 1000 && process.getgid() === 1000 && process.getegid() === 1000, 'runtime-identity');
  require(process.env.F092_BOUNDARY === BOUNDARY, 'parent-gate-required');
  const info = await lstat(BOUNDARY);
  require(info.isFile() && !info.isSymbolicLink() && info.uid === 1000 && (info.mode & 0o077) === 0 && info.size < 65536, 'gate-file');
  boundary = JSON.parse(await readFile(BOUNDARY, 'utf8'));
  require(boundary.schema === 'f092-isolated-headless-v1' && boundary.isolated === true && boundary.selected === selected &&
    boundary.uid === 1000 && boundary.runtimeSource === RUNTIME && boundary.sourceBaseline === BASELINE, 'gate-binding');
  const home = boundary.privateHome;
  require(typeof home === 'string' && /^\/tmp\/f092-home-[A-Za-z0-9_-]+$/.test(home), 'private-home');
  require(await realpath(home) === home && process.cwd() === home && process.env.HOME === home && process.env.USERPROFILE === home, 'home-binding');
  const homeInfo = await lstat(home);
  require(homeInfo.isDirectory() && homeInfo.uid === 1000 && (homeInfo.mode & 0o777) === 0o700, 'home-permissions');
  for (const [name, suffix] of Object.entries({DSH_HOME:'dsh', DSH_AGENTS_HOME:'agents', XDG_RUNTIME_DIR:'runtime',
    XDG_CACHE_HOME:'cache', XDG_CONFIG_HOME:'config', XDG_DATA_HOME:'data', XDG_STATE_HOME:'state', TMPDIR:'tmp'})) {
    require(process.env[name] === join(home, suffix) && (await readdir(join(home, suffix))).length === 0, 'fresh-profile');
  }
  require((await readdir(join(home, 'workspace'))).length === 0, 'fresh-workspace');
  for (const name of ['net', 'mnt', 'pid']) require(boundary.namespaces?.[name] === await readlink('/proc/self/ns/' + name), 'namespace-binding');
  require(await readlink('/proc/1/ns/pid') === boundary.namespaces.pid, 'private-proc');
  require(isDeepStrictEqual(boundary.interfaces, ['lo']) && isDeepStrictEqual(Object.keys(networkInterfaces()), ['lo']), 'loopback-only');
  require(!Object.keys(process.env).some(name => /(?:_proxy|_api_key|_access_token)$/i.test(name)) &&
    !['NODE_OPTIONS', 'NODE_PATH', 'LD_PRELOAD', 'DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'SSH_AUTH_SOCK', 'DSH_WEB_SEARCH_PROVIDER'].some(name => process.env[name]), 'ambient-inputs');
  require(await realpath(process.execPath) === await realpath('/mnt/host/node_modules/node/bin/node'), 'installed-node');
  const self = await realpath(fileURLToPath(import.meta.url)), directory = dirname(self);
  require(directory === '/mnt/cases' || directory.startsWith('/mnt/cases/'), 'case-location');
  hostPath = await realpath(fileURLToPath(new URL('./host.mjs', import.meta.url)));
  require(dirname(hostPath) === directory, 'adjacent-host');
  for (const name of ['run.mjs', 'host.mjs', 'replay.py']) {
    require(isHash(boundary.inputSha256?.[name]) && await fileDigest(join(directory, name)) === boundary.inputSha256[name], 'case-digest');
  }
  baselineProcesses = await processes();
  report.boundary = {schema:boundary.schema, runtimeSource:RUNTIME, sourceBaseline:BASELINE, matched:true,
    inputSha256:Object.fromEntries(['run.mjs', 'host.mjs', 'replay.py'].map(name => [name, boundary.inputSha256[name]])),
    loopbackOnly:true, ephemeralHome:true};
}
function counters() {
  return Object.fromEntries(receivers.map(({name, summary}) => [name, {requests:summary.requests, connections:summary.connections,
    finished:summary.finished, rejected:summary.rejected, active:summary.active}]));
}
function expectedCounts(chats, searches) {
  return {alpha:selected === 'alpha' ? chats : 0, beta:selected === 'beta' ? chats : 0, messages:searches, api:0};
}
function checkCounts(actual, expected) {
  require(Object.keys(actual).length === 4, 'receiver-count');
  for (const name of names) {
    require(actual[name].requests === expected[name] && actual[name].finished === expected[name] &&
      actual[name].rejected === 0 && actual[name].active === 0, 'checkpoint-wire-count');
    // Every owned response closes its connection; even an idle extra connection must be accounted for.
    require(actual[name].connections === expected[name], 'unexpected-connection-count');
  }
}
function textOf(content) {
  if (typeof content === 'string') return content;
  if (content === null || content === undefined) return '';
  require(Array.isArray(content) && content.every(part => part?.type === 'text' && typeof part.text === 'string'), 'message-text-shape');
  return content.map(part => part.text).join('');
}
function actualPrompt(messages) {
  require(Array.isArray(messages) && messages.length > 0, 'model-messages');
  const positions = {}, prompts = {search:markers.searchPrompt, hot:markers.hotPrompt, cold:markers.coldPrompt};
  let latest;
  for (let index = 0; index < messages.length; index++) {
    const message = messages[index];
    require(message && typeof message === 'object', 'model-message-shape');
    if (message.role !== 'user') continue;
    // The stock agent also emits context as user-role messages. Only exact, unique markers are
    // our submitted prompts; the durable RPC request IDs and phase-specific order are checked separately.
    const text = textOf(message.content);
    for (const [label, marker] of Object.entries(prompts)) {
      if (!text.includes(marker)) continue;
      require(text === marker && positions[label] === undefined, 'ambiguous-prompt');
      positions[label] = index;
      latest = {label, index, promptSha256:digest(text)};
    }
  }
  require(latest && positions.search !== undefined, 'latest-owned-prompt');
  return {...latest, positions};
}
function toolError(messages, start, end) {
  const suffix = messages.slice(start + 1, end), calls = suffix.filter(message => message.role === 'assistant' && message.tool_calls?.length);
  const results = suffix.filter(message => message.role === 'tool');
  require(calls.length === 1 && calls[0].tool_calls.length === 1 && results.length === 1, 'single-native-tool-result');
  const call = calls[0].tool_calls[0], result = results[0];
  require(call.type === 'function' && call.id === markers.callId && call.function?.name === 'web_search', 'native-tool-call');
  require(typeof call.function.arguments === 'string' && isDeepStrictEqual(JSON.parse(call.function.arguments), {queries:[markers.query]}), 'native-tool-arguments');
  require(result.tool_call_id === call.id && suffix.indexOf(result) > suffix.indexOf(calls[0]), 'tool-result-correlation');
  const error = textOf(result.content);
  require(error.includes('DeepSeek API error (HTTP 429)') && error.includes(RATE_LIMIT) &&
    error.includes(origins.messages + '/anthropic/v1/messages'), 'real-upstream-error');
  require(!/"(?:results|sources)"\s*:\s*\[\s*\]|no (?:search )?results/i.test(error), 'not-empty-success');
  const sha256 = digest(error);
  if (followupErrorHash) require(sha256 === followupErrorHash, 'retained-tool-error');
  return sha256;
}
function hasReply(messages, start, end, reply) {
  return messages.slice(start + 1, end).some(message => message.role === 'assistant' && textOf(message.content) === reply);
}
function classifyModel(body) {
  require(body.model === MODEL && body.stream === true, 'selected-model-schema');
  const {label, index, positions, promptSha256} = actualPrompt(body.messages);
  require(Array.isArray(body.tools) && body.tools.some(tool => tool.type === 'function' && tool.function?.name === 'web_search'), 'native-search-tool-visible');
  let kind, errorSha256;
  if (label === 'search') {
    require(positions.hot === undefined && positions.cold === undefined, 'search-history');
    const suffix = body.messages.slice(index + 1);
    if (!suffix.some(message => message.role === 'tool' || message.tool_calls?.length)) {
      kind = 'search-call';
      require(!suffix.some(message => message.role === 'assistant'), 'initial-search-prompt');
    } else {
      kind = 'search-followup';
      errorSha256 = toolError(body.messages, index, body.messages.length);
      followupErrorHash ??= errorSha256;
      require(!hasReply(body.messages, index, body.messages.length, markers.toolReply), 'fresh-followup');
    }
  } else {
    require(positions.hot > positions.search && (label === 'hot' ? positions.cold === undefined : positions.cold > positions.hot), 'normal-history-order');
    require(!body.messages.slice(index + 1).some(message => message.role === 'assistant' || message.role === 'tool'), 'fresh-normal-prompt');
    errorSha256 = toolError(body.messages, positions.search, positions.hot);
    require(hasReply(body.messages, positions.search, positions.hot, markers.toolReply), 'retained-search-reply');
    if (label === 'cold') require(hasReply(body.messages, positions.hot, positions.cold, markers.hotReply), 'retained-hot-reply');
    kind = label + '-normal';
  }
  return {kind, promptSha256, ...(errorSha256 ? {toolErrorSha256:errorSha256, toolCallMatched:true, http429Matched:true, nonemptyError:true} : {})};
}
function nextRequest(kind) {
  require(order[cursor] === kind, 'request-chronology');
  require(window === (kind === 'hot-normal' ? 'hot-normal' : kind === 'cold-normal' ? 'cold-normal' : 'search'), 'request-window');
  cursor++;
}
function sendSSE(response, record) {
  const id = 'f092-' + randomUUID();
  response.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store', connection:'close'});
  const frame = (delta, finish_reason) => response.write('data: ' + JSON.stringify({id, object:'chat.completion.chunk', created:1, model:MODEL,
    choices:[{index:0, delta, finish_reason}]}) + '\n\n');
  if (record.kind === 'search-call') {
    const call = {index:0, id:markers.callId, type:'function', function:{name:'web_search', arguments:JSON.stringify({queries:[markers.query]})}};
    record.replySha256 = digest(JSON.stringify(call)); record.replyKind = 'tool-call';
    frame({role:'assistant', content:null, tool_calls:[call]}, null);
    frame({}, 'tool_calls');
  } else {
    const reply = markers[record.kind === 'search-followup' ? 'toolReply' : record.kind === 'hot-normal' ? 'hotReply' : 'coldReply'];
    record.replySha256 = digest(reply); record.replyKind = 'text';
    frame({role:'assistant', content:reply}, null);
    frame({}, 'stop');
  }
  record.status = 200;
  response.end('data: [DONE]\n\n');
}
async function receive(receiver, request, response, record) {
  const {name, summary} = receiver;
  require(!failure && ['search', 'hot-normal', 'cold-normal'].includes(window), 'request-outside-prompt');
  require(request.socket.remoteAddress === '127.0.0.1' && request.socket.localAddress === '127.0.0.1', 'loopback-peer');
  const path = name === 'messages' ? '/anthropic/v1/messages' : name === 'api' ? '/v1/tools/search' : '/v1/chat/completions';
  record.endpointMatched = request.method === 'POST' && request.url === path;
  record.credentialMatched = request.headers.authorization === 'Bearer ' + keys[name];
  record.apiKeyMatched = name === 'messages' ? request.headers['x-api-key'] === keys.messages : request.headers['x-api-key'] === undefined;
  require(record.endpointMatched && record.credentialMatched && record.apiKeyMatched, 'endpoint-or-credential');
  require(request.headers.cookie === undefined && request.headers['x-dsh-auth-token'] === undefined &&
    request.headers.host === '127.0.0.1:' + summary.port && /^application\/json(?:;|$)/i.test(request.headers['content-type'] ?? ''), 'request-headers');
  let bearerCount = 0, apiKeyCount = 0;
  for (let index = 0; index < request.rawHeaders.length; index += 2) {
    const header = request.rawHeaders[index].toLowerCase(), value = request.rawHeaders[index + 1];
    if (header === 'authorization') bearerCount++;
    if (header === 'x-api-key') apiKeyCount++;
    require(Object.entries(keys).every(([account, key]) => !value.includes(key) ||
      (account === name && (header === 'authorization' || (name === 'messages' && header === 'x-api-key')))), 'cross-account-credential');
  }
  require(bearerCount === 1 && apiKeyCount === (name === 'messages' ? 1 : 0), 'duplicate-auth-header');
  record.credentialsIsolated = true;
  require(name === selected || name === 'messages', 'unselected-receiver');
  const chunks = []; let size = 0;
  for await (const chunk of request) { size += chunk.length; require(size <= 262144, 'request-size'); chunks.push(chunk); }
  const raw = Buffer.concat(chunks, size).toString('utf8');
  require(Object.values(keys).every(key => !raw.includes(key)), 'credential-in-body');
  const body = JSON.parse(raw);
  require(body && typeof body === 'object' && !Array.isArray(body), 'request-json');
  if (name === 'messages') {
    require(body.model === SEARCH_MODEL && Number.isInteger(body.max_tokens) && body.max_tokens > 0 &&
      isDeepStrictEqual(body.tools, [{type:'web_search_20250305', name:'web_search', max_uses:1}]) &&
      isDeepStrictEqual(body.thinking, {type:'disabled'}) && isDeepStrictEqual(body.messages,
        [{role:'user', content:[{type:'text', text:'Perform a web search for the query: ' + markers.query}]}]), 'messages-native-schema');
    record.kind = 'messages-429'; record.modelMatched = true; record.querySha256 = digest(markers.query);
    record.promptSha256 = digest(body.messages[0].content[0].text);
    nextRequest(record.kind);
    const reply = JSON.stringify({error:{message:RATE_LIMIT}});
    record.status = 429; record.replyKind = 'upstream-error'; record.replySha256 = digest(reply);
    response.writeHead(429, {'content-type':'application/json', 'cache-control':'no-store', connection:'close'});
    response.end(reply);
  } else {
    Object.assign(record, classifyModel(body), {modelMatched:true});
    nextRequest(record.kind);
    sendSSE(response, record);
  }
}
async function listen(name) {
  const summary = {account:name, provider:name === 'alpha' || name === 'beta' ? 'f092-' + name : name === 'messages' ? 'deepseek-messages' : 'deepseek-search-api',
    credentialRef:'F092_' + name.toUpperCase() + '_KEY', auth:name === 'messages' ? 'bearer-and-api-key' : 'bearer',
    port:null, requests:0, connections:0, rejected:0, finished:0, active:0, lateConnections:0, lateRequests:0, closed:false};
  const sockets = new Set(), receiver = {name, summary, sockets};
  const server = createServer((request, response) => {
    summary.requests++; summary.active++;
    if (window === 'closed' || window === 'drain') summary.lateRequests++;
    const record = {receiver:name, account:name, provider:summary.provider, credentialRef:summary.credentialRef, port:summary.port,
      endpointMatched:false, credentialMatched:false, apiKeyMatched:false, modelMatched:false, finished:false};
    report.wire.records.push(record);
    let settled = false;
    const complete = finished => {
      if (settled) return;
      settled = true; summary.active--;
      if (finished) { record.finished = true; summary.finished++; }
      else recordFailure(new Fault('response-not-finished'), 'wire-' + name);
    };
    response.once('finish', () => complete(true));
    response.once('close', () => complete(response.writableFinished));
    response.once('error', () => recordFailure(new Fault('response-error'), 'wire-' + name));
    request.once('error', () => recordFailure(new Fault('request-error'), 'wire-' + name));
    void receive(receiver, request, response, record).catch(error => {
      summary.rejected++; record.rejected = true;
      recordFailure(error, 'wire-' + name);
      request.destroy(); response.destroy();
    });
  });
  receiver.server = server;
  receivers.push(receiver); report.wire.receivers[name] = summary;
  server.on('connection', socket => {
    sockets.add(socket); summary.connections++;
    socket.once('close', () => sockets.delete(socket));
    socket.on('error', () => recordFailure(new Fault('socket-error'), 'wire-' + name));
    if (window === 'closed' || window === 'drain') summary.lateConnections++;
    if (!['search', 'hot-normal', 'cold-normal'].includes(window) || (name !== selected && name !== 'messages')) {
      recordFailure(new Fault('unexpected-connection'), 'wire-' + name); socket.destroy();
    }
  });
  server.on('clientError', (_error, socket) => { summary.rejected++; recordFailure(new Fault('http-client-error'), 'wire-' + name); socket.destroy(); });
  for (const event of ['upgrade', 'connect']) server.on(event, (_request, socket) => {
    summary.rejected++; recordFailure(new Fault('unsupported-http-mode'), 'wire-' + name); socket.destroy();
  });
  server.on('error', () => recordFailure(new Fault('receiver-error'), 'wire-' + name));
  server.requestTimeout = 5000; server.headersTimeout = 5000; server.setTimeout(5000, socket => {
    recordFailure(new Fault('receiver-timeout'), 'wire-' + name); socket.destroy();
  });
  await new Promise((resolve, reject) => {
    const failed = () => reject(new Fault('listener-start'));
    server.once('error', failed);
    server.listen(0, '127.0.0.1', () => { server.off('error', failed); resolve(); });
  });
  summary.port = server.address().port;
  return 'http://127.0.0.1:' + summary.port;
}
function safeData(value, depth = 0) {
  require(depth < 20, 'result-depth');
  if (value === null || typeof value === 'boolean' || (typeof value === 'number' && Number.isFinite(value))) return;
  if (typeof value === 'string') {
    require(value.length <= 512 && !/[\r\n\x00-\x1f]/.test(value) &&
      !Object.values(keys).some(secret => value.includes(secret)) &&
      !Object.entries(markers).some(([name, marker]) => name !== 'callId' && value.includes(marker)), 'unsafe-result-string');
    if (value.includes('://')) require(Object.values(origins).some(origin => value === origin || value.startsWith(origin + '/')), 'nonowned-result-url');
    return;
  }
  require(value && typeof value === 'object', 'result-value');
  if (Array.isArray(value)) { require(value.length <= 512, 'result-array'); for (const item of value) safeData(item, depth + 1); return; }
  for (const [name, item] of Object.entries(value)) {
    require(/^[A-Za-z0-9_-]{1,80}$/.test(name) && !Object.values(keys).some(secret => name.includes(secret)) &&
      !/^(?:keys|headers|authorization|cookie|body|messages|raw|profile|stack|apiKey|secret|password|token|content|prompt|reply|text)$/i.test(name), 'unsafe-result-field');
    safeData(item, depth + 1);
  }
}
function snapshotOK(snapshot, label) {
  safeData(snapshot);
  require(isDeepStrictEqual(snapshot.route, {provider:'f092-' + selected, model:MODEL}) && isHash(snapshot.accountsSha256), 'snapshot-account-route');
  require(Number.isSafeInteger(snapshot.events?.count) && snapshot.events.count >= 0 && isHash(snapshot.events.sha256), 'snapshot-event-digest');
  firstAccountsHash ??= snapshot.accountsSha256;
  require(snapshot.accountsSha256 === firstAccountsHash, 'account-config-drift');
  const completed = {'before-search':0, 'after-search':1, 'after-hot-normal':2, 'cold-read':2, 'after-cold-normal':3}[label];
  require(isDeepStrictEqual(snapshot.configuration?.providerOrder, ['f092-alpha', 'f092-beta']), 'account-order');
  require(isDeepStrictEqual(snapshot.availability?.accounts, ['alpha', 'beta'].map(account => ({provider:'f092-' + account,
    model:MODEL, credentialRef:'F092_' + account.toUpperCase() + '_KEY', configured:true}))), 'accounts-ready');
  require(isDeepStrictEqual(snapshot.availability?.search, [['deepseek-official', 'F092_MESSAGES_KEY'], ['deepseek-search-api', 'F092_API_KEY']]
    .map(([id, credentialRef]) => ({id, credentialRef, available:true, ready:true, configured:true}))), 'searches-ready');
  require(Array.isArray(snapshot.turns) && snapshot.turns.length === completed &&
    snapshot.nativeToolResults === (label.startsWith('after-') && label !== 'after-cold-normal' ? 1 : 0), 'native-tool-execution-count');
  for (let index = 0; index < completed; index++) {
    const kind = ['search-call', 'hot-normal', 'cold-normal'][index], turn = snapshot.turns[index];
    const prompt = report.wire.records.find(record => record.kind === kind);
    const reply = report.wire.records.find(record => record.kind === (index === 0 ? 'search-followup' : kind));
    require(prompt && reply && turn.promptSha256 === prompt.promptSha256 && turn.replySha256 === reply.replySha256 &&
      turn.reason === 'completed', 'native-wire-turn-binding');
  }
  if (completed) {
    const search = snapshot.search;
    require(search?.callId === markers.callId && search.tool === 'web_search' && search.querySha256 === digest(markers.query) &&
      search.request?.endpoint === origins.messages + '/anthropic/v1/messages' && search.request.model === SEARCH_MODEL &&
      search.request.maxUses === 1 && search.error?.name === 'WebError' && search.error.code === 'WEB_PROVIDER_ERROR' &&
      search.error.isError === true && search.error.http429InContent === true && search.error.emptySuccess === false &&
      isHash(search.error.contentSha256), 'native-search-error');
  } else require(snapshot.search === null, 'unexecuted-search');
  require(snapshot.state?.running === false && snapshot.state.pendingInput === 0 &&
    (snapshot.state.queued === 0 || snapshot.state.queued === null), 'idle-checkpoint');
  if (label === 'cold-read') {
    const hot = checkpointSnapshots.get('after-hot-normal');
    require(hot && isDeepStrictEqual(snapshot.events, hot.events) && isDeepStrictEqual(snapshot.route, hot.route) &&
      snapshot.accountsSha256 === hot.accountsSha256, 'cold-prefix-replay');
  } else {
    const previousLabel = {'after-search':'before-search', 'after-hot-normal':'after-search', 'after-cold-normal':'cold-read'}[label];
    if (previousLabel) require(snapshot.events.count > checkpointSnapshots.get(previousLabel).events.count, 'native-events-advanced');
  }
}
async function runChild(phase) {
  stage = phase + '-child'; healthy();
  let child, timer, forceTimer, reapTimer, result, next = 0, busy = false, exited = false, closed = false;
  const exit = report.exits[phase];
  const done = new Promise(resolve => {
    child = fork(hostPath, [], {execPath:process.execPath, execArgv:[], cwd:boundary.privateHome, env:{...process.env},
      stdio:['ignore', 'ignore', 'ignore', 'ipc'], serialization:'json'});
    activeChild = child;
    currentStop = () => {
      if (closed || forceTimer) return;
      if (!exited) child.kill('SIGTERM');
      forceTimer = setTimeout(() => { if (!exited) child.kill('SIGKILL'); }, 1000);
      reapTimer = setTimeout(() => {
        if (closed) return;
        exit.shutdownTimedOut = true;
        recordFailure(new Fault('child-shutdown-timeout'), phase + '-child');
        if (child.connected) child.disconnect();
        child.unref(); resolve();
      }, 3000);
    };
    timer = setTimeout(() => recordFailure(new Fault('child-timeout'), phase + '-child'), phase === 'hot' ? 35000 : 22000);
    child.once('spawn', () => {
      exit.started = true; exit.pid = child.pid;
      const setup = {phase, selected, origins, markers, ...(phase === 'hot' ? {keys} : {sessionId})};
      child.send(setup, error => { if (error) recordFailure(new Fault('setup-ipc'), phase + '-child'); });
    });
    child.on('error', () => recordFailure(new Fault('child-process-error'), phase + '-child'));
    child.on('message', message => {
      if (busy || result || exited || failure) { recordFailure(new Fault('unexpected-child-message'), phase + '-child'); return; }
      busy = true;
      try {
        require(message && typeof message === 'object' && !Array.isArray(message), 'ipc-shape');
        if (message.kind === 'failed') {
          const at = Number.isSafeInteger(message.at) && message.at > 0 ? message.at : undefined;
          // The child already disposed and is reporting its own failure. A SIGTERM here can overwrite its exit status.
          failure ??= {stage:phase + '-child',control:'host-failed'};
          if (/^[a-z][a-z0-9-]{0,63}$/.test(message.stage ?? '') && !Object.values(keys).some(secret => message.stage.includes(secret))) failure.hostStage = message.stage;
          if (at) failure.at = at;
        } else if (message.kind === 'checkpoint') {
          const {label, snapshot} = message;
          require(label === labels[phase][next] && sessionIdOK(message.sessionId), 'checkpoint-order');
          sessionId ??= message.sessionId;
          require(message.sessionId === sessionId, 'checkpoint-session');
          const actual = counters(), expected = label === 'before-search' ? expectedCounts(0, 0) : label === 'after-search' ? expectedCounts(2, 1) :
            label === 'after-cold-normal' ? expectedCounts(4, 1) : expectedCounts(3, 1);
          checkCounts(actual, expected); snapshotOK(snapshot, label);
          if (label === 'cold-read') {
            const hot = report.wire.drain.find(row => row.label === 'after-hot-exit');
            require(hot && isDeepStrictEqual(actual, hot.after), 'cold-read-zero-wire');
          }
          checkpointSnapshots.set(label, snapshot);
          report.wire.checkpoints.push({phase, label, sessionId, counters:actual, snapshot,
            ...(label === 'cold-read' ? {durableHotPrefixMatched:true, zeroWireSinceHotExit:true} : {})});
          next++;
          window = label === 'before-search' ? 'search' : label === 'after-search' ? 'hot-normal' : label === 'cold-read' ? 'cold-normal' : 'closed';
          busy = false;
          child.send({kind:'continue', label}, error => { if (error) recordFailure(new Fault('continue-ipc'), phase + '-child'); });
          return;
        } else if (message.kind === 'result') {
          require(next === labels[phase].length && message.data?.phase === phase && message.data.selected === selected &&
            message.data.sessionId === sessionId && message.data.disposed === true &&
            (phase === 'hot' ? message.data.settingsWrite?.ns === 'web' && message.data.settingsWrite.searchProvider === 'deepseek-official' :
              message.data.settingsWrite === null), 'child-result-contract');
          safeData(message.data);
          require(isDeepStrictEqual(Object.keys(message.data.snapshots ?? {}).sort(), [...labels[phase]].sort()), 'result-snapshots');
          for (const label of labels[phase]) require(isDeepStrictEqual(message.data.snapshots[label], checkpointSnapshots.get(label)), 'checkpoint-result-binding');
          result = message.data; report[phase] = result;
        } else throw new Fault('unknown-ipc-kind');
      } catch (error) { recordFailure(error, phase + '-ipc'); }
      busy = false;
    });
    child.once('exit', (code, signal) => {
      exited = true; exit.exitObserved = true; exit.code = code; exit.signal = signal;
      if (code !== 0 || signal !== null) recordFailure(new Fault('child-exit'), phase + '-child');
      else if (!result) recordFailure(new Fault('missing-child-result'), phase + '-child');
    });
    child.once('close', (code, signal) => {
      closed = true; exit.closed = true; exit.closeCode = code; exit.closeSignal = signal;
      if (!exited || code !== exit.code || signal !== exit.signal || !result || child.connected) recordFailure(new Fault('incomplete-child-close'), phase + '-child');
      clearTimeout(timer); clearTimeout(forceTimer); clearTimeout(reapTimer); resolve();
    });
  });
  try { await done; }
  finally { clearTimeout(timer); clearTimeout(forceTimer); clearTimeout(reapTimer); currentStop = () => {}; activeChild = undefined; }
  require(exited && closed && result && !child.connected, 'child-completion'); healthy();
  return result;
}
async function drain(label, final = false) {
  stage = 'receiver-drain'; window = 'drain';
  const row = {label, before:counters(), after:null, socketsRemaining:null, closed:false};
  report.wire.drain.push(row);
  // Keep listening after the actual child exit, so queued/late connections are failures, not discarded evidence.
  await new Promise(resolve => setTimeout(resolve, 150));
  if (final) {
    await Promise.all(receivers.map(receiver => new Promise(resolve => {
      const {server, sockets, summary} = receiver;
      const timer = setTimeout(() => {
        recordFailure(new Fault('receiver-close-timeout'), 'receiver-drain');
        for (const socket of sockets) socket.destroy();
        server.closeAllConnections();
      }, 1500);
      server.close(error => {
        clearTimeout(timer); summary.closed = !error;
        if (error) recordFailure(new Fault('receiver-close-error'), 'receiver-drain');
        resolve();
      });
      server.closeIdleConnections();
    })));
  }
  row.after = counters(); row.socketsRemaining = receivers.reduce((sum, receiver) => sum + receiver.sockets.size, 0);
  row.closed = final && receivers.every(receiver => receiver.summary.closed);
  require(isDeepStrictEqual(row.before, row.after) && row.socketsRemaining === 0, 'late-wire-or-open-socket');
  require(receivers.every(receiver => receiver.summary.lateConnections === 0 && receiver.summary.lateRequests === 0), 'late-wire');
  await noLingeringProcesses();
  row.noLingeringExperimentProcesses = true;
  window = 'closed'; healthy();
}

const signalHandlers = new Map(['SIGINT', 'SIGTERM', 'SIGHUP'].map(signal => [signal, () => recordFailure(new Fault('runner-signal'), 'runner')]));
for (const [signal, handler] of signalHandlers) process.on(signal, handler);
try {
  await admit();
  totalTimer = setTimeout(() => recordFailure(new Fault('runner-timeout'), 'runner'), 65000);
  keys = Object.fromEntries(names.map(name => [name, randomBytes(32).toString('hex')]));
  markers = Object.fromEntries(['searchPrompt', 'query', 'toolReply', 'hotPrompt', 'hotReply', 'coldPrompt', 'coldReply'].map(name => [name, 'F092_' + name + '_' + randomUUID()]));
  markers.callId = 'call_' + randomUUID().replaceAll('-', '');
  origins = {};
  stage = 'receivers';
  for (const name of names) origins[name] = await listen(name);
  require(new Set(Object.values(origins)).size === 4 && new Set(Object.values(keys)).size === 4, 'independent-accounts');
  report.wire.origins = origins;
  await runChild('hot');
  await drain('after-hot-exit');
  await runChild('cold');
  await drain('after-cold-exit', true);
  require(report.hot.sessionId === report.cold.sessionId && report.exits.hot.pid !== report.exits.cold.pid, 'distinct-lifetimes-same-session');
  require(cursor === order.length && isDeepStrictEqual(report.wire.records.map(row => row.kind), order), 'complete-wire-order');
  checkCounts(counters(), expectedCounts(4, 1));
  require(report.wire.checkpoints.length === 5 && report.wire.records.every(row => row.finished && !row.rejected &&
    row.endpointMatched && row.credentialMatched && row.apiKeyMatched && row.modelMatched), 'complete-wire-proof');
  healthy(); report.status = 'PASS';
} catch (error) {
  recordFailure(error);
} finally {
  clearTimeout(totalTimer);
  if (activeChild) currentStop();
  if (receivers.some(receiver => !receiver.summary.closed)) {
    try { await drain('failure-cleanup', true); }
    catch (error) { recordFailure(error, 'cleanup'); }
  }
  for (const [signal, handler] of signalHandlers) process.off(signal, handler);
  if (failure) { report.status = 'FAIL'; report.failure = failure; }
  report.cleanup = {receiversClosed:receivers.every(receiver => receiver.summary.closed),
    remainingSockets:receivers.reduce((sum, receiver) => sum + receiver.sockets.size, 0),
    childrenClosed:Object.values(report.exits).every(exit => !exit.started || exit.closed),
    processScope:'post-exit-private-namespace-survivors'};
  if (canWrite) {
    try { await writeFile(OUT, JSON.stringify(report, null, 2) + '\n', {flag:'wx', mode:0o600}); }
    catch { report.status = 'FAIL'; }
  }
  process.exitCode = report.status === 'PASS' ? 0 : 1;
}
