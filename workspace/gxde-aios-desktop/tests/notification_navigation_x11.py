#!/usr/bin/env python3
"""Real Qt --chat notification lifetimes on a private D-Bus/X11 desktop.

live/expired use stock Dunst. closed/owner-turnover use explicitly test-owned
clickable history; they do NOT establish Dunst actionable-history support.
All navigation/decisions originate in ordinary visible pointer input, never an
application action method or a signal emitted by the journey driver.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

from balance_observation import _ACCESSIBLE, _PROPERTIES, _scan


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def wait(label, predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(label)
        time.sleep(.06)


SERVICE = 'org.freedesktop.Notifications'
NOTICE_PATH = '/org/freedesktop/Notifications'
HELPERS = Path(__file__).resolve().parent / 'notice_lifetime'


def pump():
    from gi.repository import GLib
    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)


def public_notice(row):
    return {key: row[key] for key in ('owner', 'sender', 'id', 'title', 'body')} | {
        'actionSha256': sha256(row['actions'][0].encode()).hexdigest()}


class NotificationTrace:
    """Passive wire receipts, including unicast callbacks and real owner changes."""
    def __init__(self, stack):
        import dbus
        import dbus.lowlevel as low
        self.bus = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        observer = dbus.bus.BusConnection(os.environ['DBUS_SESSION_BUS_ADDRESS'])
        stack.callback(self.bus.close)
        stack.callback(observer.close)
        self.receipts, self.events, pending = [], [], {}

        def observe(_, message):
            kind, member = message.get_type(), message.get_member()
            sender, serial = str(message.get_sender()), int(message.get_serial())
            if kind == low.MESSAGE_TYPE_METHOD_CALL and member == 'Notify':
                _, replaces, _, title, body, actions, _, _ = message.get_args_list()
                row = dict(sender=sender, serial=serial, replaces=int(replaces), title=str(title),
                           body=str(body), actions=list(map(str, actions)))
                self.receipts.append(row)
                pending[sender, serial] = row
            elif kind == low.MESSAGE_TYPE_METHOD_RETURN:
                row = pending.pop((str(message.get_destination()), int(message.get_reply_serial())), None)
                if row is not None and message.get_signature() == 'u':
                    row['owner'] = sender
                    row['id'] = int(message.get_args_list()[0])
            elif kind == low.MESSAGE_TYPE_SIGNAL and message.get_interface() == SERVICE:
                args = message.get_args_list()
                if member in ('ActionInvoked', 'NotificationClosed'):
                    self.events.append(dict(member=member, owner=sender, serial=serial, id=int(args[0]),
                                            value=str(args[1]) if member == 'ActionInvoked' else int(args[1]),
                                            destination=str(message.get_destination() or '')))
            elif kind == low.MESSAGE_TYPE_SIGNAL and member == 'NameOwnerChanged':
                name, old, new = message.get_args_list()
                if name == SERVICE:
                    self.events.append(dict(member=member, owner=sender, serial=serial, old=str(old), new=str(new)))
            return low.HANDLER_RESULT_HANDLED

        observer.add_message_filter(observe)
        rules = [f"type='method_call',interface='{SERVICE}',member='Notify',path='{NOTICE_PATH}'",
                 "type='method_return'", f"type='signal',interface='{SERVICE}',path='{NOTICE_PATH}'",
                 "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.freedesktop.Notifications'"]
        observer.call_blocking('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus.Monitoring',
                               'BecomeMonitor', 'asu', (dbus.Array(rules, signature='s'), dbus.UInt32(0)))

    def totals(self):
        pump()
        return dict(Notify=len(self.receipts), **{kind: sum(e['member'] == kind for e in self.events)
                    for kind in ('ActionInvoked', 'NotificationClosed', 'NameOwnerChanged')})

    def event(self, since, member, **fields):
        def matching():
            pump()
            return next((row for row in self.events[since:] if row['member'] == member
                         and all(row.get(key) == value for key, value in fields.items())), None)
        return wait('no attested native ' + member, matching)

    def receipt(self, position, desktop_pid, private_values):
        import dbus
        def completed():
            pump()
            return len(self.receipts) >= position and 'id' in self.receipts[position - 1]
        wait('no matched native Notify return', completed)
        row = self.receipts[position - 1]
        server = dbus.Interface(self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus'), 'org.freedesktop.DBus')
        assert int(server.GetConnectionUnixProcessID(row['sender'])) == desktop_pid
        assert row['replaces'] == 0 and row['id'] > 0 and len(row['actions']) == 2 and all(row['actions'])
        assert all(value not in row['title'] + ' ' + row['body'] for value in private_values)
        assert all(row['actions'][0] != old['actions'][0] for old in self.receipts[:position - 1])
        assert all(row['owner'] != old['owner'] or row['id'] != old['id'] for old in self.receipts[:position - 1])
        return row

    def qt_boundary(self, destination):
        import dbus.lowlevel as low
        # Peer calls must not enter the monitor: libdbus consumes them before
        # Python filters and may auto-reply from (and disconnect) that monitor.
        # Verify the reply on the normal connection instead. Callers then make
        # synchronous Qt AT-SPI reads; Ping alone is not a GUI-thread boundary.
        request = low.MethodCallMessage(destination, '/', 'org.freedesktop.DBus.Peer', 'Ping')
        reply = self.bus.send_message_with_reply_and_block(request, 3)
        serial = int(request.get_serial())
        assert serial > 0 and reply.get_type() == low.MESSAGE_TYPE_METHOD_RETURN
        assert str(reply.get_sender()) == destination and int(reply.get_reply_serial()) == serial
        assert str(reply.get_destination()) == self.bus.get_unique_name() and reply.get_signature() == ''
        return dict(sender=str(self.bus.get_unique_name()), serial=serial, destination=destination,
                    owner=str(reply.get_sender()), replySerial=int(reply.get_reply_serial()), returned=True)


class Frontend:
    title = 'GXDE private F021 notifications'
    kind = 'stock-dunst'

    def __init__(self, exe, root, stack, stop, trace):
        import dbus
        conf = root / 'dunstrc'
        conf.write_text('[global]\ntitle = ' + self.title + '\norigin = top-right\nwidth = 380\n'
                        'offset = (20, 20)\nnotification_limit = 4\nindicate_hidden = false\n'
                        'stack_duplicates = false\nsort = id\nhistory_length = 20\n'
                        'mouse_left_click = do_action, close_current\n'
                        '[urgency_low]\ntimeout = 0\n[urgency_normal]\ntimeout = 0\n[urgency_critical]\ntimeout = 0\n')
        self.trace, self.bus = trace, trace.bus
        assert not self.bus.name_has_owner(SERVICE), 'private bus already has a notification frontend'
        log = stack.enter_context((root / 'dunst.log').open('wb'))
        self.proc = sp.Popen([exe, '-conf', conf], stdout=log, stderr=sp.STDOUT)
        stack.callback(stop, self.proc)
        self.owner = str(wait('Dunst did not acquire the private notification service',
                             lambda: self.bus.name_has_owner(SERVICE) and self.bus.get_name_owner(SERVICE)))
        server = self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus')
        assert int(server.GetConnectionUnixProcessID(self.owner, dbus_interface='org.freedesktop.DBus')) == self.proc.pid
        self.service = self.bus.get_object(self.owner, NOTICE_PATH)
        assert 'actions' in self.service.GetCapabilities(dbus_interface=SERVICE)
        self.version = str(self.service.GetServerInformation(dbus_interface=SERVICE)[2])

    def count(self, kind):
        return int(self.service.Get('org.dunstproject.cmd0', kind + 'Length', dbus_interface='org.freedesktop.DBus.Properties'))

    def window(self):
        ids = sp.run(['xdotool', 'search', '--onlyvisible', '--name', '^' + self.title + '$'],
                     capture_output=True, text=True, timeout=3).stdout.split()
        if len(ids) != 1:
            return None
        geometry = sp.check_output(['xdotool', 'getwindowgeometry', '--shell', ids[0]], text=True, timeout=3)
        values = dict(line.split('=', 1) for line in geometry.splitlines() if '=' in line)
        x, y, w, h = [int(values[key]) for key in ('X', 'Y', 'WIDTH', 'HEIGHT')]
        return (int(ids[0]), (x, y, w, h)) if w > 40 and h > 12 else None

    def clicked_event(self, receipt, since, xid, point, member='ActionInvoked'):
        event = self.trace.event(since, member, owner=receipt['owner'], id=receipt['id'])
        if member == 'ActionInvoked':
            assert event['value'] == receipt['actions'][0], 'not the original published action'
        assert not event['destination'] or event['destination'] == receipt['sender']
        safe = {key: value for key, value in event.items() if key != 'value'}
        if member == 'ActionInvoked':
            safe['actionSha256'] = sha256(event['value'].encode()).hexdigest()
        else:
            safe['reason'] = event['value']
        return dict(safe, backend=self.kind, xid=int(xid), pointer=point, input='ordinary-XTest-pointer-release')

    def click_first(self, expected_count, receipt):
        assert self.proc.poll() is None and self.count('displayed') == expected_count
        xid, (x, y, w, h) = wait('notification is not a mapped Dunst window', self.window)
        point = [x + w // 2, y + h // (2 * expected_count)]
        pump()
        since = len(self.trace.events)
        sp.run(['xdotool', 'mousemove', *map(str, point), 'click', '1'], check=True, timeout=4)
        return self.clicked_event(receipt, since, xid, point)


class HistoryFrontend(Frontend):
    title = 'W1 test-owned notification history'
    kind = 'test-owned-clickable-history'
    version = '1'

    def __init__(self, root, stack, stop, trace, window_executable):
        self.trace, self.bus = trace, trace.bus
        self.state_path = root / 'history-state.json'
        assert not self.bus.name_has_owner(SERVICE)
        log = stack.enter_context((root / 'history-backend.log').open('wb'))
        self.proc = sp.Popen([sys.executable, '-B', str(HELPERS / 'history_backend.py'),
                              '--state', str(self.state_path), '--window', str(window_executable)],
                             stdout=log, stderr=sp.STDOUT)
        stack.callback(stop, self.proc)
        state = wait('test-owned history window did not map', lambda: self.state().get('xid') and self.state())
        window_xid, _ = wait('native history frontend is not mapped', self.window)
        window_pid = int(sp.check_output(['xdotool', 'getwindowpid', str(window_xid)], text=True, timeout=3))
        image = Path('/proc') / str(window_pid) / 'exe'
        assert (window_xid, window_pid) == (state['xid'], state['windowPid']) and image.samefile(window_executable)
        self.window_receipt = dict(toolkit='Qt Widgets', qtVersion=state['qtVersion'], pid=window_pid,
                                   xid=window_xid, executableSha256=digest(image))
        self.owner = state['owners'][0]['unique']
        assert str(self.bus.get_name_owner(SERVICE)) == self.owner
        server = self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus')
        assert int(server.GetConnectionUnixProcessID(self.owner, dbus_interface='org.freedesktop.DBus')) == self.proc.pid

    def state(self):
        assert self.proc.poll() is None, 'test-owned history process exited'
        value = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        assert not value.get('fault'), 'test-owned history window failed'
        return value

    def count(self, kind):
        entries = self.state().get('entries', [])
        if kind == 'waiting':
            return 0
        return sum(row['closed'] == (kind == 'history') for row in entries)

    def press(self, kind, receipt=None):
        def control():
            state = self.state()
            key = '-' if receipt is None else next((row['key'] for row in state['entries']
                    if row['owner'] == receipt['owner'] and row['id'] == receipt['id']), None)
            return state['controls'].get(kind + ':' + str(key))
        node = wait('visible test-owned history control is missing', control)
        assert node['xid'] == self.window_receipt['xid'], 'control belongs to a different native window'
        x, y, w, h = node['rect']
        point = [x + w // 2, y + h // 2]
        pump()
        since = len(self.trace.events)
        sp.run(['xdotool', 'mousemove', *map(str, point), 'click', '1'], check=True, timeout=4)
        if receipt is not None:
            wire = self.clicked_event(receipt, since, node['xid'], point,
                                      'ActionInvoked' if kind == 'action' else 'NotificationClosed')
            def recorded():
                return next((event for event in self.state()['events']
                             if event['owner'] == wire['owner'] and event['serial'] == wire['serial']), None)
            event = wait('history callback lacks its actual window-input receipt', recorded)
            assert event['source'] == ('visible-history-open-button' if kind == 'action' else 'visible-history-close-button')
            state = self.state()
            wire.update(source=event['source'], servicePid=state['pid'], windowPid=state['windowPid'],
                        retiredOwner=next(owner['retired'] for owner in state['owners'] if owner['unique'] == wire['owner']))
            return wire
        old = self.owner if kind == 'retire' else ''
        event = self.trace.event(since, 'NameOwnerChanged', old=old)
        if kind == 'retire':
            assert event['new'] == ''
        else:
            assert event['new'] not in ('', self.owner)
            server = self.bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus')
            assert int(server.GetConnectionUnixProcessID(event['new'], dbus_interface='org.freedesktop.DBus')) == self.proc.pid
        return dict(event, backend=self.kind, xid=node['xid'], pointer=point, servicePid=self.proc.pid,
                    input='ordinary-XTest-pointer-release')

    def click_first(self, expected_count, receipt):
        # Entries deliberately remain clickable after close and owner retirement.
        return self.press('action', receipt)


def crop(path, rect):
    x,y,w,h = rect
    assert 0 <= x < 1600 and 0 <= y < 1000 and w > 8 and h > 8
    w,h = min(w,1600-x), min(h,1000-y)
    sp.run(['import','-window','root','-crop',f'{w}x{h}+{x}+{y}','+repage',str(path)], check=True, timeout=8)
    return {'file':path.name, 'sha256':digest(path), 'bounds':[x,y,w,h]}


def decision_counts(w1, host, ids):
    facts = w1.counts(host)
    decisions = [row for row in host.observations() if row['kind'] == 'event' and row['type'] == 'approval/decided']
    facts.update(asked=sum(len(w1.logged(host, ids[key], 'approval/asked')) for key in ('first', 'second')),
                 decided=len(decisions), approved=sum(row['outcome'] == 'allowed-once' for row in decisions),
                 rejected=sum(row['outcome'] == 'rejected' for row in decisions))
    return facts


def snapshot(ui, w1, host, ids, xid, peer, trace, destination):
    boundary = trace.qt_boundary(destination)
    # These synchronous AT-SPI requests are served by the real Qt GUI thread,
    # after the observed bus event. No focus/selection/accessibility action is used.
    nodes = ui.nodes()
    current = [node.name.removeprefix('当前会话：') for node in nodes if node.name.startswith('当前会话：')]
    assert len(current) == 1
    host.history(ids['guard'])  # Read-only DSH processing boundary, never a decision RPC.
    focus = int(sp.check_output(['xdotool', 'getwindowfocus'], text=True, timeout=3))
    stacking = sp.check_output(['xprop', '-root', '_NET_CLIENT_LIST_STACKING'], text=True, timeout=3)
    relative = [int(value, 16) for value in re.findall(r'0x[0-9a-f]+', stacking)
                if int(value, 16) in (int(xid), int(peer))]
    assert set(relative) == {int(xid), int(peer)}
    return dict(currentTitle=current[0], activeWindow=w1.active_xid(), xFocus=focus,
                focusedWindow=sp.check_output(['xdotool', 'getwindowname', str(focus)], text=True, timeout=3).strip(),
                qtFocusedControls=[node.name for node in nodes if node.states & (1 << 12)], relativeStack=relative,
                noticeHeadings=[node.name for node in nodes if node.name == '查看审批请求' or node.name.startswith('这条通知已过期。')],
                counts=decision_counts(w1, host, ids),
                boundary=dict(sessionBus=boundary, atSpiRoot=list(ui.accessibility._root(ui.main.pid)),
                              visibleQtNodes=len(nodes), hostHistoryRead=True))


def native_identity(host, key):
    host.history(key)
    path = host.home / 'notice-identities.jsonl'
    def observed():
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        matches = [row for row in rows if row['sessionId'] == key]
        assert len(matches) <= 1
        return matches[0] if matches else None
    return wait('no original Host waterfall identity', observed)


def worker(args, result):
    root = Path('/tmp/g')
    assert Path.cwd() == root and Path(os.environ['HOME']).parent == root and not root.stat().st_mode & 0o077
    assert 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
    assert all(os.readlink('/proc/self/ns/' + key) != os.environ['W1_OUTER_' + key.upper()] for key in ('net', 'mnt'))
    assert {row['ifname'] for row in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))} == {'lo'}
    sys.path.insert(0, str(args.scope))
    w1 = importlib.import_module('background-reopen')
    from owned_cli import CLIHost, Receiver, profile, PROMPTS
    from dbus.mainloop.glib import DBusGMainLoop
    DBusGMainLoop(set_as_default=True)
    owned = args.case in ('closed', 'owner-turnover')
    result.update(stage='private-display', privateBus=True, privateX11=True, loopbackOnly=True, case=args.case,
                  appSha256=digest(args.app), historyActionVerified=False, testOwnedHistoryUsed=owned,
                  sourceSha256={path.name: digest(path) for path in [Path(__file__), *HELPERS.glob('*')]
                                if path.is_file()},
                  stockDunstHistory='Not tested: Dunst discards actions on close. Test-owned history is separate.')
    result['scopeSourceSha256'] = {name: digest(args.scope / name) for name in (
        'background-reopen.py', 'lifecycle.py', 'owned_cli.py', 'owned-lifecycle-observer.mjs', 'public-stamp.mjs')}
    with ExitStack() as stack:
        w1.boot_display(stack, root)
        work = root / 'gui'
        work.mkdir(mode=0o700)
        w1._private_environment(work)
        result['privateDisplay'] = os.environ['DISPLAY']
        trace = NotificationTrace(stack)
        frontend = (HistoryFrontend(root, stack, w1.stop, trace, args.history_window) if owned
                    else Frontend(args.dunst, root, stack, w1.stop, trace))
        result['service'] = dict(kind=frontend.kind, stockDunst=not owned, version=frontend.version,
                                 pid=frontend.proc.pid, owner=frontend.owner, actionsAdvertised=True)
        if not owned:
            result['daemonSha256'] = digest(args.dunst)
        rx = Receiver('background')
        stack.callback(rx.close)
        home, patch = profile(root, rx)
        patches = json.loads(patch.read_text())
        patches.insert(0, {'insert': [{'id': 'w1-notice-lifetime-observer', 'name': str(HELPERS / 'identity_observer.mjs')}]})
        patch.write_text(json.dumps(patches))
        host = CLIHost(home, patch, rx, 1, stack)
        titles = {'first': 'Orchard approval', 'second': 'River approval', 'guard': 'Foreground witness'}
        ids = {key: host.new(title) for key, title in titles.items()}
        ui = w1.Chat(args.app, args.app, work, {}, {'launchUrl': host.url}, work)
        stack.callback(ui.close)
        # The visible control names below are the source Chinese UI, not the C-locale English catalog.
        locale_dir = root / 'locale'
        locale_dir.mkdir(mode=0o700)
        locale = 'zh_CN.UTF-8'
        sp.run(['localedef', '--no-archive', '-i', 'zh_CN', '-f', 'UTF-8', str(locale_dir / locale)],
               check=True, timeout=15)
        ui.env.update(LOCPATH=str(locale_dir), LANG=locale, LC_ALL=locale)
        result['desktopLocale'] = locale
        ui.start()
        xid = ui.window(ui.main.pid, 'GXDE AIOS · 桌面工作台', 8, 25, 1500, 932)
        result.update(hostPid=host.pid, chatPid=ui.main.pid, sessionIds=ids, nativeRequests={},
                      publications={}, clicks=[], negativeChecks=[], images={})
        peer, requests, identities = None, {}, {}

        def wait_for_focus_handoff():
            # X11 may already report the peer active while Qt still exports the editor as focused.
            # Settle only the deliberate pre-click handoff, never the response to a notification.
            ui.wait('Qt releases keyboard focus to the foreground witness',
                    lambda: focused() and not any(node.states & (1 << 12) for node in ui.nodes()))

        for number, key in enumerate(('first', 'second'), 1):
            result['stage'] = 'publish-' + key
            rx.release.clear()
            ui.choose(ids[key], titles[key])
            ui.send_message(PROMPTS['background'])
            ui.wait('the actual model received the held request', lambda: len(rx.arrivals) == number and not rx.fault)
            ui.choose(ids['guard'], titles['guard'])
            ui.click('消息草稿', action=False)
            if peer is None:
                peer, focused = w1.focus_witness(ui, root, stack)
            else:
                w1._run('xdotool', 'windowactivate', '--sync', peer)
            wait_for_focus_handoff()
            assert focused() and not w1.logged(host, ids[key], 'approval/asked')
            rx.release.set()
            asked = ui.wait('background native approval', lambda: w1.logged(host, ids[key], 'approval/asked'))
            assert len(asked) == 1 and focused() and not w1.logged(host, ids[key], 'approval/decided')
            result['nativeRequests'][key] = asked[0]
            wait('notification frontend did not display the live entry', lambda: frontend.count('displayed') == number)
            identities[key] = native_identity(host, ids[key])
            assert identities[key]['hostPid'] == host.pid and identities[key]['callId'] == asked[0]['callId']
            requests[key] = trace.receipt(number, ui.main.pid,
                                         [*ids.values(), *titles.values(), PROMPTS['background'],
                                          asked[0]['approvalId'], asked[0]['callId'], identities[key]['eventId']])
            result['publications'][key] = dict(native=public_notice(requests[key]), original=identities[key], bus=trace.totals())
            assert trace.totals()['Notify'] == number and trace.totals()['ActionInvoked'] == 0 and focused()
            if number == 1:
                w1._run('xdotool', 'windowactivate', '--sync', xid)
        _, rectangle = wait('no visible notification stack', frontend.window)
        result['images']['twoPending'] = crop(args.artifacts / 'two-pending.png', rectangle)
        initial = decision_counts(w1, host, ids)
        assert initial == dict(prompts=2, cancels=0, replies=0, modelReceipts=2, toolExecutions=0,
                               asked=2, decided=0, approved=0, rejected=0)
        result['bothPending'] = initial

        def guard():
            w1._run('xdotool', 'windowactivate', '--sync', xid)
            ui.choose(ids['guard'], titles['guard'])
            ui.click('消息草稿', action=False)
            w1._run('xdotool', 'windowactivate', '--sync', peer)
            wait_for_focus_handoff()

        def observe():
            return snapshot(ui, w1, host, ids, xid, peer, trace, requests['first']['sender'])

        def silent(label, operation):
            result['stage'] = label
            before = observe()
            assert before['currentTitle'] == titles['guard'] and focused() and not before['noticeHeadings']
            check = dict(case=label, before=before, event=operation(), after=[])
            result['negativeChecks'].append(check)
            # Three acknowledged bus + GUI-thread reads, not an elapsed-time claim.
            # Never wait for a wrong title/focus to settle back before comparing it.
            for _ in range(3):
                after = observe()
                check['after'].append(after)
                assert {key: value for key, value in after.items() if key != 'boundary'} == {
                    key: value for key, value in before.items() if key != 'boundary'}, label + ' changed Qt or DSH state'
            check['passed'] = True
            return check['event']

        def positive(key, receipt, displayed):
            result['stage'] = 'live-click-' + key
            before = decision_counts(w1, host, ids)
            assert focused()
            click = frontend.click_first(displayed, receipt)
            result['clicks'].append(click)
            ui.active(ids[key], titles[key])
            ui.wait('chat raised by the visible notification', lambda: w1.active_xid() == int(xid))
            expected = '查看审批请求'
            heading = ui.find(expected)
            def focused_original_request():
                access = ui.accessibility
                for ref, node in _scan(access, ui.main.pid).nodes.items():
                    if not node.states & (1 << 12):
                        continue
                    name = access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name')
                    description = access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description')
                    if name == expected and description == f"会话：{ids[key]}；请求：{identities[key]['eventId']}":
                        return True
                return False
            ui.wait('the original approval request owns keyboard focus', focused_original_request)
            after = observe()
            click.update(sessionId=ids[key], originalTitle=titles[key], waterfallEventId=identities[key]['eventId'],
                         heading=heading.name, after=after)
            assert after['currentTitle'] == titles[key] and expected in after['qtFocusedControls']
            assert after['activeWindow'] == int(xid) and after['counts'] == before
            assert not w1.logged(host, ids[key], 'approval/decided')
            result['images'][key] = crop(args.artifacts / (key + '-card.png'), heading.rect)

        if args.case in ('expired', 'owner-turnover'):
            result['stage'] = 'explicit-Qt-denial-after-both-pending'
            w1._run('xdotool', 'windowactivate', '--sync', xid)
            ui.choose(ids['first'], titles['first'])
            ui.click('拒绝')
            decided = ui.wait('real DSH denial of A', lambda: w1.logged(host, ids['first'], 'approval/decided'))
            assert len(decided) == 1 and decided[0]['outcome'] == 'rejected'
            assert decided[0]['approvalId'] == result['nativeRequests']['first']['approvalId']
            ui.wait('the explicit denial finished its original turn', lambda: w1.logged(host, ids['first'], 'turn/end'))
            ui.find('已拒绝，未执行此操作')
            facts = decision_counts(w1, host, ids)
            assert facts == dict(prompts=2, cancels=0, replies=1, modelReceipts=3, toolExecutions=0,
                                 asked=2, decided=1, approved=0, rejected=1)
            assert not rx.fault and not w1.logged(host, ids['second'], 'approval/decided')
            result['explicitDecision'] = dict(input='visible-Qt-deny-button', event=decided[0], counts=facts)
            guard()

        if args.case == 'live':
            positive('first', requests['first'], 2)
            wait('Dunst did not close A after the live click', lambda: frontend.count('displayed') == 1)
            guard()
            positive('second', requests['second'], 1)
        elif args.case == 'expired':
            assert frontend.count('displayed') == 2
            silent('handled-A-stale-visible-Dunst-click', lambda: frontend.click_first(2, requests['first']))
            wait('Dunst did not close the stale visible entry', lambda: frontend.count('displayed') == 1)
            positive('second', requests['second'], 1)
        elif args.case == 'closed':
            silent('explicit-NotificationClosed-A', lambda: frontend.press('close', requests['first']))
            assert not w1.logged(host, ids['first'], 'approval/decided')
            silent('closed-but-still-pending-A-delayed-click', lambda: frontend.click_first(1, requests['first']))
            positive('second', requests['second'], 1)
        else:
            old_owner = frontend.owner
            silent('owner-loss-with-pending-B', lambda: frontend.press('retire'))
            assert not trace.bus.name_has_owner(SERVICE)
            silent('retired-owner-A-click-while-offline', lambda: frontend.click_first(2, requests['first']))
            restored = silent('replacement-owner-no-navigation', lambda: frontend.press('replace'))
            fresh = trace.receipt(3, ui.main.pid, [*ids.values(), *titles.values(), PROMPTS['background'],
                                                identities['second']['eventId']])
            assert fresh['owner'] == restored['new'] != old_owner
            assert fresh['id'] == requests['first']['id'], 'the native ID collision was not exercised'
            assert fresh['actions'][0] not in [row['actions'][0] for row in requests.values()]
            assert str(trace.bus.get_name_owner(SERVICE)) == fresh['owner']
            assert trace.bus.name_has_owner(old_owner), 'retired unique-name sender must still be connected'
            result['republished'] = dict(native=public_notice(fresh), expectedOriginal=identities['second'],
                                         reusedNativeIdFrom='first', oldUniqueName=old_owner)
            silent('retired-owner-A-cannot-hit-republished-B', lambda: frontend.click_first(2, requests['first']))
            assert len(trace.receipts) == 3, 'handled A must not be restored'
            positive('second', fresh, 1)

        result['stage'] = 'terminal-receipts'
        final = observe()
        result['final'] = final
        assert final['counts']['approved'] == 0 and final['counts']['toolExecutions'] == 0
        assert not w1.logged(host, ids['second'], 'approval/decided')
        if not owned:
            wait('Dunst did not close the final clicked entry', lambda: frontend.count('displayed') == 0)
            history = frontend.service.NotificationListHistory(dbus_interface='org.dunstproject.cmd0')
            entries = [{'id': int(row['id']), 'summary': str(row['summary'])} for row in history]
            assert {row['id'] for row in requests.values()} <= {row['id'] for row in entries}
            result['stockDunstHistoryEntries'] = entries
        else:
            state = frontend.state()
            result['testOwnedHistory'] = {key: state[key] for key in ('kind', 'stockDunst', 'pid', 'windowPid', 'xid', 'owners')}
            result['testOwnedHistory']['nativeWindow'] = frontend.window_receipt
        result['bus'] = trace.totals()
        assert result['bus']['Notify'] == (3 if args.case == 'owner-turnover' else 2)
        assert result['bus']['ActionInvoked'] == (3 if args.case == 'owner-turnover' else 2)
        result.update(status=args.case + '-passed', stage='complete')


def main():
    me=Path(__file__).resolve(); parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--dunst', type=Path, help='Required for live/expired; never used by the test-owned history cases')
    parser.add_argument('--history-window', type=Path, help='Qt Widgets helper for closed/owner-turnover; build tests/notice_lifetime with CMake')
    parser.add_argument('--case', choices=('live', 'expired', 'closed', 'owner-turnover'), default='live',
                        help='expired: deny A in Qt after both requests are pending; closed/owner-turnover: test-owned history')
    parser.add_argument('--artifacts',type=Path,required=True); parser.add_argument('--scope',type=Path,default=me.parents[2]/'contracts/checks/session-scope')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS); args=parser.parse_args(); os.umask(0o077)
    args.app = args.app.resolve(strict=True)
    args.scope = args.scope.resolve(strict=True)
    if args.case in ('live', 'expired') and args.dunst is None:
        parser.error('--dunst is required for the stock Dunst cases')
    if args.dunst is not None:
        args.dunst = args.dunst.resolve(strict=True)
    if args.case in ('closed', 'owner-turnover') and args.history_window is None:
        parser.error('--history-window is required for the test-owned history cases')
    if args.history_window is not None:
        args.history_window = args.history_window.resolve(strict=True)
    args.artifacts=args.artifacts.resolve()
    if args.worker:
        result={'status':'failed','stage':'isolation'}
        try: worker(args,result)
        finally: (args.artifacts/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        return
    args.artifacts.mkdir(parents=True,exist_ok=True); art=Path(tempfile.mkdtemp(prefix=args.case+'-',dir=args.artifacts))
    print('F021 evidence:',art,flush=True)
    root=Path('/tmp/g'); env={k:str(root/k) for k in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR')}
    env.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',DSH_TELEMETRY_DISABLED='1',OTEL_SDK_DISABLED='true',QT_QUICK_CONTROLS_STYLE='Fusion',
               W1_OUTER_MNT=os.readlink('/proc/self/ns/mnt'),W1_OUTER_NET=os.readlink('/proc/self/ns/net'),DBUS_SYSTEM_BUS_ADDRESS='unix:path=/tmp/g/no-system-bus')
    shell='mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp; ip link set lo up; mkdir -m 700 /tmp/g "$HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR"; cd /tmp/g; exec dbus-run-session -- "$@"'
    command = ['unshare', '--user', '--map-root-user', '--net', '--mount', '--propagation', 'private', 'sh', '-ec',
               shell, 'notification-navigation', sys.executable, '-B', str(me), '--worker', '--case', args.case,
               '--app', str(args.app), '--scope', str(args.scope), '--artifacts', str(art)]
    if args.dunst is not None:
        command.extend(['--dunst', str(args.dunst)])
    if args.history_window is not None:
        command.extend(['--history-window', str(args.history_window)])
    sp.run(command, env=env, check=True, timeout=180)


if __name__=='__main__':
    main()
