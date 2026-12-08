#!/usr/bin/env python3
"""F032: a hidden nonempty stock Portal must ignore an independent held QDrag.

Run only as global-drag-nonempty in the existing isolated namespace launcher.
The sole allowed write is a synthetic sentinel staged through the signed HTTP
route before Qt starts. No clipboard operation, legacy seed, or host mutation
hook is used. Process output is hashed; source receipts stay in memory.
"""
from __future__ import annotations

from collections import Counter
import ctypes as C
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portal_popup_x11 as popup
from attachments.verify import require
from portal_single_writer import desktop as w
from portal_single_writer import global_drag_x11 as drag
from portal_single_writer import remove_ack_x11 as private

SCENE = 'global-drag-nonempty'
NEUTRAL_POINT = (1598, 998)  # The launcher's private 1600x1000 root, outside our clients.


class DragProof(drag.DragProof):
    def __init__(self, args, stack, report, owner):
        # Reuse the native/UI/gesture helpers, but not the old file-backed raw
        # process logs. Children drains diagnostics to counts and hashes only.
        self.owner, self.args, self.root, self.result = owner, args, w.PROFILE, report
        self.native = popup.Native(self.root)
        stack.callback(self.native.close)
        self.access = popup.WindowAccessibility()
        stack.callback(self.access.close)
        self.source = None
        self.source_rows, self.source_buffer = [], b''
        self.down = False
        self.app = owner.children.start([args.app, '--daemon'],
                                        env=dict(os.environ, GXDE_DSH_LAUNCH_URL=owner.host.launch_url))
        stack.callback(owner.children.terminate, self.app, 'daemon-exit')
        self.until(lambda: self.access._root(self.app.pid), 'Shipping Qt accessibility did not start', 10)
        self.attest_binary(self.app, args.app, report['binaries']['app'])
        self.file = self.root / 'F032-distinct-drag-original.txt'
        self.file.write_bytes(b'F032 owned drag original, distinct from the staged sentinel.\n')
        self.original_before = w.file_record(self.file, self.root)
        self.file_hash = self.original_before['sha256']
        require(self.file_hash != owner.sentinel_before['sha256'], 'Drag and sentinel must be distinct originals')
        self.source = owner.children.start([args.source, '--drag-file', self.file], protocol=True)
        stack.enter_context(self.source.stdout)
        stack.enter_context(self.source.stdin)
        stack.callback(owner.children.terminate, self.source, 'source-exit')
        stack.callback(self.release_on_exit)
        os.set_blocking(self.source.stdout.fileno(), False)
        self.until(lambda: self.read_source(), 'Independent source did not become ready')
        ready, = self.source_rows
        require(ready['event'] == 'source-ready' and ready['sourcePid'] == self.source.pid
                and ready['fileUrl'] == self.file.as_uri()
                and ready['byteLength'] == self.original_before['byteLength'], 'Unexpected source-ready receipt')
        self.attest_binary(self.source, args.source, report['binaries']['source'])
        require(self.source.pid != self.app.pid, 'QDrag must originate in a separate process')
        self.source_xid = self.until(lambda: self.window(popup.SOURCE), 'Independent source did not map')['xid']
        popup._run('xdotool', 'windowsize', '--sync', self.source_xid, 350, 280,
                   'windowmove', '--sync', self.source_xid, 40, 680)
        identity = self.native.describe(self.source_xid)
        require(identity.get('pid') == self.source.pid and identity.get('wmClass'), 'Incomplete source identity')
        self.native.classes[identity['wmClass']] = self.source.pid
        report['processes'] = {'desktopPid': self.app.pid, 'sourcePid': self.source.pid,
                               'sourceWindow': self.source_xid, 'hostPid': owner.host.child.pid}
        report['dragOriginal'] = self.original_before

    def read_source(self):
        chunk = self.source.stdout.read(4096)
        if chunk:
            self.source_buffer += chunk
            require(len(self.source_buffer) <= 4096, 'Unbounded independent source receipt')
            lines = self.source_buffer.split(b'\n')
            self.source_buffer = lines.pop()
            for line in lines:
                self.source_rows.append(json.loads(line))
            require(len(self.source_rows) <= 3, 'More than one source gesture was observed')
        return self.source_rows

    def forward(self, option):
        require(option in ('--chat', '--portal'), 'Unexpected shipping CLI intent')
        child = self.owner.children.start([self.args.app, option])
        require(self.owner.children.finish(child, 'ordinary-cli-forward', timeout=6) == 0
                and self.app.poll() is None, 'Shipping CLI intent did not reach the daemon')

    def input(self, *args):
        # These are fixture-generated commands, not an input recorder. Persist
        # only their count/timing, never a keyboard, pointer or clipboard stream.
        record = {'beginNs': time.monotonic_ns()}
        self.result.setdefault('gestureInputs', []).append(record)
        try:
            return popup._run(*args)
        finally:
            record['endNs'] = time.monotonic_ns()

    def neutral_target(self):
        root, child, mask = C.c_ulong(), C.c_ulong(), C.c_uint()
        rx, ry, wx, wy = C.c_int(), C.c_int(), C.c_int(), C.c_int()
        require(self.native.x.XQueryPointer(self.native.display, self.native.root,
                C.byref(root), C.byref(child), C.byref(rx), C.byref(ry),
                C.byref(wx), C.byref(wy), C.byref(mask)), 'Cannot observe the neutral pointer target')
        require((rx.value, ry.value) == NEUTRAL_POINT, 'The held pointer left the neutral target')
        target = child.value or root.value
        require(not self.native.property(target, 'XdndAware') and not self.native.property(target, 'XdndProxy'),
                'The supposed neutral target advertises an Xdnd receiver')
        return {'rootXid': root.value, 'targetXid': target, 'xdndAware': False, 'point': list(NEUTRAL_POINT)}

    def observe(self, row, duration, condition):
        held = 'neutralTarget' not in row
        if held:
            self.input('xdotool', 'mousemove', *NEUTRAL_POINT)
            row['neutralTarget'] = self.neutral_target()
            row['selectionOwner'] = self.native.selection()
            require(row['selectionOwner'], 'No live XdndSelection while entering the neutral target')
            begin = len(row.get('samples', []))

        def observed(sample):
            require(self.app.poll() is None and self.source.poll() is None and self.owner.host.child.poll() is None,
                    'A private actor exited during the observed interval')
            if held:
                require(sample['xdndOwner'] == row['selectionOwner'], 'The live XdndSelection owner changed')
                self.neutral_target()
            condition(sample)

        super().observe(row, duration, observed)
        if held:
            row['heldObservedNs'] = row['samples'][-1]['observedNs'] - row['samples'][begin]['observedNs']
            require(row['heldObservedNs'] >= 4 * popup.SHORT_BOUND_NS,
                    'Held neutral observation did not extend well beyond the 80-ms gate')

    def gesture(self, name, **options):
        index = len(self.result['steps'])
        try:
            return super().gesture(name, **options)
        finally:
            # The base helper validates the owned URI and receipt in memory.
            # Persist only safe source activity, not even the synthetic URI body.
            if len(self.result['steps']) > index:
                row = self.result['steps'][index]
                offered = row.pop('offered', None)
                transaction = row.pop('transaction', [])
                row['sourceActivity'] = {
                    'offeredFileCount': len(offered['urls']) if offered else 0,
                    'formats': offered['formats'] if offered else [],
                    'fixtureSha256': self.file_hash,
                    'started': sum(item['event'] == 'drag-started' for item in transaction),
                    'finished': sum(item['event'] == 'drag-finished' for item in transaction),
                    'ignored': sum(item.get('dropAction') == 'ignore' for item in transaction),
                    'copied': sum(item.get('dropAction') == 'copy' for item in transaction),
                }

    def evidence(self):
        self.native.pump()
        self.read_source()
        self.result['nativeObservation'] = {
            'eventCounts': dict(Counter(event['kind'] for event in self.native.events)),
            'disappearedWindowReads': self.native.bad_windows, 'unexpectedXErrors': self.native.errors,
            'timeDomain': 'observer CLOCK_MONOTONIC; not paint or calibrated input latency',
            'rawInputPersisted': False,
        }
        self.result['sourceReceiptCounts'] = dict(Counter(row['event'] for row in self.source_rows))
        self.result['sourceReceiptIncompleteBytes'] = len(self.source_buffer)


