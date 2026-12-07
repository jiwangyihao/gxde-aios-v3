#!/usr/bin/env python3
"""Exercise the installed mascot selector with two same-name packs on a private X11 seat."""
import argparse
import configparser
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

from PIL import Image, ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _Accessibility, _CHECKED, _private_environment, _run
from attachments.verify import boot_display, require, stop
from balance_observation import capture_window_baseline, find_opened_window
from verify_x11 import active_window, client_box, digest

APP = Path('/installed/bin/gxde-aios-desktop')
CATALOG = Path('/work/catalog')
PREFS = Path('/work/config/GXDE/gxde-aios-desktop.conf')
FIRST = 'spark.sparky'
SECOND = 'local.' + 'same-name-original-artwork-' * 2 + 'pack'
FOCUSED, SELECTED = 1 << 12, 1 << 23
UI = {
    'en_US': ('Desktop menu', 'Extensions', 'Workspace settings', 'Mascot pack folder',
              'Refresh mascot packs', 'Show selected mascot', 'Current mascot pack',
              'Off', 'View artwork licenses', 'Artwork licenses'),
    'zh_CN': ('桌面菜单', '扩展', '工作台设置', '形象包目录', '刷新形象包', '显示所选形象',
              '当前形象包', '不使用形象包', '查看作品许可', '作品许可'),
}


def make_catalog():
    installed = APP.parents[1] / 'share/gxde-aios/mascots' / FIRST
    original = json.loads((installed / 'mascot.json').read_bytes())
    require(original['id'] == FIRST, 'Expected the released Sparky data component')
    target = CATALOG / '10-reviewed'
    target.mkdir(parents=True)
    for path in {'mascot.json', *(a[k] for a in original['assets'].values() for k in ('path', 'licenseFile'))}:
        dst = target / path
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(installed / path, dst)
    second = CATALOG / '20-local'
    second.mkdir()
    Image.new('RGB', (5, 5), '#275c87').save(second / 'square.png')
    art = dict(path='square.png', author='Local square artist', source='https://example.invalid/square',
               license='Local square terms', copyright='Local square artist', changes='Original test square',
               licenseFile='notice.txt')
    (second / 'notice.txt').write_text('Local square: independently drawn for this test.\n', encoding='utf-8')
    local = dict(version=2, id=SECOND, name=original['name'], assets={'light': art, 'dark': art})
    (second / 'mascot.json').write_text(json.dumps(local, ensure_ascii=False), encoding='utf-8')
    return original['name'], {FIRST: (original['assets']['light'], (target / original['assets']['light']['licenseFile']).read_text()),
                              SECOND: (art, (second / 'notice.txt').read_text())}


class WindowReader(_Accessibility):
    window = None

    def _root(self, pid):
        return self.window.ref if self.window is not None else super()._root(pid)


