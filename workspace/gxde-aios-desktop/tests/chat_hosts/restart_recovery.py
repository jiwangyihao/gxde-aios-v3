#!/usr/bin/env python3
"""Two native DSH Hosts restart independently while one installed Qt desktop stays alive."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
import re
from pathlib import Path
import select
import signal
import socket
import subprocess as sp
import sys
import threading
import time

from desktop import Failure, Window, command, digest, require, stop, wait_for, write_result
from cold_reconnect import APPROVAL_BUTTONS, contains, one, physical_click

QUESTION_BUTTONS = ("提交回答", "取消", "作为新回合发送回答")


def choose(window, spec):
    window.click("打开会话：" + spec["title"])
    window.find("当前会话：" + spec["title"])
    row = window.find("打开会话：" + spec["title"])
    descriptions = window.a11y.descriptions(window.process.pid, {row.name})
    require(row.states & (1 << 23) and len(descriptions) == 1
            and spec["cwd"] + " · " + spec["sessionId"] in descriptions[0]["description"],
            "native-session-row-owner-mismatch")


def history_ui(window, spec, other):
    window.find("当前会话：" + spec["title"])
    def visible():
        nodes = window.nodes()
        require(not any(contains(nodes, other[key]) for key in ("prompt", "finalText")), "foreign-session-history-visible")
        return nodes if contains(nodes, spec["prompt"]) else None
    wait_for("original-native-prompt-not-visible", visible)
    nodes = window.nodes()
    draft = one(nodes, "消息草稿")
    require((draft is not None and draft.text == "") or one(nodes, "问题回答卡片") is not None,
            "unexpected-recovery-draft-or-question-dock")
    return {"sessionId": spec["sessionId"], "workspaceId": spec["workspaceId"], "cwd": spec["cwd"],
            "promptVisible": True, "foreignHistoryAbsent": True}


def approval_ui(window, spec, other):
    evidence = history_ui(window, spec, other)
    def card():
        nodes = window.nodes()
        controls = [one(nodes, name) for name in APPROVAL_BUTTONS]
        reason = any(spec["cwd"] in (node.text or node.name) and "note.txt" in (node.text or node.name) for node in nodes)
        if not one(nodes, "需要你的许可") or not one(nodes, "工具：read") or not reason:
            return None
        require(not any(node.name in QUESTION_BUTTONS for node in nodes), "foreign-question-on-approval")
        return controls if all(node and node.enabled for node in controls) else None
    controls = wait_for("native-owned-approval-not-visible", card)
    evidence.update(tool="read", approval="pending", reasonContainsWorkspaceAndFile=True)
    return evidence, controls[1]


def question_ui(window, spec, other, *, selected=False):
    evidence = history_ui(window, spec, other)
    def card():
        nodes = window.nodes()
        buttons = [node for node in window.nodes(role="push button")
                   if node.name == "提交回答" and "Action" in node.interfaces]
        window.report["questionSubmitCandidates"] = [{"rect": list(node.rect), "states": node.states,
            "enabled": node.enabled, "interfaces": sorted(node.interfaces)} for node in buttons]
        require(len(buttons) <= 1, "ambiguous-native-submit-action")
        submit = buttons[0] if buttons else None
        options = sorted(window.nodes(role="radio button"), key=lambda node: node.rect[1])
        if not one(nodes, "问题回答卡片") or not contains(nodes, spec["question"]) or len(options) != 2 or submit is None:
            return None
        require([node.name for node in options] == ["Keep amber (Recommended)", spec["choice"]], "question-owner-options-mismatch")
        require(not any(node.name in APPROVAL_BUTTONS for node in nodes), "foreign-approval-on-question")
        if [bool(node.states & (1 << 4)) for node in options] != [False, selected] or submit.enabled != selected:
            return None
        return (options[1], submit) if all(node.enabled for node in options) else None
    controls = wait_for("native-owned-question-not-visible", card)
    evidence.update(question=spec["question"], selected=selected, submitEnabled=selected)
    return evidence, controls


def terminal_ui(window, spec, other):
    evidence = history_ui(window, spec, other)
    def terminal():
        nodes = window.nodes()
        return contains(nodes, spec["finalText"]) and not any(
            node.enabled and node.name in (*APPROVAL_BUTTONS, *QUESTION_BUTTONS) for node in nodes)
    wait_for("owned-terminal-result-not-visible", terminal)
    evidence.update(finalText=spec["finalText"], oldRequestActionable=False)
    return evidence


class RestartWindow(Window):
    def __init__(self, home, report):
        super().__init__(home, report)
        # Cold question creation measured 3.6s of real Qt work; one bounded
        # read avoids retries or duplicate UI actions during that transition.
        for reader in (self.a11y, self.settings_a11y):
            def bounded_call(bus, path, interface, method, *args, reader=reader):
                proxy = reader.bus.get_object(bus, path, introspect=False)
                return proxy.get_dbus_method(method, interface)(*args, timeout=8)
            reader._call = bounded_call

    def start(self):
        # Stop retaining diagnostics before any launch link is entered.
        self.startup_diagnostics = True
        self.process = sp.Popen(["/tmp/app/gxde-aios-desktop", "--chat"], cwd=self.home,
                                env=self.env, stdout=sp.DEVNULL, stderr=sp.PIPE)
        def startup_log():
            with Path("/tmp/artifacts/app-startup.log").open("wb") as log:
                for line in self.process.stderr:
                    if self.startup_diagnostics or any(marker in line for marker in
                            (b"Binding loop", b"polish", b"ReferenceError", b"TypeError", b"Cannot assign")):
                        log.write(re.sub(rb"https?://\S+", b"[endpoint]", line))
                        log.flush()
        threading.Thread(target=startup_log, daemon=True).start()
        self.identity = self.process_identity()
        def mapped():
            self.alive()
            result = command("xdotool", "search", "--all", "--onlyvisible", "--pid", self.process.pid,
                             "--name", "^小埃同学$", allowed=(0, 1))
            values = result.stdout.split()
            require(len(values) <= 1, "duplicate-workbench-window")
            return int(values[0]) if values else None
        self.xid = wait_for("cold-workbench-not-visible", mapped, 24)
        command("xdotool", "windowactivate", "--sync", self.xid)
        wait_for("native-workbench-focus-not-ready", lambda:
                 command("xdotool", "getactivewindow", allowed=(0, 1)).stdout.strip() == str(self.xid).encode())
        self.key("alt+F10")
        self.find("连接 DSH")
        self.same_window()
        self.startup_diagnostics = False
        self.report["desktop"] = {"pid": self.process.pid, "xid": self.xid, "argv": ["--chat"]}

    def cpu_sample(self):
        root = Path("/proc") / str(self.process.pid)
        fields = (root / "stat").read_text().rsplit(") ", 1)[1].split()
        return {"ticks": int(fields[11]) + int(fields[12]), "state": fields[0],
                "wchan": (root / "wchan").read_text().strip()}

    def nodes(self, **kwargs):
        before, started = self.cpu_sample(), time.monotonic()
        try:
            return super().nodes(**kwargs)
        except self.a11y.dbus.DBusException as error:
            if error.get_dbus_name() == "org.freedesktop.DBus.Error.NoReply":
                probe = {"before": before, "after": self.cpu_sample(),
                         "elapsedMs": round((time.monotonic() - started) * 1000, 2)}
                self.report["questionUiProfile"] = probe
                root = self.a11y.roots.get(self.process.pid)
                if root:
                    began = time.monotonic()
                    try:
                        proxy = self.a11y.bus.get_object(*root, introspect=False)
                        children = proxy.get_dbus_method("GetChildren", "org.a11y.atspi.Accessible")(timeout=8)
                        probe["rootProbe"] = {"children": len(children)}
                    except self.a11y.dbus.DBusException as observed:
                        probe["rootProbe"] = {"error": observed.get_dbus_name()}
                    probe["rootProbe"].update(elapsedMs=round((time.monotonic() - began) * 1000, 2), cpu=self.cpu_sample())
            raise

    def settings(self, *, connection=False):
        require(self.settings_xid is None, "settings-already-open")
        self.click("设置")
        self.settings_xid = wait_for("settings-native-window-not-visible", self.native_settings)
        wait_for("settings-native-window-not-focused", lambda:
                 command("xdotool", "getactivewindow", allowed=(0, 1)).stdout.strip() == str(self.settings_xid).encode())
        rows = [node for node in self.nodes(role="list item") if node.name == "引擎连接"]
        require(len(rows) == 1, "engine-settings-category-not-unique")
        if not rows[0].states & (1 << 23):
            physical_click(self, rows[0])
        self.launch_field()

    def login(self, link, *, add=False):
        self.settings()
        if add:
            self.click("添加聊天宿主")
            self.selected = 1
        self.type("DSH 启动链接", link, secret=True)
        self.click("连接")
        wait_for("launch-link-not-cleared", lambda: self.find("DSH 启动链接").text == ""
                 and not self.find("连接").enabled and not any(node.name == "正在连接 DSH" for node in self.nodes()))
        self.dismiss_settings()
        wait_for("native-host-sessions-not-visible", lambda:
                 any(node.name.startswith("打开会话：N02 restart") for node in self.nodes()))

    def switch(self, index):
        self.settings()
        super().switch(index)
        self.dismiss_settings()


class Native:
    def __init__(self, home, owner, port, phase):
        require(home.is_dir() and (phase == "reopen" or not any(home.iterdir())), "invalid-owned-host-home")
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home),
                   DSH_HOME=str(home / "dsh"), DSH_AGENTS_HOME=str(home / "agents"),
                   GXDE_CHAT_HOST_FIXTURE="/tmp/fixtures/gxde-aios-plugins")
        self.process = sp.Popen([os.environ["CHAT_HOST_NODE"], Path(__file__).with_name("restart_host.mjs"),
                                 home, owner, str(port), phase], cwd=home, env=env,
                                stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE)
        self.buffer, self.ready, self.owner, self.phase = bytearray(), None, owner, phase

    def receive(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            require(select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))[0],
                    "native-observation-timeout")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            require(chunk, "native-observation-eof")
            require(len(self.buffer) + len(chunk) <= 4 * 1024 * 1024, "native-observation-exceeds-four-mib")
            self.buffer.extend(chunk)
        line, _, self.buffer = self.buffer.partition(b"\n")
        return json.loads(line)

    def start(self):
        ready = self.receive(35)
        require(ready.get("ready") is True and ready["owner"] == self.owner and ready["phase"] == self.phase
                and ready["hostPid"] == self.process.pid and set(ready["cases"]) == {"a", "b"},
                "invalid-native-restart-readiness")
        self.ready = ready
        return ready

    def ask(self, op="observe"):
        require(op in ("observe", "quit") and self.process.poll() is None, "owned-host-not-running")
        self.process.stdin.write((json.dumps({"op": op}) + "\n").encode())
        self.process.stdin.flush()
        row = self.receive(15)
        require(row.get("ok") is True and row["owner"] == self.owner and row["phase"] == self.phase
                and row["hostPid"] == self.process.pid, "invalid-native-restart-observation")
        for lane, case in row["cases"].items():
            spec = self.ready["cases"][lane]
            require(all(case[key] == spec[key] for key in ("sessionId", "workspaceId", "cwd")),
                    "native-session-owner-changed")
            require([record["event"]["seq"] for record in case["records"]] == list(range(len(case["records"]))),
                    "persisted-sequence-not-contiguous")
        self.last_observation = row
        return row

    def disk(self, observed):
        require(self.process.poll() is None, "owned-host-not-running-for-disk-read")
        self.process.stdin.write(b'{"op":"durable"}\n')
        self.process.stdin.flush()
        disk = self.receive(15)
        require(disk["owner"] == self.owner and set(disk["cases"]) == {"a", "b"}, "invalid-durable-host-owner")
        for lane, case in disk["cases"].items():
            require(case["events"] == [record["event"] for record in observed["cases"][lane]["records"]],
                    "raw-disk-events-differ-from-native-query")
            case["eventCount"] = len(case.pop("events"))
        return disk

    def crash(self):
        require(self.process.poll() is None, "host-already-exited")
        self.process.kill()
        require(self.process.wait(timeout=5) == -signal.SIGKILL, "host-not-really-stopped")
        self.ready["launchUrl"] = ""
        return -signal.SIGKILL


def events(case, kind):
    return [row["event"] for row in case["records"] if row["event"]["type"] == kind]


def user_messages(case):
    return [event for event in events(case, "user/message") if event["data"].get("source", {}).get("kind") == "user"]


def assert_pending(case, lane):
    require(len(user_messages(case)) == 1 and len(events(case, "turn/start")) == 1
            and len(events(case, "step/start")) == 1 and len(events(case, "tool/call")) == 1
            and not events(case, "tool/result") and not events(case, "turn/end")
            and case["pending"] == ["approval/request" if lane == "a" else "user-questions/request"],
            "native-original-request-not-pending")


def assert_terminal(case, spec):
    require(not case["pending"] and len(user_messages(case)) == 1
            and len(events(case, "turn/start")) == 1 and len(events(case, "tool/call")) == 1
            and len(events(case, "tool/result")) == 1 and len(events(case, "step/start")) == 2
            and len(events(case, "turn/end")) == 1
            and events(case, "turn/end")[0]["data"]["reason"]["kind"] == "completed",
            "native-settlement-count-mismatch")
    texts = [part["text"] for row in events(case, "assistant/message")
             for part in row["data"]["message"]["content"] if part["type"] == "text"]
    require(texts == [spec["finalText"]], "native-final-text-owner-mismatch")
    if spec["lane"] == "a":
        asked, decided = events(case, "approval/asked"), events(case, "approval/decided")
        require(len(asked) == len(decided) == 1 and asked[0]["data"]["id"] == decided[0]["data"]["id"]
                and decided[0]["data"]["outcome"] == "rejected" and case["dispatches"] == 0,
                "approval-settlement-owner-mismatch")
    else:
        result = events(case, "tool/result")[0]["data"]["message"]
        answers = json.loads("\n".join(part["text"] for part in result["content"] if part["type"] == "text"))["answers"]
        require(not result.get("isError") and len(answers) == 1 and answers[0]["id"] == spec["questionId"]
                and answers[0]["selected"] == [spec["choice"]] and case["dispatches"] == 1,
                "question-settlement-owner-mismatch")


def assert_recovered(before, after, pending_lane):
    for lane in ("a", "b"):
        old, new = before["cases"][lane], after["cases"][lane]
        require(new["records"][:len(old["records"])] == old["records"], "persisted-history-prefix-changed")
        require(not new["pending"] and new["modelReceipts"] == 0 and new["dispatches"] == 0,
                "restart-replayed-native-work")
        suffix = [row["event"] for row in new["records"][len(old["records"]):]]
        require(suffix and suffix[-1]["type"] == "session/end-seed" and suffix[-1]["data"] == {},
                "native-resume-marker-mismatch")
        if lane != pending_lane:
            require(len(suffix) == 1, "settled-history-changed-on-restart")
            continue
        require([row["type"] for row in suffix] == ["tool/result", "step/end", "turn/end", "session/end-seed"]
                and suffix[0]["data"]["message"]["toolCallId"] == events(old, "tool/call")[0]["data"]["callId"]
                and suffix[0]["data"]["message"]["isError"] is True
                and suffix[0]["data"]["error"]["code"] == "TOOL_OUTCOME_UNKNOWN"
                and suffix[2]["data"]["reason"]["kind"] == "interrupted"
                and len(user_messages(new)) == 1 and len(events(new, "tool/call")) == 1
                and len(events(new, "tool/result")) == 1 and not events(new, "approval/decided"),
                "native-crash-repair-not-exactly-once")
    require(after["wire"] == {"prompts": 0, "replies": 0}, "restart-resent-prompt-or-reply")


def recovered_ui(window, spec, other):
    evidence = history_ui(window, spec, other)
    nodes = window.nodes()
    require(not any(node.enabled and node.name in (*APPROVAL_BUTTONS, *QUESTION_BUTTONS) for node in nodes)
            and not any(node.enabled for node in window.nodes(role="radio button")),
            "orphaned-request-still-actionable-after-host-restart")
    evidence.update(originalPromptVisible=True, oldRequestActionable=False)
    return evidence


def inside():
    os.umask(0o077)
    work, output = Path("/tmp/work"), Path("/tmp/artifacts")
    report = {"case": "real-host-restart", "status": "failed", "stage": "isolation",
              "physicalInputs": 0, "stages": [], "hosts": [], "cleanup": {"hostExits": []}}
    hosts, window = {}, None
    exit_code = 1
    try:
        require(all(os.readlink("/proc/self/ns/" + name) != os.environ["CHAT_OUTER_" + name.upper()]
                    for name in ("net", "mnt", "pid")) and not os.environ.get("DISPLAY"), "private-namespaces-required")
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "loopback-only-required")
        sys.path.insert(0, "/tmp/product/gxde-aios-desktop/tests")
        from attachments.verify import boot_display
        from attachments.desktop import _private_environment
        from PIL import ImageGrab
        with ExitStack() as stack:
            Path("/tmp/.X11-unix").mkdir(mode=0o700)
            boot_display(stack, work, screen_size=(1800, 1200))
            _private_environment(work)
            report["isolation"] = {"network": "private-loopback", "pidMountDisplayBus": "private",
                                   "profiles": "synthetic-owned-only", "systemServicesStopped": 0}
            for owner, port in (("A", 18791), ("B", 18792)):
                home = work / ("host-" + owner)
                home.mkdir(mode=0o700)
                hosts[owner] = Native(home, owner, port, "fresh")
                ready = hosts[owner].start()
                report["hosts"].append({"owner": owner, "phase": "fresh", "pid": hosts[owner].process.pid,
                                        "cases": ready["cases"]})
            specs = {owner: host.ready["cases"] for owner, host in hosts.items()}
            home = work / "desktop"
            home.mkdir(mode=0o700)
            window = RestartWindow(home, report)
            stack.callback(lambda: ImageGrab.grab().save(output / "last-ui.png"))
            report["stage"] = "native-qt-window-start"
            window.start()
            identity, xid = window.identity, window.xid
            report["stage"] = "login-native-host-A"
            window.login(hosts["A"].ready["launchUrl"])
            report["stage"] = "login-native-host-B"
            window.login(hosts["B"].ready["launchUrl"], add=True)
            maps = Path(f"/proc/{window.process.pid}/maps").read_text()
            mapped = [Path(line.split(None, 5)[-1]) for line in maps.splitlines()
                      if len(line.split(None, 5)) == 6 and "x" in line.split(None, 5)[1]]
            require(any(path.name == "libQt6Core.so.6.8.2" for path in mapped)
                    and any(path.is_relative_to("/tmp/sdk") and path.name == "libgxde_style_plugin.so" for path in mapped)
                    and any(path.is_relative_to("/tmp/sdk") and path.name.startswith("libgxde-bernese-qt6.so") for path in mapped),
                    "official-private-qt-gxtk7-runtime-not-mapped")
            report["runtime"] = {"appSha256": digest("/tmp/app/gxde-aios-desktop"),
                "hostManifestSha256": digest("/tmp/host/gxde-host-runtime.json"),
                "sdkManifestSha256": digest("/tmp/sdk/share/gxtk7/sdk-manifest.json"), "qt": "6.8.2",
                "officialStyleAndBerneseMapped": True}

            def snapshot(stage, visible=None):
                window.same_window()
                require(window.identity == identity and window.xid == xid, "desktop-restarted-with-host")
                rows = {owner: host.ask() for owner, host in hosts.items()}
                disk = {owner: host.disk(rows[owner]) for owner, host in hosts.items()}
                if report["stages"]:
                    prior = report["stages"][-1]["disk"]
                    for owner in hosts:
                        for lane in ("a", "b"):
                            old_hashes = prior[owner]["cases"][lane]["rowHashes"]
                            require(disk[owner]["cases"][lane]["rowHashes"][:len(old_hashes)] == old_hashes,
                                    "raw-persisted-row-prefix-changed")
                report["stage"] = stage
                report["stages"].append({"stage": stage, "timeNs": time.monotonic_ns(), "native": rows,
                                          "desktopIdentity": list(identity), "xid": xid, "visible": visible, "disk": disk})
                return rows

            def quiet(stage, previous, seconds=0.4):
                deadline = time.monotonic() + seconds
                samples = 0
                while True:
                    rows = {owner: host.ask() for owner, host in hosts.items()}
                    require(rows == previous, "readonly-ui-transition-mutated-native-history")
                    samples += 1
                    if samples >= 3 and time.monotonic() >= deadline:
                        break
                    time.sleep(0.1)
                snapshot(stage)

            def shot(name):
                window.same_window()
                ImageGrab.grab().save(output / (name + ".png"))

            report["stage"] = "four-distinct-concurrent-requests"
            baseline = snapshot("both-hosts-connected-without-writes")
            require(all(row["wire"] == {"prompts": 0, "replies": 0} for row in baseline.values()), "connection-wrote-native-work")
            # All four turns remain live together; host/session content and call IDs are distinct.
            for index, owner in enumerate(("A", "B")):
                window.switch(index)
                for lane in ("a", "b"):
                    report["stage"] = "send-" + owner + lane
                    spec, other = specs[owner][lane], specs[owner]["b" if lane == "a" else "a"]
                    choose(window, spec)
                    window.type("消息草稿", spec["prompt"])
                    window.click("发送")
                    wait_for("original-native-request-not-observed", lambda:
                             hosts[owner].ask()["cases"][lane]["pending"], 15)
                    (approval_ui if lane == "a" else question_ui)(window, spec, other)
            pending = snapshot("all-four-native-turns-pending")
            for row in pending.values():
                require(row["wire"] == {"prompts": 2, "replies": 0}, "four-prompt-count-mismatch")
                for lane in ("a", "b"):
                    assert_pending(row["cases"][lane], lane)
            shot("01-four-pending-B-question")

            # Settle a different lane on each Host before restart; the other two remain live.
            window.switch(0)
            choose(window, specs["A"]["a"])
            _, deny = approval_ui(window, specs["A"]["a"], specs["A"]["b"])
            physical_click(window, deny)
            wait_for("A-denial-not-settled", lambda: events(hosts["A"].ask()["cases"]["a"], "turn/end"), 15)
            terminal_ui(window, specs["A"]["a"], specs["A"]["b"])
            window.switch(1)
            choose(window, specs["B"]["b"])
            _, controls = question_ui(window, specs["B"]["b"], specs["B"]["a"])
            physical_click(window, controls[0])
            before_selection = {owner: host.ask() for owner, host in hosts.items()}
            _, controls = question_ui(window, specs["B"]["b"], specs["B"]["a"], selected=True)
            quiet("selected-option-not-submitted", before_selection)
            physical_click(window, controls[1])
            wait_for("B-question-not-settled", lambda: events(hosts["B"].ask()["cases"]["b"], "turn/end"), 15)
            terminal_ui(window, specs["B"]["b"], specs["B"]["a"])
            before = snapshot("one-settled-and-one-pending-per-host")
            for owner, settled, pending_lane in (("A", "a", "b"), ("B", "b", "a")):
                assert_terminal(before[owner]["cases"][settled], specs[owner][settled])
                assert_pending(before[owner]["cases"][pending_lane], pending_lane)
                require(before[owner]["wire"] == {"prompts": 2, "replies": 1}, "pre-restart-write-count")
            shot("02-B-answer-settled")

            previous = before
            for index, owner, pending_lane in ((0, "A", "b"), (1, "B", "a")):
                other_owner = "B" if owner == "A" else "A"
                window.switch(index)
                choose(window, specs[owner][pending_lane])
                (question_ui if pending_lane == "b" else approval_ui)(window, specs[owner][pending_lane],
                                                                    specs[owner]["a" if pending_lane == "b" else "b"])
                shot("03-" + owner + "-before-host-stop")
                report["stage"] = "actual-SIGKILL-only-owned-host-" + owner
                old = hosts[owner]
                old_identity = old.process.pid
                report["cleanup"]["hostExits"].append(old.crash())
                window.same_window()
                # The other Host is still live while this owner is down. No input on an old request.
                require(hosts[other_owner].ask() == previous[other_owner], "other-host-mutated-while-owner-down")
                wait_for("lost-host-not-visible-offline", lambda:
                         any(node.name == "连接 DSH" for node in window.nodes()), 15)
                disabled = [node for node in window.nodes() if node.name in (*APPROVAL_BUTTONS, *QUESTION_BUTTONS)]
                require(not any(node.enabled for node in disabled), "offline-request-actionable")
                shot("04-" + owner + "-host-stopped-same-desktop")
                restarted = Native(work / ("host-" + owner), owner, 18791 + index, "reopen")
                hosts[owner] = restarted
                ready = restarted.start()
                require(ready["cases"] == specs[owner] and restarted.process.pid != old_identity,
                        "host-restart-recreated-session-or-process")
                report["hosts"].append({"owner": owner, "phase": "reopen", "pid": restarted.process.pid,
                                        "previousPid": old_identity, "port": 18791 + index})
                recovered = restarted.ask()
                assert_recovered(previous[owner], recovered, pending_lane)
                # The old launch URL stays only in the UI process. Reconnect uses this Host's real new launch URL.
                window.login(ready["launchUrl"])
                choose(window, specs[owner][pending_lane])
                visible = recovered_ui(window, specs[owner][pending_lane], specs[owner]["a" if pending_lane == "b" else "b"])
                shot("05-" + owner + "-recovered-original-history")
                settled = "a" if pending_lane == "b" else "b"
                choose(window, specs[owner][settled])
                terminal_ui(window, specs[owner][settled], specs[owner][pending_lane])
                rows = snapshot(owner + "-host-restarted-same-desktop", visible)
                require(rows[other_owner] == previous[other_owner], "other-host-changed-after-restart")
                assert_recovered(previous[owner], rows[owner], pending_lane)
                quiet(owner + "-restart-no-resend-or-resettlement", rows, 1.2)
                previous = rows
            final = snapshot("both-hosts-restarted-no-duplicate-work")
            for row in final.values():
                require(row["wire"] == {"prompts": 0, "replies": 0}, "post-restart-background-write")
                for case in row["cases"].values():
                    require(len(user_messages(case)) == 1 and len(events(case, "tool/call")) == 1
                            and len(events(case, "tool/result")) == 1, "duplicate-final-message-or-settlement")
            report["desktopUnchangedAcrossBothHostRestarts"] = True
            report["recoveryContract"] = "durable-history-and-safe-interrupted-tail; pending-waterfalls-not-resumed"
            report["cleanup"]["desktopExit"] = window.quit()
            window = None
            for owner, host in hosts.items():
                row = host.ask("quit")
                require(row == final[owner], "host-normal-cleanup-changed-history")
                code = host.process.wait(timeout=12)
                report["cleanup"]["hostExits"].append(code)
                require(code == 0, "reopened-host-cleanup-failed")
            report.update(status="passed", stage="complete")
            exit_code = 0
    except (Exception, KeyboardInterrupt) as error:
        report["error"] = {"type": type(error).__name__, "code": str(error) if isinstance(error, Failure) else "private-restart-stage-failed"}
        import traceback
        report["error"]["location"] = [{"file": Path(frame.filename).name, "line": frame.lineno,
                                          "function": frame.name} for frame in traceback.extract_tb(error.__traceback__)]
        if hasattr(error, "get_dbus_name"):
            report["error"]["dbusName"] = error.get_dbus_name()
        report["lastNativeObservations"] = {owner: host.last_observation for owner, host in hosts.items()
                                             if hasattr(host, "last_observation")}
    finally:
        if window is not None:
            try:
                from PIL import ImageGrab
                ImageGrab.grab().save(output / "failure.png")
            except Exception:
                pass
            report["cleanup"]["desktopForcedExit"] = stop(window.process)
        for owner, host in hosts.items():
            if host.process.poll() is None:
                stop(host.process)
            if host.ready:
                host.ready["launchUrl"] = ""
            # Fixture diagnostics contain only a fixed marker and exception code, never native logs.
            diagnostics = host.process.stderr.read().decode("utf-8", "replace")
            if diagnostics:
                report.setdefault("hostDiagnostics", {})[owner] = diagnostics
        write_result(output, report)
    return exit_code


def launch(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("install", "sdk", "tools", "artifacts"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.artifacts.resolve()
    require(output.is_dir() and not any(output.iterdir()), "fresh-evidence-directory-required")
    install, sdk, tools = (getattr(args, name).resolve(strict=True) for name in ("install", "sdk", "tools"))
    source = Path(__file__).resolve().parents[3]
    runtime = install / "usr/libexec/gxde-aios/host"
    app = install / "usr/bin/gxde-aios-desktop"
    require(app.is_file() and (runtime / "gxde-host-runtime.json").is_file(), "frozen-install-incomplete")
    uid, gid = os.getuid(), os.getgid()
    descriptors = []
    for name, content in (("passwd", f"root:x:0:0:root:/tmp/root:/bin/false\ntest:x:{uid}:{gid}:synthetic:/tmp/work/driver-home:/bin/false\n"),
                          ("group", f"root:x:0:\ntest:x:{gid}:\n"), ("machine-id", "3a655dd3c5b04177b61d49c0e2e0600f\n")):
        fd = os.memfd_create("n02host-" + name)
        os.write(fd, content.encode())
        os.lseek(fd, 0, os.SEEK_SET)
        descriptors.append((name, fd))
    command_line = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--tmpfs", "/etc",
        "--ro-bind", "/etc/fonts", "/etc/fonts", "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache",
        "--ro-bind", "/etc/os-release", "/etc/os-release", "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/dev/shm", "--ro-bind", str(source), "/tmp/product",
        "--ro-bind", str(app), "/tmp/app/gxde-aios-desktop", "--ro-bind", str(runtime), "/tmp/host",
        "--ro-bind", str(sdk), "/tmp/sdk", "--ro-bind", str(tools), "/tmp/tools",
        "--bind", str(output), "/tmp/artifacts", "--tmpfs", "/tmp/fixtures/gxde-aios-plugins"]
    for name, fd in descriptors:
        command_line += ["--file", str(fd), "/etc/" + name]
    if (tools / "etc/xdg").is_dir():
        command_line += ["--ro-bind", str(tools / "etc/xdg"), "/etc/xdg"]
    for name in ("node_modules", "packages", "package.json", "gxde-host-runtime.json"):
        command_line += ["--ro-bind", str(runtime / name), "/tmp/fixtures/gxde-aios-plugins/" + name]
    for name in ("scripts", "test"):
        command_line += ["--ro-bind", str(source / "gxde-aios-plugins" / name), "/tmp/fixtures/gxde-aios-plugins/" + name]
    for directory in ("/tmp/work", "/tmp/work/driver-home", "/tmp/work/runtime", "/tmp/work/tmp"):
        command_line += ["--dir", directory]
    node = "/tmp/host/node_modules/node/bin/node"
    env = {"PATH": "/tmp/tools/bin:/tmp/host/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "LD_LIBRARY_PATH": "/tmp/sdk/lib:/tmp/tools/lib", "QML_IMPORT_PATH": "/tmp/sdk/lib/qt6/qml:/tmp/tools/qml",
        "HOME": "/tmp/work/driver-home", "USERPROFILE": "/tmp/work/driver-home", "M9_TEST_HOME": "/tmp/work/driver-home",
        "TMPDIR": "/tmp/work/tmp", "XDG_RUNTIME_DIR": "/tmp/work/runtime", "XDG_CONFIG_DIRS": "/tmp/tools/etc/xdg",
        "XDG_DATA_DIRS": "/tmp/tools/share:/usr/share",
        "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8", "QT_SCALE_FACTOR": "1", "QT_QPA_PLATFORM": "xcb",
        "QT_QUICK_BACKEND": "software", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1",
        "__EGL_VENDOR_LIBRARY_FILENAMES": "/usr/share/glvnd/egl_vendor.d/50_mesa.json", "LIBGL_ALWAYS_SOFTWARE": "1",
        "GTK_USE_PORTAL": "0", "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/tmp/no-system-bus",
        "GXDE_DSH_NODE": node, "CHAT_HOST_NODE": node, "GXDE_DSH_CLI": "/tmp/host/node_modules/@deepseek-ai/dsh/lib/bin.js",
        "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true", "PYTHONDONTWRITEBYTECODE": "1",
        "NO_PROXY": "localhost,127.0.0.1"}
    for name in ("net", "mnt", "pid"):
        env["CHAT_OUTER_" + name.upper()] = os.readlink("/proc/self/ns/" + name)
    for key, value in env.items():
        command_line += ["--setenv", key, value]
    command_line += ["--chdir", "/tmp/work", "--", "/usr/bin/dbus-run-session", "--", "/usr/bin/python3", "-B",
                     "/tmp/product/gxde-aios-desktop/tests/chat_hosts/restart_recovery.py", "--inside"]
    try:
        with (output / "driver.log").open("wb") as log:
            process = sp.Popen(command_line, stdout=log, stderr=log, pass_fds=tuple(fd for _, fd in descriptors), start_new_session=True)
            try:
                code = process.wait(timeout=180)
            except sp.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=8)
                code = 124
        (output / "actual.exit").write_text(str(code) + "\n")
        print("real-host-restart exit=" + str(code))
        return code
    finally:
        for _, fd in descriptors:
            os.close(fd)


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(inside() if sys.argv[1:] == ["--inside"] else launch(sys.argv[1:]))
