// Owner-managed child harness, NOT the stock sample CLI. Only the unchanged
// sample owns HTTP/MCP handling; its existing observe callback supplies evidence.
import assert from 'node:assert/strict';
import { closeSync, openSync, writeSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const { F116_ROOT: root, F116_OUT: out, F116_MODE: mode } = process.env;
assert(root && out && mode === 'legacy-sse', 'use run.sh legacy-sse');
assert.equal(process.version, 'v24.12.0');
const fd = openSync(join(out, 'legacy-server.jsonl'), 'a', 0o600);
let sequence = 0, server, stopping, deadline;
function record(row) {
  writeSync(fd, JSON.stringify({ pid: process.pid, sequence: ++sequence,
    at: Date.now(), monotonicMs: performance.now(), ...row }) + '\n');
}
function failed(error) {
  process.exitCode = 1;
  record({ event: 'owner-error', name: error.name, message: error.message, stack: error.stack });
}
function stop(trigger) {
  return stopping ??= (async () => {
    record({ event: 'owner-stop', trigger });
    try {
      await server.close();
      record({ event: 'owner-close-complete' });
    } catch (error) { failed(error); }
    finally { clearTimeout(deadline); }
  })();
}
process.once('exit', code => {
  record({ event: 'process-exit', code });
  closeSync(fd);
});

try {
  record({ event: 'owner-start', entry: 'child-harness', node: process.version });
  const { startLegacySse } = await import(pathToFileURL(join(root, 'sample', 'server.mjs')));
  server = await startLegacySse({ observe: record });
  process.once('SIGTERM', () => { void stop('SIGTERM'); });
  process.once('SIGINT', () => { void stop('SIGINT'); });
  // The parent also bounds shutdown and records any exceptional SIGKILL.
  deadline = setTimeout(() => {
    process.exitCode = 1;
    record({ event: 'owner-deadline' });
    void stop('deadline');
  }, 45000);
  deadline.unref();
  // startLegacySse resolves only after its loopback listen callback.
  record({ event: 'owner-ready', port: server.port });
} catch (error) {
  failed(error);
  if (server) await stop('startup-failure');
}
