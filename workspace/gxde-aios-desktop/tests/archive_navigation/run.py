#!/usr/bin/env python3
"""Run one installed archive-navigation case on a private, offline X11 seat.

The outer interpreter only binds inputs and collects receipts. The rootfs worker
seeds the official CLI before measurement, then calls scene.exercise once on the
installed QApplication. Baseline failures are evidence, never expected passes.
"""

import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time
import traceback


WORK = Path("/tmp/work")
OUT = Path("/tmp/artifacts")
APP = Path("/tmp/install/usr/bin/gxde-aios-desktop")
CLI = WORK / "bin/gxde-chat-history"
CASES = {"narrow": {"screen": (980, 760), "window": (740, 640), "dpi": 96},
         "large": {"screen": (1280, 960), "window": (1080, 820), "dpi": 192}}
FONT_LABEL = "只读本机历史：工具、系统记录、待审批与差异仅显示文本，不执行、不授权、不重发。"


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def save(path, value):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root):
    """Do not include atime: reading an archive is allowed to change it."""
    entries = {}
    if not root.exists():
        return entries
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        row = {"mode": stat.S_IMODE(info.st_mode), "inode": info.st_ino,
               "device": info.st_dev, "mtimeNs": info.st_mtime_ns, "ctimeNs": info.st_ctime_ns,
               "links": info.st_nlink, "size": info.st_size}
        if stat.S_ISREG(info.st_mode):
            row.update(kind="file", sha256=digest(path))
        elif stat.S_ISDIR(info.st_mode):
            row["kind"] = "directory"
        elif stat.S_ISLNK(info.st_mode):
            row.update(kind="symlink", target=os.readlink(path))
        else:
            raise AssertionError("unexpected-archive-file-type: " + str(path))
        entries[str(path.relative_to(root))] = row
    return entries


def make_fixtures(directory):
    directory.mkdir()
    title = "重复标题 %1 <literal>"
    conversations = [{"id": f"source-{n:02d}", "title": title if n == 0 else f"Chat row {n:02d}",
                      "messages": [{"role": "user", "content": f"Chat {n:02d}: ordinary history, 100%."}]}
                     for n in range(12)]
    workspaces = [{"path": f"/qa/archive/workspace-{group}/with a long literal %1 directory",
                   "sessions": [{"id": f"source-{n:02d}", "title": f"Code row {group}-{n:02d}",
                                 "messages": [{"role": "assistant", "content": f"Code {group}/{n}, not a live session."}]}
                                for n in range(6)]} for group in range(2)]
    long_body = "\n".join(f"Line {n:03d}: 100% literal %1 %2 %99 <b>not markup</b> & 中文; "
                          "archive text stays in its original order." for n in range(96))
    target = {"id": "source-00", "title": title, "unknownSessionField": {"keep": "literal %2"},
              "messages": [
                  {"role": "system", "content": "SYSTEM_FIRST_MARKER\nHistorical system text only: %1 <system>.",
                   "toolCalls": [{"name": "historical-only", "arguments": {"path": "/qa/not-executed", "text": "%1\n%2"}}],
                   "approval": {"status": "pending", "executable": False},
                   "diff": "--- old\n+++ new\n-old %1\n+new <literal>",
                   "unknown": {"unicode": "原始附加字段", "percent": "100%"}},
                  {"role": "user", "content": "USER_BEGIN_MARKER\nA second literal line: %2\nUSER_END_MARKER"},
                  {"role": "assistant", "content": "ASSISTANT_MIDDLE_MARKER\n```text\n%1 <not-html>\n```"},
                  {"role": "assistant", "content": long_body + "\nGX7_ARCHIVE_FINAL_ASSISTANT_0305"}]}
    workspaces[-1]["sessions"][-1] = target
    fixture = {"version": 1, "conversations": conversations, "workspaces": workspaces,
               "unknownRootField": {"preserved": True}}
    # Put the active digest last, not merely somewhere in the initially visible page.
    for nonce in range(4096):
        fixture["fixtureNonce"] = nonce
        raw = (json.dumps(fixture, ensure_ascii=False, indent=2) + "\n").encode()
        archive_id = hashlib.sha256(raw).hexdigest()
        if archive_id.startswith("f"):
            break
    else:
        raise AssertionError("fixture-digest-selection-failed")
    active = directory / "active-chat.json"
    active.write_bytes(raw)
    sources = [active]
    nonce = 0
    while len(sources) < 18:
        extra = {"version": 1, "conversations": [{"id": "source-00", "title": title,
                 "messages": [{"role": "user", "content": f"Other archive {nonce}; never the target final marker."}]}],
                 "workspaces": []}
        payload = (json.dumps(extra, ensure_ascii=False) + "\n").encode()
        nonce += 1
        if hashlib.sha256(payload).hexdigest() >= archive_id:
            continue
        path = directory / f"other-{len(sources):02d}.json"
        path.write_bytes(payload)
        sources.append(path)
    manifest = {"activeId": archive_id, "activeFile": active.name,
                "archiveCount": len(sources), "conversationCount": 24, "targetIndex": 23,
                "duplicateIdentity": {"id": "source-00", "title": title, "sources": ["Chat", "Code"]},
                "sources": [{"file": p.name, "bytes": p.stat().st_size, "sha256": digest(p)} for p in sources],
                "messages": [{"role": m["role"], "bytes": len(m["content"].encode()),
                              "sha256": hashlib.sha256(m["content"].encode()).hexdigest()}
                             for m in target["messages"]]}
    save(directory.parent / "fixture.json", manifest)
    return fixture, archive_id, sources, manifest


