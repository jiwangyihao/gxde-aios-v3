#!/usr/bin/env python3
"""Read-position witness on the shipping --chat window; only a private X11 desktop is used."""
from __future__ import annotations

import argparse
import csv
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qsl, unquote, urlsplit
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
from attachments.desktop import _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop

ROOT = Path('/work')
NAMESPACES = ('user', 'mnt', 'net', 'pid')
RECORD = re.compile(r'\b([AB]) record (\d{3})\b')
TOLERANCE = 4  # Integer AT-SPI screen coordinates, not ListView indices/contentY.


def save(path, value, redact=None):
    text = json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text((redact(text) if redact else text) + '\n', encoding='utf-8')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inside(rect, bounds):
    x, y, w, h = rect
    left, top, width, height = bounds
    return w > 0 and h > 0 and left <= x and top <= y and x + w <= left + width and y + h <= top + height


def overlaps(rect, bounds):
    x, y, w, h = rect
    left, top, width, height = bounds
    return w > 0 and h > 0 and x < left + width and left < x + w and y < top + height and top < y + h


def transcript_band(on_screen, header, editor):
    # The attached vertical scrollbar spans the clipped ListView, including when
    # its thumb fades. Exclude the sidebar (left) and the editor's bars (below).
    left, editor_y, width, _ = editor
    tracks = [n.rect for n in on_screen if 'Value' in n.interfaces
              and 0 < n.rect[2] < n.rect[3] and n.rect[0] >= left + width / 2
              and n.rect[1] >= header[1] + header[3] and n.rect[1] + n.rect[3] <= editor_y]
    require(len(tracks) <= 1, 'Ambiguous transcript scrollbar')
    if not tracks:
        return None
    bar_x, top, _, height = tracks[0]
    return left, top, min(left + width, bar_x) - left, height


