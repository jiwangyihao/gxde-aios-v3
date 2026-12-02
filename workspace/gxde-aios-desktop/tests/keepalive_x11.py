#!/usr/bin/env python3
"""F056: shipping hook + shipping desktop, private nonroot UID/profile/X11.

No install or scheduler is run. The same packaged hook template is configured
only to the built executable's path. The preference driver calls the real Qt
service; this is not evidence of the menu UI or of actual k9/login scheduling.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time

from attachments.verify import boot_display, require


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def wait_for(predicate, description, seconds=6):
    end = time.monotonic() + seconds
    while True:
        value = predicate()
        if value:
            return value
        require(time.monotonic() < end, 'Timed out: ' + description)
        time.sleep(.04)


def identities(app):
    """Only this private PID namespace; never enumerate the host's processes."""
    found = {}
    binary = app.stat()
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            exe = (proc / 'exe').stat()
            if (exe.st_dev, exe.st_ino) != (binary.st_dev, binary.st_ino):
                continue
            status = (proc / 'status').read_text()
            uids = next(row.split()[1:] for row in status.splitlines() if row.startswith('Uid:'))
            require(all(int(uid) == os.getuid() for uid in uids), 'Desktop UID changed')
            require((proc / 'ns/pid').readlink() == Path('/proc/self/ns/pid').readlink()
                    and (proc / 'ns/net').readlink() == Path('/proc/self/ns/net').readlink(),
                    'Desktop escaped private namespaces')
            ticks = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
            found[int(proc.name)] = {'pid': int(proc.name), 'startTicks': ticks,
                                    'uid': int(uids[0]), 'exeDevice': exe.st_dev, 'exeInode': exe.st_ino,
                                    'argv': (proc / 'cmdline').read_bytes().decode().split('\0')[:-1]}
        except (FileNotFoundError, ProcessLookupError):
            continue
    return found


