#!/usr/bin/env python3
"""A real signed Portal remove: delivered acknowledgment versus one lost response."""
from __future__ import annotations

import base64
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import socket
import struct
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from attachments.verify import line, require

SCENES = ('remove-ack-normal', 'remove-ack-lost')
REFRESH = '重新读取暂存区'


class Host(w.Host):
    def control(self, op, **fields):
        require(op in ('arm-remove', 'held-remove', 'drop-remove'), 'Unexpected private response control')
        request = {'op': op, **fields}
        w.event('host-read-only-control', hostPid=self.child.pid, **request)
        self.child.stdin.write((json.dumps(request) + '\n').encode())
        self.child.stdin.flush()
        result = self.read(12)
        self.record(op, result)
        return result


class UI(w.UI):
    def find(self, name, *, pid=None, action=False):
        if not action:
            return super().find(name, pid=pid)

        def physical_control():
            # Qt also exposes Action on the tooltip and its text, not just on the actual button.
            candidates = [n for n in self.nodes(pid) if n.name == name and n.enabled
                          and n.states & (1 << 11) and 'Action' in n.interfaces and 'Text' not in n.interfaces]
            require(len(candidates) <= 1, 'Ambiguous focusable button: ' + name)
            return candidates[0] if candidates else None

        return self.wait(name, physical_control)

    def seed_legacy(self):
        # Keep the shared physical UI, but use the launcher's short HOME and never
        # copy raw legacy/original bytes into evidence as the older journey does.
        self.home = Path(os.environ['M9_TEST_HOME'])
        for key in ('HOME', 'USERPROFILE', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME',
                    'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR'):
            self.env[key] = os.environ[key]
        require(Path(self.env['XDG_DATA_HOME']) == self.home / 'data', 'Qt data escaped the assigned HOME')
        self.legacy = self.home / 'data/GXDE/gxde-aios-desktop/desk'
        (self.legacy / 'originals').mkdir(parents=True, mode=0o700)
        (self.legacy / 'items').mkdir(mode=0o700)
        (self.legacy / 'items/pre-existing.bin').write_bytes(bytes(range(64)))
        image = self.work / 'legacy-original.png'
        with w.Image.new('RGB', (3, 2), (13, 91, 117)) as pixels:
            pixels.save(image)
        blob = w.digest(image.read_bytes()) + '.png'
        (self.legacy / 'originals' / blob).write_bytes(image.read_bytes())
        w.save(self.legacy / 'desk.json', {'version': 1, 'items': [
            {'id': 'w3-legacy-text', 'key': 'w3-legacy-text', 'name': w.LEGACY,
             'mime': 'text/plain', 'kind': 'text', 'text': w.LEGACY, 'url': '', 'blob': '', 'pinned': False},
            {'id': 'w3-legacy-original', 'key': 'w3-legacy-original', 'name': 'W3 legacy original.png',
             'mime': 'image/png', 'kind': 'image', 'text': '', 'url': '', 'blob': blob,
             'size': image.stat().st_size, 'pinned': False},
        ], 'todos': [], 'todoOnTop': True, 'todoGeometry': {}})
        for path in [*self.legacy.rglob('*'), self.legacy]:
            os.utime(path, ns=(1_600_000_000_123_456_789, 1_600_000_000_123_456_789))
        self.legacy_before = self.legacy_state()
        w.save(w.OUTPUT / 'legacy-before.json', self.legacy_before)

    def notice(self, *parts):
        def visible():
            return next((node.text or node.name for node in self.nodes()
                         if all(part in (node.text or node.name) for part in parts)), None)
        text = self.wait('visible remove acknowledgment state', visible)
        w.event('visible-remove-state', required=list(parts), text=text)
        return text

    def no_causal_success(self):
        require(not any(any(phrase in (node.text or node.name)
                            for phrase in ('已确认移除', '移除成功', '已成功移除'))
                        for node in self.nodes()), 'A current-list read claimed causal remove success')


