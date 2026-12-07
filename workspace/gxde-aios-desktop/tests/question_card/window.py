#!/usr/bin/env python3
"""Physical Qt witness. Run only through run-isolated.sh; never on a user display."""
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
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import balance_x11 as seat
from attachments.desktop import _CHECKED, _Desktop, _run
from balance_observation import _scan, _ACCESSIBLE, _PROPERTIES
from panel_reading.window import _panel_pixels, active_owned, find_any, physical_click, same_rect

APP, OUTPUT = Path('/app/desktop'), Path('/receipts')
CARD, CONTENT = '问题回答卡片', '问题选项内容'
EDITABLE = 1 << 7
SHOTS = {'04-question-top.png', '04-question-multiple.png', '04-question-bottom.png', '04-question-cancel.png'}
UNSAFE = re.compile(r'https?://|\bBearer\s|authorization|credential|api[-_ ]?key|launchUrl|\btoken\s*[:=]', re.I)


class Failure(AssertionError):
    pass


def need(value, code):
    if not value:
        raise Failure(code)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inside(rect, area):
    x, y, width, height = rect
    a, b, w, h = area
    return width > 0 and height > 0 and a <= x and b <= y and x + width <= a + w and y + height <= b + h


class Host:
    def __init__(self, stack):
        home = Path('/work/host')
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), M9_TEST_HOME=str(home),
                   DSH_HOME=str(home / 'dsh'), DSH_AGENTS_HOME=str(home / 'agents'))
        for name in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS'):
            env.pop(name, None)
        self.child = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs')), str(home)],
                              cwd=home, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
        stack.callback(seat.stop, self.child)
        self.ready = self.receive(40)
        need(self.ready.get('ready') is True and set(self.ready.get('cases', {})) == {'submit', 'cancel', 'withdraw'},
             'stock-host-not-ready')
        endpoint = urlsplit(self.ready['launchUrl'])
        need(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port and
             not endpoint.username and not endpoint.password, 'host-url-not-private')
        self.secrets = [self.ready['launchUrl'], *[value for _, value in parse_qsl(endpoint.query) if value]]
        self.specs = self.ready['cases']

    def receive(self, timeout=8):
        return json.loads(seat.bounded_line(self.child.stdout.fileno(), timeout, 32768))

    def ask(self, op='observe'):
        need(op in ('observe', 'withdraw', 'quit') and self.child.poll() is None, 'invalid-host-command')
        self.child.stdin.write((json.dumps({'op': op}) + '\n').encode('ascii'))
        self.child.stdin.flush()
        row = self.receive(15 if op == 'quit' else 8)
        need(row.get('ok') is True and row.get('mode') == 'legacy-foreground',
             'stock-host-refused-' + str(row.get('error', {}).get('code', 'observation')))
        need(row['wire']['continued'] == 0, 'foreground-became-continued')
        return row


