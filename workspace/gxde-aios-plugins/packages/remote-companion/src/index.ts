import type { Context } from '@deepseek-ai/cordis';
import type { TypertGateway } from '@deepseek-ai/dsh-api-gateway';
import type { RemoteEventDownlinkFrame, RemoteEventResult } from '@deepseek-ai/dsh-api-gateway/stream-protocol';
import type { SessionControlFrame, SessionListValue } from '@deepseek-ai/dsh-api-session-controller';
import { serverResponseSchema } from '@deepseek-ai/dsh-client-connection';
import type { ConnectionFetchHandler } from '@deepseek-ai/dsh-client-connection';
import type { PeerScope } from '@deepseek-ai/dsh-typert-protocol';
import type { AskUserQuestionAnswer, UserQuestionProjectionView } from '@deepseek-ai/dsh-user-questions';
import { NativeCompanionState } from './state.js';
import type { CompanionGeneration, PendingRequestReference } from './state.js';
import { readRemoteStatus, unavailableRemote } from './remote.js';
import type { NativeRemoteHost, RemoteStatus } from './remote.js';

export { NativeCompanionState } from './state.js';
export type { CompanionGeneration, CompanionSnapshot, PendingRequest, PendingRequestReference } from './state.js';
export { readRemoteStatus, projectRemoteStatus } from './remote.js';
export type { NativeHostStatus, NativeRemoteHost, NativePairingView, PairingSummary, RemoteStatus } from './remote.js';

export const name = 'gxde-plugin-remote-companion';
export interface Config {
  /** Stable deployment identity; absent stays null until native dshRemote supplies it. */
  hostId?: string;
  /** ds-harness-remote has status reads, not a status subscription. Zero disables automatic reads. */
  statusIntervalMs?: number;
}

declare module '@deepseek-ai/cordis' {
  interface Context { gxdeRemoteCompanion: RemoteCompanion; }
}

interface NativeEngine {
  readonly gateway: TypertGateway;
  readonly responses: ConnectionFetchHandler;
}

export class CompanionError extends Error {
  constructor(readonly code: string) {
    super(code);
    this.name = 'CompanionError';
  }
}

export interface ResponseReceipt {
  /** Acceptance is NOT proof the requested tool or any local input executed. */
  readonly status: 'accepted' | 'already-settled' | 'in-flight';
  readonly eventId: string;
}

export interface QuestionWait extends AsyncIterable<{ remainingMs: number }> {
  /** Releases the native timed-wait claim; never answers the question. Active
   * iteration retains the native gateway/cancelled failure on cancellation. */
  dispose(): void;
}

function readiness() {
  let resolve!: () => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<void>((yes, no) => { resolve = yes; reject = no; });
  // Stream failure can precede the caller awaiting this barrier.
  void promise.catch(() => {});
  return { promise, resolve, reject };
}

const emptyUplink: AsyncIterable<never> = {
  async *[Symbol.asyncIterator]() {},
};

/**
 * One explicitly admitted, borrowed native Peer. No owner Peer is ever minted,
 * no HTTP/WS listener is installed, and there is no caller-selected endpoint.
 * Native Gateway authorizes every read, stream and response with this same Peer.
 * Pairing and model-tool approval do not create a desktop-control lease or local
 * input consent; the local executor's confirmation remains independently required.
 */
export class CompanionPeer {
  #state = new NativeCompanionState();
  #lifetime?: AbortController;
  #clientId?: RemoteEventResult['clientId'];
  #tasks = new Set<Promise<void>>();
  #claims = new Map<string, AbortController>();
  #responses = new Set<string>();
  #lateAnswers = new Set<string>();
  #closed = false;
  #connecting?: Promise<void>;
  #removePeerAbort: () => void;

