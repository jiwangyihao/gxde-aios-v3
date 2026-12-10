#!/usr/bin/env python3
"""Offline GXTK evidence from shipping --chat on an authenticated private X11 desktop.

Run with --app <shipping executable> --artifacts <new directory>. No host,
pairing, model, product hooks, preference injection, or personal desktop is used.
Screenshots are raw full-desktop captures, not reference-comparison composites.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from PIL import ImageGrab, ImageStat
from attachments.desktop import _CHECKED, _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop
from compact_close_x11 import private_env
from f142.settings_x11 import Desktop, _FOCUSED
from portal_popup_x11 import MAIN, Native, digest, identity, save

SELECTED = 1 << 23
MATERIAL = '使用系统背景材质'
PROXY_TARGET = 'https://visual-test.invalid:4443'
PROXY_ADDRESS = 'http://127.0.0.1:9'
MENU_ACTIONS = ('设置', '远控', '扩展', '旧版聊天归档', '传送门', '待办', '外观', '关于')
NAMESPACES = ('user', 'mnt', 'net', 'pid')


def describe(node):
    return {'name': node.name, 'role': node.role, 'rect': node.rect,
            'enabled': node.enabled, 'focused': bool(node.states & _FOCUSED),
            'checked': bool(node.states & _CHECKED), 'selected': bool(node.states & SELECTED)}


def luminance(rgb):
    channels = [v / 255 for v in rgb]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return round(sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722))), 5)


class VisualDesktop(Desktop):
    def __init__(self, app, work, artifacts, native, report, stack):
        super().__init__(app, work, artifacts, report)
        self.native, self.report, self.stack = native, report, stack
        self.log = stack.enter_context((artifacts / 'desktop.log').open('xb'))
        stack.callback(self.accessibility.close)
        self.events = report['input']

    def key(self, sequence):
        self.events.append({'key': sequence})
        super().key(sequence)

    def click_node(self, node):
        self.events.append({'click': describe(node)})
        super().click_node(node)

    def control(self, name, role='push button'):
        def locate():
            found = [n for n in self.nodes() if n.name == name and n.role == role]
            require(len(found) <= 1, 'Ambiguous visible control: ' + name)
            return found[0] if found else None
        return self.wait(name, locate, 6)

    def press(self, name, role='push button'):
        node = self.control(name, role)
        self.click_node(node)
        return node

    def focus(self, name, role='push button'):
        return next((n for n in self.nodes() if n.name == name and n.role == role
                     and n.states & _FOCUSED), None)

    def tab_to(self, name, role='push button'):
        for _ in range(40):
            node = self.focus(name, role)
            if node:
                return node
            self.key('Tab')
        raise AssertionError('Keyboard could not reach ' + name)

    def launch(self):
        require(not self.env.get('GXDE_DSH_LAUNCH_URL') and not self.env.get('WAYLAND_DISPLAY'),
                'Only an offline XCB launch is permitted')
        self.main = sp.Popen([self.app, '--chat'], cwd=self.work, env=self.env,
                             stdin=sp.DEVNULL, stdout=self.log, stderr=self.log)
        self.stack.callback(stop, self.main)
        proc = Path('/proc') / str(self.main.pid)
        self.wait('shipping executable', lambda: (proc / 'exe').exists(), 6)
        require((proc / 'exe').resolve() == self.app and digest(proc / 'exe') == self.expected_hash,
                'Different shipping executable loaded')
        require(all(os.readlink(proc / 'ns' / n) == os.readlink('/proc/self/ns/' + n)
                    for n in NAMESPACES), 'Application escaped the private namespaces')
        self.xid = int(self.window(self.main.pid, MAIN, 50, 70, 1180, 780))
        _run('xdotool', 'windowactivate', '--sync', self.xid)
        self.wait('managed native frame', self.geometry, 6)
        caption = _run('xdotool', 'getwindowname', self.xid)
        require(caption == MAIN, 'The native desktop title is missing or duplicated: ' + caption)
        self.report['launches'].append({'pid': self.main.pid, 'xid': self.xid,
                                       'loadedExeSha256': digest(proc / 'exe'), 'argv': ['--chat'], 'nativeTitle': caption})
        self.workspace()

    def geometry(self):
        self.native.pump()
        client = self.native.window(self.main.pid, MAIN)
        if not client:
            return None
        xid = client['xid']
        margins = self.native.property(xid, '_NET_FRAME_EXTENTS')
        if not margins or len(margins) != 4 or margins[2] <= 0:
            return None
        require(not client['overrideRedirect'] and xid in
                (self.native.property(self.native.root, '_NET_CLIENT_LIST') or []),
                'Chat is not an ordinary window-manager client')
        require(self.native.atom('WM_DELETE_WINDOW') in
                (self.native.property(xid, 'WM_PROTOCOLS') or []), 'Native close protocol is missing')
        parent, _ = self.native.tree(xid)
        chain = []
        while parent and parent != self.native.root:
            require(parent not in chain and len(chain) < 12, 'Invalid native frame ancestry')
            chain.append(parent)
            parent, _ = self.native.tree(parent)
        require(chain and parent == self.native.root, 'No independent WM-owned ancestor frame')
        frame = self.native.geometry(chain[-1])
        require(frame is not None, 'Native frame is not mapped')
        x, y, width, height = client['rect']
        left, right, top, bottom = margins
        expected = [x - left, y - top, width + left + right, height + top + bottom]
        require(all(abs(a - b) <= 2 for a, b in zip(frame['rect'], expected)),
                'WM extents disagree with the independently observed frame window')
        return {'clientXid': xid, 'clientPx': client['rect'], 'frameXid': chain[-1],
                'framePx': frame['rect'], 'frameAncestors': chain, 'frameExtentsPx': margins,
                'gtkThemeVariantHint': self.native.property(xid, '_GTK_THEME_VARIANT'),
                'compositorOwner': int(self.native.x.XGetSelectionOwner(
                    self.native.display, self.native.atom('_NET_WM_CM_S0')))}

    def capture(self, name, *, workspace=False):
        geometry = self.geometry()
        require(geometry and self.native.active() == self.xid, 'Private Chat is not the active client')
        x, y, width, height = geometry['clientPx']
        fx, fy, fw, fh = geometry['framePx']
        require(min(fx, fy) >= 0 and fx + fw <= self.screen[0] and fy + fh <= self.screen[1],
                'Decorated frame is outside the private display')
        path = self.artifacts / (name + '.png')
        # Allow queued Qt/WM painting to reach X before taking the raw capture.
        time.sleep(.12)
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
            screen.save(path)
            # Regions are derived from X geometry, not used to locate or identify controls.
            boxes = {'nativeTitlebar': [x + width * 3 // 5, fy + 2,
                                       x + width * 7 // 10, y - 2],
                     'clientOuterSurface': [x + width - 10, y + height // 3,
                                            x + width - 3, y + height // 3 + 48]}
            if workspace:
                boxes['sidebarSurface'] = [x + 2, y + 90, x + 6, y + 160]
                draft = self.field('消息草稿')
                dx, dy, dw, dh = draft.rect
                boxes['composerSurface'] = [dx + dw - 24, dy + dh // 2,
                                             dx + dw - 16, dy + dh // 2 + 6]
            samples = {}
            for label, box in boxes.items():
                require(box[2] > box[0] and box[3] > box[1], 'Empty native color sample')
                with screen.crop(box).convert('RGB') as region:
                    rgb = ImageStat.Stat(region).median
                samples[label] = {'boxPx': box, 'medianRgb': rgb, 'relativeLuminance': luminance(rgb)}
        row = {'step': name, 'image': path.name, 'sha256': digest(path),
               'rawFullDesktop': True, **geometry, 'samples': samples}
        self.report['screenshots'].append(row)
        return row

    def workspace(self):
        names = ('连接 DSH', '桌面菜单', '添加文件', '粘贴')
        controls = {name: describe(self.control(name)) for name in names}
        require(all(item['enabled'] for item in controls.values()), 'An offline local action is disabled')
        for name in ('添加文件', '粘贴'):
            _, _, width, height = controls[name]['rect']
            require(24 <= width <= 48 and abs(width - height) <= 2,
                    name + ' is not an accessible compact icon button')
        search = self.field('搜索会话或工作目录')
        draft = self.field('消息草稿')
        require(search.rect[0] < draft.rect[0] and search.rect[1] < draft.rect[1],
                'Sidebar and composer are not independently visible')
        create = self.control('创建会话')
        require(not create.enabled, 'Offline draft must not enable a host action')
        return {'controls': controls, 'search': describe(search), 'draft': describe(draft),
                'offlinePrimary': describe(create)}

    def menu(self):
        self.tab_to('桌面菜单')
        self.key('Down')
        def entries():
            nodes = [n for n in self.nodes() if n.role == 'menu item' and n.enabled]
            return nodes if set(MENU_ACTIONS).issubset({n.name for n in nodes}) else None
        return self.wait('all desktop menu routes', entries, 6)

    def route(self, name, screenshot=None):
        entries = self.menu()
        self.report['menuRoutes'].append({'target': name, 'entries': [describe(n) for n in entries]})
        if screenshot:
            self.capture(screenshot)
        for _ in range(12):
            selected = [n for n in self.nodes() if n.role == 'menu item' and n.name == name
                        and n.states & (_FOCUSED | SELECTED)]
            if selected:
                self.key('Return')
                return
            self.key('Down')
        raise AssertionError('Menu keyboard selection did not reach ' + name)

    def draft_text(self):
        nodes = [n for n in _Desktop.nodes(self) if n.name == '消息草稿' and 'Text' in n.interfaces]
        require(len(nodes) == 1, 'Ambiguous real draft editor')
        # Qt AT-SPI exposes QTextDocument paragraph boundaries as U+2029.
        return nodes[0].text.replace('\u2029', '\n')

    def exercise_local_input(self):
        self.report['initialWorkspace'] = self.workspace()
        self.menu()
        self.key('Escape')
        self.wait('menu cancellation returns keyboard focus', lambda: self.focus('桌面菜单'), 4)
        self.press('收起会话')
        self.absent('搜索会话或工作目录')
        self.press('会话列表')
        self.field('搜索会话或工作目录')
        draft = self.field('消息草稿')
        self.click_node(draft)
        self.command('type', '--clearmodifiers', '--delay', 1, '--file', '-', value='GXTK offline visual input')
        self.key('Return')
        self.command('type', '--clearmodifiers', '--delay', 1, '--file', '-', value='Only a local draft; never sent.')
        original = 'GXTK offline visual input\nOnly a local draft; never sent.'
        self.wait('physical multiline input', lambda: self.draft_text() == original, 4)
        self.key('ctrl+a')
        self.key('ctrl+c')
        self.key('ctrl+End')
        self.key('Return')
        attachment = self.tab_to('添加文件')
        self.key('Tab')
        paste = self.wait('named paste icon follows attachment in keyboard order', lambda: self.focus('粘贴'), 4)
        self.click_node(paste)
        expected = original + '\n' + original
        self.wait('genuine paste of privately copied text', lambda: self.draft_text() == expected, 4)
        self.report['localInput'] = {'typedText': original, 'observedDraft': self.draft_text(),
                                    'attachmentFocus': describe(attachment), 'pasteFocus': describe(paste),
                                    'attachmentPickerInvoked': False, 'clipboardOrigin': 'Ctrl+C in this private draft'}
        self.workspace()

    def material_status(self):
        texts = {n.name for n in self.nodes() if n.name.startswith(('不透明回退：', '系统已接受背景材质请求；'))}
        require(len(texts) <= 1, 'Ambiguous material outcome')
        return next(iter(texts), None)

    def appearance(self, scheme, material):
        self.route('外观')
        label = {'light': '浅色', 'dark': '深色'}[scheme]
        self.press(label, 'radio button')
        self.wait('selected ' + scheme, lambda: self.control(label, 'radio button').states & _CHECKED, 4)
        checkbox = self.control(MATERIAL, 'check box')
        if bool(checkbox.states & _CHECKED) != material:
            self.click_node(checkbox)
        self.wait('material preference state', lambda: bool(self.control(MATERIAL, 'check box').states & _CHECKED) == material, 4)
        status = self.wait('material result', self.material_status, 4)
        if not material:
            status = self.wait('explicit opaque material fallback', lambda: (value := self.material_status())
                               and '已关闭系统背景材质' in value and value, 4)
        else:
            status = self.wait('enabled material request result', lambda: (value := self.material_status())
                               and '已关闭系统背景材质' not in value and value, 4)
        name = scheme + ('-material-on' if material else '-material-off')
        self.capture(name + '-appearance')
        state = {'scheme': scheme, 'materialWanted': material, 'materialStatusText': status,
                 'selectedRadio': describe(self.control(label, 'radio button')),
                 'materialCheckbox': describe(self.control(MATERIAL, 'check box')),
                 'effectVerified': False}
        self.press('完成')
        self.absent(MATERIAL)
        state['workspace'] = self.workspace()
        state['frameObservation'] = self.capture(name, workspace=True)
        self.report['scenes'].append(state)

    def proxy_page(self):
        self.route('设置')
        self.control('引擎连接', 'heading')
        self.wait('engine navigation focused', lambda: self.focus('设置分区', 'list'), 4)
        self.key('Up')
        self.wait('proxy keyboard selection', lambda: self.control('连接代理', 'list item').states & SELECTED, 4)
        self.control('直接连接', 'radio button')

    def proxy_readback(self):
        require(bool(self.control('HTTP 代理', 'radio button').states & _CHECKED), 'Saved HTTP mode was not restored')
        values = {name: self.field(name).text for name in ('代理绑定的 DSH 地址', 'HTTP 代理地址')}
        require(values == {'代理绑定的 DSH 地址': PROXY_TARGET, 'HTTP 代理地址': PROXY_ADDRESS},
                'Committed proxy input did not survive reopening')
        self.find('用户名和密码为空。若此时保存，将不使用代理认证。')
        return values

    def auxiliary_actions(self, scheme):
        self.route('关于', screenshot='menu-' + scheme)
        close = self.wait('About close button focus', lambda: self.focus('关闭'), 4)
        self.capture('about-' + scheme)
        self.report['about'].append({'scheme': scheme, 'closeButton': describe(close)})
        self.key('Return')
        self.wait('About returns opener focus', lambda: self.focus('桌面菜单'), 4)
        self.route('设置')
        self.control('引擎连接', 'heading')
        self.capture('settings-connection-' + scheme)
        self.key('Escape')
        self.proxy_page()
        if scheme == 'light':
            self.press('HTTP 代理', 'radio button')
            self.fill('代理绑定的 DSH 地址', PROXY_TARGET)
            self.fill('HTTP 代理地址', PROXY_ADDRESS)
            self.press('保存桌面连接代理')
            self.find('桌面连接代理已保存。')
        values = self.proxy_readback()
        self.capture('settings-committed-' + scheme)
        self.report['settings'].append({'scheme': scheme, 'observedCommittedValues': values,
                                        'credentialsEntered': False, 'connectionInvoked': False})
        self.key('Escape')
        self.wait('Settings returns opener focus', lambda: self.focus('桌面菜单'), 4)

    def native_close(self):
        geometry = self.geometry()
        mark = self.native.mark()
        require(self.native.active() == self.xid, 'Native close target is not active')
        self.key('alt+F4')
        code = self.main.wait(timeout=6)
        self.native.pump()
        events = [event for event in self.native.events[mark:]
                  if event['kind'] in ('unmap', 'destroy')
                  and event['identity'].get('xid') in (geometry['clientXid'], geometry['frameXid'])]
        require(code == 0 and any(event['kind'] in ('unmap', 'destroy') for event in events),
                'Native Alt+F4 did not normally close the original no-tray process/window')
        self.report['nativeClose'].append({'pid': self.main.pid, 'exit': code, 'before': geometry,
                                           'physicalKey': 'Alt+F4', 'nativeEvents': events,
                                           'cleanupTerminationUsed': False})
        self.main = None

    def run(self):
        self.launch()
        self.exercise_local_input()
        for scheme in ('light', 'dark'):
            for material in (False, True):
                self.appearance(scheme, material)
            self.auxiliary_actions(scheme)
        self.native_close()
        self.launch()
        self.route('外观')
        require(self.control('深色', 'radio button').states & _CHECKED
                and self.control(MATERIAL, 'check box').states & _CHECKED,
                'Appearance choices did not survive a fresh shipping process')
        self.capture('cold-reopen-appearance')
        self.press('完成')
        self.proxy_page()
        self.report['coldCommittedValues'] = self.proxy_readback()
        self.capture('cold-reopen-settings')
        self.key('Escape')
        self.native_close()


def observe(args, root):
    report = {'status': 'failed', 'functionalStatus': 'not-complete', 'binary': identity(args.app),
              'scope': 'Shipping --chat; private authenticated Xvfb/Openbox; offline physical input',
              'launches': [], 'input': [], 'scenes': [], 'screenshots': [], 'settings': [],
              'menuRoutes': [], 'about': [], 'nativeClose': [],
              'hostStarted': False, 'pairingInvoked': False, 'modelInvoked': False,
              'reference': {'commit': 'f7f8afdac9c086f98daea366fc52297bb48f63c9',
                            'originalScreenshotAvailable': False, 'priorW9SnapshotsRole': 'BEFORE, not reference'},
              'designAlignment': 'Not signed: needs authorized original and GXDE real-device comparison',
              'limits': ['Private Openbox is not GXDE/KWin; no compositor/material-effect acceptance.',
                         'Color samples are measurements, not identification of controls or visual sign-off.',
                         'No live host, pairing, model, Wayland, or mixed-DPI coverage.']}
    try:
        outer = json.loads((root / 'namespaces.json').read_text())
        private = {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES}
        require(all(outer[name] != private[name] for name in NAMESPACES)
                and not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY')
                and Path.cwd() == root and Path(os.environ['HOME']).parent == root
                and root.stat().st_mode & 0o077 == 0, 'Refusing a personal display/profile/namespace')
        require({item['ifname'] for item in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'},
                'Network namespace is not loopback-only')
        report['isolation'] = {'outer': outer, 'private': private, 'networkInterfaces': ['lo']}
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True)
            report['isolation']['xvfbPid'] = _private_environment(root)
            native = Native(root)
            stack.callback(native.close)
            tray = int(native.x.XGetSelectionOwner(native.display, native.atom('_NET_SYSTEM_TRAY_S0')))
            require(tray == 0, 'This native-close case requires the clean no-tray private desktop')
            report['isolation']['trayOwner'] = tray
            wm = native.property(native.root, '_NET_SUPPORTING_WM_CHECK')
            report['isolation']['windowManager'] = native.property(wm[0], '_NET_WM_NAME') if wm else None
            ui = VisualDesktop(args.app, root, args.artifacts, native, report, stack)
            try:
                ui.run()
            except Exception:
                with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as screen:
                    screen.save(args.artifacts / 'failure.png')
                raise
        report['functionalStatus'] = 'passed'
        report['visualFindings'] = []
        for scene in report['scenes']:
            samples = scene['frameObservation']['samples']
            frame_luma = samples['nativeTitlebar']['relativeLuminance']
            client_luma = samples['clientOuterSurface']['relativeLuminance']
            scene['clientMatchesRequestedScheme'] = (client_luma < .5) == (scene['scheme'] == 'dark')
            if not scene['clientMatchesRequestedScheme']:
                report['visualFindings'].append({'scene': scene['frameObservation']['step'],
                                                'finding': 'observed client luminance does not match selected scheme',
                                                'clientLuminance': client_luma})
            scene['frameClientPolarityMatches'] = (frame_luma < .5) == (client_luma < .5)
            if not scene['frameClientPolarityMatches']:
                report['visualFindings'].append({'scene': scene['frameObservation']['step'],
                                                'finding': 'native frame/client luminance polarity differs',
                                                'frameLuminance': frame_luma, 'clientLuminance': client_luma})
        report['status'] = 'observed-with-visual-findings' if report['visualFindings'] else 'observed'
    except Exception as error:
        report['failure'] = {'type': type(error).__name__, 'message': str(error)}
        raise
    finally:
        save(args.artifacts / 'result.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    args.app = args.app.resolve(strict=True)
    args.artifacts = args.artifacts.resolve()
    if args.worker:
        observe(args, Path.cwd())
        return
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='gxtk-visual-') as directory:
        root = Path(directory)
        save(root / 'namespaces.json', {name: os.readlink('/proc/self/ns/' + name) for name in NAMESPACES})
        env = dict(private_env(root), PATH='/usr/bin:/bin', LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8',
                   QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1',
                   QT_QUICK_CONTROLS_STYLE='Fusion', QT_ACCESSIBILITY='1', PYTHONDONTWRITEBYTECODE='1',
                   DBUS_SYSTEM_BUS_ADDRESS='unix:path=' + str(root / 'no-system-bus'))
        command = ['unshare', '--user', '--map-root-user', '--mount', '--propagation', 'private',
                   '--net', '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec',
                   'mount -t tmpfs -o mode=1777 tmpfs /tmp/.X11-unix; ip link set lo up; exec dbus-run-session -- "$@"',
                   'gxtk-visual', sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
                   '--app', str(args.app), '--artifacts', str(args.artifacts)]
        try:
            sp.run(command, cwd=root, env=env, check=True, timeout=150)
        except (OSError, sp.CalledProcessError, sp.TimeoutExpired) as error:
            result = args.artifacts / 'result.json'
            if not result.exists():
                save(result, {'status': 'failed', 'functionalStatus': 'not-complete',
                              'stage': 'launcher', 'workerVerdictAvailable': False,
                              'failure': {'type': type(error).__name__, 'message': str(error)}})
            raise
    print('Recorded private-X11 functionality and raw visual evidence; design alignment remains unsigned:', args.artifacts)


if __name__ == '__main__':
    main()
