#!/usr/bin/env python3
"""Private real-Qt balance checks with boolean-only observations and no screenshots."""
import argparse
from contextlib import ExitStack
from http.client import HTTPConnection
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from attachments.desktop import _CHECKED, _Desktop, _run
from balance_observation import (PrivacyGuard, collect_sample, make_decision, validate_decision, write_decision,
                                 capture_window_baseline, find_opened_window, _SHOWING, _VISIBLE, _ACCESSIBLE, _PROPERTIES)
from balance_refresh import RefreshWitness, RefreshRefused, locate_refresh, activate_refresh, _operable

ROOT = Path('/mnt/run/balance')
NAMESPACES = ('net', 'mnt', 'pid')
PHASES = ('nonzero', 'zero', 'refused', 'unsupported', 'missing')
TITLE = '账户余额'
VALUES = {
    'unqueried': {'deepseek': '未查询，请显式查询', 'gateway': '未查询，请显式查询'},
    'nonzero': {'deepseek': '12.34 CNY', 'gateway': '7.5 USD'},
    'zero': {'deepseek': '0 CNY', 'gateway': '0 USD'},
    'refused': {'deepseek': '查询失败（HTTP 403）', 'gateway': '查询失败（HTTP 403）'},
    'unsupported': {'deepseek': '不支持此余额接口（HTTP 404）', 'gateway': '不支持此余额接口（HTTP 405）'},
    'missing': {'deepseek': '未配置', 'gateway': '未配置'},
}
LABELS = {'deepseek': 'DeepSeek 余额', 'gateway': '中转余额'}


class SafeAbort(Exception):
    """Fixed failure only: never embed an input, node, command reply or exception."""


def need(condition):
    if not condition:
        raise SafeAbort()


def contained(path, parent):
    return path != parent and path.is_relative_to(parent)


def inside(rect, area):
    x, y, width, height = rect
    return width > 0 and height > 0 and x >= area[0] and y >= area[1] and x + width <= area[2] and y + height <= area[3]


def private_directory(path):
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    need(path.resolve() == path)


def isolated():
    need(os.environ.get('M9_LANE') == '/mnt' and os.environ.get('HOME') == os.environ.get('M9_TEST_HOME'))
    for name in NAMESPACES:
        current = os.readlink('/proc/self/ns/' + name)
        need(current != os.environ.get('GXDE_DISTRIBUTION_OUTER_' + name.upper()))
        if name == 'pid':
            need(current == os.readlink('/proc/1/ns/pid'))
    links = json.loads(_run('ip', '-j', 'link', 'show'))
    need(len(links) == 1 and links[0]['ifname'] == 'lo' and 'UP' in links[0]['flags'])


def bounded_line(fd, timeout=12, limit=4096):
    deadline = time.monotonic() + timeout
    data = bytearray()
    while b'\n' not in data:
        need(select.select([fd], [], [], max(0, deadline - time.monotonic()))[0])
        chunk = os.read(fd, min(4096, limit + 1 - len(data)))
        need(chunk and len(data) + len(chunk) <= limit)
        data.extend(chunk)
    need(data.index(10) == len(data) - 1)
    return bytes(data[:-1])


def stop(child):
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except sp.TimeoutExpired:
            child.kill()
            child.wait(timeout=3)


