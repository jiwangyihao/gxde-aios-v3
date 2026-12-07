#!/usr/bin/env python3
"""Physical XTest input, read-only AT-SPI, and signed native Host receipts.

No AT-SPI action/edit interfaces, QML introspection, synthetic Host state, or
browser are used. The private model only holds/releases its own HTTP stream.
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
        rows = self.accessibility.descriptions(self.pid, {'发送'})
        require(len(rows) == 1, 'Expected one live composer shortcut description')
        hint = rows[0]['description']
        require(hint in ('Enter 发送，Shift+Enter 换行', 'Ctrl+Enter 发送，Enter 换行'),
                'Composer did not expose its actual keyboard mode')
        return hint == 'Enter 发送，Shift+Enter 换行'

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
        return {'draft': draft[0].text.replace('\u2029', '\n'), 'atspiDraft': draft[0].text,
                'draftRect': list(draft[0].rect),
                'shortcutDescriptions': self.accessibility.descriptions(self.pid, {'发送', '停止'}),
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
            require([session['sessionId'] for session in value['sessions']] == [self.session_id],
                    'Displayed session switched or an extra session was created')
        return value

    def settled(self, predicate):
        def lookup():
            value = self.host.observe()
            for key, expected in self.expected.items():
                require(value['counts'][key] <= expected, 'Duplicate native effect: ' + key)
            return value if value['counts'] == self.expected and predicate(value) else None
        return wait_for('native semantic receipt at ' + self.phase, lookup, 10)

    def unchanged(self, label, seconds=.65):
        self.phase = label
        until = time.monotonic() + seconds
        while True:
            value = self.counts(self.host.observe())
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

    def send(self, text, *, key='Return', held=False):
        # Multiline text was assembled with the physical newline shortcut above;
        # xdotool type would turn its LF into an unintended unmodified Return.
        if '\n' in text:
            self.ui.exact(text)
        else:
            self.ui.put(text)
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
        view = self.settled(lambda value: len(value['sessions']) == 1 and value['sessions'][0]['running']
                            and len(value['pending']) == 1)
        session = view['sessions'][0]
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
        self.ui.find('停止', action=True); self.ui.exact('')
        self.ui.absence('发送')
        return view

    def complete(self):
        self.phase = 'complete-' + str(self.expected['model'])
        self.expected['ends'] += 1
        self.host.ask('release')
        view = self.settled(lambda value: not value['sessions'][0]['running'] and not value['pending'])
        ends = [event for event in view['sessions'][0]['events'] if event['type'] == 'turn/end']
        require(ends[-1]['reason'] == 'completed', 'Native turn did not complete')
        require(view['modelCalls'][-1]['finished'] and not view['modelCalls'][-1]['aborted'],
                'Local provider stream did not finish')
        self.ui.absence('停止'); self.ui.find('发送')
        return view

    def stop(self, newer):
        self.ui.put(newer)
        self.ui.key('Return')
        view = self.unchanged('running-enter-' + str(self.expected['model']))
        require(view['sessions'][0]['running'] and view['pending'], 'Running Enter cancelled the active turn')
        self.ui.exact(newer)
        surface, _ = self.stage('running-' + str(self.expected['model']), view)
        stop = next(node for node in surface['controls'] if node['name'] == '停止')
        require(stop['bluePixels'] > stop['rect'][2] * stop['rect'][3] * .12, 'Running stop is not visibly blue')
        starts = [event for event in view['sessions'][0]['events'] if event['type'] == 'turn/start']
        run_id = starts[-1]['turn']
        self.expected['cancels'] += 1; self.expected['ends'] += 1
        self.phase = 'explicit-stop'
        self.ui.click('停止')
        final = self.settled(lambda value: not value['sessions'][0]['running'] and not value['pending'])
        cancel = [row for row in final['wire'] if row['method'] == 'session/cancel'][-1]
        ends = [event for event in final['sessions'][0]['events'] if event['type'] == 'turn/end']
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
        self.send(self.host.ready['spec']['prompt'])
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
        self.phase = 'native-image-rejection'
        self.expected['prompts'] += 1
        self.ui.key('ctrl+Return')
        denied = self.settled(lambda value: any(row['method'] == 'session/prompt' and row['ok'] is False
            and row['errorCode'] == 'session/attachment-invalid' and row['reason'] == 'MODEL_DOES_NOT_SUPPORT_IMAGES'
            for row in value['receipts']))
        self.ui.exact(prompt); self.ui.find('预览草稿附件：' + image.name, action=True)
        require(denied['sessions'] == before['sessions'], 'Denied request altered committed session content')
        self.unchanged('rejected-keeps-text-and-image')
        self.ui.click('移除附件 ' + image.name)
        self.ui.absence('预览草稿附件：' + image.name)
        self.ui.exact(prompt)
        self.unchanged('rejection-no-automatic-resend')
        # Explicit human send after removing the incompatible image, never a controller retry.
        self.send(prompt, key='ctrl+Return')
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
