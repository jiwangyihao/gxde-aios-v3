#!/usr/bin/env python3
"""F032: installed daemon, independent physical QDrag, and a private stock Portal."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portal_popup_x11 as popup
from attachments.verify import require
from portal_single_writer import desktop as w
from portal_single_writer import remove_ack_x11 as private

SCENE = 'global-drag'
# Deliberately leave half the admission interval unused, not a near-80-ms pass.
EARLY_BOUND_NS = popup.SHORT_BOUND_NS // 2


class DragProof(popup.Proof):
    def __init__(self, args, stack, report, owner):
        self.owner = owner
        super().__init__(args, w.PROFILE, stack, report,
                         app_env=dict(os.environ, GXDE_DSH_LAUNCH_URL=owner.host.launch_url))
        self.original_before = w.file_record(self.file, self.root)
        report['originalBefore'] = self.original_before
        report['launches'] = [{'argv': [str(args.app), '--daemon'], 'pid': self.app.pid},
                              {'argv': [str(args.source), '--drag-file', str(self.file)], 'pid': self.source.pid}]

    def forward(self, option):
        w.event('ordinary-cli-forward', argv=[str(self.args.app), option], daemonPid=self.app.pid)
        super().forward(option)

    def focus(self, row, sample):
        require(sample['focusPid'] == self.source.pid
                and sample['focusWindow'] == row['baseline']['focusWindow']
                and sample['activeWindow'] == self.source_xid,
                'The exact independent-source focus or active XID changed during the gesture')

    def observe(self, row, duration, condition):
        def observed(sample):
            condition(sample)
            self.focus(row, sample)
            sample['portalWindow'] = self.window(popup.PORTAL)
            phase = 'held' if sample['button1Down'] else 'released'
            checkpoints = row.setdefault('serviceDuring', {})
            if phase not in checkpoints:
                checkpoints[phase] = self.owner.audit(row['step'] + '-' + phase)
        super().observe(row, duration, observed)

    def native_gesture(self, row, *, automatic=False):
        self.native.pump()
        row['nativeEventEnd'] = len(self.native.events)
        events = self.native.events[row['nativeEventBegin']:row['nativeEventEnd']]
        for key in ('baseline', 'beforeEscape', 'returnedWhileHeld', 'released'):
            if key in row:
                self.focus(row, row[key])
        require(not any(event['kind'] == 'focus-out' and event['mode'] == 0
                        and event['identity']['xid'] == row['baseline']['focusWindow'] for event in events),
                'Native FocusOut shows the independent source lost normal keyboard focus')
        require(not any(event['kind'] == 'focus-in' and event['mode'] == 0
                        and event['identity'].get('pid') != self.source.pid for event in events),
                'Native FocusIn transferred normal keyboard focus to another process')
        require(all(event['activeWindow'] == self.source_xid for event in events
                    if event['kind'] == 'active-window-property'),
                'A native active-window notification left the independent source')
        maps = [event for event in events if event['kind'] == 'map'
                and event['identity'].get('pid') == self.app.pid]
        row['nativeMaps'] = maps
        row['nativeUnmaps'] = [event for event in events if event['kind'] == 'unmap'
                              and event['identity'].get('pid') == self.app.pid]
        if automatic:
            xid = row['heldPortal']['xid']
            require(any(event['identity']['xid'] == xid for event in maps)
                    and any(sample['button1Down'] and sample['portalWindow']
                            and sample['portalWindow']['xid'] == xid for sample in row['samples']),
                    'No native Portal map was witnessed while the real drag button was held')
            require(any(event['identity']['xid'] == xid for event in row['nativeUnmaps']),
                    'The empty automatic Portal did not produce a native unmap after cancellation')
            hidden = False
            for event in events:
                if event['kind'] == 'unmap' and event['identity']['xid'] == xid:
                    hidden = True
                if hidden:
                    require(not (event['kind'] == 'map' and event['identity'].get('pid') == self.app.pid),
                            'A shipping window remapped after the cancelled automatic Portal hid')
        else:
            self.require_no_maps(row['nativeEventBegin'])
        require(row['samples'][-1]['observedNs'] - row['returnObservedNs'] >= int(popup.AFTER_SECONDS * 1e9),
                'Post-return native observation did not extend well past the admission deadline')

    def exercise_gesture(self, name, **options):
        before = self.owner.audit(name + '-before')
        index = len(self.result['steps'])
        try:
            row = self.gesture(name, **options)
        finally:
            if len(self.result['steps']) > index:
                self.result['steps'][index]['serviceBefore'] = before
        row['passed'] = False
        self.native_gesture(row, automatic=options.get('automatic', False))
        row['serviceAfter'] = self.owner.audit(name + '-after')
        row['passed'] = True
        return row

    def delayed_dispatch(self):
        # Stop only our attested daemon. Xvfb, the source, AT-SPI and the host keep
        # running, so real selection notifications queue while the physical drag ends.
        row = None
        before = self.native.mark()
        signals = []
        self.result['delayedDispatch'] = {'daemonPid': self.app.pid, 'signals': signals,
                                          'nativeEventBegin': before}
        def send(value):
            action = {'pid': self.app.pid, 'signal': value.name, 'beginNs': time.monotonic_ns()}
            signals.append(action)
            self.app.send_signal(value)
            action['endNs'] = time.monotonic_ns()
            w.event('owned-daemon-signal', **action)
        def stopped():
            status = (Path('/proc') / str(self.app.pid) / 'status').read_text()
            state = next(line.split()[1] for line in status.splitlines() if line.startswith('State:'))
            return state in ('T', 't')
        try:
            send(signal.SIGSTOP)
            self.until(stopped, 'The owned daemon did not enter its stopped state')
            row = self.exercise_gesture('enabled-delayed-dispatch-release', short=True,
                                       short_bound_ns=EARLY_BOUND_NS)
            row['passed'] = False
            require(stopped(), 'The test-owned daemon resumed before the completed early-release observation')
        finally:
            send(signal.SIGCONT)
        self.until(lambda: not stopped(), 'The owned daemon did not resume')
        row['resumeObservedNs'] = time.monotonic_ns()
        def resumed(sample):
            require(not sample['button1Down'], 'Physical button 1 remained down after the delayed release')
            self.require_no_maps(before)
        self.observe(row, popup.AFTER_SECONDS, resumed)
        self.native_gesture(row)
        row['serviceAfterResume'] = self.owner.audit('delayed-dispatch-after-resume')
        self.result['delayedDispatch']['nativeEventEnd'] = len(self.native.events)
        row['passed'] = True


class Proof(private.Proof):
    def __init__(self, report):
        super().__init__(report)
        self.popup = None
        self.host = None
        self.initial_snapshot = None
        self.initial_storage = None
        self.request_keys = []

    def audit(self, phase, *, view=None, attached=True):
        view = self.host.observe(phase) if view is None else view
        snapshot = view['snapshot']
        require(snapshot is not None and snapshot == self.initial_snapshot
                and snapshot['revision'] == 0 and snapshot['items'] == [],
                'The real stock Portal bucket changed from its virgin empty revision')
        require(snapshot['scope']['workspaceId'] is None and snapshot['scope']['sessionId'] is None,
                'The daemon is not observing the global desktop service bucket')
        require(view['carrier']['status'] == 200 and view['carrier']['body']['ok'] is True
                and view['carrier']['body']['snapshot'] == snapshot,
                'The authenticated staging GET differs from the real stock service')
        requests = view['requests']
        keys = [(r['order'], r['method'], r['path'], r['source']) for r in requests]
        require(keys[:len(self.request_keys)] == self.request_keys
                and [r['order'] for r in requests] == sorted({r['order'] for r in requests}),
                'Host request evidence is not cumulative and uniquely ordered')
        self.request_keys = keys
        route = [r for r in requests if r['path'] == w.ROUTE]
        # The default stock observer does not parse POST bodies. Reject every
        # non-read staging method, from every source, rather than guessing an op.
        writes = [r for r in route if r['method'] not in ('GET', 'HEAD')]
        qt_gets = [r for r in route if r['source'] == 'qt' and r['method'] == 'GET' and r.get('status') == 200]
        require(not writes, 'A stimulus caused a service business write from some source')
        require(view['modelRequests'] == 0 and not any(r['path'] == '/api/session/prompt' for r in requests),
                'A popup-only gesture requested a model or submitted a prompt')
        if attached:
            require(qt_gets, 'The installed daemon never completed its own real staging GET')
        storage = w.business_storage()
        require(storage == self.initial_storage, 'The authoritative index or CAS inventory/bytes/identity changed')
        original = None
        if self.popup is not None:
            original = w.file_record(self.popup.file, self.popup.root)
            require(original == self.popup.original_before,
                    'A drag changed the owned original bytes, size, mode, inode or mtime')
            require(not self.popup.desk(), 'An ignored daemon drag created local staged content')
        record = {'phase': phase, 'observedNs': time.monotonic_ns(), 'revision': 0, 'items': [],
                  'requests': len(requests), 'stagingGetsByDaemon': len(qt_gets),
                  'businessWritesAllSources': len(writes), 'modelRequests': view['modelRequests'],
                  'promptRequests': 0, 'original': original, 'storage': storage}
        self.report['checkpoints'].append(record)
        self.report['cumulativeRequests'] = requests
        self.report['finalSnapshot'] = snapshot
        self.report['finalStorage'] = storage
        return record

    def run(self):
        self.host = self.start_host()
        self.initial_snapshot = self.host.initial['snapshot']
        self.initial_storage = w.business_storage()
        self.report['runtime'] = self.host.initial['runtime']
        self.report['initialStorage'] = self.initial_storage
        self.audit('before-daemon', view=self.host.initial, attached=False)
        args = SimpleNamespace(app=Path(os.environ['W3_APP']).resolve(strict=True),
                               source=Path(os.environ['W3_CLIPBOARD']).resolve(strict=True), artifacts=w.OUTPUT)
        require(args.app != args.source, 'The source must be a separate independent executable')
        self.report['binaries'] = {'app': popup.identity(args.app), 'source': popup.identity(args.source)}
        with w.Infrastructure(self.report) as stack:
            self.popup = ui = DragProof(args, stack, self.report, self)
            try:
                def attached():
                    view = self.host.observe('daemon-attachment')
                    self.audit('daemon-attachment', view=view, attached=False)
                    if any(r['path'] == w.ROUTE and r['source'] == 'qt' and r['method'] == 'GET'
                           and r.get('status') == 200 for r in view['requests']):
                        return view
                    time.sleep(.04)
                    return None
                ui.until(attached, 'The installed daemon did not attach to the private stock staging service', 20)
                require(not ui.window(popup.PORTAL) and ui.preference() is None,
                        'A fresh daemon unexpectedly mapped Portal or inherited a popup preference')
                require(ui.settings() == 'DSH 已连接', 'The genuine settings header does not show the attached DSH')
                require(ui.checked(popup.SETTINGS), 'The fresh genuine workbench switch is not enabled')
                ui.set_switch(popup.SETTINGS, False)
                ui.leave_settings()
                ui.exercise_gesture('disabled-held-empty')
                manual = ui.manual()
                require(not ui.checked(popup.PORTAL), 'The Portal surface did not share the main OFF preference')
                self.report['steps'].append({'step': 'manual-portal-while-off', 'window': manual,
                                             'crop': ui.capture(popup.PORTAL, popup.SWITCH, 'manual-off')})
                self.audit('manual-portal-off')
                ui.set_switch(popup.PORTAL, True)
                ui.hide()
                ui.exercise_gesture('enabled-early-release', short=True, short_bound_ns=EARLY_BOUND_NS)
                ui.exercise_gesture('enabled-held-escape', automatic=True, escape=True)
                ui.delayed_dispatch()
                require(ui.settings() == 'DSH 已连接' and ui.checked(popup.SETTINGS),
                        'The main surface did not share the Portal ON preference')
                ui.set_switch(popup.SETTINGS, False)
                ui.set_switch(popup.SETTINGS, True)
                ui.leave_settings()
                ui.manual()
                require(ui.checked(popup.PORTAL), 'The Portal surface lost the main ON transition')
                ui.set_switch(popup.PORTAL, False)
                ui.hide()
                require(ui.settings() == 'DSH 已连接' and not ui.checked(popup.SETTINGS),
                        'The main surface did not share the Portal OFF transition')
                ui.leave_settings()
                manual = ui.manual()
                require(not ui.checked(popup.PORTAL) and not ui.preference(),
                        'Ordinary manual Portal no longer works while automatic popup is OFF')
                self.report['steps'].append({'step': 'manual-portal-still-available-off', 'window': manual})
                ui.hide()
                self.audit('after-all-stimuli')
            finally:
                ui.release_on_exit()
                ui.native.pump()
                w.save(w.OUTPUT / 'native-events.json', ui.native.events)
                self.report['nativeObservation'] = {
                    'file': 'native-events.json', 'events': len(ui.native.events),
                    'disappearedWindowReads': ui.native.bad_windows, 'unexpectedXErrors': ui.native.errors,
                    'timeDomain': 'observer CLOCK_MONOTONIC; serverPropertyTime is X11 server time'}
                self.report['sourceReceipt'] = 'source-transactions.jsonl'
                self.audit('before-actors-exit')

    def cleanup(self):
        try:
            if self.initial_snapshot is not None and self.host.child.poll() is None:
                self.audit('after-actors-exit', attached=self.popup is not None)
        finally:
            super().cleanup()


def main():
    os.umask(0o077)
    report = {'test': 'portal_global_drag_x11', 'feature': 'F032', 'scene': os.environ.get('W7_PORTAL_SCENE'),
              'status': 'failed', 'steps': [], 'children': [], 'infrastructure': [],
              'checkpoints': [], 'cleanupErrors': [],
              'limits': ['Native X11 maps and focus, not paint, appearance, other operating systems or transfer.',
                         'Early-release timing is a conservative observer bracket, not latency calibration.',
                         'No preference, store or service writes are injected by this witness.']}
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
                'An owned private process failed orderly cleanup')
        require(w.business_storage() == proof.initial_storage, 'Service shutdown changed authoritative business files')
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = {'type': type(error).__name__,
                           'message': str(error) if isinstance(error, AssertionError) else
                           'Private daemon drag acceptance failed; inspect safe actions, native events and child exits'}
    finally:
        w.save(w.OUTPUT / 'result.json', report)
    marker = 'SUCCESS' if report['status'] == 'passed' else 'FAILED'
    w.save(w.OUTPUT / marker, {'test': report['test'], 'status': report['status'], 'evidence': 'result.json'})
    print(marker, report['test'], flush=True)
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
