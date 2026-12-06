#!/usr/bin/env python3
"""Exercise the static deployment gate on genuinely linked test images (not a GXDE build).

Requires a Darwin linker (Apple ld, ld64.lld or rust-lld). Without --objects, clang
cross-compiles the trivial C input. --output and its parent must be new/existing respectively.
The test never executes a Mach-O or imports Qt. It retains its moved specimen and receipts.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy import check_existing_main, prepare_build_source, relative_load, sha, sign_copy, snapshot_qml
from macho import GX7_SECTION, HOST_MARKER, HOST_SECTION, LOADS, QML_SECTION, bundle_images, inspect
from verify import APP, HOST_ROOT, REQUIRED_HOST_PACKAGES, verify
from gxtk7_layout import (BINDING, BUNDLE_LAYOUT, LAYOUT, MODULE, NATIVE, NOTICES, RCC, SOURCES,
                         bundle_path, fingerprint, inspect_install, stage_toolkit_import, stage_toolkit_native)


MODULES = {'QML': (), 'QtQml': ('QML', 'QtQml.Models'), 'QtQml.Models': ('QML',),
           'QtCore': ('QtQml',), 'QtQuick': ('QtQml',), 'QtQuick.Window': ('QtQuick',),
           'QtQuick.Layouts': ('QtQuick',), 'QtQuick.Templates': ('QtQuick',),
           'QtQuick.Shapes': ('QtQuick',), 'QtQuick.Controls': ('QtQuick',),
           'QtQuick.Effects': ('QtQuick',), 'QtQuick.Dialogs': ('QtQuick',),
           'QtQuick.Controls.impl': ('QtQuick.Templates',),
           'QtQuick.Controls.Basic': ('QtQuick.Controls.impl', 'QtQuick.Templates')}
FRAMEWORKS = ('QtCore', 'QtGui', 'QtWidgets', 'QtNetwork', 'QtWebSockets', 'QtQml', 'QtQuick', 'QtQuickControls2', 'QtSvg')


def rewrite_load(path, old, new):
    """Edit only a linked specimen's load table, without executing an Apple tool/image."""
    data = bytearray(path.read_bytes())
    ncmds, cmdbytes = struct.unpack_from('<II', data, 16)
    pos, capacity, changed = 32, len(data) - 32, False
    commands = []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, pos)
        command = data[pos:pos + size]
        if cmd == 0x19:
            for section in range(pos + 72, pos + size, 80):
                count, start = struct.unpack_from('<QI', data, section + 40)
                flags, = struct.unpack_from('<I', data, section + 64)
                if count and flags & 0xff not in (1, 0xc, 0x12):
                    capacity = min(capacity, start - 32)
        if cmd in LOADS or cmd == 0xd:
            offset, = struct.unpack_from('<I', command, 8)
            name = command[offset:].split(b'\0', 1)[0].decode('utf-8')
            if name == old:
                assert not changed
                changed = True
                if new is None:
                    command = b''
                else:
                    replacement = new.encode('utf-8') + b'\0'
                    length = (offset + len(replacement) + 7) // 8 * 8
                    command = command[:offset] + replacement.ljust(length - offset, b'\0')
                    struct.pack_into('<I', command, 4, length)
        if command:
            commands.append(command)
        pos += size
    assert changed, old
    table = b''.join(commands)
    assert max(len(table), cmdbytes) <= capacity
    data[32:32 + max(len(table), cmdbytes)] = table.ljust(max(len(table), cmdbytes), b'\0')
    struct.pack_into('<II', data, 16, len(commands), len(table))
    path.write_bytes(data)


