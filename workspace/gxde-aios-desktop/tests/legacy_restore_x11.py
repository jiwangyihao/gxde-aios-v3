#!/usr/bin/env python3
"""SE-34/LX-03: installed Restore-to-new-file, on one private offline X11 seat.

Use --help for the explicit inputs. --mode labels evidence, not expectations:
a baseline failure remains a failure (exit 1), but focus/readability failures do
not skip subsequent file operations. Only XTEST input changes the application;
AT-SPI, X properties, /proc, syscall traces and files are read-only observations.
No Host, controller hook, replacement chooser, live session or preseeded archive.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import time
import traceback
from types import SimpleNamespace
from urllib.parse import unquote

# These imports expose observers only; none of their scenario/launcher functions
# run here. In particular this does not import or run the SE-37 journey.
from attachments.desktop import _Accessibility, _private_environment
from attachments.verify import line
from d1_native_controls import _Witness, _inside
from portal_popup_x11 import MAIN, same_caption

WORK = Path('/tmp/restore-work')
OUT = Path('/tmp/restore-artifacts')
ARCHIVE = '旧版聊天归档'
IMPORT = '导入旧 chat.json'
RESTORE = '恢复到新文件'
STATUS = '旧版聊天归档状态'
OPEN = '导入旧版聊天文件'
SAVE = '恢复旧版聊天到新文件'
CONVERSATIONS = 'Chat 与 Code 工作区历史会话'
FILE_NAME = ('File name:', '文件名称：', '文件名：', '文件名:')
FOCUSED, SELECTED = 1 << 12, 1 << 23
PROPERTIES = 'org.freedesktop.DBus.Properties'
ACCESSIBLE = 'org.a11y.atspi.Accessible'
TEXT = 'org.a11y.atspi.Text'
SIZE = (740, 640)
SCREEN = (980, 760)
FIXTURE_SHA256 = 'd31a0787600af1a1d6211960931c9d799c06816bd9593df57fe1d5e491100ee7'


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(path):
    info = path.lstat()
    value = {'mode': stat.S_IMODE(info.st_mode), 'device': info.st_dev,
             'inode': info.st_ino, 'size': info.st_size, 'mtimeNs': info.st_mtime_ns,
             'ctimeNs': info.st_ctime_ns, 'links': info.st_nlink}
    if stat.S_ISREG(info.st_mode):
        value.update(kind='file', sha256=digest(path))
    elif stat.S_ISDIR(info.st_mode):
        value['kind'] = 'directory'
    elif stat.S_ISLNK(info.st_mode):
        value.update(kind='symlink', target=os.readlink(path))
    else:
        value['kind'] = 'special'
    return value


def inventory(root):
    # Deliberately exclude atime: reading an original is not a mutation.
    return {str(p.relative_to(root)): record(p) for p in [root, *sorted(root.rglob('*'))]}


def intersect(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (left, top, right - left, bottom - top) if right > left and bottom > top else None


def fixture(path):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == FIXTURE_SHA256 and len(raw) == 2061,
            'Supply the byte-exact self-owned CC0 chat-recovery-v1.json, not personal history')
    data = json.loads(raw)
    require(data['x-fixture']['license'] == 'CC0-1.0', 'Fixture license is not CC0')
    rows = [('Chat', '', row) for row in data['conversations']]
    rows += [('Code', workspace['path'], row) for workspace in data['workspaces'] for row in workspace['sessions']]
    require(len(rows) == 3 and rows[-1][0] == 'Code' and len({r[1] for r in rows}) == 3
            and len({r[2]['id'] for r in rows}) == 1 and len({r[2]['title'] for r in rows}) == 1,
            'Fixture must disambiguate Chat and two same-title/same-ID Code scopes')
    return raw, rows


class Evidence:
    def __init__(self, request):
        self.value = {'feature': '2105-RESTORE-FILE', 'mode': request['mode'], 'complete': False,
                      'checks': [], 'observations': {}, 'services': [], 'application': {},
                      'inputPolicy': 'XTEST only; AT-SPI and files are read-only observers',
                      'hostSupplied': False}
        self.sequence = 0

    def event(self, **value):
        with (OUT / 'commands.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'monotonicNs': time.monotonic_ns(), **value}, ensure_ascii=False) + '\n')

    def check(self, name, ok, **details):
        self.value['checks'].append({'name': name, 'ok': bool(ok), **details})
        self.flush()
        return bool(ok)

    def flush(self):
        save(OUT / 'worker-result.json', self.value)

    def run(self, *argv, allowed=(0,), timeout=6):
        argv = list(map(str, argv))
        self.sequence += 1
        self.event(command=self.sequence, argv=argv)
        try:
            result = sp.run(argv, stdin=sp.DEVNULL, capture_output=True, text=True,
                            errors='replace', timeout=timeout)
        except sp.TimeoutExpired as error:
            self.event(command=self.sequence, timeout=True,
                       stdout=os.fsdecode(error.stdout or b''), stderr=os.fsdecode(error.stderr or b''))
            raise
        self.event(command=self.sequence, exit=result.returncode, stdout=result.stdout, stderr=result.stderr)
        require(result.returncode in allowed, 'Command failed: ' + shlex.join(argv))
        return result.stdout.strip()

    def start(self, name, argv, *, pipe=False):
        self.event(start=name, argv=list(map(str, argv)))
        with (OUT / (name + '.stderr.log')).open('wb') as error:
            with (OUT / (name + '.stdout.log')).open('wb') as output:
                process = sp.Popen(list(map(str, argv)), stdin=sp.DEVNULL,
                                   stdout=sp.PIPE if pipe else output, stderr=error, cwd=WORK)
        receipt = {'name': name, 'pid': process.pid, 'argv': list(map(str, argv))}
        return process, receipt


def until(label, predicate, process=None, timeout=8):
    deadline = time.monotonic() + timeout
    while True:
        if process is not None:
            require(process.poll() is None, 'Owned application exited while waiting for ' + label)
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, 'Timed out: ' + label)
        time.sleep(.06)


def retire(process, receipt):
    # A cleanup exit is never reported as a native application exit.
    receipt['exitBeforeTeardown'] = process.poll()
    receipt['teardownSignals'] = []
    if process.poll() is None:
        receipt['teardownSignals'].append('SIGTERM')
        process.terminate()
        try:
            process.wait(timeout=3)
        except sp.TimeoutExpired:
            receipt['teardownSignals'].append('SIGKILL')
            process.kill()
            process.wait(timeout=3)
    receipt['exitAfterTeardown'] = process.returncode


def seat(evidence, services):
    auth = WORK / 'Xauthority'
    field = lambda value: struct.pack('!H', len(value)) + value
    auth.write_bytes(struct.pack('!H', 65535) + field(b'') + field(b'')
                     + field(b'MIT-MAGIC-COOKIE-1') + field(secrets.token_bytes(16)))
    auth.chmod(0o600)
    x, receipt = evidence.start('xvfb', ['Xvfb', '-displayfd', '1', '-auth', auth, '-nolisten', 'tcp',
        '-screen', '0', f'{SCREEN[0]}x{SCREEN[1]}x24', '-dpi', '96', '-noreset', '-nolock'], pipe=True)
    services.append((x, receipt))
    number = line(x.stdout.fileno(), 12)
    evidence.event(service='xvfb', readiness=number)
    require(number.isdecimal(), 'Xvfb did not provide its private display')
    os.environ.update(DISPLAY=':' + number, XAUTHORITY=str(auth), GXDE_ATTACHMENT_XVFB_PID=str(x.pid))
    evidence.run('xdpyinfo')
    wm, receipt = evidence.start('openbox', ['openbox', '--sm-disable'])
    services.append((wm, receipt))
    until('private window manager', lambda: 'window id #' in evidence.run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), wm)
    access, receipt = evidence.start('access-bus', ['dbus-daemon', '--session', '--nofork', '--nopidfile',
                                    '--address=unix:path=' + str(WORK / 'access-bus'), '--print-address=1'], pipe=True)
    services.append((access, receipt))
    address = line(access.stdout.fileno(), 4)
    evidence.event(service='access-bus', readiness=address)
    require(address.startswith('unix:path=' + str(WORK / 'access-bus')), 'Unexpected accessibility bus')
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    evidence.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address)
    _private_environment(WORK)
    evidence.value['seat'] = {'display': os.environ['DISPLAY'], 'xvfbPid': x.pid,
                              'accessibilityBus': address, 'screen': SCREEN, 'requestedWindow': SIZE}


class Native:
    tree, text = _Witness.tree, _Witness.text

    def __init__(self, process, evidence):
        self.app, self.evidence = process, evidence
        self.access = _Accessibility()
        self.proof = SimpleNamespace(app=process, until=lambda predicate, label: until(label, predicate, process))
        self.identity = (Path(f'/proc/{process.pid}/stat').read_text().rsplit(')', 1)[1].split()[19])

    def window(self, title):
        ids = self.evidence.run('xdotool', 'search', '--all', '--onlyvisible', '--pid', self.app.pid,
                                '--name', '^' + re.escape(title), allowed=(0, 1)).split()
        matches = []
        for xid in ids:
            name = self.evidence.run('xdotool', 'getwindowname', xid)
            if not same_caption(name, title):
                continue
            pid = int(self.evidence.run('xdotool', 'getwindowpid', xid))
            require(pid == self.app.pid, 'Native window does not belong to the installed QApplication')
            values = dict(line.split('=', 1) for line in self.evidence.run('xdotool', 'getwindowgeometry', '--shell', xid).splitlines())
            properties = self.evidence.run('xprop', '-id', xid, '_NET_WM_PID', 'WM_CLASS', 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE')
            matches.append({'xid': int(xid), 'pid': pid, 'title': name, 'properties': properties,
                            'rect': [int(values[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT')]})
        require(len(matches) <= 1, 'Ambiguous native owner: ' + title)
        return matches[0] if matches else None

    def nodes(self, title=ARCHIVE):
        require(self.app.poll() is None, 'Installed QApplication exited')
        require(Path(f'/proc/{self.app.pid}/stat').read_text().rsplit(')', 1)[1].split()[19] == self.identity,
                'Observed PID was reused')
        return self.tree(title)

    def find(self, names, title=ARCHIVE, *, role=None, editable=False):
        if isinstance(names, str):
            names = (names,)
        clean = lambda name: re.sub(r'\([A-Za-z]\)', '', name.replace('&', ''))
        names = tuple(clean(name) for name in names)
        def match():
            values = [n for n in self.nodes(title) if n.visible and clean(n.name) in names
                      and (role is None or n.role == role) and (not editable or 'EditableText' in n.interfaces)]
            require(len(values) <= 1, 'Ambiguous native control: ' + repr(names))
            return values[0] if values else None
        return until('control ' + repr(names), match, self.app)

    def key(self, key):
        self.evidence.run('xdotool', 'key', '--clearmodifiers', key)
        time.sleep(.06)

    def type(self, value):
        self.evidence.run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', value)

    def click(self, node, title=ARCHIVE, *, viewport=None, recovery=False):
        rect = intersect(node.rect, viewport) if viewport else node.rect
        require(node.enabled and rect and _inside(rect, (0, 0, *SCREEN)), 'Native input target is not on the private screen')
        if title is not None:
            owner = self.window(title)
            require(owner and _inside(rect, owner['rect']), 'Native input target lies outside its owned window')
        x, y, width, height = rect
        self.evidence.event(input='click', control=node.record(), point=[x + width // 2, y + height // 2], recovery=recovery)
        self.evidence.run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        time.sleep(.08)

    def focus_snapshot(self, nodes=None):
        nodes = self.nodes() if nodes is None else nodes
        return {'activeXid': int(self.evidence.run('xdotool', 'getactivewindow')),
                'focusXid': int(self.evidence.run('xdotool', 'getwindowfocus')),
                'focusPid': int(self.evidence.run('xdotool', 'getwindowfocus', 'getwindowpid')),
                'controls': [n.record() for n in nodes if n.states & FOCUSED]}

    def focus_return(self, stage):
        # Observe first. No click, activation, key, or status scrolling before this.
        window = self.window(ARCHIVE)
        deadline = time.monotonic() + 1
        samples = []
        while True:
            nodes = self.nodes()
            observed = self.focus_snapshot(nodes)
            matched = [n for n in nodes if n.name == RESTORE and n.enabled and n.states & FOCUSED]
            ok = bool(matched) and observed['activeXid'] == window['xid'] and observed['focusPid'] == self.app.pid
            samples.append(observed)
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(.05)
        self.evidence.check(stage + '-returns-focus-to-restore', ok, samples=samples)

    def navigate_restore(self):
        # This is explicit user navigation, not a replacement for the preceding
        # focus-return observation. Baseline/candidate use identical recovery.
        nodes = self.nodes()
        if any(n.name == RESTORE and n.enabled and n.states & FOCUSED for n in nodes):
            return
        self.evidence.event(input='explicit-focus-navigation', target=RESTORE)
        window = self.window(ARCHIVE)
        self.evidence.run('xdotool', 'windowactivate', '--sync', window['xid'])
        for _ in range(32):
            self.key('Tab')
            if any(n.name == RESTORE and n.enabled and n.states & FOCUSED for n in self.nodes()):
                return
        raise AssertionError('Native Tab navigation did not reach Restore')

    def capture(self, stage, title=ARCHIVE):
        from PIL import ImageGrab
        window = self.window(title)
        require(window and _inside(window['rect'], (0, 0, *SCREEN)), 'Cannot crop an off-screen or unowned window')
        x, y, w, h = window['rect']
        with ImageGrab.grab(bbox=(x, y, x + w, y + h), xdisplay=os.environ['DISPLAY']) as image:
            image.save(OUT / (stage + '.png'))
        value = {'window': window, 'tree': [n.record() for n in self.nodes(title)], 'image': stage + '.png'}
        save(OUT / (stage + '-native.json'), value)
        return value

    def selection(self, archive_id, target):
        index, kind, workspace, row = target
        nodes = self.nodes()
        archives = [n for n in nodes if n.states & SELECTED and n.name.startswith('打开归档：')]
        conversations = [n for n in nodes if n.states & SELECTED and n.name.startswith(('聊天：', '代码：'))]
        label = '代码：' + workspace + '：' + row['title']
        require([n.name for n in archives] == ['打开归档：' + archive_id], 'Selected source archive changed')
        require(len(conversations) == 1 and conversations[0].name == label, 'Selected Code workspace/title changed')
        node = conversations[0]
        description = str(self.access._call(node.bus, node.path, PROPERTIES, 'Get', ACCESSIBLE, 'Description'))
        require(description == f"原始会话序号：{index + 1}；旧 ID：{row['id']}", 'Selected original ordinal/ID changed')
        require([n.name for n in nodes if n.name.startswith('正在查看：')] == ['正在查看：' + label], 'Transcript scope changed')
        bodies = {}
        for item in nodes:
            match = re.fullmatch(r'历史正文：(\d+)：(.+)', item.name)
            if not match or 'Text' not in item.interfaces:
                continue
            ordinal = int(match[1]) - 1
            require(0 <= ordinal < len(row['messages']), 'Unexpected historical message')
            expected = row['messages'][ordinal]
            actual = self.text(item).replace('\u2029', '\n')
            require(match[2] == expected['role'] and actual == expected['content'], 'Native transcript differs from the selected original scope')
            bodies[item.name] = actual
        require(bodies, 'No actual historical message readback')
        return {'archive': archive_id, 'ordinal': index + 1, 'kind': kind, 'workspace': workspace,
                'id': row['id'], 'title': row['title'], 'description': description, 'bodies': bodies}

    def picker(self, destination, stage, *, importing=False, cancel=False):
        title = OPEN if importing else SAVE
        if importing:
            self.click(self.find(IMPORT))
        else:
            self.navigate_restore()
            self.key('space')
        window = until('platform QFileDialog', lambda: self.window(title), self.app)
        archive = self.window(ARCHIVE)
        require(window['xid'] != archive['xid'], 'Chooser is not a separate native window')
        # Retain platform widget roles, editor and native transient relation; GX
        # feedback is observed later under the archive's distinct QQuick window.
        self.evidence.value['observations'][stage + '-picker'] = {'platform': 'QFileDialog', 'window': window,
                                                                 'archiveXid': archive['xid']}
        self.key('ctrl+l')
        self.type(str(destination.parent))
        self.key('Return')
        self.key('Tab')  # Leave the native completer before its grab consumes a file click.
        self.capture(stage + '-platform-picker', title)
        filename = self.find(FILE_NAME, title, editable=True)
        if destination.exists():
            def row():
                nodes = self.nodes(title)
                parents = {n.path: n for n in nodes}
                def shown(node):
                    while node is not None:
                        if not node.visible:
                            return False
                        node = parents.get(node.parent)
                    return True
                matches = [n for n in nodes if shown(n) and n.name == destination.name
                           and n.role in ('table cell', 'list item', 'tree item') and _inside(n.rect, window['rect'])]
                require(len(matches) <= 1, 'Ambiguous actual existing-file row')
                return matches[0] if matches else None
            self.click(until('real existing-file row', row, self.app), title)
        else:
            self.click(filename, title)
            self.key('ctrl+a')
            self.type(destination.name)
            self.key('Tab')  # Dismiss the platform completer without accepting another name.
        chosen = self.text(self.find(FILE_NAME, title, editable=True))
        self.evidence.value['observations'][stage + '-picker']['filenameReadback'] = chosen
        require(chosen in (destination.name, str(destination)), 'Native filename editor differs from the intended path')
        if stage == 'cancel':
            self.capture('cancel-typed-native-chooser', title)
        names = ('Cancel', '取消') if cancel else ('Open', '打开') if importing else ('Save', '保存')
        self.click(self.find(names, title, role='push button'), title)
        until('platform chooser closes without an overwrite confirmation', lambda: not self.window(title), self.app)
        return window

    def feedback(self, expected):
        def finished():
            nodes = self.nodes()
            statuses = [n for n in nodes if n.name == STATUS and 'Text' in n.interfaces]
            require(len(statuses) <= 1, 'Ambiguous application feedback')
            return statuses and self.text(statuses[0]).replace('\u2029', '\n') == expected and any(
                n.name == RESTORE and n.enabled for n in nodes)
        until('actual GX feedback: ' + expected, finished, self.app)

    def readable(self, stage, expected):
        """Observe whole feedback, its painted selection and independent native clipboard text."""
        from PIL import ImageGrab, ImageChops
        nodes = self.nodes()
        status = next(n for n in nodes if n.name == STATUS and 'Text' in n.interfaces)
        window = self.window(ARCHIVE)
        viewport = intersect(status.rect, window['rect'])
        by_path = {n.path: n for n in nodes}
        parent = status.parent
        while parent in by_path:
            ancestor = by_path[parent]
            if ancestor.rect[2] > 0 and ancestor.rect[3] > 0 and viewport:
                viewport = intersect(viewport, ancestor.rect)
            parent = ancestor.parent
        actual = self.text(status).replace('\u2029', '\n')
        observation = {'text': actual, 'expected': expected, 'control': status.record(),
                       'window': window, 'viewport': viewport,
                       'visibilityBasis': 'Initial viewport crop, whole-text selection and independent clipboard; no character-extents or caret-navigation claim'}
        self.evidence.value['observations'][stage + '-readability'] = observation
        require(viewport and _inside(viewport, window['rect']) and window['rect'][2] <= SIZE[0],
                'Feedback viewport is not inside the narrow owned window')
        x, y, width, height = viewport
        def image():
            return ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']).convert('RGB')
        initial = stage + '-feedback.png'
        before = image()
        before.save(OUT / initial)
        observation['image'] = initial
        # The operation's return focus was recorded before this explicit reading action.
        self.click(status, viewport=viewport)
        def copied(label):
            self.evidence.run('/tmp/clipboard-reader', '--clear-clipboard')
            self.key('ctrl+c')
            argv = ['/tmp/clipboard-reader', '--read-clipboard']
            self.evidence.event(observer='clipboard', argv=argv)
            value = sp.run(argv, stdin=sp.DEVNULL, capture_output=True, timeout=5, check=True).stdout
            name = stage + '-' + label + '-clipboard.txt'
            (OUT / name).write_bytes(value)
            self.evidence.event(observer='clipboard', exit=0, file=name, bytes=len(value),
                                sha256=hashlib.sha256(value).hexdigest())
            return value
        self.key('ctrl+a')
        value = copied('whole')
        selected = self.find(STATUS)
        count = int(self.access._call(selected.bus, selected.path, TEXT, 'GetNSelections'))
        span = tuple(map(int, self.access._call(selected.bus, selected.path, TEXT, 'GetSelection', self.access.dbus.Int32(0)))) if count else None
        wanted = (0, len(expected.encode('utf-16-le')) // 2)
        after = image()
        after.save(OUT / (stage + '-feedback-selected.png'))
        changed = sum(max(pixel) > 40 for pixel in ImageChops.difference(before, after).getdata())
        observation.update(selection=span, expectedSelection=wanted, changedPixels=changed, copied=value.decode('utf-8'))
        self.evidence.check(stage + '-feedback-complete-text',
                            actual == expected and value == expected.encode('utf-8') and span == wanted)
        self.evidence.check(stage + '-feedback-selection-painted', changed >= len(expected) * 8)


def trace_observation(request):
    """Decode the application's real descendants; never invoke a second CLI."""
    executions, calls, internet, mutations = [], [], [], []
    quoted = r'"(?:\\x[0-9a-fA-F]{2})*"'
    def decode(word):
        return bytes.fromhex(word[1:-1].replace('\\x', ''))
    for path in sorted(OUT.glob('desktop.strace.*')):
        pid = int(path.suffix[1:])
        bodies, pending = [], {}
        for raw in path.read_text(errors='replace').splitlines():
            body = re.sub(r'^\d+\.\d+\s+', '', raw)
            unfinished = re.match(r'(\w+)\(.*<unfinished \.\.\.>$', body)
            resumed = re.match(r'<\.\.\. (\w+) resumed>(.*)', body)
            if unfinished:
                pending[unfinished[1]] = body.split('<unfinished ...>')[0]
                continue
            if resumed:
                body = pending.pop(resumed[1], '') + resumed[2]
            bodies.append(body)
        exit_code, arguments = None, None
        for body in bodies:
            ended = re.fullmatch(r'\+\+\+ exited with (\d+) \+\+\+', body)
            if ended:
                exit_code = int(ended[1])
            if body.startswith('execve(') and body.endswith('= 0'):
                match = re.match(r'execve\((' + quoted + r'), \[(.*?)\],', body)
                require(match and '...' not in match[2], 'Incomplete raw exec observation')
                executable = os.fsdecode(decode(match[1]))
                argv = [os.fsdecode(decode(word)) for word in re.findall(quoted, match[2])]
                executions.append({'pid': pid, 'executable': executable, 'argv': argv})
                if executable == '/tmp/pinned-node' and len(argv) >= 2 and argv[1] == request['cli']:
                    arguments = argv[2:]
            if re.match(r'(connect|sendto|sendmsg|sendmmsg|bind)\(', body) and re.search(r'AF_INET6?\b', body):
                internet.append({'pid': pid, 'syscall': body, 'successfulBind': body.startswith('bind(') and body.endswith('= 0')})
            if re.match(r'(open|openat|openat2|creat|mkdir|mkdirat|rename|renameat|renameat2|unlink|unlinkat)\(', body):
                if body.startswith(('open', 'creat')) and not re.search(r'O_(WRONLY|RDWR|CREAT|TRUNC)', body):
                    continue
                paths = [os.fsdecode(decode(word)) for word in re.findall(quoted, body)]
                mutations.append({'pid': pid, 'paths': paths, 'syscall': body})
        if arguments is None:
            continue
        streams = {1: bytearray(), 2: bytearray()}
        for body in bodies:
            write = re.match(r'write(v)?\(([12]), (.*)\)\s+=\s+(\d+)$', body)
            if not write:
                continue
            chunks = b''.join(decode(word) for word in re.findall(quoted, write[3]))
            count = int(write[4])
            require(len(chunks) >= count, 'Truncated real CLI stdout/stderr')
            streams[int(write[2])].extend(chunks[:count])
        output = {}
        for fd, name in ((1, 'stdout'), (2, 'stderr')):
            filename = f'cli-{pid}.{name}'
            (OUT / filename).write_bytes(streams[fd])
            output[name] = bytes(streams[fd]).decode('utf-8')
            output[name + 'File'] = filename
        calls.append({'pid': pid, 'arguments': arguments, 'exit': exit_code, **output})
    result = {'executions': executions, 'archiveCalls': calls, 'inetAttempts': internet, 'fileMutations': mutations}
    save(OUT / 'observed-commands.json', result)
    return result


