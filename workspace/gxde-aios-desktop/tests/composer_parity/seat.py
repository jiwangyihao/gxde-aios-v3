#!/usr/bin/env python3
"""Physical XTest input, read-only AT-SPI, and signed native Host receipts.

No AT-SPI action/edit interfaces, QML introspection, synthetic Host state, or
browser are used. Only real HTTP reply bytes and the private model stream are held.
"""
from __future__ import annotations

import configparser
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'window_turn'))
from desktop import Child, OPENBOX_RC, error_record, safe
from ui import Commands, Native, UI, attest_environment, digest, process, require, same_process, wait_for
from attachments.desktop import choose_composer_menu
from PIL import Image

OUTPUT, STATE = Path('/mnt/evidence'), Path('/mnt/profile/f014')
SOURCE = HERE.parents[1]
APP = Path('/mnt/install/usr/bin/gxde-aios-desktop')
SUBMITTING, QUEUED = '正在提交…', '已加入队列'
IMAGE_NOTICE = '发送时会将原图附到当前会话。原图可能含元数据。'
IMAGE_FAILURE = ('session/attachment-invalid / MODEL_DOES_NOT_SUPPORT_IMAGES: '
                 '目标会话的模型不支持图像；原图和文字已保留，请选择支持图像的模型后明确重试。')
SHORTCUTS = ('Ctrl+Enter 发送，Enter 换行', 'Enter 发送，Shift+Enter 换行')
RUNNING_HINT = '可以先写草稿，等本次回复结束后再发送。'
STOP_HINT = '停止当前会话的这次运行，不提交草稿。'
COPY = {SUBMITTING, QUEUED, IMAGE_NOTICE, IMAGE_FAILURE}
POSITIVE_COPY = (QUEUED, '已发送', '已提交', '已送达', '模型已收到')


def save(name, value):
    require(re.fullmatch(r'[A-Za-z0-9_.-]+', name), 'Invalid evidence name')
    (OUTPUT / name).write_text(json.dumps(safe(value), ensure_ascii=False, indent=2) + '\n', encoding='utf8')