def exercise_qml_reuse(root, linker, object_file, toolkit_fingerprint):
    """Real CMake target and Darwin linker; no Apple executable or Qt is run."""
    source = root / 'checkout'
    qml = source / 'qml'
    (qml / 'nested').mkdir(parents=True)
    (qml / 'Main.qml').write_text('import QtQuick\nItem {}\n')
    script = qml / 'nested' / 'label.js'
    script.write_text('const label = "A";\n')
    (qml / 'qmldir').write_text('module Fixture\n')
    fixture_sdk = root / 'synthetic configuration SDK'
    fixture_qml = fixture_sdk / 'qml'; fixture_qml.mkdir(parents=True)
    bernese_config = fixture_sdk / 'lib/cmake/GxdeBerneseQt6'; bernese_config.mkdir(parents=True)
    (bernese_config / 'GxdeBerneseQt6Config.cmake').write_text(
        '# Synthetic package for the selected-prefix admission fixture, not the native SDK.\n'
        'add_library(GxdeBernese::Qt6 INTERFACE IMPORTED)\n')
    (bernese_config / 'GxdeBerneseQt6ConfigVersion.cmake').write_text(
        'set(PACKAGE_VERSION "0.1.1")\n'
        'if(PACKAGE_FIND_VERSION VERSION_EQUAL PACKAGE_VERSION)\n'
        '  set(PACKAGE_VERSION_EXACT TRUE)\n'
        '  set(PACKAGE_VERSION_COMPATIBLE TRUE)\n'
        'endif()\n')
    # Explicit synthetic integration metadata, not a native Qt/GXTK7 product target.
    (source / 'CMakeLists.txt').write_text(r'''cmake_minimum_required(VERSION 3.22)
project(QmlPair LANGUAGES CXX)
set(GXDE_DSH_MANAGED_RUNTIME ON)
set(GXDE_DSH_RUNTIME_PLATFORM "darwin")
set(GXDE_DSH_RUNTIME_RELATIVE_DIR "../Resources/gxde-aios/host")
set(CMAKE_LINK_DEPENDS_USE_LINKER FALSE)
set(CMAKE_CXX_LINKER_WRAPPER_FLAG "")
set(CMAKE_CXX_LINKER_WRAPPER_FLAG_SEP "")
set(CMAKE_CXX_LINK_EXECUTABLE "\"${DARWIN_LD}\" ${LD_FLAVOR} -arch arm64 -platform_version macos 12.0 12.0 -e _main <LINK_FLAGS> <OBJECTS> -o <TARGET>")
set_source_files_properties("${ARM_OBJECT}" PROPERTIES EXTERNAL_OBJECT TRUE)
add_executable(gxde-aios-desktop "${ARM_OBJECT}")
set_target_properties(gxde-aios-desktop PROPERTIES LINKER_LANGUAGE CXX)
find_package(GxdeBerneseQt6 0.1.1 REQUIRED CONFIG)
if(FIXTURE_GENUINE)
    target_compile_definitions(gxde-aios-desktop PRIVATE GXDE_DESKTOP_GXTK7)
    target_link_libraries(gxde-aios-desktop PRIVATE GxdeBernese::Qt6)
endif()
if(FIXTURE_LEGACY)
    add_library(gxde_kitplugin INTERFACE)
    target_link_libraries(gxde-aios-desktop PRIVATE gxde_kitplugin)
endif()
''')
    def build(label, *, genuine=True, legacy=False, expected_error=None):
        work = root / ('build ' + label + ', private')
        view = work / 'source'
        _, digest = snapshot_qml(qml, view / 'qml')
        prepare_build_source(source, work, digest, toolkit_fingerprint)
        build_dir = work / 'build'
        result = subprocess.run(['cmake', '-G', 'Unix Makefiles', '-S', view, '-B', build_dir,
                                 '-DDARWIN_LD=' + linker[0], '-DLD_FLAVOR=' + ' '.join(linker[1:]),
                                 '-DARM_OBJECT=' + str(object_file),
                                 '-DGXDE_GXTK7_QML_ROOT=' + str(fixture_qml),
                                 '-DGxdeBerneseQt6_DIR=' + str(bernese_config),
                                 '-DFIXTURE_GENUINE=' + ('ON' if genuine else 'OFF'),
                                 '-DFIXTURE_LEGACY=' + ('ON' if legacy else 'OFF')],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, end='')
        if expected_error:
            assert result.returncode != 0 and expected_error in result.stdout, result.stdout
            assert not (build_dir / APP).exists(), 'refused target produced a marked executable'
            return {'configurationRejected': True, 'mainProduced': False, 'diagnostic': result.stdout}
        result.check_returncode()
        subprocess.run(['cmake', '--build', build_dir, '--target', APP], check=True)
        return build_dir / APP, digest

    main_a, a = build('A')
    script.write_text('const label = "B";\n')
    main_b, b = build('B')
    assert a != b
    _, moved_a = snapshot_qml(main_a.parent.parent / 'source/qml', root / 'relocated QML')
    check_existing_main(main_a, sha(main_a), moved_a, toolkit_fingerprint)
    check_existing_main(main_b, sha(main_b), b, toolkit_fingerprint)
    refused = {}
    refused['managed target without genuine integration'] = build(
        'managed but ungenuine', genuine=False, expected_error='GXDE_DESKTOP_GXTK7')
    refused['managed target retaining legacy toolkit'] = build(
        'managed but legacy linked', legacy=True, expected_error='legacy GxdeKit targets')
    def reject(label, main, pin, qml_fingerprint, expected, toolkit=toolkit_fingerprint):
        try:
            check_existing_main(main, pin, qml_fingerprint, toolkit)
        except ValueError as error:
            assert expected in str(error), (label, str(error))
            refused[label] = str(error)
        else:
            raise AssertionError('unsafe reuse accepted: ' + label)
    reject('A executable with B QML', main_a, sha(main_a), b, 'QML inputs do not match')
    reject('B executable with A QML', main_b, sha(main_b), a, 'QML inputs do not match')
    reject('wrong executable pin', main_b, sha(main_a), b, 'SHA-256 does not match')
    reject('different toolkit input', main_b, sha(main_b), b,
           'genuine-toolkit build-time fingerprint', toolkit=fingerprint({'different': toolkit_fingerprint}))
    (qml / 'qmldir').write_text('module Different\n')
    _, changed = snapshot_qml(qml, root / 'changed descriptor')
    reject('changed qmldir', main_b, sha(main_b), changed, 'QML inputs do not match')
    (qml / 'qmldir').write_text('module Fixture\n')
    script.rename(qml / 'nested' / 'renamed.js')
    _, renamed = snapshot_qml(qml, root / 'renamed input')
    reject('renamed input with identical bytes', main_b, sha(main_b), renamed, 'QML inputs do not match')
    plain = root / 'legacy-main'
    subprocess.run([*linker, '-arch', 'arm64', '-platform_version', 'macos', '12.0', '12.0',
                    '-e', '_main', '-o', plain, object_file], check=True)
    reject('legacy unmarked executable', plain, sha(plain), b, 'no build-time QML fingerprint')
    unmanaged = root / 'unmanaged-main'
    qml_marker = root / 'unmanaged-qml.bin'
    qml_marker.write_bytes(bytes.fromhex(b))
    subprocess.run([*linker, '-arch', 'arm64', '-platform_version', 'macos', '12.0', '12.0',
                    '-e', '_main', '-sectcreate', '__TEXT', QML_SECTION, qml_marker,
                    '-o', unmanaged, object_file], check=True)
    reject('QML-matched but unmanaged main', unmanaged, sha(unmanaged), b, 'managed-host build binding')
    legacy = root / 'managed-legacy-main'
    host_marker = root / 'legacy-host.bin'; host_marker.write_bytes(HOST_MARKER)
    subprocess.run([*linker, '-arch', 'arm64', '-platform_version', 'macos', '12.0', '12.0',
                    '-e', '_main', '-sectcreate', '__TEXT', QML_SECTION, qml_marker,
                    '-sectcreate', '__TEXT', HOST_SECTION, host_marker,
                    '-o', legacy, object_file], check=True)
    reject('managed main without genuine toolkit binding', legacy, sha(legacy), b,
           'genuine-toolkit build-time fingerprint')
    return {'matched': {'A': a, 'B': b}, 'relocatedA': moved_a, 'refused': refused}


