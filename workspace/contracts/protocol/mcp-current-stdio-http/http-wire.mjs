// Passive, process-local --import observer for the unchanged current HTTP CLI.
// It forwards the original calls, arguments, chunks and promises unchanged. It
// neither consumes request streams nor writes HTTP/MCP responses or signals.
import assert from 'node:assert/strict';
import { AsyncLocalStorage } from 'node:async_hooks';
import { appendFileSync } from 'node:fs';
import http from 'node:http';
import { syncBuiltinESMExports } from 'node:module';
import timers from 'node:timers/promises';

assert.equal(process.argv[1], process.env.F116_HTTP_CLI);
assert.deepEqual(process.argv.slice(2), ['--http', '0']);
const file = process.env.F116_HTTP_WIRE;
assert.ok(file);
const context = new AsyncLocalStorage();
let sequence = 0;
let nextHttpId = 0;
let issuedSession;

function record(event, request, fields = {}) {
  appendFileSync(file, JSON.stringify({
    sequence: ++sequence, at: Date.now(), event,
    ...(request && { httpId: request.httpId, requestId: request.message?.id ?? null,
      method: request.message?.method ?? null }),
    ...fields,
  }) + '\n');
}

function ingressMessage(request) {
  try {
    const message = JSON.parse(request.body);
    request.message = message;
    const params = message.params;
    const details = message.method === 'initialize'
      ? { protocolVersion: params.protocolVersion,
        clientInfo: { name: params.clientInfo.name, version: params.clientInfo.version } }
      : message.method === 'tools/call'
        ? { name: params.name, arguments: params.arguments }
        : message.method === 'notifications/cancelled'
          ? { requestId: params.requestId } : {};
    record('request-message', request, { jsonrpc: message.jsonrpc, params: details });
  } catch {
    record('observer-error', request, { operation: 'decode-request' });
  }
  request.body = '';
}

function responseChunk(request, chunk, encoding) {
  if (chunk === undefined || typeof chunk === 'function') return;
  request.frames += typeof chunk === 'string' ? chunk : chunk.toString(encoding || 'utf8');
  for (let boundary; (boundary = request.frames.indexOf('\n\n')) !== -1;) {
    const frame = request.frames.slice(0, boundary);
    request.frames = request.frames.slice(boundary + 2);
    const data = frame.split('\n').filter(line => line.startsWith('data:'))
      .map(line => line.slice(5).trimStart()).join('\n');
    if (!data) continue;
    try {
      // Current sample reply bodies contain fixed tool text/metadata, not the
      // opaque routing session header. No request/header dump is persisted.
      const message = JSON.parse(data);
      record('response-message', request, { message });
    } catch {
      record('observer-error', request, { operation: 'decode-response' });
    }
  }
}

const createServer = http.createServer;
http.createServer = function (...args) {
  const listener = args.at(-1);
  assert.equal(typeof listener, 'function');
  args[args.length - 1] = function (req, res) {
    const request = { httpId: ++nextHttpId, body: '', frames: '' };
    record('request', request, {
      httpMethod: req.method, path: req.url === '/mcp' ? '/mcp' : '[unexpected-path]',
      contentType: req.headers['content-type'] ?? null,
      accept: req.headers.accept ?? null,
      protocolVersion: req.headers['mcp-protocol-version'] ?? null,
      sessionPresent: req.headers['mcp-session-id'] !== undefined,
      sessionMatchesIssued: issuedSession === undefined ? null : req.headers['mcp-session-id'] === issuedSession,
      authorizationPresent: req.headers.authorization !== undefined,
      proxyAuthorizationPresent: req.headers['proxy-authorization'] !== undefined,
      cookiePresent: req.headers.cookie !== undefined,
      originPresent: req.headers.origin !== undefined,
    });
    // Observe events the product's existing async iterator causes; adding a
    // data listener would itself change the stream's consumption mode.
    const emit = req.emit;
    req.emit = function (event, ...values) {
      if (event === 'data') request.body += values[0].toString('utf8');
      if (event === 'end' && req.method === 'POST') ingressMessage(request);
      return Reflect.apply(emit, this, [event, ...values]);
    };
    const writeHead = res.writeHead;
    res.writeHead = function (...values) {
      const value = Reflect.apply(writeHead, this, values);
      const headers = values.at(-1);
      if (headers && typeof headers === 'object' && headers['mcp-session-id']) {
        issuedSession = headers['mcp-session-id'];
      }
      record('response-headers', request, { status: res.statusCode,
        mediaType: headers?.['content-type'] ?? res.getHeader('content-type') ?? null,
        sessionIssued: Boolean(headers?.['mcp-session-id']),
        allow: headers?.allow ?? null });
      return value;
    };
    const write = res.write;
    res.write = function (...values) {
      const value = Reflect.apply(write, this, values);
      responseChunk(request, values[0], typeof values[1] === 'string' ? values[1] : undefined);
      return value;
    };
    const end = res.end;
    res.end = function (...values) {
      const value = Reflect.apply(end, this, values);
      responseChunk(request, values[0], typeof values[1] === 'string' ? values[1] : undefined);
      return value;
    };
    res.once('finish', () => record('response-finish', request, { status: res.statusCode }));
    res.once('close', () => record('response-close', request, {
      interrupted: !res.writableEnded, writableEnded: res.writableEnded,
    }));
    return context.run(request, () => Reflect.apply(listener, this, [req, res]));
  };
  const server = Reflect.apply(createServer, this, args);
  server.once('listening', () => {
    const address = server.address();
    record('listener-open', null, { address: address.address, port: address.port });
  });
  server.once('close', () => record('listener-close', null, { listening: server.listening }));
  return server;
};

const setTimeout = timers.setTimeout;
timers.setTimeout = function (...args) {
  const promise = Reflect.apply(setTimeout, this, args);
  const request = context.getStore();
  if (request?.message?.method === 'tools/call') {
    const signal = args[2]?.signal;
    record('service-delay-start', request, { delayMs: args[0],
      arguments: request.message.params.arguments, abortable: Boolean(signal) });
    const reason = () => ['transport-close', 'protocol-cancel', 'server-stop'].includes(signal?.reason)
      ? signal.reason : 'other';
    const aborted = () => record('service-abort', request, { reason: reason() });
    signal?.addEventListener('abort', aborted, { once: true });
    promise.then(() => {
      signal?.removeEventListener('abort', aborted);
      record('service-delay-complete', request);
    }, error => {
      signal?.removeEventListener('abort', aborted);
      record('service-delay-rejected', request, {
        errorName: error.name, aborted: Boolean(signal?.aborted), reason: reason(),
      });
    });
  }
  return promise;
};
syncBuiltinESMExports();
record('observer-start', null, { pid: process.pid, node: process.version,
  scope: 'owned unchanged cli.mjs --http 0; passive HTTP and timer observation' });
process.once('exit', code => record('process-exit', null, { code }));
