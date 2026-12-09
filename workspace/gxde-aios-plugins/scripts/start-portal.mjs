#!/usr/bin/env node
// The parent owns these two pipes. Only the existing desktop staging route is available here.
import { pathToFileURL } from 'node:url';
import { requireNodeIdentity } from './native-runtime.mjs';
import { installedRuntime, runtimeFile, runtimeModule } from './runtime-manifest.mjs';

// Allow for the request envelope around the staging route's 48 MiB JSON body.
const maxFrame = 48 * 1024 * 1024 + 1024;
const utf8 = new TextDecoder('utf-8', { fatal: true });

async function* requests(input) {
  let fragments = [], length = 0;
  for await (const chunk of input) {
    let start = 0;
    while (start < chunk.length) {
      const newline = chunk.indexOf(10, start);
      const end = newline < 0 ? chunk.length : newline;
      const part = chunk.subarray(start, end);
      length += part.length;
      if (length > maxFrame) throw new Error('Staging frame too large');
      if (newline < 0) {
        fragments.push(part);
        break;
      }
      let line = part;
      if (fragments.length) {
        fragments.push(part);
        line = Buffer.concat(fragments, length);
        fragments = [];
      }
      length = 0;
      yield JSON.parse(utf8.decode(line));
      start = end + 1;
    }
  }
  if (length) throw new Error('Incomplete staging frame');
}

function reply(value) {
  const written = Promise.withResolvers();
  process.stdout.write(JSON.stringify(value) + '\n', error => error ? written.reject(error) : written.resolve());
  return written.promise;
}

async function main() {
  if (process.argv.length !== 2) throw new Error('Unexpected staging arguments');
  const runtime = installedRuntime();
  if (!runtime) throw new Error('A managed installation is required');
  const { manifest } = runtime;
  requireNodeIdentity(runtimeFile(runtime, manifest.node, 'Node executable', true),
    { platform: manifest.platform, arch: manifest.arch, version: manifest.versions.node },
    { platform: process.platform, arch: process.arch, version: process.versions.node, execPath: process.execPath });
  const entry = pathToFileURL(runtimeModule(runtime, 'gxde-plugin-portal')).href;
  const { openLocalStaging } = await import(entry);
  const client = await openLocalStaging();
  void client.closed.then(() => process.stdin.destroy());
  try {
    await reply({ ready: true, hostId: client.hostId });
    let lastId = 0;
    for await (const message of requests(process.stdin)) {
      const { id, method, body } = message;
      if (!Number.isSafeInteger(id) || id <= lastId || (method !== 'GET' && method !== 'POST')
        || Object.keys(message).some(key => !['id', 'method', 'body'].includes(key))
        || (method === 'GET' ? body !== undefined : !body || typeof body !== 'object' || Array.isArray(body))) {
        throw new Error('Invalid staging frame');
      }
      lastId = id;
      const result = await client.request(method, body);
      await reply({ id, status: result.status, body: result.body });
    }
  } finally {
    await client.close();
  }
}

// Closing the window drops this client. A completed write with a lost reply is recovered by reading its revision.
process.stdout.on('error', () => process.stdin.destroy());
process.once('SIGTERM', () => process.stdin.destroy());
process.once('SIGINT', () => process.stdin.destroy());
main().catch(() => {
  process.stderr.write('Local Portal staging is unavailable.\n');
  process.exitCode = 1;
});
