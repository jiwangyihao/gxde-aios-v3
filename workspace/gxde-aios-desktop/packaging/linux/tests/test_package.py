#!/usr/bin/env python3
"""Narrow Debian metadata/extraction cases; host ELF fixtures are never executed."""
import configparser
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_deb import DEFAULT_MAINTAINER, validate_identity, write_control
from dependencies import DependencyError, inspect_elf
from verify import APP, ENTRIES, audit_archive, desktop_entry, inspect_payload, safe_member, verify_package


class PackageContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='gxde-deb-contract-')
        self.root = Path(self.temporary.name)
        self.stage = self.root / 'payload'
        app = self.stage / 'usr/bin' / APP
        app.parent.mkdir(parents=True)
        shutil.copy2(shutil.which('true'), app)
        self.architecture = inspect_elf(app)['architecture']
        for mode, (desktop_id, icon) in ENTRIES.items():
            entry = self.stage / 'usr/share/applications' / desktop_id
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text('[Desktop Entry]\nType=Application\nName=Local fixture ' + mode + '\n'
                             'TryExec=' + APP + '\nExec=' + APP + ' --' + mode + '\n'
                             'Icon=' + icon + '\nTerminal=false\nCategories=Utility;\n', encoding='utf-8')
            picture = self.stage / 'usr/share/icons/hicolor/scalable/apps' / (icon + '.svg')
            picture.parent.mkdir(parents=True, exist_ok=True)
            picture.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M1 1h14v14H1z"/></svg>\n')
        for directory in [self.stage, *[p for p in self.stage.rglob('*') if p.is_dir()]]:
            directory.chmod(0o755)

    def tearDown(self):
        self.temporary.cleanup()

    def dependencies(self, qt='6.10.0'):
        return {'architecture': self.architecture, 'depends': 'libqt6core6t64 (>= ' + qt + '), '
                'qml6-module-qtquick-controls-gxde (>= 0.1.4-4), libgxde-bernese-qt6-0 (>= 1.0.3-gxde6)',
                'target': {'id': 'fixture', 'version_id': '0'}}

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

    def test_real_deb_round_trip_preserves_three_entrypoints_and_elf(self):
        before = inspect_payload(self.stage)
        result = verify_package(self.package(), self.root / 'extracted with spaces')
        self.assertEqual(result['payload']['elf']['sha256'], before['elf']['sha256'])
        self.assertEqual(result['payload']['desktopEntries'], before['desktopEntries'])
        self.assertEqual(result['package']['control']['Maintainer'], DEFAULT_MAINTAINER)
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
