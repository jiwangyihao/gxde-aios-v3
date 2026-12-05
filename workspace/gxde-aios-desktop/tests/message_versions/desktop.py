#!/usr/bin/env python3
"""F123 physical shipping-Qt acceptance; launch only through run-isolated.sh."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess as sp
import sys
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from attachments.desktop import _Accessibility, _Desktop, _Node, _private_environment, _run

ACCESSIBLE = 'org.a11y.atspi.Accessible'
POLICY = '不支持单独删除消息版本；不会删除会话或级联删除其他版本。'
BODY_LABEL = '版本正文：'
ARTIFACTS = Path(os.environ['F123_RUN'])
STATE = Path(os.environ['F123_STATE'])


def require(value, reason):
    if not value:
        raise AssertionError(reason)


def save(name, value):
    (ARTIFACTS / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def append(name, value):
    with (ARTIFACTS / name).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def await_value(description, predicate, seconds=12):
    deadline = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < deadline, 'Timed out: ' + description)
        time.sleep(.10)


@dataclass(frozen=True)
class Node(_Node):
    description: str
    ancestry: tuple[str, ...]
    bus: str
    path: str


class Reader(_Accessibility):
    """Only AT-SPI getters; all input below uses real X keyboard/mouse events."""
    def nodes(self, pid):
        root = self._root(pid)
        if root is None:
            return []
        pending, seen, result = [(root, ())], set(), []
        while pending:
            (bus, path), ancestry = pending.pop()
            if (bus, path) in seen or path.endswith('/null'):
                continue
            seen.add((bus, path))
            require(len(seen) < 2500, 'Unexpected accessibility tree size')
            try:
                prop = lambda interface, name: self._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', interface, name)
                name, description = str(prop(ACCESSIBLE, 'Name')), str(prop(ACCESSIBLE, 'Description'))
                children = self._call(bus, path, ACCESSIBLE, 'GetChildren')
                pending.extend(((str(child[0]) or bus, str(child[1])), ancestry + (name + '\n' + description,))
                               for child in reversed(children))
                interfaces = frozenset(str(item).rsplit('.', 1)[-1] for item in self._call(bus, path, ACCESSIBLE, 'GetInterfaces'))
                states = sum(int(part) << (32 * index) for index, part in enumerate(self._call(bus, path, ACCESSIBLE, 'GetState')))
                rect = tuple(int(part) for part in self._call(bus, path, 'org.a11y.atspi.Component', 'GetExtents', self.dbus.UInt32(0))) \
                    if 'Component' in interfaces else (0, 0, 0, 0)
                text = ''
                if 'Text' in interfaces:
                    count = int(prop('org.a11y.atspi.Text', 'CharacterCount'))
                    text = str(self._call(bus, path, 'org.a11y.atspi.Text', 'GetText', self.dbus.Int32(0), self.dbus.Int32(count)))
                    # Qt exposes QTextDocument paragraph boundaries as U+2029 via AT-SPI.
                    # Only this display projection is normalized; wire and clipboard checks use raw bytes.
                    text = text.replace('\u2029', '\n')
            except self.dbus.DBusException as error:
                if error.get_dbus_name() in ('org.freedesktop.DBus.Error.UnknownObject', 'org.freedesktop.DBus.Error.ServiceUnknown'):
                    continue
                raise
            result.append(Node(name, text, rect, states, interfaces, description, ancestry, bus, path))
        return result


class Children:
    def __init__(self):
        self.rows, self.logs = [], []

    def start(self, name, argv, **kwargs):
        log = (ARTIFACTS / (name + '.stderr')).open('ab')
        self.logs.append(log)
        child = sp.Popen([str(value) for value in argv], stderr=log, **kwargs)
        row = {'name': name, 'pid': child.pid, 'argv': [str(value) for value in argv], 'exitCode': None}
        self.rows.append((child, row))
        append('processes.jsonl', {'event': 'started', **row})
        return child

    def reaped(self, child, method):
        row = next(row for process, row in self.rows if process is child)
        require(child.poll() is not None, 'Process has not actually exited')
        if row['exitCode'] is None:
            row.update(exitCode=child.returncode, stopMethod=method)
            append('processes.jsonl', {'event': 'exited', **row})
        return row

    def terminate(self, child, method='cleanup-SIGTERM'):
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=4)
            except sp.TimeoutExpired:
                child.kill(); child.wait(timeout=3); method = 'cleanup-SIGKILL'
        return self.reaped(child, method)

    def close(self):
        for child, _ in reversed(self.rows):
            self.terminate(child)
        for log in self.logs:
            log.close()


class Host:
    def __init__(self, children, generation):
        node = Path(os.environ['M9_LANE']) / 'deps/node_modules/node/bin/node'
        self.process = children.start('host-' + str(generation), [node, HERE / 'host.mjs', generation],
                                      cwd=HERE, stdin=sp.PIPE, stdout=sp.PIPE)
        self.children, self.buffer, self.noise = children, bytearray(), 0
        self.ready = self.read(35)
        require(self.ready.get('kind') == 'ready', 'Stock native host failed before ready')
        require(self.ready['pid'] == self.process.pid, 'Native host PID mismatch')
        require((Path('/proc') / str(self.process.pid) / 'exe').resolve() == node.resolve(), 'Host did not use pinned Node')
        endpoint = urlsplit(self.ready['launchUrl'])
        require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port
                and not endpoint.username, 'Only namespace-local authenticated loopback is permitted')
        self.authority = (endpoint.scheme, endpoint.hostname, endpoint.port, endpoint.path)
        save('host-' + str(generation) + '-ready.json', {key: value for key, value in self.ready.items() if key != 'launchUrl'})

    def read(self, seconds=12):
        deadline = time.monotonic() + seconds
        while True:
            while b'\n' in self.buffer:
                line, _, rest = self.buffer.partition(b'\n')
                self.buffer = bytearray(rest)
                if line.startswith(b'F123 '):
                    value = json.loads(line[5:])
                    require(value.get('kind') != 'failure', 'Native observer reported a failure (see private native.jsonl)')
                    return value
                self.noise += 1
            require(select.select([self.process.stdout], [], [], max(0, deadline - time.monotonic()))[0], 'Native observer timed out')
            chunk = os.read(self.process.stdout.fileno(), 65536)
            require(chunk and len(self.buffer) + len(chunk) <= 4 * 1024 * 1024, 'Native observer closed or sent oversized output')
            self.buffer.extend(chunk)

    def observe(self, phase, ids=()):
        request = {'op': 'observe', 'phase': phase, 'sessionIds': list(ids)}
        self.process.stdin.write((json.dumps(request) + '\n').encode()); self.process.stdin.flush()
        value = self.read()
        require(value['kind'] == 'snapshot' and value['phase'] == phase, 'Uncorrelated observation')
        require(not value['destructiveCalls'], 'A destructive native API was invoked')
        require(value['providerFailure'] is None and value['observerFailure'] is None, 'Provider/native-wire observation failed')
        require(not any(row['type'].startswith('tool/') for row in value['events']), 'No-tools fixture invoked a tool')
        save(phase + '.json', value)
        return value

    def quit(self):
        require(self.process.poll() is None, 'Host exited before normal shutdown')
        # Deliver the last command and EOF, and drain stdout before waiting for exit.
        self.process.communicate(input=b'{"op":"quit"}\n', timeout=12)
        row = self.children.reaped(self.process, 'native-shutdown(0)')
        require(row['exitCode'] == 0, 'Native host did not exit normally')
        records = [json.loads(line) for line in (ARTIFACTS / 'native.jsonl').read_bytes().splitlines()]
        require(any(r['kind'] == 'host-shutdown' and r['pid'] == self.process.pid and r.get('normal')
                    for r in records), 'Process exited without completed native disposal')
        return row


class Qt(_Desktop):
    def __init__(self, app, host, children, generation):
        # Reuse established physical-input/window helpers, not their separate HOME.
        self.app, self.work, self.host = app, STATE, host.ready
        self.env, self.children, self.generation = dict(os.environ), children, generation
        # All physical control labels in this scenario are the shipping Chinese source UI.
        self.env.pop('LC_ALL', None)
        self.env.update(LANG='zh_CN.UTF-8', LC_MESSAGES='zh_CN.UTF-8', LANGUAGE='zh_CN', LC_CTYPE='C.UTF-8')
        self.main = self.drag_source = None
        self.accessibility = Reader()
        self.evidence = {'windows': []}
        self.clipboard = app.parent / 'tests' / 'portal_drag_source'
        self.phase = 'desktop-start'

    def start(self):
        self.main = self.children.start('desktop-' + str(self.generation), [self.app, '--chat'],
            cwd=HERE, env=dict(self.env, GXDE_DSH_LAUNCH_URL=self.host['launchUrl']), stdout=sp.DEVNULL)
        self.wait('actual shipping ELF', lambda: (Path('/proc') / str(self.main.pid) / 'exe').exists())
        require((Path('/proc') / str(self.main.pid) / 'exe').resolve() == self.app, 'Unexpected desktop executable')
        self.main_window()
        self.find('DSH 已连接'); self.find('消息草稿')

    def main_window(self):
        title = 'GXDE AIOS · 桌面工作台'
        pid = self.main.pid
        def lookup():
            search = sp.run(['xdotool', 'search', '--onlyvisible', '--pid', str(pid)],
                            stdout=sp.PIPE, text=True, timeout=3)
            require(search.returncode in (0, 1), 'Cannot query private X windows')
            matches = [wid for wid in search.stdout.split()
                       if _run('xdotool', 'getwindowname', wid).strip().partition(' — ')[0] == title]
            require(len(matches) <= 1, 'A process exposed duplicate chat windows')
            return matches[0] if matches else None
        try:
            wid = self.wait('mapped chat window owned by the shipping process', lookup)
        except AssertionError:
            save('chat-window-failure-' + str(self.generation) + '.json',
                 {'pid': pid, 'tree': _run('xwininfo', '-root', '-tree')})
            raise
        require(int(_run('xdotool', 'getwindowpid', wid)) == pid, 'Wrong chat window owner')
        _run('xdotool', 'windowsize', '--sync', wid, 1460, 920, 'windowmove', '--sync', wid, 12, 28,
             'windowraise', wid, 'windowfocus', '--sync', wid)
        self.evidence['windows'].append({'pid': pid, 'xid': wid, 'title': title})
        return wid

    def click_node(self, node):
        append('ui-input.jsonl', {'phase': self.phase, 'pid': self.main.pid, 'action': 'physical-click',
               'name': node.name, 'description': node.description, 'enabled': node.enabled, 'rect': node.rect})
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1)

    def click(self, name, *, action=True):
        node = self.find(name, action=action); self.click_node(node); return node

    def offer_text(self, value):
        path = STATE / 'clipboard-input.txt'
        path.write_bytes(value.encode('utf-8'))
        owner = self.children.start('clipboard-owner', [self.clipboard, '--offer-text', path], stdout=sp.PIPE)
        require(select.select([owner.stdout], [], [], 5)[0] and owner.stdout.readline() == b'ready\n',
                'The independent helper did not acquire the private X11 clipboard')
        return owner

    def type_into(self, name, value):
        field = self.find(name, action=False)
        if not field.states & (1 << 12):
            self.click_node(field)
        self.key('ctrl+a')
        owner = self.offer_text(value)
        try:
            self.key('ctrl+v')
            self.wait('Unicode paste into ' + name, lambda: any(n.name == name and n.text == value
                      for n in self.accessibility.nodes(self.main.pid)))
        finally:
            self.children.terminate(owner)
        append('ui-input.jsonl', {'phase': self.phase, 'action': 'physical-paste', 'name': name,
                                  'utf8Sha256': hashlib.sha256(value.encode()).hexdigest()})

    def label(self, value):
        return self.wait('visible ' + value, lambda: next((n for n in self.nodes() if n.name == value or n.text == value), None))

    def transcript(self, user, answer, absent):
        # The chat renderer interprets Markdown; the editable/versions bodies and
        # native history are the authoritative sources for the complete input bytes.
        reply = self.label(answer)
        lines = user.splitlines()
        self.wait('selected transcript original', lambda: any(lines[0] in (n.text or n.name)
                  for n in self.accessibility.nodes(self.main.pid)))
        require(not any(absent.splitlines()[0] in (n.text or n.name) for n in self.nodes()), 'Wrong native version in transcript')
        self.capture(self.phase, [reply])

    def capture_active(self, label):
        from PIL import ImageGrab
        import re
        xid = _run('xdotool', 'getactivewindow').strip()
        require(int(_run('xdotool', 'getwindowpid', xid)) == self.main.pid, 'Not an owned desktop window')
        info = _run('xwininfo', '-id', xid)
        x, y, w, h = [int(re.search(r'^\s*' + field + r':\s*(-?\d+)', info, re.M)[1])
                      for field in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        sw, sh = map(int, _run('xdotool', 'getdisplaygeometry').split())
        require(0 <= x < x+w <= sw and 0 <= y < y+h <= sh, 'Private viewport outside display')
        path = ARTIFACTS / (label + '.png')
        with ImageGrab.grab(bbox=(x, y, x+w, y+h), xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        append('ui-readbacks.jsonl', {'phase': label, 'pid': self.main.pid, 'xid': xid, 'rect': [x,y,w,h],
                                     'image': path.name, 'sha256': sha(path)})

    def capture(self, label, nodes):
        from PIL import ImageGrab
        require(nodes and all(n.visible for n in nodes), 'Screenshot has no real visible controls')
        left, top = min(n.rect[0] for n in nodes), min(n.rect[1] for n in nodes)
        right, bottom = max(n.rect[0] + n.rect[2] for n in nodes), max(n.rect[1] + n.rect[3] for n in nodes)
        screen = tuple(int(v) for v in _run('xdotool', 'getdisplaygeometry').split())
        require(0 <= left < right <= screen[0] and 0 <= top < bottom <= screen[1], 'UI readback outside private display')
        image = ImageGrab.grab(bbox=(left, top, right, bottom), xdisplay=os.environ['DISPLAY']).convert('RGB')
        lo, hi = image.convert('L').getextrema(); require(hi - lo > 20, 'No rendered UI contrast')
        path = ARTIFACTS / (label + '.png'); image.save(path)
        append('ui-readbacks.jsonl', {'phase': label, 'pid': self.main.pid, 'image': path.name, 'sha256': sha(path),
            'nodes': [{'name': n.name, 'text': n.text, 'description': n.description,
                       'rect': n.rect, 'states': n.states, 'enabled': n.enabled} for n in nodes]})

    def history(self, ref):
        def target():
            nodes = [n for n in self.nodes() if n.name == '版本历史' and n.enabled]
            exact = [n for n in nodes if ref['messageId'] in n.description or any(ref['messageId'] in p for p in n.ancestry)]
            require(len(exact) <= 1, 'Ambiguous per-message history control')
            if exact:
                return exact[0]
            # Each test transcript has exactly one native user message. A second
            # history control is never selected by adjacency or prompt matching.
            require(len(nodes) <= 1, 'Nonunique history control lacks target identity')
            return nodes[0] if nodes else None
        self.click_node(self.wait('per-message history', target))
        self.label('消息版本历史')

    def versions(self, edge, selected, content, label):
        parent, child = edge['parent'], edge['child']
        current = self.label('当前版本：' + selected['messageId'])
        rows = sorted((n for n in self.nodes() if n.name.startswith('查看版本：')), key=lambda n: n.rect[1])
        require([n.name for n in rows] == ['查看版本：' + p['messageId'] for p in (parent, child)],
                'Version list lost its parent/child order')
        require([n.description for n in rows] == [f"会话：{parent['sessionId']} · 消息 #{parent['seq']}",
                f"父消息：{parent['messageId']} · 分叉截点 #{edge['cutSeq']}"], 'Rows do not describe this native edge')
        body = self.wait('exact read-only version body', lambda: next((n for n in self.accessibility.nodes(self.main.pid)
                         if n.name == BODY_LABEL and n.text == content and 'Text' in n.interfaces), None))
        require(body.states & (1 << 43) and not body.states & (1 << 7), 'Version body is not read-only')
        policy = self.label(POLICY)
        require(not any(n.enabled and n.name == '删除此版本' for n in self.nodes()), 'Per-version deletion is enabled')
        self.capture(label, [*rows, current, policy])
        return body

    def navigate_copy(self, edge, selected, content, label):
        body = self.versions(edge, selected, content, label + '-rows')
        for _ in range(20):
            if any(n.path == body.path and n.states & (1 << 12) for n in self.accessibility.nodes(self.main.pid)):
                break
            self.key('Tab')
        else:
            raise AssertionError('Cannot reach version body with Tab')
        current, policy = self.label('当前版本：' + selected['messageId']), self.label(POLICY)
        top_edge, bottom_edge = current.rect[1] + current.rect[3], policy.rect[1]
        def canvas():
            return tuple(map(int, self.accessibility._call(body.bus, body.path, 'org.a11y.atspi.Component',
                         'GetExtents', self.accessibility.dbus.UInt32(0))))
        def caret():
            return int(self.accessibility._call(body.bus, body.path, 'org.freedesktop.DBus.Properties', 'Get',
                                               'org.a11y.atspi.Text', 'CaretOffset'))
        def copy(expected, part):
            self.key('ctrl+c')
            actual = sp.check_output([self.clipboard, '--read-clipboard'], timeout=5)
            require(actual == expected.encode('utf-8'), 'Clipboard differs from exact version text: ' + label)
            (ARTIFACTS / f'{label}-{part}.utf8').write_bytes(actual)
            return hashlib.sha256(actual).hexdigest()
        count = int(self.accessibility._call(body.bus, body.path, 'org.freedesktop.DBus.Properties', 'Get',
                                             'org.a11y.atspi.Text', 'CharacterCount'))
        owner = self.offer_text('not the version: ' + label)
        try:
            # Qt 6.8 reports empty AT-SPI character extents. Measure the translated text canvas
            # against the fixed labels bounding the reader; verify the suffix independently by copying it.
            self.key('ctrl+Home')
            top = self.wait('start of body visible', lambda: r if caret() == 0 and top_edge <= (r := canvas())[1] < bottom_edge else None)
            require(top[1] + top[3] > bottom_edge, 'Fixture does not overflow the viewport')
            self.key('Next')
            page = self.wait('Page Down scrolls the canvas', lambda: r if (r := canvas())[1] < top[1] - (bottom_edge - top[1]) / 2 else None)
            self.key('Prior')
            self.wait('Page Up restores the first page', lambda: abs(canvas()[1] - top[1]) <= 1)
            self.key('ctrl+End')
            end = self.wait('end of body visible', lambda: r if caret() == count and (r := canvas())[1] < top_edge
                            and top_edge < r[1] + r[3] <= bottom_edge else None)
            self.key('shift+Home')
            tail = content.rsplit('\n', 1)[-1]
            tail_hash = copy(tail, 'tail')
            self.capture(label + '-tail', [current, policy])
            self.key('ctrl+a')
            full_hash = copy(content, 'full')
            self.key('x')
            self.wait('read-only text survived typing over selection', lambda: any(n.name == BODY_LABEL and n.text == content
                      for n in self.accessibility.nodes(self.main.pid)))
            save(label + '-clipboard.json', {'message': selected, 'order': [edge['parent']['messageId'], edge['child']['messageId']],
                 'viewportBoundsY': [top_edge, bottom_edge], 'firstPage': top, 'afterPageDown': page,
                 'lastPage': end, 'endCaret': count, 'finalLine': tail,
                 'tailSha256': tail_hash, 'sourceSha256': hashlib.sha256(content.encode()).hexdigest(),
                 'clipboardSha256': full_hash, 'utf8Bytes': len(content.encode()), 'lines': len(content.splitlines())})
        finally:
            self.children.terminate(owner)

    def close_history(self, escape=False, unchanged_message=None):
        if escape:
            self.key('Escape')
        else:
            self.click('返回会话')
        self.absent('消息版本历史')
        focused = self.wait('focus restored in the originating workspace', lambda: next((n for n in self.nodes()
                            if n.states & (1 << 12) and n.name in ('版本历史', '搜索会话或工作目录', '桌面菜单')), None))
        if unchanged_message is not None:
            require(focused.name == '版本历史' and unchanged_message in focused.description,
                    'Closing without switching sessions must return to the exact message action')
        append('restored-focus.jsonl', {'phase': self.phase, 'method': 'Escape' if escape else 'return-button',
                                      'name': focused.name, 'description': focused.description})

    def quit(self):
        self.main_window(); self.key('alt+F4')
        try:
            self.main.wait(timeout=5)
            row = self.children.reaped(self.main, 'physical-Alt+F4')
            require(row['exitCode'] == 0, 'Qt failed during normal close')
        except sp.TimeoutExpired:
            # Last-window close may hide a keepalive application. Record the real
            # signal exit; never report this as a successful/graceful Qt exit.
            row = self.children.terminate(self.main, 'SIGTERM-after-window-hide')
            require(row['exitCode'] == -signal.SIGTERM, 'Unexpected desktop termination')
        self.accessibility.close()
        self.accessibility = None
        return row


def ack(text):
    return 'F123 acknowledged: ' + text.rsplit('\n', 1)[-1]


def calls(state, method):
    return [row for row in state['wire'] if row['reader'] == 'desktop' and row['method'] == method]


def committed(state, count):
    prompts, forks = calls(state, 'session/prompt'), calls(state, 'session/fork')
    require(len(prompts) <= count and len(forks) <= count - 1, 'Unexpected extra prompt/fork')
    histories = state['histories'].values()
    return len(prompts) == count and len(forks) == count - 1 and len(state['received']) == count \
        and all(row.get('complete') and row.get('ok') for row in prompts + forks) \
        and all(h['users'] and h['answers'] and h['ends'] and h['ends'][-1]['reason']['kind'] == 'completed' for h in histories)


def ref(user):
    require(user['sessionId'] and user['messageId'] and type(user['seq']) is int and user['seq'] >= 0, 'Invalid committed user identity')
    require(user['requestId'] and user['messageId'] != user['requestId'], 'Request ID was mistaken for real message ID')
    return {key: user[key] for key in ('sessionId', 'messageId', 'seq')}


def equal_histories(actual, expected):
    require(actual['histories'] == expected['histories'], 'A version navigation or restart rewrote native history')


def passive_read(state, node, content, first_wire_index):
    matches = [row for row in calls(state, 'session/events') if row['index'] >= first_wire_index
               and row.get('complete') and row.get('ok')
               and row['request'].get('address') == {'kind': 'session', 'sessionId': node['sessionId']}
               and row['request'].get('throughSeq') == node['seq'] and row['request'].get('maxMessages') == 1]
    require(any(any(user['messageId'] == node['messageId'] and user['seq'] == node['seq']
                    and user['source']['kind'] == 'user' and user['text'] == content for user in row['returnedUsers'])
                for row in matches), 'No new exact passive native user read follows this version action')


def no_new_turns(actual, baseline):
    equal_histories(actual, baseline)
    for method in ('session/prompt', 'session/fork'):
        require(calls(actual, method) == calls(baseline, method), 'Switching/deletion attempt dispatched ' + method)
    require(actual['prepared'] == baseline['prepared'] and actual['received'] == baseline['received'],
            'Passive version selection contacted a model')


def read_only_interval(state, first_wire_index):
    interval = [row for row in state['wire'] if row['index'] >= first_wire_index]
    allowed = {'session/events', 'session/list', 'workspace/list'}
    require(all(row['method'] in allowed for row in interval), 'Disabled deletion dispatched a non-read native RPC')
    save('disabled-deletion-rpc-interval.json', {'firstWireIndex': first_wire_index,
         'endWireIndex': len(state['wire']), 'calls': interval})


def prove_edge(state, before, baseline, fixture):
    require(committed(state, 2), 'Replacement did not produce a complete native/model turn')
    require(len(state['histories']) == 2, 'An edit must create exactly one distinct native child')
    fork = calls(state, 'session/fork')[0]
    old = before['histories'][fixture['sessionId']]['users'][0]
    parent = ref(old)
    require(fork['request']['sessionId'] == parent['sessionId'], 'Fork source is not the exact edited session')
    cut = baseline['histories'][parent['sessionId']]['cursor']
    require(type(cut) is int and 0 <= cut < parent['seq'] and type(fork['request']['atSeq']) is int
            and fork['request']['atSeq'] == cut, 'Edit did not preserve exactly the native prefix seen before the original submission')
    child_id = fork['value']['sessionId']
    require(child_id and child_id != parent['sessionId'], 'Native fork did not return a distinct child')
    require(state['histories'][parent['sessionId']] == before['histories'][parent['sessionId']], 'Edit overwrote original history')
    child_history = state['histories'][child_id]
    require(len(child_history['users']) == 1, 'Inherited messages or unrelated prompts were counted as an edit')
    new = child_history['users'][0]; child = ref(new)
    require(new['text'] == fixture['edited'] and old['text'] == fixture['original'], 'Committed text differs from physical edit')
    require(child['messageId'] != parent['messageId'], 'Replacement reused the source message ID')
    prompts = calls(state, 'session/prompt')
    for user, prompt in zip((old, new), prompts):
        require(prompt['request']['requestId'] == user['requestId'] and prompt['request']['sessionId'] == user['sessionId'],
                'Prompt request does not own its exact committed user event')
        require(prompt['request']['content'] == [{'type': 'text', 'text': user['text']}], 'Physical submitted content changed on the wire')
        require(any(e['type'] == 'user/message' and e['sessionId'] == user['sessionId'] and e['seq'] == user['seq']
                    and e['messageId'] == user['messageId'] and e['source']['kind'] == 'user'
                    and e['source']['rpcId'] == user['requestId'] for e in state['events']), 'Native post-commit identity was not observed')
        history = state['histories'][user['sessionId']]
        require([a['text'] for a in history['answers']] == [ack(user['text'])], 'Missing genuine committed provider reply')
        require(user['seq'] < history['answers'][0]['seq'] < history['ends'][-1]['seq'], 'Native turn order is invalid')
    require([row['sessionId'] for row in state['prepared']] == [parent['sessionId'], child['sessionId']], 'Model execution crossed session identities')
    require(all(row['sent'] and row['tools'] == 0 for row in state['received']), 'Provider reply was not really sent')
    for user, receipt in zip((old, new), state['received'], strict=True):
        require(all(receipt[k] == user[k] for k in ('sessionId', 'messageId', 'seq', 'requestId'))
                and receipt['prompt'] == user['text'], 'Provider input belongs to a different user message')
        raw = (ARTIFACTS / ('provider-1-' + str(receipt['index']) + '.json')).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == receipt['inputSha256'], 'Actual provider request digest differs')
        mi, pi = receipt['wirePosition']
        row = json.loads(raw)['messages'][mi]
        parts = [row['content']] if isinstance(row['content'], str) else [p['text'] for p in row['content'] if p['type'] == 'text']
        require(row['role'] == 'user' and parts[pi] == user['text'], 'Actual provider request lacks exact submitted plaintext')
    edge = {'parent': parent, 'child': child, 'cutSeq': cut, 'requestId': new['requestId']}
    save('edge-proof.json', {**edge, 'preSubmissionCursor': cut,
         'forkRpcId': fork['rpcId'], 'forkRequest': fork['request'], 'forkResponse': fork['value'],
         'originalRequestId': old['requestId'], 'replacementRequestId': new['requestId'],
         'authority': 'observed native fork response + exact post-commit user identities + passive native histories'})
    return edge


def preconditions(children, app):
    require(HERE == Path.cwd() == Path(os.environ['F123_SOURCE_ROOT']) / 'gxde-aios-desktop/tests/message_versions', 'Wrong execution source')
    require(Path(os.environ['HOME']) == Path(os.environ['M9_TEST_HOME']), 'Wrong private HOME')
    require(Path(os.environ['DSH_HOME']) == Path(os.environ['M9_LANE']) / 'profile/dsh', 'Wrong freshly overlaid DSH profile')
    require(ARTIFACTS.parent == Path(os.environ['M9_EVIDENCE']) / 'F123' and ARTIFACTS.name.startswith('run-'), 'Evidence outside F123 private output')
    require(ARTIFACTS.stat().st_mode & 0o077 == 0 and STATE.stat().st_mode & 0o077 == 0, 'Nonprivate test storage')
    namespaces = {kind: os.readlink('/proc/self/ns/' + kind) for kind in ('net', 'mnt', 'pid')}
    require(all(namespaces[kind] != os.environ['F123_OUTER_' + kind.upper()] for kind in namespaces), 'Inherited namespace')
    links = json.loads(sp.check_output(['ip', '-j', 'link', 'show']))
    require({row['ifname'] for row in links} == {'lo'}, 'Network is not namespace-local loopback only')
    require(not json.loads(sp.check_output(['ip', '-j', 'route', 'show', 'default'])), 'External default route exists')
    require(not os.environ.get('WAYLAND_DISPLAY') and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'), 'Inherited display/bus')
    display = os.environ['DISPLAY'].split('.', 1)[0].removeprefix(':')
    require(display.isdecimal(), 'Xvfb did not provide a local X display')
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.connect(b'\0/tmp/.X11-unix/X' + display.encode())
        pid, uid, _ = struct.unpack('3i', probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    require(uid == os.getuid(), 'Private X socket owner differs')
    os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(pid)
    bus_path = str(Path(os.environ['TMPDIR']) / 'atspi')
    bus = children.start('accessibility-bus', ['dbus-daemon', '--session', '--nofork', '--nopidfile',
        '--address=unix:path=' + bus_path, '--print-address=1'], stdout=sp.PIPE)
    require(select.select([bus.stdout], [], [], 5)[0], 'Accessibility bus did not start')
    address = bus.stdout.readline().decode().strip()
    require(address.startswith('unix:path=' + bus_path), 'Wrong accessibility bus')
    os.environ['AT_SPI_BUS_ADDRESS'] = address
    _run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address)
    _private_environment(STATE)
    wm = children.start('openbox', ['openbox', '--sm-disable'], stdout=sp.DEVNULL)
    await_value('private Openbox', lambda: wm.poll() is None and 'window id #' in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 5)
    with app.open('rb') as stream:
        require(stream.read(4) == b'\x7fELF', 'Desktop is not an ELF binary')
    save('preconditions.json', {'namespaces': namespaces, 'interfaces': [row['ifname'] for row in links],
         'privateXvfbPid': pid, 'privateAccessibilityBusPid': bus.pid, 'home': os.environ['HOME'],
         'dshHome': os.environ['DSH_HOME'], 'sourceRoot': os.environ['F123_SOURCE_ROOT'], 'buildRoot': os.environ['F123_BUILD_ROOT'],
         'desktop': str(app), 'desktopSha256': sha(app), 'browserUsed': False, 'nativeLogWritesByHelper': False,
         'nativeSeeding': ['workspace/create', 'session/create', 'session/selectModel', 'session/rename'],
         'input': 'physical X keyboard/mouse only; read-only AT-SPI', 'profile': 'fresh namespace tmpfs overlay'})


def receipt_index(host, edge, fixture, label):
    # Only the private desktop metadata directory is inspected. DSH journals are
    # exclusively read through session/events and never opened as files here.
    paths = list(Path(os.environ['XDG_DATA_HOME']).glob('**/message-versions/*.json'))
    require(len(paths) == 1, 'Expected one exact-authority desktop receipt file')
    path = paths[0]
    require(not path.is_symlink() and not path.parent.is_symlink(), 'Receipt index must not be a symlink')
    require(path.stat().st_uid == os.getuid() and path.stat().st_mode & 0o777 == 0o600
            and path.parent.stat().st_mode & 0o777 == 0o700, 'Receipt index is not private')
    scheme, hostname, port, mount = host.authority
    canonical = scheme + '://' + hostname + ':' + str(port) + (mount[:-1] if mount.endswith('/') else mount)
    require(path.name == hashlib.sha256(canonical.encode()).hexdigest() + '.json', 'Receipt filename is not exact-origin scoped')
    raw = path.read_bytes()
    for text in (fixture['original'], fixture['edited'], fixture['title'], ack(fixture['original']), ack(fixture['edited'])):
        require(text.encode() not in raw, 'Desktop receipt index persisted plaintext history')
    actual = json.loads(raw)
    expected = {'version': 1, 'authority': canonical, 'edges': [edge], 'selected': edge['child']}
    require(actual == expected, 'Durable desktop receipt/selection differs from the observed native edge')
    save(label + '.json', {'receipt': actual, 'sha256': sha(path), 'fileMode': oct(path.stat().st_mode & 0o777),
         'directoryMode': oct(path.parent.stat().st_mode & 0o777), 'plaintextAbsent': True})
    return actual


def main():
    children, phases = Children(), []
    result = {'status': 'failed', 'phases': phases, 'scope': 'F123 explicitly observed message edits only; private exact-origin receipt index'}
    app = (Path(os.environ['F123_BUILD_ROOT']) / 'desktop/gxde-aios-desktop').resolve(strict=True)
    host = ui = None
    stage = 'preconditions'
    def phase(name):
        nonlocal stage
        stage = name; phases.append(name)
        if ui:
            ui.phase = name
        append('phases.jsonl', {'phase': name, 'monotonic': time.monotonic()})
    try:
        preconditions(children, app)
        phase('public-api-seed')
        host = Host(children, 1); fixture = host.ready
        baseline = host.observe('baseline')
        require(not baseline['histories'][fixture['sessionId']]['users'], 'Fixture was not seeded empty')
        require(not calls(baseline, 'session/prompt') and not calls(baseline, 'session/fork') and not baseline['received'], 'Fixture pre-submitted a prompt')
        ui = Qt(app, host, children, 1); ui.start()
        phase('physical-original')
        ui.click('打开会话：' + fixture['title']); ui.find('当前会话：' + fixture['title'])
        ui.type_into('消息草稿', fixture['original'])
        ui.capture_active('original-composer')
        append('ui-input.jsonl', {'phase': stage, 'pid': ui.main.pid, 'action': 'physical-key', 'key': 'ctrl+Return'})
        ui.key('ctrl+Return')
        def completed_original():
            state = host.observe('original-pending')
            return state if committed(state, 1) else None
        before = ui.wait('original native/model completion', completed_original, timeout=15)
        require(len(before['histories'][fixture['sessionId']]['users']) == 1, 'Original user identity is not unique')
        old_ref = ref(before['histories'][fixture['sessionId']]['users'][0])
        ui.transcript(fixture['original'], ack(fixture['original']), fixture['edited'])
        phase('physical-edit-confirmation')
        ui.click('编辑并分支')
        require(any(n.name == '编辑消息内容' and n.text == fixture['original'] for n in ui.accessibility.nodes(ui.main.pid)),
                'Edit UI did not load the original native text')
        ui.type_into('编辑消息内容', fixture['edited'])
        ui.capture_active('edit-confirmation')
        draft = host.observe('edited-but-unconfirmed')
        no_new_turns(draft, before)
        ui.click('确认')
        def completed_edit():
            state = host.observe('edit-pending')
            return state if committed(state, 2) else None
        edited = ui.wait('edited native/model completion', completed_edit, timeout=15)
        edge = prove_edge(edited, before, baseline, fixture)
        parent, child = edge['parent'], edge['child']
        require(parent == old_ref, 'Original message identity changed')
        ids = (parent['sessionId'], child['sessionId'])
        phase('edited-native-transcript')
        ui.transcript(fixture['edited'], ack(fixture['edited']), fixture['original'])
        phase('message-version-history')
        action_start = len(host.observe('before-initial-history', ids)['wire'])
        ui.history(child)
        ui.versions(edge, child, fixture['edited'], 'initial-version-graph')
        now = host.observe('initial-version-read', ids); no_new_turns(now, edited)
        passive_read(now, child, fixture['edited'], action_start)
        ui.close_history(escape=True, unchanged_message=child['messageId'])
        ui.history(child)
        ui.versions(edge, child, fixture['edited'], 'same-message-reopen')
        phase('select-old-native-version')
        action_start = len(host.observe('before-old-version-click', ids)['wire'])
        ui.click('查看版本：' + parent['messageId'])
        ui.navigate_copy(edge, parent, fixture['original'], 'old-version-selected')
        now = host.observe('old-version-read', ids); no_new_turns(now, edited)
        passive_read(now, parent, fixture['original'], action_start)
        ui.close_history(escape=True)
        ui.transcript(fixture['original'], ack(fixture['original']), fixture['edited'])
        phase('select-edited-native-version')
        action_start = len(host.observe('before-original-history-reopen', ids)['wire'])
        ui.history(parent)
        ui.versions(edge, parent, fixture['original'], 'reopened-original-history')
        now = host.observe('reopened-original-read', ids); no_new_turns(now, edited)
        passive_read(now, parent, fixture['original'], action_start)
        action_start = len(host.observe('before-edited-version-click', ids)['wire'])
        ui.click('查看版本：' + child['messageId'])
        ui.navigate_copy(edge, child, fixture['edited'], 'edited-version-selected')
        now = host.observe('edited-version-read', ids); no_new_turns(now, edited)
        passive_read(now, child, fixture['edited'], action_start)
        phase('unsupported-version-deletion')
        ui.versions(edge, child, fixture['edited'], 'deletion-policy')
        action_start = len(host.observe('before-policy-click', ids)['wire'])
        ui.click_node(ui.label(POLICY))
        ui.versions(edge, child, fixture['edited'], 'inert-deletion-policy-click')
        now = host.observe('after-disabled-deletion', ids); no_new_turns(now, edited)
        read_only_interval(now, action_start)
        ui.close_history()
        ui.transcript(fixture['edited'], ack(fixture['edited']), fixture['original'])
        durable = receipt_index(host, edge, fixture, 'receipt-before-restart')
        phase('cold-shutdown')
        first_ui, first_host, authority = ui.main.pid, host.process.pid, host.authority
        first_url = fixture['launchUrl']
        result['firstDesktopExit'] = ui.quit(); result['firstHostExit'] = host.quit()
        require(receipt_index(host, edge, fixture, 'receipt-after-process-exit') == durable,
                'Receipt selection was not durable after both processes exited')
        phase('same-origin-cold-start')
        host = Host(children, 2)
        require(host.authority == authority and host.process.pid != first_host, 'Cold host did not replace PID at the same exact origin/mount')
        require(host.ready['launchUrl'] != first_url, 'Cold host did not issue fresh authentication')
        cold = host.observe('cold-before-desktop', ids)
        equal_histories(cold, edited)
        require(not calls(cold, 'session/prompt') and not calls(cold, 'session/fork') and not cold['received'] and not cold['prepared'], 'Cold host recreated history')
        ui = Qt(app, host, children, 2); ui.start()
        require(ui.main.pid != first_ui, 'Cold desktop reused the first process')
        phase('restored-selected-child')
        # Do not navigate or select anything before this readback. The saved
        # message selection must restore itself from the desktop's own index.
        ui.transcript(fixture['edited'], ack(fixture['edited']), fixture['original'])
        restored = host.observe('restored-before-history-open', ids)
        no_new_turns(restored, cold); passive_read(restored, child, fixture['edited'], len(cold['wire']))
        action_start = len(restored['wire'])
        ui.history(child)
        ui.versions(edge, child, fixture['edited'], 'cold-restored-exact-child')
        now = host.observe('cold-history-open-read', ids); no_new_turns(now, cold)
        passive_read(now, child, fixture['edited'], action_start)
        require(receipt_index(host, edge, fixture, 'receipt-after-cold-reopen') == durable,
                'Same-origin cold reopen changed the saved edge/selection')
        for node, content, other, label in ((parent, fixture['original'], fixture['edited'], 'cold-old'),
                                            (child, fixture['edited'], fixture['original'], 'cold-edited')):
            phase(label)
            action_start = len(host.observe(label + '-before-click', ids)['wire'])
            ui.click('查看版本：' + node['messageId'])
            ui.versions(edge, node, content, label + '-selected')
            now = host.observe(label + '-read', ids); no_new_turns(now, cold)
            passive_read(now, node, content, action_start)
            ui.close_history()
            ui.transcript(content, ack(content), other)
            if node == parent:
                action_start = len(host.observe('cold-before-original-history-reopen', ids)['wire'])
                ui.history(parent)
                ui.versions(edge, parent, fixture['original'], 'cold-reopened-original-history')
                now = host.observe('cold-reopened-original-read', ids); no_new_turns(now, cold)
                passive_read(now, parent, fixture['original'], action_start)
        phase('final-no-destructive-calls')
        final = host.observe('final-native-state', ids); no_new_turns(final, cold)
        result.update(parent=parent, child=child, selected=child, authority=authority, desktopSha256=sha(app),
            hostPids=[first_host, host.process.pid], desktopPids=[first_ui, ui.main.pid],
            nativePromptCalls=2, nativeForkCalls=1, destructiveCalls=0, genuineProviderReplies=2,
            desktopReceiptPrivate=True, desktopReceiptPlaintextAbsent=True)
        result['secondDesktopExit'] = ui.quit(); result['secondHostExit'] = host.quit()
        result['status'] = 'passed'
    except Exception as error:
        result['failure'] = {'phase': stage, 'type': type(error).__name__, 'reason': str(error)}
        if ui and ui.accessibility and ui.main and ui.main.poll() is None:
            try:
                save('failed-visible-ui.json', [{'name': n.name, 'rect': n.rect, 'enabled': n.enabled}
                     for n in ui.nodes() if n.name and '://' not in n.name])
            except (ui.accessibility.dbus.DBusException, AssertionError) as diagnostic_error:
                result['uiDiagnosticError'] = type(diagnostic_error).__name__
    finally:
        if ui and ui.accessibility:
            ui.accessibility.close()
        if host and host.process.poll() is None and not host.process.stdin.closed:
            try:
                host.quit()
            except Exception as error:
                result['status'] = 'failed'
                result['shutdownFailure'] = type(error).__name__
        children.close()
        result['processes'] = [row for _, row in children.rows]
        result['driverReturnCode'] = 0 if result['status'] == 'passed' else 1
        save('result.json', result)
    print('F123 ' + result['status'], flush=True)
    return result['driverReturnCode']


if __name__ == '__main__':
    os.umask(0o077)
    raise SystemExit(main())
