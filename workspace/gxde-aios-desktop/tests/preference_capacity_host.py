"""Real Portal setup/readback for the disconnected preference migration case."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import select
import subprocess as sp
import time
from urllib.parse import urlsplit

from attachments.desktop import _Desktop
from attachments.verify import require, stop


def reply(child):
    deadline = time.monotonic() + 30
    data = bytearray()
    while not data.endswith(b"\n"):
        require(select.select([child.stdout], [], [], max(0, deadline - time.monotonic()))[0],
                "Private Portal observer timed out")
        part = os.read(child.stdout.fileno(), 65536)
        require(part and len(data) + len(part) <= 2 * 1024 * 1024, "Invalid private Portal observer reply")
        data.extend(part)
    value = json.loads(data)
    require(value.get("ok") is True, "Real Portal observer refused the operation")
    return value


@contextmanager
def staging_peer(ui, runtime):
    # The existing host only observes. Only this separate instance of the shipping Qt
    # executable can populate the canonical scope. The migrating Qt gets no launch URL.
    require(os.readlink("/proc/self/ns/net") != os.environ["GXDE_OUTER_NETNS"], "Expected private loopback")
    observer = Path(__file__).resolve().parents[2] / "gxde-aios-plugins/packages/portal/test/portal-window-single-writer-host.mjs"
    node = "/mnt/runtime/node_modules/node/bin/node"
    dsh = "/mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js"
    command = ["bwrap", "--die-with-parent", "--new-session", "--unshare-pid", "--clearenv",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
               "--ro-bind", str(observer), "/observer.mjs", "--dir", "/mnt/runtime"]
    for name in ("packages", "node_modules"):
        command += ["--ro-bind", str(runtime / name), "/mnt/runtime/" + name]
    for name in ("home", "agents", "host"):
        command += ["--perms", "0700", "--dir", "/mnt/profile/" + name]
    command += ["--bind", ui.env["DSH_HOME"], "/mnt/profile/dsh", "--chdir", "/mnt/profile/host"]
    env = {"HOME": "/mnt/profile/home", "USERPROFILE": "/mnt/profile/home", "DSH_HOME": "/mnt/profile/dsh",
           "DSH_AGENTS_HOME": "/mnt/profile/agents", "GXDE_DSH_NODE": node, "GXDE_DSH_CLI": dsh,
           "W3_OUTER_NET": os.environ["GXDE_OUTER_NETNS"], "W3_OUTER_MNT": os.readlink("/proc/self/ns/mnt"),
           "W3_OUTER_PID": os.readlink("/proc/self/ns/pid"), "PATH": "/mnt/runtime/node_modules/node/bin:/usr/bin:/bin",
           "LANG": "C.UTF-8", "CI": "1", "TMPDIR": "/tmp", "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true"}
    for key, val in env.items():
        command += ["--setenv", key, val]
    with ExitStack() as stack:
        host = sp.Popen(command + ["--", node, "/observer.mjs", "present"], stdin=sp.PIPE, stdout=sp.PIPE,
                        stderr=sp.DEVNULL, env={"PATH": "/usr/bin:/bin"})
        stack.callback(host.stdout.close)
        stack.callback(host.stdin.close)
        stack.callback(stop, host)
        ready = reply(host)
        url = urlsplit(ready["launchUrl"])
        require(ready.get("ready") and url.scheme == "http" and url.hostname == "127.0.0.1" and url.port,
                "The prepared Portal must be a real private loopback host")

        def request(op, phase):
            host.stdin.write((json.dumps({"op": op, "phase": phase}) + "\n").encode())
            host.stdin.flush()
            return reply(host)

        def snapshot(phase):
            value = request("observe", phase)
            require(value["modelRequests"] == 0 and value["carrier"]["body"]["snapshot"] == value["snapshot"],
                    "The Portal carrier and its authority must agree")
            return value["snapshot"]

        peer_dir = ui.work / "staging-peer"
        peer_dir.mkdir(mode=0o700)
        peer = _Desktop(ui.app, ui.app, peer_dir, {}, {"launchUrl": ready["launchUrl"]}, peer_dir)
        stack.callback(peer.close)
        peer.env.update({key: ui.env[key] for key in ("LANG", "LC_ALL", "LOCPATH")})
        peer.start()
        yield peer, snapshot
        peer.stop(peer.main)
        require(request("quit", "done").get("bye") and host.wait(timeout=8) == 0, "Real Portal did not shut down")