def seed(sources, archive_id, fixture, report):
    """Only this explicitly labelled phase is permitted to import anything."""
    calls = report["seeding"] = []

    def cli(*arguments):
        argv = [str(CLI), *map(str, arguments)]
        row = {"argv": argv, "phase": "explicit-cli-preseed"}
        calls.append(row)
        try:
            result = sp.run(argv, cwd=WORK, stdout=sp.PIPE, stderr=sp.PIPE, timeout=15)
            row.update(exit=result.returncode, stdout=result.stdout.decode("utf-8", "replace"),
                       stderr=result.stderr.decode("utf-8", "replace"))
        except sp.TimeoutExpired as error:
            row.update(exit=None, timeout=True,
                       stdout=(error.stdout or b"").decode("utf-8", "replace"),
                       stderr=(error.stderr or b"").decode("utf-8", "replace"))
            raise
        finally:
            save(OUT / "seeding.json", calls)
        require(result.returncode == 0, "archive-preseed-cli-failed")
        return json.loads(result.stdout)

    require(cli("list") == [], "archive-profile-not-empty")
    for source in sources:
        reply = cli("import", source)
        require(reply["id"] == digest(source) and reply["added"] is True, "archive-import-byte-identity-mismatch")
    reply = cli("import", sources[0])
    require(reply["id"] == archive_id and reply["added"] is False, "duplicate-import-not-idempotent")
    expected = sorted(digest(source) for source in sources)
    require(cli("list") == expected and expected[-1] == archive_id, "archive-preseed-list-mismatch")
    require(cli("show", archive_id) == fixture, "archive-preseed-content-mismatch")
    stored = sorted((WORK / "dsh/gxde/legacy-chat").rglob("*.json"))
    require(len(stored) == len(expected) and sorted(p.stem for p in stored) == expected,
            "archive-storage-does-not-match-imports")
    require(all(digest(path) == path.stem for path in stored), "stored-archive-bytes-changed-during-import")


def until(description, predicate, process=None, timeout=12):
    deadline = time.monotonic() + timeout
    while True:
        if process is not None:
            require(process.poll() is None, f"desktop-exited-before-{description}: {process.returncode}")
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, "timed-out: " + description)
        time.sleep(.08)


def window_geometry(xid):
    from desktop import _run
    return {key: int(value) for key, value in
            (line.split("=", 1) for line in _run("xdotool", "getwindowgeometry", "--shell", xid).splitlines())
            if key in ("X", "Y", "WIDTH", "HEIGHT")}


