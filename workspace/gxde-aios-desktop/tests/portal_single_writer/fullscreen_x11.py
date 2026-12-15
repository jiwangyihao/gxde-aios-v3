#!/usr/bin/env python3
"""F052: a fullscreen application need not be the foreground application."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portal_single_writer import desktop as w
from attachments.desktop import _CHECKED, _run
from attachments.verify import boot_display, require
from portal_popup_x11 import MAIN, PIN, PORTAL, SETTINGS, SOURCE, Native, WindowAccessibility, same_caption

POLICY = '全屏时隐藏传送门'
EDITOR = '添加文本或链接'
FOCUSED = 1 << 12  # AT_SPI_STATE_FOCUSED
NOTE = 'F052 private foreground note'
MAXIMIZED = ('_NET_WM_STATE_MAXIMIZED_HORZ', '_NET_WM_STATE_MAXIMIZED_VERT')


class Foreground:
    def __init__(self, host, children, stack, report, *, entry='--chat'):
        self.host, self.report = host, report
        self.x = Native(w.PROFILE)
        stack.callback(self.x.close)
        self.access = WindowAccessibility()
        stack.callback(self.access.close)
        self.app = Path(os.environ['W3_APP'])
        self.env = dict(os.environ, LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', LANGUAGE='zh_CN')
        self.qt = children.start([self.app, entry], env=dict(self.env, GXDE_DSH_LAUNCH_URL=host.launch_url))
        peer = Path(os.environ['W3_CLIPBOARD'])
        self.actors = {}
        for name in ('A', 'B'):
            path = w.PROFILE / (name + '.txt')
            path.write_text(name, encoding='ascii')
            child = children.start([peer, '--drag-file', path], env=self.env)  # Ordinary Qt top level; never drag.
            xid = self.wait(name + ' mapped', lambda: self.x.window(child.pid, SOURCE))['xid']
            require(self.x.property(xid, '_NET_WM_PID') == [child.pid], 'Peer client has the wrong X11 owner')
            self.actors[name] = (child, xid)
        require(self.actors['A'][1] != self.actors['B'][1], 'Two independent peer windows required')
        require(Path(f'/proc/{self.qt.pid}/exe').resolve() == self.app, 'Not the requested shipping desktop')
        self.screen = self.x.geometry(self.x.root)['rect']
        report['desktopPid'] = self.qt.pid
        report['actors'] = {name: {'pid': p.pid, 'xid': xid} for name, (p, xid) in self.actors.items()}
        report['rootRect'] = self.screen

    def wait(self, label, predicate, timeout=6):
        end = time.monotonic() + timeout
        while True:
            self.x.pump()
            require(self.qt.poll() is None and all(p.poll() is None for p, _ in self.actors.values()),
                    'Owned application exited: ' + label)
            result = predicate()
            if result:
                return result
            require(time.monotonic() < end, 'Timed out: ' + label)
            time.sleep(.015)

    def window(self, title):
        return self.x.window(self.qt.pid, title)

    def node(self, title, name, role=None):
        rows = [n for n in self.access.in_window(self.qt.pid, title, role=role) if n.name == name]
        require(len(rows) <= 1, 'Ambiguous control: ' + name)
        return rows[0] if rows else None

    def control(self, title, name, role=None):
        def ready():
            node = self.node(title, name, role)
            return node if node and node.visible and node.enabled else None
        return self.wait(name, ready)

    def click(self, title, name):
        x, y, width, height = self.control(title, name).rect
        _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)

    def forward(self, intent, title):
        sp.run([self.app, intent], env=self.env, check=True, timeout=5,
               stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        win = self.wait(title, lambda: self.window(title))
        _run('xdotool', 'windowactivate', '--sync', win['xid'])

    def policy(self, enabled):
        self.forward('--chat', MAIN)
        self.click(MAIN, '设置')
        tab = self.control(SETTINGS, '桌面集成', 'list item')
        tx, ty, tw, th = tab.rect
        _run('xdotool', 'mousemove', tx+tw//2, ty+th//2, 'click', 1)
        dialog = self.wait('mapped native settings', lambda: self.window(SETTINGS))
        for _ in range(30):
            require(self.x.active() == dialog['xid'], 'Settings lost foreground during keyboard navigation')
            node = self.node(SETTINGS, POLICY)
            if node and node.visible and node.enabled and node.states & FOCUSED:
                break
            _run('xdotool', 'key', 'Tab')
        else:
            raise AssertionError('Fullscreen preference not reachable by keyboard')
        require(not node.states & _CHECKED, 'A clean profile must start with fullscreen hiding off')
        if enabled:
            _run('xdotool', 'key', 'space')
            self.wait('enabled physical preference', lambda: self.control(SETTINGS, POLICY).states & _CHECKED)
        _run('xdotool', 'key', 'Escape')
        self.wait('settings closed', lambda: not self.window(SETTINGS))

    def prepare_panel(self, pinned, add):
        self.forward('--portal', PORTAL)
        if bool(self.control(PORTAL, PIN).states & _CHECKED) != pinned:
            self.click(PORTAL, PIN)
        self.wait('panel pin state', lambda: bool(self.control(PORTAL, PIN).states & _CHECKED) == pinned)
        if add:
            self.stage_note()

    def stage_note(self):
        self.click(PORTAL, '添加文本')
        self.control(EDITOR, '待暂存文本')
        _run('xdotool', 'type', '--clearmodifiers', NOTE)
        self.wait('typed into genuine Portal editor', lambda: self.control(EDITOR, '待暂存文本').text == NOTE)
        self.click(EDITOR, '保存')
        self.control(PORTAL, '选择 ' + NOTE)

    def view(self, full, maximized, who, visible):
        active = self.x.active()
        windows = {}
        for name, (_, xid) in self.actors.items():
            rect = self.x.geometry(xid)
            if rect is None:
                return None
            flags = self.x.property(xid, '_NET_WM_STATE') or []
            fs = self.x.atom('_NET_WM_STATE_FULLSCREEN') in flags
            max_axes = [self.x.atom(axis) in flags for axis in MAXIMIZED]
            windows[name] = {'xid': xid, 'rect': rect['rect'], 'fullscreen': fs, 'maximizedAxes': max_axes}
            if fs != (name == 'A' and full) or (name == 'B' and max_axes != [maximized, maximized]):
                return None
            if fs and rect['rect'] != self.screen:
                return None
        expected = self.actors[who][1]
        focus = self.x.snapshot()['focusWindow']
        client = focus
        while client not in (0, 1, expected, self.x.root):
            client = self.x.tree(client)[0]
        panel = self.window(PORTAL)
        if active == expected and client == expected and bool(panel) == visible:
            return {'active': active, 'inputFocus': focus, 'windows': windows, 'portal': panel}
        return None

    def step(self, label, action, *, who, full=False, maximized=False, visible, edge=None):
        mark = self.x.mark()
        if action == 'activate':
            _run('xdotool', 'windowactivate', '--sync', self.actors[who][1])
        else:
            _run('xdotool', 'key', '--clearmodifiers', action)
        check = lambda: self.view(full, maximized, who, visible)
        state = self.wait(label, check)
        end = time.monotonic() + .15
        while time.monotonic() < end:
            time.sleep(.015)
            self.x.pump()
            require(check(), 'Unstable native window state: ' + label)
        events = [e for e in self.x.events[mark:] if (owner := e.get('identity', {})).get('pid') == self.qt.pid
                  and not owner.get('ownerWindow') and same_caption(owner.get('title'), PORTAL)]
        maps = [{'kind': e['kind'], 'xid': e['identity']['xid'], 'observedNs': e['observedNs']}
                for e in events if e['kind'] in ('map', 'unmap')]
        self.report['steps'].append({'stage': label, 'input': action, 'foreground': who, **state, 'mapEvents': maps})
        if edge:
            require(any(e['kind'] == edge for e in maps), 'Missing native Portal ' + edge + ': ' + label)
        else:
            require(not maps, 'Unexpected native Portal map/unmap: ' + label)
        require(not any(e['kind'] == 'focus-in' and e['mode'] == 0 and e['detail'] in (0, 3) for e in events),
                'Portal took native input focus: ' + label)

    def scenario(self, name, enabled, pinned, staged):
        self.prepare_panel(pinned, staged)
        before = self.host.observe('before-' + name)
        def writes(row):
            return [r for r in row['requests'] if r['path'].startswith(w.ROUTE) and r['method'] not in ('GET', 'HEAD')]
        items = before['snapshot']['items']
        require([r['name'] for r in items] == ([NOTE] if staged else []) and before['snapshot']['revision'] == int(staged),
                'Wrong staging baseline: ' + name)
        posts = writes(before)
        require(len(posts) == int(staged) and all(r['source'] == 'qt' and r['method'] == 'POST' and r['status'] == 200
                                                  for r in posts), 'Staging must come only from the confirmed Qt save')
        require(not staged or items[0]['pinned'] is False, 'A staged item is not a panel pin')
        pinned_panel = self.window(PORTAL) if pinned else None
        def step(stage, action, **states):
            self.step(name + '-' + stage, action, **states)
            if pinned and states.get('edge') == 'map':
                restored = self.window(PORTAL)
                require(restored['xid'] == pinned_panel['xid'] and restored['rect'][:2] == pinned_panel['rect'][:2],
                        'Pinned Portal changed window or position on passive restore: ' + stage)
        step('normal-a', 'activate', who='A', visible=True)
        if name == 'pinned':
            step('normal-b', 'activate', who='B', visible=True)
            step('maximized-not-full', 'alt+F10', who='B', maximized=True, visible=True)
            step('unmaximize', 'alt+F10', who='B', visible=True)
            step('normal-a-again', 'activate', who='A', visible=True)
        restore = not enabled or pinned or staged
        step('enter-full', 'alt+F11', who='A', full=True, visible=not enabled, edge='unmap' if enabled else None)
        step('leave-full-in-background', 'activate', who='B', full=True, visible=restore,
             edge='map' if enabled and restore else None)
        step('return-to-still-full', 'activate', who='A', full=True, visible=not enabled,
             edge='unmap' if enabled and restore else None)
        step('exit-full', 'alt+F11', who='A', visible=restore, edge='map' if enabled and restore else None)
        after = self.host.observe('after-' + name)
        require(after['snapshot'] == before['snapshot'] and writes(after) == posts,
                'Foreground transitions changed authoritative staging: ' + name)
        self.report['cases'].append({'name': name, 'enabled': enabled, 'panelPinned': pinned, 'staged': staged,
                                     'revision': after['snapshot']['revision'], 'qtStagingWrites': len(posts)})


def main():
    require(os.environ.get('W5_FULLSCREEN') == '1' and Path(os.environ['HOME']) == w.PROFILE / 'home'
            and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Use the private fullscreen launcher')
    namespaces = {key: os.readlink('/proc/self/ns/' + key) for key in ('user', 'mnt', 'net', 'pid')}
    require(all(value != os.environ['W3_OUTER_' + key.upper()] for key, value in namespaces.items()),
            'Refusing a shared desktop namespace')
    report = {'status': 'failed', 'namespaces': namespaces, 'steps': [], 'cases': [], 'children': []}
    try:
        cfg = Path(os.environ['XDG_CONFIG_HOME']) / 'openbox'
        cfg.mkdir(mode=0o700)
        (cfg / 'rc.xml').write_text('<openbox_config xmlns="http://openbox.org/3.4/rc"><keyboard>'
            '<keybind key="A-F10"><action name="ToggleMaximize"/></keybind>'
            '<keybind key="A-F11"><action name="ToggleFullscreen"/></keybind></keyboard></openbox_config>')
        manual_intent = os.environ.get('W7_PORTAL_SCENE') == 'manual-intent'
        if manual_intent:
            prefs = cfg.parent / 'GXDE'
            prefs.mkdir(mode=0o700, exist_ok=True)
            (prefs / 'gxde-aios-desktop.conf').write_text('[panel]\nhideOnFullscreen=true\n')
        (w.OUTPUT / 'snapshots').mkdir(mode=0o700)
        with ExitStack() as stack:
            boot_display(stack, w.PROFILE / 'x11', isolated_socket_dir=True)
            import dbus
            require(not dbus.SessionBus().name_has_owner('org.gxde.Portal'), 'Native EWMH path required')
            children = w.Children(report)
            stack.callback(children.cleanup)
            host = w.Host(children, 'present', 1)
            stack.callback(host.close)
            if manual_intent:
                from fullscreen_manual_intent import exercise
                ui = Foreground(host, children, stack, report, entry='--daemon')
                exercise(ui, children)
            else:
                ui = Foreground(host, children, stack, report)
                ui.policy(False)
                ui.scenario('disabled', False, False, False)
                ui.forward('--portal', PORTAL)
                ui.click(PORTAL, '隐藏传送门')
                ui.wait('panel dismissed before opening settings', lambda: not ui.window(PORTAL))
                ui.policy(True)
                ui.scenario('empty', True, False, False)
                ui.scenario('pinned', True, True, False)
                ui.scenario('staged', True, False, True)
        require(not any(c['forcedKill'] for c in report['children']), 'Fixture cleanup required a forced kill')
        report['status'] = 'passed'
    except Exception as error:
        report['failure'] = {'type': type(error).__name__, 'reason': str(error) if isinstance(error, AssertionError)
                             else 'Private witness failed; inspect owned process exits'}
        raise
    finally:
        w.save(w.OUTPUT / 'result.json', report)


if __name__ == '__main__':
    main()
