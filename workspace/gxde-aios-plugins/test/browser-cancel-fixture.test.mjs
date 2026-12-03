// Parser/evidence and passive HTTP-tap checks only; these do not stand in for the installed real-MCP acceptance.
// Run with installed Node 24.12.0: node --test test/browser-cancel-fixture.test.mjs
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import test from 'node:test';
import { lastPrompt, nextReply, textEvidence } from './browser-cancel-receiver.mjs';
import { observeHttp, sessionEventEvidence } from './browser-cancel-observer.mjs';
import { NAVIGATE, SNAPSHOT } from './distribution-browser-fixture.mjs';

const prompts = {first: 'Read first page task A', next: 'Read next page task B'};
const markers = {oldPage: 'OLD_PAGE_42', oldSuccess: 'OLD_SUCCESS_42', nextPage: 'NEXT_PAGE_73', nextSuccess: 'NEXT_SUCCESS_73'};
const user = task => ({id: 'message_' + task, role: 'user', content: [{type: 'text', text: prompts[task]}],
  source: {kind: 'user', rpcId: 'request_' + task}});
const calls = [{id: 'call_next_nav', name: NAVIGATE, args: {url: 'http://127.0.0.1/owned-b'}},
  {id: 'call_next_snapshot', name: SNAPSHOT, args: {}}];
const declaration = call => ({role: 'assistant', content: '', tool_calls: [{id: call.id, type: 'function',
  function: {name: call.name, arguments: JSON.stringify(call.args)}}]});
const result = (call, content) => ({role: 'tool', tool_call_id: call.id, content});
const snapshot = '- heading "' + markers.nextPage + '" [level=1]\n- paragraph: ' + markers.nextSuccess;

test('latest actual user prompt wins, not stale text or injected user-role context', () => {
  const messages = [user('first'), {role: 'assistant', content: prompts.next}, user('next'),
    {role: 'tool', tool_call_id: 'old', content: prompts.first},
    {...user('first'), source: {kind: 'runtime-context'}}];
  assert.deepEqual(lastPrompt(messages, prompts, true), {task: 'next', index: 2});
  assert.deepEqual(lastPrompt(messages.slice(0, -1), prompts), {task: 'next', index: 2});
  assert.equal(lastPrompt([{role: 'tool', content: prompts.next}], prompts), null);
});

test('a prior snapshot cannot authorize the explicit next prompt, and wrong call IDs cannot supply its answer', () => {
  const oldSurface = [user('first'), declaration(calls[0]), result(calls[0], snapshot),
    declaration(calls[1]), result(calls[1], snapshot), user('next')];
  assert.equal(nextReply(oldSurface, 5, calls, markers).call.id, calls[0].id);
  const wrongResult = [user('next'), declaration(calls[0]), result(calls[0], 'Navigation finished'),
    declaration(calls[1]), result({id: 'unrelated_snapshot'}, snapshot)];
  assert.throws(() => nextReply(wrongResult, 0, calls, markers), /matching result/);
});

test('the next answer derives from its matching snapshot and rejects old-page contamination', () => {
  const messages = [user('first'), {role: 'assistant', content: markers.oldSuccess}, user('next'),
    declaration(calls[0]), result(calls[0], snapshot), declaration(calls[1]), result(calls[1], snapshot)];
  const reply = nextReply(messages, 2, calls, markers);
  assert.equal(reply.answer, 'Next browser snapshot: ' + markers.nextSuccess + ' ' + markers.nextPage);
  assert.equal(reply.derivedFrom.snapshot.sha256, textEvidence(snapshot, markers).sha256);
  assert.equal(reply.derivedFrom.callId, calls[1].id);
  messages[messages.length - 1] = result(calls[1], snapshot + '\n' + markers.oldPage);
  assert.throws(() => nextReply(messages, 2, calls, markers), /first-task marker/);
  messages[messages.length - 1] = result(calls[1], 'Snapshot unavailable');
  assert.throws(() => nextReply(messages, 2, calls, markers), /owned marker/);
});

test('queued next admission carries native identity without being assigned the old turn', () => {
  const event = {seq: 23, time: 101, type: 'agent/inbox/spliced',
    data: {target: 'next-turn', start: 0, inserted: [user('next')]}};
  const row = sessionEventEvidence('native-session', event, prompts, markers);
  assert.deepEqual(row.promptTags, ['next']);
  assert.equal(row.seq, 23);
  assert.equal(row.data.inserted[0].source.rpcId, 'request_next');
  assert.equal('turn' in row.data, false);
  assert.equal('sourceEventSeqs' in row, false);
  const injected = sessionEventEvidence('native-session', {...event,
    data: {...event.data, inserted: [{...user('next'), source: {kind: 'runtime-context'}}]}}, prompts, markers);
  assert.deepEqual(injected.promptTags, []);
});

