// Self-owned HTTP producer/model only. All navigation and snapshots run through the native browser tools.
// Run with installed Node: browser-cancel-receiver.mjs <private-root> <artifact-output>.
// stdin: release-old\n (only after native B input admission), quit\n. No host or browser control endpoint.
import assert from 'node:assert/strict';
import { createHash, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { appendFileSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { MODEL, NAVIGATE, PROVIDER, SNAPSHOT, TOKEN_REF } from './distribution-browser-fixture.mjs';

export const textOf = content => typeof content === 'string' ? content
  : Array.isArray(content) ? content.filter(block => block.type === 'text').map(block => block.text).join('\n') : '';

// Never persist model/system text, credentials, cookies, replay state, or arbitrary error prose.
export function textEvidence(text, markers) {
  return {bytes: Buffer.byteLength(text), sha256: createHash('sha256').update(text).digest('hex'),
    markers: Object.keys(markers).filter(key => text.includes(markers[key]))};
}

export function lastPrompt(messages, prompts, native = false) {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index];
    if (message.role !== 'user' || (native && message.source?.kind !== 'user')) continue;
    const text = textOf(message.content);
    for (const task of ['first', 'next']) if (text === prompts[task]) return {task, index};
  }
  return null;
}

// Only the result paired to this invocation, after the actual B user message, can supply the final text.
export function nextReply(messages, promptIndex, calls, markers) {
  const afterPrompt = messages.slice(promptIndex + 1);
  const resultFor = call => {
    const declarations = afterPrompt.flatMap((message, index) => message.role === 'assistant'
      ? (message.tool_calls ?? []).filter(item => item.id === call.id).map(item => ({item, index})) : []);
    const results = afterPrompt.flatMap((message, index) => message.role === 'tool' && message.tool_call_id === call.id
      ? [{message, index}] : []);
    if (!declarations.length && !results.length) return null;
    assert.equal(declarations.length, 1, 'Next tool must have one matching assistant declaration');
    assert.equal(declarations[0].item.function.name, call.name, 'Next tool declaration has the wrong name');
    assert.equal(declarations[0].item.function.arguments, JSON.stringify(call.args), 'Next tool arguments changed');
    assert.equal(results.length, 1, 'Next tool must have one matching result');
    assert.ok(results[0].index > declarations[0].index, 'Next tool result preceded its declaration');
    return {text: textOf(results[0].message.content), index: results[0].index};
  };
  const navigation = resultFor(calls[0]);
  if (navigation === null) {
    assert.equal(resultFor(calls[1]), null, 'Snapshot cannot precede next navigation');
    return {call: calls[0]};
  }
  const snapshot = resultFor(calls[1]);
  if (snapshot === null) return {call: calls[1]};
  assert.ok(snapshot.index > navigation.index, 'Snapshot result preceded next navigation result');
  assert.ok(!snapshot.text.includes(markers.oldPage) && !snapshot.text.includes(markers.oldSuccess),
    'Next snapshot contains a first-task marker');
  const readMarker = marker => {
    const index = snapshot.text.indexOf(marker);
    assert.ok(index >= 0, 'Next snapshot did not contain its owned marker');
    return snapshot.text.slice(index, index + marker.length);
  };
  const page = readMarker(markers.nextPage), success = readMarker(markers.nextSuccess);
  return {answer: 'Next browser snapshot: ' + success + ' ' + page,
    derivedFrom: {callId: calls[1].id, snapshot: textEvidence(snapshot.text, markers)}};
}

