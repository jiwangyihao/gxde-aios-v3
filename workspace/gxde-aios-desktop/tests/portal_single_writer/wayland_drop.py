#!/usr/bin/env python3
"""One installed Portal drag to the independent, unmodified Wayland v1 receiver."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import signal
import socket
import stat
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED
from attachments.verify import require
from portal_popup_x11 import WindowAccessibility, same_caption
from portal_single_writer import remove_ack_x11 as ack

w = ack.w
APP = Path('/mnt/qt/gxde-aios-desktop')
SEAT = Path('/mnt/wl-seat')
RECEIVER = Path('/mnt/wl-receiver')
NOTICES = {
    '接收结果待确认。请先到目标应用查看，再决定是否移除暂存项。': 'delivery-unconfirmed',
    '拖动已取消或目标未接收。可以从暂存区再拖一次。': 'qt-cancelled-or-not-received',
}


class Protocol:
    """Bounded native stdout; never persist unparsed diagnostics or payload bytes."""
    def __init__(self, proof, role, executable, env, *args):
        self.proof, self.role = proof, role
        self.child = proof.children.start([executable, *args], env=env, protocol=True)
        self.buffer = b''
        self.events = []
        self.closed = False
        self.bytes = 0
        self.sha256 = hashlib.sha256()
        proof.attest(self.child, executable, role, env)

    def read(self, kind, timeout=6):
        deadline = time.monotonic() + timeout
        fd = self.child.stdout.fileno()
        while b'\n' not in self.buffer:
            remaining = deadline - time.monotonic()
            require(remaining > 0 and select.select([fd], [], [], remaining)[0],
                    'Native actor did not report the expected bounded event')
            chunk = os.read(fd, 4096)
            require(chunk and len(self.buffer) + len(chunk) <= 16384,
                    'Native actor closed its pipe or exceeded the protocol frame bound')
            self.bytes += len(chunk)
            self.sha256.update(chunk)
            self.buffer += chunk
        raw, self.buffer = self.buffer.split(b'\n', 1)
        value = json.loads(raw)
        require(isinstance(value, dict), 'Native actor emitted a non-object protocol record')
        safe = {key: entry for key, entry in value.items() if key != 'bytes64'}
        if 'bytes64' in value:
            safe['payloadBytesPersisted'] = False
        record = {'atNs': time.monotonic_ns(), 'pid': self.child.pid, **safe}
        self.events.append(record)
        w.save(w.OUTPUT / (self.role + '-protocol.json'), self.events)
        w.event('native-protocol', actor=self.role, record=record)
        require(value.get('e') == kind, 'Native actor emitted an unexpected event or reported failure')
        return value

    def command(self, op, **fields):
        require(not self.closed and not self.buffer, 'Seat emitted unsolicited protocol data')
        request = {'op': op, **fields}
        w.event('native-seat-request', pid=self.child.pid, request=request)
        self.child.stdin.write((json.dumps(request) + '\n').encode())
        self.child.stdin.flush()
        response = self.read(op)
        require(response.get('ok') is True and not self.buffer, 'Native seat refused the requested real input')
        return response

    def summary(self):
        w.event('receiver-summary-request', pid=self.child.pid, command='s')
        self.child.stdin.write(b's')
        self.child.stdin.flush()
        return self.read('summary')

    def finish(self, reason):
        # The historical F135 receiver has no quit command: EOF is its normal exit.
        self.child.stdin.close()
        code = self.proof.finish(self.child, reason, 'stdin-eof' if self.role == 'receiver' else 'quit-reply')
        self.closed = True
        require(code == 0, 'Native actor did not exit naturally with status zero')
        require(not self.buffer and select.select([self.child.stdout.fileno()], [], [], 1)[0]
                and os.read(self.child.stdout.fileno(), 4096) == b'',
                'Native actor left unexpected output after its final receipt')
        record = {'pid': self.child.pid, 'bytes': self.bytes, 'sha256': self.sha256.hexdigest(),
                  'eof': True, 'rawOutputPersisted': False}
        self.proof.record(self.child)['protocolStdout'] = record
        w.event('native-protocol-eof', actor=self.role, **record)


class WindowLocalAccessibility(WindowAccessibility):
    """Keep the existing PID/window-scoped read-only walker, using AT-SPI Window coordinates."""
    def _call(self, bus, path, interface, method, *args):
        if interface == 'org.a11y.atspi.Component' and method == 'GetExtents':
            args = (self.dbus.UInt32(1),)
        return super()._call(bus, path, interface, method, *args)


class UI:
    def __init__(self, proof, env):
        self.proof, self.env = proof, env
        self.main = None
        self.accessibility = WindowLocalAccessibility()

    def nodes(self):
        return [node for node in self.accessibility.in_window(self.main.pid, w.TITLE) if node.visible]

    def window(self):
        nodes = self.nodes()
        frames = [node for node in nodes if same_caption(node.name, w.TITLE) and 'Component' in node.interfaces]
        require(len(frames) <= 1, 'Installed Portal has ambiguous accessible owning windows')
        if not frames:
            return None
        rows = sorted((node for node in nodes if node.name.startswith('选择 ')),
                      key=lambda node: (node.rect[1], node.rect[0]))
        names = [row['name'] for row in self.proof.seed['items']]
        if [node.name[3:] for node in rows] != names:
            return None
        require(not any(node.states & _CHECKED for node in rows), 'Fresh Portal rows were unexpectedly selected')
        if not any(node.name == '添加文本' and node.enabled for node in nodes):
            return None
        if not all(any(node.name == '固定 ' + name and node.enabled for node in nodes) for name in names):
            return None
        require(not any(node.name == '取消固定 ' + name for name in names for node in nodes),
                'A synthetic source or guard is pinned in the actual UI')
        handles = [node for node in nodes if node.name == '拖出原始内容 ' + names[0] and node.enabled]
        require(len(handles) <= 1, 'Installed Portal has ambiguous original drag handles')
        if not handles:
            return None
        return {'pid': self.main.pid, 'title': frames[0].name, 'windowRect': list(frames[0].rect),
                'handle': handles[0].name, 'handleRect': list(handles[0].rect), 'rows': names,
                'checked': [], 'bothUnpinned': True, 'coordinateSystem': 'AT-SPI Window (1)'}

    def capture(self, phase):
        observed = self.proof.until('Actual Chinese Portal rows and drag handle did not become visible', self.window)
        w.save(w.OUTPUT / (phase + '-window.json'), observed)
        w.event('source-window-observed', phase=phase, **observed)
        return observed

    def launch(self, role):
        require(self.main is None, 'Cold Portal launch requires the preceding process to have exited')
        before = self.proof.service.observe(role + '-before-launch')
        after_order = max((row['order'] for row in before['requests']), default=0)
        self.main = self.proof.children.start([APP, '--portal'],
            env=dict(self.env, GXDE_DSH_LAUNCH_URL=self.proof.service.launch_url))
        identity = self.proof.attest(self.main, APP, role, self.env)
        observed = self.capture(role)

        def admitted():
            view = self.proof.service.observe(role + '-authenticated-read')
            rows = [row for row in ack.gets(view) if row['order'] > after_order]
            return rows if rows and all(row['status'] == 200 for row in rows) else None

        gets = self.proof.until('Installed Qt did not perform a real authenticated staging GET', admitted, seconds=20)
        record = {'process': identity, 'window': observed, 'stagingGets': gets}
        self.proof.report[role] = record
        w.save(w.OUTPUT / (role + '-admission.json'), record)
        return record

    def pose(self, state):
        observed = self.capture('before-press')
        wx, wy, width, height = observed['windowRect']
        x, y, handle_width, handle_height = observed['handleRect']
        x, y = x - wx + handle_width // 2, y - wy + handle_height // 2
        require([width, height] == state['sourceSize'],
                'Accessible window geometry differs from the bound native source surface')
        require(32 < x < width - 1 and 0 < y < height - 1,
                'Actual drag handle cannot supply an interior leftward threshold gesture')
        return {'window': observed, 'press': [x, y], 'thresholdMove': [x - 32, y],
                'coordinateSystem': 'bound wl_surface local logical coordinates'}

    def feedback_now(self):
        prefixes = ('接收结果', '拖动已取消', '目标已确认收件', '已确认移除', '移除成功',
                    '已成功移除', '拖动期间暂存区', '已收到接收确认')
        return sorted({text for node in self.nodes() for text in (node.name, node.text)
                       if text.startswith(prefixes)})

    def feedback(self):
        texts = self.proof.until('Actual source completion feedback was not visible', self.feedback_now, seconds=4)
        observed = {'pid': self.main.pid, 'visibleTexts': texts,
                    'wording': [NOTICES.get(text, 'other-source-feedback') for text in texts],
                    'qtReturnValueObserved': False, 'destinationEofIsSourceCompletion': False,
                    'sourceSideV1CompletionReceipt': False}
        self.proof.report['sourceFeedback'] = observed
        w.save(w.OUTPUT / 'source-feedback.json', observed)
        w.event('source-feedback-observed', **observed)
        require(len(texts) == 1 and texts[0] in NOTICES,
                'Source did not visibly distinguish unconfirmed delivery from confirmed consumption')


class Proof(ack.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.service = self.seat = self.target = None
        self.seed = None
        self.baseline = None
        self.binary_records = {}
        self.report['sourceReceipts'] = {}

    def phase(self, phase):
        self.report['phase'] = phase
        w.event('wayland-phase', phase=phase)

    def record(self, child):
        return next(record for actor, record, _ in self.children.live if actor is child)

    def attest(self, child, executable, role, env):
        expected = executable.resolve(strict=True)
        identity = w.process(child.pid)
        current = self.report['isolation']['process']
        require(child.poll() is None and identity and identity['parentPid'] == os.getpid()
                and identity['namespaces'] == current['namespaces'] and identity['exe'] == str(expected),
                'A test actor is not the directly owned installed executable in this namespace')
        proc = Path('/proc') / str(child.pid)
        require(proc.stat().st_uid == os.getuid()
                and os.readlink(proc / 'ns/user') == os.readlink('/proc/self/ns/user'),
                'A test actor escaped the private user namespace or owner')
        actual, wanted = (proc / 'exe').stat(), expected.stat()
        require((actual.st_dev, actual.st_ino) == (wanted.st_dev, wanted.st_ino),
                'A test actor does not execute the attested binary inode')
        if str(expected) not in self.binary_records:
            with expected.open('rb') as stream:
                require(stream.read(4) == b'\x7fELF', 'Wayland actors must be real native executables')
            self.binary_records[str(expected)] = w.file_record(expected, expected.parent)
        safe_keys = ('QT_QPA_PLATFORM', 'QT_WAYLAND_DISABLE_WINDOWDECORATION', 'WAYLAND_DISPLAY',
                     'HOME', 'M9_TEST_HOME', 'XDG_RUNTIME_DIR', 'XDG_CURRENT_DESKTOP', 'LANG', 'LC_ALL')
        launch = {key: env[key] for key in safe_keys if key in env}
        launch.update(displayPresent='DISPLAY' in env, xauthorityPresent='XAUTHORITY' in env,
                      privateLaunchCredentialPersisted=False)
        self.record(child).update(actor=role, launchEnvironment=launch)
        self.report['executables'] = self.binary_records
        w.event('owned-native-actor', actor=role, process=identity, launchEnvironment=launch)
        return identity

    def until(self, message, predicate, seconds=12):
        deadline = time.monotonic() + seconds
        while True:
            for child in (self.service.child if self.service and not self.service.closed else None,
                          self.seat.child if self.seat and not self.seat.closed else None,
                          self.target.child if self.target and not self.target.closed else None,
                          self.ui.main if self.ui else None):
                require(child is None or child.poll() is None, 'An owned live actor exited before the expected observation')
            value = predicate()
            if value:
                return value
            require(time.monotonic() < deadline, message)
            time.sleep(.05)

    def receipt(self, kind, value):
        self.report['sourceReceipts'][kind] = value
        w.save(w.OUTPUT / 'source-receipts.json', self.report['sourceReceipts'])

    def socket_owner(self):
        path = w.PROFILE / 'run' / self.socket_name
        info = path.lstat()
        require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()
                and path.parent.resolve(strict=True) == w.PROFILE / 'run',
                'Wayland socket is not owned in this private runtime directory')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(str(path))
            pid, uid, gid = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        peer = w.process(pid)
        require(pid == self.seat.child.pid and uid == os.getuid() and gid == os.getgid()
                and peer and peer['exe'] == str(SEAT) and peer['namespaces'] == self.report['isolation']['process']['namespaces'],
                'Wayland Unix socket SO_PEERCRED did not identify the owned native seat')
        record = {'socket': str(path), 'uid': uid, 'gid': gid, 'peer': peer}
        self.report['waylandSocket'] = record
        w.save(w.OUTPUT / 'wayland-socket.json', record)
        return record

    def start_seat(self):
        env = dict(os.environ, QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1')
        env.pop('GXDE_DSH_LAUNCH_URL', None)
        self.seat = Protocol(self, 'seat', SEAT, env)
        ready = self.seat.read('ready', timeout=12)
        require(ready.get('pid') == self.seat.child.pid
                and ready.get('socket') == 'f135-w7-' + str(self.seat.child.pid),
                'Nested seat did not advertise its own named private Wayland socket')
        self.socket_name = ready['socket']
        self.socket_owner()
        require(Path('/run/f135').resolve(strict=True) == w.PROFILE / 'run'
                and Path('/tmp/f135-home').resolve(strict=True) == w.PROFILE / 'home',
                'Unmodified receiver aliases do not resolve inside this private profile')
        env = dict(os.environ)
        for key in ('DISPLAY', 'XAUTHORITY', 'WAYLAND_SOCKET', 'GXDE_DSH_LAUNCH_URL', 'NO_AT_BRIDGE',
                    'QT_SCREEN_SCALE_FACTORS', 'QT_DEVICE_PIXEL_RATIO'):
            env.pop(key, None)
        env.update(QT_QPA_PLATFORM='wayland', WAYLAND_DISPLAY=self.socket_name,
                   QT_WAYLAND_DISABLE_WINDOWDECORATION='1', QT_SCALE_FACTOR='1', QT_AUTO_SCREEN_SCALE_FACTOR='0',
                   QT_QUICK_BACKEND='software', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QT_ACCESSIBILITY='1',
                   LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
        self.ui = UI(self, env)

    def seed_text(self):
        initial = self.service.initial['snapshot']
        require(initial and initial['revision'] == 0 and initial['items'] == [] and not w.business_storage(),
                'Wayland case requires a fresh empty real Portal bucket')
        self.scope = initial['scope']
        require(self.scope['workspaceId'] is None and self.scope['sessionId'] is None,
                'Wayland case escaped the global desktop staging bucket')
        inputs = [
            {'kind': 'text', 'name': 'W7 原始文本',
             'text': '  W7 public synthetic 原文 ' + secrets.token_hex(12) + '\t空白\nsecond line  \n'},
            {'kind': 'text', 'name': 'W7 守卫文本',
             'text': '\tW7 public synthetic guard ' + secrets.token_hex(12) + '\nuntouched 守卫  \n'},
        ]
        self.expected_bytes = inputs[0]['text'].encode('utf-8')
        self.report['syntheticSamples'] = [
            {'name': row['name'], 'publicSynthetic': True, 'byteLength': len(row['text'].encode('utf-8')),
             'sha256': w.digest(row['text'].encode('utf-8'))} for row in inputs]
        self.peer = ack.Peer(self.service)
        try:
            self.seed = self.peer.request({'op': 'stage', 'expectedRevision': 0, 'items': inputs})
        finally:
            self.peer.close()
            self.peer = None
        require(self.seed['scope'] == self.scope and self.seed['revision'] == 1 and len(self.seed['items']) == 2,
                'One real authenticated stage did not commit exactly two text samples at revision one')
        require(len({row['id'] for row in self.seed['items']}) == 2, 'Original and guard reused a stable service ID')
        for item, original in zip(self.seed['items'], inputs):
            require(all(item.get(key) == value for key, value in original.items())
                    and item.get('mediaType') == 'text/plain' and item.get('pinned') is False and not item.get('blob'),
                    'Real service did not retain the exact unpinned synthetic UTF-8 sample')
        self.report['itemIds'] = {'original': self.seed['items'][0]['id'], 'guard': self.seed['items'][1]['id']}
        self.baseline = w.business_storage()
        self.audit('seeded-before-source')

    def audit(self, phase):
        view = self.service.observe(phase)
        disk = self.disk()
        storage = w.business_storage()
        w.save(w.OUTPUT / (phase + '-disk.json'), disk)
        w.save(w.OUTPUT / (phase + '-storage.json'), storage)
        rows = ack.route_rows(view)
        removals = [row for row in rows if row.get('op') == 'remove']
        qt_bytes = [row for row in rows if row['source'] == 'qt' and row.get('op') == 'bytes']
        observed = {'phase': phase, 'revision': view['snapshot']['revision'],
                    'itemIds': [row['id'] for row in view['snapshot']['items']],
                    'businessRemovals': len(removals), 'qtBytesReads': qt_bytes,
                    'peerBusinessWrites': ack.mutations(view, 'peer'), 'qtBusinessWrites': ack.mutations(view)}
        self.report['checkpoints'].append(observed)
        self.report['businessRemovals'] = len(removals)
        w.event('authoritative-wayland-state', **observed)
        require(view['snapshot'] == self.seed == disk and storage == self.baseline
                and view['carrier']['status'] == 200
                and view['carrier']['body'] == {'ok': True, 'snapshot': self.seed},
                'Signed service, same-ID snapshot or authoritative disk changed after seed')
        peers = ack.route_rows(view, 'peer')
        require(len(peers) == 1 and peers[0]['method'] == 'POST' and peers[0]['op'] == 'stage'
                and peers[0]['expectedRevision'] == 0 and peers[0]['status'] == 200,
                'The independent seed was not exactly one authenticated stage at revision zero')
        require(not removals and not ack.mutations(view) and not ack.mutations(view, 'observer')
                and all(row['method'] == 'GET' for row in ack.route_rows(view, 'observer')),
                'A drag or read-only observation attempted a business mutation')
        require(all(row['status'] == 200 and not row.get('aborted') for row in rows)
                and all(row['expectedRevision'] == 1 for row in qt_bytes)
                and view['modelRequests'] == 0
                and view['removeAck'] == {'scene': 'remove-ack-normal', 'state': 'idle'},
                'Unexpected wire failure, byte-read revision, model activity or armed response witness')
        return view

    def state(self):
        state = self.seat.command('state')
        require(type(state.get('starts')) is int and state['starts'] in (0, 1)
                and all(type(state.get(key)) is bool for key in ('sourceMapped', 'targetMapped', 'held', 'originMatchesSource')),
                'Native seat supplied incomplete gesture state')
        for key, mapped in (('sourceSize', 'sourceMapped'), ('targetSize', 'targetMapped')):
            require(isinstance(state.get(key), list) and len(state[key]) == 2
                    and all(type(value) is int and value >= int(state[mapped]) for value in state[key]),
                    'Bound native surface has no valid local logical size')
        return state

    def gesture(self):
        # accept-pinned is the receiver's historical CLI mode, NOT the source pin state.
        env = dict(self.ui.env, XDG_CURRENT_DESKTOP='W5-F135', XDG_RUNTIME_DIR='/run/f135',
                   HOME='/tmp/f135-home', M9_TEST_HOME='/tmp/f135-home',
                   F135_OUTER_PID=os.environ['W3_OUTER_PID'], F135_OUTER_NET=os.environ['W3_OUTER_NET'])
        self.target = Protocol(self, 'receiver', RECEIVER, env, 'accept-pinned')
        ready = self.target.read('ready')
        require(ready.get('role') == 'xdg_toplevel' and ready.get('receiver') == 'independent libwayland client'
                and ready.get('dataDeviceVersion') == 1 and ready.get('width') == 320 and ready.get('height') == 240,
                'Independent receiver did not map its real Wayland v1 toplevel')
        require(len({self.ui.main.pid, self.target.child.pid, self.seat.child.pid, self.service.child.pid}) == 4,
                'Source, receiver, seat and real DSH must be separate processes')
        bound = self.seat.command('bind', sourcePid=self.ui.main.pid, targetPid=self.target.child.pid)
        self.receipt('binding', {'sourcePid': self.ui.main.pid, 'targetPid': self.target.child.pid, 'reply': bound})

        def mapped():
            state = self.state()
            return state if state['sourceMapped'] and state['targetMapped'] else None

        initial = self.until('Bound source and sink did not both actually map', mapped, seconds=4)
        require(not initial['held'] and initial['starts'] == 0
                and initial['targetSize'] == [ready['width'], ready['height']],
                'Native drag state was not clean before the one gesture')
        self.receipt('beforePress', initial)
        pose = self.ui.pose(initial)
        self.receipt('pose', pose)
        self.phase('native-press-and-threshold')
        press = self.seat.command('press', x=pose['press'][0], y=pose['press'][1])
        self.receipt('press', press)
        require(type(press.get('serial')) is int and press['serial'] > 0, 'Native press did not produce a genuine serial')
        self.seat.command('move', x=pose['thresholdMove'][0], y=pose['thresholdMove'][1])

        def started():
            state = self.state()
            require(state['held'] and state['sourceMapped'] and state['targetMapped'],
                    'Physical gesture was released or lost a bound surface before enter')
            if state['starts'] == 1:
                require(state['originMatchesSource'], 'Native drag origin is not the authentic installed source surface')
                return state
            return None

        self.receipt('nativeStart', self.until('Installed source did not start exactly one native drag', started, seconds=3))
        self.phase('native-enter-before-any-read')
        self.receipt('enter', self.seat.command('enter'))
        hover = self.target.read('hover')
        self.report['receiverHover'] = hover
        require(hover.get('offered') == 'text/plain' and hover.get('willing') is True and hover.get('reads') == 0,
                'Independent receiver did not negotiate text/plain without reading on hover')
        held = self.state()
        self.receipt('beforeDrop', held)
        require(held['held'] and held['starts'] == 1 and held['originMatchesSource']
                and held['sourceMapped'] and held['targetMapped'],
                'Bound source gesture did not remain held through independent hover')
        self.phase('native-drop-and-destination-eof')
        self.receipt('dropForwarded', self.seat.command('drop'))
        dropped = self.target.read('drop')
        decoded = base64.b64decode(dropped.get('bytes64', ''), validate=True)
        delivery = {key: value for key, value in dropped.items() if key != 'bytes64'}
        delivery.update(pid=self.target.child.pid, exactBytes=decoded == self.expected_bytes,
                        decodedSha256=w.digest(decoded), payloadBytesPersisted=False,
                        receiverMode='accept-pinned', actualSourcePinned=False,
                        expectedPayloadSuppliedToReceiver=False, sourceSideCompletionReceipt=False)
        self.report['destinationDelivery'] = delivery
        w.save(w.OUTPUT / 'destination-delivery.json', delivery)
        w.event('destination-delivery-observed', **delivery)
        require(dropped.get('accepted') is True and dropped.get('mime') == 'text/plain'
                and dropped.get('reads') == 1 and dropped.get('eof') is True
                and dropped.get('method') == 'wl_data_offer.receive' and dropped.get('boundOfferVersion') == 1
                and dropped.get('length') == len(self.expected_bytes)
                and decoded == self.expected_bytes and dropped.get('sha256') == w.digest(self.expected_bytes),
                'Receiver did not independently read the exact bounded original bytes to EOF on one v1 offer')
        totals = self.target.summary()
        self.report['receiverSummary'] = totals
        w.save(w.OUTPUT / 'receiver-summary.json', totals)
        require(all(totals.get(key) == 1 for key in ('enters', 'drops', 'reads', 'accepts')),
                'Independent receiver did not report exactly one enter, drop, read and acceptance')
        after = self.state()
        self.receipt('afterDrop', after)
        require(not after['held'] and after['starts'] == 1, 'Native seat did not release exactly the one real gesture')
        # Persist native/source and destination receipts before a transient notice can fail.
        self.target.finish('receiver-normal-stdin-eof')
        self.phase('actual-source-feedback')
        self.ui.feedback()

    def finish(self, child, reason, request):
        code = self.children.finish(child, reason, timeout=4)
        self.record(child)['shutdown'] = {'request': request, 'exitDisposition': 'after-protocol-request'}
        return code

    def terminate(self, child, reason):
        requested = child.poll() is None
        code = self.children.terminate(child, reason)
        self.record(child)['shutdown'] = {
            'request': 'SIGTERM' if requested else None,
            'exitDisposition': 'after-own-sigterm' if requested else 'already-exited',
        }
        return code

    def close_source(self, reason):
        child = self.ui.main
        require(child is not None and child.poll() is None, 'Installed Portal exited before its deliberate owned teardown')
        code = self.terminate(child, reason)
        self.ui.main = None
        require(code in (0, -signal.SIGTERM), 'Installed Portal had an unexpected exit during owned teardown')

    def run(self):
        require(os.environ.get('W3_APP') == str(APP), 'The runner did not provide the actual installed Portal executable')
        self.phase('real-stock-host')
        # Existing unarmed metadata recorder, not a replacement service or a removal gate.
        self.service = w.Host(self.children, 'present', 1,
                              env=dict(os.environ, W7_PORTAL_SCENE='remove-ack-normal'))
        self.hosts.append(self.service)
        self.phase('single-authenticated-text-seed')
        self.seed_text()
        self.phase('private-nested-seat')
        self.start_seat()
        self.phase('wayland-only-installed-source')
        first = self.ui.launch('source')
        before = self.audit('before-drag')
        self.receipt('sourceAdmission', first)
        self.gesture()
        self.phase('retained-source-and-clean-guard')
        self.ui.capture('after-drag')
        after = self.audit('after-drag')
        self.phase('cold-qt-same-service')
        self.close_source('deliberate-source-stop-for-cold-reopen')
        cold = self.ui.launch('cold-source')
        require(first['process']['pid'] != cold['process']['pid'], 'Cold Portal reused the original process')
        old_connections = {row['connection'] for row in ack.gets(after)}
        require(all(row['connection'] not in old_connections for row in cold['stagingGets']),
                'Cold Qt did not create a new authenticated service connection')
        final = self.audit('cold-same-ids-no-writes')
        self.report['coldReopen'] = {'before': first['process'], 'after': cold['process'],
            'sameServicePid': self.service.child.pid, 'itemIds': self.report['itemIds'],
            'bothUnpinned': True, 'revision': final['snapshot']['revision'],
            'stagingGets': cold['stagingGets'], 'newBusinessWrites': 0,
            'surfaceObservation': 'new PID owning Chinese Portal AT-SPI window on the same private Wayland socket'}
        self.report['revisionChain'] = [before['snapshot']['revision'], after['snapshot']['revision'], final['snapshot']['revision']]
        self.report['finalSnapshot'] = final['snapshot']
        self.report['finalStorage'] = w.business_storage()
        self.report['scope'] = 'One private Wayland v1 destination delivery; no source-side finish receipt or transfer authorization claim.'
        self.close_source('deliberate-cold-source-stop')
        self.service.close()
        self.record(self.service.child)['shutdown'] = {'request': 'host-quit', 'exitDisposition': 'after-protocol-request'}
        self.seat.command('quit')
        self.seat.finish('seat-normal-quit')

    def failure_evidence(self):
        captures = [('service-storage', lambda: w.save(w.OUTPUT / 'failure-storage.json', w.business_storage()))]
        if self.service is not None and not self.service.closed and self.service.child.poll() is None:
            captures.append(('service', lambda: self.service.observe('failure')))
        if self.seed is not None:
            captures.append(('disk', lambda: w.save(w.OUTPUT / 'failure-disk.json', self.disk())))
        if self.ui is not None and self.ui.main is not None and self.ui.main.poll() is None:
            captures.extend([
                ('window', lambda: w.save(w.OUTPUT / 'failure-window.json', self.ui.window())),
                ('feedback', lambda: w.save(w.OUTPUT / 'failure-feedback.json', self.ui.feedback_now())),
            ])
        for kind, capture in captures:
            try:
                capture()
            except Exception:
                w.event('failure-observation-unavailable', observation=kind)

    def cleanup(self):
        if self.peer is not None:
            self.peer.close()
            self.peer = None
        if self.target is not None and not self.target.closed:
            try:
                self.target.finish('receiver-cleanup-stdin-eof')
            except Exception:
                self.report['cleanupErrors'].append('receiver-normal-exit-unavailable')
        if self.ui is not None and self.ui.main is not None:
            code = self.terminate(self.ui.main, 'deliberate-source-cleanup')
            if code not in (0, -signal.SIGTERM):
                self.report['cleanupErrors'].append('source-exit-failed')
            self.ui.main = None
        for host in reversed(self.hosts):
            if not host.closed and host.child.poll() is None:
                try:
                    host.close()
                    self.record(host.child)['shutdown'] = {'request': 'host-quit', 'exitDisposition': 'after-protocol-request'}
                except Exception:
                    self.report['cleanupErrors'].append('host-orderly-shutdown-failed')
        if self.seat is not None and not self.seat.closed and self.seat.child.poll() is None:
            try:
                self.seat.command('quit')
                self.seat.finish('seat-cleanup-quit')
            except Exception:
                self.report['cleanupErrors'].append('seat-orderly-shutdown-failed')
        for child, record, _ in reversed(self.children.live):
            if 'exitCode' not in record:
                code = self.terminate(child, 'owned-infrastructure-or-failed-actor-cleanup')
                if code not in (0, -signal.SIGTERM):
                    self.report['cleanupErrors'].append('owned-process-exit-failed')
        if self.ui is not None:
            self.ui.accessibility.close()


def main():
    os.umask(0o077)
    report = {'test': 'portal_wayland_drop', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'phase': 'private-display', 'children': [], 'checkpoints': [], 'cleanupErrors': []}
    proof = Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
            proof.prepare_display(scenes=('wayland-drop',))
            proof.run()
        except Exception:
            report['failedPhase'] = report['phase']
            proof.failure_evidence()
            raise
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(row.get('forcedKill') for row in report['children'])
                and all('exitCode' in row for row in report['children']),
                'An owned actor did not complete bounded recorded cleanup')
        report.update(status='passed', phase='complete')
    except Exception as error:
        report.setdefault('failedPhase', report['phase'])
        message = str(error) if isinstance(error, AssertionError) else 'Private Wayland acceptance failed; inspect phase and structured receipts'
        if any(secret in message for secret in w.SECRETS):
            message = 'Private Wayland acceptance failed; credential-bearing diagnostic withheld'
        report['error'] = {'type': type(error).__name__, 'message': message}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'scene': report['scene'], 'status': report['status'],
                              'failedPhase': report.get('failedPhase'), 'evidence': 'result.json'})
    print(marker, report['test'], report['scene'], flush=True)
    return int(report['status'] != 'passed')


if __name__ == '__main__':
    sys.exit(main())
