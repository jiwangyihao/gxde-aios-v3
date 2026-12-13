// Owned negative cases: no MCP reply, discovery, network or business operation.
import { createHash } from 'node:crypto';
import { appendFileSync, writeSync } from 'node:fs';
import { join } from 'node:path';

const [, , mode, argument] = process.argv;
const keys = Object.keys(process.env).filter(k => /^F115_KEY_[a-f0-9]{24}$/.test(k));
if (process.argv.length !== 4 || !['--exit', '--diagnostic'].includes(mode) || keys.length !== 1 ||
    process.env.F115_SAMPLE !== 'public' || process.env.HOME !== process.cwd() || process.env.NODE_OPTIONS) {
  process.exitCode = 64;
} else {
  const sha = value => createHash('sha256').update(value).digest('hex');
  const diagnostic = mode === '--diagnostic' ? 'Local test server: startup failed.\n' : '';
  const stderrBytes = diagnostic ? writeSync(2, diagnostic) : 0;
  process.on('exit', code => {
    const proof = { pid: process.pid, ppid: process.ppid, code, stderrBytes,
      input: [process.argv0, argument, keys[0], process.env[keys[0]]].map(sha) };
    appendFileSync(join(process.cwd(), 'f115-startup-exits.jsonl'), JSON.stringify(proof) + '\n', { mode: 0o600 });
  });
  process.exitCode = diagnostic ? 42 : 41;
}
