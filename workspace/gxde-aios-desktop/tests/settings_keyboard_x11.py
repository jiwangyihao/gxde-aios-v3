#!/usr/bin/env python3
"""Offline keyboard/geometry acceptance for the shipping Qt settings dialog on a private X11 display."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from PIL import ImageGrab
from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, require
from f142.settings_x11 import Desktop, digest, _FOCUSED
from genuine_shell_x11 import environment, module_files

MAIN = '小埃同学'
SETTINGS = '工作台设置'
GROUPS = ('引擎连接', '桌面集成', '远程设备', '社区扩展', '模型请求', '数据目录', '连接代理')
HEADINGS = ('连接到 DSH', '桌面集成', '远程访问', '扩展', '模型请求参数', '桌面数据目录', '桌面到 DSH 的连接代理')
CONTROLS = ('DSH 启动链接', '旧版聊天归档', '远程设备', '刷新扩展', '输出上限', '当前目录', '直接连接')
SELECTED = 1 << 23


def snapshot(n):
    return {'name': n.name, 'role': n.role, 'rect': n.rect, 'enabled': n.enabled,
            'focused': bool(n.states & _FOCUSED), 'selected': bool(n.states & SELECTED), 'checked': bool(n.states & _CHECKED)}


def one(nodes, description):
    require(len(nodes) == 1, f'Expected exactly one {description}, got {len(nodes)}'); return nodes[0]


class SettingsAccessibility(_Accessibility):
    title = None

    def _root(self, pid):
        root = super()._root(pid)
        if root is None or self.title is None:
            return root
        bus, path = root
        windows = []
        for child_bus, child_path in self._call(bus, path, 'org.a11y.atspi.Accessible', 'GetChildren'):
            child_bus, child_path = str(child_bus) or bus, str(child_path)
            name = str(self._call(child_bus, child_path, 'org.freedesktop.DBus.Properties', 'Get',
                                  'org.a11y.atspi.Accessible', 'Name'))
            if name == self.title:
                windows.append((child_bus, child_path))
        require(len(windows) <= 1, 'Ambiguous owning settings window')
        return windows[0] if windows else None


class SettingsWindow(Desktop):
    def __init__(self, app, root, artifacts, evidence):
        super().__init__(app, root, artifacts, evidence)
        self.accessibility.close()
        self.accessibility = SettingsAccessibility()

    def visible_window(self, title):
        result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.main.pid),
                         '--name', '^' + re.escape(title) + '$'], stdout=sp.PIPE, stderr=sp.DEVNULL,
                        text=True, timeout=3)
        windows = result.stdout.split()
        require(len(windows) <= 1, 'Duplicate private window: ' + title)
        return windows[0] if windows else None

    def visible_windows(self):
        result = sp.run(['xdotool', 'search', '--all', '--onlyvisible', '--pid', str(self.main.pid)],
                        stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, timeout=3)
        require(result.returncode in (0, 1), 'Cannot inspect private native windows')
        return result.stdout.split()

    def bounds_of(self, xid):
        info = _run('xwininfo', '-id', xid)
        x, y, width, height = [int(re.search(r'^\s*' + key + r':\s*(-?\d+)', info, re.M)[1])
                               for key in ('Absolute upper-left X', 'Absolute upper-left Y', 'Width', 'Height')]
        return x, y, x + width, y + height

    def contained(self, node):
        x, y, width, height = node.rect
        left, top, right, bottom = self.bounds
        return (width > 0 and height > 0 and left - 2 <= x * self.scale
                and top - 2 <= y * self.scale and (x + width) * self.scale <= right + 2
                and (y + height) * self.scale <= bottom + 2)

    def observe_focus(self, names):
        nodes = self.nodes()
        self.record['lastFocus'] = [snapshot(n) for n in nodes if n.states & _FOCUSED]
        self.record['menuItems'] = [snapshot(n) for n in nodes if n.role == 'menu item']
        return next((n for n in nodes if n.states & _FOCUSED and n.name in names), None)

    def nav(self, key):
        require(key in ('Tab', 'shift+Tab', 'Up', 'Down', 'ctrl+Tab', 'ctrl+shift+Tab', 'Escape'), 'Not a navigation key')
        require(int(_run('xdotool', 'getactivewindow')) == int(self.xid), 'Keyboard target is not the real owning window')
        self.record['keys'].append(key); self.key(key)

    def tab_to(self, names, limit, backwards=False):
        for count in range(limit + 1):
            node = self.observe_focus(names)
            if node: return count, node
            if count != limit: self.nav('shift+Tab' if backwards else 'Tab')
        focused = [n.name or n.role for n in self.nodes() if n.states & _FOCUSED]
        raise AssertionError(f'Could not tab to {names}; focused: {focused}')

    def press_opener(self):
        _, opener = self.tab_to(('桌面菜单',), 48)
        require(opener.role == 'push button' and opener.enabled, 'Desktop menu opener must be a focused real button')
        self.record['opener'] = snapshot(opener); self.record['keys'].append('Space@桌面菜单'); self.key('space')
        def native_menu():
            windows = [xid for xid in self.visible_windows() if xid != self.main_xid]
            require(len(windows) <= 1, 'Ambiguous native desktop menu popup')
            return windows[0] if windows else None
        popup = self.wait('native desktop menu popup', native_menu, 4)
        require(int(_run('xdotool', 'getwindowpid', popup)) == self.main.pid, 'Menu popup has a different owner')
        info = _run('xwininfo', '-id', popup)
        require(re.search(r'Override Redirect State:\s*yes', info), 'Desktop menu is not the native popup window')
        # Qt's Popup.Window is painted in its own native popup but is absent
        # from the application AT-SPI subtree on this Qt version. The C++ gate
        # retains the actual menu item's role, name, enabled and focus assertions.
        self.record['menuWindow'] = {'xid': popup, 'pid': self.main.pid, 'clientPx': self.bounds_of(popup)}
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as image:
            image.crop(self.bounds_of(popup)).save(self.artifacts / 'menu.png')
        self.record['keys'].append('Return@native-desktop-menu'); self.key('Return')
        self.wait('native desktop menu closed', lambda: popup not in self.visible_windows(), 4)
        self.xid = self.wait('native settings window', lambda: self.visible_window(SETTINGS), 5)
        require(self.xid != self.main_xid, 'Settings is still drawn in the workbench instead of its own window')
        require(int(_run('xdotool', 'getwindowpid', self.xid)) == self.main.pid, 'Settings window has a different owner')
        transient = re.search(r'0x[0-9a-fA-F]+', _run('xprop', '-id', self.xid, 'WM_TRANSIENT_FOR'))
        require(transient and int(transient[0], 16) == int(self.main_xid), 'Settings is not transient to the workbench')
        self.accessibility.title = SETTINGS
        self.bounds = self.bounds_of(self.xid)
        frame = self.wait('native accessible settings frame', lambda: next((n for n in self.nodes()
                          if n.name == SETTINGS and n.role in ('frame', 'window', 'dialog')), None), 5)
        width = self.bounds[2] - self.bounds[0]
        height = self.bounds[3] - self.bounds[1]
        require(abs(width / frame.rect[2] - self.scale) < .02
                and abs(height / frame.rect[3] - self.scale) < .02, 'Settings window did not inherit the requested scale')
        self.record['settingsWindow'] = {'xid': self.xid, 'owner': self.main_xid, 'frameDip': frame.rect,
                                         'clientPx': self.bounds, 'measuredScale': width / frame.rect[2]}

    def page(self, index):
        def selected():
            nodes = self.nodes()
            entries = [n for n in nodes if n.role == 'list item' and n.name in GROUPS]
            if len(entries) != len(GROUPS): return None
            active = [n for n in entries if n.states & SELECTED]
            navigation = [n for n in nodes if n.role == 'list' and n.name == '设置分区' and n.states & _FOCUSED]
            if len(active) != 1 or active[0].name != GROUPS[index] or len(navigation) != 1: return None
            headings = [n for n in nodes if n.role == 'heading' and n.name == HEADINGS[index] and self.contained(n)]
            if len(headings) != 1: return None
            require(sorted(n.name for n in entries) == sorted(GROUPS), 'Duplicate or missing accessible settings group')
            require(self.contained(active[0]), 'Selected group caption is outside the settings window')
            return {'group': snapshot(active[0]), 'navigation': snapshot(navigation[0]), 'heading': snapshot(headings[0])}
        result = self.wait('selected group and keyboard-focused navigation: ' + GROUPS[index], selected, 5)
        self.record['pages'].append(result)

    def page_controls(self, index, names):
        self.nav('Tab')
        if GROUPS[index] == '模型请求':
            toggle = self.wait('composer send preference', lambda: self.observe_focus(('Enter 发送',)), 3)
            require(toggle.enabled and self.contained(toggle), 'The composer preference is not reachable')
            self.record['controls'].append(snapshot(toggle))
            self.nav('Tab')
        def active_control():
            # Qt redacts the protected launch-link editor's AT-SPI name. Its
            # exact Accessible name is still asserted on the real item in C++.
            return next((n for n in self.nodes() if n.states & _FOCUSED
                         and (n.role in ('password text', 'text', 'entry') if index == 0
                              else n.name in names and n.role not in ('list', 'list item'))), None)
        control = self.wait('first control of ' + GROUPS[index], active_control, 3)
        require(control.enabled, 'Tab did not enter an enabled control on the active group')
        if GROUPS[index] != '远程设备':
            require(self.contained(control), 'The active group control is outside the settings window')
        else:
            require(control.role != 'list item', 'Offline remote focus escaped its actual content group')
        self.record['controls'].append(snapshot(control))
        if GROUPS[index] == '模型请求':
            self.nav('shift+Tab')
            self.wait('return to composer preference', lambda: self.observe_focus(('Enter 发送',)), 3)
        self.nav('shift+Tab')
        self.page(index)
        return control

    def screenshot(self, file):
        require(int(_run('xdotool', 'getactivewindow')) == int(self.xid), 'Private application is not frontmost')
        b = self.bounds
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            require(screen.width >= b[2] and screen.height >= b[3], 'Client exceeds the private display')
            image = screen.crop(b).convert('RGB')
        image.save(self.artifacts / file)
        return image

    def extension_geometry(self):
        nodes = self.nodes()
        title = one([n for n in nodes if n.role == 'heading' and n.name == '扩展' and self.contained(n)], 'visible extensions heading')
        button = one([n for n in nodes if n.role == 'push button' and n.name == '刷新扩展' and self.contained(n)], 'visible refresh button')
        tx, ty, _, th = title.rect; bx, by, _, _ = button.rect
        description = '扩展默认关闭，可为当前连接逐个开启。是否分享草稿、剪贴板内容或消息正文，由你决定。'
        body = one([n for n in nodes if n.role in ('label', 'static', 'text') and n.name == description
                    and self.contained(n)], 'actual wrapped extensions description')
        x, y, width, height = body.rect
        require(title.rect[1] + th < y and y + height < by, 'Description overlaps the heading or refresh control')
        image = self.screenshot('community.png')
        left, top, right, bottom = self.bounds
        def pixels(node):
            a, b, w, h = node.rect
            return tuple(round(value*self.scale) - offset for value, offset in zip((a,b,a+w,b+h),(left,top,left,top)))
        for n in (title, body, button):
            a,b,c,d = pixels(n); require(0 <= a < c <= image.width and 0 <= b < d <= image.height, 'Visible node is clipped by the client')
        ink = image.crop(pixels(body)).convert('L'); ink_rows = []
        for row in range(ink.height):
            lo,hi = ink.crop((0,row,ink.width,row+1)).getextrema()
            if hi-lo >= 32: ink_rows.append(row)
        require(ink_rows, 'Body has no visible text in the actual window')
        groups = [[ink_rows[0]]]
        for r in ink_rows[1:]:
            if r-groups[-1][-1] > max(3,round(3*self.scale)): groups.append([])
            groups[-1].append(r)
        lines = [[g[0],g[-1]] for g in groups if g[-1]-g[0] >= 3*self.scale]
        require(len(lines) >= (2 if self.narrow else 1), 'Expected actual rendered description lines at this width')
        self.record['community'] = {'title':snapshot(title),'body':snapshot(body),'next':snapshot(button),
            'gapAboveDip':y-ty-th,'gapBelowDip':by-y-height,'bodyInkBandsPx':lines,'image':'community.png','sha256':digest(self.artifacts/'community.png')}

    def run_case(self, scale, narrow, sdk_files):
        self.scale = scale; self.narrow = narrow
        self.record = {'requestedScale': scale, 'narrow': narrow, 'keys': [], 'pages': [], 'controls': []}
        self.env.update(QT_SCALE_FACTOR=str(scale), QT_SCALE_FACTOR_ROUNDING_POLICY='PassThrough')
        require(not any(self.env.get(k) for k in ('GXDE_DSH_LAUNCH_URL', 'WAYLAND_DISPLAY')), 'Not an offline private launch')
        self.env['USERPROFILE'] = str(self.home)
        with (self.artifacts / 'desktop.log').open('xb') as log:
            self.main = sp.Popen([self.app, '--chat'], cwd=self.work, env=self.env, stdout=log, stderr=log)
            try:
                requested_width = 740 if narrow else 880
                self.main_xid = self.window(self.main.pid, MAIN, 12, 28, round(requested_width * scale), round(520 * scale))
                self.xid = self.main_xid
                self.find('桌面菜单', action=True)
                exe = Path('/proc') / str(self.main.pid) / 'exe'
                require(exe.resolve() == self.app, 'Unexpected window owner')
                maps = (Path('/proc') / str(self.main.pid) / 'maps').read_text()
                mapped = {row.split(maxsplit=5)[5] for row in maps.splitlines() if len(row.split(maxsplit=5)) == 6}
                require(all(str(path) in mapped for path in sdk_files[1:]), 'The explicitly supplied GXTK plugin and backing library were not loaded')
                self.bounds = self.bounds_of(self.main_xid)
                width, height = self.bounds[2] - self.bounds[0], self.bounds[3] - self.bounds[1]
                frame = one([n for n in self.nodes() if n.name == MAIN and n.role in ('frame', 'window')], 'workbench frame')
                require(abs(frame.rect[2] - requested_width) <= 2 and abs(width / frame.rect[2] - scale) < .02
                        and abs(height / frame.rect[3] - scale) < .02, 'Requested workbench geometry or scale was not applied')
                self.record.update(pid=self.main.pid, mainXid=self.main_xid, loadedExeSha256=digest(exe),
                                   workbenchFrameDip=frame.rect, workbenchClientPx=self.bounds,
                                   sdkFiles=[{'path': str(path), 'sha256': digest(path)} for path in sdk_files])
                self.press_opener()
                for index in range(len(GROUPS)):
                    if index: self.nav('Down')
                    self.page(index)
                    if GROUPS[index] == '社区扩展': self.extension_geometry()
                    if GROUPS[index] == '数据目录': self.screenshot('data.png').close()
                    control = self.page_controls(index, (CONTROLS[index],))
                    if index == 0: require(control.role in ('password text', 'text', 'entry'), 'Engine link is not the actual editor')
                    if GROUPS[index] == '数据目录':
                        require(control.role in ('text', 'entry'), 'Current directory is not an accessible text field')
                        self.nav('Tab'); self.nav('Tab')
                        editor = self.wait('New directory editor', lambda: self.observe_focus(('新数据目录',)), 3)
                        require(editor.role in ('text', 'entry'), 'New directory is not an editor')
                        self.nav('Tab')
                        browse = self.wait('Browse control', lambda: self.observe_focus(('浏览目录…',)), 3)
                        require(browse.role == 'push button', 'Tab after the editor must reach Browse without invoking it')
                        self.record['controls'].append(snapshot(browse))
                        self.nav('shift+Tab'); self.nav('shift+Tab'); self.nav('shift+Tab'); self.page(index)
                self.nav('Down'); self.page(0); self.nav('Up'); self.page(len(GROUPS) - 1)
                self.nav('ctrl+Tab'); self.page(0); self.nav('ctrl+shift+Tab'); self.page(len(GROUPS) - 1)
                _, radio = self.tab_to(('直接连接',), 1)
                require(radio.role == 'radio button' and radio.states & _CHECKED, 'Direct route is not the checked, focused radio')
                self.record['controls'].append(snapshot(radio))
                self.nav('Escape')
                self.wait('settings window closed', lambda: self.visible_window(SETTINGS) is None, 4)
                self.accessibility.title = None
                self.xid = self.main_xid
                self.absent(GROUPS[-1]); self.absent('直接连接')
                back = self.wait('focus returned to Desktop menu', lambda: self.observe_focus(('桌面菜单',)), 4)
                require(back.role == self.record['opener']['role'], 'Escape did not restore the opener')
                require(int(_run('xdotool', 'getactivewindow')) == int(self.main_xid), 'Escape did not reactivate the workbench')
                self.record['returnedTo'] = snapshot(back)
                self.find('连接 DSH', action=True); self.key('alt+F4')
                self.record['exit'] = self.main.wait(timeout=5)
                require(self.record['exit'] == 0, 'Desktop exited abnormally')
            finally:
                self.stop(self.main); self.accessibility.close()
                self.record['dataImageSha256'] = digest(self.artifacts / 'data.png') if (self.artifacts / 'data.png').is_file() else None
                (self.artifacts / 'case.json').write_text(json.dumps(self.record, ensure_ascii=False, indent=2) + '\n')


def window_actions(ui, sdk_files):
    """Test the real window owners; never persist the draft or type in a settings field."""
    ui.scale = 1
    ui.record = {'keys': [], 'pages': [], 'controls': [], 'roundTrips': []}
    ui.env['USERPROFILE'] = str(ui.home)
    draft = '消息草稿'
    marker = os.urandom(12).hex()

    def check_draft(value):
        def matches():
            return any(n.visible and n.name == draft and n.text == value
                       for n in ui.accessibility.nodes(ui.main.pid, role=editor.role))
        ui.wait('original unsent draft text', matches, 4)

    def owner_active(window):
        return int(_run('xdotool', 'getactivewindow')) == int(window)

    def require_focus(name):
        return ui.wait('keyboard focus on ' + name, lambda: ui.observe_focus((name,)), 4)

    ui.main = sp.Popen([ui.app, '--chat'], cwd=ui.work, env=ui.env, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        ui.main_xid = ui.window(ui.main.pid, MAIN, 16, 34, 740, 520)
        ui.xid = ui.main_xid
        _run('xdotool', 'windowactivate', '--sync', ui.main_xid)
        ui.accessibility.title = MAIN
        editor = ui.find(draft)
        ui.click_node(editor)
        require_focus(draft)
        ui.command('type', '--clearmodifiers', '--file', '-', value=marker)
        check_draft(marker)
        exe = Path('/proc') / str(ui.main.pid) / 'exe'
        require(exe.resolve() == ui.app, 'Wrong workbench executable')
        mapped = {r.split(maxsplit=5)[5] for r in (exe.parent / 'maps').read_text().splitlines()
                  if len(r.split(maxsplit=5)) == 6}
        require(all(str(lib) in mapped for lib in sdk_files[1:]), 'Genuine GXTK7 libraries not mapped')
        frame = ui.bounds_of(ui.main_xid)
        require((frame[2] - frame[0], frame[3] - frame[1]) == (740, 520), 'Not the narrow workbench')
        ui.record.update(mainXid=ui.main_xid, mainClientPx=frame, exeSha256=digest(exe),
                         sdkSha256=[digest(lib) for lib in sdk_files], hostStarted=False)
        for source, dismiss in ((draft, 'Escape'), ('桌面菜单', 'alt+F4')):
            if source == draft:
                ui.key('ctrl+comma')
            else:
                ui.tab_to((source,), 48)
                _run('xdotool', 'mousemove', 1, 1)
                ui.key('space')
                ui.wait('visible Settings menu item', lambda: next((n for n in ui.nodes()
                        if n.name == '设置' and n.role == 'menu item' and n.enabled), None), 4)
                ui.key('Return')
            ui.xid = ui.wait('settings opened from ' + source, lambda: ui.visible_window(SETTINGS), 4)
            ui.wait('active settings window', lambda: owner_active(ui.xid), 4)
            transient = re.search(r'0x[0-9a-fA-F]+', _run('xprop', '-id', ui.xid, 'WM_TRANSIENT_FOR'))
            require(transient and int(transient[0], 16) == int(ui.main_xid), 'Wrong transient parent')
            ui.accessibility.title = SETTINGS
            ui.bounds = ui.bounds_of(ui.xid)
            require_focus('设置分区')
            ui.key('ctrl+comma')
            ui.nav('Tab')
            field = ui.wait('Tab enters a visible settings editor', lambda: next((n for n in ui.nodes()
                            if n.states & _FOCUSED and n.enabled and n.role in ('text', 'entry', 'password text')
                            and ui.contained(n)), None), 4)
            require(ui.visible_window(SETTINGS) == ui.xid and owner_active(ui.xid),
                    'Repeated Preferences did not keep the single original settings window')
            ui.nav('shift+Tab')
            require_focus('设置分区')
            ui.nav('Tab')
            ui.key(dismiss)
            ui.wait('only settings closed', lambda: not ui.visible_window(SETTINGS)
                    and ui.visible_window(MAIN) == ui.main_xid and owner_active(ui.main_xid), 5)
            ui.accessibility.title = MAIN
            settings_xid, ui.xid = ui.xid, ui.main_xid
            returned = require_focus(source)
            if source == draft:
                ui.command('type', '--clearmodifiers', '--file', '-', value='x')
                marker += 'x'
            check_draft(marker)
            ui.record['roundTrips'].append({'source': source, 'settingsXid': settings_xid,
                    'dismiss': dismiss, 'firstControlRole': field.role, 'focusReturnedTo': returned.name,
                    'draftMatches': True})
        ui.key('alt+F4')
        ui.record['exit'] = ui.main.wait(timeout=5)
        require(ui.record['exit'] == 0, 'Chat did not close normally')
    finally:
        ui.stop(ui.main)
        ui.accessibility.close()
        (ui.artifacts / 'window-actions.json').write_text(json.dumps(ui.record, ensure_ascii=False, indent=2) + '\n')


def exercise(args, output, root):
    outer = json.loads((root / 'namespaces.json').read_bytes())
    private = {key: os.readlink('/proc/self/ns/' + key) for key in outer}
    require(all(outer[key] != private[key] for key in outer) and not os.environ.get('DISPLAY')
            and Path(os.environ['HOME']).is_relative_to(root), 'No personal display or namespace fallback')
    require([value['ifname'] for value in json.loads(sp.check_output(['ip', '-j', 'link', 'show']))] == ['lo'], 'External network available')
    sdk_files = module_files(args)
    require(all(path.is_relative_to(args.sdk) for path in sdk_files), 'QML module is outside the explicitly supplied SDK')
    sock = root / 'x11'; sock.mkdir(); sock.chmod(0o1777)
    sp.run(['mount', '--bind', sock, '/tmp/.X11-unix'], check=True)
    with ExitStack() as stack:
        boot_display(stack, root, isolated_socket_dir=True); _private_environment(root)
        if args.window_actions:
            window_actions(SettingsWindow(args.app, root, output, {}), sdk_files)
            return
        for scale in (1, 1.75):
            for narrow in (True, False):
                name = ('narrow' if narrow else 'wide') + '-scale-' + str(scale)
                work = root / name; work.mkdir(); dest = output / name; dest.mkdir()
                SettingsWindow(args.app, work, dest, {}).run_case(scale, narrow, sdk_files)
    (output / 'isolation.json').write_text(json.dumps({'outer': outer, 'private': private, 'network': ['lo'],
                                                     'hostStarted': False, 'sdk': str(args.sdk), 'qmlRoot': str(args.qml_root)}) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--qml-root', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--window-actions', action='store_true', help='Only the narrow chat/settings opening and closing journey')
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args(); os.umask(0o077)
    args.app = args.app.resolve(strict=True); args.sdk = args.sdk.resolve(strict=True)
    args.qml_root = args.qml_root.resolve(strict=True); output = args.artifacts.resolve()
    if args.worker:
        exercise(args, output, args.worker)
    else:
        output.mkdir(parents=True, exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix='window-', dir=output)); print(dest, flush=True)
        with tempfile.TemporaryDirectory(prefix='settings-', dir='/tmp') as temp:
            root = Path(temp)
            (root / 'namespaces.json').write_text(json.dumps({key: os.readlink('/proc/self/ns/' + key) for key in ('user', 'mnt', 'net')}))
            env = environment(root / 'profile', args)
            sp.run(['unshare', '--user', '--map-root-user', '--mount', '--propagation', 'private', '--net', '--fork', '--kill-child=KILL',
                    'sh', '-ec', 'ip link set lo up; exec dbus-run-session -- "$@"', 'private-settings', sys.executable, '-B',
                    Path(__file__).resolve(), '--worker', root, '--app', args.app, '--sdk', args.sdk,
                    '--qml-root', args.qml_root, '--artifacts', dest, *(['--window-actions'] if args.window_actions else [])],
                   cwd=root, env=env, check=True, timeout=180)
