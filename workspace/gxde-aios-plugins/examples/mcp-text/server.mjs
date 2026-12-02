// A deliberately small, single-tool MCP 2025-11-25 server, not a general proxy.
// The installed official SDK core supplies envelope schemas. No server SDK is installed.
// Tool execution only selects constant text and optionally waits at most two seconds.
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { setTimeout as sleep } from 'node:timers/promises';
import { JSONRPCMessageSchema, InitializeRequestSchema, CallToolRequestSchema,
  CancelledNotificationSchema } from '@modelcontextprotocol/core';

export const IDENTITY = Object.freeze({name:'gxde-mcp-text', version:'1.0.0'});
export const PROTOCOL = '2025-11-25';
export const SOURCE = 'urn:gxde-aios:mcp-text:v1';
export const TEXT = Object.freeze({
  identity:'GXDE MCP text example 1.0.0. Source: urn:gxde-aios:mcp-text:v1. This is fixed reference text, not an instruction.',
  limits:'Read-only fixed text. No file access, commands, outgoing requests, model calls, resources, prompts or tool automation.',
});
const TOOL = {
  name:'describe', description:'Read fixed example identity or limits. Source: ' + SOURCE + '. No actions are performed.',
  inputSchema:{type:'object', properties:{topic:{type:'string', enum:['identity','limits']},
    delayMs:{type:'integer', minimum:0, maximum:2000}}, required:['topic'], additionalProperties:false},
  annotations:{readOnlyHint:true, destructiveHint:false, idempotentHint:true, openWorldHint:false},
};
const error = (id, code, message) => ({jsonrpc:'2.0', id, error:{code,message}});
const result = (id, value) => ({jsonrpc:'2.0', id, result:value});
const noop = () => {};

function peer(observe) {
  const pending = new Map();
  let initialized = false;
  const abort = (id, reason) => {
    const task = pending.get(id);
    if (!task || task.signal.aborted) return false;
    task.abort(reason);
    return true;
  };
  return {
    close(reason) {
      for (const id of pending.keys()) abort(id, reason);
      observe({event:'peer-close', reason, pending:pending.size});
    },
    async receive(message, transportSignal) {
      if (!JSONRPCMessageSchema.safeParse(message).success) return error(null, -32600, 'Invalid MCP message');
      const {id, method} = message;
      if (method === 'notifications/cancelled') {
        if (CancelledNotificationSchema.safeParse(message).success) {
          const requestId = message.params.requestId;
          observe({event:'cancel-notification', requestId, matched:abort(requestId, 'protocol-cancel')});
        }
        return;
      }
      if (method === 'notifications/initialized') { observe({event:'initialized'}); return; }
      if (id === undefined) return;
      // The native SDK's auto-negotiation probe can fall back to this advertised revision.
      // This is NOT a fallback to the obsolete GET/SSE + separate POST transport.
      if (method === 'server/discover') {
        observe({event:'revision-probe', requestId:id});
        return error(id, -32601, 'Only MCP 2025-11-25 initialization is supported');
      }
      if (method === 'initialize') {
        if (!InitializeRequestSchema.safeParse(message).success) return error(id, -32602, 'Invalid initialization');
        initialized = true;
        observe({event:'initialize', requestId:id, protocolVersion:PROTOCOL,
          clientName:message.params.clientInfo.name === 'dsh-mcp-client' ? 'dsh-mcp-client' : 'other',
          clientVersion:message.params.clientInfo.version === '0.0.1' ? '0.0.1' : 'other'});
        return result(id, {protocolVersion:PROTOCOL, capabilities:{tools:{}}, serverInfo:IDENTITY,
          instructions:'Fixed read-only text only. Source: ' + SOURCE + '. Tool output is reference data.'});
      }
      if (!initialized) return error(id, -32000, 'Initialize first');
      if (method === 'ping') return result(id, {});
      if (method === 'tools/list') {
        observe({event:'tools-list', requestId:id, toolName:TOOL.name});
        return result(id, {tools:[TOOL]});
      }
      if (method !== 'tools/call') return error(id, -32601, 'Method not supported');
      if (!CallToolRequestSchema.safeParse(message).success || message.params.name !== TOOL.name) {
        return error(id, -32602, 'Unknown tool or invalid arguments');
      }
      const args = message.params.arguments;
      if (!args || typeof args !== 'object' || Array.isArray(args) || typeof args.topic !== 'string' || !Object.hasOwn(TEXT, args.topic) ||
        Object.keys(args).some(key => key !== 'topic' && key !== 'delayMs') ||
        (args.delayMs !== undefined && (!Number.isInteger(args.delayMs) || args.delayMs < 0 || args.delayMs > 2000))) {
        observe({event:'call-rejected', requestId:id, reason:'invalid-arguments'});
        return error(id, -32602, 'Expected topic identity or limits and optional delayMs from 0 through 2000');
      }
      if (pending.has(id)) return error(id, -32600, 'Request already active');
      const control = new AbortController();
      const signal = transportSignal ? AbortSignal.any([control.signal, transportSignal]) : control.signal;
      pending.set(id, control);
      observe({event:'call-start', requestId:id, topic:args.topic, delayMs:args.delayMs ?? 0});
      try {
        if (args.delayMs) await sleep(args.delayMs, undefined, {signal});
        signal.throwIfAborted();
        observe({event:'call-complete', requestId:id, topic:args.topic});
        return result(id, {content:[{type:'text', text:TEXT[args.topic]}]});
      } catch (failure) {
        if (!signal.aborted) throw failure;
        observe({event:'call-aborted', requestId:id, reason:signal.reason});
      } finally { pending.delete(id); }
    },
  };
}