class ComposerUI(UI):
    def label(self, _context, source):
        return source  # The isolated seat explicitly installs the zh_CN locale.

    def put(self, text):
        if text:
            self.put_draft(text, 'composer parity fixture')
        else:
            self.click(self.draft_name, action=False)
            self.key('ctrl+a'); self.key('BackSpace')
            self.exact('')

    def type_more(self, text):
        self.input('type', purpose='composer continuation', characters=len(text), sha256=digest(text.encode()))
        self.commands.run('xdotool', 'type', '--clearmodifiers', '--delay', 2, '--file', '-', data=text.encode())

    def exact(self, text):
        # Qt's accessibility Text interface uses paragraph separators for LF.
        # Native Host text comparisons remain byte-for-byte; raw AT-SPI survives in each snapshot.
        return wait_for('exact retained composer draft',
                        lambda: self.find(self.draft_name).text.replace('\u2029', '\n') == text)

    def absence(self, name):
        return wait_for('hidden control ' + name, lambda: not any(node.name == name for node in self.nodes()))

    def choose_menu(self, name):
        capture = {}
        label = 'menu-' + str(len(self.inputs))
        def observe(stage, popup, keys, info):
            if stage == 'opened':
                self.input('native-popup-selection', item=name, popupXid=popup, keys=keys)
                _, capture['screen'] = self.image(label)
                return
            time.sleep(.08)  # Allow the newly highlighted row to paint before taking its picture.
            _, selected = self.image(label + '-selected')
            props = self.commands.text('xprop', '-id', popup, '_NET_WM_PID', 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE')
            save(label + '.native.json', dict(capture, pid=self.pid, xid=popup, xwininfo=info,
                                              xprop=props, selectedScreen=selected, requestedItem=name))
        choose_composer_menu(self.pid, name, self.click, self.key, wait_for, observe)

    def setting_enabled(self):
        surface = self.surface()
        actions = surface['shortcutDescriptions']
        require(len(actions) == 1 and actions[0]['name'] == '发送', 'Shortcut mode was read from an active Stop')
        hint = actions[0]['description']
        require(hint in SHORTCUTS, 'Idle Send did not expose its actual keyboard mode')
        enabled = hint == SHORTCUTS[1]
        self.keyboard_copy(surface, enter=enabled, running=False)
        return enabled

    def keyboard_copy(self, surface, *, enter, running, pending=False):
        hint = SUBMITTING if pending else RUNNING_HINT if running else SHORTCUTS[bool(enter)]
        natural = ('描述你想做的事，' if surface['homeVisible'] else '输入消息，') + hint + '，可拖入文件'
        descriptions = (hint,) if pending or running else (hint, natural)
        require(surface['editorDescription'] in descriptions, 'Active editor description differs from its actual state')
        action = {'name': '停止', 'description': STOP_HINT} if running else {'name': '发送', 'description': hint}
        require(surface['shortcutDescriptions'] == [action], 'Live action description confuses Stop with Send')

    def copy_labels(self, surface, text):
        x, y, width, height = surface['draftRect']
        return [row for row in surface['copy'] if row['name'] == text
                and row['rect'][1] >= y + height and row['rect'][0] >= x
                and row['rect'][0] + row['rect'][2] <= x + width]

    def require_copy(self, surface, text):
        labels = self.copy_labels(surface, text)
        require(len(labels) == 1 and labels[0]['text'] in ('', text) and text in surface['visibleText'],
                'Full visible and accessible composer copy is missing: ' + text)

    def no_positive(self, surface):
        exposed = [*surface['a11yNames'], *surface['visibleText'], surface['editorDescription']]
        require(not any(label in text for text in exposed for label in POSITIVE_COPY),
                'Composer claimed acceptance or delivery without its own native receipt')

    def add_file(self, path):
        self.choose_menu('添加文件')
        self.find('添加文件（保留原始内容）')
        self.key('ctrl+l'); self.key('ctrl+a')
        self.type_more(str(path)); self.key('Return')
        self.absence('添加文件（保留原始内容）')
        self.find('预览草稿附件：' + path.name, action=True)

    def surface(self):
        nodes = self.nodes()
        draft = [node for node in nodes if node.name == self.draft_name and 'Text' in node.interfaces]
        require(len(draft) == 1, 'Expected one real visible composer')
        row_names = {node.name for node in nodes if node.name.startswith('打开会话：')}
        descriptions = self.accessibility.descriptions(self.pid, {self.draft_name, '发送', '停止'} | row_names)
        editor = [row['description'] for row in descriptions if row['name'] == self.draft_name]
        require(len(editor) == 1, 'Expected one active editor accessibility description')
        return {'atMs': time.time_ns() // 1000000,
                'draft': draft[0].text.replace('\u2029', '\n'), 'atspiDraft': draft[0].text,
                'draftRect': list(draft[0].rect), 'editorDescription': editor[0],
                'shortcutDescriptions': [row for row in descriptions if row['name'] in ('发送', '停止')],
                'sessionBindings': [row for row in descriptions if row['name'] in row_names],
                'copy': [{'name': node.name, 'text': node.text, 'rect': list(node.rect)} for node in nodes
                         if node.name in COPY],
                'a11yNames': sorted({node.name for node in nodes if node.name}),
                'controls': [{'name': node.name, 'rect': list(node.rect), 'enabled': node.enabled,
                              'states': node.states, 'interfaces': sorted(node.interfaces)} for node in nodes
                             if node.name in ('发送', '停止', '正在停止…', '添加', 'Enter 发送', 'DSH 已连接')
                             or node.name.startswith(('预览草稿附件：', '移除附件 '))],
                'headings': [node.name for node in nodes if node.name.startswith('当前会话：')],
                'homeVisible': any(node.name == '有什么可以帮你？' for node in nodes),
                'visibleText': sorted({node.text or node.name for node in nodes
                                       if 'Text' in node.interfaces and (node.text or node.name)}),
                'inputSerial': len(self.inputs)}


class Host:
    def __init__(self, report):
        self.child = Child('installed-host-and-local-provider', [os.environ['GXDE_DSH_NODE'], HERE / 'host.mjs'],
                           report, cwd=STATE, protocol=True)
        self.ready = self.receive(40)
        require(self.ready.get('ready') and self.ready['identity']['pid'] == self.child.pid,
                'Installed Host did not announce its original process')
        self.url = self.ready.pop('launchUrl')
        save('host-ready.json', self.ready)

    def receive(self, timeout=12):
        value = json.loads(self.child.stdout.line(timeout))
        if value.get('failed') or value.get('problems'):
            save('host-error-' + str(time.monotonic_ns()) + '.json', value)
        require(not value.get('failed') and not value.get('problems'), 'Native fixture reported an error')
        return value

    def ask(self, command):
        require(self.child.poll() is None, 'Original Host exited')
        self.child.child.stdin.write((command + '\n').encode()); self.child.child.stdin.flush()
        return self.receive()

    def observe(self):
        return self.ask('observe')


class Journey:
    def __init__(self):
        self.report = {'case': 'composer-parity', 'passed': False, 'checkpoints': [], 'checks': {},
                       'scope': 'installed --chat, physical X11, real stock DSH, no remote provider'}
        self.commands = Commands(self.report)
        self.native = Native(self.commands)
        self.ui = self.host = self.primary = None
        self.phase = 'setup'
        self.expected = dict(prompts=0, cancels=0, creates=0, model=0, userMessages=0, starts=0, ends=0,
                             enqueues=0, steers=0, forks=0, tools=0)
        self.session_id = None
        self.guard_session_id = None

    def bootstrap(self):
        self.report['isolation'] = attest_environment(self.commands, STATE, OUTPUT)
        with APP.open('rb') as binary:
            require(binary.read(4) == b'\x7fELF', 'Candidate is not an installed ELF')
        self.report['installed'] = {'path': str(APP), 'sha256': digest(APP.read_bytes())}
        require(not re.search(r'0x[1-9a-fA-F]', self.commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK')),
                'An unrelated window manager is present')
        config = STATE / 'openbox.xml'; config.write_text(OPENBOX_RC)
        wm = Child('private-openbox', ['openbox', '--sm-disable', '--config-file', config], self.report, cwd=STATE)
        def owner():
            text = self.commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK')
            match = re.search(r'0x[0-9a-fA-F]+', text)
            return int(match[0], 16) if match and int(match[0], 16) else None
        xid = wait_for('private window manager', owner)
        properties = self.commands.text('xprop', '-id', xid, '_NET_WM_NAME', '_NET_SUPPORTING_WM_CHECK')
        reciprocal = re.search(r'_NET_SUPPORTING_WM_CHECK[^\n]*?(0x[0-9a-fA-F]+)', properties)
        identity = process(wm.pid)
        require(wm.poll() is None and identity and identity['namespaces'] == self.report['isolation']['driver']['namespaces']
                and 'Openbox' in properties and reciprocal and int(reciprocal[1], 16) == xid,
                'Sole private Openbox did not establish reciprocal EWMH ownership')
        self.report['windowManager'] = {'identity': identity, 'ownerXid': xid, 'supportProperties': properties,
            'attestation': 'no preexisting WM on private Xvfb; sole spawned Openbox; reciprocal EWMH support window'}
        address = 'unix:path=' + str(STATE / 'accessibility.sock')
        bus = Child('private-accessibility-bus', ['dbus-daemon', '--session', '--nofork', '--nopidfile',
                    '--address=' + address, '--print-address=1'], self.report, cwd=STATE, protocol=True)
        announced = bus.stdout.line(5).decode().strip()
        require(announced.split(',', 1)[0] == address, 'Accessibility bus escaped the profile')
        os.environ['AT_SPI_BUS_ADDRESS'] = announced
        self.commands.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', announced)
        xlib = self.native.xlib
        xlib.XkbSetAutoRepeatRate.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        xlib.XkbSetAutoRepeatRate.restype = ctypes.c_int
        xlib.XkbGetAutoRepeatRate.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        xlib.XkbGetAutoRepeatRate.restype = ctypes.c_int
        xlib.XAutoRepeatOn.argtypes = [ctypes.c_void_p]
        xlib.XAutoRepeatOn.restype = ctypes.c_int
        xlib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        xlib.XSync.restype = ctypes.c_int
        display = xlib.XOpenDisplay(None)
        require(display, 'Cannot configure the attested private keyboard')
        try:
            require(xlib.XkbSetAutoRepeatRate(display, 0x100, 250, 40), 'Private XKB repeat configuration failed')
            xlib.XAutoRepeatOn(display); xlib.XSync(display, False)
            delay, interval = ctypes.c_uint(), ctypes.c_uint()
            require(xlib.XkbGetAutoRepeatRate(display, 0x100, ctypes.byref(delay), ctypes.byref(interval))
                    and (delay.value, interval.value) == (250, 40), 'Private XKB repeat readback differs')
            self.report['keyboardRepeat'] = {'delayMs': delay.value, 'intervalMs': interval.value,
                                             'rateHz': 1000 / interval.value, 'source': 'XkbGetAutoRepeatRate'}
        finally:
            xlib.XCloseDisplay(display)
        self.ui = ComposerUI(self.commands, self.native, OUTPUT, SOURCE, self.report)
        self.host = Host(self.report)
        self.start_primary()

    def start_primary(self):
        env = dict(os.environ, GXDE_DSH_LAUNCH_URL=self.host.url)
        self.primary = Child('shipping-chat', [APP, '--chat'], self.report, cwd=STATE / 'work', env=env,
                             supplied_link=True)
        self.ui.pid = self.primary.pid
        identity = process(self.primary.pid)
        require(identity and identity['exe'] == str(APP), 'Qt primary differs from the installed candidate')
        require(identity['namespaces'] == self.report['isolation']['driver']['namespaces'], 'Qt escaped isolation')
        self.xid = self.ui.mapped()
        self.commands.run('xdotool', 'windowmove', self.xid, 30, 35, 'windowsize', self.xid, 1380, 900,
                          'windowactivate', '--sync', self.xid)
        self.ui.find('DSH 已连接')
        self.ui.find('消息草稿')
        self.primary_identity = identity
        self.report.setdefault('desktopIdentities', []).append({'identity': identity, 'xid': self.xid})

    def counts(self, value):
        require(value['counts'] == self.expected,
                'Unexpected native prompt/cancel/create/model/history counts at ' + self.phase)
        require(value['snapshotSource'] == 'signed-native-session-list-and-events', 'Snapshot is not native readback')
        require(value['identity'] == self.host.ready['identity'], 'Native Host identity changed')
        if self.session_id:
            ids = {self.session_id} | ({self.guard_session_id} if self.guard_session_id else set())
            require({session['sessionId'] for session in value['sessions']} == ids,
                    'An unexpected session was created or a native session disappeared')
        return value

    def session(self, value):
        return next(session for session in value['sessions'] if session['sessionId'] == self.session_id)

    def displayed_session(self, surface, session):
        rows = [row for row in surface['sessionBindings']
                if row['description'].endswith(' · ' + session['sessionId'])]
        require(len(rows) == 1, 'Displayed session title is not bound to the native session identity')
        title = rows[0]['name'][len('打开会话：'):]
        require(surface['headings'] == ['当前会话：' + title] and not surface['homeVisible'],
                'Receipt feedback is displayed in the wrong session')
        return title

    def settled(self, predicate):
        def lookup():
            value = self.host.observe()
            for key, expected in self.expected.items():
                require(value['counts'][key] <= expected, 'Duplicate native effect: ' + key)
            return value if value['counts'] == self.expected and predicate(value) else None
        return wait_for('native semantic receipt at ' + self.phase, lookup, 10)

    def unchanged(self, label, seconds=.65, *, no_positive=False):
        self.phase = label
        until = time.monotonic() + seconds
        while True:
            value = self.counts(self.host.observe())
            if no_positive:
                surface = self.ui.surface(); self.ui.no_positive(surface)
                self.report.setdefault('noPositiveSamples', []).append({
                    'phase': label, 'atMs': surface['atMs'], 'copy': surface['copy'], 'counts': value['counts']})
            if time.monotonic() >= until:
                break
            time.sleep(.12)
        self.stage(label, value)
        return value

    def stage(self, label, host=None):
        self.phase = label
        view = host if host is not None else self.counts(self.host.observe())
        native = self.native.state(self.primary.pid, self.xid, self.ui.title)
        require(same_process(self.primary_identity, native['process']) and native['ownerPid'] == self.primary.pid
                and native['mapState'] == 'IsViewable', 'Native screenshot identity differs from Qt primary')
        surface = self.ui.surface()
        image, capture = self.ui.image(label)
        wx, wy, ww, wh = native['rect']
        for copy in surface['copy']:
            x, y, w, h = copy['rect']
            require(wx <= x < x+w <= wx+ww and wy <= y < y+h <= wy+wh
                    and 0 <= x < x+w <= image.width and 0 <= y < y+h <= image.height,
                    'Composer copy is clipped outside the visible native window')
        for control in surface['controls']:
            if control['name'] not in ('发送', '停止') or not control['enabled']:
                continue
            x, y, w, h = control['rect']; pixels = image.crop((x, y, x+w, y+h)).getdata()
            control['bluePixels'] = sum(b > r + 30 and b > g + 8 for r, g, b in pixels)
        save(label + '.host.json', view)
        save(label + '.native.json', native)
        save(label + '.ui.json', surface)
        self.report['checkpoints'].append({'name': label, 'screen': capture, 'host': label + '.host.json',
            'native': label + '.native.json', 'ui': label + '.ui.json', 'counts': view['counts']})
        return surface, view

    def send(self, text, *, key='Return', held=False, receipt=None):
        # Multiline text was assembled with the physical newline shortcut above;
        # xdotool type would turn its LF into an unintended unmodified Return.
        if '\n' in text:
            self.ui.exact(text)
        else:
            self.ui.put(text)
        enter = self.ui.setting_enabled()
        hold_id = self.host.ask('hold-prompt')['armed'] if receipt else None
        self.phase = 'held-enter' if held else 'send-' + str(self.expected['prompts'] + 1)
        self.expected['prompts'] += 1; self.expected['model'] += 1
        self.expected['userMessages'] += 1; self.expected['starts'] += 1
        if self.session_id is None:
            self.expected['creates'] += 1
        if held:
            self.ui.input('held-key', sequence='Return', durationMs=1400, repeatDelayMs=250, repeatRateHz=25)
            self.commands.run('xdotool', 'keydown', 'Return')
            try:
                time.sleep(1.4)
            finally:
                self.commands.run('xdotool', 'keyup', 'Return')
        else:
            self.ui.key(key)
        view = self.settled(lambda value: self.session(value)['running'] and len(value['pending']) == 1
                            and any(row['id'] == value['modelCalls'][-1]['preparationId']
                                    for row in value['prepared']))
        save(self.phase + '-dispatch.host.json', view)
        session = self.session(view)
        self.session_id = self.session_id or session['sessionId']
        self.counts(view)
        users = [event for event in session['events'] if event['type'] == 'user/message' and event['source'] == 'user']
        require(users[-1]['text'] == text, 'Host committed text differs from the physically entered draft')
        prompts = [row for row in view['wire'] if row['method'] == 'session/prompt']
        require(prompts[-1]['sessionId'] == self.session_id and prompts[-1]['requestId'] == users[-1]['requestId'],
                'Desktop prompt and native user record identities differ')
        call = view['modelCalls'][-1]
        require(digest(text.encode()) in call['userTextHashes'] and call['sessionId'] == self.session_id,
                'Local provider did not receive the displayed session prompt')
        require(any(row['id'] == call['preparationId'] and row['sessionId'] == self.session_id
                    and row['routeMatches'] for row in view['prepared']), 'Provider preparation is not the native route')
        if receipt:
            view, hold = self.held_receipt(hold_id)
            require(hold['native']['ok'] is True and hold['native']['accepted'] is True,
                    'Held success is not the real accepted native result.value.accepted')
            title = self.pending_copy(receipt + '-pending', view, text, enter=enter, running=True)
            if receipt == 'scoped':
                view = self.release_in_other_session(hold, enter=enter, title=title)
            else:
                view = self.release_receipt(hold)
                self.ui.find(QUEUED, timeout=3)
                surface, view = self.stage('native-accepted-queue-copy', view)
                self.ui.require_copy(surface, QUEUED)
                require(SUBMITTING not in surface['a11yNames'] and surface['draft'] == '',
                        'Accepted unchanged draft did not leave pending state')
                self.ui.keyboard_copy(surface, enter=enter, running=True)
                self.displayed_session(surface, self.session(view))
                self.report['checks']['queueAdmissionCopy'] = {
                    'holdId': hold_id, 'rpcId': hold['native']['rpcId'], 'sessionId': self.session_id,
                    'nativeSource': hold['native']['source'], 'result.value.accepted': hold['native']['accepted'],
                    'requestMode': hold['native']['requestMode'], 'pendingCheckpoint': receipt + '-pending',
                    'queueCheckpoint': 'native-accepted-queue-copy', 'counts': view['counts']}
                self.ui.absence(QUEUED)
                expired, _ = self.stage('queue-feedback-expired')
                self.ui.no_positive(expired)
                require(expired['atMs'] - surface['atMs'] < 4500,
                        'Queue acknowledgement did not expire briefly')
        self.ui.find('停止', action=True); self.ui.exact('')
        self.ui.absence('发送')
        return view

    def held_receipt(self, hold_id):
        def ready(value):
            return any(row['id'] == hold_id and row.get('native') for row in value['replyHolds'])
        view = self.settled(ready)
        hold = next(row for row in view['replyHolds'] if row['id'] == hold_id)
        reply = hold['native']
        require(hold['releasedAt'] is None and hold['finishedAt'] is None
                and not any(row['rpcId'] == reply['rpcId'] for row in view['receipts']),
                'Native reply reached Qt before the pending-copy observation')
        require(reply['source'] == 'installed-startHost-native-http-dispatch-reply'
                and reply['method'] == 'session/prompt' and reply['requestMode'] == 'queue'
                and reply['sessionId'] == self.session_id,
                'Held bytes are not this session\'s native queue-mode prompt reply')
        calls = [row for row in view['wire'] if row.get('rpcId') == reply['rpcId']]
        require(len(calls) == 1 and calls[0]['method'] == 'session/prompt'
                and calls[0]['sessionId'] == self.session_id and calls[0]['requestId'] == reply['requestId']
                and calls[0].get('status') is None,
                'Held native HTTP reply does not match the sole physical desktop RPC')
        return view, hold

    def pending_copy(self, label, view, text, *, enter, running, image=None):
        self.ui.find(SUBMITTING)
        self.ui.exact(text)
        if image:
            self.ui.find('预览草稿附件：' + image.name, action=True)
        surface, _ = self.stage(label, view)
        self.ui.require_copy(surface, SUBMITTING)
        self.ui.no_positive(surface)
        self.ui.keyboard_copy(surface, enter=enter, running=running, pending=True)
        title = self.displayed_session(surface, self.session(view))
        require(IMAGE_FAILURE not in surface['a11yNames'], 'Native rejection was displayed before its HTTP release')
        if image:
            self.ui.require_copy(surface, IMAGE_NOTICE)
        return title

    def release_receipt(self, hold):
        reply = hold['native']
        require(self.host.ask('release-prompt ' + hold['id'])['released'] == hold['id'],
                'Released the wrong native HTTP reply')
        view = self.settled(lambda value: any(row['rpcId'] == reply['rpcId'] for row in value['receipts']))
        receipts = [row for row in view['receipts'] if row['rpcId'] == reply['rpcId']]
        require(len(receipts) == 1 and receipts[0]['holdId'] == hold['id']
                and all(receipts[0][key] == value for key, value in reply.items()),
                'Released HTTP receipt differs from the genuine held dispatch bytes or result')
        finished = next(row for row in view['replyHolds'] if row['id'] == hold['id'])
        require(finished['nativeReadyAt'] <= finished['releasedAt'] <= finished['finishedAt'] == receipts[0]['at'],
                'Native hold/release/finish ordering is invalid')
        return self.counts(view)

    def release_in_other_session(self, hold, *, enter, title):
        # A second, idle session witnesses scope without an extra prompt or a second journey.
        self.ui.click('新建会话')
        self.ui.find('主机工作目录（可留空）')
        self.ui.click('主机工作目录（可留空）', action=False)
        self.ui.type_more(str(STATE / 'work'))
        self.expected['creates'] += 1
        self.ui.click('确认')
        view = self.settled(lambda value: len(value['sessions']) == 2)
        guard = next(session for session in view['sessions'] if session['sessionId'] != self.session_id)
        self.guard_session_id = guard['sessionId']
        self.ui.absence('主机工作目录（可留空）')
        self.ui.exact('')
        surface, _ = self.stage('other-session-before-native-release', self.counts(view))
        self.displayed_session(surface, guard); self.ui.no_positive(surface)
        self.ui.keyboard_copy(surface, enter=enter, running=False)
        require(SUBMITTING not in surface['a11yNames'] and not guard['running'],
                'The other session inherited the originating composer\'s pending state')
        view = self.release_receipt(hold)
        surface, _ = self.stage('other-session-after-native-release', view)
        self.displayed_session(surface, guard); self.ui.no_positive(surface)
        require(next(row for row in view['sessions'] if row['sessionId'] == self.guard_session_id) == guard,
                'The originating receipt changed the unrelated native session')
        self.unchanged('other-session-no-queue-feedback', no_positive=True)
        self.ui.choose(title)
        self.ui.exact('')
        surface, view = self.stage('returned-session-no-stale-queue-feedback')
        self.displayed_session(surface, self.session(view)); self.ui.no_positive(surface)
        self.ui.keyboard_copy(surface, enter=enter, running=True)
        self.report['checks']['queueSessionScope'] = {
            'rpcId': hold['native']['rpcId'], 'accepted': hold['native']['accepted'],
            'nativeSource': hold['native']['source'], 'originSessionId': self.session_id,
            'displayedDuringRelease': self.guard_session_id, 'guardNativeSessionUnchanged': True,
            'originDraftClearedOnItsOwnReceipt': True, 'counts': view['counts']}
        return view

    def complete(self):
        self.phase = 'complete-' + str(self.expected['model'])
        self.expected['ends'] += 1
        self.host.ask('release')
        view = self.settled(lambda value: not self.session(value)['running'] and not value['pending'])
        ends = [event for event in self.session(view)['events'] if event['type'] == 'turn/end']
        require(ends[-1]['reason'] == 'completed', 'Native turn did not complete')
        require(view['modelCalls'][-1]['finished'] and not view['modelCalls'][-1]['aborted'],
                'Local provider stream did not finish')
        self.ui.absence('停止'); self.ui.find('发送')
        return view

    def stop(self, newer):
        self.ui.put(newer)
        self.ui.key('Return')
        view = self.unchanged('running-enter-' + str(self.expected['model']))
        require(self.session(view)['running'] and view['pending'], 'Running Enter cancelled the active turn')
        self.ui.exact(newer)
        surface, _ = self.stage('running-' + str(self.expected['model']), view)
        self.ui.keyboard_copy(surface, enter=True, running=True)
        stop = next(node for node in surface['controls'] if node['name'] == '停止')
        require(stop['bluePixels'] > stop['rect'][2] * stop['rect'][3] * .12, 'Running stop is not visibly blue')
        starts = [event for event in self.session(view)['events'] if event['type'] == 'turn/start']
        run_id = starts[-1]['turn']
        self.expected['cancels'] += 1; self.expected['ends'] += 1
        self.phase = 'explicit-stop'
        self.ui.click('停止')
        final = self.settled(lambda value: not self.session(value)['running'] and not value['pending'])
        cancel = [row for row in final['wire'] if row['method'] == 'session/cancel'][-1]
        ends = [event for event in self.session(final)['events'] if event['type'] == 'turn/end']
        require(cancel['sessionId'] == self.session_id and cancel.get('status') == 200,
                'Blue stop did not cancel the displayed session')
        receipts = [row for row in final['receipts'] if row['method'] == 'session/cancel'
                    and row['rpcId'] == cancel['rpcId']]
        require(cancel['rpcId'] and len(receipts) == 1 and receipts[0]['ok'] is True
                and receipts[0]['status'] == 200,
                'Blue stop lacks exactly one successful native receipt for its RPC')
        require(ends[-1]['turn'] == run_id and ends[-1]['reason'] == 'aborted' and ends[-1]['cause'] == 'user',
                'Stop terminal is not a user cancellation of the displayed running turn')
        require(final['modelCalls'][-1]['aborted'], 'Explicit stop did not close the real model request')
        self.ui.absence('停止'); self.ui.exact(newer)
        send = self.ui.find('发送', action=True)
        require(tuple(send.rect) == tuple(stop['rect']), 'Idle send and active stop moved between positions')
        self.report['checks']['stop-' + str(self.expected['cancels'])] = {
            'sessionId': self.session_id, 'turn': run_id, 'cancelRpcId': cancel['rpcId'],
            'terminalReason': ends[-1]['reason'], 'terminalCause': ends[-1]['cause'], 'cancelReceipt': receipts[0],
            'retainedNewerDraft': newer, 'oneExplicitPhysicalClick': True, 'sameButtonRect': list(send.rect)}
        self.unchanged('stopped-' + str(self.expected['model']))

    def reopen(self):
        old = self.primary
        record = {'oldIdentity': self.primary_identity, 'beforeSettings': self.setting_file(),
                  'beforeLiveMode': self.ui.setting_enabled()}
        reopens = self.report.setdefault('reopens', [])
        reopens.append(record)
        label = 'reopen-' + str(len(reopens))
        save(label + '-before.json', record)
        self.ui.close_window(self.xid)
        require(old.wait(8) == 0, 'Shipping Qt did not close normally')
        self.primary = None
        self.start_primary()
        require(self.primary.pid != old.pid, 'Cold reopen did not start a new Qt primary')
        self.counts(self.host.observe())
        record.update(newIdentity=self.primary_identity, afterSettings=self.setting_file(),
                      afterLiveMode=self.ui.setting_enabled())
        save(label + '-after.json', record)

    def setting_file(self):
        path = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
        settings = configparser.ConfigParser(); settings.read(path)
        require(settings.has_option('ChatInput', 'enterToSend'), 'Composer setting was not persisted in ChatInput')
        value = settings.getboolean('ChatInput', 'enterToSend')
        return {'path': str(path), 'sha256': digest(path.read_bytes()), 'enterToSend': value}

    def run(self):
        self.bootstrap()
        home, initial = self.stage('home')
        require(not initial['sessions'] and home['homeVisible'], 'Virgin installed --chat did not show its real home')
        require(self.ui.setting_enabled(), 'Enter-send must default to enabled in a virgin profile')
        self.ui.put('   '); self.ui.key('Shift+Return'); self.ui.key('Return')
        self.unchanged('blank-no-send')
        self.ui.put('Composer first line.'); self.ui.key('Shift+Return'); self.ui.type_more('Composer second line.')
        multiline = 'Composer first line.\nComposer second line.'
        self.ui.exact(multiline)
        self.unchanged('shift-newline-no-send')
        # This seat owns the composer, not W4's home auto-submit integration.
        # The standalone shell opens its genuine creation dialog on home Enter.
        self.ui.put(self.host.ready['spec']['prompt']); self.ui.key('Return')
        self.ui.find('主机工作目录（可留空）')
        self.unchanged('home-enter-opens-create-dialog')
        self.ui.click('主机工作目录（可留空）', action=False)
        self.ui.type_more(str(STATE / 'work'))
        self.expected['creates'] += 1
        self.phase = 'physical-session-creation'
        self.ui.click('确认')
        created = self.settled(lambda value: len(value['sessions']) == 1 and not value['sessions'][0]['running'])
        self.session_id = created['sessions'][0]['sessionId']
        self.ui.absence('主机工作目录（可留空）')
        self.ui.find('发送', action=True)
        self.unchanged('created-session-no-automatic-send')
        self.send(self.host.ready['spec']['prompt'], receipt='accepted')
        session_surface, _ = self.stage('default-enter-running')
        require(not session_surface['homeVisible'] and session_surface['headings'], 'Home did not become a displayed session')
        self.report['checks']['sameInstanceHomeToSession'] = {'pid': self.primary.pid, 'xid': self.xid,
            'sessionId': self.session_id, 'hostIdentity': self.host.ready['identity'],
            'path': 'standalone creation dialog then explicit Enter; W4 auto-submit is outside this seat'}
        self.stop(self.host.ready['spec']['draft'])
        self.send('Composer held Enter.', held=True)
        self.unchanged('held-enter-exactly-once')
        self.stop('Composer newer draft after held Enter.')
        self.ui.put('Composer first line.'); self.ui.key('Shift+Return'); self.ui.type_more('Composer second line.')
        self.ui.exact(multiline)
        self.send(multiline)
        self.complete(); self.stage('idle')

        self.ui.choose_menu('Enter 发送')
        require(not self.ui.setting_enabled(), 'Physical setting toggle did not disable Enter-send')
        self.ui.put('Composer alternative first.'); self.ui.key('Return')
        self.ui.type_more('Composer alternative second.')
        alternative = 'Composer alternative first.\nComposer alternative second.'
        self.ui.exact(alternative)
        self.unchanged('alternative-enter-newline')
        self.send(alternative, key='ctrl+Return')
        self.complete(); self.stage('alternative-control-enter')
        self.reopen()
        require(not self.ui.setting_enabled(), 'Setting did not persist across cold Qt reopen')
        setting = self.setting_file(); require(setting['enterToSend'] is False, 'Persisted setting differs from physical menu')
        self.report['checks']['persistentSetting'] = setting
        self.ui.put('Composer reopened setting.'); self.ui.key('Return')
        self.ui.exact('Composer reopened setting.\n')
        self.unchanged('reopened-enter-newline')
        self.send('Composer reopened explicit control.', key='ctrl+Return')
        self.complete()

        # Real clipboard text belongs to this private X server; paste is the shipping menu command.
        clipboard = 'Composer original clipboard text.'
        self.ui.put(clipboard); self.ui.key('ctrl+a'); self.ui.key('ctrl+c'); self.ui.put('')
        self.ui.choose_menu('粘贴'); self.ui.exact(clipboard)
        self.unchanged('plus-menu-paste')
        image = STATE / 'composer-image.png'
        Image.new('RGB', (7, 5), (24, 91, 167)).save(image)
        self.report['imageFixture'] = {'path': str(image), 'sha256': digest(image.read_bytes()),
            'provenance': 'Generated RGB 7x5 image in this virgin private profile; no external original',
            'providerInputModalities': ['text']}
        self.ui.add_file(image)
        prompt = 'Composer rejected image draft.'
        self.ui.put(prompt)
        before = self.counts(self.host.observe())
        surface, _ = self.stage('original-image-before-submit', before)
        self.ui.require_copy(surface, IMAGE_NOTICE); self.ui.no_positive(surface)
        self.ui.keyboard_copy(surface, enter=False, running=False)
        self.phase = 'native-image-rejection'
        hold_id = self.host.ask('hold-prompt')['armed']
        self.expected['prompts'] += 1
        self.ui.key('ctrl+Return')
        waiting, hold = self.held_receipt(hold_id)
        require(hold['native']['ok'] is False and hold['native']['errorCode'] == 'session/attachment-invalid'
                and hold['native']['reason'] == 'MODEL_DOES_NOT_SUPPORT_IMAGES',
                'Held denial is not the unchanged native image-policy rejection')
        self.pending_copy('rejection-pending', waiting, prompt, enter=False, running=False, image=image)
        denied = self.release_receipt(hold)
        self.ui.exact(prompt); self.ui.find('预览草稿附件：' + image.name, action=True)
        wait_for('visible composer rejection reason',
                 lambda: self.ui.copy_labels(self.ui.surface(), IMAGE_FAILURE))
        surface, _ = self.stage('native-rejection-copy', denied)
        self.ui.require_copy(surface, IMAGE_FAILURE); self.ui.require_copy(surface, IMAGE_NOTICE)
        self.ui.no_positive(surface); self.ui.keyboard_copy(surface, enter=False, running=False)
        require(SUBMITTING not in surface['a11yNames'], 'Rejection left stale submitting copy')
        require(denied['sessions'] == before['sessions'], 'Denied request altered committed session content')
        require(digest(image.read_bytes()) == self.report['imageFixture']['sha256'], 'Original retained image changed')
        self.report['checks']['rejectedCopy'] = {
            'holdId': hold_id, 'rpcId': hold['native']['rpcId'], 'sessionId': self.session_id,
            'nativeSource': hold['native']['source'], 'nativeErrorCode': hold['native']['errorCode'],
            'nativeReason': hold['native']['reason'], 'displayedFailure': IMAGE_FAILURE,
            'retainedDraft': prompt, 'retainedImageSha256': self.report['imageFixture']['sha256'],
            'countsBefore': before['counts'], 'countsAfter': denied['counts']}
        self.unchanged('rejected-keeps-text-and-image', no_positive=True)
        self.ui.click('移除附件 ' + image.name)
        self.ui.absence('预览草稿附件：' + image.name)
        self.ui.exact(prompt)
        self.unchanged('rejection-no-automatic-resend')
        # Explicit human send after removing the incompatible image, never a controller retry.
        self.send(prompt, key='ctrl+Return', receipt='scoped')
        self.complete(); self.stage('recovery-explicit-send')
        self.ui.choose_menu('Enter 发送')
        require(self.ui.setting_enabled(), 'Enter-send could not be restored through its real setting')
        self.reopen(); require(self.ui.setting_enabled(), 'Restored setting did not persist')
        self.report['checks']['restoredPersistentSetting'] = self.setting_file()
        self.ui.put(''); final = self.unchanged('final-idle')
        cancel_receipts = [row for row in final['receipts'] if row['method'] == 'session/cancel']
        cancel_rpcs = {row['rpcId'] for row in final['wire'] if row['method'] == 'session/cancel'}
        require(bool(cancel_receipts) and len(cancel_receipts) == self.expected['cancels']
                and len(cancel_rpcs) == self.expected['cancels']
                and {row['rpcId'] for row in cancel_receipts} == cancel_rpcs
                and all(row['ok'] is True and row['status'] == 200 for row in cancel_receipts),
                'Physical cancellations lack exactly one successful native receipt each')
        self.report['finalCounts'] = final['counts']
        self.report['passed'] = True

    def cleanup(self):
        if self.primary and self.primary.poll() is None:
            try:
                self.commands.run('xdotool', 'windowactivate', '--sync', self.xid)
                self.ui.close_window(self.xid)
                require(self.primary.wait(8) == 0, 'Qt cleanup exit failed')
            except Exception as error:
                self.report.setdefault('cleanupErrors', []).append(error_record(error))
        if self.host and self.host.child.poll() is None:
            try:
                save('host-final.json', self.host.ask('quit'))
                require(self.host.child.wait(8) == 0, 'Host cleanup exit failed')
            except Exception as error:
                self.report.setdefault('cleanupErrors', []).append(error_record(error))
        if self.ui:
            self.ui.close()
        for child in reversed(Child.instances):
            if child.poll() is None:
                try:
                    child.terminate('private fixture teardown')
                except Exception as error:
                    self.report.setdefault('cleanupErrors', []).append(error_record(error))
            child.refresh()
        if self.report.get('cleanupErrors'):
            self.report['passed'] = False
        save('result.json', self.report)


def main():
    journey = Journey()
    try:
        journey.run()
    except Exception as error:
        journey.report['failure'] = {'phase': journey.phase, **error_record(error)}
        if journey.primary and journey.primary.poll() is None and journey.ui:
            try:
                host = journey.host.observe() if journey.host else None
                journey.stage('failure', host)
            except Exception as capture_error:
                journey.report['failureCapture'] = error_record(capture_error)
    finally:
        journey.cleanup()
    print(json.dumps({'passed': journey.report['passed'], 'phase': journey.phase}, ensure_ascii=False))
    return 0 if journey.report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
