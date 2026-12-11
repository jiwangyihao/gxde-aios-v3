#!/usr/bin/env python3
"""Narrow Debian metadata/extraction cases; host ELF fixtures are never executed."""
import configparser
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_deb import DEFAULT_MAINTAINER, SOURCE, validate_cache, validate_identity, write_control, write_documentation
from dependencies import DependencyError, inspect_elf
from verify import (APP, ENTRIES, NATIVE_HELPER, SAFETY_ENTRY, audit_archive, desktop_entry,
                    inspect_payload, safe_member, verify_package)


class BuildCacheContract(unittest.TestCase):
    def test_reused_delivery_cache_cannot_omit_or_disable_native_control(self):
        values = {'CMAKE_HOME_DIRECTORY': str(SOURCE), 'CMAKE_BUILD_TYPE': 'Release',
                  'CMAKE_INSTALL_PREFIX': '/usr', 'CMAKE_INSTALL_BINDIR': 'bin',
                  'CMAKE_INSTALL_DATADIR': 'share', 'CMAKE_INSTALL_LIBEXECDIR': 'libexec',
                  'GXDE_GXTK7_QML_ROOT': '/usr/lib/fixture/qml'}
        base = ''.join(key + ':STRING=' + value + '\n' for key, value in values.items())
        with tempfile.TemporaryDirectory(prefix='gxde-deb-cache-') as directory:
            build = Path(directory)
            for native in ('', 'GXDE_BUILD_COMPUTER_USE:BOOL=OFF\n'):
                with self.subTest(native=native):
                    (build / 'CMakeCache.txt').write_text(base + native, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'GXDE_BUILD_COMPUTER_USE=ON'):
                        validate_cache(build, {'qml_root': values['GXDE_GXTK7_QML_ROOT']})


class PackageContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gxde-deb-contract-')
        self.root = Path(self.temporary.name)
        self.stage = self.root / 'payload'
        app = self.stage / 'usr/bin' / APP
        app.parent.mkdir(parents=True)
        shutil.copy2(shutil.which('true'), app)
        self.architecture = inspect_elf(app)['architecture']
        shutil.copy2(app, app.with_name(NATIVE_HELPER))
        for mode, (desktop_id, icon) in ENTRIES.items():
            entry = self.stage / 'usr/share/applications' / desktop_id
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text('[Desktop Entry]\nType=Application\nName=Local fixture ' + mode + '\n'
                             'TryExec=' + APP + '\nExec=' + APP + ' --' + mode + '\n'
                             'Icon=' + icon + '\nTerminal=false\nCategories=Utility;\n', encoding='utf-8')
            picture = self.stage / 'usr/share/icons/hicolor/scalable/apps' / (icon + '.svg')
            picture.parent.mkdir(parents=True, exist_ok=True)
            picture.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M1 1h14v14H1z"/></svg>\n')
        safety = self.stage / 'usr/share/applications' / SAFETY_ENTRY
        safety.write_text('[Desktop Entry]\nType=Application\nName=Computer-use safety\n'
                          'TryExec=' + NATIVE_HELPER + '\nExec=' + NATIVE_HELPER + ' --safety\n'
                          'Icon=preferences-system\nTerminal=false\nCategories=Settings;System;\n',
                          encoding='utf-8')
        for directory in [self.stage, *[p for p in self.stage.rglob('*') if p.is_dir()]]:
            directory.chmod(0o755)

    def tearDown(self):
        self.temporary.cleanup()

    def dependencies(self, qt='6.10.0'):
        return {'architecture': self.architecture, 'depends': 'libqt6core6t64 (>= ' + qt + '), '
                'qml6-module-qtquick-controls-gxde (>= 0.1.4-4), libgxde-bernese-qt6-0 (>= 1.0.3-gxde6)',
                'target': {'id': 'fixture', 'version_id': '0'}}

    def test_documentation_keeps_shipped_notices_readable(self):
        licenses = self.stage / 'usr/share/doc' / APP / 'licenses'
        notices = licenses / 'alibaba-presets'
        notices.mkdir(parents=True)
        for directory in (licenses, notices):
            directory.chmod(0o755)
        source = SOURCE.parent / 'gxde-aios-plugins/packages/workspace'
        names = ('LICENSE-alibaba-presets.txt', 'NOTICE-alibaba-presets-upstream.txt', 'NOTICE-alibaba-presets.txt')
        for name in names:
            shutil.copyfile(source / name, notices / name)
        write_documentation(self.stage, self.dependencies())
        for directory in (licenses, notices):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        for name in names:
            self.assertEqual((notices / name).read_bytes(), (source / name).read_bytes())

    def package(self, qt='6.10.0', depends=None):
        metadata = self.dependencies(qt)
        if depends is not None:
            metadata['depends'] = depends
        control = self.stage / 'DEBIAN'
        if control.exists():
            shutil.rmtree(control)
        write_control(self.stage, '0.1.0+localtest1', DEFAULT_MAINTAINER, metadata)
        package = self.root / 'fixture.deb'
        subprocess.run(['dpkg-deb', '--root-owner-group', '--build', self.stage, package],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return package

    def archive_package(self, members):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as archive:
            for member in members:
                archive.addfile(member)
        control = io.BytesIO()
        with tarfile.open(fileobj=control, mode='w'):
            pass
        package = self.root / 'crafted.deb'
        with package.open('wb') as output:
            output.write(b'!<arch>\n')
            for name, content in [('debian-binary', b'2.0\n'), ('control.tar', control.getvalue()),
                                  ('data.tar', data.getvalue())]:
                header = f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(content):<10}`\n"
                output.write(header.encode('ascii'))
                output.write(content)
                if len(content) % 2:
                    output.write(b'\n')
        return package

    def test_real_deb_round_trip_preserves_desktop_and_safety_entrypoints(self):
        before = inspect_payload(self.stage)
        result = verify_package(self.package(), self.root / 'extracted with spaces')
        self.assertEqual(result['payload']['elf']['sha256'], before['elf']['sha256'])
        self.assertEqual(result['payload']['desktopEntries'], before['desktopEntries'])
        self.assertEqual(result['payload']['nativeHelper'], before['nativeHelper'])
        self.assertEqual(result['payload']['safetyEntry'], before['safetyEntry'])
        self.assertEqual(result['package']['control']['Maintainer'], DEFAULT_MAINTAINER)
        self.assertEqual(result['package']['control']['Depends'], self.dependencies()['depends'])
        self.assertEqual(result['package']['control']['Recommends'], 'espeak-ng')
        self.assertEqual(result['package']['control']['Suggests'], 'ffmpeg')
        self.assertFalse(result['installationPerformed'])
        self.assertFalse(result['applicationStarted'])

    def test_declared_old_qt_cannot_be_accepted_as_installable(self):
        with self.assertRaisesRegex(ValueError, 'older than 6.10.0'):
            verify_package(self.package('6.8.2'), self.root / 'old-qt-extract')

    def test_missing_genuine_toolkit_runtime_is_rejected_before_extraction(self):
        for missing in ('qml6-module-qtquick-controls-gxde', 'libgxde-bernese-qt6-0'):
            expression = ', '.join(part for part in self.dependencies()['depends'].split(', ')
                                   if not part.startswith(missing + ' '))
            with self.subTest(missing=missing), self.assertRaisesRegex(DependencyError, missing):
                verify_package(self.package(depends=expression), self.root / ('missing-' + missing))

    def test_old_or_optional_substitute_toolkit_dependencies_are_rejected(self):
        expression = self.dependencies()['depends']
        for changed in (expression.replace('0.1.4-4', '0.1.0'),
                        expression.replace('1.0.3-gxde6', '1.0.3-gxde1'),
                        expression.replace('qml6-module-qtquick-controls-gxde (>= 0.1.4-4)',
                                           'qml6-module-qtquick-controls-gxde (>= 0.1.4-4) | qtquick-controls-gxde')):
            with self.subTest(depends=changed), self.assertRaises(DependencyError):
                verify_package(self.package(depends=changed), self.root / 'unaccepted-toolkit')

    def test_foreign_architecture_is_not_a_label_change(self):
        other = 'arm64' if self.architecture != 'arm64' else 'amd64'
        with self.assertRaisesRegex(ValueError, 'architecture does not match'):
            inspect_payload(self.stage, other)

    def test_missing_native_helper_or_safety_menu_is_refused(self):
        for relative in ('usr/bin/' + NATIVE_HELPER, 'usr/share/applications/' + SAFETY_ENTRY):
            path = self.stage / relative
            saved, mode = path.read_bytes(), path.stat().st_mode & 0o777
            path.unlink()
            with self.subTest(path=relative), self.assertRaisesRegex(ValueError, path.name):
                inspect_payload(self.stage)
            path.write_bytes(saved)
            path.chmod(mode)

    def test_native_helper_must_be_executable_regular_elf(self):
        helper = self.stage / 'usr/bin' / NATIVE_HELPER
        for mode in (0o644, 0o700):
            helper.chmod(mode)
            with self.subTest(mode=oct(mode)), self.assertRaisesRegex(
                    ValueError, 'native helper must be an executable regular ELF'):
                inspect_payload(self.stage)
        helper.unlink()
        helper.symlink_to(APP)
        with self.assertRaisesRegex(ValueError, 'native helper must be an executable regular ELF'):
            inspect_payload(self.stage)
        helper.unlink()
        helper.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        helper.chmod(0o755)
        with self.assertRaisesRegex(DependencyError, 'Not an ELF'):
            inspect_payload(self.stage)

    def test_native_helper_object_or_core_file_is_not_an_executable(self):
        helper = self.stage / 'usr/bin' / NATIVE_HELPER
        order = inspect_elf(helper)['byte_order']
        for kind in (1, 4):
            with helper.open('r+b') as stream:
                stream.seek(16)
                stream.write(kind.to_bytes(2, order))
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'executable regular ELF'):
                inspect_payload(self.stage)

    def test_native_helper_cannot_have_a_foreign_architecture(self):
        header = bytearray(64)
        header[:7] = b'\x7fELF\x02\x01\x01'
        machine = 183 if self.architecture != 'arm64' else 62
        struct.pack_into('<HHI', header, 16, 3, machine, 1)
        struct.pack_into('<IH', header, 48, 0, 64)
        (self.stage / 'usr/bin' / NATIVE_HELPER).write_bytes(header)
        with self.assertRaisesRegex(ValueError, 'native helper ELF architecture does not match'):
            inspect_payload(self.stage)

    def test_safety_menu_cannot_redirect_hide_or_enable_control(self):
        path = self.stage / 'usr/share/applications' / SAFETY_ENTRY
        saved = path.read_text(encoding='utf-8')
        changes = (('Exec', NATIVE_HELPER + ' --supervised'), ('Exec', NATIVE_HELPER + ' --stop'),
                   ('Exec', '/tmp/' + NATIVE_HELPER + ' --safety'),
                   ('Exec', 'sh -c "' + NATIVE_HELPER + ' --safety"'),
                   ('TryExec', '/tmp/' + NATIVE_HELPER), ('Terminal', 'true'),
                   ('Hidden', 'true'), ('NoDisplay', 'true'), ('DBusActivatable', 'true'),
                   ('OnlyShowIn', 'Nonexistent;'), ('NotShowIn', 'GXDE;'))
        for key, value in changes:
            with self.subTest(key=key, value=value):
                config = configparser.ConfigParser(interpolation=None, strict=True)
                config.optionxform = str
                config.read_string(saved)
                config['Desktop Entry'][key] = value
                with path.open('w', encoding='utf-8') as stream:
                    config.write(stream, space_around_delimiters=False)
                with self.assertRaisesRegex(ValueError, 'local safety desktop entry'):
                    inspect_payload(self.stage)

    def test_missing_formal_entry_and_icon_are_refused(self):
        entry = self.stage / 'usr/share/applications/gxde-aios-portal.desktop'
        saved = entry.read_bytes(); entry.unlink()
        with self.assertRaisesRegex(ValueError, 'gxde-aios-portal.desktop'):
            inspect_payload(self.stage)
        entry.write_bytes(saved)
        icon = self.stage / 'usr/share/icons/hicolor/scalable/apps/gxde-aios-todo.svg'
        icon.unlink()
        with self.assertRaisesRegex(ValueError, 'gxde-aios-todo.svg'):
            inspect_payload(self.stage)

    def test_launcher_cannot_redirect_to_another_engine_or_shell(self):
        entry = self.stage / 'usr/share/applications/gxde-aios-desktop.desktop'
        entry.write_text(entry.read_text().replace('Exec=' + APP + ' --chat', 'Exec=/tmp/other --chat'))
        with self.assertRaisesRegex(ValueError, 'formal desktop entry'):
            desktop_entry(entry, 'chat')

    def test_valid_external_svg_does_not_escape_package_root(self):
        outside = self.root / 'outside.svg'
        outside.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        icon = self.stage / 'usr/share/icons/hicolor/scalable/apps/gxde-aios-todo.svg'
        icon.unlink(); icon.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'leaves its extraction root'):
            inspect_payload(self.stage)

    def test_extract_never_replaces_user_directory(self):
        destination = self.root / 'user data'; destination.mkdir()
        owner = destination / 'owner'; owner.write_bytes(b'keep these bytes')
        with self.assertRaisesRegex(ValueError, 'must be new'):
            verify_package(self.package(), destination)
        self.assertEqual(owner.read_bytes(), b'keep these bytes')

    def test_archive_escape_and_maintainer_scripts_are_refused(self):
        for name in ['/etc/escape', 'usr/../../escape']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_member(tarfile.TarInfo(name))
        link = tarfile.TarInfo('usr/bin/escape'); link.type = tarfile.SYMTYPE
        link.linkname = '../../../outside'
        with self.assertRaisesRegex(ValueError, 'escapes'):
            safe_member(link)
        with self.assertRaisesRegex(ValueError, 'maintainer script'):
            safe_member(tarfile.TarInfo('postinst'), control=True)

    def test_archive_link_chain_is_rejected_before_extraction(self):
        root = tarfile.TarInfo('usr'); root.type = tarfile.DIRTYPE
        first = tarfile.TarInfo('usr/a'); first.type = tarfile.SYMTYPE; first.linkname = '..'
        second = tarfile.TarInfo('usr/a/b'); second.type = tarfile.SYMTYPE; second.linkname = '..'
        escaped = tarfile.TarInfo('usr/a/b/escaped')
        for member in (root, first, second, escaped):
            safe_member(member)
        with self.assertRaisesRegex(ValueError, 'traverses a link'):
            audit_archive(self.archive_package([root, first, second, escaped]))

    def test_duplicate_archive_paths_cannot_replace_prior_members(self):
        member = tarfile.TarInfo('usr/duplicate')
        with self.assertRaisesRegex(ValueError, 'duplicate archive member'):
            audit_archive(self.archive_package([member, member]))

    def test_identity_fields_cannot_inject_control_headers(self):
        with self.assertRaisesRegex(ValueError, 'single line'):
            validate_identity('0.1\nDepends: something', DEFAULT_MAINTAINER)
        with self.assertRaisesRegex(ValueError, 'authorized Name'):
            validate_identity('0.1+local1', 'GXDE Official')


if __name__ == '__main__':
    unittest.main()
