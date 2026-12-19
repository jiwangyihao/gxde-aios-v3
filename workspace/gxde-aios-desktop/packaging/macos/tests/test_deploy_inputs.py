#!/usr/bin/env python3
"""Deployment input guards; static Mach-O specimens and compiler-free CMake discovery only.

No specimen is executed, and no Qt, SDK, product build or native deployment is performed.
"""
from contextlib import redirect_stderr
import io
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deploy as deployment


CMAKE = shutil.which('cmake')


def write_input(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def write_arm64_executable(path, *, cpu=0x0100000c, filetype=2):
    """Encode a minimal static Mach-O header consumed by check_existing_main, never runnable code."""
    command_size = 24
    header = struct.pack('<8I', 0xfeedfacf, cpu, 0, filetype, 1, command_size, 0, 0)
    version = struct.pack('<6I', 0x32, 24, 1, 0x000e0000, 0x000e0000, 0)
    path.write_bytes(header + version)


class TemporaryInputs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gxde-deploy-inputs-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def cli(self, *, sdk=True):
        values = ['--prefix', str(self.root / 'output'), '--qt', str(self.root / 'qt'),
                  '--icu', str(self.root / 'icu'), '--qrencode', str(self.root / 'qr'),
                  '--host-runtime', str(self.root / 'host')]
        if sdk:
            values += ['--gxtk7-prefix', str(self.root / 'selected sdk')]
        return values


class InputAdmission(TemporaryInputs):
    def test_relocated_bundle_uses_project_identity_and_complete_build_version(self):
        import plistlib
        path = self.root / 'Info.plist'
        path.write_bytes(plistlib.dumps({'CFBundleIdentifier': 'com.yourcompany.test',
                                        'CFBundleVersion': '1.2.3', 'CFBundleShortVersionString': '1.2',
                                        'CFBundleExecutable': deployment.APP}))
        deployment.set_bundle_identity(self.root)
        info = plistlib.loads(path.read_bytes())
        self.assertEqual(info['CFBundleIdentifier'], 'org.gxde.gxde-aios-desktop')
        self.assertEqual(info['CFBundleShortVersionString'], '1.2.3')
        self.assertEqual(info['CFBundleExecutable'], deployment.APP)
        self.assertEqual(info['CFBundleIconFile'], deployment.ICON_FILE)
        self.assertEqual(info['LSMinimumSystemVersion'], '14.0')

    def test_legacy_minimum_is_not_the_sdk_and_conflicting_targets_are_invalid(self):
        image = self.root / 'addon.node'
        legacy = struct.pack('<4I', 0x24, 16, 0x000d0501, 0x001b0000)
        modern = struct.pack('<6I', 0x32, 24, 1, 0x000e0000, 0x001b0000, 0)
        def write_commands(*commands):
            table = b''.join(commands)
            image.write_bytes(struct.pack('<8I', 0xfeedfacf, 0x0100000c, 0, 8, len(commands), len(table), 0, 0) + table)
        write_commands(legacy)
        self.assertEqual(deployment.version_string(deployment.inspect(image).minos), '13.5.1')
        write_commands(modern)
        self.assertEqual(deployment.version_string(deployment.inspect(image).minos), '14.0')
        write_commands(legacy, modern)
        with self.assertRaisesRegex(ValueError, 'one nonzero macOS'):
            deployment.inspect(image)
        write_commands(struct.pack('<6I', 0x32, 24, 1, 0x000e0000, 0x001b0000, 1))
        with self.assertRaisesRegex(ValueError, 'tool table'):
            deployment.inspect(image)

    def test_stage_icon_copies_valid_icns(self):
        contents = self.root / 'Contents'
        staged = deployment.stage_icon(contents)
        self.assertEqual(staged, contents / 'Resources' / deployment.ICON_FILE)
        self.assertEqual(staged.read_bytes()[:4], b'icns')

    def test_configure_args_sets_macos_14_deployment_target(self):
        qt, sdk, icu, qr, runtime = (self.root / name for name in ('qt', 'sdk', 'icu', 'qr', 'host'))
        for relative in ('bin/qtpaths', 'bin/lrelease'):
            write_input(qt, relative, 'stub\n')
        write_input(qr, 'lib/libqrencode.dylib', 'stub\n')
        args = deployment.configure_args('cmake', self.root / 'work', qt, icu, qr, runtime,
                                         {'root': sdk, 'library_dirs': (sdk / 'lib',)})
        self.assertIn('-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0', args)
    def test_selects_darwin_pty_without_hiding_other_addons_or_mutating_input(self):
        host = self.root / 'payload'
        pty = 'node_modules/node-pty/'
        keep = (pty + 'prebuilds/darwin-arm64/pty.node', pty + 'prebuilds/darwin-arm64/spawn-helper',
                pty + 'LICENSE', 'node_modules/another/prebuilds/linux-x64/unsupported.node')
        skip = (pty + 'prebuilds/linux-x64/pty.node', pty + 'prebuilds/darwin-x64/spawn-helper',
                pty + 'prebuilds/win32-arm64/conpty.node', pty + 'third_party/conpty/win10-x64/conpty.dll')
        for member in keep + skip:
            write_input(host, member, member)
        selected = deployment.select_host(host, self.root / 'work')
        for member in keep:
            self.assertEqual((selected / member).read_text(), member)
        for member in skip:
            self.assertFalse((selected / member).exists())
            self.assertEqual((host / member).read_text(), member)
        (host / keep[1]).unlink()
        with self.assertRaisesRegex(ValueError, 'spawn-helper'):
            deployment.select_host(host, self.root / 'other')

    def test_only_local_notices_enter_signed_resources(self):
        notices, contents = self.root / 'notices', self.root / 'Contents'
        write_input(notices, 'Qt/LGPL.txt', '许可条款')
        deployment.stage_notices(notices, contents)
        self.assertEqual((contents / 'Resources/licenses/third-party/Qt/LGPL.txt').read_text(), '许可条款')
        (notices / 'outside').symlink_to(self.root / 'unrelated')
        with self.assertRaisesRegex(ValueError, 'regular local notice'):
            deployment.stage_notices(notices, contents)

    def test_control_auditor_refuses_the_payload_node_even_through_an_alias(self):
        host = self.root / 'host'
        node = write_input(host, 'bin/node', 'not executed')
        node.chmod(0o755)
        alias = self.root / 'path'
        alias.symlink_to(node.parent, target_is_directory=True)
        hardlinks = self.root / 'other'
        hardlinks.mkdir()
        (hardlinks / 'node').hardlink_to(node)
        for folder in (alias, hardlinks):
            with self.subTest(folder=folder), patch.dict(deployment.os.environ, PATH=str(folder)):
                with self.assertRaisesRegex(ValueError, 'external build-host Node'):
                    deployment.control_auditor(host, node)

    def test_control_auditor_rejects_a_validator_import_from_the_payload(self):
        host = self.root / 'host'
        node = write_input(host, 'bin/node', 'candidate')
        build_node = write_input(self.root, 'tools/node', 'not executed')
        build_node.chmod(0o755)
        source = self.root / 'checkout'
        write_input(source, 'package.json', '{"dependencies":{"node":"24.12.0"}}')
        for name in deployment.CONTROL_SCRIPTS:
            write_input(source, name, 'source')
        for name in ('scripts/runtime-manifest.mjs', 'scripts/native-runtime.mjs'):
            path = source / name
            path.unlink()
            path.symlink_to(write_input(host, name, 'candidate'))
            with self.subTest(script=name), patch.object(deployment, 'PLUGINS', source), \
                    patch.dict(deployment.os.environ, PATH=str(build_node.parent)):
                with self.assertRaisesRegex(ValueError, 'outside the managed payload'):
                    deployment.control_auditor(host, node)
            path.unlink()
            path.write_text('source')

    def test_separate_toolkit_prefix_is_required(self):
        diagnostic = io.StringIO()
        with redirect_stderr(diagnostic), self.assertRaises(SystemExit) as rejected:
            deployment.arguments(self.cli(sdk=False))
        self.assertEqual(rejected.exception.code, 2)
        self.assertIn('--gxtk7-prefix', diagnostic.getvalue())

    def test_qt_patch_version_disagreement_is_rejected(self):
        toolkit = {'document': {'qtVersion': '6.10.1'}}
        deployment.require_qt_version('6.10.1', toolkit)
        with self.assertRaisesRegex(ValueError, 'does not match the genuine toolkit layout'):
            deployment.require_qt_version('6.10.2', toolkit)
        with self.assertRaisesRegex(ValueError, 'expected Qt 6.10.x'):
            deployment.require_qt_version('6.9.2', toolkit)

    def test_sdk_output_overlap_in_either_direction_is_rejected(self):
        sdk = self.root / 'selected sdk'
        sdk.mkdir()
        alias = self.root / 'sdk alias'
        alias.symlink_to(sdk, target_is_directory=True)
        for output in (sdk, sdk / 'output', self.root, alias / 'output'):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, 'all SDK/input directories'):
                deployment.require_separate_output(output, (sdk,))
        # Adjacent names are not containment; an independent output remains usable.
        output = self.root / 'selected sdk-package'
        deployment.require_separate_output(output, (sdk,))
        output.mkdir()
        self.assertTrue(output.is_dir())

    def test_deployment_refuses_non_native_hosts_before_touching_inputs(self):
        args = deployment.arguments(self.cli())
        for host, machine in (('linux', 'arm64'), ('darwin', 'x86_64'), ('win32', 'ARM64')):
            with self.subTest(host=host, machine=machine):
                with patch.object(deployment.sys, 'platform', host), \
                     patch.object(deployment.platform, 'machine', return_value=machine):
                    with self.assertRaisesRegex(ValueError, 'native arm64 macOS is required'):
                        deployment.deploy(args)
                self.assertFalse(args.prefix.exists())


