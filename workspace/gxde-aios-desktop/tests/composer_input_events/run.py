#!/usr/bin/env python3
"""Offline X11 Qt component proof, not a Host or physical-IME/device test.

Only compiles this QtTest entry point, then reuses the already-built candidate's
exact production linker inputs (including compiled QML/native registrations).
No application rebuild, CMake registration, production code injection, or network.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stage(name, argv, output, *, cwd=None, env=None, timeout=45, echo=True):
    save(output / (name + '-argv.json'), argv)
    result = sp.run(argv, cwd=cwd, env=env, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=timeout)
    (output / (name + '.log')).write_bytes(result.stdout)
    if echo:
        sys.stdout.buffer.write(result.stdout)
        sys.stdout.flush()
    save(output / (name + '-exit.json'), {'exit': result.returncode})
    return result


def inside(tests):
    source = Path('/tmp/product/gxde-aios-desktop/tests/composer_input_events')
    candidate = Path('/tmp/out/obj')
    work, output = Path('/tmp/check'), Path('/tmp/evidence')
    cpp = source / 'tst_composer_input_events.cpp'
    binary = work / 'tst_composer_input_events'
    flags = stage('qt-flags', ['pkg-config', '--cflags', 'Qt6Widgets', 'Qt6Quick', 'Qt6QuickControls2', 'Qt6Test'], output)
    if flags.returncode: return flags.returncode
    cflags = shlex.split(flags.stdout.decode())
    result = stage('moc', ['/usr/lib/qt6/libexec/moc', str(cpp), '-o', str(work / 'tst_composer_input_events.moc')]
                   + [flag for flag in cflags if flag.startswith(('-I', '-D'))], output)
    if result.returncode: return result.returncode
    object_file = work / 'input-events.o'
    result = stage('compile', ['/usr/bin/c++', '-std=c++17', '-O0', '-g0', '-fPIC', '-I' + str(work)]
                   + cflags + ['-c', str(cpp), '-o', str(object_file)], output)
    if result.returncode: return result.returncode
    # -t commands prints the existing build graph; it does not build any target.
    commands = stage('candidate-link-query', ['ninja', '-t', 'commands', 'gxde-aios-desktop'], output, cwd=candidate, echo=False)
    if commands.returncode: return commands.returncode
    matches = []
    for line in commands.stdout.decode().splitlines():
        argv = shlex.split(line)
        if '-o' in argv and argv[argv.index('-o') + 1] == 'gxde-aios-desktop': matches.append(argv)
    if len(matches) != 1:
        raise RuntimeError('Expected exactly one existing candidate executable link command')
    link = matches[0]
    if link[:2] == [':', '&&']: link = link[2:]
    if link[-2:] == ['&&', ':']: link = link[:-2]
    if any(token in ('&&', '||', ';') for token in link):
        raise RuntimeError('Candidate linker contains unsupported shell actions; refusing to execute them')
    mains = [arg for arg in link if arg.endswith('/app/main.cpp.o')]
    if len(mains) != 1:
        raise RuntimeError('Expected exactly one production app/main.cpp.o to replace')
    # Keep resource objects and all static libraries; replace ONLY the executable
    # entry point. Drop its dependency-file output to keep the candidate read-only.
    link = [arg for arg in link if arg not in mains and not arg.startswith('-Wl,--dependency-file=')]
    link.insert(1, str(object_file))
    link[link.index('-o') + 1] = str(binary)
    test_libs = stage('qt-test-libs', ['pkg-config', '--libs', 'Qt6Test'], output)
    if test_libs.returncode: return test_libs.returncode
    link += shlex.split(test_libs.stdout.decode())
    inputs = [candidate / arg for arg in link if arg.endswith('.a')]
    inputs += [candidate / 'gxde-aios-desktop', cpp, source / 'ComposerFixture.qml', source / 'run.py']
    save(output / 'provenance.json', {
        'boundary': 'Actual candidate-compiled ChatComposer/ChatDraft and native types; fixture session only, no Host/model.',
        'fixture_origin': 'tests/qml/tst_chat.qml:43-109 sessionFactory/noExtensions; original production ChatDraft retains/accepts the draft.',
        'input_delivery': 'QtTest QWindow key events; QKeyEvent auto-repeat pairs; QInputMethodEvent delivered to shipping chatInput.',
        'frame_capture': 'QScreen.grabWindow of the exposed private X11 window at DPR 1; actual candidate renderer pixels, plain fixture background.',
        'not_proven': ['Physical keyboard scan codes', 'IBus/Fcitx or OS IME candidate window', 'On-device Chinese IME behavior', 'Host admission/model response', 'OS desktop compositing', 'Reference absolute geometry', 'W9 signoff'],
        'candidate_inputs_read_only': True,
        'sha256': {str(path): digest(path) for path in inputs},
    })
    result = stage('link', link, output, cwd=candidate)
    if result.returncode: return result.returncode
    save(output / 'binary.json', {'path': str(binary), 'sha256': digest(binary)})
    with (output / 'xvfb.log').open('wb') as log:
        x11 = sp.Popen(['Xvfb', '-displayfd', '1', '-screen', '0', '1024x768x24', '-nolisten', 'tcp'],
                       stdout=sp.PIPE, stderr=log)
        try:
            display = x11.stdout.readline().decode().strip()
            if not display.isdecimal():
                raise RuntimeError('Private Xvfb did not return a display number; see xvfb.log')
            env = dict(os.environ, DISPLAY=':' + display, GXDE_COMPOSER_FIXTURE=str(source / 'ComposerFixture.qml'),
                       GXDE_COMPOSER_EVIDENCE=str(output))
            result = stage('qt-test', [str(binary), '-o', str(output / 'qt-results.xml') + ',xml', '-o', '-,txt']
                           + tests, output, cwd=work, env=env, timeout=30)
            return result.returncode
        finally:
            x11.terminate()
            try: x11.wait(timeout=3)
            except sp.TimeoutExpired:
                x11.kill()
                x11.wait()
            x11.stdout.close()


def main():
    os.umask(0o077)
    if len(sys.argv) > 1 and sys.argv[1] == '--inside': return inside(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('rootfs', 'sdk', 'candidate-obj', 'work', 'artifacts'):
        parser.add_argument('--' + key, required=True, type=Path)
    parser.add_argument('tests', nargs='*', help='Optional QtTest function or function:data-row selectors')
    args = parser.parse_args()
    candidate = args.candidate_obj.resolve(strict=True)
    for filename in ('build.ninja', 'gxde-aios-desktop'):
        if not (candidate / filename).is_file():
            parser.error('Build the candidate first: missing ' + str(candidate / filename))
    output = args.artifacts.resolve()
    output.mkdir(parents=True, exist_ok=False)
    args.work.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='input-events-', dir=args.work.resolve()))
    for part in ('home', 'config', 'state', 'cache', 'data', 'run'):
        (work / part).mkdir(mode=0o700)
    # Match the product build's /tmp/product, /tmp/sdk and /tmp/out/obj paths.
    # The source, SDK, rootfs, and candidate are all read-only; only our work and
    # evidence dirs are writable. --unshare-all also removes network connectivity.
    command = ['bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--cap-drop', 'ALL', '--clearenv',
               '--ro-bind', str(args.rootfs.resolve(strict=True)), '/', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/tmp', '--tmpfs', '/run', '--tmpfs', '/dev/shm',
               '--ro-bind', str(HERE.parents[2]), '/tmp/product',
               '--ro-bind', str(args.sdk.resolve(strict=True)), '/tmp/sdk',
               '--ro-bind', str(candidate), '/tmp/out/obj', '--bind', str(work), '/tmp/check',
               '--bind', str(output), '/tmp/evidence', '--chdir', '/tmp/check']
    env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'HOME': '/tmp/check/home', 'XDG_CONFIG_HOME': '/tmp/check/config', 'XDG_STATE_HOME': '/tmp/check/state',
           'XDG_CACHE_HOME': '/tmp/check/cache', 'XDG_DATA_HOME': '/tmp/check/data', 'XDG_RUNTIME_DIR': '/tmp/check/run',
           'DBUS_SYSTEM_BUS_ADDRESS': 'unix:path=/run/no-system-bus', 'QT_QPA_PLATFORM': 'xcb', 'QT_IM_MODULE': 'compose',
           'QT_QUICK_BACKEND': 'software', 'QML_IMPORT_PATH': '/tmp/sdk/lib/qt6/qml', 'LD_LIBRARY_PATH': '/tmp/sdk/lib',
           'QT_SCALE_FACTOR': '1', 'QT_FONT_DPI': '96',
           'QT_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
    for key, value in env.items(): command += ['--setenv', key, value]
    command += ['--', 'dbus-run-session', '--', '/usr/bin/python3', '-B',
                '/tmp/product/gxde-aios-desktop/tests/composer_input_events/run.py', '--inside'] + args.tests
    save(output / 'run-argv.json', command)
    result = sp.run(command)
    save(output / 'exit.json', {'exit': result.returncode, 'profile': str(work), 'candidate_obj': str(candidate),
                              'source': str(HERE.parents[1]), 'tests': args.tests})
    return result.returncode


if __name__ == '__main__':
    sys.exit(main())
