/// <reference lib="esnext.promise" />
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { Context } from "@deepseek-ai/cordis";
import type { Fiber } from "@deepseek-ai/cordis";
import { checkView } from "@dsh-go/plugin-kit/check";
import { createTestHost } from "@dsh-go/plugin-kit/testing";
import type { TestHost } from "@dsh-go/plugin-kit/testing";
import { apply, name } from "../src/index.js";
import type { DesktopControl, DesktopControlSnapshot, DesktopSafety, DesktopSafetySnapshot } from "../src/index.js";

// These are W5's real, sanitized contract samples, not invented desktop wire messages.
// Authority: workspace/contracts/desktop-safety/{safety.d.ts,states.json};
// implementation: workspace/gxde-aios-platform/provider/. No native helper is launched.
const samples: DesktopSafetySnapshot[] = JSON.parse(readFileSync(
  new URL("../../../../contracts/desktop-safety/states.json", import.meta.url), "utf8",
));
const [idle, , stopped, unavailable] = samples;
const fixture = (state: DesktopSafetySnapshot["state"]): DesktopSafetySnapshot => {
  const result = samples.find(sample => sample.state === state);
  if (!result) throw new Error("Missing W5 fixture state: " + state);
  return result;
};

function activeLease(level: "observe" | "control" = "observe", ttlMs = 60_000): DesktopSafetySnapshot {
  return { ...fixture("active"), level, expiresAt: Date.now() + ttlMs };
}

// Fixture-driven implementation of the frozen in-process service for lifecycle tests.
// Real Cordis owns service arrival, replacement, isolation and teardown. This does not
// simulate OS success: it only replays W5 snapshots and explicit stop completion.
class FixtureSafety implements DesktopSafety {
  current: DesktopSafetySnapshot;
  listeners = new Set<(value: DesktopSafetySnapshot) => void>();
  stopCalls = 0;
  readError = false;
  stopping: (() => Promise<void>) | undefined;
  constructor(initial = fixture("idle")) { this.current = initial; }
  snapshot(): DesktopSafetySnapshot {
    if (this.readError) throw new Error("Unavailable native service");
    return this.current;
  }
  subscribe(listener: (value: DesktopSafetySnapshot) => void): () => void {
    this.listeners.add(listener);
    listener(this.current);
    return () => { this.listeners.delete(listener); };
  }
  publish(snapshot: DesktopSafetySnapshot): void {
    this.current = snapshot;
    for (const listener of this.listeners) listener(snapshot);
  }
  async requestStop(): Promise<void> {
    this.stopCalls++;
    if (this.stopping) await this.stopping();
    else this.publish(fixture("stopped"));
  }
}

interface Harness {
  ctx: Context;
  fiber: Fiber;
  service: DesktopControl;
  host: TestHost;
  provide(value: unknown, context?: Context): Promise<Fiber>;
  connectBridge(): Promise<Fiber>;
}

async function settle(ctx: Context): Promise<void> {
  for (const runtime of ctx.registry.values()) for (const fiber of runtime.fibers) await fiber.await();
}

async function withPlugin(run: (harness: Harness) => Promise<void>, bridge = false): Promise<void> {
  const ctx = new Context();
  const host = createTestHost({ dir: fileURLToPath(new URL("..", import.meta.url)) });
  const provide = async (value: unknown, context = ctx) => context.plugin(owner => {
    owner.provide("gxdeDesktopSafety", value);
  });
  const connectBridge = async () => {
    const fiber = await ctx.plugin(owner => { owner.provide("dshGo", host.dshGo); });
    await settle(ctx);
    return fiber;
  };
  try {
    if (bridge) await connectBridge();
    const fiber = await ctx.plugin({ name, apply });
    await settle(ctx);
    const service = ctx.get("gxdeDesktopControl");
    if (!service) throw new Error("Desktop service did not load");
    await run({ ctx, fiber, service, host, provide, connectBridge });
  } finally {
    await ctx.fiber.dispose();
    host.dispose();
  }
}

