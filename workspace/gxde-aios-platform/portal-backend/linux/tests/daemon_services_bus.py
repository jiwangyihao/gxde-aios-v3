#!/usr/bin/env python3
"""Run one daemon-services QtTest case on a monitored, disposable session bus."""

import argparse
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from xml.sax.saxutils import escape


NAMES = {
    "ocr": "com.gxde.Ocr",
    "tts": "com.gxde.daemon.ai.speaker",
    "translate": "com.gxde.daemon.ai.translate",
}
ADVERTISEMENTS = {
    "absence": (),
    "activatable": ("ocr", "tts", "translate"),
    "ownership": ("ocr", "tts"),
    "query_failure": ("tts",),
    "disconnected": (),
}
STOP_BUS = b"GXDE_DAEMON_SERVICES_STOP_PRIVATE_BUS"


class Capture:
    def __init__(self, stream, events=None, ready_token=None):
        self.lines = []
        self.ready = threading.Event()
        self.thread = threading.Thread(
            target=self._read, args=(stream, events, ready_token), daemon=True
        )
        self.thread.start()

    def _read(self, stream, events, ready_token):
        try:
            for line in iter(stream.readline, b""):
                self.lines.append(line)
                if ready_token is not None and ready_token in line:
                    self.ready.set()
                if events is not None:
                    events.put(line)
        finally:
            if events is not None:
                events.put(None)

    def text(self):
        return b"".join(self.lines).decode("utf-8", errors="replace")


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def receive(events, deadline, description):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError(f"Timed out waiting for {description}")
    try:
        return events.get(timeout=remaining)
    except queue.Empty as error:
        raise RuntimeError(f"Timed out waiting for {description}") from error


def audit(capture, root, case):
    errors = []
    get_id_calls = set()
    replies = set()
    members = set()
    calls = 0
    for line in capture.text().splitlines():
        if line.startswith("method call "):
            calls += 1
            destination = re.search(r"\bdestination=(.*?) serial=", line)
            member = re.search(r"\bmember=(\w+)", line)
            sender = re.search(r"\bsender=(\S+)", line)
            serial = re.search(r"\bserial=(\d+)", line)
            if destination is None or member is None or sender is None or serial is None:
                errors.append(f"Unrecognized monitor method-call record: {line}")
                continue
            members.add(member[1])
            if destination[1] != "org.freedesktop.DBus" or member[1] == "StartServiceByName":
                errors.append(f"Discovery sent a service/activation method call: {line}")
            if member[1] == "GetId":
                get_id_calls.add((sender[1], serial[1]))
        elif line.startswith("method return "):
            destination = re.search(r"\bdestination=(\S+)", line)
            reply_serial = re.search(r"\breply_serial=(\d+)", line)
            if destination is not None and reply_serial is not None:
                replies.add((destination[1], reply_serial[1]))

    # A live call/reply pair rules out a silently empty or not-yet-ready monitor.
    if not get_id_calls.intersection(replies):
        errors.append("The monitor did not capture a completed GetId exchange")
    if not {"ListNames", "ListActivatableNames"}.issubset(members):
        errors.append("The monitor did not observe the fixture's registry queries")
    if case == "query_failure" and "error_name=org.freedesktop.DBus.Error.AccessDenied" not in capture.text():
        errors.append("The monitor did not observe the denied activation-list reply")
    for key in NAMES:
        if (root / f"activated-{key}").exists():
            errors.append(f"The {key} service was activated during discovery")
    return calls, errors


