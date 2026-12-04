#!/usr/bin/env python3
"""Stage a relocatable Windows x64 Qt desktop directory from this CMake checkout.

Configure gxde-aios-desktop against a Windows Qt 6.10+ shared SDK, ICU and
qrencode first. Use a Release or multi-config build. From the build environment:

  python -B deploy.py --build "C:/build/desktop" --qt "C:/Qt/6.10.2/mingw_64" --runtime-dir "C:/deps/bin" --out "C:/stage/GXDE Desktop"
  python -B verify.py "D:/Moved Release/GXDE Desktop"

--out must not exist. --runtime-dir may repeat; use only reviewed app-local
redistributables matching the toolchain. The matching SDK's own bin directory
is already included. Do not pass the system directory or a development PATH.
This command does not install a DSH host, publish a package, or launch the app.
"""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from pe import is_system_dll, read_imports
from verify import verify

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]
ENTRY = 'gxde-aios-desktop.exe'


def cmake_inputs(build, qt):
    cache = {}
    for line in (build / 'CMakeCache.txt').read_text(encoding='utf-8').splitlines():
        match = re.fullmatch(r'([\w-]+):[A-Z_]+=(.*)', line)
        if match:
            cache[match[1]] = match[2]
    if Path(cache.get('CMAKE_HOME_DIRECTORY', '')).resolve() != SOURCE:
        raise ValueError('--build must be configured from this desktop source directory')
    if Path(cache.get('Qt6_DIR', '')).resolve() != (qt / 'lib/cmake/Qt6').resolve():
        raise ValueError('--qt must match Qt6_DIR in the desktop CMake cache')
    configs = cache.get('CMAKE_CONFIGURATION_TYPES') or cache.get('CMAKE_BUILD_TYPE', '')
    if 'release' not in configs.lower().split(';'):
        raise ValueError('the CMake configuration must include Release')
    # CMake --install --prefix cannot relocate an absolute RUNTIME destination.
    bindir = PureWindowsPath(cache.get('CMAKE_INSTALL_BINDIR', 'bin'))
    if bindir.drive or bindir.root or '..' in bindir.parts:
        raise ValueError('CMAKE_INSTALL_BINDIR must be relative to the staging prefix')
    return Path(*bindir.parts)


def run(argv, **kw):
    print('+ ' + subprocess.list2cmdline([str(a) for a in argv]), file=sys.stderr, flush=True)
    kw.setdefault('stdout', sys.stderr)  # Keep stdout reserved for the final JSON result.
    return subprocess.run(argv, check=True, **kw)


def target_path(path):
    absolute = str(path.resolve())
    return absolute if os.name == 'nt' else 'Z:' + absolute.replace('/', '\\')


def qt_env(qt):
    # Do not let developer Qt/QML overrides select another kit's tools/plugins.
    env = {k: v for k, v in os.environ.items()
           if not (k.upper().startswith(('QT_', 'QML_', 'QML2_')) or k.upper() == 'QTDIR')}
    if os.name == 'nt':
        system = Path(os.environ['SystemRoot'])  # os.environ is case-insensitive on Windows.
        env['PATH'] = os.pathsep.join(map(str, (qt / 'bin', system / 'System32', system)))
    return env


def qt_tool(bin_dir, runner, name, args, env, capture=False):
    executable = bin_dir / (name + '.exe')
    if not executable.is_file():
        raise ValueError(f'missing target Qt SDK tool: {executable}')
    argv = ([runner] if runner else []) + [executable, *args]
    return run(argv, env=env, stdout=subprocess.PIPE if capture else sys.stderr, text=True)


