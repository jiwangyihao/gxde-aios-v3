// Private worker of the bundled staging launcher. No shell, model, Web Host, or external listener.
import { once } from 'node:events';
import { runStandalone } from './local-writer.js';
import type { PortalConfig } from './types.js';

if (process.argv.length !== 2 || !process.send || !process.connected) {
  process.exitCode = 2;
} else {
  try {
    // Only the parent pipe selects the profile. No CLI option or global environment grant.
    const [config] = await once(process, 'message');
    const state = await runStandalone(config as PortalConfig);
    if (process.connected) process.send(state, () => { if (process.connected) process.disconnect?.(); });
  } catch {
    if (process.connected) process.send('failed', () => { if (process.connected) process.disconnect?.(); });
    process.exitCode = 1;
  }
}