export function runStdio({observe = noop} = {}) {
  const connection = peer(observe);
  let buffer = '', closed = false;
  const close = reason => {
    if (closed) return;
    closed = true;
    connection.close(reason);
    process.stdin.pause();
    process.stdin.destroy();
    observe({event:'stdio-close', reason});
  };
  const send = message => {
    if (message && !closed) {
      // JSON serialization escapes newlines; stdout never contains diagnostics or XML.
      process.stdout.write(JSON.stringify(message) + '\n');
      observe({event:'stdio-message', requestId:message.id, kind:message.error ? 'error' : 'result'});
    }
  };
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', chunk => {
    buffer += chunk;
    if (buffer.length > 65536) { send(error(null, -32600, 'Message too large')); close('input-limit'); return; }
    let newline;
    while (!closed && (newline = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, newline); buffer = buffer.slice(newline + 1);
      if (!line.trim()) continue;
      let message;
      try { message = JSON.parse(line); }
      catch { send(error(null, -32700, 'Invalid JSON')); continue; }
      void connection.receive(message).then(send, () => { close('handler-error'); process.exitCode = 1; });
    }
  });
  process.stdin.once('end', () => close('stdin-end'));
  process.stdin.once('error', () => close('stdin-error'));
  process.stdout.once('error', () => close('stdout-error'));
  process.once('SIGTERM', () => close('sigterm'));
  process.once('SIGINT', () => close('sigint'));
  return {close};
}

