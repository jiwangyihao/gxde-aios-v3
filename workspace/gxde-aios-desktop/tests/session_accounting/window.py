#!/usr/bin/env python3
"""Observe installed --chat accounting through private X11 input and native receipts."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import traceback
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _Desktop, _run
from balance_observation import (
    _ACCESSIBLE, _PROPERTIES, _ancestry_current, _scan, _window_current,
    capture_window_baseline, find_opened_window,
)
from panel_reading.window import (
    _panel_pixels, action_names, active_owned, bounds, find_any, owned_windows, physical_click,
)

APP, OUT = Path('/app/desktop'), Path('/receipts')
FOCUSED, ENABLED, SELECTED, SENSITIVE = (1 << n for n in (12, 8, 23, 24))
CAPACITY = 262144
TOKEN_KEYS = ('inputTokens', 'outputTokens', 'totalTokens', 'cacheReadTokens', 'cacheWriteTokens', 'reasoningTokens')
TAGS = {'F088 A one': (120, 16), 'F088 A two': (240, 24),
        'F088 B missing': None, 'F088 B zero': (0, 0), 'F088 B unpriced': (32, 4)}
FEE_LABELS = (
    '费用记录（估价不等于账单）',
    '最近一次上游实报费用：未报告', '会话上游实报合计：未报告',
    '费用估价：不可用（未记录完整用量或适用费率）',
)
WALLET_LABELS = (
    '主机上登录的 DeepSeek 账号 · 钱包余额',
    '点击“查询登录账号余额”后，将使用主机上已有的 DeepSeek 登录授权查询。该账号可能与当前模型使用的账号不同；钱包余额不是请求或会话费用。',
    '查询登录账号余额', '尚未查询余额。点击“查询登录账号余额”后才会查询。',
    '当前模型账号的余额或 API Key 额度不在此处显示，请向相应服务商查询。',
)
MISSING_NOTE = '用量缺失，或主机无法区分缺报和零时，显示“未报告”，不按零计算。'
UNSAFE = re.compile(r'https?://|\bBearer\s+\S+|(?:authorization|api[-_ ]?key|token)\s*[:=]|launchUrl|/(?:root|home)/', re.I)
record = {'passed': False, 'stage': 'isolation', 'inputs': [], 'turns': [], 'reads': [], 'screenshots': [], 'selections': []}


def require(value, code):
    if not value:
        raise AssertionError(code)


def persist():
    temporary = OUT / 'result.tmp'
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(OUT / 'result.json')


def stage(label):
    record['stage'] = label
    persist()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def safe_text(text, secrets):
    return len(text) <= 8192 and not UNSAFE.search(text) and not any(secret in text for secret in secrets)


def safe_value(value, secrets):
    if isinstance(value, str):
        return safe_text(value, secrets)
    if isinstance(value, dict):
        return all(safe_text(key, secrets) and safe_value(item, secrets) for key, item in value.items())
    if isinstance(value, list):
        return all(safe_value(item, secrets) for item in value)
    return value is None or type(value) in (bool, int, float)


def native_text(access, ref, node):
    if 'Text' not in node.interfaces:
        return ''
    count = int(access._call(*ref, _PROPERTIES, 'Get', 'org.a11y.atspi.Text', 'CharacterCount'))
    require(0 <= count <= 8192, 'bounded-accessible-text')
    return str(access._call(*ref, 'org.a11y.atspi.Text', 'GetText', access.dbus.Int32(0), access.dbus.Int32(count)))


def same_session(left, right):
    # Observe positions advance even when the native events/projections do not.
    return (left.keys() == right.keys()
            and all(left[key] == right[key] for key in left if key != 'provenance')
            and left['provenance'].keys() == right['provenance'].keys()
            and all(left['provenance'][key] == right['provenance'][key]
                    for key in left['provenance'] if key != 'readPosition'))


def same_state(left, right):
    # Socket/follow observations are transport telemetry, not accounting mutations.
    return (left.keys() == right.keys()
            and all(left[key] == right[key] for key in left if key not in ('sessions', 'readPosition', 'connections'))
            and left['sessions'].keys() == right['sessions'].keys()
            and all(same_session(left['sessions'][key], right['sessions'][key]) for key in left['sessions']))


def native_binding(state, key):
    session = state['sessions'][key]
    source = session['provenance']
    require(type(session['seq']) is int and session['seq'] > 0, 'missing-native-assistant-event-sequence')
    require(all(type(source[name]) is int for name in
                ('asOfSeq', 'eventCursor', 'projectionBeforeSeq', 'projectionAfterSeq', 'readPosition'))
            and source['asOfSeq'] == source['eventCursor'] == source['projectionBeforeSeq'] == source['projectionAfterSeq']
            and source['asOfSeq'] >= session['seq'] and source['readPosition'] == state['readPosition'],
            'unbound-native-projection-event-cut')
    return {'sessionId': session['sessionId'], 'assistantSeq': session['seq'],
            **{name: source[name] for name in
               ('asOfSeq', 'eventCursor', 'projectionBeforeSeq', 'projectionAfterSeq', 'readPosition')}}


class Controller:
    def __init__(self, stack):
        self.read_position = 0
        env = dict(os.environ, HOME='/work/host', USERPROFILE='/work/host', M9_TEST_HOME='/work/host')
        for name in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
            env.pop(name, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs'))],
                              cwd='/work/host', env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                              stderr=sp.DEVNULL, bufsize=0)
        stack.callback(self.cleanup)
        ready = self.receive(48)
        require(ready.get('ready') is True, 'installed-host-not-ready')
        self.launch_url = ready.pop('launchUrl')
        url = urlsplit(self.launch_url)
        require(url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
                and not url.username and not url.password, 'wrong-private-host-origin')
        self.secrets = [self.launch_url] + [value for values in parse_qs(url.query).values()
                                          for value in values if len(value) >= 8]
        self.ready = {key: ready[key] for key in ('ids', 'titles', 'provider', 'model', 'capacity')}
        require(safe_value(self.ready, self.secrets), 'unsafe-host-ready-fields')
        require(set(self.ready['ids']) == {'A', 'B'} and len(set(self.ready['ids'].values())) == 2
                and self.ready['titles'] == {'A': 'Accounting A', 'B': 'Accounting B'}
                and self.ready['capacity'] == CAPACITY, 'wrong-accounting-fixture')

    def receive(self, timeout):
        value = json.loads(seat.bounded_line(self.child.stdout.fileno(), timeout, 131072))
        require(isinstance(value, dict) and not value.get('error'), 'managed-host-error')
        return value

    def ask(self, command='observe'):
        require(command in ('observe', 'quit') and self.child.poll() is None, 'host-command-unavailable')
        self.child.stdin.write((command + '\n').encode('ascii'))
        self.child.stdin.flush()
        value = self.receive(15)
        if command == 'quit':
            require(value == {'stopping': True}, 'host-stop-not-accepted')
            return value
        # Preserve the official read cut and safe module provenance, never a full event log.
        result = {key: value[key] for key in ('sessions', 'receipts', 'prompts', 'walletQueries',
                                              'balancePanelQueries', 'loginWalletQueries', 'failure',
                                              'readPosition', 'provenance')}
        if 'connections' in value:
            result['connections'] = value['connections']
        require(safe_value(result, self.secrets), 'unsafe-host-observation')
        record['lastNative'] = result
        require(type(result['readPosition']) is int and result['readPosition'] > self.read_position
                and all(session['provenance']['readPosition'] == result['readPosition']
                        for session in result['sessions'].values()), 'nonmonotonic-native-read-position')
        self.read_position = result['readPosition']
        require(result['failure'] is None, 'native-host-failure')
        require(all(type(result[key]) is int and result[key] == 0
                    for key in ('walletQueries', 'balancePanelQueries', 'loginWalletQueries')),
                'passive-read-triggered-wallet-query')
        return result

    def cleanup(self):
        before = self.child.poll()
        seat.stop(self.child)
        record['hostCleanup'] = {'exitBeforeCleanup': before, 'exitAfterCleanup': self.child.returncode,
                                 'terminationRequested': before is None}
        self.child.stdin.close()
        self.child.stdout.close()


class Window:
    def __init__(self, ui, xid, ctl):
        self.ui, self.xid, self.ctl = ui, xid, ctl
        self.ref = None

    def key(self, key):
        require(active_owned(self.ui, self.xid), 'main-key-owner')
        self.ui.key(key)
        record['inputs'].append({'key': key, 'surface': 'chat'})

    def click(self, name):
        node = find_any(self.ui, {name}, action=True)
        physical_click(self.ui, node, self.xid)
        record['inputs'].append({'click': node.name, 'rect': node.rect, 'surface': 'chat'})

    def selection(self, key):
        access = self.ui.accessibility
        title, session_id = self.ctl.ready['titles'][key], self.ctl.ready['ids'][key]
        row_names = {'打开会话：' + value: name for name, value in self.ctl.ready['titles'].items()}

        def observe():
            require(_run('xdotool', 'getwindowpid', self.xid) == str(self.ui.main.pid)
                    and self.xid in owned_windows(self.ui) and active_owned(self.ui, self.xid),
                    'selected-session-window-owner')
            tree = _scan(access, self.ui.main.pid, self.ref)
            rows, headers, context_headers, selected_count = [], [], [], 0
            for ref, node in tree.nodes.items():
                if not node.visible:
                    continue
                require(_ancestry_current(access, tree, ref), 'selected-session-ancestry')
                name = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                if name.startswith('打开会话：'):
                    selected_count += bool(node.states & SELECTED)
                if name not in row_names and not name.startswith(('当前会话：', '上下文用量：')):
                    continue
                text = native_text(access, ref, node)
                require(safe_text(name, self.ctl.secrets) and safe_text(text, self.ctl.secrets), 'unsafe-session-label')
                item = {'name': name, 'text': text, 'role': node.role, 'rect': node.rect, 'states': node.states,
                        'visible': node.visible}
                if name in row_names:
                    description = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
                    require(len(description) <= 8192, 'unbounded-session-description')
                    # Retain the original exact ID component, not the private cwd/time components.
                    ids = [part for part in description.split(' · ') if part in self.ctl.ready['ids'].values()]
                    item.update({'descriptionSessionIds': ids, 'selected': bool(node.states & SELECTED),
                                 'identitySource': 'Accessible.Description split by " · "; exact native sessionId',
                                 'selectedStateBit': 23})
                    rows.append((ref, item))
                elif name.startswith('当前会话：'):
                    headers.append((ref, item))
                else:
                    context_headers.append(item)
            window_title = _run('xdotool', 'getwindowname', self.xid)
            require(len(window_title) <= 512 and safe_text(window_title, self.ctl.secrets), 'unsafe-main-window-title')
            evidence = {'expectedSessionId': session_id, 'owner': {'pid': self.ui.main.pid, 'xid': self.xid},
                        'windowTitle': window_title, 'rows': [item for _, item in rows],
                        'headers': [item for _, item in headers], 'contextHeaders': context_headers,
                        'selectedRowCount': selected_count}
            record['latestSelection'] = evidence
            persist()
            require(len(rows) <= 2 and len(headers) <= 1 and len(context_headers) <= 1, 'ambiguous-selected-session-view')
            target = [(ref, item) for ref, item in rows if item['name'] == '打开会话：' + title]
            require(len(target) <= 1, 'ambiguous-owned-conversation')
            if not target or not headers or not context_headers:
                return None
            ref, row = target[0]
            require(row['descriptionSessionIds'] == [session_id], 'selected-row-native-id-mismatch')
            if not row['selected'] or selected_count != 1 or headers[0][1]['name'] != '当前会话：' + title:
                return None
            main_ref = self.ref
            if main_ref is None:
                main_ref = ref
                while tree.nodes[main_ref].parent not in (None, tree.root):
                    main_ref = tree.nodes[main_ref].parent
            window = tree.nodes[main_ref]
            require(window.visible and tree.in_dialog(headers[0][0], main_ref)
                    and seat.inside(row['rect'], bounds(window.rect))
                    and seat.inside(headers[0][1]['rect'], bounds(window.rect)), 'selected-row-and-header-not-in-main-view')
            self.ref = main_ref
            evidence.update({'row': row, 'sessionId': row['descriptionSessionIds'][0], 'header': headers[0][1],
                             'contextHeader': context_headers[0],
                             'window': {'role': window.role, 'rect': window.rect, 'states': window.states}})
            return evidence

        return self.ui.wait('original visible selected session row and header', observe)

    def sidebar(self, key):
        title = self.ctl.ready['titles'][key]
        name = '打开会话：' + title
        def ready():
            nodes = [node for node in self.ui.nodes() if node.visible and node.enabled and 'Action' in node.interfaces]
            rows = [node for node in nodes if node.name == name]
            require(len(rows) <= 1, 'ambiguous-owned-conversation')
            if rows:
                return 'row'
            return 'expand' if any(node.name == '会话列表' for node in nodes) else None
        if self.ui.wait('target conversation row or collapsed sidebar', ready) == 'expand':
            self.click('会话列表')
        self.click(name)
        record['selections'].append(self.selection(key))
        persist()

    def context(self, expected_header, proof):
        header = find_any(self.ui, {expected_header}, action=True)
        baseline = capture_window_baseline(self.ui.accessibility, self.ui.main.pid)
        require(baseline is not None, 'accounting-window-baseline')
        previous = owned_windows(self.ui)
        physical_click(self.ui, header, self.xid)
        record['inputs'].append({'click': header.name, 'rect': header.rect, 'surface': 'chat'})
        window = self.ui.wait('new owned accounting dialog', lambda: find_opened_window(
            self.ui.accessibility, self.ui.main.pid, baseline))
        def opened():
            active = _run('xdotool', 'getactivewindow')
            return active if owned_windows(self.ui) - previous == {active} and active_owned(self.ui, active) else None
        xid = self.ui.wait('one new native accounting window', opened)
        return Accounting(self, window, xid, proof)


class Accounting:
    def __init__(self, main, window, xid, proof):
        self.main, self.ui, self.window, self.xid = main, main.ui, window, xid
        self.proof, self.binding = proof, proof['binding']
        self.page = '上下文'
        self.title = _run('xdotool', 'getwindowname', xid)
        require(len(self.title) <= 512 and safe_text(self.title, main.ctl.secrets), 'unsafe-accounting-window-title')

    def owned(self):
        return active_owned(self.ui, self.xid) and _window_current(self.ui.accessibility, self.ui.main.pid, self.window)

    def key(self, key):
        require(self.owned(), 'accounting-key-owner')
        self.ui.key(key)
        record['inputs'].append({'key': key, 'surface': self.page})

    def structure_failure(self, name, expected, observed, observation, code):
        record['mismatch'] = {'phase': self.proof['phase'], 'page': self.page, 'field': name,
                              'scope': 'native-dialog-structure', 'expected': expected, 'observed': observed,
                              'owner': observation['owner'], 'binding': observation['binding'],
                              'dialog': observation['dialog'], 'observation': observation}
        persist()
        raise AssertionError(code)

    def sample(self):
        access = self.ui.accessibility
        require(self.owned(), 'accounting-observation-owner')
        tree = _scan(access, self.ui.main.pid, self.window.ref)
        names, texts = {}, {}
        for ref, node in tree.nodes.items():
            require(_ancestry_current(access, tree, ref), 'accounting-label-ancestry')
            names[ref] = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
            text = native_text(access, ref, node)
            texts[ref] = text
            require(safe_text(names[ref], self.main.ctl.secrets) and safe_text(text, self.main.ctl.secrets),
                    'unsafe-accounting-label')
        root = tree.nodes[tree.root]
        window_bounds = root.rect
        dialog = {'name': names[tree.root], 'text': texts[tree.root], 'title': self.title,
                  'role': root.role, 'rect': window_bounds, 'states': root.states}
        title_contract = {'accessibleName': '费用与余额', 'windowTitles': [
            '费用与余额', '费用与余额 — ' + self.proof['selectionBefore']['windowTitle']]}
        expected = self.proof['expectedFields'][self.page]
        controls = ('用量与上下文', '收起用量与上下文')
        allowed, eligible = [], 0
        for ref, node in tree.nodes.items():
            value = texts[ref] or names[ref]
            if (names[ref] != self.page and names[ref] not in controls
                    and not any(value.startswith(item['prefixes']) for item in expected)):
                continue
            eligible += 1
            if len(allowed) < 64:
                allowed.append(self.public({'name': names[ref], 'text': texts[ref], 'value': value, 'node': node,
                                            'visible': bool(node.visible and seat.inside(node.rect, bounds(window_bounds)))}))
        named = [row for row in allowed if row['name'] == self.page]
        details = [row for row in allowed if row['name'] in controls]
        viewport_expected = {'name': self.page, 'roles': ['panel', 'scroll pane'], 'visible': True}
        observation = {'phase': self.proof['phase'], 'page': self.page, 'binding': self.binding,
                       'owner': {'pid': self.ui.main.pid, 'xid': self.xid}, 'dialog': dialog,
                       'visibilityScope': 'AT-SPI state and dialog bounds only; viewport not yet validated',
                       'eligibleLabelCount': eligible, 'labelLimit': 64, 'detailsControls': details,
                       'structure': [
                           {'field': 'dialog.title', 'expected': title_contract, 'observed': [dialog]},
                           {'field': 'dialog.viewport', 'expected': viewport_expected, 'observed': named},
                       ],
                       'labels': [{'field': item['field'], 'scope': item['scope'], 'expected': item['expected'],
                                   'observed': [row for row in allowed if row['value'].startswith(item['prefixes'])]}
                                  for item in expected]}
        if self.page == '上下文':
            observation['structure'].append({'field': 'context.detailsControl', 'expected': list(controls), 'observed': details})
        observations = self.proof['dialogObservations'].setdefault(self.page, {'first': observation})
        observations['latest'] = observation
        record['latestView'] = observation
        # Keep the first/current allowlisted observation even if role discovery cannot
        # find a viewport, or the details control is missing before any page is read.
        persist()
        if eligible > 64:
            self.structure_failure('dialog.allowlistedFields', {'maximum': 64}, {'count': eligible}, observation,
                                   'bounded-accounting-dialog-observation')
        if dialog['name'] != title_contract['accessibleName'] or dialog['title'] not in title_contract['windowTitles']:
            self.structure_failure('dialog.title', title_contract, [dialog], observation, 'wrong-accounting-dialog-title')
        candidates = [(ref, node) for ref, node in tree.nodes.items()
                      if names[ref] == self.page and node.role in ('panel', 'scroll pane') and node.visible]
        if len(candidates) > 1:
            self.structure_failure('dialog.viewport', viewport_expected, named, observation, 'ambiguous-accounting-viewport')
        if not candidates:
            return None
        viewport_ref, viewport_node = candidates[0]
        viewport = viewport_node.rect
        if not (seat.inside(viewport, bounds(window_bounds)) and viewport[2] > 100 and viewport[3] > 100):
            self.structure_failure('dialog.viewport', viewport_expected, named, observation, 'real-accounting-viewport-bounds')
        rows = []
        for ref, node in tree.nodes.items():
            if ref == viewport_ref or not tree.in_dialog(ref, viewport_ref):
                continue
            visible = node.visible and seat.inside(node.rect, bounds(viewport))
            ancestor = node.parent
            while ancestor != viewport_ref:
                parent = tree.nodes[ancestor]
                if parent.role == 'scroll pane':
                    visible = visible and parent.visible and seat.inside(node.rect, bounds(parent.rect))
                ancestor = parent.parent
            rows.append({'ref': ref, 'node': node, 'value': texts[ref] or names[ref],
                         'name': names[ref], 'text': texts[ref], 'visible': bool(visible)})
        require(self.owned(), 'accounting-observation-still-owned')
        return {'tree': tree, 'names': names, 'rows': rows, 'viewportRef': viewport_ref,
                'viewport': {'name': names[viewport_ref], 'role': viewport_node.role, 'rect': viewport,
                             'states': viewport_node.states},
                'dialog': dialog, 'bounds': window_bounds, 'observation': observation}

    def current(self):
        return self.ui.wait('real ' + self.page + ' viewport', self.sample)

    def click(self, name, role=None):
        def locate():
            sample = self.current()
            matches = []
            for ref, node in sample['tree'].nodes.items():
                if (sample['names'][ref] != name or role is not None and node.role != role
                        or not node.visible or not seat.inside(node.rect, bounds(sample['bounds']))
                        or not node.states & ENABLED or not node.states & SENSITIVE):
                    continue
                if any(action in ('press', 'click', 'toggle', 'activate')
                       for action in action_names(self.ui.accessibility, ref, node)):
                    matches.append((sample, ref, node))
            require(len(matches) <= 1, 'ambiguous-accounting-action')
            return matches[0] if matches else None
        sample, ref, node = self.ui.wait('real accounting action ' + name, locate)
        require(self.owned() and _ancestry_current(self.ui.accessibility, sample['tree'], ref), 'accounting-action-ancestry')
        x, y, width, height = node.rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
        record['inputs'].append({'click': sample['names'][ref], 'role': node.role, 'rect': node.rect, 'surface': self.page})

    def focus_viewport(self):
        for _ in range(32):
            sample = self.current()
            if sample['tree'].nodes[sample['viewportRef']].states & FOCUSED:
                return
            self.key('Tab')
        raise AssertionError('physical-accounting-viewport-focus')

    def select(self, page):
        pages = ('会话费用', '账号余额', '上下文')
        for _ in range(32):
            sample = self.current()
            focused = [node for ref, node in sample['tree'].nodes.items()
                       if sample['names'][ref] == self.page and node.visible and node.states & FOCUSED
                       and not sample['tree'].in_dialog(ref, sample['viewportRef'])]
            require(len(focused) <= 1, 'ambiguous-accounting-tab-focus')
            if focused:
                record['inputs'].append({'focusedTab': self.page, 'role': focused[0].role, 'rect': focused[0].rect})
                break
            self.key('shift+Tab')
        else:
            raise AssertionError('selected-accounting-tab-not-focused')
        step = (pages.index(page) - pages.index(self.page)) % len(pages)
        if step:
            self.key('Right' if step == 1 else 'Left')
        self.page = page
        self.current()
        self.focus_viewport()
        self.key('Home')

    def capture(self, sample, filename):
        require(self.owned(), 'capture-owned-accounting-window')
        viewport = sample['viewport']['rect']
        require(seat.inside(viewport, (0, 0, *self.ui.screen)), 'capture-inside-private-screen')
        shot, relative = _panel_pixels(self.xid, viewport, sample['bounds'])
        with shot:
            require(self.owned(), 'capture-still-owned-accounting-window')
            shot.save(OUT / filename)
        record['screenshots'].append({'path': filename, 'page': self.page, 'viewport': sample['viewport'],
                                      'dialog': sample['dialog'], 'owner': {'pid': self.ui.main.pid, 'xid': self.xid},
                                      'binding': self.binding, 'mainXid': self.main.xid, 'windowRelativeRect': relative,
                                      'method': 'XGetImage of owned dialog XID; actual AT-SPI viewport only'})

    def labels(self, expected, phase, capture=False):
        before = self.main.ctl.ask()
        self.binding = native_binding(before, self.proof['key'])
        page = {'phase': phase, 'page': self.page, 'binding': self.binding, 'expectedFields': expected,
                'selection': self.proof['selectionBefore'],
                'selectionSource': 'original visible main list before opening this continuously owned modal',
                'samples': [], 'fields': {}}
        self.proof['pages'].append(page)
        persist()
        require(same_state(before, self.proof['before']), 'native-state-changed-before-page-read')
        require(page['selection']['sessionId'] == self.binding['sessionId'], 'page-selected-native-session-mismatch')
        pending = {field['field'] for field in expected}
        for step in range(28):
            sample = self.current()
            readable = [row for row in sample['rows'] if row['visible']]
            matches = {field['field']: [row for row in readable if row['value'].startswith(field['prefixes'])]
                       for field in expected}
            entry = {'viewport': sample['viewport'], 'dialog': sample['dialog'], 'bounds': sample['bounds'],
                     'owner': {'pid': self.ui.main.pid, 'xid': self.xid}, 'binding': self.binding,
                     'labels': [{'field': field['field'], 'scope': field['scope'], 'expected': field['expected'],
                                 'observed': [self.public(row) for row in matches[field['field']]]}
                                for field in expected if matches[field['field']]]}
            # Persist bounded field evidence BEFORE any equality/duplicate/title assertion.
            # Neither the metadata tree nor unrelated label contents cross this boundary.
            page['samples'].append(entry)
            record['latestView'] = {'phase': phase, 'page': self.page, **entry}
            persist()
            found = set()
            for field in expected:
                rows = matches[field['field']]
                if not rows:
                    continue
                if len(rows) != 1 or rows[0]['value'] != field['expected']:
                    record['mismatch'] = {'phase': phase, 'page': self.page, 'field': field['field'],
                                          'scope': field['scope'], 'source': field['source'],
                                          'expected': field['expected'], 'observed': [self.public(row) for row in rows],
                                          'owner': entry['owner'], 'binding': self.binding,
                                          'dialog': sample['dialog'], 'viewport': sample['viewport']}
                    persist()
                    raise AssertionError('accounting-field-label-mismatch')
                page['fields'][field['field']] = self.public(rows[0])
                found.add(field['field'])
            if capture and pending.intersection(found):
                filename = phase + '-' + str(step + 1) + '.png'
                self.capture(sample, filename)
                entry['screenshot'] = filename
            pending.difference_update(found)
            if not pending:
                after = self.main.ctl.ask()
                page['afterBinding'] = native_binding(after, self.proof['key'])
                persist()
                require(same_state(after, before), 'page-read-mutated-native-state')
                page['readOnly'] = True
                persist()
                return page
            # Only physical scrolling can turn an offscreen field into evidence.
            target = next((row for row in sample['rows'] if any(field['field'] in pending
                           and row['value'].startswith(field['prefixes']) for field in expected)), None)
            area = sample['viewport']['rect']
            if target:
                ancestor = target['node'].parent
                while ancestor != sample['viewportRef']:
                    node = sample['tree'].nodes[ancestor]
                    if node.role == 'scroll pane' and node.visible and seat.inside(node.rect, bounds(area)):
                        area = node.rect
                        break
                    ancestor = node.parent
            down = not target or target['node'].rect[1] + target['node'].rect[3] > area[1] + area[3]
            if area == sample['viewport']['rect']:
                self.focus_viewport()
                self.key('Page_Down' if down else 'Page_Up')
            else:
                require(self.owned(), 'accounting-wheel-owner')
                x, y, width, height = area
                _run('xdotool', 'mousemove', x + width // 2, y + height // 2,
                     'click', '--repeat', 2, '--delay', 40, 5 if down else 4)
                record['inputs'].append({'wheel': 'down' if down else 'up', 'rect': area, 'surface': self.page})
            time.sleep(.08)
        record['mismatch'] = {'phase': phase, 'page': self.page, 'binding': self.binding,
                              'owner': {'pid': self.ui.main.pid, 'xid': self.xid},
                              'expectedFieldsNotVisible': [field for field in expected if field['field'] in pending],
                              'lastObservation': record['latestView']}
        persist()
        raise AssertionError('expected-visible-accounting-fields-not-reached')

    def public(self, row):
        return {'name': row['name'], 'text': row['text'], 'value': row['value'], 'role': row['node'].role,
                'rect': row['node'].rect, 'states': row['node'].states, 'visible': row['visible'],
                'owner': {'pid': self.ui.main.pid, 'xid': self.xid}}

    def close(self):
        self.key('Escape')
        self.ui.wait('accounting dialog closed', lambda: not _window_current(self.ui.accessibility, self.ui.main.pid, self.window))
        self.ui.wait('main window regains keyboard', lambda: active_owned(self.ui, self.main.xid))


def tokens(value):
    return str(value) + ' 个 token' if type(value) is int and value >= 0 else '未报告'


def disjoint(values, input_key):
    return '非缓存输入 %s · 缓存读 %s · 缓存写 %s · 输出 %s' % tuple(
        tokens(values.get(key)) for key in (input_key, 'cacheReadTokens', 'cacheWriteTokens', 'outputTokens'))


def field(name, scope, prefixes, expected, source):
    return {'field': name, 'scope': scope, 'prefixes': (prefixes,) if isinstance(prefixes, str) else prefixes,
            'expected': expected, 'source': source}


def measured_usage(usage):
    return any(type(usage.get(name)) is int and 0 < usage[name] <= 9007199254740991 for name in TOKEN_KEYS)


def expected_labels(ctl, session, key):
    native = session['usage'] or {}
    measured = measured_usage(native)
    observed = {name: native[name] for name in TOKEN_KEYS if type(native.get(name)) is int
                and 0 <= native[name] <= 9007199254740991} if measured else {}
    totals = {name: value for name, value in (session['tokenUsage'] or {}).items() if type(value) is int and value > 0}
    # Endpoint metadata cannot make an initialized native zero into a measurement.
    for turn in record['turns']:
        usage = turn['native']['usage'] or {}
        if turn['key'] == key and measured_usage(usage):
            for name in ('cacheReadTokens', 'cacheWriteTokens'):
                if usage.get(name) == 0:
                    totals.setdefault(name, 0)
    reported = sum(observed.get(name, 0) for name in ('inputTokens', 'cacheReadTokens', 'cacheWriteTokens')) if measured else None
    percent = None
    if reported is not None:
        value = 100 * reported / session['contextWindow']
        percent = '低于 0.01%' if 0 < value < .01 else format(value, '.2f').rstrip('0').rstrip('.') + '%'
    capacity = '上下文上限：' + tokens(session['contextWindow']) + '（模型配置）'
    if percent is not None:
        capacity += ' · 上次输入占 ' + percent
    route = ctl.ready['provider'] + ' / ' + ctl.ready['model']
    fields = [
        field('context.route', 'last-provider-request', '上次请求：', '上次请求：' + route, 'native request/context route'),
        field('context.providerInput', 'last-provider-request', '提供方报告的输入：',
              '提供方报告的输入：' + tokens(reported), 'native assistant/message.usage; initialized zeros remain unknown'),
        field('context.capacity', 'configured-model-capacity', '上下文上限：', capacity, 'native request/context.contextWindow'),
    ]
    pressure = session['contextPressure'] or {}
    projected = pressure.get('projectedTokens')
    if measured and pressure.get('pressureTokens') == reported and type(projected) is int and projected >= 0:
        fields.append(field('context.nextInput', 'next-input-estimate', '下次输入预计：',
                            '下次输入预计：' + tokens(projected), 'session/projections.values.contextPressure.projectedTokens'))
    fields.extend([
        field('request.record', 'last-assistant-event', '最近一次用量',
              '最近一次用量 · 记录 #%s · %s' % (session['seq'], route), 'native assistant/message.seq'),
        field('request.tokens', 'last-provider-request', '本次请求：', '本次请求：' + disjoint(observed, 'inputTokens'),
              'native assistant/message.usage'),
        field('request.total', 'last-provider-request', '本次总量：',
              '本次总量：' + tokens(observed.get('totalTokens')) + ' · 其中推理输出：' + tokens(observed.get('reasoningTokens')),
              'native assistant/message.usage'),
        field('session.tokens', 'session-cumulative', '会话累计（服务器统计）：',
              '会话累计（服务器统计）：' + disjoint(totals, 'uncachedInputTokens'), 'session/projections.values.tokenUsage'),
        field('usage.unknownPolicy', 'usage-availability', ('用量缺失，', '部分请求可能未返回用量'), MISSING_NOTE,
              'product explanation of the stock adapter boundary'),
    ])
    breakdown = session['contextBreakdown'] or {}
    if breakdown:
        fields.append(field('context.nextBreakdown', 'next-input-estimate', '下次输入构成估算：',
                            '下次输入构成估算：系统 %s · 工具 %s · 消息 %s' % tuple(
                                tokens(breakdown.get(name)) for name in ('systemTokens', 'toolsTokens', 'messageTokens')),
                            'session/projections.values.contextBreakdown'))
    fees = [field(name, scope, prefix, label, source) for name, scope, prefix, label, source in (
        ('fee.authority', 'host-accounting-authority', '费用记录', FEE_LABELS[0], 'product fee authority'),
        ('request.cost', 'last-provider-request', '最近一次上游实报费用：', FEE_LABELS[1], 'native assistant/message.usage.reportedCost'),
        ('session.cost', 'session-cumulative', '会话上游实报合计', FEE_LABELS[2], 'session/projections.values.sessionStats.reportedTotals'),
        ('fee.estimate', 'tariff-estimate', '费用估价：', FEE_LABELS[3], 'no settled estimate recorded'),
    )]
    wallet = [field(name, 'login-account-wallet', prefixes, label, 'passive native wallet page; no query')
              for name, prefixes, label in (
        ('wallet.authority', '主机上登录的 DeepSeek 账号', WALLET_LABELS[0]),
        ('wallet.explanation', '点击“查询登录账号余额”后，', WALLET_LABELS[1]),
        ('wallet.queryAction', ('查询登录账号余额', '正在读取钱包'), WALLET_LABELS[2]),
        ('wallet.status', ('尚未查询余额。', '正在等待余额查询结果', '请先在主机登录', '余额查询失败', '钱包快照 · 查询时间：'), WALLET_LABELS[3]),
        ('wallet.modelAccountBoundary', '当前模型账号的余额或 API Key 额度', WALLET_LABELS[4]),
    )]
    return '上下文用量：' + (percent or '—'), fields, fees, wallet


def native_turn(ctl, state, key, tag, total_input, total_output):
    session = state['sessions'][key]
    native_binding(state, key)
    require(session['sessionId'] == ctl.ready['ids'][key] and session['lastUser']['tag'] == tag
            and session['end'] == 'completed' and session['answer'] == 'Ack ' + tag,
            'wrong-native-completed-turn')
    require(session['contextWindow'] == CAPACITY, 'capacity-not-from-native-request-context')
    usage = session['usage']
    expected = TAGS[tag] if TAGS[tag] is not None else (0, 0)
    require(isinstance(usage, dict) and all(type(usage.get(name)) is int and usage[name] == value
            for name, value in zip(('inputTokens', 'outputTokens', 'totalTokens'), (*expected, sum(expected)))),
            'wrong-native-assistant-usage')
    aggregate = session['tokenUsage'] or {}
    require(aggregate.get('uncachedInputTokens', 0) == total_input and aggregate.get('outputTokens', 0) == total_output
            and aggregate.get('cacheReadTokens', 0) == aggregate.get('cacheWriteTokens', 0) == 0,
            'wrong-native-session-aggregate')
    require(usage.get('cost') is None and usage.get('currency') is None and session['cost'] is None
            and session['provenance']['nativeUsageHasCost'] is False
            and session['provenance']['nativeUsageHasCurrency'] is False, 'endpoint-money-became-native-cost')
    return session


def send(win, ctl, key, tag, total_input, total_output, *, validate=native_turn, case=None):
    stage('send-' + tag.replace(' ', '-'))
    before = ctl.ask()
    selection = win.selection(key)
    require(selection['sessionId'] == before['sessions'][key]['sessionId'], 'outgoing-prompt-selected-session-mismatch')
    draft = find_any(win.ui, {'消息草稿'}, action=True)
    require(not draft.text, 'existing-draft-would-change-prompt-identity')
    physical_click(win.ui, draft, win.xid)
    record['inputs'].append({'click': draft.name, 'rect': draft.rect, 'surface': 'chat'})
    win.ui.wait('original composer owns keyboard', lambda: find_any(win.ui, {'消息草稿'}).states & FOCUSED)
    sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--', tag], check=True, timeout=5)
    record['inputs'].append({'typed': tag, 'surface': 'chat'})
    win.ui.wait('exact outgoing synthetic draft', lambda: find_any(win.ui, {'消息草稿'}).text == tag)
    win.click('发送')
    def complete():
        state = ctl.ask()
        session = state['sessions'][key]
        if session['turns'] > before['sessions'][key]['turns'] and session['end'] not in (None, 'completed'):
            raise AssertionError('native-turn-ended-without-completion')
        return state if (session['lastUser'] and session['lastUser']['tag'] == tag and session['end'] == 'completed'
                         and session['turns'] == before['sessions'][key]['turns'] + 1) else None
    state = win.ui.wait('completed native turn ' + tag, complete, timeout=26)
    session = validate(ctl, state, key, tag, total_input, total_output)
    require(before['sessions'][key]['seq'] is None or session['seq'] > before['sessions'][key]['seq'],
            'assistant-event-not-from-new-turn')
    receipts, prompts = state['receipts'][len(before['receipts']):], state['prompts'][len(before['prompts']):]
    require(len(receipts) == len(prompts) == 1, 'unexpected-prompt-or-model-request-count')
    receipt, prompt = receipts[0], prompts[0]
    require(receipt['tag'] == prompt['tag'] == tag and receipt['sessionId'] == prompt['sessionId'] == session['sessionId']
            and isinstance(prompt['requestId'], str) and bool(prompt['requestId'])
            and receipt['requestId'] == prompt['requestId'] == session['lastUser']['id'] and prompt['status'] == 200
            and receipt['finished'] is True and receipt['model'] == ctl.ready['model'], 'desktop-request-not-bound-to-native-endpoint')
    comparison = session['provenance']['comparison']
    require(comparison['sourceId'] == comparison['endpointSourceId'] == receipt['sourceId']
            and comparison['requestId'] == prompt['requestId'] and comparison['assistantSeq'] == session['seq']
            and comparison['tag'] == tag, 'native-assistant-response-not-bound-to-endpoint-receipt')
    require(isinstance(receipt['sourceId'], str) and bool(receipt['sourceId'])
            and all(receipt['sourceId'] != row['sourceId'] for row in before['receipts'])
            and all(prompt['requestId'] != row['requestId'] for row in before['prompts']), 'duplicate-request-or-response-source-id')
    require(all(isinstance(receipt[name], str) and re.fullmatch('[0-9a-f]{64}', receipt[name])
                for name in ('requestSha256', 'responseSha256'))
            and all(type(receipt[name]) is int and 0 < receipt[name] <= 1024 * 1024
                    for name in ('requestBytes', 'responseBytes')), 'missing-bounded-actual-wire-receipt')
    if case is None:
        pair = TAGS[tag]
        expected_wire = None if pair is None else {
            'prompt_tokens': pair[0], 'completion_tokens': pair[1], 'total_tokens': sum(pair),
            'prompt_tokens_details': {'cached_tokens': 0, 'cache_write_tokens': 0}}
        if key == 'A':
            cost, currency = (0.12, 'USD') if tag == 'F088 A one' else (0.34, 'EUR')
            expected_wire.update({'cost': cost, 'currency': currency})
        money_scope = 'synthetic-endpoint-only' if key == 'A' else None
    else:
        expected_wire, money_scope = case['usage'], case['moneyScope']
    require(receipt['usage'] == expected_wire and receipt['usageFieldPresent'] is (expected_wire is not None),
            'wrong-explicit-endpoint-usage-object')
    require(receipt['endpointMoneyScope'] == money_scope, 'wrong-endpoint-money-authority')
    peer = 'B' if key == 'A' else 'A'
    require(same_session(state['sessions'][peer], before['sessions'][peer]), 'prompt-mutated-other-session')
    record['turns'].append({'key': key, 'tag': tag, 'selection': selection, 'binding': native_binding(state, key),
                             'rpc': prompt, 'endpoint': receipt, 'native': session,
                             'endpointMoneyAuthority': ('synthetic endpoint only; never native host amount or provider bill'
                                                        if receipt['endpointMoneyScope'] else 'no endpoint monetary fields')})
    persist()
    return state


def read_accounting(win, ctl, key, phase, capture=False, wallet=True, usage=True):
    stage(phase)
    before = ctl.ask()
    session = before['sessions'][key]
    binding = native_binding(before, key)
    header, context_fields, fee_fields, wallet_fields = expected_labels(ctl, session, key)
    proof = {'phase': phase, 'key': key, 'before': before, 'binding': binding, 'expectedHeader': header,
             'expectedFields': {'上下文': context_fields, '会话费用': fee_fields, '账号余额': wallet_fields},
             'dialogObservations': {}, 'pages': [], 'selectionBefore': win.selection(key)}
    record['reads'].append(proof)
    persist()
    selected = proof['selectionBefore']
    require(selected['sessionId'] == binding['sessionId'], 'read-selected-native-session-mismatch')
    if selected['contextHeader']['name'] != header:
        record['mismatch'] = {'phase': phase, 'page': 'chat', 'field': 'context.header',
                              'scope': 'last-provider-request/configured-capacity', 'expected': header,
                              'observed': [selected['contextHeader']], 'owner': selected['owner'], 'binding': binding}
        persist()
        raise AssertionError('accounting-header-label-mismatch')
    dialog = win.context(header, proof)
    if usage:
        sample = dialog.current()
        if any(row['name'] == '用量与上下文' and row['visible'] for row in sample['rows']):
            dialog.click('用量与上下文')
        elif not any(row['name'] == '收起用量与上下文' and row['visible'] for row in sample['rows']):
            dialog.structure_failure('context.detailsControl',
                                     {'names': ['用量与上下文', '收起用量与上下文'], 'visibleWithin': 'accounting viewport'},
                                     sample['observation']['detailsControls'], sample['observation'],
                                     'missing-native-accounting-details-control')
        dialog.focus_viewport()
        dialog.key('Home')
        dialog.labels(context_fields, phase + '-context', capture)
    dialog.select('会话费用')
    dialog.labels(fee_fields, phase + '-fees', capture)
    if wallet:
        dialog.select('账号余额')
        dialog.labels(wallet_fields, phase + '-wallet', capture)
    dialog.close()
    after = ctl.ask()
    proof.update({'after': after, 'afterBinding': native_binding(after, key), 'selectionAfter': win.selection(key)})
    persist()
    require(same_state(after, before), 'label-tab-open-or-session-read-mutated-native-state')
    require(proof['selectionAfter']['sessionId'] == binding['sessionId']
            and proof['selectionAfter']['owner'] == selected['owner']
            and proof['selectionAfter']['contextHeader']['name'] == header, 'accounting-read-lost-original-main-view')
    proof['readOnly'] = True
    persist()
    return after


def compare_unknown(missing, zero, missing_read, zero_read):
    def payload(session):
        return {**{name: session[name] for name in ('usage', 'tokenUsage', 'cost')},
                'presence': {name: session['provenance'][name] for name in (
                    'assistantUsagePresent', 'assistantUsageKeys', 'tokenUsagePresent', 'costPresent',
                    'nativeUsageHasCost', 'nativeUsageHasCurrency')}}

    expected = {'context.providerInput': '提供方报告的输入：未报告',
                'request.tokens': '本次请求：' + disjoint({}, 'inputTokens'),
                'request.total': '本次总量：未报告 · 其中推理输出：未报告',
                'session.tokens': '会话累计（服务器统计）：' + disjoint({}, 'uncachedInputTokens'),
                'request.cost': FEE_LABELS[1], 'session.cost': FEE_LABELS[2]}
    def labels(proof):
        return {name: observed for page in proof['pages'] for name, observed in page['fields'].items() if name in expected}

    endpoints = {turn['tag']: turn['endpoint'] for turn in record['turns'] if turn['key'] == 'B'}
    comparison = {'missingBinding': native_binding(missing, 'B'), 'zeroBinding': native_binding(zero, 'B'),
                  'nativeMissing': payload(missing['sessions']['B']), 'nativeZero': payload(zero['sessions']['B']),
                  'endpointMissing': endpoints['F088 B missing'], 'endpointZero': endpoints['F088 B zero'],
                  'expectedFields': expected, 'visibleMissing': labels(missing_read), 'visibleZero': labels(zero_read),
                  'excludedFromUsageEquality': ['assistant seq', 'turn count', 'last user/request ID', 'readPosition',
                                               'contextPressure/contextBreakdown next-input estimates']}
    record['missingZero'] = comparison
    persist()
    require(comparison['nativeMissing'] == comparison['nativeZero'], 'missing-and-zero-native-accounting-maps-differ')
    require(comparison['endpointMissing']['usage'] is None and comparison['endpointMissing']['usageFieldPresent'] is False
            and comparison['endpointZero']['usageFieldPresent'] is True
            and comparison['endpointZero']['usage'] is not None
            and comparison['endpointMissing']['sourceId'] != comparison['endpointZero']['sourceId']
            and comparison['endpointMissing']['requestId'] != comparison['endpointZero']['requestId']
            and comparison['endpointMissing']['responseSha256'] != comparison['endpointZero']['responseSha256'],
            'missing-and-zero-endpoint-evidence-not-distinct')
    require(missing['sessions']['B']['seq'] < zero['sessions']['B']['seq']
            and comparison['missingBinding']['readPosition'] < comparison['zeroBinding']['readPosition'],
            'missing-and-zero-not-distinct-native-turns')
    require(all(set(comparison[name]) == set(expected)
                and all(comparison[name][key]['value'] == value for key, value in expected.items())
                for name in ('visibleMissing', 'visibleZero')), 'missing-or-zero-not-visibly-unknown')
    comparison.update({'rawNativeAccountingIndistinguishable': True, 'bothVisiblyUnknown': True})
    persist()


def exercise(stack):
    seat.isolated()
    seat.ROOT.mkdir(parents=True, mode=0o700)
    seat.private_display(stack)
    seat.attest_display()
    stage('installed-official-host')
    ctl = Controller(stack)
    record['fixture'] = ctl.ready
    work = Path('/work/ui')
    work.mkdir(mode=0o700)
    data = work / 'data'
    data.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, OUT)
    def close_ui():
        before = ui.main.poll() if ui.main else None
        ui.close()
        record['qtCleanup'] = {'exitBeforeCleanup': before, 'exitAfterCleanup': ui.main.returncode if ui.main else None,
                               'terminationRequested': before is None}
    stack.callback(close_ui)
    env = dict(ui.env, GXDE_DSH_LAUNCH_URL=ctl.launch_url, DSH_HOME=str(ui.home / 'dsh'),
               DSH_AGENTS_HOME=str(ui.home / 'agents'), USERPROFILE=str(ui.home))
    ui.main = sp.Popen([str(APP), '--chat', '--data-dir', str(data)], cwd=work, env=env,
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    del env
    seat.main_window(ui, sp.DEVNULL)
    xid = _run('xdotool', 'getactivewindow')
    width = int(os.environ['F088_WIDTH'])
    if width != 1450:
        _run('xdotool', 'windowsize', '--sync', xid, width, 920)
    win = Window(ui, xid, ctl)
    record['installed'] = {'sha256': sha('/proc/%s/exe' % ui.main.pid), 'args': ['--chat', '--data-dir'],
                           'pid': ui.main.pid, 'xid': xid,
                           'runtime': sha('/runtime/gxde-host-runtime.json'), 'sdk': sha('/kit/share/gxtk7/sdk-manifest.json'),
                           'locale': os.environ['LC_ALL'], 'width': width, 'privateSeat': True}
    require(record['installed']['sha256'] == sha(APP), 'not-the-installed-elf')
    initial = ctl.ask()
    require(not initial['prompts'] and not initial['receipts'] and all(
        session['turns'] == 0 for session in initial['sessions'].values()), 'fixture-not-fresh')
    record['initial'] = initial
    if os.environ.get('GXDE_ACCOUNTING_SCENARIO') == 'reconnect':
        from reconnect import exercise as reconnect
        reconnect(win, ctl, initial, sys.modules[__name__])
        finish(win, ctl)
        return
    win.sidebar('A')
    send(win, ctl, 'A', 'F088 A one', 120, 16)
    read_accounting(win, ctl, 'A', 'A-one', wallet=False, usage=False)
    send(win, ctl, 'A', 'F088 A two', 360, 40)
    a_before = read_accounting(win, ctl, 'A', 'A-two', capture=True)
    a_read = record['reads'][-1]
    win.sidebar('B')
    send(win, ctl, 'B', 'F088 B missing', 0, 0)
    missing = read_accounting(win, ctl, 'B', 'B-missing', capture=True)
    missing_read = record['reads'][-1]
    send(win, ctl, 'B', 'F088 B zero', 0, 0)
    zero = read_accounting(win, ctl, 'B', 'B-zero', capture=True, wallet=False)
    compare_unknown(missing, zero, missing_read, record['reads'][-1])
    send(win, ctl, 'B', 'F088 B unpriced', 32, 4)
    unpriced = read_accounting(win, ctl, 'B', 'B-unpriced', capture=True, wallet=False)
    require(all(same_session(state['sessions']['A'], a_before['sessions']['A']) for state in (missing, zero, unpriced)),
            'A-changed-during-B-turns')
    win.sidebar('A')
    restored = read_accounting(win, ctl, 'A', 'A-return', capture=True, wallet=False)
    returned = record['reads'][-1]
    require(same_session(restored['sessions']['A'], a_before['sessions']['A']), 'A-last-request-or-session-aggregate-not-restored')
    require(returned['selectionBefore']['owner'] == a_read['selectionBefore']['owner']
            and returned['selectionBefore']['sessionId'] == a_read['selectionBefore']['sessionId']
            and returned['selectionBefore']['header']['name'] == a_read['selectionBefore']['header']['name']
            and returned['selectionBefore']['header']['text'] == a_read['selectionBefore']['header']['text']
            and returned['selectionBefore']['windowTitle'] == a_read['selectionBefore']['windowTitle'],
            'A-return-not-in-original-process-and-main-view')
    require(len(restored['prompts']) == len(restored['receipts']) == len(record['turns']) == 5
            and [row['tag'] for row in restored['prompts']] == list(TAGS)
            and [row['tag'] for row in restored['receipts']] == list(TAGS), 'unexpected-explicit-send-sequence')
    request_ids = [row['requestId'] for row in restored['prompts']]
    source_ids = [row['sourceId'] for row in restored['receipts']]
    require(len(set(request_ids)) == len(set(source_ids)) == 5
            and request_ids == [row['requestId'] for row in restored['receipts']], 'nonunique-final-request-or-source-ledger')
    record['requestLedger'] = {'requestCount': 5, 'receiptCount': 5, 'requestIds': request_ids, 'sourceIds': source_ids}
    record['final'] = restored
    record['scope'] = {'nativeHost': 'one installed official web recipe/llm-pi-ai; original events and projections observed only',
                       'endpoint': 'owned synthetic streaming HTTP responses; responseSha256 hashes actual serialized wire',
                       'binding': 'visible selected Accessible.Description sessionId and state bit 23, header, PID/XID; official sequenced cut per page',
                       'usage': 'current provider counters and cumulative native tokenUsage compared as complete field labels',
                       'prediction': 'next-input estimates compared only to native contextPressure/contextBreakdown, never provider usage',
                       'tariff': 'none configured or verified', 'providerBilling': 'not established',
                       'positivePricesAndFX': 'endpoint-only USD/EUR metadata is not native cost or a currency conversion',
                       'wallet': 'passive pane only; loginWalletQueries and balancePanelQueries remain zero',
                       'missingZero': 'different endpoint usage presence/objects normalize to identical native token/cost maps; both visibly unknown',
                       'success': 'requires field evidence and five distinct sends; neither cleanup nor absent usage records count'}
    record['accountingVerified'] = True
    finish(win, ctl)


def finish(win, ctl):
    ui = win.ui
    win.key('alt+F4')
    record['qtExit'] = ui.main.wait(timeout=8)
    ctl.ask('quit')
    ctl.child.stdin.close()
    record['hostExit'] = ctl.child.wait(timeout=15)
    require(record['qtExit'] == record['hostExit'] == 0, 'unclean-native-process-exit')
    stage('complete')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        with ExitStack() as scope:
            exercise(scope)
        require(record.get('accountingVerified') is True, 'missing-accounting-evidence')
        record['passed'] = True
    except Exception as error:
        reason = str(error) if isinstance(error, AssertionError) and safe_text(str(error), []) else None
        record['error'] = {'type': type(error).__name__, 'reason': reason,
                           'frames': [f'{Path(frame.filename).name}:{frame.lineno}'
                                      for frame in traceback.extract_tb(error.__traceback__)]}
    persist()
    sys.exit(0 if record['passed'] else 1)