def start_desktop(name, dpi, size, report):
    from desktop import _run
    env = dict(os.environ, QT_ENABLE_HIGHDPI_SCALING="0", QT_FONT_DPI=str(dpi))
    if name != "desktop":
        # A separate cold desktop profile; only the read-only archive is shared.
        for key, sub in (("HOME", "home"), ("USERPROFILE", "home"), ("M9_TEST_HOME", "home"),
                         ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                         ("XDG_CACHE_HOME", "cache"), ("XDG_STATE_HOME", "state")):
            path = WORK / name / sub
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            env[key] = str(path)
    trace = OUT / (name + ".strace")
    argv = ["strace", "-D", "-f", "-ttt", "-s", "8192", "-e", "trace=process,network",
            "-o", str(trace), "--", str(APP), "--chat"]
    with (OUT / (name + ".stdout.log")).open("wb") as stdout, (OUT / (name + ".stderr.log")).open("wb") as stderr:
        process = sp.Popen(argv, env=env, cwd=WORK, stdin=sp.DEVNULL, stdout=stdout, stderr=stderr)
    receipt = {"pid": process.pid, "argv": argv, "dpiRequested": dpi, "trace": trace.name}
    report.setdefault("processes", {})[name] = receipt
    try:
        until("installed-application", lambda: Path(f"/proc/{process.pid}/exe").resolve() == APP.resolve(), process)
        receipt["elfSha256"] = digest(Path(f"/proc/{process.pid}/exe"))
        receipt["tracerPid"] = int(next(line.split()[1] for line in
                                  Path(f"/proc/{process.pid}/status").read_text().splitlines()
                                  if line.startswith("TracerPid:")))
        require(receipt["tracerPid"] > 0, "desktop-not-traced")

        def lookup():
            found = sp.run(["xdotool", "search", "--all", "--onlyvisible", "--pid", str(process.pid),
                            "--name", "^GXDE AIOS · 桌面工作台$"], capture_output=True, text=True, timeout=3)
            ids = found.stdout.split()
            require(len(ids) <= 1, "duplicate-owner-windows")
            return ids[0] if ids else None

        xid = until("owner-window", lookup, process)
        require(int(_run("xdotool", "getwindowpid", xid)) == process.pid, "owner-window-pid-mismatch")
        _run("xdotool", "windowsize", xid, *size, "windowmove", xid, 12, 32, "windowactivate", xid)
        def sized():
            rect = window_geometry(xid)
            receipt.update(xid=xid, requestedSize=list(size), geometry=rect)
            return (rect["WIDTH"], rect["HEIGHT"]) == size
        until("owner-window-size-" + str(size), sized, process)
        return process
    except BaseException:
        stop_desktop(process, receipt)
        raise


def stop_desktop(process, receipt):
    from verify import stop
    receipt["exitBeforeCleanup"] = process.poll()
    receipt["cleanupSignal"] = "SIGTERM" if process.poll() is None else None
    stop(process)
    receipt["exit"] = process.returncode
    receipt["forcedKill"] = process.returncode == -signal.SIGKILL
    tracer = receipt.get("tracerPid")
    if tracer:
        deadline = time.monotonic() + 3
        while True:
            try:
                finished = Path(f"/proc/{tracer}/stat").read_text().split()[2] == "Z"
            except FileNotFoundError:
                finished = True
            if finished or time.monotonic() >= deadline:
                receipt["traceComplete"] = finished
                break
            time.sleep(.04)