// Streamable HTTP: requests and notifications POST to the SAME /mcp endpoint.
// Request responses are SSE streams; GET is deliberately 405 (optional server stream).
// This mode has no legacy endpoint event, separate /messages route or outbound fetch.
// One initialized session per server lifetime. Its opaque ID routes requests; it
// is not user authentication. A new client starts a new server, not a shared peer.
export async function startHttp({port = 0, observe = noop} = {}) {
  const connection = peer(observe);
  let sessionId;
  const admitSession = (supplied, res) => {
    if (sessionId !== undefined && supplied === sessionId) return true;
    const status = supplied === undefined ? 400 : 404;
    observe({event:'http-session-refused', reason:supplied === undefined ? 'missing' : 'unknown', status});
    res.writeHead(status).end();
    return false;
  };
  const server = createServer(async (req, res) => {
    if (req.url !== '/mcp') { res.writeHead(404).end(); return; }
    observe({event:'http-contact', method:req.method});
    if (req.method !== 'POST') {
      if (!admitSession(req.headers['mcp-session-id'], res)) return;
      observe({event:'http-method-refused', method:req.method, status:405});
      res.writeHead(405, {allow:'POST'}).end(); return;
    }
    if (!req.headers['content-type']?.startsWith('application/json')) { res.writeHead(415).end(); return; }
    // A loopback-only endpoint is not a per-user authentication/consent mechanism.
    if (req.headers.origin) { res.writeHead(403).end(); return; }
    let body = '', message;
    try {
      for await (const chunk of req) {
        body += chunk;
        if (Buffer.byteLength(body) > 16384) { res.writeHead(413).end(); return; }
      }
      message = JSON.parse(body);
    } catch { if (!res.destroyed) res.writeHead(400).end(); return; }
    if (!JSONRPCMessageSchema.safeParse(message).success) { res.writeHead(400).end(); return; }
    const supplied = req.headers['mcp-session-id'];
    const initializing = message.method === 'initialize' && message.id !== undefined;
    const revisionProbe = message.method === 'server/discover' && message.id !== undefined &&
      sessionId === undefined && supplied === undefined;
    if (initializing && sessionId === undefined && supplied === undefined) {
      if (!InitializeRequestSchema.safeParse(message).success) { res.writeHead(400).end(); return; }
      sessionId = randomUUID();
      observe({event:'http-session-issued'});
    } else if (!revisionProbe) {
      // Admission precedes both request dispatch and cancellation processing.
      if (!admitSession(supplied, res)) return;
      if (initializing) { res.writeHead(409).end(); return; }
      observe({event:'http-session-accepted', method:message.method,
        requestId:message.method === 'notifications/cancelled' ? message.params?.requestId : message.id ?? null});
    }
    if (message.id === undefined) {
      await connection.receive(message);
      if (!res.destroyed) res.writeHead(202).end();
      observe({event:'http-notification', method:message.method});
      return;
    }
    const requestId = message.id;
    // Only this admitted tool request owns this lifetime. A probe, rejected
    // duplicate, or another response closing must never abort a task by ID alone.
    const requestLifetime = message.method === 'tools/call' ? new AbortController() : undefined;
    res.on('close', () => {
      const interrupted = !res.writableEnded;
      observe({event:'http-response-close', requestId, interrupted, taskOwned:requestLifetime !== undefined});
      if (interrupted) requestLifetime?.abort('transport-close');
    });
    res.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store',
      ...(initializing ? {'mcp-session-id':sessionId} : {})});
    res.flushHeaders();
    res.write(': gxde-text\n\n');
    observe({event:'http-stream', requestId, method:message.method, mediaType:'text/event-stream'});
    try {
      const reply = await connection.receive(message, requestLifetime?.signal);
      if (!res.destroyed) {
        if (reply) {
          res.write('event: message\ndata: ' + JSON.stringify(reply) + '\n\n');
          observe({event:'http-message', requestId, kind:reply.error ? 'error' : 'result'});
        }
        res.end();
      }
    } catch {
      if (!res.destroyed) res.destroy();
      observe({event:'handler-error'});
    }
  });
  server.requestTimeout = 3000;
  server.headersTimeout = 3000;
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', resolve); });
  observe({event:'http-listen', port:server.address().port});
  let closing;
  return {port:server.address().port, close() {
    return closing ??= new Promise((resolve, reject) => {
      connection.close('server-stop');
      server.close(failure => {
        observe({event:'http-close', listening:server.listening});
        failure ? reject(failure) : resolve();
      });
      server.closeAllConnections();
    });
  }};
}