def sdk_readback(request, process, evidence):
    maps = Path(f'/proc/{process.pid}/maps').read_text()
    (OUT / 'application.maps').write_text(maps, encoding='utf-8')
    observed = {}
    for row in maps.splitlines():
        fields = row.split(maxsplit=5)
        if len(fields) != 6 or not fields[5].startswith('/'):
            continue
        path = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[5]))
        for role, expected in request['libraries'].items():
            if path == Path(expected['path']):
                value = record(path)
                major, minor = map(lambda v: int(v, 16), fields[3].split(':'))
                require(value['inode'] == int(fields[4]) and value['device'] == os.makedev(major, minor), 'Mapped GX library inode differs')
                observed[role] = value
    ok = set(observed) == set(request['libraries']) and all(
        observed[role]['sha256'] == request['libraries'][role]['sha256'] for role in observed)
    stderr = (OUT / 'desktop.stderr.log').read_text(errors='replace')
    imports = [row for row in stderr.splitlines() if request['qmldir'] in unquote(row)
               and ('locateLocalQmldir' in row or 'importExtension' in row)]
    evidence.check('genuine-gx-sdk-loaded', ok and bool(imports), libraries=observed, importTrace=imports)


def journey(request, process, evidence, raw, rows):
    ui = Native(process, evidence)
    source = WORK / 'source/chat.json'
    destinations = WORK / 'home/Documents/Offline history restored copy'
    guard, cancelled, restored = (destinations / name for name in ('chat.json', 'cancelled-chat.json', 'complete-original-chat.json'))
    archive_id = hashlib.sha256(raw).hexdigest()
    before_source, before_guard = record(source), record(guard)
    archive_before = None
    try:
        main = until('installed main window', lambda: ui.window(MAIN), process)
        evidence.run('xdotool', 'windowsize', main['xid'], *SIZE, 'windowmove', main['xid'], 12, 32,
                     'windowactivate', '--sync', main['xid'])
        until('narrow main geometry', lambda: tuple(ui.window(MAIN)['rect'][2:]) == SIZE, process)
        ui.click(ui.find('桌面菜单', MAIN), MAIN)
        ui.click(ui.find(ARCHIVE, None, role='menu item'), None)
        ui.find(IMPORT)
        ui.picker(source, 'import', importing=True)
        ui.feedback('导入完成，原文件未改动。')
        host_id = (WORK / 'dsh/gxde/host-id').read_text().strip()
        scope = WORK / 'dsh/gxde/legacy-chat' / hashlib.sha256(host_id.encode()).hexdigest()
        snapshot = scope / (archive_id + '.json')
        require(snapshot.read_bytes() == raw, 'UI import did not store the entire original archive')
        archive_before = inventory(WORK / 'dsh')
        save(OUT / 'archive-before.json', archive_before)
        (OUT / 'archive-original.json').write_bytes(snapshot.read_bytes())
        # The target is not selected by duplicated title/ID. The physical list
        # moves to End; native selected state, original ordinal, workspace and
        # distinct original message text all have to agree afterwards.
        selected = next(n for n in ui.nodes() if n.states & SELECTED and n.name.startswith('聊天：'))
        viewport = ui.find(CONVERSATIONS).rect
        ui.click(selected, viewport=viewport)
        ui.key('End')
        ui.key('Return')
        kind, workspace, conversation = rows[-1]
        target = (len(rows) - 1, kind, workspace, conversation)
        selected_before = ui.selection(archive_id, target)
        evidence.value['selectionBefore'] = selected_before
        ui.capture('selected-nonfirst-code')
        sdk_readback(request, process, evidence)

        def unchanged(stage):
            current = {'source': record(source), 'guard': record(guard), 'archive': inventory(WORK / 'dsh'),
                       'selection': ui.selection(archive_id, target), 'cancelledTargetExists': cancelled.exists()}
            save(OUT / (stage + '-readback.json'), current)
            # compare selection identity and actual text, not ephemeral AT-SPI IDs
            ok = (current['source'] == before_source and source.read_bytes() == raw
                  and current['guard'] == before_guard and current['archive'] == archive_before
                  and current['selection'] == selected_before and not cancelled.exists())
            evidence.check(stage + '-originals-and-selection-unchanged', ok, receipt=stage + '-readback.json')
            require(ok, 'File/selection invariants failed after ' + stage)

        ui.picker(cancelled, 'cancel', cancel=True)
        ui.feedback('已取消恢复，未写入文件。')
        ui.focus_return('cancel')
        unchanged('cancel')
        evidence.check('cancel-does-not-create-new-target', not restored.exists() and not cancelled.exists())

        ui.picker(guard, 'existing')
        refusal = '恢复被拒绝：目标已存在，未覆盖。请另选一个新文件。'
        ui.feedback(refusal)
        ui.focus_return('existing')
        evidence.check('gx-refusal-not-platform-overwrite-prompt',
                       any(n.name == '操作失败' and n.visible for n in ui.nodes()) and not ui.window(SAVE))
        unchanged('existing')
        ui.capture('existing-gx-refusal')
        ui.readable('existing', refusal)

        ui.picker(restored, 'new')
        success = f'恢复完成：{restored}（{len(raw)} 字节）。'
        ui.feedback(success)
        ui.focus_return('new')
        unchanged('new')
        restored_record = record(restored)
        restored_bytes = restored.read_bytes()
        evidence.check('new-output-is-entire-original-byte-for-byte', restored_bytes == raw
                       and (restored_record['device'], restored_record['inode']) != (record(snapshot)['device'], record(snapshot)['inode']),
                       actual=restored_record, original=before_source, destination=str(restored))
        (OUT / 'restored-chat.json').write_bytes(restored_bytes)
        ui.capture('new-gx-success')
        ui.readable('new', success)
        evidence.value['fileJourneyComplete'] = True
        evidence.flush()
        ui.click(ui.find('关闭归档'))
        until('archive closed', lambda: not ui.window(ARCHIVE), process)
        main = ui.window(MAIN)
        evidence.run('xdotool', 'windowactivate', '--sync', main['xid'])
        ui.key('alt+F4')
        try:
            code = process.wait(timeout=5)
        except sp.TimeoutExpired:
            code = None
        evidence.value['application']['nativeExit'] = {'action': 'close archive, then Alt+F4 main window',
                                                      'exit': code, 'observedBeforeTeardown': True}
        evidence.check('actual-native-application-exit', code == 0)
        evidence.value['complete'] = True
    finally:
        if archive_before is not None:
            after = inventory(WORK / 'dsh')
            save(OUT / 'archive-after.json', after)
            evidence.check('archive-snapshot-unchanged-at-end', after == archive_before)
        if process.poll() is None and not evidence.value.get('complete'):
            try:
                ui.capture('failure-window')
            except Exception as error:
                evidence.value['failureCaptureError'] = str(error)
        ui.access.close()