def deploy_qt(stage, qt, runner):
    bindir = qt / 'bin'
    env = qt_env(qt)
    version = qt_tool(bindir, runner, 'qtpaths', ['--query', 'QT_VERSION'], env, True).stdout.strip()
    tool_version = qt_tool(bindir, runner, 'windeployqt', ['--version'], env, True).stdout.strip()
    if not re.fullmatch(r'6\.\d+\.\d+', version) or tuple(map(int, version.split('.'))) < (6, 10, 0) or version not in tool_version.split():
        raise ValueError(f'expected matching Qt 6.10+ tools; qtpaths={version!r}, windeployqt={tool_version!r}')
    # An SVG resource is not a PE import. Include both consumers as inputs so
    # windeployqt resolves QtSvg and emits the two dynamically loaded plugins.
    svg = [qt / 'plugins/imageformats/qsvg.dll', qt / 'plugins/iconengines/qsvgicon.dll']
    for path in svg:
        if not path.is_file():
            raise ValueError(f'missing Qt SVG plugin in the selected SDK: {path}')
    args = ['--release', '--qtpaths', target_path(bindir / 'qtpaths.exe'),
            '--dir', target_path(stage), '--plugindir', target_path(stage / 'plugins'),
            '--qml-deploy-dir', target_path(stage / 'qml'), '--translationdir', target_path(stage / 'translations'),
            '--qmldir', target_path(SOURCE / 'qml'), '--include-plugins', 'qwindows,qsvg,qsvgicon',
            '--no-compiler-runtime', '--no-system-d3d-compiler', '--no-system-dxc-compiler',
            target_path(stage / ENTRY), *(target_path(p) for p in svg)]
    qt_tool(bindir, runner, 'windeployqt', args, env)
    return version


def complete_imports(stage, runtime_dirs):
    # windeployqt handles Qt; it does not deploy the application's ICU/qrencode
    # or all toolchains' app-local runtimes. Copy only imports from explicit bins.
    catalog = {}
    for directory in runtime_dirs:
        for f in directory.iterdir():
            if f.suffix.casefold() == '.dll' and f.is_file():
                catalog.setdefault(f.name.casefold(), f)
    top = {f.name.casefold() for f in stage.iterdir() if f.is_file()}
    pending = [f for f in stage.rglob('*') if f.suffix.casefold() in ('.dll', '.exe')]
    copied = []
    while pending:
        image = pending.pop()
        for name in sorted(read_imports(image)):
            if name in top or is_system_dll(name):
                continue
            source = catalog.get(name)
            if source is None or name.startswith('qt6'):
                raise ValueError(f'{image.name}: missing {name}; check the selected Qt kit and explicit runtime directories')
            dest = stage / source.name
            shutil.copyfile(source, dest)
            top.add(name)
            copied.append(dest.name)
            pending.append(dest)
    return sorted(copied)


def stage_release(build, qt, output, runtime_dirs, runner):
    build, qt = build.resolve(strict=True), qt.resolve(strict=True)
    bindir = cmake_inputs(build, qt)
    if (os.name != 'nt') != (runner is not None):
        raise ValueError('use native Windows, or explicitly supply --tool-runner for a Windows cross build')
    if runner:
        runner = runner.resolve(strict=True)
    roots = [qt / 'bin', *(directory.resolve(strict=True) for directory in runtime_dirs)]
    if any(not directory.is_dir() for directory in roots):
        raise ValueError('every runtime input must be a directory')
    output = output.absolute()
    if os.path.lexists(output):
        raise ValueError(f'output already exists; choose a new directory: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    run(['cmake', '--build', build, '--config', 'Release', '--target', 'gxde-aios-desktop'])
    with tempfile.TemporaryDirectory(prefix='gxde-win-', dir=output.parent) as temp:
        install, stage = Path(temp) / 'install', Path(temp) / 'Release'
        run(['cmake', '--install', build, '--config', 'Release', '--component', 'Desktop', '--prefix', install])
        exe = install / bindir / ENTRY
        if not exe.is_file():
            raise ValueError(f'CMake Desktop component did not install {ENTRY}')
        stage.mkdir()
        shutil.copyfile(exe, stage / ENTRY)
        version = deploy_qt(stage, qt, runner)
        extra = complete_imports(stage, roots)
        shutil.copyfile(HERE / 'qt.conf', stage / 'qt.conf')
        result = verify(stage)
        if os.path.lexists(output):
            raise ValueError(f'output appeared during staging: {output}')
        stage.rename(output)
    return {**result, 'directory': str(output), 'qtVersion': version, 'additionalImports': extra,
            'deploymentTool': 'windeployqt', 'toolExecution': 'native Windows' if runner is None else 'cross-host runner'}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('build', 'qt', 'out'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--runtime-dir', type=Path, action='append', default=[], help='reviewed app-local DLL directory; repeat if needed')
    parser.add_argument('--tool-runner', type=Path, help='cross-host only: isolated Windows CLI runner, Z: maps host absolute paths; never used to launch the desktop')
    args = parser.parse_args()
    try:
        result = stage_release(args.build, args.qt, args.out, args.runtime_dir, args.tool_runner)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Windows staging: {error}\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
