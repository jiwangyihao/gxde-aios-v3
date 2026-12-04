#!/usr/bin/python3
"""Physically close the shipping desktop's windows, never a personal X session."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

from attachments.desktop import _private_environment, _run
from attachments.verify import boot_display, require
from portal_popup_x11 import MAIN, PORTAL, Native, WindowAccessibility, digest, save
from window_turn.ui import Native as TrayProbe, wait_for

TODO = '待办 · GXDE AIOS'
TITLES = {'chat': MAIN, 'portal': PORTAL, 'todo': TODO}
PRIVATE_DIRS = ('HOME', 'TMPDIR', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'DSH_HOME', 'DSH_AGENTS_HOME')


def private_env(root):
    env = {}
    for var in PRIVATE_DIRS:
        path = root / var
        path.mkdir(mode=0o700, parents=True)
        env[var] = str(path)
    return env


def observe(app, out):
    root = Path.cwd()
    require(not (root.stat().st_mode & 0o077) and Path(os.environ['HOME']).parent == root,
            'Private profile required')
    require(all(os.readlink('/proc/self/ns/' + n) != os.environ['OUTER_' + n] for n in ('net', 'pid', 'mnt'))
            and 'DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ, 'Refusing host session')
    report = {'appSha256': digest(app), 'status': 'failed', 'cases': []}
    try:
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True)
            _private_environment(root)
            report['noTray'] = TrayProbe(None).tray()
            native = Native(root)
            stack.callback(native.close)
            access = WindowAccessibility()
            stack.callback(access.close)
            log = stack.enter_context((out / 'desktop.log').open('wb'))

            def launch(case, verb):
                env = dict(os.environ)
                env.update(private_env(root / case), LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8')
                child = sp.Popen([app, '--' + verb], env=env, stdin=sp.DEVNULL, stdout=log, stderr=log)
                row = {'case': case, 'launch': verb, 'originalPid': child.pid, 'events': []}
                report['cases'].append(row)
                def swap(intent):
                    require(child.poll() is None, 'Primary exited before forwarding')
                    code = sp.run([app, '--' + intent], env=env, stdout=log, stderr=log, timeout=6).returncode
                    require(code == 0 and child.poll() is None, 'Forward failed or replaced the primary')
                    row['events'].append({'forwarded': intent, 'secondaryExit': code})
                return child, row, swap

            def window(child, verb):
                require(child.poll() is None, 'Original desktop exited too soon')
                native.pump()
                return native.window(child.pid, TITLES[verb])

            def mapped(child, verb):
                win = wait_for('mapped ' + verb, lambda: window(child, verb), 5)
                require(Path('/proc', str(child.pid), 'exe').resolve(strict=True) == app
                        and not win['overrideRedirect'], 'Window is not owned by the requested desktop')
                return win['xid']

            def send(child, row, verb, key):
                xid = mapped(child, verb)
                _run('xdotool', 'windowactivate', '--sync', xid)
                # _NET_ACTIVE_WINDOW can change before Openbox gives the client keyboard focus.
                def focused():
                    state = native.snapshot()
                    return state if state['activeWindow'] == state['focusWindow'] == xid else None
                focus = wait_for('WM and keyboard focus on ' + verb, focused, 5)
                require('WM_DELETE_WINDOW' in _run('xprop', '-id', xid, 'WM_PROTOCOLS'),
                        'Will not close an unmanaged client')
                row['events'].append({'window': verb, 'xid': xid, 'physicalKey': key,
                                      'activeWindow': focus['activeWindow'], 'focusWindow': focus['focusWindow']})
                _run('xdotool', 'key', '--clearmodifiers', key)
                return xid

            def absent(child, verb):
                wait_for('hidden ' + verb + ' under same live PID', lambda: not window(child, verb), 5)

            def last(child, row, verb):
                send(child, row, verb, 'alt+F4')
                row['primaryExit'] = child.wait(timeout=5)
                require(row['primaryExit'] == 0, 'Original primary did not terminate normally')

            for verb in ('todo', 'portal'):
                child, row, _ = launch('only-' + verb, verb)
                last(child, row, verb)

            for first, second, minimize in [('chat', 'portal', False), ('portal', 'chat', False),
                                             ('todo', 'portal', True), ('portal', 'todo', False)]:
                child, row, forward = launch(first + '-then-' + second, first)
                mapped(child, first)
                forward(second)
                survivor = mapped(child, second)
                # A map precedes Openbox's reply to the forwarded window's requestActivate().
                wait_for('WM activation of forwarded ' + second, lambda: native.active() == survivor, 5)
                if minimize:
                    _run('xdotool', 'windowminimize', survivor)
                    wait_for('minimized remaining window', lambda: '_NET_WM_STATE_HIDDEN' in
                             _run('xprop', '-id', survivor, '_NET_WM_STATE'), 5)
                send(child, row, first, 'alt+F4')
                absent(child, first)
                forward(second)
                require(mapped(child, second) == survivor, 'Closing another window replaced its native peer')
                row['events'].append({'survivingXid': survivor, 'wasMinimized': minimize})
                last(child, row, second)

            for verb in ('todo', 'portal'):
                child, row, forward = launch('explicit-hide-' + verb, verb)
                xid = mapped(child, verb)
                if verb == 'todo':
                    send(child, row, verb, 'Escape')
                else:
                    def hide_button():
                        return next((n for n in access.in_window(child.pid, PORTAL) if n.visible and n.enabled
                                     and 'Action' in n.interfaces and n.name == '隐藏传送门'), None)
                    x, y, width, height = wait_for('real Portal hide control', hide_button, 6).rect
                    _run('xdotool', 'mousemove', x + width // 2, y + height // 2, 'click', 1)
                    row['events'].append({'window': verb, 'xid': xid, 'clicked': '隐藏传送门'})
                absent(child, verb)
                forward(verb)
                require(mapped(child, verb) == xid, 'Explicit hide destroyed the native window')
                last(child, row, verb)

            # No tray and no Quit action for --daemon. Assert residency before dismantling the private display.
            resident, row, forward = launch('resident', 'daemon')
            wait_for('daemon single-instance lock', lambda: any((root / 'resident/XDG_DATA_HOME').rglob('desktop.lock')), 5)
            for verb in ('portal', 'todo'):
                forward(verb)
                xid = send(resident, row, verb, 'alt+F4')
                absent(resident, verb)
                forward(verb)
                require(mapped(resident, verb) == xid, 'Resident close lost the original native surface')
                send(resident, row, verb, 'alt+F4')
                absent(resident, verb)
            row['aliveBeforeDisplayTeardown'] = resident.poll() is None
            require(row['aliveBeforeDisplayTeardown'], 'Explicitly resident primary was lost')
            report['status'] = 'passed'
        row['exitAfterDisplayTeardownNotNormalClose'] = resident.wait(timeout=5)
    except Exception as error:
        report.update(status='failed', error=str(error))
        raise
    finally:
        save(out / 'result.json', report)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--app', type=Path, required=True)
    ap.add_argument('--artifacts', type=Path, required=True)
    ap.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = ap.parse_args()
    app = args.app.resolve(strict=True)
    out = args.artifacts.resolve()
    if args.worker:
        observe(app, out)
        return
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='lastwin-') as directory:
        root = Path(directory)
        env = dict(private_env(root), PATH='/usr/bin:/bin', LANG='C.UTF-8', QT_QPA_PLATFORM='xcb',
                   QT_QUICK_BACKEND='software', QT_SCALE_FACTOR='1', QT_QUICK_CONTROLS_STYLE='Fusion',
                   QT_ACCESSIBILITY='1', DBUS_SYSTEM_BUS_ADDRESS='unix:path=' + str(root / 'no-system-bus'))
        env.update({'OUTER_' + n: os.readlink('/proc/self/ns/' + n) for n in ('net', 'pid', 'mnt')})
        cmd = ['unshare', '--user', '--map-root-user', '--mount', '--propagation', 'private', '--net',
               '--pid', '--fork', '--mount-proc', '--kill-child=KILL', 'sh', '-ec',
               'mount -t tmpfs -o mode=1777 tmpfs /tmp/.X11-unix; ip link set lo up; exec dbus-run-session -- "$@"',
               'compact-close', sys.executable, '-B', str(Path(__file__).resolve()), '--worker',
               '--app', str(app), '--artifacts', str(out)]
        raise SystemExit(sp.run(cmd, env=env, cwd=root).returncode)


if __name__ == '__main__':
    os.umask(0o077)
    main()