describe("desktop-control W5 safety boundary", () => {
  test("the standalone consumer ships the exact W5-owned service declaration", () => {
    const original = readFileSync(new URL("../../../../contracts/desktop-safety/safety.d.ts", import.meta.url));
    expect(readFileSync(new URL("../dist/w5-safety.d.ts", import.meta.url))).toEqual(original);
    expect(fixture("active")).toEqual({ version: 1, state: "active", level: "observe", expiresAt: 1796212800000 });
  });

  test("absence stays observable and never permits input, approval, leases or stop", async () => {
    await withPlugin(async ({ service, ctx }) => {
      const seen: DesktopControlSnapshot[] = [];
      const cancel = service.subscribe(snapshot => seen.push(snapshot));
      expect(seen[0]).toMatchObject({
        availability: "unavailable", reason: "service-missing", safety: unavailable,
        authority: "w5-local-native-gui", pairingIsPermission: false,
        capabilities: { readSafety: true, requestStop: false, executeInput: false,
          grantLease: false, approveInput: false, resetStop: false },
      });
      expect(await service.requestStop()).toEqual({ status: "unavailable", reason: "service-unavailable" });
      expect(ctx.get("computerUse")).toBeUndefined();
      expect(Object.keys(service).sort()).toEqual(["requestStop", "snapshot", "subscribe"]);
      cancel();
    });
  });

  test("Cordis arrival, revocation and replacement reconcile synchronously without replay", async () => {
    await withPlugin(async ({ service, provide }) => {
      const native = new FixtureSafety();
      const owner = await provide(native);
      expect(service.snapshot().safety).toEqual(idle);
      const states: string[] = [];
      service.subscribe(snapshot => states.push(snapshot.safety.state));
      native.publish(activeLease("control"));
      expect(service.snapshot()).toMatchObject({ safety: { state: "active", level: "control" }, capabilities: { executeInput: false } });
      native.publish(idle);
      expect(service.snapshot().safety).toEqual(idle);
      native.publish(activeLease());
      native.publish(unavailable);
      expect(service.snapshot()).toMatchObject({ availability: "unavailable", safety: unavailable });
      expect(native.stopCalls).toBe(0);
      await owner.dispose();
      expect(service.snapshot()).toMatchObject({ reason: "service-missing", safety: unavailable });
      expect(native.listeners.size).toBe(0);
      native.publish(activeLease("control"));
      expect(service.snapshot().safety.state).toBe("unavailable");
      const replacement = new FixtureSafety();
      await provide(replacement);
      expect(service.snapshot().safety).toEqual(idle);
      expect(replacement.stopCalls).toBe(0);
      expect(states).toEqual(["idle", "active", "idle", "active", "unavailable", "unavailable", "idle"]);
    });
  });

  test("malformed and incompatible services fail closed instead of manufacturing authority", async () => {
    await withPlugin(async ({ service, provide }) => {
      const incomplete = await provide({ snapshot: () => idle });
      expect(service.snapshot()).toMatchObject({ availability: "unsupported", reason: "incompatible-service" });
      expect(await service.requestStop()).toMatchObject({ status: "unavailable" });
      await incomplete.dispose();
      const native = new FixtureSafety();
      await provide(native);
      for (const malformed of [
        { version: 2, state: "active", level: "control", expiresAt: Date.now() + 60_000 },
        { version: 1, state: "active", level: null, expiresAt: null },
        { version: 1, state: "idle", level: "control", expiresAt: null },
        { version: 1, state: "active", level: "observe", expiresAt: Infinity },
        { version: 1, state: "granted", level: "control", expiresAt: 123 },
      ]) {
        native.publish(malformed as DesktopSafetySnapshot);
        expect(service.snapshot()).toMatchObject({ availability: "unsupported", reason: "invalid-snapshot", safety: unavailable });
        expect(await service.requestStop()).toMatchObject({ status: "unavailable" });
      }
      expect(native.stopCalls).toBe(0);
      native.publish(idle);
      expect(service.snapshot().safety).toEqual(idle);
    });
  });

  test("copies only the W5 safety fields and returns immutable metadata", async () => {
    await withPlugin(async ({ service, provide }) => {
      const withSecrets = { ...activeLease(), windowTitle: "private", leaseToken: "secret", command: "touch forbidden" };
      const native = new FixtureSafety(withSecrets);
      await provide(native);
      const snapshot = service.snapshot();
      expect(snapshot.safety).toEqual({ version: 1, state: "active", level: "observe", expiresAt: withSecrets.expiresAt });
      expect(Object.isFrozen(snapshot)).toBe(true);
      expect(Object.isFrozen(snapshot.safety)).toBe(true);
      expect(Object.isFrozen(snapshot.capabilities)).toBe(true);
      withSecrets.level = "control";
      expect(service.snapshot().safety.level).toBe("observe");
      expect(JSON.stringify(snapshot)).not.toContain("secret");
      expect(native.stopCalls).toBe(0);
    });
  });

  test.each(["missing-initial", "missing-disposer", "throws"] as const)(
    "malformed subscription (%s) never exposes active state to pre-existing observers",
    async mode => {
      await withPlugin(async ({ service, provide, host }) => {
        let delayed: ((value: DesktopSafetySnapshot) => void) | undefined;
        let cancelled = false;
        let stopCalls = 0;
        const observed: DesktopControlSnapshot[] = [];
        service.subscribe(snapshot => observed.push(snapshot));
        const feed = host.subscribe<DesktopControlSnapshot>("safety");
        await feed.settled;
        await provide({
          snapshot: () => activeLease("control"),
          subscribe(listener: (value: DesktopSafetySnapshot) => void) {
            delayed = listener;
            if (mode !== "missing-initial") listener(activeLease("control"));
            if (mode === "throws") throw new Error("Subscription unavailable");
            if (mode === "missing-disposer") return;
            return () => { cancelled = true; };
          },
          async requestStop() { stopCalls++; },
        });
        const reason = mode === "throws" ? "service-error" : "incompatible-service";
        expect(service.snapshot()).toMatchObject({ reason, safety: unavailable });
        if (mode === "missing-initial") expect(cancelled).toBe(true);
        delayed?.(activeLease("control"));
        expect(service.snapshot()).toMatchObject({ reason, safety: unavailable });
        expect(await service.requestStop()).toMatchObject({ status: "unavailable" });
        for (const history of [observed, feed.history]) {
          expect(history.some(snapshot => snapshot?.availability === "available")).toBe(false);
          expect(history.some(snapshot => snapshot?.safety.state === "active")).toBe(false);
          expect(history.some(snapshot => snapshot?.capabilities.requestStop === true)).toBe(false);
        }
        expect(stopCalls).toBe(0);
        feed.stop();
      }, true);
    },
  );

  test("expiry invalidates the visible lease without issuing native input or stop", async () => {
    await withPlugin(async ({ service, provide }) => {
      const native = new FixtureSafety(activeLease("observe", -1));
      await provide(native);
      expect(service.snapshot()).toMatchObject({ reason: "lease-expired", safety: unavailable });
      native.publish(activeLease("observe", 200));
      expect(service.snapshot().safety.state).toBe("active");
      const expired = Promise.withResolvers<void>();
      const cancel = service.subscribe(snapshot => {
        if (snapshot.reason === "lease-expired") expired.resolve();
      });
      await expired.promise;
      cancel();
      expect(service.snapshot().safety).toEqual(unavailable);
      expect(native.stopCalls).toBe(0);
    });
  }, 1500);

  test("a latched stop cannot become a new lease on the same W5 binding", async () => {
    await withPlugin(async ({ service, provide }) => {
      const native = new FixtureSafety(stopped);
      const owner = await provide(native);
      expect(service.snapshot().safety).toEqual(stopped);
      native.publish(activeLease("control"));
      expect(service.snapshot()).toMatchObject({ reason: "invalid-snapshot", safety: unavailable });
      await owner.dispose();
      await provide(new FixtureSafety(idle));
      expect(service.snapshot().safety).toEqual(idle);
    });
  });

  test("local stop is single-flight and completes only after W5's terminal confirmation", async () => {
    await withPlugin(async ({ service, provide }) => {
      const native = new FixtureSafety(activeLease("control"));
      const completion = Promise.withResolvers<void>();
      native.stopping = () => completion.promise;
      await provide(native);
      const first = service.requestStop();
      expect(service.requestStop()).toBe(first);
      expect(service.snapshot().stopRequest).toBe("pending");
      await Promise.resolve();
      expect(native.stopCalls).toBe(1);
      native.publish(stopped);
      expect(service.snapshot().stopRequest).toBe("pending");
      completion.resolve();
      expect(await first).toEqual({ status: "completed", reason: "native-stopped" });
      expect(service.snapshot()).toMatchObject({ safety: stopped, stopRequest: "completed" });
      expect(await service.requestStop()).toEqual({ status: "completed", reason: "native-stopped" });
      expect(native.stopCalls).toBe(1);
    });
  });

  test("late stop completion cannot stop or overwrite a replacement native session", async () => {
    await withPlugin(async ({ service, provide }) => {
      const old = new FixtureSafety(activeLease());
      const completion = Promise.withResolvers<void>();
      old.stopping = () => completion.promise;
      const owner = await provide(old);
      const request = service.requestStop();
      await Promise.resolve();
      await owner.dispose();
      const replacement = new FixtureSafety(activeLease("control"));
      await provide(replacement);
      old.publish(stopped);
      completion.resolve();
      expect(await request).toEqual({ status: "unavailable", reason: "service-changed" });
      expect(service.snapshot()).toMatchObject({ safety: { state: "active", level: "control" }, stopRequest: "idle" });
      expect(replacement.stopCalls).toBe(0);
    });
  });

  test("failed or unconfirmed stop never claims that the device stopped", async () => {
    await withPlugin(async ({ service, provide }) => {
      const failed = new FixtureSafety(activeLease());
      failed.stopping = async () => { throw new Error("native unavailable"); };
      const owner = await provide(failed);
      expect(await service.requestStop()).toEqual({ status: "failed", reason: "native-stop-failed" });
      expect(service.snapshot()).toMatchObject({ safety: unavailable, stopRequest: "failed", reason: "stop-failed" });
      await owner.dispose();
      const unconfirmed = new FixtureSafety(activeLease());
      unconfirmed.stopping = async () => {};
      await provide(unconfirmed);
      expect(await service.requestStop()).toEqual({ status: "failed", reason: "native-stop-unconfirmed" });
      expect(service.snapshot()).toMatchObject({ safety: unavailable, stopRequest: "failed", reason: "stop-unconfirmed" });
    });
  });

  test("native exit is reported as exit, not fabricated stop telemetry", async () => {
    await withPlugin(async ({ service, provide }) => {
      const native = new FixtureSafety(activeLease());
      native.stopping = async () => { native.publish(unavailable); };
      await provide(native);
      expect(await service.requestStop()).toEqual({ status: "completed", reason: "native-exited" });
      expect(service.snapshot()).toMatchObject({ availability: "unavailable", safety: unavailable, stopRequest: "completed" });
    });
  });

  test("Cordis plugin disposal removes observers and invalidates retained service references", async () => {
    await withPlugin(async ({ service, provide, fiber, ctx }) => {
      const native = new FixtureSafety(activeLease());
      await provide(native);
      const observed: DesktopControlSnapshot[] = [];
      service.subscribe(snapshot => observed.push(snapshot));
      await fiber.dispose();
      expect(ctx.get("gxdeDesktopControl")).toBeUndefined();
      expect(native.listeners.size).toBe(0);
      expect(observed.at(-1)).toMatchObject({ reason: "disposed", safety: unavailable });
      native.publish(activeLease("control"));
      expect(service.snapshot()).toMatchObject({ reason: "disposed", safety: unavailable });
      expect(await service.requestStop()).toMatchObject({ status: "unavailable" });
    });
  });

  test("Cordis isolation never observes another host's native safety binding", async () => {
    await withPlugin(async ({ service, provide, ctx }) => {
      const local = new FixtureSafety(idle);
      await provide(local);
      const isolated = ctx.isolate("gxdeDesktopSafety").isolate("gxdeDesktopControl").isolate("dshGo");
      const other = new FixtureSafety(activeLease("control"));
      await provide(other, isolated);
      await isolated.plugin({ name, apply });
      expect(isolated.get("gxdeDesktopControl")?.snapshot().safety.level).toBe("control");
      expect(service.snapshot().safety).toEqual(idle);
      other.publish(stopped);
      expect(service.snapshot().safety).toEqual(idle);
      expect(isolated.get("gxdeDesktopControl")?.snapshot().safety).toEqual(stopped);
      local.publish(unavailable);
      expect(isolated.get("gxdeDesktopControl")?.snapshot().safety).toEqual(stopped);
    });
  });

  test("Qt receives a valid live read-only panel and executable invokes are refused", async () => {
    await withPlugin(async ({ host, provide }) => {
      const native = new FixtureSafety();
      await provide(native);
      const feed = host.subscribe<DesktopControlSnapshot>("safety");
      await feed.settled;
      expect(feed.data).toMatchObject({ safety: { state: "idle" }, authority: "w5-local-native-gui" });
      native.publish(activeLease("control"));
      expect(feed.data).toMatchObject({ safety: { state: "active", level: "control" }, capabilities: { executeInput: false } });
      const { view } = await host.view("safety");
      const checked = checkView(view, { data: feed.data });
      expect(checked.ok).toBe(true);
      expect(checked.issues).toEqual([]);
      expect(feed.errors).toEqual([]);
      for (const action of ["exec", "shell", "act", "click", "type", "grant", "acquire", "approve", "reset", "stop", "requestStop"]) {
        const result = await host.invoke("safety", {
          surface: "panel", action, userGesture: true,
          value: { command: "touch forbidden", lease: "forged", confirmed: true, pairing: true },
        });
        expect(result.effects).toEqual([{ type: "toast", text: expect.stringMatching(/refused.*read-only/i) }]);
        expect(result.issues).toEqual([]);
      }
      expect(native.stopCalls).toBe(0);
      native.publish(unavailable);
      expect(feed.data).toMatchObject({ safety: { state: "unavailable" }, availability: "unavailable" });
      expect(feed.data?.safety.level).toBeUndefined();
      expect(feed.data?.safety.expiresAt).toBeUndefined();
      feed.stop();
    }, true);
  });

  test("optional bridge arrival and unload neither hide absence nor retain stale feeds", async () => {
    await withPlugin(async ({ host, service, connectBridge, provide, ctx }) => {
      expect(service.snapshot().reason).toBe("service-missing");
      const bridge = await connectBridge();
      const feed = host.subscribe<DesktopControlSnapshot>("safety");
      await feed.settled;
      expect(feed.data).toMatchObject({ reason: "service-missing" });
      await bridge.dispose();
      await settle(ctx);
      const before = feed.history.length;
      const native = new FixtureSafety();
      await provide(native);
      native.publish(activeLease());
      expect(feed.history.length).toBe(before);
      expect(service.snapshot().safety.state).toBe("active");
    });
  });
});

test("consumes W5's actual safety service without launching a native helper", async () => {
  // NativeSession does not start a process until call(); this test supplies no
  // executable and only consumes the frozen read-only/stop-only safety facade.
  const nativeModule: { NativeSession: new (executable: undefined) => { safety: DesktopSafety } } =
    await import(new URL("../../../../gxde-aios-platform/provider/safety.mjs", import.meta.url).href);
  const native = new nativeModule.NativeSession(undefined);
  await withPlugin(async ({ service, provide }) => {
    await provide(native.safety);
    expect(service.snapshot()).toMatchObject({ availability: "unavailable", reason: "native-state", safety: unavailable });
    expect(await service.requestStop()).toEqual({ status: "completed", reason: "native-stopped" });
    expect(service.snapshot()).toMatchObject({ safety: stopped, stopRequest: "completed" });
    expect(native.safety.snapshot()).toEqual(stopped);
  });
});
