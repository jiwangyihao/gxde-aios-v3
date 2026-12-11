#!/usr/bin/env python3
"""F079: physical settings edits and three real turns on one installed --chat."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _Desktop, _run
from context_capacity_x11 import PREFIXES, capture as capture_capacity
from model_request_x11 import capture as capture_controls, rendered
from panel_reading.window import active_owned, find_any, physical_click

APP, OUT = Path('/app/desktop'), Path('/receipts')
SELECTOR, OPTION = '请求设置模型', '上下文窗口'
FIELD, SAVE, CLEAR = '上下文窗口 token 数', '保存上下文窗口', '清除上下文覆盖'
RELOAD, CURRENT = '重新读取模型设置', '当前请求设置模型：'
UNKNOWN, OVERRIDE, INHERITED = '上下文窗口：未配置覆盖', '上下文窗口覆盖：', '继承的上下文窗口：'
CHECKED, EDITABLE, FOCUSED = (1 << n for n in (4, 7, 12))
TARGET, PEER, MODEL, NEIGHBOR = 'capacity-unknown', 'capacity-known', 'shared-text', 'other-text'
CONTEXT, LIMIT, OUTPUT = 88000, 1000000, 128
PROFILE = ('revision', 'configured', 'userWindow', 'baseWindow', 'neighborWindow', 'peerWindow',
           'peerUserWindow', 'peerBaseWindow', 'neighborUserWindow', 'neighborBaseWindow',
           'outputCap', 'writes', 'outsideTargetSha256', 'targetFieldPath', 'sources', 'settingsFile')
NATIVE = ('id', 'turns', 'requestId', 'contextWindow', 'reportedInput', 'answer', 'end', 'contextSeq')
UNSAFE = re.compile(r'https?://|\bBearer\s|authorization|api[-_]?key|launchUrl', re.I)
record = {'schemaVersion': 1, 'scenario': 'F079-context-window', 'passed': False, 'stage': 'isolation',
          'inputs': [], 'readbacks': [], 'checkpoints': {}, 'turns': [], 'checks': [],
          'scope': 'One installed --chat; stock web/llm-pi-ai; private profile, X11, DBus and loopback only',
          'limits': 'Three synthetic target turns. Native request/context is an execution budget, not a discovered denominator. No external provider, inherited-target clear, or other platform claim.'}


def require(value, reason):
    if not value:
        raise AssertionError(reason)


def persist():
    tmp = OUT / 'result.tmp'
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(OUT / 'result.json')


def stage(name):
    record['stage'] = name
    persist()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def area(xid):
    geometry = _run('xwininfo', '-id', xid)
    x, y, width, height = [int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                           for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    return x, y, x + width, y + height


def inside(node, bounds):
    x, y, width, height = node.rect
    return node.visible and bounds[0] <= x < x + width <= bounds[2] and bounds[1] <= y < y + height <= bounds[3]


class Host:
    def __init__(self, stack):
        env = dict(os.environ, HOME='/work/host', USERPROFILE='/work/host', M9_TEST_HOME='/work/host',
                   DSH_HOME='/work/host/dsh', DSH_AGENTS_HOME='/work/host/agents')
        for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
            env.pop(key, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs'))],
                              cwd='/work/host', env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                              stderr=sp.DEVNULL, bufsize=0)
        stack.callback(self.cleanup)
        self.ready = self.receive(48)
        require(self.ready.get('ready') is True, 'stock-host-not-ready')
        url = urlsplit(self.ready['launchUrl'])
        require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and
                not url.username and not url.password, 'host-origin-is-not-owned-loopback')

    def receive(self, timeout):
        value = json.loads(seat.bounded_line(self.child.stdout.fileno(), timeout, 262144))
        require(not value.get('error'), 'stock-host-reported-error')
        return value

    def ask(self, command='observe'):
        require(command in ('observe', 'quit') and self.child.poll() is None, 'host-command-unavailable')
        self.child.stdin.write((command + '\n').encode())
        self.child.stdin.flush()
        return self.receive(15)

    def finish(self):
        require(self.ask('quit') == {'stopping': True}, 'host-stop-not-accepted')
        self.child.stdin.close()
        record['hostExit'] = self.child.wait(timeout=15)
        record['hostOrderly'] = record['hostExit'] == 0

    def cleanup(self):
        if self.child.poll() is None:
            # Failure cleanup must not replace the first functional blocker.
            try:
                self.finish()
            except Exception as error:
                record['hostCleanupError'] = type(error).__name__
                record['hostOrderly'] = False
                seat.stop(self.child)
        record['hostExit'] = self.child.returncode


class Window:
    def __init__(self, ui, xid):
        self.ui, self.main, self.xid = ui, xid, xid

    def key(self, key):
        require(active_owned(self.ui, self.xid), 'keyboard-window-not-owned')
        self.ui.key(key)
        record['inputs'].append({'stage': record['stage'], 'key': key})

    def node(self, name, role=None):
        bounds = area(self.xid)
        matches = [node for node in self.ui.accessibility.nodes(self.ui.main.pid, role=role)
                   if node.name == name and inside(node, bounds)]
        require(len(matches) <= 1, 'ambiguous-named-control')
        return matches[0] if matches else None

    def reach(self, name, role=None):
        self.ui.wait('native control ' + name, lambda: self.node(name, role))
        # The v3 settings scroller reveals focused controls. Traverse it with real
        # Tab input rather than editing scroll offsets or clicking clipped nodes.
        for _ in range(64):
            node = self.node(name, role)
            if node and inside(node, area(self.xid)):
                return node
            self.key('Tab')
        raise AssertionError('native-control-not-visibly-reachable')

    def click(self, name, role=None, disabled=False):
        node = self.reach(name, role)
        if disabled:
            require(not node.enabled and active_owned(self.ui, self.xid), 'expected-disabled-control')
            x, y, width, height = node.rect
            _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        else:
            physical_click(self.ui, node, self.xid)
        record['inputs'].append({'stage': record['stage'], 'click': name, 'disabled': disabled})

    def sidebar(self, title):
        require(self.xid == self.main, 'sidebar-while-settings-open')
        node = find_any(self.ui, {'打开会话：' + title, 'Open conversation: ' + title}, action=True)
        physical_click(self.ui, node, self.main)
        record['inputs'].append({'stage': record['stage'], 'click': node.name})
        find_any(self.ui, {'当前会话：' + title, 'Current conversation: ' + title})

    def wait_for_dialog(self, description):
        def opened():
            xid = _run('xdotool', 'getactivewindow')
            return xid if xid != self.main and active_owned(self.ui, xid) else None
        self.xid = self.ui.wait(description, opened)

    def open_settings(self):
        require(self.xid == self.main, 'settings-already-open')
        self.key('ctrl+comma')
        self.wait_for_dialog('owned stock settings window')
        self.click('模型请求', 'list item')
        self.reach(SELECTOR)

    def close_dialog(self):
        require(self.xid != self.main, 'no-dialog-to-close')
        self.key('Escape')
        self.ui.wait('dialog closed to the same chat', lambda: active_owned(self.ui, self.main))
        self.xid = self.main

    def capacity(self, case, measured):
        require(self.xid == self.main, 'context-button-outside-chat')
        buttons = [n for n in self.ui.nodes() if n.visible and n.enabled and n.name.startswith('上下文用量：')]
        require(len(buttons) == 1, 'no-unique-context-usage-button')
        self.click(buttons[0].name)
        self.wait_for_dialog('owned context details window')
        sample = capture_capacity(self.ui, case, measured, OUT, area(self.xid))
        sample['opener'] = buttons[0].name
        self.close_dialog()
        return sample

    def choose(self, provider, model, capture_list=False):
        self.click(SELECTOR)
        choice = '选择请求设置模型：' + provider + ' / ' + model
        self.reach(choice, 'list item')
        if capture_list:
            names = {'选择请求设置模型：' + p + ' / ' + m
                     for p, m in ((TARGET, MODEL), (PEER, MODEL), (TARGET, NEIGHBOR))}
            nodes = [self.reach(name, 'list item') for name in sorted(names)]
            self.capture('route-list', nodes)
        self.click(choice, 'list item')
        self.ui.wait('selected request-settings route', lambda: any(
            rendered(n) == CURRENT + provider + ' / ' + model for n in self.ui.nodes()))
        self.click(OPTION, 'radio button')
        self.ui.wait('context option checked', lambda: (n := self.node(OPTION, 'radio button')) and n.states & CHECKED)
        self.reach(FIELD)

    def edit(self, text):
        self.click(FIELD)
        self.ui.wait('context field focused', lambda: self.node(FIELD).states & FOCUSED)
        self.key('ctrl+a')
        self.key('BackSpace')
        if text:
            _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', text)
        record['inputs'].append({'stage': record['stage'], 'type': text, 'control': FIELD})
        self.ui.wait('exact typed context text', lambda: self.node(FIELD).text == text)

    def capture(self, name, nodes):
        require(nodes and all(not UNSAFE.search(n.name + '\n' + n.text) for n in nodes), 'unsafe-capture-content')
        sample = capture_controls(self.ui, name, nodes, OUT, area(self.xid))
        record['readbacks'].append(sample)
        persist()
        return sample

    def settings(self, name, provider, model, value, override, draft=None):
        expected = str(value) if value is not None else ''
        if draft is not None:
            expected = draft
        label = ((OVERRIDE if override else INHERITED) + str(value) + ' token') if value is not None else UNKNOWN
        self.reach(FIELD)
        def ready():
            nodes = self.ui.nodes()
            field = self.node(FIELD)
            option = self.node(OPTION, 'radio button')
            return nodes if (field and field.enabled and field.states & EDITABLE and field.text == expected
                             and option and option.states & CHECKED and label in {rendered(n) for n in nodes}
                             and CURRENT + provider + ' / ' + model in {rendered(n) for n in nodes}) else None
        nodes = self.ui.wait('visible context setting ' + name, ready, timeout=9)
        controls = {SELECTOR, OPTION, FIELD, SAVE, CLEAR, RELOAD}
        prefixes = (CURRENT, OVERRIDE, INHERITED, UNKNOWN, '宿主输出上限：')
        bounds = area(self.xid)
        selected = [n for n in nodes if inside(n, bounds) and (n.name in controls or rendered(n).startswith(prefixes))]
        require(any(rendered(n) == label for n in selected), 'context-source-label-not-visible')
        return self.capture(name, selected)

    def invalid_feedback(self):
        def feedback():
            nodes = [n for n in self.ui.accessibility.nodes(self.ui.main.pid, role='status bar')
                     if inside(n, area(self.xid)) and re.search(r'上下文|context', rendered(n), re.I)
                     and re.search(r'整数|数字|integer|digit', rendered(n), re.I)]
            return nodes or None
        return self.ui.wait('meaningful visible context validation feedback', feedback, timeout=6)


def exercise(stack):
    seat.isolated()
    seat.ROOT.mkdir(parents=True, mode=0o700)
    seat.private_display(stack)
    seat.attest_display()
    stage('stock-private-host')
    host = Host(stack)
    ready = host.ready
    require(tuple(ready[key] for key in ('target', 'peer', 'model', 'neighbor')) == (TARGET, PEER, MODEL, NEIGHBOR),
            'wrong-synthetic-routes')
    ids, titles = ready['ids'], ready['titles']
    require(ids['target'] != ids['peer'] and titles == {'target': 'Context target', 'peer': 'Context peer'},
            'wrong-session-identities')
    record['fixture'] = {key: ready[key] for key in ('target', 'peer', 'model', 'neighbor', 'ids', 'titles')}
    work = Path('/work/ui')
    work.mkdir(mode=0o700)
    data = work / 'data'
    data.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, OUT)
    def cleanup_ui():
        ui.close()
        record['qtExit'] = ui.main.returncode if ui.main else None
    stack.callback(cleanup_ui)
    env = dict(ui.env, GXDE_DSH_LAUNCH_URL=ready.pop('launchUrl'), DSH_HOME=str(ui.home / 'dsh'),
               DSH_AGENTS_HOME=str(ui.home / 'agents'), USERPROFILE=str(ui.home), M9_TEST_HOME=str(ui.home))
    ui.main = sp.Popen([str(APP), '--chat', '--data-dir', str(data)], cwd=work, env=env,
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    seat.main_window(ui, sp.DEVNULL)
    win = Window(ui, _run('xdotool', 'getactivewindow'))
    record['installed'] = {'sha256': sha('/proc/%s/exe' % ui.main.pid), 'pid': ui.main.pid, 'xid': win.main,
                           'args': ['--chat', '--data-dir', '/work/ui/data'],
                           'runtimeSha256': sha('/runtime/gxde-host-runtime.json'),
                           'qmldirSha256': sha('/gx/qml/QtQuick/Controls/Gxde/qmldir'),
                           'witnessSha256': sha(__file__), 'locale': 'zh_CN.UTF-8'}
    mapped = set()
    for line in Path('/proc/%s/maps' % ui.main.pid).read_text().splitlines():
        parts = line.split(maxsplit=5)
        if len(parts) == 6 and parts[5].startswith('/') and re.search(r'\.so(?:\.|$)', Path(parts[5]).name):
            mapped.add(parts[5])
    libraries = sorted(mapped)
    record['installed']['loadedLibraries'] = {path: sha(path) for path in libraries}
    require(any(path.startswith('/gx/lib/') for path in libraries) and
            any(path.startswith('/gx/qml/QtQuick/Controls/Gxde/') for path in libraries), 'configured-kit-not-loaded')
    require(record['installed']['sha256'] == sha(APP), 'not-the-supplied-installed-elf')
    baseline = None

    def observe(label=None):
        state = host.ask()
        record['lastObservation'] = state
        if label:
            record['checkpoints'][label] = state
        persist()
        require(state['failures'] == [], 'native-fixture-failure')
        require(state['session']['id'] == ids['target'] and state['peerSessionId'] == ids['peer'], 'native-session-identity-changed')
        require(state['neighborWindow'] == 96000 and state['peerWindow'] == LIMIT and state['outputCap'] == OUTPUT,
                'unrelated-route-or-output-cap-changed')
        require(state['peerUserWindow'] == LIMIT and state['neighborUserWindow'] == 96000 and
                state['peerBaseWindow'] is state['neighborBaseWindow'] is None, 'wrong-peer-or-neighbor-value-source')
        if baseline is not None:
            require(state['outsideTargetSha256'] == baseline['outsideTargetSha256'] and
                    state['peerSession'] == baseline['peerSession'] and state['targetFieldPath'] == baseline['targetFieldPath'],
                    'outside-target-profile-or-peer-session-changed')
        return state

    def no_request(before, after):
        require(after['receipts'] == before['receipts'] and
                all(after['session'][k] == before['session'][k] for k in NATIVE), 'settings-or-navigation-dispatched-inference')

    def quiet(before, label):
        time.sleep(.2)
        after = observe(label)
        require(all(after[key] == before[key] for key in PROFILE), 'inert-interaction-mutated-profile')
        no_request(before, after)
        record['checks'].append({'stage': label, 'newWrites': 0, 'newModelRequests': 0})
        persist()
        return after

    def mutation(before, op):
        def changed():
            state = observe()
            return state if len(state['writes']) > len(before['writes']) else None
        after = ui.wait('one official scalar ' + op, changed, timeout=9)
        delta = after['writes'][len(before['writes']):]
        require(len(delta) == 1, 'save-or-clear-issued-more-than-one-write')
        write = delta[0]
        require(write['path'] == baseline['targetFieldPath'] and write['op'] == op and
                write['expectedRevision'] == before['revision'] and write['status'] == 200 and write['ok'] is True,
                'wrong-scalar-mutation-or-revision')
        require((write.get('value') == CONTEXT if op == 'set' else 'value' not in write), 'wrong-mutation-value')
        value = CONTEXT if op == 'set' else None
        require(after['revision'] == before['revision'] + 1 and after['configured'] == after['userWindow'] == value
                and after['baseWindow'] is None, 'official-profile-readback-mismatch')
        present = op == 'set'
        require(after['sources']['value']['present'] is present and after['sources']['user']['present'] is present
                and after['sources']['base']['present'] is False, 'official-field-presence-mismatch')
        no_request(before, after)
        record['checkpoints'][op] = after
        persist()
        return after

    def send(suffix, declared):
        tag = 'F079 ' + suffix
        stage('send-' + suffix)
        before = observe()
        draft = find_any(ui, {'消息草稿', 'Message draft'})
        require(not draft.text, 'nonempty-chat-draft')
        physical_click(ui, draft, win.main)
        ui.wait('composer focused', lambda: find_any(ui, {'消息草稿', 'Message draft'}).states & FOCUSED)
        _run('xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', tag)
        record['inputs'].append({'stage': record['stage'], 'type': tag, 'control': draft.name})
        ui.wait('exact outgoing marker', lambda: find_any(ui, {'消息草稿', 'Message draft'}).text == tag)
        quiet(before, 'composed-' + suffix)
        win.click('发送')
        def completed():
            state = observe()
            session = state['session']
            if session['turns'] > before['session']['turns'] and session['end'] not in (None, 'completed'):
                raise AssertionError('native-turn-did-not-complete')
            return state if (session['turns'] == before['session']['turns'] + 1 and session['end'] == 'completed'
                             and session['answer'] == 'Ack ' + tag and len(state['receipts']) == len(before['receipts']) + 1) else None
        state = ui.wait('completed native target request', completed, timeout=22)
        session, receipt = state['session'], state['receipts'][-1]
        require(all(state[key] == before[key] for key in PROFILE), 'chat-send-mutated-settings')
        require(receipt['tag'] == tag and receipt['provider'] == TARGET and receipt['model'] == MODEL and receipt['finished']
                and receipt['outputCap'] == OUTPUT and receipt['requestId'] == session['requestId'], 'native-wire-identity-mismatch')
        require(receipt['usage'] == {'prompt_tokens': 83, 'completion_tokens': 4, 'total_tokens': 87},
                'wrong-synthetic-wire-usage')
        usage = session['usage']
        require(usage['inputTokens'] == 83 and usage['outputTokens'] == 4 and usage['totalTokens'] == 87 and
                not usage.get('cacheReadTokens', 0) and not usage.get('cacheWriteTokens', 0), 'wrong-native-usage-readback')
        require(session['requestId'] and session['requestId'] != before['session']['requestId'] and session['reportedInput'] == 83
                and session['contextWindow'] == (declared if declared is not None else LIMIT), 'wrong-native-input-or-context-budget')
        header = session['header']
        require(header['provider'] == TARGET and header['model'] == MODEL and header['maxTokens'] == OUTPUT
                and session['contextSeq'] > (before['session']['contextSeq'] or 0)
                and session['asOfSeq'] >= max(session['contextSeq'], header['seq']), 'native-header-context-provenance-mismatch')
        require(all(session[key]['provider'] == TARGET and session[key]['model'] == MODEL for key in ('next', 'lastUsed')),
                'wrong-current-or-used-model')
        reply = ui.wait('visible synthetic answer', lambda: next((n for n in ui.nodes() if rendered(n).strip() == 'Ack ' + tag), None))
        win.capture('answer-' + suffix, [reply])
        measured = {'provider': TARGET, 'model': MODEL, 'reportedTokens': session['reportedInput'],
                    'declaredWindow': declared, 'requestWindow': session['contextWindow'],
                    'requestId': session['requestId'], 'contextSeq': session['contextSeq'], 'headerSeq': header['seq']}
        sample = win.capacity('context-' + suffix, measured)
        if declared is not None:
            require(any('（模型配置）' in label for label in sample['labels']), 'override-denominator-not-from-configuration')
        record['readbacks'].append(sample)
        record['turns'].append({'tag': tag, 'session': session, 'receipt': receipt, 'visibleDenominator': declared})
        record['checkpoints'][suffix] = state
        persist()
        return state

    try:
        stage('initial-target')
        baseline = observe('initial')
        require(baseline['configured'] is baseline['userWindow'] is baseline['baseWindow'] is None and
                all(baseline['sources'][layer]['present'] is False for layer in ('value', 'user', 'base')) and
                baseline['writes'] == [] and baseline['receipts'] == [] and baseline['session']['turns'] == 0,
                'target-not-initially-unconfigured-or-fixture-already-dispatched')
        path = baseline['targetFieldPath']
        require(path == ['providers', TARGET, 'models', '1', 'contextWindow'],
                'fixture-did-not-bind-an-exact-target-row')
        win.sidebar(titles['target'])
        before = send('before', None)

        stage('official-settings-from-peer-session')
        win.sidebar(titles['peer'])
        win.open_settings()
        win.choose(TARGET, MODEL, capture_list=True)
        win.settings('initial-unknown', TARGET, MODEL, None, False)
        require(not win.reach(SAVE).enabled and not win.reach(CLEAR).enabled, 'absent-override-offers-save-or-clear')
        win.click(SAVE, disabled=True)
        quiet(before, 'initial-empty-save')

        for name, text in (('zero', '0'), ('negative', '-1'), ('fraction', '1.5'), ('junk', 'not-a-number'),
                           ('exponent', '1e6'), ('unsafe-integer', '9007199254740992'),
                           ('overflow', '1844674407370955161600000000')):
            stage('invalid-' + name)
            before = observe()
            win.edit(text)
            quiet(before, 'typed-' + name)
            require(win.reach(SAVE).enabled, 'invalid-nonempty-input-has-no-feedback-path')
            win.click(SAVE)
            feedback = win.invalid_feedback()
            require(win.node(FIELD).text == text, 'invalid-save-discarded-or-coerced-draft')
            win.settings('invalid-' + name, TARGET, MODEL, None, False, draft=text)
            win.capture('feedback-' + name, [win.reach(FIELD), *feedback])
            quiet(before, 'rejected-' + name)

        stage('set-target-context')
        before = observe()
        win.edit(str(CONTEXT))
        quiet(before, 'valid-draft-before-save')
        win.click(SAVE)
        saved = mutation(before, 'set')
        win.settings('saved-88000', TARGET, MODEL, CONTEXT, True)

        stage('empty-is-not-clear')
        win.edit('')
        require(not win.reach(SAVE).enabled and win.reach(CLEAR).enabled, 'empty-input-is-not-separate-from-clear')
        win.click(SAVE, disabled=True)
        win.settings('empty-preserves-override', TARGET, MODEL, CONTEXT, True, draft='')
        quiet(saved, 'empty-preserves-profile')
        win.click(RELOAD)
        win.settings('reread-88000', TARGET, MODEL, CONTEXT, True)
        quiet(saved, 'reread-preserves-profile')

        stage('scope-readbacks')
        for provider, model, value in ((TARGET, NEIGHBOR, 96000), (PEER, MODEL, LIMIT)):
            win.choose(provider, model)
            # Both are explicit fixture-owned user rows, not the target's denominator.
            win.settings('scope-' + provider + '-' + model, provider, model, value, True)
            quiet(saved, 'scope-read-' + provider + '-' + model)
        win.close_dialog()
        win.open_settings()
        win.choose(TARGET, MODEL)
        win.settings('reopened-88000', TARGET, MODEL, CONTEXT, True)
        quiet(saved, 'reopen-preserves-target')
        win.close_dialog()
        win.sidebar(titles['target'])
        send('overridden', CONTEXT)

        stage('clear-target-context')
        win.open_settings()
        win.choose(TARGET, MODEL)
        win.settings('before-clear-88000', TARGET, MODEL, CONTEXT, True)
        before = observe()
        win.click(CLEAR)
        cleared = mutation(before, 'unset')
        win.settings('cleared-unknown', TARGET, MODEL, None, False)
        require(not win.reach(SAVE).enabled and not win.reach(CLEAR).enabled, 'cleared-override-remains-editable-as-present')
        win.click(RELOAD)
        win.settings('reread-cleared-unknown', TARGET, MODEL, None, False)
        quiet(cleared, 'reread-after-unset')
        win.close_dialog()
        win.open_settings()
        win.choose(PEER, MODEL)
        win.settings('peer-after-clear', PEER, MODEL, LIMIT, True)
        win.choose(TARGET, MODEL)
        win.settings('reopened-cleared-unknown', TARGET, MODEL, None, False)
        quiet(cleared, 'reopen-after-unset')
        win.close_dialog()
        win.sidebar(titles['target'])
        final = send('cleared', None)
        require([w['op'] for w in final['writes']] == ['set', 'unset'] and final['revision'] == baseline['revision'] + 2
                and [r['tag'] for r in final['receipts']] == ['F079 before', 'F079 overridden', 'F079 cleared']
                and final['configured'] is final['userWindow'] is final['baseWindow'] is None
                and all(final['sources'][layer]['present'] is False for layer in ('value', 'user', 'base')),
                'final-two-write-three-request-contract')
        record['final'] = final
        stage('orderly-shutdown')
        win.key('alt+F4')
        record['qtExit'] = ui.main.wait(timeout=8)
        host.finish()
        require(record['qtExit'] == record['hostExit'] == 0, 'unclean-process-exit')
        stage('complete')
    except Exception:
        # Retain only synthetic route/settings/header nodes and the host's safe
        # observation contract. Never dump a tree, process environment, or profile.
        if host.child.poll() is None:
            try:
                record['failureObservation'] = host.ask()
            except Exception as error:
                record['failureObservationError'] = type(error).__name__
        if ui.main.poll() is None:
            try:
                names = {SELECTOR, OPTION, FIELD, SAVE, CLEAR, RELOAD}
                prefixes = (CURRENT, OVERRIDE, INHERITED, UNKNOWN, '宿主输出上限：', *PREFIXES)
                nodes = [n for n in ui.nodes() if inside(n, area(win.xid)) and
                         (n.name in names or rendered(n).startswith(prefixes))]
                if nodes and active_owned(ui, win.xid):
                    win.capture('first-blocker', nodes)
            except Exception as error:
                record['failureCaptureError'] = type(error).__name__
        persist()
        raise


def deadline(_signum, _frame):
    raise TimeoutError('private-context-journey-deadline')


if __name__ == '__main__':
    os.umask(0o077)
    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(220)
    try:
        with ExitStack() as scope:
            exercise(scope)
        record['passed'] = True
    except Exception as error:
        reason = str(error) if isinstance(error, AssertionError) else None
        record['error'] = {'name': type(error).__name__, 'reason': reason if reason and not UNSAFE.search(reason) else None,
                           'frames': [f'{Path(frame.filename).name}:{frame.lineno}' for frame in traceback.extract_tb(error.__traceback__)]}
    finally:
        signal.alarm(0)
        persist()
    print(json.dumps({'passed': record['passed'], 'stage': record['stage'], 'result': 'result.json'}), flush=True)
    sys.exit(0 if record['passed'] else 1)
