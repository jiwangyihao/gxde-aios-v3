import type { ConnectionFetchRoute } from '@deepseek-ai/dsh-client-connection';
import type { TodoService } from './index.js';
import { TodoStorageFailure } from './storage.js';

const headers = { 'Cache-Control': 'no-store' };

function malformed(): Response {
  return Response.json({ ok: false, code: 'todo/invalid-request' }, { status: 400, headers });
}

function storageFailure(error: unknown): Response {
  if (!(error instanceof TodoStorageFailure)) throw error;
  return Response.json({ ok: false, code: 'todo/storage-failure' }, { status: 500, headers });
}

/** Authentication and owner-Peer authorization belong to the native exact-route registry. */
export function userTodoRoute(service: TodoService): ConnectionFetchRoute {
  return {
    path: '/api/gxde-todo/v1/users',
    methods: ['GET', 'POST'],
    requestBody: 'buffered',
    async fetch(request) {
      if (request.method === 'GET') {
        try { return Response.json({ ok: true, snapshot: await service.readUsers() }, { headers }); }
        catch (error) { return storageFailure(error); }
      }
      let input: unknown;
      try {
        input = await request.json();
      } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        return malformed();
      }
      let result;
      try {
        // Only synchronous input validation is a 400. A failed commit has no success receipt.
        result = service.mutateUsers(input);
      } catch (error) {
        return error instanceof TypeError ? malformed() : storageFailure(error);
      }
      return result.then(value => Response.json(value, { headers }), storageFailure);
    },
  };
}
