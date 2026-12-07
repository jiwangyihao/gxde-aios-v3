#!/usr/bin/env python3
"""A surviving disabled sidebar opener on the installed --chat entry.

run-isolated.sh --dialog-focus supplies the private X11 seat and ordinary Host.
Only XTEST changes Qt. EOF invokes the Host's existing orderly shutdown; native
business counts stop before shutdown. Later observations concern the client
only, and do not pretend a stopped Host can attest zero incoming requests.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import time
from types import SimpleNamespace

from PIL import Image, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _private_environment, _run
from attachments.verify import boot_display, line, require, stop
from d1_native_controls import _Witness
from window import APP, OUT, ROOT, bounds, contained, owned_window, until

SCREEN = (800, 600)
FOCUSABLE, FOCUSED = 1 << 11, 1 << 12
TEXT = 'org.a11y.atspi.Text'
MAIN = ('GXDE AIOS · Desktop workspace', 'GXDE AIOS · 桌面工作台')
DIALOG = ('New Chat conversation', 'New Code conversation', '新建 Chat 会话', '新建 Code 会话')
NEW = ('New conversation', '新建会话')
SEARCH = ('Search conversations or working directories', '搜索会话或工作目录')
FIELD = ('Host working directory (optional)', '主机工作目录（可留空）')
CANCEL = ('Cancel', '取消')
CONFIRM = ('Confirm', '确认')
SAMPLE_TEXT = '/work/host/project'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(node):
    return node.bus, node.path


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Scene:
    # The X11 window caption includes the application suffix; AT-SPI's owner
    # caption does not. Keep the existing complete owner-scoped walker.
    text = _Witness.text

    def __init__(self, app, access, result):
        self.app, self.access, self.result = app, access, result
        self.proof = SimpleNamespace(app=app, until=lambda probe, label: until(label, probe))
        self.main = until('native-chat-main', lambda: next(
            (x for title in MAIN if (x := owned_window(app.pid, title))), None), 15)
        self.main_title = _run('xdotool', 'getwindowname', self.main)
        require(os.path.samefile(Path('/proc') / str(app.pid) / 'exe', APP), 'wrong-desktop-binary')
        _run('xdotool', 'windowactivate', '--sync', self.main)
        _run('xdotool', 'windowsize', '--sync', self.main, *SCREEN)
        _run('xdotool', 'windowmove', '--sync', self.main, 0, 0)
        area = until('wrong-narrow-workbench-size', lambda: (
            box if (box := bounds(self.main)) == (0, 0, *SCREEN) else None))
        result.update(mainXid=self.main, mainTitle=self.main_title, mainBounds=area, inputs=[])

    def tree(self, title=None):
        if title is not None:
            title = title.removesuffix(' — ' + self.main_title).removesuffix(' – ' + self.main_title)
        return _Witness.tree(self, title)

    def key(self, xid, chord):
        require(self.app.poll() is None and _run('xdotool', 'getactivewindow') == xid
                and int(_run('xdotool', 'getwindowpid', xid)) == self.app.pid,
                'keyboard-focus-left-owned-window')
        self.result['inputs'].append({'window': xid, 'key': chord})
        _run('xdotool', 'key', '--clearmodifiers', chord)

    def named(self, labels, *, title=None, focused=False, enabled=None, value=None):
        for node in self.tree(title or self.main_title):
            if (node.name in labels and node.visible
                    and (enabled is None or node.enabled == enabled)
                    and (not focused or node.states & FOCUSED)
                    and (value is None or self.text(node).replace('\u2029', '\n').replace('\u2028', '\n') == value)):
                return node
        return None

    def tab_to(self, xid, title, labels):
        for _ in range(80):
            node = self.named(labels, title=title, focused=True, enabled=True)
            if node and contained(node.rect, bounds(xid)):
                return node
            self.key(xid, 'Tab')
            time.sleep(.02)
        raise AssertionError('keyboard-cannot-reach-' + labels[0])

    def type(self, xid, text):
        require(self.app.poll() is None and _run('xdotool', 'getactivewindow') == xid
                and int(_run('xdotool', 'getwindowpid', xid)) == self.app.pid,
                'typing-focus-left-owned-window')
        self.result['inputs'].append({'window': xid, 'type': text})
        _run('xdotool', 'type', '--clearmodifiers', '--delay', 0, '--', text)

    def capture(self, xid, name):
        area = bounds(xid)
        require(0 <= area[0] < area[2] <= SCREEN[0] and 0 <= area[1] < area[3] <= SCREEN[1],
                'native-window-outside-private-screen')
        path = OUT / name
        with ImageGrab.grab(bbox=area, xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
        return {'file': name, 'sha256': sha(path), 'bounds': area, 'pid': self.app.pid, 'xid': xid}

    def glyph(self, node, offset):
        return tuple(int(v) for v in self.access._call(node.bus, node.path, TEXT, 'GetCharacterExtents',
                     self.access.dbus.Int32(offset), self.access.dbus.UInt32(0)))

    def font(self, xid):
        node = self.named(FIELD, title=self.result['dialogTitle'], enabled=True, value=SAMPLE_TEXT)
        require(node and not node.states & FOCUSED, 'font-field-missing-or-caret-active')
        content = self.text(node)
        require(content == SAMPLE_TEXT, 'font-reference-text-changed')
        area = bounds(xid)
        require(contained(node.rect, area), 'font-field-outside-dialog')
        glyphs = [self.glyph(node, offset) for offset in range(6)]
        evidence = {'textSha256': text_hash(content), 'sample': content, 'nativeGlyphsScreen': glyphs,
                    'nativeGlyphStatus': 'available' if any(any(r) for r in glyphs) else 'unavailable-zero-rectangles',
                    'field': node.record(), 'windowBounds': area}
        self.result['font'] = evidence
        attributes, start, end = self.access._call(node.bus, node.path, TEXT, 'GetAttributes', self.access.dbus.Int32(0))
        evidence.update(textAttributes={str(k): str(v) for k, v in attributes.items()}, attributeRange=[int(start), int(end)])
        if evidence['nativeGlyphStatus'] == 'available':
            require(all(contained(rect, area) for rect in glyphs), 'native-font-extents-clipped')
        # Qt exposes zero glyph rectangles and no font attributes for this field.
        # Measure the same real ink in both processes, after keyboard focus has
        # moved to Confirm so neither the caret nor selection enters the sample.
        time.sleep(.05)  # Let the queued focus/caret paint reach this private X server.
        image = self.capture(xid, 'font-readout-' + str(self.result['requestedFontDpi']) + '.png')
        self.result['fontImage'] = image
        x, y, width, height = node.rect
        with Image.open(OUT / image['file']) as pixels:
            with pixels.crop((x-area[0], y-area[1], x-area[0]+width, y-area[1]+height)) as field:
                name = 'font-field-' + str(self.result['requestedFontDpi']) + '.png'
                field.save(OUT / name)
                with field.crop((3, 3, width-3, height-3)).convert('L') as interior:
                    background = interior.getpixel((interior.width-4, interior.height//2))
                    ink = interior.point(lambda value: 255 if abs(value-background) >= 80 else 0).getbbox()
                    require(ink and 0 < ink[0] < ink[2] < interior.width
                            and 0 < ink[1] < ink[3] < interior.height, 'field-ink-missing-or-clipped')
        evidence.update(inkImage=name, inkImageSha256=sha(OUT / name), backgroundGray=background,
                        contrastThreshold=80, inkRectInField=[ink[0]+3, ink[1]+3, ink[2]-ink[0], ink[3]-ink[1]],
                        inkWidthPx=ink[2]-ink[0], inkHeightPx=ink[3]-ink[1])
        return evidence

    def open_new_session(self):
        until('host-not-connected', lambda: self.named(('DSH connected', 'DSH 已连接')))
        if not self.named(SEARCH, enabled=True):
            self.tab_to(self.main, self.main_title, ('Conversation list', '会话列表'))
            self.key(self.main, 'space')
        search = until('sidebar-search-not-visible', lambda: self.named(SEARCH, enabled=True))
        choices = [n for n in self.tree(self.main_title) if n.name in NEW and n.visible]
        require(len(choices) == 1, 'sidebar-new-conversation-not-unique')
        opener = self.tab_to(self.main, self.main_title, NEW)
        require(identity(opener) == identity(choices[0]) and opener.states & FOCUSABLE
                and contained(opener.rect, bounds(self.main)), 'wrong-or-clipped-sidebar-opener')
        self.result.update(openerBefore=opener.record(), searchBefore=search.record(),
                           entry='--chat, Tab to Conversation list if needed, Space, Tab to sidebar New conversation, Space')
        self.result['openerImage'] = self.capture(self.main, 'opener-' + str(self.result['requestedFontDpi']) + '.png')
        self.key(self.main, 'space')
        xid = until('new-session-dialog-not-open', lambda: next(
            (x for title in DIALOG if (x := owned_window(self.app.pid, title))), None))
        require(xid != self.main and int(_run('xdotool', 'getwindowpid', xid)) == self.app.pid, 'wrong-dialog-owner')
        title = _run('xdotool', 'getwindowname', xid)
        self.result.update(dialogXid=xid, dialogTitle=title)
        until('new-session-path-not-focused', lambda: self.named(FIELD, title=title, focused=True, enabled=True, value=''))
        self.type(xid, SAMPLE_TEXT)
        until('unsubmitted-path-not-typed', lambda: self.named(FIELD, title=title, focused=True, value=SAMPLE_TEXT))
        self.result['openerWhileModal'] = self.original_state(opener)
        require(self.result['openerWhileModal']['classification'] == 'enabled',
                'modal-state-does-not-distinguish-business-disable')
        cancel = self.tab_to(xid, title, CANCEL)
        confirm = self.tab_to(xid, title, CONFIRM)
        self.result['reachableFooterBefore'] = {'cancel': cancel.record(), 'confirm': confirm.record()}
        self.result['font'] = self.font(xid)
        self.tab_to(xid, title, FIELD)
        self.result['geometryBefore'] = self.geometry(xid, title)
        return opener, xid, title

    def geometry(self, xid, title):
        area = bounds(xid)
        nodes = self.tree(title)
        headings = [n for n in nodes if n.role == 'heading' and n.visible]
        instructions = [n for n in nodes if n.visible and 'DSH' in n.name]
        field = self.named(FIELD, title=title, enabled=True, value=SAMPLE_TEXT)
        cancel = self.named(CANCEL, title=title, enabled=True)
        confirm = self.named(CONFIRM, title=title)
        require(headings and instructions and field and cancel and confirm, 'dialog-body-or-footer-not-observable')
        require(all(contained(n.rect, area) for n in (*headings, *instructions, field, cancel, confirm)),
                'dialog-body-or-footer-clipped')
        require(max(n.rect[1] + n.rect[3] for n in instructions) <= field.rect[1]
                and field.rect[1] + field.rect[3] <= min(cancel.rect[1], confirm.rect[1]), 'dialog-body-footer-overlap')
        a, b = cancel.rect, confirm.rect
        require(a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1], 'footer-buttons-overlap')
        require(0 <= area[0] < area[2] <= SCREEN[0] and 0 <= area[1] < area[3] <= SCREEN[1], 'dialog-outside-narrow-screen')
        return {'bounds': area, 'headings': [n.record() for n in headings],
                'instructions': [n.record() for n in instructions], 'field': field.record(),
                'cancel': cancel.record(), 'confirm': confirm.record()}

    def original_state(self, opener):
        current = next((n for n in self.tree(self.main_title) if identity(n) == identity(opener)), None)
        if current is None:
            return {'classification': 'absent-not-proven-disabled', 'identity': list(identity(opener))}
        require(current.name == opener.name and current.parent == opener.parent, 'original-accessible-identity-reused')
        state = 'hidden' if not current.visible else 'enabled' if current.enabled else 'disabled'
        return {'classification': state, 'control': current.record()}

    def session_rows(self):
        return sorted(n.name for n in self.tree(self.main_title) if n.visible
                      and n.name.startswith(('Open conversation: ', '打开会话：')))

    def returned_focus(self, opener):
        require(_run('xdotool', 'getactivewindow') == self.main, 'return-activated-different-window')
        def settled():
            nodes = self.tree(self.main_title)
            by_path = {n.path: n for n in nodes}
            focused_ancestors = set()
            for node in nodes:
                if not node.states & FOCUSED:
                    continue
                parent = node.parent
                while parent in by_path and parent not in focused_ancestors:
                    focused_ancestors.add(parent)
                    parent = by_path[parent].parent
            focused = [n for n in nodes if n.states & FOCUSED and n.states & FOCUSABLE
                       and n.path not in focused_ancestors]
            sample = [n.record() for n in nodes if n.states & FOCUSED or n.name in SEARCH]
            observations = self.result.setdefault('returnedFocusObservations', [])
            if not observations or observations[-1] != sample:
                observations.append(sample)
            return focused if len(focused) == 1 else None
        focused = until('no-unique-returned-keyboard-control', settled)
        node = focused[0]
        require(identity(node) != identity(opener) and node.enabled and node.visible
                and contained(node.rect, bounds(self.main)), 'returned-focus-is-not-a-live-owned-control')
        xid = _run('xdotool', 'getwindowfocus')
        require(int(_run('xdotool', 'getwindowpid', xid)) == self.app.pid, 'native-focus-left-owned-process')
        return {'control': node.record(), 'activeXid': self.main, 'focusXid': xid, 'pid': self.app.pid}

    def reject(self, xid, title, chord='Escape'):
        self.key(xid, chord)
        until('rejection-did-not-close-new-session', lambda: not owned_window(self.app.pid, title))
        until('rejection-did-not-return-same-window', lambda: _run('xdotool', 'getactivewindow') == self.main)


def exercise(report, stack):
    require(Path.cwd() == ROOT and not any(k in os.environ for k in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY'))
            and {name for _, name in socket.if_nameindex()} == {'lo'}, 'private-loopback-seat-required')
    for ns in ('mnt', 'pid', 'net'):
        require(os.readlink('/proc/self/ns/' + ns) != os.environ['QUEUE_OUTER_' + ns.upper()], 'private-namespace-required')
    report.update(screen=SCREEN, desktopSha256=sha(APP),
                  scope='fixed sidebar opener disabled by orderly owned Host exit; caller also restores search focus')
    host_home = ROOT / 'host'; host_home.mkdir(mode=0o700)
    host = sp.Popen(['/runtime/node_modules/node/bin/node', str(Path(__file__).with_name('host.mjs')), '/runtime', '--dialog-focus'],
                    cwd=host_home, env=dict(os.environ, HOME=str(host_home), USERPROFILE=str(host_home),
                    DSH_HOME=str(host_home / 'dsh'), DSH_AGENTS_HOME=str(host_home / 'agents')),
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, bufsize=0)
    def finish(process, result):
        result['cleanupRequired'] = process.poll() is None
        stop(process)
        result['exit'] = process.returncode
    report['host'] = {'pid': host.pid}
    stack.callback(finish, host, report['host'])
    ready = json.loads(line(host.stdout.fileno(), 30))
    require(ready.get('ready') is True, 'native-host-start-' + str(ready.get('stage', 'unknown')))
    initial = ready['items']
    report.update(initial=initial, sessionId=ready['sessionId'], nativeCheckpoints=[])

    def read_snapshot(phase, *, final=False):
        snap = json.loads(line(host.stdout.fileno(), 8))
        report['nativeCheckpoints'].append({'phase': phase, 'snapshot': snap})
        require(snap.get('listenerOpen') is True, 'native-listener-not-live-at-count-boundary')
        require(not snap['writes'] and snap['prompts'] == snap['inference'] == snap['tools'] == 0,
                'unexpected-client-http-or-model-tool-activity')
        require(snap['items'] == initial and snap['native'] == {
            'createdSessions': 0, 'inboxSplices': 0, 'userMessages': 0, 'turnStarts': 0},
            'unexpected-native-creation-or-message-activity')
        require(bool(snap.get('finalBeforeShutdown')) == final, 'wrong-native-observation-boundary')
        return snap

    def observe(phase):
        require(host.poll() is None, 'native-host-exited-before-observation')
        host.stdin.write(b'observe\n'); host.stdin.flush()
        return read_snapshot(phase)

    observe('before-qt')
    boot_display(stack, ROOT, isolated_socket_dir=True, screen_size=SCREEN)
    _private_environment(ROOT)
    require(tuple(map(int, _run('xdotool', 'getdisplaygeometry').split())) == SCREEN, 'wrong-private-display-size')
    report['xvfbPid'] = int(os.environ['GXDE_ATTACHMENT_XVFB_PID'])
    report['processes'] = []
    for dpi in (96, 144):
        result = {'requestedFontDpi': dpi, 'scaleFactor': 1, 'profile': '/work/desktop-' + str(dpi)}
        report['processes'].append(result)
        report['stage'] = 'font-reference' if dpi == 96 else 'large-new-session-open'
        with ExitStack() as case_stack:
            app = sp.Popen([str(APP), '--data-dir', result['profile'], '--chat'], cwd=ROOT,
                           env=dict(os.environ, GXDE_DSH_LAUNCH_URL=ready['launchUrl'], QT_FONT_DPI=str(dpi),
                                    QT_SCALE_FACTOR='1', QT_ENABLE_HIGHDPI_SCALING='0'),
                           stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            result.update(pid=app.pid, argv=[str(APP), '--data-dir', result['profile'], '--chat'])
            case_stack.callback(finish, app, result)
            access = _Accessibility(); case_stack.callback(access.close)
            scene = Scene(app, access, result)
            opener, xid, title = scene.open_new_session()
            result['openedImage'] = scene.capture(xid, 'font-' + str(dpi) + '.png')
            observe('new-session-open-' + str(dpi))
            if dpi == 96:
                scene.tab_to(xid, title, CANCEL)
                result['rejection'] = 'focused Cancel, Space'
                scene.reject(xid, title, 'space')
                observe('font-reference-rejected')
            else:
                reference, actual = report['processes'][0]['font'], result['font']
                report['fontComparison'] = {'referencePid': report['processes'][0]['pid'], 'largePid': app.pid,
                    'referenceInkPx': [reference['inkWidthPx'], reference['inkHeightPx']],
                    'largeInkPx': [actual['inkWidthPx'], actual['inkHeightPx']],
                    'method': 'same unselected field text, native pixel ink; empty AT-SPI glyphs/attributes retained; no point-size inference'}
                require(actual['textSha256'] == reference['textSha256']
                        and actual['backgroundGray'] == reference['backgroundGray']
                        and report['processes'][0]['mainBounds'] == result['mainBounds']
                        and actual['inkHeightPx'] >= 1.25 * reference['inkHeightPx']
                        and actual['inkWidthPx'] >= 1.25 * reference['inkWidthPx'], 'requested-large-font-not-observed')
                report['stage'] = 'orderly-owned-host-exit'
                observe('last-command-before-eof')
                host.stdin.close()  # The original fixture's normal shutdown path.
                read_snapshot('final-before-stock-shutdown', final=True)
                report['host']['exit'] = host.wait(timeout=12)
                require(report['host']['exit'] == 0, 'unclean-host-exit')
                report['postShutdownBoundary'] = {
                    'nativeCounters': 'end at final-before-stock-shutdown, not after the disconnected client actions',
                    'clientOnly': 'same surviving disabled opener, disabled Confirm, Esc closure, search input and visible session rows',
                    'notClaimed': 'zero network sends after Host exit, server-side rejection or post-exit business readback'}
                def disabled_opener():
                    state = scene.original_state(opener)
                    result['openerAfterShutdown'] = state
                    return state if state['classification'] == 'disabled' else None
                until('same-opener-not-observably-disabled', disabled_opener)
                require(contained(result['openerAfterShutdown']['control']['rect'], bounds(scene.main)), 'disabled-opener-outside-main')
                until('confirm-not-observably-disabled', lambda: scene.named(CONFIRM, title=title, enabled=False))
                result['geometryAfterShutdown'] = scene.geometry(xid, title)
                result['disabledImage'] = scene.capture(xid, 'large-disabled-opener.png')
                result['disabledOwnerImage'] = scene.capture(scene.main, 'large-disabled-owner.png')
                result['rowsAfterShutdown'] = scene.session_rows()
                scene.tab_to(xid, title, CANCEL)
                scene.tab_to(xid, title, FIELD)
                report['stage'] = 'escape-disabled-opener'
                result['rejection'] = 'Escape while unsubmitted path field focused'
                scene.reject(xid, title)
                result['returnedImage'] = scene.capture(scene.main, 'large-returned-focus.png')
                result['returnedFocus'] = scene.returned_focus(opener)
                returned = result['returnedFocus']['control']
                require(returned['name'] in SEARCH and (returned['bus'], returned['path']) == (
                    result['searchBefore']['bus'], result['searchBefore']['path']), 'caller-did-not-return-live-search')
                require(not any(owned_window(app.pid, name) for name in DIALOG), 'escape-reopened-new-session')
                require(scene.session_rows() == result['rowsAfterShutdown'], 'escape-created-a-visible-local-session')
                # No activation, focus assignment or Tab repair intervenes here.
                # Typing in the returned search demonstrates actual editability;
                # it is client evidence only, not a claim of Host non-receipt.
                query = 'focus-no-such-synthetic-session'
                scene.type(scene.main, query)
                edited = until('returned-search-not-editable', lambda: scene.named(SEARCH, focused=True, enabled=True, value=query))
                result['returnedControlAction'] = {'typed': query, 'control': edited.record(),
                                                   'filteredRows': scene.session_rows()}
                scene.key(scene.main, 'ctrl+a'); scene.key(scene.main, 'BackSpace')
                until('returned-search-could-not-clear', lambda: scene.named(SEARCH, focused=True, value=''))
                until('search-did-not-restore-client-rows', lambda: scene.session_rows() == result['rowsAfterShutdown'])
                require(not any(owned_window(app.pid, name) for name in DIALOG), 'subsequent-input-reopened-new-session')
                result['openerAfterInput'] = scene.original_state(opener)
                require(result['openerAfterInput']['classification'] == 'disabled', 'old-opener-became-enabled-offline')
                require(host.poll() == 0, 'owned-host-restarted-or-changed-exit')
            report['stage'] = 'qt-shutdown-' + str(dpi)
            scene.key(scene.main, 'alt+F4')
            result['exit'] = app.wait(timeout=8)
            require(result['exit'] == 0, 'unclean-qt-exit')
            if dpi == 96:
                observe('after-font-reference-exit')
    report.update(status='passed', stage='complete')


if __name__ == '__main__':
    report = {'status': 'failed', 'stage': 'startup'}
    try:
        os.umask(0o077)
        with ExitStack() as stack:
            exercise(report, stack)
    except Exception as error:
        report['error'] = str(error)[:220] if isinstance(error, AssertionError) else type(error).__name__
    (OUT / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(report['stage'], report['status'], report.get('error', ''))
    sys.exit(0 if report['status'] == 'passed' else 1)