class Proof(private.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.host = self.popup = None
        self.seeded_snapshot = self.seeded_storage = None
        self.request_keys = []

    def seed(self):
        initial = self.host.initial['snapshot']
        require(initial is not None and initial['revision'] == 0 and initial['items'] == [],
                'A new private stock service must start without prior business data')
        self.scope = initial['scope']
        require(self.scope['workspaceId'] is None and self.scope['sessionId'] is None,
                'The service is not using the global desktop staging scope')
        self.sentinel = w.PROFILE / 'F032-staging-sentinel.bin'
        self.sentinel.write_bytes(bytes((23 + index * 37) % 256 for index in range(257)))
        self.sentinel_before = w.file_record(self.sentinel, w.PROFILE)
        peer = private.Peer(self.host)
        try:
            snapshot = peer.stage(self.sentinel, initial['revision'])
        finally:
            peer.close()
        require(snapshot['scope'] == self.scope and snapshot['revision'] == 1 and len(snapshot['items']) == 1,
                'The supported signed stage route did not commit exactly one sentinel')
        item, = snapshot['items']
        require(isinstance(item['id'], str) and item['id'] and item['kind'] == 'file'
                and item['name'] == self.sentinel.name
                and item['blob'] == {key: self.sentinel_before[key] for key in ('sha256', 'byteLength')},
                'Acknowledged sentinel identity or original bytes differ from the explicit fixture')
        view = self.host.observe('sentinel-route-ack')
        self.seed_writes = [r for r in view['requests'] if r['path'] == w.ROUTE and r['method'] not in ('GET', 'HEAD')]
        require(len(self.seed_writes) == 1 and self.seed_writes[0]['method'] == 'POST'
                and self.seed_writes[0]['status'] == 200, 'Sentinel setup did not make exactly one successful staging write')
        self.seed_last_order = max(r['order'] for r in view['requests'])
        self.seeded_snapshot, self.seeded_storage = snapshot, w.business_storage()
        self.report['seed'] = {'route': w.ROUTE, 'op': 'stage', 'expectedRevision': 0, 'committedRevision': 1,
                               'itemId': item['id'], 'original': self.sentinel_before,
                               'writeRequestOrder': self.seed_writes[0]['order'],
                               'attribution': 'Explicit authenticated peer POST completed and peer closed before Qt launch; '
                                              'the passive host labels all non-observer traffic qt.'}
        self.report['seededSnapshot'] = snapshot
        self.report['seededStorage'] = self.seeded_storage
        self.audit('seeded-before-daemon', view=view, attached=False)

    def audit(self, phase, *, view=None, attached=True):
        view = self.host.observe(phase) if view is None else view
        snapshot = view['snapshot']
        require(snapshot == self.seeded_snapshot, 'The sentinel item, ID, revision or scope changed')
        require(view['carrier']['status'] == 200 and view['carrier']['body'] == {'ok': True, 'snapshot': snapshot},
                'The authenticated stock route disagrees with the live Portal service')
        require(self.disk() == snapshot, 'Authoritative Portal index disagrees with the unchanged sentinel')
        item, = snapshot['items']
        require(view['originals'] == [{'itemId': item['id'], **item['blob']}],
                'The service original differs from the retained sentinel bytes')
        requests = view['requests']
        keys = [(r['order'], r['method'], r['path'], r['source']) for r in requests]
        require(keys[:len(self.request_keys)] == self.request_keys
                and [r['order'] for r in requests] == sorted({r['order'] for r in requests}),
                'Host request evidence is not cumulative and uniquely ordered')
        self.request_keys = keys
        writes = [r for r in requests if r['path'] == w.ROUTE and r['method'] not in ('GET', 'HEAD')]
        require(writes == self.seed_writes, 'A post-seed action caused a staging write from some source')
        require(view['modelRequests'] == 0 and not any(r['path'] == '/api/session/prompt' for r in requests),
                'The nonempty drag requested a model or submitted a prompt')
        daemon_gets = [r for r in requests if r['order'] > self.seed_last_order and r['path'] == w.ROUTE
                       and r['source'] == 'qt' and r['method'] == 'GET' and r.get('status') == 200]
        if attached:
            require(daemon_gets, 'The daemon never completed its own staging GET after the seed client closed')
        storage = w.business_storage()
        require(storage == self.seeded_storage, 'The authoritative index or CAS inventory/bytes/identity changed')
        require(w.file_record(self.sentinel, w.PROFILE) == self.sentinel_before, 'The sentinel original changed')
        if self.popup is not None:
            require(w.file_record(self.popup.file, w.PROFILE) == self.popup.original_before,
                    'The independent drag original changed bytes, identity, mode or mtime')
            require(not self.popup.desk(), 'A drag populated the obsolete local desk instead of the stock service')
        record = {'phase': phase, 'observedNs': time.monotonic_ns(), 'revision': snapshot['revision'],
                  'itemIds': [item['id']], 'requests': len(requests), 'daemonStagingGets': len(daemon_gets),
                  'writesSinceSeed': 0, 'modelRequests': 0, 'promptRequests': 0, 'storage': storage}
        self.report['checkpoints'].append(record)
        self.report['cumulativeRequests'] = requests
        self.report['finalSnapshot'], self.report['finalStorage'] = snapshot, storage
        return record

    def run(self):
        args = SimpleNamespace(app=Path(os.environ['W3_APP']).resolve(strict=True),
                               source=Path(os.environ['W3_CLIPBOARD']).resolve(strict=True), artifacts=w.OUTPUT)
        require(args.app != args.source and args.app.is_relative_to('/mnt/installation/bin')
                and Path('/mnt/installation/share').is_dir(), 'Use the full installed shipping desktop prefix')
        mounts = [line.split() for line in Path('/proc/self/mountinfo').read_text().splitlines()]
        installation, = [line for line in mounts if line[4] == '/mnt/installation']
        require('ro' in installation[5].split(','), 'The shipping installation must be mounted read-only')
        self.report['binaries'] = {'app': popup.identity(args.app), 'source': popup.identity(args.source)}
        self.host = self.start_host()
        self.report['runtime'] = self.host.initial['runtime']
        self.seed()
        with w.Infrastructure(self.report) as stack:
            self.popup = ui = DragProof(args, stack, self.report, self)
            try:
                def open_settings():
                    # The connected workspace exposes Settings in its sidebar, not a connection banner.
                    ui.forward('--chat')
                    window = ui.until(lambda: ui.window(popup.MAIN), 'Workbench did not map')
                    popup._run('xdotool', 'windowsize', '--sync', window['xid'], 880, 900,
                               'windowmove', '--sync', window['xid'], 10, 40, 'windowactivate', '--sync', window['xid'])
                    ui.click(popup.MAIN, '设置')
                    ui.scroll_to_popup_switch(window)
                def attached():
                    checkpoint = self.audit('daemon-attachment', attached=False)
                    return checkpoint if checkpoint['daemonStagingGets'] else None
                attachment = ui.until(attached, 'The installed daemon did not attach to the seeded stock service', 20)
                require(not ui.window(popup.PORTAL), 'A fresh daemon unexpectedly mapped the nonempty Portal')
                open_settings()
                self.report['connection'] = {'authenticatedDaemonStagingGets': attachment['daemonStagingGets'],
                                             'settingsWindow': ui.window(popup.SETTINGS)}
                if ui.checked(popup.SETTINGS):
                    ui.set_switch(popup.SETTINGS, False)
                ui.leave_settings()
                manual = ui.manual()
                require(not ui.checked(popup.PORTAL), 'The Portal surface did not share the main OFF preference')
                ui.control(popup.PORTAL, '内容操作 ' + self.sentinel.name)
                self.report['manualSentinel'] = {
                    'window': manual, 'itemId': self.seeded_snapshot['items'][0]['id'],
                    'crop': ui.capture(popup.PORTAL, '内容操作 ' + self.sentinel.name, 'sentinel-row'),
                }
                ui.set_switch(popup.PORTAL, True)
                require(ui.preference() is True, 'Actual Portal switch did not persist ON')
                ui.hide()
                open_settings()
                require(ui.checked(popup.SETTINGS), 'The main surface did not share the Portal ON transition')
                ui.leave_settings()
                require(not ui.window(popup.PORTAL) and ui.preference() is True,
                        'The manually hidden nonempty Portal is not ready with automatic popup ON')
                self.report['onBeforeDrag'] = {'observedNs': time.monotonic_ns(), 'sharedSwitch': True,
                                               'portalMapped': False, 'sentinelId': self.seeded_snapshot['items'][0]['id']}
                ui.exercise_gesture('enabled-held-hidden-nonempty', escape=True)
                require(ui.preference() is True, 'The ignored drag changed the shared popup preference')
                require(len(ui.source_rows) == 3 and not ui.source_buffer,
                        'The single held gesture lacks a complete independent source receipt')
                self.audit('after-nonempty-gesture')
            finally:
                ui.release_on_exit()
                ui.evidence()
                self.audit('before-actors-exit')

    def cleanup(self):
        try:
            if self.seeded_snapshot is not None and self.host.child.poll() is None:
                self.audit('after-actors-exit', attached=self.popup is not None)
        finally:
            super().cleanup()


def main():
    os.umask(0o077)
    report = {'test': 'portal_nonempty_drag_x11', 'feature': 'F032', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'steps': [], 'children': [], 'infrastructure': [],
              'checkpoints': [], 'cleanupErrors': [],
              'limits': ['Owned Linux/X11 only; native maps/focus, not paint, remote delivery or other platforms.',
                         'One already-nonempty sentinel; no claim for staging concurrently during the admission delay.',
                         'No clipboard reads or clipboard-empty assertions; only explicit fixture URI drag and signed seed.']}
    proof = Proof(report)
    try:
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        try:
            proof.prepare_display(scenes=(SCENE,))
            os.environ.update(LANGUAGE='zh_CN', LC_MESSAGES='zh_CN.UTF-8')
            proof.run()
        finally:
            proof.cleanup()
        require(not report['cleanupErrors'] and not any(child.get('forcedKill') for child in report['children']),
                'An owned process failed orderly cleanup')
        require(w.business_storage() == proof.seeded_storage, 'Service shutdown changed authoritative business files')
        require(w.file_record(proof.sentinel, w.PROFILE) == proof.sentinel_before
                and w.file_record(proof.popup.file, w.PROFILE) == proof.popup.original_before,
                'An owned original changed during shutdown')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__,
                           'message': str(error) if isinstance(error, AssertionError) else
                           'Private nonempty drag failed; inspect safe checkpoints and owned child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'status': report['status'], 'evidence': 'result.json'})
    print(marker, report['test'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
