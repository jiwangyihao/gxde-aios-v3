import type { ConnectionFetchRoute } from '@deepseek-ai/dsh-client-connection';
import type { PortalService } from './index.js';
import type { StageInput } from './types.js';
import { PortalError } from './types.js';
import { errorCode, StagingCapacityError } from './storage.js';
import { stageBatchLimits } from './staging-input.js';
import { isRecord } from './type-guard.js';

const headers = { 'Cache-Control': 'no-store' };
const maxBodyBytes = 48 * 1024 * 1024;
const base64Alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const invalid = () => new PortalError('invalid', 'Invalid staging request.');
const only = (input: Record<string, unknown>, keys: readonly string[]) => Object.keys(input).every(key => keys.includes(key));

function identifier(input: unknown): string {
  if (typeof input !== 'string' || !input.length || input.length > 1024 || input.includes('\0')) throw invalid();
  return input;
}

function identifiers(input: unknown): string[] {
  if (!Array.isArray(input)) throw invalid();
  if (input.length > stageBatchLimits.items) throw new PortalError('limit', 'Too many staging identifiers.');
  return input.map(identifier);
}

function binary(input: unknown): Buffer {
  if (typeof input !== 'string') throw invalid();
  if (input.length > Math.ceil(stageBatchLimits.bytes / 3) * 4) throw new PortalError('limit', 'Encoded attachment byte limit exceeded.');
  if (input.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(input)) throw invalid();
  const padding = input.endsWith('==') ? 2 : input.endsWith('=') ? 1 : 0;
  // Buffer.from is deliberately permissive. Reject noncanonical padding bits instead of silently repairing them.
  if ((padding === 2 && base64Alphabet.indexOf(input[input.length - 3]) % 16 !== 0)
    || (padding === 1 && base64Alphabet.indexOf(input[input.length - 2]) % 4 !== 0)) throw invalid();
  return Buffer.from(input, 'base64');
}

function stageInput(input: unknown): StageInput {
  if (!isRecord(input)) throw invalid();
  if (input.kind === 'text') {
    if (!only(input, ['kind', 'name', 'text']) || typeof input.text !== 'string'
      || (input.name !== undefined && typeof input.name !== 'string')) throw invalid();
    return { kind: 'text', text: input.text, ...(input.name === undefined ? {} : { name: input.name }) };
  }
  if ((input.kind !== 'image' && input.kind !== 'file') || !only(input, ['kind', 'name', 'mediaType', 'data'])
    || typeof input.name !== 'string' || typeof input.mediaType !== 'string') throw invalid();
  return { kind: input.kind, name: input.name, mediaType: input.mediaType, bytes: binary(input.data) };
}

async function readInput(request: Request): Promise<Record<string, unknown>> {
  if (request.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/json') throw invalid();
  const declared = request.headers.get('content-length');
  if (declared !== null) {
    if (!/^\d+$/.test(declared)) throw invalid();
    if (Number(declared) > maxBodyBytes) throw new PortalError('limit', 'Staging request body limit exceeded.');
  }
  // The native buffered carrier already applies its finite transport cap, including chunked bodies.
  const bytes = await request.arrayBuffer();
  if (bytes.byteLength > maxBodyBytes) throw new PortalError('limit', 'Staging request body limit exceeded.');
  let input: unknown;
  try { input = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)); }
  catch (error) {
    if (error instanceof SyntaxError || error instanceof TypeError) throw invalid();
    throw error;
  }
  if (!isRecord(input) || !Number.isSafeInteger(input.expectedRevision) || Number(input.expectedRevision) < 0) throw invalid();
  return input;
}

function failure(error: unknown): Response {
  if (error instanceof PortalError) {
    const status = error.code === 'revision' ? 409 : error.code === 'limit' ? 413 : error.code === 'missing' ? 404
      : error.code === 'closed' || error.code === 'busy' || error.code === 'unavailable' ? 503 : error.code === 'corrupt' ? 500 : 400;
    return Response.json({ ok: false, code: error.code === 'invalid' ? 'portal/invalid-request' : `portal/${error.code}`,
      ...(error instanceof StagingCapacityError && { maxItems: error.maxItems }) }, { status, headers });
  }
  if (error instanceof DOMException && error.name === 'AbortError') {
    return Response.json({ ok: false, code: 'portal/unavailable' }, { status: 503, headers });
  }
  // Native filesystem failures must never become an input error or an acknowledged mutation.
  if (errorCode(error) !== undefined) return Response.json({ ok: false, code: 'portal/storage-failure' }, { status: 500, headers });
  throw error;
}

/** Authentication and owner-Peer admission are enforced by stock Connection before this handler. */
export function stagingRoute(service: PortalService): ConnectionFetchRoute {
  const scope = Object.freeze({ hostId: service.hostId, workspaceId: null, sessionId: null });
  return {
    path: '/api/gxde-portal/v1/staging',
    methods: ['GET', 'POST'],
    requestBody: 'buffered',
    async fetch(request) {
      try {
        if (new URL(request.url).search) throw invalid();
        if (request.method === 'GET') return Response.json({ ok: true, snapshot: await service.readSnapshot(scope) }, { headers });
        const input = await readInput(request);
        const revision = Number(input.expectedRevision);
        switch (input.op) {
          case 'stage': {
            if (!only(input, ['op', 'expectedRevision', 'items']) || !Array.isArray(input.items) || !input.items.length) throw invalid();
            if (input.items.length > stageBatchLimits.items) throw new PortalError('limit', 'Staging batch item limit exceeded.');
            const result = await service.stageBatch(scope, input.items.map(stageInput), revision, request.signal);
            return Response.json({ ok: true, ...result }, { headers });
          }
          case 'reorder': case 'remove': {
            if (!only(input, ['op', 'expectedRevision', 'itemIds'])) throw invalid();
            const ids = identifiers(input.itemIds);
            const snapshot = await service[input.op](scope, ids, revision);
            return Response.json({ ok: true, snapshot }, { headers });
          }
          case 'update': {
            if (!only(input, ['op', 'expectedRevision', 'itemId', 'patch']) || !isRecord(input.patch)
              || !only(input.patch, ['pinned']) || typeof input.patch.pinned !== 'boolean') throw invalid();
            const snapshot = await service.update(scope, identifier(input.itemId), { pinned: input.patch.pinned }, revision);
            return Response.json({ ok: true, snapshot }, { headers });
          }
          case 'prepareAction': {
            if (!only(input, ['op', 'action', 'itemId', 'expectedRevision']) || input.action !== 'speak') throw invalid();
            const prepared = await service.prepareAction(scope, identifier(input.itemId), 'speak', revision);
            return Response.json({
              ok: true, action: prepared.action, requiresUserConfirmation: prepared.requiresUserConfirmation,
              itemId: prepared.item.id, revision: prepared.revision, source: prepared.source,
              ...(prepared.source === 'text' ? { text: prepared.text } : { sha256: prepared.sha256 }),
            }, { headers });
          }
          case 'bytes': {
            if (!only(input, ['op', 'expectedRevision', 'itemId'])) throw invalid();
            const result = await service.readStagedBytes(scope, identifier(input.itemId), revision);
            return Response.json({ ok: true, data: result.bytes.toString('base64'), sha256: result.sha256, byteLength: result.byteLength }, { headers });
          }
          default: throw invalid();
        }
      } catch (error) { return failure(error); }
    },
  };
}