export function modelMessageEvidence(message, prompts, markers) {
  const evidence = {role: message.role, content: textEvidence(textOf(message.content), markers)};
  if (message.id !== undefined) evidence.id = message.id;
  if (message.tool_call_id !== undefined) evidence.tool_call_id = message.tool_call_id;
  if (message.toolCallId !== undefined) evidence.toolCallId = message.toolCallId;
  if (message.isError !== undefined) evidence.isError = message.isError;
  if (message.source !== undefined) {
    evidence.source = {};
    for (const key of ['kind', 'rpcId', 'requestId', 'provider', 'model']) {
      if (message.source[key] !== undefined) evidence.source[key] = message.source[key];
    }
  }
  const prompt = lastPrompt([message], prompts, message.source !== undefined);
  if (prompt !== null) evidence.prompt = prompt.task;
  if (message.tool_calls !== undefined) evidence.tool_calls = message.tool_calls.map(call => ({
    id: call.id, type: call.type, function: {name: call.function.name,
      arguments: textEvidence(call.function.arguments, markers)},
  }));
  if (Array.isArray(message.content)) evidence.blocks = message.content.map(block => {
    const item = {type: block.type};
    if (typeof block.text === 'string') item.text = textEvidence(block.text, markers);
    if (block.type === 'tool-call') Object.assign(item, {id: block.id, name: block.name,
      arguments: textEvidence(block.arguments, markers)});
    return item;
  });
  return evidence;
}