def exercise_runtime_install(root, bundle, expected, intel_node):
    """Evaluate the Darwin CMake install branch as a directory fixture, not a native build."""
    module = Path(__file__).resolve().parents[3] / 'cmake/ManagedHostRuntime.cmake'
    arm_payload = bundle / 'Contents' / HOST_ROOT
    intel_payload = root / 'Intel configuration payload'
    (intel_payload / 'bin').mkdir(parents=True)
    (intel_payload / 'scripts').mkdir()
    shutil.copy2(intel_node, intel_payload / 'bin/node')
    shutil.copy2(arm_payload / 'scripts/start-host.mjs', intel_payload / 'scripts/start-host.mjs')
    (intel_payload / 'gxde-host-runtime.json').write_text(json.dumps({
        'schemaVersion': 1, 'platform': 'darwin', 'arch': 'x64', 'node': 'bin/node',
        'entry': 'scripts/start-host.mjs', 'browserExecutable': None}))
    seed = root / 'configuration-only seed'; seed.mkdir()
    (seed / 'gxde-host-runtime.json').write_text('{"configurationFixture":true}\n')
    admission = []
    def configure(name, system, architectures, detected, target, payload, allowed,
                  refusal='CMAKE_OSX_ARCHITECTURES=arm64'):
        source = root / (name + '-source'); source.mkdir()
        (source / 'stub.cpp').write_text('void fixture_core() {}\n')
        # Inputs model compiler metadata on Linux; this is not a native Darwin toolchain.
        (source / 'CMakeLists.txt').write_text(
            'cmake_minimum_required(VERSION 3.22)\nproject(RuntimeLayout LANGUAGES CXX)\n'
            'include(GNUInstallDirs)\nadd_library(gxde_desktop_core STATIC stub.cpp)\n'
            'set(CMAKE_SYSTEM_NAME "' + system + '")\n'
            'set(CMAKE_HOST_SYSTEM_PROCESSOR arm64)\n'
            'set(CMAKE_CXX_COMPILER_ARCHITECTURE_ID "' + detected + '")\n'
            'set(CMAKE_CXX_COMPILER_TARGET "' + target + '")\n'
            'include("' + module.as_posix() + '")\n')
        build = root / name
        command = ['cmake', '-S', str(source), '-B', str(build),
                   '-DGXDE_DSH_RUNTIME_DIR=' + (str(payload) if payload else '')]
        if architectures is not None:
            command.append('-DCMAKE_OSX_ARCHITECTURES=' + architectures)
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log = root / (name + '.log'); log.write_text(result.stdout)
        print(result.stdout, end='')
        if allowed:
            assert result.returncode == 0, name
            configured = (build / 'ManagedHostRuntime.h').read_text()
            assert '#define GXDE_DSH_MANAGED_RUNTIME ' + str(int(bool(payload))) in configured
            assert '#define GXDE_DSH_RUNTIME_PLATFORM "' + system.lower() + '"' in configured
        else:
            assert result.returncode != 0 and refusal in ' '.join(result.stdout.split()), name
            assert not (build / 'cmake_install.cmake').exists(), name
        admission.append({'case': name, 'system': system, 'architectures': architectures,
                          'compilerArchitecture': detected, 'compilerTarget': target,
                          'fixtureHostCPU': 'arm64', 'managed': bool(payload), 'allowed': allowed,
                          'exitCode': result.returncode, 'command': command,
                          'log': str(log.relative_to(root)),
                          'installScriptGenerated': (build / 'cmake_install.cmake').exists()})
        return build
    build = configure('darwin-arm64', 'Darwin', 'arm64', 'x86_64', '', arm_payload, True)
    for case in (
            ('darwin-intel', 'Darwin', 'x86_64', 'x86_64', '', intel_payload, False),
            ('darwin-universal', 'Darwin', 'arm64;x86_64', 'arm64;x86_64', '', intel_payload, False),
            ('darwin-arm64e', 'Darwin', 'arm64e', 'arm64e', '', arm_payload, False),
            ('darwin-default-arm64', 'Darwin', None, 'arm64', '', arm_payload, True),
            ('darwin-toolchain-arm64', 'Darwin', None, '', 'aarch64-apple-darwin', arm_payload, True),
            ('darwin-default-intel', 'Darwin', None, 'x86_64', '', intel_payload, False),
            ('darwin-default-universal', 'Darwin', None, 'arm64;x86_64', '', intel_payload, False),
            ('darwin-unknown', 'Darwin', None, '', '', arm_payload, False),
            ('darwin-conflicting-target', 'Darwin', None, 'arm64', 'x86_64-apple-darwin', intel_payload, False),
            ('linux-managed', 'Linux', 'x86_64', 'x86_64', '', seed, True),
            ('linux-developer', 'Linux', None, 'x86_64', '', None, True),
            ('darwin-developer', 'Darwin', 'x86_64', 'x86_64', '', None, True),
            ('darwin-unknown-developer', 'Darwin', None, '', '', None, True)):
        configure(*case)
    configure('darwin-arm64-no-host', 'Darwin', 'arm64', '', '', root / 'absent', False,
              'gxde-host-runtime.json')
    configure('darwin-arm64-intel-manifest', 'Darwin', 'arm64', '', '', intel_payload, False,
              'arch arm64')
    wrong_node = root / 'matching manifest with Intel executable'
    shutil.copytree(arm_payload, wrong_node, symlinks=True)
    metadata = json.loads((wrong_node / 'gxde-host-runtime.json').read_text())
    shutil.copy2(intel_node, wrong_node / metadata['node'])
    configure('darwin-arm64-intel-node', 'Darwin', 'arm64', '', '', wrong_node, False,
              'expected exactly one compatible arm64 slice; found x86_64')
    header = (build / 'ManagedHostRuntime.h').read_text()
    assert '#define GXDE_DSH_MANAGED_RUNTIME 1' in header
    def setting(name):
        match = re.search(r'^#define ' + name + r' "([^"]*)"$', header, re.M)
        assert match, name
        return match[1]
    relative = setting('GXDE_DSH_RUNTIME_RELATIVE_DIR')
    platform = setting('GXDE_DSH_RUNTIME_PLATFORM')
    prefix = root / 'first install prefix'
    installed = prefix / (APP + '.app')
    shutil.copytree(bundle, installed, symlinks=True)
    shutil.rmtree(installed / 'Contents' / HOST_ROOT)
    subprocess.run(['cmake', '--install', build, '--prefix', prefix, '--component', 'Desktop'], check=True)
    def consume(app):
        runtime = (app / 'Contents/MacOS' / relative).resolve(strict=True)
        metadata = json.loads((runtime / 'gxde-host-runtime.json').read_text())
        assert metadata['platform'] == platform
        assert (runtime / metadata['node']).is_file() and (runtime / metadata['entry']).is_file()
        assert verify(app) == expected
    consume(installed)
    moved = root / 'moved install prefix with spaces'; prefix.rename(moved)
    installed = moved / (APP + '.app'); renamed = moved / 'GXDE CMake moved.app'; installed.rename(renamed)
    consume(renamed)
    return {'scope': 'Darwin CMake branch evaluated on ' + sys.platform + '; directory fixture only',
            'bundle': str(renamed.relative_to(root)), 'compiledRelativeRoot': relative,
            'compiledPlatform': platform, 'architectureAdmission': admission,
            'darwinCompilation': False, 'nodeOrGuiStarted': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--linker', required=True, type=Path)
    parser.add_argument('--objects', type=Path, help='precompiled arm64.o, x86_64.o and ios-arm64.o, each defining main')
    parser.add_argument('--qt-qml', type=Path, help='copy real Qt qmldir descriptors instead of writing test descriptors')
    args = parser.parse_args()
    out = args.output.resolve(); out.mkdir(mode=0o700)
    linker = [str(args.linker.resolve(strict=True))]
    if args.linker.name in ('rust-lld', 'lld'):
        linker += ['-flavor', 'darwin']
    objdir = args.objects.resolve(strict=True) if args.objects else out/'objects'
    if not args.objects:
        objdir.mkdir(); cc = shutil.which('clang')
        if not cc:
            raise SystemExit('clang is required unless --objects is supplied')
        for target, name in [('arm64-apple-macos12', 'arm64'), ('x86_64-apple-macos12', 'x86_64'), ('arm64-apple-ios16', 'ios-arm64')]:
            subprocess.run([cc, '-target', target, '-x', 'c', '-c', '-ffreestanding', '-o', objdir/(name+'.o'), '-'],
                           input=b'int main(void) { return 0; }\n', check=True)
    host_marker = out / 'managed-host.bin'
    host_marker.write_bytes(HOST_MARKER)
    qml_inputs = {'Main.qml': hashlib.sha256(b'import QtQuick\nItem {}\n').hexdigest()}
    qml_marker = out / 'qml-inputs.bin'; qml_marker.write_bytes(bytes.fromhex(fingerprint(qml_inputs)))
    toolkit_marker = out / 'toolkit-inputs.bin'
    def link(path, install_id=None, deps=(), rpaths=(), arch='arm64', osname='macos', managed=False,
             module=False, resources=None, toolkit_section=GX7_SECTION):
        path.parent.mkdir(parents=True, exist_ok=True)
        ver = '12.0' if osname == 'macos' else '16.0'
        obj = objdir/(('ios-' if osname == 'ios' else '') + arch + '.o')
        kind = ['-bundle', '-undefined', 'dynamic_lookup'] if module else (
            ['-dylib', '-install_name', install_id] if install_id else ['-e', '_main'])
        argv = [*linker, '-arch', arch, '-platform_version', osname, ver, ver, '-headerpad_max_install_names',
                *kind, '-o', path, obj]
        if managed:
            argv += ['-sectcreate', '__TEXT', HOST_SECTION, str(host_marker),
                     '-sectcreate', '__TEXT', QML_SECTION, str(qml_marker)]
            if toolkit_section is not None:
                argv += ['-sectcreate', '__TEXT', toolkit_section, str(toolkit_marker)]
        if resources is not None:
            argv += ['-sectcreate', '__TEXT', '__fixture_rcc', str(resources)]
        for dep in deps: argv.extend(['-needed_library', dep])
        for rp in rpaths: argv.extend(['-rpath', rp])
        subprocess.run(argv, check=True)
        return path
    # W1-format synthetic inventory over genuinely linked specimens, not a native toolkit SDK.
    sdk = out / 'selected toolkit SDK'
    resource_data = [('ApplicationWindow.qml', b'fixture ApplicationWindow'),
                     ('GXMainWindow.qml', b'fixture GXMainWindow'),
                     ('GXAbstractDialog.qml', b'fixture GXAbstractDialog'),
                     ('GXSettingsDialog.qml', b'fixture GXSettingsDialog'),
                     ('assets/test.svg', b'<svg>fixture resource</svg>')]
    embedded = [{'source': 'src/style/qml/gxde/' + name, 'url': RCC + name,
                 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in resource_data]
    resource_input = out / 'fixture-rcc-input.bin'
    resource_input.write_bytes(b'\n'.join(data for _, data in resource_data))
    members = {'bernese': 'lib/libgxde-bernese-qt6.0.1.1.dylib',
               'backing': 'lib/libgxde_style_plugin.dylib',
               'plugin': MODULE + '/libgxde_style_pluginplugin.dylib', 'qmldir': MODULE + '/qmldir',
               'typeinfo': MODULE + '/gxde_style_plugin.qmltypes',
               **{role: 'share/doc/gxde-gxtk7-cross/' + name for role, name in NOTICES.items()}}
    bernese = link(sdk / members['bernese'], '@rpath/libgxde-bernese-qt6.0.dylib')
    backing = link(sdk / members['backing'], '@rpath/libgxde_style_plugin.dylib', [bernese], resources=resource_input)
    link(sdk / members['plugin'], '@rpath/libgxde_style_pluginplugin.dylib', [backing], ['@loader_path'])
    (sdk / members['qmldir']).write_text('module QtQuick.Controls.Gxde\n'
        'plugin gxde_style_pluginplugin\ntypeinfo gxde_style_plugin.qmltypes\n'
        'import QtQuick.Controls.Basic auto\nprefer ' + RCC + '\n'
        + ''.join(name + ' 1.0 ' + name + '.qml\n' for name in
                  ('ApplicationWindow', 'GXMainWindow', 'GXAbstractDialog', 'GXSettingsDialog')))
    for role, name in members.items():
        if role in NATIVE or role == 'qmldir': continue
        path = sdk / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('Synthetic specimen for ' + role + '; not a distributable upstream notice/typeinfo.\n')
    aliases = [{'role': 'bernese', 'path': 'lib/libgxde-bernese-qt6.0.dylib', 'target': bernese.name},
               {'role': 'bernese', 'path': 'lib/libgxde-bernese-qt6.dylib', 'target': 'libgxde-bernese-qt6.0.dylib'}]
    for alias in aliases: (sdk / alias['path']).symlink_to(alias['target'])
    toolkit_layout = {'schema': 'gxde.gxtk7-cross.layout.v1', 'platform': 'macos',
        'architectures': ['arm64'], 'qtVersion': '6.10.1',
        'module': {'uri': 'QtQuick.Controls.Gxde', 'version': '1.0', 'directory': MODULE, 'resourcePrefix': RCC},
        'sources': SOURCES, 'embedded': embedded, 'links': aliases,
        'files': [{'role': role, 'path': name, 'bytes': (sdk / name).stat().st_size, 'sha256': sha(sdk / name)}
                  for role, name in members.items()]}
    (sdk / LAYOUT).parent.mkdir(parents=True)
    (sdk / LAYOUT).write_text(json.dumps(toolkit_layout))
    toolkit = inspect_install(sdk)
    toolkit_marker.write_bytes(bytes.fromhex(toolkit['fingerprint']))
    bundle = out/'first prefix'/(APP+'.app'); c = bundle/'Contents'; fw = c/'Frameworks'
    res = c/'Resources'; res.mkdir(parents=True); (c/'Info.plist').write_bytes(plistlib.dumps({'CFBundlePackageType':'APPL', 'CFBundleExecutable':APP}))
    (res/'qt.conf').write_text('[Paths]\nPlugins = PlugIns\nQmlImports = Resources/qml\nImports = Resources/qml\n')
    stage_toolkit_native(toolkit, c)
    qml_inventory = res / 'gxde-aios/qml-inputs.json'; qml_inventory.parent.mkdir(parents=True)
    qml_inventory.write_text(json.dumps(qml_inputs))
    # Model load-command relocation on real linked bytes, not install_name_tool/codesign execution.
    copied_plugin = c / bundle_path(members['plugin'], 'plugin')
    rewrite_load(copied_plugin, '@rpath/' + copied_plugin.name, '@loader_path/' + copied_plugin.name)
    copied_backing = c / bundle_path(members['backing'], 'backing')
    rewrite_load(copied_backing, '@rpath/libgxde-bernese-qt6.0.dylib', '@loader_path/libgxde-bernese-qt6.0.dylib')
    system = link(out/'link-inputs/libc++.1.dylib', '/usr/lib/libc++.1.dylib')  # SDK stand-in, never copied to the bundle.
    def dylib(leaf, deps=()): return link(fw/leaf, '@rpath/'+leaf, deps)
    data = dylib('libicudata.79.dylib'); uc = dylib('libicuuc.79.dylib', [data,system]); icu = dylib('libicui18n.79.dylib', [uc]); qr = dylib('libqrencode.4.dylib')
    frameworks = {}
    for name in FRAMEWORKS:
        path = f'{name}.framework/Versions/A/{name}'
        image = link(fw/path, '@rpath/'+path, [frameworks['QtCore']] if frameworks else [system]); frameworks[name] = image
        (image.parent.parent/'Current').symlink_to('A', target_is_directory=True)
        (fw/(name+'.framework')/name).symlink_to('Versions/Current/'+name)
    def plugin(folder, name, owner):
        return link(c/'PlugIns'/folder/name, '@loader_path/'+name, [frameworks[owner]])
    plugin('platforms','libqcocoa.dylib','QtGui'); plugin('imageformats','libqsvg.dylib','QtSvg')
    seen = set(); todo = list(MODULES)
    while todo:
        uri = todo.pop()
        if uri in seen: continue
        seen.add(uri); folder = Path(*uri.split('.')); md = res/'qml'/folder; md.mkdir(parents=True, exist_ok=True)
        if args.qt_qml:
            descriptor = (args.qt_qml/folder/'qmldir').read_text()
        else:
            descriptor = 'module '+uri+'\n'+''.join('import '+dep+' auto\n' for dep in MODULES[uri])
            if uri != 'QML': descriptor += 'plugin '+uri.replace('.','').lower()+'plugin\n'
        (md/'qmldir').write_text(descriptor)
        todo += re.findall(r'^(?:default )?(?:import|depends) ([\w.]+)', descriptor, re.M)
        for name in re.findall(r'^(?:optional )?plugin (\w+)', descriptor, re.M):
            libname = 'lib'+name+'.dylib'; real = c/'PlugIns/quick'/libname
            if not real.exists(): plugin('quick', libname, 'QtQml')
            (md/libname).symlink_to(os.path.relpath(real, md))
    stage_toolkit_import(toolkit, c)
    runtime = c / HOST_ROOT
    versions = {name: '0.1.0-fixture' for name in REQUIRED_HOST_PACKAGES}
    versions['node'] = '24.12.0'
    versions['bun'] = '1.3.14'
    for name, version in versions.items():
        if name == 'bun': continue
        package = runtime / 'node_modules' / name
        package.mkdir(parents=True, exist_ok=True)
        (package / 'package.json').write_text(json.dumps({'name': name, 'version': version}))
    # Exercise a real internal workspace-style link, not a path outside the payload.
    kit = runtime / 'node_modules/@gxde-aios/plugin-kit'
    kit_target = runtime / 'packages/plugin-kit'
    kit_target.parent.mkdir(parents=True)
    kit.rename(kit_target)
    kit.symlink_to(os.path.relpath(kit_target, kit.parent), target_is_directory=True)
    host_node = runtime / 'node_modules/node/bin/node'
    link(host_node, rpaths=[relative_load(host_node, fw)])
    support = link(runtime / 'node_modules/node/lib/libhostsupport.dylib',
                   '@executable_path/../lib/libhostsupport.dylib')
    link(runtime / 'node_modules/native-fixture/addon.node', deps=[support, qr], module=True)
    scripts = runtime / 'scripts'; scripts.mkdir()
    plugin_source = Path(__file__).resolve().parents[4] / 'gxde-aios-plugins'
    for name in ('start-host.mjs', 'local-profile.mjs', 'runtime-manifest.mjs'):
        shutil.copy2(plugin_source / 'scripts' / name, scripts / name)
    (runtime / 'package.json').write_text(json.dumps({'name': 'static-host-fixture', 'type': 'module'}))
    host_metadata = {'schemaVersion': 1, 'platform': 'darwin', 'arch': 'arm64',
                     'node': 'node_modules/node/bin/node', 'entry': 'scripts/start-host.mjs',
                     'browserExecutable': None, 'versions': versions}
    (runtime / 'gxde-host-runtime.json').write_text(json.dumps(host_metadata))
    main = link(c/'MacOS'/APP, deps=[*frameworks.values(),icu,qr],
                rpaths=['@executable_path/../Frameworks'], managed=True)
    assert 'arm64' in inspect(main).architectures
    before = verify(bundle)
    intel_node = link(out / 'intel-config-node', arch='x86_64')
    directory_fixture = exercise_runtime_install(out / 'CMake layout fixture', bundle, before, intel_node)
    sdk.rename(out / 'toolkit SDK moved away')  # The audit must not consult original SDK paths.
    relocated = out/'moved prefix with spaces'/'GXDE AIOS moved.app'; relocated.parent.mkdir(); bundle.rename(relocated); bundle.parent.rmdir()
    after = verify(relocated); assert before == after, 'audit depends on the original bundle location'
    c = relocated/'Contents'; main = c/'MacOS'/APP
    runtime = c / HOST_ROOT; host_node = runtime / host_metadata['node']
    report = {'scope':'linked Mach-O specimens and synthetic W1/host inventories; not GXDE, Apple Qt, GXTK7, Bernese, Node or DSH binaries; no image or host executed',
              'relocatedBundle':str(relocated.relative_to(out)), 'missingOrInvalid':{}, 'accepted':after}
    report['directoryInstallFixture'] = directory_fixture
    report['qmlReuse'] = exercise_qml_reuse(out / 'QML provenance', linker, objdir / 'arm64.o', toolkit['fingerprint'])
    def reject(label, expected):
        try: verify(relocated)
        except (ValueError, OSError) as err:
            assert expected in str(err), (label, expected, str(err)); report['missingOrInvalid'][label] = str(err)
        else: raise AssertionError('invalid bundle accepted: '+label)
    @contextmanager
    def absent(path):
        backup = out/'displaced'; path.rename(backup)
        try: yield
        finally: backup.rename(path)
    with absent(c/'Frameworks/libicudata.79.dylib'): reject('missing indirect ICU', 'libicudata.79.dylib')
    with absent(c/'Frameworks/libqrencode.4.dylib'): reject('missing QR library','libqrencode.4.dylib')
    with absent(c/'PlugIns/platforms/libqcocoa.dylib'): reject('missing Cocoa','libqcocoa.dylib')
    with absent(c/'PlugIns/imageformats/libqsvg.dylib'): reject('missing SVG','libqsvg.dylib')
    for parent_uri in ('QtQuick', 'QtQuick/Controls'):
        with absent(c/'Resources/qml'/parent_uri/'qmldir'):
            reject('missing parent ' + parent_uri, parent_uri + '/qmldir')
    with absent(c/'Resources/qml/QtQuick/Controls/Basic/qmldir'): reject('missing Basic fallback','QtQuick/Controls/Basic/qmldir')
    with absent(c/'Resources/qml/QtQuick/Shapes/qmldir'): reject('missing Shapes import','QtQuick/Shapes/qmldir')
    basic_link = next((c/'Resources/qml/QtQuick/Controls/Basic').glob('*.dylib'))
    with absent(basic_link): reject('missing declared QML plugin', basic_link.name)
    for role, name in members.items():
        with absent(c / bundle_path(name, role)): reject('missing toolkit ' + role, Path(name).name)
    for name in (BUNDLE_LAYOUT, BINDING, Path('Resources/gxde-aios/qml-inputs.json')):
        with absent(c / name): reject('missing bound inventory ' + name.name, name.name)
    for uri in ('Effects', 'Dialogs'):
        with absent(c / 'Resources/qml/QtQuick' / uri / 'qmldir'):
            reject('missing upstream ' + uri + ' import', 'QtQuick/' + uri + '/qmldir')
    layout_path = c / BUNDLE_LAYOUT; layout_bytes = layout_path.read_bytes()
    for label, mutate, expected in (
            ('wrong toolkit source pin', lambda d: d['sources']['GXTK7'].update(commit='0' * 40), 'source pins'),
            ('wrong toolkit license pin', lambda d: d['sources']['QWindowKit'].update(license='MIT'), 'source pins'),
            ('wrong toolkit architecture declaration', lambda d: d.update(architectures=['x86_64']), 'arm64 product'),
            ('wrong toolkit platform declaration', lambda d: d.update(platform='linux'), 'layout.v1 for macos'),
            ('missing embedded window', lambda d: d.update(embedded=[e for e in d['embedded'] if not e['url'].endswith('/GXMainWindow.qml')]), 'missing required upstream QML'),
            ('escaping layout member', lambda d: d['files'][0].update(path='../escaped.dylib'), 'bundle-relative'),
            ('native filename collision', lambda d: next(r for r in d['files'] if r['role'] == 'bernese').update(path='other/libgxde_style_plugin.dylib'), 'bundle destination'),
            ('escaping layout alias', lambda d: d['links'][0].update(target='../../escaped.dylib'), 'bundle-relative'),
            ('swapped embedded digest', lambda d: d['embedded'][0].update(sha256='0' * 64), 'executable-bound toolkit inventory')):
        changed = json.loads(layout_bytes); mutate(changed)
        try: layout_path.write_text(json.dumps(changed)); reject(label, expected)
        finally: layout_path.write_bytes(layout_bytes)
    binding_path = c / BINDING; binding_bytes = binding_path.read_bytes()
    for label, mutate, expected in (
            ('wrong binding architecture', lambda d: d.update(architecture='x86_64'), 'executable-bound toolkit inventory'),
            ('missing native binding', lambda d: d['nativePayloadSha256'].pop(members['plugin']), 'executable-bound toolkit inventory'),
            ('swapped native binding digest', lambda d: d['nativePayloadSha256'].update({members['backing']: '0' * 64}), 'genuine-toolkit build-time fingerprint')):
        changed = json.loads(binding_bytes); mutate(changed)
        try: binding_path.write_text(json.dumps(changed)); reject(label, expected)
        finally: binding_path.write_bytes(binding_bytes)
    # Changing layout and binding together still cannot rewrite the main's original attestation.
    changed = json.loads(layout_bytes); changed['qtVersion'] = '6.10.99'
    try:
        layout_path.write_text(json.dumps(changed))
        binding_path.write_text(json.dumps({**toolkit['binding'], 'layoutSha256': sha(layout_path)}))
        reject('swapped layout with self-consistent binding', 'genuine-toolkit build-time fingerprint')
    finally: layout_path.write_bytes(layout_bytes); binding_path.write_bytes(binding_bytes)
    for role in ('qmldir', 'typeinfo', *NOTICES):
        path = c / bundle_path(members[role], role); original = path.read_bytes()
        try: path.write_bytes(original + b'changed'); reject('changed toolkit ' + role, 'SHA-256')
        finally: path.write_bytes(original)
    backing_path = c / bundle_path(members['backing'], 'backing'); original = backing_path.read_bytes()
    try:
        backing_path.write_bytes(original.replace(resource_input.read_bytes(), b'X' * resource_input.stat().st_size))
        reject('changed backing resource sections', 'native sections differ')
    finally: backing_path.write_bytes(original)
    plugin_path = c / bundle_path(members['plugin'], 'plugin'); original_plugin = plugin_path.read_bytes()
    try: plugin_path.write_bytes(original); reject('swapped plugin with backing payload', 'native sections differ')
    finally: plugin_path.write_bytes(original_plugin)
    for role, dependency in (('plugin', '@rpath/libgxde_style_plugin.dylib'),
                             ('backing', '@loader_path/libgxde-bernese-qt6.0.dylib')):
        path = c / bundle_path(members[role], role); original = path.read_bytes()
        try:
            rewrite_load(path, dependency, None)
            reject('disconnected toolkit ' + role, role + ' does not load the declared')
        finally: path.write_bytes(original)
    try:
        rewrite_load(plugin_path, '@loader_path/' + plugin_path.name, '@loader_path/libwrong-plugin.dylib')
        reject('wrong toolkit install ID', 'install ID does not identify')
    finally: plugin_path.write_bytes(original_plugin)
    alias = c / bundle_path(aliases[0]['path'], 'bernese'); target = os.readlink(alias)
    try:
        alias.unlink(); alias.symlink_to(backing_path.name)
        reject('swapped toolkit alias target', 'toolkit link does not match layout')
    finally: alias.unlink(); alias.symlink_to(target)
    imitation = c / 'Resources/qml/GxdeKit'; imitation.mkdir()
    try: reject('obsolete imitation module', 'imitation GxdeKit')
    finally: imitation.rmdir()
    loose = c / 'Resources' / MODULE / 'GXMainWindow.qml'; loose.write_text('Item {}')
    try: reject('loose toolkit imitation QML', 'loose imitation resource')
    finally: loose.unlink()
    for role in sorted(NATIVE):
        path = c / bundle_path(members[role], role)
        with absent(path):
            link(path, '@loader_path/' + path.name, arch='x86_64')
            reject('wrong toolkit ' + role + ' CPU', 'compatible arm64'); path.unlink()
    qml_inventory = c / 'Resources/gxde-aios/qml-inputs.json'; qml_bytes = qml_inventory.read_bytes()
    try:
        qml_inventory.write_text(json.dumps({'Main.qml': '0' * 64}))
        reject('changed product QML inventory', 'QML input inventory')
    finally: qml_inventory.write_bytes(qml_bytes)
    conf = c/'Resources/qt.conf'
    with absent(conf):
        conf.write_text('[Paths]\nPlugins=/build/Qt/plugins\nQmlImports=Resources/qml\n'); reject('SDK plugin root','bundle-relative'); conf.unlink()
    outside = c/'Resources/escaped'; outside.symlink_to('../../../link-inputs')
    try: reject('external symlink','symlink')
    finally: outside.unlink()
    # An ambient engine exists, but required package members must never fall back to it.
    ambient = out / 'ambient HOME and PATH'; ambient.mkdir()
    link(ambient / 'node')
    ambient_entry = ambient / 'host.mjs'; ambient_entry.write_text('throw Error("test-only ambient entry");\n')
    previous = {key: os.environ.get(key) for key in ('HOME', 'PATH', 'GXDE_DSH_NODE', 'GXDE_DSH_CLI')}
    os.environ.update(HOME=str(ambient), PATH=str(ambient), GXDE_DSH_NODE=str(ambient/'node'), GXDE_DSH_CLI=str(ambient_entry))
    try:
        for label, path, expected in (
                ('missing managed host', runtime, 'gxde-aios/host'),
                ('missing host manifest', runtime/'gxde-host-runtime.json', 'gxde-host-runtime.json'),
                ('missing managed Node despite ambient engine', host_node, 'node'),
                ('missing managed entry despite ambient engine', runtime/host_metadata['entry'], 'start-host.mjs'),
                ('missing declared DSH package', runtime/'node_modules/@deepseek-ai/dsh', '@deepseek-ai/dsh'),
                ('missing host indirect library', runtime/'node_modules/node/lib/libhostsupport.dylib', 'libhostsupport.dylib')):
            with absent(path): reject(label, expected)
    finally:
        for key, value in previous.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value
    manifest = runtime / 'gxde-host-runtime.json'
    original_manifest = manifest.read_bytes()
    for label, key, value, expected in (
            ('Linux host is not a Darwin payload', 'platform', 'linux', 'platform darwin'),
            ('wrong host architecture', 'arch', 'x64', 'arch arm64'),
            ('absolute host Node', 'node', str(host_node), 'relative file'),
            ('parent traversal host entry', 'entry', '../outside.mjs', 'relative file'),
            ('empty host versions', 'versions', {}, 'package versions'),
            ('wrong host schema', 'schemaVersion', 2, 'schemaVersion')):
        changed = dict(host_metadata); changed[key] = value
        try: manifest.write_text(json.dumps(changed)); reject(label, expected)
        finally: manifest.write_bytes(original_manifest)
    omitted = dict(versions); omitted.pop('@deepseek-ai/dsh')
    try:
        manifest.write_text(json.dumps({**host_metadata, 'versions': omitted}))
        reject('omitted required host package declaration', 'required host package')
    finally: manifest.write_bytes(original_manifest)
    package = runtime / 'node_modules/node/package.json'; package_bytes = package.read_bytes()
    try:
        package.write_text(json.dumps({'name': 'node', 'version': '0.0.0'}))
        reject('mismatched installed Node version', 'installed manifest')
    finally: package.write_bytes(package_bytes)
    with absent(host_node):
        host_node.write_bytes(b'\x7fELFnot-a-Darwin-image'); host_node.chmod(0o755)
        reject('Linux binary cannot be relabelled as Node', 'MH_EXECUTE'); host_node.unlink()
        link(host_node, arch='x86_64'); reject('x86-only Node', 'arm64'); host_node.unlink()
        link(host_node, osname='ios'); reject('iOS Node', 'macOS'); host_node.unlink()
        host_node.symlink_to(ambient/'node'); reject('external Node symlink', 'local file'); host_node.unlink()
    node_mode = host_node.stat().st_mode
    try: host_node.chmod(0o644); reject('non-executable Node', 'non-executable')
    finally: host_node.chmod(node_mode)
    addon = runtime / 'node_modules/native-fixture/addon.node'
    with absent(addon):
        addon.write_bytes(b'\x7fELFnot-a-Darwin-addon')
        reject('Linux native addon cannot pass as a resource', 'native addon'); addon.unlink()
    browser = runtime / 'bin/browser'
    link(browser)
    try:
        manifest.write_text(json.dumps({**host_metadata, 'browserExecutable': 'bin/browser'}))
        assert verify(relocated)['managedHost']['browserExecutable'].endswith('/bin/browser')
        with absent(browser): reject('missing managed browser', 'bin/browser')
    finally:
        manifest.write_bytes(original_manifest); browser.unlink(); browser.parent.rmdir()
    with absent(main):
        link(main, managed=True, toolkit_section=None)
        reject('legacy managed but nongenuine main', 'genuine-toolkit build-time fingerprint'); main.unlink()
        link(main, managed=True, toolkit_section='__gxde_gx7_v1')
        reject('old ungated toolkit marker', 'genuine-toolkit build-time fingerprint'); main.unlink()
        legacy_metadata = out / 'legacy-plugin-metadata.bin'; legacy_metadata.write_bytes(b'GxdeKitPlugin\0')
        link(main, managed=True, resources=legacy_metadata)
        reject('bound main retaining legacy plugin', 'legacy GxdeKit implementation'); main.unlink()
        link(main,arch='x86_64',managed=True); reject('wrong executable architecture','arm64'); main.unlink()
        link(main,osname='ios',managed=True); reject('wrong Apple platform','macOS'); main.unlink()
        link(main,rpaths=['/build/Qt/lib'],managed=True); reject('external runpath','/build/Qt/lib'); main.unlink()
        qr_moved = c/'Frameworks/libqrencode.4.dylib'
        link(main,deps=[qr_moved],rpaths=['@executable_path/wrong'],managed=True); reject('present but unreachable library','unresolved @rpath/libqrencode.4.dylib'); main.unlink()
        host_only = link(out/'link-inputs/libhostonly.dylib','/build/Qt/libhostonly.dylib')
        link(main,deps=[host_only],managed=True); reject('absolute build install name','/build/Qt/libhostonly.dylib'); main.unlink()
        link(main,rpaths=['@executable_path/../Frameworks'])
        reject('unmanaged main with a complete host directory', 'managed-host bundle marker'); main.unlink()
    # Universal container backed by two real, independently linked slices.
    arm = main.read_bytes(); intel = link(out/'intel-main',arch='x86_64').read_bytes(); align=16384
    off1=align; off2=((off1+len(arm)+align-1)//align)*align
    fat=bytearray(off2+len(intel)); struct.pack_into('>II',fat,0,0xcafebabe,2)
    for i,raw,offset in [(0,arm,off1),(1,intel,off2)]:
        cpu,sub=struct.unpack_from('<II',raw,4); struct.pack_into('>IIIII',fat,8+20*i,cpu,sub,offset,len(raw),14);fat[offset:offset+len(raw)]=raw
    with absent(main):
        main.write_bytes(fat); main.chmod(0o755)
        assert verify(relocated)['machO']['images']['MacOS/'+APP]['slices']==('arm64','x86_64')
        report['universalSlices']=['arm64','x86_64']; main.unlink()
    assert verify(relocated) == after
    # Exercise production ordering, not Apple signing: the callback never executes codesign.
    images = bundle_images(c); signed = set(); signing_order = []
    def observe_sign(argv):
        path = Path(argv[-1])
        if '--verify' in argv:
            assert path == relocated and relocated in signed and set(images).issubset(signed)
            return
        if path.is_dir():
            assert all(image in signed for image in images if image.is_relative_to(path))
            assert all(child in signed for child in path.rglob('*.framework'))
        signed.add(path); signing_order.append(path.relative_to(relocated).as_posix())
    sign_copy(relocated, images, observe_sign)
    assert host_node in signed and addon in signed and signing_order[-1] == '.'
    report['signingOrderFixture'] = {'images': len(images), 'order': signing_order, 'codesignExecuted': False}
    (out/'checks.json').write_text(json.dumps(report,indent=2)+'\n')
    print('PASS: verified relocated linked specimen, universal arm64 slice and',len(report['missingOrInvalid']),'negative cases;',out/'checks.json')


if __name__ == '__main__':
    main()
