#!/usr/bin/env python3
"""Exercise the installed desktop on a new X server and bus, with one profile and two explicit roots."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import time

from attachments.desktop import _Accessibility
from attachments.verify import require, stop


def wait_for(probe, what):
    end = time.monotonic() + 12
    while time.monotonic() < end:
        value = probe()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError(what)


def cmd(*args):
    return sp.check_output([str(x) for x in args], text=True, timeout=5).strip()


def exercise(app, reader, work, readonly, portal_form=False):
    default = Path(os.environ['XDG_DATA_HOME']) / 'GXDE/gxde-aios-desktop'
    default_config = Path(os.environ['XDG_CONFIG_HOME']) / 'GXDE'
    a, b = work/'root A', work/'root B'
    rows = []
    with ExitStack() as stack:
        bus = sp.Popen(['dbus-daemon', '--session', '--nofork', '--nopidfile', '--address=unix:path='+str(work/'atspi'), '--print-address=1'], stdout=sp.PIPE, text=True)
        stack.callback(stop, bus)
        os.environ['AT_SPI_BUS_ADDRESS'] = bus.stdout.readline().strip()
        require(os.environ['AT_SPI_BUS_ADDRESS'].startswith('unix:path='+str(work/'atspi')), 'Not the private accessibility bus')
        cmd('xprop', '-root', '-f', 'AT_SPI_BUS', '8s', '-set', 'AT_SPI_BUS', os.environ['AT_SPI_BUS_ADDRESS'])
        wm = sp.Popen(['openbox', '--sm-disable'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, wm)
        wait_for(lambda: re.search(r'0x[1-9a-fA-F][0-9a-fA-F]*$', cmd('xprop', '-root', '_NET_SUPPORTING_WM_CHECK')), 'Private window manager did not start')
        access = _Accessibility()
        stack.callback(access.close)

        def run(args):
            return sp.run([app, *args], cwd=work, stdin=sp.DEVNULL, capture_output=True, timeout=8)

        titles = {'todo': ('待办 · GXDE AIOS', 'To-do · GXDE AIOS'), 'chat': ('小埃同学', 'Xiao Ai'),
                  'portal': ('传送门 · GXDE AIOS', 'Portal · GXDE AIOS')}

        def window_for(proc, intent):
            require(proc.poll() is None, f'Desktop {proc.pid} exited before showing its window: {proc.returncode}')
            found = sp.run(['xdotool', 'search', '--onlyvisible', '--all', '--pid', str(proc.pid), '--name', 'GXDE AIOS'], text=True, capture_output=True, timeout=3)
            for xid in found.stdout.split():
                title = cmd('xdotool', 'getwindowname', xid)
                if title.startswith(titles[intent]) and cmd('xdotool', 'getwindowpid', xid) == str(proc.pid):
                    return xid
            return None

        def primary(root, label, intent='todo', *, explicit=True):
            args = ['--'+intent] + (['--data-dir', root] if explicit else [])
            trace = work/(label+'.log')
            with trace.open('wb') as log:
                proc = sp.Popen([app, *args], cwd=work, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=log)
            stack.callback(stop, proc)
            xid = wait_for(lambda: window_for(proc, intent), 'No mapped '+intent+' window: '+label)
            require(os.path.samefile(f'/proc/{proc.pid}/exe', app), 'Window not from selected binary')
            require(int((root/'desktop.lock').read_bytes().splitlines()[0]) == proc.pid, 'Lock owner differs from child PID')
            endpoint = Path(os.environ['TMPDIR']) / ('gxde-aios-'+hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:24])
            require(stat.S_ISSOCK(endpoint.stat().st_mode), 'No socket for the selected root')
            lines = trace.read_bytes().splitlines()
            require(b'gxde.todo.launch: role.primary' in lines, 'No Primary marker from own child')
            require(not any(b'root.reject=' in line for line in lines), 'Primary reported a root refusal')
            if explicit:
                require(b'gxde.desktop.data: settings.in-root=1 desk.same-root=1' in lines, 'Primary reported a different settings or data root')
            rows.append(dict(step=label, intent=intent, role='Primary', pid=proc.pid, xid=xid, lockOwner=proc.pid, socket=endpoint.name, checkedExplicitRoots=explicit))
            return proc, xid

        def forward(proc, root, intent):
            require(not window_for(proc, intent), 'Requested window was already mapped')
            result = run(['--'+intent, '--data-dir', root])
            require(result.returncode == 0 and b'gxde.todo.launch: role.forwarded-ack' in result.stderr.splitlines(), 'No ACK for '+intent)
            require(b'root.reject=' not in result.stderr, 'Acknowledged forward reported a root refusal')
            xid = wait_for(lambda: window_for(proc, intent), 'Original process did not receive '+intent)
            require(int((root/'desktop.lock').read_bytes().splitlines()[0]) == proc.pid, 'Forward changed owners')
            rows.append(dict(step='same-root-forward', intent=intent, role='Forwarded-with-ACK', exit=result.returncode, receiver=proc.pid, xid=xid))
            return xid

        def portal_size(xid):
            fields = dict(line.split('=', 1) for line in cmd('xdotool', 'getwindowgeometry', '--shell', xid).splitlines())
            return int(fields['WIDTH']), int(fields['HEIGHT'])

        def save_portal(proc, xid, root, width, height):
            require(cmd('xdotool', 'getwindowpid', xid) == str(proc.pid), 'Not the owned Portal')
            ini = root/'GXDE/gxde-aios-desktop.ini'
            def read_placement():
                if not ini.is_file():
                    return {}
                result = sp.run([reader, ini], capture_output=True, timeout=3)
                return json.loads(result.stdout) if result.returncode == 0 else {}
            # A native mapped frame is the precondition, not an unsolicited preference write.
            wait_for(lambda: re.search(r'= [0-9]+, [0-9]+, [0-9]+, [0-9]+$', cmd('xprop', '-id', xid, '_NET_FRAME_EXTENTS')),
                     'Portal frame was not managed before the explicit native move')
            cmd('xdotool', 'windowactivate', '--sync', xid, 'windowmove', '--sync', xid, 40, 55,
                'windowsize', '--sync', xid, width, height)
            try:
                wait_for(lambda: read_placement().get('size') == [width, height], 'Saved Portal size did not match')
            except AssertionError as error:
                raise AssertionError(f'{error}; window={portal_size(xid)}, file={read_placement()}') from error
            require(portal_size(xid) == (width, height), 'Native size differs from saved QML setting')
            rows.append(dict(step='settings-write', pid=proc.pid, portalSize=[width,height], settingsFile=str(ini.relative_to(root))))

        def on_top(xid):
            return '_NET_WM_STATE_ABOVE' in cmd('xprop', '-id', xid, '_NET_WM_STATE')

        def control(proc, names, role=None):
            def match():
                hits = [n for n in access.nodes(proc.pid, role=role) if n.visible and n.enabled and n.name in names]
                return hits[0] if len(hits) == 1 else None
            try:
                return wait_for(match, 'No unique visible control: '+repr(names))
            except AssertionError as error:
                visible = [(n.name, n.rect) for n in access.nodes(proc.pid) if n.name and n.visible]
                raise AssertionError(f'{error}; own visible controls: {visible}') from error

        def click(node):
            x, y, w, h = node.rect
            cmd('xdotool', 'mousemove', x+w//2, y+h//2, 'click', '1')

        def close(proc, xid):
            require(cmd('xdotool', 'getwindowpid', xid) == str(proc.pid), 'Refusing to close another process')
            cmd('xdotool', 'windowactivate', '--sync', xid, 'key', '--clearmodifiers', 'alt+F4')

        def finish(proc, xid, root):
            close(proc, xid)
            rc = proc.wait(timeout=8)
            require(rc == 0 and not (root/'desktop.lock').exists(), 'Normal close did not release the lock')
            rows.append(dict(step='normal-close', pid=proc.pid, exit=rc))

        def pref(root):
            file = root/'desk/desk.json'
            return json.loads(file.read_bytes()).get('todoOnTop') if file.is_file() else None

        if portal_form:
            editor_names = {'待暂存文本', 'Text to stage'}
            sample = 'unsaved portal form'
            size = (691, 467)

            def open_form(proc, xid):
                require(window_for(proc, 'portal') == xid, 'Original Portal is no longer mapped')
                require('_NET_WM_WINDOW_TYPE_UTILITY' in cmd('xprop', '-id', xid, '_NET_WM_WINDOW_TYPE'),
                        'Manual Portal is not a utility window')
                click(control(proc, {'添加文本', 'Add text'}, role='push button'))
                return control(proc, editor_names)

            def cancel_form(proc, xid):
                click(control(proc, {'取消', 'Cancel'}, role='push button'))
                wait_for(lambda: not any(n.visible and n.name in editor_names for n in access.nodes(proc.pid)),
                         'Cancel left the editor visible')
                require(window_for(proc, 'portal') == xid, 'Cancel closed or replaced the parent Portal')
                rows.append(dict(step='form-cancelled', pid=proc.pid, mappedParent=xid))

            first, xid = primary(a, 'form-first', 'portal')
            require(open_form(first, xid).text == '', 'Fresh editor is not empty')
            cmd('xdotool', 'type', '--clearmodifiers', sample)
            wait_for(lambda: control(first, editor_names).text == sample, 'Keyboard input did not reach the editor')
            rows.append(dict(step='keyboard-input-read-back', pid=first.pid, xid=xid))
            cancel_form(first, xid)
            open_form(first, xid)  # A mapped but unresponsive parent would not reopen the form.
            cancel_form(first, xid)
            save_portal(first, xid, a, *size)
            finish(first, xid, a)

            cold, restored = primary(a, 'form-cold', 'portal')
            wait_for(lambda: portal_size(restored) == size, 'Cold Portal did not restore its saved size')
            require(open_form(cold, restored).text == '', 'Cancelled text survived in the cold editor')
            rows.append(dict(step='cold-form', pid=cold.pid, xid=restored, portalSize=list(size), editorEmpty=True))
            cancel_form(cold, restored)
            finish(cold, restored, a)
            return rows

        require(b'--data-dir' in run(['--help']).stdout, 'Public help omits the option')
        occupied = work/'private-root-refusal-canary'
        occupied.write_bytes(b'keep')
        invalid = [('relative', 'relative-dir', 'path-relative'), ('empty', '', 'path-empty'),
                   ('resource', ':/app/icon.svg', 'path-nonnative'), ('regular-file', str(occupied), 'mkpath')]
        if readonly:
            require(os.statvfs(readonly).f_flag & os.ST_RDONLY, 'Read-only case needs a genuinely read-only directory')
            invalid.append(('read-only', str(readonly), 'temp-open'))
        for label, arg, expected in invalid:
            result = run(['--todo', '--data-dir', arg])
            lines = result.stderr.splitlines()
            require(result.returncode == 2 and b'--data-dir' in result.stderr, 'Wrong root refusal: '+label)
            require([line for line in lines if line.startswith(b'gxde.desktop.data:')] ==
                    [b'gxde.desktop.data: root.reject='+expected.encode()], 'Wrong root stage: '+label)
            require([line for line in lines if line.startswith(b'gxde.todo.launch:')] ==
                    [b'gxde.todo.launch: role.failure'], 'Unexpected role: '+label)
            output = result.stdout + result.stderr
            require(not (arg and os.fsencode(arg) in output) and b'.gxde-write-' not in output,
                    'Refusal disclosed a supplied or temporary path: '+label)
            rows.append(dict(step=label, reason=expected, exit=result.returncode))
        require(not (work/'relative-dir').exists() and occupied.read_bytes() == b'keep', 'Invalid input changed disk')
        # A directory at the lock filename blocks only our fresh, otherwise usable root.
        blocked = work/'private-lock-canary'
        (blocked/'desktop.lock').mkdir(parents=True)
        result = run(['--daemon', '--data-dir', blocked])
        lines = result.stderr.splitlines()
        require(result.returncode == 1 and [line for line in lines if line.startswith(b'gxde.todo.launch:')] ==
                [b'gxde.todo.launch: role.failure'], 'Expected a post-selection instance failure')
        require(not any(line.startswith(b'gxde.desktop.data:') for line in lines) and
                os.fsencode(blocked) not in result.stderr + result.stdout, 'Lock failure misclassified or disclosed root')
        rows.append(dict(step='post-selection-lock', exit=result.returncode, rootReject=False))
        require(not default.exists() and not default_config.exists(), 'Failed launch touched the default profile')

        first, todo = primary(a, 'A')
        require(on_top(todo), 'New root A did not use the default on-top state')
        cmd('xdotool', 'windowactivate', '--sync', todo, 'windowmove', '--sync', todo, 160, 140)
        def settled(root, x, y):
            path = root/'desk/desk.json'
            geom = json.loads(path.read_bytes()).get('todoGeometry', {}) if path.is_file() else {}
            return (geom.get('x'), geom.get('y')) == (x, y)
        wait_for(lambda: settled(a, 160, 140), 'Todo position not committed before pointing')
        click(control(first, {'待办窗口操作', 'To-do window actions'}, role='push button'))
        # The popup may be native rather than exported on the root AT-SPI tree.
        # Select its first action with real keys; the disk and WM must both change.
        cmd('xdotool', 'key', '--clearmodifiers', 'Down', 'Return')
        wait_for(lambda: pref(a) is False and not on_top(todo), 'Actual A toggle not persisted and applied')
        alias = work/'alias-A'
        alias.symlink_to(a, target_is_directory=True)
        chat = forward(first, alias, 'chat')
        portal = forward(first, a, 'portal')
        save_portal(first, portal, a, 653, 439)
        close(first, portal)
        wait_for(lambda: not window_for(first, 'portal'), 'A Portal did not close')
        second, bchat = primary(b, 'B', 'chat')
        bt = forward(second, b, 'todo')
        bportal = forward(second, b, 'portal')
        save_portal(second, bportal, b, 707, 491)
        close(second, bportal)
        wait_for(lambda: not window_for(second, 'portal'), 'B Portal did not close')
        require(second.pid != first.pid and bt != todo and on_top(bt), 'B reused A or inherited its setting')
        cmd('xdotool', 'windowmove', '--sync', bt, 80, 110)
        wait_for(lambda: pref(b) is True, 'B did not save its own window state')
        close(first, chat)
        wait_for(lambda: not window_for(first, 'chat'), 'Chat did not close')
        finish(first, todo, a)
        reopened, restored = primary(a, 'A-cold', 'portal')
        wait_for(lambda: portal_size(restored) == (653,439), 'Cold Portal did not read back A settings')
        again = forward(reopened, a, 'todo')
        require(not on_top(again) and pref(a) is False and second.poll() is None and on_top(bt) and pref(b) is True, 'Cold open mixed roots or lost the saved preference')
        rows.append(dict(step='cold-read', pid=reopened.pid, portalSize=list(portal_size(restored)), todoOnTop=pref(a), siblingOnTop=pref(b)))
        close(reopened, restored)
        wait_for(lambda: not window_for(reopened, 'portal'), 'Cold Portal did not close')
        finish(reopened, again, a)
        close(second, bchat)
        wait_for(lambda: not window_for(second, 'chat'), 'B Chat did not close')
        finish(second, bt, b)
        require(not default.exists() and not default_config.exists(), 'Explicit launch wrote the default profile')
        legacy, dt = primary(default, 'unspecified', explicit=False)
        require(on_top(dt), 'Default launch inherited an explicit profile')
        finish(legacy, dt, default)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True)
    parser.add_argument('--reader', type=Path, required=True)
    parser.add_argument('--read-only-dir', type=Path)
    parser.add_argument('--portal-form', action='store_true', help='Exercise only the manual Portal form and same-root cold open')
    parser.add_argument('--private-worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = args.app.resolve(strict=True)
    reader = args.reader.resolve(strict=True)
    if args.private_worker:
        work = args.private_worker
        require(Path(os.environ['HOME']) == work/'profile/home' and os.environ['HOME'] == os.environ['M9_TEST_HOME'], 'Not the test profile')
        print(json.dumps(exercise(app, reader, work, args.read_only_dir, args.portal_form), ensure_ascii=False))
        return
    with tempfile.TemporaryDirectory(prefix='gxde-dir-') as path:
        work = Path(path).resolve()
        env = {k: os.environ[k] for k in ('PATH', 'LD_LIBRARY_PATH', 'QML_IMPORT_PATH', 'QT_PLUGIN_PATH') if k in os.environ}
        env.update(M9_LANE=str(work), QT_QPA_PLATFORM='xcb', QT_QUICK_BACKEND='software', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='1', LANG='zh_CN.UTF-8', LC_ALL='zh_CN.UTF-8', DBUS_SYSTEM_BUS_ADDRESS='unix:path='+str(work/'unused'), PYTHONDONTWRITEBYTECODE='1')
        env.update(QT_LOGGING_RULES='gxde.todo.launch.info=true;gxde.desktop.data.info=true', QT_MESSAGE_PATTERN='%{category}: %{message}')
        for key, leaf in [('HOME','home'), ('DSH_HOME','dsh'), ('DSH_AGENTS_HOME','agents'), ('XDG_DATA_HOME','data'), ('XDG_CONFIG_HOME','config'), ('XDG_STATE_HOME','state'), ('XDG_CACHE_HOME','cache'), ('XDG_RUNTIME_DIR','runtime'), ('TMPDIR','tmp')]:
            item = work/'profile'/leaf
            item.mkdir(parents=True, mode=0o700)
            env[key] = str(item)
        env['M9_TEST_HOME'] = env['HOME']
        extra = ['--read-only-dir', str(args.read_only_dir.resolve(strict=True))] if args.read_only_dir else []
        if args.portal_form:
            extra.append('--portal-form')
        sp.run(['xvfb-run', '-a', '-s', '-screen 0 1440x960x24 -nolisten tcp', 'dbus-run-session', '--', sys.executable, '-B', str(Path(__file__).resolve()), '--private-worker', str(work), '--app', str(app), '--reader', str(reader), *extra], env=env, cwd=work, timeout=110, check=True)


if __name__ == '__main__':
    main()
