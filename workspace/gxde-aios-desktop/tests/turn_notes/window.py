#!/usr/bin/env python3
"""Observe installed turn notes and retired native actions on a private Qt seat."""
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import json
import os
import re
import select
import subprocess as sp
import sys
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import balance_x11 as seat
from attachments.desktop import _CHECKED, _Desktop, _Node, _run
from balance_observation import (
    _ACCESSIBLE, _PROPERTIES, _TEXT, _Incomplete, _NativeWindow,
    _ancestry_current, _scan, _window_current, capture_window_baseline,
    find_opened_window,
)
from plugin_action.native_button import ButtonPress

APP = Path('/app/desktop')
OUT = Path('/receipts')
PROMPT = 'Please reply with the word Ready.'
REPLY = 'Ready'
NOTE = 'Code workspace'
PIN = '置顶此会话'
PANEL = '会话置顶'
DRAFT = {'Message draft', '消息草稿'}
BODY = {'Message text', '消息正文'}
EMPTY = {'No messages in this conversation yet\nDescribe your question or add files to get started.',
         '这个会话还没有消息\n描述你的问题，或添加文件开始协作。'}
ACTION = 'org.a11y.atspi.Action'
FOCUSED, ENABLED, SENSITIVE, SHOWING, VISIBLE = (1 << n for n in (12, 8, 24, 25, 30))
STATIC_ROLES = {'label', 'static', 'static text', 'text'}
RETIRED_ERRORS = {'org.freedesktop.DBus.Error.UnknownObject',
                  'org.freedesktop.DBus.Error.UnknownInterface',
                  'org.a11y.atspi.Error.InvalidObject'}
UNSAFE = re.compile(r'(?:https?|wss?)://|\bBearer\s|(?:authorization|credential|api[-_ ]?key|token)\s*[:=]', re.I)
SERVICE_FIELDS = ('pins', 'turns', 'invokes', 'noteInvokes', 'prompts', 'modelRequests')
OBSERVATION_FIELDS = set(SERVICE_FIELDS) | {'active', 'noteScopes', 'noteTurns'}
record = {'schemaVersion': 1, 'passed': False, 'stage': 'isolation', 'checks': {},
          'observations': {}, 'localEnablement': [], 'qtExit': None, 'hostExit': None,
          'qtNaturalExit': False, 'hostNaturalExit': False}


class Refused(AssertionError):
    """Only fixed driver codes, never UI content or protocol exception strings."""


def require(value, code):
    if not value:
        raise Refused(code)


def persist():
    temporary = OUT / 'result.tmp'
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(OUT / 'result.json')


def stage(name):
    record['stage'] = name
    persist()


def checked(name, value):
    record['checks'][name] = bool(value)
    persist()
    require(value, name)


def counter(value):
    return type(value) is int and 0 <= value <= 2**53 - 1


def observation(value):
    # No Host identifiers, diagnostics, URLs or content may cross the receipt boundary.
    require(type(value) is dict and set(value) == OBSERVATION_FIELDS, 'host-observation-shape')
    require(type(value['active']) is bool, 'host-active-shape')
    require(type(value['pins']) is dict and set(value['pins']) == {'A', 'B'}
            and all(type(v) is bool for v in value['pins'].values()), 'host-pin-shape')
    for key in ('invokes', 'noteScopes', 'prompts'):
        expected = {'A', 'B'} if key == 'prompts' else {'A', 'B', 'other'}
        require(type(value[key]) is dict and set(value[key]) == expected
                and all(counter(v) for v in value[key].values()), 'host-counter-shape')
    for key in ('turns', 'noteTurns'):
        require(type(value[key]) is dict and set(value[key]) == {'A', 'B'}, 'host-turn-shape')
        for turns in value[key].values():
            require(type(turns) is list and len(turns) <= 64 and all(counter(v) for v in turns)
                    and len(set(turns)) == len(turns), 'host-turn-keys')
    require(counter(value['noteInvokes']) and counter(value['modelRequests']), 'host-total-shape')
    return value