def private_display(stack):
    # The X11 cookie is sealed anonymous RAM, not a named credential file.
    auth = os.memfd_create('gxde-balance-xauth', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, auth)
    os.fchmod(auth, 0o600)
    def field(value):
        return struct.pack('!H', len(value)) + value
    cookie = secrets.token_bytes(16)
    os.write(auth, struct.pack('!H', 65535) + field(b'') + field(b'') + field(b'MIT-MAGIC-COOKIE-1') + field(cookie))
    del cookie
    seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
    fcntl.fcntl(auth, fcntl.F_ADD_SEALS, seals)
    auth_path = '/proc/' + str(os.getpid()) + '/fd/' + str(auth)
    display = sp.Popen(['Xvfb', '-displayfd', '1', '-auth', auth_path, '-nolisten', 'tcp', '-nolock',
                        '-screen', '0', '1600x1000x24', '-dpi', '96', '-noreset'],
                       stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, display)
    number = bounded_line(display.stdout.fileno(), 16, 64).decode('ascii')
    need(number.isdecimal())
    os.environ.update(DISPLAY=':' + number, XAUTHORITY=auth_path, GXDE_ATTACHMENT_XVFB_PID=str(display.pid))
    sp.run(['xdpyinfo'], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)
    wm = sp.Popen(['openbox', '--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    stack.callback(stop, wm)
    deadline = time.monotonic() + 4
    while 'window id #' not in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
        need(wm.poll() is None and time.monotonic() < deadline)
        time.sleep(.04)
    bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile',
                    '--address=unix:path=' + str(ROOT / 'access-bus'), '--print-address=1'],
                   stdout=sp.PIPE, stderr=sp.DEVNULL)
    stack.callback(stop, bus)
    address = bounded_line(bus.stdout.fileno(), 4, 1024).decode('ascii')
    need(address.startswith('unix:path=' + str(ROOT / 'access-bus')))
    os.environ.update(AT_SPI_BUS_ADDRESS=address, QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1')
    sp.run(['xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address],
           check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=4)


def attest_display():
    display = re.fullmatch(r':([0-9]+)(?:\.0)?', os.environ.get('DISPLAY', ''))
    pid = os.environ.get('GXDE_ATTACHMENT_XVFB_PID', '')
    need(display is not None and pid.isdecimal())
    process = Path('/proc') / pid
    need((process / 'exe').resolve(strict=True).name == 'Xvfb')
    need(os.readlink(process / 'ns/net') == os.readlink('/proc/self/ns/net'))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.connect(b'\0/tmp/.X11-unix/X' + display.group(1).encode())
        owner, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        need(owner == int(pid) and uid == os.getuid())
    argv = (process / 'cmdline').read_bytes().split(b'\0')
    auth = os.environ['XAUTHORITY']
    need(b'-auth' in argv and os.fsdecode(argv[argv.index(b'-auth') + 1]) == auth)
    match = re.fullmatch(r'/proc/([0-9]+)/fd/([0-9]+)', auth)
    need(match is not None and os.readlink('/proc/' + match[1] + '/ns/mnt') == os.readlink('/proc/self/ns/mnt'))
    descriptor = os.open(auth, os.O_RDONLY)
    try:
        info = os.fstat(descriptor)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
        required = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
        need(fcntl.fcntl(descriptor, fcntl.F_GET_SEALS) & required == required)
    finally:
        os.close(descriptor)


def unauthenticated_control(url):
    for method, path, body in (
        ('GET', '/dsh-go/v1/views/gxde-plugin-balance/balance', None),
        ('POST', '/dsh-go/v1/invoke', json.dumps({'v': 1, 'pkg': 'gxde-plugin-balance', 'id': 'balance',
                                               'surface': 'panel', 'action': 'query', 'scope': {}, 'value': {}})),
    ):
        connection = HTTPConnection(url.hostname, url.port, timeout=5)
        try:
            connection.request(method, path, body, {'Content-Type': 'application/json'} if body else {})
            response = connection.getresponse()
            need(response.status == 401)
            response.read(4096)
        finally:
            connection.close()


def seal_observer_files():
    # After setup the observer has no reason to create, mutate or rename a file.
    def audit(event, args):
        if event == 'open':
            mode, flags = args[1], args[2]
            writing = isinstance(mode, str) and any(value in mode for value in 'wax+')
            writing |= isinstance(flags, int) and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            if writing:
                raise SafeAbort()
        elif event in ('os.rename', 'os.remove', 'os.rmdir', 'os.truncate', 'os.link', 'os.symlink'):
            raise SafeAbort()
    sys.addaudithook(audit)


def control(op, phase=None):
    request = {'op': op}
    if phase is not None:
        need(phase in PHASES[1:])
        request['phase'] = phase
    os.write(int(os.environ['GXDE_BALANCE_COMMAND_FD']), (json.dumps(request) + '\n').encode('ascii'))
    result = json.loads(bounded_line(int(os.environ['GXDE_BALANCE_REPLY_FD']), 15, 64))
    need(isinstance(result, dict) and set(result) == {'ok'} and (type(result['ok']) is bool or result['ok'] is None))
    return result['ok']


def host_ready(op='check'):
    deadline = time.monotonic() + 12
    while True:
        ready = control(op)
        if ready is True:
            return
        need(ready is None and time.monotonic() < deadline)
        time.sleep(.05)


def main_window(ui, null):
    def owned():
        found = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(ui.main.pid), '--name', '.'],
                       stdout=sp.PIPE, stderr=null, text=True, timeout=3)
        windows = [xid for xid in found.stdout.split()
                   if '_NET_WM_WINDOW_TYPE_NORMAL' in _run('xprop', '-id', xid, '_NET_WM_WINDOW_TYPE')]
        need(len(windows) <= 1)
        return windows[0] if windows else None
    xid = ui.wait('owned main window', owned)
    need(_run('xdotool', 'getwindowpid', xid) == str(ui.main.pid))
    _run('xdotool', 'windowsize', '--sync', xid, 1450, 920,
         'windowmove', '--sync', xid, 12, 25, 'windowraise', xid, 'windowfocus', '--sync', xid)
    geometry = _run('xwininfo', '-id', xid)
    x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                         for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    return x, y, x + width, y + height