class Peer:
    """An independent native-cookie HTTP client; never a service/controller mutation."""
    def __init__(self, host):
        address = urlsplit(host.launch_url)
        self.connection = HTTPConnection(address.hostname, address.port, timeout=6)
        self.cookie = ''
        try:
            target = address.path or '/'
            if address.query:
                target += '?' + address.query
            self.connection.request('GET', target, headers={'x-gxde-w7-peer': 'admission'})
            response = self.connection.getresponse()
            require(response.status in (302, 303), 'Independent native launch exchange failed')
            cookies = SimpleCookie()
            for key, value in response.getheaders():
                if key.lower() == 'set-cookie':
                    cookies.load(value)
            signed = [value for key, value in cookies.items() if key.startswith('dsh-auth-')]
            require(len(signed) == 1, 'Independent native authentication cookie missing or ambiguous')
            self.cookie = signed[0].OutputString(attrs=[])
            w.SECRETS.update((self.cookie, signed[0].value))
            require(len(response.read(1024 * 1024 + 1)) <= 1024 * 1024, 'Unbounded native launch response')
            w.event('peer-authenticated', status=response.status, credentialPersisted=False)
        except Exception:
            self.close()
            raise

    def request(self, payload=None):
        method = 'GET' if payload is None else 'POST'
        headers = {'Cookie': self.cookie, 'x-gxde-w7-peer': 'admission'}
        body = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(payload, separators=(',', ':')).encode()
        self.connection.request(method, w.ROUTE, body=body, headers=headers)
        response = self.connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        require(len(raw) <= 1024 * 1024, 'Unbounded peer staging response')
        w.event('peer-route-response', method=method, status=response.status,
                op=payload['op'] if payload else None,
                expectedRevision=payload['expectedRevision'] if payload else None,
                bodyBytes=len(raw), bodySha256=w.digest(raw))
        require(response.status == 200, 'Authenticated peer staging route refused the request')
        result = json.loads(raw)
        require(result.get('ok') is True, 'Peer did not receive a real service acknowledgment')
        return result['snapshot']

    def stage(self, path, revision):
        return self.request({'op': 'stage', 'expectedRevision': revision, 'items': [
            {'kind': 'file', 'name': path.name, 'mediaType': 'application/octet-stream',
             'data': base64.b64encode(path.read_bytes()).decode('ascii')}]})

    def close(self):
        self.connection.close()


def route_rows(view, source=None):
    rows = [row for row in view['requests'] if row['path'] == w.ROUTE]
    require(all(row.get('source') in ('qt', 'peer', 'observer') and row.get('connection') is not None
                and isinstance(row.get('order'), int) for row in rows), 'Incomplete staging wire provenance')
    require([row['order'] for row in rows] == sorted({row['order'] for row in rows}),
            'Staging request order is not unique and increasing')
    require(all('status' in row for row in rows), 'A staging response has no observed HTTP status')
    return [row for row in rows if source is None or row['source'] == source]


def mutations(view, source='qt'):
    rows = [row for row in route_rows(view, source) if row['method'] == 'POST']
    require(all(row.get('op') in ('stage', 'remove', 'reorder', 'update', 'bytes')
                and isinstance(row.get('expectedRevision'), int) for row in rows),
            'A staging POST lacks its parsed operation or revision')
    return [row for row in rows if row['op'] != 'bytes']


def gets(view):
    return [row for row in route_rows(view, 'qt') if row['method'] == 'GET']