class Form:
    def __init__(self, ui, xid, record, secrets):
        self.ui, self.xid, self.record, self.secrets = ui, xid, record, secrets
        self.footer = None
        self.scrolls = 0

    def owned(self):
        need(active_owned(self.ui, self.xid) and os.path.samefile(f'/proc/{self.ui.main.pid}/exe', APP), 'wrong-input-owner')

    def nodes(self, role=None):
        return self.ui.accessibility.nodes(self.ui.main.pid, role=role)

    def named(self, names, role=None, editable=None, nodes=None):
        matches = [node for node in (self.nodes(role) if nodes is None else nodes) if node.name in names and
                   (editable is None or bool(node.states & EDITABLE) == editable)]
        need(len(matches) <= 1, 'ambiguous-question-control')
        return matches[0] if matches else None

    def bounds(self, nodes=None):
        self.owned()
        nodes = self.nodes() if nodes is None else nodes
        card = self.named({CARD}, nodes=nodes)
        viewport = self.named({CONTENT}, nodes=nodes)
        need(card and viewport and card.visible and viewport.visible and inside(viewport.rect, card.rect),
             'viewport-outside-card')
        return card.rect, viewport.rect

    def buttons(self, nodes=None):
        nodes = self.nodes() if nodes is None else nodes
        card, viewport = self.bounds(nodes)
        actions = [node for node in self.nodes('push button') if node.visible and inside(node.rect, card)]
        buttons = [self.named({'提交', '提交回答'}, nodes=actions), self.named({'取消'}, nodes=actions)]
        need(all(node and node.visible and 'Action' in node.interfaces and inside(node.rect, card) for node in buttons),
             'bottom-actions-not-visible')
        need(all(node.rect[1] >= viewport[1] + viewport[3] - 2 for node in buttons), 'actions-scroll-with-content')
        rects = [node.rect for node in buttons]
        if self.footer is None:
            self.footer = rects
        need(all(same_rect(before, after) for before, after in zip(self.footer, rects)), 'bottom-actions-moved')
        return buttons

    def click(self, node, repeat=1):
        self.owned()
        need(node.visible and node.enabled, 'control-not-operable')
        self.record['physicalInputs'] += repeat
        if repeat == 1:
            physical_click(self.ui, node, self.xid)
        else:
            x, y, w, h = node.rect
            _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', '--repeat', repeat, '--delay', 90, 1)

    def key(self, key):
        self.owned(); self.record['physicalInputs'] += 1
        self.ui.key(key)

    def reveal(self, name, role=None, editable=None):
        first = None
        for attempt in range(30):
            nodes = self.nodes()
            card, viewport = self.bounds(nodes)
            node = self.named({name}, role, editable, nodes=nodes if role is None else None)
            buttons = self.buttons(nodes)
            if node and node.visible and inside(node.rect, viewport):
                return node
            if attempt in (0, 29):
                geometry = {'name': name, 'wantedRole': role, 'card': card, 'viewport': viewport,
                            'matches': [n.rect for n in nodes if n.name == name],
                            'target': None if node is None else {'rect': node.rect, 'states': node.states},
                            'footer': [n.rect for n in buttons]}
                if attempt == 0: first = geometry
                else: self.record['unreached'] = {'first': first, 'last': geometry}
            direction = 4 if node and node.rect[1] < viewport[1] else 5
            self.owned(); self.record['physicalInputs'] += 1; self.scrolls += 1
            # Scroll only the actual bounded question viewport, not the transcript.
            _run('xdotool', 'mousemove', viewport[0] + viewport[2] - 12, viewport[1] + viewport[3] // 2,
                 'click', '--repeat', 2, '--delay', 25, direction)
            time.sleep(.06)
        if not (OUTPUT / '04-question-top.png').exists():
            self.capture('04-question-top.png')
        raise Failure('question-control-not-scroll-reachable')

    def option(self, question, index):
        role = 'check box' if question['multiSelect'] else 'radio button'
        return self.reveal(question['options'][index]['label'], role)

    def selected(self, question):
        role = 'check box' if question['multiSelect'] else 'radio button'
        labels = {option['label'] for option in question['options']}
        nodes = [node for node in self.nodes(role) if node.name in labels]
        need(len(nodes) == len(labels) and len({node.name for node in nodes}) == len(labels), 'wrong-native-option-roles')
        return {node.name for node in nodes if node.states & _CHECKED}

    def expect_selected(self, question, indices):
        wanted = {question['options'][index]['label'] for index in indices}
        self.ui.wait('native selection state', lambda: self.selected(question) == wanted)

    def radio(self, question):
        self.click(self.option(question, 0)); self.expect_selected(question, [0])
        self.click(self.option(question, 1)); self.expect_selected(question, [1])

    def fill(self, spec, screenshots=False):
        questions = spec['questions']
        access = self.ui.accessibility
        descriptions = {}
        for ref, node in _scan(access, self.ui.main.pid).nodes.items():
            if node.role in ('radio button', 'check box'):
                label = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                descriptions[(node.role, label)] = str(access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
        for question in questions:
            self.reveal(question['header'], editable=False)
            self.reveal(question['question'], editable=False)
            role = 'check box' if question['multiSelect'] else 'radio button'
            for option in question.get('options', []):
                self.reveal(option['label'], role=role)
                need(descriptions.get((role, option['label'])) == option['description'], 'incorrect-option-description')
        self.record['rendering'][spec['title']] = {'groupHeadings': 3, 'distinctSubtitles': 6}
        self.radio(questions[0])
        for index in range(3):
            node = self.option(questions[1], index)
            if bool(node.states & _CHECKED) != (index in (0, 2)):
                self.click(node)
        self.expect_selected(questions[1], [0, 2])
        # Prove independent checkboxes, rather than two selected radio delegates.
        self.click(self.option(questions[1], 2)); self.expect_selected(questions[1], [0])
        self.click(self.option(questions[1], 2)); self.expect_selected(questions[1], [0, 2])
        if screenshots:
            self.capture('04-question-multiple.png')
        editor_name = '其他回答：' + questions[2]['question']
        editor = self.reveal(editor_name, editable=True)
        need('Text' in editor.interfaces, 'freeform-not-native-editor')
        self.click(editor); self.key('ctrl+a')
        text = spec['answers'][2]['custom']
        def matches(expected):
            node = self.named({editor_name}, editable=True)
            if not node:
                return False
            # Qt exposes QTextDocument paragraphs as U+2029. Compare the actual Host payload separately.
            actual = node.text.replace('\u2029', '\n')
            self.record['editorReadback'] = {'focused': bool(node.states & (1 << 12)),
                                            'actualLineLengths': list(map(len, actual.split('\n'))),
                                            'expectedLineLengths': list(map(len, expected.split('\n')))}
            return actual == expected and bool(node.states & (1 << 12))

        self.ui.wait('original freeform editor focused', lambda: matches(''))
        lines = text.split('\n')
        for index, line in enumerate(lines):
            if index:
                self.key('Return')
            self.owned(); self.record['physicalInputs'] += 1
            sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '8', '--', line],
                   check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=6)
            self.ui.wait('multiline freeform content', lambda: matches('\n'.join(lines[:index + 1])))
        self.ui.wait('explicit submit enabled', lambda: self.buttons()[0].enabled)
        if screenshots:
            self.capture('04-question-bottom.png')

    def capture(self, filename):
        need(filename in SHOTS and not (OUTPUT / filename).exists(), 'screenshot-not-allowlisted')
        nodes = self.nodes()
        card, viewport = self.bounds(nodes); self.buttons(nodes)
        need(card[2] >= 400 and viewport[3] > 60, 'question-crop-too-small')
        for node in nodes:
            if node.visible and inside(node.rect, card):
                for value in (node.name, node.text):
                    pattern_hit = UNSAFE.search(value) is not None
                    value_hit = any(secret in value for secret in self.secrets)
                    if pattern_hit or value_hit:
                        self.record['captureRefusal'] = {'rect': node.rect, 'card': card,
                                                         'patternHit': pattern_hit, 'launchValueHit': value_hit}
                        raise Failure('unsafe-question-pixels')
        geometry = _run('xwininfo', '-id', self.xid)
        window = tuple(int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', geometry, re.M)[1])
                       for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
        need(inside(card, window), 'question-crop-outside-owned-client')
        self.owned()
        image, crop = _panel_pixels(self.xid, card, window)
        with image:
            image.save(OUTPUT / filename)
        self.record['screenshots'].append({'file': filename, 'clientCrop': crop,
            'sha256': digest(OUTPUT / filename)})


def exercise(record, stack):
    seat.isolated(); seat.ROOT.mkdir(parents=True, mode=0o700)
    seat.private_display(stack); seat.attest_display()
    record['stage'] = 'stock-host'
    host = Host(stack)
    initial = host.ask()
    need(initial['wire'] == {'prompts': 0, 'replies': 0, 'continued': 0, 'cancels': 0} and all(
         row['prompts'] == row['calls'] == row['results'] == row['modelReceipts'] == 0 and not row['pending']
         for row in initial['cases'].values()), 'host-not-fresh')
    work = Path('/work/ui'); work.mkdir(mode=0o700)
    ui = _Desktop(APP, APP, work, {}, {}, OUTPUT); stack.callback(ui.close)
    record['stage'] = 'installed-chat'
    ui.main = sp.Popen([str(APP), '--chat'], cwd=work, env=dict(ui.env, GXDE_DSH_LAUNCH_URL=host.ready.pop('launchUrl')),
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    seat.main_window(ui, sp.DEVNULL)
    xid = _run('xdotool', 'getactivewindow')
    form = Form(ui, xid, record, host.secrets); form.owned()
    find_any(ui, {'DSH connected', 'DSH 已连接'})
    maps = Path(f'/proc/{ui.main.pid}/maps').read_text()
    need('/kit/lib/libgxde-bernese-qt6.so' in maps and '/kit/lib/qt6/qml/QtQuick/Controls/Gxde/' in maps,
         'shipping-gx-kit-not-loaded')
    record['runtime'] = {'appSha256': digest(APP),
        'runtimeManifestSha256': digest('/runtime/gxde-host-runtime.json'),
        'sdkManifestSha256': digest('/kit/share/gxtk7/sdk-manifest.json'),
        'argv': ['--chat'], 'privateX11': True, 'scale': 1, 'theme': 'fresh-profile-default', 'gxLoaded': True}

    def save(stage, row):
        record['observations'].append({'stage': stage, **row})
        return row

    def quiet(stage, expected):
        # Let both Qt's queued actions and the native consumer settle; selection
        # must not even emit a rejected/duplicate POST that leaves history intact.
        end = time.monotonic() + .55
        while time.monotonic() < end:
            need(host.ask() == expected, 'selection-or-late-input-wrote')
            time.sleep(.06)
        return save(stage, expected)

    def choose(key):
        spec = host.specs[key]
        form.click(find_any(ui, {'Open conversation: ' + spec['title'], '打开会话：' + spec['title']}, action=True))
        find_any(ui, {'Current conversation: ' + spec['title'], '当前会话：' + spec['title']})
        form.footer = None
        return spec

    def pending(key):
        spec = choose(key)
        draft = find_any(ui, {'Message draft', '消息草稿'})
        need(draft.text == '', 'new-session-draft-not-empty')
        form.click(draft)
        record['physicalInputs'] += 1
        sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '1', '--file', '-'], input=spec['prompt'].encode(),
               check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=6)
        form.click(find_any(ui, {'Send', '发送'}, 'push button', action=True))
        def ready():
            row = host.ask(); case = row['cases'][key]
            return row if case['pending'] and case['delivery'] and case['calls'] == case['dispatches'] == 1 else None
        row = ui.wait('genuine stock question delivery', ready)
        ui.find(CARD); form.buttons()
        need(row['cases'][key]['delivery']['sessionId'] == spec['sessionId'] and
             row['cases'][key]['delivery']['callId'] == spec['callId'], 'wrong-question-call-owner')
        return spec, row

    def terminal(key, replies, before):
        def settled():
            row = host.ask(); case = row['cases'][key]
            # Stock DSH removes the replying delivery before notifying remaining
            # clients. A successful submit/rejection need not echo a cancel frame.
            if not (case['end'] and not case['pending'] and case['response'] and
                    case['response']['http'] is not None):
                return None
            need(row['wire'] == dict(before['wire'], replies=replies), 'extra-terminal-wire-write')
            for other in row['cases']:
                if other != key:
                    need(row['cases'][other] == before['cases'][other], 'answer-crossed-session')
            response = case['response']; delivery = before['cases'][key]['delivery']
            need(response and response['http'] == 200 and response['originalClient'] and
                 all(response[field] == delivery[field] for field in ('sessionId', 'eventId', 'callId')) and
                 case['consumerMatched'] and case['results'] == 1 and case['modelReceipts'] == 2,
                 'original-event-consumer-not-proven')
            return row
        row = ui.wait('original session event and stock consumer', settled)
        ui.wait('pending dock removed', lambda: not any(n.name == CARD for n in ui.nodes()))
        return row

    record['stage'] = 'radio-without-write'
    submit, a = pending('submit')
    form.radio(submit['questions'][0])
    hover = form.option(submit['questions'][0], 2)
    form.owned(); record['physicalInputs'] += 1
    x, y, w, h = hover.rect
    _run('xdotool', 'mousemove', x + w // 2, y + h // 2)
    form.expect_selected(submit['questions'][0], [1])
    form.capture('04-question-top.png')
    quiet('radio-selection-and-hover-zero-writes', a)
    record['stage'] = 'switch-and-cancel'
    cancel, b = pending('cancel')
    need(b['cases']['submit'] == a['cases']['submit'] and b['wire'] == dict(a['wire'], prompts=2), 'switch-mutated-original-question')
    form.radio(cancel['questions'][0]); form.capture('04-question-cancel.png')
    quiet('second-session-selection-zero-writes', b)
    form.click(form.buttons()[1], repeat=2)
    rejected = terminal('cancel', 1, b)
    need(rejected['cases']['cancel']['response']['kind'] == 'rejected' and
         rejected['cases']['cancel']['response']['code'] == rejected['cases']['cancel']['nativeCancellationCode'] == 'ASK_CANCELLED',
         'cancel-not-one-rejection')
    quiet('cancel-one-native-rejection', rejected)
    record['stage'] = 'return-and-submit'
    choose('submit'); ui.find(CARD)
    form.expect_selected(submit['questions'][0], [1])
    quiet('switch-back-preserves-original-event', rejected)
    form.fill(submit, screenshots=True)
    quiet('radio-check-freeform-zero-writes', rejected)
    need(form.scrolls > 0, 'question-content-never-scrolled')
    form.click(form.buttons()[0], repeat=2)
    answered = terminal('submit', 2, rejected)
    need(answered['cases']['submit']['response']['answerMatched'], 'answer-batch-not-matched')
    quiet('submit-one-native-answer', answered)
    record['stage'] = 'withdraw-while-pressed'
    withdraw, c = pending('withdraw')
    form.fill(withdraw)
    quiet('withdrawal-draft-zero-writes', c)
    submit_button = form.buttons()[0]
    x, y, w, h = submit_button.rect
    form.owned(); record['physicalInputs'] += 1
    _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'mousedown', 1)
    try:
        host.ask('withdraw')  # Supported session/cancel RPC, never a fabricated Qt request.
        def aborted():
            row = host.ask(); case = row['cases']['withdraw']
            return row if case['end'] and not case['pending'] and case['delivery']['cancelled'] else None
        withdrawn = ui.wait('genuine host turn withdrawal', aborted)
        need(withdrawn['wire'] == dict(c['wire'], cancels=1) and
             withdrawn['cases']['withdraw']['end'] == {'kind': 'aborted', 'reason': {'kind': 'user'}} and
             withdrawn['cases']['withdraw']['response'] is None and not withdrawn['cases']['withdraw']['consumerMatched'] and
             withdrawn['cases']['withdraw']['modelReceipts'] == 1, 'withdrawal-not-native-abort')
        for other in ('submit', 'cancel'):
            need(withdrawn['cases'][other] == c['cases'][other], 'withdrawal-crossed-session')
        ui.wait('withdrawn dock removed before mouse release', lambda: not any(n.name == CARD for n in ui.nodes()))
    finally:
        form.owned(); record['physicalInputs'] += 1
        _run('xdotool', 'mouseup', 1)
    quiet('released-stale-press-zero-late-writes', withdrawn)
    choose('submit')
    ui.wait('settled original dock absent', lambda: not any(n.name == CARD for n in ui.nodes()))
    quiet('terminal-session-revisit-zero-writes', withdrawn)
    record['scrollInputs'] = form.scrolls
    record['stage'] = 'orderly-shutdown'
    form.key('alt+F4'); record['qtExit'] = ui.main.wait(timeout=8)
    final = host.ask('quit'); record['hostExit'] = host.child.wait(timeout=12)
    need(record['qtExit'] == record['hostExit'] == 0 and final == withdrawn, 'shutdown-mutated-state-or-leaked')
    need({entry['file'] for entry in record['screenshots']} == SHOTS, 'screenshot-set-incomplete')
    record['stage'] = 'complete'


def deadline(_signum, _frame):
    raise Failure('question-witness-deadline')


if __name__ == '__main__':
    os.umask(0o077)
    record = {'schemaVersion': 1, 'passed': False, 'stage': 'isolation', 'mode': 'legacy-foreground',
              'continuedCoverage': False, 'physicalInputs': 0, 'rendering': {}, 'screenshots': [], 'observations': []}
    signal.signal(signal.SIGALRM, deadline); signal.alarm(165)
    try:
        with ExitStack() as scope:
            exercise(record, scope)
        record['passed'] = True
    except Exception as error:
        record['failure'] = {'type': type(error).__name__, 'code': str(error) if isinstance(error, Failure) else 'private-stage-failed',
                             'frames': [f'{Path(frame.filename).name}:{frame.lineno}' for frame in traceback.extract_tb(error.__traceback__)]}
    signal.alarm(0)
    print(json.dumps(record, ensure_ascii=False, separators=(',', ':')))
    sys.exit(0 if record['passed'] else 1)