def pagination_target(nodes, name, band):
    # A cached header may export a button over the fixed toolbar. Its extent
    # guides the wheel, but is not a hit target until fully inside the list.
    buttons = [n for n in nodes if n.name == name and n.enabled and 'Action' in n.interfaces]
    require(len(buttons) <= 1, 'Ambiguous older-page control')
    if not buttons:
        return None, None
    node = buttons[0]
    x, y, width, height = node.rect
    point = (x + width // 2, y + height // 2) if node.visible and inside(node.rect, band) else None
    return node.rect, point


class Redactor:
    def __init__(self):
        self.secrets = ()

    def launch(self, value):
        parsed = urlsplit(value)
        self.secrets = tuple(sorted({value, unquote(parsed.fragment),
                                    *(v for part in (parsed.query, parsed.fragment) for _, v in parse_qsl(part))} - {''},
                                   key=len, reverse=True))

    def __call__(self, text):
        for secret in self.secrets:
            text = text.replace(secret, '[redacted]')
        text = re.sub(r'https?://[^\s<>"\']+', '[redacted-url]', text)
        return re.sub(r'(?i)((?:access[_-]?token|token|authorization|bearer)["\s:=]+)[^\s,"\'}]+',
                      r'\1[redacted]', text)


class Log:
    """Drain child diagnostics without ever persisting a raw launch URL."""
    def __init__(self, stream, path, redact):
        self.errors = []

        def collect():
            try:
                with path.open('w', encoding='utf-8') as output:
                    for raw in stream:
                        output.write(redact(raw.decode('utf-8', 'replace')))
                        output.flush()
            except Exception as error:
                self.errors.append(type(error).__name__)
            finally:
                stream.close()

        self.thread = threading.Thread(target=collect, daemon=True)
        self.thread.start()

    def close(self):
        self.thread.join(timeout=4)
        require(not self.thread.is_alive() and not self.errors, 'Private diagnostic capture did not finish')


class Host:
    """One outstanding JSONL operation; stream remains outstanding during UI observations."""
    def __init__(self, args, proof, redact):
        self.proof, self.buffer, self.pending = proof, bytearray(), 'ready'
        self.main = sp.Popen([str(args.runtime / 'node_modules/node/bin/node'),
                              str(Path(__file__).with_name('read_position_host.mjs')),
                              '--runtime', str(args.runtime), '--home', str(ROOT)],
                             cwd=ROOT, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, bufsize=0)
        self.log = Log(self.main.stderr, args.artifacts / 'host.log', redact)
        self.operations = proof.setdefault('hostOperations', [])

    def available(self):
        return b'\n' in self.buffer or bool(select.select([self.main.stdout], [], [], 0)[0])

    def receive(self, timeout=20):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            require(select.select([self.main.stdout], [], [], max(0, deadline - time.monotonic()))[0],
                    'Native Host JSONL response timed out')
            chunk = os.read(self.main.stdout.fileno(), 65536)
            require(chunk and len(self.buffer) + len(chunk) <= 1048576, 'Native Host closed or exceeded the JSONL limit')
            self.buffer.extend(chunk)
        raw, _, rest = self.buffer.partition(b'\n')
        self.buffer = bytearray(rest)
        reply = json.loads(raw)
        require(isinstance(reply, dict), 'Native Host did not return a JSON object')
        operation, self.pending = self.pending, None
        if operation != 'ready':
            self.operations.append({'op': operation, 'atNs': time.monotonic_ns(), 'response': reply})
            require(reply.get('ok') is True, 'Native Host rejected ' + operation + ': ' + str(reply.get('error', 'no reason')))
        return reply

    def send(self, operation, **fields):
        require(self.pending is None and self.main.poll() is None, 'Native Host operation overlap or unexpected exit')
        self.pending = operation
        self.main.stdin.write((json.dumps({'op': operation, **fields}) + '\n').encode())
        self.main.stdin.flush()

    def ask(self, operation, **fields):
        self.send(operation, **fields)
        return self.receive()

    def counts(self):
        result = self.ask('counts')
        require(all(type(result.get(key)) is int and result[key] >= 0 for key in ('prompts', 'uploads', 'models', 'pages')),
                'Missing native receiver counters')
        require(result['prompts'] == result['uploads'] == result['models'] == 0,
                'Read-only navigation or an unsent draft reached a prompt, upload or model receiver')
        return result

    def shutdown(self):
        self.ask('stop')
        self.main.wait(timeout=12)
        self.proof['hostExit'] = self.main.returncode
        require(self.main.returncode == 0, 'Native Host did not stop cleanly')

    def close(self):
        stop(self.main)
        self.main.stdin.close()
        self.main.stdout.close()
        self.log.close()


class Window(_Desktop):
    def __init__(self, args, work, ready, proof, redact):
        # No drag source is launched. The existing helper supplies owned-window, wait and XTEST input primitives.
        super().__init__(args.app, args.app, work, {}, ready, args.artifacts)
        self.proof, self.redact, self.cases = proof, redact, ready['sessions']
        self.xid, self.log, self.last = None, None, None
        self.inputs = proof.setdefault('physicalInputs', [])
        self.labels = {}
        catalog = ET.parse(Path(__file__).resolve().parents[1] / 'translations/gxde_desktop_en.ts').getroot()
        for context in catalog.findall('context'):
            for message in context.findall('message'):
                translation = message.find('translation')
                if translation is not None and translation.get('type') != 'unfinished' and translation.text:
                    self.labels[(context.findtext('name'), message.findtext('source'))] = translation.text
        self.title = self.label('Main', 'GXDE AIOS · 桌面工作台')
        self.draft_name = self.label('ChatComposer', '消息草稿')
        self.jump_name = self.label('ChatTranscript', '回到最新消息 ↓')
        self.older_name = self.label('ChatTranscript', '加载更早的消息')
        self.empty_name = self.label('ChatTranscript', '这个会话还没有消息\n描述你的问题，或添加文件开始协作。')
        self.env.update(USERPROFILE=str(self.home), XDG_STATE_HOME=str(self.home / 'state'))
        (self.home / 'state').mkdir(mode=0o700)
        require(not any(path.is_file() for path in self.home.rglob('*')), 'Desktop profile was not empty before launch')
        proof['desktopInitialConfigFiles'] = []

    def label(self, context, source):
        # Match the production entry pattern: C.UTF-8 loads the English catalog; unfinished strings remain Chinese.
        return self.labels.get((context, source), source)

    def start(self):
        self.main = sp.Popen([str(self.app), '--chat'], cwd=self.work,
                             env=dict(self.env, GXDE_DSH_LAUNCH_URL=self.host['launchUrl']),
                             stdout=sp.PIPE, stderr=sp.STDOUT)
        self.log = Log(self.main.stdout, self.artifacts / 'desktop.log', self.redact)
        self.wait('shipping executable', lambda: (Path('/proc') / str(self.main.pid) / 'exe').exists())
        executable = Path('/proc') / str(self.main.pid) / 'exe'
        require(os.path.samefile(executable, self.app), 'Not the supplied shipping executable')
        require(digest(executable) == os.environ['W4_APP_SHA256'], 'Executable differs from the requested shipping binary')
        self.xid = self.window(self.main.pid, self.title, 12, 24, 1536, 940)
        self.area = self.window_rect()
        self.find(self.label('Main', 'DSH 已连接'))
        self.find(self.draft_name)
        self.proof['desktop'] = {'pid': self.main.pid, 'xid': self.xid, 'sha256': digest(executable),
                                 'argv': ['--chat'], 'locale': os.environ['LC_ALL'], 'rect': self.area,
                                 'namespaces': {key: os.readlink(f'/proc/{self.main.pid}/ns/{key}') for key in NAMESPACES}}

    def window_rect(self):
        info = _run('xwininfo', '-id', self.xid)
        require('IsViewable' in info, 'Owned shipping window is not viewable')
        rect = tuple(int(re.search(r'^\s*' + re.escape(key) + r':\s*(-?\d+)', info, re.M)[1])
                     for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
        require(inside(rect, (0, 0, *self.screen)), 'Owned shipping window lies outside the private screen')
        return rect

    def owned(self):
        require(self.main.poll() is None and int(_run('xdotool', 'getactivewindow')) == int(self.xid)
                and int(_run('xdotool', 'getwindowpid', self.xid)) == self.main.pid,
                'Physical input requires the owned active shipping window')

    def find(self, name, *, pid=None, action=False):
        def lookup():
            nodes = [node for node in self.nodes(pid) if node.name == name and inside(node.rect, self.area)
                     and (not action or (node.enabled and 'Action' in node.interfaces))]
            require(not action or len(nodes) <= 1, 'Ambiguous physical control: ' + name)
            return nodes[0] if nodes else None
        return self.wait(name, lookup)

    def click(self, name, *, pid=None, action=True):
        self.owned()
        node = super().click(name, pid=pid, action=action)
        self.inputs.append({'kind': 'click', 'name': name, 'rect': node.rect, 'atNs': time.monotonic_ns()})
        return node

    def click_page(self, parked):
        # Take a fresh read at the input edge, not another whole-window lookup.
        current = self.state()
        require(current and current['olderPoint'] is not None and all(current[k] == parked[k] for k in
                ('sessionId', 'draft', 'readingBand', 'olderRect', 'olderPoint')),
                'Pagination target moved or is no longer inside the transcript; no click sent')
        self.owned()
        point = current['olderPoint']
        _run('xdotool', 'mousemove', *point, 'click', 1)
        self.inputs.append({'kind': 'click', 'name': self.older_name, 'rect': current['olderRect'], 'point': point,
                            'readingBand': current['readingBand'], 'atNs': time.monotonic_ns()})

    def choose(self, key):
        from window_turn.ui import ReadOnlyAccessibility
        case = self.cases[key]
        row = self.label('ChatNavigation', '打开会话：%1').replace('%1', case['title'])
        self.find(row, action=True)
        # Reuse the established read-only description reader on the helper's existing bus connection.
        bindings = ReadOnlyAccessibility.descriptions(self.accessibility, self.main.pid, {row})
        require(len(bindings) == 1 and bindings[0]['description'].rsplit(' · ', 1)[-1] == case['id'],
                'Sidebar title is not bound to this native session ID')
        self.click(row)
        self.find(self.label('ChatWorkspace', '当前会话：%1').replace('%1', case['title']))
        return bindings

    def state(self):
        nodes = self.accessibility.nodes(self.main.pid)
        raw = [{'name': n.name, 'text': n.text, 'rect': n.rect, 'states': n.states,
                'interfaces': sorted(n.interfaces)} for n in nodes]
        self.last = {'atNs': time.monotonic_ns(), 'accessible': raw}
        on_screen = [n for n in nodes if n.visible and inside(n.rect, self.area)]
        drafts = [n for n in on_screen if n.name == self.draft_name and 'Text' in n.interfaces]
        selected = [(key, n) for key, case in self.cases.items() for n in on_screen
                    if n.name == self.label('ChatWorkspace', '当前会话：%1').replace('%1', case['title'])]
        if len(drafts) != 1 or len(selected) != 1:
            return None
        draft, (key, header) = drafts[0], selected[0]
        band = transcript_band(on_screen, header.rect, draft.rect)
        if band is None:
            return None
        require(inside(band, self.area) and band[3] > 180, 'No usable native transcript reading band')
        older_rect, older_point = pagination_target(nodes, self.older_name, band)
        markers, exports = {}, []
        for node in nodes:
            if 'Text' not in node.interfaces or not overlaps(node.rect, band):
                continue
            text = node.text or node.name
            exports.append({'text': text, 'rect': node.rect, 'fullyInside': inside(node.rect, band)})
            if not node.visible or not inside(node.rect, band):
                continue
            for match in RECORD.finditer(text):
                marker = {'label': match[0], 'session': match[1], 'ordinal': int(match[2]), 'rect': node.rect,
                          'local': [node.rect[0] - self.area[0], node.rect[1] - self.area[1]]}
                require(match[0] not in markers or markers[match[0]]['rect'] == node.rect,
                        'Ambiguous visible record label')
                markers[match[0]] = marker
        state = {'atNs': self.last['atNs'], 'session': key, 'sessionId': self.cases[key]['id'],
                 'draft': draft.text, 'draftRect': draft.rect, 'readingBand': band,
                 'markers': sorted(markers.values(), key=lambda m: (m['rect'][1], m['rect'][0])),
                 'jump': any(n.name == self.jump_name and n.enabled for n in on_screen),
                 'older': older_point is not None, 'olderRect': older_rect, 'olderPoint': older_point,
                 'empty': any(n.name == self.empty_name for n in on_screen),
                 'connected': any(n.name == self.label('Main', 'DSH 已连接') for n in on_screen),
                 'textExports': exports, 'accessible': raw}
        self.last = state
        return state

    def settle(self, key, draft, condition=lambda s: True):
        previous, since, count = None, 0, 0

        def settled():
            nonlocal previous, since, count
            state = self.state()
            if not state or state['session'] != key or state['draft'] != draft or not state['connected']:
                previous, count = None, 0
                return None
            require(all(m['session'] == key for m in state['markers']), 'Another session is visible in this transcript')
            if not condition(state):
                previous, count = None, 0
                return None
            signature = (state['draftRect'], state['readingBand'], state['jump'], state['olderRect'], state['olderPoint'], state['empty'],
                         tuple((m['label'], m['rect']) for m in state['markers']),
                         tuple((n['text'], n['rect']) for n in state['textExports']))
            if signature != previous:
                previous, since, count = signature, time.monotonic(), 1
            else:
                count += 1
            return state if count >= 3 and time.monotonic() - since >= 0.25 else None

        return self.wait('settled visible session ' + key + ' and its exact draft', settled, timeout=20)

    def type_draft(self, key, text):
        self.click(self.draft_name, action=False)
        self.key('ctrl+a')
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 1, '--', text)
        self.inputs.append({'kind': 'type-unsent-draft', 'session': key, 'text': text, 'atNs': time.monotonic_ns()})
        return self.settle(key, text)

    def wheel(self, state, count=4):
        self.owned()
        x, y, width, height = state['readingBand']
        point = (x + width // 2, y + height // 2)
        _run('xdotool', 'mousemove', *point, 'click', '--repeat', count, '--delay', 40, 4)
        self.inputs.append({'kind': 'wheel-up', 'point': point, 'count': count, 'session': state['session'],
                            'atNs': time.monotonic_ns()})

    def browse(self, key, draft, tail, distance):
        state = self.settle(key, draft, lambda s: bool(s['markers']))
        for _ in range(40):
            if state['jump'] and state['markers'] and max(m['ordinal'] for m in state['markers']) <= tail - distance:
                return state
            self.wheel(state)
            state = self.settle(key, draft, lambda s: bool(s['markers']))
        raise AssertionError('Physical wheel did not establish an older reading position in ' + key)

    def ranges(self, pattern, state, *, pending=None):
        """Recognize visible words in owned pixels; Qt Quick does not supply character rectangles."""
        from PIL import Image, ImageGrab
        self.owned()
        require(self.window_rect() == self.area, 'Native window moved before the text capture')
        require(all(self.redact(node['text']) == node['text'] for node in state['textExports']),
                'Text crop withheld because native text exposes a URL or credential')
        left, top, width, height = state['readingBand']
        captures = self.proof.setdefault('ocrCaptures', [])
        stem = 'ocr-%04d' % (len(captures) + 1)
        capture = {'file': stem + '.png', 'tsv': stem + '.tsv', 'stage': self.proof['phase'],
                   'source': 'owned X11 reading-band pixels', 'pid': self.main.pid, 'xid': self.xid,
                   'rect': state['readingBand'], 'scale': 2, 'startNs': time.monotonic_ns()}
        if pending is not None:
            capture['hostPendingBefore'] = pending()
        with ImageGrab.grab(bbox=(left, top, left + width, top + height), xdisplay=os.environ['DISPLAY']) as image:
            capture['endNs'] = time.monotonic_ns()
            if pending is not None:
                capture['hostPendingAfter'] = pending()
            # Preserve the unmodified scanout as well as the recognizer's raw word boxes.
            image.save(self.artifacts / capture['file'])
            with io.BytesIO() as buffer:
                with image.resize((width * 2, height * 2), Image.Resampling.BICUBIC) as enlarged:
                    enlarged.save(buffer, format='PNG')
                pixels = buffer.getvalue()
        capture['sha256'] = digest(self.artifacts / capture['file'])
        captures.append(capture)
        state['ocrCapture'] = capture
        recognized = sp.run(['tesseract', 'stdin', 'stdout', '-l', 'eng', '--psm', '6', 'tsv'],
                            input=pixels, stdout=sp.PIPE, stderr=sp.PIPE, timeout=12,
                            env=dict(os.environ, OMP_THREAD_LIMIT='1'))
        (self.artifacts / (stem + '.stderr')).write_text(self.redact(recognized.stderr.decode('utf-8', 'replace')),
                                                        encoding='utf-8')
        require(recognized.returncode == 0, 'Reading-band OCR failed; see the retained crop and recognizer diagnostics')
        raw = recognized.stdout.decode('utf-8', 'replace')
        (self.artifacts / capture['tsv']).write_text(self.redact(raw), encoding='utf-8')
        groups = {}
        for word in csv.DictReader(io.StringIO(raw), delimiter='\t', quoting=csv.QUOTE_NONE):
            if word['level'] != '5' or not word['text'].strip():
                continue
            x, y, w, h = (int(word[key]) for key in ('left', 'top', 'width', 'height'))
            # Round the 2x OCR boxes outward when returning original screen coordinates.
            rect = (left + x // 2, top + y // 2, (x + w + 1) // 2 - x // 2, (y + h + 1) // 2 - y // 2)
            group = tuple(word[key] for key in ('page_num', 'block_num', 'par_num', 'line_num'))
            groups.setdefault(group, []).append({'text': word['text'], 'rect': rect, 'confidence': float(word['conf'])})
        lines, result = [], []
        for words in groups.values():
            text = ' '.join(word['text'] for word in words)
            lines.append({'text': text, 'words': words})
            spans, start = [], 0
            for word in words:
                end = start + len(word['text'])
                spans.append((start, end, word))
                start = end + 1
            for match in pattern.finditer(text):
                matched = [word for start, end, word in spans if start < match.end() and match.start() < end]
                x = min(word['rect'][0] for word in matched)
                y = min(word['rect'][1] for word in matched)
                right = max(word['rect'][0] + word['rect'][2] for word in matched)
                bottom = max(word['rect'][1] + word['rect'][3] for word in matched)
                rect = (x, y, right - x, bottom - y)
                if inside(rect, state['readingBand']):
                    result.append({'text': match[0], 'rect': rect, 'local': [x - self.area[0], y - self.area[1]],
                                   'words': matched, 'line': text, 'capture': capture['file']})
        capture['lines'] = lines
        save(self.artifacts / (stem + '.json'), capture, self.redact)
        return sorted(result, key=lambda item: (item['rect'][1], item['rect'][0]))

    def tail(self, key, draft, text):
        pattern = re.compile(re.escape(text))
        found = []

        def visible(state):
            nonlocal found
            found = self.ranges(pattern, state) if not state['jump'] else []
            return bool(found)

        state = self.settle(key, draft, visible)
        state['visibleTail'] = found
        return state

    def picture(self, name):
        from PIL import ImageGrab
        self.owned()
        require(all(self.redact(value) == value for node in self.nodes() for value in (node.name, node.text)),
                'Screenshot withheld because native text exposes a URL or credential')
        area = self.window_rect()
        require(area == self.area, 'Native window geometry changed during the witness')
        x, y, width, height = area
        path = self.artifacts / (name + '.png')
        with ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file': path.name, 'sha256': digest(path), 'rect': area}

    def record(self, name, state, **extra):
        require(state is not None, 'Missing visible state at ' + name)
        record = {'stage': name, 'state': state, **extra, 'screen': self.picture(name)}
        save(self.artifacts / (name + '.json'), record, self.redact)
        lines = [name, 'session: ' + state['session'] + ' / ' + state['sessionId'],
                 'draft: ' + state['draft'], 'reading band: ' + str(state['readingBand'])]
        lines += [m['label'] + ' local=' + str(m['local']) + ' rect=' + str(m['rect']) for m in state['markers']]
        lines += ['native text ' + str(n['rect']) + (' [unclipped] ' if n['fullyInside'] else ' [clipped export] ') + n['text']
                  for n in state['textExports']]
        (self.artifacts / (name + '.txt')).write_text(self.redact('\n'.join(lines)) + '\n', encoding='utf-8')
        self.proof['stages'].append({'stage': name, 'file': name + '.json', 'screen': record['screen'], **extra})
        save(self.artifacts / 'result.json', self.proof, self.redact)
        return state

    def close(self):
        super().close()
        if self.log:
            self.log.close()


def anchor(state, *, first=False):
    require(state['jump'] and state['markers'], 'Expected a visible non-tail history anchor')
    return state['markers'][0 if first else len(state['markers']) // 2]


def retained(state, expected):
    found = [m for m in state['markers'] if m['label'] == expected['label']]
    require(state['session'] == expected['session'] and state['jump'] and len(found) == 1,
            'The reader lost the visible history anchor or resumed tail-follow without a gesture')
    delta = [found[0]['local'][i] - expected['local'][i] for i in (0, 1)]
    require(max(abs(v) for v in delta) <= TOLERANCE, 'The visible history anchor moved in local window coordinates')
    return {'label': expected['label'], 'before': expected['local'], 'after': found[0]['local'], 'delta': delta}


def stream(ui, host, proof, name, text, draft, expected=None):
    proof['phase'] = name
    host.send('stream', session='A', text=text)
    samples = []

    def observe():
        pending = not host.available()
        state = ui.state()
        if state and state['session'] == 'A':
            require(state['draft'] == draft, 'A live update replaced the unsent draft')
            sample = {'atNs': state['atNs'], 'pendingAtStart': pending, 'jump': state['jump']}
            if expected:
                sample['anchor'] = retained(state, expected)
            else:
                sample['visibleLines'] = ui.ranges(re.compile(r'A follow line \d{3}'), state,
                                                   pending=lambda: not host.available())
                sample['ocrCapture'] = state['ocrCapture']
            sample['pendingAtEnd'] = not host.available()
            samples.append(sample)
        return host.receive() if host.available() else None

    try:
        reply = ui.wait('native incremental stream completion while observing the real window', observe, timeout=25)
    finally:
        save(ui.artifacts / (name + '-samples.json'), samples, ui.redact)
    require(type(reply.get('chunks')) is int and reply['chunks'] >= 2, 'Host did not emit a genuinely incremental stream')
    # OCR processing may finish after the reply; overlap is measured at the actual scanout, not at OCR completion.
    live = [s for s in samples if (s['pendingAtStart'] and s['pendingAtEnd'] if expected else
            s['ocrCapture']['hostPendingBefore'] and s['ocrCapture']['hostPendingAfter'])]
    require(live, 'No window observation overlapped the native stream')
    if not expected:
        visible = {tuple(line['text'] for line in s['visibleLines']) for s in live if s['visibleLines']}
        require(len(visible) >= 2, 'No two distinct live text stages were visibly rendered after return-to-end')
    proof['streams'][name] = {'chunks': reply['chunks'], 'samples': len(samples), 'liveSamples': len(live),
                              'file': name + '-samples.json'}


def journey(ui, host, proof):
    drafts = {key: key + ' unsent read-position draft' for key in ('A', 'B', 'E')}
    proof['phase'] = 'A-initial'
    bindings = ui.choose('A')
    initial = ui.settle('A', '', lambda s: bool(s['markers']) and not s['jump'])
    a_tail = max(m['ordinal'] for m in initial['markers'])
    require(a_tail >= 70, 'A does not expose the required synthetic history tail')
    proof['baselineCounts'] = host.counts()
    ui.record('01-A-initial', initial, rowBindings=bindings)
    ui.type_draft('A', drafts['A'])
    state = ui.browse('A', drafts['A'], a_tail, 9)
    a_reading = anchor(state)
    ui.record('02-A-browsing', state, anchor=a_reading)
    proof['rollup']['browsingA'] = True

    proof['phase'] = 'A-new-tail-while-browsing'
    host.ask('append', session='A', text='A parked arrival before stream')
    state = ui.settle('A', drafts['A'])
    ui.record('03-A-arrival-retained', state, retained=retained(state, a_reading))
    browsing_text = '\n\n'.join('A browsing stream line %03d' % i for i in range(1, 17)) + '\n\nA BROWSING STREAM END'
    stream(ui, host, proof, 'A-browsing-stream', browsing_text, drafts['A'], a_reading)
    state = ui.settle('A', drafts['A'])
    ui.record('04-A-stream-retained', state, retained=retained(state, a_reading), counts=host.counts())
    proof['rollup']['streamWhileBrowsing'] = True

    proof['phase'] = 'A-older-page'
    for _ in range(60):
        if state['older']:
            break
        rect, band = state['olderRect'], state['readingBand']
        if rect and inside(rect, ui.area):
            proof.setdefault('clippedPageCandidates', []).append({'rect': rect, 'readingBand': band, 'atNs': state['atNs']})
        # Approach one notch at a time near the viewport, without clicking a partly revealed header.
        near = rect and rect[1] + rect[3] >= band[1] - band[3]
        ui.wheel(state, 1 if near else 6)
        state = ui.settle('A', drafts['A'], lambda s: bool(s['markers']))
    require(state['older'], 'The real older-page button never became visible through wheel input')
    page_anchor = anchor(state, first=True)
    require(page_anchor['label'] == ui.host['seed']['firstPages']['A']['first'], 'Wrong visible first-page anchor')
    before_pages = host.counts()
    ui.record('05-A-before-older-page', state, anchor=page_anchor, counts=before_pages)
    ui.click_page(state)
    after_pages = ui.wait('actual Qt history page receiver', lambda: (c if (c := host.counts())['pages'] > before_pages['pages'] else None))
    require(after_pages['pages'] == before_pages['pages'] + 1, 'One physical click must trigger exactly one page read')
    state = ui.settle('A', drafts['A'])
    ui.record('06-A-page-anchor-retained', state, retained=retained(state, page_anchor), counts=after_pages)
    for _ in range(20):
        ui.wheel(state, 3)
        state = ui.settle('A', drafts['A'], lambda s: bool(s['markers']))
        if min(m['ordinal'] for m in state['markers']) < page_anchor['ordinal']:
            break
    require(min(m['ordinal'] for m in state['markers']) < page_anchor['ordinal'], 'Older page receipt did not expose earlier records')
    a_reading = anchor(state)
    ui.record('07-A-older-content', state, anchor=a_reading)
    proof['rollup']['olderPageRetainsAnchor'] = True

    proof['phase'] = 'B-distinct-reading-position'
    bindings = ui.choose('B')
    state = ui.settle('B', '', lambda s: bool(s['markers']) and not s['jump'])
    b_tail = max(m['ordinal'] for m in state['markers'])
    require(b_tail >= 70, 'B does not expose the required synthetic history tail')
    ui.type_draft('B', drafts['B'])
    state = ui.browse('B', drafts['B'], b_tail, 4)
    b_reading = anchor(state)
    require(abs(a_reading['ordinal'] - b_reading['ordinal']) >= 3, 'A and B did not establish distinct reading positions')
    ui.record('08-B-browsing', state, anchor=b_reading, rowBindings=bindings)
    host.ask('append', session='A', text='A inactive arrival after B selection')
    state = ui.settle('B', drafts['B'])
    ui.record('09-B-inactive-A-arrival', state, retained=retained(state, b_reading), counts=host.counts())
    ui.choose('A')
    state = ui.settle('A', drafts['A'])
    ui.record('10-A-restored', state, retained=retained(state, a_reading))
    ui.choose('B')
    state = ui.settle('B', drafts['B'])
    ui.record('11-B-restored', state, retained=retained(state, b_reading))
    proof['rollup']['distinctABPositions'] = True

    proof['phase'] = 'empty-E-and-draft-retention'
    bindings = ui.choose('E')
    state = ui.settle('E', '', lambda s: s['empty'] and not s['markers'] and not s['jump'])
    ui.record('12-E-empty', state, rowBindings=bindings)
    state = ui.type_draft('E', drafts['E'])
    require(state['empty'] and not state['markers'] and not state['jump'], 'Typing in E changed empty transcript state')
    for key, expected in (('A', a_reading), ('B', b_reading)):
        ui.choose(key)
        state = ui.settle(key, drafts[key])
        ui.record('13-' + key + '-after-E', state, retained=retained(state, expected))
    ui.choose('E')
    state = ui.settle('E', drafts['E'], lambda s: s['empty'] and not s['markers'] and not s['jump'])
    ui.record('14-E-draft-restored', state, counts=host.counts())
    proof['rollup'].update(emptySessionE=True, draftsRetained=True)

    proof['phase'] = 'deliberate-return-to-end'
    ui.choose('A')
    state = ui.settle('A', drafts['A'])
    retained(state, a_reading)
    ui.click(ui.jump_name)
    state = ui.tail('A', drafts['A'], 'A inactive arrival after B selection')
    ui.record('15-A-deliberate-return', state)
    proof['rollup']['deliberateReturnToEnd'] = True
    follow_text = '\n\n'.join('A follow line %03d growing native reply' % i for i in range(1, 33)) + '\n\nA FOLLOW STREAM END'
    stream(ui, host, proof, 'A-following-stream', follow_text, drafts['A'])
    state = ui.tail('A', drafts['A'], 'A FOLLOW STREAM END')
    ui.record('16-A-live-bottom-follow', state, counts=host.counts())
    host.ask('append', session='A', text='A subsequent tail visibly followed')
    state = ui.tail('A', drafts['A'], 'A subsequent tail visibly followed')
    proof['finalCounts'] = host.counts()
    ui.record('17-A-subsequent-tail', state, counts=proof['finalCounts'])
    require(proof['finalCounts']['pages'] == proof['baselineCounts']['pages'] + 1, 'Expected exactly one Qt older-page read')
    proof['rollup'].update(visibleBottomFollow=True, subsequentTailFollow=True, noPromptUploadOrModel=True)


def namespaces():
    current = {key: os.readlink('/proc/self/ns/' + key) for key in NAMESPACES}
    require(all(current[key] != os.environ['W4_OUTER_' + key.upper()] for key in NAMESPACES), 'Refusing an outer namespace')
    require(os.readlink('/proc/1/ns/pid') == current['pid'], 'Private procfs is required')
    return current


def prepare(args):
    require(Path.cwd() == ROOT and not any(key in os.environ for key in
            ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS')),
            'Only a fresh namespace may start the private desktop')
    namespaces()
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_CONFIG_DIRS', 'XDG_DATA_HOME', 'XDG_CACHE_HOME',
                'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'DSH_HOME', 'DSH_AGENTS_HOME'):
        path = Path(os.environ[key])
        require(path.is_relative_to(ROOT), 'Profile path escapes the private root')
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not any(path.iterdir()), 'Inherited user configuration in the private profile')
    Path('/tmp/.X11-unix').mkdir(mode=0o1777)
    Path('/tmp/.X11-unix').chmod(0o1777)
    os.execv('/usr/bin/dbus-run-session', ['dbus-run-session', '--', '/usr/bin/python3', '-B', __file__,
             '--app', str(args.app), '--runtime', str(args.runtime), '--artifacts', str(args.artifacts), '--worker'])


def worker(args):
    proof = {'feature': 'CHAT-READ-POS', 'status': 'failed', 'phase': 'isolation', 'stages': [], 'streams': {}, 'rollup': {}}
    redact = Redactor()
    ui = host = None
    try:
        current = namespaces()
        links = json.loads(_run('ip', '-j', 'link', 'show'))
        require(len(links) == 1 and links[0]['ifname'] == 'lo' and 'UP' in links[0]['flags'], 'Network is not private loopback-only')
        require(Path.cwd() == ROOT and not Path('/run/user').exists() and not Path('/root/.ssh').exists()
                and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY')
                and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'), 'Personal session access is forbidden')
        proof['isolation'] = {'namespaces': current, 'network': 'loopback-only', 'mounts': 'minimal-read-only-code',
                              'home': 'fresh-private-tmpfs', 'inheritedEnvironment': False, 'userConfigFilesBeforeLaunch': []}
        proof['identity'] = {'driverSha256': digest(Path(__file__)),
                             'hostSha256': digest(Path(__file__).with_name('read_position_host.mjs')),
                             'nodeSha256': digest(args.runtime / 'node_modules/node/bin/node')}
        with ExitStack() as stack:
            boot_display(stack, ROOT, isolated_socket_dir=True)
            proof['phase'] = 'native-host-ready'
            host = Host(args, proof, redact)
            stack.callback(host.close)
            ready = host.receive(timeout=45)
            require(ready.get('ready') is True and isinstance(ready.get('launchUrl'), str), 'Native Host readiness is missing')
            redact.launch(ready['launchUrl'])
            endpoint = urlsplit(ready['launchUrl'])
            require(endpoint.scheme == 'http' and endpoint.hostname == '127.0.0.1' and endpoint.port
                    and not endpoint.username and not endpoint.password, 'Host must use authenticated private loopback')
            cases = ready.get('sessions', {})
            require(set(cases) == {'A', 'B', 'E'} and all(isinstance(cases[k].get(field), str) and cases[k][field]
                    for k in cases for field in ('id', 'title')) and all(len({cases[k][field] for k in cases}) == 3
                    for field in ('id', 'title')), 'Native session identities are not distinct')
            require(ready.get('activeUserConfigs') == 0, 'Host loaded active user configuration')
            proof['sessions'], proof['activeUserConfigs'] = cases, ready['activeUserConfigs']
            proof['host'] = {'pid': host.main.pid, 'namespaces': {key: os.readlink(f'/proc/{host.main.pid}/ns/{key}') for key in NAMESPACES}}
            work = ROOT / 'ui'
            work.mkdir(mode=0o700)
            _private_environment(work)
            ui = Window(args, work, ready, proof, redact)
            lifetime = stack.enter_context(ExitStack())
            lifetime.callback(ui.close)
            try:
                proof['phase'] = 'shipping-window'
                ui.start()
                journey(ui, host, proof)
            except Exception:
                if ui.main and ui.main.poll() is None and ui.xid:
                    try:
                        save(args.artifacts / 'failure-state.json', ui.state() or ui.last, redact)
                        proof['failureScreen'] = ui.picture('failure')
                    except Exception as diagnostic:
                        proof['diagnosticError'] = {'type': type(diagnostic).__name__, 'message': redact(str(diagnostic))}
                        save(args.artifacts / 'last-readable-state.json', ui.last, redact)
                if host.pending is None and host.main.poll() is None:
                    try:
                        proof['failureCounts'] = host.counts()
                    except Exception as diagnostic:
                        proof['counterDiagnosticError'] = redact(str(diagnostic))
                raise
            proof['phase'] = 'clean-shutdown'
            lifetime.close()
            host.shutdown()
        proof.update(status='passed', phase='complete')
    except Exception as error:
        proof['error'] = {'type': type(error).__name__, 'message': redact(str(error))}
    finally:
        # URL-bearing readiness is never serialized; only the named synthetic sessions and measurements are retained.
        (args.artifacts / 'result.json').write_text(redact(json.dumps(proof, ensure_ascii=False, indent=2)) + '\n', encoding='utf-8')
    return 0 if proof['status'] == 'passed' else 1


def launch(args):
    require(args.app.is_file() and os.access(args.app, os.X_OK), '--app must be the shipping executable')
    with args.app.open('rb') as stream:
        require(stream.read(4) == b'\x7fELF', '--app must be an ELF, not a script or test harness')
    require(not args.artifacts.is_relative_to(args.runtime), 'Artifacts must not modify the runtime installation')
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix='read-position-', dir=args.artifacts))
    result_file = output / 'result.json'
    save(result_file, {'feature': 'CHAT-READ-POS', 'status': 'failed', 'phase': 'private-launcher'})
    print('CHAT-READ-POS artifacts:', output, flush=True)
    try:
        for name in ('bwrap', 'ip', 'dbus-run-session', 'dbus-daemon', 'Xvfb', 'openbox', 'xdotool', 'xprop', 'xwininfo', 'xdpyinfo', 'tesseract'):
            require(shutil.which(name, path='/usr/bin:/bin'), 'Missing private witness prerequisite: ' + name)
        node = args.runtime / 'node_modules/node/bin/node'
        require(node.is_file() and os.access(node, os.X_OK), 'Runtime must provide its installed Node executable')
        command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--clearenv']
        for name in ('usr', 'bin', 'sbin', 'lib', 'lib64'):
            path = Path('/') / name
            if path.is_symlink():
                command += ['--symlink', os.readlink(path), str(path)]
            elif path.is_dir():
                command += ['--ro-bind', str(path), str(path)]
        command += ['--dir', '/etc']
        for name in ('ld.so.cache', 'fonts', 'X11', 'dbus-1', 'passwd', 'group', 'localtime'):
            path = Path('/etc') / name
            if path.exists():
                command += ['--ro-bind', str(path.resolve()), str(path)]
        command += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
                    '--tmpfs', str(ROOT), '--chmod', '0700', str(ROOT), '--dir', '/app',
                    '--ro-bind', str(args.app), '/app/gxde-aios-desktop', '--dir', '/runtime', '--dir', '/tests',
                    '--dir', '/tests/attachments', '--dir', '/tests/window_turn', '--dir', '/translations']
        # Mount code, never the runtime's .env, user configs, checkout ancestors, personal home or system desktop sockets.
        for name in ('node_modules', 'packages', 'scripts', 'package.json'):
            path = args.runtime / name
            require(path.exists(), 'Runtime is missing ' + name)
            command += ['--ro-bind', str(path), '/runtime/' + name]
        manifest = args.runtime / 'gxde-host-runtime.json'
        if manifest.is_file():
            command += ['--ro-bind', str(manifest), '/runtime/' + manifest.name]
        tests = Path(__file__).resolve().parent
        for name in ('read_position_x11.py', 'read_position_host.mjs', 'attachments/desktop.py',
                     'attachments/verify.py', 'window_turn/ui.py'):
            path = tests / name
            require(path.is_file(), 'Missing witness helper: ' + name)
            command += ['--ro-bind', str(path), '/tests/' + name]
        command += ['--ro-bind', str(tests.parent / 'translations/gxde_desktop_en.ts'), '/translations/gxde_desktop_en.ts',
                    '--bind', str(output), '/artifacts', '--chdir', str(ROOT)]
        env = {'PATH': '/runtime/node_modules/node/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
               'HOME': '/work/home', 'USERPROFILE': '/work/home', 'DSH_HOME': '/work/dsh', 'DSH_AGENTS_HOME': '/work/agents',
               'XDG_CONFIG_HOME': '/work/config', 'XDG_CONFIG_DIRS': '/work/empty-config', 'XDG_DATA_HOME': '/work/data',
               'XDG_CACHE_HOME': '/work/cache', 'XDG_STATE_HOME': '/work/state', 'XDG_RUNTIME_DIR': '/work/run', 'TMPDIR': '/tmp',
               'CI': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
               'QT_QUICK_CONTROLS_STYLE': 'Fusion', 'QT_SCALE_FACTOR': '1', 'QT_FONT_DPI': '96', 'QT_ACCESSIBILITY': '1',
               'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'GTK_USE_PORTAL': '0', 'DSH_TELEMETRY_DISABLED': '1',
               'OTEL_SDK_DISABLED': 'true', 'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus',
               'NO_PROXY': 'localhost,127.0.0.1', 'W4_APP_SHA256': digest(args.app)}
        env.update({'W4_OUTER_' + key.upper(): os.readlink('/proc/self/ns/' + key) for key in NAMESPACES})
        for key, value in env.items():
            command += ['--setenv', key, value]
        command += ['--', '/usr/bin/python3', '-B', '/tests/read_position_x11.py', '--app', '/app/gxde-aios-desktop',
                    '--runtime', '/runtime', '--artifacts', '/artifacts', '--prepare']
        with (output / 'launcher.log').open('wb') as log:
            child = sp.Popen(command, cwd=output, env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'},
                             stdout=log, stderr=sp.STDOUT, start_new_session=True)
            try:
                child.wait(timeout=240)
            except sp.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
                raise AssertionError('Private witness exceeded its deadline; see retained stage diagnostics')
        result = json.loads(result_file.read_bytes())
        result['launcherExit'] = child.returncode
        save(result_file, result)
        require(child.returncode == 0 and result.get('status') == 'passed', 'Private witness failed; see result.json and stage diagnostics')
    except Exception as error:
        result = json.loads(result_file.read_bytes())
        result.update(status='failed', launcherError={'type': type(error).__name__, 'message': str(error)})
        save(result_file, result)
        print('CHAT-READ-POS failed:', output, file=sys.stderr)
        return 1
    print('CHAT-READ-POS passed:', output, flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'runtime', 'artifacts'):
        parser.add_argument('--' + name, type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare', action='store_true', help=argparse.SUPPRESS)
    mode.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    args.app, args.runtime = args.app.resolve(strict=True), args.runtime.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.prepare:
        prepare(args)
    return worker(args) if args.worker else launch(args)


if __name__ == '__main__':
    sys.exit(main())
