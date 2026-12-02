// Explicit setup only: print a disabled stdio or legacy SSE row; write nothing.
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

export function stdioPatch({command = process.execPath,
  script = fileURLToPath(new URL('./cli.mjs', import.meta.url)), cwd = dirname(script)} = {}) {
  return [{insert:[{id:'gxde-mcp-text', name:'@deepseek-ai/dsh-mcp-client', disabled:true,
    config:{serverName:'gxde_text', transport:'stdio', command, args:[script, '--stdio'], cwd,
      toolCallTimeoutMs:3000, failOnStartupError:true, reconnect:{enabled:false}}}]}];
}
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const args = process.argv.slice(2);
  if (!args.length || (args.length === 1 && args[0] === '--stdio')) {
    process.stdout.write(JSON.stringify(stdioPatch(), null, 2) + '\n');
  } else if (args.length === 2 && args[0] === '--sse') {
    const { legacySsePatch } = await import('./legacy-config.mjs');
    try { process.stdout.write(JSON.stringify(legacySsePatch(args[1]), null, 2) + '\n'); }
    catch (error) { process.stderr.write(error.message + '\n'); process.exitCode = 2; }
  } else {
    process.stderr.write('Use --stdio or --sse LOOPBACK_URL. For Streamable HTTP use the native streamable-http transport.\n');
    process.exitCode = 2;
  }
}
