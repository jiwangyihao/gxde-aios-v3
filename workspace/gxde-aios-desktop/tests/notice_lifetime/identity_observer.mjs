// Read-only identity receipt for the real DSH Host, never an approval answerer.
import {appendFileSync, readlinkSync, statSync} from 'node:fs';
import {join} from 'node:path';

export const name = 'w1-notice-lifetime-observer';
export const inject = ['connection', 'typertGateway'];
export function apply(ctx) {
  const home = process.env.HOME;
  if (home !== '/tmp/g/host' || (statSync(home).mode & 0o077)
      || process.env.W1_LIFECYCLE_CASE !== 'background'
      || readlinkSync('/proc/self/ns/net') === process.env.W1_OUTER_NET
      || readlinkSync('/proc/self/ns/mnt') === process.env.W1_OUTER_MNT)
    throw new Error('private notification journey required');
  const path = join(home, 'notice-identities.jsonl'), seen = new Set();
  // The public pending-input view omits eventId. Inspect the current Host's native
  // queued frames, without opening another answering stream or changing the map.
  // A normal read-only history request supplies an explicit Host processing boundary.
  ctx.on('connection/request', (req, res, next) => {
    if (req.method === 'POST' && new URL(req.url, 'http://127.0.0.1').pathname === '/api/session/events') {
      res.once('finish', () => {
        for (const {frame} of ctx.typertGateway.pendingRemoteEvents.values()) {
          if (frame.event !== 'approval/request' || seen.has(frame.eventId)) continue;
          seen.add(frame.eventId);
          appendFileSync(path, JSON.stringify({source: 'native-pending-waterfall', hostPid: process.pid,
            eventId: frame.eventId, sessionId: String(frame.agentId), callId: frame.request.callId}) + '\n', {mode: 0o600});
        }
      });
    }
    return next();
  });
}
