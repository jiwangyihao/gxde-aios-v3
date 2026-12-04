#!/usr/bin/env python3
"""Stock F124 two-client/two-generation witness, launched by run-isolated.sh.

Only Qt sends ordering writes. The host pipe permits observe/quit; AT-SPI and
native file/feed observations are read-only. All artifacts stay in F124_RUN.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import stat
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import parse_qsl, urlsplit


HERE = Path(__file__).resolve().parent
SOURCE_ROOT = HERE.parents[2]
METHOD = "workspace/insertSessionBefore"
NODE = Path("/mnt/deps/node_modules/node/bin/node")
PHASES = ("initial-two-clients", "success-before", "success-append",
          "escape-valid-destination-zero-writes", "outside-release-zero-writes",
          "no-op-zero-writes", "below-threshold-zero-writes", "cold-passive-zero-writes")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def clock():
    return {"wallNs": time.time_ns(), "monotonicNs": time.monotonic_ns()}


def expected_move(order, source, before=None):
    result = [sid for sid in order if sid != source]
    result.insert(result.index(before) if before is not None else len(result), source)
    return result


class JsonProcess:
    """A bounded private JSON-line channel; waits retain actual child exit codes."""

    def __init__(self, runner, name, argv, env):
        self.runner, self.name = runner, name
        self.stderr_path = runner.state / (name + ".stderr")
        self.stderr = self.stderr_path.open("wb")
        self.buffer = bytearray()
        self.child = sp.Popen([str(arg) for arg in argv], cwd=runner.state, env=env,
                              stdin=sp.PIPE, stdout=sp.PIPE, stderr=self.stderr,
                              bufsize=0, start_new_session=True)
        self.record = {"name": name, "pid": self.child.pid, "argv": [str(arg) for arg in argv],
                       "started": clock(), "returncode": None}
        runner.result["processes"].append(self.record)
        runner.channels.append(self)

    def read(self, timeout=30):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([self.child.stdout], [], [], max(0, remaining))[0],
                    self.name + " timed out on its JSON-line channel")
            chunk = os.read(self.child.stdout.fileno(), 65536)
            require(bool(chunk), self.name + " closed its channel before the expected reply")
            self.buffer.extend(chunk)
            require(len(self.buffer) <= 4 * 1024 * 1024, self.name + " exceeded the JSON-line size bound")
        line, _, rest = self.buffer.partition(b"\n")
        self.buffer = bytearray(rest)
        value = json.loads(line)
        require(isinstance(value, dict), self.name + " returned a non-object JSON line")
        return value

    def ask(self, request, timeout=30):
        require(self.child.poll() is None, self.name + " exited before its request")
        self.child.stdin.write((json.dumps(request, ensure_ascii=False) + "\n").encode())
        self.child.stdin.flush()
        return self.read(timeout)

    def wait(self, timeout=20):
        code = self.child.wait(timeout=timeout)
        self.record["returncode"] = code
        self.record.setdefault("exited", clock())
        self.stderr.flush()
        return code

    def finish(self):
        if self.child.poll() is None:
            # EOF allows normal actor cleanup before any failure-only signal.
            self.child.stdin.close()
            try:
                self.wait(16)
                self.record["cleanup"] = "stdin-eof"
            except sp.TimeoutExpired:
                os.killpg(self.child.pid, signal.SIGTERM)
                self.record["cleanup"] = "forced-group-terminate"
                try:
                    self.wait(5)
                except sp.TimeoutExpired:
                    os.killpg(self.child.pid, signal.SIGKILL)
                    self.record["cleanup"] = "forced-group-kill"
                    self.wait(5)
        else:
            self.wait()
        self.stderr.close()
        (self.runner.run_dir / (self.name + ".stderr.log")).write_text(
            self.runner.scrub(self.stderr_path.read_text(errors="replace")), encoding="utf-8")
        for stream in (self.child.stdin, self.child.stdout):
            if not stream.closed:
                stream.close()


class Host:
    def __init__(self, runner, generation):
        self.runner, self.generation = runner, generation
        env = runner.environment()
        env["F124_STATE"] = str(runner.host_state)
        self.channel = JsonProcess(runner, "host-g" + str(generation),
                                   [NODE, HERE / "host.mjs", generation], env)
        startup = self.channel.read(40)
        require(startup.get("ready") is True, "Host did not report native readiness")
        require(startup.get("pid") == self.channel.child.pid, "Readiness is not from the original node PID")
        ids, titles = startup.get("ids"), startup.get("titles")
        require(isinstance(ids, dict) and set(ids) == {"A", "B", "C", "D"}, "Host IDs are not the complete fixture")
        require(isinstance(titles, dict) and set(titles) == set(ids), "Host titles do not match the complete fixture")
        require(all(isinstance(value, str) and value for value in (*ids.values(), *titles.values())),
                "Host IDs/titles must be nonempty strings")
        require(len(set(ids.values())) == len(ids) and len(set(titles.values())) == len(titles),
                "Host reused a stable session ID or a selection-witness title")
        require(isinstance(startup.get("workspaceId"), str) and startup["workspaceId"], "Host omitted stable workspace")
        url = startup.get("url")
        require(isinstance(url, str), "Host omitted its authenticated ephemeral launch URL")
        parts = urlsplit(url)
        require(parts.scheme == "http" and parts.hostname == "127.0.0.1" and parts.port
                and parts.username is None and parts.password is None and parts.query,
                "Host launch URL must be authenticated private loopback HTTP")
        runner.secrets.update({url, *(value for _, value in parse_qsl(parts.query) if value)})
        self.fixture = startup  # Authentication-bearing startup stays in private memory.
        self.origin = parts.scheme + "://" + parts.netloc
        self.closed = False
        runner.result["hosts"].append({"generation": generation, "pid": startup["pid"],
                                      "origin": self.origin, "workspaceId": startup["workspaceId"],
                                      "ids": ids, "titles": titles, "ready": clock()})

    def observe(self, phase):
        requested = clock()
        value = self.channel.ask({"op": "observe", "phase": phase})
        require("order" in value and "writes" in value, "Host observation omitted authority or wire writes")
        self.runner.result["observations"].append({"generation": self.generation, "phase": phase,
                                                  "requested": requested, "received": clock(), "value": value})
        return value

    def quit(self):
        reply = self.channel.ask({"op": "quit"}, 20)
        require(reply.get("bye") is True, "Host did not acknowledge its normal quit")
        code = self.channel.wait(20)
        self.closed = True
        record = {"name": "host", "generation": self.generation, "pid": self.channel.child.pid,
                  "returncode": code, "reply": reply, "exited": clock(), "method": "host JSON quit"}
        self.runner.result["normalExits"].append(record)
        require(code == 0, "Host failed during normal quit")
        return record


class Client:
    def __init__(self, runner, host, label, generation):
        self.runner, self.label, self.generation = runner, label, generation
        self.closed = False
        state = runner.state / (label + "-g" + str(generation))
        evidence = runner.run_dir / (label + "-g" + str(generation))
        state.mkdir(mode=0o700)
        evidence.mkdir(mode=0o700)
        env = runner.environment()
        profile = runner.profiles[label]
        env.update({key: str(profile / child) for key, child in runner.profile_names.items()})
        env.update(M9_TEST_HOME=env["HOME"], USERPROFILE=env["HOME"],
                   F124_ACTOR_STATE=str(state), F124_ACTOR_EVIDENCE=str(evidence))
        argv = ["xvfb-run", "-a", "-s", "-screen 0 1440x1000x24 -dpi 96 -nolisten tcp -noreset",
                "dbus-run-session", "--", sys.executable, "-B", HERE / "actor.py", label, generation]
        self.channel = JsonProcess(runner, label + "-g" + str(generation), argv, env)
        runner.clients.append(self)
        self.started = self.ask("start", fixture=host.fixture, timeout=45)
        self.pid = self.started["desktop"]["pid"]
        runner.result["clients"].append({"client": label, "generation": generation, **self.started})
        require(self.started["snapshot"]["inputCount"] == 0, "Startup performed application input")
        desktop = self.started["desktop"]
        require(Path(desktop["exe"]) == runner.app
                and desktop["device"] == runner.binary["device"] and desktop["inode"] == runner.binary["inode"],
                "Client is not the supplied actual ELF")

    def ask(self, op, timeout=30, **arguments):
        result = self.channel.ask({"op": op, **arguments}, timeout)
        require(result.get("ok") is True, self.label + " actor failed: " + str(result.get("error", "no error detail")))
        return result["value"]

    def snapshot(self, phase, order):
        return self.ask("snapshot", phase=phase, expectedOrder=order)

    def begin(self, source, before, phase, order):
        arguments = {"sessionId": source, "phase": phase, "observedOrder": order}
        if before is not None:
            arguments["beforeSessionId"] = before
        return self.ask("begin", **arguments)

    def release(self, phase, mode="drop"):
        return self.ask("release", phase=phase, mode=mode)

    def close(self):
        record = self.ask("close", timeout=25)
        wrapper_code = self.channel.wait(20)
        self.closed = True
        record.update(client=self.label, generation=self.generation, wrapperReturncode=wrapper_code)
        self.runner.result["normalExits"].append(record)
        require(record["returncode"] == 0 and wrapper_code == 0, "Qt/actor did not complete normal WM close")
        return record


class Driver:
    profile_names = {"HOME": "home", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
                     "XDG_CACHE_HOME": "cache", "XDG_STATE_HOME": "state", "XDG_RUNTIME_DIR": "runtime"}

    def __init__(self):
        self.run_dir = Path(os.environ["F124_RUN"])
        require(self.run_dir.is_absolute() and self.run_dir.is_relative_to(Path("/mnt/evidence"))
                and self.run_dir != Path("/mnt/evidence"), "F124_RUN must be a unique private evidence directory")
        self.run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not (self.run_dir / "result.json").exists(), "Do not reuse evidence from another run")
        self.state = Path(os.environ["F124_STATE"])
        self.host_state = self.state / "native-host"
        self.channels, self.clients, self.hosts, self.secrets, self.profiles = [], [], [], set(), {}
        self.result = {"status": "running", "started": clock(), "phaseNames": list(PHASES), "phases": {},
                       "hosts": [], "clients": [], "processes": [], "observations": [],
                       "wireAssertions": [], "normalExits": [], "errors": []}

    def scrub(self, value):
        if isinstance(value, str):
            for secret in sorted(self.secrets, key=len, reverse=True):
                value = value.replace(secret, "<redacted>")
            value = re.sub(r"dsh-auth-[^\s\"'<>]+", "<redacted-cookie>", value)
            return re.sub(r"(?i)(token|authorization|cookie)([=:\s]+)[^\s\"'&]+", r"\1\2<redacted>", value)
        if isinstance(value, dict):
            return {key: ("<redacted>" if key.lower() in ("url", "launchurl", "authorization", "cookie", "set-cookie", "token")
                          else self.scrub(item)) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.scrub(item) for item in value]
        return value

    def save(self):
        (self.run_dir / "result.json").write_text(
            json.dumps(self.scrub(self.result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def phase(self, name, **evidence):
        record = {"name": name, "status": "awaiting-normal-exits", "observed": clock(), **evidence}
        self.result["phases"][name] = record
        self.save_phase(record)
        self.save()

    def save_phase(self, record):
        (self.run_dir / (record["name"] + ".json")).write_text(
            json.dumps(self.scrub(record), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def environment(self):
        env = dict(os.environ)
        for key in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS",
                    "GXDE_DSH_LAUNCH_URL", "SESSION_MANAGER", "XAUTHORITY"):
            env.pop(key, None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def preflight(self):
        for key, expected in {"M9_LANE": "/mnt", "M9_TEST_HOME": "/mnt/profile/home", "HOME": "/mnt/profile/home",
                              "DSH_HOME": "/mnt/profile/dsh", "F124_SOURCE_ROOT": str(SOURCE_ROOT),
                              "F124_MODULES": "/mnt/deps/node_modules"}.items():
            require(os.environ.get(key) == expected, key + " is outside the dedicated launcher contract")
        require(self.state.is_absolute() and self.state.is_relative_to(Path("/mnt/profile"))
                and self.state != Path("/mnt/profile"), "F124_STATE must be private profile state")
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(self.state.resolve().is_relative_to(Path("/mnt/profile")), "State follows a symlink outside profile")
        require(self.run_dir.resolve().is_relative_to(Path("/mnt/evidence")), "Evidence escaped its private mount")
        self.host_state.mkdir(mode=0o700)
        require(stat.S_IMODE(self.host_state.stat().st_mode) == 0o700, "Native host state is not private")
        for name in ("ip", "xvfb-run", "dbus-run-session", "Xvfb", "xauth", "openbox", "xdotool", "xprop", "dbus-daemon"):
            require(shutil.which(name), "Missing staged offline dependency: " + name)
        require(NODE.is_file() and os.access(NODE, os.X_OK), "Missing pinned offline node executable")
        require((HERE / "host.mjs").is_file() and (HERE / "actor.py").is_file(), "Missing F124 host/actor")
        app = Path(os.environ["F124_DESKTOP"])
        require(app.is_absolute() and app.is_file() and os.access(app, os.X_OK), "F124_DESKTOP must be an absolute executable")
        self.app = app.resolve(strict=True)
        digest = hashlib.sha256()
        with self.app.open("rb") as stream:
            require(stream.read(4) == b"\x7fELF", "F124_DESKTOP is not the actual compiled ELF")
            stream.seek(0)
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        info = self.app.stat()
        self.binary = {"path": str(self.app), "sha256": digest.hexdigest(), "device": info.st_dev,
                       "inode": info.st_ino, "size": info.st_size, "mtimeNs": info.st_mtime_ns}
        links = json.loads(sp.check_output(["ip", "-j", "link", "show"], text=True, timeout=4))
        require({link["ifname"] for link in links} == {"lo"} and "UP" in links[0]["flags"],
                "Private network namespace must contain only an up loopback")
        namespaces = {name: os.readlink("/proc/self/ns/" + name) for name in ("net", "mnt", "pid")}
        for name in namespaces:
            require(namespaces[name] != os.environ["F124_OUTER_" + name.upper()], "Launcher did not isolate " + name)
        self.result["lane"] = {"binary": self.binary, "driverPid": os.getpid(), "namespaces": namespaces,
                               "networkInterfaces": ["lo"], "sourceRoot": str(SOURCE_ROOT),
                               "home": os.environ["HOME"], "dshHome": os.environ["DSH_HOME"],
                               "state": str(self.state), "hostState": str(self.host_state), "evidence": str(self.run_dir)}
        for label in ("left", "right"):
            profile = self.state / ("profile-" + label)
            profile.mkdir(mode=0o700)
            for child in self.profile_names.values():
                (profile / child).mkdir(mode=0o700)
            self.profiles[label] = profile
        self.result["virginProfiles"] = {label: str(path) for label, path in self.profiles.items()}
        self.save()

    def start_host(self, generation):
        host = Host(self, generation)
        self.hosts.append(host)
        return host

    @staticmethod
    def assert_state(observation, fixture, order, writes):
        ids = set(fixture["ids"].values())
        require(observation.get("workspaceId") == fixture["workspaceId"], "Observation changed workspace identity")
        require(observation.get("order") == order and len(order) == len(ids) and set(order) == ids,
                "Native authority differs from the complete expected order")
        listed = observation.get("sessionIds")
        require(isinstance(listed, list) and len(listed) == len(ids) and set(listed) == ids,
                "Independent session/list lost, duplicated, or added a stable ID")
        for name in ("native", "feed", "disk"):
            view = observation.get(name)
            require(isinstance(view, dict) and view.get("order") == order and view.get("sessionIds") == order,
                    name + " does not contain the exact native workspace order")
        require(isinstance(observation.get("writes"), list) and len(observation["writes"]) == writes,
                "Unexpected desktop ordering RPC count")
        require(observation.get("unexpectedMutations") == [], "A non-ordering native mutation occurred")
        digest = observation["disk"].get("sha256")
        require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest), "Missing durable file SHA-256")
        require(isinstance(observation["disk"].get("path"), str) and observation["disk"]["path"],
                "Missing original durable file identity")

    @staticmethod
    def witness(observation):
        result = {key: observation[key] for key in
                  ("workspaceId", "order", "sessionIds", "writes", "workspaceDomainSequence",
                   "unexpectedMutations", "liveSessionIdsBefore", "liveSessionIdsAfter")}
        # Reads can checkpoint session projections, independently of workspace ordering.
        # Keep the raw counter in the observations; every other domain must still be unchanged.
        result["otherDomainChanges"] = {k: v for k, v in observation["otherDomainChanges"].items()
                                        if k != "session_projcache"}
        for key in ("workspaceDomainChangeCount", "sessionEventCount", "seedCount", "feedSequence"):
            require(type(observation.get(key)) is int and observation[key] >= 0, "Missing real native counter: " + key)
            result[key] = observation[key]
        result["disk"] = {key: observation["disk"][key] for key in ("path", "sha256", "order", "sessionIds")}
        result["feedOrder"] = observation["feed"]["order"]
        result["nativeOrder"] = observation["native"]["order"]
        return result

    def unchanged(self, before, after):
        require(self.witness(before) == self.witness(after),
                "Read-only/cancel phase changed native order, bytes, stream/events, activation, or RPCs")

    def quiet(self, host, phase, baseline, order, writes):
        # A bounded real event-loop interval catches delayed release RPCs and retries.
        started = time.monotonic()
        while True:
            observed = host.observe(phase)
            self.assert_state(observed, host.fixture, order, writes)
            self.unchanged(baseline, observed)
            if time.monotonic() - started >= 0.65:
                return observed
            time.sleep(0.10)

    def successful_write(self, host, phase, order, count):
        deadline = time.monotonic() + 15
        stable, stable_since = None, None
        while True:
            observed = host.observe(phase)
            require(len(observed["writes"]) <= count, "One physical gesture produced additional ordering RPCs")
            complete = len(observed["writes"]) == count and observed["writes"][-1].get("response") is not None
            if complete:
                require(observed["writes"][-1].get("ok") is True,
                        "Native ordering RPC was refused; it will not be retried: " + str(observed["writes"][-1]["response"]))
            views = [observed, *(observed.get(name, {}) for name in ("native", "feed", "disk"))]
            if complete and all(view.get("order") == order for view in views):
                self.assert_state(observed, host.fixture, order, count)
                current = self.witness(observed)
                if stable != current:
                    stable, stable_since = current, time.monotonic()
                elif time.monotonic() - stable_since >= 0.65:
                    return observed
            else:
                stable, stable_since = None, None
            require(time.monotonic() < deadline, "Native reply, order, durable bytes, and feed did not settle")
            time.sleep(0.10)

    def assert_write(self, write, request):
        rpc_id = write.get("rpcId")
        require(isinstance(rpc_id, str) and rpc_id, "Ordering attempt has no original RPC ID")
        require(write.get("method") == METHOD and write.get("request") == request,
                "Native reorder request is not exactly workspaceId/sessionId/optional beforeSessionId")
        body = {"type": "client-request", "method": METHOD, "rpcId": rpc_id,
                "payload": {"args": {"request": request}}}
        require(write.get("body") == body, "Original native request envelope differs from stock signature")
        response = write.get("response")
        require(isinstance(response, dict) and response.get("type") == "server-response",
                "Ordering evidence omitted the original native reply")
        require(write.get("responseRpcId") == rpc_id and response.get("rpcId") == rpc_id,
                "Native response is not correlated with its original request")
        require(write.get("authenticated") is True and write.get("http") == 200,
                "Ordering request did not use authenticated native HTTP RPC")
        require(isinstance(response.get("result"), dict) and response["result"].get("ok") is True
                and write.get("ok") is True and write.get("code") in (None, ""),
                "Original native response is not a success")
        require(all(item["rpcId"] != rpc_id for item in self.result["wireAssertions"]), "Ordering attempts reused an RPC ID")
        require(self.scrub(body) == body and self.scrub(response) == response, "Wire evidence contains authentication material")
        self.result["wireAssertions"].append({"rpcId": rpc_id, "expectedRequest": request,
                                              "originalBody": body, "originalReply": response, "checked": clock()})

    @staticmethod
    def independent(left, right):
        require(left.pid != right.pid, "Clients share a Qt PID")
        for field in ("display", "sessionBus", "accessibilityBus", "windowManager"):
            a, b = left.started[field], right.started[field]
            if field == "display":
                require(a["name"] != b["name"], "Clients share an X display")
                a, b = a["server"], b["server"]
            require(a["pid"] != b["pid"], "Clients share their " + field)
            if field == "windowManager":
                require((a["exe"], a["device"], a["inode"]) == (b["exe"], b["device"], b["inode"]),
                        "Clients did not use the same real window-manager executable")
        for key in Driver.profile_names:
            require(left.started["profile"][key] != right.started["profile"][key], "Clients share " + key)

    @staticmethod
    def selections(before, after):
        require(len(before) == len(after), "Selection witness lost a client")
        for old, new in zip(before, after):
            require(old["pid"] == new["pid"] and old["selection"] == new["selection"],
                    "Physical ordering/cancellation changed the current session selection")

    def windows(self, clients, phase, order):
        return [client.snapshot(phase, order) for client in clients]

    def move(self, host, clients, actor, source, before, phase, baseline):
        order = baseline["order"]
        target = expected_move(order, source, before)
        require(target != order, "Successful gesture must change native order")
        windows_before = self.windows(clients, phase + "-before", order)
        press = actor.begin(source, before, phase, order)
        held = host.observe(phase + "-button-held")
        self.assert_state(held, host.fixture, order, len(baseline["writes"]))
        self.unchanged(baseline, held)
        held_window = actor.snapshot(phase + "-button-held", order)
        require(held_window["pointerHeld"] is True, "Native pre-release observation was not made while held")
        release = actor.release(phase)
        count = len(baseline["writes"]) + 1
        written = self.successful_write(host, phase + "-native-success", target, count)
        require(written["writes"][:-1] == baseline["writes"], "Earlier native request/reply evidence changed")
        request = {"workspaceId": host.fixture["workspaceId"], "sessionId": source}
        if before is not None:
            request["beforeSessionId"] = before
        self.assert_write(written["writes"][-1], request)
        reply_workspace = written["writes"][-1]["response"]["result"].get("value", {}).get("workspace")
        require(isinstance(reply_workspace, dict)
                and reply_workspace.get("workspaceId") == host.fixture["workspaceId"]
                and reply_workspace.get("sessionIds") == target,
                "Native success reply did not contain the requested workspace order")
        require(written["disk"]["path"] == baseline["disk"]["path"]
                and written["disk"]["sha256"] != baseline["disk"]["sha256"],
                "Successful order did not change the original durable file bytes")
        require(written["workspaceDomainChangeCount"] > baseline["workspaceDomainChangeCount"],
                "Successful native move did not emit an authoritative workspace event")
        windows_after = self.windows(clients, phase + "-both-converged", target)
        self.selections(windows_before, windows_after)
        settled = self.quiet(host, phase + "-stable", written, target, count)
        self.phase(phase, generation=1, press=press, release=release, heldWindow=held_window,
                   before=baseline, after=settled, windowsBefore=windows_before, windowsAfter=windows_after)
        return settled

    def cancel(self, host, clients, actor, phase, mode, baseline):
        order = baseline["order"]
        source, before = (order[0], order[1]) if mode == "drop" else (order[-1], order[0])
        candidate = expected_move(order, source, before)
        require((candidate == order) == (mode == "drop"), "Cancel target is not a real change, or no-op would move")
        windows_before = self.windows(clients, phase + "-before", order)
        if mode == "tap":
            press = None
            release = actor.ask("tap", sessionId=source, phase=phase, observedOrder=order)
        else:
            press = actor.begin(source, before, phase, order)
            held = host.observe(phase + "-valid-target-button-held")
            self.assert_state(held, host.fixture, order, len(baseline["writes"]))
            self.unchanged(baseline, held)
            require(press["thresholdTravelPixels"] == 48 and press["heldPointer"]["button1Down"] is True,
                    "Cancel gesture did not cross the threshold with Button1 held")
            release = actor.release(phase, mode)
        after = self.quiet(host, phase + "-zero-write-barrier", baseline, order, len(baseline["writes"]))
        windows_after = self.windows(clients, phase + "-unchanged-windows", order)
        self.selections(windows_before, windows_after)
        require(all(not window["pointerHeld"] for window in windows_after), "Cancellation left a button held")
        final = host.observe(phase + "-after-window-reads")
        self.assert_state(final, host.fixture, order, len(baseline["writes"]))
        self.unchanged(after, final)
        self.phase(phase, generation=1, mode=mode, candidateOrder=candidate, press=press, release=release,
                   before=baseline, after=final, windowsBefore=windows_before, windowsAfter=windows_after)
        return final

    def close_generation(self, host, clients, baseline, phases):
        exits = [client.close() for client in clients]
        closed = host.observe("generation-" + str(host.generation) + "-qt-normally-exited")
        self.assert_state(closed, host.fixture, baseline["order"], len(baseline["writes"]))
        self.unchanged(baseline, closed)
        exits.append(host.quit())
        for name in phases:
            self.result["phases"][name]["normalExits"] = exits
            self.result["phases"][name].update(status="pass", completed=clock())
            self.save_phase(self.result["phases"][name])
        self.save()
        return exits

    @staticmethod
    def passive(observation):
        for key in ("workspaceDomainChangeCount", "sessionEventCount", "seedCount"):
            require(type(observation.get(key)) is int and observation[key] == 0,
                    "Cold first read emitted native events or seeded state: " + key)
        for key in ("unexpectedMutations", "workspaceDomainSequence", "liveSessionIdsBefore", "liveSessionIdsAfter", "writes"):
            require(observation.get(key) == [], "Cold first read mutated or activated native state: " + key)

    def run(self):
        self.preflight()
        host = self.start_host(1)
        initial = host.observe("initial-native")
        order = initial["order"]
        self.assert_state(initial, host.fixture, order, 0)
        left, right = [Client(self, host, label, 1) for label in ("left", "right")]
        clients = (left, right)
        self.independent(*clients)
        for client in clients:
            require(client.started["snapshot"]["order"] == order, "First visible order differs from native authority")
        shared = self.quiet(host, "initial-two-clients-passive", initial, order, 0)
        self.phase(PHASES[0], generation=1, before=initial, after=shared,
                   windows=[client.started["snapshot"] for client in clients])

        moved = self.move(host, clients, left, order[-1], order[0], PHASES[1], shared)
        appended = self.move(host, clients, right, moved["order"][1], None, PHASES[2], moved)
        require(appended["order"] != order, "Cold witness must preserve a genuinely changed final order")
        settled = appended
        for actor, phase, mode in ((left, PHASES[3], "escape"), (right, PHASES[4], "outside"),
                                   (left, PHASES[5], "drop"), (right, PHASES[6], "tap")):
            settled = self.cancel(host, clients, actor, phase, mode, settled)
        old_pids = {host.channel.child.pid, left.pid, right.pid}
        first_exits = self.close_generation(host, clients, settled, PHASES[:-1])

        # All original Qt processes and the native host have exited before this new host starts.
        cold_started = clock()
        cold_host = self.start_host(2)
        for key in ("workspaceId", "ids", "titles"):
            require(cold_host.fixture[key] == host.fixture[key], "Cold reopen changed stable " + key)
        cold_before = cold_host.observe("cold-host-before-any-client")
        final_order = settled["order"]
        self.assert_state(cold_before, cold_host.fixture, final_order, 0)
        self.passive(cold_before)
        require(cold_before["disk"]["path"] == settled["disk"]["path"]
                and cold_before["disk"]["sha256"] == settled["disk"]["sha256"],
                "Cold host did not preserve the original durable order bytes")
        cold_clients = [Client(self, cold_host, label, 2) for label in ("left", "right")]
        self.independent(*cold_clients)
        new_pids = {cold_host.channel.child.pid, *(client.pid for client in cold_clients)}
        require(len(new_pids) == 3 and old_pids.isdisjoint(new_pids), "Cold reopen did not replace all original PIDs")
        windows = []
        for previous, client in zip(clients, cold_clients):
            require(client.started["profile"] == previous.started["profile"], "Cold reopen changed the persistent profile")
            first = client.started["snapshot"]
            require(first["order"] == final_order and first["inputCount"] == 0 and not first["pointerHeld"],
                    "Cold first visible order was wrong or required application input")
            passive = client.snapshot("cold-passive-first-read", final_order)
            require(passive["inputCount"] == 0 and passive["pointerActionCount"] == 0,
                    "Cold first read included navigation, pointer actions, or other application input")
            windows.append({"client": client.label, "first": first, "passive": passive})
        cold_after = self.quiet(cold_host, "cold-passive-zero-write-barrier", cold_before, final_order, 0)
        self.passive(cold_after)
        self.phase(PHASES[-1], generation=2, started=cold_started, originalExits=first_exits,
                   oldPids=sorted(old_pids), newPids=sorted(new_pids), before=cold_before, after=cold_after,
                   windows=windows, applicationInputCount=0, orderingWriteCount=0,
                   persistentDiskSha256=cold_after["disk"]["sha256"])
        self.close_generation(cold_host, cold_clients, cold_after, (PHASES[-1],))
        require(set(self.result["phases"]) == set(PHASES), "A required physical/cold phase was not completed")
        self.result["status"] = "pass"

    def finish(self):
        # These are failure cleanup paths, never substitutes for the recorded normal exits.
        for client in self.clients:
            if not client.closed and client.channel.child.poll() is None:
                try:
                    client.close()
                except Exception:
                    self.result["errors"].append(self.scrub(traceback.format_exc()))
        for host in self.hosts:
            if not host.closed and host.channel.child.poll() is None:
                try:
                    host.observe("failure-cleanup")
                    host.quit()
                except Exception:
                    self.result["errors"].append(self.scrub(traceback.format_exc()))
        for channel in reversed(self.channels):
            try:
                channel.finish()
            except Exception:
                self.result["errors"].append(self.scrub(traceback.format_exc()))
        actors = []
        for client in self.clients:
            path = self.run_dir / (client.label + "-g" + str(client.generation)) / "actor.json"
            if path.is_file():
                try:
                    value = json.loads(path.read_text())
                    actors.append({"path": str(path.relative_to(self.run_dir)),
                                   "exits": value.get("exits", []), "errors": value.get("errors", [])})
                    if value.get("errors"):
                        self.result["errors"].append("Actor recorded errors: " + str(path.relative_to(self.run_dir)))
                except Exception:
                    self.result["errors"].append(self.scrub(traceback.format_exc()))
        self.result["actorExits"] = actors
        if self.result["errors"] or self.result["status"] != "pass":
            self.result["status"] = "fail"
        self.result["finished"] = clock()
        self.save()


def main():
    os.umask(0o077)
    runner = Driver()
    try:
        runner.run()
    except Exception:
        runner.result["errors"].append(runner.scrub(traceback.format_exc()))
        runner.result["status"] = "fail"
    finally:
        runner.finish()
    print(json.dumps({"status": runner.result["status"], "result": str(runner.run_dir / "result.json")}), flush=True)
    return 0 if runner.result["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