  constructor(private readonly engine: NativeEngine, private readonly peer: PeerScope, private readonly released: () => void) {
    const abort = () => this.#disconnect('native-peer-disconnected');
    peer.signal.addEventListener('abort', abort, { once: true });
    this.#removePeerAbort = () => peer.signal.removeEventListener('abort', abort);
  }

  snapshot() { return this.#state.snapshot(); }
  subscribe(listener: Parameters<NativeCompanionState['subscribe']>[0]) { return this.#state.subscribe(listener); }

  /** Explicit resubscription only. Never replays a prompt, approval or answer. */
  reconnect(): Promise<void> {
    if (this.#connecting) return this.#connecting;
    const operation = this.#connect();
    this.#connecting = operation;
    const clear = () => { if (this.#connecting === operation) this.#connecting = undefined; };
    void operation.then(clear, clear);
    return operation;
  }

  async #connect(): Promise<void> {
    if (this.#closed) throw new CompanionError('companion-closed');
    if (this.peer.signal.aborted) throw new CompanionError('native-peer-disconnected');
    this.#disconnect();
    await Promise.all(this.#tasks);
    // Draining the previous streams yields to both close() and Peer disposal.
    if (this.#closed) throw new CompanionError('companion-closed');
    if (this.peer.signal.aborted) throw new CompanionError('native-peer-disconnected');
    const controller = new AbortController();
    this.#lifetime = controller;
    const signal = AbortSignal.any([controller.signal, this.peer.signal]);
    const generation = this.#state.begin();
    const eventsReady = readiness();
    const controlReady = readiness();
    const abort = () => {
      eventsReady.reject(new CompanionError('native-stream-disconnected'));
      controlReady.reject(new CompanionError('native-stream-disconnected'));
    };
    signal.addEventListener('abort', abort, { once: true });
    const failed = (error: unknown) => {
      eventsReady.reject(error);
      controlReady.reject(error);
      if (this.#state.active(generation)) this.#disconnect('native-stream-disconnected');
    };
    this.#launch(async () => {
      const stream = await this.engine.gateway.wireStream.open('$events', { args: {} }, emptyUplink, this.peer, signal);
      for await (const value of stream) {
        if (signal.aborted || !this.#state.active(generation)) break;
        const frame = value as RemoteEventDownlinkFrame;
        if (frame.type === 'ready') {
          if (this.#clientId && this.#clientId !== frame.clientId) throw new CompanionError('native-generation-changed');
          this.#clientId = frame.clientId;
          eventsReady.resolve();
        }
        if (frame.type === 'cancel') this.#releaseClaim(frame.eventId);
        this.#state.event(generation, frame);
      }
      if (!signal.aborted) throw new CompanionError('native-events-ended');
    }, failed);
    try {
      await eventsReady.promise;
      this.#launch(async () => {
        const stream = await this.engine.gateway.stream({ namespace: 'session', method: 'control', args: {}, peer: this.peer, signal });
        for await (const value of stream) {
          if (signal.aborted || !this.#state.active(generation)) break;
          const frame = value as SessionControlFrame;
          this.#state.control(generation, frame);
          if (frame.type === 'baseline') controlReady.resolve();
        }
        if (!signal.aborted) throw new CompanionError('native-control-ended');
      }, failed);
      await controlReady.promise;
      // The stock generated descriptor deliberately names this argument `_request`.
      const list = await this.engine.gateway.invoke({ namespace: 'session', method: 'list', args: { _request: {} }, peer: this.peer, signal }) as SessionListValue;
      signal.throwIfAborted();
      this.#state.replaceSessions(generation, list);
    } catch (error) {
      failed(error);
      throw error;
    } finally {
      signal.removeEventListener('abort', abort);
    }
  }

  respondApproval(request: PendingRequestReference, decision: 'allowed-once' | 'rejected' | 'cancelled' | 'unavailable' | 'pass'): Promise<ResponseReceipt> {
    const outcome: RemoteEventResult['outcome'] = decision === 'pass' ? { kind: 'next' } : { kind: 'result', value: decision };
    return this.#respond(request, 'approval/request', outcome);
  }

  answerQuestion(request: PendingRequestReference, answer: AskUserQuestionAnswer): Promise<ResponseReceipt> {
    return this.#respond(request, 'user-questions/request', { kind: 'result', value: answer });
  }

  rejectQuestion(request: PendingRequestReference, code?: 'ASK_TIMED_OUT'): Promise<ResponseReceipt> {
    return this.#respond(request, 'user-questions/request', {
      kind: 'rejected', error: { name: 'UserQuestionError', message: code ? 'timed out' : 'declined', ...(code ? { code } : {}) },
    });
  }

  async claimQuestionWait(request: PendingRequestReference): Promise<QuestionWait> {
    const { generation, signal } = this.#ready(request);
    const { eventId } = request;
    const pending = this.#state.pending(eventId);
    if (pending?.event !== 'user-questions/request') throw new CompanionError('question-not-pending');
    const wait = pending.request.wait as { callId: string; timed?: boolean } | undefined;
    if (!wait?.timed) throw new CompanionError('question-not-timed');
    if (this.#claims.has(eventId)) throw new CompanionError('question-already-claimed');
    const controller = new AbortController();
    this.#claims.set(eventId, controller);
    const lifetime = AbortSignal.any([signal, controller.signal]);
    const release = () => {
      controller.abort();
      if (this.#claims.get(eventId) === controller) this.#claims.delete(eventId);
    };
    try {
      const stream = await this.engine.gateway.stream({ namespace: 'userQuestions', method: 'attachWait', args: { agentId: pending.agentId, callId: wait.callId }, peer: this.peer, signal: lifetime });
      if (!this.#state.active(generation) || !this.#state.pending(eventId)) throw new CompanionError('question-not-pending');
      return {
        dispose: release,
        async *[Symbol.asyncIterator]() {
          try {
            for await (const value of stream) {
              if (lifetime.aborted) break;
              yield value as { remainingMs: number };
            }
          } finally { release(); }
        },
      };
    } catch (error) { release(); throw error; }
  }

  /** Only the native continued projection permits this distinct response path. */
  async answerContinuedQuestion(observed: CompanionGeneration, sessionId: string, callId: string, answer: AskUserQuestionAnswer): Promise<boolean> {
    const { generation, signal } = this.#ready(observed);
    const questions = this.snapshot().projections[sessionId]?.values.userQuestions as unknown as UserQuestionProjectionView | undefined;
    if (!questions?.active.some(question => question.callId === callId && question.state === 'continued')) throw new CompanionError('question-not-continued');
    const key = JSON.stringify([sessionId, callId]);
    if (this.#lateAnswers.has(key)) throw new CompanionError('question-answer-in-flight');
    this.#lateAnswers.add(key);
    try {
      const accepted = await this.engine.gateway.invoke({ namespace: 'userQuestions', method: 'answer', args: { agentId: sessionId, callId, answer }, peer: this.peer, signal });
      if (!this.#state.active(generation)) throw new CompanionError('native-generation-changed');
      return accepted === true;
    } finally { this.#lateAnswers.delete(key); }
  }

  async close(): Promise<void> {
    if (this.#closed) return;
    this.#closed = true;
    this.#removePeerAbort();
    this.#disconnect();
    this.#state.close();
    this.released();
    await Promise.all(this.#tasks);
  }

  #ready(observed: CompanionGeneration) {
    const current = this.snapshot();
    if (current.status !== 'ready' || !this.#lifetime || !this.#clientId) throw new CompanionError('native-stream-not-ready');
    if (observed.generation !== current.generation || observed.clientId !== this.#clientId) throw new CompanionError('native-generation-changed');
    this.peer.signal.throwIfAborted();
    return { generation: this.snapshot().generation, signal: AbortSignal.any([this.#lifetime.signal, this.peer.signal]), clientId: this.#clientId };
  }

  async #respond(request: PendingRequestReference, event: 'approval/request' | 'user-questions/request', outcome: RemoteEventResult['outcome']): Promise<ResponseReceipt> {
    const { generation, signal } = this.#ready(request);
    const { clientId, eventId } = request;
    if (this.#state.settled(eventId)) return { status: 'already-settled', eventId };
    const pending = this.#state.pending(eventId);
    if (!pending || pending.event !== event) throw new CompanionError('request-not-pending');
    if (this.#responses.has(eventId)) return { status: 'in-flight', eventId };
    this.#responses.add(eventId);
    this.#state.response(generation, eventId, 'sending');
    try {
      // Existing authenticated Connection endpoint and envelope, dispatched
      // entirely in process. Never use a browser owner or an invented host method.
      const rpcId = crypto.randomUUID();
      const response = await this.engine.responses.fetch(new Request('http://localhost/api/$events/result', {
        method: 'POST', headers: { 'content-type': 'application/json' }, signal,
        body: JSON.stringify({ type: 'client-request', rpcId, method: '$events/result', payload: { args: { clientId, eventId, outcome } } }),
      }), this.peer);
      if (!response.ok) throw new CompanionError('native-response-unavailable');
      const envelope = serverResponseSchema.parse(await response.json());
      if (envelope.rpcId !== rpcId) throw new CompanionError('native-response-mismatch');
      if (!envelope.result.ok) {
        this.#state.response(generation, eventId, 'pending');
        throw new CompanionError(envelope.result.error.code);
      }
      if (!this.#state.active(generation)) throw new CompanionError('native-generation-changed');
      this.#state.response(generation, eventId, 'accepted');
      this.#releaseClaim(eventId);
      return { status: 'accepted', eventId };
    } catch (error) {
      // Unknown response outcomes are never silently retried on reconnect.
      if (!(error instanceof CompanionError)) this.#state.response(generation, eventId, 'unknown');
      else if (error.code === 'native-response-unavailable' || error.code === 'native-response-mismatch') this.#state.response(generation, eventId, 'unknown');
      throw error;
    } finally { this.#responses.delete(eventId); }
  }

  #releaseClaim(eventId: string): void {
    this.#claims.get(eventId)?.abort();
    this.#claims.delete(eventId);
  }

  #disconnect(errorCode?: string): void {
    this.#state.disconnect(this.snapshot().generation, errorCode);
    this.#clientId = undefined;
    this.#lifetime?.abort();
    for (const claim of this.#claims.values()) claim.abort();
    this.#claims.clear();
  }

  #launch(run: () => Promise<void>, failed: (error: unknown) => void): void {
    const task = run().catch(failed);
    this.#tasks.add(task);
    void task.then(() => this.#tasks.delete(task));
  }
}

/** Cordis-only integration facade. This is intentionally not Typert-exported. */
export class RemoteCompanion {
  #remote?: () => NativeRemoteHost | undefined;
  #engine?: NativeEngine;
  #status: RemoteStatus;
  #refresh?: Promise<RemoteStatus>;
  #readingRemote?: NativeRemoteHost;
  #peers = new Set<CompanionPeer>();
  #listeners = new Set<(status: RemoteStatus) => void>();
  #closed = false;

  constructor(private readonly hostId: string | null) { this.#status = unavailableRemote(hostId); }
  status(): RemoteStatus { return this.#status; }
  subscribe(listener: (status: RemoteStatus) => void): () => void {
    this.#listeners.add(listener);
    listener(this.#status);
    return () => { this.#listeners.delete(listener); };
  }

  /** Status is native read-only. Pairing start/confirm/QR remain upstream-local. */
  refreshRemote(): Promise<RemoteStatus> {
    if (this.#closed) return Promise.resolve(this.#status);
    const resolveRemote = this.#remote;
    const remote = resolveRemote?.();
    if (!remote) {
      if (this.#status.available) this.#publish(unavailableRemote(this.hostId));
      return Promise.resolve(this.#status);
    }
    if (this.#refresh && this.#readingRemote === remote) return this.#refresh;
    const operation = readRemoteStatus(remote, this.hostId).then(status => {
      if (!this.#closed && this.#remote === resolveRemote && resolveRemote?.() === remote) this.#publish(status);
      return this.#status;
    });
    this.#refresh = operation;
    this.#readingRemote = remote;
    void operation.finally(() => {
      if (this.#refresh === operation) {
        this.#refresh = undefined;
        this.#readingRemote = undefined;
      }
    });
    return operation;
  }

  /** Caller supplies the Peer already admitted by native Connection/carrier. */
  async openPeer(peer: PeerScope): Promise<CompanionPeer> {
    if (this.#closed) throw new CompanionError('companion-closed');
    if (!this.#engine) throw new CompanionError('native-services-unavailable');
    let view!: CompanionPeer;
    view = new CompanionPeer(this.#engine, peer, () => { this.#peers.delete(view); });
    this.#peers.add(view);
    try { await view.reconnect(); return view; }
    catch (error) { await view.close(); throw error; }
  }

  /** Resolve the current Cordis service; native Server changes replace its Host instance. */
  bindRemote(remote: () => NativeRemoteHost | undefined): () => void {
    this.#remote = remote;
    this.#refresh = undefined;
    this.#readingRemote = undefined;
    return () => {
      if (this.#remote !== remote) return;
      this.#remote = undefined;
      this.#refresh = undefined;
      this.#readingRemote = undefined;
      this.#publish(unavailableRemote(this.hostId));
    };
  }

  /** Internal Cordis lifecycle binding; loss closes every borrowed view. */
  bindEngine(engine: NativeEngine): () => Promise<void> {
    this.#engine = engine;
    return async () => {
      if (this.#engine !== engine) return;
      this.#engine = undefined;
      await Promise.all([...this.#peers].map(view => view.close()));
    };
  }

  async close(): Promise<void> {
    if (this.#closed) return;
    this.#closed = true;
    this.#remote = undefined;
    this.#engine = undefined;
    await Promise.all([...this.#peers].map(view => view.close()));
    this.#publish(unavailableRemote(this.hostId));
    this.#listeners.clear();
  }

  #publish(status: RemoteStatus): void {
    this.#status = status;
    for (const listener of this.#listeners) listener(status);
  }
}

export function apply(ctx: Context, config: Config = {}): void {
  if (config.hostId !== undefined && !config.hostId.trim()) throw new CompanionError('invalid-host-id');
  const interval = config.statusIntervalMs ?? 1500;
  if (!Number.isSafeInteger(interval) || interval < 0 || interval > 2_147_483_647) throw new CompanionError('invalid-status-interval');
  const companion = new RemoteCompanion(config.hostId ?? null);
  ctx.provide('gxdeRemoteCompanion', companion);
  ctx.effect(() => () => companion.close(), 'remote-companion lifecycle');
  ctx.inject(['typertGateway', 'connection'], native => {
    const release = companion.bindEngine({ gateway: native.typertGateway, responses: native.connection.createSharedFetchHandler('/api') });
    native.effect(() => release, 'remote-companion native sessions');
  });
  ctx.inject(['dshRemote'], native => {
    const release = companion.bindRemote(() => native.get('dshRemote') as NativeRemoteHost | undefined);
    let active = true;
    let timer: NodeJS.Timeout | undefined;
    const read = async () => {
      await companion.refreshRemote();
      if (active && interval > 0) timer = setTimeout(() => { void read(); }, interval).unref();
    };
    native.effect(() => () => {
      active = false;
      clearTimeout(timer);
      release();
    }, 'remote-companion native pairing reads');
    void read();
  });
}
