#!/usr/bin/env python3
"""Installed Portal: remove a keyboard preview's opener through an admitted peer.

Only XTEST keys/pointer and the shipping single-instance --portal entry drive Qt.
AT-SPI, X11 and the existing passive host witness observe; none mutate QML state.
Select either real Close-button Space or the WM close shortcut in run-isolated.sh.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED
from attachments.verify import line, require
from portal_popup_x11 import PORTAL, WindowAccessibility, same_caption
from portal_single_writer import desktop as w, remove_ack_x11 as ack
from portal_single_writer.manual_frame_input import FrameInput
from portal_single_writer.manual_frame_x11 import (
    ACCESSIBLE, COMPONENT, FOCUSED, PROPERTIES, TEXT, Journey as FrameJourney,
    inside, node_record, safe_error,
)
from portal_single_writer.result_surface_pixels import _foreground

SCENES = ('dialog-focus-close', 'dialog-focus-wm-close')
FOCUSABLE = 1 << 11
PREVIEW, BODY, CLOSE = '暂存内容预览', '原始文本', '关闭预览'
PASTE, PIN = '粘贴原始图片、文件或文本', '固定传送门面板'
NOTE_NAME = 'W1 F136 focus note'
NOTE = NOTE_NAME + '\nOwned note: TARGET-1406.\n仅自有合成文本。\nEND-1406'
GUARD_NAME = 'W1-F136-retained-guard.bin'


class Input(FrameInput):
    def key(self, sequence):
        # The shared frame-resize driver activates Portal before each key. That
        # would both bypass a real modal and mask this regression. Keep its
        # private-seat/owner checks, but deliver only to the existing native focus.
        row = self._observe()
        self._check(row)
        self._idle(row)
        focus = self.native.snapshot()
        require(focus['focusPid'] == self.pid, 'Keyboard input is not owned by the installed application')
        keys = sequence.split() if isinstance(sequence, str) else list(sequence)
        self._record('key-existing-focus', sequence=keys, nativeFocus=focus)
        self.commands.run('xdotool', 'key', '--clearmodifiers', '--delay', 40, *keys)
        self._record('key-released', **self._observe())


class Journey(FrameJourney):
    def __init__(self, proof, report):
        super().__init__(proof, report)
        self.peer = None
        self.inputs = []
        self.preview_xid = None

    def nodes(self, role=None, *, title=PORTAL):
        return self.accessibility.in_window(self.app.pid, title, role=role)

    def find(self, name, interface='Action', *, title=PORTAL):
        def lookup():
            matches = [node for node in self.nodes(title=title) if node.name == name
                       and node.visible and (interface is None or interface in node.interfaces)
                       and (interface != 'Action' or (node.enabled and node.states & FOCUSABLE
                                                     and 'Text' not in node.interfaces))]
            require(len(matches) <= 1, 'Ambiguous real control: ' + name)
            return matches[0] if matches else None
        return self.wait('visible control ' + name, lookup)

    def reference(self, name, interface, *, title=PORTAL):
        if title == PORTAL:
            return super().reference(name, interface)
        root = self.accessibility._root(self.app.pid)
        require(root is not None, 'The installed process has no accessible root')
        call = self.accessibility._call
        roots = [(str(bus) or root[0], str(path))
                 for bus, path in call(*root, ACCESSIBLE, 'GetChildren')]
        owners = [ref for ref in roots if same_caption(
            str(call(*ref, PROPERTIES, 'Get', ACCESSIBLE, 'Name')), title)]
        require(len(owners) == 1, 'Missing or ambiguous real preview window')
        pending, seen, matches = [(owners[0], [])], set(), []
        while pending:
            ref, ancestors = pending.pop()
            if ref in seen or ref[1].endswith('/null'):
                continue
            seen.add(ref)
            require(len(seen) < 2500, 'Unexpectedly large accessible preview')
            interfaces = {str(value).rsplit('.', 1)[-1]
                          for value in call(*ref, ACCESSIBLE, 'GetInterfaces')}
            if str(call(*ref, PROPERTIES, 'Get', ACCESSIBLE, 'Name')) == name and interface in interfaces:
                matches.append((ref, ancestors))
            pending.extend(((str(bus) or ref[0], str(path)), [*ancestors, ref])
                           for bus, path in call(*ref, ACCESSIBLE, 'GetChildren'))
        require(len(matches) == 1, 'Missing or ambiguous preview object: ' + name)
        return matches[0]

    def window_id(self, title):
        pattern = '^' + re.escape(title) + r'( [—–] .*)?$'
        windows = self.commands.text('xdotool', 'search', '--all', '--onlyvisible', '--pid', self.app.pid,
                                     '--name', pattern, allowed=(0, 1)).split()
        require(len(windows) <= 1, 'Duplicate installed windows: ' + title)
        return windows[0] if windows else None

    def geometry(self, xid):
        raw = self.commands.text('xwininfo', '-id', xid)
        require('Map State: IsViewable' in raw, 'Measured native client is not mapped')
        rect = [int(re.search(r'^\s*' + label + r':\s*(-?\d+)', raw, re.M)[1]) for label in
                ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        require(int(self.commands.text('xdotool', 'getwindowpid', xid)) == self.app.pid,
                'Measured native window belongs to another process')
        require(inside(rect, [0, 0, *self.screen]), 'Native window escapes the narrow private display')
        return rect

    def launch(self, dpi=144):
        self.phase('launch-installed-portal')
        self.accessibility = WindowAccessibility()
        app = Path(os.environ['W3_APP'])
        require(app.parent == Path('/mnt/installation/bin') and app.is_file(),
                'The scene requires a read-only installation, not a test QML window')
        self.screen = list(map(int, self.commands.text('xdotool', 'getdisplaygeometry').split()))
        expected_screen = [800, 600] if self.report['scene'] == SCENES[0] else [760, 620]
        require(self.screen == expected_screen and os.environ['QT_SCALE_FACTOR'] == '1',
                'Unexpected private display geometry or DPR configuration')
        if self.host is None:
            self.host = w.Host(self.proof.children, 'present', 1,
                               env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
            self.proof.hosts.append(self.host)
            require(self.host.initial['snapshot']['revision'] == 0
                    and self.host.initial['snapshot']['items'] == [] and not w.business_storage(),
                    'Dialog scene must begin with an empty private service')
        before = len(self.host.observe('before-native-attachment')['requests'])
        self.env = dict(os.environ, GXDE_DSH_LAUNCH_URL=self.host.launch_url,
                        LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LANGUAGE='zh_CN',
                        QT_FONT_DPI=str(dpi), QT_AUTO_SCREEN_SCALE_FACTOR='0', QT_ENABLE_HIGHDPI_SCALING='0')
        self.app = self.proof.children.start([app, '--portal'], env=self.env)
        require((Path('/proc') / str(self.app.pid) / 'exe').resolve() == app,
                'The launched process is not the chosen installed application')
        self.report['application'] = w.file_record(app, app.parent)
        self.xid = self.wait('installed Portal native window', lambda: self.window_id(PORTAL), 20)
        self.input = Input(self.app.pid, self.xid, self.report)
        self.commands.run('xdotool', 'windowsize', '--sync', self.xid, self.screen[0] - 40, self.screen[1] - 40,
                          'windowmove', '--sync', self.xid, 20, 20, 'windowactivate', '--sync', self.xid)
        wanted = [20, 20, self.screen[0] - 40, self.screen[1] - 40]
        self.wait('actual narrow Portal client', lambda: self.geometry(self.xid) == wanted)
        self.find(PASTE)
        def attached():
            view = self.host.observe('native-attachment')
            return view if any(row['status'] == 200 and row['order'] > before for row in ack.gets(view)) else None
        self.wait('authenticated native staging read', attached, 20)
        env = dict(entry.split(b'=', 1) for entry in
                   (Path('/proc') / str(self.app.pid) / 'environ').read_bytes().split(b'\0') if b'=' in entry)
        display = {'nativePixels': self.screen, 'portalClient': self.geometry(self.xid), 'pid': self.app.pid,
                   'processQtEnvironment': {key: env[key.encode()].decode() for key in
                       ('QT_FONT_DPI', 'QT_SCALE_FACTOR', 'QT_QPA_PLATFORM', 'QT_ENABLE_HIGHDPI_SCALING')}}
        self.report.setdefault('displays', []).append(display)
        require(display['processQtEnvironment']['QT_FONT_DPI'] == str(dpi),
                'The actual installed process did not receive its private font setting')
        if self.peer is None:
            self.peer = ack.Peer(self.host)

    def stage(self):
        self.phase('stage-owned-target-and-guard')
        originals = w.OUTPUT / 'originals'
        originals.mkdir(mode=0o700)
        guard, note = originals / GUARD_NAME, originals / 'target.txt'
        guard.write_bytes(b'W1 F136 GUARD - never remove\n' + bytes(range(64)))
        note.write_bytes(NOTE.encode('utf-8'))
        for path, mode in ((guard, '--offer-file'), (note, '--offer-text')):
            before = w.file_record(path, w.OUTPUT)
            self.inputs.append((path, before))
            child = self.proof.children.start([os.environ['W3_CLIPBOARD'], mode, path], env=self.env, protocol=True)
            try:
                require(line(child.stdout.fileno(), 5) == 'ready', 'Private clipboard producer did not own its selection')
                self.input.click(self.find(PASTE), self.window())
                def committed():
                    snapshot = self.host.observe('clipboard-stage-receipt')['snapshot']
                    matches = [item for item in snapshot['items'] if
                               (item['kind'] == 'text' and item.get('text') == NOTE if mode == '--offer-text'
                                else item['kind'] == 'file' and item['name'] == GUARD_NAME)]
                    require(len(matches) <= 1, 'Owned clipboard item has ambiguous stable identity')
                    return matches[0] if matches else None
                item = self.wait('owned clipboard item in admitted snapshot', committed)
                self.find('选择 ' + item['name'])
            finally:
                code = self.proof.children.terminate(child, 'owned-clipboard-offer-complete')
                require(code in (0, -15), 'Owned clipboard producer had an unexpected exit')
        view = self.host.observe('staged-fixtures')
        snapshot = view['snapshot']
        require(snapshot['revision'] == 2 and len(snapshot['items']) == 2, 'Exactly two owned items must be staged')
        self.target, self.guard = snapshot['items']
        require(self.target['kind'] == 'text' and self.target['name'] and self.target['text'] == NOTE
                and self.target['name'] != self.guard['name'],
                'The actual Portal text does not identify the owned target')
        require(self.guard['kind'] == 'file' and self.guard['name'] == GUARD_NAME
                and self.guard['blob'] == {'sha256': self.inputs[0][1]['sha256'],
                                           'byteLength': self.inputs[0][1]['byteLength']}
                and self.target['id'] != self.guard['id'], 'The distinguishable guard is not the owned original')
        self.scope = snapshot['scope']
        self.store = w.PROFILE / 'dsh/gxde/portal/hosts' / w.digest(self.scope['hostId'].encode())
        self.guard_blob = w.file_record(self.store / 'blobs' / self.guard['blob']['sha256'], self.store)
        self.report['itemIdentity'] = {'target': self.target, 'guard': self.guard,
                                      'binding': 'Unique preview-button/row name and exact preview text mapped to the admitted snapshot ID.'}
        self.audit('staged', removed=False)

    def audit(self, phase, *, removed):
        view = self.host.observe(phase)
        snapshot = view['snapshot']
        expected = [self.guard] if removed else [self.target, self.guard]
        require(snapshot['scope'] == self.scope and snapshot['revision'] == (3 if removed else 2)
                and snapshot['items'] == expected, 'Unexpected authoritative item ID, revision, content or guard change')
        require(view['carrier']['status'] == 200 and view['carrier']['body'] == {'ok': True, 'snapshot': snapshot},
                'Admitted route and registered service disagree')
        disk = json.loads((self.store / 'index.json').read_text())
        require(disk['buckets'] == [snapshot], 'Durable service read differs from the admitted snapshot')
        writes = ack.mutations(view)
        require([(row['op'], row['expectedRevision'], row['status']) for row in writes] ==
                [('stage', 0, 200), ('stage', 1, 200)], 'Preview/close/focus issued an unexpected Qt business write')
        peers = ack.mutations(view, 'peer')
        require(len(peers) == int(removed) and not ack.mutations(view, 'observer'), 'An unintended independent writer acted')
        if removed:
            require(peers[0]['op'] == 'remove' and peers[0]['itemIds'] == [self.target['id']]
                    and peers[0]['expectedRevision'] == 2 and peers[0]['status'] == 200,
                    'Deletion was not the independent consumer’s one exact-ID acknowledged request')
            require(peers[0]['connection'] not in {row['connection'] for row in ack.route_rows(view, 'qt')},
                    'The independent consumer shared Qt’s transport connection')
        require(view['modelRequests'] == 0, 'The preview journey prepared a model request')
        require(w.file_record(self.store / 'blobs' / self.guard['blob']['sha256'], self.store) == self.guard_blob,
                'The guard original changed bytes, identity, mode or mtime')
        for path, before in self.inputs:
            require(w.file_record(path, w.OUTPUT) == before, 'An owned input changed')
        self.report['checkpoints'].append({'phase': phase, 'snapshot': snapshot,
                                           'qtWrites': writes, 'peerWrites': peers, 'qtReads': ack.gets(view),
                                           'storage': w.business_storage()})
        return view

    @staticmethod
    def text_pixels(image, rect):
        # Reuse the existing contrast-ink mask; exclude the field's focus border.
        # Ignore one-pixel caret rows, not text. Preserve only measurements of
        # the raw screenshot, never synthesize glyph extents or point sizes.
        x, y, width, height = rect
        x, y, width, height = x + 4, y + 4, width - 8, height - 8
        with image.crop((x, y, x + width, y + height)) as body:
            contrast, ink = _foreground(body, 'light')
        rows, view = [], memoryview(ink)
        for row in range(height):
            start, end = row * width, (row + 1) * width
            if sum(view[start:end]) < 4:
                continue
            left = x + ink.find(b'\x01', start, end) - start
            right = x + ink.rfind(b'\x01', start, end) - start + 1
            if rows and rows[-1][1] + rows[-1][3] == y + row:
                prior = rows[-1]
                right = max(right, prior[0] + prior[2])
                prior[0] = min(left, prior[0])
                prior[2], prior[3] = right - prior[0], prior[3] + 1
            else:
                rows.append([left, y + row, right - left, 1])
        return {'cropScreen': [x, y, width, height], 'inkBandsScreen': rows,
                'lineAdvancePx': [b[1] - a[1] for a, b in zip(rows, rows[1:])], 'contrast': contrast}

    def capture_state(self, phase, **fields):
        self.commands.run('xdotool', 'mousemove', self.screen[0] - 2, self.screen[1] - 2)
        portal_nodes, preview_nodes = self.nodes(), self.nodes(title=PREVIEW)
        observation = {'phase': phase, 'pid': self.app.pid, 'portalXid': self.xid,
                       'portalClient': self.geometry(self.xid), 'previewXid': self.window_id(PREVIEW),
                       'nativeFocus': self.commands.text('xdotool', 'getwindowfocus'),
                       'portalNodes': [node_record(node) for node in portal_nodes],
                       'previewNodes': [node_record(node) for node in preview_nodes], **fields}
        w.encoded(observation)
        path = w.OUTPUT / (phase + '-screen.png')
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
            image.save(path)
            if 'previewGeometry' in observation:
                geometry = observation['previewGeometry']
                geometry['font']['raster'] = self.text_pixels(image, geometry['body']['rect'])
        observation['screen'] = {'file': path.name, 'sha256': w.digest(path.read_bytes()), 'rect': [0, 0, *self.screen]}
        w.save(w.OUTPUT / (phase + '-ui.json'), observation)
        self.report['steps'].append(observation)
        return observation

    def preview_geometry(self, phase):
        body = self.find(BODY, 'Text', title=PREVIEW)
        close = self.find(CLOSE, title=PREVIEW)
        note = self.find('在本机查看原始内容。', 'Text', title=PREVIEW)
        require(body.text.replace('\u2029', '\n') == NOTE, 'Preview opened the wrong stable item or changed its text')
        self.preview_xid = self.wait('real preview native window', lambda: self.window_id(PREVIEW))
        client = self.geometry(self.preview_xid)
        properties = self.commands.text('xprop', '-id', self.preview_xid, 'WM_TRANSIENT_FOR', '_NET_WM_WINDOW_TYPE')
        parent = re.search(r'WM_TRANSIENT_FOR\(WINDOW\): window id # (0x[0-9a-fA-F]+)', properties)
        require(parent and int(parent[1], 16) == int(self.xid), 'Preview does not belong to the same native Portal')
        require(inside(body.rect, client) and inside(note.rect, client) and inside(close.rect, client)
                and body.rect[1] + body.rect[3] <= note.rect[1]
                and note.rect[1] + note.rect[3] <= close.rect[1],
                'The actual body, explanatory footer or Close control is clipped or overlapping')
        ref, ancestors = self.reference(BODY, 'Text', title=PREVIEW)
        call, dbus = self.accessibility._call, self.accessibility.dbus
        attributes, start, end = call(*ref, TEXT, 'GetAttributeRun', dbus.Int32(0), dbus.Boolean(True))
        attributes = {str(key): str(value) for key, value in attributes.items()}
        w.save(w.OUTPUT / (phase + '-font.json'), {
            'accessible': list(ref), 'attributes': attributes, 'range': [int(start), int(end)],
            'body': node_record(body), 'nativeClient': client, 'requestedProcessFontDpi': self.env['QT_FONT_DPI']})
        clips = []
        for ancestor in ancestors:
            role = str(call(*ancestor, ACCESSIBLE, 'GetRoleName'))
            if role in ('scroll pane', 'viewport'):
                rect = list(map(int, call(*ancestor, COMPONENT, 'GetExtents', dbus.UInt32(0))))
                clips.append({'role': role, 'rect': rect})
        measured = self.capture_state(phase, previewGeometry={
            'client': client, 'nativeProperties': properties, 'body': node_record(body),
            'footer': node_record(note), 'close': node_record(close), 'ancestorClips': clips,
            'font': {'attributes': attributes, 'range': [int(start), int(end)],
                     'textSha256': w.digest(NOTE.encode()), 'pid': self.app.pid},
            'targetId': self.target['id']})
        bands = measured['previewGeometry']['font']['raster']['inkBandsScreen']
        require(len(bands) == len(NOTE.split('\n')), 'The raw body screenshot does not show all four original text lines')
        require(all(inside(band, body.rect) and inside(band, client) and band[1] + band[3] <= note.rect[1]
                    and all(inside(band, clip['rect']) for clip in clips) for band in bands),
                'Actual text ink is clipped by the native body, its viewport or the footer')
        return measured

    def font_reference(self):
        self.phase('measure-default-font-reference')
        self.tab_to('预览 ' + self.target['name'])
        self.input.key('space')
        measured = self.preview_geometry('font-reference-96')
        self.report['fontReference'] = measured['previewGeometry']['font']
        self.input.key('Escape')
        self.wait('reference preview closes', lambda: self.window_id(PREVIEW) is None)
        self.audit('font-reference-no-business-write', removed=False)
        self.close_app()

    def run_dialog(self):
        self.phase('keyboard-open-real-preview')
        opener_name = '预览 ' + self.target['name']
        presses = self.tab_to(opener_name)
        opener = self.find(opener_name)
        ref, _ = self.reference(opener_name, 'Action')
        self.report['opener'] = {'targetId': self.target['id'], 'tabPresses': presses,
                                 'accessible': list(ref), 'control': node_record(opener)}
        require(opener.states & FOCUSED and opener.enabled, 'The actual target preview button lacks usable keyboard focus')
        self.visible(opener, body=True)
        self.capture_state('opener-before-open', opener=self.report['opener'])
        self.input.key('space')
        self.find(BODY, 'Text', title=PREVIEW)
        measured = self.preview_geometry('preview-before-delete')['previewGeometry']['font']
        reference = self.report['fontReference']
        self.report['fontComparison'] = {'reference': reference, 'large': measured,
                                        'method': 'Same text, control and light theme: raw screenshot ink heights and line advances at 96/144 DPI; no inferred point size.'}
        require(measured['pid'] != reference['pid'] and measured['textSha256'] == reference['textSha256']
                and all(large[3] >= 1.25 * small[3] for small, large in zip(
                    reference['raster']['inkBandsScreen'], measured['raster']['inkBandsScreen']))
                and all(large >= 1.25 * small for small, large in zip(
                    reference['raster']['lineAdvancePx'], measured['raster']['lineAdvancePx'])),
                'The actual installed preview did not render the requested larger text')
        require(self.find(BODY, 'Text', title=PREVIEW).states & FOCUSED,
                'Keyboard-opened textual preview did not receive focus in its actual body')
        openers = [node for node in self.nodes() if node.name == opener_name and 'Action' in node.interfaces
                   and 'Text' not in node.interfaces]
        require(len(openers) == 1 and self.reference(opener_name, 'Action')[0] == ref,
                'The original opener changed before the independent deletion')
        self.report['openerWhileModal'] = node_record(openers[0])
        self.audit('preview-open-no-write', removed=False)

        self.phase('independent-consumer-removes-target')
        before = self.peer.request()
        require(before['revision'] == 2 and before['items'] == [self.target, self.guard], 'Peer read a different list')
        final = self.peer.request({'op': 'remove', 'expectedRevision': 2, 'itemIds': [self.target['id']]})
        require(final['revision'] == 3 and final['items'] == [self.guard], 'Peer deletion lacks its real committed receipt')
        w.save(w.OUTPUT / 'peer-remove-receipt.json', {'actor': 'independent authenticated Peer', 'snapshot': final})
        removed = self.audit('peer-remove-acknowledged', removed=True)
        order = ack.mutations(removed, 'peer')[0]['order']
        # The stock client does not subscribe to external writes. Its registered
        # single-instance entry calls present()->refreshAvailability(); do not
        # simulate this by invoking a QML method or bypassing the modal with clicks.
        activation = self.proof.children.start([os.environ['W3_APP'], '--portal'], env=self.env)
        require(self.proof.children.finish(activation, 'installed-portal-refresh-entry', timeout=8) == 0,
                'The shipping single-instance activation did not acknowledge refresh')
        def refreshed():
            view = self.host.observe('qt-read-after-peer-delete')
            reads = [row for row in ack.gets(view) if row['order'] > order and row['status'] == 200]
            absent = not any(node.name in (opener_name, '选择 ' + self.target['name']) for node in self.nodes())
            return reads if reads and absent else None
        reads = self.wait('same Portal adopts peer deletion while preview stays open', refreshed, 12)
        require(self.window_id(PORTAL) == self.xid and self.window_id(PREVIEW) == self.preview_xid,
                'Refresh closed/replaced either the original preview or its owning window')
        self.find('选择 ' + GUARD_NAME)
        self.report['deletionProjection'] = {'peerRemove': ack.mutations(removed, 'peer')[0], 'qtReads': reads,
                                             'removedId': self.target['id'], 'originalOpenerPresent': False,
                                             'refreshEntry': [os.environ['W3_APP'], '--portal']}
        self.preview_geometry('preview-after-opener-removed')
        self.audit('projected-deletion', removed=True)
        storage = w.business_storage()

        self.phase('close-without-replaying-old-action')
        if int(self.commands.text('xdotool', 'getwindowfocus')) != int(self.preview_xid):
            # Normal window-manager activation of the already visible modal, not
            # restoration of its owner after close or injection into a QML item.
            self.capture_state('preview-before-normal-reactivation')
            self.commands.run('xdotool', 'windowactivate', '--sync', self.preview_xid)
            require(int(self.commands.text('xdotool', 'getwindowfocus')) == int(self.preview_xid),
                    'The visible preview did not accept normal native activation')
        if self.report['scene'] == SCENES[0]:
            for presses in range(30):
                if self.find(CLOSE, title=PREVIEW).states & FOCUSED:
                    break
                self.input.key('Tab')
            else:
                raise AssertionError('The real Close-preview button is not keyboard reachable')
            self.capture_state('close-button-focused', close=node_record(self.find(CLOSE, title=PREVIEW)))
            self.input.key('space')
        else:
            require(int(self.commands.text('xdotool', 'getwindowfocus')) == int(self.preview_xid),
                    'WM close would target a window other than the actual preview')
            self.capture_state('wm-close-target')
            self.input.key('alt+F4')
        self.wait('preview really closes', lambda: self.window_id(PREVIEW) is None)
        self.capture_state('closed-before-next-key')
        def usable_focus():
            candidates = [node for node in self.nodes() if node.visible and node.enabled
                          and node.states & FOCUSED and node.states & FOCUSABLE
                          and ('Action' in node.interfaces or 'EditableText' in node.interfaces)]
            require(len(candidates) <= 1, 'Multiple usable Portal controls claim keyboard focus')
            return candidates[0] if candidates else None
        focused = self.wait('usable same-window fallback control without an intervening key', usable_focus, 4)
        require(int(self.commands.text('xdotool', 'getwindowfocus')) == int(self.xid),
                'Dismissal activated a different native window')
        require(inside(focused.rect, self.geometry(self.xid)), 'Fallback control is outside the owning window')
        self.report['fallback'] = node_record(focused)
        self.capture_state('usable-fallback-before-tab', focusedControl=node_record(focused))
        time.sleep(.25)  # Observe the closing key release before any intentional next action.
        require(self.window_id(PREVIEW) is None and not any(node.visible for node in self.nodes(title=PREVIEW)),
                'The close gesture reopened a preview')
        self.audit('close-key-no-replay', removed=True)
        require(w.business_storage() == storage, 'Closing the preview rewrote business data')

        self.phase('prove-subsequent-keyboard-consumer')
        presses = self.tab_to(PIN)
        initial = bool(self.find(PIN).states & _CHECKED)
        self.capture_state('keyboard-safe-control', tabPresses=presses, control=node_record(self.find(PIN)))
        for expected in (not initial, initial):
            self.input.key('space')
            self.wait('real focused panel pin toggles', lambda: bool(self.find(PIN).states & _CHECKED) == expected)
            require(self.find(PIN).states & FOCUSED, 'The actually toggled control lost keyboard focus')
            self.capture_state('pin-on' if expected else 'pin-off', control=node_record(self.find(PIN)))
        self.audit('keyboard-consumer-no-business-write', removed=True)
        require(w.business_storage() == storage and self.window_id(PREVIEW) is None,
                'Subsequent keyboard input changed staging or opened an unexpected preview')
        self.report['finalSnapshot'] = self.peer.request()
        require(self.report['finalSnapshot'] == final, 'Independent final read changed the guard or revived the target')
        self.report['finalStorage'] = storage

    def close_app(self):
        self.phase('native-close-and-owned-process-exit')
        self.input.key('alt+F4')
        deadline = time.monotonic() + 5
        while self.app.poll() is None and self.window_id(PORTAL) is not None:
            require(time.monotonic() < deadline, 'Native Portal close did not unmap the window')
            time.sleep(.08)
        retained = self.app.poll() is None
        code = (self.proof.children.terminate(self.app, 'owned-tray-process-after-native-close') if retained else
                self.proof.children.finish(self.app, 'native-portal-close'))
        self.report.setdefault('applicationExits', []).append({
            'pid': self.app.pid, 'fontDpi': self.env['QT_FONT_DPI'], 'rawCode': code,
            'trayProcessRequiredOwnedTermination': retained, 'nativeGesture': 'alt+F4'})
        require(code in (0, -15), 'The installed application had an unexpected raw exit')
        self.input.close()
        self.accessibility.close()
        self.input = self.accessibility = self.app = None

    def finish(self):
        self.close_app()
        self.peer.close()
        self.peer = None
        self.host.close()
        self.phase('complete')


def main():
    os.umask(0o077)
    report = {'test': 'portal_dialog_focus_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'), 'status': 'failed',
              'children': [], 'commands': [], 'cleanupErrors': [], 'steps': [], 'checkpoints': [], 'evidenceErrors': []}
    proof = w.Proof(report)
    journey = Journey(proof, report)
    try:
        require(len(sys.argv) == 1, 'Use the isolated launcher to select this scene')
        ack.Proof.prepare_display(proof, scenes=SCENES)
        report['displayAttested'] = True
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        journey.launch(96)
        journey.stage()
        journey.font_reference()
        journey.launch(144)
        journey.run_dialog()
        journey.finish()
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = {'phase': report['phase'], 'error': safe_error(error)}
        journey.failure_evidence()
    finally:
        if journey.peer is not None:
            journey.peer.close()
        try:
            proof.cleanup()
        except Exception as error:
            report['cleanupErrors'].append(safe_error(error))
        for observer in (journey.input, journey.accessibility):
            if observer is not None:
                try:
                    observer.close()
                except Exception as error:
                    report['cleanupErrors'].append(safe_error(error))
        if report['cleanupErrors'] or any(child.get('forcedKill') for child in report['children']):
            report['status'] = 'failed'
        w.save(w.OUTPUT / 'result.json', report)
    print(('PASS' if report['status'] == 'passed' else 'FAIL') + ': portal dialog focus ' + str(report['scene']), flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