def font_sample(process, name):
    """Measure painted text, not a nominal Qt property or only a button's box."""
    from desktop import _Accessibility, _run
    from PIL import ImageGrab
    access = _Accessibility()

    def node(label, menu=False, action=False):
        nodes = access.nodes(process.pid, menu_item=label if menu else None)
        matches = [n for n in nodes if n.visible and n.name == label
                   and (not menu or n.enabled) and (not action or ("Action" in n.interfaces and n.enabled))]
        require(len(matches) <= 1, "ambiguous-font-control: " + label)
        return matches[0] if matches else None

    def click(label, menu=False):
        item = until("font-control-" + label, lambda: node(label, menu, action=not menu), process)
        x, y, w, h = item.rect
        _run("xdotool", "mousemove", x + w // 2, y + h // 2, "click", 1)

    try:
        click("桌面菜单")
        click("旧版聊天归档", menu=True)
        close = until("archive-font-dialog", lambda: node("关闭归档", action=True), process)
        label = until("archive-font-label", lambda: node(FONT_LABEL), process)
        x, y, width, height = label.rect
        # The read-only accessible was resolved by the owned QApplication PID.
        # Capture just its label, never the root desktop or another window.
        require(x >= 0 and y >= 0 and width > 0 and height > 0, "font-label-not-visible")
        time.sleep(.12)
        image = ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"]).convert("RGB")
        image_name = name + "-font-label.png"
        image.save(OUT / image_name)
        pixels = list(image.getdata())
        background = Counter(pixels).most_common(1)[0][0]
        linear = [(v / 255 / 12.92 if v / 255 <= .04045 else ((v / 255 + .055) / 1.055) ** 2.4)
                  for v in range(256)]

        def luminance(rgb):
            return sum(weight * linear[value] for weight, value in zip((.2126, .7152, .0722), rgb))

        base = luminance(background)
        contrasts = {(r, g, b): (max(base, light) + .05) / (min(base, light) + .05)
                     for r, g, b in set(pixels) for light in [luminance((r, g, b))]}
        ink = [sum(contrasts[p] >= 3 for p in pixels[row * width:(row + 1) * width]) >= 2
               for row in range(height)]
        bands, start = [], None
        for row, painted in enumerate([*ink, False]):
            if painted and start is None:
                start = row
            elif not painted and start is not None:
                bands.append(row - start)
                start = None
        result = {"name": FONT_LABEL, "labelRect": list(label.rect), "closeButtonRect": list(close.rect),
                  "paintedLineHeightsPx": bands, "maxInkHeightPx": max(bands, default=0),
                  "backgroundRgb": list(background), "maxContrast": max(contrasts.values()),
                  "inkPixelsAtLeast4_5To1": sum(contrasts[p] >= 4.5 for p in pixels), "image": image_name}
        save(OUT / (name + "-font.json"), result)
        require(result["maxInkHeightPx"] > 0, "no-measurable-font-ink")
        click("关闭归档")
        until("font-dialog-closed", lambda: not node("关闭归档", action=True), process)
        return result
    finally:
        # Escape only affects this private, focused seat if an observation failed.
        if process.poll() is None:
            _run("xdotool", "key", "--clearmodifiers", "Escape")
        access.close()


def observe_trace(path):
    """Account for successful execs, including a shebang's subsequent node exec."""
    executions, exits, pending, network = [], {}, {}, []
    for line in path.read_text(errors="replace").splitlines():
        match = re.match(r"\s*(\d+)\s+\d+\.\d+\s+(.*)", line)
        if not match:
            continue
        pid, body = int(match[1]), match[2]
        if re.search(r"(?:connect|sendto|sendmsg|sendmmsg)\(.*(?:AF_INET6?\b|sin6?_port)", body):
            network.append(line)
        ended = re.search(r"\+\+\+ exited with (\d+) \+\+\+", body)
        killed = re.search(r"\+\+\+ killed by (SIG\w+)", body)
        if ended or killed:
            exits[str(pid)] = int(ended[1]) if ended else killed[1]
        if body.startswith(("execve(", "execveat(")) and "<unfinished ...>" in body:
            pending[pid] = body.split("<unfinished ...>")[0]
            continue
        if body.startswith(("<... execve resumed>", "<... execveat resumed>")):
            body = pending.pop(pid, "") + body.split(">", 1)[1]
        if not body.startswith(("execve(", "execveat(")) or not re.search(r"= 0$", body):
            continue
        match = re.search(r'"((?:[^"\\]|\\.)*)", \[(.*?)\]', body)
        require(match is not None and "..." not in match[2], "truncated-exec-observation")
        argv = [json.loads(word) for word in re.findall(r'"(?:[^"\\]|\\.)*"', match[2])]
        executions.append({"pid": pid, "executable": json.loads('"' + match[1] + '"'), "argv": argv})
    archives = {}
    for entry in executions:
        for index, argument in enumerate(entry["argv"]):
            if Path(argument).name in ("gxde-chat-history", "chat-history.mjs"):
                arguments = entry["argv"][index + 1:]
                archives[(entry["pid"], tuple(arguments))] = {"pid": entry["pid"], "arguments": arguments,
                                                             "exit": exits.get(str(entry["pid"]))}
                break
    return {"executions": executions, "archiveCalls": list(archives.values()), "exits": exits,
            "inetRequestAttempts": network, "sha256": digest(path)}


def worker(case):
    report = {"case": case, "status": "failed", "stage": "isolation", "checks": [],
              "network": {"hostServiceStartedByRunner": False,
                          "serverWrites": "not measured: no Host/API server is supplied"}}
    processes = []
    before = source_before = None

    def check(name, ok, **details):
        report["checks"].append({"name": name, "ok": bool(ok), **details})

    def failure(name, error):
        check(name, False, error={"type": type(error).__name__, "message": str(error)})
        (OUT / (name + ".traceback.log")).write_text(traceback.format_exc(), encoding="utf-8")

    try:
        require(all(os.readlink("/proc/self/ns/" + kind) != os.environ["ARCHIVE_OUTER_" + kind.upper()]
                    for kind in ("net", "mnt", "pid")), "namespace-isolation-not-established")
        require("DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ, "inherited-display")
        links = [name for _, name in socket.if_nameindex()]
        require(links == ["lo"], "non-private-network-interface")
        require(os.environ["DBUS_SESSION_BUS_ADDRESS"].startswith("unix:"), "non-private-session-bus")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                    "XDG_RUNTIME_DIR", "DSH_HOME", "DSH_AGENTS_HOME", "TMPDIR"):
            path = Path(os.environ[key])
            require(path.is_relative_to(WORK), "profile-outside-private-workdir")
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.chmod(0o700)
        (WORK / "bin").mkdir()
        CLI.symlink_to("/tmp/host/packages/workspace/chat-history.mjs")
        (WORK / "bin/node").symlink_to("/tmp/host/node_modules/node/bin/node")
        require(os.access(CLI, os.X_OK), "official-archive-cli-not-executable")
        report["isolation"] = {"namespaces": {k: os.readlink("/proc/self/ns/" + k) for k in ("net", "mnt", "pid")},
                               "interfaces": links, "home": os.environ["HOME"], "dshHome": os.environ["DSH_HOME"]}
        report["stage"] = "explicit-cli-preseed"
        fixture, archive_id, sources, manifest = make_fixtures(OUT / "fixtures")
        report["fixture"] = manifest
        seed(sources, archive_id, fixture, report)
        before, source_before = inventory(WORK / "dsh"), inventory(OUT / "fixtures")
        save(OUT / "archive-before.json", before)
        save(OUT / "source-before.json", source_before)
        check("explicit-preseed", True)
        save(OUT / "worker-result.json", report)
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "attachments"))
        from verify import boot_display
        from desktop import _private_environment
        settings = CASES[case]
        with ExitStack() as stack:
            boot_display(stack, WORK, isolated_socket_dir=True, screen_size=settings["screen"])
            _private_environment(WORK)
            report["seat"] = {"display": os.environ["DISPLAY"], "xvfbPid": int(os.environ["GXDE_ATTACHMENT_XVFB_PID"]),
                              "screen": settings["screen"], "fontDpiRequested": settings["dpi"], "qtScaleFactor": 1}
            reference = None
            if case == "large":
                report["stage"] = "font-reference"
                try:
                    process = start_desktop("font-reference", 96, settings["window"], report)
                    processes.append(("font-reference", process))
                    reference = font_sample(process, "reference-96dpi")
                except Exception as error:
                    failure("font-reference", error)
                finally:
                    if processes and processes[-1][0] == "font-reference":
                        stop_desktop(processes[-1][1], report["processes"]["font-reference"])
            report["stage"] = "font-observation"
            measurement = None
            try:
                measurement = start_desktop("font-actual", settings["dpi"], settings["window"], report)
                processes.append(("font-actual", measurement))
                actual = font_sample(measurement, "actual-" + case)
                report["font"] = {"reference": reference, "actual": actual,
                                  "measurementProcess": "font-actual",
                                  "method": "owned-label painted ink bands; native label/control bounds retained",
                                  "darkComparator": "not run; no additional appearance journey"}
                check("readable-font-ink", actual["inkPixelsAtLeast4_5To1"] >= 8)
                if case == "large":
                    ratio = actual["maxInkHeightPx"] / reference["maxInkHeightPx"] if reference else None
                    report["font"]["inkHeightRatio"] = ratio
                    check("larger-actual-text", ratio is not None and ratio >= 1.5, ratio=ratio)
            except Exception as error:
                failure("font-observation", error)
            finally:
                if measurement is not None:
                    stop_desktop(measurement, report["processes"]["font-actual"])
            save(OUT / "worker-result.json", report)
            # No archive/menu interaction on this PID before the scene starts.
            # Its trace alone must witness the navigation's list/show calls.
            report["stage"] = "desktop-launch"
            process = start_desktop("desktop", settings["dpi"], settings["window"], report)
            processes.append(("desktop", process))
            try:
                report["stage"] = "read-only-navigation"
                scene_artifacts = OUT / "scene"
                scene_artifacts.mkdir()
                try:
                    from scene import exercise
                    verdict = exercise(process.pid, archive_id, fixture, scene_artifacts)
                    save(OUT / "scene-verdict.json", verdict)
                    report["scene"] = verdict
                    report["sceneOutcome"] = "returned"
                    check("scene-verdict", isinstance(verdict, dict) and verdict.get("ok") is True)
                except Exception as error:
                    report["sceneOutcome"] = "raised"
                    failure("scene", error)
                check("desktop-survived-navigation", process.poll() is None, exit=process.poll())
            finally:
                stop_desktop(process, report["processes"]["desktop"])
            report["stage"] = "post-navigation"
        # No CLI is invoked after measurement. Trace observations are of desktop descendants only.
        for name, process in processes:
            path = OUT / (name + ".strace")
            observation = observe_trace(path)
            save(OUT / (name + "-commands.json"), observation)
            report["processes"][name]["observed"] = observation
            calls = observation["archiveCalls"]
            allowed = all(row["arguments"] == ["list"] or
                          (len(row["arguments"]) == 2 and row["arguments"][0] == "show"
                           and row["arguments"][1] in {item["sha256"] for item in manifest["sources"]})
                          for row in calls)
            check(name + "-read-only-cli", bool(calls) and allowed and all(row["exit"] == 0 for row in calls))
            check(name + "-no-inet-requests", not observation["inetRequestAttempts"])
            check(name + "-trace-complete", report["processes"][name].get("traceComplete") is True)
            check(name + "-archive-only-runtime", all(
                Path(row["executable"]).name not in ("node", "dsh")
                or any(Path(arg).name in ("gxde-chat-history", "chat-history.mjs") for arg in row["argv"][1:])
                for row in observation["executions"]))
            if name == "desktop":
                check("desktop-list-and-target-show", any(row["arguments"] == ["list"] for row in calls)
                      and any(row["arguments"] == ["show", archive_id] for row in calls))
            check(name + "-observed-elf-exec", any(row["pid"] == process.pid and row["executable"] == str(APP)
                                                    for row in observation["executions"]))
    except (Exception, KeyboardInterrupt) as error:
        failure("worker", error)
    finally:
        for name, process in processes:
            if process.poll() is None:
                stop_desktop(process, report["processes"][name])
        if before is not None:
            try:
                after, source_after = inventory(WORK / "dsh"), inventory(OUT / "fixtures")
                save(OUT / "archive-after.json", after)
                save(OUT / "source-after.json", source_after)
                check("archive-inventory-unchanged", before == after)
                check("source-inventory-unchanged", source_before == source_after)
                report["archiveInventory"] = {"before": "archive-before.json", "after": "archive-after.json",
                                              "unchanged": before == after, "files": sum(r["kind"] == "file" for r in before.values())}
            except Exception as error:
                failure("archive-inventory", error)
        report["cleanup"] = {"ownedApplicationsStopped": all(p.poll() is not None for _, p in processes),
                             "descendants": "private PID namespace torn down when outer sandbox exits"}
        report["screenshots"] = [str(path.relative_to(OUT)) for path in sorted(OUT.rglob("*.png"))]
        report["status"] = "passed" if report.get("scene", {}).get("ok") is True and all(c["ok"] for c in report["checks"]) else "failed"
        report["outcome"] = "complete" if report["status"] == "passed" else "measurements-with-failures"
        report["driverExit"] = 0 if report["status"] == "passed" else 1
        save(OUT / "worker-result.json", report)
    return report["driverExit"]


