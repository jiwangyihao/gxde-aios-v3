#!/usr/bin/env python3
"""Keyboard-only proxy preferences; private installed X11 window, no Host or proxy server."""
import argparse
import configparser
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from attachments.desktop import _CHECKED, _private_environment, _run
from attachments.verify import require, stop
from explicit_data_dir_x11 import wait_for
from f142.settings_x11 import _FOCUSED, digest
from settings_keyboard_x11 import MAIN, SETTINGS, SELECTED, SettingsWindow

DIRECT, HTTP = '直接连接', 'HTTP 代理'
TARGET, VIA = '代理绑定的 DSH 地址', 'HTTP 代理地址'
SAVE, MENU, NAV = '保存桌面连接代理', '桌面菜单', '设置分区'
SUCCESS = '桌面连接代理已保存。'
REJECTION = '请输入准确的非回环 DSH HTTPS 地址和 HTTP 代理地址，仅可包含协议、主机和端口。'
SAVED = dict(mode='http', authority='https://saved.invalid:443', proxy='http://127.0.0.1:18082')
NEW = dict(mode='http', authority='https://edited.invalid:4443', proxy='http://127.0.0.1:18083')
STRAIGHT = dict(mode='direct', authority='', proxy='')


def route(path):
    ini = configparser.RawConfigParser(interpolation=None, delimiters=('=',))
    ini.read(path, encoding='utf-8-sig')
    return {key: ini.get('connectionProxy', 'desktop'+chr(92)+key) for key in SAVED}