class PrebuiltExecutableAdmission(TemporaryInputs):
    def test_check_existing_main_verifies_digest_and_arm64_executable(self):
        main = self.root / 'managed-main'
        write_arm64_executable(main)
        pin = deployment.sha(main)
        deployment.check_existing_main(main, pin)
        with self.assertRaisesRegex(ValueError, 'SHA-256 does not match'):
            deployment.check_existing_main(main, '33' * 32)
        intel = self.root / 'intel-main'
        write_arm64_executable(intel, cpu=0x01000007)
        with self.assertRaisesRegex(ValueError, 'compatible arm64'):
            deployment.check_existing_main(intel, deployment.sha(intel))
        not_macho = self.root / 'plain-text'
        not_macho.write_text('not a binary', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing native arm64 main executable'):
            deployment.check_existing_main(not_macho, deployment.sha(not_macho))


@unittest.skipUnless(CMAKE, 'CMake is required for compiler-free discovery and gate fixtures')
class CMakeInputs(TemporaryInputs):
    def configure(self, command):
        return subprocess.run(list(map(str, command)), capture_output=True, text=True, timeout=15)

    def test_staged_source_can_configure_its_separate_optional_component(self):
        work = self.root / '搬移 work'
        view = work / 'source'
        source = deployment.SOURCE
        deployment.snapshot_qml(source / 'qml', view / 'qml')
        deployment.prepare_build_source(source, work)

        # Consume the real sibling from the same relative location as Desktop CMake.
        pack_build = work / 'pack build'
        prefix = work / 'private install'
        result = self.configure([CMAKE, '-S', view / '../mascot-packs', '-B', pack_build])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        resources = 'Contents/Resources' if sys.platform == 'darwin' else 'share'
        pack = prefix / resources / 'gxde-aios/mascots/spark.sparky/mascot.json'
        for component in ('Desktop', 'MascotSparky'):
            result = self.configure([CMAKE, '--install', pack_build, '--prefix', prefix,
                                     '--component', component])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if component == 'Desktop':
                self.assertFalse(pack.exists())
            else:
                self.assertEqual(pack.read_bytes(),
                                 (source.parent / 'mascot-packs/spark.sparky/mascot.json').read_bytes())

    def test_isolated_sdk_wins_over_toolkit_files_in_the_qt_prefix(self):
        qt, sdk, icu, qr, runtime = (self.root / name for name in ('qt', 'selected sdk', 'icu', 'qr', 'host'))
        for prefix, identity in ((qt, 'unselected-qt-copy'), (sdk, 'selected-toolkit')):
            # These are discovery-only data, not a claimed installed native SDK.
            write_input(prefix, 'share/gxde-gxtk7-cross/layout.json', identity + '-layout\n')
            write_input(prefix, 'qml/QtQuick/Controls/Gxde/qmldir', identity + '-qml\n')
            write_input(prefix, 'lib/libbernese.dylib', identity + '-native-location\n')
            write_input(prefix, 'lib/cmake/GxdeBerneseQt6/GxdeBerneseQt6Config.cmake', '''
add_library(GxdeBernese::Qt6 SHARED IMPORTED)
get_filename_component(_lib "${CMAKE_CURRENT_LIST_DIR}/../../libbernese.dylib" ABSOLUTE)
set_target_properties(GxdeBernese::Qt6 PROPERTIES IMPORTED_LOCATION "${_lib}")
''')
        for relative in ('bin/qtpaths', 'bin/lrelease'):
            write_input(qt, relative, 'discovery-only, not executed\n')
        write_input(qr, 'lib/libqrencode.dylib', 'discovery-only, not linked\n')
        work = self.root / 'private work'
        write_input(work, 'source/CMakeLists.txt', '''cmake_minimum_required(VERSION 3.22)
project(SelectedSdk LANGUAGES NONE)
find_file(_layout NAMES layout.json PATHS ${CMAKE_PREFIX_PATH}
    PATH_SUFFIXES share/gxde-gxtk7-cross NO_DEFAULT_PATH REQUIRED)
find_package(GxdeBerneseQt6 CONFIG REQUIRED)
get_target_property(_bernese GxdeBernese::Qt6 IMPORTED_LOCATION)
file(SHA256 "${_layout}" _layout_sha)
file(SHA256 "${_bernese}" _bernese_sha)
file(READ "${GXDE_GXTK7_QML_ROOT}/QtQuick/Controls/Gxde/qmldir" _module)
file(WRITE "${CMAKE_BINARY_DIR}/selected-inputs.txt" "${_layout_sha}\\n${_bernese_sha}\\n${_module}")
''')
        toolkit = {'root': sdk, 'library_dirs': (sdk / 'lib',)}
        result = self.configure(deployment.configure_args(CMAKE, work, qt, icu, qr, runtime, toolkit))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        selected = (work / 'build/selected-inputs.txt').read_text(encoding='utf-8').splitlines()
        self.assertEqual(selected, [deployment.sha(sdk / 'share/gxde-gxtk7-cross/layout.json'),
                                    deployment.sha(sdk / 'lib/libbernese.dylib'), 'selected-toolkit-qml'])

    def test_foreign_bernese_fallback_cannot_earn_the_selected_sdk_binding(self):
        for state in ('missing', 'incompatible'):
            with self.subTest(selected_config=state):
                root = self.root / state
                qt, sdk, icu, qr, runtime = (root / name for name in ('qt', 'selected sdk', 'icu', 'qr', 'host'))
                write_input(sdk, 'qml/QtQuick/Controls/Gxde/qmldir', 'selected-toolkit-qml\n')
                for prefix, version in ((qt, '0.1.1'), (sdk, '0.0.1')):
                    if prefix == sdk and state == 'missing':
                        continue
                    package = prefix / 'lib/cmake/GxdeBerneseQt6'
                    write_input(package, 'GxdeBerneseQt6Config.cmake',
                                'add_library(GxdeBernese::Qt6 INTERFACE IMPORTED)\n')
                    write_input(package, 'GxdeBerneseQt6ConfigVersion.cmake',
                                f'set(PACKAGE_VERSION "{version}")\n'
                                'if(PACKAGE_VERSION VERSION_LESS PACKAGE_FIND_VERSION)\n'
                                '  set(PACKAGE_VERSION_COMPATIBLE FALSE)\n'
                                'else()\n'
                                '  set(PACKAGE_VERSION_COMPATIBLE TRUE)\n'
                                'endif()\n')
                for relative in ('bin/qtpaths', 'bin/lrelease'):
                    write_input(qt, relative, 'discovery-only, not executed\n')
                write_input(qr, 'lib/libqrencode.dylib', 'discovery-only, not linked\n')
                source = root / 'checkout'
                write_input(source, 'qml/Main.qml', 'import QtQuick\nItem {}\n')
                write_input(source, 'main.c', 'int main(void) { return 0; }\n')
                write_input(source, 'CMakeLists.txt', '''cmake_minimum_required(VERSION 3.22)
project(ForeignBernese LANGUAGES NONE)
set(GXDE_DSH_MANAGED_RUNTIME ON)
set(GXDE_DSH_RUNTIME_PLATFORM "darwin")
set(GXDE_DSH_RUNTIME_RELATIVE_DIR "../Resources/gxde-aios/host")
find_package(GxdeBerneseQt6 0.1.1 QUIET CONFIG)
file(WRITE "${CMAKE_BINARY_DIR}/resolved-bernese.txt" "${GxdeBerneseQt6_CONFIG}")
add_executable(gxde-aios-desktop main.c)
target_compile_definitions(gxde-aios-desktop PRIVATE GXDE_DESKTOP_GXTK7)
''')
                work = root / 'private'
                deployment.snapshot_qml(source / 'qml', work / 'source/qml')
                deployment.prepare_build_source(source, work)
                toolkit = {'root': sdk, 'library_dirs': (sdk / 'lib',)}
                result = self.configure(deployment.configure_args(CMAKE, work, qt, icu, qr, runtime, toolkit))
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('Bernese package outside the selected GXTK7 SDK',
                              ' '.join((result.stdout + result.stderr).split()))
                selected = Path((work / 'build/resolved-bernese.txt').read_text(encoding='utf-8'))
                self.assertEqual(selected.resolve(),
                                 (qt / 'lib/cmake/GxdeBerneseQt6/GxdeBerneseQt6Config.cmake').resolve())

    def test_missing_genuine_target_integration_cannot_earn_a_binding(self):
        cases = (
            ('missing-definition', False, True, False, 'GXDE_DESKTOP_GXTK7'),
            ('missing-bernese', True, False, False, 'GxdeBernese::Qt6'),
            ('legacy-toolkit', True, True, True, 'legacy GxdeKit targets'),
        )
        for label, genuine, bernese, legacy, diagnostic in cases:
            with self.subTest(case=label):
                source = self.root / label / 'checkout'
                write_input(source, 'qml/Main.qml', 'import QtQuick\nItem {}\n')
                write_input(source, 'main.c', 'int main(void) { return 0; }\n')
                project = '''cmake_minimum_required(VERSION 3.22)
project(RejectedIntegration LANGUAGES NONE)
set(GXDE_DSH_MANAGED_RUNTIME ON)
set(GXDE_DSH_RUNTIME_PLATFORM "darwin")
set(GXDE_DSH_RUNTIME_RELATIVE_DIR "../Resources/gxde-aios/host")
add_executable(gxde-aios-desktop main.c)
'''
                if genuine:
                    project += 'target_compile_definitions(gxde-aios-desktop PRIVATE GXDE_DESKTOP_GXTK7)\n'
                if bernese:
                    project += 'add_library(GxdeBernese::Qt6 INTERFACE IMPORTED)\n'
                if legacy:
                    project += 'add_library(gxde_kitplugin INTERFACE)\n'
                write_input(source, 'CMakeLists.txt', project)
                work = source.parent / 'private'
                deployment.snapshot_qml(source / 'qml', work / 'source/qml')
                deployment.prepare_build_source(source, work)
                result = self.configure([CMAKE, '-G', 'Unix Makefiles', '-S', work / 'source',
                                         '-B', work / 'build'])
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(diagnostic, result.stdout + result.stderr)
                self.assertFalse((work / 'build' / deployment.APP).exists())


if __name__ == '__main__':
    unittest.main()