def audit(request, evidence, raw):
    trace = trace_observation(request)
    calls = trace['archiveCalls']
    archive_id = hashlib.sha256(raw).hexdigest()
    source = str(WORK / 'source/chat.json')
    destination = WORK / 'home/Documents/Offline history restored copy'
    expected = [('list',), ('import', source), ('show', archive_id),
                ('restore', archive_id, str(destination / 'chat.json')),
                ('restore', archive_id, str(destination / 'complete-original-chat.json'))]
    actual = [tuple(row['arguments']) for row in calls]
    evidence.check('real-cli-exact-ui-operations-no-cancel-write', Counter(actual) == Counter(expected), actual=actual)
    for call in calls:
        existing = call['arguments'] == list(expected[-2])
        good = call['exit'] == (1 if existing else 0)
        if existing:
            good = good and call['stderr'].strip() == 'Recovery target already exists; nothing was overwritten.' and not call['stdout']
        elif call['arguments'] == list(expected[-1]):
            try:
                reply = json.loads(call['stdout'])
                good = good and reply['id'] == archive_id and reply['bytes'] == len(raw)
            except (ValueError, KeyError, TypeError):
                good = False
        evidence.check('real-cli-result-' + str(call['pid']), good, arguments=call['arguments'], exit=call['exit'],
                       stdout=call['stdoutFile'], stderr=call['stderrFile'])
    allowed = {request['app'], '/tmp/pinned-node', str(WORK / 'bin/gxde-chat-history')}
    evidence.check('no-host-or-other-runtime-executed', bool(trace['executions']) and all(
        row['executable'] in allowed and (row['executable'] != '/tmp/pinned-node'
            or len(row['argv']) >= 2 and row['argv'][1] == request['cli']) for row in trace['executions']),
        executions=trace['executions'])
    evidence.check('no-internet-server-created', not any(row['successfulBind'] for row in trace['inetAttempts']),
                   inetAttempts=trace['inetAttempts'], isolation='only private loopback; no route to external/host destinations')
    dsh = inventory(WORK / 'dsh')
    archive_files = {name for name, entry in dsh.items() if entry['kind'] == 'file'}
    identity = WORK / 'dsh/gxde/host-id'
    host_id = identity.read_text().strip() if identity.is_file() else ''
    allowed_files = {'gxde/host-id', 'gxde/legacy-chat/' + hashlib.sha256(host_id.encode()).hexdigest() + '/' + archive_id + '.json'}
    allowed_dirs = {'.', 'gxde', 'gxde/legacy-chat', 'gxde/legacy-chat/' + hashlib.sha256(host_id.encode()).hexdigest()}
    evidence.check('no-live-dsh-session-store', archive_files == allowed_files and all(
        entry['kind'] == 'file' and name in allowed_files or entry['kind'] == 'directory' and name in allowed_dirs
        for name, entry in dsh.items()), inventory=dsh)
    profiles = {name: inventory(WORK / name) for name in ('home', 'config', 'data', 'state', 'agents')}
    save(OUT / 'private-profile-inventory.json', profiles)
    live_names = {'sessions', 'sessions.json', 'sessions.db', 'sessions.sqlite', 'sessions.sqlite3', '.dsh'}
    forbidden = [f'{root}/{path}' for root, entries in profiles.items() for path in entries
                 if any(part in live_names for part in Path(path).parts)]
    evidence.check('no-live-store-in-private-profiles', not forbidden and len(profiles['agents']) == 1, paths=forbidden)
    # The trace also exposes a transient create/delete that a final inventory
    # alone would miss. Archive import temporaries are allowed under legacy-chat.
    transient = [row for row in trace['fileMutations'] if any(
        any(part in live_names for part in Path(path).parts) for path in row['paths'])]
    evidence.check('no-transient-live-session-store-operations', not transient, operations=transient)


