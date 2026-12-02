import type { Context } from "@deepseek-ai/cordis";
import type { DesktopSafety, DesktopSafetySnapshot } from "#w5-safety";
export type { DesktopSafety, DesktopSafetySnapshot } from "#w5-safety";
import { mountSafetyPanel } from "./panel.js";

export const name = "gxde-plugin-desktop-control";

export type SafetyReason = "native-state" | "service-missing" | "incompatible-service"
  | "invalid-snapshot" | "service-error" | "lease-expired" | "stop-unconfirmed"
  | "stop-failed" | "disposed";

export interface DesktopControlSnapshot {
  readonly availability: "available" | "unavailable" | "unsupported";
  readonly reason: SafetyReason;
  readonly safety: DesktopSafetySnapshot;
  readonly stopRequest: "idle" | "pending" | "completed" | "failed";
  readonly capabilities: {
    readonly readSafety: true;
    /** Trusted in-process API only; never exposed as a bridge action. */
    readonly requestStop: boolean;
    readonly executeInput: false;
    readonly grantLease: false;
    readonly approveInput: false;
    readonly resetStop: false;
  };
  readonly authority: "w5-local-native-gui";
  readonly pairingIsPermission: false;
}

export interface StopResult {
  readonly status: "completed" | "unavailable" | "failed";
  readonly reason: "native-stopped" | "native-exited" | "service-unavailable"
    | "service-changed" | "native-stop-failed" | "native-stop-unconfirmed";
}

/** Local host API, not an RPC surface or a computer-use provider. */
export interface DesktopControl {
  snapshot(): DesktopControlSnapshot;
  /** Delivers the current sanitized snapshot synchronously. */
  subscribe(listener: (snapshot: DesktopControlSnapshot) => void): () => void;
  /** W5 alone stops the native session. No arm, reset, lease, approval or input API. */
  requestStop(): Promise<StopResult>;
}

declare module "@deepseek-ai/cordis" {
  interface Context { gxdeDesktopControl: DesktopControl }
}

const unavailable: DesktopSafetySnapshot = Object.freeze({
  version: 1, state: "unavailable", level: null, expiresAt: null,
});
const nativeService = "gxdeDesktopSafety";
const maxTimerDelay = 2_147_483_647;

type Listener = (snapshot: DesktopControlSnapshot) => void;
interface Binding {
  service: DesktopSafety;
  raw: DesktopSafetySnapshot;
  valid: boolean;
  terminal: boolean;
  cancel?: () => void;
  stop?: Promise<StopResult>;
}

function isSafety(value: unknown): value is DesktopSafety {
  if (!value || typeof value !== "object") return false;
  const service = value as Partial<DesktopSafety>;
  return typeof service.snapshot === "function" && typeof service.subscribe === "function"
    && typeof service.requestStop === "function";
}

function sanitize(value: unknown): DesktopSafetySnapshot | undefined {
  if (!value || typeof value !== "object") return undefined;
  const { version, state, level, expiresAt } = value as Partial<DesktopSafetySnapshot>;
  if (version !== 1) return undefined;
  if (state === "active") {
    if ((level !== "observe" && level !== "control") || typeof expiresAt !== "number"
      || !Number.isSafeInteger(expiresAt) || expiresAt <= 0 || expiresAt > 8_640_000_000_000_000) return undefined;
  } else if ((state !== "idle" && state !== "stopped" && state !== "unavailable")
    || level !== null || expiresAt !== null) return undefined;
  // Never relay extra fields, window identifiers, tokens, input or screen contents.
  return Object.freeze({ version, state, level, expiresAt });
}

class SafetyMonitor {
  #binding?: Binding;
  #value: unknown;
  #disposed = false;
  #timer?: ReturnType<typeof setTimeout>;
  #listeners = new Set<Listener>();
  #phase: DesktopControlSnapshot["stopRequest"] = "idle";
  #current: DesktopControlSnapshot = this.#make(unavailable, "service-missing", "unavailable");

