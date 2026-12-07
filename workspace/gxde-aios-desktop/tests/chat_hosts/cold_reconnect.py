#!/usr/bin/env python3
"""Installed cold reconnect: one native Host, two sessions, three clean Qt lifetimes."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
from urllib.parse import urlsplit

from desktop import (Controller, Failure, Window, command, require, runtime_witness,
                     stop, wait_for, write_result)


COUNTERS = ("prompts", "modelCalls", "toolCalls", "toolResults", "readDispatches", "asks", "decisions")
IDENTITY = ("sessionId", "workspaceId", "cwd")
CASE_FIELDS = {*IDENTITY, "cursor", "historyHash", *COUNTERS, "approvalId", "outcome", "callId",
               "pending", "completed", "finalText", "answerMatched"}
SPEC_FIELDS = {*IDENTITY, "title", "prompt", "callId", "finalText"}
DEFAULT_CHOICE = "Keep amber (Recommended)"
APPROVAL_BUTTONS = ("允许这一次", "拒绝", "转交审批")
QUESTION_BUTTONS = ("提交回答", "不回答", "作为新回合发送回答")
CHECKED, EDITABLE, SELECTED = 1 << 4, 1 << 7, 1 << 23


class Native(Controller):
    """The private pipe can observe or shut down; it cannot submit UI work."""

    def __init__(self, home):
        super().__init__(home, script="cold_host.mjs")
        self.home = home
        self.previous = None

    def start(self):
        ready = self.receive(40)
        require(isinstance(ready, dict) and set(ready) == {"ready", "launchUrl", "cases"}
                and ready["ready"] is True and isinstance(ready["launchUrl"], str)
                and isinstance(ready["cases"], dict) and set(ready["cases"]) == {"a", "b"},
                "invalid-cold-host-readiness")
        endpoint = urlsplit(ready["launchUrl"])
        require(endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port
                and not endpoint.username and not endpoint.password, "cold-host-not-private-loopback")
        for lane, spec in ready["cases"].items():
            fields = SPEC_FIELDS | ({"question", "choice"} if lane == "b" else set())
            require(isinstance(spec, dict) and set(spec) == fields
                    and all(isinstance(spec[key], str) and spec[key] for key in fields),
                    "invalid-cold-session-readiness")
            cwd = Path(spec["cwd"])
            require(cwd.is_absolute() and cwd.is_dir() and cwd.resolve().is_relative_to(self.home.resolve())
                    and cwd.resolve() != self.home.resolve(), "workspace-outside-private-host-home")
        a, b = ready["cases"]["a"], ready["cases"]["b"]
        require(all(a[key] != b[key] for key in SPEC_FIELDS), "cold-cases-not-independent")
        require(b["choice"] != DEFAULT_CHOICE, "question-choice-is-default")
        self.ready = ready
        return ready

    def ask(self, op):
        require(op in ("observe", "quit") and self.process.poll() is None, "cold-host-not-running")
        self.process.stdin.write((json.dumps({"op": op}) + "\n").encode())
        self.process.stdin.flush()
        row = self.receive(15 if op == "quit" else 8)
        require(isinstance(row, dict) and set(row) == {"ok", "hostPid", "wire", "cases"}
                and row["ok"] is True and row["hostPid"] == self.process.pid
                and isinstance(row["wire"], dict) and set(row["wire"]) == {"prompts", "replies"}
                and all(type(value) is int and 0 <= value <= 2 for value in row["wire"].values())
                and isinstance(row["cases"], dict) and set(row["cases"]) == {"a", "b"},
                "invalid-cold-host-observation")
        for lane, case in row["cases"].items():
            spec = self.ready["cases"][lane]
            require(isinstance(case, dict) and set(case) == CASE_FIELDS
                    and all(case[key] == spec[key] for key in IDENTITY)
                    and all(type(case[key]) is int and case[key] >= 0 for key in (*COUNTERS, "cursor"))
                    and isinstance(case["historyHash"], str)
                    and re.fullmatch(r"[0-9a-f]{64}", case["historyHash"])
                    and type(case["completed"]) is bool and type(case["answerMatched"]) is bool
                    and case["pending"] in (None, "approval" if lane == "a" else "question")
                    and case["outcome"] in (None, "rejected")
                    and case["callId"] in (None, spec["callId"])
                    and case["finalText"] in (None, spec["finalText"])
                    and (case["approvalId"] is None or
                         isinstance(case["approvalId"], str) and bool(case["approvalId"])),
                    "invalid-cold-session-observation")
            require(case["readDispatches"] == 0, "gated-read-was-dispatched")
            require(case["modelCalls"] <= 2 and all(case[key] <= 1 for key in
                    ("prompts", "toolCalls", "toolResults", "asks", "decisions")),
                    "native-work-was-replayed")
            if self.previous is not None:
                previous = self.previous["cases"][lane]
                require(all(case[key] >= previous[key] for key in (*COUNTERS, "cursor")),
                        "native-counter-regressed")
                require(all(previous[key] is None or case[key] == previous[key]
                            for key in ("callId", "approvalId", "finalText", "outcome")),
                        "native-request-identity-changed")
        if self.previous is not None:
            require(all(row["wire"][key] >= self.previous["wire"][key] for key in row["wire"]),
                    "wire-counter-regressed")
        self.previous = row
        return row


def assert_case(case, spec, lane, state):
    started, completed = state != "fresh", state == "terminal"
    expected = {"prompts": int(started), "modelCalls": 2 if completed else int(started),
                "toolCalls": int(started), "toolResults": int(completed), "readDispatches": 0,
                "asks": int(started and lane == "a"), "decisions": int(completed and lane == "a"),
                "pending": None if state != "pending" else "approval" if lane == "a" else "question",
                "completed": completed, "answerMatched": completed and lane == "b",
                "outcome": "rejected" if completed and lane == "a" else None,
                "callId": spec["callId"] if started else None,
                "finalText": spec["finalText"] if completed else None}
    require(all(case[key] == value for key, value in expected.items()), "unexpected-native-session-state")
    require(bool(case["approvalId"]) == (started and lane == "a"), "unexpected-native-approval-identity")


def one(nodes, name):
    matches = [node for node in nodes if node.name == name]
    require(len(matches) <= 1, "ambiguous-cold-ui-control")
    return matches[0] if matches else None


def contains(nodes, text):
    expected = " ".join(text.split())
    return any(expected in " ".join(value.split()) for node in nodes
               if node.name != "消息草稿" and not node.states & EDITABLE
               for value in (node.name, node.text) if value)


def owned_row(window, spec, *, selected=False):
    name = "打开会话：" + spec["title"]
    node = window.find(name)
    bindings = window.a11y.descriptions(window.process.pid, {name})
    require(len(bindings) == 1 and bindings[0]["description"] == spec["cwd"] + " · " + spec["sessionId"],
            "session-row-native-identity-mismatch")
    if selected:
        require(node.states & SELECTED, "native-session-row-not-selected")
        window.find("当前会话：" + spec["title"])
        # Static labels expose their explicit name, not necessarily their rendered text.
        window.find("主机工作目录")
    window.same_window()


def choose(window, spec):
    # Show both registered workspaces with the original filter; never reconstruct an ID.
    window.click("工作区筛选")
    window.click("筛选工作区：所有工作区")
    owned_row(window, spec)
    window.choose(spec)
    owned_row(window, spec, selected=True)


def physical_click(window, node):
    require(node.visible and node.enabled and "Action" in node.interfaces, "card-control-not-actionable")
    window.same_window()
    x, y, width, height = node.rect
    window.report["physicalInputs"] += 1
    command("xdotool", "mousemove", x + width // 2, y + height // 2, "click", 1)


def history_ui(window, spec, other):
    owned_row(window, spec, selected=True)
    window.find("消息草稿")

    def prompt_visible():
        nodes = window.nodes()
        require(not any(contains(nodes, other[key]) for key in ("prompt", "finalText")),
                "foreign-session-history-visible")
        return nodes if contains(nodes, spec["prompt"]) else None

    if not prompt_visible():
        # Browse real history if the pending card has pushed the prompt above the viewport.
        draft, path = window.find("消息草稿"), window.find("主机工作目录")
        x = draft.rect[0] + draft.rect[2] // 2
        y = (path.rect[1] + path.rect[3] + draft.rect[1]) // 2
        window.same_window()
        window.report["physicalInputs"] += 12
        command("xdotool", "mousemove", x, y, "click", "--repeat", 12, "--delay", 35, 4)
        wait_for("original-prompt-not-visible-in-history", prompt_visible)
    latest = one(window.nodes(), "回到最新消息 ↓")
    if latest is not None:
        window.click("回到最新消息 ↓")
    require(window.find("消息草稿").text == "", "unexpected-reconnect-draft")
    return {"sessionId": spec["sessionId"], "workspaceId": spec["workspaceId"], "cwd": spec["cwd"],
            "nativeSessionRow": True, "prompt": spec["prompt"], "promptVisible": True,
            "foreignHistoryAbsent": True}


def card_bounds(nodes, heading, controls):
    draft = one(nodes, "消息草稿")
    if draft is None:
        return False
    left = heading.rect[0]
    right = draft.rect[0] + draft.rect[2]
    return all(node.visible and node.rect[1] >= heading.rect[1]
               and node.rect[1] + node.rect[3] <= draft.rect[1]
               and left <= node.rect[0] + node.rect[2] // 2 <= right for node in controls)


def approval_ui(window, spec, other):
    evidence = history_ui(window, spec, other)

    def pending_card():
        nodes = window.nodes()
        heading, tool = one(nodes, "需要你的许可"), one(nodes, "工具：read")
        controls = [one(nodes, name) for name in APPROVAL_BUTTONS]
        reasons = [node for node in nodes if spec["cwd"] in (node.text or node.name)
                   and "note.txt" in (node.text or node.name)]
        if heading is None or tool is None or not reasons or any(node is None for node in controls):
            return None
        reasons = [node for node in reasons if tool.rect[1] + tool.rect[3] <= node.rect[1]
                   and node.rect[1] + node.rect[3] <= min(control.rect[1] for control in controls)]
        if not reasons:
            return None
        require(not any(node.name in QUESTION_BUTTONS for node in nodes), "question-on-approval-session")
        return controls if all(node.enabled for node in controls) and card_bounds(
            nodes, heading, [tool, *reasons, *controls]) else None

    controls = wait_for("owned-original-read-card-not-visible", pending_card, 24)
    owned_row(window, spec, selected=True)
    evidence.update(approval="pending", tool="read", reasonContainsWorkspaceAndFile=True,
                    decisionButton="拒绝", actionable=True)
    return evidence, controls[1]


def question_ui(window, spec, other, *, selected=False):
    evidence = history_ui(window, spec, other)

    def pending_card():
        nodes = window.nodes()
        heading, submit = one(nodes, "需要你的回答"), one(nodes, "提交回答")
        question = [node for node in nodes if node.name == spec["question"] and not node.states & EDITABLE]
        custom = [node for node in nodes if node.name == spec["question"] and node.states & EDITABLE]
        options = sorted(window.nodes(role="radio button"), key=lambda node: node.rect[1])
        if heading is None or submit is None or len(question) != 1 or len(options) != 2:
            return None
        require([node.name for node in options] == [DEFAULT_CHOICE, spec["choice"]],
                "original-question-options-changed")
        require(not any(node.name == "作为新回合发送回答" or re.fullmatch(r"剩余 \d+ 秒", node.name)
                        for node in nodes), "question-is-not-original-untimed-request")
        require(len(custom) == 1 and custom[0].text == "", "question-has-unrequested-custom-answer")
        if [bool(node.states & CHECKED) for node in options] != [False, selected]:
            return None
        if not all(node.enabled for node in options) or submit.enabled != selected:
            return None
        return (options[1], submit) if card_bounds(nodes, heading, [question[0], *options, submit]) else None

    controls = wait_for("original-unanswered-question-not-visible", pending_card, 24)
    owned_row(window, spec, selected=True)
    evidence.update(question=spec["question"], originalUntimedQuestion=True,
                    options=[{"label": DEFAULT_CHOICE, "checked": False},
                             {"label": spec["choice"], "checked": selected}], submitEnabled=selected)
    return evidence, controls


def terminal_ui(window, spec, other):
    evidence = history_ui(window, spec, other)

    def terminal_history():
        nodes = window.nodes()
        if not contains(nodes, spec["finalText"]):
            return None
        if any(node.enabled and node.name in (*APPROVAL_BUTTONS, *QUESTION_BUTTONS) for node in nodes):
            return None
        if any(node.enabled for node in window.nodes(role="radio button")):
            return None
        return {"finalText": spec["finalText"], "terminalReplyVisible": True,
                "actionableOldRequest": False,
                "resolvedDenialCardVisible": any(node.name == "已拒绝，未执行此操作" for node in nodes)}

    # A cold snapshot need not recreate an already resolved, in-memory approval card.
    evidence.update(wait_for("terminal-history-or-disabled-request-not-visible", terminal_history, 24))
    owned_row(window, spec, selected=True)
    return evidence


def isolated_case():
    os.umask(0o077)
    output, work = Path("/tmp/artifacts"), Path("/tmp/work")
    report = {"case": "installed-cold-reconnect", "status": "failed", "stage": "isolation",
              "physicalInputs": 0, "stages": [], "desktopProcesses": [],
              "cleanup": {"desktopExits": [], "controllerExits": []}}
    host, windows, processes = None, [], []
    code = 1
    try:
        own = {name: os.readlink("/proc/self/ns/" + name) for name in ("net", "mnt", "pid")}
        require(all(own[name] != os.environ["CHAT_OUTER_" + name.upper()] for name in own)
                and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
                "private-namespaces-required")
        require({name for _, name in socket.if_nameindex()} == {"lo"}, "network-not-loopback-only")
        require("VERSION_CODENAME=trixie" in Path("/etc/os-release").read_text(), "trixie-sysroot-required")
        require(command(os.environ["CHAT_HOST_NODE"], "--version").stdout.strip() == b"v24.12.0",
                "node-24-12-required")
        report["isolation"] = {"privatePidMountNetwork": True, "loopbackOnly": True,
                               "privateDisplayAndBus": False, "privateHomes": True}
        sys.path.insert(0, "/tmp/product/gxde-aios-desktop/tests")
        from attachments.desktop import _private_environment
        from attachments.verify import boot_display
        with ExitStack() as display:
            boot_display(display, work, isolated_socket_dir=True, screen_size=(1600, 1200))
            _private_environment(work)
            report["isolation"]["privateDisplayAndBus"] = True
            try:
                report["stage"] = "single-host-start"
                home = work / "cold-host-home"
                home.mkdir(mode=0o700)
                host = Native(home)
                specs = host.start()["cases"]
                a, b = specs["a"], specs["b"]
                # Only the explicit synthetic contract is ever copied into evidence, never readiness/launchUrl.
                report["cases"] = {lane: {key: spec[key] for key in sorted(SPEC_FIELDS)}
                                   for lane, spec in specs.items()}

                def record(stage, row, visible=None, samples=None):
                    report["stage"] = stage
                    entry = {"stage": stage, "native": row}
                    if visible is not None:
                        entry["visible"] = visible
                    if samples is not None:
                        entry["quietSamples"] = samples
                    report["stages"].append(entry)

                def quiet(before, stage, visible=None):
                    report["stage"] = stage
                    deadline, samples = time.monotonic() + 1.2, 0
                    while True:
                        row = host.ask("observe")
                        samples += 1
                        require(row == before, "readonly-transition-mutated-native-history")
                        if samples >= 3 and time.monotonic() >= deadline:
                            record(stage, row, visible, samples)
                            return row
                        time.sleep(0.15)

                def transition(lane, state, before, replies):
                    other = "b" if lane == "a" else "a"
                    expected_wire = {"prompts": 1 if lane == "a" and state == "pending" else 2,
                                     "replies": replies}

                    def reached():
                        row = host.ask("observe")
                        require(row["cases"][other] == before["cases"][other],
                                "other-session-native-history-mutated")
                        require(all(row["wire"][key] <= value for key, value in expected_wire.items()),
                                "unexpected-prompt-or-reply-post")
                        case = row["cases"][lane]
                        if not (case["completed"] if state == "terminal" else case["pending"] is not None):
                            return None
                        assert_case(case, specs[lane], lane, state)
                        require(row["wire"] == expected_wire, "native-wire-count-mismatch")
                        require(case["cursor"] > before["cases"][lane]["cursor"]
                                and case["historyHash"] != before["cases"][lane]["historyHash"],
                                "native-transition-not-recorded")
                        return row

                    return wait_for("native-request-transition-not-observed", reached, 24)

                def new_window(name):
                    home = work / name
                    home.mkdir(mode=0o700)
                    require(not any(home.iterdir()), "desktop-home-not-fresh")
                    window = Window(home, report)
                    windows.append(window)
                    return window

                def start_window(window, role):
                    report["stage"] = role + "-qt-start"
                    window.start()
                    require(all(window.process.pid != process.pid for process in processes),
                            "cold-reconnect-reused-qt-pid")
                    processes.append(window.process)
                    report["desktopProcesses"].append({"role": role, "pid": window.identity[0],
                        "startTicks": window.identity[1], "profile": "peer" if role == "peer" else "original",
                        "argv": ["--chat"]})
                    report["desktop"]["coldProfile"] = role != "cold"
                    window.login(host.ready["launchUrl"])

                def exit_window(window, role):
                    report["stage"] = role + "-normal-qt-exit"
                    exit_code = window.quit()
                    report["cleanup"]["desktopExits"].append(exit_code)
                    report["cleanup"]["desktopExit"] = exit_code

                initial = host.ask("observe")
                for lane in specs:
                    assert_case(initial["cases"][lane], specs[lane], lane, "fresh")
                require(initial["wire"] == {"prompts": 0, "replies": 0}, "host-started-with-client-writes")
                original = new_window("cold-original-home")
                start_window(original, "first")
                report["runtime"] = runtime_witness(original)
                quiet(initial, "first-connected-without-writes")

                pending = initial
                visible = {}
                for lane, spec, other in (("a", a, b), ("b", b, a)):
                    report["stage"] = "first-send-" + lane
                    choose(original, spec)
                    original.type("消息草稿", spec["prompt"])
                    original.click("发送")
                    pending = transition(lane, "pending", pending, 0)
                    visible[lane] = (approval_ui(original, spec, other) if lane == "a"
                                     else question_ui(original, spec, other))[0]
                    quiet(pending, "first-" + lane + "-pending", visible[lane])
                for lane in specs:
                    assert_case(pending["cases"][lane], specs[lane], lane, "pending")
                quiet(pending, "first-both-original-requests-pending", visible)
                exit_window(original, "first")
                quiet(pending, "first-exited-both-still-pending")

                peer = new_window("cold-peer-home")
                require(peer.home != original.home, "peer-profile-not-independent")
                start_window(peer, "peer")
                report["stage"] = "peer-inspect-original-question"
                choose(peer, b)
                question, _ = question_ui(peer, b, a)
                quiet(pending, "peer-question-untouched", question)
                report["stage"] = "peer-locate-original-approval"
                choose(peer, a)
                approval, _ = approval_ui(peer, a, b)
                quiet(pending, "peer-original-approval-before-deny", approval)
                report["stage"] = "peer-physical-deny"
                _, deny = approval_ui(peer, a, b)
                physical_click(peer, deny)
                denied = transition("a", "terminal", pending, 1)
                quiet(denied, "peer-denied-a", terminal_ui(peer, a, b))
                report["stage"] = "peer-leave-b-unanswered"
                choose(peer, b)
                question, _ = question_ui(peer, b, a)
                quiet(denied, "peer-b-still-original-and-unanswered", question)
                exit_window(peer, "peer")
                quiet(denied, "peer-exited-without-answering-b")

                # Reuse the first Window and its profile, not its process or an in-memory session object.
                start_window(original, "cold")
                quiet(denied, "cold-connected-without-replay")
                report["stage"] = "cold-read-terminal-a"
                choose(original, a)
                quiet(denied, "cold-a-terminal-no-live-approval", terminal_ui(original, a, b))
                report["stage"] = "cold-read-original-b"
                choose(original, b)
                question, _ = question_ui(original, b, a)
                quiet(denied, "cold-b-original-question-unanswered", question)
                report["stage"] = "cold-explicit-option-selection"
                _, controls = question_ui(original, b, a)
                physical_click(original, controls[0])
                question, _ = question_ui(original, b, a, selected=True)
                quiet(denied, "cold-choice-selected-not-submitted", question)
                report["stage"] = "cold-explicit-answer-submit"
                _, controls = question_ui(original, b, a, selected=True)
                physical_click(original, controls[1])
                final = transition("b", "terminal", denied, 2)
                final_question = terminal_ui(original, b, a)
                report["stage"] = "cold-revisit-terminal-a"
                choose(original, a)
                final_approval = terminal_ui(original, a, b)
                quiet(final, "both-terminal-without-replay", {"a": final_approval, "b": final_question})
                exit_window(original, "cold")
                quiet(final, "all-three-qt-processes-exited")
                report["stage"] = "single-host-normal-exit"
                row, exit_code = host.quit()
                report["cleanup"]["controllerExits"].append(exit_code)
                require(row == final, "host-quit-mutated-native-history")
                record("single-host-exited", row)
            finally:
                # Forced cleanup is diagnostic only; it can never satisfy the three normal-exit contract.
                for window in windows:
                    if window.process is not None and window.process not in processes:
                        processes.append(window.process)
                    if window.process is not None and window.process.poll() is None:
                        report["cleanup"].setdefault("forcedDesktopPids", []).append(window.process.pid)
                        stop(window.process)
                    for accessibility in (window.a11y, window.settings_a11y):
                        try:
                            accessibility.close()
                        except Exception:
                            report["cleanup"].setdefault("errors", []).append("accessibility-close-failed")
                report["cleanup"]["desktopRawExits"] = [process.poll() for process in processes]
                if host is not None:
                    if host.process.poll() is None and host.ready is not None:
                        try:
                            _, exit_code = host.quit()
                            report["cleanup"]["controllerExits"].append(exit_code)
                        except Exception:
                            report["cleanup"].setdefault("errors", []).append("controller-clean-quit-failed")
                    if host.process.poll() is None:
                        report["cleanup"]["forcedController"] = True
                    report["cleanup"]["controllerRawExits"] = [stop(host.process)]
                    if host.ready is not None:
                        host.ready["launchUrl"] = ""
        require(report["cleanup"]["desktopExits"] == [0, 0, 0]
                and report["cleanup"]["desktopRawExits"] == [0, 0, 0]
                and report["cleanup"]["controllerExits"] == [0]
                and report["cleanup"]["controllerRawExits"] == [0]
                and not report["cleanup"].get("errors")
                and not report["cleanup"].get("forcedDesktopPids")
                and not report["cleanup"].get("forcedController"), "cold-reconnect-cleanup-incomplete")
        report.update(status="passed", stage="complete")
        code = 0
    except BaseException as error:
        report["status"] = "failed"
        report["error"] = {"type": type(error).__name__,
                           "code": str(error) if isinstance(error, Failure) else "private-stage-failed"}
    report["exit"] = code
    write_result(output, report)
    return code


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] != ["--inside"]:
        print("installed-cold-reconnect: private --inside invocation required", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(isolated_case())
