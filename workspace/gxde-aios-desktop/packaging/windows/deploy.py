#!/usr/bin/env python3
"""Stage a relocatable native Windows x64/arm64 Qt + genuine GXTK7 directory.

Configure gxde-aios-desktop against a Windows Qt 6.10+ shared SDK, ICU and
qrencode first. Use a Release or multi-config build. From the build environment:

  python -B deploy.py --arch x64 --source "C:/src/desktop" --build "C:/build/desktop" --qt "C:/Qt/6.10.2/mingw_64" --gxtk7-prefix "C:/sdk/gxtk7" --runtime-dir "C:/deps/bin" --out "C:/stage/GXDE Desktop"
  python -B verify.py --arch x64 "D:/Moved Release/GXDE Desktop"

--out must not exist. --runtime-dir may repeat; use only reviewed app-local
redistributables matching the toolchain. The matching SDK's own bin directory
is already included. Do not pass the system directory or a development PATH.
This command does not install a DSH host, publish a package, or launch the app.
"""
import argparse
import hashlib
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
from evidence import PRESET_NOTICES, qt_translation_outputs, qt_qml_dependencies, write_receipt
from gxtk7 import URI, file_info, local_file, stage_gxtk7, stage_path

HERE = Path(__file__).resolve().parent
ENTRY = 'gxde-aios-desktop.exe'


def cmake_inputs(build, qt, gxtk7, source, *, executable=None):
    """Return the install directory and identity of the exact cache bytes validated."""
    snapshot = local_file(build, 'CMakeCache.txt').read_bytes()
    cache = {}
    for line in snapshot.decode('utf-8').splitlines():
        match = re.fullmatch(r'([\w-]+):[A-Z_]+=(.*)', line)
        if match:
            cache[match[1]] = match[2]
    for key, expected, option in (
        ('CMAKE_HOME_DIRECTORY', source, '--source'),
        ('CMAKE_CACHEFILE_DIR', build, '--build'),
        ('Qt6_DIR', qt / 'lib/cmake/Qt6', '--qt'),
        ('GXDE_GXTK7_QML_ROOT', gxtk7 / 'qml', '--gxtk7-prefix/qml'),
        ('GxdeBerneseQt6_DIR', gxtk7 / 'lib/cmake/GxdeBerneseQt6', '--gxtk7-prefix'),
    ):
        if not cache.get(key) or Path(cache[key]).resolve() != expected.resolve():
            raise ValueError(f'{option} must match {key} in the desktop CMake cache')
    configs = cache.get('CMAKE_CONFIGURATION_TYPES') or cache.get('CMAKE_BUILD_TYPE', '')
    if 'release' not in configs.lower().split(';'):
        raise ValueError('the CMake configuration must include Release')
    # CMake --install --prefix cannot relocate an absolute RUNTIME destination.
    bindir = PureWindowsPath(cache.get('CMAKE_INSTALL_BINDIR', 'bin'))
    if bindir.drive or bindir.root or '..' in bindir.parts:
        raise ValueError('CMAKE_INSTALL_BINDIR must be relative to the staging prefix')
    if executable is not None:
        # This top-level target has no per-target output override. Honor CMake's
        # configured Release output, not an arbitrary EXE with the same basename.
        output = cache.get('CMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE')
        if not output:
            output = cache.get('CMAKE_RUNTIME_OUTPUT_DIRECTORY') or '.'
            if cache.get('CMAKE_CONFIGURATION_TYPES'):
                output = str(Path(output) / 'Release')
        if '$<' in output:
            raise ValueError('prebuilt deployment requires a concrete Release runtime output directory')
        expected = (build / output / ENTRY).absolute()
        if not expected.is_relative_to(build) or executable.absolute() != expected:
            raise ValueError(f'--executable must be the selected build Release output: {expected}')
        local_file(build, expected.relative_to(build).as_posix())
    return Path(*bindir.parts), {'bytes': len(snapshot), 'sha256': hashlib.sha256(snapshot).hexdigest()}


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
    else:
        # Keep Wine's child-tool lookup on this kit as well; no global PATH or
        # prefix configuration is changed by the deployment command.
        env['PATH'] = os.defpath  # Host runner bootstrap only, never a developer PATH.
        env['WINEPATH'] = target_path(qt / 'bin')
    return env


def qt_tool(bin_dir, runner, name, args, env, capture=False):
    executable = bin_dir / (name + '.exe')
    if not executable.is_file():
        raise ValueError(f'missing target Qt SDK tool: {executable}')
    argv = ([runner] if runner else []) + [executable, *args]
    return run(argv, env=env, stdout=subprocess.PIPE if capture else sys.stderr, text=True, encoding='utf-8')