  #make(safety: DesktopSafetySnapshot, reason: SafetyReason,
    availability: DesktopControlSnapshot["availability"]): DesktopControlSnapshot {
    return Object.freeze({
      availability, reason, safety, stopRequest: this.#phase,
      capabilities: Object.freeze({ readSafety: true, requestStop: this.#binding?.valid === true,
        executeInput: false, grantLease: false, approveInput: false, resetStop: false }),
      authority: "w5-local-native-gui", pairingIsPermission: false,
    });
  }

  #publish(safety: DesktopSafetySnapshot, reason: SafetyReason,
    availability: DesktopControlSnapshot["availability"]): void {
    const before = this.#current;
    if (before.availability === availability && before.reason === reason && before.stopRequest === this.#phase
      && before.capabilities.requestStop === (this.#binding?.valid === true)
      && before.safety.state === safety.state && before.safety.level === safety.level
      && before.safety.expiresAt === safety.expiresAt) return;
    this.#current = this.#make(safety, reason, availability);
    for (const listener of this.#listeners) {
      // A broken view subscriber must not interrupt W5's other safety observers.
      try { listener(this.#current); } catch { this.#listeners.delete(listener); }
    }
  }

  #clearTimer(): void {
    clearTimeout(this.#timer);
    this.#timer = undefined;
  }

  #fail(reason: SafetyReason, availability: DesktopControlSnapshot["availability"]): void {
    this.#clearTimer();
    this.#publish(unavailable, reason, availability);
  }

  #accept(binding: Binding, value: unknown): void {
    if (binding !== this.#binding || this.#disposed) return;
    this.#clearTimer();
    const snapshot = sanitize(value);
    if (!snapshot || (binding.terminal && snapshot.state !== "stopped" && snapshot.state !== "unavailable")) {
      binding.valid = false;
      this.#fail("invalid-snapshot", "unsupported");
      return;
    }
    binding.valid = true;
    binding.raw = snapshot;
    binding.terminal ||= snapshot.state === "stopped";
    if (snapshot.state === "active" && snapshot.expiresAt !== null) {
      const remaining = snapshot.expiresAt - Date.now();
      if (remaining <= 0) {
        this.#fail("lease-expired", "unavailable");
        return;
      }
      // Only invalidate displayed metadata. W5 still exclusively adjudicates the lease.
      this.#timer = setTimeout(() => this.#read(binding), Math.min(remaining, maxTimerDelay));
      this.#timer.unref();
    }
    this.#publish(snapshot, "native-state", snapshot.state === "unavailable" ? "unavailable" : "available");
  }

  #read(binding: Binding): void {
    if (binding !== this.#binding || this.#disposed) return;
    try { this.#accept(binding, binding.service.snapshot()); }
    catch {
      binding.valid = false;
      this.#fail("service-error", "unavailable");
    }
  }

  replace(value: unknown): void {
    if (this.#disposed || value === this.#value) return;
    this.#value = value;
    this.#detach();
    this.#phase = "idle";
    if (value === undefined || value === null) {
      this.#fail("service-missing", "unavailable");
      return;
    }
    if (!isSafety(value)) {
      this.#fail("incompatible-service", "unsupported");
      return;
    }
    const binding: Binding = { service: value, valid: false, terminal: false, raw: unavailable };
    this.#binding = binding;
    // No verified service exists until subscribe supplies its initial frame and disposer.
    // Invalidate the previous binding before invoking any code on its replacement.
    this.#fail("service-missing", "unavailable");
    if (binding !== this.#binding) return;
    try {
      let received = false;
      let initial: unknown;
      let subscribed = false;
      const cancel = value.subscribe(snapshot => {
        if (subscribed) this.#accept(binding, snapshot);
        else {
          received = true;
          initial = snapshot;
        }
      });
      if (typeof cancel === "function") binding.cancel = cancel;
      if (binding !== this.#binding) {
        if (typeof cancel === "function") cancel();
        return;
      }
      // The frozen W5 contract promises both a synchronous first frame and cancellation.
      if (!received || typeof cancel !== "function") {
        this.#detach();
        this.#fail("incompatible-service", "unsupported");
        return;
      }
      subscribed = true;
      this.#accept(binding, initial);
    } catch {
      if (binding !== this.#binding) return;
      this.#detach();
      this.#fail("service-error", "unavailable");
    }
  }

  #detach(): void {
    const previous = this.#binding;
    this.#binding = undefined;
    this.#clearTimer();
    // Old callbacks and pending stop completions cannot mutate the new binding.
    try { previous?.cancel?.(); } catch { /* Already detached; no native action or retry. */ }
  }

  snapshot(): DesktopControlSnapshot {
    const binding = this.#binding;
    if (binding?.raw.state === "active" && binding.raw.expiresAt !== null
      && binding.raw.expiresAt <= Date.now() && this.#current.reason !== "lease-expired") this.#read(binding);
    return this.#current;
  }

  subscribe(listener: Listener): () => void {
    const snapshot = this.snapshot();
    if (!this.#disposed) this.#listeners.add(listener);
    try { listener(snapshot); }
    catch (error) { this.#listeners.delete(listener); throw error; }
    return () => { this.#listeners.delete(listener); };
  }

  requestStop(): Promise<StopResult> {
    const binding = this.#binding;
    if (this.#disposed || !binding?.valid) return Promise.resolve({ status: "unavailable", reason: "service-unavailable" });
    if (binding.stop) return binding.stop;
    // Assign before notifying subscribers; a reentrant request shares this one stop.
    binding.stop = Promise.resolve().then(() => this.#stopNative(binding));
    this.#phase = "pending";
    this.#publish(this.#current.safety, this.#current.reason, this.#current.availability);
    return binding.stop;
  }

  async #stopNative(binding: Binding): Promise<StopResult> {
    if (binding !== this.#binding || this.#disposed) return { status: "unavailable", reason: "service-changed" };
    try { await binding.service.requestStop(); }
    catch {
      if (binding !== this.#binding || this.#disposed) return { status: "unavailable", reason: "service-changed" };
      this.#phase = "failed";
      this.#fail("stop-failed", "unavailable");
      return { status: "failed", reason: "native-stop-failed" };
    }
    if (binding !== this.#binding || this.#disposed) return { status: "unavailable", reason: "service-changed" };
    this.#read(binding);
    if (!binding.valid || (binding.raw.state !== "stopped" && binding.raw.state !== "unavailable")) {
      binding.valid = false;
      this.#phase = "failed";
      this.#fail("stop-unconfirmed", "unavailable");
      return { status: "failed", reason: "native-stop-unconfirmed" };
    }
    this.#phase = "completed";
    this.#publish(this.#current.safety, this.#current.reason, this.#current.availability);
    return { status: "completed", reason: binding.raw.state === "stopped" ? "native-stopped" : "native-exited" };
  }

  dispose(): void {
    this.#disposed = true;
    this.#detach();
    this.#phase = "idle";
    this.#fail("disposed", "unavailable");
    this.#listeners.clear();
  }
}

export function apply(ctx: Context): void {
  const monitor = new SafetyMonitor();
  const service: DesktopControl = Object.freeze({
    snapshot: () => monitor.snapshot(),
    subscribe: (listener: Listener) => monitor.subscribe(listener),
    requestStop: () => monitor.requestStop(),
  });
  // Cordis 4.1.0 provides service ownership and automatic removal on unload.
  ctx.provide("gxdeDesktopControl", service);
  ctx.effect(() => () => monitor.dispose(), "desktop safety observation");
  // get() is Cordis's optional-service lookup. Notifications respect service isolation.
  // Do not require W5 for plugin startup: absence must remain visible to Qt.
  ctx.on("internal/service", key => {
    if (key === nativeService) monitor.replace(ctx.get(nativeService));
  });
  monitor.replace(ctx.get(nativeService));
  mountSafetyPanel(ctx, service);
}
