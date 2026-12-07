#!/usr/bin/env python3
"""F040 physical Portal download acceptance; standalone user/net/mount namespace runner.

Run with --app <shipping-gxde-aios-desktop> --source <attachment-drag-source>
--artifacts <private-evidence-directory>. No build, product test hook, injected model,
AT-SPI mutation, or host-display fallback is used. Exit 2 denotes an explicit
coverage gap, never a pass. Full strace/app logs stay in the disposable private root;
only payload-free original ENOSPC matches and synthetic readbacks are retained in
private artifacts. Do not commit the runtime artifacts.
"""
from contextlib import ExitStack
import argparse
import ctypes
import errno
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time

from desktop import _ACCESSIBLE, _run
from native_portal import Portal, digest
from verify import boot_display, require, stop


_SAVE = '下载另存为'
_REPLACE = '确认替换下载文件'
_CANCELLED = '已取消下载，未写入文件。'
_FOCUSED = 1 << 12  # AT-SPI STATE_FOCUSED; observations only, never focus mutation.
_CAP = 1024 * 1024
_PORT = 43841
_BLOCK = b'F040 fixed binary\x00\xff\r\n' + '下载原始字节\n'.encode('utf-8') + bytes(range(256))
_OLD = b'Previously completed download.\x00\xff\n' + bytes(range(255, -1, -1)) * 16


def body(size):
    copies, tail = divmod(size, len(_BLOCK))
    return _BLOCK * copies + _BLOCK[:tail]


def facts(raw):
    return {'byteLength': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def namespaces(pid='self'):
    return {name: os.readlink('/proc/' + str(pid) + '/ns/' + name)
            for name in ('user', 'net', 'mnt')}


def write_result(directory, result):
    # Each invocation owns a fresh run directory; never rewrite a previous run.
    (directory / 'result.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def snapshot(directory):
    observed = {}
    for path in sorted(directory.iterdir()):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode), 'Unexpected non-file in a download destination: ' + path.name)
        observed[path.name] = {'inode': info.st_ino, 'mode': stat.S_IMODE(info.st_mode),
                               'mtimeNs': info.st_mtime_ns, **facts(path.read_bytes())}
    return observed


class DestinationWatch:
    """Observe even transient destination writes without touching the application."""
    MASKS = {0x2: 'modify', 0x4: 'attrib', 0x8: 'close-write', 0x40: 'moved-from',
             0x80: 'moved-to', 0x100: 'create', 0x200: 'delete', 0x400: 'delete-self',
             0x800: 'move-self'}

    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.libc.inotify_init1.argtypes = [ctypes.c_int]
        self.libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        require(self.fd >= 0, 'Cannot observe destination writes with inotify')
        self.directories = {}

    def add(self, directory, label):
        descriptor = self.libc.inotify_add_watch(self.fd, os.fsencode(directory), sum(self.MASKS))
        require(descriptor >= 0, 'Cannot watch the private download destination')
        self.directories[descriptor] = label

    def drain(self):
        events = []
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return events
            require(data, 'Destination observation stream closed')
            offset = 0
            while offset < len(data):
                descriptor, mask, cookie, length = struct.unpack_from('iIII', data, offset)
                name = os.fsdecode(data[offset + 16:offset + 16 + length].split(b'\0', 1)[0])
                offset += 16 + length
                require(not mask & 0x4000, 'Destination observation overflowed; no-write evidence is incomplete')
                require(descriptor in self.directories and not mask & 0x8000,
                        'A destination watch disappeared')
                events.append({'directory': self.directories[descriptor], 'name': name,
                               'events': [label for bit, label in self.MASKS.items() if mask & bit],
                               'moveCookie': cookie})

    def close(self):
        os.close(self.fd)


class _ClientMessage(ctypes.Structure):
    _fields_ = [('type', ctypes.c_int), ('serial', ctypes.c_ulong), ('send_event', ctypes.c_int),
                ('display', ctypes.c_void_p), ('window', ctypes.c_ulong),
                ('message_type', ctypes.c_ulong), ('format', ctypes.c_int), ('data', ctypes.c_long * 5)]


class _XEvent(ctypes.Union):
    _fields_ = [('message', _ClientMessage), ('pad', ctypes.c_long * 24)]


def request_window_close(ui, xid):
    """Send the owner's advertised ICCCM close request, not XDestroyWindow or process termination."""
    require(int(_run('xdotool', 'getwindowpid', xid)) == ui.main.pid
            and 'WM_DELETE_WINDOW' in _run('xprop', '-id', xid, 'WM_PROTOCOLS'),
            'Refusing a close request on an unrelated window or one without WM_DELETE_WINDOW')
    x = ctypes.CDLL('libX11.so.6')
    x.XOpenDisplay.argtypes, x.XOpenDisplay.restype = [ctypes.c_char_p], ctypes.c_void_p
    x.XInternAtom.argtypes, x.XInternAtom.restype = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int], ctypes.c_ulong
    x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(_XEvent)]
    x.XSync.argtypes, x.XCloseDisplay.argtypes = [ctypes.c_void_p, ctypes.c_int], [ctypes.c_void_p]
    display = x.XOpenDisplay(None)
    require(display, 'Cannot open the attested private X11 display for a close request')
    try:
        event = _XEvent()
        event.message.type, event.message.window, event.message.format = 33, int(xid), 32
        event.message.display = display
        event.message.message_type = x.XInternAtom(display, b'WM_PROTOCOLS', False)
        event.message.data[0] = x.XInternAtom(display, b'WM_DELETE_WINDOW', False)
        require(x.XSendEvent(display, int(xid), False, 0, ctypes.byref(event)), 'Owner close request was not sent')
        x.XSync(display, False)
    finally:
        x.XCloseDisplay(display)
    return {'xid': xid, 'protocol': 'WM_DELETE_WINDOW', 'destroyWindowOrKillUsed': False}