def launch(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("rootfs", "sdk", "runtime", "install", "clipboard-reader", "artifacts"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--case", choices=tuple(CASES), required=True)
    args = parser.parse_args(argv)
    requested = args.artifacts.absolute()
    require(not requested.is_symlink(), "artifact-directory-must-not-be-a-symlink")
    requested.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(requested.stat().st_uid == os.getuid(), "artifact-directory-not-owned")
    output = Path(tempfile.mkdtemp(prefix=args.case + "-", dir=requested)) if any(requested.iterdir()) else requested
    output.chmod(0o700)
    report = {"case": args.case, "status": "failed", "stage": "launcher-preflight"}
    child, raw_exit, code = None, None, 1
    inputs = {}
    try:
        paths = {key: getattr(args, key).resolve(strict=True) for key in
                 ("rootfs", "sdk", "runtime", "install", "clipboard_reader")}
        require(paths["rootfs"] != Path("/"), "host-rootfs-is-not-private")
        require(all(not output.resolve().is_relative_to(path) for path in paths.values()), "artifacts-overlap-read-only-input")
        tests = Path(__file__).resolve().parent.parent
        files = {"installedElf": paths["install"] / "usr/bin/gxde-aios-desktop",
                 "clipboardReader": paths["clipboard_reader"], "node": paths["runtime"] / "node_modules/node/bin/node",
                 "archiveCli": paths["runtime"] / "packages/workspace/chat-history.mjs",
                 "archiveImplementation": paths["runtime"] / "packages/workspace/dist/legacy.js",
                 "sdkManifest": paths["sdk"] / "share/gxtk7/sdk-manifest.json",
                 "runner": Path(__file__).resolve(), "scene": tests / "archive_navigation/scene.py"}
        for name, path in files.items():
            require(path.is_file(), "missing-input: " + name)
            inputs[name] = {"path": str(path), "bytes": path.stat().st_size, "sha256": digest(path)}
        for name in ("installedElf", "clipboardReader", "node"):
            with files[name].open("rb") as stream:
                require(stream.read(4) == b"\x7fELF" and os.access(files[name], os.X_OK), "input-is-not-executable-ELF: " + name)
        inputs.update(case=args.case, roots={k: str(v) for k, v in paths.items()})
        save(output / "inputs.json", inputs)
        settings = CASES[args.case]
        environment = {"PATH": "/tmp/work/bin:/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8",
                       "HOME": "/tmp/work/home", "USERPROFILE": "/tmp/work/home", "M9_TEST_HOME": "/tmp/work/home",
                       "XDG_CONFIG_HOME": "/tmp/work/config", "XDG_DATA_HOME": "/tmp/work/data",
                       "XDG_STATE_HOME": "/tmp/work/state", "XDG_CACHE_HOME": "/tmp/work/cache",
                       "XDG_RUNTIME_DIR": "/tmp/work/run", "DSH_HOME": "/tmp/work/dsh", "DSH_AGENTS_HOME": "/tmp/work/agents",
                       "TMPDIR": "/tmp/work/tmp", "QT_QPA_PLATFORM": "xcb", "QT_QUICK_BACKEND": "software",
                       "QT_SCALE_FACTOR": "1", "QT_FONT_DPI": str(settings["dpi"]),
                       "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "QT_ACCESSIBILITY": "1", "GTK_USE_PORTAL": "0",
                       "QML_IMPORT_PATH": "/tmp/sdk/lib/qt6/qml", "LD_LIBRARY_PATH": "/tmp/sdk/lib",
                       "DSH_TELEMETRY_DISABLED": "1", "OTEL_SDK_DISABLED": "true", "PYTHONDONTWRITEBYTECODE": "1",
                       "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/tmp/no-system-bus", "ARCHIVE_CASE": args.case,
                       "ARCHIVE_CLIPBOARD_READER": "/tmp/clipboard-reader", "ARCHIVE_WINDOW_WIDTH": str(settings["window"][0]),
                       "ARCHIVE_WINDOW_HEIGHT": str(settings["window"][1])}
        for kind in ("net", "mnt", "pid"):
            environment["ARCHIVE_OUTER_" + kind.upper()] = os.readlink("/proc/self/ns/" + kind)
        command = [shutil.which("bwrap") or "/usr/bin/bwrap", "--unshare-all", "--new-session", "--die-with-parent",
                   "--cap-drop", "ALL", "--clearenv", "--ro-bind", str(paths["rootfs"]), "/", "--proc", "/proc",
                   "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run", "--tmpfs", "/dev/shm"]
        for source, destination in ((paths["sdk"], "/tmp/sdk"), (paths["runtime"], "/tmp/host"),
                                    (paths["install"], "/tmp/install"), (paths["clipboard_reader"], "/tmp/clipboard-reader"),
                                    (tests, "/tmp/tests")):
            command += ["--ro-bind", str(source), destination]
        command += ["--bind", str(output), "/tmp/artifacts", "--dir", "/tmp/work", "--chdir", "/tmp/work"]
        for key, value in environment.items():
            command += ["--setenv", key, value]
        command += ["--", "/usr/bin/dbus-run-session", "--", "/usr/bin/python3", "-B",
                    "/tmp/tests/archive_navigation/run.py", "--inside", args.case]
        save(output / "launch-argv.json", command)
        save(output / "environment.json", environment)
        report["stage"] = "isolated-worker"
        with (output / "worker.stdout.log").open("wb") as stdout, (output / "worker.stderr.log").open("wb") as stderr:
            child = sp.Popen(command, cwd=output, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                             stdin=sp.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
            raw_exit = child.wait(timeout=240)
        code = raw_exit if raw_exit >= 0 else 128 - raw_exit
    except (Exception, KeyboardInterrupt) as error:
        report["launcherError"] = {"type": type(error).__name__, "message": str(error)}
        (output / "launcher.traceback.log").write_text(traceback.format_exc(), encoding="utf-8")
        code = 124 if isinstance(error, sp.TimeoutExpired) else 130 if isinstance(error, KeyboardInterrupt) else 1
    finally:
        if child is not None and child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                raw_exit = child.wait(timeout=4)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                raw_exit = child.wait(timeout=4)
        receipt = output / "worker-result.json"
        if receipt.exists():
            worker_report = json.loads(receipt.read_bytes())
            worker_report.update({k: v for k, v in report.items() if k == "launcherError"})
            report = worker_report
        complete = (report.get("status") == "passed" and report.get("scene", {}).get("ok") is True
                    and report.get("archiveInventory", {}).get("unchanged") is True
                    and report.get("processes", {}).get("desktop", {}).get("elfSha256") == inputs.get("installedElf", {}).get("sha256"))
        if code == 0 and not complete:
            code = 1
            report["launcherError"] = {"type": "IncompleteReceipt", "message": "worker-success-without-complete-evidence"}
        report.update(inputs=inputs, launcher={"rawExit": raw_exit, "exit": code, "artifacts": str(output),
                                              "sandboxStopped": child is None or child.poll() is not None})
        if code:
            report["status"] = "failed"
        save(output / "result.json", report)
        (output / "launcher.exit").write_text(str(code) + "\n")
        (output / "worker.exit").write_text((str(raw_exit) if raw_exit is not None else "not-started") + "\n")
    print(f"archive-navigation {args.case}: {report['status']}; evidence: {output}", flush=True)
    return code


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) == 3 and sys.argv[1] == "--inside":
        require(sys.argv[2] in CASES, "invalid-private-case")
        raise SystemExit(worker(sys.argv[2]))
    raise SystemExit(launch(sys.argv[1:]))