def deploy_qt(stage, qt, runner, gxtk7, prefix, source):
    bindir = qt / 'bin'
    env = qt_env(qt)
    version = qt_tool(bindir, runner, 'qtpaths', ['--query', 'QT_VERSION'], env, True).stdout.strip()
    tool_version = qt_tool(bindir, runner, 'windeployqt', ['--version'], env, True).stdout.strip()
    if not re.fullmatch(r'6\.\d+\.\d+', version) or tuple(map(int, version.split('.'))) < (6, 10, 0) or version not in tool_version.split():
        raise ValueError(f'expected matching Qt 6.10+ tools; qtpaths={version!r}, windeployqt={tool_version!r}')
    if version != gxtk7['qtVersion']:
        raise ValueError(f'GXTK7 was built with Qt {gxtk7["qtVersion"]}, not the selected Qt {version}')
    # W5 ships compiled resources, not loose upstream QML. Give the scanner
    # imports extracted from those verified RCC contents; this temporary input
    # is neither a replacement module nor a file in the release directory.
    scan = stage.parent / 'upstream-qml-imports'
    qml_dependencies = qt_qml_dependencies(qt, gxtk7)
    scan.mkdir()
    (scan / 'Dependencies.qml').write_text('\n'.join('import ' + uri for uri in sorted({URI, 'QtQml', *gxtk7['qmlImports'], *qml_dependencies})) + '\nQtObject {}\n', encoding='utf-8')
    # An SVG resource is not a PE import. Include both consumers as inputs so
    # windeployqt resolves QtSvg and emits the two dynamically loaded plugins.
    svg = [qt / 'plugins/imageformats/qsvg.dll', qt / 'plugins/iconengines/qsvgicon.dll']
    for path in svg:
        if not path.is_file():
            raise ValueError(f'missing Qt SVG plugin in the selected SDK: {path}')
    args = ['--release', '--json', '--verbose', '0', '--qtpaths', target_path(bindir / 'qtpaths.exe'),
            '--dir', target_path(stage), '--plugindir', target_path(stage / 'plugins'),
            '--qml-deploy-dir', target_path(stage / 'qml'), '--translationdir', target_path(stage / 'translations'),
            '--qmldir', target_path(source / 'qml'), '--qmldir', target_path(scan),
            '--qmlimport', target_path(prefix / 'qml'), '--qmlimport', target_path(qt / 'qml'),
            '--include-plugins', 'qwindows,qsvg,qsvgicon', '--no-patchqt',
            '--no-compiler-runtime', '--no-system-d3d-compiler', '--no-system-dxc-compiler',
            target_path(stage / ENTRY), *(target_path(p) for p in svg),
            *(target_path(stage / stage_path(member)) for member in gxtk7['files'] if member['role'] in ('plugin', 'backing', 'bernese'))]
    report = qt_tool(bindir, runner, 'windeployqt', args, env, capture=True)
    generated = qt_translation_outputs(stage, qt, version, report.stdout,
                                       target_path(qt), target_path(stage / 'translations'))
    return version, generated, qml_dependencies


def complete_imports(stage, runtime_dirs, architecture):
    # Resolve normal AND delay imports from explicit, reviewed directories.
    # Qt dependencies may only come from the selected kit (directory zero).
    catalog = {}
    for index, directory in enumerate(runtime_dirs):
        for path in directory.iterdir():
            if path.suffix.casefold() == '.dll' and path.is_file():
                catalog.setdefault(path.name.casefold(), []).append((index, path))
    top = {path.name.casefold() for path in stage.iterdir() if path.is_file()}
    pending = [path for path in stage.rglob('*') if path.suffix.casefold() in ('.dll', '.exe')]
    copied = {}
    while pending:
        image = pending.pop()
        for name in sorted(read_imports(image, architecture)):
            if name in top or is_system_dll(name):
                continue
            candidates = catalog.get(name, [])
            if name.startswith('qt6'):
                candidates = [(index, path) for index, path in candidates if index == 0]
            if not candidates:
                raise ValueError(f'{image.name}: missing {name}; check the selected Qt kit and explicit runtime directories')
            index, source = candidates[0]
            source = local_file(runtime_dirs[index], source.name)
            info = file_info(source)
            for other_index, other in candidates[1:]:
                if file_info(local_file(runtime_dirs[other_index], other.name)) != info:
                    raise ValueError(f'{image.name}: ambiguous dependency {name} in explicit runtime directories')
            read_imports(source, architecture)
            destination = stage / source.name
            shutil.copyfile(source, destination)
            top.add(name)
            copied[destination.name] = {'kind': 'qt' if index == 0 else f'runtime-{index}',
                                        'source': 'bin/' + source.name if index == 0 else source.name, **info}
            pending.append(destination)
    return copied