def worker(request):
    evidence = Evidence(request)
    services, application = [], None
    raw = b''
    try:
        namespaces = {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'pid', 'mnt')}
        require(all(value != request['outerNamespaces'][kind] for kind, value in namespaces.items()), 'Host namespace inherited')
        require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Personal display inherited')
        require([name for _, name in socket.if_nameindex()] == ['lo'], 'External network interface present')
        require(os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'), 'No private session D-Bus')
        evidence.value['isolation'] = {'namespaces': namespaces, 'interfaces': ['lo'],
                                       'home': os.environ['HOME'], 'dshHome': os.environ['DSH_HOME']}
        raw, rows = fixture(Path('/tmp/input-fixture.json'))
        source = WORK / 'source/chat.json'
        source.write_bytes(raw)
        destination = WORK / 'home/Documents/Offline history restored copy'
        destination.mkdir(parents=True)
        (destination / 'chat.json').write_bytes(b'Owned existing guard: never overwrite this file.\n\x00LX-03\n')
        save(OUT / 'files-before.json', {'source': record(source), 'guard': record(destination / 'chat.json')})
        # PATH shim only selects the pinned Node and genuine supplied entrypoint;
        # it does not inspect, emulate, alter, or manufacture a CLI result.
        command = '#!/bin/sh\nexec /tmp/pinned-node ' + shlex.quote(request['cli']) + ' "$@"\n'
        (WORK / 'bin/gxde-chat-history').write_text(command, encoding='utf-8')
        (WORK / 'bin/gxde-chat-history').chmod(0o700)
        (WORK / 'bin/node').symlink_to('/tmp/pinned-node')
        save(OUT / 'cli-dispatch.json', {'script': command, 'entrypoint': request['cli'], 'node': '/tmp/pinned-node'})
        seat(evidence, services)
        argv = ['strace', '-D', '-ff', '-ttt', '-s', '8192', '-xx', '-e',
                'trace=process,network,%file,write,writev', '-o', str(OUT / 'desktop.strace'), '--', request['app'], '--chat']
        application, app_receipt = evidence.start('desktop', argv)
        evidence.value['application'] = app_receipt
        until('the actual installed ELF', lambda: Path(f'/proc/{application.pid}/exe').resolve() == Path(request['app']), application)
        app_receipt['elfSha256'] = digest(Path(f'/proc/{application.pid}/exe'))
        require(app_receipt['elfSha256'] == request['appSha256'], 'Installed process does not match supplied ELF')
        app_receipt['namespaces'] = {kind: os.readlink(f'/proc/{application.pid}/ns/{kind}') for kind in namespaces}
        require(app_receipt['namespaces'] == namespaces, 'Installed application escaped the private namespaces')
        app_receipt['tracerPid'] = int(next(row.split()[1] for row in Path(f'/proc/{application.pid}/status').read_text().splitlines()
                                          if row.startswith('TracerPid:')))
        require(app_receipt['tracerPid'] > 0, 'No actual application syscall observer')
        journey(request, application, evidence, raw, rows)
    except (Exception, KeyboardInterrupt) as error:
        evidence.check('worker-completed-without-error', False, error={'type': type(error).__name__, 'message': str(error)})
        (OUT / 'worker.traceback.log').write_text(traceback.format_exc(), encoding='utf-8')
    finally:
        if application is not None:
            retire(application, evidence.value['application'])
            tracer = evidence.value['application'].get('tracerPid')
            if tracer:
                def finished():
                    try:
                        return Path(f'/proc/{tracer}/stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z'
                    except FileNotFoundError:
                        return True
                try:
                    until('trace completion', finished, timeout=3)
                    evidence.check('trace-complete', True)
                except AssertionError as error:
                    evidence.check('trace-complete', False, error=str(error))
            try:
                audit(request, evidence, raw)
            except Exception as error:
                evidence.check('post-run-audit', False, error=str(error))
                (OUT / 'audit.traceback.log').write_text(traceback.format_exc(), encoding='utf-8')
        for process, receipt in reversed(services):
            retire(process, receipt)
            evidence.value['services'].append(receipt)
        evidence.value['screenshots'] = [path.name for path in sorted(OUT.glob('*.png'))]
        passed = evidence.value['complete'] and all(row['ok'] for row in evidence.value['checks'])
        evidence.value.update(status='passed' if passed else 'failed', driverExit=0 if passed else 1)
        evidence.flush()
    return evidence.value['driverExit']


def launch(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for name, help_text in (
        ('app-root', 'Installed application prefix (including its libraries/resources)'),
        ('app', 'Actual installed no-managed-runtime desktop ELF under --app-root'),
        ('node', 'Pinned Node executable ELF'),
        ('clipboard-reader', 'Independent Qt clipboard reader executable ELF'),
        ('cli-root', 'Real standalone CLI/package root, including all runtime dependencies'),
        ('history-cli', 'Real JavaScript gxde-chat-history entrypoint under --cli-root; not a fake backend'),
        ('fixture', 'Byte-exact CC0 chat-recovery-v1.json'),
        ('sdk', 'Genuine GX cross-SDK prefix, with share/gxde-gxtk7-cross/layout.json'),
        ('qml-import', 'Import root under SDK containing QtQuick/Controls/Gxde'),
        ('artifacts', 'Fresh, nonexistent private evidence directory')):
        parser.add_argument('--' + name, type=Path, required=True, help=help_text)
    parser.add_argument('--library-dir', type=Path, action='append', required=True, help='Genuine SDK library directory; repeat as needed')
    parser.add_argument('--mode', choices=('baseline', 'candidate'), required=True, help='Evidence label only; failures are never waived')
    args = parser.parse_args(argv)
    output = args.artifacts.absolute()
    require(not output.exists() and not output.is_symlink(), '--artifacts must not exist')
    paths = {key: getattr(args, key).resolve(strict=True) for key in
             ('app_root', 'app', 'node', 'clipboard_reader', 'cli_root', 'history_cli', 'fixture', 'sdk', 'qml_import')}
    broad = {Path('/'), Path.home(), Path('/root'), Path('/home'), Path('/tmp'), Path('/usr'), Path('/var')}
    require(all(paths[key] not in broad for key in ('app_root', 'cli_root', 'sdk')), 'Refusing a broad input filesystem')
    require(paths['app'].is_relative_to(paths['app_root']) and paths['history_cli'].is_relative_to(paths['cli_root']), 'Entrypoint escapes its input root')
    libraries = [path.resolve(strict=True) for path in args.library_dir]
    require(paths['qml_import'].is_relative_to(paths['sdk']) and all(path.is_dir() and path.is_relative_to(paths['sdk']) for path in libraries), 'SDK imports/libraries escape supplied SDK')
    require(not any(output.is_relative_to(path) or path.is_relative_to(output) for path in paths.values()), 'Artifacts overlap a read-only input')
    require(shutil.which('bwrap'), 'Missing bwrap/unprivileged namespace support')
    for name in ('app', 'node', 'clipboard_reader'):
        with paths[name].open('rb') as stream:
            require(stream.read(4) == b'\x7fELF' and os.access(paths[name], os.X_OK), name + ' is not an executable ELF')
    fixture(paths['fixture'])
    module = paths['qml_import'] / 'QtQuick/Controls/Gxde'
    qmldir = module / 'qmldir'
    text = qmldir.read_text(encoding='utf-8')
    require(re.search(r'^module\s+QtQuick\.Controls\.Gxde\s*$', text, re.M), 'Wrong genuine GX module')
    plugins = re.findall(r'^(?:optional\s+)?plugin\s+(\S+)\s*$', text, re.M)
    require(len(plugins) == 1, 'Expected the genuine QML plugin declaration')
    manifest = paths['sdk'] / 'share/gxde-gxtk7-cross/layout.json'
    layout = json.loads(manifest.read_bytes())
    require(layout['schema'] == 'gxde.gxtk7-cross.layout.v1'
            and layout['module']['uri'] == 'QtQuick.Controls.Gxde'
            and (paths['sdk'] / layout['module']['directory']).resolve() == module,
            'SDK layout does not describe the supplied GX import root')
    entries = {item['role']: item for item in layout['files'] if item['role'] in ('plugin', 'backing', 'bernese')}
    require(set(entries) == {'plugin', 'backing', 'bernese'}, 'Missing genuine SDK library record')
    roles = {role: (paths['sdk'] / item['path']).resolve(strict=True) for role, item in entries.items()}
    require(all(path.is_relative_to(paths['sdk']) for path in roles.values()), 'Genuine library symlink escapes SDK')
    require(roles['plugin'] == (module / ('lib' + plugins[0] + '.so')).resolve(), 'SDK plugin declaration differs')
    for role, path in roles.items():
        require(path.stat().st_size == entries[role]['bytes'] and digest(path) == entries[role]['sha256'],
                'SDK library does not match its frozen layout: ' + role)
    mapped = lambda path, root, destination: str(Path(destination) / path.relative_to(root))
    app = mapped(paths['app'], paths['app_root'], '/tmp/install')
    cli = mapped(paths['history_cli'], paths['cli_root'], '/tmp/cli')
    request = {'mode': args.mode, 'app': app, 'appSha256': digest(paths['app']), 'cli': cli,
               'qmldir': mapped(qmldir, paths['sdk'], '/tmp/sdk'),
               'libraries': {role: {'path': mapped(path, paths['sdk'], '/tmp/sdk'), 'sha256': digest(path)} for role, path in roles.items()},
               'outerNamespaces': {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'pid', 'mnt')}}
    inputs = {key: {'path': str(path), **record(path)} for key, path in paths.items()}
    inputs.update(sdkManifest={'path': str(manifest), **record(manifest)},
                  qmldir={'path': str(qmldir), **record(qmldir)},
                  runner={'path': str(Path(__file__).resolve()), **record(Path(__file__).resolve())})
    output.mkdir(mode=0o700, parents=True)
    output = output.resolve()
    save(output / 'inputs.json', inputs)
    save(output / 'request.json', request)
    environment = {'PATH': str(WORK / 'bin') + ':/usr/bin:/bin', 'LANG': 'zh_CN.UTF-8', 'LC_ALL': 'zh_CN.UTF-8',
                   'HOME': str(WORK / 'home'), 'USERPROFILE': str(WORK / 'home'), 'DSH_HOME': str(WORK / 'dsh'),
                   'DSH_AGENTS_HOME': str(WORK / 'agents'), 'TMPDIR': str(WORK / 'tmp'),
                   'XDG_CONFIG_HOME': str(WORK / 'config'), 'XDG_DATA_HOME': str(WORK / 'data'),
                   'XDG_STATE_HOME': str(WORK / 'state'), 'XDG_CACHE_HOME': str(WORK / 'cache'), 'XDG_RUNTIME_DIR': str(WORK / 'run'),
                   'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
                   'QT_SCALE_FACTOR': '1', 'QT_FONT_DPI': '96', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'QT_ACCESSIBILITY': '1',
                   'QML_IMPORT_TRACE': '1', 'QML_IMPORT_PATH': mapped(paths['qml_import'], paths['sdk'], '/tmp/sdk'),
                   'LD_LIBRARY_PATH': ':'.join(mapped(path, paths['sdk'], '/tmp/sdk') for path in libraries),
                   'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/tmp/no-system-bus', 'GTK_USE_PORTAL': '0',
                   'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'PYTHONDONTWRITEBYTECODE': '1'}
    command = ['bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--clearenv']
    # Only system code and the explicit inputs are visible; no host home or desktop.
    for source in ('/usr', '/bin', '/sbin', '/lib', '/lib64'):
        path = Path(source)
        if path.is_symlink():
            command += ['--symlink', os.readlink(path), source]
        elif path.is_dir():
            command += ['--ro-bind', source, source]
    command += ['--dir', '/etc']
    for source in ('/etc/ld.so.cache', '/etc/fonts', '/etc/X11', '/etc/dbus-1', '/etc/passwd', '/etc/group', '/etc/localtime'):
        path = Path(source)
        if path.exists():
            command += ['--ro-bind', str(path.resolve()), source]
    command += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/dev/shm']
    for source, destination in ((paths['app_root'], '/tmp/install'), (paths['cli_root'], '/tmp/cli'),
                                (paths['node'], '/tmp/pinned-node'), (paths['sdk'], '/tmp/sdk'),
                                (paths['clipboard_reader'], '/tmp/clipboard-reader'),
                                (paths['fixture'], '/tmp/input-fixture.json'), (Path(__file__).resolve().parent, '/tmp/tests')):
        command += ['--ro-bind', str(source), destination]
    command += ['--bind', str(output), str(OUT), '--dir', str(WORK), '--chdir', str(WORK)]
    for key, value in environment.items():
        command += ['--setenv', key, value]
    bootstrap = ('umask 077; for name in home dsh config data state cache run tmp agents bin source; '
                 'do mkdir -m700 "$1/$name"; done; shift; exec /usr/bin/dbus-run-session -- "$@"')
    command += ['--', '/bin/sh', '-ec', bootstrap, 'restore-seat', str(WORK),
                '/usr/bin/python3', '-B', '/tmp/tests/legacy_restore_x11.py', '--inside']
    save(output / 'launch-argv.json', command)
    save(output / 'environment.json', environment)
    child, raw_exit, error = None, None, None
    cleanup = []
    try:
        with (output / 'worker.stdout.log').open('wb') as stdout, (output / 'worker.stderr.log').open('wb') as stderr:
            child = sp.Popen(command, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, cwd=output,
                             stdin=sp.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True)
            raw_exit = child.wait(timeout=180)
    except (Exception, KeyboardInterrupt) as exc:
        error = {'type': type(exc).__name__, 'message': str(exc)}
        (output / 'launcher.traceback.log').write_text(traceback.format_exc(), encoding='utf-8')
    finally:
        if child is not None and child.poll() is None:
            cleanup.append('SIGTERM')
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=4)
            except sp.TimeoutExpired:
                cleanup.append('SIGKILL')
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=4)
        receipt = output / 'worker-result.json'
        result = json.loads(receipt.read_bytes()) if receipt.exists() else {'status': 'failed', 'complete': False}
        passed = raw_exit == 0 and result.get('status') == 'passed' and result.get('complete') and not error
        result['status'] = 'passed' if passed else 'failed'
        result['launcher'] = {'argv': 'launch-argv.json', 'workerExitBeforeTeardown': raw_exit,
                              'sandboxExitAfterTeardown': child.returncode if child is not None else None,
                              'teardownSignals': cleanup, 'error': error, 'artifacts': str(output)}
        save(output / 'result.json', result)
        (output / 'launcher.exit').write_text('0\n' if passed else '1\n')
    print(f"{args.mode}: {result['status']}; restore evidence: {output}", flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:] == ['--inside']:
        raise SystemExit(worker(json.loads((OUT / 'request.json').read_bytes())))
    raise SystemExit(launch(sys.argv[1:]))
