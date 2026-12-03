#!/usr/bin/env python3
"""Last native compact close across F014's real external/owned held turn.

Run through run-isolated.sh compact-external|compact-owned. The stock F014
Host, observer, profile, barriers and physical-input helpers are reused intact.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import sys
import time

from desktop import Child, Journey, main
from ui import digest, process, require, same_process, wait_for


class CompactJourney(Journey):
    def __init__(self):
        super().__init__()
        require(self.case in ("exit", "owned"), "Compact proof requires an external or actual owned Host")
        self.report.update(scenario="compact-owned" if self.case == "owned" else "compact-external",
                           compactWindow="native Todo", scope="private X11 / shipping Qt / F014 original turn")
        self.compact_title = "待办 · GXDE AIOS"
        self.compact_xid = None
        self.stop_requested_ns = None

    def same_owner(self):
        identity = process(self.primary.pid)
        require(self.primary.poll() is None and same_process(self.original, identity),
                "Compact lifecycle lost or replaced the original desktop owner")
        return identity

    def managed_windows(self):
        root = self.commands.text("xprop", "-root", "_NET_CLIENT_LIST")
        windows = []
        for xid in sorted({int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", root)} - {0}):
            props = self.commands.text("xprop", "-id", xid, "_NET_WM_PID", allowed=(0, 1))
            owner = re.search(r"_NET_WM_PID\([^\n]*\) = (\d+)", props)
            if owner and int(owner[1]) == self.primary.pid:
                windows.append(self.native.state(self.primary.pid, xid, self.compact_title))
        return windows

    def activate(self, xid):
        self.ui.input("native-window-activation", xid=xid)
        self.commands.run("xdotool", "windowactivate", "--sync", xid)
        wait_for("original native window activation", lambda:
                 self.native.state(self.primary.pid, xid, self.compact_title)["activeXid"] == xid)

    def open_compact(self, role):
        env = dict(os.environ)
        env.pop("GXDE_DSH_LAUNCH_URL", None)
        entry = Child(role, [self.app, "--todo"], self.report, cwd=self.state / "work", env=env)
        require(entry.record["identity"] and Path(entry.record["identity"]["exe"]) == self.app,
                "Official Todo entry did not use the shipping executable")
        require(entry.wait(8) == 0, "Official Todo secondary did not acknowledge the original desktop")
        entry.record["forwardingObserved"] = {"primary": self.same_owner(), "launchLinkSupplied": False}
        def mapped():
            # Qt's platform title may append the translated application display name.
            title = "待办 · GXDE AIOS"
            app_name = self.ui.label("QObject", "GXDE AIOS 桌面工作台")
            captions = (title, title + " — " + app_name, title + " – " + app_name)
            hits = [(xid, caption) for caption in captions
                    for xid in self.native.windows(self.primary.pid, caption)]
            require(len(hits) <= 1, "Original desktop exposed duplicate Todo windows")
            return hits[0] if hits else None
        self.compact_xid, self.compact_title = wait_for("native Todo opened on the original desktop", mapped)
        self.activate(self.compact_xid)
        return entry.record

    def leave_only_compact(self, name):
        before = self.native.state(self.primary.pid, self.xid, self.ui.title)
        require(before["mapState"] == "IsViewable", "Workspace must be visible before staging the last compact window")
        self.activate(self.xid)
        action = {"atNs": time.monotonic_ns(), "method": "physical Openbox Alt+F4 on workspace",
                  "before": self.ui.close_window(self.xid), "compactXid": self.compact_xid}
        wait_for("workspace closed while independent Todo remains", lambda:
                 not self.native.windows(self.primary.pid, self.ui.title))
        action["after"] = self.native.state(self.primary.pid, self.xid, self.ui.title)
        action["originalOwner"] = self.same_owner()
        self.activate(self.compact_xid)
        windows = self.managed_windows()
        require(len(windows) == 1 and windows[0]["xid"] == self.compact_xid
                and windows[0]["mapState"] == "IsViewable" and not windows[0]["iconic"],
                "Todo is not the only independent shell window; hidden/minimized peers cannot be ignored")
        action["remainingWindows"] = windows
        self.report[name] = action

    def witness(self, name, *, present, middle=False, completed=False):
        self.phase = name
        before = self.host.observe(name + "-before")
        self.invariants(before, middle=middle, completed=completed)
        native = self.native.state(self.primary.pid, self.compact_xid, self.compact_title)
        windows = self.managed_windows()
        if present:
            require(len(windows) == 1 and windows[0]["xid"] == self.compact_xid
                    and native["managed"] and native["mapState"] == "IsViewable"
                    and not native["iconic"] and native["activeXid"] == self.compact_xid,
                    "Native compact close boundary contains another independent window")
        else:
            require(not windows and not native["mappedChatXids"] and native["mapState"] != "IsViewable"
                    and not native["iconic"] and not native["netHidden"],
                    "Compact close did not remove the last window; minimizing is not closing")
        _, image = self.ui.image(name)
        after = self.host.observe(name + "-after")
        self.invariants(after, middle=middle, completed=completed)
        record = {"atNs": time.monotonic_ns(), "originalOwner": self.same_owner(),
                  "hostProcess": process(self.ready["hostPid"]), "compactNative": native,
                  "independentShellWindows": windows, "screen": image,
                  "hostBefore": before, "hostAfter": after, "tray": self.native.tray()}
        self.report["boundaries"][name] = record
        self.save()
        return record

    def audit_signals(self):
        # The compact launcher traces INSIDE the PID namespace: these are the
        # same PIDs/start identities as /proc, waitpid and the native observer.
        path = self.output / "process-exits.strace"
        data = path.read_bytes()
        records, pending = [], {}
        for line in data.decode("utf-8", "replace").splitlines():
            match = re.match(r"^\s*(\d+)\s+(\d+)\.(\d+)\s+(.*)$", line)
            if not match:
                continue
            tid, seconds, fraction, text = match.groups()
            at_us = int(seconds) * 1000000 + int((fraction + "000000")[:6])
            tid = int(tid)
            if "<unfinished ...>" in text:
                pending[tid] = (at_us, text.replace("<unfinished ...>", ""))
                continue
            resumed = re.match(r"<\.\.\. \w+ resumed>(.*)", text)
            if resumed and tid in pending:
                at_us, prefix = pending.pop(tid)
                text = prefix + resumed[1]
            records.append((tid, at_us, text))
        records.extend((tid, at_us, text) for tid, (at_us, text) in pending.items())
        threads = {self.original["pid"]}
        changed = True
        while changed:
            changed = False
            for tid, _, text in records:
                clone = re.match(r"clone(?:3)?\(.*CLONE_THREAD.*\)\s*=\s*(\d+)\b", text)
                if tid in threads and clone and int(clone[1]) not in threads:
                    threads.add(int(clone[1]))
                    changed = True
        signals, received = [], []
        for tid, at_us, text in records:
            delivery = re.match(r"--- (SIGTERM|SIGKILL|SIGINT|SIGHUP|SIGQUIT|SIGABRT)\b", text)
            if tid in threads and delivery:
                received.append({"thread": tid, "atUs": at_us, "signal": delivery[1]})
            call = re.match(r"(kill|tkill|tgkill|rt_sigqueueinfo|rt_tgsigqueueinfo|pidfd_send_signal)\((.*)", text)
            if not call:
                continue
            operation, arguments = call.groups()
            fields = arguments.split(",", 3)
            signal_index = 2 if operation in ("tgkill", "rt_tgsigqueueinfo") else 1
            require(len(fields) > signal_index, "Signal trace is incomplete")
            signal = fields[signal_index].strip().split(")", 1)[0]
            if signal == "0":
                continue  # kill(pid, 0) probes identity; it does not send a signal.
            if operation == "pidfd_send_signal":
                target = re.search(r"<pid:(\d+)>", fields[0])
                targets = [int(target[1])] if target else []
            else:
                targets = [int(field.strip()) for field in fields[:signal_index]]
            signals.append({"senderThread": tid, "atUs": at_us, "operation": operation,
                            "targets": targets, "signal": signal})
        require(any(tid == self.original["pid"] for tid, _, _ in records),
                "Signal trace does not contain the original desktop PID in the private namespace")
        to_shell, to_host, unresolved = [], [], []
        for row in signals:
            broad = row["operation"] == "kill" and any(target <= 0 for target in row["targets"])
            if broad or threads.intersection(row["targets"]):
                to_shell.append(row)
            if row["senderThread"] in threads:
                if not row["targets"]:
                    unresolved.append(row)
                if broad or self.host_identity["pid"] in row["targets"]:
                    to_host.append(row)
        premature = [row for row in to_host if self.case != "owned" or self.stop_requested_ns is None
                     or row["atUs"] < self.stop_requested_ns // 1000]
        result = {"file": path.name, "bytes": len(data), "sha256": digest(data),
                  "snapshotNs": time.monotonic_ns(), "pidNamespace": self.original["namespaces"]["pid"],
                  "originalDesktop": self.original, "originalHost": self.host_identity,
                  "desktopThreads": sorted(threads), "directedSignalsToDesktop": to_shell,
                  "desktopShutdownSignalDeliveries": received, "desktopSignalsToHost": to_host,
                  "unresolvedDesktopSignalTargets": unresolved, "unauthorizedHostSignals": premature,
                  "explicitStopRequestedEpochNs": self.stop_requested_ns,
                  "scope": "through original desktop exit, before test-owned cooperative fixture shutdown"}
        self.report["signalAudit"] = result
        self.save()
        require(not to_shell and not received and not unresolved and not premature,
                "A signal crossed the compact-close ownership boundary")
        require(all(row["signal"] == "SIGTERM" for row in to_host),
                "Owned Host received a non-normal-Stop signal")
        require(not self.primary.record.get("teardownActions"),
                "A signalled desktop teardown cannot be reported as normal native close")
        result["passed"] = True

    def run(self):
        self.bootstrap()
        self.attach_host()
        self.phase = "one-physical-prompt"
        self.ui.put_draft(self.spec["prompt"], "only-model-prompt")
        self.ui.input("submit-original-prompt", sessionId=self.ready["sessionId"])
        self.ui.click(self.ui.label("ChatComposer", "发送"))
        held = self.host.until("compact-original-prefix-held", lambda value:
                               value["running"] and value["model"]["calls"]
                               and value["model"]["calls"][0]["sentPrefix"] is not None)
        self.invariants(held)
        self.ui.find(self.ui.stop_name, action=True)
        self.report["initialCompactEntry"] = self.open_compact("held-turn-forwarded-todo")
        self.leave_only_compact("workspaceCloseWhileRunning")
        self.witness("last-compact-prefix-held", present=True)
        self.report["heldCompactClose"] = {"atNs": time.monotonic_ns(), "method": "physical Openbox Alt+F4",
                                          "before": self.ui.close_window(self.compact_xid)}
        wait_for("last compact genuinely absent", lambda:
                 not self.native.windows(self.primary.pid, self.compact_title))
        self.witness("absent-original-prefix-held", present=False)
        self.report["advance"] = {"atNs": time.monotonic_ns(), "reply": self.host.ask("advance")}
        require(self.report["advance"]["reply"].get("ok") is True, "Original middle barrier was not accepted")
        self.host.until("compact-middle-observed-absent", lambda value:
                        value["model"]["calls"][0]["sentMiddle"] is not None and
                        any(frame.get("sha256") == digest(self.spec["middle"].encode()) for frame in value["frames"]))
        self.witness("absent-original-middle-held", present=False, middle=True)
        self.report["release"] = {"atNs": time.monotonic_ns(), "reply": self.host.ask("release")}
        require(self.report["release"]["reply"].get("ok") is True, "Original terminal barrier was not accepted")
        final = self.host.until("compact-original-native-completion", lambda value:
                                value["terminal"] is not None and not value["running"])
        self.invariants(final, middle=True, completed=True)
        self.report["finalNativeOutcome"] = final
        self.witness("completed-with-no-windows", present=False, middle=True, completed=True)

        # An untouched official reopen lets the real Qt connection consume the
        # original completion before the final close; no prompt is resubmitted.
        self.report["reopenChatEntry"] = self.forward_chat("completed-forwarded-chat")
        self.xid = self.ui.mapped()
        self.ui.find(self.ui.label("Main", "DSH 已连接"))
        self.ui.find(self.ui.draft_name)
        wait_for("completed original turn no longer stoppable in Qt", lambda:
                 not any(node.name == self.ui.stop_name for node in self.ui.nodes()))
        view = self.ui.state(self.spec)
        require(self.spec["title"] in view["currentTitles"] and not view["stoppable"],
                "Reopened workspace is not showing the original completed conversation")
        self.require_binding(view, self.spec["title"], self.ready["sessionId"])
        self.report["completedOriginalView"] = view
        self.invariants(self.host.observe("completed-before-final-staging"), middle=True, completed=True)
        if self.case == "owned":
            self.phase = "explicit-owned-stop-after-completion"
            self.stop_requested_ns = time.time_ns()
            self.report["explicitStop"] = {"requestedEpochNs": self.stop_requested_ns,
                                            "afterNativeTerminal": final["terminal"], "result": self.stop_owned()}
        self.report["reopenedCompactEntry"] = self.open_compact("completed-forwarded-todo")
        self.leave_only_compact("workspaceCloseAfterCompletion")
        self.phase = "last-idle-compact-native-close"
        _, screen = self.ui.image("last-idle-compact")
        self.report["lastCompactClose"] = {"atNs": time.monotonic_ns(), "method": "physical Openbox Alt+F4",
                                          "originalOwner": self.same_owner(), "screen": screen,
                                          "before": self.ui.close_window(self.compact_xid)}
        code = self.primary.wait(8)
        self.report["lastCompactClose"]["originalExitCode"] = code
        require(code == 0, "Original desktop did not naturally exit zero on the last idle compact close")
        after = self.native.state(self.primary.pid, self.compact_xid, self.compact_title)
        require(after["process"] is None and not after["exists"] and not self.managed_windows(),
                "Naturally exited original desktop retained a native window or process")
        self.report["lastCompactClose"]["after"] = after
        if self.case == "exit":
            observation = self.host.observe("external-after-original-desktop-exit")
            self.invariants(observation, middle=True, completed=True)
            require(observation["hostAlive"] and not observation["cached"]
                    and observation["snapshotSource"] == "signed-native-read",
                    "External Host is not independently observable after desktop exit")
            self.report["externalHostAfterDesktopExit"] = {"identity": process(self.ready["hostPid"]),
                                                           "nativeObservation": observation}
        self.audit_signals()
        require(sum(row["kind"] == "submit-original-prompt" for row in self.ui.inputs) == 1,
                "Driver did not use exactly one physical prompt")
        self.report["turnWindowVerdict"] = {"passed": True, "recordedNs": time.monotonic_ns(),
                                            "originalTurn": self.original_turn, "originalModelCall": self.original_call,
                                            "originalReason": final["terminal"]["reason"],
                                            "originalCause": final["terminal"].get("cause"),
                                            "originalDesktopExitCode": code, "cleanupNotPartOfSuccessfulEdge": True}
        self.save()


if __name__ == "__main__":
    sys.exit(main(CompactJourney))