def stage_preset_notices(source, stage):
    # Both CMake and prebuilt-executable deployment end in this relocatable layout.
    for name, original in PRESET_NOTICES.items():
        destination = stage / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_file(source.parent, original), destination)


def stage_release(build, qt, output, runtime_dirs, runner, gxtk7_prefix, architecture, source, *, skip_build=False, executable=None):
    build, qt = build.resolve(strict=True), qt.resolve(strict=True)
    source = source.resolve(strict=True)
    gxtk7_prefix = gxtk7_prefix.absolute()
    if executable is not None:
        executable = executable.absolute()
    bindir, cache_info = cmake_inputs(build, qt, gxtk7_prefix, source, executable=executable)
    if executable is not None:
        read_imports(executable, architecture)
    read_imports(local_file(qt, 'bin/Qt6Core.dll'), architecture)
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
    if not skip_build and executable is None:
        run(['cmake', '--build', build, '--config', 'Release', '--target', 'gxde-aios-desktop'])
        bindir, cache_info = cmake_inputs(build, qt, gxtk7_prefix, source)
    with tempfile.TemporaryDirectory(prefix='gxde-win-', dir=output.parent) as temp:
        install, stage = Path(temp) / 'install', Path(temp) / 'Release'
        exe = executable
        if exe is None:
            run(['cmake', '--install', build, '--config', 'Release', '--component', 'Desktop', '--prefix', install])
            exe = install / bindir / ENTRY
            if not exe.is_file():
                raise ValueError(f'CMake Desktop component did not install {ENTRY}')
            read_imports(exe, architecture)
        stage.mkdir()
        shutil.copyfile(exe, stage / ENTRY)
        stage_preset_notices(source, stage)
        gx = stage_gxtk7(gxtk7_prefix, stage, architecture)
        version, generated, qml_dependencies = deploy_qt(stage, qt, runner, gx, gxtk7_prefix, source)
        extra = complete_imports(stage, roots, architecture)
        shutil.copyfile(HERE / 'qt.conf', stage / 'qt.conf')
        write_receipt(stage, architecture, version, qt, gx, gxtk7_prefix, exe,
                      executable.relative_to(build).as_posix() if executable is not None else (bindir / ENTRY).as_posix(),
                      extra, generated, qml_dependencies, source)
        result = verify(stage, architecture)
        prebuilt = None
        if executable is not None:
            application = next(member for member in result['provenance']['files'] if member['path'] == ENTRY)
            prebuilt = {'path': str(executable), **{key: application[key] for key in ('bytes', 'sha256')}}
        if file_info(local_file(build, 'CMakeCache.txt')) != cache_info:
            raise ValueError('CMakeCache.txt changed during staging; use a stable completed build')
        if os.path.lexists(output):
            raise ValueError(f'output appeared during staging: {output}')
        stage.rename(output)
    return {**result, 'directory': str(output), 'qtVersion': version, 'additionalImports': sorted(extra),
            'deploymentTool': 'windeployqt', 'toolExecution': 'Windows CLI' if runner is None else 'cross-host runner',
            'consumerSource': str(source), 'buildPerformed': not skip_build and executable is None,
            'prebuiltExecutable': prebuilt,
            'cmakeCache': {'path': str(build / 'CMakeCache.txt'), **cache_info},
            'nativeLaunchVerified': False, 'signingPerformed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('source', 'build', 'qt', 'out', 'gxtk7-prefix'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--arch', choices=('x64', 'arm64'), required=True, help='native target CPU; every installed/staged PE must match')
    parser.add_argument('--runtime-dir', type=Path, action='append', default=[], help='reviewed app-local DLL directory; repeat if needed')
    parser.add_argument('--tool-runner', type=Path, help='cross-host only: isolated Windows CLI runner, Z: maps host absolute paths; never used to launch the desktop')
    parser.add_argument('--skip-build', action='store_true', help='install/deploy an already completed Release build without recompiling it')
    parser.add_argument('--executable', type=Path, help='stage the selected build Release EXE read-only; no build/install; validate source, build, Qt and GXTK7/Bernese cache identities')
    args = parser.parse_args()
    try:
        result = stage_release(args.build, args.qt, args.out, args.runtime_dir, args.tool_runner,
                               args.gxtk7_prefix, args.arch, args.source, skip_build=args.skip_build, executable=args.executable)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Windows staging: {error}\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
