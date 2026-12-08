#!/usr/bin/env python3
"""Inner, disposable installed-Todo display acceptance; never a personal display.

Entry: python3 -B tests/todo_display/journey.py --worker --build-root BUILD
       --deps DEPS --artifacts RUN
Public entry: run-isolated.py --runner (the launcher owns namespace creation).

The launcher supplies TODO_DISPLAY_{SOURCE_ROOT,PRODUCT_ROOT,INSTALL_ROOT,
PLUGINS_ROOT,STATE_ROOT,NAMESPACE_PROOF,PREFS_PATH,XORG_ROOT,XORG,XRANDR,XORG_MODULES},
GXDE_TEST_XORG_LIBDIR, F050_RUN and the stock Authority environment. It supplies
private HOME/XDG directories, zh_CN.UTF-8, session/system D-Bus and installed
XDG_DATA_DIRS/PATH, but NO display, accessibility bus or launch capability.
Required tools: openbox, ip, xprop, xwininfo, xdotool, dbus-daemon; Python needs dbus and GI Gio.

All cases share one Xorg, namespace, authority, desktop PID and seeded manifest.
Only the seed writes desk.json; subsequent preference observations are read-only.
Geometry comes from RandR, the actual WM and AT-SPI, not injected Qt properties.
"""
from contextlib import ExitStack
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess as sp
import sys
import time
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from attachments.desktop import _Accessibility
from attachments.verify import line, require, stop
from d1.geometry_output_server import Outputs, run, until
from installed_entrypoints_x11 import gio_modules, installed_processes, process_identity
from todo_search_x11 import FOCUSABLE, TITLE_PATTERN, work_area
from authority import Authority

DESKTOP_ID = 'gxde-aios-todo.desktop'
ENDPOINT = '/api/gxde-todo/v1/users'
RECT_KEYS = ('x', 'y', 'width', 'height')
UNSENT = 'W8 synthetic display recovery draft - deliberately unsent'
EDITABLE = 1 << 7
FOCUSED = 1 << 12


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    text = json.dumps(value, ensure_ascii=False, indent=2)
    require(not re.search(r'dsh-auth-|[?&](?:token|secret|password)=|Bearer\s+\S+', text, re.I),
            'Refusing to persist authentication material')
    with path.open('x', encoding='utf-8') as stream:
        stream.write(text + '\n')


def inside(rect, space):
    x, y, w, h = rect
    sx, sy, sw, sh = space
    return w > 0 and h > 0 and sx <= x and sy <= y and x + w <= sx + sw and y + h <= sy + sh


def intersection(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    return [x, y, max(0, min(a[0] + a[2], b[0] + b[2]) - x),
            max(0, min(a[1] + a[3], b[1] + b[3]) - y)]


def integers(*command):
    return [int(value) for value in re.findall(r'-?\d+', run(*command).partition('=')[2])]


def active_outputs(raw):
    return {match[1]: [int(match[4]), int(match[5]), int(match[2]), int(match[3])]
            for match in re.finditer(r'^(\S+) connected (?:primary )?(\d+)x(\d+)([+-]\d+)([+-]\d+)\b', raw, re.M)}


def topology(xrandr):
    raw = run(xrandr, '--query')
    outputs = active_outputs(raw)
    work = list(work_area())
    current_desktop, = integers('xprop', '-root', '_NET_CURRENT_DESKTOP')
    return {'randrQuery': raw, 'randrMonitors': run(xrandr, '--listmonitors'),
            'rootGeometryPx': integers('xprop', '-root', '_NET_DESKTOP_GEOMETRY'),
            'currentDesktop': current_desktop, 'wmWorkAreaPx': work,
            'outputs': {name: {'nativePx': rect, 'workPx': intersection(rect, work)} for name, rect in outputs.items()},
            'workSource': 'Each native RandR output intersected with the current desktop WM _NET_WORKAREA',
            'testStrutUsed': False, 'rootWorkAreaPropertyWrittenByFixture': False}


def elf_receipt(pid, expected):
    proc = Path('/proc') / str(pid)
    image = proc / 'exe'
    require(image.resolve(strict=True) == expected.resolve(strict=True) and os.path.samefile(image, expected),
            'Process is not the supplied native executable')
    namespaces = {kind: os.readlink(proc / 'ns' / kind) for kind in ('user', 'mnt', 'pid', 'net', 'ipc', 'uts')}
    require(all(value == os.readlink('/proc/self/ns/' + kind) for kind, value in namespaces.items()),
            'Native process escaped the private namespaces')
    with image.open('rb') as stream:
        header = stream.read(20)
    require(header[:4] == b'\x7fELF' and header[4] in (1, 2) and header[5] in (1, 2), 'Native process is not ELF')
    byte_order = '<' if header[5] == 1 else '>'
    info = image.stat()
    return {'pid': pid, 'executable': str(image.resolve()), 'exeSha256': digest(image),
            'exeDevice': info.st_dev, 'exeInode': info.st_ino,
            'startTicks': int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19]),
            'elf': {'bits': 32 if header[4] == 1 else 64, 'type': struct.unpack_from(byte_order + 'H', header, 16)[0],
                    'machine': struct.unpack_from(byte_order + 'H', header, 18)[0]}, 'namespaces': namespaces}