def run_case(executable, case, daemon_program, monitor_program):
    with tempfile.TemporaryDirectory(prefix="gxde-daemon-services-", dir="/tmp") as temporary:
        root = Path(temporary)
        for name in ("home", "runtime", "cache", "config", "data", "empty", "tmp", "services"):
            (root / name).mkdir(mode=0o700)
        policy_source = root / "deny-activation.ready"
        policy_target = root / "deny-activation.conf"
        policy_source.write_text(
            '<busconfig><policy context="mandatory">'
            '<deny send_destination="org.freedesktop.DBus" '
            'send_interface="org.freedesktop.DBus" send_member="ListActivatableNames"/>'
            '</policy></busconfig>\n',
            encoding="utf-8",
        )
        config = root / "bus.conf"
        config.write_text(
            '<busconfig>\n'
            '  <type>session</type>\n'
            f'  <listen>unix:path={escape(str(root / "bus"))}</listen>\n'
            '  <auth>EXTERNAL</auth>\n'
            # No standard service directories, system configuration, or session includes.
            f'  <servicedir>{escape(str(root / "services"))}</servicedir>\n'
            '  <policy context="default">\n'
            '    <allow user="*"/>\n'
            '    <allow own="*"/>\n'
            '    <allow send_destination="*" eavesdrop="true"/>\n'
            '    <allow receive_sender="*" eavesdrop="true"/>\n'
            '    <allow eavesdrop="true"/>\n'
            '  </policy>\n'
            f'  <include ignore_missing="yes">{escape(str(policy_target))}</include>\n'
            '  <limit name="service_start_timeout">1000</limit>\n'
            '</busconfig>\n',
            encoding="utf-8",
        )
        for key in ADVERTISEMENTS[case]:
            command = shlex.join(
                [sys.executable, str(Path(__file__).resolve()), "--activation-sentinel",
                 str(root / f"activated-{key}"), NAMES[key]]
            )
            (root / "services" / f"{NAMES[key]}.service").write_text(
                f"[D-BUS Service]\nName={NAMES[key]}\nExec={command}\n", encoding="utf-8"
            )

        # Construct, rather than edit, the environment: no inherited bus, display, or HOME.
        environment = {
            "PATH": os.defpath,
            "HOME": str(root / "home"),
            "TMPDIR": str(root / "tmp"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CONFIG_DIRS": str(root / "empty"),
            "XDG_DATA_DIRS": str(root / "empty"),
            "LANG": "C",
            "LC_ALL": "C",
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={root / 'bus'}",
            "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={root / 'no-system-bus'}",
            "GXDE_DAEMON_TEST_ROOT": str(root),
            "GXDE_DAEMON_TEST_CASE": case,
            "GXDE_DAEMON_TEST_POLICY_SOURCE": str(policy_source),
            "GXDE_DAEMON_TEST_POLICY_TARGET": str(policy_target),
        }
        daemon = monitor = client = None
        daemon_capture = monitor_capture = None
        captures = []
        failures = []
        client_result = None
        stopped_by_client = False
        try:
            daemon_events = queue.Queue()
            daemon = subprocess.Popen(
                [daemon_program, "--nofork", f"--config-file={config}", "--print-address=1"],
                env=environment, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            daemon_capture = Capture(daemon.stdout, events=daemon_events)
            captures.append(daemon_capture)
            deadline = time.monotonic() + 2
            while True:
                line = receive(daemon_events, deadline, "the private bus address")
                if line is None:
                    raise RuntimeError("The private dbus-daemon exited before publishing its address")
                if line.startswith(b"unix:"):
                    address = line.decode("utf-8").strip()
                    break
            expected_address = f"unix:path={root / 'bus'}"
            if address != expected_address and not address.startswith(expected_address + ","):
                raise RuntimeError(f"The daemon published an unexpected address: {address}")
            environment["DBUS_SESSION_BUS_ADDRESS"] = address

            monitor = subprocess.Popen(
                [monitor_program, "--address", address, "--monitor"],
                env=environment, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            # BecomeMonitor drops the monitor's unique name before test traffic begins.
            monitor_capture = Capture(monitor.stdout, ready_token=b"member=NameLost")
            captures.append(monitor_capture)
            if not monitor_capture.ready.wait(timeout=2):
                raise RuntimeError("dbus-monitor did not enter monitoring mode")

            client_events = queue.Queue()
            client = subprocess.Popen(
                [str(executable), case], env=environment, cwd=root,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            captures.append(Capture(client.stdout, events=client_events))
            deadline = time.monotonic() + 10
            while True:
                line = receive(client_events, deadline, "the QtTest case")
                if line is None:
                    break
                if line.strip() == STOP_BUS:
                    if case != "disconnected" or stopped_by_client:
                        raise RuntimeError("Unexpected private-bus stop request")
                    stop(daemon)
                    stopped_by_client = True
                else:
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
            client_result = client.wait(timeout=2)
            if case == "disconnected" and not stopped_by_client:
                failures.append("The disconnected case never stopped its private daemon")
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            failures.append(str(error))
        finally:
            stop(client)
            stop(daemon)
            if monitor is not None:
                try:
                    monitor.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    stop(monitor)
            for capture in captures:
                capture.thread.join(timeout=2)
                if capture.thread.is_alive():
                    failures.append("A subprocess output pipe did not close")

        if client_result != 0:
            failures.append(f"QtTest did not exit successfully (status {client_result})")
        if monitor_capture is not None:
            call_count, traffic_failures = audit(monitor_capture, root, case)
            failures.extend(traffic_failures)
        if failures:
            for failure in failures:
                print(f"Private bus failure: {failure}", file=sys.stderr)
            if daemon_capture is not None:
                print("--- private daemon ---\n" + daemon_capture.text(), file=sys.stderr)
            if monitor_capture is not None:
                print("--- private bus traffic ---\n" + monitor_capture.text(), file=sys.stderr)
            return 1
        print(f"Private bus audit: {call_count} registry-only method calls; no service activation")
        return 0


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--activation-sentinel":
        Path(sys.argv[2]).write_text(sys.argv[3] + "\n", encoding="utf-8")
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("test_executable", type=Path)
    parser.add_argument("case", choices=ADVERTISEMENTS)
    args = parser.parse_args()
    daemon_program = shutil.which("dbus-daemon")
    monitor_program = shutil.which("dbus-monitor")
    if daemon_program is None or monitor_program is None:
        parser.error("dbus-daemon and dbus-monitor are required")
    executable = args.test_executable.resolve(strict=True)
    return run_case(executable, args.case, daemon_program, monitor_program)


if __name__ == "__main__":
    sys.exit(main())