def worker(args, root, root_gate=False):
    uid = 0 if root_gate else 1000
    require(os.getuid() == os.geteuid() == uid, 'Unexpected UID in private worker')
    for namespace in ('pid', 'net'):
        require(os.readlink('/proc/self/ns/' + namespace) != os.environ['GXDE_KEEPALIVE_OUTER_' + namespace.upper()],
                'Refusing host ' + namespace + ' namespace')
    require(os.readlink('/proc/1/ns/pid') == os.readlink('/proc/self/ns/pid'), 'Expected a private proc mount')
    require(root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0,
            'Profile is not privately owned')
    require('DISPLAY' not in os.environ and 'WAYLAND_DISPLAY' not in os.environ
            and 'GXDE_DSH_LAUNCH_URL' not in os.environ, 'Inherited a desktop or DSH endpoint')
    # Detached hook children are adopted here, so their real wait statuses survive.
    require(ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0, 'Cannot become the private child subreaper')
    result = {'status': 'failed', 'scenario': 'F056-private-packaged-hook', 'stages': [], 'exits': [],
              'isolation': f'private UID {uid}, network/PID/mount namespaces, HOME/XDG, Xvfb and D-Bus',
              'executableSha256': hashlib.sha256(args.app.read_bytes()).hexdigest(),
              'hookSha256': hashlib.sha256(args.hook.read_bytes()).hexdigest(),
              'limitations': ['Actual gxde-k9 scheduler and desktop-login integration were not run.',
                              'Hook is invoked directly; only the configured executable path differs from packaging.',
                              'Preference writes use the real Qt service via a test driver, not physical menu input.',
                              'Private Linux/X11 only; no Wayland, macOS, Windows, DSH or LLM supervision claim.']}
    marker = root / 'config/GXDE/gxde-aios-desktop/keepalive/k9-disabled'
    poison = root / 'must-not-write-pid-files'
    poison.write_bytes(b'unrelated fixture\n')
    os.environ['PID_DIR'] = str(poison)
    owned = {}

    def preference(enabled):
        child = sp.run([str(args.preferences), 'enable' if enabled else 'disable'],
                       capture_output=True, text=True, timeout=4)
        receipt = json.loads(child.stdout)
        require(child.returncode == 0 and receipt['saved'] and receipt['enabled'] == enabled,
                'Production preference write failed: ' + child.stdout + child.stderr)
        require(marker.exists() != enabled, 'Durable marker disagrees with the Qt service')
        if not enabled:
            require(marker.stat().st_uid == os.getuid() and marker.stat().st_mode & 0o077 == 0
                    and marker.parent.stat().st_mode & 0o077 == 0, 'Opt-out is not private')
        return receipt

    def tick(stage, env=None, trace=False):
        command = ['bash', str(args.hook)]
        tracefile = root / ('exec-' + stage + '.log')
        if trace:
            command = ['strace', '-f', '-qq', '-e', 'trace=execve', '-o', str(tracefile), *command]
        child = sp.run(command, env=env, capture_output=True, text=True, timeout=3)
        require(child.returncode == 0, 'Packaged hook failed: ' + child.stderr)
        require(not child.stdout and not child.stderr, 'Hook leaked output into the k9 scheduler pipe')
        observation = {'stage': stage, 'hookExit': child.returncode, 'processes': list(identities(args.app).values())}
        if trace:
            executions = [row for row in tracefile.read_text().splitlines() if 'execve(' in row]
            require(len(executions) == 1 and '/bash"' in executions[0],
                    'An idle scheduler tick spawned another executable: ' + str(executions))
            observation['execveCountIncludingHookShell'] = len(executions)
        result['stages'].append(observation)
        require(poison.read_bytes() == b'unrelated fixture\n', 'Hook touched k9 PID_DIR')

    def primary():
        processes = identities(args.app)
        require(len(processes) <= 1, 'Duplicate desktop primary')
        if not processes:
            return None
        identity = next(iter(processes.values()))
        owned.setdefault(identity['pid'], identity)
        return identity

    def ready_primary():
        identity = primary()
        if identity is None:
            return None
        data = root / 'data/GXDE/gxde-aios-desktop'
        endpoint = root / 'tmp' / ('gxde-aios-' + hashlib.sha256(str(data).encode()).hexdigest()[:24])
        # Readiness is the existing shipping singleton's acknowledgement, not
        # a sleep or merely the presence of a PID before Qt loads the shell.
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(.2)
                client.connect(str(endpoint))
                client.sendall(b'daemon\n')
                if client.recv(3) != b'ok\n':
                    return None
        except (FileNotFoundError, ConnectionRefusedError, TimeoutError):
            return None
        return identity

    def stable(expected):
        require(primary() == expected, 'Primary process identity changed')
        children = Path('/proc') / str(expected['pid']) / 'task' / str(expected['pid']) / 'children'
        require(not children.read_text().strip(), 'Desktop unexpectedly started a supervised subprocess')

    def forward(intent, expected):
        child = sp.run([str(args.app), intent], stdout=sp.DEVNULL, stderr=sp.PIPE, timeout=5)
        require(child.returncode == 0, 'Manual launch did not forward to the existing singleton')
        stable(expected)
        result['stages'].append({'stage': 'manual-' + intent, 'exit': child.returncode, 'primary': expected})

    def finish(identity, sig=signal.SIGTERM, process=None):
        require(identities(args.app).get(identity['pid']) == identity, 'Refusing to signal a replaced PID')
        fd = os.pidfd_open(identity['pid'])
        try:
            signal.pidfd_send_signal(fd, sig)
        finally:
            os.close(fd)
        if process is not None:
            code = process.wait(timeout=5)
        else:
            def exited():
                waited = os.waitpid(identity['pid'], os.WNOHANG)
                return waited if waited[0] else None
            waited = wait_for(exited, 'adopted desktop exit', seconds=5)
            code = os.waitstatus_to_exitcode(waited[1])
        require(code == -int(sig), 'Unexpected original desktop exit status')
        owned.pop(identity['pid'], None)
        result['exits'].append({'identity': identity, 'signal': int(sig), 'originalExit': code})
        require(not identities(args.app), 'Desktop survived controlled teardown')

    try:
        if root_gate:
            # A sibling user namespace, not a nested uid_map write from a one-ID mapping.
            with ExitStack() as stack:
                boot_display(stack, root)
                require(not marker.exists(), 'Root admission control unexpectedly starts opted out')
                tick('root-hook-refused', trace=True)
                require(not primary(), 'A root scheduler started the desktop')
            result['status'] = 'passed'
            return
        offline = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        tick('no-graphical-session', env=offline)
        require(not identities(args.app), 'Hook launched without a graphical session')
        tick('stale-display', env=dict(os.environ, DISPLAY=':2147483647'))
        require(not identities(args.app), 'A stale DISPLAY launched the desktop')
        with ExitStack() as stack:
            boot_display(stack, root)
            preference(False)
            tick('disabled-before-first-launch', trace=True)
            require(not primary(), 'Disabled hook launched the desktop')
            admission = sp.run([str(args.app), '--daemon', '--k9'], capture_output=True, timeout=4)
            require(admission.returncode == 0 and not primary(),
                    'Shipping --k9 admission ignored durable opt-out')
            result['stages'].append({'stage': 'direct-disabled-admission', 'originalExit': admission.returncode})
            preference(True)
            tick('enabled-cold-launch')
            first = wait_for(ready_primary, 'shipping daemon admission')
            require(first['argv'][1:] == ['--daemon', '--k9'], 'Hook did not launch the shipping daemon intent')
            forward('--daemon', first)
            for index in range(3):
                tick('repeated-' + str(index), trace=True)
                stable(first)
            forward('--chat', first)
            preference(False)
            tick('disabled-while-running', trace=True)
            stable(first)  # Opt-out does not kill a manually usable desktop.
            finish(first)
            tick('disabled-after-exit', trace=True)
            require(not primary(), 'Opt-out did not survive process exit')

            # Manual launch is independent of k9 opt-out and must not erase it.
            with (root / 'manual.log').open('wb') as log:
                manual = sp.Popen([str(args.app), '--daemon'], stdout=log, stderr=log)
                identity = wait_for(ready_primary, 'manual launch while opted out')
                require(marker.is_file(), 'Manual launch cleared durable opt-out')
                forward('--daemon', identity)
                tick('manual-primary-disabled', trace=True)
                stable(identity)
                finish(identity, process=manual)
            preference(True)
            tick('reenabled-launch')
            second = wait_for(ready_primary, 're-enabled desktop')
            forward('--daemon', second)
            require(second != first, 'Re-enable reused an exited process identity')
            finish(second, signal.SIGKILL)
            tick('relaunch-after-crash')
            third = wait_for(ready_primary, 'crashed desktop relaunch')
            forward('--daemon', third)
            require(third != second, 'Crash did not produce a new desktop process')
            preference(False)
            finish(third)
            tick('final-durable-opt-out', trace=True)
            require(not primary(), 'Final opt-out relaunched a desktop')
        result['status'] = 'passed'
    except Exception as error:
        result['failure'] = str(error).replace(str(root), '<private>')
        raise
    finally:
        # Namespace teardown is the final guard; signal only recorded identities.
        for identity in list(owned.values()):
            if identities(args.app).get(identity['pid']) == identity:
                os.kill(identity['pid'], signal.SIGKILL)
        save(args.artifacts / ('root-admission.json' if root_gate else 'result.json'), result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('app', 'hook', 'preferences', 'artifacts'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    for name in ('app', 'hook', 'preferences'):
        setattr(args, name, getattr(args, name).resolve(strict=True))
    os.umask(0o077)
    mode = os.environ.get('GXDE_KEEPALIVE_MODE')
    if mode:
        root = Path(os.environ['GXDE_KEEPALIVE_ROOT']).resolve(strict=True)
        require(mode in ('worker', 'root-check'), 'Unknown isolated keepalive worker mode')
        worker(args, root, root_gate=mode == 'root-check')
        return
    for name in ('unshare', 'dbus-run-session', 'dbus-daemon', 'strace', 'Xvfb', 'openbox', 'xdpyinfo', 'xprop'):
        require(shutil.which(name, path='/usr/bin:/bin'), 'Missing isolated prerequisite: ' + name)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    args.artifacts = Path(tempfile.mkdtemp(prefix='run-', dir=args.artifacts.resolve()))
    with tempfile.TemporaryDirectory(prefix='gxde-keepalive-') as temporary:
        root = Path(temporary)
        env = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
               'QT_QPA_PLATFORM': 'xcb', 'QT_QUICK_BACKEND': 'software', 'QT_QUICK_CONTROLS_STYLE': 'Fusion',
               'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=' + str(root / 'no-system-bus'),
               'DSH_TELEMETRY_DISABLED': '1', 'OTEL_SDK_DISABLED': 'true', 'PYTHONDONTWRITEBYTECODE': '1',
               'GXDE_KEEPALIVE_MODE': 'worker', 'GXDE_KEEPALIVE_ROOT': temporary,
               'GXDE_KEEPALIVE_OUTER_PID': os.readlink('/proc/self/ns/pid'),
               'GXDE_KEEPALIVE_OUTER_NET': os.readlink('/proc/self/ns/net')}
        for key, directory in (('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
                               ('XDG_CACHE_HOME', 'cache'), ('XDG_STATE_HOME', 'state'), ('XDG_RUNTIME_DIR', 'runtime'),
                               ('XDG_CONFIG_DIRS', 'config-dirs'), ('XDG_DATA_DIRS', 'data-dirs'), ('TMPDIR', 'tmp'),
                               ('DSH_HOME', 'dsh'), ('DSH_AGENTS_HOME', 'agents')):
            (root / directory).mkdir(mode=0o700)
            env[key] = str(root / directory)
        codes = {}
        for label, mapping in [('root-check', ['--map-root-user']), ('worker', ['--map-user=1000', '--map-group=1000'])]:
            command = ['unshare', '--user', *mapping, '--mount', '--net', '--pid', '--fork', '--mount-proc',
                       '--kill-child=KILL', 'dbus-run-session', '--', sys.executable, '-B', str(Path(__file__).resolve())]
            for name in ('app', 'hook', 'preferences', 'artifacts'):
                command += ['--' + name, str(getattr(args, name))]
            with (args.artifacts / (label + '.log')).open('wb') as log:
                child = sp.run(command, env=dict(env, GXDE_KEEPALIVE_MODE=label), cwd=root, stdout=log, stderr=log, timeout=55)
            codes[label] = child.returncode
        save(args.artifacts / 'launcher.json', {'originalExits': codes, 'schedulerRun': False, 'installedAnything': False})
        require(not any(codes.values()), 'Private keepalive witness failed: ' + str(args.artifacts))
    print('PASS: real packaged hook and shipping desktop; actual k9 scheduler remains unverified:', args.artifacts)


if __name__ == '__main__':
    main()