def enable_balance(ui):
    ui.open_desktop_route('Desktop menu', 'Extensions')
    ui.find('Community extensions')
    def settings():
        access = ui.accessibility
        owner = access._root(ui.main.pid)
        if owner is None:
            return None
        windows = []
        # GXSettingsDialog is an owned top-level window, not the old Popup dialog.
        for child_bus, child_path in access._call(*owner, 'org.a11y.atspi.Accessible', 'GetChildren'):
            bus, path = str(child_bus) or owner[0], str(child_path)
            if bus != owner[0]:
                continue
            name = access._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', 'org.a11y.atspi.Accessible', 'Name')
            if name != 'Workspace settings':
                continue
            words = access._call(bus, path, 'org.a11y.atspi.Accessible', 'GetState')
            states = sum(int(word) << (32 * index) for index, word in enumerate(words))
            if not states & _SHOWING or not states & _VISIBLE:
                continue
            rect = tuple(int(value) for value in access._call(bus, path, 'org.a11y.atspi.Component', 'GetExtents', access.dbus.UInt32(0)))
            need(len(rect) == 4)
            if rect[2] > 0 and rect[3] > 0:
                windows.append(rect)
        need(len(windows) <= 1)
        return windows[0] if windows else None
    x, y, width, height = ui.wait('extension settings', settings)
    viewport = x + 16, y + 72, x + width - 16, y + height - 64
    def switch():
        nodes = [node for node in ui.accessibility.nodes(ui.main.pid, role='check box')
                 if node.name == TITLE and node.visible and node.enabled and inside(node.rect, viewport)]
        need(len(nodes) <= 1)
        return nodes[0] if nodes else None
    button = None
    for _ in range(20):
        button = switch()
        if button:
            break
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', '--repeat', 3, '--delay', 60, 5)
        time.sleep(.1)
    need(button is not None)
    if not button.states & _CHECKED:
        sx, sy, sw, sh = button.rect
        _run('xdotool', 'mousemove', sx + sw // 2, sy + sh // 2, 'click', 1)
    ui.wait('enabled balance extension', lambda: (value := switch()) and value.states & _CHECKED)
    ui.key('Escape')
    ui.absent('Community extensions')


def click_balance_panel(ui):
    def button():
        controls = [node for node in ui.accessibility.nodes(ui.main.pid, role='push button')
                    if node.visible and node.enabled and node.name == TITLE]
        need(len(controls) <= 1)
        return controls[0] if controls else None
    control_node = ui.wait('real balance panel button', button)
    before = capture_window_baseline(ui.accessibility, ui.main.pid)
    need(before is not None)
    x, y, width, height = control_node.rect
    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
    return ui.wait('owned balance window', lambda: find_opened_window(ui.accessibility, ui.main.pid, before))


def refresh_balance(ui, native_window):
    # No application-root traversal and no coordinate fallback during refresh.
    with RefreshWitness(ui.accessibility, ui.main.pid, native_window) as witness:
        target = ui.wait('bound panel refresh', lambda: locate_refresh(witness))
        activate_refresh(witness, target)
        witness.require_clean(1)
        return witness.outside_text_gets, witness.body_attempts, witness.outside_names, witness.actions


def query_balance(ui, native_window):
    # Query discovery uses the same bound-window, button-name-only privacy guard.
    # Activation is a physical click on that visible native control, never an API call.
    with RefreshWitness(ui.accessibility, ui.main.pid, native_window) as witness:
        def locate():
            snapshot = witness.scan()
            matches = []
            for ref, node in snapshot.nodes.items():
                if _operable(node) and witness.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name') == '查询余额':
                    matches.append((ref, node.rect))
            need(len(matches) <= 1)
            return (snapshot, *matches[0]) if matches else None
        snapshot, ref, rect = ui.wait('bound native balance query', locate)
        need(witness.scan() == snapshot and witness._inside(ref)
             and witness.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name') == '查询余额')
        x, y, width, height = rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        witness.require_clean(0)


def refresh_refusals(ui, fixture, null):
    # Real Qt windows with synthetic outside text; only fixed pipe acknowledgements leave them.
    for case in ('hidden', 'ambiguous', 'reparented'):
        command_read, command_write = os.pipe()
        reply_read, reply_write = os.pipe()
        with ExitStack() as stack:
            stack.callback(os.close, command_write)
            stack.callback(os.close, reply_read)
            try:
                child = sp.Popen([str(fixture), case], cwd=ROOT,
                                 env=dict(ui.env, GXDE_BALANCE_REFRESH_DECOY=secrets.token_hex(24)),
                                 stdin=command_read, stdout=reply_write, stderr=null)
            finally:
                os.close(command_read)
                os.close(reply_write)
            stack.callback(stop, child)
            def exchange(command):
                need(child.poll() is None)
                line = (command + '\n').encode('ascii')
                need(os.write(command_write, line) == len(line))
                return bounded_line(reply_read, 5, 32)
            def baseline():
                need(child.poll() is None)
                return capture_window_baseline(ui.accessibility, child.pid)
            before = ui.wait('synthetic refresh owner', baseline)
            need((Path('/proc') / str(child.pid) / 'exe').resolve(strict=True) == fixture)
            need(exchange('open') == b'ok')
            window = ui.wait('synthetic refresh panel', lambda: find_opened_window(ui.accessibility, child.pid, before))
            with RefreshWitness(ui.accessibility, child.pid, window) as witness:
                if case == 'ambiguous':
                    try:
                        locate_refresh(witness)
                    except RefreshRefused as error:
                        need(error.reason == 'ambiguous')
                    else:
                        raise SafeAbort()
                else:
                    target = ui.wait('synthetic refresh target', lambda: locate_refresh(witness))
                    need(exchange('hide' if case == 'hidden' else 'reparent') == b'ok')
                    try:
                        activate_refresh(witness, target)
                    except RefreshRefused as error:
                        need(error.reason in ('window', 'stale', 'unavailable'))
                    else:
                        raise SafeAbort()
                witness.require_clean(0)
            need(exchange('count') == b'0')
            need(exchange('quit') == b'ok')
            need(child.wait(timeout=5) == 0)


def panel_matches(nodes, bounds, phase, sources):
    def text(node):
        return node.text or node.name or ''
    def exact(value):
        return list({node.rect: node for node in nodes if text(node) == value}.values())
    if not exact(TITLE) or not exact('查询余额') or any(len(exact(label)) != 1 for label in ('会话用量', '会话统计')):
        return False
    labels = {source: exact(label) for source, label in LABELS.items()}
    if any(len(value) != 1 for value in labels.values()):
        return False
    labels = {source: value[0] for source, value in labels.items()}
    positions = []
    for source, label in labels.items():
        lx, ly, lw, lh = label.rect
        bottom = min((other.rect[1] for other in labels.values() if other is not label
                      and other.rect[1] > ly and other.rect[0] < lx + lw
                      and other.rect[0] + other.rect[2] > lx), default=bounds[3])
        block = [node for node in nodes if ly + lh - 2 <= node.rect[1] < bottom
                 and node.rect[0] >= lx - 2 and node.rect[0] + node.rect[2] <= lx + lw + 2]
        values = {node.rect: node for node in block if text(node) == VALUES[phase][source]}
        if len(values) != 1:
            return False
        positions.append(next(iter(values)))
        captions = {node.rect: urls for node in block
                    if (urls := re.findall(r'''https?://[^\s<>"'（）]+''', text(node)))}
        if len(captions) != 1 or next(iter(captions.values())) != [sources[source]['origin'] + sources[source]['path']]:
            return False
        category = '（账户）' if source == 'deepseek' else '（令牌；单位来自 /api/status）'
        if not any(category in text(node) for node in block):
            return False
        if any(' · 查询时间 ' in text(node) for node in block) != (phase in ('nonzero', 'zero')):
            return False
    if positions[0] == positions[1]:
        return False
    stale = set().union(*(set(value.values()) for value in VALUES.values())) - set(VALUES[phase].values())
    if any(value in text(node) for value in stale for node in nodes):
        return False
    return phase in ('nonzero', 'zero') or not any(
        re.search(r'\b[0-9]+(?:\.[0-9]+)?\s+(?:CNY|USD)\b', text(node)) for node in nodes)


def observation(ui, area, phase, guard, sources, mode, native_window, expected=None):
    deadline = time.monotonic() + 12
    label = 'diagnose-render-nonzero' if mode == 'legacy' else 'render-' + phase
    while True:
        need(ui.main.poll() is None)
        sample = collect_sample(ui.accessibility, ui.main.pid, area, mode=mode, native_window=native_window)
        decision = sample.decide(label, guard, panel_check=lambda nodes, bounds: panel_matches(nodes, bounds, expected or phase, sources))
        if decision['value_gate_rejected'] is True or decision['shape_gate_rejected'] is True:
            return sample, decision
        if mode == 'legacy' and decision['all_nodes_in_dialog'] is not None:
            return sample, decision
        if decision['allowed']:
            return sample, decision
        if time.monotonic() >= deadline:
            return sample, decision
        time.sleep(.08)


def observe(args):
    phase = 'start-shipping-qt'
    ui = None
    emitted = False
    null = None
    try:
        isolated()
        private = json.loads(os.environ.pop('GXDE_BALANCE_BOOTSTRAP'))
        need(set(private) == {'launchUrl', 'sessionId', 'sessionTitle', 'denylist', 'sources'})
        url = urlsplit(private['launchUrl'])
        need(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and not url.username and not url.password)
        need(private['sessionTitle'] == 'Balance witness')
        guard = PrivacyGuard(private['denylist'], private['launchUrl'])
        for name in private['denylist']:
            if name in os.environ:
                os.environ.pop(name)
        attest_display()
        work = ROOT / 'ui'; work.mkdir(mode=0o700)
        null = os.open('/dev/null', os.O_RDWR)
        ui = _Desktop(args.app, args.app, work, {}, {}, Path('/dev/null'))
        ui.env.update({key: os.environ[key] for key in ('HOME', 'USERPROFILE', 'M9_TEST_HOME', 'XDG_CONFIG_HOME',
                       'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
        ui.env.pop('GXDE_BALANCE_BOOTSTRAP', None)
        seal_observer_files()
        unauthenticated_control(url)
        ui.main = sp.Popen([str(args.app), '--chat'], cwd=work,
                           env=dict(ui.env, GXDE_DSH_LAUNCH_URL=private['launchUrl']),
                           stdin=null, stdout=null, stderr=null)
        ui.wait('shipping process', lambda: (Path('/proc') / str(ui.main.pid) / 'exe').exists())
        need((Path('/proc') / str(ui.main.pid) / 'exe').resolve(strict=True) == args.app)
        area = main_window(ui, null)
        ui.find('DSH connected')
        ui.click('Open conversation: ' + private['sessionTitle'])
        ui.find('Current conversation: ' + private['sessionTitle'])
        phase = 'enable-real-balance-extension'
        enable_balance(ui)
        prior = native_window = None
        refresh_proofs = []
        for current in PHASES:
            phase = 'diagnose-render-nonzero' if args.mode == 'legacy' else 'render-' + current
            emitted = False
            if prior is not None:
                need(control('phase', current) is True)
            else:
                native_window = click_balance_panel(ui)
                host_ready('passive')
            expected = 'missing' if current == 'missing' else prior or 'unqueried'
            _passive_sample, passive = observation(ui, area, current, guard, private['sources'], 'dialog', native_window, expected)
            need(passive['allowed'])
            refresh_proofs.append(refresh_balance(ui, native_window))
            host_ready('passive')
            _refreshed_sample, refreshed = observation(ui, area, current, guard, private['sources'], 'dialog', native_window, expected)
            need(refreshed['allowed'])
            host_ready('query')
            query_balance(ui, native_window)
            host_ready('queried')
            _live_sample, live = observation(ui, area, current, guard, private['sources'], 'dialog', native_window)
            need(live['allowed'])
            need(control('result') is True)
            refresh_proofs.append(refresh_balance(ui, native_window))
            host_ready()
            sample, decision = observation(ui, area, current, guard, private['sources'], args.mode, native_window)
            write_decision(sys.stdout, decision)
            emitted = True
            if args.mode == 'legacy':
                write_decision(sys.stdout, sample.dialog_projection(guard))
                return 1
            if not decision['allowed']:
                return 1
            prior = current
        phase, emitted = 'cleanup', False
        need(refresh_proofs == [(0, 0, 0, 1)] * (len(PHASES) * 2))
        refresh_refusals(ui, args.refresh_fixture, null)
        need(control('done') is True)
        return 0
    except BaseException:
        if not emitted:
            try:
                write_decision(sys.stdout, make_decision(phase))
            except BaseException:
                pass
        return 1
    finally:
        if ui is not None:
            try:
                ui.close()
            except BaseException:
                pass
        if null is not None:
            os.close(null)


def argv_for(args):
    result = [sys.executable, '-B', str(Path(__file__).resolve()), '--mode', args.mode]
    for name in ('app', 'node', 'host', 'artifacts', 'refresh_fixture'):
        result += ['--' + name.replace('_', '-'), str(getattr(args, name))]
    for name in ('qt_prefix', 'sdk', 'qml_root'):
        value = getattr(args, name)
        if value:
            result += ['--' + name.replace('_', '-'), str(value)]
    for root in args.runtime:
        result += ['--runtime', str(root)]
    return result


def prepare(args):
    isolated()
    need(not any(name in os.environ for name in ('DISPLAY', 'WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY')))
    os.chmod('/mnt', 0o700)
    for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'TMPDIR'):
        path = Path(os.environ[key])
        need(contained(path, Path('/mnt')))
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        private_directory(path)
    ROOT.mkdir(parents=True, mode=0o700)
    os.chdir(ROOT)
    Path('/tmp/.X11-unix').mkdir(mode=0o1777); Path('/tmp/.X11-unix').chmod(0o1777)
    os.execvp('dbus-run-session', ['dbus-run-session', '--', *argv_for(args), '--worker'])


def worker(args):
    try:
        isolated()
        with ExitStack() as stack:
            private_display(stack)
            output = os.dup(sys.stdout.fileno())
            stack.callback(os.close, output)
            env = dict(os.environ, GXDE_BALANCE_SAFE_FD=str(output))
            child = sp.Popen([str(args.node), '--disable-warning=ExperimentalWarning', str(args.host),
                              str(args.app), str(Path(__file__).resolve()), args.mode, str(args.refresh_fixture)],
                             cwd=ROOT, env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                             pass_fds=(output,))
            stack.callback(stop, child)
            code = child.wait(timeout=140)
        return code if 0 <= code <= 125 else 1
    except BaseException:
        write_decision(sys.stdout, make_decision('setup'))
        return 1


def receive_safe(child, timeout=170):
    rows, pending = [], bytearray()
    deadline = time.monotonic() + timeout
    poisoned = timed_out = False
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        if not select.select([child.stdout.fileno()], [], [], min(left, .2))[0]:
            continue
        chunk = os.read(child.stdout.fileno(), 4096)
        if not chunk:
            poisoned = bool(pending)
            break
        pending.extend(chunk)
        while b'\n' in pending:
            split = pending.index(10)
            if split > 2048 or len(rows) >= 32:
                poisoned = True
                break
            line = bytes(pending[:split]); del pending[:split + 1]
            try:
                row = validate_decision(json.loads(line))
            except BaseException:
                poisoned = True
                break
            rows.append(row)
        if poisoned or len(pending) > 2048:
            poisoned = True
            break
    if poisoned or timed_out:
        os.killpg(child.pid, signal.SIGKILL)
        rows.append(make_decision('output-boundary' if poisoned else 'setup'))
    code = child.wait(timeout=8)
    child.stdout.close()
    if not rows:
        rows.append(make_decision('start-stock-host'))
    return rows, code, poisoned, timed_out


def self_tests():
    import unittest
    from contextlib import redirect_stdout, redirect_stderr
    suite = unittest.TestSuite(unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent), pattern=pattern)
                               for pattern in ('test_balance_observation.py', 'test_balance_refresh.py'))
    with open(os.devnull, 'w') as sink, redirect_stdout(sink), redirect_stderr(sink):
        result = unittest.TextTestRunner(stream=sink, verbosity=0).run(suite)
    return 0 if result.wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'node', 'host', 'artifacts', 'refresh-fixture'):
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--mode', choices=('legacy', 'dialog'), default='dialog')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--qt-prefix', type=Path)
    parser.add_argument('--sdk', type=Path)
    parser.add_argument('--qml-root', type=Path)
    parser.add_argument('--runtime', type=Path, action='append', default=[])
    parser.add_argument('--namespace', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--observe', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if args.self_test:
        return self_tests()
    need(args.app is not None)
    args.app = args.app.resolve(strict=True)
    need(args.refresh_fixture is not None)
    args.refresh_fixture = args.refresh_fixture.resolve(strict=True)
    need(args.refresh_fixture.is_file() and os.access(args.refresh_fixture, os.X_OK))
    if args.observe:
        return observe(args)
    for name in ('node', 'host', 'artifacts'):
        need(getattr(args, name) is not None)
    args.node = args.node.resolve(strict=True); args.host = args.host.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    for name in ('qt_prefix', 'sdk', 'qml_root'):
        value = getattr(args, name)
        if value:
            setattr(args, name, value.resolve(strict=True))
    need((args.sdk is None) == (args.qml_root is None))
    if args.sdk:
        need(contained(args.qml_root, args.sdk) and args.qml_root.is_dir() and (args.sdk / 'lib').is_dir())
    args.runtime = [path.resolve(strict=True) for path in args.runtime]
    if args.namespace:
        prepare(args)
    if args.worker:
        return worker(args)
    source = Path(__file__).resolve().parents[3]
    lane = Path(os.environ['M9_LANE']).resolve(strict=True)
    home = Path(os.environ['M9_TEST_HOME']).absolute()
    private_directory(lane)
    need(contained(home, lane / 'profile') and home.resolve() == home)
    need(contained(args.artifacts, lane) and not any(args.artifacts == lane / part
         or contained(args.artifacts, lane / part) for part in ('profile', 'run', 'tmp')))
    need(contained(args.host, source) and os.access(args.app, os.X_OK) and os.access(args.node, os.X_OK))
    for command in ('bwrap', 'openssl', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox',
                    'xdotool', 'xprop', 'xwininfo', 'xdpyinfo'):
        need(shutil.which(command) is not None)
    args.artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    private_directory(args.artifacts)
    output = Path(tempfile.mkdtemp(prefix='safe-balance-', dir=args.artifacts))
    env = {'PATH': str(args.node.parent) + ':/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'M9_LANE': '/mnt', 'M9_TEST_HOME': '/mnt/profile/home', 'HOME': '/mnt/profile/home',
           'USERPROFILE': '/mnt/profile/home', 'DSH_HOME': '/mnt/profile/dsh', 'DSH_AGENTS_HOME': '/mnt/profile/agents',
           'XDG_CONFIG_HOME': '/mnt/profile/home/config', 'XDG_CACHE_HOME': '/mnt/profile/home/cache',
           'XDG_DATA_HOME': '/mnt/profile/home/data', 'XDG_STATE_HOME': '/mnt/profile/home/state',
           'XDG_RUNTIME_DIR': '/mnt/tmp/t/r', 'TMPDIR': '/mnt/tmp/t', 'PYTHONDONTWRITEBYTECODE': '1', 'CI': 'true',
           'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
           'QT_SCALE_FACTOR': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
           'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'GTK_USE_PORTAL': '0',
           'CHOKIDAR_USEPOLLING': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/mnt/no-system-bus'}
    env.update({'GXDE_DISTRIBUTION_OUTER_' + name.upper(): os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
    if args.qt_prefix:
        for key, leaf in (('LD_LIBRARY_PATH', 'lib'), ('QT_PLUGIN_PATH', 'plugins'), ('QML2_IMPORT_PATH', 'qml')):
            need((args.qt_prefix / leaf).is_dir())
            env[key] = str(args.qt_prefix / leaf)
    if args.sdk:
        # Same explicit SDK layout as genuine_shell_x11; do not replace the product's style choice.
        libs = [args.sdk / 'lib', args.sdk / 'lib64']
        libs += sorted(path for path in (args.sdk / 'lib').iterdir() if path.name.endswith('-linux-gnu'))
        plugins = [args.sdk / 'plugins', *(path / 'qt6/plugins' for path in libs)]
        qml = [args.qml_root, args.sdk / 'qml', *(path / 'qt6/qml' for path in libs)]
        for key, paths in (('LD_LIBRARY_PATH', libs), ('QT_PLUGIN_PATH', plugins), ('QML_IMPORT_PATH', qml)):
            selected = [str(path) for path in paths if path.is_dir()]
            selected += env.get(key, '').split(os.pathsep) if env.get(key) else []
            env[key] = os.pathsep.join(dict.fromkeys(selected))
    mounts = [source, args.app.parent, args.node.parent, args.refresh_fixture.parent, *args.runtime]
    if args.qt_prefix:
        mounts.append(args.qt_prefix)
    if args.sdk:
        mounts.append(args.sdk)
    need(all(path not in (Path('/'), Path('/root'), Path('/home'), Path.home().resolve(), home)
             and path.is_dir() and not lane.is_relative_to(path) and not path.is_relative_to(lane / 'profile') for path in mounts))
    (lane / 'run').mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='safe-balance-bootstrap-', dir=lane / 'run') as temporary:
        bootstrap = Path(temporary)
        (bootstrap / 'hosts').write_text('127.0.0.1 localhost api.deepseek.com\n::1 localhost\n', encoding='ascii')
        (bootstrap / 'resolv.conf').write_text('nameserver 127.0.0.1\n', encoding='ascii')
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--uid', '0', '--gid', '0',
                   '--cap-drop', 'ALL', '--clearenv', '--ro-bind', '/usr', '/usr']
        for path in ('/bin', '/sbin', '/lib', '/lib64'):
            if Path(path).is_symlink():
                command += ['--symlink', os.readlink(path), path]
            elif Path(path).is_dir():
                command += ['--ro-bind', path, path]
        command += ['--tmpfs', '/etc']
        for name in ('alternatives', 'fonts', 'dbus-1', 'ssl/certs', 'ssl/openssl.cnf', 'xdg', 'ld.so.cache',
                     'machine-id', 'nsswitch.conf', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--ro-bind', str(bootstrap / 'hosts'), '/etc/hosts',
                    '--ro-bind', str(bootstrap / 'resolv.conf'), '/etc/resolv.conf',
                    '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
                    '--tmpfs', '/mnt', '--dir', '/mnt/profile', '--dir', '/mnt/run', '--dir', '/mnt/tmp', '--chdir', '/mnt']
        exposed = [Path('/usr'), Path('/etc')]
        for path in sorted(set(mounts), key=lambda value: len(value.parts)):
            if any(path == parent or contained(path, parent) for parent in exposed):
                continue
            need(not path.is_relative_to('/mnt'))
            command += ['--ro-bind', str(path), str(path)]
            exposed.append(path)
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', *argv_for(args), '--namespace']
        child = sp.Popen(command, cwd=bootstrap, env={'PATH': '/usr/bin:/bin'},
                         stdout=sp.PIPE, stderr=sp.DEVNULL, start_new_session=True)
        rows, code, poisoned, timed_out = receive_safe(child)
    expected = ['render-' + phase for phase in PHASES]
    passed = (args.mode == 'dialog' and code == 0 and not poisoned and not timed_out
              and [row['phase'] for row in rows] == expected and all(row['allowed'] for row in rows))
    summary = {'mode': args.mode, 'records': rows, 'exitCode': 0 if passed else 1,
               'childExitCode': code, 'outputSchemaRejected': poisoned, 'timedOut': timed_out}
    # The only named observation file is written after validation, outside the namespace.
    with (output / 'result.json').open('x', encoding='utf-8') as stream:
        json.dump(summary, stream, ensure_ascii=True, separators=(',', ':'))
        stream.write('\n')
    print('SAFE_RESULT ' + str(output / 'result.json'), flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except SafeAbort:
        raise SystemExit(1) from None
    except Exception:
        raise SystemExit(1) from None
