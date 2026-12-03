// A self-owned HTTP page and the same OpenAI-shaped loopback boundary used by concurrent-turns.mjs.
// Only model replies are synthetic. This never registers a tool, browser provider, policy, or approval answerer.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';

export const BROWSER_PACKAGE = '@deepseek-ai/dsh-experimental-browser-use-playwright-mcp';
export const BROWSER_ENTRY = 'experimental-browser-use-playwright-mcp';
export const TOOL_PREFIX = 'mcp__playwright-mcp__';
export const NAVIGATE = TOOL_PREFIX + 'browser_navigate';
export const SNAPSHOT = TOOL_PREFIX + 'browser_snapshot';
export const PROVIDER = 'gxde-distribution-browser-fixture';
export const MODEL = 'local-browser-turn';
export const TOKEN_REF = 'GXDE_BROWSER_LOOPBACK_FIXTURE';
export const textOf = content => typeof content === 'string' ? content
  : content.filter(block => block.type === 'text').map(block => block.text).join('\n');

export async function bounded(promise, label, ms = 12000) {
  let timer;
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(label + ' timed out')), ms);
    })]);
  } finally { clearTimeout(timer); }
}

export async function browserFixture({complete = () => 'The local fixture turn is complete.'} = {}) {
  const secret = randomUUID(), marker = 'GXDE_LOCAL_PAGE_' + randomUUID();
  const pathname = '/owned-page/' + randomUUID();
  let plan, failure, modelRequests = 0, pageRequests = 0;
  const server = createServer((req, res) => {
    void (async () => {
      if (req.method === 'GET' && req.url === pathname) {
        assert.equal(req.headers.cookie, undefined, 'Host login cookie leaked to the test page');
        assert.equal(req.headers.authorization, undefined, 'Model credential leaked to the test page');
        pageRequests++;
        res.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store',
          'content-security-policy': "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"});
        res.end('<!doctype html><html><head><title>Owned distribution page</title><link rel="icon" href="data:,"></head>'
          + '<body><h1>' + marker + '</h1><p>This page belongs only to this disposable test.</p></body></html>');
        return;
      }
      // No remote assets or redirects. Chromium may still request its conventional empty favicon.
      if (req.method === 'GET' && req.url === '/favicon.ico') { res.writeHead(204).end(); return; }
      assert.equal(req.url, '/v1/chat/completions');
      assert.equal(req.method, 'POST');
      assert.ok(req.headers.authorization === 'Bearer ' + secret && !req.headers.cookie);
      modelRequests++;
      let size = 0;
      const chunks = [];
      for await (const chunk of req) {
        size += chunk.length;
        assert.ok(size <= 512 * 1024, 'Unexpected fixture request size');
        chunks.push(chunk);
      }
      const body = JSON.parse(Buffer.concat(chunks, size));
      assert.equal(body.model, MODEL);
      assert.equal(body.stream, true);
      const current = plan;
      assert.ok(current, 'Unplanned model request');
      assert.ok(body.messages.some(message => message.role === 'user' && textOf(message.content) === current.prompt));
      assert.ok(++current.requests <= current.calls.length + 1, 'Unexpected model retry or extra step');
      res.writeHead(200, {'content-type': 'text/event-stream', 'cache-control': 'no-store'});
      const id = 'cmpl-' + randomUUID();
      const emit = (delta, finish_reason) => res.write('data: ' + JSON.stringify({id,
        object: 'chat.completion.chunk', created: 1700000000, model: MODEL,
        choices: [{index: 0, delta, finish_reason}]}) + '\n\n');
      if (current.requests > 1) {
        const previous = current.calls[current.requests - 2];
        const results = body.messages.filter(message => message.role === 'tool' && message.tool_call_id === previous.id);
        assert.equal(results.length, 1, 'The real tool result did not reach the requesting model');
        current.readbacks[previous.id] = textOf(results[0].content);
      }
      const call = current.calls[current.requests - 1];
      if (call) {
        const definition = body.tools?.find(tool => tool.type === 'function' && tool.function.name === call.name);
        assert.equal(Boolean(definition), current.advertised, 'Actual model tool catalog disagrees with browser availability');
        if (definition && call.name === NAVIGATE) assert.equal(definition.function.parameters.properties.url.type, 'string');
        emit({role: 'assistant', tool_calls: [{index: 0, id: call.id, type: 'function',
          function: {name: call.name, arguments: JSON.stringify(call.args)}}]}, null);
        emit({}, 'tool_calls');
      } else {
        emit({role: 'assistant', content: complete(current.readbacks[current.calls.at(-1).id])}, null);
        emit({}, 'stop');
      }
      res.end('data: [DONE]\n\n');
      if (current.requests === current.calls.length + 1) current.completed.resolve();
    })().catch(error => {
      failure ??= error;
      plan?.completed.reject(error);
      if (!res.headersSent) res.writeHead(400);
      res.end();
    });
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = 'http://127.0.0.1:' + server.address().port;
  return {
    origin, secret, marker,
    get pageRequests() { return pageRequests; },
    get modelRequests() { return modelRequests; },
    plan(advertised) {
      assert.equal(plan, undefined);
      const completed = Promise.withResolvers();
      // A rejected server request remains observable even before the caller starts waiting.
      completed.promise.catch(() => {});
      const calls = [{id: 'call_' + randomUUID().replaceAll('-', ''), name: NAVIGATE, args: {url: origin + pathname}}];
      if (advertised) calls.push({id: 'call_' + randomUUID().replaceAll('-', ''), name: SNAPSHOT, args: {}});
      plan = {advertised, completed, requests: 0, requestId: randomUUID(), calls, readbacks: {},
        prompt: 'Visit the owned local page and read its snapshot ' + randomUUID()};
      return plan;
    },
    assertHealthy() { if (failure) throw failure; },
    patches: [
      {id: 'agent-default-model', config: {provider: PROVIDER, model: MODEL}},
      {id: 'llm-pi-ai', config: {providers: {[PROVIDER]: {api: 'openai-completions', baseURL: origin + '/v1',
        apiKeyEnv: TOKEN_REF, models: [{id: MODEL, input: ['text'], contextWindow: 131072, maxTokens: 256}],
        timeoutMs: 10000, retryPolicy: {mode: 'normal', maxRetries: 0}}}}},
    ],
    async close() { await new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }); },
  };
}