class Source(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.lock = threading.Lock()
        self.receipts = []
        self.connections = 0
        self.stage = 'launch'
        self.bodies = {'/sample.bin?f040=1': body(131137), '/large.bin?f040=1': body(2 * _CAP + 97)}
        self.specimens = {path: facts(raw) for path, raw in self.bodies.items()}
        super().__init__(('127.0.0.1', _PORT), SourceRequest)

    def get_request(self):
        connection, address = super().get_request()
        require(address[0] == '127.0.0.1', 'A source connection was not owned loopback')
        with self.lock:
            self.connections += 1
        return connection, address

    def mark(self):
        with self.lock:
            return {'connections': self.connections, 'requests': len(self.receipts)}

    def rows(self):
        with self.lock:
            return [dict(row) for row in self.receipts]

    def url(self, name):
        return 'http://127.0.0.1:' + str(_PORT) + '/' + name + '?f040=1#original-link'


class SourceRequest(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.respond(False)

    def do_GET(self):
        self.respond(True)

    def respond(self, include_body):
        source = self.server
        raw = source.bodies.get(self.path)
        receipt = {'sequence': 0, 'stage': source.stage, 'method': self.command,
                   'path': self.path if raw is not None else '<unexpected-path>',
                   'peer': self.client_address[0], 'status': 200 if raw is not None else 404,
                   'body': source.specimens.get(self.path), 'sentBytes': 0, 'outcome': 'serving'}
        with source.lock:
            receipt['sequence'] = len(source.receipts) + 1
            source.receipts.append(receipt)
        sent, outcome = 0, 'complete'
        try:
            self.send_response(receipt['status'])
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Length', str(len(raw) if raw is not None else 0))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            if raw is not None and include_body:
                view = memoryview(raw)
                for offset in range(0, len(view), 65536):
                    sent += self.wfile.write(view[offset:offset + 65536])
        except (BrokenPipeError, ConnectionResetError):
            outcome = 'client-closed'
        finally:
            with source.lock:
                receipt.update(sentBytes=sent, outcome=outcome)
            self.close_connection = True


def mount_rows():
    def decode(value):
        return re.sub(r'\\([0-7]{3})', lambda match: chr(int(match[1], 8)), value)
    rows = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields, filesystem = left.split(), right.split()
        rows.append({'id': int(fields[0]), 'parentId': int(fields[1]), 'device': fields[2],
                     'mountpoint': decode(fields[4]), 'options': fields[5].split(','),
                     'propagation': fields[6:], 'filesystem': filesystem[0],
                     'superOptions': filesystem[2].split(',')})
    return rows


def bounded_tmpfs(root, outer):
    """No seed/body is written until every independent-cap attestation succeeds."""
    target = root / 'limited'
    target.mkdir(mode=0o700)
    current = namespaces()
    require(all(current[key] != outer[key] for key in outer), 'Refusing a host namespace mount')
    before = mount_rows()
    require(not any(any(flag.startswith(('shared:', 'master:')) for flag in row['propagation'])
                    for row in before), 'Mount propagation is not private')
    if not shutil.which('mount'):
        return None, {'case': 'replace-enospc', 'reason': 'mount utility unavailable; no capacity fill attempted'}
    mounted = sp.run(['mount', '-t', 'tmpfs', '-o',
                      'size=' + str(_CAP) + ',nr_inodes=128,mode=0700,nosuid,nodev,noexec',
                      'tmpfs', str(target)], stdout=sp.DEVNULL, stderr=sp.PIPE, timeout=8)
    if mounted.returncode:
        return None, {'case': 'replace-enospc', 'reason': 'Private bounded tmpfs mount unavailable; no fill attempted',
                      'mountExitCode': mounted.returncode}
    entries = [row for row in mount_rows() if row['mountpoint'] == str(target)]
    stats = os.statvfs(target)
    total = stats.f_blocks * stats.f_frsize
    available, free = stats.f_bavail * stats.f_frsize, stats.f_bfree * stats.f_frsize
    independent = (len(entries) == 1 and entries[0]['filesystem'] == 'tmpfs'
                   and entries[0]['id'] not in {row['id'] for row in before}
                   and not entries[0]['propagation']
                   and target.stat().st_dev != target.parent.stat().st_dev)
    bounded = (0 < total <= _CAP and len(_OLD) + 65536 < available <= free <= total
               and 8 <= stats.f_ffree <= stats.f_files <= 128)
    if not independent or not bounded:
        return None, {'case': 'replace-enospc', 'reason': 'Independent tmpfs capacity/free-space attestation failed; no fill attempted',
                      'independent': independent, 'capacityBytes': total, 'availableBytes': available, 'freeBytes': free}
    return target, {'mount': entries[0], 'mountNamespace': current['mnt'], 'parentMountNamespace': outer['mnt'],
                    'device': target.stat().st_dev, 'parentDevice': target.parent.stat().st_dev,
                    'limitBytes': _CAP, 'capacityBytes': total, 'availableBeforeSeed': available,
                    'freeBeforeSeed': free, 'availableInodesBeforeSeed': stats.f_ffree,
                    'attestedBeforeAnyFill': True}


class WriteTrace:
    """Attach only for replacement I/O; retain matching ENOSPC lines without payload."""
    SYSCALLS = 'write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync'

    def __init__(self, ui, root):
        self.ui, self.root = ui, root
        self.process = None
        self.prefix = root / 'replacement-io.trace'
        self.thread_ids = set()

    def start(self):
        executable = shutil.which('strace')
        if executable is None:
            return {'case': 'replace-enospc-syscall', 'reason': 'strace unavailable; actual write syscall cannot be attested'}
        self.thread_ids.update(int(path.name) for path in (Path('/proc') / str(self.ui.main.pid) / 'task').iterdir())
        with (self.root / 'strace.stderr').open('wb') as error:
            self.process = sp.Popen([executable, '-ff', '-qq', '-yy', '-s', '0', '-e', 'trace=' + self.SYSCALLS,
                                     '-o', str(self.prefix), '-p', str(self.ui.main.pid)],
                                    stdout=sp.DEVNULL, stderr=error)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and self.process.poll() is None:
            status = (Path('/proc') / str(self.ui.main.pid) / 'status').read_text()
            tracer = re.search(r'^TracerPid:\s*(\d+)', status, re.M)
            if tracer and int(tracer[1]) == self.process.pid:
                return None
            time.sleep(.04)
        self.close()
        return {'case': 'replace-enospc-syscall', 'reason': 'strace could not attach to the owned application; no syscall claim made'}

    def close(self):
        if self.process is not None:
            stop(self.process)
            self.process = None

    def evidence(self, destination, artifacts):
        tasks = Path('/proc') / str(self.ui.main.pid) / 'task'
        self.thread_ids.update(int(path.name) for path in tasks.iterdir())
        self.close()
        failures, lines, originals, written = [], [], {}, 0
        expression = re.compile(r'^(write|writev|pwrite64|pwritev|pwritev2|fsync|fdatasync)\('
                                r'\d+<([^>]+)>.*\)\s+=\s+(-?\d+)(?:\s+([A-Z][A-Z0-9_]+))?')
        for path in sorted(self.root.glob(self.prefix.name + '.*')):
            thread_id = int(path.name.rsplit('.', 1)[1])
            for line_number, line in enumerate(path.read_text(errors='replace').splitlines(), 1):
                match = expression.match(line)
                if not match:
                    continue
                call, decoded, returned, code = match.groups()
                decoded = decoded.removesuffix(' (deleted)')
                # -yy supplies the kernel fd's path, including unnamed QSaveFile temporaries.
                actual = Path(decoded)
                if actual.parent != destination.parent:
                    continue
                require(thread_id in self.thread_ids, 'Destination syscall was not attributed to an application thread')
                role = '<selected-destination>' if actual == destination else '<same-directory-atomic-temporary>'
                returned = int(returned)
                if call not in ('fsync', 'fdatasync') and returned > 0:
                    written += returned
                if code == 'ENOSPC':
                    require(call in ('write', 'writev', 'pwrite64', 'pwritev', 'pwritev2') and returned == -1,
                            'Capacity failure was not an actual write syscall ENOSPC')
                    failures.append({'processPid': self.ui.main.pid, 'threadId': thread_id,
                                     'syscall': call, 'fdDestination': role, 'returnValue': returned,
                                     'errno': 'ENOSPC', 'errnoNumber': errno.ENOSPC})
                    lines.append(call + '(' + role + ', <payload omitted>) = -1 ENOSPC')
                    originals.setdefault(thread_id, []).append((line_number, line))
        require(failures and written > 0, 'No real application write ENOSPC to the selected capped destination after successful writes')
        redacted = artifacts / 'replacement-enospc.redacted.trace'
        redacted.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        original_files = []
        for thread_id, matches in originals.items():
            retained = artifacts / ('replacement-enospc.original.' + str(thread_id) + '.trace')
            retained.write_text(''.join(line + '\n' for _, line in matches), encoding='utf-8')
            original_files.append({'file': retained.name, 'sha256': digest(retained), 'threadId': thread_id,
                                   'originalLineNumbers': [number for number, _ in matches]})
        return {'verified': True, 'failures': failures, 'successfulWriteBytesBeforeFailure': written,
                'traceFile': redacted.name, 'traceSha256': digest(redacted), 'fullRawTraceExported': False,
                'straceStringLimit': 0, 'originalEnospcMatches': original_files}


def retain(artifacts, relative, raw):
    """Keep fixed test-owned bytes for independent review, not just their digest."""
    (artifacts / relative).write_bytes(raw)
    return {'file': relative, **facts(raw)}


class DownloadCases:
    def __init__(self, ui, source, watch, directories, result):
        self.ui, self.source, self.watch = ui, source, watch
        self.directories, self.result = directories, result

    def observed_notices(self):
        return sorted({value for node in self.ui.nodes() for value in (node.name, node.text)
                       if value.startswith(('下载完成：', '下载失败：', _CANCELLED))})

    def notice(self, expected, *, failure=False):
        def observed():
            notices = self.observed_notices()
            if failure:
                require(not any(value.startswith('下载完成：') for value in notices), 'Failed replacement showed success')
                return next((value for value in notices if value.startswith('下载失败：') and len(value) > 5), None)
            require(not any(value.startswith('下载失败：') for value in notices), 'Successful or cancelled action showed failure: ' + repr(notices))
            if expected == _CANCELLED:
                require(not any(value.startswith('下载完成：') for value in notices), 'Cancellation showed success')
            return expected if expected in notices else None
        return self.ui.wait('download outcome ' + expected, observed, 12)

    def preserved(self, name):
        self.ui.action(name, '复制原文')
        original = self.ui.wait('unchanged original link on the real clipboard',
                                lambda: self.ui.clipboard().get('text') == self.source.url(name), 5)
        require(original, 'Download changed the original staged link')
        self.ui.wait('previous download notice replaced by the copy action',
                     lambda: not self.observed_notices(), 5)
        return {'original': self.source.url(name), 'physicalCopyReadbackEqual': True}

    def begin(self, key, name):
        original = self.preserved(name)
        self.watch.drain()  # Discard only earlier completed actions and test-owned seed setup.
        with self.source.lock:
            self.source.stage = key
        state = {'network': self.source.mark(), 'files': {key: snapshot(path) for key, path in self.directories.items()}}
        evidence = self.result['cases'][key] = {'status': 'running', 'original': original}
        return state, evidence

    def quiet(self, state, *, duration=.45, observe_notices=True):
        deadline, samples = time.monotonic() + duration, 0
        while True:
            if observe_notices:
                require(not any(value.startswith('下载完成：') for value in self.observed_notices()),
                        'Unaccepted/cancelled download displayed success')
            require(self.source.mark() == state['network'], 'HTTP activity occurred before destination acceptance or after cancellation')
            require(not self.watch.drain(), 'A destination was touched before acceptance or after cancellation')
            samples += 1
            if time.monotonic() >= deadline:
                break
            time.sleep(.05)
        require({key: snapshot(path) for key, path in self.directories.items()} == state['files'],
                'An unaccepted download changed a destination or left a temporary file')
        return {'sourceCountsUnchanged': True, 'destinationEvents': [], 'destinationSnapshotUnchanged': True,
                'successNoticeObserved': False if observe_notices else None,
                'observationSamples': samples}

    def focused(self, name):
        return next((node for node in self.ui.nodes() if node.name == name and node.enabled
                     and 'Action' in node.interfaces and node.states & _FOCUSED), None)

    def control_ref(self, name):
        # Preserve the exported object identity, not merely a label a recreated control could reuse.
        access = self.ui.accessibility
        pending, seen, matches = [access._root(self.ui.main.pid)], set(), []
        while pending:
            bus, path = pending.pop()
            if (bus, path) in seen or path.endswith('/null'):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, 'Unexpectedly large private accessibility tree')
            label = access._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', _ACCESSIBLE, 'Name')
            if str(label) == name and 'org.a11y.atspi.Action' in access._call(bus, path, _ACCESSIBLE, 'GetInterfaces'):
                matches.append([bus, path])
            pending.extend((str(child[0]) or bus, str(child[1]))
                           for child in access._call(bus, path, _ACCESSIBLE, 'GetChildren'))
        require(len(matches) == 1, 'Missing or ambiguous originating control: ' + name)
        return matches[0]

    def focus_returned(self, evidence):
        origin = evidence['origin']
        node = self.ui.wait('focus returned to the still-live originating control', lambda:
            self.focused(origin['name']) if _run('xdotool', 'getwindowfocus') == self.ui.xid else None, 5)
        current = self.control_ref(origin['name'])
        require(current == origin['object'], 'Confirmation restored a recreated or different control')
        return {'name': node.name, 'object': current, 'focused': True, 'sameLiveControl': True,
                'nativeFocusXid': self.ui.xid}

    def menu(self, name, label, evidence):
        if label == '另存为':
            opener = '内容操作 ' + name
            for count in range(49):
                if self.focused(opener):
                    break
                require(count < 48, 'Keyboard focus never reached the originating row menu')
                self.ui.key('Tab')
            evidence['origin'] = {'name': opener, 'object': self.control_ref(opener),
                                  'focused': True, 'tabsToOpener': count}
            self.ui.key('space')
        else:
            self.ui.click('内容操作 ' + name)
        nodes = {action: self.ui.wait('real link row menu ' + action,
                                     lambda action=action: self.ui.menu_item(action), 5)
                 for action in ('下载', '另存为')}
        evidence['rowMenu'] = [{'label': action, 'enabled': node.enabled, 'rect': list(node.rect)}
                               for action, node in nodes.items()]
        x, y, width, height = nodes[label].rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)

    def button(self, label):
        if label in ('替换', '取消'):
            node = self.ui.find(label, action=True)
            x, y, width, height = node.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
            return node.name
        return self.ui.click_dialog_button(label)

    def dialog_windows(self, title):
        # Qt can append its display name to a native window title.
        query = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.ui.main.pid),
                        '--name', '^' + re.escape(title) + '($| — )'], capture_output=True, text=True, timeout=3)
        require(query.returncode in (0, 1), 'Cannot query the private X11 window tree')
        windows = query.stdout.splitlines()
        require(len(windows) <= 1, 'Ambiguous download dialog: ' + title)
        return windows

    def dialog(self, title):
        def focused():
            windows = self.dialog_windows(title)
            return windows[0] if windows and _run('xdotool', 'getwindowfocus') == windows[0] else None
        xid = self.ui.wait('download dialog ' + title, focused, 6)
        require(xid != self.ui.xid, 'Expected a transient dialog, not the Portal window')
        window = {'pid': self.ui.main.pid, 'xid': xid, 'title': _run('xdotool', 'getwindowname', xid)}
        if title == _REPLACE:
            parent = re.search(r'0x[0-9a-fA-F]+', _run('xprop', '-id', xid, 'WM_TRANSIENT_FOR'))
            require(parent is not None and int(parent[0], 16) == int(self.ui.xid),
                    'Replacement confirmation is not transient for the originating Portal QWindow')
            window['transientFor'] = self.ui.xid
        return window

    def dialog_closed(self, title):
        self.ui.wait('native dialog closed: ' + title, lambda: not self.dialog_windows(title), 6)

    def picker(self, name, destination, state, evidence):
        self.menu(name, '另存为', evidence)
        window = self.dialog(_SAVE)
        field = self.ui.filename_editor()
        x, y, width, height = field.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        self.ui.key('ctrl+a')
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', destination)
        self.ui.key('Tab')
        self.ui.wait('physically typed absolute destination', lambda: any(
            'EditableText' in node.interfaces and node.text == str(destination) for node in self.ui.nodes()), 5)
        evidence['picker'] = {'window': window, 'destination': str(destination),
                              'beforeAcceptance': self.quiet(state),
                              'screen': self.ui.capture(self.source.stage + '-picker')}

    def accept_picker(self, state, evidence, *, replace=False):
        self.button('Save')
        self.dialog_closed(_SAVE)
        if replace:
            window = self.dialog(_REPLACE)
            cancel = self.ui.wait('cancellation has default keyboard focus', lambda: self.focused('取消'), 5)
            confirm = self.ui.find('替换', action=True)
            require(not confirm.states & _FOCUSED, 'Replacement is the default keyboard action')
            evidence['overwrite'] = {'window': window, 'beforeConfirmation': self.quiet(state),
                                     'buttons': [{'label': node.name, 'rect': list(node.rect),
                                                  'focused': bool(node.states & _FOCUSED)}
                                                 for node in (confirm, cancel)],
                                     'screen': self.ui.capture(self.source.stage + '-overwrite')}

    def receipt(self, state, name, *, completed):
        offset = state['network']['requests']
        def settled():
            rows = self.source.rows()[offset:]
            return rows if rows and all(row['outcome'] != 'serving' for row in rows) else None
        rows = self.ui.wait('source HTTP response receipt', settled, 5)
        require(len(rows) == 1 and self.source.mark()['connections'] == state['network']['connections'] + 1,
                'Expected exactly one owned source request/connection for one accepted download')
        row = rows[0]
        require(row['method'] == 'GET' and row['path'] == '/' + name + '?f040=1' and row['status'] == 200,
                'Download did not request the unchanged HTTP source')
        if completed:
            require(row['outcome'] == 'complete' and row['sentBytes'] == row['body']['byteLength'],
                    'Source did not send the full original body')
        return row


    def success(self, state, evidence, name, destination):
        evidence['notice'] = self.notice('下载完成：' + str(destination))
        evidence['sourceReceipt'] = self.receipt(state, name, completed=True)
        raw = destination.read_bytes()
        require(raw == self.source.bodies['/' + name + '?f040=1'], 'Target readback differs from original binary body')
        evidence['targetReadback'] = {'absolutePath': str(destination), 'allBytesEqual': True,
            **retain(self.ui.artifacts, 'readback/' + self.source.stage + '.bin', raw)}
        actual = {key: snapshot(path) for key, path in self.directories.items()}
        directory = next(key for key, path in self.directories.items() if path == destination.parent)
        expected = {key: dict(files) for key, files in state['files'].items()}
        expected[directory][destination.name] = actual[directory][destination.name]
        require(actual == expected, 'Download changed an unrelated file or left an extra temporary output')
        evidence['destinationEvents'] = self.watch.drain()
        evidence['screen'] = self.ui.capture(self.source.stage + '-complete')
        evidence['status'] = 'passed'

    def cancelled(self, state, evidence):
        evidence['notice'] = self.notice(_CANCELLED)
        evidence['noEffects'] = self.quiet(state)
        if 'overwrite' in evidence:
            evidence['focusReturned'] = self.focus_returned(evidence)
        evidence['screen'] = self.ui.capture(self.source.stage + '-cancelled')
        evidence['status'] = 'passed'

    def modal_owner_close(self, state, evidence):
        # Qt blocks an external Close on a WindowModal parent; actual hide/destruction is covered by the C++ lifecycle test.
        evidence['ownerClose'] = request_window_close(self.ui, self.ui.xid)
        evidence['whileModal'] = self.quiet(state)
        require(self.ui.main.poll() is None and self.dialog_windows('传送门 · GXDE AIOS') == [self.ui.xid],
                'The modal owner did not retain its live window after the blocked external close')
        dialog = self.dialog(_REPLACE)
        require(dialog['xid'] == evidence['overwrite']['window']['xid'], 'The active confirmation was replaced')
        evidence['ownerClose'].update(ownerVisible=True, confirmationVisible=True, externalCloseApplied=False)
        evidence['modalScreen'] = self.ui.capture(self.source.stage + '-modal-retained')
        self.button('取消')
        self.dialog_closed(_REPLACE)
        self.cancelled(state, evidence)