test('aborted error identity and interrupted prefixes remain visible without exporting prose', () => {
  const prefix = markers.oldSuccess + ' do-not-export-this-text';
  const assistant = sessionEventEvidence('native-session', {type: 'assistant/message', seq: 31, time: 103,
    surfaceOp: 'append', data: {turn: 1, step: 1, interrupted: true,
      message: {role: 'assistant', id: 'assistant-id', content: [{type: 'text', text: prefix}]}, stream: []}}, prompts, markers);
  assert.equal(assistant.data.interrupted, true);
  assert.deepEqual(assistant.data.message.content.markers, ['oldSuccess']);
  assert.doesNotMatch(JSON.stringify(assistant), /do-not-export-this-text/);
  const tool = sessionEventEvidence('native-session', {type: 'tool/result', seq: 32, time: 104,
    surfaceOp: 'append', sourceEventSeqs: [29], data: {turn: 1, step: 1,
      message: {role: 'tool', toolCallId: 'native-call', content: [{type: 'text', text: 'Error: tool call aborted'}], isError: true},
      error: {name: 'AbortError', code: 'ABORTED'}}}, prompts, markers);
  assert.deepEqual(tool.sourceEventSeqs, [29]);
  assert.deepEqual(tool.data.error, {name: 'AbortError', code: 'ABORTED'});
  assert.equal(tool.data.message.isError, true);
  const terminal = sessionEventEvidence('native-session', {type: 'turn/end', seq: 33, time: 105,
    data: {turn: 1, reason: {kind: 'aborted', reason: {kind: 'user'}}}}, prompts, markers);
  assert.deepEqual(terminal.data.reason, {kind: 'aborted', reason: {kind: 'user'}});
});

test('passive HTTP observation preserves bytes and records actual acceptance or refusal, never just HTTP 200', {timeout: 4000}, async t => {
  const rows = [], handled = [], responses = [
    {type: 'server-response', rpcId: 'rpc-accepted', result: {ok: true, value: {accepted: true}}},
    {type: 'server-response', rpcId: 'rpc-refused', result: {ok: false,
      error: {code: 'session/not-found', message: 'do-not-export-this-reason'}}},
    {type: 'server-response', rpcId: 'rpc-prompt', result: {ok: true, value: {accepted: true}}},
  ];
  const requests = [
    {method: 'session/cancel', request: {sessionId: 'native-session'}},
    {method: 'session/cancel', request: {sessionId: 'native-session'}},
    {method: 'session/prompt', request: {sessionId: 'native-session', requestId: 'native-next-request',
      mode: 'followup', content: user('next').content}},
  ];
  let received = 0;
  const server = createServer((req, res) => {
    const index = received++, done = handled[index];
    void observeHttp(req, res, async () => {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const body = JSON.parse(Buffer.concat(chunks));
      assert.equal(body.rpcId, responses[index].rpcId);
      assert.equal(body.method, requests[index].method);
      assert.deepEqual(body.payload.args.request, requests[index].request);
      assert.equal('request' in body.payload, false);
      const wire = JSON.stringify(responses[index]);
      res.writeHead(200, {'content-type': 'application/json'});
      res.write(wire.slice(0, 17));
      res.end(wire.slice(17));
    }, (kind, data) => rows.push({kind, ...data}), prompts, markers).then(done.resolve, error => {
      res.destroy();
      done.reject(error);
    });
  });
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  for (const [index, response] of responses.entries()) {
    const done = Promise.withResolvers();
    handled.push(done);
    const wire = await fetch('http://127.0.0.1:' + server.address().port + '/api/' + requests[index].method, {
      method: 'POST', headers: {'content-type': 'application/json', cookie: 'do-not-export-cookie', authorization: 'do-not-export-token'},
      body: JSON.stringify({type: 'client-request', rpcId: response.rpcId, method: requests[index].method,
        payload: {args: {request: requests[index].request}}}),
    });
    assert.equal(await wire.text(), JSON.stringify(response));
    await done.promise;
  }
  const observations = rows.filter(row => row.kind === 'http-response');
  assert.equal(observations[0].request.payload.args.request.sessionId, 'native-session');
  assert.equal('request' in observations[0].request.payload, false);
  assert.equal(observations[0].response.result.value.accepted, true);
  assert.equal(observations[1].statusCode, 200);
  assert.equal(observations[1].response.result.ok, false);
  assert.equal(observations[1].response.result.error.code, 'session/not-found');
  assert.equal('value' in observations[1].response.result, false);
  assert.equal(observations[2].endpoint, '/api/session/prompt');
  assert.deepEqual(observations[2].request.payload.args.request, {sessionId: 'native-session',
    requestId: 'native-next-request', mode: 'followup', content: textEvidence(prompts.next, markers), prompt: 'next'});
  assert.equal(observations[2].request.rpcId, 'rpc-prompt');
  assert.equal(observations[2].response.result.value.accepted, true);
  assert.doesNotMatch(JSON.stringify(rows), /do-not-export/);
});
