import { createHash } from 'node:crypto';
import { realpath } from 'node:fs/promises';

// acpx consults its sessionKey cache before sending session/resume. A display
// name is never an identity for an explicit restore, even in the same cwd.
export async function ensureAcpSession(client, { agent, cwd, name, sessionId }) {
  const directory = await realpath(cwd);
  const restoring = sessionId !== undefined;
  const binding = restoring ? sessionId : name;
  if (typeof binding !== 'string' || !binding.trim()) throw new Error('Missing ACP session identity');
  const sessionKey = createHash('sha256').update(JSON.stringify([
    agent, directory, restoring ? 'resume' : 'name', binding,
  ])).digest('hex');
  const handle = await client.ensureSession({ agent, cwd: directory, mode: 'persistent', sessionKey,
    ...(restoring ? { resumeSessionId: sessionId } : {}) });
  if (!handle.backendSessionId || restoring && handle.backendSessionId !== sessionId) {
    throw new Error('ACP returned a different session; no prompt was sent');
  }
  return handle;
}