def process_identity(ui, args):
    proc = Path('/proc') / str(ui.main.pid)
    executable = proc / 'exe'
    require(executable.resolve() == args.app and os.path.samefile(executable, args.app),
            'Running process image is not the selected shipping executable')
    actual, expected = digest(executable), digest(args.app)
    require(actual == expected, 'Running image hash differs from the selected shipping executable')
    require(namespaces(ui.main.pid) == namespaces(), 'Application escaped the private namespaces')
    command = [os.fsdecode(value) for value in (proc / 'cmdline').read_bytes().split(b'\0') if value]
    require(command == [str(args.app), '--portal'], 'Process was not launched through the shipping --portal entry')
    qt = sorted({line.split()[-1] for line in (proc / 'maps').read_text().splitlines()
                 if '/libQt6Core.so.' in line})
    version = re.search(r'/libQt6Core\.so\.(\d+)\.(\d+)\.(\d+)$', qt[0]) if len(qt) == 1 else None
    require(version is not None and int(version[1]) == 6 and tuple(map(int, version.groups())) >= (6, 8, 2),
            'The shipping process must actually load Qt 6.8.2 or newer Qt 6')
    return {'pid': ui.main.pid, 'image': str(args.app), 'requestedSha256': expected,
            'runningImageSha256': actual, 'sameExecutableInode': True, 'argv': command[1:],
            'qtCoreImage': qt[0], 'clipboardHelperSha256': digest(args.source)}


