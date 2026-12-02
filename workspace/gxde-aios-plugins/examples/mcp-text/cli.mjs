// stdout is reserved for MCP in stdio mode; HTTP startup diagnostics use stderr.
import { runStdio, startHttp, startLegacySse } from './server.mjs';

if (process.argv.length === 3 && process.argv[2] === '--stdio') {
  runStdio();
} else if (process.argv.length === 4 && (process.argv[2] === '--http' || process.argv[2] === '--sse') && /^\d{1,5}$/.test(process.argv[3]) && Number(process.argv[3]) <= 65535) {
  const legacy = process.argv[2] === '--sse';
  const server = await (legacy ? startLegacySse : startHttp)({port:Number(process.argv[3])});
  process.stderr.write('Read-only MCP endpoint: http://127.0.0.1:' + server.port + (legacy ? '/sse\n' : '/mcp\n'));
  const close = () => { void server.close().catch(() => { process.exitCode = 1; }); };
  process.once('SIGINT', close);
  process.once('SIGTERM', close);
} else {
  process.stderr.write('Usage: node cli.mjs --stdio | --http PORT | --sse PORT\nHTTP modes are loopback only; 0 chooses a private port. --sse opts into legacy HTTP+SSE.\n');
  process.exitCode = 2;
}