class Proof(w.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.peer = None
        self.files = {}
        self.entries = {}
        self.guard_blob = None

    def start_host(self, mode='present'):
        host = Host(self.children, mode, len(self.hosts) + 1)
        self.hosts.append(host)
        return host

    def prepare_display(self, *, scenes=SCENES):
        scene = os.environ.get('W7_PORTAL_SCENE')
        require(scene in scenes and os.environ.get('W7_GEOMETRY') == '0', 'Only the selected isolated response scene may run')
        require(os.environ.get('M9_LANE') == '/mnt'
                and os.environ.get('HOME') == os.environ.get('M9_TEST_HOME') == '/mnt/profile/home'
                and os.environ.get('DSH_HOME') == '/mnt/profile/dsh', 'Private HOME/DSH_HOME contract differs')
        require('WAYLAND_DISPLAY' not in os.environ and 'GXDE_DSH_LAUNCH_URL' not in os.environ,
                'Inherited desktop or launch capability is forbidden')
        current = w.process(os.getpid())
        for kind in ('user', 'net', 'mnt', 'pid'):
            require(os.readlink('/proc/self/ns/' + kind) != os.environ['W3_OUTER_' + kind.upper()],
                    'Private namespace attestation failed')
        require({name for _, name in socket.if_nameindex()} == {'lo'}, 'Network is not private loopback-only')
        for key in ('HOME', 'DSH_HOME', 'DSH_AGENTS_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                    'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'):
            path = Path(os.environ[key]).resolve(strict=True)
            require(path.is_relative_to(w.PROFILE) and path.stat().st_uid == os.getuid()
                    and not path.stat().st_mode & 0o077, 'Private profile directory escaped its lane')
        mounts = [row.split() for row in Path('/proc/self/mountinfo').read_text().splitlines()]
        readonly = []
        for path in ('/mnt/source', '/mnt/runtime', '/mnt/qt', '/mnt/helpers'):
            mount, = [row for row in mounts if row[4] == path]
            require('ro' in mount[5].split(','), 'Source/runtime/build input is not mounted read-only')
            readonly.append(path)
        display = re.fullmatch(r':([0-9]+)(?:\.0)?', os.environ.get('DISPLAY', ''))
        require(display is not None, 'xvfb-run did not supply a local private display')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(b'\0/tmp/.X11-unix/X' + display[1].encode())
            pid, uid, _ = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        xvfb = w.process(pid)
        require(xvfb and uid == os.getuid() and Path(xvfb['exe']).name == 'Xvfb'
                and xvfb['namespaces'] == current['namespaces'], 'Display is not this sandbox’s private Xvfb')
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = str(pid)
        commands = w.RecordedCommands(self.report)
        commands.run('xdpyinfo')
        wm = self.children.start(['openbox', '--sm-disable'])
        deadline = time.monotonic() + 5
        while 'window id #' not in commands.text('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'):
            require(wm.poll() is None and time.monotonic() < deadline, 'Private window manager did not initialize')
            time.sleep(.04)
        address = 'unix:path=' + str(w.PROFILE / 'x11/access-bus')
        bus = self.children.start(['dbus-daemon', '--session', '--nofork', '--nopidfile',
                                   '--address=' + address, '--print-address=1'], protocol=True)
        observed = line(bus.stdout.fileno(), 4)
        require(observed.startswith(address), 'Accessibility bus is not private')
        os.environ['AT_SPI_BUS_ADDRESS'] = observed
        commands.run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', observed)
        self.report['isolation'] = {'process': current, 'xvfb': xvfb, 'display': os.environ['DISPLAY'],
                                    'scene': scene, 'home': os.environ['HOME'], 'dshHome': os.environ['DSH_HOME'],
                                    'readOnlyMounts': readonly, 'network': 'private loopback only',
                                    'launcher': 'separate bwrap, dbus-run-session, xvfb-run -a per scene'}
        w.save(w.OUTPUT / 'isolation.json', self.report['isolation'])

    def fixtures(self):
        original = self.ui.work / 'originals'
        original.mkdir(mode=0o700)
        names = {'A': 'same-name.bin', 'B': 'selected-b.bin', 'guard': 'retained-guard.bin', 'C': 'same-name.bin'}
        offset = 19 if os.environ['W7_PORTAL_SCENE'] == SCENES[0] else 73
        for index, (key, name) in enumerate(names.items()):
            directory = original / key
            directory.mkdir(mode=0o700)
            path = directory / name
            path.write_bytes(bytes((offset + index * 37 + n) % 256 for n in range(257 + index * 17)))
            self.files[key] = path
        untouched = original / 'never-staged.bin'
        untouched.write_bytes(bytes(reversed(range(128))))
        config = Path(os.environ['XDG_CONFIG_HOME']) / 'remove-ack-untouched.ini'
        config.write_text('[private-control]\nunchanged=true\n', encoding='ascii')
        self.protected = [*self.files.values(), untouched, config, self.ui.work / 'legacy-original.png']
        self.protected_before = [w.file_record(path, w.PROFILE) for path in self.protected]
        require(len({row['sha256'] for row in self.protected_before[:4]}) == 4,
                'The four original inputs must have distinct contents')
        self.report['originals'] = {key: w.file_record(path, w.PROFILE) for key, path in self.files.items()}
        w.save(w.OUTPUT / 'protected-before.json', self.protected_before)

    def store_root(self):
        return w.PROFILE / 'dsh/gxde/portal/hosts' / w.digest(self.scope['hostId'].encode())

    def disk(self):
        state = json.loads((self.store_root() / 'index.json').read_text())
        require(state['version'] == 1 and state['hostId'] == self.scope['hostId']
                and len(state['buckets']) == 1 and state['imports'] == [], 'Unexpected private Portal storage scope')
        snapshot = state['buckets'][0]
        require(snapshot['scope'] == self.scope, 'Authoritative disk bucket changed scope')
        return snapshot

    def protected_unchanged(self, phase):
        observed = [w.file_record(path, w.PROFILE) for path in self.protected]
        w.save(w.OUTPUT / (phase + '-protected.json'), observed)
        require(observed == self.protected_before, 'An original or unrelated file changed bytes, identity, mtime, or mode')
        self.ui.legacy_unchanged(phase)
        if self.guard_blob is not None:
            path = self.store_root() / 'blobs' / self.entries['guard']['blob']['sha256']
            require(w.file_record(path, self.store_root()) == self.guard_blob, 'Retained guard original was rewritten')

    def audit(self, host, phase, revision, keys, *, ui=False):
        view = host.observe(phase)
        snapshot = view['snapshot']
        require(snapshot['scope'] == self.scope and snapshot['revision'] == revision,
                'Service revision/scope differs from the expected committed state')
        require(view['carrier']['status'] == 200 and view['carrier']['body'] == {'ok': True, 'snapshot': snapshot},
                'Admitted service route disagrees with the registered Portal')
        require(view['modelRequests'] == 0, 'Remove-only journey prepared a model request')
        require(snapshot['items'] == [self.entries[key] for key in keys], 'Stable item IDs, contents, or order changed')
        disk = self.disk()
        w.save(w.OUTPUT / (phase + '-disk.json'), disk)
        require(disk == snapshot, 'Independent authoritative disk read disagrees with the service')
        require(view['originals'] == [{'itemId': item['id'], **item['blob']} for item in snapshot['items']],
                'Service original bytes differ from the staged stable identities')
        for item in snapshot['items']:
            record = w.file_record(self.store_root() / 'blobs' / item['blob']['sha256'], self.store_root())
            require(record['sha256'] == item['blob']['sha256'] and record['byteLength'] == item['blob']['byteLength'],
                    'Persisted original differs from its authoritative digest')
        route_rows(view)
        if ui:
            self.ui.expect_rows([self.entries[key]['name'] for key in keys])
            self.ui.capture(phase)
        self.protected_unchanged(phase)
        self.report['checkpoints'].append({'phase': phase, 'revision': revision,
                                           'itemIds': [item['id'] for item in snapshot['items']]})
        return view

    def entry(self, key, item):
        expected = self.report['originals'][key]
        require(item['kind'] == 'file' and item['name'] == self.files[key].name
                and item['blob'] == {'sha256': expected['sha256'], 'byteLength': expected['byteLength']},
                'Staged item is not the selected real original file')
        require(item['id'] not in {old['id'] for old in self.entries.values()}, 'Distinct originals reused a stable item ID')
        self.entries[key] = item
        self.report['itemIds'] = {key: value['id'] for key, value in self.entries.items()}

    def check_writes(self, view, *, removed, peer=False):
        actual = mutations(view)
        expected = [('stage', 0), ('stage', 1), ('stage', 2)]
        if removed:
            expected.append(('remove', self.n))
        require([(row['op'], row['expectedRevision']) for row in actual] == expected,
                'Qt replayed a mutation or sent an unexpected operation/revision')
        require(all(row['status'] == 200 for row in actual), 'A real Qt mutation did not generate HTTP 200')
        if removed:
            require(actual[-1]['itemIds'] == self.remove_ids, 'Remove wire did not contain exactly selected A and B in order')
        independent = mutations(view, 'peer')
        require([(row['op'], row['expectedRevision']) for row in independent] ==
                ([('stage', self.n + 1)] if peer else []), 'Independent peer did not stage C exactly once')
        require(not mutations(view, 'observer'), 'Read-only observer performed a business mutation')
        return actual[-1] if removed else None

    def blind_keys(self, host, phase, revision, keys, *, peer, notice=None):
        before = host.observe(phase + '-before')
        self.ui.key('Delete')
        self.ui.key('Return')
        self.ui.absent('确认移除')
        # Let both physical key events and any queued transport retry reach the host.
        time.sleep(.3)
        after = self.audit(host, phase, revision, keys)
        self.check_writes(after, removed=True, peer=peer)
        require(len(gets(after)) == len(gets(before)), 'Blind keys caused an implicit staging GET')
        if notice:
            self.ui.notice(notice)
            self.ui.no_causal_success()
        self.report['noReplay'].append({'phase': phase, 'keys': ['Delete', 'Return'],
                                        'qtMutations': len(mutations(after)), 'revision': revision})
        return after

    def receipt(self, value, delivery, committed):
        receipt = value['receipt']
        require(value['ok'] is True and value['diskSnapshot'] == committed,
                'Response receipt did not retain its exact commit-time authoritative bucket')
        require(receipt['itemIds'] == self.remove_ids and receipt['expectedRevision'] == self.n
                and receipt['status'] == 200 and receipt['revision'] == self.n + 1
                and receipt['bodyBytes'] > 0 and receipt['sentBytes'] == 0
                and receipt['delivery'] == delivery and receipt['connection'] is not None
                and isinstance(receipt['order'], int), 'Lost response receipt does not describe the exact zero-byte remove')
        return receipt

    def run(self):
        lost = os.environ['W7_PORTAL_SCENE'] == SCENES[1]
        host = self.start_host()
        self.ui = ui = UI(self.children, self.report)
        self.fixtures()
        ui.launch(host)
        initial = host.observe('initial-empty')
        self.scope = initial['snapshot']['scope']
        require(self.scope['workspaceId'] is None and self.scope['sessionId'] is None
                and initial['snapshot']['revision'] == 0 and initial['snapshot']['items'] == [],
                'Normal/lost dataset did not start in an independent empty global bucket')
        require(not list((w.PROFILE / 'dsh/gxde/portal/hosts').glob('*/index.json')),
                'Fresh private dataset already has a persisted Portal index')
        for index, key in enumerate(('A', 'B', 'guard'), 1):
            ui.stage_file(self.files[key])
            ui.wait('only the newly staged original selected', lambda key=key: ui.checked() == {self.files[key].name})
            staged = host.observe('physical-stage-' + key.lower())['snapshot']
            self.entry(key, staged['items'][0])
            self.audit(host, 'stage-' + key.lower(), index, list(reversed(list(self.entries))), ui=True)
        self.n = 3
        before = host.observe('before-selected-remove')
        self.check_writes(before, removed=False)
        self.guard_blob = w.file_record(self.store_root() / 'blobs' / self.entries['guard']['blob']['sha256'], self.store_root())
        self.remove_ids = [self.entries[key]['id'] for key in ('A', 'B')]
        ui.clear_selection()
        ui.click('选择 ' + self.files['A'].name)
        ui.click('选择 ' + self.files['B'].name)
        require(ui.checked() == {self.files[key].name for key in ('A', 'B')}, 'A/B selection includes the retained guard')
        ui.capture('selected-a-b-only')
        ui.click('移除')
        ui.find('确认移除', action=True)
        confirmation = self.audit(host, 'confirmation-not-a-write', self.n, ['guard', 'B', 'A'])
        self.check_writes(confirmation, removed=False)
        host.control('arm-remove', itemIds=self.remove_ids, expectedRevision=self.n)
        w.event('physical-remove-confirmation', itemIds=self.remove_ids, expectedRevision=self.n)
        ui.click('确认移除')
        ui.absent('确认移除')
        committed = ui.wait('real remove commit on authoritative disk',
                            lambda: (value if (value := self.disk())['revision'] == self.n + 1 else None), 8)
        require(committed == {'scope': self.scope, 'revision': self.n + 1, 'items': [self.entries['guard']]},
                'Remove commit changed anything except selected A and B')
        w.save(w.OUTPUT / 'remove-commit-disk.json', committed)
        held = None
        if lost:
            held = self.receipt(host.control('held-remove'), 'held', committed)
            ui.no_causal_success()
            ui.no_legacy_rows()
            ui.capture('real-response-held-zero-bytes')
        else:
            self.report['acknowledgment'] = ui.notice('已确认移除')
            ui.expect_rows([self.files['guard'].name])
            ui.capture('real-200-acknowledged')
        removed = self.audit(host, 'remove-committed', self.n + 1, ['guard'])
        remove_row = self.check_writes(removed, removed=True)
        if lost:
            require(held['order'] == remove_row['order'] and held['connection'] == remove_row['connection'],
                    'Held response belongs to another request/socket')
        else:
            receipt = removed['removeAck']['receipt']
            require(receipt['delivery'] == 'delivered' and receipt['sentBytes'] > 0
                    and receipt['order'] == remove_row['order'] and receipt['connection'] == remove_row['connection']
                    and receipt['itemIds'] == self.remove_ids and removed['removeAck']['diskSnapshot'] == committed,
                    'Normal UI acknowledgment did not match the completed response and durable removal')
        self.report['removeWire'] = remove_row
        self.peer = Peer(host)
        require(self.peer.request() == committed, 'Independent admitted peer did not observe the committed removal')
        peer_snapshot = self.peer.stage(self.files['C'], self.n + 1)
        self.entry('C', peer_snapshot['items'][0])
        final = {'scope': self.scope, 'revision': self.n + 2,
                 'items': [self.entries['C'], self.entries['guard']]}
        require(peer_snapshot == final, 'Peer stage did not advance only n+1 to n+2')
        advanced = self.audit(host, 'peer-c-after-remove', self.n + 2, ['C', 'guard'])
        self.check_writes(advanced, removed=True, peer=True)
        peer_row, = mutations(advanced, 'peer')
        observer_connections = {row['connection'] for row in route_rows(advanced, 'observer')}
        require(peer_row['order'] > remove_row['order'] and peer_row['status'] == 200
                and peer_row['connection'] != remove_row['connection']
                and not {peer_row['connection'], remove_row['connection']} & observer_connections,
                'Peer/Qt/observer are not independent socket identities in real event order')
        require(not ui.checked() & {self.files['guard'].name}, 'Unselected guard became selected during removal')
        if lost:
            still_held = self.receipt(host.control('held-remove'), 'held', committed)
            require(still_held == held and self.disk() == final, 'Original response was not held across independent peer stage')
            self.blind_keys(host, 'pending-no-replay', self.n + 2, ['C', 'guard'], peer=True)
            identity = w.process(host.child.pid)
            dropped = self.receipt(host.control('drop-remove'), 'dropped', committed)
            require(dropped == {**held, 'delivery': 'dropped'}, 'Drop did not cut exactly the still-held original response')
            require(w.process(host.child.pid)['startTicks'] == identity['startTicks'] and host.child.poll() is None,
                    'Dropping one response restarted or killed the host')
            self.report['unknown'] = ui.notice('移除结果待核对')
            ui.no_causal_success()
            ui.no_legacy_rows()
            ui.capture('lost-response-unknown')
            require(self.peer.request() == final, 'Other admitted traffic stopped after dropping the remove response')
            unknown = self.blind_keys(host, 'unknown-no-replay', self.n + 2, ['C', 'guard'],
                                      peer=True, notice='移除结果待核对')
            require(len(gets(unknown)) == len(gets(confirmation)), 'Response loss automatically refreshed the staging list')
            ui.no_legacy_rows()
            storage = w.business_storage()
            ui.click(REFRESH)
            self.report['reconciliation'] = ui.notice('已核对', '当前列表')
            ui.no_causal_success()
            refreshed = self.audit(host, 'explicit-read-only-reconciliation', self.n + 2, ['C', 'guard'], ui=True)
            self.check_writes(refreshed, removed=True, peer=True)
            fresh_gets = [row for row in gets(refreshed) if row['order'] > unknown['requests'][-1]['order']]
            require(len(fresh_gets) == 1 and fresh_gets[0]['status'] == 200
                    and fresh_gets[0]['connection'] != held['connection'],
                    'Explicit reconciliation was not one GET on a replacement Qt TCP connection')
            require(w.business_storage() == storage, 'Explicit refresh wrote the index or stored originals')
            require(not ui.checked(), 'Fresh C inherited a selection from removed A with the same display name')
            self.report['delivery'] = {'held': held, 'dropped': dropped, 'refreshGet': fresh_gets[0]}
            self.blind_keys(host, 'reconciled-no-replay', self.n + 2, ['C', 'guard'], peer=True)
        else:
            self.blind_keys(host, 'acknowledged-no-replay', self.n + 2, ['C', 'guard'], peer=True)
            self.report['delivery'] = {'receipt': receipt, 'acknowledgedByUi': True}
        final_view = host.observe('before-cold-qt')
        self.check_writes(final_view, removed=True, peer=True)
        self.report['firstHostRequests'] = route_rows(final_view)
        old_qt = w.process(ui.main.pid)
        ui.close_qt()
        persisted = w.business_storage()
        ui.launch(host)
        cold_qt = self.audit(host, 'cold-qt-same-host', self.n + 2, ['C', 'guard'], ui=True)
        self.check_writes(cold_qt, removed=True, peer=True)
        require(ui.main.pid != old_qt['pid'] and not ui.checked(), 'Qt was not cold or selected the fresh peer item')
        require(w.business_storage() == persisted, 'Cold Qt launch wrote authoritative storage')
        new_gets = [row for row in gets(cold_qt) if row['order'] > final_view['requests'][-1]['order']]
        require(new_gets and all(row['status'] == 200 and row['connection'] != remove_row['connection'] for row in new_gets),
                'Cold Qt did not read through a new authenticated TCP connection')
        self.report['qtReopen'] = {'before': old_qt, 'after': w.process(ui.main.pid), 'gets': new_gets}
        ui.close_qt()
        self.peer.close()
        self.peer = None
        host.close()
        persisted = w.business_storage()
        previous_runtime = host.initial['runtime']
        host = self.start_host()
        require(host.initial['snapshot'] == final and host.initial['runtime'] == previous_runtime,
                'Cold host changed the registered service dataset or stock runtime')
        require(w.business_storage() == persisted, 'Cold host rewrote authoritative storage')
        ui.launch(host)
        reopened = self.audit(host, 'cold-qt-and-host', self.n + 2, ['C', 'guard'], ui=True)
        require(not mutations(reopened) and not mutations(reopened, 'peer') and not ui.checked(),
                'Cold reopen replayed a mutation or selected fresh peer content')
        require(w.business_storage() == persisted, 'Cold reopen changed business records')
        self.report['reopenedHostRequests'] = route_rows(reopened)
        self.report['revisionChain'] = [self.n, committed['revision'], final['revision']]
        self.report['finalSnapshot'] = final
        self.report['finalStorage'] = w.business_storage()
        self.report['causality'] = 'Only the delivered normal response acknowledges removal; a fresh list is not causal proof.'
        ui.close_qt()
        host.close()
        self.protected_unchanged('final')

    def cleanup(self):
        if self.peer is not None:
            self.peer.close()
            self.peer = None
        super().cleanup()


def main():
    os.umask(0o077)
    report = {'test': 'portal_remove_ack_x11', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'children': [], 'checkpoints': [], 'cleanupErrors': [], 'noReplay': []}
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
                'An owned process failed orderly cleanup')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__,
                           'message': str(error) if isinstance(error, AssertionError) else
                           'Private remove acknowledgment acceptance failed; see last action and child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'scene': report['scene'], 'status': report['status'],
                              'revisionChain': report.get('revisionChain'), 'evidence': 'result.json'})
    print(marker, report['test'], report['scene'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