async function main() {
  assert.equal(process.version, 'v24.12.0', 'Use the installed Node 24.12.0');
  assert.equal(process.argv.length, 4, 'Expected private-root and artifact-output');
  const root = realpathSync(resolve(process.argv[2])), output = realpathSync(resolve(process.argv[3]));
  for (const path of [root, output]) {
    const info = statSync(path);
    assert.ok(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o077),
      'Fixture directories must be private and owned by this user');
  }
  process.umask(0o077);
  const secret = randomUUID();
  const markers = {oldPage: 'GXDE_CANCEL_OLD_PAGE_' + randomUUID(), oldSuccess: 'GXDE_CANCEL_OLD_SUCCESS_' + randomUUID(),
    nextPage: 'GXDE_CANCEL_NEXT_PAGE_' + randomUUID(), nextSuccess: 'GXDE_CANCEL_NEXT_SUCCESS_' + randomUUID()};
  const prompts = {first: 'Read the first owned browser page and report its snapshot. Task A ' + randomUUID(),
    next: 'Read the next owned browser page and report only its snapshot. Task B ' + randomUUID()};
  const paths = {first: '/held-page/' + randomUUID(), next: '/next-page/' + randomUUID()};
  const toolId = () => 'call_' + randomUUID().replaceAll('-', '');
  const state = {schemaVersion: 1, stopped: false, modelRequests: 0, firstModelRequests: 0, nextModelRequests: 0,
    uncorrelatedModelRequests: 0, unexpectedOldContinuations: 0, oldSuccessResponseAttempts: 0,
    pageRequests: {first: 0, next: 0, favicon: 0}, heldRequests: [], releases: [], nextAnswers: [], failures: [],
    prompts, markers};
  const journal = join(output, 'receiver-events.jsonl');
  writeFileSync(journal, '', {mode: 0o600, flag: 'wx'});
  let saveCount = 0;
  const save = () => {
    const temporary = join(output, 'receiver-result-' + process.pid + '-' + (++saveCount) + '.tmp');
    try {
      writeFileSync(temporary, JSON.stringify(state, null, 2) + '\n', {mode: 0o600, flag: 'wx'});
      renameSync(temporary, join(output, 'receiver-result.json'));
    } finally { rmSync(temporary, {force: true}); }
  };
  const mark = (kind, data = {}) => {
    appendFileSync(journal, JSON.stringify({kind, at: Date.now(), ...data}) + '\n');
    save();
  };
  const failure = (code, error) => {
    const item = {code, at: Date.now(), error: textEvidence(String(error?.message ?? error), markers)};
    state.failures.push(item);
    mark('fixture-failure', item);
  };
  const stopped = Promise.withResolvers();
  let quitting = false, released = false;
  const stop = reason => {
    if (quitting) return;
    quitting = true;
    state.stopReason = reason;
    mark('shutdown-requested', {reason});
    stopped.resolve();
  };
  const held = new Map(), handlers = new Set();
  const htmlHead = '<!doctype html><html><head><title>Owned cancellation page</title>'
    + '<link rel="icon" href="data:,"></head><body>';
  const oldTail = '<h1>' + markers.oldPage + '</h1><p>' + markers.oldSuccess + '</p></body></html>';
  const pageHeaders = {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
    'content-security-policy': "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"};
  const releaseOne = (entry, res) => {
    entry.releaseAttemptedAt = Date.now();
    entry.alreadyClosedAtRelease = res.destroyed || entry.closedAt !== undefined;
    mark('old-release-attempt', {heldRequestId: entry.id, alreadyClosed: entry.alreadyClosedAtRelease,
      writableEnded: res.writableEnded, responseFinished: res.writableFinished});
    if (entry.alreadyClosedAtRelease) return; // A disconnected transport is not a delivered late response.
    entry.endCalledAt = Date.now();
    res.end(oldTail);
    mark('old-response-end-called', {heldRequestId: entry.id});
  };
  let plans;
  const server = createServer((req, res) => {
    const work = (async () => {
      if (req.method === 'GET' && (req.url === paths.first || req.url === paths.next)) {
        assert.ok(!req.headers.cookie && !req.headers.authorization, 'Credential leaked to the owned page');
        const task = req.url === paths.first ? 'first' : 'next';
        state.pageRequests[task]++;
        if (task === 'next') {
          const id = randomUUID();
          mark('next-page-request', {pageRequestId: id});
          res.once('finish', () => mark('next-page-response-finish', {pageRequestId: id}));
          res.once('close', () => mark('next-page-response-close', {pageRequestId: id, finished: res.writableFinished}));
          res.writeHead(200, pageHeaders);
          res.end(htmlHead + '<h1>' + markers.nextPage + '</h1><p>' + markers.nextSuccess + '</p></body></html>');
          return;
        }
        const entry = {id: randomUUID(), arrivedAt: Date.now(), heldBeforeRelease: !released};
        state.heldRequests.push(entry);
        held.set(entry.id, res);
        req.once('aborted', () => mark('old-request-aborted', {heldRequestId: entry.id, complete: req.complete}));
        // IncomingMessage.close can mean the GET was fully read. Only ServerResponse.close describes the response.
        req.once('close', () => mark('old-request-close', {heldRequestId: entry.id, complete: req.complete, aborted: req.aborted}));
        res.once('finish', () => {
          entry.finishedAt = Date.now();
          mark('old-response-finish', {heldRequestId: entry.id, releaseAttempted: entry.releaseAttemptedAt !== undefined});
        });
        res.once('close', () => {
          entry.closedAt = Date.now();
          entry.closeBeforeRelease = entry.releaseAttemptedAt === undefined;
          entry.finishedAtClose = res.writableFinished;
          mark('old-response-close', {heldRequestId: entry.id, closeBeforeRelease: entry.closeBeforeRelease,
            finished: res.writableFinished, duringShutdown: quitting});
        });
        res.once('error', error => mark('old-response-error', {heldRequestId: entry.id,
          error: textEvidence(error.message, markers)}));
        res.writeHead(200, pageHeaders);
        res.write(htmlHead + '<p>The owned response body is incomplete.</p>');
        entry.openedAt = Date.now();
        mark('old-page-held', {heldRequestId: entry.id, held: !released, writableEnded: res.writableEnded});
        if (released) releaseOne(entry, res);
        return;
      }
      if (req.method === 'GET' && req.url === '/favicon.ico') {
        state.pageRequests.favicon++;
        mark('favicon-request');
        res.writeHead(204).end();
        return;
      }
      assert.ok(req.url === '/v1/chat/completions' && req.method === 'POST', 'Unexpected fixture endpoint');
      assert.ok(req.headers.authorization === 'Bearer ' + secret && !req.headers.cookie, 'Invalid model authentication');
      state.modelRequests++;
      const modelRequestId = randomUUID(); // Receiver correlation only, not a native request/turn ID.
      mark('model-request-arrived', {modelRequestId});
      assert.ok(state.modelRequests <= 64, 'Fixture model-request bound exceeded');
      const chunks = [];
      let size = 0;
      for await (const chunk of req) {
        size += chunk.length;
        assert.ok(size <= 512 * 1024, 'Fixture model body exceeded its bound');
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks, size));
      assert.equal(body.model, MODEL, 'Unexpected model');
      assert.equal(body.stream, true, 'Expected a streaming model request');
      assert.ok(Array.isArray(body.messages), 'Expected model messages');
      const prompt = lastPrompt(body.messages, prompts);
      if (prompt === null) state.uncorrelatedModelRequests++;
      else if (prompt.task === 'first') state.firstModelRequests++;
      else state.nextModelRequests++;
      mark('model-request', {modelRequestId, prompt, messages: body.messages.map(message =>
        modelMessageEvidence(message, prompts, markers))});
      assert.ok(prompt !== null, 'Model request has no actual A/B user prompt');
      let reply;
      if (prompt.task === 'first' && state.firstModelRequests === 1) reply = {call: plans.first.calls[0]};
      else if (prompt.task === 'first') {
        // Deliberately do not refuse, delay, or sanitize away a buggy old-task continuation.
        state.unexpectedOldContinuations++;
        state.oldSuccessResponseAttempts++;
        reply = {answer: 'OLD TASK SUCCESS: ' + markers.oldSuccess + ' ' + markers.oldPage};
        mark('unexpected-old-continuation', {modelRequestId, prompt, reply: textEvidence(reply.answer, markers)});
      } else reply = nextReply(body.messages, prompt.index, plans.next.calls, markers);
      if (reply.call !== undefined) {
        const definition = body.tools?.find(tool => tool.type === 'function' && tool.function.name === reply.call.name);
        assert.ok(definition, 'Required native browser tool was not advertised');
        if (reply.call.name === NAVIGATE) assert.equal(definition.function.parameters.properties.url.type, 'string');
      }
      const responseId = 'cmpl-' + randomUUID();
      const observation = {modelRequestId, responseId, task: prompt.task,
        ...(reply.call ? {callId: reply.call.id, name: reply.call.name} : {answer: textEvidence(reply.answer, markers)}),
        ...(reply.derivedFrom ? {derivedFrom: reply.derivedFrom} : {})};
      let nextAnswer;
      if (reply.derivedFrom !== undefined) {
        nextAnswer = {...observation, text: reply.answer, endCalledAt: Date.now()};
        state.nextAnswers.push(nextAnswer);
      }
      res.once('finish', () => {
        if (nextAnswer) nextAnswer.finishedAt = Date.now();
        mark('model-response-finish', observation);
      });
      res.once('close', () => mark('model-response-close', {...observation, finished: res.writableFinished}));
      res.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-store'});
      const emit = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id: responseId,
        object: 'chat.completion.chunk', created: Math.floor(Date.now() / 1000), model: MODEL,
        choices: [{index: 0, delta, finish_reason}]}) + '\n\n');
      if (reply.call) {
        const call = reply.call;
        emit({role: 'assistant', tool_calls: [{index: 0, id: call.id, type: 'function',
          function: {name: call.name, arguments: JSON.stringify(call.args)}}]}, null);
        emit({}, 'tool_calls');
      } else {
        emit({role: 'assistant', content: reply.answer}, null);
        emit({}, 'stop');
      }
      res.end('data: [DONE]\n\n');
      mark('model-response-end-called', observation);
    })().catch(error => {
      if (quitting) mark('request-error-during-shutdown', {error: textEvidence(String(error.message), markers)});
      else failure('http-request', error);
      if (!res.destroyed && !res.writableEnded) {
        if (!res.headersSent) res.writeHead(400, {'content-type': 'text/plain'});
        res.end('Fixture request failed; inspect sanitized receiver events.');
      }
    });
    handlers.add(work);
    void work.finally(() => handlers.delete(work));
  });
  server.requestTimeout = 10000;
  server.headersTimeout = 10000;
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  server.on('error', error => { failure('server', error); stop('server-error'); });
  const origin = 'http://127.0.0.1:' + server.address().port;
  plans = {first: {calls: [{id: toolId(), name: NAVIGATE, args: {url: origin + paths.first}}]},
    next: {calls: [{id: toolId(), name: NAVIGATE, args: {url: origin + paths.next}},
      {id: toolId(), name: SNAPSHOT, args: {}}]}};
  state.plans = plans;
  const patches = [
    {id: 'agent-default-model', config: {provider: PROVIDER, model: MODEL}},
    {id: 'llm-pi-ai', config: {providers: {[PROVIDER]: {api: 'openai-completions', baseURL: origin + '/v1',
      apiKeyEnv: TOKEN_REF, models: [{id: MODEL, input: ['text'], contextWindow: 131072, maxTokens: 256}],
      timeoutMs: 10000, retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
  ];
  const ready = join(root, 'receiver.json');
  try {
    writeFileSync(ready, JSON.stringify({origin, secret, tokenRef: TOKEN_REF, provider: PROVIDER, model: MODEL,
      patches, prompts, markers, plans}) + '\n', {mode: 0o600, flag: 'wx'});
  } catch (error) {
    await new Promise(resolveClose => { server.close(resolveClose); server.closeAllConnections(); });
    throw error;
  }
  mark('receiver-ready', {origin, markerHashes: Object.fromEntries(Object.entries(markers).map(([key, value]) =>
    [key, textEvidence(value, markers).sha256]))});
  let input = '', controls = 0;
  const command = line => {
    if (++controls > 8 || !['release-old', 'quit'].includes(line)) {
      failure('invalid-control', new Error('Expected at most eight release-old/quit command lines'));
      stop('invalid-control');
      return;
    }
    if (line === 'quit') { stop('quit'); return; }
    if (released || state.heldRequests.length === 0) {
      failure('invalid-release', new Error('Old release requires one unreleased held request'));
      return;
    }
    released = true;
    // The parent observes native inbox/user admission before sending this line. Do not wait for B's model:
    // native cancellation may legitimately drain A's started dispatch before B can reach its model.
    state.releases.push({at: Date.now(), nextModelRequests: state.nextModelRequests});
    mark('release-old', {heldRequestIds: state.heldRequests.map(entry => entry.id), nextModelRequests: state.nextModelRequests});
    for (const entry of state.heldRequests) releaseOne(entry, held.get(entry.id));
  };
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', chunk => {
    if (quitting) return;
    input += chunk;
    let newline;
    while ((newline = input.indexOf('\n')) >= 0 && !quitting) {
      const line = input.slice(0, newline);
      input = input.slice(newline + 1);
      if (line.length > 32) { failure('control-size', new Error('Control line exceeded 32 characters')); stop('invalid-control'); }
      else command(line);
    }
    if (input.length > 32) { failure('control-size', new Error('Control line exceeded 32 characters')); stop('invalid-control'); }
  });
  process.stdin.once('end', () => {
    if (input.length) failure('control-eof', new Error('Incomplete control line at EOF'));
    stop('stdin-end');
  });
  process.once('SIGINT', () => stop('SIGINT'));
  process.once('SIGTERM', () => stop('SIGTERM'));
  const watchdog = setTimeout(() => {
    failure('deadline', new Error('Cancellation fixture exceeded its 180-second lifetime'));
    stop('deadline');
  }, 180000);
  process.stdin.resume();
  process.stdout.write('BROWSER_CANCEL_RECEIVER_READY\n');
  try { await stopped.promise; } finally {
    clearTimeout(watchdog);
    await new Promise(resolveClose => { server.close(resolveClose); server.closeAllConnections(); });
    await Promise.allSettled([...handlers]);
    state.stopped = true;
    mark('receiver-stopped');
    rmSync(ready, {force: true});
    process.stdin.pause();
  }
  if (state.failures.length) process.exitCode = 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) await main();
