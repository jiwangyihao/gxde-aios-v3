#!/usr/bin/env python3
"""Read the shipping About window and the actual installed bridge on a private X11 desktop."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from attachments.desktop import _Accessibility, _Desktop, _private_environment, _run
from attachments.verify import boot_display, line, require, stop


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def home_environment(home):
    home.mkdir(mode=0o700)
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    for key, child in {'DSH_HOME': 'dsh', 'DSH_AGENTS_HOME': 'agents', 'XDG_CONFIG_HOME': 'config',
                       'XDG_DATA_HOME': 'data', 'XDG_STATE_HOME': 'state', 'XDG_CACHE_HOME': 'cache',
                       'XDG_RUNTIME_DIR': 'runtime', 'XDG_CONFIG_DIRS': 'config-dirs', 'TMPDIR': 'tmp'}.items():
        directory = home / child
        directory.mkdir(mode=0o700)
        env[key] = str(directory)
    return env


def process_receipt(child, executable):
    proc = Path('/proc') / str(child.pid)
    image = proc / 'exe'
    require(image.resolve(strict=True) == executable, 'Wrong executable serving this case')
    require(all(os.readlink(proc / 'ns' / n) == os.readlink('/proc/self/ns/' + n) for n in ('net', 'pid', 'mnt')),
            'Process left the isolated session')
    return {'pid': child.pid, 'executable': image.resolve().name, 'exeSha256': digest(image)}


class AboutWindow(_Desktop):
    def __init__(self, app, launch, env, artifacts, stack, size=(1500, 938)):
        self.accessibility = _Accessibility()
        stack.callback(self.accessibility.close)
        self.evidence = {'windows': []}
        self.artifacts = artifacts
        self.drag_source = None
        if launch:
            env = dict(env, GXDE_DSH_LAUNCH_URL=launch)
        self.main = sp.Popen([app, '--chat'], cwd=env['HOME'], env=env,
                             stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        stack.callback(stop, self.main)
        if size is None:
            # Let the work area constrain the shipping window. A synchronous resize to its
            # current size on a small display need not produce a ConfigureNotify event.
            def owned_window():
                found = sp.run(['xdotool', 'search', '--onlyvisible', '--all', '--pid', str(self.main.pid),
                                '--name', '^GXDE AIOS · Desktop workspace$'], capture_output=True, text=True)
                ids = found.stdout.split()
                return ids[0] if len(ids) == 1 else None
            xid = self.wait('owned Chat window', owned_window)
            _run('xdotool', 'windowactivate', xid)
            self.evidence['windows'].append({'pid': self.main.pid, 'xid': xid})
        else:
            self.window(self.main.pid, 'GXDE AIOS · Desktop workspace', 12, 18, *size)

    def open_about(self):
        self.find('Desktop menu', action=True)
        _run('xdotool', 'mousemove', 1, 1)
        for _ in range(48):
            if any(n.name == 'Desktop menu' and n.states & (1 << 12) for n in self.nodes()):
                break
            self.key('Tab')
        else:
            raise AssertionError('Tab did not reach the desktop menu')
        self.key('Down')
        for _ in range(16):
            items = self.accessibility.nodes(self.main.pid, menu_item='About')
            if any(n.states & ((1 << 12) | (1 << 23)) for n in items):
                self.key('Return')
                return
            self.key('Down')
        raise AssertionError('Arrow keys did not select About in the desktop menu')

    def labels(self, wanted):
        def visible():
            fields = {n.name: n for n in self.nodes() if n.name in wanted.values()}
            if any(text not in fields for text in wanted.values()):
                return None
            return {key: {'read': fields[text].name, 'rect': list(fields[text].rect)} for key, text in wanted.items()}
        return self.wait('About dialog labels: ' + ', '.join(wanted), visible)


def exercise(args, root, locale, mode, result):
    # localedef writes a test-owned locale directory, never the user's locale archive.
    spec = locale + '.UTF-8'
    localedir = root / 'locales'
    sp.run(['localedef', '--no-archive', '-i', locale, '-f', 'UTF-8', str(localedir / spec)], check=True)
    host_home = root / ('host-' + mode)
    host_env = home_environment(host_home)
    env = dict(home_environment(root / ('desktop-' + mode)), LOCPATH=str(localedir), LANG=spec, LC_ALL=spec)
    # Load the private definition in a fresh libc process; checking an environment string alone is not evidence.
    probe = "import locale; print(locale.setlocale(locale.LC_ALL, '')); print(locale.nl_langinfo(locale.CODESET))"
    active = sp.check_output([sys.executable, '-I', '-B', '-c', probe], env=env, text=True).splitlines()
    require(active == [spec, 'UTF-8'], 'Private locale unavailable')
    case = {'locale': spec, 'libcLocale': active[0], 'codeset': active[1], 'profile': mode, 'expectedRelease': args.release,
            'localeSources': ['gxde_desktop_en_GB.ts: AboutDialog/许可证'] if locale == 'en_GB' else [],
            'languageFallback': 'gxde_desktop_en.ts (no regional entry for About title, app release or Close)'}
    result['cases'].append(case)
    with ExitStack() as stack:
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb', buffering=0) as pipe:
            try:
                host = sp.Popen([args.node, HERE / 'about_host.mjs', args.cli, args.bridge, mode, str(writer)],
                                stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL, pass_fds=(writer,),
                                cwd=host_home, env=host_env)
                stack.callback(stop, host)
            finally:
                os.close(writer)
            hello = json.loads(line(pipe.fileno(), 20))
        require(urlsplit(hello['launch']).hostname == '127.0.0.1', 'Not a private loopback launch')
        wire = case['independentWire'] = hello['wire']
        case['host'] = process_receipt(host, args.node)
        available = mode == 'loaded'
        require(wire['bridgeServicePresent'] == available, 'Actual bridge service state mismatch')
        if available:
            require(wire['status'] == 200 and wire['protocol'] == 1 and wire['bridge'] == result['bridgePackage']['version'],
                    'Real bridge response differs from installed bridge package')
        else:
            require(wire['bridge'] is None and wire['protocol'] is None, 'Unloaded bridge reported a release')
        case['cliRelease'] = sp.check_output([args.app, '--version'], env=env, cwd=env['HOME'],
                                             stderr=sp.DEVNULL, text=True, timeout=8).strip()
        require(case['cliRelease'].split()[-1] == args.release, 'Application release differs from CMake PROJECT_VERSION')
        ui = AboutWindow(args.app, hello.pop('launch'), env, args.artifacts, stack)
        case['desktop'] = process_receipt(ui.main, args.app)
        pid = Path('/proc') / str(ui.main.pid)
        require((pid / 'cmdline').read_bytes().split(b'\0')[:-1] == [os.fsencode(args.app), b'--chat'], 'Wrong desktop arguments')
        actual_env = (pid / 'environ').read_bytes().split(b'\0')
        for key in ('LC_ALL', 'LANG', 'LOCPATH', 'HOME', 'DSH_HOME'):
            require(os.fsencode(key+'='+env[key]) in actual_env, 'Wrong private desktop environment: '+key)
        case['desktopLocale'] = spec
        case['mainWindow'] = ui.evidence['windows'][0]
        case['phase'] = 'connected-toolbar'
        case['connectionRead'] = ui.find('DSH connected', action=True).name
        def completed_reads():
            trace = host_home / 'reads.jsonl'
            rows = [json.loads(l) for l in trace.read_bytes().splitlines(keepends=True) if l.endswith(b'\n')] if trace.is_file() else []
            return rows if {r['client'] for r in rows} == {'probe', 'desktop'} else None
        reads = ui.wait('separate finished desktop and probe bridge requests', completed_reads)
        for row in reads:
            require(row['authenticatedCookie'] and row['status'] == wire['status'] and row['protocol'] == '1',
                    'Bridge request was not authenticated or did not reach the observed handler')
            if row['client'] == 'desktop':
                require(row['app'] == args.release and row['locale'].replace('-', '_') == locale,
                        'Desktop did not send the process locale and application release')
        case['finishedReads'] = reads
        case['phase'] = 'about-dialog'
        ui.open_about()
        case['entryRead'] = 'About'
        wanted = {'title': 'About GXDE AIOS', 'app': 'Application release: '+args.release,
                  'bridge': 'Extension bridge release: '+wire['bridge'] if available else 'Extension bridge release: Unknown (no release received)',
                  'dsh': 'DSH runtime: Unknown (connected; ready metadata does not report a release)',
                  'license': 'Licence' if locale == 'en_GB' else 'License', 'close': 'Close'}
        case['expected'] = wanted
        case['windowRead'] = ui.labels(wanted)
        shot = locale + '-' + mode
        ui.screenshot(shot)
        case['screenshot'] = {'name': shot+'.png', 'sha256': digest(args.artifacts / (shot+'.png'))}
        ui.click(wanted['close'])
        ui.absent(wanted['app'])
        ui.key('alt+F4')
        case['desktopExit'] = ui.main.wait(timeout=10)
        host.stdin.close()
        case['hostExit'] = host.wait(timeout=10)
        require(case['desktopExit'] == case['hostExit'] == 0, 'A real process did not exit normally')
        case['phase'] = 'complete'


def observe(args):
    root = args.worker
    require(Path.cwd() == root and root.stat().st_mode & 0o077 == 0 and Path(os.environ['HOME']).parent == root,
            'Not a disposable home')
    require(all(os.readlink('/proc/self/ns/'+n) != os.environ['ABOUT_PARENT_'+n.upper()] for n in ('net','pid','mnt'))
            and not any(k in os.environ for k in ('DISPLAY','WAYLAND_DISPLAY','GXDE_DSH_LAUNCH_URL')),
            'Refusing a personal display, host or network namespace')
    require({v['ifname'] for v in json.loads(sp.check_output(['ip','-j','link']))} == {'lo'}, 'Expected loopback only')
    pkg = json.loads(args.bridge.read_bytes())
    require(pkg['name'] == 'dsh-go-bridge' and pkg['version'].strip(), 'No installed bridge package release')
    result = {'feature': 'F057', 'status': 'failed', 'binarySha256': digest(args.app), 'releaseSource': 'CMake PROJECT_VERSION',
              'bridgePackage': {'name': pkg['name'], 'version': pkg['version'], 'manifestSha256': digest(args.bridge),
                                'entrySha256': digest(args.bridge.parent / pkg['main'])}, 'cases': []}
    try:
        (root / 'locales').mkdir(mode=0o700)
        with ExitStack() as stack:
            boot_display(stack, root)
            result['privateXvfbPid'] = _private_environment(root)
            for locale, mode in [('en_GB', 'loaded'), ('fr_CA', 'absent')]:
                exercise(args, root, locale, mode, result)
        result['status'] = 'passed'
    finally:
        (args.artifacts / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('app','node','cli','bridge','artifacts'):
        p.add_argument('--'+arg, type=Path, required=True)
    p.add_argument('--release', required=True)
    p.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = p.parse_args()
    os.umask(0o077)
    if args.worker:
        observe(args)
        return
    for key in ('app','node','cli','bridge'):
        setattr(args, key, getattr(args,key).resolve(strict=True))
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts.resolve()))
    # QLocalServer and D-Bus need short AF_UNIX paths even when CTest's TMPDIR is deeply nested.
    with tempfile.TemporaryDirectory(prefix='gxde-about-', dir='/tmp') as tmp:
        root = Path(tmp)
        env = {'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'LC_ALL':'C.UTF-8', 'QT_QPA_PLATFORM':'xcb',
               'QT_QUICK_BACKEND':'software', 'QT_QUICK_CONTROLS_STYLE':'Fusion', 'QT_ACCESSIBILITY':'1',
               'GTK_USE_PORTAL':'0', 'DSH_TELEMETRY_DISABLED':'1', 'OTEL_SDK_DISABLED':'true',
               'DBUS_SYSTEM_BUS_ADDRESS':'unix:path='+tmp+'/no-system-bus',
               **{'ABOUT_PARENT_'+n.upper():os.readlink('/proc/self/ns/'+n) for n in ('net','pid','mnt')}}
        for key in ('HOME','XDG_CONFIG_HOME','XDG_DATA_HOME','XDG_STATE_HOME','XDG_CACHE_HOME','XDG_RUNTIME_DIR','TMPDIR'):
            path = root / key; path.mkdir(mode=0o700); env[key] = str(path)
        argv = [sys.executable, '-B', str(Path(__file__).resolve()), '--worker', tmp]
        for key in ('release','app','node','cli','bridge','artifacts'):
            argv.extend(['--'+key, str(getattr(args, key))])
        sp.run(['unshare','--user','--map-root-user','--mount','--net','--pid','--fork','--mount-proc','--kill-child=KILL',
                'sh','-ec','ip link set lo up; exec dbus-run-session -- "$@"','about-window',*argv],
               env=env, cwd=root, check=True, timeout=110)
    print('PASS: isolated native About window and actual bridge receipts:', args.artifacts, flush=True)


if __name__ == '__main__':
    main()
