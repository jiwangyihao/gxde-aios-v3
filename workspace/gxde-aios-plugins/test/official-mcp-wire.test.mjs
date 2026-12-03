// Framing/passivity edge tests only: no MCP server, browser, model, or acceptance substitute.
// Parent runs with installed Node: node --test test/official-mcp-wire.test.mjs
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { PassThrough, Readable, Writable } from 'node:stream';
import test from 'node:test';
import { isControlledMcpLaunch, observeStdioFrames } from './official-mcp-wire.mjs';

function streams(t, options = {}) {
  const stdin = options.stdin ?? new Writable({write(_chunk, _encoding, done) { done(); }});
  const stdout = new PassThrough();
  const frames = [], errors = [];
  const capture = observeStdioFrames({stdin, stdout, onFrame: frame => frames.push(frame),
    onError: error => errors.push(error), ...options});
  t.after(() => { capture.dispose(); stdin.destroy(); stdout.destroy(); });
  return {stdin, stdout, frames, errors, capture};
}

const wire = message => Buffer.from(JSON.stringify(message) + '\n');

test('same-CLI credentials and non-provider launches are excluded before evidence capture', () => {
  const cli = '/installed/node_modules/@playwright/mcp/cli.js';
  const browser = '/installed/browser/chrome';
  const controlled = [cli, '--browser', 'chromium', '--isolated', '--headless', '--executable-path', browser];
  const options = {shell: false};
  assert.equal(isControlledMcpLaunch(controlled, options, browser), true);
  assert.equal(isControlledMcpLaunch([...controlled, '--cdp-header', 'Authorization: Bearer private'], options, browser), false);
  assert.equal(isControlledMcpLaunch([cli, '--cdp-endpoint', 'http://127.0.0.1:9222',
    '--cdp-header', 'Authorization: Bearer private'], options, browser), false);
  assert.equal(isControlledMcpLaunch([...controlled.slice(0, -1), '/unmanaged/chrome'], options, browser), false);
  assert.equal(isControlledMcpLaunch(controlled, {shell: true}, browser), false);
  assert.equal(isControlledMcpLaunch(controlled, {shell: false, argv0: 'Authorization: Bearer private'}, browser), false);
  assert.equal(isControlledMcpLaunch(controlled, options, null), false);
});

test('attaching does not start stdout or consume bytes before its real reader', async t => {
  const {stdout, frames, errors} = streams(t);
  assert.equal(stdout.readableFlowing, null);
  assert.equal(stdout.listenerCount('data'), 0);
  assert.equal(stdout.listenerCount('readable'), 0);
  const original = wire({jsonrpc: '2.0', id: 0, result: {text: 'owned page'}});
  stdout.write(original);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(stdout.readableFlowing, null);
  assert.equal(frames.length, 0);
  assert.equal(stdout.readableLength, original.length);
  const delivered = [];
  const ended = once(stdout, 'end');
  stdout.on('data', chunk => delivered.push(chunk));
  stdout.end();
  await ended;
  assert.equal(delivered[0], original);
  assert.deepEqual(Buffer.concat(delivered), original);
  assert.deepEqual(frames.map(frame => frame.message), [JSON.parse(original.toString())]);
  assert.deepEqual(errors, []);
});

test('split UTF8, CRLF, and coalesced frames retain original text and bytes', async t => {
  const {stdout, frames, errors} = streams(t);
  const raw = '  {"jsonrpc":"2.0","id":"split","result":{"text":"中🦊"}}\r';
  const notification = '{"jsonrpc":"2.0","method":"notifications/initialized"}';
  const original = Buffer.from(raw + '\n' + notification + '\n');
  const multibyte = original.indexOf(Buffer.from('🦊'));
  const chunks = [original.subarray(0, multibyte + 1), original.subarray(multibyte + 1, multibyte + 3),
    original.subarray(multibyte + 3)];
  const delivered = [];
  stdout.on('data', chunk => delivered.push(chunk));
  const ended = once(stdout, 'end');
  for (const chunk of chunks) stdout.write(chunk);
  stdout.end();
  await ended;
  assert.deepEqual(delivered, chunks);
  assert.ok(delivered.every((chunk, index) => chunk === chunks[index]));
  assert.deepEqual(frames.map(frame => frame.raw), [raw, notification]);
  assert.deepEqual(frames.map(frame => frame.bytes), [Buffer.byteLength(raw), Buffer.byteLength(notification)]);
  assert.equal(frames[0].message.result.text, '中🦊');
  assert.deepEqual(errors, []);
});

