#!/usr/bin/env python3
"""Real installed Portal result surface, one theme per isolated X11 invocation.

Inside the existing private bwrap/dbus-run-session/xvfb-run launcher:
  W7_PORTAL_SCENE=result-surface-light (or result-surface-dark), W7_GEOMETRY=0
  W3_APP=<installed ELF>, W3_CLIPBOARD=<portal_drag_source ELF>
  /usr/bin/python3 -B /mnt/source/gxde-aios-desktop/tests/portal_single_writer/result_surface_x11.py

Use a fresh /mnt/profile, the existing real-host runtime/namespace attestations,
read-only input mounts, and a 1600x1200x24 Xvfb at 96 DPI. No host desktop, model,
speech action, service-response override, or screenshot injection is used.
"""
from __future__ import annotations

from configparser import ConfigParser
import json
import os
from pathlib import Path
import re
import sys
import time

from PIL import ImageChops, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED
from attachments.verify import require
from portal_single_writer import desktop as w
from portal_single_writer import remove_ack_x11 as ack
from portal_single_writer.result_surface_pixels import verify_surface

SCENES = ('result-surface-light', 'result-surface-dark')
FOCUSED = 1 << 12
EXTRACT = 'Extract links and email addresses'
EDITOR = 'Local processing result'
EMAIL = 'speech-title@example.invalid'
NOTE_NAME = 'F044 owned English acceptance.'
NOTE = (NOTE_NAME + '\n' + (
    'This private synthetic note checks an explicit start and a keyboard cancellation. '
    'No personal information or model request is involved. '
) * 14 + '\n' + EMAIL)
GUARD_NAME = 'F044 owned Han acceptance.'
GUARD = GUARD_NAME + '\n这是自有的合成中文文本。这里只检查本地语音边界，不连接模型。'
FIXTURES = ((NOTE_NAME, NOTE), (GUARD_NAME, GUARD))


def inside(child, parent):
    x, y, width, height = child
    px, py, pw, ph = parent
    return width > 0 and height > 0 and px <= x and py <= y and x + width <= px + pw and y + height <= py + ph


def relative(rect, client):
    require(inside(rect, client), 'Accessible result rectangle escaped the captured client area')
    return [rect[0] - client[0], rect[1] - client[1], rect[2], rect[3]]


def node_record(node):
    return {'name': node.name, 'text': node.text, 'rect': list(node.rect),
            'states': node.states, 'interfaces': sorted(node.interfaces)}