class Host:
    def __init__(self, stack):
        self.child = None
        self.ready = None
        self.latest = None
        self.quitting = False
        env = dict(os.environ, HOME='/work/host', USERPROFILE='/work/host', M9_TEST_HOME='/work/host')
        for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS',
                    'WAYLAND_DISPLAY', 'GXDE_DSH_LAUNCH_URL'):
            env.pop(key, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', '/tests/turn_notes/host.mjs'],
                              cwd='/work/host', env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                              stderr=sp.DEVNULL, bufsize=0)
        stack.callback(seat.stop, self.child)
        self.ready = self.receive(48)
        require(type(self.ready) is dict and set(self.ready) == {'ready', 'launchUrl', 'ids', 'titles'}
                and self.ready['ready'] is True, 'host-ready-shape')
        require(self.ready['titles'] == {'A': 'Note A', 'B': 'Note B'}, 'synthetic-session-titles')
        ids = self.ready['ids']
        require(type(ids) is dict and set(ids) == {'A', 'B'}
                and all(type(v) is str and 0 < len(v) <= 256 for v in ids.values())
                and ids['A'] != ids['B'], 'distinct-synthetic-sessions')
        parsed = urlsplit(self.ready['launchUrl'])
        require(parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port
                and not parsed.username and not parsed.password, 'private-loopback-origin')

    def receive(self, timeout):
        return json.loads(seat.bounded_line(self.child.stdout.fileno(), timeout, 16384))

    def ask(self, command='observe'):
        require(command in ('observe', 'disable', 'enable', 'quit')
                and self.child.poll() is None and not self.quitting, 'host-command-unavailable')
        self.child.stdin.write((command + '\n').encode('ascii'))
        self.child.stdin.flush()
        if command == 'quit':
            self.quitting = True
            reply = self.receive(15)
            require(reply == {'stopping': True}, 'host-stop-acknowledgement')
            return reply
        self.latest = observation(self.receive(15))
        return self.latest

    def checkpoint(self, name):
        current = self.ask()
        record['observations'][name] = current
        persist()
        return current


