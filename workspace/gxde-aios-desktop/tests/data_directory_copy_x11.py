#!/usr/bin/env python3
"""Exercise only current-directory reading in an installed desktop on an isolated X11 seat."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp

from attachments.desktop import _private_environment, _run
from attachments.verify import require, stop
from data_directory_switch_x11 import MutationWatch, snapshot
from explicit_data_dir_x11 import wait_for
from settings_keyboard_x11 import MAIN, SETTINGS, SELECTED, SettingsWindow, digest


def exercise(args, report):
    root = Path(os.environ['M9_LANE'])
    require(root == Path.cwd(), 'Wrong workspace')
    require(os.environ['HOME'] == os.environ['M9_TEST_HOME'] and all(Path(os.environ[k]).is_relative_to(root / 'profile')
            for k in ('HOME', 'DSH_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_RUNTIME_DIR'))
            and os.readlink('/proc/self/ns/net') != os.environ['COPY_OUTER_NET']
            and {line.split(':')[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]} == {'lo'}
            and not os.environ.get('GXDE_DSH_LAUNCH_URL'), 'Refusing a non-private seat')
    require(args.app.resolve().is_file() and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:'), 'Missing installation or private session')
    suffix = ('较长的目录名 with spaces %1 & ' * 4) + '末项'
    saved, fixed = [root / (prefix + suffix) for prefix in ('普通设置 ', '固定根 ')]
    candidate = root / 'unapplied'
    candidate.mkdir()
    locator = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE/gxde-aios-desktop/desktop-data-root.json'
    locator.parent.mkdir(parents=True, exist_ok=True)
    locator.write_text(json.dumps({'version': 1, 'root': str(saved)}, ensure_ascii=False))
    manifests = []
    for path in (saved, fixed):
        directory = path / 'desk'
        directory.mkdir(parents=True)
        manifest = directory / 'desk.json'
        manifest.write_text(json.dumps({'version': 1, 'todoOnTop': path == saved}))
        manifests.append(manifest)
    expected = str(fixed if args.mode == 'fixed' else saved)
    files = [locator, *manifests]
    before = {str(p): snapshot(p) for p in files}
    with ExitStack() as stack:
        bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile', '--address=unix:path='+str(root/'atspi'), '--print-address=1'], stdout=sp.PIPE, text=True)
        stack.callback(stop, bus)
        os.environ['AT_SPI_BUS_ADDRESS'] = bus.stdout.readline().strip()
        _run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X'+os.environ['DISPLAY'][1:].split('.')[0]+'-lock').read_text().strip()
        _private_environment(root)
        wm = sp.Popen(['openbox', '--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, wm)
        wait_for(lambda: 'window id #' in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 'No private window manager')
        ui = SettingsWindow(args.app, root, args.artifacts, {})
        stack.callback(ui.accessibility.close)
        ui.scale = 1
        ui.record = report
        ui.env.update(os.environ)
        argsv = [str(args.app), '--chat'] + (['--data-dir', str(fixed)] if args.mode == 'fixed' else [])
        log = stack.enter_context((args.artifacts/'desktop.log').open('xb'))
        ui.main = sp.Popen(argsv, cwd=root, env=ui.env, stdout=log, stderr=sp.STDOUT)
        stack.callback(stop, ui.main)
        ui.main_xid = ui.wait('installed workbench', lambda: ui.visible_window(MAIN))
        _run('xdotool', 'windowactivate', ui.main_xid)
        def active(xid):
            return int(_run('xdotool', 'getactivewindow')) == int(xid)
        ui.wait('active workbench', lambda: active(ui.main_xid))
        exe = Path(f'/proc/{ui.main.pid}/exe')
        require(os.path.samefile(exe, args.app), 'Not the installed executable')
        report.update(pid=ui.main.pid, mainXid=ui.main_xid, argv=argsv, executableSha256=digest(exe), expected=expected)
        ui.xid = ui.main_xid
        ui.accessibility.title = MAIN
        ui.tab_to(('桌面菜单',), 64)
        watched = [locator.parent, candidate, saved, fixed, *(p.parent for p in manifests)]
        watch = MutationWatch(*watched)
        stack.callback(watch.close)
        def focused(name):
            return ui.wait('focus: '+name, lambda: ui.observe_focus((name,)), 5)
        def press(key):
            require(active(ui.xid), 'The key would hit another window')
            report['keys'].append(key)
            ui.key(key)
        def clipboard():
            return sp.check_output([args.reader, '--read-clipboard'], timeout=4)
        sp.run([args.reader, '--clear-clipboard'], check=True, timeout=4)
        require(clipboard() == b'', 'Private clipboard was not empty')
        for action in ('cancel', 'copy'):
            focused('桌面菜单'); press('ctrl+comma')
            ui.xid = ui.wait('owned settings', lambda: ui.visible_window(SETTINGS))
            ui.wait('settings active', lambda: active(ui.xid))
            require(int(_run('xdotool', 'getwindowpid', ui.xid)) == ui.main.pid, 'Wrong settings owner')
            ui.accessibility.title = SETTINGS
            ui.bounds = ui.bounds_of(ui.xid)
            focused('设置分区')
            for _ in range(6):
                if any(n.name == '数据目录' and n.role == 'list item' and n.states & SELECTED for n in ui.nodes()):
                    break
                press('Down')
            ui.page(4); press('Tab')
            field = focused('当前目录')
            require(field.role in ('text', 'entry') and field.enabled and ui.contained(field), 'No usable path field')
            def text_is_path():
                return any(n.name == '当前目录' and n.text == expected and n.visible for n in ui.accessibility.nodes(ui.main.pid, role=field.role))
            require(text_is_path(), 'Accessible value is not the complete original path')
            edit_names = {'新数据目录', '浏览目录…', '切换桌面数据目录'}
            visible_actions = sorted(n.name for n in ui.nodes() if n.name in edit_names)
            require(set(visible_actions) == (edit_names if args.mode == 'ordinary' else set()), 'Wrong mode-specific controls')
            press('ctrl+a')
            if action == 'copy':
                press('BackSpace'); press('x'); require(text_is_path(), 'The read-only path was edited')
                press('ctrl+a'); press('ctrl+c')
                raw = clipboard(); require(raw == expected.encode('utf-8'), 'Clipboard differs byte for byte')
                (args.artifacts/'clipboard.utf8').write_bytes(raw)
                report.update(clipboardBytes=len(raw), clipboardSha256=hashlib.sha256(raw).hexdigest())
                ui.screenshot('focused-current-directory.png').close()
            if action == 'cancel' and args.mode == 'ordinary':
                press('Tab'); focused('新数据目录')
                ui.command('type', '--clearmodifiers', '--file', '-', value=str(candidate))
                require(any(n.name == '新数据目录' and n.text == str(candidate) for n in ui.accessibility.nodes(ui.main.pid, role='text')), 'No unapplied proposal')
                press('shift+Tab'); focused('当前目录')
            press('Escape')
            ui.wait('settings dismissed', lambda: not ui.visible_window(SETTINGS), 5)
            ui.wait('original workbench reactivated', lambda: active(ui.main_xid), 5)
            ui.xid = ui.main_xid; ui.accessibility.title = MAIN
            back = focused('桌面菜单')
            require(clipboard() == (b'' if action == 'cancel' else expected.encode('utf-8')), 'Dismissal copied or rewrote the clipboard')
            watch.require_quiet()
            require({str(p): snapshot(p) for p in files} == before and not list(candidate.iterdir()), 'Locator, data or unsubmitted candidate changed')
            report['journeys'].append(dict(action=action, returnedTo=back.name, fieldRect=field.rect, controls=visible_actions, mutationEvents=0))
        report.update(watched=[str(p) for p in watched], unchanged=before)
        press('alt+F4'); report['desktopExit'] = ui.main.wait(timeout=7)
        require(report['desktopExit'] == 0, 'Desktop did not close normally')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('ordinary', 'fixed'), required=True)
    for name in ('app', 'reader', 'artifacts'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    report = dict(mode=args.mode, status='failed', keys=[], pages=[], journeys=[])
    try:
        exercise(args, report)
        report['status'] = 'passed'
    finally:
        (args.artifacts/'result.json').write_text(json.dumps(report, indent=2, ensure_ascii=False)+'\n')
