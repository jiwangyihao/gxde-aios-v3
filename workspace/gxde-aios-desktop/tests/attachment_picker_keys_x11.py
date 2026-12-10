"""F136: keyboard cancellation of the shipping chat attachment picker; private Linux/X11 only."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from attachments.desktop import _ACCESSIBLE, _Desktop, _private_environment, _run
from attachments.verify import boot_display, require, stop


OPENER = 'Add'  # C.UTF-8: English app catalog, default Qt widget captions.
FILE_ACTION = 'Add files'
PICKER = '添加文件（保留原始内容）'
SAMPLE = 'f136-keyboard-selection.txt'
PREVIEW = 'Preview draft attachment: '
FOCUSABLE, FOCUSED, SELECTED = (1 << n for n in (11, 12, 23))


def opener_ref(ui):
    """Keep the exported object reference, not just a label shared by two buttons."""
    access = ui.accessibility
    root = access._root(ui.main.pid)
    pending, seen, found = [root], set(), []
    while pending:
        bus, path = pending.pop()
        if (bus, path) in seen or path.endswith('/null'):
            continue
        seen.add((bus, path))
        require(len(seen) < 2500, 'Unexpected accessible tree size')
        if str(access._call(bus, path, 'org.freedesktop.DBus.Properties', 'Get', _ACCESSIBLE, 'Name')) == OPENER:
            if access._call(bus, path, _ACCESSIBLE, 'GetRoleName') == 'push button':
                found.append((bus, path))
        for cb, cp in access._call(bus, path, _ACCESSIBLE, 'GetChildren'):
            pending.append((str(cb) or bus, str(cp)))
    require(len(found) == 1, 'Missing or ambiguous composer Add button')
    return found[0]


def focused_button(ui, name):
    return next((n for n in ui.nodes() if n.name.replace('&', '') == name and n.enabled
                 and n.states & FOCUSED and 'Action' in n.interfaces), None)


def tab_to(ui, name, *, backwards=False):
    for count in range(49):
        if node := focused_button(ui, name):
            return count, node
        if count < 48:
            ui.key('shift+Tab' if backwards else 'Tab')
    raise AssertionError('Keyboard focus never reached ' + name)


def active_client(pid):
    result = sp.run(['xdotool', 'getactivewindow'], text=True, capture_output=True)
    if result.returncode or not result.stdout.strip().isdecimal():
        return None
    xid = int(result.stdout.strip())
    owner = sp.run(['xdotool', 'getwindowpid', str(xid)], text=True, capture_output=True)
    return xid if owner.returncode == 0 and owner.stdout.strip() == str(pid) else None


def chips(ui):
    return sorted(n.name for n in ui.nodes() if n.name.startswith(PREVIEW))


def exercise(app, root, output):
    require(Path.cwd() == root and Path(os.environ['HOME']).parent == root and not os.environ.get('DISPLAY'),
            'Private home and display required')
    ns = {name: os.readlink('/proc/self/ns/' + name) for name in ('user', 'mnt', 'pid', 'net')}
    require(all(os.environ['F136_OUTER_' + n] != v for n, v in ns.items()), 'Refusing inherited namespaces')
    require({r['ifname'] for r in json.loads(_run('ip', '-j', 'link', 'show'))} == {'lo'}, 'External network available')
    private_x = root / 'x11-unix'
    socket_dir = Path('/tmp/.X11-unix')
    if not private_x.exists():
        private_x.mkdir(); private_x.chmod(0o1777)
        sp.run(['mount', '--bind', private_x, socket_dir], check=True)
    # A sandbox launcher may have performed the bind before dropping mount privileges.
    require(private_x.is_dir() and not private_x.is_symlink() and socket_dir.samefile(private_x)
            and private_x.stat().st_uid == os.getuid() and not any(private_x.iterdir()),
            'X11 filesystem socket directory is not the empty, private witness mount')
    report = {'status': 'failed', 'phase': 'launch', 'namespaces': ns, 'keys': [], 'hostStarted': False}
    try:
        with ExitStack() as stack:
            boot_display(stack, root, isolated_socket_dir=True)
            _private_environment(root)
            ui = _Desktop(app, app, root, {}, {}, output)
            stack.callback(ui.accessibility.close)
            ui.env.update(USERPROFILE=str(ui.home), DSH_HOME=str(ui.home/'dsh'), DSH_AGENTS_HOME=str(ui.home/'agents'))
            sample = ui.home / SAMPLE
            sample.write_bytes(b'F136 private attachment; never submitted to a host.\n')
            report['sampleSha256'] = hashlib.sha256(sample.read_bytes()).hexdigest()
            ui.main = sp.Popen([ui.app, '--chat'], env=ui.env, cwd=root, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            stack.callback(stop, ui.main)
            def key(k):
                report['keys'].append(k)
                _run('xdotool', 'key', '--clearmodifiers', k)
            ui.key = key
            ui.find(OPENER, action=True)
            proc = Path('/proc') / str(ui.main.pid)
            require((proc/'exe').samefile(app) and all(os.readlink(proc/'ns'/n) == v for n,v in ns.items()), 'Wrong desktop process')
            main = ui.wait('active native workbench', lambda: active_client(ui.main.pid))
            require(_run('xdotool', 'getwindowname', main).startswith('Xiao Ai'), 'Wrong active workbench')
            report.update(desktopPid=ui.main.pid, mainXid=main, desktopSha256=hashlib.file_digest((proc/'exe').open('rb'), 'sha256').hexdigest())
            report['phase'] = 'keyboard opener'
            total, _ = tab_to(ui, OPENER, backwards=True)
            def opener_state():
                n = ui.find(OPENER, action=True)
                return {'object': list(opener_ref(ui)), 'name': n.name, 'role': 'push button', 'enabled': n.enabled,
                        'showing': n.visible, 'focusable': bool(n.states & FOCUSABLE), 'focused': bool(n.states & FOCUSED),
                        'action': 'Action' in n.interfaces}
            first = report['before'] = opener_state()
            require(first['focusable'] and first['focused'] and not chips(ui), 'Wrong initial focused control or draft')
            report['tabsToOpener'] = total
            def choose(action):
                report['phase'] = action + ': open native picker'
                key('space')
                def file_action():
                    return next((n for n in ui.accessibility.nodes(ui.main.pid, menu_item=FILE_ACTION)
                                 if n.visible and n.enabled), None)
                row = ui.wait('visible file action in the owning Qt process', file_action)
                require(active_client(ui.main.pid) == main, 'File action is not in the active workbench')
                if not row.states & FOCUSED:
                    key('Down')
                ui.wait('focused file menu item', lambda: (n := file_action()) and n.states & FOCUSED)
                key('Return')
                def modal():
                    xid = active_client(ui.main.pid)
                    if not xid or xid == main: return None
                    owner = _run('xprop', '-id', xid, 'WM_TRANSIENT_FOR')
                    parent = re.search(r'0x[0-9a-fA-F]+', owner)
                    return xid if parent and int(parent[0], 16) == main and _run('xdotool', 'getwindowname', xid).startswith(PICKER) else None
                dialog = ui.wait('owned modal QFileDialog', modal)
                report['phase'] = action + ': name synthetic file'
                key('ctrl+l')
                def editor():
                    return next((n for n in ui.nodes() if n.states & FOCUSED and n.enabled and 'EditableText' in n.interfaces), None)
                ui.wait('focused native filename field', editor)
                key('ctrl+a')
                sp.run(['xdotool', 'type', '--clearmodifiers', '--delay', '4', '--', SAMPLE], check=True)
                ui.wait('exact synthetic filename', lambda: (n := editor()) and Path(n.text).name == SAMPLE)
                count, target = tab_to(ui, action)
                require(active_client(ui.main.pid) == dialog, 'Wrong native input window for dialog action')
                require(any(n.enabled and n.name.replace('&', '') == 'Open' and 'Action' in n.interfaces for n in ui.nodes()),
                        'Synthetic file is not eligible for acceptance')
                require(any('EditableText' in n.interfaces and Path(n.text).name == SAMPLE for n in ui.nodes()), 'Selection lost before action')
                report[action] = {'dialogXid': dialog, 'transientFor': main, 'focusedButton': target.name, 'enabled': target.enabled,
                                  'focusable': bool(target.states & FOCUSABLE), 'focused': bool(target.states & FOCUSED),
                                  'tabs': count, 'eligibleFile': SAMPLE}
                key('Escape' if action == 'Cancel' else 'space')
                ui.wait('workbench active after ' + action, lambda: active_client(ui.main.pid) == main)
            choose('Cancel')
            report['phase'] = 'cancel and return focus'
            ui.wait('same opener automatically focused', lambda: focused_button(ui, OPENER))
            restored = report['afterCancel'] = opener_state()
            require(first == restored and int(_run('xdotool', 'getwindowfocus')) == main, 'Cancel did not restore the same button and native workbench')
            report['chipsAfterCancel'] = chips(ui)
            require(not report['chipsAfterCancel'], 'Cancel added an attachment to the draft')
            choose('Open')  # No extra Tab/focus repair before reopening from the restored button.
            ui.wait('exactly one accepted attachment', lambda: chips(ui) == [PREVIEW + SAMPLE])
            report['chipsAfterAccept'] = chips(ui)
            require(not ui.find('Send').enabled, 'Offline draft unexpectedly permits submission')
            key('alt+F4'); report['desktopExit'] = ui.main.wait(timeout=8)
            require(report['desktopExit'] == 0, 'Desktop did not exit normally')
            report.update(status='passed', phase='complete')
    finally:
        (output/'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('app', 'artifacts'): parser.add_argument('--' + arg, type=Path, required=True)
    parser.add_argument('--worker', type=Path)
    args = parser.parse_args(); os.umask(0o077)
    app = args.app.resolve(strict=True); out = args.artifacts.resolve()
    if args.worker:
        exercise(app, args.worker, out); return
    out.mkdir(parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix='run-', dir=out)); print(dest, flush=True)
    with tempfile.TemporaryDirectory(prefix='f136-', dir='/tmp') as temp:
        root = Path(temp)
        env = {'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'LC_ALL':'C.UTF-8', 'PYTHONDONTWRITEBYTECODE':'1',
               'QT_QPA_PLATFORM':'xcb', 'QT_QUICK_BACKEND':'software', 'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+temp+'/no-system'}
        for key in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            path=root/key; path.mkdir(mode=0o700); env[key]=str(path)
        for name in ('user','mnt','pid','net'): env['F136_OUTER_'+name]=os.readlink('/proc/self/ns/'+name)
        sp.run(['unshare','--user','--map-root-user','--mount','--propagation','private','--net','--pid','--fork',
                '--mount-proc','--kill-child=KILL','sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','picker',
                sys.executable,'-B',str(Path(__file__).resolve()),'--worker',root,'--app',app,'--artifacts',dest],
               cwd=root,env=env,check=True,timeout=90)


if __name__ == '__main__':
    main()
