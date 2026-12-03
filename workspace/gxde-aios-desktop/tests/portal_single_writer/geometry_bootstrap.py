#!/usr/bin/env python3
"""Supervise the bounded write-fault controller and every actor without capabilities.

The controller's anonymous pipes are inherited by exactly the driver; no listening
socket, URL or filesystem endpoint can request a storage fault.
"""
import os
import subprocess
import sys

from released_geometry import ActorChildren, HERE, OUTPUT, PROFILE, capabilities, drop_capabilities, require, save, w
from attachments.verify import line


def main():
    os.umask(0o077)
    report = {"test": "released-portal-private-supervisor", "status": "failed", "children": [], "cleanupErrors": []}
    children = ActorChildren(report)
    controller = driver = bus = None
    exit_code = 1
    try:
        for name in ("user", "mnt", "net", "pid"):
            require(os.readlink("/proc/self/ns/" + name) != os.environ["W3_OUTER_" + name.upper()],
                    "Private bootstrap requires fresh private namespaces")
        require(os.environ["HOME"] == os.environ["M9_TEST_HOME"] == "/mnt/profile/home"
                and os.environ["M9_LANE"] == "/mnt" and os.environ["DSH_HOME"] == "/mnt/profile/dsh",
                "Private bootstrap requires the launcher-owned profile")
        # No process or drain thread starts before all capabilities are dropped.
        drop_capabilities()
        controller = children.start([sys.executable, "-B", HERE / "write_fault.py"], protocol=True)
        controller_caps = capabilities(controller.pid)
        require(controller_caps == capabilities(os.getpid()), "Write-fault controller retained privileges")
        controller_namespaces = {name: os.readlink(f"/proc/{controller.pid}/ns/{name}")
                                 for name in ("user", "mnt", "net", "pid")}
        require(all(value == os.readlink("/proc/self/ns/" + name) for name, value in controller_namespaces.items()),
                "The bounded controller must share exactly the supervisor's private namespaces")
        report["controller"] = {"process": w.process(controller.pid), "capabilities": controller_caps,
                                "namespaces": controller_namespaces, "control": "inherited anonymous pipes only"}

        report["supervisor"] = {"process": w.process(os.getpid()), "capabilities": capabilities(os.getpid()),
                                "deadlineSeconds": 180, "terminationGraceSeconds": 8}
        bus = children.start(["dbus-daemon", "--session", "--nofork", "--nopidfile",
                              "--address=unix:path=" + str(PROFILE / "session-bus"), "--print-address=1"], protocol=True)
        address = line(bus.stdout.fileno(), 5)
        require(address.startswith("unix:path=" + str(PROFILE / "session-bus")), "Wrong private session bus")
        incoming, outgoing = controller.stdout.fileno(), controller.stdin.fileno()
        env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=address, DBUS_SESSION_BUS_PID=str(bus.pid),
                   W7_FAULT_PID=str(controller.pid), W7_FAULT_READ_FD=str(incoming), W7_FAULT_WRITE_FD=str(outgoing))
        driver = children.start([sys.executable, "-B", HERE / "released_geometry.py"], env=env,
                                pass_fds=(incoming, outgoing))
        # The bootstrap does not share a reader or retain a writer. Driver death
        # therefore produces EOF, and the bounded controller restores the directory mode.
        controller.stdout.close()
        controller.stdin.close()
        report["supervisor"]["threads"] = [{"tid": int(tid), "capabilities": capabilities(int(tid))}
                                            for tid in os.listdir("/proc/self/task")]
        require(all(row["capabilities"] == report["supervisor"]["capabilities"]
                    for row in report["supervisor"]["threads"]), "A supervisor thread retained privileges")
        save(OUTPUT / "supervisor.json", report)
        try:
            exit_code = driver.wait(timeout=180)
        except subprocess.TimeoutExpired:
            children.terminate(driver, "private-witness-deadline")
            exit_code = 124
        else:
            children.finish(driver, "private-witness-exit")
        controller_code = children.finish(controller, "private-controller-exit")
        require(controller_code == 0, "Bounded write-fault controller did not shut down cleanly")
        require(exit_code == 0, "Private witness failed or exceeded its deadline")
        report["status"] = "passed"
    except Exception as error:
        report["error"] = {"type": type(error).__name__, "message": str(error) if isinstance(error, AssertionError)
                           else "Private supervisor failed; inspect owned actor exits"}
        exit_code = exit_code or 1
    finally:
        if controller:
            for pipe in (controller.stdin, controller.stdout):
                if not pipe.closed:
                    pipe.close()
        children.cleanup()
        if any(row.get("forcedKill") for row in report["children"]):
            report["status"] = "failed"
            exit_code = exit_code or 1
        report["exitCode"] = exit_code
        save(OUTPUT / "supervisor.json", report)
    print("PASS" if report["status"] == "passed" else "FAIL", "private Portal supervisor", flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