class UI(ack.UI):
    labels = {
        '传送门 · GXDE AIOS': 'Portal · GXDE AIOS',
        'GXDE AIOS 桌面工作台': 'GXDE AIOS Desktop workspace',
        '选择 ': 'Select ', '添加文本': 'Add text',
        '暂存区批量操作': 'Staging actions',
        '清理未固定的失效引用': 'Remove unavailable unpinned references',
    }

    def __init__(self, children, report, scheme):
        self.scheme = scheme
        super().__init__(children, report)
        require(self.screen[0] >= 1360 and self.screen[1] >= 1100,
                'The private display must fit the complete 1100x1040 alternate client')
        self.inputs = []

    def seed_legacy(self):
        # The shared constructor calls this hook. This scene deliberately starts
        # with no legacy DeskStore, only the official private appearance setting.
        self.home = Path(os.environ['M9_TEST_HOME'])
        for key in ('HOME', 'USERPROFILE', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
            self.env[key] = os.environ[key]
        self.env.update(LANG='en_US.UTF-8', LC_ALL='en_US.UTF-8', LANGUAGE='en_US:en',
                        QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software',
                        QT_SCALE_FACTOR='1', QT_FONT_DPI='96', QT_AUTO_SCREEN_SCALE_FACTOR='0',
                        QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough')
        self.settings = Path(self.env['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop.conf'
        require(not self.settings.exists(), 'Result surface requires a fresh private Qt profile')
        self.settings.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Do not turn off backdrop effects globally: that would hide the old bug.
        self.settings.write_text('[ChatAppearance]\nscheme=' + self.scheme + '\n', encoding='utf-8')
        self.report['appearance'] = {'scheme': self.scheme, 'locale': self.env['LC_ALL'],
                                     'settings': str(self.settings), 'globalBackdropOverride': False,
                                     'qt': {key: self.env[key] for key in (
                                         'QT_QPA_PLATFORM', 'QT_QUICK_BACKEND', 'QT_SCALE_FACTOR', 'QT_FONT_DPI')}}

    def find(self, name, *, pid=None, action=False):
        return super().find(self.label(name), pid=pid, action=action)

    def checked(self):
        return {node.name[len('Select '):] for node in self.nodes()
                if node.name.startswith('Select ') and node.states & _CHECKED}

    def geometry(self, xid=None):
        xid = xid or self.xid
        raw = self.commands.text('xwininfo', '-id', xid)
        require('Map State: IsViewable' in raw, 'The installed client is not mapped')
        rect = tuple(int(re.search(r'^\s*' + label + r':\s*(-?\d+)', raw, re.M)[1]) for label in
                     ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height'))
        require(int(self.commands.text('xdotool', 'getwindowpid', xid)) == self.main.pid,
                'The captured client belongs to another process')
        require(inside(rect, (0, 0, *self.screen)), 'The client crop would include off-screen pixels')
        return rect

    def pose(self, height):
        self.commands.run('xdotool', 'windowsize', '--sync', self.xid, 1100, height,
                          'windowmove', '--sync', self.xid, 20, 40)
        client = self.wait('requested native client dimensions',
                           lambda: (rect if rect == (20, 40, 1100, height) else None)
                           if (rect := self.geometry()) else None)
        frames = [node for node in self.accessibility.nodes(self.main.pid, role='frame')
                  if node.visible and node.name.startswith(self.label(w.TITLE))]
        require(len(frames) == 1 and frames[0].rect == client,
                'Native pixels and accessible client coordinates must agree at DPR=1')
        self.park_pointer()
        return client

    def park_pointer(self):
        # Leave the manual Portal expanded, without hovering a control or the result.
        x, y, width, _ = self.geometry()
        self.commands.run('xdotool', 'mousemove', x + width - 3, y + 7)

    def capture(self, phase):
        client = self.geometry()
        w.encoded([node_record(node) for node in self.nodes()])
        deadline = time.monotonic() + 6
        previous = None
        steady_since = time.monotonic()
        observations = 0
        image = None
        try:
            while True:
                require(self.main.poll() is None, 'Installed Qt exited while waiting for painted pixels')
                image = ImageGrab.grab(bbox=(client[0], client[1], client[0] + client[2], client[1] + client[3]),
                                       xdisplay=os.environ['DISPLAY'])
                if image.mode != 'RGB':
                    converted = image.convert('RGB')
                    image.close()
                    image = converted
                observations += 1
                now = time.monotonic()
                if previous is None:
                    steady_since = now
                else:
                    with ImageChops.difference(previous, image) as difference:
                        if difference.getbbox() is not None:
                            steady_since = now
                    previous.close()
                    previous = None
                if now - steady_since >= .65:
                    break
                require(now < deadline, 'The client never reached stable painted pixels')
                previous, image = image, None
                time.sleep(.15)
            require(self.geometry() == client, 'Native client moved while capturing the painted surface')
            path = w.OUTPUT / (phase + '.png')
            image.save(path)
        finally:
            if previous is not None:
                previous.close()
            if image is not None:
                image.close()
        observation = {'phase': phase, 'qtPid': self.main.pid, 'xid': self.xid, 'client': list(client),
                       'file': path.name, 'sha256': w.digest(path.read_bytes()), 'mode': 'RGB',
                       'stableForSeconds': now - steady_since, 'framesObserved': observations,
                       'nodes': [node_record(node) for node in self.nodes()]}
        w.save(w.OUTPUT / (phase + '-ui.json'), observation)
        w.event('real-client-capture', phase=phase, file=path.name, qtPid=self.main.pid,
                client=list(client), sha256=observation['sha256'])
        return observation

    def stage_text(self, number, name, text):
        path = self.work / f'input-{number:02d}.txt'
        path.write_bytes(text.encode('utf-8'))
        self.click('Add text')
        require(self.find('Text to stage').text == '', 'A new add-text draft was not empty')
        with self.offer('--offer-text', path):
            self.click('Text to stage', action=False)
            self.key('ctrl+v')
            self.wait('exact clipboard text in the real draft',
                      lambda: self.editor_text('Text to stage') == text)
        self.click('Save')
        self.absent('Text to stage')
        self.find('Actions for ' + name, action=True)
        self.inputs.append((path, text.encode('utf-8'), w.file_record(path, self.work)))

    def select_note(self):
        for name in sorted(self.checked()):
            self.click('Select ' + name)
        self.wait('no incidental selection', lambda: not self.checked())
        self.click('Select ' + NOTE_NAME)
        self.wait('explicit English fixture selection', lambda: self.checked() == {NOTE_NAME})
        factory = self.find('Content tools')
        self.wait('English item is the active content-tools input', lambda: any(
            (node.text or node.name) == NOTE_NAME and abs(node.rect[1] - factory.rect[1]) < 12 for node in self.nodes()))
        self.find('Copy name', action=True)
        self.find(EXTRACT, action=True)

    def keyboard_focus_action(self):
        self.park_pointer()
        for presses in range(65):
            target = self.find(EXTRACT, action=True)
            if target.states & FOCUSED:
                return {'method': 'physical Tab traversal', 'tabPresses': presses,
                        **self.action_focus('before-first-open')}
            self.key('Tab')
        raise AssertionError('The real extraction tile is not reachable by keyboard')

    def action_focus(self, phase):
        def focused():
            target = self.find(EXTRACT, action=True)
            return target if target.states & FOCUSED else None
        target = self.wait('focus on original extraction action after ' + phase, focused, 5)
        xid = self.commands.text('xdotool', 'getwindowfocus')
        require(int(xid) == int(self.xid), 'Dismissal did not restore native focus to the same Portal')
        require(self.checked() == {NOTE_NAME}, 'Dismissal changed the explicitly selected original')
        return {'phase': phase, 'nativeFocus': xid, 'qtPid': self.main.pid,
                'focusedAction': node_record(target), 'selected': sorted(self.checked())}

    def result(self):
        def visible_result():
            editors = [node for node in self.nodes() if node.name == EDITOR and 'Text' in node.interfaces]
            require(len(editors) <= 1, 'Ambiguous actual result editor')
            if not editors:
                return None
            editor = editors[0]
            dialogs = [node for node in self.accessibility.nodes(self.main.pid, role='dialog')
                       if node.visible and inside(editor.rect, node.rect)]
            require(len(dialogs) <= 1, 'Ambiguous owning result dialog')
            if not dialogs:
                return None
            dialog = dialogs[0]
            xid = self.commands.text('xdotool', 'getactivewindow')
            if xid == self.xid: return None
            rect = self.geometry(xid)
            require(dialog.name.strip() and rect[1] < editor.rect[1] and inside(editor.rect, rect)
                    and hex(int(self.xid)) in self.commands.text('xprop', '-id', xid, 'WM_TRANSIENT_FOR'),
                    'The result is not a titled native transient of the installed Portal')
            require(editor.text == EMAIL, 'The real extraction did not produce the exact expected email')
            root = self.accessibility._root(self.main.pid)
            require(root is not None, 'Result has no process-owned accessibility root')
            owner = int(self.accessibility._call('org.freedesktop.DBus', '/org/freedesktop/DBus',
                        'org.freedesktop.DBus', 'GetConnectionUnixProcessID', root[0]))
            require(owner == self.main.pid, 'Result accessibility belongs to another process')
            return {'role': 'dialog', 'ownerPid': owner, 'xid': xid, 'title': dialog.name, 'text': editor.text,
                    'dialog': {**node_record(dialog), 'rect': list(rect)}, 'editor': node_record(editor)}
        return self.wait('actual local extraction dialog and exact result text', visible_result)

    def dismiss(self, gesture, phase):
        if gesture == 'Escape':
            self.key('Escape')
        else:
            require(gesture == 'Close', 'Unexpected result dismissal gesture')
            self.click('Close')
        self.wait('result dialog dismissal', lambda: not any(node.name == EDITOR for node in self.nodes()))
        require(not any(node.visible for node in self.accessibility.nodes(self.main.pid, role='dialog')),
                'A modal dialog remained after result dismissal')
        self.park_pointer()
        return {'gesture': gesture, **self.action_focus(phase)}


class Proof(w.Proof):
    def prepare_display(self):
        require(len(sys.argv) == 1, 'Select one result-surface scene through the isolated launcher')
        ack.Proof.prepare_display(self, scenes=SCENES)
        app = Path(os.environ['W3_APP']).resolve(strict=True)
        mounts = [row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines()]
        enclosing = [row for row in mounts if app.is_relative_to(Path(row[4]))]
        mount = max(enclosing, key=lambda row: len(Path(row[4]).parts))
        require('ro' in mount[5].split(',') and Path(mount[4]).is_relative_to('/mnt'),
                'W3_APP is not an installed executable on a private read-only input mount')
        self.report['isolation'].update(application=str(app), applicationMount=mount[4],
                                        applicationMountReadOnly=True)
        w.save(w.OUTPUT / 'isolation.json', self.report['isolation'])

    def audit(self, host, phase, count, *, unchanged=False):
        view = host.observe(phase)
        snapshot = view['snapshot']
        require(view['modelRequests'] == 0 and not any(row['path'] == '/api/session/prompt' for row in view['requests']),
                'A local-only result action requested a model or submitted a prompt')
        require(snapshot['scope']['workspaceId'] is None and snapshot['scope']['sessionId'] is None,
                'The result journey escaped the global staging scope')
        require(snapshot['revision'] == count and len(snapshot['items']) == count,
                'The real service did not retain exactly the staged fixture revisions')
        expected = list(reversed(FIXTURES[:count]))
        require([(item['name'], item['text']) for item in snapshot['items']] == expected
                and all(item['kind'] == 'text' for item in snapshot['items']),
                'The authoritative items changed the exact original text bytes or order')
        rows = [row for row in view['requests'] if row['path'] == w.ROUTE]
        require(all(row['source'] in ('qt', 'observer') and row.get('status') == 200 for row in rows),
                'A private staging request failed or came from an unexpected source')
        require([row['order'] for row in rows] == sorted({row['order'] for row in rows}),
                'Staging requests do not have distinct increasing order')
        reads = [row for row in rows if row['source'] == 'qt' and row['method'] == 'GET']
        require(len(reads) == 1, 'Expected exactly one admitted Qt staging GET in this scene')
        writes = [row for row in rows if row['method'] == 'POST']
        require(len(writes) == count and all(row['source'] == 'qt' for row in writes),
                'An extra staging POST occurred or a non-UI actor mutated staging')
        post_orders = [row['order'] for row in writes]
        previous = self.report['checkpoints'][-1] if self.report['checkpoints'] else None
        prior_orders = previous['qtPostOrders'] if previous else []
        new_posts = count - (previous['revision'] if previous else 0)
        require(new_posts in (0, 1) and post_orders[:len(prior_orders)] == prior_orders
                and len(post_orders) - len(prior_orders) == new_posts,
                'Each observed staging transition must add exactly one successful Qt POST')
        index = w.PROFILE / 'dsh/gxde/portal/hosts' / w.digest(snapshot['scope']['hostId'].encode()) / 'index.json'
        if count:
            disk = json.loads(index.read_text())
            require(disk['hostId'] == snapshot['scope']['hostId'] and disk['buckets'] == [snapshot]
                    and disk['imports'] == [], 'Saved native index differs from the actual service snapshot')
        if unchanged:
            require(snapshot == self.saved, 'Extraction or dismissal changed a saved ID, content, or service field')
            require(w.business_storage() == self.storage, 'Extraction or dismissal rewrote authoritative storage')
        require(not list(Path(self.ui.env['XDG_DATA_HOME']).rglob('desk.json')),
                'A result-only action created a local DeskStore manifest')
        self.report['checkpoints'].append({'phase': phase, 'revision': snapshot['revision'],
                                           'itemIds': [item['id'] for item in snapshot['items']],
                                           'qtPosts': len(writes), 'qtPostOrders': post_orders,
                                           'qtStagingGets': len(reads),
                                           'originalsUnchanged': unchanged})
        return view

    def run(self):
        scheme = os.environ['W7_PORTAL_SCENE'].removeprefix('result-surface-')
        self.report['scheme'] = scheme
        host = self.start_host('present')
        self.ui = ui = UI(self.children, self.report, scheme)
        ui.launch(host)
        self.report['actors'] = {'qtPid': ui.main.pid, 'hostPid': host.child.pid,
                                 'executable': str(ui.app), 'nativeWindow': ui.xid}
        admitted = self.audit(host, 'admitted-empty', 0)
        reads = [row for row in admitted['requests'] if row['path'] == w.ROUTE
                 and row['source'] == 'qt' and row['method'] == 'GET']
        self.report['admission'] = {'source': 'qt', 'method': 'GET', 'path': w.ROUTE,
                                    'status': 200, 'orders': [row['order'] for row in reads]}
        ui.pose(900)
        for number, (name, text) in enumerate(FIXTURES, 1):
            ui.stage_text(number, name, text)
            view = self.audit(host, f'staged-{number}', number)
        ui.expect_rows([GUARD_NAME, NOTE_NAME])
        ui.select_note()
        self.saved = view['snapshot']
        require(len({item['id'] for item in self.saved['items']}) == 2, 'The two originals do not have distinct saved IDs')
        self.storage = w.business_storage()
        self.report['savedOriginals'] = self.saved
        self.report['originalStorage'] = self.storage
        self.report['inputs'] = [record for _, _, record in ui.inputs]
        self.report['focus'].append(ui.keyboard_focus_action())

        samples = []
        for pose, height, gesture in (('normal', 900, 'Escape'), ('alternate', 1040, 'Close')):
            ui.pose(height)
            self.report['focus'].append(ui.action_focus(pose + '-before-open'))
            guard = ui.find('Select ' + GUARD_NAME, action=True)
            before = ui.capture(pose + '-before')
            # The second Space is the actual usability check after dismissal. Do
            # not click, force focus, or invoke an accessibility action to reopen.
            ui.key('space')
            result = ui.result()
            # Place the actual owned child over retained rows, then over empty space. A
            # native result is no longer painted at a fixed location in the owner.
            client = before['client']
            require(all(abs(result['dialog']['rect'][axis] + result['dialog']['rect'][axis + 2] / 2
                            - client[axis] - client[axis + 2] / 2) <= 2 for axis in (0, 1)),
                    'Native result did not open centered over its owner')
            x = guard.rect[0] + guard.rect[2] + 12
            y = guard.rect[1] + guard.rect[3] // 2 - 30 if pose == 'normal' else client[1] + client[3] // 2
            ui.commands.run('xdotool', 'windowmove', '--sync', result['xid'], x, y)
            result = ui.wait('actual moved child', lambda: (r if r['dialog']['rect'][:2] == [x, y] else None)
                             if (r := ui.result()) else None)
            ui.park_pointer()
            opened = ui.capture(pose + '-open')
            painted_result = ui.result()
            require(all(painted_result[key] == result[key] for key in ('role', 'ownerPid', 'title', 'text'))
                    and all(painted_result[key]['rect'] == result[key]['rect'] for key in ('dialog', 'editor')),
                    'Result geometry or text changed across the stable capture')
            result = painted_result
            require(opened['client'] == before['client'], 'Opening the result moved or resized its original client')
            dialog = relative(result['dialog']['rect'], opened['client'])
            editor = relative(result['editor']['rect'], opened['client'])
            sample = {'before': w.OUTPUT / before['file'], 'open': w.OUTPUT / opened['file'],
                      'dialog': dialog, 'editor': editor, 'nativeSoftwareFrame': True}
            samples.append(sample)
            evidence = {'pose': pose, 'before': {k: v for k, v in before.items() if k != 'nodes'},
                        'open': {k: v for k, v in opened.items() if k != 'nodes'},
                        'result': result, 'dialog': dialog, 'editor': editor}
            self.report['poses'].append(evidence)
            self.report['actualText'] = result['text']
            if pose == 'alternate':
                require(dialog[0] == samples[0]['dialog'][0] and dialog[2:] == samples[0]['dialog'][2:]
                        and dialog[1] != samples[0]['dialog'][1], 'Two poses did not move the same native frame')
                require(result['title'] == self.report['poses'][0]['result']['title'],
                        'Repeating the same action changed its derived result title')
            self.audit(host, pose + '-open', 2, unchanged=True)
            self.report['focus'].append(ui.dismiss(gesture, pose + '-dismissed'))
            dismissed = ui.capture(pose + '-dismissed')
            evidence['dismissed'] = {k: v for k, v in dismissed.items() if k != 'nodes'}
            self.audit(host, pose + '-dismissed', 2, unchanged=True)

        ui.close_qt()
        final = self.audit(host, 'after-qt-close', 2, unchanged=True)
        for path, contents, record in ui.inputs:
            require(path.read_bytes() == contents and w.file_record(path, ui.work) == record,
                    'A staged input file changed during the result journey')
        settings = ConfigParser()
        settings.read(ui.settings, encoding='utf-8')
        require(settings.get('ChatAppearance', 'scheme') == scheme, 'The official selected theme changed')
        self.report['finalSnapshot'] = final['snapshot']
        self.report['originalsUnchanged'] = True
        host.close()
        self.report['pixels'] = verify_surface(scheme, samples)

    def failure_evidence(self):
        captures = [('storage', lambda: w.save(w.OUTPUT / 'failure-storage.json', w.business_storage()))]
        if self.ui is not None and self.ui.main is not None and self.ui.main.poll() is None:
            captures.append(('ui', lambda: self.ui.capture('failure')))
        for host in self.hosts:
            if not host.closed and host.child.poll() is None:
                captures.append(('host', lambda host=host: host.observe('failure')))
        for kind, capture in captures:
            try:
                capture()
            except Exception:
                w.event('failure-observation-unavailable', observation=kind)


def main():
    os.umask(0o077)
    report = {'test': 'portal_result_surface_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'children': [], 'checkpoints': [], 'cleanupErrors': [],
              'poses': [], 'focus': []}
    proof = Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
            proof.prepare_display()
            proof.run()
        except Exception:
            proof.failure_evidence()
            raise
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(child.get('forcedKill') for child in report['children']),
                'An owned actor failed orderly cleanup')
        require(all(child.get('exitCode') in (0, -15) for child in report['children']),
                'A real Qt, clipboard, host, or display actor had an unexpected exit')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__,
                           'message': str(error) if isinstance(error, AssertionError) else
                           'Private result-surface acceptance failed; see last action and real actor exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'scene': report['scene'],
                              'status': report['status'], 'evidence': 'result.json'})
    print(marker, report['test'], report['scene'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
