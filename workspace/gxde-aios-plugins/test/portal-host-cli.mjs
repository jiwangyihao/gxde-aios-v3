// Test-only supervisor. The fixture sets a credential-free HOME before importing DSH.
import { startPortalHost } from './portal-host.mjs';

if (process.argv.length !== 3) {
  process.stderr.write('Usage: node test/portal-host-cli.mjs <fresh-private-directory>\n');
  process.exitCode = 2;
} else {
  const stopped = Promise.withResolvers();
  const stop = () => stopped.resolve();
  process.stdin.once('end', stop);
  process.stdin.once('error', stop);
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
  process.stdin.resume();
  if (process.stdin.readableEnded) stop();
  let host;
  try {
    host = await startPortalHost(process.argv[2]);
    // No URL, cookie, token or ready object is ever printed. Read the private file.
    process.stdout.write('PORTAL_HOST_READY\n');
    await stopped.promise;
  } catch {
    process.stderr.write('PORTAL_HOST_FAILED: use a fresh empty owner-only sandbox and the pinned Node 24 runtime.\n');
    process.exitCode = 1;
  } finally {
    try { await host?.close(); } catch {
      process.stderr.write('PORTAL_HOST_TEARDOWN_FAILED\n');
      process.exitCode = 1;
    }
    process.stdin.pause();
    process.stdin.removeListener('end', stop);
    process.stdin.removeListener('error', stop);
    process.removeListener('SIGTERM', stop);
    process.removeListener('SIGINT', stop);
  }
}
