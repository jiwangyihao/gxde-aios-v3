#!/usr/bin/env python3
"""Read and copy the installed About page via real keys on a private X11 display."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from about_window_x11 import AboutWindow, digest, home_environment, process_receipt
from attachments.desktop import _private_environment, _run
from attachments.verify import boot_display, require
from plugin_action.window import FOCUSED, window_area
from portal_popup_x11 import Native

TITLE = 'About GXDE AIOS'
NOTICE = 'This release of GXDE AIOS does not declare an application license.'
SOURCE = 'Source for this application: https://github.com/jiwangyihao/gxde-aios-v3'
LEGACY = 'Legacy reference: gxde-ai-see by GXDE OS Team, licensed under GPL-3.0-or-later.'
LINK = 'Legacy reference source: github.com/GXDE-OS/gxde-ai-see'
CONFIRM = 'Open in the system browser?'
SCREENS = {'narrow': (520, 480), 'wide': (1280, 900)}


def mapped_clients(native, start):
    # Openbox may report the map through the WM frame, the client, or both.
    native.pump()
    live, opened = set(), []
    for event in native.events[start:]:
        if event['kind'] not in ('map', 'unmap', 'destroy'):
            continue
        window = event['identity']
        client = window.get('ownerWindow') or window['xid']
        if event['kind'] == 'map':
            if client not in live:
                opened.append(client)
                live.add(client)
        else:
            live.discard(client)
    return opened


def exercise(args, evidence):
    work = Path('/work')
    require(Path.cwd() == work and not any(k in os.environ for k in ('DISPLAY', 'WAYLAND_DISPLAY')),
            'Refusing an inherited display')
    require(os.readlink('/proc/self/ns/net') != os.environ['ABOUT_OUTER_NET']
            and {r['ifname'] for r in json.loads(_run('ip', '-j', 'link'))} == {'lo'}, 'Expected private network')
    env = home_environment(work / 'profile')
    os.environ.update(env)
    app = args.prefix / 'bin/gxde-aios-desktop'
    with ExitStack() as stack:
        boot_display(stack, work, isolated_socket_dir=True, screen_size=SCREENS[args.layout])
        _private_environment(work)
        ui = AboutWindow(app, None, dict(os.environ), args.artifacts, stack, size=None)
        evidence['desktop'] = process_receipt(ui.main, app)
        ui.open_about()

        def focused(name):
            return ui.wait('focused '+name, lambda: next((n for n in ui.nodes() if n.name == name and n.states & FOCUSED), None))

        focused('Close')
        dialog = _run('xdotool', 'getactivewindow')
        require(int(_run('xdotool', 'getwindowpid', dialog)) == ui.main.pid
                and dialog != ui.evidence['windows'][0]['xid'], 'Expected separate owned About window')
        bounds = window_area(dialog)
        evidence['windowPhysicalPixels'] = bounds
        w = bounds[2] - bounds[0]
        require(w <= 550 if args.layout == 'narrow' else w >= 620, 'Unexpected actual About width')
        # X11 uses physical pixels; the Qt accessibility bridge reports logical pixels.
        # Compare controls against their own scrolling pane, not the native window bounds.
        pane, = [n for n in ui.accessibility.nodes(ui.main.pid, role='panel') if n.name == TITLE and n.visible]
        left, top, pane_width, pane_height = pane.rect
        right, bottom = left + pane_width, top + pane_height
        bars = [n for n in ui.accessibility.nodes(ui.main.pid, role='scroll bar') if n.name == TITLE and n.visible]
        if bars:
            require(len(bars) == 1, 'Expected one vertical About scrollbar')
            right = bars[0].rect[0]
        else:
            require(args.layout == 'wide', 'Narrow content has no accessible scrollbar')
        evidence['readingBoundsLogical'] = [left, top, right, bottom]

        def in_view(n):
            x, y, width, height = n.rect
            return width > 0 and height > 0 and left <= x and x + width <= right + 1 and top - 1 <= y and y + height <= bottom + 1

        def at(name):
            role = 'heading' if name == 'GXDE AIOS' else 'push button' if name == LINK else 'text'
            return next((n for n in ui.accessibility.nodes(ui.main.pid, role=role) if n.name == name), None)

        def visible(name):
            def match():
                node = at(name)
                return node if node and in_view(node) else None
            return ui.wait('fully visible '+name, match)

        title = visible('GXDE AIOS')
        first_y = title.rect[1]
        if bars:
            ui.key('Page_Down')
            ui.wait('page moved', lambda: at('GXDE AIOS').rect[1] < first_y)
            evidence['pageDownOffset'] = first_y - at('GXDE AIOS').rect[1]
            ui.key('Page_Up')
            ui.wait('first page restored', lambda: abs(at('GXDE AIOS').rect[1] - first_y) <= 1)
        ui.key('End'); visible(LINK)
        ui.key('Home'); visible('GXDE AIOS')
        ui.key('shift+Tab'); focused(LINK); visible(LINK)
        if args.layout == 'narrow':
            ui.key('Home')
            ui.wait('focused About scrollbar', lambda: any(n.name == TITLE and n.states & FOCUSED
                    for n in ui.accessibility.nodes(ui.main.pid, role='scroll bar')))
            _, y, _, height = at(LINK).rect
            require(y >= bottom or y + height <= top, 'Home did not take the link out of view')
            ui.key('Return')
            require(_run('xdotool', 'getactivewindow') == dialog, 'A hidden link was activated')
        # Reopen at the fixed footer, then traverse the visible readings in order.
        ui.key('Escape'); focused('Desktop menu')
        ui.open_about(); focused('Close')
        copied = []
        for text in (NOTICE, SOURCE, LEGACY):
            ui.key('Tab'); node = focused(text); visible(text)
            require(node.text == text, 'Read-only text differs from the displayed reading')
            ui.key('ctrl+a'); ui.key('ctrl+c')
            raw = sp.check_output([args.clipboard, '--read-clipboard'], timeout=5)
            require(raw == text.encode('utf-8'), 'System clipboard changed the reading')
            copied.append({'text': text, 'bytes': len(raw), 'rect': list(node.rect)})
        evidence['copied'] = copied
        ui.key('Tab'); focused(LINK); visible(LINK)
        ui.screenshot('read-to-link')
        native = Native(work)
        stack.callback(native.close)
        # Closing and reopening About can replace its native surface.
        about = native.active()
        require(native.property(about, '_NET_WM_PID') == [ui.main.pid]
                and native.property(about, 'WM_TRANSIENT_FOR') == [int(ui.evidence['windows'][0]['xid'])],
                'Expected the current owned About window')
        bounds = window_area(about)
        if args.layout == 'narrow':
            # Wheel on the gap above the focused link (not on the link or the bar).
            link_before = at(LINK).rect
            _, y, _, height = at(LEGACY).rect
            gap = max(top, y + height), min(bottom, link_before[1])
            require(gap[1] - gap[0] >= 2, 'No visible blank space above the focused link')
            frame, = [n for n in ui.accessibility.nodes(ui.main.pid, role='frame') if n.name == TITLE and n.visible]
            x, y, width, height = frame.rect
            px = round(bounds[0] + ((left + right) / 2 - x) * (bounds[2] - bounds[0]) / width)
            py = round(bounds[1] + (sum(gap) / 2 - y) * (bounds[3] - bounds[1]) / height)
            _run('xdotool', 'mousemove', px, py, 'click', '--repeat', 8, '4')

            def offscreen_link():
                node = at(LINK)
                return node if node and node.rect[1] >= bottom else None

            away = ui.wait('wheel moved focused link entirely below viewport', offscreen_link)
            require(not away.states & FOCUSED, 'Wheel left the offscreen link focused')
            ui.wait('scrollbar focus after wheel', lambda: any(n.name == TITLE and n.states & FOCUSED
                    for n in ui.accessibility.nodes(ui.main.pid, role='scroll bar')))
            native.pump()
            start = len(native.events)
            ui.key('space')
            for tabs in range(1, 13):
                ui.key('Tab')
                if at(LINK).states & FOCUSED:
                    break
            else:
                raise AssertionError('Tab did not return to the link after scrolling away')
            target = visible(LINK)
            opened = mapped_clients(native, start)
            require(not opened and native.active() == about, 'Blind Space mapped a window or deactivated About')
            evidence['wheel'] = {'pointPx': [px, py], 'blankGapLogical': gap, 'before': link_before,
                                 'offscreen': away.rect, 'returnTabs': tabs, 'returned': target.rect,
                                 'offscreenFocused': bool(away.states & FOCUSED), 'blindConfirmations': len(opened)}

        native.pump()
        start = len(native.events)
        ui.key('space'); ui.find(CONFIRM)

        def owned_confirmation():
            native.pump()
            xid = native.active()
            if (xid and xid != about and native.property(xid, '_NET_WM_PID') == [ui.main.pid]
                    and native.property(xid, 'WM_TRANSIENT_FOR') == [about] and native.geometry(xid)):
                return xid

        confirmation = ui.wait('mapped confirmation owned by the current About window', owned_confirmation)
        opened = mapped_clients(native, start)
        require(opened == [confirmation], 'Space did not map exactly one owned confirmation')
        ui.key('Escape'); focused(LINK); visible(LINK)
        native.pump()
        require(native.active() == about and not native.geometry(confirmation), 'Cancel did not return to About')
        evidence.update(explicitConfirmations=len(opened), aboutXid=about, confirmationXid=confirmation)
        ui.key('Tab'); focused('Close'); ui.key('Return'); focused('Desktop menu')
        ui.key('alt+F4'); evidence['desktopExit'] = ui.main.wait(timeout=10)
        require(evidence['desktopExit'] == 0, 'Desktop did not exit normally')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--layout', choices=SCREENS, required=True)
    for name in ('prefix', 'clipboard', 'artifacts', 'qml-root', 'library-root'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        evidence = {'layout': args.layout, 'status': 'failed'}
        try:
            exercise(args, evidence)
            evidence['status'] = 'passed'
        finally:
            (args.artifacts / 'result.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n')
        return
    args.artifacts.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(prefix=args.layout+'-', dir=args.artifacts.resolve()))
    tests = Path(__file__).resolve().parents[1]
    command = ['bwrap', '--die-with-parent', '--new-session', '--unshare-all', '--clearenv',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--ro-bind', '/etc', '/etc', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/dev/shm', '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/work', '--chdir', '/work']
    for source, dest in ((args.prefix, '/app'), (tests, '/tests'), (args.clipboard, '/clipboard'),
                         (args.qml_root, '/qml'), (args.library_root, '/libs')):
        command += ['--ro-bind', str(source.resolve(strict=True)), dest]
    command += ['--bind', str(out), '/receipt']
    env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software',
           'QT_SCALE_FACTOR': '1', 'QT_FONT_DPI': '144', 'QML_IMPORT_PATH': '/qml', 'LD_LIBRARY_PATH': '/libs',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus', 'ABOUT_OUTER_NET': os.readlink('/proc/self/ns/net')}
    for k, v in env.items(): command += ['--setenv', k, v]
    command += ['--', 'dbus-run-session', '--', sys.executable, '-B', '/tests/d1/'+Path(__file__).name,
                '--worker', '--layout', args.layout, '--prefix', '/app', '--clipboard', '/clipboard',
                '--qml-root', '/qml', '--library-root', '/libs', '--artifacts', '/receipt']
    print('Private installed About evidence:', out, flush=True)
    sp.run(command, check=True, timeout=80)


if __name__ == '__main__':
    main()
