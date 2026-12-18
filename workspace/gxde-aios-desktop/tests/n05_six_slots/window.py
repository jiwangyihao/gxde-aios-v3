#!/usr/bin/env python3
"""Real-machine private X11 verification and screenshot capture for all 6 N05 declarative UI slots."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess as sp
import sys
import time
import traceback

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import balance_x11 as seat
from attachments.desktop import _CHECKED, _Desktop, _run
from balance_observation import (
    _ACCESSIBLE, _PROPERTIES, _TEXT, _Incomplete, _NativeWindow,
    _scan, _window_current, capture_window_baseline, find_opened_window,
)

APP = Path('/app/desktop')
OUT = Path('/receipts')
SHOTS = OUT / 'screenshots'
NOTE = 'Code workspace'
PINNED_NOTE = 'Workspace · 已置顶'
DRAFT = {'Message draft', '消息草稿'}
FOCUSED, ENABLED, SENSITIVE = (1 << n for n in (12, 8, 24))
STATIC_ROLES = {'label', 'static', 'static text', 'text'}
RETIRED_ERRORS = {
    'org.freedesktop.DBus.Error.UnknownObject',
    'org.freedesktop.DBus.Error.UnknownInterface',
    'org.a11y.atspi.Error.InvalidObject',
}

record = {
    'schemaVersion': 1,
    'passed': False,
    'stage': 'init',
    'checks': {},
    'observations': {},
    'screenshots': [],
    'qtExit': None,
    'hostExit': None,
}


def persist():
    tmp = OUT / 'result.tmp'
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(OUT / 'result.json')


def stage(name):
    record.setdefault('timeline', []).append({'stage': name, 'monotonic': time.monotonic()})
    record['stage'] = name
    persist()


def checked(name, ok):
    record['checks'][name] = bool(ok)
    persist()
    if not ok:
        raise AssertionError(f'check failed: {name}')


def snap(filename, slot, description, *, keep_pointer=False):
    SHOTS.mkdir(parents=True, exist_ok=True)
    dest = SHOTS / filename
    from PIL import ImageGrab
    if not keep_pointer:
        _run('xdotool', 'mousemove', 1598, 998)
    time.sleep(0.35)
    xid = _run('xdotool', 'getactivewindow')
    pid = _run('xdotool', 'getwindowpid', xid)
    assert os.path.samefile(Path('/proc') / pid / 'exe', APP), 'not the installed desktop'
    geometry = _run('xwininfo', '-id', xid)
    x, y, w, h = [int(re.search(r'^\s*' + key + r':\s*(-?\d+)', geometry, re.M)[1])
                  for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
    screen = ImageGrab.grab(xdisplay=os.environ['DISPLAY'])
    assert 0 <= x < x + w <= screen.width and 0 <= y < y + h <= screen.height
    screen.save(dest)
    window = OUT / 'windows' / filename
    window.parent.mkdir(exist_ok=True)
    screen.crop((x, y, x + w, y + h)).save(window)
    record['screenshots'].append({
        'file': f'screenshots/{filename}',
        'slot': slot,
        'description': description,
        'bytes': dest.stat().st_size,
        'sha256': hashlib.sha256(dest.read_bytes()).hexdigest(),
        'window': {'file': f'windows/{filename}', 'xywh': [x, y, w, h],
                   'sha256': hashlib.sha256(window.read_bytes()).hexdigest()},
    })
    persist()


def start_private_display(stack):
    auth = os.memfd_create('gxde-n05-xauth', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, auth)
    os.fchmod(auth, 0o600)
    field = lambda v: struct.pack('!H', len(v)) + v
    cookie = secrets.token_bytes(16)
    os.write(auth, struct.pack('!H', 65535) + field(b'') + field(b'') + field(b'MIT-MAGIC-COOKIE-1') + field(cookie))
    del cookie
    seals = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
    fcntl.fcntl(auth, fcntl.F_ADD_SEALS, seals)
    auth_path = f'/proc/{os.getpid()}/fd/{auth}'
    display = sp.Popen(
        ['Xvfb', '-displayfd', '1', '-auth', auth_path, '-nolisten', 'tcp', '-extension', 'GLX',
         '-screen', '0', '1600x1000x24', '-dpi', '96', '-noreset'],
        stdout=sp.PIPE, stderr=stack.enter_context((OUT / 'xvfb.stderr').open('wb')),
    )
    stack.callback(seat.stop, display)
    number = seat.bounded_line(display.stdout.fileno(), 16, 64).decode('ascii').strip()
    assert number.isdecimal(), f'bad display number: {number!r}'
    os.environ.update(DISPLAY=':' + number, XAUTHORITY=auth_path, GXDE_ATTACHMENT_XVFB_PID=str(display.pid))
    sp.run(['xdpyinfo'], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=8)
    seat.attest_display()
    wm_env = dict(os.environ, KWIN_COMPOSE='N', QT_QPA_PLATFORM='xcb')
    wm = None
    if shutil.which('openbox'):
        wm = sp.Popen(['openbox', '--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    elif shutil.which('deepin-kwin_x11'):
        wm = sp.Popen(['deepin-kwin_x11', '--replace'], env=wm_env, stdout=sp.DEVNULL,
                      stderr=stack.enter_context((OUT / 'wm.stderr').open('wb')))
    if wm is not None:
        stack.callback(seat.stop, wm)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            res = sp.run(['xprop', '-root', '_NET_SUPPORTING_WM_CHECK'], capture_output=True, text=True)
            if 'window id #' in res.stdout and '# 0x0' not in res.stdout:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError('No private X11 window manager')
    else:
        raise RuntimeError('Install openbox or deepin-kwin_x11')
    bus = sp.Popen(
        ['dbus-daemon', '--session', '--nofork', '--nopidfile',
         '--address=unix:path=' + str(seat.ROOT / 'access-bus'), '--print-address=1'],
        stdout=sp.PIPE, stderr=sp.DEVNULL,
    )
    stack.callback(seat.stop, bus)
    address = seat.bounded_line(bus.stdout.fileno(), 8, 1024).decode('ascii').strip()
    assert address.startswith('unix:path=' + str(seat.ROOT / 'access-bus')), address
    os.environ.update(AT_SPI_BUS_ADDRESS=address, QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1')
    sp.run(['xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', address],
           check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=6)


class Host:
    def __init__(self, stack):
        env = dict(os.environ, HOME='/work/host', USERPROFILE='/work/host', M9_TEST_HOME='/work/host',
                   GXDE_RUNTIME_DIR='/runtime')
        for key in ('DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'AT_SPI_BUS_ADDRESS',
                    'WAYLAND_DISPLAY', 'GXDE_DSH_LAUNCH_URL'):
            env.pop(key, None)
        self.child = sp.Popen(
            ['/runtime/node_modules/node/bin/node', '/tests/n05_six_slots/host.mjs'],
            cwd='/work/host', env=env, stdin=sp.PIPE, stdout=sp.PIPE,
            stderr=open(OUT / 'host.stderr', 'wb'), bufsize=0,
        )
        stack.callback(seat.stop, self.child)
        self.ready = json.loads(seat.bounded_line(self.child.stdout.fileno(), 48, 32768))
        assert self.ready.get('ready') is True, self.ready

    def ask(self, cmd='observe'):
        self.child.stdin.write((cmd + '\n').encode('ascii'))
        self.child.stdin.flush()
        return json.loads(seat.bounded_line(self.child.stdout.fileno(), 20, 32768))

    def checkpoint(self, name):
        obs = self.ask('observe')
        record['observations'][name] = obs
        persist()
        return obs


def seat_bounds(rect):
    x, y, w, h = rect
    return x, y, x + w, y + h


class Sample:
    def __init__(self, window, tree):
        self.window, self.tree = window, tree
        self.area = seat_bounds(tree.nodes[tree.root].rect)
        # Read names within the same bounded sample as the tree. A plugin can
        # retire its controls between these calls; never accept a partial tree.
        self.names = {ref: str(window.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Name'))
                      for ref, node in tree.nodes.items() if node.visible and seat.inside(node.rect, self.area)}

    def items(self, names, *, roles=None, action=False, substr=False):
        out = []
        for ref, node in self.tree.nodes.items():
            if ref not in self.names:
                continue
            if roles and node.role not in roles:
                continue
            if action and (not (node.states & ENABLED) or not (node.states & SENSITIVE) or 'Action' not in node.interfaces):
                continue
            n = self.names[ref]
            if (any(t in n for t in names) if substr else (n in names)):
                out.append(ref)
        return out

    def one(self, names, *, roles=None, action=False, substr=False):
        found = self.items(names, roles=roles, action=action, substr=substr)
        return found[0] if found else None

    def draft_text(self, ref):
        access = self.window.access
        length = int(access._call(*ref, _PROPERTIES, 'Get', _TEXT, 'CharacterCount'))
        return str(access._call(*ref, _TEXT, 'GetText', access.dbus.Int32(0), access.dbus.Int32(length)))


def set_wallpaper():
    wallpaper = Path('/usr/share/backgrounds/default_background.jpg')
    if wallpaper.is_file():
        import gi
        gi.require_version('Gdk', '3.0')
        from gi.repository import Gdk, GdkPixbuf
        root = Gdk.get_default_root_window()
        image = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(wallpaper), -1, 1000, True)
        context = root.cairo_create()
        Gdk.cairo_set_source_pixbuf(context, image, (1600 - image.get_width()) // 2, 0)
        root.set_background_pattern(context.get_source())
        context.paint()
        root.get_display().flush()


class Window:
    def __init__(self, ui, native, xid):
        self.ui, self.access, self.native, self.xid = ui, ui.accessibility, native, xid

    def active(self):
        return _run('xdotool', 'getactivewindow') == self.xid

    def current(self):
        try:
            return _window_current(self.access, self.ui.main.pid, self.native)
        except _Incomplete:
            return False
        except self.access.dbus.DBusException as err:
            if err.get_dbus_name() not in RETIRED_ERRORS:
                raise
            return False

    def sample(self):
        try:
            if not self.current():
                return None
            tree = _scan(self.access, self.ui.main.pid, self.native.ref)
            return Sample(self, tree)
        except _Incomplete:
            return None
        except self.access.dbus.DBusException as err:
            if err.get_dbus_name() == 'org.freedesktop.DBus.Error.NoReply':
                proc = Path('/proc') / str(self.ui.main.pid)
                stat = (proc / 'stat').read_text().split()
                record.setdefault('busySamples', []).append({
                    'stage': record['stage'], 'monotonic': time.monotonic(), 'state': stat[2], 'wchan': (proc / 'wchan').read_text(),
                    'cpuSeconds': (int(stat[13]) + int(stat[14])) / os.sysconf('SC_CLK_TCK'),
                })
                persist()
                return None
            if err.get_dbus_name() not in RETIRED_ERRORS:
                raise
            return None

    def find(self, names, *, roles=None, action=False, substr=False, timeout=15):
        def locate():
            s = self.sample()
            if s:
                ref = s.one(names, roles=roles, action=action, substr=substr)
                if ref:
                    return s, ref
            return None
        return self.ui.wait(f'control {names}', locate, timeout=timeout)

    def click_ref(self, sample, ref):
        assert self.current() and self.active(), 'control no longer belongs to the active window'
        node = sample.tree.nodes[ref]
        x, y, w, h = node.rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2, 'click', 1)

    def click(self, names, *, roles=None, substr=False, timeout=15):
        s, ref = self.find(names, roles=roles, action=True, substr=substr, timeout=timeout)
        self.click_ref(s, ref)
        return s, ref

    def expect_status(self, title, status):
        def matches():
            s = self.sample()
            ref = s.one({title}, action=True) if s else None
            return ref and str(self.access._call(*ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description')).endswith(status)
        self.ui.wait(f'{title}: {status}', matches)

    def key(self, seq):
        self.ui.key(seq)

    def opened(self, before, timeout=15):
        native = self.ui.wait('opened window', lambda: find_opened_window(self.access, self.ui.main.pid, before), timeout=timeout)
        xid = self.ui.wait('opened active xid', lambda:
                           (v if (v := _run('xdotool', 'getactivewindow')) != self.xid
                            and _run('xdotool', 'getwindowpid', v) == str(self.ui.main.pid) else None),
                           timeout=timeout)
        return Window(self.ui, native, xid)

    def close_to(self, parent):
        self.key('Escape')
        self.ui.wait('closed window', lambda: not self.current() and parent.active(), timeout=15)

    def focus_control(self, name, role):
        for _ in range(32):
            sample = self.sample()
            ref = sample.one({name}, roles={role}, action=True) if sample else None
            if ref and sample.tree.nodes[ref].states & FOCUSED:
                return sample, ref
            self.key('Tab')
        raise AssertionError(f'Cannot focus {name}')

    def select_session(self, title):
        def locate():
            s = self.sample()
            if not s:
                return None
            ref = s.one({title}, roles={'tree item', 'list item'}, action=True)
            if ref:
                return s, ref
            if s.one({f'当前会话：{title}', f'Current conversation: {title}'}):
                return s, None
            toggle = s.one({'Conversation list', '会话列表'}, roles={'push button'}, action=True)
            if toggle:
                self.click_ref(s, toggle)
                return None
            code_btn = s.one({'Code'}, roles={'push button'}, action=True)
            if code_btn:
                self.click_ref(s, code_btn)
                return None
            grp = s.one({'N05 Workspace'}, roles={'push button'}, action=True)
            if grp:
                desc = str(self.access._call(*grp, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description'))
                if desc.casefold().endswith((' · collapsed', ' · 已折叠')):
                    self.click_ref(s, grp)
            return None
        s, ref = self.ui.wait(f'session {title}', locate, timeout=20)
        if ref:
            self.click_ref(s, ref)
        self.find({f'当前会话：{title}', f'Current conversation: {title}'}, timeout=15)


def enable_plugins_and_verify_settings(main, host):
    stage('slot5-settings-enable-and-interact')
    before = capture_window_baseline(main.access, main.ui.main.pid)
    main.key('ctrl+comma')
    settings = main.opened(before)
    settings.click({'社区扩展', 'Community extensions'}, roles={'list item'})

    def set_enabled(name, enabled):
        s, sw = settings.focus_control(name, 'check box')
        if bool(s.tree.nodes[sw].states & _CHECKED) != enabled:
            settings.key('space')
        def updated():
            sample = settings.sample()
            ref = sample.one({name}, roles={'check box'}, action=True) if sample else None
            return sample if ref and bool(sample.tree.nodes[ref].states & _CHECKED) == enabled else None
        return settings.ui.wait(f'{name} enabled={enabled}', updated)

    def no_card():
        sample = settings.sample()
        return (sample and sample.one({'待办事项'}, roles={'check box'}, action=True)
                and not sample.items({'扩展设置面板', '待办管理'}))

    settings.ui.wait('empty settings slot', no_card)
    checked('settings_initially_absent', True)
    snap('00-settings-off.png', 'settings', '默认未启用，设置区没有待办管理卡片。')
    for name in ('传送门', '待办事项', '工作区'):
        set_enabled(name, True)
    settings.find({'待办管理'}, action=True)
    snap('00a-settings-enabled.png', 'settings', '启用生产插件后显示待办管理入口。')
    set_enabled('待办事项', False)
    settings.ui.wait('disabled settings slot', no_card)
    checked('settings_withdrawn_on_disable', True)
    snap('00b-settings-disabled.png', 'settings', '只关闭待办插件，设置卡片撤下，其余插件保持开启。')
    set_enabled('待办事项', True)
    settings.find({'待办管理'}, action=True)
    checked('slot5_settings_visible', True)
    snap('01-settings-slot.png', 'settings', 'Settings -> Extensions showing 扩展设置面板 (待办管理) and enabled production plugins')

    before_panel = capture_window_baseline(main.access, main.ui.main.pid)
    settings.click({'待办管理'})
    panel = settings.opened(before_panel)
    panel.expect_status('完成六位置声明式扩展验收', '待完成')
    checked('slot5_settings_panel_rendered', True)
    snap('02-settings-panel-before.png', 'settings', 'Settings declarative KitPanel (待办管理) before toggling real todo')

    panel.click({'完成六位置声明式扩展验收'}, substr=True)
    panel.ui.wait('todo mutated to done', lambda: host.ask()['todoDone'] is True, timeout=15)
    panel.expect_status('完成六位置声明式扩展验收', '已完成')
    obs = host.checkpoint('after-settings-todo-toggle')
    checked('slot5_settings_action_mutated_host', obs['todoDone'] is True and obs['invokes']['settings'] == 1)
    snap('03-settings-panel-after.png', 'settings', 'Settings declarative KitPanel (待办管理) after toggling todo to 已完成')
    updated = host.ask('revise-todo')
    panel.click({'完成六位置声明式扩展验收'})
    panel.expect_status('复核扩展验收结果', '已完成')
    stale = host.checkpoint('stale-todo')
    checked('stale_todo_rejected', stale['invokes']['settings'] == 2 and stale['todoDone']
            and stale['todoRevision'] == updated['todoRevision'] > obs['todoRevision'])

    panel.close_to(settings)
    settings.close_to(main)


def run_scenario(main, host):
    stage('select-stored-turn-A')
    main.select_session('Slot A')
    main.find({'发布清单已归入工作区。'}, roles=STATIC_ROLES)

    enable_plugins_and_verify_settings(main, host)

    stage('chat-four-slots-visible')
    main.click({'更多操作', 'More actions'}, roles={'push button'})
    s, item = main.find({'桌面扩展', 'Desktop extensions'}, roles={'menu item', 'check menu item'}, action=True)
    if not (s.tree.nodes[item].states & _CHECKED):
        main.click_ref(s, item)
    else:
        main.key('Escape')

    s_note, note_ref = main.find({NOTE}, roles=STATIC_ROLES)
    checked('note_attributed_to_workspace', str(main.access._call(*note_ref, _PROPERTIES, 'Get', _ACCESSIBLE, 'Description')) == 'Workspace')
    for label in ('会话置顶', '切换置顶', '插入工作区', '工作区 · 未置顶'):
        main.find({label}, action=True)
    checked('slot1_footer_visible', True)
    checked('slot2_sidebar_visible', True)
    checked('slot3_topbar_visible', True)
    checked('slot4_composer_visible', True)
    snap('04-chat-topbar-composer-sidebar-footer.png', 'topbar+composer+sidebar+message-footer',
         'Chat window displaying all 4 chat-surface slots simultaneously: topbar (切换置顶), composer (插入工作区 + 工作区 · 未置顶), sidebar (会话置顶), and message-footer (Code workspace)')

    main.click_ref(s_note, note_ref)
    time.sleep(0.4)
    obs = host.checkpoint('after-footer-click')
    checked('slot1_footer_readonly_refusal', obs['invokes'] == record['observations']['stale-todo']['invokes']
            and obs['turns'] == {'A': [1], 'B': []} and obs['modelRequests'] == 0)

    stage('slot3-topbar-and-slot4-composer')
    main.click({'切换置顶'}, roles={'push button'})
    main.ui.wait('session A pinned via topbar', lambda: host.ask()['pins']['A'] is True, timeout=15)
    main.find({'工作区 · 已置顶'}, roles={'push button'}, action=True, timeout=15)
    main.find({PINNED_NOTE}, roles=STATIC_ROLES)
    obs = host.checkpoint('after-topbar-pin')
    checked('slot3_topbar_pin_and_live_strip_update',
            obs['pins'] == {'A': True, 'B': False} and obs['invokes']['topbar'] == 1)
    checked('slot1_footer_live_pin', obs['turns'] == {'A': [1], 'B': []} and obs['invokes']['note'] == 0)

    main.click({'插入工作区'}, roles={'push button'})
    def draft_inserted():
        cs = main.sample()
        if not cs:
            return False
        dr = cs.one(DRAFT)
        return bool(dr and f"N05 Workspace ({host.ready['projectDir']})" in cs.draft_text(dr))
    main.ui.wait('workspace path inserted into composer', draft_inserted, timeout=15)
    obs = host.checkpoint('after-composer-insert')
    checked('slot4_composer_insert_real_path',
            obs['invokes']['composer'] == 1 and obs['modelRequests'] == 0)
    snap('05-topbar-and-composer-interacted.png', 'topbar+composer+message-footer',
         '置顶会话 A 后，状态条与只读尾注一起更新；插入真实工作区路径而不发送。')

    stage('live-disconnect-reconnect')
    prior = host.ask('disconnect')
    def live_cleared():
        s = main.sample()
        return (s and s.one({'发布清单已归入工作区。'}, roles=STATIC_ROLES)
                and not s.items({NOTE, PINNED_NOTE, '工作区 · 已置顶', '工作区 · 未置顶'}))
    main.ui.wait('retire live strip and note on socket close', live_cleared, timeout=4)
    checked('disconnected_values_retired', True)
    main.find({PINNED_NOTE}, roles=STATIC_ROLES)
    main.find({'工作区 · 已置顶'}, roles={'push button'}, action=True)
    fresh = host.checkpoint('after-stream-reconnect')
    checked('fresh_baseline_after_reconnect', fresh['connections'] > prior['connections']
            and fresh['pins'] == prior['pins'] and fresh['invokes'] == prior['invokes'])

    before_strip_panel = capture_window_baseline(main.access, main.ui.main.pid)
    main.click({'工作区 · 已置顶'})
    strip_panel = main.opened(before_strip_panel)
    strip_panel.find({'Code workspace'}, timeout=15)
    checked('slot4_composer_strip_opens_panel', True)
    strip_panel.close_to(main)

    stage('slot2-sidebar-panel')
    before_side_panel = capture_window_baseline(main.access, main.ui.main.pid)
    main.click({'会话置顶'})
    side_panel = main.opened(before_side_panel)
    side_panel.find({'当前会话已置顶'}, timeout=15)
    snap('06-sidebar-panel.png', 'sidebar', 'Sidebar declarative KitPanel (会话置顶) showing 当前会话已置顶 and 取消置顶')
    side_panel.click({'取消置顶'}, roles={'push button'})
    main.ui.wait('session A unpinned via sidebar', lambda: host.ask()['pins']['A'] is False, timeout=15)
    obs = host.checkpoint('after-sidebar-unpin')
    checked('slot2_sidebar_unpin', obs['pins'] == {'A': False, 'B': False} and obs['invokes']['sidebar'] == 1)
    side_panel.close_to(main)
    main.find({NOTE}, roles=STATIC_ROLES)
    main.find({'工作区 · 未置顶'}, roles={'push button'}, action=True)
    checked('slot1_footer_live_unpin', not main.sample().items({PINNED_NOTE}))
    snap('06a-unpinned-note.png', 'message-footer+sidebar', '侧栏取消置顶，同一条消息的只读尾注与输入区状态恢复。')

    stage('session-switch-and-disable-rejection')
    main.select_session('Slot B')
    time.sleep(0.4)
    s_b = main.sample()
    dr_b = s_b.one(DRAFT) if s_b else None
    checked('session_switch_isolates_footer_and_draft',
            s_b is not None and not s_b.items({NOTE, PINNED_NOTE, '发布清单已归入工作区。'}, roles=STATIC_ROLES)
            and dr_b is not None and 'N05 Workspace' not in s_b.draft_text(dr_b))
    snap('06b-session-b.png', 'session-switch', '切到空会话 B，未沿用 A 的尾注与草稿。')
    main.select_session('Slot A')
    main.find({NOTE}, roles=STATIC_ROLES)
    main.ui.wait('draft restored only in A', draft_inserted)
    checked('return_to_session_A', host.checkpoint('after-session-roundtrip')['invokes'] == obs['invokes'])

    disabled = host.ask('disable-workspace')
    checked('host_workspace_disabled', disabled['workspaceActive'] is False)
    def workspace_slots_withdrawn():
        cs = main.sample()
        if not cs:
            return False
        return cs.one({'发布清单已归入工作区。'}, roles=STATIC_ROLES) and not cs.items(
            {'切换置顶', '插入工作区', '会话置顶', NOTE, PINNED_NOTE, '工作区 · 未置顶'})
    main.ui.wait('workspace slots withdrawn on disable', workspace_slots_withdrawn, timeout=15)
    checked('invalid_state_withdraws_slots', True)
    obs_dis = host.checkpoint('after-workspace-disable')
    checked('disable_causes_zero_extra_invokes', obs_dis['invokes'] == obs['invokes'])
    snap('06c-disabled.png', 'retired', '停用工作区插件后，原消息与草稿保留，扩展控件和尾注撤下。')

    enabled = host.ask('enable-workspace')
    checked('host_workspace_reenabled', enabled['workspaceActive'] is True)

    stage('slot6-floating-panel')
    before_portal = capture_window_baseline(main.access, main.ui.main.pid)
    main.click({'更多操作', 'More actions'}, roles={'push button'})
    main.click({'传送门', 'Portal'}, roles={'menu item'})
    portal = main.opened(before_portal)
    def reveal_factory():
        # Manual Portal collapses to staging after 220 ms outside the window.
        sample = portal.sample()
        if not sample:
            return False
        entry = sample.one({'N05 暂存条目'}, substr=True)
        if not entry:
            return False
        x, y, w, h = sample.tree.nodes[entry].rect
        _run('xdotool', 'mousemove', x + w // 2, y + h // 2)
        return sample.one({'暂存区概览'}, action=True)
    portal.ui.wait('expanded Portal staging overview', reveal_factory)
    # KWin moves the expanding window; this isolated X server has no desktop
    # manager to repaint the newly exposed part of the root window.
    set_wallpaper()
    checked('slot6_floating_panel_visible', True)
    snap('07-floating-panel-slot.png', 'floating-panel', '传送门悬浮窗展开，显示暂存区概览入口与真实暂存条目。', keep_pointer=True)

    before_fp = capture_window_baseline(main.access, main.ui.main.pid)
    portal.click({'暂存区概览'})
    fp_panel = portal.opened(before_fp)
    fp_panel.expect_status('N05 暂存条目', '未固定')
    fp_sample = fp_panel.sample()
    fp_rect = fp_sample.tree.nodes[fp_sample.tree.root].rect
    checked('slot6_floating_panel_readable_size', fp_rect[2] >= 480 and fp_rect[3] >= 400)
    snap('08-floating-panel-before.png', 'floating-panel', 'Floating-panel declarative KitPanel (暂存区概览) over Portal before pinning staged item')

    fp_panel.click({'N05 暂存条目'}, substr=True)
    fp_panel.ui.wait('portal item pinned via floating-panel', lambda: host.ask()['portalPinned'] is True, timeout=15)
    fp_panel.expect_status('N05 暂存条目', '已固定')
    obs_fp = host.checkpoint('after-floating-panel-pin')
    checked('slot6_floating_panel_mutated_host',
            obs_fp['portalPinned'] is True and obs_fp['portalRevision'] == 2 and obs_fp['invokes']['floating'] == 1)
    snap('09-floating-panel-after.png', 'floating-panel', 'Floating-panel declarative KitPanel (暂存区概览) after pinning staged item (已固定 1, 修订号 2)')
    newer = host.ask('revise-portal')
    fp_panel.click({'N05 暂存条目'})
    fp_panel.expect_status('复核条目', '未固定')
    stale = host.checkpoint('stale-portal')
    checked('stale_portal_rejected', stale['invokes']['floating'] == 2 and stale['portalPinned']
            and stale['portalRevision'] == newer['portalRevision'] > obs_fp['portalRevision'])
    record['calls'] = host.ask('calls')
    checked('no_unexpected_actions', stale['invokes'] == dict(topbar=1, composer=1, sidebar=1, settings=2, floating=2, other=0, note=0)
            and all(c['session'] == 'A' for c in record['calls'] if c['slot'] in ('topbar', 'sidebar', 'composer'))
            and stale['modelRequests'] == 0)

    fp_panel.close_to(portal)
    portal.ui.wait('Portal controls after closing extension', reveal_factory)
    portal.click({'隐藏传送门'})
    main.ui.wait('portal closed back to main', lambda: not portal.current(), timeout=15)


def main():
    ui = host = None
    done = False
    try:
        with ExitStack() as stack:
            try:
                stage('private-display')
                seat.isolated()
                seat.ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
                start_private_display(stack)
                stage('installed-host')
                host = Host(stack)
                initial = host.checkpoint('initial')
                checked('stored_history_only', initial['turns'] == {'A': [1], 'B': []} and initial['modelRequests'] == 0)
                stage('installed-desktop')
                work = Path('/work/ui')
                work.mkdir(parents=True, exist_ok=True, mode=0o700)
                data = work / 'data'
                data.mkdir(parents=True, exist_ok=True, mode=0o700)
                ui = _Desktop(APP, APP, work, {}, {}, OUT)
                stack.callback(ui.close)
                env = dict(ui.env, GXDE_DSH_LAUNCH_URL=host.ready.pop('launchUrl'),
                           DSH_HOME=str(ui.home / 'dsh'), DSH_AGENTS_HOME=str(ui.home / 'agents'),
                           USERPROFILE=str(ui.home), M9_TEST_HOME=str(ui.home))
                ui.main = sp.Popen([str(APP), '--chat', '--data-dir', str(data)], cwd=work, env=env,
                                   stdin=sp.DEVNULL, stdout=open(OUT / 'qt.stdout', 'wb'),
                                   stderr=open(OUT / 'qt.stderr', 'wb'))
                del env
                seat.main_window(ui, sp.DEVNULL)
                set_wallpaper()
                before = ui.wait('main window', lambda: capture_window_baseline(ui.accessibility, ui.main.pid), timeout=20)
                native = _NativeWindow(before.owner, next(iter(before.visible)))
                main_win = Window(ui, native, _run('xdotool', 'getactivewindow'))
                try:
                    run_scenario(main_win, host)
                except Exception:
                    snap('failure.png', 'diagnostic', record['stage'])
                    raise
                done = True
                stage('shutdown')
            finally:
                if ui is not None and ui.main is not None:
                    for _ in range(3):
                        if ui.main.poll() is not None:
                            break
                        try:
                            active = _run('xdotool', 'getactivewindow')
                            if _run('xdotool', 'getwindowpid', active) != str(ui.main.pid):
                                break
                            _run('wmctrl', '-ic', hex(int(active)))
                            ui.main.wait(timeout=3)
                        except sp.TimeoutExpired:
                            continue
                    if ui.main.poll() is None:
                        seat.stop(ui.main)
                    record['qtExit'] = ui.main.poll()
                if host is not None and host.child is not None:
                    if host.child.poll() is None:
                        try:
                            host.ask('quit')
                            host.child.stdin.close()
                            host.child.wait(timeout=15)
                        except Exception:
                            seat.stop(host.child)
                    record['hostExit'] = host.child.poll()
                persist()
                record['functionalPass'] = done
    except Exception as err:
        record['failure'] = str(err)
        record['traceback'] = traceback.format_exc()
    record['passed'] = done and record['qtExit'] == 0 and record['hostExit'] == 0 and all(record['checks'].values())
    if record['passed']:
        record['stage'] = 'complete'
    persist()
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    os.umask(0o077)
    sys.exit(main())
