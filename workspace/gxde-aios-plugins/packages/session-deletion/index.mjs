// SPDX-License-Identifier: MIT
// Copyright (c) 2026 GXDE AIOS contributors
// Author: PublicOwnerAuthor. Sole transport adapter; storage mutation stays in DSH.
export const name = 'gxde-session-deletion';
export const inject = ['webServer', 'connection', 'agentLoop', 'sessionPersistence'];

const routes = {
  '/dsh-go/v1/sessions/deletion': 'GET',
  '/dsh-go/v1/sessions/delete': 'POST',
};
function reply(response, status, value, extra = {}) {
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    ...extra,
  });
  response.end(JSON.stringify(value));
}
function error(code, message, sessionId) {
  return { deleted: false, ...(sessionId === undefined ? {} : { sessionId }), error: { code, message } };
}
async function body(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 4096) throw new Error('Request body exceeds 4096 bytes.');
    chunks.push(chunk);
  }
  const value = JSON.parse(Buffer.concat(chunks, size).toString('utf8'));
  if (!value || Array.isArray(value) || typeof value !== 'object' ||
      Object.keys(value).length !== 1 || typeof value.sessionId !== 'string' ||
      value.sessionId.length === 0 || value.sessionId.length > 1024) {
    throw new Error('Exactly one nonempty sessionId is required.');
  }
  return value.sessionId;
}

/** Named exact routes outrank a bridge prefix. No alternate unauthenticated listener. */
export function apply(ctx) {
  const inFlight = new Set();
  let closing = false;
  for (const [path, method] of Object.entries(routes)) {
    ctx.webServer.register({ kind: 'exact', path, handler(request, response) {
      const work = (async () => {
        const admission = ctx.connection.admit(request);
        if ('rejection' in admission) {
          reply(response, admission.rejection, error('unavailable', 'Authentication is required.'));
          return;
        }
        if (admission.peer.disposed || admission.peer.principal.kind !== 'owner') {
          reply(response, 403, error('unavailable', 'Only the authenticated owner may delete sessions.'));
          return;
        }
        if (request.method !== method) {
          reply(response, 405, error('unavailable', 'Method not allowed.'), { allow: method });
          return;
        }
        const installed = ctx.agentLoop.deletionVersion === 1 &&
          ctx.sessionPersistence.deletionAuthority?.version === 1;
        if (method === 'GET') {
          const capability = !closing && installed
            ? await ctx.sessionPersistence.deletionCapability()
            : { version: 1, supported: false };
          reply(response, 200, capability);
          return;
        }
        let id;
        try { id = await body(request); }
        catch (failure) {
          reply(response, 400, error('unavailable', failure.message));
          return;
        }
        if (closing || !installed) {
          reply(response, 503, error('unavailable', 'The owning service is unavailable.', id));
          return;
        }
        // Each explicit native POST is one operation; no batch expansion or replay.
        const receipt = await ctx.agentLoop.deleteSession(id);
        reply(response, receipt.deleted ? 200 : receipt.error.code === 'not-found' ? 404 : 409, receipt);
      })().catch(failure => {
        ctx.logger.warn('session deletion request failed: %s', failure);
        if (!response.headersSent) reply(response, 503, error('unavailable', 'The operation could not be completed.'));
        else response.end();
      });
      inFlight.add(work);
      return work.finally(() => inFlight.delete(work));
    }});
  }
  ctx.effect(() => async () => {
    closing = true;
    await Promise.allSettled([...inFlight]);
  });
}