def exercise(args, root, isolation):
    result = {'schema': 'gxde.portal.download.v1', 'feature': 'F040', 'status': 'incomplete',
              'entry': '--portal', 'isolation': isolation, 'cases': {}, 'gaps': [],
              'dependencies': [{'file': name, 'sha256': digest(Path(__file__).with_name(name))}
                               for name in ('portal_download.py', 'native_portal.py', 'desktop.py', 'verify.py', 'drag_source.cpp')],
              'evidencePolicy': 'Read-only accessibility observations, physical X11 input, original synthetic inputs/target readbacks, '
                                'owned HTTP receipts, redacted errno plus exact -s 0 ENOSPC lines for owned destination fds; '
                                'full traces and unrelated app logs are not exported. Runtime artifacts are private and not for commit.'}
    ui = source = watch = None
    trace = None
    server_thread = None
    try:
        ui = Portal(args, root)
        downloads, ample = ui.home / 'Downloads', root / 'targets'
        downloads.mkdir(mode=0o700)
        ample.mkdir(mode=0o700)
        ample_space = os.statvfs(ample)
        require(ample_space.f_bavail * ample_space.f_frsize >= 16 * _CAP,
                'Normal download destinations lack safe headroom; never use host disk pressure as the ENOSPC case')
        evidence_space = os.statvfs(args.artifacts)
        require(evidence_space.f_bavail * evidence_space.f_frsize >= 16 * _CAP,
                'Private evidence destination lacks headroom for the bounded synthetic readbacks')
        (args.artifacts / 'inputs').mkdir(mode=0o700)
        (args.artifacts / 'readback').mkdir(mode=0o700)
        directories = {'downloads': downloads, 'ample': ample}
        watch = DestinationWatch()
        for label, directory in directories.items():
            watch.add(directory, label)
        source = Source()
        server_thread = threading.Thread(target=source.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        server_thread.start()
        fixtures = {}
        for path, raw in source.bodies.items():
            filename = path.split('?', 1)[0].rsplit('/', 1)[1]
            fixtures[path] = retain(args.artifacts, 'inputs/' + filename, raw)
        result['source'] = {'address': '127.0.0.1', 'port': _PORT, 'fixtures': fixtures}
        result['oldCompletedFixture'] = retain(args.artifacts, 'inputs/previously-completed.bin', _OLD)
        # The launch helper only uses artifacts for its raw log, not UI captures.
        # Write there directly: evidence and /tmp need not share a filesystem.
        ui.artifacts = root
        try:
            ui.launch()
        finally:
            ui.artifacts = args.artifacts
        result['process'] = process_identity(ui, args)
        result['window'] = {'pid': ui.main.pid, 'xid': ui.xid}
        ui.find('DSH 未连接：仅在本机暂存，未发送。')
        result['isolation']['dsh'] = 'Unconfigured private HOME; observed offline notice; no host/model receiver or launch URL injected'
        result['isolation']['home'] = str(ui.home)
        result['isolation']['standardDownloads'] = str(downloads)
        cases = DownloadCases(ui, source, watch, directories, result)
        ui.stage_text(source.url('sample.bin'), 'sample.bin')
        require(source.mark() == {'connections': 0, 'requests': 0}, 'Staging a link made an unsolicited source request')

        for key, filename in (('default-download', 'sample.bin'), ('default-collision', 'sample (1).bin')):
            state, evidence = cases.begin(key, 'sample.bin')
            cases.menu('sample.bin', '下载', evidence)
            cases.success(state, evidence, 'sample.bin', downloads / filename)

        state, evidence = cases.begin('save-as-fresh', 'sample.bin')
        fresh = ample / 'fresh.bin'
        cases.picker('sample.bin', fresh, state, evidence)
        cases.accept_picker(state, evidence)
        cases.success(state, evidence, 'sample.bin', fresh)

        state, evidence = cases.begin('picker-cancel', 'sample.bin')
        cases.picker('sample.bin', ample / 'cancelled.bin', state, evidence)
        cases.button('Cancel')
        cases.dialog_closed(_SAVE)
        cases.cancelled(state, evidence)

        existing = ample / 'existing.bin'
        existing.write_bytes(_OLD)
        for key, choice in (('replace-no', '取消'), ('existing-picker-cancel-after-no', 'Cancel'), ('replace-yes', '替换')):
            state, evidence = cases.begin(key, 'sample.bin')
            evidence['oldCompletedFile'] = facts(existing.read_bytes())
            cases.picker('sample.bin', existing, state, evidence)
            if choice == 'Cancel':
                cases.button('Cancel')
                cases.dialog_closed(_SAVE)
                cases.cancelled(state, evidence)
            else:
                cases.accept_picker(state, evidence, replace=True)
                evidence['overwrite']['choice'] = choice
                cases.button(choice)
                cases.dialog_closed(_REPLACE)
                if choice == '取消':
                    # Cancellation ends this action. The next case independently opens and cancels a new picker.
                    cases.cancelled(state, evidence)
                else:
                    cases.success(state, evidence, 'sample.bin', existing)
            if choice != '替换':
                unchanged = existing.read_bytes()
                require(unchanged == _OLD, 'Refusing replacement changed the previously completed bytes')
                evidence['targetReadback'] = {'absolutePath': str(existing), 'oldBytesUnchanged': True,
                    **retain(args.artifacts, 'readback/' + key + '-old.bin', unchanged)}

        limited, capacity = bounded_tmpfs(root, isolation['outerNamespaces'])
        if limited is None:
            result['gaps'].append(capacity)
            result['cases']['replace-enospc'] = {'status': 'gap', **capacity}
            result['cases']['same-link-retry'] = {'status': 'gap', 'reason': 'No safe capped failure was attempted; a successful first download is not a retry'}
        else:
            result['isolation']['boundedTmpfs'] = capacity
            selected = limited / 'completed.bin'
            selected.write_bytes(_OLD)
            require(selected.read_bytes() == _OLD, 'Failed to seed a completed file on the attested private tmpfs')
            directories['limited'] = limited
            watch.add(limited, 'limited')
            before_staging = source.mark()
            ui.stage_text(source.url('large.bin'), 'large.bin')
            require(source.mark() == before_staging, 'Staging the large link made a request')
            state, evidence = cases.begin('replace-enospc', 'large.bin')
            evidence['oldCompletedFile'] = facts(_OLD)
            evidence['bodyLargerThanCap'] = len(source.bodies['/large.bin?f040=1']) > capacity['capacityBytes']
            require(evidence['bodyLargerThanCap'], 'ENOSPC body must exceed the independently verified filesystem limit')
            evidence['availableAfterSeed'] = os.statvfs(limited).f_bavail * os.statvfs(limited).f_frsize
            cases.picker('large.bin', selected, state, evidence)
            cases.accept_picker(state, evidence, replace=True)
            trace = WriteTrace(ui, root)
            tracing_gap = trace.start()
            if tracing_gap:
                result['gaps'].append(tracing_gap)
            evidence['overwrite']['choice'] = '替换'
            cases.button('替换')
            cases.dialog_closed(_REPLACE)
            evidence['notice'] = cases.notice('下载失败：', failure=True)
            evidence['sourceReceipt'] = cases.receipt(state, 'large.bin', completed=False)
            if tracing_gap:
                require('ENOSPC' in evidence['notice'] or 'No space left on device' in evidence['notice'],
                        'Without syscall evidence the diagnostic must explicitly identify ENOSPC, not permissions or another error')
                evidence['errnoEvidence'] = {'verified': False, 'diagnostic': evidence['notice'], 'gap': tracing_gap}
            else:
                evidence['errnoEvidence'] = trace.evidence(selected, args.artifacts)
            trace.close()
            unchanged = selected.read_bytes()
            require(unchanged == _OLD, 'Failed replacement destroyed the old completed file')
            require({key: snapshot(path) for key, path in directories.items()} == state['files'],
                    'Failed replacement changed an old file or left a temporary/partial download')
            evidence['targetReadback'] = {'absolutePath': str(selected), 'oldBytesUnchanged': True,
                **retain(args.artifacts, 'readback/replace-enospc-old.bin', unchanged)}
            evidence['destinationEvents'] = watch.drain()
            evidence['noLeftovers'] = True
            evidence['successNoticeObserved'] = False
            evidence['screen'] = ui.capture('replace-enospc-failed')
            evidence['status'] = 'gap' if tracing_gap else 'passed'
            require(not any(value.startswith('下载完成：') for value in cases.observed_notices()), 'ENOSPC showed success')

            # No re-staging, row replacement, URL editing, or new process: retry the exact original link.
            state, evidence = cases.begin('same-link-retry', 'large.bin')
            retry = ample / 'retry.bin'
            free = os.statvfs(ample)
            evidence['ampleAvailableBytes'] = free.f_bavail * free.f_frsize
            require(evidence['ampleAvailableBytes'] > 2 * len(source.bodies['/large.bin?f040=1']),
                    'The retry destination is not ample storage')
            cases.picker('large.bin', retry, state, evidence)
            cases.accept_picker(state, evidence)
            cases.success(state, evidence, 'large.bin', retry)
            evidence['originalAfterRetry'] = cases.preserved('large.bin')
            require(selected.read_bytes() == _OLD, 'Retry on ample storage changed the old capped destination')

        result['originalAfterAllCases'] = cases.preserved('sample.bin')
        ui.find('DSH 未连接：仅在本机暂存，未发送。')
        accepted_stages = ['default-download', 'default-collision', 'save-as-fresh', 'replace-yes']
        if limited is not None:
            accepted_stages += ['replace-enospc', 'same-link-retry']
        require([row['stage'] for row in source.rows()] == accepted_stages
                and source.mark() == {'connections': len(accepted_stages), 'requests': len(accepted_stages)},
                'Extra or delayed HTTP activity escaped the per-action observations')
        result['status'] = 'gap' if result['gaps'] else 'passed'
    except Exception as error:
        result['status'] = 'failed'
        result['error'] = {'type': type(error).__name__, 'message': str(error)[:1000]}
        raise
    finally:
        if trace is not None:
            trace.close()
        if ui is not None:
            ui.close()
        if source is not None:
            source.shutdown()
            source.server_close()
            if server_thread is not None:
                server_thread.join(timeout=2)
            result['sourceReceipts'] = source.rows()
            result['sourceCounts'] = source.mark()
        if watch is not None:
            watch.close()
        write_result(args.artifacts, result)
    return 2 if result['gaps'] else 0


def private_worker(args):
    root = args.private_root.resolve(strict=True)
    require(root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0, 'Worker root is not private')
    require(Path(os.environ['HOME']).resolve() == root / 'home', 'Worker inherited a personal HOME')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Worker inherited a display')
    outer = json.loads((root / 'outer-namespaces.json').read_text())
    current = namespaces()
    require(all(current[key] != outer[key] for key in outer), 'Worker lacks independent user/net/mount namespaces')
    require({row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'},
            'Private network must have only loopback')
    if args.private_worker == 'net':
        # Xvfb's abstract sockets are isolated by --net. Isolate its filesystem sockets too;
        # never remove or lock a display number in the host's /tmp.
        require(not any(row['propagation'] for row in mount_rows()), 'Mounts must be private before binding X11 sockets')
        sockets = root / 'x11-sockets'
        sockets.mkdir(mode=0o700)
        sockets.chmod(0o1777)
        sp.run(['mount', '--bind', str(sockets), '/tmp/.X11-unix'], check=True, timeout=5)
        require(os.path.samefile(sockets, '/tmp/.X11-unix'), 'Xvfb socket directory was not isolated')
        sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True, timeout=4)
        command = [sys.executable, str(Path(__file__).resolve()), '--app', str(args.app), '--source', str(args.source),
                   '--artifacts', str(args.artifacts), '--private-root', str(root), '--private-worker', 'ui']
        os.execvp('dbus-run-session', ['dbus-run-session', '--', *command])
    require(os.environ.get('DBUS_SESSION_BUS_ADDRESS', '').startswith('unix:'), 'Private D-Bus session missing')
    with ExitStack() as stack:
        boot_display(stack, root, isolated_socket_dir=True)
        return exercise(args, root, {'outerNamespaces': outer, 'workerNamespaces': current,
                                    'interfaces': ['lo'], 'display': 'private authenticated Xvfb / xcb',
                                    'sessionBus': 'private dbus-run-session', 'accessibility': 'read-only observations'})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'source', 'artifacts'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--private-worker', choices=('net', 'ui'), help=argparse.SUPPRESS)
    parser.add_argument('--private-root', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    args.app = args.app.resolve(strict=True)
    args.source = args.source.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.private_worker:
        require(args.private_root is not None, 'Private worker root missing')
        return private_worker(args)
    require(args.private_root is None, 'Private root is internal to the isolated launcher')
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts))
    code = 1
    with tempfile.TemporaryDirectory(prefix='gxde-download-') as temporary:
        root = Path(temporary)
        (root / 'outer-namespaces.json').write_text(json.dumps(namespaces()) + '\n')
        env = {'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
               'HOME': str(root / 'home'), 'USERPROFILE': str(root / 'home'),
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'PYTHONDONTWRITEBYTECODE': '1'}
        (root / 'home').mkdir(mode=0o700)
        for key, directory in (('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'), ('XDG_CACHE_HOME', 'cache'),
                               ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime')):
            (root / directory).mkdir(mode=0o700)
            env[key] = str(root / directory)
        command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private',
                   '--fork', '--kill-child=SIGTERM', sys.executable, str(Path(__file__).resolve()),
                   '--app', str(args.app), '--source', str(args.source), '--artifacts', str(args.artifacts),
                   '--private-worker', 'net', '--private-root', str(root)]
        process = None
        try:
            process = sp.Popen(command, cwd=root, env=env, start_new_session=True)
            code = process.wait(timeout=125)
        except (OSError, sp.TimeoutExpired) as error:
            if process is not None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except sp.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            if not (args.artifacts / 'result.json').exists():
                write_result(args.artifacts, {'schema': 'gxde.portal.download.v1', 'feature': 'F040', 'status': 'failed',
                                              'phase': 'private-launcher', 'error': {'type': type(error).__name__,
                                                                                  'message': str(error)[:1000]}})
        if not (args.artifacts / 'result.json').exists():
            write_result(args.artifacts, {'schema': 'gxde.portal.download.v1', 'feature': 'F040', 'status': 'failed',
                                          'phase': 'private-launcher', 'exitCode': code,
                                          'error': {'message': 'Private namespace/display launch failed; no host fallback attempted'}})
    print('F040 original result:', args.artifacts / 'result.json', flush=True)
    return code if code >= 0 else 1


if __name__ == '__main__':
    sys.exit(main())
