"""Physical manual-frame input on the launcher's attested private X11 display."""
from __future__ import annotations

import os
from pathlib import Path
import re
import time

from PIL import ImageGrab

from portal_single_writer import desktop as w
from portal_popup_x11 import Native, PORTAL, same_caption


class FrameInput:
    def __init__(self, pid, xid, report):
        self.pid, self.xid = int(pid), int(xid)
        self.records = report.setdefault("frameInputs", [])
        self.commands = w.RecordedCommands(report)
        self.shot = 0
        self.executable = (Path("/proc") / str(self.pid) / "exe").resolve()
        self.expected_executable = Path(os.environ["W3_APP"]).resolve()
        # Native validates the Xvfb PID, socket peer, Xauthority and private buses
        # before opening X. No accessibility connection or action is used here.
        self.native = Native(w.PROFILE)
        self._record("attached", executable=str(self.executable),
                     expectedExecutable=str(self.expected_executable),
                     configuredQtScale=os.environ.get("QT_SCALE_FACTOR"))

    def close(self):
        if self.native is not None:
            self.native.close()
            self.native = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _record(self, kind, **fields):
        row = {"atNs": time.monotonic_ns(), "kind": kind,
               "pid": self.pid, "xid": self.xid, **fields}
        self.records.append(row)
        w.event("manual-frame-" + kind, pid=self.pid, xid=self.xid, **fields)
        return row

    @staticmethod
    def _inside(rect, bounds):
        return bool(rect and bounds and len(rect) == len(bounds) == 4
                    and rect[2] > 0 and rect[3] > 0
                    and bounds[0] <= rect[0] and bounds[1] <= rect[1]
                    and rect[0] + rect[2] <= bounds[0] + bounds[2]
                    and rect[1] + rect[3] <= bounds[1] + bounds[3])

    def _observe(self):
        self.native.pump()
        window = self.native.geometry(self.xid)
        client = window["rect"] if window else None
        margins = self.native.property(self.xid, "_NET_FRAME_EXTENTS")
        frame = None
        if client and margins is not None and len(margins) == 4:
            x, y, width, height = client
            left, right, top, bottom = margins
            frame = [x - left, y - top, width + left + right, height + top + bottom]
        desktop = self.native.property(self.native.root, "_NET_CURRENT_DESKTOP")
        areas = self.native.property(self.native.root, "_NET_WORKAREA") or []
        work = areas[desktop[0] * 4:desktop[0] * 4 + 4] if desktop else []
        screen = self.native.geometry(self.native.root)["rect"]
        hints = self.native.property(self.xid, "WM_NORMAL_HINTS") or []
        return {"observedNs": time.monotonic_ns(), "mapped": window is not None,
                "nativePid": self.native.property(self.xid, "_NET_WM_PID"),
                "title": self.native.property(self.xid, "_NET_WM_NAME"),
                "overrideRedirect": window["overrideRedirect"] if window else None,
                "clientPx": client, "framePx": frame, "marginsPx": margins,
                "desktop": desktop, "workPx": work, "screenPx": screen,
                "withinWorkArea": self._inside(frame, work),
                "normalHints": hints,
                "minimumPx": hints[5:7] if len(hints) >= 7 and hints[0] & (1 << 4) else None,
                "wmState": self.native.property(self.xid, "_NET_WM_STATE") or [],
                "input": self.native.snapshot()}

    def _check_work(self, row):
        w.require(len(row["desktop"] or []) == 1 and self._inside(row["workPx"], row["screenPx"]),
                  "The WM did not publish a usable native work area: " + repr(row))

    def _check_identity(self, row):
        w.require(self.executable == self.expected_executable,
                  "Frame input does not own the requested Qt executable")
        w.require(row["nativePid"] == [self.pid] and same_caption(row["title"], PORTAL),
                  "Frame input does not own the native Portal client: " + repr(row))

    def _check(self, row, *, require_fit=True):
        self._check_identity(row)
        w.require(row["mapped"] and row["overrideRedirect"] is False,
                  "Manual Portal is not a mapped managed client: " + repr(row))
        w.require(row["marginsPx"] == [0, 0, 0, 0],
                  "Manual Portal has nonzero or missing native frame extents: " + repr(row))
        self._check_work(row)
        if require_fit:
            w.require(row["withinWorkArea"], "Manual Portal overflows the native work area: " + repr(row))

    @staticmethod
    def _idle(row):
        w.require(not row["input"]["button1Down"] and row["input"]["xdndOwner"] == 0,
                  "Frame input started with an existing button hold or Xdnd selection")

    def frame(self):
        row = self._observe()
        self._record("geometry", **row)
        if not row["mapped"]:
            self._check_identity(row)
            return None
        self._check(row)
        return row["framePx"]

    def work_area(self):
        row = self._observe()
        self._record("work-area", **row)
        self._check_work(row)
        return row["workPx"]

    def point(self, node, window_node):
        row = self._observe()
        ax, ay, aw, ah = window_node.rect
        bx, by, bw, bh = node.rect
        self._record("target", native=row, name=node.name,
                     accessibleWindow=list(window_node.rect), accessibleTarget=list(node.rect))
        self._check(row)
        w.require(window_node.visible and node.visible and aw > 0 and ah > 0 and bw > 0 and bh > 0,
                  "The observed accessible target is not visible")
        w.require(ax <= bx + bw / 2 < ax + aw and ay <= by + bh / 2 < ay + ah,
                  "The accessible target center is outside its observed client")
        nx, ny, nw, nh = row["clientPx"]
        point = [nx + round((bx - ax + bw / 2) * nw / aw),
                 ny + round((by - ay + bh / 2) * nh / ah)]
        in_client = self._inside([*point, 1, 1], row["clientPx"])
        in_work = self._inside([*point, 1, 1], row["workPx"])
        self._record("target-point", name=node.name, pointPx=point,
                     observedScale=[nw / aw, nh / ah], insideClient=in_client, insideWorkArea=in_work)
        w.require(in_client and in_work, "The physical target center is outside the client or usable area")
        return point

    def _position(self, point):
        self.commands.run("xdotool", "mousemove", *point)
        raw = self.commands.text("xdotool", "getmouselocation", "--shell")
        actual = dict(line.split("=", 1) for line in raw.splitlines())
        observed = [int(actual["X"]), int(actual["Y"])]
        self._record("pointer", requestedPx=point, actualPx=observed)
        w.require(observed == list(point), "XTEST pointer did not reach the measured native point")

    def click(self, node, window_node):
        point = self.point(node, window_node)
        self._idle(self._observe())
        self._position(point)
        self._record("click", name=node.name, pointPx=point, button=1)
        self.commands.run("xdotool", "click", 1)
        self._record("click-released", **self._observe())

    def key(self, sequence):
        row = self._observe()
        self._record("key-before", **row)
        self._check(row)
        self._idle(row)
        self.commands.run("xdotool", "windowactivate", "--sync", self.xid)
        focus = self.native.snapshot()
        self._record("key-focus", **focus)
        w.require(focus["activeWindow"] == self.xid and focus["focusPid"] == self.pid,
                  "Real keyboard input is not focused on the owned Portal")
        keys = sequence.split() if isinstance(sequence, str) else list(sequence)
        self._record("key", sequence=keys)
        # No --window: xdotool uses XTEST on the real focused client, not XSendEvent.
        self.commands.run("xdotool", "key", "--clearmodifiers", "--delay", 40, *keys)
        self._record("key-released", **self._observe())

    def snapshot(self, tag):
        w.require(re.fullmatch(r"[A-Za-z0-9_.-]+", tag), "A snapshot tag must be a filename component")
        self.shot += 1
        row = self._observe()
        path = w.OUTPUT / f"frame-{self.shot:03d}-{tag}.png"
        with ImageGrab.grab(xdisplay=os.environ["DISPLAY"]) as image:
            image.save(path)
            size = list(image.size)
        row.update(tag=tag, image={"file": path.name, "sha256": w.digest(path.read_bytes()), "sizePx": size})
        # Record even an unmapped or overflowing client. Never crop away the failure
        # or assert fit before preserving its actual geometry and raw desktop image.
        self._record("snapshot", **row)
        return row

    def _gesture(self, tag, before, start, delta, expected, *, title_move=False, settle_at_edge=False):
        self._check(before)
        self._idle(before)
        end = [start[axis] + delta[axis] for axis in (0, 1)]
        self._record("gesture-plan", tag=tag, before=before, startPx=start,
                     deltaPx=delta, endPx=end, expectedFramePx=expected)
        w.require(self._inside([*start, 1, 1], before["clientPx"])
                  and self._inside([*start, 1, 1], before["workPx"])
                  and self._inside([*end, 1, 1], before["workPx"])
                  and (settle_at_edge or self._inside(expected, before["workPx"])),
                  "The planned physical gesture would leave the native usable area")
        mark = self.native.mark()
        tracking = None
        self._position(start)
        try:
            self.commands.run("xdotool", "mousedown", 1)
            for step in range(1, 8):
                point = [start[axis] + delta[axis] * step // 7 for axis in (0, 1)]
                self.commands.run("xdotool", "mousemove", "--sync", *point)
                time.sleep(.035)
                sample = self._observe()
                self._record("gesture-held", tag=tag, step=step, pointPx=point, native=sample)
                self._check(sample, require_fit=not settle_at_edge)
                if title_move:
                    frame = sample["framePx"]
                    w.require(frame[2:] == before["framePx"][2:], "The held title gesture resized the frame")
                    if tracking is None and frame[:2] != before["framePx"][:2]:
                        tracking = point, frame[:2]
                w.require(sample["input"]["button1Down"] and sample["input"]["xdndOwner"] == 0,
                          "A frame gesture lost its button hold or started an accidental content drag")
            self.snapshot(tag + "-held")
        finally:
            self.commands.run("xdotool", "mouseup", 1)
            time.sleep(.65 if settle_at_edge else .35)
            after = self.snapshot(tag + "-released")
            events = self.native.events[mark:]
            self._record("gesture-events", tag=tag, nativeEvents=events)
        self._check(after)
        self._idle(after)
        focused = self.native.atom("_NET_WM_STATE_FOCUSED")
        states_before = set(before["wmState"]) - {focused}
        states_after = set(after["wmState"]) - {focused}
        actual = after["framePx"]
        if title_move:
            # DragHandler starts the native move only after its activation threshold.
            w.require(tracking is not None, "The held title gesture never moved the frame")
            first_point, first_position = tracking
            remaining = [end[i] - first_point[i] for i in (0, 1)]
            w.require(max(map(abs, remaining)) >= 9, "Insufficient pointer travel after native move began")
            expected = [first_position[i] + remaining[i] for i in (0, 1)] + expected[2:]
            if settle_at_edge:
                wx, _, ww, _ = before["workPx"]
                expected[0] = max(wx, min(expected[0], wx + ww - expected[2]))
            self._record("title-tracking", firstPointPx=first_point, firstPositionPx=first_position,
                         remainingPx=remaining, expectedFramePx=expected)
        self._record("gesture-effect", tag=tag, expectedFramePx=expected, actualFramePx=actual,
                     positionDeltaPx=[actual[i] - before["framePx"][i] for i in (0, 1)],
                     sizeDeltaPx=[actual[i] - before["framePx"][i] for i in (2, 3)],
                     wmStateUnchanged=states_before == states_after)
        w.require(states_before == states_after and not any(
            event["kind"] in ("unmap", "destroy") and event["identity"].get("xid") == self.xid
            for event in events), "A frame gesture activated a window-state control")
        w.require(all(abs(actual[i] - expected[i]) <= 3 for i in range(4)),
                  "Measured grip/title effect differs from the physical gesture: " + repr(actual))
        return after

    def _resize_axis(self, row, axis):
        rect, work = row["framePx"], row["workPx"]
        minimum = row["minimumPx"]
        w.require(minimum is not None and minimum[axis] > 0,
                  "The client did not publish its native minimum size: " + repr(row))
        shrink = rect[axis + 2] - minimum[axis]
        far_room = work[axis] + work[axis + 2] - rect[axis] - rect[axis + 2]
        near_room = rect[axis] - work[axis]
        # Prefer shrinking from the far edge. If already at the native minimum,
        # use measured free space; a near edge can grow without moving off-screen.
        for edge, available, sign in (("far", shrink, -1), ("far", far_room, 1), ("near", near_room, -1)):
            if available >= 12:
                return edge, sign * min(48, available)
        raise AssertionError("No measurable on-screen resize is available on axis " + str(axis) + ": " + repr(row))

    def exercise_edges(self, scene):
        w.require(scene in ("manual-frame-roomy", "manual-frame-narrow", "manual-edge-roomy", "manual-edge-narrow"),
                  "Unknown private manual-frame scene")
        narrow = scene.endswith("-narrow")
        before = self.snapshot(scene + "-opening")
        self._check(before)
        scale = float(os.environ["QT_SCALE_FACTOR"])
        inset = max(1, round(3 * scale))
        rect = before["framePx"]
        start = [rect[0] + rect[2] // 2, rect[1] + rect[3] // 2]
        delta, expected, edges = [0, 0], list(rect), {}
        # When the native minimum consumes the available width, resize vertically.
        for axis in ((1,) if narrow else (0, 1)):
            edge, amount = self._resize_axis(before, axis)
            edges[str(axis)] = edge
            start[axis] = rect[axis] + (inset if edge == "near" else rect[axis + 2] - inset)
            delta[axis] = amount
            if edge == "near":
                expected[axis] += amount
                expected[axis + 2] -= amount
            else:
                expected[axis + 2] += amount
        self._record("resize-edges", scene=scene, edges=edges, nativeMinimumPx=before["minimumPx"])
        resized = self._gesture(scene + "-resize", before, start, delta, expected)
        w.require(abs(resized["framePx"][3] - rect[3]) >= 9,
                  "The vertical grip did not produce an independent native size change")
        if narrow:
            w.require(resized["framePx"][0] == rect[0] and resized["framePx"][2] == rect[2],
                      "The narrow vertical-edge gesture changed horizontal geometry")
            if scene == "manual-edge-narrow":
                rect = resized["framePx"]
                work = resized["workPx"]
                w.require(rect[2] == work[2] and work[:2] == [24, 24], "Expected a work-limited native width")
                start = [rect[0] + round(30 * scale), rect[1] + round(22 * scale)]
                expected = [rect[0] + 72, rect[1], *rect[2:]]
                return self._gesture(scene + "-title", resized, start, [72, 0], expected,
                                     title_move=True, settle_at_edge=True)
            return resized
        w.require(abs(resized["framePx"][2] - rect[2]) >= 9,
                  "The corner grip did not produce an independent native width change")
        rect, work = resized["framePx"], resized["workPx"]
        delta = []
        for axis, limit in ((0, 48), (1, 32)):
            low = rect[axis] - work[axis]
            high = work[axis] + work[axis + 2] - rect[axis] - rect[axis + 2]
            delta.append(min(limit, high) if high >= low else -min(limit, low))
        w.require(max(map(abs, delta)) >= 12, "No on-screen space remains for a genuine title move")
        # This label-side header point is the pilot's non-control title region;
        # unlike target clicks, it uses the launcher's explicit Qt scale stimulus.
        start = [rect[0] + round(30 * scale), rect[1] + round(22 * scale)]
        expected = [rect[0] + delta[0], rect[1] + delta[1], rect[2], rect[3]]
        moved = self._gesture(scene + "-title", resized, start, delta, expected, title_move=True)
        w.require(moved["framePx"][2:] == rect[2:], "The title move unexpectedly resized the client")
        return moved