def accessibility(stack, root):
    bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile',
                    '--address=unix:path=' + str(root / 'access-bus'), '--print-address=1'],
                   stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, bus)
    address = line(bus.stdout.fileno(), 5)
    require(address.startswith('unix:path=' + str(root / 'access-bus')), 'Not the private accessibility bus')
    os.environ.update(AT_SPI_BUS_ADDRESS=address, QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QT_ACCESSIBILITY='1')
    # This is accessibility discovery, not a forged geometry/workarea property.
    run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address)
    reader = _Accessibility()
    stack.callback(reader.close)
    return reader


def reap_child(pid):
    def exited():
        child, status = os.waitpid(pid, os.WNOHANG)
        return (status,) if child else None

    status, = until(exited, 'Installed desktop child did not exit', timeout=6)
    return os.waitstatus_to_exitcode(status)


def private_environment(args):
    env = os.environ
    source, product, install, state = (Path(env['TODO_DISPLAY_' + key]).resolve(strict=True)
                                      for key in ('SOURCE_ROOT', 'PRODUCT_ROOT', 'INSTALL_ROOT', 'STATE_ROOT'))
    require(product == HERE.parents[1] and product.parent == source, 'Worker source is not the registered mounted checkout')
    require(install == args.build_root.resolve(strict=True) / 'install', 'Installed payload is not the selected build')
    require(not any(env.get(key) for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS', 'GXDE_DSH_LAUNCH_URL')),
            'Refusing an inherited display or authority capability')
    proof_path = Path(env['TODO_DISPLAY_NAMESPACE_PROOF'])
    proof = json.loads(proof_path.read_bytes())
    for kind in ('user', 'mnt', 'pid', 'net', 'ipc', 'uts'):
        witness = proof['namespaces'][kind]
        require(witness['inner'] == os.readlink('/proc/self/ns/' + kind) and witness['inner'] != witness['outer'],
                'Missing private namespace witness: ' + kind)
    for key in ('HOME', 'DSH_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
        require(Path(env[key]).resolve(strict=True).is_relative_to(state), 'Profile escaped disposable state: ' + key)
    require(env.get('DBUS_SESSION_BUS_ADDRESS') == proof['sessionBusAddress']
            and env.get('DBUS_SYSTEM_BUS_ADDRESS') == proof['systemBusAddress'], 'Private D-Bus identity differs from isolation receipt')
    require(env.get('LANG') == env.get('LC_ALL') == 'zh_CN.UTF-8', 'The launcher must supply the private Chinese locale')
    require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Only isolated loopback is allowed')
    prefs = Path(env['TODO_DISPLAY_PREFS_PATH'])
    require(prefs == Path(env['XDG_DATA_HOME']) / 'GXDE/gxde-aios-desktop/desk/desk.json'
            and prefs.is_relative_to(state), 'Unexpected disposable DeskStore manifest path')
    app = install / 'bin/gxde-aios-desktop'
    require(app.is_file() and os.access(app, os.X_OK) and not installed_processes(app), 'Expected a cold installed desktop')
    require(not prefs.exists() and not prefs.is_symlink(), 'Never replace a pre-existing desk.json')
    for command in ('openbox', 'ip', 'xprop', 'xwininfo', 'xdotool', 'dbus-daemon'):
        require(shutil.which(command), 'Missing private-fixture dependency: ' + command)
    os.environ.update(QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1',
                      QT_SCREEN_SCALE_FACTORS='DUMMY0=1;DUMMY1=1', QT_AUTO_SCREEN_SCALE_FACTOR='0',
                      QT_ENABLE_HIGHDPI_SCALING='0', GTK_USE_PORTAL='0')
    return SimpleNamespace(source=source, install=install, state=state, prefs=prefs, app=app,
                           isolation={'file': str(proof_path), 'sha256': digest(proof_path), 'namespaces': proof['namespaces']})


class Journey:
    def __init__(self, args, paths, authority, reader, stack, result, seed):
        self.args, self.paths, self.host, self.reader = args, paths, authority, reader
        self.stack, self.result, self.seed = stack, result, seed
        self.pid = self.xid = None
        self.primary = None
        self.client_reads = 0
        self.baseline = None
        self.Gio, self.GLib, desktop_type = gio_modules()
        entries = [entry for entry in self.Gio.AppInfo.get_all() if entry.get_id() == DESKTOP_ID]
        require(len(entries) == 1 and isinstance(entries[0], desktop_type), 'Installed Todo desktop ID is missing or ambiguous')
        self.entry = entries[0]
        filename = paths.install / 'share/applications' / DESKTOP_ID
        require(Path(self.entry.get_filename()).resolve(strict=True) == filename and self.entry.should_show(),
                'Todo entry was not discovered from the installed application menu')
        by_id = desktop_type.new(DESKTOP_ID)
        require(by_id is not None and Path(by_id.get_filename()).resolve(strict=True) == filename,
                'Installed desktop-ID lookup and menu discovery disagree')
        keyfile = self.GLib.KeyFile()
        keyfile.load_from_file(str(filename), self.GLib.KeyFileFlags.NONE)
        require(keyfile.get_string('Desktop Entry', 'Exec') == 'gxde-aios-desktop --todo'
                and os.path.samefile(shutil.which(self.entry.get_executable()), paths.app),
                'Installed Todo entry does not resolve to the official payload')
        self.result['installedEntry'] = {'desktopId': DESKTOP_ID, 'file': str(filename), 'sha256': digest(filename),
                                         'exec': keyfile.get_string('Desktop Entry', 'Exec'), 'discoveredByGio': True}

    def same_primary(self):
        actual = process_identity(self.pid, self.paths.app)
        require(actual is not None and all(actual[key] == self.primary[key] for key in actual),
                'The primary desktop process changed or exited')
        require(set(installed_processes(self.paths.app)) == {self.pid}, 'A forwarded launch left another desktop process')
        return actual

    def visible_ids(self):
        child = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.pid),
                        '--name', TITLE_PATTERN], capture_output=True, text=True, timeout=3)
        require(child.returncode in (0, 1), 'Native Todo window query failed')
        ids = child.stdout.split()
        require(len(ids) <= 1, 'The primary process has duplicate visible Todo windows')
        return ids

    def activate(self, phase, *, cold=False):
        self.result['phase'] = phase
        context, receipts = self.Gio.AppLaunchContext(), []
        for key, value in self.host.launch_env().items():
            context.setenv(key, value)  # In memory only; never argv, a file or a log.

        def launched(_entry, pid, *_data):
            receipts.append(int(pid))

        flags = self.GLib.SpawnFlags
        accepted = self.entry.launch_uris_as_manager([], context,
            flags.SEARCH_PATH | flags.DO_NOT_REAP_CHILD | flags.STDOUT_TO_DEV_NULL | flags.STDERR_TO_DEV_NULL,
            None, None, launched, None)
        require(accepted and len(receipts) == 1 and receipts[0] > 1, 'Gio did not produce one real launch PID')
        launch_pid = receipts[0]
        transient = process_identity(launch_pid, self.paths.app)
        forwarder_code = None
        if cold:
            self.pid = launch_pid
            self.primary = until(lambda: process_identity(self.pid, self.paths.app), 'Gio cold PID is not the installed ELF')
            self.stack.callback(self.cleanup)
            self.result['desktop'] = elf_receipt(self.pid, self.paths.app)
            argv = (Path('/proc') / str(self.pid) / 'cmdline').read_bytes().split(b'\0')[:-1]
            require(len(argv) == 2 and Path(os.fsdecode(argv[0])).name == self.paths.app.name and argv[1] == b'--todo',
                    'The installed entry did not execute its Todo action')
            self.result['desktop']['argv'] = [os.fsdecode(arg) for arg in argv]
            environment = (Path('/proc') / str(self.pid) / 'environ').read_bytes().split(b'\0')
            for key in ('HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'DISPLAY', 'XAUTHORITY', 'AT_SPI_BUS_ADDRESS', 'QT_QPA_PLATFORM', 'QT_SCALE_FACTOR'):
                require(os.fsencode(key + '=' + os.environ[key]) in environment, 'Desktop did not inherit the attested private environment: ' + key)
        else:
            require(launch_pid != self.pid, 'Expected a real single-instance forwarding launch')
            forwarder_code = reap_child(launch_pid)
            require(forwarder_code == 0, 'Installed Todo forwarder exited with ' + str(forwarder_code))
            self.same_primary()
        ids = until(self.visible_ids, 'The installed Todo ID did not map the primary window')
        xid = ids[0]
        if self.xid is not None:
            require(xid == self.xid, 'Todo unexpectedly replaced its native window on hide/reopen')
        self.xid = xid
        self.result['launches'].append({'phase': phase, 'desktopId': DESKTOP_ID, 'gioLaunchedPid': launch_pid,
                                       'forwarderExitCode': forwarder_code,
                                       'primaryPid': self.pid, 'xid': self.xid, 'transientProcIdentity': transient,
                                       'transientProcNote': None if transient else 'No ELF identity sampled at the initial PID lookup'})

    def native(self, *, visible=True):
        raw = run('xwininfo', '-id', self.xid)
        mapped = 'Map State: IsViewable' in raw
        require(not visible or mapped, 'Todo is not mapped')
        require('Override Redirect State: no' in raw, 'Todo is not managed by the private WM')
        require(integers('xprop', '-id', self.xid, '_NET_WM_PID') == [self.pid], 'Todo XID changed its native owner')
        client = [int(re.search(r'^\s*' + field + r':\s*(-?\d+)', raw, re.M)[1])
                  for field in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        extents = integers('xprop', '-id', self.xid, '_NET_FRAME_EXTENTS')
        require(not visible or len(extents) == 4, 'WM frame extents are unavailable')
        frame = None
        if len(extents) == 4:
            left, right, top, bottom = extents
            require(min(extents) >= 0, 'Invalid WM frame extents')
            frame = [client[0] - left, client[1] - top, client[2] + left + right, client[3] + top + bottom]
        state = run('xprop', '-id', self.xid, '_NET_WM_STATE')
        return {'pid': self.pid, 'xid': self.xid, 'mapped': mapped, 'clientPx': client, 'framePx': frame,
                'frameExtentsPx': extents, 'wmState': state, 'above': '_NET_WM_STATE_ABOVE' in state,
                'nativeTitle': run('xprop', '-id', self.xid, '_NET_WM_NAME')}

    def controls(self):
        nodes = [node for node in self.reader.nodes(self.pid) if node.visible]
        buttons = [node for node in self.reader.nodes(self.pid, role='push button') if node.visible]
        labels = {'title': '待办', 'actions': '待办窗口操作', 'hide': '隐藏待办窗口', 'new': '新建待办',
                  'input': '新的待办内容', 'add': '添加'}
        self.result['controlReadback'] = {'visibleCount': len(nodes), 'expected': {
            name: [{'states': n.states, 'interfaces': sorted(n.interfaces), 'rectPx': list(n.rect)}
                   for n in nodes if n.name == name] for name in labels.values()}}
        fields = {}
        for key, name in labels.items():
            if key in ('actions', 'hide', 'new'):
                matches = [node for node in buttons if node.name == name and node.states & FOCUSABLE]
            else:
                matches = [node for node in nodes if node.name == name]
            require(len(matches) <= 1, 'Ambiguous accessible Todo control: ' + name)
            if not matches and key in ('input', 'add'):
                continue
            if not matches:
                return None
            node = matches[0]
            if key in ('actions', 'hide', 'new') and (not node.enabled or 'Action' not in node.interfaces):
                return None
            if key == 'input' and (not node.enabled or not (node.states & EDITABLE) or 'Text' not in node.interfaces):
                return None
            fields[key] = {'name': node.name, 'text': node.text, 'rectPx': list(node.rect), 'states': node.states,
                           'enabled': node.enabled, 'focused': bool(node.states & FOCUSED), 'interfaces': sorted(node.interfaces)}
        if ('input' in fields) != ('add' in fields):
            return None
        return fields

    def preferences(self):
        require(self.paths.prefs.is_file() and not self.paths.prefs.is_symlink(), 'Preference manifest disappeared or became a link')
        with self.paths.prefs.open('rb') as stream:
            raw = stream.read()
            identity = os.fstat(stream.fileno())
        value = json.loads(raw)
        require(type(value.get('todoOnTop')) is bool and value['todoOnTop'] is self.seed['todoOnTop'], 'Topmost preference changed')
        preserved = {key: item for key, item in value.items() if key != 'todoGeometry'}
        expected = {key: item for key, item in self.seed.items() if key != 'todoGeometry'}
        require(preserved == expected, 'Geometry persistence changed unrelated top-level metadata')
        geometry = value['todoGeometry']
        require({key: item for key, item in geometry.items() if key not in RECT_KEYS}
                == {key: item for key, item in self.seed['todoGeometry'].items() if key not in RECT_KEYS},
                'Geometry persistence discarded an unknown nested field')
        require(all(type(geometry.get(key)) is int for key in RECT_KEYS), 'Saved rectangle is not integral')
        return {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'document': value,
                'fileIdentity': [identity.st_dev, identity.st_ino, identity.st_mtime_ns],
                'clientRect': [geometry[key] for key in RECT_KEYS], 'coordinates': 'absolute global, not output-relative'}

    def settled(self, reason, *, output=None):
        stable_since, previous = time.monotonic(), None

        def sample():
            nonlocal stable_since, previous
            native, controls, prefs = self.native(), self.controls(), self.preferences()
            layout = topology(self.args.xrandr)
            contained = [name for name, row in layout['outputs'].items() if inside(native['framePx'], row['workPx'])]
            value = {'native': native, 'controls': controls, 'preferences': prefs, 'layout': layout, 'containedOutput': contained}
            self.result['lastObservation'] = value
            good = (controls is not None and len(contained) == 1 and (output is None or contained == [output])
                    and native['above'] == self.seed['todoOnTop'] and prefs['clientRect'] == native['clientPx'])
            if good:
                work = layout['outputs'][contained[0]]['workPx']
                good = all(inside(field['rectPx'], native['framePx']) and inside(field['rectPx'], work) for field in controls.values())
            signature = (native['clientPx'], native['framePx'], prefs['sha256'], contained)
            if not good or signature != previous:
                previous, stable_since = signature, time.monotonic()
                return None
            return value if time.monotonic() - stable_since >= .45 else None

        return until(sample, reason, timeout=8)

    def observation(self, phase, *, fresh_client=False, supplied=None):
        def read():
            value = supplied if supplied is not None else self.host.observations(phase)
            require(value['postCount'] == 0 and value['writes'] == [] and value['pendingPosts'] == 0
                    and value['pendingReplies'] == 0 and value['pendingGets'] == 0, 'A Todo POST or unfinished request crossed the phase')
            require(value['observer'] == {'method': 'GET', 'path': ENDPOINT, 'http': 200, 'authenticated': True},
                    'Phase lacks the native authenticated observer GET')
            require(value['snapshot']['items'] == value['disk']['items'], 'Authority GET and durable rows disagree')
            for receipt in value['gets']:
                source = receipt.get('source')
                admitted = receipt.get('http') == 200 if source in ('client', 'observer') else (
                    source == 'probe' and receipt.get('http') in (401, 403, 302, 303))
                require(receipt['method'] == 'GET' and receipt['path'] == ENDPOINT and admitted
                        and receipt.get('completedAt') and receipt.get('aborted') is False,
                        'A real Todo GET violated native authenticated/unauthenticated admission')
            for source in ('client', 'observer', 'probe'):
                require(value[source + 'GetCount'] == sum(row['source'] == source for row in value['gets']),
                        'Native GET count differs from the complete transport ledger')
            require(value['clientGetCount'] >= self.client_reads, 'Native client GET count went backwards')
            if fresh_client and value['clientGetCount'] <= self.client_reads:
                return None
            return value

        value = until(read, 'No new admitted desktop Todo GET after activation', timeout=8)
        invariant = {key: value[key] for key in ('pid', 'origin', 'snapshot', 'disk', 'sessions')}
        if self.baseline is None:
            require(not value['snapshot']['items'] and value['snapshot']['owner']['namespace'] == 'user',
                    'Expected an authentic virgin user Todo authority')
            self.baseline = invariant
        else:
            require(invariant == self.baseline, 'Authority identity, durable digest, rows or native sessions changed')
        fresh = value['clientGetCount'] > self.client_reads
        self.client_reads = value['clientGetCount']
        return {key: value[key] for key in ('pid', 'snapshot', 'disk', 'observer', 'gets', 'writes', 'postCount',
                                           'clientGetCount', 'observerGetCount', 'probeGetCount')} | {
            'authorityUnchanged': True, 'newClientReadSincePreviousPhase': fresh,
            'clientAdmissionEvidence': 'Completed source=client HTTP 200 at the exact native admitted Todo GET route; transport receipt is not PID attribution'}

    def record_phase(self, name, *, sample=None, hidden=False, fresh_client=False, extra=None):
        self.result['phase'] = name
        authority = self.observation(name, fresh_client=fresh_client)
        value = {'phase': name, 'monotonicNs': time.monotonic_ns(), 'authority': authority,
                 'primary': self.same_primary(), 'preferences': self.preferences()}
        if sample is not None:
            value.update(sample)
        else:
            value.update(native=self.native(visible=not hidden), layout=topology(self.args.xrandr))
        if extra:
            value.update(extra)
        filename = f'{len(self.result["phases"]):02d}-{name}.json'
        save(self.args.artifacts / filename, value)
        self.result['phases'].append(filename)
        self.result.pop('lastObservation', None)
        return value

    def drag_to_secondary_boundary(self, prior):
        native, fields = prior['native'], prior['controls']
        work = prior['layout']['outputs']['DUMMY1']['workPx']
        fx, fy, fw, fh = native['framePx']
        target = [work[0] + work[2] - fw, work[1] + work[3] - fh]
        title, actions = fields['title']['rectPx'], fields['actions']['rectPx']
        start = [actions[0] - 10, title[1] + title[3] // 2]
        require(title[0] + title[2] < start[0] < actions[0] and inside([*start, 1, 1], native['clientPx']),
                'No actual draggable title gap is available')
        delta = [target[0] - fx, target[1] - fy]
        require(delta != [0, 0], 'Boundary gesture must actually move the native window')
        run('xdotool', 'mousemove', *start, 'mousedown', 1)
        try:
            time.sleep(.08)
            for step in range(1, 9):
                run('xdotool', 'mousemove', '--sync', start[0] + delta[0] * step // 8, start[1] + delta[1] * step // 8)
                time.sleep(.02)
        finally:
            run('xdotool', 'mouseup', 1)
        moved = self.settled('Physical title drag did not settle on the second output', output='DUMMY1')
        require(moved['native']['framePx'] == target + [fw, fh], 'WM did not place the actual full frame at the requested native right/bottom boundary')
        return moved

    def hide(self, method):
        self.result['phase'] = 'hiding-' + method
        if method == 'control':
            field = until(self.controls, 'Todo hide control unavailable')['hide']['rectPx']
            run('xdotool', 'mousemove', field[0] + field[2] // 2, field[1] + field[3] // 2, 'click', 1)
        else:
            require(method == 'Escape', 'Unknown real hide action')
            run('xdotool', 'windowactivate', '--sync', self.xid, 'key', '--clearmodifiers', 'Escape')
        until(lambda: not self.visible_ids(), 'The real Todo hide action did not unmap the window')
        self.same_primary()
        require(not self.native(visible=False)['mapped'], 'Hidden Todo remained mapped')

    def cleanup(self):
        if self.primary is None or process_identity(self.pid, self.paths.app) != self.primary:
            return
        os.kill(self.pid, signal.SIGTERM)
        end = time.monotonic() + 4
        while process_identity(self.pid, self.paths.app) == self.primary and time.monotonic() < end:
            time.sleep(.05)
        if process_identity(self.pid, self.paths.app) == self.primary:
            os.kill(self.pid, signal.SIGKILL)

    def shutdown(self):
        self.same_primary()
        os.kill(self.pid, signal.SIGTERM)
        code = reap_child(self.pid)
        require(code in (0, -signal.SIGTERM), 'Unexpected desktop teardown status: ' + str(code))
        self.result['desktopExit'] = {'pid': self.pid, 'sentSignal': 'SIGTERM', 'waitpidReturnCode': code,
                                      'method': 'supervised termination after observations, not a GUI quit'}

    def run(self):
        self.observation('before-cold-launch')
        self.activate('cold-installed-ID', cold=True)
        cold = self.settled('Cold installed Todo did not restore its contained frame on the seeded output', output='DUMMY1')
        require(cold['native']['clientPx'][:2] == [self.seed['todoGeometry'][key] for key in ('x', 'y')],
                'Cold launch did not restore the seeded absolute native origin')
        self.record_phase('cold-installed-ID', sample=cold, fresh_client=True)
        moved = self.drag_to_secondary_boundary(cold)
        require(moved['preferences']['sha256'] != cold['preferences']['sha256'],
                'Physical title drag did not change the persisted rectangle')
        ox, oy, _, _ = moved['layout']['outputs']['DUMMY1']['nativePx']
        relative = [moved['native']['clientPx'][0] - ox, moved['native']['clientPx'][1] - oy]
        require(ox != 0 and moved['preferences']['clientRect'][:2] != relative, 'Absolute placement was confused with an output-relative offset')
        self.record_phase('secondary-right-bottom', sample=moved, extra={'outputRelativeClientOriginPx': relative,
                          'storedAbsoluteClientOrigin': moved['preferences']['clientRect'][:2], 'gesture': 'physical Todo title drag'})
        before = moved['native']['framePx']
        preference_digest = moved['preferences']['sha256']
        self.hide('control')
        self.record_phase('hidden-unchanged-layout', hidden=True, extra={'hideMethod': 'actual accessible hide control'})
        self.activate('unchanged-installed-ID')
        control = self.settled('Contained control did not reopen on its original output', output='DUMMY1')
        require(control['native']['framePx'] == before and control['native']['clientPx'] == moved['native']['clientPx'],
                'A fully usable right/bottom-boundary frame moved on reactivation')
        require(control['preferences']['sha256'] == preference_digest, 'No-move control rewrote preference bytes')
        self.record_phase('unchanged-installed-ID', sample=control, fresh_client=True,
                          extra={'unchangedPosition': {'beforeFramePx': before, 'afterFramePx': control['native']['framePx'],
                                                       'exact': True, 'tolerancePx': 0, 'focusOrMoveRepairUsed': False}})
        self.hide('Escape')
        self.record_phase('hidden-before-output-loss', hidden=True, extra={'hideMethod': 'actual Todo Escape shortcut'})
        run(self.args.xrandr, '--output', 'DUMMY1', '--off', '--output', 'DUMMY0', '--primary', '--mode', 'A1600', '--pos', '0x0', '--fb', '1600x1000')

        def surviving_layout():
            value = topology(self.args.xrandr)
            return value if (set(value['outputs']) == {'DUMMY0'} and value['rootGeometryPx'] == [1600, 1000]
                             and value['outputs']['DUMMY0']['workPx'] == [0, 0, 1600, 1000]) else None

        reduced = until(surviving_layout, 'Native RandR/WM readback did not remove the previously occupied output')
        require(not any(inside(before, row['workPx']) for row in reduced['outputs'].values()), 'The previous native slot is still usable')
        require(self.preferences()['sha256'] == preference_digest, 'Hidden output change wrote an unexposed placement')
        self.record_phase('hidden-output-removed', hidden=True,
                          extra={'lostOutput': 'DUMMY1', 'oldNativeFramePx': before, 'oldSlotContainedInSurvivingWork': False,
                                 'nativeOutputReadback': reduced})
        self.activate('recovered-installed-ID')
        recovered = self.settled('Reactivated Todo did not recover its full frame and actual controls', output='DUMMY0')
        require(recovered['native']['framePx'] != before and recovered['preferences']['sha256'] != preference_digest,
                'Recovery did not relocate and durably save the invalid native slot')
        require(recovered['preferences']['fileIdentity'] != control['preferences']['fileIdentity'],
                'Expected a new on-disk geometry record after recovery')
        self.record_phase('recovered-installed-ID', sample=recovered, fresh_client=True,
                          extra={'samePrimaryPid': self.pid, 'sameXid': self.xid, 'fullFrameAndControlsContained': True})
        run('xdotool', 'key', '--clearmodifiers', 'ctrl+n')
        opened = self.settled('Explicit quick entry did not fit the recovered output', output='DUMMY0')
        require('input' in opened['controls'] and opened['controls']['input']['focused'],
                'Ctrl+N did not expose and focus the recovered quick entry')
        run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', UNSENT)

        def typed():
            fields = self.controls()
            return fields if (fields and 'input' in fields and fields['input']['text'] == UNSENT
                              and fields['input']['focused'] and fields['add']['enabled']) else None

        actual = until(typed, 'Actual recovered input did not receive the unsent physical keystrokes')
        typed_sample = self.settled('Typing displaced the recovered frame or its accessible controls', output='DUMMY0')
        require(typed_sample['native']['framePx'] == opened['native']['framePx'], 'Typing unexpectedly moved the explicit quick-entry frame')
        self.record_phase('typed-not-submitted', sample=typed_sample,
                          extra={'inputRead': actual['input'], 'syntheticUnsentText': UNSENT, 'submitGestureSent': False})
        self.hide('control')
        self.record_phase('final-hidden-read-only', hidden=True)
        self.result['checks'] = {'twoRealRandROutputs': True, 'differentNativeWorkRectangles': True,
                                 'absoluteNonzeroOrigin': True, 'rightBottomNoMoveExact': True,
                                 'hiddenOccupiedOutputRemoved': True, 'samePrimaryPidAndXid': True,
                                 'fullFrameAndActualControlsRecovered': True, 'physicalUnsentInputReadBack': True,
                                 'preferenceFileAndNativeRectMatched': True, 'unknownFieldsAndTopmostPreserved': True,
                                 'authorityAndDiskDigestUnchanged': True, 'todoPosts': 0}
        self.shutdown()


def worker(args):
    os.umask(0o077)
    run_root = args.artifacts.resolve(strict=True)
    args.artifacts = run_root / 'journey'
    args.artifacts.mkdir(mode=0o700)
    result = {'status': 'failed', 'fixture': 'installed Todo private RandR journey', 'physicalHardwareClaim': False,
              'launches': [], 'phases': [], 'phase': 'private-environment'}
    exit_code = 1
    try:
        paths = private_environment(args)
        result['isolation'] = paths.isolation
        result['preferenceWritesByFixture'] = 'One virgin seed before the desktop starts; no live overwrite'
        args.xorg = Path(os.environ['TODO_DISPLAY_XORG']).resolve(strict=True)
        args.xrandr = Path(os.environ['TODO_DISPLAY_XRANDR']).resolve(strict=True)
        args.modules = Path(os.environ['TODO_DISPLAY_XORG_MODULES']).resolve(strict=True)
        private_lib = Path(os.environ['GXDE_TEST_XORG_LIBDIR']).resolve(strict=True)
        xorg_root = Path(os.environ['TODO_DISPLAY_XORG_ROOT']).resolve(strict=True)
        require(all(path.is_relative_to(xorg_root) for path in (args.xorg, args.xrandr, args.modules, private_lib)),
                'Xorg, RandR, modules and library directory must come from the selected lane payload')
        with args.xrandr.open('rb') as stream:
            require(stream.read(4) == b'\x7fELF', 'Selected xrandr must be a native ELF executable')
        result['xrandr'] = {'path': str(args.xrandr), 'sha256': digest(args.xrandr)}
        root = paths.state / 'todo-display-x11'
        root.mkdir(mode=0o700)
        with ExitStack() as stack:
            result['phase'] = 'private-Xorg'
            outputs = Outputs(args, root, stack)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.connect(b'\0/tmp/.X11-unix/X' + os.environ['DISPLAY'][1:].encode())
                xpid, _, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            result['xorg'] = elf_receipt(xpid, args.xorg)
            server_env = (Path('/proc') / str(xpid) / 'environ').read_bytes().split(b'\0')
            require(os.fsencode('LD_LIBRARY_PATH=' + str(private_lib)) in server_env, 'Xorg did not receive the lane-local library directory')
            mapped = [row.split(maxsplit=5) for row in (Path('/proc') / str(xpid) / 'maps').read_text().splitlines()]
            dummy = {Path(row[5]) for row in mapped if len(row) == 6 and Path(row[5]).name == 'dummy_drv.so'}
            require(len(dummy) == 1 and next(iter(dummy)).is_relative_to(args.modules), 'Xorg did not load the selected real dummy driver')
            module = next(iter(dummy))
            result['xorg'].update(dummyModule={'path': str(module), 'sha256': digest(module)}, libraryDirectory=str(private_lib))
            # A native feasibility probe is not reported as negative-coordinate
            # journey coverage: xrandr may normalize a requested negative origin.
            probe = sp.run([str(args.xrandr), '--output', 'DUMMY0', '--pos', '0x0',
                            '--output', 'DUMMY1', '--pos', '-2048x0'], capture_output=True, text=True, timeout=5)
            queried = run(args.xrandr, '--query')
            save(args.artifacts / 'negative-origin-probe.json', {'requestedDUMMY1OriginPx': [-2048, 0], 'exitCode': probe.returncode,
                 'stdout': probe.stdout, 'stderr': probe.stderr, 'nativeReadback': queried, 'activeNativeRects': active_outputs(queried),
                 'usedForJourney': False, 'note': 'Requested coordinates and native readback are distinct; no synthetic relative offset is called native negative coverage'})
            outputs.layout(reversed_order=False, dense=False)
            def initial_layout():
                row = topology(args.xrandr)
                return row if set(row['outputs']) == {'DUMMY0', 'DUMMY1'} else None

            layout = until(initial_layout, 'Two real independent native outputs are required')
            require(layout['outputs']['DUMMY1']['nativePx'][0] != 0
                    and layout['outputs']['DUMMY0']['workPx'] != layout['outputs']['DUMMY1']['workPx']
                    and all(min(row['workPx'][2:]) > 0 for row in layout['outputs'].values()),
                    'Need different actual work geometries and a nonzero native origin')
            save(args.artifacts / 'initial-outputs.json', layout)
            reader = accessibility(stack, root)
            seed = {'version': 1, 'items': [], 'todoOnTop': True,
                    'todoGeometry': {'x': layout['outputs']['DUMMY1']['workPx'][0] + 280, 'y': 140, 'width': 320, 'height': 160,
                                     'futurePlacement': {'version': 7, 'anchor': [-17, 29], 'opaque': {'keep': True, 'tag': 'synthetic'}}},
                    'unrelatedFixtureMetadata': {'version': 4, 'label': 'disposable-display-proof', 'values': [False, 23, {'preserve': 'exact'}]}}
            paths.prefs.parent.mkdir(parents=True, mode=0o700)
            save(paths.prefs, seed)
            save(args.artifacts / 'seed.json', {'document': seed, 'sha256': digest(paths.prefs), 'beforeProductStarted': True})
            authority = stack.enter_context(Authority(paths.source, args.deps, paths.state, Path(os.environ['F050_RUN'])))
            result['authorityProcess'] = elf_receipt(authority.process.pid, args.deps / 'node_modules/node/bin/node')
            journey = Journey(args, paths, authority, reader, stack, result, seed)
            journey.run()
            result['phase'] = 'native-authority-shutdown'
            authority.close()
            final = journey.observation('native-authority-final', supplied=authority.final_observation)
            save(args.artifacts / 'final-authority.json', final)
            require(authority.exit_code == 0, 'Native authority did not exit normally')
            result['authorityExit'] = {'pid': authority.process.pid, 'exitCode': authority.exit_code, 'postCount': final['postCount']}
        result.update(status='passed', phase='complete')
        exit_code = 0
    except Exception as error:
        # Native protocol errors are already capability-safe. Do not emit an
        # arbitrary exception repr, argv/environment, locals or traceback.
        message = str(error) if isinstance(error, AssertionError) else 'Worker operation failed; inspect the last phase and native diagnostics'
        message = re.sub(r'https?://\S+|dsh-auth-\S+|(?:[?&](?:token|secret|password)=)\S+|Bearer\s+\S+', '[authentication omitted]', message, flags=re.I)
        result['failure'] = {'type': type(error).__name__, 'check': message}
    finally:
        result['workerExitCode'] = exit_code
        save(args.artifacts / 'result.json', result)
    print(('PASS' if exit_code == 0 else 'FAIL') + ': installed Todo display journey; result.json records native observations', flush=True)
    return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', action='store_true', required=True)
    parser.add_argument('--build-root', type=Path, required=True)
    parser.add_argument('--deps', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    return worker(parser.parse_args())


if __name__ == '__main__':
    raise SystemExit(main())
