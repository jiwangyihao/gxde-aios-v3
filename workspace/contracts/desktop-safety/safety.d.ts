/** W5-owned optional Cordis service. No window title, handle, token or content crosses this boundary. */
export interface DesktopSafetySnapshot {
  readonly version: 1
  readonly state: 'idle' | 'active' | 'stopped' | 'unavailable'
  readonly level: 'observe' | 'control' | null
  /** Unix epoch milliseconds; non-null only while active. */
  readonly expiresAt: number | null
}
export interface DesktopSafety {
  snapshot(): DesktopSafetySnapshot
  /** Synchronous initial snapshot, then distinct transitions. Returns synchronous unsubscribe. */
  subscribe(listener: (snapshot: DesktopSafetySnapshot) => void): () => void
  /** Terminal, idempotent. Resolves after the native stop/exit, never grants or resets. */
  requestStop(): Promise<void>
}
declare module '@deepseek-ai/cordis' {
  interface Context { gxdeDesktopSafety: DesktopSafety }
}
