// Read/stream fault gate for one private desktop and one loopback stock test host.
// All writes go to the original service; no request bodies, cookies or launch URLs are logged.
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import { readlink } from 'node:fs/promises';
import { createInterface } from 'node:readline';

assert.equal(process.env.HOME, '/mnt/profile/home');
for (const n of ['pid', 'mnt', 'net']) {
  const outer = process.env['W3_OUTER_' + n.toUpperCase()];
  assert.ok(outer && outer !== await readlink('/proc/self/ns/' + n));
}
const origin = new URL(process.argv[2]);
assert.equal(origin.protocol, 'http:');
assert.equal(origin.hostname, '127.0.0.1');
assert.ok(origin.port && origin.href === origin.origin + '/');
const route = '/api/gxde-portal/v1/staging';
const streams = new Set();
const sockets = new Set();
let held, hold = true, rejectRead = false, blockStream = false;
const stats = { get: 0, forwardedGet: 0, failedGet: 0, posts: 0, upgrades: 0, interruptedStreams: 0 };
const status = () => ({ ...stats, held: !!held, liveStreams: streams.size, blockStream });
const emit = x => process.stdout.write(JSON.stringify(x) + '\n');
const server = http.createServer((req, res) => {
  const p = new URL(req.url, origin).pathname;
  const read = req.method === 'GET' && p === route;
  if (read) stats.get++;
  if (req.method === 'POST' && p === route) stats.posts++;
  function forward() {
    if (res.destroyed) return;
    if (read && rejectRead) {
      stats.failedGet++;
      res.writeHead(503, { 'Content-Type': 'application/json' });
      res.end('{"ok":false}');
      return;
    }
    if (read) stats.forwardedGet++;
    const up = http.request({ hostname: origin.hostname, port: origin.port, method: req.method,
      path: req.url, headers: { ...req.headers, host: origin.host }, agent: false }, reply => {
      res.writeHead(reply.statusCode, reply.headers); reply.pipe(res);
      reply.on('error', () => res.destroy());
    });
    up.on('error', () => res.destroy()); res.on('close', () => up.destroy()); req.pipe(up);
  }
  if (read && hold) {
    assert.equal(held, undefined, 'duplicate initial GET');
    held = forward; res.on('close', () => { if (held === forward) held = undefined; });
  } else forward();
});
server.on('connection', socket => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
server.on('upgrade', (req, socket, head) => {
  assert.equal(new URL(req.url, origin).pathname, '/api/remote.mux');
  if (blockStream) return socket.destroy();
  const up = net.connect(+origin.port, origin.hostname);
  streams.add(socket);
  socket.on('close', () => { streams.delete(socket); up.destroy(); });
  up.on('error', () => socket.destroy()); socket.on('error', () => up.destroy());
  up.on('close', () => socket.destroy());
  up.on('connect', () => {
    if (socket.destroyed) return;
    const headers = [];
    for (let i=0; i<req.rawHeaders.length; i+=2) {
      const k=req.rawHeaders[i]; headers.push(k+': '+(k.toLowerCase()==='host' ? origin.host : req.rawHeaders[i+1]));
    }
    up.write(`GET ${req.url} HTTP/1.1\r\n${headers.join('\r\n')}\r\n\r\n`);
    if (head.length) up.write(head);
    up.pipe(socket); socket.pipe(up); stats.upgrades++;
  });
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
emit({ ok:true, origin:`http://127.0.0.1:${server.address().port}` });
for await (const line of createInterface({ input:process.stdin, crlfDelay:Infinity })) {
  const {op}=JSON.parse(line);
  if (op === 'release') { assert.ok(held); hold=false; const f=held; held=undefined; f(); }
  else if (op === 'loss') { assert.ok(streams.size); blockStream=true; rejectRead=true; stats.interruptedStreams+=streams.size; for (const s of streams) s.destroy(); }
  else if (op === 'recover') { blockStream=false; rejectRead=false; }
  else if (op === 'restore-stream') { blockStream=false; }
  else if (op !== 'status' && op !== 'quit') throw Error('unknown private control');
  emit({ok:true,...status()});
  if (op==='quit') break;
}
for (const s of sockets) s.destroy();
await new Promise(resolve => server.close(resolve));
