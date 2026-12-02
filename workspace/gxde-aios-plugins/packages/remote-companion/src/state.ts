import type { SessionControlFrame, SessionListValue, SessionProjectionBaseline, SessionSummary } from '@deepseek-ai/dsh-api-session-controller';
import type { RemoteEventClientId, RemoteEventDownlinkFrame, RemoteEventId, RemoteEventInvocationFrame } from '@deepseek-ai/dsh-api-gateway/stream-protocol';

/** Observed native stream identity, not a credential or a new wire envelope. */
export interface CompanionGeneration {
  readonly generation: number;
  readonly clientId: RemoteEventClientId | null;
}

/** Retain this reference from the displayed card; never replace its generation
 * with a later snapshot's identity when submitting a response. */
export interface PendingRequestReference extends CompanionGeneration {
  readonly clientId: RemoteEventClientId;
  readonly eventId: RemoteEventId;
}

export type PendingRequest = RemoteEventInvocationFrame & PendingRequestReference & {
  readonly event: 'approval/request' | 'user-questions/request';
  readonly response: 'pending' | 'sending' | 'unknown';
};

/** In-process presentation state, NOT an additional transport or authority. */
export interface CompanionSnapshot extends CompanionGeneration {
  readonly status: 'disconnected' | 'syncing' | 'ready' | 'closed';
  readonly sessions: readonly SessionSummary[];
  readonly projections: Readonly<Record<string, SessionProjectionBaseline>>;
  readonly pending: readonly PendingRequest[];
  readonly errorCode?: string;
}

export function immutable<T>(value: T): T {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const child of Object.values(value)) immutable(child);
    Object.freeze(value);
  }
  return value;
}

/**
 * Folds the existing DSH 0.2.2-rc.1 session/control and $events shapes.
 * Native sources: dsh-api-session-controller/lib/types/types.d.ts:539-567,636-664;
 * dsh-api-gateway/lib/types/stream-protocol.d.ts:27-55.
 * A control seq is a projection cursor, NOT a contiguous event sequence.
 * W4 can consume this reducer directly with its existing authenticated carrier.
 */
export class NativeCompanionState {
  #generation = 0;
  #status: CompanionSnapshot['status'] = 'disconnected';
  #clientId: RemoteEventClientId | null = null;
  #controlReady = false;
  #listReady = false;
  #sessionsDirty = false;
  #projectionsDirty = false;
  #pendingDirty = false;
  #sessions = new Map<string, SessionSummary>();
  #projections = new Map<string, SessionProjectionBaseline>();
  #pending = new Map<string, PendingRequest>();
  #settled = new Set<string>();
  #listEvents: Extract<RemoteEventDownlinkFrame, { type: 'emit' }>[] = [];
  #listeners = new Set<(snapshot: CompanionSnapshot) => void>();
  #snapshot: CompanionSnapshot = immutable({ generation: 0, clientId: null, status: 'disconnected', sessions: [], projections: {}, pending: [] });