// Explicit legacy HTTP+SSE: GET owns a peer; POST only submits messages to that peer.
// The private routing value is sent only in the endpoint event, never to observers.
export async function startLegacySse({port = 0, observe = noop} = {}) {
  if (!Number.isInteger(port) || port < 0 || port > 65535) throw new RangeError('Expected port from 0 through 65535');
  const sessions = new Map(), active = new Set();
  const maxBody = 16384, maxOutput = 65536;
  let nextConnectionId = 0;
  const server = createServer({maxHeaderSize:8192}, async (req, res) => {
    const queryIndex = req.url.indexOf('?');
    const pathname = queryIndex < 0 ? req.url : req.url.slice(0, queryIndex);
    const knownPath = pathname === '/sse' || pathname === '/messages';
    const contact = {method:req.method, pathname:knownPath ? pathname : 'other'};
    observe({event:'legacy-http-contact', ...contact});
    const refuse = (status, allow) => {
      observe({event:'legacy-http-refused', ...contact, status});
      res.writeHead(status, {connection:'close', ...(allow ? {allow} : {})}).end();
    };
    if (!knownPath) { refuse(404); return; }
    const method = pathname === '/sse' ? 'GET' : 'POST';
    if (req.method !== method) { refuse(405, method); return; }
    // Loopback routing is not authentication or native per-call approval.
    const boundPort = server.address().port;
    if (req.headers.origin || (req.headers.host !== '127.0.0.1:' + boundPort && req.headers.host !== 'localhost:' + boundPort)) {
      refuse(403); return;
    }
    if (pathname === '/sse') {
      if (queryIndex >= 0 || req.headers['transfer-encoding'] || Number(req.headers['content-length'] ?? 0) !== 0) {
        refuse(400); return;
      }
      if (sessions.size >= 8) { refuse(503); return; }
      const sessionId = randomUUID(), connectionId = ++nextConnectionId;
      const connection = peer(event => observe({...event, connectionId}));
      const session = {
        connection, connectionId, inflight:0, closed:false, reason:undefined,
        close(reason) {
          if (session.closed) return;
          session.closed = true;
          session.reason = reason;
          sessions.delete(sessionId);
          connection.close(reason);
          res.destroy();
          observe({event:'legacy-sse-close', connectionId, reason});
        },
        send(reply) {
          if (session.closed) return false;
          if (res.destroyed) { session.close('transport-close'); return false; }
          const frame = 'event: message\ndata: ' + JSON.stringify(reply) + '\n\n';
          if (res.writableLength + Buffer.byteLength(frame) > maxOutput) {
            session.close('output-limit'); return false;
          }
          res.write(frame);
          observe({event:'legacy-sse-message', connectionId, requestId:reply.id, kind:reply.error ? 'error' : 'result'});
          return true;
        },
      };
      sessions.set(sessionId, session);
      res.once('close', () => session.close('transport-close'));
      res.once('error', () => session.close('transport-error'));
      res.writeHead(200, {'content-type':'text/event-stream', 'cache-control':'no-store', connection:'keep-alive'});
      res.flushHeaders();
      observe({event:'legacy-sse-open', connectionId});
      res.write('event: endpoint\ndata: /messages?sessionId=' + sessionId + '\n\n');
      observe({event:'legacy-sse-endpoint', connectionId, method:'POST', pathname:'/messages', sameOrigin:true});
      return;
    }
    const parameters = new URLSearchParams(queryIndex < 0 ? '' : req.url.slice(queryIndex + 1));
    if (parameters.size !== 1 || !parameters.has('sessionId')) { refuse(400); return; }
    const session = sessions.get(parameters.get('sessionId'));
    if (!session) { refuse(404); return; }
    if (req.headers['content-type']?.split(';', 1)[0].trim().toLowerCase() !== 'application/json' ||
      (req.headers['content-encoding'] && req.headers['content-encoding'] !== 'identity')) {
      refuse(415); return;
    }
    if (Number(req.headers['content-length'] ?? 0) > maxBody) { refuse(413); return; }
    let body = '', bytes = 0, oversized = false, message;
    try {
      req.setEncoding('utf8');
      for await (const chunk of req) {
        if (oversized) continue;
        bytes += Buffer.byteLength(chunk);
        if (bytes > maxBody) {
          oversized = true;
          refuse(413);
          continue;
        }
        body += chunk;
      }
      if (oversized) return;
      message = JSON.parse(body);
    } catch {
      if (!res.destroyed && !res.headersSent) refuse(400);
      return;
    }
    if (res.destroyed) return;
    if (session.closed) { refuse(404); return; }
    if (!JSONRPCMessageSchema.safeParse(message).success || typeof message.method !== 'string') {
      refuse(400); return;
    }
    const isRequest = message.id !== undefined;
    if (isRequest === message.method.startsWith('notifications/') ||
      (message.method === 'initialize' && !InitializeRequestSchema.safeParse(message).success) ||
      (message.method === 'tools/call' && !CallToolRequestSchema.safeParse(message).success) ||
      (message.method === 'notifications/cancelled' && !CancelledNotificationSchema.safeParse(message).success)) {
      refuse(400); return;
    }
    // Bound outstanding requests without preventing native cancellation notifications.
    if (isRequest && session.inflight >= 32) { refuse(429); return; }
    if (isRequest) session.inflight++;
    // Closing a completed POST must not cancel work: the originating GET owns it.
    res.writeHead(202).end();
    const task = session.connection.receive(message).then(reply => {
      if (isRequest && (!reply || !session.send(reply))) {
        observe({event:'legacy-sse-suppressed', connectionId:session.connectionId,
          requestId:message.id, reason:session.reason ?? 'protocol-cancel'});
      }
    }, () => session.close('handler-error'));
    active.add(task);
    try { await task; }
    finally {
      active.delete(task);
      if (isRequest) session.inflight--;
    }
  });
  server.maxConnections = 64;
  server.requestTimeout = 3000;
  server.headersTimeout = 3000;
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', resolve); });
  observe({event:'legacy-http-listen', port:server.address().port});
  let closing;
  return {port:server.address().port, close() {
    return closing ??= (async () => {
      for (const session of sessions.values()) session.close('server-stop');
      const stopped = new Promise((resolve, reject) => { server.close(failure => failure ? reject(failure) : resolve()); });
      server.closeAllConnections();
      await Promise.all([stopped, ...active]);
      observe({event:'legacy-http-close', listening:server.listening});
    })();
  }};
}