class Sample:
    def __init__(self, window, tree):
        self.window, self.tree = window, tree
        self.names = {}
        self.area = seat_bounds(tree.nodes[tree.root].rect)

    def name(self, ref):
        if ref not in self.names:
            require(_ancestry_current(self.window.access, self.tree, ref), 'content-reparented')
            value = str(self.window.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
            require(len(value) <= 2048 and not UNSAFE.search(value), 'native-content-gate')
            self.names[ref] = value
        return self.names[ref]

    def items(self, names, *, roles=None, action=False):
        result = []
        for ref, node in self.tree.nodes.items():
            if not node.visible or not seat.inside(node.rect, self.area) or roles and node.role not in roles:
                continue
            if action and (not node.states & ENABLED or not node.states & SENSITIVE or 'Action' not in node.interfaces):
                continue
            if self.name(ref) in names:
                result.append(ref)
        return result

    def one(self, names, *, roles=None, action=False):
        matches = self.items(names, roles=roles, action=action)
        require(len(matches) <= 1, 'ambiguous-native-control')
        return matches[0] if matches else None

    def has_ancestor(self, ref, *, roles=None, names=None):
        parent = self.tree.nodes[ref].parent
        while parent is not None:
            node = self.tree.nodes[parent]
            if (roles is None or node.role in roles) and (names is None or self.name(parent) in names):
                return True
            parent = node.parent
        return False

    def actions(self, ref):
        node = self.tree.nodes[ref]
        if 'Action' not in node.interfaces:
            return ()
        require(_ancestry_current(self.window.access, self.tree, ref), 'action-reparented')
        values = self.window.access._call(*ref, ACTION, 'GetActions')
        require(len(values) <= 16, 'native-action-count')
        return tuple(str(row[0]).casefold() for row in values)

    def draft_text(self, ref):
        # Only the known composer is read through Text, never settings fields.
        require(self.name(ref) in DRAFT and 'Text' in self.tree.nodes[ref].interfaces,
                'composer-text-boundary')
        access = self.window.access
        require(_ancestry_current(access, self.tree, ref), 'composer-reparented')
        length = int(access._call(*ref, _PROPERTIES, 'Get', _TEXT, 'CharacterCount'))
        require(0 <= length <= len(PROMPT), 'unexpected-draft-length')
        return str(access._call(*ref, _TEXT, 'GetText', access.dbus.Int32(0), access.dbus.Int32(length)))


def seat_bounds(rect):
    x, y, width, height = rect
    return x, y, x + width, y + height


class Window:
    def __init__(self, ui, native, xid):
        self.ui, self.access, self.native, self.xid = ui, ui.accessibility, native, xid
        require(_run('xdotool', 'getwindowpid', xid) == str(ui.main.pid), 'native-window-owner')

    def active(self):
        return (_run('xdotool', 'getactivewindow') == self.xid
                and _run('xdotool', 'getwindowpid', self.xid) == str(self.ui.main.pid))

    def current(self):
        try:
            return _window_current(self.access, self.ui.main.pid, self.native)
        except _Incomplete:
            return False
        except self.access.dbus.DBusException as error:
            if error.get_dbus_name() not in RETIRED_ERRORS:
                raise
            return False

    def sample(self):
        if not self.current():
            return None
        try:
            tree = _scan(self.access, self.ui.main.pid, self.native.ref)
        except _Incomplete:
            return None
        except self.access.dbus.DBusException as error:
            if error.get_dbus_name() not in RETIRED_ERRORS:
                raise
            return None
        require(tree.root[0] == self.native.owner[0], 'native-tree-owner')
        return Sample(self, tree)

    def find(self, names, *, roles=None, action=False):
        def locate():
            sample = self.sample()
            if sample:
                ref = sample.one(names, roles=roles, action=action)
                if ref:
                    return sample, ref
            return None
        return self.ui.wait('owned allowlisted control', locate)

    def click_ref(self, sample, ref, *, action=True):
        node = sample.tree.nodes[ref]
        require(self.active() and self.current() and node.visible and node.states & ENABLED
                and node.states & SENSITIVE and seat.inside(node.rect, sample.area)
                and _ancestry_current(self.access, sample.tree, ref), 'physical-click-owner')
        require(not action or sample.actions(ref), 'physical-action-unavailable')
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)

    def click(self, names, *, roles=None):
        sample, ref = self.find(names, roles=roles, action=True)
        self.click_ref(sample, ref)

    def key(self, sequence):
        require(self.active() and self.current(), 'physical-key-owner')
        self.ui.key(sequence)

    def opened(self, before):
        native = self.ui.wait('new owned native dialog', lambda:
                             find_opened_window(self.access, self.ui.main.pid, before))
        xid = self.ui.wait('new owned active window', lambda:
                           (value if (value := _run('xdotool', 'getactivewindow')) != self.xid
                            and _run('xdotool', 'getwindowpid', value) == str(self.ui.main.pid) else None))
        return Window(self.ui, native, xid)

    def close_to(self, main):
        self.key('Escape')
        self.ui.wait('owned dialog withdrawn', lambda: not self.current() and main.active())

    def select(self, title):
        def locate():
            sample = self.sample()
            if not sample:
                return None
            ref = sample.one({title}, roles={'tree item'}, action=True)
            if ref:
                require(sample.has_ancestor(ref, roles={'tree'}), 'session-tree-ancestry')
                return sample, ref
            toggle = sample.one({'Conversation list', '会话列表'}, roles={'push button'}, action=True)
            if toggle:
                self.click_ref(sample, toggle)
                return None
            code_mode = sample.one({'Code'}, roles={'push button'}, action=True)
            if code_mode:
                self.click_ref(sample, code_mode)
                return None
            group = sample.one({'Note workspace'}, roles={'push button'}, action=True)
            if group:
                # Read only this synthetic group's disclosure, never archive its path/IDs.
                description = str(self.access._call(*group, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
                if description.casefold().endswith((' · collapsed', ' · 已折叠')):
                    self.click_ref(sample, group)
            return None
        sample, ref = self.ui.wait('synthetic workspace tree item', locate)
        self.click_ref(sample, ref)
        self.find({'Current conversation: ' + title, '当前会话：' + title})

    def focus_control(self, names, role):
        for _ in range(80):
            sample = self.sample()
            ref = sample.one(names, roles={role}, action=True) if sample else None
            if ref and sample.tree.nodes[ref].states & FOCUSED:
                return sample, ref
            self.key('Tab')
        raise Refused('settings-control-not-keyboard-reachable')

    def enable_workspace(self, label, *, rediscover=False):
        before = capture_window_baseline(self.access, self.ui.main.pid)
        require(before is not None, 'settings-baseline')
        self.key('ctrl+comma')
        settings = self.opened(before)
        settings.click({'Community extensions', '社区扩展'}, roles={'list item'})
        if rediscover:
            settings.focus_control({'Refresh extensions', '刷新扩展'}, 'push button')
            settings.key('space')
        sample, switch = settings.focus_control({'Workspace'}, 'check box')
        initial = bool(sample.tree.nodes[switch].states & _CHECKED)
        if not initial:
            settings.key('space')
        def is_enabled():
            current = settings.sample()
            ref = current.one({'Workspace'}, roles={'check box'}, action=True) if current else None
            return bool(ref and current.tree.nodes[ref].states & _CHECKED)
        settings.ui.wait('local Workspace opt-in', is_enabled)
        record['localEnablement'].append({'stage': label, 'rediscoveryRequested': rediscover,
                                          'initiallyEnabled': initial, 'changedByUser': not initial,
                                          'enabled': True})
        persist()
        settings.close_to(self)

    def reveal_panels(self):
        sample = self.sample()
        if sample and sample.one({PANEL}, roles={'push button'}, action=True):
            return
        self.click({'More actions', '更多操作'}, roles={'push button'})
        sample, ref = self.find({'Desktop extensions', '桌面扩展'}, roles={'menu item', 'check menu item'}, action=True)
        disclosure = {"initiallyChecked": bool(sample.tree.nodes[ref].states & _CHECKED)}
        record.setdefault("sidebarDisclosure", []).append(disclosure)
        if sample.tree.nodes[ref].states & _CHECKED:
            self.key('Escape')
        else:
            self.click_ref(sample, ref)
        sample, ref = self.find({PANEL}, roles={'push button'}, action=True)
        disclosure['visiblePinRect'] = list(sample.tree.nodes[ref].rect)

    def pin_panel(self):
        self.reveal_panels()
        before = capture_window_baseline(self.access, self.ui.main.pid)
        require(before is not None, 'pin-panel-baseline')
        self.click({PANEL}, roles={'push button'})
        panel = self.opened(before)
        panel.find({'当前会话未置顶'})
        return panel

    def capture_pin(self):
        sample, ref = self.find({PIN}, roles={'push button'}, action=True)
        access, pid = self.access, self.ui.main.pid
        allowed = sample.tree.nodes
        window = self

        class ScopedAccess:
            # Reuse the native ButtonPress matcher without allowing its traversal
            # to read other application windows (in particular connection settings).
            def _root(self, requested):
                require(requested == pid and window.current(), 'capture-window-owner')
                return window.native.ref

            def _call(self, bus, path, interface, method, *args):
                require((bus, path) in allowed, 'capture-window-boundary')
                return access._call(bus, path, interface, method, *args)

        scoped = ScopedAccess()
        scoped.dbus = access.dbus
        metadata = sample.tree.nodes[ref]
        target = _Node(PIN, '', metadata.rect, metadata.states, metadata.interfaces)
        press = ButtonPress.capture(SimpleNamespace(main=self.ui.main, accessibility=scoped), target)
        require((press.bus, press.path) == ref, 'captured-native-identity')
        return press, sample, ref


def same_services(before, after):
    return all(before[key] == after[key] for key in SERVICE_FIELDS)


def quiet(host, before, label):
    # Observe queued native dispatch without another UI action or a direct API write.
    end = time.monotonic() + .65
    while True:
        current = host.ask()
        require(same_services(before, current), 'unexpected-service-delta')
        if time.monotonic() >= end:
            break
        time.sleep(.10)
    record['observations'][label] = current
    checked(label + '-no-service-delta', True)
    return current


def expected_history(current, *, pinned=False):
    prepared = record['observations'].get('prepared-A')
    return (current['pins'] == {'A': False, 'B': pinned}
            and current['invokes'] == {'A': 0, 'B': int(pinned), 'other': 0}
            and len(current['turns']['A']) == 1 and current['turns']['B'] == []
            and (prepared is None or current['turns'] == prepared['turns'])
            and current['prompts'] == {'A': 1, 'B': 0} and current['modelRequests'] == 1
            and current['noteInvokes'] == 0 and current['noteScopes']['other'] == 0
            and current['noteTurns']['B'] == [])


def feed_matches(current):
    return (current['noteScopes']['A'] > 0
            and set(current['noteTurns']['A']) == set(current['turns']['A'])
            and current['noteTurns']['B'] == [] and current['noteScopes']['other'] == 0)


def transcript(main, *, empty=False):
    sample = main.sample()
    if sample is None or not main.active():
        return None
    draft = sample.one(DRAFT)
    header = sample.one({'Current conversation: Note ' + ('B' if empty else 'A'),
                         '当前会话：Note ' + ('B' if empty else 'A')})
    if not draft or not header:
        return None
    top = sample.tree.nodes[header].rect[1] + sample.tree.nodes[header].rect[3]
    bottom = sample.tree.nodes[draft].rect[1]
    notes = [ref for ref in sample.items({NOTE}) if not sample.has_ancestor(ref, roles={'tree'})]
    require(len(notes) <= 1, 'duplicate-visible-turn-note')
    if empty:
        placeholder = sample.one(EMPTY, roles=STATIC_ROLES)
        if not placeholder:
            return None
        if notes or sample.items({PROMPT, REPLY}) or sample.items(BODY):
            return None
        return sample, placeholder
    reply = sample.one({REPLY}, roles=STATIC_ROLES)
    sent = sample.one({PROMPT}, roles=STATIC_ROLES)
    if not reply or not sent or not notes:
        return None
    require(sample.has_ancestor(reply, names=BODY), 'reply-not-in-real-message-body')
    note = notes[0]
    n, r, u = (sample.tree.nodes[ref] for ref in (note, reply, sent))
    actions = set(sample.actions(note))
    focus_actions = {'setfocus', 'set focus'}
    description = str(main.access._call(*note, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
    record['footerSemantics'] = {
        'staticRole': n.role in STATIC_ROLES,
        'workspaceCredit': description == 'Workspace',
        'focusAction': bool(actions & focus_actions),
        'otherActions': len(actions - focus_actions),
    }
    require(n.role in STATIC_ROLES and description == 'Workspace', 'wrong-native-annotation')
    require(not actions - focus_actions, 'turn-note-exposes-nonfocus-action')
    if not (top <= u.rect[1] < u.rect[1] + u.rect[3] <= r.rect[1]
            and r.rect[1] + r.rect[3] <= n.rect[1]
            and n.rect[1] + n.rect[3] <= bottom
            and 0 <= n.rect[1] - r.rect[1] - r.rect[3] <= 160
            and r.rect[0] <= n.rect[0] < n.rect[0] + n.rect[2] <= r.rect[0] + r.rect[2]):
        return None
    return sample, note


def retired(access, press):
    try:
        parts = access._call(press.bus, press.path, _ACCESSIBLE, 'GetState')
    except access.dbus.DBusException as error:
        if error.get_dbus_name() not in RETIRED_ERRORS:
            raise
        return True
    states = sum(int(part) << (32 * index) for index, part in enumerate(parts))
    required = ENABLED | SENSITIVE | SHOWING | VISIBLE
    return bool(states & (1 << 6)) or states & required != required


def reject_old(ui, host, press, before, label):
    ui.wait('captured native object retired', lambda: retired(ui.accessibility, press))
    # Deliberately operate the captured bus/path/index, never rediscover by label.
    outcome = press.invoke(ui.accessibility, retired=True)
    checked(label + '-old-object-refused', outcome == 'declined' or outcome in RETIRED_ERRORS)
    return quiet(host, before, label)


def send_turn(main, host):
    sample, draft = main.find(DRAFT)
    require(sample.draft_text(draft) == '', 'nonempty-initial-draft')
    main.click_ref(sample, draft, action=False)
    def focused():
        current, ref = main.find(DRAFT)
        return bool(current.tree.nodes[ref].states & FOCUSED)
    main.ui.wait('synthetic composer focus', focused)
    require(main.active(), 'typing-window-owner')
    sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', PROMPT],
           check=True, timeout=5, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    def typed():
        current, ref = main.find(DRAFT)
        return current.draft_text(ref) == PROMPT
    main.ui.wait('exact synthetic outgoing draft', typed)
    main.click({'Send', '发送'}, roles={'push button'})
    def completed():
        current = host.ask()
        require(current['prompts']['A'] <= 1 and current['prompts']['B'] == 0
                and current['modelRequests'] <= 1, 'unexpected-prompt-or-model-request')
        return current if len(current['turns']['A']) == 1 else None
    current = main.ui.wait('one persisted completed GUI turn', completed, timeout=25)
    checked('only-explicit-A-turn', expected_history(current))
    record['observations']['prepared-A'] = current
    persist()


def scenario(main, host):
    stage('select-A-and-send-one-normal-turn')
    main.select('Note A')
    send_turn(main, host)
    stage('local-Workspace-opt-in')
    before = host.ask()
    main.enable_workspace('initial-local-opt-in')
    quiet(host, before, 'local-opt-in')
    stage('A-terminal-note')
    sample, note = main.ui.wait('static note under actual terminal reply', lambda: transcript(main))
    current = host.checkpoint('A-note')
    checked('A-authentic-scoped-feed', expected_history(current) and feed_matches(current))
    checked('A-static-terminal-note', True)
    main.click_ref(sample, note, action=False)
    quiet(host, current, 'static-note-click')

    stage('capture-A-native-pin')
    panel_a = main.pin_panel()
    first, _, _ = panel_a.capture_pin()
    panel_a.close_to(main)
    stage('switch-to-empty-B')
    main.select('Note B')
    main.ui.wait('empty B without A note', lambda: transcript(main, empty=True))
    current = host.checkpoint('B-empty')
    checked('B-empty-without-A-note', expected_history(current) and feed_matches(current))
    panel_b = main.pin_panel()
    second, _, _ = panel_b.capture_pin()
    checked('A-to-B-distinct-native-address', first.bus == second.bus and first.path != second.path)
    stage('attempt-retired-A-in-B')
    current = reject_old(main.ui, host, first, current, 'retired-A-in-B')
    checked('retired-A-keeps-both-unpinned', expected_history(current))

    stage('official-loader-disable-with-B-present')
    panel_b.find({PIN}, roles={'push button'}, action=True)
    disabled = host.ask('disable')
    record['observations']['loader-disabled'] = disabled
    checked('official-loader-disabled', not disabled['active'] and same_services(current, disabled))
    def withdrawn():
        if not panel_b.current():
            return retired(main.access, second)
        sample = panel_b.sample()
        return bool(sample and not sample.items({PIN}, roles={'push button'}, action=True)
                    and retired(main.access, second))
    main.ui.wait('Host disable retires the displayed B control', withdrawn)
    checked('host-disable-retired-visible-B-control', True)
    current = reject_old(main.ui, host, second, disabled, 'disabled-B')
    checked('disabled-B-no-write', not current['active'] and expected_history(current))
    if panel_b.current():
        panel_b.close_to(main)
    main.ui.wait('owned main after loader disable', main.active)

    stage('official-loader-enable')
    enabled = host.ask('enable')
    record['observations']['loader-enabled'] = enabled
    checked('official-loader-enabled', enabled['active'] and same_services(current, enabled))
    # Local presentation permission is observed separately, never represented as
    # a server ACL or substituted for the actual loader lifecycle above.
    main.enable_workspace('after-loader-enable', rediscover=True)
    current = quiet(host, enabled, 'reenabled-local-opt-in')
    main.ui.wait('B still empty after enable', lambda: transcript(main, empty=True))
    fresh_b = main.pin_panel()
    third, sample, ref = fresh_b.capture_pin()
    checked('reenabled-B-has-fresh-address', third.bus == second.bus
            and third.path not in (first.path, second.path))
    current = reject_old(main.ui, host, second, current, 'disabled-address-after-enable')
    stage('one-explicit-fresh-B-pin')
    # The positive control is a physical click on the freshly captured live B
    # control, not a direct invoke request or a manual plugin callback.
    fresh_b.click_ref(sample, ref)
    after = main.ui.wait('owner registry confirms exactly one B pin', lambda:
                         (value if expected_history(value := host.ask(), pinned=True) else None))
    fresh_b.find({'当前会话已置顶'})
    fresh_b.find({'取消置顶'}, roles={'push button'}, action=True)
    checked('fresh-B-click-accepted-once', after['active'] and feed_matches(after))
    current = quiet(host, after, 'fresh-B-owner-readback')
    fresh_b.close_to(main)

    stage('fresh-A-note-and-owner-readback')
    subscriptions_before = current['noteScopes']['A']
    main.select('Note A')
    main.ui.wait('fresh A terminal note', lambda: transcript(main))
    def returned_feed():
        value = host.ask()
        return value if (expected_history(value, pinned=True) and feed_matches(value)
                         and value['noteScopes']['A'] > subscriptions_before) else None
    current = main.ui.wait('fresh scoped A feed after return', returned_feed)
    record['observations']['A-returned'] = current
    checked('A-note-returned-from-own-feed', True)
    fresh_a = main.pin_panel()
    fourth, _, _ = fresh_a.capture_pin()
    checked('returned-A-has-fresh-unpinned-control', fourth.bus == first.bus
            and fourth.path not in (first.path, second.path, third.path))
    current = reject_old(main.ui, host, first, current, 'old-A-after-return')
    checked('old-A-not-retargeted', expected_history(current, pinned=True))
    fresh_a.close_to(main)
    main.ui.wait('A note after final panel readback', lambda: transcript(main))
    final = host.checkpoint('final-owner-readback')
    checked('final-owner-state', final['active'] and expected_history(final, pinned=True) and feed_matches(final))


def cleanup(ui, main, host):
    # Failure cleanup can force-stop a child, but never turn that into a passing
    # natural exit. No exception text or application output is retained.
    if ui is not None and ui.main is not None:
        natural = True
        try:
            for _ in range(3):
                if ui.main.poll() is not None:
                    break
                xid = _run('xdotool', 'getactivewindow')
                if _run('xdotool', 'getwindowpid', xid) != str(ui.main.pid):
                    require(main is not None, 'cleanup-main-unavailable')
                    _run('xdotool', 'windowactivate', '--sync', main.xid)
                    xid = _run('xdotool', 'getactivewindow')
                require(_run('xdotool', 'getwindowpid', xid) == str(ui.main.pid), 'cleanup-key-owner')
                quitting_desktop = main is not None and main.current() and main.active()
                # This isolated seat has no tray or owned engine. Use the window manager's
                # normal close request, and fail rather than treating forced cleanup as success.
                ui.key('alt+F4')
                try:
                    ui.main.wait(timeout=8 if quitting_desktop else 2)
                except sp.TimeoutExpired:
                    pass
        except Exception:
            natural = False
        if ui.main.poll() is None:
            natural = False
            seat.stop(ui.main)
        record['qtExit'] = ui.main.poll()
        record['qtNaturalExit'] = natural and record['qtExit'] == 0
    if host is not None and host.child is not None:
        orderly = False
        try:
            if host.ready is not None and host.child.poll() is None:
                after = host.checkpoint('after-Qt-close')
                final = record['observations'].get('final-owner-readback')
                if final is not None:
                    checked('shutdown-no-service-delta', same_services(final, after))
                host.ask('quit')
                host.child.stdin.close()  # Deliver EOF, then await natural Host shutdown.
                code = host.child.wait(timeout=15)
                eof = select.select([host.child.stdout.fileno()], [], [], 2)[0]
                orderly = code == 0 and bool(eof) and os.read(host.child.stdout.fileno(), 1) == b''
        except Exception:
            orderly = False
        finally:
            if host.child.stdin and not host.child.stdin.closed:
                host.child.stdin.close()
            if host.child.poll() is None:
                seat.stop(host.child)
            record['hostExit'] = host.child.poll()
            record['hostNaturalExit'] = orderly
    persist()


def run():
    ui = main = host = None
    done = False
    try:
        with ExitStack() as stack:
            try:
                seat.isolated()
                for path in (Path('/work'), Path('/work/home'), Path('/work/host'), OUT):
                    seat.private_directory(path)
                require(not any(name in os.environ for name in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY',
                                                               'AT_SPI_BUS_ADDRESS', 'GXDE_DSH_LAUNCH_URL')),
                        'inherited-personal-seat')
                seat.ROOT.mkdir(parents=True, mode=0o700)
                seat.private_display(stack)
                seat.attest_display()
                checked('isolated-private-seat', True)
                stage('installed-stock-Host')
                host = Host.__new__(Host)
                host.__init__(stack)
                baseline = host.checkpoint('initial')
                checked('empty-unpinned-fixture', baseline['active']
                        and baseline['pins'] == {'A': False, 'B': False}
                        and baseline['turns'] == baseline['noteTurns'] == {'A': [], 'B': []}
                        and baseline['invokes'] == baseline['noteScopes'] == {'A': 0, 'B': 0, 'other': 0}
                        and baseline['prompts'] == {'A': 0, 'B': 0}
                        and baseline['modelRequests'] == baseline['noteInvokes'] == 0)
                stage('installed-native-Qt')
                work = Path('/work/ui')
                work.mkdir(mode=0o700)
                data = work / 'data'
                data.mkdir(mode=0o700)
                ui = _Desktop(APP, APP, work, {}, {}, OUT)
                stack.callback(ui.close)
                env = dict(ui.env, GXDE_DSH_LAUNCH_URL=host.ready.pop('launchUrl'),
                           DSH_HOME=str(ui.home / 'dsh'), DSH_AGENTS_HOME=str(ui.home / 'agents'),
                           USERPROFILE=str(ui.home), M9_TEST_HOME=str(ui.home))
                ui.main = sp.Popen([str(APP), '--chat', '--data-dir', str(data)], cwd=work, env=env,
                                   stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                del env
                host.ready = {'ready': True}  # IDs and the private bootstrap stay out of receipts.
                seat.main_window(ui, sp.DEVNULL)
                checked('installed-Qt-actor', os.path.samefile(Path('/proc') / str(ui.main.pid) / 'exe', APP))
                before = ui.wait('single owned accessibility window', lambda:
                                 capture_window_baseline(ui.accessibility, ui.main.pid))
                require(len(before.visible) == 1, 'unexpected-initial-native-windows')
                native = _NativeWindow(before.owner, next(iter(before.visible)))
                main = Window(ui, native, _run('xdotool', 'getactivewindow'))
                scenario(main, host)
                done = True
                stage('natural-shutdown')
            finally:
                cleanup(ui, main, host)
    except Exception as error:
        record['failure'] = str(error) if type(error) is Refused else 'observer-or-process-failure'
        # Local source locations identify the failed control without logging UI or exception text.
        trace = error.__traceback__
        record['failureLines'] = []
        while trace:
            if trace.tb_frame.f_code.co_filename == __file__:
                record['failureLines'].append(trace.tb_lineno)
            trace = trace.tb_next
    record['passed'] = (done and record['qtNaturalExit'] and record['hostNaturalExit']
                        and bool(record['checks']) and all(record['checks'].values())
                        and 'failure' not in record)
    if record['passed']:
        record['stage'] = 'complete'
    persist()
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(run())
