import type { Context } from "@deepseek-ai/cordis";
import { bind, callout, effects, keyValue, stack, text } from "@dsh-go/plugin-kit";
import type { DshGoService } from "@dsh-go/plugin-kit";
import type { DesktopControl } from "./index.js";

declare module "@deepseek-ai/cordis" {
  interface Context { dshGo: DshGoService }
}

// Existing dsh-go plugin-kit panel/data/invoke surfaces only. No desktop RPC or transport.
// Reference: dsh-go/sdk/plugin-kit/types/index.d.ts and lib/native/core.js in its bridge.
export function mountSafetyPanel(ctx: Context, service: DesktopControl): void {
  ctx.inject(["dshGo"], host => {
    if (host.dshGo.v !== 1) return;
    host.effect(() => host.dshGo.panel("safety", {
      view: stack([
        text("Desktop safety"),
        callout(bind("notice"), { tone: bind("tone") }),
        keyValue([
          { label: "Safety service", value: bind("availability") },
          { label: "Native state", value: bind("safety.state") },
          { label: "Lease level", value: bind("levelLabel") },
          { label: "Lease expiry", value: bind("expiresLabel") },
          { label: "Status reason", value: bind("reason") },
          { label: "Local stop request", value: bind("stopRequest") },
        ]),
        text("Read-only safety display. This plugin cannot operate the device, grant a lease, approve input or reset an emergency stop."),
        text("W5's native local GUI exclusively grants leases and confirms every input. Pairing is not permission."),
        text("For emergency stop, use the native local safety control. Stop is never a remote panel action; a stopped session requires a new local session."),
      ]),
      data: (_scope, emit) => service.subscribe(snapshot => emit({
        ...snapshot,
        levelLabel: snapshot.safety.level ?? "none",
        expiresLabel: snapshot.safety.expiresAt === null ? "none" : new Date(snapshot.safety.expiresAt).toISOString(),
        notice: snapshot.safety.state === "stopped" ? "Native emergency stop is latched."
          : snapshot.availability !== "available" ? "Safety state unavailable. No active lease is asserted."
          : snapshot.safety.state === "active" ? "Native lease reported; this panel does not grant permission or issue input."
          : "No active native lease.",
        tone: snapshot.safety.state === "stopped" || snapshot.availability !== "available" ? "warn" : "info",
      })),
    }), "desktop safety panel");
    // Covers forged action names, payloads and attempted remote stop/lease/reset requests.
    host.effect(() => host.dshGo.on("safety", () => effects.toast(
      "Refused: read-only safety panel.",
    )), "desktop safety invoke refusal");
  });
}