def exercise(args, proof):
    work = Path(os.environ['M9_LANE'])
    require(work == Path.cwd() and os.environ['HOME'] == os.environ['M9_TEST_HOME']
            and all(Path(os.environ[k]).is_relative_to(work/'profile') for k in
                    ('HOME', 'DSH_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR'))
            and os.readlink('/proc/self/ns/net') != os.environ['PROXY_KEYS_OUTER_NET']
            and {line.split(':')[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]} == {'lo'}
            and os.environ['DBUS_SESSION_BUS_ADDRESS'].startswith('unix:')
            and not any(os.environ.get(k) for k in ('GXDE_DSH_LAUNCH_URL', 'http_proxy', 'https_proxy', 'all_proxy',
                                                    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'WAYLAND_DISPLAY')),
            'Requires a fresh private profile, display, bus and network namespace')
    cfg = Path(os.environ['XDG_CONFIG_HOME'])/'GXDE/gxde-aios-desktop.conf'
    start = STRAIGHT if args.case == 'mode' else SAVED
    cfg.parent.mkdir(parents=True, exist_ok=True)
    with cfg.open('x', encoding='utf-8') as seed:
        seed.write('[connectionProxy]\n')
        for k, v in start.items():
            seed.write('desktop'+chr(92)+k+'='+v+'\n')
    require(route(cfg) == start, 'Private route seed differs')
    with ExitStack() as stack:
        bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile', '--address=unix:path='+str(work/'atspi'), '--print-address=1'], stdout=sp.PIPE, text=True)
        stack.callback(stop, bus)
        os.environ['AT_SPI_BUS_ADDRESS'] = bus.stdout.readline().strip()
        _run('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
        os.environ['GXDE_ATTACHMENT_XVFB_PID'] = Path('/tmp/.X'+os.environ['DISPLAY'][1:].split('.')[0]+'-lock').read_text().strip()
        _private_environment(work)
        wm = sp.Popen(['openbox', '--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, wm)
        wait_for(lambda: 'window id #' in _run('xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 'No private window manager')
        ui = SettingsWindow(args.app, work, args.artifacts, {})
        stack.callback(ui.accessibility.close)
        ui.env.update(os.environ); ui.scale = 1
        ui.record = dict(keys=[], pages=[])
        ui.main = sp.Popen([args.app, '--chat'], cwd=work, env=ui.env, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, ui.main)
        ui.main_xid = ui.wait('installed workbench', lambda: ui.visible_window(MAIN))
        require(os.path.samefile('/proc/'+str(ui.main.pid)+'/exe', args.app), 'Not the installed ELF')
        proof.update(pid=ui.main.pid, elfSha256=digest(args.app), mainXid=ui.main_xid)
        _run('xdotool', 'windowactivate', ui.main_xid)
        def active(xid): return int(_run('xdotool', 'getactivewindow')) == int(xid)
        ui.wait('active workbench', lambda: active(ui.main_xid))
        ui.xid = ui.main_xid; ui.accessibility.title = MAIN
        def key(k):
            require(active(ui.xid), 'Input would hit another window')
            proof['keys'].append(k); ui.key(k)
        def focused(name):
            return next((n for n in ui.nodes() if n.name == name and n.states & _FOCUSED), None)
        def at(name):
            n = ui.wait('keyboard focus: '+name, lambda: focused(name), 3)
            require(ui.xid == ui.main_xid or ui.contained(n), 'Focused control is outside the settings window: '+name)
            proof['focus'].append(dict(name=name, role=n.role, rect=n.rect))
        def tab_to(name, limit=10):
            for _ in range(limit):
                if focused(name): break
                key('Tab')
            at(name)
        def checked(name):
            radios = {n.name:bool(n.states & _CHECKED) for n in ui.nodes() if n.role == 'radio button' and n.name in (DIRECT, HTTP)}
            require(radios == {DIRECT:name == DIRECT, HTTP:name == HTTP}, 'Actual checked mode differs: '+str(radios))
            proof['modes'].append(name)
        def opened():
            at(MENU); key('ctrl+comma')
            ui.xid = ui.wait('settings opened', lambda: ui.visible_window(SETTINGS))
            ui.wait('settings active', lambda: active(ui.xid))
            require(int(_run('xdotool', 'getwindowpid', ui.xid)) == ui.main.pid, 'Wrong settings owner')
            ui.accessibility.title = SETTINGS; ui.bounds = ui.bounds_of(ui.xid)
            at(NAV)
            for _ in range(6):
                if any(n.name == '连接代理' and n.role == 'list item' and n.states & SELECTED for n in ui.nodes()): break
                key('Down')
            ui.page(5)
        def cancel():
            key('Escape'); ui.wait('single Escape dismisses settings', lambda: not ui.visible_window(SETTINGS), 4)
            ui.wait('workbench reactivated', lambda: active(ui.main_xid), 4)
            ui.xid = ui.main_xid; ui.accessibility.title = MAIN; at(MENU)
        def disk(expected, stage):
            got = route(cfg); require(got == expected, 'Persisted private route differs at '+stage)
            proof['disk'].append(dict(stage=stage, route=got))
        def fields(expected):
            require((ui.field(TARGET).text, ui.field(VIA).text) == (expected['authority'], expected['proxy']), 'Visible route is not the saved route')
        def fill(name, value):
            at(name); ui.type_focused(name, value)
        def feedback_frame(stage, message, focus_name, expected):
            # First observation of the completed action, before another key, scroll or reopen.
            nodes = ui.nodes()
            labels = [n for n in nodes if n.name == message]
            require(len(labels) == 1, 'Expected one native feedback label')
            label = labels[0]
            target = next((n for n in nodes if n.name == focus_name and n.states & _FOCUSED), None)
            require(target and ui.contained(target), 'Result lost its visible keyboard focus')
            x, y, width, height = label.rect
            left, top, right, bottom = ui.bounds
            require(left <= x and top <= y and x + width <= right and y + height <= bottom,
                    'Feedback label is clipped by the settings window')
            image_name = stage + '-frame.png'
            with ui.screenshot(image_name) as frame:
                if args.feedback_only:
                    require(frame.size == (940, 700), 'Not the reported 940x700 settings client')
                # Check the observed label itself, not the extent of the containing proxy panel.
                crop = frame.crop((x-left, y-top, x-left+width, y-top+height)).convert('L')
                histogram = crop.histogram()
                background = max(range(len(histogram)), key=histogram.__getitem__)
                ink = crop.point(lambda v: 255 if abs(v-background) >= 48 else 0).getbbox()
                require(ink is not None, 'Feedback has an accessible name but no painted text')
            got = route(cfg)
            require(got == expected, 'Stored route at the feedback frame differs')
            proof.setdefault('feedbackFrames', {})[stage] = dict(message=message, labelRect=label.rect,
                    inkBoundsInLabel=ink, focus=focus_name, focusRect=target.rect, windowLTRB=ui.bounds,
                    route=got, lastKey=proof['keys'][-1], keyCount=len(proof['keys']), image=image_name)
        tab_to(MENU, 64); opened(); checked(HTTP if start == SAVED else DIRECT)
        disk(start, 'open')
        if args.case == 'mode':
            key('Tab'); at(DIRECT); key('Right'); at(HTTP); checked(HTTP)
            key('Tab'); at(TARGET); key('shift+Tab'); at(HTTP)
            key('Left'); at(DIRECT); checked(DIRECT)
            require(not any(n.name in (TARGET, VIA) for n in ui.nodes()), 'Hidden route inputs stayed reachable')
            key('Tab'); at(SAVE); key('shift+Tab'); at(DIRECT)
            key('Down'); at(HTTP); checked(HTTP); key('Up'); at(DIRECT); checked(DIRECT)
            key('Right'); at(HTTP); checked(HTTP); disk(STRAIGHT, 'dirty-mode')
            cancel(); opened(); checked(DIRECT); disk(STRAIGHT, 'reopened'); cancel()
        elif args.case == 'cancel':
            tab_to(TARGET); fill(TARGET, NEW['authority']); key('Tab'); fill(VIA, NEW['proxy'])
            disk(SAVED, 'dirty-fields'); key('ctrl+a'); cancel(); disk(SAVED, 'cancelled')
            opened(); checked(HTTP); fields(SAVED); disk(SAVED, 'reopened'); cancel()
        else:
            bad_target = args.case == 'invalid-target'; bad_field = TARGET if bad_target else VIA
            tab_to(TARGET); fill(TARGET, 'http://bad.invalid' if bad_target else NEW['authority'])
            key('Tab'); fill(VIA, NEW['proxy'] if bad_target else 'https://wrong.invalid')
            tab_to(SAVE); key('space'); disk(SAVED, 'rejected'); at(bad_field)
            feedback_frame('rejected', REJECTION, bad_field, SAVED)
            fill(bad_field, NEW['authority' if bad_target else 'proxy']); disk(SAVED, 'corrected-draft')
            tab_to(SAVE); key('space'); ui.wait('accepted local save', lambda: route(cfg) == NEW)
            at(SAVE); disk(NEW, 'explicit-save'); feedback_frame('explicit-save', SUCCESS, SAVE, NEW)
            if not args.feedback_only:
                fields(NEW); cancel(); opened(); checked(HTTP); fields(NEW)
                disk(NEW, 'reopened'); key('Tab'); at(HTTP); key('Left'); at(DIRECT); checked(DIRECT)
                disk(NEW, 'before-explicit-direct'); key('Tab'); at(SAVE); key('space')
                ui.wait('explicit direct save', lambda: route(cfg) == STRAIGHT); at(SAVE); disk(STRAIGHT, 'explicit-direct')
                ui.screenshot('saved-direct.png').close()
                cancel(); opened(); checked(DIRECT)
            cancel()
        key('alt+F4'); proof['desktopExit'] = ui.main.wait(timeout=8)
        require(proof['desktopExit'] == 0, 'Workbench did not exit normally')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--case', choices=('mode', 'cancel', 'invalid-target', 'invalid-proxy'), required=True)
    p.add_argument('--feedback-only', action='store_true', help='Capture rejection and explicit HTTP save without reopening')
    p.add_argument('--app', type=Path, required=True); p.add_argument('--artifacts', type=Path, required=True)
    args = p.parse_args(); proof = dict(case=args.case, status='failed', keys=[], focus=[], modes=[], disk=[])
    if args.feedback_only and args.case not in ('invalid-target', 'invalid-proxy'):
        p.error('--feedback-only requires an invalid-address case')
    try:
        exercise(args, proof); proof['status'] = 'passed'
    except Exception as exc:
        proof['error'] = str(exc); raise
    finally:
        (args.artifacts/'result.json').write_text(json.dumps(proof, ensure_ascii=False, indent=2)+'\n')