test('stdin backpressure, default encoding, callbacks, final chunk and receiver are unchanged', async t => {
  const delivered = [];
  let release;
  const stdin = new Writable({highWaterMark: 1, write(chunk, encoding, done) {
    assert.equal(this, stdin);
    assert.equal(encoding, 'buffer');
    delivered.push(chunk);
    release = done;
  }});
  stdin.setDefaultEncoding('latin1');
  const {frames, errors} = streams(t, {stdin});
  const first = wire({jsonrpc: '2.0', id: 1, method: 'tools/list'});
  let writeCallbacks = 0;
  assert.equal(stdin.write(first.toString('hex'), 'hex', error => {
    assert.equal(error, null);
    writeCallbacks++;
  }), false);
  release();
  await new Promise(resolve => setImmediate(resolve));
  const raw = '{"jsonrpc":"2.0","id":2,"method":"echo","params":"中"}\n';
  const final = Buffer.from(raw).toString('latin1');
  let endCallbacks = 0;
  const finished = once(stdin, 'finish');
  assert.equal(stdin.end(final, () => { endCallbacks++; }), stdin);
  release();
  await finished;
  assert.deepEqual(Buffer.concat(delivered), Buffer.concat([first, Buffer.from(raw)]));
  assert.equal(writeCallbacks, 1);
  assert.equal(endCallbacks, 1);
  assert.deepEqual(frames.map(frame => frame.message.id), [1, 2]);
  assert.equal(frames[1].message.params, '中');
  assert.deepEqual(errors, []);
});

test('capture failures cannot replace listener or native stream errors and return values', t => {
  const marker = new Error('native listener failure');
  const failures = [];
  const {stdin, stdout, capture} = streams(t, {onFrame() { throw new Error('capture failed'); },
    onError(error) { failures.push(error.code); throw new Error('report failed'); }});
  const chunk = wire({jsonrpc: '2.0', id: 3, result: {}});
  let seen;
  function consumer(value) { seen = value; throw marker; }
  stdout.on('data', consumer);
  assert.throws(() => stdout.emit('data', chunk), error => error === marker);
  assert.equal(seen, chunk);
  assert.deepEqual(failures, ['frame-capture']);
  stdout.off('data', consumer);
  assert.equal(stdout.emit('data', chunk), false);
  assert.throws(() => stdout.emit('error', marker), error => error === marker);
  let nativeError;
  capture.dispose();
  try { stdin.write(null); } catch (error) { nativeError = error; }
  assert.equal(nativeError.code, 'ERR_STREAM_NULL_VALUES');
  const second = observeStdioFrames({stdin, stdout, onFrame() {}, onError() {}});
  t.after(() => second.dispose());
  assert.throws(() => stdin.write(null), error => error.code === nativeError.code);
});

test('oversized split frames recover at LF, and malformed UTF8/JSON and partial EOF fail visibly', async t => {
  const {stdout, frames, errors} = streams(t, {maxFrameBytes: 64});
  const chunks = [Buffer.alloc(50, 120), Buffer.alloc(40, 120),
    Buffer.from('\n{"ok":1}\n'), Buffer.from([34, 0xc3, 0x28, 34, 10]), Buffer.from('no-json\n{"unfinished":')];
  const delivered = [];
  stdout.on('data', chunk => delivered.push(chunk));
  const ended = once(stdout, 'end');
  for (const chunk of chunks) stdout.write(chunk);
  stdout.end();
  await ended;
  assert.deepEqual(Buffer.concat(delivered), Buffer.concat(chunks));
  assert.deepEqual(frames.map(frame => frame.message), [{ok: 1}]);
  assert.deepEqual(errors.map(error => error.code), ['frame-limit', 'invalid-utf8', 'invalid-json', 'unterminated-frame']);
});

test('read() remains passive and dispose preserves a later owner of a hook without killing streams', t => {
  const stdin = new Writable({write(_chunk, _encoding, done) { done(); }});
  const stdout = new Readable({read() {}});
  const originalWrite = stdin.write, originalEnd = stdin.end, originalEmit = stdout.emit;
  const frames = [], errors = [];
  const capture = observeStdioFrames({stdin, stdout, onFrame: frame => frames.push(frame), onError: error => errors.push(error)});
  t.after(() => { capture.dispose(); stdin.destroy(); stdout.destroy(); });
  const bytes = wire({id: 4, result: 'read without flow'});
  stdout.push(bytes);
  assert.equal(stdout.readableFlowing, null);
  assert.equal(stdout.read(), bytes);
  assert.equal(frames[0].message.id, 4);
  const observedEmit = stdout.emit;
  function laterEmit(...args) { return Reflect.apply(observedEmit, this, args); }
  stdout.emit = laterEmit;
  capture.dispose();
  capture.dispose();
  assert.equal(stdout.emit, laterEmit);
  assert.equal(stdin.write, originalWrite);
  assert.equal(stdin.end, originalEnd);
  assert.equal(stdin.destroyed, false);
  assert.equal(stdout.destroyed, false);
  stdout.push(wire({id: 5, result: 'after disposal'}));
  stdout.read();
  assert.deepEqual(frames.map(frame => frame.message.id), [4]);
  assert.deepEqual(errors, []);
  stdout.emit = originalEmit;
});