  snapshot(): CompanionSnapshot { return this.#snapshot; }

  subscribe(listener: (snapshot: CompanionSnapshot) => void): () => void {
    this.#listeners.add(listener);
    listener(this.#snapshot);
    return () => { this.#listeners.delete(listener); };
  }

  begin(): number {
    if (this.#status === 'closed') throw new Error('Companion state is closed');
    this.#generation++;
    this.#status = 'syncing';
    this.#clientId = null;
    this.#controlReady = this.#listReady = false;
    this.#sessions.clear();
    this.#projections.clear();
    this.#pending.clear();
    this.#settled.clear();
    this.#listEvents = [];
    this.#sessionsDirty = this.#projectionsDirty = this.#pendingDirty = true;
    this.#publish();
    return this.#generation;
  }

  active(generation: number): boolean {
    return generation === this.#generation && (this.#status === 'syncing' || this.#status === 'ready');
  }

  replaceSessions(generation: number, value: SessionListValue): void {
    if (!this.active(generation)) return;
    this.#sessions = new Map(value.items.map(row => [row.sessionId, immutable(structuredClone(row))]));
    this.#sessionsDirty = true;
    this.#listReady = true;
    for (const frame of this.#listEvents) this.#sessionEvent(frame);
    this.#listEvents = [];
    this.#publish();
  }

  control(generation: number, frame: SessionControlFrame): void {
    if (!this.active(generation)) return;
    if (frame.type === 'baseline') {
      if (this.#controlReady) return;
      this.#projections = new Map(Object.entries(immutable(structuredClone(frame.value.projections))));
      this.#controlReady = true;
    } else {
      if (!this.#controlReady) return;
      const previous = this.#projections.get(frame.sessionId);
      if (previous && frame.seq <= previous.asOfSeq) return;
      const values = { ...previous?.values };
      for (const change of frame.changes) {
        Object.defineProperty(values, change.key, { value: immutable(structuredClone(change.val)), enumerable: true, configurable: true, writable: true });
      }
      this.#projections.set(frame.sessionId, immutable({ asOfSeq: frame.seq, values }));
    }
    this.#projectionsDirty = true;
    this.#publish();
  }

  event(generation: number, frame: RemoteEventDownlinkFrame): void {
    if (!this.active(generation)) return;
    if (frame.type === 'ready') {
      if (this.#clientId !== null) return;
      this.#clientId = frame.clientId;
    } else if (this.#clientId === null) {
      return;
    } else if (frame.type === 'waterfall') {
      if (frame.event !== 'approval/request' && frame.event !== 'user-questions/request') return;
      if (this.#settled.has(frame.eventId) || this.#pending.has(frame.eventId)) return;
      this.#pending.set(frame.eventId, immutable({ ...structuredClone(frame), event: frame.event, generation, clientId: this.#clientId, response: 'pending' }));
      this.#pendingDirty = true;
    } else if (frame.type === 'cancel') {
      this.#settled.add(frame.eventId);
      if (!this.#pending.delete(frame.eventId)) return;
      this.#pendingDirty = true;
    } else {
      if (!frame.event.startsWith('api-session/')) return;
      if (!this.#listReady) {
        this.#listEvents.push(immutable(structuredClone(frame)));
        return;
      }
      if (!this.#sessionEvent(frame)) return;
    }
    this.#publish();
  }

  pending(eventId: string): PendingRequest | undefined { return this.#pending.get(eventId); }
  settled(eventId: string): boolean { return this.#settled.has(eventId); }

  response(generation: number, eventId: string, status: PendingRequest['response'] | 'accepted'): void {
    if (!this.active(generation)) return;
    const request = this.#pending.get(eventId);
    if (status === 'accepted') {
      this.#settled.add(eventId);
      if (!this.#pending.delete(eventId)) return;
    } else {
      if (!request || request.response === status) return;
      this.#pending.set(eventId, immutable({ ...request, response: status }));
    }
    this.#pendingDirty = true;
    this.#publish();
  }

  disconnect(generation: number, errorCode?: string): void {
    if (!this.active(generation)) return;
    this.#status = 'disconnected';
    this.#clientId = null;
    this.#pending.clear();
    this.#pendingDirty = true;
    this.#listEvents = [];
    this.#publish(errorCode);
  }

  close(): void {
    if (this.#status === 'closed') return;
    this.#status = 'closed';
    this.#clientId = null;
    this.#sessions.clear();
    this.#projections.clear();
    this.#pending.clear();
    this.#settled.clear();
    this.#listEvents = [];
    this.#sessionsDirty = this.#projectionsDirty = this.#pendingDirty = true;
    this.#publish();
    this.#listeners.clear();
  }

  #sessionEvent(frame: Extract<RemoteEventDownlinkFrame, { type: 'emit' }>): boolean {
    if (frame.event === 'api-session/added') {
      const row = frame.args[0] as SessionSummary;
      const previous = this.#sessions.get(row.sessionId);
      if (previous && previous.updatedAt > row.updatedAt) return false;
      this.#sessions.set(row.sessionId, immutable(structuredClone(row)));
      this.#sessionsDirty = true;
      return true;
    }
    const id = frame.args[0] as string;
    if (frame.event === 'api-session/removed') {
      const projectionsChanged = this.#projections.delete(id);
      const sessionsChanged = this.#sessions.delete(id);
      this.#projectionsDirty ||= projectionsChanged;
      this.#sessionsDirty ||= sessionsChanged;
      return projectionsChanged || sessionsChanged;
    }
    const previous = this.#sessions.get(id);
    if (!previous) return false;
    if (frame.event === 'api-session/status') {
      const running = frame.args[1] as boolean;
      if (running === previous.running) return false;
      this.#sessions.set(id, immutable({ ...previous, running }));
      this.#sessionsDirty = true;
      return true;
    }
    if (frame.event === 'api-session/activity') {
      const updatedAt = frame.args[1] as number;
      if (updatedAt <= previous.updatedAt) return false;
      this.#sessions.set(id, immutable({ ...previous, updatedAt }));
      this.#sessionsDirty = true;
      return true;
    }
    return false;
  }

  #publish(errorCode?: string): void {
    if (this.#status === 'syncing' && this.#clientId !== null && this.#controlReady && this.#listReady) this.#status = 'ready';
    this.#snapshot = immutable({
      generation: this.#generation,
      clientId: this.#clientId,
      status: this.#status,
      sessions: this.#sessionsDirty ? [...this.#sessions.values()].sort((a, b) => b.updatedAt - a.updatedAt || a.sessionId.localeCompare(b.sessionId)) : this.#snapshot.sessions,
      projections: this.#projectionsDirty ? Object.fromEntries(this.#projections) : this.#snapshot.projections,
      pending: this.#pendingDirty ? [...this.#pending.values()] : this.#snapshot.pending,
      ...(errorCode ? { errorCode } : {}),
    });
    this.#sessionsDirty = this.#projectionsDirty = this.#pendingDirty = false;
    for (const listener of this.#listeners) listener(this.#snapshot);
  }
}