class Journey:
    def __init__(self, locale, stack, report):
        (self.menu, self.extensions, self.settings, self.folder, self.rescan, self.show,
         self.current, self.off, self.license, self.license_title) = UI[locale]
        self.env = dict(os.environ, LANG=locale + '.UTF-8', LC_ALL=locale + '.UTF-8', LOCPATH='/work/locale')
        self.reader = WindowReader()
        stack.callback(self.reader.close)
        self.report, self.stack, self.pid, self.settings_xid = report, stack, None, None
        self.name, self.works = make_catalog()

    def wait(self, label, probe, seconds=7):
        end = time.monotonic() + seconds
        while True:
            require(self.proc.poll() is None, 'Installed application exited during ' + label)
            value = probe()
            if value:
                return value
            require(time.monotonic() < end, 'Timed out: ' + label)
            time.sleep(.06)

    def before_open(self):
        self.reader.window = None
        return self.wait('visible owned windows', lambda: capture_window_baseline(self.reader, self.pid))

    def bind_opened(self, before):
        self.reader.window = self.wait('one newly visible owned window',
                                       lambda: find_opened_window(self.reader, self.pid, before))
        return self.reader.window

    def nodes(self, role=None):
        return self.reader.nodes(self.pid, role=role)

    def one(self, role, name):
        matches = [n for n in self.nodes(role) if n.name == name and n.enabled]
        require(len(matches) <= 1, 'Ambiguous ' + role + ': ' + name)
        return matches[0] if matches else None

    def key(self, key, xid):
        require(active_window(self.pid) == xid, 'Key target left the owned window')
        _run('xdotool', 'key', '--clearmodifiers', key)

    def click(self, node, xid):
        x, y, w, h = node.rect
        left, top, right, bottom = client_box(xid)
        require(node.visible and w > 0 and h > 0 and left <= x + w//2 < right and top <= y + h//2 < bottom,
                'Control is outside the owned client: ' + node.name)
        require(active_window(self.pid) == xid, 'Click target is not active')
        _run('xdotool', 'mousemove', x + w//2, y + h//2, 'click', 1)

    def tab(self, role, name):
        for _ in range(40):
            n = self.one(role, name)
            if n and n.states & FOCUSED:
                return n
            self.key('Tab', self.settings_xid)
        raise AssertionError('Cannot reach by Tab: ' + name)

    def start(self):
        self.proc = sp.Popen([str(APP), '--chat'], cwd='/work', env=self.env,
                             stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.stack.callback(stop, self.proc)
        self.pid = self.proc.pid
        require(os.path.samefile(f'/proc/{self.pid}/exe', APP), 'Not the installed executable')
        self.main = self.wait('workbench', lambda: active_window(self.pid))
        self.report['pids'].append(self.pid)
        self.open_settings()

    def open_settings(self):
        before = self.before_open()
        menu = self.wait('desktop menu', lambda: self.one('push button', self.menu))
        self.click(menu, self.main)
        entry = self.wait('Extensions menu item', lambda: next((n for n in self.reader.nodes(self.pid, menu_item=self.extensions)
                                                                 if n.visible and n.enabled), None))
        x, y, w, h = entry.rect
        _run('xdotool', 'mousemove', x + w//2, y + h//2, 'click', 1)
        self.settings_xid = self.wait('owned settings', lambda: (xid if (xid := active_window(self.pid)) and xid != self.main else None))
        self.settings_window = self.bind_opened(before)
        node = self.wait('localized settings title', lambda: next((n for n in self.nodes() if n.name == self.settings and n.visible), None))
        require(0 < node.rect[2] <= 640, 'Settings did not open at a narrow width')
        self.report['settingsWidths'].append(node.rect[2])

    def close_settings(self):
        self.key('Escape', self.settings_xid)
        self.wait('return to workbench', lambda: active_window(self.pid) == self.main)

    def quit(self):
        self.close_settings()
        self.key('alt+F4', self.main)
        rc = self.proc.wait(timeout=8)
        self.report['exits'].append(rc)
        require(rc == 0, 'Unclean desktop exit')

    def popup(self, selected, choices, choose=None, picture=None):
        self.tab('combo box', self.current + (' · ' + self.label(selected) if selected else ''))
        self.key('space', self.settings_xid)
        def menu():
            rows = [n for n in self.nodes('list item') if n.name in (self.off, self.label(FIRST), self.label(SECOND))]
            return sorted(rows, key=lambda n: n.rect[1]) if len(rows) == 3 and all(n.visible for n in rows) else None
        rows = self.wait('three visible menu choices', menu)
        names = [self.off, *(self.label(k) for k in choices)]
        require([r.name for r in rows] == names, 'Incorrect menu order or accessible names')
        require([r.name for r in rows if r.states & SELECTED] == [self.label(selected)], 'Wrong selected menu identity')
        self.report['menus'].append({'current': selected, 'items': names, 'chosen': choose})
        if picture:
            self.capture(picture)
        if choose is None:
            self.key('Escape', self.settings_xid)
        else:
            target = next(n for n in rows if n.name == self.label(choose))
            self.click(target, self.settings_xid)

    def label(self, ident):
        return self.name + ' · ' + ident if ident else self.off

    def capture(self, name):
        with ImageGrab.grab(xdisplay=os.environ['DISPLAY']) as frame:
            box = client_box(self.settings_xid)
            require(0 <= box[0] < box[2] <= frame.width and 0 <= box[1] < box[3] <= frame.height, 'Settings client is clipped')
            frame.crop(box).save(Path('/receipts') / (name + '.png'))

    def refresh(self):
        self.tab('push button', self.rescan)
        self.key('space', self.settings_xid)

    def toggle(self):
        self.tab('check box', self.show)
        self.key('space', self.settings_xid)

    def prefs(self, ident, enabled):
        def saved():
            cfg = configparser.ConfigParser(interpolation=None)
            cfg.read(PREFS, encoding='utf-8')
            return (cfg.has_option('extensions', 'mascot') and cfg.get('extensions', 'mascot') == ident
                    and cfg.getboolean('extensions', 'mascotEnabled') == enabled)
        self.wait('persisted pack ID and display preference', saved)

    def verify_selection(self, ident, enabled, stage, notice=False):
        self.report['stage'] = stage
        caption = self.current + (' · ' + self.label(ident) if ident else '')
        box = self.wait('selected pack: ' + caption, lambda: self.one('combo box', caption))
        self.wait('visibility switch', lambda: (n := self.one('check box', self.show)) and bool(n.states & _CHECKED) == enabled)
        self.prefs(ident, enabled)
        if enabled:
            art, expected_notice = self.works[ident]
            other = self.works[SECOND if ident == FIRST else FIRST][0]
            def credit():
                return any(all(v in n.name for v in (art['author'], art['license'], art['source']))
                           and other['author'] not in n.name for n in self.nodes())
            self.wait('credit of selected artwork', credit)
            if notice:
                self.tab('push button', self.license)
                before = self.before_open()
                self.key('space', self.settings_xid)
                dialog = self.wait('owned license dialog', lambda: (xid if (xid := active_window(self.pid))
                                   and xid not in (self.main, self.settings_xid) else None))
                self.bind_opened(before)
                def matched_notice():
                    return any(n.visible and n.name == self.license_title and
                               n.text.replace('\u2029', '\n').replace('\u2028', '\n').strip() == expected_notice.strip()
                               for n in self.nodes())
                self.wait('selected license text', matched_notice)
                self.key('Escape', dialog)
                self.reader.window = self.settings_window
                self.wait('back from license', lambda: active_window(self.pid) == self.settings_xid)
        else:
            require(not any(n.name == self.license and n.visible for n in self.nodes('push button')), 'Hidden pack still offers a license')
        self.report['states'].append(dict(stage=stage, pid=self.pid, selectedId=ident, accessibleName=box.name,
                                          enabled=enabled, author=self.works[ident][0]['author'] if enabled else None,
                                          checkedLicense=notice))

    def run(self):
        self.start()
        # User chooses the disposable directory. The test never writes the application's preferences.
        self.tab('text', self.folder)
        self.key('ctrl+a', self.settings_xid)
        _run('xdotool', 'type', '--clearmodifiers', str(CATALOG))
        self.key('Tab', self.settings_xid)
        self.refresh()
        self.popup('', [FIRST, SECOND], choose=FIRST)
        if not self.one('check box', self.show).states & _CHECKED:
            self.toggle()
        self.verify_selection(FIRST, True, 'reviewed', notice=True)
        (CATALOG / '10-reviewed').rename(CATALOG / '30-reviewed')
        self.refresh()
        self.popup(FIRST, [SECOND, FIRST], picture='reordered-menu')
        self.verify_selection(FIRST, True, 'reordered')
        self.quit(); self.start()
        self.verify_selection(FIRST, True, 'cold-reviewed', notice=True)
        self.popup(FIRST, [SECOND, FIRST], choose=SECOND)
        self.verify_selection(SECOND, True, 'explicit-local', notice=True)
        self.tab('combo box', self.current + ' · ' + self.label(SECOND))
        self.capture('selected-local')
        self.toggle(); self.refresh(); self.quit(); self.start()
        self.verify_selection(SECOND, False, 'cold-display-off')
        self.popup(SECOND, [SECOND, FIRST], choose='')
        self.refresh(); self.quit(); self.start()
        self.verify_selection('', False, 'cold-no-pack')
        self.quit()


def worker(language):
    root = Path('/work')
    require(os.getcwd() == str(root) and not any(k in os.environ for k in ('DISPLAY', 'XAUTHORITY', 'WAYLAND_DISPLAY'))
            and {n for _, n in socket.if_nameindex()} == {'lo'} and all(os.readlink('/proc/self/ns/'+n) != os.environ['OUTER_'+n]
            for n in ('net', 'mnt', 'pid')), 'An isolated X11 seat is required')
    report = dict(locale=language, stage='setup', passed=False, pids=[], exits=[], states=[], menus=[], settingsWidths=[])
    try:
        sp.run(['localedef', '--no-archive', '-i', language, '-f', 'UTF-8', str(root/'locale'/(language+'.UTF-8'))], check=True)
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True, screen_size=(640, 720))
            _private_environment(root)
            actor = Journey(language, stack, report)
            report['stage'] = 'open-selector'
            actor.run()
        report.update(passed=True, stage='complete', installedDesktopSha256=digest(APP))
    except Exception as exc:
        report['error'] = str(exc)
        raise
    finally:
        Path('/receipts/result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')


def launch(args):
    app, sdk = args.app.resolve(strict=True), args.sdk.resolve(strict=True)
    require(app.name == 'gxde-aios-desktop' and app.parent.name == 'bin' and (app.parents[1]/'share/gxde-aios/mascots'/FIRST/'mascot.json').is_file(),
            'Install the Desktop and MascotSparky components in one prefix first')
    tests = Path(__file__).resolve().parents[1]
    args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    for language in args.locale or UI:
        output = Path(tempfile.mkdtemp(prefix=language+'-', dir=args.artifacts)).resolve()
        print(output, flush=True)
        argsv = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--cap-drop', 'ALL', '--clearenv', '--ro-bind', '/usr', '/usr']
        for p in map(Path, ('/bin', '/sbin', '/lib', '/lib64')):
            if p.is_symlink(): argsv += ['--symlink', os.readlink(p), str(p)]
            elif p.is_dir(): argsv += ['--ro-bind', str(p), str(p)]
        argsv += ['--dir', '/etc']
        for name in ('ld.so.cache', 'fonts', 'X11', 'dbus-1', 'passwd', 'group', 'localtime'):
            path = Path('/etc')/name
            if path.exists(): argsv += ['--ro-bind', str(path.resolve()), str(path)]
        argsv += ['--proc', '/proc', '--dev', '/dev', '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run',
                  '--tmpfs', '/work', '--chdir', '/work', '--ro-bind', str(app.parents[1]), '/installed', '--ro-bind', str(sdk), '/sdk',
                  '--ro-bind', str(tests), '/tests', '--bind', str(output), '/receipts']
        env = dict(PATH='/usr/bin:/bin', HOME='/work/home', USERPROFILE='/work/home', XDG_CONFIG_HOME='/work/config',
                   XDG_DATA_HOME='/work/data', XDG_CACHE_HOME='/work/cache', XDG_STATE_HOME='/work/state', XDG_RUNTIME_DIR='/work/run',
                   DSH_HOME='/work/dsh', DSH_AGENTS_HOME='/work/agents', LANG='C.UTF-8', LC_ALL='C.UTF-8', QT_QPA_PLATFORM='xcb',
                   QT_QUICK_BACKEND='software', QT_ACCESSIBILITY='1', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', QT_SCALE_FACTOR='1',
                   QML_IMPORT_PATH='/sdk/lib/qt6/qml', LD_LIBRARY_PATH='/sdk/lib:/sdk/lib/qt6/qml/QtQuick/Controls/Gxde',
                   DBUS_SYSTEM_BUS_ADDRESS='unix:path=/run/no-system-bus', DSH_TELEMETRY_DISABLED='1', OTEL_SDK_DISABLED='true')
        env.update({'OUTER_'+n:os.readlink('/proc/self/ns/'+n) for n in ('net','mnt','pid')})
        for key, value in env.items(): argsv += ['--setenv', key, value]
        argsv += ['--', '/bin/sh', '-ec', 'umask 077; mkdir -m700 home config data cache state run dsh agents locale; '
                  'mkdir -m1777 /tmp/.X11-unix; exec dbus-run-session -- /usr/bin/python3 -B /tests/mascot_theme/selector_x11.py --worker "$1"',
                  'mascot-selector', language]
        sp.run(argsv, check=True, timeout=140)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path)
    parser.add_argument('--sdk', type=Path)
    parser.add_argument('--artifacts', type=Path)
    parser.add_argument('--locale', choices=UI, action='append')
    parser.add_argument('--worker', choices=UI, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    if args.worker: worker(args.worker)
    elif args.app and args.sdk and args.artifacts: launch(args)
    else: parser.error('--app, --sdk and --artifacts are required')
